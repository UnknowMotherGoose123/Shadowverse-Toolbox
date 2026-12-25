"""下载和装入。

按游戏的资源索引（Persistent/meta）找出还没下载的资源，从官方资源服务器多线程下载到游戏目录下的临时文件夹，
逐个核对大小和 xxh64；下完等游戏退出，再备份索引、移动文件、把这些条目标成已下载。
游戏自己下载完一个文件也只是把索引里那一行的 s 从 0 改成 1。
"""
import collections
import errno
import glob
import http.client
import os
import re
import shutil
import sqlite3
import ssl
import threading
import time
import urllib.parse

import xxhash

from svwb_skinswap import remote

from . import locate, manifest

APP_DIR = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SVWBDownloader')
STAGE = '_svwb_download'                     # 临时文件夹，放在游戏目录下：和游戏同一个盘，装入时只是改名，很快
EN_VOICE = 8192                              # 英文语音：游戏里下过才一起下
ON_DEMAND = {512, 65536, 131072}             # 调试场景、按需下载的语音：游戏平时也不自动下载
# 根清单；游戏代码：要由游戏自己下载，它才会复制到加载位置并重启生效
SKIP_NAMES = ('//', 'Hotfix/')
RETRY = 6
MAX_STREAK = 600                             # 连续失败这么多次就自动暂停
SPARE = 2 * 2 ** 30                          # 装完以后至少给硬盘留这么多
KEEP_BACKUPS = 3
GB, MB = 2 ** 30, 2 ** 20
_HASH = re.compile(r'[A-Z2-7]{26}')
_log_lock = threading.Lock()


class Problem(Exception):
    """要让用户看到的问题，说明文字直接显示在窗口里。"""


class NeedAdmin(Problem):
    pass


def log(text):
    try:
        with _log_lock:
            os.makedirs(APP_DIR, exist_ok=True)
            path = os.path.join(APP_DIR, 'log.txt')
            if os.path.exists(path) and os.path.getsize(path) > 2 * MB:
                os.replace(path, path + '.old')
            with open(path, 'a', encoding='utf-8') as fp:
                fp.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")} {text}\n')
    except OSError:
        pass                                 # 日志写不下来不影响使用


def signed(v):
    return v - 2 ** 64 if v >= 2 ** 63 else v


def file_sum(path):
    x = xxhash.xxh64()
    with open(path, 'rb') as fp:
        while b := fp.read(4 * MB):
            x.update(b)
    return signed(x.intdigest())


def journal_busy(meta):
    """索引有没写完的事务：这时读到的内容不可靠。"""
    try:
        return os.path.getsize(meta + '-journal') > 0
    except OSError:
        return False


def read_rows(meta):
    """[(名字, 哈希, 大小, 校验值, 分组, 是否已下载)]"""
    con = sqlite3.connect('file:' + urllib.parse.quote(meta.replace('\\', '/')) + '?mode=ro&immutable=1', uri=True)
    try:
        return con.execute('select n,h,l,c,g,s from a').fetchall()
    finally:
        con.close()


def read_index(meta, tries=20):
    """游戏开着时可能正在写索引，稍等再读。"""
    for k in range(tries):
        if not journal_busy(meta):
            try:
                return read_rows(meta)
            except sqlite3.Error as ex:
                log(f'读索引失败：{ex}')
        if k < tries - 1:
            time.sleep(0.5)
    raise Problem('游戏的资源索引正在写入或没有写完。先启动一次游戏再退出，然后重新检查')


def wanted(rows):
    """游戏还没下载、可以代下的条目。"""
    skip = set(ON_DEMAND)
    if not any(r[4] == EN_VOICE and r[5] for r in rows):
        skip.add(EN_VOICE)
    return [r for r in rows if r[5] == 0 and r[2] > 0 and _HASH.fullmatch(r[1] or '') and r[4] not in skip
            and not r[0].startswith(SKIP_NAMES)]


def stage_file(stage, h):
    return os.path.join(stage, h[:2], h)


