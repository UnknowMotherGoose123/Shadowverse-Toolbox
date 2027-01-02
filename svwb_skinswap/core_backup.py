"""SkinSwapper 的一部分：原版备份（卸载重装也不丢的另一份）和还原。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from . import errlog
from .core_base import (check_state_schema, checksum, content_name, gamefs, hotfix, json, MIRROR_STATE, MASTER_NAME, os, parkpatch, re,
    sha1, StateNewer, titlescreen)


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
                    self.state = check_state_schema(st)
            except StateNewer:                  # 当成没有记录的话，改过的文件会被当成原版存成备份
                raise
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
            known = h in files
            if known and os.path.exists(bp):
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
                orig = gamefs.FS.read(mp)
                cur = None if known else self._read_game(p)
            except OSError:
                continue                              # 暂时读不了：看不出是不是原版，保留的备份先留着
            if not known and (cur is None or cur == orig or self._is_official(row, cur)):
                self._mirror_drop(h)                  # 游戏文件已经是原版（游戏重新下载过）或没了：保留的备份没用了
                continue
            # 原版核对用 _verify：主数据、语音、视频不按内容命名，只能比校验值。以前一律比 content_name，
            # 主数据的保留副本永远被当成「不完整」跳过（2026-12-18 手机体检包：43 个只接回 39 个，主数据原版没接回来）
            if not (self._content_ok(row, orig) if known else self._verify(row, orig)):
                continue                              # 备份本身不完整，不能用
            self._write_backup(bp, orig)
            if not known:
                rec = {'name': name, 'new': sha1(cur)}
                if len(cur) != row['l']:
                    rec['size'] = len(cur)
                files[h] = rec
                self.state['inc_dirty'] = True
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
            rec = self._own_change(h, old.get(h), *by_h.get(h, ('', None)))
            if rec:
                files[h] = rec
        self.state['files'] = files
        self.state['inc_dirty'] = True                       # 设置记录可能是旧的：下次替换整套重做
        self.state.pop('fp', None)
        self._save_state()
        self.log(f'工具的替换记录读不了（{why}），已经对照备份重新核对：游戏里有 {len(files)} 个文件是工具改过的。'
                 '请退出游戏后点一次「全部重新替换」（不想要了就点「全部还原」）。坏掉的那份另存在工具的数据目录里', 'warn')
        return len(files)

    @staticmethod
    def _is_official(row, raw):
        """能确定是官方原版。语音、视频不能靠校验值：工具写语音包时把校验值也做成了和原版一样的（2026-12-25），要和备份比。"""
        return content_name(raw) == row['h'] or (row['n'] == MASTER_NAME and checksum(raw) == row['c'])

    def _own_change(self, h, rec, name, row):
        """对照备份看游戏里的这个文件是不是工具改过的：是就返回它的记录，已经是原版或没了返回 None。
        rec：原来的记录（可能没有）。文件被占用读不了的抛 OSError。"""
        bp, cur = self._backup_path(h), self._read_game(self._path(h))
        if cur is None:
            return None
        raw = None
        if os.path.isfile(bp):
            with open(bp, 'rb') as fp:
                raw = fp.read()
        if cur == raw:
            return None
        new = sha1(cur)
        if rec and rec.get('new') == new:
            return rec
        if row and (self._is_official(row, cur) or (raw is None and self._verify(row, cur))):
            return None
        if raw is None:
            return rec
        out = {'name': name or (rec or {}).get('name') or '', 'new': new}
        if row and len(raw) != row['l'] and (len(raw) >= row['l'] or self._foreign_check(row, raw) is not None):
            out['foreign'] = True                            # 底子是别的 Mod 改过的，见 _make_backup
        if row and len(cur) != row['l']:
            out['size'] = len(cur)
        return out

    def _claim_unfinished(self):
        """上次替换写到一半被关掉（断电、强行结束）：文件已经写进游戏，记录里却没有它，或者还是再上一次的内容。
        还原和替换之前对照备份把记录补对。不然没记录的「全部还原」会漏掉还显示成功；记录对不上的会当成游戏更新过，
        连备份一起删掉，原版就找不回来了（2026-12-24）。返回补了几个。"""
        if not self.state.get('inc_dirty'):
            return 0
        files = self.state.setdefault('files', {})
        try:
            names = [h for h in os.listdir(self.backup_dir) if re.fullmatch(r'[A-Z2-7]{26}', h)]
        except FileNotFoundError:
            return 0
        same = {h for h, rec in files.items() if rec.get('stat') and list(gamefs.FS.stat_key(self._path(h)) or []) == list(rec['stat'])}
        names = [h for h in names if h not in same]
        if not names:
            return 0
        by_h = {r['h']: (name, r) for name, r in self._rows().items()}
        n = 0
        for h in names:
            old = files.get(h)
            try:
                rec = self._own_change(h, old, *by_h.get(h, ('', None)))
            except OSError as ex:
                # 尚未记账的文件无法靠 files 重试，必须保留 inc_dirty，不能进入还原或替换的收尾流程。
                raise OSError(f'无法核对上次中断的替换：{by_h.get(h, (h,))[0] or h} 或备份读不了，请解除占用后重试（{ex}）') from ex
            if rec and rec is not old:
                files[h] = {**{k: v for k, v in (old or {}).items() if k in ('group', 'groups', 'foreign')}, **rec}
                n += 1
        if n:
            self._save_state()
            self.log(f'上次替换没有做完：找到 {n} 个已经写进游戏、还没记对的文件，已经补上记录', 'info')
        return n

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
        res = None
        with self._io_lock:
            try:
                with gamefs.buffered():             # 游戏代码文件改好几遍只写一次
                    res = self._revert_locked()
            except gamefs.FilesBusy as ex:
                if res is None:
                    raise
                self._code_busy.update({p: str(ex) for p in ex.paths})
            self._code_done()
            return res

    def _code_done(self):
        """游戏代码都写回去了：去掉旧的补丁记录。读不了、写不进去的留着记录，算作没还原，下次再点「全部还原」能接着做。"""
        rec = self.state.pop('hotfix_old', None) or {}
        busy, self._code_busy = self._code_busy, {}
        left = {p: rec[p] for p in rec if p in busy}
        if left:
            self.state['hotfix_old'] = left
        lost = self.last_code_lost = self._code_lost(busy)
        if lost:
            self.log('游戏代码里还有卡面异画、主页语音或暗金卡框的补丁，但当时的记录丢了，撤不掉。'
                     '请用游戏启动器（或 Steam、Epic）的修复功能换回原版的游戏代码', 'warn')
        if busy or lost:
            self.state['code_left'] = len(busy) + lost
            self.last_unreverted += len(busy) + lost
            self.last_busy += len(busy)
            for p, why in busy.items():
                self.log(f'游戏代码 {p} 正被别的程序占用，没还原，可以再点一次「全部还原」（{why}）', 'warn')
        self._save_state()

    def _code_lost(self, busy):
        """还原之后，游戏会加载的代码里还带着靠记录才撤得掉的补丁的有几份：2.7.4 及更早的版本中途断电、文件被占用时会丢记录。"""
        try:
            sts = self._code_patch().status(self.data_dir)
            if not self.is_intl():
                sts = hotfix.live_copies(sts)
        except Exception:
            errlog.note()
            return 0
        held = {os.path.normcase(os.path.abspath(p)) for p in busy}
        return sum(1 for st in sts if os.path.normcase(os.path.abspath(st['path'])) not in held and any(st.get(k) == 'patched' for k in ('state', 'home', 'frame_gold')))

    def _revert_code(self, fn, *args):
        """撤一种代码补丁，返回撤了几份；读不了、写不进去的记在 _code_busy。"""
        try:
            return fn(*args)
        except gamefs.FilesBusy as ex:
            self._code_busy.update({p: str(ex) for p in ex.paths})
            return ex.done

    def _revert_locked(self):
        self._code_busy = {}
        self._claim_unfinished()
        healed = self.heal_master()
        if healed == 'foil':
            self.log('主数据里还留着以前替换的卡面异画，也没取到官方原版：还原后这些卡可能只剩卡框。请连上网络后再点一次「全部还原」', 'warn')
        if healed == 'lost':
            self.log('主数据的原版备份是工具改过的，也没取到官方原版：还原后皮肤名字可能还是替换后的。请连上网络后再点一次「全部还原」', 'warn')
        reverted, skipped, left, busy = 0, 0, {}, 0
        files = dict(self.state.get('files', {}))
        for (h, rec), got in zip(files.items(), self._put_back(files.items())):
            p, bp = self._path(h), self._backup_path(h)
            if got == 'bad':
                if not self._recover_backup(h, rec):     # 备份丢了、不完整：先从官方取回原版
                    # 记录要留着：删掉的话工具以后认不出这是自己改的，会把它当原版备份（2026-12-19）
                    self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，也没能从官方取回，这个文件没还原', 'warn')
                    left[h] = rec
                    continue
                got = 'back' if self._restore_file(h, rec, p, bp) else 'busy'
            if got == 'back':
                reverted += 1
            elif got == 'busy':                          # 读不了或写不进去：备份和记录都留着，下次再还原
                self.log(f'{rec.get("name") or h} 正被别的程序占用，这个文件没还原（备份留着，可以再点一次「全部还原」）', 'warn')
                left[h] = rec
                busy += 1
                continue
            else:
                skipped += 1                             # 被游戏更新过、已经没了的不动
            if os.path.exists(bp):
                os.remove(bp)
            self._mirror_drop(h)
        code = self._code_records()
        if not self.is_intl():
            # 国服的闪卡、进化位置、记牌器补丁自己带着标记，没有记录也撤得掉：以前丢了记录的（2026-12-25 前的版本）也能还原
            code = {**{p: [] for p in hotfix.copies(self.data_dir)}, **code}
        if code:
            reverted += self._revert_code(self._code_patch().revert, code)
        if not self.is_intl():
            try:
                reverted += self._revert_code(parkpatch.revert, self.data_dir)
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
        if code:
            self.state['hotfix_old'] = code          # 代码这时可能还在写入缓冲里，写进游戏后由 _code_done 去掉
        if title_left:
            self.state['title_left'] = True
        self.last_unreverted = len(left) + title_left
        self.last_busy = busy + title_left            # 其中有几个是被占用、写不进去（不是备份丢了）
        if isinstance(gamefs.FS, gamefs._WriteBuffer):
            self._save_state()
        else:
            self._code_done()
        return reverted, skipped

    @property
    def frame_gold(self):
        """选了要暗金框的卡没有（原来是一个总开关，2026-12-07 改成逐张选）。"""
        return bool(self.frame_gold_cards)
