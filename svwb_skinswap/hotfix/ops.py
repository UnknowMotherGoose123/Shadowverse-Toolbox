"""游戏代码补丁：开场 VS 立绘，以及总入口 apply / revert / repair / status / analyze。

2026-12-21 从 hotfix.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import os
import re
import struct
from .. import errlog
from ..contentmemo import by_content
from .. import gamefs


# ------------------------------------------------------------------ 开场 VS 立绘按皮肤自己的编号加载（2026-12-13）
# 现象（一代主战者、普通换皮都有）：对战开场的 VS 画面显示原版立绘，局内点暂停菜单看到的却是替换后的。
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


# ------------------------------------------------------------------ 没有专属边框的皮肤也显示边框（2026-12-24）
# 主数据里把皮肤改成「只有专属边框」（SkinType 2、底子是自己）后，游戏按它自己的编号找边框图，可它没有这些图。
# 工具把六张图放进几个小头像包（Card/Header/log_leader_{编号}）：那种包里只有贴图，游戏也只按贴图类型读，
# 多放一张同名的精灵图不影响原来的头像。这里让名单里的皮肤改去那几个包读：
#   ① BattleLeaderView.LoadLeaderSkinAsync：战斗边框、遮罩
#   ② BattleEvolveObjBase.LoadFrameSprite(底子编号, 是不是超进化)：进化点框，没有进化点和有进化点各一张
# 都插在「拼好路径」和 LoadOnScene<Sprite> 之间：编号在名单里就丢掉拼好的路径，换成小头像包的。名单外的不变。
# 补丁没打上时游戏读不到图，照旧显示默认边框。
FRAME_ART = ('UI/LeaderSkinFrame/utx_base_btl_leader_{0}', 'Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_{0}',
             'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{0}{1}_disable', 'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{0}{1}_active')
FRAME_HOST = 'Card/Header/log_leader_{0}'


def norm_frames(frames):
    """{皮肤: 六个小头像编号（战斗边框、遮罩、没有进化点、有进化点、超进化没有、超进化有）}，写法不对的不要。"""
    out = {}
    for a, hs in (frames or {}).items():
        a, hs = norm_evo_ids([a]), tuple(int(h) for h in hs)
        if a and len(hs) == 6 and all(0 < h < FRAME_TAG for h in hs):
            out[a[0]] = hs
    return dict(sorted(out.items()))


def _call_tok(ins):
    return struct.unpack_from('<I', ins[1], 1)[0] if len(ins[1]) == 5 and ins[1][0] in (0x28, 0x6F) else 0


def _frame_sites(a):
    """(四处要插的 [(方法行, RVA, 插入偏移, 取皮肤编号的字节, 第几种图)], 小头像路径的 ldstr, 拼路径那个调用)。认不出抛 HotfixError。"""
    path = _find_unique_method(a, 'Wizard2.View', 'BattleViewUtil', 'GetLeaderHeaderTexturePath')
    base = _all_method_toks(a, 'Wizard2.View', 'BattleLeaderView', 'get_BaseIdNumber')
    head = _decode_il(_parse_method_blob(a, path[1])['code'])
    if (len(head) < 3 or head[0][1][0] != 0x72 or a.user_string(struct.unpack_from('<I', head[0][1], 1)[0] & 0xFFFFFF) != FRAME_HOST
            or not _call_tok(head[2]) or len(base) != 1):
        raise HotfixError('找不到主战者小头像的路径（游戏代码可能更新了）')
    todo = [(r, v) for r, v, _c in _sm_movenexts(a, '<LoadLeaderSkinAsync>d__')]
    todo.append(_find_unique_method(a, 'Wizard2.View', 'BattleEvolveObjBase', 'LoadFrameSprite'))
    out = []
    for row, rva in todo:
        ins = _decode_il(_parse_method_blob(a, rva)['code'])
        for j, (_o, b, _k, _t) in enumerate(ins):
            kind = b[0] == 0x72 and a.user_string(struct.unpack_from('<I', b, 1)[0] & 0xFFFFFF)
            if kind not in FRAME_ART:
                continue
            kind = FRAME_ART.index(kind)
            # 往后第二个调用就是 LoadOnScene（第一个拼路径；读战斗边框和遮罩时前面还有一个取底子编号的）
            calls = [k for k in range(j + 1, min(j + 10, len(ins))) if _call_tok(ins[k])]
            who = b'\x03'                                        # LoadFrameSprite 的第一个参数
            if kind < 2:
                if len(calls) < 3 or _call_tok(ins[calls[0]]) not in base or calls[0] != j + 2:
                    raise HotfixError('读战斗边框的代码和预期不一样（游戏代码可能更新了）')
                who = ins[j + 1][1] + ins[j + 2][1]
                calls = calls[1:]
            if len(calls) < 2 or calls[1] != calls[0] + 1:
                raise HotfixError('读边框图的代码和预期不一样（游戏代码可能更新了）')
            out.append((row, rva, ins[calls[1]][0], who, kind))
    if sorted(x[4] for x in out) != [0, 1, 2, 3]:
        raise HotfixError('读边框图的代码找得不全（游戏代码可能更新了）')
    return out, head[0][1], head[2][1]


def _frame_insert(who, kind, frames, ldpath, fmt):
    """插进去的代码。进来时栈顶是拼好的路径；皮肤在名单里就换成小头像包的路径。"""
    def ldc(v):
        return b'\x20' + struct.pack('<i', v)
    p, ends = bytearray(), []
    for skin, hs in frames.items():
        if kind < 2:
            pick = ldc(hs[kind])
        else:                                                   # ldarg.2（是不是超进化）; brtrue.s; 普通; br.s; 超进化
            pick = b'\x04\x2D\x07' + ldc(hs[kind]) + b'\x2B\x05' + ldc(hs[kind + 2])
        body = b'\x26' + ldpath + pick + fmt + b'\x38\x00\x00\x00\x00'       # pop; 新路径; br 结尾
        p += who + ldc(skin) + b'\x40' + struct.pack('<i', len(body)) + body     # 编号; bne.un 下一位
        ends.append(len(p) - 4)
    for x in ends:
        struct.pack_into('<i', p, x, len(p) - (x + 4))
    return bytes(p)


def _frame_bodies(a, frames):
    """加边框补丁的新方法体 [(MethodDef 行, 原 RVA, 新方法体)]。认不出代码抛 HotfixError。"""
    if not frames:
        return []
    sites, ldpath, fmt = _frame_sites(a)
    by = {}
    for row, rva, at, who, kind in sites:
        by.setdefault((row, rva), {})[at] = _frame_insert(who, kind, frames, ldpath, fmt)
    return [(row, rva, _rewrite_il(a, rva, ins_map, extra_stack=2)) for (row, rva), ins_map in by.items()]


def _evo_apply_raw(raw, ids, diag=False, zevo=False, vsown=(), tracker=False, frames=None):
    """把一代进化补丁（名单 ids）、诊断补丁（diag）、一代「进化后立绘」补丁（zevo）、开场立绘按自己编号（名单 vsown）、
    给没有专属边框的皮肤加边框（frames，见 norm_frames）写进明文 PE，返回 (新字节, 是否改了)。都不要就是去掉补丁。"""
    norm = norm_evo_ids(ids)
    vsn, frm = norm_evo_ids(vsown), norm_frames(frames)
    a = _Asm(bytearray(raw))
    cur = _evo_find_footer(a)
    if (cur and cur['ver'] == EVO_VER and cur['ids'] == norm and cur.get('vsids', ()) == vsn
            and cur.get('frames', {}) == frm and (norm or diag or zevo or vsn or tracker or frm)
            and _diag_in(a, cur) == bool(diag) and _zevo_in(a, cur) == bool(zevo)
            and _tracker_state(a, cur) == ('new' if tracker else '')
            and _evo_entries_ok(a, cur)):
        return bytes(raw), False
    changed = False
    if cur:
        raw, changed = _evo_unpatch_raw(raw)
        a = _Asm(bytearray(raw))
    if not norm and not diag and not zevo and not vsn and not tracker and not frm:
        return bytes(raw), changed
    bodies = ((_evo_bodies(a, norm) if norm else []) + (_diag_bodies(a) if diag else [])
              + (_zevo_bodies(a) if zevo else []) + (_vsown_bodies(a, vsn) if vsn else [])
              + (_frame_bodies(a, frm) if frm else []) + (_tracker_bodies(a) if tracker else []))
    if len({b[0] for b in bodies}) != len(bodies):
        raise HotfixError('两个补丁要改同一个方法')
    vsn = join_vsids(vsn, frm)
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
                'vsown': list(info.get('vsids') or ()), 'frames': info.get('frames') or {}, 'tracker': trk in ('new', 'part'), 'tracker_old': trk == 'old', 'tracker_part': trk == 'part'}
    except HotfixError as ex:
        return {'evo': 'unknown', 'evo_ids': [], 'evo_why': str(ex)}


OPP_EVO_RUN_PREFIX = '<Run>d__'                     # EvolveVfx.Run 的状态机（我方/对手/豪华进化共用）
OPP_EVO_ISALLY = ('Wizard2.View', 'EvolveVfx', 'get_IsAlly')
OPP_EVO_PLAY = ('Wizard2.View', 'BattleLeaderView', 'PlayEvolveMotionAsync')
OPP_EVO_NEW = b'\x17\x00\x00\x00\x00\x00'                 # ldc.i4.1; nop ×5


def _opp_evo_point(a):
    """（2026-12-07 试过后改回了原版，core 已不再打这个补丁；保留定位，用来识别和还原打过的。）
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
            errlog.note()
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
    except FileNotFoundError:
        pass                                  # 手机版没有 app.info，也没有 LocalLow 那份
    except Exception:
        errlog.note()
    return [os.path.normpath(os.path.join(p, name)) for p in cands
            if gamefs.FS.isfile(os.path.join(p, name))]


