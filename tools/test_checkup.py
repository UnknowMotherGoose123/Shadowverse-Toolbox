"""体检（svwb_skinswap/checkup.py + server.Backend.checkup）的单元测试。

在 C:\\Temp 下建一个 svwb_ 开头的临时目录，里面放假的游戏目录（明文 SQLite 的资源索引 + 几个资源文件）、
假的游戏日志备份和工具日志，跑一遍体检，核对结果；用完删掉。不碰真实的游戏目录和工具数据目录。

用法：python tools/test_checkup.py        （全部通过退出码 0）
"""
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))

from svwb_skinswap import checkup, privacy  # noqa: E402

TMP_ROOT = 'C:\\Temp' if os.name == 'nt' else tempfile.gettempdir()
FAILS = []


def check(cond, what):
    print(('  通过  ' if cond else '  失败  ') + what)
    if not cond:
        FAILS.append(what)


# ---------------------------------------------------------------- 假日志（照真实 Player.log 的写法）
LOG_HEAD = b'Input System module state changed to: Initialized.\n[Main]Awake\n'
HOME = b'addNTCrashHunterKitLog:Wizard2SceneManager ChangeScene:Title\nWizard2SceneManager ChangeScene:Home\n'
BATTLE = b'DebugDL:LoadScene Battle\nUnityEngine.Logger:Log(LogType, Object)\n' + b'filler line\n' * 50
RESET_BATTLE = (b'[HybridCLR]SceneManagerHook:UnloadSceneAsync:Battle\nUnityEngine.Logger:Log(LogType, Object)\n'
                b'UnityEngine.Debug:Log(Object)\nWizard2.Application.<OnSoftwareResetAsync>d__75:MoveNext()\n'
                b'Wizard2.Application.Wizard2SceneManager:OnSoftwareResetAsync(CancellationToken)\n')
RESET_HOME = (b'[HybridCLR]SceneManagerHook:UnloadSceneAsync:Home\nUnityEngine.Logger:Log(LogType, Object)\n'
              b'UnityEngine.Debug:Log(Object)\nWizard2.Application.<OnSoftwareResetAsync>d__75:MoveNext()\n')
DIAG = (b'System.NullReferenceException: Object reference not set to an instance of an object.\n'
        b'  at Wizard2.View.LeaderSkin.LeaderSkinSpineObject.LoadResourceAsync (UnityEngine.GameObject parent) [0x00000] in <0>:0 \n'
        b'UnityEngine.Logger:Log(LogType, Object)\nUnityEngine.Debug:LogError(Object)\n'
        b'Wizard2.View.LeaderSkin.<LoadResourceAsync>d__73:MoveNext()\n\n'
        b'System.NullReferenceException: Object reference not set to an instance of an object.\n'
        b'  at Wizard2.View.BattleStartCutin.LoadLeaderAssetAsync (System.String leaderSkinId) [0x00000] in <0>:0 \n'
        b'UnityEngine.Logger:Log(LogType, Object)\nUnityEngine.Debug:LogError(Object)\n'
        b'Wizard2.View.<StartDirectionAsync>d__57:MoveNext()\n\n')
SYNC = (b'[Wizard2AssetDownloader::SetNtDownloadErrorInfo] error code:0;url:https://example.invalid/manifests/Windows/develop/\n'
        b'UnityEngine.Logger:Log(LogType, Object)\nUnityEngine.Debug:LogError(Object)\n'
        b'Wizard2.Application.Wizard2AssetDownloader:SetNtDownloadErrorInfo(String, Int32)\n')


