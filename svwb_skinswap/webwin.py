# -*- coding: utf-8 -*-
"""工具主窗口（只有 Windows）：没有系统标题栏的窗口，里面放 WebView2（和 Edge 同一套内核，Win11 自带、Win10 大多也有）。

2026-12-19 去掉系统标题栏，窗口按钮画在工具自己的顶栏里。原来是 Edge 的应用窗口，标题栏是 Edge 自己画的，去不掉。
- 窗口开在单独的子进程里：后台忙的时候拖动窗口不会卡，窗口出错也不影响后台。
- 左右下三边用系统边框（阴影、圆角、拖边改大小、贴边分屏都还在），只把顶上的标题栏并进页面；
  拖动、最小化、最大化、关闭由页面发消息过来（web/cinema.js）。
- 没有 WebView2、启动失败：open() 返回 None，调用方照旧用 Edge / Chrome 的应用窗口。
- 页面一直没打招呼（没加载出来、更新包带的是旧网页）：把系统标题栏放回来，免得窗口关不掉。

WebView2 的接口直接用 ctypes 调：不带 WebView2Loader.dll，自己按注册表找到已安装的运行库再调它的入口（和 Loader 做的事一样）。
"""
import ctypes
import json
import os
import sys
import time

CLASS = 'SvwbToolboxWindow'
TITLE = '影之诗工具箱'
SIZE = (1400, 900)            # 缩放前的像素
MIN = (860, 560)              # 再窄就成手机布局了
WAIT = 15                     # 等窗口开出来最多几秒，超了就改用 Edge
HELLO = 12000                 # 页面多少毫秒没打招呼就放回系统标题栏
APP_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
COLORS = {'dark': (7, 12, 17), 'light': (238, 242, 243), 'tracker': (21, 19, 26)}


