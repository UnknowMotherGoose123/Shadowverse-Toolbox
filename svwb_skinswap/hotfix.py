"""卡面异画用的游戏代码补丁（HybridCLR 热更新程序集 View.bytes）。

游戏显示高级异画的人物动画时，按卡牌 ID 拼动画路径 Prefabs/Foil/{卡ID}{0|1}。卡 ID 先经过
CardUtils.ConvertStarterFullArtToNormalFullArt：原逻辑只有初始卡组的卡（卡包 81001/81002）才查 StarterCardIdMapper
换成异画卡 ID（手牌走的 ConvertStarterToCardIdInt 则不看卡包）。补丁把前者改成直接调用后者：查得到映射就换。
原版映射表里全是初始卡组的卡，所以主数据不加映射行时，行为和原版完全一样（补丁留着也无害）；
主数据给普通卡加一行“普通卡 → 异画卡”后，手牌、场上、收藏、卡牌详情都会加载异画的人物动画。

主页插画的语音包按“装备的插画 ID”加载（HomeView.SwitchSpine：LoadSoundBank("dx_home_" + ID)）。另一处补丁让这个 ID
也先经过 ConvertStarterToCardIdInt：主数据给原本没有语音的插画加一行“原插画 → 来源插画”，就会加载来源插画的语音包。
两组补丁分开判断、分开打（只用到其中一种时另一种不改）。

热更新有多份副本（安装包自带 / 游戏下载后拷出的补丁目录），游戏按版本号选一份加载，所以每份都改。
文件前 10 字节异或 0x5A，没有校验。帧率工具的补丁会把整块元数据搬到文件末尾，所以改元数据（方法入口）的那一处
每次都按文件当前生效的元数据定位、还原（_premium_fix_edits），不能只信记录里的偏移。
"""
import os
import struct

from . import gamefs      # 游戏目录的读写（手机版走 Shizuku）
from .contentmemo import by_content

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


class _Asm:
    """只读出补丁要用的部分：节表、元数据流、TypeDef/MethodDef 表。"""

    def __init__(self, plain):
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
            self.streams[r[p + 8:e].decode()] = o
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
        rd = lambda pos, n: struct.unpack_from('<H' if n == 2 else '<I', r, pos)[0]
        col = lambda n: 'H' if n == 2 else 'I'
        one = struct.Struct(f'<4x{col(sidx)}{col(sidx)}{tdor + simple(0x04)}x{col(simple(0x06))}')
        tds = r[start[0x02]:start[0x02] + rows[0x02] * sizes[0x02]]
        string = self.string
        self.types = [(string(ns), string(name), ml) for name, ns, ml in one.iter_unpack(tds)]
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
        for i in range(n):
            q = st + i * sz
            cls = rd(q, csz)
            if cls & 7 != 1:                    # 只看父项是 TypeRef 的
                continue
            if self.string(rd(q + csz, self.sidx)) != name:
                continue
            if self.typeref(cls >> 3) != (ns, tname):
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
    cur_vsz = struct.unpack_from('<I', a.raw, hoff + 8)[0]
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


import re  # noqa: E402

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
    edits += _moved_gold_fix_edits(a, unpatch=unpatch)
    if unpatch and edits:
        for nm, hoff, vsz, _va, _rsz, rptr in a.sec_hdrs:
            if nm == '.reloc' or vsz <= 0:
                continue
            buf = bytearray(a.raw[rptr:rptr + vsz])
            touched = False
            for o, data in edits:
                if rptr <= o < rptr + vsz:
                    buf[o - rptr:o - rptr + len(data)] = data
                    touched = True
            if not touched:
                continue
            end = len(buf)
            while end > 0 and buf[end - 1] == 0:
                end -= 1
            if end < vsz:
                edits.append((hoff + 8, struct.pack('<I', end)))
    return edits


# ------------------------------------------------------------------ 普卡显示为闪卡（按场景生效）
FOIL_SCENES = ('battle', 'deck', 'collection')
# 第 2 版（2026-12-08）补了两个漏掉的地方，认到第 1 版就重打：
#  1) 战斗：用户反馈「当使用天斧深渊复制随从的时候，复制出来的随从卡卡面是动态的但是卡名不是金色的」。
#     手牌数值变化（复制出来的卡改了费用/攻防）时 SetStatusHandVfx.Run 会先 HandCardView.SetName（把卡名颜色重置成普通白字），
#     再 SetPremium(卡的原 ID) —— 普通卡就是白字；卡面贴图不重载所以还是动态的。补：这里的 SetPremium 前也换成闪卡 ID。
#  2) 牌组：用户反馈「启用官方全闪卡的功能勾选查看和编辑卡组的那个选项的时候实际上没效果」。
#     游戏更新后牌组编辑 / 牌组列表 / 查看牌组 / 卡牌一览都改用 2D 卡（Card2DView，经 DeckEditCard2DHolderCreator 或
#     Card2DCreator 创建），旧的 3D 牌组卡（DeckEditCardHolder）已经没人调用，DeckEditCardCreator 只剩奖励图标在用。
#     2D 卡的卡面由 Card2DView.SetTextureAsync 按传入的卡 ID 加载，第 1 版没补；卡名金字在 DeckEditCard2DHolderCreator 里补了，
#     但随后 DeckEditCard2DHolder.SetCard → SetCardColor → Card2DView.SetGrayScale(false) 又按 view.CardId 的 FoilType
#     重新决定金字（普通卡 → 关掉），所以看起来完全没效果。补：Card2DView.SetPremium / SetGrayScale 的卡名判断、
#     SetTextureAsync 的卡面 ID 都换成闪卡 ID。view.CardId 本身不改（牌组增减、持有数都按它算），只改显示。
#     注意：2D 卡是牌组编辑、卡牌一览等界面共用的，没有办法再按界面细分。
FOIL_MAGIC_BEG = b'SVWBFOIL2'
FOIL_MAGIC_END = b'LIOWBVS2'
FOIL_MAGICS = ((b'SVWBFOIL1', b'LIOWBVS1', 1), (FOIL_MAGIC_BEG, FOIL_MAGIC_END, 2))
FOIL_VER = 2

_IL_ARG_ONE = {
    0x0E: 1, 0x0F: 1, 0x10: 1, 0x11: 1, 0x12: 1, 0x13: 1, 0x1F: 1,
    0x20: 4, 0x21: 8, 0x22: 4, 0x23: 8, 0x27: 4, 0x28: 4, 0x29: 4,
    0x6F: 4, 0x70: 4, 0x71: 4, 0x72: 4, 0x73: 4, 0x74: 4, 0x75: 4,
    0x79: 4, 0x7B: 4, 0x7C: 4, 0x7D: 4, 0x7E: 4, 0x7F: 4,
    0x80: 4, 0x81: 4, 0x8C: 4, 0x8D: 4, 0x8F: 4,
    0xA3: 4, 0xA4: 4, 0xA5: 4, 0xC2: 4, 0xC6: 4, 0xD0: 4, 0xDD: 4, 0xDE: 1,
}
_IL_SHORT_BR = set(range(0x2B, 0x38)) | {0xDE}
_IL_LONG_BR = set(range(0x38, 0x45)) | {0xDD}
_IL_ARG_FE = {0x09: 2, 0x0A: 2, 0x0B: 2, 0x0C: 2, 0x0D: 2, 0x0E: 2,
              0x06: 4, 0x07: 4, 0x15: 4, 0x16: 4, 0x19: 1, 0x1C: 4}


def _align(x, n):
    return (x + n - 1) // n * n


def _decode_il(code):
    """ECMA-335 IL 解码：返回 [(offset, bytes, kind, target_or_targets), ...]。"""
    insns = []
    i, n = 0, len(code)
    while i < n:
        op = code[i]
        if op == 0xFE:
            ln = 2 + _IL_ARG_FE.get(code[i + 1], 0)
            insns.append((i, code[i:i + ln], 'fe', None))
            i += ln
        elif op == 0x45:
            cnt = struct.unpack_from('<I', code, i + 1)[0]
            ln = 5 + 4 * cnt
            base = i + ln
            targs = [base + struct.unpack_from('<i', code, i + 5 + 4 * k)[0] for k in range(cnt)]
            insns.append((i, code[i:i + ln], 'switch', targs))
            i += ln
        elif op in _IL_SHORT_BR:
            rel = struct.unpack_from('<b', code, i + 1)[0]
            insns.append((i, code[i:i + 2], 'short', i + 2 + rel))
            i += 2
        elif op in _IL_LONG_BR:
            rel = struct.unpack_from('<i', code, i + 1)[0]
            insns.append((i, code[i:i + 5], 'long', i + 5 + rel))
            i += 5
        else:
            ln = 1 + _IL_ARG_ONE.get(op, 0)
            insns.append((i, code[i:i + ln], 'op', None))
            i += ln
    if i != n:
        raise HotfixError(f'IL 解码长度不匹配（{i} != {n}）')
    return insns


def _parse_method_blob(a, rva):
    """解析 MethodDef 指向的方法体，返回 dict(maxs, lsig, code, eh_clauses, eh_is_fat, is_tiny)。"""
    ho = a.off(rva)
    h0 = a.raw[ho]
    if h0 & 3 == 2:
        csz = h0 >> 2
        return {'is_tiny': True, 'maxs': 8, 'lsig': 0,
                'code': bytes(a.raw[ho + 1:ho + 1 + csz]), 'eh': [], 'eh_fat': False}
    if h0 & 3 != 3:
        raise HotfixError('方法头格式不认识')
    flags, maxs, csz, lsig = struct.unpack_from('<HHII', a.raw, ho)
    hs = (flags >> 12) * 4
    co = ho + hs
    code = bytes(a.raw[co:co + csz])
    eh = []
    eh_fat = False
    if flags & 8:
        eo = _align(co + csz, 4)
        ef0 = a.raw[eo]
        eh_fat = bool(ef0 & 0x40)
        if eh_fat:
            esz = struct.unpack_from('<I', a.raw, eo)[0] >> 8
            for k in range(4, esz, 24):
                fl, to, tl, ho_, hl, ft = struct.unpack_from('<IIIIII', a.raw, eo + k)
                eh.append((fl, to, tl, ho_, hl, ft))
        else:
            esz = a.raw[eo + 1]
            for k in range(4, esz, 12):
                # 小格式：Flags u16、TryOffset u16、TryLength u8、HandlerOffset u16、HandlerLength u8、Token u32（共 12 字节）
                # 2026-12-13 修：以前按 '<HIHBBI'（14 字节）读写，遇到小格式异常表的方法会读乱（以前打的补丁都是大格式，没碰到）
                fl, to, tl, ho_, hl, ft = struct.unpack_from('<HHBHBI', a.raw, eo + k)
                eh.append((fl, to, tl, ho_, hl, ft))
    return {'is_tiny': False, 'maxs': maxs, 'lsig': lsig, 'code': code,
            'eh': eh, 'eh_fat': eh_fat, 'init_locals': bool(flags & 0x10)}


def _pack_method_blob(maxs, lsig, code, eh=(), init_locals=True):
    """把 IL 和异常处理表打包成合法的 Tiny 或 4-byte aligned Fat 方法体。"""
    if not eh and len(code) < 64 and not lsig and maxs <= 8:
        return bytes([(len(code) << 2) | 2]) + code
    flags = 0x3003 | (0x0010 if init_locals else 0) | (0x0008 if eh else 0)
    hdr = struct.pack('<HHII', flags, max(maxs, 4), len(code), lsig)
    if not eh:
        return hdr + code
    pad = b'\x00' * ((4 - (len(code) % 4)) % 4)
    need_fat = any(tl > 255 or hl > 255 or to > 65535 or ho_ > 65535
                   for _, to, tl, ho_, hl, _ in eh)
    if need_fat:
        esz = 4 + 24 * len(eh)
        ebody = b''.join(struct.pack('<IIIIII', fl, to, tl, ho_, hl, ft) for fl, to, tl, ho_, hl, ft in eh)
        eh_hdr = struct.pack('<I', 0x41 | (esz << 8))
    else:
        esz = 4 + 12 * len(eh)
        ebody = b''.join(struct.pack('<HHBHBI', fl, to, tl, ho_, hl, ft) for fl, to, tl, ho_, hl, ft in eh)
        eh_hdr = struct.pack('<BBH', 0x01, esz, 0)
    return hdr + code + pad + eh_hdr + ebody


def _rewrite_il(a, rva, insertions, extra_stack=0, eh_before=False, land_before=False):
    """在指定原 IL 偏移处前插字节块，自动重算短/长分支、switch 与 EH 表，返回打包好的新方法体字节。
    insertions: {orig_off: bytes_to_insert}（不能落在任何分支或 EH 的边界内部，也不能作为分支落地目标）。
    extra_stack：插入的代码比原来多用的求值栈深度（加到 maxstack 上）。
    eh_before：插入点正好是某个异常块的边界（比如插在 catch 的第一条指令前）时，边界指向插入代码的开头，
    插入的代码归到后面那个块里（默认 False：边界跟着原指令走，插入的代码会落进前一个块的末尾）。
    land_before：插入点可以是分支落地目标，跳到那里的分支改为落在插入代码的开头（插入的代码对所有到达路径都执行；
    2026-12-13 开场立绘补丁插在三元表达式的汇合点上用）。"""
    m = _parse_method_blob(a, rva)
    insns = _decode_il(m['code'])
    ins_map = dict(insertions)
    targets = set()
    for _o, _b, kind, targ in insns:
        if kind in ('short', 'long'):
            targets.add(targ)
        elif kind == 'switch':
            targets.update(targ)
    for ioff in ins_map:
        if ioff in targets and not land_before:
            raise HotfixError(f'IL 插入点 +{ioff} 被分支直接命中')

    def land(t):
        return off_map[t] - (len(ins_map[t]) if land_before and t in ins_map else 0)

    # 用段模式重算：先记录每条指令当前长度（短跳超范围会自动升级为长跳）
    use_long = {o: False for o, _, kind, _ in insns if kind == 'short'}
    for _ in range(16):
        off_map = {}
        cur = 0
        for o, raw_b, kind, _ in insns:
            if o in ins_map:
                cur += len(ins_map[o])
            off_map[o] = cur
            if kind == 'short' and use_long[o]:
                cur += 5
            else:
                cur += len(raw_b)
        off_map[len(m['code'])] = cur
        expanded = False
        for o, raw_b, kind, targ in insns:
            if kind == 'short' and not use_long[o]:
                rel = land(targ) - (off_map[o] + 2)
                if not (-128 <= rel <= 127):
                    use_long[o] = True
                    expanded = True
        if not expanded:
            break
    else:
        raise HotfixError('IL 分支升级未收敛')

    # 写出新 IL 流
    out = bytearray()
    for o, raw_b, kind, targ in insns:
        if o in ins_map:
            out += ins_map[o]
        if kind == 'short':
            if use_long[o]:
                op2 = 0xDD if raw_b[0] == 0xDE else raw_b[0] + 0x0D
                rel = land(targ) - (off_map[o] + 5)
                out += bytes([op2]) + struct.pack('<i', rel)
            else:
                rel = land(targ) - (off_map[o] + 2)
                out += bytes([raw_b[0]]) + struct.pack('<b', rel)
        elif kind == 'long':
            rel = land(targ) - (off_map[o] + 5)
            out += bytes([raw_b[0]]) + struct.pack('<i', rel)
        elif kind == 'switch':
            base = off_map[o] + len(raw_b)
            out += raw_b[:5]
            for tg in targ:
                out += struct.pack('<i', land(tg) - base)
        else:
            out += raw_b

    # 重算 EH 表偏移
    def eh_off(o):
        return off_map[o] - (len(ins_map[o]) if eh_before and o in ins_map else 0)

    new_eh = []
    for fl, to, tl, ho_, hl, ft in m['eh']:
        nto = eh_off(to)
        ntl = eh_off(to + tl) - nto
        nho = eh_off(ho_)
        nhl = eh_off(ho_ + hl) - nho
        nft = eh_off(ft) if fl == 1 else ft
        new_eh.append((fl, nto, ntl, nho, nhl, nft))
    return _pack_method_blob(m['maxs'] + extra_stack, m['lsig'], bytes(out), new_eh, m.get('init_locals', True))


def _find_unique_method(a, ns, tn, fn, pred=None):
    hits = [(r, rva) for r, (nm, rva) in a.methods_of(ns, tn).items() if nm == fn and rva]
    if pred:
        hits = [(r, rva) for r, rva in hits if pred(r, rva)]
    if len(hits) != 1:
        raise HotfixError(f'找不到唯一的 {tn}.{fn}（找到 {len(hits)} 个）')
    return hits[0]


def _method_tok(a, ns, tn, fn):
    r, _ = _find_unique_method(a, ns, tn, fn)
    return 0x06000000 | r


def _all_method_toks(a, ns, tn, fn):
    return {0x06000000 | r for r, (nm, _rva) in a.methods_of(ns, tn).items() if nm == fn}


def _find_set_premium_insertions(a, rva, set_prem_tok, getter_toks=()):
    """HandCardViewCreator / DeckEdit / CardDetail 里调用 HandCardView.SetPremium 前压栈 cardId 后的插入点。
    getter_toks：第二个参数（bool）也可以是「ldloc/ldarg 视图; callvirt get_IsLowQuality」两条指令压的（SetStatusHandVfx，2026-12-08）。"""
    off, n = a.code(rva)
    insns = _decode_il(bytes(a.raw[off:off + n]))
    pts = []
    for idx, (o, b, _, _) in enumerate(insns):
        if b[0] in (0x28, 0x6F) and struct.unpack_from('<I', b, 1)[0] == set_prem_tok:
            prev = insns[idx - 1][1] if idx >= 1 else b''
            if (getter_toks and idx >= 3 and len(prev) == 5 and prev[0] in (0x28, 0x6F)
                    and struct.unpack_from('<I', prev, 1)[0] in getter_toks
                    and insns[idx - 2][1][0] in (0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0E, 0x11)):
                pts.append(insns[idx - 2][0])
                continue
            if idx < 2 or insns[idx - 1][1][0] not in (0x06, 0x07, 0x08, 0x09, 0x0E, 0x16, 0x17):
                raise HotfixError('SetPremium 调用参数栈与预期不一致')
            pts.append(insns[idx - 1][0])
    if not pts:
        raise HotfixError('找不到 HandCardView.SetPremium 调用点')
    return pts


def _find_after_card_id_load(a, rva, target_call_toks, nth_unsafe=1):
    """查找调用 SetTexture/SetTextureAsync 之前第 nth_unsafe 次加载 int cardId（call UnsafeGetValue 后一条指令）的位置。"""
    off, n = a.code(rva)
    insns = _decode_il(bytes(a.raw[off:off + n]))
    pts = []
    for idx, (_o, b, _, _) in enumerate(insns):
        if b[0] in (0x28, 0x6F) and struct.unpack_from('<I', b, 1)[0] in target_call_toks:
            # 从该调用向前 15 条内搜全部 call 指令，定位压入第 1 个 arg (cardId) 的位置
            calls = []
            for j in range(max(0, idx - 15), idx):
                if insns[j][1][0] == 0x28:
                    calls.append(j)
            if len(calls) < nth_unsafe:
                raise HotfixError('SetTexture 前找不到 cardId 取值调用')
            j_hit = calls[-nth_unsafe]
            pts.append(insns[j_hit + 1][0])
    if not pts:
        raise HotfixError('找不到 SetTexture 调用点')
    return pts


def _sm_movenexts(a, prefix):
    """编译器生成的 async 状态机（类型名以 prefix 开头，如 '<Run>d__'）的 MoveNext：[(行号, RVA, IL 字节)]。"""
    out = []
    for i, (_tns, tnm, ml) in enumerate(a.types):
        if not tnm.startswith(prefix):
            continue
        hi = a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1
        for r in range(ml, hi):
            nm, rva = a.method(r)
            if nm == 'MoveNext' and rva:
                o, n = a.code(rva)
                out.append((r, rva, bytes(a.raw[o:o + n])))
    return out


