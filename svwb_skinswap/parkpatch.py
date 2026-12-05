"""乐园小人：给热更新程序集 Presentation.bytes 打代码补丁。两种规则：
  1 变身：没穿变身套装、穿着指定上衣时显示成套装；
  2 配色修正：套装 A 被换成配色更少的套装后，穿着的配色编号超出范围就改用默认配色
    （游戏按「模型名 + 配色编号」找贴图包 p2_<模型>_00N_packages，找不到小人全白、眼睛没颜色）。

小人外观最后都汇到 AvatarModelSettings 的全参数构造函数（服务器下发的 AvatarPreset / 乐园同步的
AvatarDataMpo / 衣柜编辑数据 / NPC 都走它）。补丁在它结尾 Recalculate() 之前插一段：

    if (PartsIds.CostumeId == 0 && PartsIds.CostumeHeadId == 0 && PartsIds.TopsId == 指定上衣) {
        PartsIds.CostumeId = 套装; CostumeColorTexture = 配色;
        avatarModelName = GetModelName(0, 套装, 0);      // 套装决定男女骨架 p1/p2
    }

只改本地显示，发给服务器的数据不变（别人看到的还是原来的衣服）。代码里分不出哪个小人是自己，
所以用「穿着指定上衣」当开关：别人穿同一件上衣，在自己屏幕上也会变。

补丁块和一代进化补丁（hotfix.EVO_*）同一个写法：新方法体追加在最后一个节末尾，MethodDef 的 RVA 指过去，
尾部带魔数记录（原 RVA、原节长度、规则），去掉时按记录还原。国际服没有 Hotfix，不支持。
"""
import struct

from . import gamefs
from .hotfix import (HotfixError, _Asm, _plain, _encode_like, _align, _parse_method_blob, _pack_method_blob,
                     _decode_il, _body_ok, _copy_ver, _active_copy, copies as _hf_copies)

FILE = 'Presentation.bytes'
NS, TN = 'Wizard2.Presentation', 'AvatarModelSettings'
MAGIC_BEG = b'SVWBPARK2'
MAGIC_END = b'2KRAPBWVS'
MAX_RULES = 64
MORPH, COLORFIX = 1, 2
NEED_FIELDS = {'avatarModelName': b'\x06\x0e', 'PartsIds': None, 'CostumeId': b'\x06\x08',
               'CostumeHeadId': b'\x06\x08', 'TopsId': b'\x06\x08', 'CostumeColorTexture': b'\x06\x08',
               'CostumeHeadColorTexture': b'\x06\x08'}


def norm_rules(rules):
    """[(种类, a, b, c)] → 去掉无效的、重复的。
    变身 (1, 上衣 ID, 套装 ID, 配色)：同一件上衣只留第一条；配色修正 (2, 套装 ID, 配色数, 默认配色)：同一套装只留第一条。
    配色数为 0 = 固定配色：穿这套时不管穿哪种配色都显示成「默认配色」那一种（补丁里 配色-1 <(无符号) 0 永远不成立）。"""
    out, seen = [], set()
    for r in rules or ():
        try:
            kind, a, b, c = (int(x) for x in r[:4])
        except (TypeError, ValueError):
            continue
        if kind not in (MORPH, COLORFIX) or (kind, a) in seen:
            continue
        if not (0 < a < 0x7FFFFFFF and 0 < c < 1000):
            continue
        if kind == MORPH and not 0 < b < 0x7FFFFFFF:
            continue
        if kind == COLORFIX and not (0 <= b < 1000 and (b == 0 or c <= b)):
            continue
        seen.add((kind, a))
        out.append((kind, a, b, c))
    out.sort(key=lambda x: x[0])
    return tuple(out[:MAX_RULES])


def copies(data_dir):
    return _hf_copies(data_dir, FILE)


