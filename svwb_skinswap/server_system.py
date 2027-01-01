"""Backend（界面后台）的一部分：体检、工具新版本和更新包。

2026-12-21 从 server.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 server_base 取；
手机外壳会改写的 game_running / detect_game_dirs 从 server_hooks 取（每次调用都去 server 上找，改写照样生效）。"""
import re

from . import cardtracker, errlog, privacy
from .server_base import (_free_gb, _writable, ApiError, APP_NAME, checkupmod, exe_replaced, FOIL_SCENE_LABELS, game_kind,
    gamefs, hotfix, hotpatch, launch_exe, LOW_SPACE_GB, norm_foil_scenes, os, restart_args, sys, threading, time, updates,
    VERSION, webwin, xstyle, xstyles_missing_pack)
from .core import foil_outdated
from .server_hooks import (game_running)


class SystemMixin:
    # ------------------------------------------------------------ 体检（2026-12-14）
    # 用户出问题（匹配后被踢回标题、游戏突然要重新下载约 30GB、替换不生效）时一屏看清游戏现在的状态，一键导出报告发给作者。
    # 体检只读：不写游戏文件。资源索引（meta）只在游戏没开时以只读方式打开（游戏开着时打开会撞上游戏同步，见 _watch_game）。
    def _refresh_checkup_alert(self):
        """最近一次游戏的日志里有已知错误时记一条横幅提示（界面按内容记住关没关过，新的才弹）。"""
        if self.demo or sys.platform != 'win32':
            return
        try:
            alert = checkupmod.alert_for(self._log_scanner.sessions(self._gamelogs_dir(), limit=3))
        except Exception as ex:
            self.log(f'检查游戏日志里的错误时出错：{ex}', 'debug')
            return
        with self.lock:
            self.checkup_alert = alert

    def _tool_logs(self):
        return [self.log_file + '.old', self.log_file]

    def _checkup_sessions(self):
        """gamelogs 里最近的游戏（旧的在前），每次都标上「那时工具是否刚替换过」。"""
        sessions = self._log_scanner.sessions(self._gamelogs_dir())
        applies = checkupmod.apply_times(self._tool_logs())
        t = (self.sw.state.get('time') if self.sw and not self.demo else None)
        if t and not any(abs(a[0] - t) < 120 for a in applies):
            applies = sorted(applies + [(float(t), '替换')])         # 工具日志被清过时用替换记录里的时间兜底
        return checkupmod.annotate(sessions, applies), applies

    def _checkup_files(self, sw, rows):
        """写进游戏的文件：(总数, 还在几个, [被游戏换回/删掉的资源名], 其中写大的几个)。rows 为 None 时不看资源索引。"""
        from .core import sha1
        files = dict(sw.state.get('files') or {})
        kept, lost, grown = 0, [], 0
        for h, rec in files.items():
            name = rec.get('name') or h
            if rec.get('size'):
                grown += 1
            if rows is not None:
                r = rows.get(rec.get('name'))
                if r is not None and r.get('h') != h:
                    lost.append(name)            # 游戏下载了新版资源、索引改指别的文件：写过的那份游戏不再用
                    continue
            p = sw._path(h)
            st = rec.get('stat')
            try:
                key = gamefs.FS.stat_key(p)
                if st and key and list(key) == list(st):
                    kept += 1                    # 修改时间和大小都和写完时一样，不用读整个文件
                    continue
                same = bool(key) and sha1(gamefs.FS.read(p)) == rec.get('new')
            except OSError:
                same = False
            if same:
                kept += 1
            else:
                lost.append(name)
        return len(files), kept, lost, grown

    def _checkup_plan_counts(self):
        """当前生效（已经写进游戏）的方案，按功能列出：['主战者换皮 3 组', …]。"""
        out = []

        def add(n, txt):
            if n:
                out.append(txt.format(n=n))
        add(len(self._applied()), '主战者换皮 {n} 组')
        add(len(self._classic_applied()), '一代主战者 {n} 位')
        add(len(self._mods_applied()), '第三方 Mod {n} 个')
        add(len(self._home_applied()), '主页插画 {n} 张')
        add(len(self._sleeve_applied()), '卡背 {n} 个')
        add(len(self._card_art_applied()), '卡面异画 {n} 张')
        add(len(self._card_style_applied()), '卡牌风格 {n} 张')
        add(len(self._frame_gold_applied()), '暗金卡框 {n} 张')
        add(len(self._card_setfx_applied()), '兑换券入场特效 {n} 张')
        add(len(self._card_faces_applied()), '卡面互换 {n} 张')
        add(len(self._custom_cards_applied()), '自定义卡面 {n} 张')
        add(len(self._names_applied()), '卡牌改名 {n} 张')
        add(len(self._foil_scenes_applied()), '普卡显示为闪卡 {n} 个场景')
        add(len(self._stages_applied()), '战场背景 {n} 个场地')
        add(len(self._stage_swaps_applied()), '场景互换 {n} 个场地')
        add(len(self._avatar_applied()), '乐园小人 {n} 项')
        return out

    @staticmethod
    def _ck(label, status, value='', hint='', lst=None):
        """体检的一行：status 是 ok 正常 / warn 注意 / bad 有问题 / off 没有或不适用 / info 只是说明。"""
        d = {'label': label, 'status': status, 'value': value, 'hint': hint}
        if lst:
            d['list'] = list(lst)
        return d

    def _ck_code_patches(self, sw):
        """卡面异画补丁、诊断补丁（读游戏代码文件，只读）。返回 (行列表, 诊断补丁是否打开着)。"""
        ck = self._ck
        items, diag_on = [], bool(self.cfg.get('diag_battle'))
        intl_game = sw.is_intl()
        mod = sw._code_patch()
        try:
            sts = mod.status(sw.data_dir)
        except Exception as ex:
            sts, err = [], str(ex)
        else:
            err = ''
        act = None
        if sts:
            act_path = hotfix._active_copy([x['path'] for x in sts]) if mod is hotfix else sts[0]['path']
            act = next((x for x in sts if x['path'] == act_path), sts[0])
        # 卡面异画补丁：上次替换选了异画（或卡面互换里用了异画）才需要
        st0 = sw.state
        want = bool(st0.get('card_art')) or any(isinstance(x, (list, tuple)) and len(x) > 3 and x[3]
                                                for x in st0.get('card_faces') or [])
        label = '卡面异画补丁'
        cs = act.get('state') if act else 'unknown'
        why = (act.get('why') if act else '') or err
        if not sw._can_card_art():
            items.append(ck(label, 'warn' if want else 'off', '需重替换恢复' if want else '不支持',
                            '之前开启过卡面异画，手机国际服不支持该代码补丁会导致卡面变白，点「一键替换」恢复原卡面' if want
                            else ('手机版国际服暂不支持' if self._card_art() else '')))
        elif not act:
            items.append(ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                            '找不到游戏代码文件' + (f'（{err}）' if err else '')))
        elif cs == 'patched':
            items.append(ck(label, 'ok', '正常', '' if want else '现在的方案里没有异画，这个补丁不影响游戏'))
        elif cs == 'partial':
            items.append(ck(label, 'bad', '已损坏', '只打上了一部分。点「一键替换」重新打；还不行就导出体检报告发给作者'))
        elif cs == 'orig':
            items.append(ck(label, 'warn' if want else 'off', '已过期' if want else '未打',
                            '游戏更新换掉了代码文件，异画卡的人物动画会变回普通版。点「一键替换」重新打上' if want else ''))
        else:
            items.append(ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                            f'认不出这一版游戏代码（{why or "原因不明"}）' if want else ''))
        # 普卡显示为闪卡补丁（2026-12-16：国服改热更新程序集，电脑国际服改 GameAssembly.dll ⑦，手机国际服没有）
        label = '普卡显示为闪卡补丁'
        want_sc = norm_foil_scenes(st0.get('foil_scenes'))
        set_sc = norm_foil_scenes(self.cfg.get('foil_scenes'))
        fs = act.get('foil') if act else 'unknown'
        have_sc = norm_foil_scenes(act.get('foil_scenes')) if act else []
        sc_txt = '、'.join(FOIL_SCENE_LABELS.get(x, x) for x in (want_sc or set_sc))
        lost = [x for x in want_sc if act and x in (act.get('foil_lost') or {})]
        if not sw._can_foil():
            items.append(ck(label, 'off', '不支持', '手机版国际服暂不支持' if set_sc else ''))
        elif not want_sc and not set_sc and fs in ('orig', 'unknown'):
            items.append(ck(label, 'off', '未打', ''))
        elif lost and want_sc and set_sc == want_sc and not foil_outdated(act, want_sc):
            names = '、'.join(FOIL_SCENE_LABELS.get(x, x) for x in want_sc if x in lost)
            items.append(ck(label, 'warn', '少了几处', f'这一版游戏代码认不出「{names}」，这里的普卡仍显示普通版，要等工具更新'))
        elif fs == 'patched' and want_sc and have_sc == want_sc and set_sc == want_sc:
            items.append(ck(label, 'ok', '正常', f'生效场景：{sc_txt}'))
        elif fs == 'partial':
            items.append(ck(label, 'bad', '已损坏', '只打上了一部分。点「一键替换」重新打；还不行就导出体检报告发给作者'))
        elif fs == 'unknown':
            items.append(ck(label, 'bad', '已损坏',
                            f'认不出这一版游戏代码（{(act.get("foil_why") if act else "") or "原因不明"}）'))
        elif set_sc != want_sc:
            items.append(ck(label, 'warn', '已过期', '设置改了，点「一键替换」后生效'))
        else:
            items.append(ck(label, 'warn', '已过期',
                            f'游戏更新换掉了代码文件，{sc_txt}里的普卡不再显示成闪卡。点「一键替换」重新打上'))
        # 诊断补丁（设置里「诊断：记录开局被踢的原因」，只有国服有）
        label = '诊断补丁（记录开局被踢的原因）'
        want = bool(self.cfg.get('diag_battle'))
        if intl_game:
            items.append(ck(label, 'off', '未打', '国际服没有这个补丁'))
            return items, False
        have = None if act is None or (act.get('evo') == 'unknown' and not act.get('diag')) else bool(act.get('diag'))
        old = bool(have and act.get('evo') == 'patched' and act.get('evo_ver', hotfix.EVO_VER) < hotfix.EVO_VER)
        diag_on = want or bool(have)
        if have is None:
            items.append(ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                            '读不出游戏代码，判断不了有没有打上' if want else ''))
        elif have and want and not old:
            items.append(ck(label, 'ok', '正常（已打开）',
                            '开局被踢回标题时会把原因写进游戏日志。查完原因可以点下面的「关掉诊断补丁」'))
        elif have and want:
            items.append(ck(label, 'warn', '已过期', '工具更新了诊断补丁，点「一键替换」换成新版'))
        elif have:
            items.append(ck(label, 'warn', '已过期', '设置里已经关了，点「一键替换」后才会从游戏代码里去掉'))
        elif want:
            items.append(ck(label, 'warn', '已过期',
                            '设置里打开了，但游戏代码里没有（还没替换，或者被游戏更新覆盖了）。点「一键替换」打上'))
        else:
            items.append(ck(label, 'off', '未打', ''))
        return items, diag_on

    def _ck_fps(self):
        try:
            f = self.refresh_fps()
        except Exception as ex:
            f = {'state': 'unknown', 'error': str(ex)}
        want = self.cfg.get('fps120')
        label = '120 帧补丁'
        if not f:
            return self._ck(label, 'off', '未打', '')
        st = f.get('state')
        if st in ('120', '90'):
            return self._ck(label, 'ok', f'正常（{st} 帧）', '')
        if st == '60':
            if want:
                tip = ('退出游戏后工具会自动重新打上' if self.cfg.get('auto_rescan', True)
                       else '到「设置」里重新选择高帧率档位')
                return self._ck(label, 'warn', '已过期', f'游戏更新把高帧率补丁覆盖了，{tip}')
            return self._ck(label, 'off', '未打', '')
        if st == 'mixed':
            return self._ck(label, 'bad', '已损坏', '只有一部分游戏代码副本打上了。到「设置」里把「120 帧」关掉再打开')
        return self._ck(label, 'bad' if want else 'off', '已损坏' if want else '未打',
                        f'认不出这一版游戏代码（{f.get("error") or "原因不明"}）' if want else '')

    def checkup(self):
        """体检：游戏、工具的改动、别的 Mod、最近的游戏。只读。返回给界面的字典（render_text 能写成文本）。"""
        with self._checkup_lock:
            return self._checkup()

    HELD = '游戏运行中，退出后再检查'
    HELD_TIP = '游戏开着时工具不读资源索引：正好碰上游戏整理索引的话，游戏下次启动会要求重新下载约 30 GB'

    def _checkup(self):
        demo, phone = self.demo, self.is_phone()
        sw = None if demo else self.sw
        # 体检只读进程状态：不能用 _game_busy()（它会改写 self.running，游戏刚退出时点体检，监视线程就漏掉这次退出的收尾）
        try:
            name = None if demo else game_running()
        except Exception:
            name = None
        # 游戏开着（或刚退出、后台还没放开）时不打开资源索引
        meta_ok = bool(sw) and not name and not getattr(sw, 'hold_meta', False)
        res = {'time': time.time(), 'version': VERSION, 'demo': demo, 'phone': phone, 'running': name,
               'sections': []}
        res['sections'].append({'key': 'game', 'title': '游戏', 'items': self._ck_game(sw, name, meta_ok)})
        items, res['diagOn'] = self._ck_tool(sw, meta_ok)
        res['sections'].append({'key': 'tool', 'title': '工具的改动', 'items': items})
        res['sections'].append({'key': 'mods', 'title': '别的 Mod', 'items': self._ck_mods(sw)})
        res['sections'].append({'key': 'games', 'title': '最近的游戏', 'items': self._ck_games()})

        n_bad = sum(1 for sec in res['sections'] for it in sec['items'] if it['status'] == 'bad')
        n_warn = sum(1 for sec in res['sections'] for it in sec['items'] if it['status'] == 'warn')
        res['level'] = 'bad' if n_bad else 'warn' if n_warn else 'ok'
        res['summary'] = (f'发现 {n_bad} 个问题' + (f'、{n_warn} 处要注意' if n_warn else '') if n_bad else
                          f'{n_warn} 处要注意' if n_warn else '没有发现问题')
        res['canRevert'] = bool(not demo and sw and (self._applied_all() or self._classic_applied())) or bool(
            demo and self.demo_applied)
        res['alert'] = dict(self.checkup_alert) if self.checkup_alert else None
        res['text'] = checkupmod.render_text(res, APP_NAME)
        return res

    # ------------------------------------------------------------ 首次使用向导（2026-12-26）
    def guide(self):
        """第一次使用时的检查结果：游戏、资源、磁盘空间、手机权限和当前区服的功能限制。只读。"""
        ck, phone = self._ck, self.is_phone()
        with self._checkup_lock:
            sw = self.sw
            try:
                name = game_running()
            except Exception:
                name = None
            items = self._ck_game(sw, name, bool(sw) and not name and not getattr(sw, 'hold_meta', False))
            intl = bool(sw) and sw.is_intl()
        if phone:
            from . import phonedirs
            c = phonedirs.compatibility([{'persist': getattr(sw, 'persist', '')}])
            items.append(ck('文件服务权限', 'bad' if c['mode'] == 'unknown' else 'ok',
                            {'shell': '调试权限', 'root': 'Root 权限'}.get(c['mode'], '无法确认'),
                            c['hint'] if c['mode'] == 'unknown' else ''))
        free = _free_gb(self.data_dir)
        if free is not None:
            items.append(ck('可用空间', 'warn' if free < LOW_SPACE_GB else 'ok', f'{free:.1f} GB',
                            '原版备份和缓存需要空间，请先清理磁盘' if free < LOW_SPACE_GB else ''))
        if phone:
            items.append(ck('功能限制', 'info', '手机国际服' if intl else '手机国服',
                            '卡面异画、120 帧、暗金卡框、普卡显示为闪卡和记牌器需要改游戏代码，暂不支持' if intl
                            else '登录界面换图只有电脑版支持'))
        return {'items': items, 'ready': bool(sw) and not any(x['status'] in ('bad', 'warn') for x in items)}

    def guide_done(self):
        with self.lock:
            if self.cfg.pop('guide', None):
                try:
                    self._save_cfg()
                except OSError as ex:
                    self.log(f'无法保存向导状态：{ex}', 'debug')
        return self.state()

    # 体检的四栏。sw：SkinSwapper（没选游戏目录或演示模式时是 None）；meta_ok：现在能不能打开资源索引
    def _ck_game(self, sw, name, meta_ok):
        """第 1 栏「游戏」。name：正在运行的游戏进程名。"""
        ck, demo, phone = self._ck, self.demo, self.is_phone()
        items = []
        gdir = self.cfg.get('game_dir') or ''
        if demo:
            items.append(ck('游戏', 'info', '演示模式下不检查'))
        else:
            items.append(ck('游戏目录', 'ok' if sw else 'bad', gdir or '未设置',
                            '' if sw else (self.game_error or '在顶部选好影之诗的安装目录')))
            if sw:
                kind = {'cn': '国服', 'intl': '国际服'}.get(game_kind(gdir) if not phone else 'cn', '认不出')
                if phone:
                    kind = '手机版（' + ('国际服' if sw.is_intl() else '国服') + '）'
                items.append(ck('版本', 'info', kind))
                pd = self._check_played_dir()
                if pd:
                    items.append(ck('游戏实际运行的目录', 'bad', pd,
                                    '和工具选的不是同一份：替换写在没在用的那一份上，游戏里看不到效果。'
                                    '在顶部点「更换」选这个目录，再「一键替换」'))
                    items[-1]['use'] = pd              # 首次使用向导里直接给按钮
                elif not phone:
                    items.append(ck('游戏实际运行的目录', 'ok', '和工具选的一致'))
            items.append(ck('游戏进程', 'warn' if name else 'ok', f'正在运行（{name}）' if name else '没在运行',
                            '替换、还原要等游戏关闭后进行' if name else ''))
            items += self._ck_meta(sw, name, meta_ok)
            if sw and not phone:
                items += self._ck_sync(sw)
        return items

    def _ck_meta(self, sw, name, meta_ok):
        """资源索引是不是正常。"""
        ck = self._ck
        if not sw:
            return [ck('资源索引', 'off', '没有选游戏目录')]
        if not meta_ok:
            return [ck('资源索引', 'warn', self.HELD if name else '游戏刚退出，几秒后点「重新检查」', self.HELD_TIP)]
        self.refresh_meta()
        m = dict(self.meta_info or {})
        if m.get('unreadable'):
            return [ck('资源索引', 'bad', '读不出来',
                       f'{m.get("error") or "原因不明"}。先完全退出游戏再点「重新检查」；还不行就导出体检报告发给作者')]
        gb = m.get('needGb', 0) or 0
        if m.get('broken'):
            tip = (f'下次启动游戏会要求重新下载约 {gb} GB。'
                   + ('没有找到可用的索引备份，只能在游戏里重新下载。' if not m.get('canRestore') else
                      '缓存文件都还在。游戏上次登录时同步资源清单失败了，现在恢复会被游戏再次清掉：先启动一次游戏，'
                      '出现下载提示时直接关掉（不要下载），再回工具点顶部的「一键恢复」。' if m.get('syncFailed') else
                      '缓存文件都还在，点顶部的「一键恢复」就行，不用重新下载。'))
            return [ck('资源索引', 'bad', '被游戏清空了', tip)]
        return [ck('资源索引', 'ok', '正常' + (f'（游戏里还有约 {gb} GB 资源没下载）' if gb >= 1 else ''))]

    def _ck_sync(self, sw):
        """游戏上次登录时资源同步成没成功（读游戏自己的 Player.log，只读）。"""
        ck = self._ck
        try:
            sf = sw.last_sync_failed()          # 读游戏自己的 Player.log（只读）
        except Exception:
            sf = None
        if sf:
            return [ck('上次登录的资源同步', 'bad', '失败了',
                       '游戏上次登录时同步资源清单失败、之后没进过主页。这种情况下次启动游戏会把资源索引清空，'
                       '要求重新下载约 30 GB。先别重新下载：启动一次游戏，出现下载提示时直接关掉，'
                       '再回工具看顶部有没有「一键恢复」')]
        if sf is False:
            return [ck('上次登录的资源同步', 'ok', '正常')]
        return []

    def _ck_tool(self, sw, meta_ok):
        """第 2 栏「工具的改动」。返回 (各项, 诊断补丁开没开)。"""
        ck, demo = self._ck, self.demo
        items = []
        plan = self._checkup_plan_counts()
        items.append(ck('生效的方案', 'info' if plan else 'off',
                        f'共 {len(plan)} 类' if plan else '没有（游戏里是原版）', '', plan))
        try:
            dirty = bool(self.state().get('dirty'))
        except Exception:
            dirty = False
        items.append(ck('设置有没有改了还没替换', 'warn' if dirty else 'ok', '有改动还没替换' if dirty else '没有',
                        '点「一键替换」把改动写进游戏' if dirty else ''))
        if demo:
            items.append(ck('写进游戏的文件', 'info', '演示模式下不检查'))
        elif sw:
            items += self._ck_files(sw, meta_ok)
        items += self._ck_fresh(sw, meta_ok)
        diag_on = bool(self.cfg.get('diag_battle'))
        if demo:
            items.append(ck('游戏代码补丁', 'info', '演示模式下不检查', '卡面异画补丁、120 帧补丁、诊断补丁'))
        elif sw:
            try:
                rows_p, diag_on = self._ck_code_patches(sw)
                items += rows_p
            except Exception as ex:
                items.append(ck('游戏代码补丁', 'bad', '检查出错', str(ex)))
            items.append(self._ck_fps())
        return items, diag_on

    def _ck_files(self, sw, meta_ok):
        """写进游戏的文件还在不在。"""
        ck, items = self._ck, []
        rows = None
        if meta_ok:
            try:
                rows = sw._rows()
            except Exception:
                rows = None
        try:
            total, kept, lost, grown = self._checkup_files(sw, rows)
        except Exception as ex:
            total, kept, lost, grown = -1, 0, [], 0
            items.append(ck('写进游戏的文件', 'bad', '检查出错', str(ex)))
        if total == 0:
            items.append(ck('写进游戏的文件', 'off', '没有'))
        elif total > 0:
            txt = f'共 {total} 个：还在 {kept} 个，被游戏换回 {len(lost)} 个'
            tip = (f'其中 {grown} 个比原文件大。' if grown else '') + (
                '游戏更新会把替换过的文件换回原版，点「一键替换」重新替换' if lost else '')
            if rows is None and meta_ok is False:
                tip += ('；' if tip else '') + '游戏开着，没看资源索引，只核对了文件内容'
            items.append(ck('写进游戏的文件', 'warn' if lost else 'ok', txt, tip,
                            lost[:12] + ([f'…等 {len(lost)} 个'] if len(lost) > 12 else [])))
        return items

    def _ck_fresh(self, sw, meta_ok):
        """替换是不是最新的。"""
        ck, demo, items = self._ck, self.demo, []
        # 替换是否最新（游戏开着时只给上次检查的结果，免得打开资源索引）
        if demo or meta_ok:
            try:
                need, why = self._fresh(self._engine_swaps())
                if not demo:
                    self._set_health(need, why)
                items.append(ck('替换是否最新', ('bad' if str(why).startswith('游戏') else 'warn') if need else 'ok',
                                '需要重新替换' if need else '最新', why if need else ''))
            except Exception as ex:
                items.append(ck('替换是否最新', 'bad', '检查出错', str(ex)))
            if sw:
                try:
                    stale = bool(sw.logic_stale())
                except Exception:
                    stale = False
                items.append(ck('替换方式', 'warn' if stale else 'ok', '已过期' if stale else '正常',
                                '工具更新了替换方式，点「一键替换」重新替换一次' if stale else ''))
        elif sw:
            h = dict(self.health or {})
            if h:
                items.append(ck('替换是否最新', 'warn' if h.get('need') else 'ok',
                                ('需要重新替换' if h.get('need') else '最新') + f'（{checkupmod.fmt_time(h.get("time"))} 检查的）',
                                (h.get('reason') or '') + '。' + self.HELD if h.get('need') else self.HELD))
            else:
                items.append(ck('替换是否最新', 'warn', self.HELD, self.HELD_TIP))
        return items

    def _ck_mods(self, sw):
        """第 3 栏「别的 Mod」。"""
        ck, demo = self._ck, self.demo
        items = []
        if demo:
            items.append(ck('别的 Mod', 'info', '演示模式下不检查'))
        elif not sw:
            items.append(ck('别的 Mod', 'off', '没有选游戏目录'))
        elif self.foreign_checked is None:
            items.append(ck('别的 Mod', 'info', '还在核对', '打开工具后要十几秒（第一次更久），稍后点「重新检查」'))
        else:
            fo = dict(self.foreign_info or {})
            ew = fo.get('elsewhere')
            if not fo.get('n') and not ew:
                items.append(ck('别的 Mod', 'ok', '没有发现', f'{checkupmod.fmt_time(self.foreign_checked)} 核对的'))
            if fo.get('n'):
                who = list(fo.get('skins') or []) + (['游戏主数据'] if fo.get('master') else [])
                hint = '涉及下面这些主战者。想换回原版点顶部的「一键还原原版」；想留着可以先「导出成 Mod」'
                items.append(ck('别的 Mod', 'warn', f'{fo["n"]} 个文件被改过、工具里没有记录（可能是别的 Mod）', hint, who))
            if ew:
                who = list(ew.get('skins') or []) + (['游戏主数据'] if ew.get('master') else [])
                items.append(ck('之前替换的文件', 'warn', f'{ew.get("n", 0)} 个文件是本工具之前替换的',
                                f'记录在「{ew.get("dir")}」，当前数据目录里没有。点顶部的「导入之前的替换记录」后就能照常还原和替换', who))
        return items

    def _ck_games(self):
        """第 4 栏「最近的游戏」。"""
        ck, demo, phone = self._ck, self.demo, self.is_phone()
        items = []
        if demo:
            items.append(ck('游戏日志', 'info', '演示模式下不检查'))
        elif phone or sys.platform != 'win32':
            items.append(ck('游戏日志', 'off', '手机版读不到游戏日志'))
        else:
            sessions, applies = self._checkup_sessions()
            if applies:
                items.append(ck('工具上次替换/还原', 'info', checkupmod.fmt_time(applies[-1][0]), applies[-1][1]))
            if not sessions:
                items.append(ck('游戏日志', 'info', '还没有备份',
                                f'游戏退出后工具会把游戏日志备份到 {self._gamelogs_dir()}（留 {self.GAME_LOG_KEEP} 份）'))
            else:
                n_kick = sum(len(s['kicks']) for s in sessions)
                n_sync = sum(1 for s in sessions if s['sync'])
                st = 'ok' if not (n_kick or n_sync) else 'bad'
                items.append(ck(f'最近 {len(sessions)} 次游戏', st,
                                ('没有发现已知错误' if st == 'ok' else
                                 '、'.join(x for x in (f'开局被踢 {n_kick} 次' if n_kick else '',
                                                      f'资源同步失败 {n_sync} 次' if n_sync else '') if x)),
                                f'{checkupmod.fmt_time(sessions[0]["time"])} 到 {checkupmod.fmt_time(sessions[-1]["time"])}'
                                f'（按游戏退出的时间）'))
                shown = 0
                for s in reversed(sessions):
                    probs = checkupmod.session_problems(s)
                    if not probs:
                        continue
                    kinds = []
                    for k, _ in probs:
                        if checkupmod.KIND_LABEL[k] not in kinds:
                            kinds.append(checkupmod.KIND_LABEL[k])
                    items.append(ck(f'{checkupmod.fmt_time(s["time"])} 退出的那次游戏', 'bad', '、'.join(kinds),
                                    checkupmod.apply_note(s), [t for _, t in probs]))
                    shown += 1
                    if shown >= 12:
                        break
        return items

    def checkup_zip(self):
        """导出体检报告：体检结果 + 工具最近日志 + 最近几份游戏日志，打成一个 zip。返回 (zip 字节, 文件名, 体检结果)。"""
        res = self.checkup()
        logs = []
        if not self.demo and sys.platform == 'win32' and not self.is_phone():
            d = self._gamelogs_dir()
            try:
                names = sorted(f for f in os.listdir(d) if f.endswith('.log'))[-5:]
            except OSError:
                names = []
            logs += [(f, os.path.join(d, f)) for f in names]
            for p, tag in self._player_logs():             # 游戏自己的日志（可能还没备份的这一次），只读
                logs.append((f'当前_{tag}_{os.path.basename(p)}', p))
        ignored = errlog.summary()
        tool_log = self.export_logs()
        if ignored:                    # 照样继续运行、但出过错的地方（errlog.note）
            tool_log += '\n\n=== 这次运行里被忽略的错误 ===\n' + '\n'.join(ignored) + '\n'
        data = checkupmod.build_zip(res['text'], tool_log, logs)
        name = f'影之诗工具箱体检-{time.strftime("%Y%m%d-%H%M%S")}.zip'
        return data, name, res

    def checkup_save(self):
        """手机版导出：zip 存到手机的「下载」文件夹（外壳只能分享文字，分享的是体检报告文本）。"""
        data, name, res = self.checkup_zip()
        path = ''
        if self.is_phone():
            d = '/storage/emulated/0/Download'
            path = f'{d}/{name}'
            try:
                gamefs.FS.makedirs(d)
                gamefs.FS.write_atomic(path, data)
            except Exception as ex:
                path = ''
                self.log(f'体检报告没能存到下载文件夹：{ex}', 'warn')
        else:
            raise ApiError('电脑版请用「导出体检报告」下载')
        if path:
            self.log(f'已导出体检报告：{path}', 'ok')
        return {'path': path, 'text': privacy.scrub(res['text'])}

    # ------------------------------------------------------------ 缓存（2026-12-21）
    CACHE_DIRS = ('fitcache', 'texcache', 'cache')       # 都能重新生成；备份、数据包、Mod、日志不在里面

    def _cache_files(self):
        for d in self.CACHE_DIRS:
            for base, _dirs, names in os.walk(os.path.join(self.data_dir, d)):
                for n in names:
                    if d == 'fitcache' and not re.search(r'\.(bin|json)(\.|$)', n):
                        continue                         # 资源索引的副本：正在用，很小，删了马上又要重做
                    p = os.path.join(base, n)
                    try:
                        yield p, os.path.getsize(p)
                    except OSError:
                        continue                         # 刚被别的线程删掉

    def _tidy_caches(self, sw):
        """打开工具后在后台把以前版本留下的缓存换成省地方的存法（core_compute.tidy_caches）。只有第一次要几秒，
        之后没有要换的，马上就完。开始替换、打开游戏、退出工具时停下，下次打开接着做。"""
        def stop():
            return self.quit_event.is_set() or sw is not self.sw or bool(self.task or self.running)
        if self.demo or not sw or stop():
            return
        try:
            before = self.cache_info()['bytes']
            sw.tidy_caches(stop)
            freed = before - self.cache_info()['bytes']
            if freed >= 50 << 20:
                self.log(f'整理了缓存的存法，省出 {freed >> 20} MB（缓存都还在，不用重新生成）', 'info')
        except Exception as ex:
            self.log(f'整理缓存时出错：{ex}', 'debug')

    def cache_info(self):
        return {'bytes': sum(n for _p, n in self._cache_files())}

    def cache_clear(self):
        if self.loading:
            raise ApiError('正在读取皮肤列表，请稍候再清理', 409)

        def fn():
            freed = left = 0
            if self.sw:
                self.sw.stop_classic_bg(wait=5)          # 后台正在提前生成一代主战者：停下，清完重新安排
                self.sw._classic_bg_ready = None
            for p, n in list(self._cache_files()):
                try:
                    os.remove(p)
                    freed += n
                except OSError:
                    left += 1                            # 正在用的删不掉，下次再清
            text = f'清出 {freed / (1 << 30):.1f} GB' if freed >= 100 << 20 else f'清出 {freed / (1 << 20):.0f} MB'
            text += f'，{left} 个正在用的没删' if left else ''
            self.log(f'清理缓存：{text}', 'ok')
            return text, {}
        self._require_idle()
        return self._start_task('cache', '清理缓存', fn)

    # ------------------------------------------------------------ 工具新版本
    def check_app_update(self, auto=False):
        """后台对比 GitHub 上的版本（启动时自动查一次；界面上点版本号可以再查）。"""
        with self.lock:
            if self.app_update_checking:
                return self.state()
            self.app_update_checking = True

        def run():
            try:
                info = updates.check(VERSION, f'Shadowverse-Toolbox/{VERSION}',
                                     platform='android' if self.is_phone() else 'windows', build=hotpatch.running_key()[1])
                info['time'] = time.time()
                if info['newer']:
                    self.log((f'v{VERSION} 有重新发布的修正版' if info['rebuilt'] else f'发现新版本 v{info["latest"]}（当前 v{VERSION}）')
                             + '，点界面上的版本号即可更新', 'warn')
                elif not auto:
                    self.log(f'已是最新版本（v{VERSION}）', 'ok')
            except Exception as ex:
                info = {'error': str(ex), 'time': time.time()}
                if not auto:
                    self.log(f'检查新版本失败：{ex}', 'warn')
            with self.lock:
                self.app_update = info
                self.app_update_checking = False

        threading.Thread(target=run, daemon=True).start()
        return self.state()

    def is_phone(self):
        return False                            # 手机版（svapp.py）改成 True

    def bar_pad(self):
        """手机版顶部要给状态栏让出的高度（网页像素）。
        2026-12-10：手机版顶栏被状态栏压住。当时按「外壳有没有 fitBars」猜：旧外壳才由网页让位。
        2026-12-11：2.5.3（外壳有 fitBars）还是被压住——外壳换成网页界面时新容器挂上窗口前就请求了留边，
        系统不一定再把状态栏高度发给它，边距就是 0。所以不再猜，直接量：网页控件顶端在屏幕上的位置比状态栏低多少，
        被压住多少就让多少；外壳自己留好了边时量出来是 0，不会让两遍。量的结果每 2 秒更新一次。"""
        if not self.is_phone():
            return 0
        now = time.time()
        cached = getattr(self, '_bar_pad_t', None)
        if cached and now - cached[0] < 2:
            return cached[1]
        pad = 0
        try:
            from java import jclass, jarray, jint
            # 用 App 自己的类加载器找：单参数 forName 按「调用者」的加载器找，Python 的请求线程上没有 App 的 Java 调用帧，
            # 会落到系统加载器，报 ClassNotFoundException（2026-12-16 诊断日志：第一次量成功，之后每次都失败）
            app = jclass('com.chaquo.python.Python').getPlatform().getApplication()
            Cls = jclass('java.lang.Class').forName('io.github.svtoolbox.MainActivity', True, app.getClassLoader())
            fa = Cls.getDeclaredField('current')
            fa.setAccessible(True)
            act = fa.get(None)
            web = None
            if act is not None:
                fw = Cls.getDeclaredField('web')
                fw.setAccessible(True)
                web = fw.get(act)
            if web is not None and web.isAttachedToWindow():
                loc = jarray(jint)(2)
                web.getLocationOnScreen(loc)
                res = act.getResources()
                rid = res.getIdentifier('status_bar_height', 'dimen', 'android')
                sb = res.getDimensionPixelSize(rid) if rid else 0
                sdk = jclass('android.os.Build$VERSION').SDK_INT
                if sdk >= 30:
                    try:                                  # 刘海屏的实际高度可能比 dimen 里写的大
                        T = jclass('android.view.WindowInsets$Type')
                        ins = web.getRootWindowInsets()
                        if ins is not None:
                            sb = max(sb, ins.getInsets(T.statusBars() | T.displayCutout()).top)
                    except Exception:
                        errlog.note()
                over = sb - int(loc[1])
                if over > 2:
                    pad = int(round(over / res.getDisplayMetrics().density))
            if not getattr(self, '_bar_pad_logged', False):
                self._bar_pad_logged = True
                try:
                    app = jclass('com.chaquo.python.Python').getPlatform().getApplication()
                    pi = app.getPackageManager().getPackageInfo(app.getPackageName(), 0)
                    shell = f'{pi.versionName}（{pi.versionCode}）'
                    sdk = jclass('android.os.Build$VERSION').SDK_INT
                    target = app.getApplicationInfo().targetSdkVersion
                except Exception:
                    shell, sdk, target = '读不了', '?', '?'
                self.log(f'手机安装包 {shell}，系统 SDK {sdk}，目标 SDK {target}；顶栏被状态栏压住 {pad} 像素'
                         + ('，网页自己往下让' if pad else ''), 'info')
        except Exception as ex:
            self.log(f'量状态栏位置失败：{ex!r}', 'debug')
        prev = getattr(self, '_bar_pad_t', None)
        if prev and prev[1] != pad:
            self.log(f'顶栏让位从 {prev[1]} 改成 {pad} 像素（外壳的留边刚生效或状态栏变了）', 'debug')
        self._bar_pad_t = (now, pad)
        return pad

    def xstyle_pack_state(self):
        """卡牌风格页的「联动风格数据包」：supported 手机版为假（不提供联动风格）；have 有能用的数据包；
        source download/bundled；waiting 选了联动风格但没有数据包、暂时不生效的卡数。"""
        if self.is_phone():
            return {'supported': False, 'have': False, 'source': '', 'waiting': 0, 'missingSel': [], 'missingNames': []}
        have = xstyle.available()
        waiting = 0 if have else sum(1 for v in self._card_style().values() if xstyle.looks_like_xstyle(v))
        # 2026-12-11：missingSel = 替换时真会因为缺数据包保持原版的卡（选了动态异画/自定义卡面的那几张本来就不写联动风格，
        # 不算），右栏和顶部提示按它提醒；missingNames 是对应的卡名，顺序一致。数据包下好后自动变空。
        miss = self._xstyle_missing()
        return {'supported': True, 'have': have, 'source': xstyle.source(), 'waiting': waiting,
                'missingSel': [str(c) for c in miss], 'missingNames': [self._card_name(c) for c in miss]}

    def _xstyle_missing(self):
        """选了联动风格、因为缺数据包这次替换会保持原版的卡 ID（按配置算，不用等游戏目录读好）。手机版不提供联动风格，给空。"""
        if self.is_phone():
            return []
        try:
            return xstyles_missing_pack(self._card_style(), self._card_art(), self._custom_cards())
        except Exception as ex:
            self.log(f'检查联动风格数据包失败：{ex!r}', 'debug')
            return []

    def download_xstyles(self):
        """卡牌风格页「下载联动风格数据包」：在 GitHub 最新发布里找附件 → 下载到数据目录 → 校验 → 换上。"""
        if self.is_phone():
            raise ApiError('手机版暂不提供联动风格')

        def prog(done, total):
            mb = done / 1048576
            self._progress(done, total, f'{mb:.1f} / {total / 1048576:.1f} MB' if total else f'{mb:.1f} MB')

        def fn():
            ua = f'Shadowverse-Toolbox/{VERSION}'
            self._progress(0, 0, '正在查找数据包…')
            info = updates.find_xstyles(ua, xstyle.ASSET_NAME)
            self.log(f'开始下载联动风格数据包（{info["tag"]}，{(info.get("size") or 0) / 1048576:.1f} MB）', 'info')
            tmp = os.path.join(self.data_dir, xstyle.ZIP_NAME + '.download')
            updates.download_xstyles(info, tmp, ua, prog)
            try:
                n = xstyle.install(tmp)
            except ValueError as ex:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise ApiError(f'数据包不对：{ex}')
            self.log(f'联动风格数据包已下载（{n} 个风格），在卡牌风格页选择后点「一键替换」生效', 'ok')
            return f'已下载 {n} 个联动风格，选好后点「一键替换」生效', {}

        return self._start_task('xstyles', '下载联动风格数据包', fn)

    def update_mode(self):
        """这次更新怎么装：'patch'（只下载热更新包，几 MB）/ 'full'（下载完整 exe）/ ''。"""
        info = self.app_update or {}
        if not info.get('newer'):
            return ''
        p = info.get('patch') or {}
        if (p.get('sha256') and p.get('download') and hotpatch.root_dir()
                and int(p.get('runtime') or 99) <= hotpatch.shell_runtime() and not self._patch_failed(info)):
            return 'patch'
        return 'full'

    def _patch_failed(self, info):
        return bool(self._patch_need_full) and self._patch_need_full == info.get('latest')

    def installer_need(self):
        """这次更新要不要重新下载安装包（exe / APK）：(结论, 说明)。
        no 只装更新包就行；advise 更新包能装，但有些改动只在新安装包里；must 装不了更新包；空 = 没有新版本，或安装文件还没传上去。"""
        info = self.app_update or {}
        patch = info.get('patch') or {}
        if not info.get('newer') or not (patch.get('download') or (info.get('download') and not self.is_phone())):
            return '', ''
        if self.update_mode() != 'patch':
            return 'must', ''
        row = info.get('installer') or {}
        if updates.parse_version(row.get('since')) > updates.parse_version(hotpatch.builtin_version()):
            return 'advise', row.get('why') or ''
        return 'no', ''

    def can_install(self):
        """能不能一键更新：返回 (能否, 不能的原因)。"""
        info = self.app_update or {}
        if not info.get('newer'):
            return False, '已是最新版本'
        if self.update_mode() == 'patch':
            return True, ''
        if self.is_phone() and not (info.get('patch') or {}).get('download'):
            return False, '这个版本的手机版更新包还没发布，发布后再更新'
        if self.is_phone():
            return False, '这次要安装新的 APK，不能只装更新包'
        if not getattr(sys, 'frozen', False):
            return False, '从源码运行时不能自动更新'
        if not info.get('download'):
            return False, '这个版本在 GitHub 上还没有可下载的 exe'
        return True, ''

    def install_update(self):
        """下载新版 exe → 校验 → 旧 exe 改名成 .old（运行中的 exe 不能覆盖，但能改名）→ 新 exe 放到原来的名字 → 重启。
        有热更新包、外壳也够用时，只下载更新包（hotpatch.py），装好后重启。"""
        ok, why = self.can_install()
        if not ok:
            raise ApiError(why)
        if self.update_mode() == 'patch':
            return self._install_patch()
        exe = sys.executable
        folder = os.path.dirname(exe)
        if not _writable(folder):
            raise ApiError(f'工具所在的文件夹不能写入（{folder}），没法自动更新。请打开更新页面手动下载')
        info = dict(self.app_update)
        ver = info['latest']
        self.log(f'开始下载新版本 v{ver}' + (f'（{info["size"] / 1048576:.1f} MB）' if info.get('size') else ''), 'info')

        def prog(done, total):
            mb = done / 1048576
            self._progress(done, total, f'{mb:.1f} / {total / 1048576:.1f} MB' if total else f'{mb:.1f} MB')

        def fn():
            new = exe + '.download'
            updates.download_exe(info, new, f'Shadowverse-Toolbox/{VERSION}', prog)
            self._progress(1, 1, '下载完成，正在替换…')
            old = exe + '.old'
            try:
                if os.path.exists(old):
                    os.remove(old)
            except OSError:
                old = f'{exe}.old-{int(time.time())}'
            os.replace(exe, old)
            try:
                os.replace(new, exe)
            except OSError:
                os.replace(old, exe)            # 新的放不上去就把旧的改回来
                raise
            self.log(f'已下载并替换成 v{ver}（校验通过），正在重新打开工具…', 'ok')
            threading.Thread(target=self._restart, args=(exe,), daemon=True).start()
            return f'已更新到 v{ver}，正在重新打开…', {'restart': True, 'version': ver}

        return self._start_task('update', '更新工具', fn)

    def _install_patch(self):
        info = dict(self.app_update)
        ver = info['latest']
        p = info['patch']
        self.log(f'开始下载新版本 v{ver} 的更新包（{(p.get("size") or 0) / 1048576:.1f} MB，只更新程序代码）', 'info')

        def prog(done, total):
            mb = done / 1048576
            self._progress(done, total, f'{mb:.1f} / {total / 1048576:.1f} MB' if total else f'{mb:.1f} MB')

        def fn():
            root = hotpatch.root_dir()
            os.makedirs(root, exist_ok=True)
            tmp = os.path.join(root, 'download.zip')
            try:
                updates.download_patch(info, tmp, f'Shadowverse-Toolbox/{VERSION}', prog)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            self._progress(1, 1, '下载完成，正在安装…')
            return self._finish_patch(tmp, ver)

        return self._start_task('update', '更新工具', fn)

    def _finish_patch(self, tmp, ver, local=False):
        """装更新包并重启（在线下载的和本地拖进来的共用，在任务线程里调用；tmp 装完删掉）。"""
        try:
            hotpatch.install(tmp, need_sign=local)
        except hotpatch.NeedFullUpdate as ex:
            with self.lock:
                self._patch_need_full = ver
            more = ('请到 GitHub 下载新版 APK 安装' if self.is_phone()
                    else '请下载完整安装包（exe）' if local else '请再点一次「更新」下载完整安装包')
            raise RuntimeError(f'{ex}，这次没法只更新代码。{more}')
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        self.log(f'已{"从本地文件" if local else ""}安装 v{ver} 的更新包（{"作者签名" if local else "校验"}通过），正在重新打开工具…', 'ok')
        threading.Thread(target=self._restart_for_patch, daemon=True).start()
        return f'已更新到 v{ver}，正在重新打开…', {'restart': True, 'version': ver}

    def install_patch_file(self, data, name=''):
        """从本地文件安装更新包（把 zip 拖进工具窗口 / 点「从文件安装更新包」）。
        2026-12-08 更新包可以直接从文件夹拖进工具窗口，拖进来就加载。
        先检查（是不是作者签过名的更新包、有没有损坏、版本是不是比现在的新、外壳的运行环境够不够），
        不行就直接报中文原因；行就和在线更新一样走 _finish_patch（hotpatch.install + 重启）。"""
        root = hotpatch.root_dir()
        if not root:
            raise ApiError('从源码运行时不能安装更新包（只有 exe 和手机 App 支持）')
        if not data:
            raise ApiError('没有收到文件内容')
        import tempfile
        shown = f'「{name}」' if name else '这个文件'
        os.makedirs(root, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='local-', suffix='.zip', dir=root)
        with os.fdopen(fd, 'wb') as fp:
            fp.write(data)
        started = False
        try:
            try:
                man = hotpatch.inspect(tmp, need_sign=True)
            except Exception as ex:
                raise ApiError(f'{shown}不是能用的更新包：{ex}')
            ver = str(man['version'])
            pv, cv = hotpatch.parse_version(ver), hotpatch.parse_version(VERSION)
            if pv < cv:
                raise ApiError(f'{shown}是 v{ver} 的更新包，比现在用的 v{VERSION} 旧，不能装回去'
                               f'（想退回旧版本请下载那个版本的完整安装包）')
            # 同版本号：包里的构建号比现在跑的新就能装（同版本号重发、覆盖发布时用；2026-12-09）
            new_key = hotpatch.ver_key(ver, man.get('build'))
            if pv == cv and new_key <= hotpatch.running_key():
                raise ApiError(f'现在用的就是 v{VERSION}（这一版或更新的一次打包），不用再装这个更新包')
            pending = hotpatch.installed_version()
            if pending and pending != VERSION and hotpatch.parse_version(pending) >= pv \
                    and hotpatch.ver_key(pending, hotpatch.installed_build()) >= new_key:
                raise ApiError(f'已经装好了 v{pending} 的更新包（重新打开工具后生效），{shown}是 v{ver}，不用再装')
            if man['runtime'] > hotpatch.shell_runtime():
                more = '请到 GitHub 下载新版 APK 安装' if self.is_phone() else '请下载完整安装包（exe）'
                raise ApiError(f'v{ver} 的更新包需要新的运行环境（r{man["runtime"]}，现在的程序是 r{hotpatch.shell_runtime()}），'
                               f'没法只更新代码。{more}')
            self.log(f'从本地文件安装更新包 v{ver}（{name or "未命名"}，{len(data) / 1048576:.1f} MB，当前 v{VERSION}）', 'info')
            st = self._start_task('update', '更新工具', lambda: self._finish_patch(tmp, ver, local=True))
            started = True
            return st
        finally:
            if not started:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def restart_replaced(self):
        """exe 在工具开着时被换成了新版（2026-12-09：替换时弹「工具文件已经换成了新版本…」）：界面顶部的
        「重新打开」按钮调这里，按自动更新的方式打开同一路径下的新版 exe 再退出。用到的函数和模块启动时都已经载入，
        旧窗口里不会再去 exe 文件里读模块（读出来是错位的数据）。"""
        if not exe_replaced():
            raise ApiError('工具文件没有变，不用重新打开')
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，等它结束再重新打开', 409)
        threading.Thread(target=self._restart, args=(sys.executable,), daemon=True).start()
        return {'ok': True}

    def _restart_for_patch(self):
        """装好更新包后重启：电脑版重新打开同一个 exe（启动时加载更新包），手机版由 svapp 换成重启 App。"""
        if getattr(sys, 'frozen', False):
            self._restart(sys.executable)
        else:
            self.log('从源码运行：请手动重新启动工具让更新生效', 'warn')

    def _restart(self, exe):
        """关掉本进程的 HTTP 服务（让出端口），启动新版 exe，然后退出。界面窗口会自己连上新版并刷新。"""
        time.sleep(1.5)                         # 让界面先收到“正在重新打开”的结果
        try:
            if self.httpd:
                self.httpd.shutdown()
                self.httpd.server_close()
        except Exception:
            errlog.note()
        if isinstance(getattr(self, 'win_proc', None), webwin.Window):
            self.win_proc.close()                # 窗口进程用的是旧程序的文件，新版会自己开新的
        try:
            launch_exe(exe, restart_args(self.port), os.path.join(self.data_dir, 'restart.log'))
        except Exception as ex:
            print(f'启动新版本失败：{ex}', flush=True)
            try:
                os.startfile(exe)
            except OSError:
                pass
        self.quit_event.set()

    def open_path(self, what, code=None):
        if what == 'deck':                      # 战绩页的「看卡组」：只打开官方卡组网站
            if os.name != 'nt' or not re.fullmatch(r'\d+\.\d+(\.[0-9A-Za-z_-]{4,5})+', str(code or '')):
                raise ApiError('这副卡组打不开')
            os.startfile(cardtracker.PORTAL + code)
            return {'ok': True}
        if what == 'release':
            # 只打开本仓库的页面（地址来自版本检查结果）
            info = self.app_update or {}
            url = info.get('url') or updates.RELEASES_URL
            if not str(url).startswith(updates.REPO_URL):
                url = updates.RELEASES_URL
            os.startfile(url)
            return {'ok': True}
        if what == 'modexport':
            os.makedirs(self._mod_export_dir(), exist_ok=True)
        path = {'game': self.cfg.get('game_dir'), 'data': self.data_dir, 'modexport': self._mod_export_dir()}.get(what)
        if not path or not os.path.isdir(path):
            raise ApiError('目录不存在')
        os.startfile(path)
        return {'ok': True}
