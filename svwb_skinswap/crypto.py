"""Per-file XOR obfuscation used by the game's asset cache (first 256 bytes are left plain)."""
import struct

BASE_KEY = bytes.fromhex("532B4631E4A7B9473E7CFB")

try:
    import numpy as _np
except ImportError:        # 没有 numpy 时用大整数异或
    _np = None


def _keystream(e: int) -> bytes:
    k = struct.pack('<q', e)
    return bytes(b ^ k[j] for b in BASE_KEY for j in range(8))


def xor_file(data: bytes, e: int) -> bytes:
    """Encrypt/decrypt (symmetric)."""
    if not e or len(data) <= 256:
        return bytes(data)
    ks = _keystream(e)
    n = len(ks)
    body = memoryview(data)[256:]
    # vectorised XOR via int.from_bytes on a repeated keystream (start phase = 256 % n)
    phase = 256 % n
    rep = (ks[phase:] + ks[:phase])
    if _np is not None:
        # numpy 按字节异或，比大整数快约 5 倍（2026-12-09 测时：一次替换要加解密 450 个文件）
        a = _np.frombuffer(body, dtype=_np.uint8)
        return bytes(data[:256]) + (a ^ _np.resize(_np.frombuffer(rep, dtype=_np.uint8), a.size)).tobytes()
    full = (rep * (len(body) // n + 1))[:len(body)]
    x = int.from_bytes(body, 'little') ^ int.from_bytes(full, 'little')
    return bytes(data[:256]) + x.to_bytes(len(body), 'little')


def checksum(data: bytes) -> int:
    """meta.a.c column: signed xxh64 of the stored (encrypted) file."""
    try:
        import xxhash      # 电脑版：C 实现，快
        v = xxhash.xxh64_intdigest(data)
    except ImportError:
        # 手机版（Chaquopy）没有 xxhash 这个库：换皮语音包伪造校验值后要用它复核，原来直接报
        # 「No module named 'xxhash'」、语音包替换失败（2026-12-05 用户手机截图）。改用 xxforge 里的纯 Python XXH64
        from .xxforge import xxh64
        v = xxh64(bytes(data))
    return v - (1 << 64) if v >= (1 << 63) else v
