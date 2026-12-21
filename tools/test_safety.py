"""几处「出错时会弄丢东西」的自测（2026-12-19 审查复现过的）：半截备份、备份丢了、还原没成功却清了方案、
工具开着时再双击 exe、只设了登录界面、手机上别的 App 冒充界面、替换中途取消（2026-12-21）。

python tools/test_safety.py
全部通过最后打印 ALL_SAFETY_TESTS_OK。只用假的游戏文件，在系统临时目录下 svwb_ 开头的目录里读写，用完删掉。
"""
import http.client
import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.stdout.reconfigure(encoding='utf-8')
bad = []


def ok(name, cond, info=''):
    print(('通过' if cond else '不通过'), name, '' if cond else info, flush=True)
    if not cond:
        bad.append(name)


def read(p):
    with open(p, 'rb') as fp:
        return fp.read()


def write(p, b):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as fp:
        fp.write(b)


# ==================================================================== 备份和还原
def srv_set(**kv):
    """2026-12-21 server.py 拆开后，类定义前的变量和函数在 server_base 里，server 上是导出的副本：两处一起改。"""
    from svwb_skinswap import server, server_base
    for k, v in kv.items():
        for m in (server, server_base):
            if k in vars(m):
                setattr(m, k, v)


def fake_sw(tmp, n=3, intl=False, online=True):
    """只有文件记录和备份的 SkinSwapper，游戏里放 n 个假资源。返回 (sw, [(h, 原版)])。"""
    from svwb_skinswap import core
    sw = object.__new__(core.SkinSwapper)
    sw.state_dir = sw.data_dir = tmp
    sw.backup_dir, sw.mirror_dir = os.path.join(tmp, 'backup'), None
    os.makedirs(sw.backup_dir)
    sw.state, sw._stuck, sw.logs = {'files': {}, 'applied': []}, {}, []
    sw.log = lambda m, *a, **k: sw.logs.append(m)
    r, rows, files = random.Random(n), {}, []
    for i in range(n):
        raw = bytes(r.randrange(256) for _ in range(4000))
        h = core.content_name(raw)
        rows[f'res{i}'] = {'n': f'res{i}', 'h': h, 'l': len(raw), 'c': 0, 'e': 0}
        files.append((h, raw))
    sw._path = lambda h: os.path.join(tmp, 'game', h)
    for h, raw in files:
        write(sw._path(h), raw)
    sw._rows = lambda: rows
    sw._fetch_original = lambda row: dict(files)[row['h']] if online else None
    sw.is_intl = lambda: intl
    sw._save_state = lambda: None
    sw._phone_sync = lambda: None
    sw.title_backup_dir = lambda: os.path.join(tmp, 'title')
    return sw, files


def put_mod(sw, i, h):
    """和替换时一样：备份、写进游戏、留记录。"""
    from svwb_skinswap.core import sha1
    name, new = f'res{i}', b'MOD' + str(i).encode() * 500
    foreign = sw._make_backup(h, name, sw._rows()[name], sw._path(h))
    write(sw._path(h), new)
    sw.state['files'][h] = {'name': name, 'new': sha1(new), **({'foreign': True} if foreign else {})}
    return new


