"""SkinSwapper 的一部分：一代（怀旧服）主战者：方案、边框槽位、生成和后台提前生成、标签。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from .core_base import (_check, _classic_bg_child, _classic_bg_workers, _classic_gb, _classic_job, _classic_warm,
    _classic_workers, _encode_workers, _heavy_workers, _texfit, _UI_TPL_LOCK, ASSET_ANY, BrokenExecutor,
    CATEGORIES, categorize, classic, CLASSIC_PROCS, FIRST_COMPLETED, FIT_CACHE_VER, FRAME_PARTS, functools,
    hashlib, hotfix, IMAGE_PREFIXES, is_skin_asset, is_special, json, MASTER_NAME, memuse, procwatch, re, sha1,
    short, SLEEVE_PARTS, SPECIAL_FRAME_TYPES, threading, ThreadPoolExecutor, time, tok, UnityPy, wait_futures,
    wants, xor_file)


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
        cat = {c['id']: c for c in self.catalogue()}
        plain = [c for c in cat.values() if self.classic_plain(c) and c['downloaded']]
        out = []
        for a, _ in pairs:
            c = cat.get(a)
            if not c or self.classic_plain(c):
                continue
            same = [p for p in plain if p['cls'] == c['cls']] or plain
            if same:
                d = min(same, key=lambda p: int(p['id']))
                out.append((a, d['id'], self.CLASSIC_DONOR_PARTS))
        return out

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
        普通皮肤（共用默认边框 100000）和边框借自别的皮肤的不换：
        2026-12-03 以前给普通皮肤借用别的皮肤的边框槽位，游戏还拿这个 ID 拼入场立绘的资源名，
        同一个槽位被几个主战者共用时立绘会串（用户反馈「被串到别的主战者了」），所以不再借。
        2026-12-04 用户：「工具内置了一代主战者的边框文件，把它加入一代主战者的替换里面」。"""
        if not self.classic_frames or not classic._classic_frames_zip():
            return {}
        pairs = self._classic_pairs(skip_targets)
        if not pairs:
            return {}
        ok_targets = self.classic_frame_targets(rows)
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
        return {a: str(a) for a, _cid in pairs if str(a) in ok_targets and str(a) not in borrowed
                and str(a) not in self.classic_noframe}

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
                        continue
                tpl = classic.ui_frame_template(ims)
            except Exception:
                tpl = None
            if tpl is None:
                self.log(f'选择界面边框：没求出二代默认{"圆章" if kind == "medal" else "方形头像"}边框（普通皮肤的图 {len(ims)} 张），一代主战者按旧画法')
            cache[ck] = tpl
            return tpl

    def classic_frame_targets(self, rows=None):
        """能挂一代重绘边框的二代皮肤：有专属边框（SkinType 1/2）、边框 ID 就是自己（BaseSkinId 为 0 或等于自己）、
        没有别的皮肤指向这套边框，并且边框、进化点框都已下载（遮罩有的话也要已下载；有的豪华皮肤本来就没有遮罩）。换的只是它自己的边框，不会串到别的皮肤。"""
        if not classic._classic_frames_zip():
            return set()
        rows = rows or self._rows()
        lsm = self._lsm()

        def slot_ok(fid):
            # 遮罩可以没有：徒姬 1215、吉尔达利娅 1232 是豪华皮肤（SkinType 1），游戏资源里本来就没有它们的遮罩，
            # 游戏照样显示专属边框。原来要求三样都在，这两个被排除（2026-12-06 用户：「徒姬为什么放不了一代主战者边框」）。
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

    def _classic_files(self, rows, skip_targets, files, stats, report, progress=None, total=1,
                       donor_models=None, frame_slots=None, frame_groups=None, bg=None):
        """生成一代主战者要写进各目标皮肤的文件，放进 files（{哈希: (资源名, 加密后的内容)}）。返回实际做了的 [(A, 一代 ID)]。
        bg：取消标记 = 后台提前生成（_precompute_classic）：只把没缓存的算好放进缓存，返回算了几项；随时可以停。
        donor_models：特殊皮肤借来的模型包 {A: (底子 ID, 明文)}，战斗模型写在它上面（见 _classic_donor_swaps）。"""
        pk = self.classic_pack
        grow = bool(self.allow_grow)       # 设置在算缓存键时就定下来：后台生成期间用户可能正在改，键和内容要对得上
        donor_models = donor_models or {}
        frame_slots = frame_slots or {}
        evo_voice_ok = self._classic_evo_vo = {}   # {A: 语音包由一代生成}（双形态语音，只记有进化形态语音的主战者，见下面）
        lsm = self._lsm()
        # 借用 Type=2 边框槽位时，顺便把通用普通战损背景图（100000_bg）拷过去以免露出原槽位联动背景
        bg100k = None
        bg100k_row = rows.get('UI/BattleLeaderSkinBG/utx_base_btl_leader_100000_bg')
        if bg100k_row is not None and self._file_ok(bg100k_row):
            try:
                import UnityPy
                raw_bg = self._read_orig(bg100k_row)
                if raw_bg:
                    env_bg = UnityPy.load(raw_bg)
                    for ob in env_bg.objects:
                        if ob.type.name == 'Texture2D':
                            bg100k = ob.read().image.convert('RGBA')
                            break
            except Exception:
                bg100k = None
        done = []
        seq = []          # 按原顺序记下要做的事：('msg', 文本, 统计键) / ('item', 序号) / ('end', A, 一代 ID, 名字)
        spool = memuse.Spool(self._spool_dir())
        jobs = []         # [(cid, nm, a, na, dst, kind, mk_override, base, head, key)]
        hits = {}
        asset_names = [n for n in rows if ASSET_ANY.search(n)]      # 先筛一遍皮肤资源，每位只在这里面找（同 is_skin_asset）
        for a, cid in self._classic_pairs(skip_targets):
            L = pk.leaders[cid]
            head = (L.get('frame') or {}).get('head')
            nm = classic.leader_name(L)
            ta = tok(a)
            names = sorted(n for n in asset_names if ta.search(n))
            fid = frame_slots.get(a)
            # 对战里会不会显示一代边框（_rewrite_master：挂了边框槽位，且普通换皮没在这个目标上设战斗界面/进化点/进化演出）
            # → 选择界面圆章画同一套一代边框（frame_key），否则画二代默认框
            medal_fk = (classic.frame_key(cid) if fid and fid != '100000' and not (
                set((getattr(self, '_classic_yield', None) or {}).get(a, ())) & {'battle_ui', 'evo_point', 'evolve'})
                else '')
            if medal_fk == 'default':
                # 没有专属边框（只用一代通用框）的一代主战者：选择界面用游戏默认边框
                # （2026-12-08 用户：「替换后的主战者有自己的专属边框用专属的，没有的就用游戏默认边框」）
                medal_fk = ''
            if fid:
                extra = []
                for fn in (f'UI/LeaderSkinFrame/utx_base_btl_leader_{fid}',
                           f'UI/LeaderSkinFrame/utx_base_btl_leader_{fid}_nm',
                           f'Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_{fid}',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_active',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_active_nm',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_disable',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_disable_nm',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_active',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_active_nm',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_disable',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_disable_nm'):
                    if fn in rows and fn not in names:
                        extra.append(fn)
                if fid:
                    # 借来的边框槽位 ID，游戏也拿它拼「对战开场/入场立绘」资源名（vs_<ID>_left），
                    # 不一起替换的话，玩家看到的会是该槽位原主战者的立绘（2026-12-03 用户：「被串到别的主战者了」）
                    for fn in (f'Prefabs/LeaderSkin/vs_{fid}',
                               f'Battle/Textures/LeaderSkinVs/vs_{fid}_left',
                               f'Battle/Textures/LeaderSkinVsLow/vs_{fid}_left_low',
                               f'UI/LeaderSkinHologram/utx_base_leaderskin_thumbnail_{fid}',
                               f'UI/LeaderSkinThumbnail/utx_base_leaderskin_thumbnail_{fid}'):
                        if fn in rows and fn not in names:
                            extra.append(fn)
                if fid != '100000' and not is_special(lsm.get(a)) and bg100k is not None:
                    bgn = f'UI/BattleLeaderSkinBG/utx_base_btl_leader_{fid}_bg'
                    if bgn in rows and bgn not in names:
                        extra.append(bgn)
                names = names + extra
            yielded = (getattr(self, '_classic_yield', None) or {}).get(a)
            if yielded:
                lab = {k: v for k, v, _ in CATEGORIES}
                seq.append(('msg', f'一代 {nm}：{"、".join(lab.get(k, k) for k in sorted(yielded))}用普通换皮里设的来源皮肤，一代不替换这几部分', None))
            # 双形态语音（2026-12-08，圣辉女剑士）：进化后动作改播语音包里新加的事件；语音包不由一代生成时（普通换皮设了语音、
            # 没下载）就不改事件名，不然进化后表情没声音。只有有进化形态语音的主战者才进缓存键，别的主战者缓存照用
            evo_vo = True
            if classic.evo_voice_keys(L):
                evo_vo = any(re.search(rf'/dx_btl_{a}\.pck$', na) and categorize(na) not in (yielded or ())
                             and self._file_ok(rows[na]) for na in names)
                evo_voice_ok[a] = evo_vo
            for na in names:
                if bg is not None:
                    _check(bg)
                dst = rows[na]
                kind = None
                mk_override = None
                recipe = None                    # 子进程用的画法说明（见 _classic_mk）
                if na == f'Prefabs/LeaderSkin/class_{a}':
                    kind = 'class'
                elif na == f'Prefabs/LeaderSkin/vs_{a}' or (fid and na == f'Prefabs/LeaderSkin/vs_{fid}'):
                    kind = 'vs'
                elif re.search(rf'/dx_btl_{a}\.pck$', na):
                    kind = 'voice'
                elif fid and na == f'UI/BattleLeaderSkinBG/utx_base_btl_leader_{fid}_bg' and bg100k is not None:
                    kind = 'image'
                    mk_override = lambda tex, w, h, _bg=bg100k: _bg.resize((w, h))
                    recipe = ('bg', bg100k)
                elif fid and na.startswith(('UI/LeaderSkinFrame/', 'Battle/Textures/LeaderSkin/Mask/')):
                    mk_f = classic.frame_image_for(na, cid)
                    if mk_f:
                        kind = 'image'
                        mk_override = mk_f
                        recipe = ('frame', cid)
                elif na in (f'UI/ClassChar/utx_btn_leader_skin_{a}', f'UI/ClassChar/utx_btn_class_leader_{a}'):
                    # 选择主战者 / 换皮肤列表里的圆章和方形头像（边框画在图里）：圆章在对战里挂一代边框时
                    # （跟 _rewrite_master 改 SkinType 的条件一样）画同一套一代边框，否则二代默认框；方形头像一律二代默认框。
                    # 新画法画不出来（比如游戏里普通皮肤太少、求不出默认框）就按旧画法
                    kind = 'image'
                    if 'leader_skin' in na:
                        mk_new = classic.medal_maker(L, pk, medal_fk or None,
                                                     lambda _r=rows: self._ui_frame_template(_r, 'medal'))
                    else:
                        mk_new = classic.class_icon_maker(L, pk, lambda _r=rows: self._ui_frame_template(_r, 'icon'))
                    mk_old = classic.image_for(na, L, pk)

                    def mk_override(tex, w, h, _n=mk_new, _o=mk_old):
                        im = _n(tex, w, h)
                        return im if im is not None or _o is None else _o(tex, w, h)
                    recipe = ('medal', medal_fk or None) if 'leader_skin' in na else ('icon',)
                elif na.startswith(IMAGE_PREFIXES) and classic.image_for(na, L, pk):
                    kind = 'image'
                    vs_adj = self.classic_adjust_for(cid, 'vs') if '/LeaderSkinVs' in na else None
                    low_adj = self.classic_adjust_for(cid, 'class') if '/LeaderSkinLow/' in na else None
                    if vs_adj:
                        # 低画质对战开场的 2D 立绘也跟着「位置调整」走（2026-12-13）；没调过的照旧（recipe=None）
                        mk_override = classic.image_for(na, L, pk, vs_adj)
                        recipe = ('vsimg', vs_adj)
                    elif low_adj:
                        # 低画质时对战里的主战者静态图跟着「战斗头像框」的调整走（2026-12-17）；没调过的照旧
                        mk_override = classic.image_for(na, L, pk, class_adjust=low_adj)
                        recipe = ('lowimg', low_adj)
                if not kind:
                    continue
                if categorize(na) in (getattr(self, '_classic_yield', None) or {}).get(a, ()):
                    continue                     # 这部分用户另外设了普通换皮（比如开战立绘用二代原生的）
                if not self._file_ok(dst):
                    seq.append(('msg', f'一代 {nm}：{short(na)} 没下载，跳过', 'skipped'))
                    self._inc_note_skip(f'skin:{a}')
                    continue
                donor, base = '', None
                if kind == 'class' and a in donor_models:
                    donor, base = donor_models[a]
                    if base is None:
                        seq.append(('msg', f'一代 {nm}：借普通皮肤 {self._skin_label(donor)} 的模型失败，改用原模型（进化时可能还有原皮肤的专属演出）', None))
                        donor = ''
                adj = self.classic_adjust_for(cid, kind) if kind in ('class', 'vs') else None
                adj = json.loads(json.dumps(adj)) if adj else adj
                key = hashlib.sha1('\0'.join([FIT_CACHE_VER, 'classic', classic.ALGO_VER, pk.ident, cid, a, na,
                                              dst['h'], str(dst['l']), donor, sha1(memuse.data(base)) if base else '']
                                             + (['grow-hq2'] if grow else [])
                                             # 位置调整（2026-12-08）：调过才进键，没调过的键和以前一样、旧缓存照用
                                             + ([f'adj:{json.dumps(adj, sort_keys=True)}'] if adj else [])
                                             + ([f'vsadj:{json.dumps(recipe[1], sort_keys=True)}']
                                                if recipe and recipe[0] == 'vsimg' else [])
                                             + ([f'lowadj:{json.dumps(recipe[1], sort_keys=True)}']
                                                if recipe and recipe[0] == 'lowimg' else [])
                                             # 双形态语音（2026-12-08）：语音包不由一代生成时进化后动作不改事件名，结果不同
                                             + (['evovoice-off'] if kind == 'class' and not evo_vo else [])
                                             # 选择界面圆章/方形头像的边框（2026-12-08）：画法版本 + 用一代边框还是二代默认框
                                             + ([f'{classic.UI_FRAME_VER}:{medal_fk if "leader_skin" in na else "icon"}']
                                                if na in (f'UI/ClassChar/utx_btn_leader_skin_{a}',
                                                          f'UI/ClassChar/utx_btn_class_leader_{a}')
                                                else [])
                                             # 附加边框包（2026-12-13 路西法 1530）：用到它的边框图/圆章把图的指纹进键，换了图会重画
                                             + ([classic.frame_sig(cid)] if recipe and recipe[0] in ('frame', 'medal')
                                                and classic.frame_sig(cid) else [])).encode()).hexdigest()
                idx = len(jobs)
                jobs.append((cid, nm, a, na, dst, kind, mk_override, base, head, key, recipe, adj))
                seq.append(('item', idx, None))
                hit = self._cache_get(key)
                if hit is not None:
                    hits[idx] = (spool.hold(hit[0]),) + tuple(hit[1:])
                    hit = None
            seq.append(('end', a, cid, nm))

        pack = pk               # 下面几个函数在别的线程里跑：用开始时的数据包，期间换了包也不混用
        bc7_each = [1]          # 每个子进程的 BC7 编码进程数（下面开子进程时按核数分）

        def task(job, child, pk):
            """这一项的生成参数（_classic_job 用）；child=True 时只放能传进子进程的数据。"""
            cid, nm, a, na, dst, kind, mk_override, base, head, key, recipe, adj = job
            data_a = memuse.data(base) if base else self._read_orig(dst)
            if data_a is None:
                raise RuntimeError('读不到原文件')
            t = {'kind': kind, 'cid': cid, 'na': na, 'a': a, 'dst': dict(dst), 'data_a': data_a, 'head': head,
                 'grow': grow, 'evo_voice': evo_voice_ok.get(a, True), 'adjust': adj}
            if child:
                if recipe and recipe[0] == 'medal':          # 模板图在主进程里算好（要读游戏里十几个皮肤，有缓存）
                    recipe = ('medal', recipe[1], self._ui_frame_template(rows, 'medal'))
                elif recipe and recipe[0] == 'icon':
                    recipe = ('icon', None, self._ui_frame_template(rows, 'icon'))
                t.update(child=True, paths=list(getattr(pk, 'paths', None) or [pk.path]),
                         enc_dir=_texfit._ENC_CACHE['dir'], recipe=recipe, bc7=bc7_each[0])
            else:
                t.update(pk=pk, mk=mk_override)
            return t

        def finish(job, res, strict):
            """_classic_job 的结果 → (明文, 日志, 统计)；class/vs 在这里定长。strict：图片没画出来就报错（好重试）。"""
            kind = job[5]
            notes = list(res.get('notes') or [])
            fitted = res.get('fitted')
            if strict and kind == 'image' and fitted is None and res.get('img_fail'):
                raise RuntimeError('图片没有生成出来')
            # 语音放不下时 rewrite_voice_pck 已写明原因（保留原语音），不再算“放不进原文件”
            return (fitted, notes, {'kept': 1} if kind == 'voice' and fitted is None else {})

        def gen(job):
            na = job[3]
            pk = pack
            hit = None
            for attempt in (0, 1):
                try:
                    hit = finish(job, _classic_job(task(job, False, pk)), attempt == 0)
                    break
                except Exception as ex:
                    import traceback
                    print(f'[一代主战者] {na} 第 {attempt + 1} 次生成失败：\n' + traceback.format_exc(), flush=True)
                    hit = (None, [f'失败：{na}：{ex}'], {'failed': 1})
                    if attempt == 0:
                        try:
                            pk = classic.Pack(getattr(pk, 'paths', pk.path))      # 换一个新的文件句柄重读（保留叠加补充包）
                        except Exception:
                            break
            return hit

        proc = None
        stuck_lock = threading.Lock()      # 子进程卡死后改在本进程里做：一次一项，别又把内存占满
        running = {}                       # 正在生成的项：序号 → 开始时间（界面上显示在做哪一项、做了多久）

        def gen_child(job):
            """交给子进程生成（真正多核同时算）；子进程出任何问题都退回本进程线程里按原来的方式做。"""
            if bg is not None:
                _check(bg)
            try:
                return finish(job, procwatch.result(proc, proc.submit(_classic_job, task(job, True, pack))), True)
            except Exception as ex:
                self._cancel_point()            # 用户取消了：池子是被关掉的，别再改在本进程里重做
                if bg is not None:              # 后台的不在本进程里补做（会拖慢界面），留给替换时做；失败的结果不进缓存
                    _check(bg)
                    if isinstance(ex, (procwatch.PoolStuck, BrokenExecutor)) or getattr(proc, '_svwb_dead', False):
                        raise
                    return None, [f'失败：{job[3]}：{ex}'], {'failed': 1}
                dead = isinstance(ex, (procwatch.PoolStuck, BrokenExecutor)) or getattr(proc, '_svwb_dead', False)
                print(f'[一代主战者] {job[3]} 子进程{"不动了" if dead else "生成失败"}，改在本进程里做：{ex!r}', flush=True)
                if not dead:
                    return gen(job)
                # 池子没了，排队的都会回到这里：一次只做一项，别一起涌进本进程又把内存占满
                with stuck_lock:
                    if not stats.get('pool_stuck'):
                        stats['pool_stuck'] = 1
                        self.log('生成用的子进程没有反应（多半是内存不够），改成一项一项做，会慢一些；关掉占内存的程序会快很多')
                    return gen(job)

        def pool_ref(p):
            nonlocal proc
            proc = p

        # 第二遍：没命中缓存的并行生成。原来一项一项串行做，三位一代主战者首次生成要两三分钟（2026-12-05 用户：替换太慢）。
        # 数据包读取有锁；手机版内存小，仍然一项一项做
        todo = [i for i in range(len(jobs)) if i not in hits]
        if bg is not None:
            if todo:
                self._classic_bg_run(jobs, todo, gen_child, bc7_each, bg, pool_ref)
            return len(todo)
        workers = _classic_workers(len(todo))
        if not (workers > 1 and len(todo) > 1) and getattr(self, '_classic_pool', None) is not None:
            self._classic_pool.shutdown(wait=False, cancel_futures=True)       # 预开了但这次用不上
            self._classic_pool = None
        label = {}
        for i in todo:
            c_, nm_, a_, na_ = jobs[i][:4]
            label[i] = f'一代主战者 {nm_} → {self._skin_label(a_)}：{short(na_)}'
        if progress and todo:
            progress(total - 1, total, label[todo[0]])
        if workers > 1 and len(todo) > 1:
            # 2026-12-11 提速：重活交给子进程（线程受 GIL 限制，几位一代几乎是轮流算的）。临时画法函数传不进子进程，
            # 改传画法说明（recipe），子进程用 _classic_mk 自己拼
            child = list(todo) if CLASSIC_PROCS else []
            pre = getattr(self, '_classic_pool', None)
            self._classic_pool = None
            if len(child) > 1 and pre is not None:
                proc = pre                              # 替换开始时已经在后台开好、预热过的（_classic_prewarm）
            elif len(child) > 1:
                try:
                    from concurrent.futures import ProcessPoolExecutor
                    proc = ProcessPoolExecutor(max_workers=min(workers, len(child)))
                except Exception as ex:
                    print(f'[一代主战者] 开不了子进程，改用线程：{ex!r}', flush=True)
                    proc = None
            elif pre is not None:
                pre.shutdown(wait=False, cancel_futures=True)
            try:
                # 最重的先交（战斗模型 > 对战立绘 > 语音 > 图片）：按位提交时最后一位的战斗模型很晚才开始，
                # 别的都做完了还要单独等它十几秒（2026-12-11 测时）
                order = sorted(todo, key=lambda i: (self.CLASSIC_HEAVY.get(jobs[i][5], 3), i))
                heavy = _heavy_workers(workers)
                # 子进程里的 BC7 大图编码分到的核数（2026-12-13）：以前子进程里不开编码进程池，战斗模型/对战立绘的大贴图
                # 单进程编码，并行时反而比逐项跑慢 3 倍。按「核数 - 2」平分给同时在跑的子进程，最多 8
                if proc is not None:
                    bc7_each[0] = _encode_workers(min(len(child), heavy))
                def timed(i):
                    self._cancel_point()
                    with memuse.gate.room(_classic_gb(jobs[i])):        # 内存不够时等前面的做完
                        running[i] = time.time()
                        try:
                            return (gen_child if proc is not None and i in child else gen)(jobs[i])
                        finally:
                            running.pop(i, None)

                # 最费内存的和其它的分两队：大模型同时做的个数单独限制，小图照样占满剩下的子进程
                big = {i for i in order if jobs[i][5] in ('class', 'vs')}
                with ThreadPoolExecutor(max_workers=heavy) as ex_big, \
                        ThreadPoolExecutor(max_workers=workers) as ex:
                    futs = {(ex_big if i in big else ex).submit(timed, i): i for i in order}
                    left = set(futs)
                    while left:
                        ok, left = wait_futures(left, timeout=1, return_when=FIRST_COMPLETED)
                        if self._apply_cancel is not None and self._apply_cancel.is_set():
                            # 用户取消（2026-12-21）：排队的撤掉、子进程池关掉，正在做的很快会出错退出
                            for f in left:
                                f.cancel()
                            if proc is not None:
                                procwatch.kill(proc)       # 连正在算的子进程一起结束（只在算、没写游戏），不用等它做完
                            self._cancel_point()
                        for fut in ok:
                            i = futs[fut]
                            res = fut.result()
                            self._cache_put(jobs[i][9], res)
                            hits[i] = (spool.hold(res[0]),) + tuple(res[1:])
                            futs.pop(fut)
                            res = None
                        fut = ok = None
                        if progress and left:
                            # 显示还在做的里面最久的那项，不再停在「最后做完的那项」上（看着像卡死，2026-12-18）
                            now = sorted(running.items(), key=lambda x: x[1])
                            if now:
                                i, t0 = now[0]
                                sec = int(time.time() - t0)
                                progress(total - 1, total, label[i] + f'（还剩 {len(left)} 项' + (f'，这项已用 {sec} 秒' if sec >= 5 else '') + '）')
            finally:
                if proc is not None:
                    stats.pop('pool_stuck', 0)
                    procwatch.close(proc)
        else:
            for i in todo:
                if progress:
                    progress(total - 1, total, label[i])
                res = gen(jobs[i])
                self._cache_put(jobs[i][9], res)
                hits[i] = (spool.hold(res[0]),) + tuple(res[1:])

        # 第三遍：按原顺序汇总（日志顺序和以前一样）
        wrote = 0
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
            cid, nm, a, na, dst = jobs[op[1]][:5]
            fitted, notes, add = hits.pop(op[1])
            fitted = memuse.data(fitted)
            report.extend(f'一代 {nm}：{x}' for x in notes)
            for k2, v in add.items():
                stats[k2] = stats.get(k2, 0) + v
            if fitted is None:
                self._inc_note_skip(f'skin:{a}')
                if not add:
                    report.append(f'一代 {nm}：{short(na)} 放不进原文件，跳过')
                    stats['too_big'] = stats.get('too_big', 0) + 1
                continue
            files[dst['h']] = (na, xor_file(fitted, dst['e']))
            if frame_groups is not None and not is_skin_asset(na, a):
                frame_groups[dst['h']] = f'skin:{a}'
            wrote += 1
        return done

    CLASSIC_HEAVY = {'class': 0, 'vs': 1, 'voice': 2}

    def _classic_bg_run(self, jobs, todo, gen_child, bc7_each, cancel, set_pool):
        """后台提前生成：少量低优先级子进程做 todo 里的项，做完一项存一项。取消时 1 秒左右停下，抛 Cancelled。"""
        from concurrent.futures import ProcessPoolExecutor
        w = min(_classic_bg_workers(len(todo)), len(todo))
        bc7_each[0] = min(2, _encode_workers(w))
        pool = ProcessPoolExecutor(max_workers=w, initializer=_classic_bg_child)
        set_pool(pool)
        order = sorted(todo, key=lambda i: (self.CLASSIC_HEAVY.get(jobs[i][5], 3), i))
        ex = ThreadPoolExecutor(max_workers=w)
        try:
            def one(i):
                with memuse.gate.room(_classic_gb(jobs[i]), functools.partial(_check, cancel)):
                    return gen_child(jobs[i])
            futs = {ex.submit(one, i): i for i in order}
            left = set(futs)
            while left:
                ok, left = wait_futures(left, timeout=0.2, return_when=FIRST_COMPLETED)
                for fut in ok:
                    self._cache_put(jobs[futs[fut]][9], fut.result())
                _check(cancel)
            procwatch.close(pool)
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
            pass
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
