"""游戏目录的文件访问层。

电脑版直接读写本地文件（LocalFS，就是原来的 os/open/shutil 调用）。手机版的游戏目录在 Android/data 下，
App 自己读写不了，要经 Shizuku 文件服务，启动时用 set_backend() 换成手机版的实现。
只有“游戏目录里的文件”走这里；工具自己的备份、缓存、配置还是普通文件操作。
"""
import os
import shutil
import sys
import threading
import time
from . import errlog


class FilesBusy(OSError):
    """有几个游戏文件读不了或写不进去（被别的程序占用、只读），其余的已经处理完。
    paths：没处理成的文件；done：处理成了几个。"""

    def __init__(self, paths, done=0, why=''):
        super().__init__('、'.join(os.path.basename(str(p)) for p in paths) + f' 读不了或写不进去（{why}）')
        self.paths, self.done = list(paths), done


class LocalFS:
    def getsize(self, p):
        """文件大小；不存在返回 -1。"""
        try:
            return os.path.getsize(p)
        except OSError:
            return -1

    def exists(self, p):
        return os.path.exists(p)

    def isfile(self, p):
        return os.path.isfile(p)

    def isdir(self, p):
        return os.path.isdir(p)

    def stat_key(self, p):
        """(修改时间纳秒, 大小)，不存在返回 None。用来判断文件有没有变。"""
        try:
            st = os.stat(p)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def read(self, p):
        with open(p, 'rb') as fp:
            return fp.read()

    def write_atomic(self, p, data):
        """先写临时文件再替换，替换前游戏读到的始终是完整文件。"""
        tmp = p + '.svwbtmp'
        try:
            with open(tmp, 'wb') as fp:
                fp.write(data)
            os.replace(tmp, p)
        except BaseException:
            self.remove(tmp)                    # 写不进去时不在游戏目录里留下临时文件
            raise

    def copy_out(self, src, dst):
        """游戏目录里的文件 → 本地文件。"""
        shutil.copyfile(src, dst)

    def copy_in(self, src, dst):
        """本地文件 → 游戏目录（原子替换）。"""
        tmp = dst + '.svwbtmp'
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        except BaseException:
            self.remove(tmp)
            raise

    def local_path(self, p, cache_dir=None):
        """拿到一个能直接交给 sqlite3 等库打开的本地路径（电脑版就是原路径）。"""
        return p

    def listdir(self, p):
        """目录里的名字；目录不存在返回 []。"""
        try:
            return os.listdir(p)
        except OSError:
            return []

    def remove(self, p):
        try:
            os.remove(p)
        except OSError:
            pass

    def makedirs(self, p):
        os.makedirs(p, exist_ok=True)


FS = LocalFS()


class _WriteBuffer:
    """把一部分游戏文件（match 认出来的）的写入先攒在内存里，读的时候先读攒着的，结束时只把内容真的变了的写回。
    2026-12-11 提速：每次替换游戏代码 View.bytes（18 MB）先还原、再分几步打补丁，每一步都整个写一遍，
    内容多半和替换前一样（一次替换要写 12 次、180 MB）。其它操作照原样转给 base。"""

    def __init__(self, base, match):
        self._base, self._match, self._buf = base, match, {}
        self._tid = threading.get_ident()
        self.passed = 0         # 没攒、直接写进游戏的次数（2026-12-21：一次都没有时替换还能安全取消，见 core._cancel_guard）

    def _mine(self):
        return threading.get_ident() == self._tid

    def __getattr__(self, name):
        return getattr(self._base, name)

    def _k(self, p):
        p = str(p)
        return os.path.normcase(os.path.abspath(p)) if self._match(p) else None

    def _get(self, p):
        if not self._mine():
            return None, False
        k = self._k(p)
        return (k, self._buf[k]) if k in self._buf else (k, False)

    def getsize(self, p):
        k, v = self._get(p)
        if v is False:
            return self._base.getsize(p)
        return -1 if v[1] is None else len(v[1])

    def exists(self, p):
        k, v = self._get(p)
        return self._base.exists(p) if v is False else v[1] is not None

    def isfile(self, p):
        k, v = self._get(p)
        return self._base.isfile(p) if v is False else v[1] is not None

    def stat_key(self, p):
        k, v = self._get(p)
        if v is False:
            return self._base.stat_key(p)
        if v[1] is None:
            return None
        # 每次写入都换一条新记录；同一份不可变内容只需扫描一次。
        import zlib
        if v[2] is None:
            v[2] = ('buffered', len(v[1]), zlib.crc32(v[1]))
        return v[2]

    def read(self, p):
        k, v = self._get(p)
        if v is False:
            return self._base.read(p)
        if v[1] is None:
            raise FileNotFoundError(p)
        return v[1]

    def write_atomic(self, p, data):
        if not self._mine():
            return self._base.write_atomic(p, data)
        k = self._k(p)
        if k is None:
            self.passed += 1
            return self._base.write_atomic(p, data)
        self._buf[k] = [str(p), bytes(data), None]

    def copy_out(self, src, dst):
        k, v = self._get(src)
        if v is False:
            return self._base.copy_out(src, dst)
        if v[1] is None:
            raise FileNotFoundError(src)
        with open(dst, 'wb') as fp:
            fp.write(v[1])

    def copy_in(self, src, dst):
        if not self._mine():
            return self._base.copy_in(src, dst)
        k = self._k(dst)
        if k is None:
            self.passed += 1
            return self._base.copy_in(src, dst)
        with open(src, 'rb') as fp:
            self._buf[k] = [str(dst), fp.read(), None]

    def remove(self, p):
        if not self._mine():
            return self._base.remove(p)
        k = self._k(p)
        if k is None:
            self.passed += 1
            return self._base.remove(p)
        self._buf[k] = [str(p), None, None]

    def discard(self):
        """攒着的全部丢掉（替换在写游戏文件之前被取消：游戏代码保持原样）。"""
        self._buf.clear()

    def flush(self):
        """攒着的写回游戏目录：内容和现在游戏里的一样就不写。返回实际写了几个。
        有写不进去的：其余的照样写完，最后抛 FilesBusy 说明是哪几个。"""
        n, bad, why = 0, [], ''
        for k, (p, data, _stamp) in list(self._buf.items()):
            if data is None:
                if self._base.getsize(p) >= 0:
                    self._base.remove(p)
                    n += 1
                continue
            try:
                cur = self._base.read(p) if self._base.getsize(p) == len(data) else None
            except OSError:
                cur = None
            if cur != data:
                try:
                    self._base.write_atomic(p, data)
                except OSError as ex:
                    bad.append(p)
                    why = str(ex)
                    continue
                n += 1
            self._buf.pop(k, None)
        if bad:
            raise FilesBusy(bad, n, why)
        return n


