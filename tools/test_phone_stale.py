"""手机版「游戏更新安装包后旧代码还在」的检查自测（不用手机、不用游戏安装包，用假目录和假 APK 模拟）。

python tools/test_phone_stale.py
全部通过最后打印 ALL_PHONE_STALE_TESTS_OK。只在系统临时目录下 svwb_ 开头的目录里读写，用完删掉。
"""
import os
import shutil
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from svwb_skinswap import fps, gamefs  # noqa: E402

PKG = 'com.netease.yzs.bili'
APK_VER = b'11.10.15.1'
OLD_VER = b'11.10.10.6'
NAMES = ('Application', 'View', 'Presentation', 'Model')      # 最后一个是工具不打补丁的
DAY = 86400


def new_code(n):
    return (n + '-new-').encode() * 50


def old_code(n):
    return (n + '-old-').encode() * 50


def net_code(n):
    return (n + '-net-').encode() * 50


class Env:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix='svwb_stale_')
        self.game = os.path.join(self.tmp, 'storage', 'emulated', '0', 'Android', 'data', PKG, 'files')
        self.hot = os.path.join(self.game, 'Hotfix', 'Android', 'Release')
        os.makedirs(self.hot)
        self.apk = os.path.join(self.tmp, 'data', 'app', '~~aa==', PKG + '-bb==', 'base.apk')
        os.makedirs(os.path.dirname(self.apk))
        with zipfile.ZipFile(self.apk, 'w') as z:
            for n in NAMES:
                z.writestr(fps.APK_HOTFIX + n + '.bytes', new_code(n))
            z.writestr(fps.APK_HOTFIX + fps.ANDROID_VER, APK_VER)
        self.installed = int(time.time() * 1000) - 2 * DAY * 1000      # 两天前装的新安装包
        fps.DATA_DIR = os.path.join(self.tmp, 'fps120')
        fps._apk_path = lambda gd: self.apk if fps._android_pkg(gd) else None
        fps.apk_installed_ms = lambda gd: self.installed
        fps._old_code_cache.clear()

    def write(self, name, data, age_days):
        p = os.path.join(self.hot, name)
        with open(p, 'wb') as fp:
            fp.write(data)
        t = time.time() - age_days * DAY
        os.utime(p, (t, t))

    def ver(self):
        return open(os.path.join(self.hot, fps.ANDROID_VER), 'rb').read()

    def mirror(self):
        return fps._bump_mirror(os.path.join(os.path.normpath(self.hot), fps.ANDROID_VER))

    def online(self, ver, lost=()):
        """游戏在线下载好的热更新：原件在 dat 里，资源索引记着校验值。lost：没下载到的。"""
        dat = os.path.join(self.game, 'dat')
        os.makedirs(dat, exist_ok=True)
        got = {}
        for n, data in [(x + '.bytes', net_code(x)) for x in NAMES] + [(fps.ANDROID_VER, ver)]:
            p = os.path.join(dat, 'H_' + n)
            if n not in lost:
                with open(p, 'wb') as fp:
                    fp.write(data)
            got[n] = (p, lambda raw, want=data: raw == want)
        fps.ONLINE_CODE[os.path.normpath(self.game)] = lambda: (lambda: got)

    def code(self):
        return {n: open(os.path.join(self.hot, n + '.bytes'), 'rb').read() for n in NAMES}

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


ORIG = {k: getattr(fps, k) for k in ('_apk_path', 'apk_installed_ms', 'DATA_DIR', 'SHELL_PKG_INFO', 'SHELL_OPEN', '_pm')}


def restore():
    for k, v in ORIG.items():
        setattr(fps, k, v)
    fps._shell_code_path.clear()
    fps._shell_miss.clear()
    fps._old_code_cache.clear()
    fps.ONLINE_CODE.clear()
    fps._online_memo.clear()


def case(fn):
    env = Env()
    try:
        fn(env)
        print('OK  ', fn.__doc__)
    finally:
        env.close()
        restore()


def t_old_bumped_no_record(env):
    """旧代码被旧版工具抬成安装包 +1、重装过工具 App 没有记录：判为旧代码，换成安装包的"""
    for n in NAMES:
        env.write(n + '.bytes', old_code(n), age_days=10)
    env.write(fps.ANDROID_VER, b'11.10.15.2', age_days=1)
    assert fps.android_stale(env.game) is True
    logs = []
    assert fps.android_seed(env.game, logs.append) is True
    assert env.ver() == APK_VER, env.ver()
    for n in NAMES:
        assert open(os.path.join(env.hot, n + '.bytes'), 'rb').read() == new_code(n)
    assert fps.android_stale(env.game) is False
    assert logs and '旧版' in logs[-1], logs


