"""Backend（界面后台）的一部分：记牌器小窗、120 帧开关、国际服口令。

2026-12-21 从 server.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 server_base 取；
手机外壳会改写的 game_running / detect_game_dirs 从 server_hooks 取（每次调用都去 server 上找，改写照样生效）。"""
import sys
from collections import Counter

from .server_base import (_SEED_LOCK, ApiError, cardtracker, clean_env, find_browser, fps, fps_intl,
    game_kind, hotfix, MASTER_NAME, memtracker, os, start_browser, subprocess,
    threading, time, traceback, trackerwin, VERSION, webwin)
from .server_hooks import (game_running)
from . import errlog, gamefs, gamelaunch, phonelog
from .core_base import is_game_proc_name


class TrackerMixin:
    _trk_guard = None                           # 看着小窗置顶的线程
    _trk_pin = threading.Lock()                 # 改置顶和核对置顶不能交错：刚取消又被放回去
    GUARD = 1.5, 15                             # 隔几秒核对一次；连着几次都被游戏盖回来时放慢到几秒

    # ------------------------------------------------------------ 记牌器小窗（2026-12-18）
    def _tracker_cfg(self):
        c = self.cfg.get('tracker') or {}
        return {'top': c.get('top', True) is not False, 'alpha': max(40, min(100, int(c.get('alpha') or 100)))}

    def _tracker_live(self):
        """跟着游戏日志读的记牌器；换了游戏目录或主数据更新了就重建。"""
        sw = self.sw
        mrow = sw._rows().get(MASTER_NAME) or {}
        key = (sw.data_dir, mrow.get('h'))
        if not self._trk or self._trk[0] != key:
            by_hash, base, info = sw.tracker_cards()
            self._trk = (key, cardtracker.Live(by_hash.get, base), info)
            self._trk[1].rules = sw.tracker_boost()
        return self._trk[1], self._trk[2]

    def _tracker_installed(self):
        """记牌器补丁在不在游戏里。看一遍代码要读几个大文件，结果按文件时间记着。"""
        sw = self.sw
        key = (sw.data_dir, tuple((p, gamefs.FS.stat_key(p)) for p in hotfix.copies(sw.data_dir)))
        old = self._trk_in
        # 手机上 Shizuku 刚好断开时读不出来（None）：过一会儿再看，别一直记成没装
        if not old or old[0] != key or (old[1] is None and self.is_phone() and time.monotonic() - old[3] > 15):
            self._trk_in = (key, sw.tracker_applied(), sw.tracker_partial(), time.monotonic())
        return bool(self._trk_in[1])

    def _tracker_rect(self):
        """每隔几秒看一眼小窗的大小和位置，变了就记下来，下次开在原处。"""
        now = time.time()
        if now - self._trk_rect_at < 2:
            return
        self._trk_rect_at = now
        try:
            h = trackerwin.find()
            r = trackerwin.rect(h) if h else None
        except Exception:
            return
        # 连着两次一样才记：刚开出来还没摆好、正在拖的时候不记
        if r and r == self._trk_rect and r != (self.cfg.get('tracker') or {}).get('rect'):
            with self.lock:
                self.cfg['tracker'] = dict(self.cfg.get('tracker') or {}, rect=r)
                self._save_cfg()
        self._trk_rect = r

    def tracker(self):
        """小窗轮询的内容。stage：unsupported 用不了 / nogame 没选游戏 / install 还没装进游戏 / ready。"""
        if os.name == 'nt':
            self._tracker_rect()
        t, p = self.task, self.pending
        res = {'win': self._tracker_cfg(), 'running': bool(self.running), 'version': VERSION,
               'task': {'label': t['label'], 'done': t['done'], 'total': t['total'], 'text': t['text']} if t else None,
               'waiting': bool(p and p['kind'] == 'apply'), 'wanted': bool(self.cfg.get('card_tracker'))}
        sw = self.sw
        if not sw or self.demo:
            return dict(res, stage='nogame')
        if self.is_phone():
            return self._tracker_phone(res)
        if os.name != 'nt':
            return dict(res, stage='unsupported')
        if sw.is_intl():
            return self._tracker_intl(res)
        if not t and not self._tracker_installed():
            return dict(res, stage='install')
        with self._trk_lock:
            live, info = self._tracker_live()
            path = sw.game_log_path()
            if path:
                live.poll(path)
                self._rec_add(live)
            return dict(res, stage='ready', partial=bool(self._trk_in and self._trk_in[2]), **self._tracker_view(live, info))

    def _tracker_view(self, live, info):
        """小窗要显示的内容；live 是 cardtracker.Live（国服读日志）或 memtracker.Live（国际服读内存）。"""
        card = lambda c: {'id': c, **(info.get(c) or {'name': f'#{c}', 'cost': 0, 'type': 0, 'rarity': 0})}   # noqa: E731
        b, d = live.battle, live.deck
        if live.new_deck or not b:
            total = d['cards'] if d else {}
            out = {'battle': None, 'left': dict(total), 'count': sum(total.values()), 'exact': True, 'unseen': 0, 'plays': []}
        else:
            total = b.deck
            left = b.remaining()
            out = {'battle': {'turn': b.turn, 'first': b.first, 'mulligan': not b.ended}, 'left': left,
                   'count': b.count if b.count is not None else sum(left.values()), 'exact': b.exact(), 'unseen': b.unseen,
                   'plays': [dict(card(c), token=bool(total) and c not in total) for c in b.plays]}
        out['oppo'] = self._tracker_oppo(b, info, card) if out['battle'] else None
        out['foe'] = self._tracker_foe(b, card) if out['battle'] else None
        out['boost'] = self._tracker_boost(b, card, live.rules) if out['battle'] else None
        left = out.pop('left')
        # 效果塞进牌库的牌不在卡组里，也列出来（n=0）
        out['cards'] = sorted((dict(card(c), n=total.get(c, 0), left=left.get(c, 0)) for c in set(total) | {c for c, n in left.items() if n > 0}),
                              key=lambda x: (x['cost'], x['id']))
        out['total'] = sum(total.values())
        out['deck'] = {'code': d['code'], 'url': d['url'], 'cls': cardtracker.CLASS_NAMES.get(d['cls'], ''),
                       'unknown': d['unknown'], 'pick': bool(d.get('pick'))} if d else None
        return out

    @staticmethod
    def _tracker_foe(b, card):
        """对手这局打出过的牌：同名的合成一行，按费用排。known：有没有对手的记录（v2.8.2 以前装的补丁没有）。"""
        plays, known = b.foe_plays()
        rows = sorted((dict(card(c), n=n, token=str(c)[0] == '9') for c, n in Counter(plays).items()), key=lambda x: (x['cost'], x['id']))
        return {'cards': rows, 'n': len(plays), 'known': known, 'late': b.late and b.foe is None}

    @staticmethod
    def _tracker_boost(b, card, rules=None):
        """魔力增幅：这局几次、手上每张牌几次（同一种牌次数也一样的合成一行）。
        次数里有按「使用法术」数的，哪个职业都会涨：见过能增幅的牌、有过明细，或卡组里有和增幅有关的牌，才返回。"""
        n, missed, hand = b.boost.view()
        if not (hand or n and (b.boost.seen or b.boost.said or set(b.deck) & (rules or {}).get('cards', set()))):
            return None
        rows = [dict(card(c), n=k, copies=m) for (c, k), m in Counter(hand).items()]
        return {'n': n, 'least': missed or b.late, 'cards': sorted(rows, key=lambda x: (x['cost'], x['id'], x['n']))}

    @staticmethod
    def _tracker_oppo(b, info, card):
        """对手手里的衍生法术（只有国服的补丁会写，国际服一直是空的）；没有可显示的返回 None。
        法术以外的衍生牌也一起数着，用来判断张数对不对得上，但不列出来。"""
        cards, hidden = b.oppo.view()
        rows = sorted((dict(card(c), n=n, sure=sure) for c, n, sure in cards if (info.get(c) or {}).get('type') == 4),
                      key=lambda x: (x['cost'], x['id']))
        return {'cards': rows, 'hidden': hidden, 'late': b.late} if rows or hidden else None

    def _tracker_phone(self, res):
        """手机版（只有国服）：补丁和电脑版同一个，内容从系统日志里读（phonelog，2026-12-21）。"""
        res['phone'] = True
        why = self._tracker_phone_no()
        if why:
            return dict(res, stage='unsupported', why=why)
        try:
            if not self.task and not self._tracker_installed():
                if self._trk_in and self._trk_in[1] is None and hotfix.copies(self.sw.data_dir):
                    return dict(res, stage='unsupported', why='游戏代码读不出来，或这个版本还认不出。工具会自动再试；'
                                                              '一直这样的话，重启 Shizuku，或点设置里的「诊断」把报告发给作者。')
                return dict(res, stage='install')
            with self._trk_lock:
                live, info = self._tracker_live()
                tail = self._trk_tail
                if tail is None:
                    tail = self._trk_tail = phonelog.Tail(os.path.join(self.data_dir, 'tracker_phone_decks.json'))
                tail.touch()
                tail.pump(live)
                self._rec_add(live)
                return dict(res, stage='ready', partial=bool(self._trk_in and self._trk_in[2]),
                            memError=tail.trouble(res['running']), **self._tracker_view(live, info))
        except ApiError:
            raise
        except Exception as ex:                 # 多半是 Shizuku 停了
            errlog.note()
            return dict(res, stage='unsupported', why=f'读不到游戏文件：{ex}')

    def _tracker_phone_no(self):
        """手机上用不了记牌器的原因；能用返回 ''。"""
        if phonelog.OPEN is None:
            return '手机记牌器要 v2.6.9 或更新的安装包（APK）。请到 GitHub 的发布页下载，直接覆盖安装，设置都会保留。'
        return '手机国际服暂时用不了记牌器。' if self.sw and self.sw.is_intl() else ''

    def _tracker_intl(self, res):
        """国际服：不改游戏、不用安装，小窗开着时只读游戏内存（memtracker，2026-12-19）。"""
        sw = self.sw
        with self._trk_lock:
            key = (sw.data_dir, (sw._rows().get(MASTER_NAME) or {}).get('h'))
            if not self._trk_mem or self._trk_mem[0] != key:
                if self._trk_mem:
                    self._trk_mem[1].close()
                by_hash, base, info = sw.tracker_cards()
                self._trk_mem = (key, memtracker.Live({c: h for h, c in by_hash.items()}, base,
                                                      store=os.path.join(self.data_dir, 'tracker_decks.json')), info)
                self._trk_mem[1].rules = sw.tracker_boost()
            _key, live, info = self._trk_mem
        live.touch()
        with live.lock:
            out = self._tracker_view(live, info)
            return dict(res, stage='ready', intl=True, mem=live.stage, memError=live.error if live.stage == 'error' else '',
                        choices=[{'key': k, 'name': live.decks[k]['name'] or '没起名的卡组',
                                  'cls': cardtracker.CLASS_NAMES.get(live.decks[k]['cls'], '')} for k in live.choices],
                        picked=bool(live.chosen), **out)

    def tracker_stop(self):
        """小窗关了：国际服马上停止读游戏内存，手机马上停止读系统日志，不用等它们自己发现没人要数据。"""
        if self._trk_tail:
            self._trk_tail.stop()
        if self._trk_mem:
            self._trk_mem[1].stop()
        return {'ok': True}

    def tracker_deck(self, key):
        """国际服：有几副卡组都对得上时，用户在小窗里点选；key 为空 = 点错了，重新选。"""
        if self._trk_mem:
            self._trk_mem[1].choose(str(key))
        return self.tracker()

    def tracker_open(self):
        """点侧栏「记牌器」：开着就叫到前面，没开就开一个。"""
        if os.name != 'nt':                     # 手机上小窗由安装包打开（SvApp.tracker），走到这里说明安装包太旧
            raise ApiError(self._tracker_phone_no() or '请从「记牌器」按钮打开小窗')
        h = trackerwin.find()
        if h:
            trackerwin.show(h)
            c = self._tracker_cfg()
            with self._trk_pin:
                trackerwin.apply(h, c['top'], c['alpha'])
            self._tracker_guard()
            return {'ok': True}
        url = f'http://127.0.0.1:{self.port}/tracker.html'
        c = self._tracker_cfg()
        w = webwin.open_window(url, self.data_dir, 'tracker', lambda t: self.log(t.replace('主窗口', '记牌器'), 'debug'),
                               tracker={'rect': (self.cfg.get('tracker') or {}).get('rect'), 'top': c['top'], 'alpha': c['alpha']})
        if w:
            self._trk_window = w                # 留着引用，窗口进程结束时好收尾
            self._tracker_guard()
            return {'ok': True}
        exe = find_browser()
        if not exe:
            import webbrowser
            webbrowser.open(url)
            return {'ok': True}
        start_browser(exe, url, self.data_dir, trackerwin.SIZE)

        def settle():
            for _ in range(150):
                time.sleep(0.1)
                w = trackerwin.find()
                if w:
                    trackerwin.place(w, (self.cfg.get('tracker') or {}).get('rect'))
                    # 刚开出来浏览器还在自己摆窗口，会把置顶冲掉：过一会儿再设两次（2026-12-18 实测）
                    for wait in (0, 0.6, 1.4):
                        time.sleep(wait)
                        with self._trk_pin:
                            c = self._tracker_cfg()
                            trackerwin.apply(w, c['top'], c['alpha'])
                    self._tracker_guard()
                    return
        threading.Thread(target=settle, daemon=True).start()
        return {'ok': True}

    def _tracker_guard(self):
        """小窗开着时在后台看着它的置顶。不能靠小窗自己来要数据时顺便看：被盖住的网页会被放慢，可能一分钟才动一次。"""
        if self._trk_guard and self._trk_guard.is_alive():
            return

        def run():
            own = os.path.basename(sys.executable).lower()
            last, gone, again, wait = None, 0, 0, self.GUARD[0] / 3
            while not self.quit_event.wait(wait) and gone < 6:
                try:
                    h = trackerwin.find()
                    gone = 0 if h else gone + 1                    # 刚关掉又打开：等一会儿再收工
                    if not h:
                        continue
                    with self._trk_pin:
                        c = self._tracker_cfg()
                        if h != last:                              # 窗口刚显示出来：再设一次
                            trackerwin.apply(h, c['top'], c['alpha'])
                        why = trackerwin.keep_top(h, lambda n: is_game_proc_name(n, own)) if c['top'] else ''
                    last, again = h, again + 1 if why == 'cover' else 0
                    wait = self.GUARD[again >= 4]                  # 游戏一直往上顶：别互相抢着闪
                except Exception:
                    errlog.note()
                    gone += 1
        self._trk_guard = threading.Thread(target=run, daemon=True, name='tracker-top')
        self._trk_guard.start()

    def tracker_win(self, body):
        """小窗自己的设置：置顶、透明度。"""
        with self.lock:
            c = self._tracker_cfg()
            if 'top' in body:
                c['top'] = bool(body['top'])
            if 'alpha' in body:
                try:
                    c['alpha'] = max(40, min(100, int(body['alpha'])))
                except (TypeError, ValueError):
                    raise ApiError('透明度要是数字')
            self.cfg['tracker'] = dict(self.cfg.get('tracker') or {}, **c)
            self._save_cfg()
        h = trackerwin.find() if os.name == 'nt' else None
        if h:
            with self._trk_pin:
                trackerwin.apply(h, c['top'], c['alpha'])
        return c

    def tracker_install(self, on):
        """把记牌器装进游戏 / 从游戏里卸下：改设置，再走一遍一键替换；游戏开着就等它关掉后自动开始。"""
        self._require_game()
        if on and self.is_phone():
            why = self._tracker_phone_no()
            if why:
                raise ApiError(why)
        elif on and self.sw.is_intl():
            raise ApiError('国际服的记牌器不用安装，打开小窗就能用')
        with self.lock:
            self.cfg['card_tracker'] = bool(on)
            self._save_cfg()
            self._live().card_tracker = bool(on)
        if self._game_busy():
            self.when_closed('wait', 'apply')
        else:
            self.apply()
        return self.tracker()

    # ------------------------------------------------------------ 120 帧
    def _intl_game(self):
        """现在选中的是不是国际服（手机版按包名判断，避免 os.path.isfile 访问受限的 Android/data 误判为国服）。"""
        sw = self.sw
        if sw:
            return bool(sw.is_intl())
        g = self.cfg.get('game_dir') or ''
        return bool(g and game_kind(g) == 'intl')

    def refresh_fps(self):
        """重新读热更新代码的帧率状态（几份副本 × 2 个文件，零点几秒；载入目录、切换、游戏退出时调用）。"""
        g = self.cfg.get('game_dir') or ''
        info = None
        intl_game = self._intl_game()
        if g and not self.demo:
            try:
                if intl_game:
                    # 国际服没有 Hotfix 程序集，帧率函数编译在电脑版 GameAssembly.dll / 安卓版安装包 libil2cpp.so 里
                    st = fps_intl.status(g)
                else:
                    st = fps.status(g)
                info = {'state': st['state'], 'version': st['version'], 'error': st['error'],
                        'canOn': st['can_on'], 'canOff': st['can_off'], 'intl': intl_game,
                        'phone': bool(st.get('phone')) or self.is_phone(), 'needCap': bool(st.get('need_cap'))}
            except Exception as ex:
                info = {'state': 'unknown', 'version': '', 'error': str(ex), 'canOn': False, 'canOff': False,
                        'intl': intl_game, 'phone': self.is_phone()}
            info['hz'] = fps.refresh_rate()
        with self.lock:
            self.fps = info
            if info and self.cfg.get('fps120') is None and info['state'] in ('120', '90', '60'):
                # 第一次见到时以游戏文件为准（之前可能用独立的帧率工具开过）
                self.cfg['fps120'] = 90 if info['state'] == '90' else (info['state'] == '120')
                self._save_cfg()
        return info

    def _fix_phone_owner(self, sw):
        """手机版：Shizuku 用 root 启动时（模拟器上常见），文件服务写出来的文件归 root 所有，游戏自己读不了：替换后卡在标题
        「正在加载」，还原也是重新写，还原了照样进不去（2026-12-24）。新外壳写文件时会改好归属；这里把以前写坏的改回来。
        旧外壳（只装了更新包）改不了，提醒装新安装包或换启动方式。返回改好了几个。"""
        if self.demo or not self.is_phone():
            return 0
        try:
            from java import jclass
            fs = jclass('io.github.svtoolbox.GameFs')
            if not str(fs.whoami() or '').startswith('uid=0 '):
                return 0
            if not hasattr(fs, 'fixOwners'):
                self.log('Shizuku 是用 root 启动的，这个版本的手机 App 写出来的文件游戏可能读不了，替换后会卡在标题画面「正在加载」。'
                         '请到 GitHub 的发布页下载 v2.7.3 或更新的安装包（APK）直接覆盖安装；或者改用无线调试（ADB）启动 Shizuku', 'warn')
                return 0
            got = str(fs.fixOwners(sw.persist) or '').split()
            n, left = (int(x) for x in got) if len(got) == 2 else (0, 0)
            if n:
                self.log(f'Shizuku 是用 root 启动的：有 {n} 个游戏文件归 root 所有、游戏读不了，已改回游戏自己的。'
                         '以前替换后卡在标题「正在加载」的，现在应该能进了', 'ok')
            if left:
                self.log(f'有 {left} 个游戏文件的归属没能改回来，进不去游戏的话请改用无线调试（ADB）启动 Shizuku，再让游戏重新下载资源', 'warn')
            return n
        except Exception as ex:
            self.log(f'检查游戏文件的归属时出错：{ex}', 'debug')
            return 0

    def _fix_phone_stale_code(self, sw, force=False):
        """手机版：游戏更新了安装包，旧版游戏代码还留在 files/Hotfix/Android/Release，且可能被旧版工具抬过版本号
        （游戏会去加载这份旧代码，一进游戏就闪退）。打开工具时换成新安装包自带的；补丁随之没了，
        状态检查会提示重新替换（开着自动重新替换就自动补上）。游戏开着不动。（2026-12-15）
        2026-12-17：打开工具时游戏正开着（在后台）就跳过了，之后只换皮又不会再查，旧代码一直留着。
        现在游戏退出后（_check_after_exit）和每次一键替换前（force=True，替换本来就在游戏没开时才做）都再查一遍。
        返回 True 表示换过了。"""
        if getattr(self, 'demo', False) or not hasattr(sw, '_phone_dir'):
            return False
        if not force and self.running:
            return False
        try:
            d = sw._phone_dir()
            if not d:
                return False
            if not fps.android_stale(d):
                if fps.is_android(d) and fps.apk_hotfix_version(d) is None and not getattr(self, '_apk_warned', False):
                    self._apk_warned = True
                    self.log('读不到游戏安装包里的代码版本，没法检查手机上是不是游戏更新前留下的旧代码。'
                             '如果替换后进游戏闪退，请先装最新的完整版工具 App（不是只打更新包），'
                             '再点右上角「⋮」→「诊断」把报告发给作者', 'warn')
                return False
            if not force and game_running():
                # 游戏开着：等它退出后再换（_check_after_exit）
                self.log('手机上的游戏代码是游戏更新安装包之前留下的旧版，游戏正开着先不动，退出游戏后自动换成新版', 'warn')
                return False
            if not _SEED_LOCK.acquire(blocking=force):
                return False                               # 别处正在换（替换任务里会再查一遍）
            try:
                if not fps.android_stale(d):               # 等锁期间别处已经换好了
                    return False
                lines = []
                done = fps.android_seed(d, log=lines.append)
            finally:
                _SEED_LOCK.release()
            for x in lines:
                self.log(x, 'ok')
            if done and force:
                self._fps_after_task = True                # 120 帧补丁随旧代码一起没了：任务结束后 keep_fps 补上
            return bool(done)
        except Exception as ex:
            self.log(f'检查手机上的游戏代码时出错：{ex}', 'warn')
            return False

    def keep_fps(self, allow=True):
        """开关开着，但游戏下载新的热更新代码时把补丁盖掉了：自动重新开启（游戏下次启动才加载新代码）。"""
        try:
            info = self.refresh_fps()
        except Exception as ex:
            self.log(f'读取帧率状态失败：{ex}', 'debug')
            return
        want = 90 if self.cfg.get('fps120') in (90, '90') else (120 if self.cfg.get('fps120') else 0)
        if info and want and info['state'] in ('90', '120') and info.get('needCap') and allow \
                and not self.task and not self.running and not fps.game_running(self.cfg.get('game_dir')):
            # 手机版：旧版工具开的高帧率没打全降发热优化，自动补上（帧率不变，卡面文字清晰度不变）
            cur_fps = 90 if info['state'] == '90' else 120
            with self.lock:
                if self.task:
                    return
                self.task = {'kind': 'fps', 'label': f'{cur_fps} 帧降发热优化', 'done': 0, 'total': 0, 'text': '', 'started': time.time()}   # 同 _fps_switch
            try:
                lines = []
                if cur_fps == 90:
                    fps.enable_fps(self.cfg.get('game_dir'), 90, log=lines.append)
                else:
                    fps.enable_120(self.cfg.get('game_dir'), log=lines.append)
                for x in lines:
                    self.log(x, 'debug')
                self.log(f'{cur_fps} 帧降发热优化已更新：整屏封顶 894、3D 场景相机 70%（卡面文字仍满清晰度）、Spine 贴图 1024、关闭高帧物理同步', 'ok')
            except Exception as ex:
                self.log(f'{cur_fps} 帧降发热优化没能打上：{ex}', 'warn')
            finally:
                with self.lock:
                    self.task = None
            self.refresh_fps()
            return
        if not info or not want or info['state'] == str(want):
            return
        if info['state'] == 'unknown':
            if not (self.is_phone() and info.get('intl')):
                self.log(f'{want} 帧补丁被游戏更新覆盖了，但这一版游戏代码认不出来，暂时开不了（{info["error"] or "格式变了"}）', 'warn')
            return
        if not allow or not self.cfg.get('auto_rescan', True):
            self.log(f'游戏更新覆盖了 {want} 帧补丁，到「设置」里重新选择 {want} 帧即可开启', 'warn')
            return
        if self.running or fps.game_running(self.cfg.get('game_dir')):
            self.log(f'游戏更新覆盖了 {want} 帧补丁，退出游戏后会自动重新开启', 'warn')
            return
        try:
            self._fps_switch(want, auto=True)
        except ApiError as ex:
            self.log(str(ex), 'warn')

    def has_resource_downloader(self):
        # 旧版外壳只装热更新包时没有下载器入口，不能拿它再启动一个工具箱。
        return os.name == 'nt' and not self.is_phone() and (
            not getattr(sys, 'frozen', False) or getattr(sys, '_svwb_downloader', False))

    def open_resource_downloader(self):
        if not self.has_resource_downloader():
            raise ApiError('请使用内置下载器的电脑版工具箱')
        if self.task:
            raise ApiError('请等当前任务完成后再打开资源下载器')
        if not self.demo and (not self.sw or self.sw.is_intl() or self.server_info().get('kind') != 'cn'):
            raise ApiError('资源下载器仅支持国服电脑版')
        args = [sys.executable]
        if not getattr(sys, 'frozen', False):
            args.append(os.path.join(os.path.dirname(os.path.dirname(__file__)), 'run_skinswap.py'))
        args.append('--resource-downloader')
        if not self.demo and self.cfg.get('game_dir'):
            args.extend(['--game', self.cfg['game_dir']])
        try:
            subprocess.Popen(args, env=clean_env(), close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as ex:
            raise ApiError(f'打开资源下载器失败：{ex}') from ex
        return {'ok': True}

    def launch_game(self):
        """启动当前选中的游戏：国服跳过启动器直启主程序（失败自动回退启动器），国际服走 Steam / Epic 静默启动或直启 exe。"""
        if os.name != 'nt' or self.demo:
            raise ApiError('只有电脑版能直接启动游戏')
        if self.task:
            raise ApiError('正在替换或还原，等它完成后再启动游戏')
        run = game_running()
        if run:
            raise ApiError(f'游戏已经在运行了（{run}）')
        now = time.monotonic()
        if now - getattr(self, '_launched_at', 0.0) < 2.5:
            raise ApiError('正在启动游戏，请稍候片刻')
        self._launched_at = now
        g = self.cfg.get('game_dir') or ''
        try:
            res = gamelaunch.launch_game(
                g,
                launcher_path=self.cfg.get('launcher_path') or self.launcher,
                launcher_ver=self.cfg.get('launcher_ver'),
                log=self.log,
            )
        except gamelaunch.LaunchError as ex:
            self._launched_at = 0.0
            raise ApiError(str(ex)) from ex
        if res.get('mode') == 'cn_launcher' and res.get('exe'):
            self.launcher = res['exe']
        self._launch_cache = None
        labels = {
            'cn_direct': '已直接启动国服主程序（跳过启动器）',
            'cn_launcher': '已通过合作版启动器启动国服',
            'intl_steam': '已通过 Steam 启动国际服',
            'intl_epic': '已通过 Epic 静默启动国际服',
            'intl_direct': '已直接启动国际服主程序',
        }
        mode = res.get('mode') or ''
        target = res.get('uri') or res.get('exe') or ''
        self.log(f'{labels.get(mode, "已启动游戏")}：{target}', 'ok')
        st = self.state()
        st['launched'] = {'mode': mode, 'title': res.get('title', '正在启动游戏'),
                          'text': res.get('text', ''), 'fallback': bool(res.get('fallback'))}
        return st

    def set_fps(self, on):
        g = self.cfg.get('game_dir') or ''
        if self.demo:
            raise ApiError('演示模式不能切换帧率')
        if not g:
            raise ApiError('请先选择影之诗的安装目录')
        if self.is_phone() and self._intl_game():
            raise ApiError('手机版国际服暂不支持高帧率（帧率代码编译在游戏安装包内，免 Root 无法修改）')
        if self._game_busy() or fps.game_running(g):
            raise ApiError('游戏正在运行，请先完全退出游戏再切换帧率', 409)
        self._fps_switch(on)
        return self.state()

    def _fps_switch(self, on, auto=False):
        intl_game = self._intl_game()
        if not on or on in (60, '60'):
            target = 0
        elif on in (90, '90') and not intl_game:
            target = 90
        else:
            target = 120
        label = f'开启 {target} 帧' if target else '恢复原版 60 帧'
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
            # 占住任务位，免得和“一键替换”（卡面异画也改 View.bytes）同时写文件
            self.task = {'kind': 'fps', 'label': label, 'done': 0, 'total': 0, 'text': '', 'started': time.time()}
        lines = []
        try:
            mod = fps_intl if intl_game else fps
            if not target:
                mod.restore_60(self.cfg.get('game_dir'), log=lines.append)
            elif target == 90 and not intl_game:
                fps.enable_fps(self.cfg.get('game_dir'), 90, log=lines.append)
            else:
                mod.enable_120(self.cfg.get('game_dir'), log=lines.append)
        except Exception as ex:
            for x in lines:
                self.log(x, 'debug')
            self.log(f'{label}失败：{ex}', 'error')
            self.log(traceback.format_exc(), 'debug')
            raise ApiError(f'{label}失败：{ex}', 500)
        finally:
            with self.lock:
                self.task = None
            self.refresh_fps()
        for x in lines:
            self.log(x, 'debug')
        with self.lock:
            self.cfg['fps120'] = 90 if target == 90 else bool(target)
            self._save_cfg()
        if target:
            if intl_game:
                self.log(('帧率补丁被游戏更新覆盖了，已自动重新开启' if auto else '已开启 120 帧')
                         + '。重新打开游戏，游戏设置里选「60」那一档实际就是 120 帧（国际服的档位文字改不了，界面上仍显示 60 / 30）', 'ok')
            else:
                self.log((f'游戏更新覆盖了 {target} 帧补丁，已自动重新开启' if auto else f'已开启 {target} 帧')
                         + f'。重新打开游戏，在游戏设置里把「帧率」选成 {target} 即可', 'ok')
            if not intl_game and fps.is_android(self.cfg.get('game_dir')):
                self.log('手机版已自动开启无损降发热：整屏封顶 894、3D 场景相机 70%（卡面文字满清晰度）、Spine 贴图 1024、关闭高帧物理同步', 'info')
            self.log('注意：游戏提示有版本更新时，请先切回「原版 60」，更新完成后再开启', 'warn')
        else:
            self.log('已恢复原版 60 帧，重新打开游戏生效（游戏设置里的帧率回到 60 / 30 两档）', 'ok')

    # ------------------------------------------------------------ 国际服口令（动态解密）
    def intl_info(self):
        """国际服 meta 的口令状态（国服/手机版返回 encrypted=False，界面上不显示这一块）。"""
        from . import intl
        info = {'encrypted': False, 'keyFile': False, 'builtin': True, 'canAuto': False}
        sw = self.sw
        if not sw or self.demo:
            return info
        meta = getattr(sw, 'meta', None)
        if self.is_phone():
            info['encrypted'] = bool(sw.is_intl())
        else:
            if not meta or not os.path.isfile(meta):
                return info
            try:
                info['encrypted'] = intl.is_encrypted(meta)
            except Exception:
                return info
        if not info['encrypted']:
            return info
        try:
            info['keyFile'] = os.path.isfile(os.path.join(self.data_dir, intl.KEY_FILE))
            info['builtin'] = intl.read_key(self.data_dir) == intl.BUILTIN_KEY
            info['canAuto'] = (not self.is_phone()) and bool(meta and intl.libnative_path(meta)) and os.name == 'nt'
        except Exception:
            info['canAuto'] = False
        return info

    def capture_intl_key(self):
        """国际服口令过期/失效：让游戏自己启动一次，从 libnative!sqlite3_key_v2 读出 44 字节口令。

        做法见 metakey 模块：只在启动瞬间下一次性断点，读到口令后恢复断点、立刻脱离调试并关掉游戏。"""
        if self.demo:
            raise ApiError('演示模式不能自动获取口令')
        if os.name != 'nt':
            raise ApiError('自动获取口令只支持 Windows 电脑版')
        self._require_game()
        from . import intl
        meta = getattr(self.sw, 'meta', None)
        if not meta or not intl.is_encrypted(meta):
            raise ApiError('当前用的不是加密的国际服 meta，不需要获取口令')
        if not intl.libnative_path(meta):
            raise ApiError('找不到游戏自带的 libnative.dll（应在 …_Data\\Plugins\\x86_64 下）')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
        if self._game_busy() or game_running():
            raise ApiError('游戏正在运行，请先完全退出游戏再自动获取口令', 409)
        dat = os.path.join(os.path.dirname(meta), 'dat')
        if not os.path.isdir(dat):
            raise ApiError('找不到国际服的缓存目录：' + dat)
        sw = self.sw

        def fn():
            self.log('自动获取国际服口令：会启动游戏一次（通常半分钟内），拿到口令后自动关掉游戏', 'warn')
            key = intl.capture_key(dat, self.data_dir, timeout=90.0, restart=False,
                                   log=lambda m: self.log(m, 'info'))
            self.refresh_meta()
            self.log('国际服口令已更新，现在可以正常读取资源索引了', 'ok')
            if sw is self.sw:
                self._start_catalogue(auto_check=False)     # 用新口令重新读一遍皮肤列表
            return '已获取国际服口令（%d 字节）' % len(key), {}

        return self._start_task('intlkey', '获取国际服口令', fn)
