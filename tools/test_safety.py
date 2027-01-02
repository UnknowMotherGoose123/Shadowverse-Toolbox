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
    sw._io_lock = threading.RLock()
    sw.backup_dir, sw.mirror_dir = os.path.join(tmp, 'backup'), None
    os.makedirs(sw.backup_dir)
    sw.state, sw._stuck, sw._busy_left, sw.logs = {'files': {}, 'applied': []}, {}, set(), []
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


def test_intl_original(new_dir):
    """国际服也能从官方服务器取回原版（2026-12-29）。"""
    from unittest.mock import patch
    from svwb_skinswap import core, remote
    print('\n[国际服：从官方服务器取原版]')
    sw, fs = fake_sw(new_dir(), intl=True)
    sw._fetch_original = lambda row: core.SkinSwapper._fetch_original(sw, row)
    sw.persist, urls, raws = 'C:/Game/X_Data/Persistent', [], dict(fs)
    sw.stop_classic_bg = sw._drop_caches = lambda *a, **k: None

    def get(url, limit, timeout=20):
        urls.append(url)
        return (200, raws[url.rsplit('/', 1)[-1]]) if url.rsplit('/', 1)[-1] in raws else (302, b'')
    h, raw = fs[0]
    with patch.dict(remote._mem, clear=True), patch.object(remote, '_get', get):
        put_mod(sw, 0, h)
        os.remove(sw._backup_path(h))
        ok('备份丢了：取回来，照常还原', sw._revert_locked() == (1, 0) and read(sw._path(h)) == raw and not sw.state['files'])
        ok('    地址是国际服的', urls == [f'{remote.INTL_ENDPOINT}assetbundles/Windows/{h[:2]}/{h}'], urls)
        write(sw._path(fs[1][0]), b'other mod')
        ok('一键还原原版：别的 Mod 改过的也能换回来', sw.restore_foreign([(fs[1][0], 'res1', '')]) == (1, []) and read(sw._path(fs[1][0])) == fs[1][1])
        raws[fs[2][0]] = fs[2][1][:-1] + b'?'
        ok('    下载到的内容不对：不用', sw._fetch_original(sw._rows()['res2']) is None)

        def broken(*_a, **_k):
            urls.append('x')
            raise OSError('连不上')
        del urls[:]
        with patch.object(remote, '_get', broken):
            got = [remote.download('', 'Windows', h, 1, intl=True) for _ in range(10)]
        ok('连不上时试两次就先停一会儿，不一个个等超时', got == [None] * 10 and len(urls) == 2, urls)
        row = sw._rows()['res2']
        raws[row['h']] = fs[2][1]
        sw._fetch_fails.clear()
        ok('暂停期间跳过的文件不记入十分钟失败', sw._fetch_original(row) is None and not sw._fetch_fails and len(urls) == 2)
        remote._mem['down'] = (2, time.time() - remote.DOWN_WAIT - 1)
        ok('暂停到期后可以立即取回原版', sw._fetch_original(row) == fs[2][1])
        remote._mem['down'] = (2, time.time())
        sw._fetch_fails[h] = time.time()
        remote.retry_originals(sw)
        ok('主动重试清除冷却', not sw.__dict__.get('_fetch_fails') and 'down' not in remote._mem)
        ok('    过一会儿再试，连上了就恢复', remote.download('', 'Windows', h, len(raw), intl=True) == raw and 'down' not in remote._mem)


def test_quick_integrity(new_dir):
    from svwb_skinswap import gamefs, texfit
    from unittest.mock import patch
    sw, files = fake_sw(new_dir(), 1)
    h, raw = files[0]
    put_mod(sw, 0, h)
    rec, bp = sw.state['files'][h], sw._backup_path(h)
    rec['stat'] = list(gamefs.FS.stat_key(sw._path(h)))
    sw.code_files = lambda strict=False: []
    ok('旧记录有完整备份时仍可快速跳过', sw.quick_intact())
    write(bp, b'')
    ok('旧记录的空备份拦住快速跳过', not sw.quick_intact())
    write(bp, raw)
    sw._remember_backup(bp, raw, rec)
    ok('记录备份后可以快速跳过', sw.quick_intact())
    write(bp, b'!' * len(raw))
    os.utime(bp, ns=(1, 1))
    ok('等长备份损坏不跳过、不用于还原', not sw.quick_intact() and not sw._rec_intact(h, rec)
       and sw._good_backup(h, rec) is None)
    write(bp, raw)
    ok('备份恢复后复核内容并继续', sw.quick_intact())
    sw.code_files = lambda strict=False: ['new.bytes']
    ok('出现新的代码副本不能跳过', not sw.quick_intact())

    closed = []
    pool = types.SimpleNamespace(shutdown=lambda **kw: closed.append(True))
    started = threading.Event()

    def close():
        started.set()
        texfit.shutdown_pool()

    def acquire():
        worker.start()
        started.wait(2)
        worker.join(0.05)
        return pool

    worker = threading.Thread(target=close)
    with patch.object(texfit, '_pool', pool), patch.object(texfit, '_get_pool', acquire):
        with texfit._using_pool():
            worker.join(2)
            ok('取得编码池期间的关闭请求延迟到释放后', not worker.is_alive() and not closed)
        ok('归还后只关闭一次', closed == [True])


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
    put_mod(sw, 0, h)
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