def t_game_downloaded_newer(env):
    """安装包之后游戏自己下载的新热更新（版本号也是 +1）：不误判"""
    for n in NAMES:
        env.write(n + '.bytes', (n + '-server-').encode() * 50, age_days=1)
    env.write(fps.ANDROID_VER, b'11.10.15.2', age_days=1)
    assert fps.android_stale(env.game) is False


def t_tool_bumped_record_lost(env):
    """工具在新代码上打了补丁、抬了版本号，记录丢了：没改过的文件和安装包一样，不误判"""
    env.write('Application.bytes', b'patched' + new_code('Application'), age_days=1)
    env.write('View.bytes', b'patched' + new_code('View'), age_days=1)
    env.write('Presentation.bytes', new_code('Presentation'), age_days=1.5)
    env.write(fps.ANDROID_VER, b'11.10.15.2', age_days=1)
    assert fps.android_stale(env.game) is False


def t_reinstalled_same_apk(env):
    """补丁打在新代码上之后又重装了同一个安装包、记录也丢了：判为旧代码也只是换回安装包原版（补丁之后重打）"""
    env.write('Application.bytes', b'patched' + new_code('Application'), age_days=5)
    env.write('View.bytes', new_code('View'), age_days=5)
    env.write('Presentation.bytes', new_code('Presentation'), age_days=5)
    env.write(fps.ANDROID_VER, b'11.10.15.2', age_days=5)
    assert fps.android_stale(env.game) is True
    fps.android_seed(env.game, lambda *_: None)
    assert open(os.path.join(env.hot, 'Application.bytes'), 'rb').read() == new_code('Application')


def t_not_bump_pattern(env):
    """版本号不像工具改出来的（比安装包新很多）：按游戏自己的更新对待，不动"""
    for n in NAMES:
        env.write(n + '.bytes', old_code(n), age_days=10)
    env.write(fps.ANDROID_VER, b'11.10.16.1', age_days=10)
    assert fps.android_stale(env.game) is False


def t_older_version(env):
    """版本号本来就比安装包旧：照旧判为旧代码"""
    for n in NAMES:
        env.write(n + '.bytes', old_code(n), age_days=10)
    env.write(fps.ANDROID_VER, OLD_VER, age_days=10)
    assert fps.android_stale(env.game) is True


def t_mirror_record(env):
    """工具数据目录的记录没了，游戏旁边那份还在：照样认出是旧代码"""
    for n in NAMES:
        env.write(n + '.bytes', old_code(n), age_days=0)          # 文件时间也很新，只能靠记录
    env.write(fps.ANDROID_VER, OLD_VER, age_days=0)
    c = fps.hotfix_copies(env.game)[0]
    # 模拟旧代码时期开 120 帧：版本号从 11.10.10.6 抬成 11.10.15.2（当时的安装包版本 +1 的效果）
    c['apk_version'] = (11, 10, 15, 1)
    c['version'] = (11, 10, 15, 1)
    vp = os.path.join(c['path'], fps.ANDROID_VER)
    with open(vp, 'wb') as fp:
        fp.write(b'11.10.15.1')
    fps._android_bump(c, lambda *_: None)
    assert env.ver() == b'11.10.15.2'
    assert os.path.isfile(env.mirror()), '游戏旁边没写记录'
    os.remove(fps._manifest_path())                                # 重装工具 App
    assert fps._load_bump_rec(vp)['orig_text'] == '11.10.15.1'
    # 记录里抬之前是 11.10.15.1（= 安装包），不旧；把记录改成旧代码时期的看能不能认出
    import json
    rec = json.load(open(env.mirror(), encoding='utf-8'))
    rec['orig_text'] = OLD_VER.decode()
    with open(env.mirror(), 'w', encoding='utf-8') as fp:
        json.dump(rec, fp)
    assert fps.android_stale(env.game) is True
    fps.android_seed(env.game, lambda *_: None)
    assert not os.path.exists(env.mirror()), '换代码后游戏旁边的旧记录没删'
    assert fps._load_bump_rec(vp) is None


