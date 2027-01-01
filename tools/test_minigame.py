"""迷你游戏目录的端到端自测：真的跑一遍「一键替换 → 再替换 → 出错 → 全部还原」，不需要装游戏。

用仓库自带的原版主数据（data/native_master）和联动风格包里的几张贴图（data/xstyles.zip）拼一个假的游戏目录：
资源索引是明文 SQLite，文件照游戏的规则异或加密、按哈希放好。替换流程（core.SkinSwapper）完全是真的，
只把联网取原版堵死（用到就算失败）。

用法：python tools/test_minigame.py        （全部通过退出码 0）
"""
import hashlib
import io
import json
import lzma
import os
import shutil
import sqlite3
import sys
import tempfile
import warnings
import zipfile

warnings.filterwarnings('ignore', module='UnityPy')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP_ROOT = os.environ.get('SVWB_TEST_ROOT') or ('C:\\Temp' if os.name == 'nt' else tempfile.gettempdir())

from PIL import Image  # noqa: E402

from svwb_skinswap import core, crypto, remote  # noqa: E402
from svwb_skinswap.master import MasterMemory  # noqa: E402

CARD, STYLE = 10804110, 81101100          # 哥斯拉联动风格对应的国服卡，和它在数据包里的风格编号
OTHER = 10924120                          # 另一张有联动资源的卡，用来改名
SKIN_A, SKIN_B = '1001', '1002'           # 主战者：拉芙莎茵、玛莉亚·玛丽丝
SLEEVE_A, SLEEVE_B = '90000001', '90000003'
# 没有主战者和卡背的样本：借联动风格包里结构差不多的文件（贴图包、特效预制体、真的 .pck 语音包）改个名字用
BORROW = {
    f'UI/LeaderSkinThumbnail/utx_thumb_{SKIN_A}': 'Card/Header/log_108041100',
    f'UI/LeaderSkinThumbnail/utx_thumb_{SKIN_B}': 'Card/Header/log_109241200',
    f'Prefabs/LeaderSkin/vs_{SKIN_A}': 'Card/MaterialsLow/108041100_M',
    f'Prefabs/LeaderSkin/vs_{SKIN_B}': 'Card/MaterialsLow/109241200_M',
    f'Prefabs/LeaderSkin/class_{SKIN_A}': 'Battle/Effect/Prefab/btl_10804110_1',
    f'Prefabs/LeaderSkin/class_{SKIN_B}': 'Battle/Effect/Prefab/btl_10924120_1',
    f'sound/Windows/d/Japanese(JP)/dx_btl_{SKIN_A}.pck': 'sound/Windows/d/Japanese(JP)/dx_10804110.pck',
    f'sound/Windows/d/Japanese(JP)/dx_btl_{SKIN_B}.pck': 'sound/Windows/d/Japanese(JP)/dx_10924120.pck',
    f'Sleeve/Materials/sleeve_{SLEEVE_A}_M': 'Card/Materials/108041110_M',
    f'Sleeve/Materials/sleeve_{SLEEVE_B}_M': 'Card/Materials/109241210_M',
}
FAILS = []


def check(ok, what):
    print(('  通过  ' if ok else '  失败  ') + what, flush=True)
    if not ok:
        FAILS.append(what)


def native_master():
    """国服的原版主数据（219 张表、LeaderSkinMaster 带排序号的那份）：(校验值, 内容)。"""
    d = core.NATIVE_MASTER_DIR
    for f in sorted(os.listdir(d)):
        with open(os.path.join(d, f), 'rb') as fp:
            raw = lzma.decompress(fp.read())
        mm = MasterMemory(raw)
        if len(mm.original_table('LeaderSkinMaster')[0]) == 11 and not getattr(mm, 'short', None):
            return int(f.split('.')[0], 16), raw
    raise SystemExit('没有国服的原版主数据')


