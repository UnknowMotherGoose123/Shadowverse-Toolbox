"""少占内存的几个公共做法（2026-12-20：出现过占用 50 GB 内存）。要在 numpy 之前导入。

  * OpenBLAS 一加载就按 CPU 线程数给每个线程预留约 25 MB（32 线程的电脑约 800 MB），每个子进程也一样；
    工具只做很小的矩阵乘法，用不上它的多线程 → 只留一个线程。
  * UnityPy 读出来的对象互相引用，用完不会立刻释放，要等 Python 的循环回收；而循环回收按「对象个数」触发，
    几十 MB 的贴图只算一个对象，攒到几 GB 也不一定触发 → 按处理过的字节数主动回收（done）。
"""
import contextlib
import gc
import os
import tempfile
import threading
import time
from . import errlog

os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')

STEP = 96 << 20           # 处理这么多字节回收一次（一次约 0.1 秒）
_lock = threading.Lock()
_seen = 0


def done(nbytes):
    """处理完一份 nbytes 大小的资源包后调用；攒够 STEP 就回收一次。"""
    global _seen
    with _lock:
        _seen += int(nbytes or 0)
        if _seen < STEP:
            return
        _seen = 0
    gc.collect()


def watch_unitypy(UnityPy):
    """所有模块读资源包都走 UnityPy.load：在这里按读过的大小自动回收（done），新加的功能不用自己记着。"""
    real = UnityPy.load
    if getattr(real, '_svwb_mem', False):
        return

    def load(*args, **kw):
        done(sum(len(x) for x in args if isinstance(x, (bytes, bytearray, memoryview))) * 3)      # 解开后约是文件的几倍
        return real(*args, **kw)
    load._svwb_mem = True
    UnityPy.load = load


def read_tail(path, limit=64 << 20):
    """读文件，最多只读最后 limit 字节（游戏日志出错时可能有好几 GB，要找的都在最后一次启动里）。"""
    with open(path, 'rb') as fp:
        n = os.fstat(fp.fileno()).st_size
        if n > limit:
            fp.seek(n - limit)
        return fp.read(limit)


# ------------------------------------------------------------ 用户自己选的图片
BIG_PIXELS = 40_000_000             # 超过这么多像素（约 6300×6300）就先缩小再转换，免得同时留两三份整图
MAX_PIXELS = 130_000_000            # 再大就不收：几 MB 的图片文件解开可能要好几 GB


class ImageTooBig(ValueError):
    pass


def _upright(im, orientation):
    """手机竖着拍的照片，像素是横的，方向另外记在文件里：转正。"""
    from PIL import Image
    T = Image.Transpose
    turn = {2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM, 5: T.TRANSPOSE, 6: T.ROTATE_270,
            7: T.TRANSVERSE, 8: T.ROTATE_90}.get(orientation)
    return im.transpose(turn) if turn is not None else im


def to_mode(im, mode):
    """转成 mode。16 位灰度图按比例换算（直接转会一片白）；要不透明的图时，透明的地方垫黑底（直接转会露出藏着的颜色）。"""
    from PIL import Image
    if im.mode.startswith('I;16'):
        import numpy as np
        im = Image.fromarray((np.asarray(im).astype(np.uint16) >> 8).astype(np.uint8))
    elif im.mode == 'I':                         # 旧版 Pillow 把 16 位灰度图读成 32 位
        im = im.point(lambda v: v * (1 / 256)).convert('L')
    if mode == 'RGB' and (im.mode in ('RGBA', 'LA', 'PA') or 'transparency' in im.info):
        im = im.convert('RGBA')
        out = Image.new('RGB', im.size)
        out.paste(im, mask=im.getchannel('A'))
        return out
    return im.convert(mode)


