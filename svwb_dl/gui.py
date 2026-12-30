"""影之诗资源下载工具的窗口。"""
import collections
import ctypes
import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

from . import VERSION, engine, locate
from .engine import GB, MB

TITLE = '影之诗资源下载工具'
BG, PANEL, LINE, FG, DIM = '#14161c', '#1d2029', '#2c303c', '#eceef4', '#949bad'
GOLD, GREEN, RED, INK = '#e0b866', '#6fca8f', '#ee7d72', '#1b1509'
FONT = 'Microsoft YaHei UI'
MAX_THREADS = 96
CONFIG = os.path.join(engine.APP_DIR, 'config.json')
HOWTO = '空闲时每 10 分钟自动查询官方清单，也可以点「重新检查」。'


def load_config():
    try:
        with open(CONFIG, encoding='utf-8') as fp:
            cfg = json.load(fp)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        os.makedirs(engine.APP_DIR, exist_ok=True)
        with open(CONFIG, 'w', encoding='utf-8') as fp:
            json.dump(cfg, fp, ensure_ascii=False)
    except OSError:
        pass                                 # 设置存不下来不影响使用


def fmt_time(s):
    s = int(s)
    return f'{s // 3600} 小时 {s % 3600 // 60} 分' if s >= 3600 else f'{s // 60} 分 {s % 60:02d} 秒'


def fmt_size(n):
    if n < MB:
        return f'{n / 1024:.1f} KB' if n >= 1024 else f'{n} B'
    return f'{n / GB:.2f} GB' if n >= GB else f'{n / MB:.1f} MB'


def fmt_done(done, total):
    unit, name = (GB, 'GB') if total >= GB else (MB, 'MB')
    return f'{done / unit:.2f} / {total / unit:.2f} {name}' if unit == GB else f'{done / unit:.1f} / {total / unit:.1f} {name}'


def keep_awake(on):
    """下载和装入期间不让电脑自动睡眠（屏幕照常会关）。"""
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


