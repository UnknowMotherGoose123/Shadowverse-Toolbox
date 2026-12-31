"""下载和装入。

按游戏的资源索引（Persistent/meta）找出还没下载的资源，从官方资源服务器多线程下载到游戏目录下的临时文件夹，
逐个核对大小和 xxh64；下完等游戏退出，再备份索引、移动文件、把这些条目标成已下载。
游戏自己下载完一个文件也只是把索引里那一行的 s 从 0 改成 1。
"""
import collections
import errno
import glob
import hashlib
import http.client
import json
import sys
import os
import re
import shutil
import sqlite3
import ssl
import struct
import threading
import tempfile
import time
import urllib.parse

import xxhash

from svwb_skinswap import remote
from svwb_skinswap.crypto import xor_file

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


class RecheckNeeded(Problem):
    """目标已变化，不能用当前下载计划直接重试。"""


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


def _pck_end(fp, size, key):
    """Wwise 语音包里记的内容结束位置；表读不完整时返回比文件大的数。"""
    fp.seek(0)
    head = fp.read(28)
    if len(head) < 28:
        return size + 1
    _hdr, _ver, lang, *tables = struct.unpack_from('<6I', head, 4)
    end = 28 + lang + sum(tables)
    if end > size:
        return end
    fp.seek(0)
    data = xor_file(fp.read(end), key)       # 前 256 字节是明文，后面的表要解开才能看
    off = 28 + lang
    for table, fmt in zip(tables, ('<IIIII', '<IIIII', '<QIIII')):
        step = struct.calcsize(fmt)
        count = struct.unpack_from('<I', data, off)[0] if table >= 4 else 0
        if 4 + count * step > max(table, 4):
            return size + 1
        for i in range(count):
            _id, block, length, start, _lang = struct.unpack_from(fmt, data, off + 4 + i * step)
            end = max(end, start * (block or 1) + length)
        off += table
    return end


def damaged(path, size, key=0, deep=False):
    """已登记的文件是不是坏了：丢失、空文件、只写了一半。大小和索引不同但内容完整的（装了 Mod）不算坏，看不出来的也不算。"""
    try:
        now = os.path.getsize(path)
        if now == size and not deep:
            return False
        if now == 0:
            return True
        with open(path, 'rb') as fp:
            head = fp.read(512)
            if not head.strip(b'\0'):
                return True
            if head[:8] == b'UnityFS\0':     # 文件头里记着整个文件的大小
                i = head.index(b'\0', head.index(b'\0', 12) + 1) + 1
                return struct.unpack_from('>q', head, i)[0] > now      # 工具箱会在后面补零凑够长度
            if head[:4] == b'AKPK':
                return _pck_end(fp, now, key) > now
    except FileNotFoundError:
        return True
    except (ValueError, struct.error):
        return True                          # 文件头都不完整
    except OSError as ex:
        log(f'读不了 {path}：{ex}')          # 被别的程序占用时不能当成坏文件换掉
    return False


class Disk:
    """游戏目录里的资源文件。文件夹一次列出来，几万个文件也很快。"""

    def __init__(self, persist, keys):
        self.dat, self.keys, self.folders = os.path.join(persist, 'dat'), keys, {}

    def broken(self, name, h, size):
        d = h[:2]
        if d not in self.folders:
            try:
                with os.scandir(os.path.join(self.dat, d)) as it:
                    self.folders[d] = {e.name: e.stat().st_size for e in it if e.is_file()}
            except FileNotFoundError:
                self.folders[d] = {}
        now = self.folders[d].get(h)
        return now is None or (now != size and damaged(stage_file(self.dat, h), size, self.keys.get(name, 0)))


def read_keys(meta):
    """{名字: 解密用的数}"""
    con = sqlite3.connect('file:' + urllib.parse.quote(meta.replace('\\', '/')) + '?mode=ro&immutable=1', uri=True)
    try:
        return dict(con.execute('select n,e from a'))
    finally:
        con.close()


