"""国际服卡面异画用的原生代码补丁（直接改 GameAssembly.dll 的机器码）。

国际服没有 HybridCLR 热更新程序集（``StreamingAssets/Hotfix/Release`` 下没有 View.bytes），
国服 hotfix.py 改的那几处 C# 逻辑在国际服里编译进了 GameAssembly.dll 的原生代码。这里用机器码
补丁复刻同样的效果（对应关系见 hotfix.py 的模块说明）：

① ``ConvertStarterFullArtToNormalFullArt``：原逻辑只给初始卡组（卡包 81001/81002）的卡查
   ``StarterCardIdMapper``；改成一进函数就跳到 ``ConvertStarterToCardIdInt``（手牌本来就走它，
   不看卡包），查得到映射就换。
② 两处「是不是初始卡」的判断：把 ``call IsStarterCard`` 之后的条件跳转改成无条件/不跳，
   让普通卡也走查映射的分支。
③ ``IsHighPremiumCard``：原逻辑只按卡 ID 自己的 FoilType==2 判断；改成先过映射再判断。
   主数据里给普通卡加一行「普通卡 → 异画卡」后，手牌、场上、收藏、卡牌详情都会按异画卡加载
   Spine 动画和材质（FoilType 保持原值，合成/分解规则不受影响）。

④ 主页插画语音：``HomeView.SwitchSpine`` 里按「装备的插画 ID」加载语音包
   ``LoadSoundBank(string.Format("dx_home_{0}", specificId))``。把取 specificId 的那两条指令
   （``mov eax,[rbp+0x18]``、``lea rdx,[rsp+0x30]``）改成先过一遍 ``ConvertStarterToCardIdInt``：
   主数据给「原本没有语音的插画」加一行「原插画 → 来源插画」后，主页就会播放来源插画的语音和台词。

国际服 GameAssembly.dll 里没有 global-metadata.dat（方法名/类型名加密塞在 .data 里），所以没法按
方法名查地址；但方法体是明文机器码。因此补丁点不写死地址，而是用「方法体里不会变的一段机器码
特征」现找，再按 PE 节表换算文件偏移——游戏更新后即使代码整体搬家（RVA 变了）也能认出来；只有
方法体本身被改写才会认不出，那时界面会明确报「认不出异画补丁点」，不会乱改。
补丁只改几个位置的机器码，长度不变；每个位置都先校验原字节。备份/还原复用 hotfix.revert。
"""
import hashlib
import os
import struct

from .contentmemo import by_content
from . import gamefs

DLL = 'GameAssembly.dll'
SECTION = 'il2cpp'              # 代码所在的节（明文，和磁盘上一模一样）

CAVE_FILL = 17                  # 跳板长度（正好放进 int3 对齐填充）

# ---- 方法体里的稳定特征（?? 是通配） ----
# ① ConvertStarterToCardIdInt(int) -> int 的尾部：查不到映射就原样返回输入 ID（唯一）
SIG_CARDID = ('45 33 c9 4c 8d 44 24 40 8b d3 48 8b c8 e8 ?? ?? ?? ?? '
              '84 c0 75 ?? 8b c3 48 83 c4 20 5b c3')
CARDID_TAIL = 0x2C              # 上面那段相对函数入口的偏移（兜底用）
CARDID_HEAD = ('40 53 48 83 ec 20 8b d9 48 c7 44 24 40 00 00 00 00 '
               '33 c9 e8')

# ② ConvertStarterFullArtToNormalFullArt(int) -> int：从函数入口往后第 7 个字节开始的一整段
#   （两段静态初始化检查 + 卡包 81001/81002 判断），打过补丁也不受影响
SIG_FULLART = ('3d ?? ?? ?? ?? 00 8b d9 75 ?? 48 8d 0d ?? ?? ?? ?? e8 ?? ?? ?? ?? '
               'c6 05 ?? ?? ?? ?? 01 48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 ?? '
               'e8 ?? ?? ?? ?? 80 3d ?? ?? ?? ?? 00 75 ?? 48 8d 0d ?? ?? ?? ?? '
               'e8 ?? ?? ?? ?? c6 05 ?? ?? ?? ?? 01 48 89 74 24 30 33 c9 '
               '48 89 7c 24 38')

# ③ IsHighPremiumCard(int) -> bool：从函数入口往后第 7 个字节开始的一整段
SIG_PREMIUM = ('d9 85 c9 74 ?? 33 c9 e8 ?? ?? ?? ?? 48 85 c0 74 ?? 33 d2 48 8b c8 '
               'e8 ?? ?? ?? ?? 48 85 c0 74 ?? 45 33 c0 8b d3 48 8b c8 e8 ?? ?? ?? ?? '
               '48 85 c0 74 ?? 83 78 24 02 0f 94 c0 48 83 c4 20 5b c3')

# ④ 主页插画语音：HomeView.SwitchSpine 里 LoadSoundBank(string.Format("dx_home_{0}", specificId))
#    取 specificId（mov eax,[rbp+0x18]）→ box 成 object → 调 String::Format 的那一小段
SIG_HOME = ('8b 45 18 48 8d 54 24 30 48 8b 0d ?? ?? ?? ?? 89 44 24 30 e8 ?? ?? ?? ?? '
            '48 8b 0d ?? ?? ?? ?? 45 33 c0 48 8b d0 e8 ?? ?? ?? ??')
# 已经打过主页语音补丁的样子：头 8 字节被换成了 jmp + 3 个 nop
SIG_HOME_PATCHED = ('e9 ?? ?? ?? ?? 90 90 90 48 8b 0d ?? ?? ?? ?? 89 44 24 30 e8 ?? ?? ?? ?? '
                    '48 8b 0d ?? ?? ?? ?? 45 33 c0 48 8b d0 e8 ?? ?? ?? ??')
HOME_ORIG = b'\x8b\x45\x18\x48\x8d\x54\x24\x30'   # 原来这两条指令：取 ID、lea 参数缓冲
HOME_SITE = len(HOME_ORIG)                        # 补丁盖住的长度（8 字节）
HOME_CAVE1 = 17                                   # 跳板①：取 ID → 过映射 → 写参数 → 跳跳板②
HOME_CAVE2 = 10                                   # 跳板②：lea 参数缓冲 → 跳回原代码

# ② 两处「是不是初始卡」的守卫（特征包含前面的 test al,al，命中的偏移 +2 才是条件跳转）
SIG_SITE_A = '83 b9 e0 00 00 00 00 48 89 7c 24 38'
SIG_SITE_B = ('8b 7b 18 48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 ?? '
              'e8 ?? ?? ?? ?? 33 d2 8b cf e8 ?? ?? ?? ?? 89 43 18')

# ⑤ 战斗中卡片背景材质路径：CardUtils.GetCardMaterialPath 里内联了 FoilType==2 判断且低画质跳过异画；
#    在 0x23 偏移（test bpl, bpl）处改调已补丁的 IsHighPremiumCard(cardId)，命中异画时一并清零
#    isLowQuality（改走 Card/Materials/{res}_2_M），避免国际服对战/低画质去加载不存在的 _M / MaterialsLow
_MATPATH_PREFIX = ('44 0f b6 4c 24 60 44 0f b6 c5 48 c7 44 24 28 00 00 00 00 '
                   '8b d6 8b cb c6 44 24 20 00 e8 ?? ?? ?? ?? 8b f0')
_MATPATH_SUFFIX = ('85 db 74 ?? '
                   '33 c9 e8 ?? ?? ?? ?? 48 85 c0 0f 84 ?? ?? ?? ?? '
                   '33 d2 48 8b c8 e8 ?? ?? ?? ?? 48 85 c0 0f 84 ?? ?? ?? ?? '
                   '45 33 c0 8b d3 48 8b c8 e8 ?? ?? ?? ?? 48 85 c0 74 ?? '
                   '83 78 24 02 75 ??')
SIG_MATPATH = (_MATPATH_PREFIX + ' '
               '40 84 ed 75 ?? '
               '48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 05 e8 ?? ?? ?? ?? '
               + _MATPATH_SUFFIX)
SIG_MATPATH_PATCHED = (_MATPATH_PREFIX + ' '
                       '8b cb e8 ?? ?? ?? ?? 84 c0 0f 84 ?? ?? ?? ?? 31 ed e9 ?? ?? ?? ?? 90 90 90 90 '
                       + _MATPATH_SUFFIX)
MATPATH_PRE_LEN = len(_MATPATH_PREFIX.split())
MATPATH_PATCH_LEN = 26
MATPATH_TAIL_LEN = len(_MATPATH_SUFFIX.split())

# ⑥ 暗金卡框战场修复：FieldCardViewBase.UpdateCardFrame 原来只按 StyleId 查 CardStyleResource
#    （TryFindCardStyleResourceByStyleId），主数据补了 StyleId=0/-1 行后所有未装备风格的随从/护符都变暗金框；
#    改用跳板调 CardUtils.TryFindCardStyleResourceByCardIdAndStyleId(cardId, styleId, out res, false)。
SIG_RES_BY_CARD_STYLE = (
    '48 89 5c 24 08 48 89 6c 24 10 48 89 74 24 18 57 48 83 ec 30 '
    '80 3d ?? ?? ?? ?? 00 41 0f b6 f9 49 8b f0 8b da 8b e9 75 ?? '
    '48 8d 0d ?? ?? ?? ?? e8 ?? ?? ?? ?? 48 8d 0d ?? ?? ?? ?? e8 ?? ?? ?? ?? '
    'c6 05 ?? ?? ?? ?? 01 40 84 ff 75 ?? '
    '48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 05 e8 ?? ?? ?? ?? '
    '33 d2 8b cb e8 ?? ?? ?? ?? 8b d8 '
    '33 c9 e8 ?? ?? ?? ?? 48 85 c0 74 ?? '
    '33 d2 48 8b c8 e8 ?? ?? ?? ?? '
    '4c 8b 0d ?? ?? ?? ?? 48 8d 4c 24 20 44 8b c5 48 c7 44 24 20 00 00 00 00 '
    '8b d3 48 8b f8 e8'
)
_GOLD_PRE = (
    '33 ed 8b 7e ?? 48 89 6c 24 30 39 a9 e0 00 00 00 75 05 e8 ?? ?? ?? ?? '
    '48 8b 0d ?? ?? ?? ?? 8b 5e ?? 39 a9 e0 00 00 00 75 05 e8 ?? ?? ?? ?? '
    '48 8b 0d ?? ?? ?? ?? 39 a9 e0 00 00 00 75 05 e8 ?? ?? ?? ?? '
    '45 33 c0 8b d3 8b cf e8 ?? ?? ?? ?? 8b f8 '
    '40 38 6e ?? 74 04 32 c0 eb ?? '
    '48 8b 0d ?? ?? ?? ?? 39 a9 e0 00 00 00 75 05 e8 ?? ?? ?? ?? '
    '33 d2 8b cf e8 ?? ?? ?? ?? 88 86 ?? ?? 00 00 '
    '40 38 6e ?? 75 ?? '
    '48 8b 0d ?? ?? ?? ?? 39 a9 e0 00 00 00 75 05 e8 ?? ?? ?? ??'
)
_GOLD_SITE_ORIG = '45 33 c0 48 8d 54 24 30 8b cb e8 ?? ?? ?? ??'
_GOLD_SITE_PATCHED = '4c 8d 44 24 30 45 33 c9 e9 ?? ?? ?? ?? 90 90'
_GOLD_TAIL = '84 c0 74 ?? 48 8b 6c 24 30 48 85 ed 0f 84 ?? ?? ?? ?? 8b 6d ?? 39 ae ?? ?? 00 00'
SIG_GOLD = _GOLD_PRE + ' ' + _GOLD_SITE_ORIG + ' ' + _GOLD_TAIL
SIG_GOLD_PATCHED = _GOLD_PRE + ' ' + _GOLD_SITE_PATCHED + ' ' + _GOLD_TAIL
GOLD_PRE_LEN = len(_GOLD_PRE.split())
GOLD_SITE_LEN = 15
GOLD_CAVE_LEN = 15

