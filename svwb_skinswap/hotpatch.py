"""热更新：不用重新下载整个 exe / APK，只更新工具的 Python 代码和网页。

更新包（GitHub Release 里的 Shadowverse-Toolbox-v<版本>-patch-r<运行环境>.zip，tools/build_patch.py 生成）：
    patch.json                  {"version", "runtime", "data": {相对路径: sha256},
                                 "files": {包内路径: sha256}（2026-12-08 起，本地拖进来安装时逐个核对；旧包没有）,
                                 "sign": 作者的签名（patchsig.py；本地拖进来的必须有）}
    svwb_skinswap/*.py, web/**  代码和网页（小的数据文件也直接放进来）
大的数据文件（data/*.zip、native/*.dll 等）不放进更新包，只在 patch.json 里记哈希，
安装时从外壳（exe / APK）自带的那份核对后复制过去。

「运行环境」SHELL_RUNTIME：外壳提供的东西（第三方库、原生组件、大数据文件、手机版的 svapp/Java 代码）
变了就加一。更新包要求的运行环境比外壳的新，就只能下载完整安装包。

启动（外壳里的 run_skinswap.py / 手机版 svboot.py 调 activate）：
    数据目录/hotpatch/current.json → {"version", "dir", "runtime"}
    版本比外壳自带的新、运行环境够用 → 把 svwb_skinswap 包改成从更新包加载（sys.meta_path 最前面加一个查找器）。
    新代码连续两次没能正常启动（boot.json 计数，服务起来后 boot_ok 清掉）→ 停用这个更新包，用外壳自带的。

注意：这个文件本身在外壳里的那份才负责「加载」；更新包里的同名文件只负责「下载安装下一个更新包」。
"""
import hashlib
import importlib.machinery
import json
import os
import re
import shutil
import sys
import time
import zipfile
import zlib

SHELL_RUNTIME = 2
PKG = 'svwb_skinswap'
MAX_TRIES = 2
START_SECONDS = 600                         # 启动超过这么久还没起来就算失败


class NeedFullUpdate(Exception):
    """这次更新改了外壳里的东西（库、大数据文件……），只能下载完整安装包。"""


def parse_version(v):
    nums = re.findall(r'\d+', str(v or ''))
    return tuple(int(x) for x in nums[:4]) if nums else ()


def platform():
    """更新包分平台（2026-12-09 起手机版和电脑版分开推送）：'android' 或 'windows'。
    手机 App 里的 Python（Chaquopy）有 sys.getandroidapilevel。"""
    import sys
    return 'android' if hasattr(sys, 'getandroidapilevel') or os.environ.get('ANDROID_ROOT') else 'windows'


PLATFORM_LABEL = {'android': '手机版', 'windows': '电脑版'}


def shell_runtime():
    """外壳的运行环境编号（更新包里的代码读这个，而不是自己文件里的 SHELL_RUNTIME）。"""
    try:
        return int(os.environ.get('SVWB_SHELL_RUNTIME') or SHELL_RUNTIME)
    except ValueError:
        return SHELL_RUNTIME


def builtin_version():
    """安装包（exe / APK）自带代码的版本号。从更新包加载时，它比正在跑的版本旧。"""
    from .version import VERSION
    return os.environ.get('SVWB_BUILTIN_VERSION') or VERSION


def builtin_build():
    """外壳自带代码的构建号（打包时写的 _build.py：那个提交的时间）；没有就是 0。
    同版本号时比构建号（2026-12-09 同版本号的更新包也要能覆盖安装）。"""
    try:
        from ._build import BUILD
        return int(BUILD)
    except Exception:
        return 0


def ver_key(ver, build=0):
    """(版本号, 构建号)：版本号一样时构建号大的算新。"""
    try:
        b = int(build or 0)
    except (TypeError, ValueError):
        b = 0
    return parse_version(ver) + (0,) * (4 - len(parse_version(ver))), b


