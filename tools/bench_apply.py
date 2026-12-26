"""按本机配置测一键替换。游戏目录只读，所有写入由 check_apply.VFS 拦截。
用法：python tools/bench_apply.py <游戏目录> [工具数据目录]
"""
import argparse
import copy
import json
import os
import shutil
import statistics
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

    def run(title, cfg, full=False):
        before = dict(test.vfs.over)
        started = time.perf_counter()
        backend.cfg = copy.deepcopy(cfg)
        backend._sync_sw(test.sw)
        summary, _ = backend._do_apply(backend._engine_swaps(), full=full)
        elapsed = time.perf_counter() - started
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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game')
    parser.add_argument('data', nargs='?', default=os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'SVWBSkinSwap'))
    parser.add_argument('--empty', action='store_true', help='不读取上次补丁记录，模拟记录丢失')
    args = parser.parse_args()
    folder = tempfile.mkdtemp(prefix='svwb_bench_')
    try:
        benchmark(os.path.abspath(args.game), os.path.abspath(args.data), folder, args.empty)
    finally:
        shutil.rmtree(folder)