# ------------------------------------------------------------------ 找运行库
def runtime_dll():
    """已安装的 WebView2 运行库里的 EmbeddedBrowserWebView.dll；没装返回 None。"""
    if os.name != 'nt' or ctypes.sizeof(ctypes.c_void_p) != 8:
        return None
    import winreg
    dirs = []
    for root, base in ((winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate'),
                       (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\EdgeUpdate'),
                       (winreg.HKEY_CURRENT_USER, r'Software\Microsoft\EdgeUpdate')):
        try:
            with winreg.OpenKey(root, rf'{base}\ClientState\{APP_GUID}') as k:
                dirs.append(winreg.QueryValueEx(k, 'EBWebView')[0])
        except OSError:
            pass
        try:
            with winreg.OpenKey(root, rf'{base}\Clients\{APP_GUID}') as k:
                dirs.append(os.path.join(winreg.QueryValueEx(k, 'location')[0], winreg.QueryValueEx(k, 'pv')[0]))
        except OSError:
            pass
    for d in dirs:
        p = os.path.join(str(d), 'EBWebView', 'x64', 'EmbeddedBrowserWebView.dll')
        if os.path.isfile(p):
            return p
    return None


# ------------------------------------------------------------------ 后台这边
class Window:
    """后台拿着的窗口：poll() 有没有关，close() 关掉。"""

    def __init__(self, proc, hwnd):
        self.proc, self.hwnd, self.pid = proc, hwnd, proc.pid

    def poll(self):
        return None if self.proc.is_alive() else (self.proc.exitcode or 0)

    def close(self):
        """先让它自己关（记下位置、把页面数据存好），几秒还没关就强行结束。"""
        if self.poll() is not None:
            return
        try:
            u = ctypes.WinDLL('user32')
            u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            u.PostMessageW(self.hwnd, 0x0010, 0, 0)          # WM_CLOSE
        except OSError:
            pass
        self.proc.join(5)
        if self.proc.is_alive():
            self.proc.kill()
            self.proc.join(3)


def open_window(url, data_dir, theme='dark', log=None, tracker=None):
    """开窗口；开不出来返回 None（原因交给 log）。tracker：开的是记牌器小窗，{rect, top, alpha} 是它上次的位置、置顶和不透明度。"""
    def say(t):
        if log:
            log(t)
    if os.environ.get('SVWB_EDGE_WINDOW') == '1':
        return None
    proc = None
    try:
        dll = runtime_dll()
        if not dll:
            say('这台电脑没有 WebView2 组件，主窗口改用 Edge 打开')
            return None
        import multiprocessing as mp
        ctx = mp.get_context('spawn')
        here, there = ctx.Pipe(False)
        proc = ctx.Process(target=run, args=(url, data_dir, dll, theme, there, tracker), name='svwb-window')
        proc.start()
        there.close()
        t = time.time()
        while time.time() - t < WAIT:
            if here.poll(0.2):
                kind, val = here.recv()
                if kind == 'ready':
                    return Window(proc, val)
                say(f'无标题栏窗口没能打开（{val}），改用 Edge 打开')
                break
            if not proc.is_alive():
                say(f'无标题栏窗口没能打开（退出码 {proc.exitcode}），改用 Edge 打开')
                break
        else:
            say('无标题栏窗口打开太慢，改用 Edge 打开')
    except Exception as ex:
        say(f'无标题栏窗口没能打开（{ex!r}），改用 Edge 打开')
    if proc is not None and proc.is_alive():
        proc.kill()
    return None


def focus_existing(port):
    """这个端口的窗口已经开着就叫到前面，返回 True。"""
    if os.name != 'nt':
        return False
    try:
        u = _api()[0]
        h = None
        while True:
            h = u.FindWindowExW(None, h, CLASS, None)
            if not h:
                return False
            if u.GetPropW(h, 'svwb_port') == port:
                if u.IsIconic(h):
                    u.ShowWindow(h, 9)
                u.SetForegroundWindow(h)
                return True
    except Exception:
        return False


# 浏览器自己下载的组件和缓存，删了会按需重新生成；界面设置（Default/Local Storage 等）不在里面
EDGE_JUNK = ('component_crx_cache', 'extensions_crx_cache', 'ProvenanceData', 'Edge Wallet', 'Edge Entity Extraction', 'Subresource Filter',
             'ShaderCache', 'GPUPersistentCache', 'Default/Cache', 'Default/Code Cache', 'Default/GPUCache')


def trim_edge_profile(data_dir):
    """用上自己的窗口以后，以前 Edge 应用窗口的配置目录（window）就闲着了，里面的组件和缓存能有几百 MB：删掉这些。
    界面设置留着，万一 WebView2 开不了还要退回 Edge。那个窗口还开着就不动。返回删了多少字节。"""
    import shutil
    base = os.path.join(data_dir, 'window')
    if not os.path.isfile(os.path.join(base, 'Local State')) or os.path.islink(base) or os.path.exists(os.path.join(base, 'lockfile')):
        return 0
    freed = 0
    for n in EDGE_JUNK:
        d = os.path.join(base, *n.split('/'))
        if not os.path.isdir(d) or os.path.islink(d):
            continue
        size = 0
        for root, _dirs, files in os.walk(d):
            for f in files:
                try:
                    size += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        shutil.rmtree(d, ignore_errors=True)
        freed += 0 if os.path.exists(d) else size
    return freed


def close_edge_windows():
    """关掉以前用 Edge / Chrome 应用模式开的工具主窗口，返回关了几个。
    从旧版换上来时它可能还开着：会连上新后台、刷新成新界面，但还带着标题栏，关掉新窗口后台也退不了（2026-12-19 实测）。
    应用窗口的标题就是网页标题，一字不差才算；普通浏览器里的标签页标题后面还有浏览器名字，不会误关。"""
    if os.name != 'nt':
        return 0
    u, hits = ctypes.WinDLL('user32'), []
    V = ctypes.c_void_p
    u.GetWindowTextW.argtypes = u.GetClassNameW.argtypes = [V, ctypes.c_wchar_p, ctypes.c_int]
    u.IsWindowVisible.argtypes = [V]
    u.PostMessageW.argtypes = [V, ctypes.c_uint, ctypes.c_size_t, LRESULT]
    buf = ctypes.create_unicode_buffer(256)

    @ctypes.WINFUNCTYPE(ctypes.c_int, V, LRESULT)
    def each(h, _l):
        if u.IsWindowVisible(h) and u.GetWindowTextW(h, buf, 256) and buf.value == TITLE:
            u.GetClassNameW(h, buf, 256)
            if buf.value.startswith('Chrome_WidgetWin'):
                hits.append(h)
        return 1
    u.EnumWindows(each, 0)
    for h in hits:
        u.PostMessageW(h, 0x0010, 0, 0)
    return len(hits)


# ------------------------------------------------------------------ 系统接口
LRESULT = ctypes.c_ssize_t
HWND = ctypes.c_void_p


class RECT(ctypes.Structure):
    _fields_ = [(n, ctypes.c_long) for n in ('left', 'top', 'right', 'bottom')]


class POINT(ctypes.Structure):
    _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]


class MINMAX(ctypes.Structure):
    _fields_ = [(n, POINT) for n in ('reserved', 'maxsize', 'maxpos', 'mintrack', 'maxtrack')]


class PLACEMENT(ctypes.Structure):
    _fields_ = [('length', ctypes.c_uint), ('flags', ctypes.c_uint), ('show', ctypes.c_uint), ('minpos', POINT), ('maxpos', POINT), ('normal', RECT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [('size', ctypes.c_uint), ('monitor', RECT), ('work', RECT), ('flags', ctypes.c_uint)]


class MSG(ctypes.Structure):
    _fields_ = [('hwnd', HWND), ('message', ctypes.c_uint), ('wparam', ctypes.c_size_t), ('lparam', LRESULT), ('time', ctypes.c_uint), ('pt', POINT)]


class COLOR(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ubyte) for n in 'ARGB']


if os.name == 'nt':
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, ctypes.c_uint, ctypes.c_size_t, LRESULT)

    class WNDCLASS(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint), ('style', ctypes.c_uint), ('proc', WNDPROC), ('clsextra', ctypes.c_int), ('wndextra', ctypes.c_int),
                    ('inst', ctypes.c_void_p), ('icon', ctypes.c_void_p), ('cursor', ctypes.c_void_p), ('brush', ctypes.c_void_p),
                    ('menu', ctypes.c_wchar_p), ('name', ctypes.c_wchar_p), ('iconsm', ctypes.c_void_p)]


