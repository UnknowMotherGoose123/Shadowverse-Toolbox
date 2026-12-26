"""更新功能的自测：检查新版本、下载（断线续传、校验）、热更新包（检查、作者签名、安装、启动失败自动停用）。不联网。

用法：python tools/test_updates.py        （全部通过退出码 0）
"""
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP_ROOT = 'C:\\Temp' if os.name == 'nt' else tempfile.gettempdir()

from svwb_skinswap import hotpatch, patchsig, updates  # noqa: E402

FAILS = []
UA = 'selftest'


def check(ok, what):
    print(('  通过  ' if ok else '  失败  ') + what, flush=True)
    if not ok:
        FAILS.append(what)


def raises(fn, kind, *words):
    try:
        fn()
    except kind as ex:
        return all(w in str(ex) for w in words)
    return False


def sha(b):
    return hashlib.sha256(b).hexdigest()


class FakeNet:
    """代替 updates._request。serve：[(状态码, 从哪里开始给, 给多少字节后断开)]，一次请求用一项。"""

    def __init__(self, body, serve):
        self.body, self.serve, self.ranges = body, list(serve), []

    @contextlib.contextmanager
    def __call__(self, url, user_agent, accept='*/*', timeout_ms=0, extra=''):
        self.ranges.append(extra)
        status, start, n = self.serve.pop(0)
        part = self.body[start:start + n] if status in (200, 206) else b''
        buf = [part[i:i + 1000] for i in range(0, len(part), 1000)]
        yield (lambda: buf.pop(0) if buf else b''), status, len(self.body) - start if part else 0


def fake_exe(n=5000):
    b = bytearray(os.urandom(n))
    b[:2] = b'MZ'
    b[0x3C:0x40] = (0x80).to_bytes(4, 'little')
    b[0x80:0x84] = b'PE\0\0'
    return bytes(b)


def download_tests(tmp):
    print('[下载]')
    updates.time.sleep = lambda s: None
    exe, dest = fake_exe(), os.path.join(tmp, 'new.exe')
    url = updates.DOWNLOAD_PREFIX + 'v9.9.9/Shadowverse-Toolbox.exe'
    info = {'download': url, 'size': len(exe), 'sha256': sha(exe)}

    def go(serve, body=exe, inf=info, fn=updates.download_exe):
        updates._request = net = FakeNet(body, serve)
        fn(inf, dest, UA)
        return net

    seen = []
    updates._request = FakeNet(exe, [(200, 0, 9999)])
    updates.download_exe(info, dest, UA, lambda a, b: seen.append((a, b)))
    check(open(dest, 'rb').read() == exe and seen[-1] == (5000, 5000), '一次下完，内容和进度都对')
    net = go([(200, 0, 2000), (206, 2000, 1000), (206, 3000, 9999)])
    check(net.ranges == ['', 'Range: bytes=2000-', 'Range: bytes=3000-'], '断开两次，从断开的位置接着下')
    check(open(dest, 'rb').read() == exe, '接起来的内容和原文件一样')
    go([(200, 0, 2000), (200, 0, 9999)])
    check(open(dest, 'rb').read() == exe, '服务器不支持续传时从头下，不会拼出坏文件')

    def bad(what, serve, body=exe, inf=info, fn=updates.download_exe, words=()):
        ok = raises(lambda: go(serve, body, inf, fn), updates.UpdateError, *words)
        check(ok and not os.path.exists(dest), what)
    evil = bytearray(exe)
    evil[3000] ^= 1
    bad('内容被改了一个字节：拒绝，文件删掉', [(200, 0, 9999)], bytes(evil), words=('校验不通过',))
    bad('比说好的大：拒绝', [(200, 0, 9999)], exe + b'x', words=('比预期大',))
    bad('一直连不上：报错', [(503, 0, 0)] * 9, words=('503',))
    bad('一直断、下不完：报错', [(200, 0, 100)] + [(206, 100, 0)] * 9)
    junk = b'<html>' + exe[6:]
    bad('校验值对但不是 exe：拒绝', [(200, 0, 9999)], junk, dict(info, sha256=sha(junk)), words=('不是有效的 exe',))
    bad('没有校验值：不下载', [], inf=dict(info, sha256=''), words=('没有校验值',))
    for u in ('https://evil.example/a.exe', updates.DOWNLOAD_PREFIX.replace('https', 'http') + 'v1/a.exe',
              'https://github.com/someone/else/releases/download/v1/a.exe', url[:-4] + '.zip', ''):
        bad(f'不是本仓库发布页的 exe 不下载（{u[:50] or "空地址"}）', [], inf=dict(info, download=u))
    zurl = updates.DOWNLOAD_PREFIX + 'v9.9.9/x-patch-r1.zip'
    p = {'download': zurl, 'size': len(exe), 'sha256': sha(exe), 'name': 'x'}
    go([(200, 0, 9999)], inf={'patch': p}, fn=updates.download_patch)
    check(os.path.getsize(dest) == len(exe), '更新包能下载')
    os.remove(dest)
    bad('更新包没有校验值：不下载', [], inf={'patch': dict(p, sha256='')}, fn=updates.download_patch, words=('没有校验值',))
    bad('更新包地址不是本仓库：不下载', [], inf={'patch': dict(p, download='https://evil.example/a.zip')}, fn=updates.download_patch)
    bad('数据包没有校验值：不下载', [], inf=dict(p, sha256=''), fn=updates.download_xstyles, words=('没有校验值',))


