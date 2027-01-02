"""一代主战者：数据包（.svpack）读取、立绘里脸的位置、位置调整的预览和拖动缩放。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import contextlib
import io
import json
import math
import os
import threading
import zipfile

from ._base import (_jcopy)


# ------------------------------------------------------------------ 数据包（.svpack）

PACK_KIND = 'shadowverse-classic-leaders'
CLASS_ZH = {0: '中立', 1: '精灵', 2: '皇家护卫', 3: '巫师', 4: '龙族', 5: '死灵法师', 6: '吸血鬼', 7: '主教', 8: '复仇者', 99: '其他'}


class Pack:
    """一代主战者数据包（zip），支持单包或 [主包, 补充包1, ...] 叠加（后层文件与元数据覆盖前层）。"""

    def __init__(self, path, patches=None):
        if isinstance(path, (list, tuple)):
            paths = [p for p in path if p]
        else:
            paths = [path] + [p for p in (patches or ()) if p]
        if not paths:
            raise ValueError('没有提供数据包路径')
        self._memo = None               # 见 remember
        self.path = paths[0]
        self.paths = list(paths)
        self._layers = []
        try:
            for p in paths:
                zf = zipfile.ZipFile(p)
                try:
                    m = json.loads(zf.read('pack.json').decode('utf-8'))
                    if m.get('kind') != PACK_KIND:
                        raise ValueError('不是一代主战者数据包')
                except BaseException:
                    zf.close()
                    raise
                self._layers.append((p, zf, m, threading.Lock()))
        except BaseException:
            self.close()
            raise
        self._zf = self._layers[0][1]
        merged_leaders = {}
        order_ids = []
        base_meta = dict(self._layers[0][2])
        patch_notes = []
        for idx, (_p, _zf, m, _lk) in enumerate(self._layers):
            for L in m.get('leaders', []):
                lid = str(L['id'])
                if lid not in merged_leaders:
                    order_ids.append(lid)
                    merged_leaders[lid] = _jcopy(L)
                else:
                    cur = merged_leaders[lid]
                    for k, v in L.items():
                        if k == 'files' and isinstance(v, dict) and isinstance(cur.get('files'), dict):
                            cur['files'] = {**cur['files'], **v}
                        else:
                            cur[k] = _jcopy(v)
            if idx > 0 and m.get('upscaled'):
                patch_notes.append(str(m.get('upscaled')))
        base_meta['leaders'] = [merged_leaders[lid] for lid in order_ids]
        if patch_notes:
            u0 = str(base_meta.get('upscaled') or '').strip()
            base_meta['upscaled'] = u0 + ('\n' if u0 else '') + '\n'.join(patch_notes)
        if any(m.get('idle') for _, _, m, _ in self._layers):
            base_meta['idle'] = True
        self.meta = base_meta
        self.leaders = merged_leaders
        idents = []
        for p, _zf, m, _lk in self._layers:
            st = os.stat(p)
            idents.append(f'{st.st_size}-{int(st.st_mtime)}-{m.get("made", "")}')
        self.ident = '|'.join(idents)

    def read(self, name):
        for _p, zf, _m, lk in reversed(self._layers):
            try:
                zf.getinfo(name)
            except KeyError:
                continue
            with lk:
                return zf.read(name)
        raise KeyError(name)

    def has(self, name):
        for _p, zf, _m, lk in reversed(self._layers):
            try:
                zf.getinfo(name)
                return True
            except KeyError:
                continue
        return False

    @contextlib.contextmanager
    def remember(self, pixels=32 << 20):
        """这期间解开的大图先留着（一共最多这么多像素）：同一位主战者的一批图片都从同一张立绘裁，不用每张都重新解。只给单线程用。"""
        self._memo, self._memo_max = {}, pixels
        try:
            yield
        finally:
            self._memo = None

    def _decode(self, name, data):
        """直接解码的结果（见 webpdec），做不了返回 None。"""
        from .. import webpdec
        got = webpdec.raw(data)
        if got is None:
            return None
        memo = self._memo
        if memo is None or got[0] * got[1] > self._memo_max:
            return webpdec.image(*got)
        while memo and sum(w * h for w, h, _ in memo.values()) + got[0] * got[1] > self._memo_max:
            memo.pop(next(iter(memo)))
        memo[name] = got
        return webpdec.image(*got, shared=True)

    def image(self, name):
        from PIL import Image
        from .. import webpdec
        if self._memo and name in self._memo:
            return webpdec.image(*self._memo[name], shared=True)
        raw = self.read(name)
        im = self._decode(name, raw)
        if im is not None:
            return im
        im = Image.open(io.BytesIO(raw))
        if im.format == 'WEBP' and getattr(im, 'rawmode', '') == 'RGBA':
            # 2026-12-20 省内存：Pillow 读 WebP 时解码器的两块画布、解出的数据、图片、转换后的拷贝同时都在，
            # 一张 8192×8192 的图要 1.2 GB；这里解完立刻放掉解码器，图片直接用解出的数据，不再拷贝（像素完全一样）
            try:
                dec, im._decoder = im._decoder, None
                data = dec.get_next()[0]
                del dec
                return Image.frombuffer('RGBA', im.size, data, 'raw', 'RGBA', 0, 1)
            except Exception:                        # 别的 Pillow 版本内部不一样：照原来的方式读
                im = Image.open(io.BytesIO(raw))
        im.load()
        return im.convert('RGBA')

    def close(self):
        for _p, zf, _m, _lk in self._layers:
            try:
                zf.close()
            except Exception:
                pass  # 关文件失败没有影响


def leader_name(L):
    n = L.get('name') or {}
    return n.get('chs') or n.get('cht') or n.get('jpn') or str(L['id'])


# ------------------------------------------------------------------ 立绘里脸的位置
# 一代每位主战者都有一张脸部特写小图（thumb，128×128，带金框），是从全身立绘里截的。用它在全身立绘（base）里反查，
# 就知道脸在哪、多大。以前按「透明区域最高点」当头顶来裁，头顶飘着长发、翅膀、武器的（亡冥狩魂者、璐米欧儿等）
# 会把脸挤出画面。2026-12-01 对数据包 279 位全部核对过，都框在脸上。
FACE_WORK = 256          # 在缩到这么宽的立绘上找
FACE_INNER = (0.2, 0.2, 0.8, 0.8)   # 只用特写图中间这块（去掉金框和背景）


def _ncc_map(F, T):
    """零均值归一化互相关（FFT）：F 图 H×W，T 模板 h×w，返回每个左上角位置的相关度。"""
    import numpy as np
    H, W = F.shape
    h, w = T.shape
    sz = (H + h, W + w)
    t = T - T.mean()
    tn = np.sqrt((t ** 2).sum()) + 1e-9
    fF = np.fft.rfft2(F, sz)
    fo = np.conj(np.fft.rfft2(np.ones((h, w)), sz))
    corr = np.fft.irfft2(fF * np.conj(np.fft.rfft2(t, sz)), sz)[:H - h + 1, :W - w + 1]
    s1 = np.fft.irfft2(fF * fo, sz)[:H - h + 1, :W - w + 1]
    s2 = np.fft.irfft2(np.fft.rfft2(F ** 2, sz) * fo, sz)[:H - h + 1, :W - w + 1]
    var = np.maximum(s2 - s1 ** 2 / (h * w), 1e-6)
    return corr / (np.sqrt(var) * tn)


def face_box(base, thumb):
    """脸部特写 thumb 在全身立绘 base 里的位置 [x0, y0, x1, y1, 相关度]（base 像素），找不到返回 None。"""
    import numpy as np
    from PIL import Image

    def gray(im):
        c = Image.new('RGBA', im.size, (128, 128, 128, 255))
        c.alpha_composite(_rgba(im))
        return np.asarray(c.convert('L'), np.float64)
    k = FACE_WORK / base.width
    F = gray(base.resize((FACE_WORK, max(1, round(base.height * k))), Image.BILINEAR))
    tw, th = thumb.size
    tin = thumb.crop((int(FACE_INNER[0] * tw), int(FACE_INNER[1] * th), int(FACE_INNER[2] * tw), int(FACE_INNER[3] * th)))
    best = None
    # 脸框边长约是立绘宽的 9%～50%（太小的会框到手、武器上的花纹）
    for n in sorted({int(round(v)) for v in np.geomspace(22, 130, 32)}):
        if n >= min(F.shape):
            continue
        m = _ncc_map(F, gray(tin.resize((n, n), Image.BILINEAR)))
        iy, ix = np.unravel_index(np.argmax(m), m.shape)
        sc = float(m[iy, ix])
        if best is None or sc > best[4]:
            best = [ix / k, iy / k, (ix + n) / k, (iy + n) / k, sc]
    if best is None or best[4] < 0.5:
        return None
    return [round(float(v), 1) for v in best[:4]] + [round(best[4], 3)]


def leader_face(leader, pack):
    """主战者全身立绘里的脸框 [x0, y0, x1, y1]：数据包里算好的（face），旧数据包现算（有缓存），算不出返回 None。"""
    f = leader.get('face')
    if f:
        # 脸框是在原立绘（1024）上算的；高清数据包按 base_scale（v2 为 4、旧高清包为 2）等比缩放
        k = float(leader.get('base_scale') or (2 if 'base' in (leader.get('upscaled_img') or []) else 1))
        return [v * k for v in f[:4]]
    cache = getattr(pack, '_face', None)
    if cache is None:
        cache = pack._face = {}
    key = leader['id']
    if key not in cache:
        try:
            files = leader['files']
            r = face_box(pack.image(files['base']), pack.image(files['thumb'])) if 'base' in files and 'thumb' in files else None
            cache[key] = r[:4] if r else None
        except (MemoryError, OSError):
            raise                                            # 一时读不了，不能记成「没有脸」
        except Exception:
            cache[key] = None
    return cache[key]


# 各处静态立绘里脸框摆在哪：(中心 x, 中心 y, 脸框高) 都按输出图的宽/高算比例。
#   low / vs / pict：按以前（按人物高度裁）全部主战者的中位数，正常主战者看起来和以前一样，只是不再被长发、翅膀带偏；
#   deck（卡组横幅人物层）/ emblem（自走棋头像）：照二代原版的构图量的（以前的裁法脸常落在横幅底部被牌组名挡住，
#   亡冥狩魂者只剩一团紫色火焰露在框里）。
FACE_LAYOUT = {
    'low': (0.49, 0.435, 0.344),
    'vs': (0.49, 0.43, 0.32),
    'pict': (0.49, 0.305, 0.253),
    'deck': (0.42, 0.46, 0.33),
    'emblem': (0.5, 0.5, 0.55),
}
# 卡组横幅：人物层在游戏里比横幅边框高出 18.4%（顶上这截露在框外，原版只有头顶伸出去）。
# 这截里只留脸上方那一列（头顶、头饰），两边的长发、翅膀、武器淡掉，不然会戳到横幅外面。
DECK_OVER_TOP = 0.184


def adjust_box(box, hc, head_h, adjust):
    """静态立绘的裁剪框按「位置调整」改（2026-12-13 核对「位置调整」的效果时改的——
    低画质时对战开场显示 2D 图 vs_*_left_low，以前只按脸自动裁，调了位置看不出来）。
    跟骨骼的 place_params 同一套含义：以头部中心 hc 为原点放大 s 倍，再右移 x、上移 y 个头高（head_h，原图像素）。
    box/hc 都是原图像素坐标（y 向下）；adjust 为 None（不调整）原样返回。"""
    adj = norm_adjust(adjust)
    if not adj or head_h <= 0:
        return box
    left, top, right, bottom = box
    k = adj['s']
    nl = left - ((hc[0] - left) * (1 - k) + adj['x'] * head_h) / k
    nt = top - ((hc[1] - top) * (1 - k) - adj['y'] * head_h) / k
    return (nl, nt, nl + (right - left) / k, nt + (bottom - top) / k)


def face_crop(base, face, out_wh, layout, adjust=None):
    """按脸框裁全身立绘：脸框中心放到 layout 的 (cx, cy)，脸框高 = layout 的比例 × 输出高。
    adjust：「位置调整」的值（见 adjust_box），None = 不调整。"""
    cx, cy, fh = layout
    ow, oh = out_wh
    x0, y0, x1, y1 = face[:4]
    h = (y1 - y0) / fh
    w = h * ow / oh
    left = (x0 + x1) / 2 - cx * w
    top = (y0 + y1) / 2 - cy * h
    box = (left, top, left + w, top + h)
    if adjust:
        dx, dy, k = FACE_HEAD                     # 脸框 → 头部框（骨骼里 y 向上，这里 y 向下）
        f = y1 - y0
        box = adjust_box(box, ((x0 + x1) / 2 + dx * f, (y0 + y1) / 2 - dy * f), k * f, adjust)
    return _crop(base, box, out_wh)


def _deck_top_fade(img, face_cx, face_w):
    """卡组横幅人物层：露在框外的顶上一截只留脸上方那一列。face_cx / face_w：输出图里脸框中心 x、宽（像素）。"""
    import numpy as np
    from PIL import Image
    a = np.asarray(_rgba(img), np.float32).copy()
    H, W = a.shape[:2]
    band = DECK_OVER_TOP * H
    ys = (np.arange(H) + 0.5)[:, None]
    xs = (np.arange(W) + 0.5)[None, :]
    keep_x = np.clip((1.5 * face_w - np.abs(xs - face_cx)) / (0.6 * face_w), 0, 1)       # 脸中心两侧 0.9 个脸宽内全留
    keep_y = np.clip((ys - (band - 0.06 * H)) / (0.06 * H), 0, 1)                        # 框线上方很窄一条渐变
    a[..., 3] *= np.maximum(keep_x, keep_y)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), 'RGBA')


def deck_char(base, face, out_wh):
    """卡组横幅里的人物层（原版构图：脸在左中，右边三分之一会被卡牌挡住，底部被牌组名挡住）。"""
    cx, cy, fh = FACE_LAYOUT['deck']
    img = face_crop(base, face, out_wh, FACE_LAYOUT['deck'])
    ow, oh = out_wh
    fw = (face[2] - face[0]) / (face[3] - face[1]) * fh * oh
    return _deck_top_fade(img, cx * ow, fw)


# 对战开场（vs_* 骨骼）：屏幕中线约在 x=420，原版立绘最右大多画到 x=400～700，右边是硬切的竖边。
# 一代立绘横向铺得开的（璐米欧儿的翅膀到 1380、塞尔文到 1790）会越过中线把对面盖住，对面也是镜像的自己，
# 整屏看着像放大错位。在骨骼里加一个裁剪区，x 超过这里的部分不画（2026-12-01 用截图标定、原版 80 个骨骼核对）。
VS_CLIP_X = 600.0


def add_vs_clip(d, x_max=VS_CLIP_X):
    """给 4.2 JSON 骨骼加一个从最底层到最顶层的裁剪区：只画 x ≤ x_max（世界坐标，按根骨骼的初始变换换算）。"""
    bones = d.get('bones') or []
    if not bones:
        return False
    root = bones[0]
    rx, ry = root.get('x', 0.0), root.get('y', 0.0)
    r = math.radians(root.get('rotation', 0.0))
    shx, shy = math.radians(root.get('shearX', 0.0)), math.radians(root.get('shearY', 0.0))
    sx, sy = root.get('scaleX', 1.0), root.get('scaleY', 1.0)
    a, b = math.cos(r + shx) * sx, math.cos(r + math.pi / 2 + shy) * sy
    c, dd = math.sin(r + shx) * sx, math.sin(r + math.pi / 2 + shy) * sy
    det = a * dd - b * c
    if abs(det) < 1e-9:
        return False
    big = 100000.0
    verts = []
    for wx, wy in ((-big, -big), (x_max, -big), (x_max, big), (-big, big)):   # 世界坐标 → 根骨骼局部坐标
        px, py = wx - rx, wy - ry
        verts += [(dd * px - b * py) / det, (-c * px + a * py) / det]
    slots = d.setdefault('slots', [])
    if not slots or any(s['name'] == 'vs_clip' for s in slots):
        return False
    ui = next((i for i, s_ in enumerate(slots) if s_.get('bone') == 'uma'), None)
    slots.insert(0, {'name': 'vs_clip', 'bone': root['name'], 'attachment': 'vs_clip'})
    if ui is None:
        slots.append({'name': 'vs_clip_end', 'bone': root['name']})
    else:
        # 赛马娘的骨骼动画（两万多个三角形）不进裁剪区：裁剪会把每个三角形切开重建顶点，超过界面网格 65535 个顶点的上限，
        # 编号绕回去画成满屏碎片（2026-12-02 现象：对战准备界面的立绘全乱了）
        slots.insert(ui + 1, {'name': 'vs_clip_end', 'bone': root['name']})
    skins = d.setdefault('skins', [])
    default = next((s for s in skins if s.get('name') == 'default'), None)
    if default is None:
        default = {'name': 'default', 'attachments': {}}
        skins.insert(0, default)
    default.setdefault('attachments', {})['vs_clip'] = {
        'vs_clip': {'type': 'clipping', 'end': 'vs_clip_end', 'vertexCount': 4, 'vertices': [round(v, 3) for v in verts]}}
    return True


# ------------------------------------------------------------------ 位置调整预览（2026-12-08）
# 预览不跑 Spine（电脑版打包后、手机版都没有 Spine 运行库）：一代全身立绘 base 和骨骼待机首帧是同一套画，
# 立绘里的脸框（leader['face']，立绘像素）和骨骼里的脸框（leader['frame']['face']，骨骼单位、y 向上）都是用同一张
# 脸部特写找出来的 → 两个脸框对上就得到「立绘像素 → 一代骨骼坐标」的等比换算，再按 place_params 摆到二代坐标里画出来。
# 显示区域（二代骨骼坐标）：
#   class：对战头像框，可见区域约是圆心 (0, 220 − 0.35×135)、半径 1.9×135 的圆（离线渲染对照用的参考圈）；
#   vs：入场立绘，画面上沿约 y=1030，x > VS_CLIP_X 被裁掉不画，屏幕中线约 x=420。
PREVIEW_VIEW = {'class': (-300.0, -127.25, 300.0, 472.75), 'vs': (-480.0, 20.0, 660.0, 1060.0)}   # x0, y0, x1, y1
PREVIEW_SIZE = {'class': (360, 360), 'vs': (456, 416)}
PREVIEW_SRC_MAX = 1024          # 立绘缓存缩到这么大（4096 的高清立绘每次都解码太慢）
CLASS_RING = ((0.0, 220.0 - 0.35 * 135.0), 1.9 * 135.0)
VS_SCREEN_TOP = 1030.0
VS_MIDLINE = 420.0


def _preview_source(leader, pack):
    """(缩小的立绘 RGBA, a, bx, by, 近似?)：骨骼 x = a × 缓存像素 x + bx，骨骼 y = −a × 缓存像素 y + by。
    结果缓存在 pack 上（最多 12 位）。没有立绘或找不到脸返回 None。"""
    with _ADJ_PV_LOCK:                  # 界面拖滑块时会并发请求，同一位只解码一次立绘
        return _preview_source_locked(leader, pack)


_ADJ_PV_LOCK = threading.Lock()


def _preview_source_locked(leader, pack):
    import collections
    from PIL import Image
    cache = getattr(pack, '_adj_pv', None)
    if cache is None:
        cache = pack._adj_pv = collections.OrderedDict()
    key = str(leader['id'])
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    res = None
    files = leader.get('files') or {}
    pf = leader_face(leader, pack) if 'base' in files else None
    if pf and pf[3] > pf[1]:
        f = (leader.get('frame') or {})
        sf = f.get('face')
        approx = False
        if not (sf and len(sf) >= 5 and sf[4] >= FACE_MIN_SCORE and sf[3] > sf[1]):
            # 骨骼里没找到可信的脸：按摆放用的头部框反推脸框（FACE_HEAD 的逆运算），只是近似
            hd = placement_head(leader, pack)
            if not hd or hd[3] <= hd[1]:
                hd = None
            if hd:
                dx, dy, k = FACE_HEAD
                fh = (hd[3] - hd[1]) / k
                fcx, fcy = (hd[0] + hd[2]) / 2 - dx * fh, (hd[1] + hd[3]) / 2 - dy * fh
                sf = [fcx - fh / 2, fcy - fh / 2, fcx + fh / 2, fcy + fh / 2]
                approx = True
            else:
                sf = None
        if sf:
            im = pack.image(files['base'])
            z = min(1.0, PREVIEW_SRC_MAX / max(im.size))
            if z < 1:
                im = im.resize((max(1, round(im.width * z)), max(1, round(im.height * z))), Image.LANCZOS)
            a = (sf[3] - sf[1]) / ((pf[3] - pf[1]) * z)
            pcx, pcy = (pf[0] + pf[2]) / 2 * z, (pf[1] + pf[3]) / 2 * z
            scx, scy = (sf[0] + sf[2]) / 2, (sf[1] + sf[3]) / 2
            res = (im, a, scx - a * pcx, scy + a * pcy, approx)
    cache[key] = res
    while len(cache) > 12:
        cache.popitem(last=False)
    return res


def preview_place(leader, pack, kind, adjust=None):
    """预览和真实生成用同一套摆放参数 (s, ox, oy)（rewrite_spine_bundle 里 build_skeleton 的参数照抄）。"""
    chibi = kind == 'vs' and is_chibi(leader, pack)
    return place_params(placement_head(leader, pack), kind,
                        (leader.get('frame') or {}).get('body') if chibi else None, VS_TOP if chibi else None, adjust)


def preview_image(leader, pack, kind, adjust=None, fmt='JPEG'):
    """位置调整预览图（字节）：按 adjust 摆好的一代立绘 + 参考框线。没有立绘返回 None。"""
    import io as _io
    from PIL import Image, ImageDraw
    if kind not in PREVIEW_VIEW:
        raise ValueError(kind)
    src = _preview_source(leader, pack)
    if not src:
        return None
    im, a, bx, by, approx = src
    s, ox, oy = preview_place(leader, pack, kind, adjust)
    x0, y0, x1, y1 = PREVIEW_VIEW[kind]
    W, H = PREVIEW_SIZE[kind]
    ppu = W / (x1 - x0)
    # 输出像素 (u, v) → 缓存立绘像素：u = (s·(a·px + bx) + ox − x0)·ppu，v = (y1 − s·(−a·py + by) − oy)·ppu
    zk = s * a * ppu
    if zk <= 1e-9:
        return None
    cu = (s * bx + ox - x0) * ppu
    cv = (y1 - s * by - oy) * ppu
    layer = im.transform((W, H), Image.AFFINE, (1 / zk, 0, -cu / zk, 0, 1 / zk, -cv / zk), resample=Image.BICUBIC)
    U = lambda x: (x - x0) * ppu
    V = lambda y: (y1 - y) * ppu
    bg = Image.new('RGBA', (W, H), (52, 54, 62, 255))
    dim = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dim)
    if kind == 'class':
        (ccx, ccy), r = CLASS_RING
        # 框外压暗：画一个全图半透明黑，再在圆内挖空
        mask = Image.new('L', (W, H), 150)
        ImageDraw.Draw(mask).ellipse([U(ccx - r), V(ccy + r), U(ccx + r), V(ccy - r)], fill=0)
        dim = Image.new('RGBA', (W, H), (10, 10, 14, 255))
        dim.putalpha(mask)
    else:
        cut = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(cut).rectangle([U(VS_CLIP_X), 0, W, H], fill=(255, 255, 255, 255))
        layer = Image.composite(Image.new('RGBA', (W, H), (0, 0, 0, 0)), layer, cut.split()[3])   # 裁剪区外游戏里不画
        dd.rectangle([0, 0, W, V(VS_SCREEN_TOP)], fill=(10, 10, 14, 150))                      # 画面上沿外
        dd.rectangle([U(VS_CLIP_X), 0, W, H], fill=(10, 10, 14, 110))
    out = Image.alpha_composite(bg, layer)
    out = Image.alpha_composite(out, dim)
    d = ImageDraw.Draw(out)
    (hcx, hcy), hh = FRAMES[kind]
    if kind == 'class':
        (ccx, ccy), r = CLASS_RING
        d.ellipse([U(ccx - r), V(ccy + r), U(ccx + r), V(ccy - r)], outline=(255, 214, 90, 255), width=2)
    else:
        d.line([U(VS_CLIP_X), 0, U(VS_CLIP_X), H], fill=(255, 214, 90, 255), width=2)
        d.line([0, V(VS_SCREEN_TOP), W, V(VS_SCREEN_TOP)], fill=(255, 214, 90, 255), width=2)
        for yy in range(0, H, 12):                                                   # 屏幕中线（虚线）
            d.line([U(VS_MIDLINE), yy, U(VS_MIDLINE), yy + 6], fill=(170, 170, 190, 200), width=1)
    # 标准头部位置（自动摆放把头放在这里；红框 = 二代普通皮肤的头部大小）
    d.rectangle([U(hcx - hh * 0.45), V(hcy + hh / 2), U(hcx + hh * 0.45), V(hcy - hh / 2)], outline=(255, 80, 80, 200), width=1)
    buf = _io.BytesIO()
    if fmt.upper() == 'PNG':
        out.save(buf, 'PNG')
    else:
        out.convert('RGB').save(buf, 'JPEG', quality=86)
    return buf.getvalue()


# ------------------------------------------------------------------ 位置调整：在预览图上拖动/缩放（2026-12-14）
# 界面在预览图上按住拖动改左右/上下、滚轮或双指捏合改大小，要知道「预览图里一个头高是多少像素」「头部中心在哪」
# 才能把拖动的像素换算成调整值（不靠猜）。这里按和 preview_image / image_for 完全相同的算式给出来。
# 低画质对战开场的静态图（LeaderSkinVsLow/vs_*_left_low）也给一张只读预览，直接调 image_for 生成（和替换时同一个函数）。
VSLOW_ASSET = 'Battle/Textures/LeaderSkinVsLow/vs_0_left_low'   # image_for 只看路径里的 /LeaderSkinVs，编号无所谓
VSLOW_SIZE = (1024, 1024)       # 游戏里这张贴图的尺寸（2026-12-13 沙箱实测 vs_1406 / vs_1224_left_low 都是 1024×1024）


def preview_geom(leader, pack, kind):
    """preview_image 那张图的几何信息：{'w','h'：图的像素大小, 'unit'：调整值 1（一个标准头高）= 多少像素,
    'head'：[u, v] 不调整时头部中心的像素位置（缩放就以它为中心；调了 x/y 之后中心跟着平移 x·unit、−y·unit）}。
    换算和 place_params 一致：二代坐标 = 头部中心 + s·(自动摆放后的坐标 − 头部中心) + (x, y)·头高。"""
    if kind not in PREVIEW_VIEW:
        raise ValueError(kind)
    x0, y0, x1, y1 = PREVIEW_VIEW[kind]
    W, H = PREVIEW_SIZE[kind]
    ppu = W / (x1 - x0)
    (cx, cy), hh = FRAMES[kind]
    head = placement_head(leader, pack)
    s, ox, oy = preview_place(leader, pack, kind, None)
    if head and head[3] > head[1]:                 # 跟 place_params 里调整时取的原点一模一样
        hx, hy = s * (head[0] + head[2]) / 2 + ox, s * (head[1] + head[3]) / 2 + oy
    else:
        hx, hy = cx, cy
    out = {'w': W, 'h': H, 'unit': round(hh * ppu, 4), 'head': [round((hx - x0) * ppu, 3), round((y1 - hy) * ppu, 3)]}
    if kind == 'vs':
        out['mid'] = round((VS_MIDLINE - x0) * ppu, 3)        # 屏幕中线
        out['clip'] = round((VS_CLIP_X - x0) * ppu, 3)        # 裁剪线（右边游戏里不画）
    return out


def vslow_geom(leader, pack, wh=VSLOW_SIZE):
    """低画质开场静态图（image_for 的 LeaderSkinVs 分支）的几何信息，格式同 preview_geom。
    有脸框：face_crop 把脸框中心放在 FACE_LAYOUT['vs'] 的位置，头部中心 = 脸框中心 + FACE_HEAD 偏移；
    Q 版 / 找不到脸：portrait_crop，头部中心按画面中心算。两种情况一个头高都是 FACE_HEAD[2] × 0.32 × 图高（见 adjust_box）。"""
    ow, oh = wh
    cx, cy, fh = FACE_LAYOUT['vs']
    dx, dy, k = FACE_HEAD
    face = None if is_chibi(leader, pack) else leader_face(leader, pack)
    if face:
        head = [cx * ow + dx * fh * oh, cy * oh - dy * fh * oh]
    else:
        head = [ow / 2, oh / 2]
    return {'w': ow, 'h': oh, 'unit': round(k * fh * oh, 4), 'head': [round(head[0], 3), round(head[1], 3)],
            'mid': round(ow / 2, 3)}


class _OneImageCache:
    """给 image_for 用的数据包外壳：最近一张立绘解码结果留着（拖动时连续出图不用每次解码 4096 的大图）。
    别的属性读写都转给真正的数据包；立绘内容不变，生成结果和直接用数据包逐像素一样。"""
    _lock = threading.Lock()

    def __init__(self, pack):
        object.__setattr__(self, '_pk', pack)

    def __getattr__(self, k):
        return getattr(self._pk, k)

    def __setattr__(self, k, v):
        setattr(self._pk, k, v)

    def image(self, name):
        pk = self._pk
        with self._lock:
            hit = getattr(pk, '_vslow_img', None)
            if hit and hit[0] == name:
                return hit[1]
        im = pk.image(name)
        with self._lock:
            pk._vslow_img = (name, im)              # 只留一张（4096² 的 RGBA 一张就 64 MB）
        return im


def vslow_image(leader, pack, adjust=None):
    """低画质开场静态图（PIL RGBA，VSLOW_SIZE 大小），和替换时 image_for(...)(tex, 1024, 1024) 同一个函数生成。
    画不出来（没有全身立绘）返回 None。"""
    mk = image_for(VSLOW_ASSET, leader, _OneImageCache(pack), norm_adjust(adjust))
    return mk(None, *VSLOW_SIZE) if mk else None


def vslow_preview(leader, pack, adjust=None, size=None, fmt='JPEG'):
    """低画质开场静态图的预览（字节）。fmt='PNG' 且不给 size：原样输出 1024 的 RGBA（核对用）；
    否则缩到 size 见方、铺在预览底色上。画不出来返回 None。"""
    import io as _io
    from PIL import Image
    im = vslow_image(leader, pack, adjust)
    if im is None:
        return None
    buf = _io.BytesIO()
    if fmt.upper() == 'PNG' and not size:
        im.save(buf, 'PNG')
        return buf.getvalue()
    if size:
        z = max(64, min(VSLOW_SIZE[0], int(size)))
        im = im.resize((z, round(z * im.height / im.width)), Image.LANCZOS)
    out = Image.alpha_composite(Image.new('RGBA', im.size, (52, 54, 62, 255)), im)
    if fmt.upper() == 'PNG':
        out.save(buf, 'PNG')
    else:
        out.convert('RGB').save(buf, 'JPEG', quality=86)
    return buf.getvalue()


def skeleton_names_of(skel_bytes):
    """二代模型里原骨骼（二进制 .skel，个别是 JSON）的动作名，读不了返回 []。"""
    try:
        from .. import spine as _spine
        js = _spine._json_skel(skel_bytes)
        if js is not None:
            return list(js.get('animations') or {})
        return _spine.Skel(skel_bytes).animation_names()
    except Exception:
        return []


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .paint import (_crop, image_for)  # noqa: E402
from .convert import (FACE_HEAD, FACE_MIN_SCORE, FRAMES, VS_TOP, is_chibi, norm_adjust, place_params,  # noqa: E402
                      placement_head)
from .uma import (_rgba)  # noqa: E402