def move(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.replace(src, dst)
    except OSError as ex:
        if ex.errno != errno.EXDEV and getattr(ex, 'winerror', 0) != 17:
            raise
        shutil.copyfile(src, dst + '.svwbtmp')       # 资源目录被挪到了别的盘
        os.replace(dst + '.svwbtmp', dst)
        os.remove(src)


def clean_stage(stage, hashes):
    """清掉临时文件夹里本工具放的文件；别的东西不动。"""
    for f in glob.glob(os.path.join(glob.escape(stage), '??', '*')):
        name = os.path.basename(f)
        if name.removesuffix('.tmp') in hashes and _HASH.fullmatch(name.removesuffix('.tmp')):
            os.remove(f)
    for d in [*glob.glob(os.path.join(glob.escape(stage), '??')), stage]:
        try:
            os.rmdir(d)
        except OSError:
            pass                             # 里面还有别的文件


def check_writable(persist, stage):
    try:
        for d in (stage, os.path.join(persist, 'dat')):
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, 'svwb_write_test.tmp')
            with open(p, 'wb'):
                pass
            os.remove(p)
        with open(os.path.join(persist, 'meta'), 'r+b'):
            pass
    except PermissionError as ex:
        log(f'没有写入权限：{ex}')
        raise NeedAdmin('这个文件夹需要管理员权限才能写入') from ex


def compare(local, official, persist):
    """按官方版本判断要下载的文件。已登记且存在的文件可能装了 Mod，不因内容不同而覆盖。"""
    old = {r[0]: r for r in local}
    english = any(r[4] == EN_VOICE and r[5] for r in local)
    rows, reasons = [], {}
    folders = {}
    for name, h, size, checksum, group in official:
        if group in ON_DEMAND or (group == EN_VOICE and not english) or size <= 0 or name.startswith('//'):
            continue
        prev = old.get(name)
        same = prev and prev[1:4] == (h, size, checksum)
        if same and prev[5]:
            if h[:2] not in folders:
                try:
                    folders[h[:2]] = set(os.listdir(os.path.join(persist, 'dat', h[:2])))
                except FileNotFoundError:
                    folders[h[:2]] = set()
            if h in folders[h[:2]]:
                continue
        rows.append((name, h, size, checksum, group, 0))
        reasons[name] = '补缺' if same else '更新' if prev else '新增'
    return rows, reasons


class Plan:
    """一次检查的结果：游戏在哪、还缺哪些资源。"""

    def __init__(self, game, online=False):
        self.game = game
        self.persist = locate.find_persistent(game)
        if not self.persist:
            raise Problem('这个文件夹里没有找到影之诗的资源')
        self.stage = os.path.join(game, STAGE)
        self.online, self.base, self.reasons = online, None, {}
        if online:
            try:
                official, self.base = manifest.fetch()
            except Exception as ex:
                raise ManifestError(f'无法获取官方清单：{ex}') from ex
        self.meta = os.path.join(self.persist, 'meta')
        self.stamp = stamp(self.meta)
        rows = read_index(self.meta)
        if online:
            rows, self.reasons = compare(rows, official, self.persist)
            self.rows = [r for r in rows if not r[0].startswith(SKIP_NAMES)]
        else:
            self.rows = wanted(rows)
            self.reasons = {r[0]: '补缺' for r in self.rows}
        self.counts = collections.Counter(self.reasons[r[0]] for r in self.rows)
        self.cached = set()
        if os.path.isdir(self.stage):
            for _, h, size, *_ in self.rows:
                try:
                    if os.path.getsize(stage_file(self.stage, h)) == size:
                        self.cached.add(h)
                except FileNotFoundError:
                    pass
        self.rows.sort(key=lambda r: (not r[0].startswith('Master/'), r[2] < 20 * MB))
        self.total = sum(r[2] for r in self.rows)
        self.code = sum(1 for r in rows if r[5] == 0 and r[0].startswith('Hotfix/'))
        log(f'检查：{game}，索引 {len(rows)} 条，缺 {len(self.rows)} 个、{self.total / GB:.2f} GB，游戏代码 {self.code} 个')


class ManifestError(Problem):
    pass


