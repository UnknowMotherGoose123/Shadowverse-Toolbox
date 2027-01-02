"""游戏代码补丁（hotfix 子包）：小汇编器、代码洞分配，异画 / 主页语音 / 暗金框 / 闪卡的补丁点查找。

2026-12-21 从 hotfix.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import functools
import re
import struct


KEY = 0x5A
NKEY = 10
TYPE_NS, TYPE_NAME = 'Wizard2.View', 'CardUtils'
TARGET = 'ConvertStarterFullArtToNormalFullArt'
CALLEE = 'ConvertStarterToCardIdInt'
ORIG_FIRST_CALL = 'IsStarterCard'


class HotfixError(Exception):
    pass


def _plain(raw):
    b = bytearray(raw)
    if b[:2] != b'MZ':
        for i in range(min(NKEY, len(b))):
            b[i] ^= KEY
    return b


def _encode_like(orig_raw, plain_bytes):
    """原文件若带 0x5A 头加密（非 'MZ'），写回时把前 NKEY 字节重新异或回去。"""
    b = bytearray(plain_bytes)
    if orig_raw[:2] != b'MZ' and b[:2] == b'MZ':
        for i in range(min(NKEY, len(b))):
            b[i] ^= KEY
    return bytes(b)


@functools.lru_cache(maxsize=3)
def _type_names(fmt, table, strings):
    """只复用不可变的名称和行号，文件中的方法地址始终重新读取。"""
    names = {}

    def read(i):
        if i not in names:
            names[i] = strings[i:strings.index(b'\0', i)].decode('utf-8', 'replace')
        return names[i]
    return tuple((read(ns), read(name), ml) for name, ns, ml in struct.iter_unpack(fmt, table))


class _Asm:
    """只读出补丁要用的部分：节表、元数据流、TypeDef/MethodDef 表。"""

    def __init__(self, plain):
        try:
            self._load(plain)
        except (struct.error, IndexError, ValueError) as ex:       # 残缺的文件（复制到一半）：按认不出处理，别中断整次替换
            raise HotfixError(f'文件不完整（{ex}）') from ex

    def _load(self, plain):
        r = self.raw = plain
        if r[:2] != b'MZ':
            raise HotfixError('文件头不对（不是程序集）')
        pe = struct.unpack_from('<I', r, 0x3C)[0]
        if r[pe:pe + 4] != b'PE\0\0':
            raise HotfixError('PE 头不对')
        nsec = struct.unpack_from('<H', r, pe + 6)[0]
        opt_size = struct.unpack_from('<H', r, pe + 20)[0]
        opt = pe + 24
        self.pe = pe
        self.opt = opt
        self.sect_align = struct.unpack_from('<I', r, opt + 32)[0]
        self.file_align = struct.unpack_from('<I', r, opt + 36)[0]
        dd = opt + (96 if struct.unpack_from('<H', r, opt)[0] == 0x10B else 112)
        self.sections = []
        self.sec_hdrs = []                     # (节名, 节头在文件里的偏移, VirtualSize, VA, SizeOfRawData, PointerToRawData)
        for i in range(nsec):
            h = opt + opt_size + 40 * i
            vsz, va, rsz, rptr = struct.unpack_from('<IIII', r, h + 8)
            self.sections.append((va, max(vsz, rsz), rptr))
            self.sec_hdrs.append((bytes(r[h:h + 8]).rstrip(b'\0').decode('latin1'), h, vsz, va, rsz, rptr))
        cli_rva = struct.unpack_from('<I', r, dd + 14 * 8)[0]
        if not cli_rva:
            raise HotfixError('不是 .NET 程序集')
        cli = self.off(cli_rva)
        self.cli = cli
        self.md_rva, self.md_size = struct.unpack_from('<II', r, cli + 8)
        self.md = self.off(self.md_rva)
        if r[self.md:self.md + 4] != b'BSJB':
            raise HotfixError('元数据签名不对')
        vlen = struct.unpack_from('<I', r, self.md + 12)[0]
        p = self.md + 16 + vlen + 2
        n = struct.unpack_from('<H', r, p)[0]
        p += 2
        self.streams, self._strs = {}, {}
        for _ in range(n):
            o, size = struct.unpack_from('<II', r, p)
            e = r.index(b'\0', p + 8)
            name = r[p + 8:e].decode()
            self.streams[name] = o
            if name == '#Strings':
                self._strings_size = size
            p = (e + 1 + 3) // 4 * 4
        if '#~' not in self.streams or '#Strings' not in self.streams:
            raise HotfixError('缺少元数据流')
        self._tables()

    def off(self, rva):
        for va, size, rptr in self.sections:
            if va <= rva < va + size:
                return rptr + rva - va
        raise HotfixError('RVA %x 不在任何节里' % rva)

    def user_string(self, idx):
        """#US 堆里的字符串（ldstr 的操作数 0x70xxxxxx 的低 24 位）。"""
        if '#US' not in self.streams:
            return None
        p = self.md + self.streams['#US'] + idx
        b0 = self.raw[p]
        if b0 & 0x80 == 0:
            n, p = b0, p + 1
        elif b0 & 0xC0 == 0x80:
            n, p = ((b0 & 0x3F) << 8) | self.raw[p + 1], p + 2
        else:
            n, p = struct.unpack_from('>I', self.raw, p)[0] & 0x1FFFFFFF, p + 4
        return bytes(self.raw[p:p + n - 1]).decode('utf-16le', 'replace') if n else ''

    def string(self, idx):
        s = self._strs.get(idx)               # 名字堆不会原地改（补丁都生成新文件再解析），同一个名字要查几十遍
        if s is None:
            p = self.md + self.streams['#Strings'] + idx
            s = self._strs[idx] = self.raw[p:self.raw.index(b'\0', p)].decode('utf-8', 'replace')
        return s

    def _tables(self):
        r = self.raw
        t = self.md + self.streams['#~']
        heap = r[t + 6]
        valid = struct.unpack_from('<Q', r, t + 8)[0]
        rows = [0] * 64
        p = t + 24
        for i in range(64):
            if valid >> i & 1:
                rows[i] = struct.unpack_from('<I', r, p)[0]
                p += 4
        if heap & 0x40:
            p += 4
        sidx = 4 if heap & 1 else 2
        gidx = 4 if heap & 2 else 2
        bidx = 4 if heap & 4 else 2

        def simple(tb):
            return 2 if rows[tb] < 0x10000 else 4

        def coded(bits, tbs):
            return 2 if max(rows[x] for x in tbs) < (1 << (16 - bits)) else 4
        tdor = coded(2, (0x02, 0x01, 0x1B))
        sizes = {0x00: 2 + sidx + 3 * gidx, 0x01: coded(2, (0x00, 0x1A, 0x23, 0x01)) + 2 * sidx,
                 0x02: 4 + 2 * sidx + tdor + simple(0x04) + simple(0x06), 0x03: simple(0x04),
                 0x04: 2 + sidx + bidx, 0x05: simple(0x06), 0x06: 8 + sidx + bidx + simple(0x08)}
        if rows[0x03] or rows[0x05]:
            raise HotfixError('元数据是未优化格式，不支持')
        start = {}
        for tb in range(7):
            start[tb] = p
            p += rows[tb] * sizes[tb]
        col = lambda n: 'H' if n == 2 else 'I'
        one = struct.Struct(f'<4x{col(sidx)}{col(sidx)}{tdor + simple(0x04)}x{col(simple(0x06))}')
        self._type_rows = (one.format, start[2], rows[2] * sizes[2])
        self.n_methods = rows[0x06]
        self.m_start, self.m_size, self.sidx = start[0x06], sizes[0x06], sidx
        self.f_start, self.f_size, self.bidx, self.n_fields = start[0x04], sizes[0x04], bidx, rows[0x04]
        # TypeRef（0x01）和 MemberRef（0x0A）：按名字找外部方法/类型的令牌用（诊断补丁调 Debug.LogError）
        if rows[0x07]:
            raise HotfixError('元数据是未优化格式，不支持')
        q = p
        for tb, sz in ((0x08, 4 + sidx), (0x09, simple(0x02) + tdor)):
            q += rows[tb] * sz
        mrp = coded(3, (0x02, 0x01, 0x1A, 0x06, 0x1B))
        self.tr = (start[0x01], sizes[0x01], rows[0x01], coded(2, (0x00, 0x1A, 0x23, 0x01)))
        self.mr = (q, mrp + sidx + bidx, rows[0x0A], mrp)

    @functools.cached_property
    def types(self):
        fmt, start, length = self._type_rows
        base = self.md + self.streams['#Strings']
        data = memoryview(self.raw)
        try:
            return _type_names(fmt, bytes(data[start:start + length]), bytes(data[base:base + self._strings_size]))
        except (struct.error, IndexError, ValueError) as ex:
            raise HotfixError(f'类型表不完整（{ex}）') from ex

    @functools.cached_property
    def _members_by_name(self):
        start, size, count, parent = self.mr
        fmt = '<' + ('H' if parent == 2 else 'I') + ('H' if self.sidx == 2 else 'I') + f'{self.bidx}x'
        rows = memoryview(self.raw)[start:start + count * size]
        if len(rows) != count * size:
            raise HotfixError('成员引用表不完整')
        index = {}
        for i, (owner, name) in enumerate(struct.iter_unpack(fmt, rows)):
            if owner & 7 == 1:
                index.setdefault(self.string(name), []).append((i, owner >> 3))
        return index

    def member_rows(self, name):
        return self._members_by_name.get(name, ())

    def blob(self, idx):
        """#Blob 堆里第 idx 处的数据。"""
        if '#Blob' not in self.streams:
            return b''
        p = self.md + self.streams['#Blob'] + idx
        b0 = self.raw[p]
        if b0 & 0x80 == 0:
            n, p = b0, p + 1
        elif b0 & 0xC0 == 0x80:
            n, p = ((b0 & 0x3F) << 8) | self.raw[p + 1], p + 2
        else:
            n, p = struct.unpack_from('>I', self.raw, p)[0] & 0x1FFFFFFF, p + 4
        return bytes(self.raw[p:p + n])

    def typeref(self, row):
        """TypeRef 第 row 行：(命名空间, 名字)。"""
        st, sz, _n, rs = self.tr
        q = st + (row - 1) * sz + rs
        rd = lambda pos: struct.unpack_from('<H' if self.sidx == 2 else '<I', self.raw, pos)[0]
        return self.string(rd(q + self.sidx)), self.string(rd(q))

    def typeref_tok(self, ns, name):
        """外部类型 ns.name 的 TypeRef 令牌（0x01xxxxxx）；没有返回 None，有多个时取第一个。"""
        for row in range(1, self.tr[2] + 1):
            if self.typeref(row) == (ns, name):
                return 0x01000000 | row
        return None

    def memberref_toks(self, ns, tname, name, sig=None):
        """外部类型 ns.tname 上名为 name（签名为 sig）的成员引用令牌列表（0x0Axxxxxx）。"""
        st, sz, n, csz = self.mr
        rd = lambda pos, k: struct.unpack_from('<H' if k == 2 else '<I', self.raw, pos)[0]
        out = []
        for i, row in self.member_rows(name):
            q = st + i * sz
            if self.typeref(row) != (ns, tname):
                continue
            if sig is not None and self.blob(rd(q + csz + self.sidx, self.bidx)) != sig:
                continue
            out.append(0x0A000000 | (i + 1))
        return out

    def method(self, row):
        """MethodDef 第 row 行：(名字, RVA)。"""
        q = self.m_start + (row - 1) * self.m_size
        nm = struct.unpack_from('<H' if self.sidx == 2 else '<I', self.raw, q + 8)[0]
        return self.string(nm), struct.unpack_from('<I', self.raw, q)[0]

    def field(self, row):
        """Field 第 row 行：(名字, 签名字节)。"""
        if not 1 <= row <= self.n_fields:
            raise HotfixError(f'字段行号 {row} 越界')
        q = self.f_start + (row - 1) * self.f_size + 2
        rd = lambda pos, n: struct.unpack_from('<H' if n == 2 else '<I', self.raw, pos)[0]
        nm, sig = rd(q, self.sidx), rd(q + self.sidx, self.bidx)
        sig_blob = b''
        if '#Blob' in self.streams:
            p = self.md + self.streams['#Blob'] + sig
            b0 = self.raw[p]
            if b0 & 0x80 == 0:
                n, p = b0, p + 1
            elif b0 & 0xC0 == 0x80:
                n, p = ((b0 & 0x3F) << 8) | self.raw[p + 1], p + 2
            else:
                n, p = struct.unpack_from('>I', self.raw, p)[0] & 0x1FFFFFFF, p + 4
            sig_blob = bytes(self.raw[p:p + n])
        return self.string(nm), sig_blob

    def method_flags(self, row):
        """MethodDef 第 row 行的 Flags（0x10 = static）。"""
        return struct.unpack_from('<H', self.raw, self.m_start + (row - 1) * self.m_size + 6)[0]

    def methods_of(self, ns, name):
        for i, (tns, tn, ml) in enumerate(self.types):
            if (tns, tn) == (ns, name):
                hi = self.types[i + 1][2] if i + 1 < len(self.types) else self.n_methods + 1
                return {row: self.method(row) for row in range(ml, hi)}
        return {}

    def code(self, rva):
        """方法体 IL 的 (文件偏移, 长度)。"""
        o = self.off(rva)
        h = self.raw[o]
        if h & 3 == 2:
            return o + 1, h >> 2
        if h & 3 != 3:
            raise HotfixError('方法头格式不认识')
        hs = (struct.unpack_from('<H', self.raw, o)[0] >> 12) * 4
        return o + hs, struct.unpack_from('<I', self.raw, o + 4)[0]


