"""纹理相关的“放得下”处理：
  * repaint_bundle：把来源包的画面缩放后按原格式写进目标包自己的纹理，Sprite 区域/网格换成来源的；
    放不下时降分辨率（Sprite 一起换算，显示大小不变）
  * shrink_bundle：按比例缩小包里的纹理（Spine 图集用归一化坐标，缩小纹理不影响动画定位）
  * merge_cabs：把依赖包（进化时间轴、时间轴里生成的特效）的对象并进主包的主文件，随主包一起加载
"""
import contextlib
import copy
import hashlib
import lzma
import math
import os
import struct
import threading
import time
from collections import deque

import attrs
import lz4.block
from . import errlog
from . import memuse        # 要在 UnityPy（numpy）之前
from . import unitypy
from .unitypy import UnityPy
from PIL import Image, ImageChops, ImageFilter, ImageOps

# ASTC 编码档位（2026-12-09 手机端提速）。手机游戏的贴图是 ASTC，替换时每张都要重新编码；
# UnityPy 默认 quality=100（穷举档），一张 1024×1024 要 12.8 秒。实测：60 档 0.54 秒（PSNR 只降 0.4 dB），
# 10 档（FAST）0.16 秒、快 80 倍、降 1 dB（38.8 dB，肉眼看不出）。电脑版贴图是 BC7，不受影响。解码不看档位。
ASTC_QUALITY = 10


def _fast_astc_context():
    try:
        import functools
        import astc_encoder as _A
        from UnityPy.export import Texture2DConverter as _T
    except Exception:
        return
    if not hasattr(_T, '_get_astc_context'):
        return

    @functools.lru_cache(maxsize=128)
    def _ctx(ident, block_size, hdr=False):
        if hdr:
            cfg = _A.ASTCConfig(_A.ASTCProfile.HDR, *block_size, block_z=1, quality=ASTC_QUALITY)
        else:
            cfg = _A.ASTCConfig(_A.ASTCProfile.LDR, *block_size, block_z=1, quality=ASTC_QUALITY,
                                flags=_A.ASTCConfigFlags.USE_DECODE_UNORM8)
        return _A.ASTCContext(cfg)
    _T._get_astc_context = _ctx


def _compress_lzma_fast(data, write_decompressed_size=False):
    """UnityPy 默认的 LZMA 参数（normal/bt4）很慢；换成 fast/hc4：快 2~3 倍，体积只大约 7%。
    参数写在流头里，Unity 解压不受影响。"""
    dict_size = 0x800000
    co = lzma.LZMACompressor(format=lzma.FORMAT_RAW, filters=[{
        'id': lzma.FILTER_LZMA1, 'dict_size': dict_size, 'lc': 3, 'lp': 0, 'pb': 2,
        'mode': lzma.MODE_FAST, 'mf': lzma.MF_HC4, 'nice_len': 32}])
    cd = co.compress(data) + co.flush()
    if write_decompressed_size:
        return struct.pack('<BIQ', 0x5D, dict_size, len(data)) + cd
    return struct.pack('<BI', 0x5D, dict_size) + cd


