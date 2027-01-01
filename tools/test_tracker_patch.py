"""记牌器补丁（hotfix._tracker_bodies）离线自测：内存里打补丁 → 小模拟器执行新代码 → 和别的补丁叠加 → 还原逐字节一致。
用法：python tools/test_tracker_patch.py <View.bytes>（只读，不写游戏目录）"""
import os
import struct
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from svwb_skinswap import hotfix as h  # noqa: E402

bad = 0


def ck(ok, msg):
    global bad
    bad += not ok
    print('  ✓' if ok else '  ✗', msg)


def run(a, rva, args, fields, boom=False):
    """执行一个方法开头加进去的那段（try 块 + 落到原代码为止）。返回写出的日志；原代码从哪里开始也返回。"""
    m = h._parse_method_blob(a, rva)
    ins = {o: (b, k, t) for o, b, k, t in h._decode_il(m['code'])}
    order = sorted(ins)
    _f, to, tl, ho, hl, _t = m['eh'][0]
    st, loc, log, pc, peak, steps = [], {}, [], 0, 0, 0
    while pc < ho + hl:
        steps += 1
        assert steps < 9000, '死循环'
        b, k, t = ins[pc]
        nx = order[order.index(pc) + 1]
        op = b[0]
        try:
            if op in (2, 3, 4, 5):
                st.append(args[op - 2])
            elif op == 0x0E:
                st.append(args[b[1]])
            elif op == 0x12:
                st.append(loc[b[1]])
            elif op == 0x13:
                loc[b[1]] = st.pop()
            elif 6 <= op <= 9:
                st.append(loc[op - 6])
            elif 10 <= op <= 13:
                loc[op - 10] = st.pop()
            elif op in range(0x16, 0x1F):
                st.append(op - 0x16)
            elif op in (0x2C, 0x39):
                v = st.pop()
                nx = t if v is None or v is False or (isinstance(v, int) and v == 0) else nx
            elif op in (0x2B, 0x38):
                nx = t
            elif op == 0x3A:
                nx = t if st.pop() else nx
            elif op in (0x2E, 0x31, 0x32, 0x33, 0x3F):
                y, x = st.pop(), st.pop()
                nx = t if {0x2E: x == y, 0x31: x <= y, 0x33: x != y}.get(op, x < y) else nx
            elif op == 0x3B:                                        # beq：比的是不是同一个对象
                y, x = st.pop(), st.pop()
                nx = t if x is y else nx
            elif op == 0x9A:
                i, arr = st.pop(), st.pop()
                st.append(arr[i])
            elif op == 0x58:
                st.append(st.pop() + st.pop())
            elif op == 0x8E:
                x = st.pop()
                st.append(len(x['arr'] if isinstance(x, dict) else x))
            elif op == 0x75:                                        # isinst：编的对象用 _t 写明类型
                x, tok = st.pop(), struct.unpack_from('<I', b, 1)[0]
                nm = a.typeref(tok & 0xFFFFFF)[1] if tok >> 24 == 1 else a.types[(tok & 0xFFFFFF) - 1][1]
                st.append(x if isinstance(x, dict) and x.get('_t') == nm else None)
            elif op == 0x69 or op == 0x8C:
                pass
            elif op == 0xA3:
                i, arr = st.pop(), st.pop()
                st.append(arr['arr'][i])
            elif op == 0x72:
                st.append(a.user_string(struct.unpack_from('<I', b, 1)[0] & 0xFFFFFF))
            elif op == 0x7B:
                tok = struct.unpack_from('<I', b, 1)[0]
                o = st.pop()
                st.append(o[mr_name(a, tok)] if isinstance(o, dict) and tok >> 24 == 0x0A and 'Players' not in o else o['Players'] if isinstance(o, dict) and 'Players' in o else o[0] if tok >> 24 == 0x0A else fields.get(a.field(tok & 0xFFFFFF)[0]))
            elif op in (0x28, 0x6F):
                tok = struct.unpack_from('<I', b, 1)[0]
                nm = a.method(tok & 0xFFFFFF)[0] if tok >> 24 == 6 else mr_name(a, tok)
                assert nm != 'LogError', '报错级别的日志会触发网易崩溃组件生成错误报告，让游戏卡顿'
                if nm == 'Log':
                    log.append(st.pop())
                elif nm == 'Concat':
                    z, y, x = st.pop(), st.pop(), st.pop()
                    st.append(x + y + z)
                elif nm == 'ToString':
                    st.append(str(st.pop()))
                elif nm == 'GetEnumerator':
                    st.append([iter(st.pop()), None])
                elif nm == 'MoveNext':
                    e = st.pop()
                    e[1] = next(e[0], None)
                    st.append(e[1] is not None)
                elif nm == 'get_Current':
                    st.append(st.pop()[1])
                elif nm == 'get_Item':
                    i, lst = st.pop(), st.pop()
                    st.append(lst[i])
                elif nm == 'get_Count':
                    x = st.pop()
                    if x is None:
                        raise RuntimeError('空引用')
                    st.append(len(x))
                elif nm == 'HasHandCard':
                    u, ally, me = st.pop(), st.pop(), st.pop()
                    st.append(ally == 1 and u in me['mine'])
                elif nm.startswith('get_'):
                    if boom:
                        raise RuntimeError('读状态出错')
                    st.append(st.pop()[nm[4:]])
                elif nm == 'GetUrlFromDeck':
                    if boom:
                        raise RuntimeError('卡组转链接出错')
                    st.append('URL:' + st.pop()['deck'])
                else:
                    raise AssertionError('没想到的调用 ' + nm)
            elif op == 0xDE:
                st.clear()
                nx = t
            elif op == 0x26:
                st.pop()
            else:
                raise AssertionError(hex(op))
        except RuntimeError:
            assert to <= pc < to + tl, '异常不在保护范围里'
            st, nx = ['异常'], ho
        peak = max(peak, len(st))
        pc = nx
    assert pc == ho + hl and peak <= m['maxs'], (pc, ho + hl, peak)
    return log, m['code'][pc:]