HAND_TYPE_PREFIX = '<SetSpineObjectAsync>d__'      # 手牌 HandCardView.SetSpineObjectAsync 的状态机


def _points(a, used_secs=None):
    """所有补丁点：([(名字, 偏移, 原版字节或 None, 补丁字节, 当前字节)], cursor_va)；认不出抛 HotfixError。
    1. CardUtils.ConvertStarterFullArtToNormalFullArt（场上、收藏、卡牌详情）：整个函数体改成调用 ConvertStarterToCardIdInt；
    2. 手牌 SetSpineObjectAsync 里 `if (IsStarterCard(id)) id = ConvertStarterToCardIdInt(id)`：
       把 brfalse.s 改成 pop; nop，不管是不是初始卡组的卡都查映射表（查不到原样返回）。"""
    ms = a.methods_of(TYPE_NS, TYPE_NAME)
    tgt = [rva for row, (nm, rva) in ms.items() if nm == TARGET]
    cal = [row for row, (nm, rva) in ms.items() if nm == CALLEE]
    starter = {0x06000000 | row for row, (nm, rva) in ms.items() if nm == ORIG_FIRST_CALL}
    if len(tgt) != 1 or len(cal) != 1 or not tgt[0] or not starter:
        raise HotfixError('找不到要改的函数（游戏代码可能更新了）')
    callee = 0x06000000 | cal[0]
    out = []
    off, n = a.code(tgt[0])
    cur = bytes(a.raw[off:off + n])
    new = b'\x00' * (n - 7) + b'\x02\x28' + struct.pack('<I', callee) + b'\x2a'
    if n < 7:
        raise HotfixError('函数太短')
    tok = struct.unpack_from('<I', cur, 2)[0] if cur[:2] == b'\x02\x28' else 0
    if cur != new and tok not in starter:
        raise HotfixError('函数内容和预期不一样（游戏代码可能更新了）')
    out.append(('全画幅卡转换', off, None if cur == new else cur, new, cur))

    # 手牌：在各个 <SetSpineObjectAsync>d__N.MoveNext 里找  call IsStarterCard; brfalse.s X; ldarg.0; ldarg.0; ldfld _; call ConvertStarterToCardIdInt
    found = []
    for i, (tns, tn, ml) in enumerate(a.types):
        if not tn.startswith(HAND_TYPE_PREFIX):
            continue
        hi = a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1
        for row in range(ml, hi):
            nm, rva = a.method(row)
            if nm != 'MoveNext' or not rva:
                continue
            off, n = a.code(rva)
            body = bytes(a.raw[off:off + n])
            for k in range(n - 21):
                if body[k] != 0x28 or struct.unpack_from('<I', body, k + 1)[0] not in starter:
                    continue
                if body[k + 7:k + 10] != b'\x02\x02\x7b' or body[k + 14] != 0x28 or \
                        struct.unpack_from('<I', body, k + 15)[0] != callee:
                    continue
                br = body[k + 5:k + 7]
                if br[0] == 0x2C or br == b'\x26\x00':
                    found.append((off + k + 5, None if br == b'\x26\x00' else br, br))
    if len(found) != 1:
        raise HotfixError(f'手牌那段代码找到 {len(found)} 处，和预期不一样（游戏代码可能更新了）')
    off, orig, cur = found[0]
    out.append(('手牌人物动画', off, orig, b'\x26\x00', cur))
    prem_pts, end_va = _premium_points(a, ms, callee, 0, used_secs=used_secs)
    out += prem_pts
    return out, end_va


