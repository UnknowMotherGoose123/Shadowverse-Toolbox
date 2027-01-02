"""手机版「扫不到游戏目录」的自测：电脑上用假目录模拟手机，跑安装包里真正的 svapp.py 和 server 的接口函数。

python tools/test_phone_dirs.py
全部通过最后打印 ALL_PHONE_DIRS_TESTS_OK。只在系统临时目录下 svwb_ 开头的目录里读写，用完删掉。
"""
import os
import re
import shutil
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'android', 'app', 'src', 'main', 'python')]
sys.stdout.reconfigure(encoding='utf-8')
TMP = tempfile.mkdtemp(prefix='svwb_phonedirs_')
PHONE = os.path.join(TMP, 'phone')
INTL = 'jp.co.cygames.ShadowverseWorldsBeyond'
CN = 'com.netease.yzs'
bad = []


def real(p):
    """手机路径 → 假目录（Windows 的 abspath 会加上盘符，去掉）。读不到的私有目录按没权限处理。"""
    p = re.sub(r'^[A-Za-z]:', '', str(p)).replace('\\', '/')
    return None if p.startswith('/data/') else os.path.join(PHONE, p.lstrip('/'))


class GameFs:
    locked = set()

    @staticmethod
    def list(p):
        r = real(p)
        if not r or not os.path.isdir(r) or any(x in str(p) for x in GameFs.locked):
            return None
        out = ''
        for n in os.listdir(r):
            f = os.path.join(r, n)
            out += f'{"d" if os.path.isdir(f) else "f"}\t{os.path.getsize(f)}\t{int(os.path.getmtime(f) * 1000)}\t{n}\n'
        return out

    @staticmethod
    def listTreeFd(p):
        r, t = real(p), os.path.join(TMP, 'tree.txt')
        with open(t, 'w', encoding='utf-8', newline='\n') as fp:
            for d, ds, fs in os.walk(r):
                for n in ds + fs:
                    f = os.path.join(d, n)
                    rel = os.path.relpath(f, r).replace('\\', '/')
                    fp.write(f'{"d" if n in ds else "f"}\t{os.path.getsize(f)}\t0\t{rel}\n')
        return os.open(t, os.O_RDONLY)

    ready = staticmethod(lambda: True)
    rename = staticmethod(lambda src, dst: False)
    mkdirs = staticmethod(lambda path: False)
    delete = staticmethod(lambda path: os.remove(real(path)))
    isRunning = staticmethod(lambda pkg: False)
    whoami = staticmethod(lambda: 'uid=2000 pid=1')


def gopen(p, mode='rb'):
    return open(real(p), mode)


sm = types.ModuleType('svmobile')
sm.GameFs, sm.GAME_DIR, sm.gopen = GameFs, f'/storage/emulated/0/Android/data/{CN}/files', gopen


def glist(p):
    s = GameFs.list(p)
    return None if s is None else [(a == 'd', int(b), int(c), n) for a, b, c, n in
                                   (x.split('\t', 3) for x in s.splitlines())]


sm.glist = glist
sys.modules['svmobile'] = sm


def put(pkg, files):
    for rel, data in files.items():
        f = os.path.join(PHONE, 'storage', 'emulated', '0', 'Android', 'data', pkg, *rel.split('/'))
        os.makedirs(f if data is None else os.path.dirname(f), exist_ok=True)
        if data is not None:
            with open(f, 'wb') as fp:
                fp.write(data)


def ok(name, cond, info=''):
    print(('通过' if cond else '不通过'), name, '' if cond else info)
    if not cond:
        bad.append(name)


def err(fn):
    try:
        return None, fn()
    except server.ApiError as ex:
        return str(ex), None


