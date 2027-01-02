# -*- coding: utf-8 -*-
"""记牌器（2026-12-18）：从游戏日志 Player.log 里读自己的卡组、出牌和当前状态，算牌库还剩哪些牌。

日志是 hotfix._tracker_bodies 那个补丁让游戏写的，自己这边的：
  …/deck/detail/?hash=<赛制>.<职业>.<HashId>.<HashId>…      选好卡组（匹配、练习、乐园、广场赛、结算页再匹配、2Pick…）
  Hand <牌库张数> <回合> <先手> <换牌结束> <编号>/<卡号> … Field <编号>/<卡号> …     每次更新时的状态
  PlayCard, CardId = 10124110, CardId = 10244110           本局到现在打出的牌（整份，按打出顺序）
  Card <进手牌的张数> <编号>/<卡号> …                       从牌库抽的牌，含手牌满了爆掉的（排在进手牌的后面）
  CardBack <编号>/<卡号> …                                  从手上回牌库的牌
  DeckList <编号>/<卡号> …                                  效果塞进牌库的牌
  DeckSelect <编号>/<卡号> …                                从牌库直接上场的牌
对手那边只有服务器公开给自己的（2026-12-29，格式见 hotfix/oppo.py），用来数他手里还有几张衍生牌（OppoHand）：
  PlayCardOppo Hand / Card / PlayCard / DestroyCard / CardBack / CardDetail / EvolveHandCard …
自己的魔力增幅（2026-12-30，格式见 hotfix/boost.py），用来数次数（Boost）：
  PlayCardAlly Card / Hand / CardDetail …
战绩用的（2026-12-31，格式见 hotfix/result.py）：
  PlayCardAlly Battle <结果> <对战类型>、PlayCardAlly DeckList <卡组名>
HashId 是主数据 CardMaster 第 12 列，闪卡和普通卡相同，同一张卡有几张就写几次。

牌库剩余怎么算：有后四种记录（2026-12-20 加的）就按记录一张张加减。老补丁、国际服没有这些，只能推断：每张牌有自己的编号，
牌库少了几张就认几张新编号是抽上来的（优先编号小的——整副卡组开局时先编号，效果生成的排在后面），其余当效果生成的；
牌库少了却没看到新牌记进 unseen；牌库多了就是有牌洗回去。编号对得上卡组排列时（国际服核对过）更准：一次更新里洗回几张又抽
几张、张数没变，也分得出来。推断只是暂时的：后面来了记录就推翻重算。和游戏给的张数对不上时 exact 为假，界面上标「约」。
"""
import hashlib
import os
import re
from collections import Counter

# 国服自己拼出来的网址是坏的（…/index.phpchs/deck/…，2026-12-18 实测），只取后面的卡组码，换成官方卡组网站的地址
PORTAL = 'https://shadowverse-wb.com/chs/deck/detail/?hash='
CLASS_NAMES = {1: '精灵', 2: '皇家护卫', 3: '巫师', 4: '龙族', 5: '梦魇', 6: '主教', 7: '超越者'}
_DECK = re.compile(r'/deck/detail/\?hash=(\d+)\.(\d+)((?:\.[0-9A-Za-z_-]{4,5})*)\s*$')
_PLAY = re.compile(r'^PlayCard((?:, CardId = \d+)*)\s*$')
_STATE = re.compile(r'^Hand (\d+) (-?\d+) (\d) (\d)((?: [^ /]+/[^ /]+)*) Field((?: [^ /]+/[^ /]+)*)\s*$')
_PAIR = re.compile(r'(\d+)\D*/\D*(\d+)')


# 引擎别的线程打的日志有时没换行，粘在我们的行前面（CSysThread::CSysThread :thread 159PlayCardAlly Class …，2027-01-01）：从这里截开再认
_GLUED = re.compile(r'(?:PlayCardAlly |PlayCardOppo |Hand \d+ -?\d+ \d \d ).*$')
_RESULT = re.compile(r'^PlayCardAlly Battle (\d+) (-?\d+)\s*$')
_CR = re.compile(r'^PlayCardAlly Class (-?\d+) (-?\d+)(?: (-?\d+))?\s*$')
_NAMED = 'PlayCardAlly DeckList '
_HEADS = ('Hand ', 'PlayCard', 'Card', 'Deck')
_ALLY = re.compile(r'^PlayCardAlly (?:Card (\d+)|Hand((?: [^ /]+/[^ /]+/\d+)+)|CardDetail((?: \d+)+))\s*$')
_OPPO = re.compile(r'^PlayCardOppo (Hand|Card|PlayCard|DestroyCard|CardBack|CardDetail|EvolveHandCard)((?: \d+)*)((?: [^ /]*/[^ /]+)*)\s*$')
_EVENT = re.compile(r'^(Card|CardBack|DeckList|DeckSelect)(?: (\d+))?((?: [^ /]+/[^ /]+)+)\s*$')