FIELD_VIEW_NS, FIELD_VIEW_NAME = 'Wizard2.View', 'FieldCardViewBase'
FIELD_UPDATE_FRAME = 'UpdateCardFrame'
MASTER_BY_STYLE = 'TryFindCardStyleMasterByStyleId'
RES_BY_CARD_STYLE = 'TryFindCardStyleResourceByCardIdAndStyleId'
STYLE_GUARD = b'\x02\x16\x30\x05\x03\x14\x51\x16\x2a'   # if (styleId <= 0) { res = null; return false; }


def _gold_frame_points(a, cursor_va=0, used_secs=None):
    """暗金卡框战场修复：
    1. FieldCardViewBase.UpdateCardFrame 原来调用 TryFindCardStyleMasterByStyleId(styleId)（只按 StyleId 查，
       开启暗金卡框往 CardStyleResource 补了 StyleId=0/-1 行之后，战场上所有未装备风格的非暗金随从/护符全部变暗金框）；
       利用函数后半段两次重复加载 this._frameId（12B）实际等价于已在 loc.2 的局部变量（ldloc.2 仅 2B）省出 10B，
       原地（0 额外代码段空间、不改 RVA）改为调用 CardUtils.TryFindCardStyleResourceByCardIdAndStyleId(cardId, styleId, out res, false)。
    2. .text 末尾有 >= 36 字节空余时，再顺手给 CardUtils.TryFindCardStyleMasterByStyleId 加上 styleId <= 0 守卫。"""
    text = _text_sec(a)
    if not text:
        raise HotfixError('找不到代码段')
    _name, hoff, vsz, va, rsz, rptr = text
    ms_cu = a.methods_of(TYPE_NS, TYPE_NAME)
    mbs_rows = [(row, rva) for row, (nm, rva) in ms_cu.items() if nm == MASTER_BY_STYLE and rva]
    rcs_rows = [(row, rva) for row, (nm, rva) in ms_cu.items() if nm == RES_BY_CARD_STYLE and rva]
    ms_fv = a.methods_of(FIELD_VIEW_NS, FIELD_VIEW_NAME)
    fuf_rows = [(row, rva) for row, (nm, rva) in ms_fv.items() if nm == FIELD_UPDATE_FRAME and rva]
    if len(mbs_rows) != 1 or len(rcs_rows) != 1 or len(fuf_rows) != 1:
        raise HotfixError('找不到战场卡框刷新函数（游戏代码可能更新了）')

    mbs_row, mbs_rva = mbs_rows[0]
    mbs_tok = 0x06000000 | mbs_row
    rcs_tok = 0x06000000 | rcs_rows[0][0]
    fuf_row, fuf_rva = fuf_rows[0]

    pts = []
    cur_end = max(vsz, cursor_va)
    orig_vsz = vsz

    # --- 1) FieldCardViewBase::UpdateCardFrame (in-place: maxStack 2 -> 4, tail 93B)
    # 兼容两种函数布局：162B（旧版，res=loc.3, frame=loc.2, tail@0x45）与 153B（新版，res=loc.2, frame=loc.1, tail@0x3c）
    fo = a.off(fuf_rva)
    fh = a.raw[fo]
    if fh & 3 != 3:
        raise HotfixError('战场卡框函数头格式不认识')
    flags, maxs, codesz, _lsig = struct.unpack_from('<HHII', a.raw, fo)
    foff, fn = a.code(fuf_rva)
    fbody = bytes(a.raw[foff:foff + fn])
    if fn == 162 and codesz == 162 and fbody[:2] == b'\x02\x28' and fbody[6:10] == b'\x13\x04\x12\x04' and fbody[10] == 0x28:
        unsafe_tok, tail_off, res_loc, frame_loc = fbody[11:15], 0x45, 3, 2
    elif (fn == 153 and codesz == 153 and fbody[:2] == b'\x02\x28'
          and fbody[0x1a:0x1c] == b'\x02\x28' and fbody[0x20:0x25] == b'\x13\x04\x12\x04\x28'):
        unsafe_tok, tail_off, res_loc, frame_loc = fbody[0x25:0x29], 0x3c, 2, 1
    else:
        raise HotfixError('战场卡框函数结构和预期不一样（游戏代码可能更新了）')
    ld_res, st_frame, ld_frame = bytes([6 + res_loc]), bytes([10 + frame_loc]), bytes([6 + frame_loc])
    # 校验关键偏移（原版或已打补丁版）并构造 93 字节替换区（tail_off..end）
    orig_tail_head = b'\x2d\x11\x06\x12' + bytes([res_loc]) + b'\x28' + struct.pack('<I', mbs_tok) + b'\x2c\x07' + ld_res + b'\x6f'
    new_tail_head = (b'\x2d\x19\x12\x04\x28' + unsafe_tok + b'\x06\x12' + bytes([res_loc]) + b'\x16\x28'
                     + struct.pack('<I', rcs_tok) + b'\x2c\x07' + ld_res + b'\x6f')
    tail = fbody[tail_off:]
    f_mine = tail[:len(new_tail_head)] == new_tail_head and tail[-2:] == b'\x00\x00'
    if f_mine:
        new_tail = tail
        orig_tail = None
    else:
        if (tail[:len(orig_tail_head)] != orig_tail_head
                or tail[26:28] != b'\x33\x0e' or tail[40:42] != b'\x2e\x13'
                or tail[49:56] != b'\x02' + tail[19:25]
                or tail[61:67] != tail[19:25]):
            raise HotfixError('战场卡框函数后半段和预期不一样（游戏代码可能更新了）')
        get_frame_tok = tail[14:18]
        fld_frame = tail[21:25]
        fld_high = tail[30:34]
        fn_ishigh = tail[35:40]
        fn_mesh = tail[56:61]
        tail_rest = tail[71:]                   # 71..93 (22B): if(!_isLowQuality) UpdateCardFrameMaterial; else Low;
        new_tail = (new_tail_head + get_frame_tok + st_frame
                    + b'\x02\x7b' + fld_frame + ld_frame + b'\x33\x0e'
                    + b'\x02\x7b' + fld_high + b'\x02' + fn_ishigh + b'\x2e\x0e'
                    + b'\x02' + ld_frame + b'\x7d' + fld_frame
                    + b'\x02' + ld_frame + fn_mesh
                    + ld_frame + b'\x16\x31\x01\x2a'
                    + tail_rest + b'\x00\x00')
        if len(new_tail) != len(tail):
            raise HotfixError('战场卡框补丁长度计算错误')
        orig_tail = tail
    new_maxs = max(maxs, 4)
    pts.append(('战场暗金卡框校验：maxStack', fo + 2,
                None if maxs >= 4 else struct.pack('<H', maxs),
                struct.pack('<H', new_maxs), struct.pack('<H', maxs)))
    pts.append(('战场暗金卡框校验：IL', foff + tail_off,
                orig_tail, new_tail, tail))

    # --- 2) CardUtils::TryFindCardStyleMasterByStyleId (guard styleId <= 0 when .text cave fits)
    moff, mn = a.code(mbs_rva)
    mbody = bytes(a.raw[moff:moff + mn])
    m_mine = mbody[:len(STYLE_GUARD)] == STYLE_GUARD
    m_rva_off = a.m_start + (mbs_row - 1) * a.m_size
    if m_mine:
        m_new_blob = bytes(a.raw[moff - 1:moff + mn])
        m_body_rva, m_blob_off = mbs_rva, moff - 1
        pts.append(('StyleId 哨兵拦截：新函数', m_blob_off, None, m_new_blob, m_new_blob))
        pts.append(('StyleId 哨兵拦截：函数入口', m_rva_off, None, struct.pack('<I', m_body_rva), struct.pack('<I', m_body_rva)))
    elif mn == 31 and mbody[:2] == b'\x02\x28' and mbody[6:8] == b'\x10\x00' and mbody[-6:] == b'\x2c\x02\x17\x2a\x16\x2a':
        m_new_il = STYLE_GUARD + mbody[:-6] + b'\x2a'
        m_new_blob = bytes([(len(m_new_il) << 2) | 2]) + m_new_il
        try:
            try:
                m_body_rva, m_blob_off, cur_end = _alloc_cave(a, cur_end, len(m_new_blob))
                m_sec_hoff, m_sec_vsz, m_new_vsz = hoff, orig_vsz, max(orig_vsz, cur_end)
            except HotfixError:
                al = _alloc_cave_any(a, len(m_new_blob), used_secs)
                if not al:
                    raise
                m_body_rva, m_blob_off, m_sec_hoff, m_new_vsz = al
                m_sec_vsz = struct.unpack_from('<I', a.raw, m_sec_hoff + 8)[0]
            m_cur_blob = bytes(a.raw[m_blob_off:m_blob_off + len(m_new_blob)])
            if m_cur_blob in (b'\x00' * len(m_new_blob), m_new_blob):
                if used_secs is not None:
                    used_secs[m_sec_hoff] = max(used_secs.get(m_sec_hoff, 0), m_new_vsz)
                m_cur_vsz = struct.unpack_from('<I', a.raw, m_sec_hoff + 8)[0]
                m_new_vsz = max(m_new_vsz, m_sec_vsz)
                pts.append(('StyleId 哨兵拦截：新函数', m_blob_off,
                            None if m_cur_blob == m_new_blob else b'\x00' * len(m_new_blob), m_new_blob, m_cur_blob))
                pts.append(('StyleId 哨兵拦截：函数入口', m_rva_off,
                            struct.pack('<I', mbs_rva), struct.pack('<I', m_body_rva),
                            struct.pack('<I', struct.unpack_from('<I', a.raw, m_rva_off)[0])))
                pts.append(('暗金卡框补丁：代码段长度', m_sec_hoff + 8,
                            None if m_cur_vsz >= m_new_vsz else struct.pack('<I', m_sec_vsz),
                            struct.pack('<I', m_new_vsz), struct.pack('<I', m_cur_vsz)))
        except HotfixError:
            pass
    return pts, cur_end


