"""伙伴显示：没带伙伴时，对战里自己这边也显示一个选定的伙伴（国服 NtPet 系统，Presentation.bytes 的代码补丁）。

对战开始时 BattlePresenter.InitializeNtPetAsync(ntPetId, isSelf, …) 按服务器下发的编号加载伙伴模型，编号 0（没带伙伴）直接返回，
不检查有没有这个伙伴；登场、进化、攻击、受击、结算的动作都由本机触发。补丁在这个方法开头插一段：

    if (isSelf && ntPetId == 0) ntPetId = 选定的编号;

只改本机显示：对手那边（isSelf 为假）、已经带了伙伴的不动，装备伙伴、保存卡组的请求和 DeckInfo.NtPetId 都不碰。
哪些对战类型显示伙伴、服务器的伙伴总开关，仍由游戏自己判断。匹配画面、乐园走别的代码，不在这里。

InitializeNtPetAsync 是异步方法的启动壳：只把参数存进状态机，没有异常处理，前面加代码不影响后面的相对跳转。
补丁块的装、拆和乐园小人、登录界面在一起（见 parkpatch），记录格式：BEG <总长, 原节长, 行号, 原 RVA, 新 RVA, 伙伴编号> END <总长>。
"""
import struct

from .hotfix import HotfixError, _body_ok, _decode_il, _pack_method_blob, _parse_method_blob

NS, TN, FN = 'Wizard2.Presentation.Battle', 'BattlePresenter', 'InitializeNtPetAsync'
BEG = b'SVWBPETS1'
END = b'1STEPBWVS'


def norm_pet(pet):
    """伙伴编号（1000100 这种 7 位数）或 None。"""
    try:
        pet = int(pet)
    except (TypeError, ValueError):
        return None
    return pet if 1000000 <= pet <= 9999999 else None


def site(a):
    """InitializeNtPetAsync 的 (行号, RVA, 方法体)；认不出抛 HotfixError。"""
    rows = [(r, rva) for r, (nm, rva) in a.methods_of(NS, TN).items() if nm == FN and rva]
    if len(rows) != 1:
        raise HotfixError(f'找不到唯一的 BattlePresenter.InitializeNtPetAsync（找到 {len(rows)} 个，游戏代码可能更新了）')
    row, rva = rows[0]
    mb = _parse_method_blob(a, rva)
    code = mb['code']
    if mb['eh']:
        raise HotfixError('InitializeNtPetAsync 带异常处理，结构和预期不一样')
    # 确认参数顺序：ldloca.s 0; ldarg.1; stfld ntPetId 和 ldloca.s 0; ldarg.2; stfld isSelf
    for arg, name, sig in ((3, 'ntPetId', b'\x06\x08'), (4, 'isSelf', b'\x06\x02')):      # int、bool
        at = code.find(bytes((0x12, 0, arg, 0x7D)))
        tok = struct.unpack_from('<I', code, at + 4)[0] if 0 <= at <= len(code) - 8 else 0
        if tok >> 24 != 0x04 or a.field(tok & 0xFFFFFF) != (name, sig):
            raise HotfixError(f'InitializeNtPetAsync 的参数 {name} 和预期不一样（游戏代码可能更新了）')
    return row, rva, mb


def body(a, pet):
    """加了开头那段的新方法体：(行号, 原 RVA, 方法体)。"""
    row, rva, mb = site(a)
    head = (b'\x04\x2C\x0A'                                 # ldarg.2; brfalse.s 原代码：对手那边不动
            b'\x03\x2D\x07'                                 # ldarg.1; brtrue.s 原代码：已经带了伙伴
            b'\x20' + struct.pack('<i', pet) + b'\x10\x01')  # ldc.i4 编号; starg.s 1
    code = head + mb['code']
    _decode_il(code)                                        # 自检：能完整解码
    return row, rva, _pack_method_blob(max(mb['maxs'], 1), mb['lsig'], code, (), mb.get('init_locals', True))


def find_footer(a):
    """{'blob_off','blob_len','orig_vsz','row','orig_rva','new_rva','pet','at_sec_end'}；没有返回 None。"""
    if not a.sec_hdrs:
        return None
    _nm, _hoff, vsz, _va, rsz, rptr = a.sec_hdrs[-1]
    seg_end = rptr + min(len(a.raw) - rptr, max(vsz, rsz))
    seg = bytes(a.raw[rptr:seg_end])
    pos = seg.find(BEG)
    while pos >= 0:
        meta = rptr + pos + len(BEG)
        end_tag = meta + 24
        fend = end_tag + len(END) + 4
        if fend <= seg_end and bytes(a.raw[end_tag:end_tag + len(END)]) == END:
            total, orig_vsz, row, orig_rva, new_rva, pet = struct.unpack_from('<IIIIII', a.raw, meta)
            if struct.unpack_from('<I', a.raw, end_tag + len(END))[0] == total and fend - total >= rptr:
                return {'blob_off': fend - total, 'blob_len': total, 'orig_vsz': orig_vsz, 'row': row,
                        'orig_rva': orig_rva, 'new_rva': new_rva, 'pet': pet, 'at_sec_end': fend == rptr + vsz}
        pos = seg.find(BEG, pos + 1)
    return None


def entry_ok(a, info):
    return 1 <= info['row'] <= a.n_methods and \
        struct.unpack_from('<I', a.raw, a.m_start + (info['row'] - 1) * a.m_size)[0] == info['new_rva'] and \
        _body_ok(a, info['new_rva'])