def check_tests():
    print('[检查新版本]')
    rel = {'tag_name': 'v2.10.0', 'html_url': 'u', 'published_at': 't', 'assets': [
        {'name': 'a-patch-r3-android.zip', 'browser_download_url': 'A', 'size': 1, 'digest': 'sha256:' + 'AB' * 32},
        {'name': 'a-patch-r2.zip', 'browser_download_url': 'W', 'size': 2, 'digest': 'sha256:' + 'cd' * 32},
        {'name': 'Tool.exe', 'browser_download_url': 'E', 'size': 3}],
        'body': '改了东西\r\n\r\nSHA256 (Tool.exe): ' + 'EF' * 32 + '\r\nSHA256 (Other.exe): ' + '11' * 32
                + '\r\n**Full Changelog**: x\r\nCo-Authored-By: y'}
    ans = {updates._API_LATEST: (200, json.dumps(rel).encode())}
    updates.http_get = lambda url, ua, accept='*/*', timeout_ms=0, limit=0: ans.get(url, (404, b''))
    r = updates.check('2.9.9', UA)
    check(r['newer'] and r['latest'] == '2.10.0', '2.10.0 比 2.9.9 新（按数字比，不按文字比）')
    check(not updates.check('2.10.0', UA)['newer'] and not updates.check('2.10.1', UA)['newer'], '一样或更旧的不提示')
    check(r['sha256'] == 'ef' * 32, 'exe 的校验值从说明里按文件名取，不会拿错')
    fixed = dict(rel, body='修正\n\nSHA256 (Tool.exe): ' + 'ef' * 32 + ' build 1798120700\n')
    ans[updates._API_LATEST] = (200, json.dumps(fixed).encode())
    f = updates.check('2.10.0', UA, build=1798120602)
    check(f['newer'] and f['rebuilt'] and f['notes'] == '修正' and f['sha256'] == 'ef' * 32, '同版本号重新发布：构建号更大就提示修正版')
    check(not any(updates.check('2.10.0', UA, build=b)['newer'] for b in (1798120700, 1798120800, 0)), '构建号一样、更大或从源码运行：不提示')
    n = updates.check('2.9.9', UA, build=1)
    check(n['newer'] and not n['rebuilt'], '真正的新版本不叫修正版')
    ans[updates._API_LATEST] = (200, json.dumps(dict(fixed, assets=rel['assets'][1:])).encode())
    check(not updates.check('2.10.0', UA, 'android', build=1)['newer'], '修正版没有附手机包时不提示手机版')
    ans[updates._API_LATEST] = (200, json.dumps(rel).encode())
    check(not updates.check('2.10.0', UA, build=1)['newer'], '发布说明里没写构建号时不提示')
    check(r['notes'] == '改了东西', '更新说明里去掉校验值、对比链接和署名')
    check((r['patch']['download'], r['patch']['runtime']) == ('W', 2), '电脑版拿电脑版的更新包')
    a = updates.check('2.9.9', UA, 'android')['patch']
    check((a['download'], a['runtime'], a['sha256']) == ('A', 3, 'ab' * 32), '手机版拿手机版的更新包')
    rows = {'windows': ('2.10.0', '甲（乙）'), 'android': ('2.8.0', '丙')}
    ans[updates._API_LATEST] = (200, json.dumps(dict(rel, body='改了\n\n' + updates.installer_text(rows) + '\n\nSHA256 (Tool.exe): ' + 'ef' * 32
                                                    + ' build 5\n')).encode())
    w, a = updates.check('2.9.9', UA), updates.check('2.9.9', UA, 'android')
    check((w['installer'], a['installer']) == ({'since': '2.10.0', 'why': '甲（乙）'}, {'since': '2.8.0', 'why': '丙'}), '读出两个平台的安装包改动')
    check(w['notes'] == '改了' and w['sha256'] == 'ef' * 32 and r['installer'] is None, '安装包说明不混进更新内容，以前没写的发布照常')
    need_tests(w, a)
    ans[updates._API_LATEST] = (403, b'')
    check(raises(lambda: updates.check('1', UA), updates.UpdateError, '太频繁'), '被限流时说清楚')
    ans[updates._API_LATEST] = (404, b'')
    ans[updates._RAW_SERVER] = (200, b"VERSION = '3.0.0'\n")
    r = updates.check('2.9.9', UA)
    check(r['newer'] and r['download'] is None, '还没发过版本时读代码里的版本号，没有下载地址')
    ans[updates._API_LIST] = (200, json.dumps([
        dict(rel, tag_name=t, body=b, draft=d) for t, b, d in
        (('v2.0.0', '二', False), ('v2.0.1', '三', False), ('v2.0.2', '草稿', True), ('v2.1.0', '四', False), ('v3.0.0', '五', False))]).encode())
    got = [(x['version'], x['notes']) for x in updates.release_notes('2.0.0', '2.1.0', UA)]
    check(got == [('2.1.0', '四'), ('2.0.1', '三')], '更新说明只列中间那几版，新的在前，不含草稿')