# 跳板空洞：il2cpp 节里 >=17 字节的 int3 对齐填充，后面紧跟一个函数的 prologue
CAVE_AFTER = ('48 89 5c 24', '48 89 74 24', '48 89 7c 24', '48 83 ec',
              '40 53', '40 55', '40 56', '40 57', '4c 8b dc')

LOCATE_ERR = '这一版 GameAssembly.dll 里认不出异画补丁点（游戏更新过？）'


class HotfixError(Exception):
    pass


# ---------------------------------------------------------------- PE / 特征搜索
def _tokens(spec):
    return [None if t in ('??', '?') else int(t, 16) for t in spec.split()]


def _prepare(spec):
    """"45 33 ?? c9" -> (最长固定段作搜索锚, 锚相对偏移, 其余固定字节的校验表)。"""
    toks = _tokens(spec)
    best = (0, 0, 0)
    i, n = 0, len(toks)
    while i < n:
        if toks[i] is None:
            i += 1
            continue
        j = i
        while j < n and toks[j] is not None:
            j += 1
        if j - i > best[0]:
            best = (j - i, i, j)
        i = j
    _, s, e = best
    if not best[0]:
        raise HotfixError('内部错误：空的字节特征')
    needle = bytes(toks[s:e])
    checks, k = [], 0                       # 其余固定字节，连着的并成一段比
    while k < n:
        j = k
        while j < n and toks[j] is not None and not s <= j < e:
            j += 1
        if j > k:
            checks.append((k, bytes(toks[k:j])))
        k = max(j, k + 1)
    return needle, s, checks


def _find_all(raw, spec):
    needle, off0, checks = _prepare(spec)
    end = len(raw)
    out = []
    i = raw.find(needle)
    while i >= 0:
        base = i - off0           # 特征起始位置
        if base >= 0 and all(raw[base + o:base + o + len(b)] == b
                             and base + o + len(b) <= end for o, b in checks):
            out.append(base)
        i = raw.find(needle, i + 1)
    return out


def _one(raw, spec, what):
    """特征只命中一处时返回位置。spec 里用 | 隔开几种写法（游戏更新后寄存器分配变了），按顺序试。"""
    for one in spec.split('|'):
        hits = _find_all(raw, one)
        if len(hits) == 1:
            break
    else:
        raise HotfixError('认不出%s（特征命中 %d 处，游戏可能更新了）' % (what, len(hits)))
    return hits[0]


class _Pe:
    """只要能算 RVA <-> 文件偏移就够了。"""

    def __init__(self, raw):
        self.raw = raw
        self.sections = self._sections(raw)

    @staticmethod
    def _sections(raw):
        try:
            if len(raw) < 0x40 or raw[:2] != b'MZ':
                raise ValueError
            e = struct.unpack_from('<I', raw, 0x3C)[0]
            if raw[e:e + 4] != b'PE\0\0':
                raise ValueError
            n = struct.unpack_from('<H', raw, e + 6)[0]
            opt = e + 24
            magic = struct.unpack_from('<H', raw, opt)[0]
            if magic not in (0x10B, 0x20B):
                raise ValueError
            dd = opt + (112 if magic == 0x20B else 96)
            out = []
            for i in range(n):
                o = dd + 128 + i * 40
                name = raw[o:o + 8].rstrip(b'\0').decode('latin1', 'replace')
                vsize, vaddr, rsize, rawptr = struct.unpack_from('<IIII', raw, o + 8)
                out.append((name, vaddr, vsize, rawptr, rsize))
            if not out:
                raise ValueError
            return out
        except (ValueError, struct.error):
            raise HotfixError('%s 不是能认出来的 PE 文件（游戏文件可能不完整）' % DLL)

    def off(self, rva):
        for name, vaddr, vsize, rawptr, rsize in self.sections:
            if vaddr <= rva < vaddr + max(vsize, rsize):
                return rawptr + (rva - vaddr)
        raise HotfixError('补丁点 %#x 不在任何节里（游戏文件可能被改过）' % rva)

    def rva(self, off):
        for name, vaddr, vsize, rawptr, rsize in self.sections:
            if rawptr <= off < rawptr + rsize:
                return vaddr + (off - rawptr)
        raise HotfixError('文件偏移 %#x 不属于任何节（游戏文件可能被改过）' % off)

    def code_span(self):
        for sec in self.sections:
            if sec[0] == SECTION:
                return sec[3], sec[3] + sec[4]
        raise HotfixError('%s 里没有 %s 节（认不出这一版游戏）' % (DLL, SECTION))


# ---------------------------------------------------------------- 定位
def _locate_cardid(raw):
    """① 的目标函数 ConvertStarterToCardIdInt：尾部特征唯一，往前找函数入口。"""
    tail = _one(raw, SIG_CARDID, '「普通卡→异画卡 ID」函数')
    near = [o for o in _find_all(raw, CARDID_HEAD) if 0 < tail - o <= 0x100]
    off = max(near) if near else tail - CARDID_TAIL
    if off < 0 or raw[off:off + 1] != b'\x40':
        raise HotfixError('认不出「普通卡→异画卡 ID」函数入口（游戏可能更新了）')
    return off


def _locate_fullart(raw):
    """② 的目标函数 ConvertStarterFullArtToNormalFullArt（特征从入口 +7 开始）。"""
    return _one(raw, SIG_FULLART, '「完整卡图→普通卡图」函数') - 7


def _locate_premium(raw):
    """③ 的目标函数 IsHighPremiumCard（特征从入口 +7 开始）。"""
    return _one(raw, SIG_PREMIUM, '「异画卡判断」函数') - 7


def _locate_site(raw, spec, what):
    """② 的条件跳转：特征包含前面的 test al,al 两个字节。"""
    return _one(raw, spec, what) - 2


def _locate_home(raw):
    """④ 主页插画语音的补丁点（特征本身就是补丁点开头；打过补丁的话头部是 jmp）。
    返回 (文件偏移, 是否已打补丁)。"""
    hits = _find_all(raw, SIG_HOME)
    if len(hits) == 1:
        return hits[0], False
    hits2 = _find_all(raw, SIG_HOME_PATCHED)
    if len(hits2) == 1:
        return hits2[0], True
    raise HotfixError('认不出主页插画语音的补丁点（特征命中 %d / %d 处，游戏可能更新了）'
                      % (len(hits), len(hits2)))


def _locate_matpath(raw):
    """⑤ GetCardMaterialPath 的补丁点。
    返回 (补丁偏移, 是否已打补丁, hp_2m_off, non_hp_off)。"""
    hits = _find_all(raw, SIG_MATPATH)
    if len(hits) == 1:
        base, patched = hits[0], False
    else:
        hits2 = _find_all(raw, SIG_MATPATH_PATCHED)
        if len(hits2) != 1:
            raise HotfixError('认不出「卡面材质路径」的补丁点（特征命中 %d / %d 处，游戏可能更新了）'
                              % (len(hits), len(hits2)))
        base, patched = hits2[0], True
    site_off = base + MATPATH_PRE_LEN
    hp_2m_off = site_off + MATPATH_PATCH_LEN + MATPATH_TAIL_LEN
    rel8 = struct.unpack_from('<b', raw, hp_2m_off - 1)[0]
    non_hp_off = hp_2m_off + rel8
    return site_off, patched, hp_2m_off, non_hp_off


def _locate_gold(raw):
    """⑥ FieldCardViewBase.UpdateCardFrame 的补丁点。
    返回 (补丁偏移, 是否已打补丁, 结构体 CardId 字段偏移)。"""
    hits = _find_all(raw, SIG_GOLD)
    if len(hits) == 1:
        base, patched = hits[0], False
    else:
        hits2 = _find_all(raw, SIG_GOLD_PATCHED)
        if len(hits2) != 1:
            raise HotfixError('认不出「战场暗金卡框」的补丁点（特征命中 %d / %d 处，游戏可能更新了）'
                              % (len(hits), len(hits2)))
        base, patched = hits2[0], True
    card_off = raw[base + 4]
    if card_off >= 0x80:
        raise HotfixError('「战场暗金卡框」的 CardId 字段偏移超出预期（游戏可能更新了）')
    return base + GOLD_PRE_LEN, patched, card_off


def _find_caves(raw, pe, count=1):
    """在 il2cpp 节里找 count 个 >=17 字节的 int3 对齐填充（后面紧跟函数开头），放跳板用。"""
    start, end = pe.code_span()
    fill = b'\xcc' * CAVE_FILL
    heads = [b''.join(bytes([v]) for v in _tokens(s)) for s in CAVE_AFTER]
    out = []
    i = raw.find(fill, start, end)
    while i >= 0 and len(out) < count:
        j = i
        while j < end and raw[j] == 0xCC:
            j += 1
        after = raw[j:j + 4]
        if j - i >= CAVE_FILL and any(after.startswith(h) for h in heads):
            out.append(i)
            i = raw.find(fill, j, end)
        else:
            i = raw.find(fill, i + 1, end)
    if len(out) < count:
        raise HotfixError('代码里找不到放跳板的空洞（游戏可能更新了）')
    return out


