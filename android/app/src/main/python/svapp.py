"""手机版入口：在 App 进程里启动电脑版的本地界面服务（svwb_skinswap.server），App 用内置浏览器打开。

电脑版里只有 Windows 才有的部分，这里换成手机版的做法：
- 游戏文件读写：经 Shizuku 文件服务（svfs.ShizukuFS）；
- 游戏是否在运行：Shizuku 以 shell 身份执行 pidof；
- 游戏目录：自动扫描 Android/data 下的影之诗（国服 com.netease.yzs 优先，也认其它包名和双开用户），不用选；
- 不下载电脑版 exe；新版本有热更新包（只更新 Python 代码和网页，见 svwb_skinswap/hotpatch.py）时可以一键更新，
  装好后重启 App；需要完整安装包的更新只提示去 GitHub 下载新 APK。不打开资源管理器。
"""
import contextlib
import os
import re
import threading

from svmobile import GAME_DIR, GameFs, glist, gopen

PKG = 'com.netease.yzs'
PREFERRED_PORT = 47321
PKG_WORDS = re.compile(r'(?i)yzs|shadowverse')         # 不能只认 cygames：赛马娘的目录里也有 meta 和 dat

_started = {}
_current = {'pkg': PKG}


def _pkg_of(path):
    m = re.search(r'/(?:Android/data|data/user/\d+|data/data)/([^/]+)', str(path).replace('\\', '/'))
    return m.group(1) if m else PKG


def _running(*_a, **_k):
    return '影之诗' if GameFs.isRunning(_current['pkg']) else None


@contextlib.contextmanager
def _using_pkg(pkg):
    """检测“游戏是否在运行”看实际用的那个应用：载入途中就会查，要先换好；没换成目录再换回去。"""
    old, _current['pkg'] = _current['pkg'], pkg
    try:
        yield
    except BaseException:
        _current['pkg'] = old
        raise


def _remember_pick(backend, manual):
    """只有用户在「游戏资源位置」里点选的才算「上次用的」；工具自动选的下次启动按最近玩过的重新选。"""
    with backend.lock:
        if bool(backend.cfg.get('game_dir_manual')) != manual:
            backend.cfg['game_dir_manual'] = manual
            backend._save_cfg()


def _fps_running(game_dir=None):
    """120 帧开关用：路径里看得出包名就查那个，看不出就查当前在用的。"""
    m = re.search(r'/(?:Android/data|data/user/\d+|data/data)/([^/]+)', str(game_dir or '').replace('\\', '/'))
    return bool(GameFs.isRunning(m.group(1) if m else _current['pkg']))


def scan_game_dirs():
    """手机上找影之诗：各用户（主用户 0、应用双开 999 等）的 Android/data 下，包名带 yzs / shadowverse、
    files（或 files/Persistent）里有 meta 和 dat 的。国服 com.netease.yzs、主用户排前面。
    文件服务以 Root（uid=0）运行时，也会检查 /data/user/<用户>/ 和 /data/data/ 下的影之诗私有目录。"""
    from svwb_skinswap import core, phonedirs
    users = ['0']
    try:
        users += sorted({n for d, _, _, n in (glist('/storage/emulated') or []) if d and n.isdigit() and n != '0'})
    except Exception:
        pass  # 这个目录读不了就看下一个
    found = []
    for u in users:
        root = f'/storage/emulated/{u}/Android/data'
        try:
            names = [n for d, _, _, n in (glist(root) or []) if d and PKG_WORDS.search(n)]
        except Exception:
            names = []
        for n in sorted(names, key=lambda n: (n != PKG, n)):
            p = f'{root}/{n}/files'
            try:
                if core.find_persistent(p):
                    found.append(p)
            except Exception:
                pass  # 这个目录读不了就看下一个
    if phonedirs.is_root():
        seen_priv = set()
        for u in users:
            for pbase in ([f'/data/user/{u}'] + (['/data/data'] if u == '0' else [])):
                try:
                    names = [n for d, _, _, n in (glist(pbase) or []) if d and PKG_WORDS.search(n)]
                except Exception:
                    names = []
                for n in sorted(names, key=lambda n: (n != PKG, n)):
                    if (u, n) in seen_priv:
                        continue
                    p = f'{pbase}/{n}/files'
                    try:
                        if core.find_persistent(p):
                            seen_priv.add((u, n))
                            found.append(p)
                    except Exception:
                        pass  # 这个目录读不了就看下一个
    if not found:
        try:
            if core.find_persistent(GAME_DIR):
                found.append(GAME_DIR)
        except Exception:
            pass  # 这个目录读不了就看下一个
    return found