def t_bump_unbump_mirror(env):
    """开 / 关 120 帧的版本号记录两处都写、两处都清"""
    for n in NAMES:
        env.write(n + '.bytes', new_code(n), age_days=1)
    env.write(fps.ANDROID_VER, APK_VER, age_days=1)
    c = fps.hotfix_copies(env.game)[0]
    assert fps._android_bump(c, lambda *_: None)
    assert env.ver() == b'11.10.15.2' and os.path.isfile(env.mirror())
    assert fps.android_stale(env.game) is False                    # 有记录：按抬之前的 11.10.15.1 判断，不旧
    assert fps._android_unbump(fps.hotfix_copies(env.game), lambda *_: None)
    assert env.ver() == APK_VER and not os.path.exists(env.mirror())
    assert fps._android_bump_record(fps.hotfix_copies(env.game)) is None


def t_shell_apk_path(env):
    """旧版 App 看不到 B 站服：经 Shizuku 的 dumpsys 拿安装包路径，只认这个包自己的目录"""
    fps._apk_path = ORIG['_apk_path']

    def no_pm():
        raise RuntimeError('看不到别的应用')
    fps._pm = no_pm
    code = os.path.dirname(env.apk).replace('\\', '/')             # 手机上的路径都是 /；Windows 上跑测试时换过来
    calls = []

    def info(pkg):
        calls.append(pkg)
        return ('== dumpsys package ==\ncodePath=/data/app/~~zz==/com.netease.yzs-cc==\n'
                f'versionName=11.10.15\ncodePath={code}\nlastUpdateTime=2026-12-14 20:31:05\n')
    fps.SHELL_PKG_INFO = info
    assert fps._apk_path(env.game) == code + '/base.apk'
    assert fps._apk_path(env.game) == code + '/base.apk' and len(calls) == 1, '路径没缓存'
    assert fps.apk_hotfix_version(env.game) == (11, 10, 15, 1)
    assert fps._apk_path(env.game.replace(PKG, 'com.netease.yzs')) is None   # 输出里没有官服自己的目录（不存在）


def t_shell_open(env):
    """App 自己打不开安装包时走 Shizuku 打开"""
    real = env.apk
    fps._apk_path = lambda gd: '/svwb_not_here/base.apk'
    fps.SHELL_OPEN = lambda p: open(real, 'rb')
    assert fps.apk_hotfix_version(env.game) == (11, 10, 15, 1)
    fps.SHELL_OPEN = None
    assert fps.apk_hotfix_version(env.game) is None


def t_server_fix(env):
    """一键替换前（游戏没开）会换掉旧代码；打开工具时游戏开着就先不动"""
    from svwb_skinswap import server
    for n in NAMES:
        env.write(n + '.bytes', old_code(n), age_days=10)
    env.write(fps.ANDROID_VER, b'11.10.15.2', age_days=1)

    class Sw:
        def _phone_dir(self):
            return env.game

    class Me:
        demo = False
        running = None
        logs = []

        def log(self, text, level='info'):
            self.logs.append((level, text))
    me, sw = Me(), Sw()
    keep = server.game_running
    try:
        server.game_running = lambda: '影之诗'
        assert server.Backend._fix_phone_stale_code(me, sw) is False
        assert env.ver() == b'11.10.15.2'
        assert any('退出游戏后自动换成新版' in t for _, t in me.logs), me.logs
        server.game_running = lambda: None
        assert server.Backend._fix_phone_stale_code(me, sw, force=True) is True
        assert env.ver() == APK_VER
    finally:
        server.game_running = keep


def t_core_pure_skin(env):
    """只换皮（不改游戏代码）时：有旧代码就换，没有热更新目录就不新建"""
    from svwb_skinswap import core
    for n in NAMES:
        env.write(n + '.bytes', old_code(n), age_days=10)
    env.write(fps.ANDROID_VER, b'11.10.15.2', age_days=1)

    class Me:
        def _phone_dir(self):
            return env.game

        def log(self, *a, **k):
            pass
    rep = []
    cls = next(v for v in vars(core).values() if isinstance(v, type) and hasattr(v, '_phone_fix_stale'))
    assert cls._phone_fix_stale(Me(), rep) is True and not rep, rep
    assert env.ver() == APK_VER
    shutil.rmtree(os.path.join(env.game, 'Hotfix'))
    assert cls._phone_fix_stale(Me(), rep) is False
    assert not os.path.exists(os.path.join(env.game, 'Hotfix'))