def _find_cave(raw, pe):
    return _find_caves(raw, pe, 1)[0]


def _looks_like_cave(raw, off, legacy=None):
    """③ 的跳板。legacy=None 新旧都认；True 只认旧写法（mov ebx,eax，跳回 +12，会跳过卡号为 0 的检查）；
    False 只认新写法（先 sub rsp,0x20 再 call，mov ecx,eax，跳回 +6）。"""
    mid = raw[off + 10:off + 12]
    if raw[off:off + 1] != b'\x53' or raw[off + 12:off + 13] != b'\xe9':
        return False
    new_ord = raw[off + 1:off + 6] == b'\x48\x83\xec\x20\xe8'
    old_ord = raw[off + 1:off + 2] == b'\xe8' and raw[off + 6:off + 10] == b'\x48\x83\xec\x20'
    if legacy is True:
        return old_ord and mid == b'\x8b\xd8'
    if legacy is False:
        return new_ord and mid == b'\x8b\xc8'
    return (new_ord and mid == b'\x8b\xc8') or (old_ord and mid in (b'\x8b\xd8', b'\x8b\xc8'))


def _looks_like_home1(raw, off):
    """主页语音跳板①：mov ecx,[rbp+0x18]; call ...; mov [rsp+0x30],eax; jmp ..."""
    return (raw[off:off + 3] == b'\x8b\x4d\x18' and
            raw[off + 3:off + 4] == b'\xe8' and
            raw[off + 8:off + 12] == b'\x89\x44\x24\x30' and
            raw[off + 12:off + 13] == b'\xe9')


def _looks_like_home2(raw, off):
    """主页语音跳板②：lea rdx,[rsp+0x30]; jmp ..."""
    return (raw[off:off + 5] == b'\x48\x8d\x54\x24\x30' and
            raw[off + 5:off + 6] == b'\xe9')


def _looks_like_gold_cave(raw, off, card_off):
    """暗金卡框跳板：mov ecx,[rsi+card_off]; mov edx,ebx; call ...; jmp ..."""
    return (raw[off:off + 5] == bytes([0x8b, 0x4e, card_off, 0x8b, 0xd3]) and
            raw[off + 5:off + 6] == b'\xe8' and
            raw[off + 10:off + 11] == b'\xe9')


# ---------------------------------------------------------------- 补丁字节
def _jmp_from(src_rva, dst_rva):
    """jmp 近跳 + 2 个 nop（7 字节，盖住原来的函数开头）。"""
    return b'\xe9' + struct.pack('<i', dst_rva - (src_rva + 5)) + b'\x90\x90'


def _patch_cave(cave_rva, cardid_rva, resume_rva):
    """洞穴里的跳板（17 字节，正好放进空洞）：
        push rbx                        ; 等价于原函数的 prologue（对齐栈）
        sub rsp, 0x20                   ; 分配 Win64 ABI 规定的 32 字节 shadow space
        call ConvertStarterToCardIdInt  ; 普通卡 ID -> 异画卡 ID（查不到原样返回）
        mov ecx, eax                    ; 换过的 ID 放回参数寄存器
        jmp  原函数 +6                   ; 从 mov ebx,ecx 接着跑：原版「卡号为 0 直接返回 false」的检查照常执行
    2026-12-04 之前跳的是 +12（mov ebx,eax 后直接查表），把卡号为 0 的检查跳过了：对战里对手的暗牌卡号是 0，
    FindByCardId(0) 抛 KeyNotFoundException，一匹配到人就报错退回主页。
    2026-12-31 之前把 call 放在 sub rsp, 0x20 前面，被调函数的 shadow space 会落到刚保存的 rbx 和返回地址上。
    """
    return (b'\x53' +
            b'\x48\x83\xec\x20' +
            b'\xe8' + struct.pack('<i', cardid_rva - (cave_rva + 5 + 5)) +
            b'\x8b\xc8' +
            b'\xe9' + struct.pack('<i', resume_rva - (cave_rva + 12 + 5)))


def _legacy_entry(new_entry):
    """旧写法的入口补丁：jmp + 两个 nop（把第 7 个字节 mov ebx,ecx 的 8b 也盖掉了）。"""
    return new_entry[:5] + b'\x90\x90'


def _legacy_cave(new_cave):
    """旧写法的跳板（两种）：先 call 后 sub rsp, 0x20 的 +12 版和 +6 版。"""
    call_rel = struct.unpack_from('<i', new_cave, 6)[0] + 4
    jmp_rel = struct.unpack_from('<i', new_cave, 13)[0]
    head = b'\x53\xe8' + struct.pack('<i', call_rel) + b'\x48\x83\xec\x20'
    return (head + b'\x8b\xd8\xe9' + struct.pack('<i', jmp_rel + 6),
            head + b'\x8b\xc8\xe9' + struct.pack('<i', jmp_rel))


def _jmp8(src_rva, dst_rva):
    """jmp 近跳 + 3 个 nop（8 字节，盖住主页语音补丁点那两条指令）。"""
    return b'\xe9' + struct.pack('<i', dst_rva - (src_rva + 5)) + b'\x90\x90\x90'


def _patch_matpath(site_rva, premium_rva, hp_2m_rva, non_hp_rva):
    """⑤ GetCardMaterialPath 原地补丁（26 字节）：
        mov ecx, ebx                ; cardId
        call IsHighPremiumCard      ; 走补丁后的异画判断（支持普通卡映射与 0 检查）
        test al, al
        je non_hp_rva               ; 非异画卡：保留 isLowQuality，走 _M / _4_M（含 MaterialsLow）
        xor ebp, ebp                ; 异画卡：强制 isLowQuality = 0，走 Card/Materials/{res}_2_M
        jmp hp_2m_rva               ; 跳到 "_2_M" 分支
        nop * 4
    """
    return (b'\x8b\xcb' +
            b'\xe8' + struct.pack('<i', premium_rva - (site_rva + 2 + 5)) +
            b'\x84\xc0' +
            b'\x0f\x84' + struct.pack('<i', non_hp_rva - (site_rva + 9 + 6)) +
            b'\x31\xed' +
            b'\xe9' + struct.pack('<i', hp_2m_rva - (site_rva + 17 + 5)) +
            b'\x90\x90\x90\x90')


def _patch_home_cave1(cave_rva, cardid_rva, cave2_rva):
    """主页语音跳板①（17 字节）：
        mov ecx, [rbp+0x18]              ; specificId
        call ConvertStarterToCardIdInt   ; 过一遍「原插画 → 来源插画」映射（查不到原样返回）
        mov [rsp+0x30], eax              ; 原来的 box 参数
        jmp 跳板②
    """
    return (b'\x8b\x4d\x18' +
            b'\xe8' + struct.pack('<i', cardid_rva - (cave_rva + 3 + 5)) +
            b'\x89\x44\x24\x30' +
            b'\xe9' + struct.pack('<i', cave2_rva - (cave_rva + 12 + 5)))


def _patch_home_cave2(cave_rva, back_rva):
    """主页语音跳板②（10 字节）：lea rdx,[rsp+0x30]; jmp 回原代码。"""
    return (b'\x48\x8d\x54\x24\x30' +
            b'\xe9' + struct.pack('<i', back_rva - (cave_rva + 5 + 5)))


def _patch_gold_site(site_rva, cave_rva):
    """⑥ 战场暗金卡框调用点（15 字节）：lea r8,[rsp+0x30]; xor r9d,r9d; jmp 跳板; nop*2。"""
    return (b'\x4c\x8d\x44\x24\x30' +
            b'\x45\x33\xc9' +
            b'\xe9' + struct.pack('<i', cave_rva - (site_rva + 8 + 5)) +
            b'\x90\x90')


def _patch_gold_cave(cave_rva, card_off, res_fn_rva, back_rva):
    """⑥ 战场暗金卡框跳板（15 字节）：mov ecx,[rsi+card_off]; mov edx,ebx; call TryFindCardStyleResourceByCardIdAndStyleId; jmp 回。"""
    return (bytes([0x8b, 0x4e, card_off, 0x8b, 0xd3]) +
            b'\xe8' + struct.pack('<i', res_fn_rva - (cave_rva + 5 + 5)) +
            b'\xe9' + struct.pack('<i', back_rva - (cave_rva + 10 + 5)))


# ---------------------------------------------------------------- 补丁点
def _add(pts, raw, name, off, orig, new, legacy=None):
    """legacy：本工具旧版写过的字节（bytes 或 bytes 元组，当成「还没打新补丁」，重新打时直接覆盖）。"""
    if off < 0 or len(raw) < off + len(new):
        raise HotfixError('「%s」的补丁点超出文件范围（游戏文件可能不完整）' % name)
    cur = raw[off:off + len(new)]
    leg = legacy if isinstance(legacy, tuple) else ((legacy,) if legacy is not None else ())
    if cur != orig and cur != new and cur not in leg:
        raise HotfixError('「%s」的字节特征对不上（游戏可能更新了）' % name)
    pts.append({'name': name, 'off': off, 'orig': orig, 'new': new, 'legacy': leg})


def _points(raw):
    """按当前文件内容找补丁点（不写死地址）。

    返回 (异画补丁点, 异画认不出的原因, 主页语音补丁点, 主页语音认不出的原因, 暗金卡框补丁点, 暗金卡框认不出的原因)。
    各组分开找：一组认不出不影响另一组。"""
    try:
        pe = _Pe(raw)
    except HotfixError as ex:
        return [], str(ex), [], str(ex), [], str(ex)
    try:
        card = _card_points(raw, pe)
        card_why = ''
    except HotfixError as ex:
        card, card_why = [], str(ex)
    try:
        home = _home_points(raw, pe)
        home_why = ''
    except HotfixError as ex:
        home, home_why = [], str(ex)
    try:
        gold = _gold_points(raw, pe, skip_caves=_reserved_caves(raw, card_why, home_why))
        gold_why = ''
    except HotfixError as ex:
        gold, gold_why = [], str(ex)
    return card, card_why, home, home_why, gold, gold_why


