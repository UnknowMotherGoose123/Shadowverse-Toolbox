"""影之诗WB 120 帧补丁的核心逻辑（不依赖第三方库）。换皮工具的「120 帧」开关和独立的帧率工具（svwb_fps）共用。

游戏逻辑代码（Application / View 等）是 HybridCLR 热更新程序集，每次启动从
  <游戏目录>/<xxx_Data>/StreamingAssets/Hotfix/Release/<名字>.bytes
读取（文件前 10 字节异或 0x5A），加载时没有校验。原版帧率只有两档：
  Application: OptionDefine.GetNumeric(index) -> index == 1 ? 30 : 60
  View: OtherMenuSettingQuality / OtherMenuSettingSound 的 _framerateList = {"60", "30"}
补丁把两档改成 120 / 60：
  - GetNumeric 里 30 -> 60、60 -> 120（原地改 2 个字节）
  - 两个设置菜单的文字 "60" -> "120"、"30" -> "60"。View 里原本没有 "120" 这个字符串，
    所以把整块元数据复制到最后一个节末尾，在 #US 堆最后追加 "120"，再让 CLI 头指向新位置。
恢复原版：优先用备份；没有备份时把上面的改动反着改回去。

手机版降发热（2026-11-30，有人反馈开 120 帧后手机很快发烫）：网易的画质管理器
NetEase.GameMain.QualitySettingManager.SetScreenResolution 按游戏设置里的「相机分辨率」设渲染分辨率：
50% → 596、70% → 715、80% → 894、100% → IsActiveUltraResolution() ? 0（手机原生分辨率）: 894。
IsActiveUltraResolution 写死返回 true，所以 100% 档在 2K 屏旗舰机上是按原生分辨率画，再乘 120 帧，GPU 负担翻好几倍。
手机版开 120 帧时把它改成返回 false（1 个字节 17 2A → 16 2A）：100% 档封顶 894（和 80% 档一样），
帧率仍是全程 120。关掉 120 帧时一起改回。电脑版不改（电脑版不走这套手机分辨率逻辑）。
"""
import contextlib
import ctypes
import hashlib
import json
import os
import re
import struct
import time
from . import errlog

try:
    from . import gamefs        # 游戏目录的读写（手机版走 Shizuku）
    from .contentmemo import by_content
except ImportError:             # 被当成单独脚本加载时
    import gamefs
    from contentmemo import by_content

KEY = 0x5A
NKEY = 10
TARGETS = ('Application', 'View')
DATA_DIR = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SVWBSkinSwap', 'fps120')

GETNUM_ORIG = bytes.fromhex('02173303' '1f1e2a' '1f3c2a')     # index==1 ? 30 : 60
GETNUM_90 = bytes.fromhex('02173303' '1f3c2a' '1f5a2a')       # index==1 ? 60 : 90
GETNUM_NEW = bytes.fromhex('02173303' '1f3c2a' '1f782a')      # index==1 ? 60 : 120

MENUS = ('OtherMenuSettingQuality', 'OtherMenuSettingSound')

ULTRA = ('NetEase.GameMain', 'QualitySettingManager', 'IsActiveUltraResolution')
ULTRA_NATIVE = bytes.fromhex('172a')      # 原版：return true（100% 档用手机原生分辨率）
ULTRA_CAPPED = bytes.fromhex('162a')      # 改后：return false（100% 档封顶 894）

# 手机版降发热补充项（2026-12-31，全部原地改写、无损卡面文字清晰度、还原逐字节可逆）：
# - 3D 战场与乐园相机分辨率上限 100% → 70%（2D 卡面/文字仍保持 894p 满清晰度，3D 背景 GPU 着色减半）
# - 高端机 Spine 出场渲染贴图 2048 → 1024（显存带宽降 75%）
# - 关闭高帧率物理步进同步（ShouldSyncFixedDeltaTimeWithFrameRate 改 false，乐园物理不再翻倍到 90/120Hz）
CAM3D_APP_ORIG = bytes.fromhex('021f3c1f6428')      # Clamp(rate, 60, 100)
CAM3D_APP_COOL = bytes.fromhex('021f3c1f4628')      # Clamp(rate, 60, 70)
CAM3D_VIEW_ORIG = bytes.fromhex('1f321f6428')       # Clamp(_fieldCameraResolution, 50, 100)
CAM3D_VIEW_COOL = bytes.fromhex('1f321f4628')       # Clamp(_fieldCameraResolution, 50, 70)
SPINE_RT_ORIG = bytes.fromhex('20000800002a')       # ldc.i4 2048; ret
SPINE_RT_COOL = bytes.fromhex('20000400002a')       # ldc.i4 1024; ret
PHYS_SYNC_COOL = bytes.fromhex('160000000000')      # ldc.i4.0; nop*5


class PatchError(Exception):
    pass


def sha1(b):
    return hashlib.sha1(b).hexdigest()


def xor_head(b):
    b = bytearray(b)
    for i in range(min(NKEY, len(b))):
        b[i] ^= KEY
    return b


def align(v, a):
    return (v + a - 1) // a * a


