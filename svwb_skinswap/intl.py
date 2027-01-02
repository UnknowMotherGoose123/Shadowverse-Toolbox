"""国际服（Epic / Steam）支持：读加密的 Persistent/meta。

国服的 meta 是明文 SQLite；国际服的 meta 用 SQLite3MC 加密（口令是一串 44 字节的文本）。
dat 里的资源文件两边的加密方式完全一样，主战者资源的命名规则也一样，所以换皮引擎不用改，
只需要在“打开 meta”这一层：发现 meta 是加密的，就用游戏自带的 libnative.dll（它本身就是 SQLite3MC）
把 meta 的一份副本解成普通 SQLite，放进本工具自己的缓存目录，后面的读取和国服完全一样。

全程只读游戏的 meta：先复制到缓存目录，再对副本去掉密码。游戏里的 meta 一个字节都不会改。
"""
import ctypes
import hashlib
import os
import re
import shutil
import sqlite3
import struct
import threading
import time
import zipfile
from . import errlog

PLAIN_HEAD = b'SQLite format 3\x00'
CIPHER_ID = 3                      # sqlite3mc_config(db, "cipher", 3)：游戏用的加密方案
_KEY_MASK = b'\xf1\x70\xce\xa4\xdf\xce\xa3\xe1\xa5\xd8\xc7\x0b\xd1'  # libnative sqlite3_key_v2 的 13 字节密钥掩码
_CIPHER_ITER = 64007
_PLAIN_LOCK = threading.Lock()
KEY_FILE = 'intl_meta_key.txt'     # 游戏更新后口令变了，把新口令放到工具数据目录的这个文件里即可
BUILTIN_KEY = b'ftPhutWcfHX4W68QdAoMe6a0T9iAbgjlJNhSTQqDItU='
CACHE_NAME = 'intl_meta_plain.db'
# 早先版本的副本名字：不带游戏目录标识，或者没带内容标识（现在的见 _plain_copy）。没人用了，每份 20 多 MB
OLD_COPY_RE = re.compile(r'intl_meta_plain\.db(\.[0-9a-f]{10})?(\.sig)?')

_SQLITE_OPEN_READWRITE = 2
_SQLITE_OPEN_CREATE = 4


class IntlError(RuntimeError):
    pass


def is_encrypted(path):
    """meta 不是普通 SQLite 文件头就当作加密的（读不到文件返回 False）。"""
    try:
        with open(path, 'rb') as fp:
            head = fp.read(16)
    except OSError:
        return False
    return bool(head) and head != PLAIN_HEAD


def libnative_path(meta_path):
    """游戏自带的 libnative.dll：<xxx_Data>/Plugins/x86_64/libnative.dll。"""
    data_dir = os.path.dirname(os.path.dirname(meta_path))          # Persistent 的上一层
    for sub in ('x86_64', ''):
        p = os.path.join(data_dir, 'Plugins', sub, 'libnative.dll') if sub else os.path.join(data_dir, 'Plugins', 'libnative.dll')
        if os.path.isfile(p):
            return p
    return None


ANDROID_LIB = 'libnative.so'
_LIB_MARK = b'sqlite3mc_config'


def _android_app_info(pkg):
    """手机版：别的应用的 ApplicationInfo（安装包路径、分包、本地库目录）。拿不到返回 None。"""
    try:
        from java import jclass
        app = jclass('com.chaquo.python.Python').getPlatform().getApplication()
        return app.getPackageManager().getApplicationInfo(pkg, 0)
    except Exception:
        return None


def _android_abis():
    try:
        from java import jclass
        return [str(a) for a in jclass('android.os.Build').SUPPORTED_ABIS]
    except Exception:
        return ['arm64-v8a']


