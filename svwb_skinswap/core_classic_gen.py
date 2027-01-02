"""一代主战者：把要做的项真正生成出来（2026-12-21 从 core_classic._classic_files 拆出来）。

重活交给子进程，进程池异常退出时只重试未完成的任务，最后由本进程兜底。内存不够时排队，可以取消。
要做哪些项由 core_classic 列好（ClassicJob），这里只管算，不碰游戏文件。"""
import contextlib
import threading
import time
from collections import namedtuple
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures

from . import gpubc7
from .core_base import (_check, _classic_batch, _classic_gb, _classic_job, _classic_workers, _encode_workers, _heavy_workers, _texfit,
    BrokenExecutor, classic, CLASSIC_HEAVY_MAX, CLASSIC_PROCS, memuse, procwatch, short)

# 一代主战者 ID、名字、目标皮肤、资源名、资源索引行、种类（class/vs/voice/image）、画图函数、借来的底子模型、
# 头部框、缓存键、画法说明（传给子进程，见 _classic_mk）、位置调整、画好后放进哪个小头像包（加边框用，None = 写回 na 自己）
ClassicJob = namedtuple('ClassicJob', 'cid nm a na dst kind mk base head key recipe adj host', defaults=(None,))

HEAVY = {'class': 0, 'vs': 1, 'voice': 2}        # 最重的先做


def _job_order(jobs, todo):
    """带独立背景骨骼的模型还要合并整套动画，优先排入队列。只看目录，不解压背景。"""
    bg = classic._classic_bg_zip() if sum(jobs[i].kind == 'class' for i in todo) > 1 else None

    def priority(i):
        job = jobs[i]
        size = 0
        if bg and job.kind == 'class':
            try:
                size = bg.getinfo(f'{job.cid}/skel.json').file_size
            except KeyError:
                pass  # 大部分主战者没有独立背景
        return HEAVY.get(job.kind, 3), -size, i

    return sorted(todo, key=priority)


class _RetryPool(Exception):
    """当前池已经不可用，这一批留到收尾后再做。"""


