"""界面后台的端到端自测：开真的本地服务，用迷你游戏目录走一遍「选目录 → 改设置 → 一键替换 → 存 / 载入配置 → 全部还原」。

和网页一样发 HTTP 请求。不联网、不碰用户自己的配置和游戏（数据目录、LOCALAPPDATA、用户目录都指到临时目录）。

用法：python tools/test_backend.py        （全部通过退出码 0）
"""
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import warnings

warnings.filterwarnings('ignore', module='UnityPy')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_minigame as mini  # noqa: E402
from test_minigame import CARD, FAILS, OTHER, TMP_ROOT, check, files_color, make_game, tree  # noqa: E402


class Client:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}'

    def call(self, path, body=None, headers=None, raw=False):
        """返回 (状态码, 内容)。body 不是 None 就发 POST。"""
        h = {'X-SVWB': '1', 'Content-Type': 'application/json'} if body is not None else {}
        h.update(headers or {})
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={k: v for k, v in h.items() if v is not None})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
                return r.status, b if raw else json.loads(b)
        except urllib.error.HTTPError as ex:
            b = ex.read()
            try:
                return ex.code, json.loads(b)
            except ValueError:
                return ex.code, b

    def wait(self, seconds=90):
        """等后台的任务做完，返回最后的状态。"""
        end = time.time() + seconds
        while time.time() < end:
            st = self.call('/api/state')[1]
            if not st.get('task') and not st.get('loading'):
                return st
            time.sleep(0.1)
        raise SystemExit('等了太久，任务还没做完')


def png(color):
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (300, 400), color).save(b, 'PNG')
    return b.getvalue()


def guard_tests(c):
    print('[只收工具自己窗口发来的请求]')
    for what, h in (('没带专用请求头', {'X-SVWB': None}), ('从别的网站发来', {'Origin': 'https://evil.example'}),
                    ('来源是 null', {'Origin': 'null'}), ('Host 是别的域名', {'Host': 'evil.example'})):
        check(c.call('/api/names', {'names': {}}, h)[0] == 403, f'{what}：拒绝')
    check(c.call('/api/state', headers={'Host': 'evil.example'})[0] == 403, '读取接口也查 Host')
    check(c.call('/../server.py', raw=True)[0] in (400, 404) and c.call('/%2e%2e/server.py', raw=True)[0] in (400, 404)
          and c.call('/..%5cserver.py', raw=True)[0] in (400, 404), '不能用 .. 读到网页目录外面的文件')
    check(c.call('/api/nope', {})[0] == 404, '没有的接口返回 404')
    code, page = c.call('/', raw=True)
    check(code == 200 and b'<html' in page[:2000].lower(), '首页打得开')


def settings_tests(c):
    print('[改设置：不对的内容要拒绝]')
    for path, body in (('/api/names', {'names': []}), ('/api/names', {'names': {str(OTHER): '长' * 41}}),
                       ('/api/plan', {'plan': [{'target': '1001', 'source': '1002', 'parts': 'model'}]}),
                       ('/api/card_art', {'ids': 'x'}), ('/api/card_faces', {'pairs': {}}), ('/api/avatar', {'list': 'x'}),
                       ('/api/foil_scenes', {'scenes': 'battle'}), ('/api/card_style', {'styles': []}),
                       ('/api/custom_cards', {'cid': 'x'}), ('/api/custom_cards', {'cid': CARD, 'data': ''}),
                       ('/api/custom_cards', {'cid': CARD, 'data': base64.b64encode(b'not an image').decode()}),
                       ('/api/stage_swap', {'target': 'x'}), ('/api/profiles', {'action': 'save', 'name': ' '}),
                       ('/api/profiles', {'action': 'load', 'name': '没有'}), ('/api/profiles', {'action': 'import', 'file': {'a': 1}}),
                       ('/api/dir', {'path': os.path.join(TMP_ROOT, '没有这个目录')})):
        code, r = c.call(path, body)
        check(code == 400 and bool(r.get('error')), f'{path} {json.dumps(body, ensure_ascii=False)[:46]}：{str(r.get("error"))[:40]}')
    print('[改设置：存得住、读得回]')
    code, st = c.call('/api/names', {'names': {str(OTHER): ' 新名字 ', 'x': '丢掉', '10001110': ''}})
    check(code == 200, '改名')
    code, st = c.call('/api/custom_cards', {'cid': CARD, 'fit': 'cover', 'data': 'data:image/png;base64,'
                                            + base64.b64encode(png((200, 40, 40))).decode()})
    check(code == 200 and str(CARD) in json.dumps(st.get('customCards')), '设自定义卡面')
    code, st = c.call('/api/stage_swap', {'action': 'set', 'target': 1, 'scene': 2})
    check(code == 200, '场景互换：' + str(st.get('error', '好了')))
    for path in ('/api/skins', '/api/homes', '/api/sleeve_list', '/api/stage_list', '/api/stage_swap_list', '/api/card_styles',
                 '/api/names', '/api/avatar', '/api/card_faces', '/api/cards', '/api/log', '/api/profiles', '/api/groups',
                 '/api/classic', '/api/mods', '/api/checkup'):
        code, r = c.call(path)
        check(code == 200 and isinstance(r, (dict, list)), f'{path} 读得出来' + ('' if code == 200 else f'：{r}'))


