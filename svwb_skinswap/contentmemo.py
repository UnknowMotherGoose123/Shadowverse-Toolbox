"""按内容记住分析结果：同一份游戏代码，启动检查、体检、替换前后要各看好几遍，每遍用纯 Python 解析几十到几百毫秒。

只用在「结果完全由参数决定」的函数上（字节内容按 SHA-1 比，不看修改时间）。出错的不记；返回的是副本，调用的人改了也不影响下次。
"""
import copy
import functools
import hashlib
import threading


def by_content(keep=12):
    def deco(fn):
        memo, lock = {}, threading.Lock()

        @functools.wraps(fn)
        def call(*args):
            key = tuple(hashlib.sha1(a).digest() if isinstance(a, (bytes, bytearray, memoryview)) else a for a in args)
            with lock:
                hit = memo.pop(key, None)
                if hit is not None:
                    memo[key] = hit                 # 挪到最后：最近用过
            if hit is None:
                hit = (fn(*args),)
                with lock:
                    memo[key] = hit
                    while len(memo) > keep:
                        del memo[next(iter(memo))]
            return copy.deepcopy(hit[0])
        return call
    return deco
