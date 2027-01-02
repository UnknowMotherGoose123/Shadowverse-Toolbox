"""本地界面服务：Python 标准库 HTTP 服务 + Edge 应用窗口（无边框浏览器窗口）。

    python -m svwb_skinswap [--game DIR] [--port N] [--web-dir DIR] [--data-dir DIR] [--demo] [--no-browser]

--demo：只读演示模式，替换/还原只模拟进度，不写任何游戏文件（界面开发用）。

2026-12-21 拆开（原来 7000 多行一个文件）：
  server_base.py     类定义之前的全部内容（常量、工具函数）+ Backend 要用的启动器 / 浏览器 / 构建号等函数
  server_hooks.py    game_running / detect_game_dirs 的转接（见下）
  server_config.py   ConfigMixin：配置和日志、用过的数据目录、游戏目录、国服 / 国际服切换、配置方案（保存 / 载入 / 导入导出）
  server_content.py  ContentMixin：背景图、登录界面、皮肤目录和预览、一代主战者和卡背等
  server_content_cards.py / server_content_mods.py / server_content_stages.py：卡牌和头像、第三方 Mod、战场背景
  server_tasks.py    TasksMixin：后台任务：一键替换、增量替换、按组替换、全部还原、游戏开着时等关闭后自动执行
  server_tracker.py  TrackerMixin：记牌器小窗、120 帧开关、国际服口令
  server_record.py   RecordMixin：战绩页（按卡组的胜率）
  server_system.py   SystemMixin：体检、工具新版本和更新包
  server.py          这里：导出 server_base 的全部名字（外面和测试照旧用 server.xxx），组装 Backend
                     （__init__、state 留在这里），Handler、Server 和启动流程
手机外壳会改写 server.game_running、server.detect_game_dirs（svapp.py）：混入模块经 server_hooks 每次都来这里取，
这个文件里的代码直接用这里的名字，所以改写照样生效。
"""
from . import errlog, privacy, smoke
from . import memuse  # noqa: F401  要在 numpy 之前（见 memuse.py）
from . import server_base as _server_base

# server_base 的全部名字（包括带下划线的内部名字、导入的模块）都在 server 上
globals().update({_k: _v for _k, _v in vars(_server_base).items() if not _k.startswith('__')})

# 这个文件里的代码自己用到的（显式写出来，读代码和检查工具都看得到出处）
from .server_base import (_free_gb, _phone_key, _writable, ApiError, app_dir, APP_ID, APP_NAME, argparse, build_id,
    BaseHTTPRequestHandler, check_components, checkupmod, clean_env, code_id, custom_cards_sig, deque, detect_game_dirs, exe_replaced,
    find_browser, find_launcher, find_persistent, fps, fps_intl, hotpatch, json, mimetypes, norm_parts, os,
    PART_KEYS, PHONE_COOKIE, pick_data_dir, played_game_dirs, PREFERRED_PORT, re, resource_dir, same_dir,
    SkinSwapper, SLEEVE_PARTS, stagemod, start_browser, STATIC_TYPES, subprocess, swap_list, swap_record, sys,
    thirdmod, threading, ThreadingHTTPServer, time, traceback, trackerwin, updates, urllib, VERSION, webwin, xstyle)  # noqa: E402,F811
from .server_config import ConfigMixin  # noqa: E402
from .server_content import ContentMixin  # noqa: E402
from .server_tasks import TasksMixin  # noqa: E402
from .server_tracker import TrackerMixin  # noqa: E402
from .server_record import RecordMixin  # noqa: E402
from .server_system import SystemMixin  # noqa: E402


