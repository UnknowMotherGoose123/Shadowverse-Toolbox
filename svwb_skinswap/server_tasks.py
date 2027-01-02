"""Backend（界面后台）的一部分：后台任务：一键替换、增量替换、按组替换、全部还原、游戏开着时等关闭后自动执行。

2026-12-21 从 server.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 server_base 取；
手机外壳会改写的 game_running / detect_game_dirs 从 server_hooks 取（每次调用都去 server 上找，改写照样生效）。"""
from . import errlog
from .server_base import (_procs_under, ApiError, ApplyCancelled, classic, custom_cards_sig, exe_replaced,
    EXE_REPLACED_MSG, FOIL_SCENE_LABELS, gamefs, hotpatch, is_game_proc_name, json, MASTER_NAME, memuse, NeedFull, os,
    reason_kind, same_dir, SLEEVE_PARTS, stagemod, subprocess, swap_list, sys, thirdmod, threading, time, traceback,
    upgrade_info, VERSION, xstyle)
from .server_hooks import (game_running)


class TasksMixin:
    # ------------------------------------------------------------ tasks
    def _require_game(self):
        if not self.sw:
            raise ApiError('请先选择影之诗的安装目录')

    def _game_files_locked(self):
        """游戏进程如果只是没退干净、文件其实没被占用，就不该拦着不让替换。"""
        per = getattr(self.sw, 'persist', None) if self.sw else None
        if not per:
            return True
        paths = [os.path.join(per, 'meta')]
        dat_dir = os.path.join(per, 'dat')
        try:
            for sub in sorted(os.listdir(dat_dir)):
                sp = os.path.join(dat_dir, sub)
                if os.path.isfile(sp):
                    paths.append(sp)
                elif os.path.isdir(sp):
                    for fn in sorted(os.listdir(sp)):
                        fp = os.path.join(sp, fn)
                        if os.path.isfile(fp):
                            paths.append(fp)
                            break
                if len(paths) >= 4:
                    break
        except OSError:
            pass
        for q in paths:
            try:
                with open(q, 'r+b'):
                    pass
            except FileNotFoundError:
                continue
            except OSError:
                return True
        return False

    def _game_busy(self):
        """替换前实时复查游戏进程；刚关掉时缓存里可能还留着名字，所以这里要现场再查一次。"""
        if self.demo:
            return None
        try:
            name = game_running()
        except Exception:
            name = None
        if name:
            with self.lock:
                self.running = name        # 没在运行时不改：改了后台监视（_watch_game）就看不出「刚退出」，退出后的收尾全漏掉
        return name

    def _require_idle(self):
        if exe_replaced():
            raise ApiError(EXE_REPLACED_MSG, 409)      # 早点拦：后面的步骤可能已经改了设置，才发现任务开始不了
        busy = self._game_busy()
        if busy:
            raise ApiError(f'游戏正在运行（{busy}），请先完全退出游戏再操作', 409,
                           {'code': 'game_running', 'running': busy})
        if self.task:
            raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
        if self.sw and not self.demo:
            self.sw.hold_meta = False          # 游戏刚退出、后台监视还没轮到：不能再用游戏开着时留的旧索引

    def _interrupted_view(self):
        """上次替换没有正常完成（中途关掉工具、电脑断电、出错）：状态记录里还留着「未收尾」标记，
        游戏里也确实有替换过的东西（全部还原过就不提示）。界面顶部给「重新替换」「全部还原」（2026-12-21）。"""
        if self.demo or self.sw is None or self.task:
            return None
        st = self.sw.state or {}
        if not st.get('inc_dirty'):
            return None
        if not (st.get('files') or st.get('hotfix') or st.get('hotfix_old') or st.get('applied') or st.get('classic')):
            return None
        return {'since': st.get('inc_started') or st.get('time') or 0}

    def _task_view(self):
        """给界面的任务状态：替换还没开始写游戏文件时带 cancellable（界面显示「取消替换」，2026-12-21）。"""
        if not self.task:
            return None
        t = dict(self.task)
        if t.get('kind') == 'apply' and self.sw is not None and not self.demo and not t.get('cancelling'):
            try:
                t['cancellable'] = bool(self.sw.cancellable())
            except Exception:
                t['cancellable'] = False
        return t

    def cancel_apply(self):
        """界面点了「取消替换」：还没开始写游戏文件才能取消，生成会在几秒内停下，游戏里什么都不改。"""
        with self.lock:
            t = self.task
            if not t or t.get('kind') != 'apply':
                raise ApiError('现在没有在替换', 409)
            if t.get('cancelling'):
                return self.state()
            if self.sw is None or self.demo or not self.sw.request_cancel():
                raise ApiError('已经开始写游戏文件，不能取消了；等它做完后可以点「全部还原」', 409)
            t.update(cancelling=True, text='正在取消…')
        self.log('收到取消替换：生成会尽快停下，游戏文件不会被改动', 'info')
        return self.state()

    def _start_task(self, kind, label, fn, user=False):
        if exe_replaced():
            raise ApiError(EXE_REPLACED_MSG, 409)
        dropped = None
        with self.lock:
            if self.task:
                raise ApiError('正在执行：' + self.task['label'] + '，请稍候', 409)
            if self.sw and not self.demo and (kind == 'restore' or (user and kind in ('apply', 'revert'))):
                from . import remote
                remote.retry_originals(self.sw)
            self.task = {'kind': kind, 'label': label, 'done': 0, 'total': 0, 'text': '准备中…',
                         'started': time.time()}
            if user and kind in ('apply', 'revert'):
                # 2026-12-11 复核：用户自己点了一键替换/全部还原/只替换选中的，之前记下的「游戏关闭后自动…」就作废，
                # 不然手动替换完，待办里的还原照样跑，刚换上的又被撤掉（反过来也一样）
                self.user_task_seq += 1
                dropped, self.pending = self.pending, None
        if dropped:
            self.log(f'已经手动开始{label}，之前记下的「游戏关闭后自动{dropped["label"]}」取消了', 'info')

        def run():
            ok, summary, extra, recheck = True, '', {}, False
            try:
                summary, extra = fn()
                if kind in ('apply', 'revert'):
                    self._set_health(False, '替换已是最新' if kind == 'apply' else '已还原')
                    recheck = kind == 'apply' and bool(extra.pop('partial', False) or extra.get('failedN'))
            except ApplyCancelled as ex:
                # 用户取消（2026-12-21）：游戏文件和状态都和开始前一样，不算失败
                ok, summary, extra = True, str(ex), {'cancelled': True}
                self.log(summary, 'info')
            except BaseException as ex:
                ok, summary = False, memuse.TOO_MUCH if isinstance(ex, MemoryError) else str(ex)
                if isinstance(ex, PermissionError):
                    name = os.path.basename(str(ex.filename or '')).removesuffix('.svwbtmp')
                    summary = (f'游戏文件 {name} ' if name else '有文件') + ('正被别的程序占用，或者是只读的。请完全退出游戏，关掉可能占用它的程序'
                                                                  '（杀毒软件、网盘同步、别的 Mod 工具）后再试一次')
                if exe_replaced():
                    summary = EXE_REPLACED_MSG
                # 报错处理本身也不能崩：不然任务一直不结束，界面永远卡在「正在执行」
                try:
                    self.log(f'{label}失败：{summary}', 'error')
                    self.log(traceback.format_exc(), 'debug')
                except BaseException:
                    pass  # 写日志本身失败
            try:
                if kind in ('apply', 'revert') and self.sw and not self.demo:
                    # 替换期间界面可能改了设置（比如风格语音这类布尔值，core 结束时按 is 判断恢复会误判）：
                    # 结束后以配置为准再同步一次，界面状态和「这次要改几项」才准（复核修正）
                    with self.lock:
                        self._sync_sw(self.sw, force=True)
                    if recheck:                              # 只换了一部分，或有没换成的：别的项可能还要重新替换
                        self._set_health(*self._needs_update(self._engine_swaps()))
                    if kind == 'revert' and ok:
                        with self.lock:
                            self.upgrade_notice = None       # 全部还原后旧的「工具升级后要重做」已经不成立
            except BaseException as ex:
                try:
                    self.log(f'替换结束后同步设置失败：{ex!r}', 'debug')
                except BaseException:
                    pass  # 写日志本身失败
            try:
                if kind in ('apply', 'revert'):
                    self.refresh_meta()
            except BaseException as ex:
                try:
                    self.log(f'刷新状态失败：{ex!r}', 'debug')
                except BaseException:
                    pass  # 写日志本身失败
            with self.lock:
                self.task = None
                self.result_seq += 1
                self.result = {'seq': self.result_seq, 'kind': kind, 'ok': ok, 'summary': summary,
                               'time': time.time(), **(extra or {})}
            if getattr(self, '_fps_after_task', False):
                self._fps_after_task = False
                try:
                    self.keep_fps()
                except BaseException as ex:
                    try:
                        self.log(f'换代码后重新开启 120 帧失败：{ex!r}', 'debug')
                    except BaseException:
                        pass  # 写日志本身失败

        threading.Thread(target=run, daemon=True).start()
        return self.state()

    def _progress(self, k, n, text):
        with self.lock:
            if self.task:
                self.task.update(done=k, total=n, text=text)
                est = self.task.get('est')
                if est:
                    # 预计剩余：按以前同类替换的耗时估（state.timing），不按进度条外推（生成大文件时进度会停很久）
                    t0 = self.task.get('est_at') or self.task.get('started', time.time())
                    self.task['eta'] = max(0, round(est - (time.time() - t0)))

    # ------------------------------------------------------------ 增量替换（2026-12-14）
    GROUP_NAMES = {'cards': '卡面类设置（异画、风格、互换、普卡闪卡、联动风格）', 'avatar': '乐园小人'}

    def _inc_labels(self, groups):
        """组键 → 给人看的名字（和「只替换选中的」列表里一样）。"""
        groups = sorted(groups or [])
        if not groups:
            return []
        try:
            lab = {g['key']: ('取消 ' if g['status'] == 'remove' else '') + g['label']
                   for g in self.apply_groups()['groups']}
        except Exception:
            lab = {}
        out = []
        for g in groups:
            if g in lab:
                out.append(lab[g])
                continue
            kind, _, k = g.partition(':')
            out.append(self.GROUP_NAMES.get(g) or {
                'skin': f'主战者 {self._name(k)}', 'home': f'主页插画 {k}', 'sleeve': f'卡背 {k}',
                'customcard': f'自定义卡面 {k}', 'stage': f'战场背景 {k} 号场地',
                'stageswap': f'场景互换 {k} 号场地'}.get(kind, g))
        return out

    def _on_inc_plan(self, only, why):
        """替换算出这次要改哪几项后（apply_auto 回调）：进度里显示这几项和预计用时。"""
        try:
            est = self.sw.estimate_seconds(set(only) if only is not None else None)
            items = self._inc_labels(only) if only else []
        except Exception:
            est, items = None, []
        with self.lock:
            if self.task:
                self.task.update(mode='inc' if only is not None else 'full', items=items, est=est, why=why or '',
                                 n=len(only) if only is not None else None, est_at=time.time())

    def _inc_plan_key(self):
        sw = self.sw
        if not sw or self.demo:
            return None
        try:
            st = sw.state or {}
            # 界面偏好（ui）、缩略图标记这些和替换无关、又改得勤的不算进去，免得拖个窗口就在后台重算一遍
            cfg = {k: v for k, v in self.cfg.items() if k not in ('ui', 'thumb_flags', 'pending_mark')}
            # 2026-12-14 复核：Mod 目录、各数据包、资源索引、工具代码（_apply_fp 里都有）变了，「这次要改几项」也要重算
            return (id(sw), self._apply_fp(self._engine_swaps(), cfg), st.get('time'), bool(st.get('inc_dirty')),
                    self.skins_ver, bool(getattr(sw, 'hold_meta', False)))
        except Exception:
            return None

    def _inc_plan_info(self):
        """state() 用：「一键替换」这次要改几项。state() 调用很频繁，不在这里算：设置或游戏状态变了就在后台重算，
        算好之前返回 None（按钮上不显示项数）。"""
        key = self._inc_plan_key()
        if key is None:
            return None
        if getattr(self.sw, 'hold_meta', False):
            return None             # 游戏开着：不碰资源索引（见 core._rows），不算
        cur = self._inc_plan
        if cur and cur[0] == key:
            return cur[1]
        if not self._inc_plan_busy and not self.task:
            self._inc_plan_busy = True
            threading.Thread(target=self._calc_inc_plan, args=(key,), daemon=True).start()
        return None

    def _calc_inc_plan(self, key):
        info = None
        sw = self.sw
        try:
            if not sw or getattr(sw, 'hold_meta', False) or not sw._io_lock.acquire(blocking=False):
                return                              # 正在替换/预计算、游戏开着：等之后下一次 state() 再算
            try:
                swaps = self._engine_swaps()
                self._sync_classic(sw)
                only, why = sw.plan_incremental(swaps, check_files=False)
                info = {'mode': 'inc' if only is not None else 'full', 'n': len(only) if only is not None else None,
                        'items': self._inc_labels(only) if only else [], 'why': why,
                        'est': sw.estimate_seconds(only), 'estFull': sw.estimate_seconds(None)}
            finally:
                sw._io_lock.release()
        except Exception as ex:
            info = {'mode': 'full', 'n': None, 'items': [], 'why': f'算不出哪些项有变化（{ex}）', 'est': None,
                    'estFull': None}
        finally:
            with self.lock:
                self._inc_plan_busy = False
                if info is not None and sw is self.sw:
                    self._inc_plan = (key, info)

    @staticmethod
    def _upgrade_text(items, est):
        fix = '；'.join(x['fix'] or x['text'] for x in items)
        aff = '、'.join(dict.fromkeys(x['affects'] for x in items if x['affects']))
        risk = '；'.join(x['risk'] for x in items if x['risk'])
        out = f'这次更新修了：{fix}'
        if aff:
            out += f'。影响你的设置：{aff}'
        if risk:
            out += f'。不重做的话：{risk}'
        out += f'。大约要 {max(1, round(est / 60))} 分钟' if est and est >= 90 else (f'。大约要 {round(est)} 秒' if est else '')
        return out

    def ack_upgrade_notice(self):
        with self.lock:
            self.upgrade_notice = None
        return self.state()

    def _quick_skip_ok(self, fp):
        """一键替换能不能直接说「没有需要改的」：输入指纹和上次一样、上次写的文件和游戏代码都原样在，
        而且上次替换正常收尾了、没有每次都要重做的组（没下载/失败跳过的）。2026-12-14 复核：原来不看收尾标记，
        增量替换写到一半出错（已经还原了一部分）后，下次可能直接说没有要改的。"""
        st = self.sw.state or {}
        if not fp or fp != st.get('fp') or st.get('inc_dirty') or st.get('failed'):
            return False
        if (st.get('inc') or {}).get('skip') and self.sw.retry_groups():
            return False
        return self.sw.quick_intact()

    def _apply_fp(self, swaps, cfg=None):
        """整体替换的「输入指纹」：配置、方案、游戏资源索引、各数据包、工具代码版本。都一样，替换结果就一样。"""
        import hashlib
        h = hashlib.sha1()

        def add(x):
            h.update(json.dumps(x, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8'))
            h.update(b'\0')

        def stat(p):
            try:
                st = os.stat(p)
                return [p, st.st_size, st.st_mtime_ns]
            except OSError:
                return [p, None]
        add(self.cfg if cfg is None else cfg)
        add([list(x) if isinstance(x, (list, tuple)) else x for x in swaps])
        add([VERSION, list(hotpatch.running_key()) if hasattr(hotpatch, 'running_key') else None])
        # 工具代码的内容指纹（打包版带 SRC_HASH、更新包按内容算）：和增量替换的环境指纹用同一个，
        # 不然同版本号、同构建号但代码不同的 exe/更新包，一键替换会走快速跳过说「没有需要改的」（复核修正）
        try:
            from .core import _code_fp
            add(_code_fp())
        except Exception:
            add('code?')
        add(gamefs.FS.stat_key(self.sw.meta))
        add([stat(p) for p in self._classic_paths()])
        add(stat(os.path.join(self.data_dir, 'xstyles.zip')))
        try:
            z = classic._classic_idle_zip()
            add(stat(getattr(z, 'filename', None) or '') if z else None)
        except Exception:
            add('idle?')
        for d in ('classic', 'sleeve1', 'mods', 'stages', 'custom_cards'):
            root = os.path.join(self.data_dir, d)
            for dp, _dn, fns in sorted(os.walk(root)):
                for fn in sorted(fns):
                    add(stat(os.path.join(dp, fn)))
        if getattr(sys, 'frozen', False) is False:
            # 直接跑源码时（开发）：代码改了版本号不变，按源码内容算
            here = os.path.dirname(os.path.abspath(__file__))
            for fn in sorted(os.listdir(here)):
                if fn.endswith('.py'):
                    add(stat(os.path.join(here, fn)))
        return h.hexdigest()

    def _do_apply(self, swaps, only=None, full=False):
        if self.demo:
            return self._demo_apply(swaps)
        why = self._broken_packs() or self._records_elsewhere()
        if why:
            raise RuntimeError(why)
        if self.sw.heal_master() == 'lost':
            if not any(r.get('name') == MASTER_NAME for r in (self.sw.state.get('files') or {}).values()):
                raise RuntimeError('游戏主数据是本工具以前改过的，但替换记录丢了，也没取到官方原版。现在替换会把它当成原版，这次没有替换。'
                                   '请连上网络后再试')
            self.log('主数据的原版备份是工具以前改过的，也没取到官方原版：皮肤原名可能显示成替换后的名字', 'warn')
        if self._fix_phone_stale_code(self.sw, force=True) and only is not None:
            # 先于「没变就跳过」：旧代码换掉后游戏代码变了，快速检查自然不通过。
            # 只替换选中的几项时，别的项打在旧代码上的补丁也没了：改走一键替换，整套代码补丁一起重打
            self.log('游戏代码换成了新安装包自带的，这次按「一键替换」把所有代码补丁一起重打', 'info')
            only = None
        fp = None
        if only is None:
            # 2026-12-11 提速：方案、配置、游戏资源、工具版本都没变，上次写的文件和游戏代码也都原样在 → 不用重做
            # （「全部重新替换」不走这条：用户就是要整套重做）
            try:
                fp = self._apply_fp(swaps)
                if not full and self._quick_skip_ok(fp):
                    self._progress(1, 1, '完成')
                    summary = '游戏里已经是这个替换方案（设置、游戏资源、工具版本都没变），这次没有需要改的'
                    if (self.sw.state.get('inc') or {}).get('waiting'):
                        summary += '；还有游戏资源未下载，补齐后再点一次即可'
                    xm = self._xstyle_missing_extra(summary)
                    summary += self._xstyle_missing_note()
                    self.log(summary, 'ok')
                    return summary, {**{k: 0 for k in ('changed', 'labels', 'skipped', 'failed', 'too_big', 'no_target')}, **xm}
            except Exception as ex:
                self.log(f'快速检查失败，照常替换：{ex}', 'debug')
                fp = None
        t0 = time.time()
        info = {'mode': 'pick', 'groups': list(only or []), 'why': ''}
        if only is None:
            changed, report, info = self.sw.apply_auto(swaps, progress=self._progress, full=full,
                                                       on_plan=self._on_inc_plan)
        else:
            try:
                changed, report = self.sw.apply(swaps, progress=self._progress, only=only)
            except NeedFull as ex:
                raise RuntimeError(f'{ex}。请把相关的项一起勾上，或者直接点「一键替换」')
        secs = time.time() - t0
        if info['mode'] == 'inc':
            labs = self._inc_labels(info['groups'])
            if labs:
                self.log(f'一键替换：只重做了有变化的 {len(labs)} 项（用时 {secs:.0f} 秒）：'
                         + '；'.join(labs[:12]) + ('…' if len(labs) > 12 else ''), 'info')
            else:
                self.log(f'已处理主数据和游戏代码，无需重做独立资源（用时 {secs:.1f} 秒）', 'info')
        elif info['mode'] == 'full':
            self.log(f'整套重新替换（用时 {secs:.0f} 秒）：{info.get("why") or "全部重做"}', 'info')
        with self.lock:
            self._inc_plan = None                        # 替换完了，「这次要改几项」重新算
        if self.upgrade_notice:
            try:
                if not [r for r in self.sw.update_reasons(swaps) if reason_kind(r) == 'upgrade']:
                    with self.lock:
                        self.upgrade_notice = None
            except Exception:
                errlog.note()
        if fp:
            try:
                if self._apply_fp(swaps) == fp:          # 替换期间设置没被改过才记
                    self.sw.state['fp'] = fp
                    self.sw.state['code_stat'] = {p: list(gamefs.FS.stat_key(p) or []) for p in self.sw.code_files()}
                    self.sw._save_state()
            except Exception as ex:
                self.log(f'记录替换指纹失败：{ex}', 'debug')
        for line in report:
            self.log(line.strip(), 'info')
        self._note_dir()
        st = getattr(self.sw, 'last_stats', {}) or {}
        summary = f'替换完成：{changed} 个资源 · {st.get("labels", 0)} 条字幕'
        if info['mode'] == 'inc':
            if info['groups']:
                summary += f' · 只重做了有变化的 {len(info["groups"])} 项'
            elif not changed:
                summary = '替换完成：已处理主数据和游戏代码，无需重做独立资源'
        if st.get('evolve') or st.get('native'):
            summary += ' · 豪华进化演出已启用'
        if st.get('too_big'):
            summary += f' · {st["too_big"]} 个因体积放不下跳过'
        if st.get('no_target'):
            summary += f' · {st["no_target"]} 个原皮肤没有对应资源'
        if st.get('skipped'):
            summary += f' · {st["skipped"]} 个未下载已跳过'
        if st.get('failed'):
            summary += f' · {st["failed"]} 个失败'
        xm = self._xstyle_missing_extra(summary)
        summary += self._xstyle_missing_note()
        bad = getattr(self.sw, '_failed', None) or {}            # 只算这次的，不算以前留下、这次没碰的
        if bad:
            summary += f' · {len(bad)} 项没换成'
        self.log(summary + ('。启动游戏即可看到效果' if not xm else ''), 'warn' if bad else 'ok')
        return summary, {'partial': only is not None, 'failedN': len(bad), 'failedWhy': list(dict.fromkeys(bad.values()))[:3], **{k: st.get(k, 0) for k in ('changed', 'labels', 'skipped', 'failed', 'too_big', 'no_target')}, **xm}

    def _xstyle_missing_note(self):
        """替换结果的一句话总结里带上缺数据包的联动风格（2026-12-11）：以前这些卡悄悄保持原版，总结照样报「替换完成」。
        详细的卡名和做法在替换报告（core 里写的那行）里。
        复核 2026-12-11：下载过但数据包旧、里面没有这些风格的，不能说成「缺数据包」，和界面、替换报告的两种说法对齐。"""
        n = len(self._xstyle_missing())
        if not n:
            return ''
        if xstyle.available():
            return f' · {n} 张联动风格卡在现有数据包里没有、保持原版（到「卡牌风格」页重新下载）'
        return f' · {n} 张联动风格卡缺数据包、保持原版（到「卡牌风格」页下载）'

    def _xstyle_missing_extra(self, base):
        """替换结果里给界面的标记（复核 2026-12-11）：有联动风格卡没换上时，界面不再弹绿色的「替换完成」一闪而过，
        改成警告提示、先说没换上的卡。xstyleMissing 张数，xstyleHave 有没有数据包（决定说「重新下载」还是「下载」），
        baseSummary 不带缺包那句的总结（界面把它放在后面）。没有缺的给空字典，结果和以前一样。"""
        n = len(self._xstyle_missing())
        return {'xstyleMissing': n, 'xstyleHave': xstyle.available(), 'baseSummary': base} if n else {}

    def _do_revert(self, clear_plan=False):
        if self.demo:
            n = len(self.demo_applied)
            for k in range(20):
                self._progress(k, 20, '还原中…')
                time.sleep(0.03)
            self.demo_applied = []
            summary = f'已全部还原（演示模式，{n} 组方案）'
        else:
            reverted, skipped = self.sw.revert_all()
            # 全部还原后游戏照样加载 files/Hotfix 里的代码：是更新安装包前留下、被旧版工具抬过版本号的旧代码的话仍会闪退，一起换掉
            self._fix_phone_stale_code(self.sw, force=True)
            self._note_dir()
            left = getattr(self.sw, 'last_unreverted', 0)
            summary = (f'还原了 {reverted} 个条目，还有 {left} 个没能还原' if left else f'已全部还原：{reverted} 个条目') \
                + (f'（{skipped} 个已被游戏更新，无需还原）' if skipped else '')
            busy = min(left, getattr(self.sw, 'last_busy', 0))
            if busy:
                summary += (f'：{busy} 个正被别的程序占用。请完全退出游戏，关掉可能占用它们的程序（杀毒软件、网盘同步、别的 Mod 工具），'
                            '再点一次「全部还原」')
            lost = min(left - busy, getattr(self.sw, 'last_code_lost', 0))
            if lost:
                summary += (f'：{lost} 份游戏代码里的补丁缺了当时的记录，撤不掉，请用游戏启动器'
                            f'{"（或 Steam、Epic）" if self.sw.is_intl() else ""}的修复功能换回原版')
            if left > busy + lost:
                summary += f'：{left - busy - lost} 个的原版备份丢了或不完整，也没能从官方取回。请连上网络后再点一次「全部还原」'
        if clear_plan:
            try:
                self._clear_plan()
            except OSError as ex:
                raise RuntimeError(f'游戏已经还原好了，但方案没能清掉：工具的配置文件写不进去（{ex}）') from ex
        unreverted = 0 if self.demo else getattr(self.sw, 'last_unreverted', 0)
        self.log(summary, 'warn' if unreverted else 'ok')
        return summary, ({'unreverted': unreverted} if unreverted else {})

    # ------------------------------------------------------------ 按组替换
    def _group_label(self, kind, a, b, parts=None):
        if kind == 'home':
            return f'主页插画 {self._home_name(a)} ← {self._home_name(b)}'
        if kind == 'sleeve':
            return f'卡背 {self._sleeve_name(a)} ← {self._sleeve_name(b)}'
        if kind == 'classic':
            return f'{self._name(a)} ← 一代 {self._classic_name(b)}'
        if kind == 'mod' or str(b).startswith(thirdmod.MOD_PREFIX):
            note = '' if parts is None else f'（只换 {len(parts)} 部分）'
            return f'{self._name(a)} ← 第三方 Mod：{self._mod_name(b)}{note}'
        note = '' if parts is None else f'（只换 {len(parts)} 部分）'
        return f'{self._name(a)} ← {self._name(b)}{note}'

    def apply_groups(self):
        """替换方案按组列出（一组 = 一个目标皮肤 / 一张主页插画 / 卡面类设置），带状态：
        done 已生效、new 待应用、changed 有改动、remove 待取消（方案里删了、游戏里还是替换后的）。"""
        if not self.sw or self.demo:
            return {'groups': []}
        from .core import SkinSwapper as _S
        want, have = {}, {}
        kind_of = lambda b, parts: (
            'home' if parts == ('home',) else
            'sleeve' if parts == SLEEVE_PARTS else
            'mod' if str(b).startswith(thirdmod.MOD_PREFIX) else 'skin'
        )  # noqa: E731
        for a, b, parts in self._engine_swaps():
            want[_S.group_of(a, parts)] = (kind_of(b, parts), a, b, parts)
        for a, b, parts in swap_list(self._applied_all()):
            have[_S.group_of(a, parts)] = (kind_of(b, parts), a, b, parts)
        for a, c in self._classic_plan():
            want.setdefault(f'skin:{a}', ('classic', a, c, None))
        for a, c in self._classic_applied():
            have.setdefault(f'skin:{a}', ('classic', a, c, None))
        out = []
        for key in list(want) + [k for k in have if k not in want]:
            w, h = want.get(key), have.get(key)
            st = 'done' if w and h == w else 'new' if w and not h else 'changed' if w else 'remove'
            kind, a, b, parts = w or h
            if st == 'done' and kind == 'sleeve' and self._sleeve_fx_want().get(a) != self.sw.applied_sleeve_fx().get(a):
                st = 'changed'                     # 只调了特效亮度
            out.append({'key': key, 'kind': kind, 'status': st, 'label': self._group_label(kind, a, b, parts),
                        'was': self._group_label(h[0], h[1], h[2], h[3]) if h and st == 'changed' else ''})
        # 卡面类设置（异画、风格、互换、普卡变闪卡）算一组
        keep_now, keep_done = (self.sw.style_voice_sig(), self.sw.applied_style_voice()) if self.sw else ([], [])
        cw = (sorted(self._card_art_eff()), self._card_style(), sorted(self._card_quiet_eff()), self._card_faces_eff(),
              keep_now, self._foil_scenes_eff(), self._card_setfx_eff(), self._style_rename())
        ch = (sorted(self._card_art_applied()), self._card_style_applied(), sorted(self._card_quiet_applied()),
              self._card_faces_applied(), keep_done, self._foil_scenes_applied(), self._card_setfx_applied(), self._style_rename_applied())
        n_w = len(cw[0]) + len(cw[1]) + len(cw[3]) + len(cw[5]) + len(cw[6])
        n_h = len(ch[0]) + len(ch[1]) + len(ch[3]) + len(ch[5]) + len(ch[6])
        if n_w or n_h:
            def desc(x):
                parts = [f'异画 {len(x[0])} 张'] if x[0] else []
                parts += [f'风格 {len(x[1])} 张'] if x[1] else []
                parts += [f'卡面互换 {len(x[3])} 张'] if x[3] else []
                if x[5]:
                    parts.append('普卡闪卡（' + '/'.join(FOIL_SCENE_LABELS.get(s, s) for s in x[5]) + '）')
                parts += [f'兑换券入场特效 {len(x[6])} 张'] if x[6] else []
                return '卡面：' + ('、'.join(parts) or '全部取消')
            st = 'done' if cw == ch else 'new' if not n_h else 'changed' if n_w else 'remove'
            out.append({'key': 'cards', 'kind': 'cards', 'status': st, 'label': desc(cw),
                        'was': desc(ch) if st == 'changed' else ''})
        cc_w = self._custom_cards()
        cc_h = self._custom_cards_applied()
        for cid_s in sorted(set(cc_w) | set(cc_h), key=lambda x: int(x) if x.isdigit() else 0):
            w_item, h_item = cc_w.get(cid_s), cc_h.get(cid_s)
            w_sig = custom_cards_sig({cid_s: w_item}) if w_item else []
            h_sig = custom_cards_sig({cid_s: h_item}) if h_item else []
            st = 'done' if w_item and w_sig == h_sig else 'new' if w_item and not h_item else 'changed' if w_item else 'remove'
            out.append({
                'key': f'customcard:{cid_s}',
                'kind': 'customcard',
                'status': st,
                'label': f'{"一代卡面" if (w_item or h_item)["normal"].get("src") else "自定义卡面"}：{self._card_name(cid_s)}',
                'was': '',
            })
        st_w, st_h = self._stages(), self._stages_applied()
        for k in sorted(set(st_w) | set(st_h), key=lambda x: int(x) if x.isdigit() else 0):
            wi, hi = st_w.get(k), st_h.get(k)
            ws = stagemod.stages_sig({k: wi}) if wi else []
            hs = stagemod.stages_sig({k: hi}) if hi else []
            st = 'done' if wi and ws == hs else 'new' if wi and not hi else 'changed' if wi else 'remove'
            out.append({'key': f'stage:{k}', 'kind': 'stage', 'status': st,
                        'label': f'战场背景：{k} 号场地' + ('' if wi else '（恢复原样）'), 'was': ''})
        ss_w, ss_h = self._stage_swaps_want(), self._stage_swaps_applied()
        for k in sorted(set(ss_w) | set(ss_h), key=int):
            wi, hi = ss_w.get(k), ss_h.get(k)
            st = 'done' if wi and wi == hi else 'new' if wi and not hi else 'changed' if wi else 'remove'
            out.append({'key': f'stageswap:{k}', 'kind': 'stageswap', 'status': st,
                        'label': f'场景互换：{k} 号场地' + (f' → {self._scene_label(wi["scene"])}' if wi else '（恢复原样）'),
                        'was': f'{self._scene_label(hi["scene"])}' if st == 'changed' else ''})
        # 乐园小人（套装互换、无变身套装替换、专属动作）算一组
        av_w, av_h = self._avatar(), self._avatar_applied()
        if av_w or av_h:
            def av_desc(lst):
                n = {}
                for x in lst:
                    n[x[0]] = n.get(x[0], 0) + 1
                parts = [f'{lab} {n[k]} 个' for k, lab in (('costume', '套装'), ('costcolor', '指定配色'),
                                                          ('morph', '无变身套装替换'), ('emote', '专属动作')) if n.get(k)]
                other = sum(v for k, v in n.items() if k not in ('costume', 'costcolor', 'morph', 'emote'))
                parts += [f'外观 {other} 个'] if other else []
                return '乐园小人：' + ('、'.join(parts) or '全部取消')
            st = 'done' if av_w == av_h else 'new' if not av_h else 'changed' if av_w else 'remove'
            out.append({'key': 'avatar', 'kind': 'avatar', 'status': st, 'label': av_desc(av_w or av_h),
                        'was': av_desc(av_h) if st == 'changed' else ''})
        failed = (self.sw.state.get('failed') or {}) if self.sw and not self.demo else {}
        for g in out:
            if g['status'] == 'done' and g['key'] in failed:
                g['status'], g['why'] = 'failed', failed[g['key']]
        stale = bool(self.sw.logic_stale()) if self.sw else False
        return {'groups': out, 'stale': stale}

    def apply(self, groups=None, from_pending=False, full=False):
        """from_pending：是 _run_pending（游戏关闭后自动开始）调用的，不是用户点的。
        full：「全部重新替换」（整套重做，出问题时用）；默认「一键替换」只重做有变化的项（见 SkinSwapper.apply_auto）。"""
        if groups is not None:
            return self.apply_only(groups, from_pending)
        self._require_game()
        self._require_idle()
        why = '' if self.demo else self._broken_packs()
        if why:                               # 要在下面判断「没有方案就全部还原」之前：坏包里的一代主战者不算在方案里
            raise ApiError(why)
        why = '' if self.demo else self._records_elsewhere()
        if why:
            raise ApiError(why)
        swaps = self._engine_swaps()
        # 2026-12-14 复核：以配置为准把全部设置同步给替换引擎（上次替换期间界面改的自定义卡面、战场背景等都带上）
        self._sync_sw(self.sw)
        if not self._has_plan(swaps) and not self._extra_wanted():
            return self._start_task('revert', '还原', self._do_revert, user=not from_pending)
        art = self._card_art()
        sty = self._card_style()
        self.log('开始替换：' + '，'.join([(f'主页插画 {self._home_name(a)} → {self._home_name(b)}' if parts == ('home',) else
                                           f'卡背 {self._sleeve_name(a)} → {self._sleeve_name(b)}' if parts == SLEEVE_PARTS else
                                           f'{self._name(a)} ← 第三方 Mod：{self._mod_name(b)}' if str(b).startswith(thirdmod.MOD_PREFIX) else
                                           f'{self._name(a)} → {self._name(b)}' + ('' if parts is None else f'（只替换 {len(parts)} 部分）'))
                                          for a, b, parts in swap_list(swaps)] + ([f'卡面异画 {len(art)} 张'] if art else [])
                                         + ([f'卡牌风格 {len(sty)} 张'] if sty else [])
                                         + ([f'暗金卡框 {len(self._frame_gold())} 张'] if self._frame_gold() else [])
                                         + ([f'兑换券入场特效 {len(self._card_setfx())} 张'] if self._card_setfx() else [])
                                         + ([f'普卡闪卡（{"/".join(FOIL_SCENE_LABELS.get(s, s) for s in self._foil_scenes())}）']
                                            if self._foil_scenes() else [])
                                         + ([f'卡牌改名 {len(self._names())} 张'] if self._names() else [])
                                         + ([f'卡面互换 {len(self._card_faces_eff())} 张'] if self._card_faces_eff() else [])
                                         + ([f'自定义卡面 {len(self._custom_cards())} 张'] if self._custom_cards() else [])
                                         + ([f'战场背景 {len(self._stages())} 个场地'] if self._stages() else [])
                                         + ([f'场景互换 {len(self._stage_swaps())} 个场地'] if self._stage_swaps() else [])
                                         + [f'一代主战者 {self._classic_name(c)} → {self._name(a)}' for a, c in self._classic_plan()]), 'info')
        return self._start_task('apply', '全部重新替换' if full else '替换', lambda: self._do_apply(swaps, full=full),
                                user=not from_pending)

    def apply_only(self, groups, from_pending=False):
        """只替换选中的组，其它组在游戏里的文件原样不动。"""
        self._require_game()
        self._require_idle()
        if not isinstance(groups, list) or not groups:
            raise ApiError('先勾选要替换的项')
        valid = {g['key']: g for g in self.apply_groups()['groups']}
        only = [str(k) for k in groups if str(k) in valid]
        if not only:
            raise ApiError('选中的项已经不在方案里了，请刷新后重试')
        why = '' if self.demo else self._records_elsewhere()
        if why:
            raise ApiError(why)
        # 防漏改：和选中项共用游戏文件的项要一起重做（同一个包被几项一起改过）
        more = sorted(self.sw.expand_shared(only) - set(only)) if self.sw and not self.demo else []
        if more:
            self.log('和选中的项共用游戏文件，一起替换：' + '、'.join(self._inc_labels(more)), 'info')
            only = only + more
        swaps = self._engine_swaps()
        self._sync_sw(self.sw)
        self.log('只替换选中的：' + '，'.join(('取消 ' if valid[k]['status'] == 'remove' else '') + valid[k]['label']
                                             for k in only), 'info')
        return self._start_task('apply', '替换', lambda: self._do_apply(swaps, only), user=not from_pending)

    def revert(self, clear_plan=True, from_pending=False):
        self._require_game()
        self._require_idle()
        return self._start_task('revert', '还原', lambda: self._do_revert(clear_plan), user=not from_pending)

    def _clear_plan(self):
        """「全部还原」成功以后清空方案。2026-12-19 审查复现：以前先清方案、删图片，再去开始还原，
        还原没能开始（exe 刚换成新版）时游戏没还原，方案和自己的图片却没了。"""
        with self.lock:
            self.cfg['swaps'] = []
            self.cfg['home_swaps'] = []
            self.cfg['sleeves'] = []
            self.cfg['card_art'] = []
            self.cfg['card_style'] = {}
            self.cfg['card_style_rename'] = {}
            self.cfg['card_quiet'] = []
            self.cfg['card_style_keepvoice'] = []
            self.cfg['card_style_facevoice'] = []
            self.cfg['card_faces'] = []
            self.cfg['frame_gold_cards'] = []
            self.cfg['card_setfx'] = []
            self.cfg['card_tracker'] = False
            self.cfg['pet_show'] = 0
            if isinstance(self.cfg.get('title_screen'), dict):
                self.cfg['title_screen'] = dict(self.cfg['title_screen'], mode='off')
            else:
                self.cfg['title_screen'] = {'mode': 'off'}
            self.cfg['foil_scenes'] = []
            self.cfg['names'] = {}
            self.cfg['custom_cards'] = {}
            self.cfg['stages'] = {}
            self.cfg['stage_swaps'] = {}
            self.cfg['mods'] = []
            if self.sw:
                self.sw.card_art = []
                self.sw.frame_gold_cards = []
                self.sw.card_setfx = []
                self.sw.card_tracker = False
                self.sw.pet_show = 0
                self.sw.title_screen = dict(self.cfg['title_screen'])
                self.sw.foil_scenes = []
                self.sw.names = {}
                self.sw.card_style = {}
                self.sw.card_style_rename = {}
                self.sw.card_quiet = []
                self.sw.card_style_keepvoice = []
                self.sw.card_style_facevoice = []
                self.sw.card_faces = []
                self.sw.custom_cards = {}
                self.sw.stages = {}
                self.sw.stage_swaps = {}
            self._save_cfg()                  # 先存好再删图片：没存成的话方案还在，图片不能先没了
            self._prune_custom_card_files()
            self._prune_stage_files()

    # ------------------------------------------------------------ 游戏开着时：等关闭后自动替换/还原（2026-12-11）
    @property
    def pending(self):
        return self._pending

    @pending.setter
    def pending(self, v):
        self._pending = v
        self._sync_pending_mark(v)

    def _sync_pending_mark(self, p):
        """2026-12-11 复核：手机上工具退到后台、前台开着游戏时，系统常会把工具进程杀掉，内存里的待办就没了；
        用户回到工具看到的是重新启动的工具，没有任何提示，以为已经换好。待办本身仍然不落盘（免得下次打开突然自己替换），
        只在配置里记一个标记，下次启动时看到标记就提示一次「上次的自动替换没执行，请再点一次」。电脑版不用。"""
        if self.demo or not self.is_phone():
            return
        mark = {'kind': p['kind'], 'label': p['label'], 'since': p['since']} if p else None
        if self.cfg.get('pending_mark') == mark:
            return
        if mark:
            self.cfg['pending_mark'] = mark
        else:
            self.cfg.pop('pending_mark', None)
        try:
            self._save_cfg()
        except Exception as ex:
            self.log(f'记录待办标记失败：{ex}', 'debug')

    def _lost_pending_notice(self):
        """启动时取出上次留下的待办标记（工具在等游戏关闭时被关掉了）。先不提示：
        2026-12-11 复核：同一次启动里，载入游戏目录后的启动检查（auto_check）可能已经按方案自动重新替换了，
        这时再弹「没有执行，请再点一次」就和正在走的进度条相反；上次等的是「全部还原」时，自动替换还会把要撤掉的方案写回去。
        所以记在 _lost_pend 里，auto_check 据此决定（还原待办时这次不自动替换），载入完再由 _report_lost_pending 说清楚。"""
        self._lost_pend = self.cfg.pop('pending_mark', None)
        # 这次启动里一直保留（提示用的 _lost_pend 提示完就清）：兜底计时器先提示了，auto_check 照样不把要撤掉的方案写回
        self._lost_kind = (self._lost_pend or {}).get('kind')
        if not self._lost_pend:
            return
        try:
            self._save_cfg()
        except Exception:
            errlog.note()
        # 兜底：游戏目录一直没载入好（目录没选、读失败），载入流程不会走到 _report_lost_pending，过一会儿也要提示
        self._lost_timer(90.0)

    def _lost_timer(self, delay):
        def fire():
            if getattr(self, 'loading', False) and self._lost_pend:
                self._lost_timer(30.0)          # 目录还在载入（手机第一次读得慢）：等载入流程自己提示
                return
            self._report_lost_pending(False)
        t = threading.Timer(delay, fire)
        t.daemon = True
        t.start()

    def _report_lost_pending(self, auto_started):
        """auto_started：启动检查已经按整个方案自动开始了替换。只提示一次。"""
        with self.lock:
            mark, self._lost_pend = getattr(self, '_lost_pend', None), None
        if not mark:
            return
        label = mark.get('label') or '替换'
        if mark.get('kind') != 'revert' and auto_started:
            self.log(f'上次选了「游戏关闭后自动{label}」，但还没等到游戏关闭工具就被关掉了；'
                     f'这次打开时启动检查已经按整个方案自动重新替换', 'info')
            return
        btn = '全部还原' if mark.get('kind') == 'revert' else '一键替换'
        again = f'请退出游戏后再点一次「{btn}」。' if self.running else f'请再点一次「{btn}」。'
        summary = (f'上次选了「游戏关闭后自动{label}」，但还没等到游戏关闭，工具就被关掉了'
                   f'（多半是在后台被系统回收），这次{label}没有执行。{again}')
        self.log(summary, 'warn')
        with self.lock:
            self.result_seq += 1
            self.result = {'seq': self.result_seq, 'kind': mark.get('kind') or 'apply', 'ok': False,
                           'summary': summary, 'auto': True, 'startup': True, 'time': time.time()}

    def _pending_info(self):
        p = self.pending
        if not p:
            return None
        return {'kind': p['kind'], 'label': p['label'], 'since': p['since'], 'closing': p['closing'],
                'closeFailed': bool(p.get('close_failed')),
                'groups': len(p['groups']) if p['groups'] is not None else 0}

    def when_closed(self, action, kind=None, groups=None, clear_plan=True, full=False):
        """游戏开着时点了「一键替换」/「全部还原」，界面弹窗里选的：
        wait = 游戏关闭后自动开始；close = 现在结束游戏进程，退出后开始；cancel = 取消待办。
        参数照点按钮时的原样记（只替换哪些组、还原时清不清空方案），真正开始时再按当时的方案算。"""
        if action == 'cancel':
            with self.lock:
                p, self.pending = self.pending, None
            if p:
                self.log(f'已取消：等游戏关闭后自动{p["label"]}', 'info')
            return self.state()
        if not self.can_wait:
            raise ApiError('这个版本不能等游戏关闭后自动替换，请先退出游戏再操作')
        if action not in ('wait', 'close'):
            raise ApiError('不支持的操作')
        if kind not in ('apply', 'revert'):
            raise ApiError('不支持的操作')
        if action == 'close' and not self.can_close():
            raise ApiError('这个版本的手机 App 不能直接关闭游戏（要装新版 APK）。请从最近任务里划掉游戏，'
                           '或选「游戏关闭后自动开始」')
        if groups is not None and (not isinstance(groups, list) or not groups):
            raise ApiError('先勾选要替换的项')
        self._require_game()
        name = self._game_busy()
        if not name:
            # 弹窗开着的这会儿游戏已经关了：直接开始，不用再等
            return self.apply(groups, full=bool(full)) if kind == 'apply' else self.revert(clear_plan=bool(clear_plan))
        label = '还原' if kind == 'revert' else ('全部重新替换' if full else '替换')
        with self.lock:
            old = self.pending
            now = time.time()
            self.pending = {'kind': kind, 'persist': getattr(self.sw, 'persist', ''), 'groups': [str(k) for k in groups] if groups is not None else None,
                            'clear_plan': bool(clear_plan), 'label': label, 'since': now, 'full': bool(full),
                            'closing': action == 'close', 'closing_at': now, 'how': action}
            self.gone_rounds, self.gone_since = 0, None
        if old:
            self.log(f'等游戏关闭后自动进行的操作改成了：{label}（之前是{old["label"]}）', 'info')
        if action == 'close':
            self._close_game(name)
        else:
            tip = '（从最近任务里划掉游戏就算关闭，回到工具后会接着开始）' if self.is_phone() else ''
            self.log(f'游戏正在运行（{name}），关闭后会自动{label}{tip}', 'info')
        return self.state()

    def can_close(self):
        """能不能「现在关闭游戏」：电脑版按 PID 结束进程；手机版要外壳的文件服务有 forceStop（这之后打的新版 APK），
        旧版 APK 只装了更新包时没有，界面就不显示这个按钮。"""
        if self.demo:
            return False
        if not self.is_phone():
            return os.name == 'nt'
        if self._can_close is None:
            try:
                from java import jclass
                self._can_close = hasattr(jclass('io.github.svtoolbox.GameFs'), 'forceStop')
            except Exception:
                self._can_close = False
        return self._can_close

    def _mark_close_failed(self):
        with self.lock:
            if self.pending:
                self.pending['closing'] = False
                self.pending['close_failed'] = True

    def _close_game_phone(self, name):
        """手机版「现在关闭游戏」：文件服务以 shell 身份执行 am force-stop（和系统设置里的「强行停止」一样）。
        包名和用户（应用双开是 999 等）从游戏目录 /storage/emulated/<用户>/Android/data/<包名>/ 里取；
        文件服务那边只认影之诗的包名，别的应用一律不结束。"""
        from . import phonedirs
        gd = str(self.cfg.get('game_dir') or '')
        pkg = phonedirs.pkg_of(gd)
        if not pkg:
            self._mark_close_failed()
            raise ApiError('认不出游戏的包名，请从最近任务里划掉游戏，关掉后会自动开始')
        user = phonedirs.user_of(gd)
        self.log(f'正在关闭游戏（强行停止 {pkg}），关闭后自动开始{self.pending["label"] if self.pending else "替换"}', 'warn')
        try:
            from java import jclass
            why = str(jclass('io.github.svtoolbox.GameFs').forceStop(pkg, user) or '')
        except Exception as ex:
            why = str(ex) or '原因不明'
        if why:
            self._mark_close_failed()
            self.log(f'没能关闭游戏 {pkg}：{why}', 'warn')
            raise ApiError(f'没能关闭游戏（{why}）。请从最近任务里划掉游戏，关掉后会自动开始')

    def _close_game(self, name):
        """结束游戏进程；退出后由 _watch_game 接着开始待办。
        2026-12-11 复核：以前按进程名 taskkill /IM，game_running() 的名字规则很宽（含「影之诗」「shadowverse」就算），
        名字像游戏的第三方小程序（记牌器、助手之类）会被误杀，真游戏却还开着；/IM 还会把同名进程全结束。
        现在只结束可执行文件在当前游戏目录下、名字也像游戏的进程，按 PID 结束；找不到就不结束，让用户自己关。"""
        if self.is_phone():
            return self._close_game_phone(name)
        procs = [(pid, path) for pid, path in _procs_under(self.cfg.get('game_dir') or '')
                 if is_game_proc_name(os.path.basename(path))]
        if not procs:
            with self.lock:
                if self.pending:
                    self.pending['closing'] = False
                    self.pending['close_failed'] = True
            self.log(f'没在游戏目录下找到正在运行的游戏进程（检测到的是 {name}），没有结束任何进程', 'warn')
            raise ApiError('认不出游戏进程，请手动关掉游戏，关掉后会自动开始')
        names = '、'.join(sorted({os.path.basename(p) for _, p in procs}))
        self.log(f'正在关闭游戏（结束进程 {names}），关闭后自动开始{self.pending["label"] if self.pending else "替换"}', 'warn')
        cmd = ['taskkill', '/F']
        for pid, _ in procs:
            cmd += ['/PID', str(pid)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding='mbcs', errors='ignore', timeout=20,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            ok, why = r.returncode == 0, (r.stderr or r.stdout or '').strip()
        except Exception as ex:
            ok, why = False, str(ex)
        if not ok:
            with self.lock:
                if self.pending:
                    self.pending['closing'] = False
                    self.pending['close_failed'] = True
            self.log(f'没能结束游戏进程 {names}：{why}', 'warn')
            raise ApiError(f'没能关闭游戏（{why or "原因不明"}）。请手动关掉游戏，关掉后会自动开始')

    def _run_pending(self):
        """后台看到游戏退出后调用：再查一次游戏确实没在运行，再按记下的参数开始替换/还原。"""
        with self.lock:
            p = self.pending
            if not p or self.task:
                return              # 有别的任务（比如退出时自动重开 120 帧）在跑：下一轮再来
            seq = self.user_task_seq
        try:
            again = game_running()
        except Exception:
            again = None
        if again:
            return
        with self.lock:
            if self.pending is not p:
                return              # 这期间被取消或换成了别的待办
            self.pending = None
        label = p['label']
        if p.get('persist') and self.sw and not same_dir(p['persist'], self.sw.persist):
            self.log(f'换了游戏目录，之前记下的「游戏关闭后自动{label}」不再执行', 'warn')
            return
        try:
            if self.meta_info and self.meta_info.get('broken'):
                raise ApiError('游戏把资源索引重置了，先点顶部的「一键恢复」')
            if p['kind'] == 'apply':
                self.apply(p['groups'], from_pending=True, full=bool(p.get('full')))
            else:
                self.revert(clear_plan=p['clear_plan'], from_pending=True)
        except ApiError as ex:
            msg = str(ex)
            if msg.startswith('正在执行') or (ex.data or {}).get('code') == 'game_running':
                with self.lock:
                    if self.user_task_seq != seq:
                        # 2026-12-11 复核：是用户自己点了替换/还原抢在前面，待办作废，别放回去等它跑完又执行一遍
                        drop = True
                    else:
                        drop = False
                        if self.pending is None:
                            self.pending = p        # 被后台别的任务抢先，或者游戏又起来了：放回去，下一轮再试
                            self.gone_rounds, self.gone_since = 0, None
                if drop:
                    self.log(f'已经手动开始了替换/还原，之前记下的「游戏关闭后自动{label}」不再执行', 'info')
                return
            self._pending_failed(p, msg)
            return
        except Exception as ex:
            self.log(traceback.format_exc(), 'debug')
            self._pending_failed(p, str(ex))
            return
        how = f'现在关闭游戏并{label}' if p.get('how') == 'close' else f'游戏关闭后自动{label}'
        self.log(f'游戏已关闭，已自动开始{label}（之前选了「{how}」）', 'ok')

    def _pending_failed(self, p, msg):
        """2026-12-11 复核：自动替换/还原没能开始时，以前只写一条日志，顶部「等游戏关闭后…」横幅一消失，
        用户以为已经换好了。现在按任务失败记一条结果，界面弹红色的「替换失败 / 还原失败」。"""
        label = p['label']
        summary = f'游戏已关闭，但自动{label}没能开始：{msg}'
        self.log(summary, 'error')
        with self.lock:
            self.result_seq += 1
            # auto：界面据此让红色提示一直留着、点一下才关（用户多半没盯着工具，9 秒自动消失就错过了）
            self.result = {'seq': self.result_seq, 'kind': p['kind'], 'ok': False, 'summary': summary, 'auto': True,
                           'time': time.time()}

    def _needs_update(self, swaps):
        if self.demo:
            need = sorted(map(list, swaps)) != sorted(self.demo_applied)
            return need, ('替换方案有变化' if need else '没有变化')
        if not self._has_plan(swaps) and not self._written() and not self.sw.tracker_wanted():   # 登录界面：写进过游戏的才查，全部还原后不再催
            return False, '没有设置替换'
        return self.sw.needs_update(swaps)

    def _fresh(self, swaps):
        """给「检查」和体检用：替换是不是最新的。_needs_update 不比较改名、自定义卡面这类设置，它们改了没替换也要说。"""
        need, why = self._needs_update(swaps)
        if not need and not self.demo and self.state().get('dirty'):
            return True, '设置有改动，还没替换'
        return need, why

    def _has_plan(self, swaps):
        """方案里有没有任何一项（换皮、卡牌类、一代主战者、乐园小人、战场背景）。只列一处：以前几个地方各写各的，
        只换一代主战者或战场背景的人检查时总是「没有设置替换」（2026-12-22）。"""
        return bool(swaps or self._has_cards() or self._classic_plan() or self._avatar() or self._stages())

    def _written(self):
        """游戏里现在有没有工具写进去的东西（全部还原后没有）。"""
        if self.demo or not self.sw:
            return bool(self._applied_all())
        st = self.sw.state
        return bool(self._applied_all() or self._foil_scenes_applied() or self._avatar_applied() or st.get('title')
                    or (st.get('time') and (st.get('files') or st.get('hotfix') or st.get('park'))))

    def _can_auto(self, swaps, why):
        """「启动时自动重新扫描」能不能自己重新替换。有换皮的和以前一样；没有换皮、只换了卡面这类的（2026-12-22 以前不管），
        要写进过游戏、现在是被游戏更新冲掉或工具升级，才自动重做：全部还原过、只是改了设置的不自己动手。"""
        return bool(swaps or (self._has_plan(swaps) and self._written()
                              and (str(why).startswith('游戏') or reason_kind(why) == 'upgrade')))

    def _set_health(self, need, reason):
        with self.lock:
            # game：游戏更新覆盖了写过的文件（core.game_overwrote / 代码文件被换掉，原因都以「游戏」开头）。
            # 界面上「设置有改动还没替换」时也要单独提示这种，不然看不出游戏把替换冲掉了
            self.health = {'need': bool(need), 'reason': reason, 'time': time.time(),
                           'game': bool(need) and str(reason or '').startswith('游戏')}

    def _probe_game_update(self):
        """游戏开着时：资源索引变了就看工具写过的文件还在不在（游戏登录时会悄悄下载新主数据）。只读索引，不读大文件。"""
        sw = self.sw
        if not sw or self.demo or self.task or not (sw.state.get('files')):
            return
        try:
            key = gamefs.FS.stat_key(sw.meta)
        except Exception:
            return
        if not key or key == self._probe_meta:
            return
        self._probe_meta = key
        try:
            why = sw.game_overwrote(read_files=False)
        except Exception as ex:
            self.log(f'检查游戏更新失败：{ex}', 'debug')
            return
        if not why:
            return
        h = self.health or {}
        if h.get('need') and h.get('reason') == why:
            return
        self._set_health(True, why)
        tip = ('（从最近任务里划掉游戏）' if self.is_phone() else '')
        self.log(f'{why}。退出游戏{tip}后点「一键替换」；现在点的话可以选「游戏关闭后自动替换」', 'warn')

    def _check_after_exit(self):
        """游戏退出后完整查一次替换还在不在（游戏这次可能下载了更新）。开了「启动时自动重新扫描」就直接重新替换。"""
        if not self.sw or self.demo or self.task or self.pending:
            return
        if self.is_phone() and self._fix_phone_stale_code(self.sw):
            self.keep_fps()                  # 换成新代码后 120 帧补丁没了：开关开着就重新打上（和打开工具时的顺序一样）
        swaps = self._engine_swaps()
        try:
            need, why = self._needs_update(swaps)
        except Exception as ex:
            self.log(f'游戏退出后检查失败：{ex}', 'debug')
            return
        prev = self.health or {}
        self._set_health(need, why)
        if not need:
            return
        if not str(why).startswith('游戏'):
            return                  # 只是设置改了还没替换：界面本来就显示「有改动」，不用在游戏退出时再说一遍
        if self._can_auto(swaps, why) and self.cfg.get('auto_rescan', True):
            self.log(f'游戏退出后检查：{why}，自动重新替换', 'warn')
            try:
                self._start_task('apply', '自动更新', lambda: self._do_apply(swaps))
            except ApiError as ex:
                self.log(str(ex), 'warn')
            return
        if not (prev.get('need') and prev.get('reason') == why):
            self.log(f'游戏退出后检查：{why}。点「一键替换」即可重新应用', 'warn')

    def check(self):
        self._require_game()
        swaps = self._engine_swaps()
        need, why = self._fresh(swaps)
        self._set_health(need, why)
        self.log(('需要更新：' if need else '检查完成：') + why, 'warn' if need else 'ok')
        return {'need': need, 'reason': why, 'state': self.state()}

    def auto_check(self, allow_apply=True):
        """载入后自动检查替换是否仍然有效；开启了自动扫描时，需要就自动重新替换。返回是否自动开始了替换。"""
        swaps = self._engine_swaps()
        if not self.sw:
            return False
        if getattr(self, '_lost_kind', None) == 'revert' and allow_apply:
            # 上次等着「游戏关闭后自动还原」时工具被关掉了：别把要撤掉的方案又整套写回游戏
            allow_apply = False
        if getattr(self, '_cfg_trouble', ''):
            allow_apply = False              # 配置坏了、用的是更早的一份：只提示，别把游戏里现在的方案换回旧的
        try:
            need, why = self._needs_update(swaps)
        except Exception as ex:
            self.log(f'自动扫描失败：{ex}', 'error')
            return False
        self._set_health(need, why)
        if not need:
            with self.lock:
                self.upgrade_notice = None
            if swaps or self._written():
                self.log('启动检查：替换仍然有效，没有新增资源', 'ok')
            return False
        # 2026-12-14：工具升级后要重做的原因可能有好几条（以前每条各弹一次「需要重新替换一次」）：合并成一条提示，
        # 写清修了什么、影响哪些设置、不重做会怎样、大约多久；开了「启动时自动重新扫描」且游戏没开就直接整套重做
        try:
            ups = [r for r in self.sw.update_reasons(swaps) if reason_kind(r) == 'upgrade']
        except Exception:
            ups = []
        if ups:
            items = [upgrade_info(r) for r in ups]
            est = self.sw.estimate_seconds(None)
            note = {'items': items, 'est': est, 'version': VERSION, 'auto': False, 'time': time.time(),
                    'text': self._upgrade_text(items, est)}
            if allow_apply and self._can_auto(swaps, ups[0]) and not (self.running and not self.demo):
                note['auto'] = True
                with self.lock:
                    self.upgrade_notice = note
                self.log(f'工具升级后要重做替换（{len(items)} 项）。{note["text"]}。'
                         '已打开「启动时自动重新扫描」、游戏没在运行：自动整套重做，不用再点', 'warn')
                try:
                    self._start_task('apply', '升级后重做替换', lambda: self._do_apply(swaps, full=True))
                    return True
                except ApiError as ex:
                    note['auto'] = False
                    self.log(str(ex), 'warn')
                    return False
            with self.lock:
                self.upgrade_notice = note
            self.log(f'工具升级后要重做替换（{len(items)} 项）。{note["text"]}。点提示里的「现在重做」'
                     + ('（游戏正在运行，先退出游戏）' if self.running and not self.demo else ''), 'warn')
            return False
        self.log(f'启动检查：{why}', 'warn')
        if not allow_apply or not self._can_auto(swaps, why):
            self.log('点“一键替换”即可重新应用', 'warn')
            return False
        if self.running and not self.demo:
            self.log('游戏正在运行，暂不自动更新；退出游戏后点“一键替换”', 'warn')
            return False
        try:
            self._start_task('apply', '自动更新', lambda: self._do_apply(swaps))
            return True
        except ApiError as ex:
            self.log(str(ex), 'warn')
        return False

    def _name(self, sid):
        for s in self.skins:
            if s['id'] == str(sid):
                return f'{s["name"]}({sid})'
        return str(sid)

    def _demo_apply(self, swaps):
        total = 0
        plans = []
        for a, b, _ in swap_list(swaps):
            p = self.sw.preview(a, b)
            plans.append(p)
            total += p['total']
        k = 0
        for p in plans:
            for c in p['categories']:
                for it in c['items']:
                    k += 1
                    self._progress(k, total, it['name'])
                    time.sleep(0.035)
        self.demo_applied = [list(s) for s in swaps]
        summary = f'替换完成（演示模式，未写入游戏）：{total} 项'
        self.log(summary, 'ok')
        return summary, {'changed': total, 'labels': 0, 'skipped': 0, 'failed': 0}
