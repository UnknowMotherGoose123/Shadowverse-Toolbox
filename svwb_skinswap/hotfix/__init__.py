"""卡面异画用的游戏代码补丁（HybridCLR 热更新程序集 View.bytes）。

游戏显示高级异画的人物动画时，按卡牌 ID 拼动画路径 Prefabs/Foil/{卡ID}{0|1}。卡 ID 先经过
CardUtils.ConvertStarterFullArtToNormalFullArt：原逻辑只有初始卡组的卡（卡包 81001/81002）才查 StarterCardIdMapper
换成异画卡 ID（手牌走的 ConvertStarterToCardIdInt 则不看卡包）。补丁把前者改成直接调用后者：查得到映射就换。
原版映射表里全是初始卡组的卡，所以主数据不加映射行时，行为和原版完全一样（补丁留着也无害）；
主数据给普通卡加一行“普通卡 → 异画卡”后，手牌、场上、收藏、卡牌详情都会加载异画的人物动画。

主页插画的语音包按“装备的插画 ID”加载（HomeView.SwitchSpine：LoadSoundBank("dx_home_" + ID)）。另一处补丁让这个 ID
也先经过 ConvertStarterToCardIdInt：主数据给原本没有语音的插画加一行“原插画 → 来源插画”，就会加载来源插画的语音包。
两组补丁分开判断、分开打（只用到其中一种时另一种不改）。

热更新有多份副本（安装包自带 / 游戏下载后拷出的补丁目录），游戏按版本号选一份加载，所以每份都改。
文件前 10 字节异或 0x5A，没有校验。帧率工具的补丁会把整块元数据搬到文件末尾，所以改元数据（方法入口）的那一处
每次都按文件当前生效的元数据定位、还原（_premium_fix_edits），不能只信记录里的偏移。

2026-12-21 拆成子包（原来 3100 多行一个文件）：
  points.py   小汇编器、代码洞分配，异画 / 主页语音 / 暗金框 / 闪卡的补丁点查找。
  foil.py     IL 方法体解析和改写，「普卡显示为官方闪卡」（按场景生效）。
  evo.py      一代主战者进化时卡牌的位置、进化后立绘和表情。
  diag.py     诊断（记录开局被踢的原因）。
  tracker.py  记牌器（只用 Debug.Log 把自己这边的卡组和出牌写进本机的游戏日志）。
  oppo.py     记牌器里对手这边公开的内容：加入手牌的衍生牌、打出和弃掉的牌、手牌张数。
  boost.py    记牌器里自己的魔力增幅次数。
  result.py   战绩：一局的输赢、卡组名。
  ops.py      开场 VS 立绘，以及总入口 apply / revert / repair / status / analyze。

外面照旧用 hotfix.xxx（包括带下划线的内部名字，hotfix_intl、core、测试会用到；缓存键用的包名 svwb_skinswap.hotfix 不变），这里把各子模块的名字全部导出。
子模块之间互相调用的名字在各自文件末尾导入（到那时函数都已定义，循环导入不出错）；
子模块里没有 global 重新赋值的变量，也不读数据文件。
"""
from . import points, foil, evo, diag, tracker, oppo, boost, result, ops  # noqa: F401

for _m in (points, foil, evo, diag, tracker, oppo, boost, result, ops):
    globals().update({_k: _v for _k, _v in vars(_m).items() if not _k.startswith('__')})
del _m