def _card_points(raw, pe):
    """① ② ③：卡面异画（普通卡按映射加载异画动画）。"""
    cardid_off = _locate_cardid(raw)
    fullart_off = _locate_fullart(raw)
    premium_off = _locate_premium(raw)
    site_a_off = _locate_site(raw, SIG_SITE_A, '普通卡动画②-a')
    site_b_off = _locate_site(raw, SIG_SITE_B, '普通卡动画②-b')

    cardid_rva = pe.rva(cardid_off)
    fullart_rva = pe.rva(fullart_off)
    premium_rva = pe.rva(premium_off)
    resume_rva = premium_rva + 6        # 跳回原函数的 mov ebx,ecx（后面是卡号为 0 的检查）

    # ③ 的跳板：已经打过补丁就从入口 jmp 的目标找；没打过就在代码里找 int3 空洞
    if raw[premium_off:premium_off + 1] == b'\xe9':
        cave_rva = premium_rva + 5 + struct.unpack_from('<i', raw, premium_off + 1)[0]
        cave_off = pe.off(cave_rva)
        if not _looks_like_cave(raw, cave_off):
            raise HotfixError('异画代码③的跳板内容对不上（游戏可能更新了）')
    else:
        cave_off = _find_cave(raw, pe)
        cave_rva = pe.rva(cave_off)

    pts = []
    # ① 函数入口改成 jmp ConvertStarterToCardIdInt（两者都是 int->int，尾跳安全）
    _add(pts, raw, '普通卡动画①', fullart_off,
         b'\x40\x53\x48\x83\xec\x20\x80', _jmp_from(fullart_rva, cardid_rva))
    # ② 两处 IsStarterCard 守卫改成「永远走映射」
    _add(pts, raw, '普通卡动画②-a', site_a_off, b'\x75\x29', b'\xeb\x29')
    _add(pts, raw, '普通卡动画②-b', site_b_off, b'\x74\x24', b'\x90\x90')
    # ③ 函数入口改成 jmp 代码洞穴（只盖前 6 个字节：jmp + nop，第 7 个字节 mov ebx,ecx 保持原样，跳板会跳回这里）
    entry = _jmp_from(premium_rva, cave_rva)[:6] + b'\x8b'
    _add(pts, raw, '高级异画判断③', premium_off,
         b'\x40\x53\x48\x83\xec\x20\x8b', entry, _legacy_entry(entry))
    # ③ 跳板
    cave = _patch_cave(cave_rva, cardid_rva, resume_rva)
    _add(pts, raw, '高级异画判断③跳板', cave_off, b'\xcc' * CAVE_FILL, cave, _legacy_cave(cave))
    # ⑤ 战斗/手牌材质路径（GetCardMaterialPath 内联 FoilType==2，且低画质会跳过异画去查不存在的 MaterialsLow）
    mat_off, mat_patched, hp_2m_off, non_hp_off = _locate_matpath(raw)
    mat_new = _patch_matpath(pe.rva(mat_off), premium_rva, pe.rva(hp_2m_off), pe.rva(non_hp_off))
    mat_orig = b'' if mat_patched else raw[mat_off:mat_off + MATPATH_PATCH_LEN]
    _add(pts, raw, '卡面材质路径⑤', mat_off, mat_orig, mat_new)
    return pts


def _home_points(raw, pe):
    """④：主页插画语音（dx_home_{specificId} 的 ID 先过映射）。"""
    site_off, site_patched = _locate_home(raw)
    cardid_off = _locate_cardid(raw)
    site_rva = pe.rva(site_off)
    cardid_rva = pe.rva(cardid_off)

    if site_patched:
        # 已经打过补丁：从 jmp 目标找回两个跳板
        cave1_rva = site_rva + 5 + struct.unpack_from('<i', raw, site_off + 1)[0]
        cave1_off = pe.off(cave1_rva)
        if not _looks_like_home1(raw, cave1_off):
            raise HotfixError('主页插画语音的跳板内容对不上（游戏可能更新了）')
        cave2_rva = cave1_rva + 12 + 5 + struct.unpack_from('<i', raw, cave1_off + 12 + 1)[0]
        cave2_off = pe.off(cave2_rva)
        if not _looks_like_home2(raw, cave2_off):
            raise HotfixError('主页插画语音的跳板内容对不上（游戏可能更新了）')
    else:
        # 没打过补丁：按文件顺序分配 int3 空洞。
        # 卡面异画（③）用「第一个空闲空洞」；如果这次同时也要打卡面补丁，就先让出第一个，
        # 免得两组补丁撞在同一个空洞里。
        try:
            premium_off = _locate_premium(raw)
            card_state = 'patched' if raw[premium_off:premium_off + 1] == b'\xe9' else 'orig'
        except HotfixError:
            card_state = 'unknown'          # 卡面补丁这一版认不出来，不会占空洞
        if card_state == 'orig':
            cands = _find_caves(raw, pe, 3)
            cave1_off, cave2_off = cands[1], cands[2]
        else:
            cave1_off, cave2_off = _find_caves(raw, pe, 2)
        cave1_rva, cave2_rva = pe.rva(cave1_off), pe.rva(cave2_off)

    pts = []
    # 原来是 mov eax,[rbp+0x18] + lea rdx,[rsp+0x30]：改成 jmp 跳板①
    _add(pts, raw, '主页插画语音①', site_off, HOME_ORIG, _jmp8(site_rva, cave1_rva))
    # 跳板①：取 ID → 过映射 → 写回 box 参数 → 跳跳板②
    _add(pts, raw, '主页插画语音②跳板', cave1_off, b'\xcc' * HOME_CAVE1,
         _patch_home_cave1(cave1_rva, cardid_rva, cave2_rva))
    # 跳板②：lea rdx,[rsp+0x30] → 跳回原代码
    _add(pts, raw, '主页插画语音③跳板', cave2_off, b'\xcc' * HOME_CAVE2,
         _patch_home_cave2(cave2_rva, site_rva + HOME_SITE))
    return pts


def _reserved_caves(raw, card_why, home_why):
    """尚未写入文件的 card / home 补丁共需要预留几个 int3 空洞，免得暗金卡框撞上去。"""
    skip = 0
    if not card_why:
        try:
            at = _locate_premium(raw)
            if raw[at:at + 1] != b'\xe9':
                skip += 1
        except HotfixError:
            pass
    if not home_why:
        try:
            if not _locate_home(raw)[1]:
                skip += 2
        except HotfixError:
            pass
    return skip


def _gold_points(raw, pe, skip_caves=0):
    """⑥：战场暗金卡框修复（UpdateCardFrame 按 CardId + StyleId 查表）。"""
    site_off, site_patched, card_off = _locate_gold(raw)
    res_fn_off = _one(raw, SIG_RES_BY_CARD_STYLE, '「按卡号与风格查卡框」函数')
    site_rva = pe.rva(site_off)
    res_fn_rva = pe.rva(res_fn_off)

    if site_patched:
        cave_rva = site_rva + 13 + struct.unpack_from('<i', raw, site_off + 9)[0]
        cave_off = pe.off(cave_rva)
        if not _looks_like_gold_cave(raw, cave_off, card_off):
            raise HotfixError('战场暗金卡框的跳板内容对不上（游戏可能更新了）')
    else:
        cave_off = _find_caves(raw, pe, skip_caves + 1)[skip_caves]
        cave_rva = pe.rva(cave_off)

    pts = []
    site_new = _patch_gold_site(site_rva, cave_rva)
    site_orig = b'' if site_patched else raw[site_off:site_off + GOLD_SITE_LEN]
    _add(pts, raw, '战场暗金卡框⑥', site_off, site_orig, site_new)
    _add(pts, raw, '战场暗金卡框⑥跳板', cave_off, b'\xcc' * GOLD_CAVE_LEN,
         _patch_gold_cave(cave_rva, card_off, res_fn_rva, site_rva + GOLD_SITE_LEN))
    return pts


