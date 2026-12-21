"""SkinSwapper 的一部分：增量替换、中途取消、一键替换的主流程和写入。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from .core_base import (_check, _code_fp, _content_sig, _dir_stat, _each, _free_mem_gb, _GroupLog, _inc_guard,
    _sig_of, APPLY_LOGIC, ApplyCancelled, as_completed, BASE_ID_ASSET, bundle_cabs, Cancelled, categorize, classic,
    CLASSIC_VSIMG_ADJ, contextlib, filememo, FIT_CACHE_VER, fit_size, FOIL_SCENE_LABELS, FRAME_ASSET, frame_native,
    functools, gamefs, hashlib, HOME_ASSET, HOME_PREFAB, hotfix, INC_VER, is_skin_asset, json, LSM_COLS_FIX,
    MASTER_NAME, memuse, model_bound, NeedFull, norm_custom_cards, norm_faces, norm_foil_scenes, norm_styles, os,
    parkpatch, PART_KEYS, rep, sha1, shared_deps, short, shutdown_pool, sleeve1, sleeve_id_of, SLEEVE_PARTS,
    SRC_KEEP, stagemod, swap_list, swap_record, thirdmod, threading, ThreadPoolExecutor, time, titlescreen, wants,
    xor_file, xstyle)


class ApplyMixin:
    # ------------------------------------------------------------ 增量替换（2026-12-14，说明见模块里 INC_VER 那段）
    def _custom_all(self):
        """全部自定义卡面设置：部分替换时 self.custom_cards 只剩这次要重做的，判断联动风格让不让位要看全部的。"""
        eff = getattr(self, '_eff_custom_cards', None)
        if getattr(self, '_inc_only', None) is not None and eff is not None:
            return eff
        return self.custom_cards

    def _inc_note_skip(self, g):
        """这组这次有「没下载 / 失败 / 放不下」跳过的项：结果取决于下载状态，下次一键替换也重做。"""
        sk = getattr(self, '_inc_skip', None)
        if sk is not None and g:
            sk.add(g)

    def _rows_fp(self, rows):
        """游戏资源索引的指纹（每个资源的名字、哈希、大小、密钥、校验值）。按 rows 这个对象本身缓存（_rows 换了新读的表
        就是另一个对象）；2026-12-14 复核：原来按 meta 当前的修改时间缓存，游戏开着时 _rows 还给旧表，旧表的指纹被记到
        新 meta 名下，游戏更新后本该整套却走了增量。游戏开着（hold_meta）时不读也不写这个缓存。"""
        hold = getattr(self, 'hold_meta', False)
        c = getattr(self, '_rows_fp_cache', None)
        if not hold and c and c[0] is rows:
            return c[1]
        h = hashlib.sha1()
        for n in sorted(rows):
            r = rows[n]
            h.update(f'{n}\0{r.get("h")}\0{r.get("l")}\0{r.get("e")!r}\0{r.get("c")!r}\n'.encode('utf-8', 'surrogatepass'))
        fp = h.hexdigest()
        if not hold:
            self._rows_fp_cache = (rows, fp)
        return fp

    ENV_LABELS = {'code': '工具版本', 'rows': '游戏资源', 'logic': '替换算法', 'grow': '大文件写入', 'intl': '游戏版本',
                  'plat': '平台', 'classic': '一代主战者数据包', 'sleeve1': '一代卡背数据包', 'frames': '一代边框开关',
                  'zips': '数据包', 'bg': '游戏资源下载状态', 'ver': '记录格式'}

    def inc_env(self, rows=None):
        """影响所有组的输入：工具代码、游戏资源索引、各种算法版本号、数据包。任何一样变了，增量记录作废、整套重做。"""
        rows = rows if rows is not None else self._rows()
        pk, s1 = self.classic_pack, self.sleeve1
        try:
            z = classic._classic_idle_zip()
            idle = getattr(z, 'filename', None) or (z if isinstance(z, str) else None)
        except Exception:
            idle = None
        bg = rows.get('UI/BattleLeaderSkinBG/utx_base_btl_leader_100000_bg')
        return {'ver': INC_VER, 'code': _code_fp(), 'rows': self._rows_fp(rows),
                'logic': [APPLY_LOGIC, classic.ALGO_VER, sleeve1.VER, CLASSIC_VSIMG_ADJ, LSM_COLS_FIX, FIT_CACHE_VER,
                          getattr(stagemod, 'VER', ''), filememo.VER],
                'grow': bool(self.allow_grow), 'intl': bool(self.is_intl()), 'plat': self._platform(),
                'classic': getattr(pk, 'ident', '') if pk else '', 'sleeve1': getattr(s1, 'ident', '') if s1 else '',
                'frames': bool(self.classic_frames),
                'zips': [_content_sig(p) for p in (xstyle._zip_path(), idle, classic._classic_frames_zip())],
                # 一代主战者共用的普通战损背景图下没下载（_classic_files 的 bg100k）
                'bg': bool(bg is not None and self._file_ok(bg))}

    def group_sigs(self, swaps, rows=None):
        """每个功能组的「有效设置」签名 {组: 签名}。用和替换时一样的函数把设置解析成实际生效的值
        （一代主战者让不让位、借哪个底子、挂不挂边框、联动风格让不让位给异画/自定义卡面……），
        所以一项设置影响到别的组时（比如普通换皮把一代主战者的目标当来源 → 那位不挂边框），别的组签名也跟着变。"""
        swaps = swap_list(swaps)
        rows = rows if rows is not None else self._rows()
        sig = {}

        def put(g, *x):
            sig.setdefault(g, []).append(list(x))
        user_targets = {a for a, _, parts in swaps if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
        yld = {}
        for a, _, parts in swaps:
            if parts and parts not in (('home',), SLEEVE_PARTS) and not wants(parts, 'model'):
                yld.setdefault(str(a), set()).update(p for p in parts if p != 'subtitle')
        for a, b, parts in swaps:
            g = self.group_of(a, parts)
            put(g, 'swap', a, b, list(parts) if parts else None)
            if str(b).startswith(thirdmod.MOD_PREFIX):
                mid = thirdmod.norm_mod_id(b) or str(b)[len(thirdmod.MOD_PREFIX):]
                put(g, 'mod', None if parts == SLEEVE_PARTS else self._mod_base(a, b, rows),
                    _dir_stat(os.path.join(self.mods_dir, mid)))
            if parts == SLEEVE_PARTS:
                if sleeve1.is_classic(b) and self.sleeve1 and b[len(sleeve1.PREFIX):] in self.sleeve1.items:
                    fxd = self.sleeve1.fx(b)
                    # 豪华卡背的特效贴图放进哪个包（同名的、借来当载体的、缺的）取决于下载了哪些闪卡贴图：整个方案进签名
                    spec, merge = self._sleeve_fx_plan(fxd, rows) if fxd else ({}, [])
                    put(g, 'sleeve1', self._sleeve_template(a, rows, anim=bool(fxd)), bool(fxd),
                        sorted((k, list(v)) for k, v in spec.items()), sorted(merge))
            elif not _inc_guard():
                pass
            else:
                put(g, 'kv', bool(self.home_voice_borrow(a, b, rows)))
        # naive：去掉防漏改机制的对照实验（tools/check_apply.py --no-guard）——每组只看自己那几项配置，
        # 不把别的组带来的影响（让位、借边框、联动风格让给自定义卡面）算进来
        naive = not _inc_guard()
        pairs = dict(self._classic_pairs(user_targets))
        donors = self._classic_donor_swaps(user_targets) if pairs and not naive else []
        fslots = self._classic_frame_slots(rows, user_targets, swaps) if pairs and not naive else {}
        for a, cid in self.classic or []:
            a, cid = str(a), str(cid)
            if naive:
                put(f'skin:{a}', 'classic', cid, self.classic_adjust_for(cid, 'class'),
                    self.classic_adjust_for(cid, 'vs'), a in self.classic_noframe)
                continue
            put(f'skin:{a}', 'classic', cid, pairs.get(a) == cid, self.classic_adjust_for(cid, 'class'),
                self.classic_adjust_for(cid, 'vs'), a in self.classic_noframe, fslots.get(a),
                sorted(yld.get(a, ())), a in user_targets)
        for d in donors:
            put(f'skin:{d[0]}', 'donor', d[1], list(d[2]))
        put('cards', sorted(int(c) for c in self.card_art), sorted(norm_styles(self.card_style).items()),
            sorted(int(c) for c in self.card_quiet), sorted(int(c) for c in self.card_style_keepvoice),
            bool(self.card_style_voice), norm_faces(self.card_faces), norm_foil_scenes(self.foil_scenes),
            *([] if naive else [sorted(self.xstyles_effective()), self.keepvoice_effective()]))
        for cid, item in norm_custom_cards(self._custom_all()).items():
            put(f'customcard:{cid}', item)
        stages = getattr(self, '_eff_stages', None) if getattr(self, '_inc_only', None) is not None else None
        for k, item in stagemod.norm_stages(stages if stages is not None else self.stages).items():
            put(f'stage:{k}', item)
        for k, v in stagemod.norm_stage_swaps(self.stage_swaps).items():
            put(f'stageswap:{k}', v)
        put('avatar', [list(x) for x in self.avatar or []])
        return {g: _sig_of(v) for g, v in sig.items()}

    def _global_sig(self, sigs):
        """主数据、游戏代码补丁（所有组共用，每次按全部设置重算）的签名：全部组 + 不分组的全局设置。"""
        return _sig_of([sorted(sigs.items()), sorted((str(k), str(v)) for k, v in (self.names or {}).items()),
                        sorted(int(c) for c in self.frame_gold_cards), bool(self.frame_gold), bool(self.diag_battle), bool(self.tracker_wanted()),
                        sorted(int(c) for c in self.card_setfx),
                        sorted(map(str, self.swap_evo1)), sorted(map(str, self.classic_evo1)),
                        self.title_sig()])

    def _file_sig(self, groups, sigs, glob):
        """一个文件的指纹：它的贡献组按 sigs 的签名（主数据用全局签名）。"""
        return _sig_of([[g, glob if g == 'master' else sigs.get(g)] for g in sorted(groups)])

    def _rec_intact(self, h, rec):
        """上次写进游戏的这个文件还是写完时的样子、备份也在吗。"""
        p, bp = self._path(h), self._backup_path(h)
        if not os.path.exists(bp):
            return False
        try:
            st = rec.get('stat')
            if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                return True
            exp = rec.get('size')
            n = gamefs.FS.getsize(p)
            return n >= 0 and (exp is None or n == exp) and sha1(gamefs.FS.read(p)) == rec.get('new')
        except OSError:
            return False

    def expand_shared(self, only):
        """共享输出闭包：一个文件由几个组一起写的，只要其中一组要重做，其它贡献组也一起重做。返回扩展后的集合。"""
        only = set(only)
        if not _inc_guard():
            return only
        files = self.state.get('files') or {}
        grow = True
        while grow:
            grow = False
            for rec in files.values():
                gs = set(rec.get('groups') or ([rec['group']] if rec.get('group') else [])) - {'master'}
                if gs & only and not gs <= only:
                    only |= gs
                    grow = True
        return only

    def plan_incremental(self, swaps, check_files=True):
        """这次「一键替换」要重做哪些组。返回 (组集合, 原因)：组集合为空 = 只重算主数据和游戏代码；
        None = 必须整套重做，原因说明为什么。check_files=False 不核对游戏里的文件（界面频繁查询时用）。"""
        st = self.state or {}
        inc = st.get('inc')
        files = st.get('files') or {}
        if not files and not st.get('applied') and not st.get('hotfix') and not st.get('classic'):
            return None, '游戏里还没有替换过'
        if not isinstance(inc, dict) or inc.get('ver') != INC_VER:
            return None, '还没有增量替换的记录（新版本第一次替换要整套做一次）'
        if st.get('inc_dirty'):
            return None, '上次替换没有正常完成'
        rows = self._rows()
        env = self.inc_env(rows)
        old_env = inc.get('env') or {}
        if env != old_env:
            diff = [self.ENV_LABELS.get(k, k) for k in env if env.get(k) != old_env.get(k)]
            return None, '、'.join(diff or ['环境']) + '有变化'
        for h, rec in files.items():
            gs = rec.get('groups')
            if not isinstance(gs, list) or not gs or any(not g for g in gs):
                return None, f'有文件没记下是哪项设置写的（{short(rec.get("name", h))}）'
        up = self._stale_state_reasons()
        if up:
            return None, up[0]
        cur = self.group_sigs(swaps, rows)
        old = inc.get('sigs') or {}
        changed = {g for g in set(cur) | set(old) if cur.get(g) != old.get(g)}
        # 上次有「没下载 / 失败 / 放不下」跳过的组：结果取决于游戏下了什么，每次都重做
        if _inc_guard():
            changed |= {g for g in inc.get('skip') or [] if g in cur or g in old}
        if check_files:
            for h, rec in files.items():
                if not self._rec_intact(h, rec):
                    changed |= set(rec['groups'])         # 被游戏换掉或备份丢了：这些组重做
        changed.discard('master')
        return self.expand_shared(changed), ''

    def _stale_state_reasons(self):
        """状态记录是旧版工具做的（缺新字段、算法版本号旧）：要整套重做。只看状态字段，不读游戏代码文件
        （needs_update 里读代码文件的那些检查，增量替换每次都会按全部设置重打代码补丁，不用在这里管）。"""
        st = self.state or {}
        out = []
        has = bool(st.get('classic') or st.get('applied'))
        if has and not self.is_intl() and 'vsown' not in st:
            out.append('工具修复了对战开场 VS 画面显示原版立绘的问题')
        if has and 'classic_evo1' not in st:
            out.append('新增了「一代进化动画」')
        if has and st.get('logic') != APPLY_LOGIC:
            out.append('工具更新了替换方式')
        if any(sleeve1.is_classic(b) for _a, b, _p in swap_list(st.get('applied') or [])) \
                and st.get('sleeve1_algo') != sleeve1.VER:
            out.append('工具更新了一代卡背的生成方式')
        if st.get('classic') and st.get('classic_algo') != classic.ALGO_VER:
            out.append('工具更新了一代主战者的生成方式')
        if st.get('classic') and self.classic_pack and st.get('classic_ident') != self.classic_pack.ident:
            out.append('一代主战者数据包已更新')
        if st.get('classic') and st.get('classic_vsimg_adj', 0) < CLASSIC_VSIMG_ADJ:
            out.append('工具修复了低画质时一代主战者不跟着「位置调整」走的问题')
        if st.get('opp_evo') and not self.is_intl():
            out.append('对手进化动画改回游戏原版')
        if self.is_intl() and has and (st.get('lsm_cols') or 0) < LSM_COLS_FIX:
            out.append('工具修复了国际服读错主战者皮肤数据的问题')
        if self.allow_grow and not st.get('grow') and st.get('files'):
            out.append('工具改成放不下时直接写入更大的文件')
        return out

    def verify_incremental(self, swaps):
        """增量替换写完后的自校验：每个文件的指纹都等于它的贡献组按当前设置的签名、没有属于已取消组的文件、
        记录的方案和当前一致、收尾标记清掉了。返回问题列表（空 = 通过）。"""
        st = self.state or {}
        probs = []
        if st.get('inc_dirty'):
            probs.append('替换记录没有收尾')
        inc = st.get('inc') or {}
        rows = self._rows()
        cur = self.group_sigs(swaps, rows)
        rec_sigs = inc.get('sigs') or {}
        bad = sorted(g for g in set(cur) | set(rec_sigs) if cur.get(g) != rec_sigs.get(g))
        if bad:
            probs.append('这些项记录的设置和现在的不一样：' + '、'.join(bad[:6]))
        if inc.get('env') != self.inc_env(rows):
            probs.append('环境指纹和记录的不一样')
        glob = self._global_sig(cur)
        for h, rec in (st.get('files') or {}).items():
            gs = rec.get('groups') or []
            if not gs:
                probs.append(f'{short(rec.get("name", h))} 没记下是哪项写的')
                continue
            orphan = [g for g in gs if g != 'master' and g not in cur]
            if orphan:
                probs.append(f'{short(rec.get("name", h))} 属于已经取消的 {"、".join(orphan)}')
            elif rec.get('sig') != self._file_sig(gs, cur, glob):
                probs.append(f'{short(rec.get("name", h))} 是按旧设置生成的（{"、".join(gs)}）')
        want = sorted(repr(x) for x in swap_list(swaps))
        have = sorted(repr(x) for x in swap_list(st.get('applied') or []))
        if want != have:
            probs.append('记录的替换方案和现在的不一样')
        return probs

    def estimate_seconds(self, only=None):
        """按以前的耗时估这次要多久（秒）；没有记录返回 None。only=None 是整套。"""
        t = (self.state or {}).get('timing') or {}
        if only is None:
            return t.get('full')
        base = t.get('base', 5.0)
        per = t.get('groups') or {}
        avg = t.get('avg')
        if avg is None and t.get('full') and t.get('n'):
            avg = max(1.0, (t['full'] - base) / max(1, t['n']))
        return round(base + sum(per.get(g, avg or 10.0) for g in only), 1)

    def _note_timing(self, only, secs, n_groups):
        t = dict((self.state or {}).get('timing') or {})
        if only is None:
            t['full'] = round(secs, 1)
            t['n'] = n_groups
            t['avg'] = round(max(1.0, (secs - t.get('base', 5.0)) / max(1, n_groups)), 1)
        elif not only:
            t['base'] = round(secs, 1)
        elif len(only) == 1:
            g = next(iter(only))
            per = dict(t.get('groups') or {})
            per[g] = round(max(0.5, secs - t.get('base', 5.0)), 1)
            if len(per) > 200:
                per = dict(list(per.items())[-200:])
            t['groups'] = per
        self.state['timing'] = t

    # ------------------------------------------------------------ 中途取消（2026-12-21）
    # 只在「还没有任何文件直接写进游戏」时能取消：游戏代码文件的写入攒在 gamefs 的缓冲里，取消时丢掉；
    # 状态记录退回开始前。写资源文件（或「只替换选中的」先还原选中组的文件）之后就不能取消了，界面上按钮会消失。
    def cancellable(self):
        with self._cancel_lock:
            wb = self._apply_wb
            return self._apply_cancel is not None and wb is not False and not (wb is not None and wb.passed)

    def request_cancel(self):
        """界面点了「取消」：能取消就打上标记（生成循环会尽快停下）返回 True；已经开始写游戏文件返回 False。"""
        with self._cancel_lock:
            ev, wb = self._apply_cancel, self._apply_wb
            if ev is None or wb is False or (wb is not None and wb.passed):
                return False
            ev.set()
            return True

    def _cancel_point(self):
        """生成途中的检查点：用户要取消就抛 Cancelled（由 _cancel_guard / _cancel_scope 收尾）。"""
        ev = self._apply_cancel
        if ev is not None and ev.is_set():
            raise Cancelled()

    def _cancel_close(self):
        """马上要直接写游戏文件了：最后查一次，之后不再接受取消（和 request_cancel 同一把锁，没有空档）。"""
        with self._cancel_lock:
            ev = self._apply_cancel
            if ev is not None and ev.is_set():
                raise Cancelled()
            self._apply_cancel = None

    @contextlib.contextmanager
    def _cancel_scope(self):
        """一次替换/还原的取消窗口：从等后台预计算开始，到写游戏文件之前（_cancel_close）或结束。"""
        ev = threading.Event()
        with self._cancel_lock:
            self._apply_cancel, self._apply_wb = ev, None
        try:
            yield ev
        except Cancelled:
            if ev.is_set() and self._apply_wb is None:
                raise ApplyCancelled() from None      # 还在等后台预计算就取消了：什么都没动过
            raise
        finally:
            with self._cancel_lock:
                self._apply_cancel = self._apply_wb = None

    @contextlib.contextmanager
    def _cancel_guard(self, buf, wb, ev):
        """在 io 锁和 gamefs.buffered 里面：取消时丢掉攒着的游戏代码写入、状态退回开始前。
        buf.wb is None 说明嵌在别人的缓冲里（丢不掉别人的），这种情况不能取消。"""
        prev = json.loads(json.dumps(self.state or {}))
        with self._cancel_lock:
            self._apply_wb = wb if buf.wb is not None and isinstance(wb, gamefs._WriteBuffer) else False
        try:
            yield
        except Cancelled:
            own = self._apply_wb
            if ev.is_set() and own is not False and own is not None and not own.passed:
                own.discard()
                self.state = prev
                self._save_state()
                self.log('替换已取消：还没开始写游戏文件，游戏里什么都没改', 'info')
                raise ApplyCancelled() from None
            raise

    def apply_auto(self, swaps, progress=None, full=False, on_plan=None):
        """「一键替换」：只重做有变化的组（full=True 或不能安全增量时整套）。
        on_plan(组集合 或 None=整套, 原因)：算出这次要改哪些后回调（界面显示项目和预计用时）。
        返回 (changed, report, info)，info = {'mode': 'inc'|'full', 'groups': [...], 'why': 整套的原因}。"""

        def tell(o, w):
            if on_plan:
                try:
                    on_plan(o, w)
                except Exception:
                    pass
        swaps = self._norm_swaps(swaps)
        with self._cancel_scope() as ev:
            self._wait_precompute(swaps, progress)
            buf = gamefs.buffered()
            with self._io_lock, buf as wb, self._cancel_guard(buf, wb, ev):
                self._cat_memo = {}
                try:
                    return self._apply_auto_locked(swaps, progress, full, tell)
                finally:
                    self._cat_memo = None

    def _apply_auto_locked(self, swaps, progress, full, tell):
        t_plan = time.time()
        if full:
            only, why = None, '选了「全部重新替换」'
        else:
            try:
                only, why = self.plan_incremental(swaps)
            except Exception as ex:
                only, why = None, f'算不出哪些项有变化（{ex}）'
        t_plan = time.time() - t_plan
        tell(only, why)
        if only is not None:
            try:
                t0 = time.time()
                res = self._apply_locked(swaps, progress, set(only), auto=True)
                t_ver = time.time()
                probs = self.verify_incremental(swaps) if _inc_guard() else []
                t_ver = time.time() - t_ver
                self.log(f'增量替换：算变化 {t_plan:.1f} 秒，替换 {time.time() - t0 - t_ver:.1f} 秒，'
                         f'自校验 {t_ver:.1f} 秒', 'debug')
                if not probs:
                    self._note_timing(set(only), time.time() - t0, len(only))
                    self._save_state()
                    return res[0], res[1], {'mode': 'inc', 'groups': sorted(only), 'why': ''}
                why = '增量替换后自校验没通过：' + '；'.join(probs[:3])
                self.log(why + '，改成整套重新替换', 'warn')
            except NeedFull as ex:
                why = str(ex)
                self.log(f'{why}，改成整套重新替换', 'warn')
            tell(None, why)
        t0 = time.time()
        res = self._apply_locked(swaps, progress, None)
        self._note_timing(None, time.time() - t0, len((self.state.get('inc') or {}).get('sigs') or {}))
        self._save_state()
        return res[0], res[1], {'mode': 'full', 'groups': [], 'why': why}

    # ------------------------------------------------------------ apply
    @classmethod
    def _norm_swaps(cls, swaps):
        swaps = swap_list(swaps)
        keys = [cls.group_of(a, parts) for a, _, parts in swaps]
        if len(set(keys)) != len(keys):
            raise ValueError('同一个目标皮肤只能设置一个来源')
        return swaps

    def apply(self, swaps, progress=None, only=None):
        """swaps: [(目标A, 来源B)]。先还原旧改动，再按当前资源重新生成。
        only：只替换这些组（{'skin:A', 'home:A', 'cards'}），其它组的文件原样不动（见 _apply_locked）。"""
        swaps = self._norm_swaps(swaps)
        with self._cancel_scope() as ev:
            self._wait_precompute(swaps, progress)
            buf = gamefs.buffered()      # 游戏代码文件先还原再分几步打补丁：攒到最后，内容变了才写一次
            with self._io_lock, buf as wb, self._cancel_guard(buf, wb, ev):
                return self._apply_locked_or_full(swaps, progress, only)

    def _apply_locked_or_full(self, swaps, progress, only):
        """apply 在锁里的部分：only 为 None 整套；只替换选中的组时发现不能只做一部分，改成整套。"""
        if only is None:
            return self._apply_locked(swaps, progress, None)
        try:
            return self._apply_locked(swaps, progress, set(only))
        except NeedFull as ex:
            # 2026-12-14 复核：发现冲突时选中组的文件、主数据、游戏代码补丁已经还原了，停在这里游戏就是半套。
            # 同一把锁里直接按全部设置整套重做（结果和一键替换「全部重新替换」一样），报告里写明
            self.log(f'只替换选中的项：{ex}，改成按全部设置整套重新替换', 'warn')
            changed, report = self._apply_locked(swaps, progress, None)
            return changed, [f'只替换选中的项时发现{ex}；为了不漏改，已按全部设置整套重新替换'] + list(report)

    @staticmethod
    def group_of(a, parts):
        """一组替换的键：主页插画替换是 home:插画ID，其它（主战者换皮、一代主战者、借底子）是 skin:皮肤ID。"""
        if parts == SLEEVE_PARTS:
            return f'sleeve:{a}'
        return f'home:{a}' if parts == ('home',) else f'skin:{a}'

    def _guess_group(self, name, applied, classic_pairs):
        """旧版记录里没写组：按资源名和当时的方案推断。认不出返回 None（只在全部替换时处理）。"""
        if name == MASTER_NAME:
            return 'master'
        home = HOME_ASSET.search(name) is not None
        homes = [a for a, _, parts in applied if parts == ('home',)]
        skins = [a for a, _, parts in applied if parts != ('home',)] + [str(a) for a, _ in classic_pairs]
        if home:
            for a in homes:
                if is_skin_asset(name, a):
                    return f'home:{a}'
        for a in skins:
            if is_skin_asset(name, a):
                return f'skin:{a}'
        return None

    def _revert_code_locked(self):
        """整体替换前只还原游戏代码补丁（和 _revert_locked 里代码那部分一样），文件记录不动。"""
        n = 0
        if self.state.get('hotfix'):
            n += filememo.call(self._code_patch().__name__ + '.revert', self._code_patch().revert, self.state['hotfix'])
            self.state['hotfix'] = {}
        if not self.is_intl():
            try:
                n += filememo.call('park.revert', parkpatch.revert, self.data_dir)
            except Exception:
                pass
            self.state['park'] = []
            self._phone_sync()
        try:
            for p in filememo.call('hotfix.repair', hotfix.repair, self.data_dir):
                self.log(f'已修复游戏代码 {p}：判断高级异画的函数入口损坏（会导致打开牌组/手牌时卡死）')
        except Exception:
            pass
        self._save_state()
        return n

    def _settle_files(self):
        """整体替换前核对上次写进游戏的文件：游戏里还是工具写的那份、备份也在的，返回它们的哈希（留着不还原）；
        被游戏换掉或备份丢了的，和整体还原时一样：不拷回、删备份、去掉记录。"""
        files = self.state.get('files', {})
        intact = set()

        def ours(h, rec):
            try:
                return gamefs.FS.getsize(self._path(h)) >= 0 and sha1(gamefs.FS.read(self._path(h))) == rec.get('new')
            except OSError:
                return False
        self._fetch_ahead([(h, rec) for h, rec in files.items() if not self._backup_ok(h, rec) and ours(h, rec)])
        for h, rec in list(files.items()):
            p, bp = self._path(h), self._backup_path(h)
            ok = False
            good = self._backup_ok(h, rec)
            if not good:
                try:
                    if gamefs.FS.getsize(p) >= 0 and sha1(gamefs.FS.read(p)) == rec.get('new'):
                        good = self._recover_backup(h, rec)
                        if not good and self.is_intl():
                            # 国际服下载不到原版：等多久都一样，别拦住其它替换；这个文件保持现在的样子，记录留着
                            self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，国际服取不回原版，这个文件保持现在的样子', 'warn')
                            self._stuck[h] = rec
                            continue
                        if not good:
                            # 取不回原版：不能删记录（删了下次会把改过的文件当原版存成备份），这次替换先停下
                            raise RuntimeError(f'{rec.get("name") or h} 是本工具改过的，原版备份丢了或不完整（卸载重装过工具、或备份时磁盘满了），'
                                               '从官方资源服务器也没取回原版。请连上网络后再替换。')
                except OSError:
                    pass
            if good:
                try:
                    st = rec.get('stat')
                    if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                        ok = True           # 修改时间和大小都和写完时一样：不用读整个文件算校验值
                    else:
                        exp = rec.get('size')
                        n = gamefs.FS.getsize(p)
                        if n >= 0 and (exp is None or n == exp):
                            ok = sha1(gamefs.FS.read(p)) == rec.get('new')
                except OSError:
                    ok = False
            if ok:
                intact.add(h)
                continue
            if os.path.exists(bp):
                os.remove(bp)
            self._mirror_drop(h)
            files.pop(h, None)
        self._save_state()
        return intact

    def quick_intact(self):
        """上次整体替换写进游戏的文件和改过的游戏代码，都还是写完时的样子吗（只比修改时间和大小，几毫秒）。
        备份也要都在。旧记录没有 stat 的一律当不确定（返回 False）。"""
        files = self.state.get('files') or {}
        code = self.state.get('code_stat') or {}
        if not files and not code:
            return False
        try:
            for h, rec in files.items():
                st = rec.get('stat')
                if not st or list(gamefs.FS.stat_key(self._path(h)) or []) != list(st):
                    return False
                if not os.path.exists(self._backup_path(h)):
                    return False
            for p, st in code.items():
                if list(gamefs.FS.stat_key(p) or []) != list(st or []):
                    return False
        except OSError:
            return False
        return True

    def code_files(self):
        """替换可能改的游戏代码文件（热更新程序集各副本、乐园小人那份、国际服 GameAssembly.dll）。"""
        ps = set((self.state.get('hotfix') or {}).keys())
        try:
            ps.update(self._code_patch().copies(self.data_dir))
        except Exception:
            pass
        if not self.is_intl():
            try:
                ps.update(parkpatch.copies(self.data_dir))
            except Exception:
                pass
        return sorted(ps)

    def _recover_backup(self, h, rec):
        """游戏里还是本工具写的那份、备份却丢了：从官方取回原版补成备份（也补「卸载保留」的副本）。成功返回 True。
        2026-12-18 手机体检包：卸载重装工具后，早期建的备份没有保留副本，主数据等 4 个文件的原版丢了。以前整体替换前的
        整理和「全部还原」都直接删掉记录：游戏里留着改过的文件，下次替换还会把它当原版存成备份，原版就再也找不回。"""
        try:
            row = self._row_by_h(h, rec.get('name'))
            if row is None:
                return False
            raw = self._fetch_original(row)
            if raw is None or not self._verify(row, raw):
                return False
            self._write_backup(self._backup_path(h), raw)
            self._mirror_put(h, raw)
            self.log(f'{rec.get("name") or h} 的原版备份丢了，已从官方资源服务器取回')
            return True
        except Exception as ex:
            self.log(f'取回 {rec.get("name") or h} 的原版失败：{ex}', 'debug')
            return False

    def _restore_file(self, h, rec, p, bp):
        """把本工具改过的文件还原成替换前的样子（备份原样拷回；替换前是别的 Mod 改过的，就回到 Mod 版）。"""
        gamefs.FS.copy_in(bp, p)

    def _put_back(self, items):
        """[(h, 记录)] 里还是工具写的那份、备份也完整的，拷回原版。按顺序返回 'back' 拷回了 /
        'gone' 被游戏换掉或没了，不动 / 'bad' 备份丢了或不完整，还没处理。"""
        def one(it):
            h, rec = it
            p, bp = self._path(h), self._backup_path(h)
            try:
                cur = gamefs.FS.read(p) if gamefs.FS.getsize(p) >= 0 else None
            except OSError:
                cur = None
            if cur is None or sha1(cur) != rec['new']:
                return 'gone'
            if not self._backup_ok(h, rec):
                return 'bad'
            self._restore_file(h, rec, p, bp)
            return 'back'
        items = list(items)
        out = _each(one, items)
        self._fetch_ahead([x for x, got in zip(items, out) if got == 'bad'])
        return out

    def _fetch_ahead(self, items):
        """备份丢了的不止一个时（重装过工具）：先同时下载官方原版进缓存，后面逐个恢复时直接用，不用一个一个等。
        头几个都失败、又等了很久 = 没网：剩下的十分钟内不再试，不让人干等。"""
        if self.is_intl() or len(items) < 2:
            return
        rows = [r for r in (self._row_by_h(h, rec.get('name')) for h, rec in items) if r]
        self.log(f'有 {len(rows)} 个文件的原版备份丢了，正在从官方资源服务器取回…', 'info')
        t0, okd, bad = time.time(), [], []
        fails = self.__dict__.setdefault('_fetch_fails', {})

        def one(row):
            if len(bad) >= 4 and not okd and time.time() - t0 > 20:
                fails.setdefault(row['h'], time.time())
                return
            try:
                (okd if self._fetch_original(row) is not None else bad).append(1)
            except Exception:
                bad.append(1)
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(one, rows))

    def _row_by_h(self, h, name=None):
        rows = self._rows()
        row = rows.get(name) if name else None
        if row is not None and row['h'] == h:
            return row
        return next((r for r in rows.values() if r['h'] == h), None)

    def _revert_files(self, hs):
        """把这些缓存文件原样拷回（被游戏更新过的不动）。返回拷回的个数。"""
        n = 0
        files = self.state.get('files', {})
        items = [(h, files[h]) for h in dict.fromkeys(hs) if files.get(h)]
        for (h, rec), got in zip(items, self._put_back(items)):
            p, bp = self._path(h), self._backup_path(h)
            if got == 'back':
                n += 1
            elif got == 'bad':
                if not self._recover_backup(h, rec):
                    self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，也没能取回原版，这个文件没还原', 'warn')
                    self._stuck[h] = rec              # 记录留着，以后还能再试
                    continue
                self._restore_file(h, rec, p, bp)
                n += 1
            if os.path.exists(bp):
                os.remove(bp)
            self._mirror_drop(h)
            files.pop(h, None)
        return n

    def _apply_locked(self, swaps, progress, only=None, auto=False):
        """only=None 整套；only=组集合：只重新生成这些组的文件，主数据和游戏代码按完整方案重算。
        auto=True（一键替换的增量模式）：没选中的组设置没变，直接用当前设置；
        auto=False（「只替换选中的」）：没选中的组保持游戏里现在的样子（用上次替换时的设置）。"""
        prev = json.loads(json.dumps(self.state or {}))
        keep = {}                       # 部分替换时没选中、原样保留的文件记录
        saved = None                    # 部分替换时临时换掉的设置（结束后恢复）
        temp = {}
        self._intact = None             # 整体替换时：上次写的、还完好的文件（见 _settle_files）
        self._stuck = {}
        # 增量记录：先按当前设置算好各组签名（下面会临时换掉设置），这次写完后游戏里应是的签名 = 选中组用新的、其它沿用
        self._inc_only = None
        cur_sigs = self.group_sigs(swaps)
        self._inc_env = self.inc_env()
        old_inc = prev.get('inc') if isinstance(prev.get('inc'), dict) else {}
        old_ok = old_inc.get('ver') == INC_VER and old_inc.get('env') == self._inc_env and not prev.get('inc_dirty')
        if only is None:
            self._inc_target = dict(cur_sigs)
        else:
            base = dict(old_inc.get('sigs') or {}) if old_ok else {}
            self._inc_target = {g: s for g, s in base.items() if g not in only}
            self._inc_target.update({g: s for g, s in cur_sigs.items() if g in only})
            # 没选中的组沿用上次记的签名（auto 时按理和当前一样；不一样说明漏选了，写完后的自校验会查出来）
        self._inc_skip = set()
        self._inc_contrib = {}
        self.state['inc_dirty'] = True          # 正常写完才清掉；中途出错下次整套重做
        self.state['inc_started'] = time.time()  # 界面「上次替换没有正常完成」按它认是不是同一次（2026-12-21）
        self.state.pop('fp', None)              # 7. 界面的「设置没变就跳过」指纹作废（server._do_apply 写完才重新记）
        self._save_state()
        self._inc_only = set(only) if only is not None else None
        if only is None:
            # 2026-12-11 提速：不再整体还原（几百个文件从备份拷回、删备份，算完再备份、全部重写）。
            # 只还原游戏代码补丁；上次写进去、现在还完好的文件留在游戏里（原版在备份里，_read_orig 读备份），
            # 写入时内容没变的跳过，不再生成的才还原（见 _apply_inner 的写入段）。
            self._revert_code_locked()
            self._intact = self._settle_files()
            eff = swaps
            sel = swaps
        else:
            prev_applied = swap_list(prev.get('applied') or [])
            prev_classic = [(str(a), str(c)) for a, c in prev.get('classic') or []]
            if auto:
                # 一键替换的增量模式：没选中的组设置没变，直接用当前设置；只把自定义卡面、战场背景限制到选中的
                # （这两项按 self.custom_cards / self.stages 生成文件），全部的另存一份给联动风格让位、写状态用
                eff = list(swaps)
                sel = [x for x in eff if self.group_of(x[0], x[2]) in only]
                saved = {k: getattr(self, k) for k in ('custom_cards', 'stages')}
                cc_all = norm_custom_cards(self.custom_cards)
                self.custom_cards = {c: v for c, v in cc_all.items() if f'customcard:{c}' in only}
                self._eff_custom_cards = cc_all
                st_all = stagemod.norm_stages(self.stages)
                self.stages = {k: v for k, v in st_all.items() if f'stage:{k}' in only}
                self._eff_stages = st_all
            else:
                # 没选中的组保持现在游戏里的样子，选中的组按新方案
                eff = [x for x in prev_applied if self.group_of(x[0], x[2]) not in only] + \
                      [x for x in swaps if self.group_of(x[0], x[2]) in only]
                home_targets = {x[0] for x in eff if x[2] == ('home',)}
                eff_clean = []
                for a, b, parts in eff:
                    if parts not in (('home',), SLEEVE_PARTS) and a in home_targets and wants(parts, 'home'):
                        keep_p = tuple(k for k in (parts or PART_KEYS) if k != 'home')
                        if not keep_p:
                            continue
                        eff_clean.append((a, b, keep_p))
                    else:
                        eff_clean.append((a, b, parts))
                eff = eff_clean
                sel = [x for x in eff if self.group_of(x[0], x[2]) in only]
                saved = {k: getattr(self, k) for k in ('classic', 'card_art', 'card_style', 'card_quiet',
                                                       'card_style_keepvoice', 'card_style_voice', 'card_faces',
                                                       'custom_cards', 'foil_scenes', 'avatar', 'stages',
                                                       'stage_swaps')}
                if 'avatar' not in only:        # 乐园小人没选中：保持游戏里现在的样子
                    self.avatar = [tuple(x) for x in prev.get('avatar') or [] if len(x) == 3]
                self.classic = [x for x in prev_classic if f'skin:{x[0]}' not in only] + \
                               [(str(a), str(c)) for a, c in (saved['classic'] or []) if f'skin:{a}' in only]
                prev_custom = norm_custom_cards(prev.get('custom_cards'))
                eff_custom = {cid: v for cid, v in prev_custom.items() if f'customcard:{cid}' not in only}
                eff_custom.update({cid: v for cid, v in norm_custom_cards(saved['custom_cards']).items()
                                   if f'customcard:{cid}' in only})
                self.custom_cards = {cid: v for cid, v in eff_custom.items() if f'customcard:{cid}' in only}
                self._eff_custom_cards = eff_custom
                prev_st = stagemod.norm_stages(prev.get('stages'))
                eff_st = {k: v for k, v in prev_st.items() if f'stage:{k}' not in only}
                eff_st.update({k: v for k, v in stagemod.norm_stages(saved['stages']).items() if f'stage:{k}' in only})
                self.stages = {k: v for k, v in eff_st.items() if f'stage:{k}' in only}
                self._eff_stages = eff_st
                # 场景互换只改主数据（每次按完整方案重算）：没选中的场地保持游戏里现在的样子
                prev_ss = stagemod.norm_stage_swaps(prev.get('stage_swaps'))
                eff_ss = {k: v for k, v in prev_ss.items() if f'stageswap:{k}' not in only}
                eff_ss.update({k: v for k, v in stagemod.norm_stage_swaps(saved['stage_swaps']).items()
                               if f'stageswap:{k}' in only})
                self.stage_swaps = eff_ss
                if 'cards' not in only:
                    self.card_art = [int(c) for c in prev.get('card_art') or []]
                    self.card_style = norm_styles(prev.get('card_style'))
                    self.card_quiet = [int(c) for c in prev.get('card_quiet') or []]
                    self.card_style_keepvoice = [int(c) for c in prev.get('card_style_keepvoice') or []]
                    self.card_style_voice = True
                    self.card_faces = norm_faces(prev.get('card_faces'))
                    self.foil_scenes = norm_foil_scenes(prev.get('foil_scenes'))
            # 4. 「只替换选中的」：没选中的组用的是游戏里现在的（旧）设置，选中组的结果可能受它们影响（跨组：比如没应用的
            # 新换皮 X←A 让 A 不挂边框）。选中组的签名按这次实际用的设置算；和按当前全部设置算的不一样，下次一键替换必须重做
            if not auto:
                try:
                    eff_sigs = self.group_sigs(eff)
                except Exception:
                    eff_sigs = None          # 算不出来（旧方案里有已删的 Mod 等）：选中组都记成下次必须重做，别在这里抛出去
                for g in only:              # 抛出去的话前面换上的临时设置不会恢复（try/finally 在后面才开始）
                    if eff_sigs is None:
                        self._inc_skip.add(g)
                        continue
                    if g in eff_sigs:
                        self._inc_target[g] = eff_sigs[g]
                    if eff_sigs.get(g) != cur_sigs.get(g):
                        self._inc_skip.add(g)
            temp = {k: getattr(self, k) for k in saved}     # 这次临时设的对象（结束时只恢复还是它们的）
            # 只还原选中组的文件 + 主数据（所有组共用，每次按完整方案重算）+ 游戏代码补丁
            # 下面要直接改游戏里的文件了：之后不能再取消（2026-12-21）。在这之前取消，临时设置靠外层 finally 恢复
            try:
                self._cancel_close()
            except Cancelled:
                for k, v in saved.items():
                    if getattr(self, k) is temp.get(k):
                        setattr(self, k, v)
                self._eff_custom_cards = self._eff_stages = None
                self._inc_only = None
                raise
            files = self.state.get('files', {})
            drop = []
            for h, rec in files.items():
                g = rec.get('group') or self._guess_group(rec['name'], prev_applied, prev_classic)
                gs = set(rec.get('groups') or ([g] if g else []))
                if rec['name'] == MASTER_NAME or g in only or gs & only:
                    drop.append(h)
                else:
                    keep[h] = dict(rec, group=g) if g else dict(rec)
            self._revert_files(drop)
            if self.state.get('hotfix'):
                filememo.call(self._code_patch().__name__ + '.revert', self._code_patch().revert, self.state['hotfix'])
                self.state['hotfix'] = {}
            try:
                filememo.call('hotfix.repair', hotfix.repair, self.data_dir)
            except Exception:
                pass
            self._save_state()
        try:
            memuse.wipe(self._spool_dir())
            res = self._apply_inner(swaps if only is None else eff, sel, progress, only, keep, prev)
        finally:
            pool = getattr(self, '_classic_pool', None)
            if pool is not None:                         # 预开的子进程没用上（中途出错等）：关掉
                self._classic_pool = None
                pool.shutdown(wait=False, cancel_futures=True)
            if saved:
                # 5. 2026-12-14 复核：替换期间界面改了自定义卡面/战场背景等（set_custom_cards、载入配置都不拦），
                # 属性已经换成新对象：不能再恢复成开始时的旧值，不然新设置永远写不进去
                for k, v in saved.items():
                    if getattr(self, k) is temp.get(k):
                        setattr(self, k, v)
            self._inc_only = None
            self._eff_custom_cards = None
            self._eff_stages = None
        # 正常写完：记下这次之后游戏里各组是按什么设置生成的，清掉「未收尾」标记
        skip = set(self._inc_skip)
        if only is not None and old_ok:
            skip |= set(old_inc.get('skip') or []) - set(only)
        elif only is not None:
            skip |= set(self._inc_target)       # 没有可信的旧记录：都当作要重做（下次整套）
        self.state['inc'] = {'ver': INC_VER, 'env': self._inc_env, 'sigs': self._inc_target, 'skip': sorted(skip)}
        self.state['inc_dirty'] = False
        self._save_state()
        return res

    @staticmethod
    def _classic_yields(swaps):
        """一代主战者让给普通换皮的部分：{目标: {部分}}。"""
        out = {}
        for a, _, parts in swaps:
            if parts and parts not in (('home',), SLEEVE_PARTS) and not wants(parts, 'model'):
                out.setdefault(str(a), set()).update(p for p in parts if p != 'subtitle')
        return out

    def _classic_donor_models(self, plan, results, donors):
        return {a: (b, results.get(k, (None,))[0]) for k, (a, b, nb, na) in enumerate(plan)
                if (a, b, self.CLASSIC_DONOR_PARTS) in donors and na == f'Prefabs/LeaderSkin/class_{a}'}

    def _apply_inner(self, swaps, sel, progress, only, keep, prev):
        """swaps：完整生效的方案（主数据、代码补丁按它算）；sel：这次要重新生成文件的部分。"""
        self._stage_swap_skipped, self._stage_swap_rows = [], 0
        if self.meta_status()['broken']:
            raise RuntimeError('游戏的资源索引现在处于被重置的状态，请先在顶部点“一键恢复”，再进行替换')
        self.backup_meta_if_healthy()
        rows = self._rows()
        os.makedirs(self.backup_dir, exist_ok=True)
        report = []
        stats = {'changed': 0, 'skipped': 0, 'failed': 0, 'too_big': 0, 'labels': 0, 'no_target': 0, 'native': 0}
        # 普通换皮包含主战者模型的目标，一代主战者整个让出来；只换了一部分（比如只换「对战立绘」用二代原生的开战立绘，
        # 2026-12-01 用户：「让一代的巴巴洛丝兼容二代的巴巴洛丝的开战立绘」）时一代照常做，只跳过那几部分
        user_targets = {a for a, _, parts in swaps if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
        self._classic_yield = self._classic_yields(swaps)
        donors = self._classic_donor_swaps(user_targets)
        sel_donors = donors if only is None else [d for d in donors if f'skin:{d[0]}' in only]
        self._plan_groups = []
        self._classic_pool = self._classic_prewarm(only)
        plan, results, total = self._compute(sel + sel_donors, rows, stats, progress, self._apply_cancel)
        self._cancel_point()
        plan_groups = getattr(self, '_plan_groups', [])
        groups = _GroupLog()            # 哈希 → 组（写进状态记录，下次可以只替换某一组）；contrib 记下所有写过它的组

        # 借来的模型包（一代骨骼写在它上面）：{A: (底子 ID, 明文 或 None)}
        donor_models = self._classic_donor_models(plan, results, donors)
        files = memuse.Files(self._spool_dir())       # 取内容要用 memuse.data()
        ks = [k for k in sorted(results) if results[k][0] is not None]
        sealed, sp = {}, memuse.Spool(self._spool_dir())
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
            if add.get('skipped') or add.get('failed') or add.get('too_big') or add.get('kept_voice') or add.get('kept'):
                # 结果取决于下载状态 / 偶发失败：这组下次一键替换也重做（增量替换）
                self._inc_skip.add(plan_groups[k] if k < len(plan_groups) else
                                   self.group_of(a, next((p for x, y, p in sel + sel_donors if x == a and y == b), None)))
            if fitted is not None:
                dst = rows[na]
                files[dst['h']] = (na, sealed.pop(k))
                if k < len(plan_groups):
                    groups[dst['h']] = plan_groups[k]
                else:
                    parts = next((p for x, y, p in sel + sel_donors if x == a and y == b), None)
                    groups[dst['h']] = self.group_of(a, parts)
        self._cache_prune()
        frame_groups = {}
        frame_slots = self._classic_frame_slots(rows, user_targets, swaps)
        kept = []
        before_classic = dict(files)
        self._cancel_point()
        if only is None:
            classic_done = self._classic_files(rows, user_targets, files, stats, report, progress, total,
                                               donor_models, frame_slots, frame_groups)
        else:
            all_classic = list(self.classic or [])
            orig_classic = self.classic
            self.classic = part_classic = [x for x in all_classic if f'skin:{x[0]}' in only]
            before = set(files)
            try:
                classic_done = self._classic_files(rows, user_targets, files, stats, report, progress, total,
                                                   donor_models, frame_slots, frame_groups)
            finally:
                if self.classic is part_classic:     # 期间界面改了一代主战者方案：用新的，别恢复成旧的
                    self.classic = orig_classic
            kept = [x for x in (prev.get('classic') or []) if f'skin:{x[0]}' not in only]
            classic_done = kept + list(classic_done)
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
        self._custom_card_files(rows, files, groups, stats, report, progress, total)
        before_x = dict(files)
        if progress and self.card_style:
            progress(max(0, total - 1), total, '卡牌风格：准备要写的文件…')
        self._xstyle_files(rows, files, groups, stats, report)
        for h in files:
            if before_x.get(h) is not files[h]:
                groups.touch(h, 'cards')     # 联动风格写的、或校正过卡面引用的（可能是别的项生成的材质）
        self._stage_files(rows, files, groups, stats, report, progress, total)
        for a, b, _ in (donors if only is None else sel_donors):
            report.append(f'一代主战者：{self._skin_label(a)} 是特殊皮肤，模型借用了普通皮肤 {self._skin_label(b)} 的底子，'
                          f'进化和超进化改用通用效果')

        # 主数据：字幕/名字 + 让原皮肤按来源的豪华进化方式演出（BaseSkinId/SkinType），保持文件大小不变
        mrow = rows.get(MASTER_NAME)
        self._vsown_ids = []
        self._cancel_point()
        if progress:
            progress(max(0, total - 1), total, '改写主数据（名字、字幕、演出设置）…')
        if mrow:
            mdata = self._read_orig(mrow)
            if mdata:
                out, n_labels, n_evo = self._rewrite_master(mdata, swaps + donors, classic_done, donors, frame_slots)
                if not (n_labels or n_evo):
                    self._vsown_ids = []
                if n_labels or n_evo:
                    fitted = fit_size('master', out, mrow['l'])
                    if fitted is None:
                        self._vsown_ids = []
                        report.append('主数据：改完后放不下，跳过字幕与进化演出设置')
                    else:
                        files[mrow['h']] = (MASTER_NAME, xor_file(fitted, mrow['e']))
                        stats['labels'] = n_labels
                        stats['evolve'] = n_evo
                        if n_evo and swaps:
                            report.append('主数据：已让原皮肤按来源皮肤的方式加载进化演出/战斗边框/进化点插图，并同步立绘摆放位置')
                        if self.card_art:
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
                for t, why in getattr(self, '_stage_swap_skipped', None) or []:
                    report.append(f'场景互换：{t} 号场地没换（{why}）')
        # 2026-12-11：选了联动风格但没下载数据包的卡，替换时只能保持原版。放在主数据那段外面：哪怕这次主数据没改，也要告诉用户。
        x_miss = self.xstyles_missing()
        if x_miss:
            try:
                x_lab = self._labels(rows)[0]
            except Exception:
                x_lab = {}         # 只是报告里的卡名，读不到就写卡 ID，别因此让替换失败
            x_names = '、'.join(str(x_lab.get(f'CN_{c}') or c) for c in x_miss)
            # 复核 2026-12-11：数据包下载过、但版本旧没有这个风格时也会走到这里，不能一律说「还没有下载」
            if xstyle.available():
                report.append(f'卡牌风格：{x_names} 选的是联动风格，但现有的联动风格数据包里没有这些风格，这次保持原版；'
                              f'到「卡牌风格」页重新下载最新的数据包，下载好后再点「一键替换」')
            else:
                report.append(f'卡牌风格：{x_names} 选的是联动风格，但还没有下载联动风格数据包，这次保持原版；'
                              f'到「卡牌风格」页点「下载联动风格数据包」，下载好后再点「一键替换」')

        # 增量替换的防漏改：这次生成的文件也属于没选中的组（多项共用一个文件、新加的项写到了别的项的文件上）→ 退回整套
        self._inc_contrib = contrib = {h: set(v) for h, v in groups.contrib.items()}
        if mrow and mrow['h'] in files:
            contrib[mrow['h']] = {'master'}
        if only is not None and _inc_guard():
            clash = sorted(short(keep[h].get('name', h)) for h in files if h in keep)
            extra = sorted({g for h in files for g in contrib.get(h, ()) if g != 'master' and g not in only})
            if clash or extra:
                raise NeedFull('这次要改的文件也属于没改的项（' + '、'.join((clash + extra)[:4]) + '），只重做一部分会漏改')

        # 写入：先备份原文件，再原子替换。之后不能再取消（2026-12-21）
        self._cancel_close()
        if progress:
            progress(total - 1, total, '写入游戏文件…')
        inc_target = getattr(self, '_inc_target', None) or {}
        inc_glob = self._global_sig(inc_target)
        written = {}
        code_rec = {}
        try:
            card_code = self.uses_foil_code()
            home_voice = self.home_voice_map(swaps, rows)
            gold_code = bool(self.frame_gold and self._can_gold() and getattr(self, '_gold_rows', 0))
            foil_scenes = norm_foil_scenes(self.foil_scenes)
            if foil_scenes and not self._can_foil():
                # 手机国际服没有 GameAssembly.dll 可改（界面上已灰掉），配置里带着别处的设置时直接忽略
                self.log('普卡显示为闪卡：手机国际服暂不支持，这次没有生效')
                foil_scenes = ()
            has_master = MASTER_NAME in {n for n, _ in files.values()}
            evo_ids = self.evo1_ids(swaps, classic_done)
            # 一代主战者「进化后立绘」（圣辉女剑士进化后面罩抬起，2026-12-08）：装了这种一代主战者才改游戏代码
            zevo = self.classic_zevo_wanted(classic_done)
            diag = bool(self.diag_battle) and not self.is_intl()
            diag_off = not diag and not self.is_intl() and self.diag_applied()     # 关掉后要把打过的诊断补丁摘掉
            tracker = self.tracker_wanted()
            trk_off = not tracker and not self.is_intl() and (self.tracker_applied() or self.tracker_outdated())
            vsown = [] if self.is_intl() or not has_master else list(getattr(self, '_vsown_ids', None) or [])
            want_code = (((card_code or home_voice or gold_code) and has_master) or foil_scenes or evo_ids or diag or zevo
                         or vsown or tracker)
            if want_code or (not self.is_intl() and (self.park_rules() or self.title_code())):
                self._phone_seed(report)
            else:
                # 只换皮、不改游戏代码时也查一遍：游戏更新了安装包、旧代码被旧版工具抬过版本号的话一进游戏就闪退，
                # 和这次换了什么无关。打开工具时游戏正开着会跳过那次检查（server._fix_phone_stale_code），这里补上（2026-12-17）
                self._phone_fix_stale(report)
            # 上次打过「进化后立绘」补丁、这次不要了（那位一代主战者换下来了）：也要走一遍把它摘掉
            zevo_off = not zevo and not self.is_intl() and bool(self.state.get('classic_zevo'))
            vsown_off = not vsown and not self.is_intl() and bool(self.state.get('vsown'))   # 名单清空了：把补丁摘掉
            if want_code or diag_off or zevo_off or vsown_off or trk_off:
                # 卡面异画的人物动画按卡 ID 加载：改游戏代码让普通卡按主数据里的映射去找异画的动画；
                # 主页插画的语音包按插画 ID 加载：同一张映射表，让没有语音的插画去加载来源插画的语音包；
                # 暗金卡框：战场上只按 StyleId 查表改成带 CardId 校验，阻止未装备风格的普通卡变暗金框；
                # 普卡变闪卡：仅拦截指定场景的视觉展示与全金卡组牌堆特效，不动抽卡包与合成数据
                patch = self._code_patch()
                code_rec, bad, skipped = filememo.call(
                    patch.__name__ + '.apply', patch.apply, self.data_dir,
                    card=bool(card_code and has_master),
                    home=bool(home_voice and has_master),
                    frame_gold=bool(gold_code and has_master),
                    foil_scenes=foil_scenes,
                    # 进化卡牌位置、诊断、进化后立绘只有国服的补丁有；国际服的 apply 不认这几个参数
                    # （2026-12-09 用户转来的国际服日志：从 12-06 起每次一键替换都报 unexpected keyword argument 'evo_ids'）
                    **({'evo_ids': evo_ids, 'diag': diag, 'zevo': zevo, 'vsown_ids': vsown,
                        'tracker': tracker} if not self.is_intl() else {}),
                )
                for p, why in bad:
                    report.append(f'游戏代码：认不出 {p}（{why}），这份没改，卡面效果或主页语音可能不完整')
                for p, ver, why in skipped:
                    # 旧版本热更新副本（游戏按版本号只加载最新的那份），改不动不影响游戏，不当失败报给用户
                    self.log(f'游戏代码：旧版本副本 {".".join(map(str, ver)) if ver else "?"} 当前游戏不会加载，'
                             f'已跳过（{why}）')
                if code_rec:
                    all_items = [it for its in code_rec.values() for it in (its if isinstance(its, list) else [its])]
                    wrote_il = any(isinstance(it, dict) and 'off' in it for it in all_items)
                    wrote_foil = any(isinstance(it, dict) and 'foil' in it for it in all_items)
                    wrote_evo = any(isinstance(it, dict) and 'evo' in it for it in all_items)
                    parts_desc = []
                    if card_code and has_master and (not bad or wrote_il):
                        parts_desc.append('让普通卡也加载异画的人物动画')
                    if home_voice and has_master and (not bad or wrote_il):
                        parts_desc.append('让没有语音的主页插画加载来源插画的语音')
                    if gold_code and has_master and (not bad or wrote_il):
                        parts_desc.append('修复战场非暗金卡误变暗金边框')
                    if foil_scenes and wrote_foil:
                        sc_txt = '、'.join(FOIL_SCENE_LABELS.get(s, s) for s in foil_scenes)
                        parts_desc.append(f'普卡显示为官方闪卡（仅生效于：{sc_txt}，不影响抽卡包）')
                    if evo_ids and wrote_evo:
                        parts_desc.append(f'{len(evo_ids)} 个主战者使用一代进化动画（进化卡牌放左上角）')
                    if zevo and any(isinstance(it, dict) and it.get('zevo') for it in all_items):
                        parts_desc.append('一代主战者进化后换成进化后的立绘')
                    if vsown and any(isinstance(it, dict) and it.get('vsown') for it in all_items):
                        parts_desc.append(f'{len(vsown)} 个主战者的对战开场立绘改成替换后的')
                    if diag and wrote_evo:
                        parts_desc.append('诊断：开局被踢回标题时把原因写进游戏日志')
                    if tracker and any(isinstance(it, dict) and it.get('tracker') for it in all_items):
                        parts_desc.append('记牌器：自己的卡组和牌写进游戏日志')
                    if parts_desc:
                        report.append(f'游戏代码：已修改 {len(code_rec)} 份（{"；".join(parts_desc)}）')
                if home_voice and has_master:
                    report.append(f'主页插画：{len(home_voice)} 张原本没有语音（{"、".join(home_voice)}），'
                                  f'已改成直接播放来源插画的语音和台词')
            park_rules = [] if self.is_intl() else self.park_rules()
            if self.avatar_morph_rules() and self.is_intl():
                report.append('乐园小人：国际服没有热更新代码，「无变身套装替换」这次没有生效')
            if not self.is_intl():
                try:
                    title = self.title_code()
                    n_pk, pk_bad, pk_skip = filememo.call('park.apply', parkpatch.apply, self.data_dir, park_rules, title)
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
                except Exception as ex:
                    park_done, title_done = [], None
                    if park_rules:
                        report.append(f'乐园小人：「无变身套装替换」写入游戏代码失败（{ex}）')
                    if self.title_code():
                        report.append(f'登录界面：写入游戏代码失败（{ex}）')
            else:
                park_done, title_done = [], None
                if titlescreen.norm_cfg(self.title_screen)['mode'] != 'off':
                    report.append('登录界面：国际服没有热更新代码，这次没有生效')
            self._park_done = park_done
            self._title_done = title_done
            self._apply_title_image(report, title_done)
            self._phone_sync()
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
                            foreign = self._make_backup(h, name, rows.get(name), p)
                    gamefs.FS.write_atomic(p, enc)
                gl = ['master'] if name == MASTER_NAME else sorted(contrib.get(h) or ([groups[h]] if groups.get(h) else []))
                r = {'name': name, 'new': new_sha, 'group': 'master' if name == MASTER_NAME else groups.get(h),
                     # 写完时的（修改时间, 大小）：下次方案没变时只比它就知道文件还在（quick_intact）
                     'stat': list(gamefs.FS.stat_key(p) or []),
                     # 增量替换：哪些组写的、按什么设置生成的（见 plan_incremental / verify_incremental）
                     'groups': gl, 'sig': self._file_sig(gl, inc_target, inc_glob)}
                if foreign:
                    r['foreign'] = True
                if len(enc) != (rows.get(name) or {}).get('l', len(enc)):
                    r['size'] = len(enc)               # 实验开关写入的更大文件：记下实际大小，_file_ok 认它
                return r, same
            try:
                done = _each(put, files.items())
            except BaseException as ex:
                done = getattr(ex, 'done', [])
                raise
            finally:
                for h, r in zip(files, done):          # 中途出错时，已经写进去的也要有记录
                    if r:
                        written[h] = r[0]
                        n_same += r[1]
            # 上次写过、这次不再生成的文件：拷回原版（部分替换时没选中的组 keep 不动）
            stale = [h for h in intact if h not in files and h not in keep]
            n_back = self._revert_files(stale)
            if intact:
                self.log(f'替换：{n_same} 个文件和游戏里一样没重写，还原了 {n_back} 个不再替换的文件', 'debug')
        finally:
            # 中途出错时，还没处理到的「上次写的文件」仍在游戏里、备份也在：记录要留着，不然以后没法还原
            _int = getattr(self, '_intact', None) or set()
            self._intact = None
            _cur = self.state.get('files', {})
            leftover = {h: _cur[h] for h in _int if h in _cur and h not in written}
            fresh = [v for v in written.values() if v['name'] != MASTER_NAME]
            written = {**self._stuck, **keep, **leftover, **written}
            self.state = {'engine': 'inplace', 'files': written, 'applied': [swap_record(*s) for s in swaps],
                          'grow': bool(self.allow_grow),
                          'card_art': [int(c) for c in self.card_art] if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'card_style': {str(k): int(v) for k, v in self.card_style.items()} if MASTER_NAME in
                          {v['name'] for v in written.values()} else {},
                          # 这次实际写进去的国际服联动风格（手机版 12-10 起不提供，用它判断要不要提示重新替换恢复原版）
                          'xstyles': sorted(self.xstyles_effective()),
                          'card_style_keepvoice': self.keepvoice_effective() if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'card_quiet': sorted(int(c) for c in self.card_quiet if int(c) in {int(x) for x in self.card_art})
                          if MASTER_NAME in {v['name'] for v in written.values()} else [],
                          'card_faces': self.faces_effective() if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'hotfix': code_rec,
                          'foil_scenes': foil_scenes if code_rec else [],
                          'classic_evo1': evo_ids if code_rec else [],
                          'classic_zevo': bool(zevo and code_rec),
                          # 开场 VS 立绘按自己编号加载的名单（2026-12-13）；有这一项说明替换时已经按新规则处理过
                          'vsown': sorted({int(x) for its in (code_rec or {}).values()
                                           for it in (its if isinstance(its, list) else [its])
                                           if isinstance(it, dict) for x in (it.get('vsown') or [])}),
                          'frame_gold': bool(self.frame_gold),
                          'frame_gold_cards': sorted(int(c) for c in self.frame_gold_cards),
                          'card_setfx': self.setfx_effective() if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'names': {str(k): str(v) for k, v in (self.names or {}).items()},
                          'avatar': [list(x) for x in (self.avatar or [])]
                          if MASTER_NAME in {v['name'] for v in written.values()}
                          or getattr(self, '_park_done', None) else [],
                          'park': [list(x) for x in (getattr(self, '_park_done', None) or [])],
                          'title': list(getattr(self, '_title_done', None) or []) or None,
                          'title_custom': bool(getattr(self, '_title_custom_done', False)),
                          # 写进游戏时的登录界面设置指纹（界面据此显示「已生效 / 未应用」）；没写成记 'failed'
                          'title_sig': self.title_sig() if self._title_ok() else 'failed',
                          'classic': [list(x) for x in classic_done],
                          'classic_frames': bool(self.classic_frames),
                          'classic_noframe': self.classic_noframe_effective(classic_done),
                          # 部分替换时没重做的（kept）还是上次的调整值
                          'classic_adjust': {**{c: v for c, v in (prev.get('classic_adjust') or {}).items()
                                                if c in {str(x[1]) for x in kept}},
                                             **self.classic_adjust_effective([x for x in classic_done if x not in kept])},
                          # 低画质开场 2D 立绘跟着位置调整走（2026-12-13）；部分替换时没重做、又调过入场立绘的沿用旧标记
                          # 2026-12-17 起也管低画质对战里的静态图（战斗头像框的调整）
                          'classic_vsimg_adj': (prev.get('classic_vsimg_adj', 0)
                                                if any(v for c, v in (prev.get('classic_adjust') or {}).items()
                                                       if c in {str(x[1]) for x in kept})
                                                else CLASSIC_VSIMG_ADJ),
                          'custom_cards': norm_custom_cards(
                              getattr(self, '_eff_custom_cards', None) if only is not None else self.custom_cards),
                          'stages': stagemod.norm_stages(
                              getattr(self, '_eff_stages', None) if only is not None else self.stages),
                          'stage_swaps': {k: v for k, v in stagemod.norm_stage_swaps(self.stage_swaps).items()
                                          if int(k) not in {t for t, w in getattr(self, '_stage_swap_skipped', None) or [] if w.endswith('没有下载')}}
                          if MASTER_NAME in {v['name'] for v in written.values()} else {},
                          # 部分替换时没重做的一代主战者还是旧生成方式做的，版本号沿用之前的
                          'classic_algo': (prev.get('classic_algo', '') if kept else classic.ALGO_VER) if classic_done else '',
                          'classic_ident': (prev.get('classic_ident', '') if kept else (self.classic_pack.ident if self.classic_pack else '')) if classic_done else '',
                          'sleeve1_algo': sleeve1.VER,
                          'lsm_cols': LSM_COLS_FIX,
                          # 增量替换的记录（_apply_locked 正常写完后更新、清掉 inc_dirty）和耗时
                          'inc': prev.get('inc'), 'inc_dirty': True, 'timing': prev.get('timing'),
                          'logic': APPLY_LOGIC, 'time': time.time()}
            self._save_state()
        stats['changed'] = len(fresh)
        if stats['native']:
            report.append(f'豪华进化演出：直接使用来源皮肤的原生进化特效（{stats["native"]} 项）、进化音效和战斗边框')
        if stats.get('native_frame'):
            report.append(f'战斗边框与进化点插图：直接使用来源皮肤的原生资源（{stats["native_frame"]} 项）')
        if stats.get('merged'):
            report.append(f'模型自带的进化动作/特效：{stats["merged"]} 个包已并入模型，随模型一起加载')
        if stats['no_target']:
            report.append(f'{stats["no_target"]} 项来源资源在原皮肤里没有对应位置（多为其它模式的图片），保持原样')
        if self._stuck:
            report.append(f'{len(self._stuck)} 个文件的原版备份丢了或不完整、也没能取回原版，这次没动它们，保持现在的样子')
        if progress:
            progress(total, total, '完成')
        self.last_stats = stats
        return stats['changed'], report

    def _spool_dir(self):
        return os.path.join(self.state_dir, 'spool')

    def _compute(self, swaps, rows, stats, progress=None, cancel=None, keep=True):
        """生成每一项要写入的内容（不碰游戏文件，结果进缓存）。返回 (plan, {k: (明文, 日志, 统计)}, total)。
        明文可能暂存在硬盘上，用 memuse.data() 取。keep=False（后台预先计算）：只放进缓存，不留结果；给一组目标时只留它们的。"""
        spool = memuse.Spool(self._spool_dir())

        def hold(k, res):
            if res[0] is None or keep is True or (keep and plan[k][0] in keep):
                return (spool.hold(res[0]),) + tuple(res[1:])
            return (None,) + tuple(res[1:])

        plan, plan_groups = [], []
        self._sleeve_fx = {}   # (目标卡背, c1_一代卡背) -> {一代贴图名: (二代贴图名, 是否借来当载体)}（_fit_item 用）
        merges = {}            # (A, 来源模型) -> [并进模型的来源依赖包]
        shares = {}            # (A, 来源包) -> [目标不会加载的来源共享依赖包]（原样并进去，CAB 名不改）
        lsm = self._lsm(rows)
        him_ids = self._him_ids(rows)
        deps = self._deps()
        skin_by_id, home_by_id = self._asset_index(rows)
        mem_srcs, src_ids = {}, {}
        for a, b, parts in swaps:
            grp = self.group_of(a, parts)
            if str(b).startswith(thirdmod.MOD_PREFIX) and parts != SLEEVE_PARTS:
                mf = thirdmod.load_mod(self.mods_dir, b)
                if not mf:
                    stats['no_target'] = stats.get('no_target', 0) + 1
                    continue
                assets = mf.get('assets') or {}
                base = self._mod_base(a, b, rows)
                base_set = skin_by_id.get(base, ()) if base else ()
                # 收集该 Mod 内按 orig_id 分组的资产，支持同一个包内多种来源编号资产各自映射到 a
                for nb, rec in sorted(assets.items()):
                    src_sid = str(rec.get('orig_id') or mf.get('orig_id') or '')
                    if not src_sid:
                        continue
                    if base and src_sid == base and nb in base_set:
                        # 底子皮肤自己的资源：下面按普通换皮排计划，读数据时用 Mod 里的这份
                        if thirdmod.has_mod_asset(self.mods_dir, b, rec):
                            mem_srcs[(a, nb)] = functools.partial(thirdmod.read_mod_asset, self.mods_dir, b, rec)
                            src_ids[(a, nb)] = base
                        continue
                    na = rep(nb, src_sid, a)
                    if BASE_ID_ASSET.search(nb):
                        continue
                    if not wants(parts, categorize(nb)):
                        if na in rows:
                            stats['excluded'] = stats.get('excluded', 0) + 1
                        continue
                    if na not in rows:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    if not thirdmod.has_mod_asset(self.mods_dir, b, rec):
                        stats['skipped'] = stats.get('skipped', 0) + 1
                        self._inc_note_skip(grp)
                        continue
                    mem_srcs[(a, nb)] = functools.partial(thirdmod.read_mod_asset, self.mods_dir, b, rec)
                    src_ids[(a, nb)] = src_sid
                    bound_m, mb_m = model_bound(rows, deps, src_sid)
                    if nb in bound_m:
                        if wants(parts, 'model') and rep(mb_m, src_sid, a) in rows:
                            merges.setdefault((a, mb_m), []).append(nb)
                            stats['merged'] = stats.get('merged', 0) + 1
                        continue
                    plan.append((a, b, nb, na))
                    plan_groups.append(grp)
                    shared = shared_deps(rows, deps, nb, na, src_sid)
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
                if not base:
                    continue
                b = base          # Mod 没带的部分（语音包等）用底子皮肤的，见 _mod_base
            if parts == SLEEVE_PARTS:
                # 卡背：整个材质包（主贴图、动态卡背的遮罩和特效设置）换成来源卡背的，包里的编号改成目标的；
                # 来源引用、目标不会加载的共享特效贴图（Card/Common/Foil/…）并进来（2026-12-01 用户要求加卡背替换）
                tid, fx_merge = b, []
                if str(b).startswith(thirdmod.MOD_PREFIX):
                    # 卡背 Mod（Mod 制作器做的、或别人改好的卡背材质包）：包里是底子卡背 Y 的材质包，
                    # 和二代卡背互换一样改编号放进目标；Y 引用、目标不会加载的闪卡特效贴图包并进来
                    mf = thirdmod.load_mod(self.mods_dir, b)
                    got = thirdmod.sleeve_asset(mf) if mf else None
                    raw = thirdmod.read_mod_asset(self.mods_dir, b, got[1]) if got else None
                    na = f'Sleeve/Materials/sleeve_{a}_M'
                    if raw is None or na not in rows:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    nb = got[0]
                    y = sleeve_id_of(nb)
                    mem_srcs[(a, nb)] = raw
                    src_ids[(a, nb)] = y
                    plan.append((a, b, nb, na))
                    plan_groups.append(grp)
                    shared = shared_deps(rows, deps, nb, na, y) if y != a and nb in rows else []
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
                    continue
                if sleeve1.is_classic(b):
                    # 一代卡背：借一个卡背材质包当底子（目标是静态的就用它自己），主贴图换成一代图案（见 _fit_item）；
                    # 豪华卡背（有动态效果）借二代动态卡背当底子，用到的闪卡贴图包并进来，材质参数改成一代的
                    if not self.sleeve1 or b[len(sleeve1.PREFIX):] not in self.sleeve1.items:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    fxd = self.sleeve1.fx(b)
                    tid = self._sleeve_template(a, rows, anim=bool(fxd))
                    if fxd:
                        spec, fx_merge = self._sleeve_fx_plan(fxd, rows)
                        self._sleeve_fx[(a, b)] = spec
                nb, na = f'Sleeve/Materials/sleeve_{tid}_M', f'Sleeve/Materials/sleeve_{a}_M'
                if nb in rows and na in rows:
                    plan.append((a, b, nb, na))
                    plan_groups.append(grp)
                    shared = (shared_deps(rows, deps, nb, na, tid) if tid != a and not fx_merge else []) + fx_merge
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
                else:
                    stats['no_target'] = stats.get('no_target', 0) + 1
                continue
            frames = frame_native(lsm.get(a), lsm.get(b), parts)
            bound, mb = model_bound(rows, deps, b)
            hb = None
            a_has_home = HOME_PREFAB + a in rows
            if parts != ('home',) and wants(parts, 'home') and a_has_home:
                hb = self._home_source(rows, b, lsm, him_ids)
            for nb in sorted(skin_by_id.get(b, ())):
                if parts != ('home',) and HOME_ASSET.search(nb) and hb and hb != b:
                    continue
                na = rep(nb, b, a)
                if BASE_ID_ASSET.search(nb):
                    if wants(parts, 'evolve'):
                        stats['native'] = stats.get('native', 0) + 1     # 进化特效按 BaseSkinId 直接加载来源皮肤的原生资源
                    continue
                if frames and na not in rows and FRAME_ASSET.search(nb):
                    stats['native_frame'] = stats.get('native_frame', 0) + 1   # 战斗边框/进化点框同样直接用来源的
                    continue
                if nb in bound:
                    # 模型自己的进化时间轴、时间轴里生成的特效：跟着模型走，并进模型的主文件
                    if wants(parts, 'model') and rep(mb, b, a) in rows:
                        merges.setdefault((a, mb), []).append(nb)
                        stats['merged'] = stats.get('merged', 0) + 1
                    elif na in rows:
                        stats['excluded'] = stats.get('excluded', 0) + 1
                    continue
                if not wants(parts, categorize(nb)):
                    if na in rows:
                        stats['excluded'] = stats.get('excluded', 0) + 1   # 用户选择不替换这一部分
                    continue
                if na not in rows:
                    stats['no_target'] = stats.get('no_target', 0) + 1     # 原皮肤没有的来源资源，无法替换
                    continue
                plan.append((a, b, nb, na))
                plan_groups.append(grp)
                shared = shared_deps(rows, deps, nb, na, b)
                if shared:
                    # 来源包引用的共享包（网易做的主页插画把特效材质/贴图拆成了十几个小包），
                    # 游戏只按目标资源的依赖清单加载，目标没有的那些要并进来，否则材质丢失、画面出现紫色色块
                    shares.setdefault((a, nb), []).extend(shared)
                    stats['shared'] = stats.get('shared', 0) + len(shared)
            if hb and hb != b:
                # 主页语音包也要跟着换（2026-12-09 用户：「二代主战替换会连带替换主界面，但是主界面互动语音没换」——
                # 主页索引不收 sound/，插画换成了来源的，语音包还是原来的）
                for nb in sorted(home_by_id.get(hb, ())) + self._home_bank_files(rows, hb):
                    na = rep(nb, hb, a)
                    if na not in rows:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    plan.append((a, hb, nb, na))
                    plan_groups.append(grp)
                    shared = shared_deps(rows, deps, nb, na, hb)
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
        self._plan_groups = plan_groups
        total = len(plan) + 1

        # 先全部过一遍（来源和目标都按原始内容）：改名表要先收齐。
        # 2026-12-20：以前把所有来源都留在内存里，换的皮肤越多占得越多；现在只留前 SRC_KEEP 这么多，其余的用到时再读
        cab_maps, srcs, kept_src = {}, {}, 0

        def source(a, nb):
            d = mem_srcs.get((a, nb))            # 第三方 Mod 的是读取函数，一代卡背等是现成的内容
            if d is None:
                return self._read_orig(rows[nb]) if nb in rows else None
            return d() if callable(d) else d

        def add_cabs(a, data):
            if data and data[:7] == b'UnityFS':
                for cab in bundle_cabs(data):
                    cab_maps.setdefault(a, {})[cab] = 'CAB-' + hashlib.md5(f'{cab}>{a}'.encode()).hexdigest()

        for k, (a, b, nb, na) in enumerate(plan):
            _check(cancel)
            if progress:
                progress(0, total, f'读取 {os.path.basename(nb)}')
            data = source(a, nb)
            add_cabs(a, data)
            if data is None or kept_src + len(data) <= SRC_KEEP:
                srcs[(a, nb)] = data
                kept_src += len(data or b'')
            memuse.done(len(data or b''))
        # 要并进模型的来源依赖包（改名规则和其它来源包一致，模型里对它们的引用才对得上）
        embeds = {}
        for (a, mb), names in merges.items():
            got = []
            for nb in names:
                data = source(a, nb)
                if not data or data[:7] != b'UnityFS':
                    stats['skipped'] = stats.get('skipped', 0) + 1
                    self._inc_note_skip(f'skin:{a}')
                    continue
                add_cabs(a, data)
                got.append((nb, data))
            embeds[(a, mb)] = got
        for (a, nb), names in shares.items():
            for dn in names:
                data = source(a, dn)
                if data and data[:7] == b'UnityFS':
                    embeds.setdefault((a, nb), []).append((dn, data, True))
                else:
                    # 要并进来的共享包读不到（没下载）：结果取决于下载状态，这组下次也重做
                    k0 = next((i for i, x in enumerate(plan) if x[0] == a and x[2] == nb), None)
                    self._inc_note_skip(plan_groups[k0] if k0 is not None and k0 < len(plan_groups) else f'skin:{a}')

        def fit(*args):
            args = list(args)
            if callable(args[6]):
                args[6] = args[6]()
                if args[6] is None:
                    return None, [f'跳过（来源读不到了）：{args[4]}'], {'skipped': 1}
            n = len(args[6])
            try:
                with memuse.gate.room(0.6, functools.partial(_check, cancel)):      # 内存不够时等前面的做完
                    return self._fit_item(*args)
            finally:
                args[6] = None
                memuse.done(n * 3)          # 贴图解开后比文件大得多

        results, todo, futures = {}, [], {}
        video_pool = ThreadPoolExecutor(max_workers=2)    # 视频编码一开始就放到后台线程，和模型包处理全程并行
        try:
            for k, (a, b, nb, na) in enumerate(plan):
                late = (a, nb) not in srcs              # 没留在内存里的：算缓存键时读一次，真要生成时再读一次
                data = source(a, nb) if late else srcs.pop((a, nb))
                dst = rows[na]
                if data is None:
                    results[k] = (None, [f'跳过（来源未下载）：{nb}'], {'skipped': 1})
                    continue
                if not self._file_ok(dst):
                    results[k] = (None, [f'跳过（原皮肤这项没下载）：{na}'], {'skipped': 1})
                    continue
                emb = embeds.get((a, nb), [])
                kv = nb.startswith(HOME_PREFAB) and self.home_voice_borrow(a, b, rows)
                b_eff = src_ids.get((a, nb), b)
                key = self._fit_key(a, b_eff, nb, na, dst, data, cab_maps.get(a, {}), [e[1] for e in emb], kv)
                hit = self._cache_get(key)
                if hit is not None:
                    results[k] = hold(k, hit)
                    hit = None
                    continue
                args = (k, total, a, b_eff, nb, na, functools.partial(source, a, nb) if late else data, dst, cab_maps, emb, progress, cancel, kv)
                if data[:4] == b'CRID':
                    futures[k] = (key, video_pool.submit(fit, *args))
                else:
                    todo.append((k, key, args))
            data = None
            item_workers = min(4, max(1, (os.cpu_count() or 2) // 2))
            free = _free_mem_gb()
            if free:
                item_workers = max(1, min(item_workers, int(free)))       # 每项同时处理时大约要几百 MB
            if len(todo) > 1 and item_workers > 1:
                done_cnt = 0
                with ThreadPoolExecutor(max_workers=item_workers) as item_pool:
                    pending = {item_pool.submit(fit, *args): (k, key) for k, key, args in todo}
                    todo = args = None
                    for fut in as_completed(list(pending)):
                        _check(cancel)
                        k, key = pending.pop(fut)
                        res = fut.result()
                        self._cache_put(key, res)
                        results[k] = hold(k, res)
                        del fut, res
                        done_cnt += 1
                        if progress:
                            progress(min(done_cnt, max(0, total - 1)), total, plan[k][3])
            else:
                for k, key, args in todo:
                    _check(cancel)
                    if progress:
                        progress(k, total, plan[k][3])
                    res = fit(*args)
                    self._cache_put(key, res)
                    results[k] = hold(k, res)
            for k, (key, fut) in futures.items():
                if progress:
                    progress(len(plan) - 1, total, '等待视频编码完成…')
                res = fut.result()
                self._cache_put(key, res)
                results[k] = hold(k, res)
        finally:
            video_pool.shutdown(wait=True)
            shutdown_pool()
        srcs = embeds = todo = None
        memuse.done(memuse.STEP)                     # 普通换皮算完：先还回去，再做后面的
        return plan, results, total