# 双选（2Pick）的赛制号：竞技场、乐园的全明星、大奖赛的双选和全明星双选。乐园的卡组由服务器写赛制，不一定写，所以也看张数：
# 双选 30 张，构筑都是 40 张
PICK_MODES, PICK_SIZE = (60, 61, 73, 74), 30


def is_pick(mode, count):
    return mode in PICK_MODES or count == PICK_SIZE


def pick_grew(old, new):
    """卡组码 old 是不是 new 这副双选选到一半的样子（选牌时每选一组写一次），或者就是同一副。"""
    (m1, c1, *a), (m2, c2, *b) = old.split('.'), new.split('.')
    return c1 == c2 and is_pick(int(m1), len(a)) and is_pick(int(m2), len(b)) and not Counter(a) - Counter(b)


def deck_start(order, uids):
    """卡组排列（order：展开的底牌）从几号开始编号；几张牌（uids：{编号: 底牌}）对不上返回 None。
    2026-12-19 国际服真对局三局核对：自己这副从 3 号排到 42 号，效果生成的从 83 号起；后手可能接在对手的后面、从 43 号起
    （没验证）。双选一副 30 张，后手按同样的规律是 33 号（没验证）。"""
    for s in (3, 3 + len(order)):
        got = [order[u - s] == c for u, c in uids.items() if s <= u < s + len(order)]
        if len(got) >= 3 and all(got):
            return s
    return None


def _number(text):
    """BattleCardUniqueId(83) → 83；没公开的（0、负数）返回 0。"""
    m = re.search(r'-?\d+', text)
    return max(0, int(m.group())) if m else 0


class Boost:
    """自己这局的魔力增幅。几本账各数各的，每一本都只会漏、不会多，取最大的：
      said   服务器明细里的次数加起来；手上没有能增幅的牌时没有明细
      grown  按手牌上的次数推算（同一张牌两次状态之间多了几次）；同样要手上有牌
      blind  手上没有能增幅的牌时打出的法术，一张 1 次（规则：使用法术时所有手牌发动 1 次），补在上面两本里
      rule   打出过的法术 + 自己发动的技能里写明的次数（「所有手牌发动 N 次」）；写成 X 次的技能不知道是几，不算
    rules：{'spells': 使用时会发动增幅的法术, 'skills': {技能编号: 次数}}，都从主数据和卡牌文字来（core_scene.tracker_boost）。"""

    def __init__(self, rules=None):
        rules = rules or {}
        self.spells, self.skills = rules.get('spells', ()), rules.get('skills', {})
        self.said = self.grown = self.blind = self.rule = 0
        self.since = 0                   # 上次打出牌以后有几条明细
        self.seen = False                # 见过能增幅的牌
        self.last = set()                # 上一份状态里手上能增幅的牌
        self.cards = {}                  # 编号 → (底牌, 次数)：手上能被增幅的牌
        self.fresh = False               # cards 是不是当前这份状态的

    def state(self):
        """来了一份新状态；手上有能增幅的牌时，后面紧跟着 hand，再后面才是出牌清单。"""
        self.last = set(self.cards) if self.fresh else set()
        if not self.fresh:
            self.cards = {}
        self.fresh = False

    def hand(self, cards):
        self.grown += max([0, *(n - self.cards[u][1] for u, (_c, n) in cards.items() if u in self.cards)])
        self.cards, self.fresh, self.seen = cards, True, True

    def add(self, n):
        self.said += n
        self.since += 1

    def skill(self, ids):
        self.rule += sum(self.skills.get(i, 0) for i in ids)

    def play(self, cards, late=False):
        """新打出的牌。late：中途才开始记，这些是以前打的，不知道当时手上有没有能增幅的牌。"""
        n = sum(c in self.spells for c in cards)
        self.rule += n
        now = set(self.cards) if self.fresh else set()
        if n and not late and not self.since and not now & self.last and len(self.last - now) <= len(cards):
            self.blind += n if not now and not self.last else 1
        if cards:
            self.since = 0

    def view(self):
        """(次数, 明细有没有漏（国际服、旧补丁没有明细）, 手上的 [(底牌, 次数)])。"""
        return max(max(self.said, self.grown) + self.blind, self.rule), self.grown > self.said, list(self.cards.values()) if self.fresh else []


