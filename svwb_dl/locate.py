"""找国服电脑版影之诗的安装位置，判断游戏是否在运行。只读，不改任何东西。

依次看：正在运行的游戏 → 游戏自己的 Player.log → 各盘常见位置 → 逐层扫描各盘。
认的标准是 <游戏目录>/<xxx_Data>/Persistent/meta 存在，并且是没加密的 SQLite（国际服的是加密的）。
"""
import ctypes
import glob
import os
import re
import string
import sys
import time
from ctypes import wintypes as w

KEYS = ('shadowverse', '影之诗', 'svwb')
SHALLOW = ('games', 'game', 'program files', 'program files (x86)', 'netease', 'mumu', 'mumugamepartnership', '游戏')
SKIP = {'windows', '$recycle.bin', 'system volume information', 'programdata', 'node_modules', 'winsxs', 'recovery', 'perflogs',
        'windowsapps', '$windows.~bt', '$windows.~ws', 'windows.old', 'appdata'}
SCAN_DEPTH, SCAN_SECONDS = 5, 90
_LOADING = re.compile(r'Loading player data from (.+?)[\\/][^\\/]+_Data[\\/]data\.unity3d')


def find_persistent(path):
    """接受游戏目录、*_Data 目录或 Persistent 目录，返回 Persistent 目录；不是就返回 None。"""
    if not path:
        return None
    path = os.path.abspath(path)
    cands = [path, os.path.join(path, 'Persistent'), *glob.glob(os.path.join(glob.escape(path), '*_Data', 'Persistent'))]
    return next((c for c in cands if os.path.isfile(os.path.join(c, 'meta'))), None)


def kind(path):
    """'cn' 国服，'intl' 国际服，None 不是游戏目录。"""
    p = find_persistent(path)
    if not p:
        return None
    try:
        with open(os.path.join(p, 'meta'), 'rb') as fp:
            return 'cn' if fp.read(16) == b'SQLite format 3\0' else 'intl'
    except OSError:
        return None


def game_root(path):
    """把用户选的任意一层统一成游戏目录（*_Data 的上一层）。"""
    return os.path.dirname(os.path.dirname(find_persistent(path)))


def _is_game_name(name):
    """按进程名认游戏本体，排除名字里也有「影之诗」的各种配套工具。"""
    low = name.lower()
    if any(k in low for k in ('工具', '下载', '制作器', '换皮', '导出', '数据', 'skinswap', 'toolbox', 'maker', 'mod', 'export',
                              'dump', 'launcher', 'unins')):
        return False
    return '影之诗' in low or 'shadowverse' in low


class _Entry(ctypes.Structure):
    _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('module', w.DWORD),
                ('threads', w.DWORD), ('parent', w.DWORD), ('pri', w.LONG), ('flags', w.DWORD), ('exe', w.WCHAR * 260)]


def _kernel32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype, k.CreateToolhelp32Snapshot.argtypes = w.HANDLE, [w.DWORD, w.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(_Entry)]
    k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    k.CloseHandle.argtypes = [w.HANDLE]
    return k


def game_procs():
    """正在运行的游戏进程 [exe 完整路径；读不到时是空字符串]。进程列表读不到时抛 OSError。"""
    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == w.HANDLE(-1).value:
        raise OSError('读不到进程列表')
    pids = []
    try:
        e = _Entry()
        e.dwSize = ctypes.sizeof(_Entry)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.pid != os.getpid() and _is_game_name(e.exe):
                pids.append(e.pid)
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    out = []
    for pid in pids:
        buf, n, h = ctypes.create_unicode_buffer(1024), w.DWORD(1024), k.OpenProcess(0x1000, False, pid)
        if h:
            if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                buf.value = ''
            k.CloseHandle(h)
        out.append(buf.value)
    return out


def running(game):
    """这个目录里的游戏是否在运行。读不到路径的游戏进程也算，宁可多等。"""
    root = os.path.normcase(os.path.abspath(game)) + os.sep
    return any(not p or os.path.normcase(p).startswith(root) for p in game_procs())


def _from_logs():
    low = os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow', 'netease')
    logs = []
    for p in glob.glob(os.path.join(glob.escape(low), '*', 'Player*.log')):
        try:
            with open(p, encoding='utf-8', errors='replace') as fp:
                m = _LOADING.search(fp.read(8192))
            if m:
                logs.append((os.path.getmtime(p), m.group(1)))
        except OSError:
            continue
    return [d for _t, d in sorted(logs, reverse=True)]


def _drives():
    """本机硬盘（不扫光驱、U 盘和网络盘）。"""
    k = ctypes.WinDLL('kernel32')
    return [f'{c}:\\' for c in string.ascii_uppercase if k.GetDriveTypeW(f'{c}:\\') == 3]


def _subdirs(path):
    try:
        with os.scandir(path) as it:
            return [e.path for e in it if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def _shallow():
    out = []
    for root in _drives():
        for d in _subdirs(root):
            low = os.path.basename(d).lower()
            if any(k in low for k in KEYS):
                out.append(d)
            if any(k in low for k in KEYS) or low in SHALLOW:
                out += [x for x in _subdirs(d) if any(k in x.lower() for k in KEYS)]
    return out


def deep_scan(roots=None, stop=lambda: False):
    """逐层扫描，只认 *_Data/Persistent/meta。限制层数和时间。"""
    t0, level = time.time(), list(roots or _drives())
    for _ in range(SCAN_DEPTH):
        below = []
        for d in level:
            if stop() or time.time() - t0 > SCAN_SECONDS:
                return
            subs = _subdirs(d)
            if any(x.endswith('_Data') and os.path.isfile(os.path.join(x, 'Persistent', 'meta')) for x in subs):
                yield d
                continue
            below += [x for x in subs if os.path.basename(x).lower() not in SKIP]
        level = below


def locate(saved=None, stop=lambda: False, deep=True):
    """返回 (国服游戏目录列表, 是否见到过国际服)。列表里最可能的排在前面。"""
    found, intl = [], False

    def add(paths):
        nonlocal intl
        for p in paths:
            k = kind(p)
            intl = intl or k == 'intl'
            if k == 'cn':
                g = os.path.normpath(game_root(p))
                if os.path.normcase(g) not in map(os.path.normcase, found):
                    found.append(g)
    try:
        add(os.path.dirname(p) for p in game_procs() if p)
    except OSError:
        pass
    add([saved] if saved else [])
    add(_from_logs())
    add(_shallow())
    if deep and not found:
        for p in deep_scan(stop=stop):
            add([p])
            if found:
                break
    return found, intl


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def relaunch_as_admin(game, repair=False):
    """以管理员身份重新打开本程序；用户在系统提示里点了「否」就返回 False。"""
    args = [] if getattr(sys, 'frozen', False) else [os.path.abspath(sys.argv[0])]
    if getattr(sys, '_svwb_downloader', False):
        args.append('--resource-downloader')
    if repair:
        args.append('--repair')
    args.extend(['--elevated', '--game', game])
    import subprocess
    line = subprocess.list2cmdline(args)
    return ctypes.windll.shell32.ShellExecuteW(None, 'runas', sys.executable, line, None, 1) > 32