def boost(a, a0, orig):
    """全明星双选的卡组、魔力增幅（hotfix/tracker.py 的 _tracker_all_star、hotfix/boost.py）。"""
    star = h._tracker_all_star(a, build=False)
    ck([a.method(r)[0] for r, _v, _b, _m in star] == ['SetViewData', 'SetViewData', 'UpdateDeck'], '全明星双选的三个界面认出来了')
    for r, rva, _b, _m in star:
        go = lambda d, **k: run(a, a.method(r)[1], (None, d), {}, **k)       # noqa: E731, B023
        lg, rest = go({'Deck': {'deck': '61.3.x'}})
        ck(lg == ['URL:61.3.x'] and rest == orig[r] and not go({'Deck': None})[0] and not go(None)[0] and not go({'Deck': {'deck': 'x'}}, boom=True)[0],
           f'{a.method(r)[0]}：有双选卡组写链接，没选、空引用、出错不影响')
    hit = h._boost_bodies(a, build=False)
    ck(len(hit) == 1 and not hit[0][3], '魔力增幅的代码认出来了')
    r = hit[0][0]
    me, t = {'mine': ['U3', 'U4']}, lambda *u: [{'UniqueId': x} for x in u]     # noqa: E731
    go = lambda who, n, **k: run(a, a.method(r)[1], (me, who, 0, n), {}, **k)      # noqa: E731
    lg, rest = go(t('U3', 'U4'), 2)
    ck(lg == ['PlayCardAlly Card 2 '] and go(t('U9', 'U4'), 1)[0] == ['PlayCardAlly Card 1 '], '增幅：不管几张手牌，一条明细写一次、写发动几次')
    ck(not go(t('U9'), 3)[0] and not go([], 1)[0] and not go(None, 1)[0], '对手的、没有牌被增幅、空引用不写')
    old, new = ([x[1] for x in h._decode_il(c)] for c in (orig[r], rest))
    plain = lambda ins: sorted(x for x in ins if x not in (b'\x0a', b'\x06', b'\x25'))        # noqa: E731
    ck(plain(old) == plain(new) and not any(x[:1] in b'\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x11\x13' for x in new) and new[-1] == b'\x2a', '原来的动画代码：指令一条不少，只是不用局部变量')
    try:
        h._boost_original(a0, {'code': orig[r][:-1] + b'\x00\x2a', 'eh': []})
        ck(False, '原代码变了就不改')
    except h.HotfixError:
        ck(True, '原代码变了就不改')


