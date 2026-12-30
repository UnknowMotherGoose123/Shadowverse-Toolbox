"""国际服记牌器（memtracker.py）的自测：开一个假的「游戏进程」，按 Unity 2022.3 il2cpp 的内存结构摆好类、对局、卡组和干扰数据，
工具真的跨进程去读，结果和标准答案比。不用装国际服，也不碰真的游戏。

python tools/test_memtracker.py
全部通过最后打印 ALL_MEMTRACKER_TESTS_OK。能证明的是读取和计算没写错；真游戏里的类名、字段名对不对要实际打一局才知道。
"""
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.stdout.reconfigure(encoding='utf-8')


# ==================================================================== 假的游戏进程
class Game:
    def __init__(self, rename=None):
        import ctypes
        k = ctypes.WinDLL('kernel32')
        k.VirtualAlloc.restype = ctypes.c_void_p
        k.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]
        self.c, self.size = ctypes, 96 << 20
        self.base = k.VirtualAlloc(None, self.size, 0x3000, 0x04)
        self.at, self.cls, self.rename = self.base + 64, {}, rename or {}
        I = 4                                                                  # noqa: E741
        self.klass('System.Object', [])
        self.klass('String', [])
        self.klass('List`1', [('_items', 16), ('_size', 24)])
        for n in ('BattleStatePlayerMpo[]', 'BattleHandCardMpo[]', 'DeckCardInfo[]', 'ValueTuple`2[]'):
            self.klass(n, [])
        b = lambda n: f'<{n}>k__BackingField'                                  # noqa: E731
        self.klass('BattleViewServerData', [('_players', 16), ('_canPlayCards', 24)])
        self.klass('BattleHandCardMpo', [(b('UniqueId'), 16), (b('CardId'), 20), (b('Cost'), 24), (b('HasSpellBoost'), 28), (b('SpellBoostCount'), 32)])
        self.klass('BattleFieldCardMpo', [(b('UniqueId'), 16), (b('CardId'), 20), (b('Cost'), 24)])
        self.klass('BattleStatePlayerMpo', [(b('HandCards'), 16), (b('FieldCards'), 24), (b('DeckCount'), 32), (b('Life'), 36),
                                            (b('Turn'), 32 + 2 * I), (b('IsEndMulligan'), 44), (b('PlayedCardIds'), 48), (b('IsFirstSide'), 56)])
        self.klass('DeckInfo[]', [])
        self.klass('DeckInfoList', [('DeckFormat', 16), ('DeckInfoDataList', 24), ('IsNewDeckCreatable', 32)])
        self.klass('DeckInfo', [('DeckId', 16), ('DeckName', 24), ('ClassId', 32), ('CardList', 40), ('DeckFormatId', 48)])
        self.klass('DeckCardInfo', [('CardId', 16), ('NumberOfSheets', 20)])
        # 干扰：名字一样、但不是类的结构；名字只是后缀一样；没初始化的对局对象
        fake = self.raw(0x128)
        self.put(fake + 0x10, '<Q', self.text(self.rename.get('BattleViewServerData', 'BattleViewServerData')))
        self.text('OldBattleViewServerData')
        self.new('BattleViewServerData', 64)
        # 2026-12-19 真游戏里遇到的：反射用的字段信息对象里存着类的地址，从那儿往后看，正好像个「卡组」，它的清单里又是别的对象
        self.klass('RuntimeFieldInfo', [('klass', 16), ('fhandle', 24), ('name', 32), ('type', 40), ('attrs', 48)])
        self.klass('Object[]', [])
        for target in ('DeckInfo', 'DeckInfoList', 'BattleViewServerData'):
            infos = [self.new('RuntimeFieldInfo', 64) for _ in range(3)]
            x = self.new('RuntimeFieldInfo', 128)
            self.put(x + 16, '<QQQQQQi', self.cls[target], 0, self.array('Object[]', infos), self.string('CardList'), 3,
                     self.array('Object[]', infos), 1)
        for _ in range(20):                                                    # 真的托管堆里到处是字符串
            self.string('x')
        self.oppo = self.new('BattleStatePlayerMpo', 80)                       # 对手：工具只该读打出过的牌
        self.foe([])
        self.view = None

    def raw(self, n):
        a = self.at
        self.at += (n + 23) // 16 * 16
        if self.at >= self.base + self.size:
            raise MemoryError
        return a

    def put(self, a, fmt, *v):
        b = struct.pack(fmt, *v)
        self.c.memmove(a, b, len(b))

    def text(self, t):
        a = self.raw(len(t) + 2)
        self.c.memmove(a, t.encode() + b'\0', len(t) + 1)
        return a

    def klass(self, name, fields):
        k, f = self.raw(0x140), self.raw(0x20 * (len(fields) + 1))
        self.put(k + 0x10, '<QQ', self.text(self.rename.get(name, name)), self.text('System' if name == 'String' else 'Wizard2'))
        self.put(k + 0x40, '<QQ', k, k)
        self.put(k + 0x58, '<Q', self.cls.get('System.Object', 0))
        self.put(k + 0x78, '<QQ', k, f if fields else 0)
        for i, (n, off) in enumerate(fields):
            self.put(f + i * 0x20, '<QQQiI', self.text(self.rename.get(n, n)), 0, k, off, 0)
        self.cls[name] = k

    def new(self, name, size):
        a = self.raw(size)
        self.put(a, '<QQ', self.cls[name], 0)
        return a

    def string(self, s):
        a = self.new('String', 32 + len(s) * 2)
        self.put(a + 16, '<i', len(s))
        self.c.memmove(a + 20, s.encode('utf-16-le'), len(s) * 2)
        return a

    def array(self, name, ptrs):
        a = self.new(name, 0x20 + 8 * len(ptrs))
        self.put(a + 0x18, f'<q{len(ptrs)}Q', len(ptrs), *ptrs)
        return a

    def list_(self, name, ptrs):
        a = self.new('List`1', 0x28)
        self.put(a + 16, '<Qi', self.array(name, ptrs + [0, 0]), len(ptrs))       # 真的 List 后面会留空位
        return a

    def deck(self, name, cls, mode, cards, did=1, listed=True):
        """listed=False：扫码、好友分享来的别人的卡组，不挂在自己的清单里。"""
        one = []
        for cid, n in cards:
            c = self.new('DeckCardInfo', 48)
            self.put(c + 16, '<ii', cid, n)
            one.append(c)
        d = self.new('DeckInfo', 64)
        self.put(d + 16, '<i', did)
        self.put(d + 24, '<Qi', self.string(name), cls)
        self.put(d + 40, '<Qi', self.list_('DeckCardInfo[]', one), mode)
        if listed:
            x = self.new('DeckInfoList', 48)
            self.put(x + 16, '<i', mode)
            self.put(x + 24, '<Q', self.list_('DeckInfo[]', [d]))
        for _ in range(12):
            self.string('x')

    def foe(self, plays):
        """对手打出过的牌：每次服务器推来新状态都是整份新清单，数组也换新的。"""
        a = self.new('ValueTuple`2[]', 0x20 + 8 * len(plays))
        self.put(a + 0x18, f'<q{2 * len(plays)}i', len(plays), *[x for c in plays for x in (c, 777)])
        self.put(self.oppo + 48, '<Q', a)

    def state(self, s, new_view=False):
        def cards(cn, d):
            out = []
            for u, cid in d:
                c, n = self.new(cn, 64), s.get('boost', {}).get(str(u))
                self.put(c + 16, '<iii?xxxi', u, cid, 1, n is not None, n or 0)
                out.append(c)
            return out
        me = self.new('BattleStatePlayerMpo', 80)
        played = self.new('ValueTuple`2[]', 0x20 + 8 * len(s['plays']))
        self.put(played + 0x18, f'<q{2 * len(s["plays"])}i', len(s['plays']), *[x for c in s['plays'] for x in (c, 777)])
        self.put(me + 16, '<QQiiiBxxxQB', self.array('BattleHandCardMpo[]', cards('BattleHandCardMpo', s['hand'])),
                 self.list_('BattleHandCardMpo[]', cards('BattleFieldCardMpo', s['field'])),
                 s['count'], 20, s['turn'], s['ended'], played, s['first'])
        pl = self.array('BattleStatePlayerMpo[]', [me, self.oppo])
        if new_view or not self.view:
            self.view = self.new('BattleViewServerData', 64)
        self.put(self.view + 16, '<Q', pl)


