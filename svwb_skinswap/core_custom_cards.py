"""自定义卡面的风格、语音、图片生成和编码调度。"""
from collections import deque
from concurrent.futures import Future, wait

from . import cardvoice, errlog
from .core_base import (
    cards1, CUSTOM_VER, FIT_CACHE_VER, fit_size, forge_pck, hashlib, MASTER_NAME, MasterMemory, memuse,
    norm_custom_cards, os, pck_grow_len, pck_room, pck_slow, repaint_bundle_image, short, threading,
    ThreadPoolExecutor, to_aspect, xor_file, xstyle,
)


def _bounded_results(pool, fn, tasks, limit, cancel):
    """按原顺序合并，最多挂起两轮任务，避免慢任务后积压整批编码结果。"""
    pending = deque()

    def first():
        # 等结果时也看有没有取消：一张图重试几次要好几秒
        while True:
            cancel()
            if wait([pending[0]], timeout=0.3).done:
                return pending.popleft().result()
    try:
        for task in tasks:
            cancel()
            pending.append(pool.submit(fn, task))
            if len(pending) >= limit:
                yield first()
        while pending:
            yield first()
    finally:
        for future in pending:
            future.cancel()


class CustomCardsMixin:
    def _rewrite_custom_styles(self, mm):
        """自定义卡面的卡，在游戏里装备了卡牌风格时也显示自定义卡面（2026-12-22：传承的意志装了风格，换了没效果）。
        自定义卡面只改这张卡原版的贴图包，装了风格时游戏按 CardStyleResource 去读风格自己的贴图。
        把风格资源行里决定插画的几列换成原版卡的，风格的语音（连一代语音一起换的除外）、特效、卡框不动。
        同一张卡在工具里选了异画、风格、卡面互换的，以那边为准，不改。
        主数据每次都整份重算，所以要看全部自定义卡面，不能只看这次重做的几张（_custom_all）。"""
        cc = norm_custom_cards(self._custom_all())
        if not cc:
            return 0
        skip = self._custom_hidden()
        rows = self._rows()
        cm = {r[0]: r for r in mm.original_table('CardMaster')}
        ocrm = {r[0]: r for r in mm.original_table('CardResourceMaster')}

        def tex_of(cid):
            return (ocrm.get((cm.get(cid) or [0] * 3)[2]) or [0] * 2)[1]
        texs, voiced = set(), set()
        for item in cc.values():
            cid = item['cid']
            tex = tex_of(cid)
            row = rows.get(f'{self.TEX_PREFIX}{tex}')
            if (cid not in skip and row and self._file_ok(row)
                    and os.path.isfile(os.path.join(self.custom_cards_dir, item['normal']['file']))):
                texs.add(tex)
                bank = (ocrm.get((cm.get(cid) or [0] * 3)[2]) or [0] * 39)[38]
                if item.get('voice') and any(self._file_ok(r) for _, r in self._card_banks(rows, {bank}).get(bank, ())):
                    voiced.add(tex)
        if not texs:
            return 0
        crt = mm.table('CardResourceMaster')
        crm = {r[0]: r for r in crt}
        n = 0
        for sr in mm.original_table('CardStyleResource'):       # [1]CardId（普通、闪卡、初始卡组版各一行）[2]CardResourceId
            c = cm.get(sr[1])
            if not c or c[6] in skip or tex_of(c[6]) not in texs:       # [6] NormalCardId
                continue
            src, dst = ocrm.get(c[2]), crm.get(sr[2])
            if not src or not dst or src[0] == dst[0]:
                continue
            for i in self.FACE_COLS + (self.VOICE_COLS if tex_of(c[6]) in voiced else ()):
                if dst[i] != src[i]:
                    dst[i] = src[i]
                    n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n

    def _custom_hidden(self):
        """自定义卡面让位的卡：工具里另外选了异画、卡牌风格、卡面互换的（联动风格除外，它反过来给自定义卡面让位）。"""
        art = self._effective_card_art() if hasattr(self, '_effective_card_art') else [int(c) for c in self.card_art]
        return (set(art) | {int(p[0]) for p in self.faces_effective()}
                | {int(c) for c, s in (self.card_style or {}).items() if not xstyle.looks_like_xstyle(s)})

    def _custom_voice_hidden(self):
        """一代语音让位的卡：同上，选了风格但语音指定用一代的除外。"""
        return self._custom_hidden() - {a for a, b in self.facevoice_effective() if b == 'c1'}

    def _custom_hidden_by(self, cid):
        """这张卡的自定义卡面让位给了哪一项（给替换报告用的名字）。"""
        art = self._effective_card_art() if hasattr(self, '_effective_card_art') else [int(c) for c in self.card_art]
        if cid in set(art):
            return '动态异画'
        return '卡牌风格' if cid in {int(c) for c in self.card_style or {}} else '卡面互换'

    @staticmethod
    def _card_banks(rows, banks):
        """卡牌语音包在资源索引里的位置：{包名: [(资源名, 行)]}（日语、英语各一个）。"""
        out = {}
        for na, row in rows.items():
            if na.startswith('sound/') and na.endswith('.pck') and na.rsplit('/', 1)[1][:-4] in banks:
                out.setdefault(na.rsplit('/', 1)[1][:-4], []).append((na, row))
        return out

    def _custom_card_voices(self, rows, files, groups, stats, report):
        """选了一代卡面又连语音一起换的卡：把一代语音写进这张卡自己的语音包（见 cardvoice.py）。"""
        hidden = self._custom_voice_hidden()
        todo = {k: v for k, v in norm_custom_cards(self.custom_cards).items() if v.get('voice')}
        mdata = self._read_orig(rows[MASTER_NAME]) if todo and rows.get(MASTER_NAME) else None
        if not mdata:
            return
        mm = MasterMemory(mdata)
        cm, crt = {r[0]: r for r in mm.table('CardMaster')}, mm.table('CardResourceMaster')
        crm, lab = {r[0]: r for r in crt}, {r[0]: r[1] for r in mm.table('MasterTextLabel')}
        for k in [k for k, v in todo.items() if v['cid'] in hidden]:
            by = self._custom_hidden_by(todo.pop(k)['cid'])
            tip = '。想用一代的语音，到「卡牌风格」页把这张卡的语音改成「来自一代卡面」' if by == '卡牌风格' else f'；取消{by}后再点「一键替换」'
            report.append(f'一代卡面 {lab.get(f"CN_{k}") or k}：这张卡另外选了{by}，以{by}为准，一代的卡面和语音没有生效{tip}')
        bank_of = {k: (crm.get((cm.get(v['cid']) or [0] * 3)[2]) or [0] * 39)[38] for k, v in todo.items()}
        where = self._card_banks(rows, {b for b in bank_of.values() if b})
        for k, item in todo.items():
            bank, name = bank_of[k], lab.get(f'CN_{k}') or k
            if not bank or bank not in where:
                report.append(f'一代卡面 {name}：这张二代卡本来就没有语音，只换卡面')
                continue
            texts = [r[i] for r in crt if r[38] == bank for i in self.VOICE_COLS[1:] if isinstance(r[i], str) and r[i]]
            got = 0
            for na, dst in where[bank]:
                if not self._file_ok(dst):
                    continue
                try:
                    data, note = self._custom_voice_pck(item['voice'], bank, texts, dst)
                except Exception as ex:
                    errlog.note('一代卡牌语音')
                    data, note = None, f'失败（{ex}）'
                if data is None and not note:         # 纹章、特性这类条目的语音没有对应的一代台词
                    report.append(f'一代卡面 {name}：没有能换成一代的语音，只换卡面')
                    continue
                if data is None:
                    report.append(f'一代卡面 {name}：语音 {short(na)} {note}，保留二代原语音')
                    stats['failed'] = stats.get('failed', 0) + 1
                    self._note_failed(f'customcard:{k}', f'语音没换成：{note}')
                    self._inc_note_skip(f'customcard:{k}')
                    continue
                files[dst['h']] = (na, xor_file(data, dst['e']))
                groups[dst['h']] = f'customcard:{k}'
                got += 1
                report.append(f'一代卡面 {name}：{note}')
            if not got and not any(self._file_ok(d) for _, d in where[bank]):
                report.append(f'一代卡面 {name}：游戏里还没下载这张卡的语音，先只换卡面')
                self._inc_note_skip(f'customcard:{k}')         # 下载后要重做

    def _custom_voice_pck(self, voice, bank, texts, dst):
        """生成一个写好一代语音的语音包，返回 (明文, 说明)；做不了返回 (None, 原因)，原因为空 = 没有能换的台词。"""
        path = os.path.join(self.custom_cards_dir, voice['file'])
        if not os.path.isfile(path):
            return None, '语音文件不见了，请重新选一次'
        key = hashlib.sha1('\0'.join([FIT_CACHE_VER, cardvoice.sig(bank, texts), voice['sha1'], dst['h'], str(dst['l']),
                                      str(dst['c']), self._base_sig(dst), str(bool(self.allow_grow))]).encode()).hexdigest()
        hit = self._cache_get(key)
        if hit is not None:
            return hit[0], hit[1][0]
        orig = self._read_orig(dst)
        if not orig:
            return None, '读不到原来的语音包'
        out, n, mute = cardvoice.rewrite(orig, bank, texts, cardvoice.read_lines(path))
        if out is None:
            return None, ''
        size, room = dst['l'], pck_room(dst['l'])
        if room is None or len(out) > room or pck_slow(size):       # 游戏不核对文件大小：放不下就写更大的文件
            if not self.allow_grow:
                return None, '放不进原来的语音包'
            size = pck_grow_len(max(size, len(out)))
        row = dict(dst, l=size)
        data, why = forge_pck(fit_size('pck', out, size), len(out), row)
        if data is None:
            return None, why
        note = f'{n} 句语音换成一代的' + (f'，{mute} 句一代没有，静音' if mute else '')
        self._cache_put(key, (data, [note], {}))
        return data, note

    def _fit_custom_card_bundle(self, data_a, img, fit, limit, centering, na, notes):
        """将用户图片重绘进目标卡面纹理包，若超长则自动按比例降分辨率或降色阶使其精确放进原文件大小。"""
        full = repaint_bundle_image(data_a, img, fit=fit, bits=0, scale=1.0, centering=centering)
        fitted = fit_size('bundle', full, limit, self.allow_grow)
        if fitted is not None:
            return fitted
        packed = len(full)
        s = min(0.95, (limit / max(1, packed)) ** 0.5 * 0.96)
        while s >= 0.4:
            out = repaint_bundle_image(data_a, img, fit=fit, bits=0, scale=s, centering=centering)
            fitted = fit_size('bundle', out, limit)
            if fitted is not None:
                notes.append(f'{short(na)}：分辨率降到 {round(s * 100)}% 以放进原文件')
                return fitted
            s *= 0.9
        for bits in (6, 5, 4, 3):
            out = repaint_bundle_image(data_a, img, fit=fit, bits=bits, scale=0.75, centering=centering)
            fitted = fit_size('bundle', out, limit)
            if fitted is not None:
                notes.append(f'{short(na)}：分辨率降到 75% 且颜色精度降到 {bits} 位以放进原文件')
                return fitted
        return None

    def _custom_card_files(self, rows, files, groups, stats, report, progress=None, total=1):
        """生成自定义卡面所需的纹理包写回字典（高清主图、低配图、卡表横条图；随从兼容进化后）。"""
        cc = norm_custom_cards(self.custom_cards)
        if not cc:
            return
        mrow = rows.get(MASTER_NAME)
        mdata = self._read_orig(mrow) if mrow else None
        if not mdata:
            return
        mm = MasterMemory(mdata)
        cm = {r[0]: r for r in mm.table('CardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        lab = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
        from PIL import Image
        tasks = []
        for cid_s, item in cc.items():
            cid = item['cid']
            r = cm.get(cid)
            res = crm.get(r[2]) if r else None
            tex = res[1] if res else None
            if tex is None:
                report.append(f'自定义卡面：找不到卡 {cid_s} 的贴图编号，跳过')
                stats['skipped'] = stats.get('skipped', 0) + 1
                self._note_failed(f'customcard:{cid_s}', '游戏里找不到这张卡的卡图')
                continue
            cname = lab.get(f'CN_{cid}') or cid_s
            n_file = os.path.join(self.custom_cards_dir, item['normal']['file'])
            if not os.path.isfile(n_file):
                report.append(f'自定义卡面 {cname}：主图片文件丢失（{item["normal"]["file"]}），跳过')
                stats['failed'] = stats.get('failed', 0) + 1
                self._note_failed(f'customcard:{cid_s}', '图片文件不见了，请重新选一次图片')
                continue
            slots = [(tex, n_file, item['normal'], '未进化/主卡面')]
            if self._has_evo(rows, tex):
                if item.get('evo'):
                    e_file = os.path.join(self.custom_cards_dir, item['evo']['file'])
                    if os.path.isfile(e_file):
                        slots.append((tex + 1, e_file, item['evo'], '进化后'))
                    else:
                        report.append(f'自定义卡面 {cname}：进化后的图片文件丢失（{item["evo"]["file"]}）')
                        stats['failed'] = stats.get('failed', 0) + 1
                        self._note_failed(f'customcard:{cid_s}', '进化后的图片文件不见了，请重新选一次图片')
                    if not os.path.isfile(e_file) and item.get('evoSame', True):
                        slots.append((tex + 1, n_file, item['normal'], '进化后（复用主图）'))
                elif item.get('evoSame', True):
                    slots.append((tex + 1, n_file, item['normal'], '进化后（复用主图）'))
            n_before = len(tasks)
            for tid, ipath, pic, slot_label in slots:
                targets = (
                    (f'{self.TEX_PREFIX}{tid}', (0.5, 0.5)),
                    (f'Card/MaterialsLow/{tid}_M', (0.5, 0.5)),
                    (f'Card/Header/log_{tid}', (0.5, 0.5)),       # 和卡面裁同一块，横条取其中靠上的一段
                )
                for na, centering in targets:
                    dst = rows.get(na)
                    if not dst or not self._file_ok(dst):
                        if dst:
                            self._inc_note_skip(f'customcard:{cid_s}')     # 没下载：下载后要重做
                        continue
                    tasks.append((cid_s, cname, 'stretch' if pic.get('src') else item['fit'], slot_label, na, dst, ipath,
                                  pic['sha1'], centering))
            if len(tasks) == n_before:
                report.append(f'自定义卡面 {cname}：游戏里还没下载这张卡的卡图，跳过')
                stats['skipped'] = stats.get('skipped', 0) + 1
                self._note_failed(f'customcard:{cid_s}', '游戏里还没下载这张卡的卡图，先在游戏里看一次这张卡')

        if not tasks:
            return
        done_cards = {}
        img_cache = {}
        img_lock = threading.Lock()

        def prepared(path, fit, centering, header):
            # 同图的高清、低配和进化卡面共享裁切结果。不同图片在锁外并行解码。
            key = (path, fit, centering, header)
            with img_lock:
                future = img_cache.pop(key, None)
                owner = future is None
                if owner:
                    future = Future()
                img_cache[key] = future
                if len(img_cache) > 4:
                    img_cache.pop(next(iter(img_cache)))
            if owner:
                try:
                    if header:
                        base = prepared(path, 'cover' if fit == 'contain' else fit, centering, False)
                        im = cards1.header_image(base)
                    else:
                        with Image.open(path) as raw_im:
                            im = to_aspect(raw_im.convert('RGBA'), cards1.ART[0] / cards1.ART[1], fit, centering)
                    future.set_result(im)
                except BaseException as ex:
                    future.set_exception(ex)
                    raise
            return future.result()

        def run_one(t):
            cid_s, cname, fit, slot_label, na, dst, ipath, isha, centering = t
            key = hashlib.sha1('\0'.join([
                FIT_CACHE_VER, CUSTOM_VER, 'customcard', na, dst['h'], str(dst['l']), self._base_sig(dst), isha, fit, repr(centering),
            ] + (['grow'] if self.allow_grow else [])).encode()).hexdigest()
            hit = self._cache_get(key)
            if hit is not None:
                return t, hit
            notes = []
            try:
                data_a = self._read_orig(dst)
                if not data_a:
                    return t, (None, [f'自定义卡面 {cname}：读不到原包 {short(na)}'], {'skipped': 1})
                im = prepared(ipath, fit, centering, na.startswith('Card/Header/'))
                fit = 'stretch'
                with memuse.gate.room(0.4, check=self._cancel_point):
                    fitted = self._fit_custom_card_bundle(data_a, im, fit, dst['l'], centering, na, notes)
                res = (fitted, notes, {} if fitted is not None else {'too_big': 1})
                if fitted is None:
                    notes.append(f'自定义卡面 {cname}：{short(na)} 放不进原文件，跳过')
                self._cache_put(key, res)
                return t, res
            except Exception as ex:
                return t, (None, [f'自定义卡面 {cname}：{short(na)} 失败（{ex}）'], {'failed': 1})

        if progress:
            progress(max(0, total - 1), total, f'正在生成 {len(cc)} 张自定义卡面…')
        workers = min(4, max(1, len(tasks)))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for t, (fitted, notes, add) in _bounded_results(ex, run_one, tasks, workers * 2, self._cancel_point):
                cid_s, cname, fit, slot_label, na, dst, *_ = t
                if fitted is None:
                    if add.get('failed') or add.get('too_big'):
                        self._note_failed(f'customcard:{cid_s}', notes[-1] if notes else short(na))
                    self._inc_note_skip(f'customcard:{cid_s}')
                report.extend(notes)
                for sk, v in add.items():
                    stats[sk] = stats.get(sk, 0) + v
                if fitted is not None:
                    files[dst['h']] = (na, xor_file(fitted, dst['e']))
                    groups[dst['h']] = f'customcard:{cid_s}'
                    done_cards[cid_s] = (cname, done_cards.get(cid_s, (cname, 0))[1] + 1)
        for cid_s, (cname, cnt) in done_cards.items():
            report.append(f'自定义卡面：{cname} 已替换 {cnt} 个贴图包')