def test_privacy(tmp):
    print('[导出时遮掉个人信息]')
    log = ('SetUserInfo - server:dev,uid:123456789012,userName:小明同学\n----------- RoleName 小明同学\n'
           'enter room 123456789012 小明同学 build 1234567890123\n{"token": "abcdef123456", "viewer_id":"987654321"}\n'
           'Loading C:/Users/Zhang San/AppData/LocalLow/x host MYPC-2026 bundle sleeve_704541010\n'
           "PermissionError: 'C:\\\\Users\\\\Zhang San\\\\AppData' D:\\Users\\lisi\\a.txt C:\\Users\\Public\\b me@example.com\n"
           'E:\\Shadowverse\\MuMuLauncher.exe v2.6.8 皮肤 4104 → 5104\n')
    s = privacy.Scrubber(home='C:\\Users\\Zhang San', host='MYPC-2026')
    s.learn(log)
    out = s.clean(log)
    left = [w for w in ('123456789012 ', 'uid:1', '小明', 'abcdef', '987654321', 'Zhang', 'San', 'lisi', 'MYPC', 'example.com') if w in out]
    check(not left, '编号、昵称、凭证、用户名（带空格的也算）、电脑名、邮箱都遮掉' + (f'，漏了 {left}' if left else ''))
    keep = ('1234567890123', 'sleeve_704541010', 'C:\\Users\\Public\\b', 'E:\\Shadowverse\\MuMuLauncher.exe v2.6.8 皮肤 4104 → 5104', 'AppData/LocalLow/x')
    check(all(k in out for k in keep), '游戏目录、版本号、皮肤和卡牌编号这些查问题要用的都留着')
    check(out.count('\n') == log.count('\n') and s.clean(out) == out, '行数不变，再遮一遍也不会变')
    s = privacy.Scrubber(home='C:\\Users\\u', host='')
    s.learn('userName:Bat\nuserName:null\n')
    check(s.clean('ChangeScene:Battle Bat null') == 'ChangeScene:Battle <昵称> null', '英文昵称要整个词对上才遮')
    check(s.clean('----------- RoleName 后来的人\n') == '----------- RoleName <昵称>\n', '日志只剩半截、没学到昵称时，RoleName 这行也遮')
    for nick in ('小明&小红', "It's me", 'a,b"c'):
        s = privacy.Scrubber(home='C:\\Users\\u', host='')
        line = f'SetUserInfo - server:dev,uid:123456789012,userName:{nick}\nRoleName {nick}\nIt is ok {nick} end\n'
        s.learn(line)
        check(s.clean(line) == 'SetUserInfo - server:dev,uid:<玩家编号>,userName:<昵称>\nRoleName <昵称>\nIt is ok <昵称> end\n',
              f'昵称里有标点也整个遮掉，不误遮别的词：{nick}')
    s = privacy.Scrubber(home='C:\\Users\\u', host='')
    s.learn('SetUserInfo - uid:123456789012,userName:12\n')
    check(s.clean('[2026-12-21 10:12:00] 皮肤 12') == '[2026-12-21 10:12:00] 皮肤 12', '昵称是很短的数字时，不改日志里的时间和编号')
    check(s.clean('账号me@example.com登录失败 a@163.com或b@qq.com') == '账号<邮箱>登录失败 <邮箱>或<邮箱>', '邮箱紧挨着中文也遮')
    nested = s.clean(r'body={\"uid\":\"123456789012\",\"userName\":\"小明同学\",\"token\":\"abcdef123456\"}')
    check(nested == r'body={\"uid\":\"<玩家编号>\",\"userName\":\"<昵称>\",\"token\":\"<已遮掉>\"}', 'JSON 里再套一层 JSON 也遮')
    t0 = time.time()
    for x in ('aB3' * 400000, 'a.' * 300000, 'x@' + 'a.' * 300000 + '1', 'userName' + ' ' * 500000, 'C:' + '\\\\' * 300000, 'token' * 100000,
              '/' * 300000, '/\\' * 150000, 'uid' + '\\' * 300000, 'SetUserInfo' * 50000):
        s.learn(x)
        s.clean(x)
    check(time.time() - t0 < 15, f'上百万字没有换行的一行也不会卡住（{time.time() - t0:.1f} 秒）')
    a, b = os.path.join(tmp, 'a.log'), os.path.join(tmp, 'b.log')
    with open(a, 'wb') as fp:
        fp.write('进房 小明同学 '.encode() + b'\xff\xfe\n')
    with open(b, 'wb') as fp:
        fp.write(log.encode())
    z = zipfile.ZipFile(__import__('io').BytesIO(checkup.build_zip('报告 123456789012', '日志 小明同学', [('a.log', a), ('b.log', b), ('没有.log', a + 'x')])))
    text = b''.join(z.read(n) for n in z.namelist())
    check('小明'.encode() not in text and b'123456789012 ' not in text and '报告 <玩家编号>'.encode() in text, '压缩包里：一份日志里学到的昵称和编号，别的文件里也遮掉')
    check(b'\xff\xfe\n' in z.read('游戏日志/a.log') and len(z.namelist()) == 4, '不是 UTF-8 的字节原样保留，读不到的日志跳过')
    with open(b, 'rb') as fp:
        check(fp.read() == log.encode(), '电脑上的日志没有改动')
    old, checkup.LOG_MAX = checkup.LOG_MAX, 4000
    try:
        tail = '进房 123456789012 小明同学\n'.encode()
        cut = b'C:\\Users\\lisi\\AppData\\x\n'
        with open(a, 'wb') as fp:           # 切口正好落在「C:\\Us」后面
            fp.write(log.encode() + b'filler\n' * 2000 + cut + b'z' * (4000 - len(cut) + 5 - len(tail) - 1) + b'\n' + tail)
        z = zipfile.ZipFile(__import__('io').BytesIO(checkup.build_zip('', '', [('a.log', a)])))
        text = z.read('游戏日志/a.log').decode()
        check('lisi' not in text and '<玩家编号> <昵称>' in text, '日志太大只带后半段时：开头写的编号和昵称照样遮，切断的半行不带')
    finally:
        checkup.LOG_MAX = old


