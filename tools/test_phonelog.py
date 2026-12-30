"""手机记牌器读系统日志的自测（svwb_skinswap/phonelog.py）：按 logcat 的真实格式编日志，模拟断线、游戏重开、双开、截断。

不需要手机、不需要游戏。用法：python tools/test_phonelog.py        （全部通过退出码 0）
"""
import ast
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from svwb_skinswap import core, phonelog, server, server_tracker  # noqa: E402
from svwb_skinswap.cardtracker import Live  # noqa: E402

FAILS = []


def check(ok, name):
    print(('  通过  ' if ok else '  失败  ') + name)
    if not ok:
        FAILS.append(name)


H = {f'c{i:03d}': 10000010 + i * 10 for i in range(60)}
HASH = {v: k for k, v in H.items()}
new = lambda: Live(H.get, lambda c: c // 10 * 10)                             # noqa: E731
url = lambda cards: 'https://x/index.phpchs/deck/detail/?hash=1.3.' + '.'.join(HASH[c] for c in cards)      # noqa: E731
play = lambda c: 'PlayCard' + ''.join(f', CardId = {x}' for x in c)           # noqa: E731


def hand(count, turn, end, cards, field=()):
    f = lambda d: ''.join(f' BattleCardUniqueId({u})/CardId({c})' for u, c in d)      # noqa: E731
    return f'Hand {count} {turn} 1 {end}{f(cards)} Field{f(field)}'


def battle(rnd, deck):
    """一局的日志：换牌、每回合抽一张打一张。"""
    order = rnd.sample(range(len(deck)), len(deck))
    lib = [(3 + i, deck[i]) for i in order]
    have, lib, plays, out = lib[:4], lib[4:], [], [url(deck), hand(36, 0, 0, lib[:4])]
    out += [play([]), hand(36, 0, 1, have)]
    for turn in range(1, 12):
        c = lib.pop()
        have.append(c)
        out += [f'Card 1 BattleCardUniqueId({c[0]})/CardId({c[1]})', hand(len(lib), turn, 1, have)]
        used = have.pop(rnd.randrange(len(have)))
        plays.append(used[1])
        out += [hand(len(lib), turn, 1, have), play(plays)]
    return out


def logcat(msgs, pid, t, rnd):
    """套上 logcat -v epoch 的前缀；常有好几条在同一毫秒，也夹着 Unity 的调用栈行。"""
    out = []
    for m in msgs:
        t += rnd.choice((0, 0, .001, .4))
        out.append((round(t, 3), f'{t:19.3f} {pid} {pid + 18} I Unity   : {m}'))
        if rnd.random() < .3:
            out.append((round(t, 3), f'{t:19.3f} {pid} {pid + 18} I Unity   : UnityEngine.Logger:Log(LogType, Object)'))
    return out, t + 1


def state(live):
    b = live.battle
    return (live.deck and live.deck['code'],
            b and (b.count, b.turn, b.first, b.ended, list(b.plays), dict(b.remaining()), b.exact(), b.unseen))


class Phone:
    """假装是手机：open 从指定时刻开始给日志，给到一半就断开；读完了就等着（和 logcat 一样不结束）。"""

    def __init__(self, rows, rnd, cut=True):
        self.rows, self.rnd, self.cut, self.asked, self.stops, self.w = rows, rnd, cut, [], 0, None

    def open(self, since):
        self.asked.append(since)
        rows = [r for t, r in self.rows if not since or t >= float(since)]
        r, w = os.pipe()
        self.w = w
        n = self.rnd.randint(1, max(1, len(rows))) if self.cut and len(self.asked) < 12 else len(rows)

        def feed():
            data = ('#1\n' + '\n'.join(rows[:n]) + f'\n#{n}\n').encode()
            try:
                while data:
                    k = self.rnd.randint(1, 5000)
                    os.write(w, data[:k])
                    data = data[k:]
                if n < len(rows):
                    self.stop(False)
            except OSError:
                pass
        threading.Thread(target=feed, daemon=True).start()
        return os.fdopen(r, 'rb')

    def stop(self, count=True):
        self.stops += count
        w, self.w = self.w, None
        if w is not None:
            os.close(w)


def wait(fn, sec=20):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.02)
    return False


