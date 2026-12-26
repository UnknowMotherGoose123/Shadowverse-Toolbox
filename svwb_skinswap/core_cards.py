"""SkinSwapper 的一部分：卡牌类：主数据改写（名字、字幕、演出）、异画、卡牌风格、联动风格、卡面互换、自定义卡面。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from . import cardvoice, errlog
from .core_base import (bundle_cabs, cards1, checksum, classic, CUSTOM_VER, darkframe, FIT_CACHE_VER, fit_size, forge_pck, FRAME_PARTS,
    frame_target, FRAME_TYPE_ONLY, hashlib, HOME_LABEL, is_special, json, LABEL_PATTERN, MASTER_NAME, MasterMemory,
    memuse, merge_cabs, norm_custom_cards, norm_faces, norm_styles, os, pck_grow_len, pck_room, pck_slow, re, rep,
    repaint_bundle_image, short, SLEEVE_PARTS, stagemod, thirdmod, threading, ThreadPoolExecutor, TRANSFORM_TABLES,
    to_aspect, UnityPy, wants, xor_file, xstyle, xstyles_missing_pack)


class CardsMixin:
    def _rewrite_master(self, mdata, swaps, classic_done=(), donors=(), frame_slots=None):
        """改写主数据。返回 (新内容, 改了几条文字, 其它改了几处)；什么都没改时原样返回 (mdata, 0, 0)。
        各步的先后有讲究：后一步读到的是前一步改过的表（见 MasterMemory.table）。"""
        mod_labels = []        # Mod 自带的名字/字幕：在底子皮肤的之后再写，所以 Mod 有的优先
        for x in swaps:
            if str(x[1]).startswith(thirdmod.MOD_PREFIX):
                labs = (thirdmod.load_mod(self.mods_dir, x[1]) or {}).get('labels') or {}
                if labs:
                    mod_labels.append((str(x[0]), x[2] if len(x) > 2 else None, labs))
        swaps = self._mod_effective(swaps)
        mm = MasterMemory(mdata)
        rows_idx = self._rows()
        by_lsm = {str(r[0]): r for r in mm.table('LeaderSkinMaster')}
        him_ids = ({str(r[0]) for r in mm.table('HomeIllustrationMaster')}
                   if 'HomeIllustrationMaster' in mm.header else set())

        def home_src(b, parts):
            if parts == ('home',):
                return b
            return self._home_source(rows_idx, b, by_lsm, him_ids) or b
        n = self._master_texts(mm, swaps, mod_labels, classic_done, home_src)

        # 暗金卡框：只给「官方有暗金框版本」的卡把 FrameId 改成 101，其它卡保持默认银色框
        # 电脑版国际服已通过 hotfix_intl 在 GameAssembly.dll 补齐战场卡框修复；手机版国际服代码在安装包内改不了，先不生效
        can_gold = self._can_gold()
        n_gold = darkframe.apply_to_master(mm, self.frame_gold_cards) if self.frame_gold and can_gold else 0
        if self.frame_gold and not can_gold:
            self.log('暗金卡框：手机版国际服暂不支持（改不了安装包里的游戏代码），这次没有生效')
        # 兑换券专属入场特效：和暗金框一样补「没装风格」的哨兵行，只填 StyleEffectId，不改游戏代码（全平台）
        n_fx = darkframe.apply_setfx(mm, self.card_setfx, self._setfx_ok(rows_idx)) if self.card_setfx else 0
        if n_fx:
            self.log(f'兑换券专属入场特效：{len(self.setfx_effective())} 张卡')
        self._gold_rows = n_gold
        self._setfx_rows = n_fx
        self._avatar_rows = n_av = self._master_avatar(mm)
        n_evo = self._master_skin_types(mm, swaps, classic_done, donors, frame_slots or {}, rows_idx)
        n_tf = self._master_transforms(mm, swaps, home_src)
        # 优先级：动态异画 > 卡牌风格 > 卡面互换（后两步把卡指向别的资源行，互换改的是这张卡自己的资源行）
        n_face = self._rewrite_card_faces(mm) + self._rewrite_custom_styles(mm)
        n_style = self._rewrite_card_styles(mm)     # 先换风格，同一张卡也选了动态异画时以异画为准
        n_card = self._rewrite_cards(mm)
        if n_gold or n_fx:
            n_style += darkframe.sync_sentinels(mm)   # 暗金框/入场特效补的哨兵行跟上风格替换后的卡面资源
        n_hv = self._rewrite_home_voice(mm, swaps)
        n_sw, self._stage_swap_skipped = stagemod.apply_swaps(mm, self.stage_swaps, self.scenes_downloaded(rows_idx))
        n_hv += n_sw
        self._stage_swap_rows = n_sw
        # 2026-12-05：漏算过乐园小人：只换了它、没有别的替换时主数据不会写回，不生效。新加的步骤都要算进 other
        other = n_evo + n_tf + n_card + n_style + n_face + n_hv + n_gold + n_av + n_fx
        if not n and not other:
            return mdata, 0, 0
        return mm.build(), n, other

    def _master_texts(self, mm, swaps, mod_labels, classic_done, home_src):
        """文字标签（主战者名字、台词字幕、卡名）。后写的优先：来源皮肤的 → Mod 自带的 → 卡面互换带的卡名 → 手动改的卡名。
        返回改了几条。home_src(来源皮肤, 部分)：主页台词从哪个主页插画取。"""
        d = {r[0]: r for r in mm.table('MasterTextLabel')}
        # 换皮复制名字/字幕时一律从改之前的标签取（2026-12-10：原来从正在改的 d 里取，来源皮肤自己也被换过时——两个皮肤
        # 互换、A←B 同时 B←C、来源位置放了一代主战者——就拿到改过的名字，沙箱测 1401⇄1601 后者叫成了芙莉莲）
        src_text = {k: r[1] for k, r in d.items()}
        n = self._classic_labels(d, classic_done)

        def put(key, text):
            r = list(d[key])
            r[1] = text
            d[key] = r

        def copy_from(src, a, home):
            """来源 src 的标签抄给 a（只抄 a 本来就有的）。home：只抄主页插画的那几种，否则只抄其它的。"""
            pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(src)))
            hit = 0
            for key, text in src_text.items():
                if key.startswith(HOME_LABEL) == home and pat.match(key):
                    ka = rep(key, src, a)
                    if ka in d:
                        put(ka, text)
                        hit += 1
            return hit
        for a, b, parts in swaps:
            if parts == SLEEVE_PARTS or str(b).startswith(thirdmod.MOD_PREFIX):
                continue
            if wants(parts, 'subtitle'):
                n += copy_from(b, a, False)
            if wants(parts, 'home'):
                n += copy_from(home_src(b, parts), a, True)
        for a, parts, labs in mod_labels:
            for key, text in labs.items():
                sid = thirdmod.label_sid(key)
                if not sid or not wants(parts, 'home' if key.startswith(HOME_LABEL) else 'subtitle'):
                    continue
                ka = rep(key, sid, a)
                if ka in d and str(d[ka][1]) != str(text):
                    put(ka, str(text))
                    n += 1
        self._face_names = 0
        manual = {str(k) for k in (self.names or {})}
        for cid, new_name in self._face_card_names(mm).items():
            key = f'CN_{cid}'
            if cid not in manual and key in d and str(d[key][1]) != new_name:
                put(key, new_name)
                n += 1
                self._face_names += 1
        # 卡牌改名：游戏显示卡名读的是 MasterTextLabel['CN_<基础卡ID>']（同一基础卡的普通/闪/异画共用）
        for cid, new_name in (self.names or {}).items():
            key = f'CN_{cid}'
            if key in d and str(d[key][1]) != str(new_name):
                put(key, str(new_name))
                n += 1
        n += self._classic_evo_labels(d, classic_done)
        n += self._xstyle_labels(d)
        if n:
            mm.set_table('MasterTextLabel', [d[k] for k in sorted(d, key=lambda s: s.encode('utf-16-be'))], high=True)
        return n

    def _face_card_names(self, mm):
        """卡面互换勾了「名字也换」（2026-12-06 加）的目标卡要显示的名字：{基础卡 ID: 来源卡的原名}。"""
        pairs = [(p[0], p[1]) for p in self.faces_effective() if len(p) > 4 and p[4]]
        if not pairs:
            return {}
        cards = {r[0]: r for r in mm.original_table('CardMaster')}
        names = {r[0]: r[1] for r in mm.original_table('MasterTextLabel')}
        out = {}
        for a, b in pairs:
            ba, bb = (cards.get(a) or [a, a])[1], (cards.get(b) or [b, b])[1]
            name = names.get(f'CN_{bb}') or names.get(f'CN_{b}')
            if name:
                out[str(ba)] = str(name)
        return out

    def _master_avatar(self, mm):
        """乐园小人：把装扮部件的模型名换成另一个已有模型（骨架/动作共用 p1，换名即可）。返回改了几行。"""
        if not self.avatar:
            return 0
        tabs = {s[0]: s[2] for s in self.AVATAR_SLOTS}
        n = self._rewrite_costumes(mm) + self._rewrite_emotes(mm)
        for slot, src, dst in self.avatar:
            if str(slot) == 'costume':
                continue                      # 变身套装按整行换，见 _rewrite_costumes
            tname = tabs.get(str(slot))
            if not tname or tname not in mm.header or not src or src == dst:
                continue
            rows = mm.table(tname)
            hits = [r for r in rows if len(r) > 1 and isinstance(r[1], str) and r[1] == str(src)]
            for r in hits:
                r[1] = str(dst)
            if hits:
                mm.set_table(tname, rows)
                n += len(hits)
        return n

    def _master_skin_types(self, mm, swaps, classic_done, donors, frame_slots, rows_idx):
        """LeaderSkinMaster：[0]=ID [6]=SkinType [9]=BaseSkinId（进化特效/音效/战斗边框/进化点框按它加载）。返回改了几行。"""
        lsm = mm.table('LeaderSkinMaster')
        by = {str(r[0]): r for r in lsm}
        n = 0
        donor_set = {(str(a), str(b)) for a, b, _ in donors}
        yield_map = getattr(self, '_classic_yield', None) or {}
        user_framed = {str(a) for a, b, parts in swaps
                       if (str(a), str(b)) not in donor_set and not str(b).startswith(thirdmod.MOD_PREFIX)
                       and any(wants(parts, k) for k in FRAME_PARTS + ('evolve',))}

        def classic_slot(a):
            """这个目标要挂一代重绘边框时，用哪个边框槽位；不挂返回 None。"""
            fid = frame_slots.get(a)
            return fid if fid and fid != '100000' and a not in user_framed and 'battle_ui' not in yield_map.get(a, ()) else None

        def put(ra, want):
            nonlocal n
            if want and (ra[6], ra[9]) != want:
                ra[6], ra[9] = want
                n += 1
        for a, b, parts in swaps:
            if str(b).startswith(thirdmod.MOD_PREFIX):
                continue
            ra = by.get(a)
            if (a, b) not in donor_set:
                put(ra, frame_target(ra, by.get(b), parts))
            elif ra and len(ra) >= 10:
                # 一代主战者借普通皮肤的模型当底子：进化用通用效果（不能用 Type=1 的豪华演出），
                # 仅当挂了一代重绘边框时设为 FRAME_TYPE_ONLY=2（底子编号是自己）。
                fid = classic_slot(str(a))
                put(ra, (FRAME_TYPE_ONLY, 0) if fid else (0, 0))
        # 没有专属边框的皮肤另外加了一套边框时：改成「只有专属边框」，底子编号还是自己
        for a, _ in classic_done:
            ra, fid = by.get(str(a)), classic_slot(str(a))
            if ra and len(ra) >= 10 and fid and not is_special(ra):
                put(ra, (FRAME_TYPE_ONLY, 0))
        if n:
            mm.set_table('LeaderSkinMaster', lsm, high=True)
        # 开场 VS 立绘按皮肤自己的编号加载的名单（2026-12-13，hotfix._vsown_bodies）：底子编号不是自己、自己又有 vs_ 的皮肤。
        # 开场过场按底子编号加载 vs_，暂停菜单等按自己的编号，工具改了底子编号的目标开场就显示别的皮肤的原版立绘。
        # 游戏原版里底子编号不是自己的（1316、1334）都没有自己的 vs_，不进名单，行为不变
        self._vsown_ids = sorted(int(r[0]) for r in lsm if len(r) > 9 and r[9] and int(r[9]) != int(r[0])
                                 and f'Prefabs/LeaderSkin/vs_{r[0]}' in rows_idx)
        return n

    def _master_transforms(self, mm, swaps, home_src):
        """各界面里立绘的摆放参数（位置/旋转/缩放）按皮肤单独配置：让原皮肤跟来源保持一致。返回改了几张表。"""
        n = 0
        for table, (mode, part) in TRANSFORM_TABLES.items():
            if table not in mm.header:
                continue
            rows = mm.table(table)
            by = {str(r[0]): r for r in rows}
            changed = False
            for a, b, parts in swaps:
                if parts == SLEEVE_PARTS or str(b).startswith(thirdmod.MOD_PREFIX) or not wants(parts, part):
                    continue                  # 摆放参数跟着对应的立绘走：不换那张图就保持原样
                sb = home_src(b, parts) if part == 'home' else b
                rb = by.get(sb)
                if rb is not None:
                    new = list(rb)
                    new[0] = int(a)
                    if by.get(a) != new:
                        by[a] = new
                        changed = True
                elif a in by and mode == 'mirror':
                    del by[a]                 # 来源用默认摆放 → 原皮肤也用默认
                    changed = True
            if changed:
                mm.set_table(table, sorted(by.values(), key=lambda r: r[0]), high=True)
                n += 1
        return n

    def _card_art_ok(self, rows, deps, res):
        """检查高级异画资源（含材质依赖的高清背景贴图及进化后资源）是否已在本地下载完整。"""
        res = str(res)
        evo = str(int(res) + 1) if res.isdigit() else ''
        roots = [f'Card/Materials/{res}_2_M', f'Prefabs/Foil/{res}']
        if evo:
            roots += [f'Card/Materials/{evo}_2_M', f'Prefabs/Foil/{evo}']
        need = {n for n in roots if n in rows}
        for n in list(need):
            need |= {d for d in deps.get(n, ()) if d in rows}
        return all(self._file_ok(rows[n]) for n in need)

    def _setfx_ok(self, rows=None):
        """特效编号 → cmn_card_set_{编号}_2 在资源索引里且已下载（没下载的不补，免得出牌时去找不存在的资源）。"""
        rows = rows or self._rows()

        def ok(fx):
            r = rows.get(f'Battle/Effect/Prefab/cmn_card_set_{fx}_2')
            return bool(r) and self._file_ok(r)
        return ok

    def setfx_effective(self):
        """实际会生效的兑换券入场特效名单（选了、且这张卡有特效）。没载入主数据时原样返回。"""
        want = sorted({int(c) for c in self.card_setfx or []})
        if not want:
            return []
        try:
            rows = self._rows()
            mm = self._master(rows)
            have = darkframe.setfx_cards(mm, self._setfx_ok(rows)) if mm else None
        except Exception:
            have = None
        return [c for c in want if have is None or c in have]

    def setfx_list(self):
        """兑换券专属入场特效可选的卡：[{id, name, fx, tex, downloaded}]，按卡号排。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        cm = {r[0]: r for r in mm.table('CardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        ok = self._setfx_ok(rows)
        out = []
        for cid, fx in sorted(darkframe.setfx_cards(mm, lambda f: f'Battle/Effect/Prefab/cmn_card_set_{f}_2' in rows).items()):
            c = cm.get(cid)
            res = crm.get(c[2]) if c else None
            out.append({'id': cid, 'name': lab.get(f'CN_{cid}') or str(cid), 'fx': fx,
                        'tex': (res[2] if res and res[2] else (c[2] if c else None)),
                        'downloaded': ok(fx)})
        return out

    def card_art_list(self):
        """可以换成动态异画的卡：[{id: 普通卡 ID, hp: 高级异画卡 ID, name, downloaded, tex}]。
        tex：普通卡的卡面贴图编号（走 /img/cardtex/<tex>，和卡面互换页同一个缩略图接口），没有就是 0。
        2026-12-11：异画页原来用卡组列表的横条图（log_<id>0），太窄认不出是哪张卡，改成网格显示普通卡的卡面插画——
        用普通版而不用异画版，是因为玩家认得的是自己手里那张普通卡，而且普通卡贴图一般都已下载，异画的不一定。"""
        rows = self._rows()
        deps = self._deps()
        mm = self._master(rows)
        if not mm:
            return []
        cm = {r[0]: r for r in mm.table('CardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        lab, _ = self._labels(rows)
        out = []
        for r in mm.table('HighPremiumCard'):
            hp = cm.get(r[0])
            if not hp or hp[5] != 2 or hp[8] != hp[0]:
                continue                                 # 只列真正的异画卡（不列本工具复制出来的普通卡行）
            base = hp[6]
            res = str(hp[2])
            ok = self._card_art_ok(rows, deps, res)
            bres = crm.get((cm.get(base) or [0, 0, None])[2])
            tex = bres[1] if bres and (self.TEX_PREFIX + str(bres[1])) in rows else 0
            shop = res[:-1] if f'UI/Shop/utx_btn_shop_card_list_{res[:-1]}' in rows else ''
            out.append({'id': base, 'hp': hp[0], 'name': lab.get(f'CN_{base}') or r[1], 'downloaded': ok, 'tex': tex,
                        'shop': shop})
        return out

    def quiet_effective(self):
        """实际生效的“关掉入场立绘”的卡（必须同时选了卡面异画）。"""
        art = {int(x) for x in self.card_art}
        return sorted(int(c) for c in self.card_quiet if int(c) in art)

    def name_list(self):
        """可以改名的卡：[{id: 基础卡 ID, name: 现在的卡名}]。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        out = []
        for r in mm.table('BaseCardMaster'):
            cid = r[0]
            key = f'CN_{cid}'
            if key in lab:
                out.append({'id': int(cid), 'name': str(lab[key])})
        out.sort(key=lambda x: x['id'])
        return out

    def card_style_list(self):
        """有卡牌风格的卡：[{id: 普通卡 ID, name, also: [一起换的同组卡名], origTex: 原卡面贴图, cls, pack, packName,
        styles: [{sid, sids, name, tex, darkGold, downloaded}]}]。cls / pack 见 _card_cls_pack。
        CardStyleResource 列：[0]StyleId [1]CardId [2]CardResourceId [3]CardTextId [4]FrameId [5]StyleEffectId。
        - 同一张卡有两个风格插画相同、只是 FrameId 不同（101 = 暗金框）：合并成一个选项，标上 darkGold。
          卡框由服务器上“你装备的风格”决定，本工具只能换插画，所以两个选项效果一样。
        - 激奏/纹章等和原卡共用同一组风格的卡：并进原卡那一条（选风格时本来就一起换）。
        - 卡面资源不一定有自己的贴图（激奏版就借原卡的），贴图 ID 查 CardResourceMaster 第 3 列。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        cm = {r[0]: r for r in mm.table('CardMaster')}
        bcm = {r[0]: r for r in mm.table('BaseCardMaster')}
        lab, _ = self._labels(rows)
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}

        def voice(orig_res, res):
            a, b = crm.get(orig_res), crm.get(res)
            return bool(a and b and b[38] and a[38] != b[38])      # [38] VoiceBankName

        def tex(res):
            r = crm.get(res)
            return r[2] if r and r[2] else res

        def ok(t):
            n = f'Assets/_Wizard2Resources/Card/Textures/{t}'
            return n in rows and self._file_ok(rows[n])

        groups = {}
        for r in mm.table('CardStyleResource'):
            if r[0] in darkframe.SENTINELS:        # 暗金卡框补的哨兵行（CardStyleId.None），不是可选的风格
                continue
            groups.setdefault(r[0], []).append(r)
        cards = {}
        for sid, rs in groups.items():
            for r in rs:
                c = cm.get(r[1])
                # 普通卡（1 开头）、衍生卡（9 开头：妖精、骑士……）、活动版（8 开头，和原卡同一组风格，下面并进去）；FoilType 0
                # （2026-12-06 在卡牌风格里面看不到衍生卡，如骑士和妖精——原来只收 1 开头的）
                if not c or c[5] != 0 or str(c[0])[0] not in '189':
                    continue
                ent = cards.setdefault(c[0], {'id': c[0], 'name': lab.get(f'CN_{c[0]}') or str(c[0]),
                                              'origTex': tex(c[2]), 'raw': []})
                ent['raw'].append((sid, tex(r[2]), r[4] or 0, voice(c[2], r[2])))
        # 同一组风格的卡并成一条（编号最小的那张为主；8 开头的活动版排最后，不当主条目）
        merged = {}
        for cid in sorted(cards, key=lambda c: (str(c)[0] == '8', c)):
            e = cards[cid]
            key = tuple(sorted({x[0] for x in e['raw']}))
            if key in merged:
                m = merged[key]
                if e['name'] != m['name'] and e['name'] not in m['also']:
                    m['also'].append(e['name'])
                continue
            e['also'] = []
            merged[key] = e
        out = []
        gold = darkframe.gold_base_cards(mm)
        for e in sorted(merged.values(), key=lambda x: (str(x['id'])[0] == '9', x['id'])):   # 衍生卡排在普通卡后面
            by_tex = {}
            for sid, t, frame, vo in sorted(e.pop('raw')):
                st = by_tex.get(t)
                if st is None:
                    st = by_tex[t] = {'sid': sid, 'sids': [], 'name': lab.get(f'CN_{sid}') or '', 'tex': t,
                                      'darkGold': False, 'voice': False, 'downloaded': ok(t)}
                st['sids'].append(sid)
                st['voice'] = st['voice'] or vo
                if frame:
                    st['darkGold'] = True
            styles = sorted(by_tex.values(), key=lambda x: min(x['sids']))
            if not styles:
                continue
            e['gold'] = e['id'] in gold          # 官方有暗金框版本：界面上可以单独给这张卡打开暗金框
            for st in styles:
                st['sid'] = min(st['sids'])          # 存进配置的是不带暗金框的那个（插画一样）
            for i, st in enumerate(styles):
                st['name'] = st['name'] or (f'风格 {i + 1}' if len(styles) > 1 else '风格')
            e['styles'] = styles
            e.update(self._card_cls_pack(e['id'], cm, bcm, lab))
            out.append(e)
        self._xstyle_list(out, cm, lab, rows, tex, bcm)
        return out

    @staticmethod
    def _card_cls_pack(cid, cm, bcm, lab):
        """卡牌风格页按职业、卡包筛选用（2026-12-11：137 张风格卡原来只能搜名字、一张张翻，难找）。
        - 职业：BaseCardMaster[2]，和卡面互换（card_face_list）、换皮网格同一套编号：0 中立、1 精灵 … 7 超越者。
        - 卡包：CardMaster[3]（10001 传说揭幕 … 10000 基础卡牌、90000 附属卡牌即衍生卡）；复刻版（[1] 指向原卡）按原卡算，
          和 darkframe._token_ids 的取法一样。名字取主数据标签 CPN_<卡包>，取不到就只给编号，界面显示「卡包 N」。"""
        c = cm.get(cid)
        if not c:
            return {'cls': 0, 'pack': 0, 'packName': ''}
        src = cm.get(c[1], c)
        b = bcm.get(c[1])
        try:
            pack = int(src[3])
        except (TypeError, ValueError, IndexError):
            pack = 0
        try:
            cls = int(b[2]) if b else 0
        except (TypeError, ValueError, IndexError):
            cls = 0
        return {'cls': cls, 'pack': pack, 'packName': str(lab.get(f'CPN_{pack}') or '') if pack else ''}

    def xstyles_supported(self):
        """国际服联动风格（哥斯拉、王者基多拉）只在电脑版提供。2026-12-10：手机上闪卡、非闪卡卡面都显示不出来
        （引用、格式、着色器开关都对得上也不行），手机版先去掉。"""
        return self._platform() != 'Android'

    def _xstyle_list(self, out, cm, lab, rows, tex, bcm=None):
        """把数据包里的国际服风格加进风格列表（2026-12-08，哥斯拉·巴哈姆特）。国服这张卡本来没有风格就新加一条。"""
        if not self.xstyles_supported():
            return
        for sid, st in xstyle.styles().items():
            cid = int(st['card'])
            c = cm.get(cid)
            if not c:
                continue
            ok = all(self._file_ok(rows[n]) for n in (xstyle.platform_name(f['name'], rows) for f in st['files'])
                     if n in rows)
            ent = next((e for e in out if e['id'] == cid), None)
            if ent is None:
                ent = {'id': cid, 'name': lab.get(f'CN_{cid}') or str(cid), 'origTex': tex(c[2]), 'also': [],
                       'styles': [], 'gold': False}
                ent.update(self._card_cls_pack(cid, cm, bcm or {}, lab))     # 新加的这条也要能按职业、卡包筛选
                out.append(ent)
            ent['styles'].append({'sid': sid, 'sids': [sid], 'name': st.get('label') or st.get('name') or '国际服风格',
                                  'tex': sid, 'darkGold': False, 'voice': True, 'downloaded': ok, 'intl': True})

    def _rewrite_card_styles(self, mm):
        """把 card_style 里的卡显示成选中的卡牌风格：CardStyleResource 里这个风格的每一行
        （普通版、闪卡版、欢迎卡、初始卡组版……）都把 CardMaster 的卡面资源改成风格的资源。卡 ID 不变。"""
        if not self.card_style:
            return 0
        n_x = self._xstyle_layout(mm) + self._xstyle_bgm(mm)
        want = {int(v) for v in self.card_style.values()}
        cmt = mm.table('CardMaster')
        by = {r[0]: r for r in cmt}
        n = 0
        srows = [r for r in mm.table('CardStyleResource') if r[0] in want]
        for r in srows:
            c = by.get(r[1])
            if c and c[2] != r[2]:
                c[2] = r[2]
                n += 1
        if n:
            mm.set_table('CardMaster', cmt, high=True)
        n += n_x
        # 保留原版语音：风格资源行里的语音列换回这张卡原本资源行的（插画、特效还是风格的）
        # 语音用卡面替换那边的：一代语音写在这张卡自己的语音包里，同样换回原本资源行的；卡面互换的用来源卡的
        keep = {int(self.card_style[b]): (b, None) for b in self.keepvoice_effective()}
        keep.update({int(self.card_style[a]): (a, None if b == 'c1' else b) for a, b in self.facevoice_effective()})
        if keep:
            orig = {r[0]: r for r in mm.original_table('CardMaster')}
            ocrm = {r[0]: r for r in mm.original_table('CardResourceMaster')}
            crt = mm.table('CardResourceMaster')
            crm = {r[0]: r for r in crt}
            m = 0
            for r in srows:
                if r[0] not in keep or r[1] not in orig:
                    continue
                c, (a, b) = orig[r[1]], keep[r[0]]
                src, dst = crm.get(c[2]), crm.get(r[2])
                if b and c[6] == a:                      # 激奏这类一起换风格的条目不动（和卡面互换一样）
                    vb = self._face_variants(orig, b)
                    src = ocrm.get(vb.get(c[5], vb.get(0))) or src
                if not src or not dst or src is dst:
                    continue
                for i in self.VOICE_COLS:
                    if dst[i] != src[i]:
                        dst[i] = src[i]
                        m += 1
            if m:
                mm.set_table('CardResourceMaster', crt, high=True)
            n += m
        return n

    def xstyles_effective(self):
        """实际生效的国际服风格 {卡 ID: 说明}：选了国际服风格，而且这张卡没有同时选动态异画、自定义卡面
        （它们改的是同一批文件，以它们为准）。"""
        if not self.xstyles_supported():
            return {}          # 手机版不提供：以前选过的也不写，下次替换时先还原，装过的文件回到原版
        art = {int(x) for x in self.card_art}
        custom = {int(k) for k in norm_custom_cards(self._custom_all())}
        out = {}
        for cid, sid in (self.card_style or {}).items():
            st = xstyle.get(sid)
            if st and int(cid) == int(st['card']) and int(cid) not in art and int(cid) not in custom:
                out[int(cid)] = st
        return out

    def xstyles_missing(self):
        """选了联动风格但缺数据包、这次替换会保持原版的卡 ID 列表（2026-12-11，见 xstyles_missing_pack）。
        手机版本来就不提供联动风格（xstyles_effective 直接不写），不算缺包，返回空。"""
        if not self.xstyles_supported():
            return []
        return xstyles_missing_pack(self.card_style, self.card_art, self._custom_all())

    def _xstyle_layout(self, mm):
        """国际服风格的插画构图和原卡不同：这张卡的资源行（普通、闪卡……）里立绘缩放/偏移换成风格的。"""
        eff = self.xstyles_effective()
        if not eff:
            return 0
        crt = mm.table('CardResourceMaster')
        rows = self._rows()

        def have(i, v):
            # 51/52 列是卡被破坏时的通用特效/音效（王者基多拉的雷击）：国服没有这个文件就保持原卡的
            if int(i) == 51 and v:
                return f'Battle/Effect/Prefab/{v}' in rows
            if int(i) == 52 and v:
                return any(f'/f/{v}.pck' in n_ for n_ in (f'sound/Windows/f/{v}.pck', f'sound/Android/f/{v}.pck') if n_ in rows)
            return True
        n = 0
        for st in eff.values():
            dst = int(st['dstRes'])
            for r in crt:
                if r[0] == dst or r[2] == dst:
                    for i, v in st['layout'].items():
                        if r[int(i)] != v and have(i, v):
                            r[int(i)] = v
                            n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n

    def _xstyle_bgm(self, mm):
        """国际服联动风格打出这张卡时换战斗 BGM（国际服 BattleCardBgmMaster：[卡 ID, [风格 ID…], 音乐包名]）。
        国服这张表是空的，但客户端有这个功能（BattleBgmController.SetOverrideBgm）：风格列表为空时不看装备的风格，
        所以加一行 [卡, [], 借来的音乐包名]——我们的风格是本地显示，服务器记的风格是 0。音乐放在借来的位置（见 build_xstyles）。
        游戏设置里开了「替换 BGM」（直播用）时游戏本身就不换。"""
        want = {cid: st['bgm'] for cid, st in self.xstyles_effective().items() if st.get('bgm')}
        if not want or 'BattleCardBgmMaster' not in mm.header:
            return 0
        rows = self._rows()
        want = {cid: b for cid, b in want.items()
                if xstyle.platform_name(f'sound/Windows/m/{b}.pck', rows) in rows}
        if not want:
            return 0
        t = [r for r in mm.table('BattleCardBgmMaster') if r[0] not in want]
        t += [[cid, [], b] for cid, b in want.items()]
        mm.set_table('BattleCardBgmMaster', sorted(t, key=lambda r: r[0]), high=True)
        return len(want)

    @staticmethod
    def _xstyle_phone_bundle(data_style, data_a):
        """手机版：以手机里原卡的贴图包 data_a 为底，换上数据包（电脑平台）里的插画，按 data_a 每张贴图原来的格式重新编码。
        同名贴图对应；数据包只有一张贴图时就用它。返回新包或 None（对不上）。"""
        env_s = UnityPy.load(data_style)
        src = {}
        for o in env_s.objects:
            if o.type.name == 'Texture2D':
                t = o.read()
                src[t.m_Name] = t.image.convert('RGBA')
        if not src:
            return None
        env = UnityPy.load(data_a)
        f = env.file
        flags = (int(f.dataflags), int(getattr(f, '_block_info_flags', 3)))
        todo = []
        for o in env.objects:
            if o.type.name != 'Texture2D':
                continue
            t = o.read()
            img = src.get(t.m_Name) or (next(iter(src.values())) if len(src) == 1 else None)
            if img is None:
                return None
            todo.append((t, img, False))
        if not todo:
            return None
        classic._set_textures(env, todo)
        try:
            return env.file.save(packer=flags)
        except Exception:
            return env.file.save(packer='lz4')

    def _xstyle_merge_deps(self, data, f, na, rows, skipped):
        """闪卡材质依赖的闪卡通用贴图包，目标原来的依赖清单里没有的，从游戏里读出来并进来（2026-12-09 现象：闪卡版
        王者基多拉一片白、哥斯拉一片黑——缺的图层贴图没加载）。没有要并的、或者并失败了，原样返回。"""
        need = [d for d in (f.get('deps') or ()) if d in rows and d not in self._deps().get(na, set())]
        if not need:
            return data
        try:
            got = [self._read_orig(rows[d]) for d in need]
            if any(g is None for g in got):
                skipped.append(f'{short(na)} 要用的闪卡贴图没下载，闪卡效果可能不完整')
                got = [g for g in got if g is not None]
            return merge_cabs(data, got) if got else data
        except Exception as ex:
            skipped.append(f'{short(na)} 并入闪卡贴图失败（{ex}），闪卡效果可能不完整')
            return data

    @staticmethod
    def _xstyle_phone_effect(data_style, data_a):
        """手机版：电脑平台的特效包 → 安卓。平台标记照手机原包 data_a 的改；贴图（电脑是 DXT1/DXT5/BC7，手机显卡大多
        不支持）按 data_a 里最常用的格式重新编码（没有贴图时用 ASTC 6x6）；CAB 名字和 data_a 不一样时按顺序对上。
        材质用的着色器在共享包里（CAB-71818e85…，两个平台同名），不用动。返回新包或 None。"""
        from collections import Counter
        from UnityPy.enums import TextureFormat as _TF
        env_a = UnityPy.load(data_a)
        sf_a = next((v for v in env_a.file.files.values() if hasattr(v, '_m_target_platform')), None)
        if sf_a is None:
            return None
        fa = env_a.file
        flags = (int(fa.dataflags), int(getattr(fa, '_block_info_flags', 3)))
        fmts = Counter(int(o.read().m_TextureFormat) for o in env_a.objects if o.type.name == 'Texture2D')
        fmt = _TF(fmts.most_common(1)[0][0]) if fmts else _TF.ASTC_RGBA_6x6
        if fmt.name.startswith('ASTC_RGB_'):
            fmt = getattr(_TF, fmt.name.replace('ASTC_RGB_', 'ASTC_RGBA_'))   # 特效贴图大多带透明
        elif fmt.name in ('ETC_RGB4', 'ETC2_RGB'):
            fmt = _TF.ETC2_RGBA8
        env = UnityPy.load(data_style)
        for sf in env.file.files.values():
            if hasattr(sf, '_m_target_platform'):
                sf._m_target_platform = sf_a._m_target_platform
                sf.target_platform = sf_a.target_platform
        todo = []
        for o in env.objects:
            if o.type.name == 'Texture2D':
                t = o.read()
                todo.append((t, t.image.convert('RGBA'), False, {'m_TextureFormat': fmt}))
        if todo:
            classic._set_textures(env, todo)
        for sf in env.file.files.values():           # _set_textures 存过对象后再标一次平台（保险）
            if hasattr(sf, '_m_target_platform'):
                sf._m_target_platform = sf_a._m_target_platform
        raw = env.file.save(packer='none')
        cs, ca = bundle_cabs(data_style), bundle_cabs(data_a)
        if cs and ca and sorted(cs) != sorted(ca) and len(cs) == len(ca):
            for old, new in zip(sorted(cs), sorted(ca)):
                raw = raw.replace(old.encode(), new.encode()).replace(old.lower().encode(), new.lower().encode())
        env2 = UnityPy.load(raw)
        try:
            return env2.file.save(packer=flags)
        except Exception:
            return env2.file.save(packer='lz4')

    def _xstyle_labels(self, d):
        """国际服风格的卡名、风味文字（MasterTextLabel 里已有的键才改）。返回改了几条。"""
        n = 0
        for st in self.xstyles_effective().values():
            for key, text in (st.get('labels') or {}).items():
                if key in d and str(d[key][1]) != str(text):
                    r = list(d[key])
                    r[1] = text
                    d[key] = r
                    n += 1
        return n

    def _xstyle_files(self, rows, files, groups, stats, report):
        """国际服风格的文件：数据包里转换好的成品直接写进这张卡原本的资源位置（资源包核对 CAB 一致才写；
        语音/音效包要伪造游戏核对的校验值）。保留原版语音的卡不写语音包。"""
        eff = self.xstyles_effective()
        if not eff:
            return
        keep = set(self.keepvoice_effective())
        phone = self._platform() == 'Android'
        inc_only = getattr(self, '_inc_only', None)
        for cid, st in (eff.items() if inc_only is None or 'cards' in inc_only else ()):
            cname = st.get('label') or str(cid)
            done, skipped, missing = 0, [], []
            for f in st['files']:
                na = xstyle.platform_name(f['name'], rows)
                if f['kind'] == 'pck' and '/d/' in na and cid in keep:
                    continue
                dst = rows.get(na)
                if not dst or not self._file_ok(dst):
                    missing.append(na)
                    skipped.append(f'{short(na)}（游戏里没有或没下载）')
                    continue
                try:
                    data = xstyle.read(f['member'])
                except Exception as ex:
                    skipped.append(f'{short(na)}（联动风格数据包坏了，请重新下载：{ex}）')
                    continue
                if f['kind'] == 'bundle':
                    if phone:
                        data_a = self._read_orig(dst)
                        # 手机版（安卓）：数据包是电脑版国际服做的、电脑平台的资源包，安卓游戏加载不了（2026-12-09：
                        # 手机版王者基多拉卡面消失）。贴图包改成以手机里这张卡自己的包为底，插画按手机包原来的格式重新编码；
                        # 特效包（手机版也要换）把平台标记改成安卓、里面的贴图转成手机包用的格式
                        conv = (self._xstyle_phone_effect if na.startswith(('Battle/Effect/', 'Card/Materials/'))   # 特效包、闪卡材质：整包转格式
                                else self._xstyle_phone_bundle)
                        # ASTC 编码很慢（电脑上一张 1024 图 11 秒），结果缓存起来，重新替换时不用再编码
                        ckey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-phone', na, dst['h'], str(dst['l']),
                                                        hashlib.sha1(data).hexdigest()]).encode()).hexdigest()
                        hit = self._cache_get(ckey)
                        if hit is not None:
                            fitted = hit[0]
                        else:
                            try:
                                fitted = conv(data, data_a) if data_a else None
                            except Exception as ex:
                                print(f'[国际服风格] 手机版 {na} 转换失败：{ex!r}', flush=True)
                                fitted = None
                            if fitted is not None:
                                self._cache_put(ckey, (fitted, [], {}))
                        if fitted is None:
                            skipped.append(f'{short(na)}（转成手机格式失败）')
                            continue
                        fitted = self._xstyle_merge_deps(fitted, f, na, rows, skipped)
                        fitted = fit_size('bundle', fitted, dst['l'], grow=True)
                        if fitted is None:
                            skipped.append(f'{short(na)}（写不进去）')
                            continue
                        files[dst['h']] = (na, xor_file(fitted, dst['e']))
                        groups[dst['h']] = 'cards'
                        done += 1
                        continue
                    # 结果只取决于数据包里这一项、目标原包（哈希名即内容）、要并进来的依赖包：整项按这些缓存（2026-12-11 提速，
                    # 以前每次替换都要读原包核对结构、合并依赖、试压缩，两个联动风格约 1.3 秒）
                    need = sorted((d, rows[d]['h']) for d in (f.get('deps') or ()) if d in rows)
                    bkey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-bundle-1', na, dst['h'], str(dst['l']),
                                                    hashlib.sha1(data).hexdigest(), json.dumps(f.get('cab')),
                                                    json.dumps(need), json.dumps(sorted(self._deps().get(na, ())))
                                                    ]).encode()).hexdigest()
                    hit = self._cache_get(bkey)
                    if hit is not None and hit[0] is not None:
                        files[dst['h']] = (na, xor_file(hit[0], dst['e']))
                        groups[dst['h']] = 'cards'
                        done += 1
                        continue
                    data_a = self._read_orig(dst)
                    try:
                        cabs_a = bundle_cabs(data_a) if data_a else None
                    except Exception:
                        cabs_a = None              # 读不出原包（比如没有备份、游戏里是之前写进去的版本）就不核对
                    if f.get('cab') and cabs_a and sorted(cabs_a) != sorted(f['cab']):
                        skipped.append(f'{short(na)}（游戏里这个文件的结构和数据包不一样）')
                        continue
                    n_sk = len(skipped)
                    data = self._xstyle_merge_deps(data, f, na, rows, skipped)
                    fitted = fit_size('bundle', data, dst['l'], grow=True)
                    if fitted is not None and len(skipped) == n_sk and cabs_a is not None:
                        self._cache_put(bkey, (fitted, [], {}))
                else:
                    # 伪造校验值很慢（2026-12-09 测时：热缓存替换 183 秒里 169 秒在这里，每次都重算），结果缓存起来；
                    # 命中时再核对一次校验值（xxHash64，很快），对不上就重算
                    ckey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-pck', na, dst['h'], str(dst['l']), str(dst['e']),
                                                    str(dst['c']), hashlib.sha1(data).hexdigest()]).encode()).hexdigest()
                    hit = self._cache_get(ckey)
                    fitted = hit[0] if hit is not None else None
                    if fitted is not None and checksum(xor_file(fitted, dst['e'])) != dst['c']:
                        fitted = None
                    if fitted is None:
                        room = pck_room(dst['l'])
                        if room is not None and len(data) <= room and not pck_slow(dst['l']):
                            fitted, why = forge_pck(data + b'\x00' * (dst['l'] - len(data)), len(data), dst)
                        else:
                            L = pck_grow_len(max(len(data), dst['l']) if pck_slow(dst['l']) else len(data))
                            fitted, why = forge_pck(data + b'\x00' * (L - len(data)), len(data), dict(dst, l=L))
                        if fitted is None:
                            skipped.append(f'{short(na)}（{why}）')
                            continue
                        self._cache_put(ckey, (fitted, [], {}))
                if fitted is None:
                    skipped.append(f'{short(na)}（写不进去）')
                    continue
                files[dst['h']] = (na, xor_file(fitted, dst['e']))
                groups[dst['h']] = 'cards'
                done += 1
            if skipped:
                if len(missing) == len(skipped):
                    for name in missing:
                        self._inc_missing_file('cards', name)
                else:
                    self._inc_note_skip('cards')
                real = [x for x in skipped if '没下载' not in x]
                stats['failed'] = stats.get('failed', 0) + len(real)
                if real or not done:
                    self._note_failed('cards', f'{cname}：{(real or skipped)[0]}')
            stats['xstyle'] = stats.get('xstyle', 0) + done
            report.append(f'卡牌风格：{cname} 写入了 {done} 个文件' + (f'；跳过 {"、".join(skipped)}' if skipped else ''))
        n_fix = self._xstyle_fix_tex_refs(files, rows)
        if n_fix:
            report.append(f'卡牌风格：{n_fix} 个闪卡材质的卡面主图已对上卡图包里的贴图')

    def _xstyle_fix_tex_refs(self, files, rows):
        """联动风格的闪卡材质：卡面主图（_MainTex）要指到这张卡的卡图包里实际的贴图。
        ① 包对上了、对象编号还是国际服那张卡图的（国服包里没有这个对象）→ 卡面纯白（2026-12-09 电脑截图）；
        ② 手机版：材质是从电脑版转过来的，引用的是电脑版卡图包的 CAB，手机的卡图包 CAB 不一样 → 包都找不到，卡面全黑
           （2026-12-10 手机截图，装了①的修复还是黑：之前的模拟拿电脑包当手机原包，CAB 一样，没测出来）。
        所以不靠 CAB 认包：按材质的依赖表找卡图包（Card/Textures/…，没有就不动），主图引用对不上它时，「哪个包」和
        「第几个对象」都改到它上面。卡图包的内容用这次要写进游戏的版本，没写的读游戏里现有的。返回改了几个材质。"""
        from .texfit import _main_file, _cab_of
        import copy as _copy
        deps = self._deps()
        by_name = {na: h for h, (na, _e) in files.items()}
        cache = {}

        def tex_bundle(name):
            """(主文件名 CAB-…, [贴图对象编号])；读不出返回 None。"""
            if name not in cache:
                res = None
                try:
                    plain = (xor_file(memuse.data(files[by_name[name]][1]), rows[name]['e']) if name in by_name
                             else self._read_orig(rows[name]))
                    mf = _main_file(UnityPy.load(plain).file)
                    res = (mf.name, [pid for pid, o in mf.objects.items() if o.type.name == 'Texture2D'])
                except Exception:
                    errlog.note()
                cache[name] = res
            return cache[name]

        fixed = 0
        for h, (na, enc) in list(files.items()):
            if not na.startswith(('Card/Materials/', 'Card/MaterialsLow/')) or na not in rows:
                continue
            texs = [(d, tex_bundle(d)) for d in deps.get(na, ()) if 'Card/Textures/' in d and d in rows]
            texs = [(d, b) for d, b in texs if b and b[1]]
            if not texs:
                continue
            row = rows[na]
            enc = memuse.data(enc)
            # 按材质内容 + 用到的卡图包（要写进去的按内容、没写的按哈希名）缓存结果（2026-12-11 提速）
            tid = [(d, hashlib.sha1(memuse.data(files[by_name[d]][1])).hexdigest() if d in by_name else rows[d]['h'])
                   for d in sorted(deps.get(na, ())) if 'Card/Textures/' in d and d in rows]
            tkey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-tex-1', na, hashlib.sha1(enc).hexdigest(),
                                            json.dumps(tid)]).encode()).hexdigest()
            hit = self._cache_get(tkey)
            if hit is not None:
                if hit[0]:
                    files[h] = (na, hit[0])
                    fixed += 1
                continue
            try:
                env = UnityPy.load(xor_file(enc, row['e']))
                m = _main_file(env.file)
                changed = False
                for o in env.objects:
                    if o.type.name != 'Material':
                        continue
                    tt = o.read_typetree()
                    hit = False
                    for k, v in tt['m_SavedProperties']['m_TexEnvs']:
                        if k != '_MainTex':
                            continue
                        t = v['m_Texture']
                        fid = t.get('m_FileID') or 0
                        if not (0 < fid <= len(m.externals)) or not t.get('m_PathID'):
                            continue
                        cab = _cab_of(m.externals[fid - 1].path).lower()
                        same = [b for _d, b in texs if b[0].lower() == cab]
                        if same:
                            target = same[0]
                        elif len(texs) == 1:
                            target = texs[0][1]
                        else:
                            continue
                        tcab, ids = target
                        if tcab.lower() != cab:
                            # 指向目标卡图包的外部引用：已有就用，没有就加一条
                            path = f'archive:/{tcab}/{tcab}'
                            idx = next((i + 1 for i, e in enumerate(m.externals) if _cab_of(e.path).lower() == tcab.lower()), 0)
                            if not idx:
                                ne = _copy.copy(m.externals[fid - 1])
                                ne.path = path
                                m.externals.append(ne)
                                idx = len(m.externals)
                            t['m_FileID'] = idx
                            hit = True
                        if t['m_PathID'] not in ids and len(ids) == 1:
                            t['m_PathID'] = ids[0]
                            hit = True
                    if hit:
                        o.save_typetree(tt)
                        changed = True
                if not changed:
                    self._cache_put(tkey, (b'', [], {}))
                    continue
                f = env.file
                out = f.save(packer=(int(f.dataflags), int(getattr(f, '_block_info_flags', 3))))
                out = fit_size('bundle', out, row['l'], grow=True)
                if out is not None:
                    files[h] = (na, xor_file(out, row['e']))
                    fixed += 1
                    self._cache_put(tkey, (memuse.data(files[h][1]), [], {}))
            except Exception as ex:
                print(f'[国际服风格] 校正 {na} 的卡面引用失败：{ex!r}', flush=True)
        return fixed

    # CardResourceMaster 里的语音列：VoiceBankName, PlayVoice, AttackVoice, EvoAttackVoice, EvolveVoice,
    # EvolveVoiceLifetime, DestroyVoice, EvoDestroyVoice, TokenDestroyVoice, SkillVoice, EvoSkillVoice, ActVoice
    VOICE_COLS = (38, 39, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50)

    def keepvoice_effective(self):
        """实际生效的“风格保留原版语音”的卡：选了风格、没被卡面异画盖掉、也没有改用卡面替换那边的语音。"""
        skip = {int(x) for x in self.card_art} | {a for a, _b in self.facevoice_effective()}
        cards = self.card_style_keepvoice if self.card_style_voice else self.card_style
        return sorted(int(c) for c in cards if int(c) in self.card_style and int(c) not in skip)

    def facevoice_effective(self):
        """选了卡牌风格、语音用卡面替换那边的卡（2026-12-24，逐张选）：[[卡 ID, 'c1' = 一代卡面的语音 / 卡面互换的来源卡 ID]]。
        那边没有换语音的、选了动态异画的、国际服联动风格（语音直接写在这张卡自己的语音包里）不算。"""
        if not self.card_style_facevoice:
            return []
        art, style = {int(x) for x in self.card_art}, norm_styles(self.card_style)
        faces = {p[0]: p[1] for p in norm_faces(self.card_faces) if p[2]}
        c1 = {v['cid'] for v in norm_custom_cards(self._custom_all()).values() if v.get('voice')}
        return [[c, faces.get(c) or 'c1'] for c in sorted({int(x) for x in self.card_style_facevoice})
                if c in style and c not in art and not xstyle.looks_like_xstyle(style[c]) and (c in faces or c in c1)]

    def style_voice_sig(self):
        """卡牌风格的语音设置（实际生效的），和 applied_style_voice 比较。"""
        return [self.keepvoice_effective(), self.facevoice_effective()]

    def applied_style_voice(self):
        return [sorted(map(int, self.state.get('card_style_keepvoice') or [])),
                [list(x) for x in self.state.get('card_style_facevoice') or []]]

    # ------------------------------------------------------------ 卡面互换
    # CardResourceMaster 里决定卡面插画的列：TextureName, HeaderTextureName（卡组/对战记录的横条图），
    # 普通/进化/超进化三种形态的插画裁切（Tilling*/Offset*）。贴图按 TextureName 加载：
    # Card/Textures/{TextureName}（进化后 +1）、材质 Card/Materials/{TextureName}_M（闪卡的 TextureName 指向闪卡材质）
    FACE_COLS = (1, 2) + tuple(range(26, 38))
    TEX_PREFIX = 'Assets/_Wizard2Resources/Card/Textures/'
    CREST_ICON = 'Card/IconCrest/CRT_'

    def faces_effective(self):
        """实际生效的卡面互换：同一张卡也选了卡面异画或卡牌风格时以那两个为准（这组不生效）。"""
        busy = {int(x) for x in self.card_art} | {int(k) for k in self.card_style}
        return [p for p in norm_faces(self.card_faces) if p[0] not in busy]

    def _foil_faces(self, cm):
        """卡面互换里要用来源卡动态异画的组：[(目标卡, 异画卡 ID, 语音也换)]（来源卡没有异画的忽略）。"""
        out = []
        for a, b, voice, foil, *_ in self.faces_effective():
            rb = cm.get(b)
            hp = cm.get(rb[8]) if foil and rb else None
            if hp and hp[5] == 2:
                out.append((a, hp[0], voice))
        return out

    def uses_foil_code(self):
        """需要改游戏代码（让普通卡也加载异画的人物动画）：选了卡面异画，或卡面互换里用了异画。"""
        return bool(self.card_art) or any(p[3] for p in self.faces_effective())

    @staticmethod
    def _face_variants(cm, cid):
        """一张普通卡各版本用的卡面资源：{FoilType: 资源 ID}（0 普通、1 闪卡；欢迎卡和普通版共用资源）。"""
        r = cm.get(cid)
        out = {}
        for v in ((r[6], r[7]) if r else ()):
            x = cm.get(v)
            if x and x[5] in (0, 1):
                out[x[5]] = x[2]
        return out

    def _has_evo(self, rows, tex):
        return isinstance(tex, int) and (self.TEX_PREFIX + str(tex + 1)) in rows

    def card_face_list(self):
        """可以互换卡面的卡：{cards: [{id, name, cls, tex, evo, token, voice, also, downloaded}], classes: {职业: 名字}}。
        只列普通卡、衍生卡和剧情/活动专用卡（1/9/8 开头、FoilType 0、有自己的贴图）；共用同一张贴图的卡（激奏版等）并成一条。
        2026-12-04 衍生卡（证据、骑士、妖精等）也能选——9 开头的衍生卡原来就有
        （默认被「含衍生卡」筛掉），8 开头的剧情/活动卡（烈绝的试炼、理外之“黑”、各种特殊纹章，86 张）原来漏了。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return {'cards': [], 'classes': {}}
        cm = {r[0]: r for r in mm.table('CardMaster')}
        bcm = {r[0]: r for r in mm.table('BaseCardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        lab, _ = self._labels(rows)
        classes = {str(i): lab.get(f'ClassName_{i:04d}') or f'职业 {i}' for i in sorted({b[2] for b in bcm.values()})}
        if classes.get('5', '').startswith('职业'):
            classes['5'] = '夜魔'
        seen, out = {}, []
        for cid in sorted(cm, key=lambda c: (str(c)[0] == '8', c)):   # 8 开头的排最后：和 1/9 开头的共用贴图时主条目不变
            r = cm[cid]
            if r[5] != 0 or str(cid)[0] not in '189' or r[6] != cid:
                continue
            res = crm.get(r[2])
            tex = res[1] if res else None
            name = lab.get(f'CN_{cid}') or str(cid)
            if tex is None or (self.TEX_PREFIX + str(tex)) not in rows:
                continue
            if tex in seen:
                if name not in seen[tex]['also'] and name != seen[tex]['name']:
                    seen[tex]['also'].append(name)
                continue
            b = bcm.get(r[1])
            hp = cm.get(r[8])
            e = {'id': cid, 'name': name, 'cls': b[2] if b else 0, 'tex': tex, 'evo': self._has_evo(rows, tex),
                 'hp': hp[0] if hp and hp[5] == 2 else 0,
                 'token': str(cid)[0] in '89', 'voice': bool(res[38]), 'also': [],
                 'downloaded': self._file_ok(rows[self.TEX_PREFIX + str(tex)])}
            seen[tex] = e
            out.append(e)
        return {'cards': out, 'classes': classes}

    @staticmethod
    def _crest_resources(mm, cm):
        """纹章、信仰、加护这类在战场上显示成小图标的条目用的卡面资源 ID（BaseCardMaster[1] 卡种：1～4 是能打出的牌）。"""
        kind = {r[0]: r[1] for r in mm.original_table('BaseCardMaster')}
        ids = {c for c, r in cm.items() if kind.get(r[1], 0) > 4}
        return {cm[c][2] for c in ids} | {r[2] for r in mm.original_table('CardStyleResource') if r[1] in ids}

    def _crest_icon_ok(self, rows, tex):
        row = rows.get(f'{self.CREST_ICON}{tex}')
        return bool(row) and self._file_ok(row)

    def _rewrite_card_faces(self, mm):
        """card_faces 里的每组 [A, B, 语音]：A 的普通版/闪卡版显示 B 对应版本的卡面插画（贴图、横条图、裁切），
        语音为真时连 B 的语音一起换。改的是 A 自己的资源行（和共用 A 这张贴图的激奏版等资源行），
        卡 ID、CardMaster 都不变，B 本身不受影响；数值都从原版读，A↔B 互换也不会串。
        A 是随从（有进化后卡面）而 B 没有进化卡面时跳过（进化后会找不到贴图）。
        A 的纹章和 A 共用贴图编号，战场上的纹章图标按这个编号读 Card/IconCrest/CRT_<编号>，只有本来带纹章的卡才有；
        B 没有这张图标时纹章保持原样，不然图标是一个白框（2026-12-23）。"""
        self.faces_skipped = []
        pairs = self.faces_effective()
        if not pairs:
            return 0
        rows = self._rows()
        cm = {r[0]: r for r in mm.original_table('CardMaster')}
        ocrm = {r[0]: r for r in mm.original_table('CardResourceMaster')}
        lab = {r[0]: r[1] for r in mm.original_table('MasterTextLabel')}
        by_tex = {}
        for rid, r in ocrm.items():
            by_tex.setdefault(r[1], []).append(rid)
        crests = self._crest_resources(mm, cm)
        crt = mm.table('CardResourceMaster')
        crm = {r[0]: r for r in crt}
        n = 0
        for a, b, voice, foil, *_ in pairs:
            if foil and cm.get(cm.get(b, [0] * 9)[8], [0] * 6)[5] == 2:
                continue                          # 用来源卡的动态异画：在 _rewrite_cards 里处理
            va, vb = self._face_variants(cm, a), self._face_variants(cm, b)
            if 0 not in va or 0 not in vb or va[0] not in ocrm or vb[0] not in ocrm:
                continue
            if self._has_evo(rows, ocrm[va[0]][1]) and not self._has_evo(rows, ocrm[vb[0]][1]):
                self.faces_skipped.append((lab.get(f'CN_{a}') or a, lab.get(f'CN_{b}') or b))
                continue
            own = set(va.values())
            for ft, ra in va.items():
                src = ocrm.get(vb.get(ft, vb[0]))
                if not src or ra not in ocrm:
                    continue
                for rid in by_tex.get(ocrm[ra][1], [ra]):
                    dst = crm.get(rid)
                    if dst is None or (rid in crests and self._crest_icon_ok(rows, ocrm[ra][1])
                                       and not self._crest_icon_ok(rows, src[1])):
                        continue
                    cols = self.FACE_COLS + (self.VOICE_COLS if voice and rid in own else ())
                    for i in cols:
                        if dst[i] != src[i]:
                            dst[i] = src[i]
                            n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n

    def _rewrite_custom_styles(self, mm):
        """自定义卡面的卡，在游戏里装备了卡牌风格时也显示自定义卡面（2026-12-22：传承的意志装了风格，换了没效果）。
        自定义卡面只改这张卡原版的贴图包，装了风格时游戏按 CardStyleResource 去读风格自己的贴图。
        把风格资源行里决定插画的几列换成原版卡的，风格的语音（连一代语音一起换的除外）、特效、卡框不动。
        同一张卡在工具里选了异画、风格、卡面互换的，以那边为准，不改。
        主数据每次都整份重算，所以要看全部自定义卡面，不能只看这次重做的几张（_custom_all）。"""
        cc = norm_custom_cards(self._custom_all())
        if not cc:
            return 0
        skip = self._custom_hidden()
        rows = self._rows()
        cm = {r[0]: r for r in mm.original_table('CardMaster')}
        ocrm = {r[0]: r for r in mm.original_table('CardResourceMaster')}

        def tex_of(cid):
            return (ocrm.get((cm.get(cid) or [0] * 3)[2]) or [0] * 2)[1]
        texs, voiced = set(), set()
        for item in cc.values():
            cid = item['cid']
            tex = tex_of(cid)
            row = rows.get(f'{self.TEX_PREFIX}{tex}')
            if (cid not in skip and row and self._file_ok(row)
                    and os.path.isfile(os.path.join(self.custom_cards_dir, item['normal']['file']))):
                texs.add(tex)
                bank = (ocrm.get((cm.get(cid) or [0] * 3)[2]) or [0] * 39)[38]
                if item.get('voice') and any(self._file_ok(r) for _, r in self._card_banks(rows, {bank}).get(bank, ())):
                    voiced.add(tex)
        if not texs:
            return 0
        crt = mm.table('CardResourceMaster')
        crm = {r[0]: r for r in crt}
        n = 0
        for sr in mm.original_table('CardStyleResource'):       # [1]CardId（普通、闪卡、初始卡组版各一行）[2]CardResourceId
            c = cm.get(sr[1])
            if not c or c[6] in skip or tex_of(c[6]) not in texs:       # [6] NormalCardId
                continue
            src, dst = ocrm.get(c[2]), crm.get(sr[2])
            if not src or not dst or src[0] == dst[0]:
                continue
            for i in self.FACE_COLS + (self.VOICE_COLS if tex_of(c[6]) in voiced else ()):
                if dst[i] != src[i]:
                    dst[i] = src[i]
                    n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n

    def _custom_hidden(self):
        """自定义卡面让位的卡：工具里另外选了异画、卡牌风格、卡面互换的（联动风格除外，它反过来给自定义卡面让位）。"""
        return ({int(c) for c in self.card_art} | {int(p[0]) for p in self.faces_effective()}
                | {int(c) for c, s in (self.card_style or {}).items() if not xstyle.looks_like_xstyle(s)})

    def _custom_voice_hidden(self):
        """一代语音让位的卡：同上，选了风格但语音指定用一代的除外。"""
        return self._custom_hidden() - {a for a, b in self.facevoice_effective() if b == 'c1'}

    def _custom_hidden_by(self, cid):
        """这张卡的自定义卡面让位给了哪一项（给替换报告用的名字）。"""
        if cid in {int(c) for c in self.card_art}:
            return '动态异画'
        return '卡牌风格' if cid in {int(c) for c in self.card_style or {}} else '卡面互换'

    @staticmethod
    def _card_banks(rows, banks):
        """卡牌语音包在资源索引里的位置：{包名: [(资源名, 行)]}（日语、英语各一个）。"""
        out = {}
        for na, row in rows.items():
            if na.startswith('sound/') and na.endswith('.pck') and na.rsplit('/', 1)[1][:-4] in banks:
                out.setdefault(na.rsplit('/', 1)[1][:-4], []).append((na, row))
        return out

    def _custom_card_voices(self, rows, files, groups, stats, report):
        """选了一代卡面又连语音一起换的卡：把一代语音写进这张卡自己的语音包（见 cardvoice.py）。"""
        hidden = self._custom_voice_hidden()
        todo = {k: v for k, v in norm_custom_cards(self.custom_cards).items() if v.get('voice')}
        mdata = self._read_orig(rows[MASTER_NAME]) if todo and rows.get(MASTER_NAME) else None
        if not mdata:
            return
        mm = MasterMemory(mdata)
        cm, crt = {r[0]: r for r in mm.table('CardMaster')}, mm.table('CardResourceMaster')
        crm, lab = {r[0]: r for r in crt}, {r[0]: r[1] for r in mm.table('MasterTextLabel')}
        for k in [k for k, v in todo.items() if v['cid'] in hidden]:
            by = self._custom_hidden_by(todo.pop(k)['cid'])
            tip = '。想用一代的语音，到「卡牌风格」页把这张卡的语音改成「来自一代卡面」' if by == '卡牌风格' else f'；取消{by}后再点「一键替换」'
            report.append(f'一代卡面 {lab.get(f"CN_{k}") or k}：这张卡另外选了{by}，以{by}为准，一代的卡面和语音没有生效{tip}')
        bank_of = {k: (crm.get((cm.get(v['cid']) or [0] * 3)[2]) or [0] * 39)[38] for k, v in todo.items()}
        where = self._card_banks(rows, {b for b in bank_of.values() if b})
        for k, item in todo.items():
            bank, name = bank_of[k], lab.get(f'CN_{k}') or k
            if not bank or bank not in where:
                report.append(f'一代卡面 {name}：这张二代卡本来就没有语音，只换卡面')
                continue
            texts = [r[i] for r in crt if r[38] == bank for i in self.VOICE_COLS[1:] if isinstance(r[i], str) and r[i]]
            got = 0
            for na, dst in where[bank]:
                if not self._file_ok(dst):
                    continue
                try:
                    data, note = self._custom_voice_pck(item['voice'], bank, texts, dst)
                except Exception as ex:
                    errlog.note('一代卡牌语音')
                    data, note = None, f'失败（{ex}）'
                if data is None and not note:         # 纹章、特性这类条目的语音没有对应的一代台词
                    report.append(f'一代卡面 {name}：没有能换成一代的语音，只换卡面')
                    continue
                if data is None:
                    report.append(f'一代卡面 {name}：语音 {short(na)} {note}，保留二代原语音')
                    stats['failed'] = stats.get('failed', 0) + 1
                    self._note_failed(f'customcard:{k}', f'语音没换成：{note}')
                    self._inc_note_skip(f'customcard:{k}')
                    continue
                files[dst['h']] = (na, xor_file(data, dst['e']))
                groups[dst['h']] = f'customcard:{k}'
                got += 1
                report.append(f'一代卡面 {name}：{note}')
            if not got and not any(self._file_ok(d) for _, d in where[bank]):
                report.append(f'一代卡面 {name}：游戏里还没下载这张卡的语音，先只换卡面')
                self._inc_note_skip(f'customcard:{k}')         # 下载后要重做

    def _custom_voice_pck(self, voice, bank, texts, dst):
        """生成一个写好一代语音的语音包，返回 (明文, 说明)；做不了返回 (None, 原因)，原因为空 = 没有能换的台词。"""
        path = os.path.join(self.custom_cards_dir, voice['file'])
        if not os.path.isfile(path):
            return None, '语音文件不见了，请重新选一次'
        key = hashlib.sha1('\0'.join([FIT_CACHE_VER, cardvoice.sig(bank, texts), voice['sha1'], dst['h'], str(dst['l']),
                                      str(dst['c']), str(bool(self.allow_grow))]).encode()).hexdigest()
        hit = self._cache_get(key)
        if hit is not None:
            return hit[0], hit[1][0]
        orig = self._read_orig(dst)
        if not orig:
            return None, '读不到原来的语音包'
        out, n, mute = cardvoice.rewrite(orig, bank, texts, cardvoice.read_lines(path))
        if out is None:
            return None, ''
        size, room = dst['l'], pck_room(dst['l'])
        if room is None or len(out) > room or pck_slow(size):       # 游戏不核对文件大小：放不下就写更大的文件
            if not self.allow_grow:
                return None, '放不进原来的语音包'
            size = pck_grow_len(max(size, len(out)))
        row = dict(dst, l=size)
        data, why = forge_pck(fit_size('pck', out, size), len(out), row)
        if data is None:
            return None, why
        note = f'{n} 句语音换成一代的' + (f'，{mute} 句一代没有，静音' if mute else '')
        self._cache_put(key, (data, [note], {}))
        return data, note

    def _fit_custom_card_bundle(self, data_a, img, fit, limit, centering, na, notes):
        """将用户图片重绘进目标卡面纹理包，若超长则自动按比例降分辨率或降色阶使其精确放进原文件大小。"""
        full = repaint_bundle_image(data_a, img, fit=fit, bits=0, scale=1.0, centering=centering)
        fitted = fit_size('bundle', full, limit, self.allow_grow)
        if fitted is not None:
            return fitted
        packed = len(full)
        s = min(0.95, (limit / max(1, packed)) ** 0.5 * 0.96)
        while s >= 0.4:
            out = repaint_bundle_image(data_a, img, fit=fit, bits=0, scale=s, centering=centering)
            fitted = fit_size('bundle', out, limit)
            if fitted is not None:
                notes.append(f'{short(na)}：分辨率降到 {round(s * 100)}% 以放进原文件')
                return fitted
            s *= 0.9
        for bits in (6, 5, 4, 3):
            out = repaint_bundle_image(data_a, img, fit=fit, bits=bits, scale=0.75, centering=centering)
            fitted = fit_size('bundle', out, limit)
            if fitted is not None:
                notes.append(f'{short(na)}：分辨率降到 75% 且颜色精度降到 {bits} 位以放进原文件')
                return fitted
        return None

    def _custom_card_files(self, rows, files, groups, stats, report, progress=None, total=1):
        """生成自定义卡面所需的纹理包写回字典（高清主图、低配图、卡表横条图；随从兼容进化后）。"""
        cc = norm_custom_cards(self.custom_cards)
        if not cc:
            return
        mrow = rows.get(MASTER_NAME)
        mdata = self._read_orig(mrow) if mrow else None
        if not mdata:
            return
        mm = MasterMemory(mdata)
        cm = {r[0]: r for r in mm.table('CardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        lab = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
        from PIL import Image
        tasks = []
        for cid_s, item in cc.items():
            cid = item['cid']
            r = cm.get(cid)
            res = crm.get(r[2]) if r else None
            tex = res[1] if res else None
            if tex is None:
                report.append(f'自定义卡面：找不到卡 {cid_s} 的贴图编号，跳过')
                stats['skipped'] = stats.get('skipped', 0) + 1
                self._note_failed(f'customcard:{cid_s}', '游戏里找不到这张卡的卡图')
                continue
            cname = lab.get(f'CN_{cid}') or cid_s
            n_file = os.path.join(self.custom_cards_dir, item['normal']['file'])
            if not os.path.isfile(n_file):
                report.append(f'自定义卡面 {cname}：主图片文件丢失（{item["normal"]["file"]}），跳过')
                stats['failed'] = stats.get('failed', 0) + 1
                self._note_failed(f'customcard:{cid_s}', '图片文件不见了，请重新选一次图片')
                continue
            slots = [(tex, n_file, item['normal'], '未进化/主卡面')]
            if self._has_evo(rows, tex):
                if item.get('evo'):
                    e_file = os.path.join(self.custom_cards_dir, item['evo']['file'])
                    if os.path.isfile(e_file):
                        slots.append((tex + 1, e_file, item['evo'], '进化后'))
                    else:
                        report.append(f'自定义卡面 {cname}：进化后的图片文件丢失（{item["evo"]["file"]}）')
                        stats['failed'] = stats.get('failed', 0) + 1
                        self._note_failed(f'customcard:{cid_s}', '进化后的图片文件不见了，请重新选一次图片')
                    if not os.path.isfile(e_file) and item.get('evoSame', True):
                        slots.append((tex + 1, n_file, item['normal'], '进化后（复用主图）'))
                elif item.get('evoSame', True):
                    slots.append((tex + 1, n_file, item['normal'], '进化后（复用主图）'))
            n_before = len(tasks)
            for tid, ipath, pic, slot_label in slots:
                targets = (
                    (f'{self.TEX_PREFIX}{tid}', (0.5, 0.5)),
                    (f'Card/MaterialsLow/{tid}_M', (0.5, 0.5)),
                    (f'Card/Header/log_{tid}', (0.5, 0.5)),       # 和卡面裁同一块，横条取其中靠上的一段
                )
                for na, centering in targets:
                    dst = rows.get(na)
                    if not dst or not self._file_ok(dst):
                        if dst:
                            self._inc_note_skip(f'customcard:{cid_s}')     # 没下载：下载后要重做
                        continue
                    tasks.append((cid_s, cname, 'stretch' if pic.get('src') else item['fit'], slot_label, na, dst, ipath,
                                  pic['sha1'], centering))
            if len(tasks) == n_before:
                report.append(f'自定义卡面 {cname}：游戏里还没下载这张卡的卡图，跳过')
                stats['skipped'] = stats.get('skipped', 0) + 1
                self._note_failed(f'customcard:{cid_s}', '游戏里还没下载这张卡的卡图，先在游戏里看一次这张卡')

        if not tasks:
            return
        done_cards = {}
        img_cache = {}
        img_lock = threading.Lock()

        def run_one(t):
            cid_s, cname, fit, slot_label, na, dst, ipath, isha, centering = t
            key = hashlib.sha1('\0'.join([
                FIT_CACHE_VER, CUSTOM_VER, 'customcard', na, dst['h'], str(dst['l']), isha, fit, repr(centering),
            ] + (['grow'] if self.allow_grow else [])).encode()).hexdigest()
            hit = self._cache_get(key)
            if hit is not None:
                return t, hit
            notes = []
            try:
                data_a = self._read_orig(dst)
                if not data_a:
                    return t, (None, [f'自定义卡面 {cname}：读不到原包 {short(na)}'], {'skipped': 1})
                with img_lock:
                    im = img_cache.pop(ipath, None)
                    if im is None:
                        with Image.open(ipath) as raw_im:
                            im = raw_im.convert('RGBA')
                    img_cache[ipath] = im
                    while len(img_cache) > 4:            # 同一张图的几个尺寸是挨着做的，只留最近几张（每张 16 MB）
                        img_cache.pop(next(iter(img_cache)))
                hdr = na.startswith('Card/Header/')
                # 横条不留黑边：选了「完整显示」也按裁切填满来取
                im = to_aspect(im, cards1.ART[0] / cards1.ART[1], 'cover' if hdr and fit == 'contain' else fit, centering)
                if hdr:
                    im = cards1.header_image(im)
                fit = 'stretch'
                with memuse.gate.room(0.4):
                    fitted = self._fit_custom_card_bundle(data_a, im, fit, dst['l'], centering, na, notes)
                res = (fitted, notes, {} if fitted is not None else {'too_big': 1})
                if fitted is None:
                    notes.append(f'自定义卡面 {cname}：{short(na)} 放不进原文件，跳过')
                self._cache_put(key, res)
                return t, res
            except Exception as ex:
                return t, (None, [f'自定义卡面 {cname}：{short(na)} 失败（{ex}）'], {'failed': 1})

        if progress:
            progress(max(0, total - 1), total, f'正在生成 {len(cc)} 张自定义卡面…')
        workers = min(4, max(1, len(tasks)))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for t, (fitted, notes, add) in ex.map(run_one, tasks):
                cid_s, cname, fit, slot_label, na, dst, *_ = t
                if fitted is None:
                    if add.get('failed') or add.get('too_big'):
                        self._note_failed(f'customcard:{cid_s}', notes[-1] if notes else short(na))
                    self._inc_note_skip(f'customcard:{cid_s}')
                report.extend(notes)
                for sk, v in add.items():
                    stats[sk] = stats.get(sk, 0) + v
                if fitted is not None:
                    files[dst['h']] = (na, xor_file(fitted, dst['e']))
                    groups[dst['h']] = f'customcard:{cid_s}'
                    done_cards[cid_s] = (cname, done_cards.get(cid_s, (cname, 0))[1] + 1)
        for cid_s, (cname, cnt) in done_cards.items():
            report.append(f'自定义卡面：{cname} 已替换 {cnt} 个贴图包')

    STAGE_ASPECT = 740 / 416        # 场景投影按 FieldLow 预渲染图的宽高比构图（和 Atelier 一样）

    def _rewrite_cards(self, mm):
        """把 card_art 里的卡（普通版和闪卡版）显示成它的动态异画（卡面互换选了“异画”的，显示成来源卡的异画）：
        CardMaster 的卡面资源指向异画的资源、FoilType 设成 2（游戏按它走异画的材质和 Spine 动画），
        HighPremiumCard 里给这两张卡复制一份异画的动画缩放/位置。卡的 ID 不变，拥有/对战数据不受影响。"""
        ocm = {r[0]: r for r in mm.original_table('CardMaster')}
        foil_faces = self._foil_faces(ocm)
        if not self.card_art and not foil_faces:
            return 0
        cmt = mm.table('CardMaster')
        by = {r[0]: r for r in cmt}
        hpt = mm.table('HighPremiumCard')
        hpby = {r[0]: r for r in hpt}
        # 人物动画按卡 ID 加载（Prefabs/Foil/{卡ID}{0|1}）：StarterCardIdMapper 加“普通卡 → 异画卡”，
        # 配合 hotfix.py 的代码补丁，各界面找动画时都换成异画卡的 ID
        mpt = mm.table('StarterCardIdMapper')
        mpby = {r[0]: r for r in mpt}
        cst = mm.table('CardStyleResource')             # [0]StyleId [1]CardId [2]CardResourceId …
        style_by = {}
        for sr in cst:
            style_by.setdefault(sr[1], []).append(sr)
        # 初始卡组里的副本（卡包 81001/81002，如 86244110 灼热的安纳提玛·班德奈特）是另一张卡，原版映射表把它映射到
        # 普通卡（86244110 → 10144110）；游戏按映射后的 ID 找人物动画、判断是不是异画。只改普通/闪卡时，
        # 用初始卡组那张的人看不到效果（2026-12-07 替换了但是游戏内没效果）。副本一起改，映射直接指向异画卡。
        starters = {}
        for sr in mm.original_table('StarterCardIdMapper'):
            starters.setdefault(sr[1], []).append(sr[0])
        n = n_style = 0
        # （目标卡, 异画卡）：卡面异画是这张卡自己的异画；卡面互换选了“异画”的是来源卡的异画
        todo = [(int(base), (ocm.get(int(base)) or [0] * 9)[8]) for base in self.card_art]
        todo += [(a, h) for a, h, _ in foil_faces]
        rows = self._rows() if self.is_intl() else None
        deps = self._deps() if self.is_intl() else None
        for base, hid in todo:
            rb = by.get(base)
            hp = ocm.get(hid)                           # [8] HighRankFoilCardId
            if not rb or not hp or hp[5] != 2 or hp[0] not in hpby:
                continue
            if rows is not None and not self._card_art_ok(rows, deps, hp[2]):
                self.log(f'卡面异画：卡 {base} 的异画资源（含贴图/进化包）未下载完整，已跳过', 'warn')
                continue
            own = {rb[6], rb[7]}                        # [6] NormalCardId [7] FoilCardId
            for cid in own | {s for c in own for s in starters.get(c, ()) if s != hp[0]}:
                r = by.get(cid)
                if not r:
                    continue
                # 只换卡面资源 [2]，FoilType [5] 保持原样：FoilType 也决定能不能合成（非 0 的要先拥有才能合成），
                # 改成 2 会让没有这张卡的人合成不了。“是不是高级异画”改由 hotfix.py 的补丁经下面的映射判断
                o = ocm.get(cid) or r
                if (r[2], r[5]) != (hp[2], o[5]):
                    r[2], r[5] = hp[2], o[5]
                    n += 1
                if cid not in hpby:
                    nr = list(hpby[hp[0]])
                    nr[0] = cid
                    hpby[cid] = nr
                    n += 1
                if mpby.get(cid, [cid, None])[1] != hp[0]:
                    mpby[cid] = [cid, hp[0]]
                    n += 1
                # 卡牌风格：卡的主人装了风格时，游戏按 (风格ID, 卡ID) 查 CardStyleResource 取卡面资源，不看 CardMaster[2]；
                # 补丁又让这张卡算作高级异画，于是去找「风格插画_2_M」这个不存在的材质 → 卡面空白、没有人物。
                # 2026-12-07：卡面互换「焦灰的安纳提玛·班德奈特 ← 小凤异画」，对手装了班德奈特的风格。
                # 把这张卡的风格行也指向异画资源：装没装风格都显示成选定的异画（风格的卡框/特效列不动）
                for sr in style_by.get(cid, ()):
                    if sr[2] != hp[2]:
                        sr[2] = hp[2]
                        n_style += 1
        if n_style:
            mm.set_table('CardStyleResource', cst, high=True)
            n += n_style
        if n:
            mm.set_table('CardMaster', cmt, high=True)
            mm.set_table('HighPremiumCard', sorted(hpby.values(), key=lambda r: r[0]), high=True)
            mm.set_table('StarterCardIdMapper', sorted(mpby.values(), key=lambda r: r[0]), high=True)
        # 卡面互换用异画、但不换语音：异画资源行的语音列换回目标卡原本的（异画卡自己的语音也会跟着变）
        keep = [(a, h) for a, h, voice in foil_faces if not voice]
        if keep:
            crt = mm.table('CardResourceMaster')
            crm = {r[0]: r for r in crt}
            ocrm = {r[0]: r for r in mm.original_table('CardResourceMaster')}
            m = 0
            for a, h in keep:
                src, dst = ocrm.get((ocm.get(a) or [0] * 3)[2]), crm.get(ocm[h][2])
                if not src or not dst:
                    continue
                for i in self.VOICE_COLS:
                    if dst[i] != src[i]:
                        dst[i] = src[i]
                        m += 1
            if m:
                mm.set_table('CardResourceMaster', crt, high=True)
            n += m
        n += self._quiet_summons(mm)
        return n

    # CardResourceMaster 里决定打出时登场演出的列：SummonEffectPath, SummonMoveType, SummonTime, SummonFx
    SUMMON_COLS = (3, 4, 5, 6)

    def _quiet_summons(self, mm):
        """card_art_quiet 里的卡：保留异画卡面，但打出时不放异画专属的入场立绘演出。
        异画和普通版的资源行只差登场演出这几列（foil/smn_foil_… 带人物立绘），把异画资源行的这几列换回普通版的。
        这一行是异画卡和普通卡共用的，真异画卡的入场立绘也会一起关掉。"""
        quiet = {int(c) for c in self.card_quiet if int(c) in {int(x) for x in self.card_art}}
        if not quiet:
            return 0
        cm = {r[0]: r for r in mm.original_table('CardMaster')}
        crt = mm.table('CardResourceMaster')
        crm = {r[0]: r for r in crt}
        n = 0
        for base in quiet:
            rb = cm.get(base)
            hp = cm.get(rb[8]) if rb else None
            if not hp or hp[5] != 2:
                continue
            src, dst = crm.get(rb[2]), crm.get(hp[2])
            if not src or not dst:
                continue
            for i in self.SUMMON_COLS:
                if dst[i] != src[i]:
                    dst[i] = src[i]
                    n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n