def need_tests(win, phone):
    """要不要重新下载安装包：比的是安装包自带的版本，不是正在跑的版本。"""
    from unittest.mock import patch
    from svwb_skinswap import server

    def need(info, shell, runtime=3, is_phone=False, **kw):
        b = server.Backend.__new__(server.Backend)
        b.app_update, b._patch_need_full, b.is_phone = dict(info, **kw), '', lambda: is_phone
        with patch.dict(os.environ, SVWB_BUILTIN_VERSION=shell, SVWB_SHELL_RUNTIME=str(runtime), SVWB_HOTPATCH_ROOT='x'):
            return b.installer_need()
    check(need(win, '2.9.9') == ('advise', '甲（乙）'), '安装包比那次改动旧：建议重新下载，写明原因')
    check(need(win, '2.10.0') == ('no', ''), '安装包已经包含那次改动：不用重新下载')
    check(need(phone, '2.8.0', is_phone=True)[0] == 'no' and need(phone, '2.7.9', is_phone=True)[0] == 'advise', '手机版看手机安装包的版本')
    check(need(win, '2.9.9', runtime=1)[0] == 'must' and need(phone, '2.9.9', 2, True)[0] == 'must', '装不了更新包：必须重新下载')
    check(need(win, '2.9.9', newer=False)[0] == '' and need(phone, '2.9.9', 3, True, patch=None)[0] == '', '没有新版本、手机版安装文件还没传上去：不提示')
    check(need(win, '2.9.9', installer=None)[0] == 'no', '以前的发布没写这一段：按不用重新下载')


def patch_zip(path, ver='99.0.0', **kw):
    """造一个更新包。kw：files 改内容、man 改清单、raw 另外塞进去的文件（不进清单）、seed 用这把私钥签名、after 签名以后再改清单。"""
    code = {'svwb_skinswap/__init__.py': b'', 'svwb_skinswap/server.py': b'X = 1\n',
            'svwb_skinswap/version.py': f"VERSION = '{ver}'\n".encode()}
    man = {'version': ver, 'runtime': 1, 'build': 5, 'data': {}, 'files': {n: sha(b) for n, b in code.items()}}
    man.update(kw.get('man') or {})
    if kw.get('seed'):
        patchsig.sign_manifest(man, kw['seed'])
    man.update(kw.get('after') or {})
    code.update(kw.get('files') or {})
    with zipfile.ZipFile(path, 'w') as z:
        for n, b in {**code, **(kw.get('raw') or {})}.items():
            if b is not None:
                z.writestr(n, b)
        if not kw.get('no_man'):
            z.writestr('patch.json', json.dumps(man))
    return path


