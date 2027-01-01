"""记牌逻辑自测（svwb_skinswap/cardtracker.py）：用编的日志走一遍各种情况。python tools/test_cardtracker.py"""
import os
import random
import sys
import tempfile
from collections import Counter
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from svwb_skinswap.cardtracker import Live  # noqa: E402
from svwb_skinswap.server_tracker import TrackerMixin  # noqa: E402

bad = 0


def ck(ok, msg):
    global bad
    bad += not ok
    print('  ✓' if ok else '  ✗', msg)


H = {f'c{i:03d}': 10000010 + i * 10 for i in range(200)}
hash_of = {v: k for k, v in H.items()}
base = lambda c: c // 10 * 10                                                 # noqa: E731
new = lambda: Live(H.get, base)                                               # noqa: E731
url = lambda cards, cls=3: 'https://x/index.phpchs/deck/detail/?hash=1.%d.%s\n  UnityEngine.Logger:Log()\n' % (cls, '.'.join(hash_of[c] for c in cards))  # noqa: E731


def st(count, turn, end, hand, field=(), first=1):
    f = lambda d: ''.join(f' BattleCardUniqueId({u})/CardId({c})' for u, c in d)  # noqa: E731
    return f'Hand {count} {turn} {first} {end}{f(hand)} Field{f(field)}\n\nUnityEngine.Debug:LogError(Object)\n'


play = lambda *c: 'PlayCard' + ''.join(f', CardId = {x}' for x in c) + '\n'      # noqa: E731
A, B, C, D = 10000010, 10000020, 10000030, 10000040
deck = [A] * 3 + [B] * 3 + [C] * 3 + [D] * 1

L = new()
L.feed(url(deck))
ck(L.deck['cards'] == Counter(deck) and L.deck['cls'] == 3 and L.deck['url'].endswith('hash=' + L.deck['code']) and 'shadowverse-wb.com' in L.deck['url'], '读卡组')
L.feed(st(6, 0, 0, [(1, A), (4, B), (7, C), (9, C)]) + play())
b = L.battle
ck(b.remaining() == Counter({A: 2, B: 2, C: 1, D: 1}) and b.exact(), '起手 4 张')
L.feed(st(6, 0, 1, [(1, A), (2, A + 1), (10, D), (9, C)]))
ck(b is L.battle and b.remaining() == Counter({A: 1, B: 3, C: 2}) and b.exact(), '换牌：换掉的回牌库，新来的扣掉，闪卡算同一张')
L.feed(st(5, 1, 1, [(1, A), (2, A + 1), (10, D), (9, C), (5, B)]))
ck(b.remaining() == Counter({A: 1, B: 2, C: 2}) and b.exact(), '第 1 回合抽牌')
L.feed(st(5, 1, 1, [(2, A), (10, D), (9, C), (5, B), (41, B)], [(1, A), (42, 90021110)]) + play(A))
ck(b.remaining() == Counter({A: 1, B: 2, C: 2}) and b.exact(), '效果生成的同名牌、衍生牌不扣')
L.feed(st(4, 2, 1, [(2, A), (10, D), (9, C), (5, B), (41, B), (43, C), (6, C)], [(1, A)]))
ck(b.remaining() == Counter({A: 1, B: 2, C: 1}) and b.exact() and 6 in b.out and 43 not in b.out, '同时抽 1 张、生成 1 张同名牌')
L.feed(st(3, 2, 1, [(2, A), (10, D), (9, C), (5, B), (41, B), (43, C), (6, C)], [(1, A), (4, B)]))
ck(b.remaining() == Counter({A: 1, B: 1, C: 1}) and b.exact(), '从牌库直接上场')
L.feed(st(2, 2, 1, [(2, A), (10, D), (9, C), (5, B), (41, B), (43, C), (6, C)], [(1, A), (4, B)]))
ck(b.unseen == 1 and b.exact() and sum(b.remaining().values()) == 3, '牌库少一张但没看到是哪张')
L.feed(st(3, 3, 1, [(2, A), (9, C), (5, B), (41, B), (43, C), (6, C)], [(1, A), (4, B)]))
ck(b.remaining()[D] == 1 and b.exact(), '手牌洗回牌库')
L.feed(play(A, D))
ck(b.plays == [A, D], '出牌顺序')
L.feed(play() + st(6, 0, 0, [(1, B), (4, B), (7, C), (9, C)]))
ck(L.battle is not b and L.battle.deck == Counter(deck) and L.battle.remaining() == Counter({A: 3, B: 1, C: 1, D: 1}), '再来一局，沿用卡组')
b = L.battle
L.feed(url([A] * 3 + [B] * 2, 5))
ck(L.battle is b and L.new_deck and L.deck['cls'] == 5, '回到选卡组界面：先显示新卡组')
L.feed(st(1, 0, 0, [(1, B), (4, B), (7, A), (9, A)]))
ck(L.battle.deck == Counter({A: 3, B: 2}) and L.battle.exact(), '换了卡组再开一局')

