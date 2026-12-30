"""登录界面（标题画面）：换成自己的图，或者还原成原版（2026-12-15）。

游戏怎么选标题画面（Presentation.bytes，TitlePresenter.SelectNextTitleData）：服务器下发 title_list
（每项 title_id / image_id / sound_id），按上次看到的轮换；没完成新手教程用默认（10001）。画面是游戏本体里的
Prefab/UI/Title_编号（StreamingAssets/HybridBundles/<平台>/…/title_编号.prefab，一个编号一个资源包），
音乐是 PreinResource/sound/<平台>/m/mx_title_编号.pck。

- 换成自己的图：parkpatch 的登录界面补丁把 SelectNextTitleData 换成直接返回画面 10000（只有一张背景 + logo +
  几层水波特效的简洁版）和选的音乐，再把这个资源包里的背景
  bg_title_000 换成用户的图；logo、水波特效可以关掉。只有电脑版能做：手机上这些资源包在游戏安装包里，改不了。
  原包备份在 <工具数据>/title_backup/<游戏>/，还原时放回；游戏更新覆盖了就不动它。
"""
import hashlib
import io
import json
import os
import re
import zipfile

from . import errlog
from . import gamefs

CARRIER = 10000                      # 自定义图片借用的画面：结构最简单
BG_TEX = 'bg_title_000'
LOGO_NODE, FX_NODE = 'Title', 'Effect'
BAND_H = 1152                        # 原背景只有中间一条（宽 2048）有内容；用户图按 16:9 铺满这一条，上下用模糊延伸
DEFAULT_ID = 10001                   # 游戏的默认画面（GetDefaultTitleData）
FALLBACK_IDS = [10000, 10001, 10002, 10003, 10004, 10005, 10006, 10007, 10008, 10009, 10010, 11005, 11007]
FALLBACK_SOUNDS = [10000, 10001, 10002, 10003, 10004, 10005, 10006, 10007, 10008, 10009, 10010, 11007]
BUILD_VER = 1                        # 生成算法改了就加一，已写进游戏的会重新生成
_UI_REL = ('assets', '_wizard2', 'resources', 'prefab', 'ui')
_IMG_RE = re.compile(r'(?i)(?:^|/)title_(\d{5})\.prefab$')
_SND_RE = re.compile(r'(?i)(?:^|/)mx_title_(\d{5})\.pck$')
MODES = ('off', 'custom')            # 以前测试版有过 'fixed'（固定成某一套），读到当成 off


def norm_cfg(cfg):
    """配置 → {'mode','image','sound','logo','fx'}，不合法的项用默认值。"""
    c = cfg if isinstance(cfg, dict) else {}
    mode = c.get('mode') if c.get('mode') in MODES else 'off'

    def num(k, d):
        try:
            v = int(c.get(k))
        except (TypeError, ValueError):
            return d
        return v if 10000 <= v <= 99999 else d
    img = num('image', DEFAULT_ID)
    return {'mode': mode, 'image': img, 'sound': num('sound', img), 'logo': c.get('logo', True) is not False,
            'fx': c.get('fx') is True}


def code_title(cfg, has_custom_image=True):
    """要打进游戏代码的 (画面, 音乐)；不用补丁返回 None。"""
    c = norm_cfg(cfg)
    if c['mode'] == 'custom' and has_custom_image:
        return CARRIER, c['sound']
    return None


# ---------- 可选的画面和音乐 ----------

def _pc_ui_dir(data_dir):
    return os.path.join(data_dir, 'StreamingAssets', 'HybridBundles', 'Windows', *_UI_REL)


def _pc_sound_dir(data_dir):
    return os.path.join(data_dir, 'StreamingAssets', 'PreinResource', 'sound', 'Windows', 'm')


def _apk(game_dir):
    try:
        from . import fps
        return fps._apk_path(game_dir) if fps.is_phone_dir(game_dir) else None
    except Exception:
        return None


