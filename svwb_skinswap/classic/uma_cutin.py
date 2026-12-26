"""一代主战者：赛马娘进化过场：放大居中曲线、逐人微调、静态主战者的过场。

2026-12-26 从uma.py 拆出来（纯搬家，函数体没改）。跨模块的名字在文件末尾导入，见 __init__.py 的说明。"""
import math
import re

from ._base import (_jcopy)


# ------------------------------------------------------------------ 赛马娘（一代 3D 主战者）进化过场
# 打包时用 3D 模型渲染的进化帧（evolve_###，512 格子 = 1024 立绘坐标）是一代的全屏进化过场：带天空、湖面、晚霞等完整背景。
# 按立绘大小放在人物位置上，战场上就冒出一个小方块（2026-12-01）。
# 放大到 CUTIN_SCALE 倍（大约占屏幕中间一半多），四边羽化淡出，不再叠二代目标皮肤的进化特效。
CUTIN_SCALE = 1.65
UMA_CUTIN_SCALE = 1.32         # 仅赛马娘（UMA_IDS）己方进化缩到 1.32；其余静态主战者保持 1.65 不变
CUTIN_CENTER = (0.0, 680.0)    # 己方战斗画面中心在二代战斗模型坐标里的位置（屏幕下沿 y≈0、上沿≈1085，2026-12-18 用两张 2560×1372 实机截图和渲染图配准量出；以前写的 1370 不对）
OPP_CUTIN_SCALE = 1.15
OPP_CUTIN_CENTER = (0.0, 220.0)  # 对手（10_extra_b*）进化的居中位置：对齐对手待机头身高度，不向下掉也不飞出屏幕顶部
CUTIN_FEATHER = 0.09


# 我方进化动作（10_extra_a*）里人物整体挪一下：{一代 ID: (右移, 上移, 放大)}，单位是二代普通皮肤战斗模型的骨骼坐标。
# 一代各人的进化动作里人物停在哪里差很多（进化中段头部上移量中位数只有 61，萝拉 464、赛菲 575、璐米欧儿 672），
# 和这些放在一起时，洛拉米亚进化画面只在下半屏（2026-12-08）。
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


# 跨模块的名字放在最后导入：子模块互相调用，此时本模块的函数都已定义，循环导入不会出错
from .uma import (EVOHI_SLOT, IDLE_SLOT, UMA_RESHOW, _rgba)  # noqa: E402
from .fx import (_anim_duration)  # noqa: E402