def result(a, orig):
    """战绩：输赢、卡组名（hotfix/result.py）。"""
    hit = {a.method(r)[0]: (r, a.method(r)[1]) for r, _v, _b, _m in h._result_bodies(a, build=False)}
    ck(set(hit) == {'.ctor', 'GetUrlFromDeck'}, '结算和卡组名的代码认出来了')
    r, rva = hit['.ctor']
    go = lambda d, last=0, **k: run(a, rva, (None, d, last, 0), {}, **k)        # noqa: E731
    end = {'BattleResult': 1, 'BattleType': 102}
    lg, rest = go(end)
    ck(lg == ['PlayCardAlly Battle 1 102 '] and rest == orig[r], '结算：写输赢和对战类型，原代码原样')
    rk = {'_t': 'RankBattleFinishData', 'BattleResult': 1, 'BattleType': 102,
          'RankMatchResult': {'ClassRating': {'before_rating': 1650, 'after_rating': 1668, 'after_grade': 2}}}
    ck(go(rk)[0] == ['PlayCardAlly Class 1650 1668 2 ', 'PlayCardAlly Battle 1 102 '], '天梯结算：带 CR 分和评级')
    ck(go({'_t': 'RankBattleFinishData', 'BattleResult': 2, 'BattleType': 102, 'RankMatchResult': {'ClassRating': None}})[0] == ['PlayCardAlly Battle 2 102 ']
       and go({'_t': 'RankBattleFinishData', 'BattleResult': 1, 'BattleType': 102, 'RankMatchResult': None})[0] == ['PlayCardAlly Battle 1 102 '], '没解锁 CR 或空引用时跳过 CR 行')
    ck(go(dict(end, BattleResult=2))[0] == ['PlayCardAlly Battle 2 102 '] and not go(end, last=1)[0] and not go(None)[0], '输了也写；从回放进来的、空引用不写')
    r, rva = hit['GetUrlFromDeck']
    lg, rest = run(a, rva, ({'DeckName': '测试 卡组'},), {})
    ck(lg == ['PlayCardAlly DeckList 测试 卡组 '] and rest == orig[r] and not run(a, rva, (None,), {})[0], '卡组链接前面写卡组名')


