# -*- coding: utf-8 -*-
"""进程池看门狗：等子进程的结果，但不无限期地等（2026-12-18）。

出现过的问题：一键替换一直停在「生成替换内容 95%」。子进程没起来或卡住时（常见的是内存不够：导入到一半报 MemoryError、
系统一直换页），`future.result()` 会永远等下去——进程还在、没报错，池子也就不算坏。这里隔一会儿看一眼池子里的子进程有没有
在用 CPU：有事没做完、却连着 idle 秒一点没动，就当卡死，把它们结束掉并抛 PoolStuck，调用的地方改在本进程里做。
只看有没有动静，不限总时长：慢的电脑照样能等到做完。
"""
import os
import threading
import time
from concurrent.futures import FIRST_COMPLETED, wait

IDLE = 90               # 子进程多久没动静算卡死（一代生成的子进程里可能在等它自己那层编码进程，所以比下面的长）
IDLE_ENCODE = 25        # 编码大贴图的子进程：一块只要零点几秒
_LOCK = threading.Lock()


class PoolStuck(RuntimeError):
    pass


def _cpu(pid):
    """进程用掉的 CPU 时间（秒）；进程没了或读不到返回 None。"""
    if os.name != 'nt':
        try:
            with open(f'/proc/{pid}/stat') as fp:
                f = fp.read().rsplit(')', 1)[1].split()
            return (int(f[11]) + int(f[12])) / 100
        except (OSError, IndexError, ValueError):
            return None
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32')
    k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    h = k.OpenProcess(0x1000, False, pid)                     # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        return sum((x.dwHighDateTime << 32 | x.dwLowDateTime) / 1e7 for x in t[2:])
    finally:
        k.CloseHandle(h)


def _procs(pool):
    try:
        return list((getattr(pool, '_processes', None) or {}).values())
    except RuntimeError:                                      # 正好在增减
        return []


def stuck(pool, idle):
    """池子里的子进程是不是连着 idle 秒没动静。几个线程一起等同一个池子时共用一份记录。"""
    now = time.monotonic()
    with _LOCK:
        st = getattr(pool, '_svwb_watch', None)
        if st is None:
            st = pool._svwb_watch = {'at': 0.0, 'cpu': {}, 'moved': now}
        if now - st['at'] >= 1:
            if st['at'] and now - st['at'] > 15:
                st['moved'] = now                             # 中间没人看过（或电脑睡眠了）：重新计时
            st['at'] = now
            cpu = {p.pid: _cpu(p.pid) for p in _procs(pool)}
            # 空等的 Python 进程也会零星用一点点，0.1 秒以上才算真的在干活；进程有增减也算动静
            if set(cpu) != set(st['cpu']) or any((v or 0) - (st['cpu'][p] or 0) > 0.1 for p, v in cpu.items()):
                st['cpu'], st['moved'] = cpu, now
        return now - st['moved'] > idle


def kill(pool):
    """结束池子里的子进程（连同它们自己开的），不等它们。"""
    ps = _procs(pool)
    pool._svwb_dead = True
    try:
        pool.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass  # 进程可能已经退出
    for p in ps:
        try:
            if os.name == 'nt':
                import subprocess
                subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], creationflags=0x08000000,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            p.kill()
        except Exception:
            pass  # 进程可能已经退出


def close(pool, timeout=10):
    """用完收尾：等子进程自己退出，最多等 timeout 秒，还不走的直接结束（shutdown(wait=True) 没有时限）。"""
    ps = _procs(pool)
    if getattr(pool, '_svwb_dead', False):
        return
    pool.shutdown(wait=False, cancel_futures=True)
    end = time.monotonic() + timeout
    for p in ps:
        try:
            p.join(max(0.0, end - time.monotonic()))
            if p.is_alive():
                p.kill()
        except Exception:
            pass  # 进程可能已经退出


def result(pool, fut, idle=IDLE):
    """等 fut 的结果；池子卡死就结束它并抛 PoolStuck。"""
    while not wait([fut], timeout=1, return_when=FIRST_COMPLETED)[0]:
        if stuck(pool, idle):
            kill(pool)
            raise PoolStuck(f'子进程 {idle} 秒没有动静，已结束')
    return fut.result()