def running_key():
    """现在跑的代码的 (版本号, 构建号)：从更新包加载时用更新包的，否则用外壳自带的。"""
    if os.environ.get('SVWB_PATCH_VERSION'):
        return ver_key(os.environ['SVWB_PATCH_VERSION'], os.environ.get('SVWB_PATCH_BUILD'))
    try:
        from .version import VERSION
    except Exception:
        VERSION = ''
    return ver_key(VERSION, builtin_build())


def root_dir():
    return os.environ.get('SVWB_HOTPATCH_ROOT') or ''


def builtin_dir():
    """外壳自带的 svwb_skinswap 文件夹（exe 解压出来的 / 手机 App 解压出来的 / 源码）。"""
    return os.environ.get('SVWB_BUILTIN_DIR') or os.path.dirname(os.path.abspath(__file__))


def active_version():
    return os.environ.get('SVWB_PATCH_VERSION') or ''


def _read_json(p):
    try:
        with open(p, encoding='utf-8') as fp:
            return json.load(fp)
    except Exception:
        return None


def _write_json(p, obj):
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fp:
        json.dump(obj, fp, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


class _Finder:
    """让 svwb_skinswap 及其子模块从更新包的文件夹加载（放在 sys.meta_path 最前面，优先于 exe 里打包的）。
    更新包里没有的模块返回 None，交给后面的查找器（用外壳自带的）。"""

    def __init__(self, base):
        self.base = base                       # 更新包解压后的文件夹（里面有 svwb_skinswap/）

    def find_spec(self, fullname, path=None, target=None):
        if fullname != PKG and not fullname.startswith(PKG + '.'):
            return None
        parts = fullname.split('.')
        where = os.path.join(self.base, *parts[:-1])
        return importlib.machinery.PathFinder.find_spec(fullname, [where])

    def invalidate_caches(self):
        pass


def _purge():
    for k in list(sys.modules):
        if k == PKG or k.startswith(PKG + '.'):
            del sys.modules[k]


def _alive(pid):
    """这个进程还在不在（别的用户的不算：不是本工具启动的）。"""
    if pid == os.getpid():
        return False                           # 编号被系统重新用到了自己身上
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k = ctypes.WinDLL('kernel32')
    k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h, code = k.OpenProcess(0x1000, False, pid), ctypes.c_uint(0)
    if not h:
        return False
    try:
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
    finally:
        k.CloseHandle(h)


def _count_start(root, ver):
    """记下这一次启动，返回之前有几次没能正常启动。连点几下 exe 时，前一个还在启动，不能算失败。"""
    boot, now = os.path.join(root, 'boot.json'), int(time.time())
    b = _read_json(boot)
    if not isinstance(b, dict) or b.get('version') != ver:
        b = {}
    runs = b.get('runs')
    if not isinstance(runs, list):             # 2.7.4 及更早只记次数
        runs = [[0, 0]] * int(b.get('tries') or 0)
    failed = sum(not (0 <= now - t < START_SECONDS and _alive(pid)) for pid, t in runs)
    if failed < MAX_TRIES:
        try:
            _write_json(boot, {'version': ver, 'tries': len(runs) + 1, 'time': now, 'runs': [*runs, [os.getpid(), now]]})
        except OSError:
            pass
    return failed


def _forget_active():
    for k in ('SVWB_PATCH_VERSION', 'SVWB_PATCH_BUILD', 'SVWB_PATCH_DIR'):
        os.environ.pop(k, None)


def activate(root, count=True):
    """外壳启动时调用：符合条件就改成从更新包加载代码。返回生效的版本号或 ''。
    count=False：多进程的子进程（跟着主进程用同一份代码，不计启动次数）。"""
    os.environ['SVWB_HOTPATCH_ROOT'] = root
    os.environ['SVWB_SHELL_RUNTIME'] = str(SHELL_RUNTIME)
    here = os.path.dirname(os.path.abspath(__file__))
    os.environ.setdefault('SVWB_BUILTIN_DIR', here)
    try:
        from .version import VERSION as builtin_ver
    except Exception:
        builtin_ver = ''
    os.environ['SVWB_BUILTIN_VERSION'] = builtin_ver
    if count:
        cur = _read_json(os.path.join(root, 'current.json')) or {}
        _forget_active()                       # 更新后由旧进程启动时会带着旧进程的，不清掉会认错自己的版本
    else:                                      # 子进程用主进程正在用的那份，刚装好、还没重启的新包不算
        cur = {'version': os.environ.get('SVWB_PATCH_VERSION'), 'build': os.environ.get('SVWB_PATCH_BUILD'),
               'dir': os.environ.get('SVWB_PATCH_DIR'), 'runtime': SHELL_RUNTIME}
    ver, sub = str(cur.get('version') or ''), str(cur.get('dir') or '')
    base = os.path.join(root, sub) if sub and not re.search(r'[\\/]|\.\.', sub) else ''
    if not ver or not base or not os.path.isfile(os.path.join(base, PKG, 'server.py')):
        return ''
    if int(cur.get('runtime') or 99) > SHELL_RUNTIME:
        return ''
    os.environ['SVWB_BUILTIN_BUILD'] = str(builtin_build())
    if ver_key(ver, cur.get('build')) <= ver_key(builtin_ver, builtin_build()):
        return ''                              # 已经装了更新的完整版本（或同版本、构建号不比它新），更新包用不上了
    if count:
        failed = _count_start(root, ver)
        if failed >= MAX_TRIES:
            disable(f'v{ver} 连续 {failed} 次没能正常启动')
            return ''
    _purge()
    sys.meta_path.insert(0, _Finder(base))
    importlib.invalidate_caches()
    os.environ['SVWB_PATCH_VERSION'] = ver
    os.environ['SVWB_PATCH_BUILD'] = str(int(cur.get('build') or 0))
    os.environ['SVWB_PATCH_DIR'] = sub              # 正在用的目录（安装新包清理旧目录时留着它）
    return ver


def fallback(why=''):
    """更新包里的代码导入失败：停用它，换回外壳自带的（调用方接着重新 import 即可）。"""
    sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _Finder) and type(f).__name__ != '_Finder']
    _purge()
    importlib.invalidate_caches()
    _forget_active()
    disable(why or '代码加载失败')