PREMIUM = 'IsHighPremiumCard'
# 原版 CardUtils.IsHighPremiumCard(int cardId)（30 字节）：
#   ldarg.0; brtrue.s +2; ldc.i4.0; ret; call MasterData.get_Instance; callvirt get_CardMaster; ldarg.0;
#   callvirt FindByCardId; callvirt get_FoilType; ldc.i4.2; ceq; ret
PREMIUM_HEAD = b'\x02\x2d\x02\x16\x2a\x28'
PREMIUM_TAIL = b'\x18\xfe\x01\x2a'


def _text_sec(a):
    return next((s for s in a.sec_hdrs if s[0] == '.text'), None)


def _alloc_cave(a, cursor_va, size):
    """在 .text 节末尾找一块 4 字节对齐、内容全 0 的空余（>= size 字节），返回 (body_rva, body_off, new_cursor_va)。
    只确认在 rsz 内不够：部分版本在 vsz..rsz 之间有非零填充字节，必须跳过或回退到其它节。"""
    text = _text_sec(a)
    if not text:
        raise HotfixError('找不到代码段')
    _nm, _hoff, vsz, va, rsz, rptr = text
    start = (max(vsz, cursor_va) + 3) // 4 * 4
    while start + size <= rsz:
        body_off = rptr + start
        if not any(a.raw[body_off:body_off + size]):
            return va + start, body_off, start + size
        start += 4
    raise HotfixError('代码段末尾没有空余放新的函数')


