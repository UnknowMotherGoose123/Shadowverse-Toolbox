"""手机版的游戏目录访问实现（替换 svwb_skinswap.gamefs.LocalFS）：全部经 Shizuku 文件服务（shell 身份）读写。"""
import hashlib
import os
import posixpath
import shutil
import threading
import time

from svmobile import GameFs, gopen


class ShizukuFS:
    TTL = 10.0                    # 目录列表缓存几秒（查几千个文件是否下载时，整个 dat 只列一次）

    def __init__(self):
        self._local = {}          # 游戏文件 → (stat_key, 本地副本路径)
        self._dirs = {}           # 目录 → (时间, {名字: (是否目录, 大小, 修改时间毫秒)} 或 None)
        self._lock = threading.Lock()
        self._prefetch_lock = threading.Lock()
        self._local_lock = threading.Lock()

    @staticmethod
    def _norm(p):
        return p.replace('\\', '/').rstrip('/')

    def prefetch(self, root):
        """一次拿到 root 下整棵目录树（经管道传回），填满目录缓存。查几千个文件前先调一次。
        传到一半文件服务被系统结束的话，读到的只有前半截，看上去和传完了一样：核对服务前后是不是同一个进程，不是就不要。"""
        root = self._norm(root)
        try:
            who = str(GameFs.whoami())
        except Exception:
            return False
        fd = GameFs.listTreeFd(root)
        if fd < 0:
            return False
        now = time.monotonic()
        tree = {root: {}}
        with os.fdopen(fd, 'r', encoding='utf-8') as fp:
            for line in fp:
                if not line.endswith('\n'):
                    return False                      # 断在一行中间
                kind, size, mtime, rel = line.rstrip('\n').split('\t', 3)
                parent, name = posixpath.split(f'{root}/{rel}')
                tree.setdefault(parent, {})[name] = (kind == 'd', int(size), int(mtime))
                if kind == 'd':
                    tree.setdefault(f'{root}/{rel}', {})
        try:
            if str(GameFs.whoami()) != who:
                return False
        except Exception:
            return False
        with self._lock:
            for d in [d for d in self._dirs if d.startswith(root + '/') and d not in tree]:
                del self._dirs[d]                     # 已经不在了的目录：旧记录不能再用
            for d, ents in tree.items():
                self._dirs[d] = (now, ents)
        return True

    def _listing(self, d):
        d = self._norm(d)
        now = time.monotonic()
        with self._lock:
            hit = self._dirs.get(d)
        if hit and now - hit[0] < self.TTL:
            return hit[1]
        if '/dat/' in d + '/' and not d.endswith('/dat'):
            # dat 下面几百个子目录：第一次碰到就把整个 dat 一次列出来
            base = d[:d.index('/dat/') + 4]            # 带上后面的斜杠找：路径前面有 /data
            with self._prefetch_lock:
                with self._lock:
                    hit = self._dirs.get(base)
                fresh = bool(hit and time.monotonic() - hit[0] < self.TTL) or self.prefetch(base)
            with self._lock:
                hit = self._dirs.get(d)
            if hit and fresh:                          # 没列成时旧记录不算数，下面单独列这一个目录
                return hit[1]
        s = GameFs.list(d)
        ents = None
        if s is not None:
            ents = {}
            for line in str(s).splitlines():
                kind, size, mtime, n = line.split('\t', 3)
                ents[n] = (kind == 'd', int(size), int(mtime))
        with self._lock:
            self._dirs[d] = (now, ents)
        return ents

    def _forget(self, p):
        with self._lock:
            self._dirs.pop(posixpath.dirname(self._norm(p)), None)

    def _entry(self, p):
        """父目录里这一项：(是否目录, 大小, 修改时间毫秒) 或 None。"""
        parent, name = posixpath.split(self._norm(p))
        ents = self._listing(parent)
        return None if ents is None else ents.get(name)

    def getsize(self, p):
        e = self._entry(p)
        return -1 if e is None or e[0] else e[1]

    def exists(self, p):
        return self._entry(p) is not None

    def isfile(self, p):
        e = self._entry(p)
        return e is not None and not e[0]

    def isdir(self, p):
        return self._listing(p.rstrip('/')) is not None

    def stat_key(self, p):
        e = self._entry(p)
        return None if e is None or e[0] else (e[2] * 1000000, e[1])

    def read(self, p):
        with gopen(p) as fp:
            return fp.read()

    def write_atomic(self, p, data):
        self._replace(p, lambda fp: fp.write(data))

    def _replace(self, p, fill):
        tmp = p + '.svwbtmp'
        self._forget(p)
        try:
            with gopen(tmp, 'wb') as fp:
                fill(fp)
            self._forget(p)
            if not GameFs.rename(tmp, p):
                raise OSError(f'替换失败：{p}')
        except BaseException:
            try:
                GameFs.delete(tmp)
            except Exception:
                pass  # 清理半截临时文件失败时保留原始异常
            raise

    def copy_out(self, src, dst):
        with gopen(src) as fi, open(dst, 'wb') as fo:
            while True:
                b = fi.read(1 << 20)
                if not b:
                    break
                fo.write(b)

    def copy_in(self, src, dst):
        with open(src, 'rb') as fi:                   # 一块一块拷：大文件不整个读进内存
            self._replace(dst, lambda fo: shutil.copyfileobj(fi, fo, 1 << 20))

    def listdir(self, p):
        return sorted((self._listing(p) or {}).keys())

    def remove(self, p):
        self._forget(p)
        GameFs.delete(p)

    def makedirs(self, p):
        self._forget(p)
        self._forget(p + '/x')
        if not GameFs.mkdirs(p):
            raise OSError(f'创建目录或设置归属失败：{p}')

    def local_path(self, p, cache_dir=None):
        """sqlite3 只能打开本地文件：游戏里的 meta 拷一份到 App 自己的目录，文件变了才重新拷。"""
        with self._local_lock:
            key = self.stat_key(p)
            hit = self._local.get(p)
            if hit and hit[0] == key and os.path.exists(hit[1]):
                return hit[1]
            d = cache_dir or os.environ.get('TMPDIR') or '/data/local/tmp'
            os.makedirs(d, exist_ok=True)
            # 名字带上原路径：两个游戏（官服和 B 站服、双开）的索引不能共用一个副本
            tag = hashlib.md5(self._norm(p).encode('utf-8')).hexdigest()[:12]
            local = os.path.join(d, f'game_{tag}_{posixpath.basename(self._norm(p))}.local')
            tmp = f'{local}.{threading.get_ident()}.tmp'
            try:
                self.copy_out(p, tmp)
                os.replace(tmp, local)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            self._local[p] = (key, local)
            return local


def install():
    """把电脑版代码里的游戏目录访问换成走 Shizuku。"""
    from svwb_skinswap import gamefs
    if not isinstance(gamefs.FS, ShizukuFS):
        gamefs.set_backend(ShizukuFS())
    return gamefs.FS
