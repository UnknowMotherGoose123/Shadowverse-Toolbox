"""游戏代码补丁：诊断（记录开局被踢的原因）。

2026-12-21 从 hotfix.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import struct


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


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .points import (HotfixError)  # noqa: E402
from .foil import (_decode_il, _parse_method_blob, _rewrite_il)  # noqa: E402
