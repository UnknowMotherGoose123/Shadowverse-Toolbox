"""界面后台的战场背景和场景互换设置。"""
from .server_base import ApiError, MASTER_NAME, memuse, os, re, SkinSwapper, stagemod


class StageSettings:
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
        if act == 'clear':
            with self.lock:
                self.cfg['stage_swaps'] = {}
                self._save_cfg()
                if self.sw:
                    self._live().stage_swaps = {}
            self.log('已清空全部场景互换', 'info')
            return self.state()
        try:
            t = int(body.get('target'))
        except (TypeError, ValueError):
            raise ApiError('无效的场地编号')
        if act == 'set':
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
        elif act != 'remove':
            raise ApiError(f'未知操作：{act}')
        with self.lock:
            ss = self._stage_swaps()
            if act == 'remove':
                ss.pop(str(t), None)
            elif fields and sc == fields[t][0] and (not bgm or bgm == fields[t][1]):
                ss.pop(str(t), None)            # 换回自己的场景、BGM 也没变：等于取消
            else:
                ss[str(t)] = {'scene': sc, 'bgm': bgm}
            self.cfg['stage_swaps'] = stagemod.norm_stage_swaps(ss)
            self._save_cfg()
            if self.sw:
                self._live().stage_swaps = self._stage_swaps()
            kept = str(t) in self.cfg['stage_swaps']
        if act == 'remove' or not kept:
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
        new_pic = None
        if act == 'set':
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
            new_pic = {'sid': sid, 'file': fname, 'sha1': digest}
        elif act not in ('remove', 'update'):
            raise ApiError(f'未知操作：{act}')
        with self.lock:
            st = self._stages()
            recipe = stagemod.norm_recipe(dict(st.get(k) or {}, **(body.get('recipe') or {})))
            if act == 'remove':
                st.pop(k, None)
            elif act == 'update':
                if k not in st:
                    raise ApiError('这个场地还没有选图片')
                st[k].update(recipe)
            else:
                st[k] = dict(new_pic, **recipe)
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