def _copy_ver(d):
    """副本目录里的热更新版本号（游戏按它决定加载哪份代码）。"""
    for nm in ('version_windows.txt', 'version_android.txt', 'version_ios.txt'):
        try:
            txt = gamefs.FS.read(os.path.join(d, nm)).decode('utf-8', 'replace').strip()
        except Exception:
            errlog.note()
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


def live_copies(sts):
    """status() 的结果里只留游戏会加载的副本：版本号不低于当前生效那份的。读不出版本号的也留着（宁可多提示，不能漏报）。"""
    act = _active_copy([st['path'] for st in sts])
    ver = _copy_ver(os.path.dirname(act)) if act else None
    if not ver:
        return list(sts)
    out = []
    for st in sts:
        v = ver if st['path'] == act else _copy_ver(os.path.dirname(st['path']))
        if not v or v >= ver:
            out.append(st)
    return out


def _note_miss(p, stale, why, bad, skipped):
    """这份代码没打上补丁：游戏不会加载的旧副本只记一笔，不当失败报给用户。"""
    if stale:
        skipped.append((p, _copy_ver(os.path.dirname(p)), why))
    else:
        bad.append((p, why))


def _frame_usable(p, stale, plain, frames, bad, skipped):
    """这份代码打不打得上加边框补丁：打得上返回名单，认不出就记下原因、返回空（不拖累别的补丁）。"""
    frames = norm_frames(frames)
    try:
        _frame_bodies(_Asm(bytearray(plain)), frames)
        return frames
    except HotfixError as ex:
        _note_miss(p, stale, f'加边框补丁没打上，这几位显示默认边框：{ex}', bad, skipped)
        return {}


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
          zevo=False, vsown_ids=(), tracker=False, frames=None):
    """给所有副本打补丁（已打过的点跳过）。card：卡面异画；home：主页插画语音包；frame_gold：战场暗金框校验；
    foil_scenes：普卡显示为闪卡的生效场景（'battle'|'deck'|'collection' 的子集）；
    evo_ids：进化时卡牌放左上角（借豪华皮肤那组卡牌位置）的主战者皮肤编号（一代主战者用）。
    opp_evo：对手进化时主战者也出框、全屏播放进化动作（和我方一样），见 _opp_evo_point。
    diag：诊断补丁，开局被踢回标题时把被吞掉的异常写进游戏日志，见 _diag_bodies。
    zevo：一代主战者「进化后立绘」，进化后改播骨骼里登记的进化后动作，见 _zevo_bodies（2026-12-08）。
    vsown_ids：开场 VS 立绘按皮肤自己的编号加载的皮肤（工具改过底子编号的目标），见 _vsown_bodies（2026-12-13）。
    tracker：记牌器（测试），把自己的卡组和打出的牌写进游戏日志，见 _tracker_bodies（2026-12-18）。
    frames：给没有专属边框的皮肤加边框，见 norm_frames、_frame_bodies（2026-12-24）。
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
        need_evo_op = bool(norm_evo) or diag or zevo or bool(norm_vs) or tracker or bool(frames) or st.get('evo') in ('patched', 'partial')
        if need_evo_op and st.get('evo') in ('patched', 'partial'):
            try:
                stripped = _evo_strip(gamefs.FS.read(p))
                if stripped is not None:
                    gamefs.FS.write_atomic(p, stripped)
            except HotfixError as ex:
                _note_miss(p, stale, str(ex), bad, skipped)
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
                    _note_miss(p, stale, f'普卡显示为闪卡没打上：{ex}', bad, skipped)
        if norm_evo or diag or zevo or norm_vs or tracker or frames:
            ids_now = norm_evo
            if norm_evo and st.get('evo') == 'unknown':
                if stale:
                    skipped.append((p, _copy_ver(os.path.dirname(p)), st.get('evo_why') or '找不到进化卡牌位置的代码'))
                else:
                    bad.append((p, st.get('evo_why') or '找不到进化卡牌位置的代码（游戏代码可能更新了）'))
                ids_now = ()
            if ids_now or diag or zevo or norm_vs or tracker or frames:
                cur_raw = gamefs.FS.read(p)
                plain = bytes(_plain(cur_raw))
                diag_now, zevo_now, vs_now, trk_now = bool(diag), bool(zevo), norm_vs, bool(tracker)
                frm_now = _frame_usable(p, stale, plain, frames, bad, skipped)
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
                    new_plain, changed = _evo_apply_raw(plain, ids_now, diag_now, zevo_now, vs_now, trk_now, frm_now)
                except HotfixError as ex:
                    new_plain, changed = plain, False
                    if diag_now:
                        # 诊断补丁认不出代码不能拖累一代进化补丁：去掉诊断再打一次
                        why = f'诊断补丁没打上：{ex}'
                        (skipped.append((p, _copy_ver(os.path.dirname(p)), why)) if stale else bad.append((p, why)))
                        diag_now = False
                        if ids_now or zevo_now or vs_now or trk_now or frm_now:
                            try:
                                new_plain, changed = _evo_apply_raw(plain, ids_now, False, zevo_now, vs_now, trk_now, frm_now)
                            except HotfixError as ex2:
                                _note_miss(p, stale, str(ex2), bad, skipped)
                                ids_now, zevo_now, vs_now, trk_now, frm_now = (), False, (), False, {}
                    else:
                        _note_miss(p, stale, str(ex), bad, skipped)
                        ids_now, zevo_now, vs_now, trk_now, frm_now = (), False, (), False, {}
                if changed:
                    gamefs.FS.write_atomic(p, _encode_like(cur_raw, new_plain))
                if ids_now or diag_now or zevo_now or vs_now or trk_now or frm_now:
                    items.append({'evo': list(ids_now), 'diag': diag_now, 'zevo': zevo_now, 'vsown': list(vs_now),
                                  'tracker': trk_now, 'frames': sorted(frm_now)})
        if items:
            rec[p] = items
    return rec, bad, skipped


def revert(rec):
    """按记录把补丁改回原样（文件已被游戏更新覆盖的跳过）。返回还原的份数。
    有文件读不了或写不进去时，其余的照样还原完，最后抛 gamefs.FilesBusy，记录要留着下次再还原。"""
    n, busy, err = 0, [], ''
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
                errlog.note()
            # 按打补丁的反顺序撤：进化 → 闪卡 → 其它（2026-12-24 以前闪卡最后撤，代码段长度对不回原版）
            try:
                foil_clean = _foil_fix_edits(bytes(raw), unpatch=True)
            except Exception:
                foil_clean = None
            if foil_clean is not None:
                raw = bytearray(foil_clean)
            # 高级异画判断按当前生效的元数据还原（开过 120 帧时元数据被搬走了，记录里的入口偏移是旧位置）
            try:
                pre = _premium_fix_edits(_Asm(_plain(bytes(raw))), unpatch=True)
            except Exception:
                pre = []
            # 记录里的原值以撤之前的内容为准来核对：上一步估出来的代码段长度会少掉末尾本来就是 0 的几个字节，
            # 手机版比对代码时就一直当成还有补丁、不把版本号改回去（2026-12-24）
            edits = []
            for r in items:
                if isinstance(r, dict) and 'off' in r and r.get('orig') and r.get('new'):
                    orig, new = bytes.fromhex(r['orig']), bytes.fromhex(r['new'])
                    if len(orig) == len(new) and raw[r['off']:r['off'] + len(new)] == new:
                        edits.append((r['off'], orig))
            for off, data in pre + edits:
                raw[off:off + len(data)] = data
            if edits or pre or evo_n or foil_clean is not None:
                gamefs.FS.write_atomic(p, bytes(raw))
                n += 1
        except OSError as ex:
            if gamefs.FS.getsize(p) >= 0:       # 文件还在，只是被占用；已经没有的跳过
                busy.append(p)
                err = str(ex)
    if busy:
        raise gamefs.FilesBusy(busy, n, err)
    return n


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .points import (CALLEE, HotfixError, TYPE_NAME, TYPE_NS, _Asm, _encode_like, _gold_frame_points, _plain,  # noqa: E402
    _points, _premium_fix_edits)
from .foil import (FOIL_SCENES, _align, _all_method_toks, _calls_any, _decode_il, _find_unique_method,  # noqa: E402
    _foil_apply_raw, _foil_fix_edits, _foil_state, _pack_method_blob, _parse_method_blob, _rewrite_il,
    _sm_movenexts)
from .evo import (EVO_MAGIC_BEG, EVO_MAGIC_END, EVO_VER, FRAME_TAG, _evo_bodies, _evo_entries_ok, _evo_find_footer,  # noqa: E402
    _evo_unpatch_raw, _zevo_bodies, _zevo_in, join_vsids, norm_evo_ids)
from .diag import (_diag_bodies, _diag_in)  # noqa: E402
from .tracker import (_tracker_bodies, _tracker_state)  # noqa: E402