def test_follow(tmp):
    print('[跟着日志读]')
    rnd = random.Random(7)
    deck = [c for c in list(H.values())[:14] for _ in range(3)][:40]
    deck2 = [c for c in list(H.values())[20:34] for _ in range(3)][:40]
    a, t = logcat(battle(rnd, deck) + battle(rnd, deck), 5000, 1734860498.0, rnd)
    late, _ = logcat([hand(9, 9, 1, [(1, deck[0])])], 5000, t + 90, rnd)            # 上一次的进程又冒出来一条
    last = battle(rnd, deck2)
    b, t2 = logcat(last, 6000, t, rnd)
    phone = Phone(a + b + late, rnd)
    phonelog.OPEN, phonelog.STOP = phone.open, phone.stop
    store = os.path.join(tmp, 'decks.json')
    tail, live = phonelog.Tail(store), new()
    tail.touch()
    want = new()
    want.feed('\n'.join(last))

    def done():
        tail.pump(live)
        return len(phone.asked) >= 2 and state(live) == state(want)
    ok = wait(done, 60)
    check(ok, f'断开 {len(phone.asked) - 1} 次、游戏重开过，结果和一次读完的一样')
    check(set(tail.count) <= phonelog.KINDS, 'Unity 的其它行不收')
    n = sum(m[1].split(' : ', 1)[-1].startswith(('Hand', 'Play', 'Card')) or 'deck/detail' in m[1] for m in a + b)
    got = sum(v for k, v in tail.count.items() if k in ('Hand', 'PlayCard', 'Card', '选卡组'))
    check(got == n, f'接着读时没有多记、漏记：{got} / {n} 条')
    check(all(x for x in phone.asked[1:]) and not phone.asked[0], '断开后从断的那一刻接着读')
    check(tail.unity > 0 and not tail.trouble(True), '有日志时不报读不到')
    again = new()
    tail.pump(again)
    check(state(again) == state(live), '主数据更新、换了解析对象时从头再给一遍')
    tail.stop()
    check(wait(lambda: not tail.thread) and phone.stops == 1, '小窗关了就停止读日志')

    # 重开工具：选卡组那一行已经被系统冲掉了，靠存着的卡组码认出来
    rows = [x for x in b if 'deck/detail' not in x[1]]
    phone = Phone(rows, rnd, cut=False)
    phonelog.OPEN, phonelog.STOP = phone.open, phone.stop
    tail, live = phonelog.Tail(store), new()
    check(len(tail.decks) == 2, '用过的两副卡组都存着')
    tail.touch()
    check(wait(lambda: tail.pump(live) and False or state(live) == state(want)), '重开工具后，没有选卡组的记录也认得出是哪副')
    tail.IDLE = 0.4
    tail.asked = 0
    tail._watch(tail.thread)
    check(tail.stopped and phone.stops == 1, '小窗很久没来要数据，自己停下')
    text = tail.report()
    check('Hand' in text and not any(k in text for k in HASH.values()) and '10000' not in text, f'诊断里只有条数：{text}')


def test_trouble(tmp):
    print('[读不到时]')

    def broken(_since):
        raise OSError('文件服务没有启动（Shizuku 没有运行）')
    slow, started = Phone([], random.Random(1), cut=False), threading.Event()

    def late(since):
        started.set()
        time.sleep(0.3)
        return slow.open(since)
    phonelog.OPEN, phonelog.STOP = late, slow.stop
    tail = phonelog.Tail(os.path.join(tmp, 'none.json'))
    tail.touch()
    thread = tail.thread
    started.wait(5)
    tail.stop()
    thread.join(5)
    check(not thread.is_alive() and slow.w is None and len(slow.asked) == 1, '刚打开就关掉：正在打开的那份日志也停掉')
    phonelog.OPEN, phonelog.STOP = broken, lambda: None
    tail = phonelog.Tail(os.path.join(tmp, 'none.json'))
    tail.touch()
    check(wait(lambda: 'Shizuku 没有运行' in tail.trouble(True)), '文件服务没启动：写明原因')
    tail.stop()
    tail = phonelog.Tail(os.path.join(tmp, 'none.json'))
    tail.stopped, tail.since = False, time.monotonic() - 30
    check('日志记录器' in tail.trouble(True) and not tail.trouble(False), '游戏开着却一条日志都没有：提示手机的日志设置')


def test_clock(tmp):
    print('[手机时间往回调、双开]')
    row = lambda t, pid, n: f'{t:.3f} {pid} {pid} I Unity   : Card 1 BattleCardUniqueId({n})/CardId(10000010)'      # noqa: E731
    tail = phonelog.Tail(os.path.join(tmp, 'clock.json'))
    for i in range(3):
        tail.line(row(5000 + i, 1, i))
    tail._replay = True                               # 断线后接着读，这时手机的时间已经调早了
    for i in range(5):
        tail.line(row(1000 + i, 1, 10 + i))
    check(len(tail.lines) == 8, f'时间调早以后的行照样收：{len(tail.lines)} / 8')
    tail._replay = True
    tail.line(row(1003, 1, 13))
    check(len(tail.lines) == 8, '真的重放还是去掉')
    tail.line(row(1010, 2, 20))
    tail.line(row(1011, 1, 21))
    check(tail.pid == 2, '双开：跟着后开的那个，先开的不混进来')
    tail.line(row(1011 + tail.QUIET, 1, 22))
    check(tail.pid == 1 and '(22)' in tail.lines[-1], '后开的关掉以后，换回先开的')
    tail.line(row(1012 + tail.QUIET, 2, 23))
    check(tail.pid == 1, '换回来以后也不会来回跳')


