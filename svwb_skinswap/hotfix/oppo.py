"""游戏代码补丁：记牌器里对手这边的内容（2026-12-29）。

只写服务器公开给自己的那些（游戏的「对战记录」页面上看得到）：加入对手手牌的牌、对手打出和弃掉的牌、对手的手牌张数。
服务器每次推来的明细（BattleResponse）会逐条交给对战记录：BattleUIFacade.AddBattleLog → UIDialogBattleLog.AddFrame。
这两个方法都没有局部变量，可以换上带「整数 + 字符串」或带枚举器的现成变量表，所以分两处写。

每行都以 PlayCardOppo 开头：v2.6.9 起的安装包按行首挑日志（FileService.trackerLine），PlayCard 开头的一律放行，
手机上不用换安装包就能收到。写的几种行（<牌> = <编号>/<卡号>，编号或卡号没公开时是 0，也可以只有 /<卡号>）：
  PlayCardOppo Hand <手牌张数>
  PlayCardOppo Card 1 <进手牌的张数> <牌> …       生成的牌加入手牌，手牌满了没加进去的排在后面
  PlayCardOppo Card 0 <进手牌的张数>              同上，但没公开是什么牌
  PlayCardOppo PlayCard <牌>                      打出
  PlayCardOppo DestroyCard <牌> …                 弃掉、消失、当了融合素材
  PlayCardOppo CardBack <牌> …                    回牌库
  PlayCardOppo CardDetail <牌>                    融合的主体（还在手上）
  PlayCardOppo EvolveHandCard <0/1> <牌>          手上的一张变成了这张；1 = 变的是刚才融合的那张
看回放时整局的明细会在开头一次写完，和画面对不上，所以回放不写。
"""
import struct

OPP_HEAD = ('PlayCard', 'Oppo')
OPP_HAND, OPP_ADD, OPP_PLAY, OPP_LOSE, OPP_BACK, OPP_FUSED, OPP_TURN = 'Hand', 'Card', 'PlayCard', 'DestroyCard', 'CardBack', 'CardDetail', 'EvolveHandCard'
OPP_SKIP = ('BattleReplayUIFacade', 'BattleHistoryWatchUIFacade')
_T = struct.Struct('<I').pack
FOR_PUT = 5                              # BattleRemoveType.ForPut：打出时从手上拿走，和「打出」是同一件事


class _Code:
    """拼 IL：跳转一律用长的，写标签名，最后统一填。"""

    def __init__(self):
        self.b, self.fix, self.lab = bytearray(), [], {}

    def add(self, *parts):
        for p in parts:
            self.b += p

    def br(self, op, label):
        self.b += bytes([op]) + b'\0\0\0\0'
        self.fix.append((len(self.b), label))

    def mark(self, label):
        self.lab[label] = len(self.b)

    def done(self):
        for at, label in self.fix:
            struct.pack_into('<i', self.b, at - 4, self.lab[label] - at)
        return bytes(self.b)


BR, BRFALSE, BRTRUE, BEQ, BLT = 0x38, 0x39, 0x3A, 0x3B, 0x3F


