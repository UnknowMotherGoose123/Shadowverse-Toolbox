"""发版检查和打包，一条命令做完，有一项不过就停（2026-12-19）。

    python tools/release.py check                发版前检查：先 git add 好要发的文件再跑，大约五分钟
    python tools/release.py check --baseline baseline.json  额外对照同机同方案的替换耗时
    python tools/release.py build                打正式包：先提交再跑；只认刚检查过的那份代码
    python tools/release.py apk [文件]           核对编译好的手机安装包（签名、版本、代码），上传前跑
    python tools/release.py verify [版本] [--wait 分钟]   核对线上：推送标签以后跑

这里没有推送：推送、打标签要人确认后另外做。
check 通过后把那份代码的指纹（git 树）记在 .git/svwb_release.json，提交前后指纹不变；之后改过任何一个要发的文件，
build 都会拒绝，要重新 check。起因：以前十来个测试、完整检查、打包、核对线上全靠人按记录一步步做，容易漏；
v2.6.6 核对线上时第一次拿到的还是 2.6.5 的发布信息。

check 还会看：版本号电脑手机一致、比上一版新；没提交进去的模块被用到；不该公开的文件和个人信息；真实游戏文件没被检查动过。
不该公开的文件写在 .git/svwb_private.txt（每行一个通配符，只在本机）。游戏目录默认用工具自己的设置，可以用 --game 指定。
"""
import ast
import concurrent.futures
import fnmatch
import glob
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOW = getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
UA = 'svwb-build-check'
NO_PHONE = '[手机版暂不更新]'
bad = []


def ok(name, cond, info=''):
    print(f'[{"通过" if cond else "不通过"}] {name}' + (f'：{info}' if info and not cond else ''), flush=True)
    if not cond:
        bad.append(name)
    return bool(cond)


def stop_if_bad():
    if bad:
        raise SystemExit(f'\n停在这里：{len(bad)} 项不通过（{"、".join(bad)}）')


def git(*args, check=True, raw=False):
    r = subprocess.run(['git', '-c', 'core.quotepath=false', *args], cwd=ROOT, capture_output=True)
    if check and r.returncode:
        raise SystemExit(f'git {" ".join(args)} 失败：{r.stderr.decode("utf-8", "replace").strip()}')
    return r.stdout if raw else r.stdout.decode('utf-8', 'replace').strip()


def record_path():
    return os.path.join(git('rev-parse', '--absolute-git-dir'), 'svwb_release.json')


def version():
    with open(os.path.join(ROOT, 'svwb_skinswap', 'version.py'), encoding='utf-8') as fp:
        return re.search(r"^VERSION = '([\d.]+)'", fp.read(), re.M).group(1)


def ver_key(v):
    return tuple(int(x) for x in v.lstrip('v').split('.'))


def tags():
    """已有的正式版标签，从旧到新。"""
    return sorted((t for t in git('tag', '-l', 'v*').split() if re.fullmatch(r'v\d+(\.\d+)+', t)), key=ver_key)


def sha256(b):
    return hashlib.sha256(b).hexdigest()


# ==================================================================== check
def check_versions():
    v = version()
    with open(os.path.join(ROOT, 'android', 'app', 'build.gradle.kts'), encoding='utf-8') as fp:
        g = fp.read()
    name, code = re.search(r'versionName = "([\d.]+)"', g).group(1), int(re.search(r'versionCode = (\d+)', g).group(1))
    ok(f'版本号电脑和手机一致（{v}）', name == v, f'手机是 {name}')
    old = [t for t in tags() if git('rev-parse', t + '^{tree}') != git('write-tree')]
    if old:
        last = old[-1]
        ok(f'版本号比上一版 {last} 新', ver_key(v) > ver_key(last), f'现在是 {v}，改 svwb_skinswap/version.py')
        prev = re.search(r'versionCode = (\d+)', git('show', last + ':android/app/build.gradle.kts'))
        ok(f'手机版的 versionCode 加过（{code}）', not prev or code > int(prev.group(1)), f'上一版就是 {prev and prev.group(1)}')


def private_patterns():
    """本机清单里不该公开的文件（通配符）。"""
    try:
        with open(os.path.join(os.path.dirname(record_path()), 'svwb_private.txt'), encoding='utf-8') as fp:
            return [x.strip() for x in fp if x.strip() and not x.startswith('#')]
    except OSError:
        return []