def disable(why):
    root = root_dir()
    if not root:
        return
    p = os.path.join(root, 'current.json')
    cur = _read_json(p)
    if cur:
        cur['disabled'] = why
        try:
            _write_json(os.path.join(root, 'disabled.json'), cur)
            os.remove(p)
        except OSError:
            pass
    try:
        os.remove(os.path.join(root, 'boot.json'))
    except OSError:
        pass


def boot_ok():
    """服务正常起来了：清掉启动计数。"""
    root = root_dir()
    if root:
        try:
            os.remove(os.path.join(root, 'boot.json'))
        except OSError:
            pass


def last_disabled():
    """上次被自动停用的更新包（给日志用）：{'version', 'disabled'} 或 None，读完删掉。"""
    root = root_dir()
    p = os.path.join(root, 'disabled.json') if root else ''
    d = _read_json(p) if p else None
    if d:
        try:
            os.replace(p, p + '.seen')
        except OSError:
            pass
    return d


# ------------------------------------------------------------------ 安装
def _sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def installed_version():
    """数据目录里装好、下次启动会用的更新包版本（current.json；装了还没重启时和 active_version 不同）。"""
    root = root_dir()
    cur = _read_json(os.path.join(root, 'current.json')) if root else None
    return str((cur or {}).get('version') or '')


def installed_build():
    root = root_dir()
    cur = _read_json(os.path.join(root, 'current.json')) if root else None
    try:
        return int((cur or {}).get('build') or 0)
    except (TypeError, ValueError):
        return 0


