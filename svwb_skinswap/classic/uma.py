"""一代主战者：赛马娘（一代 3D 主战者）的待机动作和静态图转骨骼。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import io
import json
import os
import threading
import zipfile

from .. import errlog
from ._base import (_PKG_DIR, _jcopy)


# ------------------------------------------------------------------ 赛马娘（一代 3D 主战者）待机动起来
# 一代赛马娘在战斗里是实时 3D 模型（待机时呼吸、眨眼、晃尾巴），数据包里只有三张静止立绘。
# 打包时用 3D 模型渲染待机动作一整圈（tools/build_classic_idle.py → data/classic_idle.zip，数据包不用重下），
# 战斗模型（class）里待机和表情动作改成逐帧切换渲染帧，对战入场立绘（vs）的待机也是。
# 2026-12-01 表情和对战入场都要有动画，不能是静态画面。
# 2026-12-01 让赛马娘主战者头像动起来。
IDLE_SLOT = 'idle3d'
# 几个随工具打包的数据文件第一次用到时才打开：打开时先把全局变量设成 False，多线程（一代主战者并行生成）
# 同时进来，后来的线程会以为文件不存在、生成的结果缺特效还被缓存。打开过程要加锁
_LAZY_LOCK = threading.RLock()
_CLASSIC_IDLE = None
_IDLE_ZIP_LOCK = threading.Lock()


IDLE_DATA_NAME = '影之诗赛马娘动画数据.zip'
EVOHI_SLOT = 'evohi'       # 进化过场的高清人物层（叠在低清整帧 evolve 上面）
EVOHI_MAX = 1.8            # 高清人物层最多用到的分辨率（像素/1024 立绘坐标；全屏显示时约这么大）
HI_PRIORITY = 1.2          # 进化人物层的画质系数比待机/表情高这么多倍


def _classic_idle_zip():
    global _CLASSIC_IDLE
    with _LAZY_LOCK:
        if _CLASSIC_IDLE is None:
            import sys
            # 数据文件（几十 MB）放在工具 exe 旁边：影之诗赛马娘动画数据.zip（tools/build_classic_idle.py 生成）
            here = _PKG_DIR
            cands = [os.path.join(os.path.dirname(os.path.abspath(sys.executable)), IDLE_DATA_NAME),
                     os.path.join(here, '..', IDLE_DATA_NAME),
                     os.path.join(here, 'data', 'classic_idle.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_idle.zip'))
            _CLASSIC_IDLE = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _CLASSIC_IDLE = zipfile.ZipFile(c)
                        break
                    except Exception:
                        errlog.note()
    return _CLASSIC_IDLE or None


def _rgba(im):
    """已经是 RGBA 就直接用（convert 会再拷一份，8192×8192 的图一份 256 MB）。拿到的图只读，别改它。"""
    return im if im.mode == 'RGBA' else im.convert('RGBA')


class _Lazy:
    """还没解开的一张图：只知道大小和「怎么得到」，真要用时才 get()。（2026-12-20 省内存：赛马娘有上千帧，
    以前全部解开、整批裁剪、整批缩放，一位就要 3～4.4 GB）"""
    __slots__ = ('size', '_make')

    def __init__(self, size, make):
        self.size, self._make = tuple(size), make

    width = property(lambda self: self.size[0])
    height = property(lambda self: self.size[1])

    def get(self):
        im = self._make()
        if im.size != self.size:
            raise ValueError(f'图片大小和预计的不一样：{im.size} != {self.size}')
        return im


def _real(im):
    return im.get() if isinstance(im, _Lazy) else im


def _each_real(ims, fn):
    """按顺序对每张图做 fn(图)，图用完就放；几张几张地并行解（解 WebP、缩放时不占 Python 锁）。"""
    from concurrent.futures import ThreadPoolExecutor
    ims = list(ims)
    n = min(4, os.cpu_count() or 1)
    if n <= 1 or not any(isinstance(x, _Lazy) for x in ims):
        return [fn(_real(x)) for x in ims]
    out = []
    with ThreadPoolExecutor(max_workers=n) as ex:
        for i in range(0, len(ims), 16):
            for im in ex.map(_real, ims[i:i + 16]):
                out.append(fn(im))
    return out


def classic_idle(leader, pack=None):
    """这位赛马娘的 3D 渲染帧：(meta, [待机帧 PIL…], {动作: [表情帧 PIL…]}) 或 None。
    优先读取已整合在 .svpack 内 `idle/{id}/` 下的数据；不存在时回退读取外置 `影之诗赛马娘动画数据.zip`。"""
    from PIL import Image
    k = str(leader.get('id'))
    if pack is not None and pack.has(f'idle/{k}/meta.json'):
        prefix = f'idle/{k}/'
        read_bytes = pack.read
    else:
        z = _classic_idle_zip()
        if not z:
            return None
        prefix = f'{k}/'
        def read_bytes(name):
            with _IDLE_ZIP_LOCK:
                return z.read(name)
    try:
        meta = json.loads(read_bytes(f'{prefix}meta.json').decode('utf-8'))
        def lazy(name):
            with Image.open(io.BytesIO(read_bytes(name))) as im:         # 只看大小，不解开
                size = im.size
            return _Lazy(size, lambda: Image.open(io.BytesIO(read_bytes(name))).convert('RGBA'))
        frames = [lazy(f'{prefix}{i:03d}.webp') for i in range(meta['frames'])]
        emotes = {c: [lazy(f'{prefix}e/{c}/{i:03d}.webp') for i in range(e['frames'])]
                  for c, e in (meta.get('emotes') or {}).items()}
        eh = meta.get('evo_hi') or {}
        hi = [lazy(f'{prefix}x/{i:03d}.webp') for i in range(eh.get('frames', 0))]
        eb = meta.get('evo_bg') or {}
        if eb:
            meta['_evo_bg'] = [Image.open(io.BytesIO(read_bytes(f'{prefix}eb/{i:03d}.webp'))).convert('RGBA') for i in range(eb.get('frames', 0))]
    except KeyError:
        return None
    sp = None
    if meta.get('spine') and os.environ.get('UMA_SPINE'):
        try:
            sp = (json.loads(read_bytes(f'{prefix}s/skel.json').decode('utf-8')),
                  Image.open(io.BytesIO(read_bytes(f'{prefix}s/page.webp'))).convert('RGBA'))
        except KeyError:
            sp = None
    if sp:
        n = sanitize_spine_anims(sp[0])
        if n:
            print(f'[一代主战者] 骨骼待机动作清理拟合退化的关键帧 {n} 个', flush=True)
        ne = freeze_uma_eyes(sp[0]) if UMA_FREEZE_EYES else 0
        if ne:
            print(f'[一代主战者] 赛马娘表情里眼部骨骼保持睁眼姿势 {ne} 根', flush=True)
        nc = clean_uma_spine(sp[0], sp[1], _real(frames[0]), meta)
        if nc:
            print(f'[一代主战者] 赛马娘骨骼背面剔除与前后层重排处理 {nc} 项', flush=True)
    return (meta, frames, emotes, hi, sp) if frames else None


def _alpha_bbox(im):
    return im.getchannel('A').point(lambda v: 255 if v > 8 else 0).getbbox()


def _crop_lazy(im, box):
    if not isinstance(im, _Lazy):
        return im.crop(box)
    return _Lazy((box[2] - box[0], box[3] - box[1]), lambda: im.get().crop(box))


def _tight_crop_frames(fs, rect, pad=2, uniform=False):
    """按非透明像素（A>8）裁边，并换算每帧在 1024 立绘坐标中的精确 [x0,y0,x1,y1]。
    uniform=True 时整段共用所有帧的并集包围盒（消除 60fps 待机逐帧裁边宽高跳变引起的亚像素抖动）。"""
    rx0, ry0, rx1, ry1 = rect
    out_fs, out_rects = [], []
    if uniform and fs:
        fw, fh = fs[0].size
        ub = None
        for bb in _each_real(fs, _alpha_bbox):
            if bb:
                ub = bb if ub is None else (min(ub[0], bb[0]), min(ub[1], bb[1]), max(ub[2], bb[2]), max(ub[3], bb[3]))
        if not ub:
            ub = (0, 0, min(4, fw), min(4, fh))
        else:
            ub = (max(0, ub[0] - pad), max(0, ub[1] - pad), min(fw, ub[2] + pad), min(fh, ub[3] + pad))
        kx, ky = (rx1 - rx0) / fw, (ry1 - ry0) / fh
        ur = (rx0 + ub[0] * kx, ry0 + ub[1] * ky, rx0 + ub[2] * kx, ry0 + ub[3] * ky)
        for fr in fs:
            out_fs.append(_crop_lazy(fr, ub))
            out_rects.append(ur)
        return out_fs, out_rects
    for fr, bb in zip(fs, _each_real(fs, _alpha_bbox)):
        fw, fh = fr.size
        if not bb:
            bb = (0, 0, min(4, fw), min(4, fh))
        else:
            bx0, by0, bx1, by1 = bb
            bb = (max(0, bx0 - pad), max(0, by0 - pad), min(fw, bx1 + pad), min(fh, by1 + pad))
        kx, ky = (rx1 - rx0) / fw, (ry1 - ry0) / fh
        out_fs.append(_crop_lazy(fr, bb))
        out_rects.append((rx0 + bb[0] * kx, ry0 + bb[1] * ky, rx0 + bb[2] * kx, ry0 + bb[3] * ky))
    return out_fs, out_rects


def static_idle(sv1, leader, img, atlas_text, kind='class', budget=None, pack=None, hq=False):
    """3D 渲染帧排进贴图（_repack_static）、加进一代骨骼（3.8 dict，原地修改）。新插槽 IDLE_SLOT 放在 body 上面：
    一代 idle 动作改成逐帧切换待机帧（body 不显示）；战斗模型（class）里有渲染帧的表情动作（greet、damage……）也换成逐帧
    切换（只有战斗里看得到的上半身）；其余动作把 IDLE_SLOT 关掉、照旧用官方立绘。
    对战立绘（vs）用不到进化过场，进化帧直接去掉（vs 包更小，腾出地方放待机帧）。返回 (新贴图, 新图集文本) 或 None。"""
    got = classic_idle(leader, pack=pack)
    if not got:
        return None
    meta, frames, emotes, hi, sp = got
    if kind != 'class':
        emotes, hi = {}, []
    if sp and not os.environ.get('UMA_SPINE'):
        sp = None
    if sp:
        # 骨骼动画版（仅在 UMA_SPINE=1 时启用）：待机和表情都用骨骼网格
        frames, emotes = [], {}
    skins = sv1.get('skins') or []
    if isinstance(skins, dict):
        return None
    default = next((s for s in skins if s.get('name') == 'default'), None)
    atts = (default or {}).get('attachments') or {}
    body = atts.get('body', {}).get('body')
    if not body or 'idle' not in sv1.get('animations', {}):
        return None
    bx0, by0, bx1, by1 = meta['box']
    w, h = bx1 - bx0, by1 - by0
    if abs(body.get('width', 0) - w) > 1 or abs(body.get('height', 0) - h) > 1:
        return None                              # 数据包和渲染数据不是同一批做的，位置对不上就不用
    idle_rect = list(meta['rect'])
    view = meta.get('view')
    if frames and kind == 'class' and view and idle_rect[1] < view < idle_rect[3] - 8:
        # 战斗里只看得到上半身（屏幕下沿以下看不见）：待机帧也只留这一段，底边淡出，省下贴图给表情帧
        frames, idle_rect = _crop_view(frames, idle_rect, view)
    s_idle = frames[0].width / (idle_rect[2] - idle_rect[0]) if frames else 1.0
    idle_rects = []
    if frames:
        frames, idle_rects = _tight_crop_frames(frames, idle_rect, uniform=True)
    names = [f'{IDLE_SLOT}_{i:03d}' for i in range(len(frames))]
    evo_bg = meta.get('_evo_bg') if kind == 'class' else None
    drop_evolve = kind != 'class'
    # 画质按目标包大小分配：已恢复 1 级 mip，不再扣减 MIP_COST；细分骨骼 JSON 较大时扣除超出的压缩体积以稳进原包预算
    sp_extra = 0
    if sp:
        sp_json_len = len(json.dumps(sp[0], ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
        sp_extra = max(0, int(sp_json_len * 0.135) - 650000)
    eff_budget = max(int((budget or DEFAULT_BUDGET) * 0.45), (budget or DEFAULT_BUDGET) - sp_extra)
    # 逐帧紧致裁边去掉了透明空白，纯实色 3D 帧在 BC7+LZMA 下约 1.70 像素/字节（略低于含大面积透明留白的 2.22）
    px_per_byte = 1.70 if (kind == 'class' and frames) else PX_PER_BYTE.get(kind, 4.4)
    cap = eff_budget * px_per_byte
    regs = _atlas_regions(img, atlas_text) or []
    if evo_bg and any(n_.startswith('evolve_') for n_, _w, _h in regs):
        # 数据里的进化背景层（eb/，192 像素的远景缩略）进游戏只剩 96 像素、再拉满全屏：背景糊成一片，里面的人物被放大成
        # 一个巨大的模糊人影，和前面的高清人物层对不上（2026-12-08 赛马娘进化动画背景重了一层很糊的，原本的进化
        # 动画背景也没了）。一代原图集里有原版进化整帧（1024 像素，和高清人物层同一构图）时改用它当背景层
        evo_bg = None
    a0 = sum(w_ * h_ for n_, w_, h_ in regs if not n_.startswith('evolve_'))
    aev = 0 if (drop_evolve or evo_bg) else sum(w_ * h_ for n_, w_, h_ in regs if n_.startswith('evolve_'))
    aeb = sum(fr.width * fr.height for fr in evo_bg) if evo_bg else 0.0
    idle_max = (1.5 if hq else 1.0) if kind == 'class' else 2.0          # hq 下允许待机发挥原生 1.5x；入场立绘最高 2.0x
    t_idle = min(s_idle, idle_max)
    groups = [(frames, t_idle / s_idle)] if frames else []
    emote_max = 1.5 if hq else 1.0
    emo_rects = {}
    for c, fs in emotes.items():
        r = meta['emotes'][c]['rect']
        s_e = fs[0].width / (r[2] - r[0])
        fs_t, rects_t = _tight_crop_frames(fs, r)
        emotes[c] = fs_t
        emo_rects[c] = rects_t
        groups.append((fs_t, min(s_e, emote_max) / s_e))
    k_hi = 0.0
    hi_map = (meta.get('evo_hi') or {}).get('keys')
    has_tight_rects = bool((meta.get('evo_hi') or {}).get('rects'))
    if hi:
        if sp and len(hi) > 12 and not has_tight_rects:
            # 非逐帧紧致裁边时，把 47 帧抽帧保留 11 帧关键帧省体积
            n_hi = len(hi)
            kept_hi = [i for i in range(n_hi) if i % 5 == 0 or i == n_hi - 1]
            hi_map, j_hi = [], 0
            for i in range(n_hi):
                while j_hi + 1 < len(kept_hi) and kept_hi[j_hi + 1] <= i:
                    j_hi += 1
                hi_map.append(j_hi)
            hi = [hi[i] for i in kept_hi]
        rh = meta['evo_hi']['rect']
        s_h = hi[0].width / (rh[2] - rh[0])
        k_hi = min(s_h, EVOHI_MAX * (0.94 if sp else 1.0)) / s_h
        aev *= 0.36                              # 有高清人物层时，低清整帧只剩模糊的背景，最多 0.6 倍
    room = max(cap - a0 - (750000 if evo_bg else 0), 1.0)
    k_sp = 1.0
    if sp:
        # 骨骼动画的图集是待机和表情的全部画面，最优先：有其它帧竞争时最多占 70%，独占（如 vs）时允许吃到 98%
        a_sp = sp[1].width * sp[1].height
        sp_share = 0.70 if (hi or frames or emotes) else 0.98
        k_sp = max(0.5, min(1.0, (room * sp_share / a_sp) ** 0.5))
        room = max(room - a_sp * k_sp * k_sp, 1.0)
    aoth = aev + aeb + sum(sum(fr.width * fr.height for fr in fs) * k * k for fs, k in groups)
    ahi = (sum(fr.width * fr.height for fr in hi) * k_hi * k_hi) if hi else 0.0
    # 高画质(hq)模式保留完整表情帧（避免10fps/7.5fps卡顿）；仅非hq或极端爆面积时抽帧到 10fps
    if emotes and (not hq or aoth + ahi > room * 6.0):
        meta = dict(meta, emotes={c: dict(e) for c, e in meta['emotes'].items()})
        for idx_c, c in enumerate(list(emotes)):
            fs, rects_c, e = emotes[c], emo_rects[c], meta['emotes'][c]
            n_ = len(fs)
            kept = [i for i in range(n_) if i % 3 != 2 or i == n_ - 1]
            newi, j = [], 0
            for i in range(n_):
                while j + 1 < len(kept) and kept[j + 1] <= i:
                    j += 1
                newi.append(j)
            fs_k = [fs[i] for i in kept]
            emotes[c] = fs_k
            emo_rects[c] = [rects_c[i] for i in kept]
            e['keys'] = [newi[i] for i in e['keys']]
            e['frames'] = len(kept)
            off = 1 if frames else 0
            groups[off + idx_c] = (fs_k, groups[off + idx_c][1])
        aoth = aev + aeb + sum(sum(fr.width * fr.height for fr in fs) * k * k for fs, k in groups)
    f = max(0.3, min(1.0, (room / max(aoth + ahi, 1.0)) ** 0.5))
    # 进化过场的高清人物层全屏显示，最需要清楚：画质系数比其它的高 HI_PRIORITY 倍（到 1 为止），严格受 room 上限约束不挤爆 BC7
    fe = min(1.0, f * HI_PRIORITY) if hi else f
    if hi:
        eb_budget = aeb if evo_bg else 0.0
        fe = min(fe, (max(room - eb_budget - aev * 0.36, 1.0) / max(ahi, 1.0)) ** 0.5)
        fe = max(0.3, min(1.0, fe))
        f = max(0.3, min(1.0, (max(room - ahi * fe * fe, 1.0) / max(aoth, 1.0)) ** 0.5))
    # 战斗待机常驻画面优先保清：在总预算不变的前提下给 idle 1.15 倍加权（最多 1.0），从表情均摊少量面积
    f_idle = f
    if frames and emotes and f < 0.99:
        a_idle = sum(fr.width * fr.height for fr in frames) * (groups[0][1] ** 2)
        a_emo = max(1.0, aoth - aev - aeb - a_idle)
        f_idle = min(1.0, f * 1.20)
        rem_emo = max(0.09 * a_emo, (aoth - aev - aeb) * f * f - a_idle * f_idle * f_idle)
        f = max(0.3, min(1.0, (rem_emo / a_emo) ** 0.5))
    align_m = _atlas_align(img, atlas_text)
    forced_w = None
    while True:
        tiles = [(nm, _scaled(fr, groups[0][1] * f_idle, align=align_m)) for nm, fr in zip(names, frames)]
        if sp:
            tiles.append(('uma_all', _scaled(sp[1], k_sp)))   # 骨骼动画的贴图（网格的贴图坐标相对区域，缩放不影响）
        for (c, fs), (_fs, k) in zip(emotes.items(), groups[1:]):
            tiles += [(f'emo_{c}_{i:03d}', _scaled(fr, k * f, align=align_m)) for i, fr in enumerate(fs)]
        if evo_bg:
            tiles += [(f'evolve_{i:03d}', fr) for i, fr in enumerate(evo_bg)]
        tiles += [(f'{EVOHI_SLOT}_{i:03d}', _scaled(fr, k_hi * fe, sharpen=True, align=align_m)) for i, fr in enumerate(hi)]
        keep = max(0.4, min(0.6, f)) if hi else max(0.5, min(1.0, f))
        area = a0 + (aev / (0.36 if hi else 1.0)) * keep * keep + sum(t.width * t.height for _n, t in tiles)
        width = forced_w or (16384 if area * 1.1 > 8192 * 15000 else 8192 if area * 1.1 > 4096 * 15000 else None)
        # 太高、还能再缩的先不真的画出来（只排位置）
        packed = _repack_static(img, atlas_text, tiles, drop_evolve or bool(evo_bg), keep, width,
                                accept=lambda _w, h_: h_ <= 16384 or (f <= 0.3 and fe <= 0.3))
        if packed is None:
            return None
        canvas, text = packed
        if canvas.height <= 16384 or (f <= 0.3 and fe <= 0.3):
            break
        if canvas.width < 16384:
            forced_w = 16384
            continue
        forced_w = None
        f, f_idle, fe, k_sp = max(0.3, f * 0.85), max(0.3, f_idle * 0.85), max(0.3, fe * 0.85), max(0.5, k_sp * 0.9)    # 贴图边长超过 16384（显卡上限）再缩
    print(f'[一代主战者] {kind} 渲染帧画质 {f:.2f}(待机{f_idle:.2f})，进化人物层 {fe:.2f}，骨骼动画贴图 {k_sp:.2f}（目标包 {(budget or 0) >> 10} KB，'
          f'贴图 {canvas.width}×{canvas.height}）', flush=True)
    if evo_bg:
        sv1['_wide_cutin'] = True
    if drop_evolve:
        atts.pop('evolve', None)
        sv1['slots'] = [s for s in sv1.get('slots', []) if s.get('name') != 'evolve']
        for a in sv1['animations'].values():
            (a.get('slots') or {}).pop('evolve', None)

    def place(rect):
        # 帧画面中心换到骨骼坐标（官方立绘裁切框左上角 = 骨骼 (-w/2, h)，y 向上）
        rx0, ry0, rx1, ry1 = rect
        return {'x': round((rx0 + rx1) / 2 - bx0 - w / 2, 2), 'y': round(h - ((ry0 + ry1) / 2 - by0), 2),
                'width': rx1 - rx0, 'height': ry1 - ry0}
    slots = sv1.setdefault('slots', [])
    bi = next((i for i, s in enumerate(slots) if s.get('name') == 'body'), len(slots) - 1)
    if sp:
        _merge_spine(sv1, sp[0], bx0, by0, w, h)
        slots = sv1['slots']
    slots.insert(bi + 1, {'name': IDLE_SLOT, 'bone': 'root'})
    mine = {nm: place(r_) for nm, r_ in zip(names, idle_rects)}
    for c in emotes:
        mine.update({f'emo_{c}_{i:03d}': place(r_) for i, r_ in enumerate(emo_rects[c])})
    default.setdefault('attachments', {})[IDLE_SLOT] = mine
    ev0 = (atts.get('evolve') or {}).get('evolve_000')
    if evo_bg and ev0:
        ev_atts = atts.setdefault('evolve', {})
        base_ev = {'x': ev0['x'], 'y': ev0['y'], 'width': ev0.get('width', 1024), 'height': ev0.get('height', ev0.get('width', 1024))}
        for nm_old in [k_ for k_ in list(ev_atts) if k_.startswith('evolve_') and int(k_[7:]) >= len(evo_bg)]:
            ev_atts.pop(nm_old, None)
        for i_eb in range(len(evo_bg)):
            ev_atts.setdefault(f'evolve_{i_eb:03d}', dict(base_ev))
    if hi and ev0:
        # 进化过场的高清人物层：和进化整帧一一对应（支持逐帧紧致 rects）
        rects_hi = (meta.get('evo_hi') or {}).get('rects')
        rh0 = meta['evo_hi']['rect']
        ex, ey, ew = ev0['x'], ev0['y'], ev0.get('width', 1024)
        kk = ew / 1024.0
        def _hi_att(idx):
            rh = rects_hi[idx] if rects_hi and idx < len(rects_hi) else rh0
            return {'x': round(ex + ((rh[0] + rh[2]) / 2 - 512) * kk, 2),
                    'y': round(ey - ((rh[1] + rh[3]) / 2 - 512) * kk, 2),
                    'width': round((rh[2] - rh[0]) * kk, 2),
                    'height': round((rh[3] - rh[1]) * kk, 2)}
        default['attachments'][EVOHI_SLOT] = {f'{EVOHI_SLOT}_{i:03d}': _hi_att(i) for i in range(len(hi))}
        ei = next((i for i, s_ in enumerate(slots) if s_.get('name') == 'evolve'), len(slots) - 1)
        slots.insert(ei + 1, {'name': EVOHI_SLOT, 'bone': 'root'})
    anims = sv1['animations']
    for a in anims.values():
        a.setdefault('slots', {})[IDLE_SLOT] = {'attachment': [{'time': 0, 'name': None}]}
        ev = (a['slots'].get('evolve') or {}).get('attachment')
        if evo_bg and ev0 and ev and any(k_.get('name') for k_ in ev):
            eb_fps = float((meta.get('evo_bg') or {}).get('fps', 15))
            n_eb = len(evo_bg)
            ev_new = [{'time': round(i_eb / eb_fps, 4), 'name': f'evolve_{i_eb:03d}'} for i_eb in range(n_eb)]
            ev_new.append({'time': round(n_eb / eb_fps, 4), 'name': None})
            a['slots']['evolve'] = {'attachment': ev_new}
            if hi:
                eh_fps = float((meta.get('evo_hi') or {}).get('fps', eb_fps))
                eh_keys = hi_map if hi_map is not None else list(range(len(hi)))
                ks_ev, last_ev = [], object()
                for t_i, hi_i in enumerate(eh_keys):
                    nm_new = f'{EVOHI_SLOT}_{hi_i:03d}' if hi_i < len(hi) else None
                    if nm_new != last_ev:
                        ks_ev.append({'time': round(t_i / eh_fps, 4), 'name': nm_new})
                        last_ev = nm_new
                ks_ev.append({'time': round(len(eh_keys) / eh_fps, 4), 'name': None})
                a['slots'][EVOHI_SLOT] = {'attachment': ks_ev}
        elif hi and ev0:
            if ev and any(k_.get('name') for k_ in ev) and (meta.get('evo_hi') or {}).get('fps') and hi_map is not None:
                # 新数据：高清人物层自带按时间排的帧号表（30 帧/秒），和原版整帧（15 帧/秒）各按自己的时间播
                eh_fps = float(meta['evo_hi']['fps'])
                ks_ev, last_ev = [], object()
                for t_i, hi_i in enumerate(hi_map):
                    nm_new = f'{EVOHI_SLOT}_{hi_i:03d}' if 0 <= hi_i < len(hi) else None
                    if nm_new != last_ev:
                        ks_ev.append({'time': round(t_i / eh_fps, 4), 'name': nm_new})
                        last_ev = nm_new
                ks_ev.append({'time': round(len(hi_map) / eh_fps, 4), 'name': None})
                a['slots'][EVOHI_SLOT] = {'attachment': ks_ev}
            elif ev:
                ks_ev, last_ev = [], object()
                for k_ in ev:
                    nm_k = k_.get('name')
                    if nm_k and hi_map is not None:
                        try:
                            nm_new = f'{EVOHI_SLOT}_{hi_map[int(nm_k.rsplit("_", 1)[-1])]:03d}'
                        except (ValueError, IndexError):
                            nm_new = EVOHI_SLOT + nm_k[len('evolve'):]
                    else:
                        nm_new = (EVOHI_SLOT + nm_k[len('evolve'):]) if nm_k else None
                    if nm_new != last_ev:
                        ks_ev.append({'time': k_['time'], 'name': nm_new})
                        last_ev = nm_new
                a['slots'][EVOHI_SLOT] = {'attachment': ks_ev}
            else:
                a['slots'][EVOHI_SLOT] = {'attachment': [{'time': 0, 'name': None}]}
    fps = float(meta['fps'])
    n = len(frames)
    if n:
        keys = [{'time': round(i / fps, 4), 'name': names[i]} for i in range(n)]
        keys.append({'time': round(n / fps, 4), 'name': names[0]})     # 动作长度正好一圈，循环接得上
        anims['idle'] = {'slots': {'body': {'attachment': [{'time': 0, 'name': None}]}, IDLE_SLOT: {'attachment': keys}}}
    for c in emotes:
        e = meta['emotes'][c]
        efps = float(e['fps'])
        ks, last = [], None
        for t, i in enumerate(e['keys']):
            if i != last:                       # 停住不动的那几帧只记一次
                ks.append({'time': round(t / efps, 4), 'name': f'emo_{c}_{i:03d}'})
                last = i
        end = round((len(e['keys']) - 1) / efps, 4)
        if ks[-1]['time'] < end:
            ks.append({'time': end, 'name': ks[-1]['name']})       # 动作长度 = 一代原动作长度
        anims[c] = {'slots': {'body': {'attachment': [{'time': 0, 'name': None}]}, IDLE_SLOT: {'attachment': ks}}}
    return canvas, text


UMA_RESHOW = 0.25       # 进化等「赛马娘缩成 0」的动作，结尾这么多秒里把赛马娘淡入回来


def _anim_end(a):
    """4.2 JSON 动作的时长（所有关键帧里最大的 time）。"""
    t = 0.0

    def walk(x):
        nonlocal t
        if isinstance(x, dict):
            if isinstance(x.get('time'), (int, float)):
                t = max(t, float(x['time']))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(a)
    return t


def _draw_decode(setup, offsets):
    """Spine drawOrder 偏移 → 这一帧的完整插槽顺序（照 Spine 运行库）。"""
    n = len(setup)
    pos = {s: i for i, s in enumerate(setup)}
    order = [-1] * n
    unchanged = []
    orig = 0
    for e in sorted(offsets, key=lambda e: pos[e['slot']]):
        si = pos[e['slot']]
        while orig != si:
            unchanged.append(orig)
            orig += 1
        order[orig + e['offset']] = orig
        orig += 1
    while orig < n:
        unchanged.append(orig)
        orig += 1
    ui = len(unchanged)
    for i in range(n - 1, -1, -1):
        if order[i] == -1:
            ui -= 1
            order[i] = unchanged[ui]
    return [setup[i] for i in order]


def _draw_encode(setup, order):
    """完整插槽顺序 → Spine drawOrder 偏移（先试只写变了位置的，解不回来就全写）。"""
    pos = {s: i for i, s in enumerate(setup)}
    offs = [{'slot': s, 'offset': i - pos[s]} for i, s in enumerate(order)]
    offs.sort(key=lambda e: pos[e['slot']])
    short = [e for e in offs if e['offset']]
    if _draw_decode(setup, short) == order:
        return short
    return offs


def uma_front(skel):
    """赛马娘手臂提到最前：数据包按 3D 深度逐帧算好「哪几个手臂/手插槽此时在身前」（动作里的 umaFront），
    这里按最终的插槽列表把它们移到赛马娘所有插槽的最前面，其余插槽保持冻结的顺序（不会像逐帧 drawOrder 那样让耳朵闪）。
    （2026-12-04：黄金船称赞/吃惊时手被身体、蝴蝶结挡住，碎成一片片。）
    有这个标记时，其它没有 drawOrder 的动作补一个「回到默认顺序」的起始帧，免得做完表情手一直停在前面。返回改了几个动作。"""
    anims = skel.get('animations') or {}
    for s in skel.get('slots') or []:
        s.pop('umaDyn', None)                     # 数据包内部用的标记，不写进游戏的骨骼
    if not any('umaFront' in a for a in anims.values()):
        return 0
    slots = skel.get('slots') or []
    setup = [s['name'] for s in slots]
    uma = [s['name'] for s in slots if s.get('bone') == 'uma']
    n = 0
    for a in anims.values():
        keys = a.pop('umaFront', None)
        if keys is None:
            a.setdefault('drawOrder', [{'time': 0}])
            continue
        do = []
        for k in keys:
            fs = set(k.get('slots') or [])
            front = [x for x in setup if x in fs]
            t = k.get('time', 0)
            if not front or not uma:
                do.append({'time': t})
                continue
            rest = [x for x in setup if x not in fs]
            last = next((x for x in reversed(uma) if x not in fs), None)
            p = rest.index(last) + 1 if last else len(rest)
            offs = _draw_encode(setup, rest[:p] + front + rest[p:])
            do.append({'time': t, 'offsets': offs} if offs else {'time': t})
        a['drawOrder'] = do
        n += 1
    return n


def uma_reshow(skel):
    """赛马娘骨骼动画版：进化（10_extra_*）这类动作把赛马娘缩成 0、换成全屏进化画面，
    原来动作结束时露出来的是官方静态立绘（body），而且游戏没马上切回待机时就一直是静态图/空的
    （2026-12-04 进化之后、用表情时模型消失）。改成：结尾 UMA_RESHOW 秒把赛马娘淡入回来，
    静态立绘保持隐藏。返回改了几个动作。"""
    if not any(b.get('name') == 'uma' for b in skel.get('bones', [])):
        return 0
    att0 = {s_['name']: s_.get('attachment') for s_ in skel.get('slots', []) if s_.get('bone') == 'uma'}
    n = 0
    for name, a in (skel.get('animations') or {}).items():
        if not name.startswith('10_'):
            continue                              # 只管进化（10_extra_*）：其它动作该显示什么由 _merge_spine 决定
        sc = ((a.get('bones') or {}).get('uma') or {}).get('scale')
        if not sc or sc[0].get('x', 1) != 0:
            continue
        end = _anim_end(a)
        if end <= UMA_RESHOW:
            continue
        t0 = round(end - UMA_RESHOW, 4)
        # 阶梯曲线：t0 之前一直是 0，t0 直接回到原尺寸（这时全屏进化画面正在淡出，盖着它，不会像「蹦出来」）
        a['bones']['uma']['scale'] = [{'x': 0, 'y': 0, 'curve': 'stepped'}, {'time': t0, 'x': 1, 'y': 1}]
        sl = a.setdefault('slots', {})
        for sn, att in att0.items():
            if att:
                tl = sl.setdefault(sn, {}).setdefault('attachment', [])
                tl[:] = [k for k in tl if k.get('time', 0) < t0] + [{'time': t0, 'name': att}]
        body = sl.get('body', {}).get('attachment')
        if body:
            sl['body']['attachment'] = [{'time': 0, 'name': None}]
        n += 1
    return n


UMA_RESULT_SCALE = 1.58
UMA_RESULT_BOTTOM = -305.0


def uma_result_scale(skel, scale=UMA_RESULT_SCALE, y_bot=UMA_RESULT_BOTTOM):
    """仅赛马娘结算动画（11_result_* / 12_result_*）：战斗框下半身在腰部淡出，结算大图里会显得矮半截；
    按实际用到的 idle3d 帧世界坐标统一放大并把淡出底边对齐到结算屏幕下沿（y_bot），不影响待机和其它主战者。"""
    bones = skel.get('bones') or []
    if not bones:
        return 0
    root = bones[0]
    rn = root.get('name')
    if not rn:
        return 0
    skins = skel.get('skins') or []
    default = next((s for s in skins if s.get('name') == 'default'), None) if isinstance(skins, list) else None
    idle_atts = ((default or {}).get('attachments') or {}).get(IDLE_SLOT)
    if not idle_atts:
        return 0
    res_anims = [(an, a) for an, a in (skel.get('animations') or {}).items()
                 if an.startswith(('11_result_', '12_result_'))]
    if not res_anims:
        return 0
    used = []
    for _an, a in res_anims:
        for k in ((a.get('slots') or {}).get(IDLE_SLOT) or {}).get('attachment') or []:
            nm = k.get('name')
            if nm and nm in idle_atts:
                used.append(idle_atts[nm])
    if not used:
        used = [next(iter(idle_atts.values()))]
    ax_c = (min(u['x'] - u['width'] / 2 for u in used) + max(u['x'] + u['width'] / 2 for u in used)) / 2
    ay_bot = min(u['y'] - u['height'] / 2 for u in used)
    tx = round((1.0 - scale) * ax_c, 3)
    ty = round(y_bot - float(root.get('y', 0)) - scale * ay_bot, 3)
    s_val = round(scale, 4)
    n = 0
    anims = skel.get('animations') or {}
    for an, a in res_anims:
        a = anims[an] = _jcopy(a)                    # 结算动作可能和 00_idle 共享对象，先深拷贝再修改
        bt = a.setdefault('bones', {}).setdefault(rn, {})
        if 'translate' in bt:
            for k in bt['translate']:
                k['x'] = round(k.get('x', 0) + tx, 3)
                k['y'] = round(k.get('y', 0) + ty, 3)
        else:
            bt['translate'] = [{'time': 0, 'x': tx, 'y': ty}]
        if 'scale' in bt:
            for k in bt['scale']:
                k['x'] = round(k.get('x', 1) * s_val, 4)
                k['y'] = round(k.get('y', 1) * s_val, 4)
        else:
            bt['scale'] = [{'time': 0, 'x': s_val, 'y': s_val}]
        n += 1
    return n


def _merge_spine(sv1, sk, bx0, by0, w, h):
    """骨骼动画版（Spine 3.8 dict：骨骼 b0…、插槽/附件 p…、网格 path=all、坐标 x = 立绘像素 x − 512、y = 1024 − 像素 y）
    并进赛马娘静态骨骼 sv1（原地修改）：骨骼挂在新的 uma 骨骼下（换算到 sv1 的坐标：官方立绘裁切框左上角 = (−w/2, h)），
    插槽插在 body 后面（前后顺序时间轴的偏移量是相对位置，整块插进去仍然对），网格里的骨骼序号按合并后的顺序改。
    骨骼动画里有的动作（待机、表情）换成它的、隐藏官方立绘；其余动作（进化等）把 uma 缩成 0 藏起来。"""
    bones = sv1['bones']
    base = len(bones)
    bones.append({'name': 'uma', 'parent': bones[0]['name'], 'x': round(512 - bx0 - w / 2, 3), 'y': round(h - 1024 + by0, 3)})
    nb = len(sk['bones']) - 1
    for j in range(nb):
        sb = sk['bones'][j + 1]
        b = {'name': f'u{sb["name"]}', 'parent': 'uma'}
        if sb.get('x'):
            b['x'] = sb['x']
        if sb.get('y'):
            b['y'] = sb['y']
        bones.append(b)
    ren = lambda n_: 'u' + n_  # noqa: E731
    slots = sv1['slots']
    bi = next((i for i, s_ in enumerate(slots) if s_.get('name') == 'body'), len(slots) - 1)
    mine = []
    for s_ in sk['slots']:
        d_ = dict(s_, name=ren(s_['name']), bone='uma')
        if d_.get('attachment'):                  # 动态插槽初始可能没有附件（null），保持为空
            d_['attachment'] = ren(d_['attachment'])
        else:
            d_.pop('attachment', None)
        mine.append(d_)
    sv1['slots'] = slots[:bi + 1] + mine + slots[bi + 1:]
    default = next(s_ for s_ in sv1['skins'] if s_.get('name') == 'default')
    src = next(s_ for s_ in sk['skins'] if s_.get('name') == 'default')
    have = {s_['name'] for s_ in sk['slots']}
    for sn, atts in src['attachments'].items():
        if sn not in have or not atts:            # 插槽已不存在：皮肤里留着会让整个骨骼加载失败
            continue
        out = {}
        for an, att in atts.items():
            att = dict(att, path='uma_all')
            v = list(att['vertices'])
            i = 0
            while i < len(v):                     # 带权重的顶点：[骨骼数, (骨骼序号, x, y, 权重)…]
                c = int(v[i])
                for m in range(c):
                    v[i + 1 + 4 * m] = int(v[i + 1 + 4 * m]) - 1 + base + 1
                i += 1 + 4 * c
            att['vertices'] = v
            out[ren(an)] = att
        default['attachments'][ren(sn)] = out
    anims = sv1['animations']
    for an, a in sk['animations'].items():
        na = {'bones': {ren(bn): tl for bn, tl in a.get('bones', {}).items()},
              'slots': {'body': {'attachment': [{'time': 0, 'name': None}]}}}
        na['bones']['uma'] = {'scale': [{'time': 0, 'x': 1, 'y': 1}]}
        for sn, tls in (a.get('slots') or {}).items():  # 动态剔除插槽的附件切换（插槽名、附件名都要换成合并后的）
            if sn not in have:
                continue
            na['slots'][ren(sn)] = {kind: ([dict(k, name=ren(k['name']) if k.get('name') else None) for k in keys]
                                           if kind == 'attachment' else keys) for kind, keys in tls.items()}
        if a.get('umaFront'):                     # 数据包里按 3D 深度算好的「手臂在身前」时间段（插槽名换成合并后的）
            na['umaFront'] = [{'time': k.get('time', 0), 'slots': [ren(x) for x in k.get('slots', [])]}
                              for k in a['umaFront']]
        # 不拷贝逐帧 drawOrder：导出器按每帧深度估的前后顺序噪声很大（待机 95 帧里有几千次插槽互换），
        # 头发丝/耳朵会一帧在前一帧在后地跳（2026-12-02 头顶的耳朵一会在前面一会在后面）。
        # 冻结成固定的插槽顺序，所有动作都用同一套前后关系。
        anims[an] = na
    # 导出数据里缺的表情（黄金船只导出了 7 个动作）用她自己的待机动画顶上，全程都是骨骼动画，
    # 不退回官方静态立绘（2026-12-04：曼城茶座 11 个动作齐全所以从来没这个问题）
    emote_like = {'greet', 'damage', 'positive', 'positive_2', 'negative', 'negative_2', 'negative_2_a', 'shock',
                  'think', 'extra_2'}
    base_an = 'idle' if 'idle' in sk['animations'] else next(iter(sk['animations']), None)
    if base_an:
        for an in emote_like:
            if an in anims and an not in sk['animations']:
                na = _jcopy(anims[base_an])
                for k in ('events',):
                    if k in anims[an]:
                        na[k] = anims[an][k]
                anims[an] = na
    u_slots = [ren(s_['name']) for s_ in sk['slots'] if s_.get('attachment')]
    for an, a in anims.items():
        if an not in sk['animations'] and an not in emote_like:
            a.setdefault('bones', {})['uma'] = {'scale': [{'time': 0, 'x': 0, 'y': 0}]}
            sl_a = a.setdefault('slots', {})
            for usn in u_slots:
                sl_a.setdefault(usn, {'attachment': [{'time': 0, 'name': None}]})


# 跨模块的名字放在最后导入：子模块互相调用，此时本模块的函数都已定义，循环导入不会出错
from .uma_clean import (UMA_FREEZE_EYES, clean_uma_spine, freeze_uma_eyes, sanitize_spine_anims)  # noqa: E402
from .atlas import (DEFAULT_BUDGET, PX_PER_BYTE, _atlas_align, _atlas_regions, _crop_view,  # noqa: E402
                    _repack_static, _scaled)