def _last_played(game_dir):
    """游戏资源索引 Persistent/meta 的修改时间（毫秒）：游戏每次启动、下载资源都会更新它，越新说明越近玩过。读不到返回 0。"""
    from svwb_skinswap import core
    try:
        persist = core.find_persistent(game_dir)
        for is_dir, _size, mtime, name in (glist(persist) or []) if persist else []:
            if not is_dir and name == 'meta':
                return mtime
    except Exception:
        pass  # 取不到时间就当没玩过
    return 0


def game_label(game_dir):
    """游戏目录 → 给人看的名字：官服 / B 站服 / 国际服 / 其它包名，双开的加「（双开）」，私有目录的加「（私有目录）」。"""
    s = str(game_dir or '').replace('\\', '/')
    m = re.search(r'(?:/storage/emulated/(\d+)/Android/data/|/data/(?:user/(\d+)|data)/)([^/]+)', s)
    if not m:
        return str(game_dir or '')
    user, pkg = (m.group(1) or m.group(2) or '0'), m.group(3)
    low = pkg.lower()
    name = ('官服' if pkg == PKG else 'B 站服' if 'bili' in low
            else '国际服' if 'yzs' not in low and 'shadowverse' in low else pkg)
    if user != '0':
        name += '（双开）'
    if re.search(r'/data/(?:user/\d+|data)/', s):
        name += '（私有目录）'
    return name


def pick_game_dir(dirs, saved=''):
    """手机上有多个影之诗（官服、B 站服、双开）时用哪个，返回 (目录, 原因)：上次用的还在就继续用；
    否则用最近玩过的（meta 最新）。2026-12-07：以前固定官服优先，装了 B 站服的人工具一直读没在玩的官服
    （只有 109/127 个皮肤下载了，第三方 Mod 选目标时艾尔、相枛津等都找不到，替换也写进了没在玩的那个）。"""
    if not dirs:
        return None, ''
    norm = lambda q: str(q or '').replace('\\', '/').rstrip('/')
    for d in dirs:
        if saved and norm(d) == norm(saved):
            return d, '上次用的'
    if len(dirs) == 1:
        return dirs[0], ''
    best = max(dirs, key=lambda d: (_last_played(d), -dirs.index(d)))
    return best, '最近玩过的'


def _copy_pack(backend, src, total, dst):
    """手机上的数据包 → App 自己的目录。中途断开时把写了一半的删掉（几百 MB，在私有目录里，用户看不到也删不了）。"""
    from svmobile import gopen
    name, tmp, done = os.path.basename(src), dst + '.tmp', 0
    backend._progress(0, total, f'正在读取手机数据包 {name}…')
    try:
        with gopen(src, 'rb') as fi, open(tmp, 'wb') as fo:
            while True:
                b = fi.read(8 << 20)
                if not b:
                    break
                fo.write(b)
                done += len(b)
                backend._progress(done, total, f'正在复制数据包 {name}（{done >> 20} / {max(1, total >> 20)} MB）')
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _pack_metas(server, hits):
    """下载目录里的一代数据包 → ([(路径, 大小, 是不是补充包, 标识)], [打不开的文件名（原因）])。没传完的单独列出来，不能选它。"""
    import json
    import zipfile
    from svmobile import gopen
    metas, broken = [], []
    for src, total in hits:
        name = os.path.basename(src)
        try:
            with gopen(src, 'rb') as fp, zipfile.ZipFile(fp) as zf:
                m = json.loads(zf.read('pack.json').decode('utf-8'))
                patch = server._is_classic_patch(m, len(m.get('leaders') or []))
        except Exception as ex:
            broken.append(f'{name}（{ex}）')
            continue
        metas.append((src, total, patch, f'{name}:{total}'))
    return metas, broken