# ---------------------------------------------------------------- ⑦ 普卡显示为闪卡（按场景，2026-12-16）
# 国服 hotfix.py 的同名功能改的是 HybridCLR 程序集；国际服在 GameAssembly.dll 里用跳板复刻同样的拦截：
#   gp：安全版「卡号 → 闪卡 ID」：卡号 >0、CardUtils.TryFindCardMasterByCardId 找得到、FoilType==0、FoilCardId>0
#       就返回 FoilCardId，否则原样返回（CardMaster 字段：+0x24 FoilType、+0x2c FoilCardId，和 ③ 用的 +0x24 同一张表）。
#   battle：BattleViewUtil.GetTextureCardId 入口直接跳 gp；手牌 HandCardView.SetPremium 的 4 处调用（含数值变化
#           SetStatusHandVfx）卡号先过 gp；ShowDeckCardVfx..ctor 里己方牌堆闪卡数改成 40（全金卡组落牌和牌堆金光）。
#   deck / collection 共用：Card2DView.SetPremium(int) 3 处调用、Card2DView.SetTextureAsync 的卡号、
#           SetGrayScale 里重新判断金字的 IsPremium 调用。
#   deck：旧版 3D 牌组卡的 SetTextureAsync / SetTexture / SetPremium 调用。
#   collection：GetCardMaterialPathByVariant 的卡号、详情页 SetTexture / SetPremium / SetTextureAsync / IsPremium 调用。
# 跳板放在 il2cpp 节末尾那些 >=17 字节的 int3 空洞里（卡面异画 / 主页语音 / 暗金框从前面取，互不相撞）。
# 每处都能从文件本身还原：调用点的原目标从跳板最后的 jmp 读回，其余几处原字节是固定指令，空洞原来全是 CC。
FOIL_SCENES = ('battle', 'deck', 'collection')
FOIL_LABELS = {'battle': '战斗中', 'deck': '查看与编辑牌组', 'collection': '收藏与卡牌详情'}
_FOIL_SITES = {
    'battle': (
        ('sp', 19, '75 ?? e8 ?? ?? ?? ?? 45 33 c9 45 0f b6 c7 8b d7 48 8b ce ?? ?? ?? ?? ?? 8b 84 24 c0 00 00 00 4c 8d 44 24 50 89 86 e4 01 00 00 45 33 c9 8b 84 24 c8 00 00 00'),   # 0x6c9657b
        ('sp', 17, 'e8 ?? ?? ?? ?? 45 33 c9 44 0f b6 c5 8b d0 48 8b ce ?? ?? ?? ?? ?? 45 33 c0 b2 01 48 8b ce e8 ?? ?? ?? ?? 45 33 c0 b2 01 48 8b ce e8 ?? ?? ?? ??'),   # 0x6c96a3d
        ('sp', 20, '75 ?? e8 ?? ?? ?? ?? 8b 53 04 45 33 c9 45 0f b6 c6 48 8b cf ?? ?? ?? ?? ?? 45 33 ed 45 84 ff 75 ?? 44 38 7d 47 75 ?? c6 87 dc 01 00 00 01 45 33 c0'),   # 0x6c96fec
        ('sp', 23, 'e8 ?? ?? ?? ?? 45 33 c9 45 0f b6 85 28 01 00 00 41 8b 57 10 49 8b cd ?? ?? ?? ?? ?? 41 83 7f 18 01 0f b6 bc 24 40 03 00 00 0f 85 ?? ?? ?? ?? 8b 5c 24 70 41 80 7f 38 00'),   # 0x6e6ab04
    ),
    'deck': (
        ('texa', 24, 'c7 44 24 30 b8 0b 00 00 44 8b c3 48 89 44 24 28 48 8b d6 c6 44 24 20 00 ?? ?? ?? ?? ?? 33 d2 48 8d 4c 24 40 0f 10 00 0f 29 44 24 40 e8 ?? ?? ?? ?? 48 8b 0d ?? ?? ?? ??'),   # 0x739e4a7
        ('sp', 18, '75 ?? e8 ?? ?? ?? ?? 45 33 c9 45 33 c0 8b d3 48 8b ce ?? ?? ?? ?? ?? 33 d2 48 8b ce e8 ?? ?? ?? ?? 48 85 c0 0f 84 ?? ?? ?? ?? 48 8b 15 ?? ?? ?? ??'),   # 0x739e531
        ('tex', 23, '8b d7 c6 44 24 30 00 48 8b cd c7 44 24 28 b8 0b 00 00 c6 44 24 20 01 ?? ?? ?? ?? ?? 48 8b 96 d0 00 00 00 48 85 d2 0f 84 ?? ?? ?? ?? 8b 92 70 01 00 00 45 33 c9'),   # 0x739f76c
        ('sp', 19, '8b 92 70 01 00 00 45 33 c9 48 8b 8e d0 00 00 00 45 33 c0 ?? ?? ?? ?? ?? 48 8b 8e f0 00 00 00 48 85 c9 0f 84 ?? ?? ?? ?? 45 33 c0 33 d2 e8 ?? ?? ?? ??'),   # 0x739f7bc
    ),
    'shared': (
        ('c2d', 18, '49 8b d5 e8 ?? ?? ?? ?? 41 8b 55 10 45 33 c0 48 8b cd ?? ?? ?? ?? ?? 48 8b 8d 90 00 00 00 48 85 c9 0f 84 ?? ?? ?? ?? 33 d2 e8 ?? ?? ?? ?? 40 80 f6 01'),   # 0x7327433
        ('c2d', 23, 'e8 ?? ?? ?? ?? 48 85 c0 74 ?? 44 8b 78 10 45 33 c0 41 8b d7 48 8b cd ?? ?? ?? ?? ?? 84 db 74 ?? 48 c1 eb 20 eb ?? 41 8b 5e 38 33 d2 48 8b cd e8 ?? ?? ?? ??'),   # 0x732ec37
        ('c2d', 23, 'e8 ?? ?? ?? ?? 48 85 c0 74 ?? 44 8b 70 10 45 33 c0 41 8b d6 48 8b ce ?? ?? ?? ?? ?? 84 db 74 ?? 48 c1 eb 20 eb ?? 8b 5d 38 33 d2 48 8b ce e8 ?? ?? ?? ?? 45 33 c9'),   # 0x732f5ef
        ('ip1', 18, '83 b9 e0 00 00 00 00 75 ?? e8 ?? ?? ?? ?? 33 d2 8b cf ?? ?? ?? ?? ?? 4d 85 f6 0f 84 ?? ?? ?? ?? 45 33 c0 0f b6 d0 49 8b ce e8 ?? ?? ?? ?? 33 d2'),   # 0x664e553
    ),
    'collection': (
        ('ip2', 20, '4c 8b e8 39 99 e0 00 00 00 75 ?? e8 ?? ?? ?? ?? 33 d2 8b cd ?? ?? ?? ?? ?? 33 d2 8b cd 0f b6 f8 e8 ?? ?? ?? ?? 45 33 c0 49 8b d5 49 8b cf 0f b6 d8'),   # 0x733e037
        ('tex', 24, 'c7 44 24 28 b8 0b 00 00 c6 44 24 20 01 45 33 c9 45 33 c0 8b d0 49 8b cf ?? ?? ?? ?? ?? 45 33 c9 44 8b c3 41 8b 97 70 01 00 00 49 8b cf e8 ?? ?? ?? ?? 41 8b 97 70 01 00 00'),   # 0x70afa89
        ('sp', 23, '41 8b 97 70 01 00 00 89 94 24 ?? ?? 00 00 45 33 c9 45 33 c0 49 8b cf ?? ?? ?? ?? ?? 45 33 c0 b2 01 49 8b cf e8 ?? ?? ?? ?? 45 33 c0 b2 01 49 8b cf e8 ?? ?? ?? ??'),   # 0x70afaba
        ('ip1', 18, '83 b9 e0 00 00 00 00 75 ?? e8 ?? ?? ?? ?? 33 d2 8b cb ?? ?? ?? ?? ?? 84 c0 74 ?? 48 8b 5f 58 48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 ??'),   # 0x6916036
        ('sp', 21, '48 85 db 0f 84 ?? ?? ?? ?? 45 33 c9 45 33 c0 8b 57 48 48 8b cb ?? ?? ?? ?? ?? ?? 8b ?? 50 48 8b 47 60 48 85 c0 0f 84 ?? ?? ?? ??'),   # 0x691606d；2026-12-24 起 0x6b57c90
        ('texa', 24, 'c6 44 24 20 00 44 8b 8c 24 b0 00 00 00 44 8b c6 48 8b d3 48 8d 4c 24 50 ?? ?? ?? ?? ?? 0f 10 30 48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 ?? e8 ?? ?? ?? ??'   # 0x69165dc
         '|48 89 44 24 28 c6 44 24 20 00 45 8b cc 45 8b c7 48 8b d3 48 8d 4c 24 50 ?? ?? ?? ?? ?? 0f 10 30 48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 ?? e8 ?? ?? ?? ??'),   # 2026-12-24 起 0x6b58254
        ('sp', 24, '75 ?? 48 8b 4f 70 48 85 c9 0f 84 ?? ?? ?? ?? 45 33 c9 45 33 c0 8b 57 78 ?? ?? ?? ?? ?? 48 8b 4f 70 48 85 c9 0f 84 ?? ?? ?? ?? 45 33 c0 33 d2 e8 ?? ?? ?? ?? 48 8b 4f 70'),   # 0x73360e5
    ),
}
_FOIL_INLINE = {
    'gtc': (0, '?? ?? ?? ?? ?? 57 48 83 ec 20 80 3d ?? ?? ?? ?? 00 0f b6 fa 8b d9 75 ?? 48 8d 0d ?? ?? ?? ?? e8 ?? ?? ?? ?? 48 8d 0d ?? ?? ?? ?? e8 ?? ?? ?? ?? 48 8d 0d ?? ?? ?? ?? e8 ?? ?? ?? ?? c6 05 ?? ?? ?? ?? 01 48 8b 05 ?? ?? ?? ??'),   # 0x6c1e360
    'tex2d': (40, '80 3d ?? ?? ?? ?? 00 41 8b e9 49 8b d8 48 8b f2 48 8b f9 75 ?? 48 8d 0d ?? ?? ?? ?? e8 ?? ?? ?? ?? c6 05 ?? ?? ?? ?? 01 ?? ?? ?? ?? ?? ?? ?? ?? ?? 48 89 44 24 20 41 b8 a8 00 00 00 e8 ?? ?? ?? ?? 0f 57 c0 48 8d 4c 24 28 33 d2 0f 11 44 24 28 e8 ?? ?? ?? ?? 48 8b d6 48 89 74 24 38'),   # 0x732b44f
    'matvar': (21, '48 8b 0d ?? ?? ?? ?? 83 b9 e0 00 00 00 00 75 ?? e8 ?? ?? ?? ?? ?? ?? ?? ?? ?? ?? ?? ?? ?? 45 33 c9 c6 44 24 28 00 44 0f b6 c7 8b d6 c6 44 24 20 01 8b cd e8 ?? ?? ?? ??'),   # 0x695cbff
    'deckvfx': (24, 'e8 ?? ?? ?? ?? 33 d2 48 8b cd e8 ?? ?? ?? ?? 48 85 c0 0f 84 ?? ?? ?? ?? ?? ?? ?? 33 d2 48 8b cd 89 46 5c e8 ?? ?? ?? ?? 48 85 c0 0f 84 ?? ?? ?? ?? 8b 40 78'),   # 0x6e6078a
}
# TryFindCardMasterByCardId(int, out CardMaster)。每张表都有一个长得一样的，靠「取哪张表」来认：要和 IsHighPremiumCard 用的
# 是同一张（_locate_tryfind）。2.6.1～2.7.6 只按形状认，认成了别的表的（SIG_TRYFIND_OLD）：查不到卡，普通卡照旧显示
SIG_TRYFIND = ('48 89 5c 24 08 57 48 83 ec 20 8b f9 48 8b da 33 c9 e8 ?? ?? ?? ?? 48 85 c0 74 ?? 33 d2 48 8b c8 e8 ?? ?? ?? ?? '
               '48 85 c0 74 ?? 45 33 c9 4c 8b c3 8b d7 48 8b c8 48 8b 5c 24 30 48 83 c4 20 5f e9')
SIG_TRYFIND_OLD = '48 89 5c 24 08 48 89 6c 24 10 48 89 74 24 18 48 89 7c 24 20 41 56 48 83 ec 20 8b d9 4c 8b f2 33 c9 e8 ?? ?? ?? ?? 48 85 c0'
_FOIL_INLINE_ORIG = {
    'gtc': bytes.fromhex('48895c2408'),             # mov [rsp+8], rbx（GetTextureCardId 入口）
    'tex2d': bytes.fromhex('33c0488d4c243833d2'),   # xor eax,eax; lea rcx,[rsp+0x38]; xor edx,edx
    'matvar': bytes.fromhex('48c744243000000000'),  # mov qword [rsp+0x30], 0
    'deckvfx': bytes.fromhex('8b4078'),             # mov eax, [rax+0x78]（己方牌堆闪卡数）
}
_DECKVFX_NEW = bytes.fromhex('6a2858')               # push 0x28; pop rax —— 同样 3 字节，闪卡数 = 40
_STUB_OF_KIND = {'sp': 'edx', 'tex': 'edx', 'c2d': 'edx', 'texa': 'r8', 'ip1': 'ecx', 'ip2': 'ecx'}
_SLOT_ORDER = (('gp', 7), ('sp', 3), ('tex', 3), ('c2d', 3), ('texa', 3), ('ip1', 2), ('ip2', 2),
               ('tex2d', 2), ('matvar', 2))
