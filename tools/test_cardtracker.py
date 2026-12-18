"""记牌逻辑自测（svwb_skinswap/cardtracker.py）：用编的日志走一遍各种情况。python tools/test_cardtracker.py"""
import os
import random
import sys
import tempfile
from collections import Counter
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from svwb_skinswap.cardtracker import Live  # noqa: E402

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
