"""一代主战者（classic 子包）：版本常量和几个公用小工具。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import copy
import os

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # svwb_skinswap 目录（data/ 在这里）


SPINE_VERSION = '4.2.38'
# 生成算法有变化时改 ALGO_VER，让结果缓存失效。改动记录（新的在前）：
#   2027-01-01-2 静态主战者超出大小、改存 DXT5 时补回剪裁开关；混合材质只看主骨骼自己的；结算动作和待机共用数据时不一起改
#   2027-01-01-1 目标没备好的混合材质（滤色、正片叠底）改用普通材质，不再一开战就被踢回标题（fit_blend_modes）
#   2026-12-19-1 进化时不再叠被替换的二代主战者自己的特效（WB_EVO_FX）；2026-12-18-4 进化时头顶（含头发帽子）统一放在离屏幕上沿 15% 处，下半身没画的几位放大到切口出屏，背景底图往下补长
#   -2 扣减 root 原点偏差并按全身居中右侧全景目标重标定 175 位 AUTO_EVO_TUNE，保证放大右移且完整显示全身
#   -1 为缺乏右移放大进化构图的一代主战者自动补齐 evo_tune 平移/缩放，同步补偿 noScale/onlyTranslation/相对变换约束防止骨骼扭曲
#   12-10-3 结算动作首尾 0.35 秒接上待机第一帧（bridge_to_idle，进结算、胜利接循环不再跳）
#   12-10-2 结算失败动作播完不再定格，在最后姿势上叠加待机动作（lose_then_idle）
#   12-10-1 骨骼改写成和原版一样的二进制 .skel（JSON 骨骼在游戏的异步加载里会静默失败，开局「未能正常跳转」）
#   12-09-1 对手进化结尾已经回到待机姿势时不再定住 0.4 秒（萝拉进化完「顿一下」），只差一点网格形变时过渡 0.1 秒
#   12-08-9 洛拉米亚我方进化时人物右移上移（EVO_TUNE）；赛马娘进化背景改回原版进化整帧（不用 192 像素的模糊背景层）；附件区域名按 path→name→附件名取（入场立绘图集精简误删 44 位一代的表情脸，开局「未能正常跳转」）+ 写骨骼前删掉找不到区域的附件 + 有剪裁附件时打开模型的剪裁开关（洛拉米亚进化绿条）
#   12-08-8 区域名两端的空格去掉（洛拉米亚、光辉妖精开局立绘和战斗模型加载失败）
#   12-08-7 称赞/道歉照官方怀旧皮肤对到一代 3/4 号（语音、动作、字幕一起换）
#   12-08-6 二次换算时共用的动作只缩放一次（放在怀旧巴巴洛丝等比例不同的目标上，受伤动作被乘 5 遍、一代巴巴洛丝受击时脸部扭曲）
#   12-08-5 双形态语音：圣辉女剑士进化后表情/投降/胜利改播进化形态台词（语音包加 *_evol 新事件，进化后动作改事件名，数据在 data/classic_evo_voice.zip）
#   12-08-2 圣辉女剑士等带 z_ 动作的一代主战者加进化后版本动作 *_evol（配合 hotfix 进化后立绘补丁）
#   12-08-3 进化后再进化（第 4 次 / 豪华皮肤第 2 次起播 10_extra_a1）也加进化后版本，不再闪回面罩放下
#   12-07：全9赛马娘vcol真修嘴+仅赛马娘进化缩放1.32 + 东海帝皇60fps待机/30fps表情
#   -9 待机帧统一裁切偶数对齐消抖 + 仅赛马娘结算放大底部贴齐
#   -10 头部框被长发撑大时改用脸框摆放（1602 蒂欧涅头被推出头像框）
#   12-08-1 对手进化不再叠成两层（换身体/特写段判断改按实际显示状态，卡缇亚、巴妮等）
#   -4 表情脸也合并进 default 皮肤（放在怀旧皮肤等用 default 的目标上时一代伊莉丝没脸）
ALGO_VER = 'classic-2027.01.01-2'


_JSON_SCALARS = (float, int, str, bool, type(None))


def _jcopy(o):
    """JSON 结构（dict / list / 标量）的深拷贝，比 copy.deepcopy 快几倍（一项一代模型生成里约 3 秒，2026-12-11 提速）。
    骨骼数据都来自 json.loads，没有共享的子对象；遇到别的可变类型退回 copy.deepcopy。"""
    t = type(o)
    if t is dict:
        return {k: v if type(v) in _JSON_SCALARS else _jcopy(v) for k, v in o.items()}
    if t is list:
        return [v if type(v) in _JSON_SCALARS else _jcopy(v) for v in o]
    if t in _JSON_SCALARS:
        return o
    if t is tuple:
        return tuple(_jcopy(v) for v in o)
    return copy.deepcopy(o)


def _par_filter(img, flt, pad):
    """大图按横条分给几个线程做同一个滤镜（Pillow 做滤镜时放开 GIL），条与条之间各多留 pad 行再裁掉，
    结果和整图一次做完全一样（2026-12-11 提速：锐化、模糊是单线程的，一张 6000 多像素的立绘要好几秒）。"""
    from PIL import Image
    from concurrent.futures import ThreadPoolExecutor
    w, h = img.size
    n = min(8, os.cpu_count() or 1, h // 512)
    if n <= 1:
        return img.filter(flt)
    step = max(4 * pad, 256, -(-h // (4 * n)))       # 比线程数多切几条，做完一条就贴上去放掉，不用同时多留一整张
    out = Image.new(img.mode, img.size)

    def one(y0):
        y1 = min(h, y0 + step)
        a, b = max(0, y0 - pad), min(h, y1 + pad)
        out.paste(img.crop((0, a, w, b)).filter(flt).crop((0, y0 - a, w, y1 - a)), (0, y0))
    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(one, range(0, h, step)))
    return out