def tool_config():
    try:
        with open(os.path.join(os.environ.get('LOCALAPPDATA', ''), 'SVWBSkinSwap', 'config.json'), encoding='utf-8') as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return {}


def check_runtime_files():
    """构建也会从工作区收集文件，不能只检查已跟踪文件的差异。"""
    patterns = private_patterns()
    candidates = git('ls-files', '--others', '--exclude-standard', '-z', '--',
                     'svwb_skinswap/*.py', 'svwb_skinswap/web/*.js', 'svwb_skinswap/web/*.html',
                     'svwb_skinswap/web/*.css', 'svwb_dl/*.py', 'android/app/src/main/*.py',
                     'android/app/src/main/*.kt', 'android/app/src/main/*.aidl')
    missing = [f for f in candidates.split('\0') if f and not any(
        fnmatch.fnmatch(f, pat) or f.startswith(pat.rstrip('/') + '/') for pat in patterns)]
    return ok('运行时源码没有漏加', not missing, '请核对未跟踪的文件：' + '、'.join(missing[:10]))


def check_files():
    files = git('ls-files', '-z').split('\0')
    pats = private_patterns() + ['*.jks', '*.keystore', '*signing.properties']
    hit = [f for f in files if any(fnmatch.fnmatch(f, p) for p in pats)]
    ok('没有不该公开的文件', not hit, '、'.join(hit[:5]))
    base = tags()
    diff = git('diff', '--cached', '-U0', base[-1] if base else git('hash-object', '-t', 'tree', '/dev/null'))
    words = [git('config', 'user.email', check=False), os.path.join('Users', os.path.basename(os.path.expanduser('~')))]
    words = {w for x in words if len(x) > 6 for w in (x, x.replace('\\', '/'), x.replace('\\', '\\\\'))}
    leak = [ln[:100] for ln in diff.split('\n') if ln.startswith('+') and (any(w in ln for w in words) or re.search(r'-----BEGIN [A-Z ]*PRIVATE KEY', ln))]
    ok('新增的内容里没有邮箱、用户目录、私钥', not leak, ' | '.join(leak[:3]))