# ------------------------------------------------------------------ 最小的 PE/.NET 元数据读取
class Image:
    """只读出补丁要用的部分：节表、CLI 头、元数据流、TypeDef/Field/MethodDef 三张表。"""

    def __init__(self, plain):
        try:
            self._load(plain)
        except (struct.error, IndexError, ValueError) as ex:       # 残缺的文件（复制到一半）：按认不出处理
            raise PatchError(f'文件不完整（{ex}）') from ex

    def _load(self, plain):
        self.raw = bytearray(plain)
        r = self.raw
        if r[:2] != b'MZ':
            raise PatchError('文件头不对（不是程序集）')
        pe = struct.unpack_from('<I', r, 0x3C)[0]
        if r[pe:pe + 4] != b'PE\0\0':
            raise PatchError('PE 头不对')
        nsec = struct.unpack_from('<H', r, pe + 6)[0]
        opt_size = struct.unpack_from('<H', r, pe + 20)[0]
        self.opt = pe + 24
        magic = struct.unpack_from('<H', r, self.opt)[0]
        dd = self.opt + (96 if magic == 0x10B else 112)
        self.sect_align, self.file_align = struct.unpack_from('<II', r, self.opt + 32)
        self.sections = []
        so = self.opt + opt_size
        for i in range(nsec):
            h = so + 40 * i
            vsz, va, rsz, rptr = struct.unpack_from('<IIII', r, h + 8)
            self.sections.append({'hdr': h, 'vsz': vsz, 'va': va, 'rsz': rsz, 'rptr': rptr})
        cli_rva = struct.unpack_from('<I', r, dd + 14 * 8)[0]
        if not cli_rva:
            raise PatchError('不是 .NET 程序集')
        self.cli = self.off(cli_rva)
        md_rva, self.md_size = struct.unpack_from('<II', r, self.cli + 8)
        self.md = self.off(md_rva)
        self._streams()
        self._tables()

    def off(self, rva):
        for s in self.sections:
            if s['va'] <= rva < s['va'] + max(s['vsz'], s['rsz']):
                return s['rptr'] + rva - s['va']
        raise PatchError('RVA %x 不在任何节里' % rva)

    def _streams(self):
        r, md = self.raw, self.md
        if r[md:md + 4] != b'BSJB':
            raise PatchError('元数据签名不对')
        vlen = struct.unpack_from('<I', r, md + 12)[0]
        p = md + 16 + vlen + 2
        n = struct.unpack_from('<H', r, p)[0]
        p += 2
        self.streams = {}
        for _ in range(n):
            o, size = struct.unpack_from('<II', r, p)
            e = r.index(b'\0', p + 8)
            name = r[p + 8:e].decode()
            self.streams[name] = {'hdr': p, 'off': o, 'size': size}
            p = align(e + 1, 4)
        for k in ('#~', '#Strings', '#US'):
            if k not in self.streams:
                raise PatchError('缺少元数据流 ' + k)

    def string(self, idx):
        base = self.md + self.streams['#Strings']['off']
        e = self.raw.index(b'\0', base + idx)
        return self.raw[base + idx:e].decode('utf-8', 'replace')

    def _tables(self):
        r = self.raw
        t = self.md + self.streams['#~']['off']
        heap = r[t + 6]
        valid = struct.unpack_from('<Q', r, t + 8)[0]
        rows = [0] * 64
        p = t + 24
        for i in range(64):
            if valid >> i & 1:
                rows[i] = struct.unpack_from('<I', r, p)[0]
                p += 4
        if heap & 0x40:      # 额外数据（极少见）
            p += 4
        self.rows = rows
        sidx = 4 if heap & 1 else 2
        gidx = 4 if heap & 2 else 2
        bidx = 4 if heap & 4 else 2

        def simple(tb):
            return 2 if rows[tb] < 0x10000 else 4

        def coded(bits, tbs):
            return 2 if max(rows[x] for x in tbs) < (1 << (16 - bits)) else 4
        res_scope = coded(2, (0x00, 0x1A, 0x23, 0x01))
        tdor = coded(2, (0x02, 0x01, 0x1B))
        sizes = {
            0x00: 2 + sidx + 3 * gidx,                       # Module
            0x01: res_scope + 2 * sidx,                      # TypeRef
            0x02: 4 + 2 * sidx + tdor + simple(0x04) + simple(0x06),   # TypeDef
            0x03: simple(0x04),                              # FieldPtr
            0x04: 2 + sidx + bidx,                           # Field
            0x05: simple(0x06),                              # MethodPtr
            0x06: 4 + 2 + 2 + sidx + bidx + simple(0x08),    # MethodDef
        }
        if rows[0x03] or rows[0x05]:
            raise PatchError('元数据是未优化格式，不支持')
        start = {}
        for tb in range(7):
            start[tb] = p
            p += rows[tb] * sizes[tb]

        def rd(pos, n):
            return struct.unpack_from('<H' if n == 2 else '<I', r, pos)[0]
        self.types = []
        for i in range(rows[0x02]):
            q = start[0x02] + i * sizes[0x02] + 4
            name = rd(q, sidx); q += sidx
            ns = rd(q, sidx); q += sidx + tdor
            fl = rd(q, simple(0x04)); q += simple(0x04)
            ml = rd(q, simple(0x06))
            self.types.append((self.string(ns), self.string(name), fl, ml))
        self.method_rows = (start[0x06], sizes[0x06], sidx)
        self.field_rows = (start[0x04], sizes[0x04], sidx)

    def _type_index(self, ns, name):
        for i, (tns, tn, _, _) in enumerate(self.types):
            if tns == ns and tn == name:
                return i
        return None

    def _range(self, ti, col, total):
        lo = self.types[ti][col]
        hi = self.types[ti + 1][col] if ti + 1 < len(self.types) else total + 1
        return range(lo, hi)

    def method_rva(self, ns, tname, mname):
        ti = self._type_index(ns, tname)
        if ti is None:
            return []
        base, size, sidx = self.method_rows
        out = []
        for mi in self._range(ti, 3, self.rows[0x06]):
            q = base + (mi - 1) * size
            nm = struct.unpack_from('<H' if sidx == 2 else '<I', self.raw, q + 8)[0]
            if self.string(nm) == mname:
                out.append(struct.unpack_from('<I', self.raw, q)[0])
        return out

    def method_token(self, ns, tname, mname):
        ti = self._type_index(ns, tname)
        if ti is None:
            return None
        base, size, sidx = self.method_rows
        hits = []
        for mi in self._range(ti, 3, self.rows[0x06]):
            q = base + (mi - 1) * size
            nm = struct.unpack_from('<H' if sidx == 2 else '<I', self.raw, q + 8)[0]
            if self.string(nm) == mname:
                hits.append(0x06000000 | mi)
        return hits[0] if len(hits) == 1 else None

    def field_token(self, ns, tname, fname):
        ti = self._type_index(ns, tname)
        if ti is None:
            return None
        base, size, sidx = self.field_rows
        for fi in self._range(ti, 2, self.rows[0x04]):
            q = base + (fi - 1) * size
            nm = struct.unpack_from('<H' if sidx == 2 else '<I', self.raw, q + 2)[0]
            if self.string(nm) == fname:
                return 0x04000000 | fi
        return None

    def code(self, rva):
        """方法体 IL 的 (文件偏移, 长度)。"""
        o = self.off(rva)
        h = self.raw[o]
        if h & 3 == 2:
            return o + 1, h >> 2
        if h & 3 != 3:
            raise PatchError('方法头格式不认识')
        hs = (struct.unpack_from('<H', self.raw, o)[0] >> 12) * 4
        return o + hs, struct.unpack_from('<I', self.raw, o + 4)[0]

    def method_code(self, ns, tname, mname):
        rvas = self.method_rva(ns, tname, mname)
        if len(rvas) != 1 or not rvas[0]:
            raise PatchError(f'找不到 {tname}.{mname}')
        return self.code(rvas[0])

    # #US 堆
    def _us(self):
        s = self.streams['#US']
        return self.md + s['off'], s['size']

    def user_string(self, tok):
        base, size = self._us()
        p = tok & 0xFFFFFF
        if not 0 < p < size:
            return None
        n, h = _blob_len(self.raw, base + p)
        return bytes(self.raw[base + p + h:base + p + h + n - 1]).decode('utf-16-le', 'replace') if n else ''

    def find_us(self, text):
        base, size = self._us()
        r = self.raw
        p = 1
        while p < size:
            n, h = _blob_len(r, base + p)
            if n and n - 1 == len(text) * 2 and bytes(r[base + p + h:base + p + h + n - 1]).decode('utf-16-le', 'replace') == text:
                return 0x70000000 | p
            p += h + n if n else 1
        return None


def _blob_len(r, p):
    b0 = r[p]
    if b0 & 0x80 == 0:
        return b0, 1
    if b0 & 0xC0 == 0x80:
        return ((b0 & 0x3F) << 8) | r[p + 1], 2
    return struct.unpack_from('>I', r, p)[0] & 0x1FFFFFFF, 4


def _us_entry(text):
    b = text.encode('utf-16-le')
    if len(b) + 1 >= 0x80:
        raise PatchError('字符串太长')
    special = any(ord(c) > 0x7E or 0x01 <= ord(c) <= 0x08 or 0x0E <= ord(c) <= 0x1F or c in "'-" for c in text)
    return bytes([len(b) + 1]) + b + bytes([1 if special else 0])


def append_user_string(img, text):
    """把元数据整块搬到最后一个节的末尾，在 #US 堆最后追加 text。返回 (新 Image, 新 token)。"""
    r = img.raw
    md = bytearray(r[img.md:img.md + img.md_size])
    us = img.streams['#US']
    if us['size'] % 4:
        raise PatchError('#US 堆大小没有对齐')
    entry = _us_entry(text)
    entry += b'\0' * (align(len(entry), 4) - len(entry))
    ins = us['off'] + us['size']
    new_md = md[:ins] + entry + md[ins:]
    for s in img.streams.values():
        h = s['hdr'] - img.md
        if s is us:
            struct.pack_into('<I', new_md, h + 4, s['size'] + len(entry))
        elif s['off'] >= ins:
            struct.pack_into('<I', new_md, h, s['off'] + len(entry))
    tok = 0x70000000 | us['size']

    last = img.sections[-1]
    pe_end = last['rptr'] + last['rsz']
    if pe_end > len(r) or len(r) - pe_end > 4096:
        raise PatchError('文件结构不认识')
    # 下载来的热更新文件末尾带一段构建戳（NT_BUILD_STAMP:…），原样挪到新文件末尾
    trailer = bytes(r[pe_end:])
    start = align(last['vsz'], 16)
    if start > last['rsz']:
        raise PatchError('最后一个节格式不认识')
    vsz = start + len(new_md)
    rsz = align(vsz, img.file_align)
    out = bytearray(r[:last['rptr'] + start]) + new_md
    out += b'\0' * (last['rptr'] + rsz - len(out))
    out += trailer
    struct.pack_into('<I', out, last['hdr'] + 8, vsz)            # VirtualSize
    struct.pack_into('<I', out, last['hdr'] + 16, rsz)           # SizeOfRawData
    struct.pack_into('<I', out, img.opt + 56, align(last['va'] + vsz, img.sect_align))   # SizeOfImage
    struct.pack_into('<II', out, img.cli + 8, last['va'] + start, len(new_md))
    return Image(out), tok


