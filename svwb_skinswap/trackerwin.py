# -*- coding: utf-8 -*-
"""记牌器小窗（只有 Windows）：按标题找到窗口，置顶、调透明度、叫到前面来、关掉。

窗口由 webwin 开（没有系统标题栏，2026-12-19）；开不了时用 Edge/Chrome 的应用模式（server.start_browser）。页面自己改不了置顶和透明度，
由后台用系统接口改。关掉主窗口小窗还在（小窗的轮询也算心跳，后台不会退出）。
"""
import os

TITLE = '影之诗记牌器'
SIZE = (372, 760)
CLASS = 'SvwbTrackerWindow'        # webwin 开的无标题栏小窗；开不了时才是 Edge/Chrome 的应用窗口


def _u32():
    """user32，并让当前线程按真实像素算坐标：后台进程不一定声明过支持缩放，150% 缩放的屏幕上
    系统会给虚拟坐标，和窗口自己的缩放比例一乘就大了一圈、位置也偏（2026-12-18 实测）。"""
    import ctypes
    from ctypes import wintypes as w
    u = ctypes.WinDLL('user32', use_last_error=True)
    try:
        u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u.SetThreadDpiAwarenessContext(-4)                # 每个显示器各自的缩放（Win10 1703 起）
    except AttributeError:
        pass
    u.SetWindowPos.argtypes = [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]
    u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    for f in ('IsIconic', 'IsWindowVisible', 'SetForegroundWindow', 'GetDpiForWindow'):
        getattr(u, f).argtypes = [w.HWND]
    u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    u.GetWindowLongW.argtypes, u.SetWindowLongW.argtypes = [w.HWND, ctypes.c_int], [w.HWND, ctypes.c_int, ctypes.c_long]
    u.SetLayeredWindowAttributes.argtypes = [w.HWND, w.COLORREF, ctypes.c_ubyte, w.DWORD]
    return ctypes, w, u


def find():
    """小窗的窗口句柄；没开返回 None。"""
    if os.name != 'nt':
        return None
    ctypes, w, u = _u32()
    hit = []
    buf = ctypes.create_unicode_buffer(256)

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(h, _l):
        if u.IsWindowVisible(h) and u.GetWindowTextW(h, buf, 256) and buf.value.startswith(TITLE):
            u.GetClassNameW(h, buf, 256)
            if buf.value.startswith(('Chrome_WidgetWin', CLASS)):
                hit.append(h)
                return False
        return True
    u.EnumWindows(each, 0)
    return hit[0] if hit else None


def apply(hwnd, top, alpha):
    """置顶与否、不透明度（40～100）。"""
    _c, _w, u = _u32()
    u.SetWindowPos(hwnd, -1 if top else -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)     # 不改大小、位置，不抢焦点
    ex = u.GetWindowLongW(hwnd, -20)
    alpha = max(40, min(100, int(alpha)))
    if alpha < 100:
        u.SetWindowLongW(hwnd, -20, ex | 0x80000)                                     # WS_EX_LAYERED
        u.SetLayeredWindowAttributes(hwnd, 0, round(alpha * 2.55), 2)
    elif ex & 0x80000:
        u.SetLayeredWindowAttributes(hwnd, 0, 255, 2)


def show(hwnd):
    _c, _w, u = _u32()
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)
    u.SetForegroundWindow(hwnd)


def close():
    h = find()
    if h:
        _c, _w, u = _u32()
        u.PostMessageW(h, 0x0010, 0, 0)


def rect(hwnd):
    """窗口现在的 [左, 上, 宽, 高]；最小化时返回 None。"""
    ctypes, w, u = _u32()
    if u.IsIconic(hwnd):
        return None
    r = w.RECT()
    u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
    u.GetWindowRect(hwnd, ctypes.byref(r))
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


def place(hwnd, saved=None):
    """开出来以后摆到上次的大小和位置；没有记录（或那块屏幕不在了）就用小窗的默认大小，放在屏幕右边。
    浏览器已经开着时不听 --window-size，也不记应用窗口的位置（2026-12-18 实测），所以由工具来摆。"""
    ctypes, w, u = _u32()
    if saved and len(saved) == 4 and saved[2] >= 200 and saved[3] >= 200:
        x, y, cw, ch = saved
        u.MonitorFromRect.restype = w.HMONITOR
        if u.MonitorFromRect(ctypes.byref(w.RECT(x + 40, y, x + cw - 40, y + 40)), 0):      # 标题栏还够得着
            u.SetWindowPos(hwnd, None, x, y, cw, ch, 0x0004 | 0x0010)
            return
    work = w.RECT()
    u.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)                          # 不含任务栏的桌面范围
    try:
        k = (u.GetDpiForWindow(hwnd) or 96) / 96
    except AttributeError:
        k = 1
    cw, ch = round(SIZE[0] * k), min(round(SIZE[1] * k), work.bottom - work.top - 40)
    u.SetWindowPos(hwnd, None, work.right - cw - 24, work.top + 20, cw, ch, 0x0004 | 0x0010)