def test_backup(new_dir):
    sw, fs = fake_sw(new_dir())
    h, raw = fs[0]
    bp = sw._backup_path(h)
    real = os.replace

    def full(*a):
        raise OSError(28, 'No space left on device')
    os.replace = full
    try:
        sw._make_backup(h, 'res0', sw._rows()['res0'], sw._path(h))
        failed = False
    except OSError:
        failed = True
    finally:
        os.replace = real
    ok('备份到一半磁盘满：报错，不留半截备份', failed and not os.listdir(sw.backup_dir), os.listdir(sw.backup_dir))
    write(bp, raw[:1500])                                         # 以前的版本留下的半截
    new = put_mod(sw, 0, h)
    ok('以前留下的半截备份：重新备份', read(bp) == raw)
    ok('全部还原后和原来一样', sw._revert_locked() == (1, 0) and read(sw._path(h)) == raw and not sw.last_unreverted)

    for online in (True, False):
        for lost in ('丢了', '只剩半截'):
            sw, fs = fake_sw(new_dir(), online=online)
            mods = [put_mod(sw, i, h) for i, (h, _r) in enumerate(fs)]
            h, raw = fs[1]
            bp = sw._backup_path(h)
            os.remove(bp) if lost == '丢了' else write(bp, raw[:900])
            got = sw._revert_locked()
            if online:
                ok(f'备份{lost}、能联网：取回原版再还原', got == (3, 0) and all(read(sw._path(x)) == r for x, r in fs) and not sw.state['files'], got)
                continue
            ok(f'备份{lost}、取不回：别的照常还原，这个不动、记录留着',
               got == (2, 0) and sw.last_unreverted == 1 and list(sw.state['files']) == [h] and read(sw._path(h)) == mods[1]
               and read(sw._path(fs[0][0])) == fs[0][1], (got, list(sw.state['files'])))
            sw._fetch_original = lambda row: raw                   # 后来连上网了
            ok('    联网后再还原一次：好了', sw._revert_locked() == (1, 0) and read(sw._path(h)) == raw and not sw.state['files'])

    # 部分还原、整体替换前的整理
    sw, fs = fake_sw(new_dir(), online=False, intl=True)
    mods = [put_mod(sw, i, h) for i, (h, _r) in enumerate(fs)]
    os.remove(sw._backup_path(fs[0][0]))
    ok('国际服替换前整理：取不回的留着记录，不拦住别的', sw._settle_files() == {fs[1][0], fs[2][0]} and list(sw._stuck) == [fs[0][0]]
       and fs[0][0] in sw.state['files'], (sw._stuck, sw.state))
    sw._stuck = {}
    ok('只还原一部分：同样留着记录', sw._revert_files([fs[0][0], fs[1][0]]) == 1 and set(sw.state['files']) == {fs[0][0], fs[2][0]}
       and list(sw._stuck) == [fs[0][0]] and read(sw._path(fs[0][0])) == mods[0])
    sw, fs = fake_sw(new_dir(), online=False)
    put_mod(sw, 0, fs[0][0])
    os.remove(sw._backup_path(fs[0][0]))
    try:
        sw._settle_files()
        ok('国服替换前整理：取不回就停下，提示联网', False)
    except RuntimeError as ex:
        ok('国服替换前整理：取不回就停下，提示联网', '连上网络' in str(ex) and fs[0][0] in sw.state['files'], ex)
    # 底子是别的 Mod 改过的（大小和索引不一样）：备份照样算好的，还原回 Mod 版
    sw, fs = fake_sw(new_dir(), online=False)
    other = b'OTHER-MOD' * 100
    write(sw._path(fs[0][0]), other)
    put_mod(sw, 0, fs[0][0])
    ok('底子是别的 Mod：还原回那一份', sw.state['files'][fs[0][0]].get('foreign') and sw._revert_locked() == (1, 0)
       and read(sw._path(fs[0][0])) == other, sw.logs)