def _api():
    V, I, U, S, L = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_wchar_p, LRESULT
    u, g, d, s, k = (ctypes.WinDLL(n) for n in ('user32', 'gdi32', 'dwmapi', 'shell32', 'kernel32'))
    for lib, name, res, args in (
            (u, 'DefWindowProcW', L, [V, U, ctypes.c_size_t, L]), (u, 'RegisterClassExW', ctypes.c_ushort, [V]),
            (u, 'CreateWindowExW', V, [U, S, S, U, I, I, I, I, V, V, V, V]), (u, 'ShowWindow', I, [V, I]), (u, 'DestroyWindow', I, [V]),
            (u, 'PostMessageW', I, [V, U, ctypes.c_size_t, L]), (u, 'PostQuitMessage', None, [I]), (u, 'GetMessageW', I, [V, V, U, U]),
            (u, 'TranslateMessage', I, [V]), (u, 'DispatchMessageW', L, [V]), (u, 'ReleaseCapture', I, []), (u, 'GetClientRect', I, [V, V]),
            (u, 'SetWindowPos', I, [V, V, I, I, I, I, U]), (u, 'IsZoomed', I, [V]), (u, 'IsIconic', I, [V]), (u, 'GetDpiForWindow', U, [V]),
            (u, 'GetDpiForSystem', U, []), (u, 'GetSystemMetricsForDpi', I, [I, U]), (u, 'LoadCursorW', V, [V, V]), (u, 'SetPropW', I, [V, S, V]),
            (u, 'GetPropW', V, [V, S]), (u, 'FindWindowExW', V, [V, V, S, S]), (u, 'SetForegroundWindow', I, [V]), (u, 'SetFocus', V, [V]),
            (u, 'SetTimer', ctypes.c_size_t, [V, ctypes.c_size_t, U, V]), (u, 'KillTimer', I, [V, ctypes.c_size_t]), (u, 'GetCursorPos', I, [V]),
            (u, 'GetSystemMenu', V, [V, I]), (u, 'TrackPopupMenu', I, [V, U, I, I, I, V, V]), (u, 'EnableMenuItem', I, [V, U, U]),
            (u, 'GetWindowPlacement', I, [V, V]), (u, 'SetWindowPlacement', I, [V, V]), (u, 'MonitorFromRect', V, [V, U]),
            (u, 'MonitorFromPoint', V, [POINT, U]), (u, 'GetMonitorInfoW', I, [V, V]), (u, 'InvalidateRect', I, [V, V, I]),
            (u, 'FillRect', I, [V, V, V]), (u, 'LoadImageW', V, [V, S, U, I, I, U]), (g, 'CreateSolidBrush', V, [U]), (g, 'DeleteObject', I, [V]),
            (d, 'DwmExtendFrameIntoClientArea', ctypes.c_long, [V, V]), (d, 'DwmSetWindowAttribute', ctypes.c_long, [V, U, V, U]),
            (s, 'ExtractIconExW', U, [S, I, V, V, U]), (k, 'GetModuleHandleW', V, [S])):
        f = getattr(lib, name)
        f.restype, f.argtypes = res, args
    return u, g, d, s, k