try:
    import svapp
    import svfs
    from unittest.mock import patch
    from svwb_skinswap import core, fps, gamefs, server, server_config
    gamefs.set_backend(svfs.ShizukuFS())
    os.makedirs(os.path.join(TMP, 'data'))
    svapp._patch(server, core, fps, os.path.join(TMP, 'data'))
    picked = []

    class B(server.Backend):
        """只留和选目录有关的部分，不真的建界面后台。"""
        def __init__(self):
            self.cfg, self.sw, self.task = {}, None, None
            self.data_dir = TMP

        def diag(self):
            p = '/storage/emulated/0/Download/d.txt'
            os.makedirs(os.path.dirname(real(p)), exist_ok=True)
            with gopen(p, 'wb') as fp:
                fp.write('原报告'.encode())
            return {'text': '原报告', 'path': p}

    def reset():
        shutil.rmtree(PHONE, ignore_errors=True)
        os.makedirs(PHONE)
        GameFs.locked = set()
        gamefs.FS._dirs.clear()

    b = B()
    intl_dir = f'/storage/emulated/0/Android/data/{INTL}/files'

    # 1. 反馈里的情况：只有国际服，files 里两项，没有 meta / dat；旁边还装着赛马娘
    reset()
    put(INTL, {'files/il2cpp/a.dat': b'x' * 10, 'files/UnityCache': None, 'cache/t': b'1'})
    put('jp.co.cygames.umamusume', {'files/x': b'1'})
    ok('扫描不到时不把国服默认位置当成检测到', b.detect() == [], b.detect())
    e, _ = err(b.browse_dir)
    ok('重新扫描：说明是国际服、列出两项、教怎么判断', e and '国际服' in e and 'il2cpp/' in e and 'UnityCache/' in e and '私有目录' in e
       and 'umamusume' not in e, e)
    print('   ', e)
    e, _ = err(lambda: b.choose_dir(intl_dir))
    ok('手动添加：同样的说明', e and '国际服' in e and 'il2cpp/' in e, e)
    old_pkg, seen = svapp._current['pkg'], []
    with patch.object(core, 'find_persistent', return_value=intl_dir), \
            patch.object(server_config, 'find_persistent', side_effect=lambda _p: seen.append(svapp._current['pkg'])):
        err(lambda: b.set_game_dir(intl_dir))
    ok('换目录：载入途中查的就是新游戏，没换成再换回去', seen == [INTL] and svapp._current['pkg'] == old_pkg, (seen, svapp._current))
    e, _ = err(lambda: b.set_game_dir(sm.GAME_DIR, auto_check=True, auto_pick=True))      # svapp.start 一个都没扫到时这样调
    ok('启动时：不再报国服目录不存在', e and '国际服' in e and CN not in e, e)
    r = b.diag_report()
    ok('诊断：列出目录内容，另存的文件也补上', 'files/il2cpp/' in r['text'] and '没有权限读' in r['text'] and r['text'].startswith('原报告')
       and gopen(r['path']).read().decode('utf-8') == r['text'], r['text'])
    print(r['text'])
    from svwb_skinswap import phonedirs
    ok('调试模式只统计实际资源目录', phonedirs.compatibility([{'persist': None}, {'persist': intl_dir}])['found'] == 1)
    with patch.object(GameFs, 'whoami', return_value='uid=0 pid=9'):
        ok('Root 未找到资源时提示兼容限制', '尚未在真机上验证' in phonedirs.compatibility([])['hint'])
        e, _ = err(b.browse_dir)
        ok('Root 不等于私有目录已兼容', '已使用 Root' in e and '尚未在真机上验证' in e and '调试权限' not in e, e)
    with patch.object(GameFs, 'whoami', side_effect=OSError()):
        status = phonedirs.compatibility([{'persist': intl_dir}])
        ok('服务不可用时已发现目录也不误报授权', status['mode'] == 'unknown' and '授权' in status['hint']
           and '重新扫描' in status['hint'] and '已找到资源' not in status['hint'])
        ok('身份查询失败时仍能生成诊断', '无法确认文件服务权限' in b.diag_report()['text'])
    import svdiag
    from unittest.mock import MagicMock
    java = MagicMock()
    app = java.jclass.return_value.getPlatform.return_value.getApplication.return_value
    app.getPackageManager.return_value.getPackageInfo.return_value = types.SimpleNamespace(
        versionName='2.7.7', versionCode=9, lastUpdateTime=0)
    methods = app.getClassLoader.return_value.loadClass.return_value.getDeclaredMethods
    methods.return_value = [types.SimpleNamespace(getName=lambda: 'fitBars')]
    with patch.dict(sys.modules, {'java': java}):
        lines = []
        svdiag._basic(lines, None)
        ok('通过应用加载器读取状态栏适配信息', '状态栏留位置：有' in ''.join(lines))
        methods.side_effect = RuntimeError('无法反射')
        lines = []
        svdiag._basic(lines, None)
        ok('反射失败时仍显示安装包版本', '安装包：2.7.7' in ''.join(lines) and '状态栏留位置：未知' in ''.join(lines))

    reset()
    ext = f'/storage/ABCD-1234/Android/data/{INTL}/files'
    for folder in (ext, ext + '/svtoolbox_backup/old', ext.replace('/data/', '/media/')):
        os.makedirs(real(folder + '/dat'))
        with gopen(folder + '/meta', 'wb') as fp:
            fp.write(b'm')
    diag = b.diag_report()['text']
    ok('仅外置卷有资源时能诊断，排除备份，不自动写入', ext in diag and ext.replace('/data/', '/media/') in diag
       and 'svtoolbox_backup' not in diag and b.detect() == [], diag)

    # 2. 资源在更深的位置：能找到
    reset()
    put(INTL, {'files/v1/Persistent/meta': b'm', 'files/v1/Persistent/dat/AA/f': b'd', 'svtoolbox_backup/k/meta': b'm', 'svtoolbox_backup/k/dat/x': b'd'})
    ds = [x['dir'] for x in b.detect()]
    ok('更深的位置能找到，备份文件夹不算', ds == [intl_dir + '/v1/Persistent'], ds)
    ok('国际服认得出来', b.detect()[0]['kind'] == 'intl', b.detect())

    # 2b. 上次「重新扫描」在更深处找到的目录：下次打开直接接着用，不用再扫一遍
    deep, calls, real_set = ds[0], [], server.Backend.set_game_dir
    b.cfg, b.game_error = {'game_dir': deep}, None
    b.set_game_dir = lambda p, **k: calls.append(p) if p == deep else real_set(b, p, **k)
    e, _ = err(lambda: b.set_game_dir(sm.GAME_DIR, auto_check=True, auto_pick=True))
    b.game_error = e                                      # svapp.start 接着会记下这次的报错
    for _ in range(40):
        if calls:
            break
        time.sleep(0.05)
    ok('更深的目录：下次打开自动接着用', e and '上次用的' in e and calls == [deep], (e, calls))
    b = B()
    b.cfg = {'game_dir': intl_dir + '/v9/没了'}
    e, _ = err(lambda: b.set_game_dir(sm.GAME_DIR, auto_check=True, auto_pick=True))
    ok('上次的目录没了：照旧说明情况', e and '上次用的' not in e, e)
    b = B()

    # 3. 正常的手机：和以前一样
    reset()
    put(INTL, {'files/meta': b'm', 'files/dat/AA/f': b'd'})
    ds = b.detect()
    ok('正常目录照常扫到', [x['dir'] for x in ds] == [intl_dir] and ds[0]['persist'], ds)

    # 3b. Shizuku 用 root 启动：以前写成 root 的文件改回游戏自己的，旧安装包没有这个功能时提醒（2026-12-24）
    said, asked = [], []
    java = types.ModuleType('java')
    keep = sys.modules.get('java')
    sys.modules['java'] = java
    phone = B()
    phone.demo = False
    phone.log = lambda text, level='info': said.append((level, text))
    owner = types.SimpleNamespace(persist=intl_dir)

    def run(who, reply=None):
        fake = types.SimpleNamespace(whoami=lambda: who)
        if reply is not None:
            fake.fixOwners = lambda root: asked.append(root) or reply
        java.jclass = lambda name: fake
        said.clear()
        asked.clear()
        return phone._fix_phone_owner(owner), [x for x, _t in said]
    try:
        ok('平常的 shell 身份：什么都不做', run('uid=2000 pid=9', '5 0') == (0, []) and not asked)
        ok('root：改好了几个写进日志', run('uid=0 pid=9', '123 0') == (123, ['ok']) and asked == [intl_dir] and '123 个' in said[0][1], said)
        ok('root：没有要改的不出声', run('uid=0 pid=9', '0 0') == (0, []), said)
        ok('root：有改不成的要说', run('uid=0 pid=9', '3 2') == (3, ['ok', 'warn']) and '2 个' in said[1][1], said)
        ok('root：旧安装包提醒装新的或换启动方式', run('uid=0 pid=9') == (0, ['warn']) and '安装包' in said[0][1] and 'ADB' in said[0][1], said)
        ok('服务说这个目录不用管', run('uid=0 pid=9', '') == (0, []), said)
    finally:
        sys.modules.pop('java')
        if keep is not None:
            sys.modules['java'] = keep

    # 文件服务因归属修复失败拒绝写入，原文件不能被替换。
    reset()
    put(INTL, {'files/a': b'old'})
    path = intl_dir + '/a'
    try:
        gamefs.FS.write_atomic(path, b'new')
        ok('重命名失败不能报告成功', False)
    except OSError:
        ok('写入被拒绝时保留原文件并清理临时文件',
           gamefs.FS.read(path) == b'old' and not os.path.exists(real(path + '.svwbtmp')))
    try:
        gamefs.FS.makedirs(intl_dir + '/new')
        ok('目录归属修复失败不能报告成功', False)
    except OSError as ex:
        ok('目录归属修复失败时指出目录', intl_dir + '/new' in str(ex))

    # 3c. 以前自动选过赛马娘，影之诗没有资源：不能再打开赛马娘的目录（2026-12-25 审查）
    reset()
    uma = '/storage/emulated/0/Android/data/jp.co.cygames.umamusume/files'
    put('jp.co.cygames.umamusume', {'files/meta': b'm', 'files/dat/AA/f': b'd'})
    ok('扫描结果里没有赛马娘', svapp.scan_game_dirs() == [], svapp.scan_game_dirs())
    b, again = B(), []
    b.cfg, b._reopen_phone_dir = {'game_dir': uma}, again.append
    e, _ = err(lambda: b.set_game_dir(sm.GAME_DIR, auto_check=True, auto_pick=True))
    ok('上次选的是赛马娘：不再打开它', e and not again, (e, again))
    b = B()

    # 3d. 整个 dat 一次列出来；传到一半断开的不算数
    reset()
    put(INTL, {f'files/dat/{i:02d}/f': b'd' for i in range(20)})
    trees, lists, real_tree, real_list = [], [], GameFs.listTreeFd, GameFs.list
    GameFs.listTreeFd = staticmethod(lambda p: trees.append(p) or real_tree(p))
    GameFs.list = staticmethod(lambda p: lists.append(p) or real_list(p))
    try:
        there = lambda: sum(gamefs.FS.isfile(f'{intl_dir}/dat/{i:02d}/f') for i in range(20))      # noqa: E731
        ok('查几千个文件时整个 dat 只列一次', there() == 20 and trees == [intl_dir + '/dat'] and not lists, (trees, lists))

        # 平板上列一次就要十来秒：刚列完不能就算过期，不然每查一个文件都重新列一遍（2026-12-27 反馈：一直加载不出来）
        slow, now, wait_s = gamefs._AndroidRecoverFS(svfs.ShizukuFS()), [100.0], [0]

        def clock():
            t = now[0]
            now[0], wait_s[0] = now[0] + wait_s[0], 0       # 管道马上返回，时间花在后面的读取上
            return t

        def slow_tree(p):
            wait_s[0] = 12
            return trees.append(p) or real_tree(p)
        GameFs.listTreeFd = staticmethod(slow_tree)
        trees.clear()
        keep_time = svfs.time, getattr(gamefs, 'time', None)
        svfs.time = gamefs.time = types.SimpleNamespace(monotonic=clock)
        try:
            n = sum(slow.isfile(f'{intl_dir}/dat/{i:02d}/f') for i in range(20))
            ok('列一次要 12 秒：也只列一次', n == 20 and len(trees) == 1, (n, len(trees)))
            now[0] += 11
            slow.isfile(f'{intl_dir}/dat/00/f')
            ok('过了 10 秒照样重新列', len(trees) == 2, len(trees))
        finally:
            svfs.time, gamefs.time = keep_time

        pid = [1]

        def cut(p):
            pid.append(1)
            GameFs.whoami = staticmethod(lambda: f'uid=2000 pid={len(pid)}')         # 服务被系统结束，又重新起来
            with os.fdopen(real_tree(p), 'rb') as fp:
                data = fp.read()
            with open(os.path.join(TMP, 'half.txt'), 'wb') as fp:
                fp.write(data[:data.index(b'\n', len(data) // 2) + 1])
            return os.open(os.path.join(TMP, 'half.txt'), os.O_RDONLY)
        GameFs.listTreeFd = staticmethod(cut)
        GameFs.whoami = staticmethod(lambda: 'uid=2000 pid=1')
        gamefs.FS._dirs.clear()
        ok('传到一半断开：在的文件不会判成不存在', there() == 20, there())
    finally:
        GameFs.listTreeFd, GameFs.list = staticmethod(real_tree), staticmethod(real_list)
        GameFs.whoami = staticmethod(lambda: 'uid=2000 pid=1')

    # 3e. 导入一代数据包：没传完的不选；没导进去的不记成导过了；复制到一半断开不留半截
    import json
    import threading
    import zipfile
    down = os.path.join(PHONE, 'storage', 'emulated', '0', 'Download')
    os.makedirs(down)

    def pack(name, age, good=True):
        p = os.path.join(down, name)
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr('pack.json', json.dumps({'leaders': [{}] * 100}))
        if not good:
            with open(p, 'r+b') as fp:
                fp.truncate(60)
        os.utime(p, (time.time() - age,) * 2)
    got, notes = [], []
    b.lock, b.data_dir = threading.RLock(), os.path.join(TMP, 'imp')
    b._start_task = lambda kind, label, fn: fn()
    b._progress = lambda *a: None
    b._save_cfg = lambda: None
    b.log = lambda text, level='info': notes.append(text)
    real_act, server.Backend._activate_classic = server.Backend._activate_classic, lambda self, items: got.append([x[1] for x in items]) or ('ok', {})
    try:
        pack('坏.svpack', 0, False)
        e, _ = err(b.import_classic)
        ok('只有没传完的：说明是哪个文件', e and '坏.svpack' in e and not got, e)
        pack('好.svpack', 100)
        e, _ = err(b.import_classic)
        ok('旁边有完整的：选完整的', not e and got == [['好.svpack']] and any('坏.svpack' in x for x in notes), (e, got))
        ok('导进去了才记成导过了', len(b.cfg.get('classic_src_keys') or []) == 1, b.cfg)

        def fail(self, items):
            raise server.ApiError('不行')
        server.Backend._activate_classic, b.cfg = fail, {}
        e, _ = err(b.import_classic)
        ok('没导进去：不记', e == '不行' and not b.cfg.get('classic_src_keys'), b.cfg)

        def boom(*a):
            if '正在复制' in a[2]:
                raise OSError('断开了')
        shutil.rmtree(b.data_dir)               # 前面导入成功的那份本来就该留着，不算半截
        b._progress = boom
        for fn in (b.import_classic, b.import_sleeve1):
            pack('背.svsleeve', 0)
            try:
                fn()
            except OSError:
                pass
        left = [f for _d, _s, fs in os.walk(b.data_dir) for f in fs]
        ok('复制到一半断开：不留半截文件', left == [], left)
    finally:
        server.Backend._activate_classic = real_act
    b = B()

    # 3f. 数据导出到一半失败：不留下名字正常的半截 zip
    import svexport
    svexport.free_bytes = lambda: -1
    GameFs.mkdirs = staticmethod(lambda p: os.makedirs(real(p), exist_ok=True) or True)
    GameFs.rename = staticmethod(lambda src, dst: os.replace(real(src), real(dst)) or True)
    outs = lambda: sorted(os.listdir(real(svexport.OUT_DIR)))       # noqa: E731
    try:
        put(INTL, {'files/a': b'1' * 100})
        write, zipfile.ZipFile.writestr = zipfile.ZipFile.writestr, lambda *a, **k: (_ for _ in ()).throw(OSError(28, '空间不足'))
        try:
            r = json.loads(svexport.export(INTL))
        finally:
            zipfile.ZipFile.writestr = write
        ok('导出失败：不留半截', r['phase'] == 'error' and outs() == [], outs())
        r = json.loads(svexport.export(INTL))
        ok('导出成功：名字正常', r['phase'] == 'done' and [x[-4:] for x in outs()] == ['.zip', '.txt'], (r, outs()))
    finally:
        GameFs.mkdirs, GameFs.rename = staticmethod(lambda path: False), staticmethod(lambda src, dst: False)

    # 5. Root 模式私有目录 /data/user/<u|>/ 与 /data/data/ 支持（2026-12-30）
    real_fn = real
    priv_root = f'/data/user/0/{INTL}/files'
    data_root = f'/data/data/{INTL}/files'

    def real_with_priv(p):
        p = re.sub(r'^[A-Za-z]:', '', str(p)).replace('\\', '/')
        if p.startswith('/data/'):
            return os.path.join(PHONE, p.lstrip('/'))
        return real_fn(p)

    def put_abs(p, data):
        f = real_with_priv(p)
        os.makedirs(f if data is None else os.path.dirname(f), exist_ok=True)
        if data is not None:
            with open(f, 'wb') as fp:
                fp.write(data)

    reset()
    put(INTL, {'files/il2cpp/a.dat': b'x' * 10})
    put_abs(f'{priv_root}/meta', b'm')
    put_abs(f'{priv_root}/dat/AA/f', b'd' * 16)
    globals()['real'] = real_with_priv
    try:
        with patch.object(GameFs, 'whoami', return_value='uid=2000 pid=9'):
            ok('非 Root 不扫描私有目录', svapp.scan_game_dirs() == [] and phonedirs.usable(phonedirs.scan()) == [])
        with patch.object(GameFs, 'whoami', return_value='uid=0 pid=9'):
            found_sv = svapp.scan_game_dirs()
            found_pd = phonedirs.scan()
            usable_pd = phonedirs.usable(found_pd)
            ok('Root 扫到 /data/user/0 国际服私有目录', found_sv == [priv_root] and usable_pd == [priv_root], (found_sv, usable_pd))
            ok('Root 私有目录识别为国际服', [x['kind'] for x in b.detect()] == ['intl'], b.detect())
            comp = phonedirs.compatibility([{'persist': priv_root}])
            ok('Root 兼容提示说明私有目录和归属修正', comp['mode'] == 'root' and '私有目录' in comp['hint'] and '归属' in comp['hint'], comp)
            rep = phonedirs.report(found_pd)
            ok('Root 诊断只汇总一次私有目录并列出 meta/dat', rep.count(f'-- {priv_root}') == 1 and 'meta' in rep and 'dat' in rep, rep)
            # 当 /data/user/0 不存在时回退 /data/data
            shutil.rmtree(os.path.join(PHONE, 'data', 'user'), ignore_errors=True)
            put_abs(f'{data_root}/meta', b'm')
            put_abs(f'{data_root}/dat/AA/f', b'd' * 16)
            ok('Root 回退 /data/data 私有目录', svapp.scan_game_dirs() == [data_root] and phonedirs.usable(phonedirs.scan()) == [data_root])
    finally:
        globals()['real'] = real_fn

    from svwb_skinswap import fps_intl, server_base
    ok('辅助函数识别 /data/user/0 和 /data/data',
       phonedirs.is_android_path(priv_root) and phonedirs.is_android_path(data_root)
       and phonedirs.pkg_of(priv_root) == INTL and phonedirs.pkg_of(data_root) == INTL
       and phonedirs.user_of(f'/data/user/999/{INTL}/files') == 999 and phonedirs.user_of(data_root) == 0
       and phonedirs.is_private(priv_root) and phonedirs.is_private(data_root)
       and not phonedirs.is_private(intl_dir))
    ok('svapp 识别私有目录包名与标签',
       svapp._pkg_of(priv_root) == INTL and svapp._pkg_of(data_root) == INTL
       and '国际服' in svapp.game_label(priv_root) and '私有目录' in svapp.game_label(priv_root)
       and '双开' in svapp.game_label(f'/data/user/999/{INTL}/files'))
    ok('fps/fps_intl/game_kind 识别私有目录',
       fps._android_pkg(priv_root) == INTL
       and fps._bump_mirror(f'{priv_root}/Hotfix/Android/Release/version_android.txt') == f'/data/user/0/{INTL}/svtoolbox_backup/{fps.BUMP_MIRROR_NAME}'
       and fps_intl._is_android_path(priv_root)
       and server_base.game_kind(priv_root) == 'intl'
       and server_base.game_kind(f'/data/user/0/{CN}/files') == 'cn')
    # 校验 Java 侧 OwnerFix/FileService 正则：放行影之诗私有目录，拒绝 .. 和其它包名
    owner_java = open(os.path.join(ROOT, 'android/app/src/main/java/io/github/svtoolbox/OwnerFix.java'), encoding='utf-8').read()
    fs_java = open(os.path.join(ROOT, 'android/app/src/main/java/io/github/svtoolbox/FileService.java'), encoding='utf-8').read()
    m_pkg = re.search(r'Pattern\.compile\("([^"]+)"\)', owner_java)
    pkg_pat = re.compile(m_pkg.group(1).replace('\\\\', '\\'))
    ok('OwnerFix 正则匹配私有目录和共享目录',
       pkg_pat.fullmatch(priv_root) and pkg_pat.fullmatch(priv_root).group(1) == f'/data/user/0/{INTL}'
       and pkg_pat.fullmatch(data_root) and pkg_pat.fullmatch(data_root).group(1) == f'/data/data/{INTL}'
       and pkg_pat.fullmatch(intl_dir) and not pkg_pat.fullmatch('/system/bin/sh'))
    fs_pats = [re.compile(x.replace('\\\\', '\\')) for x in re.findall(r'norm\.matches\("([^"]+)"\)', fs_java)]
    def fs_allow(p):
        if '..' in p:
            return False
        norm = p.replace('\\', '/').lower()
        return any(r.fullmatch(norm) for r in fs_pats)
    ok('FileService.fixOwners 正则安全边界正确',
       len(fs_pats) == 2 and fs_allow(priv_root) and fs_allow(data_root) and fs_allow(intl_dir)
       and not fs_allow(f'/data/user/0/{INTL}/../com.other/files')
       and not fs_allow('/data/user/0/jp.co.cygames.umamusume/files')
       and not fs_allow('/data/user/0/com.android.settings/files'))

    # 4. 文件夹打不开 / 什么都没装
    reset()
    put(INTL, {'files/a': b'1'})
    GameFs.locked = {INTL}
    e, _ = err(b.browse_dir)
    ok('打不开时提示看 Shizuku', e and 'Shizuku 正在运行' in e, e)
    reset()
    e, _ = err(b.browse_dir)
    ok('没装游戏时是原来的提示', e and '没有找到影之诗的数据文件夹' in e, e)
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print('ALL_PHONE_DIRS_TESTS_OK' if not bad else f'有 {len(bad)} 项不通过：{bad}')
sys.exit(1 if bad else 0)
