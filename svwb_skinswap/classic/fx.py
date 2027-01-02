"""一代主战者：二代进化特效移植、一代背景骨骼、一代专属进化粒子特效。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import io
import json
import math
import os
import re
import threading
import zipfile

from .. import errlog
from ._base import (_PKG_DIR, _jcopy)


# ------------------------------------------------------------------ 二代进化特效移植
# 二代每个皮肤的进化背景（全屏背景光、风、光环、魔法阵、烟雾……）都画在它自己的战斗骨骼里，换成一代骨骼后就没了
# （2026-12-01 现象：进化效果的背景也没了）。游戏外没法跑 Spine，所以打包时用官方运行库把每个二代战斗模型
# 进化动作里的特效层逐帧烘焙好（tools/build_classic_fx.py → data/wb_fx.zip：每帧的骨骼矩阵/顶点、颜色、显示哪张图），
# 替换时从玩家自己游戏里的二代贴图抠出这些图，拼到一代贴图下面，特效插槽和逐帧动画加进一代骨骼。
# 进化时要不要把被替换的二代主战者自己的特效叠到一代身上。2026-12-19：替换为一代主战者时候还是会有一部分
# 原主战的特效残留→ 关掉。叠上来的是目标（特殊皮肤则是借来的底子）的火焰、光环、魔法阵，还混着刀穗、戒指、袖子高光这些身上的零件，
# 和一代主战者对不上。一代自己的进化背景（merge_bg）和粒子（classic_pfx）不受影响。
WB_EVO_FX = False
FX_SCALE = 0.5            # 特效图大多是模糊的光，半分辨率放进贴图就够了（显示大小不变）
_WB_FX = None
_WB_FX_LOCK = threading.Lock()
_CLASSIC_BG_LOCK = threading.Lock()
_CLASSIC_PFX_LOCK = threading.Lock()


def _wb_fx_zip():
    global _WB_FX
    with _LAZY_LOCK:
        if _WB_FX is None:
            import sys
            cands = [os.path.join(_PKG_DIR, 'data', 'wb_fx.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'wb_fx.zip'))
            _WB_FX = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _WB_FX = zipfile.ZipFile(c)
                        break
                    except Exception:
                        errlog.note()
    return _WB_FX or None


def wb_fx_for(skel_bytes):
    """二代战斗骨骼（原版 .skel 字节）对应的烘焙特效；没有（9xxx 这类没有进化特效、或游戏更新换了骨骼）返回 None。"""
    import hashlib
    z = _wb_fx_zip()
    if not z:
        return None
    try:
        with _WB_FX_LOCK:
            raw = z.read(hashlib.sha1(skel_bytes).hexdigest() + '.json')
        return json.loads(raw)
    except KeyError:
        return None


def _bone_mat(b):
    r = math.radians(b.get('rotation', 0.0))
    shx, shy = math.radians(b.get('shearX', 0.0)), math.radians(b.get('shearY', 0.0))
    sx, sy = b.get('scaleX', 1.0), b.get('scaleY', 1.0)
    return (math.cos(r + shx) * sx, math.cos(r + math.pi / 2 + shy) * sy,
            math.sin(r + shx) * sx, math.sin(r + math.pi / 2 + shy) * sy, b.get('x', 0.0), b.get('y', 0.0))


def _decompose(a, b, c, d, x, y, prev_rot=None):
    """2x3 矩阵 → Spine 骨骼参数（旋转、缩放、Y 切变，X 切变为 0）。prev_rot：上一帧的旋转，展开成连续的角度。"""
    sx, sy = math.hypot(a, c), math.hypot(b, d)
    r = math.degrees(math.atan2(c, a)) if sx > 1e-9 else 0.0
    shy = (math.degrees(math.atan2(d, b)) - r - 90.0) if sy > 1e-9 else 0.0
    shy = (shy + 180.0) % 360.0 - 180.0
    if prev_rot is not None:
        r += round((prev_rot - r) / 360.0) * 360.0
    return r, sx, sy, shy, x, y


def _runs(vals):
    """逐帧的值 → 要留的帧（每段相同值的第一帧和最后一帧；中间线性插值不会走样）。"""
    keep = []
    n = len(vals)
    for i in range(n):
        if i == 0 or i == n - 1 or vals[i] != vals[i - 1] or vals[i] != vals[i + 1]:
            keep.append(i)
    return keep


def _pack_shelves(sizes, width):
    """简单货架装箱：[(w, h)] → [(x, y)]、总高。按高度从大到小排。"""
    order = sorted(range(len(sizes)), key=lambda i: -sizes[i][1])
    pos = [None] * len(sizes)
    x = y = row = 0
    for i in order:
        w, h = sizes[i]
        if x + w > width:
            x, y, row = 0, y + row + 2, 0
        pos[i] = (x, y)
        x += w + 2
        row = max(row, h)
    return pos, y + row


def graft_fx(d, fx, wb_img, img, atlas_text, prefix='wbfx', max_h=8192):
    """把烘焙的二代进化特效拼进一代骨骼 d（4.2 JSON，已摆放好）。wb_img：二代原贴图（预乘透明）；img：一代贴图（不预乘）。
    返回 (新贴图, 新图集文本, 加了几个特效插槽)；d 原地修改。"""
    import numpy as np
    from PIL import Image
    anims = d.get('animations') or {}
    alias = fx.get('alias') or {}

    def fx_key(n):
        k = alias.get(n, n)
        b = evolved_base(n) if k not in fx['anims'] else None
        return alias.get(b, b) if b else k        # 进化后版本（10_extra_a1_evol 等，2026-12-08）用原名的二代特效
    use = {n: fx['anims'][fx_key(n)] for n in anims if fx_key(n) in fx['anims']}
    if not use or not fx.get('slots'):
        return img, atlas_text, 0
    atts = fx['atts']
    used = sorted({a for fa in use.values() for tr in fa['tracks'].values() for a in tr['att'] if a is not None and a >= 0})
    if not used:
        return img, atlas_text, 0
    W2, H2 = fx['page']
    kx, ky = wb_img.width / W2, wb_img.height / H2
    # 1) 抠图：每张特效图按 UV 范围在二代贴图上取矩形（去掉预乘），缩到 FX_SCALE，装进一代贴图下面的新区域
    rect_of, rects, att_rect = {}, [], {}
    for ai in used:
        uv = atts[ai]['uv']
        us, vs = uv[0::2], uv[1::2]
        x0, x1 = int(math.floor(min(us) * W2 * kx)), int(math.ceil(max(us) * W2 * kx))
        y0, y1 = int(math.floor(min(vs) * H2 * ky)), int(math.ceil(max(vs) * H2 * ky))
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(wb_img.width, max(x1, x0 + 1)), min(wb_img.height, max(y1, y0 + 1))
        key = (x0, y0, x1, y1)
        if key not in rect_of:
            rect_of[key] = len(rects)
            rects.append(key)
        att_rect[ai] = rect_of[key]
    W1, H1 = img.size
    scale = 1.0 if fx.get('cam_space') else FX_SCALE
    while True:
        sizes = [(max(1, min(W1, round((x1 - x0) * scale))), max(1, round((y1 - y0) * scale))) for x0, y0, x1, y1 in rects]
        pos, hh = _pack_shelves(sizes, W1)
        if H1 + hh + 2 <= max_h or scale < 0.1:
            break
        scale *= 0.8
    newH = H1 + hh + 2
    newH += -newH % 4
    canvas = Image.new('RGBA', (W1, newH), (0, 0, 0, 0))
    canvas.paste(_rgba(img), (0, 0))
    wb = _rgba(wb_img)
    for i, (x0, y0, x1, y1) in enumerate(rects):
        c = np.asarray(wb.crop((x0, y0, x1, y1)), np.float32)
        a = c[..., 3:4]
        c[..., :3] = np.where(a > 0, np.clip(c[..., :3] * 255.0 / np.maximum(a, 1), 0, 255), 0)
        tile = Image.fromarray(np.uint8(c + 0.5), 'RGBA').resize(sizes[i], Image.LANCZOS)
        canvas.paste(tile, (pos[i][0], H1 + 2 + pos[i][1]))
    # 图集：页尺寸改成新尺寸，追加特效区域（和原图集同一种写法）。图集坐标不一定等于贴图像素
    # （数据包里很多是 8192 的坐标配 4096 的图，UV 按比例算），按图集自己的坐标系换算
    lines = atlas_text.replace('\r\n', '\n').rstrip('\n').split('\n')
    new_fmt = any(ln.startswith('bounds:') for ln in lines)
    ax, ay = 1.0, 1.0
    for i, ln in enumerate(lines):
        if ln.replace(' ', '').startswith('size:'):
            Wa, Ha = (float(v) for v in ln.split(':', 1)[1].split(','))
            ax, ay = Wa / W1, Ha / H1
            nh = round(newH * ay)
            lines[i] = f'size:{round(Wa)},{nh}' if new_fmt else f'size: {round(Wa)},{nh}'
            break
    for i in range(len(rects)):
        x, y = round(pos[i][0] * ax), round((H1 + 2 + pos[i][1]) * ay)
        w, h = max(1, round(sizes[i][0] * ax)), max(1, round(sizes[i][1] * ay))
        if new_fmt:
            lines += [f'{prefix}_r{i}', f'bounds:{x},{y},{w},{h}']
        else:
            lines += [f'{prefix}_r{i}', '  rotate: false', f'  xy: {x}, {y}', f'  size: {w}, {h}', f'  orig: {w}, {h}',
                      '  offset: 0, 0', '  index: -1']
    new_atlas = '\n'.join(lines) + '\n'
    # 2) 骨骼：若已有 cutin 骨骼且是 cam_space 粒子，直接挂在 cutin 下跟着己方/对手两套位置同步平移缩放；否则抵消根骨骼初始变换
    bones = d['bones']
    root = bones[0]
    if fx.get('cam_space') and any(b.get('name') == 'cutin' for b in bones):
        fxb = {'name': prefix, 'parent': 'cutin', 'x': 0, 'y': 0}
    else:
        a, b, c, dd, x, y = _bone_mat(root)
        det = a * dd - b * c
        if abs(det) < 1e-9:
            return img, atlas_text, 0
        ia, ib, ic, idd = dd / det, -b / det, -c / det, a / det
        r, sx, sy, shy, _, _ = _decompose(ia, ib, ic, idd, 0, 0)
        fxb = {'name': prefix, 'parent': root['name'], 'x': round(-(ia * x + ib * y), 3), 'y': round(-(ic * x + idd * y), 3)}
        if abs(r) > 1e-6:
            fxb['rotation'] = round(r, 4)
        if abs(sx - 1) > 1e-6:
            fxb['scaleX'] = round(sx, 6)
        if abs(sy - 1) > 1e-6:
            fxb['scaleY'] = round(sy, 6)
        if abs(shy) > 1e-6:
            fxb['shearY'] = round(shy, 4)
    bones.append(fxb)
    slots = d.setdefault('slots', [])
    behind, mid, front = [], [], []
    for i, sl in enumerate(fx['slots']):
        bones.append({'name': f'{prefix}_{i}', 'parent': prefix})
        sd = {'name': f'{prefix}_{i}', 'bone': f'{prefix}_{i}'}
        if sl.get('blend', 'normal') != 'normal':
            sd['blend'] = sl['blend']
        if sl.get('layer') == 'mid':
            mid.append(sd)
        elif sl.get('behind'):
            behind.append(sd)
        else:
            front.append(sd)
    nbg = next((i for i, x in enumerate(slots) if not x['name'].startswith(BG_PREFIX)), len(slots))
    n_hi = next((i for i, x in enumerate(slots) if x['name'] == EVOHI_SLOT), None)
    if mid and n_hi is not None:
        # 人物背后且在 evolve 暗雾背景之上的特效层：插在 evohi 正前方
        d['slots'] = slots[:nbg] + behind + slots[nbg:n_hi] + mid + slots[n_hi:] + front
    else:
        d['slots'] = slots[:nbg] + behind + mid + slots[nbg:] + front
    skins = d.setdefault('skins', [])
    default = next((s for s in skins if s.get('name') == 'default'), None)
    if default is None:
        default = {'name': 'default', 'attachments': {}}
        skins.insert(0, default)
    datt = default.setdefault('attachments', {})
    # 非刚性的图（加权网格/有形变）：顶点直接用世界坐标，初始顶点取它第一次出现那帧，其余帧用形变
    setup_v = {}
    for fa in use.values():
        for tr in fa['tracks'].values():
            for ai, frames in (tr.get('dv') or {}).items():
                ai = int(ai)
                if ai not in setup_v:
                    setup_v[ai] = next(v for v in frames if v)
    for fa in use.values():
        for si_s, tr in fa['tracks'].items():
            si = int(si_s)
            for ai in {v for v in tr['att'] if v is not None and v >= 0}:
                at = atts[ai]
                x0, y0, x1, y1 = rects[att_rect[ai]]
                uv = at['uv']
                rel = []
                for j in range(0, len(uv), 2):
                    rel.append(round(min(1.0, max(0.0, (uv[j] * W2 * kx - x0) / (x1 - x0))), 5))
                    rel.append(round(min(1.0, max(0.0, (uv[j + 1] * H2 * ky - y0) / (y1 - y0))), 5))
                verts = at['v'] if at['v'] is not None else setup_v[ai]
                datt.setdefault(f'{prefix}_{si}', {})[f'a{ai}'] = {
                    'type': 'mesh', 'path': f'{prefix}_r{att_rect[ai]}', 'uvs': rel, 'triangles': at['tri'], 'vertices': verts}
    _graft_animations(anims, use, atts, prefix, setup_v)
    return canvas, new_atlas, len(fx['slots'])


def _graft_animations(anims, use, atts, prefix, setup_v):
    """多个进化动作常用同一套烘焙特效。只算一次逐帧矩阵和颜色，后续调整仍各用独立关键帧。"""
    baked = {}
    for name, fa in use.items():
        an = anims[name] = _jcopy(anims[name])
        key = id(fa)
        if key in baked:
            tracks = _jcopy(baked[key])
        else:
            tracks = baked[key] = _bake_tracks(fa, atts, prefix, setup_v)
        for kind, channels in tracks.items():
            target = an.setdefault(kind, {})
            if kind == 'attachments':
                target, channels = target.setdefault('default', {}), channels['default']
            for sn, values in channels.items():
                target.setdefault(sn, {}).update(values)


def _bake_tracks(fa, atts, prefix, setup_v):
    an = {}
    fps, n, dur = fa['fps'], fa['n'], fa['dur']
    times = [round(min(dur, f / fps), 4) for f in range(n)]
    for si_s, tr in fa['tracks'].items():
        si = int(si_s)
        sn = f'{prefix}_{si}'
        att = [(tr['att'][f] if f < len(tr['att']) and tr['att'][f] is not None else -1) for f in range(n)]
        if all(v < 0 for v in att):
            continue
        keys = [{'time': times[f], 'name': (f'a{att[f]}' if att[f] >= 0 else None)}
                for f in range(n) if f == 0 or att[f] != att[f - 1]]
        if att[-1] >= 0:
            keys.append({'time': round(dur + 1.0 / fps, 4), 'name': None})
        st = an.setdefault('slots', {}).setdefault(sn, {})
        st['attachment'] = keys
        # 颜色（看不见的帧沿用前一帧）
        col, last = [], [1, 1, 1, 1]
        for f in range(n):
            v = tr['col'][f] if f < len(tr['col']) and tr['col'][f] is not None and att[f] >= 0 else last
            col.append(tuple(v))
            last = v
        st['rgba'] = [{'time': times[f], 'color': ''.join(f'{max(0, min(255, round(c * 255))):02x}' for c in col[f])}
                      for f in _runs(col)]
        # 骨骼矩阵：刚性图逐帧记矩阵；非刚性的帧骨骼保持单位矩阵（顶点已是世界坐标）
        mats, lastm = [], (1, 0, 0, 1, 0, 0)
        for f in range(n):
            if att[f] >= 0 and atts[att[f]]['v'] is None:
                m = (1, 0, 0, 1, 0, 0)
            elif att[f] >= 0 and f < len(tr['m']) and tr['m'][f] is not None:
                m = tuple(tr['m'][f])
            else:
                m = lastm
            mats.append(m)
            lastm = m
        prs, prev = [], None
        for m in mats:
            p = _decompose(*m, prev_rot=prev)
            prev = p[0]
            prs.append(tuple(round(v, 3) for v in p))
        bt = an.setdefault('bones', {}).setdefault(sn, {})
        bt['rotate'] = [{'time': times[f], 'value': prs[f][0]} for f in _runs([p[0] for p in prs])]
        bt['scale'] = [{'time': times[f], 'x': prs[f][1], 'y': prs[f][2]} for f in _runs([p[1:3] for p in prs])]
        bt['shear'] = [{'time': times[f], 'y': prs[f][3]} for f in _runs([p[3] for p in prs])]
        bt['translate'] = [{'time': times[f], 'x': prs[f][4], 'y': prs[f][5]} for f in _runs([p[4:6] for p in prs])]
        # 非刚性图的形变
        for ai_s, frames in (tr.get('dv') or {}).items():
            ai = int(ai_s)
            base = setup_v[ai]
            vals = []
            for f in range(n):
                v = frames[f] if f < len(frames) and frames[f] else None
                if v:
                    vals.append(tuple(round(v[j] - base[j], 1) for j in range(len(base))))
                else:
                    vals.append(vals[-1] if vals else tuple([0.0] * len(base)))
            dk = []
            for f in _runs(vals):
                k = {'time': times[f]}
                if any(vals[f]):
                    k['vertices'] = list(vals[f])
                dk.append(k)
            an.setdefault('attachments', {}).setdefault('default', {}).setdefault(sn, {})[f'a{ai}'] = {'deform': dk}
    return an


# ------------------------------------------------------------------ 一代背景骨骼
# 部分豪华皮肤（3304 万花凤凰、3904、3918、4002、4601、4608）的一代模型里除了人物骨骼，还有一个背景骨骼（神殿、场景……），
# 和人物同位置同缩放、动作同名，一代进化时一起播；一代平时靠战场上的主战者框遮罩裁掉，二代没有这个遮罩，
# 所以只在二代的进化动作（10_extra_*）里显示。数据：data/classic_bg.zip（tools/build_classic_bg.py，数据包不用重下）。
# 2026-12-01 万花凤凰的进化背景是这样的（神殿）。
BG_PREFIX = 'bg1_'
_CLASSIC_BG = None


def _classic_bg_zip():
    global _CLASSIC_BG
    with _LAZY_LOCK:
        if _CLASSIC_BG is None:
            import sys
            cands = [os.path.join(_PKG_DIR, 'data', 'classic_bg.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_bg.zip'))
            _CLASSIC_BG = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _CLASSIC_BG = zipfile.ZipFile(c)
                        break
                    except Exception:
                        errlog.note()
    return _CLASSIC_BG or None


def classic_bg(leader):
    """这位一代主战者的背景骨骼：(3.8 骨骼 dict, 图集文本, PIL RGBA 贴图) 或 None。"""
    from PIL import Image
    z = _classic_bg_zip()
    if not z:
        return None
    k = str(leader.get('id'))
    try:
        with _CLASSIC_BG_LOCK:
            sk_raw = z.read(f'{k}/skel.json')
            at_raw = z.read(f'{k}/skel.atlas')
            im_raw = z.read(f'{k}/atlas.webp')
        sk = json.loads(sk_raw.decode('utf-8-sig'))
        at = at_raw.decode('utf-8-sig')
        im = Image.open(io.BytesIO(im_raw)).convert('RGBA')
    except KeyError:
        return None
    return sk, at, im


def _weighted_offset(att, n_add):
    """加权顶点里的骨骼序号整体加 n_add（背景骨骼的骨骼排在人物骨骼后面）。"""
    t = att.get('type', 'region')
    v = att.get('vertices')
    if not v:
        return
    n = len(att.get('uvs', [])) // 2 if t == 'mesh' else att.get('vertexCount', 0)
    if len(v) == n * 2:
        return
    out, i = [], 0
    while i < len(v):
        c = int(v[i])
        out.append(c)
        for j in range(c):
            b, x, y, w = v[i + 1 + j * 4: i + 5 + j * 4]
            out += [int(b) + n_add, x, y, w]
        i += 1 + c * 4
    att['vertices'] = out


def merge_bg(d, bg38, s, ox, oy, src_of):
    """把一代背景骨骼（3.8 dict）并进已摆放好的人物骨骼 d（4.2 dict）：同样缩放 s、平移 (ox, oy)，
    骨骼/插槽/图片区域名字加 BG_PREFIX，插槽放在最底层、初始不显示；二代进化动作（10_extra_*）里按
    src_of[二代动作名] = 一代动作名 合并背景的同名动作，并让背景显示。返回加了几个插槽。"""
    P = BG_PREFIX
    bg = convert_skeleton(bg38, ())
    hide_background(bg, keep_bg=True)
    scale_skeleton(bg, s)
    bones_main = d['bones']
    root = bones_main[0]
    n_main = len(bones_main)
    rn = {b['name']: P + b['name'] for b in bg['bones']}
    for b in bg['bones']:
        b['name'] = rn[b['name']]
        if b.get('parent'):
            b['parent'] = rn[b['parent']]
    # 背景的根挂到人物的根下面：世界坐标 = 一代坐标 × s + (ox, oy)，扣掉人物根的初始变换
    broot = bg['bones'][0]
    a, b_, c, dd, rx, ry = _bone_mat(root)
    det = a * dd - b_ * c
    wx, wy = broot.get('x', 0.0) + ox, broot.get('y', 0.0) + oy
    px, py = wx - rx, wy - ry
    broot['x'] = round((dd * px - b_ * py) / det, 3)
    broot['y'] = round((-c * px + a * py) / det, 3)
    rr = math.degrees(math.atan2(c, a))
    if abs(rr) > 1e-6:
        broot['rotation'] = round(broot.get('rotation', 0.0) - rr, 4)
    broot['parent'] = root['name']
    bones_main += bg['bones']
    sl_ren = {sl['name']: P + sl['name'] for sl in bg.get('slots', [])}
    setup_att = {}
    for sl in bg.get('slots', []):
        sl['name'] = sl_ren[sl['name']]
        sl['bone'] = rn[sl['bone']]
        if sl.get('attachment'):
            setup_att[sl['name']] = sl.pop('attachment')       # 初始不显示（只在进化动作里显示）
    d['slots'] = bg.get('slots', []) + d.get('slots', [])
    for key in ('ik', 'transform', 'path', 'physics'):
        for cst in bg.get(key, []):
            cst['name'] = P + cst['name']
            if 'bones' in cst:
                cst['bones'] = [rn[x] for x in cst['bones']]
            if 'bone' in cst:
                cst['bone'] = rn[cst['bone']]
            if 'target' in cst:
                cst['target'] = sl_ren.get(cst['target']) if key == 'path' else rn.get(cst['target'], cst['target'])
            d.setdefault(key, []).append(cst)
    skins = d.setdefault('skins', [])
    for sk in bg.get('skins', []):
        dst = next((x for x in skins if x.get('name') == sk.get('name')), None)
        if dst is None:
            dst = next((x for x in skins if x.get('name') == 'default'), None)
        if dst is None:
            dst = {'name': 'default', 'attachments': {}}
            skins.insert(0, dst)
        for sn, atts in (sk.get('attachments') or {}).items():
            for an, att in atts.items():
                t = att.get('type', 'region')
                if t in ('region', 'mesh', 'linkedmesh'):
                    att['path'] = P + attachment_region(att, an)
                if t == 'clipping' and att.get('end'):
                    att['end'] = sl_ren.get(att['end'], att['end'])
                _weighted_offset(att, n_main)
            dst.setdefault('attachments', {})[sl_ren[sn]] = atts
    banims = bg.get('animations', {})
    tl_bone = lambda m: {rn.get(k, P + k): v for k, v in m.items()}  # noqa: E731
    n_added = 0
    for n, an in list(d.get('animations', {}).items()):
        if not n.startswith('10_extra'):
            continue
        ba = banims.get(src_of.get(n) or '') or {}
        an = d['animations'][n] = _jcopy(an)
        if ba.get('bones'):
            an.setdefault('bones', {}).update(tl_bone(ba['bones']))
        if ba.get('slots'):
            an.setdefault('slots', {}).update({sl_ren[k]: v for k, v in ba['slots'].items() if k in sl_ren})
        for key in ('ik', 'transform', 'path', 'physics'):
            if ba.get(key):
                an.setdefault(key, {}).update({P + k: v for k, v in ba[key].items()})
        for skn, slots in (ba.get('attachments') or {}).items():
            dst = an.setdefault('attachments', {}).setdefault(skn if skn in {x.get('name') for x in skins} else 'default', {})
            for sn, v in slots.items():
                if sn in sl_ren:
                    dst[sl_ren[sn]] = dict(v)
        # 背景动作没管的插槽：从动作开头就显示初始的图
        st = an.setdefault('slots', {})
        for sn, att in setup_att.items():
            if 'attachment' not in st.get(sn, {}):
                st.setdefault(sn, {})['attachment'] = [{'time': 0, 'name': att}]
        n_added += 1
    return len(bg.get('slots', [])) if n_added else 0


def merge_bg_page(img, atlas_text, bg_img, bg_atlas, max_h=8192):
    """背景骨骼的贴图拼到人物贴图下面，背景图集的区域（名字加 BG_PREFIX）换算进人物图集的坐标系。
    返回 (新贴图, 新图集文本)。两边图集坐标都不一定等于贴图像素（按各自 size 换算）。"""
    from PIL import Image
    W1, H1 = img.size
    lines = atlas_text.replace('\r\n', '\n').rstrip('\n').split('\n')
    new_fmt = any(ln.startswith('bounds:') for ln in lines)
    blines = bg_atlas.replace('\r\n', '\n').split('\n')
    # 背景图集（一代是 3.8 的旧写法）：页尺寸 + 各区域
    bWa = bHa = None
    regions, cur = [], None
    for ln in blines:
        st = ln.strip()
        if not st:
            continue
        if ':' not in st:
            if st.endswith('.png'):
                continue
            cur = {'name': st}
            regions.append(cur)
            continue
        k, v = (x.strip() for x in st.split(':', 1))
        if cur is None:
            if k == 'size':
                bWa, bHa = (float(x) for x in v.split(','))
            continue
        cur[k] = v
    bW, bH = bg_img.size
    bWa, bHa = bWa or bW, bHa or bH
    k = min(1.0, W1 / bW)
    if H1 < max_h - 64 and H1 + 2 + bH * k > max_h:
        k = min(k, (max_h - H1 - 4) / bH)
    pw, ph = max(1, round(bW * k)), max(1, round(bH * k))
    newH = H1 + 2 + ph
    newH += -newH % 4
    canvas = Image.new('RGBA', (W1, newH), (0, 0, 0, 0))
    canvas.paste(_rgba(img), (0, 0))
    canvas.paste(bg_img.resize((pw, ph), Image.LANCZOS) if (pw, ph) != (bW, bH) else bg_img, (0, H1 + 2))
    ax, ay = 1.0, 1.0
    for i, ln in enumerate(lines):
        if ln.replace(' ', '').startswith('size:'):
            Wa, Ha = (float(v) for v in ln.split(':', 1)[1].split(','))
            ax, ay = Wa / W1, Ha / H1
            nh = round(newH * ay)
            lines[i] = f'size:{round(Wa)},{nh}' if new_fmt else f'size: {round(Wa)},{nh}'
            break
    fx, fy = (bW / bWa) * k * ax, (bH / bHa) * k * ay          # 背景图集单位 → 人物图集单位
    for r in regions:
        if 'bounds' in r:
            x, y, w, h = (float(v) for v in r['bounds'].split(','))
        else:
            x, y = (float(v) for v in r.get('xy', '0,0').split(','))
            w, h = (float(v) for v in r.get('size', '0,0').split(','))
        if 'orig' in r:
            ow, oh = (float(v) for v in r['orig'].split(','))
        elif 'offsets' in r:
            ow, oh = (float(v) for v in r['offsets'].split(',')[2:4])
        else:
            ow, oh = w, h
        if 'offset' in r:
            offx, offy = (float(v) for v in r['offset'].split(','))
        elif 'offsets' in r:
            offx, offy = (float(v) for v in r['offsets'].split(',')[:2])
        else:
            offx = offy = 0.0
        rot = r.get('rotate', 'false')
        nx, ny = round(x * fx), round((H1 + 2) * ay + y * fy)
        nw, nh_ = max(1, round(w * fx)), max(1, round(h * fy))
        now, noh = max(1, round(ow * fx)), max(1, round(oh * fy))
        nox, noy = round(offx * fx), round(offy * fy)
        name = BG_PREFIX + r['name']
        if new_fmt:
            lines += [name, f'bounds:{nx},{ny},{nw},{nh_}']
            if (now, noh, nox, noy) != (nw, nh_, 0, 0):
                lines.append(f'offsets:{nox},{noy},{now},{noh}')
            if rot not in ('false', '0'):
                lines.append(f'rotate:{"90" if rot == "true" else rot}')
        else:
            lines += [name, f'  rotate: {rot}', f'  xy: {nx}, {ny}', f'  size: {nw}, {nh_}', f'  orig: {now}, {noh}',
                      f'  offset: {nox}, {noy}', f'  index: {r.get("index", "-1")}']
    return canvas, '\n'.join(lines) + '\n'



# ------------------------------------------------------------------ 一代专属进化粒子特效
# 一代豪华皮肤进化时同时生成 effect_skn_class_<id>_1..N（Unity 粒子：羽毛、闪光、光晕……），各自用启动延迟卡点。
# 打包时模拟 Unity 粒子烘焙成逐帧数据（tools/build_classic_pfx.py → data/classic_pfx.zip，坐标是一代骨骼单位），
# 替换时按人物摆放（缩放 s、平移 ox/oy）换算，用 graft_fx 加进二代进化动作（10_extra_*）。2026-12-01 粒子特效也加上。
_CLASSIC_PFX = None


def _classic_pfx_zip():
    global _CLASSIC_PFX
    with _LAZY_LOCK:
        if _CLASSIC_PFX is None:
            import sys
            cands = [os.path.join(_PKG_DIR, 'data', 'classic_pfx.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_pfx.zip'))
            _CLASSIC_PFX = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _CLASSIC_PFX = zipfile.ZipFile(c)
                        break
                    except Exception:
                        errlog.note()
    return _CLASSIC_PFX or None


def classic_pfx(leader, place, anim_names, cutin_box=None):
    """→ (fx dict, 贴图页 PIL 预乘) 或 None。place = (s, ox, oy)：一代骨骼坐标 → 摆放后的坐标。"""
    from PIL import Image
    z = _classic_pfx_zip()
    if not z:
        return None
    k = str(leader.get('id'))
    try:
        with _CLASSIC_PFX_LOCK:
            fx_raw = z.read(f'{k}.json')
            pg_raw = z.read(f'{k}.webp')
        fx = json.loads(fx_raw)
        page = Image.open(io.BytesIO(pg_raw)).convert('RGBA')
    except KeyError:
        return None
    if fx.get('cam_space'):
        if cutin_box:
            cx, cy, w_cutin = cutin_box
            s, ox, oy = w_cutin / 1024.0, cx, cy
        else:
            s, ox, oy = place
        for an in fx['anims'].values():
            for tr in an['tracks'].values():
                tr['m'] = [[m[0] * s, m[1] * s, m[2] * s, m[3] * s, m[4] * s + ox, m[5] * s + oy] for m in tr['m']]
        fx['alias'] = {n: 'evo' for n in anim_names if n.startswith('10_extra')}
        return fx, page
    if str((leader.get('battle') or {}).get('is_3D', '0')) == '1':
        return None              # 赛马娘：一代是 3D 模型，未按镜头投影的特效应跳过
    s, ox, oy = place
    for an in fx['anims'].values():
        for tr in an['tracks'].values():
            tr['m'] = [[m[0] * s, m[1] * s, m[2] * s, m[3] * s, m[4] * s + ox, m[5] * s + oy] for m in tr['m']]
    fx['alias'] = {n: 'evo' for n in anim_names if n.startswith('10_extra')}
    return fx, page


def _anim_duration(a):
    """JSON 动画里最大的时间点（秒）。一条时间轴里的关键帧未必按时间排序。"""
    best = 0.0
    stack = [a]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            t = x.get('time')
            if isinstance(t, (int, float)):
                best = float(t) if t > best else best
            values = x.values()
        elif isinstance(x, list):
            values = x
        else:
            continue
        # 大模型有几十万个关键帧，避免给每个字典和顶点列表都创建生成器。
        for v in values:
            if isinstance(v, (dict, list)):
                stack.append(v)
    return best


def inject_wb_events(skel, wb_skel, zero_evo=False, evo_keys=None):
    """二代主战者的语音靠骨骼动画里的事件触发（动作播到某处发出 1_JP/dx_btl_<ID>_03_1_jpn，游戏再播 Wwise 语音）。
    一代骨骼里只有一代自己的 vo_* 事件，游戏不认，换成一代模型后表情、进化等全都没声音（2026-11-30 实测）。
    这里把目标皮肤二代骨骼里每个动作的语音事件（日语、英语各一个）原样搬进一代骨骼的同名动作：
    时间用一代这个动作原来语音事件的时间（和一代的口型对得上），没有就用二代的时间（不超过动作长度）；一代的 vo_* 事件去掉。
    wb_skel 是 4.2 二进制骨骼（读不出来就什么都不做）。返回搬进来的事件关键帧个数。
    evo_keys：双形态语音（evo_voice_keys，2026-12-08）。进化后版本动作（N_evol，进化 10_extra 除外）里编号在其中的语音事件
    改名成 …_NN_k_evol_jpn / _eng（游戏去掉 _jpn/_eng 后播 Play_dx_btl_<ID>_NN_k_evol，语音包里由 rewrite_voice_pck 加），
    进化前的动作还是原名。evo_keys 为空时和以前完全一样。"""
    from .. import spine
    try:
        defs, per = spine.voice_events(wb_skel)
    except Exception:
        return 0
    used = {k['name'] for ks in per.values() for k in ks}
    if not used:
        return 0
    n = 0
    anims = skel.get('animations') or {}
    # 几个二代动作常共用一代同一个动画对象（受伤 1～5 都借一代的受伤动画）：先记下一代语音事件的时间，再拆成各自一份
    t_old = {id(a): min((float(e.get('time', 0)) for e in a.get('events') or []), default=None) for a in anims.values()}
    seen, durations = set(), {}
    renamed = {}                              # {新事件名: 原事件名}（双形态语音）
    for an in list(anims):
        a = anims[an]
        source = id(a)
        t_cls = t_old.get(source)
        if source in seen:
            a = anims[an] = _jcopy(a)
        seen.add(id(a))
        a.pop('events', None)
        # 进化后版本（N_evol，2026-12-08）播的是同一句二代语音：按原名找事件
        wb = per.get(an) or per.get(evolved_base(an) or '') or []
        if not wb:
            continue
        # 同一动作的几份副本只替换语音事件，去掉事件后的最大时间一致。
        if source not in durations:
            durations[source] = _anim_duration(a)
        dur = durations[source]
        t0 = min(k['time'] for k in wb)
        evs = []
        # 双形态语音：进化后版本动作改播进化形态（新事件名，见函数说明）
        evol = bool(evo_keys) and not per.get(an) and evolved_base(an) is not None and not an.startswith('10_extra')
        for k in wb:
            t = (t_cls + (k['time'] - t0)) if t_cls is not None else k['time']      # 日/英两个事件之间的相对间隔保持
            if zero_evo and an.startswith('10_extra'):
                # 有专属进化音效：进化语音事件挪到动作开头（音效从进化一开始就响，台词在语音包里按原时间往后挪，见 evo_voice_delay）
                t = k['time'] - t0
            if dur:
                t = min(t, dur)
            name = k['name']
            m = re.search(r'_(\d{2}_\d+)(_jpn|_eng)?$', name) if evol else None
            if m and m.group(1) in evo_keys:
                name = name[:m.end(1)] + EVOLVED_SUFFIX + (m.group(2) or '')
                renamed[name] = k['name']
            e = {'time': round(max(t, 0.0), 4), 'name': name}
            if k.get('volume', 1.0) != 1.0:
                e['volume'] = k['volume']
            if k.get('balance', 0.0):
                e['balance'] = k['balance']
            evs.append(e)
        a['events'] = sorted(evs, key=lambda e: e['time'])
        n += len(evs)
    skel['events'] = {d['name']: {'int': d['int'], 'float': d['float'], 'string': d['string'] or '',
                                  **({'audio': d['audio'], 'volume': d.get('volume', 1.0), 'balance': d.get('balance', 0.0)}
                                     if d['audio'] is not None else {})}
                      for d in defs if d['name'] in used}
    for new, old in renamed.items():          # 改名后的事件定义照抄原事件的（只有名字不同）
        if old in skel['events']:
            skel['events'][new] = dict(skel['events'][old])
    return n


def texfit_flags(env):
    from .. import texfit
    return texfit._flags(env)


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .convert import (EVOLVED_SUFFIX, evolved_base, hide_background, scale_skeleton)  # noqa: E402
from .spine42 import (attachment_region, convert_skeleton)  # noqa: E402
from .uma import (EVOHI_SLOT, _LAZY_LOCK, _rgba)  # noqa: E402