# ------------------------------------------------------------------ 最小的 COM 调用
def _call(obj, index, *args, types=()):
    """调 COM 对象虚表里第 index 个方法，失败抛 OSError。"""
    vt = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    r = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(vt[index])(obj, *args)
    if r < 0:
        raise OSError(f'WebView2 接口 {index} 返回 {r & 0xffffffff:#010x}')
    return r


def _get(obj, index):
    out = ctypes.c_void_p()
    _call(obj, index, ctypes.byref(out), types=(ctypes.c_void_p,))
    return out.value


def _addref(obj):
    vt = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[1])(obj)
    return obj


class _Callback:
    """给 WebView2 的回调对象（IUnknown + Invoke）。对象一直由 Python 拿着，引用计数只是做样子。"""

    def __init__(self, iid, fn):
        import uuid
        ok = (uuid.UUID(iid).bytes_le, uuid.UUID('00000000-0000-0000-C000-000000000046').bytes_le)
        P = ctypes.c_void_p

        def query(this, riid, out):
            hit = ctypes.string_at(riid, 16) in ok
            ctypes.cast(out, ctypes.POINTER(P))[0] = this if hit else None
            return 0 if hit else -2147467262                 # E_NOINTERFACE

        def invoke(_this, a, b):
            try:
                fn(a, b)
            except Exception as ex:
                print('[窗口] 回调出错', repr(ex), flush=True)
            return 0
        self.keep = (ctypes.WINFUNCTYPE(ctypes.c_long, P, P, P)(query), ctypes.WINFUNCTYPE(ctypes.c_ulong, P)(lambda _t: 2),
                     ctypes.WINFUNCTYPE(ctypes.c_ulong, P)(lambda _t: 1), ctypes.WINFUNCTYPE(ctypes.c_long, P, ctypes.c_ssize_t, ctypes.c_ssize_t)(invoke))
        self.vt = (P * 4)(*[ctypes.cast(f, P) for f in self.keep])
        self.obj = P(ctypes.addressof(self.vt))
        self.ptr = ctypes.addressof(self.obj)