L = new()
L.feed(url(deck) + st(4, 5, 1, [(1, A), (4, B)], [(7, C)]) + play(A, B, 90021110, C))
ck(L.battle.remaining() == Counter({A: 1, B: 1, C: 1, D: 1}) and L.battle.exact(), '打到一半才开始记：用出牌清单补')
L = new()
L.feed(st(36, 1, 1, [(1, A)]) + play(A))
ck(not L.battle.deck and not L.battle.exact() and L.battle.count == 36 and L.battle.plays == [A], '没读到卡组：只有张数和出牌')
L = new()
L.feed('PlayCardSomething\nHand me that\nHand 1 2\nhttp://a/deck/detail/?hash=zz\n' + play(A))
ck(L.battle.plays == [A] and L.deck is None, '别的日志不会误认')

# 随机对局：真的洗一副牌，按编号抽、生成、洗回，和真实牌库比
rnd = random.Random(7)
wrong = 0
for _g in range(300):
    cards = [c for c in rnd.sample(sorted(H.values()), 14) for _i in range(3)][:40]
    uid = list(range(1, 41))
    rnd.shuffle(uid)
    lib = list(zip(uid, cards))
    rnd.shuffle(lib)
    L = new()
    hand, nid = [lib.pop() for _ in range(4)], 90
    txt = url(cards) + st(len(lib), 0, 0, hand) + play()
    swap = [hand.pop() for _ in range(rnd.randint(0, 4))]
    fresh = [lib.pop() for _ in swap]
    lib += swap
    rnd.shuffle(lib)
    hand += fresh
    txt += st(len(lib), 0, 1, hand)
    played = []
    for turn in range(1, 11):
        hand.append(lib.pop())
        txt += st(len(lib), turn, 1, hand)
        for _k in range(rnd.randint(0, 2)):
            if hand:
                c = hand.pop(rnd.randrange(len(hand)))
                played.append(c[1])
                txt += st(len(lib), turn, 1, hand) + play(*played)
            if rnd.random() < .4:
                hand.append((nid, rnd.choice(cards)))            # 生成一张，可能和卡组里的同名
                nid += 1
            if rnd.random() < .3 and lib:
                hand.append(lib.pop())
            txt += st(len(lib), turn, 1, hand)
    L.feed(txt)
    wrong += L.battle.remaining() != Counter(c for _u, c in lib) or not L.battle.exact()
ck(not wrong, f'随机 300 局和真实牌库一致（错 {wrong} 局）')

# ---------------------------------------------------------------- 2026-12-20 洗回牌库、爆牌、广场赛
ev = lambda kind, cs, n=None: kind + ('' if n is None else f' {n}') + ''.join(f' BattleCardUniqueId({u})/CardId({c})' for u, c in cs) + '\n'   # noqa: E731
big = [c for c in sorted(H.values())[:14] for _i in range(3)][:40]
nine = [(u, big[u - 3]) for u in range(3, 12)]


def opened(events=True, late=False):
    """40 张的卡组，手上 9 张、牌库 31 张，第 5 回合。late：状态行写在明细前面。"""
    L = new()
    L.feed(url(big) + st(36, 0, 0, nine[:4]) + play() + st(36, 0, 1, nine[:4]))
    two = [ev('Card', nine[4:], 5) if events else '', st(31, 5, 1, nine)]
    L.feed(''.join(two[::-1] if late else two))
    return L


L = opened()
L.feed(ev('Card', [(20, big[17])], 0) + st(30, 6, 1, nine))
ck(L.battle.remaining()[big[17]] == 2 and L.battle.unseen == 0 and L.battle.exact(), '手牌满了爆掉的牌：从牌库里扣掉')
L = opened()
L.feed(st(31, 5, 1, nine, [(90, 90051120)]))
L.feed(ev('Card', [(20, big[17])], 1) + st(31, 5, 1, nine) + st(30, 6, 1, nine + [(20, big[17])]))
ck(90051120 not in L.battle.remaining() and not L.battle.extra and L.battle.unseen == 0 and L.battle.added == 0 and L.battle.exact(),
   '抽牌明细先到、中间状态行蝙蝠离场：不会把蝙蝠误算进牌库')
L = opened()
L.feed(st(31, 5, 1, nine, [(90, 90051120)]))
L.feed(ev('Card', [(20, big[17])], 0) + st(31, 5, 1, nine) + st(30, 6, 1, nine))
ck(90051120 not in L.battle.remaining() and not L.battle.extra and L.battle.unseen == 0 and L.battle.added == 0 and L.battle.exact(),
   '爆牌明细先到、中间状态行张数未变：不会产生虚假 added/unseen')
