"""从游戏官方资源服务器取回资源的原版（国服、国际服）。

别的 Mod 工具会直接改游戏缓存里的文件（主战者立绘、模型、语音、主数据……），游戏不核对，
本工具读到的「原版」就成了 Mod 的内容。资源索引（meta）里每个文件都记着大小和 xxh64 校验值，
对不上的时候，按游戏自己的下载规则把原版下载回来，核对无误后缓存在工具数据目录里用。

下载规则（Hotfix/Application.bytes：ResourceManager.SetResourceVersionCore + Cute 的 PathResolver）：
    {resourceServerEndpointUrl}assetbundles/{Windows|Android}/{h 前两位}/{h}
resourceServerEndpointUrl 来自官方服务器列表 serverlist_wizard2（正式服那一项），取不到时用已知的默认值。
国际服是 Cygames 的服务器，路径规则一样，地址固定（2026-12-29 拿本机的资源索引核对过：主数据、模型、卡面、卡背、
语音、视频下载回来校验值都对得上；没有的文件返回 302）。手机国际服按同样的规则取 Android 目录，没有实测。
"""
import json
import os
import re
import threading
import time

SERVERLIST_URL = 'https://ma68.update.netease.com/serverlist_wizard2'
DEFAULT_ENDPOINT = 'https://ma68.gsf.netease.com/wizard2/obt/'
INTL_ENDPOINT = 'https://shadowverse-wb.akamaized.net/dl/'
USER_AGENT = 'SVToolbox'
LIST_TTL = 24 * 3600
DOWN_WAIT = 20                      # 国际服连着两次连不上：这么多秒内不再试，免得一个个文件干等超时

_lock = threading.Lock()
_mem = {}


def _get(url, limit, timeout=20):
    """返回 (状态码, 内容)。电脑上走 WinHTTP（跟系统代理设置走），其它平台用 urllib。"""
    if os.name == 'nt':
        from .updates import http_get
        return http_get(url, USER_AGENT, timeout_ms=timeout * 1000, limit=limit)
    import urllib.request
    import urllib.error
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': USER_AGENT}), timeout=timeout) as r:
            return r.status, r.read(limit)
    except urllib.error.HTTPError as ex:
        return ex.code, b''


def endpoint(cache_dir):
    """正式服的资源服务器地址（缓存一天）。"""
    with _lock:
        hit = _mem.get('ep')
        if hit and time.time() - hit[0] < LIST_TTL:
            return hit[1]
    path = os.path.join(cache_dir, 'serverlist_wizard2.json')
    ep = None
    try:
        if time.time() - os.path.getmtime(path) < LIST_TTL:
            with open(path, encoding='utf-8') as fp:
                ep = json.load(fp).get('endpoint')
    except (OSError, ValueError):
        pass
    if not ep:
        try:
            status, body = _get(SERVERLIST_URL, 1 << 20, timeout=10)
            if status == 200:
                ep = pick_endpoint(body.decode('utf-8', 'replace'))
        except Exception:
            ep = None
        if ep:
            try:
                os.makedirs(cache_dir, exist_ok=True)
                with open(path, 'w', encoding='utf-8') as fp:
                    json.dump({'endpoint': ep, 'time': int(time.time())}, fp)
            except OSError:
                pass
    ep = ep or DEFAULT_ENDPOINT
    with _lock:
        _mem['ep'] = (time.time(), ep)
    return ep


def pick_endpoint(text):
    """从服务器列表里挑正式服（platform=all、非调试）的 resourceServerEndpointUrl。"""
    try:
        items = json.loads(text, strict=False)     # 里面的说明文字带原样换行
    except ValueError:
        items = None
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and it.get('platform') == 'all' and str(it.get('isDebug')) == '0':
                ep = it.get('resourceServerEndpointUrl')
                if ep and ep.startswith('https://'):
                    return ep if ep.endswith('/') else ep + '/'
    m = re.search(r'"resourceServerEndpointUrl"\s*:\s*"(https://[^"]+)"', text)
    if m:
        ep = m.group(1)
        return ep if ep.endswith('/') else ep + '/'
    return None


def retry_originals(sw):
    """用户主动重试时重新探测，后台自动任务仍遵守退避。"""
    sw.__dict__.pop('_fetch_fails', None)
    sw.__dict__.pop('_fetch_fail_said', None)
    if sw.is_intl():
        _mem.pop('down', None)


def download(cache_dir, platform, h, size, intl=False):
    """下载哈希为 h 的资源（原样的加密文件）。失败返回 None（不抛异常）。intl：从国际服的服务器取。"""
    if not re.fullmatch(r'[A-Z2-7]{26}', h or ''):
        return None
    if intl:
        fails, last = _mem.get('down', (0, 0))
        if fails >= 2 and time.time() - last < DOWN_WAIT:
            return None
    url = f'{INTL_ENDPOINT if intl else endpoint(cache_dir)}assetbundles/{platform}/{h[:2]}/{h}'
    try:
        status, body = _get(url, size + 1, timeout=60)
    except Exception:
        if intl:
            _mem['down'] = (fails + 1, time.time())
        return None
    if intl:
        _mem.pop('down', None)
    if status != 200 or len(body) != size:
        return None
    return body