def estimate_lzma_size(raw: bytes, parts: int = 8) -> int:
    """估算整块 LZMA 压缩后的大小：切成几段多线程并行压（lzma 会释放 GIL），
    比整块压快好几倍；段与段之间没有上下文，结果会略偏大（偏保守），用来估算纹理缩小比例。"""
    from concurrent.futures import ThreadPoolExecutor
    n = max(1, min(parts, len(raw) // (1 << 20)))
    step = -(-len(raw) // n)
    chunks = [raw[i:i + step] for i in range(0, len(raw), step)]
    with ThreadPoolExecutor(max_workers=len(chunks)) as ex:
        sizes = list(ex.map(lambda c: len(_compress_lzma_fast(c)), chunks))
    return sum(sizes)


_CC_POOL = None
_CC_LOCK = threading.Lock()


def _chunk_compress_par(data, block_info_flag):
    """UnityPy 的分块压缩（LZ4/LZ4HC 每 128 KB 一块）改成多线程同时压：lz4 压缩时放开 GIL，8 线程快约 7 倍；
    块的切法、每块的判断（压完不比原来小就存原样）和顺序都照原函数，结果逐字节一样（2026-12-11 提速：
    一代战斗模型打包一次 1.3 秒，所有资源包保存都走这里）。"""
    global _CC_POOL
    from UnityPy.helpers import CompressionHelper as C
    switch = block_info_flag & 0x3F
    chunk = C.COMPRESSION_CHUNK_SIZE_MAP.get(switch) if switch else None
    func = C.COMPRESSION_MAP.get(switch) if switch else None
    if not switch or not chunk or not func or len(data) < 4 * chunk:
        return _CC_ORIG(data, block_info_flag)
    n = len(data)
    starts = list(range(0, n - n % chunk, chunk))
    tail = n % chunk
    if tail:
        starts.append(n - tail)
    view = memoryview(data)
    with _CC_LOCK:
        if _CC_POOL is None:
            from concurrent.futures import ThreadPoolExecutor
            _CC_POOL = ThreadPoolExecutor(max_workers=max(2, min(24, (os.cpu_count() or 2) * 3 // 4)))       # 几项同时压缩时共用
        pool = _CC_POOL
    out = bytearray()
    info = []
    for b in range(0, len(starts), 128):          # 一批一批切、压（2026-12-20 省内存：以前先把整个包切成小块另存一份）
        pieces = [bytes(view[p:p + chunk]) for p in starts[b:b + 128]]
        for i, (raw, cd) in enumerate(zip(pieces, pool.map(func, pieces)), b):
            last = tail and i == len(starts) - 1
            too_big = len(cd) > len(raw) if last else len(cd) >= len(raw)       # 原函数最后一块用 >，其余用 >=
            if too_big:
                out.extend(raw)
                info.append((len(raw), len(raw), block_info_flag ^ switch))
            else:
                out.extend(cd)
                info.append((len(raw), len(cd), block_info_flag))
    return bytes(out), info


_CC_ORIG = None


def _install_fast_lzma():
    global _CC_ORIG
    try:
        from UnityPy.helpers import CompressionHelper as C
        from UnityPy.enums.BundleFile import CompressionFlags
        C.compress_lzma = _compress_lzma_fast
        C.COMPRESSION_MAP[CompressionFlags.LZMA] = _compress_lzma_fast
        if _CC_ORIG is None:
            _CC_ORIG = C.chunk_based_compress
            C.chunk_based_compress = _chunk_compress_par
    except Exception:
        errlog.note()


@unitypy.on_load
def _tune_unitypy(mod):
    """UnityPy 第一次载入后做的调整（见 unitypy.py）。"""
    _fast_astc_context()
    mod.config.FALLBACK_UNITY_VERSION = '2022.3.0f1'        # 游戏包里的版本号被抹掉了
    _install_fast_lzma()
    memuse.watch_unitypy(mod)


# ---------------------------------------------------------------- 多进程 BC7 编码
from . import procwatch  # noqa: E402

# etcpak 编码时不释放 GIL，多线程没用；大纹理切成横条交给子进程并行编码（结果与单进程逐字节一致）
BC7 = 25
_pool = None
POOL_OK = True      # 一代生成的子进程里关掉（core._classic_job），不然子进程里再开进程池，进程套进程
_pool_lock = threading.RLock()
_pool_users, _pool_drop = 0, False      # 有几张图正在用进程池；用完后要不要关


_POOL_MAX = None    # 编码进程池大小；None = 按核数（最多 8）。一代生成的子进程里按分到的核数设小（set_pool_workers）


def set_pool_workers(n):
    """一代生成的子进程里用（2026-12-13）：以前子进程里整个关掉 BC7 进程池（防进程套进程），战斗模型、对战立绘的大贴图
    变成单进程编码，并行时比逐项跑还慢 3 倍（克里萨尔战斗模型 9.5 → 29.6 秒）。改成每个子进程开一个小池子，
    池子大小 = 核数 ÷ 同时在跑的子进程数（主进程算好传进来）。只有 2048×2048 以上的 BC7 大图才会真的开。"""
    global _POOL_MAX, POOL_OK
    _POOL_MAX = max(1, int(n))
    POOL_OK = _POOL_MAX > 1


def _get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            from concurrent.futures import ProcessPoolExecutor
            n = _POOL_MAX or max(1, min(8, (os.cpu_count() or 2) - 1))
            # 子进程用不到 OpenBLAS 的多线程，它却按核数预留内存，内存紧张时进程都起不来（2026-12-18）
            os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
            _pool = ProcessPoolExecutor(max_workers=n)
        return _pool


@contextlib.contextmanager
def _using_pool():
    """编码一张大图期间占住进程池。战场背景和普通换皮同时在做时，先做完的一边会调 shutdown_pool，不能把另一边正用的关掉。"""
    global _pool_users
    with _pool_lock:
        pool = _get_pool()
        _pool_users += 1
    try:
        yield pool
    finally:
        with _pool_lock:
            _pool_users -= 1
            drop = _pool_drop and not _pool_users
        if drop:
            shutdown_pool()


def shutdown_pool():
    """关掉编码进程池；还有图在编码时等它编码完再关。"""
    global _pool, _pool_drop
    with _pool_lock:
        _pool_drop = _pool is not None and _pool_users > 0
        if _pool is not None and not _pool_drop:
            _pool.shutdown(wait=False, cancel_futures=True)
            _pool = None


def _bc7_strip(raw, w, h):
    """把整块 RGBA 全零的 4×4 区域剔除，减少跨进程复制。其它块逐像素保留。"""
    import numpy as np
    pixels = np.frombuffer(raw, dtype=np.uint64).reshape(h // 4, 4, w // 2)
    lines = pixels[:, 0] | pixels[:, 1] | pixels[:, 2] | pixels[:, 3]
    mask = (lines[:, ::2] | lines[:, 1::2]) != 0
    count = np.count_nonzero(mask)
    if count * 8 >= mask.size * 7:
        return raw, w, h, None
    # 每行 64 个块，末行补零。一个块占 16 个编码字节。
    if not count:
        return b'', 0, 0, mask
    blocks = pixels.view("V16").swapaxes(1, 2)[mask]
    rows = (count + 63) // 64
    packed = np.empty((rows * 64, 4), dtype="V16")
    packed[:count] = blocks
    packed[count:] = bytes(16)
    return np.ascontiguousarray(packed.reshape(rows, 64, 4).swapaxes(1, 2)).tobytes(), 256, rows * 4, mask


def _bc7_restore(encoded, mask):
    if mask is None:
        return encoded
    import numpy as np
    from . import _bc7worker
    empty = _bc7worker.encode(bytes(64), 4, 4)
    out = np.full(mask.shape, empty, dtype='V16')
    count = np.count_nonzero(mask)
    if count:
        out[mask] = np.frombuffer(encoded, dtype='V16', count=count)
    return out.tobytes()


def _bc7_parallel(img: Image.Image) -> bytes:
    with _using_pool() as pool:
        return _bc7_strips(img, pool)


def _bc7_strips(img, pool):
    from . import _bc7worker
    w, h = img.size
    parts = max(2, pool._max_workers * 2)
    step = max(4, (h // parts + 3) // 4 * 4)
    step = max(4, min(step, (8 << 20) // (w * 4) // 4 * 4))      # 每条最多 8 MB（条切多大不影响结果）
    # 2026-12-20 省内存：以前先把整图翻转、转成字节、切成条，全部排进队列（同时多出三四份整图）；
    # 现在切一条送一条，排队的只比进程数多一两条。结果逐字节一样
    out, jobs = [], deque()

    def collect():
        fut, mask = jobs.popleft()
        encoded = procwatch.result(pool, fut, procwatch.IDLE_ENCODE) if fut is not None else b''
        out.append(_bc7_restore(encoded, mask))

    for y in range(0, h, step):
        n = min(step, h - y)
        while len(jobs) > pool._max_workers:
            collect()
        strip = img.crop((0, h - y - n, w, h - y))
        raw, width, height, mask = _bc7_strip(strip.tobytes('raw', 'RGBA', 0, -1), w, n)
        fut = pool.submit(_bc7worker.encode, raw, width, height) if raw else None
        jobs.append((fut, mask))
    while jobs:
        collect()
    return b''.join(out)


# 贴图编码结果缓存（2026-12-10 提速）。一代主战者生成方式（classic.ALGO_VER）一改，
# 整套结果缓存失效，几百张贴图要全部重新编码（冷生成 172 秒里编码占 77 秒），可这些图大多一个像素都没变。
# 这里按「编码器版本 + 格式 + 尺寸 + 像素」做键缓存编码结果，和生成算法版本无关；同一张图下次直接取。
# 改了编码方式（etcpak / BC7 / ASTC 的参数）要把 ENC_CACHE_VER 加一。
ENC_CACHE_VER = 'enc-1'
ENC_CACHE_MIN_PIXELS = 128 * 128            # 小图编码本来就快，不缓存（省得一堆小文件）
ENC_CACHE_LIMIT = 512 << 20                 # 最多占 512MB，超出删最久没用的。存的时候压缩（见 _seal），能放的内容比以前不压缩的 1GB 还多
_ENC_CACHE = {'dir': None, 'writes': 0}
_ENC_LOCK = threading.Lock()


def set_encode_cache(path):
    """启用编码缓存（工具数据目录下的 texcache）；None 关闭。"""
    _ENC_CACHE['dir'] = path or None


def _enc_cache_key(img, fmt):
    h = hashlib.sha1(f'{ENC_CACHE_VER}|{int(fmt)}|{img.mode}|{img.width}x{img.height}'.encode())
    for y in range(0, img.height, 1024):            # 一条一条算，和整张一起算的结果一样，不用多拷一份整图
        part = img if img.height <= 1024 else img.crop((0, y, img.width, min(img.height, y + 1024)))
        h.update(part.tobytes())
    return h.hexdigest()


def prune_encode_cache(limit=ENC_CACHE_LIMIT):
    d = _ENC_CACHE['dir']
    if not d:
        return
    try:
        items = _enc_items(d)
        total = sum(x[1] for x in items)
        if total > limit and pack_encode_cache():       # 先把以前没压缩的压一遍，还是超了才删
            items = _enc_items(d)
            total = sum(x[1] for x in items)
        for _, size, path in sorted(items):
            if total <= limit:
                break
            try:
                os.remove(path)
                total -= size
            except OSError:
                pass
    except OSError:
        pass


def _enc_items(d):
    """[(修改时间, 大小, 路径)]，顺手删掉写到一半被结束留下的临时文件。"""
    items = []
    with os.scandir(d) as it:
        for e in it:
            if e.name.endswith(CACHE_EXTS):
                st = e.stat()
                items.append((st.st_mtime, st.st_size, e.path))
            elif e.name.endswith('.tmp') and time.time() - e.stat().st_mtime > 86400:
                os.remove(e.path)
    return items


def pack_encode_cache(stop=lambda: False):
    """2.7.5 存下的内容没有压缩：压一遍，内容不变，照样能用。更早的没有末尾的标记，cache_get 早就不认了，只是占地方：删掉
    （2026-12-25 在一台电脑上看到 1 GB 全是这种）。返回处理了几个；stop() 为真时停下，剩下的下次再做。"""
    d, n = _ENC_CACHE['dir'], 0
    if not d or not os.path.isdir(d):
        return 0
    for mtime, size, path in _enc_items(d):
        if stop():
            break
        try:
            with open(path, 'rb') as fp:
                fp.seek(-min(24, size), os.SEEK_END)
                mark = fp.read(4)
                if mark in (_SEAL_LZ4, _SEAL_RAW) or mark == _SEAL and size < _PACK_MIN + 24:
                    continue
                fp.seek(0)
                data = _unseal(fp.read()) if mark == _SEAL else None
            if data is None:                    # 没有标记，或者已经坏了
                os.remove(path)
                n += 1
                continue
            parts = _seal(data)
            if parts[1][:4] == _SEAL:           # 压不小的保持原样，换个标记，下次不再试
                parts = data, _SEAL_RAW + parts[1][4:]
            _write_parts(path, parts)
            os.utime(path, (mtime, mtime))      # 压缩不算用过
            n += 1
        except OSError:
            continue                            # 正在用或刚被删：下次再说
    return n


CACHE_EXTS = ('.tex', '.pta', '.fit', '.cm', '.cmb', '.cab')        # 贴图编码 / 一代语音 PTADPCM 编码（classic.pt_encode）/ 资源包定长（core.fit_size）


_SEAL = b'SVC1'         # 每项末尾：标记 + 内容的 sha1
_SEAL_LZ4 = b'SVC2'     # 前面的内容用 lz4 压过，sha1 是没压时的（2026-12-25：贴图能压到三分之一，解压比读硬盘快）
_SEAL_RAW = b'SVC3'     # 和 SVC1 一样没压，但试过压不小
_PACK_MIN = 64 << 10    # 太小的不值得压


def _seal(data):
    """内容 → (写进文件的内容, 末尾的标记和 sha1)。"""
    sha = hashlib.sha1(data).digest()
    if len(data) < _PACK_MIN:
        return data, _SEAL + sha
    packed = lz4.block.compress(data)
    if len(packed) > len(data) * 0.9:
        return data, _SEAL_RAW + sha
    return packed, _SEAL_LZ4 + sha


def _unseal(raw):
    """文件内容 → 原内容；残缺、内容坏了的返回 None。"""
    mark, sha = raw[-24:-20], raw[-20:]
    if mark == _SEAL_LZ4:
        try:
            data = lz4.block.decompress(memoryview(raw)[:-24])
        except (lz4.block.LZ4BlockError, ValueError, MemoryError):
            return None
    elif mark in (_SEAL, _SEAL_RAW):
        data = raw[:-24]
    else:
        return None
    return data if hashlib.sha1(data).digest() == sha else None


def _write_parts(path, parts):
    """先写临时文件再改名：并行线程写同一项也不会读到半截。"""
    tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.tmp'
    try:
        with open(tmp, 'wb') as fp:
            for x in parts:
                fp.write(x)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def cache_get(key, ext):
    """按内容缓存（texcache 目录）里取一项，没有返回 None。残缺、内容坏了的（断电、磁盘出错）当作没有。"""
    d = _ENC_CACHE['dir']
    if not d:
        return None
    path = os.path.join(d, key + ext)
    try:
        with open(path, 'rb') as fp:
            data = _unseal(fp.read())
    except OSError:
        return None
    if data is None:
        return None
    try:
        os.utime(path)                      # 记为最近用过
    except OSError:
        pass
    return data


def cache_put(key, ext, data):
    d = _ENC_CACHE['dir']
    if not d:
        return
    try:
        parts = _seal(data)
        try:
            _write_parts(os.path.join(d, key + ext), parts)
        except FileNotFoundError:                   # 第一次用。不必每写一项都查一遍文件夹在不在
            os.makedirs(d, exist_ok=True)
            _write_parts(os.path.join(d, key + ext), parts)
        with _ENC_LOCK:
            _ENC_CACHE['writes'] += 1
            due = _ENC_CACHE['writes'] % 50 == 0
        if due:
            prune_encode_cache()
    except OSError:
        pass


def encode_image(img: Image.Image, fmt) -> bytes:
    if not _ENC_CACHE['dir'] or img.width * img.height < ENC_CACHE_MIN_PIXELS:
        return _encode_image(img, fmt)
    if int(fmt) == BC7:
        from . import gpubc7
        data = gpubc7.encode(img)            # 用显卡重新编码比算缓存键（整张图的 SHA-1）还快，不进缓存
        if data is not None:
            return data
    key = _enc_cache_key(img, fmt)
    data = cache_get(key, '.tex')
    if data is None:
        data = _encode_image(img, fmt, try_gpu=False)  # 同张图已尝试过显卡，缓存未命中时直接走 CPU
        cache_put(key, '.tex', data)
    return data


def _encode_image(img: Image.Image, fmt, try_gpu=True) -> bytes:
    global POOL_OK
    if try_gpu and int(fmt) == BC7:
        from . import gpubc7
        data = gpubc7.encode(img)
        if data is not None:
            return data
    if (POOL_OK and int(fmt) == BC7 and img.width % 4 == 0 and img.height % 4 == 0
            and img.width * img.height >= 2048 * 2048):
        try:
            return _bc7_parallel(img if img.mode == 'RGBA' else img.convert('RGBA'))
        except Exception as ex:
            if isinstance(ex, procwatch.PoolStuck):
                POOL_OK = False             # 这台电脑现在开不动子进程：后面的都在本进程里编码，别每张图都等一遍
                print(f'[贴图编码] {ex}，改在本进程里编码', flush=True)
            shutdown_pool()
    from UnityPy.export.Texture2DConverter import image_to_texture2d
    data, _ = image_to_texture2d(img, fmt)
    return data

TEXTURE_ONLY = {'AssetBundle', 'Texture2D', 'Sprite'}


class _RawNode:
    """BundleFile.files 里的原始节点（.resS 等）。save() 时原样写出。"""
    def __init__(self, data: bytes, flags: int):
        self.bytes = bytes(data)
        self.flags = flags

    def save(self):
        return self.bytes


def _flags(env):
    f = env.file
    return int(f.dataflags), int(getattr(f, '_block_info_flags', 3))


def types_of(data: bytes):
    env = UnityPy.load(data)
    return {o.type.name for o in env.objects}


def is_texture_only(data: bytes):
    try:
        t = types_of(data)
    except Exception:
        return False
    return 'Texture2D' in t and t <= TEXTURE_ONLY


def has_textures(data: bytes):
    try:
        return 'Texture2D' in types_of(data)
    except Exception:
        return False


def is_premultiplied(img: Image.Image) -> bool:
    """判断 RGBA 画面是不是预乘透明度（Spine 图集 pma:true 那种）：几乎所有像素都满足 RGB ≤ A。
    直通透明度的图里，半透明的亮色像素（RGB > A）会大量出现。"""
    r, g, b, a = img.split()
    hist_a = a.histogram()
    if hist_a[255] == img.width * img.height:
        return True                      # 完全不透明：两种处理结果一样
    semi = sum(hist_a[1:255])            # 半透明像素：直通图的抗锯齿边缘大量 RGB > A，预乘图几乎没有
    over = sum(ImageChops.subtract(ImageChops.lighter(ImageChops.lighter(r, g), b), a).histogram()[9:])
    return over <= max(64, semi * 0.01)


def clamp_premultiplied(img: Image.Image) -> Image.Image:
    """预乘图里 RGB 不能超过 A，否则按预乘混合会叠加出发白的亮点。"""
    r, g, b, a = img.split()
    return Image.merge('RGBA', (ImageChops.darker(r, a), ImageChops.darker(g, a), ImageChops.darker(b, a), a))


def resize_rgba(img: Image.Image, size, pma: bool, sharpen: bool = False) -> Image.Image:
    """缩放 RGBA 画面。
    Pillow 缩放 RGBA 时会自己先预乘再还原，对直通透明度的图是对的；
    但预乘图再预乘一次，边缘会被不透明像素的颜色“撑亮”（RGB > A），游戏里就是一圈白点。
    预乘图逐通道用 Lanczos 保持清晰轮廓，必要时对 RGB 做温和保锐，最后 clamp 把 RGB 严格限制在 A 以内。"""
    size = tuple(size)
    if img.size == size:
        return img
    up = size[0] > img.width or size[1] > img.height
    do_sharp = sharpen and max(size) >= 512 and (up or size[0] <= img.width * 0.98 or size[1] <= img.height * 0.98)
    if not pma:
        out = img.resize(size, Image.LANCZOS)
        if do_sharp:
            r, g, b, a = out.split()
            flt = ImageFilter.UnsharpMask(radius=1.0, percent=60 if up else 40, threshold=2)
            out = Image.merge('RGBA', (r.filter(flt), g.filter(flt), b.filter(flt), a))
        return out
    bands = [band.resize(size, Image.LANCZOS) for band in img.split()]
    if do_sharp:
        flt = ImageFilter.UnsharpMask(radius=1.0, percent=60 if up else 40, threshold=2)
        bands = [bands[0].filter(flt), bands[1].filter(flt), bands[2].filter(flt), bands[3]]
    return clamp_premultiplied(Image.merge('RGBA', bands))


def _encode(img: Image.Image, fmt, width, height, mips, pma=False):
    out = []
    for lv in range(max(1, mips)):
        w, h = max(1, width >> lv), max(1, height >> lv)
        im = resize_rgba(img, (w, h), pma)
        out.append(encode_image(im, fmt))
    return b''.join(out)


def _node_name(path):
    return path.split('/')[-1] if path else ''


def _resS_bufs(env):
    bufs = {}
    for name, f in env.file.files.items():
        if name.lower().endswith(('.ress', '.resource')):
            raw = f.bytes if hasattr(f, 'bytes') else f.save()
            bufs[name] = bytearray(raw)
    return bufs


def _put_resS(env, bufs):
    for name, buf in bufs.items():
        old = env.file.files[name]
        env.file.files[name] = _RawNode(buf, getattr(old, 'flags', 0))


def _pair_textures(ta, tb):
    """按名字（去掉数字）配对，配不上就按顺序。"""
    import re
    key = lambda t: re.sub(r'\d+', '#', t.m_Name)
    mb = {}
    for t in tb:
        mb.setdefault(key(t), []).append(t)
    pairs = []
    rest_b = list(tb)
    for t in ta:
        cand = mb.get(key(t))
        if cand:
            s = cand.pop(0)
            rest_b.remove(s)
            pairs.append((t, s))
        else:
            pairs.append((t, None))
    it = iter(rest_b)
    return [(a, b if b is not None else next(it, None)) for a, b in pairs]


def posterize(img: Image.Image, bits: int, pma: bool = False) -> Image.Image:
    """每通道只保留 bits 位（色阶量化）。压缩纹理块更规整，压缩后明显更小；5 位以上几乎看不出差别。"""
    from PIL import ImageOps
    r, g, b, a = img.split()
    rgb = ImageOps.posterize(Image.merge('RGB', (r, g, b)), bits)
    shift = 8 - bits
    a = a.point(lambda v: 0 if v < 16 else (255 if v > 240 else ((v >> shift) << shift)))
    out = Image.merge('RGBA', (*rgb.split(), a))
    return clamp_premultiplied(out) if pma else out


_VFMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4}


def _sprites_by_texture(env):
    """{纹理 path_id: [Sprite 对象]}（只看文件内引用）。"""
    out = {}
    for o in env.objects:
        if o.type.name != 'Sprite':
            continue
        tex = o.read_typetree()['m_RD']['texture']
        if tex['m_FileID'] == 0:
            out.setdefault(tex['m_PathID'], []).append(o)
    return out


def _scale_positions(vd, kx, ky):
    """按比例缩放 Sprite 网格顶点坐标（位置通道必须是 float32），返回新的顶点数据；看不懂布局返回 None。"""
    chans = vd['m_Channels']
    n = vd['m_VertexCount']
    raw = bytearray(vd['m_DataSize'])
    if not chans or chans[0]['dimension'] < 2 or chans[0]['format'] != 0:
        return None
    strides = {}
    for c in chans:
        if c['dimension']:
            size = _VFMT_SIZE.get(c['format'])
            if size is None:
                return None
            strides[c['stream']] = max(strides.get(c['stream'], 0), c['offset'] + size * c['dimension'])
    starts, pos = {}, 0
    for st in sorted(strides):
        pos = (pos + 15) // 16 * 16
        starts[st] = pos
        pos += strides[st] * n
    if pos > len(raw) or len(raw) - pos >= 16:
        return None
    p = chans[0]
    for i in range(n):
        off = starts[p['stream']] + i * strides[p['stream']] + p['offset']
        x, y = struct.unpack_from('<2f', raw, off)
        struct.pack_into('<2f', raw, off, x * kx, y * ky)
    return bytes(raw)


def _transplant_sprite(tt_a, tt_b, src_wh, new_wh, old_wh):
    """把来源 Sprite 的区域/网格（来源纹理尺寸 src_wh）换算到目标纹理的新尺寸 new_wh 上，
    写进目标 Sprite（名字、纹理引用、渲染键等身份信息不动；显示的单位尺寸保持目标原来的）。不支持返回 None。"""
    rd_a, rd_b = tt_a['m_RD'], tt_b['m_RD']
    if tt_a['m_SpriteAtlas']['m_PathID'] or tt_b['m_SpriteAtlas']['m_PathID'] or \
            rd_a['alphaTexture']['m_PathID'] or rd_b['alphaTexture']['m_PathID'] or \
            rd_a.get('secondaryTextures') or rd_b.get('secondaryTextures') or rd_b.get('m_Bindpose'):
        return None
    sx, sy = new_wh[0] / src_wh[0], new_wh[1] / src_wh[1]
    ppu = tt_a['m_PixelsToUnits'] * new_wh[0] / old_wh[0]
    kx, ky = tt_b['m_PixelsToUnits'] * sx / ppu, tt_b['m_PixelsToUnits'] * sy / ppu
    vd = copy.deepcopy(rd_b['m_VertexData'])
    if (kx, ky) != (1.0, 1.0):
        data = _scale_positions(vd, kx, ky)
        if data is None:
            return None
        vd['m_DataSize'] = data if isinstance(vd['m_DataSize'], (bytes, bytearray)) else list(data)

    def rect(r):
        return {**r, 'x': r['x'] * sx, 'y': r['y'] * sy, 'width': r['width'] * sx, 'height': r['height'] * sy}

    out = copy.deepcopy(tt_a)
    for k in ('m_Pivot', 'm_Extrude', 'm_IsPolygon'):
        if k in tt_b:
            out[k] = copy.deepcopy(tt_b[k])
    out['m_Rect'] = rect(tt_b['m_Rect'])
    out['m_Offset'] = {'x': tt_b['m_Offset']['x'] * sx, 'y': tt_b['m_Offset']['y'] * sy}
    b = tt_b['m_Border']
    out['m_Border'] = {'x': b['x'] * sx, 'y': b['y'] * sy, 'z': b['z'] * sx, 'w': b['w'] * sy}
    out['m_PixelsToUnits'] = ppu
    out['m_PhysicsShape'] = [[{'x': v['x'] * kx, 'y': v['y'] * ky} for v in shape] for shape in tt_b.get('m_PhysicsShape', [])]
    ra = out['m_RD']
    for k in ('m_SubMeshes', 'm_IndexBuffer', 'settingsRaw', 'atlasRectOffset', 'downscaleMultiplier'):
        if k in rd_b:
            ra[k] = copy.deepcopy(rd_b[k])
    ra['m_VertexData'] = vd
    ra['textureRect'] = rect(rd_b['textureRect'])
    ra['textureRectOffset'] = {'x': rd_b['textureRectOffset']['x'] * sx, 'y': rd_b['textureRectOffset']['y'] * sy}
    ut = rd_b['uvTransform']
    ra['uvTransform'] = {'x': ppu, 'y': ut['y'] * sx, 'z': ppu, 'w': ut['w'] * sy}
    return out


def _sprite_pairs(env_a, env_b, t, s):
    """目标纹理 t 和来源纹理 s 各自唯一的 Sprite；不是一对一返回 None。"""
    sa = _sprites_by_texture(env_a).get(t.object_reader.path_id, [])
    sb = _sprites_by_texture(env_b).get(s.object_reader.path_id, [])
    return (sa[0], sb[0]) if len(sa) == 1 and len(sb) == 1 else None


def can_resize(data_a: bytes, data_b: bytes) -> bool:
    """目标包里每张要重绘的纹理都只被一个 Sprite 使用、并且能换算 Sprite：可以降分辨率放进原文件。"""
    try:
        env_a, env_b = UnityPy.load(data_a), UnityPy.load(data_b)
        ta = sorted([o.read() for o in env_a.objects if o.type.name == 'Texture2D'], key=lambda t: t.m_Name)
        tb = sorted([o.read() for o in env_b.objects if o.type.name == 'Texture2D'], key=lambda t: t.m_Name)
        ok = False
        for t, s in _pair_textures(ta, tb):
            if s is None:
                continue
            pr = _sprite_pairs(env_a, env_b, t, s)
            if not pr or _transplant_sprite(pr[0].read_typetree(), pr[1].read_typetree(), (s.m_Width, s.m_Height),
                                            (t.m_Width // 2, t.m_Height // 2), (t.m_Width, t.m_Height)) is None:
                return False
            ok = True
        return ok
    except Exception:
        return False


def _fit_user_image(img: Image.Image, size, fit: str = 'cover', centering=(0.5, 0.5)) -> Image.Image:
    """将用户图片按 cover（居中/指定焦点等比裁切填满）、contain（等比完整放入黑底）或 stretch（不管比例直接铺满）
    适配为指定 RGBA 尺寸。"""
    w, h = int(size[0]), int(size[1])
    src = img.convert('RGBA')
    if fit == 'stretch':
        return src.resize((w, h), Image.LANCZOS)
    if fit == 'contain':
        tw, th = src.size
        ratio = min(w / max(1, tw), h / max(1, th))
        nw, nh = max(1, int(round(tw * ratio))), max(1, int(round(th * ratio)))
        scaled = src.resize((nw, nh), Image.LANCZOS)
        canvas = Image.new('RGBA', (w, h), (0, 0, 0, 255))
        canvas.paste(scaled, ((w - nw) // 2, (h - nh) // 2), scaled)
        return canvas
    fitted = ImageOps.fit(src, (w, h), method=Image.LANCZOS, centering=centering)
    if fitted.mode != 'RGBA':
        fitted = fitted.convert('RGBA')
    return fitted


def to_aspect(img: Image.Image, aspect, fit: str = 'cover', centering=(0.5, 0.5)) -> Image.Image:
    """把图配成 宽:高 = aspect 的比例，只裁切（cover）或补黑边（contain），不缩放；stretch 原样返回。"""
    w, h = img.size
    if fit == 'stretch' or abs(w / h - aspect) < 1e-3:
        return img
    if fit == 'contain':
        nw, nh = max(w, round(h * aspect)), max(h, round(w / aspect))
        out = Image.new('RGBA', (nw, nh), (0, 0, 0, 255))
        src = img.convert('RGBA')
        out.paste(src, ((nw - w) // 2, (nh - h) // 2), src)
        return out
    nw, nh = max(1, min(w, round(h * aspect))), max(1, min(h, round(w / aspect)))
    x, y = round((w - nw) * centering[0]), round((h - nh) * centering[1])
    return img.crop((x, y, x + nw, y + nh))


def repaint_bundle_image(data_a: bytes, img: Image.Image, fit: str = 'cover',
                         bits: int = 0, scale: float = 1.0, centering=(0.5, 0.5)) -> bytes:
    """将一张外部图片（PIL.Image）按目标包原有格式和结构画进纹理包 A，用于自定义卡面。"""
    env_a = UnityPy.load(data_a)
    ta = sorted([o.read() for o in env_a.objects if o.type.name == 'Texture2D'], key=lambda t: t.m_Name)
    if not ta:
        raise ValueError('目标包里没有纹理')
    bufs = _resS_bufs(env_a)
    resized = False
    for t in ta:
        w, h = t.m_Width, t.m_Height
        if scale < 1:
            w = max(16, int(round(t.m_Width * scale / 4)) * 4)
            h = max(16, int(round(t.m_Height * scale / 4)) * 4)
        rendered = _fit_user_image(img, (w, h), fit=fit, centering=centering)
        if bits:
            rendered = posterize(rendered, bits, False)
        mips = t.m_MipCount or 1
        if mips > 1 and (w, h) != (t.m_Width, t.m_Height):
            mips = min(mips, int(math.log2(max(w, h))) + 1)
        new = _encode(rendered, t.m_TextureFormat, w, h, mips, False)
        sd = t.m_StreamData
        if (w, h) != (t.m_Width, t.m_Height):
            resized = True
            t.m_Width, t.m_Height = w, h
            if t.m_MipCount is not None:
                t.m_MipCount = mips
            t.m_CompleteImageSize = len(new)
            if sd and sd.path and sd.size:
                node = _node_name(sd.path)
                if node not in bufs:
                    raise ValueError(f'找不到纹理数据 {sd.path}')
                bufs[node] += b'\x00' * (-len(bufs[node]) % 16)
                sd.offset, sd.size = len(bufs[node]), len(new)
                bufs[node] += new
            else:
                t.image_data = new
            t.save()
        elif sd and sd.path and sd.size:
            node = _node_name(sd.path)
            if node not in bufs or len(new) != sd.size:
                raise ValueError(f'纹理数据长度不一致 {len(new)} != {sd.size}')
            bufs[node][sd.offset:sd.offset + sd.size] = new
        else:
            if len(new) != len(t.image_data or b''):
                raise ValueError('内嵌纹理长度不一致')
            t.image_data = new
            t.save()
    if resized:
        bufs = _compact_resS(env_a, bufs, ta)
    _put_resS(env_a, bufs)
    return env_a.file.save(packer=_flags(env_a))


def repaint_bundle(data_a: bytes, data_b: bytes, bits: int = 0, scale: float = 1.0) -> bytes:
    """来源画面写进目标包（目标包的名字、CAB、格式不变）。失败抛异常。
    纹理只被一个 Sprite 使用时，Sprite 的区域/网格换成来源的（换算到目标纹理上），来源人物不会被原皮肤的轮廓裁掉；
    scale < 1 时纹理按比例降分辨率（Sprite 一起换算，游戏里显示大小不变），用于放不进原文件的情况；
    bits > 0 时对画面做色阶量化（最后的手段，会出现色块）。"""
    env_a = UnityPy.load(data_a)
    env_b = UnityPy.load(data_b)
    ta = sorted([o.read() for o in env_a.objects if o.type.name == 'Texture2D'], key=lambda t: t.m_Name)
    tb = sorted([o.read() for o in env_b.objects if o.type.name == 'Texture2D'], key=lambda t: t.m_Name)
    if not ta or not tb:
        raise ValueError('没有纹理')
    bufs = _resS_bufs(env_a)
    resized = False
    for t, s in _pair_textures(ta, tb):
        if s is None:
            continue
        w, h = t.m_Width, t.m_Height
        pr = _sprite_pairs(env_a, env_b, t, s)
        if scale < 1:
            w = max(4, int(round(t.m_Width * scale / 4)) * 4)
            h = max(4, int(round(t.m_Height * scale / 4)) * 4)
        sp = None
        if pr:
            sp = _transplant_sprite(pr[0].read_typetree(), pr[1].read_typetree(), (s.m_Width, s.m_Height),
                                    (w, h), (t.m_Width, t.m_Height))
        if sp is None:
            w, h = t.m_Width, t.m_Height      # Sprite 换算不了：尺寸保持原样
        img = s.image.convert('RGBA')
        pma = is_premultiplied(img)
        img = resize_rgba(img, (w, h), pma, sharpen=True)
        if bits:
            img = posterize(img, bits, pma)
        mips = t.m_MipCount or 1
        if mips > 1 and (w, h) != (t.m_Width, t.m_Height):
            mips = min(mips, int(math.log2(max(w, h))) + 1)     # Unity 的完整 mip 链按长边算
        new = _encode(img, t.m_TextureFormat, w, h, mips, pma)
        if sp is not None:
            pr[0].save_typetree(sp)
        sd = t.m_StreamData
        if (w, h) != (t.m_Width, t.m_Height):
            resized = True
            t.m_Width, t.m_Height = w, h
            if t.m_MipCount is not None:
                t.m_MipCount = mips
            t.m_CompleteImageSize = len(new)
            if sd and sd.path and sd.size:
                node = _node_name(sd.path)
                if node not in bufs:
                    raise ValueError(f'找不到纹理数据 {sd.path}')
                bufs[node] += b'\x00' * (-len(bufs[node]) % 16)
                sd.offset, sd.size = len(bufs[node]), len(new)
                bufs[node] += new
            else:
                t.image_data = new
            t.save()
        elif sd and sd.path and sd.size:
            node = _node_name(sd.path)
            if node not in bufs or len(new) != sd.size:
                raise ValueError(f'纹理数据长度不一致 {len(new)} != {sd.size}')
            bufs[node][sd.offset:sd.offset + sd.size] = new
        else:
            if len(new) != len(t.image_data or b''):
                raise ValueError('内嵌纹理长度不一致')
            t.image_data = new
            t.save()
    if resized:
        bufs = _compact_resS(env_a, bufs, ta)
    _put_resS(env_a, bufs)
    return env_a.file.save(packer=_flags(env_a))


def _compact_resS(env, bufs, texs):
    """去掉 .resS 里没人引用的旧数据（降分辨率后旧纹理数据留在原处），所有引用按新位置更新。
    texs：包里全部纹理（已改过的对象；UnityPy 保存后再读出来还是旧内容，所以不能重新读）。"""
    new_bufs = {name: bytearray() for name in bufs}
    for t in texs:
        sd = t.m_StreamData
        if sd and sd.path and sd.size:
            node = _node_name(sd.path)
            buf = new_bufs[node]
            buf += b'\x00' * (-len(buf) % 16)
            at = sd.offset
            sd.offset = len(buf)
            buf += memoryview(bufs[node])[at:at + sd.size]
            t.save()
    for o in env.objects:
        if o.type.name in ('AssetBundle', 'Texture2D', 'Sprite'):
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            errlog.note()
            continue
        sd = tt.get('m_StreamData') if isinstance(tt, dict) else None
        if not isinstance(sd, dict) or not sd.get('size'):
            continue
        node = _node_name(sd.get('path', ''))
        if node not in bufs:
            raise ValueError(f'{o.type.name} 引用了未知的外部数据 {node}')
        buf = new_bufs[node]
        buf += b'\x00' * (-len(buf) % 16)
        blob = bytes(bufs[node][sd['offset']:sd['offset'] + sd['size']])
        sd['offset'] = len(buf)
        buf += blob
        o.save_typetree(tt)
    return new_bufs


def has_bg_texture(data: bytes) -> bool:
    """包里是否存在尺寸>=1024 且命名含 _bg 的背景大纹理（且同时存在面积更大的主体纹理）。"""
    try:
        env = UnityPy.load(data)
        sizes = [(t.m_Name or '', t.m_Width * t.m_Height)
                 for o in env.objects if o.type.name == 'Texture2D'
                 for t in [o.read()] if max(t.m_Width, t.m_Height) >= 1024]
        if len(sizes) < 2:
            return False
        mx = max(a for _, a in sizes)
        return any('_bg' in nm.lower() and a < mx for nm, a in sizes)
    except Exception:
        return False


def shrink_bundle(data: bytes, scale: float, bg_scale: float = None, sharpen: bool = True) -> bytes:
    """把包里纹理缩小（宽高同比，按 4 对齐），重建 .resS。
    可选 bg_scale：若包里同时有更大的主体纹理和 *_bg 背景纹理，背景单独按 bg_scale 缩放，保住主体高分辨率。"""
    env = UnityPy.load(data)
    bufs = _resS_bufs(env)
    new_bufs = {name: bytearray() for name in bufs}

    def append(node, blob):
        buf = new_bufs.setdefault(node, bytearray())
        off = len(buf)
        buf += blob
        while len(buf) % 16:
            buf += b'\x00'
        return off

    # 其它对象（Mesh 等）放在 .resS 里的数据原样搬到新 .resS，只更新偏移
    for o in env.objects:
        if o.type.name in ('Texture2D', 'AssetBundle'):
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            errlog.note()
            continue
        sd = tt.get('m_StreamData') if isinstance(tt, dict) else None
        if not sd or not sd.get('size'):
            continue
        node = _node_name(sd.get('path', ''))
        if node not in bufs:
            raise ValueError(f'{o.type.name} 引用了未知的外部数据 {node}')
        blob = bytes(bufs[node][sd['offset']:sd['offset'] + sd['size']])
        sd['offset'] = append(node, blob)
        o.save_typetree(tt)

    tex_reads = [(o, o.read()) for o in env.objects if o.type.name == 'Texture2D']
    max_area = max((t.m_Width * t.m_Height for _, t in tex_reads), default=0)
    for _o, t in tex_reads:
        sd = t.m_StreamData
        is_bg = ('_bg' in (t.m_Name or '').lower()) and (t.m_Width * t.m_Height) < max_area
        cur_scale = bg_scale if (bg_scale is not None and is_bg) else scale
        w = max(4, int(round(t.m_Width * cur_scale / 4)) * 4)
        h = max(4, int(round(t.m_Height * cur_scale / 4)) * 4)
        if max(t.m_Width, t.m_Height) < 1024 or cur_scale >= 0.999 or (w, h) == (t.m_Width, t.m_Height):
            # 小纹理或无需缩放的纹理原样保留，只搬数据
            if sd and sd.path and sd.size:
                node = _node_name(sd.path)
                blob = bytes(bufs[node][sd.offset:sd.offset + sd.size])
                sd.offset = append(node, blob)
                t.save()
            continue
        img = t.image.convert('RGBA')
        mips = t.m_MipCount or 1
        if mips > 1:
            mips = min(mips, int(math.log2(max(1, min(w, h)))) + 1)
        pma = is_premultiplied(img)
        img = resize_rgba(img, (w, h), pma, sharpen=sharpen and not is_bg)
        new = _encode(img, t.m_TextureFormat, w, h, mips, pma)
        t.m_Width, t.m_Height = w, h
        if t.m_MipCount is not None:
            t.m_MipCount = mips
        t.m_CompleteImageSize = len(new)
        if sd and sd.path and sd.size:
            node = _node_name(sd.path)
            sd.offset = append(node, new)
            sd.size = len(new)
        else:
            t.image_data = new
        t.save()
    _put_resS(env, {k: v for k, v in new_bufs.items() if k in bufs})
    return env.file.save(packer=_flags(env))


# ---------------------------------------------------------------- 合并依赖包
# 游戏只按索引里的依赖关系加载包；原皮肤没有位置放的来源依赖包（进化时间轴、时间轴里生成的特效等）
# 只能放进会被加载的包里。包里的所有文件都挂在“包名”目录下（archive:/<主 CAB>/<文件>），
# 单独塞一个序列化文件进去，别的文件按 archive:/<它的 CAB>/<它的 CAB> 是找不到的——
# 所以把它的对象直接并进主文件，引用全部改成文件内引用，纹理数据也写进对象本身。

# 不会引用其它资源的大对象：扫描引用时跳过（省时间）
_LEAF_TYPES = {'Texture2D', 'Texture2DArray', 'Cubemap', 'TextAsset', 'Mesh', 'AudioClip', 'VideoClip', 'Shader', 'Font'}


def _main_file(bundle):
    """包里的主序列化文件（名字不带扩展名的那个）。"""
    for name, f in bundle.files.items():
        if hasattr(f, 'objects') and '.' not in name:
            return f
    raise ValueError('包里没有序列化文件')


def _cab_of(path):
    return str(path).rsplit('/', 1)[-1]


def _remap_pptrs(node, fmap):
    """把 typetree 里所有 PPtr 的 m_FileID 按 fmap（旧 → 新）改掉，返回是否有改动。"""
    changed = False
    if isinstance(node, dict):
        if 'm_FileID' in node and 'm_PathID' in node:
            new = fmap.get(node['m_FileID'], node['m_FileID'])
            if new != node['m_FileID']:
                node['m_FileID'] = new
                return True
            return False
        for v in node.values():
            if isinstance(v, (dict, list, tuple)):
                changed |= _remap_pptrs(v, fmap)
    elif isinstance(node, (list, tuple)):
        for v in node:
            if isinstance(v, (dict, list, tuple)):
                changed |= _remap_pptrs(v, fmap)
    return changed


def _ext_index(sf, ext):
    """sf 里指向 ext.path 的外部引用序号（从 1 开始），没有就加一条。"""
    for i, e in enumerate(sf.externals):
        if e.path == ext.path:
            return i + 1
    sf.externals.append(copy.copy(ext))
    return len(sf.externals)


def _type_index(dst, src, st, fmap):
    """把来源文件的类型 st 对应到目标文件的类型表（相同的直接复用，没有就加一条），返回序号。"""
    for i, t in enumerate(dst.types):
        if t.class_id == st.class_id and t.old_type_hash == st.old_type_hash and \
                (st.class_id != 114 or t.script_id == st.script_id):
            return i
    nt = copy.copy(st)
    if st.class_id == 114 and st.script_type_index is not None and st.script_type_index >= 0:
        ls = src.script_types[st.script_type_index]
        fi = fmap.get(ls.local_serialized_file_index, ls.local_serialized_file_index) \
            if ls.local_serialized_file_index else 0
        for j, s2 in enumerate(dst.script_types):
            if s2.local_serialized_file_index == fi and s2.local_identifier_in_file == ls.local_identifier_in_file:
                nt.script_type_index = j
                break
        else:
            ns = copy.copy(ls)
            ns.local_serialized_file_index = fi
            dst.script_types.append(ns)
            nt.script_type_index = len(dst.script_types) - 1
    dst.types.append(nt)
    return len(dst.types) - 1


def add_sprite(main: bytes, sprite: bytes, key: str) -> bytes:
    """把 sprite 包里的精灵图（和它的贴图）放进 main 包，按名字 key 能以精灵图类型读到；main 原来的内容不变。
    精灵图引用的外部贴图（法线贴图）不带过去：游戏里没有法线贴图的边框也是这样显示的。"""
    env = UnityPy.load(sprite)
    s = _main_file(env.file)
    pid = None
    for obj in list(s.objects.values()):
        if obj.type.name == 'Sprite':
            pid, tt = obj.path_id, obj.read_typetree()
            tt['m_RD']['secondaryTextures'] = []
            obj.save_typetree(tt)
        elif obj.type.name == 'AssetBundle':
            tt = obj.read_typetree()
            tt['m_PreloadTable'] = [p for p in tt['m_PreloadTable'] if not p['m_FileID']]
            obj.save_typetree(tt)
    if pid is None:
        raise ValueError('包里没有精灵图')
    s.externals.clear()
    s.mark_changed()
    env = UnityPy.load(merge_cabs(main, [env.file.save(packer=_flags(env))]))
    m = _main_file(env.file)
    ab = next(o for o in m.objects.values() if o.type.name == 'AssetBundle')
    tt = ab.read_typetree()
    tt['m_Container'].append((key, {'preloadIndex': 0, 'preloadSize': len(tt['m_PreloadTable']),
                                    'asset': {'m_FileID': 0, 'm_PathID': pid}}))
    ab.save_typetree(tt)
    m.mark_changed()
    return env.file.save(packer=_flags(env))


def merge_cabs(main: bytes, deps) -> bytes:
    """把依赖包 deps 的对象并进 main 包的主文件（去掉它们自己的 AssetBundle 对象）。
    main 和 deps 之间、deps 彼此之间的引用都变成文件内引用；其它外部引用（着色器等）按路径对上。
    依赖包放在 .resS 里的纹理数据直接写进纹理对象。调用前各包应已改好 CAB 名。"""
    env = UnityPy.load(main)
    m = _main_file(env.file)
    srcs = []
    for dep in deps:
        denv = UnityPy.load(dep)
        s = _main_file(denv.file)
        bufs = {name: (f.bytes if hasattr(f, 'bytes') else f.save())
                for name, f in denv.file.files.items() if not hasattr(f, 'objects')}
        srcs.append((s, bufs))
    merged = {m.name} | {s.name for s, _ in srcs}
    ab = next(o for o in m.objects.values() if o.type.name == 'AssetBundle')

    # 1. 主文件里原来指向这些依赖包的引用 → 文件内（AssetBundle 对象最后单独处理）
    mmap = {i + 1: 0 for i, e in enumerate(m.externals) if _cab_of(e.path) in merged}
    if mmap:
        for obj in list(m.objects.values()):
            if obj.type.name in _LEAF_TYPES or obj is ab:
                continue
            tt = obj.read_typetree()
            if _remap_pptrs(tt, mmap):
                obj.save_typetree(tt)
        for ls in m.script_types:
            if ls.local_serialized_file_index in mmap:
                ls.local_serialized_file_index = 0

    # 2. 依赖包的对象搬进主文件
    extra_preload = []
    for s, bufs in srcs:
        fmap = {i + 1: (0 if _cab_of(e.path) in merged else _ext_index(m, e)) for i, e in enumerate(s.externals)}
        tmap = {}
        for pid, obj in s.objects.items():
            if obj.type.name == 'AssetBundle':
                sab = obj.read_typetree()
                _remap_pptrs(sab['m_PreloadTable'], fmap)
                extra_preload += sab['m_PreloadTable']
                continue
            if pid in m.objects:
                if m.objects[pid].class_id == obj.class_id:
                    continue        # 同一个资源（Unity 的对象编号由资源本身决定，例如同一个脚本）
                raise ValueError(f'对象编号冲突：{pid}')
            tt = obj.read_typetree()
            changed = _remap_pptrs(tt, fmap)
            if isinstance(tt, dict):
                for key in ('m_StreamData', 'm_Resource'):
                    sd = tt.get(key)
                    if not isinstance(sd, dict):
                        continue
                    path = sd.get('path') or sd.get('m_Source') or ''
                    size = sd.get('size', sd.get('m_Size', 0))
                    if not path or not size:
                        continue
                    if obj.type.name != 'Texture2D' or key != 'm_StreamData':
                        raise ValueError(f'{obj.type.name} 的外部数据无法合并')
                    blob = bufs.get(_cab_of(path))
                    if blob is None:
                        raise ValueError(f'找不到外部数据 {path}')
                    tt['image data'] = bytes(blob[sd['offset']:sd['offset'] + size])
                    tt['m_StreamData'] = {'offset': 0, 'size': 0, 'path': ''}
                    changed = True
            data = obj.save_typetree(tt) if changed else obj.get_raw_data()
            ti = s.types.index(obj.serialized_type)
            if ti not in tmap:
                tmap[ti] = _type_index(m, s, obj.serialized_type, fmap)
            nt = tmap[ti]
            m.objects[pid] = attrs.evolve(obj, assets_file=m, type_id=nt, serialized_type=m.types[nt], data=data)
            extra_preload.append({'m_FileID': 0, 'm_PathID': pid})

    # 3. 主包的预加载表：游戏加载模型时只读表里的对象。原版包里每个对象都在表里，
    #    并进来的时间轴、特效（连同它们引用的着色器等）也要加进去，覆盖整张表的条目跟着变长
    t = ab.read_typetree()
    _remap_pptrs(t, mmap)
    pre = t['m_PreloadTable']
    old_len = len(pre)
    seen = {(p['m_FileID'], p['m_PathID']) for p in pre}
    for p in extra_preload:
        k = (p['m_FileID'], p['m_PathID'])
        if k not in seen and k[1]:
            seen.add(k)
            pre.append(dict(p))
    for _, info in t['m_Container']:
        if info['preloadIndex'] + info['preloadSize'] == old_len:
            info['preloadSize'] += len(pre) - old_len
    gone = {c.lower() for c in merged if c != m.name}
    t['m_Dependencies'] = [d for d in t.get('m_Dependencies', []) if d.lower() not in gone]
    ab.save_typetree(t)
    m.mark_changed()
    return env.file.save(packer=_flags(env))