class OppoHand:
    """对手手里公开加进去的牌（衍生牌）。只记游戏公开过的：加进去时写明了是什么，打出、弃掉时也看得到。
    他抽上来的牌、没公开种类的牌不猜，张数变得不确定的（loose、twin）界面上标「?」。"""

    def __init__(self):
        self.cards = []                  # [(编号或 0, 底牌)]，按加进去的先后
        self.loose = set()               # 可能比记的少的底牌：有没公开的牌离开了手牌。减到 0 就没有疑问了
        self.twin = set()                # 可能比记的多的底牌：打出的也许是他手里另一张同名牌。减到 0 也还不确定，空手时才清
        self.hidden = 0                  # 加进去了、但没公开是什么的张数
        self.hand = None                 # 手牌一共几张
        self.fused = (0, 0)              # 刚才融合的主体
        self.played = []                 # 打出过的底牌，按顺序
        self.same_ids = False            # 加进去和离开时的编号对得上过：编号可信

    def _counts(self):
        return Counter(c for _u, c in self.cards)

    def _drop(self, i):
        card = self.cards.pop(i)[1]
        if not any(c == card for _u, c in self.cards):
            self.loose.discard(card)

    def _find(self, uid):
        return next((i for i, (u, _c) in enumerate(self.cards) if uid and u == uid), None)

    def lose(self, uid, card):
        """一张牌离开手牌。"""
        i = self._find(uid)
        if i is not None:
            self.same_ids = True
            self._drop(i)
            return
        if not card:                     # 没公开是哪张：每一种都可能少了
            self.loose.update(self._counts())
            return
        same = [i for i, (_u, c) in enumerate(self.cards) if c == card]
        made = str(card)[0] == '9'       # 衍生牌的卡号是 9 开头，不能放进卡组，只可能是效果生成的
        other = uid and self.same_ids and all(self.cards[i][0] for i in same)      # 编号可信又对不上：是另一张同名牌
        if not same or other:
            if made and self.hidden and (other or card not in self.twin):
                self.hidden -= 1         # 就是没公开的那几张里的
            return
        self._drop(same[0])
        if not made or self.hidden:
            self.twin.add(card)          # 也可能是抽上来的、没公开的同名牌

    def feed(self, kind, nums, cards):
        if kind == 'Hand':
            self.hand = nums[0]
            if not self.hand:            # 空手：之前漏掉的也一起清掉。状态不会比明细旧，后到的明细里没有的牌不会再减
                self.cards, self.loose, self.twin, self.hidden = [], set(), set(), 0
        elif kind == 'Card':
            opened, n = nums
            if opened:
                self.cards += [x for x in cards[:n] if x[1]]             # 后面的是手牌满了没加进去的
                self.hidden += sum(not c for _u, c in cards[:n])
            else:
                self.hidden += n
        elif kind in ('PlayCard', 'DestroyCard', 'CardBack'):
            for x in cards:
                self.lose(*x)
            if kind == 'PlayCard':
                self.played += [c for _u, c in cards if c]
            if kind == 'CardBack':       # 回了牌库，以后可能再抽上来，那时看不到
                self.twin.update(c for _u, c in cards if c)
        elif kind == 'CardDetail':
            self.fused = cards[0]
        else:                            # EvolveHandCard：手上的一张变成了另一张
            self.lose(*(self.fused if nums[0] else (0, 0)))         # 不是融合变的：不知道原来是哪张
            self.feed('Card', [1, 1], cards)

    def view(self):
        """([(底牌, 张数, 确不确定)], 没公开的还可能有几张)。"""
        n = self._counts()
        total = sum(n.values())
        over = self.hand is not None and total > self.hand       # 比手牌还多：有离开的没看到
        left = self.hidden if self.hand is None else min(self.hidden, max(0, self.hand - total))
        return [(c, min(k, self.hand) if over else k, not over and c not in self.loose | self.twin) for c, k in n.items()], left