def test_code_probe(new_dir):
    """替换前看游戏代码有没有被占用：手机上不能直接打开游戏文件，有的手机看得到却不让打开（2026-12-28 反馈：一直报被占用，替换不了）。"""
    from unittest.mock import patch
    from svwb_skinswap import core_apply, gamefs

    class Phone:
        """安装包里的 svfs 那样的读写通道。"""
        def __init__(self):
            self.local = gamefs.LocalFS()

        def __getattr__(self, name):
            return getattr(self.local, name)
    sw, fs = fake_sw(new_dir(), n=1)
    p = sw._path(fs[0][0])
    sw.code_files = lambda strict=False: [p]

    def denied(q, *a, **k):
        raise PermissionError(13, 'Permission denied', str(q))

    def undo():
        try:
            with patch.object(core_apply, 'open', denied, create=True), patch.object(core_apply.time, 'sleep', lambda s: None):
                return sw._undo_code()
        except RuntimeError as ex:
            return str(ex)
    ok('电脑上游戏代码打不开：说明被占用，不替换', '占用' in str(undo()))
    keep = gamefs.FS
    for name, wrap in (('直接', lambda f: f), ('带重连', gamefs._AndroidRecoverFS)):
        gamefs.FS = wrap(Phone())
        try:
            ok(f'手机上看得到、不让直接打开（{name}）：照常替换', undo() == 0, undo())
            with gamefs.buffered():
                ok('    攒着写的时候也一样', undo() == 0, undo())
        finally:
            gamefs.FS = keep


def test_seal(new_dir):
    """以前版本的记录没有备份摘要：能证明是官方原版的补上，来源不明的不动。"""
    sw, fs = fake_sw(new_dir(), n=4, online=False)
    other = b'OTHER-MOD' * 100
    write(sw._path(fs[1][0]), other)
    for i in range(4):
        put_mod(sw, i, fs[i][0])
    files = sw.state['files']
    for rec in files.values():
        rec.pop('backup_sha', None)
        rec.pop('backup_stat', None)
    write(sw._backup_path(fs[2][0]), b'!' * len(fs[2][1]))             # 等长、已经坏了
    os.remove(sw._backup_path(fs[3][0]))
    ok('要停就不做', sw.seal_backups(stop=lambda: True) == (0, 0))
    ok('旧备份补摘要：只补能证明是官方原版的', sw.seal_backups() == (1, 3) and [bool(files[h].get('backup_sha')) for h, _r in fs] == [True, False, False, False]
       and read(sw._backup_path(fs[1][0])) == other, files)
    bp, raw = sw._backup_path(fs[0][0]), fs[0][1]
    write(bp, raw[:-1] + bytes([raw[-1] ^ 1]))
    os.utime(bp, ns=(1, 1))
    ok('    之后等长损坏能认出来，不写回游戏', sw._good_backup(fs[0][0], files[fs[0][0]]) is None)


