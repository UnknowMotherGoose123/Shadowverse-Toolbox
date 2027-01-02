"""SkinSwapper 的一部分：一次替换从头到尾的各个阶段（2026-12-21 把 400 多行的 _apply_inner 按阶段拆开）。

    _run_generate       生成换皮的文件（计算、加密）
    _run_classic        一代主战者，并给写出的文件归组
    _run_extras         自定义卡面、联动风格、战场背景
    _run_master         改写主数据，写报告
    _run_guard          增量替换的防漏改检查（最后一个能取消、能退回整套的地方）
    _run_code           游戏代码补丁（卡面异画、暗金框、记牌器……）
    _run_park_title     乐园小人、登录界面的代码补丁
    _run_write          写进游戏目录、还原不再替换的文件
    _run_save_state     存状态记录（中途出错也要存，不然以后没法还原）

各阶段共用的数据放在 _Run 里，不再靠一长串局部变量。外层（取消、增量的取舍、临时设置的恢复）在 core_apply。"""
import copy
from concurrent.futures import ThreadPoolExecutor

from . import procwatch

from .core_base import (_each, _GroupLog, _inc_guard, APPLY_LOGIC, classic, CLASSIC_VSIMG_ADJ, CUSTOM_VER, filememo, fit_size,
    FOIL_SCENE_LABELS, gamefs, is_skin_asset, LSM_COLS_FIX, MASTER_NAME, memuse, NeedFull, norm_custom_cards,
    norm_foil_scenes, os, parkpatch, sha1, short, sleeve1, SLEEVE_PARTS, stagemod, swap_record, time,
    titlescreen, wants, xor_file, xstyle)


class _Run:
    """一次替换用到的数据。每一项都有初值：前面的阶段出错时，收尾存状态也读得到
    （2026-12-21 修：以前收尾用到还没赋值的局部变量，真正的错误被 UnboundLocalError 盖住、状态也没存上）。"""

    def __init__(self, swaps, sel, progress, only, keep, prev):
        self.swaps = swaps              # 完整生效的方案（主数据、代码补丁按它算）
        self.sel = sel                  # 这次要重新生成文件的部分
        self.progress = progress
        self.only = only                # None = 整套；否则是选中的组
        self.keep = keep                # 没选中、原样保留的文件记录
        self.prev = prev                # 上次的状态记录
        self.rows = {}                  # 资源索引
        self.report = []
        self.stats = {'changed': 0, 'skipped': 0, 'failed': 0, 'too_big': 0, 'labels': 0, 'no_target': 0, 'native': 0}
        self.total = 1
        self.files = {}                 # 哈希 → (资源名, 加密好的内容)：这次要写进游戏的
        self.groups = None              # 哈希 → 组（写进状态记录，下次可以只替换某一组）
        self.contrib = {}               # 哈希 → 写过它的所有组
        self.user_targets = set()
        self.donors = []                # 一代主战者借用的普通皮肤底子
        self.sel_donors = []
        self.donor_models = {}
        self.early_vs = {}
        self.frame_slots = None
        self.hosts = {}                 # 另外加的边框图放在哪些小头像包里 {皮肤: [六个编号]}
        self.classic_done = []
        self.kept = []                  # 部分替换时没重做的一代主战者
        self.mrow = None                # 主数据在资源索引里的那一行
        self.foil_left = False          # 当成原版的主数据里留着以前的卡面异画（取不到官方原版），见 _run_master
        # 游戏代码补丁
        self.foil_scenes = ()
        self.evo_ids = []
        self.zevo = False
        self.code_ok = False
        self.code_rec = {}              # 改了哪些代码文件（还原用）
        # 写进去的文件
        self.written = {}
        self.fresh = []

    def tell(self, text, last=1):
        if self.progress:
            self.progress(max(0, self.total - last), self.total, text)


