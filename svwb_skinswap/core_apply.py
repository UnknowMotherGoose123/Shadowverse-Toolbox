"""SkinSwapper 的一部分：增量替换、中途取消、一键替换的主流程和写入。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from . import errlog, procwatch
from .core_base import (_check, _code_fp, _content_sig, _dir_stat, _each, _inc_guard, _sig_of, APPLY_LOGIC, ApplyCancelled, Cancelled, classic,
    CLASSIC_VSIMG_ADJ, contextlib, custom_cards_stale, CUSTOM_VER, filememo, FIT_CACHE_VER, gamefs, hashlib, HOME_ASSET, hotfix, INC_VER,
    is_skin_asset, json, LSM_COLS_FIX, MASTER_NAME, memuse, NeedFull, norm_custom_cards, norm_faces,
    norm_foil_scenes, norm_styles, os, parkpatch, PART_KEYS, sha1, short, sleeve1, SLEEVE_PARTS, stagemod,
    swap_list, thirdmod, threading, ThreadPoolExecutor, time, wants, xstyle)
from .core_swap import SwapBuilder, SwapPlan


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

    def _inc_missing_file(self, group, name):
        """只缺目标资源时记录具体依赖。普通失败仍由 _inc_skip 无条件重试。"""
        waiting = getattr(self, '_inc_missing', None)
        if waiting is not None:
            waiting.setdefault(group, set()).add(name)
        else:
            self._inc_note_skip(group)

    def retry_groups(self, rows=None):
        """索引和文件都没补齐的缺失项不必反复生成。没有依赖记录的旧版按原规则重试。"""
        state = self.state or {}
        inc = state.get('inc') or {}
        retry = set(inc.get('skip') or ())
        waiting = inc.get('waiting')
        if not waiting or not retry:
            return retry
        if rows is None:
            rows = self._rows()
        for group, names in waiting.items():
            if group not in retry or group in (state.get('failed') or {}) or not names:
                continue
            if not any(name in rows and self._file_ok(rows[name]) for name in names):
                retry.discard(group)
        return retry

    def _note_failed(self, g, why):
        """这组有文件没换成（出错、图片不见了、放不下）：除了下次重做，还记下原因给界面显示。
        以前只在日志里写一行，界面照样显示「已生效」，用户进了游戏才发现没换。同一组只留第一条原因。"""
        self._inc_note_skip(g)
        fl = getattr(self, '_failed', None)
        if fl is not None and g:
            fl.setdefault(g, str(why)[:300])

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
                          getattr(stagemod, 'VER', ''), filememo.VER, CUSTOM_VER],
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
                    put(g, 'sleeve1', self._sleeve_template(a, rows, anim=bool(fxd)), bool(fxd), self.sleeve_level(b),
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
        hosts = self.classic_hosts_plan(rows, list(pairs.items()), swaps) if pairs and not naive else {}
        for a, cid in self.classic or []:
            a, cid = str(a), str(cid)
            if naive:
                put(f'skin:{a}', 'classic', cid, self.classic_adjust_for(cid, 'class'),
                    self.classic_adjust_for(cid, 'vs'), a in self.classic_noframe)
                continue
            put(f'skin:{a}', 'classic', cid, pairs.get(a) == cid, self.classic_adjust_for(cid, 'class'),
                self.classic_adjust_for(cid, 'vs'), a in self.classic_noframe, fslots.get(a),
                sorted(yld.get(a, ())), a in user_targets, *([hosts[a]] if a in hosts else []))
        for d in donors:
            put(f'skin:{d[0]}', 'donor', d[1], list(d[2]))
        # 普通异画名单只改主数据。受它影响的联动、语音、自定义卡分别按实际生效项记录。
        put('cards', sorted(norm_styles(self.card_style).items()),
            sorted(int(c) for c in self.card_quiet), sorted(int(c) for c in self.card_style_keepvoice),
            bool(self.card_style_voice), norm_faces(self.card_faces), norm_foil_scenes(self.foil_scenes),
            *([] if naive else [sorted(self.xstyles_effective()), self.keepvoice_effective(), self.facevoice_effective()]))
        hidden = self._custom_voice_hidden()
        for cid, item in norm_custom_cards(self._custom_all()).items():
            # 一代语音在另选了风格、异画、卡面互换时不写：那边选上或取消，这张卡都要重做（2026-12-24）
            put(f'customcard:{cid}', item, *([item['cid'] in hidden] if item.get('voice') and not naive else []))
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
                        sorted(int(c) for c in self.card_setfx), sorted(int(c) for c in self.card_art),
                        sorted(map(str, self.swap_evo1)), sorted(map(str, self.classic_evo1)),
                        self.title_sig(), self.pet_code(), *([self.card_style_rename] if self.card_style_rename else [])])

    def _file_sig(self, groups, sigs, glob):
        """一个文件的指纹：它的贡献组按 sigs 的签名（主数据用全局签名）。"""
        return _sig_of([[g, glob if g == 'master' else sigs.get(g)] for g in sorted(groups)])

    def _rec_intact(self, h, rec):
        """上次写进游戏的这个文件还是写完时的样子、备份也在吗。"""
        p = self._path(h)
        if not self._backup_ok(h, rec):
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
        if not only:
            return only
        # 用一个组串起同一文件的所有贡献者，不必每扩展一层就重新遍历全部文件。
        links = {}
        for rec in (self.state.get('files') or {}).values():
            groups = rec.get('groups') or ()
            if len(groups) < 2:
                continue
            head = None
            for group in groups:
                if group == 'master':
                    continue
                if head is None:
                    head = group
                elif group != head:
                    links.setdefault(head, set()).add(group)
                    links.setdefault(group, set()).add(head)
        todo = list(only)
        while todo:
            for group in links.get(todo.pop(), ()):
                if group not in only:
                    only.add(group)
                    todo.append(group)
        return only

    def plan_incremental(self, swaps, check_files=True):
        """这次「一键替换」要重做哪些组。返回 (组集合, 原因)：组集合为空 = 只重算主数据和游戏代码；
        None = 必须整套重做，原因说明为什么。check_files=False 不核对游戏里的文件（界面频繁查询时用）。"""
        st = self.state or {}
        inc = st.get('inc')
        files = st.get('files') or {}
        if not files and not st.get('applied') and not self._code_records(st) and not st.get('classic'):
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
        # 失败项始终重试。只缺文件的组在补齐任何一项后重做。
        if _inc_guard():
            changed |= {g for g in self.retry_groups(rows) if g in cur or g in old}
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
        if stagemod.norm_stages(st.get('stages')) and st.get('stage_algo') != stagemod.VER:
            out.append('工具修复了自定义战场背景泛白的问题')
        if custom_cards_stale(st):
            out.append('工具修复了自定义卡面在游戏里被拉长、牌组横条挡住卡名的问题')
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
        self._claim_unfinished()
        prev = json.loads(json.dumps(self.state or {}))
        with self._cancel_lock:
            self._apply_wb = wb if buf.wb is not None and isinstance(wb, gamefs._WriteBuffer) else False
        try:
            yield
        except BaseException as ex:
            own = self._apply_wb
            with self._cancel_lock:
                can_discard = self._apply_cancel is not None
            if can_discard and own is not False and own is not None and not own.passed:
                own.discard()
                if isinstance(ex, Cancelled) and ev.is_set():
                    self.state = prev
                    self._save_state()
                    self.log('替换已取消：还没开始写游戏文件，游戏里什么都没改', 'info')
                    raise ApplyCancelled() from None
                if (self.state or {}).get('inc_dirty'):
                    prev['inc_dirty'] = True
                self.state = prev
                self._save_state()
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
                    errlog.note()
        swaps = self._norm_swaps(swaps)
        with self._cancel_scope() as ev:
            self._wait_precompute(swaps, progress)
            with self._write_scope(ev):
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
            with self._write_scope(ev):
                return self._apply_locked_or_full(swaps, progress, only)

    def _apply_locked_or_full(self, swaps, progress, only):
        """apply 在锁里的部分：only 为 None 整套；只替换选中的组时发现不能只做一部分，改成整套。"""
        if only is None:
            return self._apply_locked(swaps, progress, None)
        if self.state.get('inc_dirty'):
            # 上次没做完：哪些项真的写进去了说不准，只做选中的会把没写成的也记成已生效（2026-12-25）
            self.log('上次替换没有正常完成，这次按全部设置整套重新替换', 'warn')
            changed, report = self._apply_locked(swaps, progress, None)
            return changed, ['上次替换没有正常完成；为了不漏改，已按全部设置整套重新替换'] + list(report)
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

    def _code_records(self, st=None):
        """{游戏代码文件: [补丁记录]}：现在的（hotfix），加上改到一半、还没确认写进游戏的上一份（hotfix_old）。
        还原时逐条核对字节，过时的记录不会误改文件。"""
        st, out = self.state if st is None else st, {}
        for k in ('hotfix', 'hotfix_old'):
            for p, items in (st.get(k) if isinstance(st.get(k), dict) else {}).items():
                got = out.setdefault(p, [])
                got += [x for x in ([items] if isinstance(items, dict) else items or []) if x not in got]
        return out

    def _undo_code(self):
        """替换前撤掉游戏代码补丁。这时只写在缓冲里，真正写进游戏是最后的事：旧记录另存在 hotfix_old，写成功了才去掉
        （2026-12-25：以前当场清空，中途断电、文件被占用时，游戏里还打着补丁却没有记录，再也还原不掉）。"""
        # 手机上不查：有的手机看得到游戏文件、却不让直接打开，会一直误报被占用（2026-12-28）。写不进去的最后写的时候会报
        for p in self.code_files() if gamefs.is_local() else ():
            for left in (3, 2, 1, 0):
                try:
                    if os.path.isfile(p):
                        with open(p, 'rb'):
                            pass
                    break
                except OSError as ex:
                    if not left:
                        raise RuntimeError(f'游戏代码 {os.path.basename(p)} 正被别的程序占用，读不了（{ex}）。请关掉可能占用它的程序'
                                           '（杀毒软件、网盘同步、别的 Mod 工具）后再替换。') from ex
                    time.sleep(0.25)
        rec = self._code_records()
        if not rec:
            return 0
        self.state['hotfix_old'], self.state['hotfix'] = rec, {}
        return filememo.call(self._code_patch().__name__ + '.revert', self._code_patch().revert, rec)

    @contextlib.contextmanager
    def _write_scope(self, ev):
        """替换期间：占住读写锁，游戏代码先攒着、最后写一次。都写进去了才算数，写不进去的说明是哪个文件。"""
        buf = gamefs.buffered()      # 游戏代码文件先还原再分几步打补丁：攒到最后，内容变了才写一次
        with self._io_lock:
            try:
                with buf as wb, self._cancel_guard(buf, wb, ev):
                    yield
            except gamefs.FilesBusy as ex:
                self.state['inc_dirty'] = True          # 下次整套重做
                self._save_state()
                raise RuntimeError(f'游戏代码 {ex}。请完全退出游戏，关掉可能占用它的程序（杀毒软件、网盘同步、别的 Mod 工具），'
                                   '再点一次「一键替换」') from ex
            if buf.wb is not None and self.state.pop('hotfix_old', None) is not None:
                self._save_state()

    def _revert_code_locked(self):
        """整体替换前只还原游戏代码补丁（和 _revert_locked 里代码那部分一样），文件记录不动。"""
        n = self._undo_code()
        if not self.is_intl():
            try:
                n += filememo.call('park.revert', parkpatch.revert, self.data_dir)
            except gamefs.FilesBusy:
                raise
            except Exception:
                errlog.note()
            self.state['park'] = []
            self._phone_sync()
        try:
            for p in filememo.call('hotfix.repair', hotfix.repair, self.data_dir):
                self.log(f'已修复游戏代码 {p}：判断高级异画的函数入口损坏（会导致打开牌组/手牌时卡死）')
        except Exception:
            errlog.note()
        self._save_state()
        return n

    def _settle_files(self):
        """整体替换前核对上次写进游戏的文件：游戏里还是工具写的那份、备份也在的，返回它们的哈希（留着不还原）；
        被游戏换掉或备份丢了的，和整体还原时一样：不拷回、删备份、去掉记录。正被别的程序占用读不了的，停下来报错。"""
        files = self.state.get('files', {})
        intact = set()

        def ours(h, rec):
            try:
                return gamefs.FS.getsize(self._path(h)) >= 0 and sha1(gamefs.FS.read(self._path(h))) == rec.get('new')
            except OSError:
                return False
        # 预取只针对缺失或不完整的备份。正常情况下不重复打开所有备份两遍。
        verified = {}
        for h, rec in files.items():
            try:
                st = self._backup_stamp(self._backup_path(h))
            except OSError:
                continue
            if self._backup_ok(h, rec, st):
                verified[h] = st
        self._fetch_ahead([(h, rec) for h, rec in files.items() if h not in verified and ours(h, rec)])
        for h, rec in list(files.items()):
            p, bp = self._path(h), self._backup_path(h)
            ok = False
            try:
                good = verified.get(h) == self._backup_stamp(bp)
            except OSError:
                good = False
            if not good:
                good = self._backup_ok(h, rec)
            st = rec.get('stat')
            if good and st and list(gamefs.FS.stat_key(p) or []) == list(st):
                ok = True                   # 修改时间和大小都和写完时一样：不用读整个文件算校验值
            else:
                try:
                    cur = self._read_game(p)
                except OSError as ex:
                    raise RuntimeError(f'{rec.get("name") or h} 正被别的程序占用，读不了（{ex}）。请关掉可能占用它的程序'
                                       '（杀毒软件、网盘同步、别的 Mod 工具）后再替换。') from ex
                ok = cur is not None and sha1(cur) == rec.get('new')
                if not ok and self._is_broken(h, rec, cur) and (self._good_backup(h, rec) or self._recover_backup(h, rec)):
                    # 工具写过的文件后来坏了（断电、磁盘出错）：放回原版，不能把坏的当成游戏更新过、存成原版备份
                    if not self._restore_file(h, rec, p, bp):
                        raise RuntimeError(f'{rec.get("name") or h} 正被别的程序占用，写不进去。请关掉可能占用它的程序'
                                           '（杀毒软件、网盘同步、别的 Mod 工具）后再替换。')
                    self.log(f'{rec.get("name") or h} 在游戏里坏了，已经换回原版', 'warn')
                if ok and not good:
                    good = self._recover_backup(h, rec)
                    if not good and self.is_intl():
                        # 国际服的服务器有的人连不上：别拦住其它替换；这个文件保持现在的样子，记录留着，下次再取
                        self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，从官方资源服务器也没取回原版，这个文件保持现在的样子', 'warn')
                        self._stuck[h] = rec
                        continue
                    if not good:
                        # 取不回原版：不能删记录（删了下次会把改过的文件当原版存成备份），这次替换先停下
                        raise RuntimeError(f'{rec.get("name") or h} 是本工具改过的，原版备份丢了或不完整（卸载重装过工具、或备份时磁盘满了），'
                                           '从官方资源服务器也没取回原版。请连上网络后再替换。')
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
        """核对上次写入的资源状态、备份完整性和当前代码副本集合。
        备份属性变化时重新比对内容。旧记录没有游戏文件 stat 时返回 False。"""
        files = self.state.get('files') or {}
        code = self.state.get('code_stat') or {}
        if not files and not code:
            return False
        try:
            for h, rec in files.items():
                st = rec.get('stat')
                if not st or list(gamefs.FS.stat_key(self._path(h)) or []) != list(st):
                    return False
                if not self._backup_ok(h, rec):
                    return False
            if set(code) != set(self.code_files(strict=True)):
                return False
            for p, st in code.items():
                if not st or list(gamefs.FS.stat_key(p) or []) != list(st):
                    return False
        except OSError:
            return False
        return True

    def code_files(self, strict=False):
        """替换可能改的游戏代码文件（热更新程序集各副本、乐园小人那份、国际服 GameAssembly.dll）。"""
        ps = set((self.state.get('hotfix') or {}).keys())
        try:
            ps.update(self._code_patch().copies(self.data_dir))
        except Exception as ex:
            if strict:
                raise OSError('无法核对游戏代码副本') from ex
            errlog.note()
        if not self.is_intl():
            try:
                ps.update(parkpatch.copies(self.data_dir))
            except Exception as ex:
                if strict:
                    raise OSError('无法核对乐园代码副本') from ex
                errlog.note()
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
            self._remember_backup(self._backup_path(h), raw, rec)
            self._mirror_put(h, raw)
            self.log(f'{rec.get("name") or h} 的原版备份丢了，已从官方资源服务器取回')
            return True
        except Exception as ex:
            self.log(f'取回 {rec.get("name") or h} 的原版失败：{ex}', 'debug')
            return False

    def _restore_file(self, h, rec, p, bp):
        """把本工具改过的文件还原成替换前的样子（备份原样拷回；替换前是别的 Mod 改过的，就回到 Mod 版）。
        写不进去（只读、被占用）返回 False：备份和记录要留着，别的文件照常还原。"""
        for left in (2, 1, 0):
            try:
                gamefs.FS.copy_in(bp, p)
                return True
            except OSError as ex:
                if not left:
                    self.log(f'写不进 {p}：{ex}', 'debug')
            if left:
                time.sleep(0.25)
        return False

    def _read_game(self, p):
        """游戏里这个文件现在的内容；真的没有这个文件才返回 None。
        2026-12-22：以前读不了（正被杀毒、网盘同步、别的 Mod 工具占着）也当成「文件没了」，接着把备份和记录删掉，
        游戏里留着改过的文件，原版却找不回来了。现在等一下再试，还不行就抛 OSError，由调用方留着备份。"""
        for left in (3, 2, 1, 0):
            try:
                return gamefs.FS.read(p)
            except OSError as ex:
                # 手机上打开失败一律报「找不到文件」，所以再看一眼目录里到底有没有
                if isinstance(ex, (FileNotFoundError, NotADirectoryError)) and gamefs.FS.getsize(p) < 0:
                    return None
                if not left:
                    raise
            time.sleep(0.25)

    def _put_back(self, items):
        """[(h, 记录)] 里还是工具写的那份、备份也完整的，拷回原版。按顺序返回 'back' 拷回了 /
        'gone' 被游戏换掉或没了，不动 / 'busy' 正被占用，读不了或写不进去，备份和记录要留着 / 'bad' 备份丢了或不完整，还没处理。"""
        def one(it):
            h, rec = it
            p, bp = self._path(h), self._backup_path(h)
            try:
                cur = self._read_game(p)
            except OSError:
                return 'busy'
            if cur is None or (sha1(cur) != rec['new'] and not self._is_broken(h, rec, cur)):
                return 'gone'
            if self._good_backup(h, rec) is None:
                return 'bad'
            return 'back' if self._restore_file(h, rec, p, bp) else 'busy'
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

        def one(row):
            if len(bad) >= 4 and not okd and time.time() - t0 > 20:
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
            if got == 'bad':
                if not self._recover_backup(h, rec):
                    self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，也没能取回原版，这个文件没还原', 'warn')
                    self._stuck[h] = rec              # 记录留着，以后还能再试
                    continue
                got = 'back' if self._restore_file(h, rec, p, bp) else 'busy'
            if got == 'back':
                n += 1
            elif got == 'busy':
                self.log(f'{rec.get("name") or h} 正被别的程序占用，这个文件没还原（备份留着，下次再试）', 'warn')
                self._stuck[h] = rec
                self._busy_left.add(h)
                continue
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
        self._stuck, self._busy_left = {}, set()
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
        self._inc_missing = {}
        self._failed = {}                       # {组: 没换成的原因}，见 _note_failed
        self._inc_contrib = {}
        self.state['inc_dirty'] = True          # 正常写完才清掉；中途出错下次整套重做
        self.state['inc_started'] = time.time()  # 界面「上次替换没有正常完成」按它认是不是同一次（2026-12-21）
        self.state.pop('fp', None)              # 7. 界面的「设置没变就跳过」指纹作废（server._do_apply 写完才重新记）
        self._save_state()
        self._inc_only = set(only) if only is not None else None
        try:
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
                    saved = {k: getattr(self, k) for k in ('classic', 'classic_addframe', 'classic_noframe', 'card_art', 'card_style', 'card_quiet',
                                                           'card_style_keepvoice', 'card_style_facevoice', 'card_style_voice', 'card_style_rename',
                                                           'card_faces', 'card_setfx', 'custom_cards', 'foil_scenes', 'avatar', 'stages', 'stage_swaps')}
                    if 'avatar' not in only:        # 乐园小人没选中：保持游戏里现在的样子
                        self.avatar = [tuple(x) for x in prev.get('avatar') or [] if len(x) == 3]
                    only, sel = self._pick_classic(eff, sel, only, prev, prev_classic)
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
                        self.card_style_rename = prev.get('card_style_rename') or {}
                        self.card_quiet = [int(c) for c in prev.get('card_quiet') or []]
                        self.card_style_keepvoice = [int(c) for c in prev.get('card_style_keepvoice') or []]
                        self.card_style_facevoice, self.card_style_voice = [int(x[0]) for x in prev.get('card_style_facevoice') or []], True
                        self.card_faces, self.card_setfx = norm_faces(prev.get('card_faces')), [int(c) for c in prev.get('card_setfx') or []]
                        self.foil_scenes = norm_foil_scenes(prev.get('foil_scenes'))
                # 4. 「只替换选中的」：没选中的组用的是游戏里现在的（旧）设置，选中组的结果可能受它们影响（跨组：比如没应用的
                # 新换皮 X←A 让 A 不挂边框）。选中组的签名按这次实际用的设置算；和按当前全部设置算的不一样，下次一键替换必须重做
                if not auto:
                    try:
                        eff_sigs = self.group_sigs(eff)
                    except Exception:
                        eff_sigs = None          # 算不出来（旧方案里有已删的 Mod 等）：选中组都记成下次必须重做，别在这里抛出去
                    for g in only:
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
                self._cancel_close()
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
                self._undo_code()
                try:
                    filememo.call('hotfix.repair', hotfix.repair, self.data_dir)
                except Exception:
                    errlog.note()
                self._save_state()
            memuse.wipe(self._spool_dir())
            res = self._apply_inner(swaps if only is None else eff, sel, progress, only, keep, prev)
        finally:
            pool = getattr(self, '_classic_pool', None)
            if pool is not None:                         # 预开的子进程没用上（中途出错等）：立即结束并回收
                self._classic_pool = None
                procwatch.kill(pool)
            if saved:
                # 5. 2026-12-14 复核：替换期间界面改了自定义卡面/战场背景等（set_custom_cards、载入配置都不拦），
                # 属性已经换成新对象：不能再恢复成开始时的旧值，不然新设置永远写不进去
                for k, v in saved.items():
                    if not temp or getattr(self, k) is temp.get(k):
                        setattr(self, k, v)
            self._inc_only = None
            self._eff_custom_cards = None
            self._eff_stages = None
        self._inc_finish(only, old_inc if old_ok else None, prev)
        return res

    def _pick_classic(self, eff, sel, only, prev, prev_classic):
        """「只替换选中的」：没选中的一代主战者沿用上次的方案和「带边框」选择；它们的边框图放的小头像包被选中的
        占走时，那几位也得重做，不然游戏去读没写过的包。返回 (要重做的组, 其中的换皮)。"""
        self.classic = [x for x in prev_classic if f'skin:{x[0]}' not in only] + \
                       [(str(a), str(c)) for a, c in (self.classic or []) if f'skin:{a}' in only]
        self.classic_addframe = {str(a) for a in prev.get('classic_addframe') or [] if f'skin:{a}' not in only} | \
                                {str(a) for a in self.classic_addframe or () if f'skin:{a}' in only}
        more = self._hosts_moved(eff, only, prev)
        self.classic_noframe = {a for a in self.applied_noframe() if f'skin:{a}' not in only} | \
                               {a for a in self.classic_noframe if f'skin:{a}' in only}
        if not more:
            return only, sel
        only = only | more
        self._inc_only = set(only)
        return only, [x for x in eff if self.group_of(x[0], x[2]) in only]

    def _hosts_moved(self, eff, only, prev):
        """「只替换选中的」：没选中的一代主战者里，加的边框图要放的小头像包和上次不一样的 {组}。"""
        old = prev.get('classic_hosts') or {}
        rest = [str(a) for a in prev.get('classic_addframe') or [] if f'skin:{a}' not in only]
        if not rest:
            return set()
        targets = {a for a, _, parts in eff if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
        now = self.classic_hosts_plan(self._rows(), self._classic_pairs(targets), eff)
        return {f'skin:{a}' for a in rest if now.get(a) != old.get(a)}

    def _failed_now(self, only, prev):
        """{没换成的组: 原因}。只替换一部分时，没碰的组沿用上次的结果。"""
        kept = {} if only is None else {g: w for g, w in (prev.get('failed') or {}).items() if g not in only}
        return {**kept, **(getattr(self, '_failed', None) or {})}

    def _inc_finish(self, only, old_inc, prev):
        """正常写完：记下这次之后游戏里各组是按什么设置生成的、哪些没换成，清掉「未收尾」标记。old_inc：可信的旧记录或 None。"""
        waiting = {g: sorted(names) for g, names in (getattr(self, '_inc_missing', None) or {}).items()
                   if g not in self._inc_skip}
        skip = set(self._inc_skip) | set(waiting)
        if only is not None and old_inc is not None:
            skip |= set(old_inc.get('skip') or []) - set(only)
            waiting.update({g: names for g, names in (old_inc.get('waiting') or {}).items()
                            if g not in only and g not in self._inc_skip})
        elif only is not None:
            waiting.clear()
            skip |= set(self._inc_target)       # 没有可信的旧记录：都当作要重做（下次整套）
        self.state['inc'] = {'ver': INC_VER, 'env': self._inc_env, 'sigs': self._inc_target,
                             'skip': sorted(skip), 'waiting': waiting}
        self.state['failed'] = self._failed_now(only, prev)
        # 有该换回原版的文件正被占用、没换成：不算做完，下次整套重做（不然会说「没有需要改的」，取消的项一直留在游戏里）
        self.state['inc_dirty'] = bool(self._busy_left)
        self._save_state()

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

    def _spool_dir(self):
        return os.path.join(self.state_dir, 'spool')

    def _compute(self, swaps, rows, stats, progress=None, cancel=None, keep=True, late=None):
        """生成每一项要写入的内容（不碰游戏文件，结果进缓存）。返回 (plan, {k: (明文, 日志, 统计)}, total)。
        明文可能暂存在硬盘上，用 memuse.data() 取。keep=False（后台预先计算）：只放进缓存，不留结果；给一组目标时只留它们的。
        late：给一个空列表时不等视频编码完就返回，把生成器放进去，由调用方 finish_videos、close。"""
        _check(cancel)
        if not swaps:
            # 只改卡面等设置时没有普通换皮。清掉上次的计划，但不用载入主数据、开线程池和全局回收。
            self._sleeve_fx, self._plan_groups = {}, []
            return [], {}, 1
        plan = SwapPlan(self, rows, stats)
        for a, b, parts in swaps:
            plan.add(a, b, parts)
        self._sleeve_fx = plan.sleeve_fx
        self._plan_groups = plan.groups
        if not plan.items:
            return [], {}, 1
        spool = memuse.Spool(self._spool_dir(), elastic=keep is True)

        def hold(k, res):
            if res[0] is None or keep is True or (keep and plan.items[k][0] in keep):
                return (spool.hold(res[0]),) + tuple(res[1:])
            return (None,) + tuple(res[1:])
        build = SwapBuilder(self, plan, hold, progress, cancel)
        build.load()
        results = build.run(wait=late is None)
        if late is not None:
            late.append(build)
        return plan.items, results, build.total