def test_unfinished(new_dir):
    """写到一半被强行关掉（2026-12-24）：没来得及记账的、记录还是再上一次内容的，还原和下次替换都不能漏。"""
    def half():
        sw, fs = fake_sw(new_dir(), n=6)
        for i in range(3):
            put_mod(sw, i, fs[i][0])
        sw.state['inc_dirty'] = True
        write(sw._path(fs[1][0]), b'AGAIN' * 700)                 # 有记录的，刚被重写
        write(sw._path(fs[2][0]), fs[2][1])                       # 有记录的，游戏已经换回原版
        for i in (3, 4):                                          # 这次新写的
            h = fs[i][0]
            sw._make_backup(h, f'res{i}', sw._rows()[f'res{i}'], sw._path(h))
            if i == 3:                                            # 4：备份好了，还没写就断了
                write(sw._path(h), b'NEW' * 900)
        return sw, fs
    sw, fs = half()
    got = sw._revert_locked()
    ok('写到一半被关掉，再全部还原：每个文件都回到原版', got == (3, 1) and all(read(sw._path(h)) == r for h, r in fs)
       and not sw.state['files'] and not sw.last_unreverted, (got, [read(sw._path(h)) == r for h, r in fs]))
    sw, fs = half()
    n = sw._claim_unfinished()
    ok('    下次替换之前：记录补对、备份都在', n == 2 and all(sw._rec_intact(fs[i][0], sw.state['files'][fs[i][0]]) for i in (0, 1, 3))
       and fs[4][0] not in sw.state['files'] and sw._settle_files() == {fs[0][0], fs[1][0], fs[3][0]}, (n, sw.state))
    sw, fs = half()
    sw.state['inc_dirty'] = False
    ok('    上次正常做完的：不去动记录', sw._claim_unfinished() == 0 and len(sw.state['files']) == 3)
    sw, fs = half()
    h = fs[3][0]
    original = sw._read_game

    def locked(path):
        if path == sw._path(h):
            raise PermissionError('busy')
        return original(path)

    sw._read_game = locked
    try:
        for again in ('', '（连着第二次）'):
            try:
                sw._revert_locked()
                ok('未记账的文件被占用时不能报告成功' + again, False)
            except OSError:
                ok('未记账的文件被占用时保留恢复标记和备份' + again, sw.state.get('inc_dirty') and os.path.isfile(sw._backup_path(h)))
    finally:
        sw._read_game = original
    sw._revert_locked()
    ok('解除占用后重试可完整还原', all(read(sw._path(k)) == raw for k, raw in fs))


def test_restore_caches(new_dir):
    """一键还原原版之后，按主数据缓存的表都要重读（2026-12-24 漏过皮肤表和插画表）。"""
    sw, _fs = fake_sw(new_dir())
    sw._io_lock, sw._pre_lock, sw._pre = threading.RLock(), threading.Lock(), None
    names = ('_master_cache', '_labels_cache', '_lsm_cache', '_him_cache')
    for k in names:
        setattr(sw, k, ('H', {}))
    sw.restore_foreign([])
    ok('一键还原原版：主数据的几份缓存都清掉', not [k for k in names if k in vars(sw)], list(vars(sw)))