class Backend(ConfigMixin, ContentMixin, TasksMixin, TrackerMixin, RecordMixin, SystemMixin):
    def __init__(self, data_dir, demo=False):
        self.data_dir = data_dir
        xstyle.set_data_dir(data_dir)           # 下载的联动风格数据包放在数据目录（2.5.4 起不随工具分发）
        self.cfg_path = os.path.join(data_dir, 'config.json')
        self.cache_dir = os.path.join(data_dir, 'cache')
        self.demo = demo
        self.lock = threading.RLock()
        self.cfg = self._load_cfg()
        self._mark_first_use()
        self._keep_good_cfg()
        keeps = [p for p in ([self.cfg.get('classic_pack')] + list(self.cfg.get('classic_patches') or [])) if p and os.path.isfile(p)]
        if keeps:
            self._clean_classic_dir(keeps)          # 上次换数据包时没删掉的旧包（当时还被打开着）
        self.sw = None
        self.game_error = None
        self.skins = []
        self.skins_ver = 0
        self.loading = False
        self.task = None
        self.result = None
        self.result_seq = 0
        self._lost_pend = None
        self._lost_kind = None
        self._lost_pending_notice()     # 要在载入游戏目录（_start_catalogue）之前取出标记
        self.logs = deque(maxlen=1500)
        self.log_seq = 0
        self.log_file = os.path.join(self.data_dir, 'recent.log')
        self.running = None
        # 2026-12-11 游戏开着时点「一键替换」/「全部还原」：记下待办，后台看到游戏退出后自动开始（以前只报错让人干等）。
        # 2026-12-11 手机版也开：外壳的文件服务能查游戏进程（pidof），从最近任务里划掉游戏就算关闭；
        # 工具被切到后台时安卓可能把它冻住，回到工具后接着等、接着开始。「现在关闭游戏」手机上要新外壳（见 can_close）。
        # 待办只留一个（再点会覆盖），只放内存：工具关了就作废，免得下次打开时突然自己开始替换
        self.can_wait = (os.name == 'nt' or self.is_phone()) and not demo
        self._can_close = None
        # {'kind': 'apply'|'revert', 'groups', 'clear_plan', 'label', 'since', 'closing'}；赋值走 pending 属性（手机版顺带记标记）
        self._pending = None
        # 2026-12-11 复核：连续几轮没看到游戏进程（游戏自己重启、启动器退出到游戏起来之间有一两秒空档，单看一轮会误判成已关闭）
        self.gone_rounds = 0
        self.gone_since = None
        # 用户手动开始替换/还原的次数：_run_pending 据此判断「正在执行」是不是被用户抢先了（那样待办就作废，不放回去）
        self.user_task_seq = 0
        self.img_locks = {}
        self.prewarm = {'done': 0, 'total': 0}
        self.demo_applied = []
        self.health = None          # 最近一次检查：{'need': bool, 'reason': str, 'time': ts, 'game': 原因是游戏覆盖了文件}
        # 2026-12-11 游戏更新了文件，替换失效了——游戏开着时下载了新主数据，工具只在打开时检查，
        # 一直显示「替换已是最新」。现在游戏开着时每 20 秒看一眼资源索引（只比修改时间，变了才读），游戏退出后再完整查一次
        self._probe_at = 0.0
        self._probe_meta = None
        self._exit_check_due = False
        self.meta_info = None       # 资源索引是否被游戏重置：{'broken','needGb','canRestore'}
        self.foreign_info = None    # 被别的 Mod 改过的主战者文件（启动后后台核对）：{'n','skins','master'}，界面顶部提示 + 一键还原原版
        self.foreign_checked = None  # 上面那次核对完成的时间（体检里区分「没发现」和「还没核对完」）
        # 体检（2026-12-14）：最近一次游戏日志里有已知错误（开局被踢、资源同步失败）时给顶部横幅的提示，见 _refresh_checkup_alert
        self.checkup_alert = None
        self._log_scanner = checkupmod.LogScanner()
        self._checkup_lock = threading.Lock()
        self.env_problem = None     # 运行环境的问题（组件没解压全、磁盘快满）：{'level','text'}，界面顶部提示
        self.last_seen = time.time()
        self.bye_at = None
        self.phone_key = _phone_key() if self.is_phone() else ''      # 手机版：接口口令，见 _phone_key
        self.phone_armed = False                # 收到过带口令的请求：之后不带口令的一律不收
        self._trk_mem = None                    # 国际服记牌器：(同下, memtracker.Live, 卡牌资料)
        self._trk = None                        # 记牌器：(游戏目录+主数据, cardtracker.Live, 卡牌资料)
        self._trk_in = None                     # 记牌器补丁在不在游戏里：(代码文件时间, 结果)
        self._trk_tail = None                   # 手机记牌器：phonelog.Tail
        self._trk_lock = threading.Lock()
        self._trk_rect, self._trk_rect_at = None, 0     # 小窗上次看到的大小和位置
        self.quit_event = threading.Event()
        self.app_update = None      # 工具新版本检查结果
        self.app_update_checking = False
        self.httpd = None           # main() 里设置；自动更新重启前要先关掉它让出端口
        self.port = None
        self.fps = None            # 120 帧补丁状态（读游戏文件，只在需要时刷新）
        self.found_dirs = None     # 电脑上找到的 {'cn': 国服目录, 'intl': 国际服目录}（后台扫一次）
        if not demo and os.name == 'nt':
            threading.Thread(target=self._found_dirs, daemon=True).start()
        # 免模拟器启动：MuMu 合作版的启动器（launcher.exe）路径，找不到为 None（手机版也是 None）
        try:
            self.launcher = find_launcher(self.cfg.get('launcher_path')) if os.name == 'nt' and not demo else None
        except Exception:
            self.launcher = None
        self._launch_cache = None   # (game_dir, launcher, info) 缓存，避免 state() 轮询反复扫盘
        self._launched_at = 0.0     # 上次点击启动游戏的时间，防短时间内连点重复拉起
        if self._cfg_trouble:       # 配置读不了（_load_cfg 时还不能写日志）
            self.env_problem = {'level': 'danger', 'text': self._cfg_trouble}
            self.log(self._cfg_trouble, 'error')
        self.whats_new = None       # 刚升级过：这次要弹出的更新公告
        self.upgrade_notice = None  # 工具升级后要重做替换：合并成一条提示（见 _upgrade_check）
        self._inc_plan = None       # 「一键替换」这次要改哪几项（后台算，见 _inc_plan_info）
        self._inc_plan_busy = False
        self._patch_need_full = ''  # 更新包装不上（需要完整安装包）的版本号：之后改走完整更新
        if not demo and os.name == 'nt':
            threading.Thread(target=self._check_env, daemon=True).start()
        threading.Thread(target=self._watch_game, daemon=True).start()
        if not demo:
            t = threading.Timer(3.0, lambda: self.check_app_update(auto=True))
            t.daemon = True
            t.start()
            self._init_whats_new()

    def _mark_first_use(self):
        """没有配置文件就是第一次使用：选好目录后先给用户看一遍检查结果（见 guide）。没走完就关掉，下次继续。"""
        if not self.demo and not any(os.path.exists(self.cfg_path + x) for x in ('', '.bak')):
            self.cfg['guide'] = True

    def _init_whats_new(self):
        """优先使用随包公告。旧客户端曾在联网前写入 last_version，它不能证明用户读过公告。"""
        from .version import RELEASE_NOTES

        last = self.cfg.get('last_version') or ''
        if self.cfg.get('whats_new_seen') == VERSION:
            return
        if last and updates.parse_version(last) > updates.parse_version(VERSION):
            return
        local = RELEASE_NOTES.get(VERSION)
        if local:
            self.whats_new = {'from': last if last != VERSION else '', 'to': VERSION,
                              'notes': [{'version': VERSION, 'notes': local}]}
            return
        if last == VERSION or (not last and not os.path.exists(self.cfg_path)):
            self.cfg['last_version'] = VERSION
            if not last:
                try:
                    self._save_cfg()
                except OSError as ex:
                    self.log(f'保存初始版本失败：{ex}', 'debug')
            return

        def run():
            try:
                notes = updates.release_notes(last, VERSION, f'Shadowverse-Toolbox/{VERSION}')
            except Exception as ex:
                self.log(f'取更新说明失败：{ex}', 'debug')
                return
            notes = [n for n in notes if n.get('notes')]
            if notes:
                with self.lock:
                    self.whats_new = {'from': last, 'to': VERSION, 'notes': notes}
                self.log(f'已更新到 v{VERSION}' + (f'（之前是 v{last}）' if last else ''), 'ok')

        threading.Thread(target=run, daemon=True).start()

    def diag(self):
        """只读的诊断报告（手机版由 svapp 换成真正的实现）。"""
        raise ApiError('电脑版没有诊断功能')

    def ack_whats_new(self):
        with self.lock:
            if self.whats_new:
                self.cfg.update(last_version=VERSION, whats_new_seen=VERSION)
                try:
                    self._save_cfg()
                except OSError as ex:
                    self.log(f'无法保存公告已读状态：{ex}', 'debug')
                self.whats_new = None
        return self.state()

    # ------------------------------------------------------------ state
    def _applied_all(self):
        if self.demo:
            return list(self.demo_applied)
        if not self.sw:
            return []
        return [list(x) for x in self.sw.state.get('applied', [])]

    def _applied(self):
        """已生效的主战者换皮（不含主页插画替换；被主页插画替换占用的「主页」部分按方案里的显示）。"""
        plan = {(a, b): parts for a, b, parts in swap_list(self.cfg.get('swaps', []))}
        homes = {a for a, _ in self._home_pairs()}
        out = []
        for a, b, parts in swap_list(self._applied_all()):
            if parts in (('home',), SLEEVE_PARTS) or str(b).startswith(thirdmod.MOD_PREFIX):
                continue
            if a in homes and (a, b) in plan:
                parts = plan[(a, b)]
            out.append(swap_record(a, b, parts))
        return out

    def _home_applied(self):
        return [[a, b] for a, b, parts in swap_list(self._applied_all()) if parts == ('home',)]

    def _sleeve_pairs(self):
        """卡背替换方案 [(目标卡背, 来源卡背)]（cfg['sleeves']）。"""
        out, seen = [], set()
        for x in self.cfg.get('sleeves') or []:
            a, b = str(x[0]), str(x[1])
            if a and b and a != b and a not in seen:
                seen.add(a)
                out.append((a, b))
        return out

    def _sleeve_applied(self):
        return [[a, b] for a, b, parts in swap_list(self._applied_all()) if parts == SLEEVE_PARTS]

    def _home_pairs(self):
        out, seen = [], set()
        for x in self.cfg.get('home_swaps') or []:
            a, b = str(x[0]), str(x[1])
            if a and b and a != b and a not in seen:
                seen.add(a)
                out.append((a, b))
        return out

    def _mods_dir(self):
        return os.path.join(self.data_dir, 'mods')

    def _mods_plan(self):
        """第三方 Mod 方案 [(目标皮肤 ID, mod_id, parts_tuple_or_None)]。"""
        out, seen = [], set()
        mdir = self._mods_dir()
        for x in self.cfg.get('mods') or []:
            try:
                a = str(x.get('target', '') if isinstance(x, dict) else x[0])
                mid = thirdmod.norm_mod_id(x.get('modId', '') if isinstance(x, dict) else x[1])
                raw_p = x.get('parts') if isinstance(x, dict) else (x[2] if len(x) > 2 else None)
            except (IndexError, TypeError, AttributeError):
                continue
            m = thirdmod.load_mod(mdir, mid) if a and mid and a not in seen else None
            if not m or thirdmod.mod_kind(m) == 'sleeve':      # 卡背 Mod 在「卡背」页里选，不当主战者来源
                continue
            seen.add(a)
            out.append((a, mid, norm_parts(raw_p)))
        return out

    def _mods_applied(self):
        return [
            {'target': a, 'modId': str(b)[len(thirdmod.MOD_PREFIX):], 'parts': list(parts) if parts else None}
            for a, b, parts in swap_list(self._applied_all())
            if str(b).startswith(thirdmod.MOD_PREFIX) and parts != SLEEVE_PARTS
        ]

    def _mod_name(self, mod_id):
        m = thirdmod.load_mod(self._mods_dir(), mod_id)
        return m['name'] if m else str(mod_id)

    def mods_payload(self):
        mdir = self._mods_dir()
        items = []
        for m in thirdmod.list_mods(mdir):
            items.append({
                'id': m['id'],
                'name': m['name'],
                'kind': thirdmod.mod_kind(m),          # 'leader' 主战者 / 'sleeve' 卡背（卡背 Mod 在「卡背」页里用）
                'author': m.get('author') or '',
                'origId': m['orig_id'],
                'origName': self._name(m['orig_id']) if m.get('orig_id') else '',
                'cats': m.get('cats') or {},
                'assetCount': m.get('asset_count', 0),
                'unmatchedCount': m.get('unmatched_count', 0),
                'unmatched': m.get('unmatched') or [],
                'thumbUrl': f'/img/mod/{m["id"]}' if m.get('thumb') else '',
                'made': m.get('made', ''),
            })
        return {'mods': items}

    def _engine_swaps(self):
        """交给替换引擎的完整方案：主战者换皮 + 第三方 Mod + 主页插画替换 + 卡背。
        同一个目标皮肤同时选了第三方 Mod 时以第三方 Mod 为准；主页插画冲突以「主页插画」为准。"""
        homes = self._home_pairs()
        targets = {a for a, _ in homes}
        mods_p = self._mods_plan()
        mod_targets = {a for a, _, _ in mods_p}
        out = []
        for a, b, parts in swap_list(self.cfg.get('swaps', [])):
            if a in mod_targets:
                continue
            if a in targets and (parts is None or 'home' in parts):
                keep = [k for k in (parts or PART_KEYS) if k != 'home']
                if not keep:
                    continue
                a, b, parts = swap_list([(a, b, keep)])[0]
            out.append((a, b, parts))
        for a, mid, parts in mods_p:
            if a in targets and (parts is None or 'home' in parts):
                keep = [k for k in (parts or PART_KEYS) if k != 'home']
                if not keep:
                    continue
                parts = tuple(keep)
            out.append((a, thirdmod.MOD_PREFIX + mid, parts))
        out += [(a, b, ('home',)) for a, b in homes]
        out += [(a, b, SLEEVE_PARTS) for a, b in self._sleeve_pairs()]
        return out

    def _launch_info(self):
        """当前选定游戏目录能否直接启动及方式提示（按目录与启动器路径缓存，不拖慢 state() 轮询）。"""
        if os.name != 'nt' or self.demo:
            return {'ok': False, 'mode': '', 'tip': ''}
        g = self.cfg.get('game_dir') or ''
        key = (g, self.launcher or '')
        cached = self._launch_cache
        if cached and cached[0] == key:
            return cached[1]
        from . import gamelaunch
        try:
            info = gamelaunch.inspect_launch(g, launcher_path=self.launcher, demo=self.demo, scan_launcher=False)
        except Exception:
            info = {'ok': bool(self.launcher), 'mode': 'cn_launcher' if self.launcher else '', 'tip': ''}
        self._launch_cache = (key, info)
        return info

    def state(self):
        with self.lock:
            applied = self._applied()
            plan = self.cfg.get('swaps', [])
            eng = self._engine_swaps()
            eng_applied = swap_list(self._applied_all())
            linfo = self._launch_info()
            return {
                'app': {'id': APP_ID, 'name': APP_NAME, 'version': VERSION, 'demo': self.demo, 'build': build_id(),
                        'dataDir': self.data_dir},
                'game': {'dir': self.cfg.get('game_dir', ''), 'ok': self.sw is not None,
                         'persist': self.sw.persist if self.sw else None,
                         'error': self.game_error, 'running': self.running,
                         'launcher': bool(linfo.get('ok')),
                         'launchMode': linfo.get('mode', ''),
                         'launchTip': linfo.get('tip', ''),
                         'resourceDownloader': self.has_resource_downloader(),
                         # 2026-12-11 canWait：游戏开着时可以「等游戏关闭后自动替换」；pending：记下的待办
                         # canClose：能「现在关闭游戏」（电脑版；手机版要外壳的文件服务有 forceStop）；phone：界面按手机说法提示
                         'canWait': self.can_wait, 'canClose': self.can_close(), 'phone': self.is_phone(),
                         'intl': bool(self.sw and not self.demo and self.sw.is_intl()),
                         # 全部还原以后还留着记录 = 有文件没还原成（备份丢了），按钮要还能再点
                         'unreverted': (len(self.sw.state.get('files') or {}) + bool(self.sw.state.get('title_left')) + self.sw.state.get('code_left', 0) if self.sw and not self.demo
                                        and not self.sw.state.get('time') else 0),
                         'goldOk': bool(not self.sw or self.demo or self.sw._can_gold()),
                         'foilOk': bool(not self.sw or self.demo or self.sw._can_foil()),
                         'cardArtOk': bool(not self.sw or self.demo or self.sw._can_card_art()),
                         'pending': self._pending_info()},
                'options': {'autoRescan': bool(self.cfg.get('auto_rescan', True)),
                            'diagBattle': bool(self.cfg.get('diag_battle', False))},
                'titleScreen': self._title_info(),
                'petShow': self._pet_info(),
                'ui': dict(self.cfg.get('ui') or {}, bg=self._bg_ver()),
                'server': self.server_info(),
                'plan': [self._plan_item(x) for x in swap_list(plan)],
                'applied': [self._plan_item(x) for x in swap_list(applied)],
                # 二代换皮里打开了「一代进化动画」的目标皮肤；evoApplied = 已经替换进游戏的进化卡牌放左上角名单
                'swapEvo1': self._swap_evo1(),
                'evoApplied': [str(x) for x in ((self.sw.applied_evo1() or []) if self.sw and not self.demo else [])],
                'parts': PART_KEYS,
                'dirty': (sorted(swap_list(eng), key=repr) != sorted(eng_applied, key=repr)
                          or sorted(self._card_art_eff()) != sorted(self._card_art_applied())
                          or self._card_style() != self._card_style_applied()
                          or self._style_rename() != self._style_rename_applied()
                          or self._frame_gold_eff() != self._frame_gold_applied()
                          or self._card_setfx_eff() != self._card_setfx_applied()
                          or self._foil_scenes_eff() != self._foil_scenes_applied()
                          or self._names() != self._names_applied()
                          or self._avatar() != self._avatar_applied()
                          or self._card_quiet_eff() != self._card_quiet_applied()
                          or self._card_faces_eff() != self._card_faces_applied()
                          or custom_cards_sig(self._custom_cards()) != custom_cards_sig(self._custom_cards_applied())
                          or stagemod.stages_sig(self._stages()) != stagemod.stages_sig(self._stages_applied())
                          or self._stage_swaps_want() != self._stage_swaps_applied()
                          or self._sleeve_fx_want() != (self.sw.applied_sleeve_fx() if self.sw and not self.demo else {})
                          or bool(self.sw and not self.demo and self.sw.style_voice_sig() != self.sw.applied_style_voice())
                          or self._classic_plan() != self._classic_applied()
                          or bool(self._classic_applied() and self.sw and not self.demo
                                  and self.sw.applied_noframe()
                                  != sorted(set(self._classic_noframe()) & {a for a, _c in self._classic_plan()}))
                          or bool(self._classic_applied() and self.sw and not self.demo
                                  and self.sw.applied_addframe() != self.sw.classic_addframe_effective(self._classic_plan()))
                          or bool(self._classic_applied() and self.sw and not self.demo
                                  and self.sw.applied_adjust() != self.sw.classic_adjust_effective(self._classic_plan()))
                          or bool(self.sw and not self.demo
                                  and (self.sw.applied_evo1() or []) != self.sw.evo1_ids(eng, self._classic_plan()))
                          or bool(self.sw and not self.demo and self.sw.logic_stale())
                          or bool(self.sw and not self.demo and (self.sw.title_pending() or self.sw.pet_pending()))),
                'classic': self._classic_state(),
                'cardArt': self._card_art(),
                'cardArtApplied': self._card_art_applied(),
                'cardQuiet': [int(c) for c in self.cfg.get('card_quiet') or []],
                'cardQuietApplied': self._card_quiet_applied(),
                'cardSetfx': self._card_setfx(),
                'cardSetfxEff': self._card_setfx_eff(),
                'cardSetfxApplied': self._card_setfx_applied(),
                'cardStyle': {str(k): v for k, v in self._card_style().items()},
                'cardStyleApplied': {str(k): v for k, v in self._card_style_applied().items()},
                'cardStyleRename': self._style_rename(),
                'cardStyleRenameApplied': self._style_rename_applied(),
                'xstylePack': self.xstyle_pack_state(),
                'barPad': self.bar_pad(),
                'homeSwaps': [{'target': a, 'source': b} for a, b in self._home_pairs()],
                'homeApplied': [{'target': a, 'source': b} for a, b in self._home_applied()],
                **self._sleeves_state(),
                'cards1': self._cards1_state(),
                'cardStyleKeepVoice': [int(c) for c in self.cfg.get('card_style_keepvoice') or []],
                'cardStyleFaceVoice': [int(c) for c in self.cfg.get('card_style_facevoice') or []],
                'cardStyleVoice': self.cfg.get('card_style_voice', True) is not False,
                'frameGoldCards': self._frame_gold(),
                'frameGoldApplied': self._frame_gold_applied(),
                'foilScenes': self._foil_scenes(),
                'foilScenesApplied': self._foil_scenes_applied(),
                'names': {str(k): str(v) for k, v in self._names().items()},
                'namesApplied': {str(k): str(v) for k, v in self._names_applied().items()},
                'avatar': self._avatar(),
                'avatarApplied': self._avatar_applied(),
                'cardFaces': [{'target': a, 'source': b, 'voice': v, 'foil': f, 'name': nm} for a, b, v, f, nm in self._card_faces()],
                'cardFacesEff': [{'target': a, 'source': b, 'voice': v, 'foil': f, 'name': nm}
                                 for a, b, v, f, nm in self._card_faces_eff()],
                'cardFacesApplied': [{'target': a, 'source': b, 'voice': v, 'foil': f, 'name': nm}
                                     for a, b, v, f, nm in self._card_faces_applied()],
                'customCards': self._custom_cards_state(),
                'stages': self._stages_state(),
                'stagesApplied': self._stages_state(self._stages_applied()),
                # {组: 原因}：上次替换时没换成的（界面不能显示成「已生效」）
                'failed': dict(self.sw.state.get('failed') or {}) if self.sw and not self.demo else {},
                'stageSwaps': self._stage_swaps(),
                'stageSwapsApplied': self._stage_swaps_applied(),
                'customCardsApplied': self._custom_cards_state(self._custom_cards_applied()),
                'mods': self.mods_payload()['mods'],
                'modPlan': [{'target': a, 'modId': mid, 'parts': list(p) if p else None} for a, mid, p in self._mods_plan()],
                'modApplied': self._mods_applied(),
                'skins': {'ver': self.skins_ver, 'loading': self.loading, 'count': len(self.skins)},
                'task': self._task_view(),
                'interrupted': self._interrupted_view(),
                'result': self.result,
                'logSeq': self.log_seq,
                'prewarm': dict(self.prewarm),
                'health': dict(self.health) if self.health else None,
                'meta': dict(self.meta_info) if self.meta_info else None,
                'envProblem': dict(self.env_problem) if self.env_problem else None,
                'exeReplaced': exe_replaced(),
                # 游戏实际运行的是另一份安装（选错了目录，替换没效果）：界面顶部提示「换成它」
                'playedDir': getattr(self, 'played_dir', None),
                'foreign': dict(self.foreign_info) if self.foreign_info else None,
                'appUpdate': dict(self.app_update or {}, checking=self.app_update_checking, current=VERSION,
                                  canInstall=self.can_install()[0], installWhy=self.can_install()[1],
                                  mode=self.update_mode(), phone=self.is_phone(),
                                  installerNeed=self.installer_need()[0], installerWhy=self.installer_need()[1]),
                'fps': dict(self.fps, want=self.cfg.get('fps120')) if self.fps else None,
                'intl': self.intl_info(),
                'guide': bool(self.cfg.get('guide')),
                'whatsNew': dict(self.whats_new) if self.whats_new else None,
                'checkupAlert': dict(self.checkup_alert) if self.checkup_alert else None,
                # 「一键替换」这次只重做哪几项（mode: inc 只改有变化的 / full 整套）；算好之前是 None
                'incPlan': self._inc_plan_info(),
                'upgradeNotice': dict(self.upgrade_notice) if self.upgrade_notice else None,
            }

    @staticmethod
    def _plan_item(x):
        a, b, parts = x
        d = {'target': a, 'source': b}
        if parts is not None:
            d['parts'] = list(parts)          # 只替换这些部分；没有这个字段 = 全部替换
        return d

    def refresh_meta(self):
        sw = self.sw
        if not sw or self.demo:
            return
        try:
            info = sw.meta_status()
        except Exception as ex:
            info = {'broken': False, 'unreadable': True, 'error': str(ex)}
        with self.lock:
            changed = bool(info.get('broken')) != bool(self.meta_info and self.meta_info.get('broken'))
            new_err = info.get('unreadable') and info.get('error') != (self.meta_info or {}).get('error')
            self.meta_info = info
        if new_err:
            self.log(f'读不了游戏的资源索引（meta）：{info.get("error")}', 'error')
        if changed and info.get('broken'):
            self.log(f'检测到游戏的资源索引被重置（游戏会要求重新下载约 {info.get("needGb", 0)} GB）。'
                     + ('没有找到可用的备份。' if not info.get('canRestore') else
                        '缓存文件都还在。游戏上次登录时同步资源清单失败了，先启动一次游戏、出现下载提示时直接关掉，'
                        '再点顶部的“一键恢复”。' if info.get('syncFailed') else
                        '缓存文件都还在，点顶部的“一键恢复”即可。'), 'error')


