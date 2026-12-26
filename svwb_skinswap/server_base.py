"""server.py 拆出来的公共部分（2026-12-21）：原来 Backend 类定义之前的全部内容，加上 Backend 要用、原来定义在类后面的
几个函数（LAUNCHER_SUB、LAUNCHER_VER、PHONE_COOKIE、_phone_key、build_id、clean_env、code_id、find_browser、find_launcher、game_kind、launch_exe、launcher_token、restart_args、start_browser），一字未改。server.py 会把这里的名字全部导出。"""
from . import errlog
from . import memuse        # 要在 numpy 之前（见 memuse.py）
import argparse
import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import fps, fps_intl, updates
from . import classic
from . import sleeve1
from . import cards1, cardvoice
from . import thirdmod
from . import stage as stagemod
from . import gamefs
from . import hotpatch
from . import xstyle
from . import checkup as checkupmod
from . import titlescreen
from . import cardtracker
from . import memtracker
from . import trackerwin, webwin


def _exe_stamp():
    try:
        st = os.stat(sys.executable)
        return st.st_size, st.st_mtime
    except OSError:
        return None


# 打包版（单文件 exe）用到某个模块时才从 exe 文件里按位置读出来：exe 在工具开着的时候被换成新版，
# 旧窗口再读就是错位的数据（2026-12-05 用户测试：替换报 zlib「incorrect header check」，连报错处理也跟着崩，界面一直卡在替换中）
_EXE_STAMP = _exe_stamp() if getattr(sys, 'frozen', False) else None
EXE_REPLACED_MSG = '工具文件已经换成了新版本，这个窗口还是旧版、没法继续运行：请关闭工具后重新打开'


def exe_replaced():
    return bool(_EXE_STAMP) and _exe_stamp() != _EXE_STAMP
from . import hotfix
from . import hotfix_intl
from .core import (
    SkinSwapper, detect_game_dirs, find_persistent, game_running, is_game_proc_name, played_game_dirs, same_dir,
    norm_faces, norm_styles, norm_parts, norm_custom_cards, custom_card_paths, custom_cards_sig, CUSTOM_FITS, norm_foil_scenes, xstyles_missing_pack,
    FOIL_SCENE_LABELS, swap_list, swap_record, PART_KEYS, SLEEVE_PARTS, MASTER_NAME,
    NeedFull, ApplyCancelled, reason_kind, upgrade_info,
)

APP_ID = 'svwb-skinswap'
APP_NAME = '影之诗工具箱'
from .version import VERSION  # noqa: E402  版本号只在 version.py 里改

_SEED_LOCK = threading.Lock()   # 手机上换旧版游戏代码（经 Shizuku 复制几十 MB）同一时间只做一份：游戏退出后的检查和一键替换可能撞上
# 一代主战者（怀旧服）功能：发版默认隐藏入口；用户自用版需要打开（当前安装的 exe 里是 True）
CLASSIC_ENABLED = True
PREFERRED_PORT = 47321
CLS_RANK = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 99: 8, 0: 9}
# 显式指定 MIME，避免 Windows 注册表把 .js/.css 映射错导致页面加载失败
STATIC_TYPES = {
    '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml; charset=utf-8',
    '.png': 'image/png', '.webp': 'image/webp', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.gif': 'image/gif', '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.woff': 'font/woff',
    '.ttf': 'font/ttf', '.otf': 'font/otf', '.mp3': 'audio/mpeg', '.ogg': 'audio/ogg',
}


# ======================================================================= paths
def resource_dir():
    # 热更新：代码从更新包加载时，网页也用更新包里的（和代码在同一个文件夹）
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.isdir(os.path.join(here, 'web')):
        return here
    if getattr(sys, 'frozen', False):
        return os.path.join(sys._MEIPASS, 'svwb_skinswap')
    return here


def app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _writable(d):
    try:
        os.makedirs(d, exist_ok=True)
        test = os.path.join(d, '.write_test')
        with open(test, 'w') as fp:
            fp.write('ok')
        os.remove(test)
        return True
    except OSError:
        return False


def pick_data_dir():
    """数据目录（设置、替换记录、图片缓存、窗口配置）。
    默认 %LOCALAPPDATA%\\SVWBSkinSwap：exe 换位置/放桌面都不会丢替换记录，也不会在桌面生成杂物；
    如果程序旁边已经有 data 文件夹，就用它（便携模式）。"""
    portable = os.path.join(app_dir(), 'data')
    if os.path.isdir(portable) and _writable(portable):
        return portable
    alt = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SVWBSkinSwap')
    if _writable(alt):
        return alt
    _writable(portable)
    return portable