def _sec_of_rva(a, rva):
    """rva 落在哪个节（按 PE 节表，含 VirtualSize 与 raw 取的较大者）。"""
    for nm, hoff, vsz, va, rsz, rptr in a.sec_hdrs:
        if va <= rva < va + max(vsz, rsz):
            return nm, hoff, vsz, va, rsz, rptr
    return None


def _alloc_cave_any(a, size, used_secs=None):
    """在 .text 之外的节的 raw 尾部空隙里放新 IL（抬高该节 VirtualSize 让它被映射进内存）。
    新版游戏 .text 末尾已经填满（或填充非零），_alloc_cave 用不了，只能借 .rsrc 这类节的尾部 padding。
    used_secs：{节头偏移: 已占用的 VirtualSize}，同一轮里多个补丁一起申请时不互相覆盖。
    返回 (body_rva, body_off, 节头偏移, 新 VirtualSize)；找不到返回 None。"""
    secs = sorted(a.sec_hdrs, key=lambda s: s[3])
    for i, (nm, hoff, vsz, va, rsz, rptr) in enumerate(secs):
        if nm in ('.text', '.reloc') or not rsz:
            continue
        nxt = secs[i + 1][3] if i + 1 < len(secs) else va + max(vsz, rsz)
        span = min(rsz, nxt - va)                     # 这一节能装进内存的最大字节
        base_vsz = max(vsz, (used_secs or {}).get(hoff, 0))
        body = (base_vsz + 3) // 4 * 4
        while body + size <= span:
            body_off = rptr + body
            if not any(a.raw[body_off:body_off + size]):
                return va + body, body_off, hoff, body + size
            body += 4
    return None