L = opened(late=True)
L.feed(st(30, 6, 1, nine))
was = L.battle.unseen
L.feed(ev('Card', [(20, big[17])], 0))
ck(was == 1 and L.battle.remaining()[big[17]] == 2 and L.battle.unseen == 0 and L.battle.exact(), '状态先到、明细后到：先记没看到，明细来了改过来')
for order in ('明细先到', '状态先到'):
    L = opened()
    got, rest = [(30, big[27]), (31, big[28]), (32, big[29])], nine[:6]
    text = [ev('CardBack', nine[6:]) + ev('Card', got, 3), st(31, 6, 1, rest + got)]
    L.feed(''.join(text if order == '明细先到' else text[::-1]))
    want = Counter(big) - Counter(c for _u, c in rest + got)
    ck(L.battle.remaining() == want and L.battle.exact(), f'洗回 3 张又抽 3 张、张数没变（{order}）')
L = opened(False)
L.feed(st(31, 6, 1, rest + got))
ck(L.battle.remaining() == want and L.battle.exact(), '没有明细（老补丁、国际服）但编号有规律：也分得出来')
L = opened()
L.feed(ev('DeckList', [(90, 90021110)]) + st(32, 6, 1, nine))
ck(L.battle.remaining()[90021110] == 1 and L.battle.exact(), '效果塞进牌库的牌：列出来')
L.feed(ev('Card', [(90, 90021110)], 0) + st(31, 7, 1, nine))
ck(90021110 not in L.battle.remaining() and L.battle.exact(), '塞进去的牌又抽到：扣掉')
L = opened()
L.feed(st(31, 6, 1, nine[:8], [nine[8]]) + play(nine[8][1]) + st(32, 6, 1, nine[:8]))
ck(L.battle.remaining()[nine[8][1]] == Counter(big)[nine[8][1]] - sum(c == nine[8][1] for _u, c in nine[:8]) and L.battle.exact(), '场上的牌回牌库（没有明细）')

# 随机对局：和真的牌库一张张对
errs = {}
for mode in ('明细先到', '状态先到', '没有明细、编号有规律', '没有明细、编号没规律'):
    rnd, wrong, off, steps = random.Random(11), 0, 0, 0
    for _g in range(120):
        cards = [c for c in rnd.sample(sorted(H.values()), 14) for _i in range(3)][:40]
        uid = list(range(3, 43))
        if mode.endswith('没规律'):
            rnd.shuffle(uid)
        lib = list(zip(uid, cards))
        rnd.shuffle(lib)
        L, nid, played, field = new(), 83, [], []
        hand = [lib.pop() for _ in range(4)]
        L.feed(url(cards) + st(len(lib), 0, 0, hand) + play() + st(len(lib), 0, 1, hand))
        for turn in range(1, 13):
            for step in range(rnd.randint(1, 4)):
                mx, kind = '', 'draw' if not step else rnd.choice(['play', 'play', 'gen', 'back', 'redraw', 'push', 'summon', 'bounce', 'draw'])
                pl = ''
                if kind in ('back', 'redraw') and hand:
                    k = rnd.sample(hand, min(len(hand), rnd.randint(1, 3)))
                    hand = [c for c in hand if c not in k]
                    lib += k
                    rnd.shuffle(lib)
                    mx += ev('CardBack', k)
                if kind in ('draw', 'redraw') and lib:
                    k = [lib.pop() for _ in range(min(len(lib), 1 if kind == 'draw' else 3))]
                    room = 9 - len(hand)
                    mx += ev('Card', k, min(room, len(k)))
                    hand += k[:room]
                if kind == 'play' and hand:
                    c = hand.pop(rnd.randrange(len(hand)))
                    played.append(c[1])
                    pl = play(*played)
                    if len(field) < 5 and rnd.random() < .6:
                        field.append(c)
                    elif field:
                        field.pop(0)
                if kind == 'gen' and len(hand) < 9:
                    hand.append((nid, rnd.choice(cards)))
                    nid += 1
                if kind == 'push':
                    lib.insert(rnd.randrange(len(lib) + 1), (nid, 90021110))
                    mx += ev('DeckList', [lib[[u for u, _c in lib].index(nid)]])
                    nid += 1
                if kind == 'summon' and lib and len(field) < 5:
                    field.append(lib.pop())
                    mx += ev('DeckSelect', field[-1:])
                if kind == 'bounce' and field:
                    lib.insert(rnd.randrange(len(lib) + 1), field.pop())
                now = st(len(lib), turn, 1, hand, field)
                L.feed({'明细先到': mx + now + pl, '状态先到': now + mx + pl}.get(mode, now + pl))
                steps += 1
                wrong += L.battle.remaining() != Counter(c for _u, c in lib)
                off += not L.battle.exact()
    errs[mode] = wrong / steps
    print(f'    {mode}：{steps} 步，牌库列表有出入 {wrong} 步（{errs[mode]:.1%}），张数对不上 {off} 步')
ck(errs['明细先到'] == 0 and errs['状态先到'] == 0, '有明细时随机 120 局 ×2 和真实牌库一张不差')