def inspect(zip_path, need_sign=False):
    """只检查、不安装：确认是工具的更新包、没损坏，返回 patch.json 的内容（version / runtime / data / files）。
    2026-12-08 更新包可以直接从文件夹拖进工具窗口，拖进来就加载——
    本地文件没有 GitHub 给的 SHA-256 可对，只能靠包里 patch.json 自己记的每个文件的 SHA-256
    （tools/build_patch.py 2026-12-08 起写进 files）；更早的包没有 files，就退一步靠 zip 自带的 CRC 检查。
    那份清单别人改完代码可以重算，认不出是谁打的包，所以本地文件要 need_sign=True：没有作者签名的不收。
    在线下载的已经和 GitHub 给的 SHA-256 对过，没有签名也能装；但只要带了签名，对不上就一律不收。
    运行环境（runtime）够不够由调用方判断（install 里抛 NeedFullUpdate，界面上给不同的说法）。"""
    from . import patchsig
    try:
        z = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise RuntimeError('不是有效的 zip 文件（可能没下载完整）')
    try:
        with z:
            try:
                man = json.loads(z.read('patch.json').decode('utf-8'))
            except KeyError:
                raise RuntimeError('里面没有 patch.json，不是工具的更新包（更新包的名字是 Shadowverse-Toolbox-v…-patch-r….zip）')
            except ValueError:
                raise RuntimeError('更新包里的 patch.json 格式不对')
            if not isinstance(man, dict):
                raise RuntimeError('更新包里的 patch.json 格式不对')
            signed = patchsig.check_manifest(man)          # 要在下面改动 man 之前核对
            ver = str(man.get('version') or '')
            if not re.fullmatch(r'\d+(\.\d+){1,3}', ver):
                raise RuntimeError('更新包里的版本号不对')
            try:
                man['runtime'] = int(man.get('runtime') or 99)
            except (TypeError, ValueError):
                raise RuntimeError('更新包里的运行环境编号不对')
            plat = str(man.get('platform') or '')
            if plat and plat != platform():
                # 2.4.10 起分平台出包；更早的包没有这一项，两边都能装
                raise RuntimeError(f'这是{PLATFORM_LABEL.get(plat, plat)}的更新包，'
                                   f'这里是{PLATFORM_LABEL[platform()]}，请用{PLATFORM_LABEL[platform()]}的更新包')
            if signed == 'bad':
                raise RuntimeError('作者签名对不上，可能被别人改过，不能安装。请到 GitHub 的 Releases 页重新下载')
            if need_sign and not (signed == 'ok' and man.get('files')):
                raise RuntimeError('没有作者的签名，认不出是谁做的，不能安装。请到 GitHub 的 Releases 页下载')
            names = [n for n in z.namelist() if not n.endswith('/') and n != 'patch.json']
            odd = [n for n in names if not n.startswith(PKG + '/') or '..' in n.split('/') or '\\' in n]
            if odd:
                raise RuntimeError(f'更新包里有不该有的路径：{odd[0]}')
            if f'{PKG}/server.py' not in names or f'{PKG}/version.py' not in names:
                raise RuntimeError('更新包不完整（缺少程序代码）')
            if f"VERSION = '{ver}'" not in z.read(f'{PKG}/version.py').decode('utf-8', 'replace'):
                raise RuntimeError('更新包的版本号和代码对不上')
            files = man.get('files')
            if files:
                if not isinstance(files, dict):
                    raise RuntimeError('更新包里的文件清单格式不对')
                missing = [n for n in files if n not in names]
                extra = [n for n in names if n not in files]
                if missing:
                    raise RuntimeError(f'更新包缺了 {len(missing)} 个文件（例如 {missing[0]}），请重新下载')
                if extra:
                    raise RuntimeError(f'更新包里多了清单上没有的文件（例如 {extra[0]}），可能被改过，请重新下载')
                for n in names:
                    h = hashlib.sha256()
                    with z.open(n) as fp:
                        for chunk in iter(lambda: fp.read(1 << 20), b''):
                            h.update(chunk)
                    if h.hexdigest() != str(files[n]).lower():
                        raise RuntimeError(f'更新包里的 {n} 校验不对（文件损坏或被改过），请重新下载')
            else:
                bad = z.testzip()
                if bad:
                    raise RuntimeError(f'更新包里的 {bad} 已损坏，请重新下载')
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise RuntimeError('更新包已损坏（可能没下载完整），请重新下载')
    return man


