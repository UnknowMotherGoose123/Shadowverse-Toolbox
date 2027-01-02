"""Backend（界面后台）的一部分：配置和日志、用过的数据目录、游戏目录、国服 / 国际服切换、配置方案（保存 / 载入 / 导入导出）。

2026-12-21 从 server.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 server_base 取；
手机外壳会改写的 game_running / detect_game_dirs 从 server_hooks 取（每次调用都去 server 上找，改写照样生效）。"""
import shutil
from types import SimpleNamespace

from . import errlog, phonedirs, privacy
from .server_base import (ApiError, APP_ID, APP_NAME, CLS_RANK, deque, find_persistent, game_kind, gamefs, hotfix,
    hotfix_intl, json, known_dirs_file, MASTER_NAME, custom_card_paths, norm_custom_cards, norm_faces, norm_foil_scenes, norm_styles,
    note_known_dir, os, other_data_dirs, played_game_dirs, re, same_dir, SkinSwapper, stagemod, swap_list,
    swap_record, sys, thirdmod, threading, time, titlescreen, traceback, trackerwin, VERSION)
from .core_base import (aside_name, CFG_SCHEMA, norm_style_rename, petpatch, read_json, stamped, StateBusy, take_schema)
from .server_hooks import (detect_game_dirs, game_running)


_ID_KEYS = ('card_art', 'card_quiet', 'card_style_keepvoice', 'card_style_facevoice', 'frame_gold_cards', 'card_setfx')
_PAIR_KEYS = ('swaps', 'home_swaps', 'sleeves', 'classic')
_TEXT_KEYS = ('foil_scenes', 'classic_noframe', 'classic_addframe', 'classic_evo1', 'swap_evo1')
_DICT_KEYS = ('ui', 'names', 'card_style', 'card_style_rename', 'classic_adjust', 'sleeve_fx', 'stage_swaps', 'custom_cards', 'stages')


def clean_profile(d):
    """配置方案里类型不对的内容（手改过、文件残缺、别的版本导出的）去掉，别的照用。"""
    def text(x):
        return isinstance(x, (str, int)) and not isinstance(x, bool) and str(x) != ''

    def pair(x):
        return isinstance(x, (list, tuple)) and len(x) >= 2 and text(x[0]) and text(x[1]) and (
            len(x) == 2 or x[2] is None or isinstance(x[2], (list, tuple)))
    out = {}
    for k, v in d.items():
        if k in _DICT_KEYS:
            ok = isinstance(v, dict)
        elif k in _ID_KEYS + _PAIR_KEYS + _TEXT_KEYS + ('mods', 'avatar', 'card_faces'):
            ok = isinstance(v, list)
            if ok and k in _ID_KEYS:
                v = [x for x in v if text(x) and str(x).isdigit()]
            elif ok and k in _PAIR_KEYS:
                v = [x for x in v if pair(x)]
            elif ok and k in _TEXT_KEYS:
                v = [x for x in v if text(x)]
            elif ok and k == 'avatar':
                v = [x for x in v if isinstance(x, (list, tuple)) and len(x) == 3 and all(map(text, x))
                     and re.fullmatch(r'[A-Za-z0-9_]+', str(x[0]).strip())]
            elif ok:
                v = [x for x in v if isinstance(x, (list, tuple, dict))]
        else:
            ok = v is None or isinstance(v, (bool, int, float, str))
        if ok:
            out[k] = v
    return out


def _cfg_to_1(cfg):
    if not cfg.get('parts_home'):
        for x in cfg.get('swaps', []):
            if len(x) > 2 and isinstance(x[2], list) and 'other' in x[2] and 'home' not in x[2]:
                x[2].append('home')
        cfg['parts_home'] = 1
    # 2026-12-07 暗金卡框从总开关改成逐张选（frame_gold_cards）：旧开关作废、不自动全选
    # （总开关就是全选，没装风格的原版卡面也带暗金框，暗金框应该是每张卡区分）
    cfg.pop('frame_gold', None)


# 旧设置升级：第 n 步把格式 n 改成 n + 1。从文件里写的格式开始依次做；步数和 core_base.CFG_SCHEMA 一致
CFG_STEPS = (_cfg_to_1,)


