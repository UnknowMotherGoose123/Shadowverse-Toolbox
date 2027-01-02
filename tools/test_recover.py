"""还原和替换遇到「文件读不了、写不进去、写到一半断电、内容坏了」的自测（2026-12-25 审查复现过的）。

用法：python tools/test_recover.py [View.bytes 所在的文件夹]
资源文件用 test_minigame 的迷你游戏。游戏代码不能进仓库：没给文件夹时用假的代码和假的补丁函数，给了就再用真代码的副本跑一遍。
只在系统临时目录下 svwb_ 开头的文件夹里读写，用完删掉。全部通过退出码 0。
"""
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_minigame as mini  # noqa: E402
from svwb_skinswap import core, core_classic_gen, filememo, gamefs, hotfix, parkpatch, remote, texfit  # noqa: E402
from svwb_skinswap.core_classic_gen import ClassicJob, ClassicRunner  # noqa: E402

check = mini.check
A, B = mini.SKIN_A, mini.SKIN_B
PIC = f'Prefabs/LeaderSkin/vs_{A}'
PCK = f'sound/Windows/d/Japanese(JP)/dx_btl_{A}.pck'
SWAPS = [(A, B, None)]


class Lab:
    """一份迷你游戏 + 工具的数据目录。"""

    def __init__(self, root, code=None):
        self.game, self.data = os.path.join(root, 'game'), os.path.join(root, 'data')
        self.files = mini.make_game(self.game)
        self.view = ''
        for sub in ('Release', os.path.join('Windows', 'Release')) if code else ():
            d = os.path.join(self.game, 'Fake_Data', 'StreamingAssets', 'Hotfix', sub)
            os.makedirs(d)
            for name, raw in code.items():
                with open(os.path.join(d, name), 'wb') as fp:
                    fp.write(raw)
            self.view = self.view or os.path.join(d, 'View.bytes')
        self.origin = mini.tree(self.game)
        self.open()

    def open(self):
        self.logs = []
        self.sw = core.SkinSwapper(self.game, self.data, log=lambda m, level='info': self.logs.append(m))
        return self.sw

    def path(self, name):
        return self.sw._path(self.files[name][0])

    def diff(self):
        now = mini.tree(self.game)
        return sorted(k for k in set(now) | set(self.origin) if now.get(k) != self.origin.get(k))

    def saved(self):
        with open(self.sw.state_path, encoding='utf-8') as fp:
            return json.load(fp)


def put(p, b):
    with open(p, 'wb') as fp:
        fp.write(b)


def get(p):
    with open(p, 'rb') as fp:
        return fp.read()


class Locked:
    """这些文件读不了（read=True），或者能读不能写。"""

    def __init__(self, *paths, read=False):
        self.paths, self.read = {os.path.normcase(os.path.abspath(p)) for p in paths}, read

    def __enter__(self):
        fs, me = gamefs.LocalFS, self
        self.real = {k: getattr(fs, k) for k in ('read', 'copy_out', 'write_atomic', 'copy_in')}

        def wrap(name, which):
            fn = self.real[name]

            def call(self, *a):
                if os.path.normcase(os.path.abspath(str(a[which]))) in me.paths:
                    raise PermissionError(13, '文件被占用', str(a[which]))
                return fn(self, *a)
            setattr(fs, name, call)
        wrap('write_atomic', 0)
        wrap('copy_in', 1)
        if self.read:
            wrap('read', 0)
            wrap('copy_out', 0)

    def __exit__(self, *exc):
        for k, fn in self.real.items():
            setattr(gamefs.LocalFS, k, fn)


def raises(fn):
    try:
        fn()
    except Exception as ex:
        return str(ex) or type(ex).__name__
    return ''