def oppo(a, orig):
    """对手这边的（hotfix/oppo.py）：编几条服务器明细，看写出的日志。返回 (明细 → 日志, 类型 → 编的对象)。"""
    at = {a.method(r)[0]: (r, a.method(r)[1]) for r, _v, _b, _m in h._oppo_bodies(a, build=False)}
    ck(set(at) == {'AddBattleLog', 'AddFrame'}, '对手这边的两处认出来了')
    if len(at) != 2:
        return None

    def go(what, ui='BattleUIFacade', **k):
        out = []
        for nm in ('AddBattleLog', 'AddFrame'):                  # 游戏里前一个最后会调用后一个
            r, rva = at[nm]
            lg, rest = run(a, rva, ({'_t': ui if nm == 'AddBattleLog' else 'UIDialogBattleLog'}, what), {}, **k)
            assert rest == orig[r], nm + ' 原代码变了'
            out += lg
        return out
    cd = lambda u, c: {'UniqueId': f'UniqueId({u})', 'CardId': f'CardId({c})'}     # noqa: E731
    mk = lambda t, **k: dict({'_t': 'BattleResponse' + t, 'IsAlly': 0}, **k)        # noqa: E731
    three = [cd(83, 90031110), cd(84, 90031110), cd(85, 90032110)]
    pairs = ' '.join(f"{x['UniqueId']}/{x['CardId']}" for x in three)
    tok = lambda **k: mk('HandToken', **{'Cards': three, 'AddNum': 2, 'IsOpen': 1, **k})       # noqa: E731
    ck([x.split() for x in go(tok())] == [f'PlayCardOppo Card 1 2 {pairs}'.split()], '加入手牌：种类、张数、没加进去的都写')
    ck(go(tok(IsOpen=0))[0].split() == ['PlayCardOppo', 'Card', '0', '2'], '没公开种类的只写张数，不写卡号')
    ck(not go(tok(IsAlly=1)) and not go(mk('SkillDamage')) and not go(None), '自己的、别的明细、空引用不写')
    ck(not go(tok(), ui='BattleReplayUIFacade') and not go(tok(), ui='BattleHistoryWatchUIFacade') and go(tok(), ui='BattleTutorialUIFacade'), '看回放时不写')
    ck(not go(tok(), boom=True), '出错吞掉')
    ck(go(mk('SkillEffectPrev', SkillIds=[101321101, 7], IsAlly=1)) == ['PlayCardAlly CardDetail 101321101 7 '] and not go(mk('SkillEffectPrev', SkillIds=[5])), '自己发动的技能写编号，对手的不写')
    ck(go(mk('PlayHide', Card=three[0]))[0].split() == ['PlayCardOppo', 'PlayCard', 'UniqueId(83)/CardId(90031110)'], '对手打出')
    ck(go(mk('PlayOpen', PlayCardId=90031110))[0].split() == ['PlayCardOppo', 'PlayCard', '/90031110'] and not go(mk('PlayOpen', PlayCardId=1, IsAlly=1)), '双方公开的对战里打出，只写对手的')
    got = [x.split() for x in go(mk('Fusion', FusionCard=cd(50, 10244110), MaterialCards=three[:2]))]
    ck(got == [['PlayCardOppo', 'DestroyCard', *pairs.split()[:2]], ['PlayCardOppo', 'CardDetail', 'UniqueId(50)/CardId(10244110)']] and not go(mk('Fusion', FusionCard=three[0], MaterialCards=[], IsAlly=1)), '融合：素材和主体')
    ck([go(mk(t, AfterCard=three[2]))[0].split()[1:] for t in ('FusionTransform', 'TransformHand')] == [['EvolveHandCard', n, 'UniqueId(85)/CardId(90032110)'] for n in '10'], '手上的牌变成别的')
    back = dict(mk('X', Targets=three[:1]), _t='BattleResponceReturnDeck')
    ck(go(back)[0].split() == ['PlayCardOppo', 'CardBack', pairs.split()[0]] and not go(dict(back, IsAlly=1)), '回牌库')
    gone = lambda c, **k: dict({'CardId': c, 'IsAlly': 0, 'IsFlood': 0, 'RemoveType': 4}, **k)       # noqa: E731
    rm = lambda *t, where=0: mk('RemoveCard', LocateType=where, Targets=list(t))      # noqa: E731
    ck([x.split() for x in go(rm(gone(90031110), gone(7, IsAlly=1), gone(8, IsFlood=1), gone(9, RemoveType=5), gone(90032110, RemoveType=2)))]
       == [['PlayCardOppo', 'DestroyCard', '/90031110'], ['PlayCardOppo', 'DestroyCard', '/90032110']], '弃掉、消失：自己的、爆掉的、为了打出拿走的不写')
    ck(not go(rm(gone(90031110), where=1)) and not go(rm(gone(90031110), where=2)) and not go(rm()), '场上、牌库里的牌消失不写')
    return go


def mr_name(a, tok):
    st, sz, _n, csz = a.mr
    q = st + ((tok & 0xFFFFFF) - 1) * sz + csz
    return a.string(struct.unpack_from('<H' if a.sidx == 2 else '<I', a.raw, q)[0])