def sign_tests(tmp):
    print('[热更新包：作者签名]')
    # RFC 8032 第 7.1 节的标准测试向量
    for seed, pub, msg, sig in (
            ('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60',
             'd75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a', '',
             'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b'),
            ('4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb',
             '3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c', '72',
             '92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00')):
        s, k, m, g = map(bytes.fromhex, (seed, pub, msg, sig))
        check(patchsig.public_key(s) == k and patchsig.sign(s, m) == g and patchsig.verify(k, m, g), '签名算法和标准测试向量一致')
        check(not patchsig.verify(k, m + b'x', g) and not patchsig.verify(k, m, g[:32] + bytes(32)), '内容或签名变了就通不过')
    check(len(patchsig.PATCH_KEYS) >= 1 and all(len(bytes.fromhex(k)) == 32 for k in patchsig.PATCH_KEYS), '工具里写着作者的公钥')

    os.environ['SVWB_HOTPATCH_ROOT'] = os.path.join(tmp, 'signed')
    mine, other = os.urandom(32), os.urandom(32)
    real, patchsig.PATCH_KEYS = patchsig.PATCH_KEYS, (patchsig.public_key(mine).hex(),)
    p, evil = os.path.join(tmp, 's.zip'), b'X = "evil"\n'
    name = 'svwb_skinswap/server.py'

    def refused(word, need, **kw):
        patch_zip(p, **kw)
        return raises(lambda: hotpatch.inspect(p, need), RuntimeError, word) and raises(lambda: hotpatch.install(p, need), RuntimeError, word)
    try:
        files = {'svwb_skinswap/__init__.py': sha(b''), name: sha(evil), 'svwb_skinswap/version.py': sha(b"VERSION = '99.0.0'\n")}
        check(refused('没有作者的签名', True, files={name: evil}, man={'files': files}), '拖进来的包：改了代码又重算了清单、没有签名，不收')
        check(refused('作者签名对不上', True, files={name: evil}, seed=mine, after={'files': files}), '签过名以后再改清单：不收')
        check(refused('作者签名对不上', True, seed=other), '别人的私钥签的：不收')
        check(refused('作者签名对不上', True, seed=mine, after={'version': '99.0.1'}), '签过名以后改版本号：不收')
        check(refused('作者签名对不上', True, after={'sign': '不是签名'}), '签名是乱写的：不收')
        check(refused('校验不对', True, files={name: evil}, seed=mine), '签名没动、只换了文件内容：不收')
        check(refused('没有作者的签名', True, seed=mine, man={'files': {}}), '签了名但没有文件清单：不收')
        check(refused('作者签名对不上', False, seed=other), '在线下载的包签名不对也不收')
        check(not os.path.exists(os.path.join(tmp, 'signed', 'current.json')), '被拒绝的包什么都没装')
        check(hotpatch.install(patch_zip(p), need_sign=False) == '99.0.0', '在线下载的包（已对过 GitHub 的 SHA-256）没有签名也能装')
        check(hotpatch.install(patch_zip(p, '99.0.2', seed=mine), need_sign=True) == '99.0.2', '作者签的包拖进来能装')
    finally:
        patchsig.PATCH_KEYS = real