def make_game(root):
    """返回 {资源名: (哈希, 磁盘上的内容, 异或密钥)}。"""
    per = os.path.join(root, 'Fake_Data', 'Persistent')
    os.makedirs(os.path.join(per, 'dat'))
    with zipfile.ZipFile(os.path.join(ROOT, 'svwb_skinswap', 'data', 'xstyles.zip')) as z:
        idx = json.loads(z.read('index.json'))
        st = next(s for s in idx['styles'] if s['sid'] == STYLE)
        res = [(f['name'], z.read(f['member'])) for f in st['files'] if f['kind'] == 'bundle' and 'Battle' not in f['name']]
        member = {f['name']: f['member'] for s in idx['styles'] for f in s['files']}
        res += [(new, z.read(member[old])) for new, old in BORROW.items()]
    _c, master = native_master()
    con = sqlite3.connect(os.path.join(per, 'meta'))
    con.execute('create table a (i integer, n text, g text, l integer, c integer, h text, k text, s integer, e integer)')
    con.execute('create table c (n text, h text)')
    con.execute('create table r (f integer, t integer)')
    con.execute("insert into c values ('//root', 'ROOT')")
    files = {}
    for i, (nm, plain) in enumerate([(core.MASTER_NAME, None)] + res, 1):
        e = 0 if plain is None else 1000003 * i          # 主数据在索引里没有密钥；贴图包有
        disk = master if plain is None else crypto.xor_file(plain, e)
        h = core.content_name(disk)                     # 和真的一样按内容命名（base32）
        p = os.path.join(per, 'dat', h[:2], h)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as fp:
            fp.write(disk)
        files[nm] = (h, disk, e)
        con.execute('insert into a values (?,?,?,?,?,?,?,?,?)', (i, nm, '', len(disk), crypto.checksum(disk), h, '', 1, e))
    con.commit()
    con.close()
    return files


def tree(game):
    """游戏目录下全部文件的内容哈希。"""
    out = {}
    for d, _, fs in os.walk(game):
        for f in fs:
            p = os.path.join(d, f)
            with open(p, 'rb') as fp:
                out[os.path.relpath(p, game)] = hashlib.sha256(fp.read()).hexdigest()
    return out


def read(sw, files, name):
    h, _d, e = files[name]
    with open(sw._path(h), 'rb') as fp:
        return crypto.xor_file(fp.read(), e)


def add_image(sw, color, name):
    os.makedirs(sw.custom_cards_dir, exist_ok=True)
    b = io.BytesIO()
    Image.new('RGBA', (600, 800), color).save(b, 'PNG')
    with open(os.path.join(sw.custom_cards_dir, name), 'wb') as fp:
        fp.write(b.getvalue())
    return {'file': name, 'sha1': hashlib.sha1(b.getvalue()).hexdigest()}


def picture(data):
    """资源包里最大的那张贴图。"""
    import UnityPy
    texs = [o.read() for o in UnityPy.load(data).objects if o.type.name == 'Texture2D']
    return max(texs, key=lambda t: (t.m_Width * t.m_Height, t.m_Name)).image.convert('RGB')


def texture_color(data):
    return picture(data).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))


def image_diff(a, b):
    """两个资源包的图平均每个像素差多少（0 到 255）。"""
    from PIL import ImageChops, ImageStat
    x, y = (picture(d).resize((32, 32), Image.Resampling.BOX) for d in (a, b))
    return sum(ImageStat.Stat(ImageChops.difference(x, y)).mean) / 3


def tok_in(name, ids):
    return any(core.tok(i).search(name) for i in ids)


def near(a, b, tol=12):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def files_color(sw, files):
    """游戏里那张卡面现在是什么：'red' / 'blue' / 'other'。"""
    c = texture_color(read(sw, files, next(n for n in files if n.endswith('Textures/108041100'))))
    return 'red' if near(c, (200, 40, 40)) else 'blue' if near(c, (30, 60, 220)) else 'other'