def main(path):
    raw = open(path, 'rb').read()
    clean = h._evo_strip(raw) or raw                      # 可能已经打过别的补丁：先摘掉尾部记录
    plain = bytes(h._plain(clean))
    a0 = h._Asm(bytearray(plain))
    bodies = h._tracker_bodies(a0)
    print('改', len(bodies), '个方法：', [a0.method(r)[0] for r, _v, _b in bodies])
    new, ch = h._evo_apply_raw(plain, (), tracker=True)
    a = h._Asm(bytearray(new))
    info = h._evo_find_footer(a)
    ck(ch and h._tracker_in(a, info) and h._evo_state(a).get('tracker') is True, '打上了，状态认得出')
    ck(not h._evo_apply_raw(new, (), tracker=True)[1], '再打一次不重复改')
    decks, _u = h._tracker_decks(a)
    orig = {r: h._parse_method_blob(a0, rva)['code'] for r, rva, _b in bodies}
    for r, rva in decks:
        nm = a.method(r)[0]
        l1, rest = run(a, rva, (None, {'deck': '2.5.cdjE'}, 0), {})
        l2, _x = run(a, rva, (None, None, 0), {})
        l3, _x = run(a, rva, (None, {'deck': 'x'}, 0), {}, boom=True)
        ck(l1 == ['URL:2.5.cdjE'] and not l2 and not l3 and rest == orig[r], f'{nm}：有卡组写链接、没卡组不写、出错吞掉、原代码原样')
    # 2026-12-20 加的几处：广场赛的卡组、抽牌、回牌库、塞进牌库、从牌库上场
    more = {a.method(r)[0]: (r, a.method(r)[1]) for r, _v, _b, _m in reversed(h._tracker_extra(a, build=False))}      # 两处 .ctor 同名：留前面那个
    ck(set(more) == {'<UpdateDecks>b__0', 'UpdateDeckSlot', '.ctor', 'DrawCardOpen', 'DrawShakdow', 'PutCardFromDeck', 'ReturnDeck', 'PushDeckQueue', 'AddBattleLog', 'AddFrame', 'SetViewData', 'UpdateDeck', 'RunSpellBoost', 'GetUrlFromDeck'}, '后来加的都认出来了')
    oppo(a, orig)
    boost(a, a0, orig)
    result(a, orig)
    cd = lambda u, c: {'UniqueId': f'UniqueId({u})', 'CardId': f'CardId({c})'}     # noqa: E731
    two, dk = [cd(5, 10244110), cd(9, 10931311)], lambda i: {'deck': f'd{i}', 'DeckId': i}                  # noqa: E731

    def go(nm, *args, fields=None, **k):
        r_, rva_ = more[nm]
        lg_, rest_ = run(a, rva_, (None,) + args, fields or {}, **k)
        assert rest_ == orig[r_], nm + ' 原代码变了'
        return lg_
    pairs = ' UniqueId(5)/CardId(10244110) UniqueId(9)/CardId(10931311)'
    ck(go('DrawCardOpen', two, 1, 0, 1) == ['Card 1' + pairs] and go('DrawCardOpen', [], 0, 0, 1) == ['Card 0'] and not go('DrawCardOpen', None, 0, 0, 1)
       and not go('DrawCardOpen', two, 1, 0, 1, boom=True), '抽牌：进手牌 1 张、爆掉 1 张都写；空引用、出错不影响')
    ck(go('DrawShakdow', 1, two, 2, None, 0) == ['Card 2' + pairs] and not go('DrawShakdow', 0, two, 2, None, 0), '带特效的抽牌：只写自己的')
    ck(go('ReturnDeck', two, 1) == ['CardBack' + pairs] and not go('ReturnDeck', two, 0), '手牌回牌库：只写自己的')
    ck(go('PutCardFromDeck', two, 1, 0, 0, 0, 0, 0) == ['DeckSelect' + pairs] and not go('PutCardFromDeck', two, 0, 0, 0, 0, 0, 0), '从牌库上场：只写自己的')
    ck(go('PushDeckQueue', two, 1, 0, 0) == ['DeckList UniqueId(5)/CardId(10244110)', 'DeckList UniqueId(9)/CardId(10931311)']
       and not go('PushDeckQueue', two, 0, 0, 0) and not go('PushDeckQueue', None, 1, 0, 0) and not go('PushDeckQueue', [], 1, 0, 0), '塞进牌库：一张一行，只写自己的')
    pick = lambda d, i, **k: run(a, more['<UpdateDecks>b__0'][1], (None, d), {'selectedDeckId': i}, **k)       # noqa: E731
    ck(pick(dk(3), 3)[0] == ['URL:d3'] and not pick(dk(2), 3)[0] and not pick(None, 3)[0] and not pick(dk(3), 3, boom=True)[0]
       and pick(dk(3), 3)[1] == orig[more['<UpdateDecks>b__0'][0]], '广场赛报名页：只写登记的那副')
    ck(go('UpdateDeckSlot', 0, dk(1), 2) == ['URL:d1'] and not go('UpdateDeckSlot', 0, None, 2), '私人广场赛：写选好的卡组')
    prog = lambda ds: go('.ctor', *([0] * 7), ds, *([0] * 5))                  # noqa: E731
    ck([prog([dk(i) for i in range(n)]) for n in range(4)] == [[f'URL:d{i}' for i in range(n)] for n in range(4)] and not prog(None), '广场赛进度页：登记的 0～3 副都写')
    r, rva = h._tracker_apply_row(a)
    L = lambda *i: {'arr': [(x, 0) for x in i]}                              # noqa: E731
    ally = 'CardIdAndStyleIdsAlly'
    t = lambda old, new_, me: run(a, rva, (None, new_, me), {ally: old})      # noqa: E731
    ck(t(None, L(), 1)[0] == ['PlayCard'], '新的一局：写一行空清单')
    ck(t(L(), L(10124110), 1)[0] == ['PlayCard, CardId = 10124110'], '打第一张')
    ck(t(L(10124110), L(10124110, 10244110), 1)[0] == ['PlayCard, CardId = 10124110, CardId = 10244110'], '打第二张：整份清单')
    ck(not t(L(1), L(2), 1)[0] and not t(None, None, 1)[0], '张数没变、空引用：不写')
    ck(not t(None, L(10124110), 0)[0], '对手打的牌不写')
    ck(t(L(), L(*range(90)), 1)[0][0].count('CardId') == 90, '90 张也正常')
    ck(t(None, L(), 1)[1] == orig[r], '后面的原代码原样')
    r, rva = h._tracker_state_row(a)
    card = lambda u, c, n=None: {'UniqueId': f'UniqueId({u})', 'CardId': f'CardId({c})', 'HasSpellBoost': n is not None, 'SpellBoostCount': n or 0}   # noqa: E731
    me = {'DeckCount': 36, 'Turn': 1, 'IsFirstSide': 1, 'IsEndMulligan': 0, 'HandCards': [card(3, 10931311), card(7, 10244110)],
          'FieldCards': [card(81, 90021110)]}
    oppo_ = dict(me, DeckCount=99, HandCards=[card(50, 1)])
    root = lambda **k: {'Players': [dict(me, **k), oppo_]}                      # noqa: E731
    lg, rest = run(a, rva, (None, root()), {})
    ck(run(a, rva, (None, {'Players': [me, dict(oppo_, HandCards=None)]}), {})[0] == lg[:1], '对手的手牌读不出来：自己的照写')
    ck(lg == ['Hand 36 1 1 0 UniqueId(3)/CardId(10931311) UniqueId(7)/CardId(10244110) Field UniqueId(81)/CardId(90021110)', 'PlayCardOppo Hand 1 '], '状态行：自己的写全，对手的只写手牌张数')
    ck(rest == orig[r], '状态行后面的原代码原样')
    got = run(a, rva, (None, root(HandCards=[card(3, 10931311, 0), card(7, 10244110), card(8, 10131320, 12)])), {})[0]
    ck(got[1:] == ['PlayCardAlly Hand UniqueId(3)/CardId(10931311)/0 UniqueId(8)/CardId(10131320)/12 ', 'PlayCardOppo Hand 1 '], '手上能被增幅的牌各写次数，别的牌不写')
    same = root()
    ck(not run(a, rva, (None, same), {'_players': same['Players']})[0], '同一份状态连着刷新：只写一次')
    ck(len(run(a, rva, (None, root()), {'_players': same['Players']})[0]) == 2, '换了一份新状态：照常写')
    ck(run(a, rva, (None, root(HandCards=[], FieldCards=[])), {})[0][0] == 'Hand 36 1 1 0 Field', '空手牌、空场')
    ck(run(a, rva, (None, root(HandCards=None, FieldCards=None)), {})[0][0] == 'Hand 36 1 1 0 Field' and not run(a, rva, (None, None), {})[0]
       and not run(a, rva, (None, {'Players': None}), {})[0] and not run(a, rva, (None, root()), {}, boom=True)[0], '空引用、出错都不影响')
    ck(len(run(a, rva, (None, root(HandCards=[card(i, 10244110) for i in range(9)], FieldCards=[card(i, 1) for i in range(5)])), {})[0][0].split()) == 20, '满手满场')
    m0, m1 = h._parse_method_blob(a0, dict((x[0], x[1]) for x in bodies)[r]), h._parse_method_blob(a, rva)
    ck(h._sig_blob(a, 0x11, m0['lsig'] & 0xFFFFFF) == b'\x07\x01\x08' and h._sig_blob(a, 0x11, m1['lsig'] & 0xFFFFFF) == b'\x07\x02\x08\x0e', '局部变量表只是多了一个字符串')
    back, ch = h._evo_unpatch_raw(new)
    ck(ch and back == plain, '还原后逐字节一致')
    # 旧补丁（v2.6.4 首发，用 LogError）：认得出要重新装，重新装后是新的，还原一致
    real = h._Asm.memberref_toks
    h._Asm.memberref_toks = lambda self, ns, t, n, sig=None: real(self, ns, t, 'LogError' if (t, n) == ('Debug', 'Log') else n, sig)
    try:
        old, _c = h._evo_apply_raw(plain, (), tracker=True)
    finally:
        h._Asm.memberref_toks = real
    so = h._evo_state(h._Asm(bytearray(old)))
    ck(old != new and so.get('tracker') is False and so.get('tracker_old') and not h._evo_state(a).get('tracker_old'), '旧补丁认得出来（会提示重新替换一次）')
    # v2.6.5～2.6.7 的补丁（没有 2026-12-20 加的几处）：照常能用，提示重新替换，重新装后是新的
    # 2026-12-21 hotfix 拆成子包后，用到这两个名字的代码在子模块里：包和子模块一起换
    fam = [h] + [m for k, m in list(sys.modules.items()) if k.startswith(h.__name__ + '.') and m]
    keep = [(m, k, vars(m)[k]) for m in fam for k in ('TRK_DECKS', '_tracker_extra') if k in vars(m)]
    for m, k, v in keep:
        setattr(m, k, v[:5] if k == 'TRK_DECKS' else (lambda a, build=True: []))
    try:
        v267, _c = h._evo_apply_raw(plain, (), tracker=True)
    finally:
        for m, k, v in keep:
            setattr(m, k, v)
    sp = h._evo_state(h._Asm(bytearray(v267)))
    up, ch = h._evo_apply_raw(v267, (), tracker=True)
    ck(sp['tracker'] and sp['tracker_part'] and not sp['tracker_old'] and ch and up == new and h._evo_unpatch_raw(v267)[0] == plain
       and not h._evo_state(a)['tracker_part'], '2.6.7 的补丁还能用、认得出要更新，能直接换新、能还原')
    keep = [(m, vars(m)['_oppo_bodies']) for m in fam if '_oppo_bodies' in vars(m)]
    for m, _v in keep:
        m._oppo_bodies = lambda a, build=True: []
    try:
        v282, _c = h._evo_apply_raw(plain, (), tracker=True)
    finally:
        for m, v in keep:
            m._oppo_bodies = v
    sp = h._evo_state(h._Asm(bytearray(v282)))
    ck(sp['tracker'] and sp['tracker_part'] and h._evo_apply_raw(v282, (), tracker=True)[0] == new, '2.8.2 的补丁（没有对手的）认得出要更新，能直接换新')
    keep = [(m, k, vars(m)[k]) for m in fam for k in ('_tracker_all_star', '_boost_bodies') if k in vars(m)]
    for m, k, _v in keep:
        setattr(m, k, lambda a, build=True: [])
    try:
        v283, _c = h._evo_apply_raw(plain, (), tracker=True)
    finally:
        for m, k, v in keep:
            setattr(m, k, v)
    sp = h._evo_state(h._Asm(bytearray(v283)))
    ck(sp['tracker'] and sp['tracker_part'] and h._evo_apply_raw(v283, (), tracker=True)[0] == new, '2.8.3 的补丁（没有增幅、全明星双选）认得出要更新，能直接换新')
    keep = [(m, vars(m)['_result_bodies']) for m in fam if '_result_bodies' in vars(m)]
    for m, _v in keep:
        m._result_bodies = lambda a, build=True: []
    try:
        v286, _c = h._evo_apply_raw(plain, (), tracker=True)
    finally:
        for m, v in keep:
            m._result_bodies = v
    sp = h._evo_state(h._Asm(bytearray(v286)))
    ck(sp['tracker'] and sp['tracker_part'] and h._evo_apply_raw(v286, (), tracker=True)[0] == new, '2.8.6 的补丁（没有输赢）认得出要更新，能直接换新')
    keep = [(m, vars(m)['_cr_body']) for m in fam if '_cr_body' in vars(m)]
    for m, _v in keep:
        m._cr_body = lambda *a, **k: b''
    try:
        v287, _c = h._evo_apply_raw(plain, (), tracker=True)
    finally:
        for m, v in keep:
            m._cr_body = v
    sp = h._evo_state(h._Asm(bytearray(v287)))
    ck(sp['tracker'] and sp['tracker_part'] and h._evo_apply_raw(v287, (), tracker=True)[0] == new, '2.8.7 的补丁（没有 CR 分）认得出要更新，能直接换新')
    both, _c = h._evo_apply_raw(plain, (1406,), tracker=True)
    h._Asm.memberref_toks = lambda self, ns, t, n, sig=None: real(self, ns, t, 'LogError' if (t, n) == ('Debug', 'Log') else n, sig)
    try:
        oldb, _c = h._evo_apply_raw(plain, (1406,), tracker=True)
    finally:
        h._Asm.memberref_toks = real
    gone, ch = h._evo_apply_raw(oldb, (1406,))
    sg = h._evo_state(h._Asm(bytearray(gone)))
    ck(ch and not sg['tracker'] and not sg['tracker_old'] and sg['evo_ids'] == [1406] and oldb != both, '已经关掉记牌器、旧补丁还在：也会去掉，别的补丁留着')
    up, ch = h._evo_apply_raw(old, (), tracker=True)
    ck(ch and up == new and h._evo_unpatch_raw(old)[0] == plain, '旧补丁能直接换成新的，也能还原干净')
    mix, _c = h._evo_apply_raw(plain, (1406,), diag=True, zevo=True, vsown=(1203,), tracker=True)
    am = h._Asm(bytearray(mix))
    s = h._evo_state(am)
    ck(s['evo'] == 'patched' and s['diag'] and s['zevo'] and s['tracker'] and s['vsown'] == [1203], '和诊断、进化后立绘等补丁叠加')
    off, _c = h._evo_apply_raw(mix, (1406,), diag=True, zevo=True, vsown=(1203,))
    ck(not h._evo_state(h._Asm(bytearray(off)))['tracker'] and h._evo_unpatch_raw(off)[0] == plain, '单独关掉记牌器，别的补丁还在，再还原一致')
    print('问题', bad, '个')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
