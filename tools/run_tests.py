#!/usr/bin/env python3
"""一条命令跑完全部离线测试，并统计覆盖率（测试实际跑到了多少行代码）。不需要游戏，不装任何额外的包。

    python tools/run_tests.py                 全部跑一遍
    python tools/run_tests.py formats safety  只跑这几份（不看覆盖率下限）

覆盖率统计 svwb_skinswap/ 与 svwb_dl/ 已跟踪的函数内部代码行，子进程里跑到的不算。
低于 MIN_COVER 算没通过：加了新功能要一起加测试。需要游戏文件的代码（游戏代码补丁、完整替换）这里跑不到，
由 tools/check_apply.py 在装了游戏的电脑上检查。
需要 Python 3.12 或更高版本（用 sys.monitoring 统计，几乎不拖慢测试）；更低的版本只跑测试、不统计。
"""
import glob
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGES = ('svwb_skinswap', 'svwb_dl')
NEED_GAME = {'test_tracker_patch.py', 'test_frame_patch.py', 'test_pet_patch.py', 'test_intl_patch.py'}       # 要游戏的代码文件
MIN_COVER = 38.0                            # 百分比；覆盖率涨上去以后跟着调高，不要调低


def trace(out, script):
    """子进程里：跑一份测试，把跑到的 (文件, 行号) 写进 out。"""
    root = os.path.normcase(ROOT) + os.sep
    prefixes = tuple(root + pkg + os.sep for pkg in PACKAGES)
    hit, mon = set(), sys.monitoring

    def line(code, ln):
        f = os.path.normcase(os.path.abspath(code.co_filename))
        if f.startswith(prefixes):
            hit.add((f[len(root):].replace(os.sep, '/'), ln))
        return mon.DISABLE              # 每行只记一次

    def dump():
        with open(out, 'w', encoding='utf-8') as fp:
            json.dump(sorted(hit), fp)
    real_exit = os._exit

    def leave(code):                    # 有的测试用 os._exit 直接退出
        dump()
        real_exit(code)
    mon.use_tool_id(mon.COVERAGE_ID, 'run_tests')
    mon.register_callback(mon.COVERAGE_ID, mon.events.LINE, line)
    mon.set_events(mon.COVERAGE_ID, mon.events.LINE)
    os._exit = leave
    sys.path[0] = os.path.dirname(os.path.abspath(script))
    sys.argv = [script]
    try:
        runpy.run_path(script, run_name='__main__')
    finally:
        dump()


def body_lines(code, inside=False):
    """函数内部的代码行；模块和类的主体不算。"""
    out = {ln for *_, ln in code.co_lines() if ln and ln != code.co_firstlineno} if inside else set()
    for c in code.co_consts:
        if hasattr(c, 'co_lines'):
            out |= body_lines(c, inside or bool(c.co_flags & 2))       # 2 = CO_NEWLOCALS：函数有，类主体没有
    return out


def coverage(hit):
    """[(文件, 总行数, 跑到的行数)]"""
    files = subprocess.run(['git', 'ls-files', '-z', '--', *(pkg + '/*.py' for pkg in PACKAGES)], cwd=ROOT, capture_output=True,
                           check=True).stdout.decode('utf-8').split('\0')
    rows = []
    for f in filter(None, files):
        path = os.path.join(ROOT, f)
        if os.path.isfile(path):
            with open(path, encoding='utf-8') as fp:
                lines = body_lines(compile(fp.read(), f, 'exec'))
            key = f
            rows.append((key, len(lines), len(lines & hit.get(key.lower(), set()))))
    return rows


def show_coverage(hit):
    rows = coverage(hit)
    total, got = sum(r[1] for r in rows), sum(r[2] for r in rows)
    pct = got / max(1, total) * 100
    for pkg in PACKAGES:
        group = [r for r in rows if r[0].startswith(pkg + '/')]
        count, ran = sum(r[1] for r in group), sum(r[2] for r in group)
        print(f'{pkg}：{ran}/{count} 行，{ran / max(1, count) * 100:.1f}%')
    print(f'\n覆盖率：{total} 行里跑到 {got} 行，{pct:.1f}%（下限 {MIN_COVER}%）。没跑到最多的：')
    for key, n, h in sorted(rows, key=lambda r: r[2] - r[1])[:12]:
        print(f'  {key:28}{h:6} / {n:<6}{h / max(1, n) * 100:5.0f}%')
    return pct


def why_failed(text):
    """没通过的那几行和最后的报错，写进 GitHub 的提示里（完整日志要登录才能看）。"""
    lines = text.splitlines()
    pick = [x.strip() for x in lines if re.match(r'\s*(失败|不通过|没通过)', x)]
    at = max((i for i, x in enumerate(lines) if x.startswith('Traceback')), default=None)
    pick += lines[at:at + 40] if at is not None else [] if pick else lines[-12:]
    return '\n'.join(pick)[:3000].replace('%', '%25').replace('\r', '').replace('\n', '%0A')


def main(argv):
    only = {re.sub(r'^test_|\.py$', '', os.path.basename(a)) for a in argv}
    tests = [t for t in sorted(glob.glob(os.path.join(ROOT, 'tools', 'test_*.py')))
             if os.path.basename(t) not in NEED_GAME and (not only or os.path.basename(t)[5:-3] in only)]
    if not tests:
        print('没有这份测试')
        return 2
    counting = sys.version_info >= (3, 12)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONHASHSEED='0')
    grouped = bool(os.environ.get('GITHUB_ACTIONS'))        # 在 GitHub 上把每份测试的输出折叠起来
    tmp = tempfile.mkdtemp(prefix='svwb_cover_')
    # 驱动缓存可能一直被子进程占用到退出，父进程在所有用例结束后再清理一次。
    env['SVWB_TEST_ROOT'] = tmp
    hit, bad = {}, []
    try:
        for t in tests:
            name, out, t0 = os.path.basename(t), os.path.join(tmp, 'hit.json'), time.time()
            cmd = [sys.executable, os.path.abspath(__file__), '--trace', out, t] if counting else [sys.executable, t]
            r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            text = r.stdout.decode('utf-8', 'replace')
            print(f'{"通过" if r.returncode == 0 else "没通过"}  {name}  {time.time() - t0:.0f} 秒', flush=True)
            if grouped:
                print(f'::group::{name} 的输出\n{text}\n::endgroup::', flush=True)
            if r.returncode:
                bad.append(name)
                if grouped:
                    print(f'::error::{name} 退出码 {r.returncode}%0A{why_failed(text)}', flush=True)
                else:
                    print(text, flush=True)
            if counting and os.path.isfile(out):
                with open(out, encoding='utf-8') as fp:
                    for f, ln in json.load(fp):
                        hit.setdefault(f, set()).add(ln)
                os.remove(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    low = counting and not bad and show_coverage(hit) < MIN_COVER and not only
    if low:
        print('覆盖率低于下限：给新代码补上测试')
    print(f'\n没通过：{"、".join(bad)}' if bad else '\n全部通过' if not low else '')
    return 1 if bad or low else 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['--trace']:
        trace(sys.argv[2], sys.argv[3])
    else:
        sys.exit(main(sys.argv[1:]))