def android_libnative(src_meta, cache_dir):
    """手机版国际服：从游戏安装包里取出它自己的解密库（ARM 版 libnative.so，和电脑版 libnative.dll 是同一套
    SQLite3MC），复制到工具自己的缓存目录再加载（别的应用目录里的库不一定能直接加载）。找不到返回 None。

    国际服 meta 的加密是游戏改过的 SQLite3MC（3 号方案，和公开的 ChaCha20 实现对不上，2026-12-16 用电脑版的库
    加密对照试过），所以不自己实现解密，直接借游戏的库：结果和游戏自己读到的一致。"""
    from . import phonedirs
    pkg = phonedirs.pkg_of(src_meta)
    info = _android_app_info(pkg) if pkg else None
    if info is None:
        return None
    os.makedirs(cache_dir, exist_ok=True)

    def keep(data, tag):
        if _LIB_MARK not in data:
            return None
        out = os.path.join(cache_dir, f'libnative_{hashlib.sha1(data).hexdigest()[:12]}.so')
        if not os.path.isfile(out):
            tmp = out + '.tmp'
            with open(tmp, 'wb') as fp:
                fp.write(data)
            os.chmod(tmp, 0o755)
            os.replace(tmp, out)
        return out
    # 1. 系统已经解压出来的本地库
    try:
        d = str(info.nativeLibraryDir or '')
        p = os.path.join(d, ANDROID_LIB)
        if d and os.path.isfile(p):
            with open(p, 'rb') as fp:
                r = keep(fp.read(), 'dir')
            if r:
                return r
    except Exception:
        errlog.note()
    # 2. 安装包里（不解压本地库的安装方式；从商店装的常在架构分包 split_config.arm64_v8a.apk 里）
    apks = [str(info.sourceDir)]
    try:
        apks += [str(x) for x in (info.splitSourceDirs or [])]
    except Exception:
        errlog.note()
    for abi in _android_abis():
        for apk in apks:
            try:
                with zipfile.ZipFile(apk) as z:
                    name = f'lib/{abi}/{ANDROID_LIB}'
                    if name in z.namelist():
                        r = keep(z.read(name), 'apk')
                        if r:
                            return r
            except Exception:
                errlog.note()
                continue
    return None


def read_key(state_dir):
    """口令：优先用户放的文件，没有就用内置的。返回 bytes。"""
    p = os.path.join(state_dir, KEY_FILE)
    try:
        with open(p, 'rb') as fp:
            k = fp.read().strip()
        if k:
            return k
    except OSError:
        pass
    return BUILTIN_KEY


def save_key(state_dir, key):
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, KEY_FILE), 'wb') as fp:
        fp.write(key.strip())


def capture_key(dat_dir, state_dir, timeout=90.0, restart=False, stop_game=True, log=None):
    """自动获取国际服 meta 口令（Windows 电脑版），保存后返回 bytes。

    做法（见 metakey 模块）：让游戏自己启动，在启动瞬间给 libnative!sqlite3_key_v2 下一次性断点，
    断下时从 R8/R9 读出 44 字节口令，恢复断点、立刻脱离调试。只读取口令，不改游戏任何文件。
    dat_dir 是 <游戏目录>/<xxx_Data>/Persistent/dat。
    """
    from . import metakey
    dat_dir = os.path.abspath(dat_dir)
    meta = os.path.join(os.path.dirname(dat_dir), 'meta')
    if not os.path.isfile(meta):
        raise IntlError('找不到国际服的 meta 文件：%s' % meta)
    if not is_encrypted(meta):
        raise IntlError('这份 meta 是明文的，不需要自动获取口令')
    if not metakey.available():
        raise IntlError('自动获取口令只支持 Windows 电脑版')
    dll = libnative_path(meta)
    if not dll:
        raise IntlError('找不到游戏自带的 libnative.dll（应在 …_Data\\Plugins\\x86_64 下），无法验证口令')
    os.makedirs(state_dir, exist_ok=True)
    had_game = bool(metakey._pid())      # 我们启动之前游戏就在运行吗（那种情况 capture 会拒绝，不能杀）
    try:
        key = metakey.capture(dat_dir, timeout=timeout, restart=restart, log=log)
    finally:
        # 这一份游戏是我们为了取口令启动的（或按 restart 重启的），取完（不管成功失败）都关掉
        if stop_game and (restart or not had_game):
            metakey.stop_game(log=log)
    # 用真实 meta 的副本验证一遍口令（刚启动的游戏可能还在写 meta，失败就等一下重试）
    import tempfile
    tmpdir = tempfile.mkdtemp(prefix='intl_key_', dir=state_dir)
    src = os.path.join(tmpdir, 'meta.enc')
    dst = os.path.join(tmpdir, 'meta.db')
    last = None
    try:
        for _ in range(6):
            try:
                shutil.copyfile(meta, src)
                if os.path.exists(dst):
                    os.remove(dst)
                _decrypt_copy(dll, src, dst, key)
                last = None
                break
            except (OSError, IntlError) as ex:
                last = ex
                time.sleep(0.5)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if last is not None:
        raise IntlError('读到了口令，但用它解不开 meta：%s' % last)
    save_key(state_dir, key)
    if log:
        log('已保存国际服 meta 口令（游戏更新后口令变了，再点一次自动获取即可）')
    return key


