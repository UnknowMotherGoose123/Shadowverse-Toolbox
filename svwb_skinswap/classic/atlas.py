"""一代主战者：图集处理：分区读取、清理没用到的附件、重新排图、入场立绘裁剪。

2026-12-26 从uma.py 拆出来（纯搬家，函数体没改）。跨模块的名字在文件末尾导入，见 __init__.py 的说明。"""
import functools
import re




VIEW_FADE = 48          # 待机帧按战斗可见范围裁掉下半身时，底边淡出的高度（1024 坐标）


def _crop_view(frames, rect, view):
    """帧画面（覆盖 1024 坐标 rect）只留 y < view 的部分，底边 VIEW_FADE 淡出。返回 (新帧, 新 rect)。"""
    import numpy as np
    from PIL import Image
    k = frames[0].height / (rect[3] - rect[1])
    h = max(1, round((view - rect[1]) * k))
    n = max(1, round(VIEW_FADE * k))
    fade = np.ones(h, np.float32)
    fade[-n:] = np.linspace(1, 0, n + 1)[1:]

    def one(f):
        a = np.asarray(_real(f).crop((0, 0, f.width, h))).copy()
        a[..., 3] = (a[..., 3] * fade[:, None]).astype(np.uint8)
        return Image.fromarray(a, 'RGBA')
    out = [_Lazy((f.width, h), functools.partial(one, f)) if isinstance(f, _Lazy) else one(f) for f in frames]
    return out, [rect[0], rect[1], rect[2], rect[1] + h / k]


# 战斗模型包要塞回二代原包大小，贴图越大整体缩得越多（立绘跟着糊）。进化过场帧（47 帧全屏带背景）占了贴图大半，
# 播放时本来就放大到 CUTIN_SCALE 倍、四边羽化；目标包放不下时跟着待机、表情帧一起按比例缩（static_idle）。
EVOLVE_KEEP = 1.0


DEFAULT_BUDGET = 6 << 20   # 不知道目标包多大时按 6MB 算
PX_PER_BYTE = {'class': 2.22, 'vs': 4.5}   # 1 级 mip 下原生 BC7+LZMA 压缩后每字节约能放的像素（预留 JSON 与彩图空间，保证稳进 fmt=25）


def _atlas_align(img, atlas_text):
    """贴图相对图集声明尺寸更精细时的对齐粒度 m（如 2× 贴图需偶数像素，避免 round(w * ax) 裁掉/拉伸 1px）。"""
    m = re.search(r'size:\s*(\d+)\s*,\s*(\d+)', atlas_text.replace('\r\n', '\n'))
    if not m or img.width <= 0 or img.height <= 0:
        return 1
    ax, ay = float(m.group(1)) / img.width, float(m.group(2)) / img.height
    if ax <= 0 or ay <= 0:
        return 1
    return max(1, round(1 / min(ax, ay)))


def _scaled(im, k, sharpen=False, align=1):
    from PIL import Image, ImageFilter
    w, h = im.size
    tw, th = w, h
    if k < 0.98 or (align > 1 and (w % align or h % align)):
        sc = min(1.0, k)
        tw = max(4, align, round(w * sc / align) * align)
        th = max(4, align, round(h * sc / align) * align)
    if isinstance(im, _Lazy):
        return _Lazy((tw, th), lambda: _scaled(im.get(), k, sharpen, align))
    if (tw, th) != (w, h):
        im = im.resize((tw, th), Image.LANCZOS)
    if sharpen:
        r_, g_, b_, a_ = im.split()
        shp = Image.merge('RGB', (r_, g_, b_)).filter(ImageFilter.UnsharpMask(radius=0.8, percent=45, threshold=4))
        im = Image.merge('RGBA', (*shp.split(), a_))
    return im


def _atlas_regions(img, atlas_text):
    """图集里各区域的像素大小 [(名字, 宽, 高)]（按页尺寸换算到贴图像素）。"""
    W1, H1 = img.size
    text = atlas_text.replace('\r\n', '\n')
    m = re.search(r'size:\s*(\d+)\s*,\s*(\d+)', text)
    if not m:
        return None
    kx, ky = W1 / float(m.group(1)), H1 / float(m.group(2))
    return [(n, int(w) * kx, int(h) * ky) for n, w, h in
            re.findall(r'\n(\S+)\n\s*rotate: \w+\n\s*xy: \d+, \d+\n\s*size: (\d+), (\d+)', '\n' + text)]