FOIL_CAVES = sum(n for _k, n in _SLOT_ORDER)        # 27


def _h(s):
    return bytes.fromhex(s.replace(' ', ''))


Z4 = '00000000'
# 每段：(模板, [(rel32 在段内的位置, 指向)])；指向 'next' = 下一段，'last' = 本链最后一段，其余是外部目标名
_SEGS = {
    'gp': [
        (_h('53 4883ec30 8bd9 85c9 e9' + Z4), [(10, 'next')]),                 # push rbx; sub rsp,30; mov ebx,ecx; test ecx,ecx
        (_h('0f8e' + Z4 + '488d542428 e9' + Z4), [(2, 'last'), (12, 'next')]),  # jle 原样; lea rdx,[rsp+28]
        (_h('e8' + Z4 + '488b442428 e9' + Z4), [(1, 'tryfind'), (11, 'next')]),  # call TryFind; mov rax,[rsp+28]
        (_h('4885c0 0f84' + Z4 + 'e9' + Z4), [(5, 'last'), (10, 'next')]),     # test rax,rax; je 原样
        (_h('83782400 0f85' + Z4 + 'e9' + Z4), [(6, 'last'), (11, 'next')]),   # cmp FoilType,0; jne 原样
        (_h('8b402c 85c0 0f8e' + Z4 + '4883c430 5b c3'), [(7, 'last')]),       # eax=FoilCardId; >0 就返回它
        (_h('8bc3 4883c430 5b c3'), []),                                        # 原样返回卡号
    ],
    'edx': [   # 卡号在 edx（HandCardView.SetPremium / SetTexture、Card2DView.SetPremium(int)），保住 rcx r8 r9
        (_h('51 4150 4151 4883ec20 8bca e9' + Z4), [(12, 'next')]),
        (_h('e8' + Z4 + '8bd0 4883c420 e9' + Z4), [(1, 'gp'), (12, 'next')]),
        (_h('4159 4158 59 e9' + Z4), [(6, 'target')]),
    ],
    'r8': [    # 卡号在 r8d（HandCardView.SetTextureAsync(retbuf, this, cardId, …)），保住 rcx rdx r9
        (_h('51 52 4151 4883ec20 418bc8 e9' + Z4), [(12, 'next')]),
        (_h('e8' + Z4 + '448bc0 4883c420 e9' + Z4), [(1, 'gp'), (13, 'next')]),
        (_h('4159 5a 59 e9' + Z4), [(5, 'target')]),
    ],
    'ecx': [   # 卡号在 ecx（CardUtils.IsPremium 两个重载），保住 rdx
        (_h('52 4883ec20 e8' + Z4 + '8bc8 e9' + Z4), [(6, 'gp'), (13, 'next')]),
        (_h('4883c420 5a e9' + Z4), [(6, 'target')]),
    ],
    'ebp': [   # 函数体中途：ebp 里的卡号换成闪卡 ID，再补做被盖掉的 9 字节原指令
        (_h('8bcd e8' + Z4 + '8be8 e9' + Z4), [(3, 'gp'), (10, 'next')]),
        (None, [(10, 'target')]),          # 第二段 = 原 9 字节 + jmp 回去（模板运行时拼）
    ],
}


def _seg_bytes(tmpl, refs, rva, addr):
    b = bytearray(tmpl)
    for pos, who in refs:
        struct.pack_into('<i', b, pos, addr[who] - (rva + pos + 4))
    return bytes(b)


def _chain_layout(kind, extra=b''):
    segs = _SEGS[kind]
    if kind == 'ebp':
        segs = [segs[0], (extra + _h('e9' + Z4), [(len(extra) + 1, 'target')])]
    return segs


def _build_chain(kind, rvas, ext, extra=b''):
    """按段地址列表生成整条跳板：返回 [(rva, bytes)]。ext 是外部目标 {'gp','tryfind','target'}。"""
    segs = _chain_layout(kind, extra)
    out = []
    for i, (tmpl, refs) in enumerate(segs):
        addr = dict(ext)
        if i + 1 < len(rvas):
            addr['next'] = rvas[i + 1]
        addr['last'] = rvas[-1]
        out.append((rvas[i], _seg_bytes(tmpl, refs, rvas[i], addr)))
    return out


def _read_chain(raw, pe, kind, start_rva, extra=b''):
    """从第一段地址顺着跳转读出整条跳板，校验每段字节都和模板一致。
    返回 (各段地址, 外部目标 {名字: rva})；对不上返回 None。"""
    segs = _chain_layout(kind, extra)
    rvas, ext = [start_rva], {}
    try:
        for i, (tmpl, refs) in enumerate(segs):
            if i >= len(rvas):              # 最后一段只被前面的条件跳转跳到（gp 的「原样返回」）
                if '_last' not in ext:
                    return None
                rvas.append(ext['_last'])
            o = pe.off(rvas[i])
            cur = raw[o:o + len(tmpl)]
            for pos, who in refs:
                dst = rvas[i] + pos + 4 + struct.unpack_from('<i', cur, pos)[0]
                if who == 'next':
                    rvas.append(dst)
                elif who == 'last':
                    ext.setdefault('_last', dst)
                    if ext['_last'] != dst:
                        return None
                else:
                    ext[who] = dst
        if ext.get('_last', rvas[-1]) != rvas[-1]:
            return None
        ext.pop('_last', None)
        built = _build_chain(kind, rvas, ext, extra)
        for rva, b in built:
            o = pe.off(rva)
            if raw[o:o + len(b)] != b:
                return None
        return rvas, ext
    except (HotfixError, struct.error, IndexError):
        return None


def _all_caves(raw, pe):
    """il2cpp 节里所有 >=17 字节、后面紧跟函数开头的 int3 空洞（文件偏移），按地址排列。"""
    start, end = pe.code_span()
    fill = b'\xcc' * CAVE_FILL
    heads = [b''.join(bytes([v]) for v in _tokens(s)) for s in CAVE_AFTER]
    out = []
    i = raw.find(fill, start, end)
    while i >= 0:
        j = i
        while j < end and raw[j] == 0xCC:
            j += 1
        if j - i >= CAVE_FILL and any(raw[j:j + 4].startswith(h) for h in heads):
            out.append(i)
        i = raw.find(fill, j, end)
    return out


def _call_target(raw, pe, off):
    return pe.rva(off) + 5 + struct.unpack_from('<i', raw, off + 1)[0]


def _locate_tryfind(raw, pe):
    """「按卡号查卡牌数据」函数：(rva, 以前认错的那个的 rva 或 None)。"""
    table = _call_target(raw, pe, _locate_premium(raw) + 0x1d)                  # IsHighPremiumCard 里取卡牌表的那次调用
    hits = [o for o in _find_all(raw, SIG_TRYFIND) if _call_target(raw, pe, o + 32) == table]
    if len(hits) != 1:
        raise HotfixError(f'「按卡号查卡牌数据」函数找到 {len(hits)} 处（游戏可能更新了）')
    old = _find_all(raw, SIG_TRYFIND_OLD)
    return pe.rva(hits[0]), pe.rva(old[0]) if len(old) == 1 else None


def _foil_locate(raw):
    """找补丁点：返回 {'calls': [(场景组, kind, 文件偏移)], 'inline': {名字: 偏移}, 'tryfind' / 'tryfind_old': rva, 'lost': {场景: 原因}}。
    一组里有一处认不出，这一组就整组不要，用到它的场景记在 lost；别的场景照常（2026-12-25：以前「收藏」有 3 处变了，
    「对战」「牌组」也跟着用不了）。认不出的那组不可能打着补丁：补丁只写在认得出的文件里。"""
    calls, inline, miss = [], {}, {}
    for sc, lst in _FOIL_SITES.items():
        try:
            calls += [(sc, kind, _one(raw, spec, '「普卡显示为闪卡」的补丁点') + pre) for kind, pre, spec in lst]
        except HotfixError as ex:
            miss[sc] = str(ex)
    for k, (pre, spec) in _FOIL_INLINE.items():
        try:
            inline[k] = _one(raw, spec, '「普卡显示为闪卡」的补丁点') + pre
        except HotfixError as ex:
            miss[k] = str(ex)
    lost = {}
    for sc in FOIL_SCENES:
        groups, inl = _scene_parts((sc,))
        why = next((miss[k] for k in sorted(groups | inl) if k in miss), '')
        if why:
            lost[sc] = why
    if len(lost) == len(FOIL_SCENES):
        raise HotfixError(next(iter(lost.values())))
    right, wrong = _locate_tryfind(raw, _Pe(raw))
    return {'calls': calls, 'inline': inline, 'tryfind': right, 'tryfind_old': wrong, 'lost': lost}


def _scene_parts(scenes):
    """场景 → 要改的调用点场景组 + 行内补丁点。"""
    sel = set(scenes)
    groups, inl = set(), set()
    if 'battle' in sel:
        groups.add('battle')
        inl |= {'gtc', 'deckvfx'}
    if sel & {'deck', 'collection'}:
        groups.add('shared')
        inl.add('tex2d')
    if 'deck' in sel:
        groups.add('deck')
    if 'collection' in sel:
        groups.add('collection')
        inl.add('matvar')
    return groups, inl