def _calls_any(code, toks):
    pats = [struct.pack('<I', t) for t in toks]
    return any(bytes([op]) + p in code for p in pats for op in (0x28, 0x6F))


def _tok_name(a, tok):
    """方法令牌（MethodDef 0x06 / MemberRef 0x0A）的方法名；其它返回 ''。"""
    if tok >> 24 == 0x06:
        return a.method(tok & 0xFFFFFF)[0] if 1 <= (tok & 0xFFFFFF) <= a.n_methods else ''
    if tok >> 24 != 0x0A:
        return ''
    st, sz, n, csz = a.mr
    row = tok & 0xFFFFFF
    if not 1 <= row <= n:
        return ''
    q = st + (row - 1) * sz + csz
    return a.string(struct.unpack_from('<H' if a.sidx == 2 else '<I', a.raw, q)[0])


def _foil_status_hand_point(a):
    """（2026-12-08）战斗中手牌数值变化特效 SetStatusHandVfx.Run 的状态机：先 HandCardView.SetName（卡名颜色重置成普通），
    再 SetPremium(Target.CardId, view.IsLowQuality)。复制出来的卡改了费用/攻防就会走这里，闪卡金字被刷掉。
    返回 (行号, RVA, {插入点: 无})；插入点是压完 cardId、压 view 之前。"""
    hcv_sp = _method_tok(a, TYPE_NS, 'HandCardView', 'SetPremium')
    cost = _all_method_toks(a, TYPE_NS, 'HandCardView', 'SetCost')
    lowq = _all_method_toks(a, TYPE_NS, 'HandCardView', 'get_IsLowQuality')
    if not cost or not lowq:
        raise HotfixError('找不到 HandCardView.SetCost / get_IsLowQuality')
    hits = [(r, rva) for r, rva, code in _sm_movenexts(a, '<Run>d__')
            if _calls_any(code, (hcv_sp,)) and _calls_any(code, cost)]
    if len(hits) != 1:
        raise HotfixError(f'找不到唯一的手牌数值变化特效 SetStatusHandVfx.Run（找到 {len(hits)} 个）')
    r, rva = hits[0]
    return r, rva, _find_set_premium_insertions(a, rva, hcv_sp, getter_toks=lowq)


def _foil_c2d_grayscale_points(a):
    """（2026-12-08）Card2DView.SetGrayScale(false) 末尾按 view.CardId 的 FoilType 重新决定卡名金字：
    `CardMaster.TryFindByCardId(this.CardId.UnsafeGetValue(), out m)` —— 在 UnsafeGetValue 之后插入换成闪卡 ID。
    只影响这一处卡名渐变的判断，view.CardId 不变。返回 (行号, RVA, [插入点])。"""
    row, rva = _find_unique_method(a, TYPE_NS, 'Card2DView', 'SetGrayScale')
    getid = _all_method_toks(a, TYPE_NS, 'Card2DView', 'get_CardId')
    o, n = a.code(rva)
    ins = _decode_il(bytes(a.raw[o:o + n]))
    pts = []
    for j in range(len(ins) - 5):
        b0, b1, b2, b3, b4 = (ins[j + k][1] for k in range(5))
        if not (len(b0) == 5 and b0[0] in (0x28, 0x6F) and struct.unpack_from('<I', b0, 1)[0] in getid):
            continue
        # get_CardId; stloc(.s) X; ldloca(.s) X; call UnsafeGetValue; ldloca(.s) Y; callvirt TryFindByCardId
        is_stloc = b1[0] in (0x0A, 0x0B, 0x0C, 0x0D, 0x13) or b1[:2] == b'\xFE\x0E'
        is_ldloca = lambda x: x[0] == 0x12 or x[:2] == b'\xFE\x0D'
        if not (is_stloc and is_ldloca(b2)):
            continue
        if not (len(b3) == 5 and b3[0] == 0x28
                and _tok_name(a, struct.unpack_from('<I', b3, 1)[0]) == 'UnsafeGetValue'):
            continue
        b5 = ins[j + 5][1]
        if not (is_ldloca(b4) and len(b5) == 5 and b5[0] in (0x28, 0x6F)
                and _tok_name(a, struct.unpack_from('<I', b5, 1)[0]) == 'TryFindByCardId'):
            continue
        pts.append(ins[j + 4][0])
    if len(pts) != 1:
        raise HotfixError(f'Card2DView.SetGrayScale 结构与预期不一致（找到 {len(pts)} 处卡名判断）')
    return row, rva, pts


def _foil_c2d_texture_points(a):
    """（2026-12-08）2D 卡（牌组编辑 / 牌组列表 / 查看牌组 / 卡牌一览）加载卡面：Card2DView.SetTextureAsync(anchor, int cardIdOriginal, …)
    的状态机里 `<cardId>5__N = cardIdOriginal`，之后 IsHighPremiumCard / GetCardMaterialPathByVariant / 正面图都按它取。
    在每次读 cardIdOriginal 之后插入换成闪卡 ID。返回 (行号, RVA, [插入点])。"""
    _row, stub_rva = _find_unique_method(a, TYPE_NS, 'Card2DView', 'SetTextureAsync')
    so, sn = a.code(stub_rva)
    ftoks = set()
    for _o, b, _k, _t in _decode_il(bytes(a.raw[so:so + sn])):
        if b[0] == 0x7D and len(b) == 5:
            tok = struct.unpack_from('<I', b, 1)[0]
            if tok >> 24 == 0x04 and a.field(tok & 0xFFFFFF)[0] == 'cardIdOriginal':
                ftoks.add(tok)
    if len(ftoks) != 1:
        raise HotfixError('Card2DView.SetTextureAsync 里找不到 cardIdOriginal 参数')
    ftok = ftoks.pop()
    mv = _method_tok(a, TYPE_NS, TYPE_NAME, 'GetCardMaterialPathByVariant')
    hits = []
    for r, rva, code in _sm_movenexts(a, '<SetTextureAsync>d__'):
        if b'\x7B' + struct.pack('<I', ftok) in code and _calls_any(code, (mv,)):
            hits.append((r, rva, code))
    if len(hits) != 1:
        raise HotfixError(f'找不到唯一的 Card2DView.SetTextureAsync 状态机（找到 {len(hits)} 个）')
    r, rva, code = hits[0]
    ins = _decode_il(code)
    # 只改存进 <cardId>5__N 的那一次（后面还有一次是拼出错日志用的，不动）
    pts = [ins[j + 1][0] for j, (_o, b, _k, _t) in enumerate(ins[:-1])
           if b[0] == 0x7B and struct.unpack_from('<I', b, 1)[0] == ftok and ins[j + 1][1][0] == 0x7D
           and a.field(struct.unpack_from('<I', ins[j + 1][1], 1)[0] & 0xFFFFFF)[0].startswith('<cardId>')]
    if len(pts) != 1:
        raise HotfixError(f'Card2DView.SetTextureAsync 状态机结构与预期不一致（找到 {len(pts)} 处）')
    return r, rva, pts


def _build_gp_body(a):
    """构造安全版 CardUtils.GetPremiumCardId(int cardId) 的 Tiny 方法体及自身行号：
    if (cardId > 0 && MasterData.Instance.CardMaster.FindByCardId(cardId)?.FoilType == 0)
        return Model.CardId.GetPremiumCardId(cardId);
    return cardId;"""
    gp_row, gp_rva = _find_unique_method(a, TYPE_NS, TYPE_NAME, 'GetPremiumCardId')
    gt_row, gt_rva = _find_unique_method(a, TYPE_NS, TYPE_NAME, 'GetPremiumType')
    gt_off, gt_n = a.code(gt_rva)
    gt = bytes(a.raw[gt_off:gt_off + gt_n])
    if (gt_n != 28 or gt[0] != 0x28 or gt[5] != 0x6F or gt[10:13] != b'\x0F\x00\x28'
            or gt[17] != 0x6F or gt[22] != 0x6F or gt[27] != 0x2A):
        raise HotfixError('CardUtils.GetPremiumType 结构与预期不一致')
    m_inst, m_cm, m_find, m_foil = gt[1:5], gt[6:10], gt[18:22], gt[23:27]
    gp_off, gp_n = a.code(gp_rva)
    gp_orig = bytes(a.raw[gp_off:gp_off + gp_n])
    if gp_n == 7 and gp_orig[:2] == b'\x02\x28' and gp_orig[6] == 0x2A:
        model_gp = gp_orig[2:6]
    elif gp_n == 44 and gp_orig[:6] == b'\x02\x16\x30\x02\x02\x2A':
        model_gp = gp_orig[-5:-1]
    else:
        raise HotfixError('CardUtils.GetPremiumCardId 结构与预期不一致')
    il = (b'\x02\x16\x30\x02\x02\x2A'
          + b'\x28' + m_inst + b'\x6F' + m_cm + b'\x02\x6F' + m_find
          + b'\x25\x2D\x03\x26\x02\x2A'
          + b'\x6F' + m_foil + b'\x2C\x02\x02\x2A'
          + b'\x02\x28' + model_gp + b'\x2A')
    blob = _pack_method_blob(2, 0, il, (), False)
    return gp_row, gp_rva, blob


def _find_foil_footer(a):
    """若当前 View.bytes 已打过普卡闪卡补丁，解析写入在 .reloc 末尾区域的元信息：
    返回 {'blob_off', 'blob_len', 'scene_mask', 'entries': [(row, orig_rva, new_rva)], 'at_sec_end': bool, 'ver'} 或 None。
    第 1 版、第 2 版（2026-12-08）的魔数都认，用来升级和还原。"""
    if not a.sec_hdrs:
        return None
    for beg, end, ver in FOIL_MAGICS:
        info = _find_foil_footer_one(a, beg, end)
        if info:
            info['ver'] = ver
            return info
    return None


def _find_foil_footer_one(a, FOIL_MAGIC_BEG, FOIL_MAGIC_END):
    _nm, _hoff, vsz, _va, rsz, rptr = a.sec_hdrs[-1]
    seg_end = rptr + min(len(a.raw) - rptr, max(vsz, rsz))
    # 常见情况 1：刚写完还没开 120 帧，或者先开 120 帧后打的补丁 -> 尾标签正好落在 rptr + vsz 处
    tail_pos = rptr + vsz - (len(FOIL_MAGIC_END) + 4)
    if tail_pos >= rptr and bytes(a.raw[tail_pos:tail_pos + len(FOIL_MAGIC_END)]) == FOIL_MAGIC_END:
        total_len = struct.unpack_from('<I', a.raw, tail_pos + len(FOIL_MAGIC_END))[0]
        blob_off = rptr + vsz - total_len
        if blob_off >= rptr:
            fpos = bytes(a.raw[blob_off:rptr + vsz]).rfind(FOIL_MAGIC_BEG)
            if fpos >= 0:
                meta_off = blob_off + fpos + len(FOIL_MAGIC_BEG)
                sz2, orig_vsz, mask, cnt = struct.unpack_from('<IIHH', a.raw, meta_off)
                if sz2 == total_len and cnt <= 32:
                    entries = [struct.unpack_from('<III', a.raw, meta_off + 12 + 12 * i) for i in range(cnt)]
                    return {'blob_off': blob_off, 'blob_len': total_len, 'orig_vsz': orig_vsz,
                            'scene_mask': mask, 'entries': entries, 'at_sec_end': True}
    # 情况 2：打了闪卡后又开过 120 帧（120 帧元数据加在后面），搜索 .reloc 节内唯一魔数
    pos = bytes(a.raw[rptr:seg_end]).find(FOIL_MAGIC_BEG)
    if pos >= 0:
        meta_off = rptr + pos + len(FOIL_MAGIC_BEG)
        if meta_off + 12 <= seg_end:
            total_len, orig_vsz, mask, cnt = struct.unpack_from('<IIHH', a.raw, meta_off)
            end_tag_off = meta_off + 12 + 12 * cnt
            if cnt <= 32 and end_tag_off + len(FOIL_MAGIC_END) + 4 <= seg_end:
                if bytes(a.raw[end_tag_off:end_tag_off + len(FOIL_MAGIC_END)]) == FOIL_MAGIC_END:
                    sz_end = struct.unpack_from('<I', a.raw, end_tag_off + len(FOIL_MAGIC_END))[0]
                    if sz_end == total_len:
                        blob_off = end_tag_off + len(FOIL_MAGIC_END) + 4 - total_len
                        if blob_off >= rptr:
                            entries = [struct.unpack_from('<III', a.raw, meta_off + 12 + 12 * i) for i in range(cnt)]
                            return {'blob_off': blob_off, 'blob_len': total_len, 'orig_vsz': orig_vsz,
                                    'scene_mask': mask, 'entries': entries, 'at_sec_end': False}
    return None


def _foil_scenes_from_mask(mask):
    return [sc for i, sc in enumerate(FOIL_SCENES) if (mask >> i) & 1]


def _foil_mask_from_scenes(scenes):
    s = set(scenes or ())
    m = 0
    for i, sc in enumerate(FOIL_SCENES):
        if sc in s:
            m |= (1 << i)
    return m


def _foil_unpatch_raw(raw):
    """从 raw（明文 PE bytearray）中干净脱除已安装的普卡闪卡补丁：恢复 MethodDef RVA，清零扩展块，能缩回就缩回。"""
    a = _Asm(raw)
    info = _find_foil_footer(a)
    if not info:
        return bytes(raw), False
    for row, orig_rva, new_rva in info['entries']:
        if 1 <= row <= a.n_methods:
            q = a.m_start + (row - 1) * a.m_size
            cur_rva = struct.unpack_from('<I', raw, q)[0]
            if cur_rva == new_rva or not _body_ok(a, cur_rva):
                struct.pack_into('<I', raw, q, orig_rva)
    boff, blen = info['blob_off'], info['blob_len']
    last_nm, hoff, vsz, va, rsz, rptr = a.sec_hdrs[-1]
    raw[boff:boff + blen] = b'\x00' * blen
    if info['at_sec_end']:
        pe_end = rptr + rsz
        trailer = bytes(raw[pe_end:])
        new_vsz = info['orig_vsz']
        new_rsz = _align(new_vsz, a.file_align)
        out = bytearray(raw[:rptr + new_rsz])
        if len(out) < rptr + new_rsz:
            out += b'\x00' * (rptr + new_rsz - len(out))
        out += trailer
        struct.pack_into('<I', out, hoff + 8, new_vsz)
        struct.pack_into('<I', out, hoff + 16, new_rsz)
        struct.pack_into('<I', out, a.opt + 56, _align(va + new_vsz, a.sect_align))
        return bytes(out), True
    return bytes(raw), True