def patch_tests(tmp):
    print('[热更新包：检查]')
    p = os.path.join(tmp, 'p.zip')
    root = os.path.join(tmp, 'hotpatch')
    os.environ['SVWB_HOTPATCH_ROOT'] = root
    me = hotpatch.platform()
    other = 'android' if me == 'windows' else 'windows'
    check(hotpatch.inspect(patch_zip(p, man={'platform': me}))['version'] == '99.0.0', '好的更新包通过')
    s, v = 'svwb_skinswap/server.py', 'svwb_skinswap/version.py'
    for what, kw, word in (
            ('内容被改过', {'files': {s: b'X = 2\n'}}, '校验不对'),
            ('少了文件', {'man': {'files': {s: sha(b'X = 1\n'), v: sha(b"VERSION = '99.0.0'\n"), 'svwb_skinswap/__init__.py': sha(b''),
                                       'svwb_skinswap/gone.py': '0'}}}, '缺了'),
            ('多了清单上没有的文件', {'raw': {'svwb_skinswap/extra.py': b''}}, '多了清单上没有的'),
            ('路径跳出工具目录', {'raw': {'svwb_skinswap/../../evil.py': b''}}, '不该有的路径'),
            ('路径不在工具目录里', {'raw': {'other/evil.py': b''}}, '不该有的路径'),
            ('别的平台的包', {'man': {'platform': other}}, '的更新包'),
            ('没有清单', {'no_man': True}, 'patch.json'),
            ('版本号和代码对不上', {'man': {'version': '98.0.0'}}, '对不上'),
            ('版本号里夹带路径', {'man': {'version': '../1.0'}}, '版本号不对'),
            ('没有程序代码', {'files': {s: None}}, '不完整')):
        patch_zip(p, **kw)
        check(raises(lambda: hotpatch.inspect(p), RuntimeError, word) and raises(lambda: hotpatch.install(p), RuntimeError), f'{what}：不收')
    with open(p, 'wb') as fp:
        fp.write(b'not a zip')
    check(raises(lambda: hotpatch.inspect(p), RuntimeError, 'zip'), '不是 zip：不收')
    check(not os.path.exists(os.path.join(root, 'current.json')) and not os.path.exists(os.path.join(tmp, 'evil.py')), '被拒绝的包什么都没装')

    print('[热更新包：安装和启动]')
    patch_zip(p, man={'runtime': hotpatch.shell_runtime() + 1})
    check(raises(lambda: hotpatch.install(p), hotpatch.NeedFullUpdate), '需要更新的外壳时要求下载完整安装包')
    patch_zip(p, man={'data': {'data/packed_codebooks_aoTuV_603.bin': '0' * 64}})
    check(raises(lambda: hotpatch.install(p), hotpatch.NeedFullUpdate), '数据文件和外壳自带的不一样时也是')
    check(hotpatch.install(patch_zip(p)) == '99.0.0' and hotpatch.installed_version() == '99.0.0', '装好了')

    def boot(ok, ver='99.0.0'):
        """另开一个进程模拟启动：返回 (生效的版本, 代码从哪里来的)。"""
        code = ('import sys,os;sys.path.insert(0,sys.argv[1])\n'
                'from svwb_skinswap import hotpatch as h\n'
                'v=h.activate(sys.argv[2])\n'
                'from svwb_skinswap import version\n'
                + ('h.boot_ok()\n' if ok else '')
                + 'print(v+"|"+version.VERSION)')
        env = {k: x for k, x in os.environ.items() if not k.startswith('SVWB_')}
        r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code, ROOT, root], capture_output=True, text=True, encoding='utf-8', env=env)
        return r.stdout.strip() or r.stderr[-300:]
    from svwb_skinswap.version import VERSION
    check(boot(True) == '99.0.0|99.0.0', '启动时用更新包里的代码')
    check([boot(True) for _ in range(3)] == ['99.0.0|99.0.0'] * 3, '正常启动多少次都不会被停用')
    held = subprocess.Popen([sys.executable, '-c', 'input()'], stdin=subprocess.PIPE)
    try:
        now = int(hotpatch.time.time())
        hotpatch._write_json(os.path.join(root, 'boot.json'), {'version': '99.0.0', 'tries': 2, 'runs': [[held.pid, now]] * 2})
        check(boot(True) == '99.0.0|99.0.0', '连点几下 exe：前面的还在启动，不算失败')
        hotpatch._write_json(os.path.join(root, 'boot.json'), {'version': '99.0.0', 'tries': 1, 'runs': [[held.pid, now - 9999]]})
        check(hotpatch._count_start(root, '99.0.0') == 1, '启动太久还没起来的算失败')
    finally:
        held.communicate(b'\n')
    os.remove(os.path.join(root, 'boot.json'))
    hotpatch._write_json(os.path.join(root, 'boot.json'), {'version': '99.0.0', 'tries': 1})
    check(hotpatch._count_start(root, '99.0.0') == 1, '旧版记的次数还认')
    os.remove(os.path.join(root, 'boot.json'))
    boot(False), boot(False)
    check(boot(False) == f'|{VERSION}', '连续两次没起来，第三次换回自带的代码')
    check((hotpatch.last_disabled() or {}).get('version') == '99.0.0', '记下了是哪个更新包、为什么停用')
    hotpatch.install(patch_zip(p, '0.0.1'))
    check(boot(True) == f'|{VERSION}', '比自带的旧的更新包不会用')
    keep = dict(os.environ)
    meta, mods = list(sys.meta_path), dict(sys.modules)
    try:
        os.environ.update(SVWB_PATCH_VERSION='98.0.0', SVWB_PATCH_BUILD='7', SVWB_PATCH_DIR='v98.0.0')
        check(hotpatch.activate(root) == '' and not hotpatch.active_version() and hotpatch.running_key()[0][:3] == hotpatch.parse_version(VERSION),
              '由旧进程启动时不会把旧进程的更新包版本当成自己的')
        hotpatch.install(patch_zip(p, '99.0.3'))
        os.environ.update(SVWB_PATCH_VERSION='99.0.0', SVWB_PATCH_BUILD='5', SVWB_PATCH_DIR='gone')
        check(hotpatch.activate(root, count=False) == '', '子进程不会用上刚装好、主进程还没用的更新包')
    finally:
        sys.meta_path[:] = meta
        sys.modules.update(mods)
        os.environ.clear()
        os.environ.update(keep)