class RunMixin:
    def _apply_inner(self, swaps, sel, progress, only, keep, prev):
        """swaps：完整生效的方案（主数据、代码补丁按它算）；sel：这次要重新生成文件的部分。"""
        r = _Run(swaps, sel, progress, only, keep, prev)
        self._stage_swap_skipped, self._stage_swap_rows = [], 0
        if self.meta_status()['broken']:
            raise RuntimeError('游戏的资源索引现在处于被重置的状态，请先在顶部点“一键恢复”，再进行替换')
        self.backup_meta_if_healthy()
        r.rows = self._rows()
        os.makedirs(self.backup_dir, exist_ok=True)
        self._generate_resources(r)
        r.mrow = r.rows.get(MASTER_NAME)
        self._vsown_ids = []
        self._cancel_point()
        r.tell('改写主数据（名字、字幕、演出设置）…')
        self._run_master(r)
        self._report_missing_xstyles(r)
        self._run_guard(r)

        # 写入：先备份原文件，再原子替换。之后不能再取消（2026-12-21）
        self._cancel_close()
        r.tell('写入游戏文件…')
        try:
            self._run_code(r)
            self._run_park_title(r)
            self._phone_sync()
            self._run_write(r)
        finally:
            self._run_save_state(r)
        self._run_summary(r)
        self.last_stats = r.stats
        return r.stats['changed'], r.report

    def _generate_resources(self, r):
        """全量替换时并行计算相互独立的资源，保持原有合并次序。"""
        parallel = (r.only is None and os.name == 'nt' and (self.stages or self.custom_cards or self.card_style)
                    and (os.cpu_count() or 1) >= 8 and (memuse.free_gb() or 0) >= memuse.gate.RESERVE + 5)
        with ThreadPoolExecutor(max_workers=4) as pool:
            stage = pool.submit(self._extra_batch, r.rows, 'stage') if parallel and self.stages and r.sel else None
            cards = styles = None
            late = []
            try:
                self._run_generate(r, late, pool)
                self._cancel_point()
                # 首次生成时先让战场背景释放大图，再和剩余模型并行做卡面。原有线程数不变。
                if parallel and self.classic:
                    cold = self._classic_stale()
                    if not cold or (stage is not None and self._classic_pool is not None):
                        wait_for = stage if cold else None
                        if self.custom_cards:
                            cards = pool.submit(self._prepare_cards, r.rows, 'cards', wait_for)
                        if self.card_style:
                            styles = pool.submit(self._prepare_cards, r.rows, 'styles', wait_for)
                self._run_classic(r)
                self._run_extras(r, stage, cards, styles)
                # 视频编码最久（一段十几秒），别的都用不到它的结果：放在后台，最后才等
                for build in late:
                    self._cancel_point()
                    self._absorb(r, build.plan.items, build.finish_videos(), build.plan.groups)
            except BaseException:
                for f in (stage, cards, styles):
                    if f is not None:
                        f.cancel()
                for f in (r.early_vs or {}).values():
                    if hasattr(f, 'cancel'):
                        f.cancel()
                cpool = getattr(self, '_classic_pool', None)
                if cpool is not None:
                    self._classic_pool = None
                    procwatch.kill(cpool)
                raise
            finally:
                for build in late:
                    build.close()
        self._cache_prune()

    def _prepare_cards(self, rows, kind, wait_for):
        if wait_for is not None:
            wait_for.result()
            self._cancel_point()
            if (memuse.free_gb() or 0) < memuse.gate.RESERVE + 2:
                return None   # 并行期间余量不足，交回主流程按顺序做
        return self._extra_batch(rows, kind)

    def _extra_batch(self, rows, kind):
        worker = copy.copy(self)
        worker._inc_skip, worker._failed = set(), {}
        worker._inc_missing = {} if getattr(self, '_inc_missing', None) is not None else None
        files, groups, stats, report = memuse.Files(self._spool_dir()), _GroupLog(), {}, []
        build = {'cards': worker._custom_card_files, 'stage': worker._stage_files, 'styles': worker._xstyle_files}[kind]
        result = build(rows, files, groups, stats, report)
        if kind == 'cards':
            worker._cancel_point()
            worker._custom_card_voices(rows, files, groups, stats, report)
        return files, groups, stats, report, worker._inc_skip, worker._failed, worker._inc_missing, result

    def _merge_extra(self, r, future):
        batch, owners, counts, notes, skip, failed, missing, result = future.result()
        for h, pair in batch.items():
            r.files[h], r.groups[h] = pair, owners[h]
        if isinstance(r.groups, _GroupLog):
            # 多张卡可能共用同一份资源，增量更新还要知道之前写入过的组。
            for h, contributors in owners.contrib.items():
                r.groups.contrib.setdefault(h, set()).update(contributors)
        for key, count in counts.items():
            r.stats[key] = r.stats.get(key, 0) + count
        r.report.extend(notes)
        self._inc_skip.update(skip)
        for group, why in failed.items():
            self._failed.setdefault(group, why)
        for group, names in (missing or {}).items():
            self._inc_missing.setdefault(group, set()).update(names)
        return result

    def _run_generate(self, r, late, pool):
        """生成换皮的文件。late：见 _compute，还没编码完的视频留到最后。pool：后台线程，用完由调用方等它做完。"""
        swaps, sel, only, rows, stats = r.swaps, r.sel, r.only, r.rows, r.stats
        # 普通换皮包含主战者模型的目标，一代主战者整个让出来；只换了一部分（比如只换「对战立绘」用二代原生的开战立绘，
        # 2026-12-01 让一代的巴巴洛丝兼容二代的巴巴洛丝的开战立绘）时一代照常做，只跳过那几部分
        r.user_targets = user_targets = {a for a, _, parts in swaps if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
        self._classic_yield = self._classic_yields(swaps)
        r.donors = donors = self._classic_donor_swaps(user_targets)
        r.sel_donors = sel_donors = donors if only is None else [d for d in donors if f'skin:{d[0]}' in only]
        self._plan_groups = []
        self._classic_pool = self._classic_prewarm(only)
        if self._classic_pool is not None:
            pool.submit(self._ui_frame_template, rows, 'medal')      # 一代主战者要用的默认边框，约 1 秒，趁换皮时先算好
            if only is None and (sel or sel_donors):
                r.early_vs = self._early_vs(rows, user_targets, pool)
        plan, results, r.total = self._compute(sel + sel_donors, rows, stats, r.progress, self._apply_cancel, late=late)
        self._cancel_point()
        plan_groups = getattr(self, '_plan_groups', [])
        r.groups = _GroupLog()                   # contrib 记下所有写过它的组

        # 借来的模型包（一代骨骼写在它上面）：{A: (底子 ID, 明文 或 None)}
        r.donor_models = self._classic_donor_models(plan, results, donors)
        r.files = memuse.Files(self._spool_dir(), elastic=True)       # 取内容要用 memuse.data()
        self._absorb(r, plan, results, plan_groups)

    def _absorb(self, r, plan, results, plan_groups):
        """算好的换皮内容按游戏的规则加密，放进 r.files，记下每个文件属于哪一组。"""
        rows, report, stats, files, groups = r.rows, r.report, r.stats, r.files, r.groups
        parts_of = r.sel + r.sel_donors
        ks = [k for k in sorted(results) if results[k][0] is not None]
        sealed, sp = {}, memuse.Spool(self._spool_dir(), elastic=True)
        while ks:                       # 一批一批加密，加密完就丢掉明文（以前两份都留到最后，内存多一倍）
            part, ks = ks[:32], ks[32:]
            sealed.update(zip(part, _each(lambda k: sp.hold(xor_file(memuse.data(results[k][0]), rows[plan[k][3]]['e'])), part)))
            for k in part:
                results[k] = (True,) + tuple(results[k][1:])
        for k in sorted(results):
            a, b, nb, na = plan[k]
            fitted, notes, add = results[k]
            report.extend(notes)
            for sk, v in add.items():
                stats[sk] = stats.get(sk, 0) + v
            if any(add.get(x) for x in ('skipped', 'failed', 'too_big', 'kept_voice', 'kept', 'degraded')):
                # 结果取决于下载状态 / 偶发失败：这组下次一键替换也重做（增量替换）
                g = plan_groups[k] if k < len(plan_groups) else self.group_of(
                    a, next((p for x, y, p in parts_of if x == a and y == b), None))
                self._inc_skip.add(g)
                if any(add.get(x) for x in ('failed', 'too_big', 'kept_voice', 'kept')):      # 后两种：语音没换成、保持原来的
                    self._note_failed(g, notes[-1] if notes else short(na))
            if fitted is not None:
                dst = rows[na]
                files[dst['h']] = (na, sealed.pop(k))
                if k < len(plan_groups):
                    groups[dst['h']] = plan_groups[k]
                else:
                    parts = next((p for x, y, p in parts_of if x == a and y == b), None)
                    groups[dst['h']] = self.group_of(a, parts)

    def _run_classic(self, r):
        """一代主战者（部分替换时只重做选中的），然后给还没有归组的文件归组。"""
        rows, files, groups, only = r.rows, r.files, r.groups, r.only
        frame_groups = {}
        r.frame_slots = self._classic_frame_slots(rows, r.user_targets, r.swaps)
        r.hosts = self.classic_hosts_plan(rows, self._classic_pairs(r.user_targets), r.swaps)
        kept = []
        before_classic = dict(files)
        self._cancel_point()

        def make():
            return self._classic_files(rows, r.user_targets, files, r.stats, r.report, r.progress, r.total,
                                       r.donor_models, r.frame_slots, frame_groups, hosts=r.hosts, early=r.early_vs)
        if only is None:
            classic_done = make()
        else:
            all_classic = list(self.classic or [])
            orig_classic = self.classic
            self.classic = part_classic = [x for x in all_classic if f'skin:{x[0]}' in only]
            try:
                classic_done = make()
            finally:
                if self.classic is part_classic:     # 期间界面改了一代主战者方案：用新的，别恢复成旧的
                    self.classic = orig_classic
            r.kept = kept = [x for x in (r.prev.get('classic') or []) if f'skin:{x[0]}' not in only]
            classic_done = kept + list(classic_done)
        r.classic_done = classic_done
        new_classic = [x for x in classic_done if x not in kept]
        for h, (na, _) in files.items():
            if h not in groups or before_classic.get(h) is not files[h]:
                if h in frame_groups:
                    g = frame_groups[h]
                else:
                    a = next((str(x[0]) for x in new_classic if is_skin_asset(na, str(x[0]))), None)
                    a = a or next((str(x[0]) for x in classic_done if is_skin_asset(na, str(x[0]))), None)
                    g = f'skin:{a}' if a else None
                if h not in groups:
                    groups[h] = g
                else:
                    groups.touch(h, g)       # 一代写在了别的项生成的包上（借来的底子模型等）

    def _run_extras(self, r, stage=None, cards=None, styles=None):
        """自定义卡面、联动风格、战场背景。"""
        rows, files, groups, stats, report = r.rows, r.files, r.groups, r.stats, r.report
        if cards is not None and not cards.done():
            r.tell('正在生成自定义卡面…')
        if cards is None or cards.result() is None:
            self._custom_card_files(rows, files, groups, stats, report, r.progress, r.total)
            self._custom_card_voices(rows, files, groups, stats, report)
        else:
            self._merge_extra(r, cards)
        before_x = dict(files)
        if self.card_style:
            r.tell('卡牌风格：准备要写的文件…')
        active = (self._merge_extra(r, styles) if styles is not None and styles.result() is not None
                  else self._xstyle_files(rows, files, groups, stats, report))
        # 校正引用必须看到自定义卡面和联动风格合并后的最终贴图。
        if active:
            n_fix = self._xstyle_fix_tex_refs(files, rows)
            if n_fix:
                report.append(f'卡牌风格：{n_fix} 个闪卡材质的卡面主图已对上卡图包里的贴图')
        for h in files:
            if before_x.get(h) is not files[h]:
                groups.touch(h, 'cards')     # 联动风格写的、或校正过卡面引用的（可能是别的项生成的材质）
        if stage is None:
            self._stage_files(rows, files, groups, stats, report, r.progress, r.total)
        else:
            if not stage.done():
                r.tell('正在生成战场背景…')
            self._merge_extra(r, stage)
        for a, b, _ in (r.donors if r.only is None else r.sel_donors):
            report.append(f'一代主战者：{self._skin_label(a)} 是特殊皮肤，模型借用了普通皮肤 {self._skin_label(b)} 的底子，'
                          f'进化和超进化改用通用效果')

    def _run_master(self, r):
        """主数据：字幕/名字 + 让原皮肤按来源的豪华进化方式演出（BaseSkinId/SkinType），保持文件大小不变。"""
        mdata = self._read_orig(r.mrow) if r.mrow else None
        if not mdata:
            return
        out, n_labels, n_evo = self._rewrite_master(mdata, r.swaps + r.donors, r.classic_done, r.donors, r.frame_slots)
        # 当成原版的这份早就是改过的（记录丢过，又取不到官方原版）：要改的里面都有了，算出来没有变化。
        # 照样写一遍、记下来，不然靠主数据生效的代码补丁会一起跳过，卡面只剩卡框（2026-12-30）
        changed = not self._verify(r.mrow, xor_file(mdata, r.mrow['e']))
        r.foil_left = changed and self._foil_left(mdata)
        again = changed and not (n_labels or n_evo) and (r.foil_left or self._master_wanted(r))
        fitted = fit_size('master', out, r.mrow['l']) if n_labels or n_evo or again else None
        if fitted is not None:
            r.files[r.mrow['h']] = (MASTER_NAME, xor_file(fitted, r.mrow['e']))
            r.stats['labels'] = n_labels
            r.stats['evolve'] = n_evo
            self._report_master(r.report, bool(n_evo and r.swaps))
            if r.foil_left:
                r.report.append('卡面：以前替换过的动态异画还留在主数据里，没取到官方原版，这些卡会继续显示成异画')
        else:
            self._vsown_ids = []
            if n_labels or n_evo:
                r.report.append('主数据：改完后放不下，跳过字幕与进化演出设置')
        for t, why in getattr(self, '_stage_swap_skipped', None) or []:
            r.report.append(f'场景互换：{t} 号场地没换（{why}）')
            self._note_failed(f'stageswap:{t}', why)

    def _master_wanted(self, r):
        """这次的设置里有没有靠主数据生效的（主战者的名字、字幕不算：不影响代码补丁）。"""
        return bool(self.card_art or self.card_faces or self.card_style or self.names or self.card_setfx or self.frame_gold
                    or self.stage_swaps or self.avatar or self.home_voice_map(r.swaps, r.rows))

    def _report_master(self, report, evolve):
        """主数据写成功后，报告里各写一行这次换了什么。"""
        if evolve:
            report.append('主数据：已让原皮肤按来源皮肤的方式加载进化演出/战斗边框/进化点插图，并同步立绘摆放位置')
        if self.card_art and self._can_card_art():
            report.append(f'卡面：{len(self.card_art)} 张卡显示成动态异画（普通版和闪卡版都换）')
            if self.quiet_effective():
                report.append(f'卡面：其中 {len(self.quiet_effective())} 张关掉了入场立绘演出')
        # 2026-12-11：只算真正生效的。联动风格（811xxxxx 编号，xstyle.looks_like_xstyle）没写进去的（缺数据包、手机版不提供、
        # 同一张卡以动态异画/自定义卡面为准）不算，以前把它们也算进来，缺包时报告还说换成了。
        x_eff = self.xstyles_effective()
        n_style = sum(1 for c, s in (self.card_style or {}).items()
                      if not xstyle.looks_like_xstyle(s) or int(c) in x_eff)
        if n_style:
            report.append(f'卡牌风格：{n_style} 张卡换成了指定的风格')
        if self.names:
            report.append(f'卡牌改名：{len(self.names)} 张卡的卡名已改')
        if self.avatar and getattr(self, '_avatar_rows', 0):
            report.append(f'乐园小人：{getattr(self, "_avatar_rows", 0)} 处装扮显示成了别的模型')
        if self.frame_gold and getattr(self, '_gold_rows', 0):
            report.append('暗金卡框：已让有暗金框版本的卡显示官方暗金框（其它卡保持默认）')
        if self.faces_effective():
            report.append(f'卡面互换：{len(self.faces_effective())} 张卡显示成了别的卡的卡面'
                          + (f'，其中 {self._face_names} 张名字也换了' if getattr(self, '_face_names', 0) else ''))
        for a, b in getattr(self, 'faces_skipped', []):
            report.append(f'卡面互换：{a} 是随从（有进化后的卡面），{b} 没有进化卡面，这组跳过了')
        if getattr(self, '_stage_swap_rows', 0):
            report.append(f'场景互换：{len(self.stage_swaps) - len(self._stage_swap_skipped)} 个场地换成了别的场景'
                          '（对战时加载来源场景，开场演出、场景音效一起换）')

    def _report_missing_xstyles(self, r):
        # 2026-12-11：选了联动风格但没下载数据包的卡，替换时只能保持原版。哪怕这次主数据没改，也要告诉用户。
        x_miss = self.xstyles_missing()
        if not x_miss:
            return
        try:
            x_lab = self._labels(r.rows)[0]
        except Exception:
            x_lab = {}         # 只是报告里的卡名，读不到就写卡 ID，别因此让替换失败
        x_names = '、'.join(str(x_lab.get(f'CN_{c}') or c) for c in x_miss)
        # 复核 2026-12-11：数据包下载过、但版本旧没有这个风格时也会走到这里，不能一律说「还没有下载」
        if xstyle.available():
            r.report.append(f'卡牌风格：{x_names} 选的是联动风格，但现有的联动风格数据包里没有这些风格，这次保持原版；'
                          f'到「卡牌风格」页重新下载最新的数据包，下载好后再点「一键替换」')
        else:
            r.report.append(f'卡牌风格：{x_names} 选的是联动风格，但还没有下载联动风格数据包，这次保持原版；'
                          f'到「卡牌风格」页点「下载联动风格数据包」，下载好后再点「一键替换」')

    def _run_guard(self, r):
        """增量替换的防漏改：这次生成的文件也属于没选中的组（多项共用一个文件、新加的项写到了别的项的文件上）→ 退回整套。"""
        self._inc_contrib = r.contrib = contrib = {h: set(v) for h, v in r.groups.contrib.items()}
        if r.mrow and r.mrow['h'] in r.files:
            contrib[r.mrow['h']] = {'master'}
        if r.only is not None and _inc_guard():
            clash = sorted(short(r.keep[h].get('name', h)) for h in r.files if h in r.keep)
            extra = sorted({g for h in r.files for g in contrib.get(h, ()) if g != 'master' and g not in r.only})
            if clash or extra:
                raise NeedFull('这次要改的文件也属于没改的项（' + '、'.join((clash + extra)[:4]) + '），只重做一部分会漏改')

    def _run_code(self, r):
        """游戏代码补丁：这次的设置要不要改代码、要不要把上次的补丁摘掉，然后打补丁。"""
        report = r.report
        card_code = self.uses_foil_code() or r.foil_left
        home_voice = self.home_voice_map(r.swaps, r.rows)
        gold_code = bool(self.frame_gold and self._can_gold() and getattr(self, '_gold_rows', 0))
        foil_scenes = norm_foil_scenes(self.foil_scenes)
        if foil_scenes and not self._can_foil():
            # 手机国际服没有 GameAssembly.dll 可改（界面上已灰掉），配置里带着别处的设置时直接忽略
            self.log('普卡显示为闪卡：手机国际服暂不支持，这次没有生效')
            foil_scenes = ()
        has_master = MASTER_NAME in {n for n, _ in r.files.values()} and not (r.mrow and r.mrow['h'] in self._stuck)
        r.foil_scenes = foil_scenes
        r.evo_ids = evo_ids = self.evo1_ids(r.swaps, r.classic_done)
        # 一代主战者「进化后立绘」（圣辉女剑士进化后面罩抬起，2026-12-08）：装了这种一代主战者才改游戏代码
        r.zevo = zevo = self.classic_zevo_wanted(r.classic_done)
        diag = bool(self.diag_battle) and not self.is_intl()
        diag_off = not diag and not self.is_intl() and self.diag_applied()     # 关掉后要把打过的诊断补丁摘掉
        tracker = self.tracker_wanted()
        trk_off = not tracker and not self.is_intl() and (self.tracker_applied() or self.tracker_outdated())
        vsown = [] if self.is_intl() or not has_master else list(getattr(self, '_vsown_ids', None) or [])
        done = {str(x[0]) for x in r.classic_done}
        frames = {a: hs for a, hs in r.hosts.items() if a in done} if has_master and not self.is_intl() else {}
        want_code = (((card_code or home_voice or gold_code) and has_master) or foil_scenes or evo_ids or diag or zevo
                     or vsown or tracker or frames)
        if want_code or (not self.is_intl() and (self.park_rules() or self.title_code())):
            self._phone_seed(report)
        else:
            # 只换皮、不改游戏代码时也查一遍：游戏更新了安装包、旧代码被旧版工具抬过版本号的话一进游戏就闪退，
            # 和这次换了什么无关。打开工具时游戏正开着会跳过那次检查（server._fix_phone_stale_code），这里补上（2026-12-17）
            self._phone_fix_stale(report)
        # 上次打过「进化后立绘」补丁、这次不要了（那位一代主战者换下来了）：也要走一遍把它摘掉
        zevo_off = not zevo and not self.is_intl() and bool(self.state.get('classic_zevo'))
        zevo_off = zevo_off or (not frames and not self.is_intl() and bool(self.state.get('classic_hosts')))     # 加边框的也一样
        vsown_off = not vsown and not self.is_intl() and bool(self.state.get('vsown'))   # 名单清空了：把补丁摘掉
        if not (want_code or diag_off or zevo_off or vsown_off or trk_off):
            return
        # 卡面异画的人物动画按卡 ID 加载：改游戏代码让普通卡按主数据里的映射去找异画的动画；
        # 主页插画的语音包按插画 ID 加载：同一张映射表，让没有语音的插画去加载来源插画的语音包；
        # 暗金卡框：战场上只按 StyleId 查表改成带 CardId 校验，阻止未装备风格的普通卡变暗金框；
        # 普卡变闪卡：仅拦截指定场景的视觉展示与全金卡组牌堆特效，不动抽卡包与合成数据
        patch = self._code_patch()
        r.code_rec, bad, skipped = filememo.call(
            patch.__name__ + '.apply', patch.apply, self.data_dir,
            card=bool(card_code and has_master),
            home=bool(home_voice and has_master),
            frame_gold=bool(gold_code and has_master),
            foil_scenes=foil_scenes,
            # 进化卡牌位置、诊断、进化后立绘只有国服的补丁有；国际服的 apply 不认这几个参数
            # （2026-12-09 国际服日志里看到：从 12-06 起每次一键替换都报 unexpected keyword argument 'evo_ids'）
            **({'evo_ids': evo_ids, 'diag': diag, 'zevo': zevo, 'vsown_ids': vsown,
                'tracker': tracker, 'frames': frames} if not self.is_intl() else {}),
        )
        for p, why in bad:
            report.append(f'游戏代码：认不出 {p}（{why}），这份没改，卡面效果或主页语音可能不完整')
        for p, ver, why in skipped:
            # 旧版本热更新副本（游戏按版本号只加载最新的那份），改不动不影响游戏，不当失败报给用户
            self.log(f'游戏代码：旧版本副本 {".".join(map(str, ver)) if ver else "?"} 当前游戏不会加载，'
                     f'已跳过（{why}）')
        r.code_ok = bool(r.code_rec) or not bad
        items = [it for its in r.code_rec.values() for it in (its if isinstance(its, list) else [its]) if isinstance(it, dict)]
        done = r.code_rec and self._describe_code(items, bad, has_master and card_code, has_master and home_voice, has_master and gold_code,
                                                  foil_scenes, evo_ids, zevo, vsown, diag, tracker)
        if done:
            report.append(f'游戏代码：已修改 {len(r.code_rec)} 份（{"；".join(done)}）')
        if home_voice and has_master and r.code_rec:
            report.append(f'主页插画：{len(home_voice)} 张原本没有语音（{"、".join(home_voice)}），'
                          f'已改成直接播放来源插画的语音和台词')

    @staticmethod
    def _describe_code(items, bad, card, home, gold, foil_scenes, evo_ids, zevo, vsown, diag, tracker):
        """这次的代码补丁各改了什么：[一句话]。items：补丁记录里的每一条；没改成的不写。"""
        def wrote(key):
            return any(key in it for it in items)

        def truthy(key):
            return any(it.get(key) for it in items)
        il_ok = not bad or wrote('off')
        foil_scenes = next((it['scenes'] for it in items if 'scenes' in it), foil_scenes)       # 国际服可能有认不出的场景
        rows = (
            (card and il_ok, '让普通卡也加载异画的人物动画'),
            (home and il_ok, '让没有语音的主页插画加载来源插画的语音'),
            (gold and il_ok, '修复战场非暗金卡误变暗金边框'),
            (foil_scenes and wrote('foil'), '普卡显示为官方闪卡（仅生效于：'
             + '、'.join(FOIL_SCENE_LABELS.get(s, s) for s in foil_scenes) + '，不影响抽卡包）'),
            (evo_ids and wrote('evo'), f'{len(evo_ids)} 个主战者使用一代进化动画（进化卡牌放左上角）'),
            (zevo and truthy('zevo'), '一代主战者进化后换成进化后的立绘'),
            (truthy('frames'), '没有专属边框的皮肤也显示一代边框'),
            (vsown and truthy('vsown'), f'{len(vsown)} 个主战者的对战开场立绘改成替换后的'),
            (diag and wrote('evo'), '诊断：开局被踢回标题时把原因写进游戏日志'),
            (tracker and truthy('tracker'), '记牌器：自己的卡组、牌和增幅次数，对手公开的衍生牌写进游戏日志'),
        )
        return [text for ok, text in rows if ok]

    def _run_park_title(self, r):
        """乐园小人的变身规则、登录界面、伙伴显示：同一个代码文件（Presentation.bytes）的补丁；登录界面的图片也在这里写。"""
        report = r.report
        pet, self._pet_done = self.pet_code(), None
        park_rules = [] if self.is_intl() else self.park_rules()
        if self.avatar_morph_rules() and self.is_intl():
            report.append('乐园小人：国际服没有热更新代码，「无变身套装替换」这次没有生效')
        if not self.is_intl():
            try:
                title = self.title_code()
                n_pk, pk_bad, pk_skip = filememo.call('park.apply', parkpatch.apply, self.data_dir, park_rules, title, pet)
                for p0, why in pk_bad:
                    report.append(f'乐园小人：认不出游戏代码 {p0}（{why}），「无变身套装替换」没生效')
                for p0, why in pk_skip:
                    self.log(f'乐园小人：旧版本代码副本 {p0} 当前游戏不会加载，已跳过（{why}）')
                park_done = list(parkpatch.applied_rules(self.data_dir)) if park_rules else []
                n_m = sum(1 for r in park_done if r[0] == parkpatch.MORPH)
                n_f = sum(1 for r in park_done if r[0] == parkpatch.COLORFIX)
                if n_m:
                    report.append(f'乐园小人：{n_m} 件上衣穿上后显示成变身套装（只有自己的屏幕上看得到）')
                if n_f:
                    report.append(f'乐园小人：{n_f} 套套装换成了配色更少的套装，穿着对方没有的配色时自动改用默认配色（不会白模）')
                title_done = parkpatch.applied_title(self.data_dir) if title else None
                if title and title_done:
                    report.append(self._title_report(title_done))
                elif title:
                    report.append('登录界面：游戏代码没改成（' + ('；'.join(w for _p, w in pk_bad) or '认不出游戏代码') + '）')
                if pet:
                    self._pet_done = parkpatch.applied_pet(self.data_dir)
                    report.append(self._pet_report(pet, '；'.join(w for _p, w in pk_bad)))
            except Exception as ex:
                park_done, title_done = [], None
                if park_rules:
                    report.append(f'乐园小人：「无变身套装替换」写入游戏代码失败（{ex}）')
                if self.title_code():
                    report.append(f'登录界面：写入游戏代码失败（{ex}）')
                if pet:
                    report.append(f'伙伴显示：写入游戏代码失败（{ex}）')
        else:
            park_done, title_done = [], None
            if titlescreen.norm_cfg(self.title_screen)['mode'] != 'off':
                report.append('登录界面：国际服没有热更新代码，这次没有生效')
        self._park_done = park_done
        self._title_done = title_done
        self._apply_title_image(report, title_done)

    def _run_write(self, r):
        """写进游戏目录（先备份原文件，再原子替换），然后把上次写过、这次不再生成的文件拷回原版。"""
        files, groups, contrib, rows = r.files, r.groups, r.contrib, r.rows
        inc_target = getattr(self, '_inc_target', None) or {}
        inc_glob = self._global_sig(inc_target)
        intact = getattr(self, '_intact', None) or set()
        old_files = self.state.get('files', {})
        n_same = 0

        def put(item):
            """写一个文件。返回 (状态记录, 是不是本来就一样)；原版没了不能动的返回 None。"""
            h, (name, enc) = item
            enc = memuse.data(enc)
            same = False
            if h in self._stuck:
                return None               # 原版没了，不能再往上写（会把改过的当原版备份）
            p, bp = self._path(h), self._backup_path(h)
            rec = old_files.get(h) or {}
            foreign = rec.get('foreign', False)
            new_sha = sha1(enc)
            if h in intact and os.path.exists(bp):
                # 上次写的还在游戏里、原版在备份里：内容一样就不用再写（2026-12-11 提速）
                if rec.get('new') == new_sha:
                    same = True
                else:
                    gamefs.FS.write_atomic(p, enc)
            else:
                if not (rec and self._backup_ok(h, rec)):
                    if rec and gamefs.FS.getsize(p) >= 0 and sha1(gamefs.FS.read(p)) == rec.get('new'):
                        # 游戏里是工具改过的、备份又坏了：绝不能拿它当原版备份，先取回官方原版；取不回就不动这个文件
                        if not self._recover_backup(h, rec):
                            self.log(f'{name} 的原版备份丢了或不完整，也没能取回原版，这个文件保持现在的样子', 'warn')
                            self._stuck[h] = rec
                            return None
                    else:
                        foreign = self._make_backup(h, name, rows.get(name), p, rec)
                gamefs.FS.write_atomic(p, enc)
            gl = ['master'] if name == MASTER_NAME else sorted(contrib.get(h) or ([groups[h]] if groups.get(h) else []))
            rec2 = {'name': name, 'new': new_sha, 'group': 'master' if name == MASTER_NAME else groups.get(h),
                 # 写完时的（修改时间, 大小）：下次方案没变时只比它就知道文件还在（quick_intact）
                 'stat': list(gamefs.FS.stat_key(p) or []),
                 # 增量替换：哪些组写的、按什么设置生成的（见 plan_incremental / verify_incremental）
                 'groups': gl, 'sig': self._file_sig(gl, inc_target, inc_glob)}
            if foreign:
                rec2['foreign'] = True
            if rec.get('backup_sha') and rec.get('backup_stat'):
                rec2.update(backup_sha=rec['backup_sha'], backup_stat=rec['backup_stat'])
            if len(enc) != (rows.get(name) or {}).get('l', len(enc)):
                rec2['size'] = len(enc)               # 实验开关写入的更大文件：记下实际大小，_file_ok 认它
            return rec2, same
        try:
            done = _each(put, files.items())
        except BaseException as ex:
            done = getattr(ex, 'done', [])
            raise
        finally:
            for h, x in zip(files, done):          # 中途出错时，已经写进去的也要有记录
                if x:
                    r.written[h] = x[0]
                    n_same += x[1]
        for h in set(files) & set(self._stuck):
            name = files[h][0]
            r.stats['failed'] = r.stats.get('failed', 0) + 1
            why = '正被别的程序占用，写不进去' if h in self._busy_left else '的原版备份丢了，也没能取回，这个文件没动'
            for g in sorted(contrib.get(h) or ([groups[h]] if groups.get(h) else [])):
                self._note_failed(g, f'{short(name)} {why}')
        # 上次写过、这次不再生成的文件：拷回原版（部分替换时没选中的组 keep 不动）
        stale = [h for h in intact if h not in files and h not in r.keep]
        n_back = self._revert_files(stale)
        for h in set(stale) & self._busy_left:
            rec = self._stuck[h]
            r.stats['failed'] = r.stats.get('failed', 0) + 1
            self._note_failed(rec.get('group') or f'file:{h}', f'{short(rec.get("name") or h)} 正被别的程序占用，没能换回原版。关掉占用它的程序后再点一次「一键替换」')
        if intact:
            self.log(f'替换：{n_same} 个文件和游戏里一样没重写，还原了 {n_back} 个不再替换的文件', 'debug')

    def _run_save_state(self, r):
        """存状态记录。放在 finally 里调用：中途出错时，还没处理到的「上次写的文件」仍在游戏里、备份也在，
        记录要留着，不然以后没法还原。"""
        intact = getattr(self, '_intact', None) or set()
        self._intact = None
        old = self.state.get('files', {})
        leftover = {h: old[h] for h in intact if h in old and h not in r.written}
        r.fresh = [v for v in r.written.values() if v['name'] != MASTER_NAME]
        written = {**self._stuck, **r.keep, **leftover, **r.written}
        has_master = MASTER_NAME in {v['name'] for v in written.values()}     # 主数据没写进去：靠它生效的设置都不算
        master_new = MASTER_NAME in {v['name'] for v in r.written.values()}
        m_prev = r.prev if (has_master and not master_new) else None
        self.state = {'engine': 'inplace', 'files': written, 'applied': [swap_record(*s) for s in r.swaps],
                      'grow': bool(self.allow_grow),
                      'card_art': ([int(c) for c in m_prev.get('card_art') or []] if m_prev is not None else
                                   [int(c) for c in self.card_art] if (has_master and self._can_card_art()) else []),
                      'card_style': (dict(m_prev.get('card_style') or {}) if m_prev is not None else
                                     {str(k): int(v) for k, v in self.card_style.items()} if has_master else {}),
                      'card_style_rename': (dict(m_prev.get('card_style_rename') or {}) if m_prev is not None else
                                            dict(self.card_style_rename) if has_master else {}),
                      # 这次实际写进去的国际服联动风格（手机版 12-10 起不提供，用它判断要不要提示重新替换恢复原版）
                      'xstyles': (list(m_prev.get('xstyles') or []) if m_prev is not None else
                                  sorted(self.xstyles_effective()) if has_master else []),
                      'card_style_keepvoice': (list(m_prev.get('card_style_keepvoice') or []) if m_prev is not None else
                                               self.keepvoice_effective() if has_master else []),
                      'card_style_facevoice': (list(m_prev.get('card_style_facevoice') or []) if m_prev is not None else
                                               self.facevoice_effective() if has_master else []),
                      'card_quiet': ([int(c) for c in m_prev.get('card_quiet') or []] if m_prev is not None else
                                     sorted(int(c) for c in self.card_quiet if int(c) in {int(x) for x in self.card_art})
                                     if (has_master and self._can_card_art()) else []),
                      'card_faces': (list(m_prev.get('card_faces') or []) if m_prev is not None else
                                     self.faces_effective() if has_master else []),
                      'hotfix': r.code_rec,
                      'hotfix_old': self._code_records(r.prev),      # 代码真正写进游戏后才去掉，见 _undo_code
                      'foil_scenes': r.foil_scenes if r.code_ok else [],
                      'classic_evo1': r.evo_ids if r.code_rec else [],
                      'classic_zevo': bool(r.zevo and r.code_rec),
                      # 开场 VS 立绘按自己编号加载的名单（2026-12-13）；有这一项说明替换时已经按新规则处理过
                      'vsown': sorted({int(x) for its in (r.code_rec or {}).values()
                                       for it in (its if isinstance(its, list) else [its])
                                       if isinstance(it, dict) for x in (it.get('vsown') or [])}),
                      'frame_gold': (bool(m_prev.get('frame_gold')) if m_prev is not None else
                                     bool(self.frame_gold and self._can_gold()) if has_master else False),
                      'frame_gold_cards': ([int(c) for c in m_prev.get('frame_gold_cards') or []] if m_prev is not None else
                                           sorted(int(c) for c in self.frame_gold_cards) if (has_master and self._can_gold()) else []),
                      'card_setfx': (list(m_prev.get('card_setfx') or []) if m_prev is not None else
                                     self.setfx_effective() if has_master else []),
                      # 部分替换时没重做的卡背还是上次的亮度
                      'sleeve_fx': {a: v for src, new in ((r.prev.get('sleeve_fx') or {}, False), (self.sleeve_fx_effective(r.swaps), True))
                                    for a, v in src.items() if (r.only is None or f'sleeve:{a}' in r.only) == new},
                      'names': (dict(m_prev.get('names') or {}) if m_prev is not None else
                                {str(k): str(v) for k, v in (self.names or {}).items()} if has_master else {}),
                      'avatar': ([list(x) for x in (self.avatar or [])] if getattr(self, '_park_done', None) else
                                 list(m_prev.get('avatar') or []) if m_prev is not None else
                                 [list(x) for x in (self.avatar or [])] if has_master else []),
                      'park': [list(x) for x in (getattr(self, '_park_done', None) or [])],
                      'title': list(getattr(self, '_title_done', None) or []) or None,
                      'title_custom': bool(getattr(self, '_title_custom_done', False)),
                      'pet': getattr(self, '_pet_done', None),
                      # 写进游戏时的登录界面设置指纹（界面据此显示「已生效 / 未应用」）；没写成记 'failed'
                      'title_sig': self.title_sig() if self._title_ok() else 'failed',
                      'classic': [list(x) for x in r.classic_done],
                      'classic_frames': bool(self.classic_frames),
                      'classic_noframe': self.classic_noframe_effective(r.classic_done),
                      'classic_addframe': self.classic_addframe_effective(r.classic_done),
                      'classic_hosts': {a: hs for a, hs in r.hosts.items() if a in {str(x[0]) for x in r.classic_done}},
                      # 部分替换时没重做的（r.kept）还是上次的调整值
                      'classic_adjust': {**{c: v for c, v in (r.prev.get('classic_adjust') or {}).items()
                                            if c in {str(x[1]) for x in r.kept}},
                                         **self.classic_adjust_effective([x for x in r.classic_done if x not in r.kept])},
                      # 低画质开场 2D 立绘跟着位置调整走（2026-12-13）；部分替换时没重做、又调过入场立绘的沿用旧标记
                      # 2026-12-17 起也管低画质对战里的静态图（战斗头像框的调整）
                      'classic_vsimg_adj': (r.prev.get('classic_vsimg_adj', 0)
                                            if any(v for c, v in (r.prev.get('classic_adjust') or {}).items()
                                                   if c in {str(x[1]) for x in r.kept})
                                            else CLASSIC_VSIMG_ADJ),
                      'custom_cards': norm_custom_cards(
                          getattr(self, '_eff_custom_cards', None) if r.only is not None else self.custom_cards),
                      'stages': stagemod.norm_stages(
                          getattr(self, '_eff_stages', None) if r.only is not None else self.stages),
                      'stage_swaps': (dict(m_prev.get('stage_swaps') or {}) if m_prev is not None else
                                      {k: v for k, v in stagemod.norm_stage_swaps(self.stage_swaps).items()
                                       if int(k) not in {t for t, w in getattr(self, '_stage_swap_skipped', None) or [] if w.endswith('没有下载')}}
                                      if has_master else {}),
                      # 部分替换时没重做的一代主战者还是旧生成方式做的，版本号沿用之前的
                      'classic_algo': (r.prev.get('classic_algo', '') if r.kept else classic.ALGO_VER) if r.classic_done else '',
                      'classic_ident': (r.prev.get('classic_ident', '') if r.kept else (self.classic_pack.ident if self.classic_pack else '')) if r.classic_done else '',
                      'sleeve1_algo': sleeve1.VER, 'stage_algo': stagemod.VER, 'custom_algo': CUSTOM_VER,
                      'lsm_cols': LSM_COLS_FIX,
                      # 增量替换的记录（_apply_locked 正常写完后更新、清掉 inc_dirty）和耗时
                      'failed': self._failed_now(r.only, r.prev),
                      'inc': r.prev.get('inc'), 'inc_dirty': True, 'timing': r.prev.get('timing'),
                      'logic': APPLY_LOGIC, 'time': time.time()}
        self._save_state()

    def _run_summary(self, r):
        """报告最后的几行统计。"""
        report, stats = r.report, r.stats
        stats['changed'] = len(r.fresh)
        if stats['native']:
            report.append(f'豪华进化演出：直接使用来源皮肤的原生进化特效（{stats["native"]} 项）、进化音效和战斗边框')
        if stats.get('native_frame'):
            report.append(f'战斗边框与进化点插图：直接使用来源皮肤的原生资源（{stats["native_frame"]} 项）')
        if stats.get('merged'):
            report.append(f'模型自带的进化动作/特效：{stats["merged"]} 个包已并入模型，随模型一起加载')
        if stats['no_target']:
            report.append(f'{stats["no_target"]} 项来源资源在原皮肤里没有对应位置（多为其它模式的图片），保持原样')
        if self._stuck:
            report.append(f'{len(self._stuck)} 个文件这次没动，保持现在的样子（原版备份丢了又没能取回，或者正被别的程序占用）')
        r.tell('完成', last=0)
