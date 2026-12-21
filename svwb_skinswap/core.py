"""影之诗 Worlds Beyond 主战者皮肤替换 —— 核心逻辑。

思路：游戏的资源索引是 Persistent/meta（SQLite），按资源名找到 dat/ 下的缓存文件。
把「来源皮肤 B」的每个资源改写成「目标皮肤 A」的名字（包内容器路径、Wwise 银行/事件 ID、
口型数据名、CAB 名等），然后**原地**写进 A 自己的缓存文件（大小保持完全一致），meta 一字不改。
被改的原文件先备份，还原时原样拷回。字幕在 Master/mastermemory.bytes 中同理处理。
"""
from . import memuse        # 要在 numpy / UnityPy 之前（见 memuse.py）
import base64
import contextlib
import functools
import glob
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import struct
import threading
import time
import warnings

warnings.filterwarnings('ignore')

import UnityPy  # noqa: E402

import math  # noqa: E402

from .crypto import xor_file, checksum  # noqa: E402
from .texfit import repaint_bundle, repaint_bundle_image, shrink_bundle, merge_cabs, has_textures, can_resize, has_bg_texture, shutdown_pool  # noqa: E402
from concurrent.futures import ThreadPoolExecutor, as_completed, wait as wait_futures, FIRST_COMPLETED  # noqa: E402
from concurrent.futures import BrokenExecutor  # noqa: E402  （手机版没有多进程模块，别在开头导入 futures.process）
import threading  # noqa: E402
from .texfit import estimate_lzma_size  # noqa: E402
from . import texfit as _texfit  # noqa: E402
from . import procwatch  # noqa: E402  进程池看门狗
from . import filememo  # noqa: E402  游戏代码补丁按内容缓存
from .master import MasterMemory  # noqa: E402
from . import wwise  # noqa: E402
from . import spine  # noqa: E402
from . import usm  # noqa: E402
from . import hotfix  # noqa: E402
from . import parkpatch  # noqa: E402   乐园小人「无变身套装替换」的代码补丁（Presentation.bytes）
from . import hotfix_intl  # noqa: E402  国际服没有 Hotfix 程序集，异画补丁要打在 GameAssembly.dll 的原生代码上
from . import gamefs  # noqa: E402   游戏目录的读写都经过它（手机版换成走 Shizuku 的实现）
from . import intl  # noqa: E402     国际服：meta 是加密的，先解出一份普通 SQLite 副本再读
from . import classic  # noqa: E402  初代（怀旧服）主战者移植
from . import sleeve1  # noqa: E402  一代卡背
from . import xstyle  # noqa: E402   国际服独有的卡牌风格（data/xstyles.zip）
from . import xxforge  # noqa: E402  语音包要让整个文件的 xxHash64 和资源索引里记的一样，游戏才会用
from . import darkframe  # noqa: E402  暗金卡框：把默认卡框资源换成暗金框的
from . import thirdmod  # noqa: E402   第三方主战者 Mod 自动扫描与读取
from . import stage as stagemod  # noqa: E402   战场背景替换
from . import titlescreen  # noqa: E402   登录界面：固定成某一套 / 换成自己的图

UnityPy.config.FALLBACK_UNITY_VERSION = "2022.3.0f1"

MASTER_NAME = 'Master/mastermemory.bytes'
# 工具自带的各服原版主数据（lzma 压缩，按资源索引里的 xxh64 校验值命名），游戏里那份被别的 Mod 改过时用
NATIVE_MASTER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'native_master')

# 皮肤相关资源（名字里必须同时带有皮肤 ID）
ASSET_PATTERNS = [re.compile(p) for p in (
    r'^Prefabs/LeaderSkin/',
    r'^Battle/Textures/LeaderSkin',
    r'^Battle/Effect/Prefab/(cmn_high_evo|cmn_high_evo_wipe|skn_class)_\d+(_|$)',
    r'^Battle/Timeline/(Evolve_\d+$|Excite_\d+$|skin_class_\d+_)',
    r'^Battle/BattleDungeon/',
    r'^Card/Header/log_leader_\d+$',
    r'^UI/(ClassChar|Deck|LeaderSkinThumbnail|LeaderSkinFrame|BattleLeaderSkinBG|LeaderSkinHologram|'
    r'Shop/ShopLeaderSkinThumbnail|ArtCollection/Textures/LeaderConfront|BattleDungeon|BattlePass)/',
    r'^movie/[^/]+/BattleDungeon/BossSkinMovie_\d+\.usm$',
    r'^Sv2Warchess/(SkillIcon/HeroSkill_|UI/HeroEmblem/)',
    r'^Prefabs/UI/HomeIllustration/hi_\d+$',
    r'^UI/Home/utx_pict_Illustration_\d+$',
    r'^UI/ArtCollection/Textures/BG/bg_artcollection_home_illustration_\d+$',
    r'^sound/(?:Windows|Android)/d/[^/]+/(dx_btl|dx_fesbattle_button|dx_fesbattle_npc|dx_home)_\d+\.pck$',
    r'^sound/(?:Windows|Android)/f/(fx_evo|fx_mt_cl|bg_oneshot_home|bg_oneshot_home02|bg_loop_home)_\d+\.pck$',
)]
ASSET_ANY = re.compile('|'.join(p.pattern for p in ASSET_PATTERNS))
TOKEN_NUM_RE = re.compile(r'(?<!\d)(\d{3,10})(?!\d)')
LABEL_NUM_RE = re.compile(r'\d{3,10}')

# 字幕/名字等文本标签
LABEL_PATTERN = r'^(ET_[A-Za-z0-9]+_|ET_[A-Za-z0-9]+_[A-Za-z0-9]+_|LSPT_[NCI]|HomeIllustMessageText_dx_home_|HomeIllustrationName_){id}(_ENG|_\d+)?$'


CLASS_NAMES = {0: '中立', 1: '精灵', 2: '皇家护卫', 3: '巫师', 4: '龙族', 5: '梦魇', 6: '主教', 7: '超越者', 99: '特殊'}

# 资源分类（预览和界面展示用），按顺序匹配
HOME_ASSET = re.compile(r'^(Prefabs/UI/HomeIllustration/|UI/Home/utx_pict_Illustration_|'
                        r'UI/ArtCollection/Textures/BG/bg_artcollection_home_illustration_|sound/(?:Windows|Android)/d/[^/]+/dx_home_|'
                        r'sound/(?:Windows|Android)/f/(bg_oneshot_home|bg_oneshot_home02|bg_loop_home)_)')
HOME_LABEL = ('HomeIllustMessageText_', 'HomeIllustrationName_')   # 主页台词、主页插画名字：归「主页插画」部分
HOME_PREFAB = 'Prefabs/UI/HomeIllustration/hi_'
HOME_BANK = re.compile(r'^sound/(?:Windows|Android)/d/[^/]+/dx_home_(\d+)\.pck$')    # 主页插画语音包（游戏按插画 ID 加载）

CATEGORIES = [
    ('home', '主页插画', HOME_ASSET),                 # 放最前：主页的图/语音/音效不算进其它分类
    ('model', '主战者模型', re.compile(r'^Prefabs/LeaderSkin/class_')),
    ('vs', '对战立绘', re.compile(r'^(Prefabs/LeaderSkin/vs_|Battle/Textures/LeaderSkinVs)')),
    ('evolve', '进化演出', re.compile(r'^Battle/(Effect/Prefab|Timeline)/')),
    ('evo_point', '进化点插图', re.compile(r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_')),
    ('battle_ui', '战斗界面', re.compile(r'^(UI/LeaderSkinFrame/utx_base_btl_leader_|UI/BattleLeaderSkinBG/|Battle/Textures/LeaderSkin(Low|/Mask))')),
    ('portrait', '头像与卡组', re.compile(r'^(UI/(ClassChar|Deck|LeaderSkinThumbnail|LeaderSkinHologram|Shop|ArtCollection)/|Card/Header/)')),
    ('voice', '语音', re.compile(r'^sound/(?:Windows|Android)/d/')),
    ('sfx', '音效', re.compile(r'^sound/(?:Windows|Android)/f/')),
    ('other', '其他', re.compile(r'.')),
]

# 可以单独选择是否替换的“部分”：资源类别 + 字幕与名字（主数据）
PART_KEYS = [k for k, _, _ in CATEGORIES] + ['subtitle']


SLEEVE_PARTS = ('sleeve',)   # 卡背替换：A、B 是卡背 ID（Sleeve 表），资源是 Sleeve/Materials/sleeve_<ID>_M（整包换，见 _compute）


def sleeve_id_of(name):
    m = re.match(r'^Sleeve/Materials/sleeve_(\d+)_M$', str(name))
    return m.group(1) if m else None


def norm_parts(parts):
    """None / 全选 → None（全部替换）；否则排好序的元组（只保留认识的部分）。卡背方案固定是 ('sleeve',)。"""
    if parts is None:
        return None
    if 'sleeve' in [str(x) for x in parts]:
        return SLEEVE_PARTS
    sel = {str(x) for x in parts} & set(PART_KEYS)
    return None if sel == set(PART_KEYS) else tuple(sorted(sel))


def wants(parts, key):
    return parts is None or key in parts


def swap_list(swaps):
    """[(A, B) 或 (A, B, parts)] → [(A, B, parts)]，去掉 A==B。"""
    out = []
    for s in swaps:
        a, b = str(s[0]), str(s[1])
        if a != b:
            out.append((a, b, norm_parts(s[2] if len(s) > 2 else None)))
    return out


def swap_record(a, b, parts):
    """写进配置/状态文件的形式：全部替换时仍是 [A, B]（兼容旧版）。"""
    return [a, b] if parts is None else [a, b, list(parts)]


# 界面用图片：kind -> [(资源名模板, 最大尺寸或 None)]，按顺序找第一个存在的
def norm_styles(d):
    """卡牌风格设置统一成 {int 卡 ID: int 风格 ID}，方便比较。"""
    out = {}
    for k, v in (d or {}).items():
        try:
            out[int(k)] = int(v)
        except (TypeError, ValueError):
            pass
    return out


def norm_faces(x):
    """卡面互换设置统一成 [[目标卡 ID, 来源卡 ID, 语音也换(bool), 用来源卡的动态异画(bool), 名字也换(bool)], ...]
    （按目标卡排序，同一张目标卡只留第一条）。"""
    out, seen = [], set()
    for p in x or []:
        try:
            a, b = int(p[0]), int(p[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if a == b or a in seen:
            continue
        seen.add(a)
        out.append([a, b, bool(p[2]) if len(p) > 2 else True, bool(p[3]) if len(p) > 3 else False,
                    bool(p[4]) if len(p) > 4 else False])
    return sorted(out)


FOIL_SCENE_LABELS = {'battle': '战斗中', 'deck': '查看与编辑牌组', 'collection': '收藏与卡牌详情'}


def norm_foil_scenes(x):
    """普卡显示为闪卡的生效场景列表：按固定顺序去重保留合法场景 key。"""
    s = set(x or ()) if isinstance(x, (list, tuple, set)) else set()
    return [k for k in hotfix.FOIL_SCENES if k in s]


def norm_custom_cards(d):
    """自定义卡面设置统一成 {str 卡 ID: {'cid': int, 'fit': 'cover'|'contain', 'evoSame': bool,
    'normal': {'file': str, 'sha1': str}, 'evo': {'file': str, 'sha1': str}|None}}。"""
    out = {}
    if not isinstance(d, dict):
        return out
    for k in sorted(d.keys(), key=lambda x: int(x) if str(x).isdigit() else 0):
        v = d.get(k)
        if not isinstance(v, dict):
            continue
        try:
            cid = int(v.get('cid', k))
        except (TypeError, ValueError):
            continue
        norm = v.get('normal')
        if not isinstance(norm, dict) or not norm.get('file') or not norm.get('sha1'):
            continue
        evo = v.get('evo')
        evo_clean = {'file': str(evo['file']), 'sha1': str(evo['sha1'])} if (
            isinstance(evo, dict) and evo.get('file') and evo.get('sha1')) else None
        fit = 'contain' if v.get('fit') == 'contain' else 'cover'
        out[str(cid)] = {
            'cid': cid,
            'fit': fit,
            'evoSame': bool(v.get('evoSame', True)),
            'normal': {'file': str(norm['file']), 'sha1': str(norm['sha1'])},
            'evo': evo_clean,
        }
    return out


def custom_cards_sig(d):
    """返回自定义卡面的不可变比较签名列表，忽略本地路径变化，仅比对配置与图片摘要。"""
    nc = norm_custom_cards(d)
    return [(k, v['fit'], v['evoSame'], v['normal']['sha1'], v['evo']['sha1'] if v['evo'] else '')
            for k, v in nc.items()]


def xstyles_missing_pack(card_style, card_art=(), custom_cards=None):
    """选了国际服联动风格、但因为没有联动风格数据包（或数据包太旧、里面没有这个风格）而不会生效的卡 ID（升序列表）。

    2026-12-11：2.5.4 起数据包要在卡牌风格页单独下载，没下载时替换会悄悄跳过这些卡还报成功，用户以为换上了。
    替换报告、状态栏、顶部提示都按这里的结果提醒。同一张卡选了动态异画/自定义卡面的不算——那是有意以它们为准，
    有没有数据包这张卡都不会写联动风格（和 SkinSwapper.xstyles_effective 的规则一致）。
    只看配置和数据包，不读游戏文件；平台（手机版不提供联动风格）由调用方判断。"""
    art = set()
    for x in card_art or ():
        try:
            art.add(int(x))
        except (TypeError, ValueError):
            pass
    custom = {int(k) for k in norm_custom_cards(custom_cards)}
    out = []
    for cid, sid in norm_styles(card_style).items():
        if xstyle.looks_like_xstyle(sid) and xstyle.get(sid) is None and cid not in art and cid not in custom:
            out.append(cid)
    return sorted(out)


IMAGE_KINDS = {
    'thumb': [('UI/LeaderSkinThumbnail/utx_base_leaderskin_thumbnail_{id}', (342, 370)),
              ('UI/ClassChar/utx_pict_leader_{id}_00', (370, 370))],
    'art': [('UI/ClassChar/utx_pict_leader_{id}_00', None),
            ('Battle/Textures/LeaderSkinVs/vs_{id}_left', None)],
    'icon': [('UI/ClassChar/utx_btn_class_leader_{id}', None),
             ('UI/ClassChar/utx_btn_leader_skin_{id}', (200, 200))],
    'medal': [('UI/ClassChar/utx_btn_leader_skin_{id}', (290, 290))],
    'vs': [('Battle/Textures/LeaderSkinVs/vs_{id}_left', None)],
    'evo': [('UI/LeaderSkinFrame/utx_base_btl_evo_frame_{id}_active', None)],
    'evosuper': [('UI/LeaderSkinFrame/utx_base_btl_evo_frame_{id}_super_active', None)],
    'deck': [('UI/Deck/utx_tex_deck_set_leader_{id}_char', None)],
    'header': [('Card/Header/log_leader_{id}', None)],
    'card': [('Card/Header/log_{id}0', None)],                 # 卡牌在卡组列表里的横条图（普通卡 ID）
    'home': [('UI/Home/utx_pict_Illustration_{id}', (480, 480))],               # 主页插画（插画 ID）
    'cardtex': [('Assets/_Wizard2Resources/Card/Textures/{id}', (300, 300))],   # 卡面贴图（卡面资源 ID）
    # 动态异画的成品卡图（商店卡牌列表的按钮图，带卡框，544×1120）：异画本身是骨骼动画，游戏里没有现成的静态大图，
    # 这张是唯一能直接看出「换成异画后长什么样」的（2026-12-14 卡面异画页「看异画」预览用）。ID 是异画卡面资源号去掉最后一位
    'hpcard': [('UI/Shop/utx_btn_shop_card_list_{id}', (340, 700))],
    'stage': [('UI/BattleStage/utx_pict_stage_{id}', None)],                     # 战场封面（场地 ID）
    'field': [('Battle/Textures/FieldLow/Field{id2}', None)],                    # 战场原背景（低画质预渲染图）
    'sleeve': [('Sleeve/Materials/sleeve_{id}_M', (360, 360)),                  # 卡背（卡背 ID）
               ('Assets/_Wizard2Resources/Sleeve/Textures/sleeve_{id}', (360, 360))],
}


# 主数据里按皮肤 ID 记录立绘摆放参数的表：表名 -> (模式, 跟随的部分)
#   RandomMatchLeaderSkinTransform：匹配/练习/大奖赛等界面摆放的是“对战立绘”（vs_ 图），参数跟着它走
#   HomeIllustrationMaster：主界面看板（hi_ 预制体，归在“其他”）
#   mirror：来源没有专门参数时，原皮肤也去掉（用默认）；copy：只在来源有参数时照抄
TRANSFORM_TABLES = {'RandomMatchLeaderSkinTransform': ('mirror', 'vs'), 'HomeIllustrationMaster': ('copy', 'home')}

# LeaderSkinMaster[6] SkinType：1=豪华进化（带专属边框） 2=只有专属边框 其它=普通。
# 专属边框时，战斗边框/遮罩/进化点框/进化音效库都按 BaseSkinId（为 0 时用自身 ID）加载（反编译 View.dll 确认）
SPECIAL_FRAME_TYPES = (1, 2)
FRAME_TYPE_ONLY = 2
FRAME_ASSET = re.compile(r'^(UI/LeaderSkinFrame/utx_base_btl_(leader|evo_frame)_\d+(_|$)|'
                         r'Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_\d+$)')
FRAME_PARTS = ('battle_ui', 'evo_point')
_UI_TPL_LOCK = threading.Lock()     # SkinSwapper._ui_frame_template（选择界面默认边框模板）在生成线程里求，加锁只求一次

# 替换逻辑的版本：改法变了就加一，已替换过的方案会被提示/自动重新替换
#   2：战斗边框/立绘摆放（只比主数据）
#   3：模型自带的进化时间轴/特效改为并进模型主文件（旧版单独塞进包里，游戏找不到）
#   4：并进来的对象补进模型包的预加载表（v2.1.3 漏了，游戏里时间轴建不起来）
#   5：图片 Sprite 区域/网格跟着来源换；放不下先降分辨率（旧版降颜色精度，卡面出色块）
#   6：卡牌风格和卡面异画同时选时，风格的改动被异画那步覆盖（v2.2.0 的 bug，只比主数据）
#   7：主页插画原本没有语音时借用来源插画的语音包（主数据加映射行，只比主数据）
#   8：卡面异画不再改 FoilType（改了会合成不了没有的卡），改用代码补丁判断高级异画
#   9：暗金卡框不再给纹章/激奏等关联卡补「默认暗金框」（它们不管从哪来都变成暗金框，只比主数据）
#  12：默认主战者（1001～1007）换皮时按来源的关联卡/回归插画 ID 自动替换主页插画，修复同 ID 冲突报错
#  13：支持自定义卡面贴图包替换（Assets/_Wizard2Resources/Card/Textures、MaterialsLow、Header）
#  14：显示成异画的卡，卡牌风格行（CardStyleResource）也指向异画资源（装了风格的卡原来卡面空白，只比主数据）
#  15：显示成异画的卡，初始卡组里的副本（StarterCardIdMapper 映射到它的卡）也一起换（原来没效果，只比主数据）
#  16：暗金卡框补的「没装风格」行只借卡框，卡面用卡自己的（原来没装风格的暗金卡被显示成风格插画，只比主数据）
APPLY_LOGIC = 16          # 2026-12-10 名字/字幕改从原版标签取没有加一：只影响互换、链式换皮，加一会让所有用一代的人都被提示重新替换
# 国际服 LeaderSkinMaster 少一列，2026-12-06 以前按国服下标读写（SkinType/BaseSkinId 错位，改主数据时写错列）。
# 修好后国际服替换过的要重新替换一次（替换总是从原版备份重新生成，重做就对了）；国服不受影响，不用重做。
LSM_COLS_FIX = 1
# 低画质对战开场 2D 立绘（LeaderSkinVsLow）以前不跟着一代「位置调整」走；修好后只提示调过入场立绘位置的人重新替换（2026-12-13）
# 2：低画质时对战里的主战者静态图（LeaderSkinLow）也跟着「战斗头像框」的调整走，只提示调过战斗头像框的人（2026-12-17）
CLASSIC_VSIMG_ADJ = 2


def classic_lowimg_stale(marker, adjust):
    """已替换进游戏的低画质 2D 图是旧算法做的、又调过对应位置（要重新替换一次）：
    marker 是状态里的 classic_vsimg_adj，adjust 是已替换的位置调整 {一代 ID: {'class'/'vs': ...}}。"""
    vals = list((adjust or {}).values())
    return ((marker < 1 and any('vs' in v for v in vals))
            or (marker < 2 and any('class' in v for v in vals)))


MERGE_LOGIC = 4
IMAGE_LOGIC = 5

# 初代回归主战者（1101～1115）在 HomeIllustrationMaster 里的插画 ID（亚里莎..伊昂对应 2001..2008）
CLASSIC_RETURN_HOME = {
    '1101': '2001', '1102': '2002', '1103': '2003', '1104': '2004',
    '1105': '2005', '1115': '2006', '1106': '2007', '1107': '2008',
}


def is_special(row):
    return bool(row) and len(row) > 9 and row[6] in SPECIAL_FRAME_TYPES


def frame_target(ra, rb, parts):
    """原皮肤 ra 按来源 rb 显示时，主数据里 (SkinType, BaseSkinId) 应该是什么；不需要管返回 None。
    - 选了进化演出：照搬来源的类型，并指向来源（豪华进化会连带专属边框）
    - 只选了战斗界面/进化点插图：原皮肤自己没有专属边框而来源有 → 改成“只有专属边框”并指向来源，
      这样边框、遮罩、进化点框都直接用来源的原生资源，进化演出保持原样
      （原皮肤本来就有专属边框时，直接把它自己的边框图片换掉即可，不用改主数据）"""
    if not ra or not rb or len(ra) < 10 or len(rb) < 10:
        return None
    base_b = rb[9] or rb[0]
    base = base_b if base_b != ra[0] else 0
    if wants(parts, 'evolve'):
        return rb[6], base
    if any(wants(parts, k) for k in FRAME_PARTS) and is_special(rb) and not is_special(ra):
        return FRAME_TYPE_ONLY, base
    return None


def frame_native(ra, rb, parts):
    """来源的专属边框类资源（战斗边框/遮罩/进化点框）是否会经 BaseSkinId 直接被原皮肤用上。"""
    t = frame_target(ra, rb, parts)
    return bool(t) and t[0] in SPECIAL_FRAME_TYPES and bool(t[1])

# 图片类资源（用“重绘”写进原皮肤自己的纹理）
IMAGE_PREFIXES = ('UI/', 'Card/', 'Battle/Textures/', 'Battle/BattleDungeon/', 'Sv2Warchess/')

# 对战时按 BaseSkinId 加载的进化特效：改了主数据的 BaseSkinId 后，游戏直接用来源皮肤自己的这些资源
BASE_ID_ASSET = re.compile(r'^(Battle/Effect/Prefab/cmn_high_evo_\d+_\d+|sound/(?:Windows|Android)/f/fx_evo_\d+\.pck)$')


def model_bound(rows, deps, b):
    """来源模型引用的皮肤资源（进化时间轴 Evolve_B、时间轴里生成的特效 skn_class_B_* 等）。
    游戏不按名字加载它们，而是模型里的导演组件直接引用，所以它们算模型的一部分：
    跟着“主战者模型”一起换，并进模型的主文件（原皮肤多半没有位置放，有也常常放不下）。
    返回 (资源名集合, 来源模型名)。"""
    mb = f'Prefabs/LeaderSkin/class_{b}'
    return {d for d in deps.get(mb, ()) if d in rows and d != mb and is_skin_asset(d, b)}, mb


SHARED_MAX = 12 * 1024 * 1024       # 并进来的共享依赖包总大小上限（再大原文件也放不下）


def shared_deps(rows, deps, nb, na, b):
    """来源包 nb 依赖、但目标 na 的依赖清单里没有的共享包（不是皮肤自己的资源，也不是公共的 shader 包）。
    游戏加载资源时按 meta 的依赖表（r）先加载依赖包，用的是目标资源名，所以这些包不会被加载。"""
    if not nb.startswith(('Prefabs/', 'Sleeve/')):
        return []
    have = deps.get(na, set())
    out = sorted(d for d in deps.get(nb, ()) if d in rows and d not in have and d != 'shader'
                 and not is_skin_asset(d, b))
    total = sum(rows[d]['l'] for d in out)
    return out if out and total <= SHARED_MAX else []


def short(name):
    """资源名的最后两段，日志里用（避免同名资源混淆）。"""
    return '/'.join(str(name).split('/')[-2:])


def categorize(name):
    for key, _, pat in CATEGORIES:
        if pat.search(name):
            return key
    return 'other'


@functools.lru_cache(maxsize=2048)
def tok(sid):
    return re.compile(r'(?<!\d)' + re.escape(str(sid)) + r'(?!\d)')


def rep(s, b, a):
    return tok(b).sub(str(a), s)


def is_skin_asset(name, sid):
    return bool(tok(sid).search(name)) and bool(ASSET_ANY.search(name))


# ======================================================================= game paths
def find_persistent(game_dir):
    """接受游戏根目录 / *_Data 目录 / Persistent 目录，返回 Persistent 路径。"""
    game_dir = os.path.abspath(game_dir)
    cands = [game_dir, os.path.join(game_dir, 'Persistent')]
    cands += glob.glob(os.path.join(game_dir, '*_Data', 'Persistent'))
    for c in cands:
        if gamefs.FS.isfile(os.path.join(c, 'meta')) and gamefs.FS.isdir(os.path.join(c, 'dat')):
            return c
    return None


def is_game_proc_name(name, own=''):
    """按进程名判断是不是游戏本体（2026-12-11 从 game_running 拆出来：「现在关闭游戏」也用同一套规则挑要结束的进程）。"""
    low = (name or '').lower()
    if not low:
        return False
    if (own and low == own) or '换皮' in name or '工具' in name or 'skinswap' in low or 'toolbox' in low:
        return False          # 本工具自己（Shadowverse-Toolbox / 旧名“影之诗WB换皮工具”）、独立的“影之诗WB帧率工具”
    if ('制作器' in name or 'mod' in low or 'maker' in low or '导出' in name or '数据' in name
            or 'export' in low or 'dump' in low):
        # 「影之诗数据导出-模拟器版.exe」也一样（2026-12-10 排查工具日志：开着它时提示「检测到游戏正在运行」）
        # 「影之诗Mod制作器.exe」等配套小工具（2026-12-08：开着 Mod 制作器时被当成游戏在运行，
        # 120 帧开关、替换、还原全被拦住，用户以为「PC 的 120 帧功能失效了」）
        return False
    if low.startswith(('unitycrashhandler', 'unicrashreporter', 'crashhunter', 'crashpad', 'werfault')):
        return False          # Unity 崩溃报告/错误上报进程，游戏退出后可能还挂一会儿
    return '影之诗' in name or 'shadowverse' in low


def _proc_names():
    """Windows 现在所有进程的名字，直接问系统。2026-12-18：以前每 4 秒启动一次 tasklist（每次三四百毫秒，杀毒软件还会扫），
    用记牌器时工具一直开着，等于打牌时一直在后台反复起进程。读不到抛 OSError。"""
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('module', w.DWORD),
                    ('threads', w.DWORD), ('parent', w.DWORD), ('pri', w.LONG), ('flags', w.DWORD), ('exe', w.WCHAR * 260)]
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype, k.CreateToolhelp32Snapshot.argtypes = w.HANDLE, [w.DWORD, w.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.CreateToolhelp32Snapshot(0x2, 0)                      # TH32CS_SNAPPROCESS
    if not h or h == w.HANDLE(-1).value:
        raise OSError('读不到进程列表')
    try:
        e, out = Entry(), []
        e.dwSize = ctypes.sizeof(Entry)
        ok = k.Process32FirstW(h, ctypes.byref(e))
        while ok:
            out.append(e.exe)
            ok = k.Process32NextW(h, ctypes.byref(e))
    finally:
        k.CloseHandle(h)
    if not out:
        raise OSError('读不到进程列表')
    return out


def game_running():
    """返回正在运行的游戏进程名，没有则 None。"""
    if os.name == 'nt':
        try:
            import sys
            own = os.path.basename(sys.executable).lower()
            return next((n for n in _proc_names() if is_game_proc_name(n, own)), None)
        except Exception:
            pass                                                # 退回用 tasklist
    try:
        import subprocess
        import sys
        own = os.path.basename(sys.executable).lower()
        out = subprocess.run(['tasklist', '/fo', 'csv', '/nh'], capture_output=True, text=True,
                             encoding='mbcs', errors='ignore', timeout=10,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        for line in out.splitlines():
            parts = [x.strip('"') for x in line.split('","')]
            name = parts[0] if parts else ''
            if is_game_proc_name(name, own):
                return name
    except Exception:
        pass
    return None


_LOADING_RE = re.compile(r'Loading player data from (.+?)[\\/][^\\/]+_Data[\\/]data\.unity3d')


def played_game_dirs():
    """游戏最近实际运行的安装目录 [(时间, 目录, 'cn'|'intl')]，新的在前。
    读 LocalLow 里游戏自己的 Player.log / Player-prev.log 开头那句「Loading player data from …/xxx_Data/data.unity3d」。
    2026-12-16 用户朋友：装了两份国服（D:\\影之诗 和 D:\\szb\\Shadowverse），启动器打开的是后一份，工具扫不到它、
    一直改的是前一份，替换全部没效果。只读，手机版返回 []。"""
    if os.name != 'nt':
        return []
    import glob
    low = os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow')
    logs = [(p, 'cn') for p in glob.glob(os.path.join(glob.escape(low), 'netease', '*', 'Player*.log'))
            if '影之诗' in p or 'shadowverse' in p.lower()]
    logs += [(p, 'intl') for p in glob.glob(os.path.join(glob.escape(low), 'Cygames', 'ShadowverseWB', 'Player*.log'))]
    out = []
    for p, kind in logs:
        try:
            mt = os.path.getmtime(p)
            with open(p, encoding='utf-8', errors='replace') as fp:
                head = fp.read(8192)
        except OSError:
            continue
        m = _LOADING_RE.search(head)
        if m:
            d = os.path.normpath(m.group(1))
            if os.path.isdir(d):
                out.append((mt, d, kind))
    out.sort(reverse=True)
    return out


def same_dir(a, b):
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (TypeError, ValueError):
        return False


def detect_game_dirs():
    """在各个盘的前两层目录里找影之诗（含 *_Data/Persistent/meta 的目录）。"""
    import string
    found = []
    keys = ('shadowverse', '影之诗', 'svwb')
    for letter in string.ascii_uppercase[2:]:
        root = f'{letter}:\\'
        if not os.path.isdir(root):
            continue
        try:
            level1 = [os.path.join(root, d) for d in os.listdir(root)]
        except OSError:
            continue
        cands = []
        for d in level1:
            low = os.path.basename(d).lower()
            if any(k in low for k in keys):
                cands.append(d)
            elif os.path.isdir(d) and low in ('games', 'game', 'program files', 'program files (x86)', 'netease', 'mumu', '游戏'):
                try:
                    cands += [os.path.join(d, x) for x in os.listdir(d) if any(k in x.lower() for k in keys)]
                except OSError:
                    pass
        for c in cands:
            if os.path.isdir(c) and find_persistent(c):
                found.append(os.path.normpath(c))
    # 国际服：Epic 的已装游戏清单里记着安装位置（默认在 C:\Program Files\Epic Games 下，上面的扫描找不到）；Steam 库同理
    for p in _launcher_game_dirs():
        if p not in found and find_persistent(p):
            found.append(p)
    # 游戏日志里记着实际运行过的目录（装在扫不到的深层文件夹里也能认出来，2026-12-16）
    for _t, p, _k in played_game_dirs():
        if not any(same_dir(p, f) for f in found) and find_persistent(p):
            found.append(p)
    return found


def _launcher_game_dirs():
    """Epic / Steam 启动器登记的影之诗安装目录（国际服）。读不到就返回空列表。"""
    out = []
    try:
        import json
        mani = os.path.join(os.environ.get('ProgramData', r'C:\ProgramData'), 'Epic', 'EpicGamesLauncher', 'Data', 'Manifests')
        if os.path.isdir(mani):
            for f in os.listdir(mani):
                if not f.endswith('.item'):
                    continue
                try:
                    with open(os.path.join(mani, f), encoding='utf-8') as fp:
                        j = json.load(fp)
                except Exception:
                    continue
                name = f"{j.get('DisplayName', '')} {j.get('AppName', '')} {j.get('InstallLocation', '')}".lower()
                if 'shadowverse' in name and j.get('InstallLocation'):
                    out.append(os.path.normpath(j['InstallLocation']))
    except Exception:
        pass
    import string
    for letter in string.ascii_uppercase[2:]:
        for sub in (r'Program Files (x86)\Steam', 'SteamLibrary', 'Steam'):
            common = os.path.join(f'{letter}:\\', sub, 'steamapps', 'common')
            try:
                for x in os.listdir(common):
                    if 'shadowverse' in x.lower():
                        out.append(os.path.normpath(os.path.join(common, x)))
            except OSError:
                continue
    return out


# ======================================================================= helpers
def new_hash(content: bytes, salt: str) -> str:
    d = hashlib.sha1(salt.encode() + content).digest()
    return base64.b32encode(d).decode()[:26]


def _rename_raw_name(raw: bytes, new_name: str) -> bytes:
    """Object whose first field is m_Name (string, 4-aligned)."""
    n = struct.unpack_from('<i', raw, 0)[0]
    end = 4 + n
    end += (-end) % 4
    nb = new_name.encode('utf-8')
    head = struct.pack('<i', len(nb)) + nb
    head += b'\x00' * ((-len(head)) % 4)
    return head + raw[end:]


def _split_textasset(raw: bytes):
    """TextAsset 原始数据 → (名字, 内容, 内容之后的剩余字节)。"""
    n = struct.unpack_from('<i', raw, 0)[0]
    p = 4 + n
    p += (-p) % 4
    m = struct.unpack_from('<i', raw, p)[0]
    script = raw[p + 4:p + 4 + m]
    q = p + 4 + m
    q += (-q) % 4
    return raw[4:4 + n].decode('utf-8', 'ignore'), script, raw[q:]


def _join_textasset(name: str, script: bytes, rest: bytes) -> bytes:
    nb = name.encode('utf-8')
    out = struct.pack('<i', len(nb)) + nb
    out += b'\x00' * ((-len(out)) % 4)
    out += struct.pack('<i', len(script)) + script
    out += b'\x00' * ((-len(out)) % 4)
    return out + rest


def rename_spine_strings(skel: bytes, b, a) -> bytes:
    """Spine 二进制骨骼里按皮肤 ID 命名的口型动画（dx_btl_{id}_xx_x_jpn 等）改成目标 ID。
    Spine 字符串是“长度+1（变长整数）+ UTF-8”，改名会改变长度，所以按长度前缀精确改写。"""
    t = tok(b)
    printable = re.compile(rb'[\x21-\x7e]+')
    out = bytearray()
    i = 0
    while True:
        p = skel.find(b'dx_', i)
        if p < 0:
            break
        done = False
        # 字符串可能带前缀（如 “1_JP/dx_btl_1242_01_1_jpn”），向前找长度字节
        for k in range(1, 48):
            q = p - k
            if q < i:
                break
            L = skel[q] - 1
            end = q + 1 + L
            if L <= 0 or L >= 127 or end <= p + 3 or end > len(skel):
                continue
            s = skel[q + 1:end]
            if not printable.fullmatch(s):
                continue
            text = s.decode('ascii')
            if not t.search(text):
                break
            new = rep(text, b, a).encode('ascii')
            if len(new) >= 127:
                break
            out += skel[i:q] + bytes([len(new) + 1]) + new
            i = end
            done = True
            break
        if not done:
            out += skel[i:p + 3]
            i = p + 3
    out += skel[i:]
    return bytes(out)


_CABS_MEMO = {}


def bundle_cabs(data: bytes):
    """资源包里的 CAB 文件名。只取决于包的内容：按内容缓存（内存 + texcache），重新替换时不再整包加载
    （2026-12-11 提速：缓存命中的替换里每个来源包都要加载一遍拿名字，68 次约 1.4 秒）。"""
    key = hashlib.sha1(data).hexdigest()
    hit = _CABS_MEMO.get(key)
    if hit is None:
        raw = _texfit.cache_get(key, '.cab')
        if raw is not None:
            try:
                hit = json.loads(raw.decode('utf-8'))
            except Exception:
                hit = None
    if hit is None:
        env = UnityPy.load(data)
        hit = [k for k in env.file.files.keys() if k.upper().startswith('CAB-') and '.' not in k]
        _texfit.cache_put(key, '.cab', json.dumps(hit).encode('utf-8'))
    if len(_CABS_MEMO) > 4096:
        _CABS_MEMO.clear()
    _CABS_MEMO[key] = hit
    return list(hit)


def rewrite_bundle(data: bytes, b, a, cab_map, keep_voice=False) -> bytes:
    """keep_voice：台词/口型名保持来源的（主页插画借用来源插画的语音包时，事件名要和来源的语音包对得上）。"""
    env = UnityPy.load(data)
    f = env.file
    flags = (int(f.dataflags), int(getattr(f, '_block_info_flags', 3)))
    t = tok(b)
    for obj in env.objects:
        tn = obj.type.name
        if tn == 'AssetBundle':
            tt = obj.read_typetree()
            tt['m_Name'] = rep(tt['m_Name'], b, a)
            if 'm_AssetBundleName' in tt:
                tt['m_AssetBundleName'] = rep(tt['m_AssetBundleName'], b, a)
            tt['m_Container'] = [(rep(k, b, a), v) for k, v in tt['m_Container']]
            obj.save_typetree(tt)
        elif tn == 'TextAsset':
            raw = obj.get_raw_data()
            name, script, rest = _split_textasset(raw)
            if name.startswith('dx_') and t.search(name):   # 口型/台词数据，代码按台词名查找
                if not keep_voice:
                    obj.set_raw_data(_join_textasset(rep(name, b, a), script, rest))
            elif name.endswith('.json') and b'dx_' in script and not keep_voice and name.startswith(('class_', 'vs_')):
                # JSON 骨骼（一代主战者、Mod 制作器做的主战者，阿尼亚 1406 原版也是）：口型/语音事件名同样按皮肤 ID 改
                new_script = re.sub(rb'dx_[A-Za-z0-9_]+', lambda m: rep(m.group(0).decode('ascii'), b, a).encode('ascii'), script)
                if new_script != script:
                    obj.set_raw_data(_join_textasset(name, new_script, rest))
            elif name.endswith('.skel'):
                new_script = script
                if b'dx_' in new_script and not keep_voice:
                    # Spine 骨骼里的口型事件名（游戏按“当前皮肤 ID”拼台词名）
                    new_script = rename_spine_strings(new_script, b, a)
                if name == f'class_{b}.skel':
                    # 对战/进化里游戏按 A 的 ID 写死 Spine 皮肤名（default 或 JP），
                    # B 的嘴只在 JP/US 皮肤里时会整张嘴消失，这里把皮肤结构调成 A 的规则能用的样子
                    try:
                        fitted, _note = spine.fit_language_skins(new_script, a)
                        if fitted is not None:
                            new_script = fitted
                    except Exception:
                        pass
                    # 来源是只在剧情/地城出现的主战者时，骨骼里缺玩家进化、表情、结算用的动作，
                    # 游戏找不到动作时模型直接消失 → 用最接近的已有动作补上同名动作
                    try:
                        filled, _added = spine.add_missing_animations(new_script)
                        if filled is not None:
                            new_script = filled
                    except Exception:
                        pass
                if new_script != script:
                    obj.set_raw_data(_join_textasset(name, new_script, rest))
    raw = f.save(packer='none')
    for old, new in cab_map.items():
        raw = raw.replace(old.encode(), new.encode())
        raw = raw.replace(old.lower().encode(), new.lower().encode())
    env2 = UnityPy.load(raw)
    try:
        return env2.file.save(packer=flags)
    except Exception:
        return env2.file.save(packer='lz4')


def _bank_name(asset_name):
    return os.path.basename(asset_name)[:-4]  # strip .pck


def rewrite_pck(data_b: bytes, name_b, name_a, b, a, data_a=None):
    """把 B 的 Wwise 包改写成 A 的银行 ID，并为 A 的事件名添加别名。返回 (bytes, 统计)。"""
    pk = wwise.Pck(data_b)
    bank_b, bank_a = _bank_name(name_b), _bank_name(name_a)
    new_bank_id = wwise.fnv1(bank_a)
    old_bank_id = wwise.fnv1(bank_b)
    a_events = []
    if data_a:
        try:
            pa = wwise.Pck(data_a)
            for bk in pa.banks:
                a_events += wwise.bank_event_ids(bk['payload'])
        except Exception:
            a_events = []
    stats = {'events': 0, 'mapped': 0, 'fallback': 0}
    for bk in pk.banks:
        ev_b = wwise.bank_event_ids(bk['payload'])
        res_b = wwise.resolve_events(bank_b, str(b), ev_b)          # id -> template
        res_a = wwise.resolve_events(bank_a, str(a), a_events)      # id -> template
        tpl_to_b = {tpl: i for i, tpl in res_b.items()}
        aliases = {}
        for i, tpl in res_b.items():
            aliases[wwise.fnv1(tpl.replace('{id}', str(a)))] = i
        # A 有而 B 没有的台词：用 B 同一句的第 1 个变体顶上
        for i, tpl in res_a.items():
            nid = i
            if nid in aliases:
                continue
            m = re.match(r'(.*_\d+)_\d+$', tpl)
            src = None
            if m:
                for k in range(1, 10):
                    src = tpl_to_b.get(f'{m.group(1)}_{k}')
                    if src:
                        break
            if src:
                aliases[nid] = src
                stats['fallback'] += 1
        # 无法解析名字的事件：数量一致时按顺序一一对应
        un_b = sorted(set(ev_b) - set(res_b))
        un_a = sorted(set(a_events) - set(res_a))
        if un_b and len(un_a) == len(un_b):
            for x, y in zip(un_a, un_b):
                aliases.setdefault(x, y)
        stats['events'] += len(ev_b)
        stats['mapped'] += len(res_b)
        if bk['id'] == old_bank_id or len(pk.banks) == 1:
            bk['id'] = new_bank_id
        bk['payload'] = wwise.rewrite_bank(bk['payload'], bk['id'], aliases)
    # 按用户要求：语音一句都不删。放不下时由调用方完整写入（允许比原文件大）。
    return pk.build(), stats


# ======================================================================= 原地替换（不改 meta）
# 教训：直接改 meta（资源索引）会被游戏发现——游戏拿 meta 条目和服务器清单的数据哈希比对，
# 对不上就整库重建并要求重新下载全部资源。所以这里绝不写 meta：
#   * 只改「目标皮肤 A」已经存在的缓存文件的内容；
#   * 新内容必须和原文件一样大（短了补零，长了改用 LZMA 重压，仍放不下就跳过）；
#   * 每个被改的原文件先完整备份，还原时原样拷回。
BACKUP_DIRNAME = 'backup'


from .usm import Cancelled, _check  # noqa: E402,F401  后台预计算的取消信号


FIT_CACHE_VER = 'fit-2026.12.04-1'      # 处理算法有变化时改这里，让旧缓存失效（12-04：战斗模型补齐缺少的动作）
CLASSIC_WORKERS_MAX = 12                # 一代主战者同时生成几项（电脑版；手机版内存小，一项一项做）。12-11 改子进程后 6→12（用户：允许占满）
CLASSIC_PROCS = os.name == 'nt'         # 一代生成的重活交给子进程（电脑版；手机版本来就一项一项做）
CLASSIC_WORKER_GB = 2.0                 # 每项生成大约占的内存（超分大图、扩色、编码），可用内存不够就少开几个
CLASSIC_HEAVY_MAX = 5                   # 其中最费内存的（战斗模型、对战立绘）最多同时做几个（2026-12-20：内存优先）
ENCODE_WORKERS_MAX = 4                  # 每个大模型最多开几个编码子进程
CLASSIC_HEAVY_GB = 1.7                  # 一个大模型连同编码子进程大约占的内存
CLASSIC_UMA_GB = 2.6                    # 赛马娘（上千帧拼成 8192×12000 的大图）

# ------------------------------------------------------------ 增量替换（2026-12-14）
# 「一键替换」默认只重做设置有变化的那几项（功能组，键和「只替换选中的」一样：skin:A / home:A / sleeve:A /
# customcard:卡 / stage:场地 / stageswap:场地 / cards（卡面类设置和联动风格文件）/ avatar）。
# 防漏改：
#   * 每个写进游戏的文件记下「是哪些组写的」（state.files[h].groups）和「按什么设置生成的」（.sig）。
#     多个组共用的文件（同一个包被几项一起改），只要其中一组变了，所有贡献组一起重做（闭包）；
#     主数据、游戏代码补丁所有组共用，每次都按全部当前设置重算。
#   * 游戏资源索引、工具版本、数据包、各种算法版本号任何一样变了（state.inc.env），整套重做。
#   * 某组上次有「没下载/失败/放不下跳过」的项（结果取决于下载状态），这组每次都重做。
#   * 增量算完、写入之前：这次生成的文件如果也属于没选中的组 → 退回整套；写完后自校验（每个文件的指纹 =
#     它的贡献组按当前设置的签名）对不上也退回整套。
#   * 开始替换就记 inc_dirty，正常写完才清掉：中途出错、游戏中途打开导致写入失败，下次一定整套重做。
INC_VER = 1
# 测试用（tools/check_apply.py 的「去掉防漏改机制」对照）：设成 '1' 时不做闭包、冲突检测和自校验
INC_NO_GUARD_ENV = 'SVWB_INC_NO_GUARD'


IO_WORKERS = 6


def _each(fn, items, least=4):
    """对每一项做 fn，按原来的顺序返回结果。电脑上几个线程同时做（读写、校验、加解密都不占 Python 锁；
    固态硬盘上 620 MB 的还原从 1.6 秒降到 0.3～0.45 秒），手机版逐个做（文件服务一次只处理一个）。
    出错时不再开始新的，等已经开始的做完再抛第一个错误；那时已经做好的结果在 ex.done 里（没做的是 None）。"""
    items, out, err = list(items), [], None
    stop = threading.Event()

    def job(x):
        if stop.is_set():
            return None
        try:
            return (fn(x),)
        except BaseException:
            stop.set()
            raise
    if os.name != 'nt' or len(items) < least:
        calls = (functools.partial(job, x) for x in items)
        pool = None
    else:
        pool = ThreadPoolExecutor(max_workers=min(IO_WORKERS, len(items)))
        calls = [pool.submit(job, x).result for x in items]
    try:
        for c in calls:
            try:
                out.append(c())
            except BaseException as ex:
                out.append(None)
                err = err or ex
    finally:
        if pool:
            pool.shutdown(wait=True)
    if err is not None:
        err.done = [x and x[0] for x in out]
        raise err
    return [x[0] for x in out]


SRC_KEEP = 256 << 20            # 换皮来源文件最多在内存里留这么多，其余的用到时再读（见 _compute）


class NeedFull(Exception):
    """增量替换途中发现不能只重做一部分（共享输出冲突、自校验没过）：退回整套重新替换。"""


class ApplyCancelled(Exception):
    """替换/还原在写游戏文件之前被用户取消：游戏文件和状态记录都和开始前一样（2026-12-21）。"""

    def __init__(self, msg='已取消：还没开始写游戏文件，游戏里什么都没改'):
        super().__init__(msg)


def _inc_guard():
    return os.environ.get(INC_NO_GUARD_ENV) != '1'


def _fstat(p):
    """[文件名, 大小, 修改时间]；不存在给 [名, None]。"""
    if not p:
        return ['', None]
    try:
        st = os.stat(p)
        return [os.path.basename(p), st.st_size, st.st_mtime_ns]
    except OSError:
        return [os.path.basename(p), None]


_CONTENT_SIGS = {}


def _content_sig(p):
    """[文件名, 大小, 内容哈希]；不存在给 [名, None]。随工具自带的数据包用它比，不比修改时间：单文件 exe 每次启动都把它们
    重新解压一遍，修改时间每次都变，重开工具后增量替换一律变成整套重做（2026-12-18 日志「数据包有变化」）。"""
    base = _fstat(p)
    if base[1] is None:
        return base
    k = (os.path.abspath(p), base[1], base[2])
    if k not in _CONTENT_SIGS:
        h = hashlib.sha1()
        try:
            with open(p, 'rb') as fp:
                for block in iter(lambda: fp.read(1 << 20), b''):
                    h.update(block)
        except OSError:
            return [base[0], None]
        _CONTENT_SIGS[k] = h.hexdigest()
    return [base[0], base[1], _CONTENT_SIGS[k]]


def _dir_stat(root):
    """目录里所有文件的 [相对路径, 大小, 修改时间]（排好序）。"""
    out = []
    for dp, _dn, fns in sorted(os.walk(root)):
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            out.append([os.path.relpath(p, root)] + _fstat(p)[1:])
    return out


_META_LOCAL_LOCK = threading.RLock()      # 手机版 local_path 的副本是固定文件名，见 _meta_local


def _code_fp():
    """工具代码的指纹：版本号 + 热更新标识；直接跑源码时加上源码文件的大小和修改时间（开发时改了代码版本号不变）。"""
    import sys as _sys
    from .version import VERSION
    parts = [VERSION]
    try:
        from . import hotpatch
        parts.append(json.dumps(list(hotpatch.running_key()), default=str))
    except Exception:
        parts.append('hotpatch?')
    if not getattr(_sys, 'frozen', False):
        here = os.path.dirname(os.path.abspath(__file__))
        for dp, dn, fns in os.walk(here):          # 递归：子包（classic/、hotfix/ 等，2026-12-21 拆分）里的也算
            dn[:] = sorted(d for d in dn if d not in ('__pycache__', 'data', 'native', 'web'))
            for fn in sorted(fns):
                if fn.endswith('.py'):
                    parts.append(':'.join(map(str, _fstat(os.path.join(dp, fn)))))
    else:
        # 2026-12-14 复核：打包版原来只看版本号 + 构建号，同一个提交带着没提交的改动打出来的 exe 分不出来。
        # 打包时把源码和数据包的内容哈希写进 _build.py（tools/build_exe.py）；在用更新包时再加上更新包里源码的哈希
        try:
            from ._build import SRC_HASH
            parts.append('src:' + str(SRC_HASH))
        except Exception:
            parts.append('src?')
        if os.environ.get('SVWB_PATCH_VERSION'):
            parts.append('patch:' + _patch_src_hash(os.environ.get('SVWB_PATCH_DIR') or ''))
    return hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()


_PATCH_HASH = {}


def _patch_src_hash(sub):
    """正在用的更新包目录里源码和数据的内容哈希（按目录里文件的大小和修改时间缓存）。"""
    try:
        from . import hotpatch
        d = os.path.join(hotpatch.root_dir() or '', sub, 'svwb_skinswap')
    except Exception:
        return '?'
    if not sub or not os.path.isdir(d):
        return '?'
    files = []
    for dp, dn, fns in os.walk(d):
        dn[:] = sorted(x for x in dn if x != '__pycache__')
        for fn in sorted(fns):
            if fn.endswith(('.pyc', '.pyo')):
                continue
            p = os.path.join(dp, fn)
            files.append((os.path.relpath(p, d), *_fstat(p)[1:]))
    key = (d, tuple(files))
    if key not in _PATCH_HASH:
        h = hashlib.sha1()
        for rel, *_st in files:
            h.update(rel.encode('utf-8') + b'\0')
            try:
                with open(os.path.join(d, rel), 'rb') as fp:
                    h.update(hashlib.sha1(fp.read()).digest())
            except OSError:
                h.update(b'?')
        _PATCH_HASH.clear()
        _PATCH_HASH[key] = h.hexdigest()
    return _PATCH_HASH[key]


def _sig_of(x):
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str, ensure_ascii=False).encode('utf-8')).hexdigest()[:20]


class _GroupLog(dict):
    """{哈希: 组}，同时记下每个文件所有写过它的组（contrib），一个文件被几项一起改时都记得。"""

    def __init__(self):
        super().__init__()
        self.contrib = {}

    def __setitem__(self, h, g):
        super().__setitem__(h, g)
        if g:
            self.contrib.setdefault(h, set()).add(g)

    def touch(self, h, g):
        if g:
            self.contrib.setdefault(h, set()).add(g)


# 工具升级后要重做的原因：修了什么、影响哪些设置、不重做会怎样（合并提示用；按原因里的关键字认）
UPGRADE_INFO = (
    ('记牌器让游戏卡顿', '用记牌器时游戏卡顿、记牌内容会被当成错误上报', '记牌器', '继续卡顿、继续上报'),
    ('对战开场 VS 画面', '对战开场 VS 画面显示原版立绘（暂停菜单里却是替换后的）',
     '换了皮肤（选了进化演出/战斗边框）或放了一代主战者', '开场 VS 画面仍然显示原版立绘'),
    ('低画质时一代主战者', '低画质时一代主战者（对战开场立绘、对战里的主战者）不跟着「位置调整」走',
     '调过位置的一代主战者', '低画质时开场立绘、对战里的主战者还在原来的位置'),
    ('一代卡背的生成方式', '动态一代卡背有黑斑、点卡背时游戏可能崩溃', '一代卡背', '一代卡背还是旧的做法'),
    ('国际服读错主战者皮肤数据', '国际服读错主战者皮肤数据', '国际服的换皮和一代主战者',
     '专属边框、豪华进化、一代边框可能出错'),
    ('一代主战者的生成方式', '一代主战者进化时会残留被替换的主战者的特效', '一代主战者', '进化时还会看到原主战者的特效'),
    ('一代主战者数据包已更新', '一代主战者数据包换成了新的', '一代主战者', '游戏里还是旧数据包做的'),
    ('普卡显示为闪卡', '普卡显示为闪卡（战斗中复制出来的卡卡名不是金色、查看与编辑牌组没效果）', '普卡显示为闪卡',
     '那几处还是旧效果'),
    ('游戏代码补丁（一代进化动画', '游戏代码补丁（一代进化动画、开局诊断等）', '一代进化动画、开局诊断',
     '游戏里还是旧版补丁'),
    ('一代进化动画」（进化卡牌放左上角）', '新增「一代进化动画」（进化卡牌放左上角）', '一代主战者、开了一代进化动画的换皮',
     '进化时卡牌还在中间'),
    ('进化后换立绘', '一代主战者进化后换立绘和字幕', '圣辉女剑士这类一代主战者', '进化后还是进化前的样子'),
    ('手机版暂时去掉了国际服联动风格', '手机版暂时去掉了国际服联动风格', '选了联动风格的卡',
     '这些卡面在手机上显示不出来'),
    ('对手进化动画改回游戏原版', '对手进化动画改回游戏原版', '全部换皮', '对手进化还是全屏'),
    ('替换方式', '换皮后名字、字幕可能拿错', '换皮', '名字、字幕可能不对'),
    ('写入更大的文件', '放不下时直接写入更大的文件（画质更好）', '全部替换', '画质还是压缩过的'),
)


def upgrade_info(text):
    """工具升级原因 → {'text', 'fix', 'affects', 'risk'}（认不出的只有 text）。"""
    for key, fix, affects, risk in UPGRADE_INFO:
        if key in text:
            return {'text': text, 'fix': fix, 'affects': affects, 'risk': risk}
    return {'text': text, 'fix': '', 'affects': '', 'risk': ''}


def reason_kind(text):
    """needs_update 的原因归类：'game' 游戏覆盖了替换 / 'upgrade' 工具升级要重做 / 'settings' 设置改了。"""
    t = str(text or '')
    if t.startswith('游戏'):
        return 'game'
    if t.startswith(('工具', '新增了', '手机版暂时去掉', '对手进化动画改回', '一代主战者数据包已更新',
                     '一代主战者进化后换立绘')):
        return 'upgrade'
    return 'settings'


def _free_mem_gb():
    """Windows 可用内存（GB），读不到返回 None。"""
    return memuse.free_gb()


CLASSIC_BG_WORKERS = 4          # 后台提前生成一代主战者时最多同时几项（用户在用电脑，别占满）
CLASSIC_BG_FREE_GB = 4          # 空闲内存少于这么多就不在后台生成


def _classic_bg_workers(n):
    return max(1, min(CLASSIC_BG_WORKERS, (os.cpu_count() or 2) // 4, _classic_workers(n)))


def _classic_workers(n):
    if os.name != 'nt' or n <= 1:
        return 1
    w = min(CLASSIC_WORKERS_MAX, n, max(1, (os.cpu_count() or 2) - 2))      # 子进程真正并行，留两个核给界面和系统
    free = _free_mem_gb()
    if free:
        w = max(1, min(w, int(free // CLASSIC_WORKER_GB)))
    return w


def _classic_gb(job):
    """一代主战者的一项生成大约要多少内存（GB），排队（memuse.gate）用。job 见 _classic_files 的 jobs。"""
    if job[5] not in ('class', 'vs'):
        return 0.3
    return CLASSIC_UMA_GB if str(job[0]) in classic.UMA_IDS else CLASSIC_HEAVY_GB


def _heavy_workers(workers):
    """最费内存的（战斗模型、对战立绘）同时做几个：最多用掉空闲内存的三分之一，别把用户电脑占满。"""
    w = min(workers, CLASSIC_HEAVY_MAX)
    free = _free_mem_gb()
    return max(1, min(w, int(free / 3 / CLASSIC_HEAVY_GB))) if free else w


def _encode_workers(outer):
    """每个生成子进程里还能开几个编码大贴图的子进程：核数和可用内存都按同时在跑的份数平分（每个约 0.15 GB）。
    以前只看核数：12 个子进程各开 2～8 个，内存小的电脑一下被占满，子进程起不来、替换停在 95%（2026-12-18）。"""
    n = max(1, min(ENCODE_WORKERS_MAX, ((os.cpu_count() or 2) - 2) // max(1, outer)))
    free = _free_mem_gb()
    if free:
        n = min(n, max(1, int((free - outer * CLASSIC_WORKER_GB * 0.75) / 0.15 / max(1, outer))))
    return n


def fit_bundle(out, size, name, report, allow_grow, progress=None, k=0, total=1, cancel=None):
    """改写后的包放进 size 字节：先试 LZ4，再试 LZMA，最后按比例缩小纹理。"""
    if len(out) <= size:
        return out + b'\x00' * (size - len(out))
    if allow_grow:
        # 游戏不核对文件大小：直接写入更大的 LZ4 原包（游戏原包都是 LZ4，读得快），不再整包按 LZMA 估算、重压
        # 去凑原文件大小——一项一代战斗模型要多花 5～6 秒（2026-12-11 提速）
        report.append(f'{short(name)}：比原文件大（{len(out) >> 10} KB，原 {size >> 10} KB），'
                      '直接写入更大的文件，画质不降')
        return out
    _check(cancel)
    if progress:
        progress(k, total, f'{short(name)}：来源比原文件大，正在估算压缩后大小')
    try:
        # 多线程分段估算 LZMA 大小（几秒 → 1 秒）；估算放得下才真正压一次，复用同一个 UnityPy 实例
        env = UnityPy.load(out)
        est = estimate_lzma_size(env.file.save(packer='none'))
        base = est
        if est <= size * 1.02:
            if progress:
                progress(k, total, f'{short(name)}：正在压缩')
            lz = env.file.save(packer='lzma')
            if len(lz) <= size:
                return lz + b'\x00' * (size - len(lz))
            base = len(lz)
    except Exception:
        if not allow_grow:
            return None
    if allow_grow:
        # 实验开关：不缩纹理，直接写入更大的文件（原来的 LZ4 版本，游戏读得快）
        report.append(f'{short(name)}：比原文件大（{len(out) >> 10} KB，原 {size >> 10} KB），'
                      '直接写入更大的文件，画质不降')
        return out
    has_bg = has_bg_texture(out)
    if has_bg and size >= base * 0.72:
        _check(cancel)
        if progress:
            progress(k, total, f'{short(name)}：优先压缩背景纹理以保留主体原图')
        try:
            small_bg = shrink_bundle(out, 1.0, bg_scale=0.45)
            cand_bg = small_bg if len(small_bg) <= size else UnityPy.load(small_bg).file.save(packer='lzma')
            if len(cand_bg) <= size:
                report.append(f'{short(name)}：来源比原文件大，已压缩背景（45%），主体纹理保留 100% 原生分辨率')
                return cand_bg + b'\x00' * (size - len(cand_bg))
            base = min(base, len(cand_bg))
        except Exception:
            pass
    scale = min(0.96, math.sqrt(size * (1.02 if has_bg else 0.93) / max(1, base)))
    for attempt in range(6):
        if scale < 0.2:
            break
        _check(cancel)
        bg_s = max(0.25, min(0.35, scale * 0.40)) if has_bg else None
        if progress:
            msg = (f'{short(name)}：主体纹理 {scale:.0%} / 背景 {bg_s:.0%} 并重新编码'
                   if bg_s is not None else f'{short(name)}：纹理缩小到 {scale:.0%} 并重新编码')
            progress(k, total, msg)
        try:
            small = shrink_bundle(out, scale, bg_scale=bg_s)
        except Exception as ex:
            report.append(f'{short(name)} 缩小纹理失败：{ex}')
            return None
        cand = small if len(small) <= size else UnityPy.load(small).file.save(packer='lzma')
        if len(cand) <= size:
            if len(cand) <= size * 0.98 and scale < 0.97:
                up_s = min(0.98, scale * math.sqrt(size / len(cand)) * 0.992)
                if up_s - scale >= 0.01:
                    up_bgs = max(0.25, min(0.35, up_s * 0.40)) if has_bg else None
                    try:
                        up_small = shrink_bundle(out, up_s, bg_scale=up_bgs)
                        up_cand = up_small if len(up_small) <= size else UnityPy.load(up_small).file.save(packer='lzma')
                        if len(up_cand) <= size:
                            scale, bg_s, cand = up_s, up_bgs, up_cand
                    except Exception:
                        pass
            if bg_s is not None:
                report.append(f'{short(name)}：来源比原文件大，主体保留 {scale:.0%} 分辨率（背景压缩到 {bg_s:.0%}）')
            else:
                report.append(f'{short(name)}：来源比原文件大，纹理已缩小到 {scale:.0%}')
            return cand + b'\x00' * (size - len(cand))
        # 按实际大小自适应调整下一轮比例（纹理面积 ∝ scale²）
        scale *= max(0.5, min(0.95, math.sqrt(size / len(cand)) * 0.97))
    report.append(f'{short(name)}：纹理缩到 {scale:.0%} 仍放不下')
    return None

# ------------------------------------------------------------ rescan check


_CHILD_PACKS = {}


def _classic_mk(recipe, na, L, pk):
    """按画法说明拼出图片画笔（子进程里用；主进程传不了临时函数，就传说明 + 算好的模板图）。"""
    if not recipe:
        return classic.image_for(na, L, pk)
    if recipe[0] == 'bg':
        img = recipe[1]
        return lambda tex, w, h: img.resize((w, h))
    if recipe[0] == 'frame':
        return classic.frame_image_for(na, recipe[1])
    if recipe[0] == 'vsimg':
        return classic.image_for(na, L, pk, recipe[1])
    if recipe[0] == 'lowimg':
        return classic.image_for(na, L, pk, class_adjust=recipe[1])
    if recipe[0] in ('medal', 'icon'):
        mk_new = (classic.medal_maker(L, pk, recipe[1] or None, recipe[2]) if recipe[0] == 'medal'
                  else classic.class_icon_maker(L, pk, recipe[2]))
        mk_old = classic.image_for(na, L, pk)

        def mk(tex, w, h):
            im = mk_new(tex, w, h)
            return im if im is not None or mk_old is None else mk_old(tex, w, h)
        return mk
    return classic.image_for(na, L, pk)


class _AnySet:
    """几个取消标记合成一个：有一个按下就算取消。"""
    def __init__(self, *evs):
        self.evs = evs

    def is_set(self):
        return any(e.is_set() for e in self.evs)


def _classic_bg_child():
    """后台提前生成用的子进程：低优先级（它开的编码子进程也跟着低），工具没了就自己退出，不留孤儿进程。"""
    try:
        import ctypes
        k = ctypes.WinDLL('kernel32')
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)          # BELOW_NORMAL_PRIORITY_CLASS
    except Exception:
        pass
    import multiprocessing
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch():
        parent.join()
        if _texfit._pool is not None:
            procwatch.kill(_texfit._pool)
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


def _classic_warm(paths, enc_dir):
    """预热子进程：导入模块、打开一代数据包、设好编码缓存目录（_classic_job 第一次用时就不用再等）。"""
    memuse.cap_process()
    _texfit.POOL_OK = False
    if enc_dir:
        _texfit.set_encode_cache(enc_dir)
    key = tuple(paths)
    if key not in _CHILD_PACKS:
        _CHILD_PACKS[key] = classic.Pack(list(paths))
    return os.getpid()


def _classic_job(t):
    """_classic_job_run，做完马上把内存还回去（2026-12-20）：一个大模型做完后还占着 1～2 GB 没回收的旧数据，
    以前每个子进程都带着它们一直留到替换结束。"""
    heavy = t['kind'] in ('class', 'vs')
    if t.get('child'):
        memuse.cap_process()
    if t.get('child') and not heavy:
        t['bc7'] = 1                                 # 小图不另开编码进程
    try:
        return _classic_job_run(t)
    finally:
        if heavy:
            classic._BLEED_MEMO.clear()
            if t.get('child'):
                _texfit.shutdown_pool()              # 编码进程每个约 80 MB，别空着等下一个大模型
        memuse.done(memuse.STEP if heavy else 4 * len(t.get('data_a') or b''))


def _classic_job_run(t):
    """一代主战者的一项生成，可以在子进程里跑（2026-12-11 提速：线程受 GIL 限制，5 位一代几乎是轮流算的）。
    t：只含可序列化数据的 dict（子进程里按 paths 重新打开数据包）。返回 dict：
    class/vs → {'out': 改写后的包}（定长在主进程做）；image → {'fitted', 'notes', 'img_fail'}；voice → {'fitted', 'notes'}。"""
    if t.get('child'):
        # BC7 大图编码用的进程池：按主进程分到的核数开小池子（t['bc7']；1 = 不开，和以前一样，见 texfit.set_pool_workers）
        _texfit.set_pool_workers(t.get('bc7') or 1)
        if t.get('enc_dir'):
            _texfit.set_encode_cache(t['enc_dir'])
        key = tuple(t['paths'])
        pk = _CHILD_PACKS.get(key)
        if pk is None:
            pk = _CHILD_PACKS[key] = classic.Pack(list(t['paths']))
    else:
        pk = t['pk']
    L = pk.leaders[t['cid']]
    kind, data_a, dst, na, grow = t['kind'], t['data_a'], t['dst'], t['na'], t['grow']
    notes = []
    if kind in ('class', 'vs'):
        out = classic.rewrite_spine_bundle(data_a, kind, L, pk, t['head'], budget=dst['l'] * (4 if grow else 1),
                                           hq=grow, adjust=t['adjust'], evo_voice=t['evo_voice'])
        # 定长（估算 LZMA、必要时缩纹理）也在这里做：以前在主进程里排队，冷生成 9 秒（2026-12-11）
        return {'fitted': fit_bundle(out, dst['l'], na, notes, grow), 'notes': notes}
    if kind == 'image':
        fitted, img_fail = None, False
        mk = t.get('mk') or _classic_mk(t.get('recipe'), na, L, pk)
        for sc, bits in ((1, 0), (0.95, 0), (0.9, 0), (0.85, 0), (0.8, 0), (0.7, 0), (0.6, 0), (0.5, 0),
                         (1, 6), (1, 5), (1, 4), (0.7, 4), (0.5, 3), (0.4, 3), (0.3, 3), (0.25, 2)):
            out = classic.paint_bundle(data_a, mk, bits, sc)
            if out is None:
                img_fail = True
                break
            fitted = fit_size('bundle', out, dst['l'], grow)
            if fitted is not None:
                if len(fitted) > dst['l']:
                    notes.append(f'{short(na)}：比原文件大（{len(fitted) >> 10} KB，原 {dst["l"] >> 10} KB），'
                                 '直接写入更大的文件，画质不降')
                if sc < 1 or bits:
                    notes.append(f'{short(na)}：' + '、'.join(
                        ([f'分辨率降到 {round(sc * 100)}%（显示大小不变）'] if sc < 1 else [])
                        + ([f'颜色精度降到每通道 {bits} 位'] if bits else [])) + '，以放进原文件')
                break
        return {'fitted': fitted, 'notes': notes, 'img_fail': img_fail}
    room = pck_room(dst['l'])
    out = (classic.rewrite_voice_pck(data_a, t['a'], L, pk, log=notes.append, limit=None if grow else room)
           if room or grow else None)
    if room is None and not grow:
        notes.append('语音：这个皮肤的语音包长度没法让游戏的校验通过，保留了二代原语音')
    prow = dst
    if grow and out and room is not None and len(out) <= room and pck_slow(dst['l']):
        prow = dict(dst, l=pck_grow_len(dst['l']))
    elif grow and out and (room is None or len(out) > room):
        prow = dict(dst, l=pck_grow_len(len(out)))
        notes.append(f'语音：比原文件大（{prow["l"] >> 10} KB，原 {dst["l"] >> 10} KB），直接写入更大的文件，音质不降')
    fitted = fit_size('pck', out, prow['l']) if out else None
    if fitted is not None:
        fitted, why = forge_pck(fitted, len(out), prow)
        if fitted is None:
            notes.append(f'语音：{why}，保留了二代原语音')
    return {'fitted': fitted, 'notes': notes}


FIT_CACHE_LIMIT = 3 * 1024 ** 3          # 结果缓存最多占 3GB，超出删最久没用的


def fit_size(kind, plain: bytes, size: int, grow=False):
    """把内容调整到正好 size 字节；放不下返回 None。
    grow（实验开关「允许写入比原文件大的文件」）：资源包放不下时不再返回 None，直接返回原内容（比原文件大，不补零），
    这样不用降分辨率/颜色精度。能放下时照旧补零到原大小，尽量少改文件大小。"""
    if len(plain) > size and kind == 'bundle' and grow:
        return plain                       # 允许写入更大的文件：直接用 LZ4 原包，不再试 LZMA（2026-12-11 提速，同 fit_bundle）
    if len(plain) > size and kind == 'bundle':
        orig = plain
        # 放不下时要整包按 LZMA 重存一遍试试（几十毫秒到一秒），结果只取决于内容和大小：按内容缓存（2026-12-11 提速）
        ckey = hashlib.sha1(f'fit-1|{size}|{int(bool(grow))}|'.encode() + hashlib.sha1(orig).digest()).hexdigest()
        hit = _texfit.cache_get(ckey, '.fit')
        if hit is not None:
            if hit[:1] == b'O':
                return orig
            if hit[:1] == b'N':
                return None
            plain = hit[1:]
        else:
            try:
                env = UnityPy.load(plain)
                plain = env.file.save(packer='lzma')
            except Exception:
                _texfit.cache_put(ckey, '.fit', b'O' if grow else b'N')
                return orig if grow else None
            if len(plain) > size and grow:
                _texfit.cache_put(ckey, '.fit', b'O')
                return orig                    # 用原来的 LZ4 版本：游戏原包都是 LZ4，读得快
            _texfit.cache_put(ckey, '.fit', b'L' + plain if len(plain) <= size else b'N')
    if len(plain) > size and kind == 'master':
        # 主数据放不下时，把最大的几张表重新用高强度 LZ4 压一遍（内容不变，只是压缩率更高），
        # 通常能腾出几百 KB。典型场景：暗金卡框要往 CardStyleResource 里补几百行。
        try:
            mm = MasterMemory(plain)
            for name in sorted(mm.header, key=lambda n: -mm.header[n][1])[:8]:
                mm.set_table(name, mm.table(name), high=True)
                plain = mm.build()
                if len(plain) <= size:
                    break
        except Exception:
            return None
    if len(plain) > size:
        return None
    if kind == 'raw' and len(plain) != size:
        return None                        # 不认识格式的文件（如 CRI 视频）只在大小完全一致时替换
    return plain + b'\x00' * (size - len(plain))


def pck_room(size):
    """大小为 size 的语音包里，内容最多能有多长（后面要留出伪造校验值的 8 字节段）；做不到返回 None。"""
    # 尾部有完整 8 字节段时直接解；没有（长度除以 32 余数不到 8，180 个对战语音包里 40 个）时改最后一个整块、
    # 用 xxclaw.dll 搜索（几秒到几十秒），内容要在那一块之前结束
    return xxforge.room(size)


def pck_slow(size):
    """这个长度的语音包凑校验值只能靠随机搜索（尾部没有能直接解的 8 字节段）：32 核电脑上一个就要 10～30 多秒，核数少的要几分钟，
    期间界面不动，看着像卡死。游戏不核对文件大小，允许加长时改成加长几个字节、直接算出来（2026-12-18）。"""
    return not xxforge.lanes(size)


def pck_grow_len(n):
    """实验开关：语音包放不进原文件时，算一个比内容长、末尾有能直接伪造校验值的 8 字节段的新长度。"""
    L = n + 8
    while True:
        ls = xxforge.lanes(L)
        if ls and ls[-1] >= max(n, 257):
            return L
        L += 1


def forge_pck(plain: bytes, content_len: int, row):
    """语音/音效包（Wwise .pck）写进游戏前：让加密后整个文件的 xxHash64 等于资源索引（meta 的 c 列）里记的值。
    2026-11-30 实测：游戏读 .pck 时会核对这个哈希，对不上整个包都不用（换皮后整包无声，连没改的原版台词也没声音）；
    图片、模型不核对。做法：内容后面是补零区，改补零区里最后一个 8 字节段（xxforge）。
    返回 (伪造后的明文, None) 或 (None, 原因)。文件长度除以 32 余数不到 8、或补零区不够时做不到。"""
    l = row['l']
    if len(plain) != l:
        return None, '大小和原文件不一样'
    enc = xor_file(plain, row['e'])
    try:
        forged = xxforge.forge(enc, row['c'] & ((1 << 64) - 1), max(content_len, 257))
    except xxforge.ForgeError:
        return None, '这个语音包的长度没法让游戏的校验通过'
    if checksum(forged) != row['c']:
        return None, '校验值没对上'
    return xor_file(forged, row['e']), None


def sha1(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def content_name(b: bytes) -> str:
    """游戏缓存文件按内容命名：索引里的名字 h = 文件（加密后）MD5 的 base32 前 26 位。和 h 对不上就是被改过。"""
    import base64
    return base64.b32encode(hashlib.md5(b).digest()).decode()[:26]


# 手机版：卸载工具也不丢的备份放在哪（persist 目录, 存档键）→ 目录；电脑版为 None（备份就在工具数据目录里）
MIRROR = None
MIRROR_STATE = 'state.json'


def _level_log(log):
    """核心模块里有的日志带级别（log(文字, 'warn')），调用方传进来的回调有的只收一个参数
    （2026-12-04：乐园小人的配色提醒带了 'warn'，界面那边的回调只收文字，整个一键替换报 TypeError 中断）。
    包一层：回调收得下级别就传，收不下就只传文字。"""
    import inspect
    try:
        sig = inspect.signature(log)
        two = any(p.kind == p.VAR_POSITIONAL for p in sig.parameters.values()) or len(
            [p for p in sig.parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]) >= 2
    except (TypeError, ValueError):
        two = True

    def out(text, level=None):
        if level is not None and two and log is not print:
            return log(text, level)
        return log(text)
    return out


_META_SNAP_LOCK = threading.Lock()      # 游戏运行时读 meta 副本：多个线程同时第一次读，只复制一次（见 _meta_snapshot）

class SkinSwapper:
    def __init__(self, game_dir, state_dir, log=print):
        self.persist = find_persistent(game_dir)
        if not self.persist:
            raise FileNotFoundError('在该目录下没有找到 Persistent/meta，请选择影之诗的安装目录')
        self.data_dir = os.path.dirname(self.persist)     # …_Data（热更新代码在它下面的 StreamingAssets）
        self.meta = os.path.join(self.persist, 'meta')
        self.dat = os.path.join(self.persist, 'dat')
        self.log = _level_log(log)
        self.state_dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        key = hashlib.md5(self.persist.lower().encode()).hexdigest()[:12]
        self.state_path = os.path.join(state_dir, f'state_{key}.json')
        self.backup_dir = os.path.join(state_dir, BACKUP_DIRNAME, key)
        self.cache_dir = os.path.join(state_dir, 'fitcache')
        _texfit.set_encode_cache(os.path.join(state_dir, 'texcache'))   # 贴图编码结果按内容缓存（和生成算法版本无关）
        self._io_lock = threading.RLock()      # 读写游戏文件互斥：替换/还原 与 后台预计算 不能同时进行
        # 替换中途取消（2026-12-21）：_apply_cancel 是这次替换的取消标记（None = 现在不能取消），
        # _apply_wb 是这次的写入缓冲（None = 还在等后台预计算；False = 嵌在别人的缓冲里，不能取消）
        self._cancel_lock = threading.Lock()
        self._apply_cancel = None
        self._apply_wb = None
        self._meta_cache_lock = threading.Lock()
        self._pre_lock = threading.Lock()
        self._pre = None
        self.card_art = []                      # 卡面换成动态异画的卡（普通卡 ID），见 _rewrite_cards
        self.card_style = {}                    # 卡牌风格：{普通卡 ID: 风格 ID}，见 _rewrite_card_styles
        self.card_quiet = []                    # 卡面异画里关掉入场立绘演出的卡（普通卡 ID），见 _quiet_summons
        self.card_style_keepvoice = []          # 卡牌风格里保留原版语音的卡（普通卡 ID），见 _rewrite_card_styles
        self.card_style_voice = True            # 总开关：风格的语音也一起换；关掉 = 所有风格都保留原版语音
        self.allow_grow = True                  # 放不进原文件时直接写入更大的文件（不降画质），见 fit_size；2026-12-06 用户实测游戏不核对大小
        self.frame_gold_cards = []              # 暗金卡框：要显示官方暗金框的普通卡 ID（逐张选），见 darkframe
        self._gold_rows = 0
        self.card_setfx = []                    # 兑换券专属入场特效：要加上的普通卡 ID（逐张选），见 darkframe.apply_setfx
        self._setfx_rows = 0
        self.foil_scenes = []                   # 普卡显示为闪卡的生效场景（'battle'|'deck'|'collection'）
        self.card_tracker = False               # 记牌器：自己的卡组和牌写进游戏日志（电脑国服，hotfix._tracker_bodies）
        self.diag_battle = False                # 诊断：开局被踢回标题时把被吞掉的异常写进游戏日志（国服，hotfix._diag_bodies）
        self.title_screen = titlescreen.norm_cfg({})   # 登录界面设置（见 titlescreen）；自定义图片的本地路径见 title_image
        self.title_image = ''
        self.names = {}                         # 卡牌改名：{基础卡 ID: 新名字}，见 _rewrite_master
        # 乐园小人：[(槽位, 原来的模型名, 显示成的模型名)]，只改 master 表里对应行的模型名，
        # 让同一个装扮部件直接加载另一个已有模型；见 _rewrite_master / AVATAR_SLOTS
        self.avatar = []
        self.card_faces = []                    # 卡面互换：[[目标卡, 来源卡, 语音也换]]（普通卡 ID），见 _rewrite_card_faces
        self.custom_cards = {}                  # 自定义卡面：{卡 ID: {'cid', 'fit', 'evoSame', 'normal', 'evo'}}
        self.custom_cards_dir = os.path.join(state_dir, 'custom_cards')
        self.stages = {}                        # 战场背景：{场地 ID: {'sid', 'file', 'sha1', 构图}}，见 stage.py
        self.stages_dir = os.path.join(state_dir, 'stages')
        self.stage_swaps = {}                   # 场景互换：{目标场地: {'scene', 'bgm'}}，见 stage.apply_swaps（只改主数据）
        self.mods_dir = os.path.join(state_dir, 'mods')
        self.classic_pack = None                # 一代主战者数据包（classic.Pack），由界面后端设置
        self.sleeve1 = None                     # 一代卡背数据包（sleeve1.SleevePack），由界面后端设置
        self.classic = []                       # 一代主战者：[[目标皮肤 ID, 一代主战者 ID]]，见 _classic_files
        self.classic_frames = True              # 一代主战者要不要连边框一起换（2026-12-04 用户要开关）
        # 每一组单独选：这些目标皮肤上的一代主战者不要边框（2026-12-04 用户：有边框的一代主战者可以选要不要边框）
        self.classic_noframe = set()
        # 一代主战者位置调整：{一代 ID: {'class': {'x','y','s'}, 'vs': {...}}}，只存调过的（2026-12-08 用户：「可以自己调
        # 主战者的入场立绘和主战者头像在框内位置」），见 classic.place_params
        self.classic_adjust = {}
        # 每一组单独选：这些目标皮肤上的一代主战者进化时卡牌照二代原样放中间；其余放左上角（2026-12-05 用户要开关）
        self.classic_evo1 = set()
        self.swap_evo1 = set()      # 二代换皮里打开了「一代进化动画」的目标皮肤（按我装备的那个皮肤编号）
        self.last_stats = {}
        self._stuck = {}                        # 这次没能还原的文件（原版备份丢了又取不回）：记录要留着，见 _revert_files
        self.last_unreverted = 0                # 上次「全部还原」有几个没还原成
        self.mirror_dir = MIRROR(self.persist, key) if MIRROR else None
        self.state = self._load_state()
        self.adopted = 0
        if self.mirror_dir:
            try:
                self.adopted = self._adopt_mirror()
            except Exception as ex:
                self.log(f'读取保留的备份失败：{ex}')

    # ------------------------------------------------------------ 卸载重装也不丢的备份（手机版）
    # 手机版的配置、备份都在 App 自己的目录里，卸载 App 会被系统删掉：新装的 App 不知道游戏文件被改过，
    # 把改过的文件当原版读（皮肤列表出现重复的图），也没法还原。所以每份备份和状态再存一份到
    # 游戏数据目录旁边（MIRROR 给出，经游戏文件的读写通道）：卸载工具不会删它，卸载游戏时跟着删。
    # 备份文件按原文件的名字存，游戏索引里的名字就是原文件内容的 MD5（base32），所以不需要别的记录也能自证是原版。
    def _mirror_put(self, h, data):
        if self.mirror_dir:
            try:
                gamefs.FS.makedirs(self.mirror_dir)
                gamefs.FS.write_atomic(f'{self.mirror_dir}/{h}', data)
            except Exception as ex:
                self.log(f'保留备份失败（{h}）：{ex}')

    def _mirror_drop(self, h):
        if self.mirror_dir:
            try:
                gamefs.FS.remove(f'{self.mirror_dir}/{h}')
            except Exception:
                pass

    def _fill_mirror(self, names):
        """已有备份却没有「卸载保留」副本的（保留功能加上之前建的备份）补一份，免得卸载重装工具后原版丢了
        （2026-12-18 手机体检包：43 个改过的文件只接回 39 份，主数据原版就在丢的里面）。"""
        have = set(names or ())
        n = 0
        for h in list((self.state.get('files') or {})):
            bp = self._backup_path(h)
            if h in have or not self._backup_ok(h, self.state['files'][h]):
                continue
            with open(bp, 'rb') as fp:
                self._mirror_put(h, fp.read())
            n += 1
        if n:
            self.log(f'补存了 {n} 份原版备份的保留副本（卸载重装工具也不会丢）', 'debug')
        return n

    def _adopt_mirror(self):
        """启动时：本地没有记录、但保留的备份还在的改动，接回来（本地补上备份和记录）。返回接回了几个文件。"""
        names = gamefs.FS.listdir(self.mirror_dir)
        self._fill_mirror(names)
        if not names:
            return 0
        if not self.state.get('files') and MIRROR_STATE in names:
            try:
                st = json.loads(gamefs.FS.read(f'{self.mirror_dir}/{MIRROR_STATE}').decode('utf-8'))
                if st.get('engine') == 'inplace':
                    self.state = st
            except Exception:
                pass
        files = self.state.setdefault('files', {})
        by_h = None
        n = 0
        os.makedirs(self.backup_dir, exist_ok=True)
        for h in names:
            if not re.fullmatch(r'[A-Z2-7]{26}', h):
                continue
            mp, p, bp = f'{self.mirror_dir}/{h}', self._path(h), self._backup_path(h)
            if h in files and os.path.exists(bp):
                continue
            if by_h is None:
                try:
                    by_h = {r['h']: (name, r) for name, r in self._rows().items()}
                except Exception:
                    break
            hit = by_h.get(h)
            if not hit:
                continue                              # 索引里已经没有这个资源（游戏更新换掉了），用不上
            name, row = hit
            try:
                cur = gamefs.FS.read(p) if gamefs.FS.getsize(p) >= 0 else None
            except OSError:
                cur = None
            # 原版核对用 _verify：主数据、语音、视频不按内容命名，只能比校验值。以前一律比 content_name，
            # 主数据的保留副本永远被当成「不完整」跳过（2026-12-18 手机体检包：43 个只接回 39 个，主数据原版没接回来）
            if cur is None or self._verify(row, cur):
                if h not in files:
                    self._mirror_drop(h)              # 游戏文件已经是原版（游戏重新下载过）或没了：保留的备份没用了
                continue
            try:
                orig = gamefs.FS.read(mp)
            except OSError:
                continue
            if not self._verify(row, orig):
                continue                              # 备份本身不完整，不能用
            self._write_backup(bp, orig)
            if h not in files:
                files[h] = {'name': name, 'new': sha1(cur)}
            n += 1
        if n:
            self._save_state()
            self.log(f'找回了卸载前保留的 {n} 份原版备份：皮肤列表显示原版，「全部还原」也能把它们还原')
        return n

    def untracked_changes(self, rows=None):
        """被改过、但工具既没有记录也没有备份的皮肤缩略图（多半是卸载了旧版工具）。返回 [(皮肤 ID, 资源名)]。
        只查缩略图（每个皮肤一张，很快）：它们被改过，皮肤列表就会显示错的图。"""
        rows = rows or self._rows()
        tracked = set(self.state.get('files', {}))
        out = []
        for name, r in rows.items():
            m = re.fullmatch(r'UI/LeaderSkinThumbnail/utx_base_leaderskin_thumbnail_(\d+)', name)
            if not m or r['h'] in tracked or not self._file_ok(r):
                continue
            try:
                if content_name(gamefs.FS.read(self._path(r['h']))) != r['h']:
                    out.append((m.group(1), name))
            except OSError:
                pass
        return out

    # ------------------------------------------------------------ state
    def _load_state(self):
        try:
            with open(self.state_path, encoding='utf-8') as fp:
                st = json.load(fp)
        except Exception:
            st = {}
        if st.get('engine') != 'inplace':
            # 旧版（改 meta 的）记录：不再使用，只保留已应用列表为空
            st = {'engine': 'inplace', 'files': {}, 'applied': []}
        return st

    def _save_state(self):
        tmp = self.state_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fp:
            json.dump(self.state, fp, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)
        if self.mirror_dir:
            try:
                gamefs.FS.makedirs(self.mirror_dir)
                gamefs.FS.write_atomic(f'{self.mirror_dir}/{MIRROR_STATE}',
                                       json.dumps(self.state, ensure_ascii=False).encode('utf-8'))
            except Exception as ex:
                self.log(f'保留状态失败：{ex}')

    # ------------------------------------------------------------ io（meta 只读）
    def _path(self, h):
        return os.path.join(self.dat, h[:2], h)

    def _connect(self):
        from pathlib import Path
        meta = self._meta_local()          # 手机版：拷一份到本地再打开；国际服：解出普通 SQLite 副本
        if getattr(self, 'hold_meta', False) and os.path.normcase(os.path.abspath(meta)) == os.path.normcase(os.path.abspath(self.meta)):
            meta = self._meta_snapshot()   # 游戏开着又没有缓存（比如游戏运行中才打开工具）：读一份副本，不在游戏的索引上加锁
        con = sqlite3.connect(Path(meta).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def _rows(self, con=None):
        """meta 的资源表（只读）。按 meta 文件的修改时间/大小缓存，游戏改了 meta 才重新读。"""
        cached = getattr(self, '_rows_cache', None)
        if con is None and cached and getattr(self, 'hold_meta', False):
            return cached[1]            # 游戏开着：不打开 meta（会让游戏同步资源清单失败、把索引清空），见 server._watch_game
        key = gamefs.FS.stat_key(self.meta)
        if con is None and key and cached and cached[0] == key:
            return cached[1]
        own = con is None
        con = con or self._connect()
        try:
            rows = {r['n']: dict(r) for r in con.execute('select i,n,g,l,c,h,k,s,e from a')}
        finally:
            if own:
                con.close()
        if key:
            self._rows_cache = (key, rows)
        return rows

    def _file_ok(self, row):
        n = gamefs.FS.getsize(self._path(row['h']))
        if n == row['l']:
            return True
        rec = self.state.get('files', {}).get(row['h'])
        if rec and rec.get('size') and n == rec['size']:
            return True                                                  # 本工具按实验开关写大的文件
        if n <= 0 or (rec and not rec.get('foreign')):
            return False
        return self._foreign_valid(row, n)                               # 别的 Mod 写进去的、大小不同但完整的文件

    # ---- 别的 Mod 改过的文件（大小和索引对不上，但内容完整）----
    # 游戏不核对文件大小，别的 Mod 工具常常直接写进更大/更小的文件（或者旧版本的主数据），
    # 以前这里一律当成「没下载完」，主数据读不到就整个皮肤列表都出不来。现在先检查内容是否完整：
    # 主数据能完整解析、资源包的 UnityFS 头里记的总大小和文件大小一致，就把它当成现在的底子来用。
    def _foreign_check(self, row, raw):
        """raw 是游戏里（或备份里）那份加密的文件；内容完整就返回解密后的数据，否则 None。"""
        if not raw or len(raw) < 64:
            return None
        if row['n'] == MASTER_NAME:
            try:
                data = xor_file(raw, row['e'])
                mm = MasterMemory(data)
                hdr = mm.header
                if not isinstance(hdr, dict) or len(hdr) < 10:
                    return None
                end = max(off + ln for off, ln in hdr.values())
                if mm.base + end > len(data):
                    return None                                  # 表的位置超出文件：不完整
                mm.table('MasterTextLabel')                      # 试读一张大表，坏文件会在这里出错
                return data
            except Exception:
                return None
        if raw[:4] == b'AKPK' and row['n'].lower().endswith('.pck'):
            try:
                data = xor_file(raw, row['e'])
                hdr_sz, _, lang_sz, bank_sz, snd_sz, ext_sz = struct.unpack_from('<6I', data, 4)
                off = 28 + lang_sz
                if off + bank_sz + snd_sz + ext_sz > len(data):
                    return None
                for tbl_sz, idsz in ((bank_sz, 4), (snd_sz, 4), (ext_sz, 8)):
                    if tbl_sz < 4:
                        off += tbl_sz
                        continue
                    cnt = struct.unpack_from('<I', data, off)[0]
                    if 4 + cnt * (idsz + 16) > tbl_sz:
                        return None
                    p_lut = off + 4
                    for _ in range(cnt):
                        if idsz == 8:
                            _, blk, sz, start, _ = struct.unpack_from('<QIIII', data, p_lut)
                        else:
                            _, blk, sz, start, _ = struct.unpack_from('<IIIII', data, p_lut)
                        p_lut += idsz + 16
                        end_off = (start * blk if blk > 0 else start) + sz
                        if end_off > len(data):
                            return None
                    off += tbl_sz
                pk = wwise.Pck(data)
                if (pk.banks or pk.sounds) and all(len(b['payload']) >= 8 and b['payload'][:4] == b'BKHD' for b in pk.banks):
                    return data
            except Exception:
                return None
            return None
        if raw[:4] == b'CRID' and row['n'].lower().endswith('.usm'):
            try:
                sz0 = struct.unpack_from('>I', raw, 4)[0]
                return xor_file(raw, row['e']) if 8 + sz0 <= len(raw) else None
            except Exception:
                return None
        if raw[:8] != b'UnityFS\0':
            return None
        try:
            i = raw.index(b'\0', 12) + 1                           # 跳过版本号后面的两个字符串
            i = raw.index(b'\0', i) + 1
            total = struct.unpack('>q', raw[i:i + 8])[0]
        except (ValueError, struct.error):
            return None
        return xor_file(raw, row['e']) if total == len(raw) else None

    def _foreign_valid(self, row, size):
        key = (row['h'], size)
        cache = self.__dict__.setdefault('_foreign_cache', {})
        if key not in cache:
            try:
                raw = gamefs.FS.read(self._path(row['h']))
                cache[key] = len(raw) == size and self._foreign_check(row, raw) is not None
            except OSError:
                cache[key] = False
            if cache[key]:
                self._foreign_note(row)
        return cache[key]

    def _foreign_note(self, row):
        seen = self.__dict__.setdefault('_foreign_seen', set())
        if row['h'] in seen or row['n'] == MASTER_NAME:       # 主数据的提示在服务端（顶部提示条）
            return
        seen.add(row['h'])
        if len(seen) <= 3:
            self.log(f'资源 {row["n"]} 被别的 Mod 改过（大小和索引不同，但内容完整），按现在这份当作原版。', 'debug')

    def grown_status(self):
        """实验开关写入的更大文件现在的情况：(还在的个数, [被换回原版/被删的资源名])。
        游戏要是核对文件大小，会把它们当坏文件重新下载，这里就能看出来。"""
        kept, lost = 0, []
        for h, rec in (self.state.get('files') or {}).items():
            if not rec.get('size'):
                continue
            p = self._path(h)
            n = gamefs.FS.getsize(p)
            same = False
            if n == rec['size']:
                try:
                    same = sha1(gamefs.FS.read(p)) == rec.get('new')
                except OSError:
                    pass
            if same:
                kept += 1
            else:
                lost.append(rec.get('name') or h)
        return kept, lost

    def _backup_path(self, h):
        return os.path.join(self.backup_dir, h)

    @staticmethod
    def _write_backup(bp, raw):
        """先写临时文件再改名：中途失败（磁盘满、被强制结束）不会留下半截的备份。"""
        tmp = bp + f'.{threading.get_ident()}.tmp'
        try:
            os.makedirs(os.path.dirname(bp), exist_ok=True)
            with open(tmp, 'wb') as fp:
                fp.write(raw)
            os.replace(tmp, bp)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def _backup_ok(self, h, rec=None):
        """备份在不在、完不完整。2026-12-19 审查复现：以前备份直接往正式文件里拷，C 盘满时留下半截，下次替换当成原版用，
        「全部还原」就把半截写回游戏。比索引记的小、又不是完整的 Mod 文件，就是半截的。"""
        bp = self._backup_path(h)
        try:
            n = os.path.getsize(bp)
        except OSError:
            return False
        if rec and rec.get('foreign'):
            return n > 0                              # 底子是别的 Mod 改过的：大小本来就和索引不一样
        try:
            row = self._rows().get((rec or {}).get('name'))
        except Exception:
            row = None
        if not row or row['h'] != h or n >= row['l']:
            return n > 0                              # 索引里已经没有这个资源了，没法核对
        with open(bp, 'rb') as fp:
            return self._foreign_check(row, fp.read()) is not None

    def _make_backup(self, h, name, row, p):
        """写游戏文件之前备份好原文件。返回底子是不是别的 Mod 改过的（大小和索引不一样）。
        已经有备份、却没有记录（上次替换中途断了）：核对是完整的才用，不然重新备份。"""
        bp, size = self._backup_path(h), (row or {}).get('l', -1)
        if os.path.exists(bp):
            with open(bp, 'rb') as fp:
                old = fp.read()
            if not row or self._verify(row, old) or len(old) >= size or self._foreign_check(row, old) is not None:
                return len(old) != size
            self.log(f'{name} 以前留下的备份不完整（{len(old)} / {size} 字节），重新备份', 'warn')
        raw = gamefs.FS.read(p)
        if row and os.path.exists(bp) and not self._verify(row, raw):
            raw = self._fetch_original(row) or raw    # 那次断掉时可能已经写过游戏文件：先取官方原版
        self._write_backup(bp, raw)
        self._mirror_put(h, raw)
        return len(raw) != size

    # ---- 原版资源 ----
    # 别的 Mod 工具常常直接改游戏缓存里的文件（主数据、主战者立绘、模型、语音……），游戏不核对，
    # 工具读到的「原版」就成了 Mod 的内容：皮肤列表缺原版主战者、图是 Mod 的，替换也以 Mod 为底子。
    # 资源索引（meta）里每个文件都记着内容哈希（文件名 h）和 xxh64 校验值（c 列），读原版时先核对，
    # 对不上就依次找：工具缓存过的原版 → 工具自带的原版主数据 → 从官方资源服务器下载（remote.py），
    # 核对无误才用。都拿不到时才退回读现有的那份（以前的做法）。
    @staticmethod
    def _verify(row, raw):
        """raw（加密的原样文件）是不是索引里记的原版。"""
        if raw is None or len(raw) != row['l']:
            return False
        if row['n'] != MASTER_NAME and content_name(raw) == row['h']:
            return True                       # 大多数资源按内容 MD5 命名，比算 xxh64 快
        return checksum(raw) == row['c']      # 语音、视频、主数据不按内容命名，用校验值

    def _orig_cache_path(self, h):
        return os.path.join(self.state_dir, 'orig_cache', h)

    def _platform(self):
        return 'Android' if '/android/data/' in self.persist.replace('\\', '/').lower() else 'Windows'

    def _fetch_original(self, row):
        """本地没有可信原版时：缓存 → 自带主数据 → 官方服务器。返回加密的原样文件或 None。"""
        h = row['h']
        cp = self._orig_cache_path(h)
        try:
            if os.path.getsize(cp) == row['l']:
                with open(cp, 'rb') as fp:
                    return fp.read()
        except OSError:
            pass
        raw = None
        if row['n'] == MASTER_NAME:
            bundled = os.path.join(NATIVE_MASTER_DIR, f'{row["c"] & 0xFFFFFFFFFFFFFFFF:016x}.xz')
            if os.path.exists(bundled):
                try:
                    import lzma
                    raw = lzma.decompress(open(bundled, 'rb').read())
                except Exception:
                    raw = None
                if not self._verify(row, raw):
                    raw = None
        if raw is None and not self.is_intl():
            fails = self.__dict__.setdefault('_fetch_fails', {})
            if time.time() - fails.get(h, 0) < 600:       # 刚下载失败过（没网等）：十分钟内不再试
                return None
            from . import remote
            raw = remote.download(os.path.join(self.state_dir, 'remote'), self._platform(), h, row['l'])
            if not self._verify(row, raw):
                fails[h] = time.time()
                if not self.__dict__.get('_fetch_fail_said'):
                    self._fetch_fail_said = True
                    self.log(f'从官方资源服务器取 {row["n"]} 的原版失败（没联网或服务器拒绝），这个文件没法读取', 'warn')
                return None
        if raw is None:
            return None
        try:
            os.makedirs(os.path.dirname(cp), exist_ok=True)
            tmp = cp + f'.{threading.get_ident()}.tmp'
            with open(tmp, 'wb') as fp:
                fp.write(raw)
            os.replace(tmp, cp)
        except OSError:
            pass
        return raw

    # ---- 别的 Mod 改过的主战者：启动时检查，一键写回官方原版 ----
    def foreign_scan(self, rows=None):
        """被别的 Mod（不是本工具）改过的主战者资源和主数据：[(h, 资源名, 皮肤 ID 或 '')]。
        逐个按内容哈希 / 校验值核对，结果按 (文件修改时间, 大小) 缓存在 verify_cache.json，
        以后启动只核对变过的文件（电脑上第一次全量约 3.7GB、十来秒；手机第一次会慢一些）。"""
        rows = rows or self._rows()
        tracked = self.state.get('files', {})
        by_id, _ = self._asset_index(rows)
        targets = [(n, sid) for sid, ns in by_id.items() for n in ns] + [(MASTER_NAME, '')]
        cpath = os.path.join(self.state_dir, f'verify_cache_{os.path.basename(self.backup_dir)}.json')
        try:
            with open(cpath, encoding='utf-8') as fp:
                cache = json.load(fp)
        except Exception:
            cache = {}
        out, seen, changed = [], set(), False
        for name, sid in targets:
            r = rows.get(name)
            if not r or r['h'] in tracked or r['h'] in seen:
                continue
            seen.add(r['h'])
            p = self._path(r['h'])
            key = gamefs.FS.stat_key(p)
            if not key:
                continue
            c = cache.get(r['h'])
            if c and c[0] == key[0] and c[1] == key[1]:
                ok = c[2]
            else:
                try:
                    ok = self._verify(r, gamefs.FS.read(p))
                except OSError:
                    continue
                cache[r['h']] = [key[0], key[1], ok]
                changed = True
            if not ok:
                out.append((r['h'], name, sid))
        if changed:
            try:
                tmp = cpath + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as fp:
                    json.dump(cache, fp)
                os.replace(tmp, cpath)
            except OSError:
                pass
        return out

    def restore_foreign(self, items=None, progress=None):
        """把别的 Mod 改过的文件换回官方原版（核对无误才写）。返回 (写回个数, [失败的资源名])。
        本工具自己改过的文件不在这里处理（那些由「全部还原」负责）。"""
        if self.is_intl():
            return 0, []                       # 国际服下载不到原版
        self.stop_classic_bg()
        with self._io_lock:
            rows = self._rows()
            items = self.foreign_scan(rows) if items is None else items
            done, fail = 0, []
            for i, (h, name, _sid) in enumerate(items):
                if progress:
                    progress(i, len(items), f'还原原版：{name}')
                r = rows.get(name)
                if not r or r['h'] != h or h in self.state.get('files', {}):
                    continue
                raw = self._fetch_original(r)
                if raw is None:
                    fail.append(name)
                    continue
                gamefs.FS.write_atomic(self._path(h), raw)
                done += 1
                try:
                    os.remove(self._orig_cache_path(h))      # 游戏里已经是原版了，缓存的那份不用留
                except OSError:
                    pass
            if progress:
                progress(len(items), len(items), '完成')
            for k in ('_master_cache', '_labels_cache', '_stale_cache', '_foreign_cache', '_foreign_seen',
                      '_foreign_files_seen', '_foreign_master_said', '_rows_cache', '_asset_idx_cache'):
                self.__dict__.pop(k, None)
            return done, fail

    # ---- 本工具在别的数据目录里做的替换（2026-12-11）----
    # 便携版（exe 旁边的 data）和安装版（%LOCALAPPDATA%\SVWBSkinSwap）各用一份数据、或数据目录被清掉时，
    # 当前目录里没有之前的替换记录，foreign_scan 就把本工具自己写的文件当成「别的 Mod」。
    # 这里到用过的其它数据目录里找：同一份状态文件记着这个哈希、记录的写入后 sha1 和游戏里现在的一样、备份也在，
    # 就是本工具在那边做的替换，可以把记录和备份导入当前目录（之后照常还原/替换）。
    @staticmethod
    def _load_json(path):
        try:
            with open(path, encoding='utf-8') as fp:
                return json.load(fp)
        except Exception:
            return None

    def _game_matches(self, h, rec, memo):
        """游戏里这个文件还是记录里写进去的那份吗。先比（修改时间, 大小），对不上再读文件算 sha1；按哈希记住结果。"""
        want = rec.get('new')
        if not want:
            return False
        st = rec.get('stat')
        p = self._path(h)
        try:
            if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                return True
            if h not in memo:
                memo[h] = sha1(gamefs.FS.read(p)) if gamefs.FS.getsize(p) >= 0 else None
            return memo[h] == want
        except OSError:
            return False

    def elsewhere_scan(self, dirs, found):
        """found（foreign_scan 的结果）里哪些是本工具在别的数据目录 dirs 里做的替换。
        返回对上最多的那一份：{'dir', 'state', 'key', 'hs': [对上的哈希]}；一个都对不上返回 None。
        只读：不写任何目录。"""
        want = {h for h, _n, _s in found}
        if not want or not dirs:
            return None
        memo, best = {}, None
        for d in dirs:
            try:
                names = sorted(n for n in os.listdir(d) if re.fullmatch(r'state_[0-9a-f]{12}\.json', n))
            except OSError:
                continue
            # 同一个游戏的状态文件名一样（state_<游戏目录的哈希>.json），排在前面；游戏搬过家时别的状态文件也查
            names.sort(key=lambda n: n != os.path.basename(self.state_path))
            for n in names:
                st = self._load_json(os.path.join(d, n))
                files = (st or {}).get('files') if isinstance(st, dict) and st.get('engine') == 'inplace' else None
                if not isinstance(files, dict):
                    continue
                key = n[len('state_'):-len('.json')]
                bdir = os.path.join(d, BACKUP_DIRNAME, key)
                hs = [h for h in want if isinstance(files.get(h), dict)
                      and os.path.isfile(os.path.join(bdir, h))
                      and self._game_matches(h, files[h], memo)]
                if hs and (best is None or len(hs) > len(best['hs'])):
                    best = {'dir': d, 'state': os.path.join(d, n), 'key': key, 'hs': sorted(hs)}
        return best

    def elsewhere_plan(self, src_state, src_key):
        """导入那份状态时要拷的记录：[(哈希, 记录, 源备份路径, 大小)]。
        不只拷 foreign_scan 扫到的主战者文件：那边的卡面、语音等替换同样还在游戏里，只导一部分的话「全部还原」会漏掉。
        条件和 elsewhere_scan 一样（游戏里还是那边写的那份、备份在），当前目录已经有记录的不动。"""
        st = self._load_json(src_state) or {}
        files = st.get('files') if isinstance(st.get('files'), dict) else {}
        bdir = os.path.join(os.path.dirname(src_state), BACKUP_DIRNAME, src_key)
        mine = self.state.get('files', {})
        memo, out = {}, []
        for h, rec in files.items():
            if h in mine or not isinstance(rec, dict) or not re.fullmatch(r'[A-Za-z0-9_\-]+', h):
                continue
            bp = os.path.join(bdir, h)
            try:
                size = os.path.getsize(bp)
            except OSError:
                continue
            if self._game_matches(h, rec, memo):
                out.append((h, rec, bp, size))
        return st, out

    def import_elsewhere(self, src_state, src_key, progress=None, free_bytes=None):
        """把别的数据目录里那份状态的替换记录和备份复制到当前数据目录。返回导入的文件数。
        备份先拷成临时文件、全部成功再改名，最后才写状态；中途失败就删掉拷了的、恢复原来的，当前状态不变。
        free_bytes 只给测试用（模拟磁盘空间）。"""
        if os.path.normcase(os.path.abspath(os.path.dirname(src_state))) == \
                os.path.normcase(os.path.abspath(self.state_dir)):
            raise RuntimeError('那份替换记录就在当前数据目录里，不用导入')
        self.stop_classic_bg()
        with self._io_lock:
            src, items = self.elsewhere_plan(src_state, src_key)
            # 给界面写总结用：already = 那边的记录里当前已经有的文件数；hotfix_* = 游戏代码补丁记录合并了几条、跳过几条
            self.last_import = {'n': len(items), 'already': 0, 'hotfix_merged': 0, 'hotfix_skipped': 0}
            if not items:
                sf = src.get('files') if isinstance(src.get('files'), dict) else {}
                mine = self.state.get('files', {})
                self.last_import['already'] = sum(1 for h in sf if h in mine)
                if self.last_import['already'] and self._merge_hotfix(src):
                    self._save_state()      # 以前导入时没接代码补丁记录的，再点一次能补上
                return 0
            total = sum(x[3] for x in items)
            os.makedirs(self.backup_dir, exist_ok=True)
            free = shutil.disk_usage(self.backup_dir).free if free_bytes is None else free_bytes
            need = total + 200 * 2 ** 20                      # 留 200MB 余量，别把盘塞满
            if free < need:
                raise RuntimeError(f'数据目录所在的盘空间不够：备份要 {total / 2 ** 20:.0f} MB，'
                                   f'剩 {free / 2 ** 20:.0f} MB。清出空间后再导入')
            mb = max(1, int(total / 2 ** 20 + 0.999))
            done_b, tmps, olds, placed = 0, [], [], []
            old_state = json.loads(json.dumps(self.state))
            try:
                for i, (h, rec, sp, size) in enumerate(items):
                    tmp = self._backup_path(h) + '.import.tmp'
                    tmps.append(tmp)
                    with open(sp, 'rb') as fi, open(tmp, 'wb') as fo:
                        while True:
                            chunk = fi.read(4 * 2 ** 20)
                            if not chunk:
                                break
                            fo.write(chunk)
                            done_b += len(chunk)
                            if progress:
                                progress(min(mb, int(done_b / 2 ** 20)), mb,
                                         f'导入备份 {i + 1}/{len(items)}：{rec.get("name") or h}')
                    if os.path.getsize(tmp) != size:
                        raise OSError(f'复制 {rec.get("name") or h} 的备份不完整')
                for h, *_x in items:
                    bp = self._backup_path(h)
                    if os.path.exists(bp):                     # 没有记录的旧备份：先挪开，失败时放回
                        os.replace(bp, bp + '.import.old')
                        olds.append(bp)
                    os.replace(bp + '.import.tmp', bp)
                    placed.append(bp)
                files = self.state.setdefault('files', {})
                if not files and not self.state.get('hotfix'):
                    # 当前目录什么都没替换过：那边的其它记录（方案、游戏代码补丁等）一起接过来，「全部还原」才能连代码补丁一起还原。
                    # 指纹（fp）不要：它按那边的配置算，留着会让下次替换误以为什么都不用做
                    for k, v in src.items():
                        if k not in ('files', 'fp'):
                            self.state[k] = v
                    files = self.state.setdefault('files', {})
                    src_hf = src.get('hotfix')
                    self.last_import['hotfix_merged'] = len(src_hf) if isinstance(src_hf, dict) else 0
                else:
                    # 2026-12-11 复核：当前目录已经替换过（常见：换了目录后以为是别人的 Mod，照样点了「一键替换」），
                    # 以前就不接那边的代码补丁记录，「全部还原」撤不掉那边打的补丁，和「之后可以照常还原」对不上。
                    # 现在按文件合并：那边有、当前没有的接过来；同一个文件两边都有记录的不动（记录的偏移各算各的，混不得）
                    self._merge_hotfix(src)
                for h, rec, _sp, _sz in items:
                    files[h] = rec
                self._save_state()
            except BaseException:
                # 回滚：状态文件是先写临时文件再改名的，写失败时磁盘上还是旧的，只需把内存里的换回来；
                # 拷进来的备份删掉（这些哈希原来都没有记录），挪开的旧备份放回去
                self.state = old_state
                for p in tmps + placed:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                for bp in olds:
                    try:
                        os.replace(bp + '.import.old', bp)
                    except OSError:
                        pass
                raise
            for bp in olds:
                try:
                    os.remove(bp + '.import.old')
                except OSError:
                    pass
            if self.mirror_dir:                                # 手机版：卸载也不丢的那份备份一起补上
                for h, *_x in items:
                    if gamefs.FS.getsize(f'{self.mirror_dir}/{h}') < 0:
                        with open(self._backup_path(h), 'rb') as fp:
                            self._mirror_put(h, fp.read())
            if progress:
                progress(mb, mb, '完成')
            for k in ('_master_cache', '_labels_cache', '_stale_cache', '_foreign_cache', '_foreign_seen',
                      '_foreign_files_seen', '_foreign_master_said', '_rows_cache', '_asset_idx_cache'):
                self.__dict__.pop(k, None)
            return len(items)

    def _merge_hotfix(self, src):
        """把那份状态里当前没有的游戏代码补丁记录（按文件路径）合并进 self.state['hotfix']，返回合并的条数。
        还原时会先核对游戏文件里还是补丁后的字节（hotfix.revert），过时的记录不会误改文件。"""
        src_hf = src.get('hotfix') if isinstance(src.get('hotfix'), dict) else {}
        cur = self.state.get('hotfix') if isinstance(self.state.get('hotfix'), dict) else {}
        add = {k: v for k, v in src_hf.items() if k not in cur}
        info = getattr(self, 'last_import', None)
        if isinstance(info, dict):
            info['hotfix_merged'] = len(add)
            info['hotfix_skipped'] = sum(1 for k, v in src_hf.items() if k in cur and cur[k] != v)
        if add:
            self.state['hotfix'] = dict(cur, **add)
        return len(add)

    def _read_orig(self, row):
        """读取资源「替换前」的内容（解密后）：本工具没改过的按游戏里现有的那份，改过的按备份。
        别的 Mod 改过的文件就按 Mod 的版本用（2026-12-07 用户要求：扫描到 Mod 主战就显示 Mod 主战，
        想要原版点顶部「一键还原原版」，见 restore_foreign）；大小和索引对不上的只要内容完整也照用。
        文件不完整（没下载完、坏了）时才去取官方原版（工具缓存 / 自带主数据 / 官方服务器）。拿不到返回 None。"""
        h = row['h']
        rec = self.state.get('files', {}).get(h)
        bp = self._backup_path(h)
        braw = None
        if rec and os.path.exists(bp):
            braw = open(bp, 'rb').read()               # 本工具改过的文件：替换前的样子在备份里
            if len(braw) == row['l']:
                return xor_file(braw, row['e'])
            data = self._foreign_check(row, braw)
            if data is not None:
                return data
        p = self._path(h)
        game = None
        ours = False
        if gamefs.FS.getsize(p) >= 0:
            game = gamefs.FS.read(p)
            if rec and sha1(game) == rec.get('new'):
                game = None                            # 游戏里是本工具写的版本
                ours = True
            else:
                if len(game) == row['l']:
                    return xor_file(game, row['e'])
                data = self._foreign_check(row, game)
                if data is not None:
                    self._foreign_note(row)
                    return data
        if game is None and braw is None and not ours:
            return None                                # 没下载过、也没有备份：和以前一样当作缺失
        # 游戏里是本工具写的、备份却丢了（2026-12-18 手机体检包：卸载重装工具后早期建的备份没有保留副本，主数据原版没了，
        # 以前这里返回 None，皮肤列表、主页插画全都加载不出来）：和文件坏了一样，去缓存/自带主数据/官方服务器取原版
        raw = self._fetch_original(row)
        return xor_file(raw, row['e']) if raw is not None else None

    def _read_master(self, rows=None):
        """读原版主数据；读不到时抛出说明原因和解决办法的 RuntimeError（界面会直接显示）。"""
        rows = rows or self._rows()
        row = rows.get(MASTER_NAME)
        tips = '请先启动游戏，进到主界面等资源下载完成，完全退出游戏后再打开本工具。'
        if not row:
            raise RuntimeError('资源索引里没有游戏主数据，可能选的不是影之诗的安装目录，或游戏还没下载过资源。' + tips)
        data = self._read_orig(row)
        if data:
            return data
        h, need = row['h'], row['l']
        p, bp = self._path(h), self._backup_path(h)
        gsz = gamefs.FS.getsize(p)
        if h in self.state.get('files', {}) and os.path.exists(bp) and os.path.getsize(bp) != need:
            why = f'主数据的备份已损坏（备份 {os.path.getsize(bp)} 字节，应为 {need} 字节），游戏里那份是本工具改过的'
        elif h in self.state.get('files', {}) and not os.path.exists(bp):
            why = ('游戏里的主数据是本工具改过的，原版备份却不在了（多半是卸载重装过工具），'
                   '从官方资源服务器取原版也没成功')
            tips = '请连上网络后重新打开本工具（先别点「一键替换」或「全部还原」）。'
        elif gsz < 0:
            why = f'游戏主数据文件还没下载（{p}）'
        elif gsz == need:
            why = (f'游戏主数据的内容校验没通过（文件大小和索引记录一样，都是 {need} 字节，内容却对不上），'
                   '可能被别的工具改过或文件损坏，从官方资源服务器取原版也没成功')
        else:
            why = (f'游戏主数据文件和资源索引对不上（文件 {gsz} 字节，索引记录 {need} 字节），'
                   '通常是游戏刚更新、新数据还没下载完')
        try:
            if self.meta_status().get('broken'):
                tips = '资源索引处于被重置的状态，可以先点顶部的「一键恢复」；不行的话' + tips
        except Exception:
            pass
        raise RuntimeError(f'{why}。{tips}')

    # 兼容旧接口
    def _orig_rows(self):
        return self._rows()

    def _read_row_file(self, row):
        return self._read_orig(row)

    def _master(self, rows=None):
        """只读 MasterMemory 实例（按主数据哈希缓存，避免各个列表接口重复反序列化）。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return None
        with self._meta_cache_lock:
            c = getattr(self, '_master_cache', None)
            if c and c[0] == mrow['h']:
                return c[1]
        data = self._read_orig(mrow)
        if not data:
            return None
        mm = MasterMemory(data)
        with self._meta_cache_lock:
            self._master_cache = (mrow['h'], mm)
        return mm

    def _labels(self, rows=None):
        """缓存标签字典 {key: text} 及按数字分桶的标签键列表，加速 catalogue/preview 查询。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return {}, {}
        with self._meta_cache_lock:
            c = getattr(self, '_labels_cache', None)
            if c and c[0] == mrow['h']:
                return c[1], c[2]
        mm = self._master(rows)
        if not mm:
            return {}, {}
        labels = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
        by_id = {}
        for k in labels:
            for m in LABEL_NUM_RE.finditer(k):
                by_id.setdefault(m.group(0), []).append(k)
        with self._meta_cache_lock:
            self._labels_cache = (mrow['h'], labels, by_id)
        return labels, by_id

    def _asset_index(self, rows=None):
        """一次性扫描 rows，建立按皮肤 ID / 主页插画 ID 索引的资源列表（按 id(rows) 缓存）。"""
        rows = rows or self._rows()
        with self._meta_cache_lock:
            c = getattr(self, '_asset_idx_cache', None)
            if c and c[0] is rows:
                return c[1], c[2]
        skin_by_id, home_by_id = {}, {}
        for n in rows:
            is_skin = bool(ASSET_ANY.search(n))
            is_home = bool(HOME_ASSET.search(n)) and not n.startswith('sound/')
            if not is_skin and not is_home:
                continue
            for m in TOKEN_NUM_RE.finditer(n):
                sid = m.group(1)
                if is_skin:
                    skin_by_id.setdefault(sid, []).append(n)
                if is_home:
                    home_by_id.setdefault(sid, []).append(n)
        with self._meta_cache_lock:
            self._asset_idx_cache = (rows, skin_by_id, home_by_id)
        return skin_by_id, home_by_id

    def _home_bank_files(self, rows, hid):
        """主页插画 hid 的语音包 sound/…/d/<语言>/dx_home_<hid>.pck（_asset_index 的主页索引不收 sound/，这里单独找）。"""
        hid = str(hid)
        return sorted(n for n in rows if (m := HOME_BANK.match(n)) and m.group(1) == hid)

    def _lsm(self, rows=None):
        """原始主数据里的 LeaderSkinMaster：{皮肤 ID: 行}（按主数据文件缓存）。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return {}
        with self._meta_cache_lock:
            c = getattr(self, '_lsm_cache', None)
            if c and c[0] == mrow['h']:
                return c[1]
        mm = self._master(rows)
        lsm = {str(r[0]): r for r in mm.table('LeaderSkinMaster')} if mm else {}
        with self._meta_cache_lock:
            self._lsm_cache = (mrow['h'], lsm)
        return lsm

    def _him_ids(self, rows=None):
        """原始主数据里 HomeIllustrationMaster 的插画 ID 集合（按主数据文件缓存）。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return set()
        with self._meta_cache_lock:
            c = getattr(self, '_him_cache', None)
            if c and c[0] == mrow['h']:
                return c[1]
        mm = self._master(rows)
        him = {str(r[0]) for r in mm.table('HomeIllustrationMaster')} if mm else set()
        with self._meta_cache_lock:
            self._him_cache = (mrow['h'], him)
        return him

    def _home_source(self, rows, b, lsm=None, him_ids=None):
        """解析主战者皮肤 b 对应的主页插画 ID（卡池主战者靠 LeaderSkinMaster[10]，初代回归靠 CLASSIC_RETURN_HOME）。
        来源本身没有对应主页插画时返回 None。"""
        b = str(b)
        if HOME_PREFAB + b in rows:
            return b
        lsm = lsm if lsm is not None else self._lsm(rows)
        him_ids = him_ids if him_ids is not None else self._him_ids(rows)
        rb = lsm.get(b)
        if rb and len(rb) > 10 and rb[10]:
            c10 = str(rb[10])
            if c10 in him_ids and HOME_PREFAB + c10 in rows:
                return c10
        cr = CLASSIC_RETURN_HOME.get(b)
        if cr and cr in him_ids and HOME_PREFAB + cr in rows:
            return cr
        return None

    def logic_stale(self):
        """已应用的替换是旧版替换逻辑做的、而且新逻辑做出来会不一样（需要重新替换一次）：
        来源模型带进化时间轴/特效的组合一定要重做；其它组合只有主数据的改法变了，只比主数据。
        结果按状态缓存（界面会频繁查询）。"""
        applied = self.state.get('applied') or []
        has_cards = (self.state.get('card_art') or self.state.get('card_style')
                     or self.state.get('card_faces') or self.state.get('frame_gold')
                     or self.state.get('custom_cards') or self.state.get('foil_scenes'))
        if not (applied or has_cards) or self.state.get('logic') == APPLY_LOGIC:
            return False
        rows = self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return False
        key = (json.dumps(applied), self.state.get('time'), mrow['h'])
        c = getattr(self, '_stale_cache', None)
        if c and c[0] == key:
            return c[1]
        stale = True
        try:
            swaps = swap_list(applied)
            deps = self._deps()
            lsm = self._lsm(rows)
            him_ids = self._him_ids(rows)
            if (self.state.get('logic') or 0) < IMAGE_LOGIC:
                pass                       # 图片（卡面、立绘等）的写法变了，所有方案都要重做
            elif (self.state.get('logic') or 0) < MERGE_LOGIC and any(
                    wants(parts, 'model') and model_bound(rows, deps, b)[0]
                    and rep(f'Prefabs/LeaderSkin/class_{b}', b, a) in rows for a, b, parts in swaps):
                pass                       # 模型带进化时间轴/特效的组合：旧版做法游戏加载不到，要重做
            elif (self.state.get('logic') or 0) < 12 and any(
                    parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'home')
                    and HOME_PREFAB + a in rows
                    and (hb := self._home_source(rows, b, lsm, him_ids)) and hb != b
                    for a, b, parts in swaps):
                pass                       # 默认主战者换皮旧版漏换关联主页插画，要重做一次
            elif (mdata := self._read_orig(mrow)):
                out, n, m = self._rewrite_master(mdata, swaps)
                rec = self.state.get('files', {}).get(mrow['h'])
                if not n and not m:
                    stale = rec is not None
                else:
                    fitted = fit_size('master', out, mrow['l'])
                    stale = fitted is None or not rec or rec.get('new') != sha1(xor_file(fitted, mrow['e']))
        except Exception:
            stale = True
        self._stale_cache = (key, stale)
        return stale

    # ------------------------------------------------------------ catalogue
    def catalogue(self):
        """全部主战者皮肤的信息（取原始资源，不受当前替换影响）。
        一键替换期间（apply_auto）算一次就记住：增量替换算签名、替换、自校验都要用，每次都要逐个检查两千多个文件。"""
        memo = getattr(self, '_cat_memo', None)
        if memo is not None and 'v' in memo:
            return memo['v']
        out = self._catalogue()
        if memo is not None:
            memo['v'] = out
        return out

    def _catalogue(self):
        rows = self._rows()
        mm = self._master(rows)
        if mm is None:
            self._read_master(rows)
        labels, lab_by_id = self._labels(rows)
        lsm = mm.table('LeaderSkinMaster')
        by_id, _ = self._asset_index(rows)
        out = []
        for r in lsm:
            sid = str(r[0])
            names = by_id.get(sid, ())
            cats, missing = {}, 0
            for n in names:
                c = categorize(n)
                cats[c] = cats.get(c, 0) + 1
                if not self._file_ok(rows[n]):
                    missing += 1
            pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(sid)))
            n_labels = sum(1 for k in lab_by_id.get(sid, ()) if pat.match(k))
            model = rows.get(f'Prefabs/LeaderSkin/class_{sid}')
            cv = (labels.get(f'LSPT_C{sid}') or '').replace('声优：', '').strip()
            cls = int(r[3]) if isinstance(r[3], int) else 0
            out.append({
                'id': sid, 'name': labels.get(f'LSPT_N{sid}') or r[2], 'nameJp': r[2], 'order': r[1],
                'cls': cls, 'clsName': CLASS_NAMES.get(cls) or labels.get(f'ClassName_{cls:04d}') or '特殊',
                'cv': '' if cv in ('——', '-', '—') else cv, 'cvEn': labels.get(f'LSPT_C{sid}_ENG') or '',
                'downloaded': bool(model) and self._file_ok(model),
                'assets': cats, 'assetTotal': len(names), 'missing': missing, 'labels': n_labels,
                'hasVoice': cats.get('voice', 0) > 0, 'hasEvolve': cats.get('evolve', 0) > 0,
                'hasEvoPoint': cats.get('evo_point', 0) > 0,
                'skinType': r[6] if len(r) > 6 else 0, 'deluxe': len(r) > 6 and r[6] == 1,
            })
        return out

    def preview(self, a, b):
        """预览把 a 显示为 b 时会替换哪些资源。原皮肤没有对应资源的项目无法替换（不能往索引里加东西）。"""
        a, b = str(a), str(b)
        rows = self._rows()
        lsm = self._lsm(rows)
        him_ids = self._him_ids(rows)
        ra, rb = lsm.get(a), lsm.get(b)
        frames = frame_native(ra, rb, None)
        bound, mb = model_bound(rows, self._deps(), b)
        hb = self._home_source(rows, b, lsm, him_ids)
        a_has_home = HOME_PREFAB + a in rows
        mapped_home = bool(a_has_home and hb and hb != b)
        items = []
        replaced_a = set()
        skin_by_id, home_by_id = self._asset_index(rows)
        for nb in sorted(skin_by_id.get(b, ())):
            if HOME_ASSET.search(nb) and (hb != b or not a_has_home):
                continue
            na = rep(nb, b, a)
            cat = categorize(nb)
            if BASE_ID_ASSET.search(nb):
                status = 'native'                  # 进化特效：改 BaseSkinId 后直接用来源原生资源
            elif nb in bound:
                cat = 'model'                      # 模型自己的进化时间轴/特效：并进模型主文件
                status = ('skip' if rep(mb, b, a) not in rows else
                          'missing' if not self._file_ok(rows[nb]) else 'merge')
            elif na not in rows and frames and FRAME_ASSET.search(nb):
                status = 'native'                  # 战斗边框/遮罩/进化点框：同样按 BaseSkinId 加载来源的
            elif na not in rows:
                status = 'skip'                    # A 没有这个资源，无法替换
            elif not self._file_ok(rows[nb]):
                status = 'missing'                 # 来源没下载
            elif not self._file_ok(rows[na]):
                status = 'target_missing'          # 目标没下载
            else:
                status = 'replace'
                replaced_a.add(na)
            # 并进模型的项目在原皮肤里不一定有同名资源，显示来源的名字
            items.append({'name': nb if status == 'merge' else na, 'from': nb, 'cat': cat, 'status': status})
        if mapped_home:
            for nb in sorted(home_by_id.get(hb, ())) + self._home_bank_files(rows, hb):
                na = rep(nb, hb, a)
                if na not in rows:
                    continue
                status = ('missing' if not self._file_ok(rows[nb]) else
                          'target_missing' if not self._file_ok(rows[na]) else 'replace')
                if status == 'replace':
                    replaced_a.add(na)
                items.append({'name': na, 'from': nb, 'cat': 'home', 'status': status})
        keep = sorted(n for n in skin_by_id.get(a, ()) if n not in replaced_a
                      and rep(n, a, b) not in rows)
        labels, lab_by_id = self._labels(rows)
        evolve = None
        if rb and len(rb) > 9:
            evolve = {'skinType': rb[6], 'deluxe': rb[6] == 1, 'base': str(rb[9] or rb[0]),
                      # 原皮肤没有专属边框、来源有：战斗边框和进化点插图只能一起换（游戏按同一个编号加载）
                      'frameLink': is_special(rb) and not is_special(ra),
                      # 换进化演出会连带换掉战斗边框和进化点插图
                      'evolveFrames': frame_native(ra, rb, ('evolve',)) or (is_special(ra) and not is_special(rb))}
        pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(b)))
        subs = [{'key': rep(k, b, a), 'text': labels[k]} for k in lab_by_id.get(b, ())
                if pat.match(k) and not k.startswith(HOME_LABEL)]
        h_pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(hb))) if hb else None
        homes = ([{'name': rep(k, hb, a), 'text': labels[k], 'cat': 'home', 'status': 'replace'}
                  for k in lab_by_id.get(hb, ()) if h_pat.match(k) and k.startswith(HOME_LABEL) and rep(k, hb, a) in labels]
                 if h_pat else [])
        items += homes
        cats = []
        for key, label, _ in CATEGORIES:
            its = [x for x in items if x['cat'] == key]
            if its:
                good = ('replace', 'native', 'merge')
                cats.append({'key': key, 'label': label, 'count': sum(1 for x in its if x['status'] in good),
                             'missing': sum(1 for x in its if x['status'] not in good), 'items': its})
        if subs:
            cats.append({'key': 'subtitle', 'label': '字幕与名字', 'count': len(subs), 'missing': 0,
                         'items': [{'name': s['key'], 'text': s['text'], 'cat': 'subtitle', 'status': 'replace'} for s in subs]})
        good = ('replace', 'native', 'merge')
        ok = sum(1 for x in items if x['status'] in good)
        return {'target': a, 'source': b, 'categories': cats, 'total': ok + len(subs), 'evolve': evolve,
                'homeUnavail': bool(a_has_home and not hb),
                'missing': sum(1 for x in items if x['status'] not in good),
                'keep': [{'name': n, 'cat': categorize(n)} for n in keep]}

    @staticmethod
    def _img_fmt():
        """预览图存什么格式：优先 WebP；手机版（Chaquopy）的 Pillow 没编进 WebP（存图报 KeyError('WEBP')，
        2026-11-30 朋友手机上图片全不显示就是它），改存 PNG。"""
        try:
            from PIL import features
            if features.check('webp'):
                return 'webp', 'WEBP', {'quality': 88, 'method': 2}
        except Exception:
            pass
        return 'png', 'PNG', {'compress_level': 3}

    def export_image(self, kind, sid, cache_dir):
        """把皮肤的某张图导出为 WebP（带缓存），返回文件路径或 None。"""
        srcs = IMAGE_KINDS.get(kind)
        if not srcs:
            return None
        if kind == 'cardtex' and xstyle.is_xstyle(sid):        # 国际服风格：缩略图在数据包里
            data = xstyle.thumb(sid)
            if not data:
                return None
            os.makedirs(cache_dir, exist_ok=True)
            out = os.path.join(cache_dir, f'xstyle_{sid}_v{xstyle.version()}.png')
            if not os.path.exists(out):
                tmp = out + f'.{threading.get_ident()}.tmp'
                with open(tmp, 'wb') as fp:
                    fp.write(data)
                os.replace(tmp, out)
            return out
        if kind == 'sleeve' and sleeve1.is_classic(sid):
            if not self.sleeve1:
                return None
            os.makedirs(cache_dir, exist_ok=True)
            ext, fmt, opts = self._img_fmt()
            out = os.path.join(cache_dir, f'sleeve_{sid}_{self.sleeve1.ident[:12]}.{ext}')
            if not os.path.exists(out):
                try:
                    img = self.sleeve1.image(sid)
                    img.thumbnail(srcs[0][1])
                    tmp = out + f'.{threading.get_ident()}.tmp'
                    img.save(tmp, fmt, **opts)
                    os.replace(tmp, out)
                except Exception as ex:
                    self.last_image_error = f'sleeve/{sid}：{ex!r}'
                    return None
            return out
        rows = self._rows()
        for tpl, size in srcs:
            row = rows.get(tpl.format(id=sid, id2=sid.zfill(2)))
            if not row or not self._file_ok(row):
                continue
            os.makedirs(cache_dir, exist_ok=True)
            ext, fmt, opts = self._img_fmt()
            # 文件名带上游戏文件的修改时间和大小：别的 Mod 改了它、或「一键还原原版」写回后会重新导出
            sk = gamefs.FS.stat_key(self._path(row['h']))
            ver = f'{sk[0] % 1000000007:x}{sk[1]:x}' if sk else 'x'
            # 2026-12-11 有替换记录的按备份（原版）出图、没有的按游戏里现在那份：导入别处的替换记录后游戏文件没变，
            # 光看修改时间和大小会一直用导入前那张（替换后的图），所以有没有记录也算进文件名
            if row['h'] in self.state.get('files', {}):
                ver += 'r'
            out = os.path.join(cache_dir, f'{kind}_{sid}_{row["h"][:10]}_{ver}.{ext}')
            if os.path.exists(out):
                return out
            try:
                raw = self._read_orig(row)
                memuse.done(2 * len(raw or b''))          # 翻页时一张接一张，上一张用完的及时还回去
                env = UnityPy.load(raw)
                texs = [o for o in env.objects if o.type.name == 'Texture2D']
                if kind == 'sleeve':
                    texs.sort(key=lambda o: o.read().m_Name != f'sleeve_{sid}')
                for obj in texs:
                    if obj.type.name == 'Texture2D':
                        img = obj.read().image.convert('RGBA')
                        if size:
                            img.thumbnail(size)
                        tmp = out + f'.{threading.get_ident()}.tmp'
                        img.save(tmp, fmt, **opts)
                        os.replace(tmp, out)
                        return out
            except Exception as ex:
                # 记下原因（界面后端会写进日志一次；手机上图片全不显示时靠它排查）
                import traceback
                self.last_image_error = f'{kind}/{sid}（{tpl.format(id=sid)}）：{ex!r}\n{traceback.format_exc()}'
                continue
        return None

    # ------------------------------------------------------------ meta 健康检查 / 一键恢复
    @staticmethod
    def meta_stats(path):
        from pathlib import Path
        con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
        try:
            total, done = con.execute('select count(*), coalesce(sum(s=1),0) from a').fetchone()
            need = con.execute('select coalesce(sum(l),0) from a where s=0').fetchone()[0]
            root = (con.execute("select h from c where n='//root'").fetchone() or [''])[0]
            return {'total': total, 'done': done, 'needGb': round(need / 2 ** 30, 1), 'root': root,
                    'healthy': bool(total) and done >= total * 0.5}
        finally:
            con.close()

    def _meta_backups(self):
        """可用的健康 meta 备份（新的在前）：本工具的备份、旧版工具留在游戏目录的备份。"""
        out = []
        for p in (os.path.join(self.backup_dir, 'meta.good'), os.path.join(self.persist, 'meta.skinswap.bak')):
            if os.path.isfile(p):
                try:
                    st = self.meta_stats(p)
                    if st['healthy']:
                        out.append((os.path.getmtime(p), p, st))
                except Exception:
                    pass
        return [(p, st) for _, p, st in sorted(out, reverse=True)]

    def _meta_snapshot(self):
        """游戏运行时读资源索引用的副本（2026-12-14）。
        12-13 查到：游戏登录同步资源清单时要整理数据库，这时别的程序用 SQLite 打开着 meta（哪怕只读也会持有共享锁），
        游戏就同步失败、下次启动把索引清空（要求重新下载约 31.5 GB）。游戏开着时一般用缓存，但工具是在游戏运行中
        才打开的、还没有缓存时，只能读一次：这里按普通文件把字节复制出来（不走 SQLite、不加锁），再打开副本。
        复制前后文件的修改时间/大小要一致（游戏正好在写就重试），三次都不一致就报错，由调用方按「读不出索引」处理。
        审查修正：多个线程（皮肤列表、各图片请求）会同时第一次读，所以加锁；副本按 meta 的修改时间/大小起名，
        同一份 meta 只复制一次、大家共用，不去替换别的线程正开着读的文件；旧副本能删就删，删不掉（正在读）下次再删。"""
        os.makedirs(self.cache_dir, exist_ok=True)
        with _META_SNAP_LOCK:
            for _ in range(3):
                k1 = gamefs.FS.stat_key(self.meta)
                if not k1:
                    break
                dst = os.path.join(self.cache_dir, f'meta_snapshot_{k1[0]:x}_{k1[1]:x}.db')
                if os.path.exists(dst):
                    return dst
                tmp = dst + f'.{threading.get_ident()}.tmp'
                with open(self.meta, 'rb') as src, open(tmp, 'wb') as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                if gamefs.FS.stat_key(self.meta) == k1:
                    os.replace(tmp, dst)
                    for f in os.listdir(self.cache_dir):
                        if f.startswith('meta_snapshot_') and os.path.join(self.cache_dir, f) != dst:
                            try:
                                os.remove(os.path.join(self.cache_dir, f))
                            except OSError:
                                pass
                    return dst
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                time.sleep(0.5)
        raise RuntimeError('游戏正在写资源索引，暂时读不了，退出游戏后再试')

    def _meta_local(self):
        """当前 meta 的本地可读路径（电脑版就是游戏里那份；手机版是拷到本地的副本；
        国际服的 meta 是加密的，换成解密后的普通 SQLite 副本——只读，游戏里的 meta 不动）。"""
        with _META_LOCAL_LOCK:
            # 2026-12-18 手机体检包：读皮肤列表、启动检查、索引状态检查在不同线程同时把 meta 拷到同一个临时文件名，
            # 先拷完的把 game_meta.local.tmp 改名拿走，后面的报 No such file，皮肤列表加载不出来
            p = gamefs.FS.local_path(self.meta, self.cache_dir)
        try:
            return intl.plain_meta(p, self.state_dir, self.cache_dir, src=self.meta)
        except intl.IntlError as ex:
            raise RuntimeError(f'读不了国际服的资源索引：{ex}。')

    def backup_meta_if_healthy(self):
        if getattr(self, 'hold_meta', False):
            return False                # 游戏开着不打开 meta（见 _rows）
        try:
            if not self.meta_stats(self._meta_local())['healthy']:
                return False
            os.makedirs(self.backup_dir, exist_ok=True)
            dst = os.path.join(self.backup_dir, 'meta.good')
            tmp = dst + f'.{threading.get_ident()}.tmp'
            gamefs.FS.copy_out(self.meta, tmp)
            os.replace(tmp, dst)
            return True
        except Exception:
            return False

    def meta_status(self):
        """{'broken': 游戏是否把索引重置了, 'needGb', 'canRestore'}"""
        if getattr(self, 'hold_meta', False):
            return {'broken': False, 'needGb': 0, 'canRestore': False, 'held': True}   # 游戏开着不打开 meta
        try:
            cur = self.meta_stats(self._meta_local())
        except Exception as ex:
            # 读不出来（游戏正在更新/占用、国际服解密失败等）不等于被重置：单独报，带上原因
            # （旧版这里报成“被重置了，要重新下载约 0 GB”，用户看不出真正的问题）
            return {'broken': False, 'unreadable': True, 'needGb': 0, 'canRestore': False, 'error': str(ex)}
        if cur['healthy']:
            return {'broken': False, 'needGb': cur['needGb'], 'canRestore': False}
        return {'broken': True, 'needGb': cur['needGb'], 'canRestore': bool(self._meta_backups()),
                'syncFailed': bool(self.last_sync_failed())}

    def game_log_path(self):
        """游戏自己的 Player.log（LocalLow/公司/产品名/）。手机版和找不到时返回 None。"""
        if os.name != 'nt':
            return None
        import glob
        product = os.path.basename(self.data_dir)
        if product.lower().endswith('_data'):
            product = product[:-5]
        low = os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow')
        found = glob.glob(os.path.join(glob.escape(low), '*', glob.escape(product), 'Player.log'))
        return max(found, key=os.path.getmtime) if found else None

    def last_sync_failed(self):
        """游戏最近一次启动时，登录后的资源清单同步是不是失败了、之后也没进过主页。
        2026-12-12 实测（国服）：同步失败（日志 Wizard2AssetDownloader::SetNtDownloadErrorInfo）后游戏软重启，
        下次启动时直接把资源索引删掉重建（要求重新下载约 31.5 GB）。这时候用备份恢复索引没用——
        下次启动还会被清掉；要先让游戏在空索引上同步成功一次（启动游戏，出现下载提示时直接关掉），再恢复。
        读不到日志时返回 None（不拦）。"""
        p = self.game_log_path()
        if not p:
            return None
        try:
            text = memuse.read_tail(p)
        except OSError:
            return None
        err = text.rfind(b'SetNtDownloadErrorInfo')
        if err < 0:
            return False
        return text.find(b'ChangeScene:Home', err) < 0

    def restore_meta(self):
        """用健康的备份恢复 meta；备份里标为已下载但文件已不在的条目改回未下载（让游戏补下）。"""
        backs = self._meta_backups()
        if not backs:
            raise RuntimeError('没有找到可用的索引备份')
        src, st = backs[0]
        os.makedirs(self.backup_dir, exist_ok=True)
        gamefs.FS.copy_out(self.meta, os.path.join(self.backup_dir, f'meta.before-restore-{time.strftime("%Y%m%d-%H%M%S")}'))
        # 先在本地副本上改好，再整个替换游戏里的 meta
        work = os.path.join(self.backup_dir, 'meta.restore.tmp')
        shutil.copyfile(src, work)
        con = sqlite3.connect(work, timeout=30)
        try:
            bad = []
            roots = []
            for i, n, h, l in con.execute('select i,n,h,l from a where s=1 and h<>""').fetchall():
                if n.startswith('//'):
                    continue                   # 根清单（//rootChs）记的大小是 0，实际文件有几 MB，不能按大小判断
                if gamefs.FS.getsize(self._path(h)) == l or (h in self.state.get('files', {})):
                    continue
                bad.append(i)
            # 根清单在就标成已下载（和游戏同步成功后一样）。旧版按大小判断把它改成了未下载（2026-12-12 修）
            for i, h in con.execute("select i,h from a where n like '//%' and s=0 and h<>''").fetchall():
                if gamefs.FS.getsize(self._path(h)) > 0:
                    roots.append(i)
            if bad:
                con.executemany('update a set s=0 where i=?', [(i,) for i in bad])
            if roots:
                con.executemany('update a set s=1 where i=?', [(i,) for i in roots])
            if bad or roots:
                con.commit()
        finally:
            con.close()
        gamefs.FS.copy_in(work, self.meta)
        os.remove(work)
        self._rows_cache = None
        now = self.meta_stats(self._meta_local())
        return {'from': src, 'done': now['done'], 'total': now['total'], 'needGb': now['needGb'], 'fixed': len(bad)}

    # ------------------------------------------------------------ revert
    def revert_all(self):
        """把本工具改过的缓存文件原样拷回。被游戏重新下载/更新过的文件不动。"""
        self._wait_precompute(None)
        with self._io_lock, gamefs.buffered():      # 游戏代码文件改好几遍只写一次
            return self._revert_locked()

    def _revert_locked(self):
        reverted, skipped, left = 0, 0, {}
        files = dict(self.state.get('files', {}))
        for (h, rec), got in zip(files.items(), self._put_back(files.items())):
            p, bp = self._path(h), self._backup_path(h)
            if got == 'back':
                reverted += 1
            elif got == 'bad':
                if not self._recover_backup(h, rec):     # 备份丢了、不完整：先从官方取回原版
                    # 记录要留着：删掉的话工具以后认不出这是自己改的，会把它当原版备份（2026-12-19）
                    self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，也没能从官方取回，这个文件没还原', 'warn')
                    left[h] = rec
                    continue
                self._restore_file(h, rec, p, bp)
                reverted += 1
            else:
                skipped += 1                             # 被游戏更新过、已经没了的不动
            if os.path.exists(bp):
                os.remove(bp)
            self._mirror_drop(h)
        if self.state.get('hotfix'):
            reverted += self._code_patch().revert(self.state['hotfix'])
        if not self.is_intl():
            try:
                reverted += parkpatch.revert(self.data_dir)
            except Exception:
                pass
            self._phone_sync()
        try:
            if titlescreen.revert_custom(self.data_dir, self.title_backup_dir()):
                reverted += 1
        except Exception as ex:
            self.log(f'登录界面：放回原版画面失败（{ex}）', 'warn')
        try:
            # 旧版（v2.3.4）先打异画补丁、后开 120 帧时，还原会把判断高级异画的入口弄坏（游戏打开牌组/手牌卡死），
            # 没有记录也查一遍所有代码副本，坏了就指回原版
            for p in hotfix.repair(self.data_dir):
                self.log(f'已修复游戏代码 {p}：判断高级异画的函数入口损坏（会导致打开牌组/手牌时卡死）')
        except Exception:
            pass
        self.state = {'engine': 'inplace', 'files': left, 'applied': []}
        self.last_unreverted = len(left)
        self._save_state()
        return reverted, skipped

    @property
    def frame_gold(self):
        """选了要暗金框的卡没有（原来是一个总开关，2026-12-07 改成逐张选）。"""
        return bool(self.frame_gold_cards)

    # ------------------------------------------------------------ intl
    def is_intl(self):
        """国际服的 meta 是加密的（国服是明文 SQLite）。
        手机版游戏目录只能经 Shizuku 读，直接打开 meta 会失败（以前就被当成国服）：按包名判断，
        国服官服 com.netease.yzs、B 站服 com.netease.yzs.bili 都带 yzs，国际服 jp.co.cygames.ShadowverseWorldsBeyond 不带。"""
        m = re.search(r'/Android/data/([^/\\]+)', str(self.meta).replace('\\', '/'))
        if m:
            return 'yzs' not in m.group(1).lower()
        try:
            return intl.is_encrypted(self.meta)
        except OSError:
            return False

    def _phone_dir(self):
        """手机版的游戏目录（files，热更新代码在它下面的 Hotfix/Android/Release）；电脑上返回 None。"""
        from . import fps
        return self.persist if not self.is_intl() and fps.is_phone_dir(self.persist) else None

    def _phone_seed(self, report):
        """手机版要打代码补丁前：游戏没下载过热更新时，先从游戏安装包复制一份热更新代码（见 fps.android_seed）。"""
        d = self._phone_dir()
        if not d:
            return
        from . import fps
        try:
            fps.android_seed(d, self.log)
        except Exception as ex:
            report.append(f'游戏代码：没法准备手机上的热更新代码（{ex}），卡面异画等效果可能不生效')

    def _phone_fix_stale(self, report):
        """手机版：files/Hotfix/Android/Release 是游戏更新安装包之前留下的旧代码时，换成安装包自带的（fps.android_seed）。
        没有这个目录、或代码不旧时什么都不做（不会为了纯换皮去新建热更新目录）。"""
        d = self._phone_dir()
        if not d:
            return False
        from . import fps
        try:
            if fps.android_stale(d):
                return fps.android_seed(d, self.log)
        except Exception as ex:
            report.append(f'游戏代码：检查手机上的旧版游戏代码时出错（{ex}），如果进游戏闪退，请点右上角「⋮」→「诊断」把报告发给作者')
        return False

    def _phone_sync(self):
        """手机版打完 / 还原代码补丁后：代码和安装包不一样就让版本号比安装包新（游戏才加载这份），一样了就改回去。"""
        d = self._phone_dir()
        if not d:
            return
        from . import fps
        try:
            fps.android_sync_version(d, self.log)
        except Exception as ex:
            self.log(f'同步手机热更新代码版本号失败：{ex}', 'warn')

    def _code_patch(self):
        """要改的游戏代码：国服是 Hotfix 程序集（View.bytes），国际服是 GameAssembly.dll 的原生代码。"""
        return hotfix_intl if self.is_intl() else hotfix

    def _can_foil(self):
        """普卡显示为闪卡是否可用：国服全平台；国际服要有可写的 GameAssembly.dll（电脑版，hotfix_intl ⑦），手机国际服没有。"""
        return not self.is_intl() or bool(hotfix_intl.copies(self.data_dir))

    def _can_gold(self):
        """暗金卡框是否可用：国服全平台支持；国际服需有可写 GameAssembly.dll（电脑版支持，手机版不支持）。"""
        return not self.is_intl() or bool(hotfix_intl.copies(self.data_dir))

    # ------------------------------------------------------------ 增量替换（2026-12-14，说明见模块里 INC_VER 那段）
    def _custom_all(self):
        """全部自定义卡面设置：部分替换时 self.custom_cards 只剩这次要重做的，判断联动风格让不让位要看全部的。"""
        eff = getattr(self, '_eff_custom_cards', None)
        if getattr(self, '_inc_only', None) is not None and eff is not None:
            return eff
        return self.custom_cards

    def _inc_note_skip(self, g):
        """这组这次有「没下载 / 失败 / 放不下」跳过的项：结果取决于下载状态，下次一键替换也重做。"""
        sk = getattr(self, '_inc_skip', None)
        if sk is not None and g:
            sk.add(g)

    def _rows_fp(self, rows):
        """游戏资源索引的指纹（每个资源的名字、哈希、大小、密钥、校验值）。按 rows 这个对象本身缓存（_rows 换了新读的表
        就是另一个对象）；2026-12-14 复核：原来按 meta 当前的修改时间缓存，游戏开着时 _rows 还给旧表，旧表的指纹被记到
        新 meta 名下，游戏更新后本该整套却走了增量。游戏开着（hold_meta）时不读也不写这个缓存。"""
        hold = getattr(self, 'hold_meta', False)
        c = getattr(self, '_rows_fp_cache', None)
        if not hold and c and c[0] is rows:
            return c[1]
        h = hashlib.sha1()
        for n in sorted(rows):
            r = rows[n]
            h.update(f'{n}\0{r.get("h")}\0{r.get("l")}\0{r.get("e")!r}\0{r.get("c")!r}\n'.encode('utf-8', 'surrogatepass'))
        fp = h.hexdigest()
        if not hold:
            self._rows_fp_cache = (rows, fp)
        return fp

    ENV_LABELS = {'code': '工具版本', 'rows': '游戏资源', 'logic': '替换算法', 'grow': '大文件写入', 'intl': '游戏版本',
                  'plat': '平台', 'classic': '一代主战者数据包', 'sleeve1': '一代卡背数据包', 'frames': '一代边框开关',
                  'zips': '数据包', 'bg': '游戏资源下载状态', 'ver': '记录格式'}

    def inc_env(self, rows=None):
        """影响所有组的输入：工具代码、游戏资源索引、各种算法版本号、数据包。任何一样变了，增量记录作废、整套重做。"""
        rows = rows if rows is not None else self._rows()
        pk, s1 = self.classic_pack, self.sleeve1
        try:
            z = classic._classic_idle_zip()
            idle = getattr(z, 'filename', None) or (z if isinstance(z, str) else None)
        except Exception:
            idle = None
        bg = rows.get('UI/BattleLeaderSkinBG/utx_base_btl_leader_100000_bg')
        return {'ver': INC_VER, 'code': _code_fp(), 'rows': self._rows_fp(rows),
                'logic': [APPLY_LOGIC, classic.ALGO_VER, sleeve1.VER, CLASSIC_VSIMG_ADJ, LSM_COLS_FIX, FIT_CACHE_VER,
                          getattr(stagemod, 'VER', ''), filememo.VER],
                'grow': bool(self.allow_grow), 'intl': bool(self.is_intl()), 'plat': self._platform(),
                'classic': getattr(pk, 'ident', '') if pk else '', 'sleeve1': getattr(s1, 'ident', '') if s1 else '',
                'frames': bool(self.classic_frames),
                'zips': [_content_sig(p) for p in (xstyle._zip_path(), idle, classic._classic_frames_zip())],
                # 一代主战者共用的普通战损背景图下没下载（_classic_files 的 bg100k）
                'bg': bool(bg is not None and self._file_ok(bg))}

    def group_sigs(self, swaps, rows=None):
        """每个功能组的「有效设置」签名 {组: 签名}。用和替换时一样的函数把设置解析成实际生效的值
        （一代主战者让不让位、借哪个底子、挂不挂边框、联动风格让不让位给异画/自定义卡面……），
        所以一项设置影响到别的组时（比如普通换皮把一代主战者的目标当来源 → 那位不挂边框），别的组签名也跟着变。"""
        swaps = swap_list(swaps)
        rows = rows if rows is not None else self._rows()
        sig = {}

        def put(g, *x):
            sig.setdefault(g, []).append(list(x))
        user_targets = {a for a, _, parts in swaps if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
        yld = {}
        for a, _, parts in swaps:
            if parts and parts not in (('home',), SLEEVE_PARTS) and not wants(parts, 'model'):
                yld.setdefault(str(a), set()).update(p for p in parts if p != 'subtitle')
        for a, b, parts in swaps:
            g = self.group_of(a, parts)
            put(g, 'swap', a, b, list(parts) if parts else None)
            if str(b).startswith(thirdmod.MOD_PREFIX):
                mid = thirdmod.norm_mod_id(b) or str(b)[len(thirdmod.MOD_PREFIX):]
                put(g, 'mod', None if parts == SLEEVE_PARTS else self._mod_base(a, b, rows),
                    _dir_stat(os.path.join(self.mods_dir, mid)))
            if parts == SLEEVE_PARTS:
                if sleeve1.is_classic(b) and self.sleeve1 and b[len(sleeve1.PREFIX):] in self.sleeve1.items:
                    fxd = self.sleeve1.fx(b)
                    # 豪华卡背的特效贴图放进哪个包（同名的、借来当载体的、缺的）取决于下载了哪些闪卡贴图：整个方案进签名
                    spec, merge = self._sleeve_fx_plan(fxd, rows) if fxd else ({}, [])
                    put(g, 'sleeve1', self._sleeve_template(a, rows, anim=bool(fxd)), bool(fxd),
                        sorted((k, list(v)) for k, v in spec.items()), sorted(merge))
            elif not _inc_guard():
                pass
            else:
                put(g, 'kv', bool(self.home_voice_borrow(a, b, rows)))
        # naive：去掉防漏改机制的对照实验（tools/check_apply.py --no-guard）——每组只看自己那几项配置，
        # 不把别的组带来的影响（让位、借边框、联动风格让给自定义卡面）算进来
        naive = not _inc_guard()
        pairs = dict(self._classic_pairs(user_targets))
        donors = self._classic_donor_swaps(user_targets) if pairs and not naive else []
        fslots = self._classic_frame_slots(rows, user_targets, swaps) if pairs and not naive else {}
        for a, cid in self.classic or []:
            a, cid = str(a), str(cid)
            if naive:
                put(f'skin:{a}', 'classic', cid, self.classic_adjust_for(cid, 'class'),
                    self.classic_adjust_for(cid, 'vs'), a in self.classic_noframe)
                continue
            put(f'skin:{a}', 'classic', cid, pairs.get(a) == cid, self.classic_adjust_for(cid, 'class'),
                self.classic_adjust_for(cid, 'vs'), a in self.classic_noframe, fslots.get(a),
                sorted(yld.get(a, ())), a in user_targets)
        for d in donors:
            put(f'skin:{d[0]}', 'donor', d[1], list(d[2]))
        put('cards', sorted(int(c) for c in self.card_art), sorted(norm_styles(self.card_style).items()),
            sorted(int(c) for c in self.card_quiet), sorted(int(c) for c in self.card_style_keepvoice),
            bool(self.card_style_voice), norm_faces(self.card_faces), norm_foil_scenes(self.foil_scenes),
            *([] if naive else [sorted(self.xstyles_effective()), self.keepvoice_effective()]))
        for cid, item in norm_custom_cards(self._custom_all()).items():
            put(f'customcard:{cid}', item)
        stages = getattr(self, '_eff_stages', None) if getattr(self, '_inc_only', None) is not None else None
        for k, item in stagemod.norm_stages(stages if stages is not None else self.stages).items():
            put(f'stage:{k}', item)
        for k, v in stagemod.norm_stage_swaps(self.stage_swaps).items():
            put(f'stageswap:{k}', v)
        put('avatar', [list(x) for x in self.avatar or []])
        return {g: _sig_of(v) for g, v in sig.items()}

    def _global_sig(self, sigs):
        """主数据、游戏代码补丁（所有组共用，每次按全部设置重算）的签名：全部组 + 不分组的全局设置。"""
        return _sig_of([sorted(sigs.items()), sorted((str(k), str(v)) for k, v in (self.names or {}).items()),
                        sorted(int(c) for c in self.frame_gold_cards), bool(self.frame_gold), bool(self.diag_battle), bool(self.tracker_wanted()),
                        sorted(int(c) for c in self.card_setfx),
                        sorted(map(str, self.swap_evo1)), sorted(map(str, self.classic_evo1)),
                        self.title_sig()])

    def _file_sig(self, groups, sigs, glob):
        """一个文件的指纹：它的贡献组按 sigs 的签名（主数据用全局签名）。"""
        return _sig_of([[g, glob if g == 'master' else sigs.get(g)] for g in sorted(groups)])

    def _rec_intact(self, h, rec):
        """上次写进游戏的这个文件还是写完时的样子、备份也在吗。"""
        p, bp = self._path(h), self._backup_path(h)
        if not os.path.exists(bp):
            return False
        try:
            st = rec.get('stat')
            if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                return True
            exp = rec.get('size')
            n = gamefs.FS.getsize(p)
            return n >= 0 and (exp is None or n == exp) and sha1(gamefs.FS.read(p)) == rec.get('new')
        except OSError:
            return False

    def expand_shared(self, only):
        """共享输出闭包：一个文件由几个组一起写的，只要其中一组要重做，其它贡献组也一起重做。返回扩展后的集合。"""
        only = set(only)
        if not _inc_guard():
            return only
        files = self.state.get('files') or {}
        grow = True
        while grow:
            grow = False
            for rec in files.values():
                gs = set(rec.get('groups') or ([rec['group']] if rec.get('group') else [])) - {'master'}
                if gs & only and not gs <= only:
                    only |= gs
                    grow = True
        return only

    def plan_incremental(self, swaps, check_files=True):
        """这次「一键替换」要重做哪些组。返回 (组集合, 原因)：组集合为空 = 只重算主数据和游戏代码；
        None = 必须整套重做，原因说明为什么。check_files=False 不核对游戏里的文件（界面频繁查询时用）。"""
        st = self.state or {}
        inc = st.get('inc')
        files = st.get('files') or {}
        if not files and not st.get('applied') and not st.get('hotfix') and not st.get('classic'):
            return None, '游戏里还没有替换过'
        if not isinstance(inc, dict) or inc.get('ver') != INC_VER:
            return None, '还没有增量替换的记录（新版本第一次替换要整套做一次）'
        if st.get('inc_dirty'):
            return None, '上次替换没有正常完成'
        rows = self._rows()
        env = self.inc_env(rows)
        old_env = inc.get('env') or {}
        if env != old_env:
            diff = [self.ENV_LABELS.get(k, k) for k in env if env.get(k) != old_env.get(k)]
            return None, '、'.join(diff or ['环境']) + '有变化'
        for h, rec in files.items():
            gs = rec.get('groups')
            if not isinstance(gs, list) or not gs or any(not g for g in gs):
                return None, f'有文件没记下是哪项设置写的（{short(rec.get("name", h))}）'
        up = self._stale_state_reasons()
        if up:
            return None, up[0]
        cur = self.group_sigs(swaps, rows)
        old = inc.get('sigs') or {}
        changed = {g for g in set(cur) | set(old) if cur.get(g) != old.get(g)}
        # 上次有「没下载 / 失败 / 放不下」跳过的组：结果取决于游戏下了什么，每次都重做
        if _inc_guard():
            changed |= {g for g in inc.get('skip') or [] if g in cur or g in old}
        if check_files:
            for h, rec in files.items():
                if not self._rec_intact(h, rec):
                    changed |= set(rec['groups'])         # 被游戏换掉或备份丢了：这些组重做
        changed.discard('master')
        return self.expand_shared(changed), ''

    def _stale_state_reasons(self):
        """状态记录是旧版工具做的（缺新字段、算法版本号旧）：要整套重做。只看状态字段，不读游戏代码文件
        （needs_update 里读代码文件的那些检查，增量替换每次都会按全部设置重打代码补丁，不用在这里管）。"""
        st = self.state or {}
        out = []
        has = bool(st.get('classic') or st.get('applied'))
        if has and not self.is_intl() and 'vsown' not in st:
            out.append('工具修复了对战开场 VS 画面显示原版立绘的问题')
        if has and 'classic_evo1' not in st:
            out.append('新增了「一代进化动画」')
        if has and st.get('logic') != APPLY_LOGIC:
            out.append('工具更新了替换方式')
        if any(sleeve1.is_classic(b) for _a, b, _p in swap_list(st.get('applied') or [])) \
                and st.get('sleeve1_algo') != sleeve1.VER:
            out.append('工具更新了一代卡背的生成方式')
        if st.get('classic') and st.get('classic_algo') != classic.ALGO_VER:
            out.append('工具更新了一代主战者的生成方式')
        if st.get('classic') and self.classic_pack and st.get('classic_ident') != self.classic_pack.ident:
            out.append('一代主战者数据包已更新')
        if st.get('classic') and st.get('classic_vsimg_adj', 0) < CLASSIC_VSIMG_ADJ:
            out.append('工具修复了低画质时一代主战者不跟着「位置调整」走的问题')
        if st.get('opp_evo') and not self.is_intl():
            out.append('对手进化动画改回游戏原版')
        if self.is_intl() and has and (st.get('lsm_cols') or 0) < LSM_COLS_FIX:
            out.append('工具修复了国际服读错主战者皮肤数据的问题')
        if self.allow_grow and not st.get('grow') and st.get('files'):
            out.append('工具改成放不下时直接写入更大的文件')
        return out

    def verify_incremental(self, swaps):
        """增量替换写完后的自校验：每个文件的指纹都等于它的贡献组按当前设置的签名、没有属于已取消组的文件、
        记录的方案和当前一致、收尾标记清掉了。返回问题列表（空 = 通过）。"""
        st = self.state or {}
        probs = []
        if st.get('inc_dirty'):
            probs.append('替换记录没有收尾')
        inc = st.get('inc') or {}
        rows = self._rows()
        cur = self.group_sigs(swaps, rows)
        rec_sigs = inc.get('sigs') or {}
        bad = sorted(g for g in set(cur) | set(rec_sigs) if cur.get(g) != rec_sigs.get(g))
        if bad:
            probs.append('这些项记录的设置和现在的不一样：' + '、'.join(bad[:6]))
        if inc.get('env') != self.inc_env(rows):
            probs.append('环境指纹和记录的不一样')
        glob = self._global_sig(cur)
        for h, rec in (st.get('files') or {}).items():
            gs = rec.get('groups') or []
            if not gs:
                probs.append(f'{short(rec.get("name", h))} 没记下是哪项写的')
                continue
            orphan = [g for g in gs if g != 'master' and g not in cur]
            if orphan:
                probs.append(f'{short(rec.get("name", h))} 属于已经取消的 {"、".join(orphan)}')
            elif rec.get('sig') != self._file_sig(gs, cur, glob):
                probs.append(f'{short(rec.get("name", h))} 是按旧设置生成的（{"、".join(gs)}）')
        want = sorted(repr(x) for x in swap_list(swaps))
        have = sorted(repr(x) for x in swap_list(st.get('applied') or []))
        if want != have:
            probs.append('记录的替换方案和现在的不一样')
        return probs

    def estimate_seconds(self, only=None):
        """按以前的耗时估这次要多久（秒）；没有记录返回 None。only=None 是整套。"""
        t = (self.state or {}).get('timing') or {}
        if only is None:
            return t.get('full')
        base = t.get('base', 5.0)
        per = t.get('groups') or {}
        avg = t.get('avg')
        if avg is None and t.get('full') and t.get('n'):
            avg = max(1.0, (t['full'] - base) / max(1, t['n']))
        return round(base + sum(per.get(g, avg or 10.0) for g in only), 1)

    def _note_timing(self, only, secs, n_groups):
        t = dict((self.state or {}).get('timing') or {})
        if only is None:
            t['full'] = round(secs, 1)
            t['n'] = n_groups
            t['avg'] = round(max(1.0, (secs - t.get('base', 5.0)) / max(1, n_groups)), 1)
        elif not only:
            t['base'] = round(secs, 1)
        elif len(only) == 1:
            g = next(iter(only))
            per = dict(t.get('groups') or {})
            per[g] = round(max(0.5, secs - t.get('base', 5.0)), 1)
            if len(per) > 200:
                per = dict(list(per.items())[-200:])
            t['groups'] = per
        self.state['timing'] = t

    # ------------------------------------------------------------ 中途取消（2026-12-21）
    # 只在「还没有任何文件直接写进游戏」时能取消：游戏代码文件的写入攒在 gamefs 的缓冲里，取消时丢掉；
    # 状态记录退回开始前。写资源文件（或「只替换选中的」先还原选中组的文件）之后就不能取消了，界面上按钮会消失。
    def cancellable(self):
        with self._cancel_lock:
            wb = self._apply_wb
            return self._apply_cancel is not None and wb is not False and not (wb is not None and wb.passed)

    def request_cancel(self):
        """界面点了「取消」：能取消就打上标记（生成循环会尽快停下）返回 True；已经开始写游戏文件返回 False。"""
        with self._cancel_lock:
            ev, wb = self._apply_cancel, self._apply_wb
            if ev is None or wb is False or (wb is not None and wb.passed):
                return False
            ev.set()
            return True

    def _cancel_point(self):
        """生成途中的检查点：用户要取消就抛 Cancelled（由 _cancel_guard / _cancel_scope 收尾）。"""
        ev = self._apply_cancel
        if ev is not None and ev.is_set():
            raise Cancelled()

    def _cancel_close(self):
        """马上要直接写游戏文件了：最后查一次，之后不再接受取消（和 request_cancel 同一把锁，没有空档）。"""
        with self._cancel_lock:
            ev = self._apply_cancel
            if ev is not None and ev.is_set():
                raise Cancelled()
            self._apply_cancel = None

    @contextlib.contextmanager
    def _cancel_scope(self):
        """一次替换/还原的取消窗口：从等后台预计算开始，到写游戏文件之前（_cancel_close）或结束。"""
        ev = threading.Event()
        with self._cancel_lock:
            self._apply_cancel, self._apply_wb = ev, None
        try:
            yield ev
        except Cancelled:
            if ev.is_set() and self._apply_wb is None:
                raise ApplyCancelled() from None      # 还在等后台预计算就取消了：什么都没动过
            raise
        finally:
            with self._cancel_lock:
                self._apply_cancel = self._apply_wb = None

    @contextlib.contextmanager
    def _cancel_guard(self, buf, wb, ev):
        """在 io 锁和 gamefs.buffered 里面：取消时丢掉攒着的游戏代码写入、状态退回开始前。
        buf.wb is None 说明嵌在别人的缓冲里（丢不掉别人的），这种情况不能取消。"""
        prev = json.loads(json.dumps(self.state or {}))
        with self._cancel_lock:
            self._apply_wb = wb if buf.wb is not None and isinstance(wb, gamefs._WriteBuffer) else False
        try:
            yield
        except Cancelled:
            own = self._apply_wb
            if ev.is_set() and own is not False and own is not None and not own.passed:
                own.discard()
                self.state = prev
                self._save_state()
                self.log('替换已取消：还没开始写游戏文件，游戏里什么都没改', 'info')
                raise ApplyCancelled() from None
            raise

    def apply_auto(self, swaps, progress=None, full=False, on_plan=None):
        """「一键替换」：只重做有变化的组（full=True 或不能安全增量时整套）。
        on_plan(组集合 或 None=整套, 原因)：算出这次要改哪些后回调（界面显示项目和预计用时）。
        返回 (changed, report, info)，info = {'mode': 'inc'|'full', 'groups': [...], 'why': 整套的原因}。"""

        def tell(o, w):
            if on_plan:
                try:
                    on_plan(o, w)
                except Exception:
                    pass
        swaps = self._norm_swaps(swaps)
        with self._cancel_scope() as ev:
            self._wait_precompute(swaps, progress)
            buf = gamefs.buffered()
            with self._io_lock, buf as wb, self._cancel_guard(buf, wb, ev):
                self._cat_memo = {}
                try:
                    return self._apply_auto_locked(swaps, progress, full, tell)
                finally:
                    self._cat_memo = None

    def _apply_auto_locked(self, swaps, progress, full, tell):
        t_plan = time.time()
        if full:
            only, why = None, '选了「全部重新替换」'
        else:
            try:
                only, why = self.plan_incremental(swaps)
            except Exception as ex:
                only, why = None, f'算不出哪些项有变化（{ex}）'
        t_plan = time.time() - t_plan
        tell(only, why)
        if only is not None:
            try:
                t0 = time.time()
                res = self._apply_locked(swaps, progress, set(only), auto=True)
                t_ver = time.time()
                probs = self.verify_incremental(swaps) if _inc_guard() else []
                t_ver = time.time() - t_ver
                self.log(f'增量替换：算变化 {t_plan:.1f} 秒，替换 {time.time() - t0 - t_ver:.1f} 秒，'
                         f'自校验 {t_ver:.1f} 秒', 'debug')
                if not probs:
                    self._note_timing(set(only), time.time() - t0, len(only))
                    self._save_state()
                    return res[0], res[1], {'mode': 'inc', 'groups': sorted(only), 'why': ''}
                why = '增量替换后自校验没通过：' + '；'.join(probs[:3])
                self.log(why + '，改成整套重新替换', 'warn')
            except NeedFull as ex:
                why = str(ex)
                self.log(f'{why}，改成整套重新替换', 'warn')
            tell(None, why)
        t0 = time.time()
        res = self._apply_locked(swaps, progress, None)
        self._note_timing(None, time.time() - t0, len((self.state.get('inc') or {}).get('sigs') or {}))
        self._save_state()
        return res[0], res[1], {'mode': 'full', 'groups': [], 'why': why}

    # ------------------------------------------------------------ apply
    @classmethod
    def _norm_swaps(cls, swaps):
        swaps = swap_list(swaps)
        keys = [cls.group_of(a, parts) for a, _, parts in swaps]
        if len(set(keys)) != len(keys):
            raise ValueError('同一个目标皮肤只能设置一个来源')
        return swaps

    def apply(self, swaps, progress=None, only=None):
        """swaps: [(目标A, 来源B)]。先还原旧改动，再按当前资源重新生成。
        only：只替换这些组（{'skin:A', 'home:A', 'cards'}），其它组的文件原样不动（见 _apply_locked）。"""
        swaps = self._norm_swaps(swaps)
        with self._cancel_scope() as ev:
            self._wait_precompute(swaps, progress)
            buf = gamefs.buffered()      # 游戏代码文件先还原再分几步打补丁：攒到最后，内容变了才写一次
            with self._io_lock, buf as wb, self._cancel_guard(buf, wb, ev):
                return self._apply_locked_or_full(swaps, progress, only)

    def _apply_locked_or_full(self, swaps, progress, only):
        """apply 在锁里的部分：only 为 None 整套；只替换选中的组时发现不能只做一部分，改成整套。"""
        if only is None:
            return self._apply_locked(swaps, progress, None)
        try:
            return self._apply_locked(swaps, progress, set(only))
        except NeedFull as ex:
            # 2026-12-14 复核：发现冲突时选中组的文件、主数据、游戏代码补丁已经还原了，停在这里游戏就是半套。
            # 同一把锁里直接按全部设置整套重做（结果和一键替换「全部重新替换」一样），报告里写明
            self.log(f'只替换选中的项：{ex}，改成按全部设置整套重新替换', 'warn')
            changed, report = self._apply_locked(swaps, progress, None)
            return changed, [f'只替换选中的项时发现{ex}；为了不漏改，已按全部设置整套重新替换'] + list(report)

    @staticmethod
    def group_of(a, parts):
        """一组替换的键：主页插画替换是 home:插画ID，其它（主战者换皮、一代主战者、借底子）是 skin:皮肤ID。"""
        if parts == SLEEVE_PARTS:
            return f'sleeve:{a}'
        return f'home:{a}' if parts == ('home',) else f'skin:{a}'

    def _guess_group(self, name, applied, classic_pairs):
        """旧版记录里没写组：按资源名和当时的方案推断。认不出返回 None（只在全部替换时处理）。"""
        if name == MASTER_NAME:
            return 'master'
        home = HOME_ASSET.search(name) is not None
        homes = [a for a, _, parts in applied if parts == ('home',)]
        skins = [a for a, _, parts in applied if parts != ('home',)] + [str(a) for a, _ in classic_pairs]
        if home:
            for a in homes:
                if is_skin_asset(name, a):
                    return f'home:{a}'
        for a in skins:
            if is_skin_asset(name, a):
                return f'skin:{a}'
        return None

    def _revert_code_locked(self):
        """整体替换前只还原游戏代码补丁（和 _revert_locked 里代码那部分一样），文件记录不动。"""
        n = 0
        if self.state.get('hotfix'):
            n += filememo.call(self._code_patch().__name__ + '.revert', self._code_patch().revert, self.state['hotfix'])
            self.state['hotfix'] = {}
        if not self.is_intl():
            try:
                n += filememo.call('park.revert', parkpatch.revert, self.data_dir)
            except Exception:
                pass
            self.state['park'] = []
            self._phone_sync()
        try:
            for p in filememo.call('hotfix.repair', hotfix.repair, self.data_dir):
                self.log(f'已修复游戏代码 {p}：判断高级异画的函数入口损坏（会导致打开牌组/手牌时卡死）')
        except Exception:
            pass
        self._save_state()
        return n

    def _settle_files(self):
        """整体替换前核对上次写进游戏的文件：游戏里还是工具写的那份、备份也在的，返回它们的哈希（留着不还原）；
        被游戏换掉或备份丢了的，和整体还原时一样：不拷回、删备份、去掉记录。"""
        files = self.state.get('files', {})
        intact = set()

        def ours(h, rec):
            try:
                return gamefs.FS.getsize(self._path(h)) >= 0 and sha1(gamefs.FS.read(self._path(h))) == rec.get('new')
            except OSError:
                return False
        self._fetch_ahead([(h, rec) for h, rec in files.items() if not self._backup_ok(h, rec) and ours(h, rec)])
        for h, rec in list(files.items()):
            p, bp = self._path(h), self._backup_path(h)
            ok = False
            good = self._backup_ok(h, rec)
            if not good:
                try:
                    if gamefs.FS.getsize(p) >= 0 and sha1(gamefs.FS.read(p)) == rec.get('new'):
                        good = self._recover_backup(h, rec)
                        if not good and self.is_intl():
                            # 国际服下载不到原版：等多久都一样，别拦住其它替换；这个文件保持现在的样子，记录留着
                            self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，国际服取不回原版，这个文件保持现在的样子', 'warn')
                            self._stuck[h] = rec
                            continue
                        if not good:
                            # 取不回原版：不能删记录（删了下次会把改过的文件当原版存成备份），这次替换先停下
                            raise RuntimeError(f'{rec.get("name") or h} 是本工具改过的，原版备份丢了或不完整（卸载重装过工具、或备份时磁盘满了），'
                                               '从官方资源服务器也没取回原版。请连上网络后再替换。')
                except OSError:
                    pass
            if good:
                try:
                    st = rec.get('stat')
                    if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                        ok = True           # 修改时间和大小都和写完时一样：不用读整个文件算校验值
                    else:
                        exp = rec.get('size')
                        n = gamefs.FS.getsize(p)
                        if n >= 0 and (exp is None or n == exp):
                            ok = sha1(gamefs.FS.read(p)) == rec.get('new')
                except OSError:
                    ok = False
            if ok:
                intact.add(h)
                continue
            if os.path.exists(bp):
                os.remove(bp)
            self._mirror_drop(h)
            files.pop(h, None)
        self._save_state()
        return intact

    def quick_intact(self):
        """上次整体替换写进游戏的文件和改过的游戏代码，都还是写完时的样子吗（只比修改时间和大小，几毫秒）。
        备份也要都在。旧记录没有 stat 的一律当不确定（返回 False）。"""
        files = self.state.get('files') or {}
        code = self.state.get('code_stat') or {}
        if not files and not code:
            return False
        try:
            for h, rec in files.items():
                st = rec.get('stat')
                if not st or list(gamefs.FS.stat_key(self._path(h)) or []) != list(st):
                    return False
                if not os.path.exists(self._backup_path(h)):
                    return False
            for p, st in code.items():
                if list(gamefs.FS.stat_key(p) or []) != list(st or []):
                    return False
        except OSError:
            return False
        return True

    def code_files(self):
        """替换可能改的游戏代码文件（热更新程序集各副本、乐园小人那份、国际服 GameAssembly.dll）。"""
        ps = set((self.state.get('hotfix') or {}).keys())
        try:
            ps.update(self._code_patch().copies(self.data_dir))
        except Exception:
            pass
        if not self.is_intl():
            try:
                ps.update(parkpatch.copies(self.data_dir))
            except Exception:
                pass
        return sorted(ps)

    def _recover_backup(self, h, rec):
        """游戏里还是本工具写的那份、备份却丢了：从官方取回原版补成备份（也补「卸载保留」的副本）。成功返回 True。
        2026-12-18 手机体检包：卸载重装工具后，早期建的备份没有保留副本，主数据等 4 个文件的原版丢了。以前整体替换前的
        整理和「全部还原」都直接删掉记录：游戏里留着改过的文件，下次替换还会把它当原版存成备份，原版就再也找不回。"""
        try:
            row = self._row_by_h(h, rec.get('name'))
            if row is None:
                return False
            raw = self._fetch_original(row)
            if raw is None or not self._verify(row, raw):
                return False
            self._write_backup(self._backup_path(h), raw)
            self._mirror_put(h, raw)
            self.log(f'{rec.get("name") or h} 的原版备份丢了，已从官方资源服务器取回')
            return True
        except Exception as ex:
            self.log(f'取回 {rec.get("name") or h} 的原版失败：{ex}', 'debug')
            return False

    def _restore_file(self, h, rec, p, bp):
        """把本工具改过的文件还原成替换前的样子（备份原样拷回；替换前是别的 Mod 改过的，就回到 Mod 版）。"""
        gamefs.FS.copy_in(bp, p)

    def _put_back(self, items):
        """[(h, 记录)] 里还是工具写的那份、备份也完整的，拷回原版。按顺序返回 'back' 拷回了 /
        'gone' 被游戏换掉或没了，不动 / 'bad' 备份丢了或不完整，还没处理。"""
        def one(it):
            h, rec = it
            p, bp = self._path(h), self._backup_path(h)
            try:
                cur = gamefs.FS.read(p) if gamefs.FS.getsize(p) >= 0 else None
            except OSError:
                cur = None
            if cur is None or sha1(cur) != rec['new']:
                return 'gone'
            if not self._backup_ok(h, rec):
                return 'bad'
            self._restore_file(h, rec, p, bp)
            return 'back'
        items = list(items)
        out = _each(one, items)
        self._fetch_ahead([x for x, got in zip(items, out) if got == 'bad'])
        return out

    def _fetch_ahead(self, items):
        """备份丢了的不止一个时（重装过工具）：先同时下载官方原版进缓存，后面逐个恢复时直接用，不用一个一个等。
        头几个都失败、又等了很久 = 没网：剩下的十分钟内不再试，不让人干等。"""
        if self.is_intl() or len(items) < 2:
            return
        rows = [r for r in (self._row_by_h(h, rec.get('name')) for h, rec in items) if r]
        self.log(f'有 {len(rows)} 个文件的原版备份丢了，正在从官方资源服务器取回…', 'info')
        t0, okd, bad = time.time(), [], []
        fails = self.__dict__.setdefault('_fetch_fails', {})

        def one(row):
            if len(bad) >= 4 and not okd and time.time() - t0 > 20:
                fails.setdefault(row['h'], time.time())
                return
            try:
                (okd if self._fetch_original(row) is not None else bad).append(1)
            except Exception:
                bad.append(1)
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(one, rows))

    def _row_by_h(self, h, name=None):
        rows = self._rows()
        row = rows.get(name) if name else None
        if row is not None and row['h'] == h:
            return row
        return next((r for r in rows.values() if r['h'] == h), None)

    def _revert_files(self, hs):
        """把这些缓存文件原样拷回（被游戏更新过的不动）。返回拷回的个数。"""
        n = 0
        files = self.state.get('files', {})
        items = [(h, files[h]) for h in dict.fromkeys(hs) if files.get(h)]
        for (h, rec), got in zip(items, self._put_back(items)):
            p, bp = self._path(h), self._backup_path(h)
            if got == 'back':
                n += 1
            elif got == 'bad':
                if not self._recover_backup(h, rec):
                    self.log(f'{rec.get("name") or h} 的原版备份丢了或不完整，也没能取回原版，这个文件没还原', 'warn')
                    self._stuck[h] = rec              # 记录留着，以后还能再试
                    continue
                self._restore_file(h, rec, p, bp)
                n += 1
            if os.path.exists(bp):
                os.remove(bp)
            self._mirror_drop(h)
            files.pop(h, None)
        return n

    def _apply_locked(self, swaps, progress, only=None, auto=False):
        """only=None 整套；only=组集合：只重新生成这些组的文件，主数据和游戏代码按完整方案重算。
        auto=True（一键替换的增量模式）：没选中的组设置没变，直接用当前设置；
        auto=False（「只替换选中的」）：没选中的组保持游戏里现在的样子（用上次替换时的设置）。"""
        prev = json.loads(json.dumps(self.state or {}))
        keep = {}                       # 部分替换时没选中、原样保留的文件记录
        saved = None                    # 部分替换时临时换掉的设置（结束后恢复）
        temp = {}
        self._intact = None             # 整体替换时：上次写的、还完好的文件（见 _settle_files）
        self._stuck = {}
        # 增量记录：先按当前设置算好各组签名（下面会临时换掉设置），这次写完后游戏里应是的签名 = 选中组用新的、其它沿用
        self._inc_only = None
        cur_sigs = self.group_sigs(swaps)
        self._inc_env = self.inc_env()
        old_inc = prev.get('inc') if isinstance(prev.get('inc'), dict) else {}
        old_ok = old_inc.get('ver') == INC_VER and old_inc.get('env') == self._inc_env and not prev.get('inc_dirty')
        if only is None:
            self._inc_target = dict(cur_sigs)
        else:
            base = dict(old_inc.get('sigs') or {}) if old_ok else {}
            self._inc_target = {g: s for g, s in base.items() if g not in only}
            self._inc_target.update({g: s for g, s in cur_sigs.items() if g in only})
            # 没选中的组沿用上次记的签名（auto 时按理和当前一样；不一样说明漏选了，写完后的自校验会查出来）
        self._inc_skip = set()
        self._inc_contrib = {}
        self.state['inc_dirty'] = True          # 正常写完才清掉；中途出错下次整套重做
        self.state['inc_started'] = time.time()  # 界面「上次替换没有正常完成」按它认是不是同一次（2026-12-21）
        self.state.pop('fp', None)              # 7. 界面的「设置没变就跳过」指纹作废（server._do_apply 写完才重新记）
        self._save_state()
        self._inc_only = set(only) if only is not None else None
        if only is None:
            # 2026-12-11 提速：不再整体还原（几百个文件从备份拷回、删备份，算完再备份、全部重写）。
            # 只还原游戏代码补丁；上次写进去、现在还完好的文件留在游戏里（原版在备份里，_read_orig 读备份），
            # 写入时内容没变的跳过，不再生成的才还原（见 _apply_inner 的写入段）。
            self._revert_code_locked()
            self._intact = self._settle_files()
            eff = swaps
            sel = swaps
        else:
            prev_applied = swap_list(prev.get('applied') or [])
            prev_classic = [(str(a), str(c)) for a, c in prev.get('classic') or []]
            if auto:
                # 一键替换的增量模式：没选中的组设置没变，直接用当前设置；只把自定义卡面、战场背景限制到选中的
                # （这两项按 self.custom_cards / self.stages 生成文件），全部的另存一份给联动风格让位、写状态用
                eff = list(swaps)
                sel = [x for x in eff if self.group_of(x[0], x[2]) in only]
                saved = {k: getattr(self, k) for k in ('custom_cards', 'stages')}
                cc_all = norm_custom_cards(self.custom_cards)
                self.custom_cards = {c: v for c, v in cc_all.items() if f'customcard:{c}' in only}
                self._eff_custom_cards = cc_all
                st_all = stagemod.norm_stages(self.stages)
                self.stages = {k: v for k, v in st_all.items() if f'stage:{k}' in only}
                self._eff_stages = st_all
            else:
                # 没选中的组保持现在游戏里的样子，选中的组按新方案
                eff = [x for x in prev_applied if self.group_of(x[0], x[2]) not in only] + \
                      [x for x in swaps if self.group_of(x[0], x[2]) in only]
                home_targets = {x[0] for x in eff if x[2] == ('home',)}
                eff_clean = []
                for a, b, parts in eff:
                    if parts not in (('home',), SLEEVE_PARTS) and a in home_targets and wants(parts, 'home'):
                        keep_p = tuple(k for k in (parts or PART_KEYS) if k != 'home')
                        if not keep_p:
                            continue
                        eff_clean.append((a, b, keep_p))
                    else:
                        eff_clean.append((a, b, parts))
                eff = eff_clean
                sel = [x for x in eff if self.group_of(x[0], x[2]) in only]
                saved = {k: getattr(self, k) for k in ('classic', 'card_art', 'card_style', 'card_quiet',
                                                       'card_style_keepvoice', 'card_style_voice', 'card_faces',
                                                       'custom_cards', 'foil_scenes', 'avatar', 'stages',
                                                       'stage_swaps')}
                if 'avatar' not in only:        # 乐园小人没选中：保持游戏里现在的样子
                    self.avatar = [tuple(x) for x in prev.get('avatar') or [] if len(x) == 3]
                self.classic = [x for x in prev_classic if f'skin:{x[0]}' not in only] + \
                               [(str(a), str(c)) for a, c in (saved['classic'] or []) if f'skin:{a}' in only]
                prev_custom = norm_custom_cards(prev.get('custom_cards'))
                eff_custom = {cid: v for cid, v in prev_custom.items() if f'customcard:{cid}' not in only}
                eff_custom.update({cid: v for cid, v in norm_custom_cards(saved['custom_cards']).items()
                                   if f'customcard:{cid}' in only})
                self.custom_cards = {cid: v for cid, v in eff_custom.items() if f'customcard:{cid}' in only}
                self._eff_custom_cards = eff_custom
                prev_st = stagemod.norm_stages(prev.get('stages'))
                eff_st = {k: v for k, v in prev_st.items() if f'stage:{k}' not in only}
                eff_st.update({k: v for k, v in stagemod.norm_stages(saved['stages']).items() if f'stage:{k}' in only})
                self.stages = {k: v for k, v in eff_st.items() if f'stage:{k}' in only}
                self._eff_stages = eff_st
                # 场景互换只改主数据（每次按完整方案重算）：没选中的场地保持游戏里现在的样子
                prev_ss = stagemod.norm_stage_swaps(prev.get('stage_swaps'))
                eff_ss = {k: v for k, v in prev_ss.items() if f'stageswap:{k}' not in only}
                eff_ss.update({k: v for k, v in stagemod.norm_stage_swaps(saved['stage_swaps']).items()
                               if f'stageswap:{k}' in only})
                self.stage_swaps = eff_ss
                if 'cards' not in only:
                    self.card_art = [int(c) for c in prev.get('card_art') or []]
                    self.card_style = norm_styles(prev.get('card_style'))
                    self.card_quiet = [int(c) for c in prev.get('card_quiet') or []]
                    self.card_style_keepvoice = [int(c) for c in prev.get('card_style_keepvoice') or []]
                    self.card_style_voice = True
                    self.card_faces = norm_faces(prev.get('card_faces'))
                    self.foil_scenes = norm_foil_scenes(prev.get('foil_scenes'))
            # 4. 「只替换选中的」：没选中的组用的是游戏里现在的（旧）设置，选中组的结果可能受它们影响（跨组：比如没应用的
            # 新换皮 X←A 让 A 不挂边框）。选中组的签名按这次实际用的设置算；和按当前全部设置算的不一样，下次一键替换必须重做
            if not auto:
                try:
                    eff_sigs = self.group_sigs(eff)
                except Exception:
                    eff_sigs = None          # 算不出来（旧方案里有已删的 Mod 等）：选中组都记成下次必须重做，别在这里抛出去
                for g in only:              # 抛出去的话前面换上的临时设置不会恢复（try/finally 在后面才开始）
                    if eff_sigs is None:
                        self._inc_skip.add(g)
                        continue
                    if g in eff_sigs:
                        self._inc_target[g] = eff_sigs[g]
                    if eff_sigs.get(g) != cur_sigs.get(g):
                        self._inc_skip.add(g)
            temp = {k: getattr(self, k) for k in saved}     # 这次临时设的对象（结束时只恢复还是它们的）
            # 只还原选中组的文件 + 主数据（所有组共用，每次按完整方案重算）+ 游戏代码补丁
            # 下面要直接改游戏里的文件了：之后不能再取消（2026-12-21）。在这之前取消，临时设置靠外层 finally 恢复
            try:
                self._cancel_close()
            except Cancelled:
                for k, v in saved.items():
                    if getattr(self, k) is temp.get(k):
                        setattr(self, k, v)
                self._eff_custom_cards = self._eff_stages = None
                self._inc_only = None
                raise
            files = self.state.get('files', {})
            drop = []
            for h, rec in files.items():
                g = rec.get('group') or self._guess_group(rec['name'], prev_applied, prev_classic)
                gs = set(rec.get('groups') or ([g] if g else []))
                if rec['name'] == MASTER_NAME or g in only or gs & only:
                    drop.append(h)
                else:
                    keep[h] = dict(rec, group=g) if g else dict(rec)
            self._revert_files(drop)
            if self.state.get('hotfix'):
                filememo.call(self._code_patch().__name__ + '.revert', self._code_patch().revert, self.state['hotfix'])
                self.state['hotfix'] = {}
            try:
                filememo.call('hotfix.repair', hotfix.repair, self.data_dir)
            except Exception:
                pass
            self._save_state()
        try:
            memuse.wipe(self._spool_dir())
            res = self._apply_inner(swaps if only is None else eff, sel, progress, only, keep, prev)
        finally:
            pool = getattr(self, '_classic_pool', None)
            if pool is not None:                         # 预开的子进程没用上（中途出错等）：关掉
                self._classic_pool = None
                pool.shutdown(wait=False, cancel_futures=True)
            if saved:
                # 5. 2026-12-14 复核：替换期间界面改了自定义卡面/战场背景等（set_custom_cards、载入配置都不拦），
                # 属性已经换成新对象：不能再恢复成开始时的旧值，不然新设置永远写不进去
                for k, v in saved.items():
                    if getattr(self, k) is temp.get(k):
                        setattr(self, k, v)
            self._inc_only = None
            self._eff_custom_cards = None
            self._eff_stages = None
        # 正常写完：记下这次之后游戏里各组是按什么设置生成的，清掉「未收尾」标记
        skip = set(self._inc_skip)
        if only is not None and old_ok:
            skip |= set(old_inc.get('skip') or []) - set(only)
        elif only is not None:
            skip |= set(self._inc_target)       # 没有可信的旧记录：都当作要重做（下次整套）
        self.state['inc'] = {'ver': INC_VER, 'env': self._inc_env, 'sigs': self._inc_target, 'skip': sorted(skip)}
        self.state['inc_dirty'] = False
        self._save_state()
        return res

    @staticmethod
    def _classic_yields(swaps):
        """一代主战者让给普通换皮的部分：{目标: {部分}}。"""
        out = {}
        for a, _, parts in swaps:
            if parts and parts not in (('home',), SLEEVE_PARTS) and not wants(parts, 'model'):
                out.setdefault(str(a), set()).update(p for p in parts if p != 'subtitle')
        return out

    def _classic_donor_models(self, plan, results, donors):
        return {a: (b, results.get(k, (None,))[0]) for k, (a, b, nb, na) in enumerate(plan)
                if (a, b, self.CLASSIC_DONOR_PARTS) in donors and na == f'Prefabs/LeaderSkin/class_{a}'}

    def _apply_inner(self, swaps, sel, progress, only, keep, prev):
        """swaps：完整生效的方案（主数据、代码补丁按它算）；sel：这次要重新生成文件的部分。"""
        self._stage_swap_skipped, self._stage_swap_rows = [], 0
        if self.meta_status()['broken']:
            raise RuntimeError('游戏的资源索引现在处于被重置的状态，请先在顶部点“一键恢复”，再进行替换')
        self.backup_meta_if_healthy()
        rows = self._rows()
        os.makedirs(self.backup_dir, exist_ok=True)
        report = []
        stats = {'changed': 0, 'skipped': 0, 'failed': 0, 'too_big': 0, 'labels': 0, 'no_target': 0, 'native': 0}
        # 普通换皮包含主战者模型的目标，一代主战者整个让出来；只换了一部分（比如只换「对战立绘」用二代原生的开战立绘，
        # 2026-12-01 用户：「让一代的巴巴洛丝兼容二代的巴巴洛丝的开战立绘」）时一代照常做，只跳过那几部分
        user_targets = {a for a, _, parts in swaps if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
        self._classic_yield = self._classic_yields(swaps)
        donors = self._classic_donor_swaps(user_targets)
        sel_donors = donors if only is None else [d for d in donors if f'skin:{d[0]}' in only]
        self._plan_groups = []
        self._classic_pool = self._classic_prewarm(only)
        plan, results, total = self._compute(sel + sel_donors, rows, stats, progress, self._apply_cancel)
        self._cancel_point()
        plan_groups = getattr(self, '_plan_groups', [])
        groups = _GroupLog()            # 哈希 → 组（写进状态记录，下次可以只替换某一组）；contrib 记下所有写过它的组

        # 借来的模型包（一代骨骼写在它上面）：{A: (底子 ID, 明文 或 None)}
        donor_models = self._classic_donor_models(plan, results, donors)
        files = memuse.Files(self._spool_dir())       # 取内容要用 memuse.data()
        ks = [k for k in sorted(results) if results[k][0] is not None]
        sealed, sp = {}, memuse.Spool(self._spool_dir())
        while ks:                       # 一批一批加密，加密完就丢掉明文（以前两份都留到最后，内存多一倍）
            part, ks = ks[:32], ks[32:]
            sealed.update(zip(part, _each(lambda k: sp.hold(xor_file(memuse.data(results[k][0]), rows[plan[k][3]]['e'])), part)))
            for k in part:
                results[k] = (True,) + tuple(results[k][1:])
        for k in sorted(results):
            a, b, nb, na = plan[k]
            fitted, notes, add = results[k]
            report.extend(notes)
            for sk, v in add.items():
                stats[sk] = stats.get(sk, 0) + v
            if add.get('skipped') or add.get('failed') or add.get('too_big') or add.get('kept_voice') or add.get('kept'):
                # 结果取决于下载状态 / 偶发失败：这组下次一键替换也重做（增量替换）
                self._inc_skip.add(plan_groups[k] if k < len(plan_groups) else
                                   self.group_of(a, next((p for x, y, p in sel + sel_donors if x == a and y == b), None)))
            if fitted is not None:
                dst = rows[na]
                files[dst['h']] = (na, sealed.pop(k))
                if k < len(plan_groups):
                    groups[dst['h']] = plan_groups[k]
                else:
                    parts = next((p for x, y, p in sel + sel_donors if x == a and y == b), None)
                    groups[dst['h']] = self.group_of(a, parts)
        self._cache_prune()
        frame_groups = {}
        frame_slots = self._classic_frame_slots(rows, user_targets, swaps)
        kept = []
        before_classic = dict(files)
        self._cancel_point()
        if only is None:
            classic_done = self._classic_files(rows, user_targets, files, stats, report, progress, total,
                                               donor_models, frame_slots, frame_groups)
        else:
            all_classic = list(self.classic or [])
            orig_classic = self.classic
            self.classic = part_classic = [x for x in all_classic if f'skin:{x[0]}' in only]
            before = set(files)
            try:
                classic_done = self._classic_files(rows, user_targets, files, stats, report, progress, total,
                                                   donor_models, frame_slots, frame_groups)
            finally:
                if self.classic is part_classic:     # 期间界面改了一代主战者方案：用新的，别恢复成旧的
                    self.classic = orig_classic
            kept = [x for x in (prev.get('classic') or []) if f'skin:{x[0]}' not in only]
            classic_done = kept + list(classic_done)
        new_classic = [x for x in classic_done if x not in kept]
        for h, (na, _) in files.items():
            if h not in groups or before_classic.get(h) is not files[h]:
                if h in frame_groups:
                    g = frame_groups[h]
                else:
                    a = next((str(x[0]) for x in new_classic if is_skin_asset(na, str(x[0]))), None)
                    a = a or next((str(x[0]) for x in classic_done if is_skin_asset(na, str(x[0]))), None)
                    g = f'skin:{a}' if a else None
                if h not in groups:
                    groups[h] = g
                else:
                    groups.touch(h, g)       # 一代写在了别的项生成的包上（借来的底子模型等）
        self._custom_card_files(rows, files, groups, stats, report, progress, total)
        before_x = dict(files)
        if progress and self.card_style:
            progress(max(0, total - 1), total, '卡牌风格：准备要写的文件…')
        self._xstyle_files(rows, files, groups, stats, report)
        for h in files:
            if before_x.get(h) is not files[h]:
                groups.touch(h, 'cards')     # 联动风格写的、或校正过卡面引用的（可能是别的项生成的材质）
        self._stage_files(rows, files, groups, stats, report, progress, total)
        for a, b, _ in (donors if only is None else sel_donors):
            report.append(f'一代主战者：{self._skin_label(a)} 是特殊皮肤，模型借用了普通皮肤 {self._skin_label(b)} 的底子，'
                          f'进化和超进化改用通用效果')

        # 主数据：字幕/名字 + 让原皮肤按来源的豪华进化方式演出（BaseSkinId/SkinType），保持文件大小不变
        mrow = rows.get(MASTER_NAME)
        self._vsown_ids = []
        self._cancel_point()
        if progress:
            progress(max(0, total - 1), total, '改写主数据（名字、字幕、演出设置）…')
        if mrow:
            mdata = self._read_orig(mrow)
            if mdata:
                out, n_labels, n_evo = self._rewrite_master(mdata, swaps + donors, classic_done, donors, frame_slots)
                if not (n_labels or n_evo):
                    self._vsown_ids = []
                if n_labels or n_evo:
                    fitted = fit_size('master', out, mrow['l'])
                    if fitted is None:
                        self._vsown_ids = []
                        report.append('主数据：改完后放不下，跳过字幕与进化演出设置')
                    else:
                        files[mrow['h']] = (MASTER_NAME, xor_file(fitted, mrow['e']))
                        stats['labels'] = n_labels
                        stats['evolve'] = n_evo
                        if n_evo and swaps:
                            report.append('主数据：已让原皮肤按来源皮肤的方式加载进化演出/战斗边框/进化点插图，并同步立绘摆放位置')
                        if self.card_art:
                            report.append(f'卡面：{len(self.card_art)} 张卡显示成动态异画（普通版和闪卡版都换）')
                            if self.quiet_effective():
                                report.append(f'卡面：其中 {len(self.quiet_effective())} 张关掉了入场立绘演出')
                        # 2026-12-11：只算真正生效的。联动风格（811xxxxx 编号，xstyle.looks_like_xstyle）没写进去的（缺数据包、手机版不提供、
                        # 同一张卡以动态异画/自定义卡面为准）不算，以前把它们也算进来，缺包时报告还说换成了。
                        x_eff = self.xstyles_effective()
                        n_style = sum(1 for c, s in (self.card_style or {}).items()
                                      if not xstyle.looks_like_xstyle(s) or int(c) in x_eff)
                        if n_style:
                            report.append(f'卡牌风格：{n_style} 张卡换成了指定的风格')
                        if self.names:
                            report.append(f'卡牌改名：{len(self.names)} 张卡的卡名已改')
                        if self.avatar and getattr(self, '_avatar_rows', 0):
                            report.append(f'乐园小人：{getattr(self, "_avatar_rows", 0)} 处装扮显示成了别的模型')
                        if self.frame_gold and getattr(self, '_gold_rows', 0):
                            report.append('暗金卡框：已让有暗金框版本的卡显示官方暗金框（其它卡保持默认）')
                        if self.faces_effective():
                            report.append(f'卡面互换：{len(self.faces_effective())} 张卡显示成了别的卡的卡面'
                                          + (f'，其中 {self._face_names} 张名字也换了' if getattr(self, '_face_names', 0) else ''))
                        for a, b in getattr(self, 'faces_skipped', []):
                            report.append(f'卡面互换：{a} 是随从（有进化后的卡面），{b} 没有进化卡面，这组跳过了')
                        if getattr(self, '_stage_swap_rows', 0):
                            report.append(f'场景互换：{len(self.stage_swaps) - len(self._stage_swap_skipped)} 个场地换成了别的场景'
                                          '（对战时加载来源场景，开场演出、场景音效一起换）')
                for t, why in getattr(self, '_stage_swap_skipped', None) or []:
                    report.append(f'场景互换：{t} 号场地没换（{why}）')
        # 2026-12-11：选了联动风格但没下载数据包的卡，替换时只能保持原版。放在主数据那段外面：哪怕这次主数据没改，也要告诉用户。
        x_miss = self.xstyles_missing()
        if x_miss:
            try:
                x_lab = self._labels(rows)[0]
            except Exception:
                x_lab = {}         # 只是报告里的卡名，读不到就写卡 ID，别因此让替换失败
            x_names = '、'.join(str(x_lab.get(f'CN_{c}') or c) for c in x_miss)
            # 复核 2026-12-11：数据包下载过、但版本旧没有这个风格时也会走到这里，不能一律说「还没有下载」
            if xstyle.available():
                report.append(f'卡牌风格：{x_names} 选的是联动风格，但现有的联动风格数据包里没有这些风格，这次保持原版；'
                              f'到「卡牌风格」页重新下载最新的数据包，下载好后再点「一键替换」')
            else:
                report.append(f'卡牌风格：{x_names} 选的是联动风格，但还没有下载联动风格数据包，这次保持原版；'
                              f'到「卡牌风格」页点「下载联动风格数据包」，下载好后再点「一键替换」')

        # 增量替换的防漏改：这次生成的文件也属于没选中的组（多项共用一个文件、新加的项写到了别的项的文件上）→ 退回整套
        self._inc_contrib = contrib = {h: set(v) for h, v in groups.contrib.items()}
        if mrow and mrow['h'] in files:
            contrib[mrow['h']] = {'master'}
        if only is not None and _inc_guard():
            clash = sorted(short(keep[h].get('name', h)) for h in files if h in keep)
            extra = sorted({g for h in files for g in contrib.get(h, ()) if g != 'master' and g not in only})
            if clash or extra:
                raise NeedFull('这次要改的文件也属于没改的项（' + '、'.join((clash + extra)[:4]) + '），只重做一部分会漏改')

        # 写入：先备份原文件，再原子替换。之后不能再取消（2026-12-21）
        self._cancel_close()
        if progress:
            progress(total - 1, total, '写入游戏文件…')
        inc_target = getattr(self, '_inc_target', None) or {}
        inc_glob = self._global_sig(inc_target)
        written = {}
        code_rec = {}
        try:
            card_code = self.uses_foil_code()
            home_voice = self.home_voice_map(swaps, rows)
            gold_code = bool(self.frame_gold and self._can_gold() and getattr(self, '_gold_rows', 0))
            foil_scenes = norm_foil_scenes(self.foil_scenes)
            if foil_scenes and not self._can_foil():
                # 手机国际服没有 GameAssembly.dll 可改（界面上已灰掉），配置里带着别处的设置时直接忽略
                self.log('普卡显示为闪卡：手机国际服暂不支持，这次没有生效')
                foil_scenes = ()
            has_master = MASTER_NAME in {n for n, _ in files.values()}
            evo_ids = self.evo1_ids(swaps, classic_done)
            # 一代主战者「进化后立绘」（圣辉女剑士进化后面罩抬起，2026-12-08）：装了这种一代主战者才改游戏代码
            zevo = self.classic_zevo_wanted(classic_done)
            diag = bool(self.diag_battle) and not self.is_intl()
            diag_off = not diag and not self.is_intl() and self.diag_applied()     # 关掉后要把打过的诊断补丁摘掉
            tracker = self.tracker_wanted()
            trk_off = not tracker and not self.is_intl() and (self.tracker_applied() or self.tracker_outdated())
            vsown = [] if self.is_intl() or not has_master else list(getattr(self, '_vsown_ids', None) or [])
            want_code = (((card_code or home_voice or gold_code) and has_master) or foil_scenes or evo_ids or diag or zevo
                         or vsown or tracker)
            if want_code or (not self.is_intl() and (self.park_rules() or self.title_code())):
                self._phone_seed(report)
            else:
                # 只换皮、不改游戏代码时也查一遍：游戏更新了安装包、旧代码被旧版工具抬过版本号的话一进游戏就闪退，
                # 和这次换了什么无关。打开工具时游戏正开着会跳过那次检查（server._fix_phone_stale_code），这里补上（2026-12-17）
                self._phone_fix_stale(report)
            # 上次打过「进化后立绘」补丁、这次不要了（那位一代主战者换下来了）：也要走一遍把它摘掉
            zevo_off = not zevo and not self.is_intl() and bool(self.state.get('classic_zevo'))
            vsown_off = not vsown and not self.is_intl() and bool(self.state.get('vsown'))   # 名单清空了：把补丁摘掉
            if want_code or diag_off or zevo_off or vsown_off or trk_off:
                # 卡面异画的人物动画按卡 ID 加载：改游戏代码让普通卡按主数据里的映射去找异画的动画；
                # 主页插画的语音包按插画 ID 加载：同一张映射表，让没有语音的插画去加载来源插画的语音包；
                # 暗金卡框：战场上只按 StyleId 查表改成带 CardId 校验，阻止未装备风格的普通卡变暗金框；
                # 普卡变闪卡：仅拦截指定场景的视觉展示与全金卡组牌堆特效，不动抽卡包与合成数据
                patch = self._code_patch()
                code_rec, bad, skipped = filememo.call(
                    patch.__name__ + '.apply', patch.apply, self.data_dir,
                    card=bool(card_code and has_master),
                    home=bool(home_voice and has_master),
                    frame_gold=bool(gold_code and has_master),
                    foil_scenes=foil_scenes,
                    # 进化卡牌位置、诊断、进化后立绘只有国服的补丁有；国际服的 apply 不认这几个参数
                    # （2026-12-09 用户转来的国际服日志：从 12-06 起每次一键替换都报 unexpected keyword argument 'evo_ids'）
                    **({'evo_ids': evo_ids, 'diag': diag, 'zevo': zevo, 'vsown_ids': vsown,
                        'tracker': tracker} if not self.is_intl() else {}),
                )
                for p, why in bad:
                    report.append(f'游戏代码：认不出 {p}（{why}），这份没改，卡面效果或主页语音可能不完整')
                for p, ver, why in skipped:
                    # 旧版本热更新副本（游戏按版本号只加载最新的那份），改不动不影响游戏，不当失败报给用户
                    self.log(f'游戏代码：旧版本副本 {".".join(map(str, ver)) if ver else "?"} 当前游戏不会加载，'
                             f'已跳过（{why}）')
                if code_rec:
                    all_items = [it for its in code_rec.values() for it in (its if isinstance(its, list) else [its])]
                    wrote_il = any(isinstance(it, dict) and 'off' in it for it in all_items)
                    wrote_foil = any(isinstance(it, dict) and 'foil' in it for it in all_items)
                    wrote_evo = any(isinstance(it, dict) and 'evo' in it for it in all_items)
                    parts_desc = []
                    if card_code and has_master and (not bad or wrote_il):
                        parts_desc.append('让普通卡也加载异画的人物动画')
                    if home_voice and has_master and (not bad or wrote_il):
                        parts_desc.append('让没有语音的主页插画加载来源插画的语音')
                    if gold_code and has_master and (not bad or wrote_il):
                        parts_desc.append('修复战场非暗金卡误变暗金边框')
                    if foil_scenes and wrote_foil:
                        sc_txt = '、'.join(FOIL_SCENE_LABELS.get(s, s) for s in foil_scenes)
                        parts_desc.append(f'普卡显示为官方闪卡（仅生效于：{sc_txt}，不影响抽卡包）')
                    if evo_ids and wrote_evo:
                        parts_desc.append(f'{len(evo_ids)} 个主战者使用一代进化动画（进化卡牌放左上角）')
                    if zevo and any(isinstance(it, dict) and it.get('zevo') for it in all_items):
                        parts_desc.append('一代主战者进化后换成进化后的立绘')
                    if vsown and any(isinstance(it, dict) and it.get('vsown') for it in all_items):
                        parts_desc.append(f'{len(vsown)} 个主战者的对战开场立绘改成替换后的')
                    if diag and wrote_evo:
                        parts_desc.append('诊断：开局被踢回标题时把原因写进游戏日志')
                    if tracker and any(isinstance(it, dict) and it.get('tracker') for it in all_items):
                        parts_desc.append('记牌器：自己的卡组和牌写进游戏日志')
                    if parts_desc:
                        report.append(f'游戏代码：已修改 {len(code_rec)} 份（{"；".join(parts_desc)}）')
                if home_voice and has_master:
                    report.append(f'主页插画：{len(home_voice)} 张原本没有语音（{"、".join(home_voice)}），'
                                  f'已改成直接播放来源插画的语音和台词')
            park_rules = [] if self.is_intl() else self.park_rules()
            if self.avatar_morph_rules() and self.is_intl():
                report.append('乐园小人：国际服没有热更新代码，「无变身套装替换」这次没有生效')
            if not self.is_intl():
                try:
                    title = self.title_code()
                    n_pk, pk_bad, pk_skip = filememo.call('park.apply', parkpatch.apply, self.data_dir, park_rules, title)
                    for p0, why in pk_bad:
                        report.append(f'乐园小人：认不出游戏代码 {p0}（{why}），「无变身套装替换」没生效')
                    for p0, why in pk_skip:
                        self.log(f'乐园小人：旧版本代码副本 {p0} 当前游戏不会加载，已跳过（{why}）')
                    park_done = list(parkpatch.applied_rules(self.data_dir)) if park_rules else []
                    n_m = sum(1 for r in park_done if r[0] == parkpatch.MORPH)
                    n_f = sum(1 for r in park_done if r[0] == parkpatch.COLORFIX)
                    if n_m:
                        report.append(f'乐园小人：{n_m} 件上衣穿上后显示成变身套装（只有自己的屏幕上看得到）')
                    if n_f:
                        report.append(f'乐园小人：{n_f} 套套装换成了配色更少的套装，穿着对方没有的配色时自动改用默认配色（不会白模）')
                    title_done = parkpatch.applied_title(self.data_dir) if title else None
                    if title and title_done:
                        report.append(self._title_report(title_done))
                    elif title:
                        report.append('登录界面：游戏代码没改成（' + ('；'.join(w for _p, w in pk_bad) or '认不出游戏代码') + '）')
                except Exception as ex:
                    park_done, title_done = [], None
                    if park_rules:
                        report.append(f'乐园小人：「无变身套装替换」写入游戏代码失败（{ex}）')
                    if self.title_code():
                        report.append(f'登录界面：写入游戏代码失败（{ex}）')
            else:
                park_done, title_done = [], None
                if titlescreen.norm_cfg(self.title_screen)['mode'] != 'off':
                    report.append('登录界面：国际服没有热更新代码，这次没有生效')
            self._park_done = park_done
            self._title_done = title_done
            self._apply_title_image(report, title_done)
            self._phone_sync()
            intact = getattr(self, '_intact', None) or set()
            old_files = self.state.get('files', {})
            n_same = 0

            def put(item):
                """写一个文件。返回 (状态记录, 是不是本来就一样)；原版没了不能动的返回 None。"""
                h, (name, enc) = item
                enc = memuse.data(enc)
                same = False
                if h in self._stuck:
                    return None               # 原版没了，不能再往上写（会把改过的当原版备份）
                p, bp = self._path(h), self._backup_path(h)
                rec = old_files.get(h) or {}
                foreign = rec.get('foreign', False)
                new_sha = sha1(enc)
                if h in intact and os.path.exists(bp):
                    # 上次写的还在游戏里、原版在备份里：内容一样就不用再写（2026-12-11 提速）
                    if rec.get('new') == new_sha:
                        same = True
                    else:
                        gamefs.FS.write_atomic(p, enc)
                else:
                    if not (rec and self._backup_ok(h, rec)):
                        if rec and gamefs.FS.getsize(p) >= 0 and sha1(gamefs.FS.read(p)) == rec.get('new'):
                            # 游戏里是工具改过的、备份又坏了：绝不能拿它当原版备份，先取回官方原版；取不回就不动这个文件
                            if not self._recover_backup(h, rec):
                                self.log(f'{name} 的原版备份丢了或不完整，也没能取回原版，这个文件保持现在的样子', 'warn')
                                self._stuck[h] = rec
                                return None
                        else:
                            foreign = self._make_backup(h, name, rows.get(name), p)
                    gamefs.FS.write_atomic(p, enc)
                gl = ['master'] if name == MASTER_NAME else sorted(contrib.get(h) or ([groups[h]] if groups.get(h) else []))
                r = {'name': name, 'new': new_sha, 'group': 'master' if name == MASTER_NAME else groups.get(h),
                     # 写完时的（修改时间, 大小）：下次方案没变时只比它就知道文件还在（quick_intact）
                     'stat': list(gamefs.FS.stat_key(p) or []),
                     # 增量替换：哪些组写的、按什么设置生成的（见 plan_incremental / verify_incremental）
                     'groups': gl, 'sig': self._file_sig(gl, inc_target, inc_glob)}
                if foreign:
                    r['foreign'] = True
                if len(enc) != (rows.get(name) or {}).get('l', len(enc)):
                    r['size'] = len(enc)               # 实验开关写入的更大文件：记下实际大小，_file_ok 认它
                return r, same
            try:
                done = _each(put, files.items())
            except BaseException as ex:
                done = getattr(ex, 'done', [])
                raise
            finally:
                for h, r in zip(files, done):          # 中途出错时，已经写进去的也要有记录
                    if r:
                        written[h] = r[0]
                        n_same += r[1]
            # 上次写过、这次不再生成的文件：拷回原版（部分替换时没选中的组 keep 不动）
            stale = [h for h in intact if h not in files and h not in keep]
            n_back = self._revert_files(stale)
            if intact:
                self.log(f'替换：{n_same} 个文件和游戏里一样没重写，还原了 {n_back} 个不再替换的文件', 'debug')
        finally:
            # 中途出错时，还没处理到的「上次写的文件」仍在游戏里、备份也在：记录要留着，不然以后没法还原
            _int = getattr(self, '_intact', None) or set()
            self._intact = None
            _cur = self.state.get('files', {})
            leftover = {h: _cur[h] for h in _int if h in _cur and h not in written}
            fresh = [v for v in written.values() if v['name'] != MASTER_NAME]
            written = {**self._stuck, **keep, **leftover, **written}
            self.state = {'engine': 'inplace', 'files': written, 'applied': [swap_record(*s) for s in swaps],
                          'grow': bool(self.allow_grow),
                          'card_art': [int(c) for c in self.card_art] if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'card_style': {str(k): int(v) for k, v in self.card_style.items()} if MASTER_NAME in
                          {v['name'] for v in written.values()} else {},
                          # 这次实际写进去的国际服联动风格（手机版 12-10 起不提供，用它判断要不要提示重新替换恢复原版）
                          'xstyles': sorted(self.xstyles_effective()),
                          'card_style_keepvoice': self.keepvoice_effective() if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'card_quiet': sorted(int(c) for c in self.card_quiet if int(c) in {int(x) for x in self.card_art})
                          if MASTER_NAME in {v['name'] for v in written.values()} else [],
                          'card_faces': self.faces_effective() if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'hotfix': code_rec,
                          'foil_scenes': foil_scenes if code_rec else [],
                          'classic_evo1': evo_ids if code_rec else [],
                          'classic_zevo': bool(zevo and code_rec),
                          # 开场 VS 立绘按自己编号加载的名单（2026-12-13）；有这一项说明替换时已经按新规则处理过
                          'vsown': sorted({int(x) for its in (code_rec or {}).values()
                                           for it in (its if isinstance(its, list) else [its])
                                           if isinstance(it, dict) for x in (it.get('vsown') or [])}),
                          'frame_gold': bool(self.frame_gold),
                          'frame_gold_cards': sorted(int(c) for c in self.frame_gold_cards),
                          'card_setfx': self.setfx_effective() if MASTER_NAME in
                          {v['name'] for v in written.values()} else [],
                          'names': {str(k): str(v) for k, v in (self.names or {}).items()},
                          'avatar': [list(x) for x in (self.avatar or [])]
                          if MASTER_NAME in {v['name'] for v in written.values()}
                          or getattr(self, '_park_done', None) else [],
                          'park': [list(x) for x in (getattr(self, '_park_done', None) or [])],
                          'title': list(getattr(self, '_title_done', None) or []) or None,
                          'title_custom': bool(getattr(self, '_title_custom_done', False)),
                          # 写进游戏时的登录界面设置指纹（界面据此显示「已生效 / 未应用」）；没写成记 'failed'
                          'title_sig': self.title_sig() if self._title_ok() else 'failed',
                          'classic': [list(x) for x in classic_done],
                          'classic_frames': bool(self.classic_frames),
                          'classic_noframe': self.classic_noframe_effective(classic_done),
                          # 部分替换时没重做的（kept）还是上次的调整值
                          'classic_adjust': {**{c: v for c, v in (prev.get('classic_adjust') or {}).items()
                                                if c in {str(x[1]) for x in kept}},
                                             **self.classic_adjust_effective([x for x in classic_done if x not in kept])},
                          # 低画质开场 2D 立绘跟着位置调整走（2026-12-13）；部分替换时没重做、又调过入场立绘的沿用旧标记
                          # 2026-12-17 起也管低画质对战里的静态图（战斗头像框的调整）
                          'classic_vsimg_adj': (prev.get('classic_vsimg_adj', 0)
                                                if any(v for c, v in (prev.get('classic_adjust') or {}).items()
                                                       if c in {str(x[1]) for x in kept})
                                                else CLASSIC_VSIMG_ADJ),
                          'custom_cards': norm_custom_cards(
                              getattr(self, '_eff_custom_cards', None) if only is not None else self.custom_cards),
                          'stages': stagemod.norm_stages(
                              getattr(self, '_eff_stages', None) if only is not None else self.stages),
                          'stage_swaps': {k: v for k, v in stagemod.norm_stage_swaps(self.stage_swaps).items()
                                          if int(k) not in {t for t, w in getattr(self, '_stage_swap_skipped', None) or [] if w.endswith('没有下载')}}
                          if MASTER_NAME in {v['name'] for v in written.values()} else {},
                          # 部分替换时没重做的一代主战者还是旧生成方式做的，版本号沿用之前的
                          'classic_algo': (prev.get('classic_algo', '') if kept else classic.ALGO_VER) if classic_done else '',
                          'classic_ident': (prev.get('classic_ident', '') if kept else (self.classic_pack.ident if self.classic_pack else '')) if classic_done else '',
                          'sleeve1_algo': sleeve1.VER,
                          'lsm_cols': LSM_COLS_FIX,
                          # 增量替换的记录（_apply_locked 正常写完后更新、清掉 inc_dirty）和耗时
                          'inc': prev.get('inc'), 'inc_dirty': True, 'timing': prev.get('timing'),
                          'logic': APPLY_LOGIC, 'time': time.time()}
            self._save_state()
        stats['changed'] = len(fresh)
        if stats['native']:
            report.append(f'豪华进化演出：直接使用来源皮肤的原生进化特效（{stats["native"]} 项）、进化音效和战斗边框')
        if stats.get('native_frame'):
            report.append(f'战斗边框与进化点插图：直接使用来源皮肤的原生资源（{stats["native_frame"]} 项）')
        if stats.get('merged'):
            report.append(f'模型自带的进化动作/特效：{stats["merged"]} 个包已并入模型，随模型一起加载')
        if stats['no_target']:
            report.append(f'{stats["no_target"]} 项来源资源在原皮肤里没有对应位置（多为其它模式的图片），保持原样')
        if self._stuck:
            report.append(f'{len(self._stuck)} 个文件的原版备份丢了或不完整、也没能取回原版，这次没动它们，保持现在的样子')
        if progress:
            progress(total, total, '完成')
        self.last_stats = stats
        return stats['changed'], report

    def _spool_dir(self):
        return os.path.join(self.state_dir, 'spool')

    def _compute(self, swaps, rows, stats, progress=None, cancel=None, keep=True):
        """生成每一项要写入的内容（不碰游戏文件，结果进缓存）。返回 (plan, {k: (明文, 日志, 统计)}, total)。
        明文可能暂存在硬盘上，用 memuse.data() 取。keep=False（后台预先计算）：只放进缓存，不留结果；给一组目标时只留它们的。"""
        spool = memuse.Spool(self._spool_dir())

        def hold(k, res):
            if res[0] is None or keep is True or (keep and plan[k][0] in keep):
                return (spool.hold(res[0]),) + tuple(res[1:])
            return (None,) + tuple(res[1:])

        plan, plan_groups = [], []
        self._sleeve_fx = {}   # (目标卡背, c1_一代卡背) -> {一代贴图名: (二代贴图名, 是否借来当载体)}（_fit_item 用）
        merges = {}            # (A, 来源模型) -> [并进模型的来源依赖包]
        shares = {}            # (A, 来源包) -> [目标不会加载的来源共享依赖包]（原样并进去，CAB 名不改）
        lsm = self._lsm(rows)
        him_ids = self._him_ids(rows)
        deps = self._deps()
        skin_by_id, home_by_id = self._asset_index(rows)
        mem_srcs, src_ids = {}, {}
        for a, b, parts in swaps:
            grp = self.group_of(a, parts)
            if str(b).startswith(thirdmod.MOD_PREFIX) and parts != SLEEVE_PARTS:
                mf = thirdmod.load_mod(self.mods_dir, b)
                if not mf:
                    stats['no_target'] = stats.get('no_target', 0) + 1
                    continue
                assets = mf.get('assets') or {}
                base = self._mod_base(a, b, rows)
                base_set = skin_by_id.get(base, ()) if base else ()
                # 收集该 Mod 内按 orig_id 分组的资产，支持同一个包内多种来源编号资产各自映射到 a
                for nb, rec in sorted(assets.items()):
                    src_sid = str(rec.get('orig_id') or mf.get('orig_id') or '')
                    if not src_sid:
                        continue
                    if base and src_sid == base and nb in base_set:
                        # 底子皮肤自己的资源：下面按普通换皮排计划，读数据时用 Mod 里的这份
                        if thirdmod.has_mod_asset(self.mods_dir, b, rec):
                            mem_srcs[(a, nb)] = functools.partial(thirdmod.read_mod_asset, self.mods_dir, b, rec)
                            src_ids[(a, nb)] = base
                        continue
                    na = rep(nb, src_sid, a)
                    if BASE_ID_ASSET.search(nb):
                        continue
                    if not wants(parts, categorize(nb)):
                        if na in rows:
                            stats['excluded'] = stats.get('excluded', 0) + 1
                        continue
                    if na not in rows:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    if not thirdmod.has_mod_asset(self.mods_dir, b, rec):
                        stats['skipped'] = stats.get('skipped', 0) + 1
                        self._inc_note_skip(grp)
                        continue
                    mem_srcs[(a, nb)] = functools.partial(thirdmod.read_mod_asset, self.mods_dir, b, rec)
                    src_ids[(a, nb)] = src_sid
                    bound_m, mb_m = model_bound(rows, deps, src_sid)
                    if nb in bound_m:
                        if wants(parts, 'model') and rep(mb_m, src_sid, a) in rows:
                            merges.setdefault((a, mb_m), []).append(nb)
                            stats['merged'] = stats.get('merged', 0) + 1
                        continue
                    plan.append((a, b, nb, na))
                    plan_groups.append(grp)
                    shared = shared_deps(rows, deps, nb, na, src_sid)
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
                if not base:
                    continue
                b = base          # Mod 没带的部分（语音包等）用底子皮肤的，见 _mod_base
            if parts == SLEEVE_PARTS:
                # 卡背：整个材质包（主贴图、动态卡背的遮罩和特效设置）换成来源卡背的，包里的编号改成目标的；
                # 来源引用、目标不会加载的共享特效贴图（Card/Common/Foil/…）并进来（2026-12-01 用户要求加卡背替换）
                tid, fx_merge = b, []
                if str(b).startswith(thirdmod.MOD_PREFIX):
                    # 卡背 Mod（Mod 制作器做的、或别人改好的卡背材质包）：包里是底子卡背 Y 的材质包，
                    # 和二代卡背互换一样改编号放进目标；Y 引用、目标不会加载的闪卡特效贴图包并进来
                    mf = thirdmod.load_mod(self.mods_dir, b)
                    got = thirdmod.sleeve_asset(mf) if mf else None
                    raw = thirdmod.read_mod_asset(self.mods_dir, b, got[1]) if got else None
                    na = f'Sleeve/Materials/sleeve_{a}_M'
                    if raw is None or na not in rows:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    nb = got[0]
                    y = sleeve_id_of(nb)
                    mem_srcs[(a, nb)] = raw
                    src_ids[(a, nb)] = y
                    plan.append((a, b, nb, na))
                    plan_groups.append(grp)
                    shared = shared_deps(rows, deps, nb, na, y) if y != a and nb in rows else []
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
                    continue
                if sleeve1.is_classic(b):
                    # 一代卡背：借一个卡背材质包当底子（目标是静态的就用它自己），主贴图换成一代图案（见 _fit_item）；
                    # 豪华卡背（有动态效果）借二代动态卡背当底子，用到的闪卡贴图包并进来，材质参数改成一代的
                    if not self.sleeve1 or b[len(sleeve1.PREFIX):] not in self.sleeve1.items:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    fxd = self.sleeve1.fx(b)
                    tid = self._sleeve_template(a, rows, anim=bool(fxd))
                    if fxd:
                        spec, fx_merge = self._sleeve_fx_plan(fxd, rows)
                        self._sleeve_fx[(a, b)] = spec
                nb, na = f'Sleeve/Materials/sleeve_{tid}_M', f'Sleeve/Materials/sleeve_{a}_M'
                if nb in rows and na in rows:
                    plan.append((a, b, nb, na))
                    plan_groups.append(grp)
                    shared = (shared_deps(rows, deps, nb, na, tid) if tid != a and not fx_merge else []) + fx_merge
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
                else:
                    stats['no_target'] = stats.get('no_target', 0) + 1
                continue
            frames = frame_native(lsm.get(a), lsm.get(b), parts)
            bound, mb = model_bound(rows, deps, b)
            hb = None
            a_has_home = HOME_PREFAB + a in rows
            if parts != ('home',) and wants(parts, 'home') and a_has_home:
                hb = self._home_source(rows, b, lsm, him_ids)
            for nb in sorted(skin_by_id.get(b, ())):
                if parts != ('home',) and HOME_ASSET.search(nb) and hb and hb != b:
                    continue
                na = rep(nb, b, a)
                if BASE_ID_ASSET.search(nb):
                    if wants(parts, 'evolve'):
                        stats['native'] = stats.get('native', 0) + 1     # 进化特效按 BaseSkinId 直接加载来源皮肤的原生资源
                    continue
                if frames and na not in rows and FRAME_ASSET.search(nb):
                    stats['native_frame'] = stats.get('native_frame', 0) + 1   # 战斗边框/进化点框同样直接用来源的
                    continue
                if nb in bound:
                    # 模型自己的进化时间轴、时间轴里生成的特效：跟着模型走，并进模型的主文件
                    if wants(parts, 'model') and rep(mb, b, a) in rows:
                        merges.setdefault((a, mb), []).append(nb)
                        stats['merged'] = stats.get('merged', 0) + 1
                    elif na in rows:
                        stats['excluded'] = stats.get('excluded', 0) + 1
                    continue
                if not wants(parts, categorize(nb)):
                    if na in rows:
                        stats['excluded'] = stats.get('excluded', 0) + 1   # 用户选择不替换这一部分
                    continue
                if na not in rows:
                    stats['no_target'] = stats.get('no_target', 0) + 1     # 原皮肤没有的来源资源，无法替换
                    continue
                plan.append((a, b, nb, na))
                plan_groups.append(grp)
                shared = shared_deps(rows, deps, nb, na, b)
                if shared:
                    # 来源包引用的共享包（网易做的主页插画把特效材质/贴图拆成了十几个小包），
                    # 游戏只按目标资源的依赖清单加载，目标没有的那些要并进来，否则材质丢失、画面出现紫色色块
                    shares.setdefault((a, nb), []).extend(shared)
                    stats['shared'] = stats.get('shared', 0) + len(shared)
            if hb and hb != b:
                # 主页语音包也要跟着换（2026-12-09 用户：「二代主战替换会连带替换主界面，但是主界面互动语音没换」——
                # 主页索引不收 sound/，插画换成了来源的，语音包还是原来的）
                for nb in sorted(home_by_id.get(hb, ())) + self._home_bank_files(rows, hb):
                    na = rep(nb, hb, a)
                    if na not in rows:
                        stats['no_target'] = stats.get('no_target', 0) + 1
                        continue
                    plan.append((a, hb, nb, na))
                    plan_groups.append(grp)
                    shared = shared_deps(rows, deps, nb, na, hb)
                    if shared:
                        shares.setdefault((a, nb), []).extend(shared)
                        stats['shared'] = stats.get('shared', 0) + len(shared)
        self._plan_groups = plan_groups
        total = len(plan) + 1

        # 先全部过一遍（来源和目标都按原始内容）：改名表要先收齐。
        # 2026-12-20：以前把所有来源都留在内存里，换的皮肤越多占得越多；现在只留前 SRC_KEEP 这么多，其余的用到时再读
        cab_maps, srcs, kept_src = {}, {}, 0

        def source(a, nb):
            d = mem_srcs.get((a, nb))            # 第三方 Mod 的是读取函数，一代卡背等是现成的内容
            if d is None:
                return self._read_orig(rows[nb]) if nb in rows else None
            return d() if callable(d) else d

        def add_cabs(a, data):
            if data and data[:7] == b'UnityFS':
                for cab in bundle_cabs(data):
                    cab_maps.setdefault(a, {})[cab] = 'CAB-' + hashlib.md5(f'{cab}>{a}'.encode()).hexdigest()

        for k, (a, b, nb, na) in enumerate(plan):
            _check(cancel)
            if progress:
                progress(0, total, f'读取 {os.path.basename(nb)}')
            data = source(a, nb)
            add_cabs(a, data)
            if data is None or kept_src + len(data) <= SRC_KEEP:
                srcs[(a, nb)] = data
                kept_src += len(data or b'')
            memuse.done(len(data or b''))
        # 要并进模型的来源依赖包（改名规则和其它来源包一致，模型里对它们的引用才对得上）
        embeds = {}
        for (a, mb), names in merges.items():
            got = []
            for nb in names:
                data = source(a, nb)
                if not data or data[:7] != b'UnityFS':
                    stats['skipped'] = stats.get('skipped', 0) + 1
                    self._inc_note_skip(f'skin:{a}')
                    continue
                add_cabs(a, data)
                got.append((nb, data))
            embeds[(a, mb)] = got
        for (a, nb), names in shares.items():
            for dn in names:
                data = source(a, dn)
                if data and data[:7] == b'UnityFS':
                    embeds.setdefault((a, nb), []).append((dn, data, True))
                else:
                    # 要并进来的共享包读不到（没下载）：结果取决于下载状态，这组下次也重做
                    k0 = next((i for i, x in enumerate(plan) if x[0] == a and x[2] == nb), None)
                    self._inc_note_skip(plan_groups[k0] if k0 is not None and k0 < len(plan_groups) else f'skin:{a}')

        def fit(*args):
            args = list(args)
            if callable(args[6]):
                args[6] = args[6]()
                if args[6] is None:
                    return None, [f'跳过（来源读不到了）：{args[4]}'], {'skipped': 1}
            n = len(args[6])
            try:
                with memuse.gate.room(0.6, functools.partial(_check, cancel)):      # 内存不够时等前面的做完
                    return self._fit_item(*args)
            finally:
                args[6] = None
                memuse.done(n * 3)          # 贴图解开后比文件大得多

        results, todo, futures = {}, [], {}
        video_pool = ThreadPoolExecutor(max_workers=2)    # 视频编码一开始就放到后台线程，和模型包处理全程并行
        try:
            for k, (a, b, nb, na) in enumerate(plan):
                late = (a, nb) not in srcs              # 没留在内存里的：算缓存键时读一次，真要生成时再读一次
                data = source(a, nb) if late else srcs.pop((a, nb))
                dst = rows[na]
                if data is None:
                    results[k] = (None, [f'跳过（来源未下载）：{nb}'], {'skipped': 1})
                    continue
                if not self._file_ok(dst):
                    results[k] = (None, [f'跳过（原皮肤这项没下载）：{na}'], {'skipped': 1})
                    continue
                emb = embeds.get((a, nb), [])
                kv = nb.startswith(HOME_PREFAB) and self.home_voice_borrow(a, b, rows)
                b_eff = src_ids.get((a, nb), b)
                key = self._fit_key(a, b_eff, nb, na, dst, data, cab_maps.get(a, {}), [e[1] for e in emb], kv)
                hit = self._cache_get(key)
                if hit is not None:
                    results[k] = hold(k, hit)
                    hit = None
                    continue
                args = (k, total, a, b_eff, nb, na, functools.partial(source, a, nb) if late else data, dst, cab_maps, emb, progress, cancel, kv)
                if data[:4] == b'CRID':
                    futures[k] = (key, video_pool.submit(fit, *args))
                else:
                    todo.append((k, key, args))
            data = None
            item_workers = min(4, max(1, (os.cpu_count() or 2) // 2))
            free = _free_mem_gb()
            if free:
                item_workers = max(1, min(item_workers, int(free)))       # 每项同时处理时大约要几百 MB
            if len(todo) > 1 and item_workers > 1:
                done_cnt = 0
                with ThreadPoolExecutor(max_workers=item_workers) as item_pool:
                    pending = {item_pool.submit(fit, *args): (k, key) for k, key, args in todo}
                    todo = args = None
                    for fut in as_completed(list(pending)):
                        _check(cancel)
                        k, key = pending.pop(fut)
                        res = fut.result()
                        self._cache_put(key, res)
                        results[k] = hold(k, res)
                        del fut, res
                        done_cnt += 1
                        if progress:
                            progress(min(done_cnt, max(0, total - 1)), total, plan[k][3])
            else:
                for k, key, args in todo:
                    _check(cancel)
                    if progress:
                        progress(k, total, plan[k][3])
                    res = fit(*args)
                    self._cache_put(key, res)
                    results[k] = hold(k, res)
            for k, (key, fut) in futures.items():
                if progress:
                    progress(len(plan) - 1, total, '等待视频编码完成…')
                res = fut.result()
                self._cache_put(key, res)
                results[k] = hold(k, res)
        finally:
            video_pool.shutdown(wait=True)
            shutdown_pool()
        srcs = embeds = todo = None
        memuse.done(memuse.STEP)                     # 普通换皮算完：先还回去，再做后面的
        return plan, results, total

    # ------------------------------------------------------------ 后台预先计算
    # 用户在界面上选好方案后就开始算（结果进缓存）；点“一键替换”时多半已算完，只剩写文件
    def set_allow_grow(self, on):
        """实验开关「允许写入比原文件大的文件」。改了就让后台预处理停下（它按旧设置算的结果不能用）。"""
        on = bool(on)
        if on == self.allow_grow:
            return
        self.allow_grow = on
        with self._pre_lock:
            if self._pre:
                self._pre['cancel'].set()           # 一代那一步也看这个标记
                self._pre = None

    def precompute(self, swaps, on_done=None, classic_too=False):
        """后台预先算好这套方案，结果进缓存。classic_too：算完普通换皮接着生成一代主战者（_precompute_classic）。"""
        try:
            swaps = self._norm_swaps(swaps)
        except ValueError:
            return
        with self._pre_lock:
            cur = self._pre
            alive = cur is not None and not cur['done'].is_set() and not cur['cancel'].is_set()
            if alive and cur['classic'] and not cur['classic_cancel'].is_set():
                classic_too = True              # 一代还没生成完时改了换皮方案：新任务接着做
            if not swaps and not classic_too:
                return
            if alive and cur['swaps'] == swaps and (cur['classic'] or not classic_too):
                return
            if cur:
                cur['cancel'].set()
            job = {'swaps': swaps, 'cancel': threading.Event(), 'done': threading.Event(), 'progress': None,
                   'classic': classic_too, 'classic_cancel': threading.Event()}
            job['thread'] = threading.Thread(target=self._precompute_run, args=(job, cur, on_done), daemon=True)
            self._pre = job
        job['thread'].start()

    def _precompute_run(self, job, prev, on_done):
        try:
            if prev:
                prev['thread'].join()
            if job['cancel'].is_set():
                return
            # 替换/还原正在进行时先等着；等的过程中被取消就直接退出（不会和持锁的一方互相等）
            while not self._io_lock.acquire(timeout=0.2):
                if job['cancel'].is_set():
                    return
            try:
                if job['cancel'].is_set():
                    return
                t0 = time.time()
                rows = self._rows()
                if job['swaps']:
                    self._compute(job['swaps'], rows, {}, lambda k, n, t: job.update(progress=(k, n, t)), job['cancel'], keep=False)
                    if on_done:
                        on_done(time.time() - t0, job['swaps'])
                if job['classic']:
                    self._precompute_classic(job['swaps'], rows, _AnySet(job['cancel'], job['classic_cancel']))
            finally:
                self._io_lock.release()
        except Cancelled:
            pass
        except Exception:
            pass
        finally:
            job['done'].set()

    def _classic_bg_key(self):
        pk = self.classic_pack
        return json.dumps([classic.ALGO_VER, pk.ident if pk else '', sorted([str(a), str(c)] for a, c in self.classic or []),
                           self.classic_adjust, bool(self.allow_grow)], sort_keys=True, default=str)

    def classic_bg_wanted(self):
        """要不要在后台提前生成一代主战者：生成方式、数据包或名单和游戏里的不一样，而且这台电脑有余力。"""
        if os.name != 'nt' or not CLASSIC_PROCS or not self._classic_stale() \
                or getattr(self, '_classic_bg_ready', None) == self._classic_bg_key():
            return False
        free = _free_mem_gb()
        return free is None or free >= CLASSIC_BG_FREE_GB

    def stop_classic_bg(self, wait=0):
        """让后台的一代生成停下（已经做完的几项留在缓存里）。wait：最多等几秒。"""
        with self._pre_lock:
            job = self._pre
        if job:
            job['classic_cancel'].set()
            if wait:
                job['done'].wait(wait)

    def _precompute_classic(self, swaps, rows, cancel):
        """后台提前生成一代主战者，只往结果缓存里放，不碰游戏文件和状态记录（2026-12-18：工具更新生成方式后第一次替换
        要现场生成二十多秒）。输入和 _apply_inner 里一样准备，缓存键才对得上。低优先级、少量子进程，随时可以停。"""
        t0 = time.time()
        key = self._classic_bg_key()
        try:
            _check(cancel)
            user_targets = {a for a, _, parts in swaps if parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'model')}
            self._classic_yield = self._classic_yields(swaps)
            donors = self._classic_donor_swaps(user_targets)
            stats = {'changed': 0, 'skipped': 0, 'failed': 0, 'too_big': 0, 'labels': 0, 'no_target': 0, 'native': 0}
            plan, results, total = self._compute(swaps + donors, rows, stats, None, cancel, keep={d[0] for d in donors})
            n = self._classic_files(rows, user_targets, {}, stats, [], None, total,
                                    self._classic_donor_models(plan, results, donors),
                                    self._classic_frame_slots(rows, user_targets, swaps), {}, bg=cancel)
            _check(cancel)
            self._classic_bg_ready = key
            if n:
                self.log(f'已在后台提前生成好一代主战者（{n} 项，用时 {time.time() - t0:.0f} 秒），点“一键替换”会很快完成', 'ok')
        except Cancelled:
            self.log('后台提前生成一代主战者已停下，剩下的在替换时再做', 'debug')
        except Exception as ex:
            self.log(f'后台提前生成一代主战者没做完（不影响替换）：{ex}', 'debug')

    def _wait_precompute(self, swaps, progress=None):
        """替换/还原前：后台正在算同一套方案就等它算完（之后全部命中缓存）；方案不同就让它停下。
        后台的一代生成一律停下：它是低优先级、少量子进程在跑，等它不如替换时全速做剩下的。"""
        self.stop_classic_bg()
        with self._pre_lock:
            job = self._pre
        if not job or not job['thread'].is_alive():
            return
        if job['swaps'] != swaps:
            job['cancel'].set()
        while not job['done'].wait(0.3):
            self._cancel_point()
            if progress and job['progress'] and not job['cancel'].is_set():
                k, n, t = job['progress']
                progress(k, n, t)
        job['thread'].join()

    def _fit_item(self, k, total, a, b, nb, na, data, dst, cab_maps, emb, progress, cancel=None, keep_voice=False):
        """处理一项资源，返回 (写入的明文 / None, 日志, 统计增量)。"""
        notes, add = [], {}
        try:
            fitted = None
            if data[:7] == b'UnityFS':
                data_a = self._read_orig(dst)
                is_image = nb.startswith(IMAGE_PREFIXES)
                repainted = False
                if data_a and data_a[:7] == b'UnityFS' and is_image and has_textures(data) and has_textures(data_a):
                    # 图片类包：把来源画面写进原皮肤自己的纹理（尺寸/格式/Sprite 区域都不变）
                    try:
                        full = repaint_bundle(data_a, data)
                        fitted = fit_size('bundle', full, dst['l'], self.allow_grow)
                        if fitted is None and can_resize(data_a, data):
                            # 放不下：降分辨率（Sprite 跟着换算，显示大小不变），比降颜色精度出色块好得多。
                            # 压缩后大小大致跟像素数成正比，按差多少估一个起点
                            packed = min(len(full), len(UnityPy.load(full).file.save(packer='lzma')))
                            s = min(0.95, (dst['l'] / packed) ** 0.5 * 0.97)
                            while fitted is None and s >= 0.35:
                                fitted = fit_size('bundle', repaint_bundle(data_a, data, 0, s), dst['l'])
                                if fitted is not None:
                                    notes.append(f'{short(na)}：分辨率降到 {round(s * 100)}% 以放进原文件（游戏里显示大小不变）')
                                s *= 0.95
                        for bits in (6, 5, 4, 3, 2):
                            if fitted is not None:
                                break
                            fitted = fit_size('bundle', repaint_bundle(data_a, data, bits), dst['l'])
                            if fitted is not None:
                                notes.append(f'{short(na)}：颜色精度降到每通道 {bits} 位以放进原文件')
                        repainted = True
                    except Exception as ex:
                        notes.append(f'重绘失败，改用整包替换：{short(na)}（{ex}）')
                if fitted is None and is_image and not repainted:
                    fitted = fit_size('bundle', rewrite_bundle(data, b, a, cab_maps.get(a, {})), dst['l'], self.allow_grow)
                elif fitted is None and not is_image:
                    cm = cab_maps.get(a, {})
                    c1 = na.startswith('Sleeve/Materials/') and sleeve1.is_classic(b)
                    tid = re.search(r'sleeve_(\d+)_M$', nb).group(1) if c1 else b
                    out = rewrite_bundle(data, tid, a, cm, keep_voice)
                    if keep_voice:
                        notes.append(f'{short(na)}：原插画没有语音，台词保持来源插画的，游戏会直接加载来源插画的语音包')
                    own = [(e[0], e[1]) for e in emb if len(e) == 2]
                    shared = [(e[0], e[1]) for e in emb if len(e) == 3]
                    if own:
                        # 模型自己的进化时间轴/特效：对象并进模型主文件，引用变成文件内引用
                        out = merge_cabs(out, [rewrite_bundle(d, b, a, cm) for _, d in own])
                        notes.append(f'已把 {"、".join(short(dn) for dn, _ in own)} 并入 {short(na)}')
                    if shared:
                        # 共享依赖包（材质、特效贴图）原样并进来：别的包也在用它们，不改名
                        try:
                            out = merge_cabs(out, [d for _, d in shared])
                            notes.append(f'{short(na)}：来源引用的 {len(shared)} 个共享材质/特效包原皮肤不会加载，已并入')
                        except Exception as ex:
                            notes.append(f'{short(na)}：来源引用的共享材质包合并失败（{ex}），游戏里可能出现紫色色块')
                    if c1:
                        spec = (getattr(self, '_sleeve_fx', None) or {}).get((a, b))
                        c1id = b[len(sleeve1.PREFIX):]
                        if spec:
                            texmap = {n: (wb, self.sleeve1.fx_texture(n) if carrier else None) for n, (wb, carrier) in spec.items()}
                            out = sleeve1.apply_fx(out, a, tid, self.sleeve1.image(b), self.sleeve1.mask(b), self.sleeve1.fx(b), texmap)
                            notes.append(f'{short(na)}：换成一代卡背 {c1id}（带动态效果，特效贴图 {len(spec)} 张）')
                        else:
                            out = sleeve1.paint(out, a, self.sleeve1.image(b), tid)
                            notes.append(f'{short(na)}：画上一代卡背 {c1id} 的图案')
                    fitted = self._fit_bundle(out, dst['l'], na, notes, progress, k, total, cancel)
            elif data[:4] == b'AKPK':
                data_a = self._read_orig(dst)
                out, s = rewrite_pck(data, nb, na, b, a, data_a)
                msg = f'语音/音效 {short(na)}：事件 {s["events"]}，识别 {s["mapped"]}'
                # 游戏会核对语音包的哈希：必须放进原文件大小（末尾留 8 字节伪造校验值），放不下就保留原皮肤的语音，
                # 否则整个包被游戏弃用，连原来的台词都没声音
                room = pck_room(dst['l'])
                grow = self.allow_grow and (room is None or len(out) > room)
                if not grow and room is not None and len(out) > room:
                    # 比原文件大：把来源的 Vorbis 语音解码，降采样率重编成 ADPCM 放进去（音质略降，一句不删）
                    # （2026-12-01 用户：「可以稍微压一点音质，一定要让语音替换成功」）
                    small = None
                    try:
                        from . import wwvorbis
                        if wwvorbis.available():
                            small = classic.shrink_voice_pck(out, room)
                    except Exception as ex:
                        print(f'[语音] {na} 重编失败：{ex!r}', flush=True)
                    if small:
                        out, rate = small
                        msg += f'；比原文件大，已重编成 ADPCM {rate} Hz 放进原文件（音质略降，台词一句不少）'
                if grow:
                    # 实验开关：加长文件（末尾留出伪造校验值的 8 字节段），音质不降
                    L = pck_grow_len(len(out))
                    fitted, why = forge_pck(out + b'\x00' * (L - len(out)), len(out), dict(dst, l=L))
                    if fitted is not None:
                        msg += f'；比原文件大（{L >> 10} KB，原 {dst["l"] >> 10} KB），直接写入更大的文件，音质不降'
                elif self.allow_grow and pck_slow(dst['l']):
                    L = pck_grow_len(dst['l'])
                    fitted, why = forge_pck(out + b'\x00' * (L - len(out)), len(out), dict(dst, l=L))
                elif room is None:
                    fitted, why = None, '这个语音包的长度没法让游戏的校验通过'
                elif len(out) > room:
                    fitted, why = None, '比原文件大，压到最低音质也放不下'
                else:
                    fitted, why = forge_pck(out + b'\x00' * (dst['l'] - len(out)), len(out), dst)
                if fitted is None:
                    add['kept_voice'] = 1
                    msg += f'；{why}，游戏会拒绝改过的包，这一项保留原皮肤的语音'
                notes.append(msg)
                if fitted is None:
                    return None, notes, add
            elif data[:4] == b'CRID':
                # CRI 视频：小了用 USM 自带的填充补齐，大了重新编码成 VP9，都精确等于原文件大小
                cb = (lambda m: progress(k, total, f'{short(na)}：{m}')) if progress else None
                fitted, note = usm.fit(data, dst['l'], cb, cancel)
                if note:
                    notes.append(f'视频 {short(na)}：{note}')
            else:
                fitted = fit_size('raw', data, dst['l'])
        except Cancelled:
            raise
        except ModuleNotFoundError as ex:
            if getattr(ex, 'name', '') == 'av':
                # 手机版没有视频编码模块（PyAV），来源视频比原文件大时没法重编码；视频和语音包一样会被游戏核对校验值，
                # 不能直接写更大的，只能保留原视频（2026-12-09 手机诊断：BossSkinMovie_*.usm 报 No module named 'av'）
                return None, notes + [f'跳过（手机版不能重新编码视频，保留原视频）：{short(na)}'], {'skipped': 1}
            return None, notes + [f'失败：{nb}：{ex}'], {'failed': 1}
        except Exception as ex:
            return None, notes + [f'失败：{nb}：{ex}'], {'failed': 1}
        if fitted is None:
            return None, notes + [f'跳过（来源比原文件大，放不下）：{short(na)}'], {'too_big': 1}
        if len(fitted) > dst['l'] and not any('直接写入更大的文件' in n for n in notes):
            notes.append(f'{short(na)}：比原文件大（{len(fitted) >> 10} KB，原 {dst["l"] >> 10} KB），'
                         '直接写入更大的文件，画质不降')
        return fitted, notes, add

    # ------------------------------------------------------------ 结果缓存
    # 同样的输入（来源文件、目标位置、改名映射、嵌入包、算法版本）得到同样的输出：
    # 再次点“一键替换”、换回之前的方案、启动时自动重新替换，都直接用缓存，不再重新编码
    def _mod_base(self, a, b, rows=None):
        """第三方 Mod 的底子皮肤：Mod 是在哪个皮肤的文件上改的（manifest 的 orig_id）。
        游戏里有这个皮肤、且不是替换目标本身时返回它的 ID，否则 None。
        Mod 只带了部分文件（常见的只有模型和立绘、没有语音包），直接覆盖底子皮肤时，没带的语音、名字、字幕、
        进化演出都还是底子皮肤的；套到别的皮肤上也要一样，所以按「从底子皮肤换皮」处理，Mod 带的文件用 Mod 的
        （2026-12-06 用户反馈：第三方 Mod 套上后语音、人物名字、语音字幕都不对）。"""
        if not str(b).startswith(thirdmod.MOD_PREFIX):
            return None
        mf = thirdmod.load_mod(self.mods_dir, b)
        base = str((mf or {}).get('orig_id') or '')
        if not base.isdigit() or base == str(a):
            return None
        rows = rows if rows is not None else self._rows()
        return base if f'Prefabs/LeaderSkin/class_{base}' in rows else None

    def _mod_effective(self, swaps, rows=None):
        """方案里的第三方 Mod 换成它的底子皮肤（主数据里的名字/字幕/进化设置/立绘摆放、主页语音按底子皮肤走）。"""
        out = []
        for x in swaps:
            a, b, parts = x[0], x[1], x[2] if len(x) > 2 else None
            out.append((a, self._mod_base(a, b, rows) or b, parts))
        return out

    def _fit_key(self, a, b, nb, na, dst, data, cab_map, emb, keep_voice=False):
        h = hashlib.sha1()
        for part in (FIT_CACHE_VER, a, b, nb, na, dst['h'], dst['l'], sorted(cab_map.items())):
            h.update(repr(part).encode('utf-8') + b'\0')
        if sleeve1.is_classic(b) and self.sleeve1:
            h.update((self.sleeve1.ident + sleeve1.VER).encode('utf-8') + b'\0')
        if keep_voice:
            h.update(b'keep_voice\0')
        if self.allow_grow:
            h.update(b'grow\0')
        h.update(hashlib.sha1(data).digest())
        for e in emb:
            h.update(hashlib.sha1(e).digest())
        return h.hexdigest()

    def _cache_get(self, key):
        p = os.path.join(self.cache_dir, key)
        try:
            with open(p + '.json', encoding='utf-8') as fp:
                meta = json.load(fp)
            with open(p + '.bin', 'rb') as fp:
                data = fp.read()
            if sha1(data) != meta['sha1']:
                return None
            now = time.time()
            os.utime(p + '.bin', (now, now))
            if meta.get('none'):
                return None, meta['notes'], meta['add']
            return data, meta['notes'], meta['add']
        except Exception:
            return None

    def _cache_put(self, key, result):
        fitted, notes, add = result
        if fitted is None and (not isinstance(add, dict) or add.get('failed') or add.get('kept_voice') or add.get('kept')
                               or any(str(x).startswith('失败') for x in notes or ())):
            # 出错的结果不缓存，下次重试。语音包保留原样的也不缓存：校验值伪造偶尔会失败（「校验值没对上」，
            # 2026-12-05 性能测试对比时遇到），缓存下来以后就一直没声音
            return
        # 确定没法替换的结果（放不下、语音保留原样等）也缓存：原来不缓存，每次替换都要重算一遍
        # （语音包校验值搜索一次就要几秒，2026-12-05 性能测试）。记一个空的 .bin，清理缓存时照常按它算
        none = fitted is None
        if none:
            fitted = b''
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            p = os.path.join(self.cache_dir, key)
            with open(p + '.bin.tmp', 'wb') as fp:
                fp.write(fitted)
            os.replace(p + '.bin.tmp', p + '.bin')
            meta = {'sha1': sha1(fitted), 'notes': notes, 'add': add}
            if none:
                meta['none'] = True
            with open(p + '.json', 'w', encoding='utf-8') as fp:
                json.dump(meta, fp, ensure_ascii=False)
        except OSError:
            pass

    def _cache_prune(self, limit=FIT_CACHE_LIMIT):
        try:
            items = []
            for f in os.listdir(self.cache_dir):
                if f.endswith('.bin'):
                    st = os.stat(os.path.join(self.cache_dir, f))
                    items.append((st.st_mtime, st.st_size, f[:-4]))
            total = sum(x[1] for x in items)
            for _, size, key in sorted(items):
                if total <= limit:
                    break
                for ext in ('.bin', '.json'):
                    try:
                        os.remove(os.path.join(self.cache_dir, key + ext))
                    except OSError:
                        pass
                total -= size
        except OSError:
            pass
        _texfit.prune_encode_cache()

    # ------------------------------------------------------------ 初代（怀旧服）主战者
    @staticmethod
    def classic_plain(c):
        """普通皮肤：没有豪华进化/专属边框，模型也没有自带的进化演出（时间轴、特效）。"""
        return c['skinType'] in (0, 3) and not c['hasEvolve']

    def classic_targets(self, rows=None):
        """能放一代主战者的二代皮肤：模型已下载的全部皮肤。
        特殊皮肤会先借一个普通皮肤的模型当底子，进化按普通皮肤的通用效果（见 _classic_donor_swaps）。"""
        return [c['id'] for c in self.catalogue() if c['downloaded']]

    # 借底子时换的部分：模型（去掉原模型自带的进化时间轴/特效）+ 进化演出（主数据改成普通类型）
    CLASSIC_DONOR_PARTS = ('evolve', 'model')

    def _classic_donor_swaps(self, skip_targets=()):
        """一代主战者的目标是特殊皮肤（豪华进化、专属边框、模型自带进化演出）时，内部加一条换皮：
        目标 ← 同职业编号最小的普通皮肤（只换模型和进化演出）。这样目标的模型包里不再有专属的进化时间轴和特效，
        主数据里也变成普通类型，进化和超进化都是通用效果；一代骨骼再写进这个借来的模型包。返回 [(A, 底子, 部分)]。"""
        pairs = self._classic_pairs(skip_targets)
        if not pairs:
            return []
        cat = {c['id']: c for c in self.catalogue()}
        plain = [c for c in cat.values() if self.classic_plain(c) and c['downloaded']]
        out = []
        for a, _ in pairs:
            c = cat.get(a)
            if not c or self.classic_plain(c):
                continue
            same = [p for p in plain if p['cls'] == c['cls']] or plain
            if same:
                d = min(same, key=lambda p: int(p['id']))
                out.append((a, d['id'], self.CLASSIC_DONOR_PARTS))
        return out

    def _classic_pairs(self, skip_targets=()):
        pk = self.classic_pack
        if not pk:
            return []
        out, seen = [], set(skip_targets)
        for a, cid in self.classic or []:
            a, cid = str(a), str(cid)
            if a in seen or cid in classic.EXCLUDED_IDS or cid not in pk.leaders:
                continue
            seen.add(a)
            out.append((a, cid))
        return out

    def _classic_frame_slots(self, rows, skip_targets=(), swaps=None):
        """一代主战者的重绘边框（data/classic_frames.zip：战斗边框、遮罩、进化点/超进化点框）放进哪个二代边框槽位 {A: 边框ID}。

        只用目标皮肤**自己的**专属边框槽位：目标本身有专属边框（SkinType 1/2）、边框 ID 就是它自己，
        而且没有别的皮肤指向这套边框 → 直接把它自己的边框图换成一代的，不影响任何别的皮肤。
        普通皮肤（共用默认边框 100000）和边框借自别的皮肤的不换：
        2026-12-03 以前给普通皮肤借用别的皮肤的边框槽位，游戏还拿这个 ID 拼入场立绘的资源名，
        同一个槽位被几个主战者共用时立绘会串（用户反馈「被串到别的主战者了」），所以不再借。
        2026-12-04 用户：「工具内置了一代主战者的边框文件，把它加入一代主战者的替换里面」。"""
        if not self.classic_frames or not classic._classic_frames_zip():
            return {}
        pairs = self._classic_pairs(skip_targets)
        if not pairs:
            return {}
        ok_targets = self.classic_frame_targets(rows)
        # 普通换皮里把它当来源、并且会用到来源边框的（选了战斗界面/进化，或整套）：那个皮肤会在主数据里指向这套边框，
        # 也会显示一代边框 → 这种目标不换边框，保证不串
        borrowed = set()
        for item in (swaps if swaps is not None else (getattr(self, 'plan', None) or [])):
            if isinstance(item, dict):
                x, y, parts = str(item.get('target', '')), str(item.get('source', '')), item.get('parts')
            else:
                x, y, parts = str(item[0]), str(item[1]), item[2]
            if x != y and (parts is None or any(wants(parts, k) for k in FRAME_PARTS + ('evolve',))):
                borrowed.add(y)
        return {a: str(a) for a, _cid in pairs if str(a) in ok_targets and str(a) not in borrowed
                and str(a) not in self.classic_noframe}

    def applied_noframe(self):
        """已经替换进游戏的「不要边框」的目标皮肤。旧版状态只有全局开关 classic_frames：关着就是当时各组都不要。"""
        st = self.state
        if 'classic_noframe' in st:
            return sorted(str(x) for x in st.get('classic_noframe') or [])
        if st.get('classic_frames', True) is False:
            return sorted({str(x[0]) for x in st.get('classic') or []})
        return []

    def classic_noframe_effective(self, pairs=None):
        """方案里选了「不要边框」的目标皮肤（排好序，只算方案里有的），存进状态、判断要不要重新替换用。"""
        pairs = self.classic if pairs is None else pairs
        return sorted({str(x[0]) for x in (pairs or []) if str(x[0]) in self.classic_noframe})

    def classic_adjust_for(self, cid, kind):
        """一代主战者 cid 在 kind（'class' 战斗模型 / 'vs' 入场立绘）上的位置调整，没调过返回 None（2026-12-08）。"""
        return classic.norm_adjust(((self.classic_adjust or {}).get(str(cid)) or {}).get(kind))

    def classic_adjust_effective(self, pairs=None):
        """方案里用到的一代主战者的位置调整 {一代 ID: {kind: 调整}}（只含调过的），存进状态、判断要不要重新替换用。"""
        pairs = self.classic if pairs is None else pairs
        out = {}
        for x in pairs or []:
            cid = str(x[1])
            one = {k: self.classic_adjust_for(cid, k) for k in ('class', 'vs')}
            one = {k: v for k, v in one.items() if v}
            if one:
                out[cid] = one
        return out

    def applied_adjust(self):
        """已经替换进游戏的一代主战者位置调整（旧版状态没有这一项 = 都没调过）。"""
        return dict(self.state.get('classic_adjust') or {})

    def classic_evo1_ids(self, pairs=None):
        """进化时卡牌放左上角（游戏代码补丁 hotfix.evo）的目标皮肤编号：方案里打开了「一代进化动画」的一代主战者（默认关闭）。国际服没有这个补丁。"""
        if self.is_intl():
            return []
        pairs = self.classic if pairs is None else pairs
        out = set()
        for x in pairs or []:
            a = str(x[0])
            if a in self.classic_evo1 and a.isdigit():
                out.add(int(a))
        return sorted(out)

    def classic_zevo_wanted(self, pairs=None):
        """要不要打「一代主战者进化后立绘」代码补丁（hotfix._zevo_bodies，2026-12-08）：装的一代主战者里有台词表标了
        is_evolve_skin=1 的（圣辉女剑士 3917：进化后面罩抬起来）。pairs = [(目标皮肤, 一代 ID)]；国际服没有这个补丁。"""
        if self.is_intl():
            return False
        pairs = self.classic if pairs is None else pairs
        if not pairs:
            return False
        try:
            pk = self.classic_pack
            return any(classic.has_evolved_look(pk.leaders.get(str(x[1]))) for x in pairs if len(x) > 1)
        except Exception:
            return False

    def zevo_applied(self):
        """游戏当前加载的那份代码里有没有「进化后立绘」补丁：True/False；读不到返回 None。"""
        try:
            sts = hotfix.status(self.data_dir)
            act = hotfix._active_copy([st['path'] for st in sts])
            st = next((x for x in sts if x['path'] == act), None)
            return None if st is None or st.get('evo') == 'unknown' else bool(st.get('zevo'))
        except Exception:
            return None

    # ---------- 登录界面（titlescreen + parkpatch 的登录界面补丁） ----------

    def title_backup_dir(self):
        return os.path.join(self.state_dir, 'title_backup', os.path.basename(self.backup_dir))

    def title_custom_ok(self):
        """能用自己的图：电脑版、游戏里有载体画面、选了图片。"""
        return titlescreen.custom_supported(self.data_dir)[0] and bool(self.title_image) and os.path.isfile(self.title_image)

    def title_code(self):
        """要打进游戏代码的 (画面, 音乐)；不改返回 None。国际服没有热更新代码。"""
        if self.is_intl():
            return None
        c = titlescreen.norm_cfg(self.title_screen)
        if c['mode'] == 'custom' and not self.title_custom_ok():
            return None
        return titlescreen.code_title(c)

    def title_sig(self):
        c = titlescreen.norm_cfg(self.title_screen)
        if c['mode'] == 'off':
            return None
        img = ''
        if c['mode'] == 'custom' and self.title_custom_ok():
            st = os.stat(self.title_image)
            img = f'{st.st_size}:{int(st.st_mtime)}'
        return [c['mode'], c['image'], c['sound'], c['logo'], c['fx'], img, titlescreen.BUILD_VER]

    def _title_ok(self):
        """这次替换里登录界面按设置写成了吗（不用改也算成）。"""
        want = self.title_code()
        if want is None:
            return True
        if tuple(getattr(self, '_title_done', None) or ()) != tuple(want):
            return False
        return titlescreen.norm_cfg(self.title_screen)['mode'] != 'custom' or bool(getattr(self, '_title_custom_done', False))

    def title_pending(self):
        """登录界面的设置和上次写进游戏的不一样（要点一键替换）。"""
        return self.title_sig() != (self.state or {}).get('title_sig')

    def _title_report(self, title):
        img, snd = title
        c = titlescreen.norm_cfg(self.title_screen)
        if c['mode'] == 'custom':
            return f'登录界面：换成自己的图（音乐用 {snd}）'
        return f'登录界面：固定显示画面 {img}' + ('' if snd == img else f'，音乐用 {snd}')

    def _apply_title_image(self, report, title_done):
        """自己的图写进游戏（电脑版 title_10000）；不用了就放回原版。"""
        self._title_custom_done = False
        c = titlescreen.norm_cfg(self.title_screen)
        bk = self.title_backup_dir()
        want = c['mode'] == 'custom' and title_done is not None
        if c['mode'] == 'custom' and not want:
            ok, why = titlescreen.custom_supported(self.data_dir)
            report.append('登录界面：' + (why if not ok else '还没选图片') + '，这次没换成自己的图')
        try:
            if want:
                titlescreen.apply_custom(self.data_dir, bk, self.title_image, c['logo'], c['fx'])
                self._title_custom_done = True
            elif titlescreen.revert_custom(self.data_dir, bk):
                self.log('登录界面：已放回原版画面')
        except Exception as ex:
            report.append(f'登录界面：自己的图没写进去（{ex}）')

    def _title_reasons(self):
        """登录界面设置和游戏里的不一样 → 需要重新替换的原因。"""
        want = self.title_code()
        have = parkpatch.applied_title(self.data_dir)
        if want and not have and self.state.get('title'):
            yield '游戏更新了代码文件，登录界面需要重新替换一次'
        elif tuple(want or ()) != tuple(have or ()):
            yield '登录界面的设置改了，需要重新替换一次'
        c = titlescreen.norm_cfg(self.title_screen)
        st = titlescreen.custom_status(self.data_dir, self.title_backup_dir())
        if c['mode'] == 'custom' and want:
            if st == 'replaced':
                yield '游戏更新覆盖了登录界面的自定义图片，需要重新替换一次'
            elif st == 'none':
                yield '登录界面换成自己的图，需要重新替换一次'
        elif st == 'applied':
            yield '登录界面不再用自己的图，需要重新替换一次把原版画面放回去'

    def tracker_wanted(self):
        """记牌器要不要打：开了开关，且是电脑国服（国际服没有热更新代码；手机读不到游戏日志）。"""
        return bool(self.card_tracker) and os.name == 'nt' and not self.is_intl()

    def _tracker_status(self, key):
        try:
            sts = hotfix.status(self.data_dir)
            act = hotfix._active_copy([st['path'] for st in sts])
            st = next((x for x in sts if x['path'] == act), None)
            return None if st is None or st.get('evo') == 'unknown' else bool(st.get(key))
        except Exception:
            return None

    def tracker_applied(self):
        """游戏当前加载的那份代码里有没有记牌器补丁：True/False；读不到返回 None。"""
        return self._tracker_status('tracker')

    def tracker_partial(self):
        """装着的是不是 v2.6.5～2.6.7 的补丁：能用，但没有抽牌、回牌库的明细，也读不到广场赛的卡组（2026-12-20）。"""
        return bool(self._tracker_status('tracker_part'))

    def tracker_outdated(self):
        """哪份游戏代码里还留着 v2.6.4 的旧记牌器补丁（写报错级别的日志：游戏卡顿，内容还会被当错误上报）。"""
        try:
            return any(st.get('tracker_old') for st in hotfix.status(self.data_dir))
        except Exception:
            return False

    def tracker_cards(self):
        """记牌器要的卡牌资料：({HashId: 普通卡号}, 归到普通卡号的函数, {普通卡号: {name, cost, type, rarity}})。"""
        mm = self._master()
        lab, _ = self._labels()
        cm = {r[0]: r for r in mm.table('CardMaster')}
        bcm = {r[0]: r for r in mm.table('BaseCardMaster')}
        try:
            starter = {r[0]: r[1] for r in mm.original_table('StarterCardIdMapper')}      # 初始卡组副本 → 正式卡
        except Exception:
            starter = {}

        def base(c):
            c = starter.get(c, c)
            r = cm.get(c)
            return (r[6] or c) if r else c // 10 * 10
        by_hash, info = {}, {}
        for c, r in cm.items():
            if r[5] == 0 and r[6] in (0, c):
                if str(c)[0] == '1':
                    by_hash[r[12]] = c
                b = bcm.get(c) or bcm.get(r[1])
                info[c] = {'name': lab.get(f'CN_{c}') or f'#{c}', 'cost': b[4] if b else 0, 'type': b[1] if b else 0,
                           'rarity': b[8] if b else 0}
        return by_hash, base, info

    def diag_applied(self):
        """游戏当前加载的那份代码里有没有诊断补丁：True/False；读不到返回 None。"""
        try:
            sts = hotfix.status(self.data_dir)
            act = hotfix._active_copy([st['path'] for st in sts])
            st = next((x for x in sts if x['path'] == act), None)
            return None if st is None or st.get('evo') == 'unknown' and not st.get('diag') else bool(st.get('diag'))
        except Exception:
            return None

    def evo1_ids(self, swaps=(), pairs=None):
        """进化卡牌放左上角的全部皮肤编号：一代主战者（classic_evo1_ids）+ 二代换皮里打开了「一代进化动画」的目标皮肤。
        swaps 是 [(A, B, ...)] 或状态里的记录 [[A, B, ...]]；国际服没有这个补丁。"""
        out = set(self.classic_evo1_ids(pairs))
        if not self.is_intl():
            for s in swaps or []:
                a, parts = str(s[0]), (s[2] if len(s) > 2 else None)
                if parts is not None and set(parts) <= {'home', *SLEEVE_PARTS}:
                    continue                      # 主页插画、卡背也走换皮列表，编号不是主战者
                if a in self.swap_evo1 and a.isdigit():
                    out.add(int(a))
        return sorted(out)

    def applied_evo1(self):
        """已经替换进游戏的「进化卡牌放左上角」名单；旧版状态没有这项时返回 None。"""
        st = self.state
        if 'classic_evo1' not in st:
            return None
        return sorted(int(x) for x in st.get('classic_evo1') or [])

    UI_FRAME_ASSETS = {'medal': 'UI/ClassChar/utx_btn_leader_skin_{}', 'icon': 'UI/ClassChar/utx_btn_class_leader_{}'}

    def _ui_frame_template(self, rows, kind):
        """二代默认的选择界面边框（kind='medal' 圆章盾形金框 / 'icon' 方形细金框）：取游戏里十几个普通皮肤
        （SkinType 不是 1/2、BaseSkinId 为 0）的原版图（_read_orig，本工具改过的读备份），逐像素求共同部分，
        见 classic.ui_frame_template。按主数据缓存；求不出返回 None。会在生成线程里调用，加锁。"""
        mrow = rows.get(MASTER_NAME)
        ck = (kind, mrow['h'] if mrow else '')
        with _UI_TPL_LOCK:
            cache = self.__dict__.setdefault('_ui_tpl_cache', {})
            if ck in cache:
                return cache[ck]
            ims = []
            try:
                lsm = self._lsm(rows)
                ids = sorted((sid for sid, r in lsm.items()
                              if len(r) > 9 and r[6] not in SPECIAL_FRAME_TYPES and not r[9] and str(sid).isdigit()),
                             key=int)
                for sid in ids:
                    if len(ims) >= 15:
                        break
                    row = rows.get(self.UI_FRAME_ASSETS[kind].format(sid))
                    if row is None or not self._file_ok(row):
                        continue
                    try:
                        raw = self._read_orig(row)
                        env = UnityPy.load(raw) if raw else None
                        tex = next((o for o in env.objects if o.type.name == 'Texture2D'), None) if env else None
                        if tex is not None:
                            ims.append(tex.read().image.convert('RGBA'))
                    except Exception:
                        continue
                tpl = classic.ui_frame_template(ims)
            except Exception:
                tpl = None
            if tpl is None:
                self.log(f'选择界面边框：没求出二代默认{"圆章" if kind == "medal" else "方形头像"}边框（普通皮肤的图 {len(ims)} 张），一代主战者按旧画法')
            cache[ck] = tpl
            return tpl

    def classic_frame_targets(self, rows=None):
        """能挂一代重绘边框的二代皮肤：有专属边框（SkinType 1/2）、边框 ID 就是自己（BaseSkinId 为 0 或等于自己）、
        没有别的皮肤指向这套边框，并且边框、进化点框都已下载（遮罩有的话也要已下载；有的豪华皮肤本来就没有遮罩）。换的只是它自己的边框，不会串到别的皮肤。"""
        if not classic._classic_frames_zip():
            return set()
        rows = rows or self._rows()
        lsm = self._lsm()

        def slot_ok(fid):
            # 遮罩可以没有：徒姬 1215、吉尔达利娅 1232 是豪华皮肤（SkinType 1），游戏资源里本来就没有它们的遮罩，
            # 游戏照样显示专属边框。原来要求三样都在，这两个被排除（2026-12-06 用户：「徒姬为什么放不了一代主战者边框」）。
            # 没有遮罩时只换边框和进化点框（写入时不存在的资源会跳过）；有遮罩就必须已下载。
            need = (rows.get(f'UI/LeaderSkinFrame/utx_base_btl_leader_{fid}'),
                    rows.get(f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_active'))
            mask = rows.get(f'Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_{fid}')
            return all(r is not None and self._file_ok(r) for r in need) and (mask is None or self._file_ok(mask))
        users = {}                                  # 边框 ID → 用这套边框的皮肤
        for sid, r in lsm.items():
            if is_special(r):
                users.setdefault(str(r[9] or sid), set()).add(str(sid))
        out = set()
        for sid, r in lsm.items():
            sid = str(sid)
            if is_special(r) and str(r[9] or sid) == sid and users.get(sid, set()) <= {sid} and slot_ok(sid):
                out.add(sid)
        return out

    def _classic_stale(self):
        """一代主战者的生成方式、名单或数据包和上次替换时不一样（这次多半要重新生成）。"""
        pk = self.classic_pack
        if not pk or not self.classic:
            return False
        st = self.state or {}
        want = sorted([str(a), str(c)] for a, c in self.classic)
        have = sorted([str(a), str(c)] for a, c in (st.get('classic') or []))
        return not (st.get('classic_algo') == classic.ALGO_VER and st.get('classic_ident') == pk.ident and want == have)

    def _classic_prewarm(self, only=None):
        """预计这次要重新生成一代主战者（生成方式、名单或数据包和上次不一样）时，替换一开始就在后台开好子进程、
        打开数据包，和前面的计算重叠（2026-12-11 提速：9 个子进程同时启动、导入、开包要 1.5～2 秒）。
        缓存都会命中的普通替换不预开。返回进程池或 None。"""
        pk = self.classic_pack
        if not CLASSIC_PROCS or only is not None or not self._classic_stale():
            return None
        if getattr(self, '_classic_bg_ready', None) == self._classic_bg_key():
            return None                         # 后台已经提前生成好了
        w = _classic_workers(12 * len(self.classic))
        if w <= 1:
            return None
        try:
            from concurrent.futures import ProcessPoolExecutor
            pool = ProcessPoolExecutor(max_workers=w)
            paths = list(getattr(pk, 'paths', None) or [pk.path])
            for _ in range(w):
                pool.submit(_classic_warm, paths, _texfit._ENC_CACHE['dir'])
            return pool
        except Exception as ex:
            print(f'[一代主战者] 预开子进程失败（照常在用到时再开）：{ex!r}', flush=True)
            return None

    def _classic_files(self, rows, skip_targets, files, stats, report, progress=None, total=1,
                       donor_models=None, frame_slots=None, frame_groups=None, bg=None):
        """生成一代主战者要写进各目标皮肤的文件，放进 files（{哈希: (资源名, 加密后的内容)}）。返回实际做了的 [(A, 一代 ID)]。
        bg：取消标记 = 后台提前生成（_precompute_classic）：只把没缓存的算好放进缓存，返回算了几项；随时可以停。
        donor_models：特殊皮肤借来的模型包 {A: (底子 ID, 明文)}，战斗模型写在它上面（见 _classic_donor_swaps）。"""
        pk = self.classic_pack
        grow = bool(self.allow_grow)       # 设置在算缓存键时就定下来：后台生成期间用户可能正在改，键和内容要对得上
        donor_models = donor_models or {}
        frame_slots = frame_slots or {}
        evo_voice_ok = self._classic_evo_vo = {}   # {A: 语音包由一代生成}（双形态语音，只记有进化形态语音的主战者，见下面）
        lsm = self._lsm()
        # 借用 Type=2 边框槽位时，顺便把通用普通战损背景图（100000_bg）拷过去以免露出原槽位联动背景
        bg100k = None
        bg100k_row = rows.get('UI/BattleLeaderSkinBG/utx_base_btl_leader_100000_bg')
        if bg100k_row is not None and self._file_ok(bg100k_row):
            try:
                import UnityPy
                raw_bg = self._read_orig(bg100k_row)
                if raw_bg:
                    env_bg = UnityPy.load(raw_bg)
                    for ob in env_bg.objects:
                        if ob.type.name == 'Texture2D':
                            bg100k = ob.read().image.convert('RGBA')
                            break
            except Exception:
                bg100k = None
        done = []
        seq = []          # 按原顺序记下要做的事：('msg', 文本, 统计键) / ('item', 序号) / ('end', A, 一代 ID, 名字)
        spool = memuse.Spool(self._spool_dir())
        jobs = []         # [(cid, nm, a, na, dst, kind, mk_override, base, head, key)]
        hits = {}
        asset_names = [n for n in rows if ASSET_ANY.search(n)]      # 先筛一遍皮肤资源，每位只在这里面找（同 is_skin_asset）
        for a, cid in self._classic_pairs(skip_targets):
            L = pk.leaders[cid]
            head = (L.get('frame') or {}).get('head')
            nm = classic.leader_name(L)
            ta = tok(a)
            names = sorted(n for n in asset_names if ta.search(n))
            fid = frame_slots.get(a)
            # 对战里会不会显示一代边框（_rewrite_master：挂了边框槽位，且普通换皮没在这个目标上设战斗界面/进化点/进化演出）
            # → 选择界面圆章画同一套一代边框（frame_key），否则画二代默认框
            medal_fk = (classic.frame_key(cid) if fid and fid != '100000' and not (
                set((getattr(self, '_classic_yield', None) or {}).get(a, ())) & {'battle_ui', 'evo_point', 'evolve'})
                else '')
            if medal_fk == 'default':
                # 没有专属边框（只用一代通用框）的一代主战者：选择界面用游戏默认边框
                # （2026-12-08 用户：「替换后的主战者有自己的专属边框用专属的，没有的就用游戏默认边框」）
                medal_fk = ''
            if fid:
                extra = []
                for fn in (f'UI/LeaderSkinFrame/utx_base_btl_leader_{fid}',
                           f'UI/LeaderSkinFrame/utx_base_btl_leader_{fid}_nm',
                           f'Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_{fid}',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_active',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_active_nm',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_disable',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_disable_nm',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_active',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_active_nm',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_disable',
                           f'UI/LeaderSkinFrame/utx_base_btl_evo_frame_{fid}_super_disable_nm'):
                    if fn in rows and fn not in names:
                        extra.append(fn)
                if fid:
                    # 借来的边框槽位 ID，游戏也拿它拼「对战开场/入场立绘」资源名（vs_<ID>_left），
                    # 不一起替换的话，玩家看到的会是该槽位原主战者的立绘（2026-12-03 用户：「被串到别的主战者了」）
                    for fn in (f'Prefabs/LeaderSkin/vs_{fid}',
                               f'Battle/Textures/LeaderSkinVs/vs_{fid}_left',
                               f'Battle/Textures/LeaderSkinVsLow/vs_{fid}_left_low',
                               f'UI/LeaderSkinHologram/utx_base_leaderskin_thumbnail_{fid}',
                               f'UI/LeaderSkinThumbnail/utx_base_leaderskin_thumbnail_{fid}'):
                        if fn in rows and fn not in names:
                            extra.append(fn)
                if fid != '100000' and not is_special(lsm.get(a)) and bg100k is not None:
                    bgn = f'UI/BattleLeaderSkinBG/utx_base_btl_leader_{fid}_bg'
                    if bgn in rows and bgn not in names:
                        extra.append(bgn)
                names = names + extra
            yielded = (getattr(self, '_classic_yield', None) or {}).get(a)
            if yielded:
                lab = {k: v for k, v, _ in CATEGORIES}
                seq.append(('msg', f'一代 {nm}：{"、".join(lab.get(k, k) for k in sorted(yielded))}用普通换皮里设的来源皮肤，一代不替换这几部分', None))
            # 双形态语音（2026-12-08，圣辉女剑士）：进化后动作改播语音包里新加的事件；语音包不由一代生成时（普通换皮设了语音、
            # 没下载）就不改事件名，不然进化后表情没声音。只有有进化形态语音的主战者才进缓存键，别的主战者缓存照用
            evo_vo = True
            if classic.evo_voice_keys(L):
                evo_vo = any(re.search(rf'/dx_btl_{a}\.pck$', na) and categorize(na) not in (yielded or ())
                             and self._file_ok(rows[na]) for na in names)
                evo_voice_ok[a] = evo_vo
            for na in names:
                if bg is not None:
                    _check(bg)
                dst = rows[na]
                kind = None
                mk_override = None
                recipe = None                    # 子进程用的画法说明（见 _classic_mk）
                if na == f'Prefabs/LeaderSkin/class_{a}':
                    kind = 'class'
                elif na == f'Prefabs/LeaderSkin/vs_{a}' or (fid and na == f'Prefabs/LeaderSkin/vs_{fid}'):
                    kind = 'vs'
                elif re.search(rf'/dx_btl_{a}\.pck$', na):
                    kind = 'voice'
                elif fid and na == f'UI/BattleLeaderSkinBG/utx_base_btl_leader_{fid}_bg' and bg100k is not None:
                    kind = 'image'
                    mk_override = lambda tex, w, h, _bg=bg100k: _bg.resize((w, h))
                    recipe = ('bg', bg100k)
                elif fid and na.startswith(('UI/LeaderSkinFrame/', 'Battle/Textures/LeaderSkin/Mask/')):
                    mk_f = classic.frame_image_for(na, cid)
                    if mk_f:
                        kind = 'image'
                        mk_override = mk_f
                        recipe = ('frame', cid)
                elif na in (f'UI/ClassChar/utx_btn_leader_skin_{a}', f'UI/ClassChar/utx_btn_class_leader_{a}'):
                    # 选择主战者 / 换皮肤列表里的圆章和方形头像（边框画在图里）：圆章在对战里挂一代边框时
                    # （跟 _rewrite_master 改 SkinType 的条件一样）画同一套一代边框，否则二代默认框；方形头像一律二代默认框。
                    # 新画法画不出来（比如游戏里普通皮肤太少、求不出默认框）就按旧画法
                    kind = 'image'
                    if 'leader_skin' in na:
                        mk_new = classic.medal_maker(L, pk, medal_fk or None,
                                                     lambda _r=rows: self._ui_frame_template(_r, 'medal'))
                    else:
                        mk_new = classic.class_icon_maker(L, pk, lambda _r=rows: self._ui_frame_template(_r, 'icon'))
                    mk_old = classic.image_for(na, L, pk)

                    def mk_override(tex, w, h, _n=mk_new, _o=mk_old):
                        im = _n(tex, w, h)
                        return im if im is not None or _o is None else _o(tex, w, h)
                    recipe = ('medal', medal_fk or None) if 'leader_skin' in na else ('icon',)
                elif na.startswith(IMAGE_PREFIXES) and classic.image_for(na, L, pk):
                    kind = 'image'
                    vs_adj = self.classic_adjust_for(cid, 'vs') if '/LeaderSkinVs' in na else None
                    low_adj = self.classic_adjust_for(cid, 'class') if '/LeaderSkinLow/' in na else None
                    if vs_adj:
                        # 低画质对战开场的 2D 立绘也跟着「位置调整」走（2026-12-13）；没调过的照旧（recipe=None）
                        mk_override = classic.image_for(na, L, pk, vs_adj)
                        recipe = ('vsimg', vs_adj)
                    elif low_adj:
                        # 低画质时对战里的主战者静态图跟着「战斗头像框」的调整走（2026-12-17）；没调过的照旧
                        mk_override = classic.image_for(na, L, pk, class_adjust=low_adj)
                        recipe = ('lowimg', low_adj)
                if not kind:
                    continue
                if categorize(na) in (getattr(self, '_classic_yield', None) or {}).get(a, ()):
                    continue                     # 这部分用户另外设了普通换皮（比如开战立绘用二代原生的）
                if not self._file_ok(dst):
                    seq.append(('msg', f'一代 {nm}：{short(na)} 没下载，跳过', 'skipped'))
                    self._inc_note_skip(f'skin:{a}')
                    continue
                donor, base = '', None
                if kind == 'class' and a in donor_models:
                    donor, base = donor_models[a]
                    if base is None:
                        seq.append(('msg', f'一代 {nm}：借普通皮肤 {self._skin_label(donor)} 的模型失败，改用原模型（进化时可能还有原皮肤的专属演出）', None))
                        donor = ''
                adj = self.classic_adjust_for(cid, kind) if kind in ('class', 'vs') else None
                adj = json.loads(json.dumps(adj)) if adj else adj
                key = hashlib.sha1('\0'.join([FIT_CACHE_VER, 'classic', classic.ALGO_VER, pk.ident, cid, a, na,
                                              dst['h'], str(dst['l']), donor, sha1(memuse.data(base)) if base else '']
                                             + (['grow-hq2'] if grow else [])
                                             # 位置调整（2026-12-08）：调过才进键，没调过的键和以前一样、旧缓存照用
                                             + ([f'adj:{json.dumps(adj, sort_keys=True)}'] if adj else [])
                                             + ([f'vsadj:{json.dumps(recipe[1], sort_keys=True)}']
                                                if recipe and recipe[0] == 'vsimg' else [])
                                             + ([f'lowadj:{json.dumps(recipe[1], sort_keys=True)}']
                                                if recipe and recipe[0] == 'lowimg' else [])
                                             # 双形态语音（2026-12-08）：语音包不由一代生成时进化后动作不改事件名，结果不同
                                             + (['evovoice-off'] if kind == 'class' and not evo_vo else [])
                                             # 选择界面圆章/方形头像的边框（2026-12-08）：画法版本 + 用一代边框还是二代默认框
                                             + ([f'{classic.UI_FRAME_VER}:{medal_fk if "leader_skin" in na else "icon"}']
                                                if na in (f'UI/ClassChar/utx_btn_leader_skin_{a}',
                                                          f'UI/ClassChar/utx_btn_class_leader_{a}')
                                                else [])
                                             # 附加边框包（2026-12-13 路西法 1530）：用到它的边框图/圆章把图的指纹进键，换了图会重画
                                             + ([classic.frame_sig(cid)] if recipe and recipe[0] in ('frame', 'medal')
                                                and classic.frame_sig(cid) else [])).encode()).hexdigest()
                idx = len(jobs)
                jobs.append((cid, nm, a, na, dst, kind, mk_override, base, head, key, recipe, adj))
                seq.append(('item', idx, None))
                hit = self._cache_get(key)
                if hit is not None:
                    hits[idx] = (spool.hold(hit[0]),) + tuple(hit[1:])
                    hit = None
            seq.append(('end', a, cid, nm))

        pack = pk               # 下面几个函数在别的线程里跑：用开始时的数据包，期间换了包也不混用
        bc7_each = [1]          # 每个子进程的 BC7 编码进程数（下面开子进程时按核数分）

        def task(job, child, pk):
            """这一项的生成参数（_classic_job 用）；child=True 时只放能传进子进程的数据。"""
            cid, nm, a, na, dst, kind, mk_override, base, head, key, recipe, adj = job
            data_a = memuse.data(base) if base else self._read_orig(dst)
            if data_a is None:
                raise RuntimeError('读不到原文件')
            t = {'kind': kind, 'cid': cid, 'na': na, 'a': a, 'dst': dict(dst), 'data_a': data_a, 'head': head,
                 'grow': grow, 'evo_voice': evo_voice_ok.get(a, True), 'adjust': adj}
            if child:
                if recipe and recipe[0] == 'medal':          # 模板图在主进程里算好（要读游戏里十几个皮肤，有缓存）
                    recipe = ('medal', recipe[1], self._ui_frame_template(rows, 'medal'))
                elif recipe and recipe[0] == 'icon':
                    recipe = ('icon', None, self._ui_frame_template(rows, 'icon'))
                t.update(child=True, paths=list(getattr(pk, 'paths', None) or [pk.path]),
                         enc_dir=_texfit._ENC_CACHE['dir'], recipe=recipe, bc7=bc7_each[0])
            else:
                t.update(pk=pk, mk=mk_override)
            return t

        def finish(job, res, strict):
            """_classic_job 的结果 → (明文, 日志, 统计)；class/vs 在这里定长。strict：图片没画出来就报错（好重试）。"""
            kind = job[5]
            notes = list(res.get('notes') or [])
            fitted = res.get('fitted')
            if strict and kind == 'image' and fitted is None and res.get('img_fail'):
                raise RuntimeError('图片没有生成出来')
            # 语音放不下时 rewrite_voice_pck 已写明原因（保留原语音），不再算“放不进原文件”
            return (fitted, notes, {'kept': 1} if kind == 'voice' and fitted is None else {})

        def gen(job):
            na = job[3]
            pk = pack
            hit = None
            for attempt in (0, 1):
                try:
                    hit = finish(job, _classic_job(task(job, False, pk)), attempt == 0)
                    break
                except Exception as ex:
                    import traceback
                    print(f'[一代主战者] {na} 第 {attempt + 1} 次生成失败：\n' + traceback.format_exc(), flush=True)
                    hit = (None, [f'失败：{na}：{ex}'], {'failed': 1})
                    if attempt == 0:
                        try:
                            pk = classic.Pack(getattr(pk, 'paths', pk.path))      # 换一个新的文件句柄重读（保留叠加补充包）
                        except Exception:
                            break
            return hit

        proc = None
        stuck_lock = threading.Lock()      # 子进程卡死后改在本进程里做：一次一项，别又把内存占满
        running = {}                       # 正在生成的项：序号 → 开始时间（界面上显示在做哪一项、做了多久）

        def gen_child(job):
            """交给子进程生成（真正多核同时算）；子进程出任何问题都退回本进程线程里按原来的方式做。"""
            if bg is not None:
                _check(bg)
            try:
                return finish(job, procwatch.result(proc, proc.submit(_classic_job, task(job, True, pack))), True)
            except Exception as ex:
                self._cancel_point()            # 用户取消了：池子是被关掉的，别再改在本进程里重做
                if bg is not None:              # 后台的不在本进程里补做（会拖慢界面），留给替换时做；失败的结果不进缓存
                    _check(bg)
                    if isinstance(ex, (procwatch.PoolStuck, BrokenExecutor)) or getattr(proc, '_svwb_dead', False):
                        raise
                    return None, [f'失败：{job[3]}：{ex}'], {'failed': 1}
                dead = isinstance(ex, (procwatch.PoolStuck, BrokenExecutor)) or getattr(proc, '_svwb_dead', False)
                print(f'[一代主战者] {job[3]} 子进程{"不动了" if dead else "生成失败"}，改在本进程里做：{ex!r}', flush=True)
                if not dead:
                    return gen(job)
                # 池子没了，排队的都会回到这里：一次只做一项，别一起涌进本进程又把内存占满
                with stuck_lock:
                    if not stats.get('pool_stuck'):
                        stats['pool_stuck'] = 1
                        self.log('生成用的子进程没有反应（多半是内存不够），改成一项一项做，会慢一些；关掉占内存的程序会快很多')
                    return gen(job)

        def pool_ref(p):
            nonlocal proc
            proc = p

        # 第二遍：没命中缓存的并行生成。原来一项一项串行做，三位一代主战者首次生成要两三分钟（2026-12-05 用户：替换太慢）。
        # 数据包读取有锁；手机版内存小，仍然一项一项做
        todo = [i for i in range(len(jobs)) if i not in hits]
        if bg is not None:
            if todo:
                self._classic_bg_run(jobs, todo, gen_child, bc7_each, bg, pool_ref)
            return len(todo)
        workers = _classic_workers(len(todo))
        if not (workers > 1 and len(todo) > 1) and getattr(self, '_classic_pool', None) is not None:
            self._classic_pool.shutdown(wait=False, cancel_futures=True)       # 预开了但这次用不上
            self._classic_pool = None
        label = {}
        for i in todo:
            c_, nm_, a_, na_ = jobs[i][:4]
            label[i] = f'一代主战者 {nm_} → {self._skin_label(a_)}：{short(na_)}'
        if progress and todo:
            progress(total - 1, total, label[todo[0]])
        if workers > 1 and len(todo) > 1:
            # 2026-12-11 提速：重活交给子进程（线程受 GIL 限制，几位一代几乎是轮流算的）。临时画法函数传不进子进程，
            # 改传画法说明（recipe），子进程用 _classic_mk 自己拼
            child = list(todo) if CLASSIC_PROCS else []
            pre = getattr(self, '_classic_pool', None)
            self._classic_pool = None
            if len(child) > 1 and pre is not None:
                proc = pre                              # 替换开始时已经在后台开好、预热过的（_classic_prewarm）
            elif len(child) > 1:
                try:
                    from concurrent.futures import ProcessPoolExecutor
                    proc = ProcessPoolExecutor(max_workers=min(workers, len(child)))
                except Exception as ex:
                    print(f'[一代主战者] 开不了子进程，改用线程：{ex!r}', flush=True)
                    proc = None
            elif pre is not None:
                pre.shutdown(wait=False, cancel_futures=True)
            try:
                # 最重的先交（战斗模型 > 对战立绘 > 语音 > 图片）：按位提交时最后一位的战斗模型很晚才开始，
                # 别的都做完了还要单独等它十几秒（2026-12-11 测时）
                order = sorted(todo, key=lambda i: (self.CLASSIC_HEAVY.get(jobs[i][5], 3), i))
                heavy = _heavy_workers(workers)
                # 子进程里的 BC7 大图编码分到的核数（2026-12-13）：以前子进程里不开编码进程池，战斗模型/对战立绘的大贴图
                # 单进程编码，并行时反而比逐项跑慢 3 倍。按「核数 - 2」平分给同时在跑的子进程，最多 8
                if proc is not None:
                    bc7_each[0] = _encode_workers(min(len(child), heavy))
                def timed(i):
                    self._cancel_point()
                    with memuse.gate.room(_classic_gb(jobs[i])):        # 内存不够时等前面的做完
                        running[i] = time.time()
                        try:
                            return (gen_child if proc is not None and i in child else gen)(jobs[i])
                        finally:
                            running.pop(i, None)

                # 最费内存的和其它的分两队：大模型同时做的个数单独限制，小图照样占满剩下的子进程
                big = {i for i in order if jobs[i][5] in ('class', 'vs')}
                with ThreadPoolExecutor(max_workers=heavy) as ex_big, \
                        ThreadPoolExecutor(max_workers=workers) as ex:
                    futs = {(ex_big if i in big else ex).submit(timed, i): i for i in order}
                    left = set(futs)
                    while left:
                        ok, left = wait_futures(left, timeout=1, return_when=FIRST_COMPLETED)
                        if self._apply_cancel is not None and self._apply_cancel.is_set():
                            # 用户取消（2026-12-21）：排队的撤掉、子进程池关掉，正在做的很快会出错退出
                            for f in left:
                                f.cancel()
                            if proc is not None:
                                procwatch.kill(proc)       # 连正在算的子进程一起结束（只在算、没写游戏），不用等它做完
                            self._cancel_point()
                        for fut in ok:
                            i = futs[fut]
                            res = fut.result()
                            self._cache_put(jobs[i][9], res)
                            hits[i] = (spool.hold(res[0]),) + tuple(res[1:])
                            futs.pop(fut)
                            res = None
                        fut = ok = None
                        if progress and left:
                            # 显示还在做的里面最久的那项，不再停在「最后做完的那项」上（看着像卡死，2026-12-18）
                            now = sorted(running.items(), key=lambda x: x[1])
                            if now:
                                i, t0 = now[0]
                                sec = int(time.time() - t0)
                                progress(total - 1, total, label[i] + f'（还剩 {len(left)} 项' + (f'，这项已用 {sec} 秒' if sec >= 5 else '') + '）')
            finally:
                if proc is not None:
                    stats.pop('pool_stuck', 0)
                    procwatch.close(proc)
        else:
            for i in todo:
                if progress:
                    progress(total - 1, total, label[i])
                res = gen(jobs[i])
                self._cache_put(jobs[i][9], res)
                hits[i] = (spool.hold(res[0]),) + tuple(res[1:])

        # 第三遍：按原顺序汇总（日志顺序和以前一样）
        wrote = 0
        for op in seq:
            if op[0] == 'msg':
                report.append(op[1])
                if op[2]:
                    stats[op[2]] = stats.get(op[2], 0) + 1
                continue
            if op[0] == 'end':
                _, a, cid, nm = op
                if wrote:
                    done.append((a, cid))
                    report.append(f'一代主战者：{nm} 已放进 {self._skin_label(a)}（{wrote} 个资源）')
                wrote = 0
                continue
            cid, nm, a, na, dst = jobs[op[1]][:5]
            fitted, notes, add = hits.pop(op[1])
            fitted = memuse.data(fitted)
            report.extend(f'一代 {nm}：{x}' for x in notes)
            for k2, v in add.items():
                stats[k2] = stats.get(k2, 0) + v
            if fitted is None:
                self._inc_note_skip(f'skin:{a}')
                if not add:
                    report.append(f'一代 {nm}：{short(na)} 放不进原文件，跳过')
                    stats['too_big'] = stats.get('too_big', 0) + 1
                continue
            files[dst['h']] = (na, xor_file(fitted, dst['e']))
            if frame_groups is not None and not is_skin_asset(na, a):
                frame_groups[dst['h']] = f'skin:{a}'
            wrote += 1
        return done

    CLASSIC_HEAVY = {'class': 0, 'vs': 1, 'voice': 2}

    def _classic_bg_run(self, jobs, todo, gen_child, bc7_each, cancel, set_pool):
        """后台提前生成：少量低优先级子进程做 todo 里的项，做完一项存一项。取消时 1 秒左右停下，抛 Cancelled。"""
        from concurrent.futures import ProcessPoolExecutor
        w = min(_classic_bg_workers(len(todo)), len(todo))
        bc7_each[0] = min(2, _encode_workers(w))
        pool = ProcessPoolExecutor(max_workers=w, initializer=_classic_bg_child)
        set_pool(pool)
        order = sorted(todo, key=lambda i: (self.CLASSIC_HEAVY.get(jobs[i][5], 3), i))
        ex = ThreadPoolExecutor(max_workers=w)
        try:
            def one(i):
                with memuse.gate.room(_classic_gb(jobs[i]), functools.partial(_check, cancel)):
                    return gen_child(jobs[i])
            futs = {ex.submit(one, i): i for i in order}
            left = set(futs)
            while left:
                ok, left = wait_futures(left, timeout=0.2, return_when=FIRST_COMPLETED)
                for fut in ok:
                    self._cache_put(jobs[futs[fut]][9], fut.result())
                _check(cancel)
            procwatch.close(pool)
        except BaseException:
            procwatch.kill(pool)
            raise
        finally:
            ex.shutdown(wait=True, cancel_futures=True)

    def _skin_label(self, sid):
        # 优先用皮肤列表里的中文名：主数据 LeaderSkinMaster 的名字列国服是日文（歪原火織），国际服是序号（3）
        # 名字表按资源索引缓存：原来每次都调 catalogue()（要逐个检查两千多个文件在不在），
        # 一次替换写日志就调八十多次、查二十多万次文件，白花七八秒（2026-12-05 性能测试）
        try:
            rows = self._rows()
            cache = getattr(self, '_label_names', None)
            if not cache or cache[0] is not rows:
                if self._master(rows) is None:
                    self._read_master(rows)
                labels, _ = self._labels(rows)
                names = {str(r[0]): labels.get(f'LSPT_N{r[0]}') or r[2] for r in self._master(rows).table('LeaderSkinMaster')}
                self._label_names = cache = (rows, names)
            nm = cache[1].get(str(sid))
            if nm:
                return f'{nm}({sid})'
        except Exception:
            pass
        try:
            lsm = self._lsm()
            r = lsm.get(str(sid))
            return f'{r[2]}({sid})' if r else str(sid)
        except Exception:
            return str(sid)

    # 二代台词标签 → 一代表情编号
    # good ↔ 一代 3 号、sorry ↔ 4 号：和 classic.VOICE_MAP 的 05_1/06_1 一致（照官方怀旧皮肤，见那里的说明）
    CLASSIC_LABELS = {'hello': 1, 'thanks': 2, 'sorry': 4, 'good': 3, 'shock': 5, 'think': 6, 'excite': 8,
                      'lose1': 15, 'lose2': 16, 'extra1': 17, 'extra2': 18, 'extra3': 19}

    def _classic_labels(self, d, classic_done):
        """名字（LSPT_N）和对战台词字幕（ET_*）换成一代的；一代没有文本的台词留空。返回改了几条。"""
        pk = self.classic_pack
        if not pk or not classic_done:
            return 0
        n = 0

        def put(key, text):
            nonlocal n
            if key in d:
                r = list(d[key])
                if r[1] != text:
                    r[1] = text
                    d[key] = r
                    n += 1
        for a, cid in classic_done:
            L = pk.leaders.get(str(cid))
            if not L:
                continue
            nm = L.get('name') or {}
            put(f'LSPT_N{a}', classic.leader_name(L))
            put(f'LSPT_N{a}_ENG', nm.get('eng') or nm.get('jpn') or classic.leader_name(L))
            put(f'LSPT_C{a}', '——')
            txt = L.get('text') or {}
            for lab, eid in self.CLASSIC_LABELS.items():
                t = txt.get(str(eid)) or {}
                put(f'ET_{lab}_{a}', t.get('chs') or t.get('cht') or t.get('jpn') or '')
                put(f'ET_{lab}_{a}_ENG', t.get('eng') or t.get('jpn') or '')
        return n

    def _classic_evo_labels(self, d, classic_done):
        """进化后字幕（2026-12-08，圣辉女剑士）：hotfix 的 OnEmote 补丁在主战者进化后把查字幕的皮肤 ID 加上
        hotfix.ZEVO_LABEL_OFFSET，这里给有「进化后立绘」的一代主战者写好那组标签：先把最终的 ET_*_<A> 全部照抄一份
        （普通换皮、Mod 写的也跟着走），语音包由一代生成时，有进化形态的那几句换成进化形态台词。返回改了几条。
        要在所有台词标签都写完之后调用。"""
        pk = self.classic_pack
        if not pk or not classic_done or self.is_intl():
            return 0
        off = hotfix.ZEVO_LABEL_OFFSET
        evo_ok = getattr(self, '_classic_evo_vo', None) or {}
        yielded = getattr(self, '_classic_yield', None) or {}
        n = 0
        for x in classic_done:
            a = str(x[0])
            L = pk.leaders.get(str(x[1]))
            if not L or not classic.has_evolved_look(L) or not a.isdigit():
                continue
            b = str(int(a) + off)
            pat = re.compile(rf'^(ET_.+_){re.escape(a)}(_ENG)?$')
            for key in [k for k in d if pat.match(k)]:
                m = pat.match(key)
                nk = f'{m.group(1)}{b}{m.group(2) or ""}'
                r = list(d[key])
                r[0] = nk
                if nk not in d or list(d[nk]) != r:
                    d[nk] = r
                    n += 1
            # 语音包让给普通换皮的（evo_ok 为 False）进化后播的还是普通语音，字幕就照抄普通的
            if not evo_ok.get(a, 'voice' not in (yielded.get(a) or ())):
                continue
            tx = classic.evo_texts(L)
            for lab, eid in self.CLASSIC_LABELS.items():
                t = tx.get(str(eid))
                if not t:
                    continue
                for key, val in ((f'ET_{lab}_{b}', t.get('chs') or t.get('cht') or t.get('jpn') or ''),
                                 (f'ET_{lab}_{b}_ENG', t.get('eng') or t.get('jpn') or '')):
                    if key in d and d[key][1] != val:
                        r = list(d[key])
                        r[1] = val
                        d[key] = r
                        n += 1
        return n

    # 乐园（3D 小人）可替换的部位槽位：槽位键、界面标签、对应的 master 表
    AVATAR_SLOTS = (
        ('head', '发型', 'AvatarPartsHead'),
        ('tops', '上衣', 'AvatarPartsTops'),
        ('bottoms', '下装', 'AvatarPartsBottoms'),
        ('shoes', '鞋子', 'AvatarPartsShoes'),
        ('costume', '套装', 'AvatarPartsCostume'),
        ('socks', '袜子', 'AvatarPartsSocks'),
        ('glasses', '眼镜', 'AvatarPartsGlasses'),
    )

    # 变身套装（AvatarPartsCostume）每行：[0]套装 ID [1]模型名 [2]默认配色 [3]可选配色 [4][语音, 动作组]
    # [5]专属动作 ID（AvatarEmoteMaster 里动作组 2 的那行，游戏叫 DedicatedEmoteId） [6]性别骨架（1 男 2 女）
    # [7]体型（1 S 2 M 3 L） [8]排序 [9]其它。
    # 「A 显示成 B」：A 这一行除了自己的 ID、专属动作、排序，其余都换成 B 的——只换模型名的话，A 的配色序号在 B 里
    # 可能没有（芙莉莲系列只有 1 种配色），男女骨架、体型也对不上，会加载失败或动作错乱。
    # 专属动作 ID 不能换：乐园的动作菜单是服务器按 A 下发的（里面是 A 的专属动作 ID），客户端还拿它判断「这是不是
    # 套装动作」。要播 B 的专属动作，是在动作表里把 A 的专属动作那行的动画换成 B 的（见 _rewrite_emotes）。
    COSTUME_COPY = (1, 2, 3, 4, 6, 7)
    # 动作表（AvatarEmoteMaster）每行：[0]动作 ID [1]动作组（1 通用 2 套装专属） [2]动画名 an_{0}_cmn_emote_N
    # [3]名字文字 [4]? [5]音效 [6..10]手持道具 [11]?。「X 播 Y」：X 这行的动画、名字、音效、道具换成 Y 的。
    EMOTE_COPY = (2, 3, 5, 6, 7, 8, 9, 10)

    def avatar_morph_rules(self):
        """「无变身套装替换」规则：[(上衣 ID, 套装 ID, 配色)]。配置里记成 ['morph', 上衣 ID, '套装 ID:配色']。"""
        out = []
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'morph':
                continue
            try:
                cos, _, col = str(dst).partition(':')
                out.append((int(src), int(cos), int(col or 1)))
            except ValueError:
                continue
        return [r[1:] for r in parkpatch.norm_rules([(parkpatch.MORPH, *x) for x in out])]

    @staticmethod
    def _costume_colors(r):
        """套装行的全部配色编号（升序）。"""
        lst = r[3] if isinstance(r[3], list) and r[3] else [r[2]]
        try:
            return sorted({int(x) for x in lst})
        except (TypeError, ValueError):
            return [1]

    @staticmethod
    def _costume_ncolor(r):
        """套装行的配色数（可选配色是 1..N 的排列，取最大值）。"""
        lst = r[3] if isinstance(r[3], list) and r[3] else [r[2]]
        try:
            return max(int(x) for x in lst)
        except (TypeError, ValueError):
            return 1

    def park_rules(self, mm=None):
        """Presentation.bytes 代码补丁的规则（见 parkpatch）：变身 (1, 上衣, 套装, 配色) + 配色修正 (2, 套装, 配色数, 默认配色)。
        配色修正：套装 A 显示成配色更少的 B 时，穿着 B 没有的配色编号就改用 B 的默认配色，不再白模。"""
        try:
            mm = mm or self._master()
            rows = self._costume_rows(mm) if mm and 'AvatarPartsCostume' in mm.header else []
        except Exception:
            rows = []
        orig = {str(r[0]): r for r in rows}
        eff = dict(orig)                              # 套装互换后每套实际显示的那行
        for slot, src, dst in self.avatar or []:
            if str(slot) == 'costume':
                a, b = self._costume_key(rows, src), self._costume_key(rows, dst)
                if a and b and a != b:
                    eff[a] = orig[b]
        out = []
        # 用户指定的目标配色 ['costcolor', 套装A, 配色]：穿 A 时固定显示成这种配色（配色数记 0，见 parkpatch.norm_rules）
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'costcolor':
                continue
            a = self._costume_key(rows, src)
            e = eff.get(a) if a else None
            try:
                col = int(dst)
            except ValueError:
                continue
            if e is not None and col in self._costume_colors(e):
                out.append((parkpatch.COLORFIX, int(a), 0, col))
        for tops, cos, col in self.avatar_morph_rules():
            e = eff.get(str(cos))
            if e is not None and not 1 <= col <= self._costume_ncolor(e):
                col = int(e[2]) if isinstance(e[2], int) else 1
            out.append((parkpatch.MORPH, tops, cos, col))
        for a, r in orig.items():
            e = eff[a]
            if e is not r and self._costume_ncolor(e) < self._costume_ncolor(r):
                d = int(e[2]) if isinstance(e[2], int) else 1
                out.append((parkpatch.COLORFIX, int(a), self._costume_ncolor(e), d))
        return list(parkpatch.norm_rules(out))

    def _emote_map(self, mm):
        """动作替换 {X: Y}：套装 A 显示成 B 时 A 的专属动作播 B 的；再加上用户指定的 ['emote', X, Y]（优先）。"""
        if 'AvatarEmoteMaster' not in mm.header:
            return {}
        ids = {r[0] for r in mm.table('AvatarEmoteMaster') if r}
        want = {}
        if 'AvatarPartsCostume' in mm.header:
            rows = self._costume_rows(mm)
            ded = {str(r[0]): r[5] for r in rows}
            for slot, src, dst in self.avatar or []:
                if str(slot) != 'costume':
                    continue
                a, b = self._costume_key(rows, src), self._costume_key(rows, dst)
                if a and b and a != b:
                    x, y = ded.get(a), ded.get(b)
                    if isinstance(x, int) and isinstance(y, int) and x > 0 and y > 0 and x != y and x in ids and y in ids:
                        want[x] = y
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'emote':
                continue
            try:
                x, y = int(src), int(dst)
            except ValueError:
                continue
            if x != y and x in ids and y in ids:
                want[x] = y
        return want

    def _rewrite_emotes(self, mm):
        want = self._emote_map(mm)
        if not want:
            return 0
        rows = mm.table('AvatarEmoteMaster')
        orig = {r[0]: list(r) for r in rows if r}
        out, n = [], 0
        for r in rows:
            y = want.get(r[0]) if r else None
            if y is not None and len(r) > max(self.EMOTE_COPY) and len(orig[y]) > max(self.EMOTE_COPY):
                nr = list(r)
                for i in self.EMOTE_COPY:
                    nr[i] = orig[y][i]
                out.append(nr)
                n += 1
            else:
                out.append(r)
        if n:
            mm.set_table('AvatarEmoteMaster', out)
        return n

    def _costume_rows(self, mm):
        return [r for r in mm.table('AvatarPartsCostume') if len(r) > 7 and isinstance(r[1], str)]

    def _costume_key(self, rows, v):
        """配置里的套装：套装 ID（新）或模型名（旧版配置）→ 套装 ID。"""
        v = str(v)
        for r in rows:
            if str(r[0]) == v or r[1] == v:
                return str(r[0])
        return None

    def _rewrite_costumes(self, mm):
        if 'AvatarPartsCostume' not in mm.header:
            return 0
        rows = self._costume_rows(mm)
        orig = {str(r[0]): list(r) for r in rows}
        want = {}
        for slot, src, dst in self.avatar or []:
            if str(slot) != 'costume':
                continue
            a, b = self._costume_key(rows, src), self._costume_key(rows, dst)
            if a and b and a != b:
                want[a] = b
                na, nb = (len(orig[k][3]) if isinstance(orig[k][3], list) else 1 for k in (a, b))
                if nb < na and self.is_intl():
                    # 游戏按「模型名 + 正在穿的配色编号」找贴图包（p2_<模型>_00N_packages）。要显示成的套装配色少，
                    # 穿着第 nb+1 种以后的配色就找不到贴图，小人全白、眼睛没颜色（2026-12-04 用户：c_zoe01 5 色 → c_fr01 1 色）。
                    # 国服由 parkpatch 的配色修正自动改成默认配色（见 park_rules），国际服没有热更新代码只能提醒
                    self.log(f'乐园小人：{orig[a][1]} 有 {na} 种配色，换成的 {orig[b][1]} 只有 {nb} 种。'
                             f'游戏里穿的如果是第 {nb + 1} 种及以后的配色，小人会因为找不到贴图显示成全白——'
                             f'请在乐园的衣柜里把这套的配色换成前 {nb} 种')     # core 的 log 只收一个参数
        if not want:
            return 0
        out, n = [], 0
        for r in mm.table('AvatarPartsCostume'):
            b = want.get(str(r[0])) if r else None
            if b:
                nr = list(r)
                for i in self.COSTUME_COPY:
                    nr[i] = orig[b][i]
                out.append(nr)
                n += 1
            else:
                out.append(r)
        mm.set_table('AvatarPartsCostume', out)
        return n

    TOPS_ICON_DIR = 'UI/AvatarPartsIcon/tops/'
    COSTUME_ICON_FMT = 'UI/AvatarPartsIcon/costume/icon_{}_{:03d}'     # 套装每种配色一张（衣柜里的图）
    EMOTE_ICON_FMT = 'UI/EmoteIcon/utx_ic_mtv_emote_{:03d}'

    def _tops_icons(self, rows=None):
        """{上衣 ID: [图标资源名, ...]}（游戏衣柜里的图标 icon_<上衣>_<配色>，只列本地有的）。"""
        rows = rows or self._rows()
        out = {}
        for k in rows:
            if k.startswith(self.TOPS_ICON_DIR):
                m = re.match(r'icon_(\d+)_(\d+)$', k[len(self.TOPS_ICON_DIR):])
                if m:
                    out.setdefault(m.group(1), []).append(k)
        return out

    def avatar_icon(self, kind, item_id):
        """乐园界面用的小图标 PNG：kind='tops' 上衣（优先默认配色那张）、'emote' 动作。没有返回 None。
        从游戏资源里解出来，缓存在 state_dir/avatar_icons。"""
        item_id = str(item_id)
        if kind == 'costume':                       # id = <套装>_<配色>
            if not re.match(r'^\d{1,10}_\d{1,3}$', item_id):
                return None
        elif kind not in ('tops', 'emote') or not item_id.isdigit():
            return None
        cache = os.path.join(self.state_dir, 'avatar_icons', f'{kind}_{item_id}.png')
        if os.path.isfile(cache):
            with open(cache, 'rb') as fp:
                return fp.read()
        rows = self._rows()
        if kind == 'tops':
            names = sorted(self._tops_icons(rows).get(item_id) or [])
            try:
                mm = self._master(rows)
                dflt = next((r[2] for r in mm.table('AvatarPartsTops') if r and str(r[0]) == item_id), None)
            except Exception:
                dflt = None
            first = f'{self.TOPS_ICON_DIR}icon_{item_id}_{dflt}'
            if first in names:
                names.remove(first)
                names.insert(0, first)
        elif kind == 'costume':
            cid, col = item_id.split('_')
            names = [self.COSTUME_ICON_FMT.format(int(cid), int(col))]
        else:
            names = [self.EMOTE_ICON_FMT.format(int(item_id))]
        from PIL import Image
        for nm in names:
            row = rows.get(nm)
            data = self._read_orig(row) if row else None
            if not data:
                continue
            try:
                env = UnityPy.load(data)
                objs = sorted(env.objects, key=lambda o: o.type.name != 'Sprite')
                im = next((o.read().image for o in objs if o.type.name in ('Sprite', 'Texture2D')), None)
            except Exception:
                im = None
            if im is None:
                continue
            im = im.convert('RGBA')
            bbox = im.getbbox()
            if bbox:
                im = im.crop(bbox)
            im.thumbnail((128, 128), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, 'PNG', optimize=True)
            out = buf.getvalue()
            try:
                os.makedirs(os.path.dirname(cache), exist_ok=True)
                with open(cache + '.tmp', 'wb') as fp:
                    fp.write(out)
                os.replace(cache + '.tmp', cache)
            except OSError:
                pass
            return out
        return None

    def avatar_extras(self):
        """「无变身套装替换」和「专属动作」用的列表：
        tops [{id, model, name}]、emotes 普通动作 [{id, name}]、dedicated 专属动作 [{id, name, costume}]。"""
        rows_idx = self._rows()
        mm = self._master(rows_idx)
        if not mm:
            return {'tops': [], 'emotes': [], 'dedicated': []}
        lab, _ = self._labels(rows_idx)
        pm = {r[0]: r for r in mm.table('AvatarPartsMaster')} if 'AvatarPartsMaster' in mm.header else {}

        def item_name(i):
            key = (pm.get(i) or [None, None, f'MetaverseItemNameText_{i}'])[2]
            return str(lab.get(key) or lab.get(f'MetaverseItemNameText_{i}') or '').strip()
        tops = []
        icons = self._tops_icons(rows_idx)
        if 'AvatarPartsTops' in mm.header:
            for r in mm.table('AvatarPartsTops'):
                if len(r) > 1 and isinstance(r[0], int) and isinstance(r[1], str):
                    nm = item_name(r[0])
                    tops.append({'id': str(r[0]), 'model': r[1], 'name': nm or r[1], 'hidden': not nm,
                                 'icon': str(r[0]) in icons})
            tops.sort(key=lambda t: (t['hidden'], not t['icon']))
        emotes, dedicated = [], []
        if 'AvatarEmoteMaster' in mm.header:
            ded_of, ded_cos = {}, {}
            if 'AvatarPartsCostume' in mm.header:
                for r in self._costume_rows(mm):
                    if isinstance(r[5], int) and r[5] > 0:
                        ded_of.setdefault(r[5], item_name(r[0]) or r[1])
                        ded_cos.setdefault(r[5], str(r[0]))
            emote_icons = {k[len('UI/EmoteIcon/utx_ic_mtv_emote_'):] for k in rows_idx
                           if k.startswith('UI/EmoteIcon/utx_ic_mtv_emote_')}
            for r in mm.table('AvatarEmoteMaster'):
                if len(r) < 6 or not isinstance(r[0], int) or not isinstance(r[3], str):
                    continue
                name = str(lab.get(r[3]) or '').strip()
                if r[1] == 2:
                    dedicated.append({'id': str(r[0]), 'name': name or f'专属动作 {r[0]}',
                                      'costume': ded_of.get(r[0], ''), 'costumeId': ded_cos.get(r[0], '')})
                elif r[1] == 1 and r[4] and name and '{Sequence}' not in str(r[2]):
                    # 动作组 1 里 [4] 为 0 的是 NPC / 剧情用的，玩家拿不到
                    emotes.append({'id': str(r[0]), 'name': name, 'icon': f'{r[0]:03d}' in emote_icons})
        return {'tops': tops, 'emotes': emotes, 'dedicated': dedicated}

    def avatar_costumes(self):
        """乐园小人的全部变身套装：[{id, model, name, hidden, colors}]，名字取游戏内文字（MetaverseItemNameText_<ID>）。"""
        rows_idx = self._rows()
        mm = self._master(rows_idx)
        if not mm or 'AvatarPartsCostume' not in mm.header:
            return []
        lab, _ = self._labels(rows_idx)
        pm = {r[0]: r for r in mm.table('AvatarPartsMaster')} if 'AvatarPartsMaster' in mm.header else {}
        out = []
        for r in self._costume_rows(mm):
            key = (pm.get(r[0]) or [None, None, f'MetaverseItemNameText_{r[0]}'])[2]
            name = str(lab.get(key) or lab.get(f'MetaverseItemNameText_{r[0]}') or '').strip()
            hidden = not name
            out.append({'id': str(r[0]), 'model': r[1], 'name': name or f'未上架套装（{r[1]}）', 'hidden': hidden,
                        'colors': len(r[3]) if isinstance(r[3], list) else 1,
                        'defColor': r[2] if isinstance(r[2], int) else 1,
                        # 每种配色的编号，以及游戏里有图标的那些（界面上配色缩略图用 /api/avatar_icon?kind=costume）
                        'colorList': self._costume_colors(r),
                        'colorIcons': [c for c in self._costume_colors(r)
                                       if self.COSTUME_ICON_FMT.format(r[0], c) in rows_idx],
                        'dedicated': str(r[5]) if isinstance(r[5], int) and r[5] > 0 else ''})
        out.sort(key=lambda x: (x['hidden'], int(x['id'])))
        return out

    def _rewrite_master(self, mdata, swaps, classic_done=(), donors=(), frame_slots=None):
        mod_labels = []        # Mod 自带的名字/字幕：在底子皮肤的之后再写，所以 Mod 有的优先
        for x in swaps:
            if str(x[1]).startswith(thirdmod.MOD_PREFIX):
                labs = (thirdmod.load_mod(self.mods_dir, x[1]) or {}).get('labels') or {}
                if labs:
                    mod_labels.append((str(x[0]), x[2] if len(x) > 2 else None, labs))
        swaps = self._mod_effective(swaps)
        mm = MasterMemory(mdata)
        lab = mm.table('MasterTextLabel')
        d = {r[0]: r for r in lab}
        # 换皮复制名字/字幕时一律从改之前的标签取（2026-12-10：原来从正在改的 d 里取，来源皮肤自己也被换过时——两个皮肤
        # 互换、A←B 同时 B←C、来源位置放了一代主战者——就拿到改过的名字，沙箱测 1401⇄1601 后者叫成了芙莉莲）
        src_text = {k: r[1] for k, r in d.items()}
        n = self._classic_labels(d, classic_done)
        rows_idx = self._rows()
        lsm_raw = mm.table('LeaderSkinMaster')
        by_lsm = {str(r[0]): r for r in lsm_raw}
        him_ids = ({str(r[0]) for r in mm.table('HomeIllustrationMaster')}
                   if 'HomeIllustrationMaster' in mm.header else set())

        def home_src(b, parts):
            if parts == ('home',):
                return b
            return self._home_source(rows_idx, b, by_lsm, him_ids) or b

        for a, b, parts in swaps:
            if parts == SLEEVE_PARTS or str(b).startswith(thirdmod.MOD_PREFIX):
                continue
            want_sub, want_home = wants(parts, 'subtitle'), wants(parts, 'home')
            if not want_sub and not want_home:
                continue
            if want_sub:
                pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(b)))
                for key, text in list(src_text.items()):
                    if pat.match(key) and not key.startswith(HOME_LABEL):
                        ka = rep(key, b, a)
                        if ka not in d:
                            continue
                        nr = list(d[ka])
                        nr[1] = text
                        d[ka] = nr
                        n += 1
            if want_home:
                hb = home_src(b, parts)
                hpat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(hb)))
                for key, text in list(src_text.items()):
                    if hpat.match(key) and key.startswith(HOME_LABEL):
                        ka = rep(key, hb, a)
                        if ka not in d:
                            continue
                        nr = list(d[ka])
                        nr[1] = text
                        d[ka] = nr
                        n += 1
        for a, parts, labs in mod_labels:
            for key, text in labs.items():
                sid = thirdmod.label_sid(key)
                if not sid or not wants(parts, 'home' if key.startswith(HOME_LABEL) else 'subtitle'):
                    continue
                ka = rep(key, sid, a)
                if ka in d and str(d[ka][1]) != str(text):
                    nr = list(d[ka])
                    nr[1] = str(text)
                    d[ka] = nr
                    n += 1
        # 卡面互换勾了「名字也换」：目标卡显示来源卡的原名（2026-12-06 用户要求）；「卡牌改名」里手动改的优先，在下面覆盖
        self._face_names = 0
        face_names = {}
        if any(len(p) > 4 and p[4] for p in self.faces_effective()):
            ocm = {r[0]: r for r in mm.original_table('CardMaster')}
            olab = {r[0]: r[1] for r in mm.original_table('MasterTextLabel')}
            for a, b, *rest in self.faces_effective():
                if not (len(rest) > 2 and rest[2]):
                    continue
                ba, bb = (ocm.get(a) or [a, a])[1], (ocm.get(b) or [b, b])[1]
                nb = olab.get(f'CN_{bb}') or olab.get(f'CN_{b}')
                if nb and f'CN_{ba}' in d:
                    face_names[str(ba)] = str(nb)
        manual = {str(k) for k in (self.names or {})}
        for cid, new_name in face_names.items():
            key = f'CN_{cid}'
            if cid not in manual and str(d[key][1]) != new_name:
                nr = list(d[key])
                nr[1] = new_name
                d[key] = nr
                n += 1
                self._face_names += 1
        # 卡牌改名：游戏显示卡名读的是 MasterTextLabel['CN_<基础卡ID>']（同一基础卡的普通/闪/异画共用）
        for cid, new_name in (self.names or {}).items():
            key = f'CN_{cid}'
            if key in d and str(d[key][1]) != str(new_name):
                nr = list(d[key])
                nr[1] = str(new_name)
                d[key] = nr
                n += 1
        n += self._classic_evo_labels(d, classic_done)
        n += self._xstyle_labels(d)
        if n:
            newlab = [d[k] for k in sorted(d, key=lambda s: s.encode('utf-16-be'))]
            mm.set_table('MasterTextLabel', newlab, high=True)

        # 暗金卡框：只给「官方有暗金框版本」的卡把 FrameId 改成 101，其它卡保持默认银色框
        # 电脑版国际服已通过 hotfix_intl 在 GameAssembly.dll 补齐战场卡框修复；手机版国际服代码在安装包内改不了，先不生效
        can_gold = self._can_gold()
        n_gold = darkframe.apply_to_master(mm, self.frame_gold_cards) if self.frame_gold and can_gold else 0
        if self.frame_gold and not can_gold:
            self.log('暗金卡框：手机版国际服暂不支持（改不了安装包里的游戏代码），这次没有生效')
        # 兑换券专属入场特效：和暗金框一样补「没装风格」的哨兵行，只填 StyleEffectId，不改游戏代码（全平台）
        n_fx = darkframe.apply_setfx(mm, self.card_setfx, self._setfx_ok(rows_idx)) if self.card_setfx else 0
        if n_fx:
            self.log(f'兑换券专属入场特效：{len(self.setfx_effective())} 张卡')
        # 乐园小人：把装扮部件的模型名换成另一个已有模型（骨架/动作共用 p1，换名即可）
        n_av = 0
        if self.avatar:
            tabs = {s[0]: s[2] for s in self.AVATAR_SLOTS}
            n_av += self._rewrite_costumes(mm)
            n_av += self._rewrite_emotes(mm)
            for slot, src, dst in self.avatar:
                if str(slot) == 'costume':
                    continue                      # 变身套装按整行换，见 _rewrite_costumes
                tname = tabs.get(str(slot))
                if not tname or tname not in mm.header or not src or src == dst:
                    continue
                hit = 0
                out = []
                for r in mm.table(tname):
                    if len(r) > 1 and isinstance(r[1], str) and r[1] == str(src):
                        nr = list(r)
                        nr[1] = str(dst)
                        out.append(nr)
                        hit += 1
                    else:
                        out.append(r)
                if hit:
                    mm.set_table(tname, out)
                    n_av += hit
        self._avatar_rows = n_av
        self._gold_rows = n_gold
        self._setfx_rows = n_fx

        # LeaderSkinMaster：[0]=ID [6]=SkinType [9]=BaseSkinId（进化特效/音效/战斗边框/进化点框按它加载）
        lsm = mm.table('LeaderSkinMaster')
        by = {str(r[0]): r for r in lsm}
        n_evo = 0
        donor_set = {(str(a), str(b)) for a, b, _ in donors}
        frame_slots = frame_slots or {}
        yield_map = getattr(self, '_classic_yield', None) or {}
        user_framed = {str(a) for a, b, parts in swaps
                       if (str(a), str(b)) not in donor_set and not str(b).startswith(thirdmod.MOD_PREFIX)
                       and any(wants(parts, k) for k in FRAME_PARTS + ('evolve',))}
        for a, b, parts in swaps:
            if str(b).startswith(thirdmod.MOD_PREFIX):
                continue
            ra = by.get(a)
            if (a, b) in donor_set:
                # 一代主战者借普通皮肤的模型当底子：进化用通用效果（不能用 Type=1 的豪华演出），
                # 仅当挂了一代重绘边框时设为 FRAME_TYPE_ONLY=2 并指向边框槽位。
                fid = frame_slots.get(str(a))
                if fid and fid != '100000' and str(a) not in user_framed and 'battle_ui' not in yield_map.get(str(a), ()):
                    want = (FRAME_TYPE_ONLY, int(fid) if str(fid) != str(a) else 0) if ra and len(ra) >= 10 else None
                else:
                    want = (0, 0) if ra and len(ra) >= 10 else None
            else:
                want = frame_target(ra, by.get(b), parts)
            if want and (ra[6], ra[9]) != want:
                ra[6], ra[9] = want
                n_evo += 1
        # 普通二代皮肤挂上一代主战者时：通过 Type=2 指向分到的边框槽位，互不冲突
        for a, _ in classic_done:
            sa = str(a)
            if sa in user_framed or 'battle_ui' in yield_map.get(sa, ()):
                continue
            ra = by.get(sa)
            fid = frame_slots.get(sa)
            if ra and len(ra) >= 10 and fid and fid != '100000' and not is_special(ra):
                want = (FRAME_TYPE_ONLY, int(fid))
                if (ra[6], ra[9]) != want:
                    ra[6], ra[9] = want
                    n_evo += 1
        if n_evo:
            mm.set_table('LeaderSkinMaster', lsm, high=True)
        # 开场 VS 立绘按皮肤自己的编号加载的名单（2026-12-13，hotfix._vsown_bodies）：底子编号不是自己、自己又有 vs_ 的皮肤。
        # 开场过场按底子编号加载 vs_，暂停菜单等按自己的编号，工具改了底子编号的目标开场就显示别的皮肤的原版立绘。
        # 游戏原版里底子编号不是自己的（1316、1334）都没有自己的 vs_，不进名单，行为不变
        arows = self._rows()
        self._vsown_ids = sorted(int(r[0]) for r in lsm if len(r) > 9 and r[9] and int(r[9]) != int(r[0])
                                 and f'Prefabs/LeaderSkin/vs_{r[0]}' in arows)

        # 各界面里立绘的摆放参数（位置/旋转/缩放）按皮肤单独配置：让原皮肤跟来源保持一致
        n_tf = 0
        for table, (mode, part) in TRANSFORM_TABLES.items():
            if table not in mm.header:
                continue
            rows = mm.table(table)
            by = {str(r[0]): r for r in rows}
            changed = False
            for a, b, parts in swaps:
                if parts == SLEEVE_PARTS or str(b).startswith(thirdmod.MOD_PREFIX) or not wants(parts, part):
                    continue                  # 摆放参数跟着对应的立绘走：不换那张图就保持原样
                sb = home_src(b, parts) if part == 'home' else b
                rb = by.get(sb)
                if rb is not None:
                    new = list(rb)
                    new[0] = int(a)
                    if by.get(a) != new:
                        by[a] = new
                        changed = True
                elif a in by and mode == 'mirror':
                    del by[a]                 # 来源用默认摆放 → 原皮肤也用默认
                    changed = True
            if changed:
                mm.set_table(table, sorted(by.values(), key=lambda r: r[0]), high=True)
                n_tf += 1
        # 优先级：动态异画 > 卡牌风格 > 卡面互换（后两步把卡指向别的资源行，互换改的是这张卡自己的资源行）
        n_face = self._rewrite_card_faces(mm)
        n_style = self._rewrite_card_styles(mm)     # 先换风格，同一张卡也选了动态异画时以异画为准
        n_card = self._rewrite_cards(mm)
        if n_gold or n_fx:
            n_style += darkframe.sync_sentinels(mm)   # 暗金框/入场特效补的哨兵行跟上风格替换后的卡面资源
        n_hv = self._rewrite_home_voice(mm, swaps)
        n_sw, self._stage_swap_skipped = stagemod.apply_swaps(mm, self.stage_swaps, self.scenes_downloaded(rows_idx))
        n_hv += n_sw
        self._stage_swap_rows = n_sw
        # 2026-12-05：只换了乐园小人（没有别的替换）时 n_av 没算进来，主数据不会写回，乐园小人替换不生效
        if not n and not n_evo and not n_tf and not n_card and not n_style and not n_face and not n_hv and not n_gold \
                and not n_av and not n_fx:
            return mdata, 0, 0
        return mm.build(), n, n_evo + n_tf + n_card + n_style + n_face + n_hv + n_gold + n_av + n_fx

    # ------------------------------------------------------------ 主页插画语音
    # 游戏按“装备的插画 ID”加载语音包 dx_home_{ID}，台词名则来自插画 Spine 里的事件。
    # 职业默认、活动等插画本身没有语音包，资源索引又不能新增文件，所以换成带语音的插画时：
    # 插画里的台词名保持来源的，主数据 StarterCardIdMapper 加一行“原插画 → 来源插画”，
    # 配合 hotfix.py 的补丁让游戏按映射后的 ID 加载语音包，就会直接用来源插画自己的语音包和台词文本。
    def _home_banks(self, rows):
        c = getattr(self, '_home_banks_cache', None)
        if c and c[0] is rows:
            return c[1]
        ids = {m.group(1) for m in map(HOME_BANK.match, rows) if m}
        self._home_banks_cache = (rows, ids)
        return ids

    def home_has_voice(self, hid, rows=None):
        return str(hid) in self._home_banks(rows or self._rows())

    def home_voice_borrow(self, a, b, rows=None):
        """主页插画 a 显示成 b 时，要不要借用 b 的语音包：a 自己没有语音包、b 有。"""
        rows = rows or self._rows()
        banks = self._home_banks(rows)
        a, b = str(a), str(b)
        return (a.isdigit() and b.isdigit() and HOME_PREFAB + a in rows and HOME_PREFAB + b in rows
                and a not in banks and b in banks)

    def home_voice_map(self, swaps, rows=None):
        """方案里要借用来源语音包的主页插画：{原插画 ID: 来源插画 ID}。"""
        rows = rows or self._rows()
        out = {}
        for a, b, parts in self._mod_effective(swap_list(swaps), rows):
            if parts == SLEEVE_PARTS or str(b).startswith(thirdmod.MOD_PREFIX) or not wants(parts, 'home'):
                continue
            hb = b if parts == ('home',) else (self._home_source(rows, b) or b)
            if self.home_voice_borrow(a, hb, rows):
                out[a] = hb
        return out

    def _rewrite_home_voice(self, mm, swaps):
        hv = self.home_voice_map(swaps)
        if not hv:
            return 0
        mpt = mm.table('StarterCardIdMapper')
        by = {r[0]: r for r in mpt}
        n = 0
        for a, b in hv.items():
            a, b = int(a), int(b)
            if a in by and by[a][1] == b:
                continue
            row = list(next(iter(by.values()))) if by else [0, 0]
            row[0], row[1] = a, b
            by[a] = row
            n += 1
        if n:
            mm.set_table('StarterCardIdMapper', sorted(by.values(), key=lambda r: r[0]), high=True)
        return n

    def _card_art_ok(self, rows, deps, res):
        """检查高级异画资源（含材质依赖的高清背景贴图及进化后资源）是否已在本地下载完整。"""
        res = str(res)
        evo = str(int(res) + 1) if res.isdigit() else ''
        roots = [f'Card/Materials/{res}_2_M', f'Prefabs/Foil/{res}']
        if evo:
            roots += [f'Card/Materials/{evo}_2_M', f'Prefabs/Foil/{evo}']
        need = {n for n in roots if n in rows}
        for n in list(need):
            need |= {d for d in deps.get(n, ()) if d in rows}
        return all(self._file_ok(rows[n]) for n in need)

    def _setfx_ok(self, rows=None):
        """特效编号 → cmn_card_set_{编号}_2 在资源索引里且已下载（没下载的不补，免得出牌时去找不存在的资源）。"""
        rows = rows or self._rows()

        def ok(fx):
            r = rows.get(f'Battle/Effect/Prefab/cmn_card_set_{fx}_2')
            return bool(r) and self._file_ok(r)
        return ok

    def setfx_effective(self):
        """实际会生效的兑换券入场特效名单（选了、且这张卡有特效）。没载入主数据时原样返回。"""
        want = sorted({int(c) for c in self.card_setfx or []})
        if not want:
            return []
        try:
            rows = self._rows()
            mm = self._master(rows)
            have = darkframe.setfx_cards(mm, self._setfx_ok(rows)) if mm else None
        except Exception:
            have = None
        return [c for c in want if have is None or c in have]

    def setfx_list(self):
        """兑换券专属入场特效可选的卡：[{id, name, fx, tex, downloaded}]，按卡号排。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        cm = {r[0]: r for r in mm.table('CardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        ok = self._setfx_ok(rows)
        out = []
        for cid, fx in sorted(darkframe.setfx_cards(mm, lambda f: f'Battle/Effect/Prefab/cmn_card_set_{f}_2' in rows).items()):
            c = cm.get(cid)
            res = crm.get(c[2]) if c else None
            out.append({'id': cid, 'name': lab.get(f'CN_{cid}') or str(cid), 'fx': fx,
                        'tex': (res[2] if res and res[2] else (c[2] if c else None)),
                        'downloaded': ok(fx)})
        return out

    def card_art_list(self):
        """可以换成动态异画的卡：[{id: 普通卡 ID, hp: 高级异画卡 ID, name, downloaded, tex}]。
        tex：普通卡的卡面贴图编号（走 /img/cardtex/<tex>，和卡面互换页同一个缩略图接口），没有就是 0。
        2026-12-11：异画页原来用卡组列表的横条图（log_<id>0），太窄认不出是哪张卡，改成网格显示普通卡的卡面插画——
        用普通版而不用异画版，是因为玩家认得的是自己手里那张普通卡，而且普通卡贴图一般都已下载，异画的不一定。"""
        rows = self._rows()
        deps = self._deps()
        mm = self._master(rows)
        if not mm:
            return []
        cm = {r[0]: r for r in mm.table('CardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        lab, _ = self._labels(rows)
        out = []
        for r in mm.table('HighPremiumCard'):
            hp = cm.get(r[0])
            if not hp or hp[5] != 2 or hp[8] != hp[0]:
                continue                                 # 只列真正的异画卡（不列本工具复制出来的普通卡行）
            base = hp[6]
            res = str(hp[2])
            ok = self._card_art_ok(rows, deps, res)
            bres = crm.get((cm.get(base) or [0, 0, None])[2])
            tex = bres[1] if bres and (self.TEX_PREFIX + str(bres[1])) in rows else 0
            shop = res[:-1] if f'UI/Shop/utx_btn_shop_card_list_{res[:-1]}' in rows else ''
            out.append({'id': base, 'hp': hp[0], 'name': lab.get(f'CN_{base}') or r[1], 'downloaded': ok, 'tex': tex,
                        'shop': shop})
        return out

    def home_list(self):
        """所有主页插画：[{id, name, downloaded}]。ID 有三类：和主战者皮肤同号的、卡牌风格同号的、活动/幻境的。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        _, home_by_id = self._asset_index(rows)
        out = []
        for r in mm.table('HomeIllustrationMaster'):
            hid = str(r[0])
            need = home_by_id.get(hid, ())
            out.append({'id': hid, 'name': lab.get(f'HomeIllustrationName_{hid}') or hid,
                        'voice': self.home_has_voice(hid, rows),
                        'downloaded': bool(need) and all(self._file_ok(rows[n]) for n in need)})
        return out

    # ---------- 卡背中文名 ----------
    # 二代主数据 Sleeve 表的名字（SN_ 后面）大多是日文（卡牌风格卡背直接用日文卡名），文本表里也查不到 SN_ 键。
    # 2026-12-04 用户：「有些卡背用的是日文名，看看能不能用中文」。只翻含假名的名字（本来就是中文的不动），按这个顺序找：
    #   1. 文本表 ENT_<卡背编号>（编号会和别的东西撞号，格式对不上的不要）；
    #   2. 卡背编号 ÷10 = 卡牌编号 → CN_<基础卡>_2（联动/异画的别名）、CN_<基础卡>（同样要格式对得上：
    #      直接用 ÷10 会配错，比如「ハルウララ」配成了「叮当天使·莉亚」，所以不能无条件用）；
    #   3. 去掉后缀（進化後、カードスタイル、プレミアム、対峙イラスト……）后按日文本名找：同名卡背 / 纹章、异画卡表 /
    #      主战者的中文名；
    #   4. 拆开「称号・名字」：名字查中文，称号在文本表里找「xx·名字」里字面最像的；其余片段按词表翻。
    #   都翻不出来（还剩假名）就保留日文。
    SLEEVE_SUFFIX = [('（カードスタイル）', '（卡牌风格）'), ('(カードスタイル)', '（卡牌风格）'),
                     ('(カードスタイル）', '（卡牌风格）'), ('_カードスタイル', '（卡牌风格）'), ('_進化後', '（进化后）'),
                     ('（進化後）', '（进化后）'), ('（進化前）', ''), ('_イラスト違い', '（异画）'),
                     ('_対峙イラスト', '（对战立绘）'), ('_対峙', '（对战立绘）'), ('_プレミアム', '（豪华）'),
                     (' プレミアム', '（豪华）'), ('_wiz1', '（一代角色）'), ('_ログインボーナス用', '（登录奖励）'),
                     ('ログインボーナス用', '（登录奖励）'), ('_', '')]
    SLEEVE_WORDS = [('スタンダード', '标准'), ('エルフ', '精灵'), ('ロイヤル', '皇家护卫'), ('ウィッチ', '巫师'),
                    ('ドラゴン', '龙族'), ('ナイトメア', '梦魇'), ('ビショップ', '主教'), ('ネメシス', '复仇者'),
                    ('ストーリー報酬スリーブ', '剧情奖励卡背'), ('の誕生日', '生日'), ('夏スリーブ', '夏日卡背'),
                    ('葬送のフリーレン', '葬送的芙莉莲'), ('アニメ', '动画'), ('1期', '第1季'), ('2期', '第2季'),
                    ('ティザー', '预告'), ('六竜イラスト（仮）', '六龙插画'), ('宿命の決戦', '宿命决战'),
                    ('視座の交錯', '视角交错'), ('イラスト', '插画'), ('リンクスメイト', 'LinksMate'),
                    ('レバンガ北海道', 'LEVANGA HOKKAIDO'), ('開幕戦チケット特典', '开幕战门票特典'), ('Kティザー', 'K预告'),
                    ('スウィートタイム', '甜品时刻'), ('甘い誘惑', '甜美诱惑'),
                    ('ゴジラコラボ', '哥斯拉联动'), ('カードスタイルイラスト', '卡牌风格插画'), ('バトルダンジョン', '战斗地城'),
                    ('キングギドラ', '王者基多拉'), ('ゴジラ', '哥斯拉'), ('ル・オー', '龙敖'), ('カードスタイル', '卡牌风格'), ('グランプリ', '大奖赛'),
                    ('_', ' ')]
    # 日文新字体 → 简体，只用来比较「称号」字面像不像
    SLEEVE_KANJI = dict(zip('緑剣術竜義槍戦贖終師継顕絶歌導弾騎団撃闘魔従霊祈誰為拳乃霧', '绿剑术龙义枪战赎终师继显绝歌导弹骑团击斗魔从灵祈谁为拳乃雾'))

    def _sleeve_cn_names(self, rows, mm, sleeves):
        """{卡背编号: 中文名}，找不到的不在里面。sleeves：Sleeve 表的行。"""
        import re as _re
        kana = _re.compile('[぀-ヿ]')
        lab, _ = self._labels(rows)
        try:
            cm = {r[0]: r for r in mm.table('CardMaster')}
        except Exception:
            cm = {}

        def shape_ok(jp, cn):
            """日文和候选中文的格式对得上：不是纯英文；「称号・名字」对「称号·名字」，没有「・」的对没有「·」的。"""
            if not cn or not isinstance(cn, str) or '\n' in cn or _re.fullmatch('[\x00-\x7f]+', cn):
                return False
            jp = jp.replace('＝', '・')                  # マリア＝マリス → 玛莉亚·玛丽丝
            return ('・' in jp) == ('·' in cn)

        def card_cn(c, jp):
            r = cm.get(c)
            if not r:
                return None
            for k in (f'CN_{r[1]}_2', f'CN_{r[1]}'):
                v = lab.get(k)
                if shape_ok(jp, v):
                    return str(v)
            return None

        def ent(key, jp):
            v = lab.get(f'ENT_{key}')
            return str(v) if shape_ok(jp, v) else None

        def strip(nm):
            base, tail = nm.strip(), ''
            changed = True
            while changed:
                changed = False
                for jp, zh in self.SLEEVE_SUFFIX:
                    if base.endswith(jp) and len(base) > len(jp):
                        base, tail = base[:-len(jp)].strip(), zh + tail
                        changed = True
            return base, tail

        jp2cn = {}
        for t, ki, ni, div in (('EmblemMaster', 0, 2, 10), ('HighPremiumCard', 0, 1, 1)):
            try:
                for r in mm.table(t):
                    nm = r[ni]
                    if isinstance(nm, str) and kana.search(nm) and nm not in jp2cn:
                        cn = ent(r[ki], nm) or card_cn(int(r[ki]) // div, nm)
                        if cn:
                            jp2cn[nm] = cn
            except Exception:
                pass
        try:
            for s in self.catalogue():
                if s.get('nameJp') and s.get('name') and kana.search(s['nameJp']):
                    jp2cn.setdefault(s['nameJp'], s['name'])
        except Exception:
            pass
        for jp, cn in list(jp2cn.items()):           # 「称号・名字」→ 也记下名字本身
            j, c = jp.replace('＝', '・'), cn
            if '・' in j and '·' in c:
                jp2cn.setdefault(j.rsplit('・', 1)[1], c.rsplit('·', 1)[1])
        tails = {}                                  # 名字 → 文本表里所有「称号·名字」
        for v in lab.values():
            if isinstance(v, str) and '·' in v and '\n' not in v and len(v) < 30 and '：' not in v:
                tails.setdefault(v.rsplit('·', 1)[1], set()).add(v)

        def likeness(a, b):
            a = ''.join(self.SLEEVE_KANJI.get(ch, ch) for ch in a)
            return len(set(a) & set(b)) - (0 if a[:1] == b[:1] else 0.5)

        def piece(t):
            """一个片段：整段查表 →「称号・名字」→ 片段里的已知名字和词表。"""
            if t in jp2cn:
                return jp2cn[t]
            words = dict(self.SLEEVE_WORDS)
            if t in words:
                return words[t]
            if '・' in t:
                title, name = t.rsplit('・', 1)
                cn_name = jp2cn.get(name)
                if cn_name:
                    t0 = self.SLEEVE_KANJI.get(title[:1], title[:1])     # 同分时选含日文称号第一个字的（究明 → 深究，不是探明）
                    best = max(sorted(tails.get(cn_name, ())),
                               key=lambda v: (likeness(title, v.rsplit('·', 1)[0]), t0 in v, -len(v)), default=None)
                    if best and likeness(title, best.rsplit('·', 1)[0]) >= 1:
                        return best
            for a, b in self.SLEEVE_WORDS:
                t = t.replace(a, b)
            for jp, zh in sorted(jp2cn.items(), key=lambda x: -len(x[0])):
                if len(jp) >= 2 and jp in t:
                    t = t.replace(jp, zh)
            return t

        out, pending = {}, []
        for r in sleeves:
            sid = str(r[0])
            nm = str(r[1] or '')
            nm = nm[3:] if nm.startswith('SN_') else nm
            if not kana.search(nm):
                continue                                # 本来就是中文 / 英文名，不动
            base, tail = strip(nm)
            cn = ent(sid, base) or (card_cn(int(sid) // 10, base) if sid.isdigit() else None)
            if cn:
                out[sid] = cn + tail
                jp2cn.setdefault(base, cn)
            else:
                pending.append((sid, base, tail))
        for sid, base, tail in pending:
            parts = _re.split('(＆|&| |_)', base)
            cn = ''.join(piece(p) if p not in ('＆', '&', ' ', '_') else {'＆': '&', '_': ' '}.get(p, p) for p in parts)
            cn = cn.replace('・', '·').replace('＝', '·')
            if not kana.search(cn):
                out[sid] = cn.strip() + tail
        return out

    def sleeve_list(self):
        """所有二代卡背：[{id, name, anim（动态卡背）, cat（分类名）, downloaded}]。
        主数据 Sleeve 表：[0]ID [1]名字（SN_ 开头，后面就是显示的名字）[2]资源名 sleeve_<ID> [3]分类 [4]动态卡背。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        table = mm.table('Sleeve')
        try:
            cn = self._sleeve_cn_names(rows, mm, table)
        except Exception:
            cn = {}
        out = []
        for r in table:
            sid = str(r[0])
            n = f'Sleeve/Materials/sleeve_{sid}_M'
            if n not in rows:
                continue
            jp = str(r[1] or '')
            jp = jp[3:] if jp.startswith('SN_') else jp
            name = cn.get(sid) or lab.get(str(r[1] or '')) or jp or sid
            out.append({'id': sid, 'name': str(name), 'nameJp': jp if jp != name else '',
                        'anim': bool(r[4]) if len(r) > 4 else False,
                        'cat': str(lab.get(f'FilterCategoryText_{r[3]}', '')) if len(r) > 3 else '',
                        'downloaded': self._file_ok(rows[n])})
        if self.sleeve1:
            out += self.sleeve1.listing()
        out += self.sleeve_mods()
        return out

    def sleeve_mods(self):
        """导入的卡背 Mod（只能当来源）：[{id: mod:m_xxx, name, cat, anim, downloaded, mod, thumbUrl}]。"""
        out = []
        for m in thirdmod.list_mods(self.mods_dir):
            got = thirdmod.sleeve_asset(m)
            if not got:
                continue
            out.append({'id': thirdmod.MOD_PREFIX + m['id'], 'name': m.get('name') or m['id'],
                        'cat': '卡背 Mod' + (f' · {m["author"]}' if m.get('author') else ''),
                        'anim': bool((m.get('sleeve') or {}).get('anim')), 'downloaded': True, 'mod': True,
                        'thumbUrl': f'/img/mod/{m["id"]}' if m.get('thumb') else ''})
        return out

    def _sleeve_fx_plan(self, fx, rows):
        """一代豪华卡背用到的特效贴图怎么放进二代包：二代有同名闪卡贴图（Card/Common/Foil/Textures/）就并进那个包直接用，
        没有就借一个小的闪卡贴图包当载体、把一代贴图画进去。返回 ({一代贴图名: (二代贴图名, 是否载体)}, [要并进来的包])。"""
        pre = 'Card/Common/Foil/Textures/'
        need = sleeve1.fx_textures(fx)
        spare = sorted((n for n in rows if n.startswith(pre) and n[len(pre):] not in need and self._file_ok(rows[n])),
                       key=lambda n: rows[n]['l'])
        spec, merge = {}, []
        for name in need:
            n = pre + name
            if n in rows and self._file_ok(rows[n]):
                spec[name] = (name, False)
            elif spare:
                n = spare.pop(0)
                spec[name] = (n[len(pre):], True)
            else:
                continue
            merge.append(n)
        return spec, merge

    def _sleeve_template(self, a, rows, anim=False):
        """一代卡背画到目标 a 上时用哪个卡背的材质包当底子：a 是静态卡背、主贴图在包里就用它自己；
        否则（动态卡背有遮罩/光效；240000001 的主贴图在外部包）借一个已下载的普通静态卡背。
        anim：一代豪华卡背（有动态效果）要动态卡背当底子：a 是动态的就用它自己，否则借一个。"""
        want_anim = anim
        anim_of = getattr(self, '_sleeve_anim', None)
        if anim_of is None:
            anim_of = {}
            try:
                mm = MasterMemory(self._read_orig(rows[MASTER_NAME]))
                anim_of = {str(r[0]): bool(r[4]) if len(r) > 4 else False for r in mm.table('Sleeve')}
            except Exception:
                pass
            self._sleeve_anim = anim_of
        ext = lambda i: f'Assets/_Wizard2Resources/Sleeve/Textures/sleeve_{i}' in rows  # noqa: E731
        want = bool(want_anim)
        if bool(anim_of.get(str(a))) == want and not ext(a):
            return str(a)
        for i in sorted(anim_of, key=lambda x: int(x) if x.isdigit() else 0):
            n = f'Sleeve/Materials/sleeve_{i}_M'
            if bool(anim_of[i]) == want and not ext(i) and n in rows and self._file_ok(rows[n]):
                return i
        return str(a)

    def quiet_effective(self):
        """实际生效的“关掉入场立绘”的卡（必须同时选了卡面异画）。"""
        art = {int(x) for x in self.card_art}
        return sorted(int(c) for c in self.card_quiet if int(c) in art)

    def avatar_models(self):
        """乐园小人：每个部位槽位可选的模型名（来自 master 表，只读原始数据）。"""
        out = []
        mm = self._master()
        for slot, label, table in self.AVATAR_SLOTS:
            if table not in mm.header:
                continue
            models = []
            for r in mm.table(table):
                if len(r) > 1 and isinstance(r[1], str) and r[1] not in models:
                    models.append(r[1])
            out.append({'slot': slot, 'label': label, 'table': table, 'models': models})
        return out

    def name_list(self):
        """可以改名的卡：[{id: 基础卡 ID, name: 现在的卡名}]。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        lab, _ = self._labels(rows)
        out = []
        for r in mm.table('BaseCardMaster'):
            cid = r[0]
            key = f'CN_{cid}'
            if key in lab:
                out.append({'id': int(cid), 'name': str(lab[key])})
        out.sort(key=lambda x: x['id'])
        return out

    def card_style_list(self):
        """有卡牌风格的卡：[{id: 普通卡 ID, name, also: [一起换的同组卡名], origTex: 原卡面贴图, cls, pack, packName,
        styles: [{sid, sids, name, tex, darkGold, downloaded}]}]。cls / pack 见 _card_cls_pack。
        CardStyleResource 列：[0]StyleId [1]CardId [2]CardResourceId [3]CardTextId [4]FrameId [5]StyleEffectId。
        - 同一张卡有两个风格插画相同、只是 FrameId 不同（101 = 暗金框）：合并成一个选项，标上 darkGold。
          卡框由服务器上“你装备的风格”决定，本工具只能换插画，所以两个选项效果一样。
        - 激奏/纹章等和原卡共用同一组风格的卡：并进原卡那一条（选风格时本来就一起换）。
        - 卡面资源不一定有自己的贴图（激奏版就借原卡的），贴图 ID 查 CardResourceMaster 第 3 列。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return []
        cm = {r[0]: r for r in mm.table('CardMaster')}
        bcm = {r[0]: r for r in mm.table('BaseCardMaster')}
        lab, _ = self._labels(rows)
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}

        def voice(orig_res, res):
            a, b = crm.get(orig_res), crm.get(res)
            return bool(a and b and b[38] and a[38] != b[38])      # [38] VoiceBankName

        def tex(res):
            r = crm.get(res)
            return r[2] if r and r[2] else res

        def ok(t):
            n = f'Assets/_Wizard2Resources/Card/Textures/{t}'
            return n in rows and self._file_ok(rows[n])

        groups = {}
        for r in mm.table('CardStyleResource'):
            if r[0] in darkframe.SENTINELS:        # 暗金卡框补的哨兵行（CardStyleId.None），不是可选的风格
                continue
            groups.setdefault(r[0], []).append(r)
        cards = {}
        for sid, rs in groups.items():
            for r in rs:
                c = cm.get(r[1])
                # 普通卡（1 开头）、衍生卡（9 开头：妖精、骑士……）、活动版（8 开头，和原卡同一组风格，下面并进去）；FoilType 0
                # （2026-12-06 用户：「在卡牌风格里面看不到衍生卡，如骑士和妖精」——原来只收 1 开头的）
                if not c or c[5] != 0 or str(c[0])[0] not in '189':
                    continue
                ent = cards.setdefault(c[0], {'id': c[0], 'name': lab.get(f'CN_{c[0]}') or str(c[0]),
                                              'origTex': tex(c[2]), 'raw': []})
                ent['raw'].append((sid, tex(r[2]), r[4] or 0, voice(c[2], r[2])))
        # 同一组风格的卡并成一条（编号最小的那张为主；8 开头的活动版排最后，不当主条目）
        merged = {}
        for cid in sorted(cards, key=lambda c: (str(c)[0] == '8', c)):
            e = cards[cid]
            key = tuple(sorted({x[0] for x in e['raw']}))
            if key in merged:
                m = merged[key]
                if e['name'] != m['name'] and e['name'] not in m['also']:
                    m['also'].append(e['name'])
                continue
            e['also'] = []
            merged[key] = e
        out = []
        gold = darkframe.gold_base_cards(mm)
        for e in sorted(merged.values(), key=lambda x: (str(x['id'])[0] == '9', x['id'])):   # 衍生卡排在普通卡后面
            by_tex = {}
            for sid, t, frame, vo in sorted(e.pop('raw')):
                st = by_tex.get(t)
                if st is None:
                    st = by_tex[t] = {'sid': sid, 'sids': [], 'name': lab.get(f'CN_{sid}') or '', 'tex': t,
                                      'darkGold': False, 'voice': False, 'downloaded': ok(t)}
                st['sids'].append(sid)
                st['voice'] = st['voice'] or vo
                if frame:
                    st['darkGold'] = True
            styles = sorted(by_tex.values(), key=lambda x: min(x['sids']))
            if not styles:
                continue
            e['gold'] = e['id'] in gold          # 官方有暗金框版本：界面上可以单独给这张卡打开暗金框
            for st in styles:
                st['sid'] = min(st['sids'])          # 存进配置的是不带暗金框的那个（插画一样）
            for i, st in enumerate(styles):
                st['name'] = st['name'] or (f'风格 {i + 1}' if len(styles) > 1 else '风格')
            e['styles'] = styles
            e.update(self._card_cls_pack(e['id'], cm, bcm, lab))
            out.append(e)
        self._xstyle_list(out, cm, lab, rows, tex, bcm)
        return out

    @staticmethod
    def _card_cls_pack(cid, cm, bcm, lab):
        """卡牌风格页按职业、卡包筛选用（2026-12-11：137 张风格卡原来只能搜名字、一张张翻，难找）。
        - 职业：BaseCardMaster[2]，和卡面互换（card_face_list）、换皮网格同一套编号：0 中立、1 精灵 … 7 超越者。
        - 卡包：CardMaster[3]（10001 传说揭幕 … 10000 基础卡牌、90000 附属卡牌即衍生卡）；复刻版（[1] 指向原卡）按原卡算，
          和 darkframe._token_ids 的取法一样。名字取主数据标签 CPN_<卡包>，取不到就只给编号，界面显示「卡包 N」。"""
        c = cm.get(cid)
        if not c:
            return {'cls': 0, 'pack': 0, 'packName': ''}
        src = cm.get(c[1], c)
        b = bcm.get(c[1])
        try:
            pack = int(src[3])
        except (TypeError, ValueError, IndexError):
            pack = 0
        try:
            cls = int(b[2]) if b else 0
        except (TypeError, ValueError, IndexError):
            cls = 0
        return {'cls': cls, 'pack': pack, 'packName': str(lab.get(f'CPN_{pack}') or '') if pack else ''}

    def xstyles_supported(self):
        """国际服联动风格（哥斯拉、王者基多拉）只在电脑版提供。2026-12-10 用户：手机上闪卡、非闪卡卡面都显示不出来
        （引用、格式、着色器开关都对得上也不行），手机版先去掉。"""
        return self._platform() != 'Android'

    def _xstyle_list(self, out, cm, lab, rows, tex, bcm=None):
        """把数据包里的国际服风格加进风格列表（2026-12-08，哥斯拉·巴哈姆特）。国服这张卡本来没有风格就新加一条。"""
        if not self.xstyles_supported():
            return
        for sid, st in xstyle.styles().items():
            cid = int(st['card'])
            c = cm.get(cid)
            if not c:
                continue
            ok = all(self._file_ok(rows[n]) for n in (xstyle.platform_name(f['name'], rows) for f in st['files'])
                     if n in rows)
            ent = next((e for e in out if e['id'] == cid), None)
            if ent is None:
                ent = {'id': cid, 'name': lab.get(f'CN_{cid}') or str(cid), 'origTex': tex(c[2]), 'also': [],
                       'styles': [], 'gold': False}
                ent.update(self._card_cls_pack(cid, cm, bcm or {}, lab))     # 新加的这条也要能按职业、卡包筛选
                out.append(ent)
            ent['styles'].append({'sid': sid, 'sids': [sid], 'name': st.get('label') or st.get('name') or '国际服风格',
                                  'tex': sid, 'darkGold': False, 'voice': True, 'downloaded': ok, 'intl': True})

    def _rewrite_card_styles(self, mm):
        """把 card_style 里的卡显示成选中的卡牌风格：CardStyleResource 里这个风格的每一行
        （普通版、闪卡版、欢迎卡、初始卡组版……）都把 CardMaster 的卡面资源改成风格的资源。卡 ID 不变。"""
        if not self.card_style:
            return 0
        n_x = self._xstyle_layout(mm) + self._xstyle_bgm(mm)
        want = {int(v) for v in self.card_style.values()}
        cmt = mm.table('CardMaster')
        by = {r[0]: r for r in cmt}
        n = 0
        srows = [r for r in mm.table('CardStyleResource') if r[0] in want]
        for r in srows:
            c = by.get(r[1])
            if c and c[2] != r[2]:
                c[2] = r[2]
                n += 1
        if n:
            mm.set_table('CardMaster', cmt, high=True)
        n += n_x
        # 保留原版语音：风格资源行里的语音列换回这张卡原本资源行的（插画、特效还是风格的）
        keep = {int(self.card_style[b]) for b in self.keepvoice_effective()}
        if keep:
            orig = {r[0]: r for r in mm.original_table('CardMaster')}
            crt = mm.table('CardResourceMaster')
            crm = {r[0]: r for r in crt}
            m = 0
            for r in srows:
                if r[0] not in keep or r[1] not in orig:
                    continue
                src, dst = crm.get(orig[r[1]][2]), crm.get(r[2])
                if not src or not dst or src is dst:
                    continue
                for i in self.VOICE_COLS:
                    if dst[i] != src[i]:
                        dst[i] = src[i]
                        m += 1
            if m:
                mm.set_table('CardResourceMaster', crt, high=True)
            n += m
        return n

    def xstyles_effective(self):
        """实际生效的国际服风格 {卡 ID: 说明}：选了国际服风格，而且这张卡没有同时选动态异画、自定义卡面
        （它们改的是同一批文件，以它们为准）。"""
        if not self.xstyles_supported():
            return {}          # 手机版不提供：以前选过的也不写，下次替换时先还原，装过的文件回到原版
        art = {int(x) for x in self.card_art}
        custom = {int(k) for k in norm_custom_cards(self._custom_all())}
        out = {}
        for cid, sid in (self.card_style or {}).items():
            st = xstyle.get(sid)
            if st and int(cid) == int(st['card']) and int(cid) not in art and int(cid) not in custom:
                out[int(cid)] = st
        return out

    def xstyles_missing(self):
        """选了联动风格但缺数据包、这次替换会保持原版的卡 ID 列表（2026-12-11，见 xstyles_missing_pack）。
        手机版本来就不提供联动风格（xstyles_effective 直接不写），不算缺包，返回空。"""
        if not self.xstyles_supported():
            return []
        return xstyles_missing_pack(self.card_style, self.card_art, self._custom_all())

    def _xstyle_layout(self, mm):
        """国际服风格的插画构图和原卡不同：这张卡的资源行（普通、闪卡……）里立绘缩放/偏移换成风格的。"""
        eff = self.xstyles_effective()
        if not eff:
            return 0
        crt = mm.table('CardResourceMaster')
        rows = self._rows()

        def have(i, v):
            # 51/52 列是卡被破坏时的通用特效/音效（王者基多拉的雷击）：国服没有这个文件就保持原卡的
            if int(i) == 51 and v:
                return f'Battle/Effect/Prefab/{v}' in rows
            if int(i) == 52 and v:
                return any(f'/f/{v}.pck' in n_ for n_ in (f'sound/Windows/f/{v}.pck', f'sound/Android/f/{v}.pck') if n_ in rows)
            return True
        n = 0
        for st in eff.values():
            dst = int(st['dstRes'])
            for r in crt:
                if r[0] == dst or r[2] == dst:
                    for i, v in st['layout'].items():
                        if r[int(i)] != v and have(i, v):
                            r[int(i)] = v
                            n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n

    def _xstyle_bgm(self, mm):
        """国际服联动风格打出这张卡时换战斗 BGM（国际服 BattleCardBgmMaster：[卡 ID, [风格 ID…], 音乐包名]）。
        国服这张表是空的，但客户端有这个功能（BattleBgmController.SetOverrideBgm）：风格列表为空时不看装备的风格，
        所以加一行 [卡, [], 借来的音乐包名]——我们的风格是本地显示，服务器记的风格是 0。音乐放在借来的位置（见 build_xstyles）。
        游戏设置里开了「替换 BGM」（直播用）时游戏本身就不换。"""
        want = {cid: st['bgm'] for cid, st in self.xstyles_effective().items() if st.get('bgm')}
        if not want or 'BattleCardBgmMaster' not in mm.header:
            return 0
        rows = self._rows()
        want = {cid: b for cid, b in want.items()
                if xstyle.platform_name(f'sound/Windows/m/{b}.pck', rows) in rows}
        if not want:
            return 0
        t = [r for r in mm.table('BattleCardBgmMaster') if r[0] not in want]
        t += [[cid, [], b] for cid, b in want.items()]
        mm.set_table('BattleCardBgmMaster', sorted(t, key=lambda r: r[0]), high=True)
        return len(want)

    @staticmethod
    def _xstyle_phone_bundle(data_style, data_a):
        """手机版：以手机里原卡的贴图包 data_a 为底，换上数据包（电脑平台）里的插画，按 data_a 每张贴图原来的格式重新编码。
        同名贴图对应；数据包只有一张贴图时就用它。返回新包或 None（对不上）。"""
        env_s = UnityPy.load(data_style)
        src = {}
        for o in env_s.objects:
            if o.type.name == 'Texture2D':
                t = o.read()
                src[t.m_Name] = t.image.convert('RGBA')
        if not src:
            return None
        env = UnityPy.load(data_a)
        f = env.file
        flags = (int(f.dataflags), int(getattr(f, '_block_info_flags', 3)))
        todo = []
        for o in env.objects:
            if o.type.name != 'Texture2D':
                continue
            t = o.read()
            img = src.get(t.m_Name) or (next(iter(src.values())) if len(src) == 1 else None)
            if img is None:
                return None
            todo.append((t, img, False))
        if not todo:
            return None
        classic._set_textures(env, todo)
        try:
            return env.file.save(packer=flags)
        except Exception:
            return env.file.save(packer='lz4')

    def _xstyle_merge_deps(self, data, f, na, rows, skipped):
        """闪卡材质依赖的闪卡通用贴图包，目标原来的依赖清单里没有的，从游戏里读出来并进来（2026-12-09 用户截图：闪卡版
        王者基多拉一片白、哥斯拉一片黑——缺的图层贴图没加载）。没有要并的、或者并失败了，原样返回。"""
        need = [d for d in (f.get('deps') or ()) if d in rows and d not in self._deps().get(na, set())]
        if not need:
            return data
        try:
            got = [self._read_orig(rows[d]) for d in need]
            if any(g is None for g in got):
                skipped.append(f'{short(na)} 要用的闪卡贴图没下载，闪卡效果可能不完整')
                got = [g for g in got if g is not None]
            return merge_cabs(data, got) if got else data
        except Exception as ex:
            skipped.append(f'{short(na)} 并入闪卡贴图失败（{ex}），闪卡效果可能不完整')
            return data

    @staticmethod
    def _xstyle_phone_effect(data_style, data_a):
        """手机版：电脑平台的特效包 → 安卓。平台标记照手机原包 data_a 的改；贴图（电脑是 DXT1/DXT5/BC7，手机显卡大多
        不支持）按 data_a 里最常用的格式重新编码（没有贴图时用 ASTC 6x6）；CAB 名字和 data_a 不一样时按顺序对上。
        材质用的着色器在共享包里（CAB-71818e85…，两个平台同名），不用动。返回新包或 None。"""
        from collections import Counter
        from UnityPy.enums import TextureFormat as _TF
        env_a = UnityPy.load(data_a)
        sf_a = next((v for v in env_a.file.files.values() if hasattr(v, '_m_target_platform')), None)
        if sf_a is None:
            return None
        fa = env_a.file
        flags = (int(fa.dataflags), int(getattr(fa, '_block_info_flags', 3)))
        fmts = Counter(int(o.read().m_TextureFormat) for o in env_a.objects if o.type.name == 'Texture2D')
        fmt = _TF(fmts.most_common(1)[0][0]) if fmts else _TF.ASTC_RGBA_6x6
        if fmt.name.startswith('ASTC_RGB_'):
            fmt = getattr(_TF, fmt.name.replace('ASTC_RGB_', 'ASTC_RGBA_'))   # 特效贴图大多带透明
        elif fmt.name in ('ETC_RGB4', 'ETC2_RGB'):
            fmt = _TF.ETC2_RGBA8
        env = UnityPy.load(data_style)
        for sf in env.file.files.values():
            if hasattr(sf, '_m_target_platform'):
                sf._m_target_platform = sf_a._m_target_platform
                sf.target_platform = sf_a.target_platform
        todo = []
        for o in env.objects:
            if o.type.name == 'Texture2D':
                t = o.read()
                todo.append((t, t.image.convert('RGBA'), False, {'m_TextureFormat': fmt}))
        if todo:
            classic._set_textures(env, todo)
        for sf in env.file.files.values():           # _set_textures 存过对象后再标一次平台（保险）
            if hasattr(sf, '_m_target_platform'):
                sf._m_target_platform = sf_a._m_target_platform
        raw = env.file.save(packer='none')
        cs, ca = bundle_cabs(data_style), bundle_cabs(data_a)
        if cs and ca and sorted(cs) != sorted(ca) and len(cs) == len(ca):
            for old, new in zip(sorted(cs), sorted(ca)):
                raw = raw.replace(old.encode(), new.encode()).replace(old.lower().encode(), new.lower().encode())
        env2 = UnityPy.load(raw)
        try:
            return env2.file.save(packer=flags)
        except Exception:
            return env2.file.save(packer='lz4')

    def _xstyle_labels(self, d):
        """国际服风格的卡名、风味文字（MasterTextLabel 里已有的键才改）。返回改了几条。"""
        n = 0
        for st in self.xstyles_effective().values():
            for key, text in (st.get('labels') or {}).items():
                if key in d and str(d[key][1]) != str(text):
                    r = list(d[key])
                    r[1] = text
                    d[key] = r
                    n += 1
        return n

    def _xstyle_files(self, rows, files, groups, stats, report):
        """国际服风格的文件：数据包里转换好的成品直接写进这张卡原本的资源位置（资源包核对 CAB 一致才写；
        语音/音效包要伪造游戏核对的校验值）。保留原版语音的卡不写语音包。"""
        eff = self.xstyles_effective()
        if not eff:
            return
        keep = set(self.keepvoice_effective())
        phone = self._platform() == 'Android'
        inc_only = getattr(self, '_inc_only', None)
        for cid, st in (eff.items() if inc_only is None or 'cards' in inc_only else ()):
            cname = st.get('label') or str(cid)
            done, skipped = 0, []
            for f in st['files']:
                na = xstyle.platform_name(f['name'], rows)
                if f['kind'] == 'pck' and '/d/' in na and cid in keep:
                    continue
                dst = rows.get(na)
                if not dst or not self._file_ok(dst):
                    skipped.append(f'{short(na)}（游戏里没有或没下载）')
                    continue
                data = xstyle.read(f['member'])
                if f['kind'] == 'bundle':
                    if phone:
                        data_a = self._read_orig(dst)
                        # 手机版（安卓）：数据包是电脑版国际服做的、电脑平台的资源包，安卓游戏加载不了（2026-12-09 用户：
                        # 手机版王者基多拉卡面消失）。贴图包改成以手机里这张卡自己的包为底，插画按手机包原来的格式重新编码；
                        # 特效包（用户：「手机版特效包也换啊」）把平台标记改成安卓、里面的贴图转成手机包用的格式
                        conv = (self._xstyle_phone_effect if na.startswith(('Battle/Effect/', 'Card/Materials/'))   # 特效包、闪卡材质：整包转格式
                                else self._xstyle_phone_bundle)
                        # ASTC 编码很慢（电脑上一张 1024 图 11 秒），结果缓存起来，重新替换时不用再编码
                        ckey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-phone', na, dst['h'], str(dst['l']),
                                                        hashlib.sha1(data).hexdigest()]).encode()).hexdigest()
                        hit = self._cache_get(ckey)
                        if hit is not None:
                            fitted = hit[0]
                        else:
                            try:
                                fitted = conv(data, data_a) if data_a else None
                            except Exception as ex:
                                print(f'[国际服风格] 手机版 {na} 转换失败：{ex!r}', flush=True)
                                fitted = None
                            if fitted is not None:
                                self._cache_put(ckey, (fitted, [], {}))
                        if fitted is None:
                            skipped.append(f'{short(na)}（转成手机格式失败）')
                            continue
                        fitted = self._xstyle_merge_deps(fitted, f, na, rows, skipped)
                        fitted = fit_size('bundle', fitted, dst['l'], grow=True)
                        if fitted is None:
                            skipped.append(f'{short(na)}（写不进去）')
                            continue
                        files[dst['h']] = (na, xor_file(fitted, dst['e']))
                        groups[dst['h']] = 'cards'
                        done += 1
                        continue
                    # 结果只取决于数据包里这一项、目标原包（哈希名即内容）、要并进来的依赖包：整项按这些缓存（2026-12-11 提速，
                    # 以前每次替换都要读原包核对结构、合并依赖、试压缩，两个联动风格约 1.3 秒）
                    need = sorted((d, rows[d]['h']) for d in (f.get('deps') or ()) if d in rows)
                    bkey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-bundle-1', na, dst['h'], str(dst['l']),
                                                    hashlib.sha1(data).hexdigest(), json.dumps(f.get('cab')),
                                                    json.dumps(need), json.dumps(sorted(self._deps().get(na, ())))
                                                    ]).encode()).hexdigest()
                    hit = self._cache_get(bkey)
                    if hit is not None and hit[0] is not None:
                        files[dst['h']] = (na, xor_file(hit[0], dst['e']))
                        groups[dst['h']] = 'cards'
                        done += 1
                        continue
                    data_a = self._read_orig(dst)
                    try:
                        cabs_a = bundle_cabs(data_a) if data_a else None
                    except Exception:
                        cabs_a = None              # 读不出原包（比如没有备份、游戏里是之前写进去的版本）就不核对
                    if f.get('cab') and cabs_a and sorted(cabs_a) != sorted(f['cab']):
                        skipped.append(f'{short(na)}（游戏里这个文件的结构和数据包不一样）')
                        continue
                    n_sk = len(skipped)
                    data = self._xstyle_merge_deps(data, f, na, rows, skipped)
                    fitted = fit_size('bundle', data, dst['l'], grow=True)
                    if fitted is not None and len(skipped) == n_sk and cabs_a is not None:
                        self._cache_put(bkey, (fitted, [], {}))
                else:
                    # 伪造校验值很慢（2026-12-09 测时：热缓存替换 183 秒里 169 秒在这里，每次都重算），结果缓存起来；
                    # 命中时再核对一次校验值（xxHash64，很快），对不上就重算
                    ckey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-pck', na, dst['h'], str(dst['l']), str(dst['e']),
                                                    str(dst['c']), hashlib.sha1(data).hexdigest()]).encode()).hexdigest()
                    hit = self._cache_get(ckey)
                    fitted = hit[0] if hit is not None else None
                    if fitted is not None and checksum(xor_file(fitted, dst['e'])) != dst['c']:
                        fitted = None
                    if fitted is None:
                        room = pck_room(dst['l'])
                        if room is not None and len(data) <= room and not pck_slow(dst['l']):
                            fitted, why = forge_pck(data + b'\x00' * (dst['l'] - len(data)), len(data), dst)
                        else:
                            L = pck_grow_len(max(len(data), dst['l']) if pck_slow(dst['l']) else len(data))
                            fitted, why = forge_pck(data + b'\x00' * (L - len(data)), len(data), dict(dst, l=L))
                        if fitted is None:
                            skipped.append(f'{short(na)}（{why}）')
                            continue
                        self._cache_put(ckey, (fitted, [], {}))
                if fitted is None:
                    skipped.append(f'{short(na)}（写不进去）')
                    continue
                files[dst['h']] = (na, xor_file(fitted, dst['e']))
                groups[dst['h']] = 'cards'
                done += 1
            if skipped:
                self._inc_note_skip('cards')
            stats['xstyle'] = stats.get('xstyle', 0) + done
            report.append(f'卡牌风格：{cname} 写入了 {done} 个文件' + (f'；跳过 {"、".join(skipped)}' if skipped else ''))
        n_fix = self._xstyle_fix_tex_refs(files, rows)
        if n_fix:
            report.append(f'卡牌风格：{n_fix} 个闪卡材质的卡面主图已对上卡图包里的贴图')

    def _xstyle_fix_tex_refs(self, files, rows):
        """联动风格的闪卡材质：卡面主图（_MainTex）要指到这张卡的卡图包里实际的贴图。
        ① 包对上了、对象编号还是国际服那张卡图的（国服包里没有这个对象）→ 卡面纯白（2026-12-09 电脑截图）；
        ② 手机版：材质是从电脑版转过来的，引用的是电脑版卡图包的 CAB，手机的卡图包 CAB 不一样 → 包都找不到，卡面全黑
           （2026-12-10 手机截图，装了①的修复还是黑：之前的模拟拿电脑包当手机原包，CAB 一样，没测出来）。
        所以不靠 CAB 认包：按材质的依赖表找卡图包（Card/Textures/…，没有就不动），主图引用对不上它时，「哪个包」和
        「第几个对象」都改到它上面。卡图包的内容用这次要写进游戏的版本，没写的读游戏里现有的。返回改了几个材质。"""
        from .texfit import _main_file, _cab_of
        import copy as _copy
        deps = self._deps()
        by_name = {na: h for h, (na, _e) in files.items()}
        cache = {}

        def tex_bundle(name):
            """(主文件名 CAB-…, [贴图对象编号])；读不出返回 None。"""
            if name not in cache:
                res = None
                try:
                    plain = (xor_file(memuse.data(files[by_name[name]][1]), rows[name]['e']) if name in by_name
                             else self._read_orig(rows[name]))
                    mf = _main_file(UnityPy.load(plain).file)
                    res = (mf.name, [pid for pid, o in mf.objects.items() if o.type.name == 'Texture2D'])
                except Exception:
                    pass
                cache[name] = res
            return cache[name]

        fixed = 0
        for h, (na, enc) in list(files.items()):
            if not na.startswith(('Card/Materials/', 'Card/MaterialsLow/')) or na not in rows:
                continue
            texs = [(d, tex_bundle(d)) for d in deps.get(na, ()) if 'Card/Textures/' in d and d in rows]
            texs = [(d, b) for d, b in texs if b and b[1]]
            if not texs:
                continue
            row = rows[na]
            enc = memuse.data(enc)
            # 按材质内容 + 用到的卡图包（要写进去的按内容、没写的按哈希名）缓存结果（2026-12-11 提速）
            tid = [(d, hashlib.sha1(memuse.data(files[by_name[d]][1])).hexdigest() if d in by_name else rows[d]['h'])
                   for d in sorted(deps.get(na, ())) if 'Card/Textures/' in d and d in rows]
            tkey = hashlib.sha1('|'.join([FIT_CACHE_VER, 'xstyle-tex-1', na, hashlib.sha1(enc).hexdigest(),
                                            json.dumps(tid)]).encode()).hexdigest()
            hit = self._cache_get(tkey)
            if hit is not None:
                if hit[0]:
                    files[h] = (na, hit[0])
                    fixed += 1
                continue
            try:
                env = UnityPy.load(xor_file(enc, row['e']))
                m = _main_file(env.file)
                changed = False
                for o in env.objects:
                    if o.type.name != 'Material':
                        continue
                    tt = o.read_typetree()
                    hit = False
                    for k, v in tt['m_SavedProperties']['m_TexEnvs']:
                        if k != '_MainTex':
                            continue
                        t = v['m_Texture']
                        fid = t.get('m_FileID') or 0
                        if not (0 < fid <= len(m.externals)) or not t.get('m_PathID'):
                            continue
                        cab = _cab_of(m.externals[fid - 1].path).lower()
                        same = [b for _d, b in texs if b[0].lower() == cab]
                        if same:
                            target = same[0]
                        elif len(texs) == 1:
                            target = texs[0][1]
                        else:
                            continue
                        tcab, ids = target
                        if tcab.lower() != cab:
                            # 指向目标卡图包的外部引用：已有就用，没有就加一条
                            path = f'archive:/{tcab}/{tcab}'
                            idx = next((i + 1 for i, e in enumerate(m.externals) if _cab_of(e.path).lower() == tcab.lower()), 0)
                            if not idx:
                                ne = _copy.copy(m.externals[fid - 1])
                                ne.path = path
                                m.externals.append(ne)
                                idx = len(m.externals)
                            t['m_FileID'] = idx
                            hit = True
                        if t['m_PathID'] not in ids and len(ids) == 1:
                            t['m_PathID'] = ids[0]
                            hit = True
                    if hit:
                        o.save_typetree(tt)
                        changed = True
                if not changed:
                    self._cache_put(tkey, (b'', [], {}))
                    continue
                f = env.file
                out = f.save(packer=(int(f.dataflags), int(getattr(f, '_block_info_flags', 3))))
                out = fit_size('bundle', out, row['l'], grow=True)
                if out is not None:
                    files[h] = (na, xor_file(out, row['e']))
                    fixed += 1
                    self._cache_put(tkey, (memuse.data(files[h][1]), [], {}))
            except Exception as ex:
                print(f'[国际服风格] 校正 {na} 的卡面引用失败：{ex!r}', flush=True)
        return fixed

    # CardResourceMaster 里的语音列：VoiceBankName, PlayVoice, AttackVoice, EvoAttackVoice, EvolveVoice,
    # EvolveVoiceLifetime, DestroyVoice, EvoDestroyVoice, TokenDestroyVoice, SkillVoice, EvoSkillVoice, ActVoice
    VOICE_COLS = (38, 39, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50)

    def keepvoice_effective(self):
        """实际生效的“风格保留原版语音”的卡：选了风格、而且没被卡面异画盖掉。"""
        art = {int(x) for x in self.card_art}
        cards = self.card_style_keepvoice if self.card_style_voice else self.card_style
        return sorted(int(c) for c in cards if int(c) in self.card_style and int(c) not in art)

    # ------------------------------------------------------------ 卡面互换
    # CardResourceMaster 里决定卡面插画的列：TextureName, HeaderTextureName（卡组/对战记录的横条图），
    # 普通/进化/超进化三种形态的插画裁切（Tilling*/Offset*）。贴图按 TextureName 加载：
    # Card/Textures/{TextureName}（进化后 +1）、材质 Card/Materials/{TextureName}_M（闪卡的 TextureName 指向闪卡材质）
    FACE_COLS = (1, 2) + tuple(range(26, 38))
    TEX_PREFIX = 'Assets/_Wizard2Resources/Card/Textures/'

    def faces_effective(self):
        """实际生效的卡面互换：同一张卡也选了卡面异画或卡牌风格时以那两个为准（这组不生效）。"""
        busy = {int(x) for x in self.card_art} | {int(k) for k in self.card_style}
        return [p for p in norm_faces(self.card_faces) if p[0] not in busy]

    def _foil_faces(self, cm):
        """卡面互换里要用来源卡动态异画的组：[(目标卡, 异画卡 ID, 语音也换)]（来源卡没有异画的忽略）。"""
        out = []
        for a, b, voice, foil, *_ in self.faces_effective():
            rb = cm.get(b)
            hp = cm.get(rb[8]) if foil and rb else None
            if hp and hp[5] == 2:
                out.append((a, hp[0], voice))
        return out

    def uses_foil_code(self):
        """需要改游戏代码（让普通卡也加载异画的人物动画）：选了卡面异画，或卡面互换里用了异画。"""
        return bool(self.card_art) or any(p[3] for p in self.faces_effective())

    @staticmethod
    def _face_variants(cm, cid):
        """一张普通卡各版本用的卡面资源：{FoilType: 资源 ID}（0 普通、1 闪卡；欢迎卡和普通版共用资源）。"""
        r = cm.get(cid)
        out = {}
        for v in ((r[6], r[7]) if r else ()):
            x = cm.get(v)
            if x and x[5] in (0, 1):
                out[x[5]] = x[2]
        return out

    def _has_evo(self, rows, tex):
        return isinstance(tex, int) and (self.TEX_PREFIX + str(tex + 1)) in rows

    def card_face_list(self):
        """可以互换卡面的卡：{cards: [{id, name, cls, tex, evo, token, voice, also, downloaded}], classes: {职业: 名字}}。
        只列普通卡、衍生卡和剧情/活动专用卡（1/9/8 开头、FoilType 0、有自己的贴图）；共用同一张贴图的卡（激奏版等）并成一条。
        2026-12-04 用户：「还有一些卡是衍生卡，比如证据、骑士、妖精，把这些卡也加入可选项」——9 开头的衍生卡原来就有
        （默认被「含衍生卡」筛掉），8 开头的剧情/活动卡（烈绝的试炼、理外之“黑”、各种特殊纹章，86 张）原来漏了。"""
        rows = self._rows()
        mm = self._master(rows)
        if not mm:
            return {'cards': [], 'classes': {}}
        cm = {r[0]: r for r in mm.table('CardMaster')}
        bcm = {r[0]: r for r in mm.table('BaseCardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        lab, _ = self._labels(rows)
        classes = {str(i): lab.get(f'ClassName_{i:04d}') or f'职业 {i}' for i in sorted({b[2] for b in bcm.values()})}
        if classes.get('5', '').startswith('职业'):
            classes['5'] = '夜魔'
        seen, out = {}, []
        for cid in sorted(cm, key=lambda c: (str(c)[0] == '8', c)):   # 8 开头的排最后：和 1/9 开头的共用贴图时主条目不变
            r = cm[cid]
            if r[5] != 0 or str(cid)[0] not in '189' or r[6] != cid:
                continue
            res = crm.get(r[2])
            tex = res[1] if res else None
            name = lab.get(f'CN_{cid}') or str(cid)
            if tex is None or (self.TEX_PREFIX + str(tex)) not in rows:
                continue
            if tex in seen:
                if name not in seen[tex]['also'] and name != seen[tex]['name']:
                    seen[tex]['also'].append(name)
                continue
            b = bcm.get(r[1])
            hp = cm.get(r[8])
            e = {'id': cid, 'name': name, 'cls': b[2] if b else 0, 'tex': tex, 'evo': self._has_evo(rows, tex),
                 'hp': hp[0] if hp and hp[5] == 2 else 0,
                 'token': str(cid)[0] in '89', 'voice': bool(res[38]), 'also': [],
                 'downloaded': self._file_ok(rows[self.TEX_PREFIX + str(tex)])}
            seen[tex] = e
            out.append(e)
        return {'cards': out, 'classes': classes}

    def _rewrite_card_faces(self, mm):
        """card_faces 里的每组 [A, B, 语音]：A 的普通版/闪卡版显示 B 对应版本的卡面插画（贴图、横条图、裁切），
        语音为真时连 B 的语音一起换。改的是 A 自己的资源行（和共用 A 这张贴图的激奏版等资源行），
        卡 ID、CardMaster 都不变，B 本身不受影响；数值都从原版读，A↔B 互换也不会串。
        A 是随从（有进化后卡面）而 B 没有进化卡面时跳过（进化后会找不到贴图）。"""
        self.faces_skipped = []
        pairs = self.faces_effective()
        if not pairs:
            return 0
        rows = self._rows()
        cm = {r[0]: r for r in mm.original_table('CardMaster')}
        ocrm = {r[0]: r for r in mm.original_table('CardResourceMaster')}
        lab = {r[0]: r[1] for r in mm.original_table('MasterTextLabel')}
        by_tex = {}
        for rid, r in ocrm.items():
            by_tex.setdefault(r[1], []).append(rid)
        crt = mm.table('CardResourceMaster')
        crm = {r[0]: r for r in crt}
        n = 0
        for a, b, voice, foil, *_ in pairs:
            if foil and cm.get(cm.get(b, [0] * 9)[8], [0] * 6)[5] == 2:
                continue                          # 用来源卡的动态异画：在 _rewrite_cards 里处理
            va, vb = self._face_variants(cm, a), self._face_variants(cm, b)
            if 0 not in va or 0 not in vb or va[0] not in ocrm or vb[0] not in ocrm:
                continue
            if self._has_evo(rows, ocrm[va[0]][1]) and not self._has_evo(rows, ocrm[vb[0]][1]):
                self.faces_skipped.append((lab.get(f'CN_{a}') or a, lab.get(f'CN_{b}') or b))
                continue
            own = set(va.values())
            for ft, ra in va.items():
                src = ocrm.get(vb.get(ft, vb[0]))
                if not src or ra not in ocrm:
                    continue
                for rid in by_tex.get(ocrm[ra][1], [ra]):
                    dst = crm.get(rid)
                    if dst is None:
                        continue
                    cols = self.FACE_COLS + (self.VOICE_COLS if voice and rid in own else ())
                    for i in cols:
                        if dst[i] != src[i]:
                            dst[i] = src[i]
                            n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n

    def _fit_custom_card_bundle(self, data_a, img, fit, limit, centering, na, notes):
        """将用户图片重绘进目标卡面纹理包，若超长则自动按比例降分辨率或降色阶使其精确放进原文件大小。"""
        full = repaint_bundle_image(data_a, img, fit=fit, bits=0, scale=1.0, centering=centering)
        fitted = fit_size('bundle', full, limit, self.allow_grow)
        if fitted is not None:
            return fitted
        packed = len(full)
        s = min(0.95, (limit / max(1, packed)) ** 0.5 * 0.96)
        while s >= 0.4:
            out = repaint_bundle_image(data_a, img, fit=fit, bits=0, scale=s, centering=centering)
            fitted = fit_size('bundle', out, limit)
            if fitted is not None:
                notes.append(f'{short(na)}：分辨率降到 {round(s * 100)}% 以放进原文件')
                return fitted
            s *= 0.9
        for bits in (6, 5, 4, 3):
            out = repaint_bundle_image(data_a, img, fit=fit, bits=bits, scale=0.75, centering=centering)
            fitted = fit_size('bundle', out, limit)
            if fitted is not None:
                notes.append(f'{short(na)}：分辨率降到 75% 且颜色精度降到 {bits} 位以放进原文件')
                return fitted
        return None

    def _custom_card_files(self, rows, files, groups, stats, report, progress=None, total=1):
        """生成自定义卡面所需的纹理包写回字典（高清主图、低配图、卡表横条图；随从兼容进化后）。"""
        cc = norm_custom_cards(self.custom_cards)
        if not cc:
            return
        mrow = rows.get(MASTER_NAME)
        mdata = self._read_orig(mrow) if mrow else None
        if not mdata:
            return
        mm = MasterMemory(mdata)
        cm = {r[0]: r for r in mm.table('CardMaster')}
        crm = {r[0]: r for r in mm.table('CardResourceMaster')}
        lab = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
        from PIL import Image
        tasks = []
        for cid_s, item in cc.items():
            cid = item['cid']
            r = cm.get(cid)
            res = crm.get(r[2]) if r else None
            tex = res[1] if res else None
            if tex is None:
                report.append(f'自定义卡面：找不到卡 {cid_s} 的贴图编号，跳过')
                stats['skipped'] = stats.get('skipped', 0) + 1
                self._inc_note_skip(f'customcard:{cid_s}')
                continue
            cname = lab.get(f'CN_{cid}') or cid_s
            n_file = os.path.join(self.custom_cards_dir, item['normal']['file'])
            if not os.path.isfile(n_file):
                report.append(f'自定义卡面 {cname}：主图片文件丢失（{item["normal"]["file"]}），跳过')
                stats['skipped'] = stats.get('skipped', 0) + 1
                self._inc_note_skip(f'customcard:{cid_s}')
                continue
            slots = [(tex, n_file, item['normal']['sha1'], '未进化/主卡面')]
            if self._has_evo(rows, tex):
                if item.get('evo'):
                    e_file = os.path.join(self.custom_cards_dir, item['evo']['file'])
                    if os.path.isfile(e_file):
                        slots.append((tex + 1, e_file, item['evo']['sha1'], '进化后'))
                    elif item.get('evoSame', True):
                        slots.append((tex + 1, n_file, item['normal']['sha1'], '进化后（复用主图）'))
                elif item.get('evoSame', True):
                    slots.append((tex + 1, n_file, item['normal']['sha1'], '进化后（复用主图）'))
            for tid, ipath, isha, slot_label in slots:
                targets = (
                    (f'{self.TEX_PREFIX}{tid}', (0.5, 0.5)),
                    (f'Card/MaterialsLow/{tid}_M', (0.5, 0.5)),
                    (f'Card/Header/log_{tid}', (0.5, 0.32)),
                )
                for na, centering in targets:
                    dst = rows.get(na)
                    if not dst or not self._file_ok(dst):
                        if dst:
                            self._inc_note_skip(f'customcard:{cid_s}')     # 没下载：下载后要重做
                        continue
                    tasks.append((cid_s, cname, item['fit'], slot_label, na, dst, ipath, isha, centering))

        if not tasks:
            return
        done_cards = {}
        img_cache = {}
        img_lock = threading.Lock()

        def run_one(t):
            cid_s, cname, fit, slot_label, na, dst, ipath, isha, centering = t
            key = hashlib.sha1('\0'.join([
                FIT_CACHE_VER, 'customcard', na, dst['h'], str(dst['l']), isha, fit, repr(centering),
            ] + (['grow'] if self.allow_grow else [])).encode()).hexdigest()
            hit = self._cache_get(key)
            if hit is not None:
                return t, hit
            notes = []
            try:
                data_a = self._read_orig(dst)
                if not data_a:
                    return t, (None, [f'自定义卡面 {cname}：读不到原包 {short(na)}'], {'skipped': 1})
                with img_lock:
                    im = img_cache.pop(ipath, None)
                    if im is None:
                        with Image.open(ipath) as raw_im:
                            im = raw_im.convert('RGBA')
                    img_cache[ipath] = im
                    while len(img_cache) > 4:            # 同一张图的几个尺寸是挨着做的，只留最近几张（每张 16 MB）
                        img_cache.pop(next(iter(img_cache)))
                with memuse.gate.room(0.4):
                    fitted = self._fit_custom_card_bundle(data_a, im, fit, dst['l'], centering, na, notes)
                res = (fitted, notes, {} if fitted is not None else {'too_big': 1})
                if fitted is None:
                    notes.append(f'自定义卡面 {cname}：{short(na)} 放不进原文件，跳过')
                self._cache_put(key, res)
                return t, res
            except Exception as ex:
                return t, (None, [f'自定义卡面 {cname}：{short(na)} 失败（{ex}）'], {'failed': 1})

        if progress:
            progress(max(0, total - 1), total, f'正在生成 {len(cc)} 张自定义卡面…')
        workers = min(4, max(1, len(tasks)))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for t, (fitted, notes, add) in ex.map(run_one, tasks):
                cid_s, cname, fit, slot_label, na, dst, *_ = t
                if fitted is None:
                    self._inc_note_skip(f'customcard:{cid_s}')
                report.extend(notes)
                for sk, v in add.items():
                    stats[sk] = stats.get(sk, 0) + v
                if fitted is not None:
                    files[dst['h']] = (na, xor_file(fitted, dst['e']))
                    groups[dst['h']] = f'customcard:{cid_s}'
                    done_cards[cid_s] = (cname, done_cards.get(cid_s, (cname, 0))[1] + 1)
        for cid_s, (cname, cnt) in done_cards.items():
            report.append(f'自定义卡面：{cname} 已替换 {cnt} 个贴图包')

    STAGE_ASPECT = 740 / 416        # 场景投影按 FieldLow 预渲染图的宽高比构图（和 Atelier 一样）

    def _stage_files(self, rows, files, groups, stats, report, progress=None, total=1):
        """战场背景：两个对战场景（天空盒换成图片、其它渲染器关掉）+ 低画质用的两张 2D 预渲染图。"""
        st = stagemod.norm_stages(self.stages)
        if not st:
            return
        from PIL import Image
        shader_ref = panel_ref = None
        for sid_s, item in st.items():
            sid = item['sid']
            ipath = os.path.join(self.stages_dir, item['file'])
            if not os.path.isfile(ipath):
                report.append(f'战场背景 {sid} 号场地：图片文件不见了，请重新选一次图片')
                self._inc_note_skip(f'stage:{sid_s}')
                continue
            recipe = stagemod.norm_recipe(item)
            names = [(f.format(sid), 'scene') for f in stagemod.SCENES] + [(f.format(sid), 'flat') for f in stagemod.FLATS]
            if any(n in rows and not self._file_ok(rows[n]) for n, _k in names):
                self._inc_note_skip(f'stage:{sid_s}')       # 有没下载的：下载后要重做
            names = [(n, k) for n, k in names if n in rows and self._file_ok(rows[n])]
            if not names:
                report.append(f'战场背景 {sid} 号场地：游戏里还没下载这个场地，跳过')
                continue
            if progress:
                progress(max(0, total - 1), total, f'正在生成 {sid} 号场地的战场背景…')
            img, cam, pcam, face_cache, done = None, None, None, {}, 0
            for n, kind in names:
                dst = rows[n]
                key = hashlib.sha1('\0'.join([FIT_CACHE_VER, stagemod.VER, n, dst['h'], str(dst['l']), item['sha1'],
                                              json.dumps(recipe, sort_keys=True), 'grow' if self.allow_grow else ''])
                                   .encode()).hexdigest()
                res = self._cache_get(key)
                if res is None:
                    notes = []
                    try:
                        data_a = self._read_orig(dst)
                        if not data_a:
                            raise RuntimeError('读不到原文件')
                        if img is None:
                            with Image.open(ipath) as im:
                                img = im.convert('RGB')
                        if kind == 'scene' and stagemod.is_panel(recipe):
                            # 中间一块（2026-12-13）：原场景不动，加一块正对战场相机的面片
                            if pcam is None:
                                cam_key = stagemod.CAMERA.format(sid)
                                if cam_key not in rows:
                                    raise RuntimeError('游戏里没有这个场地的相机预设')
                                pcam = stagemod.camera_world(self._read_orig(rows[cam_key]),
                                                             stagemod.field_override(data_a))
                            if panel_ref is None:
                                panel_ref = stagemod.find_shader(self._read_orig(rows[stagemod.SHADER]),
                                                                 stagemod.PANEL_SHADER)
                            out = stagemod.add_panel(data_a, img, pcam[0], pcam[1], pcam[2], panel_ref, recipe)
                            fitted = fit_size('bundle', out, dst['l'], self.allow_grow)
                            if fitted is None:
                                notes.append(f'战场背景 {sid} 号场地：{short(n)} 改完比原文件大，'
                                             '要在设置里打开「允许写入比原文件大的文件」')
                        elif kind == 'scene':
                            if cam is None:
                                # 2026-12-13 起按场景给的实际相机算朝向（芙莉莲 502 等场地和预制体不一样）
                                cam_key = stagemod.CAMERA.format(sid)
                                if cam_key not in rows:
                                    raise RuntimeError('游戏里没有这个场地的相机预设')
                                cam = stagemod.camera(self._read_orig(rows[cam_key]),
                                                      stagemod.field_override(data_a))
                            if shader_ref is None:
                                shader_ref = stagemod.sky_shader(self._read_orig(rows[stagemod.SHADER]))
                            src = stagemod.crop(img, self.STAGE_ASPECT, recipe)
                            fitted = None
                            for size in ((None,) if self.allow_grow else (2048, 1024)):
                                with memuse.gate.room(2.0):
                                    out = stagemod.rebuild_scene(data_a, src, cam[0], cam[1], shader_ref, size,
                                                                 face_cache=face_cache)
                                memuse.done(memuse.STEP)         # 一个场景解开有几百 MB，做完马上还回去
                                fitted = fit_size('bundle', out, dst['l'], self.allow_grow)
                                if fitted is not None:
                                    break
                            if fitted is None:
                                notes.append(f'战场背景 {sid} 号场地：{short(n)} 改完比原文件大，'
                                             '要在设置里打开「允许写入比原文件大的文件」')
                        else:
                            t = next(o.read() for o in UnityPy.load(data_a).objects if o.type.name == 'Texture2D')
                            if stagemod.is_panel(recipe):
                                src = stagemod.compose_flat(t.image, img, recipe)   # 原图中间叠上这块
                            else:
                                src = stagemod.crop(img, t.m_Width / max(1, t.m_Height), recipe)
                            fitted = self._fit_custom_card_bundle(data_a, src.convert('RGBA'), 'cover', dst['l'],
                                                                  (0.5, 0.5), n, notes)
                        if fitted is not None and len(fitted) > dst['l']:
                            notes.append(f'战场背景 {sid} 号场地：{short(n)} 比原文件大'
                                         f'（{len(fitted) >> 10} KB，原 {dst["l"] >> 10} KB），直接写入')
                        res = (fitted, notes, {} if fitted is not None else {'too_big': 1})
                        self._cache_put(key, res)
                    except Exception as ex:
                        import traceback
                        print(f'[战场背景] {n} 失败：\n' + traceback.format_exc(), flush=True)
                        res = (None, notes + [f'战场背景 {sid} 号场地：{short(n)} 失败（{ex}）'], {'failed': 1})
                fitted, notes, add = res
                report.extend(notes)
                for sk, v in add.items():
                    stats[sk] = stats.get(sk, 0) + v
                if fitted is None:
                    self._inc_note_skip(f'stage:{sid_s}')
                if fitted is not None:
                    files[dst['h']] = (n, xor_file(fitted, dst['e']))
                    groups[dst['h']] = f'stage:{sid_s}'
                    done += 1
                data_a = src = out = t = fitted = res = None      # 这一项的大图都放掉再做下一项
                memuse.done(memuse.STEP)
            if done:
                report.append(f'战场背景：{sid} 号场地换成了自定义图片（{done} 个文件）')

    def _rewrite_cards(self, mm):
        """把 card_art 里的卡（普通版和闪卡版）显示成它的动态异画（卡面互换选了“异画”的，显示成来源卡的异画）：
        CardMaster 的卡面资源指向异画的资源、FoilType 设成 2（游戏按它走异画的材质和 Spine 动画），
        HighPremiumCard 里给这两张卡复制一份异画的动画缩放/位置。卡的 ID 不变，拥有/对战数据不受影响。"""
        ocm = {r[0]: r for r in mm.original_table('CardMaster')}
        foil_faces = self._foil_faces(ocm)
        if not self.card_art and not foil_faces:
            return 0
        cmt = mm.table('CardMaster')
        by = {r[0]: r for r in cmt}
        hpt = mm.table('HighPremiumCard')
        hpby = {r[0]: r for r in hpt}
        # 人物动画按卡 ID 加载（Prefabs/Foil/{卡ID}{0|1}）：StarterCardIdMapper 加“普通卡 → 异画卡”，
        # 配合 hotfix.py 的代码补丁，各界面找动画时都换成异画卡的 ID
        mpt = mm.table('StarterCardIdMapper')
        mpby = {r[0]: r for r in mpt}
        cst = mm.table('CardStyleResource')             # [0]StyleId [1]CardId [2]CardResourceId …
        style_by = {}
        for sr in cst:
            style_by.setdefault(sr[1], []).append(sr)
        # 初始卡组里的副本（卡包 81001/81002，如 86244110 灼热的安纳提玛·班德奈特）是另一张卡，原版映射表把它映射到
        # 普通卡（86244110 → 10144110）；游戏按映射后的 ID 找人物动画、判断是不是异画。只改普通/闪卡时，
        # 用初始卡组那张的人看不到效果（2026-12-07 用户：「替换了但是游戏内没效果」）。副本一起改，映射直接指向异画卡。
        starters = {}
        for sr in mm.original_table('StarterCardIdMapper'):
            starters.setdefault(sr[1], []).append(sr[0])
        n = n_style = 0
        # （目标卡, 异画卡）：卡面异画是这张卡自己的异画；卡面互换选了“异画”的是来源卡的异画
        todo = [(int(base), (ocm.get(int(base)) or [0] * 9)[8]) for base in self.card_art]
        todo += [(a, h) for a, h, _ in foil_faces]
        rows = self._rows() if self.is_intl() else None
        deps = self._deps() if self.is_intl() else None
        for base, hid in todo:
            rb = by.get(base)
            hp = ocm.get(hid)                           # [8] HighRankFoilCardId
            if not rb or not hp or hp[5] != 2 or hp[0] not in hpby:
                continue
            if rows is not None and not self._card_art_ok(rows, deps, hp[2]):
                self.log(f'卡面异画：卡 {base} 的异画资源（含贴图/进化包）未下载完整，已跳过', 'warn')
                continue
            own = {rb[6], rb[7]}                        # [6] NormalCardId [7] FoilCardId
            for cid in own | {s for c in own for s in starters.get(c, ()) if s != hp[0]}:
                r = by.get(cid)
                if not r:
                    continue
                # 只换卡面资源 [2]，FoilType [5] 保持原样：FoilType 也决定能不能合成（非 0 的要先拥有才能合成），
                # 改成 2 会让没有这张卡的人合成不了。“是不是高级异画”改由 hotfix.py 的补丁经下面的映射判断
                o = ocm.get(cid) or r
                if (r[2], r[5]) != (hp[2], o[5]):
                    r[2], r[5] = hp[2], o[5]
                    n += 1
                if cid not in hpby:
                    nr = list(hpby[hp[0]])
                    nr[0] = cid
                    hpby[cid] = nr
                    n += 1
                if mpby.get(cid, [cid, None])[1] != hp[0]:
                    mpby[cid] = [cid, hp[0]]
                    n += 1
                # 卡牌风格：卡的主人装了风格时，游戏按 (风格ID, 卡ID) 查 CardStyleResource 取卡面资源，不看 CardMaster[2]；
                # 补丁又让这张卡算作高级异画，于是去找「风格插画_2_M」这个不存在的材质 → 卡面空白、没有人物。
                # 2026-12-07 用户朋友截图：卡面互换「焦灰的安纳提玛·班德奈特 ← 小凤异画」，对手装了班德奈特的风格。
                # 把这张卡的风格行也指向异画资源：装没装风格都显示成选定的异画（风格的卡框/特效列不动）
                for sr in style_by.get(cid, ()):
                    if sr[2] != hp[2]:
                        sr[2] = hp[2]
                        n_style += 1
        if n_style:
            mm.set_table('CardStyleResource', cst, high=True)
            n += n_style
        if n:
            mm.set_table('CardMaster', cmt, high=True)
            mm.set_table('HighPremiumCard', sorted(hpby.values(), key=lambda r: r[0]), high=True)
            mm.set_table('StarterCardIdMapper', sorted(mpby.values(), key=lambda r: r[0]), high=True)
        # 卡面互换用异画、但不换语音：异画资源行的语音列换回目标卡原本的（异画卡自己的语音也会跟着变）
        keep = [(a, h) for a, h, voice in foil_faces if not voice]
        if keep:
            crt = mm.table('CardResourceMaster')
            crm = {r[0]: r for r in crt}
            ocrm = {r[0]: r for r in mm.original_table('CardResourceMaster')}
            m = 0
            for a, h in keep:
                src, dst = ocrm.get((ocm.get(a) or [0] * 3)[2]), crm.get(ocm[h][2])
                if not src or not dst:
                    continue
                for i in self.VOICE_COLS:
                    if dst[i] != src[i]:
                        dst[i] = src[i]
                        m += 1
            if m:
                mm.set_table('CardResourceMaster', crt, high=True)
            n += m
        n += self._quiet_summons(mm)
        return n

    # CardResourceMaster 里决定打出时登场演出的列：SummonEffectPath, SummonMoveType, SummonTime, SummonFx
    SUMMON_COLS = (3, 4, 5, 6)

    def _quiet_summons(self, mm):
        """card_art_quiet 里的卡：保留异画卡面，但打出时不放异画专属的入场立绘演出。
        异画和普通版的资源行只差登场演出这几列（foil/smn_foil_… 带人物立绘），把异画资源行的这几列换回普通版的。
        这一行是异画卡和普通卡共用的，真异画卡的入场立绘也会一起关掉。"""
        quiet = {int(c) for c in self.card_quiet if int(c) in {int(x) for x in self.card_art}}
        if not quiet:
            return 0
        cm = {r[0]: r for r in mm.original_table('CardMaster')}
        crt = mm.table('CardResourceMaster')
        crm = {r[0]: r for r in crt}
        n = 0
        for base in quiet:
            rb = cm.get(base)
            hp = cm.get(rb[8]) if rb else None
            if not hp or hp[5] != 2:
                continue
            src, dst = crm.get(rb[2]), crm.get(hp[2])
            if not src or not dst:
                continue
            for i in self.SUMMON_COLS:
                if dst[i] != src[i]:
                    dst[i] = src[i]
                    n += 1
        if n:
            mm.set_table('CardResourceMaster', crt, high=True)
        return n

    def _deps(self):
        """{资源名: {它依赖的资源名}}（只读 meta 的 r 表；和 _rows 一样按 meta 文件缓存）。"""
        cached = getattr(self, '_deps_cache', None)
        if cached and getattr(self, 'hold_meta', False):
            return cached[1]            # 游戏开着不打开 meta（见 _rows）
        key = gamefs.FS.stat_key(self.meta)
        if key and cached and cached[0] == key:
            return cached[1]
        con = self._connect()
        try:
            names = {i: n for i, n in con.execute('select i,n from a')}
            out = {}
            for f, t in con.execute('select f,t from r where f<>t'):
                if f in names and t in names:
                    out.setdefault(names[f], set()).add(names[t])
        finally:
            con.close()
        if key:
            self._deps_cache = (key, out)
        return out

    def _fit_bundle(self, out, size, name, report, progress, k, total, cancel=None):
        """改写后的包放进 size 字节（见模块函数 fit_bundle；一代生成的子进程里直接调它）。"""
        return fit_bundle(out, size, name, report, self.allow_grow, progress, k, total, cancel)

    def scenes_downloaded(self, rows=None):
        """已经下载、能当来源的场景编号（两个 _Reduction 场景都在）。"""
        rows = rows if rows is not None else self._rows()
        c = getattr(self, '_scene_rows', None)
        if not c or c[0] is not rows:          # 界面每秒要用，几万条资源名只在索引换了以后重新挑一遍；下载没下载每次都看
            found = {}
            for n in rows:
                if n.startswith('Scenes/BGb') and n.endswith('_FullBake_Reduction'):
                    t = n[len('Scenes/BGb'):-len('_FullBake_Reduction')]
                    if t.isdigit() and all(f.format(int(t)) in rows for f in stagemod.SCENES):
                        found[int(t)] = [rows[f.format(int(t))] for f in stagemod.SCENES]
            c = self._scene_rows = (rows, found)
        return {t for t, rs in c[1].items() if all(self._file_ok(r) for r in rs)}

    def stage_swaps_effective(self):
        """替换时真正会写进去的场景互换（来源场景已下载的；读不到资源索引时按配置）。"""
        sw = stagemod.norm_stage_swaps(self.stage_swaps)
        if not sw:
            return {}
        try:
            ok = self.scenes_downloaded()
        except Exception:
            return sw
        return {k: v for k, v in sw.items() if v['scene'] in ok}

    def game_overwrote(self, read_files=True):
        """游戏有没有把工具写过的文件换掉：返回原因（句子以「游戏」开头，界面据此和「设置有变化」区分），没有返回 None。
        read_files=False 只看资源索引（游戏开着时定时查，不读大文件）。"""
        files = self.state.get('files', {})
        if not files:
            return None
        # 游戏下载新版资源时存成新的哈希文件、资源索引改指过去，工具写过的旧文件原样留着——只比文件内容会一直说「仍然有效」。
        # 2026-12-11 用户转来的截图：游戏登录时悄悄换了主数据（不出更新界面），卡牌风格、异画、名字全变回原版，
        # 进化后字幕显示成「ET_excite_1000001306」，工具启动检查却说替换仍然有效。所以先看索引还指不指向写过的文件。
        try:
            cur_rows = self._rows()
        except Exception:
            cur_rows = None
        if cur_rows:
            moved = [rec.get('name') for h, rec in files.items()
                     if (r := cur_rows.get(rec.get('name'))) is not None and r.get('h') != h]
            if MASTER_NAME in moved:
                return '游戏下载了新的主数据（卡牌风格、卡面异画、主战者名字和字幕会变回原版），需要重新替换一次'
            if moved:
                return f'游戏更新替换了已改的资源（{moved[0]}）'
        if not read_files:
            return None
        for h, rec in files.items():
            p = self._path(h)
            st = rec.get('stat')
            if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                continue            # 修改时间和大小都和写完时一样：没被动过，不用读整个文件算校验值（2026-12-11 提速）
            try:
                cur = gamefs.FS.read(p)
            except OSError:
                return f'游戏更新替换了已改的资源（{rec["name"]}）'
            if sha1(cur) != rec['new']:
                return f'游戏更新替换了已改的资源（{rec["name"]}）'
        return None

    def _update_reasons_iter(self, swaps):
        """逐条给出需要重新替换的原因（顺序和以前 needs_update 的判断顺序一样）。"""
        # 2026-12-11：游戏覆盖了写过的文件放最前面。以前放在最后，用户改过设置还没替换时原因只显示「卡面异画设置有变化」，
        # 看不出游戏刚下载新主数据把卡牌风格、名字全变回了原版
        moved = self.game_overwrote()
        if moved:
            yield moved
        want = sorted(swap_list(swaps), key=repr)
        have = sorted(swap_list(self.state.get('applied', [])), key=repr)
        if want != have:
            yield '替换方案有变化'
        if sorted(map(int, self.card_art)) != sorted(map(int, self.state.get('card_art') or [])):
            yield '卡面异画设置有变化'
        if norm_styles(self.card_style) != norm_styles(self.state.get('card_style')):
            yield '卡牌风格设置有变化'
        if self.quiet_effective() != sorted(map(int, self.state.get('card_quiet') or [])):
            yield '异画入场立绘设置有变化'
        if self.keepvoice_effective() != sorted(map(int, self.state.get('card_style_keepvoice') or [])):
            yield '卡牌风格语音设置有变化'
        if self.faces_effective() != norm_faces(self.state.get('card_faces')):
            yield '卡面互换设置有变化'
        if self.stage_swaps_effective() != stagemod.norm_stage_swaps(self.state.get('stage_swaps')):
            yield '场景互换设置有变化'
        if (bool(self.frame_gold) != bool(self.state.get('frame_gold'))
                or sorted(int(c) for c in self.frame_gold_cards)
                != sorted(int(c) for c in self.state.get('frame_gold_cards') or [])):
            yield '暗金卡框设置有变化'
        if self.setfx_effective() != sorted(map(int, self.state.get('card_setfx') or [])):
            yield '兑换券专属入场特效设置有变化'
        foil_sc = norm_foil_scenes(self.foil_scenes)
        if foil_sc != norm_foil_scenes(self.state.get('foil_scenes')):
            yield '普卡显示为闪卡设置有变化'
        need_foil = self.uses_foil_code()
        need_home = self.home_voice_map(want)
        can_gold = self._can_gold()
        can_foil = self._can_foil()
        if need_foil or need_home or (self.frame_gold and can_gold) or (foil_sc and can_foil):
            sts = self._code_patch().status(self.data_dir)
            if need_foil and any(st['state'] in ('orig', 'partial') for st in sts):
                yield '游戏更新了代码文件，卡面异画需要重新替换一次'
            if need_home and any(st['home'] in ('orig', 'partial') for st in sts):
                yield '游戏更新了代码文件，主页插画的语音需要重新替换一次'
            if self.frame_gold and can_gold and any(st.get('frame_gold') in ('orig', 'partial') for st in sts):
                yield '游戏更新了代码文件，暗金卡框修复需要重新应用'
            if foil_sc and can_foil and any(
                    st.get('foil') in ('orig', 'partial') or norm_foil_scenes(st.get('foil_scenes')) != foil_sc
                    for st in sts):
                yield '游戏更新了代码文件，普卡显示为闪卡需要重新替换一次'
            # 2026-12-08 普卡闪卡第 2 版：补了战斗中复制出来的卡金字被刷掉、「查看与编辑牌组」没效果，打的是旧版就提示重打
            if foil_sc and not self.is_intl() and any(
                    st.get('foil') == 'patched' and st.get('foil_ver', hotfix.FOIL_VER) < hotfix.FOIL_VER for st in sts):
                yield '工具修复了普卡显示为闪卡（战斗中复制出来的卡卡名不是金色、查看与编辑牌组没效果），需要重新替换一次'
        if (any(sleeve1.is_classic(b) for _a, b, _p in have) and self.state.get('sleeve1_algo') != sleeve1.VER):
            # 一代卡背的处理方式更新了（2026-12-02：动态卡背载体贴图丢透明通道出黑斑，修好后要重新生成）
            yield '工具更新了一代卡背的生成方式（修复动态卡背的黑斑和点卡背时游戏崩溃），需要重新替换一次'
        if self.state.get('classic') and self.applied_noframe() != self.classic_noframe_effective(self.state.get('classic')):
            yield '一代主战者「带不带边框」的选择有变化'
        if self.state.get('classic') and self.applied_adjust() != self.classic_adjust_effective(self.state.get('classic')):
            yield '一代主战者的位置调整有变化'
        if (self.state.get('classic')
                and classic_lowimg_stale(self.state.get('classic_vsimg_adj', 0), self.applied_adjust())):
            yield '工具修复了低画质时一代主战者（对战开场立绘、对战里的主战者）不跟着「位置调整」走的问题，需要重新替换一次'
        if (self.is_intl() and (self.state.get('classic') or self.state.get('applied'))
                and (self.state.get('lsm_cols') or 0) < LSM_COLS_FIX):
            yield '工具修复了国际服读错主战者皮肤数据的问题（专属边框、豪华进化、一代边框会出错），需要重新替换一次'
        if self.state.get('classic') or self.state.get('applied'):
            want_evo =self.evo1_ids(self.state.get('applied'), self.state.get('classic'))
            have_evo = self.applied_evo1()
            if have_evo is None and want_evo:
                yield '新增了「一代进化动画」（进化卡牌放左上角），需要重新替换一次'
            if have_evo is not None and have_evo != want_evo:
                yield '主战者「一代 / 二代进化动画」的选择有变化'
            if want_evo and have_evo == want_evo:
                try:
                    sts = hotfix.status(self.data_dir)
                    act = hotfix._active_copy([st['path'] for st in sts])
                    if any(st['path'] == act and st.get('evo') == 'patched'
                           and st.get('evo_ver', hotfix.EVO_VER) < hotfix.EVO_VER for st in sts):
                        yield '工具更新了游戏代码补丁（一代进化动画、开局诊断等），需要重新替换一次'
                    if any(st['path'] == act and (st.get('evo') != 'patched'
                                                  or sorted(st.get('evo_ids') or []) != want_evo) for st in sts):
                        yield '游戏更新了代码文件，一代进化动画需要重新替换一次'
                except Exception:
                    pass
        if (not self.is_intl() and (self.state.get('classic') or self.state.get('applied'))
                and 'vsown' not in self.state):
            # 2026-12-13 修：换了皮肤（选了进化演出/战斗边框）或放了一代主战者后，对战开场的 VS 画面显示原版立绘
            yield '工具修复了对战开场 VS 画面显示原版立绘（暂停菜单里却是替换后的）的问题，需要重新替换一次'
        if not self.is_intl():
            have_diag = self.diag_applied()
            if have_diag is not None and have_diag != bool(self.diag_battle):
                yield ('打开了「诊断：记录开局被踢的原因」，需要重新替换一次' if self.diag_battle
                              else '关掉了「诊断：记录开局被踢的原因」，需要重新替换一次把诊断补丁去掉')
            have_trk = self.tracker_applied()
            if self.tracker_outdated():
                yield '工具修复了记牌器让游戏卡顿的问题，需要重新替换一次'
            elif have_trk and self.tracker_wanted() and self.tracker_partial():
                yield '记牌器改进了：洗回牌库、爆掉的牌算得准，广场赛也能读到卡组，需要重新替换一次'
            elif have_trk is not None and have_trk != self.tracker_wanted():
                yield ('记牌器要装进游戏（或游戏更新把它盖掉了），需要重新替换一次' if self.tracker_wanted()
                       else '卸下了记牌器，需要重新替换一次把它从游戏代码里去掉')
            # 一代「进化后立绘」（2026-12-08）：装着圣辉女剑士这类一代主战者，游戏当前那份代码里却没有补丁
            # （刚加的功能，或游戏更新把代码文件换掉了）→ 进化后还是进化前的样子
            if self.state.get('classic') and self.classic_zevo_wanted(self.state.get('classic')) \
                    and self.zevo_applied() is False:
                yield '一代主战者进化后换立绘和字幕（圣辉女剑士进化后面罩抬起、字幕换成进化形态台词）需要改游戏代码，需要重新替换一次'
        if self.state.get('opp_evo') and not self.is_intl():
            # 2026-12-07 试过「对手进化也全屏」（hotfix._opp_evo_point，对手主战者出框全屏），用户实测有问题、要求改回游戏原版
            # （对手只在头像框里播）：打过的那次替换记录里有这个补丁点，重新替换时按记录还原、不再打
            yield '对手进化动画改回游戏原版（在对手头像框里播放），需要重新替换一次'
        if self.state.get('park') and not self.is_intl():
            try:
                if [list(x) for x in parkpatch.applied_rules(self.data_dir)] != [list(x) for x in self.state['park']]:
                    yield '游戏更新了代码文件，乐园小人「无变身套装替换」需要重新替换一次'
            except Exception:
                pass
        if not self.is_intl() and (self.state.get('applied') is not None or self.state.get('title')):
            try:
                yield from self._title_reasons()
            except Exception:
                pass
        if self.state.get('classic') and self.state.get('classic_algo') != classic.ALGO_VER:
            # 一代主战者的生成方式更新了（2026-12-01：换了新版工具后自动检查仍说「替换仍然有效」，游戏里还是旧效果）
            yield '工具更新了一代主战者的生成方式（进化时不再残留原主战者的特效），需要重新替换一次'
        if self.state.get('classic') and self.classic_pack and self.state.get('classic_ident') != self.classic_pack.ident:
            yield '一代主战者数据包已更新，需要重新替换一次'
        if not self.xstyles_supported():
            written_x = self.state.get('xstyles')
            if written_x is None:      # 旧版做的替换没记：选过联动风格就当写过
                written_x = [k for k, v in (self.state.get('card_style') or {}).items() if xstyle.is_xstyle(v)]
            if written_x:
                yield '手机版暂时去掉了国际服联动风格（哥斯拉、王者基多拉卡面显示不出来），需要重新替换一次恢复原版卡面'
        if self.logic_stale():
            yield '工具更新了替换方式（修复了换皮后名字、字幕可能拿错等问题），需要重新替换一次'
        files = self.state.get('files', {})
        if self.allow_grow and not self.state.get('grow') and files:
            yield '工具改成放不下时直接写入更大的文件（画质更好），需要重新替换一次'
        if not self.allow_grow and any(r.get('size') for r in files.values()):
            yield '关闭了「允许写入比原文件大的文件」，需要重新替换一次（压回原文件大小）'

    def update_reasons(self, swaps, first=False):
        """需要重新替换的全部原因（first=True 只要第一条）。后面的检查出错就停在那里，已经找到的照样返回。"""
        out = []
        it = self._update_reasons_iter(swaps)
        while True:
            try:
                r = next(it)
            except StopIteration:
                break
            except Exception:
                if not out:
                    raise
                break
            out.append(r)
            if first:
                break
        return out

    def needs_update(self, swaps):
        """返回 (是否需要更新, 原因)。"""
        r = self.update_reasons(swaps, first=True)
        return (True, r[0]) if r else (False, '没有变化')