def test_scan():
    print('[游戏日志识别]')
    r = checkup.scan_game_log(LOG_HEAD + HOME + BATTLE + HOME + BATTLE + HOME)
    check(r == {'kicks': [], 'sync': 0, 'syncHome': False}, '正常打了两局：没有错误')
    r = checkup.scan_game_log(LOG_HEAD + HOME + RESET_HOME)
    check(not r['kicks'], '从主页软重启（卸 Home）：不算开局被踢')
    r = checkup.scan_game_log(LOG_HEAD + HOME + BATTLE + RESET_BATTLE + HOME)
    check(len(r['kicks']) == 1 and not r['kicks'][0]['diag'], '对战场景被软重启、没诊断补丁：算一次开局被踢，没有原因')
    r = checkup.scan_game_log(LOG_HEAD + HOME + BATTLE + DIAG + RESET_BATTLE + HOME)
    k = r['kicks']
    check(len(k) == 1 and k[0]['diag'], '有诊断补丁的记录：只算一次，标出诊断')
    check(bool(k) and 'NullReferenceException' in k[0]['reason'] and 'LoadResourceAsync' in k[0]['reason'],
          '诊断原因取第一处（内层）异常：' + (k[0]['reason'] if k else ''))
    r = checkup.scan_game_log(LOG_HEAD + BATTLE + DIAG)
    check(len(r['kicks']) == 1 and r['kicks'][0]['diag'], '只有诊断记录、日志在软重启前截断：也算一次')
    r = checkup.scan_game_log(LOG_HEAD + SYNC + b'x\n' + SYNC)
    check(r['sync'] == 2 and not r['syncHome'], '同步失败两次、没进主页')
    r = checkup.scan_game_log(LOG_HEAD + SYNC + HOME)
    check(r['sync'] == 1 and r['syncHome'], '同步失败后进了主页')
    check(checkup.parse_log_name('20261213-213518_国服.log')[1] == '国服', '解析备份文件名')
    check(checkup.parse_log_name('Player.log') == (None, ''), '认不出的文件名')


def ts(s):
    return time.mktime(time.strptime(s, '%Y-%m-%d %H:%M:%S'))


def make_logs(d):
    """gamelogs 三次游戏 + 工具日志（两次替换）。"""
    gl = os.path.join(d, 'gamelogs')
    os.makedirs(gl)
    pad = b'\n' * 600                                   # 备份时小于 1 KB 的不存，这里照样凑大一点
    with open(os.path.join(gl, '20261212-200000_国服.log'), 'wb') as fp:
        fp.write(LOG_HEAD + HOME + BATTLE + HOME + pad)
    with open(os.path.join(gl, '20261212-230634_国服.log'), 'wb') as fp:
        fp.write(LOG_HEAD + SYNC + pad)
    with open(os.path.join(gl, '20261213-213518_国服.log'), 'wb') as fp:
        fp.write(LOG_HEAD + HOME + BATTLE + DIAG + RESET_BATTLE + HOME + pad)
    with open(os.path.join(d, 'recent.log'), 'w', encoding='utf-8') as fp:
        fp.write('[2026-12-12 19:00:00] [ok] 替换完成：10 个资源 · 2 条字幕。启动游戏即可看到效果\n'
                 '[2026-12-12 23:05:00] [ok] 替换完成：46 个资源 · 94 条字幕。启动游戏即可看到效果\n'
                 '[2026-12-12 23:30:00] [ok] 游戏里已经是这个替换方案（设置、游戏资源、工具版本都没变），这次没有需要改的\n'
                 '[2026-12-13 10:00:00] [ok] 替换完成（演示模式，未写入游戏）：3 项\n')