def _patch(server, core, fps, data_dir):
    server.game_running = _running
    # 备份另存一份到游戏数据目录旁边（Android/data/<游戏包名>/svtoolbox_backup/）：卸载工具不会删，卸载游戏才跟着删
    core.MIRROR = lambda persist, key: f'{os.path.dirname(persist.rstrip("/"))}/svtoolbox_backup/{key}'
    core.game_running = _running
    # 120 帧开关查的是实际在用的那个游戏（B 站服、日服等），以前固定查官服，玩 B 站服时拦不住（2026-12-15）
    fps.game_running = _fps_running
    fps.DATA_DIR = os.path.join(data_dir, 'fps120')
    # 查不到游戏安装包时（旧版 App 的清单里没写 B 站服包名，安卓 11 起看不到）改走 Shizuku：
    # dumpsys package 拿安装目录、以 shell 身份打开 base.apk，旧代码检查才不会失效（2026-12-17）
    fps.SHELL_PKG_INFO = lambda pkg: GameFs.diag(pkg)
    fps.SHELL_OPEN = gopen
    server.detect_game_dirs = lambda: scan_game_dirs() or [GAME_DIR]

    B = server.Backend
    _orig_set = B.set_game_dir

    def set_game_dir(self, path, *a, auto_pick=False, **k):
        p = str(path).strip().strip('"')
        if p and GameFs.list(p) is not None and not core.find_persistent(p):
            raise server.ApiError('这个位置没有影之诗的游戏资源（应有 meta 文件和 dat 文件夹）。'
                                  '请先打开游戏、登录并等资源下载完，再回来点「重新扫描」')
        with _using_pkg(_pkg_of(path)):
            st = _orig_set(self, path, *a, **k)
        _remember_pick(self, not auto_pick)
        return st
    B.set_game_dir = set_game_dir
    B.is_phone = lambda self: True
    B._restart_for_patch = _restart_app

    def browse(self):
        """手机上没有选文件夹的对话框：重新扫描，用找到的第一个。"""
        dirs = scan_game_dirs()
        if not dirs:
            raise server.ApiError('手机上没有找到影之诗的游戏资源。请先打开游戏、登录并等资源下载完，再回来点「重新扫描」')
        pick, _why = pick_game_dir(dirs, self.cfg.get('game_dir') if self.cfg.get('game_dir_manual') else '')
        return {'path': pick, 'state': self.set_game_dir(pick, auto_check=False, auto_pick=True)}

    def open_path(self, what, code=None):
        raise server.ApiError('手机版不能打开文件夹或网页，请在电脑上查看')

    _orig_can = B.can_install

    def can_install(self):
        ok, why = _orig_can(self)
        if ok and self.update_mode() != 'patch':
            return False, '这次更新需要安装新版 APK（到 GitHub 的发布页下载）'
        return ok, why

    def _scan_phone_packs(ext):
        """经 Shizuku 扫描手机下载与常见网盘目录里的 .svpack / .svsleeve，按修改时间倒序返回 [(路径, 大小)]。"""
        roots = [
            '/storage/emulated/0/Download',
            '/storage/emulated/0/Download/QQ',
            '/storage/emulated/0/Download/WeiXin',
            '/storage/emulated/0/Download/BaiduNetdisk',
            '/storage/emulated/0/Documents',
            '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/QQfile_recv',
            '/storage/emulated/0/Android/data/com.tencent.mm/MicroMsg/Download',
            '/storage/emulated/0',
            os.path.dirname(data_dir.rstrip('/')),
        ]
        found = []
        seen = set()
        for r in roots:
            try:
                ents = glist(r) or []
            except Exception:
                continue  # 这个目录读不了就看下一个
            for is_dir, size, mtime, name in ents:
                if not is_dir and name.lower().endswith(ext) and size > 0:
                    full = f'{r}/{name}'
                    if full not in seen:
                        seen.add(full)
                        found.append((mtime, size, full))
        found.sort(reverse=True)
        return [(full, size) for _, size, full in found]

    _orig_import_classic = B.import_classic
    _orig_import_sleeve1 = B.import_sleeve1

    def _android_import_pack(self, ext, label, sub_dir, prefix, cfg_key, orig_fn, activate_fn, path=None):
        import time
        if path:
            return orig_fn(self, path)
        hits = _scan_phone_packs(ext)
        if not hits:
            raise server.ApiError(
                f'未在手机「Download（下载）」等常见目录找到 {ext} 文件。\n'
                f'请先把电脑上的{label}（{ext}）传到手机「下载（Download）」文件夹后，再点导入。'
            )
        src_path, total = hits[0]
        cur = self.cfg.get(cfg_key) or ''

        def fn():
            dst_dir = os.path.join(self.data_dir, sub_dir)
            os.makedirs(dst_dir, exist_ok=True)
            stamp = time.strftime('%Y%m%d-%H%M%S')
            dst = os.path.join(dst_dir, f'{prefix}-{stamp}{ext}')
            _copy_pack(self, src_path, total, dst)
            try:
                return activate_fn(self, dst, cur)
            except Exception:
                try:
                    os.remove(dst)
                except OSError:
                    pass
                raise

        return self._start_task('import', '导入数据包', fn)

    def import_classic(self, path=None):
        import time
        if path:
            return _orig_import_classic(self, path)
        hits = _scan_phone_packs('.svpack')
        if not hits:
            raise server.ApiError(
                '未在手机「Download（下载）」等常见目录找到 .svpack 文件。\n'
                '请先把电脑上的一代主战者数据包或补充包（.svpack）传到手机「下载（Download）」文件夹后，再点导入。'
            )
        known_srcs = list(self.cfg.get('classic_src_keys') or [])
        known_set = set(known_srcs)
        has_main = bool(self.cfg.get('classic_pack') and os.path.isfile(self.cfg['classic_pack']))
        metas, broken = _pack_metas(server, hits)
        if not metas:
            raise server.ApiError('下面的数据包打不开，多半是没传完，请重新传一次：\n' + '\n'.join(broken))
        for x in broken:
            self.log(f'跳过打不开的数据包（多半是没传完）：{x}', 'warn')
        if has_main:
            todo = [it for it in metas if it[2] and it[3] not in known_set]
            if not todo:
                todo = [it for it in metas if it[3] not in known_set][:1] or [metas[0]]
        else:
            mains = [it for it in metas if not it[2]]
            patches = [it for it in metas if it[2]]
            todo = ([mains[0]] if mains else []) + patches
            if not todo:
                todo = [metas[0]]

        def fn():
            dst_dir = os.path.join(self.data_dir, 'classic')
            os.makedirs(dst_dir, exist_ok=True)
            copied = []
            new_keys = list(known_srcs)
            try:
                for idx, (src_path, total, _ip, skey) in enumerate(todo):
                    stamp = time.strftime('%Y%m%d-%H%M%S')
                    dst = os.path.join(dst_dir, f'classic-{stamp}-{idx}.svpack')
                    _copy_pack(self, src_path, total, dst)
                    copied.append((dst, os.path.basename(src_path)))
                    if skey not in new_keys:
                        new_keys.append(skey)
                res = B._activate_classic(self, copied)
                with self.lock:
                    self.cfg['classic_src_keys'] = new_keys[-20:]       # 真的导进去了才记成「导过了」
                    self._save_cfg()
                return res
            except Exception:
                for dst, _ in copied:
                    try:
                        os.remove(dst)
                    except OSError:
                        pass
                raise

        return self._start_task('import', '导入数据包', fn)

    def import_sleeve1(self, path=None):
        return _android_import_pack(self, '.svsleeve', '一代卡背数据包', 'sleeve1', 'sleeve1', 'sleeve1_pack', _orig_import_sleeve1, B._activate_sleeve1, path)

    def diag(self):
        import svdiag
        return svdiag.report(self)

    B.browse = browse
    B.diag = diag
    B.open_path = open_path
    B.can_install = can_install
    B.import_classic = import_classic
    B.import_sleeve1 = import_sleeve1


