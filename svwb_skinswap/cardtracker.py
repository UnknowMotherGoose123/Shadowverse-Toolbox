# -*- coding: utf-8 -*-
"""记牌器（2026-12-18）：从游戏日志 Player.log 里读自己的卡组、出牌和当前状态，算牌库还剩哪些牌。

日志是 hotfix._tracker_bodies 那个补丁让游戏写的，只有自己这边的：
  …/deck/detail/?hash=<赛制>.<职业>.<HashId>.<HashId>…      选好卡组（匹配界面、练习、结算页再匹配、2Pick）
  Hand <牌库张数> <回合> <先手> <换牌结束> <编号>/<卡号> … Field <编号>/<卡号> …     每次更新时的状态
  PlayCard, CardId = 10124110, CardId = 10244110           本局到现在打出的牌（整份，按打出顺序）
HashId 是主数据 CardMaster 第 12 列，闪卡和普通卡相同，同一张卡有几张就写几次。

牌库剩余怎么算：服务器只给牌库还剩几张，不给内容。每张牌有自己的编号，新编号出现时：牌库少了几张就认几张是抽上来的
（优先编号小的——整副卡组开局时先编号，效果生成的排在后面），其余当效果生成的，不扣。牌库少了却没看到新牌（被破坏、
爆牌）记进 unseen；牌库多了就是有牌洗回去。算出来的张数和游戏给的对不上时 exact 为假，界面上标「约」。
"""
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


class Battle:
    """一局：deck 是 {底牌: 张数}（底牌 = 普通卡号），空的表示没读到卡组。"""

    def __init__(self, deck):
        self.deck = Counter(deck or {})
        self.out = {}                    # 编号 → 底牌：已经离开牌库的
        self.seen = set()                # 见过的编号（手牌、场上）
        self.hand = {}
        self.plays = []
        self.count = None                # 游戏给的牌库张数
        self.turn, self.first, self.ended = 0, None, False
        self.unseen = 0                  # 离开牌库但没看到是哪张
        self.joined_late = False         # 打到一半才开始记（重连、中途打开）

    def remaining(self):
        return self.deck - Counter(self.out.values())

    def _take(self, ids, n):
        """ids（{编号: 底牌}）里最多 n 张算作从牌库出来的，返回认了几张。"""
        left, got = self.remaining(), 0
        for uid in sorted(ids):
            if got >= n:
                break
            if left[ids[uid]] > 0:
                left[ids[uid]] -= 1
                self.out[uid] = ids[uid]
                got += 1
        return got

    def state(self, count, turn, first, ended, hand, field):
        now = {**field, **hand}
        total = sum(self.deck.values())
        if not ended or (not self.ended and self.count is not None):
            # 换牌阶段：换回去的牌又在牌库里，所以每次按当前手牌重新算
            self.out, self.unseen, self.seen = {}, 0, set()      # 换回去的编号也要忘掉，之后可能再抽到
            self._take(now, max(0, total - count) if total else len(now))
        elif self.count is None:
            self.joined_late = True
            self._take(now, max(0, total - count) if total else len(now))
        else:
            less = self.count - count
            new = {u: c for u, c in now.items() if u not in self.seen}
            if less > 0:
                self.unseen += less - self._take(new, less)
            elif less < 0:
                # 洗回牌库的：之前在手上、现在不见了，也不是刚打出去的
                gone = [u for u in self.hand if u in self.out and u not in now]
                for u in gone[:-less]:
                    del self.out[u]
                    self.seen.discard(u)
                self.unseen = max(0, self.unseen - max(0, -less - len(gone)))
        self.seen |= set(now)
        self.hand = dict(hand)
        self.count, self.turn, self.first, self.ended = count, turn, bool(first), bool(ended)

    def play(self, plays):
        self.plays = plays
        if self.joined_late and self.deck and self.count is not None:
            # 中途开始记：之前打出去的牌只能从出牌清单补
            short = sum(self.remaining().values()) - self.count - self.unseen
            self.unseen += max(0, short - self._take({-1 - i: c for i, c in enumerate(plays)}, short))
            self.joined_late = False

    def exact(self):
        return bool(self.deck) and (self.count is None or sum(self.remaining().values()) - self.unseen == self.count)


class Live:
    """跟着日志往后读。card_of_hash(HashId) → 底牌或 None；base_of(卡号) → 底牌（闪卡、欢迎卡、初始卡组副本都归到普通卡）。"""

    def __init__(self, card_of_hash, base_of):
        self.card_of_hash, self.base_of = card_of_hash, base_of
        self.reset()

    def reset(self):
        self.pos, self.key = 0, None
        self.deck = None                 # {'code', 'url', 'mode', 'cls', 'cards': Counter, 'unknown'}
        self.battle = None
        self.new_deck = False            # 选了卡组、还没开打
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
        with open(path, 'rb') as fp:
            fp.seek(self.pos)
            data = fp.read()
        cut = data.rfind(b'\n') + 1          # 最后一行可能还没写完，留到下次
        self.pos += cut
        rev = self.rev
        self.feed(data[:cut].decode('utf-8', 'replace'))
        return self.rev != rev

    def feed(self, text):
        for line in text.splitlines():
            if line.startswith('Hand '):
                m = _STATE.match(line)
                if m:
                    self._state(m)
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
                     'cards': Counter(x for x in ids if x), 'unknown': ids.count(None)}
        self.new_deck = True                 # 回到选卡组的界面了：下面再有对战就是新的一局
        self.rev += 1

    def _start(self):
        self.battle = Battle(self.deck['cards'] if self.deck else None)
        self.new_deck = False
        return self.battle

    def _state(self, m):
        count, turn, first, ended = (int(m.group(i)) for i in range(1, 5))
        hand, field = ({int(u): self.base_of(int(c)) for u, c in _PAIR.findall(m.group(i))} for i in (5, 6))
        b = self.battle
        if b is None or self.new_deck or (b.ended and not ended) or turn < b.turn:
            b = self._start()
        b.state(count, turn, first, ended, hand, field)
        self.rev += 1

    def _play(self, plays):
        b = self.battle
        if b is None or (self.new_deck and not plays) or plays[:len(b.plays)] != b.plays:
            b = self._start()                # 清单变短或对不上：新的一局
        b.play(plays)
        self.rev += 1
