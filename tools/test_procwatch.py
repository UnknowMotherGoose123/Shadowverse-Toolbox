# -*- coding: utf-8 -*-
"""进程池看门狗自测：子进程卡死能脱身，忙着的不误杀。python tools/test_procwatch.py"""
import os
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

os.environ['SVWB_NO_GPU'] = '1'             # 这里测的是处理器编码用的进程池
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svwb_skinswap import procwatch, texfit  # noqa: E402


def hang(*_a):
    time.sleep(600)


def busy(sec):
    t = time.time()
    while time.time() - t < sec:
        sum(range(20000))
    return 'ok'


def main():
    bad = 0

    def check(name, ok, extra=''):
        nonlocal bad
        bad += not ok
        print('✓' if ok else '✗', name, extra)

    # 1. 子进程一直不动：到时间抛 PoolStuck，子进程真的没了；同时等着的其它线程也都脱身
    pool = ProcessPoolExecutor(2)
    futs = [pool.submit(hang) for _ in range(5)]
    errs, t = [], time.time()

    def waiter(f):
        try:
            procwatch.result(pool, f, 4)
        except Exception as ex:
            errs.append(type(ex).__name__)
    ts = [threading.Thread(target=waiter, args=(f,), daemon=True) for f in futs]
    [x.start() for x in ts]
    time.sleep(2)
    ps = procwatch._procs(pool)
    [x.join(40) for x in ts]
    check('卡死能脱身', len(errs) == 5 and 'PoolStuck' in errs, f'{time.time() - t:.1f} 秒 {errs}')
    time.sleep(1)
    check('子进程已结束', len(ps) == 2 and not any(p.is_alive() for p in ps))
    # 2. 一直在算、时间超过限度：不能误杀
    pool = ProcessPoolExecutor(2)
    try:
        check('忙着的不误杀', procwatch.result(pool, pool.submit(busy, 9), 4) == 'ok')
    except Exception as ex:
        check('忙着的不误杀', False, repr(ex))
    pool.shutdown()
    # 3. 贴图编码：进程池卡死 → 本进程编码，结果和正常的一样，之后不再开进程池
    from PIL import Image
    img = Image.effect_noise((2048, 2048), 60).convert('RGBA')
    want = texfit._encode_image(img, 25)
    from svwb_skinswap import _bc7worker
    real, idle = _bc7worker.encode, procwatch.IDLE_ENCODE
    texfit.shutdown_pool()
    _bc7worker.encode, procwatch.IDLE_ENCODE = hang, 4
    try:
        t = time.time()
        got = texfit._encode_image(img, 25)
        check('编码卡死后结果一致', got == want, f'{time.time() - t:.1f} 秒')
        check('之后不再开进程池', texfit.POOL_OK is False)
    finally:
        _bc7worker.encode, procwatch.IDLE_ENCODE, texfit.POOL_OK = real, idle, True
        texfit.shutdown_pool()
    # 4. 编码到一半时别的线程要关进程池：编码完再关，不能改成单进程重做
    started, go = threading.Event(), threading.Event()
    real_crop = Image.Image.crop

    def crop(self, *a, **k):
        if not started.is_set():
            started.set()
            go.wait(20)
        return real_crop(self, *a, **k)
    Image.Image.crop = crop
    try:
        with ThreadPoolExecutor(1) as ex:
            fut = ex.submit(texfit._bc7_parallel, img)
            started.wait(20)
            pool = texfit._pool
            texfit.shutdown_pool()
            kept = texfit._pool is pool is not None
            go.set()
            check('编码途中不关进程池，编码完才关', kept and fut.result() == want and texfit._pool is None)
    finally:
        Image.Image.crop = real_crop
        texfit.shutdown_pool()
    print('问题', bad, '个')
    return bad


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
