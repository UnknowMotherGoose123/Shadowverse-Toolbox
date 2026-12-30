"""手机记牌器的数据来源：跟着游戏的系统日志（logcat）往后读（2026-12-21，v2.6.9）。

电脑上游戏把日志写进 Player.log；安卓没有这个文件，Unity 的 Debug.Log 写进系统日志，要 shell 身份才读得到。
安装包里的文件服务（FileService.trackerLog，经 Shizuku 启动）跟着读，只把记牌器补丁写的行送过来，格式是
    1734860498.361 23192 23210 I Unity   : Hand 31 3 1 1 …
另外每隔几秒有一行「#条数」（到现在一共见到多少条游戏日志）。这里去掉前缀，交给 cardtracker.Live，解析和电脑版同一套。

内容只放在内存里，不写进文件；只把用过的几副卡组的卡组码存在工具自己的目录：卡组只在选好时写一次日志，
系统日志空间很小、很快被冲掉，不存的话打到一半重开工具就不知道是哪副。
"""
import json
import os
import re
import threading
import time

from . import errlog
from .cardtracker import pick_grew

# 安装包（svapp.py）启动时换成真的：OPEN(从哪一刻开始, 空 = 全部) → 可逐行读的文件；STOP() 结束读取。旧安装包没有，保持 None
OPEN = None
STOP = None

_PRE = re.compile(r'^\s*(\d+\.\d+)\s+(\d+)\s+(\d+) [VDIWEF] Unity\s*: ?(.*)$')
KINDS = {'选卡组', 'Hand', 'PlayCard', 'Card', 'CardBack', 'DeckList', 'DeckSelect', 'PlayCardOppo', 'PlayCardAlly'}        # 见 cardtracker.py 开头
_DECK = '/deck/detail/?hash='
_PLAYS = re.compile(r'^PlayCard(?:, CardId = \d{8,}(?!\d))*')
_LAST = re.compile(r', CardId = \d+$')


def whole_plays(line):
    """出牌清单是整局的，越打越长；系统日志一条有长度上限，超了会从中间切断。去掉切断的最后一张：
    不去掉的话残缺的卡号会被当成另一张牌，或者整行认不出来。"""
    m = _PLAYS.match(line)
    out = m.group(0) if m else line
    n = len(line)
    if out == line.rstrip() and (990 <= n <= 1030 or n >= 3990):      # 正好停在常见的上限附近：末尾那个号可能也少了一位
        out = _LAST.sub('', out)
    return out