def fetchable(name, h, size):
    return size > 0 and bool(_HASH.fullmatch(h or '')) and not name.startswith(SKIP_NAMES)


def wanted(rows, disk=None):
    """游戏还没下载、可以代下的条目；给了 disk 时，也包括标成已下载、其实丢了或坏了的。"""
    skip = set(ON_DEMAND)
    if not any(r[4] == EN_VOICE and r[5] for r in rows):
        skip.add(EN_VOICE)
    return [r for r in rows if fetchable(*r[:3])
            and (disk is not None and disk.broken(*r[:3]) if r[5] else r[4] not in skip)]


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


def drop_stale(plan):
    """清掉以前预下载、现在的官方版本已经用不上的文件。只能在查过官方清单之后调用。返回清掉的个数。"""
    keep, n = {r[1] for r in plan.rows}, 0
    for f in glob.glob(os.path.join(glob.escape(plan.stage), '??', '*')):
        h = os.path.basename(f).removesuffix('.tmp')
        if _HASH.fullmatch(h) and h not in keep:
            try:
                os.remove(f)
                n += 1
            except OSError as ex:
                log(f'清理不了 {f}：{ex}')
    if n:
        log(f'清掉 {n} 个用不上的预下载文件')
        clean_stage(plan.stage, set())       # 只收拾空文件夹
    return n


def compare(local, official, disk):
    """按官方版本判断要下载的文件。已登记且完整的文件可能装了 Mod，不因内容不同而覆盖。"""
    old = {r[0]: r for r in local}
    english = any(r[4] == EN_VOICE and r[5] for r in local)
    rows, reasons = [], {}
    for name, h, size, checksum, group in official:
        if size <= 0 or name.startswith('//'):
            continue
        prev = old.get(name)
        same = prev and prev[1:4] == (h, size, checksum)
        if same and prev[5]:
            if not disk.broken(name, h, size):
                continue
        elif group in ON_DEMAND or (group == EN_VOICE and not english):
            continue
        rows.append((name, h, size, checksum, group, 0))
        reasons[name] = '补缺' if same else '更新' if prev else '新增'
    return rows, reasons