class Battle:
    """一局：deck 是 {底牌: 张数}（底牌 = 普通卡号），空的表示没读到卡组；order 是按卡组排列展开的底牌（可以没有）。"""

    def __init__(self, deck, order=None, rules=None):
        self.deck, self.order = Counter(deck or {}), list(order or [])
        self.seen = set()                # 见过的编号（手牌、场上）
        self.known = {}                  # 编号 → 底牌
        self.now = {}                    # 手牌和场上
        self.plays = []
        self.count = None                # 游戏给的牌库张数
        self.turn, self.first, self.ended = 0, None, False
        self.joined_late = False         # 打到一半才开始记（重连、中途打开）
        self.start = None                # 卡组编号从几号开始（None = 还没认出来）
        self.oppo = OppoHand()
        self.foe = None                  # 对手打出过的整份清单（国际服读得到；国服靠 oppo.played 一张张记）
        self.boost = Boost(rules)
        self.late = False                # 中途才开始记的，一直记着（joined_late 补完就清掉）
        self.early = True                # 明细写在状态行前面（实际先后没在真游戏里量过，看内容认）
        self._clear()

    def _clear(self):
        self.out = {}                    # 编号 → 底牌：卡组里已经离开牌库的
        self.extra = {}                  # 编号 → 底牌：牌库里不是卡组原有的（生成的牌洗进去了）
        self.off, self.back = set(), set()         # 已经从牌库出来的 / 已经回到牌库的编号
        self.unseen = 0                  # 离开牌库但没看到是哪张
        self.added = 0                   # 进了牌库但没看到是哪张
        self.ahead = []                  # 提前到达、还没在 Hand 状态行里体现的明细：(delta, watch_uid, expect_present)
        self.new, self.gone, self.played = {}, [], []             # 最近一次更新：新出现的、不见了的、刚打出的
        self._keep()

    def _keep(self):
        """记下现在这份账；后面的推断都从这里重来。"""
        self._base = (dict(self.out), dict(self.extra), set(self.off), set(self.back), self.unseen, self.added, list(self.ahead))

    def _undo(self):
        o, e, f, b, self.unseen, self.added, ah = self._base
        self.out, self.extra, self.off, self.back, self.ahead = dict(o), dict(e), set(f), set(b), list(ah)

    def remaining(self):
        return (self.deck + Counter(self.extra.values())) - Counter(self.out.values())

    def _over(self):
        """账上的牌库比游戏给的多几张。"""
        return sum(self.remaining().values()) - self.unseen + self.added - (self.count or 0) - sum(d for d, _u, _e in self.ahead)

    # ---------------------------------------------------------------- 一张牌进出牌库
    def _draw(self, uid, card):
        if uid in self.off:
            return
        self.off.add(uid)
        self.back.discard(uid)
        if uid in self.extra:
            del self.extra[uid]
        elif self.remaining()[card] > 0 and uid not in self.out:
            self.out[uid] = card
        elif self.added > 0:
            self.added -= 1
        else:
            self.unseen += 1

    def _return(self, uid, card):
        if uid in self.back:
            return
        card = card or self.known.get(uid, 0)
        if card and self.out.get(uid) == card:
            del self.out[uid]
        elif card:
            self.extra[uid] = card       # 生成的牌，或在手里变成了别的牌
        else:
            self.added += 1
        self.off.discard(uid)
        self.seen.discard(uid)           # 之后可能再抽到
        self.back.add(uid)

    def _take(self, ids, n):
        """ids（{编号: 底牌}）里最多 n 张算作从牌库出来的，返回认了几张。"""
        got = 0
        for uid in sorted(ids):
            if got >= n:
                break
            if uid not in self.off and self.remaining()[ids[uid]] > 0:
                self._draw(uid, ids[uid])
                got += 1
        return got

    def _infer(self):
        """没有记录可用时，按张数变化和新出现、不见了的牌推断。"""
        if not self.deck or self.count is None:
            return
        fresh = {u: c for u, c in self.new.items() if u not in self.off}
        if self.start is not None:
            lib = range(self.start, self.start + len(self.order))
            for u in sorted(fresh):
                if u in lib or u in self.back:               # 卡组里的牌第一次露面，只可能是从牌库来的
                    self._draw(u, fresh.pop(u))
        more = self._over()
        if more > 0:
            if self.start is not None:                       # 剩下的新牌编号都在卡组之外：不是抽的
                again = {self.known.get(u) for u in self.back}                # 洗回去的牌再抽到时可能换了编号
                fresh = {u: c for u, c in fresh.items() if c in again}
            self.unseen += more - self._take(fresh, more)
        elif more < 0:
            # 洗回牌库的：之前在手上或场上、现在不见了，也不是刚打出去的
            used = Counter(self.played)
            can = []
            for u in self.gone:
                c = self.known.get(u)
                if used[c] > 0:
                    used[c] -= 1
                elif u not in self.back:
                    can.append(u)
            can.sort(key=lambda u: (u not in self.out, str(self.known.get(u) or '').startswith('9')))
            for u in can[:-more]:
                self._return(u, 0)
            left = -self._over()
            fix = min(left, self.unseen)
            self.unseen -= fix
            self.added += left - fix

    # ---------------------------------------------------------------- 日志里的三种内容
    def state(self, count, turn, first, ended, hand, field, plays=None):
        self.boost.state()
        now = {**field, **hand}
        if self.count is not None and self.ended and ended and self.ahead:
            keep, md = [], 0
            for d, u, exp in self.ahead:
                if u is not None and (u in now) == exp:
                    md += d
                else:
                    keep.append((d, u, exp))
            rem_dc = (count - self.count) - md
            for unwatched in (True, False):
                nxt = []
                for item in keep:
                    d, u, exp = item
                    if (u is None) == unwatched and ((rem_dc < 0 and d < 0) or (rem_dc > 0 and d > 0)):
                        rem_dc -= d
                    else:
                        nxt.append(item)
                keep = nxt
            self.ahead = keep
        total = sum(self.deck.values())
        gone = [u for u in self.now if u not in now]
        self.known.update(now)
        if self.order and self.start is None:
            self.start = deck_start(self.order, {**self.known, **hand})
        fresh = self.count is None
        self.count, self.turn, self.first = count, turn, bool(first)
        if not ended or (not self.ended and not fresh):
            # 换牌阶段：换回去的牌又在牌库里，所以每次按当前手牌重新算
            self.seen = set()            # 换回去的编号也要忘掉，之后可能再抽到
            self._clear()
            self._take(now, max(0, total - count) if total else 0)
            self._keep()
        elif fresh:
            self.joined_late = self.late = True
            self._take(now, max(0, total - count) if total else 0)
            self._keep()
        else:
            new = {u: c for u, c in now.items() if u not in self.seen}
            self._keep()
            self.new, self.gone = new, gone
            self.played = list(plays[len(self.plays):]) if plays is not None else []
            self._infer()
        self.seen |= set(now)
        self.now, self.ended = now, bool(ended)

    def _ahead_note(self, d, u, exp):
        """记录提前到达的明细；同一张牌一进一出（如洗回又立刻抽回）时直接抵消。"""
        if u is not None:
            hit = next((i for i, (d0, u0, _e0) in enumerate(self.ahead) if u0 == u and d0 == -d), None)
            if hit is not None:
                self.ahead.pop(hit)
                return
        if self.early:
            self.ahead.append((d, u, exp))

    def event(self, kind, n, cards):
        """一条记录：cards 是 [(编号, 底牌)]。"""
        for u, c in cards:
            if c:
                self.known[u] = c
        if self.count is None or not self.ended:             # 换牌还没结束：状态行会按手牌重新算
            return
        # 这条说的是刚才那份状态，还是马上要来的那份？进手牌的牌已经在手上、回牌库的牌已经不在 = 刚才那份；反过来是下一份；
        # 看不出来（全爆掉了、塞牌、刚洗回去又抽到）就跟上一条一样
        show = [u in self.now for u, _c in (cards[:n] if kind == 'Card' else cards if kind != 'DeckList' else [])
                if kind == 'CardBack' or u not in self.back]
        if show and kind != 'CardBack':
            self.early = not any(show)
        elif show:
            self.early = all(show)
        if self.early:
            self._keep()                                     # 刚才那份已经算完了，推断的结果定下来
        else:
            self._undo()                                     # 有明细了：刚才的推断推翻，明细没说到的再推断
        for i, (u, c) in enumerate(cards):
            if kind in ('CardBack', 'DeckList'):
                was_back = u in self.back
                self._return(u, c)
                if not was_back:
                    self._ahead_note(+1, u if kind == 'CardBack' else None, False if kind == 'CardBack' else None)
            else:
                was_off = u in self.off
                self._draw(u, c)
                self.seen.add(u)
                if not was_off:
                    self._ahead_note(-1, u if (kind == 'DeckSelect' or i < n) else None, True if (kind == 'DeckSelect' or i < n) else None)
        self._keep()
        if not self.early:
            self._infer()

    def foe_plays(self):
        """(对手打出过的底牌, 有没有对手的记录)。"""
        if self.foe is not None:
            return self.foe, True
        return self.oppo.played, self.oppo.hand is not None or bool(self.oppo.played)

    def boosted(self, n, cards=None, skills=()):
        """发动了 n 次增幅；或手上能增幅的牌 {编号: (底牌, 次数)}；或自己发动的技能编号。"""
        if skills:
            self.boost.skill(skills)
        elif cards is None:
            self.boost.add(n)
        else:
            self.boost.hand(cards)

    def other(self, kind, nums, cards):
        self.oppo.feed(kind, nums, cards)

    def play(self, plays):
        add = plays[len(self.plays):]
        self.plays = plays
        self.boost.play(add, self.joined_late)
        if not self.deck or self.count is None:
            return
        if self.joined_late:
            # 中途开始记：之前打出去的牌只能从出牌清单补
            short = self._over()
            self.unseen += max(0, short - self._take({-1 - i: c for i, c in enumerate(plays)}, short))
            self.joined_late = False
            self._keep()
        elif add and not self.played and self.ended:
            self._undo()                                     # 国服的出牌清单在状态后面：知道打了哪张再推断一次
            self.played = list(add)
            self._infer()

    def exact(self):
        return bool(self.deck) and (self.count is None or not self._over())


