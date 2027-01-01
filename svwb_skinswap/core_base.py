"""core.py 拆出来的公共部分（2026-12-21）：常量、资源包改写和定长、增量替换签名、一代主战者的子进程任务等，
原来是 core.py 里 SkinSwapper 类定义之前的全部内容，一字未改。core.py 会把这里的名字全部导出。"""
from . import errlog
from . import memuse        # 要在 numpy / UnityPy 之前（见 memuse.py）
import base64
import contextlib
import functools
import gc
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

from .unitypy import UnityPy  # noqa: E402

import math  # noqa: E402

from .crypto import xor_file, checksum  # noqa: E402
from .texfit import repaint_bundle, repaint_bundle_image, to_aspect, shrink_bundle, merge_cabs, has_textures, can_resize, has_bg_texture, shutdown_pool  # noqa: E402
from concurrent.futures import ThreadPoolExecutor, as_completed, wait as wait_futures, FIRST_COMPLETED  # noqa: E402
from concurrent.futures import BrokenExecutor  # noqa: E402  （手机版没有多进程模块，别在开头导入 futures.process）
from .texfit import estimate_lzma_size  # noqa: E402
from . import texfit as _texfit  # noqa: E402
from . import procwatch  # noqa: E402  进程池看门狗
from . import filememo  # noqa: E402  游戏代码补丁按内容缓存
from .master import MasterMemory  # noqa: E402
from . import wwise  # noqa: E402
from . import spine  # noqa: E402
from . import usm  # noqa: E402
from . import hotfix  # noqa: E402
from . import petpatch  # noqa: E402   伙伴显示的代码补丁（和 parkpatch 同一个文件）
from . import parkpatch  # noqa: E402   乐园小人「无变身套装替换」的代码补丁（Presentation.bytes）
from . import hotfix_intl  # noqa: E402  国际服没有 Hotfix 程序集，异画补丁要打在 GameAssembly.dll 的原生代码上
from . import gpubc7, webpdec  # noqa: E402  显卡编码贴图、直接解码 WebP 大图
from . import gamefs  # noqa: E402   游戏目录的读写都经过它（手机版换成走 Shizuku 的实现）
from . import intl  # noqa: E402     国际服：meta 是加密的，先解出一份普通 SQLite 副本再读
from . import classic  # noqa: E402  初代（怀旧服）主战者移植
from . import sleeve1  # noqa: E402  一代卡背
from . import cards1  # noqa: E402  一代卡面
from . import xstyle  # noqa: E402   国际服独有的卡牌风格（data/xstyles.zip）
from . import xxforge  # noqa: E402  语音包要让整个文件的 xxHash64 和资源索引里记的一样，游戏才会用
from . import darkframe  # noqa: E402  暗金卡框：把默认卡框资源换成暗金框的
from . import thirdmod  # noqa: E402   第三方主战者 Mod 自动扫描与读取
from . import stage as stagemod  # noqa: E402   战场背景替换
from . import titlescreen  # noqa: E402   登录界面：固定成某一套 / 换成自己的图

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


def norm_style_rename(value, styles):
    """按卡保存显式的改名偏好，未设置时沿用原有行为。"""
    if not isinstance(value, dict):
        return {}
    selected = set(map(str, styles))
    return {str(k): v for k, v in value.items() if str(k) in selected and isinstance(v, bool)}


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


# 自定义卡面的适配方式：裁切填满 / 完整显示留黑边 / 拉伸铺满（从游戏里解出来的方形卡图本来就是压扁的，用这个）
CUSTOM_FITS = ('cover', 'contain', 'stretch')
# 自定义卡面的生成方式有变化时改这里。2026-12-22：游戏把 848:1024 的卡面压扁成方图存，以前直接按方图裁，
# 上传的图进游戏后会竖向拉长约 20%；改成先配成卡面比例再压扁
# 同一天又把上传图的牌组横条改成官方的样子（左边透明放卡名）
CUSTOM_VER = 'custom-2026.12.22-2'