VS_TRIM = True          # 入场立绘只保留用得到的图块（trim_vs_atlas）；对照测试时可关掉


def _prune_unused_attachments(skel):
    """删掉骨骼里永远不会显示的带贴图附件（不是任何插槽的初始附件，也不在任何动作的附件切换里），
    连带删掉它们的变形时间轴。返回还要用的图集区域名集合；有序列帧附件（sequence）等不好判断的情况返回 None（不精简）。"""
    skins = skel.get('skins')
    if isinstance(skins, dict):
        skins = [{'name': k, 'attachments': v} for k, v in skins.items()]
        skel['skins'] = skins
    if not skins:
        return None
    used = {(s['name'], s['attachment']) for s in skel.get('slots') or [] if s.get('attachment')}
    for a in (skel.get('animations') or {}).values():
        for sn, tl in (a.get('slots') or {}).items():
            for k in tl.get('attachment') or []:
                if k.get('name'):
                    used.add((sn, k['name']))
    textured = ('region', 'mesh', 'linkedmesh')
    # 用到的链接网格，它的父网格也得留着
    for s in skins:
        for sn, m in (s.get('attachments') or {}).items():
            for an, att in m.items():
                if att.get('sequence'):
                    return None
                if (sn, an) in used and att.get('type') == 'linkedmesh' and att.get('parent'):
                    used.add((sn, att['parent']))
    removed, paths = set(), set()
    for s in skins:
        atts = s.get('attachments') or {}
        for sn in list(atts):
            m = atts[sn]
            for an in list(m):
                att = m[an]
                if att.get('type', 'region') not in textured:
                    continue
                if (sn, an) in used:
                    paths.add(attachment_region(att, an))
                else:
                    del m[an]
                    removed.add((s.get('name'), sn, an))
            if not m:
                del atts[sn]
    if not removed:
        return paths
    _drop_anim_refs(skel, removed)
    return paths


def _drop_anim_refs(skel, removed):
    """删掉动作里针对已删附件 {(皮肤, 插槽, 附件)} 的形变/附件时间轴（Spine 4.2 读到找不到附件的形变会报错）。"""
    for a in (skel.get('animations') or {}).values():
        for key in ('attachments', 'deform'):
            tl = a.get(key)
            if not tl:
                continue
            for skn in list(tl):
                for sn in list(tl[skn]):
                    for an in list(tl[skn][sn]):
                        if (skn, sn, an) in removed:
                            del tl[skn][sn][an]
                    if not tl[skn][sn]:
                        del tl[skn][sn]
                if not tl[skn]:
                    del tl[skn]
            if not tl:
                del a[key]


def atlas_region_names(atlas_text):
    """图集文本里的全部区域名（Spine 4.2 读法：区域名行去掉两端空格）。"""
    out, in_page = set(), False
    for ln in atlas_text.replace('\r\n', '\n').split('\n'):
        st = ln.strip()
        if not st:
            in_page = False
            continue
        if not in_page:
            in_page = True          # 页名行
            continue
        if ':' in st:
            continue
        out.add(st)
    return out


def drop_missing_regions(skel, atlas_text):
    """保险（2026-12-08）：骨骼里引用了图集里没有的区域的附件直接删掉（连带动作里的形变和切换），返回删掉的
    [(皮肤, 插槽, 附件, 区域)]。Spine 4.2 读骨骼时只要有一个附件找不到区域，整个骨骼都加载失败：开局立绘失败时
    游戏弹「未能正常跳转至已开始的对战」（2026-12-08 用户日志：洛拉米亚 vs_1203、44 位一代的表情脸）。"""
    have = atlas_region_names(atlas_text)
    if not have:
        return []
    skins = skel.get('skins') or []
    if isinstance(skins, dict):
        skins = [{'name': k, 'attachments': v} for k, v in skins.items()]
        skel['skins'] = skins
    gone, removed = [], set()
    for _ in range(2):              # 第二遍删掉父网格已删的链接网格
        for sk in skins:
            atts = sk.get('attachments') or {}
            for sn in list(atts):
                for an in list(atts[sn]):
                    att = atts[sn][an]
                    t = att.get('type', 'region')
                    if t not in ('region', 'mesh', 'linkedmesh'):
                        continue
                    miss = att.get('sequence') is None and attachment_region(att, an) not in have
                    orphan = t == 'linkedmesh' and (sk.get('name'), sn, att.get('parent')) in removed
                    if miss or orphan:
                        del atts[sn][an]
                        removed.add((sk.get('name'), sn, an))
                        gone.append((sk.get('name'), sn, an, attachment_region(att, an)))
                if not atts[sn]:
                    del atts[sn]
    if removed:
        _drop_anim_refs(skel, removed)
    return gone


