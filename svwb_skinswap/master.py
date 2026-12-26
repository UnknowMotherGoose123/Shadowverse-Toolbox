"""MasterMemory (Cysharp) container used for Master/mastermemory.bytes."""
import struct
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import lz4.block
import msgpack


def _ext_hook(code, data):
    if code == 99:  # MessagePack-CSharp Lz4Block
        u = msgpack.Unpacker()
        u.feed(data)
        n = u.unpack()
        off = u.tell()
        return msgpack.unpackb(lz4.block.decompress(data[off:], uncompressed_size=n),
                               raw=False, strict_map_key=False, ext_hook=_ext_hook)
    return msgpack.ExtType(code, data)


def _lz4block(raw, high=False) -> bytes:
    if high:
        comp = lz4.block.compress(raw, store_size=False, mode='high_compression', compression=12)
    else:
        comp = lz4.block.compress(raw, store_size=False)
    payload = b'\xd2' + struct.pack('>i', len(raw)) + comp
    return b'\xc9' + struct.pack('>I', len(payload)) + b'\x63' + payload


# 同一轮方案切换常常只改一张表，完全相同的表不必再做 LZ4 高压缩。
# 键和值都是不可变字节。限制总字节数和条数，压缩期间不持锁。
_BLOCK_LIMIT = 24 << 20
_blocks = OrderedDict()
_block_lock = threading.Lock()


def _packed_block(raw, high):
    if not high or len(raw) < 4096 or len(raw) >= _BLOCK_LIMIT:
        return _lz4block(raw, high)
    with _block_lock:
        if raw in _blocks:
            _blocks.move_to_end(raw)
            return _blocks[raw]
    data = _lz4block(raw, high)
    if len(raw) + len(data) <= _BLOCK_LIMIT:
        with _block_lock:
            _blocks[raw] = data
            used = sum(len(k) + len(v) for k, v in _blocks.items())
            while used > _BLOCK_LIMIT or len(_blocks) > 32:
                k, v = _blocks.popitem(last=False)
                used -= len(k) + len(v)
    return data


def _lsm_is_short(rows):
    """国际服的 LeaderSkinMaster 少一列：国服 [ID, 排序号, 名字, 职业, 职业, 1, SkinType, 0, bool, BaseSkinId, 卡牌ID]，
    国际服 [ID, 名字, 职业, 职业, 1, SkinType, 0, bool, BaseSkinId, 卡牌ID]（没有排序号）。"""
    return bool(rows) and all(isinstance(r, list) and len(r) == 10 and isinstance(r[1], str) for r in rows)


# 列和国服不一样的表：读出来时补成国服的列位置（代码里统一按国服下标用），写回时去掉补的列。
# 2026-12-06 发现：原来国际服按国服下标读 SkinType/BaseSkinId，全部错一位——豪华/专属边框皮肤 34 个只认出 1 个，
# 一代边框名单是空的，改主数据时还会把「卡牌 ID」那列当成 BaseSkinId 写。
_SHORT_TABLES = {'LeaderSkinMaster': (_lsm_is_short, 1)}


class MasterMemory:
    def __init__(self, data: bytes):
        self.data = data
        up = msgpack.Unpacker(raw=False, strict_map_key=False)
        up.feed(data)
        self.header = up.unpack()          # {table: [offset, length]} (ordered)
        self.base = up.tell()
        self.replaced = {}                 # 改过的表：(打包好的内容, 要不要高压缩)，build 时压缩成字节
        self.changed = {}                  # set_table 改过的表（未压缩的快照），后续读取不受调用方原地修改影响

    def raw_table(self, name):
        off, ln = self.header[name]
        return self.data[self.base + off:self.base + off + ln]

    def table(self, name):
        """读表。被 set_table 改过的表返回改过的内容（深拷贝），这样几步改写可以接力改同一张表，
        不会后一步从原始数据重读、把前一步的改动覆盖掉（例如卡牌风格和卡面异画都改 CardMaster）。"""
        if name in self.changed:
            return msgpack.unpackb(self.changed[name], raw=False, strict_map_key=False)
        return self.original_table(name)

    def original_table(self, name):
        """原始数据里的表（不管之前有没有 set_table 改过）。"""
        rows = msgpack.unpackb(self.raw_table(name), raw=False, strict_map_key=False, ext_hook=_ext_hook)
        spec = _SHORT_TABLES.get(name)
        if spec and spec[0](rows):
            self.short = getattr(self, 'short', set()) | {name}
            at = spec[1]
            rows = [r[:at] + [i] + r[at:] for i, r in enumerate(rows)]   # 补的列放表里的顺序（当排序号用）
        return rows

    def set_table(self, name, rows, high=False):
        out = rows
        if name in _SHORT_TABLES and name in self.header and name not in getattr(self, 'short', ()):
            self.original_table(name)          # 没读过原表时先判断一次是不是少列的版本
        if name in getattr(self, 'short', ()):
            at = _SHORT_TABLES[name][1]
            out = [r[:at] + r[at + 1:] for r in rows]
        # 内容当场打包定下来；压缩留到 build：一张表常被几步接力改，每步都压一遍只有最后一遍有用
        packed = msgpack.packb(out, use_bin_type=True)
        self.replaced[name] = (packed, high)
        self.changed[name] = packed if out is rows else msgpack.packb(rows, use_bin_type=True)

    def build(self) -> bytes:
        names = list(self.header.keys())
        order = sorted(names, key=lambda n: self.header[n][0])
        todo = [n for n in order if isinstance(self.replaced.get(n), tuple)]
        if len(todo) > 1:                  # 压缩不占 Python 锁，几张表同时压
            with ThreadPoolExecutor(min(4, len(todo))) as ex:
                self.replaced.update(zip(todo, ex.map(lambda n: _packed_block(*self.replaced[n]), todo)))
        elif todo:
            self.replaced[todo[0]] = _packed_block(*self.replaced[todo[0]])
        blobs, pos, newhdr = [], 0, {}
        for n in order:
            b = self.replaced.get(n) or self.raw_table(n)
            newhdr[n] = (pos, len(b))
            blobs.append(b)
            pos += len(b)
        h = bytearray()
        cnt = len(names)
        h += (bytes([0x80 | cnt]) if cnt < 16 else b'\xde' + struct.pack('>H', cnt))
        for n in names:
            h += msgpack.packb(n)
            o, l = newhdr[n]
            h += b'\x92\xd2' + struct.pack('>i', o) + b'\xd2' + struct.pack('>i', l)
        return bytes(h) + b''.join(blobs)