# 广场赛：登记了两副，日志里最后写的不一定是这局用的
d1, d2 = big, [c for c in sorted(H.values())[30:44] for _i in range(3)][:40]
L = new()
L.feed(url(d1, 3) + url(d2, 5) + st(36, 0, 0, nine[:4]) + play() + st(36, 0, 1, nine[:4]))
ck(L.deck['cls'] == 3 and L.battle.deck == Counter(d1) and L.battle.exact(), '广场赛登记两副：起手的牌认出是哪副')
L.feed(ev('Card', [(20, big[17])], 1) + st(35, 1, 1, nine[:4] + [(20, big[17])]))
h2 = [(3, d2[0]), (4, d2[1]), (10, d2[7]), (12, d2[9])]
L.feed(st(36, 0, 0, h2) + play())
ck(L.deck['cls'] == 5 and L.battle.deck == Counter(d2) and L.battle.exact(), '下一局换了另一副、没有再写卡组：也认得出')
L.feed(st(36, 0, 1, h2) + st(36, 0, 0, [(3, H['c150']), (4, H['c151']), (9, H['c152']), (10, H['c153'])]) + play())
ck(L.deck is None and not L.battle.deck and L.battle.count == 36, '没见过的卡组：当没读到，不拿上一局的来算')
L.feed(st(36, 0, 1, [(3, H['c150'])]) + st(36, 0, 0, nine[:4]) + play())
ck(L.deck['cls'] == 3, '再下一局又是见过的：认回来')
d3 = d1[:-1] + [H['c150']]
L = new()
L.feed(url(d1, 3) + url(d3, 6) + st(36, 0, 0, nine[:4]) + play() + st(36, 0, 1, nine[:4]))
L.feed(ev('Card', [(42, d1[-1])], 1) + st(35, 1, 1, nine[:4] + [(42, d1[-1])]))
ck(L.deck['cls'] == 3 and L.battle.exact(), '两副只差一张：抽到那张时改过来')

# ---------------------------------------------------------------- 2026-12-29 对手手里的衍生牌（格式见 hotfix/oppo.py）
def op(kind, *nums, cards=()):
    return f'PlayCardOppo {kind} ' + ''.join(f'{n} ' for n in nums) + ''.join(f'BattleCardUnique({u})/Card({c}) ' for u, c in cards) + '\n\nUnityEngine.Debug:Log(Object)\n'


S1, S2, F1 = 90031110, 90032110, 90011110                  # 两种衍生法术、一种衍生随从
start = url(big) + st(36, 0, 0, nine[:4]) + play() + st(36, 0, 1, nine[:4]) + op('Hand', 4)
seen = lambda L: {c: (n, sure) for c, n, sure in L.battle.oppo.view()[0]}      # noqa: E731


def oppo(*lines):
    L = new()
    L.feed(start + ''.join(lines))
    return L


for ids, u in (('编号公开', lambda x: x), ('编号没公开', lambda x: 0)):
    add = lambda n, *cs, u=u: op('Card', 1, n, cards=[(u(83 + i), c) for i, c in enumerate(cs)])      # noqa: E731
    L = oppo(add(3, S1, S1, S2), op('Hand', 6))
    ck(seen(L) == {S1: (2, True), S2: (1, True)}, f'对手（{ids}）：一次加入三张，两种分开数')
    L.feed(op('PlayCard', cards=[(u(84), S1 + 1)]) + op('Hand', 5))
    ck(seen(L) == {S1: (1, True), S2: (1, True)}, f'对手（{ids}）：打出一张减一张，闪卡算同一种')
    L.feed(op('DestroyCard', cards=[(u(85), S2)]) + op('Hand', 4))
    ck(seen(L) == {S1: (1, True)}, f'对手（{ids}）：弃掉的也减，归零后不再列出')
    L.feed(op('PlayCard', cards=[(u(83), S1)]) + op('Hand', 3))
    ck(not seen(L) and L.battle.oppo.view()[1] == 0, f'对手（{ids}）：用完了什么都不显示')
    L = oppo(op('Hand', 8), add(1, S1, S1, S2), op('Hand', 9))
    ck(seen(L) == {S1: (1, True)}, f'对手（{ids}）：手牌满了没加进去的不算')
    L = oppo(op('Hand', 9), add(0, S1), op('Hand', 9))
    ck(not seen(L), f'对手（{ids}）：手牌已经满了，一张都没加进去')
    L = oppo(add(3, S1, S1, S2), op('Hand', 0))
    ck(not seen(L), f'对手（{ids}）：空手时全部清掉')
    L = oppo(add(2, S1, S1), op('Hand', 6), play() + st(36, 0, 0, nine[:4]))
    ck(not seen(L) and L.battle.oppo.hand is None, f'对手（{ids}）：新的一局清零')
    L = oppo(add(2, S1, S1), op('Hand', 6), url(big))
    L.feed(st(36, 0, 0, nine[:4]) + op('Hand', 4))
    ck(not seen(L), f'对手（{ids}）：重新选了卡组再开一局也清零')
