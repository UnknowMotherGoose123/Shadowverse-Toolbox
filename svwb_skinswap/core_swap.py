"""普通换皮（二代主战者、主页插画、卡背、第三方 Mod）的两步：排计划、生成内容（2026-12-21 从 _compute 拆出来）。

    SwapPlan      每个「A 显示成 B」要写哪些资源、哪些来源依赖包要并进去
    SwapBuilder   读来源、收集改名表、并行生成每一项（先查缓存）

都不碰游戏文件。单项怎么改在 core_compute._fit_item。"""
import functools
import hashlib
import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed

from .core_base import (_check, _free_mem_gb, BASE_ID_ASSET, bundle_cabs, categorize, FRAME_ASSET, frame_native,
    HOME_ASSET, HOME_PREFAB, memuse, model_bound, rep, shared_deps, shutdown_pool, sleeve1, sleeve_id_of,
    SLEEVE_PARTS, SRC_KEEP, thirdmod, wants)


class SwapPlan:
    def __init__(self, sw, rows, stats):
        self.sw, self.rows, self.stats = sw, rows, stats
        self.items = []             # [(A, B, 来源资源名, 目标资源名)]
        self.groups = []            # 每一项属于哪一组（增量替换用）
        self.merges = {}            # (A, 来源模型) -> [并进模型的来源依赖包]
        self.shares = {}            # (A, 来源包) -> [目标不会加载的来源共享依赖包]（原样并进去，CAB 名不改）
        self.mem_srcs = {}          # (A, 来源资源名) -> 内容或读取函数（Mod 里的，不在游戏里）
        self.src_ids = {}           # (A, 来源资源名) -> 包里用的是哪个编号（Mod 的底子可能不是 B）
        self.sleeve_fx = {}         # (目标卡背, c1_一代卡背) -> {一代贴图名: (二代贴图名, 是否借来当载体)}（_fit_item 用）
        self.lsm = sw._lsm(rows)
        self.him_ids = sw._him_ids(rows)
        self.deps = sw._deps()
        self.skin_by_id, self.home_by_id = sw._asset_index(rows)

    def count(self, key, n=1):
        self.stats[key] = self.stats.get(key, 0) + n

    def _put(self, a, b, nb, na, grp, shared):
        self.items.append((a, b, nb, na))
        self.groups.append(grp)
        if shared:
            # 来源包引用的共享包（网易做的主页插画把特效材质/贴图拆成了十几个小包），
            # 游戏只按目标资源的依赖清单加载，目标没有的那些要并进来，否则材质丢失、画面出现紫色色块
            self.shares.setdefault((a, nb), []).extend(shared)
            self.count('shared', len(shared))

    def _shared(self, nb, na, sid):
        return shared_deps(self.rows, self.deps, nb, na, sid)

    def add(self, a, b, parts):
        grp = self.sw.group_of(a, parts)
        is_mod = str(b).startswith(thirdmod.MOD_PREFIX)
        if parts == SLEEVE_PARTS:
            return self._mod_sleeve(a, b, grp) if is_mod else self._sleeve(a, b, grp)
        if is_mod:
            b = self._mod(a, b, parts, grp)      # Mod 没带的部分（语音包等）用底子皮肤的，见 _mod_base
            if not b:
                return
        self._skin(a, b, parts, grp)

    # ---------------------------------------------------------------- 第三方 Mod
    def _mod(self, a, b, parts, grp):
        """主战者 Mod 里的资源。返回底子皮肤 ID（剩下的部分按普通换皮排），没有底子返回 None。"""
        sw, rows = self.sw, self.rows
        mf = thirdmod.load_mod(sw.mods_dir, b)
        if not mf:
            self.count('no_target')
            return None
        base = sw._mod_base(a, b, rows)
        base_set = self.skin_by_id.get(base, ()) if base else ()
        # 收集该 Mod 内按 orig_id 分组的资产，支持同一个包内多种来源编号资产各自映射到 a
        for nb, rec in sorted((mf.get('assets') or {}).items()):
            src_sid = str(rec.get('orig_id') or mf.get('orig_id') or '')
            if not src_sid:
                continue
            read = functools.partial(thirdmod.read_mod_asset, sw.mods_dir, b, rec)
            if base and src_sid == base and nb in base_set:
                # 底子皮肤自己的资源：由 _skin 按普通换皮排计划，读数据时用 Mod 里的这份
                if thirdmod.has_mod_asset(sw.mods_dir, b, rec):
                    self.mem_srcs[(a, nb)] = read
                    self.src_ids[(a, nb)] = base
                continue
            na = rep(nb, src_sid, a)
            if BASE_ID_ASSET.search(nb):
                continue
            if not wants(parts, categorize(nb)):
                if na in rows:
                    self.count('excluded')
                continue
            if na not in rows:
                self.count('no_target')
                continue
            if not thirdmod.has_mod_asset(sw.mods_dir, b, rec):
                self.count('skipped')
                sw._inc_note_skip(grp)
                continue
            self.mem_srcs[(a, nb)] = read
            self.src_ids[(a, nb)] = src_sid
            bound, model = model_bound(rows, self.deps, src_sid)
            if nb not in bound:
                self._put(a, b, nb, na, grp, self._shared(nb, na, src_sid))
            elif wants(parts, 'model') and rep(model, src_sid, a) in rows:
                self.merges.setdefault((a, model), []).append(nb)
                self.count('merged')
        return base

    def _mod_sleeve(self, a, b, grp):
        """卡背 Mod（Mod 制作器做的、或别人改好的卡背材质包）：包里是底子卡背 Y 的材质包，
        和二代卡背互换一样改编号放进目标；Y 引用、目标不会加载的闪卡特效贴图包并进来。"""
        mf = thirdmod.load_mod(self.sw.mods_dir, b)
        got = thirdmod.sleeve_asset(mf) if mf else None
        raw = thirdmod.read_mod_asset(self.sw.mods_dir, b, got[1]) if got else None
        na = f'Sleeve/Materials/sleeve_{a}_M'
        if raw is None:
            self.count('failed')
            self.sw._note_failed(grp, f'卡背 Mod {b[len(thirdmod.MOD_PREFIX):]} 不见了，没有换')
            return
        if na not in self.rows:
            self.count('no_target')
            return
        nb = got[0]
        y = sleeve_id_of(nb)
        self.mem_srcs[(a, nb)] = raw
        self.src_ids[(a, nb)] = y
        self._put(a, b, nb, na, grp, self._shared(nb, na, y) if y != a and nb in self.rows else [])

    # ---------------------------------------------------------------- 卡背
    def _sleeve(self, a, b, grp):
        """卡背：整个材质包（主贴图、动态卡背的遮罩和特效设置）换成来源卡背的，包里的编号改成目标的；
        来源引用、目标不会加载的共享特效贴图（Card/Common/Foil/…）并进来（2026-12-01 加的）。"""
        tid, fx_merge = b, []
        if sleeve1.is_classic(b):
            # 一代卡背：借一个卡背材质包当底子（目标是静态的就用它自己），主贴图换成一代图案（见 _fit_item）；
            # 豪华卡背（有动态效果）借二代动态卡背当底子，用到的闪卡贴图包并进来，材质参数改成一代的
            pack = self.sw.sleeve1
            if not pack or b[len(sleeve1.PREFIX):] not in pack.items:
                self.count('no_target')
                return
            fxd = pack.fx(b)
            tid = self.sw._sleeve_template(a, self.rows, anim=bool(fxd))
            if fxd:
                self.sleeve_fx[(a, b)], fx_merge = self.sw._sleeve_fx_plan(fxd, self.rows)
        nb, na = f'Sleeve/Materials/sleeve_{tid}_M', f'Sleeve/Materials/sleeve_{a}_M'
        if nb in self.rows and na in self.rows:
            self._put(a, b, nb, na, grp, (self._shared(nb, na, tid) if tid != a and not fx_merge else []) + fx_merge)
        else:
            self.count('no_target')

    # ---------------------------------------------------------------- 主战者、主页插画
    def _skin(self, a, b, parts, grp):
        rows = self.rows
        frames = frame_native(self.lsm.get(a), self.lsm.get(b), parts)
        bound, model = model_bound(rows, self.deps, b)
        hb = None                   # 主页插画从哪个编号取（来源皮肤自己没有时）
        if parts != ('home',) and wants(parts, 'home') and HOME_PREFAB + a in rows:
            hb = self.sw._home_source(rows, b, self.lsm, self.him_ids)
        other_home = bool(hb and hb != b)
        for nb in sorted(self.skin_by_id.get(b, ())):
            if other_home and HOME_ASSET.search(nb):
                continue
            na = rep(nb, b, a)
            if BASE_ID_ASSET.search(nb):
                if wants(parts, 'evolve'):
                    self.count('native')     # 进化特效按 BaseSkinId 直接加载来源皮肤的原生资源
            elif frames and na not in rows and FRAME_ASSET.search(nb):
                self.count('native_frame')   # 战斗边框/进化点框同样直接用来源的
            elif nb in bound:
                # 模型自己的进化时间轴、时间轴里生成的特效：跟着模型走，并进模型的主文件
                if wants(parts, 'model') and rep(model, b, a) in rows:
                    self.merges.setdefault((a, model), []).append(nb)
                    self.count('merged')
                elif na in rows:
                    self.count('excluded')
            elif not wants(parts, categorize(nb)):
                if na in rows:
                    self.count('excluded')   # 用户选择不替换这一部分
            elif na not in rows:
                self.count('no_target')      # 原皮肤没有的来源资源，无法替换
            else:
                self._put(a, b, nb, na, grp, self._shared(nb, na, b))
        if other_home:
            # 主页语音包也要跟着换（2026-12-09：主页索引不收 sound/，插画换成了来源的，语音包还是原来的）
            for nb in sorted(self.home_by_id.get(hb, ())) + self.sw._home_bank_files(rows, hb):
                na = rep(nb, hb, a)
                if na in rows:
                    self._put(a, hb, nb, na, grp, self._shared(nb, na, hb))
                else:
                    self.count('no_target')