def _foil_apply_raw(raw, scenes):
    """把指定 scenes 的普卡闪卡补丁写入明文 PE bytearray，返回 (new_raw, changed)。"""
    norm = tuple(sc for sc in FOIL_SCENES if sc in set(scenes or ()))
    a = _Asm(raw)
    cur_info = _find_foil_footer(a)
    if (cur_info and cur_info.get('ver') == FOIL_VER
            and tuple(_foil_scenes_from_mask(cur_info['scene_mask'])) == norm):
        # 校验当前所有记录的 MethodDef RVA 是否依然完好指向新函数
        ok = all(struct.unpack_from('<I', a.raw, a.m_start + (row - 1) * a.m_size)[0] == new_rva
                 and _body_ok(a, new_rva) for row, _o, new_rva in cur_info['entries'])
        if ok:
            return bytes(raw), False
    if cur_info:
        raw_clean, _ = _foil_unpatch_raw(bytearray(raw))
        raw = bytearray(raw_clean)
        a = _Asm(raw)
    if not norm:
        return bytes(raw), bool(cur_info)

    gp_row, gp_rva, gp_blob = _build_gp_body(a)
    gp_tok_le = struct.pack('<I', 0x06000000 | gp_row)
    call_gp = b'\x28' + gp_tok_le  # stack: [..., int cardId] -> [..., int premiumCardId]

    new_bodies = [(gp_row, gp_rva, gp_blob)]
    sel = set(norm)
    # 按方法汇总插入点，最后每个方法只改写一次（2026-12-08：牌组和收藏都要改 Card2DView 的同几个方法，不能各打一份）
    plan = {}

    def add(row, rva, pts):
        cur = plan.setdefault(row, (rva, {}))
        if cur[0] != rva:
            raise HotfixError('同一个方法的 RVA 前后不一致')
        for off, data in pts.items():
            if cur[1].get(off, data) != data:
                raise HotfixError('同一处补丁点插入内容冲突')
            cur[1][off] = data

    if 'battle' in sel:
        # 1) BattleViewUtil::GetTextureCardId(int? cardId, bool isNormalCard)
        bvu_row, bvu_rva = _find_unique_method(a, TYPE_NS, 'BattleViewUtil', 'GetTextureCardId')
        bo, bn = a.code(bvu_rva)
        bbody = bytes(a.raw[bo:bo + bn])
        if bbody[-8:-6] != b'\x0F\x00' or bbody[-6] != 0x28 or bbody[-1] != 0x2A:
            raise HotfixError('BattleViewUtil.GetTextureCardId 结构与预期不一致')
        unsafe_tok = bbody[-5:-1]
        bvu_il = b'\x0F\x00\x28' + unsafe_tok + call_gp + b'\x2A'
        new_bodies.append((bvu_row, bvu_rva, _pack_method_blob(2, 0, bvu_il, (), False)))
        # 2) HandCardViewCreator::GetOrCreateHandCard (x2) & GetOrCreateHandCardEvolve
        hcv_sp = _method_tok(a, TYPE_NS, 'HandCardView', 'SetPremium')
        for mname in ('GetOrCreateHandCard', 'GetOrCreateHandCardEvolve'):
            for row, (nm, rva) in a.methods_of(TYPE_NS, 'HandCardViewCreator').items():
                if nm == mname and rva:
                    ins = _find_set_premium_insertions(a, rva, hcv_sp)
                    add(row, rva, {p: call_gp for p in ins})
        # 3) ShowDeckCardVfx::.ctor：己方牌堆闪卡数置为 40，触发局内最高档全金卡组落牌 & 牌堆常驻金光环特效
        sd_row, sd_rva = _find_unique_method(a, TYPE_NS, 'ShowDeckCardVfx', '.ctor')
        ally_ud_tok = _method_tok(a, TYPE_NS, 'BattleView', 'get_AllyUserData')
        sdo, sdn = a.code(sd_rva)
        sd_ins = _decode_il(bytes(a.raw[sdo:sdo + sdn]))
        ally_hits = [idx for idx, (_o, b, _, _) in enumerate(sd_ins)
                     if b[0] in (0x28, 0x6F) and struct.unpack_from('<I', b, 1)[0] == ally_ud_tok]
        if (len(ally_hits) != 1 or ally_hits[0] + 2 >= len(sd_ins)
                or sd_ins[ally_hits[0] + 1][1][0] != 0x7B or sd_ins[ally_hits[0] + 2][1][0] != 0x7D):
            raise HotfixError('ShowDeckCardVfx..ctor 结构与预期不一致')
        stfld_off = sd_ins[ally_hits[0] + 2][0]
        add(sd_row, sd_rva, {stfld_off: b'\x26\x1F\x28'})  # pop; ldc.i4.s 40
        # 4) SetStatusHandVfx.Run（2026-12-08）：手牌数值变化时 SetName 把卡名重置成白字后再 SetPremium(原 ID)，
        #    复制出来的卡（天斧深渊等）一改费用/攻防金字就没了 —— 这里的 SetPremium 也换成闪卡 ID
        st_row, st_rva, st_pts = _foil_status_hand_point(a)
        add(st_row, st_rva, {p: call_gp for p in st_pts})

    def add_c2d_name():
        # Card2DView::SetPremium(int cardId) -> arg.1（2D 卡初始化时定卡名金字）
        c2_row, c2_rva = _find_unique_method(a, TYPE_NS, 'Card2DView', 'SetPremium')
        add(c2_row, c2_rva, {0: b'\x03' + call_gp + b'\x10\x01'})
        # Card2DView::SetGrayScale(false) 按 view.CardId 的 FoilType 重新决定金字（2026-12-08）
        gs_row, gs_rva, gs_pts = _foil_c2d_grayscale_points(a)
        add(gs_row, gs_rva, {p: call_gp for p in gs_pts})

    if 'deck' in sel:
        hcv_sp = _method_tok(a, TYPE_NS, 'HandCardView', 'SetPremium')
        hcv_st = _all_method_toks(a, TYPE_NS, 'HandCardView', 'SetTexture') | _all_method_toks(a, TYPE_NS, 'HandCardView', 'SetTextureAsync')
        c2_sp = _method_tok(a, TYPE_NS, 'Card2DView', 'SetPremium')
        # 1)、2) 是旧版游戏的 3D 牌组卡。2026-12-08 查：DeckEditCardHolder 已经没有任何地方调用，DeckEditCardCreator.Create
        #    只剩奖励图标（RewardIconCard）在用；保留不动（不影响，也省得已打的人行为变化），牌组界面实际靠下面 3)~5)。
        # 1) DeckEditCardCreator::Create（包含 HandCardView.SetPremium 的大预览重载）
        dc_row, dc_rva = _find_unique_method(
            a, TYPE_NS, 'DeckEditCardCreator', 'Create',
            lambda _r, rva: struct.pack('<I', hcv_sp) in bytes(a.raw[a.code(rva)[0]:a.code(rva)[0] + a.code(rva)[1]]))
        dc_pts = {p: call_gp for p in (_find_set_premium_insertions(a, dc_rva, hcv_sp)
                                       + _find_after_card_id_load(a, dc_rva, hcv_st, nth_unsafe=2))}
        add(dc_row, dc_rva, dc_pts)
        # 2) DeckEditCardHolder::SetCardStyle
        dh_row, dh_rva = _find_unique_method(a, TYPE_NS, 'DeckEditCardHolder', 'SetCardStyle')
        dh_pts = {p: call_gp for p in (_find_set_premium_insertions(a, dh_rva, hcv_sp)
                                       + _find_after_card_id_load(a, dh_rva, hcv_st, nth_unsafe=2))}
        add(dh_row, dh_rva, dh_pts)
        # 4) 2D 卡卡名金字（Card2DView.SetPremium / SetGrayScale），5) 2D 卡卡面（Card2DView.SetTextureAsync 状态机）（2026-12-08）
        add_c2d_name()
        tx_row, tx_rva, tx_pts = _foil_c2d_texture_points(a)
        add(tx_row, tx_rva, {p: call_gp for p in tx_pts})
        # 3) DeckEditCard2DHolderCreator::GetOrCreateHandCard & Initialize
        for fn in ('GetOrCreateHandCard', 'Initialize'):
            r2d, rva2d = _find_unique_method(a, TYPE_NS, 'DeckEditCard2DHolderCreator', fn)
            o2, n2 = a.code(rva2d)
            ins2 = _decode_il(bytes(a.raw[o2:o2 + n2]))
            pts2 = {ioff: call_gp for ioff, b, _, _ in ins2
                    if b[0] in (0x28, 0x6F) and struct.unpack_from('<I', b, 1)[0] == c2_sp}
            if not pts2:
                raise HotfixError(f'DeckEditCard2DHolderCreator.{fn} 中找不到 Card2DView.SetPremium')
            add(r2d, rva2d, pts2)

    if 'collection' in sel:
        # 1) CardUtils::GetCardMaterialPathByVariant(int cardId, ...) -> arg.0
        mv_row, mv_rva = _find_unique_method(a, TYPE_NS, TYPE_NAME, 'GetCardMaterialPathByVariant')
        add(mv_row, mv_rva, {0: b'\x02' + call_gp + b'\x10\x00'})
        # 2) Card2DView::SetPremium(int cardId) -> arg.1；以及 SetGrayScale 重新判断金字那处（2026-12-08，同牌组）
        add_c2d_name()
        # 3) CardDetailScreenDescPanel::SetCardInfo(int cardId, ...) -> arg.1
        sd_row, sd_rva = _find_unique_method(a, TYPE_NS, 'CardDetailScreenDescPanel', 'SetCardInfo')
        add(sd_row, sd_rva, {0: b'\x03' + call_gp + b'\x10\x01'})
        # 4) CardDetailCardView::ChangeEvolve
        hcv_st = _all_method_toks(a, TYPE_NS, 'HandCardView', 'SetTexture')
        ce_row, ce_rva = _find_unique_method(a, TYPE_NS, 'CardDetailCardView', 'ChangeEvolve')
        ce_pts = {p: call_gp for p in _find_after_card_id_load(a, ce_rva, hcv_st, nth_unsafe=2)}
        add(ce_row, ce_rva, ce_pts)
        # 5) CardDetailCardView::<SetCardAsync>d__N::MoveNext（有 EH 表，包含 HandCardView.SetPremium）
        hcv_sp = _method_tok(a, TYPE_NS, 'HandCardView', 'SetPremium')
        hcv_sp_pat = struct.pack('<I', hcv_sp)
        cd_sm = []
        for i, (_tns, tnm, ml) in enumerate(a.types):
            if tnm.startswith('<SetCardAsync>d__'):
                hi = a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1
                for r in range(ml, hi):
                    nm, rva = a.method(r)
                    if nm == 'MoveNext' and rva:
                        o_s, n_s = a.code(rva)
                        if hcv_sp_pat in bytes(a.raw[o_s:o_s + n_s]):
                            # 进一步确认属于 CardDetailCardView（同方法内有 GetCardMaterialPathByVariant 调用）
                            mv_pat = struct.pack('<I', 0x06000000 | mv_row)
                            if mv_pat in bytes(a.raw[o_s:o_s + n_s]):
                                cd_sm.append((r, rva))
        if len(cd_sm) != 1:
            raise HotfixError(f'找不到唯一的详情页 SetCardAsync 状态机（找到 {len(cd_sm)} 个）')
        sm_row, sm_rva = cd_sm[0]
        sm_pts = {p: call_gp for p in _find_set_premium_insertions(a, sm_rva, hcv_sp)}
        add(sm_row, sm_rva, sm_pts)

    for row in sorted(plan):
        rva, pts = plan[row]
        new_bodies.append((row, rva, _rewrite_il(a, rva, pts)))
    if len(new_bodies) > 32:
        raise HotfixError('普卡闪卡补丁点太多')

    # 将所有新函数体与尾部记录表打包写进 .reloc 节末尾（保留原本末尾的 NT_BUILD_STAMP）
    _last_nm, hoff, vsz, va, rsz, rptr = a.sec_hdrs[-1]
    pe_end = rptr + rsz
    if pe_end > len(raw) or len(raw) - pe_end > 4096:
        raise HotfixError('PE 结尾结构与预期不一致')
    trailer = bytes(raw[pe_end:])
    start = _align(vsz, 16)
    if start > rsz:
        raise HotfixError('最后一个节长度异常')

    buf = bytearray()
    entries = []
    for row, orig_rva, bbytes in new_bodies:
        pad_n = (_align(len(buf), 4) - len(buf))
        if pad_n:
            buf += b'\x00' * pad_n
        body_rva = va + start + len(buf)
        buf += bbytes
        entries.append((row, orig_rva, body_rva))
    buf += b'\x00' * ((_align(len(buf), 4) - len(buf)))
    footer_hdr_len = len(FOIL_MAGIC_BEG) + 12 + 12 * len(entries) + len(FOIL_MAGIC_END) + 4
    total_len = (start - vsz) + len(buf) + footer_hdr_len
    buf += FOIL_MAGIC_BEG
    buf += struct.pack('<IIHH', total_len, vsz, _foil_mask_from_scenes(norm), len(entries))
    for row, orig_rva, body_rva in entries:
        buf += struct.pack('<III', row, orig_rva, body_rva)
    buf += FOIL_MAGIC_END + struct.pack('<I', total_len)

    new_vsz = start + len(buf)
    new_rsz = _align(new_vsz, a.file_align)
    out = bytearray(raw[:rptr + start]) + buf
    out += b'\x00' * (rptr + new_rsz - len(out))
    out += trailer
    struct.pack_into('<I', out, hoff + 8, new_vsz)
    struct.pack_into('<I', out, hoff + 16, new_rsz)
    struct.pack_into('<I', out, a.opt + 56, _align(va + new_vsz, a.sect_align))

    # 在当前生效的 MethodDef 表（可能由 120 帧搬到了 .reloc，也可能在原 .text）写入新 RVA
    a2 = _Asm(out)
    for row, orig_rva, body_rva in entries:
        q = a2.m_start + (row - 1) * a2.m_size
        struct.pack_into('<I', out, q, body_rva)
    return bytes(out), True


def _foil_state(a):
    """读取当前已应用的普卡闪卡场景列表：{'foil': 'orig'|'patched'|'unknown', 'foil_scenes': [...], 'foil_why': ''}。"""
    try:
        info = _find_foil_footer(a)
        if not info:
            _build_gp_body(a)
            return {'foil': 'orig', 'foil_scenes': []}
        ok = all(struct.unpack_from('<I', a.raw, a.m_start + (row - 1) * a.m_size)[0] == new_rva
                 and _body_ok(a, new_rva) for row, _o, new_rva in info['entries'])
        # foil_ver：打的是第几版（2026-12-08 第 2 版补了战斗复制卡金字、牌组 2D 卡），旧版 core 会提示重新替换
        ver = info.get('ver', FOIL_VER)
        if not ok:
            return {'foil': 'partial', 'foil_scenes': _foil_scenes_from_mask(info['scene_mask']), 'foil_ver': ver}
        return {'foil': 'patched', 'foil_scenes': _foil_scenes_from_mask(info['scene_mask']), 'foil_ver': ver}
    except HotfixError as ex:
        return {'foil': 'unknown', 'foil_scenes': [], 'foil_why': str(ex)}


def _foil_fix_edits(raw, unpatch=False):
    """若检测到损坏的普卡闪卡入口（或 unpatch=True 且有补丁），返回修复后的新字节，否则 None。"""
    plain = _plain(raw)
    a = _Asm(plain)
    info = _find_foil_footer(a)
    if not info:
        return None
    broken = any(not _body_ok(a, struct.unpack_from('<I', a.raw, a.m_start + (row - 1) * a.m_size)[0])
                 for row, _o, _n in info['entries'])
    if unpatch or broken:
        new_plain, changed = _foil_unpatch_raw(plain)
        if changed:
            return _encode_like(raw, new_plain)
    return None



# ------------------------------------------------------------------ 一代主战者：进化时卡牌放左上角
# 随从进化时，放大的卡牌停在哪、多大，由 BattleParameter 里按屏幕比例的几组参数决定（EvolveStartPath、EvolveCardScale…）。
# 游戏按主战者的 SkinType 选：豪华皮肤（SkinType 1）用 HighRank 那组——卡牌在左上角、约半屏高，人物特写在右；
# 其它皮肤用普通那组——卡牌在中间偏左、几乎占满屏高。一代主战者的进化是全屏特写、脸在正中，普通那组会把脸挡住。
# 补丁：BattleView.GetEvolveAspectRatioSetting / GetOpponentEvolveAspectRatioSetting 开头加一段——
#   当前（我方/对方）主战者的皮肤编号在名单里，就改用豪华皮肤那组卡牌位置（我方 GetHighRankEvolveAspectRatioSetting，
#   对方 GetOpponentHighRankEvolveAspectRatioSetting——对方在屏幕上方，有自己的一组参数），其余照原逻辑。演出流程（EvolveVfx）不变，只换卡牌的位置/大小参数；名单外的主战者完全不受影响。
# 新函数体和尾部记录写在最后一个节末尾（和普卡闪卡同样的做法），MethodDef 的 RVA 指过去；还原时指回、清零。
# 第 1 版对方也用了我方那组（GetHighRankEvolveAspectRatioSetting）：对面和我用同一个皮肤、在名单里时，对面进化的卡牌
# 按我方的路径摆，看不到对面的进化动画（2026-12-06 用户反馈）。第 2 版对方改用对方那组；认到第 1 版就重打。
EVO_VER = 4                     # 3（2026-12-10）：第二处诊断补丁也记下出错时在加载的皮肤（leaderSkinId）
#                                 4（2026-12-13）：尾部记录多一份「开场立绘按皮肤自己的编号」名单（vsown，见 _vsown_bodies）
# 尾部记录的标记带着版本号（SVWBEVOC<版本>）：读回来的版本就是写的时候的 EVO_VER。
# 2026-12-11 修：版本升到 3 时标记还停在 2，读回来永远是 2 < 3，每次启动都提示「工具更新了游戏代码补丁，需要重新替换」。
EVO_MAGIC_BEG = b'SVWBEVOC%d' % EVO_VER
EVO_MAGIC_END = b'%dCOVEBWVS' % EVO_VER
EVO_MAGICS = tuple((b'SVWBEVOC%d' % v, b'%dCOVEBWVS' % v, v) for v in range(1, EVO_VER + 1))
EVO_SITES = (('GetEvolveAspectRatioSetting', 'get_AllyLeaderView', 'GetHighRankEvolveAspectRatioSetting'),
             ('GetOpponentEvolveAspectRatioSetting', 'get_OppoLeaderView', 'GetOpponentHighRankEvolveAspectRatioSetting'))
EVO_MAX_IDS = 4000


def norm_evo_ids(ids):
    out = set()
    for x in ids or ():
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if 0 < v < 0x7FFFFFFF:
            out.add(v)
    return tuple(sorted(out))[:EVO_MAX_IDS]


def _evo_find_footer(a):
    """已打的一代进化补丁的尾部记录：{'blob_off','blob_len','orig_vsz','entries':[(row, orig_rva, new_rva)],
    'ids': (...), 'at_sec_end', 'ver'}；没有返回 None。"""
    if not a.sec_hdrs:
        return None
    _nm, _hoff, vsz, _va, rsz, rptr = a.sec_hdrs[-1]
    seg_end = rptr + min(len(a.raw) - rptr, max(vsz, rsz))
    seg = bytes(a.raw[rptr:seg_end])
    for beg, end, ver in EVO_MAGICS:
        info = _evo_find_footer_one(a, seg, rptr, seg_end, vsz, beg, end, ver)
        if info:
            info['ver'] = ver
            return info
    return None


def _evo_find_footer_one(a, seg, rptr, seg_end, vsz, EVO_MAGIC_BEG, EVO_MAGIC_END, ver=1):
    # 第 4 版起头部多一个 H：开场立绘名单的个数（名单接在进化名单后面）
    hfmt = '<IIHHH' if ver >= 4 else '<IIHH'
    hlen = struct.calcsize(hfmt)
    pos = seg.find(EVO_MAGIC_BEG)
    while pos >= 0:
        meta = rptr + pos + len(EVO_MAGIC_BEG)
        if meta + hlen <= seg_end:
            hdr = struct.unpack_from(hfmt, a.raw, meta)
            total_len, orig_vsz, cnt, nids = hdr[:4]
            nvs = hdr[4] if ver >= 4 else 0
            end_tag = meta + hlen + 12 * cnt + 4 * nids + 4 * nvs
            if cnt <= 64 and end_tag + len(EVO_MAGIC_END) + 4 <= seg_end and \
                    bytes(a.raw[end_tag:end_tag + len(EVO_MAGIC_END)]) == EVO_MAGIC_END and \
                    struct.unpack_from('<I', a.raw, end_tag + len(EVO_MAGIC_END))[0] == total_len:
                fend = end_tag + len(EVO_MAGIC_END) + 4
                blob_off = fend - total_len
                if blob_off >= rptr:
                    entries = [struct.unpack_from('<III', a.raw, meta + hlen + 12 * i) for i in range(cnt)]
                    ids = struct.unpack_from('<%dI' % nids, a.raw, meta + hlen + 12 * cnt) if nids else ()
                    vsids = (struct.unpack_from('<%dI' % nvs, a.raw, meta + hlen + 12 * cnt + 4 * nids)
                             if nvs else ())
                    return {'blob_off': blob_off, 'blob_len': total_len, 'orig_vsz': orig_vsz,
                            'entries': entries, 'ids': tuple(ids), 'vsids': tuple(vsids),
                            'at_sec_end': fend == rptr + vsz}
        pos = seg.find(EVO_MAGIC_BEG, pos + 1)
    return None


def _evo_entries_ok(a, info):
    return all(struct.unpack_from('<I', a.raw, a.m_start + (row - 1) * a.m_size)[0] == new_rva
               and _body_ok(a, new_rva) for row, _o, new_rva in info['entries'])


def _evo_unpatch_raw(raw):
    """去掉一代进化补丁：MethodDef RVA 指回原函数、清零新函数块，补丁块在节末尾时把节缩回去。返回 (bytes, 是否改了)。"""
    raw = bytearray(raw)
    a = _Asm(raw)
    info = _evo_find_footer(a)
    if not info:
        return bytes(raw), False
    for row, orig_rva, new_rva in info['entries']:
        if 1 <= row <= a.n_methods:
            q = a.m_start + (row - 1) * a.m_size
            cur_rva = struct.unpack_from('<I', raw, q)[0]
            if cur_rva == new_rva or not _body_ok(a, cur_rva):
                struct.pack_into('<I', raw, q, orig_rva)
    boff, blen = info['blob_off'], info['blob_len']
    _nm, hoff, _vsz, va, rsz, rptr = a.sec_hdrs[-1]
    raw[boff:boff + blen] = b'\x00' * blen
    if info['at_sec_end']:
        trailer = bytes(raw[rptr + rsz:])
        new_vsz = info['orig_vsz']
        new_rsz = _align(new_vsz, a.file_align)
        out = bytearray(raw[:rptr + new_rsz])
        if len(out) < rptr + new_rsz:
            out += b'\x00' * (rptr + new_rsz - len(out))
        out += trailer
        struct.pack_into('<I', out, hoff + 8, new_vsz)
        struct.pack_into('<I', out, hoff + 16, new_rsz)
        struct.pack_into('<I', out, a.opt + 56, _align(va + new_vsz, a.sect_align))
        return bytes(out), True
    return bytes(raw), True


def _evo_bodies(a, ids):
    """按名单生成两个新函数体：[(MethodDef 行, 原 RVA, 新方法体)]。认不出代码抛 HotfixError。"""
    ns = 'Wizard2.View'
    bv = a.methods_of(ns, 'BattleView')
    if not bv:
        raise HotfixError('找不到 BattleView（游戏代码可能更新了）')

    def one(name):
        hits = [(r, rva) for r, (nm, rva) in bv.items() if nm == name and rva]
        if len(hits) != 1:
            raise HotfixError(f'找不到唯一的 BattleView.{name}（找到 {len(hits)} 个）')
        return hits[0]
    calc_tok = _method_tok(a, ns, 'EvolveViewAspectRatioSettings', 'CalcAspectSetting')
    idnum_tok = _method_tok(a, ns, 'BattleLeaderView', 'get_IdNumber')
    calc_pat = b'\x28' + struct.pack('<I', calc_tok)
    out = []
    for site, leader, use in EVO_SITES:
        use_row, use_rva = one(use)
        umb = _parse_method_blob(a, use_rva)
        if calc_pat not in umb['code'] or umb['eh']:
            raise HotfixError(f'BattleView.{use} 结构和预期不一样（游戏代码可能更新了）')
        use_tok = 0x06000000 | use_row
        row, rva = one(site)
        lrow, _lrva = one(leader)
        mb = _parse_method_blob(a, rva)
        code = mb['code']
        if mb['is_tiny'] or mb['eh'] or calc_pat not in code or code[-1] != 0x2A or len(code) > 0x100:
            raise HotfixError(f'BattleView.{site} 结构和预期不一样（游戏代码可能更新了，或已经打过补丁）')
        p = bytearray()
        p += b'\x02\x28' + struct.pack('<I', 0x06000000 | lrow)   # ldarg.0; call get_XxxLeaderView
        p += b'\x25\x2D\x06'                                     # dup; brtrue.s HAS
        p += b'\x26\x38'                                         # pop; br ORIG（rel32 稍后填）
        br_orig = [len(p)]
        p += b'\x00\x00\x00\x00'
        p += b'\x28' + struct.pack('<I', idnum_tok)             # HAS: call BattleLeaderView.get_IdNumber
        beqs = []
        for v in ids:
            p += b'\x25\x20' + struct.pack('<i', v) + b'\x3B'   # dup; ldc.i4 v; beq HIT
            beqs.append(len(p))
            p += b'\x00\x00\x00\x00'
        p += b'\x26\x38'                                         # pop; br ORIG
        br_orig.append(len(p))
        p += b'\x00\x00\x00\x00'
        hit = len(p)
        p += b'\x26\x02\x03\x28' + struct.pack('<I', use_tok) + b'\x2A'   # HIT: pop; ldarg.0; ldarg.1; call; ret
        orig_at = len(p)
        for at in br_orig:
            struct.pack_into('<i', p, at, orig_at - (at + 4))
        for at in beqs:
            struct.pack_into('<i', p, at, hit - (at + 4))
        blob = _pack_method_blob(max(mb['maxs'], 4), mb['lsig'], bytes(p) + code, (), mb.get('init_locals', True))
        out.append((row, rva, blob))
    return out


