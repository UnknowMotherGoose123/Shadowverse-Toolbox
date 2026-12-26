"""用显卡编码 BC7 贴图（2026-12-26）：Windows 自带的 Direct3D 11 计算着色器，不带任何额外组件，各家显卡都能用。

一张 8192×8192 约 0.2 秒（RTX 4070 SUPER；处理器单线程要十几秒），误差比 etcpak 小 1～3 dB：四种块模式都试，取最好的。
着色器源码在 tools/bc7/，由 tools/build_bc7.py 编译。

encode() 返回 None 表示这次不用显卡，调用方照旧用处理器编码。没有显卡、只有软件模拟、自检不对、比处理器还慢、
驱动中途出错，都会在这个进程里停用。设环境变量 SVWB_NO_GPU=1 可以关掉。
"""
import ctypes as C
import os
import struct
import sys
import threading
import time

from . import errlog

CAP = 8192 * 512                # 一次最多编码多少像素。小一点：单次计算太久会被系统当成显卡卡死
SLOW = 40e6                     # 每秒不到这么多像素就不如处理器多进程编码
MIN_PIXELS = 128 * 128          # 再小的图来回传输不划算
_lock = threading.Lock()
_gpu = None                     # None 还没试过 / False 停用 / _Gpu
_P = C.c_void_p


def _call(obj, index, res, *types):
    """COM 对象虚表里的第 index 个方法。"""
    table = C.cast(C.cast(obj, C.POINTER(_P))[0], C.POINTER(_P))
    return C.WINFUNCTYPE(res, _P, *types)(table[index])


class _BufferDesc(C.Structure):
    _fields_ = [(n, C.c_uint) for n in ('size', 'usage', 'bind', 'cpu', 'misc', 'stride')]


class _Mapped(C.Structure):
    _fields_ = [('data', _P), ('row', C.c_uint), ('depth', C.c_uint)]


class _Box(C.Structure):
    _fields_ = [(n, C.c_uint) for n in ('left', 'top', 'front', 'right', 'bottom', 'back')]


class _AdapterDesc(C.Structure):
    _fields_ = [('name', C.c_wchar * 128), ('vendor', C.c_uint), ('device', C.c_uint), ('subsys', C.c_uint), ('rev', C.c_uint),
                ('video', C.c_size_t), ('system', C.c_size_t), ('shared', C.c_size_t), ('luid', C.c_int64)]


