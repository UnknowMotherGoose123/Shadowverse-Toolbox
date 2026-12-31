"""游戏代码补丁：记牌器里自己的魔力增幅次数（2026-12-30）。

一次增幅服务器推一条明细（被增幅的手牌、每张发动几次），直接交给 BattleView.RunSpellBoost(手牌, 是否超进化, 次数)；
每张手牌到现在一共被增幅了几次写在状态里（BattleHandCardMpo.SpellBoostCount）。写两种行：
  PlayCardAlly Card <次数>                          自己的手牌发动了几次魔力增幅
  PlayCardAlly Hand <编号>/<卡号>/<次数> …           手上能被增幅的牌各有几次；跟在状态行后面，一张都没有就不写这行
  PlayCardAlly CardDetail <技能编号> …              自己发动的技能（oppo.py 的 _Details.skills），手上没有能增幅的牌时靠它数
以 PlayCard 开头的原因同 oppo.py。
明细里没有现成的引用能看出是谁的手牌，所以拿编号去问「我手上有没有这张」：对手的次数和张数不写进日志。
"""
import struct

ALLY = ('PlayCard', 'Ally')


def _boost_hand(a, r, players, hands):
    """接在状态行后面的代码（局部变量 0 = 整数，1 = 字符串）。players：取出 root.Players 的代码。"""
    H = 'BattleHandCardMpo'
    count, item = _generic_tok(a, 'IReadOnlyCollection`1', H, 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', H, 'get_Item')
    has, uid, cid, num = (_any_method_tok(a, H, n) for n in ('get_HasSpellBoost', 'get_UniqueId', 'get_CardId', 'get_SpellBoostCount'))
    if not (count and item and has and uid and cid and num):
        raise HotfixError('手牌的类型和预期不一样')
    c = _Code()
    lst = players + b'\x16\x9a' + _call(hands)
    one = lst + b'\x06' + _call(item)
    c.add(lst)
    c.br(BRFALSE, 'end')
    c.add(r.str(' ') + b'\x0b\x16\x0a')
    c.br(BR, 'cond')
    c.mark('loop')
    c.add(one + _call(has))
    c.br(BRFALSE, 'next')
    for tok, sep in ((uid, '/'), (cid, '/'), (num, ' ')):
        c.add(r.glue(one + _call(tok) + r.text(tok), r.str(sep)))
    c.mark('next')
    c.add(b'\x06\x17\x58\x0a')
    c.mark('cond')
    c.add(b'\x06' + lst + _call(count))
    c.br(BLT, 'loop')
    c.add(b'\x07' + r.str(' '))                    # 还是一开始那个字符串：一张都没有
    c.br(BEQ, 'end')
    cat = b'\x28' + _T(r.concat)
    c.add(r.head(ALLY) + r.str('Hand') + b'\x07' + cat + b'\x28' + _T(r.log))
    c.mark('end')
    return c.done()


def _boost_original(a, m):
    """RunSpellBoost 原来的代码换成不用局部变量的写法（意思一样），这样才能换上带枚举器的局部变量表。
    原代码：建一个小对象存好 this 和前两个参数，包成动画放进队列。和预期不一样就抛 HotfixError。"""
    ins = [x[1] for x in _decode_il(m['code'])]
    want = ['73', '0a', '06', '02', '7d', '06', '03', '7d', '06', '04', '7d', '02', '7b', '06', 'fe06', '73', '16', '73', '6f', '2a']
    if len(ins) != len(want) or m['eh'] or any(not x.hex().startswith(w) for x, w in zip(ins, want)):
        raise HotfixError('魔力增幅的代码和预期不一样（游戏代码可能更新了）')
    dup = b'\x25'
    return b''.join([ins[11], ins[12], ins[0], dup, ins[3], ins[4], dup, ins[6], ins[7], dup, ins[9], ins[10], *ins[14:]])


def _boost_run(a, row):
    """RunSpellBoost 开头的代码：(代码, 局部变量表, Exception)。"""
    r, c = _Refs(a), _Code()
    sig = _method_sig(a, row)
    el = (_sig_locals(b'\x07\x01' + sig[3:]) or [b''])[0]
    at = el.find(b'\x01\x12')
    if el[:2] != b'\x15\x12' or at < 0 or sig[3 + len(el):] != b'\x02\x08':
        raise HotfixError('魔力增幅的参数和预期不一样')
    each, = _need(_members_of(a, spec=el), 'GetEnumerator')
    uid, = _need(_members_of(a, ref=el[at + 2:]), 'get_UniqueId')
    i, k, enum = _enum_locals(a, el[at + 1:])
    now, step = _need(_members_of(a, spec=enum), 'get_Current', 'MoveNext')
    mine = [q for q, (nm, rva) in a.methods_of('Wizard2.View', 'BattleView').items()
            if nm == 'HasHandCard' and rva and _method_sig(a, q)[:5] == b'\x20\x02\x02\x02\x11']
    if len(mine) != 1:
        raise HotfixError('找不到查手牌的方法')
    ref = b'\x12' + bytes([k])
    c.add(b'\x03')
    c.br(BRFALSE, 'end')
    c.add(b'\x03' + _call(each) + b'\x13' + bytes([k]))
    c.br(BR, 'next')
    c.mark('one')
    c.add(b'\x02\x17' + ref + b'\x28' + _T(now) + _call(uid) + b'\x28' + _T(0x06000000 | mine[0]))
    c.br(BRFALSE, 'next')
    cat = b'\x28' + _T(r.concat)
    c.add(r.head(ALLY) + r.str('Card') + r.str(' ') + cat + b'\x05\x8c' + _T(r.i4) + b'\x6f' + _T(r.tostr) + r.str(' ') + cat + b'\x28' + _T(r.log))
    c.br(BR, 'end')                                # 一条明细写一次，不管增幅了几张
    c.mark('next')
    c.add(ref + b'\x28' + _T(step))
    c.br(BRTRUE, 'one')
    c.mark('end')
    return c.done(), 0x11000000 | i, r.exc


def _boost_bodies(a, build=True):
    """[(MethodDef 行, 原 RVA, 新方法体或 None, 必须有)]；认不出就不加，次数改由工具按状态里的数字推算。"""
    try:
        hit = [(r, rva) for r, (nm, rva) in a.methods_of('Wizard2.View', 'BattleView').items() if nm == 'RunSpellBoost' and rva]
        if len(hit) != 1:
            return []
        code, lsig, exc = _boost_run(a, hit[0][0])
        body = _guarded(a, hit[0][1], code, exc, extra_lsig=lsig, stack=8,
                        code=_boost_original(a, _parse_method_blob(a, hit[0][1]))) if build else None
        return [(*hit[0], body, False)]
    except (HotfixError, TypeError, IndexError, struct.error):
        return []


# 别的子模块的名字放在最后导入，见 __init__.py 的说明
from .points import (HotfixError)  # noqa: E402
from .foil import (_decode_il, _parse_method_blob)  # noqa: E402
from .diag import (_any_method_tok)  # noqa: E402
from .tracker import (_generic_tok, _guarded, _members_of, _method_sig, _sig_locals)  # noqa: E402
from .oppo import (_call, _Code, _enum_locals, _need, _Refs, _T, BEQ, BLT, BR, BRFALSE, BRTRUE)  # noqa: E402
