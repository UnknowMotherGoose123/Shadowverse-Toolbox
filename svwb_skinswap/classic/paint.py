"""一代主战者：写进二代的资源包（骨骼、图集、贴图），图片类资源和各种边框的绘制。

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
from ._base import (_PKG_DIR, _jcopy, _par_filter)


# ------------------------------------------------------------------ 写进二代的资源包
def _premultiply(img, inplace=False):
    """颜色乘上透明度。inplace：直接改 img（后面不再用原图时），不另占一份。"""
    from PIL import Image, ImageChops
    if img.mode != 'RGBA' or img.height <= 1024:
        r, g, b, a = img.split()
        return Image.merge('RGBA', (ImageChops.multiply(r, a), ImageChops.multiply(g, a), ImageChops.multiply(b, a), a))
    out = img if inplace and img.mode == 'RGBA' else Image.new('RGBA', img.size)       # 大图一条一条做：结果一样，不用同时多留三份整图
    for y in range(0, img.height, 512):
        out.paste(_premultiply(img.crop((0, y, img.width, min(img.height, y + 512)))), (0, y))
    return out


def _set_textures(env, todo):
    """todo: [(Texture2D 对象(已 read), PIL 图, pma[, 要改的属性])]。图的尺寸就是新纹理尺寸（可以和原来不同）。
    todo 边做边清空：一张大图几百 MB，用完就放。"""
    from .. import texfit
    bufs = texfit._resS_bufs(env)
    texs = [o.read() for o in env.objects if o.type.name == 'Texture2D']
    by_id = {t.object_reader.path_id: t for t in texs}
    resized = False
    todo.reverse()
    while todo:                              # 用一张放一张
        item = todo.pop()
        t0, img, pma = item[:3]
        t = by_id[t0.object_reader.path_id]
        # 第 4 项（可选）：顺带改的属性 {m_Name, m_TextureFormat, wrap: (U, V)}——要在这里改：先改好存一次再交进来，
        # 这里重新读出来的对象不带那些改动（2026-12-02 一代动态卡背的载体贴图格式没改成带透明的，出了黑斑）
        for k, v in (item[3] if len(item) > 3 else {}).items():
            if k == 'wrap':
                st = t.m_TextureSettings
                st.m_WrapU, st.m_WrapV, st.m_WrapW = int(v[0]), int(v[1]), int(v[0])
            elif k.startswith('m_TextureSettings.'):
                setattr(t.m_TextureSettings, k.split('.', 1)[1], v)
            else:
                setattr(t, k, v)
        w, h = img.size
        mips = t.m_MipCount or 1
        if mips > 1:
            mips = min(mips, int(math.log2(max(w, h))) + 1)
        new = texfit._encode(img, t.m_TextureFormat, w, h, mips, pma)
        img = item = None
        sd = t.m_StreamData
        if (w, h) != (t.m_Width, t.m_Height) or (sd and sd.path and sd.size and len(new) != sd.size):
            resized = True
            t.m_Width, t.m_Height = w, h
            if t.m_MipCount is not None:
                t.m_MipCount = mips
            t.m_CompleteImageSize = len(new)
            if sd and sd.path and sd.size:
                node = texfit._node_name(sd.path)
                bufs[node] += b'\x00' * (-len(bufs[node]) % 16)
                sd.offset, sd.size = len(bufs[node]), len(new)
                bufs[node] += new
            else:
                t.image_data = new
        elif sd and sd.path and sd.size:
            node = texfit._node_name(sd.path)
            bufs[node][sd.offset:sd.offset + sd.size] = new
        else:
            t.image_data = new
        # 尺寸没变但格式变了（DXT1→DXT5 数据翻倍）时也要更新：记录的大小和实际数据对不上，游戏一加载就崩溃
        # （2026-12-02 一点更换卡背游戏会直接崩溃）
        t.m_CompleteImageSize = len(new)
        t.save()
    if resized:
        bufs = texfit._compact_resS(env, bufs, texs)
    texfit._put_resS(env, bufs)


def _script_bytes(d):
    s = d.m_Script
    return s.encode('utf-8', 'surrogateescape') if isinstance(s, str) else bytes(s)


def _bleed_rgb(img, radii=(1, 2, 4, 8)):
    """将透明边缘的颜色按多级模糊从不透明区外延填色，防止放大采样在轮廓边缘混出黑边。"""
    import numpy as np
    from PIL import Image, ImageFilter
    rgba = np.asarray(_rgba(img))
    alpha = rgba[..., 3]
    known = alpha > 5                      # 透明度 > 2%
    if known.all() or not known.any():
        return img.convert('RGB')
    out = rgba[..., :3].copy()
    # 预乘后的 RGB 和透明度放进同一张 RGBA 图，一次模糊四个通道；全程整数，除法只算要填色的像素
    # （2026-12-10 提速：以前拆成 4 张单通道图、整张图转浮点运算，4096 贴图一次 2.6 秒 → 1.4 秒；结果只有取整差 1）
    pm = np.empty_like(rgba)
    pm[..., :3] = (rgba[..., :3].astype(np.uint16) * alpha[..., None]) // 255
    pm[..., 3] = alpha
    src = Image.fromarray(pm, 'RGBA')
    for r in radii:
        if known.all():
            break
        bl = np.asarray(_par_filter(src, ImageFilter.GaussianBlur(r), 4 * r + 16))
        ok = (bl[..., 3] > 2) & ~known      # 模糊后透明度 > 1%
        sel = bl[ok]
        out[ok] = np.clip(sel[:, :3].astype(np.float32) * 255.0 / sel[:, 3:4], 0, 255)
        known |= ok
    return Image.fromarray(out, 'RGB')


_BLEED_MEMO = {}     # 上一次扩色的原图和结果（_upscale_nonstatic_img 重试时复用；只留一张，省内存）

def _upscale_nonstatic_img(img, target_wh):
    """一代非静态主战者高清保锐超分：透明外延填色 + Lanczos 放大 + 温和两段保锐。"""
    from PIL import Image, ImageFilter
    if img.size == target_wh:
        return img
    rgba = _rgba(img)
    # 同一张原图放大两遍（超出预算时按小一点的尺寸重试）时，扩色结果一样，记下来复用（2026-12-11 提速）
    e = _BLEED_MEMO.get('e')                     # (原图, 扩色结果) 一个元组整取整存，多线程也不会拿错
    bled = e[1] if e is not None and e[0] is img else _bleed_rgb(rgba)
    _BLEED_MEMO['e'] = (img, bled)
    rgb = bled.resize(target_wh, Image.LANCZOS)
    rgb = _par_filter(rgb, ImageFilter.UnsharpMask(radius=1.1, percent=65, threshold=2), 16)
    alpha = rgba.getchannel('A').resize(target_wh, Image.LANCZOS)
    alpha = _par_filter(alpha, ImageFilter.UnsharpMask(radius=0.8, percent=35, threshold=3), 16)
    bands = (*rgb.split(), alpha)
    rgb = None
    return Image.merge('RGBA', bands)


def _nonstatic_target_wh(img, kind, has_bg, tex_fmt, budget, hq=False):
    """估算非静态贴图在不超出 budget 与 8192 单页上限下的安全超分尺寸；不适合放大则返回 None。"""
    w0, h0 = img.size
    if max(w0, h0) > 4096 or min(w0, h0) < 512:
        return None
    # hq（允许突破 8192 合页限制）下无须在 8192 内预留特效高度，4096 图集可直接整数 2.0x 到 8192×8192
    h_reserve = 0 if (hq and not has_bg) else (1792 if has_bg else (768 if kind == 'class' else 0))
    s_dim = min(2.0, 8192 / w0, (8192 - h_reserve) / h0)
    if budget:
        bpp = 0.24 if tex_fmt == 25 else 0.19
        overhead = 1.25 if has_bg else (1.12 if kind == 'class' else 1.0)
        max_px = (budget * 0.84) / (bpp * overhead)
        s_budget = math.sqrt(max(1.0, max_px / max(1, w0 * h0)))
    else:
        s_budget = 1.5
    scale = int(min(s_dim, s_budget) * 8) / 8.0
    if scale < 1.25:
        return None
    nw = min(8192, max(4, int(round(w0 * scale / 4)) * 4))
    nh = min(8192 - h_reserve, max(4, int(round(h0 * scale / 4)) * 4))
    return (nw, nh) if (nw > w0 or nh > h0) else None


# 摆放参数（FRAMES、VS_TOP、VS_CLIP_X）是按二代普通皮肤的预制体标定的：骨骼单位 × SkeletonDataAsset.scale(0.01)
# × 节点缩放连乘 + 节点位移 = 预制体里的位置。二代普通皮肤基本一样（战斗模型 Spine 节点 0.15，入场立绘 Scale 节点
# 0.84 位移 (0.19, -0.26) 再乘 0.15），但怀旧皮肤（100000 起）完全不同：class_100012 是 Offset 0.8 上移 0.21 再乘 0.1，
# 一代主战者照二代的数值摆进去只剩一半大（2026-12-06 现象：巴巴洛丝（怀旧）被错误地缩小）。
# 写进去时按目标预制体的实际比例换算，显示出来就和放进二代普通皮肤一样大、一样的位置。
SPINE_REF = {'class': (0.0015, 0.0, 0.0), 'vs': (0.00126, 0.19, -0.26)}


def enable_clipping(env, skel):
    """骨骼里有剪裁附件时，把模型的 SkeletonAnimation.useClipping 打开（2026-12-08）。有的二代皮肤的模型组件
    关掉了剪裁（精灵 1001、巫师 1003、怀旧皮肤、1303、1305…；1003 是巫师特殊皮肤借底子的默认选择），一代骨骼
    靠剪裁遮罩藏住的部分会整条露出来（现象：洛拉米亚放在 1203 上，进化时长枪那里两条绿色长条）。返回改了几个组件。"""
    has_clip = any(isinstance(a, dict) and a.get('type') == 'clipping'
                   for sk in (skel.get('skins') or []) if isinstance(sk, dict)
                   for aa in (sk.get('attachments') or {}).values() for a in aa.values())
    if not has_clip:
        return 0
    n = 0
    for o in env.objects:
        if o.type.name != 'MonoBehaviour':
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            errlog.note()
            continue
        if 'useClipping' in tt and not tt['useClipping']:
            tt['useClipping'] = 1
            o.save_typetree(tt)
            n += 1
    return n


def _load_target(data_a):
    """打开目标的 Spine 包。骨骼资源声明了「叠加也换材质」却一份叠加材质都没给的，关掉这个声明（2027-01-01）：
    原版骨骼没有叠加插槽所以没事（1503 的开场立绘），一代几乎都有，不关就拿到空材质、一开战被踢回标题。
    关掉以后叠加插槽用普通材质画，发光效果和其它目标一样（运行库把顶点透明度写成 0）。"""
    from ..unitypy import UnityPy
    env = UnityPy.load(data_a)
    for o in env.objects:
        if o.type.name != 'MonoBehaviour':
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            errlog.note()
            continue
        bm = tt.get('blendModeMaterials') if 'skeletonJSON' in tt else None
        if bm and bm.get('applyAdditiveMaterial') and not bm.get('additiveMaterials'):
            bm['applyAdditiveMaterial'] = 0
            o.save_typetree(tt)
    return env


def fit_blend_modes(env, skel, page, skel_path_id=None):
    """目标的骨骼资源要求按混合模式换材质（requiresBlendModeMaterials），却没备齐骨骼要用的那几种时，把缺材质的插槽
    改成普通混合（2027-01-01）。不改的话游戏给这些插槽一个空材质，开场立绘画到它就抛异常，每次开战都被踢回标题
    （玛莉亚 1002 只备了正片叠底，一代蛟螭 3504 有 10 个滤色插槽）。备齐的插槽不动；不要求换材质的目标本来就全用普通材质画，也不动。
    page：写进图集的页名；skel_path_id：主骨骼对象 PathID（含背景骨骼的包只检查主骨骼自己的资产）。返回改了几个插槽。"""
    used = {s['blend'] for s in skel.get('slots') or [] if s.get('blend', 'normal') != 'normal'}
    if not used:
        return 0
    lack = set()
    for o in env.objects:
        if o.type.name != 'MonoBehaviour':
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            errlog.note()
            continue
        sj = tt.get('skeletonJSON') if isinstance(tt, dict) else None
        if not isinstance(sj, dict):
            continue
        if skel_path_id is not None and sj.get('m_PathID') != skel_path_id:
            continue
        bm = tt.get('blendModeMaterials')
        if not isinstance(bm, dict) or not bm.get('requiresBlendModeMaterials'):
            continue
        for mode in used:
            if mode == 'additive' and not bm.get('applyAdditiveMaterial'):
                continue                      # 叠加默认用普通材质画，不换
            if not any(isinstance(x, dict) and x.get('pageName') == page
                       and isinstance(x.get('material'), dict) and x['material'].get('m_PathID')
                       for x in bm.get(mode + 'Materials') or []):
                lack.add(mode)
    n = 0
    for s in skel['slots'] if lack else ():
        if s.get('blend') in lack:
            del s['blend']
            n += 1
    return n


def spine_chain(env, skel_obj):
    """主骨骼在预制体里的显示比例：(k, px, py)，预制体里的位置 = k × 骨骼坐标 + (px, py)。
    k = SkeletonDataAsset.scale × Spine 节点到预制体根的节点缩放连乘（只看 x）。找不到返回 None。"""
    mbs = []
    for o in env.objects:
        if o.type.name == 'MonoBehaviour':
            try:
                mbs.append((o, o.read_typetree()))
            except Exception:
                errlog.note()
    sda = next(((o.path_id, float(tt.get('scale') or 0.01)) for o, tt in mbs
                if isinstance(tt.get('skeletonJSON'), dict) and tt['skeletonJSON'].get('m_PathID') == skel_obj.path_id), None)
    if not sda:
        return None
    go = next((tt['m_GameObject']['m_PathID'] for o, tt in mbs
               if isinstance(tt.get('skeletonDataAsset'), dict) and tt['skeletonDataAsset'].get('m_PathID') == sda[0]
               and isinstance(tt.get('m_GameObject'), dict)), None)
    trs, by_go = {}, {}
    for o in env.objects:
        if o.type.name in ('Transform', 'RectTransform'):
            try:
                tt = o.read_typetree()
            except Exception:
                errlog.note()
                continue
            trs[o.path_id] = tt
            by_go[tt['m_GameObject']['m_PathID']] = o.path_id
    cur = by_go.get(go)
    if cur is None:
        return None
    k, px, py, seen = sda[1], 0.0, 0.0, set()
    while cur in trs and cur not in seen:
        seen.add(cur)
        t = trs[cur]
        s, p = t['m_LocalScale']['x'], t['m_LocalPosition']
        px, py, k = p['x'] + s * px, p['y'] + s * py, k * s
        cur = (t.get('m_Father') or {}).get('m_PathID')
    return (k, px, py) if k > 1e-9 else None


def refit_to_chain(d, kind, chain):
    """按目标预制体的实际比例把摆好的骨骼整体换算过去（等比缩放 + 根骨骼平移），显示效果和放进二代普通皮肤一样。
    返回 (r, tx, ty)：新坐标 = r × 原坐标 + (tx, ty)；不用换算返回 None。"""
    ref = SPINE_REF.get(kind)
    if not ref or not chain:
        return None
    k0, x0, y0 = ref
    k, px, py = chain
    r, tx, ty = k0 / k, (x0 - px) / k, (y0 - py) / k
    if abs(r - 1) < 0.01 and abs(tx) < 2 and abs(ty) < 2:
        return None
    scale_skeleton(d, r)
    root = d['bones'][0]
    root['x'] = round(root.get('x', 0) + tx, 3)
    root['y'] = round(root.get('y', 0) + ty, 3)
    return r, tx, ty


def _reload_spine(data_a, sk_name, base):
    """重做一遍时重新载入目标包，返回 (包, 主骨骼, 图集, 贴图)。"""
    env = _load_target(data_a)
    texts = [o.read() for o in env.objects if o.type.name == 'TextAsset']
    skel = max((d for d in texts if d.m_Name == sk_name), key=lambda d: len(_script_bytes(d)))
    atlas = next(d for d in texts if d.m_Name == base + '.atlas')
    return env, skel, atlas, next(o.read() for o in env.objects if o.type.name == 'Texture2D' and o.read().m_Name == base)


def _save_dxt5_spine(data_a, sk_name, base, skel, skel_bytes, atlas_str, pma_img):
    """静态主战者超出预算时重装目标包并改存 DXT5（同步补回剪裁开关）。"""
    env2, sk2, at2, tx2 = _reload_spine(data_a, sk_name, base)
    enable_clipping(env2, skel)
    sk2.m_Name = payload_name(skel_bytes, base)
    sk2.m_Script = skel_bytes
    sk2.save()
    at2.m_Script = atlas_str
    at2.save()
    _set_textures(env2, [(tx2, pma_img, True, {'m_TextureFormat': 12})])
    return env2.file.save(packer=texfit_flags(env2))


def _skeleton_out(env, skel, base, skel_path_id=None):
    """骨骼改好以后，和目标模型的组件对一遍（剪裁、混合材质），再转成要写进包的内容：(资源名, 字节)。"""
    enable_clipping(env, skel)
    n = fit_blend_modes(env, skel, base + '.png', skel_path_id=skel_path_id)
    if n:
        print(f'[一代主战者] {base}：{n} 个插槽的混合模式没有对应的材质，改用普通材质', flush=True)
    return skeleton_payload(skel, base)


def rewrite_spine_bundle(data_a, kind, leader, pack, head=None, budget=None, hq=False, adjust=None, evo_voice=True):
    """二代 Spine 预制体包（class_* 战斗模型 / vs_* 对战立绘）：骨骼换成一代的（转 4.2 JSON），图集、贴图跟着换。
    包里的对象、名字、引用关系都不动，只改这三样的内容（骨骼文本资源的名字去掉 .skel，游戏就按 JSON 读）。
    adjust：用户在「位置调整」里设的这一界面（kind）的偏移/缩放（2026-12-08），None = 自动摆放。
    evo_voice：这个目标的语音包也由一代替换生成（双形态语音的进化后新事件在里面）。False = 语音包不归一代管（普通换皮设了
    语音、没下载），进化后动作不改事件名，免得播不存在的事件没声音（2026-12-08）。"""
    env = _load_target(data_a)
    tas = [o for o in env.objects if o.type.name == 'TextAsset']
    skels = [(o, o.read()) for o in tas]
    # 骨骼一般是二进制 .skel；阿尼亚（1406）的模型、对战立绘存成 .json（2026-12-04 全量测试发现，原来直接报「包里没有 Spine 骨骼」）
    skels = [(o, d) for o, d in skels if d.m_Name.endswith(('.skel', '.json'))]
    if not skels:
        raise ValueError('包里没有 Spine 骨骼')
    # 主骨骼：最大的那个（有的包另带背景骨骼 *_bg）
    o_sk, d_sk = max(skels, key=lambda x: len(_script_bytes(x[1])))
    sk_name = d_sk.m_Name
    base = sk_name[:-len('.skel')] if sk_name.endswith('.skel') else sk_name[:-len('.json')]
    names = skeleton_names_of(_script_bytes(d_sk)) or ['00_idle']
    d_at = next((o.read() for o in tas if o.read().m_Name == base + '.atlas'), None)
    tex = next((o.read() for o in env.objects if o.type.name == 'Texture2D' and o.read().m_Name == base), None)
    if d_at is None or tex is None:
        raise ValueError(f'找不到 {base} 的图集或贴图')
    sv1_src = json.loads(pack.read(leader['files']['skel']).decode('utf-8-sig'))
    chibi = kind == 'vs' and is_chibi(leader, pack)
    page_text_src = _flatten_single_atlas_page(pack.read(leader['files']['atlas']).decode('utf-8-sig'))
    sv1_src, page_text_src = trim_region_names(sv1_src, page_text_src)
    img_src = pack.image(leader['files']['tex'])
    wb_bytes = _script_bytes(d_sk)

    is_static = bool(leader.get('static'))         # 这种可能要按更小的预算重做一遍，来源要留着；其它的用完就放

    def _prepare_skel_and_img(static_budget):
        cur_sv1 = _jcopy(sv1_src) if is_static else sv1_src
        cur_pt = page_text_src
        cur_im = img_src
        if leader.get('static'):
            idle = static_idle(cur_sv1, leader, cur_im, cur_pt, kind, static_budget, pack=pack, hq=hq)
            if idle:
                cur_im, cur_pt = idle
        cur_wide = bool(cur_sv1.pop('_wide_cutin', False))
        bgd = classic_bg(leader) if kind == 'class' else None
        cur_sk = build_skeleton(cur_sv1, placement_head(leader, pack), kind, names,
                                body=(leader.get('frame') or {}).get('body') if chibi else None, max_top=VS_TOP if chibi else None,
                                emote=leader.get('emote'), bg=bgd[0] if bgd else None, adjust=adjust,
                                anim_map=leader.get('anim_map'))
        cur_bgn = cur_sk.pop('_bg_slots', 0)
        cur_place = cur_sk.pop('_place', (1.0, 0.0, 0.0))
        if kind == 'class':
            apply_evo_tune(cur_sk, leader, has_bg=bool(cur_bgn))
        fit = refit_to_chain(cur_sk, kind, spine_chain(env, o_sk))
        cur_cc = CUTIN_CENTER
        if fit:
            r, tx, ty = fit
            cur_place = (cur_place[0] * r, cur_place[1] * r + tx, cur_place[2] * r + ty)
            cur_cc = (CUTIN_CENTER[0] * r + tx, CUTIN_CENTER[1] * r + ty)
            if static_budget == budget:
                print(f'[一代主战者] {base} 的预制体比例和二代普通皮肤不同，骨骼按 {r:.3f} 倍换算', flush=True)
        inject_wb_events(cur_sk, wb_bytes, zero_evo=kind == 'class' and bool((leader.get('files') or {}).get('evo_se')),
                         evo_keys=evo_voice_keys(leader) if kind == 'class' and evo_voice else None)
        return cur_sk, cur_im, cur_pt, bgd, cur_bgn, cur_place, cur_wide, cur_cc

    skel, img, page_text, bgd, bg_n, place, wide_bg, cutin_center = _prepare_skel_and_img(budget)
    if not is_static:
        sv1_src = img_src = None
    if kind == 'vs' and VS_TRIM and not leader.get('static'):
        # 入场立绘只播待机、还被立绘框裁掉下半身，却装着整张战斗模型贴图（进化部件、特效都在）：
        # 要放进二代原文件大小，只能整张缩小（2026-12-05 全量测试：83 位缩到 63%～95%，入场立绘明显变糊）。
        # 去掉用不到的附件、剩下的图块排紧，省出来的空间让纹理保持原尺寸甚至放大
        try:
            tr = trim_vs_atlas(skel, img, page_text)
            if tr:
                img, page_text = tr
        except Exception as ex:
            print(f'[一代主战者] 入场立绘贴图精简失败，用整张贴图：{ex!r}', flush=True)
    img_orig = img
    upscaled_wh = None if leader.get('static') else _nonstatic_target_wh(
        img_orig, kind, bool(bg_n), tex.m_TextureFormat, budget, hq=hq)
    if upscaled_wh:
        img = _upscale_nonstatic_img(img_orig, upscaled_wh)
    elif not is_static:
        img_orig = None
    skel_pre = _jcopy(skel) if upscaled_wh else None

    def _pack_variant(cur_env, cur_sk_obj, cur_at_obj, cur_tx_obj, cur_img, cur_skel, fmt_override=None):
        if isinstance(cur_img, list):
            cur_img = cur_img.pop()              # 装在列表里传进来的：外面不再留着，用完就能释放
        if kind == 'class' and not leader.get('static'):
            from PIL import Image as _Image
            if hq:
                if cur_img.height > 8192:
                    sc_h = 8192 / cur_img.height
                    cur_img = cur_img.resize((max(4, round(cur_img.width * sc_h / 4) * 4), 8192), _Image.LANCZOS)
            elif bg_n and cur_img.height > 6400:
                sc_h = 6144 / cur_img.height
                cur_img = cur_img.resize((max(4, round(cur_img.width * sc_h / 4) * 4), 6144), _Image.LANCZOS)
            elif not bg_n and cur_img.height > 7168:
                sc_h = 7168 / cur_img.height
                cur_img = cur_img.resize((max(4, round(cur_img.width * sc_h / 4) * 4), 7168), _Image.LANCZOS)
        if bg_n:
            cur_img, cur_page = merge_bg_page(cur_img, page_text, bgd[2], bgd[1], max_h=16384 if hq else 7808)
        else:
            cur_page = page_text
        cutin = kind == 'class' and leader.get('static') and static_cutin(
            cur_skel, cur_img, cur_page, wide_bg=wide_bg, center=cutin_center,
            cutin_scale=UMA_CUTIN_SCALE if str(leader.get('id') or '') in UMA_IDS else None)
        cutin_box = cur_skel.pop('_cutin_box', None)
        if cutin:
            cur_img = cutin
        if WB_EVO_FX and kind == 'class' and not bg_n and not cutin and sum(1 for s_ in cur_skel.get('slots', []) if s_['name'].startswith('EF')) < 120:
            # 一代自己有进化背景（神殿等）或自带完整全屏进化特效（如 3308 艾希连德凛克 128 个 EF_ 槽位）时不再叠二代那个皮肤的进化特效
            fx = wb_fx_for(wb_bytes)
            if fx:
                try:
                    cur_img, cur_page, _n = graft_fx(cur_skel, fx, cur_tx_obj.image, cur_img, cur_page, max_h=16384 if hq else 8192)
                except Exception as ex:          # 特效拼不上不影响主体
                    print(f'[一代主战者] 二代进化特效移植失败：{ex!r}', flush=True)
        # 赛马娘进化背景用原版整帧时（不是宽幅的模糊背景层），整帧画面里已经画着一代的光斑等特效，不再叠一代粒子特效：
        # 粒子按一代镜头范围铺开，比整帧大好几倍，会在画面外糊一大片（2026-12-08 背景重了一层很糊的）
        uma_full_frame = bool(cutin) and not wide_bg and str(leader.get('id') or '') in UMA_IDS
        if kind == 'class' and not uma_full_frame:
            pf = classic_pfx(leader, place, list(cur_skel.get('animations', {})), cutin_box=cutin_box)
            if pf:
                try:
                    cur_img, cur_page, _n = graft_fx(cur_skel, pf[0], pf[1], cur_img, cur_page, prefix='p1fx', max_h=16384 if hq else 8192)
                except Exception as ex:
                    print(f'[一代主战者] 一代粒子特效移植失败：{ex!r}', flush=True)
        if kind == 'class':
            settle_opponent_evolve(cur_skel)
            if str(leader.get('id') or '') in UMA_IDS:
                uma_result_scale(cur_skel)
        uma_reshow(cur_skel)
        uma_front(cur_skel)
        gone = drop_missing_regions(cur_skel, cur_page)
        if gone:
            print(f'[一代主战者] {base}：{len(gone)} 个附件的图集区域不存在，已去掉（{", ".join(sorted({g[3] for g in gone})[:6])}）', flush=True)
        sk_pid = getattr(cur_sk_obj, 'object_reader', None)
        sk_name_out, sk_bytes = _skeleton_out(cur_env, cur_skel, base, skel_path_id=sk_pid.path_id if sk_pid else None)
        cur_sk_obj.m_Name = sk_name_out
        cur_sk_obj.m_Script = sk_bytes
        cur_sk_obj.save()
        at_str = rename_atlas_page(cur_page, base + '.png')
        cur_at_obj.m_Script = at_str
        cur_at_obj.save()
        pma = _premultiply(cur_img, inplace=not is_static)
        cur_img = None
        extra = ({'m_TextureFormat': fmt_override},) if fmt_override else ()
        todo = [(cur_tx_obj, pma, True, *extra)]
        if not is_static:
            pma = None                       # 只有动态立绘还要用它改格式重试
        _set_textures(cur_env, todo)
        return cur_env.file.save(packer=texfit_flags(cur_env)), sk_bytes, at_str, pma

    box, img = [img], None                  # 下面要再用时会重新赋值
    out, skel_bytes, atlas_str, pma_img = _pack_variant(env, d_sk, d_at, tex, box, skel)
    if upscaled_wh and budget and len(out) > budget:
        import math
        cur_scale = upscaled_wh[0] / img_orig.width
        fit_scale = cur_scale * math.sqrt((budget * 0.94) / len(out))
        retry_img = img_orig
        if fit_scale >= 1.15:
            rw = min(8192, max(4, int(round(img_orig.width * fit_scale / 4)) * 4))
            rh = min(8192, max(4, int(round(img_orig.height * fit_scale / 4)) * 4))
            if rw > img_orig.width or rh > img_orig.height:
                retry_img = _upscale_nonstatic_img(img_orig, (rw, rh))
        print(f'[一代主战者] 超分后 {len(out)} > 预算 {budget}，改用 {retry_img.size} 重试', flush=True)
        env2, sk2, at2, tx2 = _reload_spine(data_a, sk_name, base)
        skel_retry = _jcopy(skel_pre) if retry_img is not img_orig else skel_pre
        out, skel_bytes, atlas_str, pma_img = _pack_variant(env2, sk2, at2, tx2, retry_img, skel_retry)
        if retry_img is not img_orig and len(out) > budget:
            env3, sk3, at3, tx3 = _reload_spine(data_a, sk_name, base)
            out, skel_bytes, atlas_str, pma_img = _pack_variant(env3, sk3, at3, tx3, img_orig, skel_pre)
    if leader.get('static') and tex.m_TextureFormat == 25 and budget and len(out) > budget and not hq:
        out = _save_dxt5_spine(data_a, sk_name, base, skel, skel_bytes, atlas_str, pma_img)
    if leader.get('static') and budget and len(out) > budget:
        tight_bgt = max(int(budget * 0.40), int(budget * (budget * 0.90) / len(out)))
        img = pma_img = out = None                   # 重做一遍，前一遍的先放掉
        skel, img, page_text, bgd, bg_n, place, wide_bg, cutin_center = _prepare_skel_and_img(tight_bgt)
        env2, sk2, at2, tx2 = _reload_spine(data_a, sk_name, base)
        out, skel_bytes, atlas_str, pma_img = _pack_variant(env2, sk2, at2, tx2, img, skel, fmt_override=None if hq else (12 if tex.m_TextureFormat == 25 else None))
        if hq and tex.m_TextureFormat == 25 and len(out) > budget:
            out = _save_dxt5_spine(data_a, sk_name, base, skel, skel_bytes, atlas_str, pma_img)
    return out


# ------------------------------------------------------------------ 图片类资源
def _full_rect_sprite(tt):
    """把 Sprite 的网格换成覆盖整块区域的矩形（原来贴着人物轮廓的紧密网格会把新人物裁掉）。不支持返回 None。"""
    import struct
    from .. import texfit
    rd = tt['m_RD']
    vd = rd['m_VertexData']
    chans = vd['m_Channels']
    if not chans or chans[0]['dimension'] < 2 or chans[0]['format'] != 0 or tt['m_SpriteAtlas']['m_PathID']:
        return None
    strides = {}
    for c in chans:
        if c['dimension']:
            size = texfit._VFMT_SIZE.get(c['format'])
            if size is None:
                return None
            strides[c['stream']] = max(strides.get(c['stream'], 0), c['offset'] + size * c['dimension'])
    n = 4
    starts, pos = {}, 0
    for st in sorted(strides):
        pos = (pos + 15) // 16 * 16
        starts[st] = pos
        pos += strides[st] * n
    raw = bytearray(pos)
    ppu = tt['m_PixelsToUnits']
    r = tt['m_Rect']
    w, h = r['width'] / ppu, r['height'] / ppu
    px, py = tt['m_Pivot']['x'], tt['m_Pivot']['y']
    x0, x1, y0, y1 = -px * w, (1 - px) * w, -py * h, (1 - py) * h
    p = chans[0]
    for i, (x, y) in enumerate(((x0, y1), (x1, y1), (x0, y0), (x1, y0))):
        off = starts[p['stream']] + i * strides[p['stream']] + p['offset']
        struct.pack_into('<3f' if p['dimension'] >= 3 else '<2f', raw, off, *((x, y, 0.0) if p['dimension'] >= 3 else (x, y)))
    out = _jcopy(tt)
    ro = out['m_RD']
    ro['m_VertexData']['m_VertexCount'] = n
    ro['m_VertexData']['m_DataSize'] = bytes(raw) if isinstance(vd['m_DataSize'], (bytes, bytearray)) else list(raw)
    ib = struct.pack('<6H', 0, 1, 2, 2, 1, 3)
    ro['m_IndexBuffer'] = ib if isinstance(rd['m_IndexBuffer'], (bytes, bytearray)) else list(ib)
    sm = _jcopy(rd['m_SubMeshes'][0])
    sm.update(firstByte=0, indexCount=6, topology=0, baseVertex=0, firstVertex=0, vertexCount=n)
    if 'localAABB' in sm:
        sm['localAABB'] = {'m_Center': {'x': (x0 + x1) / 2, 'y': (y0 + y1) / 2, 'z': 0.0},
                           'm_Extent': {'x': (x1 - x0) / 2, 'y': (y1 - y0) / 2, 'z': 0.0}}
    ro['m_SubMeshes'] = [sm]
    ro['settingsRaw'] = rd['settingsRaw'] & ~0x40          # 网格类型：紧密 → 整块矩形
    tr = rd['textureRect']
    ro['textureRect'] = {**tr, 'x': r['x'], 'y': r['y'], 'width': r['width'], 'height': r['height']}
    ro['textureRectOffset'] = {'x': 0.0, 'y': 0.0}
    if 'm_PhysicsShape' in out:
        out['m_PhysicsShape'] = []
    return out


def paint_bundle(data_a, make_image, bits=0, scale=1.0):
    """make_image(纹理名, 宽, 高) → 直通透明度的 PIL RGBA 图（尺寸等于宽高）或 None（这张不换）。
    纹理尺寸、格式不变；用到这张纹理的紧密网格 Sprite 改成整块矩形。
    放不进原文件时的后备办法：scale < 1 贴图降分辨率（Sprite 区域按比例换算，游戏里显示大小不变）；
    bits > 0 每通道只留这么多位（会出现色带，最后才用）。"""
    from ..unitypy import UnityPy
    from .. import texfit
    env = UnityPy.load(data_a)
    by_tex = texfit._sprites_by_texture(env)
    todo = []
    for o in env.objects:
        if o.type.name != 'Texture2D':
            continue
        t = o.read()
        if getattr(make_image, 'needs_orig', False):
            img = make_image(t.m_Name, t.m_Width, t.m_Height, lambda t=t: t.image)
        else:
            img = make_image(t.m_Name, t.m_Width, t.m_Height)
        if img is None:
            continue
        img = img.convert('RGBA')
        if img.size != (t.m_Width, t.m_Height):
            img = img.resize((t.m_Width, t.m_Height))
        W, H = t.m_Width, t.m_Height
        w, h = W, H
        sprites = by_tex.get(o.path_id, [])
        if scale < 1 and sprites:
            w, h = max(4, round(W * scale / 4) * 4), max(4, round(H * scale / 4) * 4)
        pending = []
        for so in sprites:
            tt = so.read_typetree()
            if tt['m_RD']['settingsRaw'] & 0x40 and tt['m_RD']['m_VertexData']['m_VertexCount'] > 4:
                tt = _full_rect_sprite(tt) or tt
            sc = texfit._transplant_sprite(tt, tt, (W, H), (w, h), (W, H)) if (w, h) != (W, H) else tt
            if sc is None:
                w, h = W, H                  # 任一 Sprite 换算不了则整张贴图不降分辨率
            pending.append((so, tt, sc))
        for so, tt, sc in pending:
            so.save_typetree(sc if ((w, h) != (W, H) and sc is not None) else tt)
        if (w, h) != (W, H):
            from PIL import Image as _I
            img = img.resize((w, h), _I.LANCZOS)
        if bits:
            img = texfit.posterize(img, bits)
        todo.append((t, img, False))
    if not todo:
        return None
    _set_textures(env, todo)
    return env.file.save(packer=texfit_flags(env))


def _alpha_box(img):
    bb = img.getchannel('A').point(lambda v: 255 if v > 24 else 0).getbbox()
    return bb or (0, 0, img.width, img.height)


CROP_MAX_PX = 36_000_000      # _crop 画布超过这么多像素先缩原图（约 144 MB RGBA）


def _crop(img, box, out_wh, fill=(0, 0, 0, 0)):
    """按 box（可超出原图）裁剪并缩放到 out_wh；大图（如入场立绘）自动防暗边并做温和保锐。"""
    from PIL import Image, ImageFilter
    bw, bh = box[2] - box[0], box[3] - box[1]
    if bw * bh > CROP_MAX_PX and bw > 2 * out_wh[0]:
        # 裁剪框特别大（位置调整缩小到 0.3 倍时框会放大 3 倍多，高清立绘能到上万像素见方、画布几百 MB）：
        # 先把原图缩到「框 = 输出 2 倍宽」再裁。平常的框达不到这个大小，结果和以前一样
        z = 2 * out_wh[0] / bw
        img = img.resize((max(1, round(img.width * z)), max(1, round(img.height * z))), Image.LANCZOS)
        box = [v * z for v in box]
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    canvas = Image.new('RGBA', (x1 - x0, y1 - y0), fill)
    canvas.paste(img, (-x0, -y0))            # 背景全透明，直接复制像素（带透明度）
    if max(out_wh) >= 512 and fill == (0, 0, 0, 0):
        # 先缩小再扩色（2026-12-10 提速：以前在裁剪框原尺寸——常有几千像素见方——上做 3 轮模糊扩色再缩小，每张 1 秒多）。
        # Pillow 缩放 RGBA 时会先预乘透明度，边缘本来就不会混出黑边；扩色只是让透明区有合理的颜色
        # （游戏里贴图过滤、压缩块不混黑），在缩小后的图上做就够了，像素少几十倍。
        small = canvas.convert('RGBA').resize(out_wh, Image.LANCZOS)
        rgb = _bleed_rgb(small, radii=(1, 2, 4))
        rgb = rgb.filter(ImageFilter.UnsharpMask(radius=0.8, percent=35, threshold=2))
        r, g, b = rgb.split()
        return Image.merge('RGBA', (r, g, b, small.getchannel('A')))
    return canvas.resize(out_wh, Image.LANCZOS)


def portrait_crop(base, out_wh, head_ratio, top_pad=0.06, cx_bias=0.0, adjust=None, layout='vs'):
    """从一代全身立绘（透明背景）裁人物上半身：头顶留 top_pad，画面高度 = 人物高 × head_ratio。
    Q 版、小动物（乌萨奇等）人物矮、头占比大，裁上半身只剩耳朵或半张脸：整只放进画面（上下各留一点边）。
    adjust：「位置调整」的值；没有脸框可用，按画面中心、一个头高 = 正常主战者在这张图里的头高（FACE_LAYOUT[layout]）算。"""
    x0, y0, x1, y1 = _alpha_box(base)
    bh = y1 - y0
    ow, oh = out_wh
    if bh < FULL_FIGURE * base.height / 1024:
        h = bh * (1 + 2 * top_pad)
        w = h * ow / oh
        if w < (x1 - x0) * 1.04:                  # 横向也要放得下（竖长的图）
            w = (x1 - x0) * 1.04
            h = w * oh / ow
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    else:
        h = bh * head_ratio
        w = h * ow / oh
        cx = (x0 + x1) / 2 + cx_bias * w
        top = y0 - h * top_pad
        box = (cx - w / 2, top, cx + w / 2, top + h)
    if adjust:
        box = adjust_box(box, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                         (box[3] - box[1]) * FACE_LAYOUT[layout][2] * FACE_HEAD[2], adjust)
    return _crop(base, box, out_wh)


def cover(img, out_wh):
    """等比缩放铺满 out_wh，居中裁掉多余部分。"""
    from PIL import Image
    ow, oh = out_wh
    s = max(ow / img.width, oh / img.height)
    im = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    l, t = (im.width - ow) // 2, (im.height - oh) // 2
    return im.crop((l, t, l + ow, t + oh))


def contain(img, out_wh):
    """等比缩放放进 out_wh，四周透明。"""
    from PIL import Image
    ow, oh = out_wh
    s = min(ow / img.width, oh / img.height)
    im = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    c = Image.new('RGBA', out_wh, (0, 0, 0, 0))
    c.alpha_composite(im, ((ow - im.width) // 2, (oh - im.height) // 2))
    return c


def image_for(asset_name, leader, pack, vs_adjust=None, class_adjust=None):
    """二代某个图片资源该画什么：返回 make_image 函数（给 paint_bundle 用），不认识的资源返回 None。
    vs_adjust：「位置调整」里入场立绘那套值，只用于 LeaderSkinVs / LeaderSkinVsLow（低画质对战开场、卡组详情的立绘图）。
    class_adjust：「位置调整」里战斗头像框那套值，只用于 LeaderSkinLow（低画质时对战里的主战者静态图，2026-12-17）。"""
    f = leader['files']
    get = lambda k: pack.image(f[k]) if k in f else None  # noqa: E731
    n = asset_name

    def maker(fn):
        def mk(tex, w, h):
            try:
                return fn(w, h)
            except Exception:
                errlog.note()
                return None
        return mk
    def by_face(kind, head_ratio, top_pad=0.06, adjust=None):
        """按脸定位裁全身立绘；Q 版、找不到脸的，用以前按人物高度裁的办法。"""
        def fn(w, h):
            base = get('base')
            face = None if is_chibi(leader, pack) else leader_face(leader, pack)
            if not face:
                return portrait_crop(base, (w, h), head_ratio, top_pad, adjust=adjust,
                                     layout=kind if kind in ('vs', 'low') else 'vs')
            if kind == 'deck':
                return deck_char(base, face, (w, h))
            return face_crop(base, face, (w, h), FACE_LAYOUT[kind], adjust=adjust)
        return fn
    if '/LeaderSkinLow/' in n:                         # 战斗低配模式的静态立绘（胸像）
        # 低画质时对战里显示这张图而不是骨骼：跟着「位置调整」的战斗头像框那套值走（2026-12-17 游戏内实际情况
        # 跟功能里面调整完的位置不一样——以前只调了骨骼，低画质下调了等于没调）。没调过的输出逐像素和以前一样
        return maker(by_face('low', 0.55, adjust=norm_adjust(class_adjust)))
    if '/LeaderSkinVs' in n:                           # 低画质对战开场（VsLow）、卡组详情的立绘图（近景）
        return maker(by_face('vs', 0.56, adjust=norm_adjust(vs_adjust)))
    if '/utx_pict_leader_' in n:                       # 职业/主战者选择的大立绘
        return maker(by_face('pict', 0.75, 0.03))
    if n.endswith('_char') and '/Deck/' in n:          # 卡组横幅里的人物
        return maker(by_face('deck', 0.36, 0.03))
    if '/utx_btn_class_leader_' in n or '/utx_btn_vs_leader_' in n:
        return maker(lambda w, h: get('head').resize((w, h)))
    if '/utx_btn_leader_skin_' in n:
        return maker(lambda w, h: contain(get('profile') or get('head'), (w, h)))
    if '/LeaderSkinThumbnail/' in n or '/LeaderSkinHologram/' in n or '/ShopLeaderSkinThumbnail/' in n:
        return maker(lambda w, h: cover(get('profile') or get('head'), (w, h)))
    if n.startswith('Card/Header/log_leader_'):
        return maker(lambda w, h: cover(get('log'), (w, h)) if 'log' in f else None)
    if '/HeroEmblem/' in n:                            # 自走棋的玩家头像（圆形大头）
        return maker(by_face('emblem', 0.3, 0.05))
    return None


# ------------------------------------------------------------------ 主战者选择界面的边框（2026-12-08）
# 在选择主战者界面，如果替换后的主战者有自己的专属边框用专属的，没有的就用游戏默认边框。
# 游戏（View.dll BtnLeaderSkinChoice.GetSprite / DeckEditUtil.GetLeaderSkinPath）选主战者、换皮肤列表直接显示
# UI/ClassChar/utx_btn_leader_skin_{id}（580×580 圆章）和 utx_btn_class_leader_{id}（200×200 方形头像），
# 边框是画在这两张图里的，不按 SkinType 另加：豪华/专属边框皮肤的圆章画的是它的战斗边框（≈战斗边框 ×1.02，
# 中心 (290,291)），普通皮肤是同一个金色盾形默认框；方形头像所有二代皮肤都是同一个细金框。
# 一代主战者以前圆章只画了人物（没有边框）、方形头像用一代自带的一代框。现在：
#   圆章：对战里显示一代边框（挂上边框槽位）→ 画同一张一代边框；否则 → 二代默认盾形框（从游戏里普通皮肤的圆章求出来）
#   方形头像：二代没有专属方形框，一律用二代默认细金框
UI_FRAME_VER = 'uiframe-1'          # 这两种图的画法变了改这里（进生成缓存键）
MEDAL_FRAME_SCALE = 1.02            # 圆章里的边框 ≈ 战斗边框（500×480）× 1.02，中心 (290, 291)（量了 15 个专属边框皮肤）
MEDAL_FRAME_CENTER = (290 / 580, 291 / 580)


def ui_frame_template(images):
    """从多张同尺寸、同一个默认边框的二代图（普通皮肤的圆章 / 方形头像）求出边框层：
    逐像素取中位数，各图之间几乎不变的像素就是边框（人物和背景每张都不一样）。
    返回 (边框 RGBA, 外形 L)；外形 = 整个图标的不透明范围（窗口 + 边框）。图太少返回 None。"""
    import numpy as np
    from PIL import Image
    ims = [im.convert('RGBA') for im in images if im is not None]
    if len(ims) < 5:
        return None
    size = max({im.size for im in ims}, key=lambda s: sum(1 for im in ims if im.size == s))
    arr = np.stack([np.asarray(im, np.float32) for im in ims if im.size == size])
    if len(arr) < 5:
        return None
    med = np.median(arr, axis=0)
    dev = np.median(np.abs(arr - med), axis=0)[..., :3].max(-1)
    w = np.clip((24.0 - dev) / 16.0, 0.0, 1.0) * (med[..., 3] / 255.0)       # 软过渡，边框和人物交界不生硬
    frame = med.copy()
    frame[..., 3] = 255.0 * w
    if (w > 0.5).sum() < 0.01 * w.size:
        return None                                       # 没找到共同的边框（游戏改版了？）→ 按旧画法
    return (Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8), 'RGBA'),
            Image.fromarray(np.clip(med[..., 3], 0, 255).astype(np.uint8), 'L'))


def _medal_bg(head, size):
    """圆章背景：取一代头像（自带背景）上面两个角的颜色做径向渐变（中间亮、四周暗），跟二代圆章的底色风格接近。"""
    import numpy as np
    from PIL import Image
    a = np.asarray(head.convert('RGB'), np.float32)
    H, W = a.shape[:2]
    m, p = max(1, int(W * 0.08)), max(2, int(W * 0.16))
    col = np.median(np.concatenate([a[m:m + p, m:m + p].reshape(-1, 3),
                                    a[m:m + p, W - m - p:W - m].reshape(-1, 3)]), axis=0)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    r = np.hypot(xx - size * 0.5, yy - size * 0.42) / (size * 0.62)
    k = np.clip(1.25 - 0.65 * r, 0.45, 1.25)[..., None]
    return Image.fromarray(np.clip(col * k, 0, 255).astype(np.uint8), 'RGB').convert('RGBA')


MEDAL_FACE = (0.5, 0.36, 0.2)       # 圆章里脸框的位置/大小（照二代圆章：脸在中间偏上，露出上半身）


def medal_maker(leader, pack, fk=None, template=None):
    """一代主战者的选择界面圆章（utx_btn_leader_skin_*）画笔：人物 + 边框。
    fk：一代边框键（frame_key 的结果，对战里也挂这套一代边框时给）→ 画 data/classic_frames.zip 里同一张边框；
    否则用 template（二代默认盾形框，ui_frame_template 的结果，或返回它的函数）。两样都拿不到返回 None（按旧画法）。"""
    f = leader['files']

    def mk(tex, w, h):
        import numpy as np
        from PIL import Image
        try:
            S = 580
            if fk:
                fr_im = _read_frame_asset(f'leader/{fk}.png') or _read_frame_asset('leader/default.png')
                mask = _read_frame_asset('mask.png')
                if fr_im is None or mask is None:
                    return None
                s = MEDAL_FRAME_SCALE
                fw, fh = round(fr_im.width * s), round(fr_im.height * s)
                x0, y0 = round(S * MEDAL_FRAME_CENTER[0] - fw / 2), round(S * MEDAL_FRAME_CENTER[1] - fh / 2)
                frame = Image.new('RGBA', (S, S), (0, 0, 0, 0))
                frame.paste(fr_im.resize((fw, fh), Image.LANCZOS), (x0, y0))
                shape = Image.new('L', (S, S), 0)
                shape.paste(mask.getchannel('A').resize((fw, fh), Image.LANCZOS), (x0, y0))
                shape = Image.fromarray(np.maximum(np.asarray(shape), np.asarray(frame.getchannel('A'))), 'L')
            else:
                tpl = template() if callable(template) else template
                if not tpl:
                    return None
                frame, shape = tpl
                if frame.size != (S, S):
                    frame, shape = frame.resize((S, S), Image.LANCZOS), shape.resize((S, S), Image.LANCZOS)
            head = pack.image(f['head']) if 'head' in f else None
            art = _medal_bg(head, S) if head is not None else Image.new('RGBA', (S, S), (40, 40, 40, 255))
            if 'base' in f:
                base = pack.image(f['base'])
                face = None if is_chibi(leader, pack) else leader_face(leader, pack)
                fig = face_crop(base, face, (S, S), MEDAL_FACE) if face else portrait_crop(base, (S, S), 0.75, 0.03)
            else:
                fig = contain(pack.image(f['profile']) if 'profile' in f else head, (S, S))
            art.alpha_composite(fig.convert('RGBA'))
            a = np.asarray(art).copy()
            a[..., 3] = (a[..., 3].astype(np.float32) * np.asarray(shape, np.float32) / 255.0).astype(np.uint8)
            out = Image.fromarray(a, 'RGBA')
            out.alpha_composite(frame)
            return out if (w, h) == (S, S) else out.resize((w, h), Image.LANCZOS)
        except Exception:
            return None
    return mk


def class_icon_maker(leader, pack, template):
    """一代主战者的方形头像（utx_btn_class_leader_*）画笔：一代头像去掉一代自带的框，套二代默认细金框。
    template：ui_frame_template 的结果（或返回它的函数）；拿不到返回 None（按旧画法，保留一代框）。"""
    f = leader['files']

    def mk(tex, w, h):
        import numpy as np
        from PIL import Image
        try:
            tpl = template() if callable(template) else template
            if not tpl or 'head' not in f:
                return None
            frame, shape = tpl
            S = frame.size
            head = pack.image(f['head'])
            ins = round(head.width * 0.085)            # 一代头像四周的一代框（缺角处最宽约 22/256）
            inner = head.crop((ins, ins, head.width - ins, head.height - ins))
            bb = shape.point(lambda v: 255 if v > 128 else 0).getbbox() or (0, 0) + S
            art = Image.new('RGBA', S, (0, 0, 0, 0))
            art.paste(cover(inner, (bb[2] - bb[0], bb[3] - bb[1])), bb[:2])
            a = np.asarray(art).copy()
            a[..., 3] = (a[..., 3].astype(np.float32) * np.asarray(shape, np.float32) / 255.0).astype(np.uint8)
            out = Image.fromarray(a, 'RGBA')
            out.alpha_composite(frame)
            return out if out.size == (w, h) else out.resize((w, h), Image.LANCZOS)
        except Exception:
            return None
    return mk


# ------------------------------------------------------------------ 一代主战者战斗边框 & 进化点边框
# 从一代资源提取并重绘贴合二代圆形轮廓的边框包（tools/build_classic_frames.py → data/classic_frames.zip）
CLASSIC_FRAME_KEYS = frozenset({
    '3301', '3302', '3303', '3304', '3306', '3307', '3315', '3328',
    '3901', '3903', '3904', '3905', '3906', '3912', '3917', '3918',
    '4002', '4201', '4413', '4601', '4602', '4603', '4604', '4606',
    '4607', '4608', '4615',
})
# 赛马娘（3601..3608, 3617）：已切纯 3D 高清序列帧并补齐黄金船 10 表情与道具修复，放开全部赛马娘可选
UMA_IDS = frozenset({'3601', '3602', '3603', '3604', '3605', '3606', '3607', '3608', '3617'})
EXCLUDED_IDS = frozenset()
_FRAME_ZIP_LOCK = None


def frame_key(cid: str) -> str:
    """一代主战者编号 → 边框资源键（专用边框 / 赛马娘 uma / 三丽鸥 sn / 通用框 default）。
    附加边框包（classic_frames_add.zip）里有 leader/<编号>.png 的也算专用边框。"""
    cid = str(cid or '')
    if cid in CLASSIC_FRAME_KEYS or cid in _add_frame_keys():
        return cid
    if cid.startswith('36'):
        return 'uma'
    if cid.startswith('43'):
        return 'sn'
    return 'default'


def _classic_frames_zip():
    """查找随工具打包的一代边框包 data/classic_frames.zip；没有时返回 None。"""
    import sys
    here = _PKG_DIR
    cands = [os.path.join(here, 'data', 'classic_frames.zip')]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_frames.zip'))
    return next((p for p in cands if os.path.isfile(p)), None)


# 附加一代边框（2026-12-13 素材来自「路西法1530_进化与主战边框资源包」）：classic_frames.zip 是外壳自带的大文件，
# 更新包只记校验值、改了它旧外壳就得重下安装包；新加的边框放这个小包，随更新包下发。读边框时先查它、再查 classic_frames.zip。
# 结构和 classic_frames.zip 一样（leader/<编号>.png 500×480 主战圆环），另可带 evo/<编号>_active.png、
# evo/<编号>_super_active.png：自己画好的进化点/超进化点外圈层（中间镂空，叠在游戏原来的光球上，见 _overlay_evo_bezel）。
FRAMES_ADD = 'classic_frames_add.zip'
# 自带外圈在「不能进化」时：新颜色 = 0.576×原色 + 0.224×灰度（调暗加部分去色；照资源包作者给的成品拟合，普通和超进化一样，误差 0.25）
EVO_DIM_KEEP, EVO_DIM_GRAY = 0.576, 0.224
_ADD_KEYS = None


def _frames_add_zip():
    """附加一代边框包 data/classic_frames_add.zip；没有时返回 None。"""
    import sys
    here = _PKG_DIR
    cands = [os.path.join(here, 'data', FRAMES_ADD)]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', FRAMES_ADD))
    return next((p for p in cands if os.path.isfile(p)), None)


def _add_frame_keys():
    """附加边框包里有主战圆环的一代编号（集合；读一次缓存）。"""
    global _ADD_KEYS
    if _ADD_KEYS is None:
        import zipfile
        keys = set()
        zp = _frames_add_zip()
        if zp:
            try:
                with zipfile.ZipFile(zp) as zf:
                    for n in zf.namelist():
                        m = re.match(r'^leader/(\w+)\.png$', n)
                        if m:
                            keys.add(m.group(1))
            except Exception:
                errlog.note()
        _ADD_KEYS = frozenset(keys)
    return _ADD_KEYS


def frame_sig(cid) -> str:
    """一代主战者用到的附加边框的指纹（进生成缓存键：附加边框换了图，已经替换过的也会重画）；
    不用附加边框时返回 ''（键和以前一样，旧缓存照用）。"""
    import hashlib
    fk = frame_key(cid)
    if fk not in _add_frame_keys():
        return ''
    h = hashlib.sha1()
    try:
        with zipfile.ZipFile(_frames_add_zip()) as zf:
            names = set(zf.namelist())
            for n in (f'leader/{fk}.png', f'evo/{fk}_active.png', f'evo/{fk}_super_active.png'):
                if n in names:
                    h.update(n.encode() + b'\0' + zf.read(n))
    except Exception:
        return ''
    return 'fadd:' + h.hexdigest()[:12]


def _read_frame_asset(subpath: str):
    """从附加边框包或 classic_frames.zip 读出一张 RGBA Image（附加包优先）；都没有返回 None。"""
    import zipfile
    from PIL import Image
    global _FRAME_ZIP_LOCK
    if _FRAME_ZIP_LOCK is None:
        _FRAME_ZIP_LOCK = threading.Lock()
    for zp in (_frames_add_zip(), _classic_frames_zip()):
        if not zp:
            continue
        with _FRAME_ZIP_LOCK:
            try:
                with zipfile.ZipFile(zp, 'r') as zf:
                    if subpath not in zf.namelist():
                        continue
                    return Image.open(io.BytesIO(zf.read(subpath))).convert('RGBA')
            except Exception:
                errlog.note()
                continue
    return None


def _bilinear_rgba(arr, sx, sy):
    import numpy as np
    h, w = arr.shape[:2]
    valid = (sx >= 0) & (sx <= w - 1) & (sy >= 0) & (sy <= h - 1)
    sx_c = np.clip(sx, 0, w - 1)
    sy_c = np.clip(sy, 0, h - 1)
    x0 = np.floor(sx_c).astype(np.int32)
    y0 = np.floor(sy_c).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    wx = (sx_c - x0)[..., None]
    wy = (sy_c - y0)[..., None]
    af = arr.astype(np.float32)
    rgb = af[..., :3] * (af[..., 3:4] / 255.0)
    pre = np.concatenate([rgb, af[..., 3:4]], axis=-1)
    c = (pre[y0, x0] * (1 - wx) * (1 - wy) +
         pre[y0, x1] * wx * (1 - wy) +
         pre[y1, x0] * (1 - wx) * wy +
         pre[y1, x1] * wx * wy)
    c[~valid] = 0.0
    out = np.zeros_like(c)
    a = c[..., 3:4]
    out[..., :3] = np.where(a > 1e-3, c[..., :3] / (np.maximum(a, 1e-3) / 255.0), 0.0)
    out[..., 3:4] = a
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def _wrap_evo_bezel(frame_im, orig_im, is_super: bool, dim: bool):
    """用同一张重绘后的一代圆形主战者边框（500x480）包住二代进化点/超进化点中央光球。"""
    import numpy as np
    from PIL import Image
    w, h = orig_im.size
    orb = np.array(orig_im.convert('RGBA'), dtype=np.uint8)
    cx, cy = w * 0.5, h * 0.5
    if is_super:
        r_orb = h * (42.0 / 136.0)
        r_out = h * (63.0 / 136.0)
    else:
        r_orb = min(w, h) * (35.0 / 116.0)
        r_out = min(w, h) * (53.5 / 116.0)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.hypot(xx - cx, yy - cy)
    orb_mask = np.clip((r_orb + 2.5 - dist) / 3.0, 0.0, 1.0)
    orb[..., 3] = np.round(orb[..., 3].astype(np.float32) * orb_mask).astype(np.uint8)

    fr = np.array(frame_im.convert('RGBA'), dtype=np.uint8)
    theta = np.arctan2(yy - cy, xx - cx)
    r_sv2_in = (206.0 * 195.0) / np.sqrt((195.0 * np.cos(theta)) ** 2 + (206.0 * np.sin(theta)) ** 2)
    t_band = (dist - (r_orb - 1.5)) / max(8.0, (r_out - (r_orb - 1.5)))
    r_f = r_sv2_in + t_band * 40.0
    sx = 250.0 + r_f * np.cos(theta)
    sy = 240.0 + r_f * np.sin(theta)
    bez = _bilinear_rgba(fr, sx, sy)
    bez_mask = np.clip((dist - (r_orb - 3.0)) / 2.5, 0.0, 1.0)
    bez[..., 3] = np.round(bez[..., 3].astype(np.float32) * bez_mask).astype(np.uint8)
    if dim:
        bez[..., :3] = np.round(bez[..., :3].astype(np.float32) * 0.62).astype(np.uint8)
    return Image.alpha_composite(Image.fromarray(orb, 'RGBA'), Image.fromarray(bez, 'RGBA'))


def _overlay_evo_bezel(layer_im, orig_im, is_super: bool, dim: bool):
    """附加边框包里自己画好的进化点/超进化点外圈层（中间镂空）叠在二代原来的中央光球上。
    光球的取法和 _wrap_evo_bezel 一样（原图在光球半径 +2.5 内保留、往外羽化）；「不能进化」用游戏原来那张灰光球，
    外圈按 EVO_DIM_KEEP/EVO_DIM_GRAY 调暗去色。资源包作者给的成品就是这样合成的（可用状态外圈逐像素一致）。"""
    import numpy as np
    from PIL import Image
    w, h = orig_im.size
    orb = np.array(orig_im.convert('RGBA'), dtype=np.uint8)
    r_orb = h * (42.0 / 136.0) if is_super else min(w, h) * (35.0 / 116.0)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.hypot(xx - w * 0.5, yy - h * 0.5)
    orb[..., 3] = np.round(orb[..., 3].astype(np.float32) * np.clip((r_orb + 2.5 - dist) / 3.0, 0.0, 1.0)).astype(np.uint8)
    lay = layer_im.convert('RGBA')
    if lay.size != (w, h):
        lay = lay.resize((w, h), Image.LANCZOS)
    lay = np.array(lay, dtype=np.uint8)
    if dim:
        rgb = lay[..., :3].astype(np.float32)
        gray = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
        lay[..., :3] = np.clip(np.round(rgb * EVO_DIM_KEEP + gray[..., None] * EVO_DIM_GRAY), 0, 255).astype(np.uint8)
    return Image.alpha_composite(Image.fromarray(orb, 'RGBA'), Image.fromarray(lay, 'RGBA'))


def frame_image_for(asset_name: str, cid: str):
    """为一代主战者的战斗边框、遮罩、进化点/超进化点框及法线贴图生成替换画笔；未启用边框包或无关资源返回 None。"""
    if not _classic_frames_zip():
        return None
    fk = frame_key(cid)
    n = asset_name
    if n.endswith('_nm') and n.startswith('UI/LeaderSkinFrame/utx_base_btl_'):
        def mk_nm(tex, w, h):
            from PIL import Image
            return Image.new('RGBA', (w, h), (255, 128, 128, 128))
        return mk_nm
    if re.match(r'^UI/LeaderSkinFrame/utx_base_btl_leader_\d+$', n):
        def mk_leader(tex, w, h):
            from PIL import Image
            im = _read_frame_asset(f'leader/{fk}.png') or _read_frame_asset('leader/default.png')
            return im.resize((w, h), Image.Resampling.LANCZOS) if im else None
        return mk_leader
    if re.match(r'^Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_\d+$', n):
        def mk_mask(tex, w, h):
            from PIL import Image
            im = _read_frame_asset('mask.png')
            return im.resize((w, h), Image.Resampling.LANCZOS) if im else None
        return mk_mask
    m = re.match(r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_\d+_(super_)?(active|disable)$', n)
    if m:
        is_super = bool(m.group(1))
        dim = m.group(2) == 'disable'

        def mk_evo(tex, w, h, orig_fn=None):
            if orig_fn is None:
                return None
            # 附加边框包里有自己画的外圈（如路西法 1530 的黄刀/红十字剑）就用它，没有就拿主战圆环绕一圈
            lay = _read_frame_asset(f'evo/{fk}_{"super_" if is_super else ""}active.png')
            if lay is not None:
                return _overlay_evo_bezel(lay, orig_fn(), is_super, dim)
            im = _read_frame_asset(f'leader/{fk}.png') or _read_frame_asset('leader/default.png')
            if not im:
                return None
            return _wrap_evo_bezel(im, orig_fn(), is_super, dim)
        mk_evo.needs_orig = True
        return mk_evo
    return None


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .pack import (FACE_LAYOUT, adjust_box, deck_char, face_crop, leader_face, skeleton_names_of)  # noqa: E402
from .fx import (WB_EVO_FX, classic_bg, classic_pfx, graft_fx, inject_wb_events, merge_bg_page, texfit_flags,  # noqa: E402
    wb_fx_for)
from .voice import (evo_voice_keys)  # noqa: E402
from .atlas import (VS_TRIM, drop_missing_regions, trim_vs_atlas)  # noqa: E402
from .convert import (FACE_HEAD, FULL_FIGURE, VS_TOP, build_skeleton, is_chibi, norm_adjust,  # noqa: E402
                      placement_head, scale_skeleton)
from .opp_evolve import (settle_opponent_evolve)  # noqa: E402
from .spine42 import (_flatten_single_atlas_page, payload_name, rename_atlas_page, skeleton_payload,  # noqa: E402
                      trim_region_names)
from .uma import (_rgba, static_idle, uma_front, uma_reshow, uma_result_scale)  # noqa: E402
from .uma_cutin import (CUTIN_CENTER, UMA_CUTIN_SCALE, apply_evo_tune, static_cutin)  # noqa: E402
