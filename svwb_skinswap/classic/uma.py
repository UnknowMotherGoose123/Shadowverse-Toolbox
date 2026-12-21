"""一代主战者：赛马娘（一代 3D 主战者）的待机动作、拟合退化帧清理、进化过场。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import functools
import io
import json
import math
import os
import re
import threading
import zipfile

from ._base import (_PKG_DIR, _jcopy)


# ------------------------------------------------------------------ 赛马娘（一代 3D 主战者）待机动起来
# 一代赛马娘在战斗里是实时 3D 模型（待机时呼吸、眨眼、晃尾巴），数据包里只有三张静止立绘。
# 打包时用 3D 模型渲染待机动作一整圈（tools/build_classic_idle.py → data/classic_idle.zip，数据包不用重下），
# 战斗模型（class）里待机和表情动作改成逐帧切换渲染帧，对战入场立绘（vs）的待机也是。
# 2026-12-01 用户：「表情不要是静态画面，还有对战入场动画」。
# 2026-12-01 用户：「想办法让赛马娘主战者头像动起来」。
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
                        pass
    return _CLASSIC_IDLE or None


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
    发丝之间的缝里会露出一块块头顶皮肤（2026-12-02 用户：「额头这里有两块粉色的奇怪东西」）。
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


# 「内衬后置」（把纯脸插槽之后、看起来盖在眼颊上的小块挪到脸后面）关掉：2026-12-04 用户反馈无声铃鹿等用表情时眼睛没了、
# 待机刘海缺一块——被挪到脸后面的正是眼睛附近的部件。曼城茶座（用户确认效果正常）从来不走这一步，
# 用户要求「复刻曼城茶座的做法到所有赛马娘」：只做背面剔除 + 前刘海挪到脸前。
UMA_BACK_LINING = True
# 大块刘海挪到脸前时，原来会把其中「看着像穿帮内衬」的一部分三角形留在脸后面 → 被脸挡住，待机时刘海缺一块
# （2026-12-04 用户：「待机状态下的刘海也没了一部分」）。关掉：整块刘海一起挪到脸前。
# 2026-12-04 撤回：下面三项（整块挪刘海、表情里固定眼部骨骼、脸插槽多留三角形）离线对照 3D 原版后发现让无声铃鹿变差
# （思考表情原版是闭眼，固定眼部后变成睁眼斜视；打招呼/称赞眼睛被压低），用户：「最开始都修好了，现在又修烂了」。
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
    脸上就只剩一块皮肤（2026-12-04 用户：无声铃鹿等用表情时眼睛没了；曼城茶座的表情本来就不闭眼，所以正常）。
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
    # （2026-12-04 用户：除了曼城茶座，其它赛马娘都这样；3601 的 p23_o、p0、p4 被整条剔除）。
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
        # 一个巨大的模糊人影，和前面的高清人物层对不上（2026-12-08 用户：「赛马娘进化动画背景重了一层很糊的，原本的进化
        # 动画背景也没了」）。一代原图集里有原版进化整帧（1024 像素，和高清人物层同一构图）时改用它当背景层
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
    （2026-12-04 用户：黄金船称赞/吃惊时手被身体、蝴蝶结挡住，碎成一片片。）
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
    （2026-12-04 用户：「进化之后模型消失」「用表情时模型消失」）。改成：结尾 UMA_RESHOW 秒把赛马娘淡入回来，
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
    for _an, a in res_anims:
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
        # 头发丝/耳朵会一帧在前一帧在后地跳（2026-12-02 用户：「头顶的耳朵一会在前面一会在后面」）。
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


# ------------------------------------------------------------------ 赛马娘（一代 3D 主战者）进化过场
# 打包时用 3D 模型渲染的进化帧（evolve_###，512 格子 = 1024 立绘坐标）是一代的全屏进化过场：带天空、湖面、晚霞等完整背景。
# 按立绘大小放在人物位置上，战场上就冒出一个小方块（2026-12-01 用户：「赛马娘主战者进化还是有问题」）。
# 放大到 CUTIN_SCALE 倍（大约占屏幕中间一半多），四边羽化淡出，不再叠二代目标皮肤的进化特效。
CUTIN_SCALE = 1.65
UMA_CUTIN_SCALE = 1.32         # 仅赛马娘（UMA_IDS）己方进化缩到 1.32；其余静态主战者保持 1.65 不变
CUTIN_CENTER = (0.0, 680.0)    # 己方战斗画面中心在二代战斗模型坐标里的位置（屏幕下沿 y≈0、上沿≈1085，2026-12-18 用两张 2560×1372 实机截图和渲染图配准量出；以前写的 1370 不对）
OPP_CUTIN_SCALE = 1.15
OPP_CUTIN_CENTER = (0.0, 220.0)  # 对手（10_extra_b*）进化的居中位置：对齐对手待机头身高度，不向下掉也不飞出屏幕顶部
CUTIN_FEATHER = 0.09


# 我方进化动作（10_extra_a*）里人物整体挪一下：{一代 ID: (右移, 上移, 放大)}，单位是二代普通皮肤战斗模型的骨骼坐标。
# 一代各人的进化动作里人物停在哪里差很多（进化中段头部上移量中位数只有 61，萝拉 464、赛菲 575、璐米欧儿 672），
# 和这些放在一起时，洛拉米亚进化画面只在下半屏（2026-12-08 用户：「帮我把进化动画移到右边，现在这个还是只在下半屏」）。
# 进化开始 0.25 秒内平滑挪过去，结束前 0.35 秒挪回来接待机；对手进化（10_extra_b*）保持一代原样。
EVO_TUNE = {'2808': (200.0, 250.0, 1.0)}
# 没有「进化时放大并右移、让出左边卡牌」构图的一代主战者（175 位）。2026-12-18 用户定：头顶离屏幕上沿 15%（y≈922）。
# 头顶 = 脸正上方头发/帽子的最高点，取动作 20%～80% 之间 13 个时刻的中位数；水平位置不变。例外（逐个看图定的）：
# 1203 安、307 伊莉雅斯菲尔、2008 诸星琪拉莉身后有大召唤物，本人放低一些，不然召唤物出屏；906、1806 动作前后高低差很大，取中间；
# 2908 艾瑟尔动作里有两个身影，对准的是披风展开、双枪开火的那个（侧身坐着的是藏在屏幕下面的备用姿势，别对错）；
# 3、8、101、103、105、303、307、405、407、2004、2006 下半身没画完，另外放大，让切口落在屏幕下沿以外。
AUTO_EVO_TUNE = {
    '1': (343.6, 453.73, 1.4), '2': (411.6, 446.55, 1.426), '3': (290.32, 136.93, 2.052), '4': (366.02, 472.2, 1.261), '5': (382.7, 466.83, 1.454),
    '6': (354.7, 387.68, 1.465), '7': (364, 350.17, 1.379), '8': (414.99, 401.46, 1.391), '101': (303.67, 415.49, 1.509), '102': (445.4, 554, 1.115),
    '103': (414.7, 599.05, 1.05), '104': (385.4, 494.16, 1.431), '105': (577.9, 482.87, 1.512), '106': (406.4, 409.82, 1.238), '107': (375.3, 407.21, 1.357),
    '302': (129.3, 300.04, 1.403), '303': (332.34, 312.37, 1.667), '304': (383.08, 374.87, 1.175), '305': (397.3, 253.42, 1.384), '306': (401.7, 517.15, 1.264),
    '307': (400.2, 88.8, 1.885), '401': (309.2, 443.17, 1.52), '402': (242.7, 454.01, 1.318), '403': (282.7, -45.25, 1.52), '404': (233.3, 428.23, 1.19),
    '405': (403.79, 322.1, 1.442), '406': (342.2, 300.04, 1.4), '407': (461.53, 72.89, 1.946), '408': (393.8, 284.22, 1.52), '504': (262, 528.28, 1.057),
    '508': (395.8, 186.47, 1.413), '601': (372.7, 304.7, 1.52), '603': (389, 289.64, 1.437), '701': (400.8, 326.97, 1.365), '702': (448.1, 411.38, 1.068),
    '703': (348.04, 195.23, 1.156), '704': (390.3, 367.06, 1.198), '705': (363.6, 194.05, 1.367), '706': (347.7, 380.26, 1.512), '708': (575.69, 339.82, 1.52),
    '801': (390.5, 303.8, 1.438), '802': (432, 448.39, 1.52), '803': (459.1, 481.1, 1.434), '804': (355.3, 377.68, 1.4), '805': (415.8, 417.62, 1.52),
    '806': (399.9, 452.09, 1.325), '807': (388.9, 553.83, 1.058), '808': (240.9, 468.06, 1.4), '901': (394, 313.22, 1.52), '903': (355.4, 533.22, 1.076),
    '905': (408.9, 423.81, 1.333), '906': (433.2, 548.48, 1.189), '907': (222.2, 307.26, 1.118), '908': (383.1, 487.37, 1), '1001': (350, 498.17, 1.4),
    '1003': (410.5, 420.65, 1.423), '1103': (390.8, 374.47, 1.52), '1110': (382.2, 239.02, 1.52), '1203': (298.8, 398.86, 1.051), '1301': (402.5, 468.12, 1.41),
    '1302': (390.2, 503.6, 1.4), '1306': (366.9, 547.4, 1.52), '1401': (362.5, 540.8, 1.035), '1402': (360.6, 540.85, 1.234), '1403': (404.5, 583.35, 1.002),
    '1404': (291.87, 502.59, 1.162), '1405': (385.7, 513.76, 1.4), '1406': (369.4, 521.05, 1.459), '1407': (407.1, 516.81, 1.327), '1408': (350.4, 415.64, 1.4),
    '1413': (425.4, 610.55, 1.074), '1520': (330.83, 394.14, 1.52), '1530': (400.2, 478.71, 1.33), '1601': (411.7, 484.67, 1.518), '1602': (404.8, 543.52, 1.52),
    '1603': (146.4, 325.76, 1.514), '1604': (376.4, 605.38, 1.148), '1605': (359.54, 559.09, 1.519), '1607': (364.6, 580.06, 1.124), '1608': (389.4, 462.12, 1.249),
    '1702': (391.4, 503.08, 1.4), '1703': (383.8, 430.21, 1.475), '1708': (388.5, 525.6, 1), '1803': (515.6, 428.67, 1.502), '1804': (240.4, 434.79, 1.437),
    '1805': (358.3, 485.48, 1.304), '1806': (297.7, 317.78, 1.52), '1807': (258.6, 498.47, 1.52), '1815': (368.2, 499.77, 1.4), '1901': (449.5, 521.31, 1.52),
    '1902': (411.8, 500.99, 1.217), '1903': (401.7, 595.01, 1), '1904': (389.5, 513.8, 1.222), '1905': (367.5, 595.52, 1.52), '1906': (337.1, 573.59, 1.02),
    '1907': (427.7, 441.17, 1.131), '1908': (380.9, 597.18, 1.093), '2001': (348.6, 526.78, 1.477), '2002': (340.9, 432.97, 1.52), '2004': (427, 405.68, 2.179),
    '2005': (352.7, 457.96, 1.52), '2006': (245.29, 467.01, 1.557), '2007': (491, 699.04, 1.31), '2008': (413.1, 458.47, 1), '2018': (284.9, 493.13, 1.4),
    '2103': (374.9, 566.2, 1), '2202': (371.1, 549.64, 1.215), '2208': (526.5, 519.88, 1.358), '2303': (345.6, 475.95, 1.519), '2307': (410.3, 424.62, 1.52),
    '2505': (386.1, 470.81, 1.4), '2507': (418.8, 224.59, 1.52), '2508': (412.1, 522.7, 1), '2518': (450, 482.61, 1.083), '2601': (370.7, 341.17, 1.445),
    '2602': (270.4, 486.7, 1.394), '2603': (439.5, 535.83, 1), '2604': (336.5, 603.65, 1), '2606': (287.6, 551.9, 1.04), '2607': (270.4, 418.18, 1.332),
    '2608': (380.1, 458.98, 1.319), '2701': (389.9, 477.92, 1.139), '2702': (345.3, 473.69, 1.445), '2703': (319, 507.04, 1.13), '2704': (420.1, 492.6, 1.2),
    '2705': (384.1, 469.93, 1.4), '2706': (432.1, 521.92, 1.081), '2707': (383.3, 477.68, 1.025), '2802': (308.5, 503.08, 1.13), '2803': (378.6, 451.01, 1.098),
    '2804': (396.25, 506.37, 1.037), '2805': (396.4, 432.55, 1.52), '2806': (383.2, 554.01, 1.153), '2807': (414, 484.93, 1.52), '2824': (214.7, 580.78, 1),
    '2901': (489.7, 501.53, 1.094), '2902': (395.4, 431.23, 1.15), '2903': (395.3, 335.65, 1.418), '2905': (325.4, 504.35, 1.512), '2906': (439.2, 389.67, 1.52),
    '2908': (396.5, 300.37, 1), '3002': (443.7, 517.73, 1.214), '3003': (352.9, 532.24, 1), '3101': (404.7, 498.76, 1.112), '3102': (438.7, 460.73, 1.22),
    '3103': (400.4, 477.55, 1.266), '3104': (391.4, 479.06, 1.298), '3105': (257.3, 468.54, 1.233), '3106': (360.5, 364.67, 1.252), '3107': (374.9, 499.08, 1.273),
    '3108': (400.6, 475.66, 1.196), '3111': (358.85, 471.01, 1), '3201': (441.3, 549.36, 1.057), '3204': (388.8, 571.03, 1.52), '3206': (378.9, 488.89, 1.52),
    '3208': (383.8, 521.82, 1.006), '3305': (411.3, 445.2, 1.469), '3318': (374.3, 334.96, 1.4), '3401': (432.3, 384.36, 1.52), '3402': (286.4, 492.02, 1.52),
    '3403': (441.7, 329.09, 1.019), '3405': (374.9, 485.84, 1), '3407': (381.4, 335.84, 1.52), '3502': (285.3, 459.9, 1.081), '3504': (383.6, 463.04, 1.12),
    '3505': (354.6, 427.86, 1.188), '3506': (407.9, 478.28, 1.093), '3516': (395.6, 454.35, 1), '3702': (262.8, 417.31, 1.462), '3704': (275.5, 460.1, 1.191),
    '3705': (268.3, 535.94, 1.406), '3706': (240, 357.74, 1.472), '3908': (377.18, 475.75, 1.4), '4207': (193.5, 375.27, 1.139), '500405': (400.6, 473.12, 1.323),
}
# 进化背景是一整张底图、下边缘直切的：人物上移后切边会露在屏幕里，把底图往下补长（上沿不动）。{ID: {插槽: 高度倍数}}
EVO_BG_DOWN = {
    '702': {'gr': 1.4, 'gr2': 1.19}, '2303': {'EX_bg1_A': 1.33}, '2702': {'bg_A': 1.52}, '2703': {'bg_A': 1.44}, '2705': {'bg_A': 1.36},
    '2706': {'bg_A': 1.55}, '2707': {'bg_A': 1.61}, '3702': {'bg_A': 1.3}, '3706': {'ef_BG': 1.19},
}
EVO_TUNE_BONE = 'evo_tune'
_NO_SCALE_INHERITS = ('noScale', 'noScaleOrReflection', 'onlyTranslation')


def _spine42_eval_bezier(t, t0, v0, cx1, cy1, cx2, cy2, t1, v1):
    """按 Spine 4.2 CurveTimeline.setBezier/getBezierValue 的 10 段前向差分规则求值，保证曲线与运行时完全对齐。"""
    tmpx = (t0 - cx1 * 2.0 + cx2) * 0.03
    tmpy = (v0 - cy1 * 2.0 + cy2) * 0.03
    dddfx = ((cx1 - cx2) * 3.0 - t0 + t1) * 0.006
    dddfy = ((cy1 - cy2) * 3.0 - v0 + v1) * 0.006
    ddfx = tmpx * 2.0 + dddfx
    ddfy = tmpy * 2.0 + dddfy
    dfx = (cx1 - t0) * 0.3 + tmpx + dddfx * 0.16666667
    dfy = (cy1 - v0) * 0.3 + tmpy + dddfy * 0.16666667
    x, y = t0 + dfx, v0 + dfy
    px, py = t0, v0
    for _ in range(9):
        if x >= t:
            return py + (t - px) / (x - px) * (y - py) if abs(x - px) > 1e-12 else y
        px, py = x, y
        dfx += ddfx
        dfy += ddfy
        ddfx += dddfx
        ddfy += dddfy
        x += dfx
        y += dfy
    if x >= t:
        return py + (t - px) / (x - px) * (y - py) if abs(x - px) > 1e-12 else y
    return y + (t - x) / (t1 - x) * (v1 - y) if abs(t1 - x) > 1e-12 else v1


def _eval_scale_tl(tl, t):
    """求原缩放时间轴 tl 在时刻 t 的值（t < 首帧时在 Spine 里保持默认 1.0）。"""
    if not tl:
        return (1.0, 1.0)
    k0 = tl[0]
    t0 = float(k0.get('time', 0.0))
    if t < t0 - 1e-6:
        return (1.0, 1.0)
    if t <= t0 + 1e-6 or len(tl) == 1:
        return (float(k0.get('x', 1.0)), float(k0.get('y', 1.0)))
    for idx in range(len(tl) - 1):
        a, b = tl[idx], tl[idx + 1]
        ta, tb = float(a.get('time', 0.0)), float(b.get('time', 0.0))
        if t <= tb or idx == len(tl) - 2:
            if t >= tb:
                return (float(b.get('x', 1.0)), float(b.get('y', 1.0)))
            ax, ay = float(a.get('x', 1.0)), float(a.get('y', 1.0))
            bx, by = float(b.get('x', 1.0)), float(b.get('y', 1.0))
            c = a.get('curve')
            if c == 'stepped':
                return (ax, ay)
            if isinstance(c, list) and len(c) == 8:
                return (_spine42_eval_bezier(t, ta, ax, float(c[0]), float(c[1]), float(c[2]), float(c[3]), tb, bx),
                        _spine42_eval_bezier(t, ta, ay, float(c[4]), float(c[5]), float(c[6]), float(c[7]), tb, by))
            u = (t - ta) / (tb - ta) if tb > ta else 0.0
            return (ax + (bx - ax) * u, ay + (by - ay) * u)
    kl = tl[-1]
    return (float(kl.get('x', 1.0)), float(kl.get('y', 1.0)))


def _eval_poly_1d(pts_1d, t):
    """线性插值 evo_tune 折线点序列 et_knots 在 t 处的缩放倍率。"""
    if t <= pts_1d[0][0]:
        return pts_1d[0][1]
    for i in range(len(pts_1d) - 1):
        t0, v0 = pts_1d[i]
        t1, v1 = pts_1d[i + 1]
        if t <= t1:
            return v0 if t1 <= t0 else v0 + (v1 - v0) * ((t - t0) / (t1 - t0))
    return pts_1d[-1][1]


def _mul_evo_scale_tl(tl, et_knots, tin, t2, dur, sc, power=1.0):
    """把原骨骼缩放时间轴乘上 evo_tune 的倍率曲线 s(t)^power：平台内原样保留曲线和阶跃，过渡段和跨段贝塞尔对齐节点重采样，避免局部骨骼脱节/扭曲。"""
    def mult(val, s):
        return val * (s ** power)

    if not tl:
        return [{'time': t_, 'x': round(s_ ** power, 4), 'y': round(s_ ** power, 4)} for t_, s_ in et_knots]
    orig = _jcopy(tl)
    eps = 1e-4
    t_last = float(orig[-1].get('time', 0.0))
    knot_ts = [t_ for t_, _ in et_knots]

    def sample_range(ts, te, hz=90.0):
        if te <= ts + 1e-6:
            return [ts]
        n = max(2, int(math.ceil((te - ts) * hz)))
        grid = [ts + (te - ts) * i / n for i in range(n + 1)]
        for kt in knot_ts:
            if ts + 1e-5 < kt < te - 1e-5:
                grid.append(kt)
        grid.sort()
        out = [grid[0]]
        for g in grid[1:]:
            if g - out[-1] > 1e-5:
                out.append(g)
        return out

    segs = []
    t_first = float(orig[0].get('time', 0.0))
    if t_first > eps:
        segs.append((0.0, t_first, 'stepped', {'x': 1.0, 'y': 1.0}, orig[0]))
    for idx in range(len(orig) - 1):
        a, b = orig[idx], orig[idx + 1]
        ta, tb = float(a.get('time', 0.0)), float(b.get('time', 0.0))
        if tb > ta + 1e-6:
            segs.append((ta, tb, a.get('curve'), a, b))
        else:
            segs.append((ta, tb, 'dup', a, b))
    if t_last < dur - eps:
        segs.append((t_last, dur, 'hold', orig[-1], orig[-1]))

    def split_pts(ta, tb):
        pts = [ta]
        if ta < tin - eps < tb:
            pts.append(tin)
        if ta < t2 - eps < tb:
            pts.append(t2)
        pts.append(tb)
        return pts

    kfs = []
    sp_ = sc ** power
    for ta, tb, curve, a, _b in segs:
        if curve == 'dup':
            s = _eval_poly_1d(et_knots, ta)
            kfs.append({'time': round(ta, 4), 'x': round(mult(float(a.get('x', 1.0)), s), 4),
                        'y': round(mult(float(a.get('y', 1.0)), s), 4), 'curve': 'stepped'})
            continue
        if ta >= tin - eps and tb <= t2 + eps:
            kf = {'time': round(ta, 4), 'x': round(float(a.get('x', 1.0)) * sp_, 4),
                  'y': round(float(a.get('y', 1.0)) * sp_, 4)}
            if curve == 'stepped':
                kf['curve'] = 'stepped'
            elif isinstance(curve, list) and len(curve) == 8:
                kf['curve'] = [curve[0], round(float(curve[1]) * sp_, 5), curve[2], round(float(curve[3]) * sp_, 5),
                               curve[4], round(float(curve[5]) * sp_, 5), curve[6], round(float(curve[7]) * sp_, 5)]
            elif isinstance(curve, list):
                kf['curve'] = list(curve)
            kfs.append(kf)
            continue
        if curve == 'stepped':
            ax, ay = float(a.get('x', 1.0)), float(a.get('y', 1.0))
            pts = split_pts(ta, tb)
            for sa, sb in zip(pts[:-1], pts[1:]):
                if sa >= tin - eps and sb <= t2 + eps:
                    kfs.append({'time': round(sa, 4), 'x': round(ax * sp_, 4),
                                'y': round(ay * sp_, 4), 'curve': 'stepped'})
                else:
                    for tt in [sa] + [kt for kt in knot_ts if sa + 1e-5 < kt < sb - 1e-5]:
                        s = _eval_poly_1d(et_knots, tt)
                        kfs.append({'time': round(tt, 4), 'x': round(mult(ax, s), 4), 'y': round(mult(ay, s), 4)})
                    s_end = _eval_poly_1d(et_knots, sb)
                    kfs.append({'time': round(max(sa, sb - 0.0002), 4), 'x': round(mult(ax, s_end), 4),
                                'y': round(mult(ay, s_end), 4), 'curve': 'stepped'})
            continue
        pts = split_pts(ta, tb)
        for sa, sb in zip(pts[:-1], pts[1:]):
            def _xy(tt, _a=a, _c=curve):
                return (float(_a.get('x', 1.0)), float(_a.get('y', 1.0))) if _c == 'hold' else _eval_scale_tl(orig, tt)
            if sa >= tin - eps and sb <= t2 + eps and not isinstance(curve, list):
                vx, vy = _xy(sa)
                kfs.append({'time': round(sa, 4), 'x': round(vx * sp_, 4), 'y': round(vy * sp_, 4)})
            else:
                for tt in sample_range(sa, sb, hz=90.0)[:-1]:
                    vx, vy = _xy(tt)
                    s = _eval_poly_1d(et_knots, tt)
                    kfs.append({'time': round(tt, 4), 'x': round(mult(vx, s), 4), 'y': round(mult(vy, s), 4)})
    t_end = max(dur, t_last)
    vx, vy = _eval_scale_tl(orig, t_end)
    s_end = _eval_poly_1d(et_knots, t_end)
    kfs.append({'time': round(t_end, 4), 'x': round(mult(vx, s_end), 4), 'y': round(mult(vy, s_end), 4)})
    return kfs


def apply_evo_tune(sk, leader, has_bg=False):
    """按 EVO_TUNE / AUTO_EVO_TUNE 给战斗模型加一根挂在根骨骼下的 evo_tune 骨骼（原来挂在根下的骨骼和插槽都改挂到它下面），
    只在我方进化动作里给它平移/缩放，并同步补偿 noScale/onlyTranslation 骨骼和相对缩放约束避免骨骼扭曲。没有设置返回 False，骨骼不变。"""
    lid = str((leader or {}).get('id'))
    t = EVO_TUNE.get(lid)
    if not t and not has_bg and not (leader or {}).get('static'):
        if sum(1 for sl in (sk.get('slots') or []) if str(sl.get('name', '')).startswith('EF')) < 120:
            t = AUTO_EVO_TUNE.get(lid)
    bones = sk.get('bones') or []
    if not t or not bones or any(b.get('name') == EVO_TUNE_BONE for b in bones):
        return False
    dx, dy, sc = t
    for sl_, k_ in (EVO_BG_DOWN.get(lid) or {}).items():
        for skn in sk.get('skins') or []:
            for att in (((skn.get('attachments') if isinstance(skn, dict) else None) or {}).get(sl_) or {}).values():
                if att.get('type', 'region') == 'region' and att.get('height'):
                    h_ = att['height']
                    att['height'] = h_ * k_
                    att['y'] = att.get('y', 0.0) - h_ * (k_ - 1) / 2 * att.get('scaleY', 1.0)
    root = bones[0]['name']
    for b in bones[1:]:
        if b.get('parent') == root:
            b['parent'] = EVO_TUNE_BONE
    for sl in sk.get('slots') or []:
        if sl.get('bone') == root:
            sl['bone'] = EVO_TUNE_BONE
    bones.insert(1, {'name': EVO_TUNE_BONE, 'parent': root})
    # 加权网格的顶点按骨骼序号绑定：新骨骼插在第 2 位，原来序号 ≥1 的都要加一，不然整个模型变形
    for skn in sk.get('skins') or []:
        for aa in ((skn.get('attachments') if isinstance(skn, dict) else None) or {}).values():
            for att in aa.values():
                t_ = att.get('type', 'region')
                v = att.get('vertices')
                if t_ not in ('mesh', 'path', 'boundingbox', 'clipping') or not v:
                    continue
                nv = len(att.get('uvs', [])) // 2 if t_ == 'mesh' else att.get('vertexCount', 0)
                if len(v) == nv * 2:
                    continue
                out, i = [], 0
                while i < len(v):
                    c = int(v[i])
                    out.append(c)
                    for j in range(c):
                        b, x, y, w = v[i + 1 + j * 4: i + 5 + j * 4]
                        out += [int(b) + (1 if int(b) >= 1 else 0), x, y, w]
                    i += 1 + c * 4
                att['vertices'] = out
    nosc_bones = {b['name'] for b in bones[1:] if b.get('inherit') in _NO_SCALE_INHERITS or b.get('transform') in _NO_SCALE_INHERITS}
    tf_world_scaled = {}
    for tf in sk.get('transform') or []:
        if tf.get('local'):
            continue
        if abs(float(tf.get('mixScaleX', 0))) > 1e-6 or abs(float(tf.get('mixScaleY', 0))) > 1e-6:
            for bn in tf.get('bones') or []:
                tf_world_scaled[bn] = tf
    n = 0
    seen_anims = set()
    for an, a in (sk.get('animations') or {}).items():
        if not an.startswith('10_extra_a') or id(a) in seen_anims:
            continue
        seen_anims.add(id(a))
        dur = _anim_duration(a)
        if dur <= 0.6:
            continue
        tin, tout = min(0.25, dur * 0.12), min(0.35, dur * 0.15)
        t2 = dur - tout
        ab_all = a.setdefault('bones', {})
        ab = ab_all.setdefault(EVO_TUNE_BONE, {})
        ab['translate'] = [{'time': t_, 'x': round(x_, 2), 'y': round(y_, 2)}
                           for t_, x_, y_ in _cutin_curve(0.0, tin, t2, dur, (dx, dy), (0.0, 0.0), steps=12)]
        if sc != 1.0:
            sc_pts = _cutin_curve(0.0, tin, t2, dur, (sc, sc), (1.0, 1.0), steps=12)
            et_knots = [(t_, round(x_, 4)) for t_, x_, _ in sc_pts]
            ab['scale'] = [{'time': t_, 'x': sx_, 'y': sx_} for t_, sx_ in et_knots]
            for bn in sorted(nosc_bones):
                tf = tf_world_scaled.get(bn)
                if tf and tf.get('relative'):
                    continue
                bt = ab_all.setdefault(bn, {})
                bt['scale'] = _mul_evo_scale_tl(bt.get('scale'), et_knots, tin, t2, dur, sc, power=1.0)
            for bn, tf in tf_world_scaled.items():
                if bn in nosc_bones:
                    continue
                if tf.get('relative'):
                    bt = ab_all.setdefault(bn, {})
                    bt['scale'] = _mul_evo_scale_tl(bt.get('scale'), et_knots, tin, t2, dur, sc, power=-1.0)
        n += 1
    return n > 0


def _cutin_curve(t0, t1, t2, t3, v_hold, v_rest=1.0, steps=5):
    """生成带平滑淡入/淡出（smoothstep 多段线性）的关键帧列表：t0..t1 从 v_rest→v_hold，t2..t3 从 v_hold→v_rest。"""
    ks = []
    for k in range(steps + 1):
        u = k / steps
        r = u * u * (3 - 2 * u)
        vx = v_rest[0] + (v_hold[0] - v_rest[0]) * r
        vy = v_rest[1] + (v_hold[1] - v_rest[1]) * r
        ks.append((round(t0 + (t1 - t0) * u, 4), vx, vy))
    for k in range(steps + 1):
        u = k / steps
        r = 1.0 - (u * u * (3 - 2 * u))
        vx = v_rest[0] + (v_hold[0] - v_rest[0]) * r
        vy = v_rest[1] + (v_hold[1] - v_rest[1]) * r
        t_cur = round(t2 + (t3 - t2) * u, 4)
        if t_cur > ks[-1][0] + 1e-4:
            ks.append((t_cur, vx, vy))
    return ks


def static_cutin(skel, img, atlas_text, wide_bg=False, center=None, cutin_scale=None):
    """用专用 cutin/cutin_bg 骨骼驱动进化过场动画（10_extra_a* 己方居中放大；10_extra_b* 对手就地居中缩放不飞出屏幕）
    并羽化进化帧四边。返回改好的贴图（PIL），没有进化帧返回 None。skel 原地修改。"""
    import numpy as np
    from PIL import Image
    n = 0
    bones = skel.setdefault('bones', [])
    root = (bones or [{}])[0]
    rx, ry = root.get('x', 0.0), root.get('y', 0.0)
    cx, cy = center or CUTIN_CENTER
    default_sk = next((s for s in skel.get('skins', []) if s.get('name') == 'default'), None)
    ev0 = (((default_sk or {}).get('attachments') or {}).get('evolve') or {}).get('evolve_000')
    if not ev0:
        return None
    bx, by = ev0.get('x', 0.0), ev0.get('y', 0.0)
    base_w = ev0.get('width', 0.0) or 1.0
    wx0, wy0 = rx + bx, ry + by

    if not any(b.get('name') == 'cutin' for b in bones):
        bones.append({'name': 'cutin', 'parent': root.get('name', 'root'), 'x': round(bx, 3), 'y': round(by, 3)})
    if not any(b.get('name') == 'cutin_bg' for b in bones):
        bones.append({'name': 'cutin_bg', 'parent': 'cutin', 'x': 0, 'y': 0})
    for sl_s in skel.get('slots', []):
        if sl_s.get('name') == 'evolve':
            sl_s['bone'] = 'cutin_bg'
        elif sl_s.get('name') == EVOHI_SLOT:
            sl_s['bone'] = 'cutin'

    for sk in skel.get('skins', []):
        atts = {an: att for an, att in ((sk.get('attachments') or {}).get('evolve') or {}).items() if an.startswith('evolve_')}
        his = (sk.get('attachments') or {}).get(EVOHI_SLOT) or {}
        for att in atts.values():
            att['x'] = round(att.get('x', 0.0) - bx, 2)
            att['y'] = round(att.get('y', 0.0) - by, 2)
            n += 1
        for h_ in his.values():
            h_['x'] = round(h_.get('x', 0.0) - bx, 2)
            h_['y'] = round(h_.get('y', 0.0) - by, 2)
    if not n:
        return None

    has_idle3d = bool((((default_sk or {}).get('attachments') or {}).get(IDLE_SLOT) or {}).get(f'{IDLE_SLOT}_000'))
    use_scale = cutin_scale if cutin_scale is not None else (UMA_CUTIN_SCALE if has_idle3d else CUTIN_SCALE)
    anims = skel.get('animations') or {}
    idle_tl = ((anims.get('00_idle') or anims.get('idle') or {}).get('slots') or {}).get(IDLE_SLOT, {}).get('attachment') or []
    idle_seq = [k_['name'] for k_ in idle_tl if k_.get('name')]
    idle_loop = idle_seq[:-1] if len(idle_seq) > 2 and idle_seq[-1] == idle_seq[0] else idle_seq
    idle_dt = (float(idle_tl[-1]['time']) / max(1, len(idle_loop))) if (len(idle_tl) > 1 and idle_loop) else (1.0 / 30.0)
    for an_name in list(anims):
        if not an_name.startswith('10_extra'):
            continue
        a = anims[an_name]
        sl_ = a.get('slots') or {}
        ev_tl = (sl_.get('evolve') or {}).get('attachment') or []
        if not (ev_tl and any(k_.get('name') for k_ in ev_tl)):
            continue
        # build_skeleton 对同源动作可能是浅拷贝引用，拆成独立副本以免 a*/b* 互相覆盖
        a = _jcopy(a)
        anims[an_name] = a
        dur = max((float(k_.get('time', 0.0)) for k_ in ev_tl), default=3.1333)
        tin = min(0.20, dur * 0.15)
        tout = min(0.33, dur * 0.25)
        is_opp = an_name.startswith('10_extra_b')
        tx = (OPP_CUTIN_CENTER[0] - wx0) if is_opp else (cx - wx0)
        ty = (OPP_CUTIN_CENTER[1] - wy0) if is_opp else (cy - wy0)
        sc = OPP_CUTIN_SCALE if is_opp else use_scale
        bg_sx, bg_sy = ((1.45, 1.04) if is_opp else (round(1.85 * CUTIN_SCALE / sc, 2), round(1.08 * CUTIN_SCALE / sc, 2))) if wide_bg else (1.0, 1.0)
        ab = a.setdefault('bones', {})
        ab['cutin'] = {
            'translate': [{'time': t_, 'x': round(x_, 2), 'y': round(y_, 2)}
                          for t_, x_, y_ in _cutin_curve(0.0, tin, dur - tout, dur, (tx, ty), (0.0, 0.0))],
            'scale': [{'time': t_, 'x': round(sx_, 4), 'y': round(sy_, 4)}
                      for t_, sx_, sy_ in _cutin_curve(0.0, tin, dur - tout, dur, (sc, sc), (1.0, 1.0))],
        }
        if wide_bg:
            ab['cutin_bg'] = {
                'scale': [{'time': t_, 'x': round(sx_, 4), 'y': round(sy_, 4)}
                          for t_, sx_, sy_ in _cutin_curve(0.0, tin, dur - tout, dur, (bg_sx, bg_sy), (1.0, 1.0))],
            }
        if has_idle3d and dur > UMA_RESHOW:
            asl = a.setdefault('slots', {})
            t_show = dur - UMA_RESHOW
            if len(idle_loop) > 2:
                # 结尾 UMA_RESHOW 秒按待机周期倒推接入循环尾部，在 dur 时刻正好无缝落回 idle3d_000（避免进化结束静态卡顿）
                k_steps = max(1, min(len(idle_loop) - 1, round(UMA_RESHOW / max(idle_dt, 1e-3))))
                n_loop = len(idle_loop)
                ks_id = [{'time': 0, 'name': None}]
                for j_s in range(k_steps):
                    nm_id = idle_loop[(n_loop - k_steps + j_s) % n_loop]
                    ks_id.append({'time': round(t_show + j_s * (UMA_RESHOW / k_steps), 4), 'name': nm_id})
                ks_id.append({'time': round(dur, 4), 'name': idle_loop[0]})
            else:
                ks_id = [{'time': 0, 'name': None}, {'time': round(t_show, 4), 'name': f'{IDLE_SLOT}_000'}]
            asl[IDLE_SLOT] = {'attachment': ks_id}
            asl['body'] = {'attachment': [{'time': 0, 'name': None}]}

    skel['_cutin_box'] = (0.0, 0.0, base_w)
    W1, H1 = img.size
    text = atlas_text.replace('\r\n', '\n')
    Wa = Ha = None
    for ln in text.split('\n'):
        if ln.replace(' ', '').startswith('size:'):
            Wa, Ha = (float(v) for v in ln.split(':', 1)[1].split(','))
            break
    kx, ky = W1 / (Wa or W1), H1 / (Ha or H1)
    regs = re.findall(r'\n(evolve_\d+)\n\s*rotate: \w+\n\s*xy: (\d+), (\d+)\n\s*size: (\d+), (\d+)', '\n' + text)
    out = _rgba(img).copy()                  # 只改各个进化帧那几块，不把整张图转成数组（那样要同时留三份）
    mask = None
    for _nm, x, y, w, h in regs:
        x0, y0 = int(round(int(x) * kx)), int(round(int(y) * ky))
        w1, h1 = int(round(int(w) * kx)), int(round(int(h) * ky))
        if mask is None or mask.shape != (h1, w1):
            fy = np.clip(np.minimum(np.arange(h1), np.arange(h1)[::-1]) / max(1.0, h1 * CUTIN_FEATHER), 0, 1)
            fx = np.clip(np.minimum(np.arange(w1), np.arange(w1)[::-1]) / max(1.0, w1 * CUTIN_FEATHER), 0, 1)
            f = np.outer(fy, fx)
            mask = f * f * (3 - 2 * f)                     # 平滑淡出
        box = (x0, y0, min(W1, x0 + w1), min(H1, y0 + h1))
        if box[2] <= x0 or box[3] <= y0:
            continue
        blk = np.array(out.crop(box))
        mh, mw = blk.shape[:2]
        blk[..., 3] = (blk[..., 3] * mask[:mh, :mw]).astype(np.uint8)
        out.paste(Image.fromarray(blk, 'RGBA'), (x0, y0))
    return out


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .convert import (_xy, attachment_region)  # noqa: E402
from .pack import (face_box)  # noqa: E402
from .fx import (_anim_duration, _bone_mat)  # noqa: E402