class _Gpu:
    def __init__(self):
        hr, u, pp = C.c_long, C.c_uint, C.POINTER(_P)
        self.dev, self.ctx, level = _P(), _P(), u()
        d3d = C.WinDLL('d3d11')
        # 硬件设备、功能级别 11_0、SDK 版本 7
        self._ok(d3d.D3D11CreateDevice(None, 1, None, 0, (u * 1)(0xb000), 1, 7, C.byref(self.dev), C.byref(level), C.byref(self.ctx)), '打开显卡')
        self.name = self._adapter()
        self._shaders = [self._shader(b) for b in _blobs()]
        self._in = self._buffer(CAP * 4, 0x8, 0, 0, 0x40, 4)
        self._out = self._buffer(CAP, 0x80, 0, 0, 0x40, 16)
        self._err = self._buffer(CAP // 4, 0x80, 0, 0, 0x40, 4)
        self._read = self._buffer(CAP, 0, 3, 0x20000, 0, 0)
        self._const = self._buffer(16, 0x4, 0, 0, 0, 0)
        self._views = (_P(), _P(), _P())
        self._ok(_call(self.dev, 7, hr, _P, _P, pp)(self.dev, self._in, None, C.byref(self._views[0])), '建视图')
        for buf, view in ((self._out, self._views[1]), (self._err, self._views[2])):
            self._ok(_call(self.dev, 8, hr, _P, _P, pp)(self.dev, buf, None, C.byref(view)), '建视图')

    @staticmethod
    def _ok(hr, what):
        if hr < 0:
            raise OSError(f'{what}失败（0x{hr & 0xffffffff:08x}）')

    def _adapter(self):
        class Guid(C.Structure):
            _fields_ = [('a', C.c_uint), ('b', C.c_ushort), ('c', C.c_ushort), ('d', C.c_ubyte * 8)]
        iid = Guid(0x54ec77fa, 0x1377, 0x44e6, (C.c_ubyte * 8)(0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c))      # IDXGIDevice
        dxgi, ad, desc = _P(), _P(), _AdapterDesc()
        self._ok(_call(self.dev, 0, C.c_long, C.POINTER(Guid), C.POINTER(_P))(self.dev, C.byref(iid), C.byref(dxgi)), '查显卡')
        self._ok(_call(dxgi, 7, C.c_long, C.POINTER(_P))(dxgi, C.byref(ad)), '查显卡')
        self._ok(_call(ad, 8, C.c_long, C.POINTER(_AdapterDesc))(ad, C.byref(desc)), '查显卡')
        for o in (ad, dxgi):
            _call(o, 2, C.c_ulong)(o)
        if desc.vendor == 0x1414:
            raise OSError('只有软件模拟的显卡')
        return desc.name

    def _shader(self, code):
        cs = _P()
        self._ok(_call(self.dev, 18, C.c_long, C.c_char_p, C.c_size_t, _P, C.POINTER(_P))(self.dev, code, len(code), None, C.byref(cs)), '载入着色器')
        return cs

    def _buffer(self, size, bind, usage, cpu, misc, stride):
        b = _P()
        self._ok(_call(self.dev, 3, C.c_long, C.POINTER(_BufferDesc), _P, C.POINTER(_P))(
            self.dev, C.byref(_BufferDesc(size, usage, bind, cpu, misc, stride)), None, C.byref(b)), '申请显存')
        return b

    def run(self, raw, w, h):
        """RGBA（自上而下，宽高是 4 的倍数，不超过 CAP 像素）→ BC7。"""
        ctx, u, pp = self.ctx, C.c_uint, C.POINTER(_P)
        update = _call(ctx, 48, None, _P, u, _P, _P, u, u)
        update(ctx, self._in, 0, C.byref(_Box(0, 0, 0, len(raw), 1, 1)), C.cast(C.c_char_p(raw), _P), 0, 0)
        const = struct.pack('<4I', w, h, 0, 0)
        update(ctx, self._const, 0, None, C.cast(C.c_char_p(const), _P), 0, 0)
        _call(ctx, 67, None, u, u, pp)(ctx, 0, 1, C.byref(self._views[0]))
        _call(ctx, 68, None, u, u, pp, _P)(ctx, 0, 2, (_P * 2)(*self._views[1:]), None)
        _call(ctx, 71, None, u, u, pp)(ctx, 0, 1, C.byref(self._const))
        groups = (w * h // 16 + 63) // 64
        for cs in self._shaders:
            _call(ctx, 69, None, _P, _P, u)(ctx, cs, None, 0)
            _call(ctx, 41, None, u, u, u)(ctx, groups, 1, 1)
        _call(ctx, 47, None, _P, _P)(ctx, self._read, self._out)
        m = _Mapped()
        self._ok(_call(ctx, 14, C.c_long, _P, u, u, u, C.POINTER(_Mapped))(ctx, self._read, 0, 1, 0, C.byref(m)), '读回结果')
        try:
            return C.string_at(m.data, w * h)
        finally:
            _call(ctx, 15, None, _P, u)(ctx, self._read, 0)


def _blobs():
    import base64
    import lzma
    from ._bc7shader import DATA
    data, pos, out = lzma.decompress(base64.b85decode(DATA)), 0, []
    while pos < len(data):
        n = int.from_bytes(data[pos:pos + 4], 'little')
        out.append(data[pos + 4:pos + 4 + n])
        pos += 4 + n
    return out


def _probe(gpu):
    """编码一张小图再解开核对（个别驱动算得不对），再量一次速度。"""
    import numpy as np
    import texture2ddecoder
    y, x = np.mgrid[0:256, 0:256]
    a = np.stack([x, y, (x + y) // 2, np.where(x + y < 256, 255, np.where(x > 200, 0, 128 + y // 2))], -1).astype(np.uint8)
    a[64:128, 64:128, :3] = np.where(((x // 2 + y // 3) % 2)[64:128, 64:128, None], (230, 40, 20), (10, 90, 200))        # 一块里两种颜色
    enc = gpu.run(a.tobytes(), 256, 256)
    got = np.frombuffer(texture2ddecoder.decode_bc7(enc, 256, 256), np.uint8).reshape(256, 256, 4)[..., [2, 1, 0, 3]]
    worst = float(((got.astype(float) - a) ** 2).reshape(64, 4, 64, 4, 4).mean((1, 3, 4)).max()) ** 0.5
    if worst > 40 or float(np.abs(got.astype(int) - a).mean()) > 3:
        raise OSError(f'显卡编码结果不对（误差 {worst:.0f}）')
    tile = np.tile(a, (8, 4, 1)).tobytes()          # 1024×2048
    t = time.perf_counter()
    gpu.run(tile, 1024, 2048)
    speed = 1024 * 2048 / (time.perf_counter() - t)
    if speed < SLOW:
        raise OSError(f'显卡编码太慢（每秒 {speed / 1e6:.0f} 百万像素）')


def _get():
    global _gpu
    if _gpu is None:
        if os.name != 'nt' or sys.maxsize < 2 ** 32 or os.environ.get('SVWB_NO_GPU') == '1':
            _gpu = False
        else:
            try:
                g = _Gpu()
                _probe(g)
                _gpu = g
            except Exception as ex:
                _gpu = False
                print(f'[贴图编码] 不用显卡：{ex}', flush=True)
    return _gpu


def available():
    """这台电脑能不能用显卡编码（第一次问会打开显卡，约 0.2 秒）。返回显卡名字或 ''。"""
    with _lock:
        g = _get()
        return g.name if g else ''


def encode(img):
    """RGBA 图（PIL）→ BC7（Unity 的行序，自下而上）；不适合或不能用显卡时返回 None。"""
    global _gpu
    w, h = img.size
    if w % 4 or h % 4 or w * h < MIN_PIXELS or w * 4 > CAP:
        return None
    if img.mode != 'RGBA':
        img = img.convert('RGBA')
    step = CAP // w // 4 * 4
    out = []
    with _lock:                         # 一个显卡上下文同一时间只能一个线程用
        gpu = _get()
        if not gpu:
            return None
        try:
            for y in range(0, h, step):
                n = min(step, h - y)
                part = img if n == h else img.crop((0, h - y - n, w, h - y))
                strip = part.tobytes('raw', 'RGBA', 0, -1)
                out.append(gpu.run(strip, w, n))
        except Exception as ex:         # 驱动更新、显存不够、显卡被重置：整张改用处理器重做
            _gpu = False
            errlog.note('显卡编码')
            print(f'[贴图编码] 显卡中途出错，改用处理器：{ex}', flush=True)
            return None
    return b''.join(out)