def foil_hint_tests(sw):
    """「游戏更新了代码文件，普卡显示为闪卡需要重新替换」只看游戏会加载的那份代码。真的代码文件不能进仓库，这里造状态。"""
    from svwb_skinswap import hotfix
    print('[普卡闪卡：该提示才提示]')
    vers = {'live': (11, 10, 15, 2), 'old': (11, 9, 10, 29), 'newer': (11, 11, 0, 0), 'same': (11, 10, 15, 2), 'unread': None}
    ok = {'state': 'orig', 'home': 'orig', 'foil': 'patched', 'foil_scenes': ['battle'], 'frame_gold': 'orig'}
    orig = dict(ok, foil='orig', foil_scenes=[])
    unknown = dict(ok, foil='unknown', foil_scenes=[])
    saved = hotfix.status, hotfix.ops._copy_ver, hotfix.ops._active_copy, sw._can_foil, sw.foil_scenes, sw.state.get('foil_scenes')
    hotfix.ops._copy_ver = lambda d: vers[os.path.basename(d)]

    def active(paths):
        known = [p for p in paths if vers[os.path.basename(os.path.dirname(p))]]
        return max(known, key=lambda p: vers[os.path.basename(os.path.dirname(p))])
    hotfix.ops._active_copy = active

    def hints(want, **copies):
        hotfix.status = lambda *a, **k: [dict(s, path=os.path.join('x', n, 'View.bytes')) for n, s in copies.items()]
        sw.foil_scenes = want
        return [x for x in sw.update_reasons([]) if '闪卡' in x]
    try:
        sw._can_foil = lambda: True
        sw.state['foil_scenes'] = ['battle']
        for what, old in (('是原版', orig), ('认不出', unknown), ('打着别的场景', dict(ok, foil_scenes=['deck']))):
            check(hints(['battle'], live=ok, old=old) == [], f'游戏不加载的旧副本{what}：不提示')
        for what, copies in (('游戏加载的那份变回原版', {'live': orig, 'old': ok}), ('只剩一部分', {'live': dict(ok, foil='partial')}),
                             ('认不出', {'live': unknown}), ('来了更新的版本', {'live': ok, 'newer': orig}),
                             ('版本号相同的另一份是原版', {'live': ok, 'same': orig}), ('读不出版本号的一份是原版', {'live': ok, 'unread': orig})):
            check(any('游戏更新' in x for x in hints(['battle'], **copies)), f'{what}：要提示')
        check(hints(['battle', 'deck'], live=ok) == ['普卡显示为闪卡设置有变化'], '只改了设置：只说设置有变化')
        sw._can_foil = lambda: False
        sw.state['foil_scenes'] = []
        check(hints(['battle'], live=ok) == [], '这个服改不了代码：不提示')
    finally:
        hotfix.status, hotfix.ops._copy_ver, hotfix.ops._active_copy, sw._can_foil, sw.foil_scenes, sw.state['foil_scenes'] = saved


def style_name_tests(sw, game, files):
    print('[增量替换：只切换卡牌风格改名]')
    sw.card_style = {10001120: 1030900}
    sw.apply_auto([])
    before = tree(game)
    sw.card_style_rename = {'10001120': True}
    check(any('风格改名' in x for x in sw.update_reasons([])), '单独改名也会提示待替换')
    info = sw.apply_auto([])[2]
    check(info['mode'] == 'inc' and not info['groups'], '切换改名不用重做卡图、语音等资源组')
    after = tree(game)
    changed = [os.path.basename(k) for k in before if before[k] != after.get(k)]
    check(changed == [files[core.MASTER_NAME][0]], '只有主数据发生变化')
    mm = MasterMemory(read(sw, files, core.MASTER_NAME))
    lab = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
    check(lab['CN_10001120'] == '春乌菈菈' and lab['CN_86201120'] == '春乌菈菈', '普通版和活动版均使用风格名')
    check(not sw.update_reasons([]) and not sw.verify_incremental([]), '改名记录和替换结果一致')
    sw.card_style_rename = {}
    sw.apply_auto([])
    check(tree(game) == before, '关闭改名后还原原名，风格不变')
    sw.card_style = {}
    sw.apply_auto([])