def test_sessions(tmp):
    print('[最近的游戏 / 替换时间对照]')
    d = os.path.join(tmp, 'logs_only')
    os.makedirs(d)
    make_logs(d)
    sc = checkup.LogScanner()
    ss = sc.sessions(os.path.join(d, 'gamelogs'))
    ap = checkup.apply_times([os.path.join(d, 'recent.log.old'), os.path.join(d, 'recent.log')])
    check(len(ss) == 3 and ss[0]['file'].startswith('20261212-2000'), '按时间排好三次游戏')
    check([a[1] for a in ap] == ['替换完成：10 个资源 · 2 条字幕', '替换完成：46 个资源 · 94 条字幕'],
          '只认真正写了游戏的替换，去掉演示模式和没改动的那次')
    checkup.annotate(ss, ap)
    check(ss[0]['justApplied'] and ss[0]['justApplied']['time'] == ts('2026-12-12 19:00:00'), '第一次游戏前 1 小时替换过：刚替换过')
    check(ss[1]['justApplied'] and ss[1]['justApplied']['time'] == ts('2026-12-12 23:05:00'), '同步失败那次：前面刚替换过')
    check(ss[2]['justApplied'] is None and ss[2]['lastApply']['time'] == ts('2026-12-12 23:05:00'),
          '被踢那次：之前已经玩过一次，不算刚替换')
    a = checkup.alert_for(ss)
    check(bool(a) and a['kinds'] == ['kick'] and a['file'] == '20261213-213518_国服.log' and '开局被踢' in a['text'],
          '横幅提示只看最近一次游戏：' + (a['text'] if a else 'None'))
    check(checkup.alert_for(ss[:1]) is None, '最近一次没出错：不提示')
    st = os.stat(os.path.join(d, 'gamelogs', ss[0]['file']))
    check(sc.scan_file(os.path.join(d, 'gamelogs', ss[0]['file'])) is sc._cache[os.path.join(d, 'gamelogs', ss[0]['file'])][1]
          and st.st_size > 0, '同一份日志第二次读缓存')


# ---------------------------------------------------------------- 假的游戏目录 + 后端
def make_game(root):
    """Fake_Data/Persistent/meta（明文 SQLite）+ dat 下三个资源文件。返回 {资源名: (h, 内容)}。"""
    per = os.path.join(root, 'Fake_Data', 'Persistent')
    os.makedirs(os.path.join(per, 'dat'))
    con = sqlite3.connect(os.path.join(per, 'meta'))
    con.execute('create table a (i integer, n text, g text, l integer, c integer, h text, k text, s integer, e integer)')
    con.execute('create table c (n text, h text)')
    con.execute('create table r (f integer, t integer)')
    con.execute("insert into c values ('//root', 'ROOT')")
    files = {}
    for i, nm in enumerate(('res/a', 'res/b', 'res/c'), 1):
        data = (nm * 50).encode()
        h = hashlib.md5(data).hexdigest()[:26].upper().replace('0', 'A').replace('1', 'B')
        p = os.path.join(per, 'dat', h[:2], h)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as fp:
            fp.write(data)
        files[nm] = (h, data)
        con.execute('insert into a values (?,?,?,?,?,?,?,?,?)', (i, nm, '', len(data), 0, h, '', 1, 0))
    con.commit()
    con.close()
    return per, files