def _poly1305(key32, msg):
    """纯 Python Poly1305（只对第 1 页校验口令用，毫秒级，不依赖第三方库）。"""
    r = int.from_bytes(key32[:16], 'little') & 0x0ffffffc0ffffffc0ffffffc0fffffff
    s = int.from_bytes(key32[16:32], 'little')
    p = (1 << 130) - 5
    acc = 0
    for i in range(0, len(msg), 16):
        acc = ((acc + int.from_bytes(msg[i:i + 16] + b'\x01', 'little')) * r) % p
    return ((acc + s) & ((1 << 128) - 1)).to_bytes(16, 'little')


def _chacha20_block_py(key32, ctr32, nonce12):
    rotl = lambda v, c: ((v << c) & 0xffffffff) | (v >> (32 - c))
    st = list(struct.unpack('<4I8I', b'expand 32-byte k' + key32)) + [ctr32 & 0xffffffff] + list(struct.unpack('<3I', nonce12))
    x = list(st)
    for _ in range(10):
        for a, b, c, d in ((0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
                           (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14)):
            x[a] = (x[a] + x[b]) & 0xffffffff; x[d] = rotl(x[d] ^ x[a], 16)
            x[c] = (x[c] + x[d]) & 0xffffffff; x[b] = rotl(x[b] ^ x[c], 12)
            x[a] = (x[a] + x[b]) & 0xffffffff; x[d] = rotl(x[d] ^ x[a], 8)
            x[c] = (x[c] + x[d]) & 0xffffffff; x[b] = rotl(x[b] ^ x[c], 7)
    return struct.pack('<16I', *((x[i] + st[i]) & 0xffffffff for i in range(16)))


def _chacha20_blocks_np(np, keys_u32, ctrs_u32, nonces3_u32):
    n = len(ctrs_u32)
    s = np.empty((n, 16), dtype=np.uint32)
    s[:, 0:4] = np.frombuffer(b'expand 32-byte k', dtype='<u4')
    s[:, 4:12] = keys_u32
    s[:, 12] = ctrs_u32
    s[:, 13:16] = nonces3_u32
    x = s.copy()
    for _ in range(10):
        for a, b, c, d in ((0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
                           (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14)):
            x[:, a] += x[:, b]; x[:, d] ^= x[:, a]; x[:, d] = (x[:, d] << 16) | (x[:, d] >> 16)
            x[:, c] += x[:, d]; x[:, b] ^= x[:, c]; x[:, b] = (x[:, b] << 12) | (x[:, b] >> 20)
            x[:, a] += x[:, b]; x[:, d] ^= x[:, a]; x[:, d] = (x[:, d] << 8) | (x[:, d] >> 24)
            x[:, c] += x[:, d]; x[:, b] ^= x[:, c]; x[:, b] = (x[:, b] << 7) | (x[:, b] >> 25)
    return x + s


def _decrypt_copy_py(src, dst, key):
    """不依赖 libnative.so/.dll 的纯 Python(+NumPy) 解密：绕过安卓 targetSdk>=29 禁止 dlopen 缓存 .so 的限制。
    算法等价于游戏版 SQLite3MC 3 号方案：13 字节密钥掩码 + PBKDF2-HMAC-SHA256(64007) + ChaCha20-Poly1305。"""
    with open(src, 'rb') as fp:
        enc = fp.read()
    if len(enc) < 4096:
        raise IntlError('meta 文件太小，可能还没下载完')
    ps = struct.unpack_from('>H', enc, 16)[0]
    if ps == 1:
        ps = 65536
    if ps < 512 or (ps & (ps - 1)) or len(enc) % ps != 0 or enc[20] < 32:
        raise IntlError(f'国际服 meta 页格式不支持（page_size={ps}, reserved={enc[20]}）')
    n_pages = len(enc) // ps
    masked = bytes(key[i] ^ _KEY_MASK[i % len(_KEY_MASK)] for i in range(len(key)))
    mk = hashlib.pbkdf2_hmac('sha256', masked, enc[:16], _CIPHER_ITER, 32)
    off_nonce = ps - 32
    off_tag = ps - 16
    # 先用第 1 页 Poly1305 秒验口令（口令不对立刻报错，不用白解整库）
    nonce0 = enc[off_nonce:off_tag]
    ctr0 = struct.unpack_from('<I', nonce0, 12)[0] ^ 1
    otk0 = _chacha20_block_py(mk, ctr0, nonce0[:12])
    if _poly1305(otk0[:32], enc[:off_tag]) != enc[off_tag:ps]:
        raise IntlError('meta 口令不对（游戏更新后口令可能变了）')
    try:
        import numpy as np
    except Exception:
        np = None
    if np is not None:
        arr = np.frombuffer(enc, dtype=np.uint8).reshape(n_pages, ps)
        nonces = np.ascontiguousarray(arr[:, off_nonce:off_tag])
        n_u32 = np.frombuffer(nonces, dtype='<u4').reshape(n_pages, 4)
        pnos = np.arange(1, n_pages + 1, dtype='<u4')
        ctrs = n_u32[:, 3] ^ pnos
        mk_u32 = np.broadcast_to(np.frombuffer(mk, dtype='<u4'), (n_pages, 8))
        otk = _chacha20_blocks_np(np, mk_u32, ctrs, n_u32[:, :3])
        pkeys = otk[:, 8:16]
        n_blk = ps // 64
        all_keys = np.repeat(pkeys, n_blk, axis=0)
        all_nonces = np.repeat(n_u32[:, :3], n_blk, axis=0)
        all_ctrs = np.repeat(ctrs + 1, n_blk) + np.tile(np.arange(n_blk, dtype=np.uint32), n_pages)
        ks = _chacha20_blocks_np(np, all_keys, all_ctrs, all_nonces).view(np.uint8).reshape(n_pages, ps)
        dec = (arr ^ ks).copy()
        dec[0, :16] = np.frombuffer(PLAIN_HEAD, dtype=np.uint8)
        dec[0, 16:24] = arr[0, 16:24]
        dec[0, 24:off_nonce] = arr[0, 24:off_nonce] ^ ks[0, :off_nonce - 24]
        dec[:, off_nonce:ps] = 0
        plain_bytes = dec.tobytes()
    else:
        out = bytearray(len(enc))
        for pno in range(1, n_pages + 1):
            pg = enc[(pno - 1) * ps:pno * ps]
            nonce = pg[off_nonce:off_tag]
            ctr = struct.unpack_from('<I', nonce, 12)[0] ^ pno
            otk = otk0 if pno == 1 else _chacha20_block_py(mk, ctr, nonce[:12])
            pkey = otk[32:64]
            off = 24 if pno == 1 else 0
            ks = b''.join(_chacha20_block_py(pkey, ctr + 1 + b, nonce[:12]) for b in range(ps // 64))
            dst_pg = bytearray(ps)
            if pno == 1:
                dst_pg[:16] = PLAIN_HEAD
                dst_pg[16:24] = pg[16:24]
            dst_pg[off:off_nonce] = bytes(a ^ b for a, b in zip(pg[off:off_nonce], ks[:off_nonce - off]))
            out[(pno - 1) * ps:pno * ps] = dst_pg
        plain_bytes = bytes(out)
    with open(dst, 'wb') as fp:
        fp.write(plain_bytes)
    con = None
    try:
        con = sqlite3.connect(dst)
        con.execute('select count(*) from a').fetchone()
    except sqlite3.Error as ex:
        raise IntlError(f'解密后的 meta 打不开（{ex}）')
    finally:
        if con is not None:
            con.close()


def _decrypt_copy(dll, src, dst, key):
    """src（加密 meta 的副本）→ dst（普通 SQLite）。失败抛 IntlError。"""
    if not dll:
        return _decrypt_copy_py(src, dst, key)
    C = ctypes
    try:
        lib = C.CDLL(dll)
    except OSError:
        return _decrypt_copy_py(src, dst, key)
    lib.sqlite3_open_v2.argtypes = [C.c_char_p, C.POINTER(C.c_void_p), C.c_int, C.c_char_p]
    lib.sqlite3_key_v2.argtypes = [C.c_void_p, C.c_char_p, C.c_char_p, C.c_int]
    lib.sqlite3_rekey_v2.argtypes = [C.c_void_p, C.c_char_p, C.c_char_p, C.c_int]
    lib.sqlite3mc_config.argtypes = [C.c_void_p, C.c_char_p, C.c_int]
    lib.sqlite3_prepare_v2.argtypes = [C.c_void_p, C.c_char_p, C.c_int, C.POINTER(C.c_void_p), C.POINTER(C.c_char_p)]
    lib.sqlite3_step.argtypes = [C.c_void_p]
    lib.sqlite3_finalize.argtypes = [C.c_void_p]
    lib.sqlite3_close.argtypes = [C.c_void_p]
    shutil.copyfile(src, dst)
    db = C.c_void_p()
    try:
        rc = lib.sqlite3_open_v2(dst.encode('utf-8'), C.byref(db), _SQLITE_OPEN_READWRITE | _SQLITE_OPEN_CREATE, None)
        if rc:
            raise IntlError(f'打开 meta 副本失败（错误 {rc}）')
        lib.sqlite3mc_config(db, b'cipher', CIPHER_ID)
        buf = C.create_string_buffer(key, len(key))
        if lib.sqlite3_key_v2(db, b'main', C.cast(buf, C.c_char_p), len(key)):
            raise IntlError('设置 meta 口令失败')
        # 口令对不对要真读一次才知道（sqlite3_key 本身不校验）
        st = C.c_void_p()
        if lib.sqlite3_prepare_v2(db, b'select count(*) from a', -1, C.byref(st), None) or lib.sqlite3_step(st) != 100:
            if st:
                lib.sqlite3_finalize(st)
            raise IntlError('meta 口令不对（游戏更新后口令可能变了）')
        lib.sqlite3_finalize(st)
        if lib.sqlite3_rekey_v2(db, b'main', None, 0):
            raise IntlError('去掉 meta 副本的密码失败')
    finally:
        if db:
            lib.sqlite3_close(db)


def plain_meta(meta_path, state_dir, cache_dir, src=None):
    """返回一份普通 SQLite 的 meta 副本路径（meta 没变就复用上次解出来的）。

    meta_path 不是加密的就原样返回。游戏正在运行时 meta 可能被锁，所以先复制再处理。
    src：游戏里 meta 的原始路径（电脑版优先用自带 libnative.dll；手机版直接纯 Python+NumPy 解密，不复制/dlopen 外部 .so）。"""
    if not is_encrypted(meta_path):
        return meta_path
    from . import phonedirs
    is_android = bool(src and phonedirs.is_android_path(src))
    dll = None if is_android else libnative_path(meta_path)
    key = read_key(state_dir)
    os.makedirs(cache_dir, exist_ok=True)
    # 每个游戏目录各用一份副本：同时装了两份国际服（Steam 两个库、Epic）时，切换 / 同时加载不会互相覆盖
    # （2026-12-08 用户日志：E:\SteamLibrary 和 D:\Steam 各一份国际服，共用一个副本会读串）
    tag = hashlib.md5(os.path.normcase(os.path.abspath(meta_path)).encode('utf-8')).hexdigest()[:10]
    with _PLAIN_LOCK:
        try:
            return _plain_copy(meta_path, cache_dir, f'{CACHE_NAME}.{tag}', dll, key)
        except IntlError:
            if key == BUILTIN_KEY:
                raise
            out = _plain_copy(meta_path, cache_dir, f'{CACHE_NAME}.{tag}', dll, BUILTIN_KEY)      # 以前存的口令过期了，新版工具自带的能用
            try:
                os.remove(os.path.join(state_dir, KEY_FILE))
            except OSError:
                pass
            return out


def _plain_copy(meta_path, cache_dir, name, dll, key):
    """解出明文副本。文件名带内容标识：游戏更新索引时，别的线程可能还在读旧的那份，不能去替换它。"""
    st = os.stat(meta_path)
    sig = hashlib.sha1(f'{st.st_mtime_ns}|{st.st_size}|'.encode() + key).hexdigest()
    out = os.path.join(cache_dir, f'{name}.{sig[:16]}.db')
    if os.path.isfile(out) and os.path.getsize(out) > 0:
        return out
    tmp_in = out + '.enc.tmp'
    tmp_out = out + '.new'
    for f in (tmp_in, tmp_out):
        if os.path.exists(f):
            os.remove(f)
    try:
        shutil.copyfile(meta_path, tmp_in)
        _decrypt_copy(dll, tmp_in, tmp_out, key)
        os.replace(tmp_out, out)
        for f in os.listdir(cache_dir):
            if f.startswith(name) and os.path.join(cache_dir, f) != out:
                try:
                    os.remove(os.path.join(cache_dir, f))        # 旧的；还在读的删不掉，下次再删
                except OSError:
                    pass
    finally:
        for f in (tmp_in, tmp_out):
            if os.path.exists(f):
                try:
                    os.remove(f)
                except OSError:
                    pass
    return out