class Live:
    """跟着日志往后读。card_of_hash(HashId) → 底牌或 None；base_of(卡号) → 底牌（闪卡、欢迎卡、初始卡组副本都归到普通卡）。"""

    CHUNK = 16 << 20

    def __init__(self, card_of_hash, base_of):
        self.card_of_hash, self.base_of = card_of_hash, base_of
        self.rules = None                # 哪些牌、哪些技能会发动增幅（Boost）
        self.results = []                # 打完的对局，由 take() 取走（战绩用）
        self.reset()

    def reset(self):
        self.pos, self.key = 0, None
        self.deck = None                 # {'code', 'url', 'mode', 'cls', 'cards': Counter, 'order', 'unknown'}
        self.decks = {}                  # 卡组码 → 这次开游戏见过的卡组（最近的在最后）
        self.battle = None
        self.log, self.hands, self.lib = [], [], {}      # 这局到现在的内容、换牌阶段的手牌、确定来自牌库的牌
        self.new_deck = False            # 选了卡组、还没开打
        self.over = False                # 这局的输赢已经记过
        self.cr = None                   # 这局天梯结算的 (战前CR, 战后CR, 评级)
        self.name = ''                   # 刚写出来的卡组名，属于下一行卡组链接
        self.mark = hashlib.sha1()       # 上一局结束以后的状态行：里面有每张牌的编号，用来认是不是同一局
        self.rev = 0

    def poll(self, path):
        """读日志新增的部分。游戏重开（日志换了新的）就从头来。返回有没有变化。"""
        try:
            st = os.stat(path)
        except OSError:
            return False
        key = (st.st_ino, int(st.st_ctime))
        if st.st_size < self.pos or (self.key and key != self.key):
            rev = self.rev
            self.reset()
            self.rev = rev + 1
        self.key = key
        if st.st_size == self.pos:
            return False
        rev = self.rev
        with open(path, 'rb') as fp:
            while True:                       # 一段一段读：日志出错时可能有好几 GB，别整个读进内存（2026-12-20）
                fp.seek(self.pos)
                data = fp.read(self.CHUNK)
                full = len(data) == self.CHUNK
                cut = data.rfind(b'\n') + 1  # 最后一行可能还没写完，留到下次
                if full and not cut:
                    cut = len(data)           # 一整段都没有换行：不是我们写的行，跳过
                self.pos += cut
                self.feed(data[:cut].decode('utf-8', 'replace'))
                if not full:
                    break
        return self.rev != rev

    def feed(self, text):
        for line in text.splitlines():
            glued = not line.startswith(_HEADS) and ('PlayCardAlly ' in line or 'PlayCardOppo ' in line or ' Field' in line) and _GLUED.search(line)
            if glued:
                line = glued.group()
            if line.startswith('Hand '):
                m = _STATE.match(line)
                if m and glued:                  # 以前的版本不认这种行，算编号时也不能算进去
                    self._state(m)
                elif m:
                    self.mark.update(line.rstrip().encode('utf-8'))      # 编号存在战绩里，算法不能变：变了会把记过的局再记一遍
                    self._state(m)
            elif line.startswith(('Card', 'Deck')):
                m = _EVENT.match(line)
                if m and (m.group(1) == 'Card') == bool(m.group(2)):
                    self._event(m.group(1), int(m.group(2) or 0), [(int(u), int(c) and self.base_of(int(c))) for u, c in _PAIR.findall(m.group(3))])
            elif line.startswith(_NAMED):
                self.name = line[len(_NAMED):].strip()
            elif line.startswith('PlayCardAlly '):
                m = _ALLY.match(line)
                if m:
                    self._boosted(*m.groups())
                elif m := _RESULT.match(line):
                    self._result(int(m.group(1)), int(m.group(2)))
                elif m := _CR.match(line):
                    self.cr = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
            elif line.startswith('PlayCardOppo '):
                m = _OPPO.match(line)
                if m:
                    self._other(m.group(1), [int(x) for x in m.group(2).split()], m.group(3).split())
            elif line.startswith('PlayCard'):
                m = _PLAY.match(line)
                if m:
                    self._play([self.base_of(int(x)) for x in re.findall(r'\d+', m.group(1))])
            elif '/deck/detail/?hash=' in line:
                m = _DECK.search(line)
                if m:
                    self._deck(*m.groups())

    def _deck(self, mode, cls, cards):
        ids = [self.card_of_hash(x) for x in cards.split('.')[1:]]
        code = f'{mode}.{cls}{cards}'
        self.deck = {'code': code, 'url': PORTAL + code, 'mode': int(mode), 'cls': int(cls),
                     'cards': Counter(x for x in ids if x), 'order': ids, 'unknown': ids.count(None),
                     'pick': is_pick(int(mode), len(ids)), 'name': self.name}
        self.name = ''
        for old in [x for x in self.decks if x == code or pick_grew(x, code)]:
            del self.decks[old]              # 选牌选到一半的样子不留，不然会挤掉别的卡组
        self.decks[code] = self.deck
        while len(self.decks) > 40:
            del self.decks[next(iter(self.decks))]
        self.new_deck = True                 # 回到选卡组的界面了：下面再有对战就是新的一局
        self.rev += 1

    # ---------------------------------------------------------------- 输赢
    def _result(self, result, kind):
        """一局结束。没有状态行的（上一局已经记过、中途没看到这局）和无效对局不记。"""
        b, d = self.battle, self.deck
        cr, self.cr = self.cr, None
        if b is None or self.new_deck or self.over:
            return
        self.over = True
        key, self.mark = self.mark.hexdigest(), hashlib.sha1()
        if result in (1, 2):
            d = d if b.deck else None
            self.results.append({'key': key, 'won': result == 1, 'type': kind, 'first': bool(b.first), 'turn': b.turn,
                                 'deck': d['code'] if d else '', 'cls': d['cls'] if d else 0, 'pick': bool(d and d['pick']), 'name': d['name'] if d else '',
                                 'cr_before': cr[0] if cr else 0, 'cr_after': cr[1] if cr else 0, 'cr_grade': cr[2] if cr else 0})

    def take(self):
        got, self.results = self.results, []
        return got

    # ---------------------------------------------------------------- 这局用的是哪副
    def _fit(self, d):
        """见过的牌和这副卡组合不合：0 不合，1 合，2 连编号都对得上。有认不出的卡就不排除。"""
        lib = [self.hands[-1] - Counter(), Counter(self.lib.values())] if self.hands else [Counter(self.lib.values())]
        if any(h - d['cards'] for h in self.hands + lib) and not d['unknown']:
            return 0
        return 2 if deck_start(d['order'], self.lib) is not None else 1

    def _check_deck(self, drop=True):
        """最后显示的卡组不一定是这局用的（广场赛要登记好几副；有的入口读不到卡组，留着的是上一局的）：
        用起手的牌和抽到的牌对一遍，对不上就换成见过的卡组里对得上的；都对不上就当没读到，不拿错的来算
        （drop=False：打到后面了，只在另一副对得上时才换）。"""
        if not (self.hands or self.lib):
            return
        now = self._fit(self.deck) if self.deck else 0
        best = max(reversed(list(self.decks.values())), key=self._fit, default=None)
        got = self._fit(best) if best else 0
        if now and now >= got:
            return
        pick = best if got else None
        if not (pick or drop):
            return
        if pick is self.deck and (self.battle.deck or not pick):
            return
        self.deck = pick
        self.battle = Battle(pick['cards'], pick['order'], self.rules) if pick else Battle(None, None, self.rules)
        for fn, args in self.log:
            getattr(self.battle, fn)(*args)

    def _do(self, fn, *args):
        self.log.append((fn, args))
        getattr(self.battle, fn)(*args)

    def _start(self):
        d = self.deck
        self.battle = Battle(d['cards'], d['order'], self.rules) if d else Battle(None, None, self.rules)
        self.log, self.hands, self.lib = [], [], {}
        self.new_deck = self.over = False
        self.cr = None
        return self.battle

    def _state(self, m):
        count, turn, first, ended = (int(m.group(i)) for i in range(1, 5))
        hand, field = ({int(u): self.base_of(int(c)) for u, c in _PAIR.findall(m.group(i))} for i in (5, 6))
        b = self.battle
        if b is None or self.new_deck or (b.ended and not ended) or turn < b.turn or (
                self.over and (not ended or turn != b.turn or count != b.count or not set(hand.items()) <= set(b.now.items()))):
            b = self._start()
        opening = not ended or (b.count is not None and not b.ended)
        self._do('state', count, turn, first, ended, hand, field)
        if opening:                          # 换牌阶段（和刚换完）的手牌全来自牌库
            self.hands.append(Counter(hand.values()))
            self.lib.update(hand)
            self._check_deck()
        self.rev += 1

    def _event(self, kind, n, cards):
        b = self.battle
        if b is None or self.new_deck:
            return
        if kind != 'CardBack' and kind != 'DeckList' and b.ended:
            self.lib.update({u: c for u, c in cards if u not in b.extra and u not in b.seen and c})
        self._do('event', kind, n, cards)
        if kind == 'Card':
            self._check_deck(False)
        self.rev += 1

    def _boosted(self, n, words, skills):
        if self.battle is None or self.new_deck:
            return
        if n:
            self._do('boosted', int(n))
        elif skills:
            self._do('boosted', 0, None, [int(x) for x in skills.split()])
        else:
            got = [w.split('/') for w in words.split()]
            self._do('boosted', 0, {_number(u): (self.base_of(_number(c)), int(k)) for u, c, k in got})
        self.rev += 1

    def _other(self, kind, nums, words):
        """对手那边的一条。张数、牌数和这种记录对不上的（日志被截断）不要。"""
        if self.battle is None or self.new_deck:
            return
        need = {'Hand': (1, 0), 'Card': (2, None), 'PlayCard': (0, 1), 'DestroyCard': (0, None), 'CardBack': (0, None), 'CardDetail': (0, 1), 'EvolveHandCard': (1, 1)}[kind]
        if len(nums) != need[0] or need[1] not in (None, len(words)):
            return
        ids = [[_number(x) for x in w.split('/', 1)] for w in words]
        self._do('other', kind, nums, [(u, c and self.base_of(c)) for u, c in ids])
        self.rev += 1

    def _play(self, plays):
        b = self.battle
        if b is None or (self.new_deck and not plays) or plays[:len(b.plays)] != b.plays:
            self._start()                    # 清单变短或对不上：新的一局
        self._do('play', plays)
        self.rev += 1