def install(zip_path, need_sign=False):
    """安装更新包。返回版本号；需要完整安装包时抛 NeedFullUpdate。need_sign 见 inspect。"""
    root = root_dir()
    if not root:
        raise RuntimeError('没有热更新目录')
    inspect(zip_path, need_sign)               # 包里带每个文件的 SHA-256 时再逐个核对一遍（2026-12-08）
    os.makedirs(root, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        man = json.loads(z.read('patch.json').decode('utf-8'))
        ver = str(man.get('version') or '')
        if not re.fullmatch(r'\d+(\.\d+){1,3}', ver):
            raise RuntimeError('更新包里的版本号不对')
        if int(man.get('runtime') or 99) > shell_runtime():
            raise NeedFullUpdate('这次更新需要新的运行环境')
        names = z.namelist()
        if f'{PKG}/server.py' not in names or f'{PKG}/version.py' not in names:
            raise RuntimeError('更新包不完整')
        if f"VERSION = '{ver}'" not in z.read(f'{PKG}/version.py').decode('utf-8'):
            raise RuntimeError('更新包的版本号和代码对不上')
        build = int(man.get('build') or 0)
        # 目录名带构建号：同版本号重新装时不会去删正在用的那份代码
        sub = f'v{ver}' + (f'-b{build}' if build else '')
        cur_real = os.path.normcase(os.path.realpath(os.path.join(root, str((_read_json(os.path.join(root, 'current.json')) or {}).get('dir') or ''))))
        run_dir = os.environ.get('SVWB_PATCH_DIR') or ''
        run_real = os.path.normcase(os.path.realpath(os.path.join(root, run_dir))) if run_dir else ''
        sub_real = os.path.normcase(os.path.realpath(os.path.join(root, sub)))
        if os.environ.get('SVWB_PATCH_VERSION') and (sub_real == cur_real or (run_real and sub_real == run_real)):
            sub += f'-{int(time.time())}'
        tmp = os.path.join(root, sub + '.tmp')
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        real_tmp = os.path.realpath(tmp)
        for n in names:
            if n.endswith('/') or n == 'patch.json':
                continue
            dst = os.path.realpath(os.path.join(tmp, n))
            if not dst.startswith(real_tmp + os.sep) or not n.startswith(PKG + '/'):
                raise RuntimeError(f'更新包里有不该有的路径：{n}')
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(n) as src, open(dst, 'wb') as fp:
                shutil.copyfileobj(src, fp)
    # 大数据文件：从外壳自带的那份核对后复制（外壳没有的跳过：手机版本来就不带的那几个）
    src_pkg = builtin_dir()
    for rel, sha in (man.get('data') or {}).items():
        if '..' in rel or rel.startswith(('/', '\\')):
            continue
        src = os.path.join(src_pkg, rel)
        dst = os.path.join(tmp, PKG, rel)
        if os.path.exists(dst) or not os.path.isfile(src):
            continue
        if _sha256_file(src) != sha:
            shutil.rmtree(tmp, ignore_errors=True)
            raise NeedFullUpdate(f'这次更新改了数据文件 {rel}')
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copyfile(src, dst)
    final = os.path.join(root, sub)
    shutil.rmtree(final, ignore_errors=True)
    os.replace(tmp, final)
    _write_json(os.path.join(root, 'current.json'),
                {'version': ver, 'build': build, 'dir': sub, 'runtime': int(man.get('runtime') or 1),
                 'time': int(time.time())})
    try:
        os.remove(os.path.join(root, 'boot.json'))
    except OSError:
        pass
    # 旧的更新包删掉（正在运行的那份留着，下次启动后再删）
    keep = {sub, os.environ.get('SVWB_PATCH_DIR') or '', f'v{active_version()}' if active_version() else ''}
    for d in os.listdir(root):
        if d.startswith('v') and d not in keep and os.path.isdir(os.path.join(root, d)):
            shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    return ver