def _site(a):
    """找全参数构造函数和要用的字段/方法 token。返回 dict；认不出抛 HotfixError。"""
    ms = a.methods_of(NS, TN)
    if not ms:
        raise HotfixError('找不到 AvatarModelSettings（游戏代码可能更新了）')

    def uniq(name):
        hits = [r for r, (nm, rva) in ms.items() if nm == name and rva]
        if len(hits) != 1:
            raise HotfixError(f'找不到唯一的 AvatarModelSettings.{name}（找到 {len(hits)} 个）')
        return hits[0]
    gm_row, rc_row = uniq('GetModelName'), uniq('Recalculate')
    if not a.method_flags(gm_row) & 0x10:
        raise HotfixError('AvatarModelSettings.GetModelName 不是静态方法（游戏代码可能更新了）')
    rc_tail = b'\x02\x28' + struct.pack('<I', 0x06000000 | rc_row) + b'\x2A'
    cands = []
    for row, (nm, rva) in ms.items():
        if nm != '.ctor' or not rva:
            continue
        mb = _parse_method_blob(a, rva)
        code = mb['code']
        # 全参数版：ldarg.0; call .ctor(); ldarg.0; ldarg.1; stfld avatarModelName ... ldarg.0; call Recalculate; ret
        if len(code) > 0x80 and code[:2] == b'\x02\x28' and code[6:9] == b'\x02\x03\x7D':
            cands.append((row, rva, mb))
        elif MAGIC_BEG in bytes(a.raw[a.off(rva):a.off(rva) + 1]):
            pass
    if len(cands) != 1:
        raise HotfixError(f'找不到 AvatarModelSettings 的全参数构造函数（找到 {len(cands)} 个）')
    row, rva, mb = cands[0]
    code = mb['code']
    if mb['eh']:
        raise HotfixError('AvatarModelSettings 构造函数带异常处理，结构和预期不一样')
    insns = _decode_il(code)
    if any(kind in ('short', 'long', 'switch') for _o, _b, kind, _t in insns):
        raise HotfixError('AvatarModelSettings 构造函数里有分支（可能已经打过补丁，或游戏代码更新了）')
    if not code.endswith(rc_tail) or insns[-1][1] != b'\x2A':
        raise HotfixError('AvatarModelSettings 构造函数结尾不是 Recalculate()（游戏代码可能更新了）')
    toks = {}
    for _o, b, _k, _t in insns:
        if b[0] in (0x7B, 0x7D) and len(b) == 5:
            tok = struct.unpack_from('<I', b, 1)[0]
            if tok >> 24 == 0x04:
                fname, sig = a.field(tok & 0xFFFFFF)
                if fname in NEED_FIELDS and fname not in toks:
                    want = NEED_FIELDS[fname]
                    if want is not None and sig != want:
                        raise HotfixError(f'字段 {fname} 的类型和预期不一样（游戏代码可能更新了）')
                    toks[fname] = tok
    miss = [k for k in NEED_FIELDS if k not in toks]
    if miss:
        raise HotfixError('构造函数里找不到字段：' + '、'.join(miss))
    return {'row': row, 'rva': rva, 'mb': mb, 'toks': toks, 'gm': 0x06000000 | gm_row,
            'cut': len(code) - len(rc_tail)}


def _body(a, rules):
    """按规则生成新的构造函数方法体。"""
    s = _site(a)
    t, mb = s['toks'], s['mb']
    T = lambda name: struct.pack('<I', t[name])
    parts = lambda: b'\x02\x7B' + T('PartsIds')          # ldarg.0; ldfld PartsIds
    p = bytearray()
    fixes = [r[1:] for r in rules if r[0] == COLORFIX]
    rules = [r[1:] for r in rules if r[0] == MORPH]

    # 配色修正：套装 / 套装头各一段。if (Id == A && (uint)(配色 - 1) >= 配色数) 配色 = 默认配色
    for id_f, col_f in (('CostumeId', 'CostumeColorTexture'), ('CostumeHeadId', 'CostumeHeadColorTexture')):
        if not fixes:
            break
        to_next = []
        p += parts() + b'\x7B' + T(id_f)
        hits = []
        for cos, _n, _d in fixes:
            p += b'\x25\x20' + struct.pack('<i', cos) + b'\x3B'     # dup; ldc.i4 A; beq FIX_k
            hits.append(len(p))
            p += b'\x00\x00\x00\x00'
        p += b'\x26\x38'                                           # pop; br NEXT
        to_next.append(len(p))
        p += b'\x00\x00\x00\x00'
        for k, (_cos, n, dflt) in enumerate(fixes):
            struct.pack_into('<i', p, hits[k], len(p) - (hits[k] + 4))
            p += b'\x26'                                            # FIX_k: pop
            p += b'\x02\x7B' + T(col_f) + b'\x17\x59\x20' + struct.pack('<i', n) + b'\x44'   # 配色-1 <(无符号) n → NEXT
            to_next.append(len(p))
            p += b'\x00\x00\x00\x00'
            p += b'\x02\x20' + struct.pack('<i', dflt) + b'\x7D' + T(col_f)
            p += b'\x38'                                            # br NEXT
            to_next.append(len(p))
            p += b'\x00\x00\x00\x00'
        for at in to_next:
            struct.pack_into('<i', p, at, len(p) - (at + 4))

    to_end = []

    def br(op):                                         # 长跳转，偏移稍后统一填到 END
        nonlocal p
        p += bytes([op])
        to_end.append(len(p))
        p += b'\x00\x00\x00\x00'
    if rules:                                           # 变身：没穿套装、穿着指定上衣
        p += parts() + b'\x7B' + T('CostumeId')
        br(0x3A)                                            # brtrue END：本来就穿着套装
        p += parts() + b'\x7B' + T('CostumeHeadId')
        br(0x3A)                                            # brtrue END：戴着套装头
        p += parts() + b'\x7B' + T('TopsId')                # 栈：上衣 ID
        hits = []
        for tops, _cos, _col in rules:
            p += b'\x25\x20' + struct.pack('<i', tops) + b'\x3B'    # dup; ldc.i4 上衣; beq HIT_k
            hits.append(len(p))
            p += b'\x00\x00\x00\x00'
        p += b'\x26'                                        # pop
        br(0x38)                                            # br END
        for k, (_tops, cos, col) in enumerate(rules):
            struct.pack_into('<i', p, hits[k], len(p) - (hits[k] + 4))
            p += b'\x26'                                    # HIT_k: pop（上衣 ID）
            p += parts() + b'\x20' + struct.pack('<i', cos) + b'\x7D' + T('CostumeId')
            p += b'\x02\x20' + struct.pack('<i', col) + b'\x7D' + T('CostumeColorTexture')
            p += b'\x02\x16\x20' + struct.pack('<i', cos) + b'\x16\x28' + struct.pack('<I', s['gm']) \
                + b'\x7D' + T('avatarModelName')            # avatarModelName = GetModelName(0, 套装, 0)
            br(0x38)                                        # br END
    end = len(p)
    for at in to_end:
        struct.pack_into('<i', p, at, end - (at + 4))
    code = mb['code']
    new_code = code[:s['cut']] + bytes(p) + code[s['cut']:]
    _decode_il(new_code)                                # 自检：能完整解码
    blob = _pack_method_blob(max(mb['maxs'], 6), mb['lsig'], new_code, (), mb.get('init_locals', True))
    return s['row'], s['rva'], blob


