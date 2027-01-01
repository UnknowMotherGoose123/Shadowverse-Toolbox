"""游戏启动模块自测（国服直启、回滚、回退启动器、国际服 Epic / Steam / 直启）。"""
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from svwb_skinswap import gamelaunch  # noqa: E402


def _make_fake_pe(encrypted=True):
    """构造最小合法 PE 样本（前 256 字节可加密，0x110 处为 PE\\0\\0）。"""
    buf = bytearray(0x400)
    buf[0:2] = b'MZ'
    struct.pack_into('<I', buf, 0x3C, 0x110)
    buf[0x110:0x114] = b'PE\0\0'
    buf[0x200:0x210] = b'KEEP_TAIL_BYTES!'
    if encrypted:
        buf[:256] = gamelaunch.xor_header_bytes(buf[:256])
    return bytes(buf)


class _DummyProc:
    def __init__(self, rc=0):
        self._rc = rc
        self._done = False

    def poll(self):
        return self._rc if self._done else None

    def wait(self):
        self._done = True
        return self._rc


def test_cn_arg_and_header():
    t = time.struct_time((2026, 12, 31, 12, 0, 0, 0, 0, -1))
    arg = gamelaunch.cn_launch_arg('1.0.3', t=time.mktime(t))
    want = 'Shadowverse_1.0.3_' + hashlib.md5(b'20261231').hexdigest()
    assert arg == want, (arg, want)

    tmp = tempfile.mkdtemp(prefix='svwb_launch_hdr_')
    try:
        p_enc = os.path.join(tmp, 'a.o')
        p_plain = os.path.join(tmp, 'b.exe')
        p_bad = os.path.join(tmp, 'c.o')
        with open(p_enc, 'wb') as f:
            f.write(_make_fake_pe(encrypted=True))
        with open(p_plain, 'wb') as f:
            f.write(_make_fake_pe(encrypted=False))
        with open(p_bad, 'wb') as f:
            f.write(b'\x99' * 512)
        assert gamelaunch.cn_header_state(p_enc) == 'encrypted'
        assert gamelaunch.cn_header_state(p_plain) == 'plain'
        assert gamelaunch.cn_header_state(p_bad) == 'unknown'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cn_direct_launch_and_restore():
    tmp = tempfile.mkdtemp(prefix='svwb_launch_cn_')
    try:
        data_dir = os.path.join(tmp, gamelaunch.CN_EXE_STEM + '_Data')
        os.makedirs(data_dir)
        o_path = os.path.join(tmp, gamelaunch.CN_EXE_STEM + '.o')
        exe_path = os.path.join(tmp, gamelaunch.CN_EXE_STEM + '.exe')
        orig_bytes = _make_fake_pe(encrypted=True)
        with open(o_path, 'wb') as f:
            f.write(orig_bytes)

        # 选子目录也能定位到根目录
        found = gamelaunch.find_cn_target(data_dir)
        assert found and os.path.normcase(found[0]) == os.path.normcase(tmp), found

        seen = []

        def fake_popen(cmd, **kw):
            seen.append((cmd, kw.get('cwd'), gamelaunch.cn_header_state(cmd[0])))
            return _DummyProc(0)

        res = gamelaunch.launch_cn_direct(data_dir, ver='1.0.3', popen=fake_popen, start_restore=False)
        assert res['mode'] == 'cn_direct', res
        assert len(seen) == 1
        cmd, cwd, st_when_launch = seen[0]
        assert os.path.normcase(cmd[0]) == os.path.normcase(exe_path)
        assert cmd[1].startswith('Shadowverse_1.0.3_') and len(cmd[1].split('_')[2]) == 32
        assert st_when_launch == 'plain'
        assert os.path.isfile(exe_path) and not os.path.isfile(o_path)

        # 模拟后台恢复流程（进程已退出）：改回 .o 且恢复加密，逐字节与原文件一致
        old_sleep = gamelaunch.time.sleep
        gamelaunch.time.sleep = lambda _s: None
        try:
            gamelaunch._restore_cn_after_launch(_DummyProc(0), exe_path, o_path, True)
        finally:
            gamelaunch.time.sleep = old_sleep
        assert os.path.isfile(o_path) and not os.path.isfile(exe_path)
        with open(o_path, 'rb') as f:
            assert f.read() == orig_bytes, '退出后恢复的 .o 与启动前不一致'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cn_direct_rollback_and_fallback():
    tmp = tempfile.mkdtemp(prefix='svwb_launch_fb_')
    try:
        o_path = os.path.join(tmp, gamelaunch.CN_EXE_STEM + '.o')
        exe_path = os.path.join(tmp, gamelaunch.CN_EXE_STEM + '.exe')
        orig_bytes = _make_fake_pe(encrypted=True)
        with open(o_path, 'wb') as f:
            f.write(orig_bytes)

        def boom(*_a, **_k):
            raise OSError('拒绝访问')

        try:
            gamelaunch.launch_cn_direct(tmp, popen=boom, start_restore=False)
            assert False, '应当抛 LaunchError'
        except gamelaunch.LaunchError:
            pass
        # 失败后必须完整回滚
        assert os.path.isfile(o_path) and not os.path.isfile(exe_path)
        with open(o_path, 'rb') as f:
            assert f.read() == orig_bytes

        # 文件头未知时自动回退到合作版启动器
        with open(o_path, 'wb') as f:
            f.write(b'\x77' * 512)
        fake_launcher = os.path.join(tmp, 'launcher.exe')
        with open(fake_launcher, 'wb') as f:
            f.write(b'MZ')
        called = []
        old_via = gamelaunch.launch_cn_via_launcher
        gamelaunch.launch_cn_via_launcher = lambda launcher_path=None, ver=None, popen=None: (
            called.append(launcher_path) or {'mode': 'cn_launcher', 'exe': launcher_path, 'title': 't', 'text': 'x'}
        )
        try:
            logs = []
            res = gamelaunch.launch_game(tmp, launcher_path=fake_launcher, log=lambda m, lv='info': logs.append((m, lv)))
            assert res['mode'] == 'cn_launcher' and res.get('fallback') is True
            assert called == [fake_launcher]
            assert any(lv == 'warn' for _, lv in logs)
        finally:
            gamelaunch.launch_cn_via_launcher = old_via
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_intl_epic_steam_direct():
    tmp = tempfile.mkdtemp(prefix='svwb_launch_intl_')
    try:
        # 1. Epic 目录 + manifest
        epic_dir = os.path.join(tmp, 'EpicGames', 'ShadowverseWorldsBeyONv4y')
        os.makedirs(os.path.join(epic_dir, 'ShadowverseWB_Data'))
        os.makedirs(os.path.join(epic_dir, '.egstore'))
        with open(os.path.join(epic_dir, 'ShadowverseWB.exe'), 'wb') as f:
            f.write(b'MZ')
        mdir = os.path.join(tmp, 'Manifests')
        os.makedirs(mdir)
        with open(os.path.join(mdir, 'svwb.item'), 'w', encoding='utf-8') as f:
            json.dump({
                'InstallLocation': epic_dir,
                'CatalogNamespace': 'ns1',
                'CatalogItemId': 'item2',
                'AppName': 'app3',
            }, f)
        opened = []
        res = gamelaunch.launch_intl(epic_dir, manifests_dir=mdir, open_uri=opened.append)
        assert res['mode'] == 'intl_epic', res
        assert opened == ['com.epicgames.launcher://apps/ns1%3Aitem2%3Aapp3?action=launch&silent=true']

        # 2. Steam 目录
        steam_dir = os.path.join(tmp, 'steamapps', 'common', 'ShadowverseWB')
        os.makedirs(os.path.join(steam_dir, 'ShadowverseWB_Data'))
        with open(os.path.join(steam_dir, 'ShadowverseWB.exe'), 'wb') as f:
            f.write(b'MZ')
        old_steam = gamelaunch._has_steam_client
        gamelaunch._has_steam_client = lambda: True
        try:
            opened.clear()
            res2 = gamelaunch.launch_intl(steam_dir, manifests_dir=mdir, open_uri=opened.append)
            assert res2['mode'] == 'intl_steam', res2
            assert opened == [f'steam://rungameid/{gamelaunch.STEAM_APP_ID}']
        finally:
            gamelaunch._has_steam_client = old_steam

        # 3. 独立目录直启 exe
        plain_dir = os.path.join(tmp, 'StandaloneWB')
        os.makedirs(os.path.join(plain_dir, 'ShadowverseWB_Data'))
        exe_p = os.path.join(plain_dir, 'ShadowverseWB.exe')
        with open(exe_p, 'wb') as f:
            f.write(b'MZ')
        pop = []
        res3 = gamelaunch.launch_intl(plain_dir, manifests_dir=mdir, popen=lambda cmd, **kw: pop.append((cmd, kw['cwd'])))
        assert res3['mode'] == 'intl_direct', res3
        assert pop and os.path.normcase(pop[0][0][0]) == os.path.normcase(exe_p)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_real_machine_readonly():
    """若本机装有国服/国际服，做只读探测核对（不改动任何游戏文件）。"""
    cn = r'E:\Shadowverse'
    if os.path.isdir(cn):
        info = gamelaunch.inspect_launch(cn, scan_launcher=False)
        assert info['ok'] and info['mode'] == 'cn_direct', info
        target = gamelaunch.find_cn_target(cn)
        assert target is not None
        cur = target[2] if os.path.isfile(target[2]) else target[1]
        assert gamelaunch.cn_header_state(cur) in ('encrypted', 'plain')

    epic = r'C:\Program Files\Epic Games\ShadowverseWorldsBeyONv4y'
    if os.path.isdir(epic):
        info = gamelaunch.inspect_launch(epic, scan_launcher=False)
        assert info['ok'] and info['mode'] == 'intl_epic', info