def _skyline_pack(sizes, PW, m=1, gap=0):
    """把 [(名字, 宽, 高)]（像素）排进宽 PW 的贴图：Skyline 紧凑排图，优先放 y 最低、横向放得下的区段。
    位置按 m 像素对齐，图块之间留 gap 像素。返回 ({名字: (x, y)}, 总高)。"""
    sky = [[0, PW, m]]
    pos = {}
    for nm, w, h in sorted(sizes, key=lambda x: (-x[2], -x[1])):
        pad = max(m, gap)
        need_m = 0 if w + pad > PW else pad
        w2 = min(PW, w + (-w % m) + need_m)
        h2 = h + (-h % m) + pad
        best = None
        for i0 in range(len(sky)):
            px = pad if (i0 == 0 and sky[0][0] == 0 and w + 2 * pad <= PW) else sky[i0][0]
            px += -px % m
            if px + w2 > PW:
                continue
            py, i1 = sky[i0][2], i0
            while i1 < len(sky) and sky[i1][1] < px + w2:
                py = max(py, sky[i1][2])
                i1 += 1
            if i1 >= len(sky):
                continue
            py = max(py, sky[i1][2])
            cand = (py, px, i0, i1)
            if best is None or cand < best:
                best = cand
        if best is None:
            py = max(s[2] for s in sky)
            px = 0 if w2 >= PW else pad
            pos[nm] = (px, py)
            sky = [[0, PW, py + h2]]
            continue
        py, px, i0, i1 = best
        pos[nm] = (px, py)
        new_sky = [list(s) for s in sky[:i0]]
        if px > sky[i0][0]:
            new_sky.append([sky[i0][0], px, sky[i0][2]])
        new_sky.append([px, px + w2, py + h2])
        if sky[i1][1] > px + w2:
            new_sky.append([px + w2, sky[i1][1], sky[i1][2]])
        new_sky.extend(list(s) for s in sky[i1 + 1:])
        merged = []
        for s0 in new_sky:
            if merged and merged[-1][2] == s0[2] and merged[-1][1] == s0[0]:
                merged[-1][1] = s0[1]
            else:
                merged.append(s0)
        sky = merged
    return pos, max(s[2] for s in sky)


