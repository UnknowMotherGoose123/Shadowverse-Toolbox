# -*- coding: utf-8 -*-
"""打包与对外接口自检（2026-12-21 拆分大文件时加）：python tools/test_package.py [--snapshot]

查四件事，都是拆分 core.py / classic.py / server.py / hotfix.py 时最容易出的错：
  1. svwb_skinswap 里每个模块都能导入（不需要游戏目录）
  2. 更新包（build_patch）、exe 源码指纹（build_exe）、手机 App（build.gradle.kts）都收全了所有 .py，包括子包里的
     ——热更新包原来只收顶层 .py，拆成子包后会漏，装了更新包就打不开
  3. 对外接口一个不少：旧版 exe / APK 装上更新包后，别的模块、测试、工具脚本都按原来的名字取
     （core.SkinSwapper 的方法、classic.ALGO_VER、server.main……）。tools/api_snapshot.json 是拆分前记下的名字，
     拆成子包后要在包的 __init__.py 里原样导出
  4. 从 server / core 启动时 memuse 在 numpy 之前导入（不然 OpenBLAS 线程数限制不生效）
  5. 手机外壳（svapp.py，旧版 APK 里也是这样）会改写 server.game_running、server.detect_game_dirs、core.MIRROR、
     core.game_running：拆出去的模块里按名字用到它们的地方，必须照样看到改写（server_hooks 转接）

--snapshot：按当前代码重新生成 api_snapshot.json（只在确实要增删对外名字时用，并在提交说明里写清楚）。
"""
import ast
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, 'svwb_skinswap')
SNAP = os.path.join(ROOT, 'tools', 'api_snapshot.json')
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

# 记快照的模块和类（拆分对象 + 和它们共用补丁底层的两个）
SNAP_MODULES = ['core', 'classic', 'server', 'hotfix', 'fps', 'parkpatch']
SNAP_CLASSES = {'core': ['SkinSwapper'], 'server': ['Backend', 'Handler']}
# 不随工具发布的本机文件（不进仓库），导入检查和打包清单都跳过
PRIVATE = {'voicemaker_app.py', 'voicemod.py'}


def tracked_py():
    """仓库里 svwb_skinswap 下的 .py（相对包目录）；没有 git 时退回扫目录。"""
    try:
        out = subprocess.check_output(['git', 'ls-files', '-z', '--', 'svwb_skinswap'], cwd=ROOT,
                                      stderr=subprocess.DEVNULL).decode('utf-8')
        names = [x[len('svwb_skinswap/'):] for x in out.split('\0') if x.endswith('.py')]
    except Exception:
        names = []
        for dp, dn, fn in os.walk(PKG):
            dn[:] = [d for d in dn if d != '__pycache__']
            names += [os.path.relpath(os.path.join(dp, f), PKG).replace(os.sep, '/') for f in fn if f.endswith('.py')]
    return sorted(n for n in names if n.rsplit('/', 1)[-1] not in PRIVATE and os.path.isfile(os.path.join(PKG, n)))


def module_of(rel):
    parts = rel[:-3].split('/')
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(['svwb_skinswap'] + parts)


def source_of(mod):
    """模块的源码文件：单个文件或子包（拆分后）的所有文件。"""
    one = os.path.join(PKG, mod + '.py')
    if os.path.isfile(one):
        return [one]
    d = os.path.join(PKG, mod)
    return sorted(os.path.join(dp, f) for dp, dn, fn in os.walk(d) for f in fn if f.endswith('.py'))


def defined_names(tree):
    """模块顶层定义的名字：def、class、赋值，以及从包内导入的名字（别的模块会按 core.X 用）。"""
    out = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.Assign):
            out |= {x.id for t in n.targets for x in ast.walk(t) if isinstance(x, ast.Name)}
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            out.add(n.target.id)
        elif isinstance(n, ast.ImportFrom) and n.level >= 1:
            out |= {a.asname or a.name for a in n.names if a.name != '*'}
    return out


