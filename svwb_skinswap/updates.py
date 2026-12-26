"""检查 GitHub 上有没有新版本、取更新说明、下载新版本的 exe。

联网用 Windows 自带的 WinHTTP（ctypes 调用）：不需要把 OpenSSL 打进 exe，走系统的证书和代理设置。
手机版（不是 Windows）用 Python 自带的 urllib。
热更新包（…-patch-r<运行环境>.zip，见 hotpatch.py）也从这里检查和下载。
只发 GET，请求里不带任何个人信息。下载只接受本仓库 Releases 里的文件，下完按大小和 SHA-256 校验
（GitHub 给的校验值，或发布说明末尾的 “SHA256 (文件名): …” 一行）。
"""
import ctypes
import hashlib
import time
import json
import os
import re
from contextlib import contextmanager
try:
    from ctypes import wintypes
except Exception:           # 手机版
    wintypes = None

REPO = 'UnknowMotherGoose123/Shadowverse-Toolbox'
REPO_URL = f'https://github.com/{REPO}'
RELEASES_URL = f'{REPO_URL}/releases'
DOWNLOAD_PREFIX = f'{REPO_URL}/releases/download/'
OLD_DOWNLOAD_PREFIX = 'https://github.com/UnknowMotherGoose123/SVWB-Skintool/releases/download/'   # 改名前的仓库

_API_LATEST = f'https://api.github.com/repos/{REPO}/releases/latest'
_API_LIST = f'https://api.github.com/repos/{REPO}/releases?per_page=30'
_RAW_SERVER = f'https://raw.githubusercontent.com/{REPO}/main/svwb_skinswap/version.py'

WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY = 4     # Win 8.1+：自动用系统代理
WINHTTP_ACCESS_TYPE_DEFAULT_PROXY = 0
WINHTTP_FLAG_SECURE = 0x00800000
WINHTTP_QUERY_STATUS_CODE = 19
WINHTTP_QUERY_CONTENT_LENGTH = 5
WINHTTP_QUERY_FLAG_NUMBER = 0x20000000
MAX_EXE = 300 << 20                         # 新版 exe 最大 300MB（现在约 45MB）
MAX_PATCH = 64 << 20                        # 热更新包最大 64MB（现在几 MB）
_PATCH_NAME = re.compile(r'-patch-r(\d+)\.zip$', re.I)                     # 电脑版（2.4.9 及更早的工具也只认这个）
_PATCH_NAME_ANDROID = re.compile(r'-patch-r(\d+)-android\.zip$', re.I)      # 手机版（2026-12-09 起分开出包）
_BUILD_LINE = re.compile(r'^SHA256 \([^)\r\n]+\): [0-9a-fA-F]{64} build (\d{9,11})\s*$', re.M)
_INSTALLER_HEAD = '【要不要重新下载安装包】'
_INSTALLER_LINE = re.compile(r'^- (电脑版|手机版)：安装包在 v(\d+(?:\.\d+)+) 更新过（(.+)）。', re.M)
_SHA_LINE = re.compile(r'SHA256\s*\(([^)\r\n]+)\)\s*[:：]\s*([0-9a-fA-F]{64})')


class UpdateError(Exception):
    pass


