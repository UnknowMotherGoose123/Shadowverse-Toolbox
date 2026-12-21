"""手机外壳（android/.../svapp.py）启动时会改写 server.game_running、server.detect_game_dirs（换成经 Shizuku 的实现）。
2026-12-21 server.py 拆成几个文件后，Backend 的大部分方法在 server_*.py 里，它们直接用自己的名字就看不到改写，
所以经这里转一下：每次调用都去 server 模块上取当前的那个。不要把这里的名字导出到 server 上（会自己调自己）。"""
import sys


def _server():
    return sys.modules[__package__ + '.server']


def game_running(*a, **k):
    return _server().game_running(*a, **k)


def detect_game_dirs(*a, **k):
    return _server().detect_game_dirs(*a, **k)