def test_busy(new_dir):
    """2026-12-22：游戏文件正被别的程序占着读不了，不能当成「文件没了」去删备份；登录界面、配置文件同理。"""
    from svwb_skinswap import core, core_apply, gamefs, server, titlescreen
    core_apply.time = types.SimpleNamespace(**{**vars(time), 'sleep': lambda s: None})
    locked, real = set(), gamefs.LocalFS.read

    def locked_read(self, p):
        if os.path.normcase(str(p)) in locked:
            raise PermissionError(13, '文件被占用')
        return real(self, p)
    gamefs.LocalFS.read = locked_read
    try:
        for how in ('全部还原', '只还原一部分', '替换前整理'):
            sw, fs = fake_sw(new_dir())
            mods = [put_mod(sw, i, h) for i, (h, _r) in enumerate(fs)]
            h, raw = fs[1]
            locked.add(os.path.normcase(sw._path(h)))
            if how == '全部还原':
                right = sw._revert_locked() == (2, 0) and (sw.last_unreverted, sw.last_busy) == (1, 1) and list(sw.state['files']) == [h]
            elif how == '只还原一部分':
                right = sw._revert_files([x for x, _r in fs]) == 2 and list(sw.state['files']) == [h] and list(sw._stuck) == [h]
            else:
                try:
                    sw._settle_files()
                    right = False
                except RuntimeError as ex:
                    right = '占用' in str(ex) and len(sw.state['files']) == 3
            locked.clear()
            ok(f'{how}时文件被占用：备份和记录都留着，游戏里的没动', right and read(sw._backup_path(h)) == raw and read(sw._path(h)) == mods[1], sw.logs)
            sw._stuck = {}
            sw._revert_locked()
            ok('    不占用以后再还原一次就好', all(read(sw._path(x)) == r for x, r in fs) and not sw.state['files'] and not sw.last_unreverted)
        sw, fs = fake_sw(new_dir())
        put_mod(sw, 0, fs[0][0])
        os.remove(sw._path(fs[0][0]))
        ok('文件真的没了：照旧清掉记录和备份', sw._revert_locked() == (0, 1) and not sw.state['files'] and not os.listdir(sw.backup_dir))
        n = [0]

        def once(self, p):
            n[0] += 1
            if n[0] == 1:
                raise PermissionError(13, '一下子')
            return real(self, p)
        sw, fs = fake_sw(new_dir(), n=1)
        put_mod(sw, 0, fs[0][0])
        gamefs.LocalFS.read = once
        ok('只被占用一下：等一等就读到了，正常还原', sw._revert_locked() == (1, 0) and read(sw._path(fs[0][0])) == fs[0][1])
        gamefs.LocalFS.read = locked_read

        # 登录界面
        sw, fs = fake_sw(new_dir())
        p, bk = titlescreen.carrier_path(sw.data_dir), sw.title_backup_dir()
        write(p, b'MINE')
        write(titlescreen._bak_path(bk), b'ORIG')
        titlescreen._save_rec(bk, {'orig': core.sha1(b'ORIG'), 'new': core.sha1(b'MINE')})
        w, gamefs.LocalFS.write_atomic = gamefs.LocalFS.write_atomic, lambda self, p, d: (_ for _ in ()).throw(PermissionError(13, '写不进去'))
        try:
            sw._revert_locked()
        finally:
            gamefs.LocalFS.write_atomic = w
        ok('登录界面放不回去：备份留着，提示有没还原的', read(titlescreen._bak_path(bk)) == b'ORIG' and sw.last_unreverted == 1 and sw.state.get('title_left'), sw.state)
        ok('    再还原一次就放回去了，备份清掉', sw._revert_locked() == (1, 0) and read(p) == b'ORIG' and not os.listdir(bk) and 'title_left' not in sw.state)
    finally:
        gamefs.LocalFS.read, core_apply.time = real, time

    # 还原结果的说明
    for left, busy, want, no in ((2, 2, '占用', '原版备份丢了'), (3, 1, '2 个的原版备份丢了', '没有这句')):
        out = []
        b = backend(server, new_dir(), cfg={'swaps': []})
        b.sw = types.SimpleNamespace(state={}, revert_all=lambda: (1, 0), last_unreverted=left, last_busy=busy, is_intl=lambda: False)
        b._start_task = lambda kind, label, fn, user=False: out.append(fn())                       # noqa: B023
        b.revert()
        ok(f'还原结果：{busy} 个被占用、{left - busy} 个备份丢了，分开说', want in out[0][0] and no not in out[0][0] and out[0][1] == {'unreverted': left}, out)


def test_cfg(new_dir):
    """2026-12-22：配置文件读不了时，不能当成没有设置、再把原来的覆盖掉。"""
    from svwb_skinswap import core_base, server
    core_base.time = types.SimpleNamespace(**{**vars(time), 'sleep': lambda s: None})
    try:
        for old in (True, False):
            tmp = new_dir()
            b = backend(server, tmp)
            b.cfg = b._load_cfg()
            ok('第一次运行没有配置：不报问题', not b._cfg_trouble and b.cfg['swaps'] == [])
            b.cfg['names'] = {'1': '第一版'}
            b._save_cfg()
            b.cfg = b._load_cfg()
            if old:
                b._keep_good_cfg()
            pic = os.path.join(tmp, 'custom_cards', 'mine.png')
            write(pic, b'x')
            write(b.cfg_path, b'\0' * 300)                         # 断电后常见：全是 0
            b.cfg = b._load_cfg()
            ok(f'配置坏了、{"有" if old else "没有"}上次的副本：{"用副本" if old else "按没有设置打开"}，写明原因',
               (b.cfg.get('names') == {'1': '第一版'}) == old and '读不了' in b._cfg_trouble, (b.cfg, b._cfg_trouble))
            b.sw = None
            b._prune_custom_card_files()
            b._save_cfg()
            aside = [f for f in os.listdir(tmp) if '读不了的' in f]
            ok('    存新设置时原来那份另存，不覆盖；用不到的图先不删', len(aside) == 1 and read(os.path.join(tmp, aside[0])) == b'\0' * 300
               and json.loads(read(b.cfg_path)) and os.path.exists(pic), os.listdir(tmp))
            b._save_cfg()
            ok('    只另存一次', len([f for f in os.listdir(tmp) if '读不了的' in f]) == 1)
        n, real = [0], open

        def busy(p, *a, **k):
            if str(p).endswith('config.json') and n[0] < 2:
                n[0] += 1
                raise PermissionError(13, '占用')
            return real(p, *a, **k)
        core_base.open = busy
        try:
            got = b._load_cfg()
        finally:
            del core_base.open
        ok('配置只被占用一下：等一等照常读到', n[0] == 2 and not b._cfg_trouble and got['game_dir'] == '')
    finally:
        core_base.time = time


