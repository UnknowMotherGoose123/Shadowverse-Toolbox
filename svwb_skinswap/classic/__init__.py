"""初代影之诗（怀旧服）主战者 → 二代。

一代主战者是 Spine 3.8 的 JSON 骨骼，二代用 Spine 4.2 运行库。二代游戏按骨骼文本资源的名字判断格式
（名字里带 ".skel" 按二进制读，否则按 JSON 读，见 il2cpp 的 SkeletonDataAsset.GetSkeletonData），
所以这里把 3.8 的 JSON 转成 4.2 的 JSON，换进目标皮肤的模型包即可。

2026-12-21 拆成子包（原来 7600 多行一个文件）：
  _base.py    版本常量和几个公用小工具。
  spine42.py  Spine 3.8 JSON → 4.2 JSON，图集页名和骨骼文本的读写。
  convert.py  骨骼摆放、动作改成二代的名字、缩放、隐藏背景。
  opp_evolve.py  对手进化：藏起和显示的衔接、结束后回到待机的过渡。
  pack.py     数据包（.svpack）读取、立绘里脸的位置、位置调整的预览和拖动缩放。
  paint.py    写进二代的资源包（骨骼、图集、贴图），图片类资源和各种边框的绘制。
  uma.py      赛马娘（一代 3D 主战者）的待机动作。
  uma_clean.py   赛马娘待机骨骼的清理。
  uma_cutin.py   赛马娘和静态主战者的进化过场。
  atlas.py    图集分区、清理没用到的附件、重新排图。
  fx.py       二代进化特效移植、一代背景骨骼、一代专属进化粒子特效。
  voice.py    语音包改写（事件映射、双形态进化语音、降采样放进原文件）。

外面照旧用 classic.xxx（包括带下划线的内部名字，core.py、测试会用到），这里把各子模块的名字全部导出。
子模块之间互相调用的名字在各自文件末尾导入（到那时函数都已定义，循环导入不出错）；
用 global 重新赋值的模块变量只在定义它的子模块里读写。数据文件按 _base._PKG_DIR（svwb_skinswap 目录）找。
"""
from . import (_base, spine42, convert, opp_evolve, pack, paint, uma, uma_clean, atlas, uma_cutin,  # noqa: F401
               fx, voice)

for _m in (_base, spine42, convert, opp_evolve, pack, paint, uma, uma_clean, atlas, uma_cutin, fx, voice):
    globals().update({_k: _v for _k, _v in vars(_m).items() if not _k.startswith('__')})
del _m