class App:
    def __init__(self, root, auto=False):
        self.root, self.auto = root, auto    # auto：用管理员身份重开的，检查完直接接着下载
        self.cfg = load_config()
        self.game = ''
        self.plan = self.e = self.ins = None
        self.phase, self.problem, self.need_admin = 'find', '', False
        self.closing = self.auto_retry = False
        self.next_check = self.next_stat = 0
        self.local_only = self.repairing = False
        self.speed, self.awake = 0.0, False
        self.build()
        root.protocol('WM_DELETE_WINDOW', self.close)
        if '--game' in sys.argv and sys.argv.index('--game') + 1 < len(sys.argv):
            preferred = sys.argv[sys.argv.index('--game') + 1]
            if locate.kind(preferred) == 'cn':
                self.game = locate.game_root(preferred)
        self.check(repair=auto and '--repair' in sys.argv) if self.game else self.search()
        self.tick()

    # ------------------------------------------------------------ 界面
    def build(self):
        r = self.root
        k = r.winfo_fpixels('1i') / 96
        self.px = px = lambda v: int(v * k)
        self.W = px(600)
        r.title(f'{TITLE}  v{VERSION}')
        r.configure(bg=BG)
        r.resizable(False, False)
        base = getattr(sys, '_MEIPASS', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
        try:
            r.iconbitmap(os.path.join(base, 'app_icon.ico'))
        except tk.TclError:
            pass                             # 图标只影响外观
        f = tk.Frame(r, bg=BG, padx=px(24), pady=px(20))
        f.pack()

        place = tk.Frame(f, bg=PANEL, padx=px(12), pady=px(8))
        place.pack(fill='x', pady=(0, px(14)))
        self.pick_btn = self.button(place, '更换', self.pick)
        self.pick_btn.pack(side='right')
        self.repair_btn = self.button(place, '检查并修复', self.repair, GOLD, INK)
        self.repair_btn.pack(side='right', padx=px(8))
        tk.Label(place, bg=PANEL, fg=DIM, font=(FONT, 9), text='游戏位置').pack(anchor='w')
        self.where = tk.Label(place, bg=PANEL, fg=FG, font=(FONT, 10), anchor='w', justify='left', wraplength=px(360))
        self.where.pack(anchor='w')

        top = tk.Frame(f, bg=BG)
        top.pack(fill='x')
        self.pct = tk.Label(top, bg=BG, fg=GOLD, font=(FONT, 32, 'bold'))
        self.pct.pack(side='left')
        right = tk.Frame(top, bg=BG)
        right.pack(side='right', anchor='e')
        self.state = tk.Label(right, bg=BG, fg=FG, font=(FONT, 13, 'bold'))
        self.state.pack(anchor='e')
        self.sub = tk.Label(right, bg=BG, fg=DIM, font=(FONT, 10))
        self.sub.pack(anchor='e')

        self.bar = tk.Canvas(f, width=self.W, height=px(14), bg=PANEL, highlightthickness=0)
        self.bar.pack(pady=(px(8), px(12)))
        grid = tk.Frame(f, bg=BG)
        grid.pack(fill='x')
        self.val = {}
        for i, name in enumerate(('当前速度', '已完成', '文件数', '重试 / 失败')):
            c = tk.Frame(grid, bg=PANEL, padx=px(12), pady=px(8))
            c.grid(row=0, column=i, sticky='nsew', padx=(0 if i == 0 else px(4), 0 if i == 3 else px(4)))
            grid.columnconfigure(i, weight=1, uniform='c')
            tk.Label(c, bg=PANEL, fg=DIM, font=(FONT, 9), text=name).pack(anchor='w')
            self.val[name] = tk.Label(c, bg=PANEL, fg=FG, font=(FONT, 11, 'bold'), text='-')
            self.val[name].pack(anchor='w')
        self.graph = tk.Canvas(f, width=self.W, height=px(100), bg=PANEL, highlightthickness=0)
        self.graph.pack(pady=(px(12), px(10)))
        self.info = tk.Label(f, bg=BG, fg=DIM, font=(FONT, 10), anchor='nw', justify='left', wraplength=self.W, height=4)
        self.info.pack(fill='x')

        row = tk.Frame(f, bg=BG)
        row.pack(fill='x', pady=(px(8), 0))
        self.main = self.button(row, '开始下载', self.press, GOLD, INK)
        self.main.pack(side='left')
        self.again = self.button(row, '重新检查', self.recheck)
        self.again.pack(side='left', padx=px(8))
        self.details = self.button(row, '文件明细', self.show_files)
        self.details.pack(side='left')
        self.tbtn = {}
        for n in (96, 64, 32):
            self.tbtn[n] = self.button(row, str(n), lambda n=n: self.set_threads(n))
            self.tbtn[n].pack(side='right', padx=(px(4), 0))
        tk.Label(row, bg=BG, fg=DIM, font=(FONT, 10), text='同时下载').pack(side='right')
        self.set_threads(self.cfg.get('threads') if self.cfg.get('threads') in self.tbtn else MAX_THREADS)
        self.reset_meter()

    def button(self, parent, text, cmd, bg=LINE, fg=FG):
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=bg, activeforeground=fg, disabledforeground='#6b7183',
                         relief='flat', bd=0, font=(FONT, 10), padx=self.px(14), pady=self.px(5), cursor='hand2')

    def set_threads(self, n):
        self.threads = n
        if self.e:
            self.e.limit_threads = n
        for k, b in self.tbtn.items():
            b.configure(bg=GOLD if k == n else LINE, fg=INK if k == n else FG)
        if self.cfg.get('threads') != n:
            self.cfg['threads'] = n
            save_config(self.cfg)

    # ------------------------------------------------------------ 动作
    def job(self, fn, then):
        """在后台线程里做 fn，结果交给界面线程里的 then。"""
        box = []

        def work():
            try:
                box.append((fn(), None))
            except Exception as ex:          # 出错显示在窗口里
                engine.log(f'出错：{type(ex).__name__} {ex}')
                box.append((None, ex))

        def poll():
            if self.closing:
                return
            if box:
                then(*box[0])
            else:
                self.root.after(100, poll)
        threading.Thread(target=work, daemon=True).start()
        poll()

    def fail(self, ex):
        self.need_admin = isinstance(ex, engine.NeedAdmin) and not locate.is_admin()
        self.problem = str(ex) or type(ex).__name__
        self.phase = 'problem'

    def search(self):
        self.phase = 'find'

        def then(res, ex):
            if ex:
                self.fail(ex)
                return
            found, self.intl = res
            if found:
                self.game = found[0]
                self.check()
            else:
                self.phase = 'none'
        self.job(lambda: locate.locate(self.cfg.get('game'), stop=lambda: self.closing), then)

    def pick(self):
        d = filedialog.askdirectory(parent=self.root, title='选择影之诗的安装文件夹', initialdir=self.game or None)
        if not d:
            return
        k = locate.kind(d)
        if k != 'cn':
            messagebox.showwarning('没有找到游戏', '这是国际服，本工具只支持国服电脑版。' if k == 'intl' else
                                   '这个文件夹里没有找到影之诗的资源。\n\n请选游戏的安装文件夹，也就是里面有一个「…_Data」文件夹的那一层。'
                                   '刚装好的游戏要先启动一次。', parent=self.root)
            return
        self.game = self.cfg['game'] = os.path.normpath(locate.game_root(d))
        save_config(self.cfg)
        self.check()

    def show_files(self):
        p = self.plan
        if not p or not p.rows:
            return
        win = tk.Toplevel(self.root)
        win.title(f'待处理文件 · {len(p.rows)} 个 · {fmt_size(p.total)}')
        scroll = tk.Scrollbar(win)
        scroll.pack(side='right', fill='y')
        box = tk.Text(win, bg=PANEL, fg=FG, font=(FONT, 10), width=105, height=26,
                      padx=12, pady=10, yscrollcommand=scroll.set)
        scroll.config(command=box.yview)
        box.pack(fill='both', expand=True)
        box.insert('end', '\n'.join(f'{p.reasons[r[0]]}   {fmt_size(r[2])}    {r[0]}'
                                    + ('（已缓存，待核对）' if r[1] in p.cached else '') for r in p.rows))
        box.configure(state='disabled')

    def repair(self):
        if not self.game or self.phase in ('find', 'check', 'prepare', 'run'):
            return
        try:
            running = locate.running(self.game)
        except OSError as ex:
            messagebox.showwarning('检查并修复', str(ex), parent=self.root)
            return
        if running:
            messagebox.showinfo('检查并修复', '请先退出游戏，再检查并修复。', parent=self.root)
            return
        self.check(repair=True)

    def check(self, online=True, repair=False):
        self.phase, self.plan, self.e, self.ins, self.auto_retry = 'check', None, None, None, False
        self.local_only = not online
        self.repairing = repair
        self.scanned = (0, 0)
        game = self.game

        def then(plan, ex):
            self.next_check = time.monotonic() + 600
            if ex:
                self.auto = False
                self.fail(ex)
                if isinstance(ex, engine.ManifestError) and not repair:
                    self.phase = 'offline'
            else:
                self.plan = plan
                if repair and plan.uncertain:
                    names = [r[0] for r in plan.rows if r[1] in plan.uncertain]
                    names_text = '\n'.join(names[:5]) + ('\n…' if len(names) > 5 else '')
                    if not messagebox.askyesno('是否同时恢复这些文件？',
                            f'{len(names)} 个文件校验不符，可能是第三方 Mod。\n{names_text}\n\n'
                            '选「是」会备份并恢复成官方文件。选「否」保留这些文件，只修复明确损坏或缺失的资源。',
                            default='no', parent=self.root):
                        plan.rows = [r for r in plan.rows if r[1] not in plan.uncertain]
                        plan.skipped += len(names)
                        plan.summarize()
                self.phase = 'ready' if plan.rows else 'nothing'
                resume, self.auto = self.auto, False
                if plan.rows and (resume or repair):
                    self.begin()

        def progress(n, total):
            if self.closing:
                raise engine.Problem('已取消')
            self.scanned = (n, total)

        def work():
            plan = engine.Plan(game, online=online, repair_progress=progress if repair else None)
            if online and not repair:
                engine.drop_stale(plan)
            return plan
        self.job(work, then)

    def recheck(self):
        self.check() if self.game else self.search()

    def begin(self):
        self.phase = 'prepare'

        def then(e, ex):
            if ex:
                self.fail(ex)
                return
            self.e, self.ins = e, engine.Installer(self.plan, e.good)
            self.reset_meter()
            self.phase = 'run'
            e.start(MAX_THREADS)
        self.job(lambda: engine.Engine(self.plan, self.threads), then)

    def press(self):
        """主按钮：做什么看现在到了哪一步。"""
        if self.phase == 'none':
            self.pick()
        elif self.phase == 'offline':
            self.check(online=False)
        elif self.phase == 'ready':
            self.begin()
        elif self.phase == 'problem':
            if not self.need_admin:
                self.repair() if self.repairing else self.recheck()
            elif self.game:
                release_single()
                if locate.relaunch_as_admin(self.game, self.repairing):
                    self.closing = True
                    self.root.destroy()
                else:
                    take_single()
        elif self.phase == 'done':
            if self.ins.left and self.plan.repair:
                self.repair()
            else:
                self.recheck() if self.ins.preloaded or self.ins.left else self.close()
        elif self.phase == 'run':
            if self.ins.error:
                if self.plan.repair:
                    self.check(repair=True)
                elif self.ins.recheck_needed:
                    self.recheck()
                else:
                    self.ins.start()
            elif self.e.paused.is_set():
                self.e.streak, self.e.note = 0, ''
                self.e.paused.clear()
            else:
                self.e.paused.set()

    def close(self):
        if self.phase == 'run':
            if self.ins.busy and self.ins.stage:
                messagebox.showinfo('正在装入', '正在装进游戏，很快就好，请先不要关闭。', parent=self.root)
                return
            text = ('资源已经下完，还没有装进游戏。' if self.e.finished() else '还没有下完。') + '已经下好的文件会保留，下次打开接着用。\n\n现在退出吗？'
            if not messagebox.askokcancel('退出', text, parent=self.root):
                return
            self.e.stopping.set()
            self.ins.stopping = True
        self.closing = True
        self.root.destroy()

    # ------------------------------------------------------------ 刷新
    def reset_meter(self):
        self.hist = collections.deque([0.0] * 120, maxlen=120)
        self.win = collections.deque([(time.time(), 0)], maxlen=21)       # 最近 10 秒，算平均速度
        self.t0 = time.time()

    def meter(self):
        now, net = time.time(), self.e.net
        t1, n1 = self.win[-1]
        self.hist.append(max(0, (net - n1) / MB / max(0.05, now - t1)))
        self.win.append((now, net))
        t0, n0 = self.win[0]
        self.e.rate = (net - n0) / max(0.5, now - t0)
        self.speed = self.e.rate / MB

    def draw(self, frac, color):
        self.bar.delete('all')
        self.bar.create_rectangle(0, 0, int(self.W * frac), self.px(14), fill=color, width=0)
        g, h, w = self.graph, self.px(100), self.W
        g.delete('all')
        top = max(1.0, max(self.hist) * 1.2)
        for q in (0.25, 0.5, 0.75):
            g.create_line(0, h * q, w, h * q, fill=LINE)
        pts = [(w * i / (len(self.hist) - 1), h - h * v / top) for i, v in enumerate(self.hist)]
        g.create_polygon([(0, h), *pts, (w, h)], fill='#3a3323', outline='')
        g.create_line(pts, fill=GOLD, width=self.px(2))
        g.create_text(self.px(8), self.px(6), anchor='nw', fill=DIM, font=(FONT, 8), text=f'最近 1 分钟，最高 {max(self.hist):.1f} MB/s')

    def step(self):
        """下载阶段每次刷新时推进：失败的自动再来一轮，下完就自动装入。"""
        e, ins = self.e, self.ins
        self.meter()
        if not e.finished():
            return
        if e.failed and not self.auto_retry:
            self.auto_retry = True
            e.retry_failed()
            e.start(MAX_THREADS)
        elif not ins.busy and not ins.ok and not ins.error:
            ins.start()
        elif ins.ok:
            self.next_check = time.monotonic() + 600
            try:
                self.plan.stamp = engine.stamp(self.plan.meta)
            except OSError:
                pass  # 索引正在切换，保留原时间供后续检查
            self.phase = 'done'

    def view(self):
        """(百分比, 状态, 副标题, 颜色, 说明, 主按钮文字；没有按钮时为空)"""
        p, e, ins = self.plan, self.e, self.ins
        if self.phase == 'find':
            return '', '正在找游戏', '', FG, '正在自动查找影之诗的安装位置，一般几秒就好；装在很深的文件夹里时可能要一分多钟。', ''
        if self.phase == 'none':
            more = '找到的是国际服，本工具只支持国服电脑版。\n' if self.intl else ''
            return '', '没有找到游戏', '', RED, more + '点「选择文件夹」，选影之诗的安装文件夹（里面有一个「…_Data」文件夹的那一层）。刚装好的游戏要先启动一次。', '选择文件夹'
        if self.phase == 'check' and self.repairing:
            n, total = self.scanned
            return (f'{n / total:.1%}' if total else '', '正在校验游戏资源', f'{n} / {total}' if total else '正在查询官方清单',
                    FG, '逐个检查已安装的同版资源，跳过工具箱换皮。发现损坏后自动下载并修复。请勿启动游戏或进行替换。', '')
        if self.phase in ('check', 'prepare'):
            return '', ('正在检查本地索引' if self.local_only else '正在查询国服官方清单') if self.phase == 'check' else '正在准备', '', FG, ' ', ''
        if self.phase == 'offline':
            return '', '暂时无法确认更新', '', RED, self.problem[:105] + '\n点「重新检查」重试。仅检查本地无法发现新版本。', '仅查本地'
        if self.phase == 'problem':
            return '', '出了点问题', '', RED, self.problem, '用管理员身份重开' if self.need_admin else '重试'
        code = f'另有 {p.code} 个游戏代码文件由游戏自行更新。' if p.code else ''
        source = '国服官方清单' if p.online else '仅本地索引，未查询官方'
        if self.phase == 'nothing':
            if getattr(p, 'repair', False):
                return ('100%', '检查完成', f'已检查 {p.checked} 个文件，跳过 {p.skipped} 个', GREEN,
                        '没有需要自动修复的文件。换皮、保留的 Mod 和版本不一致的资源不会更改。', '')
            return '100%', '没有要下载的资源', source, GREEN, (code + '\n' if code else '') + HOWTO, ''
        if self.phase == 'ready':
            counts = ' · '.join(f'{k} {p.counts[k]}' for k in ('新增', '更新', '补缺'))
            if p.cached:
                counts += f' · 已缓存 {len(p.cached)}'
            if getattr(p, 'resuming', None):
                counts += f'（其中 {len(p.resuming)} 个已校验，待登记）'
            return '0.0%', f'发现 {len(p.rows)} 个文件', source + ' · ' + fmt_size(p.total), GOLD, (
                counts + '\n已下载的会先核对，未同步到游戏索引的文件会保留为预下载。\n' + code), (
                '核对并装入' if len(p.cached) == len(p.rows) else '开始下载')
        pct = f'{int(e.done_bytes / p.total * 1000) / 10:.1f}%'
        if self.phase == 'done':
            if ins.left:
                why = f'最近一次出错：{e.last_error[:60]}\n' if e.last_error else ''
                if ins.preloaded:
                    state = f'已预下载 {ins.preloaded} 个，已装入 {ins.installed} 个，还差 {ins.left} 个'
                elif ins.installed:
                    state = f'已装入 {ins.installed} 个，还差 {ins.left} 个'
                else:
                    state = f'{ins.left} 个文件都没下成'
                return (pct, state, '资源还不完整', RED,
                        why + '检查网络或加速器后点「重新检查」再下，也可以交给游戏自己下载。\n' + code, '重新检查')
            if getattr(p, 'repair', False):
                backup = f'原文件备份在 {ins.repair_backup}' if os.path.isdir(ins.repair_backup) else ''
                return pct, f'已修复 {ins.installed} 个文件', f'已检查 {p.checked} 个，跳过 {p.skipped} 个', GREEN, backup, '完成'
            if ins.preloaded:
                return pct, f'已预下载 {ins.preloaded} 个文件', '等待游戏同步索引', GOLD, (
                    f'已装入 {ins.installed} 个。请启动游戏，等出现资源下载进度后退出。\n'
                    '点「重新检查」，再点「核对并装入」，校验通过的文件不会重复下载。'), '重新检查'
            note = f'装入了 {ins.installed} 个文件。' if ins.installed else ''
            if getattr(ins, 'repair_backup', ''):
                note += f'\n原文件备份在 {ins.repair_backup}'
            return pct, '已装进游戏' if ins.installed else '资源已经齐了', '可以启动游戏了', GREEN, note + code, '完成'
        if ins.error and getattr(p, 'repair', False):
            return pct, '未完成修复', '请退出游戏后重新检查', RED, ins.error, '重新检查'
        if ins.error:
            return pct, '没能装进游戏', '下好的文件还在', RED, ins.error, '重新检查' if ins.recheck_needed else '重试'
        if ins.waiting and e.failed:
            return pct, '等待游戏退出', '部分下载失败', RED, '退出游戏后会先装入已下载的文件，剩余文件可重新检查。', ''
        if ins.waiting:
            return pct, '等待游戏退出', '退出后自动装入', GOLD, '资源已经全部下好。请退出影之诗，退出后会自动装进游戏。', ''
        if e.finished() and getattr(p, 'repair', False):
            return pct, '正在修复文件', f'{ins.n} / {ins.total}', GOLD, '正在校验并替换损坏资源，请勿启动游戏或关闭窗口。', ''
        if e.finished():
            sub = f'{ins.n} / {ins.total}' if ins.stage == '正在移动文件' else ''
            return pct, ins.stage or '正在装入', sub, GREEN, '正在装进游戏，请先不要启动游戏。', ''
        if e.paused.is_set():
            return pct, '已暂停', '', DIM, e.note or '点「继续」接着下载。', '继续'
        eta = f'大约还要 {fmt_time((p.total - e.done_bytes) / MB / self.speed)}' if self.speed > 0.05 and time.time() - self.t0 > 6 else '正在估算剩余时间'
        if e.check:
            eta = '正在核对上次下好的文件'
        cur = e.current if len(e.current) < 60 else '…' + e.current[-58:]
        err = f'\n最近一次出错（会自动重试）：{e.last_error[:60]}' if e.last_error else ''
        return pct, '正在下载', eta, FG, (f'正在下：{cur}' if cur else '正在连接服务器') + err, '暂停'

    def tick(self):
        if self.closing:
            return
        now = time.monotonic()
        if self.phase in ('ready', 'nothing', 'offline', 'done') and not getattr(self.plan, 'repair', False) and now >= self.next_stat:
            self.next_stat = now + 3
            changed = False
            if self.plan:
                try:
                    changed = (engine.stamp(self.plan.meta) != self.plan.stamp
                               and not engine.journal_busy(self.plan.meta) and not locate.running(self.game))
                except OSError:
                    pass  # 游戏正在更换索引，下一次再检查
            if now >= self.next_check or changed:
                self.check()
        if self.phase == 'run':
            self.step()
        pct, state, sub, color, info, main = self.view()
        good = self.phase == 'nothing' or (self.phase == 'done' and not self.ins.left and not self.ins.preloaded)
        self.pct.configure(text=pct or ' ', fg=GREEN if good else GOLD)
        self.state.configure(text=state, fg=color)
        self.sub.configure(text=sub or ' ')
        self.info.configure(text=info)
        self.where.configure(text=self.game or ('没有找到' if self.phase == 'none' else '正在查找…'))
        busy = self.phase in ('find', 'check', 'prepare', 'run')
        self.repair_btn.configure(state='normal' if self.game and not busy else 'disabled')
        self.main.configure(text=main or '开始下载', state='normal' if main else 'disabled', bg=GOLD if main else LINE)
        for b in (self.pick_btn, self.again):
            b.configure(state='disabled' if busy else 'normal')
        self.details.configure(state='normal' if self.plan and self.plan.rows and self.phase == 'ready' else 'disabled')
        p, e = self.plan, self.e
        done, n, total, size = (e.done_bytes, e.done_n, e.total, len(e.rows)) if e else (0, 0, p.total if p else 0, len(p.rows) if p else 0)
        self.val['当前速度'].configure(text=f'{self.speed:.1f} MB/s' if self.phase == 'run' and not e.finished() else '-')
        self.val['已完成'].configure(text=fmt_done(done, total) if total else '-')
        self.val['文件数'].configure(text=f'{n} / {size}' if size else '-')
        self.val['重试 / 失败'].configure(text=f'{e.retries} / {len(e.failed)}' if e else '-', fg=RED if e and e.failed else FG)
        frac = done / total if total else (1 if self.phase == 'nothing' else 0)
        self.draw(frac, GREEN if good else GOLD)
        if (self.phase == 'run') != self.awake:
            self.awake = self.phase == 'run'
            keep_awake(self.awake)
        self.root.after(500, self.tick)