def _premium_points(a, ms, callee, cursor_va=0, used_secs=None):
    """高级异画判断：IsHighPremiumCard(id) 改成先 id = ConvertStarterToCardIdInt(id) 再按原逻辑判断。
    为什么：卡面异画原来靠把普通卡/闪卡的 FoilType 改成 2 让游戏走异画显示，但 FoilType 也决定能不能合成
    （CardListDataSet.SelectCraftEntries：FoilType 非 0 的卡要先拥有才列进合成），没有这张卡就合成不了。
    现在 FoilType 不改，只靠主数据的“普通卡 → 异画卡”映射，让“是不是高级异画”的判断认成异画。
    原版映射表 740 行映射前后的 FoilType==2 完全一致，所以不加映射行时和原版等价。
    新方法体比原来长 8 字节，原地放不下：优先写进 .text 节末尾的空余（老版本这里是 0）；
    新版（11.10.15.2）的 .text 已经被填满，退而在其它节（.rsrc 等）的 raw 尾部空隙里放，
    MethodDef 的 RVA 指过去，并抬高该节的 VirtualSize 让它被映射。三处都是普通字节替换，可以原样还原。"""
    rows = [(row, rva) for row, (nm, rva) in ms.items() if nm == PREMIUM]
    if len(rows) != 1:
        raise HotfixError('找不到判断高级异画的函数（游戏代码可能更新了）')
    row, rva = rows[0]
    text = _text_sec(a)
    if not text:
        raise HotfixError('找不到代码段')
    _name, hoff, vsz, va, _rsz, rptr = text
    rva_off = a.m_start + (row - 1) * a.m_size          # MethodDef 行开头 4 字节就是 RVA
    off, n = a.code(rva)
    body = bytes(a.raw[off:off + n])
    mine = body[:8] == b'\x02\x28' + struct.pack('<I', callee) + b'\x10\x00'
    orig_rva = None
    if mine:
        new_body = bytes(a.raw[off - 1:off + n])
        body_rva = rva
        cur_rva = rva
        body_off = off - 1
        sec = _sec_of_rva(a, rva) or text
        sec_hoff, sec_vsz = sec[1], sec[2]
        new_vsz = sec_vsz
    else:
        if n != 30 or body[:6] != PREMIUM_HEAD or body[-4:] != PREMIUM_TAIL:
            raise HotfixError('判断高级异画的函数和预期不一样（游戏代码可能更新了）')
        orig_il = body[5:]
        il = b'\x02\x28' + struct.pack('<I', callee) + b'\x10\x00' + b'\x02\x2d\x02\x16\x2a' + orig_il
        new_body = bytes([(len(il) << 2) | 2]) + il
        orig_rva = struct.unpack_from('<I', a.raw, rva_off)[0]
        cur_rva = rva
        try:
            body_rva, body_off, end = _alloc_cave(a, cursor_va, len(new_body))
            sec_hoff, sec_vsz, new_vsz = hoff, vsz, max(vsz, end)
        except HotfixError:
            al = _alloc_cave_any(a, len(new_body), used_secs)
            if not al:
                raise
            body_rva, body_off, sec_hoff, new_vsz = al
            sec_vsz = struct.unpack_from('<I', a.raw, sec_hoff + 8)[0]
    cur_body = bytes(a.raw[body_off:body_off + len(new_body)])
    if not mine and cur_body not in (b'\x00' * len(new_body), new_body):
        raise HotfixError('准备放新函数的空位已被占用')
    new_vsz = max(new_vsz, sec_vsz)
    if used_secs is not None:
        used_secs[sec_hoff] = max(used_secs.get(sec_hoff, 0), new_vsz)
    cur_vsz = struct.unpack_from('<I', a.raw, sec_hoff + 8)[0]
    pts = [('高级异画判断：新函数', body_off, None if cur_body == new_body else b'\x00' * len(new_body), new_body, cur_body),
           ('高级异画判断：代码段长度', sec_hoff + 8, None if cur_vsz >= new_vsz else struct.pack('<I', sec_vsz),
            struct.pack('<I', new_vsz), struct.pack('<I', cur_vsz)),
           ('高级异画判断：函数入口', rva_off, None if mine else struct.pack('<I', orig_rva),
            struct.pack('<I', body_rva), struct.pack('<I', cur_rva))]
    return pts, (new_vsz if sec_hoff == hoff else max(vsz, cursor_va))