def catalog(data_dir, game_dir=None):
    """{'images': [编号…], 'sounds': [编号…], 'source': 'game'|'apk'|'builtin'}。"""
    imgs, snds = set(), set()
    try:
        for n in gamefs.FS.listdir(_pc_ui_dir(data_dir)):
            m = _IMG_RE.search(n)
            if m:
                imgs.add(int(m.group(1)))
        for n in gamefs.FS.listdir(_pc_sound_dir(data_dir)):
            m = _SND_RE.search(n)
            if m:
                snds.add(int(m.group(1)))
    except Exception:
        errlog.note()
    if imgs:
        return {'images': sorted(imgs), 'sounds': sorted(snds) or list(FALLBACK_SOUNDS), 'source': 'game'}
    apk = _apk(game_dir) if game_dir else None
    if apk:
        try:
            with zipfile.ZipFile(apk) as z:
                for n in z.namelist():
                    m = _IMG_RE.search(n)
                    if m and '/HybridBundles/' in n:
                        imgs.add(int(m.group(1)))
                    m = _SND_RE.search(n)
                    if m:
                        snds.add(int(m.group(1)))
        except Exception:
            imgs = set()
        if imgs:
            return {'images': sorted(imgs), 'sounds': sorted(snds) or list(FALLBACK_SOUNDS), 'source': 'apk'}
    return {'images': list(FALLBACK_IDS), 'sounds': list(FALLBACK_SOUNDS), 'source': 'builtin'}


# ---------- 换成自己的图（电脑版） ----------

def carrier_path(data_dir):
    return os.path.join(_pc_ui_dir(data_dir), f'title_{CARRIER}.prefab')


def custom_supported(data_dir):
    """能换成自己的图吗：(能, 原因)。"""
    if gamefs.FS.isfile(carrier_path(data_dir)):
        return True, ''
    from . import phonedirs
    if gamefs.FS.isdir(os.path.join(data_dir, 'files')) or phonedirs.is_android_path(data_dir):
        return False, '手机版暂不支持：标题画面在游戏安装包里，改不了'
    return False, f'游戏目录里没有标题画面 {CARRIER}'