class _Refs:
    """要用到的引用；缺一个就抛 HotfixError。局部变量：0 = 整数，1 = 字符串。"""

    def __init__(self, a):
        self.a = a
        one = lambda ns, t, n, sig: (a.memberref_toks(ns, t, n, sig) or [0])[0]     # noqa: E731
        self.i4 = a.typeref_tok('System', 'Int32')
        self.exc = a.typeref_tok('System', 'Exception')
        self.log = one('UnityEngine', 'Debug', 'Log', DIAG_LOGERROR_SIG)
        self.concat = one('System', 'String', 'Concat', b'\x00\x03\x0e\x0e\x0e\x0e')
        self.tostr = one('System', 'Object', 'ToString', b'\x20\x00\x0e')
        self.strs = _us_tokens(a, {*OPP_HEAD, OPP_HAND, OPP_ADD, OPP_PLAY, OPP_LOSE, OPP_BACK, OPP_FUSED, OPP_TURN, ' ', '/', 'Ally'})
        self.loc = _local_sig_tok(a, (b'\x07\x02\x08\x0e',))
        if not (self.i4 and self.exc and self.log and self.concat and self.tostr and self.loc and len(self.strs) == 11):
            raise HotfixError('缺少记牌器要用的方法或字符串')

    def ret(self, tok):
        """成员引用写明的返回类型（字段是字段类型）的签名字节。"""
        a = self.a
        q = a.mr[0] + ((tok & 0xFFFFFF) - 1) * a.mr[1] + a.mr[3] + a.sidx
        sg = a.blob(struct.unpack_from('<H' if a.bidx == 2 else '<I', a.raw, q)[0])
        return sg[1:] if sg[:1] == b'\x06' else sg[2:]

    def text(self, tok):
        """栈顶是 tok 取出来的值：变成字符串。按写明的类型装箱，不认识的类型不猜。"""
        rt = self.ret(tok)
        box = self.i4 if rt in (b'\x08', b'\x02') else 0
        if rt[:1] == b'\x11':
            ref = rt[1:] + b'\0'
            v = ref[0] if ref[0] < 0x80 else (ref[0] & 0x3F) << 8 | ref[1]
            if v & 3 == 1 and self.a.typeref(v >> 2)[1] in ('CardId', 'BattleCardUniqueId'):
                box = 0x01000000 | v >> 2
        if not box:
            raise HotfixError('编号或卡号的类型和预期不一样')
        return b'\x8c' + _T(box) + b'\x6f' + _T(self.tostr)

    def of(self, name, *want):
        """某种明细：(取出它的代码 ldarg.1; isinst 类型, {成员: 令牌})。"""
        a = self.a
        rows = [r for r in range(1, a.tr[2] + 1) if a.typeref(r)[1] == name]
        if len(rows) != 1:
            raise HotfixError(f'找不到 {name}')
        got = _members_of(a, ref=_ref_bytes(rows[0]))
        if not all(got.get(w) for w in want):
            raise HotfixError(f'{name} 的内容和预期不一样')
        return b'\x03\x75' + _T(0x01000000 | rows[0]), got

    def str(self, s):
        return b'\x72' + _T(self.strs[s])

    def head(self, words=OPP_HEAD):
        """栈上放一个 "PlayCardOppo "。"""
        return self.str(words[0]) + self.str(words[1]) + self.str(' ') + b'\x28' + _T(self.concat)

    def start(self, kind):
        """s = "PlayCardOppo <kind> "。"""
        return self.head() + self.str(kind) + self.str(' ') + b'\x28' + _T(self.concat) + b'\x0b'

    def glue(self, x, y):
        """s = s + x + y；x、y 是取出字符串的代码。"""
        return b'\x07' + x + y + b'\x28' + _T(self.concat) + b'\x0b'

    def write(self):
        return b'\x07\x28' + _T(self.log)


def _ref_bytes(row):
    v = row << 2 | 1
    return bytes([v]) if v < 0x80 else struct.pack('>H', v | 0x8000)


def _call(tok):
    return b'\x6f' + _T(tok)


def _elem(r, tok):
    """成员引用 tok 返回 List<X>：(清单的成员, X 的成员, X 的类型字节)。"""
    el = r.ret(tok)
    at = el.find(b'\x01\x12')
    if el[:2] != b'\x15\x12' or at < 0:
        raise HotfixError('清单的类型和预期不一样')
    return _members_of(r.a, spec=el), _members_of(r.a, ref=el[at + 2:]), el[at + 1:]


def _need(got, *want):
    if not all(got.get(w) for w in want):
        raise HotfixError('明细里的牌和预期不一样')
    return [got[w] for w in want]


def _enum_locals(a, t):
    """现成的、带 List<t>.Enumerator 的局部变量表：(第几张表, 第几个变量, 枚举器的类型字节)。t：元素的类型字节。"""
    tail = b'\x01' + t
    for i in range(1, _heap_table(a, 0x11)[1] + 1):
        blob = _sig_blob(a, 0x11, i)
        ls = _sig_locals(blob) or [] if tail in blob else []
        hit = next(((i, k, x) for k, x in enumerate(ls) if x[:2] == b'\x15\x11' and x.endswith(tail)), None)
        if hit:
            return hit
    raise HotfixError('没有能用的局部变量表')