def _find_footer(a):
    """{'blob_off','blob_len','orig_vsz','row','orig_rva','new_rva','rules','at_sec_end'}；没有返回 None。"""
    if not a.sec_hdrs:
        return None
    _nm, _hoff, vsz, _va, rsz, rptr = a.sec_hdrs[-1]
    seg_end = rptr + min(len(a.raw) - rptr, max(vsz, rsz))
    seg = bytes(a.raw[rptr:seg_end])
    pos = seg.find(MAGIC_BEG)
    while pos >= 0:
        meta = rptr + pos + len(MAGIC_BEG)
        if meta + 24 <= seg_end:
            total_len, orig_vsz, row, orig_rva, new_rva, n = struct.unpack_from('<IIIIII', a.raw, meta)
            end_tag = meta + 24 + 16 * n
            if n <= MAX_RULES and end_tag + len(MAGIC_END) + 4 <= seg_end and \
                    bytes(a.raw[end_tag:end_tag + len(MAGIC_END)]) == MAGIC_END and \
                    struct.unpack_from('<I', a.raw, end_tag + len(MAGIC_END))[0] == total_len:
                fend = end_tag + len(MAGIC_END) + 4
                blob_off = fend - total_len
                if blob_off >= rptr:
                    rules = tuple(struct.unpack_from('<IIII', a.raw, meta + 24 + 16 * i) for i in range(n))
                    return {'blob_off': blob_off, 'blob_len': total_len, 'orig_vsz': orig_vsz, 'row': row,
                            'orig_rva': orig_rva, 'new_rva': new_rva, 'rules': rules,
                            'at_sec_end': fend == rptr + vsz}
        pos = seg.find(MAGIC_BEG, pos + 1)
    return None


def _entry_ok(a, info):
    return 1 <= info['row'] <= a.n_methods and \
        struct.unpack_from('<I', a.raw, a.m_start + (info['row'] - 1) * a.m_size)[0] == info['new_rva'] and \
        _body_ok(a, info['new_rva'])


def _unpatch_raw(raw):
    """去掉补丁：RVA 指回原函数、清零补丁块，补丁块在节末尾就把节缩回去。返回 (bytes, 是否改了)。"""
    raw = bytearray(raw)
    a = _Asm(raw)
    info = _find_footer(a)
    if not info:
        return bytes(raw), False
    row = info['row']
    if 1 <= row <= a.n_methods:
        q = a.m_start + (row - 1) * a.m_size
        cur = struct.unpack_from('<I', raw, q)[0]
        if cur == info['new_rva'] or not _body_ok(a, cur):
            struct.pack_into('<I', raw, q, info['orig_rva'])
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