def game_main():
    g = Game(json.loads(sys.argv[2]))
    print(json.dumps({'oppo': g.oppo, 'pid': os.getpid()}), flush=True)
    for line in sys.stdin:
        op, a = json.loads(line)
        getattr(g, op)(*a)
        print('ok', flush=True)


# ==================================================================== 测试
bad = []


def ok(name, cond, info=''):
    print(('通过' if cond else '不通过'), name, '' if cond else info, flush=True)
    if not cond:
        bad.append(name)


class Child:
    def __init__(self, rename=None):
        self.p = subprocess.Popen([sys.executable, os.path.abspath(__file__), '--game', json.dumps(rename or {})], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, encoding='utf-8')
        hello = json.loads(self.p.stdout.readline())
        self.oppo, self.pid = hello['oppo'], hello['pid']      # 虚拟环境里 python.exe 只是启动器，Popen 的进程号不是它

    def __call__(self, op, *a):
        self.p.stdin.write(json.dumps([op, a]) + '\n')
        self.p.stdin.flush()
        assert self.p.stdout.readline().strip() == 'ok'

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)


class Match:
    """照规则随机打一局，知道标准答案（牌库里真正还剩什么）。"""

    def __init__(self, rng, deck, start=3, messy=False):
        self.r, lib = rng, [c for c, n in deck for _ in range(n)]
        if messy:                                 # 编号没规律：游戏以后改了也不能乱认
            rng.shuffle(lib)
        self.lib = list(enumerate(lib, start))    # 真游戏（2026-12-19 三局核对）：按卡组排列从 3 号排起，生成的从 83 号起
        rng.shuffle(self.lib)
        self.next, self.hand, self.field, self.plays = 82, [], [], []
        self.turn, self.ended, self.first = 0, False, rng.random() < .5
        self.draw(4)

    def draw(self, n):
        for _ in range(min(n, len(self.lib), 9 - len(self.hand))):
            self.hand.append(self.lib.pop())

    def mulligan(self):
        back = [c for c in self.hand if self.r.random() < .5]
        self.hand = [c for c in self.hand if c not in back]
        self.draw(len(back))
        self.lib = back + self.lib
        self.r.shuffle(self.lib)
        self.ended = True

    def step(self):
        x = self.r.random()
        if x < .4:
            self.turn += 1
            self.draw(1)
        elif x < .85 and self.hand:
            c = self.hand.pop(self.r.randrange(len(self.hand)))
            self.plays.append(c[1] + self.r.choice((0, 0, 1)))        # 有的是闪卡（尾号 1）
            if len(self.field) < 5 and self.r.random() < .6:
                self.field.append(c)
        elif len(self.hand) < 9:
            self.next += 1
            self.hand.append((self.next, 90000010))                    # 效果生成的牌

    def state(self):
        return {'count': len(self.lib), 'turn': self.turn, 'ended': self.ended, 'first': self.first,
                'hand': self.hand, 'field': self.field, 'plays': self.plays}