# 原版 IsHighPremiumCard 的完整方法体（tiny 头 0x7A = 30 字节 IL），中间是 4 个调用的 token
_PREMIUM_ORIG_RE = re.compile(rb'\x7a\x02\x2d\x02\x16\x2a\x28.{4}\x6f.{4}\x02\x6f.{4}\x6f.{4}\x18\xfe\x01\x2a', re.S)


def _premium_row(a):
    ms = a.methods_of(TYPE_NS, TYPE_NAME)
    rows = [(row, rva) for row, (nm, rva) in ms.items() if nm == PREMIUM]
    return rows[0] if len(rows) == 1 else (None, None)


def _body_ok(a, rva):
    """rva 处是不是一个能解析的方法体（不是被清零的空余区）。"""
    try:
        off, n = a.code(rva)
    except HotfixError:
        return False
    return 0 < n and off + n <= len(a.raw) and a.raw[off + n - 1] == 0x2A


def _find_orig_premium(a, row, il_tail=None):
    """在代码段里找原版 IsHighPremiumCard 的方法体，返回它的 RVA（找不到或不唯一返回 None）。
    il_tail：已知的原方法体 IL 去掉开头 5 字节（从我们写的新方法体里取），有它就精确匹配。"""
    text = next((s for s in a.sec_hdrs if s[0] == '.text'), None)
    if not text:
        return None
    name, hoff, vsz, va, rsz, rptr = text
    seg = bytes(a.raw[rptr:rptr + rsz])
    if il_tail is not None:
        pat = b'\x7a\x02\x2d\x02\x16\x2a' + il_tail
        hits = [m.start() for m in re.finditer(re.escape(pat), seg)]
    else:
        hits = [m.start() for m in _PREMIUM_ORIG_RE.finditer(seg)]
    if len(hits) > 1:
        # 方法体按 MethodDef 顺序排：取前后两个方法之间的那个
        lo = max((a.method(r)[1] for r in range(max(1, row - 8), row) if a.method(r)[1]), default=0)
        hi = min((a.method(r)[1] for r in range(row + 1, min(a.n_methods, row + 8) + 1) if a.method(r)[1]),
                 default=1 << 32)
        hits = [h for h in hits if lo < va + h < hi]
    return va + hits[0] if len(hits) == 1 else None