def main_test(tmp):
    game, data = os.path.join(tmp, 'game'), os.path.join(tmp, 'data')
    files = make_game(game)
    origin = tree(game)
    logs = []
    sw = core.SkinSwapper(game, data, log=lambda m, level='info': logs.append((level, m)))
    tex = next(n for n in files if n.endswith('Textures/108041100'))

    print('[第一次替换：改名 + 自定义卡面]')
    sw.names = {str(OTHER): '测试改的名字'}
    sw.custom_cards = {str(CARD): {'cid': CARD, 'fit': 'cover', 'evoSame': True, 'evo': None,
                                   'normal': add_image(sw, (200, 40, 40, 255), 'red.png')}}
    n, report = sw.apply([])
    check(n > 0, f'写进了 {n} 个文件')
    check(any('测试' in x or '改名' in x for x in report), '报告里写了改名')
    check(near(texture_color(read(sw, files, tex)), (200, 40, 40)), '卡面贴图换成了自己的图（取平均颜色）')
    mm = MasterMemory(read(sw, files, core.MASTER_NAME))
    lab = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
    olab = {r[0]: r[1] for r in MasterMemory(files[core.MASTER_NAME][1]).table('MasterTextLabel')}
    check(lab.get(f'CN_{OTHER}') == '测试改的名字', '主数据里的卡名改了')
    check({k for k in olab if olab[k] != lab.get(k)} == {f'CN_{OTHER}'} and len(lab) == len(olab), '其它文字一条都没动')
    check(len(read(sw, files, core.MASTER_NAME)) == len(files[core.MASTER_NAME][1]), '主数据文件大小不变')
    now = tree(game)
    changed = {k for k in origin if now.get(k) != origin[k]}
    recs = {os.path.basename(k) for k in changed}
    check(set(now) == set(origin), '没有多出或少掉文件（资源索引也没有多出临时文件）')
    check(recs == set(sw.state['files']), '改过的文件都有记录，记录里没有多余的')
    check(not any(k.endswith('meta') for k in changed), '资源索引没有被改')
    check(all(sw._backup_ok(h, r) for h, r in sw.state['files'].items()), '每个改过的文件都有完好的备份')

    print('[设置没变]')
    check(sw.update_reasons([]) == [], '不提示要重新替换')
    sw.apply_auto([])
    check(tree(game) == now, '再替换一次，游戏文件一个字节都没变')
    style_name_tests(sw, game, files)
    check(tree(game) == now, '清空风格后保留原有的手动卡名和自定义卡面')

    print('[增量替换：只换图]')
    sw.custom_cards = {str(CARD): dict(sw.custom_cards[str(CARD)], normal=add_image(sw, (30, 60, 220, 255), 'blue.png'))}
    sw.apply_auto([])
    check(near(texture_color(read(sw, files, tex)), (30, 60, 220)), '卡面换成了新的图')
    inc = tree(game)
    sw.apply([])
    check(tree(game) == inc, '增量替换和整套重做的结果逐字节一样')

    print('[游戏把文件换回了原版]')
    h, disk, _e = files[tex]
    with open(sw._path(h), 'wb') as fp:
        fp.write(disk)
    check(any('游戏更新' in x for x in sw.update_reasons([])), '认得出来，提示要重新替换')
    sw.apply_auto([])
    check(tree(game) == inc, '再替换一次就补回来了，别的文件不变')

    print('[换主战者、换卡背]')
    before = tree(game)
    swaps = [(SKIN_A, SKIN_B, None), (SLEEVE_A, SLEEVE_B, core.SLEEVE_PARTS)]
    check('替换方案有变化' in sw.update_reasons(swaps), '提示要重新替换')
    report = sw.apply_auto(swaps)[1]
    print('      ' + '\n      '.join(report))
    for what, a, b in (('头像', f'UI/LeaderSkinThumbnail/utx_thumb_{SKIN_A}', f'UI/LeaderSkinThumbnail/utx_thumb_{SKIN_B}'),
                       ('对战立绘', f'Prefabs/LeaderSkin/vs_{SKIN_A}', f'Prefabs/LeaderSkin/vs_{SKIN_B}'),
                       ('卡背', f'Sleeve/Materials/sleeve_{SLEEVE_A}_M', f'Sleeve/Materials/sleeve_{SLEEVE_B}_M')):
        got = read(sw, files, a)
        to_new = image_diff(got, read(sw, files, b))
        to_old = image_diff(got, crypto.xor_file(files[a][1], files[a][2]))
        check(to_new < 3 and to_old > 8, f'{what}换成了来源的图（和来源相差 {to_new:.1f}，和原来相差 {to_old:.1f}）')
    now = tree(game)
    check({os.path.basename(k) for k in now if now[k] != before[k]}
          <= {files[n][0] for n in files if n == core.MASTER_NAME or n in BORROW and tok_in(n, (SKIN_A, SLEEVE_A))}, '只动了目标的文件，来源的没动')
    voice = f'sound/Windows/d/Japanese(JP)/dx_btl_{SKIN_A}.pck'
    v = open(sw._path(files[voice][0]), 'rb').read()
    check(v != files[voice][1], '语音包换了')
    lab = {r[0]: r[1] for r in MasterMemory(read(sw, files, core.MASTER_NAME)).table('MasterTextLabel')}
    check(lab[f'LSPT_N{SKIN_A}'] == olab[f'LSPT_N{SKIN_B}'], f'主战者名字也换了（{lab[f"LSPT_N{SKIN_A}"]}）')
    sw.apply(swaps)
    check(tree(game) == now, '增量替换和整套重做的结果逐字节一样')
    sw.apply_auto([])
    check(tree(game) == before, '取消换皮后回到之前的样子')

    print('[去掉一项]')
    sw.custom_cards = {}
    sw.apply_auto([])
    now = tree(game)
    h_tex = files[tex][0]
    check(all(now[k] == origin[k] for k in now if os.path.basename(k) == h_tex), '去掉自定义卡面后，贴图变回原版')
    check(set(sw.state['files']) == {files[core.MASTER_NAME][0]}, '只剩主数据还是改过的')

    foil_hint_tests(sw)

    print('[写文件前出错：状态记录不能丢]')
    before_state = {h: r['new'] for h, r in sw.state['files'].items()}
    real = sw.uses_foil_code
    sw.uses_foil_code = lambda: (_ for _ in ()).throw(RuntimeError('测试：故意出错'))
    sw.names = {str(OTHER): '第二个名字'}
    err = ''
    try:
        sw.apply([])
    except Exception as ex:
        err = f'{type(ex).__name__}: {ex}'
    sw.uses_foil_code = real
    check(err == 'RuntimeError: 测试：故意出错', f'报的是真正的原因（{err}）')
    with open(sw.state_path, encoding='utf-8') as fp:
        disk = json.load(fp)
    check({h: r['new'] for h, r in disk['files'].items()} == before_state, '上次写的文件仍然记着，以后能还原')
    check(disk.get('inc_dirty') is True, '记着没有正常完成，下次整套重做')

    print('[重开工具后继续、最后全部还原]')
    sw = core.SkinSwapper(game, data, log=lambda m, level='info': logs.append((level, m)))
    sw.names = {str(OTHER): '第二个名字'}
    sw.apply_auto([])
    mm = MasterMemory(read(sw, files, core.MASTER_NAME))
    check({r[0]: r[1] for r in mm.table('MasterTextLabel')}.get(f'CN_{OTHER}') == '第二个名字', '重开后替换正常')
    sw.revert_all()
    check(tree(game) == origin, '全部还原后，整个游戏目录和一开始逐字节一样')
    check(not sw.state.get('files'), '还原后没有残留记录')


def no_network(*a, **k):
    raise AssertionError('自测不应该联网')


if __name__ == '__main__':
    os.makedirs(TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_mini_', dir=TMP_ROOT)
    remote.download = no_network
    try:
        main_test(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.exit(1 if FAILS else 0)