L = oppo(op('Card', 1, 2, cards=[(83, S1), (84, S1)]), op('Hand', 6), op('DestroyCard', cards=[(0, 0)]), op('Hand', 5))
ck(seen(L) == {S1: (2, False)}, '对手弃了一张没公开的：张数不变，标成不确定')
L.feed(op('PlayCard', cards=[(83, S1)]) + op('PlayCard', cards=[(84, S1)]))
ck(not seen(L), '不确定的打完了也不再显示')
L = oppo(op('Card', 0, 2), op('Hand', 6))
ck(not seen(L) and L.battle.oppo.view()[1] == 2, '没公开种类的：只记张数，不猜是什么')
L.feed(op('PlayCard', cards=[(0, S1)]) + op('Hand', 5))
ck(L.battle.oppo.view()[1] == 1, '打出来才知道是没公开的那张：没公开的减一张')
L = oppo(op('Card', 1, 2, cards=[(0, S1), (0, S1)]), op('Card', 0, 1), op('Hand', 7), op('PlayCard', cards=[(0, S1)]), op('Hand', 6))
ck(seen(L) == {S1: (1, False)}, '分不清打的是哪一张同名牌：标成不确定')
L = oppo(op('Card', 1, 2, cards=[(83, A), (84, A)]), op('Hand', 6), op('PlayCard', cards=[(83, A)]), op('PlayCard', cards=[(50, A)]), op('Hand', 4))
ck(seen(L) == {A: (1, True)}, '编号可信时，打出自己抽上来的同名牌不减')
L = oppo(op('Card', 1, 3, cards=[(0, S1), (0, S2), (0, S2)]), op('Hand', 2))
ck(seen(L) == {S1: (1, False), S2: (2, False)}, '比手牌还多：漏看了，标成不确定')
L = oppo(op('Card', 1, 2, cards=[(83, S1), (84, F1)]), op('DestroyCard', cards=[(83, S1)]), op('CardDetail', cards=[(60, B)]), op('EvolveHandCard', 1, cards=[(60, S2)]), op('Hand', 5))
ck(seen(L) == {F1: (1, True), S2: (1, True)}, '当融合素材用掉的减掉，融合出来的加上，别的不受影响')
L.feed(op('EvolveHandCard', 0, cards=[(84, S1)]))
ck(seen(L)[S1] == (1, True) and not seen(L)[F1][1], '手上的牌变成别的、不知道原来是哪张：原来那几种标成不确定')
L = oppo(op('Card', 1, 2, cards=[(0, S1), (0, S1)]), op('CardBack', cards=[(0, S1)]), op('Hand', 5))
ck(seen(L) == {S1: (1, False)}, '回牌库的减掉；以后可能再抽上来，标成不确定')
L = oppo('PlayCardOppo Card 1\nPlayCardOppo PlayCard\nPlayCardOppo Hand\nPlayCardOppo What 1 a/b\n', op('Card', 1, 1, cards=[(83, S1)]))
ck(seen(L) == {S1: (1, True)} and not L.battle.plays, '残缺的行不要，也不会当成自己的出牌')
L = new()
L.feed(st(30, 5, 1, nine[:4]) + play() + op('Card', 1, 1, cards=[(83, S1)]))
ck(L.battle.late and seen(L) == {S1: (1, True)}, '中途才开始记：标出来，之后加进去的照数')
L = new()
L.feed(url(d1, 3) + url(d2, 5) + st(36, 0, 0, nine[:4]) + play() + op('Card', 1, 2, cards=[(83, S1), (84, S1)]) + st(36, 0, 1, nine[:4]))
ck(L.deck['cls'] == 3 and seen(L) == {S1: (2, True)}, '认出是另一副卡组、整局重算：对手的也不丢')
names = {S1: {'name': '法术', 'cost': 1, 'type': 4, 'rarity': 1}, F1: {'name': '随从', 'cost': 1, 'type': 1, 'rarity': 1}}
card = lambda c: {'id': c, **names[c]}                                      # noqa: E731
L = oppo(op('Card', 1, 2, cards=[(83, S1), (84, F1)]))
got = TrackerMixin._tracker_oppo(L.battle, names, card)
ck([(x['name'], x['n'], x['sure']) for x in got['cards']] == [('法术', 1, True)] and not got['hidden'], '小窗里只列法术')
L.feed(op('PlayCard', cards=[(83, S1)]))
ck(TrackerMixin._tracker_oppo(L.battle, names, card) is None, '没有衍生法术时整块不显示')

# ---------------------------------------------------------------- 2026-12-30 双选
S = sorted(H.values())[60:80]
pick = [c for c, n in zip(S, (5, 4, 3, 3, 2, 2, 2, 2, 2, 2, 1, 1, 1)) for _i in range(n)]
purl = lambda cards, mode=60, cls=3: f'https://x/deck/detail/?hash={mode}.{cls}' + ''.join('.' + hash_of[c] for c in cards) + '\n'        # noqa: E731
L = new()
L.feed(url(d1, 3) + purl([]))
ck(L.deck['pick'] and not L.deck['cards'] and L.new_deck, '双选开始选牌：一张都没有')
for i in range(2, 31, 2):
    L.feed(purl(pick[:i]))
