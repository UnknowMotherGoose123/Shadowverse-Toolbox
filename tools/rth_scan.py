"""exe 启动时最先运行（PyInstaller 的 runtime hook）：用几个线程把刚解压出来的组件都打开一次。

单文件 exe 每次启动都把 70 个左右的 .dll / .pyd 重新解压到临时目录，杀毒软件在第一次打开每个新文件时扫描它，
打开的一方要等它扫完。照常一个个载入就要一个个等，共 1 秒多；提前同时打开，扫描并排进行，约 0.3 秒（2026-12-25 实测）。
每个文件照样会被扫到。打不开的不管：真正载入时会照常报错。
"""
import os
import sys
import threading


def _files(base):
    out = []
    for root, _dirs, files in os.walk(base):
        for f in files:
            if f.lower().endswith(('.dll', '.pyd')):
                p = os.path.join(root, f)
                try:
                    out.append((os.path.getsize(p), p))
                except OSError:
                    pass
    return [p for _, p in sorted(out)]            # 从后面取：大的先开，扫得最久


def _open(todo):
    while True:
        try:
            p = todo.pop()
        except IndexError:
            return
        try:
            with open(p, 'rb') as fp:
                fp.read(1)
        except OSError:
            pass


if os.name == 'nt' and '--multiprocessing-fork' not in sys.argv:      # 子进程用的是同一批文件，已经扫过
    _todo = _files(sys._MEIPASS)
    for _ in range(8):
        threading.Thread(target=_open, args=(_todo,), daemon=True).start()
