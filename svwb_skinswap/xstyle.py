"""国际服独有的卡牌风格（随工具分发的 data/xstyles.zip，tools/build_xstyles.py 生成）。

2026-12-08 用户：「国际服的巴哈姆特有一个哥斯拉卡面风格，移植到工具里作为可选项」。国服没有这些资源，工具也不往游戏
里加新资源（不动 meta），数据包里放的是已经转换好的「放进国服这张卡自己资源位置」的成品：卡面贴图（以原卡的包为底换图）、
改过名的登场/攻击特效、换了银行编号的语音/音效包；卡名、风味文字、立绘缩放参数记在 index.json，替换时改主数据。
风格编号用 8 位数（81101100 = 国际服风格 1101100），不会和官方的 7 位风格编号撞；配置照旧存在 card_style 里。"""
import json
import os
import sys
import threading
import zipfile

ZIP_NAME = 'xstyles.zip'
_LOCK = threading.Lock()
_CACHE = None


def _zip_path():
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, 'data', ZIP_NAME)]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', ZIP_NAME))
    return next((p for p in cands if os.path.isfile(p)), None)


def _load():
    global _CACHE
    with _LOCK:
        if _CACHE is None:
            idx = {'styles': []}
            p = _zip_path()
            if p:
                try:
                    with zipfile.ZipFile(p) as z:
                        idx = json.loads(z.read('index.json').decode('utf-8'))
                except Exception:
                    idx = {'styles': []}
            _CACHE = (p, {int(s['sid']): s for s in idx.get('styles') or []}, int(idx.get('ver') or 0))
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