# ------------------------------------------------------------------ 诊断：记录开局被踢的原因
# 「未能正常跳转至已开始的对战。请返回标题画面后重返对战。」（2026-12-06/07 用户两次被踢回标题）：
# BattleTransitionSequence.StartDirectionAsync 里 try { await PrepareBattleStartAsync() } catch (Exception) { 弹这个框 }，
# 异常被 `ldfld <>7__wrap2; castclass Exception; pop` 直接丢掉，日志里什么都没有。
# 补丁：在那个 pop 前插入 `dup; call UnityEngine.Debug::LogError(object)`，把异常（类型、消息、调用栈）写进 Player.log，
# 其它行为不变。新方法体和一代进化补丁放在同一块（最后一个节末尾、同一份尾部记录），摘除/校验/修复/还原都走那套逻辑。
DIAG_TYPE_PREFIX = '<StartDirectionAsync>d__'
DIAG_LOGERROR_SIG = b'\x00\x01\x01\x1c'       # void (object)


def _diag_row(a):
    """StartDirectionAsync 状态机 MoveNext 的 (MethodDef 行, 当前 RVA)；找不到或不唯一返回 None。"""
    hits = []
    for i, (_tns, tn, ml) in enumerate(a.types):
        if not tn.startswith(DIAG_TYPE_PREFIX):
            continue
        hi = a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1
        for row in range(ml, hi):
            nm, rva = a.method(row)
            if nm == 'MoveNext' and rva:
                hits.append((row, rva))
    return hits[0] if len(hits) == 1 else None


# 第二处（2026-12-09 第四次被踢）：外层记下来的只是「空引用」。真正的原因在
# LeaderSkinSpineObject.LoadResourceAsync 里：加载 Prefabs/LeaderSkin/vs_<皮肤> → GetSkeletonDataAsync → 实例化，
# 整段包在 catch (Exception) { pop; LeaderSkinLoadLog.WriteOnLoadFailed(logPoint); UnloadResource(); return false; } 里，
# 返回 false 后 BattleStartCutin.LoadLeaderAssetAsync 把 _spineObject 置空又接着用 → 空引用 → 弹那个框。
# 同样在 pop 前插 `dup; call Debug.LogError`，把立绘加载失败的真实异常（Spine 的报错会带骨骼资源名）写进 Player.log。
DIAG2_TYPE_PREFIX = '<LoadResourceAsync>d__'


def _any_method_tok(a, tname, mname):
    """类型 tname（不管命名空间；本程序集里定义的或从别的程序集引用的）上名为 mname 的方法令牌：
    MethodDef（0x06）或 MemberRef（0x0A）。找不到或不唯一返回 None。"""
    hits = []
    for i, (_tns, tn, ml) in enumerate(a.types):
        if tn != tname:
            continue
        hi = a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1
        hits += [0x06000000 | row for row in range(ml, hi) if a.method(row)[0] == mname]
    st, sz, n, csz = a.mr
    rd = lambda pos, k: struct.unpack_from('<H' if k == 2 else '<I', a.raw, pos)[0]
    for i in range(n):
        q = st + i * sz
        cls = rd(q, csz)
        if cls & 7 == 1 and a.string(rd(q + csz, a.sidx)) == mname and a.typeref(cls >> 3)[1] == tname:
            hits.append(0x0A000000 | (i + 1))
    return hits[0] if len(hits) == 1 else None


def _diag2_site(a):
    """(MethodDef 行, RVA, 插入位置, leaderSkinId 字段令牌或 None)：立绘加载状态机里吞异常的 pop；找不到返回 None（只打第一处）。"""
    wolf = _any_method_tok(a, 'LeaderSkinLoadLog', 'WriteOnLoadFailed')
    if not wolf:
        return None
    found = []
    for i, (_tns, tn, ml) in enumerate(a.types):
        if not tn.startswith(DIAG2_TYPE_PREFIX):
            continue
        hi = a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1
        for row in range(ml, hi):
            nm, rva = a.method(row)
            if nm != 'MoveNext' or not rva:
                continue
            ins = _decode_il(_parse_method_blob(a, rva)['code'])
            for j in range(len(ins) - 3):
                if (ins[j][1] == b'\x26' and ins[j + 1][1] == b'\x02' and ins[j + 2][1][0] == 0x7B
                        and ins[j + 3][1][0] == 0x28 and struct.unpack_from('<I', ins[j + 3][1], 1)[0] == wolf):
                    # 同一个状态机里 leaderSkinId 字段（ldarg.0; ldfld 它）：出错时把在加载的皮肤也打出来
                    fld = None
                    for k in range(len(ins) - 1):
                        if ins[k][1] == b'\x02' and ins[k + 1][1][0] == 0x7B:
                            tok = struct.unpack_from('<I', ins[k + 1][1], 1)[0]
                            if tok >> 24 == 0x04:
                                try:
                                    if a.field(tok & 0xFFFFFF)[0] == 'leaderSkinId':
                                        fld = tok
                                        break
                                except HotfixError:
                                    pass
                    found.append((row, rva, ins[j][0], fld))
    return found[0] if len(found) == 1 else None


def _diag_bodies(a):
    """诊断补丁的新方法体：[(MethodDef 行, 原 RVA, 新方法体)]。认不出代码抛 HotfixError。"""
    hit = _diag_row(a)
    if not hit:
        raise HotfixError('找不到开局过场 StartDirectionAsync 的代码（游戏代码可能更新了）')
    row, rva = hit
    exc = a.typeref_tok('System', 'Exception')
    logs = a.memberref_toks('UnityEngine', 'Debug', 'LogError', DIAG_LOGERROR_SIG)
    if not exc or not logs:
        raise HotfixError('找不到 System.Exception 或 Debug.LogError（游戏代码可能更新了）')
    m = _parse_method_blob(a, rva)
    ins = _decode_il(m['code'])
    sites = [ins[j + 1][0] for j in range(len(ins) - 1)
             if ins[j][1][0] == 0x74 and len(ins[j][1]) == 5 and struct.unpack_from('<I', ins[j][1], 1)[0] == exc
             and ins[j + 1][1] == b'\x26']
    if len(sites) != 1:
        raise HotfixError(f'开局过场里吞异常的位置和预期不一样（找到 {len(sites)} 处，游戏代码可能更新了，或已经打过补丁）')
    blob = _rewrite_il(a, rva, {sites[0]: b'\x25\x28' + struct.pack('<I', logs[0])}, extra_stack=1)
    out = [(row, rva, blob)]
    s2 = _diag2_site(a)
    if s2:
        row2, rva2, at2, fld2 = s2
        # 插在 catch 的第一条指令（pop）前：eh_before 让 catch 从插入的 dup 开始，异常对象在栈上。
        # dup; call LogError（异常）；再 ldarg.0; ldfld leaderSkinId; call LogError（在加载哪个皮肤，如 vs_1203）
        code = b'\x25\x28' + struct.pack('<I', logs[0])
        if fld2:
            code += b'\x02\x7B' + struct.pack('<I', fld2) + b'\x28' + struct.pack('<I', logs[0])
        out.append((row2, rva2, _rewrite_il(a, rva2, {at2: code}, extra_stack=1, eh_before=True)))
    return out


def _diag_in(a, info):
    """尾部记录里诊断补丁的几条是不是都在（旧版只有第一处的，算没打全，下次替换会补上第二处）。"""
    hit = _diag_row(a)
    if not (info and hit):
        return False
    rows = {row for row, _o, _n in info['entries']}
    s2 = _diag2_site(a)
    return hit[0] in rows and (not s2 or s2[0] in rows)


# ------------------------------------------------------------------ 记牌器（测试，2026-12-18）
# 用户：「加一个记牌器，记录我自己打出的所有的牌，要能导出卡组和实时识别我打出了什么牌」「能不能做到开局读我的全卡组」。
# 只记自己这边的，不碰对手的信息。游戏日志里原本没有这些，所以在 View.bytes 里写两种日志（工具读 Player.log，见 cardtracker.py）：
# ① 卡组：进对战以后服务器只给牌库剩余张数，卡组内容要在选好卡组的界面上读。这些界面的方法第一个参数就是完整的 DeckInfo，
#    方法开头加 try { if (deck != null) Debug.LogError(PortalDeckUrlUtility.GetUrlFromDeck(deck)); } catch {}，
#    日志里就是一行官网卡组链接（…/deck/detail/?hash=赛制.职业.每张卡的 HashId）。出错吞掉，不影响匹配。
# ② 打出的牌：BattleLogPagePlayCardContents.Apply(清单, isAlly) 是对战里「已打出的牌」页面的数据，服务器每次回应后都会刷新
#    （BattleView.ImmediateUpdate）。我方且张数变了才写：PlayCard, CardId = 10124110, CardId = …（整份清单，按打出顺序）。
# ③ 算牌库剩余用的状态：BattleViewServerData.Update(战斗状态) 每次更新都会走到，开头写一行我方的
#    Hand <牌库张数> <回合> <先手 1/0> <换牌结束 1/0> <编号>/<卡号> … Field <编号>/<卡号> …（手牌在 Field 前，场上在后）。
#    服务器只告诉牌库还剩几张；每张牌有自己的编号，靠它分清新出现的牌是抽上来的还是效果生成的（cardtracker.Live）。
# 写日志用 Debug.Log，不能用 LogError（2026-12-18 用户：「用记牌器的时候游戏有卡顿」）：游戏里的网易崩溃组件
#    （Hunter4CSWizard2.HandleLog）收到报错级别的日志就当场算 MD5、调 CrashHunter_PostScriptDump 生成一份错误报告交给
#    上报组件，每次出牌、对手每动一下都卡，还会把这几行当错误报上去。普通级别（Log、LogWarning）它不管。
#    ③ 同一份状态会连着刷新好几次：和界面手里那份（_players）是同一个对象就不写。
# 加不了新字符串和新的局部变量表，用的都是游戏代码里现成的。和诊断补丁放在同一块尾部记录里，还原走同一套。国际服不支持。
TRK_MARK, TRK_SEP = 'PlayCard', ', CardId = '
TRK_HAND, TRK_FIELD, TRK_SP, TRK_SL = 'Hand', 'Field', ' ', '/'
TRK_STATE = ('Wizard2.View', 'BattleViewServerData', 'Update')
TRK_APPLY = ('Wizard2.View', 'BattleLogPagePlayCardContents', 'Apply')
TRK_URL = ('PortalDeckUrlUtility', 'GetUrlFromDeck')
_V, _QP = 'Wizard2.View', 'Wizard2.View.Metaverse.BattleSummary.QuickPlay'
TRK_DECKS = ((_V, 'RandomMatchView', 'UpdateViewOnDeckData', True),          # 匹配界面：打开、换模式、换卡组
             (_V, 'NtShadowbrawlView', 'UpdateViewOnDeckData', False),
             (_V, 'BattleResultLastPage', 'OnClickMatchingButton', False),   # 结算页直接再匹配
             (_V, 'PracticeBattle', 'SetDeckForUser', False),                # 练习
             (_V, 'TwoPickCardSelectView', 'UpdateDeckInfo', False),         # 2Pick 选牌
             # 2026-12-20 用户：「记牌器在广场赛中没有正常读取牌组」。乐园里的对战、大奖赛走各自的界面
             (_QP, 'RankMatchView', 'UpdateSelectedMyDeck', False),          # 乐园里的快速对战
             (_QP, 'StarterMatchView', 'UpdateSelectedMyDeck', False),
             ('Wizard2.View.Metaverse', 'UIFestivalRepresentativeMatchMenuView', 'SetSelectedDeck', False),
             (_V, 'TwoPickLobbyView', 'InitializeDeck', False),
             (_V, 'GrandprixLobbyView', 'InitializeDeck', False))
# ④ 2026-12-20 用户：「用能把手牌洗回牌堆的牌之后被洗回牌堆的牌没有正确显示，还有手牌超出上限后爆掉的牌也没被移除」。
#    只看状态推断不出爆掉的是哪张，洗回几张又抽几张（张数没变）也看不出来。服务器其实会发明细，游戏拿来播动画
#    （BattleResponseRunner.Run → BattleView 的这几个方法），开头各写一行自己这边的：
#    Card <进手牌张数> <编号>/<卡号> …  抽牌，爆掉的排在进手牌的后面（游戏自己的对战记录也是这么认的）
#    CardBack <编号>/<卡号> …           手牌回牌库
#    DeckList <编号>/<卡号>             效果塞进牌库（一张一行）
#    DeckSelect <编号>/<卡号> …         从牌库直接上场
#    场上的牌回牌库（BounceIntoDeck）没加：要改写原代码，而牌从场上不见、牌库同时变多，推断就够准。
TRK_DRAW, TRK_BACK, TRK_PUSH, TRK_PUT = 'Card', 'CardBack', 'DeckList', 'DeckSelect'


def _heap_table(a, tb):
    """0x0B～0x1B 号元数据表：(起点, 行数)。_Asm 只算到 MemberRef，后面这些补丁很少用到，用的时候再算。"""
    r = a.raw
    t = a.md + a.streams['#~']
    valid = struct.unpack_from('<Q', r, t + 8)[0]
    rows, q = [0] * 64, t + 24
    for i in range(64):
        if valid >> i & 1:
            rows[i] = struct.unpack_from('<I', r, q)[0]
            q += 4
    b, s = a.bidx, a.sidx

    def simple(x):
        return 2 if rows[x] < 0x10000 else 4

    def coded(bits, tbs):
        return 2 if max(rows[x] for x in tbs) < (1 << (16 - bits)) else 4
    mdor = coded(1, (0x06, 0x0A))
    sizes = {0x0B: 2 + coded(2, (0x04, 0x08, 0x17)) + b,
             0x0C: coded(5, (0x06, 0x04, 0x01, 0x02, 0x08, 0x09, 0x0A, 0x00, 0x0E, 0x17, 0x14, 0x11, 0x1A, 0x1B, 0x20,
                             0x23, 0x26, 0x27, 0x28, 0x2A, 0x2C, 0x2B)) + coded(3, (0x06, 0x0A)) + b,
             0x0D: coded(1, (0x04, 0x08)) + b, 0x0E: 2 + coded(2, (0x02, 0x06, 0x20)) + b,
             0x0F: 6 + simple(0x02), 0x10: 4 + simple(0x04), 0x11: b, 0x12: simple(0x02) + simple(0x14), 0x13: simple(0x14),
             0x14: 2 + s + coded(2, (0x02, 0x01, 0x1B)), 0x15: simple(0x02) + simple(0x17), 0x16: simple(0x17), 0x17: 2 + s + b,
             0x18: 2 + simple(0x06) + coded(1, (0x14, 0x17)), 0x19: simple(0x02) + 2 * mdor, 0x1A: s}
    at = a.mr[0] + a.mr[1] * a.mr[2]
    for x in range(0x0B, tb):
        at += rows[x] * sizes[x]
    return at, rows[tb]


def _sig_blob(a, tb, i):
    """StandAloneSig（0x11）/ TypeSpec（0x1B）第 i 行（从 1 起）的签名。"""
    at, n = _heap_table(a, tb)
    if not 1 <= i <= n:
        return b''
    b = a.bidx
    return a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + (i - 1) * b)[0])


def _local_sig_tok(a, blobs):
    """StandAloneSig（0x11）里内容等于 blobs 之一的局部变量表：(令牌, blob)；没有返回 None。"""
    at, n = _heap_table(a, 0x11)
    b = a.bidx
    for i in range(n):
        blob = a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + i * b)[0])
        if blob in blobs:
            return 0x11000001 + i, blob
    return None


def _generic_tok(a, generic, arg, name):
    """泛型实例 generic<arg> 上名为 name 的成员引用令牌（如 IReadOnlyList`1<BattleHandCardMpo>.get_Item）；没有返回 None。"""
    def enc(tn):
        out = []
        for row in range(1, a.tr[2] + 1):
            if a.typeref(row)[1] == tn:
                v = row << 2 | 1
                out.append(bytes([v]) if v < 0x80 else struct.pack('>H', v | 0x8000) if v < 0x4000 else struct.pack('>I', v | 0xC0000000))
        return out
    want = {b'\x15\x12' + g + b'\x01\x12' + x for g in enc(generic) for x in enc(arg)}
    at, n = _heap_table(a, 0x1B)
    b = a.bidx
    specs = {i + 1 for i in range(n) if a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + i * b)[0]) in want}
    st, sz, cnt, csz = a.mr
    for i in range(cnt):
        q = st + i * sz
        cls = struct.unpack_from('<H' if csz == 2 else '<I', a.raw, q)[0]
        if cls & 7 == 4 and cls >> 3 in specs \
                and a.string(struct.unpack_from('<H' if a.sidx == 2 else '<I', a.raw, q + csz)[0]) == name:
            return 0x0A000001 + i
    return None


def _method_sig(a, row):
    q = a.m_start + (row - 1) * a.m_size + 8 + a.sidx
    return a.blob(struct.unpack_from('<H' if a.bidx == 2 else '<I', a.raw, q)[0])


def _tracker_decks(a):
    """要插「写卡组链接」的方法 [(MethodDef 行, RVA)] 和 GetUrlFromDeck 的令牌。第一个参数必须就是 DeckInfo。"""
    url = [r for r, (nm, rva) in a.methods_of('Wizard2.View', TRK_URL[0]).items() if nm == TRK_URL[1] and rva]
    if len(url) != 1:
        raise HotfixError('找不到卡组转链接的代码 GetUrlFromDeck（游戏代码可能更新了）')
    us = _method_sig(a, url[0])                   # 00 01 0e <DeckInfo>：静态、1 个参数、返回 string
    if us[:3] != b'\x00\x01\x0e' or us[3:4] != b'\x12':
        raise HotfixError('GetUrlFromDeck 的参数和预期不一样（游戏代码可能更新了）')
    out = []
    for ns, tn, mn, must in TRK_DECKS:
        hit = [(r, rva) for r, (nm, rva) in a.methods_of(ns, tn).items()
               if nm == mn and rva and _method_sig(a, r)[:1] == b'\x20' and _method_sig(a, r)[3:].startswith(us[3:])]
        if len(hit) == 1:
            out.append(hit[0])
        elif must:
            raise HotfixError(f'找不到匹配界面显示卡组的代码 {tn}.{mn}（游戏代码可能更新了）')
    return out, 0x06000000 | url[0]


def _tracker_apply_row(a):
    hit = [(r, rva) for r, (nm, rva) in a.methods_of(*TRK_APPLY[:2]).items() if nm == TRK_APPLY[2] and rva]
    return hit[0] if len(hit) == 1 else None