class _Details:
    """AddBattleLog 开头的代码：一种明细一段，加入手牌、打出、融合、变化、回牌库。"""

    def __init__(self, a):
        self.a, self.r, self.c = a, _Refs(a), _Code()
        H = 'BattleHandCardMpo'
        self.ids = _any_method_tok(a, H, 'get_UniqueId'), _any_method_tok(a, H, 'get_CardId')
        self.count, self.item = _generic_tok(a, 'IReadOnlyCollection`1', H, 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', H, 'get_Item')
        if not (all(self.ids) and self.count and self.item):
            raise HotfixError('手牌的类型和预期不一样')

    def case(self, name, *want, mine='get_IsAlly'):
        """不是这种明细就跳到下一种；是自己这边的就结束。返回 (取出明细的代码, 成员)。"""
        self.name = name
        me, got = self.r.of(name, *want, *([mine] if mine else []))
        self.c.add(me)
        self.c.br(BRFALSE, 'not ' + name)
        if mine:
            self.c.add(me + _call(got[mine]))
            self.c.br(BRTRUE, 'end')
        return me, got

    def finish(self):
        self.c.add(self.r.write())
        self.c.br(BR, 'end')
        self.c.mark('not ' + self.name)

    def card(self, one, ids=None):
        r, (uid, cid) = self.r, ids or self.ids
        self.c.add(r.glue(one + _call(uid) + r.text(uid), r.str('/')), r.glue(one + _call(cid) + r.text(cid), r.str(' ')))

    def cards(self, size, one, ids=None):
        """for (i = 0; i < size; i++) 写一张；one 是取出第 i 张的代码。"""
        c, name = self.c, 'loop ' + self.name
        c.add(b'\x16\x0a')
        c.br(BR, name + '?')
        c.mark(name)
        self.card(one, ids)
        c.add(b'\x06\x17\x58\x0a')
        c.mark(name + '?')
        c.add(b'\x06' + size)
        c.br(BLT, name)

    def skip_replay(self):
        for tn in OPP_SKIP:
            row = [i + 1 for i, x in enumerate(self.a.types) if x[1] == tn]
            if len(row) != 1:
                raise HotfixError(f'找不到 {tn}')
            self.c.add(b'\x02\x75' + _T(0x02000000 | row[0]))
            self.c.br(BRTRUE, 'end')

    def tokens(self):
        r, c = self.r, self.c
        me, got = self.case('BattleResponseHandToken', 'get_Cards', 'get_AddNum', 'get_IsOpen')
        c.add(r.start(OPP_ADD))
        for g in ('get_IsOpen', 'get_AddNum'):
            c.add(r.glue(me + _call(got[g]) + r.text(got[g]), r.str(' ')))
        c.add(me + _call(got['get_IsOpen']))
        c.br(BRFALSE, 'hidden')                                                # 没公开的只写张数
        lst = me + _call(got['get_Cards'])
        self.cards(lst + _call(self.count), lst + b'\x06' + _call(self.item))
        c.mark('hidden')
        self.finish()

    def plays(self):
        r, c = self.r, self.c
        me, got = self.case('BattleResponsePlayHide', 'get_Card', mine=None)    # 这一种只有对手的
        c.add(r.start(OPP_PLAY))
        self.card(me + _call(got['get_Card']))
        self.finish()
        me, got = self.case('BattleResponsePlayOpen', 'get_PlayCardId')         # 双方手牌公开的对战
        cid = got['get_PlayCardId']
        c.add(r.start(OPP_PLAY), r.glue(r.str('/'), me + _call(cid) + r.text(cid)))
        self.finish()

    def fusion(self):
        r, c = self.r, self.c
        me, got = self.case('BattleResponseFusion', 'get_FusionCard', 'get_MaterialCards')
        c.add(r.start(OPP_LOSE))
        arr = me + _call(got['get_MaterialCards'])
        self.cards(arr + b'\x8e\x69', arr + b'\x06\x9a')
        c.add(r.write(), r.start(OPP_FUSED))
        self.card(me + _call(got['get_FusionCard']))
        self.finish()

    def turned(self):
        for name, fused in (('BattleResponseFusionTransform', b'\x17'), ('BattleResponseTransformHand', b'\x16')):
            r, c = self.r, self.c
            me, got = self.case(name, 'get_AfterCard')
            c.add(r.start(OPP_TURN), r.glue(fused + b'\x8c' + _T(r.i4) + b'\x6f' + _T(r.tostr), r.str(' ')))
            self.card(me + _call(got['get_AfterCard']))
            self.finish()

    def returned(self):
        me, got = self.case('BattleResponceReturnDeck', 'get_Targets')          # 游戏里就是这么拼的
        lm, tm, _t = _elem(self.r, got['get_Targets'])
        size, item = _need(lm, 'get_Count', 'get_Item')
        self.c.add(self.r.start(OPP_BACK))
        lst = me + _call(got['get_Targets'])
        self.cards(lst + _call(size), lst + b'\x06' + _call(item), _need(tm, 'get_UniqueId', 'get_CardId'))
        self.finish()

    def skills(self):
        """自己发动的技能的编号（PlayCardAlly CardDetail <编号> …）：数魔力增幅用（boost.py）。认不出就不写，不影响别的。"""
        r, c = self.r, self.c
        try:
            _me, got = r.of('BattleResponseSkillEffectPrev', 'get_SkillIds', 'get_IsAlly')
            size, item = _need(_members_of(self.a, spec=r.ret(got['get_SkillIds'])), 'get_Count', 'get_Item')
        except HotfixError:
            return
        me, got = self.case('BattleResponseSkillEffectPrev', mine=None)
        c.add(me + _call(got['get_IsAlly']))
        c.br(BRFALSE, 'end')
        lst = me + _call(got['get_SkillIds'])
        c.add(r.head(('PlayCard', 'Ally')) + r.str('CardDetail') + r.str(' ') + b'\x28' + _T(r.concat) + b'\x0b\x16\x0a')
        c.br(BR, 'skill?')
        c.mark('skill')
        c.add(r.glue(lst + b'\x06' + _call(item) + b'\x8c' + _T(r.i4) + b'\x6f' + _T(r.tostr), r.str(' ')), b'\x06\x17\x58\x0a')
        c.mark('skill?')
        c.add(b'\x06' + lst + _call(size))
        c.br(BLT, 'skill')
        self.finish()

    def build(self):
        self.skip_replay()
        for part in (self.skills, self.tokens, self.plays, self.fusion, self.turned, self.returned):
            part()
        self.c.mark('end')
        return self.c.done(), self.r.loc[0], self.r.exc


def _oppo_removed(a):
    """AddFrame 开头的代码：对手手上的牌被弃掉、消失。这个清单只有枚举器的引用，要借一张带它的局部变量表，
    里面没有字符串，所以在栈上拼，一张一行。返回 (代码, 局部变量表, Exception)。"""
    r, c = _Refs(a), _Code()
    me, got = r.of('BattleResponseRemoveCard', 'get_LocateType', 'get_Targets')
    lm, tm, t = _elem(r, got['get_Targets'])
    each, = _need(lm, 'GetEnumerator')
    ally, flood, why, cid = _need(tm, 'get_IsAlly', 'get_IsFlood', 'get_RemoveType', 'get_CardId')
    hit = _enum_locals(a, t)
    now, step = _need(_members_of(a, spec=hit[2]), 'get_Current', 'MoveNext')
    ref = b'\x12' + bytes([hit[1]])
    cur = ref + b'\x28' + _T(now)
    cat = b'\x28' + _T(r.concat)
    c.add(me)
    c.br(BRFALSE, 'end')
    c.add(me + _call(got['get_LocateType']))      # BattleLocateType：0 = 手牌
    c.br(BRTRUE, 'end')
    c.add(me + _call(got['get_Targets']) + _call(each) + b'\x13' + bytes([hit[1]]))
    c.br(BR, 'next')
    c.mark('one')
    for g in (ally, flood):                       # 自己的；手牌满了没加进去的
        c.add(cur + _call(g))
        c.br(BRTRUE, 'next')
    c.add(cur + _call(why) + bytes([0x16 + FOR_PUT]))
    c.br(BEQ, 'next')
    c.add(r.head() + r.str(OPP_LOSE) + r.str(' ') + cat
          + r.str('/') + cur + _call(cid) + r.text(cid) + cat + b'\x28' + _T(r.log))
    c.mark('next')
    c.add(ref + b'\x28' + _T(step))
    c.br(BRTRUE, 'one')
    c.mark('end')
    return c.done(), 0x11000000 | hit[0], r.exc


def _oppo_hand(a, r, players, hands):
    """记牌器写状态的那段后面接着写对手的手牌张数（局部变量 1 是字符串）。players：取出 root.Players 的代码。"""
    size = _generic_tok(a, 'IReadOnlyCollection`1', 'BattleHandCardMpo', 'get_Count')
    if not size:
        raise HotfixError('手牌的类型和预期不一样')
    c = _Code()
    lst = players + b'\x17\x9a' + _call(hands)
    c.add(lst)
    c.br(BRFALSE, 'end')
    c.add(r.start(OPP_HAND) + r.glue(lst + _call(size) + b'\x8c' + _T(r.i4) + b'\x6f' + _T(r.tostr), r.str(' ')) + r.write())
    c.mark('end')
    return c.done()


def _oppo_bodies(a, build=True):
    """[(MethodDef 行, 原 RVA, 新方法体或 None, 必须有)]。认不出代码就整个不加：少了其中一处，张数就会算错。
    build=False 只认位置和引用，已经打过补丁的代码也能用。"""
    out = []
    try:
        for tn, mn, make in (('BattleUIFacade', 'AddBattleLog', lambda: _Details(a).build()), ('UIDialogBattleLog', 'AddFrame', lambda: _oppo_removed(a))):
            hit = [(r, rva) for r, (nm, rva) in a.methods_of('Wizard2.View', tn).items() if nm == mn and rva and _method_sig(a, r)[:4] == b'\x20\x01\x01\x12']
            if len(hit) != 1:
                return []
            code, lsig, exc = make()
            out.append((*hit[0], _guarded(a, hit[0][1], code, exc, extra_lsig=lsig, stack=8) if build else None, True))
    except (HotfixError, TypeError, IndexError, struct.error):
        return []
    return out


# 别的子模块的名字放在最后导入，见 __init__.py 的说明
from .points import (HotfixError)  # noqa: E402
from .evo import (_us_tokens)  # noqa: E402
from .diag import (DIAG_LOGERROR_SIG, _any_method_tok)  # noqa: E402
from .tracker import (_generic_tok, _guarded, _heap_table, _local_sig_tok, _members_of, _method_sig, _sig_blob, _sig_locals)  # noqa: E402