def toolbox_files(persist):
    """跳过本机工具箱登记的替换，包括便携版。"""
    key = hashlib.md5(persist.lower().encode()).hexdigest()[:12]
    dirs = [os.path.join(os.path.dirname(sys.executable), 'data'),
            os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SVWBSkinSwap')]
    protected = set()
    for directory in dirs:
        path = os.path.join(directory, f'state_{key}.json')
        try:
            with open(path, encoding='utf-8') as fp:
                state = json.load(fp)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as ex:
            raise Problem(f'无法读取工具箱替换记录，请先检查工具箱：{ex}') from ex
        if state.get('inc_dirty'):
            raise Problem('工具箱替换尚未完成，请先在工具箱完成替换或还原。')
        protected.update(state.get('files') or {})
    return protected


def file_stamp(path):
    try:
        return stamp(path)
    except FileNotFoundError:
        return None


def scan_installed(plan, local, official, keys, progress):
    """仅修复已登记且与官方同版的资源。校验不符但可能是第三方 Mod 的单独列出。"""
    protected = toolbox_files(plan.persist)
    versions = {r[0]: r[1:4] for r in official}
    entries = [r for r in local if r[5] and fetchable(*r[:3])]
    plan.skipped = plan.checked = 0
    plan.original, plan.uncertain = {}, set()
    found = []
    for i, r in enumerate(entries, 1):
        name, h, size, checksum = r[:4]
        progress(i, len(entries))
        if versions.get(name) != r[1:4] or h in protected:
            plan.skipped += 1
            continue
        path = stage_file(os.path.join(plan.persist, 'dat'), h)
        before = file_stamp(path)
        plan.checked += 1
        if before and before[1] == size and file_sum(path) == checksum:
            continue
        if before and before[1] and not damaged(path, size, keys.get(name, 0), deep=True):
            plan.uncertain.add(h)
        plan.original[h] = before
        plan.reasons[name] = '校验不符，可能是 Mod' if h in plan.uncertain else '损坏或缺失'
        found.append(r)
    if stamp(plan.meta) != plan.stamp or journal_busy(plan.meta):
        raise Problem('检查期间游戏索引有变化，请退出游戏后重新检查。')
    return found


_PENDING = 'install.pending.v1'


def _record_install(stage, rows):
    """只记录内容编号，不允许从日志恢复任意路径或写入指令。"""
    os.makedirs(stage, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=stage, delete=False) as fp:
        tmp = fp.name
        try:
            for _, h, *_ in rows:
                fp.write((h + '\n').encode('ascii'))
            fp.flush()
            os.fsync(fp.fileno())
        except BaseException:
            fp.close()
            os.remove(tmp)
            raise
    try:
        os.replace(tmp, os.path.join(stage, _PENDING))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _resume_files(plan, local):
    """中断后只认当前索引里未登记且与本轮计划一致的文件，游戏已更新的条目不接管。"""
    try:
        with open(os.path.join(plan.stage, _PENDING), 'rb') as fp:
            raw = fp.read(8 * MB + 1)
        if len(raw) > 8 * MB:
            return set()
        pending = set(raw.decode('ascii').splitlines())
    except (OSError, UnicodeError):
        return set()
    valid = {r[:4] for r in local if not r[5] and r[1] in pending}
    found = set()
    for r in plan.rows:
        _, h, size, want = r[:4]
        if r[:4] not in valid or not _HASH.fullmatch(h):
            continue
        path = stage_file(os.path.join(plan.persist, 'dat'), h)
        try:
            if os.path.getsize(path) == size and file_sum(path) == want:
                found.add(h)
        except OSError:
            continue
    return found


class Plan:
    """一次检查的结果：游戏在哪、还缺哪些资源。"""

    def __init__(self, game, online=False, repair_progress=None):
        self.repair = repair_progress is not None
        online = online or self.repair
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
        if not any(r[2] > 0 for r in rows):
            raise Problem('游戏的资源索引是空的，看不出缺哪些文件。先启动游戏，等它开始检查或下载资源后退出，再重新检查')
        disk = Disk(self.persist, read_keys(self.meta))
        local = rows
        if self.repair:
            self.rows = scan_installed(self, rows, official, disk.keys, repair_progress)
        elif online:
            rows, self.reasons = compare(rows, official, disk)
            self.rows = [r for r in rows if not r[0].startswith(SKIP_NAMES)]
        else:
            self.rows = wanted(rows, disk)
            self.reasons = {r[0]: '补缺' for r in self.rows}
        self.code = sum(1 for r in rows if r[5] == 0 and r[0].startswith('Hotfix/'))
        self.resuming = set() if self.repair else _resume_files(self, local)
        self.summarize()

    def summarize(self):
        self.counts = collections.Counter(self.reasons[r[0]] for r in self.rows)
        self.cached = set(self.resuming)
        if os.path.isdir(self.stage):
            for _, h, size, *_ in self.rows:
                try:
                    if os.path.getsize(stage_file(self.stage, h)) == size:
                        self.cached.add(h)
                except FileNotFoundError:
                    pass
        self.rows.sort(key=lambda r: (not r[0].startswith('Master/'), r[2] < 20 * MB))
        self.total = sum(r[2] for r in self.rows)
        log(f'检查：{self.game}，缺 {len(self.rows)} 个、{self.total / GB:.2f} GB，游戏代码 {self.code} 个')


class ManifestError(Problem):
    pass


def stamp(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size, st.st_ino


class Engine:
    def __init__(self, plan, threads, base=None):
        self.persist, self.stage, self.rows, self.total = plan.persist, plan.stage, plan.rows, plan.total
        self.limit_threads, self.base = threads, base or plan.base
        self.repair = getattr(plan, "repair", False)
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
        paths = [stage_file(self.stage, r[1])]
        if not self.repair:
            paths.append(stage_file(os.path.join(self.persist, 'dat'), r[1]))
        for p in paths:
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
                if not ok and not self.repair:
                    # 暂存副本损坏时，仍有机会复用上次已经移入游戏的完整文件。
                    dst = stage_file(os.path.join(self.persist, 'dat'), r[1])
                    ok = dst != p and os.path.getsize(dst) == r[2] and file_sum(dst) == r[3]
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
        # 查一次进程列表约 9 毫秒，几万个文件逐个查要多花几分钟：搬文件时隔一会儿查一次，提交索引和回滚仍然每次都查
        self.probe_every, self.probed = 0 if running else 0.2, float('-inf')
        self.stage = self.error = self.backup = ''
        self.n = self.total = self.installed = self.left = 0
        self.ok = self.busy = self.stopping = self.waiting = False
        self.recheck_needed = False

    def start(self):
        self.busy, self.ok, self.error = True, False, ''
        self.rollback_note = ''
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self.install()
            self.ok = True
            log(f'装入 {self.installed} 个，还缺 {self.left} 个，索引备份 {self.backup}')
        except Exception as ex:              # 显示在窗口里，由用户决定要不要重试
            self.recheck_needed = isinstance(ex, RecheckNeeded)
            self.error = ('没有权限写入游戏文件夹，或文件正被别的程序占用' if isinstance(ex, PermissionError)
                          else str(ex) or type(ex).__name__)
            if getattr(self, 'rollback_note', ''):
                self.error += '\n' + self.rollback_note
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

    @staticmethod
    def _backup_resource(dst, saved):
        """装入和修复共用。写完核对旧内容，失败时保留原目标。"""
        os.makedirs(os.path.dirname(saved), exist_ok=True)
        shutil.copy2(dst, saved)
        original_sum = file_sum(dst)
        if file_sum(saved) != original_sum:
            raise Problem('原文件备份校验失败，未覆盖该文件。请检查剩余空间和磁盘状态。')
        return original_sum

    def _guard_install(self, meta, before, moving=False):
        if self.stopping:
            raise Problem('已取消')
        now = time.monotonic()
        if not moving or now - self.probed >= self.probe_every:
            running, self.probed = self.running(), now
        else:
            running = False
        if running:
            raise Problem('装入期间游戏已启动，请退出游戏后重试。已下载的文件可以复用。')
        if journal_busy(meta) or file_stamp(meta) != (before.st_mtime_ns, before.st_size, before.st_ino):
            raise RecheckNeeded('装入期间索引被游戏改过，请重新检查。已下载的文件可以复用。')

    def _move_all(self, rows, before=None, originals=None, changes=None):
        """移动文件，返回已经在游戏目录里、内容核对过的 [(名字, 哈希)]。"""
        ready = []
        meta = os.path.join(self.persist, 'meta')
        before = before or os.stat(meta)
        dat = os.path.join(self.persist, 'dat')
        if originals is None:
            originals = {r[1]: file_stamp(stage_file(dat, r[1])) for r in rows}
        backup = os.path.join(self.persist, '_svwb_repair', str(time.time_ns()))
        for self.n, (name, h, size, want, _g, _s) in enumerate(rows, 1):
            if self.stopping:
                raise Problem('已取消')
            src, dst = stage_file(self.stage_dir, h), stage_file(dat, h)
            if h in self.good and os.path.isfile(src) and os.path.getsize(src) == size and file_sum(src) == want:
                self._guard_install(meta, before, moving=True)
                if file_stamp(dst) != originals[h]:
                    raise RecheckNeeded('装入前目标资源发生变化，请重新检查。')
                saved = old_sum = None
                if originals[h] is not None:
                    if originals[h][1] == size and file_sum(dst) == want:
                        ready.append((name, h))
                        continue
                    saved = os.path.join(backup, h)
                    old_sum = self._backup_resource(dst, saved)
                    self._guard_install(meta, before)          # 要盖掉已有的文件：每个都重新查一次游戏进程
                    if file_stamp(dst) != originals[h]:
                        raise RecheckNeeded('备份期间目标资源发生变化，请重新检查。')
                    self.repair_backup = backup
                move(src, dst)
                if changes is not None:
                    changes.append((src, dst, stamp(dst), want, saved, old_sum))
            elif not (os.path.isfile(dst) and os.path.getsize(dst) == size and file_sum(dst) == want):
                continue
            ready.append((name, h))
        return ready

    def _rollback_install(self, meta, before, changes):
        """索引未提交时，逆序撤销本轮写入。遇到游戏接管、索引变化或外部改动时保留现场。"""
        expected = (before.st_mtime_ns, before.st_size, before.st_ino)
        for src, dst, written, want, saved, old_sum in reversed(changes):
            try:
                if self.running() or journal_busy(meta) or file_stamp(meta) != expected:
                    break
                if file_stamp(dst) != written or os.path.exists(src) or file_sum(dst) != want:
                    continue
                # 先用独占创建保留下载内容，恢复旧文件时只做同盘原子改名。
                if saved is not None:
                    if file_sum(saved) != old_sum:
                        continue
                    with open(dst, 'rb') as reader, open(src, 'xb') as writer:
                        shutil.copyfileobj(reader, writer, 1024 * 1024)
                    if file_sum(src) != want:
                        continue
                if self.running() or journal_busy(meta) or file_stamp(meta) != expected or file_stamp(dst) != written:
                    break
                if saved is None:
                    try:
                        os.rename(dst, src)
                    except OSError as ex:
                        if ex.errno != errno.EXDEV and getattr(ex, 'winerror', 0) != 17:
                            raise
                        tmp = src + '.svwbtmp'
                        try:
                            shutil.copyfile(dst, tmp)
                            if file_sum(tmp) != want:
                                continue
                            if self.running() or journal_busy(meta) or file_stamp(meta) != expected or file_stamp(dst) != written:
                                break
                            os.replace(tmp, src)
                        finally:
                            if os.path.exists(tmp):
                                os.remove(tmp)
                        os.remove(dst)
                else:
                    try:
                        os.replace(saved, dst)
                    except OSError as ex:
                        if ex.errno != errno.EXDEV and getattr(ex, 'winerror', 0) != 17:
                            raise
                        tmp = dst + '.svwbtmp'
                        try:
                            shutil.copyfile(saved, tmp)
                            if file_sum(tmp) != old_sum:
                                continue
                            if self.running() or journal_busy(meta) or file_stamp(meta) != expected or file_stamp(dst) != written:
                                break
                            os.replace(tmp, dst)
                        finally:
                            if os.path.exists(tmp):
                                os.remove(tmp)
                        os.remove(saved)
                self.rolled_back += 1
            except OSError as ex:
                log(f'装入回滚未完成：{ex}')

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
                self._guard_install(meta, before)
                try:
                    os.replace(work, meta)
                    self.index_committed = True
                    break
                except PermissionError:      # 别的程序正好在读索引
                    if k == 19:
                        raise
                    time.sleep(0.5)
        finally:
            for p in (work, work + '-journal'):
                if os.path.exists(p):
                    os.remove(p)

    def _repair(self, meta):
        plan = self.plan
        if not hasattr(self, 'repaired'):
            self.repaired = set()
            self.repair_backup = os.path.join(self.persist, '_svwb_repair', str(time.time_ns()))
        protected = toolbox_files(self.persist)
        self.stage, self.total = '正在修复文件', len(plan.rows)
        for self.n, (_, h, size, want, *_) in enumerate(plan.rows, 1):
            if h in self.repaired or h not in self.good:
                continue
            src = stage_file(self.stage_dir, h)
            dst = stage_file(os.path.join(self.persist, 'dat'), h)
            if not os.path.isfile(src) or os.path.getsize(src) != size or file_sum(src) != want:
                continue
            if self.stopping or self.running() or journal_busy(meta) or stamp(meta) != plan.stamp:
                raise Problem('游戏已启动或索引已变化。请退出游戏后重新检查。')
            if h in protected or file_stamp(dst) != plan.original[h]:
                raise Problem('检查后资源被其他程序改动，已停止修复，请重新检查。')
            if plan.original[h] and plan.original[h][1]:
                self._backup_resource(dst, os.path.join(self.repair_backup, h))
            if file_stamp(dst) != plan.original[h] or self.running() or stamp(meta) != plan.stamp or journal_busy(meta):
                raise Problem('备份期间游戏或资源有变化，请退出游戏后重新检查。')
            move(src, dst)
            self.repaired.add(h)
        self.installed = sum(r[1] in self.repaired for r in plan.rows)
        self.left = self.total - self.installed
        self.stage = ''

    def install(self):
        meta = os.path.join(self.persist, 'meta')
        self.stage = ''
        self.wait_game()
        if journal_busy(meta):
            raise Problem('游戏的资源索引没有写完。先启动一次游戏再退出，然后重试')
        if getattr(self.plan, 'repair', False):
            return self._repair(meta)
        before = os.stat(meta)
        current, disk = {r[0]: r for r in read_index(meta)}, Disk(self.persist, read_keys(meta))
        rows, pending, originals = [], [], {}
        for r in self.plan.rows:
            old = current.get(r[0])
            if old and old[1:4] == r[1:4]:
                original = file_stamp(stage_file(disk.dat, r[1]))
                if not old[5] or disk.broken(*r[:3]):
                    originals.setdefault(r[1], original)
                    rows.append(r)
            else:
                pending.append(r)
        # 游戏尚未同步到这个版本。保留预下载，绝不改旧版本的索引或资源。
        self.preloaded = sum(r[1] in self.good and os.path.isfile(stage_file(self.stage_dir, r[1])) for r in pending)
        if rows:
            self.stage = '正在备份索引'
            self._backup(meta)
            _record_install(self.stage_dir, rows)
        self.stage, self.total = '正在移动文件', len(rows)
        changes = []
        self.rolled_back, self.index_committed = 0, False
        try:
            ready = self._move_all(rows, before, originals, changes)
            if ready:
                self.stage = '正在更新索引'
                self._write_index(meta, ready, before)
        except BaseException:
            if changes and not self.index_committed:
                self.stage = '正在撤销本次装入'
                self._rollback_install(meta, before, changes)
                self.rollback_note = f'已撤销 {self.rolled_back}/{len(changes)} 个文件。'
                if self.rolled_back < len(changes):
                    self.rollback_note += '其余文件未撤销，请退出游戏后重新检查。'
                    if getattr(self, 'repair_backup', ''):
                        self.rollback_note += f'原文件备份在 {self.repair_backup}'
                log(self.rollback_note)
            raise
        if ready:
            flags = {(r[0], r[1]): r[5] for r in read_index(meta)}
            if any(flags.get(k) != 1 for k in ready):
                raise Problem('索引核对不一致')
        self.installed = len(ready)
        self.left = len(rows) - len(ready) + len(pending) - self.preloaded
        self.stage = '正在清理临时文件'
        if rows:
            try:
                os.remove(os.path.join(self.stage_dir, _PENDING))
            except OSError as ex:
                log(f'装入已完成，未能清理续装记录：{ex}')
        clean_stage(self.stage_dir, {r[1] for r in self.plan.rows} - {r[1] for r in pending})
        self.stage = ''