def default_data_dirs():
    """电脑版可能用到的两个数据目录（便携 data、%LOCALAPPDATA%\\SVWBSkinSwap），不管存不存在。"""
    return [os.path.join(app_dir(), 'data'),
            os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SVWBSkinSwap')]


def known_dirs_file(data_dir, phone=False):
    """记录「用过的数据目录」的文件（2026-12-11）：放在固定位置，便携版和安装版都能看到对方。
    电脑上是 %LOCALAPPDATA%\\SVWBSkinSwap\\known_dirs.json；手机版只有 App 自己的目录，就放数据目录里。
    环境变量 SVWB_KNOWN_DIRS 可以改到别处（测试用，免得写用户真实的这个文件）。"""
    env = os.environ.get('SVWB_KNOWN_DIRS')
    if env:
        return env
    if phone or os.name != 'nt':
        return os.path.join(data_dir, 'known_dirs.json')
    return os.path.join(default_data_dirs()[1], 'known_dirs.json')


def load_known_dirs(path):
    try:
        with open(path, encoding='utf-8') as fp:
            items = json.load(fp)
        return [x for x in items if isinstance(x, dict) and x.get('dir')] if isinstance(items, list) else []
    except Exception:
        return []


def note_known_dir(path, data_dir, game='', key=''):
    """记下 {数据目录, 游戏目录, 状态标识, 最近使用时间}；同一个数据目录 + 游戏只留一条，最多留 30 条。出错不影响别的。"""
    try:
        nd = os.path.normcase(os.path.abspath(data_dir))
        items = [x for x in load_known_dirs(path)
                 if not (os.path.normcase(os.path.abspath(x['dir'])) == nd and x.get('key', '') == key)]
        items.insert(0, {'dir': os.path.abspath(data_dir), 'game': game, 'key': key, 'time': int(time.time())})
        parent = os.path.dirname(path) or '.'
        # 2026-12-11 复核：%LOCALAPPDATA%\SVWBSkinSwap 不存在时也要建（只放这一个 known_dirs.json）。
        # 之前便携版遇到它不存在就不记，结果先用便携版、后来把 exe 换到别处（用 %LOCALAPPDATA%）的人，
        # 新位置找不到原来 exe 旁的 data，自己做的替换又被当成「可能是别的 Mod」。
        # 建了这个文件夹也不影响便携版：pick_data_dir 仍然优先用 exe 旁已有的 data
        os.makedirs(parent, exist_ok=True)
        tmp = path + f'.{os.getpid()}.tmp'
        with open(tmp, 'w', encoding='utf-8') as fp:
            json.dump(items[:30], fp, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        errlog.note()


def other_data_dirs(path, data_dir, phone=False):
    """当前数据目录以外、还在的数据目录：记录里的 + 电脑版的两个默认位置（有这个功能之前用过的目录不在记录里）。"""
    cur = os.path.normcase(os.path.abspath(data_dir))
    cands = [x['dir'] for x in load_known_dirs(path)] + ([] if phone else default_data_dirs())
    out, seen = [], {cur}
    for d in cands:
        k = os.path.normcase(os.path.abspath(d))
        if k not in seen and os.path.isdir(d):
            seen.add(k)
            out.append(d)
    return out


def _procs_under(dir_path):
    """可执行文件在 dir_path 下的进程 [(pid, 完整路径)]（2026-12-11：「现在关闭游戏」按 PID 精确结束用）。
    拿不到路径的进程（权限不够等）跳过：宁可不结束、让用户自己关，也不按名字乱杀。"""
    if os.name != 'nt' or not dir_path or not os.path.isdir(dir_path):
        return []
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.K32EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        arr = (wintypes.DWORD * 8192)()
        got = wintypes.DWORD()
        if not k32.K32EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
            return []
        root = os.path.normcase(os.path.abspath(dir_path)).rstrip('\\/') + os.sep
        own = os.getpid()
        out = []
        for pid in arr[:got.value // ctypes.sizeof(wintypes.DWORD)]:
            if not pid or pid == own:
                continue
            h = k32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                continue
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) and \
                        os.path.normcase(os.path.abspath(buf.value)).startswith(root):
                    out.append((int(pid), buf.value))
            finally:
                k32.CloseHandle(h)
        return out
    except Exception:
        return []


def _free_gb(path):
    try:
        import shutil
        return shutil.disk_usage(path).free / 2 ** 30
    except OSError:
        return None


def _drive_of(path):
    d = os.path.splitdrive(os.path.abspath(path))[0]
    return f'{d.rstrip(":")} 盘' if d else path


LOW_SPACE_GB = 2.0          # 临时目录 / 数据目录所在盘剩余空间低于这个就在界面顶部提示


def check_components(full=False):
    """真正调用一次用到的原生组件。单文件 exe 每次启动都把它们解压到临时目录，C 盘满了会解压不全，
    之后替换时一堆「No module named 'etcpak._etcpak_none'」（2026-12-04 出现过：87 项全部失败）。
    返回有问题的组件说明列表。full：连同第一次读资源包时才载入的一起查（约 0.1 秒，启动最早那次不查）。"""
    bad = []
    try:
        import etcpak                       # 直接调用，不经过 UnityPy：启动时就要查，它载入要半秒（见 unitypy.py）
        etcpak.compress_bc3(bytes(64), 4, 4)
    except Exception as ex:
        bad.append(f'贴图编码（{ex}）')
    try:
        import xxhash
        xxhash.xxh64(b'x').intdigest()
    except Exception as ex:
        bad.append(f'xxhash（{ex}）')
    try:
        import numpy
        import numpy.fft
        numpy.fft.rfft(numpy.zeros(8))
    except Exception as ex:
        bad.append(f'numpy（{ex}）')
    for name, zh in (('texture2ddecoder', '贴图解码'), ('astc_encoder', 'ASTC 贴图编码')) if full else ():
        try:
            __import__(name)
        except Exception as ex:
            bad.append(f'{zh}（{ex}）')
    return bad


# ======================================================================= backend
class ApiError(Exception):
    def __init__(self, msg, status=400, data=None):
        super().__init__(msg)
        self.status = status
        # 2026-12-11 附带给界面的字段（如 code='game_running'）：界面据此弹「等游戏关闭后自动替换」，不用去猜报错文字
        self.data = data


def _is_classic_patch(meta, n_leaders):
    """判断 .svpack 是否为补充包（带有 role='patch' / patch_id，或仅含少数增量主战者）。"""
    return bool((meta or {}).get('role') == 'patch' or (meta or {}).get('patch_id') or int(n_leaders or 0) < 50)


# ======================================================================= HTTP
def _phone_key():
    """手机版：每次启动生成一个随机口令，放进 App 自己网页的 Cookie（别的 App 读不到）。
    2026-12-19 审查：手机上任何 App 都能连 127.0.0.1，只凭固定的 X-SVWB 请求头分不出是不是自己的界面，
    别的 App 可以冒充界面改方案、甚至装进自己的更新包。放不进去（系统没有 WebView 的 Cookie）返回 ''。"""
    try:
        import secrets
        from java import jclass
        key = secrets.token_urlsafe(32)
        cm = jclass('android.webkit.CookieManager').getInstance()
        cm.setAcceptCookie(True)
        cm.setCookie('http://127.0.0.1/', f'{PHONE_COOKIE}={key}; Path=/; HttpOnly')
        if key in str(cm.getCookie('http://127.0.0.1/') or ''):
            return key
        print('[接口口令] 没能写进网页的 Cookie', flush=True)
    except Exception as ex:
        print(f'[接口口令] 生成失败：{ex!r}', flush=True)
    return ''


PHONE_COOKIE = 'svwb_key'


# ======================================================================= window
def game_kind(path):
    """游戏目录是国服（网易 MuMu模拟器x影之诗高清版）还是国际服（Steam/Epic/手机版 ShadowverseWB）；认不出返回 None。"""
    import glob as _glob
    try:
        m = re.search(r'/Android/data/([^/\\]+)', str(path).replace('\\', '/'))
        if m:
            return 'intl' if 'yzs' not in m.group(1).lower() else 'cn'
        base = os.path.abspath(path)
        datas = [os.path.basename(x).lower() for x in _glob.glob(os.path.join(base, '*_Data'))]
        if base.lower().endswith('_data'):
            datas.append(os.path.basename(base).lower())
        if any(x.startswith('shadowversewb') for x in datas) or os.path.isfile(os.path.join(base, 'ShadowverseWB.exe')):
            return 'intl'
        if any('mumu' in x or '影之诗' in x for x in datas):
            return 'cn'
        per = find_persistent(path)
        if per:
            from . import intl
            return 'intl' if intl.is_encrypted(os.path.join(per, 'meta')) else 'cn'
    except Exception:
        errlog.note()
    return None


def find_browser():
    cands = []
    for env in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        base = os.environ.get(env)
        if base:
            cands.append(os.path.join(base, 'Microsoft', 'Edge', 'Application', 'msedge.exe'))
    for env in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        base = os.environ.get(env)
        if base:
            cands.append(os.path.join(base, 'Google', 'Chrome', 'Application', 'chrome.exe'))
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def start_browser(exe, url, data_dir, size):
    """用应用模式开一个窗口。
    msImplicitSignin：电脑登录了微软账号时，Edge 会把新的浏览器配置也自动登录、同步，并弹「我们现在正在你的所有设备上同步你的
    浏览数据」盖住界面（2026-12-18 逐项试过，关掉这一项就不登录也不弹）。
    --disable-sync：以前已经被自动登录过的配置也不再同步书签、密码。都只对工具自己的窗口生效。"""
    args = [exe, f'--app={url}', f'--user-data-dir={os.path.join(data_dir, "window")}', '--no-first-run', '--no-default-browser-check',
            '--disable-features=Translate,msEdgeSidebarV2,msHubApps,msImplicitSignin', '--disable-sync', '--disable-background-mode',
            '--disk-cache-size=52428800',         # 界面都是本机的文件，浏览器自己的缓存留 50 MB 就够
            f'--window-size={size[0]},{size[1]}']
    return subprocess.Popen(args, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def build_id():
    """这一份程序的标识：版本号、正在跑的代码的构建号、exe 的大小和修改时间。同版本号重新打包也能区分。
    2026-12-19 修：exe 的大小和时间用启动时记下的。原来每次现读文件，exe 在工具开着时被换掉以后，旧后台报出来的
    是新文件的标识：再打开新 exe 会以为后台已经是新版，窗口连到旧后台、显示旧页面。"""
    stamp = f'-{_EXE_STAMP[0]}-{int(_EXE_STAMP[1])}' if _EXE_STAMP else ''
    return f'{VERSION}-{code_id()}{stamp}'


def code_id():
    """正在跑的代码的构建号（装了更新包就是更新包的）。"""
    return str(hotpatch.running_key()[1])


# ======================================================================= 自动更新后重启
def restart_args(port):
    """新版本用的命令行：沿用这次的参数，端口固定成现在这个（窗口才能直接连上新版本）。
    只用老版本也认识的参数，从任何版本更新过去都能启动。"""
    args, skip = [], False
    for a in sys.argv[1:]:
        if skip:
            skip = False
        elif a == '--port':
            skip = True
        elif not a.startswith('--port='):
            args.append(a)
    return args + (['--port', str(port)] if port else [])


LAUNCHER_SUB = os.path.join('MuMuGamePartnership', 'Shadowverse', 'launcher.exe')


LAUNCHER_VER = '1.0.5'            # authToken 里的版本号（照用户桌面「影之诗高清版（免模拟器）」快捷方式），可在配置 launcher_ver 改


def find_launcher(saved=None):
    """MuMu 合作版影之诗的启动器：配置里记的 → Program Files 各目录 → 各盘根目录 / Program Files / Games 下。"""
    cands = [saved] if saved else []
    for env in ('ProgramFiles(x86)', 'ProgramFiles', 'ProgramW6432'):
        v = os.environ.get(env)
        if v:
            cands.append(os.path.join(v, LAUNCHER_SUB))
    import string
    for letter in string.ascii_uppercase[2:]:
        root = f'{letter}:\\'
        if not os.path.exists(root):
            continue
        for sub in ('', 'Program Files (x86)', 'Program Files', 'Games'):
            cands.append(os.path.join(root, sub, LAUNCHER_SUB))
    for p in cands:
        if p and os.path.isfile(p):
            return os.path.normpath(p)
    return None


def launcher_token(t=None):
    """启动器的口令：当天日期 yyyyMMdd 的每个字符和 0x5A 异或后写成两位十六进制（大写）。"""
    day = time.strftime('%Y%m%d', time.localtime(t))
    return ''.join('%02X' % (ord(c) ^ 0x5A) for c in day)


def clean_env():
    """给新启动的 exe 用的环境变量。PyInstaller 单文件程序把解包目录等信息放在环境变量里（_PYI_*），
    运行时钩子还可能把解包目录加进 PATH 等变量；新 exe 继承了会去用本进程的解包目录（本进程退出时就删掉），
    所以凡是指向它的都去掉。"""
    mei = os.path.normcase(getattr(sys, '_MEIPASS', '') or '')
    env = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku.startswith('_PYI') or ku == '_MEIPASS2' or ku == 'SVWB_RESTARTED':
            continue
        if mei and mei in os.path.normcase(v):
            if ku != 'PATH':
                continue
            v = os.pathsep.join(p for p in v.split(os.pathsep) if mei not in os.path.normcase(p))
        env[k] = v
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    return env


def launch_exe(exe, args, log_path=None):
    """以独立进程启动新版 exe（本进程马上要退出）。新进程的输出记在 log_path，方便排查。"""
    env = clean_env()
    env['SVWB_RESTARTED'] = '1'
    log = None
    if log_path:
        try:
            log = open(log_path, 'ab')
            log.write(f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} 从 v{VERSION} 启动新版本：{exe} {args}\n'.encode('utf-8'))
            log.flush()
        except OSError:
            log = None
    out = log or subprocess.DEVNULL
    flags = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        for extra in (0x01000000, 0):        # CREATE_BREAKAWAY_FROM_JOB：能脱离就脱离本进程所在的作业
            try:
                return subprocess.Popen([exe] + args, env=env, cwd=os.path.dirname(exe), creationflags=flags | extra,
                                        close_fds=True, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
            except OSError:
                if not extra:
                    raise
    finally:
        if log:
            log.close()