# ------------------------------------------------------------------ 窗口进程
class _Host:
    def __init__(self, url, data_dir, dll, theme, pipe, tracker=None):
        self.trk = tracker
        self.url, self.data_dir, self.dll, self.theme, self.pipe = url, data_dir, dll, theme if theme in COLORS else 'dark', pipe
        self.port = int(url.split(':')[2].split('/')[0])
        self.pos_file = os.path.join(data_dir, 'window_pos.json')
        self.own = True               # 标题栏并进页面；页面没反应时改成 False，放回系统标题栏
        self.ctl = self.view = None
        self.hello = False
        self.cbs = []
        self.brush = None

    # ---- 建窗口
    def start(self):
        u, g, d, s, k = self.api = _api()
        try:
            u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u.SetProcessDpiAwarenessContext(-4)
        except AttributeError:
            pass
        ctypes.OleDLL('ole32').OleInitialize(None)
        big, small = ctypes.c_void_p(), ctypes.c_void_p()
        if getattr(sys, 'frozen', False):
            s.ExtractIconExW(sys.executable, 0, ctypes.byref(big), ctypes.byref(small), 1)
        else:
            ico = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'app_icon.ico')
            big.value, small.value = (u.LoadImageW(None, ico, 1, n, n, 0x10) for n in (32, 16))
        self.proc = WNDPROC(self.on_message)
        cls, title, style = CLASS, TITLE, 0x00CF0000 | 0x02000000              # OVERLAPPEDWINDOW | CLIPCHILDREN
        if self.trk is not None:
            from . import trackerwin
            cls, title, style = trackerwin.CLASS, trackerwin.TITLE, style & ~0x00010000      # 小窗不用最大化
        inst = k.GetModuleHandleW(None)
        wc = WNDCLASS(ctypes.sizeof(WNDCLASS), 0, self.proc, 0, 0, inst, big, u.LoadCursorW(None, 32512), None, None, cls, small)
        if not u.RegisterClassExW(ctypes.byref(wc)):
            raise OSError('注册窗口类失败')
        x, y, w, h, maxed = self.first_rect()
        self.hwnd = u.CreateWindowExW(0, cls, title, style, x, y, w, h, None, None, inst, None)
        if not self.hwnd:
            raise OSError('建窗口失败')
        u.SetPropW(self.hwnd, 'svwb_port', self.port)
        self.maxed = maxed
        self.paint_theme(self.theme)
        m = (ctypes.c_int * 4)(0, 0, 1, 0)                                # 顶上留 1 像素给系统画阴影
        d.DwmExtendFrameIntoClientArea(self.hwnd, m)
        u.SetWindowPos(self.hwnd, None, 0, 0, 0, 0, 0x0037)               # 让 WM_NCCALCSIZE 重新算一次
        if self.trk is not None:
            trackerwin.place(self.hwnd, self.trk.get('rect'))
            trackerwin.apply(self.hwnd, self.trk.get('top'), self.trk.get('alpha') or 100)
        self.create_env()

    def first_rect(self):
        if self.trk is not None:
            return 0, 0, 400, 600, False                                  # 随后由 trackerwin.place 摆
        return self.saved_rect()

    def saved_rect(self):
        """上次关掉时的位置；没有、或那个显示器已经不在了就放主显示器中间。"""
        u = self.api[0]
        try:
            with open(self.pos_file, encoding='utf-8') as fp:
                p = json.load(fp)
            r = RECT(*[int(v) for v in p['rect']])
            if r.right - r.left >= 400 and r.bottom - r.top >= 300 and u.MonitorFromRect(ctypes.byref(r), 0):
                return r.left, r.top, r.right - r.left, r.bottom - r.top, bool(p.get('max'))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        k = (u.GetDpiForSystem() or 96) / 96
        mi = MONITORINFO(ctypes.sizeof(MONITORINFO))
        u.GetMonitorInfoW(u.MonitorFromPoint(POINT(0, 0), 1), ctypes.byref(mi))
        a = mi.work
        w, h = min(int(SIZE[0] * k), a.right - a.left - 40), min(int(SIZE[1] * k), a.bottom - a.top - 40)
        return a.left + (a.right - a.left - w) // 2, a.top + (a.bottom - a.top - h) // 2, w, h, False

    def save_pos(self):
        if self.trk is not None:
            return                                                        # 小窗的位置由后台记在设置里
        pl = PLACEMENT(ctypes.sizeof(PLACEMENT))
        if not self.api[0].GetWindowPlacement(self.hwnd, ctypes.byref(pl)):
            return
        n = pl.normal
        try:
            with open(self.pos_file + '.tmp', 'w', encoding='utf-8') as fp:
                json.dump({'rect': [n.left, n.top, n.right, n.bottom], 'max': pl.show == 3 or bool(pl.flags & 2)}, fp)
            os.replace(self.pos_file + '.tmp', self.pos_file)
        except OSError:
            pass

    def paint_theme(self, theme):
        """窗口底色、边框跟着日夜主题：页面还没画出来、拉大窗口时露出来的就是这个颜色。"""
        u, g, d = self.api[:3]
        self.theme = theme
        r, gg, b = COLORS[theme]
        old, self.brush = self.brush, g.CreateSolidBrush(r | gg << 8 | b << 16)
        if old:
            g.DeleteObject(old)
        on = ctypes.c_int(theme != 'light')
        d.DwmSetWindowAttribute(self.hwnd, 20, ctypes.byref(on), 4)       # 系统画的部分也用深色（Win10 老版本不认，忽略）
        if self.ctl:
            self.back_color()
        u.InvalidateRect(self.hwnd, None, 1)

    def back_color(self):
        import uuid
        c2 = ctypes.c_void_p()
        iid = (ctypes.c_ubyte * 16)(*uuid.UUID('C979903E-D4CA-4228-92EB-47EE3FA96EAB').bytes_le)      # ICoreWebView2Controller2
        try:
            _call(self.ctl, 0, iid, ctypes.byref(c2), types=(ctypes.c_void_p, ctypes.c_void_p))
            _call(c2.value, 27, COLOR(255, *COLORS[self.theme]), types=(COLOR,))
        except OSError:
            pass

    # ---- WebView2
    def callback(self, iid, fn):
        cb = _Callback(iid, fn)
        self.cbs.append(cb)
        return cb.ptr

    def create_env(self):
        os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = ('--disable-features=Translate,msImplicitSignin --disable-background-mode '
                                                              '--disk-cache-size=52428800 '        # 同 start_browser：不限的话会涨到几百 MB
                                                              + os.environ.get('SVWB_WIN_TEST', '')).strip()        # 后一截只有测试脚本用
        data = os.path.join(self.data_dir, 'window_wv')
        os.makedirs(data, exist_ok=True)
        fn = ctypes.WinDLL(self.dll).CreateWebViewEnvironmentWithOptionsInternal
        fn.restype, fn.argtypes = ctypes.c_long, [ctypes.c_bool, ctypes.c_int, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p]
        r = fn(True, 0, data, None, self.callback('4E8A3389-C9D8-4BD2-B6B5-124FEE6CC14D', self.on_env))
        if r < 0:
            raise OSError(f'WebView2 启动失败 {r & 0xffffffff:#010x}')

    def on_env(self, hr, env):
        if ctypes.c_long(hr).value < 0 or not env:
            return self.fail(f'WebView2 环境 {hr & 0xffffffff:#010x}')
        self.env = _addref(env)
        cb = self.callback('6C4819F3-C9B7-4260-8127-C9F5BDE7F68C', self.on_controller)
        _call(env, 3, self.hwnd, cb, types=(ctypes.c_void_p, ctypes.c_void_p))

    def on_controller(self, hr, ctl):
        if ctypes.c_long(hr).value < 0 or not ctl:
            return self.fail(f'WebView2 控件 {hr & 0xffffffff:#010x}')
        u = self.api[0]
        self.ctl = _addref(ctl)
        self.view = _get(ctl, 25)
        st = _get(self.view, 3)
        for i in (10, 12):                                                # 不显示左下角网址提示、不开开发者工具
            _call(st, i, 0, types=(ctypes.c_int,))
        tok = ctypes.c_int64()
        _call(self.view, 34, self.callback('57213F19-00E6-49FA-8E07-898EA01ECBD2', self.on_page), ctypes.byref(tok), types=(ctypes.c_void_p, ctypes.c_void_p))
        _call(self.view, 25, self.callback('79E0AEA4-990B-42D9-AA1D-0FCC2E5BC7F1', self.on_crash), ctypes.byref(tok), types=(ctypes.c_void_p, ctypes.c_void_p))
        _call(self.view, 44, self.callback('D4C185FE-C81C-4989-97AF-2D3FA7AB5651', self.on_new_window), ctypes.byref(tok), types=(ctypes.c_void_p, ctypes.c_void_p))
        self.back_color()
        self.fit()
        _call(self.view, 5, self.url, types=(ctypes.c_wchar_p,))
        u.ShowWindow(self.hwnd, 3 if self.maxed else 1)
        u.SetForegroundWindow(self.hwnd)
        u.SetTimer(self.hwnd, 1, HELLO, None)
        self.tell('ready', self.hwnd)

    def on_new_window(self, _view, args):
        """页面要开新窗口（记牌器的「官网查看」）：用系统默认浏览器打开，不另开一个没地址栏的窗口。"""
        s = _get(args, 3)
        url = ctypes.wstring_at(s)
        ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(s))
        _call(args, 6, 1, types=(ctypes.c_int,))
        if url.startswith(('https://', 'http://')):
            os.startfile(url)

    def on_crash(self, _view, args):
        """页面进程崩了：重新载入，过一会儿还没反应就放回系统标题栏。显卡等辅助进程出错会自己恢复，不用管。"""
        kind = ctypes.c_int()
        _call(args, 3, ctypes.byref(kind), types=(ctypes.c_void_p,))
        if kind.value not in (0, 1):                                      # 只管浏览器、页面进程没了；一时没响应的不打断
            return
        self.hello = False
        self.api[0].SetTimer(self.hwnd, 1, HELLO, None)
        try:
            _call(self.view, 31)
        except OSError:
            self.set_own(False)

    def tell(self, kind, val):
        try:
            self.pipe.send((kind, val))
        except (OSError, ValueError):
            pass

    def fail(self, why):
        self.tell('fail', why)
        self.api[0].PostQuitMessage(1)

    def fit(self):
        if self.ctl:
            r = RECT()
            self.api[0].GetClientRect(self.hwnd, ctypes.byref(r))
            _call(self.ctl, 6, r, types=(RECT,))

    def set_own(self, on):
        if self.own != on:
            self.own = on
            self.api[0].SetWindowPos(self.hwnd, None, 0, 0, 0, 0, 0x0037)

    def post(self, text):
        if self.view:
            try:
                _call(self.view, 33, text, types=(ctypes.c_wchar_p,))
            except OSError:
                pass

    # ---- 页面发来的
    def on_page(self, _view, args):
        s = _get(args, 5)
        text = ctypes.wstring_at(s)
        ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(s))
        u = self.api[0]
        if text == 'hello':
            self.hello = True
            u.KillTimer(self.hwnd, 1)
            self.set_own(True)
            self.post('max' if u.IsZoomed(self.hwnd) else 'norm')
        elif text in ('drag', 'top'):                                     # 交给系统拖：贴边分屏、从最大化拖下来都能用
            u.ReleaseCapture()
            u.PostMessageW(self.hwnd, 0x00A1, 2 if text == 'drag' else 12, 0)
        elif text == 'min':
            u.ShowWindow(self.hwnd, 6)
        elif text == 'max' and self.trk is None:
            u.ShowWindow(self.hwnd, 9 if u.IsZoomed(self.hwnd) else 3)
        elif text == 'close':
            u.PostMessageW(self.hwnd, 0x0010, 0, 0)
        elif text == 'menu':
            self.menu()
        elif text in ('theme:dark', 'theme:light'):
            self.paint_theme(text[6:])

    def menu(self):
        """顶栏上点右键：系统的窗口菜单（还原、移动、大小、最小化、最大化、关闭）。"""
        u = self.api[0]
        m, z = u.GetSystemMenu(self.hwnd, 0), bool(u.IsZoomed(self.hwnd))
        for cmd, on in ((0xF120, z), (0xF010, not z), (0xF000, not z), (0xF030, not z)):
            u.EnableMenuItem(m, cmd, 0 if on else 3)
        p = POINT()
        u.GetCursorPos(ctypes.byref(p))
        u.SetForegroundWindow(self.hwnd)
        c = u.TrackPopupMenu(m, 0x0100, p.x, p.y, 0, self.hwnd, None)      # TPM_RETURNCMD
        if c:
            u.PostMessageW(self.hwnd, 0x0112, c, 0)

    # ---- 窗口消息
    def on_message(self, hwnd, msg, wp, lp):
        u = self.api[0]
        try:
            if msg == 0x0083 and wp and self.own:                         # WM_NCCALCSIZE：左右下照系统算，顶上不留标题栏
                r = ctypes.cast(lp, ctypes.POINTER(RECT))[0]
                top = r.top
                res = u.DefWindowProcW(hwnd, msg, wp, lp)
                if u.IsZoomed(hwnd):                                      # 最大化时窗口比屏幕大一圈边框
                    dpi = u.GetDpiForWindow(hwnd) or 96
                    top += u.GetSystemMetricsForDpi(33, dpi) + u.GetSystemMetricsForDpi(92, dpi)
                ctypes.cast(lp, ctypes.POINTER(RECT))[0].top = top
                return res
            if msg == 0x0005:                                             # WM_SIZE
                if self.ctl:
                    _call(self.ctl, 4, int(wp != 1), types=(ctypes.c_int,))
                    if wp != 1:
                        self.fit()
                        self.post('max' if wp == 2 else 'norm')
                return 0
            if msg == 0x0003 and self.ctl:                                # WM_MOVE
                _call(self.ctl, 23)
            elif msg == 0x0007 and self.ctl:                              # WM_SETFOCUS
                _call(self.ctl, 12, 0, types=(ctypes.c_int,))
                return 0
            elif msg == 0x0024:                                           # WM_GETMINMAXINFO（先让系统填好最大化的大小）
                u.DefWindowProcW(hwnd, msg, wp, lp)
                k = (u.GetDpiForWindow(hwnd) or 96) / 96
                ctypes.cast(lp, ctypes.POINTER(MINMAX))[0].mintrack = POINT(*(int(v * k) for v in (MIN if self.trk is None else (260, 300))))
                return 0
            elif msg == 0x02E0:                                           # WM_DPICHANGED
                r = ctypes.cast(lp, ctypes.POINTER(RECT))[0]
                u.SetWindowPos(hwnd, None, r.left, r.top, r.right - r.left, r.bottom - r.top, 0x0014)
                return 0
            elif msg == 0x0014 and self.brush:                            # WM_ERASEBKGND
                r = RECT()
                u.GetClientRect(hwnd, ctypes.byref(r))
                u.FillRect(wp, ctypes.byref(r), self.brush)
                return 1
            elif msg == 0x0113 and wp == 1:                               # 页面一直没打招呼
                u.KillTimer(hwnd, 1)
                if not self.hello:
                    self.set_own(False)
                return 0
            elif msg == 0x0010:                                           # WM_CLOSE
                self.save_pos()
                if self.ctl:
                    ctl, self.ctl, self.view = self.ctl, None, None
                    _call(ctl, 24)
                u.DestroyWindow(hwnd)
                return 0
            elif msg == 0x0011:                                           # 关机、注销：先记下位置
                self.save_pos()
                return 1
            elif msg == 0x0002:
                u.PostQuitMessage(0)
                return 0
        except Exception as ex:
            print('[窗口] 消息出错', hex(msg), repr(ex), flush=True)
        return u.DefWindowProcW(hwnd, msg, wp, lp)

    def loop(self):
        u, m = self.api[0], MSG()
        while u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(m))
            u.DispatchMessageW(ctypes.byref(m))
        return m.wparam


def run(url, data_dir, dll, theme, pipe, tracker=None):
    """窗口子进程的入口。"""
    host = _Host(url, data_dir, dll, theme, pipe, tracker)
    try:
        host.start()
        code = host.loop()
    except Exception as ex:
        host.tell('fail', repr(ex))
        code = 1
    os._exit(int(code))            # 不等 Python 收尾：回调对象还被 WebView2 拿着