ck(len(pick) == 30 and L.deck['cards'] == Counter(pick) and list(L.decks) == [L.decks[k]['code'] for k in L.decks] and len(L.decks) == 2, '双选选完：选到一半的样子不留，别的卡组还在')
L.feed(purl(pick[::-1], 0))
ck(len(L.decks) == 2 and L.deck['pick'], '大厅里再显示一次（顺序、赛制号不一样）：还是同一副，没写赛制号也认得是双选')
h = [(3 + i, pick[::-1][i]) for i in (0, 5, 11, 29)]
L.feed(st(26, 0, 0, h) + play() + st(26, 0, 1, h) + ev('Card', [(4, pick[-2])], 1) + st(25, 1, 1, h + [(4, pick[-2])]))
ck(L.deck['pick'] and L.battle.start == 3 and L.battle.exact() and L.battle.remaining() == Counter(pick) - Counter([c for _u, c in h] + [pick[-2]]), '双选对局：30 张、同名 5 张也数得对')
h = [(33 + i, pick[::-1][i]) for i in (0, 5, 11, 29)]
L.feed(st(26, 0, 0, h) + play())
ck(L.battle.start == 33 and L.deck['pick'], '接着打下一局、没有再写卡组：沿用这副')
L.feed(purl([S[14]] * 2) + st(36, 0, 0, nine[:4]) + play())
ck(L.deck['cls'] == 3 and not L.deck['pick'] and L.battle.deck == Counter(d1), '双选重选到一半，去打了构筑：用起手的牌认回构筑的卡组')
p2 = [c for c in S[:10] for _i in range(3)]
L.feed(purl(p2, 60, 5) + st(26, 0, 0, [(3 + i * 3, S[i]) for i in range(4)]) + play())
ck(L.deck['cls'] == 5 and L.battle.deck == Counter(p2), '换了一副双选：不会沿用上一副')

# ---------------------------------------------------------------- 2026-12-30 魔力增幅
al = lambda *cs: 'PlayCardAlly Hand ' + ''.join(f'BattleCardUnique({u})/Card({c})/{n} ' for u, c, n in cs) + '\n'        # noqa: E731
up = lambda n: f'PlayCardAlly Card {n} \n'                                    # noqa: E731
base_ = url(big) + st(36, 0, 0, nine[:4]) + play() + st(36, 0, 1, nine[:4])
bst = lambda L: L.battle.boost.view()                                       # noqa: E731
L = new()
L.feed(base_)
ck(bst(L) == (0, False, []) and TrackerMixin._tracker_boost(L.battle, None) is None, '没有增幅的对局：不占位置')
L.feed(st(35, 1, 1, nine[:5]) + al((3, big[0], 0), (4, big[1] + 1, 0)))
ck(bst(L) == (0, False, [(big[0], 0), (big[1], 0)]), '手上有能增幅的牌：列出来，0 次')
L.feed(up(1) + st(35, 1, 1, nine[:5]) + al((3, big[0], 1), (4, big[1], 1)) + up(3) + st(35, 1, 1, nine[:5]) + al((3, big[0], 4), (4, big[1], 4)))
ck(bst(L) == (4, False, [(big[0], 4), (big[1], 4)]), '1 次加 3 次：一条明细发动几次算几次，和手牌上的数字一致')
L.feed(st(35, 1, 1, nine[1:5]) + al((4, big[1], 4)) + up(1) + st(35, 1, 1, nine[1:5]) + al((4, big[1], 4), (90, big[2], 1)))
ck(bst(L) == (5, False, [(big[1], 4), (big[2], 1)]), '只增幅其中一张：总次数加 1，每张各记各的')
L.feed(st(35, 2, 1, nine[2:5]))
ck(bst(L) == (5, False, []), '手上没有能增幅的牌了：总次数留着')
L.feed(st(34, 2, 1, nine[2:5] + [(4, big[1])]) + al((4, big[1], 4)))
ck(bst(L)[0] == 5, '洗回去又抽到的牌带着原来的次数：不重复算')
rows = TrackerMixin._tracker_boost(L.battle, lambda c: {'id': c, 'cost': 1})
ck(rows == {'n': 5, 'least': False, 'cards': [{'id': big[1], 'cost': 1, 'n': 4, 'copies': 1}]}, '小窗要的内容')
L.feed(play() + st(36, 0, 0, nine[:4]))
ck(bst(L) == (0, False, []), '新的一局清零')
L = new()
L.feed(base_ + al((3, big[0], 0)) + st(35, 1, 1, nine[:4]) + al((3, big[0], 2)) + st(35, 1, 1, nine[:4]) + al((3, big[0], 3)))
ck(bst(L)[:2] == (3, True), '没有明细（国际服）：按手牌上的数字推算，标「至少」')
L.feed('PlayCardAlly Hand \nPlayCardAlly Card\nPlayCardAlly Hand BattleCardUnique(3)/Card(1000\nPlayCardAlly Card x\n')
ck(bst(L)[0] == 3 and not L.battle.plays, '残缺的行不要')