def custom_cards_stale(state):
    """上次替换里有按旧方式生成的自定义卡面（自己上传的图；一代卡面不受影响）。"""
    st = state or {}
    return st.get('custom_algo') != CUSTOM_VER and any(
        not pic.get('src') for v in norm_custom_cards(st.get('custom_cards')).values() for pic in (v['normal'], v['evo']) if pic)


def norm_custom_cards(d):
    """自定义卡面设置统一成 {str 卡 ID: {'cid': int, 'fit': CUSTOM_FITS 之一, 'evoSame': bool,
    'normal': {'file': str, 'sha1': str}, 'evo': {'file': str, 'sha1': str}|None}}。
    图片来自一代卡面数据包的多一个 'src'（一代卡号 + 0/1，见 cards1.py），牌组横条要另外生成。
    一代卡面连语音一起换的再多一项 'voice'（同样的三个键，文件是 cardvoice.pack_lines 的小 zip）；主卡面不是一代的没有这项。"""
    def slot(x):
        if not isinstance(x, dict) or not x.get('file') or not x.get('sha1'):
            return None
        r = {'file': str(x['file']), 'sha1': str(x['sha1'])}
        if cards1.KEY_RE.fullmatch(str(x.get('src') or '')):
            r['src'] = str(x['src'])
        return r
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
        norm = slot(v.get('normal'))
        if not norm:
            continue
        fit = v.get('fit') if v.get('fit') in CUSTOM_FITS else 'cover'
        out[str(cid)] = {
            'cid': cid,
            'fit': fit,
            'evoSame': bool(v.get('evoSame', True)),
            'normal': norm,
            'evo': slot(v.get('evo')),
        }
        voice = slot(v.get('voice'))
        if voice and norm.get('src'):
            out[str(cid)]['voice'] = voice
    return out


def custom_card_paths(item):
    """一项自定义卡面设置用到的文件名（主图、进化图、语音）。"""
    return [item[k]['file'] for k in ('normal', 'evo', 'voice') if item.get(k)]