def test_backend(tmp):
    print('[后端体检（假的游戏目录）]')
    from svwb_skinswap import server, gamefs
    from svwb_skinswap.core import SkinSwapper, sha1
    game = os.path.join(tmp, 'game')
    data = os.path.join(tmp, 'data')
    os.makedirs(data)
    per, files = make_game(game)
    make_logs(data)
    # 演示模式建后端（不联网、不扫盘），停掉看游戏进程的线程，再当成普通模式用假的游戏目录
    b = server.Backend(data, demo=True)
    b.quit_event.set()
    time.sleep(0.2)
    b.demo = False
    orig_running = server.game_running
    server.game_running = lambda: None
    try:
        sw = SkinSwapper(game, data, log=lambda m, level='info': None)
        # 工具写过的三个文件：a 原样还在；b 被「游戏」改了内容；c 的索引被「游戏」改指了别的文件
        rec = {}
        for nm, (h, d) in files.items():
            p = sw._path(h)
            rec[h] = {'name': nm, 'new': sha1(d), 'stat': list(gamefs.FS.stat_key(p))}
        hb = files['res/b'][0]
        with open(sw._path(hb), 'wb') as fp:
            fp.write(b'changed by game' * 10)
        con = sqlite3.connect(os.path.join(per, 'meta'))
        con.execute("update a set h='ZZZZZZZZZZZZZZZZZZZZZZZZZZ' where n='res/c'")
        con.commit()
        con.close()
        sw.state.update({'files': rec, 'applied': [], 'time': ts('2026-12-12 23:05:00')})
        b.sw = sw
        b.cfg['game_dir'] = game
        b.cfg['diag_battle'] = True
        b.foreign_checked = time.time()
        b.foreign_info = {'n': 2, 'master': False, 'skins': ['芙莉莲(#1601)'], 'elsewhere': None, 'total': 2}
        mtime_meta = os.path.getmtime(os.path.join(per, 'meta'))
        snap = {p: os.path.getmtime(os.path.join(dp, p)) for dp, _, fns in os.walk(game) for p in fns}
        r = b.checkup()
        secs = {s['key']: s for s in r['sections']}
        check([s['key'] for s in r['sections']] == ['game', 'tool', 'mods', 'games'], '四部分都在')
        items = {i['label']: i for s in r['sections'] for i in s['items']}
        check(items['资源索引']['status'] == 'ok', '资源索引正常：' + items['资源索引']['value'])
        f = items.get('写进游戏的文件') or {}
        check(f.get('value') == '共 3 个：还在 1 个，被游戏换回 2 个', '写进游戏的文件：' + str(f.get('value')))
        check(sorted(f.get('list') or []) == ['res/b', 'res/c'], '列出被换回的资源名')
        d = items.get('诊断补丁（记录开局被踢的原因）') or {}
        check(d.get('value') == '已损坏' and r['diagOn'], '诊断开关开着但读不出游戏代码：已损坏，显示「关掉诊断补丁」')
        check(items['别的 Mod']['status'] == 'warn' and items['别的 Mod']['list'] == ['芙莉莲(#1601)'], '别的 Mod 列出主战者')
        g = [i for i in secs['games']['items'] if i['label'].endswith('退出的那次游戏')]
        check(len(g) == 2 and g[0]['value'] == '开局被踢回标题' and g[1]['value'] == '资源同步失败',
              '最近的游戏：新的在前，被踢、同步失败各一次')
        check('刚替换过' in g[1]['hint'] and '没有刚替换' in g[0]['hint'], '标明那次游戏前工具是否刚替换过')
        check(r['level'] == 'bad' and '体检报告' in r['text'] and '开局被踢回标题' in r['text'], '有问题，文本报告带上结论')
        # 游戏开着：资源索引不打开
        server.game_running = lambda: 'fake.exe'
        calls = []
        real_rows = sw._rows
        sw._rows = lambda con=None: calls.append(1) or real_rows(con)
        r2 = b.checkup()
        items2 = {i['label']: i for s in r2['sections'] for i in s['items']}
        check(items2['资源索引']['value'] == '游戏运行中，退出后再检查', '游戏开着：资源索引显示「游戏运行中，退出后再检查」')
        check(not calls, '游戏开着：没有读资源索引（_rows 一次都没调）')
        sw._rows = real_rows
        server.game_running = lambda: None
        # 导出：zip 里有报告、工具日志、游戏日志
        data_zip, name, _ = b.checkup_zip()
        z = zipfile.ZipFile(__import__('io').BytesIO(data_zip))
        names = z.namelist()
        check('体检报告.txt' in names and '工具日志.txt' in names
              and sum(n.startswith('游戏日志/2026') for n in names) == 3, f'导出的压缩包：{name}，{len(names)} 个文件')
        # 横幅提示
        b._refresh_checkup_alert()
        check(bool(b.checkup_alert) and b.checkup_alert['kinds'] == ['kick'], '启动后横幅提示上次游戏被踢')
        # 体检只读：游戏目录里的文件一个没动
        snap2 = {p: os.path.getmtime(os.path.join(dp, p)) for dp, _, fns in os.walk(game) for p in fns}
        check(snap == snap2 and os.path.getmtime(os.path.join(per, 'meta')) == mtime_meta, '体检没改游戏目录里的任何文件')
    finally:
        server.game_running = orig_running


def test_demo(tmp):
    print('[演示模式]')
    from svwb_skinswap import server
    data = os.path.join(tmp, 'demo')
    os.makedirs(data)
    b = server.Backend(data, demo=True)
    b.quit_event.set()
    r = b.checkup()
    vals = [i['value'] for s in r['sections'] for i in s['items']]
    check(r['demo'] and vals.count('演示模式下不检查') >= 4, '读游戏的项都显示「演示模式下不检查」')
    check(not r['canRevert'] and not r['diagOn'], '演示模式没有可还原的、诊断补丁没开')


def main():
    os.makedirs(TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_checkup_test_', dir=TMP_ROOT)
    try:
        test_scan()
        test_privacy(tmp)
        test_sessions(tmp)
        test_backend(tmp)
        test_demo(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f'\n{"全部通过" if not FAILS else f"{len(FAILS)} 项失败"}')
    if os.path.exists(tmp):
        print('临时目录没删干净：' + tmp)
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    main()