def _foil_read(raw, pe, loc):
    """读出现在文件里闪卡补丁的样子：
    {'calls': {偏移: (kind, 原目标 rva, 跳板段 rva 列表或 None)}, 'inline': {名字: 已打?}, 'chains': [段 rva…], 'gp': [段], 'stale': 是不是查错表的旧补丁}
    认不出（字节既不是原版也不是本工具写的）抛 HotfixError。"""
    gp_chain, stale = None, False
    chains = []
    calls = {}

    def take_gp(gp_rva):
        nonlocal gp_chain, stale
        if gp_chain is None:
            r = _read_chain(raw, pe, 'gp', gp_rva)
            if r is None or r[1].get('tryfind') not in (loc['tryfind'], loc['tryfind_old']):
                raise HotfixError('「普卡显示为闪卡」的跳板对不上（文件被别的工具改过？）')
            gp_chain, stale = r[0], r[1]['tryfind'] != loc['tryfind']
        elif gp_chain[0] != gp_rva:
            raise HotfixError('「普卡显示为闪卡」的跳板对不上（有两份闪卡跳板）')

    for _sc, kind, off in loc['calls']:
        if raw[off] != 0xE8:
            raise HotfixError('「普卡显示为闪卡」的调用点字节对不上（游戏可能更新了）')
        rva = pe.rva(off)
        tgt = rva + 5 + struct.unpack_from('<i', raw, off + 1)[0]
        r = _read_chain(raw, pe, _STUB_OF_KIND[kind], tgt)
        if r is None:
            calls[off] = (kind, tgt, None)               # 原版：直接调游戏函数
        else:
            take_gp(r[1]['gp'])
            calls[off] = (kind, r[1]['target'], r[0])
            chains.append(tuple(r[0]))
    inline = {}
    for name, off in loc['inline'].items():
        orig = _FOIL_INLINE_ORIG[name]
        cur = raw[off:off + len(orig)]
        if cur == orig:
            inline[name] = None
            continue
        rva = pe.rva(off)
        if name == 'deckvfx':
            if cur != _DECKVFX_NEW:
                raise HotfixError('「普卡显示为闪卡」的牌堆特效补丁点对不上（游戏可能更新了）')
            inline[name] = ()
            continue
        if cur[:1] != b'\xe9':
            raise HotfixError('「普卡显示为闪卡」的补丁点字节对不上（游戏可能更新了）')
        dst = rva + 5 + struct.unpack_from('<i', cur, 1)[0]
        if name == 'gtc':
            take_gp(dst)
            inline[name] = ()
        else:
            if cur[5:] != b'\x90' * (len(orig) - 5):
                raise HotfixError('「普卡显示为闪卡」的补丁点字节对不上（游戏可能更新了）')
            r = _read_chain(raw, pe, 'ebp', dst, orig)
            if r is None or r[1].get('target') != rva + len(orig):
                raise HotfixError('「普卡显示为闪卡」的跳板对不上（文件被别的工具改过？）')
            take_gp(r[1]['gp'])
            inline[name] = tuple(r[0])
            chains.append(tuple(r[0]))
    return {'calls': calls, 'inline': inline, 'chains': chains, 'gp': gp_chain, 'stale': stale}


def _foil_scenes_of(loc, cur):
    """按每个场景的补丁点是否都已打上，算出现在生效的场景；有一半打一半没打的返回 partial=True。"""
    on = {}
    for sc, lst in _FOIL_SITES.items():
        offs = [off for s, _k, off in loc['calls'] if s == sc]
        done = [cur['calls'][o][2] is not None for o in offs]
        on[sc] = 'none' if not any(done) else 'all' if all(done) else 'some'       # 认不出的组没有补丁点：none
    for name in _FOIL_INLINE:
        on['i:' + name] = 'none' if cur['inline'].get(name) is None else 'all'
    scenes = []
    partial = any(v == 'some' for v in on.values())
    for sc in FOIL_SCENES:
        groups, inl = _scene_parts((sc,))
        keys = list(groups) + ['i:' + n for n in inl]
        if all(on[k] == 'all' for k in keys):
            scenes.append(sc)
    # 打了但不属于任何「完整场景」的零散补丁点：partial
    want_groups, want_inl = _scene_parts(scenes)
    for k, v in on.items():
        need = (k[2:] in want_inl) if k.startswith('i:') else (k in want_groups)
        if v != 'none' and not need:
            partial = True
    return scenes, partial


def _foil_unpatch_edits(raw, pe, loc, cur):
    """把文件里的闪卡补丁全部改回原版：返回 [(偏移, 原版字节)]。"""
    edits = []
    for off, (kind, target, chain) in cur['calls'].items():
        if chain is not None:
            edits.append((off, b'\xe8' + struct.pack('<i', target - (pe.rva(off) + 5))))
    for name, v in cur['inline'].items():
        if v is not None:
            edits.append((loc['inline'][name], _FOIL_INLINE_ORIG[name]))
    # 各条跳板占的空洞整段写回 CC（按模板长度）
    def wipe(kind, rvas, extra=b''):
        for (tmpl, _r), rva in zip(_chain_layout(kind, extra), rvas):
            edits.append((pe.off(rva), b'\xcc' * len(tmpl)))
    if cur['gp']:
        wipe('gp', cur['gp'])
    done = set()
    for off, (kind, _t, chain) in cur['calls'].items():
        if chain is not None and tuple(chain) not in done:
            done.add(tuple(chain))
            wipe(_STUB_OF_KIND[kind], chain)
    for name in ('tex2d', 'matvar'):
        v = cur['inline'].get(name)
        if v:
            wipe('ebp', v, _FOIL_INLINE_ORIG[name])
    return edits


def _foil_plan(raw, scenes):
    """按场景算出要写的东西。返回 (状态, 原因, 当前场景, 改动 [(偏移, 原版字节, 目标字节)], 认不出的场景 {场景: 原因})。
    改动的「原版字节」是真正的原版（还原后就是干净文件），「目标字节」是这次要的样子；场景为空就是全部还原。"""
    try:
        pe = _Pe(raw)
        loc = _foil_locate(raw)
        cur = _foil_read(raw, pe, loc)
    except HotfixError as ex:
        return 'unknown', str(ex), [], [], {}
    have, partial = _foil_scenes_of(loc, cur)
    state = 'partial' if partial or cur['stale'] else ('patched' if have else 'orig')          # 旧补丁也要重打
    want = tuple(sc for sc in FOIL_SCENES if sc in set(scenes or ()) and sc not in loc['lost'])
    # 先在内存里把旧补丁全拆掉，得到干净文件
    clean = bytearray(raw)
    touched = []
    for off, data in _foil_unpatch_edits(raw, pe, loc, cur):
        clean[off:off + len(data)] = data
        touched.append((off, len(data)))
    final = bytearray(clean)
    if want:
        caves = _all_caves(bytes(clean), pe)
        if len(caves) < FOIL_CAVES + 8:
            raise HotfixError('代码里放跳板的空洞不够（游戏可能更新了）')
        caves = caves[-FOIL_CAVES:]
        slots, k = {}, 0
        for name, n in _SLOT_ORDER:
            slots[name] = [pe.rva(o) for o in caves[k:k + n]]
            k += n
        groups, inl = _scene_parts(want)
        writes = []
        gp = slots['gp']
        writes += _build_chain('gp', gp, {'tryfind': loc['tryfind']})
        targets = {}
        for sc, kind, off in loc['calls']:
            if sc not in groups:
                continue
            tgt = cur['calls'][off][1]
            if targets.setdefault(kind, tgt) != tgt:
                raise HotfixError('「普卡显示为闪卡」同一类调用点的目标函数不一致（游戏可能更新了）')
            stub = slots[kind][0]
            writes.append((pe.rva(off), b'\xe8' + struct.pack('<i', stub - (pe.rva(off) + 5))))
        for kind, tgt in targets.items():
            writes += _build_chain(_STUB_OF_KIND[kind], slots[kind], {'gp': gp[0], 'target': tgt})
        for name in inl:
            off = loc['inline'][name]
            rva = pe.rva(off)
            orig = _FOIL_INLINE_ORIG[name]
            if name == 'deckvfx':
                writes.append((rva, _DECKVFX_NEW))
            elif name == 'gtc':
                writes.append((rva, b'\xe9' + struct.pack('<i', gp[0] - (rva + 5))))
            else:
                ch = slots[name]
                writes.append((rva, b'\xe9' + struct.pack('<i', ch[0] - (rva + 5)) + b'\x90' * (len(orig) - 5)))
                writes += _build_chain('ebp', ch, {'gp': gp[0], 'target': rva + len(orig)}, orig)
        cave_offs = set(caves)
        spans = []
        for rva, data in writes:
            o = pe.off(rva)
            if o in cave_offs and bytes(clean[o:o + len(data)]) != b'\xcc' * len(data):
                raise HotfixError('「普卡显示为闪卡」的跳板空洞不是空的（文件被别的工具改过？）')
            if any(o < e and s < o + len(data) for s, e in spans):
                raise HotfixError('「普卡显示为闪卡」的补丁点互相重叠（游戏可能更新了）')
            spans.append((o, o + len(data)))
            final[o:o + len(data)] = data
            touched.append((o, len(data)))
    return state, '', list(have), _diff_runs(raw, clean, final, touched), loc['lost']


def _diff_runs(raw, clean, final, touched):
    """改动过的区间合并成连续段：[(偏移, 原版字节, 目标字节)]，只留「目标和现在不同」或「目标和原版不同」的段。"""
    spans = sorted(touched)
    merged = []
    for off, n in spans:
        if merged and off <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], off + n)
        else:
            merged.append([off, off + n])
    out = []
    for s, e in merged:
        if bytes(final[s:e]) != bytes(raw[s:e]) or bytes(final[s:e]) != bytes(clean[s:e]):
            out.append((s, bytes(clean[s:e]), bytes(final[s:e])))
    return out


# ---------------------------------------------------------------- 对外接口
def copies(data_dir):
    """要改的文件：GameAssembly.dll（data_dir 是 …_Data，DLL 在它上一级）。"""
    root = os.path.dirname(os.path.normpath(data_dir))
    p = os.path.join(root, DLL)
    try:
        return [p] if gamefs.FS.isfile(p) else []
    except OSError:
        return []


def _group_state(raw, pts):
    """一组补丁点现在的状态：patched / orig / partial / unknown（附原因）。"""
    out = []
    for pt in pts:
        cur = raw[pt['off']:pt['off'] + len(pt['new'])]
        if cur == pt['new']:
            done = True
        elif cur == pt['orig'] or cur in (pt.get('legacy') or ()):
            done = False
        else:
            return 'unknown', '「%s」现在的字节对不上（游戏可能更新了）' % pt['name'], out
        out.append((pt['off'], pt['orig'], pt['new'], done))
    state = 'patched' if all(d for *_, d in out) else (
        'orig' if not any(d for *_, d in out) else 'partial')
    return state, '', out


