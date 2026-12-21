"""本地界面服务：Python 标准库 HTTP 服务 + Edge 应用窗口（无边框浏览器窗口）。

    python -m svwb_skinswap [--game DIR] [--port N] [--web-dir DIR] [--data-dir DIR] [--demo] [--no-browser]

--demo：只读演示模式，替换/还原只模拟进度，不写任何游戏文件（界面开发用）。
"""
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
    norm_faces, norm_styles, norm_parts, norm_custom_cards, custom_cards_sig, norm_foil_scenes, xstyles_missing_pack,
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
        pass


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


def check_components():
    """真正调用一次用到的原生组件。单文件 exe 每次启动都把它们解压到临时目录，C 盘满了会解压不全，
    之后替换时一堆「No module named 'etcpak._etcpak_none'」（2026-12-04 用户朋友的日志：87 项全部失败）。
    返回有问题的组件说明列表。"""
    bad = []
    try:
        from PIL import Image
        from .texfit import encode_image
        encode_image(Image.new('RGBA', (4, 4)), 12)          # DXT5 → etcpak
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


class Backend:
    def __init__(self, data_dir, demo=False):
        self.data_dir = data_dir
        xstyle.set_data_dir(data_dir)           # 下载的联动风格数据包放在数据目录（2.5.4 起不随工具分发）
        self.cfg_path = os.path.join(data_dir, 'config.json')
        self.cache_dir = os.path.join(data_dir, 'cache')
        self.demo = demo
        self.lock = threading.RLock()
        self.cfg = self._load_cfg()
        keeps = [p for p in ([self.cfg.get('classic_pack')] + list(self.cfg.get('classic_patches') or [])) if p and os.path.isfile(p)]
        if keeps:
            self._clean_classic_dir(keeps)          # 上次换数据包时没删掉的旧包（当时还被打开着）
        self.sw = None
        self.game_error = None
        self.skins = []
        self.skins_ver = 0
        self.loading = False
        self.task = None
        self.result = None
        self.result_seq = 0
        self._lost_pend = None
        self._lost_kind = None
        self._lost_pending_notice()     # 要在载入游戏目录（_start_catalogue）之前取出标记
        self.logs = deque(maxlen=1500)
        self.log_seq = 0
        self.log_file = os.path.join(self.data_dir, 'recent.log')
        self.running = None
        # 2026-12-11 游戏开着时点「一键替换」/「全部还原」：记下待办，后台看到游戏退出后自动开始（以前只报错让人干等）。
        # 2026-12-11 手机版也开：外壳的文件服务能查游戏进程（pidof），从最近任务里划掉游戏就算关闭；
        # 工具被切到后台时安卓可能把它冻住，回到工具后接着等、接着开始。「现在关闭游戏」手机上要新外壳（见 can_close）。
        # 待办只留一个（再点会覆盖），只放内存：工具关了就作废，免得下次打开时突然自己开始替换
        self.can_wait = (os.name == 'nt' or self.is_phone()) and not demo
        self._can_close = None
        # {'kind': 'apply'|'revert', 'groups', 'clear_plan', 'label', 'since', 'closing'}；赋值走 pending 属性（手机版顺带记标记）
        self._pending = None
        # 2026-12-11 复核：连续几轮没看到游戏进程（游戏自己重启、启动器退出到游戏起来之间有一两秒空档，单看一轮会误判成已关闭）
        self.gone_rounds = 0
        self.gone_since = None
        # 用户手动开始替换/还原的次数：_run_pending 据此判断「正在执行」是不是被用户抢先了（那样待办就作废，不放回去）
        self.user_task_seq = 0
        self.img_locks = {}
        self.prewarm = {'done': 0, 'total': 0}
        self.demo_applied = []
        self.health = None          # 最近一次检查：{'need': bool, 'reason': str, 'time': ts, 'game': 原因是游戏覆盖了文件}
        # 2026-12-11 用户：「游戏更新了文件，替换失效了」——游戏开着时下载了新主数据，工具只在打开时检查，
        # 一直显示「替换已是最新」。现在游戏开着时每 20 秒看一眼资源索引（只比修改时间，变了才读），游戏退出后再完整查一次
        self._probe_at = 0.0
        self._probe_meta = None
        self._exit_check_due = False
        self.meta_info = None       # 资源索引是否被游戏重置：{'broken','needGb','canRestore'}
        self.foreign_info = None    # 被别的 Mod 改过的主战者文件（启动后后台核对）：{'n','skins','master'}，界面顶部提示 + 一键还原原版
        self.foreign_checked = None  # 上面那次核对完成的时间（体检里区分「没发现」和「还没核对完」）
        # 体检（2026-12-14）：最近一次游戏日志里有已知错误（开局被踢、资源同步失败）时给顶部横幅的提示，见 _refresh_checkup_alert
        self.checkup_alert = None
        self._log_scanner = checkupmod.LogScanner()
        self._checkup_lock = threading.Lock()
        self.env_problem = None     # 运行环境的问题（组件没解压全、磁盘快满）：{'level','text'}，界面顶部提示
        self.last_seen = time.time()
        self.bye_at = None
        self.phone_key = _phone_key() if self.is_phone() else ''      # 手机版：接口口令，见 _phone_key
        self.phone_armed = False                # 收到过带口令的请求：之后不带口令的一律不收
        self._trk_mem = None                    # 国际服记牌器：(同下, memtracker.Live, 卡牌资料)
        self._trk = None                        # 记牌器：(游戏目录+主数据, cardtracker.Live, 卡牌资料)
        self._trk_in = None                     # 记牌器补丁在不在游戏里：(代码文件时间, 结果)
        self._trk_lock = threading.Lock()
        self._trk_rect, self._trk_rect_at = None, 0     # 小窗上次看到的大小和位置
        self.quit_event = threading.Event()
        self.app_update = None      # 工具新版本检查结果
        self.app_update_checking = False
        self.httpd = None           # main() 里设置；自动更新重启前要先关掉它让出端口
        self.port = None
        self.fps = None            # 120 帧补丁状态（读游戏文件，只在需要时刷新）
        self.found_dirs = None     # 电脑上找到的 {'cn': 国服目录, 'intl': 国际服目录}（后台扫一次）
        if not demo and os.name == 'nt':
            threading.Thread(target=self._found_dirs, daemon=True).start()
        # 免模拟器启动：MuMu 合作版的启动器（launcher.exe）路径，找不到为 None（手机版也是 None）
        try:
            self.launcher = find_launcher(self.cfg.get('launcher_path')) if os.name == 'nt' and not demo else None
        except Exception:
            self.launcher = None
        self.whats_new = None       # 刚升级过：这次要弹出的更新公告
        self.upgrade_notice = None  # 工具升级后要重做替换：合并成一条提示（见 _upgrade_check）
        self._inc_plan = None       # 「一键替换」这次要改哪几项（后台算，见 _inc_plan_info）
        self._inc_plan_busy = False
        self._patch_need_full = ''  # 更新包装不上（需要完整安装包）的版本号：之后改走完整更新
        if not demo and os.name == 'nt':
            threading.Thread(target=self._check_env, daemon=True).start()
        threading.Thread(target=self._watch_game, daemon=True).start()
        if not demo:
            t = threading.Timer(3.0, lambda: self.check_app_update(auto=True))
            t.daemon = True
            t.start()
            self._init_whats_new()

    def _init_whats_new(self):
        """工具升级后（自动更新或手动换了 exe）第一次打开：从 GitHub 取这几版的更新说明，界面弹出公告。
        全新安装（还没有配置文件）不弹。"""
        last = self.cfg.get('last_version') or ''
        if last == VERSION:
            return
        cur = updates.parse_version(VERSION)
        upgraded = (updates.parse_version(last) < cur) if last else os.path.exists(self.cfg_path)
        try:
            self.cfg['last_version'] = VERSION
            self._save_cfg()
        except OSError:
            pass
        if not upgraded:
            return

        def run():
            try:
                notes = updates.release_notes(last, VERSION, f'Shadowverse-Toolbox/{VERSION}')
            except Exception as ex:
                self.log(f'取更新说明失败：{ex}', 'debug')
                return
            notes = [n for n in notes if n.get('notes')]
            if notes:
                with self.lock:
                    self.whats_new = {'from': last, 'to': VERSION, 'notes': notes}
                self.log(f'已更新到 v{VERSION}' + (f'（之前是 v{last}）' if last else ''), 'ok')

        threading.Thread(target=run, daemon=True).start()

    def diag(self):
        """只读的诊断报告（手机版由 svapp 换成真正的实现）。"""
        raise ApiError('电脑版没有诊断功能')

    def ack_whats_new(self):
        with self.lock:
            self.whats_new = None
        return self.state()

    # ------------------------------------------------------------ config / log
    def _load_cfg(self):
        cfg = {'game_dir': '', 'auto_rescan': True, 'swaps': []}
        try:
            with open(self.cfg_path, encoding='utf-8') as fp:
                cfg.update(json.load(fp))
        except Exception:
            pass
        if not cfg.get('parts_home'):
            for x in cfg.get('swaps', []):
                if len(x) > 2 and isinstance(x[2], list) and 'other' in x[2] and 'home' not in x[2]:
                    x[2].append('home')
            cfg['parts_home'] = 1
        cfg['swaps'] = [swap_record(*x) for x in swap_list(cfg.get('swaps', []))]
        # 2026-12-07 暗金卡框从总开关改成逐张选（frame_gold_cards）：旧开关作废、不自动全选
        # （总开关就是全选，没装风格的原版卡面也带暗金框，用户：「暗金框应该是每张卡区分」）
        cfg.pop('frame_gold', None)
        return cfg

    def _save_cfg(self):
        os.makedirs(self.data_dir, exist_ok=True)
        tmp = self.cfg_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fp:
            json.dump(self.cfg, fp, ensure_ascii=False, indent=1)
        os.replace(tmp, self.cfg_path)

    def _append_log_file(self, line):
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            if os.path.exists(self.log_file) and os.path.getsize(self.log_file) > 2 * 1024 * 1024:
                prev = self.log_file + '.old'
                try:
                    os.replace(self.log_file, prev)
                except OSError:
                    pass
            with open(self.log_file, 'a', encoding='utf-8') as fp:
                fp.write(line + '\n')
        except OSError:
            pass

    def log(self, text, level='info'):
        ts = time.strftime('%H:%M:%S')
        full_ts = time.strftime('%Y-%m-%d %H:%M:%S')
        with self.lock:
            self.log_seq += 1
            self.logs.append({'seq': self.log_seq, 't': ts, 'level': level, 'text': text})
            self._append_log_file(f'[{full_ts}] [{level}] {text}')
        try:
            print(f'[{level}] {text}', flush=True)
        except Exception:
            pass

    def _tracker_report(self):
        """导出日志里的记牌器状态：排查「用记牌器时卡顿」用。只写数量，不写卡组和牌的内容。"""
        if os.name != 'nt' or not self.sw or self.demo:
            return []
        if self.sw.is_intl():                   # 国际服：读内存的情况（类找到没有、缺哪个字段、扫描用时），不含牌
            m = self._trk_mem
            return [f'国际服记牌器: {m[1].stage} {m[1].info}' if m else '国际服记牌器: 这次没打开过']
        try:
            import ctypes
            import re as _re
            sw, c = self.sw, self.cfg.get('tracker') or {}
            u = ctypes.windll.user32
            out = [f'记牌器: 开关 {"开" if self.cfg.get("card_tracker") else "关"} / 游戏里 '
                   + ('还有会卡顿的旧补丁，要重新替换一次' if sw.tracker_outdated() else '2.6.7 以前的补丁' if sw.tracker_partial() else {True: '新补丁', False: '没装'}.get(sw.tracker_applied(), '看不出来'))
                   + f' / 小窗 {"开着" if trackerwin.find() else "没开"}，置顶 {c.get("top", True)}，不透明度 {c.get("alpha", 100)}，位置 {c.get("rect")}',
                   f'电脑: {os.cpu_count()} 线程，屏幕 {u.GetSystemMetrics(0)}×{u.GetSystemMetrics(1)}，120 帧 {bool(self.cfg.get("fps120"))}']
            p = sw.game_log_path()
            if p:
                st = os.stat(p)
                with open(p, 'rb') as fp:
                    t = fp.read(64 * 1024 * 1024)
                n = {k: len(_re.findall(v, t, _re.M)) for k, v in (
                    ('状态', rb'^Hand \d+ '), ('出牌', rb'^PlayCard'), ('抽牌明细', rb'^Card \d+ '), ('回牌库明细', rb'^(?:CardBack|DeckList) '), ('选卡组', rb'/deck/detail/\?hash='), ('普通日志', rb'^UnityEngine\.Debug:Log\('),
                    ('报错日志', rb'^UnityEngine\.Debug:LogError\('))}
                gpu = _re.search(rb'Renderer:\s*([^\r\n(]+)', t)
                out.append(f'游戏日志: {st.st_size >> 10} KB，最后写入 {time.strftime("%m-%d %H:%M:%S", time.localtime(st.st_mtime))}，'
                           + '，'.join(f'{k} {v} 次' for k, v in n.items())
                           + (f'，显卡 {gpu.group(1).decode("utf-8", "replace").strip()}' if gpu else ''))
            return out
        except Exception as ex:
            return [f'记牌器: 状态读不出来（{ex!r}）']

    def export_logs(self):
        """导出最近日志文本（包含环境摘要、当前会话内存日志与磁盘历史日志尾部）。"""
        import platform
        with self.lock:
            mem = list(self.logs)
            game_dir = self.cfg.get('game_dir') or ''
            sw = self.sw
            applied = len(sw.state.get('applied') or []) if sw else 0
            swaps = len(self.cfg.get('swaps') or [])
            last_stats = dict(getattr(sw, 'last_stats', None) or {}) if sw else {}
        hdr = [
            f'=== {APP_NAME} v{VERSION} 日志导出 ===',
            f'导出时间: {time.strftime("%Y-%m-%d %H:%M:%S")}',
            f'系统平台: {platform.platform()} ({os.name})',
            f'数据目录: {self.data_dir}',
            f'游戏目录: {game_dir or "（未设置）"}',
            f'方案统计: 待应用换皮 {swaps} 组 / 已应用 {applied} 组',
        ]
        if last_stats:
            hdr.append(f'最近一次替换统计: {json.dumps(last_stats, ensure_ascii=False)}')
        hdr += self._tracker_report()
        parts = ['\n'.join(hdr)]
        hist_lines = []
        for p in (self.log_file + '.old', self.log_file, os.path.join(self.data_dir, 'app.log')):
            if os.path.isfile(p):
                try:
                    with open(p, 'r', encoding='utf-8', errors='replace') as fp:
                        tail = deque(fp, maxlen=1200)
                    if tail:
                        hist_lines.append(f'--- 文件 {os.path.basename(p)} (最近 {len(tail)} 行) ---')
                        hist_lines.extend(line.rstrip('\r\n') for line in tail)
                except OSError:
                    pass
        if hist_lines:
            parts.append('\n'.join(hist_lines))
        mem_lines = ['--- 当前会话日志 ---'] + [
            f'[{x["t"]}] [{x["level"]}] {x["text"]}' for x in mem
        ]
        parts.append('\n'.join(mem_lines))
        return '\n\n'.join(parts) + '\n'

    def _watch_game(self):
        last_fs_heal = 0.0
        while not self.quit_event.is_set():
            if not self.demo and self.is_phone() and time.monotonic() - last_fs_heal >= 12.0:
                last_fs_heal = time.monotonic()
                try:
                    gamefs._ensure_android_fs()
                except Exception:
                    pass
            name = None if self.demo else game_running()
            with self.lock:
                exited = False
                if name != self.running:
                    exited = bool(self.running) and not name
                    self.running = name
                    if name:
                        busy = bool(self.task) and self.task.get('kind') == 'intlkey'
                        if not busy:            # 取口令时游戏是我们自己启动的，不用提示退出
                            self.log(f'检测到游戏正在运行（{name}），' + (
                                ('游戏关闭（从最近任务里划掉）后才能替换/还原，可以在工具里选等它关闭后自动开始'
                                 if self.is_phone() else '游戏关闭后才能替换/还原，可以在工具里选等它关闭后自动开始')
                                if self.can_wait else '替换/还原前请先退出游戏'), 'warn')
                    elif self.sw:
                        self.log('游戏已退出', 'info')
                        try:
                            self._check_played_dir()        # 游戏刚写了新日志：看它这次跑的是不是工具选的那一份
                        except Exception:
                            pass
                if name:
                    self.gone_rounds, self.gone_since = 0, None
                else:
                    self.gone_rounds += 1
                    self.gone_since = self.gone_since or time.time()
                p = self.pending
                if p and p.get('closing') and name and time.time() - p.get('closing_at', p['since']) > 30:
                    # 2026-12-11 复核：点了「现在关闭游戏」30 秒游戏还在，别一直显示「正在关闭游戏」，退回普通等待并提示手动关
                    p['closing'] = False
                    p['close_failed'] = True
                    how = ('请从最近任务里划掉游戏（或在系统设置里强行停止；开了应用双开的话，另一份游戏也要关掉）'
                           if self.is_phone() else '请手动关闭游戏')
                    self.log(f'游戏 30 秒还没关掉（{name}），{how}，关掉后会自动{p["label"]}', 'warn')
            # 2026-12-13 游戏开着时工具不打开资源索引（meta）：游戏登录同步资源清单时要整理数据库（VACUUM），
            # 这时别的程序开着 meta 就会同步失败，游戏留下标记、下次启动把索引清空（要求重新下载约 31.5 GB）。
            # 以前每 20 秒探测一次（_probe_game_update，2.5.5 加的），游戏改了 meta 就立刻去读，正好撞上同步。
            # 现在游戏开着时一律用缓存，退出后再完整检查（_check_after_exit）。
            if self.sw:
                self.sw.hold_meta = bool(name)
                if name:
                    self.sw.stop_classic_bg()       # 打开游戏了：后台的一代生成让出来
            if exited and self.sw and str(self.game_error or '').startswith('读取皮肤列表失败'):
                # 游戏运行中打开工具、皮肤列表没读出来（比如游戏正好在写资源索引）：游戏退出后自动重读，不用重开工具
                try:
                    self._start_catalogue(False)
                except Exception as ex:
                    self.log(f'游戏退出后重读皮肤列表失败：{ex}', 'debug')
            if exited:
                self.refresh_meta()
                self.keep_fps()
                self._backup_game_logs()
                self._exit_check_due = True
            if (not name and self._exit_check_due and not self.pending and self.gone_rounds >= 2
                    and time.time() - (self.gone_since or time.time()) >= 8):
                # 和待办一样等游戏确实关了（躲开更新后游戏自己重启的空档）；有待办时由待办去替换，这里不重复
                self._exit_check_due = False
                self._check_after_exit()
                self._kick_classic_bg(self.sw)
            if (not name and self.pending and self.gone_rounds >= 2
                    and time.time() - (self.gone_since or time.time()) >= 8):
                # 放在退出后的收尾（资源索引、120 帧、备份日志）之后：先让这些做完，替换再开始，免得互相占着任务。
                # 2026-12-11 复核：连续几轮、前后至少 8 秒都没看到游戏进程才开始，躲开游戏自己重启、启动器拉起游戏之间的空档
                self._run_pending()
            self.quit_event.wait(4)

    GAME_LOG_KEEP = 30

    def _backup_game_logs(self):
        """游戏只留最近两次启动的日志（Player.log / Player-prev.log），被踢回标题后重开两次就没了。
        游戏退出时和工具启动时各存一份到 数据目录/gamelogs，文件名是日志最后写入的时间，同一份不重复存。
        2026-12-04 用户：「匹配到人了突然报错然后就被踢到标题」，出事那局的日志已经被覆盖，查不到原因。"""
        if self.demo or sys.platform != 'win32':
            return []
        import shutil
        found = self._player_logs()
        out_dir = self._gamelogs_dir()
        saved = []
        try:
            for p, tag in found:
                st = os.stat(p)
                if st.st_size < 1024:
                    continue
                name = time.strftime('%Y%m%d-%H%M%S', time.localtime(st.st_mtime)) + f'_{tag}.log'
                dst = os.path.join(out_dir, name)
                if os.path.exists(dst):
                    continue
                os.makedirs(out_dir, exist_ok=True)
                shutil.copyfile(p, dst)
                saved.append(dst)
            if saved:
                logs = sorted(f for f in os.listdir(out_dir) if f.endswith('.log'))
                for f in logs[:-self.GAME_LOG_KEEP]:
                    try:
                        os.remove(os.path.join(out_dir, f))
                    except OSError:
                        pass
                self.log(f'已备份游戏日志 {len(saved)} 份到 {out_dir}', 'debug')
        except OSError as ex:
            self.log(f'备份游戏日志失败：{ex}', 'debug')
        self._refresh_checkup_alert()
        return saved

    @staticmethod
    def _player_logs():
        """游戏自己的日志 [(路径, '国服'|'国际服')]：LocalLow 下的 Player.log / Player-prev.log（只读）。"""
        if sys.platform != 'win32':
            return []
        import glob
        low = os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow')
        found = [(p, '国服') for p in glob.glob(os.path.join(low, 'netease', '*', 'Player*.log'))
                 if '影之诗' in p or 'shadowverse' in p.lower()]
        found += [(p, '国际服') for p in glob.glob(os.path.join(low, 'Cygames', 'ShadowverseWB', 'Player*.log'))]
        return found

    def _gamelogs_dir(self):
        return os.path.join(self.data_dir, 'gamelogs')

    # ------------------------------------------------------------ 体检（2026-12-14）
    # 用户出问题（匹配后被踢回标题、游戏突然要重新下载约 30GB、替换不生效）时一屏看清游戏现在的状态，一键导出报告发给作者。
    # 体检只读：不写游戏文件。资源索引（meta）只在游戏没开时以只读方式打开（游戏开着时打开会撞上游戏同步，见 _watch_game）。
    def _refresh_checkup_alert(self):
        """最近一次游戏的日志里有已知错误时记一条横幅提示（界面按内容记住关没关过，新的才弹）。"""
        if self.demo or sys.platform != 'win32':
            return
        try:
            alert = checkupmod.alert_for(self._log_scanner.sessions(self._gamelogs_dir(), limit=3))
        except Exception as ex:
            self.log(f'检查游戏日志里的错误时出错：{ex}', 'debug')
            return
        with self.lock:
            self.checkup_alert = alert

    def _tool_logs(self):
        return [self.log_file + '.old', self.log_file]

    def _checkup_sessions(self):
        """gamelogs 里最近的游戏（旧的在前），每次都标上「那时工具是否刚替换过」。"""
        sessions = self._log_scanner.sessions(self._gamelogs_dir())
        applies = checkupmod.apply_times(self._tool_logs())
        t = (self.sw.state.get('time') if self.sw and not self.demo else None)
        if t and not any(abs(a[0] - t) < 120 for a in applies):
            applies = sorted(applies + [(float(t), '替换')])         # 工具日志被清过时用替换记录里的时间兜底
        return checkupmod.annotate(sessions, applies), applies

    def _checkup_files(self, sw, rows):
        """写进游戏的文件：(总数, 还在几个, [被游戏换回/删掉的资源名], 其中写大的几个)。rows 为 None 时不看资源索引。"""
        from .core import sha1
        files = dict(sw.state.get('files') or {})
        kept, lost, grown = 0, [], 0
        for h, rec in files.items():
            name = rec.get('name') or h
            if rec.get('size'):
                grown += 1
            if rows is not None:
                r = rows.get(rec.get('name'))
                if r is not None and r.get('h') != h:
                    lost.append(name)            # 游戏下载了新版资源、索引改指别的文件：写过的那份游戏不再用
                    continue
            p = sw._path(h)
            st = rec.get('stat')
            try:
                key = gamefs.FS.stat_key(p)
                if st and key and list(key) == list(st):
                    kept += 1                    # 修改时间和大小都和写完时一样，不用读整个文件
                    continue
                same = bool(key) and sha1(gamefs.FS.read(p)) == rec.get('new')
            except OSError:
                same = False
            if same:
                kept += 1
            else:
                lost.append(name)
        return len(files), kept, lost, grown

    def _checkup_plan_counts(self):
        """当前生效（已经写进游戏）的方案，按功能列出：['主战者换皮 3 组', …]。"""
        out = []

        def add(n, txt):
            if n:
                out.append(txt.format(n=n))
        add(len(self._applied()), '主战者换皮 {n} 组')
        add(len(self._classic_applied()), '一代主战者 {n} 位')
        add(len(self._mods_applied()), '第三方 Mod {n} 个')
        add(len(self._home_applied()), '主页插画 {n} 张')
        add(len(self._sleeve_applied()), '卡背 {n} 个')
        add(len(self._card_art_applied()), '卡面异画 {n} 张')
        add(len(self._card_style_applied()), '卡牌风格 {n} 张')
        add(len(self._frame_gold_applied()), '暗金卡框 {n} 张')
        add(len(self._card_setfx_applied()), '兑换券入场特效 {n} 张')
        add(len(self._card_faces_applied()), '卡面互换 {n} 张')
        add(len(self._custom_cards_applied()), '自定义卡面 {n} 张')
        add(len(self._names_applied()), '卡牌改名 {n} 张')
        add(len(self._foil_scenes_applied()), '普卡显示为闪卡 {n} 个场景')
        add(len(self._stages_applied()), '战场背景 {n} 个场地')
        add(len(self._stage_swaps_applied()), '场景互换 {n} 个场地')
        add(len(self._avatar_applied()), '乐园小人 {n} 项')
        return out

    @staticmethod
    def _ck(label, status, value='', hint='', lst=None):
        """体检的一行：status 是 ok 正常 / warn 注意 / bad 有问题 / off 没有或不适用 / info 只是说明。"""
        d = {'label': label, 'status': status, 'value': value, 'hint': hint}
        if lst:
            d['list'] = list(lst)
        return d

    def _ck_code_patches(self, sw):
        """卡面异画补丁、诊断补丁（读游戏代码文件，只读）。返回 (行列表, 诊断补丁是否打开着)。"""
        ck = self._ck
        items, diag_on = [], bool(self.cfg.get('diag_battle'))
        intl_game = sw.is_intl()
        mod = sw._code_patch()
        try:
            sts = mod.status(sw.data_dir)
        except Exception as ex:
            sts, err = [], str(ex)
        else:
            err = ''
        act = None
        if sts:
            act_path = hotfix._active_copy([x['path'] for x in sts]) if mod is hotfix else sts[0]['path']
            act = next((x for x in sts if x['path'] == act_path), sts[0])
        # 卡面异画补丁：上次替换选了异画（或卡面互换里用了异画）才需要
        st0 = sw.state
        want = bool(st0.get('card_art')) or any(isinstance(x, (list, tuple)) and len(x) > 3 and x[3]
                                                for x in st0.get('card_faces') or [])
        label = '卡面异画补丁'
        cs = act.get('state') if act else 'unknown'
        why = (act.get('why') if act else '') or err
        if not act:
            items.append(ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                            '找不到游戏代码文件' + (f'（{err}）' if err else '')))
        elif cs == 'patched':
            items.append(ck(label, 'ok', '正常', '' if want else '现在的方案里没有异画，这个补丁不影响游戏'))
        elif cs == 'partial':
            items.append(ck(label, 'bad', '已损坏', '只打上了一部分。点「一键替换」重新打；还不行就导出体检报告发给作者'))
        elif cs == 'orig':
            items.append(ck(label, 'warn' if want else 'off', '已过期' if want else '未打',
                            '游戏更新换掉了代码文件，异画卡的人物动画会变回普通版。点「一键替换」重新打上' if want else ''))
        else:
            items.append(ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                            f'认不出这一版游戏代码（{why or "原因不明"}）' if want else ''))
        # 普卡显示为闪卡补丁（2026-12-16：国服改热更新程序集，电脑国际服改 GameAssembly.dll ⑦，手机国际服没有）
        label = '普卡显示为闪卡补丁'
        want_sc = norm_foil_scenes(st0.get('foil_scenes'))
        set_sc = norm_foil_scenes(self.cfg.get('foil_scenes'))
        fs = act.get('foil') if act else 'unknown'
        have_sc = norm_foil_scenes(act.get('foil_scenes')) if act else []
        sc_txt = '、'.join(FOIL_SCENE_LABELS.get(x, x) for x in (want_sc or set_sc))
        if not sw._can_foil():
            items.append(ck(label, 'off', '不支持', '手机版国际服暂不支持' if set_sc else ''))
        elif not want_sc and not set_sc and fs in ('orig', 'unknown'):
            items.append(ck(label, 'off', '未打', ''))
        elif fs == 'patched' and want_sc and have_sc == want_sc and set_sc == want_sc:
            items.append(ck(label, 'ok', '正常', f'生效场景：{sc_txt}'))
        elif fs == 'partial':
            items.append(ck(label, 'bad', '已损坏', '只打上了一部分。点「一键替换」重新打；还不行就导出体检报告发给作者'))
        elif fs == 'unknown':
            items.append(ck(label, 'bad', '已损坏',
                            f'认不出这一版游戏代码（{(act.get("foil_why") if act else "") or "原因不明"}）'))
        elif set_sc != want_sc:
            items.append(ck(label, 'warn', '已过期', '设置改了，点「一键替换」后生效'))
        else:
            items.append(ck(label, 'warn', '已过期',
                            f'游戏更新换掉了代码文件，{sc_txt}里的普卡不再显示成闪卡。点「一键替换」重新打上'))
        # 诊断补丁（设置里「诊断：记录开局被踢的原因」，只有国服有）
        label = '诊断补丁（记录开局被踢的原因）'
        want = bool(self.cfg.get('diag_battle'))
        if intl_game:
            items.append(ck(label, 'off', '未打', '国际服没有这个补丁'))
            return items, False
        have = None if act is None or (act.get('evo') == 'unknown' and not act.get('diag')) else bool(act.get('diag'))
        old = bool(have and act.get('evo') == 'patched' and act.get('evo_ver', hotfix.EVO_VER) < hotfix.EVO_VER)
        diag_on = want or bool(have)
        if have is None:
            items.append(ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                            '读不出游戏代码，判断不了有没有打上' if want else ''))
        elif have and want and not old:
            items.append(ck(label, 'ok', '正常（已打开）',
                            '开局被踢回标题时会把原因写进游戏日志。查完原因可以点下面的「关掉诊断补丁」'))
        elif have and want:
            items.append(ck(label, 'warn', '已过期', '工具更新了诊断补丁，点「一键替换」换成新版'))
        elif have:
            items.append(ck(label, 'warn', '已过期', '设置里已经关了，点「一键替换」后才会从游戏代码里去掉'))
        elif want:
            items.append(ck(label, 'warn', '已过期',
                            '设置里打开了，但游戏代码里没有（还没替换，或者被游戏更新覆盖了）。点「一键替换」打上'))
        else:
            items.append(ck(label, 'off', '未打', ''))
        return items, diag_on

    def _ck_fps(self):
        try:
            f = self.refresh_fps()
        except Exception as ex:
            f = {'state': 'unknown', 'error': str(ex)}
        want = self.cfg.get('fps120')
        label = '120 帧补丁'
        if not f:
            return self._ck(label, 'off', '未打', '')
        st = f.get('state')
        if st == '120':
            return self._ck(label, 'ok', '正常（120 帧）', '')
        if st == '60':
            if want:
                tip = ('退出游戏后工具会自动重新打上' if self.cfg.get('auto_rescan', True)
                       else '到「设置」里重新打开「120 帧」开关')
                return self._ck(label, 'warn', '已过期', f'游戏更新把 120 帧补丁覆盖了，{tip}')
            return self._ck(label, 'off', '未打', '')
        if st == 'mixed':
            return self._ck(label, 'bad', '已损坏', '只有一部分游戏代码副本打上了。到「设置」里把「120 帧」关掉再打开')
        return self._ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                        f'认不出这一版游戏代码（{f.get("error") or "原因不明"}）' if want else '')

    def checkup(self):
        """体检：游戏、工具的改动、别的 Mod、最近的游戏。只读。返回给界面的字典（render_text 能写成文本）。"""
        with self._checkup_lock:
            return self._checkup()

    def _checkup(self):
        ck = self._ck
        demo, phone = self.demo, self.is_phone()
        sw = None if demo else self.sw
        # 体检只读进程状态：不能用 _game_busy()（它会改写 self.running，游戏刚退出时点体检，监视线程就漏掉这次退出的收尾）
        try:
            name = None if demo else game_running()
        except Exception:
            name = None
        # 游戏开着（或刚退出、后台还没放开）时不打开资源索引
        meta_ok = bool(sw) and not name and not getattr(sw, 'hold_meta', False)
        res = {'time': time.time(), 'version': VERSION, 'demo': demo, 'phone': phone, 'running': name,
               'sections': []}
        held = '游戏运行中，退出后再检查'
        held_tip = '游戏开着时工具不读资源索引：正好碰上游戏整理索引的话，游戏下次启动会要求重新下载约 30 GB'

        # 1. 游戏
        items = []
        gdir = self.cfg.get('game_dir') or ''
        if demo:
            items.append(ck('游戏', 'info', '演示模式下不检查'))
        else:
            items.append(ck('游戏目录', 'ok' if sw else 'bad', gdir or '未设置',
                            '' if sw else (self.game_error or '在顶部选好影之诗的安装目录')))
            if sw:
                kind = {'cn': '国服', 'intl': '国际服'}.get(game_kind(gdir) if not phone else 'cn', '认不出')
                if phone:
                    kind = '手机版（' + ('国际服' if sw.is_intl() else '国服') + '）'
                items.append(ck('版本', 'info', kind))
                pd = self._check_played_dir()
                if pd:
                    items.append(ck('游戏实际运行的目录', 'bad', pd,
                                    '和工具选的不是同一份：替换写在没在用的那一份上，游戏里看不到效果。'
                                    '在顶部点「更换」选这个目录，再「一键替换」'))
                elif not phone:
                    items.append(ck('游戏实际运行的目录', 'ok', '和工具选的一致'))
            items.append(ck('游戏进程', 'warn' if name else 'ok', f'正在运行（{name}）' if name else '没在运行',
                            '替换、还原要等游戏关闭后进行' if name else ''))
            if not sw:
                items.append(ck('资源索引', 'off', '没有选游戏目录'))
            elif not meta_ok:
                items.append(ck('资源索引', 'warn', held if name else '游戏刚退出，几秒后点「重新检查」', held_tip))
            else:
                self.refresh_meta()
                m = dict(self.meta_info or {})
                if m.get('unreadable'):
                    items.append(ck('资源索引', 'bad', '读不出来',
                                    f'{m.get("error") or "原因不明"}。先完全退出游戏再点「重新检查」；还不行就导出体检报告发给作者'))
                elif m.get('broken'):
                    gb = m.get('needGb', 0)
                    tip = (f'下次启动游戏会要求重新下载约 {gb} GB。'
                           + ('没有找到可用的索引备份，只能在游戏里重新下载。' if not m.get('canRestore') else
                              '缓存文件都还在。游戏上次登录时同步资源清单失败了，现在恢复会被游戏再次清掉：先启动一次游戏，'
                              '出现下载提示时直接关掉（不要下载），再回工具点顶部的「一键恢复」。' if m.get('syncFailed') else
                              '缓存文件都还在，点顶部的「一键恢复」就行，不用重新下载。'))
                    items.append(ck('资源索引', 'bad', '被游戏清空了', tip))
                else:
                    gb = m.get('needGb', 0) or 0
                    items.append(ck('资源索引', 'ok', '正常' + (f'（游戏里还有约 {gb} GB 资源没下载）' if gb >= 1 else '')))
            if sw and not phone:
                try:
                    sf = sw.last_sync_failed()          # 读游戏自己的 Player.log（只读）
                except Exception:
                    sf = None
                if sf:
                    items.append(ck('上次登录的资源同步', 'bad', '失败了',
                                    '游戏上次登录时同步资源清单失败、之后没进过主页。这种情况下次启动游戏会把资源索引清空，'
                                    '要求重新下载约 30 GB。先别重新下载：启动一次游戏，出现下载提示时直接关掉，'
                                    '再回工具看顶部有没有「一键恢复」'))
                elif sf is False:
                    items.append(ck('上次登录的资源同步', 'ok', '正常'))
        res['sections'].append({'key': 'game', 'title': '游戏', 'items': items})

        # 2. 工具的改动
        items = []
        plan = self._checkup_plan_counts()
        items.append(ck('生效的方案', 'info' if plan else 'off',
                        f'共 {len(plan)} 类' if plan else '没有（游戏里是原版）', '', plan))
        try:
            dirty = bool(self.state().get('dirty'))
        except Exception:
            dirty = False
        items.append(ck('设置有没有改了还没替换', 'warn' if dirty else 'ok', '有改动还没替换' if dirty else '没有',
                        '点「一键替换」把改动写进游戏' if dirty else ''))
        if demo:
            items.append(ck('写进游戏的文件', 'info', '演示模式下不检查'))
        elif sw:
            rows = None
            if meta_ok:
                try:
                    rows = sw._rows()
                except Exception:
                    rows = None
            try:
                total, kept, lost, grown = self._checkup_files(sw, rows)
            except Exception as ex:
                total, kept, lost, grown = -1, 0, [], 0
                items.append(ck('写进游戏的文件', 'bad', '检查出错', str(ex)))
            if total == 0:
                items.append(ck('写进游戏的文件', 'off', '没有'))
            elif total > 0:
                txt = f'共 {total} 个：还在 {kept} 个，被游戏换回 {len(lost)} 个'
                tip = (f'其中 {grown} 个比原文件大。' if grown else '') + (
                    '游戏更新会把替换过的文件换回原版，点「一键替换」重新替换' if lost else '')
                if rows is None and meta_ok is False:
                    tip += ('；' if tip else '') + '游戏开着，没看资源索引，只核对了文件内容'
                items.append(ck('写进游戏的文件', 'warn' if lost else 'ok', txt, tip,
                                lost[:12] + ([f'…等 {len(lost)} 个'] if len(lost) > 12 else [])))
        # 替换是否最新（游戏开着时只给上次检查的结果，免得打开资源索引）
        if demo or meta_ok:
            try:
                need, why = self._needs_update(self._engine_swaps())
                if not demo:
                    self._set_health(need, why)
                items.append(ck('替换是否最新', ('bad' if str(why).startswith('游戏') else 'warn') if need else 'ok',
                                '需要重新替换' if need else '最新', why if need else ''))
            except Exception as ex:
                items.append(ck('替换是否最新', 'bad', '检查出错', str(ex)))
            if sw:
                try:
                    stale = bool(sw.logic_stale())
                except Exception:
                    stale = False
                items.append(ck('替换方式', 'warn' if stale else 'ok', '已过期' if stale else '正常',
                                '工具更新了替换方式，点「一键替换」重新替换一次' if stale else ''))
        elif sw:
            h = dict(self.health or {})
            if h:
                items.append(ck('替换是否最新', 'warn' if h.get('need') else 'ok',
                                ('需要重新替换' if h.get('need') else '最新') + f'（{checkupmod.fmt_time(h.get("time"))} 检查的）',
                                (h.get('reason') or '') + '。' + held if h.get('need') else held))
            else:
                items.append(ck('替换是否最新', 'warn', held, held_tip))
        diag_on = bool(self.cfg.get('diag_battle'))
        if demo:
            items.append(ck('游戏代码补丁', 'info', '演示模式下不检查', '卡面异画补丁、120 帧补丁、诊断补丁'))
        elif sw:
            try:
                rows_p, diag_on = self._ck_code_patches(sw)
                items += rows_p
            except Exception as ex:
                items.append(ck('游戏代码补丁', 'bad', '检查出错', str(ex)))
            items.append(self._ck_fps())
        res['diagOn'] = diag_on
        res['sections'].append({'key': 'tool', 'title': '工具的改动', 'items': items})

        # 3. 别的 Mod
        items = []
        if demo:
            items.append(ck('别的 Mod', 'info', '演示模式下不检查'))
        elif not sw:
            items.append(ck('别的 Mod', 'off', '没有选游戏目录'))
        elif self.foreign_checked is None:
            items.append(ck('别的 Mod', 'info', '还在核对', '打开工具后要十几秒（第一次更久），稍后点「重新检查」'))
        else:
            fo = dict(self.foreign_info or {})
            ew = fo.get('elsewhere')
            if not fo.get('n') and not ew:
                items.append(ck('别的 Mod', 'ok', '没有发现', f'{checkupmod.fmt_time(self.foreign_checked)} 核对的'))
            if fo.get('n'):
                who = list(fo.get('skins') or []) + (['游戏主数据'] if fo.get('master') else [])
                hint = ('涉及下面这些主战者。可以「导出成 Mod」保存，或如果以前用本工具换过，先「导入之前的替换记录」；'
                        '国际服暂不支持无备份时自动下载原版' if sw.is_intl()
                        else '涉及下面这些主战者。想换回原版点顶部的「一键还原原版」；想留着可以先「导出成 Mod」')
                items.append(ck('别的 Mod', 'warn', f'{fo["n"]} 个文件被改过、工具里没有记录（可能是别的 Mod）', hint, who))
            if ew:
                who = list(ew.get('skins') or []) + (['游戏主数据'] if ew.get('master') else [])
                items.append(ck('之前替换的文件', 'warn', f'{ew.get("n", 0)} 个文件是本工具之前替换的',
                                f'记录在「{ew.get("dir")}」，当前数据目录里没有。点顶部的「导入之前的替换记录」后就能照常还原和替换', who))
        res['sections'].append({'key': 'mods', 'title': '别的 Mod', 'items': items})

        # 4. 最近的游戏
        items = []
        if demo:
            items.append(ck('游戏日志', 'info', '演示模式下不检查'))
        elif phone or sys.platform != 'win32':
            items.append(ck('游戏日志', 'off', '手机版读不到游戏日志'))
        else:
            sessions, applies = self._checkup_sessions()
            if applies:
                items.append(ck('工具上次替换/还原', 'info', checkupmod.fmt_time(applies[-1][0]), applies[-1][1]))
            if not sessions:
                items.append(ck('游戏日志', 'info', '还没有备份',
                                f'游戏退出后工具会把游戏日志备份到 {self._gamelogs_dir()}（留 {self.GAME_LOG_KEEP} 份）'))
            else:
                n_kick = sum(len(s['kicks']) for s in sessions)
                n_sync = sum(1 for s in sessions if s['sync'])
                st = 'ok' if not (n_kick or n_sync) else 'bad'
                items.append(ck(f'最近 {len(sessions)} 次游戏', st,
                                ('没有发现已知错误' if st == 'ok' else
                                 '、'.join(x for x in (f'开局被踢 {n_kick} 次' if n_kick else '',
                                                      f'资源同步失败 {n_sync} 次' if n_sync else '') if x)),
                                f'{checkupmod.fmt_time(sessions[0]["time"])} 到 {checkupmod.fmt_time(sessions[-1]["time"])}'
                                f'（按游戏退出的时间）'))
                shown = 0
                for s in reversed(sessions):
                    probs = checkupmod.session_problems(s)
                    if not probs:
                        continue
                    kinds = []
                    for k, _ in probs:
                        if checkupmod.KIND_LABEL[k] not in kinds:
                            kinds.append(checkupmod.KIND_LABEL[k])
                    items.append(ck(f'{checkupmod.fmt_time(s["time"])} 退出的那次游戏', 'bad', '、'.join(kinds),
                                    checkupmod.apply_note(s), [t for _, t in probs]))
                    shown += 1
                    if shown >= 12:
                        break
        res['sections'].append({'key': 'games', 'title': '最近的游戏', 'items': items})

        n_bad = sum(1 for sec in res['sections'] for it in sec['items'] if it['status'] == 'bad')
        n_warn = sum(1 for sec in res['sections'] for it in sec['items'] if it['status'] == 'warn')
        res['level'] = 'bad' if n_bad else 'warn' if n_warn else 'ok'
        res['summary'] = (f'发现 {n_bad} 个问题' + (f'、{n_warn} 处要注意' if n_warn else '') if n_bad else
                          f'{n_warn} 处要注意' if n_warn else '没有发现问题')
        res['canRevert'] = bool(not demo and sw and (self._applied_all() or self._classic_applied())) or bool(
            demo and self.demo_applied)
        res['alert'] = dict(self.checkup_alert) if self.checkup_alert else None
        res['text'] = checkupmod.render_text(res, APP_NAME)
        return res

    def checkup_zip(self):
        """导出体检报告：体检结果 + 工具最近日志 + 最近几份游戏日志，打成一个 zip。返回 (zip 字节, 文件名, 体检结果)。"""
        res = self.checkup()
        logs = []
        if not self.demo and sys.platform == 'win32' and not self.is_phone():
            d = self._gamelogs_dir()
            try:
                names = sorted(f for f in os.listdir(d) if f.endswith('.log'))[-5:]
            except OSError:
                names = []
            logs += [(f, os.path.join(d, f)) for f in names]
            for p, tag in self._player_logs():             # 游戏自己的日志（可能还没备份的这一次），只读
                logs.append((f'当前_{tag}_{os.path.basename(p)}', p))
        data = checkupmod.build_zip(res['text'], self.export_logs(), logs)
        name = f'影之诗工具箱体检-{time.strftime("%Y%m%d-%H%M%S")}.zip'
        return data, name, res

    def checkup_save(self):
        """手机版导出：zip 存到手机的「下载」文件夹（外壳只能分享文字，分享的是体检报告文本）。"""
        data, name, res = self.checkup_zip()
        path = ''
        if self.is_phone():
            d = '/storage/emulated/0/Download'
            path = f'{d}/{name}'
            try:
                gamefs.FS.makedirs(d)
                gamefs.FS.write_atomic(path, data)
            except Exception as ex:
                path = ''
                self.log(f'体检报告没能存到下载文件夹：{ex}', 'warn')
        else:
            raise ApiError('电脑版请用「导出体检报告」下载')
        if path:
            self.log(f'已导出体检报告：{path}', 'ok')
        return {'path': path, 'text': res['text']}

    # ------------------------------------------------------------ state
    def _applied_all(self):
        if self.demo:
            return list(self.demo_applied)
        if not self.sw:
            return []
        return [list(x) for x in self.sw.state.get('applied', [])]

    def _applied(self):
        """已生效的主战者换皮（不含主页插画替换；被主页插画替换占用的「主页」部分按方案里的显示）。"""
        plan = {(a, b): parts for a, b, parts in swap_list(self.cfg.get('swaps', []))}
        homes = {a for a, _ in self._home_pairs()}
        out = []
        for a, b, parts in swap_list(self._applied_all()):
            if parts in (('home',), SLEEVE_PARTS) or str(b).startswith(thirdmod.MOD_PREFIX):
                continue
            if a in homes and (a, b) in plan:
                parts = plan[(a, b)]
            out.append(swap_record(a, b, parts))
        return out

    def _home_applied(self):
        return [[a, b] for a, b, parts in swap_list(self._applied_all()) if parts == ('home',)]

    def _sleeve_pairs(self):
        """卡背替换方案 [(目标卡背, 来源卡背)]（cfg['sleeves']）。"""
        out, seen = [], set()
        for x in self.cfg.get('sleeves') or []:
            a, b = str(x[0]), str(x[1])
            if a and b and a != b and a not in seen:
                seen.add(a)
                out.append((a, b))
        return out

    def _sleeve_applied(self):
        return [[a, b] for a, b, parts in swap_list(self._applied_all()) if parts == SLEEVE_PARTS]

    def _home_pairs(self):
        out, seen = [], set()
        for x in self.cfg.get('home_swaps') or []:
            a, b = str(x[0]), str(x[1])
            if a and b and a != b and a not in seen:
                seen.add(a)
                out.append((a, b))
        return out

    def _mods_dir(self):
        return os.path.join(self.data_dir, 'mods')

    def _mods_plan(self):
        """第三方 Mod 方案 [(目标皮肤 ID, mod_id, parts_tuple_or_None)]。"""
        out, seen = [], set()
        mdir = self._mods_dir()
        for x in self.cfg.get('mods') or []:
            try:
                a = str(x.get('target', '') if isinstance(x, dict) else x[0])
                mid = thirdmod.norm_mod_id(x.get('modId', '') if isinstance(x, dict) else x[1])
                raw_p = x.get('parts') if isinstance(x, dict) else (x[2] if len(x) > 2 else None)
            except (IndexError, TypeError, AttributeError):
                continue
            m = thirdmod.load_mod(mdir, mid) if a and mid and a not in seen else None
            if not m or thirdmod.mod_kind(m) == 'sleeve':      # 卡背 Mod 在「卡背」页里选，不当主战者来源
                continue
            seen.add(a)
            out.append((a, mid, norm_parts(raw_p)))
        return out

    def _mods_applied(self):
        return [
            {'target': a, 'modId': str(b)[len(thirdmod.MOD_PREFIX):], 'parts': list(parts) if parts else None}
            for a, b, parts in swap_list(self._applied_all())
            if str(b).startswith(thirdmod.MOD_PREFIX) and parts != SLEEVE_PARTS
        ]

    def _mod_name(self, mod_id):
        m = thirdmod.load_mod(self._mods_dir(), mod_id)
        return m['name'] if m else str(mod_id)

    def mods_payload(self):
        mdir = self._mods_dir()
        items = []
        for m in thirdmod.list_mods(mdir):
            items.append({
                'id': m['id'],
                'name': m['name'],
                'kind': thirdmod.mod_kind(m),          # 'leader' 主战者 / 'sleeve' 卡背（卡背 Mod 在「卡背」页里用）
                'author': m.get('author') or '',
                'origId': m['orig_id'],
                'origName': self._name(m['orig_id']) if m.get('orig_id') else '',
                'cats': m.get('cats') or {},
                'assetCount': m.get('asset_count', 0),
                'unmatchedCount': m.get('unmatched_count', 0),
                'unmatched': m.get('unmatched') or [],
                'thumbUrl': f'/img/mod/{m["id"]}' if m.get('thumb') else '',
                'made': m.get('made', ''),
            })
        return {'mods': items}

    def _engine_swaps(self):
        """交给替换引擎的完整方案：主战者换皮 + 第三方 Mod + 主页插画替换 + 卡背。
        同一个目标皮肤同时选了第三方 Mod 时以第三方 Mod 为准；主页插画冲突以「主页插画」为准。"""
        homes = self._home_pairs()
        targets = {a for a, _ in homes}
        mods_p = self._mods_plan()
        mod_targets = {a for a, _, _ in mods_p}
        out = []
        for a, b, parts in swap_list(self.cfg.get('swaps', [])):
            if a in mod_targets:
                continue
            if a in targets and (parts is None or 'home' in parts):
                keep = [k for k in (parts or PART_KEYS) if k != 'home']
                if not keep:
                    continue
                a, b, parts = swap_list([(a, b, keep)])[0]
            out.append((a, b, parts))
        for a, mid, parts in mods_p:
            if a in targets and (parts is None or 'home' in parts):
                keep = [k for k in (parts or PART_KEYS) if k != 'home']
                if not keep:
                    continue
                parts = tuple(keep)
            out.append((a, thirdmod.MOD_PREFIX + mid, parts))
        out += [(a, b, ('home',)) for a, b in homes]
        out += [(a, b, SLEEVE_PARTS) for a, b in self._sleeve_pairs()]
        return out

    def state(self):
        with self.lock:
            applied = self._applied()
            plan = self.cfg.get('swaps', [])
            eng = self._engine_swaps()
            eng_applied = swap_list(self._applied_all())
            return {
                'app': {'id': APP_ID, 'name': APP_NAME, 'version': VERSION, 'demo': self.demo, 'build': build_id(),
                        'dataDir': self.data_dir},
                'game': {'dir': self.cfg.get('game_dir', ''), 'ok': self.sw is not None,
                         'persist': self.sw.persist if self.sw else None,
                         'error': self.game_error, 'running': self.running,
                         'launcher': bool(self.launcher),
                         # 2026-12-11 canWait：游戏开着时可以「等游戏关闭后自动替换」；pending：记下的待办
                         # canClose：能「现在关闭游戏」（电脑版；手机版要外壳的文件服务有 forceStop）；phone：界面按手机说法提示
                         'canWait': self.can_wait, 'canClose': self.can_close(), 'phone': self.is_phone(),
                         'intl': bool(self.sw and not self.demo and self.sw.is_intl()),
                         # 全部还原以后还留着记录 = 有文件没还原成（备份丢了），按钮要还能再点
                         'unreverted': (len(self.sw.state.get('files') or {}) if self.sw and not self.demo
                                        and not self.sw.state.get('time') else 0),
                         'goldOk': bool(not self.sw or self.demo or self.sw._can_gold()),
                         'foilOk': bool(not self.sw or self.demo or self.sw._can_foil()),
                         'pending': self._pending_info()},
                'options': {'autoRescan': bool(self.cfg.get('auto_rescan', True)),
                            'diagBattle': bool(self.cfg.get('diag_battle', False))},
                'titleScreen': self._title_info(),
                'ui': dict(self.cfg.get('ui') or {}, bg=self._bg_ver()),
                'server': self.server_info(),
                'plan': [self._plan_item(x) for x in swap_list(plan)],
                'applied': [self._plan_item(x) for x in swap_list(applied)],
                # 二代换皮里打开了「一代进化动画」的目标皮肤；evoApplied = 已经替换进游戏的进化卡牌放左上角名单
                'swapEvo1': self._swap_evo1(),
                'evoApplied': [str(x) for x in ((self.sw.applied_evo1() or []) if self.sw and not self.demo else [])],
                'parts': PART_KEYS,
                'dirty': (sorted(swap_list(eng), key=repr) != sorted(eng_applied, key=repr)
                          or sorted(self._card_art()) != sorted(self._card_art_applied())
                          or self._card_style() != self._card_style_applied()
                          or self._frame_gold() != self._frame_gold_applied()
                          or self._card_setfx_eff() != self._card_setfx_applied()
                          or self._foil_scenes() != self._foil_scenes_applied()
                          or self._names() != self._names_applied()
                          or self._avatar() != self._avatar_applied()
                          or self._card_quiet() != self._card_quiet_applied()
                          or self._card_faces() != self._card_faces_applied()
                          or custom_cards_sig(self._custom_cards()) != custom_cards_sig(self._custom_cards_applied())
                          or stagemod.stages_sig(self._stages()) != stagemod.stages_sig(self._stages_applied())
                          or self._stage_swaps_want() != self._stage_swaps_applied()
                          or (self.sw.keepvoice_effective() if self.sw and not self.demo else [])
                          != (sorted(map(int, self.sw.state.get('card_style_keepvoice') or [])) if self.sw and not self.demo else [])
                          or self._classic_plan() != self._classic_applied()
                          or bool(self._classic_applied() and self.sw and not self.demo
                                  and self.sw.applied_noframe()
                                  != sorted(set(self._classic_noframe()) & {a for a, _c in self._classic_plan()}))
                          or bool(self._classic_applied() and self.sw and not self.demo
                                  and self.sw.applied_adjust() != self.sw.classic_adjust_effective(self._classic_plan()))
                          or bool(self.sw and not self.demo
                                  and (self.sw.applied_evo1() or []) != self.sw.evo1_ids(eng, self._classic_plan()))
                          or bool(self.sw and not self.demo and self.sw.logic_stale())
                          or bool(self.sw and not self.demo and self.sw.title_pending())),
                'classic': self._classic_state(),
                'cardArt': self._card_art(),
                'cardArtApplied': self._card_art_applied(),
                'cardQuiet': [int(c) for c in self.cfg.get('card_quiet') or []],
                'cardQuietApplied': self._card_quiet_applied(),
                'cardSetfx': self._card_setfx(),
                'cardSetfxEff': self._card_setfx_eff(),
                'cardSetfxApplied': self._card_setfx_applied(),
                'cardStyle': {str(k): v for k, v in self._card_style().items()},
                'cardStyleApplied': {str(k): v for k, v in self._card_style_applied().items()},
                'xstylePack': self.xstyle_pack_state(),
                'barPad': self.bar_pad(),
                'homeSwaps': [{'target': a, 'source': b} for a, b in self._home_pairs()],
                'homeApplied': [{'target': a, 'source': b} for a, b in self._home_applied()],
                'sleeves': [{'target': a, 'source': b} for a, b in self._sleeve_pairs()],
                'sleevesApplied': [{'target': a, 'source': b} for a, b in self._sleeve_applied()],
                'sleeve1': self._sleeve1_state(),
                'cardStyleKeepVoice': [int(c) for c in self.cfg.get('card_style_keepvoice') or []],
                'cardStyleVoice': self.cfg.get('card_style_voice', True) is not False,
                'frameGoldCards': self._frame_gold(),
                'frameGoldApplied': self._frame_gold_applied(),
                'foilScenes': self._foil_scenes(),
                'foilScenesApplied': self._foil_scenes_applied(),
                'names': {str(k): str(v) for k, v in self._names().items()},
                'namesApplied': {str(k): str(v) for k, v in self._names_applied().items()},
                'avatar': self._avatar(),
                'avatarApplied': self._avatar_applied(),
                'cardFaces': [{'target': a, 'source': b, 'voice': v, 'foil': f, 'name': nm} for a, b, v, f, nm in self._card_faces()],
                'cardFacesApplied': [{'target': a, 'source': b, 'voice': v, 'foil': f, 'name': nm}
                                     for a, b, v, f, nm in self._card_faces_applied()],
                'customCards': self._custom_cards_state(),
                'stages': self._stages_state(),
                'stagesApplied': self._stages_state(self._stages_applied()),
                'stageSwaps': self._stage_swaps(),
                'stageSwapsApplied': self._stage_swaps_applied(),
                'customCardsApplied': self._custom_cards_state(self._custom_cards_applied()),
                'mods': self.mods_payload()['mods'],
                'modPlan': [{'target': a, 'modId': mid, 'parts': list(p) if p else None} for a, mid, p in self._mods_plan()],
                'modApplied': self._mods_applied(),
                'skins': {'ver': self.skins_ver, 'loading': self.loading, 'count': len(self.skins)},
                'task': self._task_view(),
                'interrupted': self._interrupted_view(),
                'result': self.result,
                'logSeq': self.log_seq,
                'prewarm': dict(self.prewarm),
                'health': dict(self.health) if self.health else None,
                'meta': dict(self.meta_info) if self.meta_info else None,
                'envProblem': dict(self.env_problem) if self.env_problem else None,
                'exeReplaced': exe_replaced(),
                # 游戏实际运行的是另一份安装（选错了目录，替换没效果）：界面顶部提示「换成它」
                'playedDir': getattr(self, 'played_dir', None),
                'foreign': dict(self.foreign_info) if self.foreign_info else None,
                'appUpdate': dict(self.app_update or {}, checking=self.app_update_checking, current=VERSION,
                                  canInstall=self.can_install()[0], installWhy=self.can_install()[1],
                                  mode=self.update_mode(), phone=self.is_phone()),
                'fps': dict(self.fps, want=self.cfg.get('fps120')) if self.fps else None,
                'intl': self.intl_info(),
                'whatsNew': dict(self.whats_new) if self.whats_new else None,
                'checkupAlert': dict(self.checkup_alert) if self.checkup_alert else None,
                # 「一键替换」这次只重做哪几项（mode: inc 只改有变化的 / full 整套）；算好之前是 None
                'incPlan': self._inc_plan_info(),
                'upgradeNotice': dict(self.upgrade_notice) if self.upgrade_notice else None,
            }

    @staticmethod
    def _plan_item(x):
        a, b, parts = x
        d = {'target': a, 'source': b}
        if parts is not None:
            d['parts'] = list(parts)          # 只替换这些部分；没有这个字段 = 全部替换
        return d

    def refresh_meta(self):
        sw = self.sw
        if not sw or self.demo:
            return
        try:
            info = sw.meta_status()
        except Exception as ex:
            info = {'broken': False, 'unreadable': True, 'error': str(ex)}
        with self.lock:
            changed = bool(info.get('broken')) != bool(self.meta_info and self.meta_info.get('broken'))
            new_err = info.get('unreadable') and info.get('error') != (self.meta_info or {}).get('error')
            self.meta_info = info
        if new_err:
            self.log(f'读不了游戏的资源索引（meta）：{info.get("error")}', 'error')
        if changed and info.get('broken'):
            self.log(f'检测到游戏的资源索引被重置（游戏会要求重新下载约 {info.get("needGb", 0)} GB）。'
                     + ('没有找到可用的备份。' if not info.get('canRestore') else
                        '缓存文件都还在。游戏上次登录时同步资源清单失败了，先启动一次游戏、出现下载提示时直接关掉，'
                        '再点顶部的“一键恢复”。' if info.get('syncFailed') else
                        '缓存文件都还在，点顶部的“一键恢复”即可。'), 'error')

    # ------------------------------------------------------------ 用过的数据目录（2026-12-11）
    def _known_file(self):
        return known_dirs_file(self.data_dir, self.is_phone())

    def _note_dir(self, sw=None):
        """启动载入游戏、每次替换/还原后记一笔：别的数据目录里的工具能据此认出这边做的替换，不当成别人的 Mod。"""
        sw = sw or self.sw
        if self.demo or not sw:
            return
        note_known_dir(self._known_file(), self.data_dir, getattr(sw, 'persist', ''),
                       os.path.basename(getattr(sw, 'backup_dir', '')))

    def _elsewhere(self, sw, found):
        """found 里本工具在别的数据目录做的替换（见 SkinSwapper.elsewhere_scan），出错当作没有。"""
        if self.demo or not found or not hasattr(sw, 'elsewhere_scan'):
            return None
        try:
            return sw.elsewhere_scan(other_data_dirs(self._known_file(), self.data_dir, self.is_phone()), found)
        except Exception as ex:
            self.log(f'到别的数据目录找替换记录时出错：{ex}', 'debug')
            return None

    def _set_foreign(self, found, skins=None, sw=None):
        sw = sw or self.sw
        if sw is not self.sw:
            return                                    # 扫描期间换了目录：结果作废
        # 2026-12-11：「没有记录的改动」不一定是别人的 Mod——便携版和安装版各用一份数据、或数据目录被清过时，
        # 本工具自己在别的数据目录里做的替换在这里也没有记录。先去用过的数据目录里找，对上的单独列出来、可以导入记录
        ew = self._elsewhere(sw, found)
        if sw is not self.sw:
            return
        mine = set(ew['hs']) if ew else set()
        names = {s['id']: s['name'] for s in (skins if skins is not None else self.skins)}

        def who_of(items):
            ids = []
            for _h, _n, sid in items:
                if sid and sid not in ids:
                    ids.append(sid)
            return ids
        other = [x for x in found if x[0] not in mine]
        ours = [x for x in found if x[0] in mine]
        ids, ours_ids = who_of(other), who_of(ours)
        master = any(n == MASTER_NAME for _h, n, _s in other)
        info = None
        if found:
            info = {'n': len(other), 'master': master, 'dir': getattr(sw, 'persist', ''),
                    'skins': [f'{names.get(i, i)}(#{i})' for i in ids], 'total': len(found), 'elsewhere': None}
            if ew:
                info['elsewhere'] = {'dir': ew['dir'], 'n': len(ours), 'state': ew['state'], 'key': ew['key'],
                                     'master': any(n == MASTER_NAME for _h, n, _s in ours),
                                     'skins': [f'{names.get(i, i)}(#{i})' for i in ours_ids]}
        mod_ids = set(ids)
        # 文件全都对上别处记录的皮肤不标「Mod」，标「别处替换」（列表里显示的是替换后的样子，导入记录后才显示原版）
        ew_ids = set(ours_ids) - mod_ids
        with self.lock:
            self.foreign_info = info
            self.foreign_checked = time.time()
            self.foreign_other = (sw, other)          # 「导出成 Mod」用：只有不是本工具替换的那部分
            changed = False
            for s in self.skins:                      # 列表卡片上的「Mod」/「别处替换」标记
                m, e = s['id'] in mod_ids, s['id'] in ew_ids
                if bool(s.get('mod')) != m or bool(s.get('elsewhere')) != e:
                    s['mod'], s['elsewhere'] = m, e
                    changed = True
            if changed:
                self.skins_ver += 1
            # 2026-12-11 复核：缩略图版本号只在标记相对「上次记下的」真的变了才加一。
            # 每次载入列表 sw.catalogue() 都是新建的、不带标记，拿它比会次次算作有变化，
            # 启动、导入、换目录都让全部缩略图地址作废、多写一次配置。上次的标记存进配置，重开工具也能比
            now = {'dir': getattr(sw, 'persist', ''), 'mod': sorted(mod_ids), 'ew': sorted(ew_ids)}
            last = self.cfg.get('thumb_flags')
            if last != now:
                if isinstance(last, dict) and last.get('dir') == now['dir']:
                    self._bump_thumbs()               # 同一个游戏目录里标记变了（比如换了一个 Mod）：换地址别用旧缓存
                self.cfg['thumb_flags'] = now
                try:
                    self._save_cfg()
                except OSError:
                    pass
        if info and info['elsewhere']:
            e = info['elsewhere']
            who = '、'.join(e['skins'][:12]) + ('…' if len(e['skins']) > 12 else '')
            # 2026-12-11 复核：说法和横幅统一成「之前替换的（记录在「dir」）」
            self.log(f'有 {e["n"]} 个游戏文件是本工具之前替换的（记录在「{e["dir"]}」，当前数据目录里没有）'
                     + (f'，涉及主战者：{who}' if who else '') + ('，包括游戏主数据' if e['master'] else '')
                     + '。点顶部的「导入之前的替换记录」后就能照常还原和替换。', 'warn')
        if info and other:
            who = '、'.join(info['skins'][:12]) + ('…' if len(info['skins']) > 12 else '')
            tail = ('可以「导出成 Mod」保存；国际服暂不支持无备份时自动下载官方原版。' if sw.is_intl()
                    else '想换回原版可以点顶部的「一键还原原版」，从官方资源服务器下载原版覆盖这些文件。')
            self.log(f'有 {len(other)} 个游戏文件被改过、但工具里没有替换记录（可能是别的 Mod）'
                     + (f'，涉及主战者：{who}' if who else '')
                     + ('，游戏主数据也被改过' if master else '') + '。列表和替换按改过的版本来（卡片上标了「Mod」）；'
                     + tail, 'warn')

    def import_elsewhere(self):
        """把本工具在别的数据目录里做的替换记录和备份导入当前数据目录（横幅上的「导入之前的替换记录」）。"""
        self._require_game()                           # 只拷记录和备份、不写游戏文件：游戏开着也能导入（正在执行的任务由 _start_task 拦）
        sw = self.sw
        fi = self.foreign_info or {}
        ew = fi.get('elsewhere')
        if not ew:
            raise ApiError('没有找到可以导入的替换记录，点「重新扫描」后再试')
        if fi.get('dir') and fi['dir'] != sw.persist:
            raise ApiError('提示是上一个游戏目录的，请等这个目录检查完再点')

        def fn():
            n = sw.import_elsewhere(ew['state'], ew['key'], progress=self._progress)
            info = getattr(sw, 'last_import', None) or {}
            self._note_dir(sw)
            hm, hs = info.get('hotfix_merged', 0), info.get('hotfix_skipped', 0)
            if n:
                summary = f'已从「{ew["dir"]}」导入 {n} 个文件的替换记录和备份，这些文件之后可以照常还原和替换'
            elif info.get('already'):
                # 2026-12-11 复核：导入前就开始的扫描晚一步写回，横幅又冒出来、再点一次时，别说成「已经不在游戏里了」
                summary = '那份替换记录已经导入过了，不用再导入'
            else:
                summary = '那份替换记录里的文件已经不在游戏里了（被游戏更新或还原过），没有可导入的'
            # 2026-12-11 复核：游戏代码补丁（异画、暗金框等）的记录也按文件合并过来，「全部还原」才能一起撤掉；说清合并了几条。
            # 不用「接过来」「那份工具」这类说法：很多人是同一个 exe 换了数据目录，要点明是数据在哪个文件夹的那个工具
            if hm:
                summary += f'；另外导入了 {hm} 条游戏代码补丁记录'
            if hs:
                summary += (f'；有 {hs} 条代码补丁记录和现在的记录冲突，没有导入；要完全恢复原版，'
                            f'用数据在「{ew["dir"]}」的那个工具（便携版/安装版）点「全部还原」')
            self.log(summary, 'ok' if n or info.get('already') else 'warn')
            if n:
                self._bump_thumbs()                    # 这些皮肤的缩略图要换成原版：换个地址，别用浏览器缓存里替换后的旧图
            self._start_catalogue(False)               # 重新读列表：导入后这些皮肤按备份里的原版显示，也会重新扫描
            return summary, {}
        return self._start_task('import', '导入替换记录', fn)

    def restore_foreign(self):
        self._require_game()
        self._require_idle()
        sw = self.sw
        if sw.is_intl():
            raise ApiError('国际服暂时不支持一键还原原版（下载不到国际服的原版文件）')
        fi = self.foreign_info or {}
        if fi.get('dir') and fi['dir'] != sw.persist:
            raise ApiError('提示是上一个游戏目录的，请等这个目录检查完再点')

        def fn():
            # 2026-12-11 复核：本工具之前替换的文件（记录在别的数据目录、可以导入的那部分）不在这里覆盖，
            # 只还原真正没有记录的。原来按 foreign_scan 的全部结果还原，横幅上「另有 N 个可能是别的 Mod」旁边的按钮
            # 会把之前替换的也一起覆盖掉，用户顺手点两下自己的替换就没了
            found = sw.foreign_scan()
            ew = self._elsewhere(sw, found)
            mine = set(ew['hs']) if ew else set()
            done, fail = sw.restore_foreign([x for x in found if x[0] not in mine], progress=self._progress)
            left = sw.foreign_scan()
            self._set_foreign(left, sw=sw)
            self._bump_thumbs()                        # 还原成原版后缩略图变了：换个地址，别用浏览器缓存的 Mod 版旧图
            summary = f'已把 {done} 个没有替换记录的文件还原成官方原版'
            if mine:
                summary += f'；本工具之前替换的 {len(mine)} 个文件没动，导入替换记录后可以照常还原'
            if fail:
                summary += f'，{len(fail)} 个没能下载到原版（检查网络后再试）'
            self.log(summary, 'ok' if not fail else 'warn')
            self._start_catalogue(False)
            return summary, {}
        return self._start_task('restore', '还原原版', fn)

    # ---- 把别的 Mod 改过的主战者导出成 Mod 包（2026-12-13）----
    def _mod_export_dir(self):
        return os.path.join(self.data_dir, '导出的Mod')

    def foreign_mods(self):
        """被别的 Mod 改过的主战者，按主战者列出每个文件是什么（头像/边框/语音……），给「导出成 Mod」窗口。"""
        self._require_game()
        from . import modexport
        sw = self.sw
        fo = getattr(self, 'foreign_other', None)
        if fo and fo[0] is sw:
            other = fo[1]
        else:
            found = sw.foreign_scan()
            ew = self._elsewhere(sw, found)
            mine = set(ew['hs']) if ew else set()
            other = [x for x in found if x[0] not in mine]
        with self.lock:
            names = {s['id']: s['name'] for s in self.skins}
        items = modexport.list_foreign(sw, other, names)
        with self.lock:
            self.foreign_items = (sw, {i['sid']: i for i in items})
        return {'items': items, 'dir': self._mod_export_dir()}

    def export_foreign_mod(self, body):
        self._require_game()
        from . import modexport
        sw = self.sw
        sid = str(body.get('sid') or '')
        fi = getattr(self, 'foreign_items', None)
        if not fi or fi[0] is not sw or sid not in fi[1]:
            self.foreign_mods()
            fi = self.foreign_items
        item = fi[1].get(sid)
        if not item:
            raise ApiError('没找到这个主战者的 Mod 文件（可能已经还原了），重新打开窗口看看')
        files = body.get('files')
        picked = set(str(x) for x in files) if isinstance(files, list) else None
        try:
            path, summ, skipped = modexport.export(
                sw, item, self._mod_export_dir(), picked, with_labels=bool(body.get('labels', True)),
                mod_name=str(body.get('name') or ''), author=str(body.get('author') or ''))
        except ValueError as ex:
            raise ApiError(str(ex))
        self.log(f'已把 {item["name"]}(#{sid}) 的 Mod 导出成「{os.path.basename(path)}」：{summ}'
                 + (f'；{len(skipped)} 个文件读不到，没导出' if skipped else ''), 'ok')
        if os.name == 'nt' and body.get('reveal', True):
            try:
                import subprocess
                subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
            except OSError:
                pass
        return {'path': path, 'summary': summ, 'skipped': skipped}

    def restore_meta(self):
        self._require_game()
        self._require_idle()

        if getattr(self.sw, 'hold_meta', False):
            raise ApiError('游戏正开着，先退出游戏再点「一键恢复」（游戏运行时改资源索引会被它覆盖或弄坏）')
        if self.sw.last_sync_failed():
            raise ApiError('游戏上次登录时同步资源清单失败了，现在恢复索引，下次启动还会被游戏清掉。'
                           '请先启动一次游戏，出现「要下载约 30 GB」的提示时直接关掉游戏（不要下载），再回来点「一键恢复」。')

        def fn():
            r = self.sw.restore_meta()
            self.refresh_meta()
            summary = f'已恢复资源索引：{r["done"]}/{r["total"]} 个资源可用，剩余待下载 {r["needGb"]} GB'
            self.log(summary, 'ok')
            return summary, {}
        return self._start_task('restore', '恢复索引', fn)

    def logs_after(self, after):
        with self.lock:
            return {'seq': self.log_seq, 'lines': [x for x in self.logs if x['seq'] > after]}

    # ------------------------------------------------------------ game dir
    def set_game_dir(self, path, auto_check=False, quiet=False):
        path = os.path.normpath(str(path).strip().strip('"'))
        # 经 gamefs 判断：手机版的游戏目录在 Android/data 下，App 进程自己看不到，要走 Shizuku
        if not path or not gamefs.FS.isdir(path):
            # 手机版一个目录都没扫到时，svapp 会拿国服的默认位置来试：只装了国际服的人看到「目录不存在：…com.netease.yzs…」
            # 会更糊涂，换成说明实际情况（2026-12-19）
            if self.is_phone() and path.replace('\\', '/').endswith('/com.netease.yzs/files'):
                old = self.cfg.get('game_dir')
                if not self.sw and old and gamefs.FS.isdir(old) and find_persistent(old):
                    self._reopen_phone_dir(old)
                    raise ApiError('正在打开上次用的游戏目录，请稍等几秒')
                raise ApiError(self._phone_dir_help('目录不存在：' + path))
            raise ApiError('目录不存在：' + path)
        if not find_persistent(path):
            raise ApiError('这个目录里没有找到影之诗的资源（应包含 *_Data\\Persistent\\meta）。'
                           '请选择游戏安装目录，例如 E:\\shadowverse')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，完成后再更换目录', 409)
        sw = SkinSwapper(path, self.data_dir, log=lambda m, level='info': self.log(m, level))
        # 2026-12-14：一创建就按游戏是否在运行设好 hold_meta，不等监视线程下一轮（最多 4 秒）。游戏运行中打开工具时，
        # 第一次读资源索引改读副本（core._meta_snapshot），不在游戏的 meta 上加锁（12-13 那次 30GB 的成因）
        if not self.demo:
            try:
                sw.hold_meta = bool(game_running())
            except Exception:
                pass
        self._sync_sw(sw)
        with self.lock:
            self.sw = sw
            self.game_error = None
            self.health = None
            self.foreign_info = None       # 「被别的 Mod 改过」的提示属于上一个目录，换目录就清掉（重新扫描后再出）
            self.cfg['game_dir'] = path
            kind = game_kind(path)
            if kind:
                self.cfg.setdefault('game_dirs', {})[kind] = path
            self._save_cfg()
        if not quiet:
            self.log(f'已载入游戏目录：{path}', 'ok')
        self._note_dir(sw)                 # 2026-12-11 记下用过的数据目录，见 note_known_dir
        self._check_played_dir()
        self._start_catalogue(auto_check)
        return self.state()

    def _check_played_dir(self):
        """游戏最近实际运行的不是工具选的这一份（装了两份游戏）：记下来给界面提示，并写一条警告（同一对目录只写一次）。"""
        sw = self.sw
        self.played_dir = None
        if not sw or getattr(self, 'demo', False) or self.is_phone():
            return None
        try:
            kind = 'intl' if sw.is_intl() else 'cn'
            root = os.path.dirname(sw.data_dir)
            runs = [d for _t, d, k in played_game_dirs() if k == kind]
        except Exception:
            return None
        if not runs or same_dir(runs[0], root) or not find_persistent(runs[0]):
            return None
        self.played_dir = runs[0]
        key = (os.path.normcase(root), os.path.normcase(runs[0]))
        if getattr(self, '_played_warned', None) != key:
            self._played_warned = key
            self.log(f'游戏最近一次实际运行的是 {runs[0]}，工具现在选的是 {root}：替换写在没在用的那一份上，'
                     '游戏里看不到效果。点顶部提示里的「换成它」，再「一键替换」', 'warn')
        return runs[0]

    def _sync_sw(self, sw):
        """把配置里的卡面类设置同步给替换引擎。"""
        sw.card_art = [int(c) for c in self.cfg.get('card_art') or []]
        sw.card_style = norm_styles(self.cfg.get('card_style'))
        sw.card_quiet = [int(c) for c in self.cfg.get('card_quiet') or []]
        sw.card_style_keepvoice = [int(c) for c in self.cfg.get('card_style_keepvoice') or []]
        sw.card_style_voice = self.cfg.get('card_style_voice', True) is not False
        sw.frame_gold_cards = self._frame_gold()
        sw.card_setfx = self._card_setfx()
        sw.set_allow_grow(True)        # 2026-12-06 用户实测游戏不核对文件大小：放不下时一律直接写入更大的文件，不再提供开关
        sw.foil_scenes = norm_foil_scenes(self.cfg.get('foil_scenes'))
        sw.diag_battle = bool(self.cfg.get('diag_battle', False))
        sw.card_tracker = bool(self.cfg.get('card_tracker', False))
        sw.title_screen = titlescreen.norm_cfg(self.cfg.get('title_screen'))
        sw.title_image = self.title_image_path() if os.path.isfile(self.title_image_path()) else ''
        sw.names = {str(k): str(v) for k, v in (self.cfg.get('names') or {}).items()}
        sw.avatar = [tuple(x) for x in (self.cfg.get('avatar') or []) if len(x) == 3]
        sw.card_faces = norm_faces(self.cfg.get('card_faces'))
        sw.custom_cards = self._custom_cards()
        sw.stages = self._stages()
        sw.stage_swaps = self._stage_swaps()
        self._sync_classic(sw)

    # ------------------------------------------------------------ 自选背景图片
    BG_MAX = 30 * 1024 * 1024
    BG_TYPES = ((b'\xff\xd8\xff', 'jpg', 'image/jpeg'), (b'\x89PNG', 'png', 'image/png'),
                (b'GIF8', 'gif', 'image/gif'), (b'BM', 'bmp', 'image/bmp'))

    def bg_file(self):
        """当前的背景图片：(路径, 类型) 或 (None, None)。"""
        for ext, ctype in (('jpg', 'image/jpeg'), ('png', 'image/png'), ('webp', 'image/webp'),
                           ('gif', 'image/gif'), ('bmp', 'image/bmp')):
            f = os.path.join(self.data_dir, f'ui_bg.{ext}')
            if os.path.isfile(f):
                return f, ctype
        return None, None

    # ---------- 登录界面（见 titlescreen） ----------
    TITLE_IMG = 'title_custom.png'
    TITLE_IMG_SIDE = 4096

    def title_image_path(self):
        return os.path.join(self.data_dir, self.TITLE_IMG)

    def _title_catalog(self):
        key = (self.sw.data_dir, self.cfg.get('game_dir', ''))
        cache = getattr(self, '_title_cat', None)
        if not cache or cache[0] != key:
            try:
                cat = titlescreen.catalog(self.sw.data_dir, self.cfg.get('game_dir', ''))
            except Exception:
                cat = {'images': list(titlescreen.FALLBACK_IDS), 'sounds': list(titlescreen.FALLBACK_SOUNDS),
                       'source': 'builtin'}
            cache = self._title_cat = (key, cat)
        return cache[1]

    def _title_info(self):
        c = titlescreen.norm_cfg(self.cfg.get('title_screen'))
        f = self.title_image_path()
        info = dict(c, hasImage=os.path.isfile(f), imgVer=int(os.path.getmtime(f)) if os.path.isfile(f) else 0,
                    carrier=titlescreen.CARRIER, defaultId=titlescreen.DEFAULT_ID, ok=False)
        if not self.sw:
            return info
        if self.is_phone():
            # 手机上标题画面在游戏安装包里改不了，左侧也不显示这一页；不去查文件（每次刷新状态都是一次 Shizuku 调用）
            info.update(why='手机版改不了登录界面（标题画面在游戏安装包里）', customWhy='手机版暂不支持')
            return info
        try:
            cat = self._title_catalog()
            ok, why = titlescreen.custom_supported(self.sw.data_dir)
            intl = self.sw.is_intl()
            info.update(ok=not intl, why='国际服没有热更新代码，改不了登录界面' if intl else '',
                        images=cat['images'], sounds=cat['sounds'], customOk=ok and not intl, customWhy=why,
                        applied=self.sw.state.get('title'), appliedCustom=bool(self.sw.state.get('title_custom')),
                        pending=self.sw.title_pending())
        except Exception as ex:
            info.update(why=f'读不到游戏里的标题画面（{ex}）')
        return info

    def set_title(self, body):
        """保存登录界面设置（下次一键替换时生效）。"""
        with self.lock:
            cur = dict(self.cfg.get('title_screen') or {})
            for k in ('mode', 'sound', 'logo', 'fx'):
                if k in body:
                    cur[k] = body[k]
            c = titlescreen.norm_cfg(cur)
            if c['mode'] == 'custom' and self.sw:
                ok, why = titlescreen.custom_supported(self.sw.data_dir)
                if not ok:
                    raise ApiError(why)
            c['img'] = cur.get('img', '')
            self.cfg['title_screen'] = c
            self._save_cfg()
            if self.sw:
                self._sync_sw(self.sw)
        return self.state()

    def set_title_image(self, body):
        """登录界面用的自己的图片：收下、转成 PNG 存在工具数据目录（太大的缩到 4096 以内）。clear=True 删掉。"""
        import base64
        import hashlib
        from PIL import Image
        f = self.title_image_path()
        if self.sw and not body.get('clear'):
            ok, why = titlescreen.custom_supported(self.sw.data_dir)
            if not ok:
                raise ApiError(why)
        if body.get('clear'):
            if os.path.isfile(f):
                os.remove(f)
            with self.lock:
                cur = dict(self.cfg.get('title_screen') or {})
                cur['img'] = ''
                cur['mode'] = 'off'                  # 「还原成原版」：去掉图片就是用回原版画面
                self.cfg['title_screen'] = cur
                self._save_cfg()
                if self.sw:
                    self._sync_sw(self.sw)
            return self.state()
        data = str(body.get('data') or '')
        if ',' in data[:100]:
            data = data.split(',', 1)[1]
        try:
            raw = base64.b64decode(data, validate=False)
        except Exception:
            raise ApiError('图片数据不对，请重新选择')
        if not raw:
            raise ApiError('没有收到图片')
        if len(raw) > self.BG_MAX:
            raise ApiError('图片太大了（超过 30 MB），请换一张小一点的')
        try:
            im = memuse.open_image(raw, 'RGB', self.TITLE_IMG_SIDE)
        except memuse.ImageTooBig as ex:
            raise ApiError(str(ex))
        except Exception:
            raise ApiError('打不开这张图片，请换 JPG 或 PNG')
        if min(im.size) < 64:
            raise ApiError('图片太小了')
        if max(im.size) > self.TITLE_IMG_SIDE:
            im.thumbnail((self.TITLE_IMG_SIDE, self.TITLE_IMG_SIDE), Image.LANCZOS)
        os.makedirs(self.data_dir, exist_ok=True)
        tmp = f + '.tmp'
        im.save(tmp, 'PNG')
        os.replace(tmp, f)
        with open(f, 'rb') as fp:
            sha = hashlib.sha1(fp.read()).hexdigest()[:16]
        with self.lock:
            cur = dict(self.cfg.get('title_screen') or {})
            cur['img'] = sha                 # 记进配置：换了图（文件名不变）整体替换的指纹也会变
            cur['mode'] = 'custom'           # 选了图就是用自己的图
            self.cfg['title_screen'] = cur
            self._save_cfg()
            if self.sw:
                self._sync_sw(self.sw)
        self.log(f'已选好登录界面图片（{im.width}×{im.height}），一键替换后生效', 'info')
        return self.state()

    def _bg_ver(self):
        f, _ = self.bg_file()
        return int(os.path.getmtime(f)) if f else 0

    def set_background(self, body):
        import base64
        for ext in ('jpg', 'png', 'webp', 'gif', 'bmp'):
            old = os.path.join(self.data_dir, f'ui_bg.{ext}')
            if body.get('clear') and os.path.isfile(old):
                os.remove(old)
        if body.get('clear'):
            self.log('已移除背景图片', 'info')
            return self.state()
        data = str(body.get('data') or '')
        if ',' in data[:100]:
            data = data.split(',', 1)[1]           # data:image/xxx;base64,....
        try:
            raw = base64.b64decode(data, validate=False)
        except Exception:
            raise ApiError('图片数据不对，请重新选择')
        if not raw:
            raise ApiError('没有收到图片')
        if len(raw) > self.BG_MAX:
            raise ApiError('图片太大了（超过 30 MB），请换一张小一点的')
        ext = next((e for magic, e, _ in self.BG_TYPES if raw.startswith(magic)), None)
        if not ext and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
            ext = 'webp'
        if not ext:
            raise ApiError('只支持 JPG、PNG、WebP、GIF、BMP 格式的图片')
        os.makedirs(self.data_dir, exist_ok=True)
        for e in ('jpg', 'png', 'webp', 'gif', 'bmp'):
            old = os.path.join(self.data_dir, f'ui_bg.{e}')
            if os.path.isfile(old):
                os.remove(old)
        dst = os.path.join(self.data_dir, f'ui_bg.{ext}')
        with open(dst + '.tmp', 'wb') as fp:
            fp.write(raw)
        os.replace(dst + '.tmp', dst)
        with self.lock:
            ui = dict(self.cfg.get('ui') or {})
            ui.setdefault('bgAlpha', 60)
            self.cfg['ui'] = ui
            self._save_cfg()
        self.log(f'已设置背景图片（{len(raw) // 1024} KB）', 'ok')
        return self.state()

    # ------------------------------------------------------------ 国服 / 国际服切换
    def _found_dirs(self):
        """电脑上装的国服、国际服目录（扫一次磁盘，结果缓存）。"""
        if self.found_dirs is None:
            found = {}
            try:
                for d in detect_game_dirs():
                    k = game_kind(d)
                    if k and k not in found:
                        found[k] = d
            except Exception as ex:
                self.log(f'查找游戏目录出错：{ex}', 'debug')
            self.found_dirs = found
        return self.found_dirs

    def server_info(self):
        if self.demo or os.name != 'nt':
            return {'show': False}
        known = dict(self.found_dirs or {})
        for k, d in (self.cfg.get('game_dirs') or {}).items():
            if d and os.path.isdir(d):
                known[k] = d
        cur = self.cfg.get('game_dir') or ''
        return {'show': True, 'kind': game_kind(cur) if cur and self.sw else None,
                'dirs': {k: known.get(k) for k in ('cn', 'intl')}, 'scanning': self.found_dirs is None}

    def switch_server(self, kind):
        if kind not in ('cn', 'intl'):
            raise ApiError('只能切换到国服或国际服')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，完成后再切换', 409)
        name = '国服' if kind == 'cn' else '国际服'
        cur = os.path.normcase(os.path.normpath(self.cfg.get('game_dir') or '.'))
        for d in ((self.cfg.get('game_dirs') or {}).get(kind), self._found_dirs().get(kind)):
            if d and os.path.isdir(d) and find_persistent(d) and game_kind(d) == kind:
                if os.path.normcase(os.path.normpath(d)) == cur and self.sw:
                    return self.state()
                self.log(f'切换到{name}：{d}', 'info')
                return self.set_game_dir(d, auto_check=False)
        raise ApiError(f'这台电脑上没找到{name}的安装目录。可以点「更换」手动选择{name}的游戏目录，之后就能一键切换了')

    # ------------------------------------------------------------ 配置方案（保存/载入替换方案和设置）
    PROFILE_KEYS = ('swaps', 'home_swaps', 'sleeves', 'card_art', 'card_quiet', 'card_style', 'card_style_keepvoice',
                    'card_style_voice', 'card_faces', 'classic', 'fps120', 'auto_rescan', 'ui',
                    'frame_gold_cards', 'card_setfx', 'foil_scenes', 'names', 'classic_frames', 'classic_noframe', 'classic_evo1', 'swap_evo1',
                    'classic_adjust', 'stage_swaps', 'avatar', 'custom_cards', 'stages', 'mods')
    # 2026-12-14 才加进配置的几项：以前存的配置里没有，载入旧配置时这几项保持现状（不清空），比较「当前是不是这份」时也跳过
    PROFILE_LATE_KEYS = ('avatar', 'custom_cards', 'stages', 'mods', 'card_setfx')

    def _profiles_path(self):
        return os.path.join(self.data_dir, 'profiles.json')

    def _load_profiles(self):
        try:
            with open(self._profiles_path(), encoding='utf-8') as fp:
                data = json.load(fp)
            return [p for p in data if isinstance(p, dict) and p.get('name') and isinstance(p.get('data'), dict)]
        except Exception:
            return []

    def _save_profiles(self, items):
        os.makedirs(self.data_dir, exist_ok=True)
        tmp = self._profiles_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fp:
            json.dump(items, fp, ensure_ascii=False, indent=1)
        os.replace(tmp, self._profiles_path())

    def _drop_missing_images(self):
        """cfg 里自定义卡面 / 战场背景引用的图片文件不在了就去掉那一项，返回去掉几项（调用方持锁）。"""
        lost = 0
        cc = norm_custom_cards(self.cfg.get('custom_cards'))
        for k in list(cc):
            files = [cc[k]['normal']['file']] + ([cc[k]['evo']['file']] if cc[k].get('evo') else [])
            if not all(os.path.isfile(os.path.join(self._custom_cards_dir(), f)) for f in files):
                cc.pop(k)
                lost += 1
        if 'custom_cards' in self.cfg:
            self.cfg['custom_cards'] = cc
        st = stagemod.norm_stages(self.cfg.get('stages'))
        for k in list(st):
            if not os.path.isfile(os.path.join(self._stages_dir(), st[k]['file'])):
                st.pop(k)
                lost += 1
        if 'stages' in self.cfg:
            self.cfg['stages'] = st
        if lost:
            self._save_cfg()
        return lost

    def _profile_image_files(self, key):
        """保存过的配置里用到的自定义卡面 / 战场图片文件名：清理没用的图片时要留着，不然切回那份配置图片就没了。"""
        out = set()
        for p in self._load_profiles():
            v = p['data'].get(key)
            if key == 'custom_cards':
                for item in norm_custom_cards(v).values():
                    out.add(item['normal']['file'])
                    if item.get('evo'):
                        out.add(item['evo']['file'])
            else:
                out.update(x['file'] for x in stagemod.norm_stages(v).values())
        return out

    def _profile_data(self):
        with self.lock:
            d = {k: json.loads(json.dumps(self.cfg[k])) for k in self.PROFILE_KEYS if k in self.cfg}
        # 12-14 新加进配置的几项，没用过时也写上空值：不然这份配置载入时会被当成「旧配置」，清不掉后来加的设置
        for k in self.PROFILE_LATE_KEYS:
            d.setdefault(k, [] if k in ('avatar', 'mods') else {})
        return d

    @staticmethod
    def _profile_summary(d):
        parts = []
        n = len(d.get('swaps') or [])
        if n:
            parts.append(f'换皮 {n} 组')
        n = len(d.get('classic') or [])
        if n:
            parts.append(f'一代主战者 {n}')
        n = len(d.get('mods') or [])
        if n:
            parts.append(f'第三方 Mod {n}')
        for key, label in (('card_art', '异画'), ('card_style', '风格'), ('card_faces', '卡面互换'), ('custom_cards', '自定义卡面'),
                           ('names', '改名'), ('home_swaps', '主页插画'), ('sleeves', '卡背'), ('avatar', '乐园小人')):
            m = len(d.get(key) or [])
            if m:
                parts.append(f'{label} {m}')
        n = len(d.get('stage_swaps') or []) + len(d.get('stages') or [])
        if n:
            parts.append(f'战场 {n}')
        if d.get('foil_scenes'):
            parts.append('普卡闪卡')
        if d.get('fps120'):
            parts.append('120 帧')
        if (d.get('ui') or {}).get('theme') == 'light':
            parts.append('日间')
        return ' · '.join(parts) or '空方案'

    def profiles(self):
        cur = self._profile_data()
        same = lambda d, k: json.dumps(d.get(k), sort_keys=True) == json.dumps(cur.get(k), sort_keys=True)
        return {'profiles': [{'name': p['name'], 'time': p.get('time', ''), 'summary': self._profile_summary(p['data']),
                              'current': all(same(p['data'], k) for k in self.PROFILE_KEYS
                                             if k != 'ui' and (k in p['data'] or k not in self.PROFILE_LATE_KEYS))}
                             for p in self._load_profiles()]}

    def profile_action(self, body):
        act = body.get('action')
        name = str(body.get('name') or '').strip()[:40]
        items = self._load_profiles()
        idx = next((i for i, p in enumerate(items) if p['name'] == name), None)
        if act == 'save':
            if not name:
                raise ApiError('请先给这份配置起个名字')
            rec = {'name': name, 'time': time.strftime('%Y-%m-%d %H:%M'), 'data': self._profile_data()}
            if idx is None:
                items.append(rec)
            else:
                items[idx] = rec
            self._save_profiles(items)
            self.log(f'已保存配置「{name}」：{self._profile_summary(rec["data"])}', 'ok')
        elif act == 'delete':
            if idx is None:
                raise ApiError('没有这份配置')
            items.pop(idx)
            self._save_profiles(items)
            self.log(f'已删除配置「{name}」', 'info')
        elif act == 'export':
            if idx is None:
                raise ApiError('没有这份配置')
            payload = {'app': APP_ID, 'kind': 'profile', 'version': VERSION, **items[idx]}
            if self.is_phone():
                safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', name).strip(' .') or '配置'
                fname = f'影之诗工具箱配置-{safe}.json'
                d = '/storage/emulated/0/Download'
                path = f'{d}/{fname}'
                raw = json.dumps(payload, ensure_ascii=False, indent=1).encode('utf-8')
                saved = ''
                try:
                    gamefs.FS.makedirs(d)
                    gamefs.FS.write_atomic(path, raw)
                    saved = path
                    self.log(f'已导出配置「{name}」：{path}', 'ok')
                except Exception as ex:
                    self.log(f'配置没能存到下载文件夹：{ex}', 'warn')
                return {'file': payload, 'path': saved, 'name': fname, 'text': raw.decode('utf-8')}
            return {'file': payload}
        elif act == 'import':
            f = body.get('file') or {}
            data = f.get('data') if isinstance(f, dict) else None
            if not isinstance(data, dict) or f.get('kind') != 'profile':
                raise ApiError('这不是本工具导出的配置文件')
            data = {k: data[k] for k in self.PROFILE_KEYS if k in data}
            base = str(f.get('name') or '导入的配置').strip()[:36] or '导入的配置'
            nm, k = base, 2
            while any(p['name'] == nm for p in items):
                nm, k = f'{base}（{k}）', k + 1
            items.append({'name': nm, 'time': time.strftime('%Y-%m-%d %H:%M'), 'data': data})
            self._save_profiles(items)
            self.log(f'已导入配置「{nm}」：{self._profile_summary(data)}', 'ok')
        elif act == 'load':
            if idx is None:
                raise ApiError('没有这份配置')
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，完成后再载入', 409)
            data = items[idx]['data']
            want_fps = data.get('fps120')
            with self.lock:
                for k in self.PROFILE_KEYS:
                    if k == 'fps120':
                        continue
                    if k in data:
                        self.cfg[k] = json.loads(json.dumps(data[k]))
                    elif k != 'ui' and k not in self.PROFILE_LATE_KEYS:
                        self.cfg.pop(k, None)
                # 自定义卡面、战场图片存在工具数据目录里，配置文件只记文件名：别的电脑导入的配置图片不在，这几张跳过
                lost = self._drop_missing_images()
                self.cfg['swaps'] = [swap_record(*x) for x in swap_list(self.cfg.get('swaps', []))]
                self._save_cfg()
                if self.sw:
                    self._sync_sw(self.sw)
            self.log(f'已载入配置「{name}」：{self._profile_summary(data)}。点「一键替换」写进游戏', 'ok')
            if lost:
                self.log(f'配置里有 {lost} 张自定义卡面 / 战场图片在这台电脑上找不到（配置是从别的电脑导入的？），已跳过这几张', 'warn')
            if want_fps is not None and bool(want_fps) != bool(self.cfg.get('fps120')) and self.sw and not self.demo:
                if self.running or game_running():
                    self.log('配置里的 120 帧设置和现在不同；游戏正在运行，退出游戏后到「设置」里切换', 'warn')
                else:
                    try:
                        self._fps_switch(bool(want_fps))
                    except ApiError as ex:
                        self.log(str(ex), 'warn')
            self._kick_precompute(self._engine_swaps())
        else:
            raise ApiError('不支持的操作')
        return {**self.profiles(), 'state': self.state()}

    def _start_catalogue(self, auto_check):
        sw = self.sw
        with self.lock:
            self.loading = True

        def run():
            try:
                skins = sw.catalogue()
                skins.sort(key=lambda s: (CLS_RANK.get(s['cls'], 10), s['order'], int(s['id'])))
                with self.lock:
                    if sw is not self.sw:
                        return
                    self.skins = skins
                    self.skins_ver += 1
                n_ok = sum(1 for s in skins if s['downloaded'])
                self.log(f'共 {len(skins)} 个主战者皮肤，其中 {n_ok} 个已下载到本地', 'info')
                if not getattr(self, 'demo', False) and hasattr(sw, 'foreign_scan'):
                    try:
                        found = sw.foreign_scan()
                    except Exception as ex:
                        found = None
                        self.log(f'检查游戏文件是否被别的 Mod 改过时出错：{ex}', 'debug')
                    if found is not None and sw is self.sw:
                        self._set_foreign(found, skins, sw)
                try:
                    kept, lost = sw.grown_status()
                except Exception as ex:
                    kept, lost = 0, []
                    self.log(f'检查写大的文件时出错：{ex}', 'debug')
                if kept or lost:
                    msg = f'写入的更大文件： {kept + len(lost)} 个文件里 {kept} 个还在'
                    if lost:
                        who = '、'.join(lost[:8]) + ('…' if len(lost) > 8 else '')
                        self.log(msg + f'，{len(lost)} 个已经被游戏换回原版或删掉（{who}）。说明游戏会核对文件大小，'
                                 '请把日志导出发给作者', 'warn')
                    else:
                        self.log(msg + '，都没有被游戏换回', 'info')
            except Exception as ex:
                self.log(f'读取皮肤列表失败：{ex}', 'error')
                self.log(traceback.format_exc(), 'debug')
                with self.lock:
                    self.game_error = f'读取皮肤列表失败：{ex}'
            finally:
                with self.lock:
                    self.loading = False
            self.refresh_meta()
            # 2026-12-16 挪到皮肤列表之后：手机上换旧版游戏代码要经 Shizuku 复制几十 MB，以前排在列表前面，
            # 这段时间主页一直是灰色占位块（用户截图「手机版主页不显示主战头像」）
            if sw is self.sw:
                self._fix_phone_stale_code(sw)       # 先于 120 帧和自动重新替换：它们都要在新代码上打补丁
                self.keep_fps(allow=auto_check)      # 先于自动重新替换，免得两边同时写 View.bytes
            if sw is self.sw and not self.demo and not self.running:
                # v2.3.4：先打卡面异画补丁、后开 120 帧，再还原/改方案时，判断高级异画的函数入口会被弄坏，
                # 游戏一打开牌组或手牌就卡死。打开工具时查一遍，坏了直接修（只把入口指回原版函数）
                try:
                    if not game_running():
                        for p in hotfix.repair(sw.data_dir):
                            self.log(f'已修复游戏代码（{p}）：判断高级异画的函数入口损坏，'
                                     '这会导致游戏打开牌组或手牌时卡死', 'ok')
                        # v2.3.6 及以前：国际服卡面异画补丁跳过了「卡号为 0」的检查，对手的暗牌卡号是 0，
                        # 一匹配到人就报错退回主页。打开工具时把旧补丁原地改成新写法
                        if sw.is_intl():
                            for p in hotfix_intl.upgrade(sw.data_dir):
                                self.log(f'已修复游戏代码（{p}）：卡面异画补丁会让对战一匹配到人就报错退回主页', 'ok')
                except Exception as ex:
                    self.log(f'检查游戏代码时出错：{ex}', 'debug')
            started = False
            if sw is self.sw and (self._engine_swaps() or self._applied_all()) \
                    and not (self.meta_info and self.meta_info.get('broken')):
                started = self.auto_check(allow_apply=auto_check and self.cfg.get('auto_rescan', True))
            if sw is self.sw:
                self._report_lost_pending(bool(started))
            if sw is self.sw and not self.running:
                self._backup_game_logs()
            else:
                self._refresh_checkup_alert()      # 游戏开着没备份：按已有的备份看上次游戏有没有出错
            self._prewarm(sw)
            self._kick_classic_bg(sw)

        threading.Thread(target=run, daemon=True).start()

    def _prewarm(self, sw):
        """后台预先导出缩略图，首屏不用等。"""
        from concurrent.futures import ThreadPoolExecutor
        ids = [s['id'] for s in self.skins]
        with self.lock:
            self.prewarm = {'done': 0, 'total': len(ids)}

        def one(sid):
            if self.quit_event.is_set() or sw is not self.sw:
                return
            for kind in ('thumb', 'icon'):
                try:
                    self.image(kind, sid)
                except Exception:
                    pass
            with self.lock:
                self.prewarm['done'] += 1

        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(one, ids))

    def _reopen_phone_dir(self, path):
        """手机版启动时标准位置没扫到，但上次用的目录（「重新扫描」在深处找到的）还在：接着用，不用每次打开都重新扫描。
        安装包里的 svapp 在这次调用结束后才记下「当前是哪个游戏」，所以等它处理完这次的报错再载入。"""
        def run():
            for _ in range(50):
                if self.game_error:
                    break
                time.sleep(0.1)
            try:
                self.set_game_dir(path, auto_check=True, auto_pick=not self.cfg.get('game_dir_manual'))
            except Exception as ex:
                self.game_error = str(ex)
                self.log(f'打开上次用的游戏目录失败：{ex}', 'error')
        threading.Thread(target=run, daemon=True).start()

    def _phone_dir_help(self, default):
        """手机版没有可用的游戏目录时的说明；查不了就用原来的提示。"""
        try:
            from . import phonedirs
            infos = phonedirs.scan()
            deep = phonedirs.usable(infos)
            if deep:
                return f'游戏资源在平时不用的位置：{deep[0]}。点「重新扫描」就能用。'
            return phonedirs.explain(infos)
        except Exception as ex:
            print(f'[手机目录] 查不了：{ex!r}', flush=True)
            return default

    def browse_dir(self):
        """「浏览…」/ 手机上的「重新扫描」。手机按平常的位置没扫到时，再往深处找一遍，还没有就说明原因（2026-12-19）。"""
        try:
            return self.browse()
        except ApiError as ex:
            if not self.is_phone() or ex.status == 409:
                raise
            try:
                from . import phonedirs
                infos = phonedirs.scan()
            except Exception as ex2:
                print(f'[手机目录] 查不了：{ex2!r}', flush=True)
                raise ex
            deep = phonedirs.usable(infos)
            if deep:
                return {'path': deep[0], 'state': self.set_game_dir(deep[0], auto_check=False, auto_pick=True)}
            raise ApiError(phonedirs.explain(infos))

    def choose_dir(self, path):
        """点选或粘贴的游戏目录。手机上选了没有资源的目录时说明原因。"""
        try:
            return self.set_game_dir(path, auto_check=False)
        except ApiError as ex:
            if not self.is_phone() or ex.status == 409 or self.sw:
                raise
            raise ApiError(self._phone_dir_help(str(ex)))

    def diag_report(self):
        """手机版「诊断」：安装包里的报告 + 影之诗各版本的数据放在哪（同一个文件里补上）。"""
        r = self.diag()
        try:
            from . import phonedirs
            r['text'] += '\n' + phonedirs.report(phonedirs.scan())
            if str(r.get('path') or '').startswith('/'):
                from svmobile import gopen
                with gopen(r['path'], 'wb') as fp:
                    fp.write(r['text'].encode('utf-8'))
        except Exception as ex:
            r['text'] += f'\n（数据位置这一节出错：{ex!r}）'
        return r

    def detect(self):
        out = []
        for d in detect_game_dirs():
            try:
                kind = game_kind(d)
            except Exception:
                kind = None
            out.append({'dir': d, 'persist': find_persistent(d), 'kind': kind})   # kind：'cn' 国服 / 'intl' 国际服 / None
        if self.is_phone() and not any(x['persist'] for x in out):
            # 一个都没扫到时 svapp 给的是国服默认位置，别当成「自动检测到」；改到更深的地方找（2026-12-19）
            out = []
            try:
                from . import phonedirs
                for d in phonedirs.usable(phonedirs.scan()):
                    out.append({'dir': d, 'persist': d, 'kind': game_kind(d)})
            except Exception as ex:
                print(f'[手机目录] 查不了：{ex!r}', flush=True)
        return out

    def browse(self):
        """弹出系统的“选择文件夹”对话框。"""
        result = {}

        def dlg():
            try:
                from .winpick import pick_folder
                init = self.cfg.get('game_dir')
                init = os.path.normpath(init) if init and os.path.isdir(init) else None
                result['path'] = pick_folder('选择影之诗安装目录（包含 *_Data 文件夹的那一层）', init)
            except Exception as ex:
                result['error'] = str(ex)

        t = threading.Thread(target=dlg, daemon=True)
        t.start()
        t.join()
        if result.get('error'):
            raise ApiError('无法打开文件夹选择框：' + result['error'], 500)
        path = result.get('path')
        if not path:
            return {'path': None, 'state': self.state()}
        return {'path': os.path.normpath(path), 'state': self.set_game_dir(path, auto_check=False)}

    # ------------------------------------------------------------ catalogue / preview / images
    def skins_payload(self):
        with self.lock:
            return {'ver': self.skins_ver, 'loading': self.loading, 'skins': self.skins,
                    'thumbVer': int(self.cfg.get('thumb_ver') or 0)}

    def _bump_thumbs(self):
        """主战者缩略图的版本号加一（2026-12-11 复核）：导入别处的替换记录、Mod 标记变化、一键还原原版后，
        同一个皮肤的缩略图内容变了，可 /img/thumb/<id> 有 24 小时浏览器缓存，界面会接着显示旧图。
        前端把这个版本号拼进图片地址；存在配置里，重开工具后也不会退回到以前缓存过的地址。"""
        with self.lock:
            self.cfg['thumb_ver'] = int(self.cfg.get('thumb_ver') or 0) + 1
            try:
                self._save_cfg()
            except OSError:
                pass

    def preview(self, a, b):
        self._require_game()
        if not a or not b or str(a) == str(b):
            raise ApiError('请选择两个不同的皮肤')
        return self.sw.preview(a, b)

    def image(self, kind, sid):
        sw = self.sw
        if not sw or not re.fullmatch(r'(?:c1_)?\d{1,10}', sid or ''):
            return None
        key = (kind, sid)
        with self.lock:
            lk = self.img_locks.setdefault(key, threading.Lock())
        with lk:
            p = sw.export_image(kind, sid, os.path.join(self.cache_dir, 'img'))
        err = getattr(sw, 'last_image_error', None)
        if p is None and err and not getattr(self, '_img_error_logged', False):
            self._img_error_logged = True        # 只记第一次：图片全坏时不刷屏
            first, _, detail = err.partition('\n')
            self.log(f'皮肤图片导出失败：{first}', 'error')
            self.log(detail, 'debug')
        return p

    # ------------------------------------------------------------ plan / options
    def set_plan(self, plan):
        swaps, seen = [], set()
        for item in plan or []:
            a, b = str(item.get('target', '')), str(item.get('source', ''))
            if not a or not b or a == b or a in seen:
                continue
            parts = item.get('parts')
            if parts is not None and not isinstance(parts, list):
                raise ApiError('parts 必须是列表')
            seen.add(a)
            swaps.append(swap_record(*swap_list([(a, b, parts)])[0]))
        with self.lock:
            self.cfg['swaps'] = swaps
            self._save_cfg()
        self._kick_precompute(swaps)
        return self.state()

    def _card_art(self):
        return [int(c) for c in self.cfg.get('card_art') or []]

    def _card_art_applied(self):
        return [int(c) for c in (self.sw.state.get('card_art') or [])] if self.sw and not self.demo else []

    # ------------------------------------------------------------ 记牌器小窗（2026-12-18）
    def _tracker_cfg(self):
        c = self.cfg.get('tracker') or {}
        return {'top': c.get('top', True) is not False, 'alpha': max(40, min(100, int(c.get('alpha') or 100)))}

    def _tracker_live(self):
        """跟着游戏日志读的记牌器；换了游戏目录或主数据更新了就重建。"""
        sw = self.sw
        mrow = sw._rows().get(MASTER_NAME) or {}
        key = (sw.data_dir, mrow.get('h'))
        if not self._trk or self._trk[0] != key:
            by_hash, base, info = sw.tracker_cards()
            self._trk = (key, cardtracker.Live(by_hash.get, base), info)
        return self._trk[1], self._trk[2]

    def _tracker_installed(self):
        """记牌器补丁在不在游戏里。看一遍代码要读几个大文件，结果按文件时间记着。"""
        sw = self.sw
        key = (sw.data_dir, tuple((p, os.stat(p).st_mtime_ns, os.path.getsize(p)) for p in hotfix.copies(sw.data_dir)))
        if not self._trk_in or self._trk_in[0] != key:
            self._trk_in = (key, bool(sw.tracker_applied()), sw.tracker_partial())
        return self._trk_in[1]

    def _tracker_rect(self):
        """每隔几秒看一眼小窗的大小和位置，变了就记下来，下次开在原处。"""
        now = time.time()
        if now - self._trk_rect_at < 2:
            return
        self._trk_rect_at = now
        try:
            h = trackerwin.find()
            r = trackerwin.rect(h) if h else None
        except Exception:
            return
        # 连着两次一样才记：刚开出来还没摆好、正在拖的时候不记
        if r and r == self._trk_rect and r != (self.cfg.get('tracker') or {}).get('rect'):
            with self.lock:
                self.cfg['tracker'] = dict(self.cfg.get('tracker') or {}, rect=r)
                self._save_cfg()
        self._trk_rect = r

    def tracker(self):
        """小窗轮询的内容。stage：unsupported 用不了 / nogame 没选游戏 / install 还没装进游戏 / ready。"""
        self._tracker_rect()
        t, p = self.task, self.pending
        res = {'win': self._tracker_cfg(), 'running': bool(self.running), 'version': VERSION,
               'task': {'label': t['label'], 'done': t['done'], 'total': t['total'], 'text': t['text']} if t else None,
               'waiting': bool(p and p['kind'] == 'apply'), 'wanted': bool(self.cfg.get('card_tracker'))}
        if not self.sw or self.demo:
            return dict(res, stage='nogame')
        if os.name != 'nt':
            return dict(res, stage='unsupported')
        if self.sw.is_intl():
            return self._tracker_intl(res)
        if not t and not self._tracker_installed():
            return dict(res, stage='install')
        with self._trk_lock:
            live, info = self._tracker_live()
            path = self.sw.game_log_path()
            if path:
                live.poll(path)
            return dict(res, stage='ready', partial=bool(self._trk_in and self._trk_in[2]), **self._tracker_view(live, info))

    def _tracker_view(self, live, info):
        """小窗要显示的内容；live 是 cardtracker.Live（国服读日志）或 memtracker.Live（国际服读内存）。"""
        card = lambda c: {'id': c, **(info.get(c) or {'name': f'#{c}', 'cost': 0, 'type': 0, 'rarity': 0})}   # noqa: E731
        b, d = live.battle, live.deck
        if live.new_deck or not b:
            total = d['cards'] if d else {}
            out = {'battle': None, 'left': dict(total), 'count': sum(total.values()), 'exact': True, 'unseen': 0, 'plays': []}
        else:
            total = b.deck
            left = b.remaining()
            out = {'battle': {'turn': b.turn, 'first': b.first, 'mulligan': not b.ended}, 'left': left,
                   'count': b.count if b.count is not None else sum(left.values()), 'exact': b.exact(), 'unseen': b.unseen,
                   'plays': [dict(card(c), token=bool(total) and c not in total) for c in b.plays]}
        left = out.pop('left')
        # 效果塞进牌库的牌不在卡组里，也列出来（n=0）
        out['cards'] = sorted((dict(card(c), n=total.get(c, 0), left=left.get(c, 0)) for c in set(total) | {c for c, n in left.items() if n > 0}),
                              key=lambda x: (x['cost'], x['id']))
        out['total'] = sum(total.values())
        out['deck'] = {'code': d['code'], 'url': d['url'], 'cls': cardtracker.CLASS_NAMES.get(d['cls'], ''),
                       'unknown': d['unknown']} if d else None
        return out

    def _tracker_intl(self, res):
        """国际服：不改游戏、不用安装，小窗开着时只读游戏内存（memtracker，2026-12-19）。"""
        sw = self.sw
        with self._trk_lock:
            key = (sw.data_dir, (sw._rows().get(MASTER_NAME) or {}).get('h'))
            if not self._trk_mem or self._trk_mem[0] != key:
                if self._trk_mem:
                    self._trk_mem[1].close()
                by_hash, base, info = sw.tracker_cards()
                self._trk_mem = (key, memtracker.Live({c: h for h, c in by_hash.items()}, base,
                                                      store=os.path.join(self.data_dir, 'tracker_decks.json')), info)
            _key, live, info = self._trk_mem
        live.touch()
        with live.lock:
            out = self._tracker_view(live, info)
            return dict(res, stage='ready', intl=True, mem=live.stage, memError=live.error if live.stage == 'error' else '',
                        choices=[{'key': k, 'name': live.decks[k]['name'] or '没起名的卡组',
                                  'cls': cardtracker.CLASS_NAMES.get(live.decks[k]['cls'], '')} for k in live.choices],
                        picked=bool(live.chosen), **out)

    def tracker_stop(self):
        """小窗关了：国际服马上停止读游戏内存，不用等它自己发现没人要数据。"""
        if self._trk_mem:
            self._trk_mem[1].stop()
        return {'ok': True}

    def tracker_deck(self, key):
        """国际服：有几副卡组都对得上时，用户在小窗里点选；key 为空 = 点错了，重新选。"""
        if self._trk_mem:
            self._trk_mem[1].choose(str(key))
        return self.tracker()

    def tracker_open(self):
        """点侧栏「记牌器」：开着就叫到前面，没开就开一个。"""
        if os.name != 'nt':
            raise ApiError('记牌器只支持电脑版')
        h = trackerwin.find()
        if h:
            trackerwin.show(h)
            return {'ok': True}
        url = f'http://127.0.0.1:{self.port}/tracker.html'
        c = self._tracker_cfg()
        w = webwin.open_window(url, self.data_dir, 'tracker', lambda t: self.log(t.replace('主窗口', '记牌器'), 'debug'),
                               tracker={'rect': (self.cfg.get('tracker') or {}).get('rect'), 'top': c['top'], 'alpha': c['alpha']})
        if w:
            self._trk_window = w                # 留着引用，窗口进程结束时好收尾
            return {'ok': True}
        exe = find_browser()
        if not exe:
            import webbrowser
            webbrowser.open(url)
            return {'ok': True}
        start_browser(exe, url, self.data_dir, trackerwin.SIZE)

        def settle():
            for _ in range(150):
                time.sleep(0.1)
                w = trackerwin.find()
                if w:
                    trackerwin.place(w, (self.cfg.get('tracker') or {}).get('rect'))
                    # 刚开出来浏览器还在自己摆窗口，会把置顶冲掉：过一会儿再设两次（2026-12-18 实测）
                    for wait in (0, 0.6, 1.4):
                        time.sleep(wait)
                        c = self._tracker_cfg()
                        trackerwin.apply(w, c['top'], c['alpha'])
                    return
        threading.Thread(target=settle, daemon=True).start()
        return {'ok': True}

    def tracker_win(self, body):
        """小窗自己的设置：置顶、透明度。"""
        with self.lock:
            c = self._tracker_cfg()
            if 'top' in body:
                c['top'] = bool(body['top'])
            if 'alpha' in body:
                try:
                    c['alpha'] = max(40, min(100, int(body['alpha'])))
                except (TypeError, ValueError):
                    raise ApiError('透明度要是数字')
            self.cfg['tracker'] = dict(self.cfg.get('tracker') or {}, **c)
            self._save_cfg()
        h = trackerwin.find()
        if h:
            trackerwin.apply(h, c['top'], c['alpha'])
        return c

    def tracker_install(self, on):
        """把记牌器装进游戏 / 从游戏里卸下：改设置，再走一遍一键替换；游戏开着就等它关掉后自动开始。"""
        self._require_game()
        if on and (os.name != 'nt' or self.sw.is_intl()):
            raise ApiError('记牌器只支持电脑版' if os.name != 'nt' else '国际服的记牌器不用安装，打开小窗就能用')
        with self.lock:
            self.cfg['card_tracker'] = bool(on)
            self._save_cfg()
            self.sw.card_tracker = bool(on)
        if self._game_busy():
            self.when_closed('wait', 'apply')
        else:
            self.apply()
        return self.tracker()

    def cards_payload(self):
        """可以换成动态异画的卡（主数据改了才重新读）。"""
        if not self.sw or self.demo:
            return {'cards': []}
        try:
            return {'cards': self.sw.card_art_list(), 'setfx': self.sw.setfx_list()}
        except Exception as ex:
            raise ApiError(f'读取卡牌数据失败：{ex}')

    def set_card_setfx(self, ids):
        """兑换券专属入场特效：要加上的普通卡 ID（卡面异画页里逐张选）。"""
        if not isinstance(ids, list):
            raise ApiError('ids 必须是列表')
        ids = sorted({int(x) for x in ids if str(x).isdigit()})
        with self.lock:
            self.cfg['card_setfx'] = ids
            self._save_cfg()
            if self.sw:
                self.sw.card_setfx = ids
        return self.state()

    def set_card_art(self, ids, quiet=None):
        """ids：显示成动态异画的卡；quiet：其中关掉入场立绘演出的卡（不传就保持原设置）。"""
        if not isinstance(ids, list):
            raise ApiError('ids 必须是列表')
        ids = sorted({int(x) for x in ids if str(x).isdigit()})
        if quiet is None:
            quiet = self.cfg.get('card_quiet') or []
        if not isinstance(quiet, list):
            raise ApiError('quiet 必须是列表')
        quiet = sorted({int(x) for x in quiet if str(x).isdigit() and int(x) in ids})
        with self.lock:
            self.cfg['card_art'] = ids
            self.cfg['card_quiet'] = quiet
            self._save_cfg()
            if self.sw:
                self.sw.card_art = ids
                self.sw.card_quiet = quiet
        return self.state()

    def sleeves_payload(self):
        if not self.sw or self.demo:
            return {'sleeves': []}
        try:
            items = self.sw.sleeve_list()
        except Exception as ex:
            raise ApiError(f'读取卡背失败：{ex}')
        with self.lock:
            self.sleeve_names = {x['id']: x['name'] for x in items}
        return {'sleeves': items}

    def _sleeve_name(self, sid):
        names = getattr(self, 'sleeve_names', None)
        if names is None and self.sw and not self.demo:
            try:
                self.sleeves_payload()
            except ApiError:
                pass
            names = getattr(self, 'sleeve_names', None) or {}
        return f'{(names or {}).get(str(sid), sid)}({sid})'

    def set_sleeves(self, pairs):
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        out, seen = [], set()
        for p in pairs:
            a, b = str(p.get('target', '')), str(p.get('source', ''))
            ok_b = b.isdigit() or (sleeve1.is_classic(b) and b[len(sleeve1.PREFIX):].isdigit())
            if b.startswith(thirdmod.MOD_PREFIX):
                # 卡背 Mod：Mod 里要有卡背材质包
                m = thirdmod.load_mod(self._mods_dir(), b)
                ok_b = bool(m and thirdmod.sleeve_asset(m))
                b = thirdmod.MOD_PREFIX + thirdmod.norm_mod_id(b) if ok_b else b
            if not a.isdigit() or not ok_b or a == b or a in seen:
                continue
            seen.add(a)
            out.append([a, b])
        with self.lock:
            self.cfg['sleeves'] = out
            self._save_cfg()
        return self.state()

    def homes_payload(self):
        if not self.sw or self.demo:
            return {'homes': []}
        try:
            homes = self.sw.home_list()
        except Exception as ex:
            raise ApiError(f'读取主页插画失败：{ex}')
        with self.lock:
            self.home_names = {h['id']: h['name'] for h in homes}
        return {'homes': homes}

    def _home_name(self, hid):
        names = getattr(self, 'home_names', None)
        if names is None and self.sw and not self.demo:
            try:
                self.homes_payload()
            except ApiError:
                pass
            names = getattr(self, 'home_names', None) or {}
        return f'{(names or {}).get(str(hid), hid)}({hid})'

    def set_home_swaps(self, pairs):
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        out, seen = [], set()
        for p in pairs:
            a, b = str(p.get('target', '')), str(p.get('source', ''))
            if not a.isdigit() or not b.isdigit() or a == b or a in seen:
                continue
            seen.add(a)
            out.append([a, b])
        with self.lock:
            self.cfg['home_swaps'] = out
            self._save_cfg()
        return self.state()

    def _card_quiet(self):
        art = set(self._card_art())
        return sorted(int(c) for c in self.cfg.get('card_quiet') or [] if int(c) in art)

    def _card_quiet_applied(self):
        return sorted(int(c) for c in (self.sw.state.get('card_quiet') or [])) if self.sw and not self.demo else []

    def _card_setfx(self):
        """选了专属入场特效的兑换券卡（普通卡 ID）。"""
        return sorted({int(c) for c in self.cfg.get('card_setfx') or [] if str(c).isdigit()})

    def _card_setfx_eff(self):
        """其中实际会生效的（有特效、资源已下载）：和替换记录比较用这个，免得没下载的卡一直提示要重新替换。"""
        if not self.sw or self.demo:
            return self._card_setfx()
        try:
            return self.sw.setfx_effective()
        except Exception:
            return self._card_setfx()

    def _card_setfx_applied(self):
        return sorted(int(c) for c in (self.sw.state.get('card_setfx') or [])) if self.sw and not self.demo else []

    def _frame_gold(self):
        """要显示暗金框的普通卡 ID（卡牌风格列表里逐张选）。"""
        return sorted({int(c) for c in self.cfg.get('frame_gold_cards') or [] if str(c).isdigit()})

    def _frame_gold_applied(self):
        if not self.sw or self.demo:
            return []
        st = self.sw.state
        if st.get('frame_gold') and not st.get('frame_gold_cards'):
            return [0]                    # 旧版总开关替换进去的（所有暗金卡）：和任何逐张选的都不一样，界面提示要重新替换
        return sorted(int(c) for c in st.get('frame_gold_cards') or [])

    def _foil_scenes(self):
        return norm_foil_scenes(self.cfg.get('foil_scenes'))

    def _foil_scenes_applied(self):
        return norm_foil_scenes(self.sw.state.get('foil_scenes')) if self.sw and not self.demo else []

    def set_foil_scenes(self, scenes):
        """设置“全部普卡显示为官方闪卡”的生效场景（'battle'|'deck'|'collection' 的子集）。"""
        if scenes is None:
            scenes = []
        if not isinstance(scenes, list):
            raise ApiError('scenes 必须是列表')
        norm = norm_foil_scenes(scenes)
        with self.lock:
            self.cfg['foil_scenes'] = norm
            self._save_cfg()
            if self.sw:
                self.sw.foil_scenes = norm
        return self.state()

    def _names(self):
        out = {}
        for k, v in (self.cfg.get('names') or {}).items():
            try:
                n = int(k)
            except (TypeError, ValueError):
                continue
            name = str(v).strip()
            if name:
                out[str(n)] = name
        return out

    def _names_applied(self):
        if not self.sw or self.demo:
            return {}
        return {str(k): str(v) for k, v in ((self.sw.state or {}).get('names') or {}).items()}

    def _avatar(self):
        """乐园小人替换：[[槽位, 原模型, 显示成]]，见 core.SkinSwapper.AVATAR_SLOTS。"""
        out, seen = [], set()
        for x in (self.cfg.get('avatar') or []):
            if not isinstance(x, (list, tuple)) or len(x) != 3:
                continue
            slot, src, dst = (str(x[0]).strip(), str(x[1]).strip(), str(x[2]).strip())
            if not slot or not src or not dst or src == dst:
                continue
            key = (slot, src, dst)
            if key in seen:
                continue
            seen.add(key)
            out.append([slot, src, dst])
        return out

    def _avatar_applied(self):
        if not self.sw or self.demo:
            return []
        return [list(x) for x in ((self.sw.state or {}).get('avatar') or [])]

    def _avatar_thumb_path(self, name):
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'avatar_thumbs')
        if not re.match(r'^[A-Za-z0-9_]+$', name or ''):
            return None
        p = os.path.join(base, name + '.webp')
        return p if os.path.isfile(p) else None

    def avatar_thumbs(self):
        """套装缩略图：{模型名: /api/avatar_thumb?name=...}（只列有图的）。"""
        out = {}
        for slot in (self.sw.avatar_models() if self.sw and not self.demo else []):
            if slot.get('slot') != 'costume':
                continue
            for m in slot.get('models') or []:
                if self._avatar_thumb_path(m):
                    out[m] = '/api/avatar_thumb?name=' + m
        return out

    def avatar_thumb_bytes(self, name):
        p = self._avatar_thumb_path(name)
        if not p:
            raise ApiError('没有这张缩略图')
        with open(p, 'rb') as f:
            return f.read()

    def avatar_icon_bytes(self, kind, item_id):
        """乐园上衣 / 动作图标（从游戏资源解出来，见 core.avatar_icon）。"""
        if not self.sw or self.demo:
            raise ApiError('没有游戏目录')
        data = self.sw.avatar_icon(kind, item_id)
        if not data:
            raise ApiError('游戏里没有这个图标')
        return data

    def avatar_payload(self):
        slots = self.sw.avatar_models() if self.sw and not self.demo else []
        try:
            costumes = self.sw.avatar_costumes() if self.sw and not self.demo else []
        except Exception as ex:
            self.log(f'读取乐园小人变身套装失败：{ex}', 'warn')
            costumes = []
        for c in costumes:
            if self._avatar_thumb_path(c['model']):
                c['thumb'] = '/api/avatar_thumb?name=' + c['model']
        # 旧配置里套装按模型名记，换成套装 ID（界面按 ID 显示名字）
        by_model = {c['model']: c['id'] for c in costumes}
        lst = [[s, by_model.get(a, a), by_model.get(b, b)] if s == 'costume' else [s, a, b] for s, a, b in self._avatar()]
        try:
            extras = self.sw.avatar_extras() if self.sw and not self.demo else {}
        except Exception as ex:
            self.log(f'读取乐园小人上衣/动作列表失败：{ex}', 'warn')
            extras = {}
        return {'list': lst, 'applied': self._avatar_applied(), 'costumes': costumes,
                'slots': [s for s in slots if s.get('slot') != 'costume'], 'thumbs': self.avatar_thumbs() if slots else {},
                'tops': extras.get('tops') or [], 'emotes': extras.get('emotes') or [],
                'dedicated': extras.get('dedicated') or [], 'intl': bool(self.sw and not self.demo and self.sw.is_intl())}

    def set_avatar(self, lst):
        if lst is None:
            lst = []
        if not isinstance(lst, list):
            raise ApiError('列表格式不对')
        clean = []
        for x in lst:
            if not isinstance(x, (list, tuple)) or len(x) != 3:
                continue
            slot, src, dst = (str(x[0]).strip(), str(x[1]).strip(), str(x[2]).strip())
            if not slot or not src or not dst or src == dst:
                continue
            clean.append([slot, src, dst])
        with self.lock:
            self.cfg['avatar'] = clean
            self._save_cfg()
            if self.sw:
                self.sw.avatar = [tuple(x) for x in clean]
        return self.state()

    def names_payload(self):
        if not self.sw or self.demo:
            return {'cards': []}
        try:
            return {'cards': self.sw.name_list()}
        except Exception as ex:
            raise ApiError(f'读取卡牌列表失败：{ex}')

    def set_names(self, names):
        """names：{基础卡 ID: 新名字}，空名字 = 恢复原名。"""
        if not isinstance(names, dict):
            raise ApiError('names 必须是对象')
        clean = {}
        for k, v in names.items():
            try:
                cid = int(k)
            except (TypeError, ValueError):
                continue
            name = str(v).strip()
            if name:
                if len(name) > 40:
                    raise ApiError('卡名最多 40 个字')
                clean[str(cid)] = name
        with self.lock:
            self.cfg['names'] = clean
            self._save_cfg()
            if self.sw:
                self.sw.names = clean
        return self.state()

    def receive_mod_upload(self, rfile, n, name):
        """手机版选的 Mod 压缩包：边收边写到数据目录再导入，不整个读进内存（2026-12-20；以前转成 base64 发，要占包的 3～4 倍）。"""
        import tempfile
        self._require_game()
        os.makedirs(self.data_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='svmod_up_', suffix='.zip', dir=self.data_dir)
        try:
            with os.fdopen(fd, 'wb') as fp:
                while n > 0:
                    b = rfile.read(min(4 << 20, n))
                    if not b:
                        raise ApiError('文件没有传完整（连接中断），请重试')
                    fp.write(b)
                    n -= len(b)
            return self.import_mod({'path': tmp, 'name': name[:-4] if name.lower().endswith('.zip') else name or None})
        except OSError as ex:
            raise ApiError(f'保存 Mod 压缩包失败：{ex}')
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def import_mod(self, body):
        """扫描并导入第三方 Mod（支持文件夹路径、压缩包路径或浏览器上传的 base64 .zip）。"""
        import base64
        import tempfile
        self._require_game()
        from .core import ASSET_ANY, categorize
        mode = str(body.get('mode') or '')
        src_path = body.get('path')
        name = body.get('name')
        tmp_zip = None
        if body.get('data'):
            raw_b64 = str(body['data'])
            if ',' in raw_b64[:128]:
                raw_b64 = raw_b64.split(',', 1)[1]
            try:
                zbytes = base64.b64decode(raw_b64, validate=False)
            except Exception:
                raise ApiError('压缩包数据损坏，请重试')
            if not zbytes:
                raise ApiError('没有收到文件内容')
            os.makedirs(self.data_dir, exist_ok=True)
            fd, tmp_zip = tempfile.mkstemp(prefix='svmod_up_', suffix='.zip', dir=self.data_dir)
            with os.fdopen(fd, 'wb') as fp:
                fp.write(zbytes)
            src_path = tmp_zip
            if name and str(name).lower().endswith('.zip'):
                name = str(name)[:-4]
        elif not src_path:
            if os.name != 'nt':
                raise ApiError('手机/网页请使用「上传压缩包 (.zip)」导入第三方 Mod')
            result = {}

            def dlg():
                try:
                    from .winpick import pick_file, pick_folder
                    if mode == 'folder':
                        result['path'] = pick_folder('选择第三方 Mod 文件夹')
                    else:
                        result['path'] = pick_file(
                            '选择第三方 Mod 压缩包',
                            (('Mod 压缩包 (*.zip;*.7z;*.rar)', '*.zip;*.7z;*.rar'), ('所有文件', '*.*')),
                        )
                except Exception as ex:
                    result['error'] = str(ex)

            t = threading.Thread(target=dlg, daemon=True)
            t.start()
            t.join()
            if result.get('error'):
                raise ApiError('无法打开选择框：' + result['error'], 500)
            src_path = result.get('path')
            if not src_path:
                return {'cancelled': True, 'state': self.state()}

        try:
            rows = self.sw._rows()
            extra_rows = []
            pers = [find_persistent(d) for d in [self.cfg.get('game_dir'), *(self.cfg.get('game_dirs') or {}).values()] if d]
            cur_dir = os.path.normcase(os.path.normpath(self.cfg.get('game_dir') or ''))
            for d in (self.cfg.get('game_dirs') or {}).values():
                if not d or os.path.normcase(os.path.normpath(d)) == cur_dir or not find_persistent(d):
                    continue
                try:
                    extra_rows.append(SkinSwapper(d, self.data_dir)._rows())
                except Exception:
                    pass
            mf = thirdmod.scan_and_import(src_path, self._mods_dir(), rows, ASSET_ANY, categorize,
                                          name=name, extra_rows=extra_rows, game_dirs=[p for p in pers if p])
        except ValueError as ex:
            raise ApiError(str(ex))
        except Exception as ex:
            raise ApiError(f'扫描第三方 Mod 失败：{ex}')
        finally:
            if tmp_zip and os.path.isfile(tmp_zip):
                try:
                    os.remove(tmp_zip)
                except OSError:
                    pass
        if thirdmod.mod_kind(mf) == 'sleeve':
            with self.lock:
                self.sleeve_names = None            # 卡背列表里多了这个 Mod
            self.log(f'已导入卡背 Mod「{mf["name"]}」' + (f'（作者 {mf["author"]}）' if mf.get('author') else '')
                     + '：到「卡背」页，把它选在「换成」就能用', 'ok')
            return {'imported': mf['id'], 'kind': 'sleeve', 'assetCount': mf['asset_count'],
                    'unmatchedCount': mf.get('unmatched_count', 0), 'origId': mf.get('orig_id'), 'state': self.state()}
        orig_desc = self._name(mf['orig_id']) if mf.get('orig_id') else '未知'
        msg = f'已导入第三方 Mod「{mf["name"]}」：识别 {mf["asset_count"]} 个资源（来自 {orig_desc}）'
        if mf.get('unmatched_count'):
            msg += f'，另有 {mf["unmatched_count"]} 个文件未识别'
        if mf.get('labels'):
            msg += f'；带了 {len(mf["labels"])} 条人物名字/语音字幕，替换时优先用 Mod 里的'
        else:
            msg += f'；没带人物名字和语音字幕，替换时用 {orig_desc} 的'
        self.log(msg, 'ok')
        return {'imported': mf['id'], 'kind': 'leader', 'assetCount': mf['asset_count'], 'unmatchedCount': mf.get('unmatched_count', 0),
                'origId': mf.get('orig_id'), 'state': self.state()}

    def set_mods_plan(self, items):
        from .core import norm_parts
        if not isinstance(items, list):
            raise ApiError('items 必须是列表')
        mdir = self._mods_dir()
        out, seen = [], set()
        for it in items:
            if not isinstance(it, dict):
                continue
            a = str(it.get('target', ''))
            mid = thirdmod.norm_mod_id(it.get('modId', ''))
            m = thirdmod.load_mod(mdir, mid) if a and mid and a not in seen else None
            if not m or thirdmod.mod_kind(m) == 'sleeve':
                continue
            p = norm_parts(it.get('parts'))
            seen.add(a)
            out.append({'target': a, 'modId': mid, 'parts': list(p) if p else None})
        with self.lock:
            self.cfg['mods'] = out
            self._save_cfg()
        return self.state()

    def mod_action(self, body):
        act = str(body.get('action') or '')
        mid = thirdmod.norm_mod_id(body.get('modId', ''))
        if not mid:
            raise ApiError('缺少 modId')
        if act == 'rename':
            try:
                mf = thirdmod.rename_mod(self._mods_dir(), mid, body.get('name', ''))
                self.log(f'第三方 Mod 已改名为「{mf["name"]}」', 'info')
            except ValueError as ex:
                raise ApiError(str(ex))
            return self.state()
        if act == 'delete':
            name = self._mod_name(mid)
            with self.lock:
                thirdmod.delete_mod(self._mods_dir(), mid)
                self.cfg['mods'] = [x for x in (self.cfg.get('mods') or []) if thirdmod.norm_mod_id(x.get('modId')) != mid]
                self.cfg['sleeves'] = [x for x in (self.cfg.get('sleeves') or []) if str(x[1]) != thirdmod.MOD_PREFIX + mid]
                self.sleeve_names = None
                self._save_cfg()
            self.log(f'已删除第三方 Mod：{name}', 'info')
            return self.state()
        raise ApiError(f'未知操作：{act}')

    def _card_style(self):
        return norm_styles(self.cfg.get('card_style'))

    def _card_style_applied(self):
        return norm_styles(self.sw.state.get('card_style')) if self.sw and not self.demo else {}

    def card_styles_payload(self):
        if not self.sw or self.demo:
            return {'cards': []}
        try:
            return {'cards': self.sw.card_style_list()}
        except Exception as ex:
            raise ApiError(f'读取卡牌风格失败：{ex}')

    def set_card_style(self, styles, keep_voice=None, voice=None, gold=None):
        """styles：{普通卡 ID: 风格 ID}；keep_voice：其中保留原版语音的卡（不传就保持原设置）；
        gold：要显示暗金框的普通卡 ID 列表（逐张选，不传就保持原设置）。"""
        if not isinstance(styles, dict):
            raise ApiError('styles 必须是对象')
        st = {k: v for k, v in norm_styles(styles).items() if v}
        if keep_voice is None:
            keep_voice = self.cfg.get('card_style_keepvoice') or []
        if not isinstance(keep_voice, list):
            raise ApiError('keepVoice 必须是列表')
        keep_voice = sorted({int(x) for x in keep_voice if str(x).isdigit() and int(x) in st})
        if voice is None:
            voice = self.cfg.get('card_style_voice', True) is not False
        if gold is not None:
            if not isinstance(gold, list):
                raise ApiError('goldCards 必须是列表')
            gold = sorted({int(x) for x in gold if str(x).isdigit()})
        with self.lock:
            self.cfg['card_style'] = {str(k): v for k, v in st.items()}
            self.cfg['card_style_keepvoice'] = keep_voice
            self.cfg['card_style_voice'] = bool(voice)
            if gold is not None:
                self.cfg['frame_gold_cards'] = gold
            self._save_cfg()
            if self.sw:
                self.sw.card_style = st
                self.sw.card_style_keepvoice = keep_voice
                self.sw.card_style_voice = bool(voice)
                if gold is not None:
                    self.sw.frame_gold_cards = gold
        return self.state()

    def _card_faces(self):
        return norm_faces(self.cfg.get('card_faces'))

    def _card_faces_applied(self):
        return norm_faces(self.sw.state.get('card_faces')) if self.sw and not self.demo else []

    def card_faces_payload(self):
        if not self.sw or self.demo:
            return {'cards': [], 'classes': {}}
        try:
            return self.sw.card_face_list()
        except Exception as ex:
            raise ApiError(f'读取卡牌数据失败：{ex}')

    def set_card_faces(self, pairs):
        """pairs：[{target: 显示成别的卡面的卡, source: 用谁的卡面, voice: 语音也换, foil: 用来源卡的动态异画, name: 名字也换}]。"""
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        faces = norm_faces([(p.get('target'), p.get('source'), p.get('voice', True) is not False, bool(p.get('foil')),
                             bool(p.get('name')))
                            for p in pairs if isinstance(p, dict)])
        with self.lock:
            self.cfg['card_faces'] = faces
            self._save_cfg()
            if self.sw:
                self.sw.card_faces = faces
        return self.state()

    def _custom_cards_dir(self):
        return os.path.join(self.data_dir, 'custom_cards')

    def _custom_cards(self):
        return norm_custom_cards(self.cfg.get('custom_cards'))

    def _custom_cards_applied(self):
        return norm_custom_cards(self.sw.state.get('custom_cards')) if self.sw and not self.demo else {}

    def _custom_cards_state(self, data=None):
        cc = self._custom_cards() if data is None else norm_custom_cards(data)
        out = {}
        for cid_s, item in cc.items():
            out[cid_s] = {
                'cid': item['cid'],
                'fit': item['fit'],
                'evoSame': item['evoSame'],
                'normalUrl': f'/img/customcard/{item["normal"]["file"]}',
                'evoUrl': f'/img/customcard/{item["evo"]["file"]}' if item.get('evo') else '',
                'normalSha1': item['normal']['sha1'],
                'evoSha1': item['evo']['sha1'] if item.get('evo') else '',
            }
        return out

    def _prune_custom_card_files(self):
        d = self._custom_cards_dir()
        if not os.path.isdir(d):
            return
        keep = self._profile_image_files('custom_cards')
        for src in (self._custom_cards(), self._custom_cards_applied()):
            for item in src.values():
                if item.get('normal') and item['normal'].get('file'):
                    keep.add(item['normal']['file'])
                if item.get('evo') and item['evo'].get('file'):
                    keep.add(item['evo']['file'])
        for fn in os.listdir(d):
            if fn not in keep:
                try:
                    os.remove(os.path.join(d, fn))
                except OSError:
                    pass

    def _card_name(self, cid):
        cid_s = str(cid)
        sw = self.sw
        if sw:
            try:
                labels, _ = sw._labels()
                if f'CN_{cid_s}' in labels:
                    return str(labels[f'CN_{cid_s}'])
            except Exception:
                pass
        return cid_s

    def custom_card_file(self, name):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+\.(png|jpg|jpeg|webp|bmp)', str(name or '')):
            return None
        p = os.path.join(self._custom_cards_dir(), name)
        return p if os.path.isfile(p) else None

    def set_custom_cards(self, body):
        """管理自定义卡面：action = set / update / remove / clear。"""
        import base64
        import hashlib
        import io
        from PIL import Image
        act = str(body.get('action') or 'set')
        if act == 'clear':
            with self.lock:
                self.cfg['custom_cards'] = {}
                self._save_cfg()
                if self.sw:
                    self.sw.custom_cards = {}
                self._prune_custom_card_files()
            self.log('已清空全部自定义卡面', 'info')
            return self.state()

        try:
            cid = int(body.get('cid'))
        except (TypeError, ValueError):
            raise ApiError('无效的卡牌 ID')
        cid_s = str(cid)
        cc = self._custom_cards()

        if act == 'remove':
            with self.lock:
                cc.pop(cid_s, None)
                self.cfg['custom_cards'] = cc
                self._save_cfg()
                if self.sw:
                    self.sw.custom_cards = cc
                self._prune_custom_card_files()
            self.log(f'已移除自定义卡面：{self._card_name(cid)}', 'info')
            return self.state()

        if act == 'update':
            item = cc.get(cid_s)
            if not item:
                raise ApiError('这张卡还没有自定义图片')
            if body.get('fit') in ('cover', 'contain'):
                item['fit'] = body['fit']
            if 'evoSame' in body:
                item['evoSame'] = bool(body['evoSame'])
            if body.get('clearSlot') == 'evo':
                item['evo'] = None
            with self.lock:
                self.cfg['custom_cards'] = norm_custom_cards(cc)
                self._save_cfg()
                if self.sw:
                    self.sw.custom_cards = self._custom_cards()
                self._prune_custom_card_files()
            return self.state()

        if act != 'set':
            raise ApiError(f'未知操作：{act}')

        slot = 'evo' if body.get('slot') == 'evo' else 'normal'
        data = str(body.get('data') or '')
        if ',' in data[:128]:
            data = data.split(',', 1)[1]
        try:
            raw = base64.b64decode(data, validate=False)
        except Exception:
            raise ApiError('图片数据损坏，请重新选择')
        if not raw:
            raise ApiError('没有收到图片内容')
        if len(raw) > self.BG_MAX:
            raise ApiError('图片太大了（请换 30 MB 以内的图片）')
        try:
            im = memuse.open_image(raw, 'RGBA', 2048)
            if max(im.size) > 2048:
                im.thumbnail((2048, 2048), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format='PNG', optimize=False, compress_level=4)
            png_bytes = buf.getvalue()
        except memuse.ImageTooBig as ex:
            raise ApiError(str(ex))
        except Exception:
            raise ApiError('认不出这张图片，请使用 JPG、PNG、WebP 或 BMP 格式')

        digest = hashlib.sha1(png_bytes).hexdigest()
        fname = f'{cid_s}_{slot[0]}_{digest[:12]}.png'
        out_dir = self._custom_cards_dir()
        os.makedirs(out_dir, exist_ok=True)
        dst = os.path.join(out_dir, fname)
        if not os.path.isfile(dst):
            tmp = dst + '.tmp'
            with open(tmp, 'wb') as fp:
                fp.write(png_bytes)
            os.replace(tmp, dst)

        with self.lock:
            cc = self._custom_cards()
            cur = cc.get(cid_s) or {
                'cid': cid,
                'fit': 'contain' if body.get('fit') == 'contain' else 'cover',
                'evoSame': bool(body.get('evoSame', True)),
                'normal': None,
                'evo': None,
            }
            if body.get('fit') in ('cover', 'contain'):
                cur['fit'] = body['fit']
            if 'evoSame' in body:
                cur['evoSame'] = bool(body['evoSame'])
            cur[slot] = {'file': fname, 'sha1': digest}
            if slot == 'evo' and not cur.get('normal'):
                # 仅先传进化图时也先占位为主图，避免不完整结构
                cur['normal'] = dict(cur['evo'])
            cc[cid_s] = cur
            normed = norm_custom_cards(cc)
            self.cfg['custom_cards'] = normed
            self._save_cfg()
            if self.sw:
                self.sw.custom_cards = normed
            self._prune_custom_card_files()
        self.log(f'已设置自定义卡面（{self._card_name(cid)} · {"进化后" if slot == "evo" else "主卡面"}）', 'ok')
        return self.state()

    # ------------------------------------------------------------ 战场背景
    def _stages_dir(self):
        return os.path.join(self.data_dir, 'stages')

    def _stages(self):
        return stagemod.norm_stages(self.cfg.get('stages'))

    def _stages_applied(self):
        return stagemod.norm_stages(self.sw.state.get('stages')) if self.sw and not self.demo else {}

    def _stages_state(self, data=None):
        st = self._stages() if data is None else stagemod.norm_stages(data)
        return {k: dict(v, url=f'/img/stagesrc/{v["file"]}') for k, v in st.items()}

    def _prune_stage_files(self):
        d = self._stages_dir()
        if not os.path.isdir(d):
            return
        keep = {v['file'] for src in (self._stages(), self._stages_applied()) for v in src.values()}
        keep |= self._profile_image_files('stages')
        for fn in os.listdir(d):
            if fn not in keep:
                try:
                    os.remove(os.path.join(d, fn))
                except OSError:
                    pass

    def stage_file(self, name):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+\.png', str(name or '')):
            return None
        p = os.path.join(self._stages_dir(), name)
        return p if os.path.isfile(p) else None

    def stage_list(self):
        """游戏里的对战场地：[{id, downloaded}]（封面图走 /img/stage/<id>，原背景走 /img/field/<id>）。"""
        if not self.sw or self.demo:
            return {'stages': []}
        rows = self.sw._rows()
        out = []
        for sid in stagemod.stage_ids(rows):
            ok = all(f.format(sid) in rows and self.sw._file_ok(rows[f.format(sid)]) for f in stagemod.SCENES)
            out.append({'id': sid, 'downloaded': ok})
        return {'stages': out, 'aspect': SkinSwapper.STAGE_ASPECT}

    # ------------------------------------------------------------ 场景互换（2026-12-12，stage.apply_swaps）
    def _stage_swaps(self):
        return stagemod.norm_stage_swaps(self.cfg.get('stage_swaps'))

    def _stage_swaps_want(self):
        """替换时真正会写进去的（来源场景没下载的不算，免得一直显示有改动）。"""
        if not self.sw or self.demo:
            return self._stage_swaps()
        return self.sw.stage_swaps_effective()

    def _stage_swaps_applied(self):
        return stagemod.norm_stage_swaps(self.sw.state.get('stage_swaps')) if self.sw and not self.demo else {}

    def _scene_label(self, sc):
        nm = stagemod.FIELD_NAMES.get(int(sc))
        return f'{sc} 号场景' + (f'（{nm}）' if nm else '')

    def _field_info(self):
        """原版场地表 {场地: (场景, BGM)}，按资源索引缓存（主数据读一次要零点几秒）。"""
        rows = self.sw._rows()
        mrow = rows.get(MASTER_NAME)
        key = (mrow or {}).get('h')
        c = getattr(self, '_field_cache', None)
        if c and c[0] == key:
            return c[1]
        info = {}
        if mrow:
            data = self.sw._read_orig(mrow)
            if data:
                from .master import MasterMemory
                info = stagemod.field_rows(MasterMemory(data))
        self._field_cache = (key, info)
        return info

    def stage_swap_list(self):
        """场景互换页：能换的场地（主数据里有、有封面图的）和能选的来源场景（已下载），每个场景配过的 BGM。"""
        if not self.sw or self.demo:
            return {'fields': [], 'scenes': []}
        rows = self.sw._rows()
        fields = self._field_info()
        covers = set(stagemod.stage_ids(rows))
        ok = self.sw.scenes_downloaded(rows)
        bgms = stagemod.scene_bgms(fields)
        own = {fid: v for fid, v in fields.items() if fid in covers}

        def bgm_label(b):
            f = next((fid for fid, (sc, bb) in sorted(fields.items()) if bb == b and fid == sc), None)
            if f is None:
                return b
            nm = stagemod.FIELD_NAMES.get(f)
            return f'{f} 号场地原曲' + (f'（{nm}）' if nm else '')
        return {
            'fields': [{'id': fid, 'scene': sc, 'bgm': b, 'bgmLabel': bgm_label(b),
                        'name': stagemod.FIELD_NAMES.get(fid, '')} for fid, (sc, b) in sorted(own.items())],
            'scenes': [{'id': sc, 'name': stagemod.FIELD_NAMES.get(sc, ''), 'downloaded': sc in ok,
                        'cover': sc in covers,
                        'bgms': [{'id': b, 'label': bgm_label(b)} for b in bgms.get(sc, [])]}
                       for sc in sorted(set(bgms) | (ok & covers))],
        }

    def set_stage_swap(self, body):
        """场景互换：action = set（target, scene, bgm）/ remove（target）/ clear。"""
        act = str(body.get('action') or 'set')
        ss = self._stage_swaps()
        if act == 'clear':
            ss = {}
        else:
            try:
                t = int(body.get('target'))
            except (TypeError, ValueError):
                raise ApiError('无效的场地编号')
            if act == 'remove':
                ss.pop(str(t), None)
            elif act == 'set':
                try:
                    sc = int(body.get('scene'))
                except (TypeError, ValueError):
                    raise ApiError('无效的场景编号')
                bgm = str(body.get('bgm') or '')
                fields = self._field_info() if self.sw and not self.demo else {}
                if fields and t not in fields:
                    raise ApiError(f'游戏里没有 {t} 号场地')
                if fields and bgm and bgm not in {b for _s, b in fields.values()}:
                    raise ApiError('没有这首 BGM')
                if fields and sc == fields[t][0] and (not bgm or bgm == fields[t][1]):
                    ss.pop(str(t), None)            # 换回自己的场景、BGM 也没变：等于取消
                else:
                    ss[str(t)] = {'scene': sc, 'bgm': bgm}
            else:
                raise ApiError(f'未知操作：{act}')
        with self.lock:
            self.cfg['stage_swaps'] = stagemod.norm_stage_swaps(ss)
            self._save_cfg()
            if self.sw:
                self.sw.stage_swaps = self._stage_swaps()
        if act == 'clear':
            self.log('已清空全部场景互换', 'info')
        elif act == 'remove' or str(t) not in self.cfg['stage_swaps']:
            self.log(f'已取消 {t} 号场地的场景互换（替换后恢复原样）', 'info')
        else:
            self.log(f'{t} 号场地对战时换成 {self._scene_label(sc)}，点「一键替换」生效', 'ok')
        return self.state()

    def set_stages(self, body):
        """战场背景：action = set（选图片，可带构图）/ update（只改构图）/ remove / clear。"""
        import base64
        import hashlib
        import io
        from PIL import Image
        act = str(body.get('action') or 'set')
        if act == 'clear':
            with self.lock:
                self.cfg['stages'] = {}
                self._save_cfg()
                if self.sw:
                    self.sw.stages = {}
                self._prune_stage_files()
            self.log('已清空全部战场背景', 'info')
            return self.state()
        try:
            sid = int(body.get('sid'))
        except (TypeError, ValueError):
            raise ApiError('无效的场地编号')
        k = str(sid)
        st = self._stages()
        recipe = stagemod.norm_recipe(dict(st.get(k) or {}, **(body.get('recipe') or {})))
        if act == 'remove':
            st.pop(k, None)
        elif act == 'update':
            if k not in st:
                raise ApiError('这个场地还没有选图片')
            st[k].update(recipe)
        elif act == 'set':
            data = str(body.get('data') or '')
            if ',' in data[:128]:
                data = data.split(',', 1)[1]
            try:
                raw = base64.b64decode(data, validate=False)
            except Exception:
                raise ApiError('图片数据损坏，请重新选择')
            if not raw:
                raise ApiError('没有收到图片内容')
            if len(raw) > self.BG_MAX:
                raise ApiError('图片太大了（请换 30 MB 以内的图片）')
            try:
                im = memuse.open_image(raw, 'RGB', 8192)
                if max(im.size) > 8192:
                    im.thumbnail((8192, 8192), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format='PNG', compress_level=4)
                png = buf.getvalue()
            except memuse.ImageTooBig as ex:
                raise ApiError(str(ex))
            except Exception:
                raise ApiError('认不出这张图片，请使用 JPG、PNG、WebP 或 BMP 格式')
            digest = hashlib.sha1(png).hexdigest()
            fname = f'{k}_{digest[:12]}.png'
            os.makedirs(self._stages_dir(), exist_ok=True)
            dst = os.path.join(self._stages_dir(), fname)
            if not os.path.isfile(dst):
                with open(dst + '.tmp', 'wb') as fp:
                    fp.write(png)
                os.replace(dst + '.tmp', dst)
            st[k] = dict({'sid': sid, 'file': fname, 'sha1': digest}, **recipe)
        else:
            raise ApiError(f'未知操作：{act}')
        with self.lock:
            self.cfg['stages'] = stagemod.norm_stages(st)
            self._save_cfg()
            if self.sw:
                self.sw.stages = self._stages()
            self._prune_stage_files()
        if act == 'set':
            self.log(f'已给 {sid} 号场地选了战场背景图片，点「一键替换」生效', 'ok')
        elif act == 'remove':
            self.log(f'已取消 {sid} 号场地的战场背景（替换后恢复原样）', 'info')
        return self.state()

    def _extra_wanted(self):
        """不算「替换方案」、但也要写进游戏的设置：记牌器、登录界面。只设了这些时「一键替换」不能当成空方案去还原
        （2026-12-19：以前漏了登录界面，只换登录画面的人点了一直不生效）。"""
        sw = self.sw
        if not sw:
            return False
        return bool(sw.tracker_wanted() or (titlescreen.norm_cfg(self.cfg.get('title_screen'))['mode'] != 'off'
                                            and not self.is_phone() and not sw.is_intl()))

    def _has_cards(self):
        return bool(self.cfg.get('card_art') or self.cfg.get('card_style') or self.cfg.get('card_faces')
                    or self.cfg.get('frame_gold_cards') or self.cfg.get('card_setfx') or self.cfg.get('foil_scenes')
                    or self.cfg.get('names') or self.cfg.get('custom_cards') or self.cfg.get('stage_swaps'))

    # ------------------------------------------------------------ 一代（怀旧服）主战者
    def _classic_paths(self):
        out, seen = [], set()
        for p in [self.cfg.get('classic_pack')] + list(self.cfg.get('classic_patches') or []):
            if not p or not os.path.isfile(p):
                continue
            np = os.path.normcase(os.path.abspath(p))
            if np not in seen:
                seen.add(np)
                out.append(p)
        return out

    def _classic_pack(self):
        paths = self._classic_paths()
        cur = getattr(self, '_cpack', None)
        if not paths:
            return None
        if cur is not None and getattr(cur, 'paths', [cur.path]) == paths:
            return cur
        try:
            self._cpack = classic.Pack(paths)
        except Exception as ex:
            self.log(f'一代主战者数据包读不了：{ex}', 'error')
            self._cpack = None
        return self._cpack

    def _classic_plan(self):
        if not CLASSIC_ENABLED:
            return []                    # 入口隐藏期间：已存的一代主战者方案不生效，下次替换会把它们还原
        pk = self._classic_pack()
        out, seen = [], set()
        for x in self.cfg.get('classic') or []:
            a, c = str(x[0]), str(x[1])
            if a in seen or not pk or c not in pk.leaders or c in classic.EXCLUDED_IDS:
                continue
            seen.add(a)
            out.append([a, c])
        return out

    def _classic_noframe(self):
        """选了「不要边框」的目标皮肤（每一组单独选，2026-12-04）。以前只有全局开关：关过的话，当时方案里的各组都算不要。"""
        if 'classic_noframe' in self.cfg:
            return [str(x) for x in self.cfg.get('classic_noframe') or []]
        if self.cfg.get('classic_frames', True) is False:
            return [a for a, _c in self._classic_plan()]
        return []

    def _classic_adjust(self):
        """一代主战者位置调整 {一代 ID: {'class'/'vs': {'x','y','s'}}}，只含调过的（2026-12-08 用户要「位置调整」分页）。"""
        out = {}
        for cid, one in (self.cfg.get('classic_adjust') or {}).items():
            if not isinstance(one, dict):
                continue
            v = {k: classic.norm_adjust(one.get(k)) for k in ('class', 'vs')}
            v = {k: x for k, x in v.items() if x}
            if v:
                out[str(cid)] = v
        return out

    def set_classic_adjust(self, cid, adj):
        """保存一位一代主战者的位置调整（adj = {'class': {...}, 'vs': {...}}，缺的一项或默认值 = 不调整）。点「替换」生效。"""
        pk = self._classic_pack()
        cid = str(cid or '')
        if not pk or cid not in pk.leaders:
            raise ApiError('没有这位一代主战者')
        if not isinstance(adj, dict):
            raise ApiError('调整值格式不对')
        v = {k: classic.norm_adjust(adj.get(k)) for k in ('class', 'vs')}
        v = {k: x for k, x in v.items() if x}
        with self.lock:
            cur = self._classic_adjust()
            if v:
                cur[cid] = v
            else:
                cur.pop(cid, None)
            if cur:
                self.cfg['classic_adjust'] = cur
            else:
                self.cfg.pop('classic_adjust', None)       # 全部恢复默认就不留这一项（配置方案「当前」比较才对得上旧方案）
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    _PREVIEW_SEM = threading.BoundedSemaphore(2)      # 拖滑块时请求一个接一个，每张要解一张高清立绘：同时最多算两张

    def classic_preview(self, cid, kind, adj):
        """位置调整预览图（JPEG 字节），adj 为 None = 自动摆放。没有立绘返回 None。"""
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L or kind not in ('class', 'vs'):
            return None
        with self._PREVIEW_SEM:
            return classic.preview_image(L, pk, kind, adj)

    def classic_adjust_geom(self, cid):
        """位置调整预览图的几何信息（只读，2026-12-14 拖动/缩放用）：各预览图的像素大小、一个头高多少像素、头部中心位置。
        {'class': {...}, 'vs': {...}, 'vslow': {...}}，格式见 classic.preview_geom；没有全身立绘的项为 None。"""
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L:
            raise ApiError('没有这位一代主战者', 404)
        has_base = 'base' in (L.get('files') or {})
        out = {}
        for kind in ('class', 'vs'):
            try:
                out[kind] = classic.preview_geom(L, pk, kind) if has_base else None
            except Exception:
                out[kind] = None
        try:
            out['vslow'] = classic.vslow_geom(L, pk) if has_base else None
        except Exception:
            out['vslow'] = None
        return out

    def classic_preview_low(self, cid, adj, size=None, fmt='JPEG'):
        """低画质对战开场静态图的预览（只读，和替换时 classic.image_for 生成的同一张）。没有立绘返回 None。"""
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L:
            return None
        with self._PREVIEW_SEM:
            return classic.vslow_preview(L, pk, adj, size, fmt)

    def _swap_evo1(self):
        """二代换皮里打开了「一代进化动画」（进化卡牌放左上角）的目标皮肤，默认关闭（2026-12-05）。"""
        return [str(x) for x in self.cfg.get('swap_evo1') or []]

    def set_swap_evo(self, target, on):
        """二代换皮的某一组要不要用一代进化动画。改完点「一键替换」生效。"""
        a = str(target or '')
        if not a.isdigit():
            raise ApiError('皮肤编号不对')
        with self.lock:
            cur = [x for x in self._swap_evo1() if x != a]
            if on:
                cur.append(a)
            self.cfg['swap_evo1'] = sorted(cur)
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    def _classic_evo1(self):
        """打开了「一代进化动画」（进化卡牌放左上角）的目标皮肤；默认关闭，其余照二代原样（2026-12-05）。"""
        return [str(x) for x in self.cfg.get('classic_evo1') or []]

    def _classic_applied(self):
        if not self.sw or self.demo:
            return []
        return [[str(a), str(c)] for a, c in self.sw.state.get('classic') or []]

    def _sync_classic(self, sw):
        if sw is None:
            return
        sw.classic_pack = self._classic_pack()
        sw.classic = self._classic_plan()
        sw.classic_frames = True                 # 全局开关不用了，改成每一组单独选（classic_noframe）
        sw.classic_noframe = set(self._classic_noframe())
        sw.classic_adjust = self._classic_adjust()
        sw.classic_evo1 = set(self._classic_evo1())
        sw.swap_evo1 = set(self._swap_evo1())
        sw.sleeve1 = self._sleeve1_pack()

    # ------------------------------------------------------------ 一代卡背数据包（卡背选项卡里当来源用）
    def _sleeve1_pack(self):
        p = self.cfg.get('sleeve1_pack')
        cur = getattr(self, '_s1pack', None)
        if not p or not os.path.isfile(p):
            return None
        if cur is not None and cur.path == p:
            return cur
        try:
            self._s1pack = sleeve1.SleevePack(p)
        except Exception as ex:
            self.log(f'一代卡背数据包读不了：{ex}', 'error')
            self._s1pack = None
        return self._s1pack

    def _sleeve1_state(self):
        pk = self._sleeve1_pack()
        return {'count': len(pk.items), 'size': os.path.getsize(pk.path), 'made': pk.meta.get('made', '')} if pk else None

    def _activate_sleeve1(self, dst, cur=''):
        try:
            pk = sleeve1.SleevePack(dst)
            n = len(pk.items)
            pk.close()
        except Exception as ex:
            raise ApiError(f'这不是一代卡背数据包，或文件已损坏：{ex}')
        dst_dir = os.path.join(self.data_dir, 'sleeve1')
        with self.lock:
            self.cfg['sleeve1_pack'] = dst
            self._save_cfg()
            old = getattr(self, '_s1pack', None)
            self._s1pack = None
            self.sleeve_names = None
        if old is not None and old.path != dst:
            old.close()
        self._sync_classic(self.sw)
        if cur and os.path.normcase(cur) != os.path.normcase(dst) and os.path.normcase(os.path.dirname(cur)) == os.path.normcase(dst_dir):
            try:
                os.remove(cur)
            except OSError:
                pass
        msg = f'已导入一代卡背数据包：{n} 个卡背'
        self.log(msg, 'ok')
        return msg, {}

    def import_sleeve1(self, path=None):
        """导入一代卡背数据包（.svsleeve）：复制到工具的数据目录（原文件可以删掉）。"""
        if not path:
            if os.name != 'nt':
                raise ApiError('手机版暂时不能导入一代卡背数据包，请在电脑版里使用')
            result = {}

            def dlg():
                try:
                    from .winpick import pick_file
                    result['path'] = pick_file('选择一代卡背数据包', (('一代卡背数据包', '*.svsleeve'), ('所有文件', '*.*')))
                except Exception as ex:
                    result['error'] = str(ex)
            t = threading.Thread(target=dlg, daemon=True)
            t.start()
            t.join()
            if result.get('error'):
                raise ApiError('无法打开文件选择框：' + result['error'], 500)
            path = result.get('path')
            if not path:
                return self.state()
        path = os.path.normpath(str(path).strip().strip('"'))
        try:
            pk = sleeve1.SleevePack(path)
            pk.close()
        except Exception as ex:
            raise ApiError(f'这不是一代卡背数据包，或文件已损坏：{ex}')
        dst_dir = os.path.join(self.data_dir, 'sleeve1')
        cur = self.cfg.get('sleeve1_pack') or ''

        def fn():
            os.makedirs(dst_dir, exist_ok=True)
            dst = path
            if os.path.normcase(os.path.dirname(os.path.abspath(path))) != os.path.normcase(os.path.abspath(dst_dir)):
                # 每次存成新文件名再切换：旧包这时多半还被打开着（界面在刷新缩略图），Windows 上覆盖会报拒绝访问
                stamp = time.strftime('%Y%m%d-%H%M%S')
                dst = os.path.join(dst_dir, f'sleeve1-{stamp}.svsleeve')
                dst = self._copy_pack(path, dst, '一代卡背数据包')
            return self._activate_sleeve1(dst, cur)
        return self._start_task('import', '导入数据包', fn)

    def _classic_name(self, cid):
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        return classic.leader_name(L) if L else str(cid)

    def _classic_state(self):
        pk = self._classic_pack()
        nf = set(self._classic_noframe())
        nf_done = set(self.sw.applied_noframe()) if self.sw and not self.demo else set()
        e1 = set(self._classic_evo1())
        e1_done = self.sw.applied_evo1() if self.sw and not self.demo else None
        e1_done = {str(x) for x in e1_done} if e1_done is not None else None
        intl = bool(self.sw and not self.demo and self.sw.is_intl())
        has_main = bool(self.cfg.get('classic_pack') and os.path.isfile(self.cfg['classic_pack']))
        patches = []
        if pk:
            patch_set = {os.path.normcase(os.path.abspath(p)) for p in (self.cfg.get('classic_patches') or [])}
            names_map = dict(self.cfg.get('classic_patch_names') or {})
            for lp, _zf, lm, _lk in getattr(pk, '_layers', []):
                if _is_classic_patch(lm, len(lm.get('leaders') or [])) or os.path.normcase(os.path.abspath(lp)) in patch_set:
                    patches.append({'path': lp,
                                    'name': lm.get('name') or names_map.get(lp) or os.path.basename(lp),
                                    'patchId': lm.get('patch_id', ''),
                                    'made': lm.get('made', ''),
                                    'size': os.path.getsize(lp) if os.path.isfile(lp) else 0,
                                    'upscaled': str(lm.get('upscaled') or '')})
        return {'pack': {'count': len(pk.leaders), 'made': pk.meta.get('made', ''),
                         'size': sum(os.path.getsize(p) for p in getattr(pk, 'paths', [pk.path]) if os.path.isfile(p)),
                         'texts': bool(pk.meta.get('texts')), 'upscaled': str(pk.meta.get('upscaled') or ''),
                         'hasMain': has_main, 'patches': patches} if pk else None,
                'plan': [{'target': a, 'source': c, 'frame': a not in nf, 'evo1': a in e1} for a, c in self._classic_plan()],
                'applied': [{'target': a, 'source': c, 'frame': a not in nf_done,
                             'evo1': bool(e1_done is not None and a in e1_done)} for a, c in self._classic_applied()],
                'evoSupported': not intl,
                'adjust': self._classic_adjust(),
                'adjustApplied': self.sw.applied_adjust() if self.sw and not self.demo else {},
                'importing': bool(self.task and self.task.get('kind') == 'import')}

    def classic_payload(self):
        pk = self._classic_pack()
        if not pk:
            return {'leaders': [], 'targets': []}
        leaders = []
        for L in pk.meta.get('leaders', []):
            if str(L['id']) in classic.EXCLUDED_IDS:
                continue
            leaders.append({'id': str(L['id']), 'name': classic.leader_name(L), 'nameJp': (L.get('name') or {}).get('jpn', ''),
                            'cls': L.get('clan', 0), 'clsName': classic.CLASS_ZH.get(L.get('clan', 0), '其他'),
                            'voices': len(L.get('voices') or {}), 'texts': len(L.get('text') or {}),
                            'imgs': sorted(k for k in ('head', 'thumb', 'profile', 'base') if k in L.get('files', {}))})
        # 全部已下载的皮肤都能放；特殊皮肤（豪华进化/专属边框/模型自带进化演出）会借普通皮肤的模型当底子
        targets = [s['id'] for s in self.skins if s.get('downloaded')]
        special = [s['id'] for s in self.skins if s.get('downloaded')
                   and not (s.get('skinType') in (0, 3) and not s.get('hasEvolve'))]
        # 一代边框：有专属边框的一代主战者（其余用一代通用边框），能挂边框的二代皮肤（只有独占专属边框的豪华皮肤）
        try:
            frame_targets = sorted(self.sw.classic_frame_targets()) if self.sw and not self.demo else []
        except Exception:
            frame_targets = []
        for x in leaders:
            fk = classic.frame_key(x['id'])
            x['frame'] = 'own' if fk == x['id'] else ('group' if fk in ('uma', 'sn') else 'default')
        return {'leaders': leaders, 'targets': targets, 'special': special, 'frameTargets': frame_targets,
                'framesOn': self.cfg.get('classic_frames', True) is not False}

    def classic_image(self, cid, key):
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L or key not in ('head', 'thumb', 'profile', 'base', 'win', 'lose', 'log') or key not in L.get('files', {}):
            return None
        return pk.read(L['files'][key])

    def _check_env(self):
        """启动自检：原生组件能不能用、临时目录和数据目录所在的盘还剩多少空间。结果显示在界面顶部。"""
        import tempfile
        try:
            bad = check_components()
        except Exception as ex:
            bad = [repr(ex)]
        tmp = tempfile.gettempdir()
        ft, fd = _free_gb(tmp), _free_gb(self.data_dir)
        low = [(d, f) for d, f in ((tmp, ft), (self.data_dir, fd)) if f is not None and f < LOW_SPACE_GB]
        if bad:
            if ft is not None and ft >= LOW_SPACE_GB * 2:
                why = (f'工具每次启动都要先把组件解压到临时目录（{tmp}），这次没解压完整'
                       f'（{_drive_of(tmp)}现在剩 {ft:.1f} GB，可能是启动时空间不够，或被杀毒软件拦截）。'
                       '请完全关闭工具再重新打开；还不行就把工具加进杀毒软件的信任列表。')
            else:
                free = f'（现在只剩 {ft:.1f} GB）' if ft is not None else ''
                why = (f'多半是{_drive_of(tmp)}空间不足{free}：工具每次启动都要先把组件解压到临时目录（{tmp}），'
                       '空间不够就解压不全。请清理出至少 5 GB 空间，然后完全关闭工具再重新打开（只腾空间不重启没用）。')
            text = f'工具有组件没加载成功（{"；".join(bad)[:240]}）。{why}在这之前替换会大量失败。'
            self.env_problem = {'level': 'danger', 'text': text}
            self.log(text, 'error')
        elif low:
            d, f = min(low, key=lambda x: x[1])
            text = (f'{_drive_of(d)}只剩 {f:.1f} GB 空间。工具的临时文件、替换缓存和导入的数据包都放在这里，空间不够会导致替换失败。'
                    '建议清理出至少 5 GB；导入一代数据包时如果放不下，工具会直接使用原位置的文件，不再复制。')
            if fd is not None and fd < LOW_SPACE_GB and os.path.normcase(self.data_dir) != os.path.normcase(
                    os.path.join(app_dir(), 'data')):
                text += (f'工具的数据目录（{self.data_dir}）也在这个盘：可以先点「全部还原」，再在工具 exe 旁边新建一个叫 '
                         'data 的文件夹，重新打开工具后设置、备份和缓存就都放到 exe 所在的盘了（便携模式）。')
            self.env_problem = {'level': 'warn', 'text': text}
            self.log(text, 'warn')

    def _copy_pack(self, path, dst, label):
        """导入数据包：复制到工具的数据目录，返回最终要用的路径。目标盘空间不够、或复制到一半写满了，
        就不复制，直接用原位置的文件（2026-12-04 用户朋友 C 盘满，2.6 GB 的高清数据包导入失败 4 次）。"""
        import errno
        total = os.path.getsize(path)
        free = _free_gb(os.path.dirname(dst))
        need = total / 2 ** 30 + 0.5

        def in_place(why):
            self.log(f'{label}：{why}，没有复制，直接使用原位置的文件：{path}。'
                     '请不要删除或移动这个文件，否则要重新导入。', 'warn')
            return path
        if free is not None and free < need:
            return in_place(f'{_drive_of(dst)}只剩 {free:.1f} GB，复制需要约 {need:.1f} GB')
        tmp = dst + '.tmp'
        done = 0
        try:
            with open(path, 'rb') as fi, open(tmp, 'wb') as fo:
                while True:
                    b = fi.read(8 << 20)
                    if not b:
                        break
                    fo.write(b)
                    done += len(b)
                    self._progress(done, total, f'正在复制数据包 {done >> 20} / {total >> 20} MB')
            os.replace(tmp, dst)
            return dst
        except OSError as ex:
            try:
                os.remove(tmp)
            except OSError:
                pass
            if ex.errno == errno.ENOSPC:
                return in_place(f'复制到一半{_drive_of(dst)}写满了')
            raise

    def _clean_classic_dir(self, keep):
        """删掉工具目录里不再使用的旧数据包（删不掉的——还被打开着——下次启动时再删）。"""
        d = os.path.join(self.data_dir, 'classic')
        try:
            names = os.listdir(d)
        except OSError:
            return
        keeps = {os.path.normcase(os.path.abspath(k)) for k in ([keep] if isinstance(keep, str) else (keep or [])) if k}
        for n in names:
            p = os.path.join(d, n)
            if os.path.normcase(os.path.abspath(p)) not in keeps and (n.endswith('.svpack') or n.endswith('.svpack.tmp')):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def _activate_classic(self, dst, cur=''):
        items = dst if isinstance(dst, (list, tuple)) else [dst]
        loaded = []
        for it in items:
            dp, disp = (it[0], it[1]) if isinstance(it, (list, tuple)) else (it, os.path.basename(it))
            try:
                pk = classic.Pack(dp)
                info = (dp, disp, dict(pk.meta), len(pk.leaders))
                pk.close()
                loaded.append(info)
            except Exception as ex:
                raise ApiError(f'这不是一代主战者数据包，或文件已损坏：{ex}')
        loaded.sort(key=lambda x: _is_classic_patch(x[2], x[3]))
        with self.lock:
            patches = list(self.cfg.get('classic_patches') or [])
            pnames = dict(self.cfg.get('classic_patch_names') or {})
            patch_msgs = []
            had_main_change = False
            for dp, disp, m, n_ld in loaded:
                if _is_classic_patch(m, n_ld):
                    pid = str(m.get('patch_id') or '')
                    kept_p = []
                    for ep in patches:
                        if not os.path.isfile(ep):
                            continue
                        same = os.path.normcase(os.path.abspath(ep)) == os.path.normcase(os.path.abspath(dp))
                        if not same and pid:
                            try:
                                epk = classic.Pack(ep)
                                same = str(epk.meta.get('patch_id') or '') == pid
                                epk.close()
                            except Exception:
                                pass
                        if not same:
                            kept_p.append(ep)
                    kept_p.append(dp)
                    patches = kept_p
                    pnames[dp] = m.get('name') or disp
                    patch_msgs.append(m.get('name') or disp)
                else:
                    self.cfg['classic_pack'] = dp
                    had_main_change = True
            self.cfg['classic_patches'] = patches
            self.cfg['classic_patch_names'] = {k: v for k, v in pnames.items() if k in patches}
            self._save_cfg()
            old = getattr(self, '_cpack', None)
            self._cpack = None
        if old is not None:
            old.close()
        self._sync_classic(self.sw)
        self._clean_classic_dir(self._classic_paths())
        pk_all = self._classic_pack()
        total_n = len(pk_all.leaders) if pk_all else 0
        if patch_msgs and not had_main_change:
            has_main = bool(self.cfg.get('classic_pack') and os.path.isfile(self.cfg['classic_pack']))
            msg = (f'已追加补充包（{"、".join(patch_msgs)}），共 {total_n} 个主战者'
                   if has_main else f'已导入补充包（{"、".join(patch_msgs)}），请再导入完整版主数据包以解锁全部主战者')
        else:
            msg = f'已导入一代主战者数据包：{total_n} 个主战者' + (f'（含 {len(patches)} 个补充包）' if patches else '')
        self.log(msg, 'ok')
        return msg, {}

    def remove_classic_patch(self, path):
        if not path:
            return self.state()
        target = os.path.normcase(os.path.abspath(str(path)))
        with self.lock:
            patches = [p for p in (self.cfg.get('classic_patches') or [])
                       if os.path.normcase(os.path.abspath(p)) != target and os.path.isfile(p)]
            self.cfg['classic_patches'] = patches
            pnames = dict(self.cfg.get('classic_patch_names') or {})
            self.cfg['classic_patch_names'] = {k: v for k, v in pnames.items() if k in patches}
            self._save_cfg()
            old = getattr(self, '_cpack', None)
            self._cpack = None
        if old is not None:
            old.close()
        self._sync_classic(self.sw)
        self._clean_classic_dir(self._classic_paths())
        self.log('已移除补充包', 'info')
        return self.state()

    def import_classic(self, path=None):
        """导入一代主战者数据包：支持一次多选，或先导主包再追加补充包（自动叠加，不必重下完整大包）。"""
        if not path and os.name != 'nt':
            raise ApiError('手机版暂时不能导入一代主战者数据包，请在电脑版里使用')
        if not path:
            result = {}

            def dlg():
                try:
                    from .winpick import pick_files
                    result['paths'] = pick_files('选择一代主战者数据包或补充包（可按住 Ctrl 多选）',
                                                 (('一代主战者数据包', '*.svpack'), ('所有文件', '*.*')))
                except Exception as ex:
                    result['error'] = str(ex)
            t = threading.Thread(target=dlg, daemon=True)
            t.start()
            t.join()
            if result.get('error'):
                raise ApiError('无法打开文件选择框：' + result['error'], 500)
            paths = result.get('paths') or []
            if not paths:
                return self.state()
        elif isinstance(path, (list, tuple)):
            paths = [os.path.normpath(str(p).strip().strip('"')) for p in path if str(p).strip()]
        else:
            paths = [os.path.normpath(str(path).strip().strip('"'))]
        validated = []
        for p in paths:
            try:
                pk = classic.Pack(p)
                validated.append((p, _is_classic_patch(pk.meta, len(pk.leaders))))
                pk.close()
            except Exception as ex:
                raise ApiError(f'{os.path.basename(p)} 不是有效的一代主战者数据包：{ex}')
        validated.sort(key=lambda x: x[1])
        dst_dir = os.path.join(self.data_dir, 'classic')

        def fn():
            os.makedirs(dst_dir, exist_ok=True)
            imported = []
            for p, _ip in validated:
                if os.path.normcase(os.path.dirname(os.path.abspath(p))) == os.path.normcase(os.path.abspath(dst_dir)):
                    imported.append((p, os.path.basename(p)))
                    continue
                stamp = time.strftime("%Y%m%d-%H%M%S")
                dst = os.path.join(dst_dir, f'classic-{stamp}.svpack')
                k = 1
                while os.path.exists(dst):
                    k += 1
                    dst = os.path.join(dst_dir, f'classic-{stamp}-{k}.svpack')
                dst = self._copy_pack(p, dst, os.path.basename(p))
                imported.append((dst, os.path.basename(p)))
            return self._activate_classic(imported)
        return self._start_task('import', '导入数据包', fn)

    # 2026-12-11 把 .svpack 直接拖进电脑版窗口导入。数据包很大（高清主包约 2.9 GB），浏览器拿不到文件的本地路径，
    # 只能把文件内容传过来：界面用 fetch 把 File 直接当请求体（浏览器边读边发，不进内存），这里每次读 8 MB
    # 写进数据目录的 classic 文件夹（不整个读进内存），写完校验后马上登记（_activate_classic），全程占着任务。
    # 以前是全部传完再另调 /api/classic/import 登记：中途哪个文件出错，前面传好的几 GB 就没人认领地留在数据目录；
    # 两次上传之间任务是空的，这时点「导入数据包…」或「移除补充包」还会把刚传上来、没登记的文件当旧包删掉（复核 2026-12-11）。
    def classic_upload_check(self, name, size):
        """真正上传前先问一下：正忙、或数据目录放不下就直接说，免得传了几十秒才报错。"""
        if exe_replaced():
            raise ApiError(EXE_REPLACED_MSG, 409)
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
        try:
            size = int(size)
        except (TypeError, ValueError):
            raise ApiError('请求格式错误')
        if size <= 0:
            raise ApiError(f'「{name}」是空文件，不是一代主战者数据包')
        dst_dir = os.path.join(self.data_dir, 'classic')
        os.makedirs(dst_dir, exist_ok=True)
        free = _free_gb(dst_dir)
        need = size / 2 ** 30 + 0.5
        if free is not None and free < need:
            # 拖进来的文件只能复制一份；点按钮选文件时空间不够会原地使用（见 _copy_pack），所以引导去点按钮
            raise ApiError(f'{_drive_of(dst_dir)}只剩 {free:.1f} GB，拖进来导入要复制一份（约 {need:.1f} GB）。'
                           '请改用「导入数据包…」按钮选这个文件：空间不够时工具会直接使用原位置的文件，不用复制。')
        return {'ok': True}

    def receive_classic_upload(self, rfile, n, name):
        """边收边写一代数据包，校验后在同一个任务里登记，返回 (路径, 登记结果的一句话)。
        接收和登记期间一直占着任务（界面显示进度条，也挡住同时替换/导入/移除补充包）；
        任何一步失败都删掉这次的文件，不留没人认领的数据包。"""
        self.classic_upload_check(name, n)
        dst_dir = os.path.join(self.data_dir, 'classic')
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dst = os.path.join(dst_dir, f'classic-{stamp}-drop.svpack')
        k = 1
        while os.path.exists(dst) or os.path.exists(dst + '.tmp'):
            k += 1
            dst = os.path.join(dst_dir, f'classic-{stamp}-drop{k}.svpack')
        tmp = dst + '.tmp'                 # 没传完的 .svpack.tmp 下次清理数据包目录时会删掉（_clean_classic_dir）
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
            self.task = {'kind': 'import', 'label': '导入数据包', 'done': 0, 'total': n,
                         'text': f'正在接收 {name}', 'started': time.time()}
        ok = False
        try:
            import errno
            done = 0
            try:
                with open(tmp, 'wb') as fo:
                    while done < n:
                        b = rfile.read(min(8 << 20, n - done))
                        if not b:
                            raise ApiError('文件没有传完整（连接中断），请重新拖入')
                        fo.write(b)
                        done += len(b)
                        self._progress(done, n, f'正在接收数据包 {done >> 20} / {n >> 20} MB')
            except OSError as ex:
                if ex.errno == errno.ENOSPC:
                    raise ApiError(f'{_drive_of(dst_dir)}写满了，数据包没有存完。请清理空间，或改用「导入数据包…」按钮选这个文件'
                                   '（空间不够时工具会直接使用原位置的文件）。')
                raise ApiError(f'保存数据包失败：{ex}')
            self._progress(n, n, '正在检查数据包…')
            try:
                pk = classic.Pack(tmp)
                pk.close()
            except Exception as ex:
                raise ApiError(f'「{name}」不是有效的一代主战者数据包：{ex}')
            os.replace(tmp, dst)
            self.log(f'已接收拖入的数据包：{name}（{n >> 20} MB）', 'info')
            self._progress(n, n, '正在登记数据包…')
            msg, _ = self._activate_classic([(dst, name)])
            ok = True
            return dst, msg
        finally:
            if not ok:
                for p in (tmp, dst):
                    # 已经登记进配置的（登记做到一半才出错）别删，不然配置指着一个不存在的文件
                    if p == dst and any(os.path.normcase(os.path.abspath(x)) == os.path.normcase(os.path.abspath(dst))
                                        for x in self._classic_paths()):
                        continue
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            with self.lock:
                self.task = None

    def set_classic_frames(self, on):
        """一代主战者是否连边框一起换（目标是独占专属边框的豪华皮肤时）。改完点「一键替换」生效。"""
        with self.lock:
            self.cfg['classic_frames'] = bool(on)
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    def set_classic(self, pairs):
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        pk = self._classic_pack()
        if not pk:
            raise ApiError('请先导入一代主战者数据包')
        ok_targets = set(self.classic_payload()['targets'])
        out, seen = [], set()
        for p in pairs:
            a, c = str(p.get('target', '')), str(p.get('source', ''))
            if not a or a in seen or c not in pk.leaders:
                continue
            if ok_targets and a not in ok_targets:
                raise ApiError(f'{self._name(a)} 不能放一代主战者（这个皮肤的模型还没下载）')
            seen.add(a)
            out.append([a, c])
        noframe = sorted({str(p.get('target')) for p in pairs if p.get('frame') is False} & {a for a, _c in out})
        evo1 = sorted({str(p.get('target')) for p in pairs if p.get('evo1') is True} & {a for a, _c in out})
        with self.lock:
            self.cfg['classic'] = out
            self.cfg['classic_noframe'] = noframe
            self.cfg['classic_evo1'] = evo1
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    def _kick_precompute(self, swaps):
        """选好方案就在后台预先算好（结果进缓存），点“一键替换”时只剩写文件。"""
        if self.demo or not self.sw or not swaps:
            return

        def done(sec, sw_list):
            if sec >= 3:
                self.log(f'已在后台预先处理好当前方案（用时 {sec:.0f} 秒），点“一键替换”会很快完成', 'ok')

        try:
            self.sw.precompute([tuple(s) for s in swaps], on_done=done)
        except Exception as ex:
            self.log(f'后台预处理没能启动：{ex}', 'debug')

    def _kick_classic_bg(self, sw):
        """一代主战者要重新生成时（工具更新了生成方式、换了数据包），在后台低优先级提前做好，点「一键替换」就不用等
        （2026-12-18）。打开工具后、游戏退出后各看一次；游戏开着、正在替换、有排队的替换时不做。"""
        if self.demo or not sw or sw is not self.sw or self.is_phone() or self.quit_event.is_set():
            return
        try:
            if self.task or self.pending or self.running or game_running():
                return
            swaps = self._engine_swaps()
            self._sync_classic(sw)
            if sw.classic_bg_wanted():
                sw.precompute([tuple(s) for s in swaps], classic_too=True)
        except Exception as ex:
            self.log(f'后台提前生成一代主战者没能启动：{ex}', 'debug')

    def set_options(self, opts):
        with self.lock:
            if 'autoRescan' in opts:
                self.cfg['auto_rescan'] = bool(opts['autoRescan'])
            if 'diagBattle' in opts:
                self.cfg['diag_battle'] = bool(opts['diagBattle'])
                if self.sw:
                    self.sw.diag_battle = self.cfg['diag_battle']
            ui = opts.get('ui')
            if isinstance(ui, dict):
                cur = dict(self.cfg.get('ui') or {})
                if ui.get('theme') in ('dark', 'light'):
                    cur['theme'] = ui['theme']
                if ui.get('ver') in ('new', 'old'):          # 电脑版界面样式：新版舞台 / 经典
                    cur['ver'] = ui['ver']
                acc = str(ui.get('accent') or '')
                if re.fullmatch(r'#[0-9a-fA-F]{6}', acc):
                    cur['accent'] = acc.lower()
                if 'bgAlpha' in ui:
                    try:
                        cur['bgAlpha'] = max(0, min(95, int(ui['bgAlpha'])))
                    except (TypeError, ValueError):
                        pass
                # 有背景图片时，界面三块各自的透明度（0 = 不透明）：左侧菜单和顶栏 / 选择卡 / 右栏替换方案
                if isinstance(ui.get('glassA'), dict):
                    ga = dict(cur.get('glassA') or {})
                    for k in ('side', 'pick', 'rp'):
                        try:
                            if k in ui['glassA']:
                                ga[k] = max(0, min(90, int(ui['glassA'][k])))
                        except (TypeError, ValueError):
                            pass
                    cur['glassA'] = ga
                self.cfg['ui'] = cur
            self._save_cfg()
        return self.state()

    # ------------------------------------------------------------ tasks
    def _require_game(self):
        if not self.sw:
            raise ApiError('请先选择影之诗的安装目录')

    def _game_files_locked(self):
        """游戏进程如果只是没退干净、文件其实没被占用，就不该拦着不让替换。"""
        per = getattr(self.sw, 'persist', None) if self.sw else None
        if not per:
            return True
        paths = [os.path.join(per, 'meta')]
        try:
            for name in sorted(os.listdir(os.path.join(per, 'dat')))[:3]:
                paths.append(os.path.join(per, 'dat', name))
        except OSError:
            pass
        for q in paths:
            try:
                with open(q, 'r+b'):
                    pass
            except FileNotFoundError:
                continue
            except OSError:
                return True
        return False

    def _game_busy(self):
        """替换前实时复查游戏进程；刚关掉时缓存里可能还留着名字，所以这里要现场再查一次。"""
        if self.demo:
            return None
        try:
            name = game_running()
        except Exception:
            name = None
        with self.lock:
            self.running = name
        return name

    def _require_idle(self):
        if exe_replaced():
            raise ApiError(EXE_REPLACED_MSG, 409)      # 早点拦：后面的步骤可能已经改了设置，才发现任务开始不了
        busy = self._game_busy()
        if busy:
            raise ApiError(f'游戏正在运行（{busy}），请先完全退出游戏再操作', 409,
                           {'code': 'game_running', 'running': busy})
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)

    def _interrupted_view(self):
        """上次替换没有正常完成（中途关掉工具、电脑断电、出错）：状态记录里还留着「未收尾」标记，
        游戏里也确实有替换过的东西（全部还原过就不提示）。界面顶部给「重新替换」「全部还原」（2026-12-21）。"""
        if self.demo or self.sw is None or self.task:
            return None
        st = self.sw.state or {}
        if not st.get('inc_dirty'):
            return None
        if not (st.get('files') or st.get('hotfix') or st.get('applied') or st.get('classic')):
            return None
        return {'since': st.get('inc_started') or st.get('time') or 0}

    def _task_view(self):
        """给界面的任务状态：替换还没开始写游戏文件时带 cancellable（界面显示「取消替换」，2026-12-21）。"""
        if not self.task:
            return None
        t = dict(self.task)
        if t.get('kind') == 'apply' and self.sw is not None and not self.demo and not t.get('cancelling'):
            try:
                t['cancellable'] = bool(self.sw.cancellable())
            except Exception:
                t['cancellable'] = False
        return t

    def cancel_apply(self):
        """界面点了「取消替换」：还没开始写游戏文件才能取消，生成会在几秒内停下，游戏里什么都不改。"""
        with self.lock:
            t = self.task
            if not t or t.get('kind') != 'apply':
                raise ApiError('现在没有在替换', 409)
            if t.get('cancelling'):
                return self.state()
            if self.sw is None or self.demo or not self.sw.request_cancel():
                raise ApiError('已经开始写游戏文件，不能取消了；等它做完后可以点「全部还原」', 409)
            t.update(cancelling=True, text='正在取消…')
        self.log('收到取消替换：生成会尽快停下，游戏文件不会被改动', 'info')
        return self.state()

    def _start_task(self, kind, label, fn, user=False):
        if exe_replaced():
            raise ApiError(EXE_REPLACED_MSG, 409)
        dropped = None
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
            self.task = {'kind': kind, 'label': label, 'done': 0, 'total': 0, 'text': '准备中…',
                         'started': time.time()}
            if user and kind in ('apply', 'revert'):
                # 2026-12-11 复核：用户自己点了一键替换/全部还原/只替换选中的，之前记下的「游戏关闭后自动…」就作废，
                # 不然手动替换完，待办里的还原照样跑，刚换上的又被撤掉（反过来也一样）
                self.user_task_seq += 1
                dropped, self.pending = self.pending, None
        if dropped:
            self.log(f'已经手动开始{label}，之前记下的「游戏关闭后自动{dropped["label"]}」取消了', 'info')

        def run():
            ok, summary, extra = True, '', {}
            try:
                summary, extra = fn()
                if kind in ('apply', 'revert'):
                    self._set_health(False, '替换已是最新' if kind == 'apply' else '已还原')
            except ApplyCancelled as ex:
                # 用户取消（2026-12-21）：游戏文件和状态都和开始前一样，不算失败
                ok, summary, extra = True, str(ex), {'cancelled': True}
                self.log(summary, 'info')
            except BaseException as ex:
                ok, summary = False, memuse.TOO_MUCH if isinstance(ex, MemoryError) else str(ex)
                if exe_replaced():
                    summary = EXE_REPLACED_MSG
                # 报错处理本身也不能崩：不然任务一直不结束，界面永远卡在「正在执行」
                try:
                    self.log(f'{label}失败：{summary}', 'error')
                    self.log(traceback.format_exc(), 'debug')
                except BaseException:
                    pass
            try:
                if kind in ('apply', 'revert') and self.sw and not self.demo:
                    # 替换期间界面可能改了设置（比如风格语音这类布尔值，core 结束时按 is 判断恢复会误判）：
                    # 结束后以配置为准再同步一次，界面状态和「这次要改几项」才准（复核修正）
                    with self.lock:
                        self._sync_sw(self.sw)
                    if kind == 'revert' and ok:
                        with self.lock:
                            self.upgrade_notice = None       # 全部还原后旧的「工具升级后要重做」已经不成立
            except BaseException as ex:
                try:
                    self.log(f'替换结束后同步设置失败：{ex!r}', 'debug')
                except BaseException:
                    pass
            try:
                if kind in ('apply', 'revert'):
                    self.refresh_meta()
            except BaseException as ex:
                try:
                    self.log(f'刷新状态失败：{ex!r}', 'debug')
                except BaseException:
                    pass
            with self.lock:
                self.task = None
                self.result_seq += 1
                self.result = {'seq': self.result_seq, 'kind': kind, 'ok': ok, 'summary': summary,
                               'time': time.time(), **(extra or {})}
            if getattr(self, '_fps_after_task', False):
                self._fps_after_task = False
                try:
                    self.keep_fps()
                except BaseException as ex:
                    try:
                        self.log(f'换代码后重新开启 120 帧失败：{ex!r}', 'debug')
                    except BaseException:
                        pass

        threading.Thread(target=run, daemon=True).start()
        return self.state()

    def _progress(self, k, n, text):
        with self.lock:
            if self.task:
                self.task.update(done=k, total=n, text=text)
                est = self.task.get('est')
                if est:
                    # 预计剩余：按以前同类替换的耗时估（state.timing），不按进度条外推（生成大文件时进度会停很久）
                    t0 = self.task.get('est_at') or self.task.get('started', time.time())
                    self.task['eta'] = max(0, round(est - (time.time() - t0)))

    # ------------------------------------------------------------ 增量替换（2026-12-14）
    GROUP_NAMES = {'cards': '卡面类设置（异画、风格、互换、普卡闪卡、联动风格）', 'avatar': '乐园小人'}

    def _inc_labels(self, groups):
        """组键 → 给人看的名字（和「只替换选中的」列表里一样）。"""
        groups = sorted(groups or [])
        if not groups:
            return []
        try:
            lab = {g['key']: ('取消 ' if g['status'] == 'remove' else '') + g['label']
                   for g in self.apply_groups()['groups']}
        except Exception:
            lab = {}
        out = []
        for g in groups:
            if g in lab:
                out.append(lab[g])
                continue
            kind, _, k = g.partition(':')
            out.append(self.GROUP_NAMES.get(g) or {
                'skin': f'主战者 {self._name(k)}', 'home': f'主页插画 {k}', 'sleeve': f'卡背 {k}',
                'customcard': f'自定义卡面 {k}', 'stage': f'战场背景 {k} 号场地',
                'stageswap': f'场景互换 {k} 号场地'}.get(kind, g))
        return out

    def _on_inc_plan(self, only, why):
        """替换算出这次要改哪几项后（apply_auto 回调）：进度里显示这几项和预计用时。"""
        try:
            est = self.sw.estimate_seconds(set(only) if only is not None else None)
            items = self._inc_labels(only) if only else []
        except Exception:
            est, items = None, []
        with self.lock:
            if self.task:
                self.task.update(mode='inc' if only is not None else 'full', items=items, est=est, why=why or '',
                                 n=len(only) if only is not None else None, est_at=time.time())

    def _inc_plan_key(self):
        sw = self.sw
        if not sw or self.demo:
            return None
        try:
            st = sw.state or {}
            # 界面偏好（ui）、缩略图标记这些和替换无关、又改得勤的不算进去，免得拖个窗口就在后台重算一遍
            cfg = {k: v for k, v in self.cfg.items() if k not in ('ui', 'thumb_flags', 'pending_mark')}
            # 2026-12-14 复核：Mod 目录、各数据包、资源索引、工具代码（_apply_fp 里都有）变了，「这次要改几项」也要重算
            return (id(sw), self._apply_fp(self._engine_swaps(), cfg), st.get('time'), bool(st.get('inc_dirty')),
                    self.skins_ver, bool(getattr(sw, 'hold_meta', False)))
        except Exception:
            return None

    def _inc_plan_info(self):
        """state() 用：「一键替换」这次要改几项。state() 调用很频繁，不在这里算：设置或游戏状态变了就在后台重算，
        算好之前返回 None（按钮上不显示项数）。"""
        key = self._inc_plan_key()
        if key is None:
            return None
        if getattr(self.sw, 'hold_meta', False):
            return None             # 游戏开着：不碰资源索引（见 core._rows），不算
        cur = self._inc_plan
        if cur and cur[0] == key:
            return cur[1]
        if not self._inc_plan_busy and not self.task:
            self._inc_plan_busy = True
            threading.Thread(target=self._calc_inc_plan, args=(key,), daemon=True).start()
        return None

    def _calc_inc_plan(self, key):
        info = None
        sw = self.sw
        try:
            if not sw or getattr(sw, 'hold_meta', False) or not sw._io_lock.acquire(blocking=False):
                return                              # 正在替换/预计算、游戏开着：等之后下一次 state() 再算
            try:
                swaps = self._engine_swaps()
                self._sync_classic(sw)
                only, why = sw.plan_incremental(swaps, check_files=False)
                info = {'mode': 'inc' if only is not None else 'full', 'n': len(only) if only is not None else None,
                        'items': self._inc_labels(only) if only else [], 'why': why,
                        'est': sw.estimate_seconds(only), 'estFull': sw.estimate_seconds(None)}
            finally:
                sw._io_lock.release()
        except Exception as ex:
            info = {'mode': 'full', 'n': None, 'items': [], 'why': f'算不出哪些项有变化（{ex}）', 'est': None,
                    'estFull': None}
        finally:
            with self.lock:
                self._inc_plan_busy = False
                if info is not None and sw is self.sw:
                    self._inc_plan = (key, info)

    @staticmethod
    def _upgrade_text(items, est):
        fix = '；'.join(x['fix'] or x['text'] for x in items)
        aff = '、'.join(dict.fromkeys(x['affects'] for x in items if x['affects']))
        risk = '；'.join(x['risk'] for x in items if x['risk'])
        out = f'这次更新修了：{fix}'
        if aff:
            out += f'。影响你的设置：{aff}'
        if risk:
            out += f'。不重做的话：{risk}'
        out += f'。大约要 {max(1, round(est / 60))} 分钟' if est and est >= 90 else (f'。大约要 {round(est)} 秒' if est else '')
        return out

    def ack_upgrade_notice(self):
        with self.lock:
            self.upgrade_notice = None
        return self.state()

    def _quick_skip_ok(self, fp):
        """一键替换能不能直接说「没有需要改的」：输入指纹和上次一样、上次写的文件和游戏代码都原样在，
        而且上次替换正常收尾了、没有每次都要重做的组（没下载/失败跳过的）。2026-12-14 复核：原来不看收尾标记，
        增量替换写到一半出错（已经还原了一部分）后，下次可能直接说没有要改的。"""
        st = self.sw.state or {}
        if st.get('inc_dirty') or (st.get('inc') or {}).get('skip'):
            return False
        return bool(fp) and fp == st.get('fp') and self.sw.quick_intact()

    def _apply_fp(self, swaps, cfg=None):
        """整体替换的「输入指纹」：配置、方案、游戏资源索引、各数据包、工具代码版本。都一样，替换结果就一样。"""
        import hashlib
        h = hashlib.sha1()

        def add(x):
            h.update(json.dumps(x, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8'))
            h.update(b'\0')

        def stat(p):
            try:
                st = os.stat(p)
                return [p, st.st_size, st.st_mtime_ns]
            except OSError:
                return [p, None]
        add(self.cfg if cfg is None else cfg)
        add([list(x) if isinstance(x, (list, tuple)) else x for x in swaps])
        add([VERSION, list(hotpatch.running_key()) if hasattr(hotpatch, 'running_key') else None])
        # 工具代码的内容指纹（打包版带 SRC_HASH、更新包按内容算）：和增量替换的环境指纹用同一个，
        # 不然同版本号、同构建号但代码不同的 exe/更新包，一键替换会走快速跳过说「没有需要改的」（复核修正）
        try:
            from .core import _code_fp
            add(_code_fp())
        except Exception:
            add('code?')
        add(gamefs.FS.stat_key(self.sw.meta))
        add([stat(p) for p in self._classic_paths()])
        add(stat(os.path.join(self.data_dir, 'xstyles.zip')))
        try:
            z = classic._classic_idle_zip()
            add(stat(getattr(z, 'filename', None) or '') if z else None)
        except Exception:
            add('idle?')
        for d in ('classic', 'sleeve1', 'mods', 'stages', 'custom_cards'):
            root = os.path.join(self.data_dir, d)
            for dp, _dn, fns in sorted(os.walk(root)):
                for fn in sorted(fns):
                    add(stat(os.path.join(dp, fn)))
        if getattr(sys, 'frozen', False) is False:
            # 直接跑源码时（开发）：代码改了版本号不变，按源码内容算
            here = os.path.dirname(os.path.abspath(__file__))
            for fn in sorted(os.listdir(here)):
                if fn.endswith('.py'):
                    add(stat(os.path.join(here, fn)))
        return h.hexdigest()

    def _do_apply(self, swaps, only=None, full=False):
        if self.demo:
            return self._demo_apply(swaps)
        if self._fix_phone_stale_code(self.sw, force=True) and only is not None:
            # 先于「没变就跳过」：旧代码换掉后游戏代码变了，快速检查自然不通过。
            # 只替换选中的几项时，别的项打在旧代码上的补丁也没了：改走一键替换，整套代码补丁一起重打
            self.log('游戏代码换成了新安装包自带的，这次按「一键替换」把所有代码补丁一起重打', 'info')
            only = None
        fp = None
        if only is None:
            # 2026-12-11 提速：方案、配置、游戏资源、工具版本都没变，上次写的文件和游戏代码也都原样在 → 不用重做
            # （「全部重新替换」不走这条：用户就是要整套重做）
            try:
                fp = self._apply_fp(swaps)
                if not full and self._quick_skip_ok(fp):
                    self._progress(1, 1, '完成')
                    summary = '游戏里已经是这个替换方案（设置、游戏资源、工具版本都没变），这次没有需要改的'
                    xm = self._xstyle_missing_extra(summary)
                    summary += self._xstyle_missing_note()
                    self.log(summary, 'ok')
                    return summary, {**{k: 0 for k in ('changed', 'labels', 'skipped', 'failed', 'too_big', 'no_target')}, **xm}
            except Exception as ex:
                self.log(f'快速检查失败，照常替换：{ex}', 'debug')
                fp = None
        t0 = time.time()
        info = {'mode': 'pick', 'groups': list(only or []), 'why': ''}
        if only is None:
            changed, report, info = self.sw.apply_auto(swaps, progress=self._progress, full=full,
                                                       on_plan=self._on_inc_plan)
        else:
            try:
                changed, report = self.sw.apply(swaps, progress=self._progress, only=only)
            except NeedFull as ex:
                raise RuntimeError(f'{ex}。请把相关的项一起勾上，或者直接点「一键替换」')
        secs = time.time() - t0
        if info['mode'] == 'inc':
            labs = self._inc_labels(info['groups'])
            self.log(f'一键替换：只重做了有变化的 {len(labs)} 项（用时 {secs:.0f} 秒）'
                     + ('：' + '；'.join(labs[:12]) + ('…' if len(labs) > 12 else '') if labs
                        else '，其它设置没变，只重新核对了主数据和游戏代码'), 'info')
        elif info['mode'] == 'full':
            self.log(f'整套重新替换（用时 {secs:.0f} 秒）：{info.get("why") or "全部重做"}', 'info')
        with self.lock:
            self._inc_plan = None                        # 替换完了，「这次要改几项」重新算
        if self.upgrade_notice:
            try:
                if not [r for r in self.sw.update_reasons(swaps) if reason_kind(r) == 'upgrade']:
                    with self.lock:
                        self.upgrade_notice = None
            except Exception:
                pass
        if fp:
            try:
                if self._apply_fp(swaps) == fp:          # 替换期间设置没被改过才记
                    self.sw.state['fp'] = fp
                    self.sw.state['code_stat'] = {p: list(gamefs.FS.stat_key(p) or []) for p in self.sw.code_files()}
                    self.sw._save_state()
            except Exception as ex:
                self.log(f'记录替换指纹失败：{ex}', 'debug')
        for line in report:
            self.log(line.strip(), 'info')
        self._note_dir()
        st = getattr(self.sw, 'last_stats', {}) or {}
        summary = f'替换完成：{changed} 个资源 · {st.get("labels", 0)} 条字幕'
        if info['mode'] == 'inc':
            summary += f' · 只重做了有变化的 {len(info["groups"])} 项'
        if st.get('evolve') or st.get('native'):
            summary += ' · 豪华进化演出已启用'
        if st.get('too_big'):
            summary += f' · {st["too_big"]} 个因体积放不下跳过'
        if st.get('no_target'):
            summary += f' · {st["no_target"]} 个原皮肤没有对应资源'
        if st.get('skipped'):
            summary += f' · {st["skipped"]} 个未下载已跳过'
        if st.get('failed'):
            summary += f' · {st["failed"]} 个失败'
        xm = self._xstyle_missing_extra(summary)
        summary += self._xstyle_missing_note()
        self.log(summary + ('。启动游戏即可看到效果' if not xm else ''), 'ok')
        return summary, {**{k: st.get(k, 0) for k in ('changed', 'labels', 'skipped', 'failed', 'too_big', 'no_target')}, **xm}

    def _xstyle_missing_note(self):
        """替换结果的一句话总结里带上缺数据包的联动风格（2026-12-11）：以前这些卡悄悄保持原版，总结照样报「替换完成」。
        详细的卡名和做法在替换报告（core 里写的那行）里。
        复核 2026-12-11：下载过但数据包旧、里面没有这些风格的，不能说成「缺数据包」，和界面、替换报告的两种说法对齐。"""
        n = len(self._xstyle_missing())
        if not n:
            return ''
        if xstyle.available():
            return f' · {n} 张联动风格卡在现有数据包里没有、保持原版（到「卡牌风格」页重新下载）'
        return f' · {n} 张联动风格卡缺数据包、保持原版（到「卡牌风格」页下载）'

    def _xstyle_missing_extra(self, base):
        """替换结果里给界面的标记（复核 2026-12-11）：有联动风格卡没换上时，界面不再弹绿色的「替换完成」一闪而过，
        改成警告提示、先说没换上的卡。xstyleMissing 张数，xstyleHave 有没有数据包（决定说「重新下载」还是「下载」），
        baseSummary 不带缺包那句的总结（界面把它放在后面）。没有缺的给空字典，结果和以前一样。"""
        n = len(self._xstyle_missing())
        return {'xstyleMissing': n, 'xstyleHave': xstyle.available(), 'baseSummary': base} if n else {}

    def _do_revert(self, clear_plan=False):
        if self.demo:
            n = len(self.demo_applied)
            for k in range(20):
                self._progress(k, 20, '还原中…')
                time.sleep(0.03)
            self.demo_applied = []
            summary = f'已全部还原（演示模式，{n} 组方案）'
        else:
            reverted, skipped = self.sw.revert_all()
            # 全部还原后游戏照样加载 files/Hotfix 里的代码：是更新安装包前留下、被旧版工具抬过版本号的旧代码的话仍会闪退，一起换掉
            self._fix_phone_stale_code(self.sw, force=True)
            self._note_dir()
            left = getattr(self.sw, 'last_unreverted', 0)
            summary = (f'还原了 {reverted} 个条目，还有 {left} 个没能还原' if left else f'已全部还原：{reverted} 个条目') \
                + (f'（{skipped} 个已被游戏更新，无需还原）' if skipped else '')
            if left:
                summary += ('：它们的原版备份丢了或不完整，' + ('国际服取不回原版，要让游戏重新下载资源才能恢复' if self.sw.is_intl()
                                                        else '也没能从官方取回。请连上网络后再点一次「全部还原」'))
        if clear_plan:
            self._clear_plan()
        unreverted = 0 if self.demo else getattr(self.sw, 'last_unreverted', 0)
        self.log(summary, 'warn' if unreverted else 'ok')
        return summary, ({'unreverted': unreverted} if unreverted else {})

    # ------------------------------------------------------------ 按组替换
    def _group_label(self, kind, a, b, parts=None):
        if kind == 'home':
            return f'主页插画 {self._home_name(a)} ← {self._home_name(b)}'
        if kind == 'sleeve':
            return f'卡背 {self._sleeve_name(a)} ← {self._sleeve_name(b)}'
        if kind == 'classic':
            return f'{self._name(a)} ← 一代 {self._classic_name(b)}'
        if kind == 'mod' or str(b).startswith(thirdmod.MOD_PREFIX):
            note = '' if parts is None else f'（只换 {len(parts)} 部分）'
            return f'{self._name(a)} ← 第三方 Mod：{self._mod_name(b)}{note}'
        note = '' if parts is None else f'（只换 {len(parts)} 部分）'
        return f'{self._name(a)} ← {self._name(b)}{note}'

    def apply_groups(self):
        """替换方案按组列出（一组 = 一个目标皮肤 / 一张主页插画 / 卡面类设置），带状态：
        done 已生效、new 待应用、changed 有改动、remove 待取消（方案里删了、游戏里还是替换后的）。"""
        if not self.sw or self.demo:
            return {'groups': []}
        from .core import SkinSwapper as _S
        want, have = {}, {}
        kind_of = lambda b, parts: (
            'home' if parts == ('home',) else
            'sleeve' if parts == SLEEVE_PARTS else
            'mod' if str(b).startswith(thirdmod.MOD_PREFIX) else 'skin'
        )  # noqa: E731
        for a, b, parts in self._engine_swaps():
            want[_S.group_of(a, parts)] = (kind_of(b, parts), a, b, parts)
        for a, b, parts in swap_list(self._applied_all()):
            have[_S.group_of(a, parts)] = (kind_of(b, parts), a, b, parts)
        for a, c in self._classic_plan():
            want.setdefault(f'skin:{a}', ('classic', a, c, None))
        for a, c in self._classic_applied():
            have.setdefault(f'skin:{a}', ('classic', a, c, None))
        out = []
        for key in list(want) + [k for k in have if k not in want]:
            w, h = want.get(key), have.get(key)
            st = 'done' if w and h == w else 'new' if w and not h else 'changed' if w else 'remove'
            kind, a, b, parts = w or h
            out.append({'key': key, 'kind': kind, 'status': st, 'label': self._group_label(kind, a, b, parts),
                        'was': self._group_label(h[0], h[1], h[2], h[3]) if h and st == 'changed' else ''})
        # 卡面类设置（异画、风格、互换、普卡变闪卡）算一组
        keep_now = self.sw.keepvoice_effective() if self.sw else []
        keep_done = sorted(map(int, self.sw.state.get('card_style_keepvoice') or [])) if self.sw else []
        cw = (sorted(self._card_art()), self._card_style(), sorted(self._card_quiet()), self._card_faces(),
              keep_now, self._foil_scenes(), self._card_setfx_eff())
        ch = (sorted(self._card_art_applied()), self._card_style_applied(), sorted(self._card_quiet_applied()),
              self._card_faces_applied(), keep_done, self._foil_scenes_applied(), self._card_setfx_applied())
        n_w = len(cw[0]) + len(cw[1]) + len(cw[3]) + len(cw[5]) + len(cw[6])
        n_h = len(ch[0]) + len(ch[1]) + len(ch[3]) + len(ch[5]) + len(ch[6])
        if n_w or n_h:
            def desc(x):
                parts = [f'异画 {len(x[0])} 张'] if x[0] else []
                parts += [f'风格 {len(x[1])} 张'] if x[1] else []
                parts += [f'卡面互换 {len(x[3])} 张'] if x[3] else []
                if x[5]:
                    parts.append('普卡闪卡（' + '/'.join(FOIL_SCENE_LABELS.get(s, s) for s in x[5]) + '）')
                parts += [f'兑换券入场特效 {len(x[6])} 张'] if x[6] else []
                return '卡面：' + ('、'.join(parts) or '全部取消')
            st = 'done' if cw == ch else 'new' if not n_h else 'changed' if n_w else 'remove'
            out.append({'key': 'cards', 'kind': 'cards', 'status': st, 'label': desc(cw),
                        'was': desc(ch) if st == 'changed' else ''})
        cc_w = self._custom_cards()
        cc_h = self._custom_cards_applied()
        for cid_s in sorted(set(cc_w) | set(cc_h), key=lambda x: int(x) if x.isdigit() else 0):
            w_item, h_item = cc_w.get(cid_s), cc_h.get(cid_s)
            w_sig = custom_cards_sig({cid_s: w_item}) if w_item else []
            h_sig = custom_cards_sig({cid_s: h_item}) if h_item else []
            st = 'done' if w_item and w_sig == h_sig else 'new' if w_item and not h_item else 'changed' if w_item else 'remove'
            out.append({
                'key': f'customcard:{cid_s}',
                'kind': 'customcard',
                'status': st,
                'label': f'自定义卡面：{self._card_name(cid_s)}',
                'was': '',
            })
        st_w, st_h = self._stages(), self._stages_applied()
        for k in sorted(set(st_w) | set(st_h), key=lambda x: int(x) if x.isdigit() else 0):
            wi, hi = st_w.get(k), st_h.get(k)
            ws = stagemod.stages_sig({k: wi}) if wi else []
            hs = stagemod.stages_sig({k: hi}) if hi else []
            st = 'done' if wi and ws == hs else 'new' if wi and not hi else 'changed' if wi else 'remove'
            out.append({'key': f'stage:{k}', 'kind': 'stage', 'status': st,
                        'label': f'战场背景：{k} 号场地' + ('' if wi else '（恢复原样）'), 'was': ''})
        ss_w, ss_h = self._stage_swaps_want(), self._stage_swaps_applied()
        for k in sorted(set(ss_w) | set(ss_h), key=int):
            wi, hi = ss_w.get(k), ss_h.get(k)
            st = 'done' if wi and wi == hi else 'new' if wi and not hi else 'changed' if wi else 'remove'
            out.append({'key': f'stageswap:{k}', 'kind': 'stageswap', 'status': st,
                        'label': f'场景互换：{k} 号场地' + (f' → {self._scene_label(wi["scene"])}' if wi else '（恢复原样）'),
                        'was': f'{self._scene_label(hi["scene"])}' if st == 'changed' else ''})
        # 乐园小人（套装互换、无变身套装替换、专属动作）算一组
        av_w, av_h = self._avatar(), self._avatar_applied()
        if av_w or av_h:
            def av_desc(lst):
                n = {}
                for x in lst:
                    n[x[0]] = n.get(x[0], 0) + 1
                parts = [f'{lab} {n[k]} 个' for k, lab in (('costume', '套装'), ('costcolor', '指定配色'),
                                                          ('morph', '无变身套装替换'), ('emote', '专属动作')) if n.get(k)]
                other = sum(v for k, v in n.items() if k not in ('costume', 'costcolor', 'morph', 'emote'))
                parts += [f'外观 {other} 个'] if other else []
                return '乐园小人：' + ('、'.join(parts) or '全部取消')
            st = 'done' if av_w == av_h else 'new' if not av_h else 'changed' if av_w else 'remove'
            out.append({'key': 'avatar', 'kind': 'avatar', 'status': st, 'label': av_desc(av_w or av_h),
                        'was': av_desc(av_h) if st == 'changed' else ''})
        stale = bool(self.sw.logic_stale()) if self.sw else False
        return {'groups': out, 'stale': stale}

    def apply(self, groups=None, from_pending=False, full=False):
        """from_pending：是 _run_pending（游戏关闭后自动开始）调用的，不是用户点的。
        full：「全部重新替换」（整套重做，出问题时用）；默认「一键替换」只重做有变化的项（见 SkinSwapper.apply_auto）。"""
        if groups is not None:
            return self.apply_only(groups, from_pending)
        self._require_game()
        self._require_idle()
        swaps = self._engine_swaps()
        # 2026-12-14 复核：以配置为准把全部设置同步给替换引擎（上次替换期间界面改的自定义卡面、战场背景等都带上）
        self._sync_sw(self.sw)
        if (not swaps and not self._has_cards() and not self._classic_plan() and not self._avatar()
                and not self._stages() and not self._extra_wanted()):
            return self._start_task('revert', '还原', self._do_revert, user=not from_pending)
        art = self._card_art()
        sty = self._card_style()
        self.log('开始替换：' + '，'.join([(f'主页插画 {self._home_name(a)} → {self._home_name(b)}' if parts == ('home',) else
                                           f'卡背 {self._sleeve_name(a)} → {self._sleeve_name(b)}' if parts == SLEEVE_PARTS else
                                           f'{self._name(a)} ← 第三方 Mod：{self._mod_name(b)}' if str(b).startswith(thirdmod.MOD_PREFIX) else
                                           f'{self._name(a)} → {self._name(b)}' + ('' if parts is None else f'（只替换 {len(parts)} 部分）'))
                                          for a, b, parts in swap_list(swaps)] + ([f'卡面异画 {len(art)} 张'] if art else [])
                                         + ([f'卡牌风格 {len(sty)} 张'] if sty else [])
                                         + ([f'暗金卡框 {len(self._frame_gold())} 张'] if self._frame_gold() else [])
                                         + ([f'兑换券入场特效 {len(self._card_setfx())} 张'] if self._card_setfx() else [])
                                         + ([f'普卡闪卡（{"/".join(FOIL_SCENE_LABELS.get(s, s) for s in self._foil_scenes())}）']
                                            if self._foil_scenes() else [])
                                         + ([f'卡牌改名 {len(self._names())} 张'] if self._names() else [])
                                         + ([f'卡面互换 {len(self._card_faces())} 张'] if self._card_faces() else [])
                                         + ([f'自定义卡面 {len(self._custom_cards())} 张'] if self._custom_cards() else [])
                                         + ([f'战场背景 {len(self._stages())} 个场地'] if self._stages() else [])
                                         + ([f'场景互换 {len(self._stage_swaps())} 个场地'] if self._stage_swaps() else [])
                                         + [f'一代主战者 {self._classic_name(c)} → {self._name(a)}' for a, c in self._classic_plan()]), 'info')
        return self._start_task('apply', '全部重新替换' if full else '替换', lambda: self._do_apply(swaps, full=full),
                                user=not from_pending)

    def apply_only(self, groups, from_pending=False):
        """只替换选中的组，其它组在游戏里的文件原样不动。"""
        self._require_game()
        self._require_idle()
        if not isinstance(groups, list) or not groups:
            raise ApiError('先勾选要替换的项')
        valid = {g['key']: g for g in self.apply_groups()['groups']}
        only = [str(k) for k in groups if str(k) in valid]
        if not only:
            raise ApiError('选中的项已经不在方案里了，请刷新后重试')
        # 防漏改：和选中项共用游戏文件的项要一起重做（同一个包被几项一起改过）
        more = sorted(self.sw.expand_shared(only) - set(only)) if self.sw and not self.demo else []
        if more:
            self.log('和选中的项共用游戏文件，一起替换：' + '、'.join(self._inc_labels(more)), 'info')
            only = only + more
        swaps = self._engine_swaps()
        self._sync_sw(self.sw)
        self.log('只替换选中的：' + '，'.join(('取消 ' if valid[k]['status'] == 'remove' else '') + valid[k]['label']
                                             for k in only), 'info')
        return self._start_task('apply', '替换', lambda: self._do_apply(swaps, only), user=not from_pending)

    def revert(self, clear_plan=True, from_pending=False):
        self._require_game()
        self._require_idle()
        return self._start_task('revert', '还原', lambda: self._do_revert(clear_plan), user=not from_pending)

    def _clear_plan(self):
        """「全部还原」成功以后清空方案。2026-12-19 审查复现：以前先清方案、删图片，再去开始还原，
        还原没能开始（exe 刚换成新版）时游戏没还原，方案和自己的图片却没了。"""
        with self.lock:
            self.cfg['swaps'] = []
            self.cfg['home_swaps'] = []
            self.cfg['sleeves'] = []
            self.cfg['card_art'] = []
            self.cfg['card_style'] = {}
            self.cfg['card_quiet'] = []
            self.cfg['card_style_keepvoice'] = []
            self.cfg['card_faces'] = []
            self.cfg['frame_gold_cards'] = []
            self.cfg['card_setfx'] = []
            self.cfg['card_tracker'] = False
            self.cfg['foil_scenes'] = []
            self.cfg['names'] = {}
            self.cfg['custom_cards'] = {}
            self.cfg['stages'] = {}
            self.cfg['stage_swaps'] = {}
            self.cfg['mods'] = []
            if self.sw:
                self.sw.card_art = []
                self.sw.frame_gold_cards = []
                self.sw.card_setfx = []
                self.sw.card_tracker = False
                self.sw.foil_scenes = []
                self.sw.names = {}
                self.sw.card_style = {}
                self.sw.card_quiet = []
                self.sw.card_style_keepvoice = []
                self.sw.card_faces = []
                self.sw.custom_cards = {}
                self.sw.stages = {}
                self.sw.stage_swaps = {}
            self._prune_custom_card_files()
            self._prune_stage_files()
            self._save_cfg()

    # ------------------------------------------------------------ 游戏开着时：等关闭后自动替换/还原（2026-12-11）
    @property
    def pending(self):
        return self._pending

    @pending.setter
    def pending(self, v):
        self._pending = v
        self._sync_pending_mark(v)

    def _sync_pending_mark(self, p):
        """2026-12-11 复核：手机上工具退到后台、前台开着游戏时，系统常会把工具进程杀掉，内存里的待办就没了；
        用户回到工具看到的是重新启动的工具，没有任何提示，以为已经换好。待办本身仍然不落盘（免得下次打开突然自己替换），
        只在配置里记一个标记，下次启动时看到标记就提示一次「上次的自动替换没执行，请再点一次」。电脑版不用。"""
        if self.demo or not self.is_phone():
            return
        mark = {'kind': p['kind'], 'label': p['label'], 'since': p['since']} if p else None
        if self.cfg.get('pending_mark') == mark:
            return
        if mark:
            self.cfg['pending_mark'] = mark
        else:
            self.cfg.pop('pending_mark', None)
        try:
            self._save_cfg()
        except Exception as ex:
            self.log(f'记录待办标记失败：{ex}', 'debug')

    def _lost_pending_notice(self):
        """启动时取出上次留下的待办标记（工具在等游戏关闭时被关掉了）。先不提示：
        2026-12-11 复核：同一次启动里，载入游戏目录后的启动检查（auto_check）可能已经按方案自动重新替换了，
        这时再弹「没有执行，请再点一次」就和正在走的进度条相反；上次等的是「全部还原」时，自动替换还会把要撤掉的方案写回去。
        所以记在 _lost_pend 里，auto_check 据此决定（还原待办时这次不自动替换），载入完再由 _report_lost_pending 说清楚。"""
        self._lost_pend = self.cfg.pop('pending_mark', None)
        # 这次启动里一直保留（提示用的 _lost_pend 提示完就清）：兜底计时器先提示了，auto_check 照样不把要撤掉的方案写回
        self._lost_kind = (self._lost_pend or {}).get('kind')
        if not self._lost_pend:
            return
        try:
            self._save_cfg()
        except Exception:
            pass
        # 兜底：游戏目录一直没载入好（目录没选、读失败），载入流程不会走到 _report_lost_pending，过一会儿也要提示
        self._lost_timer(90.0)

    def _lost_timer(self, delay):
        def fire():
            if getattr(self, 'loading', False) and self._lost_pend:
                self._lost_timer(30.0)          # 目录还在载入（手机第一次读得慢）：等载入流程自己提示
                return
            self._report_lost_pending(False)
        t = threading.Timer(delay, fire)
        t.daemon = True
        t.start()

    def _report_lost_pending(self, auto_started):
        """auto_started：启动检查已经按整个方案自动开始了替换。只提示一次。"""
        with self.lock:
            mark, self._lost_pend = getattr(self, '_lost_pend', None), None
        if not mark:
            return
        label = mark.get('label') or '替换'
        if mark.get('kind') != 'revert' and auto_started:
            self.log(f'上次选了「游戏关闭后自动{label}」，但还没等到游戏关闭工具就被关掉了；'
                     f'这次打开时启动检查已经按整个方案自动重新替换', 'info')
            return
        btn = '全部还原' if mark.get('kind') == 'revert' else '一键替换'
        again = f'请退出游戏后再点一次「{btn}」。' if self.running else f'请再点一次「{btn}」。'
        summary = (f'上次选了「游戏关闭后自动{label}」，但还没等到游戏关闭，工具就被关掉了'
                   f'（多半是在后台被系统回收），这次{label}没有执行。{again}')
        self.log(summary, 'warn')
        with self.lock:
            self.result_seq += 1
            self.result = {'seq': self.result_seq, 'kind': mark.get('kind') or 'apply', 'ok': False,
                           'summary': summary, 'auto': True, 'startup': True, 'time': time.time()}

    def _pending_info(self):
        p = self.pending
        if not p:
            return None
        return {'kind': p['kind'], 'label': p['label'], 'since': p['since'], 'closing': p['closing'],
                'closeFailed': bool(p.get('close_failed')),
                'groups': len(p['groups']) if p['groups'] is not None else 0}

    def when_closed(self, action, kind=None, groups=None, clear_plan=True, full=False):
        """游戏开着时点了「一键替换」/「全部还原」，界面弹窗里选的：
        wait = 游戏关闭后自动开始；close = 现在结束游戏进程，退出后开始；cancel = 取消待办。
        参数照点按钮时的原样记（只替换哪些组、还原时清不清空方案），真正开始时再按当时的方案算。"""
        if action == 'cancel':
            with self.lock:
                p, self.pending = self.pending, None
            if p:
                self.log(f'已取消：等游戏关闭后自动{p["label"]}', 'info')
            return self.state()
        if not self.can_wait:
            raise ApiError('这个版本不能等游戏关闭后自动替换，请先退出游戏再操作')
        if action not in ('wait', 'close'):
            raise ApiError('不支持的操作')
        if kind not in ('apply', 'revert'):
            raise ApiError('不支持的操作')
        if action == 'close' and not self.can_close():
            raise ApiError('这个版本的手机 App 不能直接关闭游戏（要装新版 APK）。请从最近任务里划掉游戏，'
                           '或选「游戏关闭后自动开始」')
        if groups is not None and (not isinstance(groups, list) or not groups):
            raise ApiError('先勾选要替换的项')
        self._require_game()
        name = self._game_busy()
        if not name:
            # 弹窗开着的这会儿游戏已经关了：直接开始，不用再等
            return self.apply(groups, full=bool(full)) if kind == 'apply' else self.revert(clear_plan=bool(clear_plan))
        label = '还原' if kind == 'revert' else ('全部重新替换' if full else '替换')
        with self.lock:
            old = self.pending
            now = time.time()
            self.pending = {'kind': kind, 'groups': [str(k) for k in groups] if groups is not None else None,
                            'clear_plan': bool(clear_plan), 'label': label, 'since': now, 'full': bool(full),
                            'closing': action == 'close', 'closing_at': now, 'how': action}
            self.gone_rounds, self.gone_since = 0, None
        if old:
            self.log(f'等游戏关闭后自动进行的操作改成了：{label}（之前是{old["label"]}）', 'info')
        if action == 'close':
            self._close_game(name)
        else:
            tip = '（从最近任务里划掉游戏就算关闭，回到工具后会接着开始）' if self.is_phone() else ''
            self.log(f'游戏正在运行（{name}），关闭后会自动{label}{tip}', 'info')
        return self.state()

    def can_close(self):
        """能不能「现在关闭游戏」：电脑版按 PID 结束进程；手机版要外壳的文件服务有 forceStop（这之后打的新版 APK），
        旧版 APK 只装了更新包时没有，界面就不显示这个按钮。"""
        if self.demo:
            return False
        if not self.is_phone():
            return os.name == 'nt'
        if self._can_close is None:
            try:
                from java import jclass
                self._can_close = hasattr(jclass('io.github.svtoolbox.GameFs'), 'forceStop')
            except Exception:
                self._can_close = False
        return self._can_close

    def _mark_close_failed(self):
        with self.lock:
            if self.pending:
                self.pending['closing'] = False
                self.pending['close_failed'] = True

    def _close_game_phone(self, name):
        """手机版「现在关闭游戏」：文件服务以 shell 身份执行 am force-stop（和系统设置里的「强行停止」一样）。
        包名和用户（应用双开是 999 等）从游戏目录 /storage/emulated/<用户>/Android/data/<包名>/ 里取；
        文件服务那边只认影之诗的包名，别的应用一律不结束。"""
        gd = str(self.cfg.get('game_dir') or '')
        m = re.search(r'/Android/data/([A-Za-z0-9._]+)', gd)
        if not m:
            self._mark_close_failed()
            raise ApiError('认不出游戏的包名，请从最近任务里划掉游戏，关掉后会自动开始')
        pkg = m.group(1)
        u = re.search(r'/storage/emulated/(\d+)/', gd)
        user = int(u.group(1)) if u else 0
        self.log(f'正在关闭游戏（强行停止 {pkg}），关闭后自动开始{self.pending["label"] if self.pending else "替换"}', 'warn')
        try:
            from java import jclass
            why = str(jclass('io.github.svtoolbox.GameFs').forceStop(pkg, user) or '')
        except Exception as ex:
            why = str(ex) or '原因不明'
        if why:
            self._mark_close_failed()
            self.log(f'没能关闭游戏 {pkg}：{why}', 'warn')
            raise ApiError(f'没能关闭游戏（{why}）。请从最近任务里划掉游戏，关掉后会自动开始')

    def _close_game(self, name):
        """结束游戏进程；退出后由 _watch_game 接着开始待办。
        2026-12-11 复核：以前按进程名 taskkill /IM，game_running() 的名字规则很宽（含「影之诗」「shadowverse」就算），
        名字像游戏的第三方小程序（记牌器、助手之类）会被误杀，真游戏却还开着；/IM 还会把同名进程全结束。
        现在只结束可执行文件在当前游戏目录下、名字也像游戏的进程，按 PID 结束；找不到就不结束，让用户自己关。"""
        if self.is_phone():
            return self._close_game_phone(name)
        procs = [(pid, path) for pid, path in _procs_under(self.cfg.get('game_dir') or '')
                 if is_game_proc_name(os.path.basename(path))]
        if not procs:
            with self.lock:
                if self.pending:
                    self.pending['closing'] = False
                    self.pending['close_failed'] = True
            self.log(f'没在游戏目录下找到正在运行的游戏进程（检测到的是 {name}），没有结束任何进程', 'warn')
            raise ApiError('认不出游戏进程，请手动关掉游戏，关掉后会自动开始')
        names = '、'.join(sorted({os.path.basename(p) for _, p in procs}))
        self.log(f'正在关闭游戏（结束进程 {names}），关闭后自动开始{self.pending["label"] if self.pending else "替换"}', 'warn')
        cmd = ['taskkill', '/F']
        for pid, _ in procs:
            cmd += ['/PID', str(pid)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding='mbcs', errors='ignore', timeout=20,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            ok, why = r.returncode == 0, (r.stderr or r.stdout or '').strip()
        except Exception as ex:
            ok, why = False, str(ex)
        if not ok:
            with self.lock:
                if self.pending:
                    self.pending['closing'] = False
                    self.pending['close_failed'] = True
            self.log(f'没能结束游戏进程 {names}：{why}', 'warn')
            raise ApiError(f'没能关闭游戏（{why or "原因不明"}）。请手动关掉游戏，关掉后会自动开始')

    def _run_pending(self):
        """后台看到游戏退出后调用：再查一次游戏确实没在运行，再按记下的参数开始替换/还原。"""
        with self.lock:
            p = self.pending
            if not p or self.task:
                return              # 有别的任务（比如退出时自动重开 120 帧）在跑：下一轮再来
            seq = self.user_task_seq
        try:
            again = game_running()
        except Exception:
            again = None
        if again:
            return
        with self.lock:
            if self.pending is not p:
                return              # 这期间被取消或换成了别的待办
            self.pending = None
        label = p['label']
        try:
            if self.meta_info and self.meta_info.get('broken'):
                raise ApiError('游戏把资源索引重置了，先点顶部的「一键恢复」')
            if p['kind'] == 'apply':
                self.apply(p['groups'], from_pending=True, full=bool(p.get('full')))
            else:
                self.revert(clear_plan=p['clear_plan'], from_pending=True)
        except ApiError as ex:
            msg = str(ex)
            if msg.startswith('正在执行') or (ex.data or {}).get('code') == 'game_running':
                with self.lock:
                    if self.user_task_seq != seq:
                        # 2026-12-11 复核：是用户自己点了替换/还原抢在前面，待办作废，别放回去等它跑完又执行一遍
                        drop = True
                    else:
                        drop = False
                        if self.pending is None:
                            self.pending = p        # 被后台别的任务抢先，或者游戏又起来了：放回去，下一轮再试
                            self.gone_rounds, self.gone_since = 0, None
                if drop:
                    self.log(f'已经手动开始了替换/还原，之前记下的「游戏关闭后自动{label}」不再执行', 'info')
                return
            self._pending_failed(p, msg)
            return
        except Exception as ex:
            self.log(traceback.format_exc(), 'debug')
            self._pending_failed(p, str(ex))
            return
        how = f'现在关闭游戏并{label}' if p.get('how') == 'close' else f'游戏关闭后自动{label}'
        self.log(f'游戏已关闭，已自动开始{label}（之前选了「{how}」）', 'ok')

    def _pending_failed(self, p, msg):
        """2026-12-11 复核：自动替换/还原没能开始时，以前只写一条日志，顶部「等游戏关闭后…」横幅一消失，
        用户以为已经换好了。现在按任务失败记一条结果，界面弹红色的「替换失败 / 还原失败」。"""
        label = p['label']
        summary = f'游戏已关闭，但自动{label}没能开始：{msg}'
        self.log(summary, 'error')
        with self.lock:
            self.result_seq += 1
            # auto：界面据此让红色提示一直留着、点一下才关（用户多半没盯着工具，9 秒自动消失就错过了）
            self.result = {'seq': self.result_seq, 'kind': p['kind'], 'ok': False, 'summary': summary, 'auto': True,
                           'time': time.time()}

    def _needs_update(self, swaps):
        if self.demo:
            need = sorted(map(list, swaps)) != sorted(self.demo_applied)
            return need, ('替换方案有变化' if need else '没有变化')
        if (not swaps and not self._has_cards() and not self._applied_all() and not self._foil_scenes_applied()
                and not self._avatar() and not self._avatar_applied()
                and not self.sw.tracker_wanted() and not self.sw.state.get('title')):     # 登录界面：写进过游戏的才查，全部还原后不再催
            return False, '没有设置替换'
        return self.sw.needs_update(swaps)

    def _set_health(self, need, reason):
        with self.lock:
            # game：游戏更新覆盖了写过的文件（core.game_overwrote / 代码文件被换掉，原因都以「游戏」开头）。
            # 界面上「设置有改动还没替换」时也要单独提示这种，不然看不出游戏把替换冲掉了
            self.health = {'need': bool(need), 'reason': reason, 'time': time.time(),
                           'game': bool(need) and str(reason or '').startswith('游戏')}

    def _probe_game_update(self):
        """游戏开着时：资源索引变了就看工具写过的文件还在不在（游戏登录时会悄悄下载新主数据）。只读索引，不读大文件。"""
        sw = self.sw
        if not sw or self.demo or self.task or not (sw.state.get('files')):
            return
        try:
            key = gamefs.FS.stat_key(sw.meta)
        except Exception:
            return
        if not key or key == self._probe_meta:
            return
        self._probe_meta = key
        try:
            why = sw.game_overwrote(read_files=False)
        except Exception as ex:
            self.log(f'检查游戏更新失败：{ex}', 'debug')
            return
        if not why:
            return
        h = self.health or {}
        if h.get('need') and h.get('reason') == why:
            return
        self._set_health(True, why)
        tip = ('（从最近任务里划掉游戏）' if self.is_phone() else '')
        self.log(f'{why}。退出游戏{tip}后点「一键替换」；现在点的话可以选「游戏关闭后自动替换」', 'warn')

    def _check_after_exit(self):
        """游戏退出后完整查一次替换还在不在（游戏这次可能下载了更新）。开了「启动时自动重新扫描」就直接重新替换。"""
        if not self.sw or self.demo or self.task or self.pending:
            return
        if self.is_phone() and self._fix_phone_stale_code(self.sw):
            self.keep_fps()                  # 换成新代码后 120 帧补丁没了：开关开着就重新打上（和打开工具时的顺序一样）
        swaps = self._engine_swaps()
        try:
            need, why = self._needs_update(swaps)
        except Exception as ex:
            self.log(f'游戏退出后检查失败：{ex}', 'debug')
            return
        prev = self.health or {}
        self._set_health(need, why)
        if not need:
            return
        if not str(why).startswith('游戏'):
            return                  # 只是设置改了还没替换：界面本来就显示「有改动」，不用在游戏退出时再说一遍
        if swaps and self.cfg.get('auto_rescan', True):
            self.log(f'游戏退出后检查：{why}，自动重新替换', 'warn')
            try:
                self._start_task('apply', '自动更新', lambda: self._do_apply(swaps))
            except ApiError as ex:
                self.log(str(ex), 'warn')
            return
        if not (prev.get('need') and prev.get('reason') == why):
            self.log(f'游戏退出后检查：{why}。点「一键替换」即可重新应用', 'warn')

    def check(self):
        self._require_game()
        swaps = self._engine_swaps()
        need, why = self._needs_update(swaps)
        self._set_health(need, why)
        self.log(('需要更新：' if need else '检查完成：') + why, 'warn' if need else 'ok')
        return {'need': need, 'reason': why, 'state': self.state()}

    def auto_check(self, allow_apply=True):
        """载入后自动检查替换是否仍然有效；开启了自动扫描时，需要就自动重新替换。返回是否自动开始了替换。"""
        swaps = self._engine_swaps()
        if not self.sw:
            return False
        if getattr(self, '_lost_kind', None) == 'revert' and allow_apply:
            # 上次等着「游戏关闭后自动还原」时工具被关掉了：别把要撤掉的方案又整套写回游戏
            allow_apply = False
        try:
            need, why = self._needs_update(swaps)
        except Exception as ex:
            self.log(f'自动扫描失败：{ex}', 'error')
            return False
        self._set_health(need, why)
        if not need:
            with self.lock:
                self.upgrade_notice = None
            if swaps:
                self.log('启动检查：替换仍然有效，没有新增资源', 'ok')
            return False
        # 2026-12-14：工具升级后要重做的原因可能有好几条（以前每条各弹一次「需要重新替换一次」）：合并成一条提示，
        # 写清修了什么、影响哪些设置、不重做会怎样、大约多久；开了「启动时自动重新扫描」且游戏没开就直接整套重做
        try:
            ups = [r for r in self.sw.update_reasons(swaps) if reason_kind(r) == 'upgrade']
        except Exception:
            ups = []
        if ups:
            items = [upgrade_info(r) for r in ups]
            est = self.sw.estimate_seconds(None)
            note = {'items': items, 'est': est, 'version': VERSION, 'auto': False, 'time': time.time(),
                    'text': self._upgrade_text(items, est)}
            if allow_apply and swaps and not (self.running and not self.demo):
                note['auto'] = True
                with self.lock:
                    self.upgrade_notice = note
                self.log(f'工具升级后要重做替换（{len(items)} 项）。{note["text"]}。'
                         '已打开「启动时自动重新扫描」、游戏没在运行：自动整套重做，不用再点', 'warn')
                try:
                    self._start_task('apply', '升级后重做替换', lambda: self._do_apply(swaps, full=True))
                    return True
                except ApiError as ex:
                    note['auto'] = False
                    self.log(str(ex), 'warn')
                    return False
            with self.lock:
                self.upgrade_notice = note
            self.log(f'工具升级后要重做替换（{len(items)} 项）。{note["text"]}。点提示里的「现在重做」'
                     + ('（游戏正在运行，先退出游戏）' if self.running and not self.demo else ''), 'warn')
            return False
        self.log(f'启动检查：{why}', 'warn')
        if not allow_apply or not swaps:
            self.log('点“一键替换”即可重新应用', 'warn')
            return False
        if self.running and not self.demo:
            self.log('游戏正在运行，暂不自动更新；退出游戏后点“一键替换”', 'warn')
            return False
        try:
            self._start_task('apply', '自动更新', lambda: self._do_apply(swaps))
            return True
        except ApiError as ex:
            self.log(str(ex), 'warn')
        return False

    def _name(self, sid):
        for s in self.skins:
            if s['id'] == str(sid):
                return f'{s["name"]}({sid})'
        return str(sid)

    def _demo_apply(self, swaps):
        total = 0
        plans = []
        for a, b, _ in swap_list(swaps):
            p = self.sw.preview(a, b)
            plans.append(p)
            total += p['total']
        k = 0
        for p in plans:
            for c in p['categories']:
                for it in c['items']:
                    k += 1
                    self._progress(k, total, it['name'])
                    time.sleep(0.035)
        self.demo_applied = [list(s) for s in swaps]
        summary = f'替换完成（演示模式，未写入游戏）：{total} 项'
        self.log(summary, 'ok')
        return summary, {'changed': total, 'labels': 0, 'skipped': 0, 'failed': 0}

    # ------------------------------------------------------------ 120 帧
    def _intl_game(self):
        """现在选中的是不是国际服（手机版按包名判断，避免 os.path.isfile 访问受限的 Android/data 误判为国服）。"""
        sw = self.sw
        if sw:
            return bool(sw.is_intl())
        g = self.cfg.get('game_dir') or ''
        return bool(g and game_kind(g) == 'intl')

    def refresh_fps(self):
        """重新读热更新代码的帧率状态（几份副本 × 2 个文件，零点几秒；载入目录、切换、游戏退出时调用）。"""
        g = self.cfg.get('game_dir') or ''
        info = None
        intl_game = self._intl_game()
        if g and not self.demo:
            try:
                if intl_game:
                    # 国际服没有 Hotfix 程序集，帧率函数编译在电脑版 GameAssembly.dll / 安卓版安装包 libil2cpp.so 里
                    st = fps_intl.status(g)
                else:
                    st = fps.status(g)
                info = {'state': st['state'], 'version': st['version'], 'error': st['error'],
                        'canOn': st['can_on'], 'canOff': st['can_off'], 'intl': intl_game,
                        'phone': bool(st.get('phone')) or self.is_phone(), 'needCap': bool(st.get('need_cap'))}
            except Exception as ex:
                info = {'state': 'unknown', 'version': '', 'error': str(ex), 'canOn': False, 'canOff': False,
                        'intl': intl_game, 'phone': self.is_phone()}
            info['hz'] = fps.refresh_rate()
        with self.lock:
            self.fps = info
            if info and self.cfg.get('fps120') is None and info['state'] in ('120', '60'):
                # 第一次见到时以游戏文件为准（之前可能用独立的帧率工具开过）
                self.cfg['fps120'] = info['state'] == '120'
                self._save_cfg()
        return info

    def _fix_phone_stale_code(self, sw, force=False):
        """手机版：游戏更新了安装包，旧版游戏代码还留在 files/Hotfix/Android/Release，且可能被旧版工具抬过版本号
        （游戏会去加载这份旧代码，一进游戏就闪退）。打开工具时换成新安装包自带的；补丁随之没了，
        状态检查会提示重新替换（开着自动重新替换就自动补上）。游戏开着不动。（2026-12-15）
        2026-12-17：打开工具时游戏正开着（在后台）就跳过了，之后只换皮又不会再查，旧代码一直留着。
        现在游戏退出后（_check_after_exit）和每次一键替换前（force=True，替换本来就在游戏没开时才做）都再查一遍。
        返回 True 表示换过了。"""
        if getattr(self, 'demo', False) or not hasattr(sw, '_phone_dir'):
            return False
        if not force and self.running:
            return False
        try:
            d = sw._phone_dir()
            if not d:
                return False
            if not fps.android_stale(d):
                if fps.is_android(d) and fps.apk_hotfix_version(d) is None and not getattr(self, '_apk_warned', False):
                    self._apk_warned = True
                    self.log('读不到游戏安装包里的代码版本，没法检查手机上是不是游戏更新前留下的旧代码。'
                             '如果替换后进游戏闪退，请先装最新的完整版工具 App（不是只打更新包），'
                             '再点右上角「⋮」→「诊断」把报告发给作者', 'warn')
                return False
            if not force and game_running():
                # 游戏开着：等它退出后再换（_check_after_exit）
                self.log('手机上的游戏代码是游戏更新安装包之前留下的旧版，游戏正开着先不动，退出游戏后自动换成新版', 'warn')
                return False
            if not _SEED_LOCK.acquire(blocking=force):
                return False                               # 别处正在换（替换任务里会再查一遍）
            try:
                if not fps.android_stale(d):               # 等锁期间别处已经换好了
                    return False
                lines = []
                done = fps.android_seed(d, log=lines.append)
            finally:
                _SEED_LOCK.release()
            for x in lines:
                self.log(x, 'ok')
            if done and force:
                self._fps_after_task = True                # 120 帧补丁随旧代码一起没了：任务结束后 keep_fps 补上
            return bool(done)
        except Exception as ex:
            self.log(f'检查手机上的游戏代码时出错：{ex}', 'warn')
            return False

    def keep_fps(self, allow=True):
        """开关开着，但游戏下载新的热更新代码时把补丁盖掉了：自动重新开启（游戏下次启动才加载新代码）。"""
        try:
            info = self.refresh_fps()
        except Exception as ex:
            self.log(f'读取帧率状态失败：{ex}', 'debug')
            return
        if info and self.cfg.get('fps120') and info['state'] == '120' and info.get('needCap') and allow \
                and not self.task and not self.running and not fps.game_running(self.cfg.get('game_dir')):
            # 手机版：旧版工具开的 120 帧没有限制分辨率，补上（降低发热，帧率不变）
            try:
                lines = []
                fps.enable_120(self.cfg.get('game_dir'), log=lines.append)
                for x in lines:
                    self.log(x, 'debug')
                self.log('120 帧降发热：已把最高渲染分辨率限制在 894（游戏设置里「相机分辨率」100% 档原来是手机原生分辨率），帧率仍是 120', 'ok')
            except Exception as ex:
                self.log(f'120 帧降发热没能打上：{ex}', 'warn')
            self.refresh_fps()
            return
        if not info or not self.cfg.get('fps120') or info['state'] == '120':
            return
        if not info['canOn']:
            if not (self.is_phone() and info.get('intl')):
                self.log(f'120 帧补丁被游戏更新覆盖了，但这一版游戏代码认不出来，暂时开不了（{info["error"] or "格式变了"}）', 'warn')
            return
        if not allow or not self.cfg.get('auto_rescan', True):
            self.log('游戏更新覆盖了 120 帧补丁，到「设置」里打开「120 帧」开关即可重新开启', 'warn')
            return
        if self.running or fps.game_running(self.cfg.get('game_dir')):
            self.log('游戏更新覆盖了 120 帧补丁，退出游戏后会自动重新开启', 'warn')
            return
        try:
            self._fps_switch(True, auto=True)
        except ApiError as ex:
            self.log(str(ex), 'warn')

    def launch_game(self):
        """不经过 MuMu 模拟器，直接用合作版启动器启动影之诗高清版（做法同桌面的「影之诗高清版（免模拟器）」快捷方式）。"""
        if os.name != 'nt' or self.demo:
            raise ApiError('只有电脑版能直接启动游戏')
        exe = find_launcher(self.cfg.get('launcher_path'))
        self.launcher = exe
        if not exe:
            raise ApiError('没找到影之诗高清版的启动器（MuMuGamePartnership\\Shadowverse\\launcher.exe），'
                           '请确认装过「MuMu模拟器x影之诗高清版」')
        if self.task:
            raise ApiError('正在替换或还原，等它完成后再启动游戏')
        run = game_running()
        if run:
            raise ApiError(f'游戏已经在运行了（{run}）')
        ver = self.cfg.get('launcher_ver') or LAUNCHER_VER
        arg = f'authToken=Shadowverse_{ver}_{launcher_token()}'
        try:
            subprocess.Popen([exe, arg], cwd=os.path.dirname(exe), env=clean_env(),
                             creationflags=0x00000008 | 0x00000200, close_fds=True,      # 独立进程，工具关了游戏照常
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as ex:
            raise ApiError(f'启动失败：{ex}')
        self.log(f'已启动游戏（免模拟器）：{exe}', 'ok')
        return self.state()

    def set_fps(self, on):
        g = self.cfg.get('game_dir') or ''
        if self.demo:
            raise ApiError('演示模式不能切换帧率')
        if not g:
            raise ApiError('请先选择影之诗的安装目录')
        if self.is_phone() and self._intl_game():
            raise ApiError('手机版国际服暂不支持 120 帧（帧率代码编译在游戏安装包内，免 Root 无法修改）')
        if self._game_busy() or fps.game_running(g):
            raise ApiError('游戏正在运行，请先完全退出游戏再切换帧率', 409)
        self._fps_switch(bool(on))
        return self.state()

    def _fps_switch(self, on, auto=False):
        label = '开启 120 帧' if on else '恢复原版 60 帧'
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
            # 占住任务位，免得和“一键替换”（卡面异画也改 View.bytes）同时写文件
            self.task = {'kind': 'fps', 'label': label, 'done': 0, 'total': 0, 'text': '', 'started': time.time()}
        lines = []
        intl_game = self._intl_game()
        try:
            mod = fps_intl if intl_game else fps
            (mod.enable_120 if on else mod.restore_60)(self.cfg.get('game_dir'), log=lines.append)
        except Exception as ex:
            for x in lines:
                self.log(x, 'debug')
            self.log(f'{label}失败：{ex}', 'error')
            self.log(traceback.format_exc(), 'debug')
            raise ApiError(f'{label}失败：{ex}', 500)
        finally:
            with self.lock:
                self.task = None
            self.refresh_fps()
        for x in lines:
            self.log(x, 'debug')
        with self.lock:
            self.cfg['fps120'] = on
            self._save_cfg()
        if on:
            if intl_game:
                self.log(('帧率补丁被游戏更新覆盖了，已自动重新开启' if auto else '已开启 120 帧')
                         + '。重新打开游戏，游戏设置里选「60」那一档实际就是 120 帧（国际服的档位文字改不了，界面上仍显示 60 / 30）', 'ok')
            else:
                self.log(('游戏更新覆盖了 120 帧补丁，已自动重新开启' if auto else '已开启 120 帧')
                         + '。重新打开游戏，在游戏设置里把「帧率」选成 120 即可', 'ok')
            if not intl_game and fps.is_android(self.cfg.get('game_dir')):
                self.log('为了降低发热，最高渲染分辨率限制在 894（游戏设置里「相机分辨率」100% 档原来是手机原生分辨率），帧率仍是 120', 'info')
            self.log('注意：游戏提示有版本更新时，请先关闭「120 帧」开关，更新完成后再开启', 'warn')
        else:
            self.log('已恢复原版 60 帧，重新打开游戏生效（游戏设置里的帧率回到 60 / 30 两档）', 'ok')

    # ------------------------------------------------------------ 国际服口令（动态解密）
    def intl_info(self):
        """国际服 meta 的口令状态（国服/手机版返回 encrypted=False，界面上不显示这一块）。"""
        from . import intl
        info = {'encrypted': False, 'keyFile': False, 'builtin': True, 'canAuto': False}
        sw = self.sw
        if not sw or self.demo:
            return info
        meta = getattr(sw, 'meta', None)
        if self.is_phone():
            info['encrypted'] = bool(sw.is_intl())
        else:
            if not meta or not os.path.isfile(meta):
                return info
            try:
                info['encrypted'] = intl.is_encrypted(meta)
            except Exception:
                return info
        if not info['encrypted']:
            return info
        try:
            info['keyFile'] = os.path.isfile(os.path.join(self.data_dir, intl.KEY_FILE))
            info['builtin'] = intl.read_key(self.data_dir) == intl.BUILTIN_KEY
            info['canAuto'] = (not self.is_phone()) and bool(meta and intl.libnative_path(meta)) and os.name == 'nt'
        except Exception:
            info['canAuto'] = False
        return info

    def capture_intl_key(self):
        """国际服口令过期/失效：让游戏自己启动一次，从 libnative!sqlite3_key_v2 读出 44 字节口令。

        做法见 metakey 模块：只在启动瞬间下一次性断点，读到口令后恢复断点、立刻脱离调试并关掉游戏。"""
        if self.demo:
            raise ApiError('演示模式不能自动获取口令')
        if os.name != 'nt':
            raise ApiError('自动获取口令只支持 Windows 电脑版')
        self._require_game()
        from . import intl
        meta = getattr(self.sw, 'meta', None)
        if not meta or not intl.is_encrypted(meta):
            raise ApiError('当前用的不是加密的国际服 meta，不需要获取口令')
        if not intl.libnative_path(meta):
            raise ApiError('找不到游戏自带的 libnative.dll（应在 …_Data\\Plugins\\x86_64 下）')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
        if self._game_busy() or game_running():
            raise ApiError('游戏正在运行，请先完全退出游戏再自动获取口令', 409)
        dat = os.path.join(os.path.dirname(meta), 'dat')
        if not os.path.isdir(dat):
            raise ApiError('找不到国际服的缓存目录：' + dat)
        sw = self.sw

        def fn():
            self.log('自动获取国际服口令：会启动游戏一次（通常半分钟内），拿到口令后自动关掉游戏', 'warn')
            key = intl.capture_key(dat, self.data_dir, timeout=90.0, restart=False,
                                   log=lambda m: self.log(m, 'info'))
            self.refresh_meta()
            self.log('国际服口令已更新，现在可以正常读取资源索引了', 'ok')
            if sw is self.sw:
                self._start_catalogue(auto_check=False)     # 用新口令重新读一遍皮肤列表
            return '已获取国际服口令（%d 字节）' % len(key), {}

        return self._start_task('intlkey', '获取国际服口令', fn)

    # ------------------------------------------------------------ 工具新版本
    def check_app_update(self, auto=False):
        """后台对比 GitHub 上的版本（启动时自动查一次；界面上点版本号可以再查）。"""
        with self.lock:
            if self.app_update_checking:
                return self.state()
            self.app_update_checking = True

        def run():
            try:
                info = updates.check(VERSION, f'Shadowverse-Toolbox/{VERSION}',
                                     platform='android' if self.is_phone() else 'windows')
                info['time'] = time.time()
                if info['newer']:
                    self.log(f'发现新版本 v{info["latest"]}（当前 v{VERSION}），点左上角的版本号即可自动更新', 'warn')
                elif not auto:
                    self.log(f'已是最新版本（v{VERSION}）', 'ok')
            except Exception as ex:
                info = {'error': str(ex), 'time': time.time()}
                if not auto:
                    self.log(f'检查新版本失败：{ex}', 'warn')
            with self.lock:
                self.app_update = info
                self.app_update_checking = False

        threading.Thread(target=run, daemon=True).start()
        return self.state()

    def is_phone(self):
        return False                            # 手机版（svapp.py）改成 True

    def bar_pad(self):
        """手机版顶部要给状态栏让出的高度（网页像素）。
        2026-12-10 用户：手机版顶栏被状态栏压住。当时按「外壳有没有 fitBars」猜：旧外壳才由网页让位。
        2026-12-11 用户：2.5.3（外壳有 fitBars）还是被压住——外壳换成网页界面时新容器挂上窗口前就请求了留边，
        系统不一定再把状态栏高度发给它，边距就是 0。所以不再猜，直接量：网页控件顶端在屏幕上的位置比状态栏低多少，
        被压住多少就让多少；外壳自己留好了边时量出来是 0，不会让两遍。量的结果每 2 秒更新一次。"""
        if not self.is_phone():
            return 0
        now = time.time()
        cached = getattr(self, '_bar_pad_t', None)
        if cached and now - cached[0] < 2:
            return cached[1]
        pad = 0
        try:
            from java import jclass, jarray, jint
            # 用 App 自己的类加载器找：单参数 forName 按「调用者」的加载器找，Python 的请求线程上没有 App 的 Java 调用帧，
            # 会落到系统加载器，报 ClassNotFoundException（2026-12-16 诊断日志：第一次量成功，之后每次都失败）
            app = jclass('com.chaquo.python.Python').getPlatform().getApplication()
            Cls = jclass('java.lang.Class').forName('io.github.svtoolbox.MainActivity', True, app.getClassLoader())
            fa = Cls.getDeclaredField('current')
            fa.setAccessible(True)
            act = fa.get(None)
            web = None
            if act is not None:
                fw = Cls.getDeclaredField('web')
                fw.setAccessible(True)
                web = fw.get(act)
            if web is not None and web.isAttachedToWindow():
                loc = jarray(jint)(2)
                web.getLocationOnScreen(loc)
                res = act.getResources()
                rid = res.getIdentifier('status_bar_height', 'dimen', 'android')
                sb = res.getDimensionPixelSize(rid) if rid else 0
                sdk = jclass('android.os.Build$VERSION').SDK_INT
                if sdk >= 30:
                    try:                                  # 刘海屏的实际高度可能比 dimen 里写的大
                        T = jclass('android.view.WindowInsets$Type')
                        ins = web.getRootWindowInsets()
                        if ins is not None:
                            sb = max(sb, ins.getInsets(T.statusBars() | T.displayCutout()).top)
                    except Exception:
                        pass
                over = sb - int(loc[1])
                if over > 2:
                    pad = int(round(over / res.getDisplayMetrics().density))
            if not getattr(self, '_bar_pad_logged', False):
                self._bar_pad_logged = True
                try:
                    app = jclass('com.chaquo.python.Python').getPlatform().getApplication()
                    pi = app.getPackageManager().getPackageInfo(app.getPackageName(), 0)
                    shell = f'{pi.versionName}（{pi.versionCode}）'
                    sdk = jclass('android.os.Build$VERSION').SDK_INT
                    target = app.getApplicationInfo().targetSdkVersion
                except Exception:
                    shell, sdk, target = '读不了', '?', '?'
                self.log(f'手机安装包 {shell}，系统 SDK {sdk}，目标 SDK {target}；顶栏被状态栏压住 {pad} 像素'
                         + ('，网页自己往下让' if pad else ''), 'info')
        except Exception as ex:
            self.log(f'量状态栏位置失败：{ex!r}', 'debug')
        prev = getattr(self, '_bar_pad_t', None)
        if prev and prev[1] != pad:
            self.log(f'顶栏让位从 {prev[1]} 改成 {pad} 像素（外壳的留边刚生效或状态栏变了）', 'debug')
        self._bar_pad_t = (now, pad)
        return pad

    def xstyle_pack_state(self):
        """卡牌风格页的「联动风格数据包」：supported 手机版为假（不提供联动风格）；have 有能用的数据包；
        source download/bundled；waiting 选了联动风格但没有数据包、暂时不生效的卡数。"""
        if self.is_phone():
            return {'supported': False, 'have': False, 'source': '', 'waiting': 0, 'missingSel': [], 'missingNames': []}
        have = xstyle.available()
        waiting = 0 if have else sum(1 for v in self._card_style().values() if xstyle.looks_like_xstyle(v))
        # 2026-12-11：missingSel = 替换时真会因为缺数据包保持原版的卡（选了动态异画/自定义卡面的那几张本来就不写联动风格，
        # 不算），右栏和顶部提示按它提醒；missingNames 是对应的卡名，顺序一致。数据包下好后自动变空。
        miss = self._xstyle_missing()
        return {'supported': True, 'have': have, 'source': xstyle.source(), 'waiting': waiting,
                'missingSel': [str(c) for c in miss], 'missingNames': [self._card_name(c) for c in miss]}

    def _xstyle_missing(self):
        """选了联动风格、因为缺数据包这次替换会保持原版的卡 ID（按配置算，不用等游戏目录读好）。手机版不提供联动风格，给空。"""
        if self.is_phone():
            return []
        try:
            return xstyles_missing_pack(self._card_style(), self._card_art(), self._custom_cards())
        except Exception as ex:
            self.log(f'检查联动风格数据包失败：{ex!r}', 'debug')
            return []

    def download_xstyles(self):
        """卡牌风格页「下载联动风格数据包」：在 GitHub 最新发布里找附件 → 下载到数据目录 → 校验 → 换上。"""
        if self.is_phone():
            raise ApiError('手机版暂不提供联动风格')

        def prog(done, total):
            mb = done / 1048576
            self._progress(done, total, f'{mb:.1f} / {total / 1048576:.1f} MB' if total else f'{mb:.1f} MB')

        def fn():
            ua = f'Shadowverse-Toolbox/{VERSION}'
            self._progress(0, 0, '正在查找数据包…')
            info = updates.find_xstyles(ua, xstyle.ASSET_NAME)
            self.log(f'开始下载联动风格数据包（{info["tag"]}，{(info.get("size") or 0) / 1048576:.1f} MB）', 'info')
            tmp = os.path.join(self.data_dir, xstyle.ZIP_NAME + '.download')
            updates.download_xstyles(info, tmp, ua, prog)
            try:
                n = xstyle.install(tmp)
            except ValueError as ex:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise ApiError(f'数据包不对：{ex}')
            self.log(f'联动风格数据包已下载（{n} 个风格），在卡牌风格页选择后点「一键替换」生效', 'ok')
            return f'已下载 {n} 个联动风格，选好后点「一键替换」生效', {}

        return self._start_task('xstyles', '下载联动风格数据包', fn)

    def update_mode(self):
        """这次更新怎么装：'patch'（只下载热更新包，几 MB）/ 'full'（下载完整 exe）/ ''。"""
        info = self.app_update or {}
        if not info.get('newer'):
            return ''
        p = info.get('patch') or {}
        if (p.get('sha256') and p.get('download') and hotpatch.root_dir()
                and int(p.get('runtime') or 99) <= hotpatch.shell_runtime() and not self._patch_failed(info)):
            return 'patch'
        return 'full'

    def _patch_failed(self, info):
        return bool(self._patch_need_full) and self._patch_need_full == info.get('latest')

    def can_install(self):
        """能不能一键更新：返回 (能否, 不能的原因)。"""
        info = self.app_update or {}
        if not info.get('newer'):
            return False, '已是最新版本'
        if self.update_mode() == 'patch':
            return True, ''
        if self.is_phone() and not (info.get('patch') or {}).get('download'):
            return False, '这个版本的手机版更新包还没发布，发布后再更新'
        if not getattr(sys, 'frozen', False):
            return False, '从源码运行时不能自动更新'
        if not info.get('download'):
            return False, '这个版本在 GitHub 上还没有可下载的 exe'
        return True, ''

    def install_update(self):
        """下载新版 exe → 校验 → 旧 exe 改名成 .old（运行中的 exe 不能覆盖，但能改名）→ 新 exe 放到原来的名字 → 重启。
        有热更新包、外壳也够用时，只下载更新包（hotpatch.py），装好后重启。"""
        ok, why = self.can_install()
        if not ok:
            raise ApiError(why)
        if self.update_mode() == 'patch':
            return self._install_patch()
        exe = sys.executable
        folder = os.path.dirname(exe)
        if not _writable(folder):
            raise ApiError(f'工具所在的文件夹不能写入（{folder}），没法自动更新。请打开更新页面手动下载')
        info = dict(self.app_update)
        ver = info['latest']
        self.log(f'开始下载新版本 v{ver}' + (f'（{info["size"] / 1048576:.1f} MB）' if info.get('size') else ''), 'info')

        def prog(done, total):
            mb = done / 1048576
            self._progress(done, total, f'{mb:.1f} / {total / 1048576:.1f} MB' if total else f'{mb:.1f} MB')

        def fn():
            new = exe + '.download'
            updates.download_exe(info, new, f'Shadowverse-Toolbox/{VERSION}', prog)
            self._progress(1, 1, '下载完成，正在替换…')
            old = exe + '.old'
            try:
                if os.path.exists(old):
                    os.remove(old)
            except OSError:
                old = f'{exe}.old-{int(time.time())}'
            os.replace(exe, old)
            try:
                os.replace(new, exe)
            except OSError:
                os.replace(old, exe)            # 新的放不上去就把旧的改回来
                raise
            self.log(f'已下载并替换成 v{ver}（校验通过），正在重新打开工具…', 'ok')
            threading.Thread(target=self._restart, args=(exe,), daemon=True).start()
            return f'已更新到 v{ver}，正在重新打开…', {'restart': True, 'version': ver}

        return self._start_task('update', '更新工具', fn)

    def _install_patch(self):
        info = dict(self.app_update)
        ver = info['latest']
        p = info['patch']
        self.log(f'开始下载新版本 v{ver} 的更新包（{(p.get("size") or 0) / 1048576:.1f} MB，只更新程序代码）', 'info')

        def prog(done, total):
            mb = done / 1048576
            self._progress(done, total, f'{mb:.1f} / {total / 1048576:.1f} MB' if total else f'{mb:.1f} MB')

        def fn():
            root = hotpatch.root_dir()
            os.makedirs(root, exist_ok=True)
            tmp = os.path.join(root, 'download.zip')
            try:
                updates.download_patch(info, tmp, f'Shadowverse-Toolbox/{VERSION}', prog)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            self._progress(1, 1, '下载完成，正在安装…')
            return self._finish_patch(tmp, ver)

        return self._start_task('update', '更新工具', fn)

    def _finish_patch(self, tmp, ver, local=False):
        """装更新包并重启（在线下载的和本地拖进来的共用，在任务线程里调用；tmp 装完删掉）。"""
        try:
            hotpatch.install(tmp)
        except hotpatch.NeedFullUpdate as ex:
            with self.lock:
                self._patch_need_full = ver
            more = ('请到 GitHub 下载新版 APK 安装' if self.is_phone()
                    else '请下载完整安装包（exe）' if local else '请再点一次「更新」下载完整安装包')
            raise RuntimeError(f'{ex}，这次没法只更新代码。{more}')
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        self.log(f'已{"从本地文件" if local else ""}安装 v{ver} 的更新包（校验通过），正在重新打开工具…', 'ok')
        threading.Thread(target=self._restart_for_patch, daemon=True).start()
        return f'已更新到 v{ver}，正在重新打开…', {'restart': True, 'version': ver}

    def install_patch_file(self, data, name=''):
        """从本地文件安装更新包（把 zip 拖进工具窗口 / 点「从文件安装更新包」）。
        2026-12-08 用户：「以后你出的更新包要可以直接从文件夹拖到工具窗口范围内，拖进来之后直接加载更新」。
        先检查（是不是更新包、有没有损坏、版本是不是比现在的新、外壳的运行环境够不够），
        不行就直接报中文原因；行就和在线更新一样走 _finish_patch（hotpatch.install + 重启）。"""
        root = hotpatch.root_dir()
        if not root:
            raise ApiError('从源码运行时不能安装更新包（只有 exe 和手机 App 支持）')
        if not data:
            raise ApiError('没有收到文件内容')
        import tempfile
        shown = f'「{name}」' if name else '这个文件'
        os.makedirs(root, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='local-', suffix='.zip', dir=root)
        with os.fdopen(fd, 'wb') as fp:
            fp.write(data)
        started = False
        try:
            try:
                man = hotpatch.inspect(tmp)
            except Exception as ex:
                raise ApiError(f'{shown}不是能用的更新包：{ex}')
            ver = str(man['version'])
            pv, cv = hotpatch.parse_version(ver), hotpatch.parse_version(VERSION)
            if pv < cv:
                raise ApiError(f'{shown}是 v{ver} 的更新包，比现在用的 v{VERSION} 旧，不能装回去'
                               f'（想退回旧版本请下载那个版本的完整安装包）')
            # 同版本号：包里的构建号比现在跑的新就能装（同版本号重发、覆盖发布时用；2026-12-09）
            new_key = hotpatch.ver_key(ver, man.get('build'))
            if pv == cv and new_key <= hotpatch.running_key():
                raise ApiError(f'现在用的就是 v{VERSION}（这一版或更新的一次打包），不用再装这个更新包')
            pending = hotpatch.installed_version()
            if pending and pending != VERSION and hotpatch.parse_version(pending) >= pv \
                    and hotpatch.ver_key(pending, hotpatch.installed_build()) >= new_key:
                raise ApiError(f'已经装好了 v{pending} 的更新包（重新打开工具后生效），{shown}是 v{ver}，不用再装')
            if man['runtime'] > hotpatch.shell_runtime():
                more = '请到 GitHub 下载新版 APK 安装' if self.is_phone() else '请下载完整安装包（exe）'
                raise ApiError(f'v{ver} 的更新包需要新的运行环境（r{man["runtime"]}，现在的程序是 r{hotpatch.shell_runtime()}），'
                               f'没法只更新代码。{more}')
            self.log(f'从本地文件安装更新包 v{ver}（{name or "未命名"}，{len(data) / 1048576:.1f} MB，当前 v{VERSION}）', 'info')
            st = self._start_task('update', '更新工具', lambda: self._finish_patch(tmp, ver, local=True))
            started = True
            return st
        finally:
            if not started:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def restart_replaced(self):
        """exe 在工具开着时被换成了新版（2026-12-09 用户：替换时弹「工具文件已经换成了新版本…」）：界面顶部的
        「重新打开」按钮调这里，按自动更新的方式打开同一路径下的新版 exe 再退出。用到的函数和模块启动时都已经载入，
        旧窗口里不会再去 exe 文件里读模块（读出来是错位的数据）。"""
        if not exe_replaced():
            raise ApiError('工具文件没有变，不用重新打开')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，等它结束再重新打开', 409)
        threading.Thread(target=self._restart, args=(sys.executable,), daemon=True).start()
        return {'ok': True}

    def _restart_for_patch(self):
        """装好更新包后重启：电脑版重新打开同一个 exe（启动时加载更新包），手机版由 svapp 换成重启 App。"""
        if getattr(sys, 'frozen', False):
            self._restart(sys.executable)
        else:
            self.log('从源码运行：请手动重新启动工具让更新生效', 'warn')

    def _restart(self, exe):
        """关掉本进程的 HTTP 服务（让出端口），启动新版 exe，然后退出。界面窗口会自己连上新版并刷新。"""
        time.sleep(1.5)                         # 让界面先收到“正在重新打开”的结果
        try:
            if self.httpd:
                self.httpd.shutdown()
                self.httpd.server_close()
        except Exception:
            pass
        if isinstance(getattr(self, 'win_proc', None), webwin.Window):
            self.win_proc.close()                # 窗口进程用的是旧程序的文件，新版会自己开新的
        try:
            launch_exe(exe, restart_args(self.port), os.path.join(self.data_dir, 'restart.log'))
        except Exception as ex:
            print(f'启动新版本失败：{ex}', flush=True)
            try:
                os.startfile(exe)
            except OSError:
                pass
        self.quit_event.set()

    def open_path(self, what):
        if what == 'release':
            # 只打开本仓库的页面（地址来自版本检查结果）
            info = self.app_update or {}
            url = info.get('url') or updates.RELEASES_URL
            if not str(url).startswith(updates.REPO_URL):
                url = updates.RELEASES_URL
            os.startfile(url)
            return {'ok': True}
        if what == 'modexport':
            os.makedirs(self._mod_export_dir(), exist_ok=True)
        path = {'game': self.cfg.get('game_dir'), 'data': self.data_dir, 'modexport': self._mod_export_dir()}.get(what)
        if not path or not os.path.isdir(path):
            raise ApiError('目录不存在')
        os.startfile(path)
        return {'ok': True}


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


class Handler(BaseHTTPRequestHandler):
    backend: Backend = None
    web_dir: str = None
    server_version = 'Shadowverse-Toolbox/' + VERSION
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    # ---------------------------------------------------------------- helpers
    def _send(self, status, body: bytes, ctype, headers=None):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self._send(status, body, 'application/json; charset=utf-8', {'Cache-Control': 'no-store'})

    JSON_MAX = 64 << 20            # 普通接口：图片前端限 30 MB，base64 后约 40 MB
    MOD_JSON_MAX = 1 << 30         # 拖进来的第三方 Mod 压缩包（base64）可能很大

    def _body(self, limit=None):
        """读 JSON 请求体。2026-12-15 安全修复：限制大小（以前多大都整个读进内存），
        Content-Type 必须是 application/json（工具自己的界面都这样发）。"""
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n < 0 or n > (limit or self.JSON_MAX):
            self.close_connection = True         # 请求体没读，这个连接不能再复用
            raise ApiError('请求太大', 413)
        if not n:
            return {}
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype != 'application/json':
            self.close_connection = True
            raise ApiError('请求格式错误', 415)
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode('utf-8') or '{}')
        except Exception:
            raise ApiError('请求格式错误')

    LOCAL_NAMES = ('127.0.0.1', 'localhost', '::1')
    API_HEADER = 'X-SVWB'          # 工具自己的界面每个 POST 都带；别的网站跨站带自定义头要先预检，本服务不回应预检

    def _from_local(self):
        """2026-12-15 安全修复：只接受工具自己窗口发来的请求。
        Host 必须是本机名（防 DNS 重绑定：恶意域名解析到 127.0.0.1 时 Host 是那个域名）；
        带 Origin 时必须是本机、同一个端口（防别的网页、本机别的网页服务跨站发请求）。"""
        my_port = self.server.server_address[1]
        try:
            hp = urllib.parse.urlsplit('//' + (self.headers.get('Host') or ''))
            if hp.hostname not in self.LOCAL_NAMES or hp.port not in (None, my_port):
                return False
            origin = self.headers.get('Origin')
            if origin is not None:
                op = urllib.parse.urlsplit(origin)
                if op.hostname not in self.LOCAL_NAMES or op.port != my_port:
                    return False                 # Origin: null 也不收
        except ValueError:
            return False
        return True

    def _phone_ok(self, strict=False):
        """手机版：请求带没带这次启动的口令（电脑版不用，直接通过）。界面第一次带着口令来以后，不带的一律不收；
        界面还没带着口令来过时照旧放行（万一某台手机的网页存不了 Cookie，工具还能用），但 strict 的接口（能装代码）不放行。"""
        b = self.backend
        if not b.is_phone():
            return True
        key = getattr(b, 'phone_key', '')
        import hmac
        for part in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if key and k == PHONE_COOKIE and hmac.compare_digest(v.encode('utf-8', 'replace'), key.encode()):
                b.phone_armed = True
                return True
        return not strict and not getattr(b, 'phone_armed', False)

    UPLOAD_MAX = 64 << 20          # 更新包约 4 MB，留足余量；再大的肯定不是更新包

    def _upload(self):
        """读二进制上传（拖进窗口的更新包，2026-12-08）。这个接口能装代码，所以只收本机界面发来的：
        Content-Type 必须是 zip/二进制（别的网站发不了这种跨站请求，浏览器会先预检，而本服务不回应预检），
        带 Origin 时必须是 127.0.0.1 / localhost（防止别的网页借 DNS 重绑定冒充本机）。"""
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        origin = self.headers.get('Origin') or ''
        host = urllib.parse.urlsplit(origin).hostname if origin else '127.0.0.1'      # Origin: null 也不收
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n < 0 or n > self.UPLOAD_MAX:
            self.close_connection = True         # 请求体没读，这个连接不能再复用
            raise ApiError(f'文件太大（{n / 1048576:.0f} MB），不是更新包（更新包只有几 MB）', 413)
        buf, left = bytearray(), n               # 先读完再判断：不读完就回错误，对方还在发送时会被重置连接、看不到原因
        while left > 0:
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                self.close_connection = True
                raise ApiError('文件没有传完整，请重试')
            buf += chunk
            left -= len(chunk)
        if ctype not in ('application/zip', 'application/x-zip-compressed', 'application/octet-stream'):
            raise ApiError('请求格式错误', 415)
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ApiError('只能从工具自己的窗口安装更新包', 403)
        return bytes(buf)

    def _classic_upload(self, receive=None):
        """拖进窗口的一代数据包（2026-12-11）：请求体就是 .svpack 本身，交给 Backend 边收边写，不读进内存。
        和 _upload 一样只收本机界面发来的二进制请求（别的网站发这种请求要先预检，本服务不回应预检）。"""
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        origin = self.headers.get('Origin') or ''
        host = urllib.parse.urlsplit(origin).hostname if origin else '127.0.0.1'
        name = os.path.basename(urllib.parse.unquote(self.headers.get('X-File-Name') or '')[:200].replace('\\', '/'))
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n <= 0 or ctype != 'application/octet-stream' or host not in ('127.0.0.1', 'localhost', '::1'):
            self.close_connection = True         # 请求体没读，这个连接不能再复用
            raise ApiError('请求格式错误', 415 if n > 0 else 400)

        class _Counted:                          # 记下读了多少，出错时把剩下的读掉，界面才能收到错误原因
            def __init__(self, f):
                self.f, self.got = f, 0

            def read(self, k):
                b = self.f.read(k)
                self.got += len(b)
                return b
        rd = _Counted(self.rfile)
        try:
            if receive:
                return receive(rd, n, name)
            path, msg = self.backend.receive_classic_upload(rd, n, name or '数据包')
            return {'path': path, 'name': name, 'msg': msg}
        except ApiError:
            # 不读完就回错误，浏览器还在发送时会被重置连接、只看到「上传中断」；本机回环读完剩下的很快
            left = n - rd.got
            try:
                while left > 0:
                    b = self.rfile.read(min(left, 8 << 20))
                    if not b:
                        self.close_connection = True
                        break
                    left -= len(b)
            except OSError:
                self.close_connection = True
            raise
        except BaseException:
            self.close_connection = True         # 意外出错：请求体可能没读完，这个连接不能再复用
            raise

    def _touch(self):
        self.backend.last_seen = time.time()
        self.backend.bye_at = None          # 页面刷新时会先发 bye 再重新连上，连上了就不算关闭

    # ---------------------------------------------------------------- GET
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(url.path)
        qs = urllib.parse.parse_qs(url.query)
        b = self.backend
        try:
            if not self._from_local():
                raise ApiError('只接受工具自己窗口发来的请求', 403)
            if path.startswith('/api/'):           # 图片、网页文件不核对口令：诊断（svdiag）自己也要读图片
                if not self._phone_ok():
                    raise ApiError('只接受工具自己窗口发来的请求', 403)
                self._touch()
                if path == '/api/ping':
                    return self._json({'app': APP_ID, 'version': VERSION, 'build': build_id(), 'code': code_id()})
                if path == '/api/state':
                    return self._json(b.state())
                if path == '/api/skins':
                    return self._json(b.skins_payload())
                if path == '/api/homes':
                    return self._json(b.homes_payload())
                if path == '/api/sleeve_list':
                    return self._json(b.sleeves_payload())
                if path == '/api/stage_list':
                    return self._json(b.stage_list())
                if path == '/api/stage_swap_list':
                    return self._json(b.stage_swap_list())
                if path == '/api/card_styles':
                    return self._json(b.card_styles_payload())
                if path == '/api/names':
                    return self._json(b.names_payload())
                if path == '/api/avatar_thumb':
                    nm = (qs.get('name') or [''])[0]
                    return self._send(200, b.avatar_thumb_bytes(nm), 'image/webp', {'Cache-Control': 'no-store'})
                if path == '/api/avatar_icon':
                    return self._send(200, b.avatar_icon_bytes((qs.get('kind') or [''])[0], (qs.get('id') or [''])[0]),
                                      'image/png', {'Cache-Control': 'max-age=86400'})
                if path == '/api/avatar':
                    return self._json(b.avatar_payload())

                if path == '/api/card_faces':
                    return self._json(b.card_faces_payload())
                if path == '/api/tracker':
                    return self._json(b.tracker())
                if path == '/api/cards':
                    return self._json(b.cards_payload())
                if path == '/api/log':
                    return self._json(b.logs_after(int((qs.get('after') or ['0'])[0] or 0)))
                if path == '/api/log/export':
                    txt = b.export_logs().encode('utf-8-sig')
                    fname = f'svwb-toolbox-log-{time.strftime("%Y%m%d-%H%M%S")}.txt'
                    return self._send(200, txt, 'text/plain; charset=utf-8', {
                        'Cache-Control': 'no-store',
                        'Content-Disposition': f'attachment; filename="{fname}"',
                    })
                if path == '/api/checkup':
                    return self._json(b.checkup())
                if path == '/api/checkup/export':
                    # 体检报告压缩包（2026-12-14）：电脑版浏览器下载；手机版走 POST /api/checkup/save 存到「下载」文件夹
                    data, fname, _res = b.checkup_zip()
                    return self._send(200, data, 'application/zip', {
                        'Cache-Control': 'no-store',
                        'Content-Disposition': f"attachment; filename=\"checkup.zip\"; filename*=UTF-8''{urllib.parse.quote(fname)}",
                    })
                if path == '/api/preview':
                    return self._json(b.preview((qs.get('target') or [''])[0], (qs.get('source') or [''])[0]))
                if path == '/api/profiles':
                    return self._json(b.profiles())
                if path == '/api/groups':
                    return self._json(b.apply_groups())
                if path == '/api/detect':
                    return self._json({'dirs': b.detect()})
                if path == '/api/classic':
                    return self._json(b.classic_payload())
                if path == '/api/classic/preview':
                    # 位置调整预览（2026-12-08）：?id=一代ID&kind=class|vs&x=&y=&s=，界面拖滑块时防抖请求
                    q1 = lambda k, d='': (qs.get(k) or [d])[0]
                    data = b.classic_preview(q1('id'), q1('kind'), {'x': q1('x', '0'), 'y': q1('y', '0'), 's': q1('s', '1')})
                    if data is None:
                        return self._send(404, b'', 'image/jpeg', {'Cache-Control': 'no-store'})
                    return self._send(200, data, 'image/jpeg', {'Cache-Control': 'max-age=3600'})
                if path == '/api/classic/adjust_geom':
                    # 位置调整预览图的几何信息（2026-12-14）：拖动像素 ↔ 调整值换算用
                    return self._json(b.classic_adjust_geom((qs.get('id') or [''])[0]))
                if path == '/api/classic/preview_low':
                    # 低画质对战开场静态图预览（2026-12-14）：?id=&x=&y=&s=[&size=像素][&fmt=png]，不给 size 的 png 是原尺寸原图
                    q1 = lambda k, d='': (qs.get(k) or [d])[0]
                    fmt = 'PNG' if q1('fmt').lower() == 'png' else 'JPEG'
                    try:
                        size = int(q1('size', '0')) or None
                    except ValueError:
                        size = None
                    if fmt == 'JPEG' and not size:
                        size = 400
                    data = b.classic_preview_low(q1('id'), {'x': q1('x', '0'), 'y': q1('y', '0'), 's': q1('s', '1')}, size, fmt)
                    ctype = 'image/png' if fmt == 'PNG' else 'image/jpeg'
                    if data is None:
                        return self._send(404, b'', ctype, {'Cache-Control': 'no-store'})
                    return self._send(200, data, ctype, {'Cache-Control': 'max-age=3600'})
                if path == '/api/mods':
                    return self._json(b.mods_payload())
                raise ApiError('未知接口', 404)
            m = re.fullmatch(r'/img/mod/(m_[A-Za-z0-9_-]+)', path)
            if m:
                p = thirdmod.thumb_path(b._mods_dir(), m.group(1))
                if not p:
                    return self._send(404, b'', 'image/webp', {'Cache-Control': 'no-cache'})
                with open(p, 'rb') as fp:
                    ctype = 'image/png' if p.endswith('.png') else 'image/webp'
                    return self._send(200, fp.read(), ctype, {'Cache-Control': 'max-age=86400'})
            m = re.fullmatch(r'/classic/([a-z]+)/(\d{1,10})\.webp', path)
            if m:
                data = b.classic_image(m.group(2), m.group(1))
                if data is None:
                    return self._send(404, b'', 'image/webp')
                return self._send(200, data, 'image/webp', {'Cache-Control': 'max-age=86400'})
            if path == '/title/custom.png':
                f = b.title_image_path()
                if not os.path.isfile(f):
                    return self._send(404, b'', 'image/png')
                with open(f, 'rb') as fp:
                    return self._send(200, fp.read(), 'image/png', {'Cache-Control': 'no-cache'})
            if path == '/bg':
                f, ctype = b.bg_file()
                if not f:
                    return self._send(404, b'', 'text/plain')
                with open(f, 'rb') as fp:
                    return self._send(200, fp.read(), ctype, {'Cache-Control': 'no-cache'})
            m = re.fullmatch(r'/img/stagesrc/([A-Za-z0-9_.-]+\.png)', path)
            if m:
                p = b.stage_file(m.group(1))
                if not p:
                    return self._send(404, b'', 'image/png', {'Cache-Control': 'no-cache'})
                with open(p, 'rb') as fp:
                    return self._send(200, fp.read(), 'image/png', {'Cache-Control': 'max-age=86400'})
            m = re.fullmatch(r'/img/customcard/([A-Za-z0-9_.-]+\.(?:png|jpg|jpeg|webp|bmp))', path)
            if m:
                p = b.custom_card_file(m.group(1))
                if not p:
                    return self._send(404, b'', 'image/png', {'Cache-Control': 'no-cache'})
                with open(p, 'rb') as fp:
                    return self._send(200, fp.read(), 'image/png', {'Cache-Control': 'max-age=86400'})
            m = re.fullmatch(r'/img/([a-z]+)/((?:c1_)?\d{1,10})(?:\.webp)?', path)
            if m:
                return self._image(m.group(1), m.group(2))
            return self._static(path)
        except ApiError as ex:
            self._json({'error': str(ex), **(ex.data or {})}, ex.status)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as ex:
            traceback.print_exc()
            try:
                self._json({'error': memuse.TOO_MUCH if isinstance(ex, MemoryError) else f'内部错误：{ex}'}, 500)
            except Exception:
                pass

    def _image(self, kind, sid):
        p = self.backend.image(kind, sid)
        if not p:
            return self._send(404, b'', 'image/webp', {'Cache-Control': 'max-age=60'})
        etag = '"' + os.path.basename(p) + '"'
        if self.headers.get('If-None-Match') == etag:
            self.send_response(304)
            self.send_header('ETag', etag)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        with open(p, 'rb') as fp:
            data = fp.read()
        ctype = 'image/png' if p.endswith('.png') else 'image/webp'      # 手机版的 Pillow 存不了 WebP，存的是 PNG
        self._send(200, data, ctype, {'Cache-Control': 'max-age=86400', 'ETag': etag})

    def _static(self, path):
        if path in ('', '/'):
            path = '/index.html'
        root = os.path.abspath(self.web_dir)
        full = os.path.abspath(os.path.join(root, path.lstrip('/').replace('/', os.sep)))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._send(404, '找不到页面'.encode('utf-8'), 'text/plain; charset=utf-8')
        ext = os.path.splitext(full)[1].lower()
        ctype = STATIC_TYPES.get(ext) or mimetypes.guess_type(full)[0] or 'application/octet-stream'
        with open(full, 'rb') as fp:
            data = fp.read()
        self._send(200, data, ctype, {'Cache-Control': 'no-cache'})

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        b = self.backend
        try:
            # 2026-12-15 安全修复：以前 JSON 接口不看来源，任何网页都能跨站发 text/plain 请求（不用预检）
            # 改方案、开始替换、还原、换目录、退出工具
            if (not self._from_local() or self.headers.get(self.API_HEADER) != '1'
                    or not self._phone_ok(strict=path == '/api/app_update/install_file')):
                self.close_connection = True     # 请求体没读，这个连接不能再复用
                raise ApiError('只接受工具自己窗口发来的请求', 403)
            self._touch()
            if path == '/api/bye':
                b.bye_at = time.time()
                return self._json({'ok': True})
            if path == '/api/app_update/install_file':          # 请求体是更新包 zip 本身，不是 JSON
                name = urllib.parse.unquote(self.headers.get('X-File-Name') or '')[:200]
                return self._json(b.install_patch_file(self._upload(), os.path.basename(name.replace('\\', '/'))))
            if path == '/api/classic/upload':                   # 请求体是拖进来的 .svpack 本身（2026-12-11）
                return self._json(self._classic_upload())
            if path == '/api/mods/upload':                      # 请求体是 Mod 压缩包本身（2026-12-20）
                return self._json(self._classic_upload(b.receive_mod_upload))
            body = self._body(self.MOD_JSON_MAX if path == '/api/mods/import' else None)
            if path == '/api/dir':
                return self._json(b.choose_dir(body.get('path', '')))
            if path == '/api/browse':
                return self._json(b.browse_dir())
            if path == '/api/plan':
                return self._json(b.set_plan(body.get('plan')))
            if path == '/api/fps':
                return self._json(b.set_fps(bool(body.get('on'))))
            if path == '/api/intl_key':
                return self._json(b.capture_intl_key())
            if path == '/api/launch':
                return self._json(b.launch_game())
            if path == '/api/tracker/open':
                return self._json(b.tracker_open())
            if path == '/api/tracker/deck':
                return self._json(b.tracker_deck(body.get('key', '')))
            if path == '/api/tracker/stop':
                return self._json(b.tracker_stop())
            if path == '/api/tracker/win':
                return self._json(b.tracker_win(body))
            if path == '/api/tracker/install':
                return self._json(b.tracker_install(bool(body.get('on'))))
            if path == '/api/options':
                return self._json(b.set_options(body))
            if path == '/api/bg':
                return self._json(b.set_background(body))
            if path == '/api/title':
                return self._json(b.set_title(body))
            if path == '/api/title/image':
                return self._json(b.set_title_image(body))
            if path == '/api/server':
                return self._json(b.switch_server(body.get('kind')))
            if path == '/api/profiles':
                return self._json(b.profile_action(body))
            if path == '/api/classic/import':
                return self._json(b.import_classic(None))          # 路径只来自系统对话框（2026-12-15 安全修复）
            if path == '/api/classic/upload_check':
                return self._json(b.classic_upload_check(body.get('name') or '', body.get('size')))
            if path == '/api/classic/remove_patch':
                return self._json(b.remove_classic_patch(body.get('path')))
            if path == '/api/classic/plan':
                return self._json(b.set_classic(body.get('pairs')))
            if path == '/api/classic/adjust':
                return self._json(b.set_classic_adjust(body.get('id'), body.get('adjust') or {}))
            if path == '/api/swap_evo':
                return self._json(b.set_swap_evo(body.get('target'), bool(body.get('on'))))
            if path == '/api/classic/frames':
                return self._json(b.set_classic_frames(body.get('on')))
            if path == '/api/home_swaps':
                return self._json(b.set_home_swaps(body.get('pairs')))
            if path == '/api/sleeves':
                return self._json(b.set_sleeves(body.get('pairs')))
            if path == '/api/sleeve1/import':
                return self._json(b.import_sleeve1(None))          # 路径只来自系统对话框（2026-12-15 安全修复）
            if path == '/api/card_faces':
                return self._json(b.set_card_faces(body.get('pairs')))
            if path == '/api/custom_cards':
                return self._json(b.set_custom_cards(body))
            if path == '/api/stages':
                return self._json(b.set_stages(body))
            if path == '/api/stage_swap':
                return self._json(b.set_stage_swap(body))
            if path == '/api/mods/import':
                # 路径只来自系统对话框，或界面上传的压缩包数据（2026-12-15 安全修复：不收请求体里的路径）
                return self._json(b.import_mod({k: v for k, v in body.items() if k != 'path'}))
            if path == '/api/mods/plan':
                return self._json(b.set_mods_plan(body.get('items')))
            if path == '/api/mods/act':
                return self._json(b.mod_action(body))
            if path == '/api/xstyles_download':
                return self._json(b.download_xstyles())
            if path == '/api/card_style':
                return self._json(b.set_card_style(body.get('styles'), body.get('keepVoice'), body.get('voice'),
                                                   body.get('goldCards')))
            if path == '/api/names':
                return self._json(b.set_names(body.get('names')))
            if path == '/api/avatar':
                return self._json(b.set_avatar(body.get('list')))
            if path == '/api/card_art':
                return self._json(b.set_card_art(body.get('ids'), body.get('quiet')))
            if path == '/api/card_setfx':
                return self._json(b.set_card_setfx(body.get('ids')))
            if path == '/api/foil_scenes':
                return self._json(b.set_foil_scenes(body.get('scenes')))
            if path == '/api/apply':
                return self._json(b.apply(body.get('groups'), full=bool(body.get('full'))))
            if path == '/api/apply/cancel':
                return self._json(b.cancel_apply())
            if path == '/api/upgrade_notice/ack':
                return self._json(b.ack_upgrade_notice())
            if path == '/api/revert':
                return self._json(b.revert(clear_plan=body.get('clearPlan', True)))
            if path == '/api/when_closed':
                return self._json(b.when_closed(body.get('action'), body.get('kind'), body.get('groups'),
                                                body.get('clearPlan', True), bool(body.get('full'))))
            if path == '/api/check':
                return self._json(b.check())
            if path == '/api/app_update':
                return self._json(b.check_app_update())
            if path == '/api/restart_replaced':
                return self._json(b.restart_replaced())
            if path == '/api/app_update/install':
                return self._json(b.install_update())
            if path == '/api/whats_new/ack':
                return self._json(b.ack_whats_new())
            if path == '/api/diag':
                return self._json(b.diag_report())
            if path == '/api/checkup/save':
                return self._json(b.checkup_save())
            if path == '/api/restore_meta':
                return self._json(b.restore_meta())
            if path == '/api/restore_foreign':
                return self._json(b.restore_foreign())
            if path == '/api/foreign_mods':
                return self._json(b.foreign_mods())
            if path == '/api/foreign_mods/export':
                return self._json(b.export_foreign_mod(body))
            if path == '/api/import_elsewhere':
                return self._json(b.import_elsewhere())
            if path == '/api/open':
                return self._json(b.open_path(body.get('what')))
            if path == '/api/quit':
                b.quit_event.set()
                return self._json({'ok': True})
            raise ApiError('未知接口', 404)
        except ApiError as ex:
            self._json({'error': str(ex), **(ex.data or {})}, ex.status)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as ex:
            traceback.print_exc()
            try:
                self._json({'error': memuse.TOO_MUCH if isinstance(ex, MemoryError) else f'内部错误：{ex}'}, 500)
            except Exception:
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # 页面刷新/关闭时浏览器会直接掐断正在处理的请求（10053/10054），
        # 这是正常现象，别把 traceback 写进日志刷屏（2026-12-03 用户报每次替换都有一堆）。
        ex = sys.exc_info()[1]
        if isinstance(ex, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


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
        pass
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
    浏览数据」盖住界面（2026-12-18 用户：「这个能不能彻底移除」；逐项试过，关掉这一项就不登录也不弹）。
    --disable-sync：以前已经被自动登录过的配置也不再同步书签、密码。都只对工具自己的窗口生效。"""
    args = [exe, f'--app={url}', f'--user-data-dir={os.path.join(data_dir, "window")}', '--no-first-run', '--no-default-browser-check',
            '--disable-features=Translate,msEdgeSidebarV2,msHubApps,msImplicitSignin', '--disable-sync', '--disable-background-mode',
            f'--window-size={size[0]},{size[1]}']
    return subprocess.Popen(args, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def open_window(url, data_dir, theme='dark', log=None):
    """开主窗口：先用自己的无标题栏窗口（webwin），开不了就用 Edge/Chrome 的应用模式，都没有就用默认浏览器。返回窗口、进程或 None。"""
    w = webwin.open_window(url, data_dir, theme, log)
    if w:
        return w
    exe = find_browser()
    if exe:
        try:
            return start_browser(exe, url, data_dir, (1400, 900))
        except OSError:
            pass
    import webbrowser
    webbrowser.open(url)
    return None


def close_window(proc):
    """关掉 open_window 开的浏览器窗口（连同它的子进程）。

    不关的话：后台退出（关程序、更新、被新实例接管）以后那个窗口还留着，
    页面只会反复显示“与工具后台的连接中断 / 已重新连接到后台”，像出了故障一样。
    """
    if proc is None:
        return
    if isinstance(proc, webwin.Window):
        proc.close()
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return
    try:
        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
        return
    except Exception:
        pass
    try:
        proc.terminate()
    except OSError:
        pass


def build_id():
    """这一份程序的标识：版本号、正在跑的代码的构建号、exe 的大小和修改时间。同版本号重新打包也能区分。
    2026-12-19 修：exe 的大小和时间用启动时记下的。原来每次现读文件，exe 在工具开着时被换掉以后，旧后台报出来的
    是新文件的标识：再打开新 exe 会以为后台已经是新版，窗口连到旧后台、显示旧页面。"""
    stamp = f'-{_EXE_STAMP[0]}-{int(_EXE_STAMP[1])}' if _EXE_STAMP else ''
    return f'{VERSION}-{code_id()}{stamp}'


def code_id():
    """正在跑的代码的构建号（装了更新包就是更新包的）。"""
    return str(hotpatch.running_key()[1])


def _ping_info(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/ping', timeout=1.5) as r:
            d = json.loads(r.read().decode('utf-8'))
            return d if d.get('app') == APP_ID else None
    except Exception:
        return None


def _ping(port):
    return _ping_info(port) is not None


def _replace_old_instance(port):
    """已经开着的是另一份程序（比如 exe 换成了新打包的、旧的还在后台）：没在替换的话让它退出，返回 True 由这份接手。
    旧的正在替换/还原就不打断，返回 False（照旧只开个窗口连过去）。"""
    info = _ping_info(port)
    # 2.6.6 及更早的后台没有 code，报的 build 又可能是换过以后的 exe 的（见 build_id）：没有 code 就当成旧的
    if not info or ('code' in info and info.get('build') == build_id()):
        return False
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/state', timeout=3) as r:
            if json.loads(r.read().decode('utf-8')).get('task'):
                return False
        req = urllib.request.Request(f'http://127.0.0.1:{port}/api/quit', data=b'{}', method='POST',
                                     headers={'Content-Type': 'application/json', Handler.API_HEADER: '1'})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        return False
    for _ in range(40):                   # 等旧的让出端口
        time.sleep(0.25)
        if not _ping(port):
            return True
    return False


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


def _alt_tmp_dir(need_gb=2.0):
    """临时目录所在盘空间不够时换一个：优先 exe 所在盘，其次剩余空间最多的本地盘。返回可写的目录或 None。"""
    import shutil
    import string
    import tempfile
    cur = os.path.splitdrive(os.path.abspath(tempfile.gettempdir()))[0].upper()
    cands = [os.path.join(app_dir(), 'svtoolbox_tmp')]
    drives = []
    for c in string.ascii_uppercase[2:]:
        root = c + ':' + os.sep
        try:
            drives.append((shutil.disk_usage(root).free, root))
        except OSError:
            pass
    cands += [os.path.join(r, 'svtoolbox_tmp') for _f, r in sorted(drives, reverse=True)]
    for d in cands:
        if os.path.splitdrive(d)[0].upper() == cur:
            continue
        free = _free_gb(os.path.splitdrive(d)[0] + os.sep)
        if free is None or free < need_gb:
            continue
        try:
            os.makedirs(d, exist_ok=True)
            if _writable(d):
                return d
        except OSError:
            pass
    return None


def relaunch_with_alt_tmp(argv=None):
    """单文件 exe 每次启动都把组件解压到临时目录（默认在 C 盘）。C 盘满了会解压不全，之后替换时一堆
    「No module named 'etcpak._etcpak_none'」/「xxhash._xxhash」（2026-12-04 两位用户的日志，85 项全部失败）。
    这里在启动最早检查：组件加载不了、或临时目录所在盘不到 1 GB，就把 TMP/TEMP 指到别的盘（exe 所在盘优先）
    重新启动自己，新进程会解压到那里。只重启一次（SVWB_ALT_TMP 标记），换不了就照常启动，由界面顶部提示。
    返回 True 表示已经启动了新进程、本进程应直接退出。"""
    if not getattr(sys, 'frozen', False) or os.name != 'nt' or os.environ.get('SVWB_ALT_TMP'):
        return False
    import tempfile
    free = _free_gb(tempfile.gettempdir())
    try:
        bad = check_components()
    except Exception as ex:
        bad = [repr(ex)]
    if not bad and (free is None or free >= 1.0):
        return False
    alt = _alt_tmp_dir()
    if not alt:
        return False
    env = clean_env()                             # 已带 PYINSTALLER_RESET_ENVIRONMENT=1：新进程重新解压
    env['TMP'] = env['TEMP'] = alt
    env['SVWB_ALT_TMP'] = alt
    try:
        subprocess.Popen([sys.executable] + list(sys.argv[1:] if argv is None else argv), env=env,
                         cwd=os.path.dirname(sys.executable), close_fds=True,
                         creationflags=0x00000008 | 0x00000200)
        return True
    except OSError:
        return False


def log_hotpatch(backend):
    """服务起来了：清掉热更新的启动计数，日志里说明用的是哪份代码（电脑版、手机版共用）。"""
    try:
        from . import hotpatch
        hotpatch.boot_ok()
        if hotpatch.active_version():
            backend.log(f'代码来自热更新包 v{hotpatch.active_version()}'
                        f'（安装包自带 v{os.environ.get("SVWB_BUILTIN_VERSION") or "?"}）', 'debug')
        bad = hotpatch.last_disabled()
        if bad:
            backend.log(f'热更新包 v{bad.get("version")} 没能正常运行（{bad.get("disabled")}），已改用安装包自带的版本。'
                        '可以重新检查更新，或下载完整安装包', 'warn')
    except Exception as ex:
        backend.log(f'热更新状态检查失败：{ex!r}', 'debug')


def cleanup_old_exe():
    """删掉自动更新留下的旧版本（xxx.exe.old）和没下完的文件。旧进程可能还没完全退出，多试几次。"""
    exe = sys.executable
    folder, name = os.path.split(exe)
    for _ in range(40):
        left = 0
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for n in names:
            if n.startswith(name + '.old') or n == name + '.download':
                try:
                    os.remove(os.path.join(folder, n))
                except OSError:
                    left += 1
        if not left:
            return
        time.sleep(1.5)


def cleanup_stale_mei(min_age=600):
    """删掉以前留下的 exe 临时解压目录（_MEIxxxx，每个 150 MB 左右）。单文件 exe 每次启动都解压到临时目录、退出时自己删；
    进程被强行结束（任务管理器、关机、更新时旧版没退干净）就会留下来，越积越多（2026-12-13 在用户电脑上找到两个 12-09 的，350 MB）。
    只动里面有本工具文件、10 分钟没改过、不是自己这次的目录；先改名试探——里面有文件被别的进程占着（另一个工具还开着）
    Windows 不让改名，就跳过。返回删掉的个数。"""
    import glob
    import shutil
    import tempfile
    mine = os.path.normcase(os.path.abspath(getattr(sys, '_MEIPASS', '') or ''))
    gone = 0
    for d in glob.glob(os.path.join(tempfile.gettempdir(), '_MEI*')):
        try:
            if (not os.path.isdir(d) or os.path.normcase(os.path.abspath(d)) == mine
                    or not os.path.isdir(os.path.join(d, 'svwb_skinswap'))
                    or time.time() - os.path.getmtime(d) < min_age):
                continue
            tmp = d + '.svwb_del'
            os.rename(d, tmp)                  # 有文件被占用会失败 → 别的实例还在用，不动
        except OSError:
            continue
        shutil.rmtree(tmp, ignore_errors=True)
        gone += 1
    return gone


def selftest(args):
    """不开窗口：载入游戏、读皮肤列表、导出一张图并记录完整报错，用于排查打包/环境问题。"""
    data_dir = args.data_dir or pick_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    out = os.path.join(data_dir, 'selftest.txt')
    lines = [f'{APP_NAME} v{VERSION} 自检 {time.strftime("%Y-%m-%d %H:%M:%S")}', f'frozen={getattr(sys, "frozen", False)}',
             f'python={sys.version}']
    try:
        from . import xxforge, wwvorbis, classic as _classic
        pk_chk = Backend(data_dir)._classic_pack()
        emb_idle = bool(pk_chk and pk_chk.meta.get('idle'))
        lines.append(f'xxclaw={"有" if xxforge._claw_dll() else "没有"} wb_fx={"有" if _classic._wb_fx_zip() else "没有"} '
                     f'vorbis={"有" if wwvorbis.available() else "没有"} classic_bg={"有" if _classic._classic_bg_zip() else "没有"} classic_pfx={"有" if _classic._classic_pfx_zip() else "没有"} '
                     f'classic_idle={"有(内嵌)" if emb_idle else "有" if _classic._classic_idle_zip() else "没有"}')
    except Exception as ex:
        lines.append(f'xxclaw/wb_fx 检查失败：{ex!r}')
    try:
        game = args.game or Backend(data_dir)._load_cfg().get('game_dir') or (detect_game_dirs() or [''])[0]
        lines.append(f'game={game}')
        sw = SkinSwapper(game, data_dir)
        skins = sw.catalogue()
        lines.append(f'skins={len(skins)}')
        sid = next(s['id'] for s in skins if s['downloaded'])
        from PIL import features
        lines.append(f'webp={features.check("webp")}')
        from .core import IMAGE_KINDS
        rows = sw._orig_rows()
        tpl, _ = IMAGE_KINDS['thumb'][0]
        row = rows[tpl.format(id=sid)]
        import UnityPy
        env = UnityPy.load(sw._read_row_file(row))
        for obj in env.objects:
            if obj.type.name == 'Texture2D':
                tex = obj.read()
                lines.append(f'texture={tex.m_Name} {tex.m_Width}x{tex.m_Height} fmt={tex.m_TextureFormat}')
                img = tex.image
                lines.append(f'decoded={img.size} {img.mode}')
                p = os.path.join(data_dir, 'selftest.webp')
                img.save(p, 'WEBP')
                lines.append(f'saved={p}')
                break
        # Spine 骨骼解析（嘴部修正要用）
        from . import spine
        from .core import _split_textasset
        for s in skins:
            row = rows.get(f'Prefabs/LeaderSkin/class_{s["id"]}')
            if not s['downloaded'] or not row:
                continue
            env = UnityPy.load(sw._read_row_file(row))
            for obj in env.objects:
                if obj.type.name == 'TextAsset':
                    name, script, _ = _split_textasset(obj.get_raw_data())
                    if name == f'class_{s["id"]}.skel':
                        sk = spine.Skel(script)
                        lines.append(f'spine={name} {sk.version} skins={sk.skin_names()} anims={len(sk.animations)}')
            break
        # 一代主战者：语音解码（HCA，要 numpy）和骨骼转换（Spine 3.8 → 4.2）
        try:
            import numpy
            from . import classic as _classic, hca as _hca
            lines.append(f'numpy={numpy.__version__}')
            pk = Backend(data_dir)._classic_pack()
            if pk and pk.leaders:
                L = next(iter(pk.leaders.values()))
                sr, pcm = _hca.decode_acb(pk.read(next(iter(L['voices'].values()))), _hca.SHADOWVERSE_KEY)
                sk = _classic.build_skeleton(json.loads(pk.read(L['files']['skel']).decode('utf-8-sig')),
                                             (L.get('frame') or {}).get('head'), 'class', ['00_idle'])
                lines.append(f'classic={len(pk.leaders)} 个；语音 {sr}Hz {len(pcm) / sr:.1f}s；骨骼 {len(sk["bones"])} 根')
            else:
                lines.append('classic=没有导入数据包')
        except Exception as ex:
            lines.append(f'classic 失败：{ex!r}')
        # 模型自带的进化时间轴/特效并进模型主文件：导演组件要能在文件内找到时间轴
        from .core import model_bound
        from .texfit import merge_cabs
        deps = sw._deps()
        for s in skins:
            bound, mb = model_bound(rows, deps, s['id'])
            if not s['downloaded'] or not bound or not all(sw._file_ok(rows[d]) for d in bound):
                continue
            t0 = time.time()
            merged = merge_cabs(sw._read_row_file(rows[mb]), [sw._read_row_file(rows[d]) for d in sorted(bound)])
            env = UnityPy.load(merged)
            linked, preload = [], set()
            for obj in env.objects:
                if obj.type.name == 'PlayableDirector':
                    pa = obj.read_typetree()['m_PlayableAsset']
                    linked.append(pa['m_FileID'] == 0 and pa['m_PathID'] in obj.assets_file.objects)
                elif obj.type.name == 'AssetBundle':
                    preload = {p['m_PathID'] for p in obj.read_typetree()['m_PreloadTable'] if p['m_FileID'] == 0}
            unlisted = sum(1 for o in env.objects if o.type.name != 'AssetBundle' and o.path_id not in preload)
            lines.append(f'merge={mb} +{len(bound)} directors={len(linked)} linked={all(linked) and bool(linked)} '
                         f'unlisted={unlisted} {time.time() - t0:.1f}s')
            break
        # 卡面异画：改主数据后放得下，普通卡指向异画资源
        from .core import MASTER_NAME, MasterMemory, fit_size
        cards = sw.card_art_list()
        if cards:
            mrow = rows[MASTER_NAME]
            sw.card_art = [cards[0]['id']]
            mout, _, n_card = sw._rewrite_master(sw._read_orig(mrow), [])
            sw.card_art = []
            cm = {r[0]: r for r in MasterMemory(mout).table('CardMaster')}
            patch = sw._code_patch()
            sts = patch.status(sw.data_dir)
            mp = {r[0]: r[1] for r in MasterMemory(mout).table('StarterCardIdMapper')}
            lines.append(f'cardart={len(cards)} first={cards[0]["id"]} foil={cm[cards[0]["id"]][5]} '
                         f'map={mp.get(cards[0]["id"])} fits={fit_size("master", mout, mrow["l"]) is not None} '
                         f'code={[s["state"] for s in sts]} homecode={[s["home"] for s in sts]}')
        try:
            st = (fps_intl if sw.is_intl() else fps).status(game)
            copies = [c['state'] for c in st.get('copies') or []]
            lines.append(f'fps={st["state"]} ver={st["version"]} copies={copies}')
        except Exception as ex:
            lines.append(f'fps=error {ex}')
        # 视频重编码：游戏里找一个 USM，解码几帧再编码成 VP9
        from . import usm
        import av
        from av.video.frame import PictureType
        lines.append(f'av={av.__version__}')
        for n, r in sorted(rows.items()):
            if n.endswith('.usm') and '/Low/BattleDungeon/' in n:
                try:
                    ch = usm.parse(sw._read_row_file(r))
                except Exception:
                    continue
                ht = usm.UtfTable(usm._section(ch, b'@SFV', 1, b'VIDEO_HDRINFO').body)
                info = {c[0]: ht.get(c[0]) for c in ht.cols}
                cc = av.CodecContext.create('libvpx-vp9', 'w')
                cc.width, cc.height, cc.pix_fmt = info[b'width'], info[b'height'], 'yuv420p'
                from fractions import Fraction
                cc.time_base = Fraction(1, 30)
                got = 0
                for i, f in enumerate(usm._decode_frames(ch, info)):
                    if i >= 3:
                        break
                    f.pts, f.pict_type = i, PictureType.NONE
                    got += len(cc.encode(f))
                got += len(cc.encode(None))
                lines.append(f'usm={n} codec={info[b"mpeg_codec"]} {info[b"width"]}x{info[b"height"]} vp9_packets={got}')
                break
        # 多进程 BC7 编码：结果必须和单进程逐字节一致
        from . import texfit
        from UnityPy.export.Texture2DConverter import image_to_texture2d
        from PIL import Image
        probe = Image.frombytes('RGBA', (2048, 2048), bytes((i * 37) & 0xFF for i in range(2048 * 2048 * 4)))
        t0 = time.time()
        par = texfit.encode_image(probe, 25)
        t1 = time.time()
        single, _ = image_to_texture2d(probe, 25)
        texfit.shutdown_pool()
        lines.append(f'bc7_parallel={"identical" if par == single else "MISMATCH"} {t1 - t0:.1f}s')
        lines.append('OK')
    except Exception:
        lines.append(traceback.format_exc())
    with open(out, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(lines) + '\n')


def _safe_stdio():
    """控制台/管道的编码不一定能写简体中文（繁体系统是 cp950、日文系统是 cp932）：print 一个简体字就抛
    UnicodeEncodeError，把正在做的替换整个打断（2026-12-06 繁体 Windows 用户替换一代主战者失败）。
    写不进去的字改成转义（\\uXXXX），永远不因为打日志出错。"""
    for name in ('stdout', 'stderr'):
        s = getattr(sys, name, None)
        if s is None:
            continue
        try:
            s.reconfigure(errors='backslashreplace')
        except Exception:
            pass


def main(argv=None):
    _safe_stdio()
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument('--game', help='影之诗安装目录')
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('--web-dir')
    ap.add_argument('--data-dir')
    ap.add_argument('--demo', action='store_true')
    ap.add_argument('--no-browser', action='store_true')
    ap.add_argument('--selftest', action='store_true', help='自检：读取皮肤并导出图片，结果写入 data/selftest.txt')
    args, _unknown = ap.parse_known_args(argv)     # 不认识的参数忽略（自动更新时新旧版本互相启动）
    if args.selftest:
        hotpatch.boot_ok()
        return selftest(args)
    if relaunch_with_alt_tmp(argv):
        hotpatch.boot_ok()                        # 代码能跑到这里就不算「没能启动」，别占次数
        return                                    # 已换到空间够的盘重新启动
    restarted = os.environ.pop('SVWB_RESTARTED', '') == '1'      # 自动更新后由旧版本启动
    os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT', None)
    if getattr(sys, 'frozen', False):
        threading.Thread(target=cleanup_old_exe, daemon=True).start()
        threading.Thread(target=cleanup_stale_mei, daemon=True).start()     # 以前残留的临时解压目录（2026-12-13）

    data_dir = args.data_dir or pick_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    web_dir = args.web_dir or os.path.join(resource_dir(), 'web')
    if sys.stdout is None or sys.stderr is None:
        # 无控制台的 exe：把输出写进日志文件，方便排查
        try:
            fp = open(os.path.join(data_dir, 'app.log'), 'a', encoding='utf-8', buffering=1)
            fp.write(f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} 启动 =====\n')
            sys.stdout = sys.stdout or fp
            sys.stderr = sys.stderr or fp
        except OSError:
            pass
        _safe_stdio()

    port = args.port or PREFERRED_PORT
    # 后台自动化（--no-browser，脚本/自检用）不许抢正在用的窗口实例：端口被占就另开一个端口，
    # 否则每跑一次脚本都会把用户开着的工具箱后台踢掉（窗口里就会不停弹“连接中断 / 已重新连接”）。
    if (not args.port and not args.no_browser and _ping(port)
            and not _replace_old_instance(port)):
        # 已经开着一个（同一份程序，或旧的正在替换中）：直接再打开一个窗口
        # 2026-12-19 审查复现：这里不清启动计数的话，工具开着时再双击两次 exe，下次打开更新包就被当成「没能正常启动」停用
        hotpatch.boot_ok()
        if not webwin.focus_existing(port):       # 窗口还开着就叫到前面，不再多开一个
            open_window(f'http://127.0.0.1:{port}/', data_dir)
        return
    httpd = None
    for attempt in range(20 if restarted else 1):        # 刚更新完：旧版本可能还没让出端口，等一会儿
        try:
            httpd = Server(('127.0.0.1', port), Handler)
            break
        except OSError:
            if restarted and attempt < 19:
                time.sleep(0.5)
            elif args.port and not restarted:
                raise
    if httpd is None:
        httpd = Server(('127.0.0.1', 0), Handler)
    port = httpd.server_address[1]
    memuse.cap_process()
    backend = Backend(data_dir, demo=args.demo)
    backend.httpd, backend.port = httpd, port
    Handler.backend = backend
    Handler.web_dir = web_dir
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{port}/'
    backend.log(f'{APP_NAME} v{VERSION} 已启动' + ('（演示模式：不会写入游戏文件）' if args.demo else ''), 'info')
    log_hotpatch(backend)
    if os.environ.get('SVWB_ALT_TMP'):
        backend.log(f'C 盘空间不够或组件没解压完整，这次把临时文件放到了 {os.environ["SVWB_ALT_TMP"]}（自动选的空间够的盘）', 'warn')

    # 载入游戏目录：命令行 > 上次使用 > 自动检测
    try:
        if args.game:
            backend.set_game_dir(args.game, auto_check=True)
        elif backend.cfg.get('game_dir') and find_persistent(backend.cfg['game_dir']):
            backend.set_game_dir(backend.cfg['game_dir'], auto_check=True)
        else:
            dirs = detect_game_dirs()
            if len(dirs) == 1:
                backend.log('自动检测到游戏目录：' + dirs[0], 'ok')
                backend.set_game_dir(dirs[0], auto_check=True, quiet=True)
            elif dirs:
                # 多个目录时先看游戏最近一次实际运行的是哪一份（游戏日志里记着），是其中之一就直接用它
                played = next((d for _t, d, _k in played_game_dirs() if any(same_dir(d, x) for x in dirs)), None)
                if played:
                    backend.log(f'检测到多个影之诗目录，按游戏最近一次实际运行的那份选了：{played}', 'ok')
                    backend.set_game_dir(played, auto_check=True, quiet=True)
                else:
                    backend.log('检测到多个影之诗目录，请在界面里选择要用的那个', 'info')
            else:
                backend.log('请先选择影之诗的安装目录', 'info')
    except Exception as ex:
        backend.game_error = str(ex)
        backend.log(str(ex), 'error')

    if args.no_browser:
        print(url, flush=True)
        backend.quit_event.wait()
    else:
        proc, t0 = None, time.time()
        if restarted and not webwin.runtime_dll():
            # 自动更新后：原来的窗口还开着的话会自己连上来并刷新，不用再开一个（用自己的窗口时直接开新的，旧的在下面关掉）
            while time.time() - t0 < 8 and backend.last_seen <= t0 and not backend.quit_event.is_set():
                time.sleep(0.25)
        if not (restarted and backend.last_seen > t0) or webwin.runtime_dll():
            proc = open_window(url, data_dir, (backend.cfg.get('ui') or {}).get('theme') or 'dark', lambda t: backend.log(t, 'info'))
            backend.win_proc = proc
            if isinstance(proc, webwin.Window):
                webwin.close_edge_windows()          # 旧版留下的 Edge 窗口
        started = time.time()
        while not backend.quit_event.wait(1.0):
            idle = time.time() - backend.last_seen
            if time.time() - started < 20:
                continue                      # 给窗口启动/握手留时间
            if backend.task:
                continue                      # 正在替换时不退出
            if isinstance(proc, webwin.Window) and proc.poll() is not None and not backend.bye_at:
                backend.bye_at = time.time()  # 自己的窗口关没关是准的；记牌器小窗还开着的话心跳照旧，不会退出
            # 窗口是不是还开着，以页面心跳为准，不看那个浏览器进程：
            # Edge/Chrome 用 --app 打开时会把手上的活交给已经存在的浏览器进程，
            # 我们 spawn 的进程马上退出，proc.poll() 却会在窗口好好开着时报“已退出”。
            # 旧逻辑据此 10 秒没心跳就自杀，用户最小化/切走一会儿后台就没了
            # （2026-12-03 01:33 用户：替换完窗口还在，但工具提示连不上后台）。
            bye_idle = 15
            live_idle = 600        # 页面被 Edge 压到后台时轮询会被降频，阈值放宽到 10 分钟
            if backend.bye_at and idle > bye_idle:
                backend.log(f'后台退出：页面已关闭（{idle:.0f}s 没有心跳）', 'info')
                break
            if idle > live_idle:
                backend.log(f'后台退出：{idle:.0f}s 没有心跳'
                            + ('（默认浏览器模式）' if proc is None else ''), 'info')
                break
    backend.quit_event.set()
    if backend.sw and not backend.demo:
        backend.sw.stop_classic_bg(wait=5)          # 后台生成的子进程一起收掉，别拖着不退出
    # 退出前把自己开的窗口关掉，别让窗口留下来一直弹“连接中断”
    close_window(getattr(backend, 'win_proc', None))
    trackerwin.close()
    httpd.shutdown()


if __name__ == '__main__':
    main()
