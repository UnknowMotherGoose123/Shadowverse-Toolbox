"""SkinSwapper 的一部分：场景类：登录界面、记牌器和诊断补丁状态、乐园小人、主页插画语音、卡背、战场背景。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from . import errlog, phonelog
from .core_base import (Cancelled, FIT_CACHE_VER, fit_size, hashlib, HOME_BANK, HOME_PREFAB, hotfix, io, json, MASTER_NAME,
    MasterMemory, memuse, os, parkpatch, petpatch, re, short, sleeve1, SLEEVE_PARTS, stagemod, swap_list, thirdmod,
    titlescreen, UnityPy, wants, xor_file)


class SceneMixin:
    # ---------- 登录界面（titlescreen + parkpatch 的登录界面补丁） ----------

    def title_backup_dir(self):
        return os.path.join(self.state_dir, 'title_backup', os.path.basename(self.backup_dir))

    def title_custom_ok(self):
        """能用自己的图：电脑版、游戏里有载体画面、选了图片。"""
        return titlescreen.custom_supported(self.data_dir)[0] and bool(self.title_image) and os.path.isfile(self.title_image)

    def title_code(self):
        """要打进游戏代码的 (画面, 音乐)；不改返回 None。国际服没有热更新代码。"""
        if self.is_intl():
            return None
        c = titlescreen.norm_cfg(self.title_screen)
        if c['mode'] == 'custom' and not self.title_custom_ok():
            return None
        return titlescreen.code_title(c)

    def title_sig(self):
        c = titlescreen.norm_cfg(self.title_screen)
        if c['mode'] == 'off':
            return None
        img = ''
        if c['mode'] == 'custom' and self.title_custom_ok():
            st = os.stat(self.title_image)
            img = f'{st.st_size}:{int(st.st_mtime)}'
        return [c['mode'], c['image'], c['sound'], c['logo'], c['fx'], img, titlescreen.BUILD_VER]

    def _title_ok(self):
        """这次替换里登录界面按设置写成了吗（不用改也算成）。"""
        want = self.title_code()
        if want is None:
            return True
        if tuple(getattr(self, '_title_done', None) or ()) != tuple(want):
            return False
        return titlescreen.norm_cfg(self.title_screen)['mode'] != 'custom' or bool(getattr(self, '_title_custom_done', False))

    def title_pending(self):
        """登录界面的设置和上次写进游戏的不一样（要点一键替换）。"""
        return self.title_sig() != (self.state or {}).get('title_sig')

    def _title_report(self, title):
        img, snd = title
        c = titlescreen.norm_cfg(self.title_screen)
        if c['mode'] == 'custom':
            return f'登录界面：换成自己的图（音乐用 {snd}）'
        return f'登录界面：固定显示画面 {img}' + ('' if snd == img else f'，音乐用 {snd}')

    def _apply_title_image(self, report, title_done):
        """自己的图写进游戏（电脑版 title_10000）；不用了就放回原版。"""
        self._title_custom_done = False
        c = titlescreen.norm_cfg(self.title_screen)
        bk = self.title_backup_dir()
        want = c['mode'] == 'custom' and title_done is not None
        if c['mode'] == 'custom' and not want:
            ok, why = titlescreen.custom_supported(self.data_dir)
            report.append('登录界面：' + (why if not ok else '还没选图片') + '，这次没换成自己的图')
        try:
            if want:
                titlescreen.apply_custom(self.data_dir, bk, self.title_image, c['logo'], c['fx'])
                self._title_custom_done = True
            elif titlescreen.revert_custom(self.data_dir, bk):
                self.log('登录界面：已放回原版画面')
        except Exception as ex:
            report.append(f'登录界面：自己的图没写进去（{ex}）')

    def _title_reasons(self):
        """登录界面设置和游戏里的不一样 → 需要重新替换的原因。"""
        want = self.title_code()
        have = parkpatch.applied_title(self.data_dir)
        if want and not have and self.state.get('title'):
            yield '游戏更新了代码文件，登录界面需要重新替换一次'
        elif tuple(want or ()) != tuple(have or ()):
            yield '登录界面的设置改了，需要重新替换一次'
        c = titlescreen.norm_cfg(self.title_screen)
        st = titlescreen.custom_status(self.data_dir, self.title_backup_dir())
        if c['mode'] == 'custom' and want:
            if st == 'replaced':
                yield '游戏更新覆盖了登录界面的自定义图片，需要重新替换一次'
            elif st == 'none':
                yield '登录界面换成自己的图，需要重新替换一次'
        elif st == 'applied':
            yield '登录界面不再用自己的图，需要重新替换一次把原版画面放回去'

    # ---------- 伙伴显示（petpatch） ----------
    PET_MODEL = 'Prefabs/chr/netease/pet/'
    PET_COLOR = '3d/difftexture/ply/pets/battle_'
    PET_ICON = 'UI/Netease/Pet/nt_deck_'

    def pet_list(self):
        """国服的伙伴：[{id, name, base（原色的编号）, downloaded}]；没有这个系统的（国际服、旧版本）返回 []。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm or 'PetMaster' not in mm.header or 'PetTransform' not in mm.header:
            return []
        model = {r[0]: str(r[2]).strip() for r in mm.table('PetTransform')}     # 10001 → dragon（伙伴编号去掉末两位）
        out = []
        for r in mm.table('PetMaster'):                     # [0]编号（末两位是配色）[1]名字 [2]原色的编号
            name = model.get(r[0] // 100)
            files = [f'{self.PET_MODEL}{name}_lod{i}' for i in range(4)]
            color = f'{self.PET_COLOR}{name}_{r[0] % 100 + 1:03d}_'
            tex = [n for n in rows if n.startswith(color)]
            out.append({'id': r[0], 'name': str(r[1]), 'base': r[2],
                        'downloaded': bool(name and tex) and all(n in rows and self._file_ok(rows[n]) for n in files + tex)})
        return out

    def pet_code(self):
        """要打进游戏代码的伙伴编号；不改返回 None。国际服没有伙伴，也没有热更新代码。"""
        return None if self.is_intl() else petpatch.norm_pet(self.pet_show)

    def pet_pending(self):
        """伙伴显示的设置和上次写进游戏的不一样（要点一键替换）。"""
        return self.pet_code() != (self.state or {}).get('pet')

    def _pet_report(self, pet, why):
        if self._pet_done != pet:
            return f'伙伴显示：游戏代码没改成（{why or "认不出游戏代码"}）'
        name = next((x['name'] for x in self.pet_list() if x['id'] == pet), pet)
        return f'伙伴显示：没带伙伴时，对战里自己这边显示「{name}」（只有自己的屏幕上看得到）'

    def _pet_reasons(self):
        """伙伴显示的设置和游戏里的不一样 → 需要重新替换的原因。"""
        want, have = self.pet_code(), parkpatch.applied_pet(self.data_dir)
        if want and not have and self.state.get('pet'):
            yield '游戏更新了代码文件，伙伴显示需要重新替换一次'
        elif want != have:
            yield '伙伴显示的设置改了，需要重新替换一次'

    def tracker_wanted(self):
        """记牌器要不要打：开了开关，且是国服（国际服没有热更新代码）；手机要安装包能读系统日志（v2.6.9 起）。"""
        return bool(self.card_tracker) and (os.name == 'nt' or phonelog.OPEN is not None) and not self.is_intl()

    def _tracker_status(self, key):
        try:
            sts = hotfix.status(self.data_dir)
            act = hotfix._active_copy([st['path'] for st in sts])
            st = next((x for x in sts if x['path'] == act), None)
            return None if st is None or st.get('evo') == 'unknown' else bool(st.get(key))
        except Exception:
            return None

    def tracker_applied(self):
        """游戏当前加载的那份代码里有没有记牌器补丁：True/False；读不到返回 None。"""
        return self._tracker_status('tracker')

    def tracker_partial(self):
        """装着的是不是 v2.6.5～2.6.7 的补丁：能用，但没有抽牌、回牌库的明细，也读不到广场赛的卡组（2026-12-20）。"""
        return bool(self._tracker_status('tracker_part'))

    def tracker_outdated(self):
        """哪份游戏代码里还留着 v2.6.4 的旧记牌器补丁（写报错级别的日志：游戏卡顿，内容还会被当错误上报）。"""
        try:
            return any(st.get('tracker_old') for st in hotfix.status(self.data_dir))
        except Exception:
            return False

    def tracker_cards(self):
        """记牌器要的卡牌资料：({HashId: 普通卡号}, 归到普通卡号的函数, {普通卡号: {name, cost, type, rarity}})。"""
        mm = self._master()
        lab, _ = self._labels()
        cm = {r[0]: r for r in mm.table('CardMaster')}
        bcm = {r[0]: r for r in mm.table('BaseCardMaster')}
        try:
            starter = {r[0]: r[1] for r in mm.original_table('StarterCardIdMapper')}      # 初始卡组副本 → 正式卡
        except Exception:
            starter = {}

        def base(c):
            c = starter.get(c, c)
            r = cm.get(c)
            return (r[6] or c) if r else c // 10 * 10
        by_hash, info = {}, {}
        for c, r in cm.items():
            if r[5] == 0 and r[6] in (0, c):
                if str(c)[0] == '1':
                    by_hash[r[12]] = c
                b = bcm.get(c) or bcm.get(r[1])
                info[c] = {'name': lab.get(f'CN_{c}') or f'#{c}', 'cost': b[4] if b else 0, 'type': b[1] if b else 0,
                           'rarity': b[8] if b else 0}
        return by_hash, base, info

    def tracker_boost(self):
        """记牌器数魔力增幅要的：{'spells': 使用时会发动增幅的法术, 'cards': 和增幅有关的牌, 'skills': {技能编号: 次数}}。
        使用法术就发动 1 次，卡牌文字里写明「不会发动」的除外；技能的次数写在它自己的文字里（SSL_技能编号），写成 X 次的不知道是几。"""
        lab, _ = self._labels()
        info = self.tracker_cards()[2]
        text = lambda c: str(lab.get(f'SD_{c}_01') or '')                    # noqa: E731
        skills = {}
        for k, v in lab.items():
            m = k.startswith('SSL_') and k[4:].isdigit() and re.search(r'使自己的所有手牌发动(\d+)次魔力增幅', str(v))
            if m:
                skills[int(k[4:])] = int(m.group(1))
        return {'spells': {c for c, x in info.items() if x['type'] == 4 and '不会发动魔力增幅' not in text(c)}, 'skills': skills,
                'cards': {c for c in info if '魔力增幅' in text(c) and '不会发动魔力增幅' not in text(c)}}

    def diag_applied(self):
        """游戏当前加载的那份代码里有没有诊断补丁：True/False；读不到返回 None。"""
        try:
            sts = hotfix.status(self.data_dir)
            act = hotfix._active_copy([st['path'] for st in sts])
            st = next((x for x in sts if x['path'] == act), None)
            return None if st is None or st.get('evo') == 'unknown' and not st.get('diag') else bool(st.get('diag'))
        except Exception:
            return None

    def avatar_morph_rules(self):
        """「无变身套装替换」规则：[(上衣 ID, 套装 ID, 配色)]。配置里记成 ['morph', 上衣 ID, '套装 ID:配色']。"""
        out = []
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'morph':
                continue
            try:
                cos, _, col = str(dst).partition(':')
                out.append((int(src), int(cos), int(col or 1)))
            except ValueError:
                continue
        return [r[1:] for r in parkpatch.norm_rules([(parkpatch.MORPH, *x) for x in out])]

    @staticmethod
    def _costume_colors(r):
        """套装行的全部配色编号（升序）。"""
        lst = r[3] if isinstance(r[3], list) and r[3] else [r[2]]
        try:
            return sorted({int(x) for x in lst})
        except (TypeError, ValueError):
            return [1]

    @staticmethod
    def _costume_ncolor(r):
        """套装行的配色数（可选配色是 1..N 的排列，取最大值）。"""
        lst = r[3] if isinstance(r[3], list) and r[3] else [r[2]]
        try:
            return max(int(x) for x in lst)
        except (TypeError, ValueError):
            return 1

    def park_rules(self, mm=None):
        """Presentation.bytes 代码补丁的规则（见 parkpatch）：变身 (1, 上衣, 套装, 配色) + 配色修正 (2, 套装, 配色数, 默认配色)。
        配色修正：套装 A 显示成配色更少的 B 时，穿着 B 没有的配色编号就改用 B 的默认配色，不再白模。"""
        try:
            mm = mm or self._master()
            rows = self._costume_rows(mm) if mm and 'AvatarPartsCostume' in mm.header else []
        except Exception:
            rows = []
        orig = {str(r[0]): r for r in rows}
        eff = dict(orig)                              # 套装互换后每套实际显示的那行
        for slot, src, dst in self.avatar or []:
            if str(slot) == 'costume':
                a, b = self._costume_key(rows, src), self._costume_key(rows, dst)
                if a and b and a != b:
                    eff[a] = orig[b]
        out = []
        # 用户指定的目标配色 ['costcolor', 套装A, 配色]：穿 A 时固定显示成这种配色（配色数记 0，见 parkpatch.norm_rules）
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'costcolor':
                continue
            a = self._costume_key(rows, src)
            e = eff.get(a) if a else None
            try:
                col = int(dst)
            except ValueError:
                continue
            if e is not None and col in self._costume_colors(e):
                out.append((parkpatch.COLORFIX, int(a), 0, col))
        for tops, cos, col in self.avatar_morph_rules():
            e = eff.get(str(cos))
            if e is not None and not 1 <= col <= self._costume_ncolor(e):
                col = int(e[2]) if isinstance(e[2], int) else 1
            out.append((parkpatch.MORPH, tops, cos, col))
        for a, r in orig.items():
            e = eff[a]
            if e is not r and self._costume_ncolor(e) < self._costume_ncolor(r):
                d = int(e[2]) if isinstance(e[2], int) else 1
                out.append((parkpatch.COLORFIX, int(a), self._costume_ncolor(e), d))
        return list(parkpatch.norm_rules(out))

    def _emote_map(self, mm):
        """动作替换 {X: Y}：套装 A 显示成 B 时 A 的专属动作播 B 的；再加上用户指定的 ['emote', X, Y]（优先）。"""
        if 'AvatarEmoteMaster' not in mm.header:
            return {}
        ids = {r[0] for r in mm.table('AvatarEmoteMaster') if r}
        want = {}
        if 'AvatarPartsCostume' in mm.header:
            rows = self._costume_rows(mm)
            ded = {str(r[0]): r[5] for r in rows}
            for slot, src, dst in self.avatar or []:
                if str(slot) != 'costume':
                    continue
                a, b = self._costume_key(rows, src), self._costume_key(rows, dst)
                if a and b and a != b:
                    x, y = ded.get(a), ded.get(b)
                    if isinstance(x, int) and isinstance(y, int) and x > 0 and y > 0 and x != y and x in ids and y in ids:
                        want[x] = y
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'emote':
                continue
            try:
                x, y = int(src), int(dst)
            except ValueError:
                continue
            if x != y and x in ids and y in ids:
                want[x] = y
        return want

    def _rewrite_emotes(self, mm):
        want = self._emote_map(mm)
        if not want:
            return 0
        rows = mm.table('AvatarEmoteMaster')
        orig = {r[0]: list(r) for r in rows if r}
        out, n = [], 0
        for r in rows:
            y = want.get(r[0]) if r else None
            if y is not None and len(r) > max(self.EMOTE_COPY) and len(orig[y]) > max(self.EMOTE_COPY):
                nr = list(r)
                for i in self.EMOTE_COPY:
                    nr[i] = orig[y][i]
                out.append(nr)
                n += 1
            else:
                out.append(r)
        if n:
            mm.set_table('AvatarEmoteMaster', out)
        return n

    def _costume_rows(self, mm):
        return [r for r in mm.table('AvatarPartsCostume') if len(r) > 7 and isinstance(r[1], str)]

    def _costume_key(self, rows, v):
        """配置里的套装：套装 ID（新）或模型名（旧版配置）→ 套装 ID。"""
        v = str(v)
        for r in rows:
            if str(r[0]) == v or r[1] == v:
                return str(r[0])
        return None

    def _rewrite_costumes(self, mm):
        if 'AvatarPartsCostume' not in mm.header:
            return 0
        rows = self._costume_rows(mm)
        orig = {str(r[0]): list(r) for r in rows}
        want = {}
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'costume':
                continue
            a, b = self._costume_key(rows, src), self._costume_key(rows, dst)
            if a and b and a != b:
                want[a] = b
                na, nb = (len(orig[k][3]) if isinstance(orig[k][3], list) else 1 for k in (a, b))
                if nb < na and self.is_intl():
                    # 游戏按「模型名 + 正在穿的配色编号」找贴图包（p2_<模型>_00N_packages）。要显示成的套装配色少，
                    # 穿着第 nb+1 种以后的配色就找不到贴图，小人全白、眼睛没颜色（2026-12-04：c_zoe01 5 色 → c_fr01 1 色）。
                    # 国服由 parkpatch 的配色修正自动改成默认配色（见 park_rules），国际服没有热更新代码只能提醒
                    self.log(f'乐园小人：{orig[a][1]} 有 {na} 种配色，换成的 {orig[b][1]} 只有 {nb} 种。'
                             f'游戏里穿的如果是第 {nb + 1} 种及以后的配色，小人会因为找不到贴图显示成全白——'
                             f'请在乐园的衣柜里把这套的配色换成前 {nb} 种')     # core 的 log 只收一个参数
        if not want:
            return 0
        out, n = [], 0
        for r in mm.table('AvatarPartsCostume'):
            b = want.get(str(r[0])) if r else None
            if b:
                nr = list(r)
                for i in self.COSTUME_COPY:
                    nr[i] = orig[b][i]
                out.append(nr)
                n += 1
            else:
                out.append(r)
        mm.set_table('AvatarPartsCostume', out)
        return n

    TOPS_ICON_DIR = 'UI/AvatarPartsIcon/tops/'
    COSTUME_ICON_FMT = 'UI/AvatarPartsIcon/costume/icon_{}_{:03d}'     # 套装每种配色一张（衣柜里的图）
    EMOTE_ICON_FMT = 'UI/EmoteIcon/utx_ic_mtv_emote_{:03d}'

    def _tops_icons(self, rows=None):
        """{上衣 ID: [图标资源名, ...]}（游戏衣柜里的图标 icon_<上衣>_<配色>，只列本地有的）。"""
        rows = rows or self._rows()
        out = {}
        for k in rows:
            if k.startswith(self.TOPS_ICON_DIR):
                m = re.match(r'icon_(\d+)_(\d+)$', k[len(self.TOPS_ICON_DIR):])
                if m:
                    out.setdefault(m.group(1), []).append(k)
        return out

    def avatar_icon(self, kind, item_id):
        """乐园界面用的小图标 PNG：kind='tops' 上衣（优先默认配色那张）、'emote' 动作、'pet' 伙伴。没有返回 None。
        从游戏资源里解出来，缓存在 state_dir/avatar_icons。"""
        item_id = str(item_id)
        if kind == 'costume':                       # id = <套装>_<配色>
            if not re.match(r'^\d{1,10}_\d{1,3}$', item_id):
                return None
        elif kind not in ('tops', 'emote', 'pet') or not item_id.isdigit():
            return None
        cache = os.path.join(self.state_dir, 'avatar_icons', f'{kind}_{item_id}.png')
        if os.path.isfile(cache):
            with open(cache, 'rb') as fp:
                return fp.read()
        rows = self._rows()
        if kind == 'tops':
            names = sorted(self._tops_icons(rows).get(item_id) or [])
            try:
                mm = self._master(rows)
                dflt = next((r[2] for r in mm.table('AvatarPartsTops') if r and str(r[0]) == item_id), None)
            except Exception:
                dflt = None
            first = f'{self.TOPS_ICON_DIR}icon_{item_id}_{dflt}'
            if first in names:
                names.remove(first)
                names.insert(0, first)
        elif kind == 'costume':
            cid, col = item_id.split('_')
            names = [self.COSTUME_ICON_FMT.format(int(cid), int(col))]
        elif kind == 'pet':
            names = [n for n in rows if n.startswith(self.PET_ICON) and n.endswith(f'_{item_id}')]
        else:
            names = [self.EMOTE_ICON_FMT.format(int(item_id))]
        from PIL import Image
        for nm in names:
            row = rows.get(nm)
            data = self._read_orig(row) if row else None
            if not data:
                continue
            try:
                env = UnityPy.load(data)
                objs = sorted(env.objects, key=lambda o: o.type.name != 'Sprite')
                im = next((o.read().image for o in objs if o.type.name in ('Sprite', 'Texture2D')), None)
            except Exception:
                im = None
            if im is None:
                continue
            im = im.convert('RGBA')
            bbox = im.getbbox()
            if bbox:
                im = im.crop(bbox)
            im.thumbnail((128, 128), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, 'PNG', optimize=True)
            out = buf.getvalue()
            try:
                os.makedirs(os.path.dirname(cache), exist_ok=True)
                with open(cache + '.tmp', 'wb') as fp:
                    fp.write(out)
                os.replace(cache + '.tmp', cache)
            except OSError:
                pass
            return out
        return None

    def avatar_extras(self):
        """「无变身套装替换」和「专属动作」用的列表：
        tops [{id, model, name}]、emotes 普通动作 [{id, name}]、dedicated 专属动作 [{id, name, costume}]。"""
        rows_idx = self._rows()
        mm = self._master(rows_idx)
        if not mm:
            return {'tops': [], 'emotes': [], 'dedicated': []}
        lab, _ = self._labels(rows_idx)
        pm = {r[0]: r for r in mm.table('AvatarPartsMaster')} if 'AvatarPartsMaster' in mm.header else {}

        def item_name(i):
            key = (pm.get(i) or [None, None, f'MetaverseItemNameText_{i}'])[2]
            return str(lab.get(key) or lab.get(f'MetaverseItemNameText_{i}') or '').strip()
        tops = []
        icons = self._tops_icons(rows_idx)
        if 'AvatarPartsTops' in mm.header:
            for r in mm.table('AvatarPartsTops'):
                if len(r) > 1 and isinstance(r[0], int) and isinstance(r[1], str):
                    nm = item_name(r[0])
                    tops.append({'id': str(r[0]), 'model': r[1], 'name': nm or r[1], 'hidden': not nm,
                                 'icon': str(r[0]) in icons})
            tops.sort(key=lambda t: (t['hidden'], not t['icon']))
        emotes, dedicated = [], []
        if 'AvatarEmoteMaster' in mm.header:
            ded_of, ded_cos = {}, {}
            if 'AvatarPartsCostume' in mm.header:
                for r in self._costume_rows(mm):
                    if isinstance(r[5], int) and r[5] > 0:
                        ded_of.setdefault(r[5], item_name(r[0]) or r[1])
                        ded_cos.setdefault(r[5], str(r[0]))
            emote_icons = {k[len('UI/EmoteIcon/utx_ic_mtv_emote_'):] for k in rows_idx
                           if k.startswith('UI/EmoteIcon/utx_ic_mtv_emote_')}
            for r in mm.table('AvatarEmoteMaster'):
                if len(r) < 6 or not isinstance(r[0], int) or not isinstance(r[3], str):
                    continue
                name = str(lab.get(r[3]) or '').strip()
                if r[1] == 2:
                    dedicated.append({'id': str(r[0]), 'name': name or f'专属动作 {r[0]}',
                                      'costume': ded_of.get(r[0], ''), 'costumeId': ded_cos.get(r[0], '')})
                elif r[1] == 1 and r[4] and name and '{Sequence}' not in str(r[2]):
                    # 动作组 1 里 [4] 为 0 的是 NPC / 剧情用的，玩家拿不到
                    emotes.append({'id': str(r[0]), 'name': name, 'icon': f'{r[0]:03d}' in emote_icons})
        return {'tops': tops, 'emotes': emotes, 'dedicated': dedicated}

    def avatar_costumes(self):
        """乐园小人的全部变身套装：[{id, model, name, hidden, colors}]，名字取游戏内文字（MetaverseItemNameText_<ID>）。"""
        rows_idx = self._rows()
        mm = self._master(rows_idx)
        if not mm or 'AvatarPartsCostume' not in mm.header:
            return []
        lab, _ = self._labels(rows_idx)
        pm = {r[0]: r for r in mm.table('AvatarPartsMaster')} if 'AvatarPartsMaster' in mm.header else {}
        out = []
        for r in self._costume_rows(mm):
            key = (pm.get(r[0]) or [None, None, f'MetaverseItemNameText_{r[0]}'])[2]
            name = str(lab.get(key) or lab.get(f'MetaverseItemNameText_{r[0]}') or '').strip()
            hidden = not name
            out.append({'id': str(r[0]), 'model': r[1], 'name': name or f'未上架套装（{r[1]}）', 'hidden': hidden,
                        'colors': len(r[3]) if isinstance(r[3], list) else 1,
                        'defColor': r[2] if isinstance(r[2], int) else 1,
                        # 每种配色的编号，以及游戏里有图标的那些（界面上配色缩略图用 /api/avatar_icon?kind=costume）
                        'colorList': self._costume_colors(r),
                        'colorIcons': [c for c in self._costume_colors(r)
                                       if self.COSTUME_ICON_FMT.format(r[0], c) in rows_idx],
                        'dedicated': str(r[5]) if isinstance(r[5], int) and r[5] > 0 else ''})
        out.sort(key=lambda x: (x['hidden'], int(x['id'])))
        return out

    # ------------------------------------------------------------ 主页插画语音
    # 游戏按“装备的插画 ID”加载语音包 dx_home_{ID}，台词名则来自插画 Spine 里的事件。
    # 职业默认、活动等插画本身没有语音包，资源索引又不能新增文件，所以换成带语音的插画时：
    # 插画里的台词名保持来源的，主数据 StarterCardIdMapper 加一行“原插画 → 来源插画”，
    # 配合 hotfix.py 的补丁让游戏按映射后的 ID 加载语音包，就会直接用来源插画自己的语音包和台词文本。
    def _home_banks(self, rows):
        c = getattr(self, '_home_banks_cache', None)
        if c and c[0] is rows:
            return c[1]
        ids = {m.group(1) for m in map(HOME_BANK.match, rows) if m}
        self._home_banks_cache = (rows, ids)
        return ids

    def home_has_voice(self, hid, rows=None):
        return str(hid) in self._home_banks(rows or self._rows())

    def home_voice_borrow(self, a, b, rows=None):
        """主页插画 a 显示成 b 时，要不要借用 b 的语音包：a 自己没有语音包、b 有。"""
        rows = rows or self._rows()
        banks = self._home_banks(rows)
        a, b = str(a), str(b)
        return (a.isdigit() and b.isdigit() and HOME_PREFAB + a in rows and HOME_PREFAB + b in rows
                and a not in banks and b in banks)

    def home_voice_map(self, swaps, rows=None):
        """方案里要借用来源语音包的主页插画：{原插画 ID: 来源插画 ID}。手机国际服改不了游戏代码，返回空。"""
        if not getattr(self, '_can_card_art', lambda: True)():
            return {}
        rows = rows or self._rows()
        out = {}
        for a, b, parts in self._mod_effective(swap_list(swaps), rows):
            if parts == SLEEVE_PARTS or str(b).startswith(thirdmod.MOD_PREFIX) or not wants(parts, 'home'):
                continue
            hb = b if parts == ('home',) else (self._home_source(rows, b) or b)
            if self.home_voice_borrow(a, hb, rows):
                out[a] = hb
        return out

    def _rewrite_home_voice(self, mm, swaps):
        hv = self.home_voice_map(swaps)
        if not hv:
            return 0
        mpt = mm.table('StarterCardIdMapper')
        by = {r[0]: r for r in mpt}
        n = 0
        for a, b in hv.items():
            a, b = int(a), int(b)
            if a in by and by[a][1] == b:
                continue
            row = list(next(iter(by.values()))) if by else [0, 0]
            row[0], row[1] = a, b
            by[a] = row
            n += 1
        if n:
            mm.set_table('StarterCardIdMapper', sorted(by.values(), key=lambda r: r[0]), high=True)
        return n

    def home_list(self):
        """所有主页插画：[{id, name, downloaded}]。ID 有三类：和主战者皮肤同号的、卡牌风格同号的、活动/幻境的。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        _, home_by_id = self._asset_index(rows)
        out = []
        for r in mm.table('HomeIllustrationMaster'):
            hid = str(r[0])
            need = home_by_id.get(hid, ())
            out.append({'id': hid, 'name': lab.get(f'HomeIllustrationName_{hid}') or hid,
                        'voice': self.home_has_voice(hid, rows),
                        'downloaded': bool(need) and all(self._file_ok(rows[n]) for n in need)})
        return out

    # ---------- 卡背中文名 ----------
    # 二代主数据 Sleeve 表的名字（SN_ 后面）大多是日文（卡牌风格卡背直接用日文卡名），文本表里也查不到 SN_ 键。
    # 2026-12-04 有些卡背是日文名，尽量换成中文。只翻含假名的名字（本来就是中文的不动），按这个顺序找：
    #   1. 文本表 ENT_<卡背编号>（编号会和别的东西撞号，格式对不上的不要）；
    #   2. 卡背编号 ÷10 = 卡牌编号 → CN_<基础卡>_2（联动/异画的别名）、CN_<基础卡>（同样要格式对得上：
    #      直接用 ÷10 会配错，比如「ハルウララ」配成了「叮当天使·莉亚」，所以不能无条件用）；
    #   3. 去掉后缀（進化後、カードスタイル、プレミアム、対峙イラスト……）后按日文本名找：同名卡背 / 纹章、异画卡表 /
    #      主战者的中文名；
    #   4. 拆开「称号・名字」：名字查中文，称号在文本表里找「xx·名字」里字面最像的；其余片段按词表翻。
    #   都翻不出来（还剩假名）就保留日文。
    SLEEVE_SUFFIX = [('（カードスタイル）', '（卡牌风格）'), ('(カードスタイル)', '（卡牌风格）'),
                     ('(カードスタイル）', '（卡牌风格）'), ('_カードスタイル', '（卡牌风格）'), ('_進化後', '（进化后）'),
                     ('（進化後）', '（进化后）'), ('（進化前）', ''), ('_イラスト違い', '（异画）'),
                     ('_対峙イラスト', '（对战立绘）'), ('_対峙', '（对战立绘）'), ('_プレミアム', '（豪华）'),
                     (' プレミアム', '（豪华）'), ('_wiz1', '（一代角色）'), ('_ログインボーナス用', '（登录奖励）'),
                     ('ログインボーナス用', '（登录奖励）'), ('_', '')]
    SLEEVE_WORDS = [('スタンダード', '标准'), ('エルフ', '精灵'), ('ロイヤル', '皇家护卫'), ('ウィッチ', '巫师'),
                    ('ドラゴン', '龙族'), ('ナイトメア', '梦魇'), ('ビショップ', '主教'), ('ネメシス', '复仇者'),
                    ('ストーリー報酬スリーブ', '剧情奖励卡背'), ('の誕生日', '生日'), ('夏スリーブ', '夏日卡背'),
                    ('葬送のフリーレン', '葬送的芙莉莲'), ('アニメ', '动画'), ('1期', '第1季'), ('2期', '第2季'),
                    ('ティザー', '预告'), ('六竜イラスト（仮）', '六龙插画'), ('宿命の決戦', '宿命决战'),
                    ('視座の交錯', '视角交错'), ('イラスト', '插画'), ('リンクスメイト', 'LinksMate'),
                    ('レバンガ北海道', 'LEVANGA HOKKAIDO'), ('開幕戦チケット特典', '开幕战门票特典'), ('Kティザー', 'K预告'),
                    ('スウィートタイム', '甜品时刻'), ('甘い誘惑', '甜美诱惑'),
                    ('ゴジラコラボ', '哥斯拉联动'), ('カードスタイルイラスト', '卡牌风格插画'), ('バトルダンジョン', '战斗地城'),
                    ('キングギドラ', '王者基多拉'), ('ゴジラ', '哥斯拉'), ('ル・オー', '龙敖'), ('カードスタイル', '卡牌风格'), ('グランプリ', '大奖赛'),
                    ('_', ' ')]
    # 日文新字体 → 简体，只用来比较「称号」字面像不像
    SLEEVE_KANJI = dict(zip('緑剣術竜義槍戦贖終師継顕絶歌導弾騎団撃闘魔従霊祈誰為拳乃霧', '绿剑术龙义枪战赎终师继显绝歌导弹骑团击斗魔从灵祈谁为拳乃雾'))

    def _sleeve_cn_names(self, rows, mm, sleeves):
        """{卡背编号: 中文名}，找不到的不在里面。sleeves：Sleeve 表的行。"""
        import re as _re
        kana = _re.compile('[぀-ヿ]')
        lab, _ = self._labels(rows)
        try:
            cm = {r[0]: r for r in mm.table('CardMaster')}
        except Exception:
            cm = {}

        def shape_ok(jp, cn):
            """日文和候选中文的格式对得上：不是纯英文；「称号・名字」对「称号·名字」，没有「・」的对没有「·」的。"""
            if not cn or not isinstance(cn, str) or '\n' in cn or _re.fullmatch('[\x00-\x7f]+', cn):
                return False
            jp = jp.replace('＝', '・')                  # マリア＝マリス → 玛莉亚·玛丽丝
            return ('・' in jp) == ('·' in cn)

        def card_cn(c, jp):
            r = cm.get(c)
            if not r:
                return None
            for k in (f'CN_{r[1]}_2', f'CN_{r[1]}'):
                v = lab.get(k)
                if shape_ok(jp, v):
                    return str(v)
            return None

        def ent(key, jp):
            v = lab.get(f'ENT_{key}')
            return str(v) if shape_ok(jp, v) else None

        def strip(nm):
            base, tail = nm.strip(), ''
            changed = True
            while changed:
                changed = False
                for jp, zh in self.SLEEVE_SUFFIX:
                    if base.endswith(jp) and len(base) > len(jp):
                        base, tail = base[:-len(jp)].strip(), zh + tail
                        changed = True
            return base, tail

        jp2cn = {}
        for t, ki, ni, div in (('EmblemMaster', 0, 2, 10), ('HighPremiumCard', 0, 1, 1)):
            try:
                for r in mm.table(t):
                    nm = r[ni]
                    if isinstance(nm, str) and kana.search(nm) and nm not in jp2cn:
                        cn = ent(r[ki], nm) or card_cn(int(r[ki]) // div, nm)
                        if cn:
                            jp2cn[nm] = cn
            except Exception:
                errlog.note()
        try:
            for s in self.catalogue():
                if s.get('nameJp') and s.get('name') and kana.search(s['nameJp']):
                    jp2cn.setdefault(s['nameJp'], s['name'])
        except Exception:
            errlog.note()
        for jp, cn in list(jp2cn.items()):           # 「称号・名字」→ 也记下名字本身
            j, c = jp.replace('＝', '・'), cn
            if '・' in j and '·' in c:
                jp2cn.setdefault(j.rsplit('・', 1)[1], c.rsplit('·', 1)[1])
        tails = {}                                  # 名字 → 文本表里所有「称号·名字」
        for v in lab.values():
            if isinstance(v, str) and '·' in v and '\n' not in v and len(v) < 30 and '：' not in v:
                tails.setdefault(v.rsplit('·', 1)[1], set()).add(v)

        def likeness(a, b):
            a = ''.join(self.SLEEVE_KANJI.get(ch, ch) for ch in a)
            return len(set(a) & set(b)) - (0 if a[:1] == b[:1] else 0.5)

        def piece(t):
            """一个片段：整段查表 →「称号・名字」→ 片段里的已知名字和词表。"""
            if t in jp2cn:
                return jp2cn[t]
            words = dict(self.SLEEVE_WORDS)
            if t in words:
                return words[t]
            if '・' in t:
                title, name = t.rsplit('・', 1)
                cn_name = jp2cn.get(name)
                if cn_name:
                    t0 = self.SLEEVE_KANJI.get(title[:1], title[:1])     # 同分时选含日文称号第一个字的（究明 → 深究，不是探明）
                    best = max(sorted(tails.get(cn_name, ())),
                               key=lambda v: (likeness(title, v.rsplit('·', 1)[0]), t0 in v, -len(v)), default=None)
                    if best and likeness(title, best.rsplit('·', 1)[0]) >= 1:
                        return best
            for a, b in self.SLEEVE_WORDS:
                t = t.replace(a, b)
            for jp, zh in sorted(jp2cn.items(), key=lambda x: -len(x[0])):
                if len(jp) >= 2 and jp in t:
                    t = t.replace(jp, zh)
            return t

        out, pending = {}, []
        for r in sleeves:
            sid = str(r[0])
            nm = str(r[1] or '')
            nm = nm[3:] if nm.startswith('SN_') else nm
            if not kana.search(nm):
                continue                                # 本来就是中文 / 英文名，不动
            base, tail = strip(nm)
            cn = ent(sid, base) or (card_cn(int(sid) // 10, base) if sid.isdigit() else None)
            if cn:
                out[sid] = cn + tail
                jp2cn.setdefault(base, cn)
            else:
                pending.append((sid, base, tail))
        for sid, base, tail in pending:
            parts = _re.split('(＆|&| |_)', base)
            cn = ''.join(piece(p) if p not in ('＆', '&', ' ', '_') else {'＆': '&', '_': ' '}.get(p, p) for p in parts)
            cn = cn.replace('・', '·').replace('＝', '·')
            if not kana.search(cn):
                out[sid] = cn.strip() + tail
        return out

    def sleeve_list(self):
        """所有二代卡背：[{id, name, anim（动态卡背）, cat（分类名）, downloaded}]。
        主数据 Sleeve 表：[0]ID [1]名字（SN_ 开头，后面就是显示的名字）[2]资源名 sleeve_<ID> [3]分类 [4]动态卡背。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        table = mm.table('Sleeve')
        try:
            cn = self._sleeve_cn_names(rows, mm, table)
        except Exception:
            cn = {}
        out = []
        for r in table:
            sid = str(r[0])
            n = f'Sleeve/Materials/sleeve_{sid}_M'
            if n not in rows:
                continue
            jp = str(r[1] or '')
            jp = jp[3:] if jp.startswith('SN_') else jp
            name = cn.get(sid) or lab.get(str(r[1] or '')) or jp or sid
            out.append({'id': sid, 'name': str(name), 'nameJp': jp if jp != name else '',
                        'anim': bool(r[4]) if len(r) > 4 else False,
                        'cat': str(lab.get(f'FilterCategoryText_{r[3]}', '')) if len(r) > 3 else '',
                        'downloaded': self._file_ok(rows[n])})
        if self.sleeve1:
            out += self.sleeve1.listing()
        out += self.sleeve_mods()
        return out

    def sleeve_mods(self):
        """导入的卡背 Mod（只能当来源）：[{id: mod:m_xxx, name, cat, anim, downloaded, mod, thumbUrl}]。"""
        out = []
        for m in thirdmod.list_mods(self.mods_dir):
            got = thirdmod.sleeve_asset(m)
            if not got:
                continue
            out.append({'id': thirdmod.MOD_PREFIX + m['id'], 'name': m.get('name') or m['id'],
                        'cat': '卡背 Mod' + (f' · {m["author"]}' if m.get('author') else ''),
                        'anim': bool((m.get('sleeve') or {}).get('anim')), 'downloaded': True, 'mod': True,
                        'thumbUrl': f'/img/mod/{m["id"]}' if m.get('thumb') else ''})
        return out

    def sleeve_level(self, b):
        """来源卡背 b（c1_编号）的特效亮度；静态的、没调过的是 100。"""
        fx = self.sleeve1.fx(b) if self.sleeve1 and sleeve1.is_classic(b) else None
        return sleeve1.norm_level((self.sleeve_fx or {}).get(str(b), 100)) if fx else 100

    def sleeve_fx_effective(self, swaps):
        """方案里用到的特效亮度 {目标卡背: 百分数}（只含不是 100 的），存进状态、判断要不要重新替换用。"""
        lv = {str(a): self.sleeve_level(b) for a, b, parts in swap_list(swaps) if parts == SLEEVE_PARTS}
        return {a: v for a, v in lv.items() if v != 100}

    def applied_sleeve_fx(self):
        return dict(self.state.get('sleeve_fx') or {})

    def _sleeve_fx_plan(self, fx, rows):
        """一代豪华卡背用到的特效贴图怎么放进二代包：二代有同名闪卡贴图（Card/Common/Foil/Textures/）就并进那个包直接用，
        没有就借一个小的闪卡贴图包当载体、把一代贴图画进去。返回 ({一代贴图名: (二代贴图名, 是否载体)}, [要并进来的包])。"""
        pre = 'Card/Common/Foil/Textures/'
        need = sleeve1.fx_textures(fx)
        spare = sorted((n for n in rows if n.startswith(pre) and n[len(pre):] not in need and self._file_ok(rows[n])),
                       key=lambda n: rows[n]['l'])
        spec, merge = {}, []
        for name in need:
            n = pre + name
            if n in rows and self._file_ok(rows[n]):
                spec[name] = (name, False)
            elif spare:
                n = spare.pop(0)
                spec[name] = (n[len(pre):], True)
            else:
                continue
            merge.append(n)
        return spec, merge

    def _sleeve_template(self, a, rows, anim=False):
        """一代卡背画到目标 a 上时用哪个卡背的材质包当底子：a 是静态卡背、主贴图在包里就用它自己；
        否则（动态卡背有遮罩/光效；240000001 的主贴图在外部包）借一个已下载的普通静态卡背。
        anim：一代豪华卡背（有动态效果）要动态卡背当底子：a 是动态的就用它自己，否则借一个。"""
        want_anim = anim
        ver = rows[MASTER_NAME]['h']                    # 游戏更新加了新卡背，主数据就换了
        got, anim_of = getattr(self, '_sleeve_anim', None) or ('', {})
        if got != ver:
            anim_of = {}
            try:
                mm = MasterMemory(self._read_orig(rows[MASTER_NAME]))
                anim_of = {str(r[0]): bool(r[4]) if len(r) > 4 else False for r in mm.table('Sleeve')}
                self._sleeve_anim = ver, anim_of
            except Exception:
                errlog.note()                           # 没读出来就不记，下次再读
        ext = lambda i: f'Assets/_Wizard2Resources/Sleeve/Textures/sleeve_{i}' in rows  # noqa: E731
        want = bool(want_anim)
        if bool(anim_of.get(str(a))) == want and not ext(a):
            return str(a)
        for i in sorted(anim_of, key=lambda x: int(x) if x.isdigit() else 0):
            n = f'Sleeve/Materials/sleeve_{i}_M'
            if bool(anim_of[i]) == want and not ext(i) and n in rows and self._file_ok(rows[n]):
                return i
        return str(a)

    def avatar_models(self):
        """乐园小人：每个部位槽位可选的模型名（来自 master 表，只读原始数据）。"""
        out = []
        mm = self._master()
        for slot, label, table in self.AVATAR_SLOTS:
            if table not in mm.header:
                continue
            models = []
            for r in mm.table(table):
                if len(r) > 1 and isinstance(r[1], str) and r[1] not in models:
                    models.append(r[1])
            out.append({'slot': slot, 'label': label, 'table': table, 'models': models})
        return out

    def _stage_camera(self, rows, sid, scene):
        """这个场地的战场相机：有预设（国服）就读预设，没有（国际服）用固定数值。返回 (世界变换, 视角, 近裁剪面)。"""
        ov = stagemod.field_override(scene)
        row = rows.get(stagemod.CAMERA.format(sid))
        plain = self._read_orig(row) if row is not None else None
        return stagemod.camera_world(plain, ov) if plain else stagemod.camera_fixed(ov)

    def _stage_files(self, rows, files, groups, stats, report, progress=None, total=1):
        """战场背景：两个对战场景（铺满：原场景全关、换成围着镜头的面片；中间一块：加一块面片）+ 低画质用的两张 2D 预渲染图。"""
        st = stagemod.norm_stages(self.stages)
        if not st:
            return
        from PIL import Image
        shader_ref = None
        for sid_s, item in st.items():
            sid = item['sid']
            ipath = os.path.join(self.stages_dir, item['file'])
            if not os.path.isfile(ipath):
                report.append(f'战场背景 {sid} 号场地：图片文件不见了，请重新选一次图片')
                stats['failed'] = stats.get('failed', 0) + 1
                self._note_failed(f'stage:{sid_s}', '图片文件不见了，请重新选一次图片')
                continue
            recipe = stagemod.norm_recipe(item)
            names = [(f.format(sid), 'scene') for f in stagemod.SCENES] + [(f.format(sid), 'flat') for f in stagemod.FLATS]
            if any(n in rows and not self._file_ok(rows[n]) for n, _k in names):
                self._inc_note_skip(f'stage:{sid_s}')       # 有没下载的：下载后要重做
            names = [(n, k) for n, k in names if n in rows and self._file_ok(rows[n])]
            if not names:
                report.append(f'战场背景 {sid} 号场地：游戏里还没下载这个场地，跳过')
                continue
            if progress:
                progress(max(0, total - 1), total, f'正在生成 {sid} 号场地的战场背景…')
            img, cam, face_cache, done, scenes = None, None, {}, 0, 0
            for n, kind in names:
                self._cancel_point()
                dst = rows[n]
                key = hashlib.sha1('\0'.join([FIT_CACHE_VER, stagemod.VER, n, dst['h'], str(dst['l']), item['sha1'],
                                              self._base_sig(dst),
                                              rows.get(stagemod.SHADER, {}).get('h', ''),
                                              rows.get(stagemod.CAMERA.format(sid), {}).get('h', ''),
                                              json.dumps(recipe, sort_keys=True), 'grow' if self.allow_grow else ''])
                                   .encode()).hexdigest()
                res = self._cache_get(key)
                generated = res is None
                if generated:
                    notes = []
                    try:
                        data_a = self._read_orig(dst)
                        if not data_a:
                            raise RuntimeError('读不到原文件')
                        if img is None:
                            with Image.open(ipath) as im:
                                img = memuse.to_mode(im, 'RGBA' if im.mode == 'RGBA' and stagemod.is_panel(recipe) else 'RGB')
                        if kind == 'scene':
                            if cam is None:             # 2026-12-13 起按场景给的实际镜头算（芙莉莲 502 等场地和预制体不一样）
                                cam = self._stage_camera(rows, sid, data_a)
                            if shader_ref is None:
                                shader_ref = stagemod.find_shader(self._read_orig(rows[stagemod.SHADER]),
                                                                  stagemod.PANEL_SHADER)
                        if kind == 'scene' and stagemod.is_panel(recipe):
                            # 中间一块（2026-12-13）：原场景不动，加一块正对战场相机的面片
                            out = stagemod.add_panel(data_a, img, cam[0], cam[1], cam[2], shader_ref, recipe,
                                                     cancel=self._apply_cancel)
                            fitted = fit_size('bundle', out, dst['l'], self.allow_grow)
                            if fitted is None:
                                notes.append(f'战场背景 {sid} 号场地：{short(n)} 改完比原文件大，'
                                             '要在设置里打开「允许写入比原文件大的文件」')
                        elif kind == 'scene':
                            src = stagemod.crop(img, self.STAGE_ASPECT, recipe)
                            fitted = None
                            for size in ((None,) if self.allow_grow else (2048, 1024)):
                                with memuse.gate.room(2.0, check=self._cancel_point):
                                    out = stagemod.rebuild_scene(data_a, src, cam[0], cam[1], shader_ref, size,
                                                                 face_cache=face_cache, cancel=self._apply_cancel)
                                memuse.done(memuse.STEP)         # 一个场景解开有几百 MB，做完马上还回去
                                fitted = fit_size('bundle', out, dst['l'], self.allow_grow)
                                if fitted is not None:
                                    break
                            if fitted is None:
                                notes.append(f'战场背景 {sid} 号场地：{short(n)} 改完比原文件大，'
                                             '要在设置里打开「允许写入比原文件大的文件」')
                        else:
                            t = next(o.read() for o in UnityPy.load(data_a).objects if o.type.name == 'Texture2D')
                            if stagemod.is_panel(recipe):
                                src = stagemod.compose_flat(t.image, img, recipe)   # 原图中间叠上这块
                            else:
                                src = stagemod.crop(img, t.m_Width / max(1, t.m_Height), recipe)
                            fitted = self._fit_custom_card_bundle(data_a, src.convert('RGBA'), 'cover', dst['l'],
                                                                  (0.5, 0.5), n, notes)
                        if fitted is not None and len(fitted) > dst['l']:
                            notes.append(f'战场背景 {sid} 号场地：{short(n)} 比原文件大'
                                         f'（{len(fitted) >> 10} KB，原 {dst["l"] >> 10} KB），直接写入')
                        res = (fitted, notes, {} if fitted is not None else {'too_big': 1})
                        self._cache_put(key, res)
                    except Cancelled:
                        raise
                    except Exception as ex:
                        import traceback
                        print(f'[战场背景] {n} 失败：\n' + traceback.format_exc(), flush=True)
                        res = (None, notes + [f'战场背景 {sid} 号场地：{short(n)} 失败（{ex}）'], {'failed': 1})
                fitted, notes, add = res
                report.extend(notes)
                for sk, v in add.items():
                    stats[sk] = stats.get(sk, 0) + v
                if fitted is None:
                    self._note_failed(f'stage:{sid_s}', notes[-1] if notes else short(n))
                if fitted is not None:
                    files[dst['h']] = (n, xor_file(fitted, dst['e']))
                    groups[dst['h']] = f'stage:{sid_s}'
                    done += 1
                    scenes += kind == 'scene'
                data_a = src = out = t = fitted = res = None      # 这一项的大图都放掉再做下一项
                if generated:   # 缓存命中只读 bytes，没有需要强制回收的 Unity 场景对象
                    memuse.done(memuse.STEP)
            if scenes:
                report.append(f'战场背景：{sid} 号场地换成了自定义图片（{done} 个文件）')
            elif done:
                report.append(f'战场背景：{sid} 号场地只换了低画质用的图，对战场景没换成')

    def scenes_downloaded(self, rows=None):
        """已经下载、能当来源的场景编号（两个 _Reduction 场景都在）。"""
        rows = rows if rows is not None else self._rows()
        c = getattr(self, '_scene_rows', None)
        if not c or c[0] is not rows:          # 界面每秒要用，几万条资源名只在索引换了以后重新挑一遍；下载没下载每次都看
            found = {}
            for n in rows:
                if n.startswith('Scenes/BGb') and n.endswith('_FullBake_Reduction'):
                    t = n[len('Scenes/BGb'):-len('_FullBake_Reduction')]
                    if t.isdigit() and all(f.format(int(t)) in rows for f in stagemod.SCENES):
                        found[int(t)] = [rows[f.format(int(t))] for f in stagemod.SCENES]
            c = self._scene_rows = (rows, found)
        return {t for t, rs in c[1].items() if all(self._file_ok(r) for r in rs)}

    def stage_swaps_effective(self):
        """替换时真正会写进去的场景互换（来源场景已下载的；读不到资源索引时按配置）。"""
        sw = stagemod.norm_stage_swaps(self.stage_swaps)
        if not sw:
            return {}
        try:
            ok = self.scenes_downloaded()
        except Exception:
            return sw
        return {k: v for k, v in sw.items() if v['scene'] in ok}