_single = None


def take_single():
    """只允许开一个：两个同时下会互相改对方的临时文件。"""
    global _single
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    _single = k.CreateMutexW(None, False, 'SVWBDownloader_single')
    return ctypes.get_last_error() != 183


def release_single():
    global _single
    if _single:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(_single))
        _single = None


def selftest(out):
    """打包后的检查：找游戏、读索引、连一次资源服务器，结果写进 out。不下载、不改任何文件。"""
    import http.client
    import ssl
    import certifi
    from svwb_skinswap import remote
    res = {'version': VERSION, 'found': locate.locate()}
    try:
        plans = [engine.Plan(g, online=True) for g in res['found'][0]]
        res['missing'] = [len(p.rows) for p in plans]
        if not plans:
            res['official'] = len(engine.manifest.fetch()[0])
        res['endpoint'] = remote.endpoint(engine.APP_DIR)
        ctx = ssl.create_default_context(cafile=certifi.where())
        con = http.client.HTTPSConnection(res['endpoint'].split('/')[2], timeout=15, context=ctx)
        con.request('HEAD', '/')
        res['status'] = con.getresponse().status
        root = tk.Tk()
        root.withdraw()
        res['tk'] = root.tk.call('info', 'patchlevel')
        if plans:
            app = App.__new__(App)
            app.phase = 'ready' if plans[0].rows else 'nothing'
            app.plan, app.e, app.ins = plans[0], None, None
            res['result'] = app.view()[1:3]
        root.destroy()
        res['ok'] = True
    except Exception as ex:                  # 写进结果文件
        res['error'] = f'{type(ex).__name__}: {ex}'
    with open(out, 'w', encoding='utf-8') as fp:
        json.dump(res, fp, ensure_ascii=False)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--selftest':
        selftest(sys.argv[2])
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    if not take_single():
        user = ctypes.windll.user32
        user.FindWindowW.restype = ctypes.c_void_p
        hwnd = user.FindWindowW(None, f'{TITLE}  v{VERSION}')
        if hwnd:
            handle = ctypes.c_void_p(hwnd)
            if user.IsIconic(handle):
                user.ShowWindow(handle, 9)
            user.SetForegroundWindow(handle)
        else:
            user.MessageBoxW(None, '下载工具已经开着了。', TITLE, 0x40)
        return
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)          # 低于正常，不抢别的程序
    root = tk.Tk()
    App(root, '--elevated' in sys.argv)
    root.mainloop()
