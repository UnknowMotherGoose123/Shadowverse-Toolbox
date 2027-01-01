"""游戏代码补丁（hotfix / parkpatch 的 apply、revert、repair）按内容缓存。

2026-12-11 提速：每次替换都要把 18 MB 的 View.bytes（两份副本）和 Presentation.bytes 用纯 Python 解析好几遍
（还原 → 修复 → 打补丁 → 查状态），约 2 秒，可输入多半和上次一样。这里把一次调用看成「读了哪些游戏文件、
读到的是什么（修改时间 + 大小，写入缓冲里的按内容校验和）、写出了什么」：下次同一个函数、同样的参数、
这些文件也都没变，就直接把上次写出的内容写回去、返回上次的结果。

只记当前线程的文件操作（别的线程同时读游戏文件不算进去）。被调用的函数自己写过的文件，之后再读不算输入。
结果和写出的内容存在贴图编码缓存目录（texcache，随它一起按大小清理），关了工具再开也能命中；
任何一步对不上（缺文件、读不出）都当没命中，照常调用。
"""
import hashlib
import json
import os
import threading

from . import errlog
from . import gamefs
from . import texfit as _texfit

VER = 'fm-4'         # read 记录实际读到的内容，磁盘和还原缓冲之间可复用。fm-4：缓存改用 JSON 存
_LOCK = threading.Lock()
_MEM = {}               # 键 → [条目]（本次运行里的，省得每次读盘）
_MEM_MAX = 6


def _norm(v):
    if isinstance(v, (tuple, list)):
        return [_norm(x) for x in v]
    return v


def _pack(v):
    """返回值 → 能存成 JSON 的样子。元组、字典、字节带上类型标记，取回来和原来完全一样；别的类型不缓存（抛 TypeError）。"""
    t = type(v)
    if v is None or t in (bool, int, float, str):
        return v
    if t is list:
        return [_pack(x) for x in v]
    if t is tuple:
        return {'t': [_pack(x) for x in v]}
    if t is dict:
        return {'d': [[_pack(k), _pack(x)] for k, x in v.items()]}
    if t is bytes:
        return {'b': v.hex()}
    raise TypeError(f'这种返回值存不了：{t.__name__}')


def _unpack(v):
    if isinstance(v, list):
        return [_unpack(x) for x in v]
    if isinstance(v, dict):
        (kind, x), = v.items()
        if kind == 'b':
            return bytes.fromhex(x)
        return tuple(_unpack(i) for i in x) if kind == 't' else {_unpack(k): _unpack(i) for k, i in x}
    return v


def _code_id():
    """补丁代码本身的标识：版本号 + 构建号；直接跑源码时再加上这几个文件的修改时间（开发时改了代码不会误用旧结果）。"""
    from . import hotpatch
    parts = [VER, json.dumps(list(hotpatch.running_key()), default=str)]
    here = os.path.dirname(os.path.abspath(__file__))
    sub = os.path.join(here, 'hotfix')          # 2026-12-21 hotfix.py 拆成了子包：里面每个文件都算
    names = [os.path.join('hotfix', f) for f in sorted(os.listdir(sub)) if f.endswith('.py')] if os.path.isdir(sub) else []
    for fn in names + ['parkpatch.py', 'petpatch.py', 'hotfix_intl.py', 'filememo.py', 'gamefs.py']:
        p = os.path.join(here, fn)
        try:
            st = os.stat(p)
            parts.append(f'{fn}:{st.st_size}:{st.st_mtime_ns}')
        except OSError:
            pass
    return '|'.join(parts)


