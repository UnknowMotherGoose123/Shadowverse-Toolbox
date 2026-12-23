"""SkinSwapper 的一部分：原版备份（卸载重装也不丢的另一份）和还原。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from . import errlog
from .core_base import (content_name, gamefs, hotfix, json, MIRROR_STATE, os, parkpatch, re, sha1, titlescreen)


class BackupMixin:
    # ------------------------------------------------------------ 卸载重装也不丢的备份（手机版）
    # 手机版的配置、备份都在 App 自己的目录里，卸载 App 会被系统删掉：新装的 App 不知道游戏文件被改过，
    # 把改过的文件当原版读（皮肤列表出现重复的图），也没法还原。所以每份备份和状态再存一份到
    # 游戏数据目录旁边（MIRROR 给出，经游戏文件的读写通道）：卸载工具不会删它，卸载游戏时跟着删。
    # 备份文件按原文件的名字存，游戏索引里的名字就是原文件内容的 MD5（base32），所以不需要别的记录也能自证是原版。
    def _mirror_put(self, h, data):
        if self.mirror_dir:
            try:
                gamefs.FS.makedirs(self.mirror_dir)
                gamefs.FS.write_atomic(f'{self.mirror_dir}/{h}', data)
            except Exception as ex:
                self.log(f'保留备份失败（{h}）：{ex}')

    def _mirror_drop(self, h):
        if self.mirror_dir:
            try:
                gamefs.FS.remove(f'{self.mirror_dir}/{h}')
            except Exception:
                errlog.note()

    def _fill_mirror(self, names):
        """已有备份却没有「卸载保留」副本的（保留功能加上之前建的备份）补一份，免得卸载重装工具后原版丢了
        （2026-12-18 手机体检包：43 个改过的文件只接回 39 份，主数据原版就在丢的里面）。"""
        have = set(names or ())
        n = 0
        for h in list((self.state.get('files') or {})):
            bp = self._backup_path(h)
            if h in have or not self._backup_ok(h, self.state['files'][h]):
                continue
            with open(bp, 'rb') as fp:
                self._mirror_put(h, fp.read())
            n += 1
        if n:
            self.log(f'补存了 {n} 份原版备份的保留副本（卸载重装工具也不会丢）', 'debug')
        return n

    def _adopt_mirror(self):
        """启动时：本地没有记录、但保留的备份还在的改动，接回来（本地补上备份和记录）。返回接回了几个文件。"""
        names = gamefs.FS.listdir(self.mirror_dir)
        self._fill_mirror(names)
        if not names:
            return 0
        if not self.state.get('files') and MIRROR_STATE in names:
            try:
                st = json.loads(gamefs.FS.read(f'{self.mirror_dir}/{MIRROR_STATE}').decode('utf-8'))
                if st.get('engine') == 'inplace':
                    self.state = st
            except Exception:
                errlog.note()
        files = self.state.setdefault('files', {})
        by_h = None
        n = 0
        os.makedirs(self.backup_dir, exist_ok=True)
        for h in names:
            if not re.fullmatch(r'[A-Z2-7]{26}', h):
                continue
            mp, p, bp = f'{self.mirror_dir}/{h}', self._path(h), self._backup_path(h)
            if h in files and os.path.exists(bp):
                continue
            if by_h is None:
                try:
                    by_h = {r['h']: (name, r) for name, r in self._rows().items()}
                except Exception:
                    break
            hit = by_h.get(h)
            if not hit:
                continue                              # 索引里已经没有这个资源（游戏更新换掉了），用不上
            name, row = hit
            try:
                cur = self._read_game(p)
            except OSError:
                continue                              # 暂时读不了：看不出是不是原版，保留的备份先留着
            # 原版核对用 _verify：主数据、语音、视频不按内容命名，只能比校验值。以前一律比 content_name，
            # 主数据的保留副本永远被当成「不完整」跳过（2026-12-18 手机体检包：43 个只接回 39 个，主数据原版没接回来）
            if cur is None or self._verify(row, cur):
                if h not in files:
                    self._mirror_drop(h)              # 游戏文件已经是原版（游戏重新下载过）或没了：保留的备份没用了
                continue
            try:
                orig = gamefs.FS.read(mp)
            except OSError:
                continue
            if not self._verify(row, orig):
                continue                              # 备份本身不完整，不能用
            self._write_backup(bp, orig)
            if h not in files:
                files[h] = {'name': name, 'new': sha1(cur)}
            n += 1
        if n:
            self._save_state()
            self.log(f'找回了卸载前保留的 {n} 份原版备份：皮肤列表显示原版，「全部还原」也能把它们还原')
        return n

    def repair_state(self):
        """替换记录坏了：对照备份目录和游戏里现在的文件，把「哪些是工具改过的」补全（2026-12-22）。
        备份只在写游戏文件前才建，所以有备份、游戏里又不是原版的，就是工具写的。返回这样的文件有几个。"""
        why, old = self.state_broken, self.state.get('files') or {}
        by_h = {r['h']: (name, r) for name, r in self._rows().items()}
        try:
            names = [h for h in os.listdir(self.backup_dir) if re.fullmatch(r'[A-Z2-7]{26}', h)]
        except OSError:
            names = []
        files = {}
        for h in dict.fromkeys(list(old) + names):
            rec, (name, row), bp = old.get(h), by_h.get(h, ('', None)), self._backup_path(h)
            cur = self._read_game(self._path(h))             # 被占用读不了的抛出去：不能漏掉一个就算修好
            if cur is None or (row and self._verify(row, cur)):
                continue                                     # 没了，或者已经是原版
            if not os.path.isfile(bp):
                if rec:
                    files[h] = rec
                continue
            with open(bp, 'rb') as fp:
                raw = fp.read()
            if cur == raw:
                continue
            new = sha1(cur)
            if rec and rec.get('new') == new:
                files[h] = rec
                continue
            files[h] = {'name': name or (rec or {}).get('name') or '', 'new': new}
            if row and len(raw) != row['l'] and (len(raw) >= row['l'] or self._foreign_check(row, raw) is not None):
                files[h]['foreign'] = True                   # 底子是别的 Mod 改过的，见 _make_backup
            if row and len(cur) != row['l']:
                files[h]['size'] = len(cur)
        self.state['files'] = files
        self.state['inc_dirty'] = True                       # 设置记录可能是旧的：下次替换整套重做
        self.state.pop('fp', None)
        self._save_state()
        self.log(f'工具的替换记录读不了（{why}），已经对照备份重新核对：游戏里有 {len(files)} 个文件是工具改过的。'
                 '请退出游戏后点一次「全部重新替换」（不想要了就点「全部还原」）。坏掉的那份另存在工具的数据目录里', 'warn')
        return len(files)

    def untracked_changes(self, rows=None):
        """被改过、但工具既没有记录也没有备份的皮肤缩略图（多半是卸载了旧版工具）。返回 [(皮肤 ID, 资源名)]。
        只查缩略图（每个皮肤一张，很快）：它们被改过，皮肤列表就会显示错的图。"""
        rows = rows or self._rows()
        tracked = set(self.state.get('files', {}))
        out = []
        for name, r in rows.items():
            m = re.fullmatch(r'UI/LeaderSkinThumbnail/utx_base_leaderskin_thumbnail_(\d+)', name)
            if not m or r['h'] in tracked or not self._file_ok(r):
                continue
            try:
                if content_name(gamefs.FS.read(self._path(r['h']))) != r['h']:
                    out.append((m.group(1), name))
            except OSError:
                pass
        return out

    # ------------------------------------------------------------ revert
    def revert_all(self):
        """把本工具改过的缓存文件原样拷回。被游戏重新下载/更新过的文件不动。"""
        self._wait_precompute(None)
        with self._io_lock, gamefs.buffered():      # 游戏代码文件改好几遍只写一次
            return self._revert_locked()

    def _revert_locked(self):
        reverted, skipped, left, busy = 0, 0, {}, 0
        files = dict(self.state.get('files', {}))
        for (h, rec), got in zip(files.items(), self._put_back(files.items())):
            p, bp = self._path(h), self._backup_path(h)
            if got == 'back':
                reverted += 1
            elif got == 'busy':                          # 读不了：不知道是不是自己写的那份，备份和记录都留着，下次再还原
                self.log(f'{rec.get("name") or h} 正被别的程序占用，读不了，这个文件没还原（备份留着，可以再点一次「全部还原」）', 'warn')
                left[h] = rec
                busy += 1
                continue
            elif got == 'bad':
                if not self._recover_backup(h, rec):     # 备份丢了、不完整：先从官方取回原版
                    # 记录要留着：删掉的话工具以后认不出这是自己改的，会把它当原版备份（2026-12-19）
                    self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，也没能从官方取回，这个文件没还原', 'warn')
                    left[h] = rec
                    continue
                self._restore_file(h, rec, p, bp)
                reverted += 1
            else:
                skipped += 1                             # 被游戏更新过、已经没了的不动
            if os.path.exists(bp):
                os.remove(bp)
            self._mirror_drop(h)
        if self.state.get('hotfix'):
            reverted += self._code_patch().revert(self.state['hotfix'])
        if not self.is_intl():
            try:
                reverted += parkpatch.revert(self.data_dir)
            except Exception:
                errlog.note()
            self._phone_sync()
        title_left = False
        try:
            if titlescreen.revert_custom(self.data_dir, self.title_backup_dir()):
                reverted += 1
        except Exception as ex:
            title_left = True
            self.log(f'登录界面：放回原版画面失败（{ex}），备份留着，可以再点一次「全部还原」', 'warn')
        try:
            # 旧版（v2.3.4）先打异画补丁、后开 120 帧时，还原会把判断高级异画的入口弄坏（游戏打开牌组/手牌卡死），
            # 没有记录也查一遍所有代码副本，坏了就指回原版
            for p in hotfix.repair(self.data_dir):
                self.log(f'已修复游戏代码 {p}：判断高级异画的函数入口损坏（会导致打开牌组/手牌时卡死）')
        except Exception:
            errlog.note()
        self.state = {'engine': 'inplace', 'files': left, 'applied': []}
        if title_left:
            self.state['title_left'] = True
        self.last_unreverted = len(left) + title_left
        self.last_busy = busy + title_left            # 其中有几个是被占用、写不进去（不是备份丢了）
        self._save_state()
        return reverted, skipped

    @property
    def frame_gold(self):
        """选了要暗金框的卡没有（原来是一个总开关，2026-12-07 改成逐张选）。"""
        return bool(self.frame_gold_cards)
