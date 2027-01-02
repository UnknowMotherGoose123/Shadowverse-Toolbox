"""游戏代码补丁：IL 方法体解析和改写，「普卡显示为官方闪卡」（按场景生效）。

2026-12-21 从 hotfix.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import struct


# ------------------------------------------------------------------ 普卡显示为闪卡（按场景生效）
FOIL_SCENES = ('battle', 'deck', 'collection')
# 第 2 版（2026-12-08）补了两个漏掉的地方，认到第 1 版就重打：
#  1) 战斗：用天斧深渊复制随从时，复制出来的卡面是动态的，但卡名不是金色的。
#     手牌数值变化（复制出来的卡改了费用/攻防）时 SetStatusHandVfx.Run 会先 HandCardView.SetName（把卡名颜色重置成普通白字），
#     再 SetPremium(卡的原 ID) —— 普通卡就是白字；卡面贴图不重载所以还是动态的。补：这里的 SetPremium 前也换成闪卡 ID。
#  2) 牌组：打开官方的全闪卡功能后，查看和编辑卡组时没有效果。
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
    need_fat = len(eh) > 20 or any(tl > 255 or hl > 255 or to > 65535 or ho_ > 65535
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


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .points import (HotfixError, TYPE_NAME, TYPE_NS, _Asm, _body_ok, _encode_like, _plain)  # noqa: E402
