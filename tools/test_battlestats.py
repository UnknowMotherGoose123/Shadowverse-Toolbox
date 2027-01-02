"""战绩的自测（svwb_skinswap/battlestats.py、cardtracker 的输赢、server_record.py）：用编的游戏日志走一遍。
用法：python tools/test_battlestats.py        （全部通过退出码 0，不需要游戏）"""
import json
import os
import shutil
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from svwb_skinswap import battlestats, server_record, server_system  # noqa: E402
from svwb_skinswap.cardtracker import Live  # noqa: E402

FAILS = []
H = {f'c{i:03d}': 10000010 + i * 10 for i in range(60)}
CARDS = list(H.values())


def check(ok, what):
    print('  ✓' if ok else '  ✗', what)
    if not ok:
        FAILS.append(what)


def live():
    return Live(H.get, lambda c: c // 10 * 10)


def deck(name, first, cls=3, size=40, mode=1):
    """选好卡组时写的两行；第 first 张卡起，每种放 3 张（双选 30 张）。"""
    ids = [f'c{first + i // 3:03d}' for i in range(size)]
    return f'PlayCardAlly DeckList {name} \n  UnityEngine.Debug:Log(Object)\nhttps://x/deck/detail/?hash={mode}.{cls}.{".".join(ids)}\n'


def state(turn, ended, uids, first, side=1):
    hand = ''.join(f' BattleCardUnique({u})/Card({CARDS[first + (u - 3) // 3]})' for u in uids)
    return f'Hand {36 - turn} {turn} {side} {ended}{hand} Field\n'


def battle(uids, first, result, kind=102, side=1, turns=3):
    """一局：换牌、打几个回合、结算。uids：起手四张的编号（每局不一样）。"""
    return (state(0, 0, uids, first, side) + ''.join(state(t, 1, uids, first, side) for t in range(1, turns + 1))
            + f'PlayCardAlly Battle {result} {kind} \n' + state(turns, 1, uids, first, side))


def test_live():
    print('[从日志认输赢]')
    x = live()
    x.feed(deck('快攻', 0) + battle((3, 9, 14, 20), 0, 1))
    r = x.take()
    check(len(r) == 1 and r[0]['won'] and r[0]['name'] == '快攻' and r[0]['cls'] == 3 and r[0]['type'] == 102 and r[0]['first'] and r[0]['turn'] == 3, '赢一局：卡组名、职业、类型、先手、回合')
    check(not x.take(), '取走以后不重复给')
    x.feed(battle((4, 10, 15, 21), 0, 2, side=0) + battle((5, 11, 16, 22), 0, 3) + battle((6, 12, 17, 23), 0, 1, 1002))
    r = x.take()
    check([(g['won'], g['first'], g['type']) for g in r] == [(False, False, 102), (True, True, 1002)], '接着打：输的记成输，无效对局不记')
    x.feed('PlayCardAlly Battle 1 102 \n')
    check(not x.take(), '同一局写了两次结果：只算一次')
    x.feed(state(0, 0, (7, 13, 18, 24), 0) + 'PlayCardAlly Battle x\nPlayCardAlly Battle\n')
    check(not x.take(), '残缺的行不要')
    x.feed(deck('增幅法', 0) + state(0, 0, (8, 14, 19, 25), 0) + state(5, 1, (8, 14, 19, 25), 0)
           + 'PlayCardAlly Class 1712 1730 2 \nPlayCardAlly Battle 1 102 \n')
    rcr = x.take()
    check(len(rcr) == 1 and rcr[0]['cr_before'] == 1712 and rcr[0]['cr_after'] == 1730 and rcr[0]['cr_grade'] == 2, '天梯 CR 分与评级读取正确')
    x.feed(state(0, 0, (9, 15, 20, 26), 0) + state(4, 1, (9, 15, 20, 26), 0) + 'PlayCardAlly Battle 2 102 \n')
    rno = x.take()
    check(len(rno) == 1 and rno[0]['cr_after'] == 0, '上一局的 CR 分不会串到下一局')
    junk = 'CSysThread::CSysThread :thread 159'
    hand = (10, 16, 21, 27)
    plain = state(0, 0, hand, 0) + state(6, 1, hand, 0)
    x.feed(plain + junk + 'PlayCardAlly Class 1600 1582 1 \n\n' + junk + 'PlayCardAlly Battle 2 102 \n')
    rg = x.take()
    check(len(rg) == 1 and not rg[0]['won'] and (rg[0]['cr_before'], rg[0]['cr_after'], rg[0]['cr_grade']) == (1600, 1582, 1), '引擎日志没换行、粘在 CR 行和输赢行前面：照样认得')
    y = live()
    y.feed(state(0, 0, hand, 0) + junk + state(3, 0, hand, 0) + state(6, 1, hand, 0) + 'PlayCardAlly Battle 2 102 \n')
    check(y.take()[0]['key'] == rg[0]['key'], '被粘住的状态行不算进对局编号：和以前的版本一样')
    x = live()
    x.feed('PlayCardAlly Battle 1 102 \n' + deck('快攻', 0) + 'PlayCardAlly Battle 1 102 \n')
    check(not x.take(), '没看到对局：不记')
    x.feed(battle((3, 9, 14, 20), 20, 2))
    r = x.take()
    check(len(r) == 1 and not r[0]['deck'] and not r[0]['cls'], '手牌和读到的卡组对不上：这局不算在那副头上')


def test_store(tmp):
    print('[存下来、去重、汇总]')
    path, logs = os.path.join(tmp, 'battle_stats.json'), os.path.join(tmp, 'gamelogs')
    os.makedirs(logs)
    text = deck('快攻', 0) + battle((3, 9, 14, 20), 0, 1) + battle((4, 10, 15, 21), 0, 2) + deck('控制', 20, 5) + battle((3, 9, 14, 20), 20, 1)
    s, x = battlestats.Stats(path), live()
    cut = text.index('PlayCardAlly Battle 2')
    x.feed(text[:cut])
    check(s.add(x.take(), 1000) == 1, '边打边记')
    x.feed(text[cut:])
    check(s.add(x.take(), 2000) == 2, '后面的接着记')
    with open(os.path.join(logs, '20261231-200000_国服.log'), 'w', encoding='utf-8') as fp:
        fp.write(text + battle((5, 11, 16, 22), 20, 2))
    for name in ('20261231-210000_国服.log', '20261231-220000_国际服.log'):
        with open(os.path.join(logs, name), 'w', encoding='utf-8') as fp:
            fp.write('没有对局\n' if '国服' in name else text)
    made = []
    check(s.scan(logs, '国服', lambda: made.append(1) or live()) == 1, '退出后补读备份的日志：只多出没记过的那局')
    check(s.scan(logs, '国服', lambda: made.append(1) or live()) == 0 and len(made) == 1, '读过的、没有结算的日志不逐行读')
    v = battlestats.Stats(path).view()
    names = {d['name']: d for d in v['decks']}
    check(set(names) == {'快攻', '控制'} and names['控制']['clsName'] == '梦魇' and names['快攻']['code'].endswith('.c013'), '重开工具还在：两副卡组')
    check(all(len(g) == 9 and g[6] == 0 and g[7] == 0 and g[8] == 0 for g in v['games']), '旧记录无 CR 时 view 返回 9 项并补 0')
    won = [(v['decks'][g[1]]['name'], g[2]) for g in v['games']]
    check(sorted(won) == [('快攻', 0), ('快攻', 1), ('控制', 0), ('控制', 1)], '每局归到对的卡组')
    x = live()
    x.feed(deck('快攻', 1) + battle((3, 9, 14, 20), 1, 1) + deck('', 0, 2, 30, 60) + battle((3, 9, 14, 20), 0, 1) + deck('', 3, 2, 30, 60) + battle((3, 9, 14, 20), 3, 1))
    s.add(x.take(), 3000)
    v = s.view()
    count = {d['name']: sum(g[1] == i for g in v['games']) for i, d in enumerate(v['decks'])}
    check(count == {'快攻': 3, '控制': 2, '双选': 2} and not next(d for d in v['decks'] if d['pick'])['code'], '同名的改了牌还是一副；双选合在一起')
    x = live()
    x.feed(deck('CR卡组', 0) + state(0, 0, (11, 16, 21, 27), 0) + state(7, 1, (11, 16, 21, 27), 0)
           + 'PlayCardAlly Class 1680 1702 2 \nPlayCardAlly Battle 1 102 \n')
    s.add(x.take(), 3500)
    gv = [g for g in s.view()['games'] if g[0] == 3500]
    check(len(gv) == 1 and gv[0][6:9] == [1680, 1702, 2], '含 CR 分的对局正确存盘与返回')
    hand = (12, 17, 22, 28)
    old, log = deck('补分', 0) + state(0, 0, hand, 0) + state(7, 1, hand, 0), os.path.join(logs, '20270101-120000_国服.log')
    x = live()
    x.feed(old + 'PlayCardAlly Battle 2 102 \n')
    s.add(x.take(), 3600)
    with open(log, 'w', encoding='utf-8') as fp:
        fp.write(old + 'CSysThread::CSysThread :thread 159PlayCardAlly Class 1600 1582 1 \nPlayCardAlly Battle 2 102 \n')
    with open(path, encoding='utf-8') as fp:
        d = json.load(fp)
    d['logs'].append(os.path.basename(log))
    d.pop('cr_scan')                                     # v2.8.9 存的：日志读过了，这局没有 CR 分
    with open(path, 'w', encoding='utf-8') as fp:
        json.dump(d, fp)
    s, many = battlestats.Stats(path), len(d['games'])
    check(s.scan(logs, '国服', live) == 1 and [g[6:9] for g in s.view()['games'] if g[0] == 3600] == [[1600, 1582, 1]]
          and len(s.view()['games']) == many, '以前漏掉的 CR 分从备份的日志补上，不多记一局')
    check(battlestats.Stats(path).scan(logs, '国服', lambda: made.append(1) or live()) == 0 and len(made) == 1, '只重读一遍')
    s.clear()
    os.rename(os.path.join(logs, '20261231-200000_国服.log'), os.path.join(logs, '20261231-200001_国服.log'))
    check(not s.view()['games'] and s.scan(logs, '国服', live) == 0, '清空以后，备份的日志不会把它们读回来')

    print('[文件出问题]')
    with open(path, 'w', encoding='utf-8') as fp:
        fp.write('{坏的')
    s = battlestats.Stats(path)
    check(s.view()['games'] == [] and any('读不了的' in f for f in os.listdir(tmp)), '文件坏了：另存一份，从头记')
    real = battlestats.read_json
    battlestats.read_json = lambda p: (None, '占用', True)
    try:
        b = types.SimpleNamespace(_rec_stats=lambda s=battlestats.Stats(path): s)
        x = live()
        x.feed(text)
        check(server_record.RecordMixin._rec_add(b, x) == 0 and len(x.results) == 3, '文件被占用：不当成空的写，结果留着下次存')
    finally:
        battlestats.read_json = real
    check(server_record.RecordMixin._rec_add(b, x) == 3 and not x.results, '解除占用后补上')
    with open(path, encoding='utf-8') as fp:
        check(len(json.load(fp)['games']) == 3, '写进文件了')


def test_backend(tmp):
    print('[后台]')

    class B(server_record.RecordMixin):
        data_dir, demo, cfg, _trk_in = tmp, False, {'card_tracker': True}, (None, True, True)
        said = []

        def is_phone(self):
            return False

        def _tracker_installed(self):
            return self._trk_in[1]

        def _gamelogs_dir(self):
            return os.path.join(tmp, 'none')

        def log(self, text, level):
            self.said.append(text)
    log = os.path.join(tmp, 'Player.log')
    with open(log, 'w', encoding='utf-8') as fp:
        fp.write(deck('快攻', 0) + battle((3, 9, 14, 20), 0, 1))
    b = B()
    b.sw = types.SimpleNamespace(data_dir=tmp, is_intl=lambda: False, _rows=dict, game_log_path=lambda: log,
                                 tracker_cards=lambda: (H, lambda c: c // 10 * 10, {}))
    b._rec_poll()
    r = b.record()
    if os.name == 'nt':
        check(len(r['games']) == 1 and r['stage'] == 'partial', '游戏开着时读到一局；装的是旧补丁会说明')
        with open(log, 'a', encoding='utf-8') as fp:
            fp.write(battle((4, 10, 15, 21), 0, 2))
        b._rec_poll()
        check(len(b.record()['games']) == 2, '日志变长：只多出新的一局')
        b._rec_live = None
        b._rec_poll()
        check(len(b.record()['games']) == 2, '重开工具把日志从头读一遍：不重复')
    b._rec_logs()
    b.sw.tracker_cards = None
    b._gamelogs_dir = lambda: 1 / 0
    b._rec_logs()
    check(os.name != 'nt' or '没能补读' in b.said[-1], '补读出错不会让后台停下')
    b._trk_in = (None, False, False)
    check(b.record()['stage'] == 'install', '没装记牌器会说明')
    b.sw.is_intl = lambda: True
    check(b.record()['stage'] == 'intl' and not b._rec_on(), '国际服：只看以前记下的')
    check(not b.record_clear()['games'], '清空')
    b.sw = None
    check(b.record()['stage'] == 'nogame', '没选游戏目录')
    if os.name == 'nt':
        opened, real = [], os.startfile
        os.startfile = opened.append
        try:
            go = server_system.SystemMixin.open_path
            go(b, 'deck', '1.3.abcd.ef-_')
            for bad in (None, '', '1.3', '1.3.abcd&x=1', 'https://x/', '1.3.abcd\n'):
                try:
                    go(b, 'deck', bad)
                    opened.append(bad)
                except server_system.ApiError:
                    pass
        finally:
            os.startfile = real
        check(opened == ['https://shadowverse-wb.com/chs/deck/detail/?hash=1.3.abcd.ef-_'], '看卡组：只打开官方网站，别的地址不开')


if __name__ == '__main__':
    base = r'C:\Temp' if os.name == 'nt' else tempfile.gettempdir()
    os.makedirs(base, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_stats_', dir=base)
    try:
        test_live()
        for name, fn in (('store', test_store), ('backend', test_backend)):
            os.makedirs(os.path.join(tmp, name))
            fn(os.path.join(tmp, name))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.exit(1 if FAILS else 0)
