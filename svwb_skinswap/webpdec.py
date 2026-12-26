"""解码单帧 WebP 大图（2026-12-26）：用 PyAV 自带的 libwebp 直接写进目标内存。

Pillow 按动画解码：两块画布、解码结果、图片各占一份，一张 8192×8192 的图最多要 1 GB。直接解码只要成图那 256 MB，快约四成，
像素逐字节一样（tools/test_formats.py 核对）。找不到库、文件是动画或有问题时返回 None，调用方照旧用 Pillow。
"""
import ctypes as C
import glob
import os
import sys
import threading

from . import errlog

MIN_PIXELS = 1024 * 1024        # 小图用 Pillow 就好
_lock = threading.Lock()
_lib = None                     # None 还没找过 / False 没有 / 已载入的库


class _Buffer(C.Structure):         # WebPDecBuffer，联合体里用 RGBA 那一种；_rest 补足 YUVA 那一种的大小
    _fields_ = [('colorspace', C.c_int), ('width', C.c_int), ('height', C.c_int), ('external', C.c_int),
                ('rgba', C.c_void_p), ('stride', C.c_int), ('size', C.c_size_t), ('_rest', C.c_size_t * 7),
                ('pad', C.c_uint32 * 4), ('private', C.c_void_p)]


class _Config(C.Structure):         # WebPDecoderConfig
    _fields_ = [('input', C.c_int * 5), ('pad1', C.c_uint32 * 5), ('output', _Buffer), ('options', C.c_int * 14), ('pad2', C.c_uint32 * 5)]


ABI = 0x0209                        # WEBP_DECODER_ABI_VERSION，库按高位核对结构体对不对得上
RGBA, USE_THREADS = 1, 10           # MODE_RGBA；options 里 use_threads 是第 11 个


def _folders():
    if getattr(sys, '_MEIPASS', None):
        yield os.path.join(sys._MEIPASS, 'webp')                    # tools/build_exe.py 另外放的一份，不用解开整套视频组件
        yield os.path.join(sys._MEIPASS, 'av.libs')                 # 2.7.5 及更早的 exe 装了更新包：视频组件是直接解开的
    import importlib.util
    spec = None if getattr(sys, 'frozen', False) else importlib.util.find_spec('av')          # 只找位置，不导入
    if spec and spec.origin:
        yield os.path.join(os.path.dirname(os.path.dirname(spec.origin)), 'av.libs')


def _load():
    global _lib
    with _lock:
        if _lib is None:
            _lib = False
            for d in _folders() if os.name == 'nt' else ():
                need, main = glob.glob(os.path.join(d, 'libsharpyuv-*.dll')), glob.glob(os.path.join(d, 'libwebp-*.dll'))
                if not need or not main:
                    continue
                try:
                    C.CDLL(need[0])                                 # libwebp 要用它，先载入就不用管搜索路径
                    lib = C.CDLL(main[0])
                    lib.WebPGetInfo.restype = lib.WebPInitDecoderConfigInternal.restype = lib.WebPDecode.restype = C.c_int
                    lib.WebPGetInfo.argtypes = [C.c_char_p, C.c_size_t, C.POINTER(C.c_int), C.POINTER(C.c_int)]
                    lib.WebPInitDecoderConfigInternal.argtypes = [C.POINTER(_Config), C.c_int]
                    lib.WebPDecode.argtypes = [C.c_char_p, C.c_size_t, C.POINTER(_Config)]
                    _lib = lib
                    break
                except (OSError, AttributeError):
                    errlog.note('载入 libwebp')
        return _lib


def available():
    return bool(_load())


def raw(data):
    """WebP 文件内容 → (宽, 高, RGBA 内容 bytearray)；不适合或做不了时返回 None。"""
    if data[:4] != b'RIFF' or data[8:12] != b'WEBP' or data[12:16] == b'VP8X' and data[20] & 2:       # 2 = 动画
        return None
    lib = _load()
    if not lib:
        return None
    w, h = C.c_int(), C.c_int()
    if not lib.WebPGetInfo(data, len(data), C.byref(w), C.byref(h)) or w.value * h.value < MIN_PIXELS:
        return None
    w, h, cfg = w.value, h.value, _Config()
    if not lib.WebPInitDecoderConfigInternal(C.byref(cfg), ABI):
        return None
    buf = bytearray(w * h * 4)
    cfg.options[USE_THREADS] = 1
    out = cfg.output
    out.colorspace, out.external, out.rgba, out.stride, out.size = RGBA, 1, C.addressof(C.c_char.from_buffer(buf)), w * 4, len(buf)
    if lib.WebPDecode(data, len(data), C.byref(cfg)):              # 0 = 成功
        return None
    return w, h, buf


def image(w, h, buf, shared=False):
    """raw() 的结果 → 图（不拷贝）。shared：内存还有别人在用，Pillow 会在改它之前先拷一份。"""
    from PIL import Image
    im = Image.frombuffer('RGBA', (w, h), buf, 'raw', 'RGBA', 0, 1)
    im.readonly = int(shared)
    return im