def _restart_app(_backend=None):
    """装好热更新包后重启 App（Java 那边开一个独立进程的过渡页面，等本进程退出后重新打开主界面）。"""
    import time
    time.sleep(1.5)                          # 让界面先收到「正在重新打开」
    try:
        from java import jclass
        jclass('io.github.svtoolbox.MainActivity').restartApp()
    except Exception as ex:
        if _started.get('backend'):
            _started['backend'].log(f'自动重启失败（{ex}），请从最近任务里划掉 App 再打开，更新才会生效', 'warn')


def _open_tracker_log(since):
    """记牌器：跟着游戏的系统日志往后读（文件服务挑好了行，见 FileService.trackerLog），给 svwb_skinswap/phonelog.py 用。"""
    fd = GameFs.trackerLogFd(_current['pkg'], since)
    if fd < 0:
        raise OSError('文件服务没能打开系统日志，请重启 Shizuku 再试')
    return os.fdopen(fd, 'rb')


def stop_tracker():
    """记牌器小窗关了（TrackerOverlayService 调）：停止读日志。只结束 logcat 不够，那会被当成断线、过一秒又接着读。"""
    b = _started.get('backend')
    if b:
        b.tracker_stop()


def _phone_web(src, data_dir):
    """把网页复制一份，说明文字里的“电脑”改成“手机”（竖屏排版由 app.css 里的窄屏规则负责）。"""
    import shutil
    dst = os.path.join(data_dir, 'web')
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    p = os.path.join(dst, 'index.html')
    with open(p, encoding='utf-8') as fp:
        html = fp.read()
    html = html.replace('你的电脑上', '你的手机上').replace('你电脑上', '你手机上').replace('点右边的', '点下面的')
    # 目录对话框：手机上是自动扫描，「浏览…」改成「重新扫描」
    html = html.replace('<h2 id="dirTitle">选择影之诗的安装目录</h2>', '<h2 id="dirTitle">影之诗的游戏资源位置</h2>')
    html = html.replace('选择包含 <code>…_Data</code> 文件夹的那一层，例如 <code>E:\\shadowverse</code>。',
                        '工具会自动在手机的 Android/data 下查找影之诗（需要先打开过游戏、资源下载完）。'
                        '找到的位置在下面，点一下就能用；没找到可以点「重新扫描」。')
    html = html.replace('<use href="#i-folder"/></svg>浏览…</button>', '<use href="#i-refresh"/></svg>重新扫描</button>')
    html = html.replace('content="width=device-width, initial-scale=1"',
                        'content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no"')
    with open(p, 'w', encoding='utf-8') as fp:
        fp.write(html)
    return dst