def custom_cards_sig(d):
    """返回自定义卡面的不可变比较签名列表，忽略本地路径变化，仅比对配置与图片摘要。"""
    nc = norm_custom_cards(d)
    return [(k, v['fit'], v['evoSame'], v['normal']['sha1'], v['evo']['sha1'] if v['evo'] else '',
             v['voice']['sha1'] if v.get('voice') else '')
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
    cands += glob.glob(os.path.join(glob.escape(game_dir), '*_Data', 'Persistent'))        # 路径里可能有方括号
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
        # 120 帧开关、替换、还原全被拦住，看着像 120 帧功能失效了）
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
            errlog.note()                                                # 退回用 tasklist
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
        errlog.note()
    return None


_LOADING_RE = re.compile(r'Loading player data from (.+?)[\\/][^\\/]+_Data[\\/]data\.unity3d')


def played_game_dirs():
    """游戏最近实际运行的安装目录 [(时间, 目录, 'cn'|'intl')]，新的在前。
    读 LocalLow 里游戏自己的 Player.log / Player-prev.log 开头那句「Loading player data from …/xxx_Data/data.unity3d」。
    2026-12-16：装了两份国服（D:\\影之诗 和 D:\\szb\\Shadowverse），启动器打开的是后一份，工具扫不到它、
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
                    errlog.note()
                    continue
                name = f"{j.get('DisplayName', '')} {j.get('AppName', '')} {j.get('InstallLocation', '')}".lower()
                if 'shadowverse' in name and j.get('InstallLocation'):
                    out.append(os.path.normpath(j['InstallLocation']))
    except Exception:
        errlog.note()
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


def bundle_cabs(data: bytes, *, digest=None):
    """资源包里的 CAB 文件名。只取决于包的内容：按内容缓存（内存 + texcache），重新替换时不再整包加载
    （2026-12-11 提速：缓存命中的替换里每个来源包都要加载一遍拿名字，68 次约 1.4 秒）。"""
    key = digest.hex() if digest is not None else hashlib.sha1(data).hexdigest()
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
                        errlog.note()
                    # 来源是只在剧情/地城出现的主战者时，骨骼里缺玩家进化、表情、结算用的动作，
                    # 游戏找不到动作时模型直接消失 → 用最接近的已有动作补上同名动作
                    try:
                        filled, _added = spine.add_missing_animations(new_script)
                        if filled is not None:
                            new_script = filled
                    except Exception:
                        errlog.note()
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
    # 语音一句都不删。放不下时由调用方完整写入（允许比原文件大）。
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
CLASSIC_WORKERS_MAX = 8                 # 一代主战者同时生成几项（电脑版；手机版内存小，一项一项做）。12 → 8（2026-12-26）：每个子进程空着也占约 0.3 GB，少几个反而快
CLASSIC_PROCS = os.name == 'nt'         # 一代生成的重活交给子进程（电脑版；手机版本来就一项一项做）
CLASSIC_WORKER_GB = 2.0                 # 每项生成大约占的内存（超分大图、扩色、编码），可用内存不够就少开几个
CLASSIC_HEAVY_MAX = 8                   # 其中最费内存的（战斗模型、对战立绘）最多同时做几个，实际几个还要看空闲内存
ENCODE_WORKERS_MAX = 4                  # 每个大模型最多开几个编码子进程
CLASSIC_HEAVY_GB = 1.7                  # 一个大模型连同编码子进程大约占的内存
CLASSIC_HEAVY_GPU_GB = 1.3              # 用显卡编码、直接解码 WebP 时（没有编码子进程）；实测比空闲时多占 0.4～1.1（2026-12-26）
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


class StateBusy(RuntimeError):
    """替换记录正被别的程序占用，读不了：不能当成没有记录接着用。"""


class StateNewer(StateBusy):
    """替换记录是更新的工具写的，这个版本认不全：不能接着用，也不能当成没有记录。"""


# 设置文件（config.json）和替换记录（state_*.json）的格式版本，存盘时写进文件。只有旧版工具读了会出错的改动才加一，
# 加新的设置项不用加；设置要跟着改写的，在 server_config.CFG_STEPS 末尾加一步。2026-12-26 以前的文件没有这一项，算 0
CFG_SCHEMA = 1
STATE_SCHEMA = 1


def stamped(d, schema):
    """要存盘的内容：带上格式版本和写它的工具版本。"""
    from .version import VERSION
    return {**d, 'schema': schema, 'schema_by': VERSION}


def take_schema(d):
    """从读出来的内容里取走格式版本：(格式版本, 写它的工具版本)。"""
    n, by = d.pop('schema', 0), d.pop('schema_by', '')
    return (n if type(n) is int else 0), str(by or '更新的版本')


def check_state_schema(st):
    n, by = take_schema(st)
    if n > STATE_SCHEMA:
        from .version import VERSION
        raise StateNewer(f'这个游戏上次是用更新的工具（{by}）替换的，当前的 {VERSION} 认不全它的记录。请先更新工具，再替换或还原')
    return st


def read_json(path):
    """读一份设置 / 记录：(内容, '', False)；没有这个文件 (None, '', False)；有却读不了 (None, 原因, 是不是被占用)。
    被占用的等一下再试。2026-12-22：以前读不了就当没有，下次存盘把原来的覆盖掉。"""
    why = ''
    for k in range(5):
        if k:
            time.sleep(0.3)
        try:
            with open(path, encoding='utf-8') as fp:
                got = json.load(fp)
            return (got, '', False) if isinstance(got, dict) else (None, '内容不对', False)
        except FileNotFoundError:
            return None, '', False
        except ValueError as ex:                # 内容坏了（断电时常见），再读也一样
            return None, f'内容坏了：{ex}', False
        except OSError as ex:
            why = str(ex)
    return None, why, True


def aside_name(path, why='读不了的'):
    """读不了的（或更新的工具写的）那份另存成什么名字。"""
    return f'{path[:-5]}-{why}-{time.strftime("%Y%m%d-%H%M%S")}.json'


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
    ('一代卡背的生成方式', '一代动态卡背的特效比一代暗，有的脸上有黑斑', '一代卡背', '一代卡背还是旧的做法'),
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
    if str(job[0]) in classic.UMA_IDS:
        return CLASSIC_UMA_GB
    return CLASSIC_HEAVY_GPU_GB if gpubc7.available() and webpdec.available() else CLASSIC_HEAVY_GB


def _heavy_workers(workers):
    """大模型按剩余空间排队，预留系统、小图和编码进程所需内存。实际启动时再由 gate 检查。"""
    free = _free_mem_gb()
    if not free:
        return 1
    available = free - memuse.gate.RESERVE - 1.2
    return max(1, min(workers, CLASSIC_HEAVY_MAX, int(available / (CLASSIC_HEAVY_GB + 0.15))))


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
            errlog.note()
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
                        errlog.note()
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
        pass  # 调低进程优先级，失败了照常运行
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
    _child_pack(paths)
    UnityPy.load                                     # 用到才载入的（约 0.6 秒），趁还没轮到它先载好；显卡也先试好
    gpubc7.available()
    webpdec.available()
    return os.getpid()


def _classic_job(t):
    """_classic_job_run，做完马上把内存还回去（2026-12-20）：一个大模型做完后还占着 1～2 GB 没回收的旧数据，
    以前每个子进程都带着它们一直留到替换结束。"""
    heavy = t['kind'] in ('class', 'vs')
    if t.get('child'):
        memuse.cap_process()
        memuse.reuse_image_memory()
    if t.get('child') and not heavy:
        t['bc7'] = 1                                 # 小图不另开编码进程
    # 骨骼是几百万个小对象，自动回收反复扫它们要占一成多时间。只在子进程里、做大模型时停掉，做完下面统一回收（2026-12-26）
    pause = bool(t.get('child') and heavy and gc.isenabled())
    if pause:
        gc.disable()
    try:
        return _classic_job_run(t)
    finally:
        if pause:
            gc.enable()
        if heavy:
            classic._BLEED_MEMO.clear()
            if t.get('child'):
                _texfit.shutdown_pool()              # 编码进程每个约 80 MB，别空着等下一个大模型
        memuse.done(memuse.STEP if heavy else 4 * len(t.get('data_a') or b''))


def _child_pack(paths):
    key = tuple(paths)
    if key not in _CHILD_PACKS:
        _CHILD_PACKS[key] = classic.Pack(list(paths))
    return _CHILD_PACKS[key]


def _classic_batch(ts):
    """同一位主战者的几张图片一起做（子进程里），立绘只解一次。返回每项的结果，出错的那项是异常。"""
    out = []
    with _child_pack(ts[0]['paths']).remember():
        for t in ts:
            try:
                out.append(_classic_job(t))
            except Exception as ex:
                out.append(ex)
    return out


def _classic_job_run(t):
    """一代主战者的一项生成，可以在子进程里跑（2026-12-11 提速：线程受 GIL 限制，5 位一代几乎是轮流算的）。
    t：只含可序列化数据的 dict（子进程里按 paths 重新打开数据包）。返回 dict：
    class/vs → {'out': 改写后的包}（定长在主进程做）；image → {'fitted', 'notes', 'img_fail'}；voice → {'fitted', 'notes'}。"""
    if t.get('child'):
        # BC7 大图编码用的进程池：按主进程分到的核数开小池子（t['bc7']；1 = 不开，和以前一样，见 texfit.set_pool_workers）
        _texfit.set_pool_workers(t.get('bc7') or 1)
        if t.get('enc_dir'):
            _texfit.set_encode_cache(t['enc_dir'])
        pk = _child_pack(t['paths'])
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


FIT_CACHE_LIMIT = 2 * 1024 ** 3          # 结果缓存最多占 2GB，超出删最久没用的（内容一样的只存一份）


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