class Handler(BaseHTTPRequestHandler):
    backend: Backend = None
    web_dir: str = None
    server_version = 'Shadowverse-Toolbox/' + VERSION
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    # ---------------------------------------------------------------- helpers
    # 页面只能执行工具自己的脚本文件：数据包、第三方 Mod 里的文字万一漏了转义，也跑不起来脚本。
    # 写在标签里的样式照常可用；data: 和 blob: 只给图片、字体和声音
    CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
           "font-src 'self' data:; media-src 'self' data: blob:; object-src 'none'; base-uri 'none'; form-action 'none'; "
           "frame-ancestors 'self'")

    def _send(self, status, body: bytes, ctype, headers=None):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        if ctype.startswith('text/html'):
            self.send_header('Content-Security-Policy', self.CSP)
        self.send_header('Content-Length', str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self._send(status, body, 'application/json; charset=utf-8', {'Cache-Control': 'no-store'})

    JSON_MAX = 64 << 20            # 普通接口：图片前端限 30 MB，base64 后约 40 MB
    MOD_JSON_MAX = 1 << 30         # 拖进来的第三方 Mod 压缩包（base64）可能很大

    def _body(self, limit=None):
        """读 JSON 请求体。2026-12-15 安全修复：限制大小（以前多大都整个读进内存），
        Content-Type 必须是 application/json（工具自己的界面都这样发）。"""
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n < 0 or n > (limit or self.JSON_MAX):
            self.close_connection = True         # 请求体没读，这个连接不能再复用
            raise ApiError('请求太大', 413)
        if not n:
            return {}
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype != 'application/json':
            self.close_connection = True
            raise ApiError('请求格式错误', 415)
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode('utf-8') or '{}')
        except Exception:
            raise ApiError('请求格式错误')

    LOCAL_NAMES = ('127.0.0.1', 'localhost', '::1')
    API_HEADER = 'X-SVWB'          # 工具自己的界面每个 POST 都带；别的网站跨站带自定义头要先预检，本服务不回应预检

    def _from_local(self):
        """2026-12-15 安全修复：只接受工具自己窗口发来的请求。
        Host 必须是本机名（防 DNS 重绑定：恶意域名解析到 127.0.0.1 时 Host 是那个域名）；
        带 Origin 时必须是本机、同一个端口（防别的网页、本机别的网页服务跨站发请求）。"""
        my_port = self.server.server_address[1]
        try:
            hp = urllib.parse.urlsplit('//' + (self.headers.get('Host') or ''))
            if hp.hostname not in self.LOCAL_NAMES or hp.port not in (None, my_port):
                return False
            origin = self.headers.get('Origin')
            if origin is not None:
                op = urllib.parse.urlsplit(origin)
                if op.hostname not in self.LOCAL_NAMES or op.port != my_port:
                    return False                 # Origin: null 也不收
        except ValueError:
            return False
        return True

    def _phone_ok(self, strict=False):
        """手机版：请求带没带这次启动的口令（电脑版不用，直接通过）。界面第一次带着口令来以后，不带的一律不收；
        界面还没带着口令来过时照旧放行（万一某台手机的网页存不了 Cookie，工具还能用），但 strict 的接口（能装代码、记牌器）不放行。"""
        b = self.backend
        if not b.is_phone():
            return True
        key = getattr(b, 'phone_key', '')
        import hmac
        for part in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if key and k == PHONE_COOKIE and hmac.compare_digest(v.encode('utf-8', 'replace'), key.encode()):
                b.phone_armed = True
                return True
        return not strict and not getattr(b, 'phone_armed', False)

    # 手机版：能改游戏、装代码、导入文件、带出日志的接口，没口令一律不收（GET、POST 同一份名单）
    PHONE_STRICT = frozenset((
        '/api/app_update/install_file', '/api/app_update/install', '/api/apply', '/api/revert', '/api/when_closed', '/api/dir',
        '/api/mods/upload', '/api/mods/import', '/api/mods/act', '/api/classic/upload', '/api/classic/import', '/api/cards1/import',
        '/api/sleeve1/import', '/api/custom_cards/upload', '/api/profiles', '/api/fps', '/api/restore_meta', '/api/restore_foreign',
        '/api/import_elsewhere', '/api/foreign_mods/export', '/api/cache/clear', '/api/log/export', '/api/checkup/export',
        '/api/checkup/save', '/api/diag'))

    def _phone_strict(self, path):
        return path in self.PHONE_STRICT or path.startswith('/api/tracker')         # 自己的卡组、手牌和战绩也算

    def _phone_refused(self, path):
        if self._phone_strict(path):
            return ApiError('手机的网页组件没有存下这次启动的口令，这个操作用不了。请彻底关掉工具箱重新打开；还不行就更新系统的 WebView', 403)
        return ApiError('只接受工具自己窗口发来的请求', 403)

    UPLOAD_MAX = 64 << 20          # 更新包约 4 MB，留足余量；再大的肯定不是更新包

    def _upload(self):
        """读二进制上传（拖进窗口的更新包，2026-12-08）。这个接口能装代码，所以只收本机界面发来的：
        Content-Type 必须是 zip/二进制（别的网站发不了这种跨站请求，浏览器会先预检，而本服务不回应预检），
        带 Origin 时必须是 127.0.0.1 / localhost（防止别的网页借 DNS 重绑定冒充本机）。"""
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        origin = self.headers.get('Origin') or ''
        host = urllib.parse.urlsplit(origin).hostname if origin else '127.0.0.1'      # Origin: null 也不收
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n < 0 or n > self.UPLOAD_MAX:
            self.close_connection = True         # 请求体没读，这个连接不能再复用
            raise ApiError(f'文件太大（{n / 1048576:.0f} MB），不是更新包（更新包只有几 MB）', 413)
        buf, left = bytearray(), n               # 先读完再判断：不读完就回错误，对方还在发送时会被重置连接、看不到原因
        while left > 0:
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                self.close_connection = True
                raise ApiError('文件没有传完整，请重试')
            buf += chunk
            left -= len(chunk)
        if ctype not in ('application/zip', 'application/x-zip-compressed', 'application/octet-stream'):
            raise ApiError('请求格式错误', 415)
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ApiError('只能从工具自己的窗口安装更新包', 403)
        return bytes(buf)

    def _classic_upload(self, receive=None):
        """拖进窗口的一代数据包（2026-12-11）：请求体就是 .svpack 本身，交给 Backend 边收边写，不读进内存。
        和 _upload 一样只收本机界面发来的二进制请求（别的网站发这种请求要先预检，本服务不回应预检）。"""
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        origin = self.headers.get('Origin') or ''
        host = urllib.parse.urlsplit(origin).hostname if origin else '127.0.0.1'
        name = os.path.basename(urllib.parse.unquote(self.headers.get('X-File-Name') or '')[:200].replace('\\', '/'))
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n <= 0 or ctype != 'application/octet-stream' or host not in ('127.0.0.1', 'localhost', '::1'):
            self.close_connection = True         # 请求体没读，这个连接不能再复用
            raise ApiError('请求格式错误', 415 if n > 0 else 400)

        class _Counted:                          # 记下读了多少，出错时把剩下的读掉，界面才能收到错误原因
            def __init__(self, f):
                self.f, self.got = f, 0

            def read(self, k):
                b = self.f.read(k)
                self.got += len(b)
                return b
        rd = _Counted(self.rfile)
        try:
            if receive:
                return receive(rd, n, name)
            path, msg = self.backend.receive_classic_upload(rd, n, name or '数据包')
            return {'path': path, 'name': name, 'msg': msg}
        except ApiError:
            # 不读完就回错误，浏览器还在发送时会被重置连接、只看到「上传中断」；本机回环读完剩下的很快
            left = n - rd.got
            try:
                while left > 0:
                    b = self.rfile.read(min(left, 8 << 20))
                    if not b:
                        self.close_connection = True
                        break
                    left -= len(b)
            except OSError:
                self.close_connection = True
            raise
        except BaseException:
            self.close_connection = True         # 意外出错：请求体可能没读完，这个连接不能再复用
            raise

    def _touch(self):
        self.backend.last_seen = time.time()
        self.backend.bye_at = None          # 页面刷新时会先发 bye 再重新连上，连上了就不算关闭

    # ---------------------------------------------------------------- GET
    def do_HEAD(self):
        self.do_GET()

    # 不带参数、直接返回 JSON 的接口：地址 → Backend 的方法名
    GET_PLAIN = {
        '/api/state': 'state',
        '/api/skins': 'skins_payload',
        '/api/homes': 'homes_payload',
        '/api/sleeve_list': 'sleeves_payload',
        '/api/pets': 'pets_payload',
        '/api/stage_list': 'stage_list',
        '/api/stage_swap_list': 'stage_swap_list',
        '/api/card_styles': 'card_styles_payload',
        '/api/names': 'names_payload',
        '/api/avatar': 'avatar_payload',
        '/api/card_faces': 'card_faces_payload',
        '/api/cards1_list': 'cards1_payload',
        '/api/tracker': 'tracker',
        '/api/tracker/record': 'record',
        '/api/cards': 'cards_payload',
        '/api/checkup': 'checkup',
        '/api/guide': 'guide',
        '/api/profiles': 'profiles',
        '/api/groups': 'apply_groups',
        '/api/classic': 'classic_payload',
        '/api/mods': 'mods_payload',
        '/api/cache': 'cache_info',
    }
    POST_PLAIN = {
        '/api/browse': 'browse_dir',
        '/api/intl_key': 'capture_intl_key',
        '/api/launch': 'launch_game',
        '/api/resources/open': 'open_resource_downloader',
        '/api/tracker/open': 'tracker_open',
        '/api/tracker/stop': 'tracker_stop',
        '/api/tracker/record/clear': 'record_clear',
        '/api/xstyles_download': 'download_xstyles',
        '/api/apply/cancel': 'cancel_apply',
        '/api/upgrade_notice/ack': 'ack_upgrade_notice',
        '/api/check': 'check',
        '/api/app_update': 'check_app_update',
        '/api/restart_replaced': 'restart_replaced',
        '/api/app_update/install': 'install_update',
        '/api/whats_new/ack': 'ack_whats_new',
        '/api/guide/done': 'guide_done',
        '/api/diag': 'diag_report',
        '/api/checkup/save': 'checkup_save',
        '/api/restore_meta': 'restore_meta',
        '/api/restore_foreign': 'restore_foreign',
        '/api/foreign_mods': 'foreign_mods',
        '/api/import_elsewhere': 'import_elsewhere',
        '/api/cache/clear': 'cache_clear',
    }

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(url.path)
        qs = urllib.parse.parse_qs(url.query)
        b = self.backend
        try:
            if not self._from_local():
                raise ApiError('只接受工具自己窗口发来的请求', 403)
            if path.startswith('/api/'):           # 图片、网页文件不核对口令：诊断（svdiag）自己也要读图片
                if not self._phone_ok(strict=self._phone_strict(path)):
                    raise self._phone_refused(path)
                self._touch()
                if path == '/api/ping':
                    return self._json({'app': APP_ID, 'version': VERSION, 'build': build_id(), 'code': code_id()})
                if path in self.GET_PLAIN:
                    return self._json(getattr(b, self.GET_PLAIN[path])())
                if path == '/api/avatar_thumb':
                    nm = (qs.get('name') or [''])[0]
                    return self._send(200, b.avatar_thumb_bytes(nm), 'image/webp', {'Cache-Control': 'no-store'})
                if path == '/api/avatar_icon':
                    return self._send(200, b.avatar_icon_bytes((qs.get('kind') or [''])[0], (qs.get('id') or [''])[0]),
                                      'image/png', {'Cache-Control': 'max-age=86400'})

                if path == '/api/log':
                    return self._json(b.logs_after(int((qs.get('after') or ['0'])[0] or 0)))
                if path == '/api/log/export':
                    txt = privacy.scrub(b.export_logs()).encode('utf-8-sig')
                    fname = f'svwb-toolbox-log-{time.strftime("%Y%m%d-%H%M%S")}.txt'
                    return self._send(200, txt, 'text/plain; charset=utf-8', {
                        'Cache-Control': 'no-store',
                        'Content-Disposition': f'attachment; filename="{fname}"',
                    })
                if path == '/api/checkup/export':
                    # 体检报告压缩包（2026-12-14）：电脑版浏览器下载；手机版走 POST /api/checkup/save 存到「下载」文件夹
                    data, fname, _res = b.checkup_zip()
                    return self._send(200, data, 'application/zip', {
                        'Cache-Control': 'no-store',
                        'Content-Disposition': f"attachment; filename=\"checkup.zip\"; filename*=UTF-8''{urllib.parse.quote(fname)}",
                    })
                if path == '/api/preview':
                    return self._json(b.preview((qs.get('target') or [''])[0], (qs.get('source') or [''])[0]))
                if path == '/api/detect':
                    dirs = b.detect()
                    result = {'dirs': dirs}
                    if b.is_phone():
                        from . import phonedirs
                        result['compatibility'] = phonedirs.compatibility(dirs)
                    return self._json(result)
                if path == '/api/classic/preview':
                    # 位置调整预览（2026-12-08）：?id=一代ID&kind=class|vs&x=&y=&s=，界面拖滑块时防抖请求
                    q1 = lambda k, d='': (qs.get(k) or [d])[0]
                    data = b.classic_preview(q1('id'), q1('kind'), {'x': q1('x', '0'), 'y': q1('y', '0'), 's': q1('s', '1')})
                    if data is None:
                        return self._send(404, b'', 'image/jpeg', {'Cache-Control': 'no-store'})
                    return self._send(200, data, 'image/jpeg', {'Cache-Control': 'max-age=3600'})
                if path == '/api/sleeve_fx':          # 一代动态卡背特效亮度的预览：参数；带 &tex= 是贴图原始数据
                    sid, tex = (qs.get('id') or [''])[0], (qs.get('tex') or [''])[0]
                    if not tex:
                        return self._json(b.sleeve_fx_payload(sid))
                    return self._send(200, b.sleeve_fx_texture(sid, tex), 'application/octet-stream', {'Cache-Control': 'max-age=3600'})
                if path == '/api/classic/adjust_geom':
                    # 位置调整预览图的几何信息（2026-12-14）：拖动像素 ↔ 调整值换算用
                    return self._json(b.classic_adjust_geom((qs.get('id') or [''])[0]))
                if path == '/api/classic/preview_low':
                    # 低画质对战开场静态图预览（2026-12-14）：?id=&x=&y=&s=[&size=像素][&fmt=png]，不给 size 的 png 是原尺寸原图
                    q1 = lambda k, d='': (qs.get(k) or [d])[0]
                    fmt = 'PNG' if q1('fmt').lower() == 'png' else 'JPEG'
                    try:
                        size = int(q1('size', '0')) or None
                    except ValueError:
                        size = None
                    if fmt == 'JPEG' and not size:
                        size = 400
                    data = b.classic_preview_low(q1('id'), {'x': q1('x', '0'), 'y': q1('y', '0'), 's': q1('s', '1')}, size, fmt)
                    ctype = 'image/png' if fmt == 'PNG' else 'image/jpeg'
                    if data is None:
                        return self._send(404, b'', ctype, {'Cache-Control': 'no-store'})
                    return self._send(200, data, ctype, {'Cache-Control': 'max-age=3600'})
                raise ApiError('未知接口', 404)
            m = re.fullmatch(r'/img/mod/(m_[A-Za-z0-9_-]+)', path)
            if m:
                p = thirdmod.thumb_path(b._mods_dir(), m.group(1))
                if not p:
                    return self._send(404, b'', 'image/webp', {'Cache-Control': 'no-cache'})
                with open(p, 'rb') as fp:
                    ctype = 'image/png' if p.endswith('.png') else 'image/webp'
                    return self._send(200, fp.read(), ctype, {'Cache-Control': 'max-age=86400'})
            m = re.fullmatch(r'/classic/([a-z]+)/(\d{1,10})\.webp', path)
            if m:
                data = b.classic_image(m.group(2), m.group(1))
                if data is None:
                    return self._send(404, b'', 'image/webp')
                return self._send(200, data, 'image/webp', {'Cache-Control': 'max-age=86400'})
            if path == '/title/custom.png':
                f = b.title_image_path()
                if not os.path.isfile(f):
                    return self._send(404, b'', 'image/png')
                with open(f, 'rb') as fp:
                    return self._send(200, fp.read(), 'image/png', {'Cache-Control': 'no-cache'})
            if path == '/bg':
                f, ctype = b.bg_file()
                if not f:
                    return self._send(404, b'', 'text/plain')
                with open(f, 'rb') as fp:
                    return self._send(200, fp.read(), ctype, {'Cache-Control': 'no-cache'})
            m = re.fullmatch(r'/img/stagesrc/([A-Za-z0-9_.-]+\.png)', path)
            if m:
                p = b.stage_file(m.group(1))
                if not p:
                    return self._send(404, b'', 'image/png', {'Cache-Control': 'no-cache'})
                with open(p, 'rb') as fp:
                    return self._send(200, fp.read(), 'image/png', {'Cache-Control': 'max-age=86400'})
            m = re.fullmatch(r'/img/customcard/([A-Za-z0-9_.-]+\.(?:png|jpg|jpeg|webp|bmp))', path)
            if m:
                p = b.custom_card_file(m.group(1))
                if not p:
                    return self._send(404, b'', 'image/png', {'Cache-Control': 'no-cache'})
                with open(p, 'rb') as fp:
                    return self._send(200, fp.read(), 'image/png', {'Cache-Control': 'max-age=86400'})
            m = re.fullmatch(r'/img/card1/(\d{10})', path)
            if m:
                data = b.cards1_thumb(m.group(1))
                if not data:
                    return self._send(404, b'', 'image/jpeg', {'Cache-Control': 'no-cache'})
                return self._send(200, data, 'image/jpeg', {'Cache-Control': 'max-age=86400'})
            m = re.fullmatch(r'/img/([a-z]+)/((?:c1_)?\d{1,10})(?:\.webp)?', path)
            if m:
                return self._image(m.group(1), m.group(2))
            return self._static(path)
        except ApiError as ex:
            self._json({'error': str(ex), **(ex.data or {})}, ex.status)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as ex:
            traceback.print_exc()
            try:
                self._json({'error': memuse.TOO_MUCH if isinstance(ex, MemoryError) else f'内部错误：{ex}'}, 500)
            except Exception:
                pass  # 界面已经断开，回不了话

    def _image(self, kind, sid):
        p = self.backend.image(kind, sid)
        if not p:
            return self._send(404, b'', 'image/webp', {'Cache-Control': 'max-age=60'})
        etag = '"' + os.path.basename(p) + '"'
        if self.headers.get('If-None-Match') == etag:
            self.send_response(304)
            self.send_header('ETag', etag)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        with open(p, 'rb') as fp:
            data = fp.read()
        ctype = 'image/png' if p.endswith('.png') else 'image/webp'      # 手机版的 Pillow 存不了 WebP，存的是 PNG
        self._send(200, data, ctype, {'Cache-Control': 'max-age=86400', 'ETag': etag})

    def _static(self, path):
        if path in ('', '/'):
            path = '/index.html'
        root = os.path.abspath(self.web_dir)
        full = os.path.abspath(os.path.join(root, path.lstrip('/').replace('/', os.sep)))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._send(404, '找不到页面'.encode('utf-8'), 'text/plain; charset=utf-8')
        ext = os.path.splitext(full)[1].lower()
        ctype = STATIC_TYPES.get(ext) or mimetypes.guess_type(full)[0] or 'application/octet-stream'
        with open(full, 'rb') as fp:
            data = fp.read()
        self._send(200, data, ctype, {'Cache-Control': 'no-cache'})

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        b = self.backend
        try:
            # 2026-12-15 安全修复：以前 JSON 接口不看来源，任何网页都能跨站发 text/plain 请求（不用预检）
            # 改方案、开始替换、还原、换目录、退出工具
            if not self._from_local() or self.headers.get(self.API_HEADER) != '1':
                self.close_connection = True     # 请求体没读，这个连接不能再复用
                raise ApiError('只接受工具自己窗口发来的请求', 403)
            if not self._phone_ok(strict=self._phone_strict(path)):
                self.close_connection = True
                raise self._phone_refused(path)
            self._touch()
            if path == '/api/bye':
                b.bye_at = time.time()
                return self._json({'ok': True})
            if path == '/api/app_update/install_file':          # 请求体是更新包 zip 本身，不是 JSON
                name = urllib.parse.unquote(self.headers.get('X-File-Name') or '')[:200]
                return self._json(b.install_patch_file(self._upload(), os.path.basename(name.replace('\\', '/'))))
            if path == '/api/classic/upload':                   # 请求体是拖进来的 .svpack 本身（2026-12-11）
                return self._json(self._classic_upload())
            if path == '/api/mods/upload':                      # 请求体是 Mod 压缩包本身（2026-12-20）
                return self._json(self._classic_upload(b.receive_mod_upload))
            if path == '/api/custom_cards/upload':
                return self._json(self._classic_upload(b.receive_card_mod))
            body = self._body(self.MOD_JSON_MAX if path == '/api/mods/import' else None)
            if path == '/api/dir':
                return self._json(b.choose_dir(body.get('path', '')))
            if path == '/api/plan':
                return self._json(b.set_plan(body.get('plan')))
            if path == '/api/fps':
                return self._json(b.set_fps(body['fps'] if 'fps' in body else bool(body.get('on'))))
            if path == '/api/tracker/deck':
                return self._json(b.tracker_deck(body.get('key', '')))
            if path == '/api/tracker/win':
                return self._json(b.tracker_win(body))
            if path == '/api/tracker/install':
                return self._json(b.tracker_install(bool(body.get('on'))))
            if path == '/api/options':
                return self._json(b.set_options(body))
            if path == '/api/bg':
                return self._json(b.set_background(body))
            if path == '/api/title':
                return self._json(b.set_title(body))
            if path == '/api/pet':
                return self._json(b.set_pet(body))
            if path == '/api/title/image':
                return self._json(b.set_title_image(body))
            if path == '/api/server':
                return self._json(b.switch_server(body.get('kind')))
            if path == '/api/profiles':
                return self._json(b.profile_action(body))
            if path == '/api/classic/import':
                return self._json(b.import_classic(None))          # 路径只来自系统对话框（2026-12-15 安全修复）
            if path == '/api/classic/upload_check':
                return self._json(b.classic_upload_check(body.get('name') or '', body.get('size')))
            if path == '/api/classic/remove_patch':
                return self._json(b.remove_classic_patch(body.get('path')))
            if path == '/api/classic/plan':
                return self._json(b.set_classic(body.get('pairs')))
            if path == '/api/classic/adjust':
                return self._json(b.set_classic_adjust(body.get('id'), body.get('adjust') or {}))
            if path == '/api/swap_evo':
                return self._json(b.set_swap_evo(body.get('target'), bool(body.get('on'))))
            if path == '/api/classic/frames':
                return self._json(b.set_classic_frames(body.get('on')))
            if path == '/api/home_swaps':
                return self._json(b.set_home_swaps(body.get('pairs')))
            if path == '/api/sleeves':
                return self._json(b.set_sleeves(body.get('pairs')))
            if path == '/api/sleeve_fx':
                return self._json(b.set_sleeve_fx(body.get('id'), body.get('level')))
            if path == '/api/sleeve1/import':
                return self._json(b.import_sleeve1(None))          # 路径只来自系统对话框（2026-12-15 安全修复）
            if path == '/api/cards1/import':
                return self._json(b.import_cards1())               # 路径只来自系统对话框
            if path == '/api/card_faces':
                return self._json(b.set_card_faces(body.get('pairs')))
            if path == '/api/custom_cards':
                return self._json(b.set_custom_cards(body))
            if path == '/api/stages':
                return self._json(b.set_stages(body))
            if path == '/api/stage_swap':
                return self._json(b.set_stage_swap(body))
            if path == '/api/mods/import':
                # 路径只来自系统对话框，或界面上传的压缩包数据（2026-12-15 安全修复：不收请求体里的路径）
                return self._json(b.import_mod({k: v for k, v in body.items() if k != 'path'}))
            if path == '/api/mods/plan':
                return self._json(b.set_mods_plan(body.get('items')))
            if path == '/api/mods/act':
                return self._json(b.mod_action(body))
            if path == '/api/card_style':
                return self._json(b.set_card_style(body.get('styles'), body.get('keepVoice'), body.get('voice'),
                                                   body.get('goldCards'), body.get('faceVoice'), body.get('rename')))
            if path == '/api/names':
                return self._json(b.set_names(body.get('names')))
            if path == '/api/avatar':
                return self._json(b.set_avatar(body.get('list')))
            if path == '/api/card_art':
                return self._json(b.set_card_art(body.get('ids'), body.get('quiet')))
            if path == '/api/card_setfx':
                return self._json(b.set_card_setfx(body.get('ids')))
            if path == '/api/foil_scenes':
                return self._json(b.set_foil_scenes(body.get('scenes')))
            if path == '/api/apply':
                return self._json(b.apply(body.get('groups'), full=bool(body.get('full'))))
            if path == '/api/revert':
                return self._json(b.revert(clear_plan=body.get('clearPlan', True)))
            if path == '/api/when_closed':
                return self._json(b.when_closed(body.get('action'), body.get('kind'), body.get('groups'),
                                                body.get('clearPlan', True), bool(body.get('full'))))
            if path == '/api/foreign_mods/export':
                return self._json(b.export_foreign_mod(body))
            if path == '/api/open':
                return self._json(b.open_path(body.get('what'), body.get('code')))
            if path in self.POST_PLAIN:
                return self._json(getattr(b, self.POST_PLAIN[path])())
            if path == '/api/quit':
                b.quit_event.set()
                return self._json({'ok': True})
            raise ApiError('未知接口', 404)
        except ApiError as ex:
            self._json({'error': str(ex), **(ex.data or {})}, ex.status)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as ex:
            traceback.print_exc()
            try:
                self._json({'error': memuse.TOO_MUCH if isinstance(ex, MemoryError) else f'内部错误：{ex}'}, 500)
            except Exception:
                pass  # 界面已经断开，回不了话


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # 页面刷新/关闭时浏览器会直接掐断正在处理的请求（10053/10054），
        # 这是正常现象，别把 traceback 写进日志刷屏（2026-12-03 以前每次替换都有一堆）。
        ex = sys.exc_info()[1]
        if isinstance(ex, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def open_window(url, data_dir, theme='dark', log=None):
    """开主窗口：先用自己的无标题栏窗口（webwin），开不了就用 Edge/Chrome 的应用模式，都没有就用默认浏览器。返回窗口、进程或 None。"""
    w = webwin.open_window(url, data_dir, theme, log)
    if w:
        return w
    exe = find_browser()
    if exe:
        try:
            return start_browser(exe, url, data_dir, (1400, 900))
        except OSError:
            pass
    import webbrowser
    webbrowser.open(url)
    return None


def close_window(proc):
    """关掉 open_window 开的浏览器窗口（连同它的子进程）。

    不关的话：后台退出（关程序、更新、被新实例接管）以后那个窗口还留着，
    页面只会反复显示“与工具后台的连接中断 / 已重新连接到后台”，像出了故障一样。
    """
    if proc is None:
        return
    if isinstance(proc, webwin.Window):
        proc.close()
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return
    try:
        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
        return
    except Exception:
        pass  # 窗口可能已经关了
    try:
        proc.terminate()
    except OSError:
        pass


def _ping_info(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/ping', timeout=1.5) as r:
            d = json.loads(r.read().decode('utf-8'))
            return d if d.get('app') == APP_ID else None
    except Exception:
        return None


def _ping(port):
    return _ping_info(port) is not None


class StartQueue:
    """连点几下 exe 时排队启动：前一个还没占住端口、开好窗口，后一个就以为没有别的在运行，会再开一个后台，
    两个后台的设置互相覆盖。进程退出时系统会自动放行。"""
    NAME = 'SVWBSkinSwap_start'

    def __init__(self):
        self.k = self.h = None

    def enter(self, seconds=60):
        if os.name != 'nt':
            return
        import ctypes
        self.k = k = ctypes.WinDLL('kernel32')
        k.CreateMutexW.restype, k.CreateMutexW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k.ReleaseMutex.argtypes = k.CloseHandle.argtypes = [ctypes.c_void_p]
        self.h = k.CreateMutexW(None, 0, self.NAME)
        if self.h and k.WaitForSingleObject(self.h, int(seconds * 1000)) not in (0, 0x80):      # 0x80：前一个中途退出了
            k.CloseHandle(self.h)                # 等太久就不等了，照常启动
            self.h = None

    def leave(self):
        if self.h:
            self.k.ReleaseMutex(self.h)
            self.k.CloseHandle(self.h)
            self.h = None


def _replace_old_instance(port):
    """已经开着的是另一份程序（比如 exe 换成了新打包的、旧的还在后台）：没在替换的话让它退出，返回 True 由这份接手。
    旧的正在替换/还原就不打断，返回 False（照旧只开个窗口连过去）。"""
    info = _ping_info(port)
    # 2.6.6 及更早的后台没有 code，报的 build 又可能是换过以后的 exe 的（见 build_id）：没有 code 就当成旧的
    if not info or ('code' in info and info.get('build') == build_id()):
        return False
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/state', timeout=3) as r:
            if json.loads(r.read().decode('utf-8')).get('task'):
                return False
        req = urllib.request.Request(f'http://127.0.0.1:{port}/api/quit', data=b'{}', method='POST',
                                     headers={'Content-Type': 'application/json', Handler.API_HEADER: '1'})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        return False
    for _ in range(40):                   # 等旧的让出端口
        time.sleep(0.25)
        if not _ping(port):
            return True
    return False


def _alt_tmp_dir(need_gb=2.0):
    """临时目录所在盘空间不够时换一个：优先 exe 所在盘，其次剩余空间最多的本地盘。返回可写的目录或 None。"""
    import shutil
    import string
    import tempfile
    cur = os.path.splitdrive(os.path.abspath(tempfile.gettempdir()))[0].upper()
    cands = [os.path.join(app_dir(), 'svtoolbox_tmp')]
    drives = []
    for c in string.ascii_uppercase[2:]:
        root = c + ':' + os.sep
        try:
            drives.append((shutil.disk_usage(root).free, root))
        except OSError:
            pass
    cands += [os.path.join(r, 'svtoolbox_tmp') for _f, r in sorted(drives, reverse=True)]
    for d in cands:
        if os.path.splitdrive(d)[0].upper() == cur:
            continue
        free = _free_gb(os.path.splitdrive(d)[0] + os.sep)
        if free is None or free < need_gb:
            continue
        try:
            os.makedirs(d, exist_ok=True)
            if _writable(d):
                return d
        except OSError:
            pass
    return None


def relaunch_with_alt_tmp(argv=None):
    """单文件 exe 每次启动都把组件解压到临时目录（默认在 C 盘）。C 盘满了会解压不全，之后替换时一堆
    「No module named 'etcpak._etcpak_none'」/「xxhash._xxhash」（2026-12-04 两位用户的日志，85 项全部失败）。
    这里在启动最早检查：组件加载不了、或临时目录所在盘不到 1 GB，就把 TMP/TEMP 指到别的盘（exe 所在盘优先）
    重新启动自己，新进程会解压到那里。只重启一次（SVWB_ALT_TMP 标记），换不了就照常启动，由界面顶部提示。
    返回 True 表示已经启动了新进程、本进程应直接退出。"""
    if not getattr(sys, 'frozen', False) or os.name != 'nt' or os.environ.get('SVWB_ALT_TMP'):
        return False
    import tempfile
    free = _free_gb(tempfile.gettempdir())
    try:
        bad = check_components()
    except Exception as ex:
        bad = [repr(ex)]
    if not bad and (free is None or free >= 1.0):
        return False
    alt = _alt_tmp_dir()
    if not alt:
        return False
    env = clean_env()                             # 已带 PYINSTALLER_RESET_ENVIRONMENT=1：新进程重新解压
    env['TMP'] = env['TEMP'] = alt
    env['SVWB_ALT_TMP'] = alt
    try:
        subprocess.Popen([sys.executable] + list(sys.argv[1:] if argv is None else argv), env=env,
                         cwd=os.path.dirname(sys.executable), close_fds=True,
                         creationflags=0x00000008 | 0x00000200)
        return True
    except OSError:
        return False


def log_hotpatch(backend):
    """服务起来了：清掉热更新的启动计数，日志里说明用的是哪份代码（电脑版、手机版共用）。"""
    try:
        from . import hotpatch
        hotpatch.boot_ok()
        if hotpatch.active_version():
            backend.log(f'代码来自热更新包 v{hotpatch.active_version()}'
                        f'（安装包自带 v{os.environ.get("SVWB_BUILTIN_VERSION") or "?"}）', 'debug')
        bad = hotpatch.last_disabled()
        if bad:
            backend.log(f'热更新包 v{bad.get("version")} 没能正常运行（{bad.get("disabled")}），已改用安装包自带的版本。'
                        '可以重新检查更新，或下载完整安装包', 'warn')
    except Exception as ex:
        backend.log(f'热更新状态检查失败：{ex!r}', 'debug')


def cleanup_old_exe():
    """删掉自动更新留下的旧版本（xxx.exe.old）和没下完的文件。旧进程可能还没完全退出，多试几次。"""
    exe = sys.executable
    folder, name = os.path.split(exe)
    for _ in range(40):
        left = 0
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for n in names:
            if n.startswith(name + '.old') or n == name + '.download':
                try:
                    os.remove(os.path.join(folder, n))
                except OSError:
                    left += 1
        if not left:
            return
        time.sleep(1.5)


def cleanup_stale_mei(min_age=600):
    """删掉以前留下的 exe 临时解压目录（_MEIxxxx，每个 150 MB 左右）。单文件 exe 每次启动都解压到临时目录、退出时自己删；
    进程被强行结束（任务管理器、关机、更新时旧版没退干净）就会留下来，越积越多（2026-12-13 在用户电脑上找到两个 12-09 的，350 MB）。
    只动里面有本工具文件、10 分钟没改过、不是自己这次的目录；先改名试探——里面有文件被别的进程占着（另一个工具还开着）
    Windows 不让改名，就跳过。返回删掉的个数。"""
    import glob
    import shutil
    import tempfile
    mine = os.path.normcase(os.path.abspath(getattr(sys, '_MEIPASS', '') or ''))
    gone = 0
    for d in glob.glob(os.path.join(tempfile.gettempdir(), '_MEI*')):
        try:
            if (not os.path.isdir(d) or os.path.normcase(os.path.abspath(d)) == mine
                    or not os.path.isdir(os.path.join(d, 'svwb_skinswap'))
                    or time.time() - os.path.getmtime(d) < min_age):
                continue
            tmp = d + '.svwb_del'
            os.rename(d, tmp)                  # 有文件被占用会失败 → 别的实例还在用，不动
        except OSError:
            continue
        shutil.rmtree(tmp, ignore_errors=True)
        gone += 1
    return gone


def selftest(args):
    """不开窗口：载入游戏、读皮肤列表、导出一张图并记录完整报错，用于排查打包/环境问题。"""
    data_dir = args.data_dir or pick_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    out = os.path.join(data_dir, 'selftest.txt')
    lines = [f'{APP_NAME} v{VERSION} 自检 {time.strftime("%Y-%m-%d %H:%M:%S")}', f'frozen={getattr(sys, "frozen", False)}',
             f'python={sys.version}']
    try:
        from . import xxforge, wwvorbis, classic as _classic
        pk_chk = Backend(data_dir)._classic_pack()
        emb_idle = bool(pk_chk and pk_chk.meta.get('idle'))
        lines.append(f'xxclaw={"有" if xxforge._claw_dll() else "没有"} wb_fx={"有" if _classic._wb_fx_zip() else "没有"} '
                     f'vorbis={"有" if wwvorbis.available() else "没有"} classic_bg={"有" if _classic._classic_bg_zip() else "没有"} classic_pfx={"有" if _classic._classic_pfx_zip() else "没有"} '
                     f'classic_idle={"有(内嵌)" if emb_idle else "有" if _classic._classic_idle_zip() else "没有"}')
    except Exception as ex:
        lines.append(f'xxclaw/wb_fx 检查失败：{ex!r}')
    try:
        lines.append(smoke.web_files(resource_dir())[0])
    except Exception as ex:
        lines.append(f'web 检查失败：{ex!r}')
    try:
        game = args.game or Backend(data_dir)._load_cfg().get('game_dir') or (detect_game_dirs() or [''])[0]
        lines.append(f'game={game}')
        sw = SkinSwapper(game, data_dir)
        skins = sw.catalogue()
        lines.append(f'skins={len(skins)}')
        sid = next(s['id'] for s in skins if s['downloaded'])
        from PIL import features
        lines.append(f'webp={features.check("webp")}')
        from .core import IMAGE_KINDS
        rows = sw._orig_rows()
        tpl, _ = IMAGE_KINDS['thumb'][0]
        row = rows[tpl.format(id=sid)]
        from .unitypy import UnityPy
        env = UnityPy.load(sw._read_row_file(row))
        for obj in env.objects:
            if obj.type.name == 'Texture2D':
                tex = obj.read()
                lines.append(f'texture={tex.m_Name} {tex.m_Width}x{tex.m_Height} fmt={tex.m_TextureFormat}')
                img = tex.image
                lines.append(f'decoded={img.size} {img.mode}')
                p = os.path.join(data_dir, 'selftest.webp')
                img.save(p, 'WEBP')
                lines.append(f'saved={p}')
                break
        # Spine 骨骼解析（嘴部修正要用）
        from . import spine
        from .core import _split_textasset
        for s in skins:
            row = rows.get(f'Prefabs/LeaderSkin/class_{s["id"]}')
            if not s['downloaded'] or not row:
                continue
            env = UnityPy.load(sw._read_row_file(row))
            for obj in env.objects:
                if obj.type.name == 'TextAsset':
                    name, script, _ = _split_textasset(obj.get_raw_data())
                    if name == f'class_{s["id"]}.skel':
                        sk = spine.Skel(script)
                        lines.append(f'spine={name} {sk.version} skins={sk.skin_names()} anims={len(sk.animations)}')
            break
        # 一代主战者：语音解码（HCA，要 numpy）和骨骼转换（Spine 3.8 → 4.2）
        try:
            import numpy
            from . import classic as _classic, hca as _hca
            lines.append(f'numpy={numpy.__version__}')
            pk = Backend(data_dir)._classic_pack()
            if pk and pk.leaders:
                L = next(iter(pk.leaders.values()))
                sr, pcm = _hca.decode_acb(pk.read(next(iter(L['voices'].values()))), _hca.SHADOWVERSE_KEY)
                sk = _classic.build_skeleton(json.loads(pk.read(L['files']['skel']).decode('utf-8-sig')),
                                             (L.get('frame') or {}).get('head'), 'class', ['00_idle'])
                lines.append(f'classic={len(pk.leaders)} 个；语音 {sr}Hz {len(pcm) / sr:.1f}s；骨骼 {len(sk["bones"])} 根')
            else:
                lines.append('classic=没有导入数据包')
        except Exception as ex:
            lines.append(f'classic 失败：{ex!r}')
        # 模型自带的进化时间轴/特效并进模型主文件：导演组件要能在文件内找到时间轴
        from .core import model_bound
        from .texfit import merge_cabs
        deps = sw._deps()
        for s in skins:
            bound, mb = model_bound(rows, deps, s['id'])
            if not s['downloaded'] or not bound or not all(sw._file_ok(rows[d]) for d in bound):
                continue
            t0 = time.time()
            merged = merge_cabs(sw._read_row_file(rows[mb]), [sw._read_row_file(rows[d]) for d in sorted(bound)])
            env = UnityPy.load(merged)
            linked, preload = [], set()
            for obj in env.objects:
                if obj.type.name == 'PlayableDirector':
                    pa = obj.read_typetree()['m_PlayableAsset']
                    linked.append(pa['m_FileID'] == 0 and pa['m_PathID'] in obj.assets_file.objects)
                elif obj.type.name == 'AssetBundle':
                    preload = {p['m_PathID'] for p in obj.read_typetree()['m_PreloadTable'] if p['m_FileID'] == 0}
            unlisted = sum(1 for o in env.objects if o.type.name != 'AssetBundle' and o.path_id not in preload)
            lines.append(f'merge={mb} +{len(bound)} directors={len(linked)} linked={all(linked) and bool(linked)} '
                         f'unlisted={unlisted} {time.time() - t0:.1f}s')
            break
        # 卡面异画：改主数据后放得下，普通卡指向异画资源
        from .core import MASTER_NAME, MasterMemory, fit_size
        cards = sw.card_art_list()
        if cards:
            mrow = rows[MASTER_NAME]
            sw.card_art = [cards[0]['id']]
            mout, _, n_card = sw._rewrite_master(sw._read_orig(mrow), [])
            sw.card_art = []
            cm = {r[0]: r for r in MasterMemory(mout).table('CardMaster')}
            patch = sw._code_patch()
            sts = patch.status(sw.data_dir)
            mp = {r[0]: r[1] for r in MasterMemory(mout).table('StarterCardIdMapper')}
            lines.append(f'cardart={len(cards)} first={cards[0]["id"]} foil={cm[cards[0]["id"]][5]} '
                         f'map={mp.get(cards[0]["id"])} fits={fit_size("master", mout, mrow["l"]) is not None} '
                         f'code={[s["state"] for s in sts]} homecode={[s["home"] for s in sts]}')
        try:
            st = (fps_intl if sw.is_intl() else fps).status(game)
            copies = [c['state'] for c in st.get('copies') or []]
            lines.append(f'fps={st["state"]} ver={st["version"]} copies={copies}')
        except Exception as ex:
            lines.append(f'fps=error {ex}')
        # 视频重编码：游戏里找一个 USM，解码几帧再编码成 VP9
        from . import usm
        import av
        from av.video.frame import PictureType
        lines.append(f'av={av.__version__}')
        for n, r in sorted(rows.items()):
            if n.endswith('.usm') and '/Low/BattleDungeon/' in n:
                try:
                    ch = usm.parse(sw._read_row_file(r))
                except Exception:
                    errlog.note()
                    continue
                ht = usm.UtfTable(usm._section(ch, b'@SFV', 1, b'VIDEO_HDRINFO').body)
                info = {c[0]: ht.get(c[0]) for c in ht.cols}
                cc = av.CodecContext.create('libvpx-vp9', 'w')
                cc.width, cc.height, cc.pix_fmt = info[b'width'], info[b'height'], 'yuv420p'
                from fractions import Fraction
                cc.time_base = Fraction(1, 30)
                got = 0
                for i, f in enumerate(usm._decode_frames(ch, info)):
                    if i >= 3:
                        break
                    f.pts, f.pict_type = i, PictureType.NONE
                    got += len(cc.encode(f))
                got += len(cc.encode(None))
                lines.append(f'usm={n} codec={info[b"mpeg_codec"]} {info[b"width"]}x{info[b"height"]} vp9_packets={got}')
                break
        lines.append(smoke.bc7()[0])
        lines.append('OK')
    except Exception:
        lines.append(traceback.format_exc())
    with open(out, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(lines) + '\n')


def _safe_stdio():
    """控制台/管道的编码不一定能写简体中文（繁体系统是 cp950、日文系统是 cp932）：print 一个简体字就抛
    UnicodeEncodeError，把正在做的替换整个打断（2026-12-06 繁体 Windows 用户替换一代主战者失败）。
    写不进去的字改成转义（\\uXXXX），永远不因为打日志出错。"""
    for name in ('stdout', 'stderr'):
        s = getattr(sys, name, None)
        if s is None:
            continue
        try:
            s.reconfigure(errors='backslashreplace')
        except Exception:
            pass  # 没有控制台时改不了，不影响


def open_first_dir(backend, game):
    """载入游戏目录：命令行 > 上次使用 > 自动检测。"""
    try:
        if game:
            backend.set_game_dir(game, auto_check=True)
        elif backend.cfg.get('game_dir') and find_persistent(backend.cfg['game_dir']):
            backend.set_game_dir(backend.cfg['game_dir'], auto_check=True)
        else:
            dirs = detect_game_dirs()
            if len(dirs) == 1:
                backend.log('自动检测到游戏目录：' + dirs[0], 'ok')
                backend.set_game_dir(dirs[0], auto_check=True, quiet=True)
            elif dirs:
                # 多个目录时先看游戏最近一次实际运行的是哪一份（游戏日志里记着），是其中之一就直接用它
                played = next((d for _t, d, _k in played_game_dirs() if any(same_dir(d, x) for x in dirs)), None)
                if played:
                    backend.log(f'检测到多个影之诗目录，按游戏最近一次实际运行的那份选了：{played}', 'ok')
                    backend.set_game_dir(played, auto_check=True, quiet=True)
                else:
                    backend.log('检测到多个影之诗目录，请在界面里选择要用的那个', 'info')
            else:
                backend.log('请先选择影之诗的安装目录', 'info')
    except Exception as ex:
        backend.game_error = str(ex)
        backend.log(str(ex), 'error')


def main(argv=None):
    _safe_stdio()
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument('--game', help='影之诗安装目录')
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('--web-dir')
    ap.add_argument('--data-dir')
    ap.add_argument('--demo', action='store_true')
    ap.add_argument('--no-browser', action='store_true')
    ap.add_argument('--selftest', action='store_true', help='自检：读取皮肤并导出图片，结果写入 data/selftest.txt')
    ap.add_argument('--smoke', action='store_true', help='检查打包有没有打全（不需要游戏），结果写入 data/smoke.txt')
    args, _unknown = ap.parse_known_args(argv)     # 不认识的参数忽略（自动更新时新旧版本互相启动）
    if args.smoke:
        hotpatch.boot_ok()                        # 不然每跑一次都记成「没能启动」，两次就把装着的更新包停用了
        data_dir = args.data_dir or pick_data_dir()
        os.makedirs(data_dir, exist_ok=True)
        sys.exit(smoke.run(os.path.join(data_dir, 'smoke.txt'), resource_dir()))
    if args.selftest:
        hotpatch.boot_ok()
        return selftest(args)
    if relaunch_with_alt_tmp(argv):
        hotpatch.boot_ok()                        # 代码能跑到这里就不算「没能启动」，别占次数
        return                                    # 已换到空间够的盘重新启动
    restarted = os.environ.pop('SVWB_RESTARTED', '') == '1'      # 自动更新后由旧版本启动
    os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT', None)
    if getattr(sys, 'frozen', False):
        threading.Thread(target=cleanup_old_exe, daemon=True).start()
        threading.Thread(target=cleanup_stale_mei, daemon=True).start()     # 以前残留的临时解压目录（2026-12-13）

    data_dir = args.data_dir or pick_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    web_dir = args.web_dir or os.path.join(resource_dir(), 'web')
    if sys.stdout is None or sys.stderr is None:
        # 无控制台的 exe：把输出写进日志文件，方便排查
        try:
            fp = open(os.path.join(data_dir, 'app.log'), 'a', encoding='utf-8', buffering=1)
            fp.write(f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} 启动 =====\n')
            sys.stdout = sys.stdout or fp
            sys.stderr = sys.stderr or fp
        except OSError:
            pass
        _safe_stdio()

    port = args.port or PREFERRED_PORT
    queue = StartQueue()
    if not args.no_browser and not args.demo:
        queue.enter()
    # 后台自动化（--no-browser，脚本/自检用）不许抢正在用的窗口实例：端口被占就另开一个端口，
    # 否则每跑一次脚本都会把用户开着的工具箱后台踢掉（窗口里就会不停弹“连接中断 / 已重新连接”）。
    if (not args.port and not args.no_browser and _ping(port)
            and not _replace_old_instance(port)):
        # 已经开着一个（同一份程序，或旧的正在替换中）：直接再打开一个窗口
        # 2026-12-19 审查复现：这里不清启动计数的话，工具开着时再双击两次 exe，下次打开更新包就被当成「没能正常启动」停用
        hotpatch.boot_ok()
        if not webwin.focus_existing(port):       # 窗口还开着就叫到前面，不再多开一个
            open_window(f'http://127.0.0.1:{port}/', data_dir)
        queue.leave()
        return
    httpd = None
    for attempt in range(20 if restarted else 1):        # 刚更新完：旧版本可能还没让出端口，等一会儿
        try:
            httpd = Server(('127.0.0.1', port), Handler)
            break
        except OSError:
            if restarted and attempt < 19:
                time.sleep(0.5)
            elif args.port and not restarted:
                raise
    if httpd is None:
        httpd = Server(('127.0.0.1', 0), Handler)
    port = httpd.server_address[1]
    memuse.cap_process()
    backend = Backend(data_dir, demo=args.demo)
    backend.httpd, backend.port = httpd, port
    Handler.backend = backend
    Handler.web_dir = web_dir
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{port}/'
    backend.log(f'{APP_NAME} v{VERSION} 已启动' + ('（演示模式：不会写入游戏文件）' if args.demo else ''), 'info')
    log_hotpatch(backend)
    if os.environ.get('SVWB_ALT_TMP'):
        backend.log(f'C 盘空间不够或组件没解压完整，这次把临时文件放到了 {os.environ["SVWB_ALT_TMP"]}（自动选的空间够的盘）', 'warn')

    open_first_dir(backend, args.game)
    if args.no_browser:
        print(url, flush=True)
        backend.quit_event.wait()
    else:
        proc, t0 = None, time.time()
        if restarted and not webwin.runtime_dll():
            # 自动更新后：原来的窗口还开着的话会自己连上来并刷新，不用再开一个（用自己的窗口时直接开新的，旧的在下面关掉）
            while time.time() - t0 < 8 and backend.last_seen <= t0 and not backend.quit_event.is_set():
                time.sleep(0.25)
        if not (restarted and backend.last_seen > t0) or webwin.runtime_dll():
            proc = open_window(url, data_dir, (backend.cfg.get('ui') or {}).get('theme') or 'dark', lambda t: backend.log(t, 'info'))
            backend.win_proc = proc
            if isinstance(proc, webwin.Window) and not webwin.close_edge_windows():          # 旧版留下的 Edge 窗口
                threading.Thread(target=webwin.trim_edge_profile, args=(data_dir,), daemon=True).start()
        queue.leave()
        started = time.time()
        while not backend.quit_event.wait(1.0):
            idle = time.time() - backend.last_seen
            if time.time() - started < 20:
                continue                      # 给窗口启动/握手留时间
            if backend.task:
                continue                      # 正在替换时不退出
            if isinstance(proc, webwin.Window) and proc.poll() is not None and not backend.bye_at:
                backend.bye_at = time.time()  # 自己的窗口关没关是准的；记牌器小窗还开着的话心跳照旧，不会退出
            # 窗口是不是还开着，以页面心跳为准，不看那个浏览器进程：
            # Edge/Chrome 用 --app 打开时会把手上的活交给已经存在的浏览器进程，
            # 我们 spawn 的进程马上退出，proc.poll() 却会在窗口好好开着时报“已退出”。
            # 旧逻辑据此 10 秒没心跳就自杀，用户最小化/切走一会儿后台就没了
            # （2026-12-03 出现过：替换完窗口还在，但工具提示连不上后台）。
            bye_idle = 15
            live_idle = 600        # 页面被 Edge 压到后台时轮询会被降频，阈值放宽到 10 分钟
            if backend.bye_at and idle > bye_idle:
                backend.log(f'后台退出：页面已关闭（{idle:.0f}s 没有心跳）', 'info')
                break
            if idle > live_idle:
                backend.log(f'后台退出：{idle:.0f}s 没有心跳'
                            + ('（默认浏览器模式）' if proc is None else ''), 'info')
                break
    backend.quit_event.set()
    if backend.sw and not backend.demo:
        backend.sw.stop_classic_bg(wait=5)          # 后台生成的子进程一起收掉，别拖着不退出
    # 退出前把自己开的窗口关掉，别让窗口留下来一直弹“连接中断”
    close_window(getattr(backend, 'win_proc', None))
    trackerwin.close()
    httpd.shutdown()


if __name__ == '__main__':
    main()