def stamp(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size, st.st_ino


class Engine:
    def __init__(self, plan, threads, base=None):
        self.persist, self.stage, self.rows, self.total = plan.persist, plan.stage, plan.rows, plan.total
        self.limit_threads, self.base = threads, base or plan.base
        check_writable(self.persist, self.stage)
        for t in glob.glob(os.path.join(glob.escape(self.stage), '??', '*.tmp')):
            if _HASH.fullmatch(os.path.basename(t)[:-4]):
                os.remove(t)                 # 上次没下完的半截文件，服务器不支持断点续传
        self.lock = threading.Lock()
        self.queue, self.check, have = collections.deque(), collections.deque(), 0
        for r in self.rows:                  # 上次下好的、游戏自己写了一部分的：先核对，对得上就不用再下
            if self._local(r):
                self.check.append(r)
                have += r[2]
            else:
                self.queue.append(r)
        need = self.total - have + SPARE
        free = shutil.disk_usage(self.stage).free
        if free < need:
            raise Problem(f'硬盘空间不够：{os.path.splitdrive(self.stage)[0]} 盘还需要 {need / GB:.1f} GB，现在剩 {free / GB:.1f} GB')
        self.good = set()                    # 这次核对过内容的哈希
        self.done_n = self.done_bytes = self.net = 0
        self.active = self.retries = self.streak = 0
        self.rate = 0.0                      # 全部连接合计的速度，字节/秒，由 meter() 更新
        self.failed, self.last_error, self.current, self.note = [], '', '', ''
        self.paused, self.stopping = threading.Event(), threading.Event()
        self.threads = []
        self._prepare_net()

    def _local(self, r):
        """本地已有、大小对得上的文件。"""
        for p in (stage_file(self.stage, r[1]), stage_file(os.path.join(self.persist, 'dat'), r[1])):
            try:
                if os.path.getsize(p) == r[2]:
                    return p
            except OSError:
                continue
        return None

    def _prepare_net(self):
        """取服务器地址、加载证书。在后台线程里先做好，网络慢时窗口不会卡住。"""
        if self.base is None:
            self.base = remote.endpoint(APP_DIR) + 'assetbundles/Windows/'
            log(f'资源服务器：{self.base}')
        self.ctx = ssl.create_default_context()
        try:                                 # 有的系统还没装上服务器用的根证书，补一份通用的
            import certifi
            self.ctx.load_verify_locations(certifi.where())
        except (ImportError, OSError) as ex:
            log(f'没有加载自带的根证书：{ex}')

    def _connect(self):
        u = urllib.parse.urlsplit(self.base)
        if u.scheme == 'https':
            return http.client.HTTPSConnection(u.netloc, timeout=15, context=self.ctx)
        return http.client.HTTPConnection(u.netloc, timeout=15)

    def start(self, max_threads):
        self.threads = [t for t in self.threads if t.is_alive()]
        for target, args in [(self._verify, ())] * 2 + [(self._work, (i,)) for i in range(max_threads)]:
            t = threading.Thread(target=target, args=args, daemon=True)
            self.threads.append(t)
            t.start()

    def finished(self):
        with self.lock:
            return not self.queue and not self.check and not self.active

    def _done(self, r):
        self.good.add(r[1])
        self.done_n += 1
        self.done_bytes += r[2]

    def _verify(self):
        while not self.stopping.is_set():
            with self.lock:
                if not self.check:
                    return
                r = self.check.popleft()
                self.active += 1
            try:
                p = self._local(r)
                ok = bool(p) and file_sum(p) == r[3]
            except OSError:
                ok = False
            with self.lock:
                self.active -= 1
                if ok:
                    self._done(r)
                else:
                    self.queue.append(r)

    def _too_slow(self, got, size, secs):
        """比其它连接的平均速度慢很多才算慢：网速本来就低的人每条都慢，换连接没有用。"""
        each = self.rate / max(1, self.active)
        return secs > 20 and size - got > 65536 and got / secs < min(40 * 1024, each * 0.2)

    def _fetch(self, con, r):
        _n, h, size, want = r[:4]
        u = urllib.parse.urlsplit(self.base)
        con.request('GET', f'{u.path}{h[:2]}/{h}', headers={'User-Agent': remote.USER_AGENT})
        q = con.getresponse()
        if q.status != 200:
            q.read()
            raise RuntimeError(f'服务器返回 {q.status}')
        dst = stage_file(self.stage, h)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        x, got, t0 = xxhash.xxh64(), 0, time.time()
        try:
            with open(dst + '.tmp', 'wb') as fp:         # 边收边写：最大的文件有四百多 MB，不能都放在内存里
                while b := q.read(256 * 1024):
                    fp.write(b)
                    x.update(b)
                    got += len(b)
                    with self.lock:
                        self.net += len(b)
                    if got > size:
                        raise RuntimeError('大小不对')
                    if self.stopping.is_set():
                        raise RuntimeError('已停止')
                    if self._too_slow(got, size, time.time() - t0):
                        raise RuntimeError('这条连接太慢，换一条')
            if got != size:
                raise RuntimeError('大小不对')
            if signed(x.intdigest()) != want:
                raise RuntimeError('校验值不对')
            os.replace(dst + '.tmp', dst)
        except BaseException:
            try:
                os.remove(dst + '.tmp')
            except OSError:
                pass
            raise

    def _trouble(self, ex):
        """记一次失败。硬盘满了、没权限这类重试没有用的，直接暂停。"""
        err = str(ex) or type(ex).__name__
        with self.lock:
            self.retries += 1
            self.streak += 1
            if err != self.last_error:
                log(f'下载出错：{type(ex).__name__} {err}')
            self.last_error = err
            if isinstance(ex, OSError) and ex.errno == errno.ENOSPC:
                self.note = '硬盘满了，已暂停。清出空间后点「继续」'
                self.paused.set()
            elif self.streak >= MAX_STREAK:
                self.note = '连续出错太多，已自动暂停。检查网络或加速器后点「继续」'
                self.paused.set()

    def _work(self, i):
        con = None
        while not self.stopping.is_set():
            if self.paused.is_set() or i >= self.limit_threads:
                if con:
                    con.close()
                    con = None
                if self.finished():
                    return
                time.sleep(0.3)
                continue
            with self.lock:
                if self.queue:
                    r = self.queue.popleft()
                    self.active += 1
                elif not self.active and not self.check:
                    break
                else:
                    r = None
            if r is None:                    # 核对没过或别的线程没下成的，会放回队列
                time.sleep(0.3)
                continue
            ok, tries = False, 0
            while not ok and tries < RETRY and not self.stopping.is_set() and not self.paused.is_set():
                tries += 1
                try:
                    con = con or self._connect()
                    self.current = r[0]
                    self._fetch(con, r)
                    ok = True
                except Exception as ex:      # 网络出错什么类型都可能有，统一重试并显示在窗口里
                    if con:
                        con.close()
                        con = None
                    if not self.stopping.is_set():
                        self._trouble(ex)
                        if tries < RETRY:
                            self.stopping.wait(min(20, 1.5 * 2 ** tries))
            with self.lock:
                self.active -= 1
                if ok:
                    self.streak = 0
                    self._done(r)
                elif tries >= RETRY:
                    self.failed.append(r)
                else:
                    self.queue.appendleft(r)     # 暂停时没下完的，继续时接着下
        if con:
            con.close()

    def retry_failed(self):
        with self.lock:
            self.queue.extend(self.failed)
            self.failed = []


class Installer:
    """等游戏退出，把下好的文件装进游戏目录。"""

    def __init__(self, plan, good, running=None):
        self.plan, self.preloaded = plan, 0
        self.game, self.persist, self.stage_dir, self.good = plan.game, plan.persist, plan.stage, good
        self.running = running or (lambda: locate.running(self.game))
        self.stage = self.error = self.backup = ''
        self.n = self.total = self.installed = self.left = 0
        self.ok = self.busy = self.stopping = self.waiting = False

    def start(self):
        self.busy, self.ok, self.error = True, False, ''
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self.install()
            self.ok = True
            log(f'装入 {self.installed} 个，还缺 {self.left} 个，索引备份 {self.backup}')
        except Exception as ex:              # 显示在窗口里，由用户决定要不要重试
            self.error = ('没有权限写入游戏文件夹，或文件正被别的程序占用' if isinstance(ex, PermissionError)
                          else str(ex) or type(ex).__name__)
            log(f'装入失败：{type(ex).__name__} {ex}')
        self.busy = False

    def wait_game(self):
        try:
            while self.running():
                if self.stopping:
                    raise Problem('已取消')
                self.waiting = True
                time.sleep(1)
        finally:
            self.waiting = False

    def _backup(self, meta):
        d = os.path.join(APP_DIR, 'backup')
        os.makedirs(d, exist_ok=True)
        self.backup = os.path.join(d, 'meta-' + time.strftime('%Y%m%d-%H%M%S'))
        shutil.copyfile(meta, self.backup)
        for old in sorted(glob.glob(os.path.join(glob.escape(d), 'meta-*')))[:-KEEP_BACKUPS]:
            os.remove(old)

    def _move_all(self, rows):
        """移动文件，返回已经在游戏目录里、内容核对过的 [(名字, 哈希)]。"""
        ready = []
        for self.n, (name, h, size, want, _g, _s) in enumerate(rows, 1):
            if self.stopping:
                raise Problem('已取消')
            src, dst = stage_file(self.stage_dir, h), stage_file(os.path.join(self.persist, 'dat'), h)
            if h in self.good and os.path.isfile(src) and os.path.getsize(src) == size and file_sum(src) == want:
                move(src, dst)
            elif not (os.path.isfile(dst) and os.path.getsize(dst) == size and file_sum(dst) == want):
                continue
            ready.append((name, h))
        return ready

    def _write_index(self, meta, ready, before):
        work = os.path.join(self.persist, 'meta.svwbdl.tmp')
        try:
            shutil.copyfile(meta, work)
            con = sqlite3.connect(work)
            try:
                con.executemany('update a set s=1 where n=? and h=? and s=0', ready)
                con.commit()
                if con.execute('pragma quick_check').fetchone()[0] != 'ok':
                    raise Problem('改好的索引没通过检查，没有换上')
            finally:
                con.close()
            for k in range(20):
                self.wait_game()
                now = os.stat(meta)
                if journal_busy(meta) or (now.st_mtime_ns, now.st_size, now.st_ino) != (before.st_mtime_ns, before.st_size, before.st_ino):
                    raise Problem('装入期间索引被游戏改过，请重试')
                try:
                    os.replace(work, meta)
                    break
                except PermissionError:      # 别的程序正好在读索引
                    if k == 19:
                        raise
                    time.sleep(0.5)
        finally:
            for p in (work, work + '-journal'):
                if os.path.exists(p):
                    os.remove(p)

    def install(self):
        meta = os.path.join(self.persist, 'meta')
        self.stage = ''
        self.wait_game()
        if journal_busy(meta):
            raise Problem('游戏的资源索引没有写完。先启动一次游戏再退出，然后重试')
        before = os.stat(meta)
        current = {r[0]: r for r in read_index(meta)}
        rows, pending = [], []
        for r in self.plan.rows:
            old = current.get(r[0])
            if old and old[1:4] == r[1:4]:
                if not old[5] or not os.path.exists(stage_file(os.path.join(self.persist, 'dat'), r[1])):
                    rows.append(r)
            else:
                pending.append(r)
        # 游戏尚未同步到这个版本。保留预下载，绝不改旧版本的索引或资源。
        self.preloaded = sum(r[1] in self.good and os.path.isfile(stage_file(self.stage_dir, r[1])) for r in pending)
        if rows:
            self.stage = '正在备份索引'
            self._backup(meta)
        self.stage, self.total = '正在移动文件', len(rows)
        ready = self._move_all(rows)
        if ready:
            self.stage = '正在更新索引'
            self._write_index(meta, ready, before)
            flags = {(r[0], r[1]): r[5] for r in read_index(meta)}
            if any(flags.get(k) != 1 for k in ready):
                raise Problem('索引核对不一致')
        self.installed = len(ready)
        self.left = len(rows) - len(ready) + len(pending) - self.preloaded
        self.stage = '正在清理临时文件'
        clean_stage(self.stage_dir, {r[1] for r in self.plan.rows} - {r[1] for r in pending})
        self.stage = ''
