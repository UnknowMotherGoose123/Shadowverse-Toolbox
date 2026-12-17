"""一代主战者「位置调整」在低画质 2D 图上的自测（不用游戏、不用一代数据包，用假立绘模拟）。

python tools/test_classic_lowadj.py
全部通过最后打印 ALL_CLASSIC_LOWADJ_TESTS_OK。

查的是：低画质时对战里的主战者静态图（Battle/Textures/LeaderSkinLow/class_*）跟着「战斗头像框」那套调整值走，
算式和骨骼（place_params）同义：以头部中心缩放 s 倍，再右移 x、上移 y 个头高；没调过的输出逐像素和不传调整一样；
入场立绘那套值不影响这张图，战斗头像框那套也不影响开场 2D 图（LeaderSkinVsLow）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from svwb_skinswap import classic  # noqa: E402

LOW = 'Battle/Textures/LeaderSkinLow/class_1001'
VSLOW = 'Battle/Textures/LeaderSkinVsLow/vs_1001_left_low'
OUT = (512, 512)
FAILS = []


def check(name, ok, info=''):
    print(('OK   ' if ok else 'FAIL ') + name + (f'  {info}' if info else ''))
    if not ok:
        FAILS.append(name)


class FakePack:
    def __init__(self, base):
        self.base = base

    def image(self, name):
        return self.base.copy()


def make_leader(chibi=False):
    """1024×1024 透明底的假立绘：灰色人形（正常身高 900 或 Q 版 400），头部中心画一个红色方块。
    返回 (leader, pack, 头部中心, 脸框)。"""
    im = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    top, bottom = (80, 980) if not chibi else (500, 900)
    d.rectangle([380, top, 640, bottom], fill=(120, 120, 120, 255))
    f = 120.0                                            # 脸框边长
    fx0, fy0 = 450.0, top + 60.0
    face = [fx0, fy0, fx0 + f, fy0 + f]
    dx, dy, _k = classic.FACE_HEAD
    hc = ((face[0] + face[2]) / 2 + dx * f, (face[1] + face[3]) / 2 - dy * f)   # 图里 y 向下
    if chibi:
        hc = None
    else:
        d.rectangle([hc[0] - 8, hc[1] - 8, hc[0] + 8, hc[1] + 8], fill=(255, 0, 0, 255))
    leader = {'id': '9999', 'files': {'base': 'base'}, 'face': face if not chibi else None}
    return leader, FakePack(im), hc, face


def red_center(img):
    a = np.asarray(img.convert('RGBA')).astype(int)
    m = (a[..., 0] > 200) & (a[..., 1] < 60) & (a[..., 2] < 60) & (a[..., 3] > 200)
    if not m.any():
        return None
    ys, xs = np.nonzero(m)
    return float(xs.mean()), float(ys.mean()), int(m.sum())


def render(asset, leader, pack, **kw):
    mk = classic.image_for(asset, leader, pack, **kw)
    return mk(None, *OUT)


def main():
    leader, pack, hc, face = make_leader()
    ow, oh = OUT
    cx, cy, fh = classic.FACE_LAYOUT['low']
    dx, dy, k = classic.FACE_HEAD
    head0 = (cx * ow + dx * fh * oh, cy * oh - dy * fh * oh)     # 不调整时头部中心在输出里的位置
    unit = k * fh * oh                                            # 一个头高 = 多少输出像素

    base = render(LOW, leader, pack)
    same = render(LOW, leader, pack, class_adjust={'x': 0, 'y': 0, 's': 1})
    check('没调过：输出逐像素和不传调整一样', np.array_equal(np.asarray(base), np.asarray(same)))
    vsonly = render(LOW, leader, pack, vs_adjust={'x': 1, 'y': 1, 's': 1.5})
    check('入场立绘的调整不影响低画质对战头像', np.array_equal(np.asarray(base), np.asarray(vsonly)))
    c0 = red_center(base)
    check('不调整：头部中心在预期位置', c0 and abs(c0[0] - head0[0]) < 1.5 and abs(c0[1] - head0[1]) < 1.5,
          f'{c0} vs {head0}')

    for adj in ({'x': 0.5, 'y': 0.0, 's': 1.0}, {'x': -0.4, 'y': 0.3, 's': 1.0}, {'x': 0.2, 'y': -0.5, 's': 1.6},
                {'x': 0.0, 'y': 0.0, 's': 0.6}):
        out = render(LOW, leader, pack, class_adjust=adj)
        c = red_center(out)
        # 红块本身的中心和真正的头部中心差半个像素左右（像素取整），放大时这点差也跟着放大：按不调整时量到的位置推
        want = (head0[0] + adj['x'] * unit + adj['s'] * (c0[0] - head0[0]),
                head0[1] - adj['y'] * unit + adj['s'] * (c0[1] - head0[1]))
        ok = c is not None and abs(c[0] - want[0]) < 1.5 and abs(c[1] - want[1]) < 1.5
        check(f'调整 {adj}：头部中心右移 x、上移 y 个头高', ok, f'{c and c[:2]} vs {want}')
        if c and c0:
            ratio = c[2] / c0[2]
            check(f'调整 {adj}：以头部为中心放大 s 倍', abs(ratio - adj['s'] ** 2) < 0.15 * adj['s'] ** 2,
                  f'面积比 {ratio:.3f}，应为 {adj["s"] ** 2:.3f}')

    # 开场 2D 图（LeaderSkinVsLow）只认入场立绘那套值
    v0 = render(VSLOW, leader, pack)
    v1 = render(VSLOW, leader, pack, class_adjust={'x': 1, 'y': 1, 's': 1.5})
    check('战斗头像框的调整不影响开场 2D 图', np.array_equal(np.asarray(v0), np.asarray(v1)))
    v2 = render(VSLOW, leader, pack, vs_adjust={'x': 0.5, 'y': 0, 's': 1})
    check('开场 2D 图照样跟着入场立绘的调整', not np.array_equal(np.asarray(v0), np.asarray(v2)))

    # Q 版（找不到脸、按人物高度裁）：一个头高按 FACE_LAYOUT['low'] 算，平移量和 low 的一致
    cl, cpk, _hc, _f = make_leader(chibi=True)
    a0 = render(LOW, cl, cpk)
    a1 = render(LOW, cl, cpk, class_adjust={'x': 0, 'y': 0, 's': 1})
    check('Q 版没调过：输出逐像素一样', np.array_equal(np.asarray(a0), np.asarray(a1)))
    a2 = render(LOW, cl, cpk, class_adjust={'x': 0.5, 'y': 0, 's': 1})

    def gray_left(img):
        al = np.asarray(img.convert('RGBA'))[..., 3]
        xs = np.nonzero(al.max(axis=0) > 128)[0]
        return float(xs.min()) if len(xs) else None
    l0, l2 = gray_left(a0), gray_left(a2)
    check('Q 版：右移 0.5 个头高（按低画质图的头高算）', l0 is not None and l2 is not None
          and abs((l2 - l0) - 0.5 * unit) < 2, f'{l2} - {l0} vs {0.5 * unit:.1f}')

    print()
    if FAILS:
        print(f'{len(FAILS)} 项失败：' + '、'.join(FAILS))
        sys.exit(1)
    print('ALL_CLASSIC_LOWADJ_TESTS_OK')


if __name__ == '__main__':
    main()