# ------------------------------------------------------------------ 两个文件的补丁
def _menu_sites(img, tok_a, tok_b):
    """两个菜单里 `_framerateList = { A, B }` 的两个 ldstr token 位置；没找到返回 None。"""
    if not tok_a or not tok_b:
        return None
    sites = []
    for tname in MENUS:
        o, n = img.method_code('Wizard2.View', tname, '.ctor')
        fld = img.field_token('Wizard2.View', tname, '_framerateList')
        if not fld:
            raise PatchError(f'找不到 {tname}._framerateList')
        code = bytes(img.raw[o:o + n])
        pat = (b'\x72' + struct.pack('<I', tok_a) + b'\xa2\x25\x17\x72' + struct.pack('<I', tok_b)
               + b'\xa2\x7d' + struct.pack('<I', fld))
        k = code.find(pat)
        if k < 0 or code.find(pat, k + 1) >= 0:
            return None
        sites.append((o + k + 1, o + k + 9))
    return sites


@by_content()
def state_of(name, plain):
    """'120' / '90' / '60'（原版）/ 抛 PatchError（认不出来，游戏可能改了这部分逻辑）。"""
    img = Image(plain)
    if name == 'Application':
        o, n = img.method_code('Wizard2.Application', 'OptionDefine', 'GetNumeric')
        code = bytes(img.raw[o:o + n])
        if code == GETNUM_NEW:
            return '120'
        if code == GETNUM_90:
            return '90'
        if code == GETNUM_ORIG:
            return '60'
        raise PatchError('Application：帧率代码和预期不一样（%s）' % code.hex())
    t60, t30, t90, t120 = img.find_us('60'), img.find_us('30'), img.find_us('90'), img.find_us('120')
    if _menu_sites(img, t120, t60):
        return '120'
    if _menu_sites(img, t90, t60):
        return '90'
    if _menu_sites(img, t60, t30):
        return '60'
    raise PatchError('View：帧率菜单和预期不一样')


def to_fps(name, plain, target=120):
    """改到 90 帧或 120 帧（从原版 60 帧、或 90↔120 互切都可以）。"""
    target = 90 if int(target) == 90 else 120
    img = Image(plain)
    if name == 'Application':
        o, n = img.method_code('Wizard2.Application', 'OptionDefine', 'GetNumeric')
        if bytes(img.raw[o:o + n]) not in (GETNUM_ORIG, GETNUM_90, GETNUM_NEW):
            raise PatchError('Application：帧率代码和预期不一样')
        img.raw[o:o + n] = GETNUM_90 if target == 90 else GETNUM_NEW
        return bytes(img.raw)
    t60, t30, t90, t120 = img.find_us('60'), img.find_us('30'), img.find_us('90'), img.find_us('120')
    cur = next(((a, b) for a, b in ((t60, t30), (t90, t60), (t120, t60)) if _menu_sites(img, a, b)), None)
    if not cur:
        raise PatchError('View：帧率菜单和预期不一样')
    t_new = img.find_us(str(target))
    if not t_new:
        img, t_new = append_user_string(img, str(target))
    for a, b in _menu_sites(img, *cur):
        struct.pack_into('<I', img.raw, a, t_new)
        struct.pack_into('<I', img.raw, b, t60)
    return bytes(img.raw)


def to_120(name, plain):
    return to_fps(name, plain, 120)


def to_60(name, plain):
    """没有备份时用：把补丁反着改回去（View 搬过的元数据留着，不影响）。"""
    img = Image(plain)
    if name == 'Application':
        o, n = img.method_code('Wizard2.Application', 'OptionDefine', 'GetNumeric')
        if bytes(img.raw[o:o + n]) not in (GETNUM_NEW, GETNUM_90):
            raise PatchError('Application：不是高帧率补丁后的样子')
        img.raw[o:o + n] = GETNUM_ORIG
        return bytes(img.raw)
    t60, t30, t90, t120 = img.find_us('60'), img.find_us('30'), img.find_us('90'), img.find_us('120')
    sites = _menu_sites(img, t120, t60) or _menu_sites(img, t90, t60)
    if not sites or not t30:
        raise PatchError('View：不是高帧率补丁后的样子')
    for a, b in sites:
        struct.pack_into('<I', img.raw, a, t60)
        struct.pack_into('<I', img.raw, b, t30)
    return bytes(img.raw)


def ultra_state(plain):
    """手机分辨率上限：'native'（原版，100% 档用原生分辨率）/ 'capped'（已封顶）/ None（认不出）。"""
    try:
        img = Image(plain)
        o, n = img.method_code(*ULTRA)
    except PatchError:
        return None
    code = bytes(img.raw[o:o + n])
    return 'native' if code == ULTRA_NATIVE else 'capped' if code == ULTRA_CAPPED else None


def set_ultra(plain, capped):
    """把 IsActiveUltraResolution 改成封顶 / 原版；认不出就原样返回。"""
    st = ultra_state(plain)
    if st is None or st == ('capped' if capped else 'native'):
        return bytes(plain)
    img = Image(plain)
    o, n = img.method_code(*ULTRA)
    img.raw[o:o + n] = ULTRA_CAPPED if capped else ULTRA_NATIVE
    return bytes(img.raw)


def _find_unique_pair(code, orig, cool):
    """在一段 IL 里唯一匹配 orig 或 cool 的偏移，找不到或重名返回 None。"""
    hits = []
    for pat in (orig, cool):
        k = code.find(pat)
        if k >= 0:
            if code.find(pat, k + 1) >= 0:
                return None
            hits.append(k)
    return hits[0] if len(hits) == 1 else None


def _phone_cool_sites(name, img):
    """手机降发热的原地补丁点：[(键名, 文件偏移, 原版字节, 降温字节)]；认不出的项跳过。"""
    sites = []
    if name == 'Application':
        try:
            o, n = img.method_code(*ULTRA)
            if bytes(img.raw[o:o + n]) in (ULTRA_NATIVE, ULTRA_CAPPED):
                sites.append(('ultra', o, ULTRA_NATIVE, ULTRA_CAPPED))
        except PatchError:
            pass
        try:
            o, n = img.method_code('Wizard2.Application', 'GraphicsUtil', 'SetMetaverse3dResulutionRate')
            k = _find_unique_pair(bytes(img.raw[o:o + n]), CAM3D_APP_ORIG, CAM3D_APP_COOL)
            if k is not None:
                sites.append(('cam3d_app', o + k, CAM3D_APP_ORIG, CAM3D_APP_COOL))
        except PatchError:
            pass
        tgt_tok = img.method_token('Wizard2.Application', 'Wizard2SceneManager', 'GetTargetFrameRate')
        sync_tok = (img.method_token('', 'ISceneData', 'get_ShouldSyncFixedDeltaTimeWithFrameRate')
                    or img.method_token('', 'SceneData', 'get_ShouldSyncFixedDeltaTimeWithFrameRate'))
        if tgt_tok and sync_tok:
            pre = b'\x28' + struct.pack('<I', tgt_tok)
            orig = b'\x03\x6f' + struct.pack('<I', sync_tok)
            for rva in img.method_rva('Wizard2.Application', 'Wizard2SceneManager', 'ChangeFrameRate'):
                if not rva:
                    continue
                o, n = img.code(rva)
                code = bytes(img.raw[o:o + n])
                k = code.find(pre)
                if k >= 0 and k + 12 <= n and code[k + 11:k + 12] == b'\x28' and code[k + 5:k + 11] in (orig, PHYS_SYNC_COOL):
                    sites.append(('phys_sync', o + k + 5, orig, PHYS_SYNC_COOL))
                    break
        return sites
    try:
        o, n = img.method_code('Wizard2.View', 'BattleGraphicsQualitySwitcher', 'UpdateCameraResolution')
        k = _find_unique_pair(bytes(img.raw[o:o + n]), CAM3D_VIEW_ORIG, CAM3D_VIEW_COOL)
        if k is not None:
            sites.append(('cam3d_view', o + k, CAM3D_VIEW_ORIG, CAM3D_VIEW_COOL))
    except PatchError:
        pass
    try:
        o, n = img.method_code('Wizard2.View', 'SpineCardSummonEffectView', 'GetSpineRenderTextureSizeByDeviceLevel')
        code = bytes(img.raw[o:o + n])
        sw = code.find(b'\x45')
        if sw >= 0 and sw + 5 <= n:
            cnt = struct.unpack_from('<I', code, sw + 1)[0]
            pos = sw + 5 + cnt * 4
            if pos + 14 <= n and code[pos] == 0x2B and code[pos + 2:pos + 8] in (SPINE_RT_ORIG, SPINE_RT_COOL) \
                    and code[pos + 8:pos + 14] == SPINE_RT_COOL:
                sites.append(('spine_rt', o + pos + 2, SPINE_RT_ORIG, SPINE_RT_COOL))
    except PatchError:
        pass
    return sites