def test_parallel(new_dir):
    """同时读写几个文件（电脑版）和逐个处理（手机版）：结果、顺序、出错时的规则都一样。"""
    from svwb_skinswap import core
    from svwb_skinswap.contentmemo import by_content
    nt = os.name
    # 2026-12-21 core.py 拆成 core_base + 几个混入模块后，用到 os、IO_WORKERS 的代码分在不同模块里：每个都要换
    fam = [m for k, m in list(sys.modules.items()) if m and (k == 'svwb_skinswap.core' or k.startswith('svwb_skinswap.core_'))]
    for how in ('同时', '逐个'):
        fake = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith('__')})
        fake.name = nt if how == '同时' else 'posix'
        saved = [(m, k, m.__dict__[k]) for m in fam for k in ('os', 'IO_WORKERS') if k in m.__dict__]
        for m, k, _v in saved:
            setattr(m, k, fake if k == 'os' else (6 if how == '同时' else 1))
        try:
            sw, fs = fake_sw(new_dir(), n=40)
            mods = [put_mod(sw, i, h) for i, (h, _r) in enumerate(fs)]
            os.remove(sw._backup_path(fs[7][0]))
            write(sw._path(fs[9][0]), b'game updated')
            ok(f'{how}还原 40 个：丢备份的取回、被游戏更新的不动', sw._revert_locked() == (39, 1)
               and all(read(sw._path(h)) == (b'game updated' if i == 9 else r) for i, (h, r) in enumerate(fs)) and not os.listdir(sw.backup_dir))
            sw, fs = fake_sw(new_dir(), n=40)
            mods = [put_mod(sw, i, h) for i, (h, _r) in enumerate(fs)]
            real, bad_h = sw._restore_file, fs[20][0]

            def restore(h, rec, p, bp):
                if h == bad_h:
                    raise OSError('文件被占用')
                real(h, rec, p, bp)
            sw._restore_file = restore
            try:
                sw._revert_locked()
                e = ''
            except OSError as ex:
                e = str(ex)
            whole = all(read(sw._path(h)) in (r, mods[i]) for i, (h, r) in enumerate(fs))
            sw._restore_file = real
            ok(f'{how}还原中途出错：报出来，记录都在，再还原一次就好', e == '文件被占用' and whole and len(sw.state['files']) == 40
               and sum(sw._revert_locked()) == 40 and all(read(sw._path(h)) == r for h, r in fs), e)

            def job(x):
                if x == 5:
                    raise ValueError('第五个')
                return x * x
            try:
                core._each(job, range(100))
                ex = None
            except ValueError as err:
                ex = err
            done = getattr(ex, 'done', [])
            ok(f'{how}处理出错：做好的结果对得上号，后面的不再开始', len(done) == 100 and done[5] is None
               and (done[:5] == [0, 1, 4, 9, 16] if how == '逐个' else done[0] == 0)
               and all(d in (None, i * i) for i, d in enumerate(done)) and done[-1] is None, done)
            ok(f'{how}处理：顺序不变', core._each(lambda x: x + 1, range(50)) == list(range(1, 51)) and core._each(job, []) == [])
        finally:
            for m, k, v in saved:
                setattr(m, k, v)
    n, most, lock = [0], [0], threading.Lock()
    sw, fs = fake_sw(new_dir(), n=12)
    for i, (h, _r) in enumerate(fs):
        put_mod(sw, i, h)
        os.remove(sw._backup_path(h))
    got = {}

    def fetch(row):                                    # 和 _fetch_original 一样：下载过的在本地缓存里
        if row['h'] not in got:
            with lock:
                n[0] += 1
                most[0] = max(most[0], n[0])
            time.sleep(0.05)
            with lock:
                n[0] -= 1
            got[row['h']] = dict(fs)[row['h']]
        return got[row['h']]
    sw._fetch_original = fetch
    ok('备份全丢了：几个一起下载，还原得回来', sw._revert_locked() == (12, 0) and all(read(sw._path(h)) == r for h, r in fs) and 2 <= most[0] <= 4, most)

    calls = []

    @by_content(keep=3)
    def look(name, raw):
        calls.append(name)
        if raw == b'bad':
            raise ValueError
        return {'n': len(raw), 'l': [1]}
    a = look('x', b'abc')
    a['l'].append(2)
    ok('按内容记住：同样内容只算一次，改了返回值不影响下次', look('x', bytearray(b'abc')) == {'n': 3, 'l': [1]} and calls == ['x'])
    look('y', b'abc')
    look('x', b'abd')
    for _ in range(2):
        try:
            look('x', b'bad')
        except ValueError:
            pass
    ok('    内容或参数不同重新算，出错的不记', calls == ['x', 'y', 'x', 'x', 'x'], calls)


# ==================================================================== 后台
def backend(server, tmp, **kw):
    b = object.__new__(server.Backend)
    b.lock, b.demo, b.task, b.running, b._pending = threading.RLock(), False, None, None, None
    b.data_dir, b.cfg_path, b.logs = tmp, os.path.join(tmp, 'config.json'), []
    b.log = lambda m, *a, **k: b.logs.append(m)
    b._fix_phone_stale_code, b._note_dir = lambda *a, **k: None, lambda: None
    b.__dict__.update(kw)
    return b


