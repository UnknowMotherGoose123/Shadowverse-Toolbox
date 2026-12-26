"""按本机配置测一键替换。游戏目录只读，所有写入由 check_apply.VFS 拦截。
用法：python tools/bench_apply.py <游戏目录> [工具数据目录]
同一台电脑、同一游戏版本和替换方案，先用 --rounds 3 --save baseline.json 记录结果，
改动后用 --rounds 3 --baseline baseline.json 检查中位耗时是否回退。
"""
import argparse
import copy
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

from check_apply import IncTester


def benchmark(game, data, tmp, empty=False):
    test = IncTester(game, data, tmp)
    # 保留与实际游戏对应的补丁记录。生成缓存仍从空目录开始，不导入用户备份的写入路径。
    path = os.path.join(data, os.path.basename(test.sw.state_path))
    if not empty and os.path.isfile(path):
        with open(path, encoding='utf8') as f:
            state = json.load(f)
        known = set(test.sw.code_files())
        for key in ('hotfix', 'hotfix_old'):
            test.sw.state[key] = {p: v for p, v in (state.get(key) or {}).items() if p in known}
    print('载入补丁记录', len(test.sw.state.get('hotfix') or {}), flush=True)
    backend = test.b
    backend.sw = test.sw
    backend.upgrade_notice = None
    # 不写用户最近使用的目录，也不需要网页任务的进度、用时估计和显示标签。
    backend._note_dir = lambda: None
    backend._progress = lambda *args: None
    backend._on_inc_plan = lambda *args: None
    backend._inc_labels = list
    original = test.cfg0
    samples = {}

    def run(title, cfg, full=False):
        before = dict(test.vfs.over)
        started = time.perf_counter()
        backend.cfg = copy.deepcopy(cfg)
        backend._sync_sw(test.sw)
        summary, _ = backend._do_apply(backend._engine_swaps(), full=full)
        elapsed = time.perf_counter() - started
        samples.setdefault(title, []).append(elapsed)
        count = len(test.vfs.diff(before, test.vfs.over))
        print(f'{title} {elapsed:.4f} 秒，内容变化 {count} 个文件。{summary}', flush=True)
        return elapsed

    def compare(expected, label):
        diff = test.vfs.diff(expected, test.vfs.over)
        if diff:
            raise RuntimeError(f'{label}有 {len(diff)} 个文件不同，首个为 {os.path.basename(diff[0])}')

    run('首次替换', original)
    initial = dict(test.vfs.over)
    repeats = []
    for _ in range(4):
        repeats.append(run('重复替换', original))
        compare(initial, '重复替换')
    print(f'重复替换中位数 {statistics.median(repeats):.4f} 秒', flush=True)
    art = list(original.get('card_art') or [])
    start = test.snap('start')
    if art:
        changed = dict(original, card_art=art[:-1])
        run('移除一张异画', changed)
        mid = test.snap('mid')
        run('恢复原方案', original)
        restored = dict(test.vfs.over)
        test.restore(mid)
        run('恢复原方案的全量对照', original, full=True)
        compare(restored, '恢复原方案与全量对照')
        test.restore(start)
        run('单项修改的全量对照', changed, full=True)
        compare(mid['over'], '单项修改与全量对照')
    else:
        run('原方案的全量对照', original, full=True)
        compare(initial, '原方案与全量对照')
    print('输出核对通过')
    return samples


def measure(args):
    """每轮独立进程和临时缓存，避免上一轮的写入拦截和缓存影响下一轮。"""
    samples = {}
    for i in range(args.rounds):
        print(f'第 {i + 1}/{args.rounds} 轮', flush=True)
        with tempfile.TemporaryDirectory(prefix='svwb_bench_') as folder:
            output = os.path.join(folder, 'samples.json')
            cmd = [sys.executable, os.path.abspath(__file__), args.game, args.data, '--samples', output]
            if args.empty:
                cmd.append('--empty')
            subprocess.run(cmd, check=True, env=dict(os.environ, TEMP=folder, TMP=folder))
            with open(output, encoding='utf8') as f:
                current = json.load(f)
            if i and current.keys() != samples.keys():
                raise RuntimeError('测试场景发生变化，请确认替换方案没有改动')
            for name, times in current.items():
                samples.setdefault(name, []).extend(times)
    return samples


def report(samples, baseline, limit):
    if baseline and baseline.keys() != samples.keys():
        raise ValueError('基准场景不一致，请用相同方案重新测量')
    slow = []
    for name, times in samples.items():
        mid = statistics.median(times)
        msg = f'{name} 共 {len(times)} 次，中位数 {mid:.4f} 秒，最慢 {max(times):.4f} 秒'
        if baseline:
            ref = statistics.median(baseline[name])
            msg += f'，基准 {ref:.4f} 秒'
            if mid - ref > max(0.05, ref * limit / 100):
                slow.append(name)
        print(msg)
    return slow


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game')
    parser.add_argument('data', nargs='?', default=os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'SVWBSkinSwap'))
    parser.add_argument('--empty', action='store_true', help='不读取上次补丁记录，模拟记录丢失')
    parser.add_argument('--rounds', type=int, default=1, help='独立测量轮数')
    parser.add_argument('--save', help='保存各次耗时到新的 JSON 文件')
    parser.add_argument('--baseline', help='对比相同游戏和方案的历史 JSON 结果')
    parser.add_argument('--limit', type=float, default=20, help='中位耗时增加超过该百分比且超过 50 毫秒时报错')
    parser.add_argument('--samples', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.rounds < 1 or not 0 <= args.limit < float('inf'):
        parser.error('轮数必须为正整数，回退阈值必须为非负有限数')
    if args.samples:
        folder = tempfile.mkdtemp(prefix='svwb_bench_')
        try:
            samples = benchmark(os.path.abspath(args.game), os.path.abspath(args.data), folder, args.empty)
            with open(args.samples, 'x', encoding='utf8') as f:
                json.dump(samples, f)
        finally:
            shutil.rmtree(folder)
    else:
        from release import benchmark_key

        def current_key():
            try:
                with open(os.path.join(args.data, 'config.json'), encoding='utf8') as f:
                    return benchmark_key(json.load(f))
            except FileNotFoundError:
                return benchmark_key({})

        key = current_key()
        baseline = None
        if args.baseline:
            with open(args.baseline, encoding='utf8') as f:
                baseline = json.load(f)
            if not baseline or baseline['empty'] != args.empty:
                parser.error('基准的补丁记录模式与本次不同')
            if baseline.get('plan') and baseline['plan'] != key:
                parser.error('基准使用了不同的替换方案，请重新测量')
        samples = measure(args)
        if current_key() != key:
            parser.error('测量期间替换方案发生变化，请重新测量')
        slow = report(samples, baseline and baseline['samples'], args.limit)
        if args.save:
            with open(args.save, 'x', encoding='utf8') as f:
                json.dump({'empty': args.empty, 'plan': key, 'samples': samples}, f, ensure_ascii=False, indent=2)
        if slow:
            sys.exit('性能回退，请复测以下场景：' + '、'.join(slow))