def start(data_dir):
    """启动界面服务，返回端口号（重复调用直接返回已启动的端口）。"""
    if _started.get('port'):
        return _started['port']
    import svboot
    svboot.activate_hotpatch()               # 要在导入 svwb_skinswap（包括 svfs 里的 gamefs）之前
    if not GameFs.ready() and not GameFs.bind(10000):
        raise RuntimeError('Shizuku 文件服务没有启动')
    import svfs
    svfs.install()
    import svwebp
    webp_fallback = svwebp.install()     # Pillow 读不了 WebP 时交给安卓系统解码（一代数据包、赛马娘数据都是 WebP）
    try:
        from svwb_skinswap import core, fps, phonelog, server
    except Exception as ex:
        if not os.environ.get('SVWB_PATCH_VERSION'):
            raise
        from svwb_skinswap import hotpatch      # 热更新包的代码加载失败：退回 App 自带的
        hotpatch.fallback(f'v{os.environ.get("SVWB_PATCH_VERSION")} 加载失败：{ex!r}'[:300])
        from svwb_skinswap import core, fps, phonelog, server
    os.makedirs(data_dir, exist_ok=True)
    _patch(server, core, fps, data_dir)
    phonelog.OPEN, phonelog.STOP = _open_tracker_log, GameFs.stopTrackerLog

    try:
        httpd = server.Server(('127.0.0.1', PREFERRED_PORT), server.Handler)
    except OSError:
        httpd = server.Server(('127.0.0.1', 0), server.Handler)
    port = httpd.server_address[1]
    backend = server.Backend(data_dir)
    backend.httpd, backend.port = httpd, port
    server.Handler.backend = backend
    server.Handler.web_dir = _phone_web(os.path.join(server.resource_dir(), 'web'), data_dir)
    backend.log(f'{server.APP_NAME} 手机版已启动（工具核心 v{server.VERSION}）', 'info')
    if hasattr(server, 'log_hotpatch'):
        server.log_hotpatch(backend)
    # 环境自检（2026-12-05 加）：日志里有这一行就说明是修好 numpy / WebP 之后的 App
    try:
        import numpy
        numpy.zeros(4).sum()
        np_msg, np_ok = 'numpy 正常', True
    except Exception as ex:
        np_msg, np_ok = 'numpy 加载失败：' + (str(ex).strip().splitlines() or ['?'])[-1][:160], False
    backend.log(f'手机环境自检：{np_msg}；WebP 图片：{"用安卓系统解码" if webp_fallback else "Pillow 自带支持"}',
                'info' if np_ok else 'error')
    try:
        dirs = scan_game_dirs()
        if dirs:
            backend.log('自动找到影之诗：' + '、'.join(dirs), 'info')
        pick, why = pick_game_dir(dirs, backend.cfg.get('game_dir') if backend.cfg.get('game_dir_manual') else '')
        if len(dirs) > 1:
            others = '、'.join(game_label(d) for d in dirs if d != pick)
            backend.log(f'这台手机装了 {len(dirs)} 个影之诗，现在用{why}「{game_label(pick)}」（另外还有：{others}）。'
                        '要换成别的，点顶部的游戏目录，在「游戏资源位置」里点选', 'info')
        backend.set_game_dir(pick or GAME_DIR, auto_check=True, auto_pick=True)
    except Exception as ex:
        backend.game_error = str(ex)
        backend.log(str(ex), 'error')
    # 初始目录扫描完成后再开始监听端口，缩短无 Cookie 启动窗口期
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    _started['port'] = port
    _started['backend'] = backend
    return port


def busy():
    """正在替换/还原（App 退到后台时别让系统杀掉）。"""
    b = _started.get('backend')
    return bool(b and b.task)
