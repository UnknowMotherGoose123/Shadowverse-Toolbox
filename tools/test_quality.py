#!/usr/bin/env python3
"""代码质量检查：防止改好的地方又退回去。只读源码，不需要游戏，几秒跑完。

1. 出错不能被悄悄吞掉：接住所有错误（except Exception 或不写类型）又什么都不做的地方，要么调用 errlog.note()，
   要么在旁边写明为什么不用记。
2. 函数长度：新写的函数不超过 MAX_LINES 行；以前留下的长函数记在 KNOWN 里，只许变短。
   拆短以后把 KNOWN 里的数字改小（或者删掉那一行），测试会提醒。
3. errlog 自己：同一处只写一次日志、只计次数，出错时不影响调用的地方。
"""
import ast
import contextlib
import fnmatch
import io
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SKIP = ('android/pyvendor/', 'tools/', 'devtools/')      # 第三方代码；开发脚本和测试不打包
MAX_LINES = 150
KNOWN = {
    'android/app/src/main/python/svapp.py:_patch': 184,
    'svwb_skinswap/classic/fx.py:graft_fx': 210,
    'svwb_skinswap/classic/paint.py:rewrite_spine_bundle': 197,
    'svwb_skinswap/classic/uma_clean.py:clean_uma_spine': 296,
    'svwb_skinswap/classic/uma.py:static_idle': 278,
    'svwb_skinswap/classic/voice.py:rewrite_voice_pck': 167,
    'svwb_skinswap/core_apply.py:ApplyMixin._apply_locked': 157,
    'svwb_skinswap/hca.py:HCA._frame': 159,
    'svwb_skinswap/hotfix/foil.py:_foil_apply_raw': 197,
    'svwb_skinswap/hotfix/ops.py:apply': 155,
    'svwb_skinswap/server.py:selftest': 152,
}

FAILS = []


def check(ok, name, more=''):
    print(('  通过  ' if ok else '  失败  ') + name)
    for x in more or ():
        print('          ' + str(x))
    if not ok:
        FAILS.append(name)


def sources():
    """要检查的源码：git 里的，加上还没提交的新文件（.git/svwb_private.txt 里列的本机私有文件除外）。"""
    out = subprocess.run(['git', 'ls-files', '-z', '-co', '--exclude-standard', '--', '*.py'], cwd=ROOT,
                         capture_output=True, check=True).stdout.decode('utf-8')
    private = []
    with contextlib.suppress(OSError), open(os.path.join(ROOT, '.git', 'svwb_private.txt'), encoding='utf-8') as fp:
        private = [x.strip() for x in fp if x.strip() and not x.startswith('#')]
    for f in sorted(set(filter(None, out.split('\0')))):
        if f.startswith(SKIP) or any(fnmatch.fnmatch(f, p) or f.startswith(p.rstrip('/') + '/') for p in private):
            continue
        path = os.path.join(ROOT, f)
        if os.path.isfile(path):
            with open(path, encoding='utf-8') as fp:
                yield f, fp.read()


def swallowed(tree, lines):
    """悄悄吞掉错误的 except 所在行。"""
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        kinds = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
        broad = any(k is None or getattr(k, 'id', '') in ('Exception', 'BaseException') for k in kinds)
        if broad and all(isinstance(x, (ast.Pass, ast.Continue)) for x in node.body):
            if not any('#' in x for x in lines[node.lineno - 1:node.body[-1].end_lineno]):
                yield node.lineno


def functions(tree, prefix=''):
    """(名字, 行数)；嵌套的函数算在外层里，也单独算。"""
    for node in ast.iter_child_nodes(tree):
        name = prefix
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = prefix + node.name
            if not isinstance(node, ast.ClassDef):
                yield name, node.end_lineno - node.lineno + 1
            name += '.'
        yield from functions(node, name)


def source_tests():
    print('[源码]')
    bad, long_, stale, seen, n_files, n_funcs = [], [], [], {}, 0, 0
    for f, text in sources():
        tree = ast.parse(text, f)
        n_files += 1
        bad += [f'{f}:{ln}' for ln in swallowed(tree, text.split('\n'))]
        for name, n in functions(tree):
            n_funcs += 1
            key = f'{f}:{name}'
            seen[key] = max(n, seen.get(key, 0))
    for key, n in seen.items():
        limit = KNOWN.get(key, MAX_LINES)
        if n > limit:
            long_.append(f'{key} 有 {n} 行，上限 {limit}')
    for key, limit in KNOWN.items():
        n = seen.get(key, 0)
        if n < limit:
            stale.append(f'{key}：KNOWN 写的 {limit}，现在 {n or "没有这个函数了"}')
    check(n_files > 60 and n_funcs > 1500, f'读到 {n_files} 个文件、{n_funcs} 个函数')
    check(not bad, '没有悄悄吞掉错误的地方（要调用 errlog.note() 或写明原因）', bad)
    check(not long_, f'没有新的长函数（上限 {MAX_LINES} 行，以前留下的 {len(KNOWN)} 个只许变短）', long_)
    check(not stale, '长函数名单是最新的（变短了就把 KNOWN 里的数字改小）', stale)


def rule_tests():
    print('[检查规则自己]')
    code = ('try:\n    a()\nexcept Exception:\n    pass\n'
            'try:\n    a()\nexcept Exception:\n    pass   # 关文件失败不影响\n'
            'try:\n    a()\nexcept (OSError, ValueError):\n    pass\n'
            'for x in y:\n    try:\n        a()\n    except:\n        continue\n')
    check(list(swallowed(ast.parse(code), code.split('\n'))) == [3, 16], '认得出吞错误的写法，写了原因的、只接特定错误的不算')
    check(dict(functions(ast.parse('class A:\n    def f(self):\n        def g():\n            pass\n        return g\n')))
          == {'A.f': 4, 'A.f.g': 2}, '函数长度数得对')


def errlog_tests():
    print('[errlog：被忽略的错误留下记录]')
    from svwb_skinswap import errlog

    def fail(i):
        try:
            raise ValueError(f'第 {i} 次')
        except Exception:
            errlog.note('自测')
    errlog.reset()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for i in range(3):
            fail(i)
    text = buf.getvalue()
    got = errlog.summary()
    check(text.count('\n') == 1 and 'ValueError: 第 0 次' in text and '自测' in text, '同一处只写一行日志')
    check(len(got) == 1 and '3 次' in got[0] and '第 2 次' in got[0], '记了次数和最近一次的原因')
    errlog.reset()
    with contextlib.redirect_stdout(buf):
        errlog.note()
    check(errlog.summary() == [], '没有错误时调用也不出事')

    class Broken:
        def write(self, *_):
            raise OSError('日志写不了')
        flush = write
    with contextlib.redirect_stdout(Broken()):
        fail(0)
    check(len(errlog.summary()) == 1, '日志写不了时不影响调用的地方，体检报告里照样有')
    errlog.reset()


def test_release_files():
    from unittest.mock import patch
    import release
    with patch.object(release, 'git', return_value='svwb_dl/new.py\0svwb_skinswap/local.py\0'), \
            patch.object(release, 'private_patterns', return_value=['*/local.py']), \
            patch.object(release, 'ok', side_effect=lambda _, passed, info: (passed, info)):
        passed, info = release.check_runtime_files()
        check(not passed and 'new.py' in info and 'local.py' not in info, '发布检查拦截遗漏模块，排除本机私有脚本')


def main():
    test_release_files()
    rule_tests()
    errlog_tests()
    source_tests()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