class ConfigMixin:
    _write_lock = threading.Lock()              # 写设置、写方案文件时用：两处同时写不会互相拿走临时文件
    _profile_lock = threading.RLock()           # 方案文件从读到写回整段用：同时存两份时不会丢掉一份

    # ------------------------------------------------------------ config / log
    def _load_cfg(self):
        cfg = {'game_dir': '', 'auto_rescan': True, 'swaps': []}
        self._cfg_trouble, self._cfg_aside = '', ''       # 给用户看的说明；原来那份还没挪开
        got, why, _busy = read_json(self.cfg_path)
        if got is None and why:
            self._cfg_aside = '读不了的'
            got = read_json(self.cfg_path + '.bak')[0]
            self._cfg_trouble = (f'工具的配置文件读不了（{why}）。' + ('先用了上次打开工具时的那份，之后改过的设置可能没有。'
                                                                  if got is not None else '这次先按没有设置打开。')
                                 + f'原来的文件会另存在 {os.path.dirname(self.cfg_path)}，不会被覆盖')
        cfg.update(got or {})
        schema, by = take_schema(cfg)
        if schema > CFG_SCHEMA:
            self._cfg_aside = '更新版本的'
            self._cfg_trouble = (f'工具的设置是更新的版本（{by}）保存的，当前的 {VERSION} 可能有些设置不认识。建议更新工具。'
                                 f'原来的文件会另存在 {os.path.dirname(self.cfg_path)}，不会被覆盖')
        for step in CFG_STEPS[max(0, schema):]:
            step(cfg)
        cfg['swaps'] = [swap_record(*x) for x in swap_list(cfg.get('swaps', []))]
        return cfg

    def _keep_good_cfg(self):
        """这次读得出来的配置留一份，下次读不了时用（检查脚本只借 _load_cfg，不会走到这里、不写用户的目录）。"""
        if not self._cfg_trouble and os.path.isfile(self.cfg_path):
            try:
                shutil.copyfile(self.cfg_path, self.cfg_path + '.bak')
            except OSError:
                errlog.note()

    def _save_cfg(self):
        os.makedirs(self.data_dir, exist_ok=True)
        with self._write_lock:
            tmp = self.cfg_path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fp:
                json.dump(stamped(self.cfg, CFG_SCHEMA), fp, ensure_ascii=False, indent=1)
            if getattr(self, '_cfg_aside', '') and os.path.exists(self.cfg_path):
                # 打开时没读出来的那份先挪开再写新的；挪不开（还被占着）就报错，不覆盖
                os.replace(self.cfg_path, aside_name(self.cfg_path, self._cfg_aside))
            os.replace(tmp, self.cfg_path)
            self._cfg_aside = ''

    def _append_log_file(self, line):
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            if os.path.exists(self.log_file) and os.path.getsize(self.log_file) > 2 * 1024 * 1024:
                prev = self.log_file + '.old'
                try:
                    os.replace(self.log_file, prev)
                except OSError:
                    pass
            with open(self.log_file, 'a', encoding='utf-8') as fp:
                fp.write(line + '\n')
        except OSError:
            pass

    def log(self, text, level='info'):
        ts = time.strftime('%H:%M:%S')
        full_ts = time.strftime('%Y-%m-%d %H:%M:%S')
        with self.lock:
            self.log_seq += 1
            self.logs.append({'seq': self.log_seq, 't': ts, 'level': level, 'text': text})
            self._append_log_file(f'[{full_ts}] [{level}] {text}')
        try:
            print(f'[{level}] {text}', flush=True)
        except Exception:
            pass  # 写日志本身失败

    def _tracker_report(self):
        """导出日志里的记牌器状态：排查「用记牌器时卡顿」用。只写数量，不写卡组和牌的内容。"""
        if self.is_phone() and self.sw and not self.demo:
            return self._tracker_report_phone()
        if os.name != 'nt' or not self.sw or self.demo:
            return []
        if self.sw.is_intl():                   # 国际服：读内存的情况（类找到没有、缺哪个字段、扫描用时），不含牌
            m = self._trk_mem
            return [f'国际服记牌器: {m[1].stage} {m[1].info}' if m else '国际服记牌器: 这次没打开过']
        try:
            import ctypes
            import re as _re
            sw, c = self.sw, self.cfg.get('tracker') or {}
            u = ctypes.windll.user32
            out = [f'记牌器: 开关 {"开" if self.cfg.get("card_tracker") else "关"} / 游戏里 '
                   + ('还有会卡顿的旧补丁，要重新替换一次' if sw.tracker_outdated() else '以前版本的补丁，少几项记录' if sw.tracker_partial() else {True: '新补丁', False: '没装'}.get(sw.tracker_applied(), '看不出来'))
                   + f' / 小窗 {"开着" if trackerwin.find() else "没开"}，置顶 {c.get("top", True)}，不透明度 {c.get("alpha", 100)}，位置 {c.get("rect")}',
                   f'电脑: {os.cpu_count()} 线程，屏幕 {u.GetSystemMetrics(0)}×{u.GetSystemMetrics(1)}，120 帧 {bool(self.cfg.get("fps120"))}']
            p = sw.game_log_path()
            if p:
                st = os.stat(p)
                with open(p, 'rb') as fp:
                    t = fp.read(64 * 1024 * 1024)
                n = {k: len(_re.findall(v, t, _re.M)) for k, v in (
                    ('状态', rb'^Hand \d+ '), ('出牌', rb'^PlayCard(?!Oppo)'), ('对手', rb'^PlayCardOppo (?!Hand)'), ('抽牌明细', rb'^Card \d+ '), ('回牌库明细', rb'^(?:CardBack|DeckList) '), ('选卡组', rb'/deck/detail/\?hash='), ('普通日志', rb'^UnityEngine\.Debug:Log\('),
                    ('报错日志', rb'^UnityEngine\.Debug:LogError\('))}
                gpu = _re.search(rb'Renderer:\s*([^\r\n(]+)', t)
                out.append(f'游戏日志: {st.st_size >> 10} KB，最后写入 {time.strftime("%m-%d %H:%M:%S", time.localtime(st.st_mtime))}，'
                           + '，'.join(f'{k} {v} 次' for k, v in n.items())
                           + (f'，显卡 {gpu.group(1).decode("utf-8", "replace").strip()}' if gpu else ''))
            return out
        except Exception as ex:
            return [f'记牌器: 状态读不出来（{ex!r}）']

    def _tracker_report_phone(self):
        try:
            why, sw = self._tracker_phone_no(), self.sw
            return ['手机记牌器: ' + (why or f'开关 {"开" if self.cfg.get("card_tracker") else "关"} / 游戏里 '
                    + {True: '有补丁', False: '没装'}.get(sw.tracker_applied(), '看不出来')
                    + (' / ' + self._trk_tail.report() if self._trk_tail else ' / 这次没打开过小窗'))]
        except Exception as ex:
            return [f'手机记牌器: 状态读不出来（{ex!r}）']

    def export_logs(self):
        """导出最近日志文本（包含环境摘要、当前会话内存日志与磁盘历史日志尾部）。"""
        import platform
        with self.lock:
            mem = list(self.logs)
            game_dir = self.cfg.get('game_dir') or ''
            sw = self.sw
            applied = len(sw.state.get('applied') or []) if sw else 0
            swaps = len(self.cfg.get('swaps') or [])
            last_stats = dict(getattr(sw, 'last_stats', None) or {}) if sw else {}
        hdr = [
            f'=== {APP_NAME} v{VERSION} 日志导出 ===',
            f'导出时间: {time.strftime("%Y-%m-%d %H:%M:%S")}',
            f'系统平台: {platform.platform()} ({os.name})',
            f'数据目录: {self.data_dir}',
            f'游戏目录: {game_dir or "（未设置）"}',
            f'方案统计: 待应用换皮 {swaps} 组 / 已应用 {applied} 组',
        ]
        if last_stats:
            hdr.append(f'最近一次替换统计: {json.dumps(last_stats, ensure_ascii=False)}')
        hdr += self._tracker_report()
        parts = ['\n'.join(hdr)]
        hist_lines = []
        for p in (self.log_file + '.old', self.log_file, os.path.join(self.data_dir, 'app.log')):
            if os.path.isfile(p):
                try:
                    with open(p, 'r', encoding='utf-8', errors='replace') as fp:
                        tail = deque(fp, maxlen=1200)
                    if tail:
                        hist_lines.append(f'--- 文件 {os.path.basename(p)} (最近 {len(tail)} 行) ---')
                        hist_lines.extend(line.rstrip('\r\n') for line in tail)
                except OSError:
                    pass
        if hist_lines:
            parts.append('\n'.join(hist_lines))
        mem_lines = ['--- 当前会话日志 ---'] + [
            f'[{x["t"]}] [{x["level"]}] {x["text"]}' for x in mem
        ]
        parts.append('\n'.join(mem_lines))
        return '\n\n'.join(parts) + '\n'

    def _watch_game(self):
        last_fs_heal = 0.0
        while not self.quit_event.is_set():
            if not self.demo and self.is_phone() and time.monotonic() - last_fs_heal >= 12.0:
                last_fs_heal = time.monotonic()
                try:
                    gamefs._ensure_android_fs()
                except Exception:
                    errlog.note()
            name = None if self.demo else game_running()
            with self.lock:
                exited = False
                if name != self.running:
                    exited = bool(self.running) and not name
                    self.running = name
                    if name:
                        busy = bool(self.task) and self.task.get('kind') == 'intlkey'
                        if not busy:            # 取口令时游戏是我们自己启动的，不用提示退出
                            self.log(f'检测到游戏正在运行（{name}），' + (
                                ('游戏关闭（从最近任务里划掉）后才能替换/还原，可以在工具里选等它关闭后自动开始'
                                 if self.is_phone() else '游戏关闭后才能替换/还原，可以在工具里选等它关闭后自动开始')
                                if self.can_wait else '替换/还原前请先退出游戏'), 'warn')
                    elif self.sw:
                        self.log('游戏已退出', 'info')
                        try:
                            self._check_played_dir()        # 游戏刚写了新日志：看它这次跑的是不是工具选的那一份
                        except Exception:
                            errlog.note()
                if name:
                    self.gone_rounds, self.gone_since = 0, None
                else:
                    self.gone_rounds += 1
                    self.gone_since = self.gone_since or time.time()
                p = self.pending
                if p and p.get('closing') and name and time.time() - p.get('closing_at', p['since']) > 30:
                    # 2026-12-11 复核：点了「现在关闭游戏」30 秒游戏还在，别一直显示「正在关闭游戏」，退回普通等待并提示手动关
                    p['closing'] = False
                    p['close_failed'] = True
                    how = ('请从最近任务里划掉游戏（或在系统设置里强行停止；开了应用双开的话，另一份游戏也要关掉）'
                           if self.is_phone() else '请手动关闭游戏')
                    self.log(f'游戏 30 秒还没关掉（{name}），{how}，关掉后会自动{p["label"]}', 'warn')
            # 2026-12-13 游戏开着时工具不打开资源索引（meta）：游戏登录同步资源清单时要整理数据库（VACUUM），
            # 这时别的程序开着 meta 就会同步失败，游戏留下标记、下次启动把索引清空（要求重新下载约 31.5 GB）。
            # 以前每 20 秒探测一次（_probe_game_update，2.5.5 加的），游戏改了 meta 就立刻去读，正好撞上同步。
            # 现在游戏开着时一律用缓存，退出后再完整检查（_check_after_exit）。
            if self.sw:
                self.sw.hold_meta = bool(name)
                if name:
                    self.sw.stop_classic_bg()       # 打开游戏了：后台的一代生成让出来
            if exited and self.sw and str(self.game_error or '').startswith('读取皮肤列表失败'):
                # 游戏运行中打开工具、皮肤列表没读出来（比如游戏正好在写资源索引）：游戏退出后自动重读，不用重开工具
                try:
                    self._start_catalogue(False)
                except Exception as ex:
                    self.log(f'游戏退出后重读皮肤列表失败：{ex}', 'debug')
            if exited:
                self.refresh_meta()
                self.keep_fps()
                self._backup_game_logs()
                self._rec_logs()
                self._exit_check_due = True
            if (not name and self._exit_check_due and not self.pending and not self.task and self.gone_rounds >= 2
                    and time.time() - (self.gone_since or time.time()) >= 8):
                # 和待办一样等游戏确实关了（躲开更新后游戏自己重启的空档）；有待办时由待办去替换，这里不重复
                self._exit_check_due = False
                self._check_after_exit()
                self._kick_classic_bg(self.sw)
            if (not name and self.pending and self.gone_rounds >= 2
                    and time.time() - (self.gone_since or time.time()) >= 8):
                # 放在退出后的收尾（资源索引、120 帧、备份日志）之后：先让这些做完，替换再开始，免得互相占着任务。
                # 2026-12-11 复核：连续几轮、前后至少 8 秒都没看到游戏进程才开始，躲开游戏自己重启、启动器拉起游戏之间的空档
                self._run_pending()
            try:
                self._watch_index(bool(name) or exited)
                if name:
                    self._rec_poll()
            except Exception:
                errlog.note()
            self.quit_event.wait(4)

    def _watch_index(self, playing):
        """电脑版：没开游戏时资源索引变了，就是用「更新资源」装了新资源（索引在最后才写，文件都已经放好）。等它不再变了，
        重新读列表、检查替换是不是被新资源冲掉了，不用重开工具。游戏开着和刚退出时不管：退出后有单独的检查。只看修改时间，不打开索引。"""
        sw = self.sw
        if not sw or self.demo or self.is_phone():
            return
        now = (sw.persist, gamefs.FS.stat_key(sw.meta))
        seen, last = getattr(self, '_index_seen', None), getattr(self, '_index_new', None)
        if playing or not seen or seen[0] != now[0]:
            self._index_seen = now
            return
        if now == seen or not now[1] or self.task or self.loading or self.pending:
            return
        self._index_new = now
        if last != now:
            return                                  # 刚变，下一轮还是这样才算写完
        self._index_seen = now
        self.log('游戏的资源索引更新了，重新读取列表并检查替换', 'info')
        self._start_catalogue(True)

    GAME_LOG_KEEP = 30

    def _backup_game_logs(self):
        """游戏只留最近两次启动的日志（Player.log / Player-prev.log），被踢回标题后重开两次就没了。
        游戏退出时和工具启动时各存一份到 数据目录/gamelogs，文件名是日志最后写入的时间，同一份不重复存。
        2026-12-04 匹配到人后突然报错、被踢回标题，出事那局的日志已经被覆盖，查不到原因。"""
        if self.demo or sys.platform != 'win32':
            return []
        import shutil
        found = self._player_logs()
        out_dir = self._gamelogs_dir()
        saved = []
        try:
            for p, tag in found:
                st = os.stat(p)
                if st.st_size < 1024:
                    continue
                name = time.strftime('%Y%m%d-%H%M%S', time.localtime(st.st_mtime)) + f'_{tag}.log'
                dst = os.path.join(out_dir, name)
                if os.path.exists(dst):
                    continue
                os.makedirs(out_dir, exist_ok=True)
                shutil.copyfile(p, dst)
                saved.append(dst)
            if saved:
                logs = sorted(f for f in os.listdir(out_dir) if f.endswith('.log'))
                for f in logs[:-self.GAME_LOG_KEEP]:
                    try:
                        os.remove(os.path.join(out_dir, f))
                    except OSError:
                        pass
                self.log(f'已备份游戏日志 {len(saved)} 份到 {out_dir}', 'debug')
        except OSError as ex:
            self.log(f'备份游戏日志失败：{ex}', 'debug')
        self._refresh_checkup_alert()
        return saved

    @staticmethod
    def _player_logs():
        """游戏自己的日志 [(路径, '国服'|'国际服')]：LocalLow 下的 Player.log / Player-prev.log（只读）。"""
        if sys.platform != 'win32':
            return []
        import glob
        low = os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow')
        found = [(p, '国服') for p in glob.glob(os.path.join(low, 'netease', '*', 'Player*.log'))
                 if '影之诗' in p or 'shadowverse' in p.lower()]
        found += [(p, '国际服') for p in glob.glob(os.path.join(low, 'Cygames', 'ShadowverseWB', 'Player*.log'))]
        return found

    def _gamelogs_dir(self):
        return os.path.join(self.data_dir, 'gamelogs')

    # ------------------------------------------------------------ 用过的数据目录（2026-12-11）
    def _known_file(self):
        return known_dirs_file(self.data_dir, self.is_phone())

    def _note_dir(self, sw=None):
        """启动载入游戏、每次替换/还原后记一笔：别的数据目录里的工具能据此认出这边做的替换，不当成别人的 Mod。"""
        sw = sw or self.sw
        if self.demo or not sw:
            return
        note_known_dir(self._known_file(), self.data_dir, getattr(sw, 'persist', ''),
                       os.path.basename(getattr(sw, 'backup_dir', '')))

    def _elsewhere(self, sw, found):
        """found 里本工具在别的数据目录做的替换（见 SkinSwapper.elsewhere_scan），出错当作没有。"""
        if self.demo or not found or not hasattr(sw, 'elsewhere_scan'):
            return None
        try:
            return sw.elsewhere_scan(other_data_dirs(self._known_file(), self.data_dir, self.is_phone()), found)
        except Exception as ex:
            self.log(f'到别的数据目录找替换记录时出错：{ex}', 'debug')
            return None

    def _records_elsewhere(self):
        """替换之前：游戏里有本工具在别的数据目录里换过、这里没有记录的文件时，返回说明（这次先不替换），并让横幅给出「导入」按钮。"""
        sw = self.sw
        try:
            found = sw.elsewhere_unrecorded(other_data_dirs(self._known_file(), self.data_dir, self.is_phone()))
        except Exception as ex:
            self.log(f'到别的数据目录找替换记录时出错：{ex}', 'debug')
            return ''
        if not found:
            return ''
        if not (self.foreign_info or {}).get('elsewhere'):
            self._set_foreign(found, sw=sw)
        return (f'有 {len(found)} 个游戏文件是本工具以前替换的，但现在的数据目录里没有记录，直接替换会把改过的当成原版。'
                '请先点顶部的「导入之前的替换记录」，再替换')

    def _set_foreign(self, found, skins=None, sw=None):
        sw = sw or self.sw
        if sw is not self.sw:
            return                                    # 扫描期间换了目录：结果作废
        # 2026-12-11：「没有记录的改动」不一定是别人的 Mod——便携版和安装版各用一份数据、或数据目录被清过时，
        # 本工具自己在别的数据目录里做的替换在这里也没有记录。先去用过的数据目录里找，对上的单独列出来、可以导入记录
        ew = self._elsewhere(sw, found)
        if sw is not self.sw:
            return
        mine = set(ew['hs']) if ew else set()
        names = {s['id']: s['name'] for s in (skins if skins is not None else self.skins)}

        def who_of(items):
            ids = []
            for _h, _n, sid in items:
                if sid and sid not in ids:
                    ids.append(sid)
            return ids
        other = [x for x in found if x[0] not in mine]
        ours = [x for x in found if x[0] in mine]
        ids, ours_ids = who_of(other), who_of(ours)
        master = any(n == MASTER_NAME for _h, n, _s in other)
        info = None
        if found:
            info = {'n': len(other), 'master': master, 'dir': getattr(sw, 'persist', ''),
                    'skins': [f'{names.get(i, i)}(#{i})' for i in ids], 'total': len(found), 'elsewhere': None}
            if ew:
                info['elsewhere'] = {'dir': ew['dir'], 'n': len(ours), 'state': ew['state'], 'key': ew['key'],
                                     'master': any(n == MASTER_NAME for _h, n, _s in ours),
                                     'skins': [f'{names.get(i, i)}(#{i})' for i in ours_ids]}
        mod_ids = set(ids)
        # 文件全都对上别处记录的皮肤不标「Mod」，标「别处替换」（列表里显示的是替换后的样子，导入记录后才显示原版）
        ew_ids = set(ours_ids) - mod_ids
        with self.lock:
            self.foreign_info = info
            self.foreign_checked = time.time()
            self.foreign_other = (sw, other)          # 「导出成 Mod」用：只有不是本工具替换的那部分
            changed = False
            for s in self.skins:                      # 列表卡片上的「Mod」/「别处替换」标记
                m, e = s['id'] in mod_ids, s['id'] in ew_ids
                if bool(s.get('mod')) != m or bool(s.get('elsewhere')) != e:
                    s['mod'], s['elsewhere'] = m, e
                    changed = True
            if changed:
                self.skins_ver += 1
            # 2026-12-11 复核：缩略图版本号只在标记相对「上次记下的」真的变了才加一。
            # 每次载入列表 sw.catalogue() 都是新建的、不带标记，拿它比会次次算作有变化，
            # 启动、导入、换目录都让全部缩略图地址作废、多写一次配置。上次的标记存进配置，重开工具也能比
            now = {'dir': getattr(sw, 'persist', ''), 'mod': sorted(mod_ids), 'ew': sorted(ew_ids)}
            last = self.cfg.get('thumb_flags')
            if last != now:
                if isinstance(last, dict) and last.get('dir') == now['dir']:
                    self._bump_thumbs()               # 同一个游戏目录里标记变了（比如换了一个 Mod）：换地址别用旧缓存
                self.cfg['thumb_flags'] = now
                try:
                    self._save_cfg()
                except OSError:
                    pass
        if info and info['elsewhere']:
            e = info['elsewhere']
            who = '、'.join(e['skins'][:12]) + ('…' if len(e['skins']) > 12 else '')
            # 2026-12-11 复核：说法和横幅统一成「之前替换的（记录在「dir」）」
            self.log(f'有 {e["n"]} 个游戏文件是本工具之前替换的（记录在「{e["dir"]}」，当前数据目录里没有）'
                     + (f'，涉及主战者：{who}' if who else '') + ('，包括游戏主数据' if e['master'] else '')
                     + '。点顶部的「导入之前的替换记录」后就能照常还原和替换。', 'warn')
        if info and other:
            who = '、'.join(info['skins'][:12]) + ('…' if len(info['skins']) > 12 else '')
            tail = '想换回原版可以点顶部的「一键还原原版」，从官方资源服务器下载原版覆盖这些文件。'
            self.log(f'有 {len(other)} 个游戏文件被改过、但工具里没有替换记录（可能是别的 Mod）'
                     + (f'，涉及主战者：{who}' if who else '')
                     + ('，游戏主数据也被改过' if master else '') + '。列表和替换按改过的版本来（卡片上标了「Mod」）；'
                     + tail, 'warn')

    def import_elsewhere(self):
        """把本工具在别的数据目录里做的替换记录和备份导入当前数据目录（横幅上的「导入之前的替换记录」）。"""
        self._require_game()                           # 只拷记录和备份、不写游戏文件：游戏开着也能导入（正在执行的任务由 _start_task 拦）
        sw = self.sw
        fi = self.foreign_info or {}
        ew = fi.get('elsewhere')
        if not ew:
            raise ApiError('没有找到可以导入的替换记录，点「重新扫描」后再试')
        if fi.get('dir') and fi['dir'] != sw.persist:
            raise ApiError('提示是上一个游戏目录的，请等这个目录检查完再点')

        def fn():
            n = sw.import_elsewhere(ew['state'], ew['key'], progress=self._progress)
            info = getattr(sw, 'last_import', None) or {}
            self._note_dir(sw)
            hm, hs = info.get('hotfix_merged', 0), info.get('hotfix_skipped', 0)
            if n:
                summary = f'已从「{ew["dir"]}」导入 {n} 个文件的替换记录和备份，这些文件之后可以照常还原和替换'
            elif info.get('already'):
                # 2026-12-11 复核：导入前就开始的扫描晚一步写回，横幅又冒出来、再点一次时，别说成「已经不在游戏里了」
                summary = '那份替换记录已经导入过了，不用再导入'
            else:
                summary = '那份替换记录里的文件已经不在游戏里了（被游戏更新或还原过），没有可导入的'
            # 2026-12-11 复核：游戏代码补丁（异画、暗金框等）的记录也按文件合并过来，「全部还原」才能一起撤掉；说清合并了几条。
            # 不用「接过来」「那份工具」这类说法：很多人是同一个 exe 换了数据目录，要点明是数据在哪个文件夹的那个工具
            if hm:
                summary += f'；另外导入了 {hm} 条游戏代码补丁记录'
            if hs:
                summary += (f'；有 {hs} 条代码补丁记录和现在的记录冲突，没有导入；要完全恢复原版，'
                            f'用数据在「{ew["dir"]}」的那个工具（便携版/安装版）点「全部还原」')
            self.log(summary, 'ok' if n or info.get('already') else 'warn')
            if n:
                self._bump_thumbs()                    # 这些皮肤的缩略图要换成原版：换个地址，别用浏览器缓存里替换后的旧图
            self._start_catalogue(False)               # 重新读列表：导入后这些皮肤按备份里的原版显示，也会重新扫描
            return summary, {}
        return self._start_task('import', '导入替换记录', fn)

    def restore_foreign(self):
        self._require_game()
        self._require_idle()
        sw = self.sw
        fi = self.foreign_info or {}
        if fi.get('dir') and fi['dir'] != sw.persist:
            raise ApiError('提示是上一个游戏目录的，请等这个目录检查完再点')

        def fn():
            # 2026-12-11 复核：本工具之前替换的文件（记录在别的数据目录、可以导入的那部分）不在这里覆盖，
            # 只还原真正没有记录的。原来按 foreign_scan 的全部结果还原，横幅上「另有 N 个可能是别的 Mod」旁边的按钮
            # 会把之前替换的也一起覆盖掉，用户顺手点两下自己的替换就没了
            found = sw.foreign_scan()
            ew = self._elsewhere(sw, found)
            mine = set(ew['hs']) if ew else set()
            done, fail = sw.restore_foreign([x for x in found if x[0] not in mine], progress=self._progress)
            self._field_cache = None                   # 原版场地表是从主数据读的，主数据可能刚换回原版
            left = sw.foreign_scan()
            self._set_foreign(left, sw=sw)
            self._bump_thumbs()                        # 还原成原版后缩略图变了：换个地址，别用浏览器缓存的 Mod 版旧图
            summary = f'已把 {done} 个没有替换记录的文件还原成官方原版'
            if mine:
                summary += f'；本工具之前替换的 {len(mine)} 个文件没动，导入替换记录后可以照常还原'
            if fail:
                summary += f'，{len(fail)} 个没能下载到原版（检查网络后再试）'
            self.log(summary, 'ok' if not fail else 'warn')
            self._start_catalogue(False)
            return summary, {}
        return self._start_task('restore', '还原原版', fn)

    # ---- 把别的 Mod 改过的主战者导出成 Mod 包（2026-12-13）----
    def _mod_export_dir(self):
        return os.path.join(self.data_dir, '导出的Mod')

    def foreign_mods(self):
        """被别的 Mod 改过的主战者，按主战者列出每个文件是什么（头像/边框/语音……），给「导出成 Mod」窗口。"""
        self._require_game()
        from . import modexport
        sw = self.sw
        fo = getattr(self, 'foreign_other', None)
        if fo and fo[0] is sw:
            other = fo[1]
        else:
            found = sw.foreign_scan()
            ew = self._elsewhere(sw, found)
            mine = set(ew['hs']) if ew else set()
            other = [x for x in found if x[0] not in mine]
        with self.lock:
            names = {s['id']: s['name'] for s in self.skins}
        items = modexport.list_foreign(sw, other, names)
        with self.lock:
            self.foreign_items = (sw, {i['sid']: i for i in items})
        return {'items': items, 'dir': self._mod_export_dir()}

    def export_foreign_mod(self, body):
        self._require_game()
        from . import modexport
        sw = self.sw
        sid = str(body.get('sid') or '')
        fi = getattr(self, 'foreign_items', None)
        if not fi or fi[0] is not sw or sid not in fi[1]:
            self.foreign_mods()
            fi = self.foreign_items
        item = fi[1].get(sid)
        if not item:
            raise ApiError('没找到这个主战者的 Mod 文件（可能已经还原了），重新打开窗口看看')
        files = body.get('files')
        picked = set(str(x) for x in files) if isinstance(files, list) else None
        try:
            path, summ, skipped = modexport.export(
                sw, item, self._mod_export_dir(), picked, with_labels=bool(body.get('labels', True)),
                mod_name=str(body.get('name') or ''), author=str(body.get('author') or ''))
        except ValueError as ex:
            raise ApiError(str(ex))
        self.log(f'已把 {item["name"]}(#{sid}) 的 Mod 导出成「{os.path.basename(path)}」：{summ}'
                 + (f'；{len(skipped)} 个文件读不到，没导出' if skipped else ''), 'ok')
        if os.name == 'nt' and body.get('reveal', True):
            try:
                import subprocess
                subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
            except OSError:
                pass
        return {'path': path, 'summary': summ, 'skipped': skipped}

    def restore_meta(self):
        self._require_game()
        self._require_idle()

        if getattr(self.sw, 'hold_meta', False):
            raise ApiError('游戏正开着，先退出游戏再点「一键恢复」（游戏运行时改资源索引会被它覆盖或弄坏）')
        if self.sw.last_sync_failed():
            raise ApiError('游戏上次登录时同步资源清单失败了，现在恢复索引，下次启动还会被游戏清掉。'
                           '请先启动一次游戏，出现「要下载约 30 GB」的提示时直接关掉游戏（不要下载），再回来点「一键恢复」。')

        def fn():
            r = self.sw.restore_meta()
            self.refresh_meta()
            summary = f'已恢复资源索引：{r["done"]}/{r["total"]} 个资源可用，剩余待下载 {r["needGb"]} GB'
            self.log(summary, 'ok')
            return summary, {}
        return self._start_task('restore', '恢复索引', fn)

    def logs_after(self, after):
        with self.lock:
            return {'seq': self.log_seq, 'lines': [x for x in self.logs if x['seq'] > after]}

    # ------------------------------------------------------------ game dir
    def set_game_dir(self, path, auto_check=False, quiet=False):
        path = os.path.normpath(str(path).strip().strip('"'))
        # 经 gamefs 判断：手机版的游戏目录在 Android/data 下，App 进程自己看不到，要走 Shizuku
        if not path or not gamefs.FS.isdir(path):
            # 手机版一个目录都没扫到时，svapp 会拿国服的默认位置来试：只装了国际服的人看到「目录不存在：…com.netease.yzs…」
            # 会更糊涂，换成说明实际情况（2026-12-19）
            if self.is_phone() and path.replace('\\', '/').endswith('/com.netease.yzs/files'):
                old = self.cfg.get('game_dir')
                if not self.sw and old and phonedirs.PKG_RE.search(old) and gamefs.FS.isdir(old) and find_persistent(old):
                    self._reopen_phone_dir(old)
                    raise ApiError('正在打开上次用的游戏目录，请稍等几秒')
                raise ApiError(self._phone_dir_help('目录不存在：' + path))
            raise ApiError('目录不存在：' + path)
        if self.is_phone():
            self._phone_only_ours(path)
        if not find_persistent(path):
            raise ApiError('这个目录里没有找到影之诗的资源（应包含 *_Data\\Persistent\\meta）。'
                           '请选择游戏安装目录，例如 E:\\shadowverse')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，完成后再更换目录', 409)
        try:
            sw = SkinSwapper(path, self.data_dir, log=lambda m, level='info': self.log(m, level))
        except StateBusy as ex:
            raise ApiError(str(ex), 409) from ex
        # 2026-12-14：一创建就按游戏是否在运行设好 hold_meta，不等监视线程下一轮（最多 4 秒）。游戏运行中打开工具时，
        # 第一次读资源索引改读副本（core._meta_snapshot），不在游戏的 meta 上加锁（12-13 那次 30GB 的成因）
        if not self.demo:
            try:
                sw.hold_meta = bool(game_running())
            except Exception:
                errlog.note()
        if sw.state_broken and not self.demo:
            try:
                sw.repair_state()              # 要在上面设好 hold_meta 之后：会读资源索引
            except (StateBusy, OSError) as ex:
                raise ApiError(f'工具的替换记录坏了，核对游戏文件时又没读成：{ex}。请过一会儿再打开', 409) from ex
        self._sync_sw(sw)
        dropped = None
        with self.lock:
            if self.task:                  # 读新目录的这几秒里开始了替换：不能中途换掉它正在用的目录
                raise ApiError('正在执行：' + self.task['label'] + '，完成后再更换目录', 409)
            if self.sw is None or not same_dir(self.sw.persist, sw.persist):
                self.skins = []            # 换了一个游戏：读完之前不显示上一个的皮肤
                self.skins_ver += 1
                if self.pending:           # 记下的是给上一个游戏的，不能做到这个游戏上
                    dropped, self.pending = self.pending, None
            self.sw = sw
            self.game_error = None
            self.health = None
            self.foreign_info = None       # 「被别的 Mod 改过」的提示属于上一个目录，换目录就清掉（重新扫描后再出）
            kind, was = game_kind(path), game_kind(self.cfg.get('game_dir') or '')
            self.cfg['game_dir'] = path
            if kind:
                self.cfg.setdefault('game_dirs', {})[kind] = path
            if kind and was and kind != was:
                # 120 帧开关国服、国际服各记各的：以前共用一个，国服开过的话，切到国际服会自动去改它的主程序
                by = self.cfg.setdefault('fps120_by', {})
                by[was], self.cfg['fps120'] = self.cfg.get('fps120'), by.get(kind)
            self._save_cfg()
        if dropped:
            self.log(f'换了游戏目录，之前记下的「游戏关闭后自动{dropped["label"]}」取消了，需要的话请重新点一次', 'warn')
        if not quiet:
            self.log(f'已载入游戏目录：{path}', 'ok')
        self._note_dir(sw)                 # 2026-12-11 记下用过的数据目录，见 note_known_dir
        self._check_played_dir()
        self._start_catalogue(auto_check)
        return self.state()

    def _check_played_dir(self):
        """游戏最近实际运行的不是工具选的这一份（装了两份游戏）：记下来给界面提示，并写一条警告（同一对目录只写一次）。"""
        sw = self.sw
        self.played_dir = None
        if not sw or getattr(self, 'demo', False) or self.is_phone():
            return None
        try:
            kind = 'intl' if sw.is_intl() else 'cn'
            root = os.path.dirname(sw.data_dir)
            runs = [d for _t, d, k in played_game_dirs() if k == kind]
        except Exception:
            return None
        if not runs or same_dir(runs[0], root) or not find_persistent(runs[0]):
            return None
        self.played_dir = runs[0]
        key = (os.path.normcase(root), os.path.normcase(runs[0]))
        if getattr(self, '_played_warned', None) != key:
            self._played_warned = key
            self.log(f'游戏最近一次实际运行的是 {runs[0]}，工具现在选的是 {root}：替换写在没在用的那一份上，'
                     '游戏里看不到效果。点顶部提示里的「换成它」，再「一键替换」', 'warn')
        return runs[0]

    def _applying(self):
        """正在一键替换（演示模式不算）。"""
        return bool(self.task and self.task.get('kind') == 'apply' and self.sw and not self.demo)

    def _live(self):
        """改设置时要同步过去的替换引擎。正在替换时返回一个用完就扔的：换到一半设置变了，会把没写进游戏的新设置
        记成已生效（2026-12-25）。新设置已经存进配置，替换结束后 _sync_sw 会同步过去，界面提示有改动没替换。"""
        return SimpleNamespace() if self._applying() else self.sw

    def _sync_sw(self, sw, force=False):
        """把配置里的卡面类设置同步给替换引擎。正在替换时先不动它（见 _live），force：替换刚结束。"""
        if sw is self.sw and self._applying() and not force:
            return
        sw.card_art = [int(c) for c in self.cfg.get('card_art') or []]
        sw.card_style = norm_styles(self.cfg.get('card_style'))
        sw.card_style_rename = norm_style_rename(self.cfg.get('card_style_rename'), sw.card_style)
        sw.card_quiet = [int(c) for c in self.cfg.get('card_quiet') or []]
        sw.card_style_keepvoice = [int(c) for c in self.cfg.get('card_style_keepvoice') or []]
        sw.card_style_facevoice = [int(c) for c in self.cfg.get('card_style_facevoice') or []]
        sw.card_style_voice = self.cfg.get('card_style_voice', True) is not False
        sw.frame_gold_cards = self._frame_gold()
        sw.card_setfx = self._card_setfx()
        sw.set_allow_grow(True)        # 2026-12-06 实测游戏不核对文件大小：放不下时一律直接写入更大的文件，不再提供开关
        sw.foil_scenes = norm_foil_scenes(self.cfg.get('foil_scenes'))
        sw.diag_battle = bool(self.cfg.get('diag_battle', False))
        sw.card_tracker = bool(self.cfg.get('card_tracker', False))
        sw.title_screen = titlescreen.norm_cfg(self.cfg.get('title_screen'))
        sw.title_image = self.title_image_path() if os.path.isfile(self.title_image_path()) else ''
        sw.pet_show = 0 if self.is_phone() else petpatch.norm_pet(self.cfg.get('pet_show')) or 0      # 手机版没测过，先只给电脑版
        sw.names = {str(k): str(v) for k, v in (self.cfg.get('names') or {}).items()}
        sw.avatar = [tuple(x) for x in (self.cfg.get('avatar') or []) if len(x) == 3]
        sw.card_faces = norm_faces(self.cfg.get('card_faces'))
        sw.custom_cards = self._custom_cards()
        sw.stages = self._stages()
        sw.stage_swaps = self._stage_swaps()
        self._sync_classic(sw, force)

    # ------------------------------------------------------------ 国服 / 国际服切换
    def _found_dirs(self):
        """电脑上装的国服、国际服目录（扫一次磁盘，结果缓存）。"""
        if self.found_dirs is None:
            found = {}
            try:
                for d in detect_game_dirs():
                    k = game_kind(d)
                    if k and k not in found:
                        found[k] = d
            except Exception as ex:
                self.log(f'查找游戏目录出错：{ex}', 'debug')
            self.found_dirs = found
        return self.found_dirs

    def server_info(self):
        if self.demo or os.name != 'nt':
            return {'show': False}
        known = dict(self.found_dirs or {})
        for k, d in (self.cfg.get('game_dirs') or {}).items():
            if d and os.path.isdir(d):
                known[k] = d
        cur = self.cfg.get('game_dir') or ''
        return {'show': True, 'kind': game_kind(cur) if cur and self.sw else None,
                'dirs': {k: known.get(k) for k in ('cn', 'intl')}, 'scanning': self.found_dirs is None}

    def switch_server(self, kind):
        if kind not in ('cn', 'intl'):
            raise ApiError('只能切换到国服或国际服')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，完成后再切换', 409)
        name = '国服' if kind == 'cn' else '国际服'
        cur = os.path.normcase(os.path.normpath(self.cfg.get('game_dir') or '.'))
        for d in ((self.cfg.get('game_dirs') or {}).get(kind), self._found_dirs().get(kind)):
            if d and os.path.isdir(d) and find_persistent(d) and game_kind(d) == kind:
                if os.path.normcase(os.path.normpath(d)) == cur and self.sw:
                    return self.state()
                self.log(f'切换到{name}：{d}', 'info')
                return self.set_game_dir(d, auto_check=False)
        raise ApiError(f'这台电脑上没找到{name}的安装目录。可以点「更换」手动选择{name}的游戏目录，之后就能一键切换了')

    # ------------------------------------------------------------ 配置方案（保存/载入替换方案和设置）
    PROFILE_KEYS = ('swaps', 'home_swaps', 'sleeves', 'card_art', 'card_quiet', 'card_style', 'card_style_keepvoice', 'card_style_rename',
                    'card_style_facevoice', 'card_style_voice', 'card_faces', 'classic', 'fps120', 'auto_rescan', 'ui',
                    'frame_gold_cards', 'card_setfx', 'foil_scenes', 'names', 'classic_frames', 'classic_noframe', 'classic_addframe', 'classic_evo1', 'swap_evo1',
                    'classic_adjust', 'sleeve_fx', 'stage_swaps', 'avatar', 'custom_cards', 'stages', 'mods', 'pet_show')
    # 2026-12-14 才加进配置的几项：以前存的配置里没有，载入旧配置时这几项保持现状（不清空），比较「当前是不是这份」时也跳过
    PROFILE_LATE_KEYS = ('avatar', 'custom_cards', 'stages', 'mods', 'card_setfx', 'sleeve_fx', 'pet_show', 'card_style_facevoice',
                         'classic_addframe')

    def _profiles_path(self):
        return os.path.join(self.data_dir, 'profiles.json')

    def _load_profiles(self):
        """保存过的配置。读不了时报错，不能当成没有：再存一份就把原来的全盖掉了，用到的图片也会被当成没用的清掉。"""
        path, why = self._profiles_path(), ''
        for k in range(4):
            if k:
                time.sleep(0.3)                   # 可能正被杀毒、网盘占着
            try:
                with open(path, encoding='utf-8') as fp:
                    data = json.load(fp)
                if isinstance(data, list):
                    return [dict(p, name=str(p['name']), data=clean_profile(p['data'])) for p in data
                            if isinstance(p, dict) and p.get('name') and isinstance(p.get('data'), dict)]
                why = '内容不对'
                break
            except FileNotFoundError:
                return []
            except ValueError as ex:
                why = f'内容坏了：{ex}'
                break
            except OSError as ex:
                why = str(ex)
        raise ApiError(f'保存过的配置读不了（{why}）。文件没有动，在 {path}。被别的程序占用的话，关掉它再试；'
                       '内容坏了的话，把这个文件挪走就能重新保存')

    def _save_profiles(self, items):
        os.makedirs(self.data_dir, exist_ok=True)
        with self._write_lock:
            tmp = self._profiles_path() + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fp:
                json.dump(items, fp, ensure_ascii=False, indent=1)
            os.replace(tmp, self._profiles_path())

    def _drop_missing_images(self):
        """cfg 里自定义卡面 / 战场背景引用的图片、卡背 Mod 不在了就去掉那一项，返回去掉几项（调用方持锁）。"""
        lost = 0
        cc = norm_custom_cards(self.cfg.get('custom_cards'))
        for k in list(cc):
            voice = cc[k].get('voice')
            if voice and not os.path.isfile(os.path.join(self._custom_cards_dir(), voice['file'])):
                cc[k].pop('voice')               # 只丢了语音：卡面照换
                lost += 1
            if not all(os.path.isfile(os.path.join(self._custom_cards_dir(), f)) for f in custom_card_paths(cc[k])):
                cc.pop(k)
                lost += 1
        if 'custom_cards' in self.cfg:
            self.cfg['custom_cards'] = cc
        st = stagemod.norm_stages(self.cfg.get('stages'))
        for k in list(st):
            if not os.path.isfile(os.path.join(self._stages_dir(), st[k]['file'])):
                st.pop(k)
                lost += 1
        if 'stages' in self.cfg:
            self.cfg['stages'] = st
        sl = self.cfg.get('sleeves') or []
        pre = thirdmod.MOD_PREFIX
        kept = [x for x in sl if not str(x[1]).startswith(pre) or thirdmod.load_mod(self._mods_dir(), str(x[1])[len(pre):])]
        if len(kept) != len(sl):                 # 卡背 Mod 已经删了
            lost += len(sl) - len(kept)
            self.cfg['sleeves'] = kept
        if lost:
            self._save_cfg()
        return lost

    def _profile_image_files(self, key):
        """保存过的配置里用到的自定义卡面 / 战场图片文件名：清理没用的图片时要留着，不然切回那份配置图片就没了。"""
        out = set()
        for p in self._load_profiles():
            v = p['data'].get(key)
            if key == 'custom_cards':
                for item in norm_custom_cards(v).values():
                    out.update(custom_card_paths(item))
            else:
                out.update(x['file'] for x in stagemod.norm_stages(v).values())
        return out

    def _profile_data(self):
        with self.lock:
            d = {k: json.loads(json.dumps(self.cfg[k])) for k in self.PROFILE_KEYS if k in self.cfg}
        # 12-14 新加进配置的几项，没用过时也写上空值：不然这份配置载入时会被当成「旧配置」，清不掉后来加的设置
        for k in self.PROFILE_LATE_KEYS:
            d.setdefault(k, [] if k in ('avatar', 'mods', 'card_style_facevoice') else {})
        return d

    @staticmethod
    def _profile_summary(d):
        parts = []
        n = len(d.get('swaps') or [])
        if n:
            parts.append(f'换皮 {n} 组')
        n = len(d.get('classic') or [])
        if n:
            parts.append(f'一代主战者 {n}')
        n = len(d.get('mods') or [])
        if n:
            parts.append(f'第三方 Mod {n}')
        for key, label in (('card_art', '异画'), ('card_style', '风格'), ('card_faces', '卡面互换'), ('custom_cards', '自定义卡面'),
                           ('names', '改名'), ('home_swaps', '主页插画'), ('sleeves', '卡背'), ('avatar', '乐园小人')):
            m = len(d.get(key) or [])
            if m:
                parts.append(f'{label} {m}')
        n = len(d.get('stage_swaps') or []) + len(d.get('stages') or [])
        if n:
            parts.append(f'战场 {n}')
        if d.get('pet_show'):
            parts.append('伙伴显示')
        if d.get('foil_scenes'):
            parts.append('普卡闪卡')
        if d.get('fps120'):
            parts.append('120 帧')
        if (d.get('ui') or {}).get('theme') == 'light':
            parts.append('日间')
        return ' · '.join(parts) or '空方案'

    def profiles(self):
        cur = self._profile_data()
        same = lambda d, k: json.dumps(d.get(k), sort_keys=True) == json.dumps(cur.get(k), sort_keys=True)
        return {'profiles': [{'name': p['name'], 'time': p.get('time', ''), 'summary': self._profile_summary(p['data']),
                              'current': all(same(p['data'], k) for k in self.PROFILE_KEYS
                                             if k != 'ui' and (k in p['data'] or k not in self.PROFILE_LATE_KEYS))}
                             for p in self._load_profiles()]}

    def profile_action(self, body):
        with self._profile_lock:
            return self._profile_action(body)

    def _profile_action(self, body):
        act = body.get('action')
        name = str(body.get('name') or '').strip()[:40]
        items = self._load_profiles()
        idx = next((i for i, p in enumerate(items) if p['name'] == name), None)
        if act == 'save':
            if not name:
                raise ApiError('请先给这份配置起个名字')
            rec = {'name': name, 'time': time.strftime('%Y-%m-%d %H:%M'), 'data': self._profile_data()}
            if idx is None:
                items.append(rec)
            else:
                items[idx] = rec
            self._save_profiles(items)
            self.log(f'已保存配置「{name}」：{self._profile_summary(rec["data"])}', 'ok')
        elif act == 'delete':
            if idx is None:
                raise ApiError('没有这份配置')
            items.pop(idx)
            self._save_profiles(items)
            self.log(f'已删除配置「{name}」', 'info')
        elif act == 'export':
            if idx is None:
                raise ApiError('没有这份配置')
            payload = {'app': APP_ID, 'kind': 'profile', 'version': VERSION, **items[idx]}
            if self.is_phone():
                safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', name).strip(' .') or '配置'
                fname = f'影之诗工具箱配置-{safe}.json'
                d = '/storage/emulated/0/Download'
                path = f'{d}/{fname}'
                raw = json.dumps(payload, ensure_ascii=False, indent=1).encode('utf-8')
                saved = ''
                try:
                    gamefs.FS.makedirs(d)
                    gamefs.FS.write_atomic(path, raw)
                    saved = path
                    self.log(f'已导出配置「{name}」：{path}', 'ok')
                except Exception as ex:
                    self.log(f'配置没能存到下载文件夹：{ex}', 'warn')
                return {'file': payload, 'path': saved, 'name': fname, 'text': raw.decode('utf-8')}
            return {'file': payload}
        elif act == 'import':
            f = body.get('file') or {}
            data = f.get('data') if isinstance(f, dict) else None
            if not isinstance(data, dict) or f.get('kind') != 'profile':
                raise ApiError('这不是本工具导出的配置文件')
            data = clean_profile({k: data[k] for k in self.PROFILE_KEYS if k in data})
            base = str(f.get('name') or '导入的配置').strip()[:36] or '导入的配置'
            nm, k = base, 2
            while any(p['name'] == nm for p in items):
                nm, k = f'{base}（{k}）', k + 1
            items.append({'name': nm, 'time': time.strftime('%Y-%m-%d %H:%M'), 'data': data})
            self._save_profiles(items)
            self.log(f'已导入配置「{nm}」：{self._profile_summary(data)}', 'ok')
        elif act == 'load':
            if idx is None:
                raise ApiError('没有这份配置')
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，完成后再载入', 409)
            data = items[idx]['data']
            want_fps = data.get('fps120')
            with self.lock:
                old = json.loads(json.dumps(self.cfg))
                try:
                    for k in self.PROFILE_KEYS:
                        if k == 'fps120':
                            continue
                        if k in data:
                            self.cfg[k] = json.loads(json.dumps(data[k]))
                        elif k != 'ui' and k not in self.PROFILE_LATE_KEYS:
                            self.cfg.pop(k, None)
                    # 自定义卡面、战场图片存在工具数据目录里，配置文件只记文件名：别的电脑导入的配置图片不在，这几张跳过
                    lost = self._drop_missing_images()
                    self.cfg['swaps'] = [swap_record(*x) for x in swap_list(self.cfg.get('swaps', []))]
                    if self.sw:
                        self._sync_sw(self.sw)
                    self.state()                      # 界面要用的都算一遍：有认不出的内容在这里就发现，不能存下来
                    self._save_cfg()
                except Exception as ex:
                    self.cfg.clear()
                    self.cfg.update(old)
                    self._save_cfg()
                    if self.sw:
                        self._sync_sw(self.sw)
                    self.log(traceback.format_exc(), 'debug')
                    raise ApiError(f'这份配置的内容不对，没有载入，现在的设置没变（{ex}）') from ex
            self.log(f'已载入配置「{name}」：{self._profile_summary(data)}。点「一键替换」写进游戏', 'ok')
            if lost:
                self.log(f'配置里有 {lost} 项自定义卡面 / 战场图片 / 卡背 Mod 在这台电脑上找不到（删掉了，或者配置是从别的电脑导入的？），已跳过这几项', 'warn')
            want_n = 90 if want_fps in (90, '90') else (120 if want_fps else 0)
            cur_n = 90 if self.cfg.get('fps120') in (90, '90') else (120 if self.cfg.get('fps120') else 0)
            if want_fps is not None and want_n != cur_n and self.sw and not self.demo:
                if self.running or game_running():
                    self.log('配置里的帧率设置和现在不同；游戏正在运行，退出游戏后到「设置」里切换', 'warn')
                else:
                    try:
                        self._fps_switch(want_n or False)
                    except ApiError as ex:
                        self.log(str(ex), 'warn')
            self._kick_precompute(self._engine_swaps())
        else:
            raise ApiError('不支持的操作')
        return {**self.profiles(), 'state': self.state()}

    def _start_catalogue(self, auto_check):
        sw = self.sw
        with self.lock:
            # 上一次还没读完又要读一次：以最后一次为准，上一次该做的自动检查由这一次接着做
            last = getattr(self, '_load_want', None)
            auto_check = bool(auto_check or (self.loading and last and last[0] is sw and last[1]))
            self._load_want = (sw, auto_check)
            self.loading = True
            seq = self._scan_seq = getattr(self, '_scan_seq', 0) + 1

        def latest():
            return sw is self.sw and seq == self._scan_seq

        def run():
            skins = []
            try:
                skins = sw.catalogue()
                skins.sort(key=lambda s: (CLS_RANK.get(s['cls'], 10), s['order'], int(s['id'])))
                with self.lock:
                    if not latest():
                        return
                    self.skins = skins
                    self.skins_ver += 1
                    if str(self.game_error or '').startswith('读取皮肤列表失败'):
                        self.game_error = None
                n_ok = sum(1 for s in skins if s['downloaded'])
                self.log(f'共 {len(skins)} 个主战者皮肤，其中 {n_ok} 个已下载到本地', 'info')
            except Exception as ex:
                with self.lock:
                    if not latest():               # 已经换到别的目录或重新读了：这次的结果和界面无关了
                        return
                    self.game_error = f'读取皮肤列表失败：{ex}'
                self.log(f'读取皮肤列表失败：{ex}', 'error')
                self.log(traceback.format_exc(), 'debug')
            finally:
                with self.lock:
                    current = latest()
                    if current:
                        self.loading = False
            if not current:
                return
            self._check_grown(sw)
            self.refresh_meta()
            # 2026-12-16 挪到皮肤列表之后：手机上换旧版游戏代码要经 Shizuku 复制几十 MB，以前排在列表前面，
            # 这段时间主页一直是灰色占位块（现象：手机版主页不显示主战头像）
            if sw is self.sw:
                self._fix_phone_owner(sw)            # 最先：游戏读不了的文件先改回来
                self._fix_phone_stale_code(sw)       # 先于 120 帧和自动重新替换：它们都要在新代码上打补丁
                self.keep_fps(allow=auto_check)      # 先于自动重新替换，免得两边同时写 View.bytes
            if sw is self.sw and not self.demo and not self.running:
                # v2.3.4：先打卡面异画补丁、后开 120 帧，再还原/改方案时，判断高级异画的函数入口会被弄坏，
                # 游戏一打开牌组或手牌就卡死。打开工具时查一遍，坏了直接修（只把入口指回原版函数）
                try:
                    if not game_running():
                        for p in hotfix.repair(sw.data_dir):
                            self.log(f'已修复游戏代码（{p}）：判断高级异画的函数入口损坏，'
                                     '这会导致游戏打开牌组或手牌时卡死', 'ok')
                        # v2.3.6 及以前：国际服卡面异画补丁跳过了「卡号为 0」的检查，对手的暗牌卡号是 0，
                        # 一匹配到人就报错退回主页。打开工具时把旧补丁原地改成新写法
                        if sw.is_intl():
                            for p in hotfix_intl.upgrade(sw.data_dir):
                                self.log(f'已修复游戏代码（{p}）：卡面异画补丁会让对战一匹配到人就报错退回主页', 'ok')
                except Exception as ex:
                    self.log(f'检查游戏代码时出错：{ex}', 'debug')
            started = False
            if sw is self.sw and (self._engine_swaps() or self._written()) \
                    and not (self.meta_info and self.meta_info.get('broken')):
                started = self.auto_check(allow_apply=auto_check and self.cfg.get('auto_rescan', True))
            if sw is self.sw:
                self._report_lost_pending(bool(started))
            if sw is self.sw and not self.running:
                self._backup_game_logs()
                self._rec_logs()
            else:
                self._refresh_checkup_alert()      # 游戏开着没备份：按已有的备份看上次游戏有没有出错
            self._prewarm(sw)
            self._check_foreign(sw, skins, seq)
            self._seal_backups(sw, latest)
            self._kick_classic_bg(sw)
            self._tidy_caches(sw)

        threading.Thread(target=run, daemon=True).start()

    def _check_foreign(self, sw, skins, seq):
        """后台核对游戏文件有没有被别的 Mod 改过。2026-12-27 从读皮肤列表那一步挪出来：
        手机第一次要读约 3.9 GB，以前等它做完才算读好列表，页面一直是灰色占位块。正在替换时停下来等。"""
        def stop():
            return self.quit_event.is_set() or sw is not self.sw or seq != self._scan_seq
        if self.demo or stop() or not skins:
            return
        try:
            found = sw.foreign_scan(busy=lambda: bool(self.task), stop=stop)
        except Exception as ex:
            self.log(f'检查游戏文件是否被别的 Mod 改过时出错：{ex}', 'debug')
            return
        if found is not None and not stop():
            self._set_foreign(found, skins, sw)

    def _seal_backups(self, sw, latest):
        """给以前版本留下的原版备份补记内容摘要，以后坏了能认出来。"""
        if self.demo or self.task or not latest():
            return
        try:
            n, unsure = sw.seal_backups(stop=lambda: self.quit_event.is_set() or bool(self.task) or not latest())
        except Exception as ex:
            self.log(f'核对原版备份时出错：{ex}', 'debug')
            return
        if n:
            self.log(f'核对了 {n} 份以前的原版备份，已记下内容摘要' + (f'；{unsure} 份不能确定是官方原版，保持不动' if unsure else ''), 'debug')

    def _check_grown(self, sw):
        """上次写进游戏的更大文件还在不在。要在自动重新替换之前看，不然被换回的又写好了，看不出来。"""
        if self.demo or self.task:
            return
        try:
            kept, lost = sw.grown_status()
        except Exception as ex:
            self.log(f'检查写大的文件时出错：{ex}', 'debug')
            return
        if (kept or lost) and not self.task and sw is self.sw:         # 查的时候开始替换了：结果不准，不说
            msg = f'写入的更大文件： {kept + len(lost)} 个文件里 {kept} 个还在'
            if lost:
                who = '、'.join(lost[:8]) + ('…' if len(lost) > 8 else '')
                self.log(msg + f'，{len(lost)} 个已经被游戏换回原版或删掉（{who}）。说明游戏会核对文件大小，'
                         '请把日志导出发给作者', 'warn')
            else:
                self.log(msg + '，都没有被游戏换回', 'info')

    def _prewarm(self, sw):
        """后台预先导出缩略图，首屏不用等。"""
        from concurrent.futures import ThreadPoolExecutor
        ids = [s['id'] for s in self.skins]
        with self.lock:
            self.prewarm = {'done': 0, 'total': len(ids)}

        def one(sid):
            if self.quit_event.is_set() or sw is not self.sw:
                return
            for kind in ('thumb', 'icon'):
                try:
                    self.image(kind, sid)
                except Exception:
                    errlog.note()
            with self.lock:
                self.prewarm['done'] += 1

        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(one, ids))

    def _phone_only_ours(self, path):
        """2.7.4 及更早的安装包把赛马娘等别的 Cygames 游戏也当成影之诗，还会自动选中：改去打开真正的影之诗。"""
        pkg = phonedirs.pkg_of(path)
        if not pkg or phonedirs.PKG_RE.search(pkg):
            return
        infos = phonedirs.scan()
        dirs = phonedirs.usable(infos)
        if not dirs:
            raise ApiError(phonedirs.explain(infos))
        old = str(self.cfg.get('game_dir') or '')
        self._reopen_phone_dir(old if old in dirs else dirs[0])
        raise ApiError('正在打开影之诗的游戏目录，请稍等几秒')

    def _reopen_phone_dir(self, path):
        """手机版启动时标准位置没扫到，但上次用的目录（「重新扫描」在深处找到的）还在：接着用，不用每次打开都重新扫描。
        安装包里的 svapp 在这次调用结束后才记下「当前是哪个游戏」，所以等它处理完这次的报错再载入。"""
        def run():
            for _ in range(50):
                if self.game_error:
                    break
                time.sleep(0.1)
            try:
                self.set_game_dir(path, auto_check=True, auto_pick=not self.cfg.get('game_dir_manual'))
            except Exception as ex:
                self.game_error = str(ex)
                self.log(f'打开上次用的游戏目录失败：{ex}', 'error')
        threading.Thread(target=run, daemon=True).start()

    def _phone_dir_help(self, default):
        """手机版没有可用的游戏目录时的说明；查不了就用原来的提示。"""
        try:
            from . import phonedirs
            infos = phonedirs.scan()
            deep = phonedirs.usable(infos)
            if deep:
                return f'游戏资源在平时不用的位置：{deep[0]}。点「重新扫描」就能用。'
            return phonedirs.explain(infos)
        except Exception as ex:
            print(f'[手机目录] 查不了：{ex!r}', flush=True)
            return default

    def browse_dir(self):
        """「浏览…」/ 手机上的「重新扫描」。手机按平常的位置没扫到时，再往深处找一遍，还没有就说明原因（2026-12-19）。"""
        try:
            return self.browse()
        except ApiError as ex:
            if not self.is_phone() or ex.status == 409:
                raise
            try:
                from . import phonedirs
                infos = phonedirs.scan()
            except Exception as ex2:
                print(f'[手机目录] 查不了：{ex2!r}', flush=True)
                raise ex
            deep = phonedirs.usable(infos)
            if deep:
                return {'path': deep[0], 'state': self.set_game_dir(deep[0], auto_check=False, auto_pick=True)}
            raise ApiError(phonedirs.explain(infos))

    def choose_dir(self, path):
        """点选或粘贴的游戏目录。手机上选了没有资源的目录时说明原因。"""
        try:
            return self.set_game_dir(path, auto_check=False)
        except ApiError as ex:
            if not self.is_phone() or ex.status == 409 or self.sw:
                raise
            raise ApiError(self._phone_dir_help(str(ex)))

    def diag_report(self):
        """手机版「诊断」：安装包里的报告 + 影之诗各版本的数据放在哪（同一个文件里补上）。"""
        r = self.diag()
        try:
            from . import phonedirs
            r['text'] += '\n' + phonedirs.report(phonedirs.scan())
        except Exception as ex:
            r['text'] += f'\n（数据位置这一节出错：{ex!r}）'
        r['text'] += '\n\n' + '\n'.join(self._tracker_report())
        r['text'] = privacy.scrub(r['text'])         # 报告要发给别人，已经存进下载文件夹的那份也一起换掉
        try:
            if str(r.get('path') or '').startswith('/'):
                from svmobile import gopen
                with gopen(r['path'], 'wb') as fp:
                    fp.write(r['text'].encode('utf-8'))
        except Exception as ex:
            r['text'] += f'\n（没能更新下载文件夹里的那份，发出去前请先看一眼里面有没有个人信息：{ex!r}）'
        return r

    def detect(self):
        out = []
        for d in detect_game_dirs():
            try:
                kind = game_kind(d)
            except Exception:
                kind = None
            out.append({'dir': d, 'persist': find_persistent(d), 'kind': kind})   # kind：'cn' 国服 / 'intl' 国际服 / None
        if self.is_phone() and not any(x['persist'] for x in out):
            # 一个都没扫到时 svapp 给的是国服默认位置，别当成「自动检测到」；改到更深的地方找（2026-12-19）
            out = []
            try:
                from . import phonedirs
                for d in phonedirs.usable(phonedirs.scan()):
                    out.append({'dir': d, 'persist': d, 'kind': game_kind(d)})
            except Exception as ex:
                print(f'[手机目录] 查不了：{ex!r}', flush=True)
        return out

    def browse(self):
        """弹出系统的“选择文件夹”对话框。"""
        result = {}

        def dlg():
            try:
                from .winpick import pick_folder
                init = self.cfg.get('game_dir')
                init = os.path.normpath(init) if init and os.path.isdir(init) else None
                result['path'] = pick_folder('选择影之诗安装目录（包含 *_Data 文件夹的那一层）', init)
            except Exception as ex:
                result['error'] = str(ex)

        t = threading.Thread(target=dlg, daemon=True)
        t.start()
        t.join()
        if result.get('error'):
            raise ApiError('无法打开文件夹选择框：' + result['error'], 500)
        path = result.get('path')
        if not path:
            return {'path': None, 'state': self.state()}
        return {'path': os.path.normpath(path), 'state': self.set_game_dir(path, auto_check=False)}