def phone_cool_state(name, plain):
    """手机降发热补丁状态：'cool'（已全部打上）/ 'orig'（有未打上的）/ None（认不出）。"""
    try:
        img = Image(plain)
    except PatchError:
        return None
    sites = _phone_cool_sites(name, img)
    if not sites:
        return None
    done = [bytes(img.raw[o:o + len(cool)]) == cool for _, o, _, cool in sites]
    return 'cool' if all(done) else 'orig'


def set_phone_cool(name, plain, on):
    """开启/关闭手机版无损降发热补丁（原地改写，认不出的项自动跳过）。"""
    try:
        img = Image(plain)
    except PatchError:
        return bytes(plain)
    changed = False
    for _, o, orig, cool in _phone_cool_sites(name, img):
        want = cool if on else orig
        if bytes(img.raw[o:o + len(want)]) != want:
            img.raw[o:o + len(want)] = want
            changed = True
    return bytes(img.raw) if changed else bytes(plain)


def _is_phone_copy(c):
    return 'apk_version' in c


# ------------------------------------------------------------------ 游戏目录与热更新副本
ANDROID_REL = os.path.join('Hotfix', 'Android', 'Release')


def is_android(game_dir):
    """手机版：game_dir 是 Android/data/com.netease.yzs/files，代码副本在它下面的 Hotfix/Android/Release。"""
    return bool(game_dir) and gamefs.FS.isfile(os.path.join(game_dir, ANDROID_REL, 'Application.bytes'))


def data_dir(game_dir):
    if is_android(game_dir):
        return game_dir
    if not game_dir or not os.path.isdir(game_dir):
        raise PatchError('游戏目录不存在')
    for name in sorted(os.listdir(game_dir)):
        p = os.path.join(game_dir, name)
        if name.endswith('_Data') and os.path.isfile(os.path.join(p, 'StreamingAssets', 'Hotfix', 'Release', 'Application.bytes')):
            return p
    raise PatchError('这个目录里找不到游戏的热更新文件（…_Data/StreamingAssets/Hotfix/Release）')


def hotfix_dir(game_dir):
    if is_android(game_dir):
        return os.path.join(game_dir, ANDROID_REL)
    return os.path.join(data_dir(game_dir), 'StreamingAssets', 'Hotfix', 'Release')


ANDROID_VER = 'version_android.txt'


def _android_pkg(game_dir):
    from . import phonedirs
    return phonedirs.pkg_of(game_dir)


APK_HOTFIX = 'assets/Hotfix/Release/'


# 手机版由 svapp 设置：查不到游戏安装包时改走 Shizuku（shell 身份）。
# SHELL_PKG_INFO(pkg) → 文件服务的只读诊断文本（含 dumpsys package 的 codePath=）；SHELL_OPEN(path) → 可 seek 的二进制文件。
SHELL_PKG_INFO = None
SHELL_OPEN = None
_shell_code_path = {}          # 包名 → 上次从 dumpsys 查到的安装目录
_shell_miss = {}               # 包名 → 上次查不到的时间
SHELL_MISS_TTL = 60.0


def _pm():
    from java import jclass
    return jclass('com.chaquo.python.Python').getPlatform().getApplication().getPackageManager()


def _apk_path_shell(pkg):
    """读不到别的应用信息时（旧版工具 App 的清单里没声明 B 站服包名，安卓 11 起查不到）：
    经 Shizuku 文件服务的 dumpsys package 拿安装目录（2026-12-17）。找不到返回 None。"""
    hit = _shell_code_path.get(pkg)
    if hit and _exists(hit):
        return hit
    if not SHELL_PKG_INFO or time.monotonic() - _shell_miss.get(pkg, -1e9) < SHELL_MISS_TTL:
        return None
    try:
        text = str(SHELL_PKG_INFO(pkg) or '')
    except Exception:
        text = ''
    _shell_miss[pkg] = time.monotonic()          # 查不到的 1 分钟内不再查（诊断要跑 dumpsys 和 logcat，好几秒）
    for line in text.splitlines():
        t = line.strip()
        if t.startswith('codePath='):
            code = t[len('codePath='):].strip().rstrip('/')
            # 只认这个包自己的目录（/data/app/~~xx/<包名>-yy 或老系统的 /data/app/<包名>-1）
            if re.search(r'/' + re.escape(pkg) + r'-[^/]*$', code):
                apk = code + '/base.apk'
                if _exists(apk):
                    _shell_code_path[pkg] = apk
                    _shell_miss.pop(pkg, None)
                    return apk
    return None


def _exists(path):
    try:
        if os.path.isfile(path):
            return True
    except OSError:
        pass
    try:
        return bool(gamefs.FS.isfile(path))
    except Exception:
        return False


def _apk_path(game_dir):
    """手机版：游戏安装包（base.apk）的路径，读不到返回 None。"""
    pkg = _android_pkg(game_dir)
    if not pkg:
        return None
    try:
        return str(_pm().getApplicationInfo(pkg, 0).sourceDir)
    except Exception:
        errlog.note()
    return _apk_path_shell(pkg)


def _open_apk(src):
    """打开游戏安装包（只读、可 seek）：App 自己读不了时走 Shizuku。"""
    try:
        return open(src, 'rb')
    except OSError:
        if not SHELL_OPEN:
            raise
        return SHELL_OPEN(src)


@contextlib.contextmanager
def _apk_zip(src):
    import zipfile
    fp = _open_apk(src)
    try:
        with zipfile.ZipFile(fp) as z:
            yield z
    finally:
        fp.close()