@by_content(keep=2)             # 200 MB 搜几十遍约 2.3 秒，算一次内容哈希只要 0.07 秒
def _analyze(raw):
    card, card_why, home, home_why, gold, gold_why = _points(raw)
    c_state, c_why, c_pts = _group_state(raw, card) if card else ('unknown', card_why, [])
    h_state, h_why, h_pts = _group_state(raw, home) if home else ('unknown', home_why, [])
    g_state, g_why, g_pts = _group_state(raw, gold) if gold else ('unknown', gold_why, [])
    try:
        f_state, f_why, f_scenes, _, f_lost = _foil_plan(raw, ())
    except HotfixError as ex:
        f_state, f_why, f_scenes, f_lost = 'unknown', str(ex), [], {}
    return {'state': c_state, 'why': c_why,
            'points': [(o, None if d else a, b) for o, a, b, d in c_pts],
            'home': h_state, 'home_point': (h_pts[0][0] if h_pts else None),
            'home_points': [(o, None if d else a, b) for o, a, b, d in h_pts],
            'home_why': h_why,
            'frame_gold': g_state, 'frame_gold_why': g_why,
            'frame_gold_points': [(o, None if d else a, b) for o, a, b, d in g_pts],
            'foil': f_state, 'foil_why': f_why, 'foil_scenes': f_scenes, 'foil_lost': f_lost}


def status(data_dir):
    out = []
    for p in copies(data_dir):
        try:
            info = _analyze(gamefs.FS.read(p))
        except OSError as ex:
            info = {'state': 'unknown', 'why': str(ex), 'points': [],
                    'home': 'unknown', 'home_point': None,
                    'home_points': [], 'home_why': str(ex),
                    'frame_gold': 'unknown', 'frame_gold_why': str(ex),
                    'frame_gold_points': [],
                    'foil': 'unknown', 'foil_why': str(ex), 'foil_scenes': [], 'foil_lost': {}}
        out.append({'path': p, **info})
    return out


def _write_at(path, edits):
    raw = bytearray(gamefs.FS.read(path))
    for off, data in edits:
        raw[off:off + len(data)] = data
    gamefs.FS.write_atomic(path, bytes(raw))


def _game_running(data_dir):
    """游戏是否在运行。运行时 GameAssembly.dll 被映射成模块，写这份文件会失败，
    所以替换前先给出明确提示（和 fps_intl 用同一个判断）。"""
    try:
        from .fps import game_running
        return game_running(os.path.dirname(os.path.normpath(data_dir)))
    except Exception:
        return False


def apply(data_dir, card=True, home=False, frame_gold=False, foil_scenes=(), **_unsupported):
    # **_unsupported：国服 hotfix.apply 才有的参数（evo_ids、diag、zevo……）传进来也不报错，国际服没有这些补丁
    """给 GameAssembly.dll 打异画/主页语音/暗金卡框补丁（已打过的不动）。

    返回 (记录 {路径: [...]}, 认不出的 [(路径, 原因)], 跳过的 [])——和国服 hotfix.apply 一样三个值
    （2026-12-04 之前只返回两个，国际服用了卡面异画/主页语音时「一键替换」直接报错中断）。
    foil_scenes：普卡显示为闪卡的生效场景（⑦，2026-12-16）；为空且文件里打着闪卡补丁时把它拆掉。"""
    rec, bad = {}, []
    want_foil = tuple(sc for sc in FOIL_SCENES if sc in set(foil_scenes or ()))
    sts = status(data_dir)
    foil_todo = any(want_foil or st.get('foil') in ('patched', 'partial') for st in sts)
    if sts and (card or home or frame_gold or foil_todo) and _game_running(data_dir):
        raise HotfixError('游戏正在运行，请先完全退出游戏再替换'
                          '（卡面异画、主页语音、暗金卡框和普卡闪卡的补丁要改游戏的主程序文件，运行中改不了）')
    for st in sts:
        p = st['path']
        todo = []
        if card:
            if st['state'] == 'unknown':
                bad.append((p, st.get('why', '')))
            elif st['state'] != 'patched':
                todo += [(o, a, b) for o, a, b in st['points'] if a]
        if home:
            if st.get('home') == 'unknown':
                bad.append((p, st.get('home_why') or '主页插画语音的补丁点认不出来'))
            elif st.get('home') != 'patched':
                todo += [(o, a, b) for o, a, b in (st.get('home_points') or []) if a]
        if frame_gold:
            if st.get('frame_gold') == 'unknown':
                bad.append((p, st.get('frame_gold_why') or '战场暗金卡框的补丁点认不出来'))
            elif st.get('frame_gold') != 'patched':
                todo += [(o, a, b) for o, a, b in (st.get('frame_gold_points') or []) if a]
        foil_items = []
        lost = st.get('foil_lost') or {}
        scenes = tuple(sc for sc in want_foil if sc not in lost)
        bad += [(p, f'普卡显示为闪卡的「{FOIL_LABELS[sc]}」：{lost[sc]}') for sc in want_foil if sc in lost]
        if want_foil or st.get('foil') in ('patched', 'partial'):
            if st.get('foil') == 'unknown':
                if want_foil:
                    bad.append((p, st.get('foil_why') or '普卡显示为闪卡的补丁点认不出来'))
            elif not (st.get('foil') == 'patched' and tuple(st.get('foil_scenes') or ()) == scenes) and (scenes or st.get('foil') != 'orig'):
                # 在打完上面几组之后的文件上算（闪卡跳板从节末尾取空洞，和它们不会重叠）
                cur = bytearray(gamefs.FS.read(p))
                for off, orig, new in todo:
                    cur[off:off + len(new)] = new
                try:
                    f_state, f_why, _have, foil_items, _lost = _foil_plan(bytes(cur), scenes)
                except HotfixError as ex:
                    f_state, f_why, foil_items = 'unknown', str(ex), []
                if f_state == 'unknown':
                    bad.append((p, f_why or '普卡显示为闪卡的补丁点认不出来'))
                    foil_items = []
        if not todo and not foil_items:
            continue
        _write_at(p, [(off, new) for off, orig, new in todo] + [(off, new) for off, orig, new in foil_items])
        rec[p] = ([{'off': off, 'orig': orig.hex(), 'new': new.hex()} for off, orig, new in todo]
                  + [{'off': off, 'orig': orig.hex(), 'new': new.hex(), 'foil': True, 'scenes': list(scenes)} for off, orig, new in foil_items])
    return rec, bad, []


def _upgrade_rec(rec):
    """旧记录里 ③ 的 new 是旧写法；如果文件已经被原地升级成新写法（upgrade），按新写法的字节还原。"""
    out = {}
    for p, items in (rec or {}).items():
        try:
            raw = gamefs.FS.read(p)
        except OSError:
            out[p] = items
            continue
        fixed = []
        for r in items if isinstance(items, list) else [items]:
            r = dict(r) if isinstance(r, dict) else r
            if isinstance(r, dict) and 'off' in r:
                new = bytes.fromhex(r['new'])
                cur = raw[r['off']:r['off'] + len(new)]
                if cur != new:
                    if len(new) == 7 and new[0] == 0xE9 and new[5:] == b'\x90\x90' and cur == new[:6] + b'\x8b':
                        r['new'] = cur.hex()
                    elif len(new) == CAVE_FILL and _looks_like_cave(new, 0):
                        old_ord = new[1:2] == b'\xe8' and new[6:10] == b'\x48\x83\xec\x20'
                        if old_ord:
                            mid = new[10:12]
                            call_rel = struct.unpack_from('<i', new, 2)[0] - 4
                            jmp_rel = struct.unpack_from('<i', new, 13)[0] - (6 if mid == b'\x8b\xd8' else 0)
                            up = b'\x53\x48\x83\xec\x20\xe8' + struct.pack('<i', call_rel) + b'\x8b\xc8\xe9' + struct.pack('<i', jmp_rel)
                            if cur == up:
                                r['new'] = cur.hex()
                            elif mid == b'\x8b\xd8':
                                # 兼容仅做过旧版 +12 -> +6 升级、尚未修正栈顺序的跳板
                                up_old = new[:10] + b'\x8b\xc8\xe9' + struct.pack('<i', jmp_rel)
                                if cur == up_old:
                                    r['new'] = cur.hex()
            fixed.append(r)
        out[p] = fixed
    return out


def upgrade(data_dir):
    """把旧版工具打的 ③（跳过 0 检查，或把 sub rsp,0x20 放在 call 之后破坏 Win64 shadow space）原地改成新写法。返回改过的文件。"""
    done = []
    if _game_running(data_dir):
        return done
    for p in copies(data_dir):
        try:
            raw = gamefs.FS.read(p)
            pe = _Pe(raw)
            off = _locate_premium(raw)
        except (OSError, HotfixError):
            continue
        if raw[off:off + 1] != b'\xe9' or raw[off + 5:off + 7] not in (b'\x90\x90', b'\x90\x8b'):
            continue
        cave_rva = pe.rva(off) + 5 + struct.unpack_from('<i', raw, off + 1)[0]
        try:
            cave_off = pe.off(cave_rva)
        except HotfixError:
            continue
        if not _looks_like_cave(raw, cave_off) or _looks_like_cave(raw, cave_off, legacy=False):
            continue
        # 到这里一定是 old_ord（先 call 后 sub rsp, 0x20）的 +12 或 +6 旧跳板
        is_old_entry = raw[off + 5:off + 7] == b'\x90\x90'
        is_skip_zero = raw[cave_off + 10:cave_off + 12] == b'\x8b\xd8'
        rel = struct.unpack_from('<i', raw, cave_off + 13)[0]
        want_target = pe.rva(off) + (12 if is_skip_zero else 6)
        if cave_rva + 17 + rel != want_target:
            continue
        call_rel = struct.unpack_from('<i', raw, cave_off + 2)[0] - 4
        new_rel = rel - (6 if is_skip_zero else 0)
        new_cave = b'\x53\x48\x83\xec\x20\xe8' + struct.pack('<i', call_rel) + b'\x8b\xc8\xe9' + struct.pack('<i', new_rel)
        patches = [(cave_off, new_cave)]
        if is_old_entry:
            patches.insert(0, (off + 6, b'\x8b'))
        _write_at(p, patches)
        done.append(p)
    return done


def revert(rec):
    """按记录还原（和 hotfix.revert 一样；旧记录对上原地升级过的字节也能还原）。"""
    from .hotfix import revert as _revert
    return _revert(_upgrade_rec(rec))


def version(data_dir):
    """给界面看的一行版本信息。"""
    for p in copies(data_dir):
        try:
            with open(p, 'rb') as fp:
                head = fp.read(8 << 20)
            return '%s %s' % (DLL, hashlib.sha1(head).hexdigest()[:16])
        except OSError:
            pass
    return ''
