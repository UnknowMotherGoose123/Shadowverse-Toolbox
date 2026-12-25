"""国际服独有的卡牌风格（随工具分发的 data/xstyles.zip，tools/build_xstyles.py 生成）。

2026-12-08 国际服的巴哈姆特有一个哥斯拉卡面风格，移植到工具里作为可选项。国服没有这些资源，工具也不往游戏
里加新资源（不动 meta），数据包里放的是已经转换好的「放进国服这张卡自己资源位置」的成品：卡面贴图（以原卡的包为底换图）、
改过名的登场/攻击特效、换了银行编号的语音/音效包；卡名、风味文字、立绘缩放参数记在 index.json，替换时改主数据。
风格编号用 81000000 + 国际服风格号（81101100 = 国际服风格 1101100），落在 811xxxxx 段；官方风格原来是 7 位，2026-12 起也有 1000xxxx 的 8 位号，不撞。配置照旧存在 card_style 里。

2026-12-10 起联动数据包单独发在 GitHub 上，在卡面替换列表里按需下载。
从 2.5.4 起 exe、手机安装包、更新包都不再带这个 26 MB 的数据包；GitHub 每个版本的发布页单独附一份
（ASSET_NAME），卡牌风格页点「下载联动风格数据包」才下载到数据目录（set_data_dir）。
旧版 exe 自带的那份（_MEIPASS）照样认：从旧 exe 装更新包的人不用再下载。"""
import json
import os
import sys
import threading
import zipfile

ZIP_NAME = 'xstyles.zip'
ASSET_NAME = 'Shadowverse-Toolbox-xstyles.zip'      # GitHub 发布页上的附件名（每个版本都附一份）
_LOCK = threading.Lock()
_CACHE = None
_DATA_DIR = None


def set_data_dir(d):
    """工具的数据目录（%LOCALAPPDATA%\\SVWBSkinSwap 等）：下载的数据包放在这里，优先于工具自带的。"""
    global _DATA_DIR, _CACHE
    with _LOCK:
        _DATA_DIR = d or None
        _CACHE = None


def download_path():
    return os.path.join(_DATA_DIR, ZIP_NAME) if _DATA_DIR else None


def reset():
    global _CACHE
    with _LOCK:
        _CACHE = None


XSTYLE_MIN, XSTYLE_MAX = 81000000, 82000000


def looks_like_xstyle(sid):
    """没有数据包时也能认出联动风格编号：用来提示「选过联动风格，要下载数据包」。
    工具给联动风格编的号是 81000000 + 国际服风格号（81101100、81101200……，见 tools/build_xstyles.py）。
    2026-12-11 游戏更新后官方风格也出现了 8 位编号（10000008～10000015），以前按「≥ 8 位就是联动风格」判断，
    这些官方风格被当成缺数据包的联动风格：替换报告说「保持原版」（其实已经写进去了），顶部还提示去下载数据包。"""
    try:
        return XSTYLE_MIN <= int(sid) < XSTYLE_MAX
    except (TypeError, ValueError):
        return False


def check_zip(path):
    """核对下载的数据包：能打开、有 index.json、里面列了风格、列的文件都在包里。返回风格数，不对就抛 ValueError。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            idx = json.loads(z.read('index.json').decode('utf-8'))
            bad = z.testzip()
    except Exception as ex:
        raise ValueError(f'数据包打不开（{ex}）')
    if bad:
        raise ValueError(f'数据包里的 {bad} 坏了，请重新下载')
    sts = idx.get('styles') or []
    if not sts:
        raise ValueError('数据包里没有风格')
    for st in sts:
        for f in st.get('files') or []:
            if f.get('member') and f['member'] not in names:
                raise ValueError(f'数据包缺少文件 {f["member"]}')
    return len(sts)


def install(tmp):
    """核对后把下载好的数据包放到数据目录（替换旧的），返回风格数。"""
    dst = download_path()
    if not dst:
        raise ValueError('没有数据目录')
    n = check_zip(tmp)
    with _LOCK:
        global _CACHE
        os.replace(tmp, dst)
        _CACHE = None
    return n


def _zip_path():
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [p for p in (download_path(),) if p] + [os.path.join(here, 'data', ZIP_NAME)]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', ZIP_NAME))
    return next((p for p in cands if os.path.isfile(p)), None)


def _load():
    global _CACHE
    with _LOCK:
        # 数据包放进/换掉时（下载、手动放进数据目录）自动重新读：缓存带上文件路径和修改时间
        p = _zip_path()
        try:
            key = (p, os.path.getmtime(p) if p else 0)
        except OSError:
            key = (p, 0)
        if _CACHE is None or _CACHE[3] != key:
            idx = {'styles': []}
            if p:
                try:
                    with zipfile.ZipFile(p) as z:
                        idx = json.loads(z.read('index.json').decode('utf-8'))
                except Exception:
                    idx = {'styles': []}
            _CACHE = (p, {int(s['sid']): s for s in idx.get('styles') or []}, int(idx.get('ver') or 0), key)
        return _CACHE


def styles():
    """{风格编号: 说明}（没有数据包时为空）。"""
    return _load()[1]


def get(sid):
    try:
        return styles().get(int(sid))
    except (TypeError, ValueError):
        return None


def is_xstyle(sid):
    return get(sid) is not None


def version():
    return _load()[2]


def available():
    """有能用的数据包（下载的或工具自带的）。"""
    return bool(styles())


def source():
    """'download'（下载到数据目录的）/'bundled'（工具自带的）/''（没有）。"""
    p = _load()[0]
    if not p or not styles():
        return ''
    return 'download' if p == download_path() else 'bundled'


def read(member):
    p = _load()[0]
    with _LOCK, zipfile.ZipFile(p) as z:
        return z.read(member)


def thumb(sid):
    st = get(sid)
    return read(st['thumb']) if st and st.get('thumb') else None


def platform_name(name, rows):
    """数据包里记的是电脑版的资源名，手机版的语音/音效在 sound/Android/ 下。"""
    if name in rows:
        return name
    alt = name.replace('/Windows/', '/Android/')
    return alt if alt in rows else name