def apk_installed_ms(game_dir):
    """手机版：游戏安装包最近一次安装 / 更新的时间（毫秒），读不到返回 0。"""
    pkg = _android_pkg(game_dir)
    if not pkg:
        return 0
    try:
        t = int(_pm().getPackageInfo(pkg, 0).lastUpdateTime)
        if t > 0:
            return t
    except Exception:
        errlog.note()
    src = _apk_path(game_dir)
    if not src:
        return 0
    try:
        return int(os.stat(src).st_mtime * 1000)
    except OSError:
        pass
    try:
        k = gamefs.FS.stat_key(src)
        return int(k[0] // 1000000) if k else 0
    except Exception:
        return 0


def apk_hotfix_version(game_dir):
    """手机版：游戏安装包（APK）里自带的热更新代码版本（assets/Hotfix/Release/version_android.txt）。读不到返回 None。"""
    src = _apk_path(game_dir)
    if not src:
        return None
    try:
        with _apk_zip(src) as z:
            txt = z.read(APK_HOTFIX + ANDROID_VER).decode('utf-8-sig').strip()
        return tuple(int(x) for x in txt.split('.'))
    except Exception:
        return None


def is_phone_dir(game_dir):
    return bool(_android_pkg(game_dir))


# ------------------------------------------------------------------ 手机：游戏在线下载的热更新代码（2026-12-24）
# 游戏只在下载的那一刻把热更新代码从 dat 复制到 files/Hotfix，之后不再复制：那份代码要是被换成旧的，
# 删掉资源重新下载才回得来（游戏拿旧代码登录，卡在标题「正在加载」）。所以认代码新旧以资源索引里的校验值为准，
# 需要换代码时先用 dat 里的原件，没有才用安装包自带的。
# core.SkinSwapper 创建时放进来：{游戏目录: 弱引用的函数}，函数返回 {文件名: (dat 里的路径, 核对内容的函数)}，索引里没有返回 {}。
ONLINE_CODE = {}
PATCHED = ('Application.bytes', 'View.bytes', 'Presentation.bytes')      # 工具会打补丁的，不能拿来认新旧
_online_memo = {}


def _online_files(game_dir):
    ref = ONLINE_CODE.get(os.path.normpath(str(game_dir)))
    fn = ref() if ref else None
    try:
        return (fn() or {}) if fn else {}
    except Exception:
        errlog.note()
        return {}


def _online_ok(name, path, verify):
    """这个文件的内容是不是资源索引里记的那份（按修改时间和大小记住结果）。"""
    key = (name, os.path.normpath(path), gamefs.FS.stat_key(path))
    if key[2] is None:
        return False
    if key not in _online_memo:
        try:
            _online_memo[key] = bool(verify(gamefs.FS.read(path)))
        except OSError:
            return False
    return _online_memo[key]


def _online_version(files):
    """在线热更新的版本号；没下载、内容不对返回 ()。"""
    got = files.get(ANDROID_VER)
    if not got or not _online_ok(ANDROID_VER, *got):
        return ()
    return _version(os.path.dirname(got[0]), os.path.basename(got[0]))


def _online_same(files, c):
    """手机上的这份代码就是在线热更新的（打过补丁的那几个文件不看）。"""
    names = [n for n in files if n.endswith('.bytes') and n not in PATCHED]
    return bool(names) and all(_online_ok(n, os.path.join(c['path'], n), files[n][1]) for n in names)


def _online_source(game_dir, apk):
    """在线热更新比安装包新、而且完整地在 dat 里：返回 (版本号, {文件名: dat 里的路径})，否则 None。"""
    files = _online_files(game_dir)
    ver = _online_version(files)
    if not ver or (apk and ver <= apk) or any(n not in files for n in PATCHED):
        return None
    want = {n: x for n, x in files.items() if n.endswith('.bytes') or n == ANDROID_VER}
    if not all(_online_ok(n, *x) for n, x in want.items()):
        return None
    return ver, {n: x[0] for n, x in want.items()}


def android_seed(game_dir, log=print):
    """手机版：游戏没下载过热更新（刚装的新版安装包自带的就是最新代码）时，files/Hotfix/Android/Release 不存在，
    120 帧、卡面异画这些代码补丁没地方打（2026-12-08 vivo 重装 11.10.15 后 120 帧失效、异画卡变黑）。
    游戏在线下载过更新的热更新代码时用那份（_online_source），否则从游戏安装包里把自带的原样复制一份过去（版本号相同，游戏照常用安装包里的；
    打补丁后 android_sync_version 把版本号加一，游戏才改用这份）。返回 True 表示新建了。"""
    if not is_phone_dir(game_dir):
        return False
    stale = is_android(game_dir)
    if stale and not android_stale(game_dir):
        return False
    dst = os.path.join(game_dir, ANDROID_REL)
    old_ver = _version(dst, ANDROID_VER) if stale else ()
    apk = apk_hotfix_version(game_dir)
    online = _online_source(game_dir, apk)
    if online:
        ver, files = online
        if stale and apk:
            _write(os.path.join(dst, ANDROID_VER), ver_str(apk).encode())       # 中途失败时游戏改用安装包里的，见 _seed_from_apk
        _seed_files(dst, {n: (lambda p=p: gamefs.FS.read(p)) for n, p in files.items()})
        n = len(files)
    else:
        n = _seed_from_apk(game_dir, dst, stale)
    if stale:
        # 旧代码「改过版本号」的记录作废：新安装包的版本号可能刚好等于记录里改成的那个，留着会被当成工具改的、又被改回旧版本号
        _drop_bump_rec(os.path.join(os.path.normpath(dst), ANDROID_VER))
    if online:
        log((f'手机上的游戏代码（{ver_str(old_ver)}）不是游戏在线更新的那份，已换回游戏下载好的 {ver_str(ver)}（{n} 个文件）。'
             '以前替换后卡在标题「正在加载」的，现在应该能进了') if stale else
            f'手机上没有热更新代码，已用游戏下载好的 {ver_str(ver)} 补上（{n} 个文件）用来打补丁')
    elif stale:
        log(f'手机上的游戏代码（{ver_str(old_ver)}）是游戏更新安装包之前留下的旧版，'
            f'已换成新安装包自带的（{ver_str(_version(dst, ANDROID_VER))}，{n} 个文件），免得游戏加载旧代码闪退')
    else:
        log(f'手机上还没有游戏下载的热更新代码，已从游戏安装包复制一份（{n} 个文件）用来打补丁')
    return True


def _seed_files(dst, readers):
    """把 {相对路径: 读内容的函数} 写进 dst。版本号文件最后写：中途失败的话游戏看到的还是「没有补丁目录」或版本相同，照常用安装包里的。"""
    for n in sorted(readers, key=lambda n: n.endswith(ANDROID_VER)):
        out = os.path.join(dst, *n.split('/'))
        gamefs.FS.makedirs(os.path.dirname(out))
        _write(out, readers[n]())


def _seed_from_apk(game_dir, dst, stale):
    """从游戏安装包复制自带的热更新代码，返回文件数。"""
    src = _apk_path(game_dir)
    if not src:
        raise PatchError('读不到游戏安装包，没法准备热更新代码')
    with _apk_zip(src) as z:
        names = [n for n in z.namelist() if n.startswith(APK_HOTFIX) and not n.endswith('/')]
        if APK_HOTFIX + 'Application.bytes' not in names or APK_HOTFIX + ANDROID_VER not in names:
            raise PatchError('游戏安装包里没找到热更新代码（assets/Hotfix/Release）')
        if stale:
            # 旧代码的版本号可能被旧版工具抬得比安装包还新：先把版本号改成和安装包一样，
            # 中途失败的话游戏照常用安装包里的，不会去加载一半新一半旧的代码
            _write(os.path.join(dst, ANDROID_VER), z.read(APK_HOTFIX + ANDROID_VER))
        _seed_files(dst, {n[len(APK_HOTFIX):]: (lambda n=n: z.read(n)) for n in names})
    return len(names)


# ------------------------------------------------------------------ 手机热更新版本号「工具改过」的记录
# 主记录在工具自己的数据目录（manifest.json），重装工具 App 会被清空；另存一份到游戏数据目录旁边
# （Android/data/<游戏包名>/svtoolbox_backup/，和 core.MIRROR 的卡面备份同一处）：卸载工具不会删，卸载游戏才跟着删。
BUMP_MIRROR_NAME = 'fps120_version_android.json'


def _bump_mirror(ver_path):
    m = re.match(r'^(.*/Android/data/[^/]+|/data/(?:user/\d+|data)/[^/]+)/', str(ver_path).replace('\\', '/'))
    return f'{m.group(1)}/svtoolbox_backup/{BUMP_MIRROR_NAME}' if m else None


def _load_bump_rec(ver_path):
    """版本号改动记录 {'orig_text', 'new_text', ...}，没有返回 None。工具数据目录里的优先，没有再看游戏旁边的那份。"""
    rec = _load_manifest().get(ver_path)
    if isinstance(rec, dict) and 'orig_text' in rec:
        return rec
    mp = _bump_mirror(ver_path)
    if not mp:
        return None
    try:
        if not gamefs.FS.isfile(mp):
            return None
        rec = json.loads(gamefs.FS.read(mp).decode('utf-8'))
    except Exception:
        return None
    if isinstance(rec, dict) and 'orig_text' in rec and \
            os.path.normpath(str(rec.get('path', ''))) == os.path.normpath(ver_path):
        return rec
    return None


def _save_bump_rec(ver_path, rec):
    man = _load_manifest()
    man[ver_path] = rec
    _save_manifest(man)
    mp = _bump_mirror(ver_path)
    if mp:
        try:
            gamefs.FS.makedirs(os.path.dirname(mp))
            gamefs.FS.write_atomic(mp, json.dumps({**rec, 'path': ver_path}, ensure_ascii=False).encode('utf-8'))
        except Exception:
            errlog.note()                                       # 只是多一重保险，写不了不影响开 120 帧


def _drop_bump_rec(ver_path):
    man = _load_manifest()
    if man.pop(ver_path, None) is not None:
        _save_manifest(man)
    mp = _bump_mirror(ver_path)
    if mp:
        try:
            if gamefs.FS.isfile(mp):
                gamefs.FS.remove(mp)
        except Exception:
            errlog.note()


def _rec_applies(c):
    """记录里改成的版本号和现在文件里的一样（游戏没再更新过这份代码），返回记录；否则 None。"""
    path = os.path.join(c['path'], ANDROID_VER)
    rec = _load_bump_rec(path)
    if not rec:
        return None
    try:
        cur = gamefs.FS.read(path).decode('utf-8', 'replace')
    except OSError:
        return None
    return rec if cur == rec.get('new_text') else None


def _android_orig_version(c):
    """手机副本本来的版本号：版本号是工具抬过的（现在的内容和记录里改成的一样）就取抬之前的。"""
    rec = _rec_applies(c)
    if rec:
        try:
            return tuple(int(x) for x in rec['orig_text'].strip().split('.'))
        except ValueError:
            return ()
    return c['version']


def _looks_bumped(v, apk):
    """版本号像是工具在安装包版本上抬出来的：最后一位加一（11.10.15.1 → 11.10.15.2），或在后面加了一段。"""
    return bool(v and apk) and (v == _bumped(apk) or (len(v) > len(apk) and v[:len(apk)] == apk))


OLD_SLACK_MS = 5000
_old_code_cache = {}


def _old_code_left(game_dir, c):
    """没有改版本号的记录（重装过工具 App、或是旧版工具改的）时的兜底（2026-12-17）：
    版本号正好是「安装包 +1」这种工具改出来的样子，而目录里有代码文件比游戏这次装安装包的时间还早、内容又和安装包里的不一样，
    就是旧版游戏留下的代码被旧版工具抬了版本号（游戏会去加载它，一进游戏就闪退）。
    安装包之后游戏自己下载的、工具从安装包复制的文件，时间都比安装包晚，不会被误判。"""
    apk, v = c.get('apk_version'), c.get('version')
    if not (apk and v and v > apk and _looks_bumped(v, apk)):
        return False
    t = apk_installed_ms(game_dir)
    src = _apk_path(game_dir)
    if not t or not src:
        return False
    base = c['path']
    try:
        vkey = gamefs.FS.stat_key(os.path.join(base, ANDROID_VER))
    except Exception:
        vkey = None
    key = (os.path.normpath(base), src, t, vkey)
    if key in _old_code_cache:
        return _old_code_cache[key]
    found = False
    try:
        with _apk_zip(src) as z:
            for n in z.namelist():
                if not (n.startswith(APK_HOTFIX) and n.endswith('.bytes')):
                    continue
                p = os.path.join(base, *n[len(APK_HOTFIX):].split('/'))
                k = gamefs.FS.stat_key(p)
                if not k or not isinstance(k[0], int) or k[0] // 1000000 >= t - OLD_SLACK_MS:
                    continue
                try:
                    if gamefs.FS.read(p) != z.read(n):
                        found = True
                        break
                except OSError:
                    continue
    except Exception:
        return False
    _old_code_cache.clear()
    _old_code_cache[key] = found
    return found


def android_stale(game_dir):
    """手机版：files/Hotfix/Android/Release 里的代码比游戏安装包自带的旧（2026-12-15）。
    游戏更新安装包后，旧版游戏下载的热更新代码还留在这里；游戏本来按版本号改用安装包里的新代码，
    但旧版工具替换时会把这份旧代码的版本号抬成「安装包 +1」，游戏就去加载旧代码，和新安装包对不上，一进游戏就闪退。
    版本号读不出来的也算（没法判断，换成安装包的最稳）。读不到安装包版本时返回 False。
    先和游戏资源索引里的在线热更新对（_online_same）；对不上索引、改版本号的记录又丢了时（重装过工具 App），
    才按文件时间和内容兜底判断（_old_code_left）。"""
    if not is_android(game_dir):
        return False
    c = hotfix_copies(game_dir)[0]
    apk = c.get('apk_version')
    if not apk:
        return False
    ov = _android_orig_version(c)
    if not ov or ov < apk:
        return True
    files = _online_files(game_dir)
    ver = _online_version(files)
    if (not ver or ver in (ov, c['version'])) and _online_same(files, c):
        return False                    # 就是游戏在线更新的那份：版本号刚好是「安装包 +1」、文件比安装包早也不算旧（2026-12-24）
    if ver and ver >= ov and _online_source(game_dir, apk):
        return True                     # 在线更新的代码比安装包新，这里的却不是它：被换成旧的了，用 dat 里的原件换回来
    return not _rec_applies(c) and _old_code_left(game_dir, c)


def android_differs(game_dir):
    """手机版：files/Hotfix/Android/Release 里的代码和安装包自带的有没有不一样（打过补丁，或者是游戏下载的新版）。"""
    src = _apk_path(game_dir)
    if not src or not is_android(game_dir):
        return False
    base = os.path.join(game_dir, ANDROID_REL)
    with _apk_zip(src) as z:
        for n in z.namelist():
            if not (n.startswith(APK_HOTFIX) and n.endswith('.bytes')):
                continue
            p = os.path.join(base, *n[len(APK_HOTFIX):].split('/'))
            try:
                if gamefs.FS.read(p) != z.read(n):
                    return True
            except OSError:
                continue
    return False


def _android_clean_view(game_dir, copies, log):
    """手机版：120 帧和代码补丁都关掉以后，View.bytes 功能上是原版，但开 120 帧时搬过的元数据还留在末尾，和安装包比总是不一样，
    版本号就一直改不回去。确认里面没有任何补丁了，直接换成安装包里的那份。"""
    rec, c = _android_bump_record(copies), copies[0]
    if not rec or '.'.join(map(str, c.get('apk_version') or ())) != rec.get('orig_text', '').strip():
        return
    from .hotfix import analyze
    path = os.path.join(c['path'], 'View.bytes')
    try:
        with _apk_zip(_apk_path(game_dir)) as z:
            want = z.read(APK_HOTFIX + 'View.bytes')
        cur = gamefs.FS.read(path)
        if cur == want or len(cur) <= len(want) or state_of('View', bytes(xor_head(cur))) != '60':
            return
        st = analyze(cur)
    except Exception:
        errlog.note()                   # 认不出、读不了：保持原样
        return
    if all(st.get(k) == 'orig' for k in ('state', 'home', 'frame_gold', 'foil', 'evo', 'opp_evo')):
        _write(path, want)
        log('[热更新] View：补丁都关掉了，换回安装包里的原版')


def android_sync_version(game_dir, log=print):
    """手机版：代码和安装包自带的不一样（打了 120 帧 / 异画 / 乐园小人等补丁）就保证版本号比安装包新，
    游戏才会加载这份；全都和安装包一样了，就把工具改过的版本号改回去。"""
    if not is_android(game_dir):
        return False
    if android_stale(game_dir):
        # 正常流程打补丁前已经换过（core._phone_seed）；走到这里说明补丁打在了旧代码上，宁可丢掉补丁也不让游戏加载旧代码
        android_seed(game_dir, log)
    copies = hotfix_copies(game_dir)
    if not _apk_path(game_dir):
        return False                    # 读不到安装包，不知道有没有不一样：版本号保持原样，改回去的话 120 帧和补丁都会失效
    _android_clean_view(game_dir, copies, log)
    if android_differs(game_dir):
        return any(_android_bump(c, log) for c in copies)
    return _android_unbump(copies, log)


def _bumped(v):
    """版本号最后一位加一（11.10.10.6 → 11.10.10.7）：不管游戏是逐段比较还是去掉点当整数比，都比原来大，
    又不会大过官方再下一次更新太多（加一段如 11.10.10.6.1 在整数比较下会大过以后所有更新，挡住游戏下载新代码）。"""
    return v[:-1] + (v[-1] + 1,)


def _version(path, name='version_windows.txt'):
    try:
        txt = gamefs.FS.read(os.path.join(path, name)).decode('utf-8-sig').strip()
        return tuple(int(x) for x in txt.split('.'))
    except Exception:
        return ()


def hotfix_copies(game_dir):
    """游戏所有热更新代码副本。
    base：安装包自带的 StreamingAssets/Hotfix/Release；
    patch：游戏下载热更新后拷出来的 …/Hotfix/Windows/Release（现在在 StreamingAssets 下，老版本在 LocalLow 下）。
    游戏启动时：补丁目录版本号比 base 新就加载补丁目录，否则加载 base。active 标出实际加载的那份。"""
    if is_android(game_dir):
        # 安装包里自带的那份在 APK 里改不了；游戏下载的热更新放在这里。
        # 游戏启动时比较两边的版本号（HasNewHotfixPatch）：这里的比安装包自带的新才加载这里，
        # 一样新就加载安装包里的（2026-11-30 朋友手机日志：patchNum == localNum → LoadFromStreamingAssets）。
        p = os.path.join(game_dir, ANDROID_REL)
        v = _version(p, ANDROID_VER)
        apk = apk_hotfix_version(game_dir)
        return [{'path': os.path.normpath(p), 'kind': 'patch', 'version': v, 'apk_version': apk,
                 'active': True, 'shadowed': bool(apk) and v <= apk}]
    data = data_dir(game_dir)
    cands = [('base', os.path.join(data, 'StreamingAssets', 'Hotfix', 'Release')),
             ('patch', os.path.join(data, 'StreamingAssets', 'Hotfix', 'Windows', 'Release'))]
    try:
        company, product = [x.strip() for x in open(os.path.join(data, 'app.info'), encoding='utf-8').read().split('\n')[:2]]
        if company and product:
            cands.append(('patch', os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow', company, product,
                                                'Hotfix', 'Windows', 'Release')))
    except Exception:
        errlog.note()
    out = []
    for kind, p in cands:
        if all(gamefs.FS.isfile(os.path.join(p, n + '.bytes')) for n in TARGETS):
            out.append({'path': os.path.normpath(p), 'kind': kind, 'version': _version(p)})
    base_v = out[0]['version']
    newer = [c for c in out if c['kind'] == 'patch' and c['version'] > base_v]
    active = max(newer, key=lambda c: c['version']) if newer else out[0]
    for c in out:
        c['active'] = c is active
    return out


