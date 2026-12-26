"""一代主战者：赛马娘待机骨骼的清理：拟合退化帧、头顶网格、眼睛冻结、脸部图层和刘海。

2026-12-26 从uma.py 拆出来（纯搬家，函数体没改）。跨模块的名字在文件末尾导入，见 __init__.py 的说明。"""
import os
import re

from ._base import (_jcopy)


# ---------------------------------------------------------------- 骨骼待机动作的「拟合退化帧」清理
# 赛马娘的 3D 模型转 Spine（开发辅助/赛马娘3D/spine_export.py）时，每根骨骼每帧要拿受它影响的顶点做一次
# 最小二乘 2D 仿射拟合；骨骼转到画面外（面外旋转）时这些点在投影上接近共线，拟合会解出 shear≈±180°、
# translate 几百像素的退化矩阵。离骨骼原点远的顶点（比如权重 100% 绑在肩骨上、局部坐标还差 500 多单位的
# 接缝顶点）会被放大成几百单位的位移，游戏里就是「主战者头像每隔一两秒闪一下棕色/红色尖刺」
# （2026-12-02 用户录屏确认：入场立绘和对局头像都会闪）。
# 处理：把待机动作里病态时间点上的关键帧删掉，让前后正常关键帧之间线性插值过去；只动待机，表情动作保持原样
# （表情动作的尖刺是同一原因，全局删键会让部件脱节，后续改导出器根治）。
SPINE_SHEAR_MAX = 30.0       # 剪切角超过这个基本就是拟合翻转（度）
SPINE_SCALE_MIN = 0.2
SPINE_SCALE_MAX = 3.5
SPINE_SCALE_RATIO = 5.0      # 两个方向缩放差得太多也是退化
SPINE_SANITIZE_ITER = 6


def _sp_keys(tl):
    """时间轴 → [(时间, 关键帧)]。3.8/4.2 的第一帧都允许不写 time（等于 0）。"""
    return [(0.0 if i == 0 else float(k.get('time', 0.0)), k) for i, k in enumerate(tl or [])]


def _sp_val(kind, k):
    if kind == 'rotate':
        return k.get('angle', k.get('value', 0.0))
    return (k.get('x', 0.0), k.get('y', 0.0))