def open_image(raw, mode, side):
    """打开用户选的图片，转成 mode；后面反正会缩到最长边 side。太大的抛 ImageTooBig（说明可以直接给用户看）。
    照片按记录的方向转正，颜色和透明度的处理见 to_mode。"""
    import io
    from PIL import Image
    src = io.BytesIO(raw) if isinstance(raw, (bytes, bytearray)) else raw
    try:
        im = Image.open(src)
    except Image.DecompressionBombError:
        raise ImageTooBig('图片的像素太多了，请先缩小到 10000×10000 以内再选') from None
    with im:
        try:
            orientation = im.getexif().get(0x0112, 1)
        except Exception:                           # 拍摄信息坏了不影响看图
            orientation = 1
        if im.width * im.height > BIG_PIXELS:
            im.draft('RGB', (side, side))           # 只对 JPG 有用：解码时直接缩小
        if im.width * im.height > MAX_PIXELS:
            raise ImageTooBig(f'图片的像素太多了（{im.width}×{im.height}），请先缩小到 10000×10000 以内再选')
        im.load()
        k = max(im.size) // side
        if im.width * im.height > BIG_PIXELS and k > 1:
            out = Image.new(mode, (-(-im.width // k), -(-im.height // k)))
            for y in range(0, im.height, 256 * k):              # 一条一条缩，不用同时多留一份整图
                part = im.crop((0, y, im.width, min(im.height, y + 256 * k)))
                out.paste(to_mode(part, mode).reduce(k), (0, y // k))
            return _upright(out, orientation)
        return _upright(to_mode(im, mode), orientation)


# ------------------------------------------------------------ 现在还有多少内存能用
def free_gb(total=False):
    """Windows 现在还能用的内存（GB）：空闲物理内存和还能提交的内存取小的（后者用完一样会报内存不足）。读不到返回 None。
    total=True：电脑一共有多少物理内存。"""
    if os.name != 'nt':
        return None
    try:
        import ctypes

        class _MS(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                        ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        m = _MS()
        m.dwLength = ctypes.sizeof(_MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            if total:
                return m.ullTotalPhys / 1024 ** 3
            return min(m.ullAvailPhys, m.ullAvailPageFile) / 1024 ** 3
    except Exception:
        errlog.note()
    return None


_JOB = None
TOO_MUCH = '内存不够，这一步没有做完。请关掉一些占内存的程序再试；还不行的话，把工具日志发给作者'


def cap_process(gb=None):
    """总闸（2026-12-20）：给当前进程设内存上限，默认是电脑内存的一半、至少 4 GB。万一哪里失控，只会让那一步报
    MemoryError，不会把整台电脑拖垮。正常用到的远低于它。只管这个进程自己：它开的子进程（游戏、浏览器窗口、新版本）
    不受限（SILENT_BREAKAWAY_OK），生成用的子进程自己再设一次。设不了就算了。返回设了多少 GB，没设返回 None。"""
    global _JOB
    if os.name != 'nt' or _JOB:
        return None
    try:
        import ctypes
        from ctypes import wintypes as w
        total = free_gb(total=True)
        if gb is None:
            if not total:
                return None
            gb = max(4.0, total / 2)

        class Basic(ctypes.Structure):
            _fields_ = [('t1', ctypes.c_int64), ('t2', ctypes.c_int64), ('flags', w.DWORD), ('minws', ctypes.c_size_t),
                        ('maxws', ctypes.c_size_t), ('nproc', w.DWORD), ('aff', ctypes.c_size_t), ('prio', w.DWORD),
                        ('sched', w.DWORD)]

        class Ext(ctypes.Structure):
            _fields_ = [('basic', Basic), ('io', ctypes.c_uint64 * 6), ('proc_mem', ctypes.c_size_t),
                        ('job_mem', ctypes.c_size_t), ('peak_proc', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]
        k = ctypes.WinDLL('kernel32')
        k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = w.HANDLE, [w.LPVOID, w.LPCWSTR]
        k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
        k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        k.GetCurrentProcess.restype = w.HANDLE
        k.CloseHandle.argtypes = [w.HANDLE]
        job = k.CreateJobObjectW(None, None)
        if not job:
            return None
        e = Ext()
        e.basic.flags = 0x100 | 0x1000                   # 每个进程的内存上限 | 子进程不进这个组
        e.proc_mem = int(gb * 1024 ** 3)
        if not (k.SetInformationJobObject(job, 9, ctypes.byref(e), ctypes.sizeof(e))
                and k.AssignProcessToJobObject(job, k.GetCurrentProcess())):
            k.CloseHandle(job)
            return None
        _JOB = job                                       # 句柄要一直留着
        return gb
    except Exception:
        return None


def reuse_image_memory(mb=64):
    """生成一代主战者的子进程里用（2026-12-26）：大图是一条一条处理的，Pillow 每做一条都向系统要一块内存、用完就还，
    一个大模型前后要还几 GB，几个进程一起要时互相拖慢。留 mb 这么多循环用。"""
    try:
        from PIL import Image
        Image.core.set_block_size(1 << 20)
        Image.core.set_blocks_max(mb)
    except Exception:
        errlog.note()


class Gate:
    """费内存的活儿开始前排队：空闲内存不够就等前面的做完再开始。没有别的在做时一定放行（不会互相等死）。
    刚放行的几秒里内存还没真正占上，先按它报的数预留，免得几个同时挤进来。"""
    GRACE = 4.0

    def __init__(self, reserve=None):
        # 给系统和别的程序留的 GB：至少 1，内存大的电脑留总量的 15%
        self.RESERVE = reserve if reserve is not None else max(1.0, (free_gb(total=True) or 0) * 0.15)
        self._lock = threading.Lock()
        self._run = {}
        self._no = 0

    def _enter(self, gb):
        with self._lock:
            free = free_gb() if self._run else None
            if free is not None:
                now = time.monotonic()
                free -= sum(g for g, t in self._run.values() if now - t < self.GRACE)
                if free < gb + self.RESERVE:
                    return None
            self._no += 1
            self._run[self._no] = (gb, time.monotonic())
            return self._no

    @contextlib.contextmanager
    def room(self, gb, check=None):
        """check：等的时候反复调用，用来响应取消（抛异常就不等了）。"""
        while (k := self._enter(gb)) is None:
            if check:
                check()
            time.sleep(0.2)
        try:
            yield
        finally:
            with self._lock:
                self._run.pop(k, None)


gate = Gate()


# ------------------------------------------------------------ 攒着没写的结果：太多就先放到硬盘
class _Disk:
    """放在硬盘上的一份结果，没人再用它时自动删掉。"""

    def __init__(self, folder, data):
        fd, self.path = tempfile.mkstemp(prefix='spool_', dir=folder)
        self.n = len(data)
        try:
            with os.fdopen(fd, 'wb') as fp:
                fp.write(data)
        except BaseException:
            self.__del__()
            raise

    def __len__(self):
        return self.n

    def read(self):
        with open(self.path, 'rb') as fp:
            data = fp.read()
        if len(data) != self.n:
            raise OSError(f'暂存的结果不完整：{self.path}')
        return data

    def __del__(self):
        try:
            os.remove(self.path)
        except Exception:
            pass  # 对象销毁时删临时文件，删不掉由下次清理


def data(x):
    """取出内容：bytes 原样返回，放在硬盘上的读回来。"""
    return x.read() if isinstance(x, _Disk) else x


class Spool:
    """hold(内容)：内存里留够 KEEP 以后，再来的写到硬盘，返回能交给 data() 的东西。硬盘写不了（满了）就还留在内存里。"""
    KEEP = 192 << 20
    SMALL = 64 << 10        # 很小的不值得写文件

    def __init__(self, folder, *, elastic=False):
        self.folder, self.used, self._lock = folder, 0, threading.Lock()
        self.elastic = elastic and os.name == 'nt'

    def hold(self, x):
        if not isinstance(x, (bytes, bytearray)) or len(x) < self.SMALL:
            return x
        with self._lock:
            size = self.used + len(x)
            # 前台替换会短时间持有明文和待写文件。只在内存宽裕时借用额外空间，
            # 每次超出默认额度都重新看余量，给并发编码和系统留空间。
            if size <= self.KEEP or (self.elastic and size <= 512 << 20
                                     and (free_gb() or 0) >= gate.RESERVE + 5):
                self.used += len(x)
                return x
        try:
            os.makedirs(self.folder, exist_ok=True)
            return _Disk(self.folder, x)
        except OSError:
            return x


class Files(dict):
    """{哈希: (资源名, 加密后的内容)}：要写进游戏的文件。放进来的内容超量时存到硬盘，用内容时要经过 data()。"""

    def __init__(self, folder, *, elastic=False):
        super().__init__()
        self.spool = Spool(folder, elastic=elastic)

    def __setitem__(self, h, v):
        super().__setitem__(h, (v[0], self.spool.hold(v[1])))


def wipe(folder):
    """清掉上次没删干净的暂存文件（工具中途被关掉）。"""
    try:
        for f in os.listdir(folder):
            if f.startswith('spool_'):
                try:
                    os.remove(os.path.join(folder, f))
                except OSError:
                    pass
    except OSError:
        pass