def ver_str(v):
    return '.'.join(map(str, v)) if v else '?'


def guess_game_dirs():
    """换皮工具的配置 → 常见位置。"""
    out = []
    cfg = os.path.join(os.path.dirname(DATA_DIR), 'config.json')
    try:
        g = json.load(open(cfg, encoding='utf-8')).get('game_dir')
        if g:
            out.append(os.path.normpath(g))
    except Exception:
        errlog.note()
    for drv in 'CDEFGHIJ':
        for sub in ('Shadowverse', r'Games\Shadowverse', r'Program Files\Shadowverse', 'ShadowverseWB',
                    r'MuMu\Shadowverse', r'Netease\Shadowverse'):
            out.append(f'{drv}:\\{sub}')
    seen, res = set(), []
    for g in out:
        k = g.lower()
        if k in seen:
            continue
        seen.add(k)
        try:
            data_dir(g)
            res.append(g)
        except Exception:
            errlog.note()
    return res


def game_running(game_dir):
    """游戏是否在运行（运行时改文件要下次启动才生效）。
    游戏运行时 GameAssembly.dll 被映射成模块，这时以读写方式打开会报“文件被占用”（WinError 32）；
    只是打开不写入，不会改动文件。不看进程名：本工具和换皮工具的名字里也有“影之诗”。"""
    path = os.path.join(game_dir or '', 'GameAssembly.dll')
    if not os.path.isfile(path):
        return False
    try:
        # Python 自带的 open 拿不到 Windows 错误码（被占用和没权限都报 PermissionError），所以直接调 CreateFileW
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # GENERIC_WRITE，允许别人读/写/删，OPEN_EXISTING（只打开已有文件，不截断、不写入）
        h = k32.CreateFileW(path, 0x40000000, 0x7, None, 3, 0x80, None)
        if h == wintypes.HANDLE(-1).value:
            return ctypes.get_last_error() == 32      # ERROR_SHARING_VIOLATION
        k32.CloseHandle(h)
        return False
    except Exception:
        return False