def trim_vs_atlas(skel, img, atlas_text):
    """入场立绘：删掉永远不显示的附件（_prune_unused_attachments），图集只留还要用的区域、重新排紧。
    区域的旋转、裁边、原始尺寸等属性原样保留，只改位置（贴图像素和图集坐标比例不是 1:1 时按比例换算，保留亚像素偏移）。
    返回 (新贴图, 新图集文本)；不需要或做不了返回 None（此时骨骼可能已删掉无用附件，但旧图集仍然完整可用）。"""
    import math
    from PIL import Image
    text = atlas_text.replace('\r\n', '\n')
    if sum(1 for ln in text.split('\n') if ln.strip().lower().endswith('.png')) != 1:
        return None
    keep = _prune_unused_attachments(skel)
    if keep is None:
        return None
    head, regions, cur = [], [], None
    for ln in text.rstrip('\n').split('\n'):
        st = ln.strip()
        if cur is None and (not st or ':' in st or st.lower().endswith('.png')):
            head.append(ln)
            continue
        if not st:
            continue
        if ':' not in st:
            cur = {'name': st, 'lines': []}
            regions.append(cur)
            continue
        k, v = (x.strip() for x in st.split(':', 1))
        cur[k] = v.replace(' ', '')
        cur['lines'].append((k, ln))
    si = next((i for i, ln in enumerate(head) if ln.replace(' ', '').lower().startswith('size:')), None)
    if si is None or not regions:
        return None
    img = _rgba(img)
    W1, H1 = img.size
    Wa, Ha = (float(v) for v in head[si].split(':', 1)[1].split(','))
    ax, ay = Wa / W1, Ha / H1
    kept = [r for r in regions if r['name'] in keep]
    if len(kept) == len(regions) or not kept:
        return None
    tiles = []
    for r in kept:
        if 'xy' not in r or 'size' not in r:
            return None
        x, y = (float(v) for v in r['xy'].split(','))
        w, h = (float(v) for v in r['size'].split(','))
        if r.get('rotate', 'false') not in ('false', '0'):
            w, h = h, w                                   # 旋转的区域在贴图里占 高×宽
        px0, py0 = math.floor(x / ax), math.floor(y / ay)
        px1, py1 = min(W1, math.ceil((x + w) / ax)), min(H1, math.ceil((y + h) / ay))
        if px1 <= px0 or py1 <= py0:
            return None
        tiles.append((r, img.crop((px0, py0, px1, py1)), (x - px0 * ax, y - py0 * ay)))
    area = sum(t.width * t.height for _r, t, _o in tiles)
    m = max(1, round(1 / min(ax, ay)))
    PW = min(W1, max(max(t.width for _r, t, _o in tiles) + 4, int(math.sqrt(area * 1.25))))
    PW += -PW % 4
    pos, newH = _skyline_pack([(i, t.width, t.height) for i, (_r, t, _o) in enumerate(tiles)], PW, m, gap=2)
    newH += -newH % 4
    if newH > 8192 or PW * newH >= W1 * H1 * 0.97:
        return None
    canvas = Image.new('RGBA', (PW, newH), (0, 0, 0, 0))
    out = head[:]
    out[si] = f'size: {round(PW * ax)},{round(newH * ay)}'
    for i, (r, t, (ox, oy)) in enumerate(tiles):
        px, py = pos[i]
        canvas.paste(t, (px, py))
        nx, ny = px * ax + ox, py * ay + oy
        out.append(r['name'])
        for k, ln in r['lines']:
            if k == 'xy':
                ln = f'  xy: {round(nx)}, {round(ny)}'
            out.append(ln)
    return canvas, '\n'.join(out) + '\n'


