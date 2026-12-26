"""Backend（界面后台）的一部分：各类设置：自选背景图、登录界面、皮肤目录和预览、卡面 / 卡背 / 主页 / 乐园小人 / 改名 / 第三方 Mod / 卡牌风格 / 卡面互换 / 自定义卡面、战场背景和场景互换、一代主战者、一代卡背数据包。

2026-12-21 从 server.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 server_base 取；
手机外壳会改写的 game_running / detect_game_dirs 从 server_hooks 取（每次调用都去 server 上找，改写照样生效）。"""
from . import errlog
from .server_base import (_drive_of, _free_gb, _is_classic_patch, ApiError, app_dir, cards1, cardvoice, check_components, classic,
    CLASSIC_ENABLED, custom_card_paths, CUSTOM_FITS, exe_replaced, EXE_REPLACED_MSG, find_persistent, json, LOW_SPACE_GB, MASTER_NAME, memuse,
    norm_custom_cards, norm_faces, norm_foil_scenes, norm_styles, os, re, SkinSwapper, sleeve1, stagemod,
    swap_list, swap_record, thirdmod, threading, time, titlescreen)
from .core_base import petpatch
from .server_hooks import (game_running)


class ContentMixin:
    # ------------------------------------------------------------ 自选背景图片
    BG_MAX = 30 * 1024 * 1024
    BG_TYPES = ((b'\xff\xd8\xff', 'jpg', 'image/jpeg'), (b'\x89PNG', 'png', 'image/png'),
                (b'GIF8', 'gif', 'image/gif'), (b'BM', 'bmp', 'image/bmp'))

    def bg_file(self):
        """当前的背景图片：(路径, 类型) 或 (None, None)。"""
        for ext, ctype in (('jpg', 'image/jpeg'), ('png', 'image/png'), ('webp', 'image/webp'),
                           ('gif', 'image/gif'), ('bmp', 'image/bmp')):
            f = os.path.join(self.data_dir, f'ui_bg.{ext}')
            if os.path.isfile(f):
                return f, ctype
        return None, None

    # ---------- 登录界面（见 titlescreen） ----------
    TITLE_IMG = 'title_custom.png'
    TITLE_IMG_SIDE = 4096

    def title_image_path(self):
        return os.path.join(self.data_dir, self.TITLE_IMG)

    def _title_catalog(self):
        key = (self.sw.data_dir, self.cfg.get('game_dir', ''))
        cache = getattr(self, '_title_cat', None)
        if not cache or cache[0] != key:
            try:
                cat = titlescreen.catalog(self.sw.data_dir, self.cfg.get('game_dir', ''))
            except Exception:
                cat = {'images': list(titlescreen.FALLBACK_IDS), 'sounds': list(titlescreen.FALLBACK_SOUNDS),
                       'source': 'builtin'}
            cache = self._title_cat = (key, cat)
        return cache[1]

    def _title_info(self):
        c = titlescreen.norm_cfg(self.cfg.get('title_screen'))
        f = self.title_image_path()
        info = dict(c, hasImage=os.path.isfile(f), imgVer=int(os.path.getmtime(f)) if os.path.isfile(f) else 0,
                    carrier=titlescreen.CARRIER, defaultId=titlescreen.DEFAULT_ID, ok=False)
        if not self.sw:
            return info
        if self.is_phone():
            # 手机上标题画面在游戏安装包里改不了，左侧也不显示这一页；不去查文件（每次刷新状态都是一次 Shizuku 调用）
            info.update(why='手机版改不了登录界面（标题画面在游戏安装包里）', customWhy='手机版暂不支持')
            return info
        try:
            cat = self._title_catalog()
            ok, why = titlescreen.custom_supported(self.sw.data_dir)
            intl = self.sw.is_intl()
            info.update(ok=not intl, why='国际服没有热更新代码，改不了登录界面' if intl else '',
                        images=cat['images'], sounds=cat['sounds'], customOk=ok and not intl, customWhy=why,
                        applied=self.sw.state.get('title'), appliedCustom=bool(self.sw.state.get('title_custom')),
                        pending=self.sw.title_pending())
        except Exception as ex:
            info.update(why=f'读不到游戏里的标题画面（{ex}）')
        return info

    def set_title(self, body):
        """保存登录界面设置（下次一键替换时生效）。"""
        with self.lock:
            cur = dict(self.cfg.get('title_screen') or {})
            for k in ('mode', 'sound', 'logo', 'fx'):
                if k in body:
                    cur[k] = body[k]
            c = titlescreen.norm_cfg(cur)
            if c['mode'] == 'custom' and self.sw:
                ok, why = titlescreen.custom_supported(self.sw.data_dir)
                if not ok:
                    raise ApiError(why)
            c['img'] = cur.get('img', '')
            self.cfg['title_screen'] = c
            self._save_cfg()
            if self.sw:
                self._sync_sw(self.sw)
        return self.state()

    def set_title_image(self, body):
        """登录界面用的自己的图片：收下、转成 PNG 存在工具数据目录（太大的缩到 4096 以内）。clear=True 删掉。"""
        import base64
        import hashlib
        from PIL import Image
        f = self.title_image_path()
        if self.sw and not body.get('clear'):
            ok, why = titlescreen.custom_supported(self.sw.data_dir)
            if not ok:
                raise ApiError(why)
        if body.get('clear'):
            if os.path.isfile(f):
                os.remove(f)
            with self.lock:
                cur = dict(self.cfg.get('title_screen') or {})
                cur['img'] = ''
                cur['mode'] = 'off'                  # 「还原成原版」：去掉图片就是用回原版画面
                self.cfg['title_screen'] = cur
                self._save_cfg()
                if self.sw:
                    self._sync_sw(self.sw)
            return self.state()
        data = str(body.get('data') or '')
        if ',' in data[:100]:
            data = data.split(',', 1)[1]
        try:
            raw = base64.b64decode(data, validate=False)
        except Exception:
            raise ApiError('图片数据不对，请重新选择')
        if not raw:
            raise ApiError('没有收到图片')
        if len(raw) > self.BG_MAX:
            raise ApiError('图片太大了（超过 30 MB），请换一张小一点的')
        try:
            im = memuse.open_image(raw, 'RGB', self.TITLE_IMG_SIDE)
        except memuse.ImageTooBig as ex:
            raise ApiError(str(ex))
        except Exception:
            raise ApiError('打不开这张图片，请换 JPG 或 PNG')
        if min(im.size) < 64:
            raise ApiError('图片太小了')
        if max(im.size) > self.TITLE_IMG_SIDE:
            im.thumbnail((self.TITLE_IMG_SIDE, self.TITLE_IMG_SIDE), Image.LANCZOS)
        os.makedirs(self.data_dir, exist_ok=True)
        tmp = f + '.tmp'
        im.save(tmp, 'PNG')
        os.replace(tmp, f)
        with open(f, 'rb') as fp:
            sha = hashlib.sha1(fp.read()).hexdigest()[:16]
        with self.lock:
            cur = dict(self.cfg.get('title_screen') or {})
            cur['img'] = sha                 # 记进配置：换了图（文件名不变）整体替换的指纹也会变
            cur['mode'] = 'custom'           # 选了图就是用自己的图
            self.cfg['title_screen'] = cur
            self._save_cfg()
            if self.sw:
                self._sync_sw(self.sw)
        self.log(f'已选好登录界面图片（{im.width}×{im.height}），一键替换后生效', 'info')
        return self.state()

    # ---------- 伙伴显示（见 petpatch） ----------
    def _pet_info(self):
        info = {'id': petpatch.norm_pet(self.cfg.get('pet_show')) or 0, 'applied': 0, 'pending': False, 'ok': False, 'why': ''}
        if not self.sw or self.demo:
            return info
        if self.is_phone():
            info['why'] = '手机版暂不支持'
        elif self.sw.is_intl():
            info['why'] = '国际服没有伙伴系统，这一项只有国服能用'
        else:
            info.update(ok=True, applied=self.sw.state.get('pet') or 0, pending=self.sw.pet_pending())
        return info

    def pets_payload(self):
        info = self._pet_info()
        if not info['ok']:
            return {'pets': [], 'why': info['why']}
        try:
            pets = self.sw.pet_list()
        except Exception as ex:
            raise ApiError(f'读取伙伴失败：{ex}')
        return {'pets': pets, 'why': '' if pets else '游戏里没有找到伙伴的数据，可能要先把游戏更新到最新'}

    def set_pet(self, body):
        """保存伙伴显示的设置（下次一键替换时生效）。id 为 0 = 关掉。"""
        pet = petpatch.norm_pet(body.get('id'))
        if body.get('id') not in (0, None) or pet:
            got = self.pets_payload()
            hit = next((x for x in got['pets'] if x['id'] == pet), None)
            if not hit:
                raise ApiError(got['why'] or '没有这个伙伴')
            if not hit['downloaded']:
                raise ApiError('游戏里还没下载这个伙伴的资源，先在游戏里下载完整资源')
        with self.lock:
            self.cfg['pet_show'] = pet or 0
            self._save_cfg()
            if self.sw:
                self._sync_sw(self.sw)
        return self.state()

    def _bg_ver(self):
        f, _ = self.bg_file()
        return int(os.path.getmtime(f)) if f else 0

    def set_background(self, body):
        import base64
        for ext in ('jpg', 'png', 'webp', 'gif', 'bmp'):
            old = os.path.join(self.data_dir, f'ui_bg.{ext}')
            if body.get('clear') and os.path.isfile(old):
                os.remove(old)
        if body.get('clear'):
            self.log('已移除背景图片', 'info')
            return self.state()
        data = str(body.get('data') or '')
        if ',' in data[:100]:
            data = data.split(',', 1)[1]           # data:image/xxx;base64,....
        try:
            raw = base64.b64decode(data, validate=False)
        except Exception:
            raise ApiError('图片数据不对，请重新选择')
        if not raw:
            raise ApiError('没有收到图片')
        if len(raw) > self.BG_MAX:
            raise ApiError('图片太大了（超过 30 MB），请换一张小一点的')
        ext = next((e for magic, e, _ in self.BG_TYPES if raw.startswith(magic)), None)
        if not ext and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
            ext = 'webp'
        if not ext:
            raise ApiError('只支持 JPG、PNG、WebP、GIF、BMP 格式的图片')
        os.makedirs(self.data_dir, exist_ok=True)
        dst = os.path.join(self.data_dir, f'ui_bg.{ext}')
        with open(dst + '.tmp', 'wb') as fp:
            fp.write(raw)
        os.replace(dst + '.tmp', dst)
        for e in ('jpg', 'png', 'webp', 'gif', 'bmp'):          # 新图写好了再删别的格式的旧图
            old = os.path.join(self.data_dir, f'ui_bg.{e}')
            if e != ext and os.path.isfile(old):
                os.remove(old)
        with self.lock:
            ui = dict(self.cfg.get('ui') or {})
            ui.setdefault('bgAlpha', 60)
            self.cfg['ui'] = ui
            self._save_cfg()
        self.log(f'已设置背景图片（{len(raw) // 1024} KB）', 'ok')
        return self.state()

    # ------------------------------------------------------------ catalogue / preview / images
    def skins_payload(self):
        with self.lock:
            return {'ver': self.skins_ver, 'loading': self.loading, 'skins': self.skins,
                    'thumbVer': int(self.cfg.get('thumb_ver') or 0)}

    def _bump_thumbs(self):
        """主战者缩略图的版本号加一（2026-12-11 复核）：导入别处的替换记录、Mod 标记变化、一键还原原版后，
        同一个皮肤的缩略图内容变了，可 /img/thumb/<id> 有 24 小时浏览器缓存，界面会接着显示旧图。
        前端把这个版本号拼进图片地址；存在配置里，重开工具后也不会退回到以前缓存过的地址。"""
        with self.lock:
            self.cfg['thumb_ver'] = int(self.cfg.get('thumb_ver') or 0) + 1
            try:
                self._save_cfg()
            except OSError:
                pass

    def preview(self, a, b):
        self._require_game()
        if not a or not b or str(a) == str(b):
            raise ApiError('请选择两个不同的皮肤')
        return self.sw.preview(a, b)

    def image(self, kind, sid):
        sw = self.sw
        if not sw or not re.fullmatch(r'(?:c1_)?\d{1,10}', sid or ''):
            return None
        key = (kind, sid)
        with self.lock:
            lk = self.img_locks.setdefault(key, threading.Lock())
        with lk:
            p = sw.export_image(kind, sid, os.path.join(self.cache_dir, 'img'))
        err = getattr(sw, 'last_image_error', None)
        if p is None and err and not getattr(self, '_img_error_logged', False):
            self._img_error_logged = True        # 只记第一次：图片全坏时不刷屏
            first, _, detail = err.partition('\n')
            self.log(f'皮肤图片导出失败：{first}', 'error')
            self.log(detail, 'debug')
        return p

    # ------------------------------------------------------------ plan / options
    def set_plan(self, plan):
        swaps, seen = [], set()
        for item in plan or []:
            a, b = str(item.get('target', '')), str(item.get('source', ''))
            if not a or not b or a == b or a in seen:
                continue
            parts = item.get('parts')
            if parts is not None and not isinstance(parts, list):
                raise ApiError('parts 必须是列表')
            seen.add(a)
            swaps.append(swap_record(*swap_list([(a, b, parts)])[0]))
        with self.lock:
            self.cfg['swaps'] = swaps
            self._save_cfg()
        self._kick_precompute(swaps)
        return self.state()

    def _card_art(self):
        return [int(c) for c in self.cfg.get('card_art') or []]

    def _card_art_applied(self):
        return [int(c) for c in (self.sw.state.get('card_art') or [])] if self.sw and not self.demo else []

    def cards_payload(self):
        """可以换成动态异画的卡（主数据改了才重新读）。"""
        if not self.sw or self.demo:
            return {'cards': []}
        try:
            return {'cards': self.sw.card_art_list(), 'setfx': self.sw.setfx_list()}
        except Exception as ex:
            raise ApiError(f'读取卡牌数据失败：{ex}')

    def set_card_setfx(self, ids):
        """兑换券专属入场特效：要加上的普通卡 ID（卡面异画页里逐张选）。"""
        if not isinstance(ids, list):
            raise ApiError('ids 必须是列表')
        ids = sorted({int(x) for x in ids if str(x).isdigit()})
        with self.lock:
            self.cfg['card_setfx'] = ids
            self._save_cfg()
            if self.sw:
                self._live().card_setfx = ids
        return self.state()

    def set_card_art(self, ids, quiet=None):
        """ids：显示成动态异画的卡；quiet：其中关掉入场立绘演出的卡（不传就保持原设置）。"""
        if not isinstance(ids, list):
            raise ApiError('ids 必须是列表')
        ids = sorted({int(x) for x in ids if str(x).isdigit()})
        if quiet is None:
            quiet = self.cfg.get('card_quiet') or []
        if not isinstance(quiet, list):
            raise ApiError('quiet 必须是列表')
        quiet = sorted({int(x) for x in quiet if str(x).isdigit() and int(x) in ids})
        with self.lock:
            self.cfg['card_art'] = ids
            self.cfg['card_quiet'] = quiet
            self._save_cfg()
            if self.sw:
                self._live().card_art = ids
                self._live().card_quiet = quiet
        return self.state()

    def sleeves_payload(self):
        if not self.sw or self.demo:
            return {'sleeves': []}
        try:
            items = self.sw.sleeve_list()
        except Exception as ex:
            raise ApiError(f'读取卡背失败：{ex}')
        with self.lock:
            self.sleeve_names = {x['id']: x['name'] for x in items}
        return {'sleeves': items}

    def _sleeve_name(self, sid):
        names = getattr(self, 'sleeve_names', None)
        if names is None and self.sw and not self.demo:
            try:
                self.sleeves_payload()
            except ApiError:
                pass
            names = getattr(self, 'sleeve_names', None) or {}
        return f'{(names or {}).get(str(sid), sid)}({sid})'

    def set_sleeves(self, pairs):
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        out, seen = [], set()
        for p in pairs:
            a, b = str(p.get('target', '')), str(p.get('source', ''))
            ok_b = b.isdigit() or (sleeve1.is_classic(b) and b[len(sleeve1.PREFIX):].isdigit())
            if b.startswith(thirdmod.MOD_PREFIX):
                # 卡背 Mod：Mod 里要有卡背材质包
                m = thirdmod.load_mod(self._mods_dir(), b)
                ok_b = bool(m and thirdmod.sleeve_asset(m))
                b = thirdmod.MOD_PREFIX + thirdmod.norm_mod_id(b) if ok_b else b
            if not a.isdigit() or not ok_b or a == b or a in seen:
                continue
            seen.add(a)
            out.append([a, b])
        with self.lock:
            self.cfg['sleeves'] = out
            self._save_cfg()
        return self.state()

    def homes_payload(self):
        if not self.sw or self.demo:
            return {'homes': []}
        try:
            homes = self.sw.home_list()
        except Exception as ex:
            raise ApiError(f'读取主页插画失败：{ex}')
        with self.lock:
            self.home_names = {h['id']: h['name'] for h in homes}
        return {'homes': homes}

    def _home_name(self, hid):
        names = getattr(self, 'home_names', None)
        if names is None and self.sw and not self.demo:
            try:
                self.homes_payload()
            except ApiError:
                pass
            names = getattr(self, 'home_names', None) or {}
        return f'{(names or {}).get(str(hid), hid)}({hid})'

    def set_home_swaps(self, pairs):
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        out, seen = [], set()
        for p in pairs:
            a, b = str(p.get('target', '')), str(p.get('source', ''))
            if not a.isdigit() or not b.isdigit() or a == b or a in seen:
                continue
            seen.add(a)
            out.append([a, b])
        with self.lock:
            self.cfg['home_swaps'] = out
            self._save_cfg()
        return self.state()

    def _card_quiet(self):
        art = set(self._card_art())
        return sorted(int(c) for c in self.cfg.get('card_quiet') or [] if int(c) in art)

    def _card_quiet_applied(self):
        return sorted(int(c) for c in (self.sw.state.get('card_quiet') or [])) if self.sw and not self.demo else []

    def _card_setfx(self):
        """选了专属入场特效的兑换券卡（普通卡 ID）。"""
        return sorted({int(c) for c in self.cfg.get('card_setfx') or [] if str(c).isdigit()})

    def _card_setfx_eff(self):
        """其中实际会生效的（有特效、资源已下载）：和替换记录比较用这个，免得没下载的卡一直提示要重新替换。"""
        if not self.sw or self.demo:
            return self._card_setfx()
        try:
            return self.sw.setfx_effective()
        except Exception:
            return self._card_setfx()

    def _card_setfx_applied(self):
        return sorted(int(c) for c in (self.sw.state.get('card_setfx') or [])) if self.sw and not self.demo else []

    def _frame_gold(self):
        """要显示暗金框的普通卡 ID（卡牌风格列表里逐张选）。"""
        return sorted({int(c) for c in self.cfg.get('frame_gold_cards') or [] if str(c).isdigit()})

    def _frame_gold_applied(self):
        if not self.sw or self.demo:
            return []
        st = self.sw.state
        if st.get('frame_gold') and not st.get('frame_gold_cards'):
            return [0]                    # 旧版总开关替换进去的（所有暗金卡）：和任何逐张选的都不一样，界面提示要重新替换
        return sorted(int(c) for c in st.get('frame_gold_cards') or [])

    def _foil_scenes(self):
        return norm_foil_scenes(self.cfg.get('foil_scenes'))

    def _foil_scenes_eff(self):
        """真的会生效的场景：手机国际服改不了游戏代码，设了也没用，不能一直显示「有改动没替换」。"""
        return self._foil_scenes() if not self.sw or self.demo or self.sw._can_foil() else []

    def _foil_scenes_applied(self):
        return norm_foil_scenes(self.sw.state.get('foil_scenes')) if self.sw and not self.demo else []

    def set_foil_scenes(self, scenes):
        """设置“全部普卡显示为官方闪卡”的生效场景（'battle'|'deck'|'collection' 的子集）。"""
        if scenes is None:
            scenes = []
        if not isinstance(scenes, list):
            raise ApiError('scenes 必须是列表')
        norm = norm_foil_scenes(scenes)
        with self.lock:
            self.cfg['foil_scenes'] = norm
            self._save_cfg()
            if self.sw:
                self._live().foil_scenes = norm
        return self.state()

    def _names(self):
        out = {}
        for k, v in (self.cfg.get('names') or {}).items():
            try:
                n = int(k)
            except (TypeError, ValueError):
                continue
            name = str(v).strip()
            if name:
                out[str(n)] = name
        return out

    def _names_applied(self):
        if not self.sw or self.demo:
            return {}
        return {str(k): str(v) for k, v in ((self.sw.state or {}).get('names') or {}).items()}

    def _avatar(self):
        """乐园小人替换：[[槽位, 原模型, 显示成]]，见 core.SkinSwapper.AVATAR_SLOTS。"""
        out, seen = [], set()
        for x in (self.cfg.get('avatar') or []):
            if not isinstance(x, (list, tuple)) or len(x) != 3:
                continue
            slot, src, dst = (str(x[0]).strip(), str(x[1]).strip(), str(x[2]).strip())
            if not slot or not src or not dst or src == dst:
                continue
            key = (slot, src, dst)
            if key in seen:
                continue
            seen.add(key)
            out.append([slot, src, dst])
        return out

    def _avatar_applied(self):
        if not self.sw or self.demo:
            return []
        return [list(x) for x in ((self.sw.state or {}).get('avatar') or [])]

    def _avatar_thumb_path(self, name):
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'avatar_thumbs')
        if not re.match(r'^[A-Za-z0-9_]+$', name or ''):
            return None
        p = os.path.join(base, name + '.webp')
        return p if os.path.isfile(p) else None

    def avatar_thumbs(self):
        """套装缩略图：{模型名: /api/avatar_thumb?name=...}（只列有图的）。"""
        out = {}
        for slot in (self.sw.avatar_models() if self.sw and not self.demo else []):
            if slot.get('slot') != 'costume':
                continue
            for m in slot.get('models') or []:
                if self._avatar_thumb_path(m):
                    out[m] = '/api/avatar_thumb?name=' + m
        return out

    def avatar_thumb_bytes(self, name):
        p = self._avatar_thumb_path(name)
        if not p:
            raise ApiError('没有这张缩略图')
        with open(p, 'rb') as f:
            return f.read()

    def avatar_icon_bytes(self, kind, item_id):
        """乐园上衣 / 动作图标（从游戏资源解出来，见 core.avatar_icon）。"""
        if not self.sw or self.demo:
            raise ApiError('没有游戏目录')
        data = self.sw.avatar_icon(kind, item_id)
        if not data:
            raise ApiError('游戏里没有这个图标')
        return data

    def avatar_payload(self):
        slots = self.sw.avatar_models() if self.sw and not self.demo else []
        try:
            costumes = self.sw.avatar_costumes() if self.sw and not self.demo else []
        except Exception as ex:
            self.log(f'读取乐园小人变身套装失败：{ex}', 'warn')
            costumes = []
        for c in costumes:
            if self._avatar_thumb_path(c['model']):
                c['thumb'] = '/api/avatar_thumb?name=' + c['model']
        # 旧配置里套装按模型名记，换成套装 ID（界面按 ID 显示名字）
        by_model = {c['model']: c['id'] for c in costumes}
        lst = [[s, by_model.get(a, a), by_model.get(b, b)] if s == 'costume' else [s, a, b] for s, a, b in self._avatar()]
        try:
            extras = self.sw.avatar_extras() if self.sw and not self.demo else {}
        except Exception as ex:
            self.log(f'读取乐园小人上衣/动作列表失败：{ex}', 'warn')
            extras = {}
        return {'list': lst, 'applied': self._avatar_applied(), 'costumes': costumes,
                'slots': [s for s in slots if s.get('slot') != 'costume'], 'thumbs': self.avatar_thumbs() if slots else {},
                'tops': extras.get('tops') or [], 'emotes': extras.get('emotes') or [],
                'dedicated': extras.get('dedicated') or [], 'intl': bool(self.sw and not self.demo and self.sw.is_intl())}

    def set_avatar(self, lst):
        if lst is None:
            lst = []
        if not isinstance(lst, list):
            raise ApiError('列表格式不对')
        clean = []
        for x in lst:
            if not isinstance(x, (list, tuple)) or len(x) != 3:
                continue
            slot, src, dst = (str(x[0]).strip(), str(x[1]).strip(), str(x[2]).strip())
            if not slot or not src or not dst or src == dst:
                continue
            clean.append([slot, src, dst])
        with self.lock:
            self.cfg['avatar'] = clean
            self._save_cfg()
            if self.sw:
                self._live().avatar = [tuple(x) for x in clean]
        return self.state()

    def names_payload(self):
        if not self.sw or self.demo:
            return {'cards': []}
        try:
            return {'cards': self.sw.name_list()}
        except Exception as ex:
            raise ApiError(f'读取卡牌列表失败：{ex}')

    def set_names(self, names):
        """names：{基础卡 ID: 新名字}，空名字 = 恢复原名。"""
        if not isinstance(names, dict):
            raise ApiError('names 必须是对象')
        clean = {}
        for k, v in names.items():
            try:
                cid = int(k)
            except (TypeError, ValueError):
                continue
            name = str(v).strip()
            if name:
                if len(name) > 40:
                    raise ApiError('卡名最多 40 个字')
                clean[str(cid)] = name
        with self.lock:
            self.cfg['names'] = clean
            self._save_cfg()
            if self.sw:
                self._live().names = clean
        return self.state()

    def receive_mod_upload(self, rfile, n, name):
        """手机版选的 Mod 压缩包：边收边写到数据目录再导入，不整个读进内存（2026-12-20；以前转成 base64 发，要占包的 3～4 倍）。"""
        import tempfile
        self._require_game()
        os.makedirs(self.data_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='svmod_up_', suffix='.zip', dir=self.data_dir)
        try:
            with os.fdopen(fd, 'wb') as fp:
                while n > 0:
                    b = rfile.read(min(4 << 20, n))
                    if not b:
                        raise ApiError('文件没有传完整（连接中断），请重试')
                    fp.write(b)
                    n -= len(b)
            return self.import_mod({'path': tmp, 'name': name[:-4] if name.lower().endswith('.zip') else name or None})
        except OSError as ex:
            raise ApiError(f'保存 Mod 压缩包失败：{ex}')
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def import_mod(self, body):
        """扫描并导入第三方 Mod（支持文件夹路径、压缩包路径或浏览器上传的 base64 .zip）。"""
        import base64
        import tempfile
        self._require_game()
        from .core import ASSET_ANY, categorize
        mode = str(body.get('mode') or '')
        src_path = body.get('path')
        name = body.get('name')
        tmp_zip = None
        if body.get('data'):
            raw_b64 = str(body['data'])
            if ',' in raw_b64[:128]:
                raw_b64 = raw_b64.split(',', 1)[1]
            try:
                zbytes = base64.b64decode(raw_b64, validate=False)
            except Exception:
                raise ApiError('压缩包数据损坏，请重试')
            if not zbytes:
                raise ApiError('没有收到文件内容')
            os.makedirs(self.data_dir, exist_ok=True)
            fd, tmp_zip = tempfile.mkstemp(prefix='svmod_up_', suffix='.zip', dir=self.data_dir)
            with os.fdopen(fd, 'wb') as fp:
                fp.write(zbytes)
            src_path = tmp_zip
            if name and str(name).lower().endswith('.zip'):
                name = str(name)[:-4]
        elif not src_path:
            if os.name != 'nt':
                raise ApiError('手机/网页请使用「上传压缩包 (.zip)」导入第三方 Mod')
            result = {}

            def dlg():
                try:
                    from .winpick import pick_file, pick_folder
                    if mode == 'folder':
                        result['path'] = pick_folder('选择第三方 Mod 文件夹')
                    else:
                        result['path'] = pick_file(
                            '选择第三方 Mod 压缩包',
                            (('Mod 压缩包 (*.zip;*.7z;*.rar)', '*.zip;*.7z;*.rar'), ('所有文件', '*.*')),
                        )
                except Exception as ex:
                    result['error'] = str(ex)

            t = threading.Thread(target=dlg, daemon=True)
            t.start()
            t.join()
            if result.get('error'):
                raise ApiError('无法打开选择框：' + result['error'], 500)
            src_path = result.get('path')
            if not src_path:
                return {'cancelled': True, 'state': self.state()}

        try:
            rows = self.sw._rows()
            extra_rows = []
            pers = [find_persistent(d) for d in [self.cfg.get('game_dir'), *(self.cfg.get('game_dirs') or {}).values()] if d]
            cur_dir = os.path.normcase(os.path.normpath(self.cfg.get('game_dir') or ''))
            for d in (self.cfg.get('game_dirs') or {}).values():
                if not d or os.path.normcase(os.path.normpath(d)) == cur_dir or not find_persistent(d):
                    continue
                try:
                    other = SkinSwapper(d, self.data_dir)
                    other.hold_meta = bool(game_running())      # 开着的可能就是那一份游戏：读索引的副本，别去打开它正在用的
                    extra_rows.append(other._rows())
                except Exception:
                    errlog.note()
            mf = thirdmod.scan_and_import(src_path, self._mods_dir(), rows, ASSET_ANY, categorize,
                                          name=name, extra_rows=extra_rows, game_dirs=[p for p in pers if p])
        except ValueError as ex:
            raise ApiError(str(ex))
        except Exception as ex:
            raise ApiError(f'扫描第三方 Mod 失败：{ex}')
        finally:
            if tmp_zip and os.path.isfile(tmp_zip):
                try:
                    os.remove(tmp_zip)
                except OSError:
                    pass
        if thirdmod.mod_kind(mf) == 'sleeve':
            with self.lock:
                self.sleeve_names = None            # 卡背列表里多了这个 Mod
            self.log(f'已导入卡背 Mod「{mf["name"]}」' + (f'（作者 {mf["author"]}）' if mf.get('author') else '')
                     + '：到「卡背」页，把它选在「换成」就能用', 'ok')
            return {'imported': mf['id'], 'kind': 'sleeve', 'assetCount': mf['asset_count'],
                    'unmatchedCount': mf.get('unmatched_count', 0), 'origId': mf.get('orig_id'), 'state': self.state()}
        orig_desc = self._name(mf['orig_id']) if mf.get('orig_id') else '未知'
        msg = f'已导入第三方 Mod「{mf["name"]}」：识别 {mf["asset_count"]} 个资源（来自 {orig_desc}）'
        if mf.get('unmatched_count'):
            msg += f'，另有 {mf["unmatched_count"]} 个文件未识别'
        if mf.get('labels'):
            msg += f'；带了 {len(mf["labels"])} 条人物名字/语音字幕，替换时优先用 Mod 里的'
        else:
            msg += f'；没带人物名字和语音字幕，替换时用 {orig_desc} 的'
        self.log(msg, 'ok')
        return {'imported': mf['id'], 'kind': 'leader', 'assetCount': mf['asset_count'], 'unmatchedCount': mf.get('unmatched_count', 0),
                'origId': mf.get('orig_id'), 'state': self.state()}

    def set_mods_plan(self, items):
        from .core import norm_parts
        if not isinstance(items, list):
            raise ApiError('items 必须是列表')
        mdir = self._mods_dir()
        out, seen = [], set()
        for it in items:
            if not isinstance(it, dict):
                continue
            a = str(it.get('target', ''))
            mid = thirdmod.norm_mod_id(it.get('modId', ''))
            m = thirdmod.load_mod(mdir, mid) if a and mid and a not in seen else None
            if not m or thirdmod.mod_kind(m) == 'sleeve':
                continue
            p = norm_parts(it.get('parts'))
            seen.add(a)
            out.append({'target': a, 'modId': mid, 'parts': list(p) if p else None})
        with self.lock:
            self.cfg['mods'] = out
            self._save_cfg()
        return self.state()

    def mod_action(self, body):
        act = str(body.get('action') or '')
        mid = thirdmod.norm_mod_id(body.get('modId', ''))
        if not mid:
            raise ApiError('缺少 modId')
        if act == 'rename':
            try:
                mf = thirdmod.rename_mod(self._mods_dir(), mid, body.get('name', ''))
                self.log(f'第三方 Mod 已改名为「{mf["name"]}」', 'info')
            except ValueError as ex:
                raise ApiError(str(ex))
            return self.state()
        if act == 'delete':
            name = self._mod_name(mid)
            try:
                thirdmod.delete_mod(self._mods_dir(), mid)
            except OSError as ex:
                raise ApiError(f'「{name}」的文件正被别的程序占用，没删掉，请过一会儿再试（{ex}）', 409) from ex
            with self.lock:
                self.cfg['mods'] = [x for x in (self.cfg.get('mods') or []) if thirdmod.norm_mod_id(x.get('modId')) != mid]
                self.cfg['sleeves'] = [x for x in (self.cfg.get('sleeves') or []) if str(x[1]) != thirdmod.MOD_PREFIX + mid]
                self.sleeve_names = None
                self._save_cfg()
            self.log(f'已删除第三方 Mod：{name}', 'info')
            return self.state()
        raise ApiError(f'未知操作：{act}')

    def _card_style(self):
        return norm_styles(self.cfg.get('card_style'))

    def _card_style_applied(self):
        return norm_styles(self.sw.state.get('card_style')) if self.sw and not self.demo else {}

    def card_styles_payload(self):
        if not self.sw or self.demo:
            return {'cards': []}
        try:
            return {'cards': self.sw.card_style_list()}
        except Exception as ex:
            raise ApiError(f'读取卡牌风格失败：{ex}')

    def set_card_style(self, styles, keep_voice=None, voice=None, gold=None, face_voice=None):
        """styles：{普通卡 ID: 风格 ID}；keep_voice：其中保留原版语音的卡（不传就保持原设置）；
        gold：要显示暗金框的普通卡 ID 列表（逐张选，不传就保持原设置）；
        face_voice：语音用卡面替换那边的卡（一代卡面 / 卡面互换，不传就保持原设置）。"""
        if not isinstance(styles, dict):
            raise ApiError('styles 必须是对象')
        st = {k: v for k, v in norm_styles(styles).items() if v}
        if keep_voice is None:
            keep_voice = self.cfg.get('card_style_keepvoice') or []
        if not isinstance(keep_voice, list):
            raise ApiError('keepVoice 必须是列表')
        if face_voice is None:
            face_voice = self.cfg.get('card_style_facevoice') or []
        if not isinstance(face_voice, list):
            raise ApiError('faceVoice 必须是列表')
        face_voice = sorted({int(x) for x in face_voice if str(x).isdigit() and int(x) in st})
        keep_voice = sorted({int(x) for x in keep_voice if str(x).isdigit() and int(x) in st})
        if voice is None:
            voice = self.cfg.get('card_style_voice', True) is not False
        if gold is not None:
            if not isinstance(gold, list):
                raise ApiError('goldCards 必须是列表')
            gold = sorted({int(x) for x in gold if str(x).isdigit()})
        with self.lock:
            self.cfg['card_style'] = {str(k): v for k, v in st.items()}
            self.cfg['card_style_keepvoice'] = keep_voice
            self.cfg['card_style_facevoice'] = face_voice
            self.cfg['card_style_voice'] = bool(voice)
            if gold is not None:
                self.cfg['frame_gold_cards'] = gold
            self._save_cfg()
            if self.sw:
                self._live().card_style = st
                self._live().card_style_keepvoice = keep_voice
                self._live().card_style_facevoice = face_voice
                self._live().card_style_voice = bool(voice)
                if gold is not None:
                    self._live().frame_gold_cards = gold
        return self.state()

    def _card_faces(self):
        return norm_faces(self.cfg.get('card_faces'))

    def _card_faces_applied(self):
        return norm_faces(self.sw.state.get('card_faces')) if self.sw and not self.demo else []

    def card_faces_payload(self):
        if not self.sw or self.demo:
            return {'cards': [], 'classes': {}}
        try:
            return self.sw.card_face_list()
        except Exception as ex:
            raise ApiError(f'读取卡牌数据失败：{ex}')

    def set_card_faces(self, pairs):
        """pairs：[{target: 显示成别的卡面的卡, source: 用谁的卡面, voice: 语音也换, foil: 用来源卡的动态异画, name: 名字也换}]。"""
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        faces = norm_faces([(p.get('target'), p.get('source'), p.get('voice', True) is not False, bool(p.get('foil')),
                             bool(p.get('name')))
                            for p in pairs if isinstance(p, dict)])
        with self.lock:
            self.cfg['card_faces'] = faces
            self._save_cfg()
            if self.sw:
                self._live().card_faces = faces
        return self.state()

    def _custom_cards_dir(self):
        return os.path.join(self.data_dir, 'custom_cards')

    def _custom_cards(self):
        return norm_custom_cards(self.cfg.get('custom_cards'))

    def _custom_cards_applied(self):
        return norm_custom_cards(self.sw.state.get('custom_cards')) if self.sw and not self.demo else {}

    def _custom_cards_state(self, data=None):
        cc = self._custom_cards() if data is None else norm_custom_cards(data)
        out = {}
        for cid_s, item in cc.items():
            out[cid_s] = {
                'cid': item['cid'],
                'fit': item['fit'],
                'evoSame': item['evoSame'],
                'normalUrl': f'/img/customcard/{item["normal"]["file"]}',
                'evoUrl': f'/img/customcard/{item["evo"]["file"]}' if item.get('evo') else '',
                'normalSha1': item['normal']['sha1'],
                'evoSha1': item['evo']['sha1'] if item.get('evo') else '',
                'normalSrc': item['normal'].get('src', ''),       # 来自一代卡面数据包的卡号，自己上传的是空
                'evoSrc': (item.get('evo') or {}).get('src', ''),
                'voiceSha1': (item.get('voice') or {}).get('sha1', ''),    # 连一代语音一起换的
            }
        return out

    def _other_states(self, key):
        """别的游戏目录（国服 / 国际服、另一份安装）的替换记录里的 key：那边游戏里正用着的图片不能清。读不了时抛 ApiError。"""
        mine, out = os.path.normcase(getattr(self.sw, 'state_path', '') or ''), []
        for fn in os.listdir(self.data_dir):
            p = os.path.join(self.data_dir, fn)
            if re.fullmatch(r'state_\w+\.json', fn) and os.path.normcase(p) != mine:
                try:
                    with open(p, encoding='utf-8') as fp:
                        st = json.load(fp)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError) as ex:
                    raise ApiError(f'{fn} 读不了（{ex}）') from ex
                if isinstance(st, dict):
                    out.append(st.get(key))
        return out

    def _prune_custom_card_files(self):
        if getattr(self, '_cfg_trouble', ''):
            return                              # 配置没读全：看着没用到的图，可能是原来那份配置里的
        d = self._custom_cards_dir()
        if not os.path.isdir(d):
            return
        try:
            keep = self._profile_image_files('custom_cards')
            others = [norm_custom_cards(x) for x in self._other_states('custom_cards')]
        except ApiError:
            return                                # 不知道配置里用到哪些图，这次不清
        for src in (*others, self._custom_cards(), self._custom_cards_applied(), norm_custom_cards(self.sw.custom_cards) if self._applying() else {}):
            for item in src.values():
                keep.update(custom_card_paths(item))
        for fn in os.listdir(d):
            if fn not in keep:
                try:
                    os.remove(os.path.join(d, fn))
                except OSError:
                    pass

    def _card_name(self, cid):
        cid_s = str(cid)
        sw = self.sw
        if sw:
            try:
                labels, _ = sw._labels()
                if f'CN_{cid_s}' in labels:
                    return str(labels[f'CN_{cid_s}'])
            except Exception:
                errlog.note()
        return cid_s

    def custom_card_file(self, name):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+\.(png|jpg|jpeg|webp|bmp)', str(name or '')):
            return None
        p = os.path.join(self._custom_cards_dir(), name)
        return p if os.path.isfile(p) else None

    def set_custom_cards(self, body):
        """管理自定义卡面：action = set（上传图片）/ set1（从一代卡面数据包选）/ update / remove / clear。
        clear 带 kind：'c1' 只清一代卡面，'own' 只清自己上传图片的，不带就全清。"""
        import base64
        from PIL import Image
        act = str(body.get('action') or 'set')
        if act == 'clear':
            with self.lock:
                kind = body.get('kind')
                left = {k: v for k, v in self._custom_cards().items() if kind and bool(v['normal'].get('src')) != (kind == 'c1')}
                self.cfg['custom_cards'] = left
                self._save_cfg()
                if self.sw:
                    self._live().custom_cards = left
                self._prune_custom_card_files()
            self.log('已清空全部' + ('一代卡面' if kind == 'c1' else '自定义卡面'), 'info')
            return self.state()

        try:
            cid = int(body.get('cid'))
        except (TypeError, ValueError):
            raise ApiError('无效的卡牌 ID')
        cid_s = str(cid)
        cc = self._custom_cards()

        if act == 'remove':
            with self.lock:
                cc.pop(cid_s, None)
                self.cfg['custom_cards'] = cc
                self._save_cfg()
                if self.sw:
                    self._live().custom_cards = cc
                self._prune_custom_card_files()
            self.log(f'已移除自定义卡面：{self._card_name(cid)}', 'info')
            return self.state()

        if act == 'update':
            item = cc.get(cid_s)
            if not item:
                raise ApiError('这张卡还没有自定义图片')
            if body.get('fit') in CUSTOM_FITS:
                item['fit'] = body['fit']
            if 'evoSame' in body:
                item['evoSame'] = bool(body['evoSame'])
            if body.get('clearSlot') == 'evo':
                item['evo'] = None
            if 'voice' in body:
                item['voice'] = self._save_cards1_voice(cid_s, item['normal'].get('src', '')) if body['voice'] else None
            with self.lock:
                self.cfg['custom_cards'] = norm_custom_cards(cc)
                self._save_cfg()
                if self.sw:
                    self._live().custom_cards = self._custom_cards()
                self._prune_custom_card_files()
            return self.state()

        if act == 'set1':
            return self._set_custom_cards1(cid, str(body.get('src') or ''), body.get('slot') == 'evo', body.get('voice', True))

        if act != 'set':
            raise ApiError(f'未知操作：{act}')

        slot = 'evo' if body.get('slot') == 'evo' else 'normal'
        data = str(body.get('data') or '')
        if ',' in data[:128]:
            data = data.split(',', 1)[1]
        try:
            raw = base64.b64decode(data, validate=False)
        except Exception:
            raise ApiError('图片数据损坏，请重新选择')
        if not raw:
            raise ApiError('没有收到图片内容')
        if len(raw) > self.BG_MAX:
            raise ApiError('图片太大了（请换 30 MB 以内的图片）')
        try:
            im = memuse.open_image(raw, 'RGBA', 2048)
            if max(im.size) > 2048:
                im.thumbnail((2048, 2048), Image.LANCZOS)
        except memuse.ImageTooBig as ex:
            raise ApiError(str(ex))
        except Exception:
            raise ApiError('认不出这张图片，请使用 JPG、PNG、WebP 或 BMP 格式')

        pic = self._save_custom_card_image(cid_s, slot, im)
        self._put_custom_card(cid, {slot: pic}, body)
        self.log(f'已设置自定义卡面（{self._card_name(cid)} · {"进化后" if slot == "evo" else "主卡面"}）', 'ok')
        return self.state()

    def _save_custom_card_image(self, cid_s, slot, im, src=''):
        """存成 custom_cards 里的 PNG，返回设置里记的那一项。"""
        import hashlib
        import io
        buf = io.BytesIO()
        im.save(buf, format='PNG', optimize=False, compress_level=4)
        png_bytes = buf.getvalue()
        digest = hashlib.sha1(png_bytes).hexdigest()
        fname = f'{cid_s}_{slot[0]}_{digest[:12]}.png'
        out_dir = self._custom_cards_dir()
        os.makedirs(out_dir, exist_ok=True)
        dst = os.path.join(out_dir, fname)
        if not os.path.isfile(dst):
            tmp = dst + '.tmp'
            with open(tmp, 'wb') as fp:
                fp.write(png_bytes)
            os.replace(tmp, dst)
        return {'file': fname, 'sha1': digest, **({'src': src} if src else {})}

    def _put_custom_card(self, cid, pics, body):
        """把 {'normal' / 'evo': 图片（None = 去掉进化图）} 写进这张卡的设置并保存。"""
        cid_s = str(cid)
        with self.lock:
            cc = self._custom_cards()
            cur = cc.get(cid_s) or {
                'cid': cid,
                'fit': 'cover',
                'evoSame': bool(body.get('evoSame', True)),
                'normal': None,
                'evo': None,
            }
            if body.get('fit') in CUSTOM_FITS:
                cur['fit'] = body['fit']
            if 'evoSame' in body:
                cur['evoSame'] = bool(body['evoSame'])
            cur.update(pics)
            if not cur.get('normal'):
                # 仅先传进化图时也先占位为主图，避免不完整结构
                cur['normal'] = dict(cur['evo'])
            cc[cid_s] = cur
            normed = norm_custom_cards(cc)
            self.cfg['custom_cards'] = normed
            self._save_cfg()
            if self.sw:
                self._live().custom_cards = normed
            self._prune_custom_card_files()

    # ------------------------------------------------------------ 一代卡面数据包（见 cards1.py）：设置和自定义卡面存在一起
    def _set_custom_cards1(self, cid, key, evo_only, voice=True):
        """把一代卡面用到这张卡上。key = 一代卡号 + 0/1。evo_only：只换进化图；
        否则换主图，一代那张有进化图就一起换，没有就让进化后也用主图。voice：语音也换成一代的（只换进化图时不动语音）。"""
        pk = self._cards1_pack()
        if not pk:
            raise ApiError('还没有导入一代卡面数据包')
        if not pk.has(key):
            raise ApiError('数据包里没有这张一代卡面')
        cid_s = str(cid)
        try:
            if evo_only:
                pics = {'evo': self._save_custom_card_image(cid_s, 'evo', pk.texture(key), key)}
            else:
                pics = {'normal': self._save_custom_card_image(cid_s, 'normal', pk.texture(key), key), 'evo': None}
                k1 = key[:9] + '1'
                if key != k1 and pk.has(k1):
                    pics['evo'] = self._save_custom_card_image(cid_s, 'evo', pk.texture(k1), k1)
                pics['voice'] = self._save_cards1_voice(cid_s, key) if voice else None
        except OSError as ex:
            raise ApiError(f'保存图片失败：{ex}')
        except Exception as ex:
            raise ApiError(f'读不出这张一代卡面，数据包可能损坏了：{ex}')
        self._put_custom_card(cid, pics, {} if evo_only else {'evoSame': True})
        self.log(f'已设置一代卡面（{self._card_name(cid)} ← 一代「{pk.items[key[:9]].get("name") or key[:9]}」'
                 f'{"，只换进化后" if evo_only else "，连语音一起换" if pics.get("voice") else ""}）', 'ok')
        return self.state()

    def _save_cards1_voice(self, cid_s, key):
        """从数据包取一代语音，存成 custom_cards 里的小 zip，返回设置里记的那一项；这张一代卡没有语音返回 None。"""
        import hashlib
        pk = self._cards1_pack()
        if not pk or not pk.has(key):
            raise ApiError('数据包里没有这张一代卡，换不了语音')
        lines = pk.voices(key[:9])
        if not lines:
            return None
        data = cardvoice.pack_lines(lines)
        digest = hashlib.sha1(data).hexdigest()
        fname = f'{cid_s}_v_{digest[:12]}.zip'
        out_dir = self._custom_cards_dir()
        os.makedirs(out_dir, exist_ok=True)
        dst = os.path.join(out_dir, fname)
        if not os.path.isfile(dst):
            tmp = dst + f'.tmp{time.time_ns()}'
            with open(tmp, 'wb') as fp:
                fp.write(data)
            os.replace(tmp, dst)
        return {'file': fname, 'sha1': digest, 'src': key}

    def _cards1_pack(self):
        p = self.cfg.get('cards1_pack')
        self._hold_linked('cards1', [p])
        cur = getattr(self, '_c1pack', None)
        if not p or not os.path.isfile(p):
            return None
        if cur is not None and cur.path == p:
            return cur
        try:
            self._c1pack = cards1.CardPack(p)
        except Exception as ex:
            if getattr(self, '_c1bad', None) != p:         # 状态每秒读一次，同一个坏包只报一次
                self._c1bad = p
                self.log(f'一代卡面数据包读不了：{ex}', 'error')
            self._c1pack = None
        return self._c1pack

    def _cards1_state(self):
        pk = self._cards1_pack()
        return {'count': len(pk.items), 'voiced': pk.voiced, 'size': os.path.getsize(pk.path), 'ident': pk.ident} if pk else None

    def cards1_payload(self):
        pk = self._cards1_pack()
        return {'cards': list(pk.items.values()) if pk else [], 'classes': classic.CLASS_ZH, 'ident': pk.ident if pk else ''}

    def cards1_thumb(self, key):
        pk = self._cards1_pack()
        if not pk or not pk.has(key):
            return None
        try:
            return pk.thumb(key)
        except Exception:
            errlog.note('一代卡面小图')
            return None

    def import_cards1(self):
        """导入一代卡面数据包（.svcards）：复制到工具的数据目录（原文件可以删掉）。"""
        if os.name != 'nt':
            raise ApiError('手机版暂时不能导入一代卡面数据包，请在电脑版里使用')
        path = self._pick_pack('一代卡面数据包', '*' + cards1.EXT)
        if not path:
            return self.state()
        try:
            cards1.CardPack(path).close()
        except Exception as ex:
            raise ApiError(f'这不是一代卡面数据包，或文件已损坏：{ex}')
        return self._start_task('import', '导入数据包', lambda: self._import_cards1_file(path))

    def _import_cards1_file(self, path):
        dst_dir = os.path.join(self.data_dir, 'cards1')
        os.makedirs(dst_dir, exist_ok=True)
        dst = path
        if os.path.normcase(os.path.dirname(os.path.abspath(path))) != os.path.normcase(os.path.abspath(dst_dir)):
            # 存成新文件名再切换：旧包多半还开着，Windows 上覆盖会报拒绝访问
            dst = self._copy_pack(path, os.path.join(dst_dir, f'cards1-{time.time_ns() // 10 ** 6}{cards1.EXT}'),
                                  '一代卡面数据包')
        try:
            pk = cards1.CardPack(dst)
        except Exception as ex:
            if dst != path:
                try:
                    os.remove(dst)
                except OSError:
                    pass  # 删不掉只是多占空间
            raise ApiError(f'这不是一代卡面数据包，或文件已损坏：{ex}')
        with self.lock:
            cur, old = self.cfg.get('cards1_pack') or '', getattr(self, '_c1pack', None)
            self.cfg['cards1_pack'] = dst
            self._c1pack = pk
            self._save_cfg()
        if old is not None and old is not pk:
            old.close()
        if (cur and os.path.normcase(cur) != os.path.normcase(dst)
                and os.path.normcase(os.path.dirname(cur)) == os.path.normcase(dst_dir)):
            try:
                os.remove(cur)
            except OSError:
                pass  # 旧包删不掉只是多占空间
        msg = f'已导入一代卡面数据包：{len(pk.items)} 张卡'
        self.log(msg, 'ok')
        return msg, {}

    # ------------------------------------------------------------ 战场背景
    def _stages_dir(self):
        return os.path.join(self.data_dir, 'stages')

    def _stages(self):
        return stagemod.norm_stages(self.cfg.get('stages'))

    def _stages_applied(self):
        return stagemod.norm_stages(self.sw.state.get('stages')) if self.sw and not self.demo else {}

    def _stages_state(self, data=None):
        st = self._stages() if data is None else stagemod.norm_stages(data)
        return {k: dict(v, url=f'/img/stagesrc/{v["file"]}') for k, v in st.items()}

    def _prune_stage_files(self):
        if getattr(self, '_cfg_trouble', ''):
            return                              # 配置没读全：看着没用到的图，可能是原来那份配置里的
        d = self._stages_dir()
        if not os.path.isdir(d):
            return
        busy = stagemod.norm_stages(self.sw.stages) if self._applying() else {}         # 正在替换：开始时的图还要用
        keep = {v['file'] for src in (self._stages(), self._stages_applied(), busy) for v in src.values()}
        try:
            keep |= self._profile_image_files('stages')
            keep |= {v['file'] for x in self._other_states('stages') for v in stagemod.norm_stages(x).values()}
        except ApiError:
            return                                # 不知道配置里用到哪些图，这次不清
        for fn in os.listdir(d):
            if fn not in keep:
                try:
                    os.remove(os.path.join(d, fn))
                except OSError:
                    pass

    def stage_file(self, name):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+\.png', str(name or '')):
            return None
        p = os.path.join(self._stages_dir(), name)
        return p if os.path.isfile(p) else None

    def stage_list(self):
        """游戏里的对战场地：[{id, downloaded}]（封面图走 /img/stage/<id>，原背景走 /img/field/<id>）。"""
        if not self.sw or self.demo:
            return {'stages': []}
        rows = self.sw._rows()
        out = []
        for sid in stagemod.stage_ids(rows):
            ok = all(f.format(sid) in rows and self.sw._file_ok(rows[f.format(sid)]) for f in stagemod.SCENES)
            out.append({'id': sid, 'downloaded': ok})
        return {'stages': out, 'aspect': SkinSwapper.STAGE_ASPECT}

    # ------------------------------------------------------------ 场景互换（2026-12-12，stage.apply_swaps）
    def _stage_swaps(self):
        return stagemod.norm_stage_swaps(self.cfg.get('stage_swaps'))

    def _stage_swaps_want(self):
        """替换时真正会写进去的（来源场景没下载的不算，免得一直显示有改动）。"""
        if not self.sw or self.demo:
            return self._stage_swaps()
        return self.sw.stage_swaps_effective()

    def _stage_swaps_applied(self):
        return stagemod.norm_stage_swaps(self.sw.state.get('stage_swaps')) if self.sw and not self.demo else {}

    def _scene_label(self, sc):
        nm = stagemod.FIELD_NAMES.get(int(sc))
        return f'{sc} 号场景' + (f'（{nm}）' if nm else '')

    def _field_info(self):
        """原版场地表 {场地: (场景, BGM)}，按资源索引缓存（主数据读一次要零点几秒）。"""
        rows = self.sw._rows()
        mrow = rows.get(MASTER_NAME)
        key = (mrow or {}).get('h')
        c = getattr(self, '_field_cache', None)
        if c and c[0] == key:
            return c[1]
        info = {}
        if mrow:
            data = self.sw._read_orig(mrow)
            if data:
                from .master import MasterMemory
                info = stagemod.field_rows(MasterMemory(data))
        self._field_cache = (key, info)
        return info

    def stage_swap_list(self):
        """场景互换页：能换的场地（主数据里有、有封面图的）和能选的来源场景（已下载），每个场景配过的 BGM。"""
        if not self.sw or self.demo:
            return {'fields': [], 'scenes': []}
        rows = self.sw._rows()
        fields = self._field_info()
        covers = set(stagemod.stage_ids(rows))
        ok = self.sw.scenes_downloaded(rows)
        bgms = stagemod.scene_bgms(fields)
        own = {fid: v for fid, v in fields.items() if fid in covers}

        def bgm_label(b):
            f = next((fid for fid, (sc, bb) in sorted(fields.items()) if bb == b and fid == sc), None)
            if f is None:
                return b
            nm = stagemod.FIELD_NAMES.get(f)
            return f'{f} 号场地原曲' + (f'（{nm}）' if nm else '')
        return {
            'fields': [{'id': fid, 'scene': sc, 'bgm': b, 'bgmLabel': bgm_label(b),
                        'name': stagemod.FIELD_NAMES.get(fid, '')} for fid, (sc, b) in sorted(own.items())],
            'scenes': [{'id': sc, 'name': stagemod.FIELD_NAMES.get(sc, ''), 'downloaded': sc in ok,
                        'cover': sc in covers,
                        'bgms': [{'id': b, 'label': bgm_label(b)} for b in bgms.get(sc, [])]}
                       for sc in sorted(set(bgms) | (ok & covers))],
        }

    def set_stage_swap(self, body):
        """场景互换：action = set（target, scene, bgm）/ remove（target）/ clear。"""
        act = str(body.get('action') or 'set')
        ss = self._stage_swaps()
        if act == 'clear':
            ss = {}
        else:
            try:
                t = int(body.get('target'))
            except (TypeError, ValueError):
                raise ApiError('无效的场地编号')
            if act == 'remove':
                ss.pop(str(t), None)
            elif act == 'set':
                try:
                    sc = int(body.get('scene'))
                except (TypeError, ValueError):
                    raise ApiError('无效的场景编号')
                bgm = str(body.get('bgm') or '')
                fields = self._field_info() if self.sw and not self.demo else {}
                if fields and t not in fields:
                    raise ApiError(f'游戏里没有 {t} 号场地')
                if fields and bgm and bgm not in {b for _s, b in fields.values()}:
                    raise ApiError('没有这首 BGM')
                if fields and sc == fields[t][0] and (not bgm or bgm == fields[t][1]):
                    ss.pop(str(t), None)            # 换回自己的场景、BGM 也没变：等于取消
                else:
                    ss[str(t)] = {'scene': sc, 'bgm': bgm}
            else:
                raise ApiError(f'未知操作：{act}')
        with self.lock:
            self.cfg['stage_swaps'] = stagemod.norm_stage_swaps(ss)
            self._save_cfg()
            if self.sw:
                self._live().stage_swaps = self._stage_swaps()
        if act == 'clear':
            self.log('已清空全部场景互换', 'info')
        elif act == 'remove' or str(t) not in self.cfg['stage_swaps']:
            self.log(f'已取消 {t} 号场地的场景互换（替换后恢复原样）', 'info')
        else:
            self.log(f'{t} 号场地对战时换成 {self._scene_label(sc)}，点「一键替换」生效', 'ok')
        return self.state()

    def set_stages(self, body):
        """战场背景：action = set（选图片，可带构图）/ update（只改构图）/ remove / clear。"""
        import base64
        import hashlib
        import io
        from PIL import Image
        act = str(body.get('action') or 'set')
        if act == 'clear':
            with self.lock:
                self.cfg['stages'] = {}
                self._save_cfg()
                if self.sw:
                    self._live().stages = {}
                self._prune_stage_files()
            self.log('已清空全部战场背景', 'info')
            return self.state()
        try:
            sid = int(body.get('sid'))
        except (TypeError, ValueError):
            raise ApiError('无效的场地编号')
        k = str(sid)
        st = self._stages()
        recipe = stagemod.norm_recipe(dict(st.get(k) or {}, **(body.get('recipe') or {})))
        if act == 'remove':
            st.pop(k, None)
        elif act == 'update':
            if k not in st:
                raise ApiError('这个场地还没有选图片')
            st[k].update(recipe)
        elif act == 'set':
            data = str(body.get('data') or '')
            if ',' in data[:128]:
                data = data.split(',', 1)[1]
            try:
                raw = base64.b64decode(data, validate=False)
            except Exception:
                raise ApiError('图片数据损坏，请重新选择')
            if not raw:
                raise ApiError('没有收到图片内容')
            if len(raw) > self.BG_MAX:
                raise ApiError('图片太大了（请换 30 MB 以内的图片）')
            try:
                im = memuse.open_image(raw, 'RGBA', 8192)
                if im.getextrema()[3][0] == 255:
                    im = im.convert('RGB')           # 不带透明的按普通图存；带透明的留着，「中间一块」要用
                if max(im.size) > 8192:
                    im.thumbnail((8192, 8192), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format='PNG', compress_level=4)
                png = buf.getvalue()
            except memuse.ImageTooBig as ex:
                raise ApiError(str(ex))
            except Exception:
                raise ApiError('认不出这张图片，请使用 JPG、PNG、WebP 或 BMP 格式')
            digest = hashlib.sha1(png).hexdigest()
            fname = f'{k}_{digest[:12]}.png'
            os.makedirs(self._stages_dir(), exist_ok=True)
            dst = os.path.join(self._stages_dir(), fname)
            if not os.path.isfile(dst):
                with open(dst + '.tmp', 'wb') as fp:
                    fp.write(png)
                os.replace(dst + '.tmp', dst)
            st[k] = dict({'sid': sid, 'file': fname, 'sha1': digest}, **recipe)
        else:
            raise ApiError(f'未知操作：{act}')
        with self.lock:
            self.cfg['stages'] = stagemod.norm_stages(st)
            self._save_cfg()
            if self.sw:
                self._live().stages = self._stages()
            self._prune_stage_files()
        if act == 'set':
            self.log(f'已给 {sid} 号场地选了战场背景图片，点「一键替换」生效', 'ok')
        elif act == 'remove':
            self.log(f'已取消 {sid} 号场地的战场背景（替换后恢复原样）', 'info')
        return self.state()

    def _extra_wanted(self):
        """不算「替换方案」、但也要写进游戏的设置：记牌器、登录界面、伙伴显示。只设了这些时「一键替换」不能当成空方案去还原
        （2026-12-19：以前漏了登录界面，只换登录画面的人点了一直不生效）。"""
        sw = self.sw
        if not sw:
            return False
        return bool(sw.tracker_wanted() or sw.pet_code() or (titlescreen.norm_cfg(self.cfg.get('title_screen'))['mode'] != 'off'
                                            and not self.is_phone() and not sw.is_intl()))

    def _has_cards(self):
        return bool(self.cfg.get('card_art') or self.cfg.get('card_style') or self.cfg.get('card_faces')
                    or self.cfg.get('frame_gold_cards') or self.cfg.get('card_setfx') or self.cfg.get('foil_scenes')
                    or self.cfg.get('names') or self.cfg.get('custom_cards') or self.cfg.get('stage_swaps'))

    # ------------------------------------------------------------ 一代（怀旧服）主战者
    def _classic_paths(self):
        out, seen = [], set()
        for p in [self.cfg.get('classic_pack')] + list(self.cfg.get('classic_patches') or []):
            if not p or not os.path.isfile(p):
                continue
            np = os.path.normcase(os.path.abspath(p))
            if np not in seen:
                seen.add(np)
                out.append(p)
        return out

    def _classic_pack(self):
        paths = self._classic_paths()
        self._hold_linked('classic', paths)
        cur = getattr(self, '_cpack', None)
        if not paths:
            return None
        if cur is not None and getattr(cur, 'paths', [cur.path]) == paths:
            return cur
        try:
            self._cpack = classic.Pack(paths)
        except Exception as ex:
            if getattr(self, '_cbad', None) != paths:          # 状态每秒读一次，同一个坏包只报一次
                self._cbad = paths
                self.log(f'一代主战者数据包读不了：{ex}', 'error')
            self._cpack = None
        return self._cpack

    def _broken_packs(self):
        """方案里选了一代的内容、数据包却读不了：返回说明。照常替换的话会当成没选，把游戏里已经换好的还原掉。"""
        s1 = self.cfg.get('sleeve1_pack')
        for used, name, files, pack in (
                (CLASSIC_ENABLED and self.cfg.get('classic'), '一代主战者', self._classic_paths(), self._classic_pack),
                (any(str(x[1]).startswith(sleeve1.PREFIX) for x in self.cfg.get('sleeves') or []), '一代卡背',
                 [s1] if s1 and os.path.isfile(s1) else [], self._sleeve1_pack)):
            if used and files and not pack():
                return (f'{name}数据包读不了，这次没有替换，游戏里已经换好的{name}没有动。请关掉可能占用它的程序再试，或者重新导入数据包；'
                        f'不想用了就删掉这个文件：{"、".join(files)}')
        return ''

    def _classic_plan(self):
        if not CLASSIC_ENABLED:
            return []                    # 入口隐藏期间：已存的一代主战者方案不生效，下次替换会把它们还原
        pk = self._classic_pack()
        out, seen = [], set()
        for x in self.cfg.get('classic') or []:
            a, c = str(x[0]), str(x[1])
            if a in seen or not pk or c not in pk.leaders or c in classic.EXCLUDED_IDS:
                continue
            seen.add(a)
            out.append([a, c])
        return out

    def _classic_noframe(self):
        """选了「不要边框」的目标皮肤（每一组单独选，2026-12-04）。以前只有全局开关：关过的话，当时方案里的各组都算不要。"""
        if 'classic_noframe' in self.cfg:
            return [str(x) for x in self.cfg.get('classic_noframe') or []]
        if self.cfg.get('classic_frames', True) is False:
            return [a for a, _c in self._classic_plan()]
        return []

    def _classic_addframe(self):
        """自己没有专属边框、选了「带边框」的目标皮肤（每一组单独选，默认不带，2026-12-24）。"""
        return [str(x) for x in self.cfg.get('classic_addframe') or []]

    def _classic_adjust(self):
        """一代主战者位置调整 {一代 ID: {'class'/'vs': {'x','y','s'}}}，只含调过的（2026-12-08 加了「位置调整」分页）。"""
        out = {}
        for cid, one in (self.cfg.get('classic_adjust') or {}).items():
            if not isinstance(one, dict):
                continue
            v = {k: classic.norm_adjust(one.get(k)) for k in ('class', 'vs')}
            v = {k: x for k, x in v.items() if x}
            if v:
                out[str(cid)] = v
        return out

    def set_classic_adjust(self, cid, adj):
        """保存一位一代主战者的位置调整（adj = {'class': {...}, 'vs': {...}}，缺的一项或默认值 = 不调整）。点「替换」生效。"""
        pk = self._classic_pack()
        cid = str(cid or '')
        if not pk or cid not in pk.leaders:
            raise ApiError('没有这位一代主战者')
        if not isinstance(adj, dict):
            raise ApiError('调整值格式不对')
        v = {k: classic.norm_adjust(adj.get(k)) for k in ('class', 'vs')}
        v = {k: x for k, x in v.items() if x}
        with self.lock:
            cur = self._classic_adjust()
            if v:
                cur[cid] = v
            else:
                cur.pop(cid, None)
            if cur:
                self.cfg['classic_adjust'] = cur
            else:
                self.cfg.pop('classic_adjust', None)       # 全部恢复默认就不留这一项（配置方案「当前」比较才对得上旧方案）
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    _PREVIEW_SEM = threading.BoundedSemaphore(2)      # 拖滑块时请求一个接一个，每张要解一张高清立绘：同时最多算两张

    def classic_preview(self, cid, kind, adj):
        """位置调整预览图（JPEG 字节），adj 为 None = 自动摆放。没有立绘返回 None。"""
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L or kind not in ('class', 'vs'):
            return None
        with self._PREVIEW_SEM:
            return classic.preview_image(L, pk, kind, adj)

    def classic_adjust_geom(self, cid):
        """位置调整预览图的几何信息（只读，2026-12-14 拖动/缩放用）：各预览图的像素大小、一个头高多少像素、头部中心位置。
        {'class': {...}, 'vs': {...}, 'vslow': {...}}，格式见 classic.preview_geom；没有全身立绘的项为 None。"""
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L:
            raise ApiError('没有这位一代主战者', 404)
        has_base = 'base' in (L.get('files') or {})
        out = {}
        for kind in ('class', 'vs'):
            try:
                out[kind] = classic.preview_geom(L, pk, kind) if has_base else None
            except Exception:
                out[kind] = None
        try:
            out['vslow'] = classic.vslow_geom(L, pk) if has_base else None
        except Exception:
            out['vslow'] = None
        return out

    def classic_preview_low(self, cid, adj, size=None, fmt='JPEG'):
        """低画质对战开场静态图的预览（只读，和替换时 classic.image_for 生成的同一张）。没有立绘返回 None。"""
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L:
            return None
        with self._PREVIEW_SEM:
            return classic.vslow_preview(L, pk, adj, size, fmt)

    def _swap_evo1(self):
        """二代换皮里打开了「一代进化动画」（进化卡牌放左上角）的目标皮肤，默认关闭（2026-12-05）。"""
        return [str(x) for x in self.cfg.get('swap_evo1') or []]

    def set_swap_evo(self, target, on):
        """二代换皮的某一组要不要用一代进化动画。改完点「一键替换」生效。"""
        a = str(target or '')
        if not a.isdigit():
            raise ApiError('皮肤编号不对')
        with self.lock:
            cur = [x for x in self._swap_evo1() if x != a]
            if on:
                cur.append(a)
            self.cfg['swap_evo1'] = sorted(cur)
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    def _classic_evo1(self):
        """打开了「一代进化动画」（进化卡牌放左上角）的目标皮肤；默认关闭，其余照二代原样（2026-12-05）。"""
        return [str(x) for x in self.cfg.get('classic_evo1') or []]

    def _classic_applied(self):
        if not self.sw or self.demo:
            return []
        return [[str(a), str(c)] for a, c in self.sw.state.get('classic') or []]

    def _sync_classic(self, sw, force=False):
        if sw is None or (sw is self.sw and self._applying() and not force):
            return
        sw.classic_pack = self._classic_pack()
        sw.classic = self._classic_plan()
        sw.classic_frames = True                 # 全局开关不用了，改成每一组单独选（classic_noframe）
        sw.classic_noframe = set(self._classic_noframe())
        sw.classic_addframe = set(self._classic_addframe())
        sw.classic_adjust = self._classic_adjust()
        sw.classic_evo1 = set(self._classic_evo1())
        sw.swap_evo1 = set(self._swap_evo1())
        sw.sleeve1 = self._sleeve1_pack()
        sw.sleeve_fx = self._sleeve_fx()

    # ------------------------------------------------------------ 一代卡背数据包（卡背选项卡里当来源用）
    def _sleeve1_pack(self):
        p = self.cfg.get('sleeve1_pack')
        self._hold_linked('sleeve1', [p])
        cur = getattr(self, '_s1pack', None)
        if not p or not os.path.isfile(p):
            return None
        if cur is not None and cur.path == p:
            return cur
        try:
            self._s1pack = sleeve1.SleevePack(p)
        except Exception as ex:
            if getattr(self, '_s1bad', None) != p:
                self._s1bad = p
                self.log(f'一代卡背数据包读不了：{ex}', 'error')
            self._s1pack = None
        return self._s1pack

    def _sleeve_fx(self):
        """一代动态卡背的特效亮度 {'c1_编号': 百分数}，只含不是 100 的。"""
        got = self.cfg.get('sleeve_fx')
        lv = {str(k): sleeve1.norm_level(v) for k, v in (got if isinstance(got, dict) else {}).items() if sleeve1.is_classic(k)}
        return {k: v for k, v in lv.items() if v != 100}

    def _sleeve_fx_want(self):
        """方案里每个目标卡背的特效亮度 {目标: 百分数}（只含不是 100 的）。"""
        return self.sw.sleeve_fx_effective(self._engine_swaps()) if self.sw and not self.demo else {}

    def _sleeves_state(self):
        """给界面的卡背方案；fx = 特效亮度，「有没有改动」连它一起比。"""
        want, done = self._sleeve_fx_want(), self.sw.applied_sleeve_fx() if self.sw and not self.demo else {}
        return {'sleeves': [{'target': a, 'source': b, 'fx': want.get(a, 100)} for a, b in self._sleeve_pairs()],
                'sleevesApplied': [{'target': a, 'source': b, 'fx': done.get(a, 100)} for a, b in self._sleeve_applied()],
                'sleeveFx': self._sleeve_fx(), 'sleeve1': self._sleeve1_state()}

    def _anim_sleeve(self, sid):
        """(数据包, 动态参数)；不是一代动态卡背就报错。"""
        pk = self._sleeve1_pack()
        fx = pk.fx(sid) if pk and sleeve1.is_classic(sid) else None
        if not fx:
            raise ApiError('这不是一代动态卡背', 404)
        return pk, fx

    def sleeve_fx_payload(self, sid):
        """特效亮度的动态预览要用的参数，贴图走 sleeve_fx_texture。"""
        pk, fx = self._anim_sleeve(sid)
        return {'id': sid, 'ver': pk.ident, 'max': sleeve1.LEVEL_MAX, 'layers': sleeve1.fx_view(fx, pk.meta.get('fx_tex') or {})}

    def sleeve_fx_texture(self, sid, name):
        """预览贴图的原始数据：main 主图 / mask 遮罩 / 这张卡背用到的特效贴图名。"""
        pk, fx = self._anim_sleeve(sid)
        if name not in ('main', 'mask') and name not in sleeve1.fx_textures(fx):
            raise ApiError('没有这张贴图', 404)
        return sleeve1.raw_texture(pk.image(sid) if name == 'main' else pk.mask(sid) if name == 'mask' else pk.fx_texture(name)[0])

    def set_sleeve_fx(self, sid, level):
        """保存一张一代动态卡背的特效亮度（百分数）。点「替换」生效。"""
        self._anim_sleeve(sid)
        with self.lock:
            cur = {**self._sleeve_fx(), str(sid): sleeve1.norm_level(level)}
            cur = {k: v for k, v in cur.items() if v != 100}
            if cur:
                self.cfg['sleeve_fx'] = cur
            else:
                self.cfg.pop('sleeve_fx', None)
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    def _sleeve1_state(self):
        pk = self._sleeve1_pack()
        return {'count': len(pk.items), 'size': os.path.getsize(pk.path), 'made': pk.meta.get('made', '')} if pk else None

    def _activate_sleeve1(self, dst, cur=''):
        try:
            pk = sleeve1.SleevePack(dst)
            n = len(pk.items)
            pk.close()
        except Exception as ex:
            raise ApiError(f'这不是一代卡背数据包，或文件已损坏：{ex}')
        dst_dir = os.path.join(self.data_dir, 'sleeve1')
        with self.lock:
            self.cfg['sleeve1_pack'] = dst
            self._save_cfg()
            old = getattr(self, '_s1pack', None)
            self._s1pack = None
            self.sleeve_names = None
        if old is not None and old.path != dst:
            old.close()
        self._sync_classic(self.sw)
        if cur and os.path.normcase(cur) != os.path.normcase(dst) and os.path.normcase(os.path.dirname(cur)) == os.path.normcase(dst_dir):
            try:
                os.remove(cur)
            except OSError:
                pass
        msg = f'已导入一代卡背数据包：{n} 个卡背'
        self.log(msg, 'ok')
        return msg, {}

    def _pick_pack(self, label, pattern):
        """弹系统的文件选择框选一个数据包，取消了返回空。"""
        result = {}

        def dlg():
            try:
                from .winpick import pick_file
                result['path'] = pick_file(f'选择{label}', ((label, pattern), ('所有文件', '*.*')))
            except Exception as ex:
                result['error'] = str(ex)
        t = threading.Thread(target=dlg, daemon=True)
        t.start()
        t.join()
        if result.get('error'):
            raise ApiError('无法打开文件选择框：' + result['error'], 500)
        path = result.get('path')
        return os.path.normpath(str(path).strip().strip('"')) if path else ''

    def import_sleeve1(self, path=None):
        """导入一代卡背数据包（.svsleeve）：复制到工具的数据目录（原文件可以删掉）。"""
        if not path:
            if os.name != 'nt':
                raise ApiError('手机版暂时不能导入一代卡背数据包，请在电脑版里使用')
            path = self._pick_pack('一代卡背数据包', '*.svsleeve')
            if not path:
                return self.state()
        path = os.path.normpath(str(path).strip().strip('"'))
        try:
            pk = sleeve1.SleevePack(path)
            pk.close()
        except Exception as ex:
            raise ApiError(f'这不是一代卡背数据包，或文件已损坏：{ex}')
        dst_dir = os.path.join(self.data_dir, 'sleeve1')
        cur = self.cfg.get('sleeve1_pack') or ''

        def fn():
            os.makedirs(dst_dir, exist_ok=True)
            dst = path
            if os.path.normcase(os.path.dirname(os.path.abspath(path))) != os.path.normcase(os.path.abspath(dst_dir)):
                # 每次存成新文件名再切换：旧包这时多半还被打开着（界面在刷新缩略图），Windows 上覆盖会报拒绝访问
                stamp = time.strftime('%Y%m%d-%H%M%S')
                dst = os.path.join(dst_dir, f'sleeve1-{stamp}.svsleeve')
                dst = self._copy_pack(path, dst, '一代卡背数据包')
            return self._activate_sleeve1(dst, cur)
        return self._start_task('import', '导入数据包', fn)

    def _classic_name(self, cid):
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        return classic.leader_name(L) if L else str(cid)

    def _classic_state(self):
        pk = self._classic_pack()
        nf = set(self._classic_noframe())
        nf_done = set(self.sw.applied_noframe()) if self.sw and not self.demo else set()
        # 自己没有专属边框的：要另外选才带。用已经读好的皮肤列表，别在这里读资源索引（游戏开着时不能读）
        plain = {s['id'] for s in self.skins if s.get('skinType') in (0, 3)} if self.sw and not self.demo else set()
        add = set(self._classic_addframe())
        add_done = set(self.sw.applied_addframe()) if self.sw and not self.demo else set()
        e1 = set(self._classic_evo1())
        e1_done = self.sw.applied_evo1() if self.sw and not self.demo else None
        e1_done = {str(x) for x in e1_done} if e1_done is not None else None
        intl = bool(self.sw and not self.demo and self.sw.is_intl())
        has_main = bool(self.cfg.get('classic_pack') and os.path.isfile(self.cfg['classic_pack']))
        patches = []
        if pk:
            patch_set = {os.path.normcase(os.path.abspath(p)) for p in (self.cfg.get('classic_patches') or [])}
            names_map = dict(self.cfg.get('classic_patch_names') or {})
            for lp, _zf, lm, _lk in getattr(pk, '_layers', []):
                if _is_classic_patch(lm, len(lm.get('leaders') or [])) or os.path.normcase(os.path.abspath(lp)) in patch_set:
                    patches.append({'path': lp,
                                    'name': lm.get('name') or names_map.get(lp) or os.path.basename(lp),
                                    'patchId': lm.get('patch_id', ''),
                                    'made': lm.get('made', ''),
                                    'size': os.path.getsize(lp) if os.path.isfile(lp) else 0,
                                    'upscaled': str(lm.get('upscaled') or '')})
        return {'pack': {'count': len(pk.leaders), 'made': pk.meta.get('made', ''),
                         'size': sum(os.path.getsize(p) for p in getattr(pk, 'paths', [pk.path]) if os.path.isfile(p)),
                         'texts': bool(pk.meta.get('texts')), 'upscaled': str(pk.meta.get('upscaled') or ''),
                         'hasMain': has_main, 'patches': patches} if pk else None,
                'plan': [{'target': a, 'source': c, 'frame': a in add if a in plain else a not in nf, 'evo1': a in e1} for a, c in self._classic_plan()],
                'applied': [{'target': a, 'source': c, 'frame': a in add_done if a in plain else a not in nf_done,
                             'evo1': bool(e1_done is not None and a in e1_done)} for a, c in self._classic_applied()],
                'evoSupported': not intl,
                'adjust': self._classic_adjust(),
                'adjustApplied': self.sw.applied_adjust() if self.sw and not self.demo else {},
                'importing': bool(self.task and self.task.get('kind') == 'import')}

    def classic_payload(self):
        pk = self._classic_pack()
        if not pk:
            return {'leaders': [], 'targets': [], 'addTargets': []}
        leaders = []
        for L in pk.meta.get('leaders', []):
            if str(L['id']) in classic.EXCLUDED_IDS:
                continue
            leaders.append({'id': str(L['id']), 'name': classic.leader_name(L), 'nameJp': (L.get('name') or {}).get('jpn', ''),
                            'cls': L.get('clan', 0), 'clsName': classic.CLASS_ZH.get(L.get('clan', 0), '其他'),
                            'voices': len(L.get('voices') or {}), 'texts': len(L.get('text') or {}),
                            'imgs': sorted(k for k in ('head', 'thumb', 'profile', 'base') if k in L.get('files', {}))})
        # 全部已下载的皮肤都能放；特殊皮肤（豪华进化/专属边框/模型自带进化演出）会借普通皮肤的模型当底子
        targets = [s['id'] for s in self.skins if s.get('downloaded')]
        special = [s['id'] for s in self.skins if s.get('downloaded')
                   and not (s.get('skinType') in (0, 3) and not s.get('hasEvolve'))]
        # 一代边框：有专属边框的一代主战者（其余用一代通用边框），能直接挂边框的二代皮肤（独占专属边框的豪华皮肤）
        try:
            frame_targets = sorted(self.sw.classic_frame_targets()) if self.sw and not self.demo else []
            add_targets = sorted(self.sw.classic_add_targets()) if frame_targets else []
        except Exception:
            errlog.note()
            frame_targets, add_targets = [], []
        for x in leaders:
            fk = classic.frame_key(x['id'])
            x['frame'] = 'own' if fk == x['id'] else ('group' if fk in ('uma', 'sn') else 'default')
        return {'leaders': leaders, 'targets': targets, 'special': special, 'frameTargets': frame_targets,
                'addTargets': add_targets,        # 自己没有专属边框、能另外加一套一代边框的皮肤
                'framesOn': self.cfg.get('classic_frames', True) is not False}

    def classic_image(self, cid, key):
        pk = self._classic_pack()
        L = pk.leaders.get(str(cid)) if pk else None
        if not L or key not in ('head', 'thumb', 'profile', 'base', 'win', 'lose', 'log') or key not in L.get('files', {}):
            return None
        return pk.read(L['files'][key])

    def _set_env_problem(self, level, text):
        """界面顶部的提示。已经有别的（配置文件坏了）就接在后面，级别取高的。"""
        old = self.env_problem
        if old:
            level, text = 'danger' if 'danger' in (level, old['level']) else level, old['text'].rstrip('。') + '。' + text
        self.env_problem = {'level': level, 'text': text}

    def _check_env(self):
        """启动自检：原生组件能不能用、临时目录和数据目录所在的盘还剩多少空间。结果显示在界面顶部。"""
        import tempfile
        try:
            bad = check_components(full=True)
        except Exception as ex:
            bad = [repr(ex)]
        tmp = tempfile.gettempdir()
        ft, fd = _free_gb(tmp), _free_gb(self.data_dir)
        low = [(d, f) for d, f in ((tmp, ft), (self.data_dir, fd)) if f is not None and f < LOW_SPACE_GB]
        if bad:
            if ft is not None and ft >= LOW_SPACE_GB * 2:
                why = (f'工具每次启动都要先把组件解压到临时目录（{tmp}），这次没解压完整'
                       f'（{_drive_of(tmp)}现在剩 {ft:.1f} GB，可能是启动时空间不够，或被杀毒软件拦截）。'
                       '请完全关闭工具再重新打开；还不行就把工具加进杀毒软件的信任列表。')
            else:
                free = f'（现在只剩 {ft:.1f} GB）' if ft is not None else ''
                why = (f'多半是{_drive_of(tmp)}空间不足{free}：工具每次启动都要先把组件解压到临时目录（{tmp}），'
                       '空间不够就解压不全。请清理出至少 5 GB 空间，然后完全关闭工具再重新打开（只腾空间不重启没用）。')
            text = f'工具有组件没加载成功（{"；".join(bad)[:240]}）。{why}在这之前替换会大量失败。'
            self._set_env_problem('danger', text)
            self.log(text, 'error')
        elif low:
            d, f = min(low, key=lambda x: x[1])
            text = (f'{_drive_of(d)}只剩 {f:.1f} GB 空间。工具的临时文件、替换缓存和导入的数据包都放在这里，空间不够会导致替换失败。'
                    '建议清理出至少 5 GB；导入一代数据包时如果放不下，工具会直接使用原位置的文件，不再复制。')
            if fd is not None and fd < LOW_SPACE_GB and os.path.normcase(self.data_dir) != os.path.normcase(
                    os.path.join(app_dir(), 'data')):
                text += (f'工具的数据目录（{self.data_dir}）也在这个盘：可以先点「全部还原」，再在工具 exe 旁边新建一个叫 '
                         'data 的文件夹，重新打开工具后设置、备份和缓存就都放到 exe 所在的盘了（便携模式）。')
            self._set_env_problem('warn', text)
            self.log(text, 'warn')

    LINK_MIN = 256 << 20          # 小的补充包照旧复制：经常重新制作、原地覆盖，连着用会跟着变

    def _link_pack(self, path, dst):
        """数据包和数据目录在同一个盘时用硬链接：两边是同一份内容，不多占空间，也不用等复制；原文件删掉、改名都不影响工具。
        原文件被别的包原地覆盖时这边会跟着变：工具开着时不让覆盖（_hold_linked），关着时被换掉的，下次打开按新内容读。
        放不了（不同的盘、FAT、网盘占位文件、只读文件）返回 False，照旧复制。"""
        try:
            st = os.stat(path)
            # 0x1 只读；0x400 重解析点、0x1000 脱机、0x40000/0x400000 用到才下载：都是网盘占位文件
            if os.name != 'nt' or st.st_size < self.LINK_MIN or getattr(st, 'st_file_attributes', 0) & 0x441401:
                return False
            os.link(path, dst)
            return True
        except OSError:
            return False

    _held, _held_lock = None, threading.Lock()

    def _hold_linked(self, kind, paths):
        """正在用的数据包和用户手里的原文件是同一份（_link_pack）时占住它：允许读、删除、改名，不允许写。
        不然工具开着时拿新的包覆盖同名旧文件，读到一半内容就变了；占住以后系统会提示文件正在使用。"""
        if os.name != 'nt':
            return
        paths = [p for p in paths if p]
        with self._held_lock:
            if self._held is None:
                self._held = {}
            old = self._held.get(kind, ([], []))
            if old[0] == paths:
                return
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL('kernel32')
            k.CreateFileW.restype, k.CloseHandle.argtypes = wintypes.HANDLE, [wintypes.HANDLE]
            k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            for h in old[1]:
                k.CloseHandle(h)
            hs = []
            for p in paths:
                try:
                    if os.stat(p).st_nlink > 1:
                        h = k.CreateFileW(p, 0x80000000, 0x1 | 0x4, None, 3, 0, None)       # 读；允许别人读、删除
                        if h and h != wintypes.HANDLE(-1).value:
                            hs.append(h)
                except OSError:
                    continue
            self._held[kind] = (paths, hs)

    def _copy_pack(self, path, dst, label):
        """导入数据包：放进工具的数据目录（能连就连，见 _link_pack，不能就复制），返回最终要用的路径。目标盘空间不够、或复制到一半写满了，
        就不复制，直接用原位置的文件（2026-12-04 出现过 C 盘满，2.6 GB 的高清数据包导入失败 4 次）。"""
        import errno
        if self._link_pack(path, dst):
            return dst
        total = os.path.getsize(path)
        free = _free_gb(os.path.dirname(dst))
        need = total / 2 ** 30 + 0.5

        def in_place(why):
            self.log(f'{label}：{why}，没有复制，直接使用原位置的文件：{path}。'
                     '请不要删除或移动这个文件，否则要重新导入。', 'warn')
            return path
        if free is not None and free < need:
            return in_place(f'{_drive_of(dst)}只剩 {free:.1f} GB，复制需要约 {need:.1f} GB')
        tmp = dst + '.tmp'
        done = 0
        try:
            with open(path, 'rb') as fi, open(tmp, 'wb') as fo:
                while True:
                    b = fi.read(8 << 20)
                    if not b:
                        break
                    fo.write(b)
                    done += len(b)
                    self._progress(done, total, f'正在复制数据包 {done >> 20} / {total >> 20} MB')
            os.replace(tmp, dst)
            return dst
        except OSError as ex:
            try:
                os.remove(tmp)
            except OSError:
                pass
            if ex.errno == errno.ENOSPC:
                return in_place(f'复制到一半{_drive_of(dst)}写满了')
            raise

    def _clean_classic_dir(self, keep):
        """删掉工具目录里不再使用的旧数据包（删不掉的——还被打开着——下次启动时再删）。"""
        if getattr(self, '_cfg_trouble', ''):
            return                              # 配置没读全：看着没用到的包，可能是原来那份配置里的
        d = os.path.join(self.data_dir, 'classic')
        try:
            names = os.listdir(d)
        except OSError:
            return
        keeps = {os.path.normcase(os.path.abspath(k)) for k in ([keep] if isinstance(keep, str) else (keep or [])) if k}
        for n in names:
            p = os.path.join(d, n)
            if os.path.normcase(os.path.abspath(p)) not in keeps and (n.endswith('.svpack') or n.endswith('.svpack.tmp')):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def _activate_classic(self, dst, cur=''):
        items = dst if isinstance(dst, (list, tuple)) else [dst]
        loaded = []
        for it in items:
            dp, disp = (it[0], it[1]) if isinstance(it, (list, tuple)) else (it, os.path.basename(it))
            try:
                pk = classic.Pack(dp)
                info = (dp, disp, dict(pk.meta), len(pk.leaders))
                pk.close()
                loaded.append(info)
            except Exception as ex:
                raise ApiError(f'这不是一代主战者数据包，或文件已损坏：{ex}')
        loaded.sort(key=lambda x: _is_classic_patch(x[2], x[3]))
        with self.lock:
            patches = list(self.cfg.get('classic_patches') or [])
            pnames = dict(self.cfg.get('classic_patch_names') or {})
            patch_msgs = []
            had_main_change = False
            for dp, disp, m, n_ld in loaded:
                if _is_classic_patch(m, n_ld):
                    pid = str(m.get('patch_id') or '')
                    kept_p = []
                    for ep in patches:
                        if not os.path.isfile(ep):
                            continue
                        same = os.path.normcase(os.path.abspath(ep)) == os.path.normcase(os.path.abspath(dp))
                        if not same and pid:
                            try:
                                epk = classic.Pack(ep)
                                same = str(epk.meta.get('patch_id') or '') == pid
                                epk.close()
                            except Exception:
                                errlog.note()
                        if not same:
                            kept_p.append(ep)
                    kept_p.append(dp)
                    patches = kept_p
                    pnames[dp] = m.get('name') or disp
                    patch_msgs.append(m.get('name') or disp)
                else:
                    self.cfg['classic_pack'] = dp
                    had_main_change = True
            self.cfg['classic_patches'] = patches
            self.cfg['classic_patch_names'] = {k: v for k, v in pnames.items() if k in patches}
            self._save_cfg()
            old = getattr(self, '_cpack', None)
            self._cpack = None
        if old is not None:
            old.close()
        self._sync_classic(self.sw)
        self._clean_classic_dir(self._classic_paths())
        pk_all = self._classic_pack()
        total_n = len(pk_all.leaders) if pk_all else 0
        if patch_msgs and not had_main_change:
            has_main = bool(self.cfg.get('classic_pack') and os.path.isfile(self.cfg['classic_pack']))
            msg = (f'已追加补充包（{"、".join(patch_msgs)}），共 {total_n} 个主战者'
                   if has_main else f'已导入补充包（{"、".join(patch_msgs)}），请再导入完整版主数据包以解锁全部主战者')
        else:
            msg = f'已导入一代主战者数据包：{total_n} 个主战者' + (f'（含 {len(patches)} 个补充包）' if patches else '')
        self.log(msg, 'ok')
        return msg, {}

    def remove_classic_patch(self, path):
        if not path:
            return self.state()
        target = os.path.normcase(os.path.abspath(str(path)))
        with self.lock:
            patches = [p for p in (self.cfg.get('classic_patches') or [])
                       if os.path.normcase(os.path.abspath(p)) != target and os.path.isfile(p)]
            self.cfg['classic_patches'] = patches
            pnames = dict(self.cfg.get('classic_patch_names') or {})
            self.cfg['classic_patch_names'] = {k: v for k, v in pnames.items() if k in patches}
            self._save_cfg()
            old = getattr(self, '_cpack', None)
            self._cpack = None
        if old is not None:
            old.close()
        self._sync_classic(self.sw)
        self._clean_classic_dir(self._classic_paths())
        self.log('已移除补充包', 'info')
        return self.state()

    def import_classic(self, path=None):
        """导入一代主战者数据包：支持一次多选，或先导主包再追加补充包（自动叠加，不必重下完整大包）。"""
        if not path and os.name != 'nt':
            raise ApiError('手机版暂时不能导入一代主战者数据包，请在电脑版里使用')
        if not path:
            result = {}

            def dlg():
                try:
                    from .winpick import pick_files
                    result['paths'] = pick_files('选择一代主战者数据包或补充包（可按住 Ctrl 多选）',
                                                 (('一代主战者数据包', '*.svpack'), ('所有文件', '*.*')))
                except Exception as ex:
                    result['error'] = str(ex)
            t = threading.Thread(target=dlg, daemon=True)
            t.start()
            t.join()
            if result.get('error'):
                raise ApiError('无法打开文件选择框：' + result['error'], 500)
            paths = result.get('paths') or []
            if not paths:
                return self.state()
        elif isinstance(path, (list, tuple)):
            paths = [os.path.normpath(str(p).strip().strip('"')) for p in path if str(p).strip()]
        else:
            paths = [os.path.normpath(str(path).strip().strip('"'))]
        validated = []
        for p in paths:
            try:
                pk = classic.Pack(p)
                validated.append((p, _is_classic_patch(pk.meta, len(pk.leaders))))
                pk.close()
            except Exception as ex:
                raise ApiError(f'{os.path.basename(p)} 不是有效的一代主战者数据包：{ex}')
        validated.sort(key=lambda x: x[1])
        dst_dir = os.path.join(self.data_dir, 'classic')

        def fn():
            os.makedirs(dst_dir, exist_ok=True)
            imported = []
            for p, _ip in validated:
                if os.path.normcase(os.path.dirname(os.path.abspath(p))) == os.path.normcase(os.path.abspath(dst_dir)):
                    imported.append((p, os.path.basename(p)))
                    continue
                stamp = time.strftime("%Y%m%d-%H%M%S")
                dst = os.path.join(dst_dir, f'classic-{stamp}.svpack')
                k = 1
                while os.path.exists(dst):
                    k += 1
                    dst = os.path.join(dst_dir, f'classic-{stamp}-{k}.svpack')
                dst = self._copy_pack(p, dst, os.path.basename(p))
                imported.append((dst, os.path.basename(p)))
            return self._activate_classic(imported)
        return self._start_task('import', '导入数据包', fn)

    # 2026-12-11 把 .svpack 直接拖进电脑版窗口导入。数据包很大（高清主包约 2.9 GB），浏览器拿不到文件的本地路径，
    # 只能把文件内容传过来：界面用 fetch 把 File 直接当请求体（浏览器边读边发，不进内存），这里每次读 8 MB
    # 写进数据目录的 classic 文件夹（不整个读进内存），写完校验后马上登记（_activate_classic），全程占着任务。
    # 以前是全部传完再另调 /api/classic/import 登记：中途哪个文件出错，前面传好的几 GB 就没人认领地留在数据目录；
    # 两次上传之间任务是空的，这时点「导入数据包…」或「移除补充包」还会把刚传上来、没登记的文件当旧包删掉（复核 2026-12-11）。
    def classic_upload_check(self, name, size):
        """真正上传前先问一下：正忙、或数据目录放不下就直接说，免得传了几十秒才报错。"""
        if exe_replaced():
            raise ApiError(EXE_REPLACED_MSG, 409)
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
        try:
            size = int(size)
        except (TypeError, ValueError):
            raise ApiError('请求格式错误')
        if size <= 0:
            raise ApiError(f'「{name}」是空文件，不是一代主战者数据包')
        dst_dir = os.path.join(self.data_dir, 'classic')
        os.makedirs(dst_dir, exist_ok=True)
        free = _free_gb(dst_dir)
        need = size / 2 ** 30 + 0.5
        if free is not None and free < need:
            # 拖进来的文件只能复制一份；点按钮选文件时空间不够会原地使用（见 _copy_pack），所以引导去点按钮
            raise ApiError(f'{_drive_of(dst_dir)}只剩 {free:.1f} GB，拖进来导入要复制一份（约 {need:.1f} GB）。'
                           '请改用「导入数据包…」按钮选这个文件：空间不够时工具会直接使用原位置的文件，不用复制。')
        return {'ok': True}

    def receive_classic_upload(self, rfile, n, name):
        """边收边写一代数据包，校验后在同一个任务里登记，返回 (路径, 登记结果的一句话)。
        接收和登记期间一直占着任务（界面显示进度条，也挡住同时替换/导入/移除补充包）；
        任何一步失败都删掉这次的文件，不留没人认领的数据包。"""
        self.classic_upload_check(name, n)
        dst_dir = os.path.join(self.data_dir, 'classic')
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dst = os.path.join(dst_dir, f'classic-{stamp}-drop.svpack')
        k = 1
        while os.path.exists(dst) or os.path.exists(dst + '.tmp'):
            k += 1
            dst = os.path.join(dst_dir, f'classic-{stamp}-drop{k}.svpack')
        tmp = dst + '.tmp'                 # 没传完的 .svpack.tmp 下次清理数据包目录时会删掉（_clean_classic_dir）
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
            self.task = {'kind': 'import', 'label': '导入数据包', 'done': 0, 'total': n,
                         'text': f'正在接收 {name}', 'started': time.time()}
        ok = False
        try:
            import errno
            done = 0
            try:
                with open(tmp, 'wb') as fo:
                    while done < n:
                        b = rfile.read(min(8 << 20, n - done))
                        if not b:
                            raise ApiError('文件没有传完整（连接中断），请重新拖入')
                        fo.write(b)
                        done += len(b)
                        self._progress(done, n, f'正在接收数据包 {done >> 20} / {n >> 20} MB')
            except OSError as ex:
                if ex.errno == errno.ENOSPC:
                    raise ApiError(f'{_drive_of(dst_dir)}写满了，数据包没有存完。请清理空间，或改用「导入数据包…」按钮选这个文件'
                                   '（空间不够时工具会直接使用原位置的文件）。')
                raise ApiError(f'保存数据包失败：{ex}')
            self._progress(n, n, '正在检查数据包…')
            try:
                pk = classic.Pack(tmp)
                pk.close()
            except Exception as ex:
                raise ApiError(f'「{name}」不是有效的一代主战者数据包：{ex}')
            os.replace(tmp, dst)
            self.log(f'已接收拖入的数据包：{name}（{n >> 20} MB）', 'info')
            self._progress(n, n, '正在登记数据包…')
            msg, _ = self._activate_classic([(dst, name)])
            ok = True
            return dst, msg
        finally:
            if not ok:
                for p in (tmp, dst):
                    # 已经登记进配置的（登记做到一半才出错）别删，不然配置指着一个不存在的文件
                    if p == dst and any(os.path.normcase(os.path.abspath(x)) == os.path.normcase(os.path.abspath(dst))
                                        for x in self._classic_paths()):
                        continue
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            with self.lock:
                self.task = None

    def set_classic_frames(self, on):
        """一代主战者是否连边框一起换（目标是独占专属边框的豪华皮肤时）。改完点「一键替换」生效。"""
        with self.lock:
            self.cfg['classic_frames'] = bool(on)
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    def set_classic(self, pairs):
        if not isinstance(pairs, list):
            raise ApiError('pairs 必须是列表')
        pk = self._classic_pack()
        if not pk:
            raise ApiError('请先导入一代主战者数据包')
        pay = self.classic_payload()
        ok_targets, can_add = set(pay['targets']), set(pay['addTargets'])
        out, seen = [], set()
        for p in pairs:
            a, c = str(p.get('target', '')), str(p.get('source', ''))
            if not a or a in seen or c not in pk.leaders:
                continue
            if ok_targets and a not in ok_targets:
                raise ApiError(f'{self._name(a)} 不能放一代主战者（这个皮肤的模型还没下载）')
            seen.add(a)
            out.append([a, c])
        noframe = sorted({str(p.get('target')) for p in pairs if p.get('frame') is False} & {a for a, _c in out} - can_add)
        add = sorted({str(p.get('target')) for p in pairs if p.get('frame') is True} & {a for a, _c in out} & can_add)
        evo1 = sorted({str(p.get('target')) for p in pairs if p.get('evo1') is True} & {a for a, _c in out})
        with self.lock:
            self.cfg['classic'] = out
            self.cfg['classic_noframe'] = noframe
            self.cfg['classic_addframe'] = add
            self.cfg['classic_evo1'] = evo1
            self._save_cfg()
        self._sync_classic(self.sw)
        return self.state()

    def _kick_precompute(self, swaps):
        """选好方案就在后台预先算好（结果进缓存），点“一键替换”时只剩写文件。"""
        if self.demo or not self.sw or not swaps:
            return

        def done(sec, sw_list):
            if sec >= 3:
                self.log(f'已在后台预先处理好当前方案（用时 {sec:.0f} 秒），点“一键替换”会很快完成', 'ok')

        try:
            self.sw.precompute([tuple(s) for s in swaps], on_done=done)
        except Exception as ex:
            self.log(f'后台预处理没能启动：{ex}', 'debug')

    def _kick_classic_bg(self, sw):
        """一代主战者要重新生成时（工具更新了生成方式、换了数据包），在后台低优先级提前做好，点「一键替换」就不用等
        （2026-12-18）。打开工具后、游戏退出后各看一次；游戏开着、正在替换、有排队的替换时不做。"""
        if self.demo or not sw or sw is not self.sw or self.is_phone() or self.quit_event.is_set():
            return
        try:
            if self.task or self.pending or self.running or game_running():
                return
            swaps = self._engine_swaps()
            self._sync_classic(sw)
            if sw.classic_bg_wanted():
                sw.precompute([tuple(s) for s in swaps], classic_too=True)
        except Exception as ex:
            self.log(f'后台提前生成一代主战者没能启动：{ex}', 'debug')

    def set_options(self, opts):
        with self.lock:
            if 'autoRescan' in opts:
                self.cfg['auto_rescan'] = bool(opts['autoRescan'])
            if 'diagBattle' in opts:
                self.cfg['diag_battle'] = bool(opts['diagBattle'])
                if self.sw:
                    self._live().diag_battle = self.cfg['diag_battle']
            ui = opts.get('ui')
            if isinstance(ui, dict):
                cur = dict(self.cfg.get('ui') or {})
                if ui.get('theme') in ('dark', 'light'):
                    cur['theme'] = ui['theme']
                if ui.get('ver') in ('new', 'old'):          # 电脑版界面样式：新版舞台 / 经典
                    cur['ver'] = ui['ver']
                acc = str(ui.get('accent') or '')
                if re.fullmatch(r'#[0-9a-fA-F]{6}', acc):
                    cur['accent'] = acc.lower()
                if 'bgAlpha' in ui:
                    try:
                        cur['bgAlpha'] = max(0, min(95, int(ui['bgAlpha'])))
                    except (TypeError, ValueError):
                        pass
                # 有背景图片时，界面三块各自的透明度（0 = 不透明）：左侧菜单和顶栏 / 选择卡 / 右栏替换方案
                if isinstance(ui.get('glassA'), dict):
                    ga = dict(cur.get('glassA') or {})
                    for k in ('side', 'pick', 'rp'):
                        try:
                            if k in ui['glassA']:
                                ga[k] = max(0, min(90, int(ui['glassA'][k])))
                        except (TypeError, ValueError):
                            pass
                    cur['glassA'] = ga
                self.cfg['ui'] = cur
            self._save_cfg()
        return self.state()