def test_revert_plan(new_dir):
    from svwb_skinswap import server
    server.game_running = lambda *a, **k: None
    tmp = new_dir()
    pic = os.path.join(tmp, 'custom_cards', 'mine.png')

    def fresh(revert_all, left=0):
        write(pic, b'x')
        b = backend(server, tmp, cfg={'swaps': [['1001', '1003']], 'names': {'1': '我的卡'},
                                      'custom_cards': {'10001110': {'cid': '10001110', 'fit': 'cover', 'normal': {'file': 'mine.png'}}}})
        b.sw = types.SimpleNamespace(state={'files': {}, 'applied': []}, revert_all=revert_all, last_unreverted=left, is_intl=lambda: False)
        return b
    kept = lambda b: len(b.cfg['swaps']) == 1 and b.cfg['names'] and b.cfg['custom_cards'] and os.path.exists(pic)      # noqa: E731
    stamp = (server._EXE_STAMP, server._exe_stamp)
    srv_set(_EXE_STAMP=(1, 1), _exe_stamp=lambda: (2, 2))
    try:
        b = fresh(lambda: (1, 0))
        try:
            b.revert()
            e = ''
        except server.ApiError as ex:
            e = str(ex)
        ok('exe 换成新版后点「全部还原」：报错，方案和图片都还在', e and kept(b), (e, b.cfg))
    finally:
        srv_set(_EXE_STAMP=stamp[0], _exe_stamp=stamp[1])

    def boom():
        raise OSError('磁盘拔了')
    run = lambda kind, label, fn, user=False: out.append(fn())                                                    # noqa: E731
    for name, fn, want in (('还原中途出错：方案和图片都还在', boom, True), ('还原成功：清空方案和图片', lambda: (3, 1), False)):
        b, out = fresh(fn), []
        b._start_task = run
        try:
            b.revert()
        except OSError:
            pass
        ok(name, bool(kept(b)) == want and (want or not b.cfg['swaps'] and not os.path.exists(pic)), (b.cfg, os.path.exists(pic)))
    ok('    结果文字', out and out[0][0] == '已全部还原：3 个条目（1 个已被游戏更新，无需还原）' and out[0][1] == {}, out)
    b, out = fresh(lambda: (2, 0), 4), []
    b._start_task = run
    b.revert()
    ok('有没还原成的：说清楚几个、怎么办', '4 个没能还原' in out[0][0] and '连上网络' in out[0][0] and out[0][1] == {'unreverted': 4}, out)
    b, out = fresh(lambda: (3, 0)), []
    b._start_task = run
    b.revert(clear_plan=False)
    ok('不要求清方案时不清', kept(b))


def test_title_only(new_dir):
    from svwb_skinswap import server
    for phone, intl, mode, want in ((False, False, 'custom', 'apply'), (False, False, 'off', 'revert'),
                                    (True, False, 'custom', 'revert'), (False, True, 'custom', 'revert')):
        got = []
        b = backend(server, new_dir(), cfg={'swaps': [], 'title_screen': {'mode': mode}}, is_phone=lambda p=phone: p)
        b.sw = types.SimpleNamespace(state={}, tracker_wanted=lambda: False, is_intl=lambda i=intl: i)
        b._sync_sw, b._engine_swaps = lambda sw: None, lambda: []
        b._classic_plan = b._avatar = lambda: []
        b._stages = lambda: {}
        b._start_task = lambda kind, label, fn, user=False: got.append(kind)
        b.apply()
        ok(f'只设了登录界面（{"手机" if phone else "国际服" if intl else "电脑国服"}，{mode}）→ {want}', got == [want], got)


def test_double_click(new_dir):
    from svwb_skinswap import hotpatch, server, webwin
    tmp = new_dir()
    root = os.path.join(tmp, 'hotpatch')
    os.makedirs(root)
    old, os.environ['SVWB_HOTPATCH_ROOT'] = os.environ.get('SVWB_HOTPATCH_ROOT'), root
    save, opened = (server._ping, server._replace_old_instance, server.open_window, webwin.focus_existing), []
    # 2026-12-20：不隔离的话，跑测试时用户正开着工具，会真的把那个窗口叫到前面，这一项也跟着不过
    webwin.focus_existing = lambda port: False
    server._ping, server._replace_old_instance = lambda p: True, lambda p: False
    server.open_window = lambda url, d: opened.append(url)
    try:
        for _ in range(3):
            boot = os.path.join(root, 'boot.json')
            n = json.loads(read(boot))['tries'] if os.path.exists(boot) else 0         # 和 hotpatch.activate 一样加一次
            write(boot, json.dumps({'version': '9.9.9', 'tries': n + 1}).encode())
            server.main(['--data-dir', tmp])
        ok('工具开着时再双击几次：只开窗口，不算「没能启动」', len(opened) == 3 and not os.path.exists(os.path.join(root, 'boot.json'))
           and hotpatch.MAX_TRIES <= 2, (opened, os.listdir(root)))
        webwin.focus_existing = lambda port: True
        server.main(['--data-dir', tmp])
        ok('窗口已经开着：叫到前面，不再多开', len(opened) == 3, opened)
    finally:
        server._ping, server._replace_old_instance, server.open_window, webwin.focus_existing = save
        os.environ.pop('SVWB_HOTPATCH_ROOT') if old is None else os.environ.update(SVWB_HOTPATCH_ROOT=old)