def _repack_static(img, atlas_text, extra, drop_evolve=False, evolve_keep=None, width=None, accept=None):
    """赛马娘静态骨骼的贴图整张重排：原有区域抠出来（evolve_### 缩到 evolve_keep 倍，drop_evolve 时不要）+ extra
    [(区域名, PIL)]，按高度从高到低分层排进新贴图（宽 width，默认和原来一样）。返回 (新贴图, 新图集文本) 或 None。
    accept(宽, 高) 为假时不画，返回 (只有大小的 _Lazy, '')，调用的一方换个大小再来。"""
    from PIL import Image
    if img.mode != 'RGBA':
        img = img.convert('RGBA')
    W1, H1 = img.size
    keep = EVOLVE_KEEP if evolve_keep is None else evolve_keep
    head, regions, cur = [], [], None
    for ln in atlas_text.replace('\r\n', '\n').rstrip('\n').split('\n'):
        st = ln.strip()
        if cur is None and (not st or ':' in st or st.endswith('.png')):
            head.append(ln)
            continue
        if not st:
            continue
        if ':' not in st:
            cur = {'name': st}
            regions.append(cur)
            continue
        k, v = (x.strip() for x in st.split(':', 1))
        cur[k] = v.replace(' ', '')
    si = next((i for i, ln in enumerate(head) if ln.replace(' ', '').startswith('size:')), None)
    if si is None or not regions:
        return None
    Wa, Ha = (float(v) for v in head[si].split(':', 1)[1].split(','))
    ax, ay = Wa / W1, Ha / H1
    m = max(1, round(1 / min(ax, ay)))           # 贴图比图集坐标精细时，位置、大小按 m 像素对齐（图集坐标要是整数）
    tiles = []
    for r in regions:
        if r.get('rotate', 'false') != 'false' or r.get('offset', '0,0') != '0,0' or r.get('orig') != r.get('size'):
            return None
        if drop_evolve and r['name'].startswith('evolve_'):
            continue
        x, y = (int(v) for v in r['xy'].split(','))
        w, h = (int(v) for v in r['size'].split(','))
        px, py, pw, ph = round(x / ax), round(y / ay), round(w / ax), round(h / ay)
        size = (pw, ph)
        if r['name'].startswith('evolve_'):
            size = (max(1, round(pw * keep)), max(1, round(ph * keep)))

        def cut(box=(px, py, px + pw, py + ph), size=size, ev=r['name'].startswith('evolve_')):
            t = img.crop(box)
            return t.resize(size, Image.LANCZOS) if ev else t
        tiles.append((r['name'], _Lazy(size, cut)))
    tiles += list(extra)
    PW = max(width or W1, max((t.width for _n, t in tiles), default=0))
    # Skyline 紧凑排图：维护水平轮廓分段 [x0, x1, y]，优先放到 y 最低且横向能容纳的区段，消除超高图右侧空白浪费
    sky = [[0, PW, m]]
    pos = {}
    for nm, t in sorted(tiles, key=lambda x: (-x[1].height, -x[1].width)):
        need_m = 0 if t.width + m > PW else m
        w2 = min(PW, t.width + (-t.width % m) + need_m)
        h2 = t.height + (-t.height % m) + m
        best = None
        for i0 in range(len(sky)):
            px = m if (i0 == 0 and sky[0][0] == 0 and t.width + 2 * m <= PW) else sky[i0][0]
            if px + w2 > PW:
                continue
            py, i1 = sky[i0][2], i0
            while i1 < len(sky) and sky[i1][1] < px + w2:
                py = max(py, sky[i1][2])
                i1 += 1
            if i1 >= len(sky):
                continue
            py = max(py, sky[i1][2])
            cand = (py, px, i0, i1)
            if best is None or cand < best:
                best = cand
        if best is None:
            py = max(s[2] for s in sky)
            px = 0 if w2 >= PW else m
            pos[nm] = (px, py)
            sky = [[0, PW, py + h2]]
            continue
        py, px, i0, i1 = best
        pos[nm] = (px, py)
        new_sky = [list(s) for s in sky[:i0]]
        if px > sky[i0][0]:
            new_sky.append([sky[i0][0], px, sky[i0][2]])
        new_sky.append([px, px + w2, py + h2])
        if sky[i1][1] > px + w2:
            new_sky.append([px + w2, sky[i1][1], sky[i1][2]])
        new_sky.extend(list(s) for s in sky[i1 + 1:])
        merged = []
        for s0 in new_sky:
            if merged and merged[-1][2] == s0[2] and merged[-1][1] == s0[0]:
                merged[-1][1] = s0[1]
            else:
                merged.append(s0)
        sky = merged
    newH = max(s[2] for s in sky)
    newH += -newH % 4
    if accept and not accept(PW, newH):
        return _Lazy((PW, newH), lambda: None), ''
    canvas = Image.new('RGBA', (PW, newH), (0, 0, 0, 0))
    out = head[:]
    out[si] = f'size: {round(PW * ax)},{round(newH * ay)}'
    where = iter([pos[nm] for nm, _t in tiles])
    _each_real([t for _nm, t in tiles], lambda im: canvas.paste(im, next(where)))
    for nm, t in tiles:
        px, py = pos[nm]
        rw, rh = round(t.width * ax), round(t.height * ay)
        out += [nm, '  rotate: false', f'  xy: {round(px * ax)}, {round(py * ay)}', f'  size: {rw}, {rh}',
                f'  orig: {rw}, {rh}', '  offset: 0, 0', '  index: -1']
    return canvas, '\n'.join(out) + '\n'


# 跨模块的名字放在最后导入：子模块互相调用，此时本模块的函数都已定义，循环导入不会出错
from .spine42 import (attachment_region)  # noqa: E402
from .uma import (_Lazy, _each_real, _real, _rgba)  # noqa: E402
