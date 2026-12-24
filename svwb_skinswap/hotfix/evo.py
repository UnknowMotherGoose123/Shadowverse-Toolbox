"""游戏代码补丁：一代主战者进化时卡牌的位置、进化后立绘和表情。

2026-12-21 从 hotfix.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import struct


# ------------------------------------------------------------------ 一代主战者：进化时卡牌放左上角
# 随从进化时，放大的卡牌停在哪、多大，由 BattleParameter 里按屏幕比例的几组参数决定（EvolveStartPath、EvolveCardScale…）。
# 游戏按主战者的 SkinType 选：豪华皮肤（SkinType 1）用 HighRank 那组——卡牌在左上角、约半屏高，人物特写在右；
# 其它皮肤用普通那组——卡牌在中间偏左、几乎占满屏高。一代主战者的进化是全屏特写、脸在正中，普通那组会把脸挡住。
# 补丁：BattleView.GetEvolveAspectRatioSetting / GetOpponentEvolveAspectRatioSetting 开头加一段——
#   当前（我方/对方）主战者的皮肤编号在名单里，就改用豪华皮肤那组卡牌位置（我方 GetHighRankEvolveAspectRatioSetting，
#   对方 GetOpponentHighRankEvolveAspectRatioSetting——对方在屏幕上方，有自己的一组参数），其余照原逻辑。演出流程（EvolveVfx）不变，只换卡牌的位置/大小参数；名单外的主战者完全不受影响。
# 新函数体和尾部记录写在最后一个节末尾（和普卡闪卡同样的做法），MethodDef 的 RVA 指过去；还原时指回、清零。
# 第 1 版对方也用了我方那组（GetHighRankEvolveAspectRatioSetting）：对面和我用同一个皮肤、在名单里时，对面进化的卡牌
# 按我方的路径摆，看不到对面的进化动画（2026-12-06）。第 2 版对方改用对方那组；认到第 1 版就重打。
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
FRAME_TAG = 1 << 30             # 尾部记录里「加边框」名单的标记，见 split_vsids


def split_vsids(vals):
    """尾部记录里的「开场立绘」名单 → (名单, 「加边框」名单 {皮肤: (六张图所在的小头像编号)})。
    加边框的（2026-12-24）接在后面，每个数都带 FRAME_TAG，一位七个数：记录格式不变，旧版工具照样认得出、摘得掉，也不用升 EVO_VER。"""
    ids = tuple(v for v in vals if not v & FRAME_TAG)
    rest = [v ^ FRAME_TAG for v in vals if v & FRAME_TAG]
    return ids, {rest[i]: tuple(rest[i + 1:i + 7]) for i in range(0, len(rest) - 6, 7)}


def join_vsids(ids, frames):
    return tuple(ids) + tuple(v | FRAME_TAG for a, hs in sorted(frames.items()) for v in (a, *hs))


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
                    vsids, frames = split_vsids(vsids)
                    return {'blob_off': blob_off, 'blob_len': total_len, 'orig_vsz': orig_vsz,
                            'entries': entries, 'ids': tuple(ids), 'vsids': vsids, 'frames': frames,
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


# ------------------------------------------------------------------ 一代主战者「进化后立绘」
# 2026-12-08 圣辉女剑士在一代里有两套立绘，进化后头盔面罩是抬起来的；现在换进二代后，进化后还是进化前的样子。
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


# 进化后字幕（2026-12-08 圣辉女剑士进化后的字幕有问题）：双形态语音进化后播进化形态台词，字幕却还是普通形态的。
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


# 进化后字幕的兜底（2026-12-11：进化后字幕显示成「ET_excite_1000001306」）：OnEmote 补丁在游戏代码里，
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


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .points import (HotfixError, _Asm, _body_ok)  # noqa: E402
from .foil import (_align, _decode_il, _method_tok, _pack_method_blob, _parse_method_blob, _rewrite_il)  # noqa: E402