def test_schema(new_dir):
    """设置和替换记录的格式版本（2026-12-26）：旧文件照常升级；更新的工具写的，设置先另存、替换记录不接着用。"""
    from svwb_skinswap import core, core_base, server, server_config
    ok('升级步数和格式版本一致', len(server_config.CFG_STEPS) == core_base.CFG_SCHEMA)
    tmp = new_dir()
    b = backend(server, tmp)
    write(b.cfg_path, json.dumps({'frame_gold': True, 'swaps': [['1001', '1002', ['other']]], 'names': {'1': 'a'}}).encode())
    b.cfg = b._load_cfg()
    ok('没有版本号的旧设置：照常升级', 'frame_gold' not in b.cfg and 'home' in b.cfg['swaps'][0][2] and not b._cfg_trouble, b.cfg)
    b._save_cfg()
    got = json.loads(read(b.cfg_path))
    ok('存盘写上版本号，程序里用的那份不带', got['schema'] == core_base.CFG_SCHEMA and got['schema_by'] == server.VERSION and 'schema' not in b.cfg)
    new = json.dumps({**got, 'schema': 99, 'schema_by': '9.9.9', 'later': 1}).encode()
    write(b.cfg_path, new)
    b.cfg = b._load_cfg()
    ok('更新的工具存的设置：能用的照用，写明原因', b.cfg['names'] == {'1': 'a'} and '9.9.9' in b._cfg_trouble, b._cfg_trouble)
    b._save_cfg()
    aside = [f for f in os.listdir(tmp) if '更新版本的' in f]
    ok('    原来那份另存，新设置项也留着', len(aside) == 1 and read(os.path.join(tmp, aside[0])) == new and json.loads(read(b.cfg_path))['later'] == 1)
    b.cfg = b._load_cfg()
    ok('    只提示一次', not b._cfg_trouble)

    tmp = new_dir()
    sw, fs = fake_sw(tmp, n=2, online=False)
    sw.state_path, sw.state_broken = os.path.join(tmp, 'state_x.json'), ''
    del sw._save_state
    put_mod(sw, 0, fs[0][0])
    sw.state.update(engine='inplace')
    sw._save_state()
    got = json.loads(read(sw.state_path))
    ok('替换记录写上版本号，读回来和原来一样', got['schema'] == core_base.STATE_SCHEMA and sw._load_state() == sw.state and 'schema' not in sw.state)
    newer = json.dumps({**got, 'schema': 99, 'schema_by': '9.9.9'}).encode()
    write(sw.state_path, newer)

    def refused(fn):
        try:
            fn()
        except core.StateNewer as ex:
            return '9.9.9' in str(ex) and '更新工具' in str(ex)
        return False
    ok('更新的工具写的替换记录：不接着用，提示更新工具，文件不动', refused(sw._load_state) and read(sw.state_path) == newer)
    sw.state, sw.mirror_dir = {}, os.path.join(tmp, 'mirror')
    write(os.path.join(sw.mirror_dir, core.MIRROR_STATE), newer)
    ok('卸载保留的那份也一样', refused(sw._adopt_mirror) and not sw.state.get('files'))