class Tail:
    IDLE = 300              # 小窗这么多秒没来要数据就不读了（小窗关了，或 App 被放到一边）
    KEEP = 8 << 20          # 内容超过这么多字，下次选卡组时丢掉前面的重新记
    DECKS = 10
    QUIET = 180             # 双开：正在记的那个这么多秒没动静，另一个还在打，就换过去

    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.thread = None
        self.asked = 0.0                 # 小窗上次来要数据
        self.stopped = True
        self.error = ''
        self.since = 0.0                 # 这次从什么时候开始读的
        self.unity, self._unity0 = 0, 0  # 见到多少条游戏日志
        self.pid, self.dead = None, set()
        self.gen, self.lines, self.size = 0, [], 0
        self.count, self.longest = {}, 0            # 各种行有几条、最长一条多长（诊断用，不含内容）
        self.t, self._t, self._at, self._replay = '', 0.0, set(), False
        self._fed = (None, 0, 0)
        self.decks = self._load()

    # ---------------------------------------------------------------- 卡组码
    def _load(self):
        try:
            with open(self.store, encoding='utf-8') as fp:
                d = json.load(fp)
            return [x for x in d if isinstance(x, str) and _DECK in x][-self.DECKS:]
        except (OSError, ValueError, TypeError):
            return []

    def _remember(self, line):
        line = 'x' + line[line.index(_DECK):]
        if self.decks and self.decks[-1] == line:
            return
        code = lambda x: x[x.index(_DECK) + len(_DECK):].strip()                 # noqa: E731
        try:
            keep = [x for x in self.decks if x != line and not pick_grew(code(x), code(line))]     # 双选选到一半的不占位置
        except ValueError:                        # 不是正常的卡组码
            keep = [x for x in self.decks if x != line]
        self.decks = keep[1 - self.DECKS:] + [line]
        try:
            tmp = self.store + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fp:
                json.dump(self.decks, fp)
            os.replace(tmp, self.store)
        except OSError:
            errlog.note()

    # ---------------------------------------------------------------- 开始、停止
    def touch(self):
        """小窗来要数据了：没在读就开始读。"""
        with self.lock:
            self.asked = time.monotonic()
            if self.thread and self.thread.is_alive() and not self.stopped:
                return
            self.stopped = False
            self.since = time.monotonic()
            self.thread = threading.Thread(target=self._run, name='tracker-log', daemon=True)
            self.thread.start()
            threading.Thread(target=self._watch, args=(self.thread,), name='tracker-watch', daemon=True).start()

    def stop(self):
        with self.lock:
            if self.stopped:
                return
            self.stopped, self.thread = True, None
        if STOP:
            try:
                STOP()
            except Exception:
                errlog.note()

    def _mine(self):
        return not self.stopped and self.thread is threading.current_thread()

    def _watch(self, thread):
        while thread.is_alive() and self.thread is thread:
            time.sleep(min(5, self.IDLE / 4))
            if self.thread is thread and time.monotonic() - self.asked > self.IDLE:
                self.stop()

    def _run(self):
        wait = 1
        while self._mine():
            got = self.unity
            try:
                with self.lock:
                    self._replay, self._unity0, since = bool(self.t), self.unity, self.t
                with OPEN(since) as fp:
                    if not self._mine():              # 正在打开时小窗关了：刚才那次停止没管到这一份
                        if self.stopped and STOP:
                            STOP()
                        return
                    self.error = ''
                    for raw in fp:
                        if not self._mine():
                            return
                        self.line(raw.decode('utf-8', 'replace').rstrip('\r\n'))
            except Exception as ex:
                self.error = str(ex).strip().splitlines()[0][:200] if str(ex).strip() else type(ex).__name__
                errlog.note()
            # 断了（Shizuku 停了、系统结束了 logcat）：过一会儿从断的地方接着读
            wait = 1 if self.unity > got else min(wait * 2, 15)
            end = time.monotonic() + wait
            while self._mine() and time.monotonic() < end:
                time.sleep(0.2)

    # ---------------------------------------------------------------- 一行
    def line(self, raw):
        if raw.startswith('#'):
            if raw[1:].isdigit():
                self.unity = self._unity0 + int(raw[1:])
            return
        m = _PRE.match(raw)
        if not m:
            return
        stamp, t, pid, msg = m.group(1), float(m.group(1)), int(m.group(2)), m.group(4)
        kind = '选卡组' if _DECK in msg else msg.split(' ', 1)[0].rstrip(',')
        if kind not in KINDS:
            return
        with self.lock:
            if self._replay and t < self._t - 60:     # 早了这么多不是重放，是手机的时间往回调过
                self._replay = False
            if self._replay:                          # 接着读时，断开那一刻的几行会再来一遍
                if t < self._t or (t == self._t and msg in self._at):
                    return
                self._replay = t == self._t
            if pid != self.pid:
                if pid in self.dead and t - self._t < self.QUIET:       # 双开的另一个，或已经关掉的那次
                    return                            # （现在这个很久没动静、那个还在打，就是关掉了后开的，换回去）
                self.dead.discard(pid)
                self.dead.add(self.pid)
                self.pid = pid
                self._fresh()
            if t != self._t:
                self.t, self._t, self._at = stamp, t, set()
            self._at.add(msg)
            self.longest = max(self.longest, len(raw))
            self.count[kind] = self.count.get(kind, 0) + 1
            if kind == '选卡组':
                self._remember(msg)
                if self.size > self.KEEP:
                    self._fresh()
            elif self.size > self.KEEP * 4:
                self._fresh()
            if kind == 'PlayCard':
                msg = whole_plays(msg)
            self.lines.append(msg)
            self.size += len(msg)

    def _fresh(self):
        """游戏重开了（或攒得太多）：从头记，先放上存着的卡组。"""
        self.gen += 1
        self.lines = list(self.decks)
        self.size = 0

    # ---------------------------------------------------------------- 给记牌器
    def pump(self, live):
        """把新来的行交给 cardtracker.Live；换了一次游戏（或换了 live）就从头给。"""
        with self.lock:
            who, gen, pos = self._fed
            if who is not live or gen != self.gen:
                live.reset()
                pos = 0
            new = self.lines[pos:]
            self._fed = (live, self.gen, len(self.lines))
        if new:
            live.feed('\n'.join(new))
        return bool(new)

    def trouble(self, running):
        """读不到时给用户看的原因；没问题返回 ''。"""
        if self.error:
            return f'读不到游戏日志：{self.error}'
        if running and not self.unity and not self.stopped and time.monotonic() - self.since > 20:
            return ('手机没有给出游戏的日志。请在系统的「开发者选项」里把「日志记录器缓冲区大小」调到 1M 或更大'
                    '（不能是「关闭」），重开游戏再试；有的手机还要打开「允许应用输出日志」一类的开关')
        return ''

    def report(self):
        """诊断用：只有条数和长度，不含牌和卡组。"""
        return (f'读取 {"已停" if self.stopped else "进行中"}，游戏日志 {self.unity} 条，'
                + '，'.join(f'{k} {v} 条' for k, v in sorted(self.count.items()))
                + f'，最长一条 {self.longest} 字，换过 {self.gen} 次，存着 {len(self.decks)} 副卡组'
                + (f'，错误：{self.error}' if self.error else ''))