# 手上没有能增幅的牌时：打出的法术、写明次数的技能照样算
SP1, SP2, AMP, FOL, QUIET = big[0], big[3], big[6], big[9], big[12]          # 两种法术、能增幅的牌（也是法术）、随从、写明不发动增幅的法术
RULES = {'spells': {SP1, SP2, AMP}, 'skills': {101: 2, 102: 3}, 'cards': {AMP}}
sk = lambda *n: 'PlayCardAlly CardDetail ' + ''.join(f'{x} ' for x in n) + '\n'     # noqa: E731


def ruled(text):
    L = new()
    L.rules = RULES
    L.feed(text)
    return L


b0 = url(big) + st(36, 0, 0, nine[:4]) + play() + st(36, 0, 1, nine[:4])
L = ruled(b0 + st(36, 1, 1, nine[1:4]) + play(SP1) + st(36, 1, 1, nine[2:4]) + play(SP1, SP2 + 1))
ck(bst(L)[0] == 2, '手上没有能增幅的牌：打出两张法术算 2 次')
L.feed(st(36, 1, 1, nine[3:4]) + play(SP1, SP2, QUIET) + st(36, 1, 1, []) + play(SP1, SP2, QUIET, FOL))
ck(bst(L)[0] == 2, '写明不发动增幅的法术、随从不算')
L.feed(sk(7, 101) + st(36, 2, 1, []) + play(SP1, SP2, QUIET, FOL))
ck(bst(L)[0] == 4, '技能写明所有手牌发动 2 次：加 2')
card3 = lambda c: {'id': c, 'cost': 1}                                      # noqa: E731
ck(TrackerMixin._tracker_boost(L.battle, card3, RULES)['n'] == 4 and TrackerMixin._tracker_boost(L.battle, card3, {'cards': {1}}) is None, '卡组里有和增幅有关的牌才显示，别的职业打法术不占位置')
L = ruled(b0 + st(36, 1, 1, nine[1:4] + [(9, AMP)]) + al((9, AMP, 0)) + up(1) + st(36, 1, 1, nine[2:4] + [(9, AMP)]) + al((9, AMP, 1)) + play(SP1))
ck(bst(L)[0] == 1, '手上有能增幅的牌：明细里算过了，不重复算')
L.feed(st(36, 1, 1, nine[2:4]) + play(SP1, AMP))
ck(bst(L)[0] == 2, '打出最后一张能增幅的牌：它自己也是法术，算 1 次')

# 随机对局：照规则打，服务器在手上没有目标时发不发技能编号两种都试；随时都不能比真的多
for tells in (True, False):
    for late_log in (False, True):
        rnd, over, same, steps = random.Random(3), 0, 0, 0
        for _g in range(150):
            L, true, uid = ruled(b0), 0, 200
            hand, plays = [], []
            for _step in range(40):
                while len(hand) < 9 and rnd.random() < .6:
                    uid += 1
                    hand.append([uid, rnd.choice((SP1, SP2, SP1, AMP, FOL, FOL, QUIET)), 0])

                def amp(n):
                    """发动 n 次：返回服务器的明细；没有目标就没有。"""
                    global true
                    true += n
                    mine = [c for c in hand if c[1] == AMP]
                    for c in mine:
                        c[2] += n
                    return up(n) if mine else ''
                now = lambda: st(36, 1, 1, [c[:2] for c in hand]) + (al(*[(u, c, n) for u, c, n in hand if c == AMP]) if any(c[1] == AMP for c in hand) else '')      # noqa: E731, B023
                L.feed(now() + play(*plays))
                if not hand:
                    continue
                c = hand.pop(rnd.randrange(len(hand)))
                plays.append(c[1])
                tx = amp(1) if c[1] in RULES['spells'] else ''
                if c[1] == FOL and rnd.random() < .5:                         # 随从的效果
                    k = rnd.choice((101, 102))
                    had = any(x[1] == AMP for x in hand)
                    tx += (sk(k) if had or tells else '') + amp(RULES['skills'][k])
                L.feed(now() + play(*plays) + tx if late_log else tx + now() + play(*plays))
                steps += 1
                over += bst(L)[0] > true
                same += bst(L)[0] == true
        print(f'    没有目标时{"也" if tells else "不"}发技能编号，明细{"后" if late_log else "先"}到：{steps} 步，多算 {over} 步，正好 {same / steps:.0%}')
        ck(not over and (same == steps if tells else same > 0), '随机 150 局：' + ('一次不差' if tells else '只会少，不会多'))