def _guarded(a, rva, body, exc, extra_lsig=0, stack=4):
    """在方法最前面加一段 try { body } catch (Exception) { }，原方法体整段跟在后面（分支都是相对的，不用改）。
    body 里跳到自己末尾就是结束。"""
    m = _parse_method_blob(a, rva)
    if extra_lsig and m['lsig']:
        # 只能换成前面几项和原来完全一样、后面多出几个的表（原代码用的序号不变）
        old, new = _sig_blob(a, 0x11, m['lsig'] & 0xFFFFFF), _sig_blob(a, 0x11, extra_lsig & 0xFFFFFF)
        if not (len(old) > 2 and old[0] == new[0] == 7 and new[2:].startswith(old[2:])):
            raise HotfixError('方法原来的局部变量和要换的表对不上')
    t = len(body) + 2                              # try：body; leave.s 原代码
    pre = body + b'\xde\x03' + b'\x26\xde\x00'     # catch：pop; leave.s 原代码
    eh = [(0, 0, t, t, 3, exc)] + [(fl, to + len(pre), tl, ho + len(pre), hl, ft) for fl, to, tl, ho, hl, ft in m['eh']]
    return _pack_method_blob(max(m['maxs'], stack), extra_lsig or m['lsig'], pre + m['code'], eh, m.get('init_locals', True))


def _tracker_state_row(a):
    hit = [(r, rva) for r, (nm, rva) in a.methods_of(*TRK_STATE[:2]).items()
           if nm == TRK_STATE[2] and rva and _method_sig(a, r)[:4] == b'\x20\x01\x01\x12']
    return hit[0] if len(hit) == 1 else None