def test_takeover(new_dir):
    """2026-12-19 用户：换了新 exe，窗口却连着旧后台、显示旧页面。旧后台说不清自己是哪一份时，要让它退出再接手。"""
    from svwb_skinswap import server, webwin
    asked, up = [], [True]
    keep = server._ping_info, server._ping, server.urllib.request.urlopen, server._EXE_STAMP

    class Resp:
        def __init__(self, req, timeout=0):
            url = req if isinstance(req, str) else req.full_url
            asked.append(url.rsplit('/', 1)[1])
            if url.endswith('/quit'):
                up[0] = False

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self):
            return b'{}'
    try:
        server._ping, server.urllib.request.urlopen = (lambda p: up[0]), Resp
        srv_set(_EXE_STAMP=(100, 5.0))
        mine = server.build_id()
        server._ping_info = lambda p: {'app': server.APP_ID, 'build': mine, 'code': '1'}
        ok('后台和自己是同一份：不打断它', server._replace_old_instance(1) is False and not asked)
        server._ping_info = lambda p: {'app': server.APP_ID, 'build': mine}
        ok('老版本后台报的标识和自己一样也不信，让它退出', server._replace_old_instance(1) is True and 'quit' in asked)
        srv_set(_EXE_STAMP=(200, 6.0))
        ok('重新打包的 exe 标识不一样', server.build_id() != mine)
        ok('没有 WebView2 时返回空，调用方改用 Edge', _no_runtime(webwin, new_dir()))
    finally:
        server._ping_info, server._ping, server.urllib.request.urlopen, _stamp = keep
        srv_set(_EXE_STAMP=_stamp)


def _no_runtime(webwin, d):
    keep, said = webwin.runtime_dll, []
    webwin.runtime_dll = lambda: None
    try:
        return webwin.open_window('http://127.0.0.1:1/', d, 'dark', said.append) is None and len(said) == 1
    finally:
        webwin.runtime_dll = keep