def _winhttp():
    w = ctypes.WinDLL('winhttp', use_last_error=True)
    H = ctypes.c_void_p
    w.WinHttpOpen.restype = H
    w.WinHttpOpen.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    w.WinHttpConnect.restype = H
    w.WinHttpConnect.argtypes = [H, wintypes.LPCWSTR, wintypes.WORD, wintypes.DWORD]
    w.WinHttpOpenRequest.restype = H
    w.WinHttpOpenRequest.argtypes = [H, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                     ctypes.c_void_p, wintypes.DWORD]
    w.WinHttpSetTimeouts.argtypes = [H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    w.WinHttpSendRequest.argtypes = [H, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                     wintypes.DWORD, ctypes.c_size_t]
    w.WinHttpReceiveResponse.argtypes = [H, ctypes.c_void_p]
    w.WinHttpQueryHeaders.argtypes = [H, wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_void_p,
                                      ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    w.WinHttpReadData.argtypes = [H, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    w.WinHttpCloseHandle.argtypes = [H]
    return w


def _header_num(w, r, which):
    val = wintypes.DWORD(0)
    size = wintypes.DWORD(4)
    ok = w.WinHttpQueryHeaders(r, which | WINHTTP_QUERY_FLAG_NUMBER, None, ctypes.byref(val), ctypes.byref(size), None)
    return val.value if ok else None


@contextmanager
def _request(url, user_agent, accept='*/*', timeout_ms=8000, extra=''):
    """发 GET 并收到响应头，产出 (读一块的函数, 状态码, Content-Length 或 None)。
    重定向（GitHub 的下载地址会跳到 release-assets.githubusercontent.com）由 WinHTTP 自动跟随。"""
    m = re.match(r'^https://([^/]+)(/.*)?$', url)
    if not m:
        raise UpdateError('只支持 https 地址')
    if os.name != 'nt':
        with _request_urllib(url, user_agent, accept, timeout_ms, extra) as res:
            yield res
        return
    host, path = m.group(1), m.group(2) or '/'
    w = _winhttp()
    s = w.WinHttpOpen(user_agent, WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, None, None, 0) \
        or w.WinHttpOpen(user_agent, WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, None, None, 0)
    if not s:
        raise UpdateError(f'WinHTTP 初始化失败（{ctypes.get_last_error()}）')
    c = r = None
    try:
        w.WinHttpSetTimeouts(s, timeout_ms, timeout_ms, timeout_ms, timeout_ms)
        c = w.WinHttpConnect(s, host, 443, 0)
        r = c and w.WinHttpOpenRequest(c, 'GET', path, None, None, None, WINHTTP_FLAG_SECURE)
        if not r:
            raise UpdateError(f'连接失败（{ctypes.get_last_error()}）')
        headers = f'Accept: {accept}\r\n' + (f'{extra}\r\n' if extra else '')
        if not w.WinHttpSendRequest(r, headers, len(headers), None, 0, 0, 0) or not w.WinHttpReceiveResponse(r, None):
            err = ctypes.get_last_error()
            hint = '，连不上 GitHub（可能需要代理）' if err in (12002, 12007, 12029, 12030) else ''
            raise UpdateError(f'网络请求失败（错误 {err}{hint}）')
        status = _header_num(w, r, WINHTTP_QUERY_STATUS_CODE) or 0
        length = _header_num(w, r, WINHTTP_QUERY_CONTENT_LENGTH)
        buf = ctypes.create_string_buffer(256 << 10)
        got = wintypes.DWORD(0)

        def read():
            if not w.WinHttpReadData(r, buf, len(buf), ctypes.byref(got)):
                err = ctypes.get_last_error()
                raise UpdateError(f'读取失败（错误 {err}' + ('，网络超时' if err == 12002 else '') + '）')
            return buf.raw[:got.value]

        yield read, status, length
    finally:
        for h in (r, c, s):
            if h:
                w.WinHttpCloseHandle(h)


@contextmanager
def _request_urllib(url, user_agent, accept, timeout_ms, extra=''):
    """非 Windows（手机版）：urllib 版的 _request。"""
    import urllib.error
    import urllib.request
    hdr = {'User-Agent': user_agent, 'Accept': accept}
    if extra and ':' in extra:
        k, v = extra.split(':', 1)
        hdr[k.strip()] = v.strip()
    req = urllib.request.Request(url, headers=hdr)
    try:
        r = urllib.request.urlopen(req, timeout=max(1, timeout_ms / 1000))
    except urllib.error.HTTPError as ex:
        r = ex
    except Exception as ex:
        raise UpdateError(f'网络请求失败（{ex}）')
    try:
        status = getattr(r, 'status', None) or r.getcode()
        length = r.headers.get('Content-Length')

        def read():
            try:
                return r.read(256 << 10)
            except Exception as ex:
                raise UpdateError(f'读取失败（{ex}）')
        yield read, status, int(length) if length and length.isdigit() else None
    finally:
        try:
            r.close()
        except Exception:
            pass  # 关连接失败没有影响


def http_get(url, user_agent, accept='*/*', timeout_ms=8000, limit=2 << 20):
    """返回 (状态码, 内容 bytes)。网络错误抛 UpdateError。"""
    with _request(url, user_agent, accept, timeout_ms) as (read, status, _):
        body = bytearray()
        while len(body) < limit:
            chunk = read()
            if not chunk:
                break
            body += chunk
        return status, bytes(body)


def parse_version(v):
    nums = re.findall(r'\d+', str(v or ''))
    return tuple(int(x) for x in nums[:4]) if nums else ()



def _json_get(url, user_agent):
    status, body = http_get(url, user_agent, accept='application/json')
    if status == 200:
        return json.loads(body.decode('utf-8'))
    if status == 403:
        raise UpdateError('访问太频繁，稍后再试')
    raise UpdateError(f'返回 {status}', status)


def installer_text(rows):
    """version.INSTALLER → 发布说明里给人看的一段，工具用 _installer() 读回来。"""
    out = [_INSTALLER_HEAD]
    for key, name, pack in (('windows', '电脑版', 'exe'), ('android', '手机版', 'APK')):
        ver, why = rows[key]
        out.append(f'- {name}：安装包在 v{ver} 更新过（{why}）。正在用的安装包比 v{ver} 旧的，建议重新下载 {pack}；其他情况在工具里更新即可。')
    return '\n'.join(out)


def _installer(text, platform):
    """发布说明里写的安装包改动：{'since': 版本号, 'why': 改了什么}；没写是 None。"""
    want = '手机版' if platform == 'android' else '电脑版'
    for name, ver, why in _INSTALLER_LINE.findall(str(text or '').replace('\r\n', '\n')):
        if name == want:
            return {'since': ver, 'why': why[:200]}
    return None


def _clean_notes(text):
    """去掉自动生成的对比链接、署名行、校验值行和安装包说明（更新窗口另外显示），只留更新内容。"""
    keep, skip = [], False
    for line in str(text or '').replace('\r\n', '\n').split('\n'):
        s = line.strip()
        skip = s == _INSTALLER_HEAD or (skip and s.startswith('- '))
        if skip:
            continue
        if s.lower().startswith(('co-authored-by:', '**full changelog**', 'full changelog')) or _SHA_LINE.search(s):
            continue
        keep.append(line.rstrip())
    return '\n'.join(keep).strip()


def _sha_from_notes(text, name):
    for m in _SHA_LINE.finditer(str(text or '')):
        if m.group(1).strip().lower() == str(name or '').lower():
            return m.group(2).lower()
    return ''


def _exe_asset(assets):
    return next((a for a in assets or [] if str(a.get('name', '')).lower().endswith('.exe')), None) or {}


def _patch_asset(assets, platform='windows'):
    """这个平台的热更新包附件：{'download', 'name', 'size', 'sha256', 'runtime'} 或 None。"""
    rx = _PATCH_NAME_ANDROID if platform == 'android' else _PATCH_NAME
    for a in assets or []:
        m = rx.search(str(a.get('name') or ''))
        if not m:
            continue
        digest = str(a.get('digest') or '')
        return {'download': a.get('browser_download_url'), 'name': a.get('name'), 'size': a.get('size') or 0,
                'sha256': digest[7:].lower() if digest.lower().startswith('sha256:') else '',
                'runtime': int(m.group(1))}
    return None


def _from_github(d, platform='windows'):
    tag = str(d.get('tag_name') or '')
    a = _exe_asset(d.get('assets'))
    digest = str(a.get('digest') or '')
    build = _BUILD_LINE.search(str(d.get('body') or '').replace('\r\n', '\n'))
    return {'tag': tag, 'latest': tag.lstrip('vV'), 'build': int(build.group(1)) if build else 0, 'url': d.get('html_url') or RELEASES_URL,
            'download': a.get('browser_download_url'), 'name': a.get('name') or '', 'size': a.get('size') or 0,
            'sha256': digest[7:].lower() if digest.lower().startswith('sha256:') else _sha_from_notes(d.get('body'), a.get('name')),
            'body': d.get('body') or '', 'published': d.get('published_at'), 'source': 'github', 'sourceName': 'GitHub',
            'patch': _patch_asset(d.get('assets'), platform), 'platform': platform}



def check(current, user_agent, platform='windows', build=0):
    """对比 GitHub 上的最新版本。还没发过 Release 时，读 main 分支代码里的版本号（这时没有可下载的 exe）。
    build：现在这份的构建号（从源码运行是 0）。版本号相同、线上的构建号更大，就是重新发布的修正版（rebuilt）。"""
    try:
        try:
            info = _from_github(_json_get(_API_LATEST, user_agent), platform)
        except UpdateError as ex:
            if not (len(ex.args) > 1 and ex.args[1] == 404):
                raise
            status2, body2 = http_get(_RAW_SERVER, user_agent)
            m = re.search(r"^VERSION = '([^']+)'", body2.decode('utf-8', 'replace'), re.M) if status2 == 200 else None
            if not m:
                raise UpdateError('没在仓库代码里找到版本号')
            info = {'tag': '', 'latest': m.group(1), 'url': REPO_URL, 'download': None, 'name': '', 'size': 0,
                    'sha256': '', 'body': '', 'published': None, 'source': 'github', 'sourceName': 'GitHub'}
    except UpdateError as ex:
        raise UpdateError(f'GitHub {ex.args[0]}')
    info['installer'] = _installer(info['body'], platform)
    info['notes'] = _clean_notes(info.pop('body'))[:2000]
    info['current'] = current
    mine, latest = parse_version(current), parse_version(info['latest'])
    # 手机版只能装更新包：修正版没有附手机包，就是手机版没有变
    info['rebuilt'] = bool(latest == mine and 0 < build < info.get('build', 0) and (info.get('patch') or platform != 'android'))
    info['newer'] = latest > mine or info['rebuilt']
    info['repo'] = REPO_URL
    return info


def release_notes(since, upto, user_agent, limit=6):
    """版本号在 (since, upto] 之间的更新说明，新的在前：[{'version', 'notes', 'published', 'url'}]。
    since 为空时只取 upto 这一版。Release 正文是空的（只有自动生成的对比链接）时，用那个标签的提交说明。"""
    lo, hi = parse_version(since), parse_version(upto)
    rels = [_from_github(d) for d in _json_get(_API_LIST, user_agent) if not d.get('draft')]
    out = []
    for r in rels:
        v = parse_version(r['tag'])
        if not v or v > hi or (v <= lo if lo else v != hi):
            continue
        out.append({'version': r['latest'], 'tag': r['tag'], 'notes': _clean_notes(r['body']),
                    'published': r['published'], 'url': r['url']})
    out.sort(key=lambda x: parse_version(x['version']), reverse=True)
    out = out[:limit]
    for x in out:
        if x['notes']:
            continue
        try:
            d = _json_get(f'https://api.github.com/repos/{REPO}/commits/{x["tag"]}', user_agent)
            x['notes'] = _clean_notes(d.get('commit', {}).get('message'))
        except UpdateError:
            pass
    for x in out:
        x.pop('tag', None)
    return out


def _allowed(url):
    return url.lower().endswith('.exe') and url.startswith((DOWNLOAD_PREFIX, OLD_DOWNLOAD_PREFIX))


DL_TRIES = 8                                 # 一次下载最多连几次（断了从断开的位置接着下）
DL_STALL_MS = 60000                          # 连续这么久收不到数据才算这一次断了


def _download_one(url, info, dest, user_agent, progress, limit=MAX_EXE, check_exe=True):
    """下载到 dest，校验大小、SHA-256（和 exe 文件头）。
    2026-12-11：有人反馈点更新弹失败。朋友的日志里连 GitHub 下载只有每秒十几 KB（28.9 MB 的更新包下了 26 分钟），
    以前只要有一次 30 秒收不到数据就整个失败、下了的全扔掉。现在断了自动重连，用 Range 从断开的位置接着下
    （服务器不支持续传就从头下），最多连 DL_TRIES 次；每次重连之间等几秒。"""
    want = int(info.get('size') or 0)
    sha = hashlib.sha256()
    done = 0
    total = want
    last_err = None
    try:
        with open(dest, 'wb') as fp:
            for attempt in range(DL_TRIES):
                if attempt:
                    time.sleep(min(2 * attempt, 8))
                before = done
                try:
                    rng = f'Range: bytes={done}-' if done else ''
                    with _request(url, user_agent, 'application/octet-stream', timeout_ms=DL_STALL_MS, extra=rng) \
                            as (read, status, length):
                        if done and status == 200:            # 不支持续传：从头再来
                            fp.seek(0)
                            fp.truncate()
                            sha = hashlib.sha256()
                            done = before = 0
                        elif status not in (200, 206) or (status == 206 and not done):
                            raise UpdateError(f'返回 {status}')
                        if not total and length and status == 200:
                            total = length
                        if total > limit:
                            raise UpdateError('文件大小不对')
                        while True:
                            chunk = read()
                            if not chunk:
                                break
                            done += len(chunk)
                            if done > limit or (total and done > total):
                                raise UpdateError('文件比预期大')
                            fp.write(chunk)
                            sha.update(chunk)
                            if progress:
                                progress(done, total)
                    if not total or done >= total:
                        break
                    last_err = UpdateError(f'连接中途断开（{done} / {total} 字节）')
                except UpdateError as ex:
                    if str(ex.args[0]).startswith(('文件比预期大', '文件大小不对')) or \
                            (str(ex.args[0]).startswith('返回 ') and done == 0 and attempt >= 1):
                        raise
                    last_err = ex
                if done == before and attempt >= 3 and done == 0:
                    break                                     # 连了几次一个字节都没收到：别再耗着了
        if want and done != want:
            raise last_err or UpdateError(f'下载不完整（{done} / {want} 字节）')
        if not info.get('sha256') or sha.hexdigest() != str(info['sha256']).lower():
            raise UpdateError('校验不通过（SHA-256 不一致或没有校验值）')
        if check_exe:
            with open(dest, 'rb') as fp:
                head = fp.read(4096)
            pe = int.from_bytes(head[0x3C:0x40], 'little') if len(head) >= 0x40 else 0
            if head[:2] != b'MZ' or head[pe:pe + 4] != b'PE\0\0':
                raise UpdateError('不是有效的 exe 文件')
        return done
    except BaseException:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise


def download_exe(info, dest, user_agent, progress=None):
    """把 check() 找到的新版 exe 下载到 dest，校验大小、SHA-256 和 exe 文件头。
    失败时删掉下了一半的文件并抛 UpdateError。progress(已下载字节, 总字节)。"""
    url = info.get('download') or ''
    if not _allowed(url):
        raise UpdateError('这个版本在 GitHub 上还没有可下载的 exe')
    if not info.get('sha256'):
        # 2026-12-15 安全修复：以前没有校验值就跳过 SHA-256 检查，直接装下载来的 exe
        raise UpdateError('这个版本的 exe 没有校验值，不能自动更新，请打开更新页面手动下载')
    try:
        return _download_one(url, info, dest, user_agent, progress)
    except UpdateError as ex:
        raise UpdateError(f'下载失败（{ex.args[0]}），请重试或打开更新页面手动下载')


MAX_XSTYLES = 200 << 20                     # 联动风格数据包最大 200MB（现在约 26MB）


def find_xstyles(user_agent, name='Shadowverse-Toolbox-xstyles.zip'):
    """在最近的发布里找联动风格数据包附件（2.5.4 起每个版本都附一份，取最新的）。
    返回 {'download', 'name', 'size', 'sha256', 'tag'}；没有就抛 UpdateError。"""
    try:
        rels = _json_get(_API_LIST, user_agent)
    except UpdateError as ex:
        raise UpdateError(f'连不上 GitHub（{ex.args[0]}）')
    for d in rels if isinstance(rels, list) else []:
        if d.get('draft'):
            continue
        for a in d.get('assets') or []:
            if str(a.get('name') or '').lower() == name.lower():
                digest = str(a.get('digest') or '')
                return {'download': a.get('browser_download_url'), 'name': a.get('name'), 'size': a.get('size') or 0,
                        'sha256': digest[7:].lower() if digest.lower().startswith('sha256:') else '',
                        'tag': d.get('tag_name') or ''}
    raise UpdateError('GitHub 发布页上还没有联动风格数据包')


def download_xstyles(info, dest, user_agent, progress=None):
    """下载 find_xstyles() 找到的数据包，校验大小和 SHA-256（GitHub 给的校验值）。"""
    url = str(info.get('download') or '')
    if not (url.lower().endswith('.zip') and url.startswith(DOWNLOAD_PREFIX)):
        raise UpdateError('数据包地址不对')
    if not info.get('sha256'):
        raise UpdateError('数据包没有校验值，不能下载')
    try:
        return _download_one(url, info, dest, user_agent, progress, limit=MAX_XSTYLES, check_exe=False)
    except UpdateError as ex:
        raise UpdateError(f'下载联动风格数据包失败（{ex.args[0]}）')


def download_patch(info, dest, user_agent, progress=None):
    """下载热更新包（check() 结果里的 info['patch']），校验大小和 SHA-256（必须有 GitHub 给的校验值）。"""
    p = info.get('patch') or {}
    url = str(p.get('download') or '')
    if not (url.lower().endswith('.zip') and url.startswith(DOWNLOAD_PREFIX)):
        raise UpdateError('这个版本没有可用的更新包')
    if not p.get('sha256'):
        raise UpdateError('更新包没有校验值，不能自动安装')
    try:
        return _download_one(url, p, dest, user_agent, progress, limit=MAX_PATCH, check_exe=False)
    except UpdateError as ex:
        raise UpdateError(f'下载更新包失败（{ex.args[0]}）。连 GitHub 太慢或连不上时，可以在浏览器里下载这个更新包'
                          f'（{p.get("name") or "Shadowverse-Toolbox-v…-patch-r….zip"}），再点「从文件安装更新包」选它（电脑版也可以直接拖进工具窗口）')