def mod_zip(path, base, assets, kind='leader', labels=None):
    from svwb_skinswap import modformat
    modformat.write_zip(path, {'name': '测试 Mod', 'author': '作者', 'kind': kind, 'baseId': base, 'labels': labels or {},
                               'sleeve': {'id': base} if kind == 'sleeve' else {}}, assets)
    with open(path, 'rb') as fp:
        return fp.read()


def mod_tests(c, b, tmp, game, files):
    print('[第三方 Mod：导入、替换、删除]')
    from svwb_skinswap import texfit, crypto
    from PIL import Image
    before = tree(game)
    up = {'Content-Type': 'application/octet-stream', 'X-File-Name': 'mod.zip'}

    def painted(name, color):
        h, disk, e = files[name]
        return texfit.repaint_bundle_image(crypto.xor_file(disk, e), Image.new('RGBA', (300, 400), color + (255,)))
    thumb = f'UI/LeaderSkinThumbnail/utx_thumb_{mini.SKIN_B}'
    p = os.path.join(tmp, 'mod.zip')
    raw = mod_zip(p, mini.SKIN_B, [(thumb, painted(thumb, (30, 60, 220)))], labels={f'LSPT_N{mini.SKIN_B}': 'Mod 里的名字'})
    code, r = c.call('/api/mods/upload', raw, up)
    check(code == 200 and r.get('assetCount') == 1 and str(r.get('origId')) == mini.SKIN_B, f'主战者 Mod 导入，认出来自哪个皮肤（{str(r)[:80] if code != 200 else r["origId"]}）')
    mid = r['imported']
    c.call('/api/mods/act', {'action': 'rename', 'modId': mid, 'name': '改了名'})
    check(any(m.get('name') == '改了名' for m in c.call('/api/mods')[1].get('mods', [])), '改名')
    code, st = c.call('/api/mods/plan', {'items': [{'target': mini.SKIN_A, 'modId': mid}, {'target': '1003', 'modId': 'no-such'}]})
    check(code == 200 and [x['target'] for x in b.cfg['mods']] == [mini.SKIN_A], '用到一个主战者上；不存在的 Mod 不收')
    c.call('/api/apply', {})
    c.wait()
    got = mini.picture(mini.read(b.sw, files, f'UI/LeaderSkinThumbnail/utx_thumb_{mini.SKIN_A}')).getpixel((20, 60))
    check(mini.near(got, (30, 60, 220), 20), f'头像换成了 Mod 里的图（{got}）')
    from svwb_skinswap import core
    lab = {r[0]: r[1] for r in mini.MasterMemory(mini.read(b.sw, files, core.MASTER_NAME)).table('MasterTextLabel')}
    check(lab[f'LSPT_N{mini.SKIN_A}'] == 'Mod 里的名字', '名字用 Mod 里带的')

    sl = f'Sleeve/Materials/sleeve_{mini.SLEEVE_B}_M'
    raw = mod_zip(p, mini.SLEEVE_B, [(sl, painted(sl, (200, 40, 40)))], 'sleeve')
    code, r = c.call('/api/mods/upload', raw, up)
    check(code == 200 and r.get('kind') == 'sleeve', '卡背 Mod 导入，认得出是卡背')
    for what, body in (('不是压缩包', b'junk' * 100), ('里面没有认得的资源', mod_zip(p, '1', [('x/y.txt', b'hello')]))):
        code, e = c.call('/api/mods/upload', body, up)
        check(code == 400 and e.get('error'), f'{what}：不收（{str(e.get("error"))[:40]}）')
    import zipfile
    with zipfile.ZipFile(p, 'w') as z:
        z.writestr('../../evil.txt', b'x')
        z.writestr('assets/' + thumb, painted(thumb, (30, 60, 220)))
    with open(p, 'rb') as fp:
        c.call('/api/mods/upload', fp.read(), up)
    check(not any('evil.txt' in fs for _d, _s, fs in os.walk(tmp)), '压缩包里的 .. 路径写不到外面')
    check(c.call('/api/mods/import', {'path': 'C:\\Windows', 'data': base64.b64encode(b'junk').decode()})[0] == 400, '不收网页传来的本机路径')

    for m in c.call('/api/mods')[1].get('mods', []):
        c.call('/api/mods/act', {'action': 'delete', 'modId': m['id']})
    check(not b.cfg['mods'] and not c.call('/api/mods')[1].get('mods'), '删除 Mod 后方案里也没有了')
    c.call('/api/apply', {})
    c.wait()
    check(tree(game) == before, '再替换一次，回到用 Mod 之前的样子')


