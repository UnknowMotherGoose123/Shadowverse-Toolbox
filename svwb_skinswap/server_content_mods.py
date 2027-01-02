"""界面后台的第三方 Mod 的上传、导入和方案管理。"""
from . import errlog
from .server_base import ApiError, find_persistent, os, SkinSwapper, thirdmod, threading
from .server_hooks import game_running


class ModSettings:
    def receive_mod_upload(self, rfile, n, name):
        """手机版选的 Mod 压缩包：边收边写到数据目录再导入，不整个读进内存（2026-12-20；以前转成 base64 发，要占包的 3～4 倍）。"""
        import shutil
        import tempfile
        self._require_game()
        if n > (2 << 30):
            raise ApiError('Mod 压缩包太大（超过 2 GB），请检查是否选错文件', 413)
        os.makedirs(self.data_dir, exist_ok=True)
        try:
            free = shutil.disk_usage(self.data_dir).free
            if n > 0 and free < n + (128 << 20):
                raise ApiError('磁盘剩余空间不足，无法保存 Mod 压缩包', 507)
        except OSError:
            pass
        ext = os.path.splitext(name or '')[1].lower()
        ext = ext if ext in ('.zip', '.7z', '.rar') else ''
        fd, tmp = tempfile.mkstemp(prefix='svmod_up_', suffix=ext or '.zip', dir=self.data_dir)
        try:
            with os.fdopen(fd, 'wb') as fp:
                while n > 0:
                    b = rfile.read(min(4 << 20, n))
                    if not b:
                        raise ApiError('文件没有传完整（连接中断），请重试')
                    fp.write(b)
                    n -= len(b)
            return self.import_mod({'path': tmp, 'name': (name[:-len(ext)] if ext else name) or None})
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