def class_names(tree, cls):
    for n in tree.body:
        if isinstance(n, ast.ClassDef) and n.name == cls:
            out = set()
            for m in n.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.add(m.name)
                elif isinstance(m, ast.Assign):
                    out |= {x.id for t in m.targets for x in ast.walk(t) if isinstance(x, ast.Name)}
                elif isinstance(m, ast.AnnAssign) and isinstance(m.target, ast.Name):
                    out.add(m.target.id)
            return out
    return None


def make_snapshot():
    snap = {'modules': {}, 'classes': {}}
    for mod in SNAP_MODULES:
        names = set()
        for p in source_of(mod):
            with open(p, encoding='utf-8') as fp:
                tree = ast.parse(fp.read())
            names |= defined_names(tree)
            for cls in SNAP_CLASSES.get(mod, []):
                got = class_names(tree, cls)
                if got is not None:
                    snap['classes'].setdefault(f'{mod}.{cls}', set()).update(got)
        snap['modules'][mod] = sorted(names)
    snap['classes'] = {k: sorted(v) for k, v in snap['classes'].items()}
    return snap


IMPORT_ORDER = r'''
import sys, importlib
seen = []
class Rec:
    def find_spec(self, name, path=None, target=None):
        if name in ('numpy', 'svwb_skinswap.memuse') and name not in seen:
            seen.append(name)
        return None
sys.meta_path.insert(0, Rec())
importlib.import_module(sys.argv[1])
print(','.join(seen))
'''