def compose(img, size=2048, band_h=BAND_H):
    """用户图 → 2048×2048 背景：中间一条（2048×band_h）等比铺满，上下用同一张图放大、模糊、压暗延伸。"""
    from PIL import Image, ImageFilter, ImageEnhance, ImageOps
    src = img.convert('RGB')
    back = ImageOps.fit(src, (size, size), method=Image.LANCZOS)
    back = back.resize((size // 8, size // 8), Image.BILINEAR).filter(ImageFilter.GaussianBlur(6))
    back = ImageEnhance.Brightness(back.resize((size, size), Image.BILINEAR)).enhance(0.45)
    band = ImageOps.fit(src, (size, band_h), method=Image.LANCZOS)
    back.paste(band, (0, (size - band_h) // 2))
    return back.convert('RGBA')


def _set_active(env, names, active):
    hit = set()
    for o in env.objects:
        if o.type.name != 'GameObject':
            continue
        tt = o.read_typetree()
        if tt.get('m_Name') in names:
            hit.add(tt['m_Name'])
            if bool(tt.get('m_IsActive')) != active:
                tt['m_IsActive'] = active
                o.save_typetree(tt)
    return hit


def build_custom(orig, img, logo=True, fx=False):
    """原版 title_10000 资源包 + 用户图 → 新资源包字节（背景换掉，logo / 水波特效按开关隐藏）。"""
    from .unitypy import UnityPy
    from . import texfit
    env = UnityPy.load(orig)
    tex = [o.read() for o in env.objects if o.type.name == 'Texture2D']
    tex = [t for t in tex if t.m_Name == BG_TEX]
    if len(tex) != 1:
        raise ValueError(f'标题画面 {CARRIER} 里找不到背景 {BG_TEX}（游戏可能更新了）')
    t = tex[0]
    w, h = t.m_Width, t.m_Height
    new = texfit._encode(compose(img, w, min(h, int(BAND_H * h / 2048))), t.m_TextureFormat, w, h,
                         t.m_MipCount or 1, False)
    bufs = texfit._resS_bufs(env)
    sd = t.m_StreamData
    if sd and sd.path and sd.size:
        node = texfit._node_name(sd.path)
        if node not in bufs or len(new) != sd.size:
            raise ValueError(f'背景贴图数据长度不一致 {len(new)} != {sd.size}')
        bufs[node][sd.offset:sd.offset + sd.size] = new
    else:
        if len(new) != len(t.image_data or b''):
            raise ValueError('背景贴图数据长度不一致')
        t.image_data = new
        t.save()
    texfit._put_resS(env, bufs)
    want = {LOGO_NODE: logo, FX_NODE: fx}
    for name, on in want.items():
        if name not in _set_active(env, {name}, on):
            raise ValueError(f'标题画面 {CARRIER} 里找不到 {name}（游戏可能更新了）')
    return env.file.save(packer=texfit._flags(env))


def _sha(b):
    return hashlib.sha1(b).hexdigest()


def _rec_path(bk_dir):
    return os.path.join(bk_dir, 'title_custom.json')


def _bak_path(bk_dir):
    return os.path.join(bk_dir, f'title_{CARRIER}.prefab')


def _load_rec(bk_dir):
    try:
        with open(_rec_path(bk_dir), encoding='utf-8') as fp:
            r = json.load(fp)
        return r if isinstance(r, dict) else {}
    except Exception:
        return {}


def _save_rec(bk_dir, rec):
    os.makedirs(bk_dir, exist_ok=True)
    tmp = _rec_path(bk_dir) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fp:
        json.dump(rec, fp)
    os.replace(tmp, _rec_path(bk_dir))


def _is_mine(rec, sha):
    """游戏里现在这份是不是工具写的。prev：这次写之前游戏里的那份，写到一半断电时游戏里可能还是它。"""
    return bool(sha) and sha in (rec.get('new'), rec.get('prev'))


def _good_backup(bk_dir, rec):
    """原版的备份；没有或者坏了返回 None。"""
    try:
        with open(_bak_path(bk_dir), 'rb') as fp:
            raw = fp.read()
    except FileNotFoundError:
        return None
    return raw if raw and (not rec.get('orig') or _sha(raw) == rec['orig']) else None


def custom_status(data_dir, bk_dir):
    """'none' 没写过 | 'applied' 游戏里是工具写的那份 | 'replaced' 写过，但游戏文件被换掉了（游戏更新）。"""
    rec = _load_rec(bk_dir)
    if not rec.get('new'):
        return 'none'
    p = carrier_path(data_dir)
    try:
        return 'applied' if gamefs.FS.isfile(p) and _sha(gamefs.FS.read(p)) == rec['new'] else 'replaced'
    except Exception:
        return 'replaced'


def apply_custom(data_dir, bk_dir, img_path, logo=True, fx=False):
    """把自己的图写进游戏（title_10000）。返回 True = 这次写了，False = 已经是这样了。"""
    from PIL import Image
    p = carrier_path(data_dir)
    cur = gamefs.FS.read(p)
    rec = _load_rec(bk_dir)
    if _is_mine(rec, _sha(cur)):
        # 备份丢了就用现在这份当底子：背景整张重画、logo 和特效也会重新设。绝不能把它存成原版备份
        orig = _good_backup(bk_dir, rec) or cur
    else:                                   # 第一次写，或者游戏更新换了新的原版：当前文件就是原版
        orig = cur
        os.makedirs(bk_dir, exist_ok=True)
        tmp = _bak_path(bk_dir) + '.tmp'
        with open(tmp, 'wb') as fp:
            fp.write(orig)
        os.replace(tmp, _bak_path(bk_dir))
        rec = {'orig': _sha(orig)}
        _save_rec(bk_dir, rec)
    with open(img_path, 'rb') as fp:
        img_bytes = fp.read()
    sig = _sha(json.dumps([BUILD_VER, _sha(img_bytes), bool(logo), bool(fx), rec.get('orig')]).encode())
    if rec.get('sig') == sig and rec.get('new') == _sha(cur):
        return False
    new = build_custom(orig, Image.open(io.BytesIO(img_bytes)), logo, fx)
    # 先记下再写游戏：反过来的话，写完没记上（断电、磁盘满），下次会把改过的画面当成原版备份
    now = _sha(cur)
    rec.update(new=_sha(new), sig=sig, prev=now if _is_mine(rec, now) else '')
    _save_rec(bk_dir, rec)
    gamefs.FS.write_atomic(p, new)
    return True


def revert_custom(data_dir, bk_dir):
    """放回原版。返回 True = 放回了；游戏文件已经被换掉（游戏更新）就只清记录。
    读不了、写不进去时抛异常，备份和记录都留着（2026-12-22：以前失败了也删，原版画面就找不回来了）。"""
    rec = _load_rec(bk_dir)
    if not rec:
        return False
    done = False
    p = carrier_path(data_dir)
    if gamefs.FS.isfile(p) and _is_mine(rec, _sha(gamefs.FS.read(p))):
        orig = _good_backup(bk_dir, rec)
        if orig is None:
            raise RuntimeError('原版画面的备份丢了或者坏了，请用游戏启动器的修复功能取回原版')
        gamefs.FS.write_atomic(p, orig)
        done = True
    for f in (_rec_path(bk_dir), _bak_path(bk_dir)):
        try:
            os.remove(f)
        except OSError:
            pass
    return done