def _tracker_state_body(a, exc, i4, log, concat, tostr):
    """③ 那一行状态的新方法体 (行, RVA, 方法体)。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    hit = _tracker_state_row(a)
    strs = _us_tokens(a, (TRK_HAND, TRK_FIELD, TRK_SP, TRK_SL))
    P, H, F = 'BattleStatePlayerMpo', 'BattleHandCardMpo', 'BattleFieldCardMpo'
    tok = {k: _any_method_tok(a, t, k) for t, ks in ((P, ('get_DeckCount', 'get_Turn', 'get_IsFirstSide', 'get_IsEndMulligan',
                                                          'get_HandCards', 'get_FieldCards')), ('BattleRootMpo', ('Players',)))
           for k in ks}
    lists = []
    for getter, t in (('get_HandCards', H), ('get_FieldCards', F)):
        lists.append((tok[getter], _generic_tok(a, 'IReadOnlyCollection`1', t, 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', t, 'get_Item'),
                      _any_method_tok(a, t, 'get_UniqueId'), _any_method_tok(a, t, 'get_CardId')))
    box = {}
    for row in range(1, a.tr[2] + 1):
        if a.typeref(row)[1] in ('CardId', 'BattleCardUniqueId'):
            box.setdefault(a.typeref(row)[1], 0x01000000 | row)
    loc = _local_sig_tok(a, (b'\x07\x02\x08\x0e',))                          # 0 = int，1 = string
    if not (hit and loc and len(strs) == 4 and len(box) == 2 and all(tok.values()) and all(all(x) for x in lists)):
        raise HotfixError('找不到对战状态的代码或它用到的类型（游戏代码可能更新了）')
    row, rva = hit
    # 原代码第一句：this._players = root.Players（ldarg.0; ldarg.1; ldfld Players; stfld _players）
    ins = [x[1] for x in _decode_il(_parse_method_blob(a, rva)['code'])[:4]]
    held = struct.unpack_from('<I', ins[3], 1)[0] if ([x[:1] for x in ins] == [b'\x02', b'\x03', b'\x7b', b'\x7d']
                                                      and ins[2][1:] == T(tok['Players'])) else 0
    if held >> 24 != 0x04:
        raise HotfixError('对战状态更新的代码和预期不一样（游戏代码可能更新了）')
    code, fix, lab = bytearray(), [], {}

    def br(op, label):                                                        # 一律用长跳转
        code.extend(bytes([op]) + b'\0\0\0\0')
        fix.append((len(code), label))
    me = b'\x03\x7b' + T(tok['Players']) + b'\x16\x9a'                         # root.Players[0]：自己
    cat = b'\x6f' + T(tostr) + b'\x28' + T(concat) + b'\x0b'                     # .ToString(); Concat(3); stloc.1

    def add(sep, value, boxtok):                                              # s = s + sep + value
        code.extend(b'\x07\x72' + T(strs[sep]) + value + b'\x8c' + T(boxtok) + cat)
    code += b'\x03'; br(0x39, 'end')
    code += b'\x03\x7b' + T(tok['Players']); br(0x39, 'end')
    code += b'\x02\x7b' + T(held) + b'\x03\x7b' + T(tok['Players']); br(0x3B, 'end')      # this._players == root.Players
    code += b'\x72' + T(strs[TRK_HAND]) + b'\x0b'
    for g in ('get_DeckCount', 'get_Turn', 'get_IsFirstSide', 'get_IsEndMulligan'):
        add(TRK_SP, me + b'\x6f' + T(tok[g]), i4)
    for k, (lst, cnt, item, uid, cid) in enumerate(lists):
        if k:
            code += b'\x07\x72' + T(strs[TRK_SP]) + b'\x72' + T(strs[TRK_FIELD]) + b'\x28' + T(concat) + b'\x0b'
        code += me + b'\x6f' + T(lst); br(0x39, f'done{k}')                   # 没有这个清单就跳过
        code += b'\x16\x0a'; br(0x38, f'cond{k}')
        lab[f'loop{k}'] = len(code)
        one = me + b'\x6f' + T(lst) + b'\x06\x6f' + T(item)
        add(TRK_SP, one + b'\x6f' + T(uid), box['BattleCardUniqueId'])
        add(TRK_SL, one + b'\x6f' + T(cid), box['CardId'])
        code += b'\x06\x17\x58\x0a'
        lab[f'cond{k}'] = len(code)
        code += b'\x06' + me + b'\x6f' + T(lst) + b'\x6f' + T(cnt); br(0x3F, f'loop{k}')
        lab[f'done{k}'] = len(code)
    code += b'\x07\x28' + T(log)
    lab['end'] = len(code)
    for at, label in fix:
        struct.pack_into('<i', code, at - 4, lab[label] - at)
    return row, rva, _guarded(a, rva, bytes(code), exc, extra_lsig=loc[0], stack=6)


def _sig_locals(blob):
    """局部变量表里每一项的类型字节；碰到没见过的写法返回 None。"""
    def num(i):
        x = blob[i]
        return (x, i + 1) if x < 0x80 else ((x & 0x3F) << 8 | blob[i + 1], i + 2) if x < 0xC0 else (0, i + 4)

    def skip(i):
        x = blob[i]
        if 1 <= x <= 0x0E or x in (0x18, 0x19, 0x1C):
            return i + 1
        if x in (0x11, 0x12, 0x13, 0x1E):
            return num(i + 1)[1]
        if x in (0x0F, 0x10, 0x1D, 0x45):
            return skip(i + 1)
        if x == 0x15:
            i = skip(i + 1)
            n, i = num(i)
            for _ in range(n):
                i = skip(i)
            return i
        raise ValueError(hex(x))
    try:
        if blob[0] != 7:
            return None
        n, i = num(1)
        out = []
        for _ in range(n):
            j = skip(i)
            out.append(bytes(blob[i:j]))
            i = j
        return out
    except (ValueError, IndexError):
        return None


def _tracker_extra(a, build=True):
    """记牌器在 2026-12-20 加的几处 [(MethodDef 行, 原 RVA, 新方法体或 None, 必须有)]：
    广场赛的卡组、抽牌、回牌库、塞进牌库、从牌库上场。每处单独认，认不出就不加（只是少一项记录，不影响别的）。
    build=False 只认位置和要用的引用，不看方法体：已经打过补丁的代码也能用，查装没装全。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    one = lambda t, n, ns='UnityEngine', sig=None: (a.memberref_toks(ns, t, n, sig) or [0])[0]         # noqa: E731
    exc, i4 = a.typeref_tok('System', 'Exception'), a.typeref_tok('System', 'Int32')
    log, concat, tostr = one('Debug', 'Log', sig=DIAG_LOGERROR_SIG), one('String', 'Concat', 'System', b'\x00\x03\x0e\x0e\x0e\x0e'), one('Object', 'ToString', 'System', b'\x20\x00\x0e')
    strs = _us_tokens(a, (TRK_DRAW, TRK_BACK, TRK_PUSH, TRK_PUT, TRK_SP, TRK_SL))
    loc2 = _local_sig_tok(a, (b'\x07\x02\x08\x0e',))                          # 0 = int，1 = string
    box = ('CardId', 'BattleCardUniqueId')
    if not (exc and i4 and log and concat and tostr and loc2):
        return []
    url = [r for r, (nm, rva) in a.methods_of('Wizard2.View', TRK_URL[0]).items() if nm == TRK_URL[1] and rva]
    if len(url) != 1:
        return []
    say = b'\x28' + T(0x06000000 | url[0]) + b'\x28' + T(log)                    # Debug.Log(GetUrlFromDeck(栈顶的卡组))
    cat = b'\x6f' + T(tostr) + b'\x28' + T(concat)                              # .ToString(); Concat(3)
    di = _method_sig(a, url[0])[3:]                                            # DeckInfo 的类型字节（12 xx）
    out = []

    def find(ns, tn, mn, head):
        hit = [(r, rva) for r, (nm, rva) in a.methods_of(ns, tn).items() if nm == mn and rva and _method_sig(a, r).startswith(head)]
        return hit[0] if len(hit) == 1 else None

    def add(hit, make, must=True):
        """make(行) 返回 (方法开头的代码, 局部变量表或 0)；抛异常 = 认不出。"""
        if not hit:
            return
        row, rva = hit
        try:
            code, lsig = make(row)
            body = _guarded(a, rva, code, exc, extra_lsig=lsig, stack=6) if build else None
        except (HotfixError, TypeError, IndexError, struct.error):
            return
        out.append((row, rva, body, must))

    def boxed(tok):
        """取出来的值装箱用的类型：按成员引用写明的返回值认（有的卡号是 int，有的是 CardId）。"""
        q = a.mr[0] + ((tok & 0xFFFFFF) - 1) * a.mr[1] + a.mr[3] + a.sidx
        sg = a.blob(struct.unpack_from('<H' if a.bidx == 2 else '<I', a.raw, q)[0])
        rt = sg[1:] if sg[:1] == b'\x06' else sg[2:]         # 字段 06 <类型>；方法 20 00 <类型>
        if rt[:1] == b'\x08':
            return T(i4)
        ref = rt[1:] + b'\0\0\0'
        v = ref[0] if ref[0] < 0x80 else (ref[0] & 0x3F) << 8 | ref[1]
        if rt[:1] != b'\x11' or v & 3 != 1 or a.typeref(v >> 2)[1] not in box:
            raise HotfixError('编号或卡号的类型和预期不一样')
        return T(0x01000000 | v >> 2)

    def need(*toks):
        if not all(toks):
            raise HotfixError('缺少引用')
        return toks[0] if len(toks) == 1 else toks

    # ---- 广场赛（报名页）：UpdateDecks 里按登记的编号找卡组的那个小函数，找到的就是登记的
    def entry(row):
        m = _parse_method_blob(a, a.method(row)[1])
        c = m['code'][-15:]                        # ldarg1; ldfld DeckId; ldarg0; ldfld selectedDeckId; ceq; ret
        if not (c[0] == 0x03 and c[1] == 0x7B and c[6] == 0x02 and c[7] == 0x7B and c[12:] == b'\xfe\x01\x2a'):
            raise HotfixError('和预期不一样')
        tail = b'\x03' + say
        return b'\x03\x2c' + bytes([14 + len(tail)]) + c[:12] + b'\x33' + bytes([len(tail)]) + tail, 0
    hits = [(r, rva) for i, (_ns, tn, ml) in enumerate(a.types) if tn.startswith('<>c__DisplayClass')
            for r in range(ml, a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1)
            for nm, rva in (a.method(r),) if rva and nm == '<UpdateDecks>b__0' and _method_sig(a, r) == b'\x20\x01\x02' + di]
    add(hits[0] if len(hits) == 1 else None, entry)
    # ---- 私人广场赛：UpdateDeckSlot(第几格, 卡组, 要几副)
    add(find('Wizard2.View.Metaverse', 'PrivateLobbyTournamentMainPage', 'UpdateDeckSlot', b'\x20\x03\x01\x08' + di + b'\x08'),
        lambda row: (b'\x04\x2c' + bytes([1 + len(say)]) + b'\x04' + say, 0))

    # ---- 广场赛打到一半：每轮之间的进度页带着自己登记的卡组
    def progress(row):
        cnt, item = need(_generic_tok(a, 'IReadOnlyCollection`1', 'DeckInfo', 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', 'DeckInfo', 'get_Item'))
        sig = _method_sig(a, row)
        want = sig.find(di)                        # 第 8 个参数 IReadOnlyList<DeckInfo>
        if want < 0 or sig[1] != 13:
            raise HotfixError('和预期不一样')
        code, at = b'', b'\x0e\x08'
        for k in (2, 1, 0):                        # 从后往前拼：张数不够就跳到末尾
            n = bytes([0x16 + k])
            code = at + b'\x6f' + T(cnt) + n + b'\x31' + bytes([len(at) + 6 + len(say) + len(code)]) + at + n + b'\x6f' + T(item) + say + code
        return at + b'\x2c' + bytes([len(code)]) + code, 0
    add(find('Wizard2.View', 'TournamentProgressViewData', '.ctor', b'\x20'), progress)

    # ---- 一行写整份清单：s = 开头 [+ 张数]; for (i…) s += " " + 编号 + "/" + 卡号
    def line(mark, lst, only, num, cnt, item, uid, cid):
        need(cnt, item, uid, cid, strs.get(mark), strs.get(TRK_SP), strs.get(TRK_SL))
        one_ = lst + b'\x06\x6f' + T(item)
        head = b'\x72' + T(strs[mark]) + b'\x0b'
        if num:
            head += b'\x07\x72' + T(strs[TRK_SP]) + num + b'\x8c' + T(i4) + cat + b'\x0b'
        loop = (b'\x07\x72' + T(strs[TRK_SP]) + one_ + b'\x6f' + T(uid) + b'\x8c' + boxed(uid) + cat
                + b'\x72' + T(strs[TRK_SL]) + one_ + b'\x6f' + T(cid))
        # 上面栈里是 s+" "+编号 和 "/"，再拼卡号
        loop += b'\x8c' + boxed(cid) + cat + b'\x0b' + b'\x06\x17\x58\x0a'
        cond = b'\x06' + lst + b'\x6f' + T(cnt)
        code = head + b'\x16\x0a' + b'\x38' + struct.pack('<i', len(loop)) + loop + cond + b'\x3f' + struct.pack('<i', -(len(loop) + len(cond) + 5)) + b'\x07\x28' + T(log)
        pre = only and only + b'\x39' + struct.pack('<i', len(lst) + 5 + len(code))
        return (pre or b'') + lst + b'\x39' + struct.pack('<i', len(code)) + code, loc2[0]
    H, F = 'BattleHandCardMpo', 'BattleFieldCardMpo'
    hand = lambda: (_generic_tok(a, 'IReadOnlyCollection`1', H, 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', H, 'get_Item'),   # noqa: E731
                    _any_method_tok(a, H, 'get_UniqueId'), _any_method_tok(a, H, 'get_CardId'))
    add(find('Wizard2.View', 'BattleView', 'DrawCardOpen', b'\x20\x04\x01\x15'), lambda row: line(TRK_DRAW, b'\x03', None, b'\x04', *hand()))
    add(find('Wizard2.View', 'BattleView', 'DrawShakdow', b'\x20\x05\x01\x02\x15'), lambda row: line(TRK_DRAW, b'\x04', b'\x03', b'\x05', *hand()))
    add(find('Wizard2.View', 'BattleView', 'PutCardFromDeck', b'\x20\x07\x01\x15'), lambda row: line(
        TRK_PUT, b'\x03', b'\x04', None, _generic_tok(a, 'List`1', F, 'get_Count'), _generic_tok(a, 'List`1', F, 'get_Item'),
        _any_method_tok(a, F, 'get_UniqueId'), _any_method_tok(a, F, 'get_CardId')))

    def target(row):
        """第一个参数 List<Target> 的 (类型字节, Target 的类型字节, 清单的成员, Target 的成员)。同名的 Target 有几十个，按引用编号认。"""
        sig = _method_sig(a, row)
        el = (_sig_locals(b'\x07\x01' + sig[3:]) or [b''])[0]
        at = el.find(b'\x01\x12')
        if el[:2] != b'\x15\x12' or at < 0:
            raise HotfixError('和预期不一样')
        return el, el[at + 1:], _members_of(a, spec=el), _members_of(a, ref=el[at + 2:])

    def back(row):
        _el, _t, lm, tm = target(row)
        return line(TRK_BACK, b'\x03', b'\x04', None, lm.get('get_Count'), lm.get('get_Item'), tm.get('get_UniqueId'), tm.get('get_CardId'))
    add(find('Wizard2.View', 'BattleView', 'ReturnDeck', b'\x20\x02\x01\x15'), back)

    # ---- 一张一行：这个清单在游戏代码里只有枚举器的引用，借现成的带枚举器的局部变量表（原方法没有局部变量）
    def push(row):
        _el, t, lm, tm = target(row)
        tail, hit = b'\x01' + t, None
        for i in range(1, _heap_table(a, 0x11)[1] + 1):
            blob = _sig_blob(a, 0x11, i)
            ls = _sig_locals(blob) or [] if tail in blob else []
            hit = next(((i, k, x) for k, x in enumerate(ls) if x[:2] == b'\x15\x11' and x.endswith(tail)), None)
            if hit:
                break
        if not hit:
            raise HotfixError('没有能用的局部变量表')
        em = _members_of(a, spec=hit[2])
        uid, cid = need(tm.get('get_UniqueId'), tm.get('CardId'))
        need(lm.get('GetEnumerator'), em.get('get_Current'), em.get('MoveNext'), strs.get(TRK_PUSH), strs.get(TRK_SP), strs.get(TRK_SL))
        cur = b'\x12' + bytes([hit[1]])
        val = cur + b'\x28' + T(em['get_Current'])
        loop = (b'\x72' + T(strs[TRK_PUSH]) + b'\x72' + T(strs[TRK_SP]) + val + b'\x6f' + T(uid) + b'\x8c' + boxed(uid) + cat
                + b'\x72' + T(strs[TRK_SL]) + val + b'\x7b' + T(cid) + b'\x8c' + boxed(cid) + cat + b'\x28' + T(log))
        cond = cur + b'\x28' + T(em['MoveNext'])
        code = (b'\x03\x6f' + T(lm['GetEnumerator']) + b'\x13' + bytes([hit[1]]) + b'\x38' + struct.pack('<i', len(loop)) + loop
                + cond + b'\x3a' + struct.pack('<i', -(len(loop) + len(cond) + 5)))
        return (b'\x04\x39' + struct.pack('<i', 6 + len(code)) + b'\x03\x39' + struct.pack('<i', len(code)) + code), 0x11000000 | hit[0]
    add(find('Wizard2.View', 'BattleView', 'PushDeckQueue', b'\x20\x04\x01\x15'), push, must=False)
    return out


def _members_of(a, spec=None, ref=None):
    """泛型实例（类型字节）或被引用类型（引用编号的压缩写法）上现成的成员引用 {名字: 令牌}。"""
    st, sz, cnt, csz = a.mr
    if spec is not None:
        at, n = _heap_table(a, 0x1B)
        b = a.bidx
        own = {i + 1 << 3 | 4 for i in range(n) if a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + i * b)[0]) == spec}
    else:
        v = ref[0] if ref[0] < 0x80 else (ref[0] & 0x3F) << 8 | ref[1] if ref[0] < 0xC0 else struct.unpack('>I', ref[:4])[0] & 0x1FFFFFFF
        if v & 3 != 1:
            return {}
        own = {v >> 2 << 3 | 1}
    out = {}
    for i in range(cnt):
        q = st + i * sz
        if struct.unpack_from('<H' if csz == 2 else '<I', a.raw, q)[0] in own:
            out.setdefault(a.string(struct.unpack_from('<H' if a.sidx == 2 else '<I', a.raw, q + csz)[0]), 0x0A000001 + i)
    return out


def _tracker_bodies(a):
    """记牌器的新方法体：[(MethodDef 行, 原 RVA, 新方法体)]。认不出代码抛 HotfixError。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    exc = a.typeref_tok('System', 'Exception')
    i4 = a.typeref_tok('System', 'Int32')
    logs = a.memberref_toks('UnityEngine', 'Debug', 'Log', DIAG_LOGERROR_SIG)
    concat = a.memberref_toks('System', 'String', 'Concat', b'\x00\x03\x0e\x0e\x0e\x0e')
    tostr = a.memberref_toks('System', 'Object', 'ToString', b'\x20\x00\x0e')
    strs = _us_tokens(a, (TRK_MARK, TRK_SEP))
    if not (exc and i4 and logs and concat and tostr) or len(strs) != 2:
        raise HotfixError('游戏代码里缺少记牌器要用的方法或字符串（游戏代码可能更新了）')
    out = []
    decks, url = _tracker_decks(a)
    for row, rva in decks:
        # ldarg.1; brfalse.s 末尾; ldarg.1; call GetUrlFromDeck; call LogError
        out.append((row, rva, _guarded(a, rva, b'\x03\x2c\x0b\x03\x28' + T(url) + b'\x28' + T(logs[0]), exc)))
    ap = _tracker_apply_row(a)
    if not ap:
        raise HotfixError('找不到「已打出的牌」的代码（游戏代码可能更新了）')
    row, rva = ap
    m = _parse_method_blob(a, rva)
    ins = _decode_il(m['code'])
    # 原代码：if (isAlly) this.Ally = list; else this.Oppo = list;
    if ([x[1][:1] for x in ins] != [b'\x04', b'\x2c', b'\x02', b'\x03', b'\x7d', b'\x2a', b'\x02', b'\x03', b'\x7d', b'\x2a']
            or a.field(struct.unpack_from('<I', ins[4][1], 1)[0] & 0xFFFFFF)[0] != 'CardIdAndStyleIdsAlly'):
        raise HotfixError('「已打出的牌」的代码和预期不一样（游戏代码可能更新了，或已经打过补丁）')
    fld = ins[4][1][1:]
    # 清单元素类型 ValueTuple<int,int> 和它的 Item1：从按费用排列表的 UpdateCards 里取
    elem = item1 = None
    for r, (nm, rv) in a.methods_of('Wizard2.View', 'BattleLogHistoryItemListByCost').items():
        if nm != 'UpdateCards' or not rv:
            continue
        ui = _decode_il(_parse_method_blob(a, rv)['code'])
        for k, x in enumerate(ui):
            if x[1][:1] == b'\xa3' and elem is None:
                elem = x[1][1:]
                item1 = next((y[1][1:] for y in ui[k:k + 14] if y[1][:1] == b'\x7b' and y[1][4] == 0x0A), None)
    loc = _local_sig_tok(a, (b'\x07\x02\x0e\x08', b'\x07\x02\x08\x0e'))
    if not (elem and item1 and loc):
        raise HotfixError('认不出「已打出的牌」清单的格式（游戏代码可能更新了）')
    sv, iv = (0, 1) if loc[1][2] == 0x0E else (1, 0)
    ld, st = lambda i: bytes([0x06 + i]), lambda i: bytes([0x0A + i])        # noqa: E731
    code, fix = bytearray(), []

    def br(op, label):
        code.extend(bytes([op]) + b'\0')
        fix.append((len(code), label))
    lab = {}
    n_list = b'\x03\x8e\x69'                                                # ldarg.1; ldlen; conv.i4
    code += b'\x04'; br(0x2C, 'end')                                         # 对手的不写
    code += b'\x03'; br(0x2C, 'end')
    code += b'\x02\x7b' + fld; br(0x2C, 'log')                               # 第一次（新的一局）
    code += b'\x02\x7b' + fld + b'\x8e\x69' + n_list; br(0x2E, 'end')        # 张数没变
    lab['log'] = len(code)
    code += b'\x72' + T(strs[TRK_MARK]) + st(sv) + b'\x16' + st(iv); br(0x2B, 'cond')
    lab['loop'] = len(code)
    code += (ld(sv) + b'\x72' + T(strs[TRK_SEP]) + b'\x03' + ld(iv) + b'\xa3' + elem + b'\x7b' + item1 + b'\x8c' + T(i4)
             + b'\x6f' + T(tostr[0]) + b'\x28' + T(concat[0]) + st(sv) + ld(iv) + b'\x17\x58' + st(iv))
    lab['cond'] = len(code)
    code += ld(iv) + n_list; br(0x32, 'loop')
    code += ld(sv) + b'\x28' + T(logs[0])
    lab['end'] = len(code)
    for at, label in fix:
        struct.pack_into('<b', code, at - 1, lab[label] - at)
    out.append((row, rva, _guarded(a, rva, bytes(code), exc, extra_lsig=loc[0], stack=6)))
    out.append(_tracker_state_body(a, exc, i4, logs[0], concat[0], tostr[0]))
    out += [x[:3] for x in _tracker_extra(a)]
    return out


def _tracker_in(a, info):
    return _tracker_state(a, info) == 'new'


def _tracker_state(a, info):
    """尾部记录里的记牌器：'' 没有 / 'new' / 'part' = v2.6.5～2.6.7 的（能用，没有抽牌、回牌库的明细，不认广场赛的卡组）/
    'old' = 用 LogError 写日志的旧补丁（v2.6.4），会让游戏卡顿、触发错误上报，要换掉。"""
    ap, sr = _tracker_apply_row(a), _tracker_state_row(a)
    if not (info and ap and sr):
        return ''
    rows = {row for row, _o, _n in info['entries']}
    try:
        decks = [r for r, _v in _tracker_decks(a)[0]]
        if not (ap[0] in rows and sr[0] in rows and any(r in rows for r in decks)):
            return ''
        err = {struct.pack('<I', t) for t in a.memberref_toks('UnityEngine', 'Debug', 'LogError', DIAG_LOGERROR_SIG)}
        if any(x[1][:1] == b'\x28' and x[1][1:] in err for x in _decode_il(_parse_method_blob(a, sr[1])['code'])):
            return 'old'
        return 'new' if all(r in rows for r in decks + [x[0] for x in _tracker_extra(a, build=False) if x[3]]) else 'part'
    except HotfixError:
        return ''


# ------------------------------------------------------------------ 一代主战者「进化后立绘」
# 2026-12-08 用户：「圣辉女剑士在一代里有两套立绘，进化后头盔面罩是抬起来的；现在换进二代后，进化后还是进化前的样子」。
# 二代游戏没有进化后换动作/换皮肤的机制：LeaderSkinSpineObject 写死播 00_idle 等名字，只在加载时按语言 SetSkin；
# Spine 切动作时上一个动作关键帧过的插槽会回到初始姿势，骨骼本身也留不住「进化过了」这个状态。
# 生成端（classic.add_evolved_variants）给每个动作 N 加了进化后版本 N_evol，并加同名空皮肤当登记。这里改
# LeaderSkinSpineObject.PlayAnimationMix（主战者 0 号轨道 SetAnimation 的唯一入口，前后两个骨骼都走它）：
# 取到当前动作名（loc3）之后、SetMix 之前插入
#     if (cur.Contains("10_extra") || cur.Contains("_evol"))
#         if (skeletonAnimation.Skeleton.Data.FindSkin(name + "_evol") != null) name = name + "_evol";
# 状态就存在「当前动作名」里：进化动作（10_extra_*）播完切待机 → 换成 00_idle_evol，之后表情、受伤、投降、结算
# 都接着换成进化后版本。骨骼里没登记的（所有二代皮肤、没有进化后立绘的一代主战者）FindSkin 为空，行为完全不变。
# 补丁加不了新字符串和新的成员引用，只能用游戏代码里现成的：'10_extra'、'_evol'、String.Contains/Concat、
# SkeletonRenderer.get_Skeleton、Skeleton.get_Data、SkeletonData.FindSkin（View 里没有 FindAnimation 的引用，所以用皮肤登记）。
# 新方法体和一代进化补丁放在同一块尾部记录里（和诊断补丁一样），摘除/校验/修复/还原都走那套逻辑。国际服没有 Hotfix，不支持。
ZEVO_TYPE = ('Wizard2.View.LeaderSkin', 'LeaderSkinSpineObject')
ZEVO_METHOD = 'PlayAnimationMix'
ZEVO_SUFFIX = '_evol'               # 必须和 classic.EVOLVED_SUFFIX 一样
ZEVO_EVOLVE = '10_extra'


def _us_tokens(a, want):
    """#US 堆里和 want 中字符串完全相同的项的 ldstr 令牌 {字符串: 0x70xxxxxx}（找不到的不在结果里）。"""
    if '#US' not in a.streams:
        return {}
    r = a.raw
    vlen = struct.unpack_from('<I', r, a.md + 12)[0]
    p = a.md + 16 + vlen + 2
    n = struct.unpack_from('<H', r, p)[0]
    p += 2
    size = None
    for _ in range(n):
        o, sz = struct.unpack_from('<II', r, p)
        e = r.index(b'\0', p + 8)
        if r[p + 8:e] == b'#US':
            size = sz
        p = (e + 1 + 3) // 4 * 4
    if not size:
        return {}
    base = a.md + a.streams['#US']
    want = set(want)
    out = {}
    i = 1
    while i < size and len(out) < len(want):
        b0 = r[base + i]
        if b0 & 0x80 == 0:
            ln, hl = b0, 1
        elif b0 & 0xC0 == 0x80:
            ln, hl = ((b0 & 0x3F) << 8) | r[base + i + 1], 2
        else:
            ln, hl = struct.unpack_from('>I', r, base + i)[0] & 0x1FFFFFFF, 4
        if ln:
            s = bytes(r[base + i + hl:base + i + hl + ln - 1]).decode('utf-16le', 'replace')
            if s in want and s not in out:
                out[s] = 0x70000000 | i
        i += hl + ln
    return out


def _zevo_row(a):
    """LeaderSkinSpineObject.PlayAnimationMix 的 (MethodDef 行, 当前 RVA)；找不到或不唯一返回 None。"""
    hits = [(r, rva) for r, (nm, rva) in a.methods_of(*ZEVO_TYPE).items() if nm == ZEVO_METHOD and rva]
    return hits[0] if len(hits) == 1 else None


def _zevo_bodies(a):
    """「进化后立绘」补丁的新方法体：[(MethodDef 行, 原 RVA, 新方法体)]。认不出代码抛 HotfixError。"""
    hit = _zevo_row(a)
    if not hit:
        raise HotfixError('找不到主战者切动作的代码 LeaderSkinSpineObject.PlayAnimationMix（游戏代码可能更新了）')
    row, rva = hit
    contains = a.memberref_toks('System', 'String', 'Contains', b'\x20\x01\x02\x0e')       # bool string.Contains(string)
    concat = a.memberref_toks('System', 'String', 'Concat', b'\x00\x02\x0e\x0e\x0e')       # static string Concat(string, string)
    get_sk = a.memberref_toks('Spine.Unity', 'SkeletonRenderer', 'get_Skeleton')
    get_data = a.memberref_toks('Spine', 'Skeleton', 'get_Data')
    find_skin = a.memberref_toks('Spine', 'SkeletonData', 'FindSkin')
    strs = _us_tokens(a, (ZEVO_EVOLVE, ZEVO_SUFFIX))
    if not (contains and concat and get_sk and get_data and find_skin) or len(strs) != 2:
        raise HotfixError('游戏代码里缺少「进化后立绘」补丁要用的方法或字符串（游戏代码可能更新了）')
    m = _parse_method_blob(a, rva)
    if m['is_tiny'] or m['eh']:
        raise HotfixError('PlayAnimationMix 结构和预期不一样（游戏代码可能更新了，或已经打过补丁）')
    ins = _decode_il(m['code'])
    # 认原代码：... ldloc.2; callvirt get_Animation; callvirt get_Name; stloc.3; ldloc.1; callvirt get_Data; ldloc.3; ldarg.1; ...
    sites = [ins[j + 4][0] for j in range(len(ins) - 7)
             if ins[j][1] == b'\x08' and ins[j + 1][1][:1] == b'\x6f' and ins[j + 2][1][:1] == b'\x6f'
             and ins[j + 3][1] == b'\x0d' and ins[j + 4][1] == b'\x07' and ins[j + 5][1][:1] == b'\x6f'
             and ins[j + 6][1] == b'\x09' and ins[j + 7][1] == b'\x03']
    has_set = any(x[1][:1] == b'\x6f' and struct.unpack_from('<I', x[1], 1)[0] in set(contains) for x in ins)
    if len(sites) != 1 or not has_set or any(x[1] == b'\x72' + struct.pack('<I', strs[ZEVO_SUFFIX]) for x in ins):
        raise HotfixError(f'PlayAnimationMix 里取当前动作名的位置和预期不一样（找到 {len(sites)} 处，'
                          f'游戏代码可能更新了，或已经打过补丁）')
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    ev, sx = T(strs[ZEVO_EVOLVE]), T(strs[ZEVO_SUFFIX])
    do = (b'\x06' + b'\x6f' + T(get_sk[0]) + b'\x6f' + T(get_data[0])        # ldloc.0; .Skeleton; .Data
          + b'\x03\x72' + sx + b'\x28' + T(concat[0])                         # ldarg.1; ldstr "_evol"; Concat
          + b'\x6f' + T(find_skin[0]))                                        # .FindSkin(...)
    tail = b'\x03\x72' + sx + b'\x28' + T(concat[0]) + b'\x10\x01'          # name = name + "_evol"（starg.s 1）
    do += b'\x2c' + bytes([len(tail)]) + tail                                 # brfalse.s SKIP
    chk2 = b'\x09\x72' + sx + b'\x6f' + T(contains[0]) + b'\x2c' + bytes([len(do)])          # cur.Contains("_evol") 否 → SKIP
    chk1 = b'\x09\x72' + ev + b'\x6f' + T(contains[0]) + b'\x2d' + bytes([len(chk2)])        # cur.Contains("10_extra") 是 → DO
    snippet = chk1 + chk2 + do
    blob = _rewrite_il(a, rva, {sites[0]: snippet}, extra_stack=1)
    out = [(row, rva, blob)]
    em = _zemote_body(a, contains[0], strs[ZEVO_SUFFIX])
    if em:
        out.append(em)
        tx = _zemote_text_body(a, contains[0])
        if tx:
            out.append(tx)
    return out


# 进化后字幕（2026-12-08 用户：「圣辉女剑士进化后的字幕有问题」）：双形态语音进化后播进化形态台词，字幕却还是普通形态的。
# 字幕是 BattleView.OnEmote 里 ShowEmoteText(位置, 表情类型, 皮肤ID) → BattleEmoteNotification.GetEmoteText 按
# "ET_{类型}_{皮肤ID}" 查的，和进化与否无关。改 OnEmote：取到皮肤 ID（stloc.0 我方 / stloc.1 对方）之后插入
#     if (XxxLeaderView._spineObject != null && _spineObject.GetCurrentAnimationName().Contains("_evol")) 皮肤ID += ZEVO_LABEL_OFFSET;
# 进化后主战者一直播 *_evol 动作（见上面 PlayAnimationMix 补丁；OnEmote 先调 PlayEmoteMotion，待机也是 00_idle_evol），
# 所以和语音的进化形态同步。这个皮肤 ID 只用来查字幕；工具给装了进化后立绘的一代主战者写好 ET_*_<皮肤ID + 偏移>
# （core._classic_evo_labels）。别的主战者骨骼里没有 *_evol 动作，行为完全不变。认不出 OnEmote 就只打立绘那半。
ZEMOTE_TYPE = ('Wizard2.View', 'BattleView')
ZEMOTE_METHOD = 'OnEmote'
ZEVO_LABEL_OFFSET = 1000000000      # 进化后字幕的皮肤 ID 偏移（core 写标签时用同一个值）


def _zemote_row(a):
    """BattleView.OnEmote 的 (MethodDef 行, 当前 RVA)；找不到或不唯一返回 None。"""
    hits = [(r, rva) for r, (nm, rva) in a.methods_of(*ZEMOTE_TYPE).items() if nm == ZEMOTE_METHOD and rva]
    return hits[0] if len(hits) == 1 else None


def _zemote_body(a, contains_tok, evol_tok):
    """进化后字幕补丁的 (MethodDef 行, 原 RVA, 新方法体)；认不出代码（游戏更新了、已经打过）返回 None。"""
    hit = _zemote_row(a)
    if not hit:
        return None
    row, rva = hit
    try:
        m = _parse_method_blob(a, rva)
        ins = _decode_il(m['code'])
    except HotfixError:
        return None
    if m['is_tiny'] or m['eh']:
        return None
    names = {}
    for x in ins:
        if x[1][:1] in (b'\x28', b'\x6f') and len(x[1]) == 5:
            tok = struct.unpack_from('<I', x[1], 1)[0]
            if tok >> 24 == 0x06:
                names[tok] = a.method(tok & 0xFFFFFF)[0]
    by_name = {v: k for k, v in names.items()}
    views = (by_name.get('get_AllyLeaderView'), by_name.get('get_OppoLeaderView'))
    skin = by_name.get('get_LeaderSkinId')
    lv = a.methods_of('Wizard2.View', 'BattleLeaderView')
    sp = a.methods_of(*ZEVO_TYPE)
    idle = [rv for _r, (nm, rv) in lv.items() if nm == 'get_IsIdleMotion' and rv]
    gcan = [r for r, (nm, rv) in sp.items() if nm == 'GetCurrentAnimationName' and rv]
    if not (all(views) and skin and len(idle) == 1 and len(gcan) == 1):
        return None
    # BattleLeaderView._spineObject：从 get_IsIdleMotion 开头的 ldarg.0; ldfld 取字段令牌，核对名字
    try:
        ii = _decode_il(_parse_method_blob(a, idle[0])['code'])
    except HotfixError:
        return None
    if len(ii) < 2 or ii[0][1] != b'\x02' or ii[1][1][:1] != b'\x7b':
        return None
    fld = struct.unpack_from('<I', ii[1][1], 1)[0]
    if fld >> 24 != 0x04 or a.field(fld & 0xFFFFFF)[0] != '_spineObject':
        return None
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    # 认原代码：call get_XxxLeaderView … callvirt get_LeaderSkinId; stloc.k，我方 k=0、对方 k=1，各一处
    sites = {}
    view_of = None
    for j, x in enumerate(ins):
        if x[1][:1] == b'\x28' and len(x[1]) == 5 and struct.unpack_from('<I', x[1], 1)[0] in views:
            view_of = struct.unpack_from('<I', x[1], 1)[0]
        if (x[1] == b'\x6f' + T(skin) and j + 2 < len(ins) and ins[j + 1][1] in (b'\x0a', b'\x0b')
                and view_of is not None):
            k = ins[j + 1][1][0] - 0x0a
            if (k == 0) != (view_of == views[0]) or k in sites:
                return None
            sites[k] = (ins[j + 2][0], view_of)
    if sorted(sites) != [0, 1] or any(x[1] == b'\x72' + T(evol_tok) for x in ins):
        return None
    patches = {}
    for k, (off, view) in sites.items():
        body = bytes([0x06 + k]) + b'\x20' + T(ZEVO_LABEL_OFFSET) + b'\x58' + bytes([0x0a + k])   # 皮肤ID += 偏移
        chk = (b'\x6f' + T(0x06000000 | gcan[0]) + b'\x72' + T(evol_tok)                          # .GetCurrentAnimationName()
               + b'\x6f' + T(contains_tok) + b'\x2c' + bytes([len(body)]))                         # .Contains("_evol") 否 → SKIP
        pre = (b'\x02\x28' + T(view) + b'\x7b' + T(fld)                                          # this.XxxLeaderView._spineObject
               + b'\x25\x2d\x03\x26\x2b' + bytes([len(chk + body)]))                               # null → pop; SKIP
        patches[off] = pre + chk + body
    try:
        return row, rva, _rewrite_il(a, rva, patches, extra_stack=2)
    except HotfixError:
        return None


# 进化后字幕的兜底（2026-12-11 用户转来的截图：进化后字幕显示成「ET_excite_1000001306」）：OnEmote 补丁在游戏代码里，
# 带偏移的那组标签在主数据里。游戏登录时会悄悄下载新的主数据（不出更新界面），新主数据是原版的、没有这组标签，
# 补丁却还在，GetLocalizedText 查不到就把标签名原样显示出来。改 BattleEmoteNotification.GetEmoteText(名字, 皮肤ID)：
#     text = GetLocalizedText(string.Format("ET_{0}_{1}", 名字, 皮肤ID));
#     皮肤ID ≥ 偏移 且 text 里含标签名（没查到）→ 皮肤ID -= 偏移，按原皮肤再查一次（显示普通形态的字幕）
# 不用局部变量（加局部变量签名要新建 StandAloneSig），靠 dup 和改参数（starg）完成。
ZEMOTE_TEXT_TYPE = ('Wizard2.View', 'BattleEmoteNotification')
ZEMOTE_TEXT_METHOD = 'GetEmoteText'


def _zemote_text_rows(a):
    """BattleEmoteNotification.GetEmoteText 各个重载的 MethodDef 行。"""
    return [r for r, (nm, rva) in a.methods_of(*ZEMOTE_TEXT_TYPE).items() if nm == ZEMOTE_TEXT_METHOD and rva]


def _zemote_text_body(a, contains_tok):
    """进化后字幕兜底的 (MethodDef 行, 原 RVA, 新方法体)；认不出原代码（游戏更新了、已经打过）返回 None。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    found = []
    for row in _zemote_text_rows(a):
        rva = a.method(row)[1]
        try:
            m = _parse_method_blob(a, rva)
            ops = [x[1] for x in _decode_il(m['code'])]
        except HotfixError:
            continue
        # 原代码：ldstr "ET_{0}_{1}"; ldarg.1; ldarg.2; box Int32; call String.Format; call GetLocalizedText; ret
        if (not m['eh'] and len(ops) == 7 and ops[0][:1] == b'\x72' and ops[1] == b'\x03' and ops[2] == b'\x04'
                and ops[3][:1] == b'\x8c' and ops[4][:1] == b'\x28' and ops[5][:1] == b'\x28' and ops[6] == b'\x2a'):
            found.append((row, rva, ops))
    if len(found) != 1:
        return None
    row, rva, ops = found[0]
    key = ops[0] + b'\x03\x04' + ops[3] + ops[4]                            # string.Format("ET_{0}_{1}", 名字, 皮肤ID)
    normal = key + ops[5]                                                    # GetLocalizedText(key)
    back = b'\x04\x20' + T(ZEVO_LABEL_OFFSET) + b'\x59\x10\x02'             # 皮肤ID -= 偏移（starg.s 2）
    evo = (normal + b'\x25' + key + b'\x6f' + T(contains_tok)                # text; text.Contains(key)
           + b'\x2c' + bytes([1 + len(back) + len(normal)])                 # 不含（查到了）→ RET，栈上是 text
           + b'\x26' + back)                                                # 没查到：丢掉 text，皮肤ID 减回去
    head = b'\x04\x20' + T(ZEVO_LABEL_OFFSET) + b'\x32' + bytes([len(evo)])  # 皮肤ID < 偏移 → 直接按原逻辑查
    code = head + evo + normal + b'\x2a'
    return row, rva, _pack_method_blob(5, 0, code, init_locals=False)


def _zevo_in(a, info):
    """尾部记录里有没有「进化后立绘」补丁那一条（游戏代码认得出 OnEmote 时，进化后字幕那条和字幕兜底那条也要在）。"""
    hit = _zevo_row(a)
    if not (info and hit):
        return False
    rows = {row for row, _o, _n in info['entries']}
    if hit[0] not in rows:
        return False
    em = _zemote_row(a)
    contains = a.memberref_toks('System', 'String', 'Contains', b'\x20\x01\x02\x0e')
    if em and em[0] not in rows:
        # 旧版补丁只有立绘那条：认得出 OnEmote 原代码就算没打全（要重打）；认不出就是本来打不上，不算缺
        strs = _us_tokens(a, (ZEVO_SUFFIX,))
        return not (contains and strs and _zemote_body(a, contains[0], strs[ZEVO_SUFFIX]))
    if em and not any(r in rows for r in _zemote_text_rows(a)):
        # 2026-12-11 以前的补丁没有字幕兜底：认得出 GetEmoteText 原代码就算没打全
        return not (contains and _zemote_text_body(a, contains[0]))
    return True


# ------------------------------------------------------------------ 开场 VS 立绘按皮肤自己的编号加载（2026-12-13）
# 用户反馈（一代主战者、普通换皮都有）：对战开场的 VS 画面显示原版立绘，局内点暂停菜单看到的却是替换后的。
# 反编译：暂停菜单等界面加载 Prefabs/LeaderSkin/vs_{皮肤编号}；开场过场 BattleStartCutin.LoadAsync 却传
# BattleViewUserData.LeaderSkinBaseId（主数据 LeaderSkinMaster 的 BaseSkinId，0 时是自己）——加载 vs_{底子编号}，
# 低画质时 GetLeaderSkinLowPath 也先换成底子编号。工具为了让目标皮肤用来源的进化演出/专属边框，会把目标的 BaseSkinId
# 改成来源的 → 开场去读来源（或别的皮肤）原版的 vs_，既不是替换后的立绘，也没有一代主战者的位置调整。
# 不能全改成自己的编号：游戏里有 47 个皮肤没有自己的 vs_（1316、1334 借底子的，地城 NPC），所以按名单：
# 名单 = 工具改过底子编号、并且有自己 vs_ 的目标皮肤（core 在改主数据时算出）。
#   ① LoadAsync 状态机里每处 `<取玩家数据>; callvirt get_LeaderSkinBaseId` 之后插入：
#        <重取玩家数据>; callvirt get_LeaderSkinId; 在名单里 → pop; pop; <重取>; callvirt get_LeaderSkinId（换成自己的编号）
#      取玩家数据是 ldarg.0; ldflda/ldfld … 纯字段读取，重放一次没有副作用。对手那处在三元表达式的汇合点上，
#      两条分支都落到插入的代码开头（land_before），本来就取的皮肤编号不受影响。
#   ② GetLeaderSkinLowPath 开头：编号在名单里就跳过「换成底子编号」那三条指令。
# 名单外的皮肤行为和原版完全一样。新方法体放在一代进化补丁那一块里（同一份尾部记录），摘除/校验/还原都走那套逻辑。
VSOWN_TYPE = ('Wizard2.View', 'BattleStartCutin')
VSOWN_UD = ('Wizard2.View', 'BattleViewUserData')


def _vsown_sites(a):
    """(LoadAsync 状态机 MoveNext 的行, RVA, [(插入偏移, 取玩家数据的字节)]), GetLeaderSkinLowPath (行, RVA)。认不出抛 HotfixError。"""
    base = _all_method_toks(a, *VSOWN_UD, 'get_LeaderSkinBaseId')
    spine = _all_method_toks(a, *VSOWN_TYPE, 'SetLeaderSpineAsync')
    if len(base) != 1 or not spine:
        raise HotfixError('找不到开场过场加载主战者立绘的代码（游戏代码可能更新了）')
    hits = []
    for row, rva, code in _sm_movenexts(a, '<LoadAsync>d__'):
        if not _calls_any(code, spine):
            continue
        ins = _decode_il(_parse_method_blob(a, rva)['code'])
        sites = []
        for j, (_o, b, _k, _t) in enumerate(ins):
            if len(b) == 5 and b[0] in (0x28, 0x6F) and struct.unpack_from('<I', b, 1)[0] in base:
                q = j - 1
                while q >= 0 and ins[q][1][0] in (0x7B, 0x7C) and len(ins[q][1]) == 5:
                    q -= 1
                if q < 0 or ins[q][1] != b'\x02' or q == j - 1 or j + 1 >= len(ins):
                    raise HotfixError('开场过场取主战者编号的代码和预期不一样（游戏代码可能更新了）')
                sites.append((ins[j + 1][0], b''.join(x[1] for x in ins[q:j])))
        if sites:
            hits.append((row, rva, sites))
    if len(hits) != 1:
        raise HotfixError(f'开场过场的加载代码找到 {len(hits)} 处（游戏代码可能更新了，或已经打过补丁）')
    low = _find_unique_method(a, *VSOWN_TYPE, 'GetLeaderSkinLowPath')
    return hits[0], low


def _vsown_rows(a):
    try:
        (row, _rva, _s), (lrow, _l) = _vsown_sites(a)
        return {row, lrow}
    except HotfixError:
        return set()


def _vsown_bodies(a, ids):
    """开场立绘补丁的两个新方法体 [(MethodDef 行, 原 RVA, 新方法体)]。认不出代码抛 HotfixError。"""
    ids = norm_evo_ids(ids)
    if not ids:
        return []
    own = _all_method_toks(a, *VSOWN_UD, 'get_LeaderSkinId')
    tobase = _all_method_toks(a, 'Wizard2.View', 'LeaderSkinUtil', 'GetLeaderSkinBaseId')
    if len(own) != 1 or len(tobase) != 1:
        raise HotfixError('找不到 BattleViewUserData.get_LeaderSkinId / LeaderSkinUtil.GetLeaderSkinBaseId（游戏代码可能更新了）')
    own_tok, tobase_tok = next(iter(own)), next(iter(tobase))
    (row, rva, sites), (lrow, lrva) = _vsown_sites(a)

    def check(p, at_beq):
        for v in ids:                                       # dup; ldc.i4 v; beq HIT
            p += b'\x25\x20' + struct.pack('<i', v) + b'\x3B'
            at_beq.append(len(p))
            p += b'\x00\x00\x00\x00'
    ins_map = {}
    for at, chain in sites:
        get_own = chain + b'\x6F' + struct.pack('<I', own_tok)
        p = bytearray(get_own)                              # [底子] → [底子, 自己]
        beqs = []
        check(p, beqs)
        p += b'\x26\x38'                                   # pop; br END（[底子]）
        br_end = len(p)
        p += b'\x00\x00\x00\x00'
        hit = len(p)
        p += b'\x26\x26' + get_own                          # HIT: pop; pop; 重取 → [自己]
        end = len(p)
        struct.pack_into('<i', p, br_end, end - (br_end + 4))
        for x in beqs:
            struct.pack_into('<i', p, x, hit - (x + 4))
        ins_map[at] = bytes(p)
    out = [(row, rva, _rewrite_il(a, rva, ins_map, extra_stack=3, land_before=True))]
    lm = _parse_method_blob(a, lrva)
    lcode = lm['code']
    conv = b'\x03\x28' + struct.pack('<I', tobase_tok) + b'\x10\x01'   # ldarg.1; call GetLeaderSkinBaseId; starg.s 1
    if not lcode.startswith(conv) or lm['eh']:
        raise HotfixError('BattleStartCutin.GetLeaderSkinLowPath 结构和预期不一样（游戏代码可能更新了）')
    p = bytearray(b'\x03')                                 # ldarg.1
    beqs = []
    check(p, beqs)
    p += b'\x26\x38'                                       # pop; br 原代码（照常换成底子编号）
    br_orig = len(p)
    p += b'\x00\x00\x00\x00'
    skip = len(p)
    p += b'\x26\x38'                                       # SKIP: pop; br 换编号那三条之后
    br_after = len(p)
    p += b'\x00\x00\x00\x00'
    orig_at = len(p)
    struct.pack_into('<i', p, br_orig, orig_at - (br_orig + 4))
    struct.pack_into('<i', p, br_after, orig_at + len(conv) - (br_after + 4))
    for x in beqs:
        struct.pack_into('<i', p, x, skip - (x + 4))
    out.append((lrow, lrva, _pack_method_blob(max(lm['maxs'], 8), lm['lsig'], bytes(p) + lcode, (),
                                              lm.get('init_locals', True))))
    return out


def _evo_apply_raw(raw, ids, diag=False, zevo=False, vsown=(), tracker=False):
    """把一代进化补丁（名单 ids）、诊断补丁（diag）、一代「进化后立绘」补丁（zevo）、开场立绘按自己编号（名单 vsown）
    写进明文 PE，返回 (新字节, 是否改了)。都不要就是去掉补丁。"""
    norm = norm_evo_ids(ids)
    vsn = norm_evo_ids(vsown)
    a = _Asm(bytearray(raw))
    cur = _evo_find_footer(a)
    if (cur and cur['ver'] == EVO_VER and cur['ids'] == norm and cur.get('vsids', ()) == vsn
            and (norm or diag or zevo or vsn or tracker)
            and _diag_in(a, cur) == bool(diag) and _zevo_in(a, cur) == bool(zevo)
            and _tracker_state(a, cur) == ('new' if tracker else '')
            and _evo_entries_ok(a, cur)):
        return bytes(raw), False
    changed = False
    if cur:
        raw, changed = _evo_unpatch_raw(raw)
        a = _Asm(bytearray(raw))
    if not norm and not diag and not zevo and not vsn and not tracker:
        return bytes(raw), changed
    bodies = ((_evo_bodies(a, norm) if norm else []) + (_diag_bodies(a) if diag else [])
              + (_zevo_bodies(a) if zevo else []) + (_vsown_bodies(a, vsn) if vsn else [])
              + (_tracker_bodies(a) if tracker else []))
    raw = bytearray(raw)
    _nm, hoff, vsz, va, rsz, rptr = a.sec_hdrs[-1]
    pe_end = rptr + rsz
    if pe_end > len(raw) or len(raw) - pe_end > 4096:
        raise HotfixError('PE 结尾结构与预期不一致')
    trailer = bytes(raw[pe_end:])
    start = _align(vsz, 16)
    if start > rsz:
        raise HotfixError('最后一个节长度异常')
    buf = bytearray()
    entries = []
    for row, orig_rva, bbytes in bodies:
        buf += b'\x00' * (_align(len(buf), 4) - len(buf))
        entries.append((row, orig_rva, va + start + len(buf)))
        buf += bbytes
    buf += b'\x00' * (_align(len(buf), 4) - len(buf))
    footer_len = (len(EVO_MAGIC_BEG) + 14 + 12 * len(entries) + 4 * len(norm) + 4 * len(vsn)
                  + len(EVO_MAGIC_END) + 4)
    total_len = (start - vsz) + len(buf) + footer_len
    buf += EVO_MAGIC_BEG + struct.pack('<IIHHH', total_len, vsz, len(entries), len(norm), len(vsn))
    for e in entries:
        buf += struct.pack('<III', *e)
    buf += struct.pack('<%dI' % len(norm), *norm)
    buf += struct.pack('<%dI' % len(vsn), *vsn)
    buf += EVO_MAGIC_END + struct.pack('<I', total_len)
    new_vsz = start + len(buf)
    new_rsz = _align(new_vsz, a.file_align)
    out = bytearray(raw[:rptr + start]) + buf
    out += b'\x00' * (rptr + new_rsz - len(out))
    out += trailer
    struct.pack_into('<I', out, hoff + 8, new_vsz)
    struct.pack_into('<I', out, hoff + 16, new_rsz)
    struct.pack_into('<I', out, a.opt + 56, _align(va + new_vsz, a.sect_align))
    a2 = _Asm(out)
    for row, _orig_rva, body_rva in entries:
        struct.pack_into('<I', out, a2.m_start + (row - 1) * a2.m_size, body_rva)
    if not _evo_entries_ok(_Asm(out), _evo_find_footer(_Asm(out)) or {'entries': [(0, 0, 0)]}):
        raise HotfixError('一代进化补丁写完校验没通过')
    return bytes(out), True


def _evo_state(a):
    """{'evo': 'orig'|'patched'|'partial'|'unknown', 'evo_ids': [...], 'evo_why': ''}"""
    try:
        info = _evo_find_footer(a)
        if not info:
            _evo_bodies(a, (1,))
            return {'evo': 'orig', 'evo_ids': []}
        trk = _tracker_state(a, info)
        return {'evo': 'patched' if _evo_entries_ok(a, info) else 'partial', 'evo_ids': list(info['ids']),
                'evo_ver': info.get('ver', EVO_VER), 'diag': _diag_in(a, info), 'zevo': _zevo_in(a, info),
                'vsown': list(info.get('vsids') or ()), 'tracker': trk in ('new', 'part'), 'tracker_old': trk == 'old', 'tracker_part': trk == 'part'}
    except HotfixError as ex:
        return {'evo': 'unknown', 'evo_ids': [], 'evo_why': str(ex)}


OPP_EVO_RUN_PREFIX = '<Run>d__'                     # EvolveVfx.Run 的状态机（我方/对手/豪华进化共用）
OPP_EVO_ISALLY = ('Wizard2.View', 'EvolveVfx', 'get_IsAlly')
OPP_EVO_PLAY = ('Wizard2.View', 'BattleLeaderView', 'PlayEvolveMotionAsync')
OPP_EVO_NEW = b'\x17\x00\x00\x00\x00\x00'                 # ldc.i4.1; nop ×5


def _opp_evo_point(a):
    """（2026-12-07 试过后用户要求改回原版，core 已不再打这个补丁；保留定位，用来识别和还原打过的。）
    对手进化也全屏：EvolveVfx.Run 里 `_leader.PlayEvolveMotionAsync(this.IsAlly, …)` 的 isAlly 恒为 true。
    原版对手进化时主战者不出框（BattleLeaderView.EvolutionMotionAsync 里 isAlly 为假就不调 OutFrame/IntoFrame），
    动作也换成对手版（10_extra_b*），只在头像框里播；我方是出框、全屏播 10_extra_a*。
    把取 IsAlly 的 `ldloc; callvirt get_IsAlly`（6 字节）换成 `ldc.i4.1` + 5 个 nop：我方本来就是 true，不受影响；
    对手的主战者也出框全屏播我方那套进化动作，结束时入框。其它按敌我区分的数据（进化点、场上卡、通知）都不动。
    返回 (名字, 偏移, 原版字节或 None, 补丁字节, 当前字节)；认不出返回 None。"""
    isally = _all_method_toks(a, *OPP_EVO_ISALLY)
    play = _all_method_toks(a, *OPP_EVO_PLAY)
    if len(isally) != 1 or not play:
        return None
    hits = []
    for i, (tns, tn, ml) in enumerate(a.types):
        if not tn.startswith(OPP_EVO_RUN_PREFIX):
            continue
        hi = a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1
        for row in range(ml, hi):
            nm, rva = a.method(row)
            if nm != 'MoveNext' or not rva:
                continue
            off, n = a.code(rva)
            body = bytes(a.raw[off:off + n])
            if not any(body[k] in (0x28, 0x6F) and struct.unpack_from('<I', body, k + 1)[0] in play
                       for k in range(n - 4)):
                continue
            ins = _decode_il(body)
            for j, (o, b, _k, _t) in enumerate(ins):
                if len(b) != 5 or b[0] not in (0x28, 0x6F) or struct.unpack_from('<I', b, 1)[0] not in play:
                    continue
                # 往回最多 24 条指令（补丁后多出 4 个 nop）找取 isAlly 的那 6 字节（后面紧跟 ldarg.0; ldfld 取下一个参数）
                starts = {x[0] for x in ins[max(0, j - 24):j]}
                for q in sorted(starts):
                    cur = body[q:q + 6]
                    if body[q + 6:q + 8] != b'\x02\x7b' or q + 6 > o:
                        continue
                    if cur == OPP_EVO_NEW:
                        hits.append((off + q, None, cur))
                    elif cur[0] in (0x06, 0x07, 0x08, 0x09) and cur[1] in (0x28, 0x6F)                             and struct.unpack_from('<I', cur, 2)[0] in isally:
                        hits.append((off + q, cur, cur))
    if len(hits) != 1:
        return None
    o, orig, cur = hits[0]
    return ('对手进化全屏', o, orig, OPP_EVO_NEW, cur)


def _evo_strip(raw):
    """原始（可能带 0x5A 头）文件字节 -> 去掉一代进化补丁后的字节（没有补丁返回 None）。"""
    plain = _plain(raw)
    new_plain, changed = _evo_unpatch_raw(bytes(plain))
    return _encode_like(raw, new_plain) if changed else None


def repair(data_dir):
    """检查所有副本，高级异画或普卡闪卡的入口坏了就指回原版。返回修好的副本路径列表。"""
    fixed = []
    for p in copies(data_dir):
        try:
            raw = gamefs.FS.read(p)
            edits = _premium_fix_edits(_Asm(_plain(raw)))
            if edits:
                _write_at(p, edits)
                raw = gamefs.FS.read(p)
            evo_fixed = False
            ea = _Asm(_plain(raw))
            einfo = _evo_find_footer(ea)
            if einfo and not _evo_entries_ok(ea, einfo):
                stripped = _evo_strip(raw)
                if stripped is not None:
                    gamefs.FS.write_atomic(p, stripped)
                    raw = stripped
                    evo_fixed = True
            repaired = _foil_fix_edits(raw, unpatch=False)
            if repaired is not None:
                gamefs.FS.write_atomic(p, repaired)
            if edits or repaired is not None or evo_fixed:
                fixed.append(p)
        except Exception:
            continue
    return fixed


HOME_TYPE = ('Wizard2.View', 'HomeView')
HOME_METHOD = 'SwitchSpine'
HOME_BANK_FMT = 'dx_home_{0}'


def _home_point(a, callee):
    """主页插画语音包：HomeView.SwitchSpine 里 LoadSoundBank(string.Format("dx_home_{0}", specificId))。
    把取 specificId 的 `ldloc.0; ldfld specificId`（6 字节）换成 `ldarg.2; call ConvertStarterToCardIdInt`（6 字节），
    也就是按 StarterCardIdMapper 映射后的插画 ID 加载语音包（查不到原样返回，和原版一样）。
    原插画没有语音包、来源插画有的时候，主数据加一行“原插画 → 来源插画”，就会直接加载来源插画的语音。
    返回 (名字, 偏移, 原版字节或 None, 补丁字节, 当前字节)；认不出返回 None。"""
    ms = a.methods_of(*HOME_TYPE)
    rvas = [rva for row, (nm, rva) in ms.items() if nm == HOME_METHOD and rva]
    if len(rvas) != 1:
        return None
    off, n = a.code(rvas[0])
    body = bytes(a.raw[off:off + n])
    new = b'\x04\x28' + struct.pack('<I', callee)
    hits = []
    for k in range(n - 16):
        if body[k] != 0x72 or body[k + 4] != 0x70:
            continue
        if a.user_string(struct.unpack_from('<I', body, k + 1)[0] & 0xFFFFFF) != HOME_BANK_FMT:
            continue
        cur = body[k + 5:k + 11]
        if body[k + 11] != 0x8C or body[k + 16] != 0x28:          # box int32; call String.Format
            continue
        if cur == new:
            hits.append((off + k + 5, None, cur))
        elif cur[:2] == b'\x06\x7b':
            # 确认这个字段就是方法开头 ldarg.2 存进去的 specificId（ldloc.0; ldarg.2; stfld 同一字段）
            if b'\x06\x04\x7d' + cur[2:] in body:
                hits.append((off + k + 5, cur, cur))
    if len(hits) != 1:
        return None
    o, orig, cur = hits[0]
    return ('主页插画语音包', o, orig, new, cur)


def _callee(a):
    cal = [row for row, (nm, rva) in a.methods_of(TYPE_NS, TYPE_NAME).items() if nm == CALLEE]
    return 0x06000000 | cal[0] if len(cal) == 1 else None


def _state(pts):
    done = [cur == new for _, _, _, new, cur in pts]
    return 'patched' if all(done) else ('orig' if not any(done) else 'partial')


@by_content()
def analyze(raw):
    """返回 {'state': 卡面异画补丁 'orig'|'patched'|'partial'|'unknown', 'points': [(偏移, 原版字节, 补丁字节)], 'why',
    'home': 主页语音补丁 'orig'|'patched'|'unknown', 'home_point': (偏移, 原版字节, 补丁字节) 或 None,
    'frame_gold': 暗金卡框战场修复补丁 'orig'|'patched'|'partial'|'unknown', 'frame_gold_points': [...],
    'foil': 普卡显示闪卡补丁 'orig'|'patched'|'partial'|'unknown', 'foil_scenes': [...]}。"""
    a = _Asm(_plain(raw))
    out = {}
    end_va = 0
    used_secs = {}
    try:
        pts, end_va = _points(a, used_secs=used_secs)
        out.update(state=_state(pts), points=[(off, orig, new) for _, off, orig, new, _ in pts])
    except HotfixError as ex:
        out.update(state='unknown', why=str(ex), points=[])
    callee = _callee(a)
    hp = _home_point(a, callee) if callee else None
    if hp:
        out.update(home=_state([hp]), home_point=(hp[1], hp[2], hp[3]))
    else:
        out.update(home='unknown', home_point=None)
    try:
        gpts, _end_va2 = _gold_frame_points(a, end_va, used_secs=used_secs)
        out.update(frame_gold=_state(gpts), frame_gold_points=[(off, orig, new) for _, off, orig, new, _ in gpts])
    except HotfixError as ex:
        out.update(frame_gold='unknown', frame_gold_why=str(ex), frame_gold_points=[])
    out.update(_foil_state(a))
    out.update(_evo_state(a))
    op = _opp_evo_point(a)
    if op:
        out.update(opp_evo=_state([op]), opp_evo_point=(op[1], op[2], op[3]))
    else:
        out.update(opp_evo='unknown', opp_evo_point=None)
    return out


def copies(data_dir, name='View.bytes'):
    """所有 View.bytes（或 name 指定的其它热更新程序集）副本：安装包自带、StreamingAssets 补丁目录、LocalLow 补丁目录（老版本）；
    手机版只有游戏下载后拷出来的 files/Hotfix/Android/Release（安装包里那份改不了，游戏优先用下载的新版）。"""
    cands = [os.path.join(data_dir, 'StreamingAssets', 'Hotfix', 'Release'),
             os.path.join(data_dir, 'StreamingAssets', 'Hotfix', 'Windows', 'Release'),
             os.path.join(data_dir, 'files', 'Hotfix', 'Android', 'Release')]
    try:
        with open(os.path.join(data_dir, 'app.info'), encoding='utf-8') as fp:
            company, product = [x.strip() for x in fp.read().split('\n')[:2]]
        if company and product:
            cands.append(os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow', company, product,
                                      'Hotfix', 'Windows', 'Release'))
    except Exception:
        pass
    return [os.path.normpath(os.path.join(p, name)) for p in cands
            if gamefs.FS.isfile(os.path.join(p, name))]


def _copy_ver(d):
    """副本目录里的热更新版本号（游戏按它决定加载哪份代码）。"""
    for nm in ('version_windows.txt', 'version_android.txt', 'version_ios.txt'):
        try:
            txt = gamefs.FS.read(os.path.join(d, nm)).decode('utf-8', 'replace').strip()
        except Exception:
            continue
        nums = re.findall(r'\d+', txt)
        if nums:
            return tuple(int(x) for x in nums[:4])
    return None


def _active_copy(paths):
    """游戏实际会加载的那份 View.bytes（补丁目录版本比安装包自带的新就用补丁目录，否则用安装包自带的）。"""
    if len(paths) <= 1:
        return paths[0] if paths else None
    norm = lambda s: s.replace('\\', '/').lower()
    base = next((p0 for p0 in paths if '/streamingassets/hotfix/release/' in norm(p0)), None)
    best = base
    bestv = _copy_ver(os.path.dirname(base)) if base else None
    for p0 in paths:
        if p0 == base:
            continue
        v = _copy_ver(os.path.dirname(p0))
        if v and (not bestv or v > bestv):
            best, bestv = p0, v
    return best


def _write_at(path, edits):
    """edits：[(偏移, 字节)]，一次写回。"""
    raw = bytearray(gamefs.FS.read(path))
    for off, data in edits:
        raw[off:off + len(data)] = data
    gamefs.FS.write_atomic(path, bytes(raw))


def status(data_dir):
    out = []
    for p in copies(data_dir):
        try:
            info = analyze(gamefs.FS.read(p))
        except Exception as ex:
            info = {'state': 'unknown', 'why': str(ex), 'points': [], 'home': 'unknown', 'home_point': None,
                    'frame_gold': 'unknown', 'frame_gold_points': [], 'foil': 'unknown', 'foil_scenes': [],
                    'evo': 'unknown', 'evo_ids': [], 'opp_evo': 'unknown', 'opp_evo_point': None}
        out.append({'path': p, **info})
    return out


def apply(data_dir, card=True, home=False, frame_gold=False, foil_scenes=(), evo_ids=(), opp_evo=False, diag=False,
          zevo=False, vsown_ids=(), tracker=False):
    """给所有副本打补丁（已打过的点跳过）。card：卡面异画；home：主页插画语音包；frame_gold：战场暗金框校验；
    foil_scenes：普卡显示为闪卡的生效场景（'battle'|'deck'|'collection' 的子集）；
    evo_ids：进化时卡牌放左上角（借豪华皮肤那组卡牌位置）的主战者皮肤编号（一代主战者用）。
    opp_evo：对手进化时主战者也出框、全屏播放进化动作（和我方一样），见 _opp_evo_point。
    diag：诊断补丁，开局被踢回标题时把被吞掉的异常写进游戏日志，见 _diag_bodies。
    zevo：一代主战者「进化后立绘」，进化后改播骨骼里登记的进化后动作，见 _zevo_bodies（2026-12-08）。
    vsown_ids：开场 VS 立绘按皮肤自己的编号加载的皮肤（工具改过底子编号的目标），见 _vsown_bodies（2026-12-13）。
    tracker：记牌器（测试），把自己的卡组和打出的牌写进游戏日志，见 _tracker_bodies（2026-12-18）。
    返回 (记录 {路径: [{'off', 'orig', 'new'} | {'foil': [...]}]}, 认不出的副本 [(路径, 原因)])。"""
    rec, bad, skipped = {}, [], []
    norm_foil = tuple(sc for sc in FOIL_SCENES if sc in set(foil_scenes or ()))
    norm_evo = norm_evo_ids(evo_ids)
    norm_vs = norm_evo_ids(vsown_ids)
    repair(data_dir)                 # 旧版留下的坏入口（打开牌组/手牌卡死）先修好
    sts = status(data_dir)
    active = _active_copy([st['path'] for st in sts])
    for st in sts:
        p = st['path']
        stale = active is not None and p != active      # 旧版本副本：游戏不会加载，改不动只记日志，不算失败
        todo = []
        if card:
            if st['state'] == 'unknown':
                if stale:
                    skipped.append((p, _copy_ver(os.path.dirname(p)), st.get('why', '')))
                else:
                    bad.append((p, st.get('why', '')))
            else:
                todo += [(off, orig, new) for off, orig, new in st['points'] if orig is not None]
        if home:
            if st.get('home_point') is None:
                if stale:
                    skipped.append((p, _copy_ver(os.path.dirname(p)), '找不到主页插画加载语音的那段代码'))
                else:
                    bad.append((p, '找不到主页插画加载语音的那段代码（游戏代码可能更新了）'))
            elif st['home_point'][1] is not None:
                todo.append(st['home_point'])
        if frame_gold:
            if st.get('frame_gold') == 'unknown':
                if stale:
                    skipped.append((p, _copy_ver(os.path.dirname(p)),
                                    st.get('frame_gold_why') or '找不到战场卡框刷新代码'))
                else:
                    bad.append((p, st.get('frame_gold_why') or '找不到战场卡框刷新代码（游戏代码可能更新了）'))
            else:
                # 若此次未同时打 card 补丁，需按当前文件的实时结尾重算新函数落点（避免用 analyze 时预留给 card 的 end_va）
                if not card and st.get('state') == 'orig':
                    gpts, _ = _gold_frame_points(_Asm(_plain(gamefs.FS.read(p))), 0, used_secs={})
                    todo += [(off, orig, new) for _, off, orig, new, _ in gpts if orig is not None]
                else:
                    todo += [(off, orig, new) for off, orig, new in st.get('frame_gold_points') or [] if orig is not None]
        if opp_evo:
            if st.get('opp_evo_point') is None:
                if stale:
                    skipped.append((p, _copy_ver(os.path.dirname(p)), '找不到主战者进化动作的代码'))
                else:
                    bad.append((p, '找不到主战者进化动作的代码（游戏代码可能更新了），对手进化全屏没生效'))
            elif st['opp_evo_point'][1] is not None:
                todo.append(st['opp_evo_point'])
        items = []
        if todo:
            _write_at(p, [(off, new) for off, _, new in todo])
            items += [{'off': off, 'orig': orig.hex(), 'new': new.hex()} for off, orig, new in todo]
        # 一代进化补丁写在最后一个节的最外层：先摘掉，等闪卡处理完再按新名单打回去
        need_evo_op = bool(norm_evo) or diag or zevo or bool(norm_vs) or tracker or st.get('evo') in ('patched', 'partial')
        if need_evo_op and st.get('evo') in ('patched', 'partial'):
            try:
                stripped = _evo_strip(gamefs.FS.read(p))
                if stripped is not None:
                    gamefs.FS.write_atomic(p, stripped)
            except HotfixError as ex:
                bad.append((p, str(ex)))
        # 普卡显示闪卡：如果原本已打旧场景现在要修改/关闭，或需要新打，统一经 _foil_apply_raw 处理
        need_foil_op = bool(norm_foil) or st.get('foil') in ('patched', 'partial')
        if need_foil_op:
            if norm_foil and st.get('foil') == 'unknown':
                if stale:
                    skipped.append((p, _copy_ver(os.path.dirname(p)), '找不到普卡闪卡相关的显示代码'))
                else:
                    bad.append((p, st.get('foil_why') or '找不到普卡闪卡相关的显示代码（游戏代码可能更新了）'))
            else:
                try:
                    cur_raw = gamefs.FS.read(p)
                    new_plain, changed = _foil_apply_raw(bytearray(_plain(cur_raw)), norm_foil)
                    if changed:
                        gamefs.FS.write_atomic(p, _encode_like(cur_raw, new_plain))
                    if norm_foil:
                        items.append({'foil': list(norm_foil)})
                except HotfixError as ex:
                    bad.append((p, str(ex)))
        if norm_evo or diag or zevo or norm_vs or tracker:
            ids_now = norm_evo
            if norm_evo and st.get('evo') == 'unknown':
                if stale:
                    skipped.append((p, _copy_ver(os.path.dirname(p)), st.get('evo_why') or '找不到进化卡牌位置的代码'))
                else:
                    bad.append((p, st.get('evo_why') or '找不到进化卡牌位置的代码（游戏代码可能更新了）'))
                ids_now = ()
            if ids_now or diag or zevo or norm_vs or tracker:
                cur_raw = gamefs.FS.read(p)
                plain = bytes(_plain(cur_raw))
                diag_now = bool(diag)
                zevo_now = bool(zevo)
                vs_now = norm_vs
                trk_now = bool(tracker)
                if trk_now:
                    # 记牌器认不出代码不能拖累别的补丁：先单独试一下（2026-12-18）
                    try:
                        _tracker_bodies(_Asm(bytearray(plain)))
                    except HotfixError as ex:
                        why = f'记牌器没打上：{ex}'
                        (skipped.append((p, _copy_ver(os.path.dirname(p)), why)) if stale else bad.append((p, why)))
                        trk_now = False
                if vs_now:
                    # 开场立绘补丁认不出代码也不能拖累别的补丁：先单独试一下（2026-12-13）
                    try:
                        _vsown_bodies(_Asm(bytearray(plain)), vs_now)
                    except HotfixError as ex:
                        why = f'开场 VS 立绘补丁没打上：{ex}'
                        (skipped.append((p, _copy_ver(os.path.dirname(p)), why)) if stale else bad.append((p, why)))
                        vs_now = ()
                if zevo_now:
                    # 「进化后立绘」认不出代码不能拖累别的补丁：先单独试一下，不行就不带它（2026-12-08）
                    try:
                        _zevo_bodies(_Asm(bytearray(plain)))
                    except HotfixError as ex:
                        why = f'一代主战者进化后立绘补丁没打上：{ex}'
                        (skipped.append((p, _copy_ver(os.path.dirname(p)), why)) if stale else bad.append((p, why)))
                        zevo_now = False
                try:
                    new_plain, changed = _evo_apply_raw(plain, ids_now, diag_now, zevo_now, vs_now, trk_now)
                except HotfixError as ex:
                    new_plain, changed = plain, False
                    if diag_now:
                        # 诊断补丁认不出代码不能拖累一代进化补丁：去掉诊断再打一次
                        why = f'诊断补丁没打上：{ex}'
                        (skipped.append((p, _copy_ver(os.path.dirname(p)), why)) if stale else bad.append((p, why)))
                        diag_now = False
                        if ids_now or zevo_now or vs_now or trk_now:
                            try:
                                new_plain, changed = _evo_apply_raw(plain, ids_now, False, zevo_now, vs_now, trk_now)
                            except HotfixError as ex2:
                                bad.append((p, str(ex2)))
                                ids_now, zevo_now, vs_now, trk_now = (), False, (), False
                    else:
                        bad.append((p, str(ex)))
                        ids_now, zevo_now, vs_now, trk_now = (), False, (), False
                if changed:
                    gamefs.FS.write_atomic(p, _encode_like(cur_raw, new_plain))
                if ids_now or diag_now or zevo_now or vs_now or trk_now:
                    items.append({'evo': list(ids_now), 'diag': diag_now, 'zevo': zevo_now, 'vsown': list(vs_now),
                                  'tracker': trk_now})
        if items:
            rec[p] = items
    return rec, bad, skipped


def revert(rec):
    """按记录把补丁改回原样（文件已被游戏更新覆盖的跳过）。返回还原的份数。"""
    n = 0
    for p, items in (rec or {}).items():
        if isinstance(items, dict):            # v2.1.5 早期的记录：一份一个补丁点
            items = [items]
        try:
            raw = bytearray(gamefs.FS.read(p))
            evo_n = 0
            try:
                stripped = _evo_strip(bytes(raw))
                if stripped is not None:
                    raw = bytearray(stripped)
                    evo_n = 1
            except Exception:
                pass
            # 高级异画判断按当前生效的元数据还原（开过 120 帧时元数据被搬走了，记录里的入口偏移是旧位置）
            try:
                pre = _premium_fix_edits(_Asm(_plain(bytes(raw))), unpatch=True)
            except Exception:
                pre = []
            for off, data in pre:
                raw[off:off + len(data)] = data
            edits = [(r['off'], bytes.fromhex(r['orig'])) for r in items
                     if isinstance(r, dict) and 'off' in r
                     and raw[r['off']:r['off'] + len(bytes.fromhex(r['new']))] == bytes.fromhex(r['new'])]
            for off, data in edits:
                raw[off:off + len(data)] = data
            foil_clean = None
            try:
                foil_clean = _foil_fix_edits(bytes(raw), unpatch=True)
            except Exception:
                foil_clean = None
            if foil_clean is not None:
                gamefs.FS.write_atomic(p, foil_clean)
                n += 1
            elif edits or pre or evo_n:
                gamefs.FS.write_atomic(p, bytes(raw))
                n += 1
        except OSError:
            continue
    return n