def test_cut():
    print('[出牌清单被截断]')
    ids = [10000010 + 10 * (i % 50) for i in range(300)]
    for cap in (1000, 1023, 4000):
        want, bad, prev = 0, [], []
        for n in range(len(ids)):
            line = play(ids[:n])[:cap]
            got = [int(x.split('= ')[1]) for x in phonelog.whole_plays(line).split(', ')[1:]]
            if got != ids[:len(got)] or got[:len(prev)] != prev or len(got) < min(n, cap // 19 - 1) - 1:
                bad.append(n)
            prev, want = got, max(want, len(got))
        check(not bad, f'上限 {cap} 字：没有残缺的卡号，清单只增不减（最多认 {want} 张）{bad[:5] or ""}')
    long9 = 'PlayCard' + ', CardId = 109241210' * 3
    check(phonelog.whole_plays(long9) == long9 and phonelog.whole_plays(play(ids[:80])) == play(ids[:80]), '没被截断的原样保留')
    check(phonelog.whole_plays('Card 1 a(3)/b(10000010)') == 'Card 1 a(3)/b(10000010)', '别的行不动')


def svapp_stop(backend):
    """跑手机外壳里的 svapp.stop_tracker（svapp 整个导入要安卓环境，这里只取这个函数）。"""
    with open(os.path.join(ROOT, 'android', 'app', 'src', 'main', 'python', 'svapp.py'), encoding='utf-8') as fp:
        tree = ast.parse(fp.read())
    fn = next(x for x in tree.body if getattr(x, 'name', '') == 'stop_tracker')
    env = {'_started': {'backend': backend}}
    exec(compile(ast.Module([fn], []), 'svapp.py', 'exec'), env)
    env['stop_tracker']()


def test_oppo(tmp):
    print('[对手的衍生牌]')
    rnd = random.Random(9)
    msgs = battle(rnd, [c for c in list(H.values())[:14] for _ in range(3)][:40])
    msgs += ['PlayCardAlly Card 2 ', 'PlayCardAlly Hand BattleCardUnique(3)/Card(10000010)/2 ', 'PlayCardOppo Card 1 2 BattleCardUnique(83)/Card(90031110) BattleCardUnique(84)/Card(90031110) ', 'PlayCardOppo Hand 5 ',
             'PlayCardOppo PlayCard BattleCardUnique(83)/Card(90031110) ', 'PlayCardOppo Hand 4 ']
    java = os.path.join(ROOT, 'android', 'app', 'src', 'main', 'java', 'io', 'github', 'svtoolbox', 'FileService.java')
    with open(java, encoding='utf-8') as fp:
        rule = fp.read().split('boolean trackerLine(', 1)[1].split('}', 1)[0]
    heads = re.findall(r'startsWith\("([^"]+)"\)', rule)
    check(all(m.startswith(tuple(heads)) for m in msgs if '/deck/detail/' not in m), f'安装包按行首挑日志，这些行都放得过去（{len(heads)} 种开头）')
    phone, live = Phone(logcat(msgs, 700, 1734860498.0, rnd)[0], rnd), new()
    phonelog.OPEN, phonelog.STOP = phone.open, phone.stop
    tail = phonelog.Tail(os.path.join(tmp, 'oppo.json'))
    tail.touch()

    def done():
        tail.pump(live)
        return live.battle and live.battle.oppo.hand == 4
    pick = [c for c in list(H.values())[20:30] for _ in range(3)]
    code = lambda n: 'https://x/index.phpchs/deck/detail/?hash=60.3' + ''.join('.' + HASH[c] for c in pick[:n])      # noqa: E731
    keep = phonelog.Tail(os.path.join(tmp, 'pick.json'))
    for x in [url([c] * 40) for c in list(H.values())[:9]] + [code(n) for n in range(0, 31, 2)]:
        keep._remember(x)
    check(len(keep.decks) == 10 and keep.decks[-1].endswith(code(30)[-40:]) and phonelog.Tail(keep.store).decks == keep.decks, '双选选牌时写的半成品不会把存着的卡组挤掉')
    check(wait(done) and live.battle.oppo.view() == ([(90031110, 1, True)], 0) and len(live.battle.plays) == 11 and live.battle.boost.view() == (2, False, [(10000010, 2)]), '断断续续地读也数得对，不影响自己的出牌')
    tail.stop()


def test_backend(tmp):
    print('[后台接口]')
    os.makedirs(os.path.join(tmp, 'data'))
    b = server.Backend(os.path.join(tmp, 'data'), demo=True)
    b.quit_event.set()
    live = new()
    installed = []
    sw = types.SimpleNamespace(is_intl=lambda: False, card_tracker=False, state={}, tracker_applied=lambda: True)
    b.demo, b.sw = False, sw
    b.is_phone = lambda: True
    b._tracker_installed = lambda: bool(installed)
    b._tracker_live = lambda: (live, {})
    phonelog.OPEN = phonelog.STOP = None
    st = b.tracker()
    check(st['stage'] == 'unsupported' and 'APK' in st['why'], '旧安装包：提示要装新版')
    try:
        b.tracker_install(True)
        check(False, '旧安装包不让装补丁')
    except server.ApiError as ex:
        check('APK' in str(ex) and not b.cfg.get('card_tracker'), '旧安装包不让装补丁')
    rnd = random.Random(3)
    msgs = battle(rnd, [c for c in list(H.values())[:14] for _ in range(3)][:40])
    phone = Phone(logcat(msgs, 700, 1734860498.0, rnd)[0], rnd, cut=False)
    phonelog.OPEN, phonelog.STOP = phone.open, phone.stop
    check(b.tracker()['stage'] == 'install' and not phone.asked, '没装补丁：先提示装，不读日志')
    installed.append(1)
    check(wait(lambda: (b.tracker().get('battle') or {}).get('turn') == 11), '装好后读得到对局')
    st = b.tracker()
    check(st['phone'] and st['total'] == 40 and st['count'] == 25 and len(st['plays']) == 11 and st['exact'], f'牌库 {st["count"]} / {st["total"]}，打出 {len(st["plays"])} 张')
    check('条' in b._tracker_report()[0], '导出的日志带手机记牌器的状态')
    b.tracker_stop()
    check(phone.stops == 1, '关掉小窗：停止读日志')
    del b._tracker_installed
    reads = [None, True]
    sw.data_dir, sw.tracker_applied, sw.tracker_partial = tmp, lambda: reads.pop(0), lambda: False
    real, server_tracker.hotfix.copies = server_tracker.hotfix.copies, lambda _d: ['View.bytes']
    try:
        st = b.tracker()
        check(st['stage'] == 'unsupported' and '读不出来' in st['why'] and b.tracker()['stage'] == 'unsupported' and len(reads) == 1,
              '游戏代码读不出来：说明原因，不催着装，也不会每次都重读')
        b._trk_in = b._trk_in[:3] + (time.monotonic() - 60,)
        check(b.tracker()['stage'] == 'ready', '过一会儿自己再看，读得到就恢复')
    finally:
        server_tracker.hotfix.copies = real
    wait(lambda: phone.w is not None)
    n = len(phone.asked)
    svapp_stop(b)
    time.sleep(1.6)
    check(len(phone.asked) == n and b._trk_tail.stopped, '小窗服务关掉时真的停下，不会当成断线又接着读')
    sw.is_intl = lambda: True
    check('国际服' in b.tracker()['why'], '手机国际服：说明用不了')
    want = types.SimpleNamespace(card_tracker=True, is_intl=lambda: False)
    real, os.name = os.name, 'posix'
    try:
        yes = core.SkinSwapper.tracker_wanted(want)
        phonelog.OPEN = None
        no = core.SkinSwapper.tracker_wanted(want)
    finally:
        os.name = real
    check(yes and not no, '手机上：新安装包才打记牌器补丁')
    h = types.SimpleNamespace(backend=types.SimpleNamespace(is_phone=lambda: True, phone_key='k', phone_armed=False), headers={})
    ok = server.Handler._phone_ok
    check(ok(h) and not ok(h, strict=True), '没有口令的请求拿不到牌（别的 App 也能连本机端口）')
    h.headers = {'Cookie': f'{server.PHONE_COOKIE}=k'}
    check(ok(h, strict=True), '工具自己的小窗带着口令，能拿到')


if __name__ == '__main__':
    base = r'C:\Temp' if os.name == 'nt' else tempfile.gettempdir()
    os.makedirs(base, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_phonelog_', dir=base)
    try:
        test_follow(tmp)
        test_trouble(tmp)
        test_clock(tmp)
        test_cut()
        test_oppo(tmp)
        test_backend(tmp)
    finally:
        phonelog.OPEN = phonelog.STOP = None
        shutil.rmtree(tmp, ignore_errors=True)
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.stdout.flush()
    os._exit(1 if FAILS else 0)
