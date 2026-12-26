"""打包有没有打全的自查（exe 加 --smoke 运行）：不需要游戏，不联网，不开窗口。

发布前由 tools/check_exe.py 在刚打好的 exe 上跑；--selftest（要有游戏，排查用户电脑上的问题）也用这里的两项。
"""
import importlib
import os
import pkgutil
import re
import sys
import time
import traceback

SKIP = {'__main__'}                 # 一导入就会启动工具


def web_files(resource_dir):
    """index.html 引用的脚本和样式少一个，界面就坏一半。返回 (一行说明, 缺少的)。"""
    wd = os.path.join(resource_dir, 'web')
    with open(os.path.join(wd, 'index.html'), encoding='utf-8') as fp:
        page = fp.read()
    refs = re.findall(r'<(?:script|link)\b[^>]*?\b(?:src|href)="([^"?#:]+\.(?:js|css))"', page)
    miss = [r for r in refs if not os.path.isfile(os.path.join(wd, r))]
    return f'web={len(refs)} 个脚本和样式' + (f'，缺少 {miss}' if miss else '，都在'), miss


def bc7():
    """多进程 BC7 编码：结果必须和单进程逐字节一致（子进程在 exe 里能不能起来也一起查了）。返回 (一行说明, 对不对)。
    直接调多进程那条路：encode_image 有显卡时走显卡，内容本来就和处理器编的不同。"""
    from PIL import Image
    from UnityPy.export.Texture2DConverter import image_to_texture2d
    from . import gpubc7, texfit
    probe = Image.frombytes('RGBA', (2048, 2048), bytes((i * 37) & 0xFF for i in range(2048 * 2048 * 4)))
    t0 = time.time()
    try:
        par = texfit._bc7_parallel(probe)
        t1 = time.time()
        same = par == image_to_texture2d(probe, 25)[0]
    finally:
        texfit.shutdown_pool()
    return f'bc7_parallel={"identical" if same else "MISMATCH"} {t1 - t0:.1f}s, gpu={gpubc7.available() or "none"}', same


def _modules():
    pkg = importlib.import_module(__package__)
    names = [m.name for m in pkgutil.walk_packages(pkg.__path__, __package__ + '.', onerror=lambda n: None)
             if m.name.rsplit('.', 1)[-1] not in SKIP]
    if len(names) < 50:
        raise RuntimeError(f'只找到 {len(names)} 个模块')
    for n in names:
        importlib.import_module(n)
    return f'{len(names)} 个模块都能导入'


def _native():
    from . import classic, wwvorbis, xxforge
    miss = [k for k, v in (('xxclaw.dll', xxforge._claw_dll()), ('进化特效', classic._wb_fx_zip()), ('Vorbis', wwvorbis.available()),
                           ('一代背景', classic._classic_bg_zip()), ('一代特效', classic._classic_pfx_zip())) if not v]
    if miss:
        raise RuntimeError('缺少 ' + '、'.join(miss))
    return '原生组件和内置数据都在'


def _images():
    import io
    from PIL import Image
    from . import webpdec
    if getattr(sys, 'frozen', False) and not webpdec.available():
        raise RuntimeError('缺少 libwebp，一代主战者的大图解码会变慢、多占内存')
    b = io.BytesIO()
    Image.new('RGBA', (64, 64), (1, 2, 3, 255)).save(b, 'WEBP')
    b.seek(0)
    if Image.open(b).size != (64, 64):
        raise RuntimeError('WebP 读写不对')
    return 'WebP 读写正常'


def _video():
    from fractions import Fraction
    import av
    cc = av.CodecContext.create('libvpx-vp9', 'w')
    cc.width, cc.height, cc.pix_fmt, cc.time_base = 64, 64, 'yuv420p', Fraction(1, 30)
    f = av.VideoFrame(64, 64, 'yuv420p')
    f.pts = 0
    if not list(cc.encode(f)) + list(cc.encode(None)):
        raise RuntimeError('没有编出内容')
    return f'VP9 编码正常（av {av.__version__}）'


def run(out, resource_dir):
    """逐项检查，结果写进 out。全部通过返回 0，否则 1。"""
    from .version import VERSION
    lines, bad = [f'v{VERSION} python={sys.version.split()[0]} frozen={getattr(sys, "frozen", False)}'], 0

    def web():
        text, miss = web_files(resource_dir)
        if miss:
            raise RuntimeError(text)
        return text

    def tex():
        text, same = bc7()
        if not same:
            raise RuntimeError(text)
        return text
    for what, fn in (('模块', _modules), ('组件', _native), ('网页', web), ('图片', _images), ('视频', _video), ('贴图编码', tex)):
        try:
            lines.append(f'通过  {what}：{fn()}')
        except Exception:
            bad += 1
            lines.append(f'失败  {what}\n{traceback.format_exc()}')
    lines.append('FAIL' if bad else 'OK')
    with open(out, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(lines) + '\n')
    return 1 if bad else 0