def _find_orig_in_text(a, row, pat_re):
    """在 .text 代码段里按正则匹配原版方法体，优先取邻近 MethodDef RVA 区间内的唯一命中。"""
    text = _text_sec(a)
    if not text:
        return None
    _nm, _hoff, _vsz, va, rsz, rptr = text
    seg = bytes(a.raw[rptr:rptr + rsz])
    hits = [m.start() for m in pat_re.finditer(seg)]
    if len(hits) > 1:
        lo = max((a.method(r)[1] for r in range(max(1, row - 8), row) if a.method(r)[1]), default=0)
        hi = min((a.method(r)[1] for r in range(row + 1, min(a.n_methods, row + 8) + 1) if a.method(r)[1]),
                 default=1 << 32)
        hits = [h for h in hits if lo < va + h < hi]
    return va + hits[0] if len(hits) == 1 else None


def _moved_gold_fix_edits(a, unpatch=False):
    """按当前生效元数据检查/还原 StyleId 守卫搬进 .text 末尾的函数（FieldCardViewBase.UpdateCardFrame 为原地补丁，按记录还原）。"""
    text = _text_sec(a)
    if not text:
        return []
    ms_cu = a.methods_of(TYPE_NS, TYPE_NAME)
    mbs = [(row, rva) for row, (nm, rva) in ms_cu.items() if nm == MASTER_BY_STYLE and rva]
    edits = []
    if len(mbs) == 1:
        m_row, m_rva = mbs[0]
        m_rva_off = a.m_start + (m_row - 1) * a.m_size
        if not _body_ok(a, m_rva):
            orig_rva = _find_orig_in_text(a, m_row, re.compile(rb'\x7e\x02\x28.{4}\x10\x00.{21}\x16\x2a', re.S))
            if orig_rva:
                edits.append((m_rva_off, struct.pack('<I', orig_rva)))
        elif unpatch:
            moff, mn = a.code(m_rva)
            mbody = bytes(a.raw[moff:moff + mn])
            if mbody[:len(STYLE_GUARD)] == STYLE_GUARD:
                orig_prefix = mbody[len(STYLE_GUARD):-1]
                orig_rva = _find_orig_in_text(a, m_row, re.compile(rb'\x7e' + re.escape(orig_prefix) + rb'\x2c\x02\x17\x2a\x16\x2a', re.S))
                if orig_rva:
                    edits.append((m_rva_off, struct.pack('<I', orig_rva)))
                    edits.append((moff - 1, b'\x00' * (1 + mn)))
    return edits


def _premium_fix_edits(a, unpatch=False):
    """按文件里**当前生效**的元数据（120 帧补丁会把整块元数据搬到文件末尾）处理高级异画与暗金框补丁：
    - 入口指向的方法体已经坏了：把入口指回原版方法体；
    - unpatch=True 且入口指向我们写的新函数：入口指回原版，新函数清零，代码段长度改回去。
    返回 [(偏移, 新字节)]，不用改返回 []。"""
    row, rva = _premium_row(a)
    edits = []
    zero_offs = []
    text = _text_sec(a)
    if row and rva and text:
        _name, hoff, vsz, va, _rsz, _rptr = text
        rva_off = a.m_start + (row - 1) * a.m_size          # MethodDef 行开头 4 字节就是 RVA
        callee = _callee(a)
        if not _body_ok(a, rva):
            orig = _find_orig_premium(a, row)
            if orig:
                edits.append((rva_off, struct.pack('<I', orig)))
        elif unpatch and callee is not None:
            off, n = a.code(rva)
            body = bytes(a.raw[off:off + n])
            if body[:8] == b'\x02\x28' + struct.pack('<I', callee) + b'\x10\x00':
                orig = _find_orig_premium(a, row, body[13:])
                if orig:
                    edits.append((rva_off, struct.pack('<I', orig)))
                    edits.append((off - 1, b'\x00' * (n + 1)))
                    zero_offs.append(off - 1)
    mg = _moved_gold_fix_edits(a, unpatch=unpatch)
    edits += mg
    if unpatch:
        zero_offs += [o for o, data in mg if data and not any(data)]
    if unpatch and zero_offs:
        for nm, hoff, vsz, _va, _rsz, rptr in a.sec_hdrs:
            if nm == '.reloc' or vsz <= 0:
                continue
            sec_zeros = [o for o in zero_offs if rptr <= o < rptr + vsz]
            if not sec_zeros:
                continue
            buf = bytearray(a.raw[rptr:rptr + vsz])
            for o, data in edits:
                if rptr <= o < rptr + vsz:
                    buf[o - rptr:o - rptr + len(data)] = data
            min_end = min(o - rptr for o in sec_zeros)
            end = len(buf)
            while end > min_end and buf[end - 1] == 0:
                end -= 1
            if end < vsz:
                edits.append((hoff + 8, struct.pack('<I', end)))
    return edits


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .ops import (_callee)  # noqa: E402