def _sp_sample(tl, t, kind):
    ks = _sp_keys(tl)
    if not ks:
        return None
    if t <= ks[0][0]:
        return _sp_val(kind, ks[0][1])
    for (t0, k0), (t1, k1) in zip(ks, ks[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / max(1e-9, t1 - t0)
            a, b = _sp_val(kind, k0), _sp_val(kind, k1)
            if kind == 'rotate':
                return a + (b - a) * f
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
    return _sp_val(kind, ks[-1][1])


def _sp_bad_at(tracks, t):
    sh = _sp_sample(tracks.get('shear'), t, 'shear')
    if sh and abs(sh[1]) > SPINE_SHEAR_MAX:
        return True
    sc = _sp_sample(tracks.get('scale'), t, 'scale')
    if sc:
        lo, hi = min(sc), max(sc)
        if lo < SPINE_SCALE_MIN or hi > SPINE_SCALE_MAX or (lo > 1e-9 and hi / lo > SPINE_SCALE_RATIO):
            return True
    return False


def _sp_unwrap_rotate(tl):
    """旋转时间轴按最短路径展开，避免删了关键帧之后插值绕一大圈。"""
    ks = _sp_keys(tl)
    if len(ks) < 2:
        return
    prev = _sp_val('rotate', ks[0][1])
    for _t, k in ks[1:]:
        cur = _sp_val('rotate', k)
        while cur - prev > 180.0:
            cur -= 360.0
        while cur - prev < -180.0:
            cur += 360.0
        prev = cur
        if 'angle' in k:
            k['angle'] = round(cur, 3)
        else:
            k['value'] = round(cur, 3)


def sanitize_spine_anims(skel, names=('idle',)):
    """清掉指定动作里「2D 仿射拟合退化」的病态关键帧（原地修改），返回删掉的关键帧数。"""
    dropped = 0
    anims = skel.get('animations') or {}
    for an in names:
        a = anims.get(an)
        if not a:
            continue
        for bn, tr in (a.get('bones') or {}).items():
            # 只清理原导出的骨骼（b0、b1…）。数据包后加的细分骨骼（2026-12-04 黄金船手臂修正）每根只管几个顶点，
            # 手指透视缩短时缩放本来就会小于 0.2、切变也大，按这个标准删关键帧反而把形状弄坏
            if not re.fullmatch(r'b\d+', bn):
                continue
            for _ in range(SPINE_SANITIZE_ITER):
                times = sorted({round(t, 4) for kind in ('rotate', 'translate', 'scale', 'shear')
                                for t, _k in _sp_keys(tr.get(kind))})
                bad = {t for t in times if _sp_bad_at(tr, t)}
                if not bad:
                    break
                for kind in ('rotate', 'translate', 'scale', 'shear'):
                    tl = tr.get(kind)
                    if not tl:
                        continue
                    keep, first = [], True
                    for i, k in enumerate(tl):
                        if first:                       # 首帧不能删（等于 0 时刻的绑定姿态）
                            first = False
                            keep.append(k)
                        elif round(_sp_keys(tl)[i][0], 4) not in bad:
                            keep.append(k)
                        else:
                            dropped += 1
                    if len(keep) != len(tl):
                        tr[kind] = keep
            _sp_unwrap_rotate(tr.get('rotate'))
    return dropped


def _mat_mul(m, n):
    """2x3 仿射矩阵相乘（Spine 的 a b c d x y 顺序）。"""
    a, b, c, d, x, y = m
    A, B, C, D, X, Y = n
    return (a * A + b * C, a * B + b * D,
            c * A + d * C, c * B + d * D,
            a * X + b * Y + x, c * X + d * Y + y)


SPINE_HEAD_CAP = 0.227      # 头/脸皮肤网格顶端这一截（占头部包围盒高度）在 3D 里被头发挡住


def trim_head_cap(skel, parts=('up30', 'up30_o'), frac=SPINE_HEAD_CAP):
    """把头部皮肤网格最上面一截三角形削掉（原地修改 4.2 骨骼 JSON），返回删掉的三角形数。

    赛马娘 3D 模型的头顶皮肤在 3D 里被头发按深度挡住；导成 2D 分层后头发是按整块绘制顺序盖的，
    发丝之间的缝里会露出一块块头顶皮肤（2026-12-02 额头上出现两块粉色）。
    这块皮肤下面本来就垫着深色头发，削掉不会留洞。切线按头部网格自身包围盒的比例算，class/vs 两种缩放都适用。"""
    bones = skel.get('bones') or []
    bidx = {b.get('name'): i for i, b in enumerate(bones)}
    cache = {}

    def wmat(name):
        if name in cache:
            return cache[name]
        b = bones[bidx[name]]
        m = _bone_mat(b)
        par = b.get('parent')
        if par in bidx:
            m = _mat_mul(wmat(par), m)
        cache[name] = m
        return m

    dropped = 0
    for sk in skel.get('skins') or []:
        atts = sk.get('attachments') or {}
        for slot in parts:
            for _an, att in (atts.get(slot) or {}).items():
                v, tris = att.get('vertices'), att.get('triangles')
                uvs = att.get('uvs') or []
                if not v or not tris:
                    continue
                pos, i = [], 0
                while i < len(v):
                    c = int(v[i])
                    wx = wy = 0.0
                    for k in range(c):
                        bi = int(v[i + 1 + 4 * k])
                        m = wmat(bones[bi].get('name')) if 0 <= bi < len(bones) else (1, 0, 0, 1, 0, 0)
                        lx, ly, w = v[i + 2 + 4 * k], v[i + 3 + 4 * k], v[i + 4 + 4 * k]
                        wx += w * (m[0] * lx + m[1] * ly + m[4])
                        wy += w * (m[2] * lx + m[3] * ly + m[5])
                    pos.append((wx, wy))
                    i += 1 + 4 * c
                ys = [q[1] for q in pos]
                cut = max(ys) - frac * (max(ys) - min(ys))
                keep = [t for t in range(len(tris) // 3)
                        if min(pos[tris[3 * t]][1], pos[tris[3 * t + 1]][1], pos[tris[3 * t + 2]][1]) <= cut]
                if len(keep) == len(tris) // 3:
                    continue
                used = sorted({q for t in keep for q in (tris[3 * t], tris[3 * t + 1], tris[3 * t + 2])})
                remap = {o: n for n, o in enumerate(used)}
                parsed, i = [], 0
                while i < len(v):
                    c = int(v[i])
                    parsed.append(list(v[i:i + 1 + 4 * c]))
                    i += 1 + 4 * c
                att['vertices'] = [x for o in used for x in parsed[o]]
                if len(uvs) == 2 * len(pos):
                    att['uvs'] = [uvs[2 * o + j] for o in used for j in (0, 1)]
                att['triangles'] = [remap[tris[3 * t + k]] for t in keep for k in range(3)]
                dropped += len(tris) // 3 - len(keep)
    return dropped


def _compact_mesh_att(att, keep_tris):
    """按保留的三角形元组列表 [(i0,i1,i2), …] 重建紧凑顶点/UV/索引，同时移除失效 edges。"""
    v = att.get('vertices') or []
    uvs = att.get('uvs') or []
    if not v or not keep_tris:
        return 0
    orig_nt = len(att.get('triangles') or []) // 3
    if len(keep_tris) == orig_nt and len(keep_tris) > 0:
        flat = [k for tri in keep_tris for k in tri]
        if flat == att.get('triangles'):
            return 0
    parsed, i = [], 0
    while i < len(v):
        c = int(v[i])
        parsed.append(list(v[i:i + 1 + 4 * c]))
        i += 1 + 4 * c
    used = sorted({q for tri in keep_tris for q in tri})
    remap = {o: n for n, o in enumerate(used)}
    att['vertices'] = [x for o in used for x in parsed[o]]
    if len(uvs) == 2 * len(parsed):
        att['uvs'] = [uvs[2 * o + j] for o in used for j in (0, 1)]
    att['triangles'] = [remap[q] for tri in keep_tris for q in tri]
    att.pop('edges', None)
    att.pop('hull', None)
    return orig_nt - len(keep_tris)


def _split_mesh_components(tris):
    """把三角形列表按共享顶点索引拆成连通分量。"""
    par = {}

    def find(x):
        while par.get(x, x) != x:
            par[x] = par.get(par[x], par[x])
            x = par[x]
        return x

    for i0, i1, i2 in tris:
        r0, r1, r2 = find(i0), find(i1), find(i2)
        if r1 != r0:
            par[r1] = r0
        if r2 != r0:
            par[r2] = r0
    comps = {}
    for tri in tris:
        comps.setdefault(find(tri[0]), []).append(tri)
    return list(comps.values())


def _eval_idle_world_pos(sk, atts, anim='idle', t=None):
    """按 setup + 动作 anim 的骨骼姿态计算每个启用槽的顶点世界坐标 (wx, wy)。
    t 为 None 时取每条时间轴的首个关键帧（原来的 idle 首帧行为）；否则取 time ≤ t 的最后一个关键帧（不插值，够判断正反面）。"""
    import math
    bones = [dict(b) for b in (sk.get('bones') or [])]
    bidx = {b.get('name'): i for i, b in enumerate(bones)}
    ab = ((sk.get('animations') or {}).get(anim) or {}).get('bones') or {}

    def key(tl):
        if t is None:
            return tl[0]
        k = tl[0]
        for x in tl:
            if x.get('time', 0.0) <= t + 1e-6:
                k = x
            else:
                break
        return k
    for bn, tl in ab.items():
        if bn not in bidx:
            continue
        b = bones[bidx[bn]]
        if tl.get('rotate'):
            k = key(tl['rotate'])
            b['rotation'] = b.get('rotation', 0.0) + k.get('angle', k.get('value', 0.0))
        if tl.get('translate'):
            k = key(tl['translate'])
            b['x'] = b.get('x', 0.0) + k.get('x', 0.0)
            b['y'] = b.get('y', 0.0) + k.get('y', 0.0)
        if tl.get('scale'):
            k = key(tl['scale'])
            b['scaleX'] = b.get('scaleX', 1.0) * k.get('x', 1.0)
            b['scaleY'] = b.get('scaleY', 1.0) * k.get('y', 1.0)
        if t is not None and tl.get('shear'):
            k = key(tl['shear'])
            b['shearX'] = b.get('shearX', 0.0) + k.get('x', 0.0)
            b['shearY'] = b.get('shearY', 0.0) + k.get('y', 0.0)

    def bmat(b):
        rot = math.radians(b.get('rotation', 0.0))
        sx, sy = b.get('scaleX', 1.0), b.get('scaleY', 1.0)
        shx, shy = math.radians(b.get('shearX', 0.0)), math.radians(b.get('shearY', 0.0))
        return (math.cos(rot + shx) * sx, -math.sin(rot + shy) * sy,
                math.sin(rot + shx) * sx, math.cos(rot + shy) * sy,
                b.get('x', 0.0), b.get('y', 0.0))

    wc = {}

    def wmat(name):
        if name not in wc:
            b = bones[bidx[name]]
            m = bmat(b)
            par = b.get('parent')
            if par in bidx:
                m = _mat_mul(wmat(par), m)
            wc[name] = m
        return wc[name]

    slot_pos, ymax_all = {}, 800.0
    for s in (sk.get('slots') or []):
        sn = s.get('name')
        an = s.get('attachment') or ''
        att = (atts.get(sn) or {}).get(an)
        if not att or not att.get('vertices') or not att.get('triangles'):
            continue
        v, pos, i = att['vertices'], [], 0
        while i < len(v):
            c = int(v[i])
            wx = wy = 0.0
            for k in range(c):
                bi = int(v[i + 1 + 4 * k])
                m = wmat(bones[bi].get('name')) if 0 <= bi < len(bones) else (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                lx, ly, w = v[i + 2 + 4 * k], v[i + 3 + 4 * k], v[i + 4 + 4 * k]
                wx += w * (m[0] * lx + m[1] * ly + m[4])
                wy += w * (m[2] * lx + m[3] * ly + m[5])
            pos.append((wx, wy))
            i += 1 + 4 * c
        if pos:
            slot_pos[sn] = pos
            ymax_all = max(ymax_all, max(q[1] for q in pos))
    return slot_pos, ymax_all


# 「内衬后置」（把纯脸插槽之后、看起来盖在眼颊上的小块挪到脸后面）关掉：2026-12-04 无声铃鹿等用表情时眼睛没了、
# 待机刘海缺一块——被挪到脸后面的正是眼睛附近的部件。曼城茶座（用户确认效果正常）从来不走这一步，
# 所有赛马娘统一照曼城茶座的做法：只做背面剔除 + 前刘海挪到脸前。
UMA_BACK_LINING = True
# 大块刘海挪到脸前时，原来会把其中「看着像穿帮内衬」的一部分三角形留在脸后面 → 被脸挡住，待机时刘海缺一块
# （2026-12-04 待机状态下的刘海也没了一部分）。关掉：整块刘海一起挪到脸前。
# 2026-12-04 撤回：下面三项（整块挪刘海、表情里固定眼部骨骼、脸插槽多留三角形）离线对照 3D 原版后发现让无声铃鹿变差
# （思考表情原版是闭眼，固定眼部后变成睁眼斜视；打招呼/称赞眼睛被压低），把原来正常的表情改坏了。
# 恢复成原来的处理，只留真正的 bug 修复。开关留着，环境变量可以临时打开做离线对比。
UMA_BANG_SPLIT = os.environ.get('UMA_BANG_SPLIT', '1') == '1'
UMA_FREEZE_EYES = os.environ.get('UMA_FREEZE_EYES', '0') == '1'
UMA_FACE_EVER_FRONT = os.environ.get('UMA_FACE_EVER_FRONT', '1') == '1'
# 刘海和后脑勺连成一大块时逐个三角形挑出刘海挪到脸前（2026-12-04 特别周额头一条皮肤色带子）
UMA_BANG_TRI = False     # 试过，特别周的刘海部件剔除后已碎成小块、颜色也对不上，没效果，先关掉


def _tl_at(tl, t, fields, angle=False):
    """3.8/4.2 JSON 时间轴在 t 的值（线性插值；只有一个关键帧或越界时取端点）。"""
    if not tl:
        return None
    ks = [(k.get('time', 0.0), k) for k in tl]
    if t <= ks[0][0]:
        k = ks[0][1]
        return [k.get(f, 0.0 if f in ('angle', 'value', 'x', 'y') else 1.0) for f in fields]
    for (t0, k0), (t1, k1) in zip(ks, ks[1:]):
        if t0 <= t <= t1:
            u = 0.0 if t1 <= t0 or k0.get('curve') == 'stepped' else (t - t0) / (t1 - t0)
            return [k0.get(f, 0.0) + (k1.get(f, 0.0) - k0.get(f, 0.0)) * u for f in fields]
    k = ks[-1][1]
    return [k.get(f, 0.0) for f in fields]


def _flat_bone_mat(b, a, t):
    """扁平骨骼（都挂在根上）在动作 a 的 t 时刻的 2×3 变换（setup 叠加时间轴）。"""
    import math
    tl = (a.get('bones') or {}).get(b['name']) or {}
    rot = b.get('rotation', 0.0)
    if tl.get('rotate'):
        k = tl['rotate'][0]
        rot += _tl_at(tl['rotate'], t, ['angle' if 'angle' in k else 'value'])[0]
    x, y = b.get('x', 0.0), b.get('y', 0.0)
    if tl.get('translate'):
        dx, dy = _tl_at(tl['translate'], t, ['x', 'y'])
        x, y = x + dx, y + dy
    sx, sy = b.get('scaleX', 1.0), b.get('scaleY', 1.0)
    if tl.get('scale'):
        ks = tl['scale']
        mx, my = _tl_at([dict(k, x=k.get('x', 1.0), y=k.get('y', 1.0)) for k in ks], t, ['x', 'y'])
        sx, sy = sx * mx, sy * my
    shx, shy = b.get('shearX', 0.0), b.get('shearY', 0.0)
    if tl.get('shear'):
        dx, dy = _tl_at(tl['shear'], t, ['x', 'y'])
        shx, shy = shx + dx, shy + dy
    r1, r2 = math.radians(rot + shx), math.radians(rot + shy)
    return (math.cos(r1) * sx, -math.sin(r2) * sy, math.sin(r1) * sx, math.cos(r2) * sy, x, y)


def _mat_inv(m):
    a, b, c, d, x, y = m
    det = a * d - b * c
    if abs(det) < 1e-12:
        return None
    ia, ib, ic, id_ = d / det, -b / det, -c / det, a / det
    return (ia, ib, ic, id_, -(ia * x + ib * y), -(ic * x + id_ * y))


def freeze_uma_eyes(sk, fps=15.0):
    """赛马娘 3D 模型闭眼靠表情变形（眼皮盖下来 + 眼线贴图），骨骼动画表达不了：表情里眼睛被盖住、眼线又画不出来，
    脸上就只剩一块皮肤（2026-12-04：无声铃鹿等用表情时眼睛没了；曼城茶座的表情本来就不闭眼，所以正常）。
    做法：找出只带动眼睛那一带的骨骼（脸插槽里主要影响脸框 45%～80% 高度的骨骼 + 整个落在这一带的小插槽的骨骼，
    不含头骨），在除待机以外的动作里改成「头骨当前变换 × 待机首帧时它相对头骨的变换」——眼睛跟着头动，保持睁眼。
    骨骼都直接挂在根上（每根每帧单独拟合），所以要按头骨换算，不能直接抄待机的数值。返回改了几根骨骼。"""
    import math
    skins = sk.get('skins') or []
    default = next((x for x in skins if x.get('name') == 'default'), None) if isinstance(skins, list) else None
    anims = sk.get('animations') or {}
    if not default or 'idle' not in anims:
        return 0
    atts = default.get('attachments') or {}
    bones = sk.get('bones') or []
    if any(b.get('parent') not in (None, bones[0].get('name')) for b in bones[1:]):
        return 0                                    # 不是扁平骨骼（不是这套导出的数据），不动

    def verts(att):
        v, i, out = att.get('vertices') or [], 0, []
        while i < len(v):
            c = int(v[i])
            out.append([(int(v[i + 1 + 4 * k]), v[i + 4 + 4 * k]) for k in range(c)])
            i += 1 + 4 * c
        return out
    slots = [x for x in sk.get('slots') or [] if x.get('attachment') and not x['name'].endswith('_o')
             and (atts.get(x['name']) or {}).get(x['attachment'])]
    if not slots:
        return 0

    def att_of(x):
        return atts[x['name']][x['attachment']]
    face = max(slots, key=lambda x: (min(att_of(x).get('uvs', [1])[0::2] or [1]) < 0.15) * len(att_of(x).get('triangles') or []))
    fatt = att_of(face)
    if len(fatt.get('triangles') or []) < 900 * 3:
        return 0
    wp = _eval_idle_world_pos(sk, atts)[0]
    fpos = wp.get(face['name'])
    fv = verts(fatt)
    if not fpos or len(fpos) != len(fv):
        return 0
    tot, inband = {}, {}
    for vw in fv:
        for b, x in vw:
            tot[b] = tot.get(b, 0.0) + x
    head = max(tot, key=tot.get)
    ys = [p[1] for p in fpos]
    xs = [p[0] for p in fpos]
    y0, y1 = min(ys) + 0.45 * (max(ys) - min(ys)), min(ys) + 0.80 * (max(ys) - min(ys))
    for vw, p in zip(fv, fpos):
        if y0 <= p[1] <= y1:
            for b, x in vw:
                inband[b] = inband.get(b, 0.0) + x
    chosen = {b for b, x in inband.items() if b != head and x > 0.8 * tot[b] and tot[b] > 0.5}
    for x in slots:
        if x is face or len(att_of(x).get('triangles') or []) > 1800:
            continue
        ps = wp.get(x['name'])
        if not ps:
            continue
        inside = sum(1 for p in ps if y0 - 5 <= p[1] <= y1 + 5 and min(xs) <= p[0] <= max(xs)) / len(ps)
        if inside > 0.95:
            for vw in verts(att_of(x)):
                for b, _w in vw:
                    if b != head:
                        chosen.add(b)
    if not chosen:
        return 0
    hb = bones[head]
    idle = anims['idle']
    mh0_inv = _mat_inv(_flat_bone_mat(hb, idle, 0.0))
    if mh0_inv is None:
        return 0
    rel = {b: _mat_mul(mh0_inv, _flat_bone_mat(bones[b], idle, 0.0)) for b in chosen}
    for an, a in anims.items():
        if an == 'idle':
            continue
        dur = max([k.get('time', 0.0) for tl in (a.get('bones') or {}).values() for kk in tl.values() for k in kk] or [0.0])
        n = max(1, int(round(dur * fps)))
        times = [round(dur * j / n, 4) for j in range(n + 1)]
        mh = [_flat_bone_mat(hb, a, t) for t in times]
        abones = a.setdefault('bones', {})
        for b in chosen:
            bd = bones[b]
            rk, tk, sk_, shk = [], [], [], []
            prev = None
            for t, m in zip(times, mh):
                aa, bb, cc, dd, x, y = _mat_mul(m, rel[b])
                sx, sy = math.hypot(aa, cc), math.hypot(bb, dd)
                r = math.degrees(math.atan2(cc, aa))
                shy = (math.degrees(math.atan2(-bb, dd)) - r + 180.0) % 360.0 - 180.0
                ang = r - bd.get('rotation', 0.0)
                if prev is not None:
                    ang = prev + ((ang - prev + 180.0) % 360.0 - 180.0)
                prev = ang
                rk.append({'time': t, 'angle': round(ang, 3)})
                tk.append({'time': t, 'x': round(x - bd.get('x', 0.0), 3), 'y': round(y - bd.get('y', 0.0), 3)})
                sk_.append({'time': t, 'x': round(sx / (bd.get('scaleX', 1.0) or 1.0), 5), 'y': round(sy / (bd.get('scaleY', 1.0) or 1.0), 5)})
                shk.append({'time': t, 'x': round(-bd.get('shearX', 0.0), 3), 'y': round(shy - bd.get('shearY', 0.0), 3)})
            abones[bd['name']] = {'rotate': rk, 'translate': tk, 'scale': sk_, 'shear': shk}
    return len(chosen)


def _eval_slot_world_pos(sk, att, anim, t):
    """快速计算单插槽网格在动作 anim 的 t 时刻各顶点世界坐标（只求该插槽涉及骨骼）。"""
    bones = sk['bones']
    v = att['vertices']
    mats = {}
    i = 0
    out = []
    while i < len(v):
        c = int(v[i])
        wx = wy = 0.0
        for m in range(c):
            bi = int(v[i + 1 + 4 * m])
            mat = mats.get(bi)
            if mat is None:
                mat = mats[bi] = _flat_bone_mat(bones[bi], anim, t)
            lx, ly, w = v[i + 2 + 4 * m], v[i + 3 + 4 * m], v[i + 4 + 4 * m]
            a_, b_, cc_, dd_, tx, ty = mat
            wx += (a_ * lx + b_ * ly + tx) * w
            wy += (cc_ * lx + dd_ * ly + ty) * w
        out.append((wx, wy))
        i += 1 + 4 * c
    return out


def _collect_uma_emote_motion(sk, slots, atts, pos0, face_idx, fsn, fy0):
    """从原始 drawOrder 提取真正大幅挥动手腕/前臂的手臂抬层关键帧（不再恢复背面三角，避免躯干/裙摆撕裂）。"""
    import numpy as np
    if face_idx is None:
        return {}, set(), {}
    emote_move = {}
    centroids0 = {sn: np.mean(pos0[sn], axis=0) for sn in pos0 if pos0[sn]}
    att_of = {}
    for s in slots:
        sn = s.get('name') or ''
        an_s = s.get('attachment') or ''
        if not an_s or sn.endswith('_o'):
            continue
        att = (atts.get(sn) or {}).get(an_s)
        ps0 = pos0.get(sn)
        if not att or not ps0 or not att.get('triangles'):
            continue
        att_of[sn] = att

    for an_, a_ in (sk.get('animations') or {}).items():
        if an_ in ('idle', 'extra_2'):
            continue
        dos = a_.get('drawOrder') or a_.get('draworder') or []
        if not dos:
            continue
        dur = max([k.get('time', 0.0) for tl in (a_.get('bones') or {}).values() for kk in tl.values() for k in kk] or [0.0])
        for j in range(5):
            ps_all = _eval_idle_world_pos(sk, atts, an_, dur * j / 4)[0]
            for sn, pst in ps_all.items():
                if sn not in att_of:
                    continue
                mv = float(np.linalg.norm(np.mean(pst, axis=0) - centroids0[sn]))
                if mv > emote_move.get((an_, sn), 0.0):
                    emote_move[(an_, sn)] = mv

    setup = [s.get('name') or '' for s in slots]
    setup_idx = {s: i for i, s in enumerate(setup)}
    uma_front_by_anim = {}
    for an_, a_ in (sk.get('animations') or {}).items():
        if an_ in ('idle', 'extra_2'):
            continue
        dos = a_.get('drawOrder') or a_.get('draworder') or []
        if not dos:
            continue
        uf_keys = []
        for kf in dos:
            offs = kf.get('offsets') or []
            if not offs:
                uf_keys.append({'time': kf.get('time', 0.0), 'slots': []})
                continue
            ord_ = _draw_decode(setup, offs)
            fi_k = ord_.index(fsn) if fsn in ord_ else face_idx
            front = []
            for oi, sn in enumerate(ord_):
                if sn.endswith('_o') or sn not in pos0 or sn not in att_of:
                    continue
                ps0 = pos0[sn]
                my = sum(p[1] for p in ps0) / len(ps0)
                if my >= fy0 - 50.0 or emote_move.get((an_, sn), 0.0) < 28.0:
                    continue
                nt_s = len(att_of[sn]['triangles']) // 3
                if nt_s <= 90 and oi > fi_k:
                    if f'{sn}_o' in setup_idx:
                        front.append(f'{sn}_o')
                    front.append(sn)
            uf_keys.append({'time': kf.get('time', 0.0), 'slots': front})
        if any(k['slots'] for k in uf_keys):
            uma_front_by_anim[an_] = uf_keys
    return {}, set(), uma_front_by_anim


def _sort_uma_face_layers(fatt, fpos, page_np, fy0, fh, keep_set=None):
    """按脸部图层重排闭合态三角形（口腔 -> 眼白 -> 眼球 -> 脸皮/眼皮 -> 暗色睫毛），返回重排后的三角形列表。"""
    import numpy as np
    ph, pw = page_np.shape[:2]
    ftris = fatt.get('triangles') or []
    fuvs = fatt.get('uvs') or []
    if not ftris or not fuvs or not fpos:
        return None
    ft_list = [(ftris[3 * k], ftris[3 * k + 1], ftris[3 * k + 2]) for k in range(len(ftris) // 3)]
    f_comps = _split_mesh_components(ft_list)
    if not f_comps:
        return None
    c0 = max(f_comps, key=len)
    u0m = min(fuvs[2 * v] for t in c0 for v in t)
    u0M = max(fuvs[2 * v] for t in c0 for v in t)
    v0m = min(fuvs[2 * v + 1] for t in c0 for v in t)
    v0M = max(fuvs[2 * v + 1] for t in c0 for v in t)
    eye_tris_set = set()
    eye_centers = []
    for c in f_comps:
        if 16 <= len(c) <= 36:
            us = [fuvs[2 * v] for t in c for v in t]
            vs = [fuvs[2 * v + 1] for t in c for v in t]
            if max(us) < u0m or min(us) > u0M or max(vs) < v0m or min(vs) > v0M:
                xs = [fpos[v][0] for t in c for v in t]
                ys = [fpos[v][1] for t in c for v in t]
                rad = max(float(np.hypot(np.array(xs) - np.mean(xs), np.array(ys) - np.mean(ys)).max()), 10.0)
                eye_centers.append((float(np.mean(xs)), float(np.mean(ys)), rad * 2.2))
                eye_tris_set.update(c)
    if not eye_centers:
        return None

    sample_w = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1 / 3, 1 / 3, 1 / 3), (0.5, 0.5, 0), (0, 0.5, 0.5), (0.5, 0, 0.5))
    layered = []
    for k, (i0, i1, i2) in enumerate(ft_list):
        if keep_set is not None and k not in keep_set:
            continue
        cx = (fpos[i0][0] + fpos[i1][0] + fpos[i2][0]) / 3.0
        cy = (fpos[i0][1] + fpos[i1][1] + fpos[i2][1]) / 3.0
        u = (fuvs[2 * i0] + fuvs[2 * i1] + fuvs[2 * i2]) / 3.0
        v = (fuvs[2 * i0 + 1] + fuvs[2 * i1 + 1] + fuvs[2 * i2 + 1]) / 3.0
        r, g, b, _ = [int(x) for x in page_np[min(ph - 1, max(0, int(v * ph))), min(pw - 1, max(0, int(u * pw)))]]
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        in_eye = any(((cx - ex) ** 2 + (cy - ey) ** 2) ** 0.5 <= rad for ex, ey, rad in eye_centers)
        min_lum = 255.0
        if in_eye and (i0, i1, i2) not in eye_tris_set:
            for a, b_, c_ in sample_w:
                uu = a * fuvs[2 * i0] + b_ * fuvs[2 * i1] + c_ * fuvs[2 * i2]
                vv = a * fuvs[2 * i0 + 1] + b_ * fuvs[2 * i1 + 1] + c_ * fuvs[2 * i2 + 1]
                rr, gg, bb, aa = [int(x) for x in page_np[min(ph - 1, max(0, int(vv * ph))), min(pw - 1, max(0, int(uu * pw)))]]
                if aa > 80:
                    ml = 0.299 * rr + 0.587 * gg + 0.114 * bb
                    if ml < min_lum:
                        min_lum = ml
        if (i0, i1, i2) in eye_tris_set:
            lay = 0
        elif cy < fy0 + 0.44 * fh and ((r > 150 and r - g > 30) or lum < 145):
            lay = -2
        elif in_eye and min(r, g, b) > 202 and (r - b) <= 11 and (r - g) <= 10:
            lay = -1
        elif in_eye and min_lum < 142:
            lay = 2
        else:
            lay = 1
        layered.append((lay, k, i0, i1, i2))
    layered.sort(key=lambda x: (x[0], x[1]))
    sorted_tups = [(i0, i1, i2) for _, _, i0, i1, i2 in layered]
    fatt['triangles'] = [v for t_ in sorted_tups for v in t_]
    return sorted_tups


def _build_uma_2state_face(sk, atts, slots, slot_pos, face_idx, page_np, fy0, fy1):
    """构建睁眼/闭眼双态脸部附件：睁眼帧保持原顺序不遮瞳孔，仅在闭眼帧切至含折叠眼皮与前景睫毛的 closed 附件。"""
    import numpy as np
    fsn = slots[face_idx].get('name') or ''
    fan = slots[face_idx].get('attachment') or ''
    fatt_src = (atts.get(fsn) or {}).get(fan)
    fpos = slot_pos.get(fsn)
    if not fatt_src or not fpos or not fatt_src.get('triangles') or not fatt_src.get('uvs'):
        return None, None, None, {}
    fatt_raw = _jcopy(fatt_src)
    ft = fatt_raw['triangles']
    fuvs = fatt_raw['uvs']
    ft_list = [(ft[3 * k], ft[3 * k + 1], ft[3 * k + 2]) for k in range(len(ft) // 3)]
    f_comps = _split_mesh_components(ft_list)
    if not f_comps:
        return fsn, fan, None, {}
    c0 = max(f_comps, key=len)
    u0m = min(fuvs[2 * v] for t in c0 for v in t)
    u0M = max(fuvs[2 * v] for t in c0 for v in t)
    v0m = min(fuvs[2 * v + 1] for t in c0 for v in t)
    v0M = max(fuvs[2 * v + 1] for t in c0 for v in t)
    fh = max(1e-3, fy1 - fy0)
    fxm = 0.5 * (min(p[0] for p in fpos) + max(p[0] for p in fpos))
    eye_tris_set, eye_centers, eye_cands = set(), [], []
    for c in f_comps:
        if 16 <= len(c) <= 36:
            us = [fuvs[2 * v] for t in c for v in t]
            vs = [fuvs[2 * v + 1] for t in c for v in t]
            if max(us) < u0m or min(us) > u0M or max(vs) < v0m or min(vs) > v0M:
                vs_u = sorted({v for t in c for v in t})
                xs = [fpos[v][0] for v in vs_u]
                ys = [fpos[v][1] for v in vs_u]
                mx, my = float(np.mean(xs)), float(np.mean(ys))
                rad = max(float(np.hypot(np.array(xs) - mx, np.array(ys) - my).max()), 8.0)
                eye_centers.append((mx, my, rad * 2.2))
                eye_tris_set.update(c)
                if len(c) == 24 and fy0 + 0.35 * fh <= my <= fy0 + 0.85 * fh:
                    eye_cands.append((mx, vs_u, rad))
    if not eye_centers:
        return fsn, fan, None, {}

    eyes_lr = []
    for side_c in ([c for c in eye_cands if c[0] < fxm], [c for c in eye_cands if c[0] >= fxm]):
        if side_c:
            best = max(side_c, key=lambda x: x[2])
            eyes_lr.append((best[1], best[2]))
    c0_verts = sorted({v for t in c0 for v in t})
    lid_verts = []
    if len(eyes_lr) == 2:
        for vs_u, rad in eyes_lr:
            ex0 = float(np.mean([fpos[v][0] for v in vs_u]))
            ey0 = float(np.mean([fpos[v][1] for v in vs_u]))
            lv = [v for v in c0_verts if abs(fpos[v][0] - ex0) <= rad * 1.1 and 0.1 * rad <= (fpos[v][1] - ey0) <= 1.5 * rad]
            rel0 = float(np.mean([fpos[v][1] - ey0 for v in lv])) / rad if lv else 0.0
            lid_verts.append((lv, rel0, rad))

    w0_list = [
        (fpos[i1][0] - fpos[i0][0]) * (fpos[i2][1] - fpos[i0][1]) - (fpos[i1][1] - fpos[i0][1]) * (fpos[i2][0] - fpos[i0][0])
        for i0, i1, i2 in ft_list
    ]
    eye_fold_idx = [
        k for k, (i0, i1, i2) in enumerate(ft_list)
        if (i0, i1, i2) not in eye_tris_set and w0_list[k] >= 0
        and any(((fpos[i0][0] + fpos[i1][0] + fpos[i2][0]) / 3.0 - ex) ** 2
                + ((fpos[i0][1] + fpos[i1][1] + fpos[i2][1]) / 3.0 - ey) ** 2 <= r * r
                for ex, ey, r in eye_centers)
    ]
    if not eye_fold_idx and len(eyes_lr) < 2:
        return fsn, fan, None, {}

    f_ever = set()
    closed_timelines = {}
    has_any_closed = False
    for an_, a_ in (sk.get('animations') or {}).items():
        if an_ == 'extra_2':
            continue
        dur = _anim_end(a_)
        n_samp = max(2, int(round(dur * 15)) + 1)
        keys = []
        last_st = None
        for j in range(n_samp):
            t_ = round(dur * j / max(1, n_samp - 1), 4)
            ps_ = _eval_slot_world_pos(sk, fatt_raw, a_, t_)
            if len(eyes_lr) == 2 and all(lv for lv, _, _ in lid_verts):
                exL = float(np.mean([ps_[v][0] for v in eyes_lr[0][0]]))
                eyL = float(np.mean([ps_[v][1] for v in eyes_lr[0][0]]))
                exR = float(np.mean([ps_[v][0] for v in eyes_lr[1][0]]))
                eyR = float(np.mean([ps_[v][1] for v in eyes_lr[1][0]]))
                dx, dy = exR - exL, eyR - eyL
                ln = max(1e-6, float(np.hypot(dx, dy)))
                ux, uy = -dy / ln, dx / ln
                if uy < 0:
                    ux, uy = -ux, -uy
                max_drop = -1.0
                for (vs_u, _r), (lv, rel0, rad) in zip(eyes_lr, lid_verts):
                    ex_t = float(np.mean([ps_[v][0] for v in vs_u]))
                    ey_t = float(np.mean([ps_[v][1] for v in vs_u]))
                    rel_t = float(np.mean([(ps_[v][0] - ex_t) * ux + (ps_[v][1] - ey_t) * uy for v in lv])) / rad
                    if rel0 - rel_t > max_drop:
                        max_drop = rel0 - rel_t
                is_closed = max_drop >= 0.38
            else:
                cf = sum(
                    1 for k in eye_fold_idx
                    if (ps_[ft_list[k][1]][0] - ps_[ft_list[k][0]][0]) * (ps_[ft_list[k][2]][1] - ps_[ft_list[k][0]][1])
                    - (ps_[ft_list[k][1]][1] - ps_[ft_list[k][0]][1]) * (ps_[ft_list[k][2]][0] - ps_[ft_list[k][0]][0]) < -1.0
                )
                is_closed = cf >= 3
            if is_closed:
                for k, (i0, i1, i2) in enumerate(ft_list):
                    if (ps_[i1][0] - ps_[i0][0]) * (ps_[i2][1] - ps_[i0][1]) - (ps_[i1][1] - ps_[i0][1]) * (ps_[i2][0] - ps_[i0][0]) < -0.5:
                        f_ever.add(k)
            st_ = 'closed' if is_closed else 'open'
            if st_ != last_st:
                keys.append({'time': t_, 'name': f'{fan}_closed' if st_ == 'closed' else fan})
                last_st = st_
        if any(k['name'] != fan for k in keys):
            has_any_closed = True
            closed_timelines[an_] = keys
        else:
            closed_timelines[an_] = [{'time': 0, 'name': fan}]
    if not has_any_closed:
        return fsn, fan, None, {}

    keep_set = {k for k in range(len(ft_list)) if w0_list[k] < 0 or k in f_ever}
    fatt_closed = _jcopy(fatt_raw)
    sorted_tups = _sort_uma_face_layers(fatt_closed, fpos, page_np, fy0, fy1 - fy0, keep_set=keep_set)
    if not sorted_tups:
        return fsn, fan, None, {}
    _compact_mesh_att(fatt_closed, sorted_tups)
    return fsn, fan, fatt_closed, closed_timelines


def _lift_uma_forehead_bangs(sk, atts, page_np, ref_match_dist, existing_names, fsn, fx0, fx1, fy0, fh):
    """把仍留在脸后方、但位于额头发际线区域（眼上且匹配参考图）的刘海三角形单拆并提到脸前。"""
    ph, pw = page_np.shape[:2]
    cur_slots = sk.get('slots') or []
    cur_fidx = next((i for i, s in enumerate(cur_slots) if s.get('name') == fsn), None)
    if cur_fidx is None or fh <= 1e-3:
        return 0
    pos_cur, _ = _eval_idle_world_pos(sk, atts, 'idle', 0.0)
    add_front = []
    for idx in range(cur_fidx):
        s = cur_slots[idx]
        sn = s.get('name') or ''
        an_s = s.get('attachment') or ''
        if not an_s or sn.endswith('_o'):
            continue
        att = (atts.get(sn) or {}).get(an_s)
        ps = pos_cur.get(sn)
        if not att or not ps or not att.get('triangles'):
            continue
        tris = att['triangles']
        uvs = att['uvs']
        if len(tris) // 3 < 120:
            continue
        col_hex = (s.get('color') or 'ffffffff').ljust(8, 'f')
        cr, cg, cb = [int(col_hex[j:j + 2], 16) / 255.0 for j in (0, 2, 4)]
        tri_tups = [(tris[3 * k], tris[3 * k + 1], tris[3 * k + 2]) for k in range(len(tris) // 3)]
        lift_idx = set()
        for k, (i0, i1, i2) in enumerate(tri_tups):
            cx = (ps[i0][0] + ps[i1][0] + ps[i2][0]) / 3.0
            cy = (ps[i0][1] + ps[i1][1] + ps[i2][1]) / 3.0
            if fx0 - 4 <= cx <= fx1 + 4 and cy >= fy0 + 0.68 * fh:
                u = (uvs[2 * i0] + uvs[2 * i1] + uvs[2 * i2]) / 3.0
                v = (uvs[2 * i0 + 1] + uvs[2 * i1 + 1] + uvs[2 * i2 + 1]) / 3.0
                samp = page_np[min(ph - 1, max(0, int(v * ph))), min(pw - 1, max(0, int(u * pw)))]
                if samp[3] > 128 and ref_match_dist(cx, cy, samp, cr, cg, cb) <= 80.0:
                    lift_idx.add(k)
        if len(lift_idx) >= 5:
            stay_tups = [t_ for k, t_ in enumerate(tri_tups) if k not in lift_idx]
            lift_tups = [t_ for k, t_ in enumerate(tri_tups) if k in lift_idx]
            if stay_tups and lift_tups:
                nsn = f'{sn}__f2'
                while nsn in existing_names:
                    nsn += '_'
                existing_names.add(nsn)
                latt = _jcopy(att)
                _compact_mesh_att(att, stay_tups)
                _compact_mesh_att(latt, lift_tups)
                atts[nsn] = {nsn: latt}
                add_front.append(dict(s, name=nsn, attachment=nsn))
    if add_front:
        sk['slots'] = cur_slots[:cur_fidx + 1] + add_front + cur_slots[cur_fidx + 1:]
    return len(add_front)


def clean_uma_spine(sk, page_img, ref_img, meta):
    """修正赛马娘 3D→2D Spine 网格的双面背面穿帮、前发被脸遮挡以及纯脸槽后方遮眼内衬。

    1. 背面剔除：同时导出正背面的网格仅保留前向三角（wa < 0），小单面高光片 (<=40) 保留。
    2. 前发前置：把本应在脸槽前显示、却错排在 face_idx 之前的前发组件与大型刘海组件移至 face_idx 之后
       （大组件下端若有严重穿帮且位于眉眼区内的内衬三角仍留在原层）。
    3. 内衬后置：对纯脸分槽（max(u) < 0.55，如 3601 p37）之后错盖在眼颊上的小块内衬组件移至 face_idx 之前。"""
    import numpy as np
    skins = sk.get('skins') or []
    default_skin = next((x for x in skins if x.get('name') == 'default'), None) if isinstance(skins, list) else None
    if not default_skin or not page_img or not ref_img or not meta or 'rect' not in meta:
        return 0
    atts = default_skin.get('attachments') or {}
    slots = sk.get('slots') or []
    # 数据包里已按 3D 深度分好层的（脸前的刘海拆成 *_zf、眉毛拆成 *_zm，见开发辅助 face_fix.py）：
    # 不再按参考帧颜色猜刘海、挪内衬（2、3 步），那两步会把侧面头发误挪到脸前（特别周左眼旁的深色楔形）
    layered = any(re.search(r'_z[fm](_o)?$', s.get('name') or '') for s in slots)
    slot_pos, ymax_all = _eval_idle_world_pos(sk, atts)

    head_cutoff = ymax_all - 300.0
    face_idx, face_box, face_is_pure, best_nt = None, None, False, 0
    for idx, s in enumerate(slots):
        sn = s.get('name') or ''
        pos = slot_pos.get(sn)
        att = (atts.get(sn) or {}).get(s.get('attachment') or '')
        if not pos or not att or sn.endswith('_o'):
            continue
        uvs = att.get('uvs') or []
        if not uvs:
            continue
        us, vs = uvs[0::2], uvs[1::2]
        ys = [q[1] for q in pos]
        xs = [q[0] for q in pos]
        nt = len(att.get('triangles') or []) // 3
        my = sum(ys) / len(ys)
        if my > head_cutoff and 1500 <= nt <= 2600 and nt > best_nt:
            best_nt = nt
            face_idx = idx
            face_box = (min(xs), max(xs), min(ys), max(ys))
            face_is_pure = max(us) < 0.55
    if face_idx is None:
        for idx, s in enumerate(slots):
            sn = s.get('name') or ''
            pos = slot_pos.get(sn)
            att = (atts.get(sn) or {}).get(s.get('attachment') or '')
            if not pos or not att or sn.endswith('_o'):
                continue
            uvs = att.get('uvs') or []
            if not uvs:
                continue
            us, vs = uvs[0::2], uvs[1::2]
            ys = [q[1] for q in pos]
            xs = [q[0] for q in pos]
            nt = len(att.get('triangles') or []) // 3
            if nt >= 900 and max(ys) > head_cutoff and min(us) < 0.15 and max(vs) > 0.70 and nt > best_nt:
                best_nt = nt
                face_idx = idx
                face_box = (min(xs), max(xs), min(ys), max(ys))
                face_is_pure = max(us) < 0.55

    rx0, ry0, rx1, ry1 = meta['rect']
    rw, rh = ref_img.size
    ref = np.array(ref_img.convert('RGBA'), dtype=np.float32)
    pw, ph = page_img.size
    page_np = np.array(page_img.convert('RGBA'), dtype=np.uint8)

    def ref_match_dist(cx, cy, samp, cr, cg, cb):
        fx = int(round((512.0 + cx - rx0) / max(rx1 - rx0, 1e-6) * (rw - 1)))
        fy = int(round((1024.0 - cy - ry0) / max(ry1 - ry0, 1e-6) * (rh - 1)))
        if not (0 <= fx < rw and 0 <= fy < rh):
            return 0.0
        nb = ref[max(0, fy - 3):min(rh, fy + 4), max(0, fx - 3):min(rw, fx + 4)]
        if np.max(nb[..., 3]) < 20:
            return 999.0
        sc = np.array([samp[0] * cr, samp[1] * cg, samp[2] * cb], dtype=np.float32)
        return float(np.min(np.sum(np.abs(nb[..., :3] - sc[None, None, :]), axis=-1)))

    fx0, fx1, fy0, fy1 = face_box if face_box else (0.0, 0.0, 0.0, 0.0)
    forehead_y = fy0 + 0.55 * (fy1 - fy0)
    # 闭眼时上眼皮/睫毛与手臂翻转面在待机首帧是背面：采样动作保留翻转正面过的三角形，重排脸部眼层，并保留表情手臂 drawOrder。
    ever_front, flip_slots, uma_front_by_anim = ({}, set(), {})
    fsn_2s = fan_2s = fatt_closed_2s = None
    closed_tl_2s = {}
    if not layered and face_idx is not None and not slots[face_idx].get('umaDyn'):
        fsn = slots[face_idx].get('name')
        if UMA_FACE_EVER_FRONT:
            fsn_2s, fan_2s, fatt_closed_2s, closed_tl_2s = _build_uma_2state_face(
                sk, atts, slots, slot_pos, face_idx, page_np, fy0, fy1)
            ever_front, flip_slots, uma_front_by_anim = _collect_uma_emote_motion(
                sk, slots, atts, slot_pos, face_idx, fsn, fy0)
    culled = 0
    reordered = 0
    existing_names = {s.get('name') for s in slots}
    face_slot_name = slots[face_idx].get('name') if face_idx is not None else None
    new_slots, back_slots, front_slots = [], [], []
    back_centers_by_slot = {}

    for idx, s in enumerate(slots):
        sn = s.get('name') or ''
        an = s.get('attachment') or ''
        pos = slot_pos.get(sn)
        att = (atts.get(sn) or {}).get(an)
        if not pos or not att or s.get('umaDyn'):
            # umaDyn：数据包里已按 3D 逐帧算好「哪些三角形朝前、按什么顺序画」的插槽（动作里切换附件），
            # 不能再按待机首帧静态剔除（2026-12-04 黄金船：表情里手翻转后一半的面被剔错，手碎成一片片）
            new_slots.append(s)
            continue
        tris = att['triangles']
        uvs = att['uvs']
        col_hex = (s.get('color') or 'ffffffff').ljust(8, 'f')
        cr, cg, cb = [int(col_hex[j:j + 2], 16) / 255.0 for j in (0, 2, 4)]

        neg_tris, pos_cnt = [], 0
        ever = ever_front.get(sn, set()) if sn in flip_slots else set()
        for t in range(len(tris) // 3):
            i0, i1, i2 = tris[3 * t], tris[3 * t + 1], tris[3 * t + 2]
            wa = (pos[i1][0] - pos[i0][0]) * (pos[i2][1] - pos[i0][1]) - (pos[i1][1] - pos[i0][1]) * (pos[i2][0] - pos[i0][0])
            if wa < 0 or t in ever:
                neg_tris.append((i0, i1, i2))
            else:
                pos_cnt += 1
        if neg_tris:
            kept = neg_tris
        elif pos_cnt <= 40:
            kept = [(tris[3 * t], tris[3 * t + 1], tris[3 * t + 2]) for t in range(len(tris) // 3)]
        else:
            culled += len(tris) // 3
            atts[sn].pop(an, None)
            continue

        stay_tris = kept
        # A) idx < face_idx：提升本应在脸上方的前发与大型刘海组件至 face_idx 之后
        if face_idx is not None and idx < face_idx and not sn.endswith('_o') and not layered:
            stay_tris, lift_tris = [], []
            for c_tris in _split_mesh_components(kept):
                cxs = [pos[tri[k]][0] for tri in c_tris for k in range(3)]
                cys = [pos[tri[k]][1] for tri in c_tris for k in range(3)]
                overlap_face = (min(cxs) < fx1 - 2 and max(cxs) > fx0 + 2
                                and max(cys) > fy0 + 0.35 * (fy1 - fy0) and min(cys) < fy1 + 20)
                if overlap_face:
                    match = tot = fh_match = fh_tot = 0
                    tri_dists = []
                    for i0, i1, i2 in c_tris:
                        cx = (pos[i0][0] + pos[i1][0] + pos[i2][0]) / 3.0
                        cy = (pos[i0][1] + pos[i1][1] + pos[i2][1]) / 3.0
                        if not (fx0 - 5 <= cx <= fx1 + 5 and fy0 <= cy <= fy1 + 30):
                            tri_dists.append((cy, 0.0, False))
                            continue
                        cu = (uvs[2 * i0] + uvs[2 * i1] + uvs[2 * i2]) / 3.0
                        cv = (uvs[2 * i0 + 1] + uvs[2 * i1 + 1] + uvs[2 * i2 + 1]) / 3.0
                        samp = page_np[min(ph - 1, max(0, int(cv * (ph - 1)))), min(pw - 1, max(0, int(cu * (pw - 1))))]
                        if samp[3] < 40:
                            tri_dists.append((cy, 0.0, False))
                            continue
                        d = ref_match_dist(cx, cy, samp, cr, cg, cb)
                        tri_dists.append((cy, d, True))
                        if fx0 <= cx <= fx1 and fy0 <= cy <= fy1:
                            tot += 1
                            if d <= 45.0:
                                match += 1
                        if fx0 - 5 <= cx <= fx1 + 5 and forehead_y <= cy <= fy1 + 30:
                            fh_tot += 1
                            if d <= 55.0:
                                fh_match += 1
                    is_v10 = tot >= 5 and match / tot >= 0.72
                    is_big = len(c_tris) >= 120 and fh_tot >= 15 and fh_match / fh_tot >= 0.62
                    if is_v10 or is_big:
                        for tri, (cy, d, valid_s) in zip(c_tris, tri_dists):
                            if UMA_BANG_SPLIT and is_big and not is_v10 and valid_s and cy < fy0 + 0.56 * (fy1 - fy0) and d > 80.0:
                                stay_tris.append(tri)
                            else:
                                lift_tris.append(tri)
                        continue
                    if UMA_BANG_TRI and len(c_tris) >= 120:
                        # 刘海和后脑勺头发连成一大块（特别周：都挂在头骨上，整块按平均深度排在脸后面，额头皮肤盖住刘海）：
                        # 整块不能挪（后脑勺会盖住脸），逐个三角形看——在脸框眼睛以上的部分，颜色和 3D 原版画面同位置一致
                        # （说明原版这里看得到头发，就是刘海）的挪到脸前，其余留在后面
                        for tri, (cy, d, valid_s) in zip(c_tris, tri_dists):
                            if valid_s and cy >= fy0 + 0.45 * (fy1 - fy0) and d <= 35.0:
                                lift_tris.append(tri)
                            else:
                                stay_tris.append(tri)
                        continue
                stay_tris.extend(c_tris)
            if lift_tris:
                reordered += 1
                new_sn = f'{sn}__f'
                while new_sn in existing_names:
                    new_sn += '_'
                existing_names.add(new_sn)
                new_att = _jcopy(att)
                _compact_mesh_att(new_att, lift_tris)
                atts[new_sn] = {new_sn: new_att}
                front_slots.append(dict(s, name=new_sn, attachment=new_sn))

        # B) idx > face_idx：仅在分离纯脸槽（face_is_pure）中把误排眼颊前的内衬小块退到 face 之前
        elif UMA_BACK_LINING and face_idx is not None and face_is_pure and idx > face_idx and face_box and not layered:
            stay_tris, hidden_tris = [], []
            for c_tris in _split_mesh_components(kept):
                cxs = [pos[tri[k]][0] for tri in c_tris for k in range(3)]
                cys = [pos[tri[k]][1] for tri in c_tris for k in range(3)]
                in_face_overlap = (len(c_tris) <= 65 and min(cxs) < fx1 - 5 and max(cxs) > fx0 + 5
                                   and min(cys) < fy0 + 0.72 * (fy1 - fy0) and max(cys) > fy0)
                if in_face_overlap:
                    mism = tot = 0
                    for i0, i1, i2 in c_tris:
                        cx = (pos[i0][0] + pos[i1][0] + pos[i2][0]) / 3.0
                        cy = (pos[i0][1] + pos[i1][1] + pos[i2][1]) / 3.0
                        cu = (uvs[2 * i0] + uvs[2 * i1] + uvs[2 * i2]) / 3.0
                        cv = (uvs[2 * i0 + 1] + uvs[2 * i1 + 1] + uvs[2 * i2 + 1]) / 3.0
                        samp = page_np[min(ph - 1, max(0, int(cv * (ph - 1)))), min(pw - 1, max(0, int(cu * (pw - 1))))]
                        if samp[3] < 40:
                            continue
                        tot += 1
                        if ref_match_dist(cx, cy, samp, cr, cg, cb) > 75.0:
                            mism += 1
                    if tot >= 1 and mism / tot >= 0.45:
                        hidden_tris.extend(c_tris)
                        continue
                stay_tris.extend(c_tris)
            if hidden_tris and not sn.endswith('_o'):
                reordered += 1
                new_sn = f'{sn}__b'
                while new_sn in existing_names:
                    new_sn += '_'
                existing_names.add(new_sn)
                new_att = _jcopy(att)
                _compact_mesh_att(new_att, hidden_tris)
                atts[new_sn] = {new_sn: new_att}
                back_slots.append(dict(s, name=new_sn, attachment=new_sn))
                back_centers_by_slot[sn] = [
                    ((pos[i0][0] + pos[i1][0] + pos[i2][0]) / 3.0, (pos[i0][1] + pos[i1][1] + pos[i2][1]) / 3.0)
                    for i0, i1, i2 in hidden_tris
                ]

        if stay_tris:
            culled += _compact_mesh_att(att, stay_tris)
            new_slots.append(s)
        else:
            culled += len(tris) // 3
            atts[sn].pop(an, None)

    if back_centers_by_slot:
        # 若 {sn} 有内衬三角移到了脸后 {sn}__b，把描边槽 {sn}_o 同位置的三角一并剔掉，避免额头悬空遗留孤立描边黑点
        for s_o in new_slots:
            sn_o = s_o.get('name') or ''
            if not sn_o.endswith('_o') or sn_o[:-2] not in back_centers_by_slot:
                continue
            an_o = s_o.get('attachment') or ''
            att_o = (atts.get(sn_o) or {}).get(an_o)
            pos_o = slot_pos.get(sn_o)
            if not att_o or not pos_o or not att_o.get('triangles'):
                continue
            bcs = back_centers_by_slot[sn_o[:-2]]
            to_list = att_o['triangles']
            kept_o = []
            for qt in range(len(to_list) // 3):
                i0, i1, i2 = to_list[3 * qt], to_list[3 * qt + 1], to_list[3 * qt + 2]
                cx = (pos_o[i0][0] + pos_o[i1][0] + pos_o[i2][0]) / 3.0
                cy = (pos_o[i0][1] + pos_o[i1][1] + pos_o[i2][1]) / 3.0
                if not any((cx - bx) ** 2 + (cy - by) ** 2 <= 9.0 for bx, by in bcs):
                    kept_o.append((i0, i1, i2))
            if kept_o and len(kept_o) < len(to_list) // 3:
                _compact_mesh_att(att_o, kept_o)
    if back_slots or front_slots:
        fi = next((i for i, x in enumerate(new_slots) if x.get('name') == face_slot_name), None)
        if fi is not None:
            b_anchor = fi - 1 if fi > 0 and (new_slots[fi - 1].get('name') or '') == f'{face_slot_name}_o' else fi
            new_slots = new_slots[:b_anchor] + back_slots + new_slots[b_anchor:fi + 1] + front_slots + new_slots[fi + 1:]
        else:
            new_slots = back_slots + new_slots + front_slots
    sk['slots'] = new_slots
    # 整条插槽被剔掉时，皮肤里那一项（哪怕只剩空字典）也要删：Spine 读骨骼时皮肤里出现不存在的插槽会直接报错
    # 「Couldn't find slot … for skin default」，整个骨骼加载失败——对战入场立绘不显示、战斗里变成洋红色块
    # （2026-12-04：除了曼城茶座，其它赛马娘都这样；3601 的 p23_o、p0、p4 被整条剔除）。
    keep = {x.get('name') for x in new_slots}
    for sn in [k for k in atts if k not in keep]:
        del atts[sn]
    if not layered and face_idx is not None and not slots[face_idx].get('umaDyn') and UMA_BANG_SPLIT and face_box:
        reordered += _lift_uma_forehead_bangs(
            sk, atts, page_np, ref_match_dist, existing_names, face_slot_name, fx0, fx1, fy0, fy1 - fy0)
        keep = {x.get('name') for x in sk['slots']}
    if fatt_closed_2s and fsn_2s in atts and fan_2s in atts[fsn_2s]:
        atts[fsn_2s][f'{fan_2s}_closed'] = fatt_closed_2s
        anims_sk = sk.get('animations') or {}
        for an_, keys in closed_tl_2s.items():
            if an_ in anims_sk:
                anims_sk[an_].setdefault('slots', {}).setdefault(fsn_2s, {})['attachment'] = keys
    if uma_front_by_anim:
        anims_sk = sk.get('animations') or {}
        for an_, uf_keys in uma_front_by_anim.items():
            if an_ in anims_sk:
                filtered = [{'time': k['time'], 'slots': [s_ for s_ in k['slots'] if s_ in keep]} for k in uf_keys]
                if any(k['slots'] for k in filtered):
                    anims_sk[an_]['umaFront'] = filtered
    return culled + reordered


# 跨模块的名字放在最后导入：子模块互相调用，此时本模块的函数都已定义，循环导入不会出错
from .uma import (_anim_end, _draw_decode)  # noqa: E402
from .fx import (_bone_mat)  # noqa: E402