def check_export():
    """从暂存的内容导出一份干净副本，看模块齐不齐、能不能导入（漏了 git add 的新文件在工作区里看不出来）。"""
    tmp = tempfile.mkdtemp(prefix='svwb_rel_')
    try:
        src = os.path.join(tmp, 'src')
        git('checkout-index', '-a', f'--prefix={src}/')
        pkg = os.path.join(src, 'svwb_skinswap')
        # 2026-12-21 拆出 classic/、hotfix/ 子包后：递归查，按导入的层级（. 或 ..）找目标文件，子包和子包里的模块也导入
        miss = set()
        mods = ['svwb_dl.' + os.path.basename(f)[:-3]
                for f in glob.glob(os.path.join(src, 'svwb_dl', '*.py')) if not os.path.basename(f).startswith('__')]
        for f in sorted(glob.glob(os.path.join(pkg, '**', '*.py'), recursive=True)):
            rel = os.path.relpath(f, pkg).replace(os.sep, '/')
            parts = rel[:-3].split('/')
            mods.append('.'.join(['svwb_skinswap'] + (parts[:-1] if parts[-1] == '__init__' else parts)))
            with open(f, encoding='utf-8') as fp:
                tree = ast.parse(fp.read())
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and n.level >= 1:
                    d = os.path.dirname(f)
                    for _ in range(n.level - 1):
                        d = os.path.dirname(d)
                    for m in ([n.module.split('.')[0]] if n.module else [a.name for a in n.names]):
                        if m != '_build' and not (os.path.isfile(os.path.join(d, m + '.py'))
                                                  or os.path.isfile(os.path.join(d, m, '__init__.py'))):
                            miss.add(f'{rel} 用到 {m}')
        ok('用到的模块都加进来了', not miss, '、'.join(sorted(miss)))
        mods = [m for m in mods if not m.endswith('.__main__')]
        r = subprocess.run([sys.executable, '-c', 'import importlib,sys\nfor m in sys.argv[1:]: importlib.import_module(m)', *mods],
                           cwd=src, capture_output=True, timeout=180, env=dict(os.environ, PYTHONIOENCODING='utf-8'))
        ok(f'干净副本里 {len(mods)} 个模块都能导入', r.returncode == 0, r.stderr.decode('utf-8', 'replace').strip()[-300:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_js():
    node = shutil.which('node')
    if not ok('有 node（查网页脚本语法用）', node):
        return
    web = os.path.join(ROOT, 'svwb_skinswap', 'web')
    for f in sorted(glob.glob(os.path.join(web, '*.js')) + glob.glob(os.path.join(web, '*.html'))):
        with open(f, encoding='utf-8') as fp:
            t = fp.read()
        for k, code in enumerate([t] if f.endswith('.js') else re.findall(r'<script>(.*?)</script>', t, re.S)):
            r = subprocess.run([node, '--check', '-'], input=code.encode('utf-8'), capture_output=True)
            ok(f'网页脚本语法 {os.path.basename(f)}' + (f' 第 {k + 1} 段' if k else ''), r.returncode == 0,
               r.stderr.decode('utf-8', 'replace').strip()[:300])


def real_files(datas):
    """真实的游戏代码、资源索引和工具状态 {路径: (大小, 修改时间, 内容)}：检查前后各拍一次，一个都不能变。"""
    fs = []
    for d in datas:
        fs += glob.glob(os.path.join(d, 'StreamingAssets', 'Hotfix', '**', '*'), recursive=True)
        fs += glob.glob(os.path.join(d, 'Persistent', 'meta*'))
    fs += glob.glob(os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow', 'netease', '*', 'Hotfix', '**', '*'), recursive=True)
    fs += glob.glob(os.path.join(os.environ.get('LOCALAPPDATA', ''), 'SVWBSkinSwap', 'state_*'))
    out = {}
    for f in fs:
        if os.path.isfile(f):
            st, h = os.stat(f), ''
            if 'meta' not in os.path.basename(f) and st.st_size < 64 << 20:      # 资源索引不打开，只看大小和时间
                with open(f, 'rb') as fp:
                    h = sha256(fp.read())
            out[f] = (st.st_size, st.st_mtime_ns, h)
    return out


def run_test(cmd, timeout):
    t = time.time()
    try:
        r = subprocess.run([sys.executable, *cmd], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
                           creationflags=LOW, env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1'))
        return r.returncode, r.stdout.decode('utf-8', 'replace'), time.time() - t
    except subprocess.TimeoutExpired as ex:
        return -1, (ex.stdout or b'').decode('utf-8', 'replace') + '\n超时', time.time() - t


def tail(text, n=6):
    return '\n      ' + '\n      '.join(text.strip().splitlines()[-n:])


def benchmark_key(config):
    """本机基准只记录方案摘要，换主题、看过公告等不影响工作量。"""
    ignore = {'ui', 'last_version', 'whats_new_seen', 'thumb_flags', 'auto_rescan', 'diag_battle', 'tracker', 'guide', 'schema', 'schema_by'}
    plan = {k: v for k, v in config.items() if k not in ignore}
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def check_performance(game, baseline):
    """只在准备过本机基准的环境执行，避免拿不同电脑的耗时比较。"""
    if not baseline:
        baseline = os.path.join(os.path.dirname(record_path()), 'svwb_bench.json')
        if not os.path.isfile(baseline):
            baseline = os.path.join(ROOT, 'build', 'svwb_bench.json')
        if not os.path.isfile(baseline):
            print('未配置本机性能基准，跳过耗时对比。')
            return
        with open(baseline, encoding='utf8') as f:
            key = json.load(f).get('plan')
        if key and key != benchmark_key(tool_config()):
            print('当前替换方案与本机基准不同，跳过耗时比较。请为新方案重新测量基准。')
            return
    path = os.path.abspath(baseline)
    if not os.path.isfile(path):
        ok('指定的性能基准存在', False, path)
        return
    print('性能回归检查，独立测量三轮……', flush=True)
    code, text, sec = run_test(['tools/bench_apply.py', game, '--rounds', '3', '--baseline', path], 2400)
    ok(f'替换耗时未明显回退（检查用时 {sec:.0f} 秒）', code == 0, tail(text, 12))


def cmd_check(opt):
    check_runtime_files()
    stop_if_bad()
    sys.path.insert(0, ROOT)
    from svwb_skinswap import core
    t0 = time.time()
    ok('要发的改动都已经 git add', not git('diff', '--name-only'), git('diff', '--name-only').replace('\n', '、'))
    tree = git('write-tree')
    check_versions()
    check_files()
    check_export()
    check_js()
    cfg = tool_config()
    game = opt.get('--game') or cfg.get('game_dir') or ''
    datas = glob.glob(os.path.join(game, '*_Data')) if game else []
    view = next((p for d in datas for p in glob.glob(os.path.join(d, 'StreamingAssets', 'Hotfix', 'Release', 'View.bytes'))), '')
    ok('找得到国服的游戏目录', view, f'{game or "没设置"}（用 --game 指定）')
    ok('游戏没有在运行', not core.game_running(), str(core.game_running()))
    stop_if_bad()

    before = real_files(datas)
    need = {'test_tracker_patch.py': view, 'test_frame_patch.py': view, 'test_pet_patch.py': os.path.join(os.path.dirname(view), 'Presentation.bytes')}
    tests = [[f'tools/{os.path.basename(f)}'] + [need[k] for k in (os.path.basename(f),) if k in need]
             for f in sorted(glob.glob(os.path.join(ROOT, 'tools', 'test_*.py')))]
    pats = private_patterns()                            # 没有公开的模块，自测也不公开
    tests = [t for t in tests if not any(fnmatch.fnmatch(t[0], p) for p in pats)]
    dll = os.path.join((cfg.get('game_dirs') or {}).get('intl') or '', 'GameAssembly.dll')
    if os.path.isfile(dll):
        tests = [t + [dll] if t[0] == 'tools/test_intl_patch.py' else t for t in tests]
    else:
        tests = [t for t in tests if t[0] != 'tools/test_intl_patch.py']
        print('没有国际服的游戏目录，国际服闪卡补丁没有检查')
    tracked = set(git('ls-files', 'tools').split('\n'))
    ok('测试文件都在要发的代码里', all(t[0] in tracked for t in tests), '、'.join(t[0] for t in tests if t[0] not in tracked))
    print(f'\n{len(tests)} 份自测，同时跑 4 份……', flush=True)
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        jobs = {ex.submit(run_test, t, 300): t for t in tests}
        for j in concurrent.futures.as_completed(jobs):
            code, text, sec = j.result()
            ok(f'{os.path.basename(jobs[j][0])}（{sec:.0f} 秒）', code == 0, f'退出码 {code}{tail(text)}')
    stop_if_bad()
    print('\n完整替换检查（只在内存里写），三四分钟……', flush=True)
    code, text, sec = run_test(['tools/check_apply.py', game], 1200)
    a, b = re.search(r'检查了 (\d+) 个资源包：0 个有问题', text), re.search(r'增量等价检查：(\d+) 项，0 项有问题', text)
    ok(f'完整替换检查（{a and a.group(1)} 个资源包、增量 {b and b.group(1)} 项，{sec:.0f} 秒）',
       code == 0 and a and int(a.group(1)) > 0 and b and int(b.group(1)) > 0, f'退出码 {code}{tail(text, 12)}')
    if code == 0:
        check_performance(game, opt.get('--baseline'))
    after = real_files(datas)
    ok(f'真实的游戏文件和工具状态没被动过（{len(before)} 个）', before == after,
       '、'.join(k for k in {**before, **after} if before.get(k) != after.get(k)))
    ok('检查期间代码没改过', git('write-tree') == tree and not git('diff', '--name-only'))
    stop_if_bad()
    with open(record_path(), 'w', encoding='utf-8') as fp:
        json.dump({'tree': tree, 'version': version(), 'time': time.strftime('%Y-%m-%d %H:%M:%S')}, fp)
    print(f'\n全部通过，用时 {(time.time() - t0) / 60:.1f} 分钟。v{version()} 的这份代码（{tree[:10]}）可以提交、打包了。')


# ==================================================================== build
def cmd_build(opt):
    check_runtime_files()
    stop_if_bad()
    v = version()
    ok('工作区没有没提交的改动', not git('diff', 'HEAD', '--name-only'), git('diff', 'HEAD', '--name-only').replace('\n', '、'))
    tree = git('rev-parse', 'HEAD^{tree}')
    try:
        with open(record_path(), encoding='utf-8') as fp:
            rec = json.load(fp)
    except (OSError, ValueError):
        rec = {}
    ok('这份代码通过了 check', rec.get('tree') == tree,
       f'通过检查的是 {rec.get("tree", "（没有记录）")[:10]}（{rec.get("time", "")}），现在是 {tree[:10]}，要重新跑 check')
    msg = git('log', '-1', '--format=%B')
    ok(f'提交说明以 v{v} 开头、写了更新内容', msg.startswith(f'v{v}') and len(msg.split('\n')) > 3, msg.split('\n')[0][:80])
    stop_if_bad()
    phone = NO_PHONE not in msg
    tmp = tempfile.mkdtemp(prefix='svwb_rel_')
    try:
        src, st = os.path.join(tmp, 'src'), os.path.join(tmp, 'selftest')
        git('checkout-index', '-a', f'--prefix={src}/')
        env = dict(os.environ, SVWB_BUILD=git('log', '-1', '--format=%ct'), PYTHONIOENCODING='utf-8')
        for name, cmd in [('电脑更新包', ['tools/build_patch.py', 'dist', '--require-sign'])] + (
                [('手机更新包', ['tools/build_patch.py', 'dist', '--android', '--require-sign'])] if phone else []) + [('exe', ['tools/build_exe.py'])]:
            t = time.time()
            r = subprocess.run([sys.executable, *cmd], cwd=src, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=LOW)
            ok(f'打{name}（{time.time() - t:.0f} 秒）', r.returncode == 0, tail(r.stdout.decode('utf-8', 'replace'), 10))
            stop_if_bad()
        dist = os.path.join(src, 'dist')
        exe = os.path.join(dist, 'Shadowverse-Toolbox.exe')
        r = subprocess.run([sys.executable, 'tools/check_exe.py', exe], cwd=src, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        ok('exe 启动检查', r.returncode == 0, tail(r.stdout.decode('utf-8', 'replace'), 10))
        stop_if_bad()
        os.makedirs(os.path.join(st, 'data'))
        shutil.copy2(exe, st)
        subprocess.run([os.path.join(st, 'Shadowverse-Toolbox.exe'), '--selftest'], cwd=st, timeout=600)
        res = glob.glob(os.path.join(st, '**', 'selftest.txt'), recursive=True)
        lines = []
        if res:
            with open(res[0], encoding='utf-8') as fp:
                lines = fp.read().splitlines()
        ok('exe 自检', lines and f'v{v} ' in lines[0] and lines[-1].strip() == 'OK', '\n'.join(lines[-5:]) or '没有自检结果')
        stop_if_bad()
        packs = [f for f in os.listdir(dist) if '-patch-' in f and f.endswith('.zip')]
        ok('更新包齐全', len(packs) == 1 + phone and all(f'-v{v}-' in f for f in packs), '、'.join(packs))
        stop_if_bad()
        if '--no-install' in opt:
            print('只试打包，没有放进仓库文件夹')
            return
        for f in packs:
            shutil.copy2(os.path.join(dist, f), os.path.join(ROOT, f))
            print('更新包：', f)
        dst = os.path.join(ROOT, 'Shadowverse-Toolbox.exe')
        try:
            shutil.copy2(exe, dst)
        except PermissionError:                        # 工具正开着：运行中的 exe 可以改名，不能覆盖
            old = f'Shadowverse-Toolbox.old-{time.strftime("%m%d%H%M%S")}.exe'
            os.replace(dst, os.path.join(ROOT, old))
            shutil.copy2(exe, dst)
            print('旧 exe 正开着，改名成', old, '；重开工具就是新版')
        print(f'exe： {os.path.getsize(dst)} 字节\n\n打包完成。还没有推送；确认后推送 main 和标签 v{v}，再跑 verify。')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ==================================================================== 手机安装包
APK_CERT = '31f96dae09f6e6d84b7a3c7ed229b5bbfec52b72ecfa50f85b2281d35fa8b766'      # 作者签名证书的 SHA-256。换了证书，用户就不能覆盖安装


def apk_cert(raw):
    """APK 签名块（v2/v3）里第一张证书的 SHA-256，没有返回空字符串。只认证书，完整性由附件校验值和逐文件比对保证。"""
    u32 = lambda b, i: int.from_bytes(b[i:i + 4], 'little')                                               # noqa: E731
    part = lambda b, i=0: b[i + 4:i + 4 + u32(b, i)]                                                      # noqa: E731
    end = raw.rfind(b'PK\x05\x06')
    cd = u32(raw, end + 16) if end >= 0 else 0
    if raw[cd - 16:cd] != b'APK Sig Block 42':
        return ''
    size = int.from_bytes(raw[cd - 24:cd - 16], 'little')
    i, stop = cd - size, cd - 24
    while i < stop:
        n = int.from_bytes(raw[i:i + 8], 'little')
        if n < 4:
            return ''
        if u32(raw, i + 8) in (0x7109871a, 0xf05368c0):
            signed = part(part(part(raw[i + 12:i + 8 + n])))
            return sha256(part(part(signed, 4 + u32(signed, 0))))
        i += 8 + n
    return ''


def check_apk(raw, ref, v):
    """手机安装包：作者签名、版本号，里面的工具代码和这次提交逐文件一致。"""
    ok('手机安装包：作者签名', apk_cert(raw) == APK_CERT, apk_cert(raw) or '没有签名')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        app = zipfile.ZipFile(io.BytesIO(z.read('assets/chaquopy/app.imy')))
    lf = lambda b: b.replace(b'\r\n', b'\n')                                                              # noqa: E731
    inside = {n for n in app.namelist() if n.startswith('svwb_skinswap/') and n.endswith('.py') and not n.endswith('/_build.py')}
    want = {n for n in git('ls-tree', '-r', '--name-only', ref, 'svwb_skinswap').split('\n') if n.endswith('.py')}
    diff = sorted(inside ^ want) + [n for n in sorted(inside & want) if lf(app.read(n)) != lf(git('show', f'{ref}:{n}', raw=True))]
    ok(f'手机安装包：{len(inside)} 个代码文件和提交一致', inside and not diff, '、'.join(diff[:6]))
    ver = app.read('svwb_skinswap/version.py').decode() if 'svwb_skinswap/version.py' in inside else ''
    ok(f'手机安装包：版本是 {v}', re.search(rf"^VERSION = ['\"]{re.escape(v)}['\"]", ver, re.M))


def cmd_apk(opt):
    """上传前核对本机编译好的安装包。默认取 Shadowverse-Toolbox-v<版本>.apk，和当前提交比。"""
    v = version()
    path = (opt.get('args') or [os.path.join(ROOT, f'Shadowverse-Toolbox-v{v}.apk')])[0]
    ok('找到安装包', os.path.isfile(path), path)
    stop_if_bad()
    with open(path, 'rb') as fp:
        check_apk(fp.read(), 'HEAD', v)
    stop_if_bad()
    print('安装包核对通过。')


# ==================================================================== verify
def fetch(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=timeout).read()


def cmd_verify(opt):
    v = (opt.get('args') or [version()])[0].lstrip('v')
    tag = 'v' + v
    repo = re.search(r'github\.com[/:]([^/]+/[^/]+?)(?:\.git)?$', git('remote', 'get-url', 'origin'))
    ok('远端 origin 在 GitHub 上', repo, git('remote', 'get-url', 'origin'))
    stop_if_bad()
    api = f'https://api.github.com/repos/{repo.group(1)}'
    commit = git('rev-parse', tag + '^{commit}', check=False)
    ok(f'本机有标签 {tag}', re.fullmatch(r'[0-9a-f]{40}', commit))
    stop_if_bad()
    remote = dict(reversed(x.split('\t')) for x in git('ls-remote', 'origin').split('\n') if '\t' in x)
    ok('线上的标签就是这个提交', (remote.get(f'refs/tags/{tag}^{{}}') or remote.get(f'refs/tags/{tag}')) == commit,
       remote.get(f'refs/tags/{tag}', '线上没有这个标签，还没推送'))
    stop_if_bad()
    end = time.time() + 60 * float(opt.get('--wait') or 0)
    while True:                                         # 只认这个标签、这个提交的那次打包
        runs = [r for r in json.loads(fetch(f'{api}/actions/runs?per_page=30&head_sha={commit}'))['workflow_runs'] if r['head_branch'] == tag]
        if runs and runs[0]['status'] == 'completed' or time.time() > end:
            break
        print('线上还在打包，等 30 秒……', flush=True)
        time.sleep(30)
    ok('线上自动打包成功', runs and runs[0]['conclusion'] == 'success',
       f'{runs[0]["status"]} {runs[0]["conclusion"]}，可以加 --wait 10 等它' if runs else '没找到这次打包')
    stop_if_bad()
    d = json.loads(fetch(f'{api}/releases/tags/{tag}'))             # 按标签取，别用 latest：刚发布时可能还是上一版
    ok(f'发布页是 {tag}，不是草稿', d['tag_name'] == tag and not d['draft'] and not d['prerelease'])
    msg = git('log', '-1', '--format=%B', tag)
    assets = {a['name']: a for a in d['assets']}
    rt = re.search(r'^SHELL_RUNTIME = (\d+)', git('show', f'{tag}:svwb_skinswap/hotpatch.py'), re.M).group(1)
    exe, xs = f'Shadowverse-Toolbox-{tag}.exe', 'Shadowverse-Toolbox-xstyles.zip'
    packs = {f'Shadowverse-Toolbox-{tag}-patch-r{rt}.zip': 'windows'}
    if NO_PHONE not in msg:
        packs[f'Shadowverse-Toolbox-{tag}-patch-r{rt}-android.zip'] = 'android'
    apk = f'Shadowverse-Toolbox-{tag}.apk'                          # 手机安装包在本机签名，发布后手动传上去，每版都要有
    ok('附件齐全，没有别的', set(assets) == {exe, xs, apk, *packs}, '、'.join(sorted(assets)) or '没有附件')
    stop_if_bad()
    digest = lambda n: (assets[n].get('digest') or '').replace('sha256:', '').lower()                   # noqa: E731
    body = d['body'].replace('\r\n', '\n')
    ok('更新说明和提交说明一致，没有署名行', msg.split('\n')[0] in body and 'co-authored-by' not in body.lower(), body[:60])
    ok('更新说明里的 exe 校验值和附件一致', digest(exe) and digest(exe) in body.lower())
    ok('联动风格数据包没变', digest(xs) == sha256(git('show', f'{tag}:svwb_skinswap/data/xstyles.zip', raw=True)))
    raw = fetch(assets[apk]['browser_download_url'], 300)
    ok('手机安装包：校验值', sha256(raw) == digest(apk))
    check_apk(raw, tag, v)
    lf = lambda b: b.replace(b'\r\n', b'\n')                                                              # noqa: E731
    sys.path.insert(0, ROOT)
    from svwb_skinswap import patchsig, updates
    names = {f: b for b, f in (x.split()[2:4] for x in git('ls-tree', '-r', tag, 'svwb_skinswap').split('\n') if len(x.split()) == 4)}
    for n, plat in packs.items():
        raw = fetch(assets[n]['browser_download_url'], 180)
        z = zipfile.ZipFile(io.BytesIO(raw))
        meta = json.loads(z.read(next(x for x in z.namelist() if x.endswith('patch.json'))))
        inside = {x[x.index('svwb_skinswap/'):]: x for x in z.namelist() if 'svwb_skinswap/' in x and not x.endswith(('/', '_build.py'))}
        diff = [f for f, x in inside.items() if f not in names or lf(z.read(x)) != lf(git('cat-file', 'blob', names[f], raw=True))]
        miss = [f for f in names if f.endswith('.py') and f not in inside]
        ok(f'{n}：作者签名', patchsig.check_manifest(meta) == 'ok')
        ok(f'{n}：平台、版本、校验值', sha256(raw) == digest(n) and meta['platform'] == plat and meta['version'] == v)
        ok(f'{n}：{len(inside)} 个文件和提交一致', inside and not diff and not miss, '、'.join((diff + miss)[:6]))
    older = [t for t in tags() if ver_key(t) < ver_key(tag)]
    if older and tag == tags()[-1]:
        for plat in set(packs.values()):
            r = updates.check(older[-1][1:], UA, platform=plat)
            ok(f'{"手机" if plat == "android" else "电脑"}版：发布说明写了要不要重新下载安装包', r.get('installer'))
            ok(f'{older[-1]} 的{"手机" if plat == "android" else "电脑"}版能收到更新', r['newer'] and r['latest'] == v, str(r.get('latest')))
    stop_if_bad()
    print(f'\n线上 {tag} 全部核对通过。')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    argv, opt = sys.argv[2:], {'args': []}
    while argv:
        a = argv.pop(0)
        if a in ('--game', '--wait', '--baseline') and argv:
            opt[a] = argv.pop(0)
        elif a == '--no-install':
            opt[a] = True
        elif a.startswith('--'):
            raise SystemExit(f'不认识的参数 {a}\n\n{__doc__}')
        else:
            opt['args'].append(a)
    cmd = {'check': cmd_check, 'build': cmd_build, 'apk': cmd_apk, 'verify': cmd_verify}.get(sys.argv[1] if len(sys.argv) > 1 else '')
    if not cmd:
        raise SystemExit(__doc__)
    cmd(opt)


if __name__ == '__main__':
    main()
