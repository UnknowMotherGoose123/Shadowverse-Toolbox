"""游戏启动逻辑：国服直启主程序（跳过启动器，失败自动回退）与国际服（Steam / Epic / 直启）。

国服 MuMu 合作版（MuMu模拟器x影之诗高清版）机制（已核实主程序与 Presentation.bytes）：
  1. 平时主程序被合作版启动器改名为 `MuMu模拟器x影之诗高清版.o`，且前 256 字节按 `Shadowverse` 循环异或。
  2. 游戏启动时 `Wizard2.Presentation.BootSystem.ValidateLaunchArguments` 仅做本地命令行检查：
     要求命令行含 `Shadowverse_<版本>_<当天yyyyMMdd的MD5>`（32 位十六进制，不区分大小写）。
  3. 本模块按与官方启动器完全一致的流程直启主程序：
     改名/还原为 `.exe` → 解密前 256 字节 → 带参数拉起进程 → 2 秒后改回 `.o` → 游戏退出后重新加密前 256 字节。
     即使工具提前关闭，官方启动器自带 `RepairEncryptionState`，下次打开也能自动兼容。

国际服（ShadowverseWB）：
  - Epic 版：读取 `ProgramData\\Epic\\EpicGamesLauncher\\Data\\Manifests\\*.item` 匹配安装目录，
    通过 `com.epicgames.launcher://apps/...?...&silent=true` 静默启动（注入 Epic 登录凭据）。
  - Steam 版：路径位于 `steamapps` 或检测到 Steam 时，通过 `steam://rungameid/2584990` 启动。
  - 其余情况或协议不可用时直接启动 `ShadowverseWB.exe`。
"""
import glob
import hashlib
import json
import os
import subprocess
import threading
import time
from . import errlog
from .server_base import LAUNCHER_VER, clean_env, find_launcher, game_kind, launcher_token

CN_XOR_KEY = b'Shadowverse'
CN_XOR_LEN = 256
CN_GAME_VER = '1.0.3'
CN_EXE_STEM = 'MuMu模拟器x影之诗高清版'
INTL_EXE = 'ShadowverseWB.exe'
STEAM_APP_ID = '2584990'

_DETACHED = 0x00000008 | 0x00000200    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
_CN_EXE_LOCK = threading.Lock()


class LaunchError(RuntimeError):
    pass