def _ahead(fn, items, workers):
    """按顺序给出 (每一项, fn(这一项))，用几个线程提前算后面几项（最多多留 workers 份结果，不会把来源全堆进内存）。"""
    if workers <= 1 or os.name != 'nt':          # 手机内存小，不提前读
        for x in items:
            yield x, fn(x)
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        waiting = deque()
        try:
            for x in items:
                waiting.append((x, pool.submit(fn, x)))
                if len(waiting) > workers:
                    x, fut = waiting.popleft()
                    yield x, fut.result()
            while waiting:
                x, fut = waiting.popleft()
                yield x, fut.result()
        finally:
            for _x, fut in waiting:
                fut.cancel()


class SwapBuilder:
    """按计划生成内容。hold(序号, 结果)：决定结果留在内存、暂存到硬盘还是只进缓存。"""

    def __init__(self, sw, plan, hold, progress, cancel):
        self.sw, self.plan, self.hold, self.progress, self.cancel = sw, plan, hold, progress, cancel
        self.total = len(plan.items) + 1
        self.cab_maps = {}          # A -> {来源 CAB 名: 改成的名字}
        self.srcs = {}              # 留在内存里的来源内容和本次读取的摘要
        self.embeds = {}            # (A, 来源资源名) -> [(依赖包名, 内容[, 不改 CAB 名])]
        self.results = {}
        self.videos, self._video_pool = {}, None      # 还在后台编码的视频：序号 → future

    def tell(self, done, text):
        if self.progress:
            self.progress(done, self.total, text)

    def source(self, a, nb):
        d = self.plan.mem_srcs.get((a, nb))            # 第三方 Mod 的是读取函数，卡背 Mod 是现成的内容
        if d is None:
            row = self.plan.rows.get(nb)
            return self.sw._read_orig(row) if row is not None else None
        return d() if callable(d) else d

    @staticmethod
    def _workers(most=4):
        """换皮同时处理几项：每项大约要几百 MB，内存少时少做几个。"""
        n = min(most, max(1, (os.cpu_count() or 2) // 2))
        free = _free_mem_gb()
        return max(1, min(n, int(free))) if free else n

    @staticmethod
    def _cabs(data):
        return bundle_cabs(data) if data and data[:7] == b'UnityFS' else ()

    def _add_cabs(self, a, cabs):
        for cab in cabs:
            self.cab_maps.setdefault(a, {})[cab] = 'CAB-' + hashlib.md5(f'{cab}>{a}'.encode()).hexdigest()

    def load(self):
        """先全部过一遍（来源和目标都按原始内容）：改名表要先收齐。
        2026-12-20：以前把所有来源都留在内存里，换的皮肤越多占得越多；现在只留前 SRC_KEEP 这么多，其余的用到时再读。"""
        kept = 0

        def read(item):
            _check(self.cancel)
            data = self.source(item[0], item[2])
            # 读 CAB 名和查生成缓存用同一份摘要，仅在保留原始不可变字节时复用。
            if isinstance(data, bytes) and data[:7] == b'UnityFS':
                digest = hashlib.sha1(data).digest()
                return data, digest, bundle_cabs(data, digest=digest)
            return data, None, self._cabs(data)
        # 读到的 bytes 没有循环引用。真正解包时由 watch_unitypy 按解包量触发回收。
        for (a, _b, nb, _na), (data, digest, cabs) in _ahead(read, self.plan.items, self._workers()):
            _check(self.cancel)
            self.tell(0, f'读取 {os.path.basename(nb)}')
            self._add_cabs(a, cabs)
            if data is None or kept + len(data) <= SRC_KEEP:
                self.srcs[(a, nb)] = (data, digest)
                kept += len(data or b'')
        # 要并进模型的来源依赖包（改名规则和其它来源包一致，模型里对它们的引用才对得上）
        for (a, model), names in self.plan.merges.items():
            got = self.embeds[(a, model)] = []
            for nb in names:
                data = self.source(a, nb)
                if not data or data[:7] != b'UnityFS':
                    self.plan.count('skipped')
                    self.sw._inc_note_skip(f'skin:{a}')
                    continue
                self._add_cabs(a, self._cabs(data))
                got.append((nb, data))
        for (a, nb), names in self.plan.shares.items():
            for dn in names:
                data = self.source(a, dn)
                if data and data[:7] == b'UnityFS':
                    self.embeds.setdefault((a, nb), []).append((dn, data, True))
                else:
                    # 要并进来的共享包读不到（没下载）：结果取决于下载状态，这组下次也重做
                    k0 = next((i for i, x in enumerate(self.plan.items) if x[0] == a and x[2] == nb), None)
                    self.sw._inc_note_skip(f'skin:{a}' if k0 is None else self.plan.groups[k0])

    def _fit(self, *args):
        _check(self.cancel)
        args = list(args)
        if callable(args[6]):
            args[6] = args[6]()
            if args[6] is None:
                return None, [f'跳过（来源读不到了）：{args[4]}'], {'skipped': 1}
        n = len(args[6])
        try:
            with memuse.gate.room(0.6, functools.partial(_check, self.cancel)):      # 内存不够时等前面的做完
                return self.sw._fit_item(*args)
        finally:
            args[6] = None
            memuse.done(n * 3)          # 贴图解开后比文件大得多

    def _look_up(self, k):
        """第 k 项：没法做的、缓存里有的直接记进 results，返回 None；要生成的返回 (缓存键, _fit 的参数, 是不是视频)。"""
        a, b, nb, na = self.plan.items[k]
        held = self.srcs.pop((a, nb), None)     # 几个线程同时查：一次取走，不能先看有没有再取
        late = held is None
        data, digest = (self.source(a, nb), None) if late else held
        dst = self.plan.rows[na]
        if data is None:
            self.results[k] = (None, [f'跳过（来源未下载）：{nb}'], {'skipped': 1})
            return None
        if not self.sw._file_ok(dst):
            self.results[k] = (None, [f'跳过（原皮肤这项没下载）：{na}'], {'skipped': 1})
            return None
        emb = self.embeds.get((a, nb), [])
        keep_voice = nb.startswith(HOME_PREFAB) and self.sw.home_voice_borrow(a, b, self.plan.rows)
        b_eff = self.plan.src_ids.get((a, nb), b)
        key = self.sw._fit_key(a, b_eff, nb, na, dst, data, self.cab_maps.get(a, {}), [e[1] for e in emb], keep_voice, digest)
        hit = self.sw._cache_get(key)
        if hit is not None:
            self.results[k] = self.hold(k, hit)
            return None
        args = (k, self.total, a, b_eff, nb, na, functools.partial(self.source, a, nb) if late else data, dst,
                self.cab_maps, emb, self.progress, self.cancel, keep_voice)
        return key, args, data[:4] == b'CRID'

    def _make(self, k, key, args):
        """生成一项并存进缓存（都在工作线程里做），返回要留下的结果。"""
        res = self._fit(*args)
        self.sw._cache_put(key, res)
        return self.hold(k, res)

    def run(self, wait=True):
        """返回 {序号: 结果}。wait=False：视频还没编码完也先返回其余的，视频由调用方之后用 finish_videos 取，用完要 close。"""
        todo = []
        self._video_pool = ThreadPoolExecutor(max_workers=2)    # 视频编码一开始就放到后台线程，和模型包处理全程并行
        done = False
        try:
            for k, job in _ahead(self._look_up, range(len(self.plan.items)), self._workers()):
                if job is None:
                    continue
                key, args, video = job
                if video:
                    self.videos[k] = self._video_pool.submit(self._make, k, key, args)
                else:
                    todo.append((k, key, args))
                job = args = None
            generated = bool(todo or self.videos)
            self._run_items(todo)
            if wait:
                self.finish_videos()
            done = True
        finally:
            if wait or not done:
                self.close()
            shutdown_pool()
        self.srcs = self.embeds = None
        if generated:
            memuse.done(memuse.STEP)                 # 刚生成过大图才要求全量回收，缓存命中只读了 bytes
        return self.results

    def finish_videos(self):
        """等视频编码完，返回它们的 {序号: 结果}。"""
        out = {}
        while self.videos:
            k = next(iter(self.videos))
            self.tell(len(self.plan.items) - 1, '等待视频编码完成…')
            out[k] = self.results[k] = self.videos[k].result()
            del self.videos[k]
        return out

    def close(self):
        if self._video_pool is not None:
            self._video_pool.shutdown(wait=True, cancel_futures=True)
            self._video_pool = None

    def _run_items(self, todo):
        """生成 todo（做完就清空，来源内容跟着放掉）。"""
        workers = self._workers(8 if getattr(self.sw, '_classic_pool', None) is not None else 4)      # 有子进程分担
        items = self.plan.items
        if len(todo) <= 1 or workers <= 1:
            for k, key, args in todo:
                _check(self.cancel)
                self.tell(k, items[k][3])
                self.results[k] = self._make(k, key, args)
            return
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {pool.submit(self._make, *job): job[0] for job in todo}
            todo.clear()
            try:
                for n, fut in enumerate(as_completed(list(pending)), 1):
                    _check(self.cancel)
                    k = pending.pop(fut)
                    self.results[k] = fut.result()
                    del fut
                    self.tell(min(n, max(0, self.total - 1)), items[k][3])
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)       # 取消或出错：还没开始的不做了
                raise
