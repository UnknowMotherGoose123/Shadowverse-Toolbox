# -*- coding: utf-8 -*-
"""内存占用的自测（2026-12-20：出现过占满 50 GB 内存，原因是导入 Mod 时把整个文件夹读进内存）。

python tools/test_memory.py
不读游戏文件；只在系统临时目录下 svwb_ 开头的文件夹里读写，用完删掉。有问题时退出码为 1。
"""
import gc
import http.client
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.stdout.reconfigure(encoding='utf-8')
from svwb_skinswap import cardtracker, checkup, core, memuse as M, server, thirdmod  # noqa: E402

TMP = tempfile.mkdtemp(prefix='svwb_mem_')
BAD = []


def ok(name, cond):
    print(('✓ ' if cond else '✗ ') + name, flush=True)
    if not cond:
        BAD.append(name)


def new(name):
    d = os.path.join(TMP, name)
    os.makedirs(d, exist_ok=True)
    return d


def big(path, size):
    """稀疏的大文件：不真的占硬盘。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, 'wb').close()
    if os.name == 'nt':
        import subprocess
        subprocess.run(['fsutil', 'sparse', 'setflag', path], capture_output=True)
    with open(path, 'r+b') as fp:
        fp.truncate(size)


class Peak:
    """这段时间里本进程内存最多涨了多少 MB。"""

    @staticmethod
    def now():
        import ctypes
        from ctypes import wintypes as w

        class C(ctypes.Structure):
            _fields_ = [('cb', w.DWORD), ('pf', w.DWORD)] + [(f'f{i}', ctypes.c_size_t) for i in range(8)] + [('priv', ctypes.c_size_t)]
        c = C()
        c.cb = ctypes.sizeof(C)
        k = ctypes.WinDLL('kernel32')
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, w.DWORD]
        k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return c.priv >> 20

    def __enter__(self):
        gc.collect()
        self.base = self.top = self.now()
        self.stop = False
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()
        return self

    def _run(self):
        while not self.stop:
            self.top = max(self.top, self.now())
            time.sleep(0.005)

    def __exit__(self, *a):
        self.stop = True
        self.t.join()
        self.mb = self.top - self.base


def test_import():
    h = 'A' * 26
    rows = {'Prefabs/LeaderSkin/class_101111': {'n': 'Prefabs/LeaderSkin/class_101111', 'h': h, 'l': 10, 'e': 5, 'c': 0}}
    imp = lambda src, **k: thirdmod.scan_and_import(src, new('mods'), rows, core.ASSET_ANY, core.categorize, **k)

    def why(src, **k):
        try:
            imp(src, **k)
            return '导入成功'
        except ValueError as ex:
            return str(ex)
    game = new('game')
    pers = os.path.join(game, 'X_Data', 'Persistent')
    big(os.path.join(pers, 'dat', 'AA', h), 1000)
    ok('选到游戏目录：马上说明选错了', all('游戏自己的文件夹' in why(p, game_dirs=[pers]) for p in (game, TMP, pers, os.path.join(pers, 'dat', 'AA'))))
    mod = os.path.join(game, '我的Mod')
    big(os.path.join(mod, 'x.bundle'), 1000)
    ok('Mod 放在游戏安装目录里别的地方：照常扫描', '没有识别出' in why(mod, game_dirs=[pers]))
    d = new('videos')                                     # 一堆和 Mod 无关的大文件：共 3 GB
    for i in range(3):
        big(os.path.join(d, f'v{i}.mkv'), 1 << 30)
    with Peak() as p:
        msg = why(d)
    ok(f'文件夹里有 3 GB 无关文件：内存只多占 {p.mb} MB', p.mb < 60 and '没有识别出' in msg)
    d = new('huge')
    for i in range(7):
        f = os.path.join(d, f'b{i}.bundle')
        big(f, 1 << 30)
        with open(f, 'r+b') as fp:
            fp.write(b'UnityFS')
    with Peak() as p:
        msg = why(d)
    ok(f'7 GB 游戏资源：不读内容就说明太大（多占 {p.mb} MB）', p.mb < 60 and '太大' in msg)
    ok('失败以后不留临时文件夹', not os.listdir(new('mods')))


def test_logs():
    p = os.path.join(TMP, 'Player.log')
    big(p, 2 << 30)
    with open(p, 'ab') as fp:
        fp.write(b'\nlast line\n')
    with Peak() as m:
        tail = M.read_tail(p, 1 << 20)
        res = checkup.LogScanner().scan_file(p)
    ok(f'2 GB 的游戏日志只读末尾（多占 {m.mb} MB）', res is not None and len(tail) == 1 << 20 and tail.endswith(b'last line\n') and m.mb < 400)
    q = os.path.join(TMP, 'Track.log')
    with open(q, 'wb') as fp:
        fp.write(b''.join(b'line %d\n' % i for i in range(20000)))
    got = []

    class L(cardtracker.Live):
        CHUNK = 1000

        def feed(self, text):
            got.append(text)
    live = L.__new__(L)
    live.pos, live.key, live.rev = 0, None, 0
    live.reset = lambda: None
    fn = next(n for n in ('poll', 'update', 'read', 'refresh') if hasattr(L, n))
    getattr(live, fn)(q)
    with open(q, 'rb') as fp:
        ok('记牌器分段读日志：一行不少、顺序不变', ''.join(got).encode() == fp.read())


def test_spool():
    d = os.path.join(TMP, 'spool')
    f = M.Files(d)
    src = {str(i): os.urandom(8 << 20) for i in range(40)}
    for k, v in src.items():
        f[k] = ('n' + k, v)
    ok('待写的结果超过 192 MB 就放到硬盘', len(os.listdir(d)) == 16)
    ok('取回来和原来一样', all(M.data(f[k][1]) == v and len(f[k][1]) == len(v) for k, v in src.items()))
    del f
    gc.collect()
    ok('用完自动删掉', not os.listdir(d))
    open(os.path.join(d, 'spool_old'), 'w').close()
    M.wipe(d)
    ok('上次没删干净的会清掉', not os.listdir(d))
    p = os.path.join(TMP, 'notdir')
    open(p, 'w').close()
    s, x = M.Spool(p), os.urandom(1 << 20)
    s.KEEP = 0
    ok('硬盘写不了时留在内存里，不出错', s.hold(x) is x)
    from unittest.mock import patch
    s = M.Spool(d, elastic=True)
    s.used = s.KEEP
    with patch.object(M, 'free_gb', return_value=M.gate.RESERVE + 8):
        ok('只有 Windows 前台替换在余量充足时扩大暂存空间', (s.hold(x) is x) == (os.name == 'nt'))
        s.used = 512 << 20
        ok('内存充足也有上限', isinstance(s.hold(x), M._Disk))
    s.used = s.KEEP
    for free in (None, M.gate.RESERVE + 1):
        with patch.object(M, 'free_gb', return_value=free):
            ok('内存余量不足或未知时恢复磁盘暂存', isinstance(s.hold(x), M._Disk))


def test_gate():
    real = M.free_gb
    try:
        for free, most in ((3.0, 1), (4.0, 2), (0.1, 1), (None, 6)):
            M.free_gb = lambda free=free: free
            g, now, lk = M.Gate(reserve=1.0), [0, 0], threading.Lock()

            def w():
                with g.room(1.4):
                    with lk:
                        now[0] += 1
                        now[1] = max(now)
                    time.sleep(0.05)
                    with lk:
                        now[0] -= 1
            ts = [threading.Thread(target=w, daemon=True) for _ in range(6)]
            [t.start() for t in ts]
            [t.join(20) for t in ts]
            ok(f'空闲 {free} GB：同时最多做 {now[1]} 个，都能做完', now[1] == most and not any(t.is_alive() for t in ts))
        M.free_gb = lambda: 0.1
        g = M.Gate(reserve=1.0)

        def stop():
            raise core.Cancelled()
        with g.room(1):
            try:
                with g.room(1, stop):
                    ok('排队时能取消', False)
            except core.Cancelled:
                ok('排队时能取消', True)
    finally:
        M.free_gb = real
    r, t = M.gate.RESERVE, M.free_gb(total=True) or 0
    ok(f'这台电脑 {t:.0f} GB 内存，始终给别的程序留 {r:.1f} GB', r >= 1 and r >= t * 0.15 - 0.01)


def test_cap():
    """总闸：超了只在这个进程里报内存不足，它开的子进程不受限。"""
    import subprocess
    code = ('import sys; sys.path.insert(0, %r)\nfrom svwb_skinswap import memuse as M\nimport subprocess\n'
            'assert M.cap_process(0.3) == 0.3\n'
            'try:\n    x = bytearray(600 << 20); print("没拦住")\nexcept MemoryError: print("拦住", end=" ")\n'
            'r = subprocess.run([sys.executable, "-c", "x = bytearray(600 << 20); print(len(x) >> 20)"], capture_output=True, text=True)\n'
            'print("子进程", r.stdout.strip())\n' % ROOT)
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8')
    ok('总闸：自己超了报内存不足，开出去的程序（游戏）不受限', r.stdout.split() == ['拦住', '子进程', '600'])


def test_images():
    """用户选的图片：普通大小和以前完全一样；像素特别多的先缩小，再大的说清楚原因。"""
    import io
    from PIL import Image

    def png(im, **k):
        b = io.BytesIO()
        im.save(b, **(k or {'format': 'PNG', 'compress_level': 1}))
        return b.getvalue()
    im = Image.effect_noise((900, 700), 60).convert('RGBA')
    raw = png(im)
    ok('普通图片：和直接打开一样', M.open_image(raw, 'RGB', 4096).tobytes() == Image.open(io.BytesIO(raw)).convert('RGB').tobytes())
    raw = png(Image.new('RGBA', (9000, 9000), (10, 200, 30, 255)))
    with Peak() as p:
        x = M.open_image(raw, 'RGBA', 2048)
    ok(f'8100 万像素的图（文件 {len(raw) >> 10} KB）先缩小再用（多占 {p.mb} MB）', x.size == (2250, 2250) and x.getpixel((5, 5)) == (10, 200, 30, 255) and p.mb < 450)
    raw = png(Image.new('1', (15000, 12000)))
    try:
        M.open_image(raw, 'RGB', 2048)
        ok('1.8 亿像素的图不收', False)
    except M.ImageTooBig as ex:
        ok('1.8 亿像素的图不收，并说明原因', '缩小' in str(ex))


def test_unitypy():
    import UnityPy
    seen, real = [], M.done
    M.done = seen.append
    try:
        try:
            UnityPy.load(b'UnityFS' + bytes(1000))
        except Exception:
            pass
    finally:
        M.done = real
    ok('读资源包会自动计入回收', seen == [3021])
    # 打开工具时不载入 UnityPy；之后不管从哪里第一次载入，工具的调整都要生效（手机版的诊断是直接 import 的）
    check = ("import sys; sys.path.insert(0, sys.argv[1]); from svwb_skinswap import server, texfit; first = 'UnityPy' in sys.modules; import UnityPy; "
             "from UnityPy.helpers import CompressionHelper as C; "
             "print(first, UnityPy.config.FALLBACK_UNITY_VERSION, hasattr(UnityPy.load, '_svwb_mem'), C.compress_lzma is texfit._compress_lzma_fast)")
    r = subprocess.run([sys.executable, '-c', check, ROOT], capture_output=True, text=True)
    ok('打开工具时不载入 UnityPy，第一次用到时载入并调整好', r.stdout.split() == ['False', '2022.3.0f1', 'True', 'True'])


def test_lazy():
    from PIL import Image
    from svwb_skinswap import classic as C
    ims = [Image.effect_noise((60 + i, 90), 80).convert('RGBA') for i in range(20)]
    live = [0, 0]

    def make(i):
        live[0] += 1
        return ims[i].copy()
    lz = [C._Lazy(im.size, lambda i=i: make(i)) for i, im in enumerate(ims)]
    a, b = C._tight_crop_frames(ims, (0, 0, 60, 90)), C._tight_crop_frames(lz, (0, 0, 60, 90))
    ok('赛马娘帧：用到才解，裁剪和缩放结果不变', a[1] == b[1] and live[0] == 20
       and all(C._scaled(x, 0.6, True).tobytes() == C._scaled(y, 0.6, True).get().tobytes() for x, y in zip(a[0], b[0])))


def test_upload():
    """手机版上传 Mod 压缩包：边收边写，后台拿到的内容和原文件一样，用完删掉。"""
    z = os.path.join(TMP, 'm.zip')
    with zipfile.ZipFile(z, 'w') as zf:
        zf.writestr('a.bundle', os.urandom(30 << 20))
    raw = open(z, 'rb').read()
    b = server.Backend.__new__(server.Backend)
    seen = {}

    def import_mod(body):
        seen.update(body, same=open(body['path'], 'rb').read() == raw)
        return {'imported': 'm_1'}
    b.__dict__.update(data_dir=new('data'), last_seen=0, bye_at=None, _require_game=lambda: None, import_mod=import_mod)
    srv = server.Server(('127.0.0.1', 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    saved = getattr(server.Handler, 'backend', None)
    server.Handler.backend = b

    def post(**h):
        c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=20)
        c.request('POST', '/api/mods/upload', raw, {'Content-Type': 'application/octet-stream', 'X-File-Name': urllib.parse.quote('我的 Mod.zip'), **h})
        try:
            return c.getresponse().status
        except OSError:
            return 0                                      # 没读请求体就断开了
        finally:
            c.close()
    try:
        ok('上传的压缩包原样交给导入，名字去掉 .zip', post(**{'X-SVWB': '1'}) == 200 and seen.get('same') and seen.get('name') == '我的 Mod')
        ok('临时文件用完删掉', not os.listdir(b.data_dir))
        seen.clear()
        ok('别的网站发来的不收', post() in (0, 403) and post(**{'X-SVWB': '1', 'Origin': 'http://evil.example'}) in (0, 400, 403) and not seen)
    finally:
        srv.shutdown()
        srv.server_close()
        server.Handler.backend = saved


def test_card_queue():
    from concurrent.futures import ThreadPoolExecutor
    from svwb_skinswap.core_custom_cards import _bounded_results
    sent = []

    def tasks():
        for i in range(500):
            sent.append(i)
            yield i

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = _bounded_results(pool, lambda n: n * 2, tasks(), 4, lambda: None)
        ok('卡图队列有上限，不会一次派发全部任务', next(results) == 0 and len(sent) == 4)
        ok('多线程仍按原顺序合并', list(results) == list(range(2, 1000, 2)))
        sent.clear()
        results = _bounded_results(pool, lambda n: n, tasks(), 4, lambda: None)
        next(results)
        results.close()
        ok('中途停止不继续提交卡图', len(sent) == 4)


try:
    test_card_queue()
    ok('数学库只开一个线程（不按核数预留内存）', os.environ.get('OPENBLAS_NUM_THREADS') == '1')
    for fn in (test_import, test_logs, test_spool, test_gate, test_cap, test_images, test_unitypy, test_lazy, test_upload):
        fn()
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print('ALL_MEMORY_TESTS_OK' if not BAD else f'有 {len(BAD)} 项不通过：{BAD}')
sys.exit(1 if BAD else 0)