# ------------------------------------------------------------------ 通用辅助
def _norm(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _ancestors(path, depth=3):
    """返回 path 本身及最多 depth 级父目录（去重，仅保留存在的目录）。"""
    if not path:
        return []
    cur = os.path.abspath(path)
    if os.path.isfile(cur):
        cur = os.path.dirname(cur)
    out, seen = [], set()
    for _ in range(depth + 1):
        if not cur or not os.path.isdir(cur):
            break
        key = _norm(cur)
        if key in seen:
            break
        seen.add(key)
        out.append(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return out


def xor_header_bytes(data, key=CN_XOR_KEY, length=CN_XOR_LEN):
    """对前 length 字节按 key 循环异或，返回新的 bytearray。"""
    buf = bytearray(data)
    n = min(length, len(buf))
    klen = len(key)
    for i in range(n):
        buf[i] ^= key[i % klen]
    return buf


def _is_pe_header(buf, file_read_pe=None):
    """判断 buf（至少 64 字节）是否是合法的 PE 头（MZ + e_lfanew 指向 PE\\0\\0）。"""
    if len(buf) < 0x40 or buf[:2] != b'MZ':
        return False
    pe_off = int.from_bytes(buf[0x3C:0x40], 'little')
    if pe_off < 0x40 or pe_off > 0x1000:
        return False
    if pe_off + 4 <= len(buf):
        return buf[pe_off:pe_off + 4] == b'PE\0\0'
    if file_read_pe is not None:
        return file_read_pe(pe_off) == b'PE\0\0'
    return False


def cn_header_state(path):
    """检测国服主程序文件头状态：'plain'（明文 PE）/ 'encrypted'（官方 XOR 加密）/ 'unknown'。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(0x400)

            def _read_pe(off):
                f.seek(off)
                return f.read(4)

            if len(head) < CN_XOR_LEN:
                return 'unknown'
            if _is_pe_header(head, _read_pe):
                return 'plain'
            dec = xor_header_bytes(head)
            if _is_pe_header(dec, _read_pe):
                return 'encrypted'
    except OSError:
        return 'unknown'
    return 'unknown'


def _xor_file_head_inplace(path):
    """原地异或文件前 CN_XOR_LEN 字节（加密/解密互逆）。"""
    with open(path, 'r+b') as f:
        head = f.read(CN_XOR_LEN)
        if len(head) < CN_XOR_LEN:
            raise LaunchError('游戏主程序文件不完整')
        f.seek(0)
        f.write(xor_header_bytes(head))
        f.flush()


def cn_launch_arg(ver=None, t=None):
    """构造国服主程序校验参数：Shadowverse_<版本>_<当天 yyyyMMdd 的小写 MD5>。"""
    v = (ver or CN_GAME_VER).strip() or CN_GAME_VER
    day = time.strftime('%Y%m%d', time.localtime(t))
    digest = hashlib.md5(day.encode('utf-8')).hexdigest()
    return f'Shadowverse_{v}_{digest}'


# ------------------------------------------------------------------ 定位目标
def find_cn_target(game_dir):
    """从国服游戏目录定位主程序路径，返回 (game_root, exe_path, o_path) 或 None。"""
    for root in _ancestors(game_dir, depth=3):
        exe = os.path.join(root, CN_EXE_STEM + '.exe')
        obj = os.path.join(root, CN_EXE_STEM + '.o')
        if os.path.isfile(exe) or os.path.isfile(obj):
            return root, exe, obj
        # 兜底：若官方以后改了 exe 名字，按 *_Data 反推同名 .o / .exe
        try:
            for name in os.listdir(root):
                low = name.lower()
                if low.endswith('_data') and ('mumu' in low or '影之诗' in name):
                    stem = name[:-5]
                    e2 = os.path.join(root, stem + '.exe')
                    o2 = os.path.join(root, stem + '.o')
                    if os.path.isfile(e2) or os.path.isfile(o2):
                        return root, e2, o2
        except OSError:
            continue
    return None


def find_intl_exe(game_dir):
    """从国际服游戏目录定位 ShadowverseWB.exe，返回绝对路径或 None。"""
    for root in _ancestors(game_dir, depth=3):
        exe = os.path.join(root, INTL_EXE)
        if os.path.isfile(exe):
            return os.path.normpath(exe)
    return None


def find_epic_launch_uri(game_root, manifests_dir=None):
    """在 Epic 清单目录里查找匹配 game_root 的静默启动 URI，找不到返回 None。"""
    if not game_root:
        return None
    mdir = manifests_dir
    if mdir is None:
        pd = os.environ.get('ProgramData') or r'C:\ProgramData'
        mdir = os.path.join(pd, 'Epic', 'EpicGamesLauncher', 'Data', 'Manifests')
    if not os.path.isdir(mdir):
        return None
    want = _norm(game_root)
    for fp in glob.glob(os.path.join(mdir, '*.item')):
        try:
            with open(fp, 'r', encoding='utf-8', errors='replace') as f:
                data = json.load(f)
        except Exception:
            # 个别损坏或非 JSON 的 Epic 清单文件跳过，继续扫描其他游戏
            continue
        loc = data.get('InstallLocation') or ''
        if not loc or _norm(loc) != want:
            continue
        app = (data.get('AppName') or '').strip()
        if not app:
            continue
        ns = (data.get('CatalogNamespace') or '').strip()
        item = (data.get('CatalogItemId') or '').strip()
        ident = f'{ns}%3A{item}%3A{app}' if (ns and item) else app
        return f'com.epicgames.launcher://apps/{ident}?action=launch&silent=true'
    return None


def _has_steam_client():
    """本机是否安装了 Steam 客户端（注册表或默认目录）。"""
    for env in ('ProgramFiles(x86)', 'ProgramFiles'):
        base = os.environ.get(env)
        if base and os.path.isfile(os.path.join(base, 'Steam', 'steam.exe')):
            return True
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as k:
                exe, _ = winreg.QueryValueEx(k, 'SteamExe')
                if exe and os.path.isfile(exe):
                    return True
        except OSError:
            pass
    return False


def detect_intl_platform(game_root, manifests_dir=None):
    """识别国际服平台，返回 (platform, uri_or_none)：platform 为 'epic' / 'steam' / 'direct'。"""
    if not game_root:
        return 'direct', None
    epic_uri = find_epic_launch_uri(game_root, manifests_dir=manifests_dir)
    if epic_uri:
        return 'epic', epic_uri
    low = game_root.replace('/', '\\').lower()
    is_egstore = os.path.isdir(os.path.join(game_root, '.egstore'))
    if not is_egstore and ('\\steamapps\\' in low or os.path.isfile(os.path.join(game_root, 'steam_appid.txt'))):
        if _has_steam_client():
            return 'steam', f'steam://rungameid/{STEAM_APP_ID}'
    return 'direct', None


# ------------------------------------------------------------------ 能力探测
def inspect_launch(game_dir, launcher_path=None, demo=False, manifests_dir=None, scan_launcher=True):
    """检查当前环境是否可启动游戏及将采用的方式（用于前端显示按钮与提示）。"""
    if os.name != 'nt' or demo:
        return {'ok': False, 'mode': '', 'tip': ''}
    kind = game_kind(game_dir) if game_dir else None
    if kind == 'intl':
        exe = find_intl_exe(game_dir)
        if not exe:
            return {'ok': False, 'mode': '', 'tip': ''}
        plat, _ = detect_intl_platform(os.path.dirname(exe), manifests_dir=manifests_dir)
        tips = {
            'steam': '通过 Steam 直接启动国际服（Shadowverse: Worlds Beyond）',
            'epic': '通过 Epic 静默启动国际服（Shadowverse: Worlds Beyond）',
            'direct': '直接启动国际服主程序（ShadowverseWB.exe）',
        }
        return {'ok': True, 'mode': f'intl_{plat}', 'tip': tips[plat], 'exe': exe}

    # 国服（或尚未选目录时探测合作版启动器）
    if game_dir and find_cn_target(game_dir):
        return {'ok': True, 'mode': 'cn_direct',
                'tip': '跳过启动器，直接启动国服影之诗高清版主程序（失败时自动回退启动器）'}
    launcher = find_launcher(launcher_path) if scan_launcher else (
        launcher_path if launcher_path and os.path.isfile(launcher_path) else None)
    if launcher:
        return {'ok': True, 'mode': 'cn_launcher',
                'tip': '不经过 MuMu 模拟器，通过合作版启动器启动影之诗高清版', 'launcher': launcher}
    return {'ok': False, 'mode': '', 'tip': ''}


# ------------------------------------------------------------------ 实际拉起
def _restore_cn_after_launch(proc, exe_path, o_path, should_reencrypt, log=None):
    """后台线程：启动 2 秒后将 .exe 改回 .o，游戏退出后再将前 256 字节恢复加密。"""
    def _note(msg, lvl='debug'):
        if log:
            try:
                log(msg, lvl)
            except Exception:
                # 日志回调自身失败时不影响后台恢复游戏主程序
                errlog.note()

    # 1. 启动约 2 秒后模仿官方启动器把 .exe 改回 .o（Windows 允许重命名运行中的 exe）
    time.sleep(2.0)
    with _CN_EXE_LOCK:
        if proc.poll() is None and os.path.isfile(exe_path) and not os.path.isfile(o_path):
            for _ in range(3):
                try:
                    os.replace(exe_path, o_path)
                    _note(f'直启后已将主程序改回 .o：{o_path}')
                    break
                except OSError:
                    time.sleep(0.5)

    # 2. 等待游戏退出
    try:
        rc = proc.wait()
    except Exception:
        rc = None

    # 3. 退出后短暂等待句柄释放，确保改回 .o 并恢复文件头加密
    time.sleep(0.6)
    with _CN_EXE_LOCK:
        try:
            if os.path.isfile(exe_path) and not os.path.isfile(o_path):
                os.replace(exe_path, o_path)
            if should_reencrypt and os.path.isfile(o_path) and cn_header_state(o_path) == 'plain':
                for _ in range(5):
                    try:
                        _xor_file_head_inplace(o_path)
                        _note(f'游戏已退出（返回码 {rc}），已恢复主程序文件头状态')
                        break
                    except OSError:
                        time.sleep(0.5)
        except Exception:
            errlog.note()


def launch_cn_direct(game_dir, ver=None, log=None, popen=subprocess.Popen, start_restore=True):
    """跳过启动器直接拉起国服主程序。返回 {'mode': 'cn_direct', 'exe': ..., 'title': ..., 'text': ...}。"""
    target = find_cn_target(game_dir)
    if not target:
        raise LaunchError('游戏目录里找不到国服主程序（MuMu模拟器x影之诗高清版.o / .exe）')
    root, exe_path, o_path = target
    arg = cn_launch_arg(ver)
    should_reencrypt = False
    renamed_from_o = False
    decrypted_inplace = False

    with _CN_EXE_LOCK:
        has_exe = os.path.isfile(exe_path)
        has_o = os.path.isfile(o_path)
        if not has_exe and not has_o:
            raise LaunchError('找不到国服游戏主程序文件')

        if not has_exe and has_o:
            st = cn_header_state(o_path)
            if st == 'unknown':
                raise LaunchError('国服主程序文件头格式无法识别（可能官方已变更保护方式）')
            # 上次直启若中途关了工具箱会留下明文 .o，这里统一在游戏退出后恢复加密
            should_reencrypt = st in ('encrypted', 'plain')
            try:
                os.replace(o_path, exe_path)
                renamed_from_o = True
            except OSError as ex:
                raise LaunchError(f'无法准备游戏主程序：{ex}') from ex
        else:
            # 已有 .exe（例如上次中途中断残留）
            st = cn_header_state(exe_path)
            if st == 'unknown' and has_o and cn_header_state(o_path) in ('plain', 'encrypted'):
                st = cn_header_state(o_path)
                should_reencrypt = st in ('encrypted', 'plain')
                os.replace(o_path, exe_path)
                renamed_from_o = True
            elif st == 'unknown':
                raise LaunchError('国服主程序文件头格式无法识别')
            else:
                should_reencrypt = (st in ('encrypted', 'plain')) if has_o else (st == 'encrypted' or not has_o)

        # 确保 .exe 文件头为明文 MZ
        if cn_header_state(exe_path) == 'encrypted':
            try:
                _xor_file_head_inplace(exe_path)
                decrypted_inplace = True
            except OSError as ex:
                if renamed_from_o and not os.path.isfile(o_path):
                    try:
                        os.replace(exe_path, o_path)
                    except OSError:
                        pass
                raise LaunchError(f'解密游戏主程序失败：{ex}') from ex

        # 拉起主程序
        try:
            proc = popen([exe_path, arg], cwd=root, env=clean_env(),
                         creationflags=_DETACHED if os.name == 'nt' else 0, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as ex:
            # 启动失败：立刻回滚文件状态，保持目录原样
            try:
                if decrypted_inplace and cn_header_state(exe_path) == 'plain':
                    _xor_file_head_inplace(exe_path)
                if renamed_from_o and os.path.isfile(exe_path) and not os.path.isfile(o_path):
                    os.replace(exe_path, o_path)
            except OSError:
                errlog.note()
            raise LaunchError(f'拉起游戏主程序失败：{ex}') from ex

    if start_restore:
        t = threading.Thread(
            target=_restore_cn_after_launch,
            args=(proc, exe_path, o_path, should_reencrypt, log),
            daemon=True,
        )
        t.start()

    return {
        'mode': 'cn_direct',
        'exe': exe_path,
        'title': '正在启动游戏',
        'text': '已跳过启动器，直接启动影之诗高清版。',
    }


def launch_cn_via_launcher(launcher_path=None, ver=None, popen=subprocess.Popen):
    """通过官方 MuMu 合作版启动器启动国服游戏（回退方案）。"""
    exe = find_launcher(launcher_path)
    if not exe:
        raise LaunchError('没找到影之诗高清版的启动器（MuMuGamePartnership\\Shadowverse\\launcher.exe），'
                          '请确认装过「MuMu模拟器x影之诗高清版」')
    v = ver or LAUNCHER_VER
    arg = f'authToken=Shadowverse_{v}_{launcher_token()}'
    try:
        popen([exe, arg], cwd=os.path.dirname(exe), env=clean_env(),
              creationflags=_DETACHED if os.name == 'nt' else 0, close_fds=True,
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as ex:
        raise LaunchError(f'启动器启动失败：{ex}') from ex
    return {
        'mode': 'cn_launcher',
        'exe': exe,
        'title': '正在打开启动器',
        'text': '已通过合作版启动器启动影之诗高清版。',
    }


def launch_intl(game_dir, manifests_dir=None, popen=subprocess.Popen, open_uri=None):
    """启动国际服（Epic 静默协议 / Steam 协议 / 直启 ShadowverseWB.exe）。"""
    exe = find_intl_exe(game_dir)
    if not exe:
        raise LaunchError('游戏目录里找不到国际服主程序（ShadowverseWB.exe）')
    root = os.path.dirname(exe)
    plat, uri = detect_intl_platform(root, manifests_dir=manifests_dir)
    opener = open_uri or getattr(os, 'startfile', None)

    if uri and opener:
        try:
            opener(uri)
            if plat == 'epic':
                return {
                    'mode': 'intl_epic',
                    'exe': exe,
                    'uri': uri,
                    'title': '正在启动国际服',
                    'text': '已通过 Epic 静默启动 Shadowverse: Worlds Beyond。',
                }
            return {
                'mode': 'intl_steam',
                'exe': exe,
                'uri': uri,
                'title': '正在启动国际服',
                'text': '已通过 Steam 启动 Shadowverse: Worlds Beyond。',
            }
        except OSError:
            # 协议拉起失败时退回直接运行 exe
            errlog.note()

    try:
        popen([exe], cwd=root, env=clean_env(),
              creationflags=_DETACHED if os.name == 'nt' else 0, close_fds=True,
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as ex:
        raise LaunchError(f'启动国际服失败：{ex}') from ex
    return {
        'mode': 'intl_direct',
        'exe': exe,
        'title': '正在启动国际服',
        'text': '正在直接启动 ShadowverseWB.exe。',
    }


def launch_game(game_dir, launcher_path=None, launcher_ver=None, log=None):
    """统一入口：按当前游戏目录自动选择国服直启（失败自动回退启动器）或国际服启动。"""
    kind = game_kind(game_dir) if game_dir else None
    if kind == 'intl':
        return launch_intl(game_dir)

    # 国服优先直启主程序
    direct_err = None
    if game_dir and find_cn_target(game_dir):
        try:
            return launch_cn_direct(game_dir, ver=launcher_ver, log=log)
        except LaunchError as ex:
            direct_err = str(ex)
            if log:
                log(f'直接启动国服主程序失败（{direct_err}），自动改用官方启动器', 'warn')

    # 回退到合作版启动器
    try:
        res = launch_cn_via_launcher(launcher_path=launcher_path, ver=launcher_ver)
    except LaunchError as ex:
        if direct_err:
            raise LaunchError(f'直接启动失败（{direct_err}），回退启动器也失败：{ex}') from ex
        raise
    if direct_err:
        res['fallback'] = True
        res['text'] = '主程序直启失败，已自动改用合作版启动器启动。'
    return res