class _Recorder:
    """包在 gamefs.FS 外面：记下当前线程的查询（方法、路径、结果）和写入（路径 → 内容 / None 表示删除）。"""

    def __init__(self, base):
        self._base = base
        self._tid = threading.get_ident()
        self.q = []
        self.w = {}
        self.failed = False         # 有文件读不了（被占用）：结果只对这一次有效，不能存

    def __getattr__(self, name):
        return getattr(self._base, name)

    def _mine(self, p):
        return threading.get_ident() == self._tid and str(p) not in self.w

    def _ask(self, m, p, v):
        if self._mine(p):
            self.q.append([m, str(p), _norm(v)])
        return v

    def _try(self, fn, p, *args):
        """读文件。文件在却读不了的记下来：补丁函数多半会把异常当成「认不出代码」，修改时间又没变，存下来就一直错。"""
        try:
            return fn(p, *args)
        except OSError:
            if threading.get_ident() == self._tid and self._base.stat_key(p) is not None:
                self.failed = True
            raise

    def read(self, p):
        if not self._mine(p):
            return self._base.read(p)
        before = _norm(self._base.stat_key(p))
        try:
            data = self._try(self._base.read, p)
        except OSError:
            self.q.append(['stat_key', str(p), before])
            raise
        self.q.append(['content', str(p), [before, len(data), hashlib.sha256(data).hexdigest()]])
        return data

    def copy_out(self, src, dst):
        if self._mine(src):
            self.q.append(['stat_key', str(src), _norm(self._base.stat_key(src))])
        return self._try(self._base.copy_out, src, dst)

    def getsize(self, p):
        return self._ask('getsize', p, self._base.getsize(p))

    def exists(self, p):
        return self._ask('exists', p, self._base.exists(p))

    def isfile(self, p):
        return self._ask('isfile', p, self._base.isfile(p))

    def isdir(self, p):
        return self._ask('isdir', p, self._base.isdir(p))

    def stat_key(self, p):
        return self._ask('stat_key', p, self._base.stat_key(p))

    def listdir(self, p):
        v = self._base.listdir(p)
        self._ask('listdir', p, sorted(v))
        return v

    def write_atomic(self, p, data):
        if threading.get_ident() == self._tid:
            self.w[str(p)] = bytes(data)
        return self._base.write_atomic(p, data)

    def copy_in(self, src, dst):
        if threading.get_ident() == self._tid:
            with open(src, 'rb') as fp:
                self.w[str(dst)] = fp.read()
        return self._base.copy_in(src, dst)

    def remove(self, p):
        if threading.get_ident() == self._tid:
            self.w[str(p)] = None
        return self._base.remove(p)


def _query(m, p):
    fs = gamefs.FS
    v = getattr(fs, m)(p)
    return _norm(sorted(v) if m == 'listdir' else v)


def _valid(ent):
    try:
        for m, p, v in ent['q']:
            if m == 'content':
                # 只有 read 的依赖能按内容复用；函数显式查过时间、目录、存在性时仍须逐项相同。
                stamp, size, digest = v
                if stamp is not None and _query('stat_key', p) == stamp:
                    continue
                if gamefs.FS.getsize(p) != size or hashlib.sha256(gamefs.FS.read(p)).hexdigest() != digest:
                    return False
            elif _query(m, p) != v:
                return False
        return True
    except Exception:
        return False


def _blob_get(h):
    return _texfit.cache_get(h, '.cmb')


def _load(key):
    with _LOCK:
        mem = _MEM.get(key)
    if mem is not None:
        return mem
    raw = _texfit.cache_get(key, '.cm')
    if raw is None:
        return []
    try:
        ents = json.loads(raw)
    except Exception:
        return []
    with _LOCK:
        _MEM[key] = ents
    return ents


def _save(key, ents):
    with _LOCK:
        _MEM[key] = ents
        while len(_MEM) > 64:
            _MEM.pop(next(iter(_MEM)))
    try:
        _texfit.cache_put(key, '.cm', json.dumps(ents).encode('utf-8'))
    except Exception:
        errlog.note()


def call(name, fn, *args, **kw):
    """fn(*args, **kw)，按「参数 + 读到的游戏文件」缓存它对游戏文件的写入和返回值。"""
    try:
        key = hashlib.sha1('|'.join([_code_id(), name, json.dumps([args, kw], sort_keys=True, default=str)])
                           .encode('utf-8')).hexdigest()
    except Exception:
        return fn(*args, **kw)
    for ent in _load(key):
        if not _valid(ent):
            continue
        blobs = {}
        ok = True
        for p, h in ent['w']:
            if h is None or h in blobs:  # 同一内容的多个副本只读、校验一次，仍按原顺序逐份写
                continue
            b = _blob_get(h)
            if b is None or hashlib.sha1(b).hexdigest() != h:
                ok = False
                break
            blobs[h] = b
        if not ok:
            continue
        fs = gamefs.FS
        for p, h in ent['w']:
            if h is None:
                fs.remove(p)
            else:
                fs.write_atomic(p, blobs[h])
        return _unpack(ent['res'])
    base = gamefs.FS
    rec = _Recorder(base)
    gamefs.FS = rec
    try:
        res = fn(*args, **kw)
    finally:
        gamefs.FS = base
    if rec.failed:
        return res
    try:
        w = []
        stored = set()
        for p, data in rec.w.items():
            if data is None:
                w.append([p, None])
                continue
            h = hashlib.sha1(data).hexdigest()
            if h not in stored:
                _texfit.cache_put(h, '.cmb', data)
                stored.add(h)
            w.append([p, h])
        ent = {'q': rec.q, 'w': w, 'res': _pack(res)}
        ents = [ent] + [e for e in _load(key) if e['q'] != ent['q']][:_MEM_MAX - 1]
        _save(key, ents)
    except Exception:
        errlog.note()
    return res
