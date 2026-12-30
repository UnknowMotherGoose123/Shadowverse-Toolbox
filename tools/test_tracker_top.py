"""记牌器小窗置顶的自测（svwb_skinswap/trackerwin.py 的 keep_top、server_tracker 的守护线程）：真的开两个小窗口比上下。

只在 Windows 上测；窗口很小，放在屏幕左上角，几秒就关。不碰真的记牌器小窗。用法：python tools/test_tracker_top.py
"""
import ctypes
import os
import sys
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from svwb_skinswap import server_tracker, trackerwin  # noqa: E402

FAILS = []


def check(ok, name, info=''):
    print(('  通过  ' if ok else '  失败  ') + name, '' if ok else info)
    if not ok:
        FAILS.append(name)


def windows():
    _c, w, u = trackerwin._u32()
    u.CreateWindowExW.restype = w.HWND
    u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    u.DestroyWindow.argtypes = [w.HWND]
    make = lambda ex, x, n: u.CreateWindowExW(ex | 0x08000000 | 0x80, 'Static', '自测', 0x90000000, x, 0, n, n, None, None, None, None)      # noqa: E731
    put = lambda h, where: u.SetWindowPos(h, where, 0, 0, 0, 0, 0x13)          # noqa: E731

    def above(a, b):
        h = u.GetWindow(b, 3)
        while h and h != a:
            h = u.GetWindow(h, 3)
        return bool(h)
    return u, make, put, above


def pump(u, sec):
    """窗口是这个线程开的：等的时候要处理消息，别的线程才改得动它。"""
    _c, w, _u = trackerwin._u32()
    m, end = w.MSG(), time.monotonic() + sec
    while time.monotonic() < end:
        while u.PeekMessageW(ctypes.byref(m), None, 0, 0, 1):
            u.DispatchMessageW(ctypes.byref(m))
        time.sleep(0.005)


def test_keep(u, make, put, above):
    print('[核对置顶]')
    small, game = make(0, 10, 60), make(0, 0, 120)
    yes, no = lambda n: True, lambda n: False
    top = lambda: bool(u.GetWindowLongW(small, -20) & 8)                       # noqa: E731
    try:
        check(trackerwin.keep_top(small, yes) == 'lost' and top(), '没有置顶属性：补上')
        check(trackerwin.keep_top(small, yes) == '', '好好的：不动')
        put(game, -1)
        check(top() and above(game, small), '重现：游戏自己也置顶时会盖住小窗，小窗的置顶属性还在')
        check(trackerwin.keep_top(small, no) == '' and above(game, small), '盖住它的不是游戏（截图工具等）：不去抢')
        seen = []
        before = trackerwin.rect(small)
        check(trackerwin.keep_top(small, lambda n: seen.append(n) or True) == 'cover' and above(small, game), '被游戏盖住：放回最上面')
        check(seen == [os.path.basename(sys.executable).lower()] or seen and seen[0].startswith('python'), '认得出盖住它的是哪个程序', seen)
        check(trackerwin.rect(small) == before and trackerwin.keep_top(small, yes) == '', '位置和大小不变，之后不再动')
        put(game, -1)
        u.SetWindowPos(game, None, 300, 0, 0, 0, 0x15)
        check(trackerwin.keep_top(small, yes) == '', '游戏窗口没有盖到小窗：不动')
        u.ShowWindow(small, 6)
        put(small, -2)
        check(trackerwin.keep_top(small, yes) == '' and not top(), '最小化时不动')
    finally:
        u.DestroyWindow(small)
        u.DestroyWindow(game)


def test_guard(u, make, put, above):
    print('[后台看着]')
    import threading
    small, game = make(0, 10, 60), make(0, 0, 120)
    box = {'h': small}

    class B(server_tracker.TrackerMixin):
        GUARD = 0.05, 0.4
        lock, quit_event = threading.RLock(), threading.Event()
        cfg = {'tracker': {'top': True, 'alpha': 100}}

        def _save_cfg(self):
            pass
    b = B()
    real, calls = (trackerwin.find, server_tracker.is_game_proc_name, trackerwin.keep_top), []
    trackerwin.find, server_tracker.is_game_proc_name = lambda: box['h'], lambda n, own: True
    trackerwin.keep_top = lambda h, f: calls.append((time.monotonic(), real[2](h, f))) or calls[-1][1]

    def until(fn, t=3):
        end = time.monotonic() + t
        while time.monotonic() < end and not fn():
            pump(u, 0.01)
        return fn()
    try:
        b._tracker_guard()
        one = b._trk_guard
        b._tracker_guard()
        check(b._trk_guard is one, '同时只有一个线程')
        check(until(lambda: u.GetWindowLongW(small, -20) & 8), '开出来就置顶')
        put(game, -1)
        check(until(lambda: above(small, game)), '游戏后来盖上去：自己放回来')
        b.tracker_win({'top': False})
        pump(u, 0.3)
        check(not u.GetWindowLongW(small, -20) & 8, '用户取消置顶后不再顶上来')
        b.tracker_win({'top': True})
        del calls[:]
        end = time.monotonic() + 1.5
        while time.monotonic() < end:                          # 游戏一直往上顶
            put(game, -1)
            pump(u, 0.01)
        check(sum(w == 'cover' for _t, w in calls) <= 10, '游戏一直往上顶：放慢，不来回闪', len(calls))
        box['h'] = None
        check(until(lambda: not one.is_alive(), 6), '小窗关了：线程结束')
    finally:
        b.quit_event.set()
        until(lambda: not (b._trk_guard and b._trk_guard.is_alive()))
        trackerwin.find, server_tracker.is_game_proc_name, trackerwin.keep_top = real
        u.DestroyWindow(small)
        u.DestroyWindow(game)


def test_open():
    print('[已经开着再点一次]')
    did = []
    keep = {k: getattr(trackerwin, k) for k in ('find', 'show', 'apply')}
    trackerwin.find, trackerwin.show, trackerwin.apply = lambda: 7, lambda h: did.append('show'), lambda h, top, alpha: did.append((h, top, alpha))
    try:
        me = types.SimpleNamespace(_tracker_cfg=lambda: {'top': True, 'alpha': 80}, _trk_pin=server_tracker.TrackerMixin._trk_pin, _tracker_guard=lambda: did.append('guard'))
        server_tracker.TrackerMixin.tracker_open(me)
        check(did == ['show', (7, True, 80), 'guard'], '叫到前面，并按设置重新置顶', did)
    finally:
        for k, v in keep.items():
            setattr(trackerwin, k, v)


if __name__ == '__main__':
    if os.name != 'nt':
        print('只在 Windows 上测，跳过')
        sys.exit(0)
    fns = windows()
    test_keep(*fns)
    test_guard(*fns)
    test_open()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.exit(bool(FAILS))
