"""SkinSwapper 的一部分：一代（怀旧服）主战者：方案、边框槽位、生成和后台提前生成、标签。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from . import errlog
from .core_base import (_check, _classic_bg_child, _classic_bg_workers, _classic_gb, _classic_warm, _classic_workers, _encode_workers,
    _texfit, _UI_TPL_LOCK, Cancelled, CATEGORIES, categorize, classic, CLASSIC_PROCS, FIRST_COMPLETED,
    FIT_CACHE_VER, fit_size, FRAME_PARTS, functools, hashlib, hotfix, IMAGE_PREFIXES, is_skin_asset, is_special, json,
    MASTER_NAME, memuse, os, procwatch, re, sha1, short, SLEEVE_PARTS, SPECIAL_FRAME_TYPES, ThreadPoolExecutor,
    UnityPy, wait_futures, wants, xor_file)
from .core_classic_gen import HEAVY, ClassicJob, ClassicRunner

# 一代重绘边框会改的图：战斗边框、进化点框、遮罩
FRAME_ASSETS = ('UI/LeaderSkinFrame/', 'Battle/Textures/LeaderSkin/Mask/')


class ClassicMixin:
    # ------------------------------------------------------------ 初代（怀旧服）主战者
    @staticmethod
    def classic_plain(c):
        """普通皮肤：没有豪华进化/专属边框，模型也没有自带的进化演出（时间轴、特效）。"""
        return c['skinType'] in (0, 3) and not c['hasEvolve']

    def classic_targets(self, rows=None):
        """能放一代主战者的二代皮肤：模型已下载的全部皮肤。
        特殊皮肤会先借一个普通皮肤的模型当底子，进化按普通皮肤的通用效果（见 _classic_donor_swaps）。"""
        return [c['id'] for c in self.catalogue() if c['downloaded']]

    # 借底子时换的部分：模型（去掉原模型自带的进化时间轴/特效）+ 进化演出（主数据改成普通类型）
    CLASSIC_DONOR_PARTS = ('evolve', 'model')

    def _classic_donor_swaps(self, skip_targets=()):
        """一代主战者的目标是特殊皮肤（豪华进化、专属边框、模型自带进化演出）时，内部加一条换皮：
        目标 ← 同职业编号最小的普通皮肤（只换模型和进化演出）。这样目标的模型包里不再有专属的进化时间轴和特效，
        主数据里也变成普通类型，进化和超进化都是通用效果；一代骨骼再写进这个借来的模型包。返回 [(A, 底子, 部分)]。"""
        pairs = self._classic_pairs(skip_targets)
        if not pairs:
            return []
        rows = self._rows()
        lsm = self._lsm(rows)
        assets, _ = self._asset_index(rows)

        def plain(sid):
            row = lsm[sid]
            return (len(row) <= 6 or row[6] in (0, 3)) and not any(
                categorize(n) == 'evolve' for n in assets.get(sid, ()))

        def job(sid):
            return lsm[sid][3] if isinstance(lsm[sid][3], int) else 0

        targets = [a for a, _ in pairs if a in lsm and not plain(a)]
        if not targets:
            return []
        # 只读候选模型，不为选底模把所有皮肤的语音、图片等逐个查一遍。
        needed = {job(a) for a in targets}
        chosen = {}
        first = None
        for sid in sorted(lsm, key=int):
            cls = job(sid)
            if first is not None and cls not in needed:
                continue
            model = rows.get(f'Prefabs/LeaderSkin/class_{sid}')
            if model and plain(sid) and self._file_ok(model):
                first = first or sid
                chosen[cls] = sid
                needed.discard(cls)
                if not needed:
                    break
        return [(a, chosen.get(job(a), first), self.CLASSIC_DONOR_PARTS) for a in targets] if first else []

    def _classic_pairs(self, skip_targets=()):
        pk = self.classic_pack
        if not pk:
            return []
        out, seen = [], set(skip_targets)
        for a, cid in self.classic or []:
            a, cid = str(a), str(cid)
            if a in seen or cid in classic.EXCLUDED_IDS or cid not in pk.leaders:
                continue
            seen.add(a)
            out.append((a, cid))
        return out

    def _classic_frame_slots(self, rows, skip_targets=(), swaps=None):
        """一代主战者的重绘边框（data/classic_frames.zip：战斗边框、遮罩、进化点/超进化点框）放进哪个二代边框槽位 {A: 边框ID}。

        只用目标皮肤**自己的**专属边框槽位：目标本身有专属边框（SkinType 1/2）、边框 ID 就是它自己，
        而且没有别的皮肤指向这套边框 → 直接把它自己的边框图换成一代的，不影响任何别的皮肤。
        普通皮肤（共用默认边框 100000）没有边框图可换：用户给那一组选了「带边框」时另外加一套，见 classic_hosts_plan。
        2026-12-04 加的，边框图片用工具内置的。"""
        if not self.classic_frames or not classic._classic_frames_zip():
            return {}
        pairs = self._classic_pairs(skip_targets)
        if not pairs:
            return {}
        ok_targets = self.classic_frame_targets(rows, only={a for a, _ in pairs})
        # 普通换皮里把它当来源、并且会用到来源边框的（选了战斗界面/进化，或整套）：那个皮肤会在主数据里指向这套边框，
        # 也会显示一代边框 → 这种目标不换边框，保证不串
        borrowed = set()
        for item in (swaps if swaps is not None else (getattr(self, 'plan', None) or [])):
            if isinstance(item, dict):
                x, y, parts = str(item.get('target', '')), str(item.get('source', '')), item.get('parts')
            else:
                x, y, parts = str(item[0]), str(item[1]), item[2]
            if x != y and (parts is None or any(wants(parts, k) for k in FRAME_PARTS + ('evolve',))):
                borrowed.add(y)
        out = {a: str(a) for a, _cid in pairs if str(a) in ok_targets and str(a) not in borrowed
               and str(a) not in self.classic_noframe}
        out.update({a: a for a in self.classic_hosts_plan(rows, pairs, swaps)})
        return out

    FRAME_OFF = frozenset(('battle_ui', 'evo_point', 'evolve'))
    # 加边框用的六张图（顺序和 hotfix.ops.norm_frames 一致）：战斗边框、遮罩、没有进化点、有进化点、超进化没有、超进化有
    FRAME_SIX = ('UI/LeaderSkinFrame/utx_base_btl_leader_{0}', 'Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_{0}',
                 'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{0}_disable', 'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{0}_active',
                 'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{0}_super_disable', 'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{0}_super_active')
    HOST = 'Card/Header/log_leader_{0}'

    def classic_hosts_plan(self, rows, pairs=None, swaps=()):
        """没有专属边框的皮肤选了「带边框」时，六张边框图各放进哪个小头像包 {A: [六个编号]}（2026-12-24）。

        游戏按皮肤编号找边框图，这些皮肤没有。小头像包 Card/Header/log_leader_{编号} 里只有一张贴图，游戏也只按贴图类型读，
        多放一张同名的精灵图不影响原来的头像；代码补丁（hotfix._frame_bodies）让这些皮肤的边框去那里读。
        别的皮肤一张图都不动（2026-12-03 以前借别的皮肤的边框位置，立绘会串，撤了）。
        方案里出现过的皮肤的小头像包不用（换皮要写它们）；上次用的还能用就接着用。"""
        pairs = self._classic_pairs() if pairs is None else pairs
        want = [a for a, _cid in pairs if a in self.classic_addframe]
        if not want or not classic._classic_frames_zip():
            return {}
        items = [(str(x), str(y), parts) for x, y, parts in (swaps or ()) if parts not in (('home',), SLEEVE_PARTS)]
        yields = self._classic_yields(items)
        can = self.classic_add_targets(rows)
        want = sorted(a for a in want if a in can and not self.FRAME_OFF & set(yields.get(a, ())))
        if not want:
            return {}
        used = {x for x, _y, _p in items} | {y for _x, y, _p in items} | {str(a) for a, _c in self.classic or []}
        out, prev = {}, self.state.get('classic_hosts') or {}

        def available(h):
            name = self.HOST.format(h)
            return name in rows and self._file_ok(rows[name])

        # 先核对已用的六张图，只有缺位置时才找新包。不能因为只用一套边框就逐个打开所有头像。
        for a in want:
            hs = [str(h) for h in prev.get(a) or []]
            if len(hs) == len(set(hs)) == 6 and used.isdisjoint(hs) and all(map(available, hs)):
                out[a] = hs
                used.update(hs)
        if len(out) == len(want):
            return out
        head = self.HOST.format('')
        free = {n[len(head):] for n in rows if n.startswith(head)} - used
        lsm = self._lsm()
        order = sorted((h for h in free if h.isdigit()), key=lambda h: (h in lsm, not h.startswith('9'), int(h)))
        rest = []
        for h in order:
            if available(h):
                rest.append(h)
                if len(rest) == (len(want) - len(out)) * 6:
                    break
        for a in want:
            if a not in out and len(rest) >= 6:
                out[a], rest = rest[:6], rest[6:]
        return out

    def _frame_template(self, rows):
        """画边框用的底图编号：六张图都有、都下载了的专属边框皮肤里编号最小的（各套尺寸一样）。没有返回 None。"""
        for f in sorted(self.classic_frame_targets(rows), key=int):
            if f != '100000' and all(n in rows and self._file_ok(rows[n]) for n in (x.format(f) for x in self.FRAME_SIX)):
                return f
        return None

    def classic_add_targets(self, rows=None):
        """自己没有专属边框、能加一套一代边框的皮肤（底子就是自己的普通皮肤）。国际服没有代码补丁，不提供。"""
        if self.is_intl() or not self._frame_template(rows or self._rows()):
            return set()
        return {str(s) for s, r in self._lsm().items() if len(r) > 9 and not is_special(r) and not r[9] and int(r[3]) < 99}

    def classic_addframe_effective(self, pairs=None):
        """方案里没有专属边框、选了「带边框」的目标皮肤（排好序，只算方案里有的），存进状态、判断要不要重新替换用。"""
        pairs = self.classic if pairs is None else pairs
        return [] if self.is_intl() else sorted({str(x[0]) for x in (pairs or []) if str(x[0]) in self.classic_addframe})

    def applied_addframe(self):
        return sorted(str(x) for x in self.state.get('classic_addframe') or [])

    def applied_noframe(self):
        """已经替换进游戏的「不要边框」的目标皮肤。旧版状态只有全局开关 classic_frames：关着就是当时各组都不要。"""
        st = self.state
        if 'classic_noframe' in st:
            return sorted(str(x) for x in st.get('classic_noframe') or [])
        if st.get('classic_frames', True) is False:
            return sorted({str(x[0]) for x in st.get('classic') or []})
        return []

    def classic_noframe_effective(self, pairs=None):
        """方案里选了「不要边框」的目标皮肤（排好序，只算方案里有的），存进状态、判断要不要重新替换用。"""
        pairs = self.classic if pairs is None else pairs
        return sorted({str(x[0]) for x in (pairs or []) if str(x[0]) in self.classic_noframe})

    def classic_adjust_for(self, cid, kind):
        """一代主战者 cid 在 kind（'class' 战斗模型 / 'vs' 入场立绘）上的位置调整，没调过返回 None（2026-12-08）。"""
        return classic.norm_adjust(((self.classic_adjust or {}).get(str(cid)) or {}).get(kind))

    def classic_adjust_effective(self, pairs=None):
        """方案里用到的一代主战者的位置调整 {一代 ID: {kind: 调整}}（只含调过的），存进状态、判断要不要重新替换用。"""
        pairs = self.classic if pairs is None else pairs
        out = {}
        for x in pairs or []:
            cid = str(x[1])
            one = {k: self.classic_adjust_for(cid, k) for k in ('class', 'vs')}
            one = {k: v for k, v in one.items() if v}
            if one:
                out[cid] = one
        return out

    def applied_adjust(self):
        """已经替换进游戏的一代主战者位置调整（旧版状态没有这一项 = 都没调过）。"""
        return dict(self.state.get('classic_adjust') or {})

    def classic_evo1_ids(self, pairs=None):
        """进化时卡牌放左上角（游戏代码补丁 hotfix.evo）的目标皮肤编号：方案里打开了「一代进化动画」的一代主战者（默认关闭）。国际服没有这个补丁。"""
        if self.is_intl():
            return []
        pairs = self.classic if pairs is None else pairs
        out = set()
        for x in pairs or []:
            a = str(x[0])
            if a in self.classic_evo1 and a.isdigit():
                out.add(int(a))
        return sorted(out)

    def classic_zevo_wanted(self, pairs=None):
        """要不要打「一代主战者进化后立绘」代码补丁（hotfix._zevo_bodies，2026-12-08）：装的一代主战者里有台词表标了
        is_evolve_skin=1 的（圣辉女剑士 3917：进化后面罩抬起来）。pairs = [(目标皮肤, 一代 ID)]；国际服没有这个补丁。"""
        if self.is_intl():
            return False
        pairs = self.classic if pairs is None else pairs
        if not pairs:
            return False
        try:
            pk = self.classic_pack
            return any(classic.has_evolved_look(pk.leaders.get(str(x[1]))) for x in pairs if len(x) > 1)
        except Exception:
            return False

    def zevo_applied(self):
        """游戏当前加载的那份代码里有没有「进化后立绘」补丁：True/False；读不到返回 None。"""
        try:
            sts = hotfix.status(self.data_dir)
            act = hotfix._active_copy([st['path'] for st in sts])
            st = next((x for x in sts if x['path'] == act), None)
            return None if st is None or st.get('evo') == 'unknown' else bool(st.get('zevo'))
        except Exception:
            return None

    def _frame_reasons(self):
        """一代主战者的边框要不要重新替换：逐条给出原因。"""
        on = self.state.get('classic')
        if not on:
            return
        if self.applied_noframe() != self.classic_noframe_effective(on) or self.applied_addframe() != self.classic_addframe_effective(on):
            yield '一代主战者「带不带边框」的选择有变化'
        if self.frames_lost():
            yield '游戏更新了代码文件，给没有专属边框的皮肤加的一代边框需要重新替换一次'

    def frames_lost(self):
        """上次替换打上了「加边框」代码补丁，游戏当前加载的那份代码里却没有了（游戏更新把代码文件换掉了，2026-12-24）。
        上次就没打上的不算：重新替换也打不上，不用一直提醒。"""
        items = [it for its in (self.state.get('hotfix') or {}).values() for it in (its if isinstance(its, list) else [its])]
        if self.is_intl() or not any(isinstance(it, dict) and it.get('frames') for it in items):
            return False
        try:
            sts = hotfix.status(self.data_dir)
            act = hotfix._active_copy([st['path'] for st in sts])
            st = next((x for x in sts if x['path'] == act), None)
            return bool(st) and st.get('evo') != 'unknown' and not st.get('frames')
        except Exception:
            errlog.note()
            return False

    def evo1_ids(self, swaps=(), pairs=None):
        """进化卡牌放左上角的全部皮肤编号：一代主战者（classic_evo1_ids）+ 二代换皮里打开了「一代进化动画」的目标皮肤。
        swaps 是 [(A, B, ...)] 或状态里的记录 [[A, B, ...]]；国际服没有这个补丁。"""
        out = set(self.classic_evo1_ids(pairs))
        if not self.is_intl():
            for s in swaps or []:
                a, parts = str(s[0]), (s[2] if len(s) > 2 else None)
                if parts is not None and set(parts) <= {'home', *SLEEVE_PARTS}:
                    continue                      # 主页插画、卡背也走换皮列表，编号不是主战者
                if a in self.swap_evo1 and a.isdigit():
                    out.add(int(a))
        return sorted(out)

    def applied_evo1(self):
        """已经替换进游戏的「进化卡牌放左上角」名单；旧版状态没有这项时返回 None。"""
        st = self.state
        if 'classic_evo1' not in st:
            return None
        return sorted(int(x) for x in st.get('classic_evo1') or [])

    UI_FRAME_ASSETS = {'medal': 'UI/ClassChar/utx_btn_leader_skin_{}', 'icon': 'UI/ClassChar/utx_btn_class_leader_{}'}

    def _ui_frame_template(self, rows, kind):
        """二代默认的选择界面边框（kind='medal' 圆章盾形金框 / 'icon' 方形细金框）：取游戏里十几个普通皮肤
        （SkinType 不是 1/2、BaseSkinId 为 0）的原版图（_read_orig，本工具改过的读备份），逐像素求共同部分，
        见 classic.ui_frame_template。按主数据缓存；求不出返回 None。会在生成线程里调用，加锁。"""
        mrow = rows.get(MASTER_NAME)
        ck = (kind, mrow['h'] if mrow else '')
        with _UI_TPL_LOCK:
            cache = self.__dict__.setdefault('_ui_tpl_cache', {})
            if ck in cache:
                return cache[ck]
            ims = []
            try:
                lsm = self._lsm(rows)
                ids = sorted((sid for sid, r in lsm.items()
                              if len(r) > 9 and r[6] not in SPECIAL_FRAME_TYPES and not r[9] and str(sid).isdigit()),
                             key=int)
                for sid in ids:
                    if len(ims) >= 15:
                        break
                    row = rows.get(self.UI_FRAME_ASSETS[kind].format(sid))
                    if row is None or not self._file_ok(row):
                        continue
                    try:
                        raw = self._read_orig(row)
                        env = UnityPy.load(raw) if raw else None
                        tex = next((o for o in env.objects if o.type.name == 'Texture2D'), None) if env else None
                        if tex is not None:
                            ims.append(tex.read().image.convert('RGBA'))
                    except Exception:
                        errlog.note()
                        continue
                tpl = classic.ui_frame_template(ims)
            except Exception:
                tpl = None
            if tpl is None:
                self.log(f'选择界面边框：没求出二代默认{"圆章" if kind == "medal" else "方形头像"}边框（普通皮肤的图 {len(ims)} 张），一代主战者按旧画法')
            cache[ck] = tpl
            return tpl

    def classic_frame_targets(self, rows=None, *, only=None):
        """能挂一代重绘边框的二代皮肤：有专属边框（SkinType 1/2）、边框 ID 就是自己（BaseSkinId 为 0 或等于自己）、
        没有别的皮肤指向这套边框，并且边框、进化点框都已下载（遮罩有的话也要已下载；有的豪华皮肤本来就没有遮罩）。换的只是它自己的边框，不会串到别的皮肤。"""
        if not classic._classic_frames_zip():
            return set()
        rows = rows or self._rows()
        lsm = self._lsm()

        def slot_ok(fid):
            # 遮罩可以没有：徒姬 1215、吉尔达利娅 1232 是豪华皮肤（SkinType 1），游戏资源里本来就没有它们的遮罩，
            # 游戏照样显示专属边框。原来要求三样都在，这两个被排除（2026-12-06 徒姬放不了一代边框就是因为这个）。
            # 没有遮罩时只换边框和进化点框（写入时不存在的资源会跳过）；有遮罩就必须已下载。
            need = (rows.get(f'UI/LeaderSkinFrame/utx_base_btl_leader_{fid}'),
                    rows.get(f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_active'))
            mask = rows.get(f'Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_{fid}')
            return all(r is not None and self._file_ok(r) for r in need) and (mask is None or self._file_ok(mask))
        users = {}                                  # 边框 ID → 用这套边框的皮肤
        for sid, r in lsm.items():
            if is_special(r):
                users.setdefault(str(r[9] or sid), set()).add(str(sid))
        out = set()
        for sid, r in lsm.items():
            sid = str(sid)
            # 仍按全表统计共用关系，只减少不在替换方案里的文件检查。
            if only is not None and sid not in only:
                continue
            if is_special(r) and str(r[9] or sid) == sid and users.get(sid, set()) <= {sid} and slot_ok(sid):
                out.add(sid)
        return out

    def _classic_stale(self):
        """一代主战者的生成方式、名单或数据包和上次替换时不一样（这次多半要重新生成）。"""
        pk = self.classic_pack
        if not pk or not self.classic:
            return False
        st = self.state or {}
        want = sorted([str(a), str(c)] for a, c in self.classic)
        have = sorted([str(a), str(c)] for a, c in (st.get('classic') or []))
        return not (st.get('classic_algo') == classic.ALGO_VER and st.get('classic_ident') == pk.ident and want == have)

    def _classic_prewarm(self, only=None):
        """预计这次要重新生成一代主战者（生成方式、名单或数据包和上次不一样）时，替换一开始就在后台开好子进程、
        打开数据包，和前面的计算重叠（2026-12-11 提速：9 个子进程同时启动、导入、开包要 1.5～2 秒）。
        缓存都会命中的普通替换不预开。返回进程池或 None。"""
        pk = self.classic_pack
        if not CLASSIC_PROCS or only is not None or not self._classic_stale():
            return None
        if getattr(self, '_classic_bg_ready', None) == self._classic_bg_key():
            return None                         # 后台已经提前生成好了
        w = _classic_workers(12 * len(self.classic))
        if w <= 1:
            return None
        try:
            from concurrent.futures import ProcessPoolExecutor
            pool = ProcessPoolExecutor(max_workers=w)
            paths = list(getattr(pk, 'paths', None) or [pk.path])
            for _ in range(w):
                pool.submit(_classic_warm, paths, _texfit._ENC_CACHE['dir'])
            return pool
        except Exception as ex:
            print(f'[一代主战者] 预开子进程失败（照常在用到时再开）：{ex!r}', flush=True)
            return None

    def _early_vs(self, rows, skip_targets, pool):
        """对战立绘不使用借来的战斗模型，换皮时可以先做。小文件预算更容易触发二次编码。"""
        proc = self._classic_pool
        if (proc is None or len(self.classic) < 2 or (os.cpu_count() or 1) < 8
                or (memuse.free_gb() or 0) < memuse.gate.RESERVE + 8):
            return {}
        grow = bool(self.allow_grow)
        runner = ClassicRunner(self, rows, [], {}, None, {}, {}, grow)
        candidates = []
        for a, cid in self._classic_pairs(skip_targets):
            na = f'Prefabs/LeaderSkin/vs_{a}'
            dst = rows.get(na)
            if not dst or categorize(na) in self._classic_yield.get(a, ()) or not self._file_ok(dst):
                continue
            candidates.append((dst['l'], a, cid, na))
        early = {}
        for _, a, cid, na in sorted(candidates)[:2]:
            leader = runner.pack.leaders[cid]
            job = self._classic_render_job(cid, classic.leader_name(leader), a, na, rows[na], 'vs', leader, grow)
            if not os.path.isfile(os.path.join(self.cache_dir, job.key + '.json')):
                early[job.key] = pool.submit(runner.prefetch_vs, job, proc)
        return early

    def _classic_render_job(self, cid, nm, a, na, dst, kind, leader, grow, donor='', base=None, evo_vo=True):
        adj = self.classic_adjust_for(cid, kind)
        adj = json.loads(json.dumps(adj)) if adj else adj
        key = self._classic_key(cid, a, na, dst, donor, base, grow, adj, None, kind == 'class' and not evo_vo)
        return ClassicJob(cid, nm, a, na, dst, kind, None, base, (leader.get('frame') or {}).get('head'), key, None, adj)

    def _classic_files(self, rows, skip_targets, files, stats, report, progress=None, total=1,
                       donor_models=None, frame_slots=None, frame_groups=None, bg=None, hosts=None, early=None):
        """生成一代主战者要写进各目标皮肤的文件，放进 files（{哈希: (资源名, 加密后的内容)}）。返回实际做了的 [(A, 一代 ID)]。
        bg：取消标记 = 后台提前生成（_precompute_classic）：只把没缓存的算好放进缓存，返回算了几项；随时可以停。
        donor_models：特殊皮肤借来的模型包 {A: (底子 ID, 明文)}，战斗模型写在它上面（见 _classic_donor_swaps）。
        hosts：另外加的边框图放哪（classic_hosts_plan）。由调用方按完整方案算好：这里的 self.classic 可能只剩选中的几位。"""
        grow = bool(self.allow_grow)       # 设置在算缓存键时就定下来：后台生成期间用户可能正在改，键和内容要对得上
        # 按原顺序记下要做的事：('msg', 文本, 统计键) / ('item', 序号) / ('end', A, 一代 ID, 名字)
        seq, jobs = [], []
        spool = memuse.Spool(self._spool_dir(), elastic=bg is None)
        hits = {}
        pk = self.classic_pack

        def add(job):
            seq.append(('item', len(jobs), None))
            jobs.append(job)
        self._classic_list_jobs(rows, skip_targets, donor_models or {}, frame_slots or {}, grow, seq, add, bg, hosts or {})
        # 一代的缓存包含大量独立贴图和语音。限制预读数量，仍按任务顺序收集结果。
        from .core_swap import _ahead

        parallel = (bg is None and len(jobs) >= 16 and os.name == 'nt' and not self._classic_stale()
                    and (memuse.free_gb() or 0) >= memuse.gate.RESERVE + 3)

        def lookup(i):
            if bg is not None:
                _check(bg)
            else:
                self._cancel_point()
            job = jobs[i]
            hit = self._cache_get(job.key)
            # 并行预读时顺便转换成待写内容。加边框的图还要并入别的包，必须保留明文。
            if parallel and hit is not None and hit[0] is not None and not job.host:
                return (xor_file(hit[0], job.dst['e']), hit[1], hit[2]), True
            return hit, False

        sealed = set()
        readers = 3 if parallel else 1
        for i, (hit, ready) in _ahead(lookup, range(len(jobs)), readers):
            if ready:
                sealed.add(i)
            if hit is not None:
                hits[i] = None if bg is not None else (spool.hold(hit[0]),) + tuple(hit[1:])
        hit = None
        runner = ClassicRunner(self, rows, jobs, hits, spool, stats, self._classic_evo_vo, grow, bg)
        runner.early = early or {}
        todo = [i for i in range(len(jobs)) if i not in hits]
        if bg is not None:
            if self.classic_pack is not pk:
                raise Cancelled()                # 列任务时换了数据包：键是旧包的，内容会是新包的
            self._classic_bg_failed = runner.background(todo) if todo else 0
            return len(todo) - self._classic_bg_failed
        runner.run(todo, progress, total)
        return self._classic_collect(seq, jobs, hits, files, stats, report, frame_groups, sealed)

    def _classic_list_jobs(self, rows, skip_targets, donor_models, frame_slots, grow, seq, add, bg, hosts):
        """第一遍：列出每位要做的项（ClassicJob），交给 add；顺序和要写进报告的话记在 seq。"""
        pk = self.classic_pack
        evo_voice_ok = self._classic_evo_vo = {}   # {A: 语音包由一代生成}（双形态语音，只记有进化形态语音的主战者，见下面）
        pairs = self._classic_pairs(skip_targets)
        if not pairs:
            return
        bg100k = self._classic_plain_bg(rows) if frame_slots else None
        tpl = self._frame_template(rows) if hosts else None
        yields = getattr(self, '_classic_yield', None) or {}
        by_id, _ = self._asset_index(rows)
        for a, cid in pairs:
            L = pk.leaders[cid]
            nm = classic.leader_name(L)
            fid = frame_slots.get(a)
            yielded = yields.get(a, ())
            # 同一个路径里可能出现两次 ID。索引只收 3～10 位数字，其他格式沿用完整匹配。
            if re.fullmatch(r'\d{3,10}', a):
                names = sorted(set(by_id.get(a, ())))
            else:
                names = sorted(n for n in rows if is_skin_asset(n, a))
            if a in self.classic_addframe and not fid:
                seq.append(('msg', f'一代 {nm}：{self._skin_label(a)} 这次没带上边框（「主战者换皮」里给它设了战斗界面或进化，'
                                   '或者加边框的主战者太多了）', None))
            if yielded:
                lab = {k: v for k, v, _ in CATEGORIES}
                seq.append(('msg', f'一代 {nm}：{"、".join(lab.get(k, k) for k in sorted(yielded))}用普通换皮里设的来源皮肤，一代不替换这几部分', None))
            # 双形态语音（2026-12-08，圣辉女剑士）：进化后动作改播语音包里新加的事件；语音包不由一代生成时（普通换皮设了语音、
            # 没下载）就不改事件名，不然进化后表情没声音。只有有进化形态语音的主战者才进缓存键，别的主战者缓存照用
            evo_vo = True
            if classic.evo_voice_keys(L):
                evo_vo = any(re.search(rf'/dx_btl_{a}\.pck$', na) and categorize(na) not in yielded
                             and self._file_ok(rows[na]) for na in names)
                evo_voice_ok[a] = evo_vo
            extra = {x.format(tpl): self.HOST.format(h) for x, h in zip(self.FRAME_SIX, hosts.get(a, ()))}
            for na in names + list(extra):
                if bg is not None:
                    _check(bg)
                kind, mk, recipe = self._classic_how(rows, na, a, cid, L, fid, bg100k, yielded)
                if not kind or categorize(na) in yielded:    # 后一种：用户另外设了普通换皮（比如开战立绘用二代原生的）
                    continue
                dst = rows[na]
                if not self._file_ok(dst):
                    seq.append(('msg', f'一代 {nm}：{short(na)} 没下载，跳过', 'skipped'))
                    if bg is None:
                        self._inc_missing_file(f'skin:{a}', na)
                    continue
                donor, base = donor_models[a] if kind == 'class' and a in donor_models else ('', None)
                if donor and base is None:
                    seq.append(('msg', f'一代 {nm}：借普通皮肤 {self._skin_label(donor)} 的模型失败，改用原模型（进化时可能还有原皮肤的专属演出）', None))
                    donor = ''
                if kind in ('class', 'vs'):
                    add(self._classic_render_job(cid, nm, a, na, dst, kind, L, grow, donor, base, evo_vo))
                else:
                    key = self._classic_key(cid, a, na, dst, donor, base, grow, None, recipe, False)
                    add(ClassicJob(cid, nm, a, na, dst, kind, mk, base, (L.get('frame') or {}).get('head'), key, recipe, None, extra.get(na)))
            seq.append(('end', a, cid, nm))

    def _classic_plain_bg(self, rows):
        """通用普通战损背景图（100000_bg）：带专属背景的皮肤放一代主战者时换成它。没有就返回 None。"""
        row = rows.get('UI/BattleLeaderSkinBG/utx_base_btl_leader_100000_bg')
        if row is None or not self._file_ok(row):
            return None
        try:
            raw = self._read_orig(row)
            for ob in UnityPy.load(raw).objects if raw else ():
                if ob.type.name == 'Texture2D':
                    return ob.read().image.convert('RGBA')
        except Exception:
            errlog.note()
        return None

    @staticmethod
    def _classic_medal_frame(cid, fid, yielded):
        """选择界面圆章用哪套一代边框（frame_key）；'' = 游戏默认边框。
        对战里会显示一代边框时才用（_rewrite_master：挂了边框槽位，且普通换皮没在这个目标上设战斗界面/进化点/进化演出）。"""
        if not fid or fid == '100000' or set(yielded) & {'battle_ui', 'evo_point', 'evolve'}:
            return ''
        k = classic.frame_key(cid)
        # 没有专属边框（只用一代通用框）的一代主战者：选择界面用游戏默认边框
        # （2026-12-08 替换后的主战者有自己的专属边框用专属的，没有的就用游戏默认边框）
        return '' if k == 'default' else k

    def _classic_how(self, rows, na, a, cid, L, fid, bg100k, yielded):
        """资源 na 怎么做：(种类, 画图函数, 子进程用的画法说明（见 _classic_mk）)。不用做的返回 (None, None, None)。"""
        pk = self.classic_pack
        if na == f'Prefabs/LeaderSkin/class_{a}':
            return 'class', None, None
        if na == f'Prefabs/LeaderSkin/vs_{a}':
            return 'vs', None, None
        if re.search(rf'/dx_btl_{a}\.pck$', na):
            return 'voice', None, None
        if fid and na == f'UI/BattleLeaderSkinBG/utx_base_btl_leader_{fid}_bg' and bg100k is not None:
            return 'image', lambda tex, w, h: bg100k.resize((w, h)), ('bg', bg100k)
        if fid and na.startswith(FRAME_ASSETS):
            mk = classic.frame_image_for(na, cid)
            return ('image', mk, ('frame', cid)) if mk else (None, None, None)
        if na in (f'UI/ClassChar/utx_btn_leader_skin_{a}', f'UI/ClassChar/utx_btn_class_leader_{a}'):
            # 选择主战者 / 换皮肤列表里的圆章和方形头像（边框画在图里）：圆章在对战里挂一代边框时
            # （跟 _rewrite_master 改 SkinType 的条件一样）画同一套一代边框，否则二代默认框；方形头像一律二代默认框。
            # 新画法画不出来（比如游戏里普通皮肤太少、求不出默认框）就按旧画法
            if 'leader_skin' in na:
                medal_fk = self._classic_medal_frame(cid, fid, yielded) or None
                mk_new = classic.medal_maker(L, pk, medal_fk, lambda: self._ui_frame_template(rows, 'medal'))
                recipe = ('medal', medal_fk)
            else:
                mk_new = classic.class_icon_maker(L, pk, lambda: self._ui_frame_template(rows, 'icon'))
                recipe = ('icon',)
            mk_old = classic.image_for(na, L, pk)

            def mk_both(tex, w, h):
                im = mk_new(tex, w, h)
                return im if im is not None or mk_old is None else mk_old(tex, w, h)
            return 'image', mk_both, recipe
        if na.startswith(IMAGE_PREFIXES) and classic.image_for(na, L, pk):
            vs_adj = self.classic_adjust_for(cid, 'vs') if '/LeaderSkinVs' in na else None
            if vs_adj:
                # 低画质对战开场的 2D 立绘也跟着「位置调整」走（2026-12-13）；没调过的照旧（画法说明为 None）
                return 'image', classic.image_for(na, L, pk, vs_adj), ('vsimg', vs_adj)
            low_adj = self.classic_adjust_for(cid, 'class') if '/LeaderSkinLow/' in na else None
            if low_adj:
                # 低画质时对战里的主战者静态图跟着「战斗头像框」的调整走（2026-12-17）；没调过的照旧
                return 'image', classic.image_for(na, L, pk, class_adjust=low_adj), ('lowimg', low_adj)
            return 'image', None, None
        return None, None, None

    def _classic_key(self, cid, a, na, dst, donor, base, grow, adj, recipe, evo_voice_off):
        """这一项的缓存键。后面几段都是「用到才加」：没用到的键和以前一样，旧缓存照用。"""
        how, arg = (recipe[0], recipe[1] if len(recipe) > 1 else None) if recipe else (None, None)
        parts = [FIT_CACHE_VER, 'classic', classic.ALGO_VER, self.classic_pack.ident, cid, a, na,
                 dst['h'], str(dst['l']), donor, sha1(memuse.data(base)) if base else '']
        if grow:
            parts.append('grow-hq2')
        if adj:                                              # 位置调整（2026-12-08）
            parts.append(f'adj:{json.dumps(adj, sort_keys=True)}')
        if how == 'vsimg':
            parts.append(f'vsadj:{json.dumps(arg, sort_keys=True)}')
        if how == 'lowimg':
            parts.append(f'lowadj:{json.dumps(arg, sort_keys=True)}')
        if evo_voice_off:                                    # 语音包不由一代生成时进化后动作不改事件名，结果不同（2026-12-08）
            parts.append('evovoice-off')
        if how == 'medal':                                   # 选择界面圆章/方形头像的边框：画法版本 + 哪套边框（2026-12-08）
            parts.append(f'{classic.UI_FRAME_VER}:{arg or ""}')
        if how == 'icon':
            parts.append(f'{classic.UI_FRAME_VER}:icon')
        if how in ('frame', 'medal') and classic.frame_sig(cid):
            parts.append(classic.frame_sig(cid))             # 附加边框包（2026-12-13 路西法 1530）：换了图会重画
        if (how == 'icon' or how == 'medal' and not arg) and not self._ui_frame_template(self._rows(), how):
            parts.append('no-template')                      # 普通皮肤的图下载得太少，求不出默认框：按旧画法画的，下载齐了要重画
        base_sig = self._base_sig(dst)
        if base_sig:                                         # 底子不是官方原版（别的 Mod 改过）
            parts.append(f'base:{base_sig}')
        if cid in classic.UMA_IDS and not self.classic_pack.has(f'idle/{cid}/meta.json'):
            z = classic._classic_idle_zip()                  # 数据包里没有动画，用 exe 旁边那个 zip 的
            if z:
                st = os.stat(z.filename)
                parts.append(f'idle:{st.st_size}-{int(st.st_mtime)}')
        return hashlib.sha1('\0'.join(parts).encode()).hexdigest()

    def _classic_collect(self, seq, jobs, hits, files, stats, report, frame_groups, sealed):
        """第三遍：按原顺序汇总，加密后放进 files，写报告。返回 [(A, 一代 ID)]。"""
        done, wrote = [], 0
        for op in seq:
            if op[0] == 'msg':
                report.append(op[1])
                if op[2]:
                    stats[op[2]] = stats.get(op[2], 0) + 1
                continue
            if op[0] == 'end':
                _, a, cid, nm = op
                if wrote:
                    done.append((a, cid))
                    report.append(f'一代主战者：{nm} 已放进 {self._skin_label(a)}（{wrote} 个资源）')
                wrote = 0
                continue
            job = jobs[op[1]]
            fitted, notes, add = hits.pop(op[1])
            fitted = memuse.data(fitted)
            report.extend(f'一代 {job.nm}：{x}' for x in notes)
            for k2, v in add.items():
                stats[k2] = stats.get(k2, 0) + v
            if fitted is None:
                self._inc_note_skip(f'skin:{job.a}')
                if not add or add.get('failed') or add.get('kept'):          # kept：语音没换成，保持原来的
                    self._note_failed(f'skin:{job.a}', notes[-1] if notes else f'{short(job.na)} 放不进原文件')
                if not add:
                    report.append(f'一代 {job.nm}：{short(job.na)} 放不进原文件，跳过')
                    stats['too_big'] = stats.get('too_big', 0) + 1
                continue
            na, dst = job.na, job.dst
            if job.host:                                   # 加的边框：画好的图放进小头像包，不写进底图那个皮肤
                na, dst = job.host, self._rows()[job.host]
                fitted = fit_size('bundle', _texfit.add_sprite(self._read_orig(dst), fitted, na), dst['l'], self.allow_grow)
                if fitted is None:
                    self._inc_note_skip(f'skin:{job.a}')
                    self._note_failed(f'skin:{job.a}', f'{short(na)} 放不进原文件')
                    report.append(f'一代 {job.nm}：{short(na)} 放不进原文件，跳过')
                    stats['too_big'] = stats.get('too_big', 0) + 1
                    continue
            files[dst['h']] = (na, fitted if op[1] in sealed else xor_file(fitted, dst['e']))
            if frame_groups is not None and not is_skin_asset(na, job.a):
                frame_groups[dst['h']] = f'skin:{job.a}'
            wrote += 1
        return done

    CLASSIC_HEAVY = HEAVY

    def _classic_bg_run(self, jobs, todo, gen_child, bc7_each, cancel, set_pool):
        """后台提前生成：少量低优先级子进程做 todo 里的项，做完一项存一项。取消时 1 秒左右停下，抛 Cancelled。"""
        from concurrent.futures import ProcessPoolExecutor
        w = min(_classic_bg_workers(len(todo)), len(todo))
        bc7_each[0] = min(2, _encode_workers(w))
        pool = ProcessPoolExecutor(max_workers=w, initializer=_classic_bg_child)
        set_pool(pool)
        failed = 0
        order = sorted(todo, key=lambda i: (self.CLASSIC_HEAVY.get(jobs[i][5], 3), i))
        need = {i: _classic_gb(jobs[i]) for i in order}         # 先算好：第一次要试显卡，放到线程里会让小图抢在大模型前面
        ex = ThreadPoolExecutor(max_workers=w)
        try:
            def one(i):
                with memuse.gate.room(need[i], functools.partial(_check, cancel)):
                    return gen_child(jobs[i])
            futs = {ex.submit(one, i): i for i in order}
            left = set(futs)
            while left:
                ok, left = wait_futures(left, timeout=0.2, return_when=FIRST_COMPLETED)
                for fut in ok:
                    res = fut.result()
                    failed += bool(res[2].get('failed'))
                    self._cache_put(jobs[futs[fut]][9], res)
                _check(cancel)
            procwatch.close(pool)
            return failed
        except BaseException:
            procwatch.kill(pool)
            raise
        finally:
            ex.shutdown(wait=True, cancel_futures=True)

    def _skin_label(self, sid):
        # 优先用皮肤列表里的中文名：主数据 LeaderSkinMaster 的名字列国服是日文（歪原火織），国际服是序号（3）
        # 名字表按资源索引缓存：原来每次都调 catalogue()（要逐个检查两千多个文件在不在），
        # 一次替换写日志就调八十多次、查二十多万次文件，白花七八秒（2026-12-05 性能测试）
        try:
            rows = self._rows()
            cache = getattr(self, '_label_names', None)
            if not cache or cache[0] is not rows:
                if self._master(rows) is None:
                    self._read_master(rows)
                labels, _ = self._labels(rows)
                names = {str(r[0]): labels.get(f'LSPT_N{r[0]}') or r[2] for r in self._master(rows).table('LeaderSkinMaster')}
                self._label_names = cache = (rows, names)
            nm = cache[1].get(str(sid))
            if nm:
                return f'{nm}({sid})'
        except Exception:
            errlog.note()
        try:
            lsm = self._lsm()
            r = lsm.get(str(sid))
            return f'{r[2]}({sid})' if r else str(sid)
        except Exception:
            return str(sid)

    # 二代台词标签 → 一代表情编号
    # good ↔ 一代 3 号、sorry ↔ 4 号：和 classic.VOICE_MAP 的 05_1/06_1 一致（照官方怀旧皮肤，见那里的说明）
    CLASSIC_LABELS = {'hello': 1, 'thanks': 2, 'sorry': 4, 'good': 3, 'shock': 5, 'think': 6, 'excite': 8,
                      'lose1': 15, 'lose2': 16, 'extra1': 17, 'extra2': 18, 'extra3': 19}

    def _classic_labels(self, d, classic_done):
        """名字（LSPT_N）和对战台词字幕（ET_*）换成一代的；一代没有文本的台词留空。返回改了几条。"""
        pk = self.classic_pack
        if not pk or not classic_done:
            return 0
        n = 0

        def put(key, text):
            nonlocal n
            if key in d:
                r = list(d[key])
                if r[1] != text:
                    r[1] = text
                    d[key] = r
                    n += 1
        for a, cid in classic_done:
            L = pk.leaders.get(str(cid))
            if not L:
                continue
            nm = L.get('name') or {}
            put(f'LSPT_N{a}', classic.leader_name(L))
            put(f'LSPT_N{a}_ENG', nm.get('eng') or nm.get('jpn') or classic.leader_name(L))
            put(f'LSPT_C{a}', '——')
            txt = L.get('text') or {}
            for lab, eid in self.CLASSIC_LABELS.items():
                t = txt.get(str(eid)) or {}
                put(f'ET_{lab}_{a}', t.get('chs') or t.get('cht') or t.get('jpn') or '')
                put(f'ET_{lab}_{a}_ENG', t.get('eng') or t.get('jpn') or '')
        return n

    def _classic_evo_labels(self, d, classic_done):
        """进化后字幕（2026-12-08，圣辉女剑士）：hotfix 的 OnEmote 补丁在主战者进化后把查字幕的皮肤 ID 加上
        hotfix.ZEVO_LABEL_OFFSET，这里给有「进化后立绘」的一代主战者写好那组标签：先把最终的 ET_*_<A> 全部照抄一份
        （普通换皮、Mod 写的也跟着走），语音包由一代生成时，有进化形态的那几句换成进化形态台词。返回改了几条。
        要在所有台词标签都写完之后调用。"""
        pk = self.classic_pack
        if not pk or not classic_done or self.is_intl():
            return 0
        off = hotfix.ZEVO_LABEL_OFFSET
        evo_ok = getattr(self, '_classic_evo_vo', None) or {}
        yielded = getattr(self, '_classic_yield', None) or {}
        n = 0
        for x in classic_done:
            a = str(x[0])
            L = pk.leaders.get(str(x[1]))
            if not L or not classic.has_evolved_look(L) or not a.isdigit():
                continue
            b = str(int(a) + off)
            pat = re.compile(rf'^(ET_.+_){re.escape(a)}(_ENG)?$')
            for key in [k for k in d if pat.match(k)]:
                m = pat.match(key)
                nk = f'{m.group(1)}{b}{m.group(2) or ""}'
                r = list(d[key])
                r[0] = nk
                if nk not in d or list(d[nk]) != r:
                    d[nk] = r
                    n += 1
            # 语音包让给普通换皮的（evo_ok 为 False）进化后播的还是普通语音，字幕就照抄普通的
            if not evo_ok.get(a, 'voice' not in (yielded.get(a) or ())):
                continue
            tx = classic.evo_texts(L)
            for lab, eid in self.CLASSIC_LABELS.items():
                t = tx.get(str(eid))
                if not t:
                    continue
                for key, val in ((f'ET_{lab}_{b}', t.get('chs') or t.get('cht') or t.get('jpn') or ''),
                                 (f'ET_{lab}_{b}_ENG', t.get('eng') or t.get('jpn') or '')):
                    if key in d and d[key][1] != val:
                        r = list(d[key])
                        r[1] = val
                        d[key] = r
                        n += 1
        return n

    # 乐园（3D 小人）可替换的部位槽位：槽位键、界面标签、对应的 master 表
    AVATAR_SLOTS = (
        ('head', '发型', 'AvatarPartsHead'),
        ('tops', '上衣', 'AvatarPartsTops'),
        ('bottoms', '下装', 'AvatarPartsBottoms'),
        ('shoes', '鞋子', 'AvatarPartsShoes'),
        ('costume', '套装', 'AvatarPartsCostume'),
        ('socks', '袜子', 'AvatarPartsSocks'),
        ('glasses', '眼镜', 'AvatarPartsGlasses'),
    )

    # 变身套装（AvatarPartsCostume）每行：[0]套装 ID [1]模型名 [2]默认配色 [3]可选配色 [4][语音, 动作组]
    # [5]专属动作 ID（AvatarEmoteMaster 里动作组 2 的那行，游戏叫 DedicatedEmoteId） [6]性别骨架（1 男 2 女）
    # [7]体型（1 S 2 M 3 L） [8]排序 [9]其它。
    # 「A 显示成 B」：A 这一行除了自己的 ID、专属动作、排序，其余都换成 B 的——只换模型名的话，A 的配色序号在 B 里
    # 可能没有（芙莉莲系列只有 1 种配色），男女骨架、体型也对不上，会加载失败或动作错乱。
    # 专属动作 ID 不能换：乐园的动作菜单是服务器按 A 下发的（里面是 A 的专属动作 ID），客户端还拿它判断「这是不是
    # 套装动作」。要播 B 的专属动作，是在动作表里把 A 的专属动作那行的动画换成 B 的（见 _rewrite_emotes）。
    COSTUME_COPY = (1, 2, 3, 4, 6, 7)
    # 动作表（AvatarEmoteMaster）每行：[0]动作 ID [1]动作组（1 通用 2 套装专属） [2]动画名 an_{0}_cmn_emote_N
    # [3]名字文字 [4]? [5]音效 [6..10]手持道具 [11]?。「X 播 Y」：X 这行的动画、名字、音效、道具换成 Y 的。
    EMOTE_COPY = (2, 3, 5, 6, 7, 8, 9, 10)