def test_resources(new):
    print('[有一个资源文件只读]')
    lab = Lab(new())
    lab.sw.apply(SWAPS)
    p = lab.path(PIC)
    os.chmod(p, stat.S_IREAD)
    n, _skip = lab.sw.revert_all()
    check(n > 0 and lab.diff() == [os.path.relpath(p, lab.game)] and (lab.sw.last_unreverted, lab.sw.last_busy) == (1, 1),
          '别的照常还原，这个算没还原，不留临时文件')
    os.chmod(p, stat.S_IREAD | stat.S_IWRITE)
    lab.open().revert_all()
    check(not lab.diff() and not lab.sw.last_unreverted, '能写以后再还原一次就好')

    print('[工具写过的文件后来坏了]')
    for how, mess in (('全是 0', lambda b: bytes(len(b))), ('空文件', lambda b: b''), ('只剩一半', lambda b: b[:len(b) // 2])):
        lab = Lab(new())
        lab.sw.apply(SWAPS)
        put(lab.path(PIC), mess(get(lab.path(PIC))))
        lab.sw.revert_all()
        check(not lab.diff(), f'{how}：全部还原会用备份换回原版')
        lab.sw.apply(SWAPS)
        good = mini.tree(lab.game)
        put(lab.path(PIC), mess(get(lab.path(PIC))))
        lab.sw.apply(SWAPS)
        check(mini.tree(lab.game) == good, f'{how}：再替换一次就好')
        lab.sw.revert_all()
        check(not lab.diff(), f'{how}：坏的没有被存成原版备份')
    lab = Lab(new())
    lab.sw.apply(SWAPS)
    other = core.xor_file(lab.files[f'Prefabs/LeaderSkin/vs_{B}'][1], 0)
    put(lab.path(PIC), other)
    lab.sw.revert_all()
    check(get(lab.path(PIC)) == other, '别的 Mod 换进来的完整文件：照旧不动')

    print('[备份或原版缓存大小对、内容全是 0]')
    lab = Lab(new())
    lab.sw.apply(SWAPS)
    h, disk, _e = lab.files[PIC]
    put(lab.sw._backup_path(h), bytes(len(disk)))
    lab.sw.revert_all()
    check(lab.sw.last_unreverted == 1 and any(get(lab.path(PIC))), '取不回原版时不把坏备份写进游戏')
    cache = lab.sw._orig_cache_path(h)
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    put(cache, bytes(len(disk)))
    lab.sw._fetch_fails = {}
    remote.download = lambda d, plat, x, size: disk if x == h else None
    try:
        lab.sw.revert_all()
    finally:
        remote.download = mini.no_network
    check(not lab.diff() and not lab.sw.last_unreverted, '坏的缓存不用，重新下载后还原好')


def test_voice(new):
    print('[语音包：校验值和原版一样，要和备份比]')
    lab = Lab(new())
    lab.sw.apply(SWAPS)
    h, _disk, _e = lab.files[PCK]
    row = next(r for r in lab.sw._rows().values() if r['h'] == h)
    check(lab.sw._verify(row, get(lab.path(PCK))), '（前提）工具写的语音包也能通过校验值核对')
    st = lab.saved()
    st['files'].pop(h)
    st['inc_dirty'] = True
    put(lab.sw.state_path, json.dumps(st).encode())
    lab.open().revert_all()
    check(not lab.diff(), '写到一半断电、语音没记上：全部还原不会漏')
    lab.sw.apply(SWAPS)
    lab.sw.state_broken = '测试'
    lab.sw.repair_state()
    check(h in lab.sw.state['files'], '记录坏了重新核对：语音还算工具改过的')
    keep = os.path.join(new(), 'keep')
    os.makedirs(keep)
    for f in os.listdir(lab.sw.backup_dir):
        shutil.copy(os.path.join(lab.sw.backup_dir, f), keep)
    for what, files in (('记录也没了', {}), ('记录还在', lab.sw.state['files'])):
        shutil.rmtree(lab.sw.backup_dir)
        lab.sw.mirror_dir, lab.sw.state = keep, {'engine': 'inplace', 'files': dict(files), 'applied': []}
        lab.sw._adopt_mirror()
        check(h in lab.sw.state['files'] and os.path.isfile(lab.sw._backup_path(h)) and os.path.isfile(os.path.join(keep, h)),
              f'手机卸载重装、{what}：语音的原版备份接得回来，不会被删')
    lab.sw.revert_all()
    check(not lab.diff(), '接回来以后能全部还原')


def test_half(new):
    print('[替换写到一半出错，再只替换别的一项]')
    lab = Lab(new())
    sleeve = (mini.SLEEVE_A, mini.SLEEVE_B, core.SLEEVE_PARTS)
    with Locked(lab.path(PIC)):
        check('占用' in raises(lambda: lab.sw.apply([*SWAPS, sleeve])), '（前提）替换出错')
    lab.open()
    _n, report = lab.sw.apply([*SWAPS, sleeve], only={f'sleeve:{sleeve[0]}'})
    done = mini.tree(lab.game)
    lab.sw.apply([*SWAPS, sleeve])
    sw = lab.sw
    sw.setfx_effective = lambda: sorted(map(int, sw.card_setfx))
    sw.card_setfx = [10001110]
    sw.apply([*SWAPS, sleeve], only={f'sleeve:{sleeve[0]}'})
    check(sw.state['card_setfx'] == [] and sw.card_setfx == [10001110], '没勾卡面：兑换券特效不跟着写进去')
    sw.card_setfx = []
    check('整套' in report[0] and mini.tree(lab.game) == done and not lab.sw.state['inc_dirty'], '没写成的一起补上，不会当成已生效')


def test_code(new, code, patched, setup):
    """patched(内容)：这份代码还带着补丁。setup(sw)：打开会改代码的设置。"""
    def start():
        lab = Lab(new(), code)
        setup(lab.sw)
        lab.sw.apply(SWAPS)
        return lab
    lab = start()
    check(patched(get(lab.view)) and 'hotfix_old' not in lab.saved() and lab.saved()['hotfix'], '（前提）代码打上了补丁，旧记录清掉了')
    lab.sw.revert_all()
    check(not lab.diff(), '全部还原后逐字节一样')
    for how, read in (('能读不能写', False), ('读不了', True)):
        lab = start()
        with Locked(lab.view, read=read):
            lab.sw.revert_all()
            left = [k for k in lab.diff() if k.endswith('View.bytes')]
            check(left == [os.path.relpath(lab.view, lab.game)] and lab.sw.last_unreverted == lab.sw.last_busy == 1,
                  f'还原时代码文件{how}：算没还原，另一份照常还原')
        lab.open().revert_all()
        check(not lab.diff() and not lab.sw.last_unreverted and 'hotfix_old' not in lab.saved(), '    解除占用、重开工具再还原：好了')

        lab = start()
        with Locked(lab.view, read=read):
            why = raises(lambda: lab.sw.apply(SWAPS))
        if read:
            check(not why or '占用' in why, '（读不了只在真的占用时能提前发现）')
        else:
            lab.sw.foil_scenes = []
            with Locked(lab.view):
                why = raises(lambda: lab.sw.apply(SWAPS))
            check('占用' in why and lab.saved()['inc_dirty'], f'替换时代码文件{how}：说明是哪个文件，下次整套重做')
        lab.open().revert_all()
        check(not lab.diff(), '    之后全部还原不会漏掉代码')

    lab = start()
    real = lab.sw._apply_inner

    def die(*a, **k):
        put(os.path.join(lab.data, 'crash.json'), get(lab.sw.state_path))      # 断电那一刻磁盘上的记录
        raise RuntimeError('断电')
    lab.sw._apply_inner = die
    before = get(lab.view)
    raises(lambda: lab.sw.apply(SWAPS))
    lab.sw._apply_inner = real
    put(lab.view, before)
    shutil.move(os.path.join(lab.data, 'crash.json'), lab.sw.state_path)
    lab.open().revert_all()
    check(not lab.diff(), '替换刚开始就断电：全部还原不会漏掉代码')


def test_half_code(new, code):
    print('[游戏不加载的旧代码副本只剩前一半]')
    for name in ('View.bytes', 'Presentation.bytes'):
        lab = Lab(new(), code)
        for sub, ver in (('Release', b'1.0.0.2'), (os.path.join('Windows', 'Release'), b'1.0.0.1')):
            put(os.path.join(lab.game, 'Fake_Data', 'StreamingAssets', 'Hotfix', sub, 'version_windows.txt'), ver)
        old = os.path.join(lab.game, 'Fake_Data', 'StreamingAssets', 'Hotfix', 'Windows', 'Release', name)
        put(old, code[name][:len(code[name]) // 2])
        lab.origin = mini.tree(lab.game)
        lab.sw.foil_scenes, lab.sw.pet_show = ['battle'], 1000201
        _n, report = lab.sw.apply(SWAPS)
        rec = lab.saved()['hotfix']
        check(hotfix.analyze(get(lab.view))['foil'] == 'patched' and parkpatch.applied_pet(lab.sw.data_dir) == 1000201 and any(k.endswith(os.path.join('Hotfix', 'Release', 'View.bytes')) for k in rec),
              f'{name}：正在用的那份照常打上、有记录')
        check(not any('认不出' in x for x in report), '    旧副本认不出不当成失败')
        lab.sw.revert_all()
        check(not lab.diff(), '    能全部还原')


def test_lost(new, code):
    print('[以前的版本弄丢了代码补丁的记录]')
    lab = Lab(new(), code)
    hotfix.apply(lab.sw.data_dir, card=True, home=True)
    lab.sw.revert_all()
    n = len(hotfix.copies(lab.sw.data_dir))
    check(lab.sw.last_code_lost == lab.sw.last_unreverted == n and any('修复功能' in x for x in lab.logs), '撤不掉的如实说，教怎么换回原版')
    for p in hotfix.copies(lab.sw.data_dir):
        put(p, code['View.bytes'])
    lab.sw.revert_all()
    check(not lab.sw.last_unreverted and 'code_left' not in lab.saved(), '换回原版后不再提示')


def test_speed_guards(new):
    from unittest.mock import patch
    from svwb_skinswap import core_base
    from svwb_skinswap.hotfix.points import _type_names
    sw = Lab(new()).sw
    sw._sleeve_fx, sw._plan_groups = {'old': True}, ['old']
    late = []
    with patch('svwb_skinswap.core_apply.SwapPlan', side_effect=AssertionError('空任务不应加载资源表')):
        check(sw._compute([], {}, {}, late=late) == ([], {}, 1) and not late
              and not sw._sleeve_fx and not sw._plan_groups, '空换皮任务不建计划，重置上次的分组和卡背特效')
        ev = threading.Event()
        ev.set()
        check(raises(lambda: sw._compute([], {}, {}, cancel=ev)), '空换皮任务也会响应取消')
    before = sw.group_sigs([])
    master = sw._global_sig(before)
    sw.card_art = [10174110]
    after = sw.group_sigs([])
    check(before == after and sw._global_sig(after) != master, '只改普通异画时主数据更新，其它资源不重做')
    sw.xstyles_effective = lambda: {10174110: {}}
    check(after['cards'] != sw.group_sigs([])['cards'], '联动生效情况变化时仍重做卡牌资源')
    with patch.object(core_base, '_free_mem_gb', return_value=1):
        check(core_base._heavy_workers(8) == 1, '内存不足时大模型串行生成')
    with patch.object(core_base, '_free_mem_gb', return_value=60):
        check(core_base._heavy_workers(2) == 2 and core_base._heavy_workers(10) <= core_base.CLASSIC_HEAVY_MAX,
              '大模型并发不能超过工作进程和内存上限')
    table = b'\x01\x00\x03'
    check(_type_names('<BBB', table, b'\0A\0') != _type_names('<BBB', table, b'\0B\0'),
          '字符串等长变更时不能复用旧类型名')
    sw.stages_dir = new()
    put(os.path.join(sw.stages_dir, 'test.png'), b'cached')
    sw.stages = {'1': {'file': 'test.png', 'sha1': 'test'}}
    sw._file_ok = lambda row: True
    sw._cache_get = lambda key: (b'scene', [], {})
    names = [fmt.format(1) for fmt in core_base.stagemod.SCENES]
    rows = {name: dict(h=name, l=5, e=0) for name in names}
    files = {}
    with patch.object(core_base.memuse, 'done') as collect:
        sw._stage_files(rows, files, {}, {}, [])
        check(set(files) == set(names) and not collect.called, '战场背景全命中时不触发全局回收')


def test_late_video(new):
    """视频在后台编码、最后才等（SwapBuilder.run(wait=False)）：正常、出错、取消。迷你游戏里没有视频，拿对战立绘当视频。"""
    print('[视频留到最后]')
    from unittest.mock import patch
    from svwb_skinswap import core_swap, usm
    builder = core_swap.SwapBuilder
    real_look, real_fit, real_close = builder._look_up, core.SkinSwapper._fit_item, builder.close
    order, closed = [], []
    video = {'do': None}

    def look(self, k):
        job = real_look(self, k)
        return job and (job[0], job[1], self.plan.items[k][3] == PIC)

    def fit(self, *a):
        if a[5] == PIC:
            video['do']()
        order.append(a[5])
        return real_fit(self, *a)

    def close(self):
        real_close(self)
        closed.append(self._video_pool is None and not any(t.name.startswith('late_video') for t in threading.enumerate()))
    pools = core_swap.ThreadPoolExecutor
    memuse_gate = core_swap.memuse.Gate(reserve=0)        # 这里查的是先后次序，不受这台电脑当时空闲内存多少影响

    def pool(max_workers):
        return pools(max_workers=max_workers, thread_name_prefix='late_video' if max_workers == 2 else 'other')

    plain = Lab(new())
    plain.sw.apply(SWAPS)
    want = mini.tree(plain.game)
    records = {h: (r['group'], r['groups'], r['new']) for h, r in plain.sw.state['files'].items()}
    with patch.object(builder, '_look_up', look), patch.object(core.SkinSwapper, '_fit_item', fit), \
            patch.object(builder, 'close', close), patch.object(core_swap, 'ThreadPoolExecutor', pool), \
            patch.object(core_swap, '_free_mem_gb', return_value=1), patch.object(core_swap.memuse, 'gate', memuse_gate):
        lab, others = Lab(new()), threading.Event()
        extras = lab.sw._run_extras
        lab.sw._run_extras = lambda *a, **k: (extras(*a, **k), others.set())
        video['do'] = lambda: check(others.wait(20), '别的都做完了才轮到等视频')
        lab.sw.apply(SWAPS)
        check(order[-1] == PIC and mini.tree(lab.game) == want, '写出的文件和逐个等的完全一样')
        check(records == {h: (r['group'], r['groups'], r['new']) for h, r in lab.sw.state['files'].items()}, '记录和归组也一样')
        check(closed[-1:] == [True], '视频线程已关闭')
        video['do'] = lambda: check(False, '第二次应当用缓存')
        lab.open().apply(SWAPS)
        check(mini.tree(lab.game) == want, '再替换一次用缓存，结果不变')

        def broken():
            raise RuntimeError('模拟视频编码失败')
        lab = Lab(new())
        video['do'], closed[:] = broken, []
        check('模拟视频编码失败' in raises(lambda: lab.sw.apply(SWAPS)) and not lab.diff() and closed == [True], '编码出错：报出原因，不写游戏，线程已关闭')
        check(lab.sw.state.get('inc_dirty'), '编码出错：记为没做完')
        video['do'] = lambda: None
        lab.sw.apply(SWAPS)
        check(mini.tree(lab.game) == want and not lab.sw.state.get('inc_dirty'), '编码出错后再替换一次就好')

        lab, slow = Lab(new()), threading.Event()
        video['do'], closed[:] = lambda: slow.wait(0.2), []
        lab.sw._run_extras = lambda *a, **k: broken()
        check('模拟视频编码失败' in raises(lambda: lab.sw.apply(SWAPS)) and not lab.diff() and closed == [True], '别的步骤出错：等视频线程结束再退出')

        lab = Lab(new())

        def cancelled():
            check(lab.sw.request_cancel(), '等视频时可以取消')
            raise usm.Cancelled()                    # 编码循环每一帧查一次取消标记
        video['do'], closed[:] = cancelled, []
        ex = None
        try:
            lab.sw.apply(SWAPS)
        except core.ApplyCancelled as err:
            ex = err
        check(ex is not None and not lab.diff() and closed == [True] and not lab.sw.state.get('inc_dirty'), '取消：不写游戏，记录退回开始前，线程已关闭')


def test_memo(new):
    import zlib
    from unittest.mock import patch

    print('[读不了文件时的结果不能存]')
    p = os.path.join(new(), 'x.bytes')
    put(p, b'hello')

    def look(path):
        try:
            return gamefs.FS.read(path).decode()
        except OSError:
            return '认不出'
    with Locked(p, read=True):
        first = filememo.call('test.look', look, p)
    check((first, filememo.call('test.look', look, p)) == ('认不出', 'hello'), '解除占用后重新算')
    check(filememo.call('test.look', look, p + '.none') == '认不出', '本来就没有的文件照常')


    calls = []

    def read_value():
        calls.append(1)
        return gamefs.FS.read(p)
    key = 'test.buffer.' + p
    first = filememo.call(key, read_value)
    with gamefs.buffered(match=lambda path: True):
        gamefs.FS.write_atomic(p, first)
        with patch.object(zlib, 'crc32', wraps=zlib.crc32) as checksum:
            stamp = gamefs.FS.stat_key(p)
            check(stamp == gamefs.FS.stat_key(p) and checksum.call_count == 1, '相同缓冲只扫描一次')
        check(filememo.call(key, read_value) == first and len(calls) == 1, '还原缓冲与磁盘内容相同，复用计算结果')
        changed = bytes([first[0] ^ 1]) + first[1:]
        gamefs.FS.write_atomic(p, changed)
        check(gamefs.FS.stat_key(p) != stamp, '等长改写也会更新缓冲标记')
        check(filememo.call(key, read_value) == changed and len(calls) == 2, '缓冲里文件等长变化，重新计算')
        gamefs.FS.copy_in(p, p)
        check(gamefs.FS.stat_key(p) == stamp, '从磁盘复制后重新计算缓冲标记')
        gamefs.FS.remove(p)
        check(gamefs.FS.stat_key(p) is None, '移除缓冲文件时清除标记')

    def duplicate():
        for path in (p, p + '.copy'):
            gamefs.FS.write_atomic(path, first)
        return 'done'

    with patch.object(filememo._texfit, 'cache_put') as save, patch.object(filememo, '_blob_get', return_value=first) as load:
        filememo.call('test.duplicate.' + p, duplicate)
        put(p, changed)
        put(p + '.copy', changed)
        filememo.call('test.duplicate.' + p, duplicate)
        check(sum(c.args[1] == '.cmb' for c in save.call_args_list) == 1 and load.call_count == 1
              and all(gamefs.FS.read(path) == first for path in (p, p + '.copy')), '同内容缓存一份，两份文件都写回')


def test_cancel_busy(new):
    print('[取消一组时它的文件正被占用]')
    lab = Lab(new())
    lab.sw.apply_auto(SWAPS)
    with Locked(lab.path(PIC)):
        lab.sw.apply_auto([])
    check(lab.sw.state['inc_dirty'] and any('占用' in w for w in lab.sw.state['failed'].values()), '算没做完，写明哪个文件')
    lab.sw.apply_auto([])
    check(not lab.sw.state['inc_dirty'] and not lab.sw.state['failed'] and get(lab.path(PIC)) == lab.files[PIC][1], '解除占用再替换一次：换回原版')


def test_cache_share(sw):
    d = sw.cache_dir

    def bins():
        return sorted(f for f in os.listdir(d) if f.endswith('.bin'))
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))
    k1, k2, k3 = ('%040x' % i for i in (1, 2, 3))
    body, other = b'same' * 1000, b'other' * 1000
    sw._cache_put(k1, (body, ['甲'], {}))
    sw._cache_put(k2, (body, ['乙'], {}))
    check(len(bins()) == 1 and sw._cache_get(k1) == (body, ['甲'], {}) and sw._cache_get(k2) == (body, ['乙'], {}), '内容一样的两项只存一份，各记各的说明')
    p = os.path.join(d, bins()[0])
    # 新结果和缓存里坏掉的文件恰好等长，写缓存也应当能修好它。
    put(p, b'X' * len(body))
    sw._cache_put(k1, (body, ['甲'], {}))
    check(sw._cache_get(k2) == (body, ['乙'], {}), '写入结果时能修复等长损坏的共享缓存')
    put(p, b'x' * len(body))
    check(sw._cache_get(k1) is None, '共用的那份坏了：当作没有')
    sw._cache_put(k1, (body, ['甲'], {}))
    check(sw._cache_get(k2) == (body, ['乙'], {}), '重新做出来以后两项都好了')
    os.remove(p)
    for k, x, t in ((k1, body, 1000), (k2, body, 3000), (k3, other, 2000)):       # 换成 2.7.5 的存法
        put(os.path.join(d, k + '.bin'), x)
        os.utime(os.path.join(d, k + '.bin'), (t, t))
        with open(os.path.join(d, k + '.json'), 'w', encoding='utf-8') as fp:
            json.dump({'sha1': hashlib.sha1(x).hexdigest(), 'notes': [k], 'add': {}}, fp)
    put(p, body)                           # 新的共用内容已经在了，旧文件是另一份没写完记录的：不能盖掉新的
    put(os.path.join(d, k1 + '.bin'), b'half')
    os.utime(os.path.join(d, k1 + '.bin'), (1000, 1000))
    os.utime(p, (3000, 3000))
    put(os.path.join(sw.state_dir, 'intl_meta_plain.db.ba80a52d1f'), b'old')
    put(os.path.join(d, 'intl_meta_plain.db'), b'old')
    now = f'intl_meta_plain.db.ba80a52d1f.{"0" * 16}.db'
    put(os.path.join(d, now), b'now')
    sw.tidy_caches()
    check(len(bins()) == 2 and all(f.startswith('c-') for f in bins()) and os.path.getmtime(p) == 3000, '以前存下的：重复的只留一份，按最近用过的算')
    check(not os.path.exists(os.path.join(sw.state_dir, 'intl_meta_plain.db.ba80a52d1f')) and not os.path.exists(os.path.join(d, 'intl_meta_plain.db'))
          and os.path.exists(os.path.join(d, now)), '早先版本的索引副本删掉，正在用的留着')
    check(sw._cache_get(k1) == (body, [k1], {}), '残留的旧文件不会盖掉好的内容')
    os.utime(p, (1000, 1000))
    sw._cache_put(k2, (body, [k2], {}))    # 内容早就有了：算刚用过，不会被当成最旧的清掉
    check(os.path.getmtime(p) > 3000, '内容一样的再存一次：更新使用时间')
    os.utime(p, (3000, 3000))
    sw._cache_prune(limit=len(body) + 10)
    check(sw._cache_get(k3) is None and not os.path.exists(os.path.join(d, k3 + '.json')) and sw._cache_get(k1) == (body, [k1], {}) and sw._cache_get(k2) is not None,
          '超过上限：删最久没用的，连同它的记录')


def test_cache(new):
    print('[结果缓存：坏的不用，只对这一次有效的不存]')
    d = new()
    old, texfit._ENC_CACHE['dir'] = texfit._ENC_CACHE['dir'], d
    try:
        texfit.cache_put('k', '.tex', b'DATA' * 500)
        p = os.path.join(d, 'k.tex')
        whole = get(p)
        check(texfit.cache_get('k', '.tex') == b'DATA' * 500, '编码缓存：存进去的取得出来')
        for how, raw in (('空文件', b''), ('只剩一半', whole[:len(whole) // 2]), ('全是 0', bytes(len(whole))), ('旧格式，没有校验', b'DATA' * 500)):
            put(p, raw)
            check(texfit.cache_get('k', '.tex') is None, f'编码缓存{how}：当作没有')
        os.remove(p)
        big = b'0123456789abcdef' * 40000
        noise = os.urandom(300000)
        texfit.cache_put('big', '.tex', big)
        texfit.cache_put('noise', '.tex', noise)
        bp = os.path.join(d, 'big.tex')
        check(os.path.getsize(bp) < len(big) / 3 and texfit.cache_get('big', '.tex') == big and texfit.cache_get('noise', '.tex') == noise,
              '编码缓存：压缩着存，取出来一个字节不差')
        packed = get(bp)
        put(bp, packed[:100] + bytes([packed[100] ^ 255]) + packed[101:])
        check(texfit.cache_get('big', '.tex') is None, '压缩的内容坏了：当作没有')
        old = lambda x: x + b'SVC1' + hashlib.sha1(x).digest()  # noqa: E731
        put(bp, old(big))
        put(os.path.join(d, 'noise.tex'), old(noise))
        os.utime(bp, (1000, 1000))
        check(texfit.cache_get('noise', '.tex') == noise, '2.7.5 存下的没压缩的照样认')
        check(texfit.pack_encode_cache(lambda: True) == 0 and texfit.pack_encode_cache() == 2 and texfit.pack_encode_cache() == 0, '旧的压一遍，只压一次')
        check(get(bp) == packed and os.path.getmtime(bp) == 1000 and texfit.cache_get('noise', '.tex') == noise, '压过以后内容、上次使用时间都不变')
        put(os.path.join(d, 'dead.tex'), big)
        put(os.path.join(d, 'dead.cm'), b'x')
        check(texfit.pack_encode_cache() == 2 and not os.path.exists(os.path.join(d, 'dead.tex')) and not os.path.exists(os.path.join(d, 'dead.cm'))
              and texfit.cache_get('big', '.tex') == big, '没有标记的（2.7.4 及更早，已经不认了）：删掉')
        put(bp, old(big))
        texfit.prune_encode_cache(400000)
        check(texfit.cache_get('big', '.tex') == big and texfit.cache_get('noise', '.tex') == noise, '超过上限：先压缩，放得下就不删')
        for name, age in (('old.tmp', 2 * 86400), ('new.tmp', 0)):
            put(os.path.join(d, name), b'x')
            os.utime(os.path.join(d, name), (time.time() - age,) * 2)
        texfit.prune_encode_cache()
        check(not os.path.exists(os.path.join(d, 'old.tmp')) and os.path.exists(os.path.join(d, 'new.tmp')), '写到一半留下的临时文件过一天清掉，正在写的不动')
    finally:
        texfit._ENC_CACHE['dir'] = old
    lab = Lab(new())
    sw = lab.sw
    for name, res, keep in (('正常结果', (b'ok', [], {}), True), ('确定放不下', (None, ['放不进原文件'], {'too_big': 1}), True),
                            ('图片没画出来', (None, ['失败：x'], {'failed': 1}), False), ('来源读不到', (None, ['跳过'], {'skipped': 1}), False),
                            ('旧版存下的空结果', (None, [], {}), False), ('内存不够时退一步做的', (b'x', ['重绘失败，改用整包替换：x'], {'degraded': 1}), False)):
        sw._cache_put(name, res)
        check((sw._cache_get(name) is not None) == keep, f'{name}：{"存" if keep else "不存，下次重做"}')
    test_cache_share(sw)
    job = ClassicJob('1', 'n', A, 'pic', {}, 'image', None, None, None, 'k', None, None)
    check(raises(lambda: ClassicRunner.finish(job, {'img_fail': True}, True)) and ClassicRunner.finish(job, {'img_fail': True}, False)[2] == {'failed': 1},
          '一代图片两次都没画出来：算失败，不算放不下')
    row = next(r for r in sw._rows().values() if r['h'] == lab.files[PIC][0])
    p, whole = lab.path(PIC), get(lab.path(PIC))
    check(sw._base_sig(row) == '', '原版底子：缓存的键不变')
    put(p, whole[:-1] + bytes([whole[-1] ^ 1]))
    os.utime(p, (1, 1))
    check(sw._base_sig(row), '底子被别的 Mod 改过：键带上它的指纹')

    done = []
    runner = ClassicRunner.__new__(ClassicRunner)
    runner.sw, runner.jobs, runner.stats, runner.proc = sw, [job] * 5, {}, None
    runner.gen, runner._keep = lambda j: ClassicRunner.gen(runner, j), lambda i, r: done.append(i)
    runner.pack, runner.finish, runner.task = None, lambda *a: (b'', [], {}), lambda *a: None
    ev, real = threading.Event(), core_classic_gen._classic_job
    sw._cancel_point = lambda: core._check(ev)
    core_classic_gen._classic_job = lambda t: ev.set()
    workers, core_classic_gen._classic_workers = core_classic_gen._classic_workers, lambda n: 1
    sw._skin_label = str
    try:
        why = raises(lambda: runner.run(list(range(5))))
    finally:
        core_classic_gen._classic_job, core_classic_gen._classic_workers = real, workers
    check(why and done == [0], '一项一项生成时点取消：做完手上这项就停')
    test_batches(sw)


def test_batches(sw):
    print('[几张图片一批、分给子进程]')
    from concurrent.futures import BrokenExecutor
    from svwb_skinswap import core_swap
    jobs = [ClassicJob(cid, 'n', A, f'{kind}{i}', {}, kind, None, None, None, f'k{i}', None, None)
            for i, (cid, kind) in enumerate([('1', 'class'), ('1', 'image'), ('2', 'image'), ('1', 'image'), ('1', 'image'), ('2', 'voice')])]
    runner = ClassicRunner.__new__(ClassicRunner)
    runner.sw, runner.jobs, runner.pack, runner.proc, runner.BATCH = sw, jobs, None, object(), 2
    check(runner._batches(range(6)) == [[0], [1, 3], [2], [4], [5]], '同一位的图片合成一批，模型和语音单独做')
    alone = []
    runner.task, runner.gen_child = lambda job, *a: job.na, lambda job: alone.append(job.na) or (b'one', [], {})
    ev, answer = threading.Event(), []
    sw._cancel_point = lambda: core._check(ev)

    def result(_pool, _fut):
        if isinstance(answer[0], Exception):
            raise answer[0]
        return answer[0]
    real, core_classic_gen.procwatch.result = core_classic_gen.procwatch.result, result
    runner.proc = type('Pool', (), {'submit': lambda self, fn, tasks: tasks})()
    try:
        good = {'fitted': b'ok', 'notes': []}
        answer[:] = [[good, ValueError('坏图'), {'img_fail': True}]]
        got = [r[0] for r in runner.gen_batch(jobs[1:4])]
        check(got == [b'ok', b'one', b'one'] and alone == ['image2', 'image3'], '一批里有的没做成：只重做那几项')
        answer[:], alone[:] = [RuntimeError('子进程没了')], []
        check([r[0] for r in runner.gen_batch(jobs[1:4])] == [b'one'] * 3 and len(alone) == 3, '整批没做成：一项一项重做')
        ev.set()
        alone.clear()
        check(raises(lambda: runner.gen_batch(jobs[1:4])) and not alone, '取消后不再重做')

        sw._classic_pool = runner.proc
        answer[:] = [ValueError('算错了')]
        check(sw._spare(len, b'abc') == 3 and sw._classic_pool is runner.proc, '子进程里没算成：本进程再算一次，池子照用')
        answer[:] = [BrokenExecutor('没了')]
        check(sw._spare(len, b'abc') == 3 and sw._classic_pool is None, '池子坏了：本进程算，后面不再用它')
        check(sw._spare(len, b'abcd') == 4, '没有子进程：直接算')
    finally:
        core_classic_gen.procwatch.result = real
        sw._classic_pool = None
        del sw._cancel_point
    class Slow(dict):
        def __contains__(self, k):
            found = dict.__contains__(self, k)
            time.sleep(0.01)                       # 两个线程都看到「有」，再去取
            return found
    plan = type('Plan', (), {'items': [(A, B, 'src', f'dst{i}') for i in range(4)], 'mem_srcs': {(A, 'src'): b'data'},
                             'rows': {f'dst{i}': {} for i in range(4)}, 'src_ids': {}})()
    fake = type('Sw', (), {'_file_ok': lambda *a: True, '_fit_key': lambda self, *a: a[3], '_cache_get': lambda *a: None})()
    build = core_swap.SwapBuilder(fake, plan, None, None, None)
    build.srcs = Slow({(A, 'src'): (b'data', None)})
    got = []
    why = raises(lambda: got.extend(job for _k, job in core_swap._ahead(build._look_up, range(4), 4)))
    check(not why and [j[0] for j in got] == [f'dst{i}' for i in range(4)], '几项用同一份来源：同时查找不会抢' + (why and f'（{why}）'))
    seen = []

    def slow(x):
        time.sleep(0.005 * (x % 3))
        seen.append(x)
        if x == 7:
            raise ValueError('第 7 项坏了')
        return x * 2
    for n in (1, 4):
        seen.clear()
        got = []
        why = raises(lambda: got.extend(core_swap._ahead(slow, range(30), n)))
        check(got == [(x, x * 2) for x in range(7)] and '第 7 项' in why and max(seen) <= 7 + n + 1, f'提前算（{n} 个线程）：顺序不乱，出错就停，不会一口气全算')


class FakePatch:
    """假的代码补丁：在末尾加一段，靠记录才撤得掉。"""
    __name__ = 'fake.patch'
    TAG = b'<PATCH>'

    def copies(self, data_dir):
        return hotfix.copies(data_dir)

    def apply(self, data_dir, foil_scenes=(), **kw):
        rec = {}
        for p in self.copies(data_dir) if foil_scenes else ():
            raw = gamefs.FS.read(p)
            gamefs.FS.write_atomic(p, raw + self.TAG)
            rec[p] = [{'off': len(raw), 'orig': '', 'new': self.TAG.hex()}, {'foil': list(foil_scenes)}]
        return rec, [], []

    def revert(self, rec):
        n, busy = 0, []
        for p, items in rec.items():
            try:
                raw = gamefs.FS.read(p)
                if items and raw.endswith(self.TAG):
                    gamefs.FS.write_atomic(p, raw[:-len(self.TAG)])
                    n += 1
            except OSError:
                busy.append(p)
        if busy:
            raise gamefs.FilesBusy(busy, n, '占用')
        return n

    def status(self, data_dir):
        return []


def test_classic_cached_output(new):
    from unittest.mock import patch
    from svwb_skinswap import core_classic

    sw = Lab(new()).sw
    rows = {str(i): {'h': str(i), 'e': i, 'l': 7} for i in range(17)}

    def jobs(rows, skip, donors, slots, grow, seq, add, bg, hosts):
        sw._classic_evo_vo = {}
        for i in range(16):
            key = str(i)
            add(ClassicJob('1', 'n', A, key, rows[key], 'image', None, None, None,
                           key, None, None, '16' if i == 15 else None))

    sw._classic_list_jobs = jobs
    sw._cache_get = lambda key: (key.encode(), [], {})
    sw._rows = lambda: rows
    sw._read_orig = lambda row: b'host:'
    sw._classic_stale = lambda: False
    outputs = []
    with (patch.object(core_classic, 'xor_file', side_effect=lambda b, e: b + bytes([e])),
          patch.object(core_classic._texfit, 'add_sprite', side_effect=lambda base, sprite, name: base + sprite)):
        for free in (1, 64):
            files = {}
            with patch.object(core_classic.memuse, 'free_gb', return_value=free):
                sw._classic_files(rows, (), files, {}, [])
            outputs.append(files)
    check(outputs[0] == outputs[1] and outputs[1]['2'][1] == b'2\x02'
          and outputs[1]['16'][1] == b'host:15\x10', '并行预读与串行结果相同，借用头像包的图仍先合并再转换')


def test_prefetch_vs():
    from concurrent.futures import Future
    from types import SimpleNamespace
    from unittest.mock import patch

    ev = threading.Event()
    sw = SimpleNamespace(classic_pack=None, _apply_cancel=ev, _cancel_point=lambda: core._check(ev), _skin_label=str)
    job = ClassicJob('1', 'n', A, PIC, {}, 'vs', None, None, None, 'current', None, None)
    runner = ClassicRunner(sw, {}, [job], {}, None, {}, {}, False)
    done = []
    runner._keep = lambda i, hit: done.append(hit)
    runner.gen = lambda j: 'normal'
    with patch.object(core_classic_gen, '_classic_gb', return_value=0.01):
        for key, result in [('current', 'early'), ('old', 'stale'), ('current', None)]:
            future = Future()
            future.set_result(result)
            runner.early = {key: future}
            runner._run_parallel([0], 2, lambda *args: None)
            runner.run([0])
        check(done == ['early'] * 2 + ['normal'] * 4, '立绘预计算仅复用相同键，设置变化或失败时正常生成')
        ev.set()
        check(raises(lambda: runner.run([0])) and len(done) == 6, '取消时不写入预计算结果')


def test_pool_retry():
    from concurrent.futures import BrokenExecutor, Future
    from types import SimpleNamespace
    from unittest.mock import patch

    jobs = [ClassicJob('1', 'n', A, str(i), {}, kind, None, None, None, str(i), None, None)
            for i, kind in enumerate(('vs', 'image', 'image', 'voice', 'voice'))]
    ev = threading.Event()
    sw = SimpleNamespace(classic_pack=None, _apply_cancel=ev, _cancel_point=lambda: core._check(ev),
                         _skin_label=str, log=lambda text: None)

    def run(free, fail_again=False, cancel=False):
        pools, local, stored = [], [], []
        runner = ClassicRunner(sw, {}, jobs, {}, None, {}, {}, False)
        runner.task = lambda job, *_: job.na
        runner.gen = lambda job: local.append(job.na) or job.na
        runner.finish = lambda job, result, strict: result
        runner.early['0'] = Future()
        runner.early['0'].set_result('0')

        def keep(i, hit):
            stored.append((i, hit))
            runner.hits[i] = hit

        def submit(fn, task):
            if len(pools) == 1 or fail_again:
                if cancel:
                    ev.set()
                raise BrokenExecutor('模拟进程异常退出')
            future = Future()
            future.set_result(task)
            return future

        def pool(pre, workers, n):
            pools.append((workers, n))
            runner.proc = SimpleNamespace(submit=submit)

        runner._keep, runner._open_pool = keep, pool
        with (patch.object(core_classic_gen, '_classic_workers', return_value=6),
              patch.object(core_classic_gen, '_classic_gb', return_value=0.01),
              patch.object(core_classic_gen.memuse, 'free_gb', return_value=free),
              patch.object(core_classic_gen.procwatch, 'close')):
            runner.run(list(range(len(jobs))))
        check(sorted(stored) == list(enumerate('01234')), '重试保留提前完成的立绘，每项只收一次结果')
        return pools, sorted(local)

    check(run(32) == ([(6, 5), (3, 4)], []), '进程池异常退出后减半并发，只重试未完成的任务')
    check(run(32, True) == ([(6, 5), (3, 4)], list('1234')), '重试失败时不再开新池')
    check(run(1) == ([(6, 5)], list('1234')), '内存不足直接串行补做')
    check(raises(lambda: run(32, cancel=True)) and ev.is_set(), '取消时停止重试')


def test_style_cache(new):
    from unittest.mock import patch
    from svwb_skinswap import core_cards

    sw = Lab(new()).sw
    mat, tex = 'Card/Materials/a', 'Card/Textures/a'
    rows = {mat: {'e': 0}, tex: {'e': 0, 'h': 'tex'}}
    files = {'mat': (mat, b'material'), 'tex': (tex, b'picture')}
    sw._deps = lambda: {mat: {tex}}
    keys = []

    def lookup(key):
        keys.append(key)
        return (b'corrected', [], {}) if key == keys[0] else None

    sw._cache_get = lookup
    with (patch.object(core_cards, 'UnityPy') as unity, patch.object(core_cards, 'xor_file', side_effect=lambda b, e: b),
          patch.object(core_cards.errlog, 'note')):
        unity.load.side_effect = ValueError('模拟贴图损坏')
        result = dict(files)
        check(sw._xstyle_fix_tex_refs(result, rows) == 1 and result['mat'][1] == b'corrected'
              and not unity.load.called, '联动材质命中缓存时直接复用，不解析卡图包')
        files['tex'] = (tex, b'changed')
        check(sw._xstyle_fix_tex_refs(files, rows) == 0 and keys[0] != keys[1] and unity.load.call_count == 1
              and files['mat'][1] == b'material', '卡图变化重新解析，解析失败不复用旧材质')


def test_cold_schedule(new):
    from concurrent.futures import Future
    from types import SimpleNamespace
    from unittest.mock import patch
    from svwb_skinswap.core_run import _Run

    jobs = [SimpleNamespace(kind=k, cid=str(i)) for i, k in enumerate(('vs', 'class', 'class', 'class', 'voice'))]
    sizes = {'2/skel.json': 50, '3/skel.json': 90}
    bg = SimpleNamespace(getinfo=lambda path: SimpleNamespace(file_size=sizes[path]))
    with patch.object(core_classic_gen.classic, '_classic_bg_zip', return_value=bg):
        check(core_classic_gen._job_order(jobs, list(range(5))) == [3, 2, 1, 0, 4],
              '先生成有大背景的模型，保留任务编号')

    sw = Lab(new()).sw
    calls = []
    sw._extra_batch = lambda rows, kind: calls.append(kind) or kind
    stage = Future()
    stage.set_result(None)
    with patch.object(core_classic_gen.memuse, 'free_gb', return_value=64):
        check(sw._prepare_cards({}, 'cards', stage) == 'cards' and calls == ['cards'], '背景结束后预先计算卡面')
    with patch.object(core_classic_gen.memuse, 'free_gb', return_value=None):
        check(sw._prepare_cards({}, 'styles', stage) is None and calls == ['cards'], '内存余量未知时延后生成')
    stage = Future()
    stage.set_exception(RuntimeError('模拟背景失败'))
    check(raises(lambda: sw._prepare_cards({}, 'cards', stage)) and calls == ['cards'], '背景失败不启动后续任务')
    r = _Run([], [], None, None, {}, {})
    calls.clear()
    sw._custom_card_files = lambda *args: calls.append('cards')
    sw._custom_card_voices = lambda *args: calls.append('voices')
    sw._xstyle_files = lambda *args: calls.append('styles')
    sw._stage_files = lambda *args: calls.append('stage')
    skipped = Future()
    skipped.set_result(None)
    sw._run_extras(r, cards=skipped, styles=skipped)
    check(calls == ['cards', 'voices', 'styles', 'stage'], '延后的卡面和风格按原顺序各做一次')


def test_card_batch(new):
    """自定义卡面独立生成后，合并顺序、字节和失败记录必须与串行一致。"""
    from concurrent.futures import ThreadPoolExecutor
    from svwb_skinswap.core_run import _GroupLog, _Run
    sw = Lab(new()).sw
    pic = mini.add_image(sw, (20, 50, 220, 255), 'parallel.png')
    sw.custom_cards = {str(mini.CARD): dict(cid=mini.CARD, normal=pic, fit='contain'),
                       '7': dict(cid=7, normal=pic)}
    rows = sw._rows()
    sw._inc_skip, sw._failed = set(), {}
    def voices(rows, files, groups, stats, report):
        for cid in ('1', '2'):
            files['shared'] = ('voice', cid.encode())
            groups['shared'] = 'customcard:' + cid
            report.append('voice' + cid)

    sw._custom_card_voices = voices
    serial, owners, counts, notes = {}, _GroupLog(), {}, []
    sw._custom_card_files(rows, serial, owners, counts, notes)
    sw._custom_card_voices(rows, serial, owners, counts, notes)
    expected = sw._inc_skip, sw._failed
    sw._inc_skip, sw._failed = set(), {}
    r = _Run([], [], None, None, {}, {})
    r.groups, r.stats = _GroupLog(), {}
    with ThreadPoolExecutor(max_workers=1) as pool:
        batch = pool.submit(sw._extra_batch, rows, 'cards')
        batch.result()
        check(not sw._inc_skip and not sw._failed, '后台卡图任务不提前改动主线程的失败记录')
        sw._merge_extra(r, batch)
    check(len(serial) > 1 and list(serial.items()) == list(r.files.items()) and owners == r.groups,
          '并行卡图与串行的文件内容、顺序和归组一致')
    check(owners.contrib == r.groups.contrib and r.groups.contrib['shared'] == {'customcard:1', 'customcard:2'},
          '并行生成同一资源仍记录全部来源，最后一项生效')
    check(counts == r.stats and notes == r.report and expected == (sw._inc_skip, sw._failed)
          and 'customcard:7' in sw._failed, '并行卡图的跳过、失败和重试信息完整')
    sw._inc_missing = {'cards': {'old'}}
    sw.xstyles_effective = lambda: {7: {'files': [{'kind': 'bundle', 'name': 'missing'}]}}
    sw.keepvoice_effective = lambda: []
    with ThreadPoolExecutor(max_workers=1) as pool:
        styles = pool.submit(sw._extra_batch, rows, 'styles')
        styles.result()
        check(sw._inc_missing == {'cards': {'old'}}, '联动风格后台生成期间不改动缺失记录')
        check(sw._merge_extra(r, styles) and sw._inc_missing == {'cards': {'old', 'missing'}},
              '联动风格合并后保留全部缺失记录')


def main(argv):
    os.makedirs(mini.TMP_ROOT, exist_ok=True)
    top = tempfile.mkdtemp(prefix='svwb_recover_', dir=mini.TMP_ROOT)
    remote.download = mini.no_network
    sleep, time.sleep = time.sleep, lambda s: sleep(min(s, 0.01))

    def new():
        return tempfile.mkdtemp(dir=top)
    try:
        test_speed_guards(new)
        test_classic_cached_output(new)
        test_prefetch_vs()
        test_pool_retry()
        test_style_cache(new)
        test_cold_schedule(new)
        test_card_batch(new)
        test_late_video(new)
        test_memo(new)
        test_resources(new)
        test_voice(new)
        test_half(new)
        test_cancel_busy(new)
        test_cache(new)
        print('[游戏代码：假的补丁]')
        fake, real = FakePatch(), core.SkinSwapper._code_patch
        core.SkinSwapper._code_patch = lambda self: fake
        try:
            test_code(new, {'View.bytes': b'VIEW' * 100}, lambda b: b.endswith(fake.TAG), lambda sw: setattr(sw, 'foil_scenes', ['battle']))
        finally:
            core.SkinSwapper._code_patch = real
        if argv:
            print('[游戏代码：真的补丁]')
            code = {f: get(os.path.join(argv[0], f)) for f in ('View.bytes', 'Presentation.bytes')}
            box = Lab(new(), code)
            hotfix.revert({p: [] for p in hotfix.copies(box.sw.data_dir)})
            parkpatch.revert(box.sw.data_dir)
            code = {f: get(os.path.join(os.path.dirname(box.view), f)) for f in code}
            st = hotfix.analyze(code['View.bytes'])
            if {st['state'], st['home'], st['frame_gold'], st['foil'], st['evo']} != {'orig'}:
                print('  - 这份代码打过认不回来的补丁，不能用来测')
            else:
                test_code(new, code, lambda b: hotfix.analyze(b)['foil'] == 'patched', lambda sw: setattr(sw, 'foil_scenes', ['battle']))
                test_half_code(new, code)
                test_lost(new, code)
    finally:
        time.sleep = sleep
        shutil.rmtree(top, ignore_errors=True)
    print('\n全部通过' if not mini.FAILS else f'\n{len(mini.FAILS)} 项没通过')
    return 1 if mini.FAILS else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