def wait_for(fn, t=20.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


def main():
    from svwb_skinswap import memtracker as mt
    rng = random.Random(7)
    pool = [10000000 + i * 10 for i in range(1, 400)]

    def make():
        cs = rng.sample(pool, 14)
        return [(c, 3) for c in cs[:12]] + [(c, 2) for c in cs[12:]]
    mine, other = make(), make()
    twin = [(c, n) for c, n in mine[:-1]] + [(next(c for c in pool if c not in dict(mine)), 2)]      # 只差一种牌
    hashes = {c: f'h{c % 10000 // 10:03d}' for c in pool}
    g = Child()
    small = []
    orig = mt.Process.read

    def spy(self, addr, n):
        if n < 1 << 16:
            small.append(addr)
        return orig(self, addr, n)
    mt.Process.read, mt.POLL, mt.GAP = spy, 0.04, (0.5, 1.0)
    mbs, real_find = [], mt.Reader.find_objects

    def find(self, *a):
        out = real_find(self, *a)
        mbs.append(self.cost['扫了MB'])
        return out
    mt.Reader.find_objects = find
    lv = mt.Live(hashes, lambda c: c // 10 * 10, pid=g.pid)
    key = lambda cards: next((k for k, d in lv.decks.items() if d['cards'] == Counter(dict(cards))), '?')      # noqa: E731
    try:
        lv.touch()
        ok('没开打：等对局', wait_for(lambda: lv.stage == 'wait'), (lv.stage, lv.error, lv.info))
        wait_for(lambda: lv.touch() or mbs and len(mbs) >= 4, 8)
        ok('还没见到卡组就认得出托管堆，之后少扫', len(mbs) >= 4 and min(mbs[1:]) < mbs[0], mbs)
        for i, (n, d) in enumerate((('我的卡组', mine), ('别的', other), ('差一张', twin))):
            g('deck', n, 3, 1, d, i + 1)
        g('deck', '好友分享的', 3, 1, make(), 77, False)
        g('deck', '没组完', 3, 1, mine[:5])
        g('deck', '初级电脑', 3, 127, other[:-1] + [(next(c for c in pool if c not in dict(other)), 2)])
        g('deck', '预设牌组', 3, 90, mine)                # 和自己的一模一样：名字、赛制要用自己的
        m = Match(rng, mine)
        g('state', m.state())
        lv.touch()
        ok('进对局后读到状态', wait_for(lambda: lv.history and lv.decks), (lv.stage, lv.error, lv.info))
        ok('只认自己完整的卡组，不要电脑的、别人分享的', len(lv.decks) == 3, [d['name'] for d in lv.decks.values()])
        if bad:
            raise SystemExit(f'前面就没过，后面不用测了：{bad}')
        wrong = steps = late = 0
        m.mulligan()
        for i in range(120):
            st = json.loads(json.dumps(m.state()))
            g('state', st)
            lv.touch()
            want = [c // 10 * 10 for c in st['plays']]
            if not wait_for(lambda: lv.history[-1]['count'] == st['count'] and lv.history[-1]['plays'] == want
                            and lv.history[-1]['hand'] == {u: c // 10 * 10 for u, c in st['hand']}
                            and lv.history[-1]['ended'] == st['ended'] and lv.history[-1]['turn'] == st['turn'], 5):
                late += 1
            with lv.lock:
                if lv.deck and lv.deck['key'] == key(mine):
                    steps += 1
                    if lv.battle.remaining() != Counter(c for _u, c in m.lib) or not lv.battle.exact():
                        wrong += 1
            if not m.lib:
                break
            m.step()
        ok('认出用的是哪副卡组', lv.deck and lv.deck['key'] == key(mine), (lv.deck and lv.deck['name'], lv.choices))
        ok(f'逐步对照牌库剩余（{steps} 步）', steps > 60 and not wrong and not late, (steps, wrong, late))
        ok('卡组名、职业、卡组码', lv.deck and lv.deck['name'] == '我的卡组' and lv.deck['cls'] == 3 and lv.deck['code'].startswith('1.3.h')
           and lv.deck['code'].count('.') == 41, lv.deck)
        ok('对手那一份只读类和打出过的牌，手牌、场上不读', {a - g.oppo for a in small if g.oppo <= a < g.oppo + 80} == {0, 48}, {a - g.oppo for a in small if g.oppo <= a < g.oppo + 80})
        ok('对手还没出牌', lv.battle.foe_plays() == ([], True))
        n, left = len(lv.history), lv.battle.remaining()
        for foe in ([other[0][0]], [other[0][0], other[1][0] + 1, 90000010]):
            g('foe', foe)
            g('state', st)
            ok(f'对手打出 {len(foe)} 张：读得到', wait_for(lambda: lv.touch() or lv.battle.foe_plays()[0] == [c // 10 * 10 for c in foe], 8), lv.battle.foe)     # noqa: B023
        ok('只有对手出牌时，自己这边不重算', len(lv.history) == n and lv.battle.remaining() == left)
        print('    扫描：', lv.info)

        # 又一局：游戏新建了对局对象，旧的还没回收
        old, mt.STALE = mt.STALE, 1
        m2 = Match(rng, other)
        g('state', m2.state(), True)
        t = time.monotonic()
        ok('下一局：换成新的对局和卡组', wait_for(lambda: lv.touch() or (lv.battle and lv.battle.turn == 0 and lv.deck
                                                                 and lv.deck['key'] == key(other)), 25), (lv.stage, lv.deck, lv.info))
        print(f'    {time.monotonic() - t:.1f} 秒后认出')
        ok('下一局：打出的牌清空', lv.battle and not lv.battle.plays)
        g('foe', [])
        # 刚好在这局中途打开小窗：上一局的对象还在内存里，对手想很久也不能跳回去
        lv.close()
        ok('关掉后线程退出', wait_for(lambda: not lv.thread.is_alive(), 8))
        lv = mt.Live(hashes, lambda c: c // 10 * 10, pid=g.pid)
        now_ = lambda: lv.deck and lv.deck['key'] == key(other) and lv.battle.turn == m2.turn                     # noqa: E731
        ok('中途打开小窗：认出正在打的这局', wait_for(lambda: lv.touch() or now_()), (lv.deck, lv.info))
        back = wait_for(lambda: lv.touch() or not now_(), 6)
        ok('对手想很久，不跳回上一局', not back and lv.stage == 'battle', (lv.deck and lv.deck['name'], lv.stage))
        mt.STALE = old

        def follow(n):
            for _ in range(n):
                m2.step() if m2.ended else m2.mulligan()
                st = json.loads(json.dumps(m2.state()))
                g('state', st)
                lv.touch()
                if not wait_for(lambda: lv.touch() or lv.history and lv.history[-1]['count'] == st['count']
                                and lv.history[-1]['hand'] == {u: c // 10 * 10 for u, c in st['hand']}, 8):
                    return False
            return lv.battle.remaining() == Counter(c for _u, c in m2.lib)
        ok('接着打', follow(6), lv.info)
        n = len(lv.history)
        view, left = lv.view, [3]

        def flaky(self, addr, size):                                  # 游戏正在换对象：有几次刚好读不到
            if addr == view and left[0] > 0:
                left[0] -= 1
                return None
            return spy(self, addr, size)
        mt.Process.read = flaky
        wait_for(lambda: lv.touch() or left[0] <= 0, 5)
        ok('偶尔读不到：这局的记录不丢', follow(2) and len(lv.history) >= n and left[0] <= 0, (n, len(lv.history), left))
        left[0] = 10 ** 9
        ok('一直读不到：当作没有对局，记录留着', wait_for(lambda: lv.touch() or lv.view is None, 8) and lv.history and lv.battle, lv.stage)
        left[0] = 0
        ok('又读得到：接着记，不从头来', wait_for(lambda: lv.touch() or lv.view == view, 15) and follow(2) and len(lv.history) >= n,
           (n, len(lv.history)))
        mt.Process.read = spy
        n = len(lv.history)
        lv.stop()
        ok('小窗关掉：马上停下', wait_for(lambda: not lv.thread.is_alive(), 5) and lv.stage == 'idle', lv.stage)
        for _ in range(3):
            m2.step()
        g('state', m2.state())
        ok('小窗再打开：接着记这局', follow(2) and len(lv.history) > n and lv.deck['key'] == key(other), (n, len(lv.history)))
        lv.close()
        # 双选：卡组不在清单里，按赛制号认；选到一半的、没有双选赛制号的（别人分享的）不要。手牌上的增幅次数一起读
        lv = mt.Live(hashes, lambda c: c // 10 * 10, pid=g.pid)
        pick = [(c, n) for c, n in zip(rng.sample(pool, 13), (5, 4, 3, 3, 2, 2, 2, 2, 2, 2, 1, 1, 1))]
        g('deck', '巫师', 3, 60, pick[:4], 0, False)
        g('deck', '巫师', 3, 60, pick, 0, False)
        g('deck', '分享的', 3, 0, [(c, 3) for c in rng.sample(pool, 10)], 0, False)
        m3 = Match(rng, pick)
        m3.mulligan()
        boost = {str(u): 2 for u, _c in m3.hand[:2]}
        g('state', dict(m3.state(), boost=boost), True)
        ok('双选：认出 30 张的卡组', wait_for(lambda: lv.touch() or lv.deck and lv.deck['pick'] and lv.deck['cards'] == Counter(dict(pick)), 20), (lv.deck, lv.info))
        ok('双选：选到一半的、没有双选赛制号的不要', all(sum(d['cards'].values()) == (30 if d['mode'] == 60 else 40) for d in lv.decks.values())
           and sum(d['mode'] == 60 for d in lv.decks.values()) == 1, [(d['name'], d['mode']) for d in lv.decks.values()])
        ok('双选：牌库剩余', lv.battle.remaining() == Counter(c for _u, c in m3.lib) and lv.battle.exact())
        ok('手牌上的增幅次数', sorted(lv.battle.boost.view()[2]) == sorted((c // 10 * 10, 2) for _u, c in m3.hand[:2]), lv.battle.boost.view())
        g('state', dict(m3.state(), boost={u: 5 for u in boost}))
        ok('增幅总次数按手牌推算：2 → 5 是 3 次', wait_for(lambda: lv.touch() or lv.battle.boost.view()[:2] == (3, True), 8), lv.battle.boost.view())
        g('state', m3.state())
        ok('手上没有能增幅的牌了：只剩总次数', wait_for(lambda: lv.touch() or lv.battle.boost.view() == (3, True, []), 8), lv.battle.boost.view())
        lv.close()
    finally:
        lv.close()
        mt.Process.read = orig
        g.close()

    # 增幅的字段没有了：别的照常
    g = Child({'<SpellBoostCount>k__BackingField': '<BoostNum>k__BackingField'})
    lv = mt.Live(hashes, lambda c: c // 10 * 10, pid=g.pid)
    try:
        g('deck', 'a', 3, 1, mine)
        g('state', dict(Match(rng, mine).state(), boost={'3': 1}))
        ok('增幅的字段改名：不显示次数，别的照常', wait_for(lambda: lv.touch() or lv.deck) and lv.battle.boost.view() == (0, False, []), (lv.stage, lv.error))
    finally:
        lv.close()
        g.close()

    # 游戏更新改了字段名：说清楚缺什么，不乱显示
    g = Child({'<DeckCount>k__BackingField': '<LibraryCount>k__BackingField'})
    lv = mt.Live(hashes, lambda c: c // 10 * 10, pid=g.pid)
    try:
        g('deck', 'a', 3, 1, mine)
        g('state', Match(rng, mine).state())
        lv.touch()
        ok('字段改名：报出缺哪个', wait_for(lambda: lv.stage == 'error' and 'deckcount' in lv.error) and 'librarycount' in lv.error
           and lv.battle is None, (lv.stage, lv.error))
    finally:
        lv.close()
        g.close()
    # 游戏更新改了类名：说出来、慢慢找，不能一直说「等对局」
    old, mt.GONE = mt.GONE, 3
    # 假游戏是 Python 进程，源码里的名字也在它内存里，所以不给它改名，让工具去找一个确实没有的
    name, defaults = ''.join(chr(ord(c) + 1) for c in 'AzzkdKhdrRdqudqC'), (mt.Reader.find_classes.__defaults__, mt.VIEW)
    mt.VIEW, mt.Reader.find_classes.__defaults__ = name, ((name, mt.DECKS),)
    g = Child()
    lv = mt.Live(hashes, lambda c: c // 10 * 10, pid=g.pid)
    try:
        g('state', Match(rng, mine).state())
        ok('类改名：说出来', wait_for(lambda: lv.touch() or (lv.stage == 'error' and name in lv.error), 40),      # 状态比文字早一点点
           (lv.stage, lv.error, lv.info))
    finally:
        lv.close()
        g.close()
        mt.GONE = old
        mt.Reader.find_classes.__defaults__, mt.VIEW = defaults
    lv = mt.Live(hashes, lambda c: c)
    mt.find_pid, f = lambda *a: 0, mt.find_pid
    lv.touch()
    ok('游戏没开', wait_for(lambda: lv.stage == 'nogame'))
    lv.close()
    mt.find_pid = f

    # 不经过内存，只比计算：随机 200 局，卡组里总有一副只差一种牌的
    got = {False: [0, 0, 0, 0], True: [0, 0, 0, 0]}                # 编号有没有规律 → 局数、认出、认错或算错、步数
    for seed in range(200):
        messy = seed % 2 == 1
        st = got[messy]
        r = random.Random(seed)
        rng.seed(seed)
        a, b = make(), make()
        tw = [(c, n) for c, n in a[:-1]] + [(next(c for c in pool if c not in dict(a)), 2)]
        lv = mt.Live(hashes, lambda c: c // 10 * 10)
        lv.decks = {k: {'name': k, 'cls': 1, 'mode': 1, 'cards': Counter(dict(d)), 'order': [c for c, n in d for _ in range(n)],
                        'own': True, 'now': True} for k, d in (('a', a), ('b', b), ('tw', tw))}
        m = Match(r, a, r.choice((3, 43)), messy)
        for i in range(80):
            s = m.state()
            lv._push({**s, 'hand': dict(s['hand']), 'field': dict(s['field']), 'plays': list(s['plays'])})
            if lv.deck:
                st[3] += 1
                st[2] += lv.deck['key'] != 'a' or lv.battle.remaining() != Counter(c for _u, c in m.lib)
            if not m.lib:
                break
            m.mulligan() if not m.ended else m.step()
        st[0], st[1] = st[0] + 1, st[1] + bool(lv.deck)
    for messy, (n, named, err, total) in got.items():
        ok(f'编号{"没" if messy else "有"}规律，随机 {n} 局：认出 {named} 局，{total} 步里错 {err} 步', named >= n * .75 and not err)

    # 见过的卡组记在本机：下次没赶上选卡组界面也认得出
    tmp = tempfile.mkdtemp(prefix='svwb_memtrk_')
    try:
        f = os.path.join(tmp, 'tracker_decks.json')
        a = make()
        order = [c for c, n in a for _ in range(n)]
        lv = mt.Live(hashes, lambda c: c // 10 * 10, store=f)
        lv._remember({lv._key(3, Counter(order)): {'name': '记住我', 'cls': 3, 'mode': 1, 'cards': Counter(order), 'order': order,
                                                   'id': 1, 'own': True, 'now': True}})
        lv = mt.Live(hashes, lambda c: c // 10 * 10, store=f)
        s = Match(rng, a).state()
        lv._push({**s, 'hand': dict(s['hand']), 'field': {}, 'plays': []})
        ok('记住的卡组下次直接认出', lv.deck and lv.deck['name'] == '记住我' and lv.battle.exact(), lv.deck)
        with open(f, 'w', encoding='utf-8') as fp:
            json.dump([{'name': '旧版记的', 'cls': 3, 'mode': 1, 'order': order}], fp)
        ok('v2.6.6 记的（可能混进别人的）不要', mt.Live(hashes, lambda c: c, store=f).decks == {})
        with open(f, 'w', encoding='utf-8') as fp:
            fp.write('{坏的')
        ok('记录文件坏了不影响使用', mt.Live(hashes, lambda c: c, store=f).decks == {})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 改过的卡组：只留最新的；点错了能重选
    lv = mt.Live(hashes, lambda c: c // 10 * 10)

    def one(cards, did=1, name='同名'):
        o = [c for c, n in cards for _ in range(n)]
        return {lv._key(3, Counter(o)): {'id': did, 'name': name, 'cls': 3, 'mode': 1, 'cards': Counter(o), 'order': o, 'own': True, 'now': True}}
    a = make()
    tw = a[:-1] + [(next(c for c in pool if c not in dict(a)), 2)]
    A, B, C = one(a), one(tw), one(make(), 2)
    lv._remember({**A, **C})
    lv._remember({**A, **B, **C})                                         # 刚改完，旧清单还没回收
    lv._remember({**A, **B, **C})
    ok('卡组改过：只留新的，别的不动', set(lv.decks) == {*B, *C}, [d['name'] for d in lv.decks.values()])
    lv._remember({**A, **C})
    ok('又改回去：留改回去的', set(lv.decks) == {*A, *C})
    lv._remember({**A, **one(tw, 5)})
    ka, kb = next(iter(A)), next(iter(B))
    m = Match(random.Random(3), a, messy=True)
    while any(c == a[-1][0] for _u, c in m.hand):                          # 开局手牌里没有能分清的那张
        m = Match(random.Random(rng.random()), a, messy=True)
    push = lambda: lv._push({**m.state(), 'hand': dict(m.hand), 'field': {}, 'plays': list(m.plays)})      # noqa: E731
    push()
    ok('两副都对得上：让人选', not lv.deck and sorted(lv.choices) == sorted((ka, kb)), lv.choices)
    lv.choose(kb)
    ok('点了就用', lv.deck['key'] == kb and lv.chosen == kb)
    lv.choose('')
    ok('点错了能重新选', not lv.deck and not lv.chosen and sorted(lv.choices) == sorted((ka, kb)) and not lv.battle.deck, lv.choices)
    lv.choose(kb)
    i = next(i for i, x in enumerate(m.lib) if x[1] == a[-1][0])
    back, m.hand = m.hand[0], [m.lib[i]] + m.hand[1:]
    m.lib[i], m.ended = back, True
    push()
    ok('换完牌的手牌说明点错了：自己改过来', lv.deck and lv.deck['key'] == ka and not lv.chosen, lv.deck and lv.deck['name'])

    # 挑卡组的规则
    D = {k: {'cards': Counter(c), 'order': [], 'own': True, 'now': True} for k, c in
         (('a', {1: 3, 2: 3, 3: 1}), ('b', {1: 3, 2: 3, 4: 1}), ('c', {8: 3}))}
    P = mt.pick_deck
    ok('分不出来就列出来让人选', P(D, [Counter({1: 2, 2: 1})], {1, 2}) == (None, ['a', 'b']), P(D, [Counter({1: 2, 2: 1})], {1, 2}))
    ok('后来见到关键牌就定下来', P(D, [Counter({1: 2})], {1, 4}) == ('b', []))
    ok('都对不上就不猜', P(D, [Counter({9: 1})], {9}) == (None, []))
    ok('中途才开始记：见过的牌太少不猜', P(D, [], {1}) == (None, []))
    ok('中途才开始记：够多就认', P(D, [], {1, 2, 3, 77}) == ('a', []))
    D['a']['own'] = False
    ok('和官方预设分不开时选自己组的', P(D, [Counter({1: 2, 2: 1})], {1, 2}) == ('b', []))
    print('ALL_MEMTRACKER_TESTS_OK' if not bad else f'有 {len(bad)} 项不通过：{bad}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    game_main() if '--game' in sys.argv else main()