def main():
    if '--snapshot' in sys.argv[1:]:
        snap = make_snapshot()
        with open(SNAP, 'w', encoding='utf-8', newline='\n') as fp:
            json.dump(snap, fp, ensure_ascii=False, indent=1)
            fp.write('\n')
        n = sum(len(v) for v in snap['modules'].values()) + sum(len(v) for v in snap['classes'].values())
        print(f'已写 {SNAP}（{n} 个名字）')
        return 0

    bad = 0

    def check(name, ok, extra=''):
        nonlocal bad
        bad += not ok
        print('✓' if ok else '✗', name, extra)

    files = tracked_py()

    # 1. 每个模块都能导入
    import importlib
    fails = []
    for rel in files:
        if rel in ('__main__.py',):
            continue
        try:
            importlib.import_module(module_of(rel))
        except Exception as ex:
            fails.append(f'{rel}: {ex!r}'[:200])
    check(f'{len(files)} 个模块都能导入', not fails, '；'.join(fails[:5]))

    # 2. 打包清单收全了所有 .py
    import build_patch
    import build_exe
    in_patch = set(build_patch.collect())
    miss = [f for f in files if f not in in_patch and f not in build_patch.SKIP_FILES]
    check('更新包收全了所有 .py（含子包）', not miss, ' '.join(miss[:8]))
    in_fp = set(build_exe.src_files())
    miss = [f for f in files if f not in in_fp and f != '_build.py']
    check('exe 源码指纹算上了所有 .py（含子包）', not miss, ' '.join(miss[:8]))
    with open(os.path.join(ROOT, 'android', 'app', 'build.gradle.kts'), encoding='utf-8') as fp:
        gradle = fp.read()
    check('手机 App 打包递归收 .py', 'include("**/*.py")' in gradle)
    web = sorted(os.path.relpath(os.path.join(dp, f), PKG).replace(os.sep, '/')
                 for dp, dn, fn in os.walk(os.path.join(PKG, 'web')) for f in fn)
    check('更新包带上了 web/ 下所有文件', all(f in in_patch for f in web), ' '.join(f for f in web if f not in in_patch)[:200])
    import re as _re
    with open(os.path.join(PKG, 'web', 'index.html'), encoding='utf-8') as fp:
        page = fp.read()
    refs = _re.findall(r'<(?:script|link)\b[^>]*?\b(?:src|href)="([^"?#:]+\.(?:js|css))"', page)
    miss = [r for r in refs if not os.path.isfile(os.path.join(PKG, 'web', r))]
    check(f'index.html 引用的 {len(refs)} 个脚本和样式都在', refs and not miss, ' '.join(miss))

    # 3. 对外接口一个不少
    with open(SNAP, encoding='utf-8') as fp:
        snap = json.load(fp)
    lost = []
    for mod, names in snap['modules'].items():
        m = importlib.import_module(f'svwb_skinswap.{mod}')
        lost += [f'{mod}.{n}' for n in names if not hasattr(m, n)]
    for key, names in snap['classes'].items():
        mod, cls = key.split('.')
        c = getattr(importlib.import_module(f'svwb_skinswap.{mod}'), cls)
        lost += [f'{key}.{n}' for n in names if not hasattr(c, n)]
    total = sum(len(v) for v in snap['modules'].values()) + sum(len(v) for v in snap['classes'].values())
    check(f'对外接口 {total} 个名字都还在', not lost, ' '.join(lost[:10]) + (f' …共 {len(lost)} 个' if len(lost) > 10 else ''))

    # 4. memuse 先于 numpy（干净的子进程里看导入顺序）
    for entry in ('svwb_skinswap.server', 'svwb_skinswap.core'):
        r = subprocess.run([sys.executable, '-c', IMPORT_ORDER, entry], cwd=ROOT, capture_output=True,
                           text=True, encoding='utf-8', errors='replace')
        order = (r.stdout.strip().splitlines() or [''])[-1]
        check(f'从 {entry.split(".")[-1]} 启动时 memuse 先于 numpy', order.startswith('svwb_skinswap.memuse'),
              order or (r.stderr.strip().splitlines() or ['?'])[-1][:160])

    # 5. 外壳改写的名字：拆出去的模块里按全局名字用到的，要么在原模块里，要么是 server_hooks 的转接
    import dis
    import types as _types
    hooked = {'server': ('game_running', 'detect_game_dirs'), 'core': ('MIRROR', 'game_running')}
    wrong = []
    for key, mod in list(sys.modules.items()):
        fam = next((f for f in hooked if key == f'svwb_skinswap.{f}' or key.startswith(f'svwb_skinswap.{f}_')), None)
        if not fam or key.endswith('_hooks') or not mod:
            continue
        codes = []
        for obj in list(vars(mod).values()):
            if isinstance(obj, _types.FunctionType) and obj.__module__ == key:
                codes.append((obj.__qualname__, obj.__code__, obj.__globals__))
            elif isinstance(obj, type) and obj.__module__ == key:
                for v in vars(obj).values():
                    f = getattr(v, '__func__', v)
                    if isinstance(v, property):
                        f = v.fget
                    if isinstance(f, _types.FunctionType):
                        codes.append((f.__qualname__, f.__code__, f.__globals__))
        for qn, co, g in codes:
            stack = [co]
            while stack:
                c = stack.pop()
                stack += [k for k in c.co_consts if isinstance(k, _types.CodeType)]
                for ins in dis.get_instructions(c):
                    if ins.opname in ('LOAD_GLOBAL', 'LOAD_NAME') and ins.argval in hooked[fam]:
                        if key == f'svwb_skinswap.{fam}':
                            continue                     # 就在被改写的模块里：直接看得到
                        got = g.get(ins.argval)
                        if getattr(got, '__module__', '') != 'svwb_skinswap.server_hooks':
                            wrong.append(f'{key}.{qn} 用 {ins.argval}')
    check('外壳改写的名字在拆出的模块里照样生效（静态）', not wrong, '；'.join(sorted(set(wrong))[:6]))
    from svwb_skinswap import server, server_hooks
    keep = server.game_running, server.detect_game_dirs
    try:
        server.game_running, server.detect_game_dirs = (lambda *a, **k: '改写的'), (lambda *a, **k: ['改写的目录'])
        mods = [m for k, m in sys.modules.items() if k.startswith('svwb_skinswap.server_') and m and k != 'svwb_skinswap.server_base']
        got = {(getattr(m, 'game_running', server_hooks.game_running)(), tuple(getattr(m, 'detect_game_dirs', server_hooks.detect_game_dirs)()))
               for m in mods}
        check('外壳改写 server.game_running 后，混入模块调到的是改写的（动态）', got == {('改写的', ('改写的目录',))}, str(got))
    finally:
        server.game_running, server.detect_game_dirs = keep

    print('问题', bad, '个')
    return bad


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