def test_state(new_dir):
    """2026-12-22：替换记录读不了时，不能当成空记录接着用（改过的文件认不出来，以后没法还原）。"""
    from svwb_skinswap import core, core_base, server
    core_base.time = types.SimpleNamespace(**{**vars(time), 'sleep': lambda s: None})
    old_open = open

    def fresh(n=4):
        """换好 n - 1 个文件、存过记录的工具；返回 (sw, 文件, 重新打开后的 sw)。"""
        tmp = new_dir()
        sw, fs = fake_sw(tmp, n=n, online=False)
        sw.state_path, sw.state_broken = os.path.join(tmp, 'state_x.json'), ''
        del sw._save_state
        for i, (h, _r) in enumerate(fs[:-1]):
            put_mod(sw, i, h)
        sw.state.update(engine='inplace', time=1, hotfix={'View.bytes': [1]})
        sw._save_state()

        def again():
            sw.state = sw._load_state()
            return sw
        return sw, fs, again
    try:
        sw, fs, again = fresh()
        ok('记录正常：照旧读到，不算坏', len(again().state['files']) == 3 and not sw.state_broken)
        for bak in (True, False):
            sw, fs, again = fresh()
            if not bak:
                os.remove(sw.state_path + '.bak')
            else:                                  # 最近一次替换多写了一个文件，还没存进副本就坏了
                write(sw._path(fs[3][0]), b'MOD3' * 500)
                write(sw._backup_path(fs[3][0]), fs[3][1])
                write(sw._path(fs[0][0]), fs[0][1])          # 这个已经被游戏换回原版
            write(sw.state_path, b'\0' * 500)
            again()
            sw.repair_state()
            want = {h for h, _r in (fs[1:] if bak else fs[:3])}
            aside = [f for f in os.listdir(sw.state_dir) if '读不了的' in f]
            ok(f'记录坏了、{"有" if bak else "没有"}副本：对照备份补全，坏的那份另存', set(sw.state['files']) == want and len(aside) == 1
               and sw.state['inc_dirty'] and bool(sw.state.get('hotfix')) == bak and set(again().state['files']) == want and not sw.state_broken,
               (sw.state, aside))
            sw._code_patch = lambda: types.SimpleNamespace(revert=lambda rec: 0)
            sw._revert_locked()
            ok('    补全以后「全部还原」能还原干净', all(read(sw._path(h)) == r for h, r in fs) and not sw.state['files'])

        def busy(p, *a, **k):
            if str(p).endswith('state_x.json'):
                raise PermissionError(13, '占用')
            return old_open(p, *a, **k)
        sw, fs, again = fresh()
        was = read(sw.state_path)
        core_base.open = busy
        try:
            again()
            e = ''
        except core.StateBusy as ex:
            e = str(ex)
        finally:
            del core_base.open
        ok('记录被占用：报出来，不当成空记录，文件没动', '占用' in e and read(sw.state_path) == was, e)

        def boom(*a, **k):
            raise core.StateBusy(e)
        from svwb_skinswap import server_config
        old_sw, old_find, server_config.SkinSwapper, server_config.find_persistent = (
            server_config.SkinSwapper, server_config.find_persistent, boom, lambda p: p)
        try:
            b = backend(server, new_dir(), cfg={'swaps': []}, sw=None, is_phone=lambda: False)
            b.set_game_dir(b.data_dir)
            got = None
        except server.ApiError as ex:
            got = ex
        finally:
            server_config.SkinSwapper, server_config.find_persistent = old_sw, old_find
        ok('    界面上说明原因', got is not None and '占用' in str(got) and b.sw is None, got)
        sw, fs, again = fresh()
        sw.state['inc_dirty'] = True
        sw.state['files'].popitem()
        sw._save_state()
        ok('替换做到一半：副本还是上一份完整的', len(json.loads(read(sw.state_path + '.bak'))['files']) == 3)
    finally:
        core_base.time = time


