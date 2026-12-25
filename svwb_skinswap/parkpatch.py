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

同一个文件里还有「登录界面（标题画面）」补丁（2026-12-15）：TitlePresenter.SelectNextTitleData 原本按服务器下发的
列表轮换标题画面，补丁把它换成直接返回 new TitleData { image_id = 画面, sound_id = 音乐 }（画面 Prefab/UI/Title_编号、
音乐 mx_title_编号，都在游戏本体里）。「伙伴显示」补丁（2026-12-23）也在这个文件，见 petpatch。
几种补丁都把新方法体追加在最后一个节末尾，后追加的压在先追加的后面，
所以每次改动都先按「后追加的先拆」全部拆掉，再按 乐园 → 标题 → 伙伴 的顺序装回去，谁也不会把谁截断。
"""
import struct

from . import errlog
from . import gamefs
from . import petpatch
from .contentmemo import by_content
from .hotfix import (HotfixError, _Asm, _plain, _encode_like, _align, _parse_method_blob, _pack_method_blob,
                     _decode_il, _body_ok, _copy_ver, _active_copy, _tok_name, copies as _hf_copies)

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


TITLE_NS, TITLE_TN, TITLE_FN = 'Wizard2.Presentation', 'TitlePresenter', 'SelectNextTitleData'
TITLE_MODEL = ('Wizard2.Presentation', 'TitleModel', 'GetSimpleTitleData')
TITLE_BEG = b'SVWBTITL1'
TITLE_END = b'1LTITBWVS'


def norm_title(title):
    """(画面编号, 音乐编号) 或 None。编号是 5 位数（Title_10000 这种），不合法返回 None。"""
    try:
        img, snd = (int(x) for x in title[:2])
    except (TypeError, ValueError, IndexError):
        return None
    if not (10000 <= img <= 99999 and 10000 <= snd <= 99999):
        return None
    return img, snd


def _title_site(a):
    """SelectNextTitleData 的行号，和 GetSimpleTitleData 里抄来的 TitleData 构造函数 / 两个字段的令牌。"""
    rows = [r for r, (nm, rva) in a.methods_of(TITLE_NS, TITLE_TN).items() if nm == TITLE_FN and rva]
    if len(rows) != 1:
        raise HotfixError(f'找不到唯一的 TitlePresenter.SelectNextTitleData（找到 {len(rows)} 个，游戏代码可能更新了）')
    src = [rva for _r, (nm, rva) in a.methods_of(*TITLE_MODEL[:2]).items() if nm == TITLE_MODEL[2] and rva]
    if len(src) != 1:
        raise HotfixError('找不到 TitleModel.GetSimpleTitleData（游戏代码可能更新了）')
    code = _parse_method_blob(a, src[0])['code']
    # newobj ctor; dup; ldc.i4 X; stfld image_id; dup; ldc.i4 X; stfld sound_id; ret
    if len(code) != 28 or code[0] != 0x73 or code[5:7] != b'\x25\x20' or code[11] != 0x7D or \
            code[16:18] != b'\x25\x20' or code[22] != 0x7D or code[27] != 0x2A:
        raise HotfixError('TitleModel.GetSimpleTitleData 的写法和预期不一样（游戏代码可能更新了）')
    ctor, f_img, f_snd = (struct.unpack_from('<I', code, k)[0] for k in (1, 12, 23))
    if _tok_name(a, f_img) != 'image_id' or _tok_name(a, f_snd) != 'sound_id':
        raise HotfixError('TitleData 的字段名和预期不一样（游戏代码可能更新了）')
    return {'row': rows[0], 'rva': a.method(rows[0])[1], 'ctor': ctor, 'img': f_img, 'snd': f_snd}


def _title_body(a, title):
    s = _title_site(a)
    img, snd = title
    code = (b'\x73' + struct.pack('<I', s['ctor'])
            + b'\x25\x20' + struct.pack('<i', img) + b'\x7D' + struct.pack('<I', s['img'])
            + b'\x25\x20' + struct.pack('<i', snd) + b'\x7D' + struct.pack('<I', s['snd'])
            + b'\x2A')
    _decode_il(code)
    return s['row'], s['rva'], _pack_method_blob(3, 0, code)


def _find_title_footer(a):
    """{'blob_off','blob_len','orig_vsz','row','orig_rva','new_rva','title','at_sec_end'}；没有返回 None。"""
    if not a.sec_hdrs:
        return None
    _nm, _hoff, vsz, _va, rsz, rptr = a.sec_hdrs[-1]
    seg_end = rptr + min(len(a.raw) - rptr, max(vsz, rsz))
    seg = bytes(a.raw[rptr:seg_end])
    pos = seg.find(TITLE_BEG)
    while pos >= 0:
        meta = rptr + pos + len(TITLE_BEG)
        end_tag = meta + 28
        if end_tag + len(TITLE_END) + 4 <= seg_end and \
                bytes(a.raw[end_tag:end_tag + len(TITLE_END)]) == TITLE_END:
            total_len, orig_vsz, row, orig_rva, new_rva, img, snd = struct.unpack_from('<IIIIIII', a.raw, meta)
            if struct.unpack_from('<I', a.raw, end_tag + len(TITLE_END))[0] == total_len:
                fend = end_tag + len(TITLE_END) + 4
                blob_off = fend - total_len
                if blob_off >= rptr:
                    return {'blob_off': blob_off, 'blob_len': total_len, 'orig_vsz': orig_vsz, 'row': row,
                            'orig_rva': orig_rva, 'new_rva': new_rva, 'title': (img, snd),
                            'at_sec_end': fend == rptr + vsz}
        pos = seg.find(TITLE_BEG, pos + 1)
    return None


def _entry_ok(a, info):
    return 1 <= info['row'] <= a.n_methods and \
        struct.unpack_from('<I', a.raw, a.m_start + (info['row'] - 1) * a.m_size)[0] == info['new_rva'] and \
        _body_ok(a, info['new_rva'])


def _undo(raw, info):
    """按一条记录还原：RVA 指回原函数、清零补丁块，补丁块在节末尾就把节缩回去。"""
    raw = bytearray(raw)
    a = _Asm(raw)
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
        return bytes(out)
    return bytes(raw)


def _unpatch_raw(raw):
    """去掉这个文件里的全部补丁（乐园小人 + 登录界面 + 伙伴显示），后追加的先拆。返回 (bytes, 是否改了)。"""
    changed = False
    for _ in range(8):
        a = _Asm(bytearray(raw))
        found = [x for x in (_find_footer(a), _find_title_footer(a), petpatch.find_footer(a)) if x]
        if not found:
            break
        raw = _undo(raw, max(found, key=lambda x: x['blob_off']))
        changed = True
    return bytes(raw), changed


def _append(raw, row, orig_rva, body, beg, extra, end):
    """新方法体 + 记录追加到最后一个节末尾，MethodDef 第 row 行的 RVA 指过去。
    记录：beg + <总长, 原节长, 行号, 原 RVA, 新 RVA> + extra + end + <总长>（乐园小人的格式一直是这样）。"""
    a = _Asm(bytearray(raw))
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
    footer_len = len(beg) + 20 + len(extra) + len(end) + 4
    total_len = (start - vsz) + len(buf) + footer_len
    buf += beg + struct.pack('<IIIII', total_len, vsz, row, orig_rva, new_rva) + extra
    buf += end + struct.pack('<I', total_len)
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
    return bytes(out)


def _current(a):
    """(乐园规则, 登录界面 (画面, 音乐) 或 None, 伙伴编号或 None, 都完好)。"""
    pk, tt, pt = _find_footer(a), _find_title_footer(a), petpatch.find_footer(a)
    ok = all(_entry_ok(a, x) for x in (pk, tt, pt) if x)
    return tuple(pk['rules'] if pk else ()), (tt['title'] if tt else None), (pt['pet'] if pt else None), ok


def _apply_raw(raw, rules, title=None, pet=None):
    """把补丁写进明文 PE，返回 (新字节, 是否改了)。rules 空、title 和 pet 为 None 就是全部去掉。"""
    norm, title, pet = norm_rules(rules), norm_title(title) if title else None, petpatch.norm_pet(pet)
    if _current(_Asm(bytearray(raw))) == (norm, title, pet, True):
        return bytes(raw), False
    raw, changed = _unpatch_raw(raw)
    if norm:
        row, orig_rva, body = _body(_Asm(bytearray(raw)), norm)
        extra = struct.pack('<I', len(norm)) + b''.join(struct.pack('<IIII', *r) for r in norm)
        raw = _append(raw, row, orig_rva, body, MAGIC_BEG, extra, MAGIC_END)
        changed = True
    if title:
        row, orig_rva, body = _title_body(_Asm(bytearray(raw)), title)
        raw = _append(raw, row, orig_rva, body, TITLE_BEG, struct.pack('<II', *title), TITLE_END)
        changed = True
    if pet:
        row, orig_rva, body = petpatch.body(_Asm(bytearray(raw)), pet)
        raw = _append(raw, row, orig_rva, body, petpatch.BEG, struct.pack('<I', pet), petpatch.END)
        changed = True
    if _current(_Asm(bytearray(raw))) != (norm, title, pet, True):
        raise HotfixError('乐园小人 / 登录界面 / 伙伴显示补丁写完校验没通过')
    return bytes(raw), changed


def _apply_known(raw, norm, title, pet):
    """三种补丁一起打；有认不出的（游戏更新改了那一处）只去掉那一种，别的照打。返回 (新字节, 是否改了, [原因])。"""
    try:
        return (*_apply_raw(raw, norm, title, pet), [])
    except HotfixError as ex:
        first = ex
    ok, why = {}, []
    for k, label, args in (('norm', '乐园小人', (norm, None, None)), ('title', '登录界面', ((), title, None)), ('pet', '伙伴显示', ((), None, pet))):
        ok[k] = None
        if any(args):
            try:
                _apply_raw(raw, *args)
                ok[k] = next(filter(None, args))
            except HotfixError as ex:
                why.append(f'{label}：{ex}')
    if not why:
        raise first                         # 单独都行、放在一起不行：不是认不出代码
    return (*_apply_raw(raw, ok['norm'] or (), ok['title'], ok['pet']), why)


@by_content()
def state_of(raw):
    """{'state': 'orig'|'patched'|'partial'|'unknown', 'rules': [...], 'title': [画面, 音乐] 或 None, 'pet': 编号或 None, 'why': ''}"""
    try:
        a = _Asm(_plain(raw))
        rules, title, pet, ok = _current(a)
        if not rules and not title and not pet:
            return {'state': 'orig', 'rules': [], 'title': None, 'pet': None}
        return {'state': 'patched' if ok else 'partial', 'rules': [list(r) for r in rules],
                'title': list(title) if title else None, 'pet': pet}
    except HotfixError as ex:
        return {'state': 'unknown', 'rules': [], 'title': None, 'pet': None, 'why': str(ex)}


def status(data_dir):
    out = []
    for p in copies(data_dir):
        try:
            info = state_of(gamefs.FS.read(p))
        except Exception as ex:
            info = {'state': 'unknown', 'rules': [], 'title': None, 'pet': None, 'why': str(ex)}
        out.append({'path': p, **info})
    return out


def _active_state(data_dir):
    sts = status(data_dir)
    act = _active_copy([s['path'] for s in sts])
    for s in sts:
        if s['path'] == act and s['state'] == 'patched':
            return s
    return None


def applied_rules(data_dir):
    """游戏会加载的那份副本里现在打着的规则（没打 / 认不出返回 []）。"""
    s = _active_state(data_dir)
    return [tuple(r) for r in s['rules']] if s else []


def applied_title(data_dir):
    """游戏会加载的那份副本里现在固定的登录界面 (画面, 音乐)；没打返回 None。"""
    s = _active_state(data_dir)
    return tuple(s['title']) if s and s.get('title') else None


def applied_pet(data_dir):
    """游戏会加载的那份副本里现在打着的伙伴编号；没打返回 None。"""
    s = _active_state(data_dir)
    return s.get('pet') if s else None


def title_supported(data_dir):
    """游戏代码里认得出登录界面补丁要改的地方吗：(能, 原因)。"""
    act = _active_copy(copies(data_dir))
    if not act:
        return False, '找不到游戏代码 Presentation.bytes'
    try:
        _title_site(_Asm(_plain(gamefs.FS.read(act))))
        return True, ''
    except HotfixError as ex:
        return False, str(ex)
    except Exception as ex:
        return False, f'读不了游戏代码（{ex}）'


def apply(data_dir, rules, title=None, pet=None):
    """给所有副本按规则打补丁（rules 空、title 和 pet 为 None = 去掉）。返回 (改了的副本数, 失败 [(路径, 原因)], 跳过的旧副本 [(路径, 原因)])。"""
    norm, title, pet = norm_rules(rules), norm_title(title) if title else None, petpatch.norm_pet(pet)
    want = bool(norm or title or pet)
    n, bad, skipped = 0, [], []
    sts = status(data_dir)
    active = _active_copy([s['path'] for s in sts])
    for st in sts:
        p = st['path']
        stale = active is not None and p != active
        if st['state'] == 'unknown' and want:
            (skipped if stale else bad).append((p, st.get('why', '')))
            continue
        if st['state'] == 'orig' and not want:
            continue
        try:
            cur = gamefs.FS.read(p)
            new_plain, changed, why = _apply_known(bytes(_plain(cur)), norm, title, pet)
            (skipped if stale else bad).extend((p, w) for w in why)
            if changed:
                gamefs.FS.write_atomic(p, _encode_like(cur, new_plain))
                n += 1
        except HotfixError as ex:
            (skipped if stale else bad).append((p, str(ex)))
    return n, bad, skipped


def revert(data_dir):
    """所有副本去掉补丁（乐园小人 + 登录界面 + 伙伴显示），返回去掉的份数。
    有文件读不了或写不进去时，其余的照样还原完，最后抛 gamefs.FilesBusy。"""
    n, busy, err = 0, [], ''
    for p in copies(data_dir):
        try:
            cur = gamefs.FS.read(p)
            new_plain, changed = _unpatch_raw(bytes(_plain(cur)))
            if changed:
                gamefs.FS.write_atomic(p, _encode_like(cur, new_plain))
                n += 1
        except OSError as ex:
            if gamefs.FS.getsize(p) >= 0:
                busy.append(p)
                err = str(ex)
        except Exception:
            errlog.note()
            continue
    if busy:
        raise gamefs.FilesBusy(busy, n, err)
    return n


__all__ = ['norm_rules', 'norm_title', 'copies', 'status', 'applied_rules', 'applied_title', 'applied_pet', 'title_supported',
           'apply', 'revert', 'state_of', 'HotfixError', '_copy_ver']
