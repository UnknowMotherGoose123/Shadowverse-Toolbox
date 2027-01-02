"""游戏代码补丁：战绩要用的两行（2026-12-31），和记牌器一起装、一起卸。

  PlayCardAlly Battle <结果> <对战类型>     一局结束：结果 1 赢、2 输、3 无效；类型是游戏的 BattleType（102 天梯、1002 练习……）
  PlayCardAlly DeckList <卡组名>            写在每行卡组链接的前面

结果写在结算数据 BattleResultViewData 的构造函数里：打完一局、投降、断线都会走到。从回放进结算时第二个参数（只显示最后一页）为真，
不写；观战有自己的收尾，只有无效的对局才走到这里。卡组名写在 GetUrlFromDeck 里，卡组链接都由它生成。
开头用 PlayCardAlly：安装包按行首挑日志，PlayCard 开头的一律放行（见 oppo.py）。两处都不用局部变量。
"""
import struct

RES_HEAD, RES_END, RES_DECK, RES_CR = ('PlayCard', 'Ally'), 'Battle', 'DeckList', 'Class'
_T = struct.Struct('<I').pack


def _field_type_byte(a, tok):
    """校验 MemberRef 确实是字段（签名首字节 0x06），返回字段类型首字节；不匹配返回 None。"""
    if not tok or (tok >> 24) != 0x0A:
        return None
    row = tok & 0xFFFFFF
    if not (1 <= row <= a.mr[2]):
        return None
    q = a.mr[0] + (row - 1) * a.mr[1] + a.mr[3] + a.sidx
    sg = a.blob(struct.unpack_from('<H' if a.bidx == 2 else '<I', a.raw, q)[0])
    if len(sg) < 2 or sg[0] != 0x06:
        return None
    return sg[1]


def _cr_tokens(a):
    """定位并校验天梯 CR 分所需的全部 token；任一缺失或签名不符返回 None。"""
    rk = a.typeref_tok('Wizard2.Domain', 'RankBattleFinishData')
    rm = _any_method_tok(a, 'RankBattleFinishData', 'RankMatchResult')
    cr = _any_method_tok(a, 'RankMatchResultData', 'ClassRating')
    cb, ca, cg = (_any_method_tok(a, 'ClassRatingResult', n) for n in ('before_rating', 'after_rating', 'after_grade'))
    if not (rk and rm and cr and cb and ca and cg):
        return None
    if (_field_type_byte(a, rm) != 0x12 or _field_type_byte(a, cr) != 0x12
            or _field_type_byte(a, cb) not in (0x08, 0x09)
            or _field_type_byte(a, ca) not in (0x08, 0x09)
            or _field_type_byte(a, cg) not in (0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x11)):
        return None
    return rk, rm, cr, cb, ca, cg


def _cr_body(a, head, text, join, say, i4, tostr, strs):
    """天梯结算的 CR 分行：PlayCardAlly Class <战前> <战后> <评级>；缺字段或签名不符就跳过，不影响输赢。"""
    toks = _cr_tokens(a) if RES_CR in strs else None
    if not toks:
        return b''
    rk, rm, cr, cb, ca, cg = toks
    cast = b'\x03\x75' + _T(rk)
    get_rm = cast + b'\x7b' + _T(rm)
    get_cr = get_rm + b'\x7b' + _T(cr)
    val = lambda tok, conv=b'': get_cr + b'\x7b' + _T(tok) + conv + b'\x8c' + _T(i4) + b'\x6f' + _T(tostr) + text(' ') + join  # noqa: E731
    inner = head(RES_CR) + val(cb) + val(ca) + val(cg, b'\x69') + say
    for check in (get_cr, get_rm, cast):
        inner = check + b'\x39' + struct.pack('<i', len(inner)) + inner
    return inner


def _result_has_cr(a, rva):
    """已打补丁的 BattleResultViewData..ctor 是否包含 CR 分记录；游戏里没有或签名不符时视为满足。"""
    toks = _cr_tokens(a)
    if not toks or RES_CR not in _us_tokens(a, (RES_CR,)):
        return True
    return _T(toks[4]) in _parse_method_blob(a, rva)['code']


def _result_bodies(a, build=True):
    """[(MethodDef 行, 原 RVA, 新方法体或 None, 必须有)]；认不出的那处不加。"""
    exc, i4 = a.typeref_tok('System', 'Exception'), a.typeref_tok('System', 'Int32')
    one = lambda ns, t, n, sig: (a.memberref_toks(ns, t, n, sig) or [0])[0]         # noqa: E731
    log = one('UnityEngine', 'Debug', 'Log', DIAG_LOGERROR_SIG)
    concat = one('System', 'String', 'Concat', b'\x00\x03\x0e\x0e\x0e\x0e')
    tostr = one('System', 'Object', 'ToString', b'\x20\x00\x0e')
    strs = _us_tokens(a, (*RES_HEAD, RES_END, RES_DECK, RES_CR, ' '))
    if not (exc and i4 and log and concat and tostr) or not {RES_HEAD[0], RES_HEAD[1], RES_END, RES_DECK, ' '}.issubset(strs):
        return []
    text = lambda s: b'\x72' + _T(strs[s])                                          # noqa: E731
    join = b'\x28' + _T(concat)
    say = b'\x28' + _T(log)
    head = lambda what: text(RES_HEAD[0]) + text(RES_HEAD[1]) + text(' ') + join + text(what) + text(' ') + join    # noqa: E731
    out = []

    def add(ns, tn, mn, like, guards, body):
        """guards：[(取值的代码, 跳走的条件 0x39 为假 / 0x3A 为真)]，碰到就不写。"""
        hit = [(r, rva) for r, (nm, rva) in a.methods_of(ns, tn).items() if nm == mn and rva and like(_method_sig(a, r))]
        if len(hit) != 1:
            return
        code = body
        for get, op in reversed(guards):
            code = get + bytes([op]) + struct.pack('<i', len(code)) + code
        out.append((*hit[0], _guarded(a, hit[0][1], code, exc) if build else None, True))

    won, kind = (_any_method_tok(a, 'BattleFinishData', n) for n in ('BattleResult', 'BattleType'))
    if won and kind:
        num = lambda tok: b'\x03\x7b' + _T(tok) + b'\x8c' + _T(i4) + b'\x6f' + _T(tostr) + text(' ') + join         # noqa: E731
        cr_code = _cr_body(a, head, text, join, say, i4, tostr, strs)
        add('Wizard2.View', 'BattleResultViewData', '.ctor', lambda s: s[:4] == b'\x20\x03\x01\x12' and s[-2:] == b'\x02\x02',
            [(b'\x04', 0x3A), (b'\x03', 0x39)], cr_code + head(RES_END) + num(won) + num(kind) + say)
    name = _any_method_tok(a, 'DeckInfo', 'DeckName')
    if name:
        add('Wizard2.View', TRK_URL[0], TRK_URL[1], lambda s: s[:4] == b'\x00\x01\x0e\x12',
            [(b'\x02', 0x39)], head(RES_DECK) + b'\x02\x7b' + _T(name) + text(' ') + join + say)
    return out


# 别的子模块的名字放在最后导入，见 __init__.py
from .evo import (_us_tokens)  # noqa: E402
from .foil import (_parse_method_blob)  # noqa: E402
from .diag import (DIAG_LOGERROR_SIG, _any_method_tok)  # noqa: E402
from .tracker import (TRK_URL, _guarded, _method_sig)  # noqa: E402