class ClassicRunner:
    """sw：SkinSwapper。hits：{序号: 结果}，已经在缓存里的先填好，生成完的也放进来（内容暂存在 spool）。
    bg：取消标记 = 后台提前生成；None = 正在替换。"""
    BATCH = 10
    retry_pool = None

    def __init__(self, sw, rows, jobs, hits, spool, stats, evo_voice, grow, bg=None):
        self.sw, self.rows, self.jobs, self.hits, self.spool = sw, rows, jobs, hits, spool
        self.stats, self.evo_voice, self.grow, self.bg = stats, evo_voice, grow, bg
        self.pack = sw.classic_pack     # 下面有的函数在别的线程里跑：用开始时的数据包，期间换了包也不混用
        self.bc7_each = [1]             # 每个子进程的 BC7 编码进程数（开子进程时按核数分）
        self.proc = None                # 子进程池
        self.early = {}                 # 本轮提前提交的独立立绘，按完整缓存键领取
        self.stuck_lock = threading.Lock()      # 子进程卡死后改在本进程里做：一次一项，别又把内存占满
        self.running = {}               # 正在生成的项：序号 → 开始时间（界面上显示在做哪一项、做了多久）

    # ---------------------------------------------------------------- 做一项
    def task(self, job, child, pk):
        """这一项的生成参数（_classic_job 用）；child=True 时只放能传进子进程的数据。"""
        data_a = memuse.data(job.base) if job.base else self.sw._read_orig(job.dst)
        if data_a is None:
            raise RuntimeError('读不到原文件')
        t = {'kind': job.kind, 'cid': job.cid, 'na': job.na, 'a': job.a, 'dst': dict(job.dst), 'data_a': data_a,
             'head': job.head, 'grow': self.grow, 'evo_voice': self.evo_voice.get(job.a, True), 'adjust': job.adj}
        if not child:
            t.update(pk=pk, mk=job.mk)
            return t
        recipe = job.recipe
        if recipe and recipe[0] == 'medal':          # 模板图在主进程里算好（要读游戏里十几个皮肤，有缓存）
            recipe = ('medal', recipe[1], self.sw._ui_frame_template(self.rows, 'medal'))
        elif recipe and recipe[0] == 'icon':
            recipe = ('icon', None, self.sw._ui_frame_template(self.rows, 'icon'))
        t.update(child=True, paths=list(getattr(pk, 'paths', None) or [pk.path]),
                 enc_dir=_texfit._ENC_CACHE['dir'], recipe=recipe, bc7=self.bc7_each[0])
        return t

    @staticmethod
    def finish(job, res, strict):
        """_classic_job 的结果 → (明文, 日志, 统计)；class/vs 在这里定长。strict：图片没画出来就报错（好重试）。"""
        notes = list(res.get('notes') or [])
        fitted = res.get('fitted')
        if job.kind == 'image' and fitted is None and res.get('img_fail'):
            if strict:
                raise RuntimeError('图片没有生成出来')
            return None, [*notes, f'失败：{job.na}：图片没有生成出来'], {'failed': 1}       # 不是放不下：不进缓存，下次重做
        # 语音放不下时 rewrite_voice_pck 已写明原因（保留原语音），不再算“放不进原文件”
        return (fitted, notes, {'kept': 1} if job.kind == 'voice' and fitted is None else {})

    def gen(self, job):
        """在本进程里做，失败了重试一次。"""
        pk = self.pack
        hit = None
        for attempt in (0, 1):
            self.sw._cancel_point()
            try:
                hit = self.finish(job, _classic_job(self.task(job, False, pk)), attempt == 0)
                break
            except Exception as ex:
                import traceback
                print(f'[一代主战者] {job.na} 第 {attempt + 1} 次生成失败：\n' + traceback.format_exc(), flush=True)
                hit = (None, [f'失败：{job.na}：{ex}'], {'failed': 1})
                if attempt == 0:
                    try:
                        pk = classic.Pack(getattr(pk, 'paths', pk.path))      # 换一个新的文件句柄重读（保留叠加补充包）
                    except Exception:
                        break
        return hit

    def prefetch_vs(self, job, proc):
        """只计算，不写缓存或游戏。正式计划仍需按完整缓存键核对。"""
        try:
            with memuse.gate.room(_classic_gb(job), check=self.sw._cancel_point):
                self.sw._cancel_point()
                task = self.task(job, True, self.pack)
                result = procwatch.result(proc, proc.submit(_classic_job, task))
                return self.finish(job, result, True)
        except Exception:
            self.sw._cancel_point()
            return None  # 预计算失败时由正式队列重试，沿用原有进程故障处理

    def _defer_broken(self, ex):
        if (self.retry_pool is not None and isinstance(ex, BrokenExecutor)
                and not getattr(self.proc, '_svwb_dead', False)):
            self.retry_pool.set()
            raise _RetryPool from ex

    def gen_child(self, job):
        """交给子进程生成（真正多核同时算）；子进程出任何问题都退回本进程线程里按原来的方式做。"""
        if self.bg is not None:
            _check(self.bg)
        proc = self.proc
        try:
            return self.finish(job, procwatch.result(proc, proc.submit(_classic_job, self.task(job, True, self.pack))), True)
        except Exception as ex:
            self.sw._cancel_point()         # 用户取消了：池子是被关掉的，别再改在本进程里重做
            dead = isinstance(ex, (procwatch.PoolStuck, BrokenExecutor)) or getattr(proc, '_svwb_dead', False)
            if self.bg is not None:         # 后台的不在本进程里补做（会拖慢界面），留给替换时做；失败的结果不进缓存
                _check(self.bg)
                if dead:
                    raise
                return None, [f'失败：{job.na}：{ex}'], {'failed': 1}
            self._defer_broken(ex)
            print(f'[一代主战者] {job.na} 子进程{"不动了" if dead else "生成失败"}，改在本进程里做：{ex!r}', flush=True)
            if not dead:
                return self.gen(job)
            # 池子没了，排队的都会回到这里：一次只做一项，别一起涌进本进程又把内存占满
            with self.stuck_lock:
                if not self.stats.get('pool_stuck'):
                    self.stats['pool_stuck'] = 1
                    self.sw.log('生成用的子进程没有反应（多半是内存不够），改成一项一项做，会慢一些；关掉占内存的程序会快很多')
                return self.gen(job)

    def gen_batch(self, jobs):
        """几张图片一起交给一个子进程。整批没做成或其中哪项出错，那几项再单独做。"""
        if len(jobs) == 1:
            return [self.gen_child(jobs[0])]
        try:
            got = procwatch.result(self.proc, self.proc.submit(_classic_batch, [self.task(j, True, self.pack) for j in jobs]))
        except Exception as ex:
            self.sw._cancel_point()
            self._defer_broken(ex)
            got = [ex] * len(jobs)
        out = []
        for job, res in zip(jobs, got):
            try:
                if isinstance(res, Exception):
                    raise res
                out.append(self.finish(job, res, True))
            except Exception:
                out.append(self.gen_child(job))
        return out

    # ---------------------------------------------------------------- 全部做完
    def set_pool(self, p):
        self.proc = p

    def background(self, todo):
        """后台提前生成：只把没缓存的算好放进缓存。返回没做成几项。"""
        return self.sw._classic_bg_run(self.jobs, todo, self.gen_child, self.bc7_each, self.bg, self.set_pool)

    def _keep(self, i, res):
        self.sw._cache_put(self.jobs[i].key, res)
        self.hits[i] = (self.spool.hold(res[0]),) + tuple(res[1:])

    def _take_early(self, i):
        job = self.jobs[i]
        if job.kind != 'vs':
            return False
        future = self.early.get(job.key)
        if future is None:
            return False
        # 预计算已申请内存，必须先等结果，再决定是否为重试申请内存。
        hit = future.result()
        self.sw._cancel_point()
        if hit is None:
            return False
        self._keep(i, hit)
        return True

    def run(self, todo, progress=None, total=1):
        """没命中缓存的全部生成。原来一项一项串行做，三位一代主战者首次生成要两三分钟；手机版内存小，仍然一项一项做。"""
        workers = _classic_workers(len(todo))
        parallel = workers > 1 and len(todo) > 1
        pre, self.sw._classic_pool = getattr(self.sw, '_classic_pool', None), None      # 替换开始时已经在后台开好的
        label = {i: f'一代主战者 {self.jobs[i].nm} → {self.sw._skin_label(self.jobs[i].a)}：{short(self.jobs[i].na)}' for i in todo}

        def tell(i, more=''):
            if progress:
                progress(total - 1, total, label[i] + more)
        if todo:
            tell(todo[0])
        if not parallel:
            try:
                for i in todo:
                    tell(i)
                    if not self._take_early(i):
                        self._keep(i, self.gen(self.jobs[i]))
            finally:
                if pre is not None:
                    pre.shutdown(wait=False, cancel_futures=True)
            return
        for attempt in range(2):
            self._open_pool(pre if attempt == 0 else None, workers, len(todo))
            if not attempt and self.proc is not None and self.bg is None:
                self.retry_pool = threading.Event()
            try:
                if attempt and self.proc is None:
                    break
                self._run_parallel(todo, workers, tell)
                if self.retry_pool is None or not self.retry_pool.is_set():
                    return
            finally:
                self.retry_pool = None
                if self.proc is not None:
                    self.stats.pop('pool_stuck', 0)
                    procwatch.close(self.proc)
                    self.proc = None
            todo = [i for i in todo if i not in self.hits]
            if not todo:
                return
            self.sw._cancel_point()
            # 池子异常退出会让整批排队任务报错。等原池收完，再按剩余内存缩小并发，只重试一次。
            workers = min(max(1, workers // 2), _classic_workers(len(todo)))
            if workers < 2 or (memuse.free_gb() or 0) < memuse.gate.RESERVE + 4:
                break
            self.sw.log(f'生成进程意外退出，保留已完成的结果，用 {workers} 个进程重试剩余 {len(todo)} 项')
        for i in todo:
            self.sw._cancel_point()
            tell(i)
            self._keep(i, self.gen(self.jobs[i]))

    def _open_pool(self, pre, workers, n):
        """2026-12-11 提速：重活交给子进程（线程受 GIL 限制，几位一代几乎是轮流算的）。临时画法函数传不进子进程，
        改传画法说明（recipe），子进程用 _classic_mk 自己拼。"""
        if not CLASSIC_PROCS:
            if pre is not None:
                pre.shutdown(wait=False, cancel_futures=True)
            return
        self.proc = pre
        if pre is None:
            try:
                from concurrent.futures import ProcessPoolExecutor
                self.proc = ProcessPoolExecutor(max_workers=min(workers, n))
            except Exception as ex:
                print(f'[一代主战者] 开不了子进程，改用线程：{ex!r}', flush=True)

    def _run_parallel(self, todo, workers, tell):
        jobs = self.jobs
        # 最重的先交（战斗模型 > 对战立绘 > 语音 > 图片）：按位提交时最后一位的战斗模型很晚才开始，
        # 别的都做完了还要单独等它十几秒（2026-12-11 测时）
        order = _job_order(jobs, todo)
        heavy = _heavy_workers(workers)
        if self.proc is not None and gpubc7.available():
            # 显卡编码时大模型不再各开一串编码进程，占的内存就是 _classic_gb 估的数，可以放心多排几个，由 gate 看当时的
            # 空闲内存放行。以前按刚开始那一刻算（子进程都在启动，内存最紧）只有 2 个，后面腾出内存也不加（2026-12-26）
            heavy = min(workers, CLASSIC_HEAVY_MAX)
        # 子进程里的 BC7 大图编码分到的核数（2026-12-13）：以前子进程里不开编码进程池，战斗模型/对战立绘的大贴图
        # 单进程编码，并行时反而比逐项跑慢 3 倍。按「核数 - 2」平分给同时在跑的子进程，最多 8
        if self.proc is not None:
            self.bc7_each[0] = _encode_workers(min(len(todo), heavy))

        # 大模型依次申请内存，获准后立刻放行下一项。否则几项同时轮询时，
        # 后排的小立绘可能不断抢在等待中的战斗模型前面。编码本身仍并行。
        admission = threading.Lock()

        def timed(ids):
            self.sw._cancel_point()
            if len(ids) == 1 and self._take_early(ids[0]):
                return
            if self.retry_pool is not None and self.retry_pool.is_set():
                return
            with contextlib.ExitStack() as stack:
                with admission if jobs[ids[0]].kind in ('class', 'vs') else contextlib.nullcontext():
                    self.sw._cancel_point()
                    if self.retry_pool is not None and self.retry_pool.is_set():
                        return
                    need = max(_classic_gb(jobs[i]) for i in ids)
                    stack.enter_context(memuse.gate.room(need, check=self.sw._cancel_point))
                self.running[ids[0]] = time.time()
                try:
                    some = [jobs[i] for i in ids]
                    res = self.gen_batch(some) if self.proc is not None else [self.gen(j) for j in some]
                finally:
                    self.running.pop(ids[0], None)
            for i, x in zip(ids, res):          # 存缓存、写暂存也在这个线程里做，几项同时写
                self._keep(i, x)

        # 最费内存的和其它的分两队：大模型同时做的个数单独限制，小图照样占满剩下的子进程
        with ThreadPoolExecutor(max_workers=heavy) as ex_big, ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {(ex_big if jobs[ids[0]].kind in ('class', 'vs') else ex).submit(timed, ids): len(ids) for ids in self._batches(order)}
            left = set(futs)
            try:
                while left:
                    ok, left = wait_futures(left, timeout=1, return_when=FIRST_COMPLETED)
                    self._stop_if_cancelled(left)
                    for fut in ok:
                        try:
                            fut.result()
                        except _RetryPool:
                            self.sw._cancel_point()
                    now = sorted(self.running.items(), key=lambda x: x[1])
                    if left and now:
                        # 显示还在做的里面最久的那项，不再停在「最后做完的那项」上（看着像卡死，2026-12-18）
                        i, t0 = now[0]
                        sec = int(time.time() - t0)
                        tell(i, f'（还剩 {sum(futs[f] for f in left)} 项' + (f'，这项已用 {sec} 秒' if sec >= 5 else '') + '）')
            except BaseException:
                for f in left:
                    f.cancel()
                if self.proc is not None:
                    procwatch.kill(self.proc)
                raise

    def _batches(self, order):
        """要做的项分批：同一位主战者的图片每 BATCH 张一批，其余的一项一批。"""
        out, same = [], {}
        for i in order:
            job = self.jobs[i]
            if self.proc is None or job.kind != 'image':
                out.append([i])
                continue
            part = same.get(job.cid)
            if part is None or len(part) >= self.BATCH:
                part = same[job.cid] = []
                out.append(part)
            part.append(i)
        return out

    def _stop_if_cancelled(self, left):
        """用户取消（2026-12-21）：排队的撤掉、子进程池关掉，正在做的很快会出错退出。"""
        cancel = self.sw._apply_cancel
        if cancel is None or not cancel.is_set():
            return
        for f in left:
            f.cancel()
        if self.proc is not None:
            procwatch.kill(self.proc)       # 连正在算的子进程一起结束（只在算、没写游戏），不用等它做完
        self.sw._cancel_point()