def test_need(new_dir):
    """2026-12-22：只换了一代主战者、战场背景、卡面的人，检查和启动时也要认。"""
    from svwb_skinswap import server
    MOVED = '游戏更新替换了已改的资源'

    def make(cfg, state, why=MOVED):
        b, ran = backend(server, new_dir(), cfg={'swaps': [], 'auto_rescan': True, **cfg}, health=None, upgrade_notice=None), []
        b.sw = types.SimpleNamespace(state=state, tracker_wanted=lambda: False, is_intl=lambda: False, update_reasons=lambda s: [why] if why else [],
                                     needs_update=lambda s: (bool(why), why or '没有变化'), estimate_seconds=lambda x: 1)
        b._engine_swaps = lambda: list(b.cfg['swaps'])
        b._classic_plan = lambda: [tuple(x) for x in b.cfg.get('classic') or []]
        b._do_apply, b.is_phone = (lambda *a, **k: None), lambda: False
        b._start_task = lambda kind, label, fn, user=False: ran.append(kind)
        return b, ran
    done = {'time': 1, 'files': {'H': {}}}
    stage = {'1': {'file': 'a.png', 'sha1': '0' * 40, 'pos': 'fill'}}
    for name, cfg in (('一代主战者', {'classic': [['1001', '3101']]}), ('战场背景', {'stages': stage}), ('改名', {'names': {'1': '甲'}})):
        b, ran = make(cfg, done)
        ok(f'只换了{name}：检查认得出要更新', b._needs_update([]) == (True, MOVED), b._needs_update([]))
        ok('    游戏更新冲掉了：启动时自动重新替换', b.auto_check() is True and ran == ['apply'] and b.health['game'], (ran, b.logs))
        b, ran = make(cfg, done)
        b.cfg['auto_rescan'] = False
        ok('    没开自动的：只提醒', b.auto_check(allow_apply=False) is False and not ran and b.health['need'] and '一键替换' in b.logs[-1], b.logs)
        b, ran = make(cfg, done, '登录界面的设置改了，需要重新替换一次')
        ok('    只是改了设置：不自己动手', b.auto_check() is False and not ran, ran)
        b, ran = make(cfg, {'files': {}, 'applied': []})
        ok('    全部还原过：不会自己写回去', b.auto_check() is False and not ran, ran)
    b, ran = make({}, {'files': {}, 'applied': []})
    ok('什么都没设：没有设置替换', b._needs_update([]) == (False, '没有设置替换') and not b._written())
    b, ran = make({'swaps': [['1001', '1003']]}, {'files': {}, 'applied': []})
    ok('有换皮的和以前一样', b.auto_check() is True and ran == ['apply'])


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
    for phone, intl, mode, pet, want in ((False, False, 'custom', None, 'apply'), (False, False, 'off', None, 'revert'),
                                         (True, False, 'custom', None, 'revert'), (False, True, 'custom', None, 'revert'),
                                         (False, False, 'off', 1000100, 'apply')):
        got = []
        b = backend(server, new_dir(), cfg={'swaps': [], 'title_screen': {'mode': mode}}, is_phone=lambda p=phone: p)
        b.sw = types.SimpleNamespace(state={}, tracker_wanted=lambda: False, is_intl=lambda i=intl: i, pet_code=lambda p=pet: p,
                                     _can_card_art=lambda: True)
        b._sync_sw, b._engine_swaps = lambda sw: None, lambda: []
        b._classic_plan = b._avatar = lambda: []
        b._stages = lambda: {}
        b._start_task = lambda kind, label, fn, user=False: got.append(kind)
        b.apply()
        ok(f'只设了{"伙伴显示" if pet else "登录界面"}（{"手机" if phone else "国际服" if intl else "电脑国服"}，{mode}）→ {want}', got == [want], got)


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


def test_start_queue(new_dir):
    """连点几下 exe：后一个要等前一个占住端口、开好窗口；前一个中途没了也不会一直等。"""
    import subprocess
    if os.name != 'nt':
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = ('import sys, time; sys.path.insert(0, sys.argv[1]); from svwb_skinswap import server; q = server.StartQueue(); q.NAME = sys.argv[2]\n'
            't = time.time(); q.enter(float(sys.argv[4])); print("in", round(time.time() - t, 1), flush=True); time.sleep(float(sys.argv[3]))\n'
            'if sys.argv[5] == "leave": q.leave()\nprint("out", flush=True)')
    name = f'svwb_test_{os.getpid()}'
    go = lambda hold, limit, how: subprocess.Popen([sys.executable, '-c', code, root, name, str(hold), str(limit), how],       # noqa: E731
                                                   stdout=subprocess.PIPE, text=True)
    for how, what in (('leave', '前一个还没开好，后一个等着'), ('die', '前一个中途退出，后一个接着启动')):
        a = go(2, 30, how)
        a.stdout.readline()
        b = go(0, 30, 'leave')
        waited = float(b.stdout.readline().split()[1])
        ok(f'连点两下 exe：{what}', 0.5 < waited < 10 and a.wait(20) == 0 and b.wait(20) == 0, waited)
    a = go(5, 30, 'leave')
    a.stdout.readline()
    b = go(0, 1, 'leave')
    waited = float(b.stdout.readline().split()[1])
    ok('连点两下 exe：前一个卡住时不会一直等', 0.8 < waited < 3, waited)
    a.kill()
    b.wait(20)


def test_takeover(new_dir):
    """2026-12-19：换了新 exe，窗口却连着旧后台、显示旧页面。旧后台说不清自己是哪一份时，要让它退出再接手。"""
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

    def ask(method, path, cookie=None, again=3):
        c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=10)
        c.request(method, path, (b'PK' + b'0' * 98 if 'install' in path else b'{}') if method == 'POST' else None,
                  {**({'X-SVWB': '1', 'Content-Type': 'application/zip' if 'install' in path else 'application/json'} if method == 'POST' else {}), **({'Cookie': cookie} if cookie else {})})
        try:
            r = c.getresponse()
            r.read()
        except ConnectionError:              # 被拒绝的请求，正文没读就关了连接：Windows 有时直接断开，收不到 403，再问一次
            if not again:
                raise
            return ask(method, path, cookie, again - 1)
        finally:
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
        start(True)
        paths = [('GET', '/api/log/export'), ('GET', '/api/checkup/export'), ('GET', '/api/tracker'), ('POST', '/api/restore_foreign'),
                 ('POST', '/api/restore_meta'), ('POST', '/api/import_elsewhere'), ('POST', '/api/mods/import'), ('POST', '/api/profiles')]
        got = {p: ask(m, p) for m, p in paths}
        ok('手机：界面打开以前，带出日志、还原、导入这些也一样不收', set(got.values()) == {403}, got)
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