def _apply_raw(raw, rules):
    """把补丁（规则 rules）写进明文 PE，返回 (新字节, 是否改了)。rules 为空就是去掉补丁。"""
    norm = norm_rules(rules)
    a = _Asm(bytearray(raw))
    cur = _find_footer(a)
    if cur and cur['rules'] == norm and norm and _entry_ok(a, cur):
        return bytes(raw), False
    changed = False
    if cur:
        raw, changed = _unpatch_raw(raw)
        a = _Asm(bytearray(raw))
    if not norm:
        return bytes(raw), changed
    row, orig_rva, body = _body(a, norm)
    raw = bytearray(raw)
    _nm, hoff, vsz, va, rsz, rptr = a.sec_hdrs[-1]
    pe_end = rptr + rsz
    if pe_end > len(raw) or len(raw) - pe_end > 4096:
        raise HotfixError('PE 结尾结构与预期不一致')
    trailer = bytes(raw[pe_end:])
    start = _align(vsz, 16)
    if start > rsz:
        raise HotfixError('最后一个节长度异常')
    buf = bytearray(body)
    new_rva = va + start
    buf += b'\x00' * (_align(len(buf), 4) - len(buf))
    footer_len = len(MAGIC_BEG) + 24 + 16 * len(norm) + len(MAGIC_END) + 4
    total_len = (start - vsz) + len(buf) + footer_len
    buf += MAGIC_BEG + struct.pack('<IIIIII', total_len, vsz, row, orig_rva, new_rva, len(norm))
    for r in norm:
        buf += struct.pack('<IIII', *r)
    buf += MAGIC_END + struct.pack('<I', total_len)
    new_vsz = start + len(buf)
    new_rsz = _align(new_vsz, a.file_align)
    out = bytearray(raw[:rptr + start]) + buf
    out += b'\x00' * (rptr + new_rsz - len(out))
    out += trailer
    struct.pack_into('<I', out, hoff + 8, new_vsz)
    struct.pack_into('<I', out, hoff + 16, new_rsz)
    struct.pack_into('<I', out, a.opt + 56, _align(va + new_vsz, a.sect_align))
    a2 = _Asm(out)
    struct.pack_into('<I', out, a2.m_start + (row - 1) * a2.m_size, new_rva)
    chk = _find_footer(_Asm(out))
    if not chk or chk['rules'] != norm or not _entry_ok(_Asm(out), chk):
        raise HotfixError('乐园小人补丁写完校验没通过')
    return bytes(out), True


def state_of(raw):
    """{'state': 'orig'|'patched'|'partial'|'unknown', 'rules': [...], 'why': ''}"""
    try:
        a = _Asm(_plain(raw))
        info = _find_footer(a)
        if not info:
            _site(a)
            return {'state': 'orig', 'rules': []}
        return {'state': 'patched' if _entry_ok(a, info) else 'partial', 'rules': [list(r) for r in info['rules']]}
    except HotfixError as ex:
        return {'state': 'unknown', 'rules': [], 'why': str(ex)}


def status(data_dir):
    out = []
    for p in copies(data_dir):
        try:
            info = state_of(gamefs.FS.read(p))
        except Exception as ex:
            info = {'state': 'unknown', 'rules': [], 'why': str(ex)}
        out.append({'path': p, **info})
    return out


def applied_rules(data_dir):
    """游戏会加载的那份副本里现在打着的规则（没打 / 认不出返回 []）。"""
    sts = status(data_dir)
    act = _active_copy([s['path'] for s in sts])
    for s in sts:
        if s['path'] == act and s['state'] == 'patched':
            return [tuple(r) for r in s['rules']]
    return []


def apply(data_dir, rules):
    """给所有副本按规则打补丁（rules 为空 = 去掉）。返回 (改了的副本数, 失败 [(路径, 原因)], 跳过的旧副本 [(路径, 原因)])。"""
    norm = norm_rules(rules)
    n, bad, skipped = 0, [], []
    sts = status(data_dir)
    active = _active_copy([s['path'] for s in sts])
    for st in sts:
        p = st['path']
        stale = active is not None and p != active
        if st['state'] == 'unknown' and norm:
            (skipped if stale else bad).append((p, st.get('why', '')))
            continue
        if st['state'] == 'orig' and not norm:
            continue
        try:
            cur = gamefs.FS.read(p)
            new_plain, changed = _apply_raw(bytes(_plain(cur)), norm)
            if changed:
                gamefs.FS.write_atomic(p, _encode_like(cur, new_plain))
                n += 1
        except HotfixError as ex:
            (skipped if stale else bad).append((p, str(ex)))
    return n, bad, skipped


def revert(data_dir):
    """所有副本去掉补丁，返回去掉的份数。"""
    n = 0
    for p in copies(data_dir):
        try:
            cur = gamefs.FS.read(p)
            new_plain, changed = _unpatch_raw(bytes(_plain(cur)))
            if changed:
                gamefs.FS.write_atomic(p, _encode_like(cur, new_plain))
                n += 1
        except Exception:
            continue
    return n


__all__ = ['norm_rules', 'copies', 'status', 'applied_rules', 'apply', 'revert', 'state_of', 'HotfixError',
           '_copy_ver']