def test_backend_state_and_debounce():
    """验证 Backend.state() 的 launcher/launchMode/launchTip 字段以及 launch_game 连点防抖。"""
    from svwb_skinswap import server, server_tracker

    tmp = tempfile.mkdtemp(prefix='svwb_launch_be_')
    try:
        o_path = os.path.join(tmp, gamelaunch.CN_EXE_STEM + '.o')
        with open(o_path, 'wb') as f:
            f.write(_make_fake_pe(encrypted=True))

        # 构造最小伪 Backend 测试 _launch_info 和 launch_game
        class FakeBackend(server_tracker.TrackerMixin):
            def __init__(self):
                self.demo = False
                self.cfg = {'game_dir': tmp}
                self.launcher = None
                self._launch_cache = None
                self._launched_at = 0.0
                self.task = None
                self.logs = []

            def log(self, msg, level='info'):
                self.logs.append((msg, level))

            def state(self):
                info = server.Backend._launch_info(self)
                return {'game': {'launcher': bool(info['ok']), 'launchMode': info['mode'], 'launchTip': info['tip']}}

        b = FakeBackend()
        st = b.state()
        assert st['game']['launcher'] is True and st['game']['launchMode'] == 'cn_direct', st

        # 测 launch_game 调用和 2.5 秒防连点
        called = []
        old_lg = server_tracker.gamelaunch.launch_game
        old_gr = server_tracker.game_running
        server_tracker.game_running = lambda: None
        server_tracker.gamelaunch.launch_game = lambda g, **kw: (
            called.append(g) or {'mode': 'cn_direct', 'exe': o_path, 'title': '正在启动游戏', 'text': '已跳过启动器'}
        )
        try:
            res = b.launch_game()
            assert res['launched']['mode'] == 'cn_direct'
            assert called == [tmp]
            # 立刻再点一次应被防抖拦截
            try:
                b.launch_game()
                assert False, '短时间连点应被防抖拦截'
            except server_tracker.ApiError as ex:
                assert '稍候' in str(ex)
        finally:
            server_tracker.gamelaunch.launch_game = old_lg
            server_tracker.game_running = old_gr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    for fn in (
        test_cn_arg_and_header,
        test_cn_direct_launch_and_restore,
        test_cn_direct_rollback_and_fallback,
        test_intl_epic_steam_direct,
        test_real_machine_readonly,
        test_backend_state_and_debounce,
    ):
        fn()
        print('PASS:', fn.__name__)
    print('ALL OK')