def test_missing_retry(new_dir):
    from svwb_skinswap.server import Backend
    sw, _ = fake_sw(new_dir(), 1)
    b = Backend.__new__(Backend)
    b.sw = sw
    sw.quick_intact = lambda: True
    sw._inc_missing, sw._inc_skip, sw._inc_env, sw._inc_target = {}, set(), {}, {}
    sw._file_ok = lambda r: False
    sw._inc_missing_file('skin:1', 'res0')
    sw._inc_missing_file('cards', 'not-in-index')
    sw._inc_finish(None, None, {})
    sw.state['fp'] = 'same'
    ok('缺失资源没有变化时复用，输入变了仍替换', b._quick_skip_ok('same') and not b._quick_skip_ok('changed'))
    sw._file_ok = lambda r: True
    ok('补齐一个文件只重试相关组', not b._quick_skip_ok('same') and sw.retry_groups() == {'skin:1'})
    sw._file_ok = lambda r: False
    sw.quick_intact = lambda: False
    ok('备份缺失时不能跳过', not b._quick_skip_ok('same'))
    sw.quick_intact = lambda: True
    sw._inc_note_skip('cards')
    sw._inc_finish(None, None, {})
    ok('同组有其他失败时不能跳过', sw.retry_groups() == {'cards'} and not b._quick_skip_ok('same'))
    sw.state['inc'].pop('waiting')
    ok('旧版没有缺失清单时全部重试', sw.retry_groups() == {'skin:1', 'cards'})


def test_partial_cleanup(new_dir):
    sw, _ = fake_sw(new_dir(), 0)
    sw.group_sigs = lambda swaps: {}
    sw.inc_env = lambda: {}
    sw._cancel_close = lambda: None
    orig = sw.custom_cards = {}
    sw.stages = {}
    edited = {}

    def busy(_items):
        sw.stages = edited  # 用户在准备期间改了方案
        raise PermissionError('模拟文件占用')
    sw._revert_files = busy
    try:
        sw._apply_locked([], None, {'cards'}, auto=True)
    except PermissionError:
        ok('增量还原失败：恢复未修改的设置，保留用户刚改的设置', sw.custom_cards is orig and sw.stages is edited)
        ok('增量还原失败：清掉临时设置，保留中断记录', sw._inc_only is None and sw._eff_stages is None
           and sw._eff_custom_cards is None and sw.state.get('inc_dirty'))
    else:
        ok('应当报告还原失败', False)


def test_shared_groups(_new_dir):
    from svwb_skinswap.core_apply import ApplyMixin
    sw = ApplyMixin()
    groups = [['master', 'd'], ['c', 'a'], ['b', 'c'], ['a', 'b', 'master'], ['e', 'f']]
    sw.state = {'files': {str(i): {'groups': g} for i, g in enumerate(groups)}}
    ok('共享资源：逆序链、环和独立项', sw.expand_shared({'a', 'x'}) == {'a', 'b', 'c', 'x'})
    ok('共享资源：主数据不会把无关组串起来', sw.expand_shared({'master', 'd'}) == {'master', 'd'})
    ok('共享资源：没有改动时不重做', sw.expand_shared(set()) == set())


if __name__ == '__main__':
    top = tempfile.mkdtemp(prefix='svwb_safety_')
    made = []

    def new_dir():
        made.append(os.path.join(top, str(len(made))))
        os.makedirs(made[-1])
        return made[-1]
    try:
        for t in (test_backup, test_code_probe, test_seal, test_unfinished, test_restore_caches, test_busy, test_cfg, test_schema, test_state, test_need, test_parallel, test_revert_plan, test_title_only, test_double_click, test_start_queue, test_takeover, test_phone_key,
                  test_cancel, test_shared_groups, test_partial_cleanup, test_missing_retry, test_quick_integrity, test_intl_original):
            t(new_dir)
    finally:
        shutil.rmtree(top, ignore_errors=True)
    print('ALL_SAFETY_TESTS_OK' if not bad else f'有 {len(bad)} 项不通过：{bad}')
    sys.exit(1 if bad else 0)