def t_online_plus_one(env):
    """在线热更新刚好是安装包 +1、装包又比下载晚：是真的热更新，不能拿安装包的盖掉（2026-12-24 替换后卡在标题「正在加载」）"""
    env.online(b'11.10.15.2')
    for n in NAMES:
        env.write(n + '.bytes', net_code(n), age_days=5)
    env.write(fps.ANDROID_VER, b'11.10.15.2', age_days=5)
    assert fps.android_stale(env.game) is False
    assert fps.android_seed(env.game, lambda *_: None) is False
    env.write('View.bytes', b'patched' + net_code('View'), age_days=5)      # 打过补丁的照样认得
    assert fps.android_stale(env.game) is False
    fps.android_sync_version(env.game, lambda *_: None)
    assert env.ver() == b'11.10.15.2' and env.code()['Model'] == net_code('Model')


def t_no_apk(env):
    """读不到安装包（Shizuku 刚断开）：不知道有没有打过补丁，版本号不能改回去，不然 120 帧和补丁都失效（2026-12-25 审查）"""
    env.write('View.bytes', b'patched' + new_code('View'), age_days=1)
    env.write(fps.ANDROID_VER, APK_VER, age_days=1)
    fps.android_sync_version(env.game, lambda *_: None)
    assert env.ver() == b'11.10.15.2'
    fps._apk_path = lambda gd: None
    fps.android_sync_version(env.game, lambda *_: None)
    assert env.ver() == b'11.10.15.2'


def t_online_rescue(env):
    """已经被换成安装包旧代码的：用游戏下载好的原件换回来，版本号抬过、改回去的两种都认"""
    for ver in (b'11.10.15.2', APK_VER):
        env.online(b'11.10.15.2')
        for n in NAMES:
            env.write(n + '.bytes', new_code(n), age_days=1)
        env.write('View.bytes', b'patched' + new_code('View'), age_days=1)
        env.write(fps.ANDROID_VER, ver, age_days=1)
        assert fps.android_stale(env.game) is True, ver
        logs = []
        assert fps.android_seed(env.game, logs.append) is True
        assert env.code() == {n: net_code(n) for n in NAMES} and env.ver() == b'11.10.15.2', ver
        assert fps.android_stale(env.game) is False and '游戏下载好的' in logs[-1], logs


def t_online_missing_dir(env):
    """files/Hotfix 没了、游戏下载好的还在：准备代码时用下载好的，不用安装包的旧版"""
    shutil.rmtree(os.path.join(env.game, 'Hotfix'))
    env.online(b'11.10.15.3')
    assert fps.android_seed(env.game, lambda *_: None) is True
    assert env.code() == {n: net_code(n) for n in NAMES} and env.ver() == b'11.10.15.3'


def t_online_unusable(env):
    """在线热更新没下完、比安装包旧、或者版本又往前走了：照原来的规则办，不拿半套代码去换"""
    for n in NAMES:
        env.write(n + '.bytes', old_code(n), age_days=10)
    env.write(fps.ANDROID_VER, OLD_VER, age_days=10)
    env.online(b'11.10.15.2', lost=('Model.bytes',))
    assert fps.android_stale(env.game) is True
    fps.android_seed(env.game, lambda *_: None)
    assert env.ver() == APK_VER and env.code() == {n: new_code(n) for n in NAMES}
    env.online(b'11.10.10.9')
    assert fps.android_stale(env.game) is False
    env.online(b'11.10.15.2')
    for n in NAMES:                                                          # 比索引里的还新：不动
        env.write(n + '.bytes', (n + '-later-').encode() * 50, age_days=1)
    env.write(fps.ANDROID_VER, b'11.10.15.4', age_days=1)
    assert fps.android_stale(env.game) is False


if __name__ == '__main__':
    assert isinstance(gamefs.FS, gamefs.LocalFS)
    for f in (t_old_bumped_no_record, t_game_downloaded_newer, t_tool_bumped_record_lost, t_reinstalled_same_apk,
              t_not_bump_pattern, t_older_version, t_mirror_record, t_bump_unbump_mirror, t_shell_apk_path,
              t_shell_open, t_server_fix, t_core_pure_skin, t_online_plus_one, t_online_rescue, t_online_missing_dir,
              t_online_unusable):
        case(f)
    print('ALL_PHONE_STALE_TESTS_OK')