def main_test(tmp):
    from svwb_skinswap import server, updates
    game, data = os.path.join(tmp, 'game'), os.path.join(tmp, 'data')
    os.makedirs(data)
    files = make_game(game)
    origin = tree(game)
    updates._request = mini.no_network
    server.game_running = lambda: None
    # 演示模式建后台（不联网、不扫硬盘），停掉看游戏进程的线程，再当成普通模式用（和 test_checkup 一样）
    b = server.Backend(data, demo=True)
    b.quit_event.set()
    time.sleep(0.2)
    b.demo, b.quit_event = False, threading.Event()
    b._found_dirs = lambda *a, **k: {}
    server.Handler.backend, server.Handler.web_dir = b, os.path.join(mini.ROOT, 'svwb_skinswap', 'web')
    httpd = server.Server(('127.0.0.1', 0), server.Handler)
    b.httpd, b.port = httpd, httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    c = Client(b.port)
    try:
        guard_tests(c)
        check(c.call('/api/apply', {})[0] == 400, '没选游戏目录时不能替换')
        code, st = c.call('/api/dir', {'path': game})
        check(code == 200, '选迷你游戏目录')
        c.wait()
        settings_tests(c)
        check(tree(game) == origin, '改设置不会动游戏文件')

        print('[一键替换]')
        code, st = c.call('/api/apply', {})
        check(code == 200, '开始替换')
        c.wait()
        check(not (b.result or {}).get('error'), f'做完没有报错（{(b.result or {}).get("error")}）')
        check(files_color(b.sw, files) == 'red', '卡面换成了自己的图')
        applied = tree(game)
        check(applied != origin, '游戏文件改了')

        print('[配置：存、改、载入]')
        check(c.call('/api/profiles', {'action': 'save', 'name': '甲'})[0] == 200, '存成配置')
        exported = c.call('/api/profiles', {'action': 'export', 'name': '甲'})[1]['file']
        c.call('/api/names', {'names': {}})
        c.call('/api/custom_cards', {'action': 'clear'})
        c.call('/api/stage_swap', {'action': 'clear'})
        check(not b.cfg.get('names') and not b._custom_cards(), '清空了设置')
        check(c.call('/api/profiles', {'action': 'import', 'file': exported})[0] == 200, '导出的配置能再导入')
        code, r = c.call('/api/profiles', {'action': 'load', 'name': '甲'})
        c.wait()
        check(code == 200 and b.cfg['names'] == {str(OTHER): '新名字'} and str(CARD) in b._custom_cards(), '载入后设置回来了，图片也还在')
        c.call('/api/apply', {})
        c.wait()
        check(tree(game) == applied, '再替换一次，结果和之前一样')

        mod_tests(c, b, tmp, game, files)

        print('[重开工具]')
        with open(os.path.join(data, 'config.json'), encoding='utf-8') as fp:
            cfg = json.load(fp)
        check(cfg['names'] == {str(OTHER): '新名字'} and cfg['game_dir'] == game, '设置写进了配置文件')

        print('[全部还原]')
        check(c.call('/api/revert', {'clearPlan': True})[0] == 200, '开始还原')
        c.wait()
        check(tree(game) == origin, '还原后游戏目录和一开始逐字节一样')
        check(not b.cfg['names'] and not b._custom_cards(), '方案清空了')

        print('[清理缓存]')
        keep = os.path.join(b.data_dir, 'backup', 'keep.bin')
        junk = os.path.join(b.data_dir, 'fitcache', 'x.bin')
        for p in (keep, junk):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'wb') as fp:
                fp.write(bytes(5_000_000))
        check(c.call('/api/cache')[1]['bytes'] >= 5_000_000, '算得出缓存占了多少')
        check(c.call('/api/cache/clear', {})[0] == 200 and c.wait()['result']['ok'], '清理完成')
        check(c.call('/api/cache')[1]['bytes'] == 0 and os.path.isfile(keep), '缓存清空了，备份没动')

        print('[战场背景铺满]')
        from svwb_skinswap import stage
        sky = {'1': {'sid': 1, 'file': 'a.png', 'sha1': 'x'}}
        mid = {'1': {'sid': 1, 'file': 'a.png', 'sha1': 'x', 'mode': 'panel'}}
        check(stage.has_sky(sky) and not stage.has_sky(mid) and not stage.has_sky(None), '分得清铺满和中间一块')
        m, fov, near = stage.camera_fixed(([0, 0, 0], [10, 0, 0]))
        check(abs(m[1, 3] + 200 / 512) < 1e-6 and abs(m[2, 2] * 512 - 1) < 1e-6 and (fov, near) == (60.0, 0.3), '没有相机预设时的固定镜头算得对')
        import numpy as np
        from PIL import Image
        axes = [np.array(a, float) for a in stage.BOX_FACES]
        check(all(np.allclose(a @ a.T, np.eye(3)) and np.linalg.det(a) > 0 for a in axes)
              and np.allclose(sum(a[2] for a in axes), 0), '围住镜头的六面朝向都对，没有装反的')
        faces = stage.project_faces(Image.new('RGB', (64, 36), (200, 80, 40)), 60.0, 64, 10)
        check(sorted(faces) == list(range(6)) and {len(v) for v in faces.values()} == {64 * 64 // 2}, '六个面都生成了贴图')
        old = b.sw.state
        b.sw.state = dict(old, stages=sky)
        why = [w for w in b.sw._update_reasons_iter([]) if '铺满背景' in w]
        b.sw.state = dict(old, stages=sky, stage_algo=stage.VER)
        check(len(why) == 1 and not [w for w in b.sw._update_reasons_iter([]) if '铺满背景' in w], '旧版做的铺满背景会提示重新替换，做过就不再提示')
        b.sw.state = old

        print('[导出诊断]')
        code, z = c.call('/api/checkup/export', raw=True)
        check(code == 200 and z[:2] == b'PK', '体检压缩包导得出来')
    finally:
        b.quit_event.set()
        httpd.shutdown()
        httpd.server_close()


if __name__ == '__main__':
    os.makedirs(TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_backend_', dir=TMP_ROOT)
    os.environ['SVWB_KNOWN_DIRS'] = os.path.join(tmp, 'known_dirs.json')
    for k in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        os.environ[k] = tmp
    mini.remote.download = mini.no_network
    try:
        main_test(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.stdout.flush()
    os._exit(1 if FAILS else 0)          # 后台线程可能还在收尾，不等它们
