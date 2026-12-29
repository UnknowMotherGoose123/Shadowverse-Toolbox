"""界面后台「换目录、等游戏关闭、替换途中改设置、载入坏配置」的自测（2026-12-25 审查复现过的）。

用两份迷你游戏目录和真的后台，不开窗口、不联网，数据只写在系统临时目录下 svwb_ 开头的文件夹里。
用法：python tools/test_server_state.py        （全部通过退出码 0）
"""
import json
import lzma
import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_minigame as mini  # noqa: E402
from svwb_skinswap import checkup, core_base, gamefs, phonedirs, server, server_config, server_content, server_tasks, server_tracker, updates  # noqa: E402

check = mini.check
OTHER = str(mini.OTHER)
GAME = {'name': None}               # 假装在运行的游戏进程


def running(*_a, **_k):
    return GAME['name']


def make(data):
    b = server.Backend(data, demo=True)
    b.quit_event.set()              # 停掉查游戏进程的线程，要用时再自己开
    time.sleep(0.2)
    b.demo, b.quit_event = False, threading.Event()
    b._found_dirs = lambda *a, **k: {}
    b.keep_fps = b._backup_game_logs = lambda *a, **k: None
    return b


def wait(b, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        if not b.task and not b.loading:
            return b.state()
        time.sleep(0.05)
    raise SystemExit('等了太久，任务还没做完')


def fails(fn, *a, **k):
    try:
        fn(*a, **k)
    except server.ApiError as ex:
        return str(ex)
    return ''


def card_name(b, files):
    from svwb_skinswap import core
    mm = core.MasterMemory(mini.read(b.sw, files, core.MASTER_NAME))
    return {r[0]: r[1] for r in mm.table('MasterTextLabel')}[f'CN_{OTHER}']


def test_during(b, files):
    print('[替换途中改设置]')
    b.set_names({OTHER: '旧名'})
    real, done = b._progress, []

    def progress(k, n, text):
        real(k, n, text)
        if '写入' in text and not done:
            done.append(1)
            b.set_names({OTHER: '新名'})
    b._progress = progress
    b.apply()
    st = wait(b)
    b._progress = real
    check(done and card_name(b, files) == '旧名' and st['namesApplied'] == {OTHER: '旧名'} and st['dirty'], '记的是真正写进去的，提示还有改动')
    check(b.check()['need'], '点「检查」也说还没替换')
    b.apply()
    wait(b)
    check(card_name(b, files) == '新名' and not b.check()['need'], '再替换一次就换上了')


def test_partial(b, files, game):
    print('[只替换一部分时，别的项被游戏冲掉了]')
    b.set_custom_cards = None
    b.cfg['swaps'] = [[mini.SKIN_A, mini.SKIN_B]]
    b.cfg['sleeves'] = [[mini.SLEEVE_A, mini.SLEEVE_B]]
    b.apply()
    wait(b)
    h, disk, _e = files[f'Prefabs/LeaderSkin/vs_{mini.SKIN_A}']
    with open(b.sw._path(h), 'wb') as fp:
        fp.write(disk)
    b.apply([f'sleeve:{mini.SLEEVE_A}'])
    wait(b)
    check(b.health['need'] and b.health['game'], '还提示游戏更新冲掉了替换')
    b.apply()
    wait(b)
    check(not b.health['need'], '全部替换好就不提示了')


def test_exit(b, files):
    print('[刚关掉游戏就点替换]')
    b._check_after_exit = lambda: seen.append('检查')
    b.refresh_meta, refresh = lambda: seen.append('索引'), b.refresh_meta
    seen = []
    GAME['name'] = 'game.exe'
    quit_event = b.quit_event
    b.quit_event = threading.Event()
    b.quit_event.wait = lambda s, real=b.quit_event.wait: real(0.3)
    t = threading.Thread(target=b._watch_game, daemon=True)
    t.start()
    end = time.time() + 5
    while not b.sw.hold_meta and time.time() < end:
        time.sleep(0.05)
    check(b.running and b.sw.hold_meta and '正在运行' in fails(b.apply), '（前提）游戏开着时不能替换')
    seen.clear()
    GAME['name'] = None
    b._require_idle()
    check(not b.sw.hold_meta, '马上读新的资源索引，不用旧的')
    end = time.time() + 5
    while '索引' not in seen and time.time() < end:
        time.sleep(0.05)
    check('索引' in seen, '退出后的收尾照样做')
    b.quit_event.set()
    t.join(5)
    b.quit_event, b.refresh_meta = quit_event, refresh
    del b._check_after_exit


def test_switch(b, one, two):
    print('[换游戏目录]')
    GAME['name'] = 'game.exe'
    b.can_wait = True
    b.when_closed('wait', 'revert')
    check(b.pending, '（前提）记下了「游戏关闭后还原」')
    before = mini.tree(two), mini.tree(one)
    b.set_game_dir(two)
    wait(b)
    check(not b.pending and any('取消了' in x['text'] for x in b.logs), '待办取消，写明原因')
    GAME['name'] = None
    b.gone_rounds, b.gone_since = 9, 0
    b.pending = {'kind': 'revert', 'label': '还原', 'since': 0, 'persist': os.path.join(one, 'Fake_Data', 'Persistent'), 'clear_plan': True,
                 'groups': None, 'closing': False}
    b._run_pending()
    check(not b.task and (mini.tree(two), mini.tree(one)) == before, '就算还留着，也不会做到另一个游戏上')

    real = server_config.SkinSwapper

    def slow(*a, **k):
        b.task = {'kind': 'apply', 'label': '替换', 'started': time.time()}
        return real(*a, **k)
    server_config.SkinSwapper = slow
    old = b.sw
    try:
        why = fails(b.set_game_dir, one)
    finally:
        server_config.SkinSwapper = real
        b.task = None
    check('替换' in why and b.sw is old and b.cfg['game_dir'] == two, '换到一半开始了替换：这次不换目录')

    print('[皮肤列表]')
    gate = threading.Event()
    old.catalogue = lambda: (gate.wait(10), (_ for _ in ()).throw(RuntimeError('旧目录读失败')))[1]
    b._start_catalogue(False)
    b.set_game_dir(one)
    gate.set()
    wait(b)
    time.sleep(0.2)
    check(not b.game_error and b.skins, '上一个目录读失败，不影响现在这个')
    cat, real.catalogue = real.catalogue, lambda self: (_ for _ in ()).throw(RuntimeError('读不出来'))
    try:
        b.set_game_dir(two)
        wait(b)
        check(b.game_error and not b.skins, '新目录读失败：不留着上一个的皮肤')
    finally:
        real.catalogue = cat
    b._start_catalogue(False)
    wait(b)
    check(not b.game_error and b.skins, '重读成功后错误提示去掉')


def test_scan(b):
    print('[核对别的 Mod 改过的文件]')
    fs, sw = gamefs.FS, b.sw
    gate, asked = threading.Event(), []
    sw.foreign_scan = lambda *a, **k: (asked.append(1), gate.wait(10), [])[2]
    ver, b.foreign_checked = b.skins_ver, None
    b._start_catalogue(False)
    end = time.time() + 20
    while time.time() < end and not (asked and b.skins_ver > ver):
        time.sleep(0.02)
    time.sleep(0.2)
    d = b.skins_payload()
    check(asked and not d['loading'] and d['skins'] and b.foreign_checked is None, '还在核对时，皮肤列表已经能显示')
    gate.set()
    while time.time() < end and b.foreign_checked is None:
        time.sleep(0.02)
    check(b.foreign_checked, '核对完照样记下结果')
    del sw.foreign_scan

    cache = os.path.join(sw.state_dir, f'verify_cache_{os.path.basename(sw.backup_dir)}.json')
    fresh = lambda: server_config.SkinSwapper(b.cfg['game_dir'], b.data_dir, log=lambda *a, **k: None)      # noqa: E731
    reads, real, hook = [], fs.read, {}

    def read(p):
        raw = real(p)
        reads.append(os.path.basename(p))
        if hook.get('fn'):
            hook['fn'](p)
        return raw
    fs.read = read

    def scan(again=True, **k):
        if again and os.path.exists(cache):
            os.remove(cache)
        one = fresh()
        one._rows()
        del reads[:]
        return one.foreign_scan(**k), list(reads)
    try:
        found, all_files = scan()
        check(found == [] and len(all_files) >= 4 and len(set(all_files)) == len(all_files), f'每个文件读一次（{len(all_files)} 个）')
        turns = iter([False, True, False])
        found, got = scan(busy=lambda: next(turns, False))
        check(found == [] and sorted(got) == sorted(all_files), '读之前忙、转眼又空闲：没读过的不算数，回头再读')
        with open(cache, encoding='utf-8') as fp:
            saved = json.load(fp)
        old = {h: [c[0], c[1], h != all_files[1]] for h, c in saved.items() if h}         # v2.7.9 的格式，有一条误报
        old[all_files[2]] = 'x'
        with open(cache, 'w', encoding='utf-8') as fp:
            json.dump(old, fp)
        found, got = scan(again=False)
        check(found == [] and sorted(got) == sorted(all_files[1:3]), f'旧版留下的误报和坏条目重新核对，别的不用重读 {got}')
        check(scan(again=False) == ([], []), '    第二次直接用新结果')
        one = fresh()
        one._rows()
        asked, key = [], fs.stat_key
        fs.stat_key = lambda p: (os.path.basename(p) in all_files and asked.append(p), key(p))[1]
        try:
            got = one.foreign_scan(stop=lambda: True)
            early = len(asked)
            one.foreign_scan(stop=lambda: len(asked) >= 2)
        finally:
            del fs.stat_key
        check(got is None and early == 0 and len(asked) == 2, f'一开始就要停：一个文件都不查；查到一半要停：不再往下查 {early} {len(asked)}')

        got, first = scan(stop=lambda: len(reads) >= 2)
        rest_found, rest = scan(again=False)
        check(got is None and len(first) == 2 and rest_found == [] and sorted(first + rest) == sorted(all_files), '中途关掉：下次接着没核对的做')

        busy, idle_reads, target = threading.Event(), [], {}

        def job(p):
            """读第二个文件时开始了替换，把它和第一个都写成别的内容；过一会儿换回来。"""
            if len(reads) != 2 or target:
                return
            target.update({x: real(x) for x in (p, sw._path(reads[0]))})
            busy.set()
            for x in target:
                fs.write_atomic(x, b'changed')

            def finish():
                time.sleep(0.8)
                idle_reads.append(len(reads))
                for x, raw in target.items():
                    fs.write_atomic(x, raw)
                busy.clear()
            threading.Thread(target=finish, daemon=True).start()
        hook['fn'] = job
        found, _ = scan(busy=busy.is_set)
        hook.clear()
        check(idle_reads == [2] and found == [], f'替换时停下来，做完接着核对，不误报 {idle_reads} {found}')

        p = sw._path(all_files[1])
        raw = real(p)
        fs.write_atomic(p, raw[:-1] + bytes([raw[-1] ^ 1]))
        found, _ = scan()
        check([x[0] for x in found] == [all_files[1]], '真的被改过的照样认得出来')
        hook['fn'] = lambda x: x == p and real(p) != raw and fs.write_atomic(p, raw)
        found, _ = scan()
        hook.clear()
        check(found == [], '读的时候刚好换回了原版：再核对一次，不误报')
        fs.write_atomic(p, raw)
    finally:
        del fs.read


def test_reload(b):
    print('[同一个目录连着读两次列表]')
    sw, good = b.sw, b.sw.catalogue()
    autos, keep = [], b.auto_check
    b.auto_check = lambda allow_apply=False: autos.append(allow_apply)
    b._written = lambda: True
    try:
        for late in ('读到旧列表', '出错'):
            gate, calls = threading.Event(), []

            def catalogue():
                calls.append(1)
                if len(calls) > 1:                                   # noqa: B023
                    return list(good)
                gate.wait(10)                                        # noqa: B023
                if late == '出错':                                   # noqa: B023
                    raise RuntimeError('旧的一次出错')
                return good[:1]
            sw.catalogue = catalogue
            del autos[:]
            b._start_catalogue(True)
            while not calls:
                time.sleep(0.01)
            b._start_catalogue(False)
            wait(b)
            gate.set()
            end = time.time() + 20
            while time.time() < end and not autos:
                time.sleep(0.02)
            time.sleep(0.5)
            check(len(b.skins) == len(good) and not b.game_error and not b.loading, f'前一次后读完、{late}：不盖掉后一次的结果')
            check(autos == [True], f'    前一次要做的自动检查由后一次做，只做一遍 {autos}')
    finally:
        b.auto_check = keep
        del sw.catalogue, b._written


def test_lost_record(tmp):
    """替换记录丢了又替换一次：改过的主数据不能当成原版（2026-12-27 反馈：皮肤原名变成替换后的名字，全部还原也回不去）。"""
    print('[替换记录丢了]')
    from svwb_skinswap import core
    game, made = os.path.join(tmp, 'lost'), []
    mini.make_game(game)
    clean = mini.tree(game)
    want = {}

    def new(name):
        b = make(os.path.join(tmp, name))
        made.append(b)
        b.set_game_dir(game, auto_check=False)
        wait(b)
        b.cfg['swaps'] = [[mini.SKIN_A, mini.SKIN_B]]
        return b

    def names(b):
        b._start_catalogue(False)
        wait(b)
        return {s['id']: s['name'] for s in b.skins if s['id'] in (str(mini.SKIN_A), str(mini.SKIN_B))}

    def run(b, what):
        try:
            what()
        except server.ApiError as ex:
            return str(ex)
        wait(b)
        time.sleep(0.1)
        return ''.join(x['text'] for x in b.logs if x['level'] == 'error')
    try:
        a = new('lost_a')
        want.update(names(a))
        check(not run(a, a.apply) and names(a) == want and len(set(want.values())) == 2, '（前提）正常替换，列表仍显示原名')
        b = new('lost_b')
        dirty = mini.tree(game)
        why = run(b, b.apply)
        check('导入之前的替换记录' in why and mini.tree(game) == dirty and (b.foreign_info or {}).get('elsewhere'), f'另一个数据目录有记录：先不替换，给出导入按钮 {why}')
        check('导入之前的替换记录' in run(b, lambda: b.apply_only([f'skin:{mini.SKIN_A}'])), '    只替换选中的也一样')
        b.foreign_info = None
        b._start_task('apply', '自动更新', lambda: b._do_apply(b._engine_swaps()))
        wait(b)
        check(mini.tree(game) == dirty, '    自动替换也一样')
        run(b, b.import_elsewhere)
        check(names(b) == want, '    导入后显示原名')
        b.logs.clear()
        check(not run(b, b.apply), '    导入后可以替换')
        run(b, lambda: b.revert(False))
        check(mini.tree(game) == clean, '    全部还原后和最初一样')

        run(a, a.apply)
        for d in ('lost_a', 'lost_b'):                                      # 旧记录彻底没了
            for f in os.listdir(os.path.join(tmp, d)):
                if f.startswith('state_'):
                    os.remove(os.path.join(tmp, d, f))
        shutil.rmtree(a.sw.backup_dir)
        c = new('lost_c')
        h = c.sw._rows()[core.MASTER_NAME]['h']
        check(names(c) == want, '旧记录彻底没了：能取到官方原版，照样显示原名')
        keep, c.sw._fetch_original = c.sw._fetch_original, lambda row: None
        c.sw._drop_caches()
        dirty = mini.tree(game)
        why = run(c, c.apply)
        check('记录丢了' in why and mini.tree(game) == dirty and h not in c.sw.state.get('files', {}), f'    取不到原版：不替换，说明原因 {why[-60:]}')
        c.sw._fetch_original = keep
        c.logs.clear()
        check(not run(c, c.apply) and names(c) == want, '    取得到：照常替换')
        row = c.sw._rows()[core.MASTER_NAME]

        def backup():
            with open(c.sw._backup_path(h), 'rb') as fp:
                return fp.read()
        check(c.sw._verify(row, backup()), '    存下的备份是官方原版')

        # v2.7.9 及以前已经把改过的存成了备份
        with open(c.sw._path(h), 'rb') as fp:
            raw = fp.read()
        with open(c.sw._backup_path(h), 'wb') as fp:
            fp.write(raw)
        rec = c.sw.state['files'][h]
        for k in ('backup_sha', 'backup_stat'):
            rec.pop(k, None)
        c.sw._save_state()
        d = new('lost_c')
        check(names(d) == want, '备份早就存错了：列表显示原名')
        with open(d.sw._backup_path(h), 'rb') as fp:
            bad = fp.read()

        def full(*_a):
            raise OSError(28, 'No space left on device')
        d.sw._write_backup = full
        got = d.sw.heal_master()
        d.sw._rows = full
        got = got, d.sw.heal_master()
        del d.sw._write_backup, d.sw._rows
        check(got == ('lost', '') and backup() == bad, f'    磁盘满、索引读不了：不报错，原来的备份不动 {got}')
        run(d, lambda: d.revert(False))
        with open(d.sw._path(h), 'rb') as fp:
            check(d.sw._verify(row, fp.read()) and names(d) == want, '    全部还原换回官方原版')
    finally:
        for b in made:
            b.quit_event.set()


def test_foil_left(tmp):
    """主数据里留着以前的卡面异画、游戏代码却没打补丁：卡面只剩卡框（2026-12-30 国际服反馈，天噬三恶·莱特欧芙）。"""
    print('[主数据里留着以前的卡面异画]')
    from svwb_skinswap import core, core_run
    card, plain, foil = 11044110, 110441100, 710441110
    game, made, patched = os.path.join(tmp, 'foil'), [], []
    files = mini.make_game(game)
    clean = mini.tree(game)
    real_call = core_run.filememo.call

    def call(name, fn, *a, **k):
        if 'card' in k:
            patched.append(k['card'])
            return {}, [], []
        return real_call(name, fn, *a, **k)

    def new(name, art, official=True):
        b = make(os.path.join(tmp, name))
        made.append(b)
        b.set_game_dir(game, auto_check=False)
        wait(b)
        b.cfg['card_art'] = art
        if not official:
            b.sw._fetch_original = lambda row: None
            b.sw._drop_caches()
        return b

    def run(b, what):
        del patched[:]
        what()
        wait(b)
        time.sleep(0.1)
        return ''.join(x['text'] for x in b.logs if x['level'] == 'error')

    def shown(b):
        mm = core.MasterMemory(mini.read(b.sw, files, core.MASTER_NAME))
        return {r[0]: r[2] for r in mm.table('CardMaster')}[card]

    def lose():
        """替换记录和备份都没了，游戏里的主数据还是改过的。"""
        for d in os.listdir(tmp):
            if d.startswith('foil_'):
                shutil.rmtree(os.path.join(tmp, d), ignore_errors=True)
    core_run.filememo.call = call
    try:
        own = lambda raw: core.SkinSwapper._own_skins(raw) or core.SkinSwapper._foil_left(raw)      # noqa: E731
        for f in sorted(os.listdir(core.NATIVE_MASTER_DIR)):
            with open(os.path.join(core.NATIVE_MASTER_DIR, f), 'rb') as fp:
                check(not own(lzma.decompress(fp.read())), f'官方主数据 {f[:8]} 不会被当成改过的')
        a = new('foil_a', [card])
        check(not run(a, a.apply) and shown(a) == foil and patched == [True], '（前提）选了异画：主数据和代码补丁都写了')
        with open(a.sw._path(files[core.MASTER_NAME][0]), 'rb') as fp:
            check(own(fp.read()), '只改过卡面的主数据认得出来')
        a.quit_event.set()
        lose()

        for name, art, names in (('foil_b', [card], {}), ('foil_c', [], {OTHER: '新名'})):
            b = new(name, art, official=False)
            b.cfg['names'] = names
            err = run(b, b.apply)
            what = '已经取消了异画、改了别的' if names else '还选着异画'
            check(not err and shown(b) == foil and patched == [True], f'取不到官方原版、{what}：照常替换，代码补丁也要打上 {patched} {err}')
            check(not b.check()['need'], '    替换完不再提示设置有变化')
            b.quit_event.set()
            lose()
        d = new('foil_d', [], official=False)
        run(d, lambda: d.revert(False))
        check(any('只剩卡框' in x['text'] for x in d.logs), '    取不到官方原版时全部还原：提醒卡面可能只剩卡框')
        d.quit_event.set()
        lose()

        e = new('foil_e', [])
        check(not run(e, e.apply) and shown(e) == plain, '取得到官方原版：取消异画后变回原来的卡面')
        run(e, lambda: e.revert(False))
        check(mini.tree(game) == clean, '    全部还原后和最初一样')
    finally:
        core_run.filememo.call = real_call
        for b in made:
            b.quit_event.set()


def test_profiles(b):
    print('[坏的配置方案]')
    load = lambda name: b.profile_action({'action': 'load', 'name': name})      # noqa: E731
    b.set_names({OTHER: '好名字'})
    b.profile_action({'action': 'save', 'name': '好的'})
    for i, data in enumerate(({'sleeves': [1]}, {'card_art': ['abc']}, {'swaps': [['1001']]}, {'classic': 5}, {'names': [1]}, {'mods': [3]},
                              {'swaps': [['1001', '1002', 7]]}, {'card_style': 'x', 'avatar': [[1]]}, {'custom_cards': {'1': 3}}, {'ui': []},
                              {'stages': {'1': []}}, {'card_faces': [[1]]}, {'classic_adjust': {'1': 2}}, {'sleeve_fx': {'c1_1': []}},
                              {'stage_swaps': {'a': 'b'}}, {'pet_show': [1]}, {'foil_scenes': [[1]]})):
        name = f'坏{i}'
        why = fails(b.profile_action, {'action': 'import', 'file': {'kind': 'profile', 'name': name, 'data': data}}) or fails(load, name)
        ok = True
        try:
            b.state()
            b.profiles()
            b._sync_sw(b.sw)
        except Exception as ex:
            ok, why = False, repr(ex)
        check(ok, f'{data}：导入、载入后界面照常能用{"（" + why + "）" if why else ""}')
    real = server_config.clean_profile
    server_config.clean_profile = lambda d: d
    try:
        load('好的')
        cfg = json.dumps(b.cfg, sort_keys=True)
        items = b._load_profiles() + [{'name': '漏网', 'data': {'sleeves': [1]}}]
        b._save_profiles(items)
        why = fails(load, '漏网')
        with open(b.cfg_path, encoding='utf-8') as fp:
            disk = json.load(fp)
        core_base.take_schema(disk)             # 存盘时多写的格式版本，不算设置
        disk = json.dumps(disk, sort_keys=True)
        check('没有载入' in why and json.dumps(b.cfg, sort_keys=True) == cfg == disk, '载入出错：设置和配置文件都退回原样')
    finally:
        server_config.clean_profile = real
    with open(b._profiles_path(), 'w', encoding='utf-8') as fp:
        json.dump([{'name': '坏', 'data': {'classic': 5}}, {'name': '好', 'data': {}}], fp)
    check([p['name'] for p in b.profiles()['profiles']] == ['坏', '好'], '以前存进去的坏配置不再让方案页打不开')


def test_phone(b, one):
    print('[手机：别的 Cygames 游戏]')
    opened = []
    b.is_phone, b._reopen_phone_dir = lambda: True, opened.append
    uma, svwb = ('/storage/emulated/0/Android/data/' + p + '/files' for p in ('jp.co.cygames.umamusume', 'com.netease.yzs'))
    scan, phonedirs.scan = phonedirs.scan, lambda: [{'pkg': 'com.netease.yzs', 'dirs': [svwb]}]
    isdir, server_config.gamefs.LocalFS.isdir = server_config.gamefs.LocalFS.isdir, lambda self, p: True
    try:
        check(fails(b.set_game_dir, uma) and opened == [svwb], '选中赛马娘时改去打开影之诗')
        phonedirs.scan = lambda: []
        check('没有找到影之诗' in fails(b.set_game_dir, uma) and len(opened) == 1, '没有影之诗时说明原因')
    finally:
        phonedirs.scan, server_config.gamefs.LocalFS.isdir = scan, isdir
        del b.is_phone, b._reopen_phone_dir


def test_images(b, tmp):
    print('[清理图片、清空方案]')
    pics = os.path.join(b.data_dir, 'custom_cards')
    os.makedirs(pics, exist_ok=True)

    def item(name):
        open(os.path.join(pics, name), 'wb').close()
        return {OTHER: {'cid': OTHER, 'fit': 'cover', 'normal': {'file': name, 'sha1': name}}}
    b.cfg['custom_cards'], other = item('a.png'), os.path.join(b.data_dir, 'state_other.json')
    with open(other, 'w', encoding='utf-8') as fp:
        json.dump({'custom_cards': item('b.png')}, fp)
    item('c.png')
    b._prune_custom_card_files()
    check(sorted(os.listdir(pics)) == ['a.png', 'b.png'], '另一个游戏里正用着的图片留着，没人用的清掉')
    with open(other, 'w', encoding='utf-8') as fp:
        fp.write('{坏')
    item('c.png')
    b._prune_custom_card_files()
    check(len(os.listdir(pics)) == 3, '另一个游戏的记录读不了：这次不清')
    os.remove(other)

    def full():
        raise OSError(28, '空间不足')
    b._save_cfg = full
    try:
        b._clear_plan()
    except OSError:
        pass
    del b._save_cfg
    check(os.path.isfile(os.path.join(pics, 'a.png')), '清空方案时存不进去：图片没有先删掉')
    b._save_cfg()

    png = 'data:image/png;base64,iVBORw0KGgo='
    b.set_background({'data': png})
    real, b_open = open, []

    def no_space(p, mode='r', *a, **k):
        if 'ui_bg' in str(p) and 'w' in mode:
            b_open.append(p)
            raise OSError(28, '空间不足')
        return real(p, mode, *a, **k)
    server_content.open = no_space
    try:
        b.set_background({'data': 'data:image/jpeg;base64,/9j/4AAQ'})
    except OSError:
        pass
    finally:
        del server_content.open
    check(b_open and os.path.isfile(os.path.join(b.data_dir, 'ui_bg.png')), '换背景图时磁盘满：原来的背景还在')


def test_packs(b):
    print('[坏的数据包、删掉的卡背 Mod]')
    bad = os.path.join(b.data_dir, 'bad.svpack')
    with open(bad, 'wb') as fp:
        fp.write(b'x')
    b.cfg.update(classic_pack=bad, classic=[[mini.SKIN_A, '1']], sleeve1_pack=bad)
    n = len(b.logs)
    for _ in range(3):
        b.state()
    check(sum('数据包读不了' in x['text'] for x in list(b.logs)[n:]) <= 2, '同一个坏包只报一次')
    before = mini.tree(b.cfg['game_dir'])
    why = fails(b.apply)
    wait(b)
    check('数据包读不了' in why and mini.tree(b.cfg['game_dir']) == before, '方案里选了一代、数据包坏了：不替换也不还原，说明原因')
    b._start_task('apply', '自动更新', lambda: b._do_apply(b._engine_swaps()))
    check('数据包读不了' in str(wait(b)['result']) and mini.tree(b.cfg['game_dir']) == before, '自动更新也一样')
    b.cfg.update(classic_pack='', classic=[], sleeve1_pack='')
    b.cfg['sleeves'] = [[mini.SLEEVE_A, 'mod:m_gone'], [mini.SLEEVE_B, mini.SLEEVE_A]]
    check(b._drop_missing_images() == 1 and b.cfg['sleeves'] == [[mini.SLEEVE_B, mini.SLEEVE_A]], '卡背 Mod 已经删了：去掉那一组')
    b.cfg['sleeves'] = []


def test_auto(b):
    print('[自动检查]')
    started, b.running = [], None
    b._start_task, b._needs_update = lambda *a, **k: started.append(a[0]), lambda s: (True, '替换方案有变化')
    b.cfg['swaps'] = [[mini.SKIN_A, mini.SKIN_B]]
    b.sw.update_reasons = lambda s: []
    try:
        b._cfg_trouble = '配置坏了'
        b.auto_check()
        check(not started, '配置坏了、用的是上一份：只提示，不自动替换')
        b._cfg_trouble = ''
        b.auto_check()
        check(started == ['apply'], '（对照）平常照样自动替换')
    finally:
        del b._start_task, b._needs_update, b.sw.update_reasons
    b.env_problem = {'level': 'danger', 'text': '配置坏了'}
    b._set_env_problem('warn', '空间不够')
    check(b.env_problem == {'level': 'danger', 'text': '配置坏了。空间不够'}, '两个问题一起提示')
    b.env_problem = None

    def busy():
        raise PermissionError(13, 'Permission denied', r'D:\game\dat\AB\ABCD.svwbtmp')
    b._start_task('restore', '恢复', busy)
    text = wait(b)['result']['summary']
    check('ABCD 正被别的程序占用' in text and 'Errno' not in text, f'文件被占用时说人话：{text[:40]}')

    print('[资源索引变了]')
    calls, b._start_catalogue = [], lambda auto: calls.append(auto)
    try:
        b._index_seen = b._index_new = None
        for _ in range(3):
            b._watch_index(False)
        check(not calls, '没变不动')
        touch = lambda t: os.utime(b.sw.meta, (t, t))       # noqa: E731
        touch(1.7e9)
        b._watch_index(False)
        touch(1.71e9)
        b._watch_index(False)
        check(not calls, '还在变：等写完')
        b.task = {'label': '替换'}
        b._watch_index(False)
        check(not calls, '正在替换：先不管')
        b.task = None
        b._watch_index(False)
        b._watch_index(False)
        check(calls == [True], '不再变了：重新读一次')
        touch(1.72e9)
        b._watch_index(True)
        b._watch_index(False)
        b._watch_index(False)
        check(calls == [True], '游戏自己改的不重复查')
    finally:
        del b._start_catalogue


def test_fps(b, one, two):
    print('[120 帧开关各服分开]')
    real, server_config.game_kind = server_config.game_kind, lambda p: 'intl' if str(p) == two else 'cn' if p else None
    try:
        b.set_game_dir(one)
        wait(b)
        b.cfg['fps120'] = True
        b.set_game_dir(two)
        wait(b)
        check(not b.cfg.get('fps120'), '国服开过，切到没开过的国际服：不算开着')
        b.set_game_dir(one)
        wait(b)
        check(b.cfg.get('fps120') is True, '切回来还是开着')
    finally:
        server_config.game_kind = real
    seen = []
    info = {'state': '120', 'needCap': True}
    keep = server_tracker.fps.enable_120, server_tracker.fps.game_running
    server_tracker.fps.enable_120, server_tracker.fps.game_running = lambda *a, **k: seen.append(b.task), lambda *a: None
    b.refresh_fps = lambda: info
    try:
        server.Backend.keep_fps(b)
        check(seen and seen[0] and not b.task, '手机补「降发热」时占住任务')
    finally:
        server_tracker.fps.enable_120, server_tracker.fps.game_running = keep
        del b.refresh_fps
        b.cfg['fps120'] = None


def test_log_lines():
    print('[体检认日志]')
    t = '[2026-12-25 01:02:03] '
    got = [bool(checkup._APPLY_RE.match(t + x)) for x in ('[ok] 替换完成：6 个资源', '[warn] 替换完成：6 个资源 · 1 项没换成',
                                                          '[warn] 还原了 5 个条目，还有 1 个没能还原', '[info] 替换完成了吗')]
    check(got == [True, True, True, False], '有没换成、没还原完的也算替换过')


def main(tmp):
    updates._request = mini.no_network
    server.game_running = running
    for m in (server_config, server_tasks):
        m.game_running = running
    one, two = os.path.join(tmp, 'one'), os.path.join(tmp, 'two')
    files = mini.make_game(one)
    mini.make_game(two)
    b = make(os.path.join(tmp, 'data'))
    try:
        b.set_game_dir(one)
        wait(b)
        test_during(b, files)
        test_partial(b, files, one)
        test_exit(b, files)
        test_switch(b, one, two)
        test_scan(b)
        test_reload(b)
        test_lost_record(tmp)
        test_foil_left(tmp)
        test_profiles(b)
        test_phone(b, one)
        test_images(b, tmp)
        test_packs(b)
        test_auto(b)
        test_fps(b, one, two)
        test_log_lines()
    finally:
        b.quit_event.set()


if __name__ == '__main__':
    os.makedirs(mini.TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_state_', dir=mini.TMP_ROOT)
    os.environ['SVWB_KNOWN_DIRS'] = os.path.join(tmp, 'known_dirs.json')
    for k in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        os.environ[k] = tmp
    mini.remote.download = mini.no_network
    try:
        main(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('\n全部通过' if not mini.FAILS else f'\n{len(mini.FAILS)} 项没通过')
    sys.stdout.flush()
    os._exit(1 if mini.FAILS else 0)          # 后台线程可能还在收尾，不等它们