def notice_tests(tmp):
    import threading
    from unittest.mock import patch
    from svwb_skinswap import server

    def start(cfg):
        b = server.Backend.__new__(server.Backend)
        b.data_dir = tmp
        b.cfg_path = os.path.join(tmp, 'notice.json')
        b.cfg = cfg
        b.lock = threading.RLock()
        b.state = lambda: {}
        b.whats_new = None
        b._init_whats_new()
        return b

    with patch.object(server, 'VERSION', '2.7.4'), patch.object(updates, 'release_notes') as fetch:
        check(start({}).whats_new, '全新安装可离线查看公告')
        b = start({})
        b.demo = False
        b._mark_first_use()
        check(b.cfg.get('guide'), '没有配置文件时出现首次使用向导')
        b.guide_done()
        with open(b.cfg_path, encoding='utf8') as fp:
            check('guide' not in json.load(fp), '走完向导后不再记录')
        b.cfg = {'game_dir': 'x'}
        b._mark_first_use()
        check('guide' not in b.cfg, '老用户升级不出现向导')
        os.remove(b.cfg_path)
        check(start({'last_version': '2.7.3'}).whats_new['from'] == '2.7.3', '升级后显示原版本')
        cfg = {'last_version': '2.7.4'}
        b = start(cfg)
        check(b.whats_new and not b.whats_new['from'], '旧版提前记下版本号也能补看公告')
        check(start(cfg.copy()).whats_new and not fetch.called, '未确认时重启仍会弹出，无需联网')
        b.ack_whats_new()
        with open(b.cfg_path, encoding='utf8') as fp:
            check(not b.whats_new and not start(json.load(fp)).whats_new, '确认后重启不再弹出')


def performance_tests(tmp):
    from unittest.mock import patch
    import bench_apply
    import release

    ref = {'全量': [1.0, 0.9, 1.1], '重复': [0.02]}
    check(not bench_apply.report({'全量': [1.0, 1.1, 9.0], '重复': [0.04]}, ref, 20), '偶发抖动不触发性能回退')
    check(bench_apply.report({'全量': [1.3, 1.4, 1.0], '重复': [0.04]}, ref, 20) == ['全量'], '持续回退定位到全量替换')
    check(raises(lambda: bench_apply.report({'不同场景': [1]}, ref, 20), ValueError, '不一致'), '拒绝比较不同场景')
    path = os.path.join(tmp, 'svwb_bench.json')
    check(release.benchmark_key({'ui': 'new'}) == release.benchmark_key({}) != release.benchmark_key({'swaps': ['x']}),
          '性能基准区分替换方案，忽略界面配置')
    with patch.object(release, 'ROOT', tmp), patch.object(release, 'record_path', return_value=os.path.join(tmp, 'release.json')), \
            patch.object(release, 'run_test', return_value=(1, '回退', 1)) as run, patch.object(release, 'ok') as mark:
        release.check_performance('game', None)
        check(not run.called, '没有本机基准时不使用其他机器的耗时')
        with open(path, 'w', encoding='utf8') as fp:
            json.dump({'samples': ref, 'empty': False}, fp)
        release.check_performance('game', None)
        check(run.call_args.args[0][-1] == path and mark.call_args.args[1] is False, '发版前自动读取本机基准，回退会阻止通过')
        with open(path, 'w', encoding='utf8') as fp:
            json.dump({'plan': 'changed'}, fp)
        with patch.object(release, 'tool_config', return_value={}):
            release.check_performance('game', None)
        check(run.call_count == 1, '自动基准与当前方案不一致时不误报回退')


if __name__ == '__main__':
    os.makedirs(TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_upd_', dir=TMP_ROOT)
    try:
        notice_tests(tmp)
        download_tests(tmp)
        check_tests()
        sign_tests(tmp)
        patch_tests(tmp)
        performance_tests(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.exit(1 if FAILS else 0)