# ------------------------------------------------------------------ 对外接口
def _manifest_path():
    return os.path.join(DATA_DIR, 'manifest.json')


def _load_manifest():
    try:
        return json.load(open(_manifest_path(), encoding='utf-8'))
    except Exception:
        return {}


def _save_manifest(m):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _manifest_path() + '.tmp'
    json.dump(m, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.replace(tmp, _manifest_path())


def _read(path):
    """读游戏里的代码文件。"""
    return gamefs.FS.read(path)


def _read_local(path):
    """读本工具自己的备份。"""
    with open(path, 'rb') as fp:
        return fp.read()


def _copy_state(c):
    """一份副本里两个文件的状态：'120' / '60' / 'mixed' / 'unknown'。"""
    states, err = {}, ''
    for n in TARGETS:
        try:
            states[n] = state_of(n, bytes(xor_head(_read(os.path.join(c['path'], n + '.bytes')))))
        except Exception as e:
            states[n] = 'unknown'
            err = str(e)
    vals = set(states.values())
    st = vals.pop() if len(vals) == 1 else ('unknown' if 'unknown' in vals else 'mixed')
    return st, states, err


def status(game_dir):
    """{'state': 游戏实际加载的那份的状态, 'version': 它的版本, 'copies': [...], 'can_on', 'can_off', 'error'}"""
    if is_phone_dir(game_dir) and not is_android(game_dir):
        # 手机上还没有热更新代码目录（游戏没下载过热更新）：游戏用的是安装包自带的原版 60 帧，开启时再从安装包复制
        return {'state': '60', 'version': ver_str(apk_hotfix_version(game_dir)), 'error': None, 'copies': [],
                'can_on': True, 'can_off': False, 'phone': True, 'need_cap': False}
    copies = hotfix_copies(game_dir)
    for c in copies:
        c['state'], c['files'], c['error'] = _copy_state(c)
    for c in copies:
        if _is_phone_copy(c):
            cools = []
            for n in TARGETS:
                try:
                    plain = bytes(xor_head(_read(os.path.join(c['path'], n + '.bytes'))))
                    if n == 'Application':
                        c['ultra'] = ultra_state(plain)
                    cs = phone_cool_state(n, plain)
                    if cs is not None:
                        cools.append(cs)
                except Exception:
                    if n == 'Application':
                        c['ultra'] = None
            c['cool'] = 'orig' if 'orig' in cools else ('cool' if cools else None)
    act = next(c for c in copies if c['active'])
    # 手机版：热更新版本不比安装包新时，游戏加载的是安装包里自带的原版代码，这里的补丁不生效
    state = '60' if act.get('shadowed') and act['state'] != 'unknown' else act['state']
    return {
        'state': state, 'version': ver_str(act['version']), 'error': act['error'],
        'copies': copies,
        'can_on': act['state'] != 'unknown' and (bool(act.get('shadowed'))
                                                 or any(c['state'] in ('60', '90', 'mixed') for c in copies)),
        'can_off': any(c['state'] in ('90', '120', 'mixed') for c in copies) or _android_bump_record(copies) is not None,
        'phone': any(_is_phone_copy(c) for c in copies),
        # 手机版开着 90/120 帧、但降发热优化还没打全（旧版工具开的）：自动补上
        'need_cap': any(_is_phone_copy(c) and c['state'] in ('90', '120')
                        and (c.get('ultra') == 'native' or c.get('cool') == 'orig') for c in copies),
    }


def _android_bump_record(copies):
    """手机版：工具改过的热更新版本号记录（{'orig_text', 'new_text', ...}），没有返回 None。"""
    for c in copies:
        if 'apk_version' in c:
            rec = _load_bump_rec(os.path.join(c['path'], ANDROID_VER))
            if rec:
                return rec
    return None


def _android_bump(c, log):
    """手机版开启 120 帧：热更新版本不比安装包新，就把版本号最后一位加一，让游戏加载这里打过补丁的代码。"""
    if 'apk_version' not in c:
        return False
    if _rec_applies(c):
        return False                                   # 已经抬升过版本号，不再重复 +1 覆盖原记录
    path = os.path.join(c['path'], ANDROID_VER)
    v, apk = c['version'], c['apk_version']
    if apk and v > apk:
        return False                                   # 本来就比安装包新，游戏会加载这里
    if not v:
        raise PatchError(f'读不出热更新的版本号（{ANDROID_VER}）')
    if apk and v < apk:
        # 比安装包旧的代码（游戏更新安装包前留下的）绝不能抬版本号，否则游戏会加载旧代码闪退
        raise PatchError(f'手机上的游戏代码（{ver_str(v)}）比游戏安装包（{ver_str(apk)}）旧，没有改版本号')
    old = gamefs.FS.read(path)
    new_v = _bumped(max(v, apk or v))
    new = '.'.join(str(x) for x in new_v).encode()
    if old.endswith(b'\n'):
        new += b'\n'
    _write(path, new)
    _save_bump_rec(path, {'orig_text': old.decode('utf-8', 'replace'), 'new_text': new.decode(),
                          'time': time.strftime('%Y-%m-%d %H:%M:%S')})
    log(f'[热更新 {ver_str(v)}] 版本号改成 {ver_str(new_v)}（安装包自带 {ver_str(apk) if apk else "读不到"}），'
        f'游戏才会加载打过补丁的这份代码')
    return True


def _android_unbump(copies, log):
    """手机版关闭 120 帧：版本号还是工具改的那个，就改回原来的。"""
    rec = _android_bump_record(copies)
    if not rec:
        return False
    c = next(c for c in copies if 'apk_version' in c)
    path = os.path.join(c['path'], ANDROID_VER)
    cur = gamefs.FS.read(path).decode('utf-8', 'replace')
    if cur == rec.get('new_text'):
        _write(path, rec['orig_text'].encode())
        log(f'[热更新] 版本号改回 {rec["orig_text"].strip()}')
    _drop_bump_rec(path)                               # 游戏已经更新过版本号就不动它，只清掉记录
    return True


def _write(path, data):
    gamefs.FS.write_atomic(path, data)


def _label(c):
    return ('游戏自带' if c['kind'] == 'base' else '热更新') + ' ' + ver_str(c['version'])


def enable_fps(game_dir, target=120, log=print):
    target = 90 if int(target) == 90 else 120
    want = str(target)
    android_seed(game_dir, log)
    copies = hotfix_copies(game_dir)
    man = _load_manifest()
    plan = []
    for c in copies:
        for n in TARGETS:
            path = os.path.join(c['path'], n + '.bytes')
            enc = _read(path)
            plain = bytes(xor_head(enc))
            try:
                st = state_of(n, plain)
            except PatchError:
                if c['active']:
                    raise
                log(f'[{_label(c)}] {n}：认不出来，跳过（游戏没在用这份）')
                continue
            cool = _is_phone_copy(c)
            if st == want:
                if cool and phone_cool_state(n, plain) == 'orig':
                    plan.append((c, n, path, enc, bytes(xor_head(set_phone_cool(n, plain, True))), 'cap'))
                continue
            new_plain = to_fps(n, plain, target)
            if cool:
                new_plain = set_phone_cool(n, new_plain, True)
            if state_of(n, new_plain) != want:
                raise PatchError(f'{n}：补丁结果校验没通过，没有改动任何文件')
            plan.append((c, n, path, enc, bytes(xor_head(new_plain)), 'full'))
    os.makedirs(DATA_DIR, exist_ok=True)
    for c, n, path, enc, new_enc, kind in plan:          # 全部算好、校验通过之后才写
        info = man.get(path)
        keep_bak = isinstance(info, dict) and info.get('new_sha1') == sha1(enc) and info.get('backup') and os.path.exists(info['backup'])
        if kind == 'cap':
            _write(path, new_enc)
            if info and info.get('new_sha1') == sha1(enc):
                info['new_sha1'] = sha1(new_enc)          # 备份仍是开高帧之前的原版，还原时照样用
                _save_manifest(man)
            log(f'[{_label(c)}] {n}：已补上手机降发热优化（分辨率封顶 894 / 3D 相机 70% / Spine 1024 / 关闭高帧物理同步）')
            continue
        _write(path, new_enc)
        if keep_bak:
            info['new_sha1'] = sha1(new_enc)
            info['time'] = time.strftime('%Y-%m-%d %H:%M:%S')
        else:
            bak = os.path.join(DATA_DIR, f'{n}.{sha1(enc)[:12]}.bytes')
            if not os.path.exists(bak):
                with open(bak, 'wb') as fp:
                    fp.write(enc)
            man[path] = {'orig_sha1': sha1(enc), 'new_sha1': sha1(new_enc), 'backup': bak,
                         'time': time.strftime('%Y-%m-%d %H:%M:%S')}
        _save_manifest(man)
        log(f'[{_label(c)}] {n}：已改成 {target} 帧' + ('（含手机降发热优化）' if _is_phone_copy(c) else ''))
    bumped = any(_android_bump(c, log) for c in copies)
    if not plan and not bumped:
        log(f'所有副本都已经是 {target} 帧')
    return len(plan) + bumped


def enable_120(game_dir, log=print):
    return enable_fps(game_dir, 120, log=log)


def restore_60(game_dir, log=print):
    copies = hotfix_copies(game_dir)
    man = _load_manifest()
    changed = 0
    for c in copies:
        for n in TARGETS:
            path = os.path.join(c['path'], n + '.bytes')
            enc = _read(path)
            plain = bytes(xor_head(enc))
            try:
                st = state_of(n, plain)
            except PatchError:
                log(f'[{_label(c)}] {n}：认不出来，跳过')
                continue
            phone_copy = _is_phone_copy(c)
            if st == '60':
                if phone_copy:
                    restored = set_phone_cool(n, plain, False)
                    if restored != plain:
                        _write(path, bytes(xor_head(restored)))
                        log(f'[{_label(c)}] {n}：手机降发热设置已恢复原版')
                        changed += 1
                continue
            info = man.get(path) or (man.get(n) if c['kind'] == 'base' else None) or {}
            bak = info.get('backup')
            if (info.get('new_sha1') == sha1(enc) and bak and os.path.exists(bak)
                    and sha1(_read_local(bak)) == info.get('orig_sha1')):
                _write(path, _read_local(bak))
                log(f'[{_label(c)}] {n}：已用备份还原成原版')
            else:
                new_plain = to_60(n, plain)
                if phone_copy:
                    new_plain = set_phone_cool(n, new_plain, False)
                if state_of(n, new_plain) != '60':
                    raise PatchError(f'{n}：还原结果校验没通过')
                _write(path, bytes(xor_head(new_plain)))
                why = ('开启高帧率后文件又被改过（比如卡面异画），只把帧率和降温改回去，其它改动保留' if info
                       else '没有备份记录，按补丁反向改回')
                log(f'[{_label(c)}] {n}：已改回 60 帧（{why}）')
            changed += 1
    if _android_bump_record(copies) is not None and _apk_path(game_dir):
        _android_clean_view(game_dir, copies, log)
    if _android_bump_record(copies) is not None and not _apk_path(game_dir):
        log('[热更新] 读不到游戏安装包，不知道还有没有别的代码补丁，版本号保持')
    elif _android_bump_record(copies) is not None and android_differs(game_dir):
        log('[热更新] 卡面异画等其它代码补丁还在，版本号保持（游戏继续加载这份代码）')
    else:
        changed += _android_unbump(copies, log)
    if not changed:
        log('所有副本都已经是原版')
    return changed


def refresh_rate():
    """主显示器当前刷新率（Hz），取不到返回 0。"""
    if os.name != 'nt':
        return 0
    class DEVMODEW(ctypes.Structure):
        _fields_ = [('dmDeviceName', ctypes.c_wchar * 32), ('dmSpecVersion', ctypes.c_ushort),
                    ('dmDriverVersion', ctypes.c_ushort), ('dmSize', ctypes.c_ushort),
                    ('dmDriverExtra', ctypes.c_ushort), ('dmFields', ctypes.c_ulong),
                    ('dmPositionX', ctypes.c_long), ('dmPositionY', ctypes.c_long),
                    ('dmDisplayOrientation', ctypes.c_ulong), ('dmDisplayFixedOutput', ctypes.c_ulong),
                    ('dmColor', ctypes.c_short), ('dmDuplex', ctypes.c_short), ('dmYResolution', ctypes.c_short),
                    ('dmTTOption', ctypes.c_short), ('dmCollate', ctypes.c_short),
                    ('dmFormName', ctypes.c_wchar * 32), ('dmLogPixels', ctypes.c_ushort),
                    ('dmBitsPerPel', ctypes.c_ulong), ('dmPelsWidth', ctypes.c_ulong),
                    ('dmPelsHeight', ctypes.c_ulong), ('dmDisplayFlags', ctypes.c_ulong),
                    ('dmDisplayFrequency', ctypes.c_ulong)]
    try:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        if ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(dm)):
            return int(dm.dmDisplayFrequency)
    except Exception:
        errlog.note()
    return 0