# ---------------------------------------------------------------- 2026-12-30 对手打出过的牌
names = {A: {'name': '甲', 'cost': 5, 'type': 1, 'rarity': 1}, B: {'name': '乙', 'cost': 2, 'type': 4, 'rarity': 1}, S1: {'name': '衍生', 'cost': 1, 'type': 4, 'rarity': 1}}
card = lambda c: {'id': c, **names[c]}                                      # noqa: E731
foe = lambda L: TrackerMixin._tracker_foe(L.battle, card)                    # noqa: E731
L = oppo()
ck(foe(L) == {'cards': [], 'n': 0, 'known': True, 'late': False}, '对手还没出牌')
L.feed(op('PlayCard', cards=[(50, A)]) + op('PlayCard', cards=[(51, B)]) + op('Hand', 2) + op('PlayCard', cards=[(52, A + 1)]) + 'PlayCardOppo PlayCard /90031110\n')
got = foe(L)
ck([(x['name'], x['n'], x['token']) for x in got['cards']] == [('衍生', 1, True), ('乙', 1, False), ('甲', 2, False)] and got['n'] == 4, '按费用排，同名（含闪卡）合并，衍生牌标出来；手牌公开的对战只有卡号也算')
L.feed(op('DestroyCard', cards=[(53, B)]) + op('CardBack', cards=[(54, B)]) + op('Card', 1, 1, cards=[(83, S1)]) + op('PlayCard', cards=[(0, 0)]))
ck(foe(L)['n'] == 4 and not L.battle.plays, '弃掉、回牌库、加入手牌的不算打出，也不会混进自己的')
L.feed(play() + st(36, 0, 0, nine[:4]) + op('Hand', 4))
ck(foe(L) == {'cards': [], 'n': 0, 'known': True, 'late': False}, '新的一局清零')
L = new()
L.feed(url(big) + st(36, 0, 0, nine[:4]) + play(A))
ck(not foe(L)['known'], '旧补丁没有对手的记录：分得出来，不说成对手没出牌')
L = new()
L.feed(st(30, 5, 1, nine[:4]) + play() + op('Hand', 5) + op('PlayCard', cards=[(50, A)]))
ck(foe(L)['late'] and foe(L)['n'] == 1, '中途才开始记：标明可能不全')
L.battle.foe = [B, B, A]
ck(foe(L)['n'] == 3 and not foe(L)['late'], '国际服有整份清单：中途打开也是全的')

# 随机对局：和对手真正的手牌对。标成确定的张数必须一张不差
for masked in (False, True):
    rnd, wrong, sure, shown = random.Random(5), 0, 0, 0
    for _g in range(200):
        L, hand, nid = oppo(), [(43 + i, c, False) for i, c in enumerate(rnd.sample(big, 4))], 83
        hide = lambda u, m=masked: 0 if m else u                            # noqa: E731
        for _step in range(40):
            kind, tx = rnd.choice(('draw', 'add', 'add', 'play', 'play', 'drop', 'secret', 'lost')), ''
            if kind == 'draw' and len(hand) < 9:
                hand.append((200 + _step, rnd.choice(big), False))
            if kind in ('add', 'secret') and (kind == 'add' or rnd.random() < .1):
                cs = [(nid + i, rnd.choice((S1, S1, S2, F1, big[0])), kind == 'add') for i in range(rnd.randint(1, 3))]
                n = min(len(cs), 9 - len(hand))
                nid += len(cs)
                hand += cs[:n]
                tx = op('Card', 1, n, cards=[(hide(u), c) for u, c, _p in cs]) if kind == 'add' else op('Card', 0, n)
            if kind in ('play', 'drop', 'lost') and hand and (kind != 'lost' or rnd.random() < .1):
                u, c, _p = hand.pop(rnd.randrange(len(hand)))
                tx = op('PlayCard' if kind == 'play' else 'DestroyCard', cards=[(0, 0) if kind == 'lost' else (hide(u), c)])
            now = op('Hand', len(hand))
            L.feed(tx + now if rnd.random() < .5 else now + tx)               # 两种先后都可能
            true = Counter(c for _u, c, p in hand if p)
            for c, (n, ok) in seen(L).items():
                shown += 1
                sure += ok
                wrong += ok and n != true[c]
    print(f'    编号{"没" if masked else ""}公开：列出 {shown} 次，标成确定的 {sure / shown:.0%}，其中错 {wrong} 次')
    ck(not wrong and sure > shown * .5, '随机 200 局：标成确定的张数和真实手牌一张不差')

d = tempfile.mkdtemp(prefix='svwb_trk_')
try:
    p = os.path.join(d, 'Player.log')
    L = new()
    full = (url(deck) + st(6, 0, 0, [(1, A), (4, B), (7, C), (9, C)])).encode()
    with open(p, 'wb') as fp:
        fp.write(full[:150])
    L.poll(p)
    with open(p, 'ab') as fp:
        fp.write(full[150:])
    ck(L.poll(p) and L.battle.count == 6 and not L.poll(p), '一段一段写进来：半行不丢、没新内容不重读')
    with open(p, 'wb') as fp:
        fp.write(b'new game\n')
    L.poll(p)
    ck(L.battle is None and L.deck is None, '游戏重开：从头记')
finally:
    import shutil
    shutil.rmtree(d, ignore_errors=True)
print('问题', bad, '个')
sys.exit(bool(bad))
