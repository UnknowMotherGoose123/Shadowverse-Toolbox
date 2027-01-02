"""界面后台的卡面、卡背、头像、主页和卡牌显示设置。"""
from . import errlog
from .core_base import norm_style_rename
from .server_base import (
    ApiError, custom_card_paths, CUSTOM_FITS, json, memuse, norm_custom_cards, norm_faces, norm_foil_scenes,
    norm_styles, os, re, sleeve1, thirdmod,
)


class CardSettings:
    def _card_art(self):
        return [int(c) for c in self.cfg.get('card_art') or []]

    def _card_art_eff(self):
        """实际会生效的卡面异画：手机国际服改不了游戏代码，不能一直提示「有改动没替换」。"""
        return self._card_art() if not self.sw or self.demo or self.sw._can_card_art() else []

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

    def _card_quiet_eff(self):
        return self._card_quiet() if not self.sw or self.demo or self.sw._can_card_art() else []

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

    def _frame_gold_eff(self):
        """实际会生效的暗金卡框：手机国际服改不了游戏代码，不能一直提示「有改动没替换」。"""
        return self._frame_gold() if not self.sw or self.demo or self.sw._can_gold() else []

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
            if not slot or not src or not dst or src == dst or not re.fullmatch(r'[A-Za-z0-9_]+', slot):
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

    def _card_style(self):
        return norm_styles(self.cfg.get('card_style'))

    def _card_style_applied(self):
        return norm_styles(self.sw.state.get('card_style')) if self.sw and not self.demo else {}

    def _style_rename(self):
        return norm_style_rename(self.cfg.get('card_style_rename'), self._card_style())

    def _style_rename_applied(self):
        return (self.sw.state.get('card_style_rename') or {}) if self.sw and not self.demo else {}

    def card_styles_payload(self):
        if not self.sw or self.demo:
            return {'cards': []}
        try:
            return {'cards': self.sw.card_style_list()}
        except Exception as ex:
            raise ApiError(f'读取卡牌风格失败：{ex}')

    def set_card_style(self, styles, keep_voice=None, voice=None, gold=None, face_voice=None, rename=None):
        """styles：{普通卡 ID: 风格 ID}；keep_voice：其中保留原版语音的卡（不传就保持原设置）；
        gold：要显示暗金框的普通卡 ID 列表（逐张选，不传就保持原设置）；
        face_voice：语音用卡面替换那边的卡（一代卡面 / 卡面互换，不传就保持原设置）；
        rename：逐张选择是否采用风格卡名，旧客户端不传时保留已有选择。"""
        if not isinstance(styles, dict):
            raise ApiError('styles 必须是对象')
        st = {k: v for k, v in norm_styles(styles).items() if v}
        if rename is not None and (not isinstance(rename, dict) or any(not isinstance(v, bool) for v in rename.values())):
            raise ApiError('rename 必须是卡牌编号到开关值的对象')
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
            rename = norm_style_rename(self.cfg.get('card_style_rename') if rename is None else rename, st)
            self.cfg['card_style'] = {str(k): v for k, v in st.items()}
            self.cfg['card_style_rename'] = rename
            self.cfg['card_style_keepvoice'] = keep_voice
            self.cfg['card_style_facevoice'] = face_voice
            self.cfg['card_style_voice'] = bool(voice)
            if gold is not None:
                self.cfg['frame_gold_cards'] = gold
            self._save_cfg()
            if self.sw:
                self._live().card_style = st
                self._live().card_style_rename = rename
                self._live().card_style_keepvoice = keep_voice
                self._live().card_style_facevoice = face_voice
                self._live().card_style_voice = bool(voice)
                if gold is not None:
                    self._live().frame_gold_cards = gold
        return self.state()

    def _card_faces(self):
        return norm_faces(self.cfg.get('card_faces'))

    def _card_faces_eff(self):
        """实际会生效的卡面互换（去掉同时也选了有效卡面异画或卡牌风格的，和 core.faces_effective 一致）。"""
        busy = set(self._card_art_eff()) | {int(k) for k in self._card_style()}
        return [p for p in self._card_faces() if p[0] not in busy]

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

        if act == 'remove':
            with self.lock:
                cc = self._custom_cards()        # 在锁里读最新的：不然会盖掉刚加的别的卡面
                cc.pop(cid_s, None)
                self.cfg['custom_cards'] = cc
                self._save_cfg()
                if self.sw:
                    self._live().custom_cards = cc
                self._prune_custom_card_files()
            self.log(f'已移除自定义卡面：{self._card_name(cid)}', 'info')
            return self.state()

        if act == 'update':
            voice = src = None
            if body.get('voice'):
                # 打包语音要读写文件，放在锁外；存之前再核对图没换过、文件还在
                item = self._custom_cards().get(cid_s)
                if not item:
                    raise ApiError('这张卡还没有自定义图片')
                src = item['normal'].get('src', '')
                voice = self._save_cards1_voice(cid_s, src)
            with self.lock:
                cc = self._custom_cards()
                item = cc.get(cid_s)
                if not item:
                    raise ApiError('这张卡还没有自定义图片')
                if body.get('voice') and (item['normal'].get('src', '') != src or voice and not os.path.isfile(
                        os.path.join(self._custom_cards_dir(), voice['file']))):
                    raise ApiError('这张卡的图刚刚换过，请再点一次')
                if body.get('fit') in CUSTOM_FITS:
                    item['fit'] = body['fit']
                if 'evoSame' in body:
                    item['evoSame'] = bool(body['evoSame'])
                if body.get('clearSlot') == 'evo':
                    item['evo'] = None
                if 'voice' in body:
                    item['voice'] = voice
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

    def receive_card_mod(self, stream, size, name):
        import tempfile
        import zipfile
        from . import cardmod

        self._require_game()
        with self.lock:
            sw = self.sw
            if self.task or self.demo or not sw:
                raise ApiError('请先选择游戏并等待当前任务完成')
        if not 0 < size <= cardmod.MAX_UPLOAD:
            raise ApiError('卡图压缩包大小应在 256 MB 以内')
        os.makedirs(self.data_dir, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix='svwb_cardmod_', dir=self.data_dir) as stage:
                def save(cid, slot, im):
                    return self._save_custom_card_image(cid, slot, im, directory=stage)

                with tempfile.TemporaryFile(dir=stage) as fp:
                    while size:
                        chunk = stream.read(min(size, 1 << 20))
                        if not chunk:
                            raise ApiError('卡图包没有上传完整，请重试')
                        fp.write(chunk)
                        size -= len(chunk)
                    fp.seek(0)
                    found, unknown, failed = cardmod.collect(fp, sw, save)
                with self.lock:
                    if sw is not self.sw or self.task:
                        raise ApiError('游戏目录或任务发生变化，请重新导入')
                    added, existing, missing = cardmod.commit(self, found, stage)
        except zipfile.BadZipFile:
            raise ApiError('请使用完整的 ZIP 或存储型 RAR5 卡图包')
        except (ValueError, OSError, NotImplementedError) as ex:
            raise ApiError(f'卡图导入失败：{ex}')
        msg = f'新增 {added} 张，保留已有 {existing} 张，缺少主图 {missing} 张。未匹配 {unknown} 个文件，解析失败 {failed} 个。'
        self.log(msg, 'info')
        return {'state': self.state(), 'added': added, 'message': msg}

    def _save_custom_card_image(self, cid_s, slot, im, src='', directory=None):
        """存成 custom_cards 里的 PNG，返回设置里记的那一项。"""
        import hashlib
        import io
        buf = io.BytesIO()
        im.save(buf, format='PNG', optimize=False, compress_level=4)
        png_bytes = buf.getvalue()
        digest = hashlib.sha1(png_bytes).hexdigest()
        fname = f'{cid_s}_{slot[0]}_{digest[:12]}.png'
        out_dir = directory or self._custom_cards_dir()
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