def is_code_file(p):
    """游戏代码类文件（热更新程序集 *.bytes、国际服 GameAssembly.dll、手机热更新版本号 *.txt）。
    资源缓存 dat 里的文件是哈希名、没有扩展名，不算。"""
    return os.path.basename(str(p)).lower().endswith(('.bytes', '.dll', '.txt'))


class buffered:
    """with gamefs.buffered(is_code_file): ... —— 期间 FS 换成写入缓冲，结束时写回（嵌套时只有最外层生效）。"""

    def __init__(self, match=is_code_file):
        self.match = match
        self.wb = None
        self.base = None

    def __enter__(self):
        global FS
        if isinstance(FS, _WriteBuffer) and FS._mine():
            return FS
        self.base = FS
        self.wb = FS = _WriteBuffer(self.base, self.match)
        return self.wb

    def __exit__(self, *exc):
        global FS
        if self.wb is None:
            return False
        FS = self.base
        try:
            self.wb.flush()
        except FilesBusy:
            if exc[0] is None:
                raise
            errlog.note()                       # 前面已经出错了：报原来的错，别被这个盖掉
        return False


class _AndroidRecoverFS:
    """手机版兜底：文件服务在后台掉线时自动触发一次 GameFs.bind 重连并重试。"""

    def __init__(self, base):
        self._base = base
        if hasattr(base, 'prefetch') and hasattr(base, '_dirs'):
            self._fresh_from_end(base)

    @staticmethod
    def _fresh_from_end(base):
        """安装包里的 svfs 从开始列目录时起算缓存时间（TTL 10 秒）。平板上列一次整个 dat 就要十来秒，刚列完就过期，
        每查一个文件都重新列一遍（2026-12-27 反馈：主战者列表一直加载不出来）。改成从列完起算；写在这里，更新包就能带上。"""
        real = base.prefetch

        def prefetch(root):
            start = time.monotonic()
            if not real(root):
                return False
            end, top = time.monotonic(), str(root).replace('\\', '/').rstrip('/')
            for d, (t, ents) in list(base._dirs.items()):
                if t >= start and (d == top or d.startswith(top + '/')):
                    base._dirs[d] = (end, ents)
            return True
        base.prefetch = prefetch

    def __getattr__(self, name):
        attr = getattr(self._base, name)
        if not callable(attr):
            return attr

        def wrapped(*args, **kwargs):
            _ensure_android_fs()
            try:
                return attr(*args, **kwargs)
            except Exception as ex:
                msg = str(ex)
                if any(k in msg for k in ('文件服务', 'DeadObject', 'RemoteException')):
                    _ensure_android_fs(force=True)
                    return attr(*args, **kwargs)
                raise

        return wrapped


def _ensure_android_fs(force=False):
    if not hasattr(sys, 'getandroidapilevel'):
        return
    try:
        from java import jclass
        g = jclass('io.github.svtoolbox.GameFs')
        if (force or not g.ready()) and g.shizukuGranted():
            g.bind(8000)
    except Exception:
        errlog.note()


def is_local():
    """游戏文件能不能直接用 open 打开。手机上要经 Shizuku 文件服务，自己打开会被系统拒绝。"""
    fs = FS
    while '_base' in vars(fs):
        fs = vars(fs)['_base']
    return isinstance(fs, LocalFS)


def set_backend(fs):
    global FS
    if hasattr(sys, 'getandroidapilevel') and not isinstance(fs, (LocalFS, _WriteBuffer, _AndroidRecoverFS)):
        fs = _AndroidRecoverFS(fs)
    FS = fs


def fs():
    return FS