def test_phone_key(new_dir):
    from svwb_skinswap import server
    jar = {}

    class CM:
        """安卓 WebView 的 CookieManager：只有本 App 读得到。"""
        getInstance = staticmethod(lambda: CM)
        setAcceptCookie = staticmethod(lambda on: None)
        setCookie = staticmethod(lambda url, v: jar.__setitem__(url, v.split(';')[0]) if jar.get('能用') else None)
        getCookie = staticmethod(lambda url: jar.get(url))
    java = types.ModuleType('java')
    java.jclass = lambda n: CM
    sys.modules['java'] = java
    srv = server.Server(('127.0.0.1', 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    saved = server.Handler.backend, server.Handler.web_dir

    def ask(method, path, cookie=None):
        c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=10)
        c.request(method, path, (b'PK' + b'0' * 98 if 'install' in path else b'{}') if method == 'POST' else None,
                  {**({'X-SVWB': '1', 'Content-Type': 'application/zip' if 'install' in path else 'application/json'} if method == 'POST' else {}), **({'Cookie': cookie} if cookie else {})})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def start(phone, works=True):
        jar.clear()
        jar['能用'] = works
        b = backend(server, new_dir(), is_phone=lambda: phone, last_seen=0, bye_at=None, phone_armed=False, image=lambda *a: None,
                    install_patch_file=lambda raw, name: {'ok': True})
        b.phone_key = server._phone_key() if phone else ''
        server.Handler.backend, server.Handler.web_dir = b, b.data_dir
        return jar.get('http://127.0.0.1/')
    try:
        ck, inst = start(True), '/api/app_update/install_file'
        ok('手机：界面打开以前，别的 App 装不了更新包', ck and ask('POST', inst) == 403 and ask('POST', inst, 'svwb_key=乱猜'.encode().decode('latin-1')) == 403)
        ok('手机：自己的界面照常用', ask('GET', '/api/ping', ck) == 200 and ask('POST', '/api/bye', ck) == 200 and ask('POST', inst, f'a=1; {ck}') == 200)
        ok('手机：界面打开以后，别的 App 什么接口都用不了', {ask('GET', '/api/ping'), ask('POST', '/api/bye'), ask('POST', inst)} == {403})
        ok('手机：诊断读图片不受影响', ask('GET', '/img/card/1') != 403)
        ok('手机：重新打开换新口令，旧的作废', start(True) != ck and ask('POST', inst, ck) == 403)
        start(True, False)
        ok('手机存不了 Cookie：界面还能用，只是不能手动装更新包', ask('GET', '/api/ping') == 200 and ask('POST', '/api/bye') == 200
           and ask('POST', inst) == 403)
        start(False)
        ok('电脑版和以前一样', ask('GET', '/api/ping') == 200 and ask('POST', inst) == 200)
    finally:
        srv.shutdown()
        srv.server_close()
        server.Handler.backend, server.Handler.web_dir = saved
        del sys.modules['java']


def test_cancel(new_dir):
    """替换中途取消（2026-12-21）：还没直接写游戏时能取消，攒着的游戏代码写入丢掉、状态退回开始前；
    直接写过游戏文件、过了写入前的检查点、嵌在别人的缓冲里都不能取消；不是用户发起的 Cancelled 原样抛出。"""
    from svwb_skinswap import core, gamefs
    from svwb_skinswap.usm import Cancelled
    tmp = new_dir()
    sw, files = fake_sw(tmp)
    sw._cancel_lock, sw._apply_cancel, sw._apply_wb = threading.Lock(), None, None
    code = os.path.join(tmp, 'game', 'View.bytes')
    write(code, b'ORIG')
    with gamefs.buffered() as wb:
        gamefs.FS.write_atomic(code, b'NEW')
        ok('取消：游戏代码的写入攒在缓冲里，不算直接写', wb.passed == 0 and read(code) == b'ORIG')
        wb.discard()
    ok('取消：缓冲丢掉后不写回', read(code) == b'ORIG')

    def run(action):
        """模拟一次替换（和 SkinSwapper.apply 的结构一样）；返回抛出的异常，正常结束返回 None。"""
        try:
            with sw._cancel_scope() as ev:
                buf = gamefs.buffered()
                with buf as wb, sw._cancel_guard(buf, wb, ev):
                    action()
        except BaseException as ex:
            return ex
        return None

    start = {'files': {}, 'applied': [], 'x': 1}
    sw.state = json.loads(json.dumps(start))

    def gen_then_cancel():
        sw.state['inc_dirty'] = True
        sw.state['x'] = 2
        gamefs.FS.write_atomic(code, b'PATCHED')            # 先还原/打代码补丁（攒着）
        ok('取消：生成途中能取消', sw.cancellable() and sw.request_cancel())
        sw._cancel_point()
    ex = run(gen_then_cancel)
    ok('取消：报「已取消」', isinstance(ex, core.ApplyCancelled), repr(ex))
    ok('取消：游戏代码文件没变', read(code) == b'ORIG')
    ok('取消：状态记录退回开始前', sw.state == start, str(sw.state))
    ok('取消：结束后不能再取消', not sw.cancellable() and not sw.request_cancel())

    def wrote_then():
        gamefs.FS.write_atomic(os.path.join(tmp, 'game', files[0][0]), b'X' * 10)
        ok('取消：直接写过游戏文件后拒绝取消', not sw.cancellable() and not sw.request_cancel())
    ok('取消：（直接写过）照常做完', run(wrote_then) is None)

    def closed():
        sw._cancel_close()
        ok('取消：过了写入前的检查点后拒绝取消', not sw.cancellable() and not sw.request_cancel())
    ok('取消：（过了检查点）照常做完', run(closed) is None)

    def req_then_close():
        sw.request_cancel()
        sw._cancel_close()
    ok('取消：写入前的检查点发现取消就停下', isinstance(run(req_then_close), core.ApplyCancelled))

    try:
        with sw._cancel_scope():
            sw.request_cancel()
            sw._cancel_point()
        ex = None
    except BaseException as e:
        ex = e
    ok('取消：等后台预计算时也能取消', isinstance(ex, core.ApplyCancelled), repr(ex))

    def bg_cancel():
        raise Cancelled()
    ex = run(bg_cancel)
    ok('取消：不是用户发起的 Cancelled 原样抛出', type(ex) is Cancelled, repr(ex))

    with gamefs.buffered():
        def nested():
            ok('取消：嵌在别人的缓冲里不能取消', not sw.cancellable() and not sw.request_cancel())
        ok('取消：（嵌套）照常做完', run(nested) is None)


if __name__ == '__main__':
    top = tempfile.mkdtemp(prefix='svwb_safety_')
    made = []

    def new_dir():
        made.append(os.path.join(top, str(len(made))))
        os.makedirs(made[-1])
        return made[-1]
    try:
        for t in (test_backup, test_parallel, test_revert_plan, test_title_only, test_double_click, test_takeover, test_phone_key,
                  test_cancel):
            t(new_dir)
    finally:
        shutil.rmtree(top, ignore_errors=True)
    print('ALL_SAFETY_TESTS_OK' if not bad else f'有 {len(bad)} 项不通过：{bad}')
    sys.exit(1 if bad else 0)
