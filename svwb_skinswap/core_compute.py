"""SkinSwapper 的一部分：生成替换内容：后台预先计算、逐项生成、结果缓存。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
from . import errlog, intl
from .core_base import (_AnySet, _check, _free_mem_gb, _texfit, BrokenExecutor, can_resize, Cancelled, classic, CLASSIC_BG_FREE_GB,
    CLASSIC_PROCS, FIT_CACHE_LIMIT, FIT_CACHE_VER, fit_size, forge_pck, gpubc7, has_textures, hashlib, IMAGE_PREFIXES,
    json, merge_cabs, os, pck_grow_len, pck_room, pck_slow, procwatch, re, repaint_bundle, rewrite_bundle, rewrite_pck, sha1,
    short, sleeve1, SLEEVE_PARTS, thirdmod, threading, time, UnityPy, usm, wants)


class ComputeMixin:
    # ------------------------------------------------------------ 后台预先计算
    # 用户在界面上选好方案后就开始算（结果进缓存）；点“一键替换”时多半已算完，只剩写文件
    def set_allow_grow(self, on):
        """实验开关「允许写入比原文件大的文件」。改了就让后台预处理停下（它按旧设置算的结果不能用）。"""
        on = bool(on)
        if on == self.allow_grow:
            return
        self.allow_grow = on
        with self._pre_lock:
            if self._pre:
                self._pre['cancel'].set()           # 一代那一步也看这个标记
                self._pre = None

    def precompute(self, swaps, on_done=None, classic_too=False):
        """后台预先算好这套方案，结果进缓存。classic_too：算完普通换皮接着生成一代主战者（_precompute_classic）。"""
        try:
            swaps = self._norm_swaps(swaps)
        except ValueError:
            return
        with self._pre_lock:
            cur = self._pre
            alive = cur is not None and not cur['done'].is_set() and not cur['cancel'].is_set()
            if alive and cur['classic'] and not cur['classic_cancel'].is_set():
                classic_too = True              # 一代还没生成完时改了换皮方案：新任务接着做
            if not swaps and not classic_too:
                return
            if alive and cur['swaps'] == swaps and (cur['classic'] or not classic_too):
                return
            if cur:
                cur['cancel'].set()
            job = {'swaps': swaps, 'cancel': threading.Event(), 'done': threading.Event(), 'progress': None,
                   'classic': classic_too, 'classic_cancel': threading.Event()}
            job['thread'] = threading.Thread(target=self._precompute_run, args=(job, cur, on_done), daemon=True)
            self._pre = job
        job['thread'].start()

    def _precompute_run(self, job, prev, on_done):
        try:
            if prev:
                prev['thread'].join()
            if job['cancel'].is_set():
                return
            # 替换/还原正在进行时先等着；等的过程中被取消就直接退出（不会和持锁的一方互相等）
            while not self._io_lock.acquire(timeout=0.2):
                if job['cancel'].is_set():
                    return
            try:
                if job['cancel'].is_set():
                    return
                t0 = time.time()
                rows = self._rows()
                if job['swaps']:
                    self._compute(job['swaps'], rows, {}, lambda k, n, t: job.update(progress=(k, n, t)), job['cancel'], keep=False)
                    if on_done:
                        on_done(time.time() - t0, job['swaps'])
                if job['classic']:
                    self._precompute_classic(job['swaps'], rows, _AnySet(job['cancel'], job['classic_cancel']))
            finally:
                self._io_lock.release()
        except Cancelled:
            pass
        except Exception:
            errlog.note()
        finally:
            job['done'].set()

    def _classic_bg_key(self):
        pk = self.classic_pack
        return json.dumps([classic.ALGO_VER, pk.ident if pk else '', sorted([str(a), str(c)] for a, c in self.classic or []),
                           self.classic_adjust, bool(self.allow_grow)], sort_keys=True, default=str)

    def classic_bg_wanted(self):
        """要不要在后台提前生成一代主战者：生成方式、数据包或名单和游戏里的不一样，而且这台电脑有余力。"""
        if os.name != 'nt' or not CLASSIC_PROCS or not self._classic_stale() \
                or getattr(self, '_classic_bg_ready', None) == self._classic_bg_key():
            return False
        free = _free_mem_gb()
        return free is None or free >= CLASSIC_BG_FREE_GB

    def stop_classic_bg(self, wait=0):
        """让后台的一代生成停下（已经做完的几项留在缓存里）。wait：最多等几秒。"""
        with self._pre_lock:
            job = self._pre
        if job:
            job['classic_cancel'].set()
            if wait:
                job['done'].wait(wait)

    def _precompute_classic(self, swaps, rows, cancel):
        """后台提前生成一代主战者，只往结果缓存里放，不碰游戏文件和状态记录（2026-12-18：工具更新生成方式后第一次替换
        要现场生成二十多秒）。输入和 _apply_inner 里一样准备，缓存键才对得上。低优先级、少量子进程，随时可以停。"""
        t0 = time.time()
        key = self._classic_bg_key()
        try:
            _check(cancel)
            user_targets = {a for a, _, parts in swaps if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
            self._classic_yield = self._classic_yields(swaps)
            donors = self._classic_donor_swaps(user_targets)
            stats = {'changed': 0, 'skipped': 0, 'failed': 0, 'too_big': 0, 'labels': 0, 'no_target': 0, 'native': 0}
            models, total = {}, 1
            if donors:
                plan, results, total = self._compute(swaps + donors, rows, stats, None, cancel, keep={d[0] for d in donors})
                models = self._classic_donor_models(plan, results, donors)
            n = self._classic_files(rows, user_targets, {}, stats, [], None, total,
                                    models,
                                    self._classic_frame_slots(rows, user_targets, swaps), {}, bg=cancel,
                                    hosts=self.classic_hosts_plan(rows, self._classic_pairs(user_targets), swaps))
            _check(cancel)
            if self._classic_bg_failed:
                self.log(f'后台提前生成一代主战者：{self._classic_bg_failed} 项没做成，替换时再做', 'debug')
                return
            self._classic_bg_ready = key
            if n:
                self.log(f'已在后台提前生成好一代主战者（{n} 项，用时 {time.time() - t0:.0f} 秒），点“一键替换”会很快完成', 'ok')
        except Cancelled:
            self.log('后台提前生成一代主战者已停下，剩下的在替换时再做', 'debug')
        except Exception as ex:
            self.log(f'后台提前生成一代主战者没做完（不影响替换）：{ex}', 'debug')

    def _wait_precompute(self, swaps, progress=None):
        """替换/还原前：后台正在算同一套方案就等它算完（之后全部命中缓存）；方案不同就让它停下。
        后台的一代生成一律停下：它是低优先级、少量子进程在跑，等它不如替换时全速做剩下的。"""
        self.stop_classic_bg()
        with self._pre_lock:
            job = self._pre
        if not job or not job['thread'].is_alive():
            return
        if job['swaps'] != swaps:
            job['cancel'].set()
        while not job['done'].wait(0.3):
            self._cancel_point()
            if progress and job['progress'] and not job['cancel'].is_set():
                k, n, t = job['progress']
                progress(k, n, t)
        job['thread'].join()

    def _spare(self, fn, *args):
        """算一个只看参数的函数。替换开头给一代主战者预开的子进程这时还闲着，有就交给它们，几项才能真正同时算；
        没有、出错或子进程不动了就在这里算（2026-12-26）。"""
        pool = getattr(self, '_classic_pool', None)
        if pool is not None:
            try:
                return procwatch.result(pool, pool.submit(fn, *args))
            except (procwatch.PoolStuck, BrokenExecutor) as ex:
                self._classic_pool = None              # 池子坏了：后面的一代主战者另开一个
                procwatch.kill(pool)
                print(f'[换皮] 子进程用不了，改在本进程里做：{ex!r}', flush=True)
            except Exception as ex:
                print(f'[换皮] 子进程里没做成，在本进程里再做一次：{ex!r}', flush=True)
        return fn(*args)

    def _fit_item(self, k, total, a, b, nb, na, data, dst, cab_maps, emb, progress, cancel=None, keep_voice=False):
        """处理一项资源，返回 (写入的明文 / None, 日志, 统计增量)。"""
        notes, add = [], {}
        try:
            fitted = None
            if data[:7] == b'UnityFS':
                data_a = self._read_orig(dst)
                is_image = nb.startswith(IMAGE_PREFIXES)
                repainted = False
                if data_a and data_a[:7] == b'UnityFS' and is_image and has_textures(data) and has_textures(data_a):
                    # 图片类包：把来源画面写进原皮肤自己的纹理（尺寸/格式/Sprite 区域都不变）
                    try:
                        # 没有显卡时大图要用本进程的编码进程池，子进程里没有
                        full = self._spare(repaint_bundle, data_a, data) if gpubc7.available() else repaint_bundle(data_a, data)
                        fitted = fit_size('bundle', full, dst['l'], self.allow_grow)
                        if fitted is None and can_resize(data_a, data):
                            # 放不下：降分辨率（Sprite 跟着换算，显示大小不变），比降颜色精度出色块好得多。
                            # 压缩后大小大致跟像素数成正比，按差多少估一个起点
                            packed = min(len(full), len(UnityPy.load(full).file.save(packer='lzma')))
                            s = min(0.95, (dst['l'] / packed) ** 0.5 * 0.97)
                            while fitted is None and s >= 0.35:
                                fitted = fit_size('bundle', repaint_bundle(data_a, data, 0, s), dst['l'])
                                if fitted is not None:
                                    notes.append(f'{short(na)}：分辨率降到 {round(s * 100)}% 以放进原文件（游戏里显示大小不变）')
                                s *= 0.95
                        for bits in (6, 5, 4, 3, 2):
                            if fitted is not None:
                                break
                            fitted = fit_size('bundle', repaint_bundle(data_a, data, bits), dst['l'])
                            if fitted is not None:
                                notes.append(f'{short(na)}：颜色精度降到每通道 {bits} 位以放进原文件')
                        repainted = True
                    except Exception as ex:
                        notes.append(f'重绘失败，改用整包替换：{short(na)}（{ex}）')
                        add['degraded'] = 1
                if fitted is None and is_image and not repainted:
                    fitted = fit_size('bundle', rewrite_bundle(data, b, a, cab_maps.get(a, {})), dst['l'], self.allow_grow)
                elif fitted is None and not is_image:
                    cm = cab_maps.get(a, {})
                    c1 = na.startswith('Sleeve/Materials/') and sleeve1.is_classic(b)
                    tid = re.search(r'sleeve_(\d+)_M$', nb).group(1) if c1 else b
                    out = self._spare(rewrite_bundle, data, tid, a, cm, keep_voice)
                    if keep_voice:
                        notes.append(f'{short(na)}：原插画没有语音，台词保持来源插画的，游戏会直接加载来源插画的语音包')
                    own = [(e[0], e[1]) for e in emb if len(e) == 2]
                    shared = [(e[0], e[1]) for e in emb if len(e) == 3]
                    if own:
                        # 模型自己的进化时间轴/特效：对象并进模型主文件，引用变成文件内引用
                        out = self._spare(merge_cabs, out, [self._spare(rewrite_bundle, d, b, a, cm) for _, d in own])
                        notes.append(f'已把 {"、".join(short(dn) for dn, _ in own)} 并入 {short(na)}')
                    if shared:
                        # 共享依赖包（材质、特效贴图）原样并进来：别的包也在用它们，不改名
                        try:
                            out = self._spare(merge_cabs, out, [d for _, d in shared])
                            notes.append(f'{short(na)}：来源引用的 {len(shared)} 个共享材质/特效包原皮肤不会加载，已并入')
                        except Exception as ex:
                            notes.append(f'{short(na)}：来源引用的共享材质包合并失败（{ex}），游戏里可能出现紫色色块')
                            add['degraded'] = 1
                    if c1:
                        spec = (getattr(self, '_sleeve_fx', None) or {}).get((a, b))
                        c1id = b[len(sleeve1.PREFIX):]
                        if spec:
                            texmap = {n: (wb, self.sleeve1.fx_texture(n) if carrier else None) for n, (wb, carrier) in spec.items()}
                            out = sleeve1.apply_fx(out, a, tid, self.sleeve1.image(b), self.sleeve1.mask(b), self.sleeve1.fx(b), texmap,
                                                   self.sleeve_level(b))
                            notes.append(f'{short(na)}：换成一代卡背 {c1id}（带动态效果，特效贴图 {len(spec)} 张）')
                        else:
                            out = sleeve1.paint(out, a, self.sleeve1.image(b), tid)
                            notes.append(f'{short(na)}：画上一代卡背 {c1id} 的图案')
                    fitted = self._fit_bundle(out, dst['l'], na, notes, progress, k, total, cancel)
            elif data[:4] == b'AKPK':
                data_a = self._read_orig(dst)
                out, s = rewrite_pck(data, nb, na, b, a, data_a)
                msg = f'语音/音效 {short(na)}：事件 {s["events"]}，识别 {s["mapped"]}'
                # 游戏会核对语音包的哈希：必须放进原文件大小（末尾留 8 字节伪造校验值），放不下就保留原皮肤的语音，
                # 否则整个包被游戏弃用，连原来的台词都没声音
                room = pck_room(dst['l'])
                grow = self.allow_grow and (room is None or len(out) > room)
                if not grow and room is not None and len(out) > room:
                    # 比原文件大：把来源的 Vorbis 语音解码，降采样率重编成 ADPCM 放进去（音质略降，一句不删）
                    # （2026-12-01 宁可稍微压一点音质，也要让语音替换成功）
                    small = None
                    try:
                        from . import wwvorbis
                        if wwvorbis.available():
                            small = classic.shrink_voice_pck(out, room)
                    except Exception as ex:
                        print(f'[语音] {na} 重编失败：{ex!r}', flush=True)
                    if small:
                        out, rate = small
                        msg += f'；比原文件大，已重编成 ADPCM {rate} Hz 放进原文件（音质略降，台词一句不少）'
                if grow:
                    # 实验开关：加长文件（末尾留出伪造校验值的 8 字节段），音质不降
                    L = pck_grow_len(len(out))
                    fitted, why = forge_pck(out + b'\x00' * (L - len(out)), len(out), dict(dst, l=L))
                    if fitted is not None:
                        msg += f'；比原文件大（{L >> 10} KB，原 {dst["l"] >> 10} KB），直接写入更大的文件，音质不降'
                elif self.allow_grow and pck_slow(dst['l']):
                    L = pck_grow_len(dst['l'])
                    fitted, why = forge_pck(out + b'\x00' * (L - len(out)), len(out), dict(dst, l=L))
                elif room is None:
                    fitted, why = None, '这个语音包的长度没法让游戏的校验通过'
                elif len(out) > room:
                    fitted, why = None, '比原文件大，压到最低音质也放不下'
                else:
                    fitted, why = forge_pck(out + b'\x00' * (dst['l'] - len(out)), len(out), dst)
                if fitted is None:
                    add['kept_voice'] = 1
                    msg += f'；{why}，游戏会拒绝改过的包，这一项保留原皮肤的语音'
                notes.append(msg)
                if fitted is None:
                    return None, notes, add
            elif data[:4] == b'CRID':
                # CRI 视频：小了用 USM 自带的填充补齐，大了重新编码成 VP9，都精确等于原文件大小
                cb = (lambda m: progress(k, total, f'{short(na)}：{m}')) if progress else None
                fitted, note = usm.fit(data, dst['l'], cb, cancel)
                if note:
                    notes.append(f'视频 {short(na)}：{note}')
            else:
                fitted = fit_size('raw', data, dst['l'])
        except Cancelled:
            raise
        except ModuleNotFoundError as ex:
            if getattr(ex, 'name', '') == 'av':
                # 手机版没有视频编码模块（PyAV），来源视频比原文件大时没法重编码；视频和语音包一样会被游戏核对校验值，
                # 不能直接写更大的，只能保留原视频（2026-12-09 手机诊断：BossSkinMovie_*.usm 报 No module named 'av'）
                return None, notes + [f'跳过（手机版不能重新编码视频，保留原视频）：{short(na)}'], {'skipped': 1}
            return None, notes + [f'失败：{nb}：{ex}'], {'failed': 1}
        except Exception as ex:
            return None, notes + [f'失败：{nb}：{ex}'], {'failed': 1}
        if fitted is None:
            return None, notes + [f'跳过（来源比原文件大，放不下）：{short(na)}'], {'too_big': 1}
        if len(fitted) > dst['l'] and not any('直接写入更大的文件' in n for n in notes):
            notes.append(f'{short(na)}：比原文件大（{len(fitted) >> 10} KB，原 {dst["l"] >> 10} KB），'
                         '直接写入更大的文件，画质不降')
        return fitted, notes, add

    # ------------------------------------------------------------ 结果缓存
    # 同样的输入（来源文件、目标位置、改名映射、嵌入包、算法版本）得到同样的输出：
    # 再次点“一键替换”、换回之前的方案、启动时自动重新替换，都直接用缓存，不再重新编码
    def _mod_base(self, a, b, rows=None):
        """第三方 Mod 的底子皮肤：Mod 是在哪个皮肤的文件上改的（manifest 的 orig_id）。
        游戏里有这个皮肤、且不是替换目标本身时返回它的 ID，否则 None。
        Mod 只带了部分文件（常见的只有模型和立绘、没有语音包），直接覆盖底子皮肤时，没带的语音、名字、字幕、
        进化演出都还是底子皮肤的；套到别的皮肤上也要一样，所以按「从底子皮肤换皮」处理，Mod 带的文件用 Mod 的
        （2026-12-06 现象：第三方 Mod 套上后语音、人物名字、语音字幕都不对）。"""
        if not str(b).startswith(thirdmod.MOD_PREFIX):
            return None
        mf = thirdmod.load_mod(self.mods_dir, b)
        base = str((mf or {}).get('orig_id') or '')
        if not base.isdigit() or base == str(a):
            return None
        rows = rows if rows is not None else self._rows()
        return base if f'Prefabs/LeaderSkin/class_{base}' in rows else None

    def _mod_effective(self, swaps, rows=None):
        """方案里的第三方 Mod 换成它的底子皮肤（主数据里的名字/字幕/进化设置/立绘摆放、主页语音按底子皮肤走）。"""
        out = []
        for x in swaps:
            a, b, parts = x[0], x[1], x[2] if len(x) > 2 else None
            out.append((a, self._mod_base(a, b, rows) or b, parts))
        return out

    def _fit_key(self, a, b, nb, na, dst, data, cab_map, emb, keep_voice=False, data_digest=None):
        h = hashlib.sha1()
        for part in (FIT_CACHE_VER, a, b, nb, na, dst['h'], dst['l'], sorted(cab_map.items())):
            h.update(repr(part).encode('utf-8') + b'\0')
        if sleeve1.is_classic(b) and self.sleeve1:
            h.update((self.sleeve1.ident + sleeve1.VER + str(self.sleeve_level(b))).encode('utf-8') + b'\0')
        if keep_voice:
            h.update(b'keep_voice\0')
        if self.allow_grow:
            h.update(b'grow\0')
        base_sig = self._base_sig(dst)
        if base_sig:
            h.update(f'base:{base_sig}\0'.encode())
        h.update(data_digest if data_digest is not None else hashlib.sha1(data).digest())
        for e in emb:
            h.update(hashlib.sha1(e).digest())
        return h.hexdigest()

    # 结果缓存的存法（2026-12-25 起）：<键>.json 记说明和内容的 sha1，内容放在 c-<sha1>.bin，内容一样的几项共用一份。
    # 同一个来源换到不同设置、不同目标时内容经常一样，以前每项各存一份（实测 1 GB 里有 400 MB 是重复的）。
    # 2.7.5 及更早是 <键>.json + <键>.bin，照样认，清理时改名成新的（_cache_share）
    def _cache_blob(self, digest):
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{40}', digest):
            raise ValueError('缓存记录里的内容摘要无效')
        return os.path.join(self.cache_dir, f'c-{digest}.bin')

    def _cache_get(self, key):
        p = os.path.join(self.cache_dir, key)
        try:
            with open(p + '.json', encoding='utf-8') as fp:
                meta = json.load(fp)
            blob, data = self._cache_blob(meta['sha1']), None
            for path in (blob, p + '.bin', blob):            # 最后再看一次新名字：可能正好在这时改了名（_cache_share）
                try:
                    with open(path, 'rb') as fp:
                        data = fp.read()
                    break
                except FileNotFoundError:
                    continue
            if data is None:
                return None
            if sha1(data) != meta['sha1']:
                os.remove(path)            # 坏了：删掉，不然重新做出来的看见它在就不写了
                return None
            if self._not_final(None if meta.get('none') else data, meta['notes'], meta['add']):
                return None
            now = time.time()
            os.utime(path, (now, now))
            if meta.get('none'):
                return None, meta['notes'], meta['add']
            return data, meta['notes'], meta['add']
        except Exception:
            return None

    @staticmethod
    def _not_final(fitted, notes, add):
        """这个结果只对这一次有效，不能缓存（以前存下的也不认）：下次可能就好了。"""
        if not isinstance(add, dict) or any('重绘失败' in str(x) or '共享材质包合并失败' in str(x) for x in notes or ()):
            return True                    # 内存不够等偶发错误时退一步做出来的
        if fitted is not None:
            return False
        # 出错的、来源一时读不到的不缓存，下次重试。语音包保留原样的也不缓存：校验值伪造偶尔会失败（「校验值没对上」，
        # 2026-12-05 性能测试对比时遇到），缓存下来以后就一直没声音。什么原因都没写的是 2.7.4 及更早图片没画出来
        return bool(add.get('failed') or add.get('kept_voice') or add.get('kept') or add.get('skipped')
                    or not (notes or add) or any(str(x).startswith('失败') for x in notes or ()))

    def _cache_put(self, key, result):
        fitted, notes, add = result
        if self._not_final(fitted, notes, add):
            return
        # 确定没法替换的结果（放不下、语音保留原样等）也缓存：原来不缓存，每次替换都要重算一遍
        # （语音包校验值搜索一次就要几秒，2026-12-05 性能测试）。记一个空的 .bin，清理缓存时照常按它算
        none = fitted is None
        if none:
            fitted = b''
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            p = os.path.join(self.cache_dir, key)
            meta = {'sha1': sha1(fitted), 'notes': notes, 'add': add}
            path = self._cache_blob(meta['sha1'])
            # 共用文件可能由旧缓存迁移而来。不能只凭长度让所有相同结果复用坏文件。
            same = False
            if os.path.isfile(path) and os.path.getsize(path) == len(fitted):
                with open(path, 'rb') as fp:
                    view = memoryview(fitted)
                    same = all(fp.read(1 << 20) == view[i:i + (1 << 20)] for i in range(0, len(view), 1 << 20))
            if same:
                os.utime(path)                 # 刚用过，别当成最旧的清掉
            else:
                tmp = f'{p}.{threading.get_ident()}.bin.tmp'       # 提前生成的和正式的可能同时写同一项
                with open(tmp, 'wb') as fp:
                    fp.write(fitted)
                try:
                    os.replace(tmp, path)
                except PermissionError:            # 别的线程正好在写或在核对内容一样的这一份：用它的
                    os.remove(tmp)
                    if not os.path.isfile(path):
                        raise
            if none:
                meta['none'] = True
            with open(p + '.json', 'w', encoding='utf-8') as fp:
                json.dump(meta, fp, ensure_ascii=False)
        except OSError:
            pass

    def _cache_share(self):
        """2.7.5 及更早存下的结果：内容改名成 c-<sha1>.bin，已经有同样内容的就删掉重复的。只看记录里的 sha1，不读内容
        （用的时候 _cache_get 会核对）。"""
        for f in os.listdir(self.cache_dir):
            if not re.fullmatch(r'[0-9a-f]{40}\.bin', f):
                continue
            old = os.path.join(self.cache_dir, f)
            try:
                with open(old[:-4] + '.json', encoding='utf-8') as fp:
                    path = self._cache_blob(json.load(fp)['sha1'])
                st = os.stat(old)
                if os.path.isfile(path):               # 已经有了就以它为准：旧文件可能是没写完记录就被结束时留下的
                    if os.path.getmtime(path) < st.st_mtime:
                        os.utime(path, (st.st_mtime, st.st_mtime))
                    os.remove(old)
                else:
                    os.replace(old, path)
            except (OSError, ValueError, KeyError, TypeError):
                continue                   # 没有记录或正被占用：留着，照旧按大小清理

    def tidy_caches(self, stop=lambda: False):
        """把以前版本留下的缓存换成省地方的存法，删掉没人用的旧索引副本。内容都不变，照样命中；只动缓存，不碰备份。"""
        for d in {self.cache_dir, self.state_dir}:
            for f in os.listdir(d) if os.path.isdir(d) else ():
                if intl.OLD_COPY_RE.fullmatch(f):
                    try:
                        os.remove(os.path.join(d, f))
                    except OSError:
                        pass  # 删不掉只是多占空间，下次再删
        if os.path.isdir(self.cache_dir):
            self._cache_share()
        if not stop():
            _texfit.pack_encode_cache(stop)

    def _cache_prune(self, limit=FIT_CACHE_LIMIT):
        self._save_base_sigs()
        try:
            self._cache_share()
            items = []
            with os.scandir(self.cache_dir) as it:
                for entry in it:
                    if entry.name.endswith('.bin'):
                        st = entry.stat()
                        items.append((st.st_mtime, st.st_size, entry.name[:-4]))
            total = sum(x[1] for x in items)
            gone = set()
            for _, size, key in sorted(items):
                if total <= limit:
                    break
                for ext in ('.bin', '.json'):
                    try:
                        os.remove(os.path.join(self.cache_dir, key + ext))
                    except OSError:
                        pass
                gone.add(key[2:])
                total -= size
            for f in os.listdir(self.cache_dir) if gone else ():       # 内容删掉了，用它的记录也删
                if re.fullmatch(r'[0-9a-f]{40}\.json', f):
                    p = os.path.join(self.cache_dir, f)
                    try:
                        with open(p, encoding='utf-8') as fp:
                            dead = json.load(fp).get('sha1') in gone
                        if dead:
                            os.remove(p)
                    except (OSError, ValueError, AttributeError):
                        pass
        except OSError:
            pass
        _texfit.prune_encode_cache()
