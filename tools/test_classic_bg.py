# -*- coding: utf-8 -*-
"""后台提前生成一代主战者、重开工具不误判的自测（不读游戏文件）。python tools/test_classic_bg.py"""
import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svwb_skinswap import core, procwatch  # noqa: E402


def slow(*_a):
    time.sleep(600)


def prio(*_a):
    import ctypes
    k = ctypes.WinDLL('kernel32')
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    return k.GetPriorityClass(k.GetCurrentProcess())


def main():
    bad = 0

    def check(name, ok, extra=''):
        nonlocal bad
        bad += not ok
        print('✓' if ok else '✗', name, extra)

    # 1. 自带数据包的指纹：重新解压（修改时间变了）算没变；内容变了、没有了都算变
    tmp = tempfile.mkdtemp(prefix='svwb_bgtest_')
    try:
        a, b = os.path.join(tmp, '1', 'f.zip'), os.path.join(tmp, '2', 'f.zip')
        for p, t in ((a, 1e9), (b, 1.5e9)):
            os.makedirs(os.path.dirname(p))
            with open(p, 'wb') as fp:
                fp.write(b'x' * 3000000)
            os.utime(p, (t, t))
        one = core._content_sig(a)
        check('换了位置和修改时间：指纹不变', one == core._content_sig(b), one)
        with open(b, 'r+b') as fp:
            fp.seek(100)
            fp.write(b'y')
        check('内容变了、大小没变：指纹变', one != core._content_sig(b))
        check('文件不在', core._content_sig(os.path.join(tmp, 'no.zip')) == ['no.zip', None] and core._content_sig(None) == ['', None])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 2. 后台那一轮：取消时很快停下、子进程收干净，已做完的进缓存、失败的不重做
    sw = core.SkinSwapper.__new__(core.SkinSwapper)
    put = []
    sw._cache_put = lambda key, res: put.append(key)
    jobs = [(None,) * 5 + ('class' if i == 3 else 'image', None, None, None, f'k{i}', None, None) for i in range(12)]
    box = {}
    cancel = threading.Event()
    seen = []

    def gen(job):
        core._check(cancel)
        seen.append(job[9])
        if job[9] in ('k3', 'k0'):
            return box['p'].submit(prio).result(), [], {}
        return procwatch.result(box['p'], box['p'].submit(slow))
    threading.Timer(4, cancel.set).start()
    t, err = time.time(), None
    try:
        sw._classic_bg_run(jobs, list(range(12)), gen, [1], core._AnySet(threading.Event(), cancel), lambda p: box.update(p=p))
    except core.Cancelled:
        err = 'Cancelled'
    dt = time.time() - t
    ps = procwatch._procs(box['p'])
    check('取消后停下', err == 'Cancelled' and dt < 8, f'{dt:.1f} 秒（第 4 秒取消）')
    check('子进程收干净', not any(p.is_alive() for p in ps))
    check('战斗模型先做、做完的存了', seen[0] == 'k3' and sorted(put) == ['k0', 'k3'], f'{seen} {put}')
    # 3. 子进程是低优先级
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(1, initializer=core._classic_bg_child) as p:
        check('子进程低优先级', p.submit(prio).result() == 0x4000)
    print('问题', bad, '个')
    return bad


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
