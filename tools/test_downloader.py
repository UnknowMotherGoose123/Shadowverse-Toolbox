"""资源下载工具（svwb_dl）的离线测试：自己造一个游戏目录和一个本机资源服务器，不碰真实游戏、不联网。"""
import base64
import http.server
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import xxhash

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svwb_dl import engine, gui, locate  # noqa: E402
from svwb_skinswap.crypto import xor_file  # noqa: E402

bad = 0


def check(name, ok, more=''):
    global bad
    bad += not ok
    print(('通过  ' if ok else '失败  ') + name, more if not ok else '')


def make(k, size):
    data = (f'{k}:'.encode() * (size // 3 + 9))[:size]
    return base64.b32encode(xxhash.xxh128_digest(data) + b'x').decode()[:26], data


def build(root):
    """造一个国服目录。返回 (游戏目录, {哈希: 内容}, 条目)。"""
    game = os.path.join(root, '游戏 100%#1', 'Shadowverse')
    per = os.path.join(game, 'MuMu模拟器x影之诗高清版_Data', 'Persistent')
    os.makedirs(os.path.join(per, 'dat'))
    rows, files = [], {}

    def add(name, size, g=4, s=0, h=None):
        hh, data = make(name, size)
        hh = h or hh
        files[hh] = data
        rows.append((name, g, size, engine.signed(xxhash.xxh64_intdigest(data)), hh, 0, s))
        return hh
    keys = {'big': add('Card/big', 3 * engine.MB), 'master': add('Master/mastermemory.bytes', 5000)}
    for i in range(60):
        add(f'Card/{i}', 1000 + i * 977)
    keys.update(cached=add('Card/cached', 7777), broken=add('Card/broken', 8888), ingame=add('Card/ingame', 9999),
                half=add('Card/half', 6666), flaky=add('Card/flaky', 4444), gone=add('Card/gone', 3333))
    keys['have'] = add('Card/have', 100, s=1)
    keys['code'] = add('Hotfix/Application.bytes', 100)
    keys['english'] = add('sound/en', 100, g=engine.EN_VOICE)
    keys['ondemand'] = add('sound/sty', 100, g=65536)
    add('//rootChs', 0, g=0, h='A' * 32)
    con = sqlite3.connect(os.path.join(per, 'meta'))
    con.execute('create table a (i integer primary key, n text, g integer, l integer, c integer, h text, k integer, s integer, e integer default 0)')
    con.executemany('insert into a (n,g,l,c,h,k,s) values (?,?,?,?,?,?,?)', rows)
    con.commit()
    con.close()
    return game, per, files, keys


def serve(files, keys):
    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_GET(self):
            h = self.path.rsplit('/', 1)[-1]
            seen[h] = seen.get(h, 0) + 1
            body, code = files.get(h, b''), 200
            if h == keys['gone']:
                body, code = b'no', 404
            elif h == keys['flaky'] and seen[h] == 1:
                body = b'z' * len(body)                  # 第一次给坏内容
            self.send_response(code)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def put(root, h, data):
    p = engine.stage_file(root, h)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as fp:
        fp.write(data)
    return p


def wait(cond, secs=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        time.sleep(0.02)
    return cond()


def test_locate(root, game):
    per = locate.find_persistent(game)
    for d in (game, os.path.dirname(per), per):
        check('三种层级都能认出游戏目录：' + os.path.basename(d), locate.kind(d) == 'cn' and locate.game_root(d) == game)
    intl = os.path.join(root, 'intl', 'ShadowverseWB_Data', 'Persistent')
    os.makedirs(intl)
    with open(os.path.join(intl, 'meta'), 'wb') as fp:
        fp.write(os.urandom(4096))
    check('国际服加密的索引能分出来', locate.kind(os.path.join(root, 'intl')) == 'intl')
    check('不是游戏的文件夹', locate.kind(root) is None)
    check('逐层扫描能找到', game in list(locate.deep_scan([root])))
    names = {'MuMu模拟器x影之诗高清版.exe': True, 'ShadowverseWB.exe': True, '影之诗资源下载工具.exe': False,
             '影之诗资源下载工具 (1).exe': False, 'Shadowverse-Toolbox.exe': False, '影之诗WB帧率工具.exe': False, 'explorer.exe': False}
    check('按进程名认游戏', all(locate._is_game_name(k) == v for k, v in names.items()))


def test_slow(e):
    e.rate, e.active = 96 * 10 * 1024, 96                # 每条连接平均只有 10 KB/s
    check('网速整体低时不反复换连接', not e._too_slow(200 * 1024, engine.MB * 9, 25))
    e.rate = 96 * 300 * 1024
    check('只有这条特别慢才换', e._too_slow(200 * 1024, engine.MB * 9, 25))
    e.rate = e.active = 0


def test_flow(game, per, files, keys):
    meta, stage = os.path.join(per, 'meta'), os.path.join(game, engine.STAGE)
    put(stage, keys['cached'], files[keys['cached']])
    put(stage, keys['broken'], b'\0' * 8888)                             # 大小对、内容坏（断电留下的）
    half = put(stage, keys['half'], b'') + '.tmp'
    os.replace(half[:-4], half)
    put(os.path.join(per, 'dat'), keys['ingame'], files[keys['ingame']])
    put(os.path.join(per, 'dat'), keys['have'], files[keys['have']])
    mine = os.path.join(stage, '别人的文件.txt')
    with open(mine, 'w') as fp:
        fp.write('x')
    plan = engine.Plan(game)
    got = {r[1] for r in plan.rows}
    check('只挑该下的', len(plan.rows) == 68 and not got & {keys[k] for k in ('have', 'code', 'english', 'ondemand')} and plan.code == 1,
          len(plan.rows))
    check('英文语音下过才一起下', any(r[4] == engine.EN_VOICE for r in engine.wanted(
        [*engine.read_rows(meta), ('sound/en2', 'B' * 26, 5, 0, engine.EN_VOICE, 1)])))
    srv, seen = serve(files, keys)
    try:
        engine.RETRY = 2
        e = engine.Engine(plan, 16, f'http://127.0.0.1:{srv.server_port}/a/Windows/')
        test_slow(e)
        e.start(16)
        check('下载能结束', wait(e.finished), (len(e.queue), e.active, e.last_error))
        check('只有服务器上没有的那个失败', [r[1] for r in e.failed] == [keys['gone']], e.failed)
        check('上次下好的不重下', keys['cached'] not in seen and keys['ingame'] not in seen)
        check('坏掉的缓存会重下', seen.get(keys['broken']) == 1)
        check('内容不对会重试', seen.get(keys['flaky']) == 2)
        check('进度和总数对得上', e.done_n == 67 and e.done_bytes == plan.total - 3333, (e.done_n, e.done_bytes))
    finally:
        srv.shutdown()
        srv.server_close()

    before = open(meta, 'rb').read()
    opened = [True]
    ins = engine.Installer(plan, e.good, running=lambda: opened[0])
    ins.start()
    check('游戏开着时等待', wait(lambda: ins.waiting, 5) and open(meta, 'rb').read() == before
          and not os.path.exists(engine.stage_file(os.path.join(per, 'dat'), keys['big'])))
    opened[0] = False
    check('游戏退出后自动装入', wait(lambda: not ins.busy) and ins.ok, ins.error)
    rows = engine.read_rows(meta)
    flag = {r[1]: r[5] for r in rows}
    ok = all(engine.file_sum(engine.stage_file(os.path.join(per, 'dat'), r[1])) == r[3] for r in rows if r[5] and r[1] != keys['have'])
    check('标成已下载的文件都在、内容都对', ok and sum(flag.values()) == 68, sum(flag.values()))
    check('没下成的和不该动的保持原样', not any(flag[keys[k]] for k in ('gone', 'code', 'english', 'ondemand')))
    check('装入数量', (ins.installed, ins.left) == (67, 1), (ins.installed, ins.left))
    check('备份就是原来的索引', open(ins.backup, 'rb').read() == before)
    check('临时文件清掉，别的文件不动', os.listdir(stage) == ['别人的文件.txt'], os.listdir(stage))
    check('没有留下半成品', sorted(os.listdir(per)) == ['dat', 'meta'], os.listdir(per))


def test_guard(game, per):
    """装入途中索引被改过、索引没写完：都不能换。"""
    meta = os.path.join(per, 'meta')
    plan = engine.Plan(game)
    ins = engine.Installer(plan, set(), running=lambda: False)
    os.utime(meta, ns=(1, 1))
    st = os.stat(meta)
    os.utime(meta)
    raw = open(meta, 'rb').read()
    try:
        ins._write_index(meta, [], st)
        ok = False
    except engine.Problem:
        ok = True
    check('索引被别人改过就不换', ok and open(meta, 'rb').read() == raw and sorted(os.listdir(per)) == ['dat', 'meta'])
    with open(meta + '-journal', 'wb') as fp:
        fp.write(b'x')
    ins.start()
    check('索引没写完时不装', wait(lambda: not ins.busy) and not ins.ok and '索引' in ins.error, ins.error)
    os.remove(meta + '-journal')
    row = plan.rows[0]
    ins.good.add(row[1])
    put(plan.stage, row[1], b'x' * row[2])
    check('等待装入时发生等长损坏，不写入游戏', ins._move_all([row]) == [])
    before = os.stat(meta)
    replace = os.replace
    attempts = []

    def busy(src, dst):
        attempts.append(dst)
        if len(attempts) == 1:
            os.utime(meta, ns=(before.st_atime_ns, before.st_mtime_ns + 2000000000))
            raise PermissionError('busy')
        return replace(src, dst)

    with patch.object(os, 'replace', busy), patch.object(time, 'sleep', lambda _: None):
        try:
            ins._write_index(meta, [row[:2]], before)
            ok = False
        except engine.Problem:
            ok = True
    check('重试前再次检查索引', ok and attempts == [meta] and open(meta, 'rb').read() == raw)


def test_interrupted_install(root):
    for cause in ('索引变化', '游戏启动', '目标变化', '用户取消'):
        game, per, files, _ = build(os.path.join(root, cause))
        plan = engine.Plan(game)
        plan.rows = plan.rows[:3]
        for _, h, *_ in plan.rows:
            put(plan.stage, h, files[h])
        moved = []
        move = engine.move
        ins = engine.Installer(plan, {r[1] for r in plan.rows}, running=lambda: cause == '游戏启动' and bool(moved))
        second = plan.rows[1][1]

        def interrupt(src, dst):
            move(src, dst)
            moved.append(dst)
            if cause == '索引变化':
                os.utime(plan.meta, ns=(1, 1))
            elif cause == '目标变化':
                put(os.path.join(per, 'dat'), second, b'other')
            elif cause == '用户取消':
                ins.stopping = True

        with patch.object(engine, 'move', interrupt):
            try:
                ins.install()
            except engine.Problem as ex:
                check(cause + '后停止提交并保留暂存', len(moved) == 1 and os.path.isfile(engine.stage_file(plan.stage, second)))
                check(cause + '后正确区分重新检查和直接重试',
                      isinstance(ex, engine.RecheckNeeded) == (cause in ('索引变化', '目标变化')))
            else:
                check(cause + '应中断', False)
        if cause == '目标变化':
            with open(engine.stage_file(os.path.join(per, 'dat'), second), 'rb') as fp:
                check('其他程序写入的目标保持原样', fp.read() == b'other')
        else:
            retry = engine.Installer(plan, ins.good, running=lambda: False)
            retry.install()
            check(cause + '重试时复用已移动的文件', retry.installed == 3 and retry.left == 0)


def test_probe_interval(root):
    """搬大量文件时不逐个查进程，提交索引前一定再查一次。"""
    game, per, files, _ = build(os.path.join(root, 'probe'))
    plan = engine.Plan(game)
    plan.rows = plan.rows[:3]
    for _, h, *_ in plan.rows:
        put(plan.stage, h, files[h])
    calls = []
    ins = engine.Installer(plan, {r[1] for r in plan.rows})
    ins.probe_every = 3600
    with patch.object(engine.locate, 'running', lambda g: bool(calls.append(ins.stage))):
        ins.install()
    check('搬文件时只查一次进程', calls.count('正在移动文件') == 1)
    check('提交索引前重新查进程', '正在更新索引' in calls and ins.installed == 3)


def test_overwrite_probe(root):
    """盖掉已有文件之前每次都重新查游戏进程，不受间隔限制。"""
    game, per, files, _ = build(os.path.join(root, 'overwrite'))
    plan = engine.Plan(game)
    plan.rows = plan.rows[:2]
    dat, old = os.path.join(per, 'dat'), []
    for _, h, *_ in plan.rows:
        put(plan.stage, h, files[h])
        old.append(put(dat, h, b'before'))
    moved, move = [], engine.move
    ins = engine.Installer(plan, {r[1] for r in plan.rows})
    ins.probe_every = 3600
    with patch.object(engine.locate, 'running', lambda g: bool(moved)), \
            patch.object(engine, 'move', lambda s, d: (move(s, d), moved.append(d))):
        try:
            ins.install()
        except engine.Problem as ex:
            check('盖第二个文件之前发现游戏已启动', len(moved) == 1 and '游戏已启动' in str(ex))
        else:
            check('盖第二个文件之前发现游戏已启动', False)
    check('没盖的那个保持原样', open(old[1], 'rb').read() == b'before')


KILL = ('第一次移动前', '第一次移动后', '换索引前', '换索引后')


def die(where, root):
    """子进程：装到指定的地方强行退出，不经过任何异常处理。"""
    engine.APP_DIR = os.path.join(root, 'app')
    game, per, files, _ = build(root)
    plan = engine.Plan(game)
    plan.rows = plan.rows[:3]
    for (_, h, *_), old in zip(plan.rows, (b'before', b'', None)):
        put(plan.stage, h, files[h])
        if old is not None:
            put(os.path.join(per, 'dat'), h, old)
    move, replace = engine.move, os.replace

    def quit_at(name):
        if KILL[int(where)] == name:
            os._exit(9)

    def moving(src, dst):
        quit_at('第一次移动前')
        move(src, dst)
        quit_at('第一次移动后')

    def replacing(src, dst):
        if dst == plan.meta:
            quit_at('换索引前')
        replace(src, dst)
        if dst == plan.meta:
            quit_at('换索引后')
    engine.move, os.replace = moving, replacing
    engine.Installer(plan, {r[1] for r in plan.rows}, running=lambda: False).install()


def test_killed(root):
    """装入途中进程被强行结束：索引完好，重开后接着装完，原来的文件有备份。"""
    for i, where in enumerate(KILL):
        top = os.path.join(root, f'killed{i}')
        r = subprocess.run([sys.executable, '-X', 'utf8', os.path.abspath(__file__), '--die', str(i), top], capture_output=True)
        game = os.path.join(top, '游戏 100%#1', 'Shadowverse')
        per = os.path.join(game, 'MuMu模拟器x影之诗高清版_Data', 'Persistent')
        meta, dat = os.path.join(per, 'meta'), os.path.join(per, 'dat')

        def marked():
            con = sqlite3.connect(meta)                                     # noqa: B023
            try:
                good = con.execute('pragma quick_check').fetchone()[0] == 'ok'
                return good and {h for h, in con.execute("select h from a where s=1 and n<>'Card/have'")}
            finally:
                con.close()
        first = marked()
        check(f'{where}被结束：索引完好，没提交就不算装好', r.returncode == 9 and first is not False
              and len(first) == (3 if where == '换索引后' else 0), (r.returncode, first, r.stderr[-300:]))
        saved = [open(os.path.join(d, f), 'rb').read() for d, _, fs in os.walk(os.path.join(per, '_svwb_repair')) for f in fs]
        check('    被盖掉的旧文件有备份', b'before' in saved)
        plan = engine.Plan(game)
        expect = {'第一次移动前': 0, '第一次移动后': 1, '换索引前': 3, '换索引后': 0}
        check('    只续装内容正确且未登记的资源', len(plan.resuming) == expect[where], plan.resuming)
        ins = engine.Installer(plan, {r[1] for r in plan.rows}, running=lambda: False)
        ins.install()
        done = marked()
        check('    重开后三个文件都装好，内容正确', len(done) == 3 and all(
            engine.file_sum(engine.stage_file(dat, h)) == c for h, c in {r[4]: r[3] for r in all_rows(meta)}.items() if h in done), done)


def all_rows(meta):
    con = sqlite3.connect(meta)
    try:
        return con.execute('select n,g,l,c,h from a').fetchall()
    finally:
        con.close()


def test_rollback(root):
    for changed in (False, True):
        game, per, files, _ = build(os.path.join(root, 'rollback' + str(changed)))
        plan = engine.Plan(game)
        plan.rows = plan.rows[:3]
        dat = os.path.join(per, 'dat')
        a, b, c = (r[1] for r in plan.rows)
        old = put(dat, a, b'before')
        empty = put(dat, b, b'')
        for h in (a, b, c):
            put(plan.stage, h, files[h])
        ins = engine.Installer(plan, {a, b, c}, running=lambda: False)
        meta = open(plan.meta, 'rb').read()

        def fail(*args):
            if changed:
                put(dat, a, b'external')
            raise PermissionError('index locked')

        with patch.object(ins, '_write_index', fail):
            try:
                ins.install()
            except PermissionError:
                pass
            else:
                check('写入索引失败必须上报', False)
        check('回滚不覆盖外部改动' if changed else '回滚恢复原有文件',
              open(old, 'rb').read() == (b'external' if changed else b'before'))
        check('空文件与不存在的文件分别恢复', os.path.getsize(empty) == 0 and not os.path.exists(engine.stage_file(dat, c)))
        check('回滚保留索引和可重试的下载', open(plan.meta, 'rb').read() == meta and ins.rolled_back == 3 - changed
              and all(open(engine.stage_file(plan.stage, h), 'rb').read() == files[h] for h in (b, c)))
        if not changed:
            ins.install()
            check('回滚后能直接重试', ins.installed == 3 and ins.left == 0)


def test_manifest(root):
    game, per, files, keys = build(os.path.join(root, 'new'))
    meta = os.path.join(per, 'meta')
    old = {r[0]: r[:5] for r in engine.read_rows(meta)}
    dat = os.path.join(per, 'dat')
    mod = put(dat, keys['have'], b'mod')
    future = {}
    for name in ('Card/0', 'Card/new'):
        h, data = make(name + 'new', 2345)
        files[h] = data
        future[name] = (name, h, len(data), engine.signed(xxhash.xxh64_intdigest(data)), 4)
    official = list(future.values()) + [old[n] for n in ('Card/have', 'Card/1', 'Hotfix/Application.bytes', 'sound/en', 'sound/sty')]
    with patch.object(engine.manifest, 'fetch', return_value=(official, 'http://127.0.0.1:1/')):
        plan = engine.Plan(game, online=True)
        check('官方清单区分新增、更新和补缺，排除可选资源与游戏代码',
              plan.counts == {'新增': 1, '更新': 1, '补缺': 1} and plan.code == 1, plan.counts)
        for _, h, *_ in plan.rows:
            put(plan.stage, h, files[h])
        ins = engine.Installer(plan, {r[1] for r in plan.rows}, running=lambda: False)
        ins.install()
        check('新版本只预下载，旧版索引不冒领', ins.preloaded == 2 and ins.installed == 1
              and next(r for r in engine.read_rows(meta) if r[0] == 'Card/0')[1:] == (*old['Card/0'][1:], 0))
        check('现有 Mod 保留', open(mod, 'rb').read() == b'mod')
        con = sqlite3.connect(meta)
        try:
            con.execute("delete from a where n='Card/0'")
            con.executemany('insert into a(n,h,l,c,g,s) values(?,?,?,?,?,0)', future.values())
            con.commit()
        finally:
            con.close()
        plan = engine.Plan(game, online=True)
        e = engine.Engine(plan, 1)
        e._verify()
        check('同步清单后复用预下载，无需联网下载', len(plan.cached) == 2 and e.finished() and len(e.good) == 2)
        engine.Installer(plan, e.good, running=lambda: False).install()
        check('更新装入后再次查询无缺失', not engine.Plan(game, online=True).rows)
        os.remove(mod)
        check('已登记但文件丢失时补缺', engine.Plan(game, online=True).counts == {'补缺': 1})
    with patch.object(engine.manifest, 'fetch', side_effect=ValueError('清单异常')):
        try:
            engine.Plan(game, online=True)
            check('官方清单异常不能显示已是最新', False)
        except engine.ManifestError:
            check('官方清单异常仍允许仅检查本地', bool(engine.Plan(game).rows))


def bundle(n):
    """头里记的大小和文件大小一致的资源包。"""
    head = b'UnityFS\0' + struct.pack('>I', 8) + b'5.x.x\0' + b'2022.3\0'
    return (head + struct.pack('>q', n)).ljust(n, b'u')


def pck(n, key):
    """一段声音的语音包，表在 256 字节以后，要解密才读得到。"""
    lang = 300
    sounds = struct.pack('<I', 1) + struct.pack('<IIIII', 7, 1, n - 400, 400, 0)
    head = b'AKPK' + struct.pack('<6I', 0, 1, lang, 4, len(sounds), 4)
    data = head + b'\0' * lang + struct.pack('<I', 0) + sounds + struct.pack('<I', 0)
    return xor_file(data.ljust(n, b'v'), key)


def test_damaged(root):
    """标成已下载、其实坏了的要补；装了 Mod 的完整文件不能动。"""
    game, per, files, keys = build(os.path.join(root, 'damaged'))
    meta, dat, key = os.path.join(per, 'meta'), os.path.join(per, 'dat'), 123456789
    put(dat, keys['have'], files[keys['have']])
    cases = {'空文件': (b'', True), '全是零': (b'\0' * 900, True), '只写了一半的资源包': (bundle(3000)[:900], True),
             '文件头不完整': (b'UnityFS\0', True), '只写了一半的语音包': (pck(3000, key)[:900], True), '语音包头不完整': (b'AKPK12', True),
             '大小不同的完整资源包': (bundle(900), False), '大小不同的完整语音包': (pck(900, key), False), '看不出来的格式': (b'x' * 900, False)}
    want, rows = set(), []
    for name, (body, bad_one) in cases.items():
        h, data = make('d' + name, 5000)
        files[h] = data
        rows.append((name, h, 5000, engine.signed(xxhash.xxh64_intdigest(data)), 65536 if name == '空文件' else 4, key))
        put(dat, h, body)
        if bad_one:
            want.add(name)
    con = sqlite3.connect(meta)
    con.execute('update a set s=1')
    con.execute('delete from a where h<>? and n not like ?', (keys['have'], '//%'))
    con.executemany('insert into a (n,h,l,c,g,e,s) values (?,?,?,?,?,?,1)', rows)
    con.commit()
    con.close()
    local = engine.Plan(game)
    check('仅查本地能查出坏文件，不误报 Mod', {r[0] for r in local.rows} == want, {r[0] for r in local.rows} ^ want)
    with patch.object(engine.manifest, 'fetch', return_value=([r[:5] for r in engine.read_rows(meta)], 'http://127.0.0.1:1/')):
        plan = engine.Plan(game, online=True)
        check('查官方清单时结果一样', {r[0] for r in plan.rows} == want and set(plan.counts) == {'补缺'}, plan.counts)
        for r in plan.rows:
            put(plan.stage, r[1], files[r[1]])
        kept = {n: open(engine.stage_file(dat, h), 'rb').read() for n, h, *_ in rows if n not in want}
        ins = engine.Installer(plan, {r[1] for r in plan.rows}, running=lambda: False)
        ins.install()
        check('坏文件换成好的，Mod 不动', (ins.installed, ins.left) == (len(want), 0) and not engine.Plan(game, online=True).rows
              and all(open(engine.stage_file(dat, h), 'rb').read() == kept[n] for n, h, *_ in rows if n in kept))
        for name, h, *_ in rows:
            if name in want and cases[name][0]:
                with open(os.path.join(ins.repair_backup, h), 'rb') as fp:
                    check('装入前保留已有内容 ' + name, fp.read() == cases[name][0])
        old = put(plan.stage, 'Q' * 26, b'old')
        put(plan.stage, 'R' * 26, b'old')
        other = put(plan.stage, 'note.txt', b'x')
        engine.drop_stale(engine.Plan(game, online=True))
        check('用不上的预下载会清掉，别的文件不动', not os.path.exists(old) and not os.path.exists(os.path.dirname(old))
              and os.path.exists(other))
    con = sqlite3.connect(meta)
    con.execute('delete from a')
    con.commit()
    con.close()
    try:
        engine.Plan(game)
        ok = False
    except engine.Problem as ex:
        ok = '空的' in str(ex)
    check('索引是空的时不说没有要下载的', ok)


def test_repair(root):
    game, per, files, keys = build(os.path.join(root, 'repair'))
    dat, meta = os.path.join(per, 'dat'), os.path.join(per, 'meta')
    h = keys['have']
    damaged = b'X' * len(files[h])
    target = put(dat, h, damaged)
    before = open(meta, 'rb').read()
    official = [r[:5] for r in engine.read_rows(meta)]
    srv, seen = serve(files, keys)
    try:
        with patch.object(engine.manifest, 'fetch', return_value=(official, f'http://127.0.0.1:{srv.server_port}/')), \
                patch.object(engine, 'toolbox_files', return_value=set()) as mods:
            def scan():
                return engine.Plan(game, repair_progress=lambda i, total: None)
            mods.return_value = {h}
            check('工具箱已登记的换皮跳过', not scan().rows)
            mods.return_value = set()
            plan = scan()
            check('等长损坏列入校验不符，未下载资源不混入修复', plan.uncertain == {h} and len(plan.rows) == 1)
            e = engine.Engine(plan, 1)
            e.start(1)
            check('重新下载校验通过的文件', wait(e.finished) and e.good == {h} and seen[h] == 1)
            ins = engine.Installer(plan, e.good, running=lambda: False)
            def corrupt(src, dst):
                with open(dst, 'wb') as out:
                    out.write(b'?' * len(damaged))
            with patch.object(shutil, 'copy2', corrupt):
                try:
                    ins.install()
                except engine.Problem as ex:
                    check('等长损坏的备份不能用于修复', '备份校验失败' in str(ex) and open(target, 'rb').read() == damaged)
                else:
                    check('备份损坏时必须停止修复', False)
            ins.install()
            check('修复成功，备份保留，索引未改动', ins.installed == 1 and open(target, 'rb').read() == files[h]
                  and open(os.path.join(ins.repair_backup, h), 'rb').read() == damaged and open(meta, 'rb').read() == before)
            check('再次校验正常', not scan().rows)
            put(dat, h, bytes(len(damaged)))
            plan = scan()
            check('等长全零直接修复', not plan.uncertain and len(plan.rows) == 1)
            put(plan.stage, h, damaged)
            ins = engine.Installer(plan, {h}, running=lambda: False)
            ins.install()
            check('缓存损坏时不写入', ins.left == 1 and open(target, 'rb').read() == bytes(len(damaged)))
            put(plan.stage, h, files[h])
            put(dat, h, b'new mod')
            ins._run()
            check('校验后新增的 Mod 不被覆盖', bool(ins.error) and open(target, 'rb').read() == b'new mod')
            os.remove(target)
            plan = scan()
            engine.Installer(plan, {h}, running=lambda: False).install()
            check('丢失的已安装资源可以补回', open(target, 'rb').read() == files[h])
    finally:
        srv.shutdown()
        srv.server_close()


def test_view():
    """每种结束情况显示的文字和颜色。"""
    app = gui.App.__new__(gui.App)
    app.phase = 'run'
    app.plan = SimpleNamespace(code=0, online=True, total=100, repair=False)
    app.e = SimpleNamespace(done_bytes=100)
    app.ins = SimpleNamespace(error='目标变化', recheck_needed=True)
    check('目标变化时提示重新检查', app.view()[-1] == '重新检查')

    def show(installed, left, preloaded=0, err=''):
        app = gui.App.__new__(gui.App)
        app.phase = 'done'
        app.plan = SimpleNamespace(code=0, online=True, total=100)
        app.e = SimpleNamespace(done_bytes=installed, last_error=err)
        app.ins = SimpleNamespace(installed=installed, left=left, preloaded=preloaded, error='')
        _pct, state, sub, color, info, button = app.view()
        return state + sub + info, color, button
    text, color, button = show(0, 5, err='超时')
    check('全部没下成时不说可以启动', '可以启动' not in text and '超时' in text and color == gui.RED and button == '重新检查', text)
    text, color, button = show(3, 2)
    check('只下成一部分时说明还差几个', '还差 2 个' in text and '可以启动' not in text and color == gui.RED, text)
    text, color, button = show(5, 0)
    check('全部装好才说可以启动', '可以启动游戏了' in text and color == gui.GREEN and button == '完成', text)
    text, color, button = show(1, 2, 4, '连接超时')
    check('预下载只成功一部分时优先提示重试', color == gui.RED and button == '重新检查' and '预下载 4 个' in text
          and '还差 2 个' in text and '连接超时' in text and '请启动游戏' not in text, text)
    text, color, button = show(0, 0, 4)
    check('只有预下载时等待游戏同步', '可以启动游戏了' not in text and color == gui.GOLD, text)


def main():
    root = tempfile.mkdtemp(prefix='svwb_dltest_')
    engine.APP_DIR = os.path.join(root, 'app')
    try:
        game, per, files, keys = build(root)
        test_locate(root, game)
        test_flow(game, per, files, keys)
        test_guard(game, per)
        test_interrupted_install(root)
        test_probe_interval(root)
        test_overwrite_probe(root)
        test_killed(root)
        test_rollback(root)
        test_manifest(root)
        test_damaged(root)
        test_repair(root)
        test_view()
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print('全部通过' if not bad else f'{bad} 项没通过')
    return 1 if bad else 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['--die']:
        die(*sys.argv[2:])
        sys.exit(0)
    sys.exit(main())
