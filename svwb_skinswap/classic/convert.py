"""一代主战者：骨骼摆放、动作改成二代的名字、缩放、隐藏背景。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import json
import math
import re

from ._base import (_jcopy)


# ------------------------------------------------------------------ 骨骼：摆放 + 动作改成二代的名字
# 二代普通皮肤的头部（待机首帧）位置很统一：战斗模型 class_* 头部中心约 (0, 220)、头高约 135；
# 对战立绘 vs_* 头部中心约 (100, 750)、头高约 280（骨骼单位，见开发记录）。一代骨骼整体缩放平移到这里。
FRAMES = {'class': ((0.0, 220.0), 135.0), 'vs': ((90.0, 705.0), 215.0)}


# 一代台词表（master_emote_chara）里的动作编号 → 一代骨骼的动画名（一代客户端写死的对应，2026-12-01 用数据包
# 272 个主战者的台词表和骨骼逐个核对过，全部对得上）。豪华皮肤（3301 起）进化是 extra_1_a/b/c 三段、投降是 negative_2_a
MOTION_NAMES = {1: 'idle', 2: 'positive', 3: 'negative', 4: 'extra', 5: 'damage', 6: 'think', 7: 'greet', 8: 'shock',
                9: 'positive_2', 10: 'negative_2', 11: 'extra_2', 12: 'extra_3', 13: 'negative_2_a',
                15: 'extra_1_a', 16: 'extra_1_b', 17: 'extra_1_c'}


def _wb_voice_key(n):
    """二代动作名 → 它播放的语音事件编号（如 10_extra_a2 → 10_2、02_lose_2 → 02_2、03_hello → 03_1）。
    只管台词表里有对应项的：投降/失败（02）、表情（03～09）、进化（10）。"""
    import re
    m = re.match(r'^(0[2-9]|10)_[a-z_]*?([0-9]?)$', n)
    if not m:
        return None
    return f'{m.group(1)}_{m.group(2) or 1}'


def anim_source(wb_name, have, emote=None):
    """二代动作名 → 用一代的哪个动作。emote：这位一代主战者的台词表（有的话按它的动作编号找，最准）。"""
    n = wb_name.lower()
    if n == 'none':
        return None                         # 二代的空动作（静止在初始姿势）
    key = _wb_voice_key(n) if emote else None
    if key:
        motion = {str(e.get('emotion_id')): e.get('motion_id') for e in emote}
        for eid in VOICE_MAP.get(key) or []:
            m = motion.get(str(eid))
            name = MOTION_NAMES.get(int(m)) if m and str(m).isdigit() else None
            if name and name in have:
                return name
    rules = [('idle_1p', 'idle'), ('idle_2p', 'idle'), ('00_idle', 'idle'), ('01_damage', 'damage'),
             ('02_lose_1', 'negative_2'), ('02_lose', 'negative'), ('03_hello', 'greet'), ('04_thanks', 'positive'),
             ('05_good', 'negative'), ('06_sorry', 'positive_2'), ('07_shock', 'shock'), ('08_think', 'think'),
             ('09_excite', 'extra_2'), ('10_extra', 'extra'), ('11_result_win_loop', 'idle'), ('11_result_win', 'positive_2'),
             ('12_result_lose', 'negative_2')]
    for pre, src in rules:
        if n.startswith(pre):
            for cand in (src, src.split('_')[0], 'idle'):
                if cand in have:
                    return cand
    return 'idle' if 'idle' in have else (next(iter(have), None))


# 用户手动微调摆放（2026-12-08，界面上的「位置调整」分页：入场立绘和主战者头像
# 在框内的位置，带预览图）。每位一代主战者、class / vs 各一套：x、y 是偏移（单位 = 该界面的标准头高
# FRAMES[kind][1]，y 向上为正），s 是缩放倍数（以自动摆好后的头部中心为原点）。默认值 = 不调整，生成结果和以前逐字节一样。
ADJ_KEYS = ('x', 'y', 's')
ADJ_LIMITS = {'x': (-3.0, 3.0), 'y': (-3.0, 3.0), 's': (0.3, 3.0)}


def norm_adjust(a):
    """一套调整值 {'x','y','s'} → 规整后的 dict（限幅、保留 3 位小数）；等于默认（不调整）或不合法返回 None。"""
    if not isinstance(a, dict):
        return None
    out = {}
    for k in ADJ_KEYS:
        try:
            v = float(a.get(k, 1.0 if k == 's' else 0.0))
        except (TypeError, ValueError):
            v = 1.0 if k == 's' else 0.0
        if v != v:                                  # NaN
            v = 1.0 if k == 's' else 0.0
        lo, hi = ADJ_LIMITS[k]
        out[k] = round(min(hi, max(lo, v)), 3)
    if out['x'] == 0 and out['y'] == 0 and out['s'] == 1:
        return None
    return out


def place_params(head, kind, body=None, max_top=None, adjust=None):
    """一代骨骼摆放到二代位置的 (s, ox, oy)：二代坐标 = s × 一代坐标 + (ox, oy)。build_skeleton 和位置调整预览共用。
    adjust：norm_adjust 的结果（None = 不调整，算式和以前完全一样）。"""
    (cx, cy), hh = FRAMES[kind]
    s, ox, oy = 1.0, 0.0, 0.0
    if head and head[3] > head[1]:
        s = hh / (head[3] - head[1])
        ox = cx - s * (head[0] + head[2]) / 2
        oy = cy - s * (head[1] + head[3]) / 2
        if body and max_top is not None and s * body[3] + oy > max_top:
            oy -= s * body[3] + oy - max_top
    adj = norm_adjust(adjust)
    if adj:
        # 以自动摆好后的头部中心为原点缩放，再平移（Q 版限高照旧先做，用户再在它基础上调）
        if head and head[3] > head[1]:
            hx, hy = s * (head[0] + head[2]) / 2 + ox, s * (head[1] + head[3]) / 2 + oy
        else:
            hx, hy = cx, cy
        k = adj['s']
        s, ox, oy = s * k, hx + k * (ox - hx) + adj['x'] * hh, hy + k * (oy - hy) + adj['y'] * hh
    return s, ox, oy


# 一代「进化后立绘」（2026-12-08 圣辉女剑士在一代里有两套立绘，进化后头盔面罩是抬起来的；
# 现在换进二代后，进化后还是进化前的样子）。一代 is_evolve_skin=1 的主战者（数据包里只有 3917）骨骼里另有一整套
# 进化后动作 z_idle、z_damage……，一代客户端进化后改播 z_ 那套。二代游戏没有「进化后换动作/换皮肤」的机制
# （LeaderSkinSpineObject 写死播 00_idle 等名字，只在加载时按语言 SetSkin），而 Spine 切动作时上一个动作关键帧过的插槽
# 会回到初始姿势，靠「插槽保持上一个状态」也留不住。做法：
# ① 生成时给每个二代动作 N 再生成一份进化后版本 N + EVOLVED_SUFFIX（用一代 z_ 动作），并加一个同名的空皮肤当登记；
# ② 游戏代码补丁（hotfix._zevo_bodies，国服才有）改 LeaderSkinSpineObject.PlayAnimationMix：当前正在播的动作名含
#    「10_extra」（刚进化）或已经是进化后版本时，要播的 N 换成 N + EVOLVED_SUFFIX（骨骼里登记了这个皮肤才换）。
# 状态就存在「当前动作名」里，一局里进化过一次之后一直是进化后的样子；别的主战者骨骼里没有登记，行为完全不变。
# 后缀必须是游戏代码里现成的字符串常量（补丁加不了新字符串）：'_evol'。
EVOLVED_SUFFIX = '_evol'


def evolved_base(name):
    """进化后版本的动作名 → 原来的二代动作名；不是进化后版本返回 None。"""
    return name[:-len(EVOLVED_SUFFIX)] if name and name.endswith(EVOLVED_SUFFIX) else None


def has_evolved_look(leader):
    """一代主战者有没有「进化后立绘」（台词表里的 is_evolve_skin）。只是元数据判断，骨骼里没有 z_idle 时生成照旧。"""
    return str(((leader or {}).get('battle') or {}).get('is_evolve_skin') or '').strip() == '1'


def add_evolved_variants(d, src, out, src_of):
    """给战斗模型的每个二代动作（进化 10_extra_* 除外）加进化后版本（见上面 EVOLVED_SUFFIX 的说明）。
    src：一代全部动作；out：已按二代名字准备好的动作（原地加）；src_of：二代名 → 用的一代动作名。
    一代没有 z_idle 就什么都不做（返回 0），生成结果和以前完全一样。
    进化动作 10_extra_*：一开始就是进化后样子的（圣辉女剑士 extra_1_b/c）不用另做；一开始是进化前样子的（extra_1_a，
    面罩先放下再抬起）另做一份进化后版本，借同一侧下一个「一开始就是进化后样子」的进化动作——游戏按「第几次进化 % 3」
    挑 10_extra_a1~a3（反编译 EvolveVfx.Run：ManualEvoCount % 3 + 1，SkinType==3 的皮肤每次都是 a1），
    第 4 次（或豪华皮肤第 2 次起）进化又播 a1，不换的话面罩会先放下再抬起，闪回进化前的样子（2026-12-08）。"""
    if 'z_idle' not in src:
        return 0
    root = d['bones'][0]['name']
    setup = {s['name']: s.get('attachment') for s in d.get('slots') or []}

    def first(an):                        # 一代动作 0 秒时各插槽显示的图
        f = dict(setup)
        for sn, tl in ((src.get(an) or {}).get('slots') or {}).items():
            k = _first_frame((tl or {}).get('attachment'))
            if k is not None:
                f[sn] = k.get('name')
        return f
    f_pre, f_post = first('idle'), first('z_idle')
    diff = [sn for sn in setup if f_pre.get(sn) != f_post.get(sn)]     # 进化前后待机首帧不一样的插槽（面罩、眼睛）

    def starts_evolved(an):
        f = first(an)
        return sum(f.get(x) == f_post.get(x) for x in diff) > sum(f.get(x) == f_pre.get(x) for x in diff)
    added = []
    for n in list(out):
        a = src_of.get(n)
        if not a or evolved_base(n) is not None:
            continue                      # 空动作不管
        if n.startswith('10_extra'):
            m = re.match(r'^10_extra_([ab])(\d+)$', n)
            if not m or 'idle' not in src or not diff or starts_evolved(a):
                continue
            k = int(m.group(2))
            sib = sorted((x for x in out if re.match(rf'^10_extra_{m.group(1)}\d+$', x) and x != n and src_of.get(x)),
                         key=lambda x: (int(x[10:]) - k) % 100)                 # 同一侧、编号往后数
            alt = next((src_of[x] for x in sib if starts_evolved(src_of[x])), None)
            if alt:
                out[n + EVOLVED_SUFFIX] = src[alt]
                src_of[n + EVOLVED_SUFFIX] = alt          # merge_bg 按它并一代背景
                added.append(n + EVOLVED_SUFFIX)
            continue
        z = 'z_' + a if 'z_' + a in src else 'z_idle'     # 一代没有进化后版本的动作用进化后待机顶上，不露出进化前的样子
        za = src[z]
        if a != 'idle' and n.lower().endswith('_loop'):
            za = lose_then_idle(za, src.get('z_idle') or src.get('idle'), root)   # 和普通版本一样：表演完接待机叠加
        out[n + EVOLVED_SUFFIX] = za
        added.append(n + EVOLVED_SUFFIX)
    have = {s.get('name') for s in d.get('skins') or []}
    d.setdefault('skins', []).extend({'name': n, 'attachments': {}} for n in added if n not in have)
    return len(added)


def build_skeleton(sv1_json, head, kind, wb_anims, skins=('JP', 'US'), body=None, max_top=None, emote=None, bg=None,
                   adjust=None, anim_map=None):
    """一代 3.8 骨骼 → 摆放到二代位置、动作按二代名字准备好的 4.2 骨骼（dict）。
    head：一代待机首帧的头部框 [x0, y0, x1, y1]（打包时算好的）；kind：'class' 或 'vs'；wb_anims：目标骨骼的全部动作名。
    body + max_top：全身框的顶（耳朵、头发）摆放后不能高过 max_top，高了整体往下挪（Q 版在匹配界面用）。
    adjust：用户的位置调整 {'x','y','s'}（见 place_params），None = 不调整。"""
    raw = sv1_json if isinstance(sv1_json, dict) else json.loads(sv1_json)
    animations = raw.get('animations', {})
    have = set(animations)
    src_of = {}
    for n in wb_anims:
        a = (anim_map or {}).get(n)
        # 先按完整名单确定 Mod 自定义映射、表情和回退动作，不能拿裁过的名单重新匹配。
        src_of[n] = a if a in have else anim_source(n, have, emote)
    # 入场立绘通常只用待机。复制、换算曲线和缩放之前就去掉不用的动作。
    # 结算循环还要叠加待机；带进化后形态的战斗模型要查找其它动作，保留整套。
    if kind == 'vs' or 'z_idle' not in have:
        needed = set(src_of.values())
        if kind == 'class' or any(n.lower().endswith('_loop') for n in src_of):
            needed.add('idle')
        if not have.issubset(needed):
            raw = dict(raw, animations={k: v for k, v in animations.items() if k in needed})
    d = convert_skeleton(raw, skins)
    hide_background(d, keep_bg=kind == 'class')
    s, ox, oy = place_params(head, kind, body, max_top, adjust)
    # 缩放直接乘进数值（和 Spine 运行库读 JSON 时的 scale 一样）：不能靠外层骨骼的缩放，
    # 设了「不继承缩放」的骨骼（比如乌萨奇的脸）会无视它，脸就比身体大一倍、把身体挡住。
    scale_skeleton(d, s)
    # 平移加在根骨骼上：位移动作是在初始位置上叠加的，根骨骼有动作也不影响
    root = d['bones'][0]
    root['x'] = round(root.get('x', 0) + ox, 3)
    root['y'] = round(root.get('y', 0) + oy, 3)
    if kind == 'vs':
        add_vs_clip(d)
    src = d['animations']
    out = {}
    for n, a in src_of.items():
        out[n] = src[a] if a else {}
        if a and a != 'idle' and n.lower().endswith('_loop'):
            # 结算的 12_result_lose_loop 二代是循环播放的；一代的失败动作是一段完整的表演，循环起来就是一遍遍重做
            # （2026-12-01 现象：结算会循环播放战败动画）→ 播一遍，之后在最后的姿势上叠加待机动作
            # （2026-12-10：只停在最后一帧，结算界面里人物不动，用户觉得卡住了）
            out[n] = lose_then_idle(src[a], src.get('idle'), d['bones'][0]['name'])
    if kind == 'class':
        add_evolved_variants(d, src, out, src_of)        # 一代「进化后立绘」（2026-12-08，只有带 z_ 动作的主战者）
    # 结算动作首尾接上待机第一帧（游戏切结算是硬切，一代表演首尾对不上待机会跳一下，2026-12-10）
    for n_ in list(out):
        evo = n_.endswith(EVOLVED_SUFFIX)
        b_ = n_[:-len(EVOLVED_SUFFIX)] if evo else n_
        if b_ in RESULT_BRIDGE and out[n_] and src_of.get(b_) not in (None, 'idle'):
            idl = out.get('00_idle' + EVOLVED_SUFFIX) if evo else None
            out[n_] = bridge_to_idle(out[n_], idl or out.get('00_idle'), d.get('slots'))
    if kind == 'class' and 'idle' in src:
        d['_opp_lock'] = steady_opponent_evolve(d, out, src['idle'])
        d['_opp_tail'] = opp_tail_info(d, out)          # 要在并进背景、特效之前记（它们不算人物）
    d['animations'] = out
    d['_place'] = (s, ox, oy)
    if bg is not None and kind == 'class':
        # 一代背景骨骼（神殿等）：只在二代进化动作里显示（bg = 3.8 骨骼 dict）
        d['_bg_slots'] = merge_bg(d, bg, s, ox, oy, src_of)
    return d


HOLD_SECONDS = 3600.0


def hold_end(anim, root_bone, total=HOLD_SECONDS):
    """把动作拉长到 total 秒：正常播完后各时间轴停在最后一个关键帧（Spine 过了最后一帧就保持它），
    循环播放时也要 total 秒后才会重来。做法是给根骨骼的旋转时间轴在 total 处补一个和最后一帧相同的关键帧。"""
    if _anim_duration(anim) >= total:
        return anim
    bt = anim.setdefault('bones', {}).setdefault(root_bone, {})
    rot = bt.get('rotate')
    if rot:
        last = rot[-1]
        last.pop('curve', None)                 # 最后一帧到补的那一帧之间数值不变，用直线
        rot.append({k: v for k, v in last.items() if k != 'time'} | {'time': total})
    else:
        bt['rotate'] = [{'time': 0, 'value': 0}, {'time': total, 'value': 0}]
    return anim


LOSE_IDLE_SECONDS = 60.0     # 失败表演后叠加待机动作，拉到这么长才循环（结算界面一般停不了这么久；90 秒时骨骼多 260KB～1.3MB）
_ADD_TL = {'rotate': ('value',), 'translate': ('x', 'y'), 'translatex': ('value',), 'translatey': ('value',),
           'shear': ('x', 'y'), 'shearx': ('value',), 'sheary': ('value',)}
_MUL_TL = {'scale': ('x', 'y'), 'scalex': ('value',), 'scaley': ('value',)}


def lose_then_idle(neg, idle, root_bone, total=LOSE_IDLE_SECONDS):
    """结算失败循环（12_result_lose_loop）：一代的失败表演原样播一遍，之后停在最后的姿势上、叠加待机动作的骨骼变化
    （呼吸、头发、衣摆），重复到 total 秒左右才循环。2026-12-10 一代主战者的结算动画仍会卡住——
    以前用 hold_end 停在最后一帧，结算界面里人物一动不动，像卡住了；二代原版这里是 6～13 秒一轮、一直在动的循环。
    叠加：旋转/位移/错切 = 失败末值 + (待机(t) − 待机(0))，缩放按比例；曲线控制点的时间跟着平移、数值同样换算。
    插槽（眨眼换图、颜色）、网格形变、绘制顺序、约束不叠加，保持失败表演最后的样子（表情不被待机的眼睛盖掉）。
    待机太短/没有、或表演本身已经很长时，退回 hold_end。neg、idle 都不改（可能和别的动作名共用同一个 dict）。"""
    tn = _anim_duration(neg)
    ti = _anim_duration(idle) if idle else 0.0
    if not idle or ti < 0.5 or tn >= total - ti:
        return hold_end(_jcopy(neg), root_bone)
    reps = max(1, int(math.ceil((total - tn) / ti)))
    end = round(tn + reps * ti, 5)
    out = _jcopy(neg)
    obones = out.setdefault('bones', {})
    for bone, tls in (idle.get('bones') or {}).items():
        for tl, keys in (tls or {}).items():
            names = _ADD_TL.get(tl) or _MUL_TL.get(tl)
            if not names or not keys:
                continue
            mul = tl in _MUL_TL
            dflt = 1.0 if mul else 0.0
            ob = obones.setdefault(bone, {})
            cur = ob.get(tl)
            if cur:
                base = [float(cur[-1].get(nm, dflt)) for nm in names]
            else:
                # 失败表演不动这根骨骼（播放时就是初始姿势）：从初始值开始
                base = [dflt] * len(names)
                cur = ob[tl] = [dict({'time': 0}, **{nm: dflt for nm in names})]
            f0 = keys[0]
            i0 = ([float(f0.get(nm, dflt)) for nm in names] if float(f0.get('time', 0)) <= 1e-6
                  else [dflt] * len(names))

            def conv(v, j, base=base, i0=i0, mul=mul):
                if mul:
                    return base[j] * v / i0[j] if abs(i0[j]) > 1e-6 else base[j]
                return base[j] + (v - i0[j])
            cur[-1].pop('curve', None)              # 最后一帧到呼吸段开头数值不变，用直线
            if float(cur[-1].get('time', 0)) < tn - 1e-6:
                cur.append(dict({'time': round(tn, 5)}, **{nm: base[j] for j, nm in enumerate(names)}))
            for r in range(reps):
                off = tn + r * ti
                for f in keys:
                    t = round(off + float(f.get('time', 0)), 5)
                    nf = {'time': t}
                    for j, nm in enumerate(names):
                        nf[nm] = round(conv(float(f.get(nm, dflt)), j), 5)
                    c = f.get('curve')
                    if isinstance(c, list) and len(c) >= 4 * len(names):
                        c = list(c)
                        for j in range(len(names)):
                            c[4 * j] = round(c[4 * j] + off, 5)
                            c[4 * j + 2] = round(c[4 * j + 2] + off, 5)
                            c[4 * j + 1] = round(conv(c[4 * j + 1], j), 5)
                            c[4 * j + 3] = round(conv(c[4 * j + 3], j), 5)
                        nf['curve'] = c
                    elif c == 'stepped':
                        nf['curve'] = c
                    if abs(float(cur[-1].get('time', 0)) - t) < 1e-6:
                        cur[-1] = nf                # 同一时刻（上一轮的末帧 = 这一轮的首帧）只留一帧
                    else:
                        cur.append(nf)
            cur[-1].pop('curve', None)
    return hold_end(out, root_bone, total=end)


RESULT_BRIDGE = ('11_result_win', '12_result_lose_loop')
RESULT_BRIDGE_SECONDS = 0.35          # 有的一代胜利表演第一帧和待机差几百像素，0.25 秒过渡像甩过去


def _anim_timelines(a):
    """动作里所有时间轴（关键帧列表）。"""
    for k, v in a.items():
        if k in ('bones', 'slots', 'path', 'physics') and isinstance(v, dict):
            for x in v.values():
                if isinstance(x, dict):
                    for keys in x.values():
                        if isinstance(keys, list):
                            yield keys
                elif isinstance(x, list):
                    yield x
        elif k in ('ik', 'transform') and isinstance(v, dict):
            for keys in v.values():
                if isinstance(keys, list):
                    yield keys
        elif k in ('attachments', 'deform') and isinstance(v, dict):
            for sk in v.values():
                for sl in (sk or {}).values():
                    for at in (sl or {}).values():
                        if isinstance(at, dict):
                            for keys in at.values():
                                if isinstance(keys, list):
                                    yield keys
                        elif isinstance(at, list):
                            yield at
        elif k in ('drawOrder', 'draworder', 'events') and isinstance(v, list):
            yield v


def _first0(keys):
    """时间轴在 0 秒的那一帧（没有就 None）。"""
    return keys[0] if keys and float(keys[0].get('time', 0)) <= 1e-6 else None


def bridge_to_idle(anim, idle, slots, d=RESULT_BRIDGE_SECONDS):
    """结算动作（11_result_win、12_result_lose_loop）首尾接上待机第一帧的姿势（2026-12-10：一代主战者的结算
    要和二代一样连贯，不卡动画）。游戏切结算动作是硬切（PlayResultMotion/PlayWinLoopMotion 过渡时间传 0）：
    二代的结算动作首尾本来就是待机姿势，切换看不出来；一代的胜利/失败表演首尾和待机对不上，切进结算、胜利表演播完
    切到胜利循环（= 待机）时人物会跳一下（12-09 采样：骨骼差 26～32 像素、表情图直接换掉）。
    做法：整个动作往后挪 d 秒，开头 d 秒从待机第一帧过渡到表演第一帧，结尾再用 d 秒过渡回待机第一帧。
    这样进入时和二代一样只差「待机当前时刻和第一帧」那一点，胜利表演接胜利循环、失败循环回到开头都对得上。
    骨骼数值、插槽颜色、网格形变插值；换图在过渡中点切换；绘制顺序在开头/结尾切；事件、约束只跟着挪。
    anim、idle 都不改（可能和别的动作名共用同一个 dict）。"""
    if not anim or not idle:
        return anim
    out = _jcopy(anim)
    setup_att = {s_.get('name'): s_.get('attachment') for s_ in slots or [] if s_.get('name')}
    setup_col = {s_.get('name'): s_.get('color', 'ffffffff') for s_ in slots or [] if s_.get('name')}
    work = []          # (时间轴列表, 待机第一帧的值 {键: 值}, 换图?)

    def ensure(container, key, default_frame):
        cur = container.get(key)
        if not cur:
            cur = container[key] = [dict(default_frame, time=0)]
        elif float(cur[0].get('time', 0)) > 1e-6:
            cur.insert(0, dict(default_frame, time=0))     # 第一帧之前 Spine 用初始值，补成显式的一帧，挪动后语义不变
        return cur
    # 骨骼
    ob = out.setdefault('bones', {})
    ib = idle.get('bones') or {}
    for bone in set(ob) | set(ib):
        for tl in set((ob.get(bone) or {})) | set((ib.get(bone) or {})):
            names = _ADD_TL.get(tl) or _MUL_TL.get(tl)
            if not names:
                continue
            dflt = 1.0 if tl in _MUL_TL else 0.0
            f0 = _first0((ib.get(bone) or {}).get(tl) or [])
            v0 = {nm: float(f0.get(nm, dflt)) if f0 else dflt for nm in names}
            cur = ensure(ob.setdefault(bone, {}), tl, {nm: dflt for nm in names})
            work.append((cur, v0, False))
    # 插槽：换图、颜色
    os_ = out.setdefault('slots', {})
    is_ = idle.get('slots') or {}
    for slot in set(os_) | set(is_):
        o_tl, i_tl = os_.get(slot) or {}, is_.get(slot) or {}
        if 'attachment' in o_tl or 'attachment' in i_tl:
            f0 = _first0(i_tl.get('attachment') or [])
            a0 = f0.get('name') if f0 else setup_att.get(slot)
            cur = ensure(os_.setdefault(slot, {}), 'attachment', {'name': setup_att.get(slot)})
            work.append((cur, {'name': a0}, True))
        if 'rgba' in o_tl or 'rgba' in i_tl:
            f0 = _first0(i_tl.get('rgba') or [])
            c0 = f0.get('color', 'ffffffff') if f0 else setup_col.get(slot, 'ffffffff')
            cur = ensure(os_.setdefault(slot, {}), 'rgba', {'color': setup_col.get(slot, 'ffffffff')})
            work.append((cur, {'color': c0}, False))
    # 网格形变
    oa = out.setdefault('attachments', {})
    ia = idle.get('attachments') or {}
    for sk in set(oa) | set(ia):
        for sl in set(oa.get(sk) or {}) | set(ia.get(sk) or {}):
            for at in set((oa.get(sk) or {}).get(sl) or {}) | set((ia.get(sk) or {}).get(sl) or {}):
                o_at = ((oa.get(sk) or {}).get(sl) or {}).get(at)
                i_at = ((ia.get(sk) or {}).get(sl) or {}).get(at)
                if not (isinstance(o_at, (dict, type(None))) and isinstance(i_at, (dict, type(None)))):
                    continue
                if 'deform' not in (o_at or {}) and 'deform' not in (i_at or {}):
                    continue
                f0 = _first0((i_at or {}).get('deform') or [])
                v0 = {k: _jcopy(v) for k, v in (f0 or {}).items() if k in ('offset', 'vertices')}
                holder = oa.setdefault(sk, {}).setdefault(sl, {}).setdefault(at, {})
                cur = ensure(holder, 'deform', {})
                work.append((cur, v0, 'deform'))
    # 绘制顺序
    i_do = _first0(idle.get('drawOrder') or [])
    if out.get('drawOrder') or i_do:
        if not out.get('drawOrder'):
            out['drawOrder'] = [{'time': 0}]
        elif float(out['drawOrder'][0].get('time', 0)) > 1e-6:
            out['drawOrder'].insert(0, {'time': 0})
        work.append((out['drawOrder'], {'offsets': _jcopy(i_do['offsets'])} if i_do and i_do.get('offsets') else {},
                     'order'))
    # 整体往后挪 d 秒
    for keys in _anim_timelines(out):
        for k in keys:
            k['time'] = round(float(k.get('time', 0)) + d, 5)
            c = k.get('curve')
            if isinstance(c, list):
                for i in range(0, len(c) - 3, 4):
                    c[i] = round(c[i] + d, 5)
                    c[i + 2] = round(c[i + 2] + d, 5)
    T = _anim_duration(out)
    te = round(T + d, 5)
    for cur, v0, kind in work:
        first = cur[0]                                  # 挪动后在 d 秒的表演第一帧
        if kind is True:                                # 换图：过渡中点切换
            cur.insert(0, dict(v0, time=0))
            cur.insert(1, {k: v for k, v in first.items() if k != 'curve'} | {'time': round(d / 2, 5)})
        else:                                           # 数值 / 形变 / 绘制顺序：从待机第一帧过渡（线性）
            cur.insert(0, dict(v0, time=0))
        last = cur[-1]
        last.pop('curve', None)
        if float(last.get('time', 0)) < T - 1e-6:
            cur.append({k: v for k, v in last.items() if k != 'curve'} | {'time': T})
        cur.append(dict(_jcopy(v0), time=round(T + d / 2, 5) if kind is True else te))
    return out                                          # 数值时间轴都在 te 有一帧，时长就是 te


def _scale_vertices(att, s):
    """网格/路径/包围盒/裁剪的顶点坐标乘 s（加权顶点只乘 x、y，骨骼序号和权重不动）。"""
    t = att.get('type', 'region')
    v = att.get('vertices')
    if not v:
        return
    n = len(att.get('uvs', [])) // 2 if t == 'mesh' else att.get('vertexCount', 0)
    if len(v) == n * 2:
        att['vertices'] = [x * s for x in v]
        return
    out, i = [], 0
    while i < len(v):
        c = int(v[i])
        out.append(c)
        for j in range(c):
            b, x, y, w = v[i + 1 + j * 4: i + 5 + j * 4]
            out += [b, x * s, y * s, w]
        i += 1 + c * 4
    att['vertices'] = out


def _scale_curve(nk, s, channels, nch):
    """4.x 贝塞尔 [cx1, cy1, cx2, cy2]×通道：channels 里这些通道的数值（cy）乘 s。"""
    c = nk.get('curve')
    if not isinstance(c, list):
        return
    for ch in channels:
        if ch < nch and len(c) >= ch * 4 + 4:
            c[ch * 4 + 1] *= s
            c[ch * 4 + 3] *= s


def scale_skeleton(d, s):
    """4.2 骨骼 JSON 里所有长度类数值乘 s，等同 Spine 运行库读 JSON 时设 scale（SkeletonJson.scale）。"""
    if abs(s - 1) < 1e-9:
        return
    # 同一个对象只乘一次：一代一个动作常对应好几个二代动作（受伤 01_damage_1～5、00_idle 和 11_result_win_loop……），
    # 生成时这些名字指向同一个动作对象（进化后版本、动作表也会共用附件和关键帧）。按名字逐个乘会把共用的动作乘好几遍
    # ——只在骨骼要二次换算（refit_to_chain，比如放在怀旧巴巴洛丝 100012 上，×1.875）时才露出来：受伤动作被乘了 5 遍，
    # 2.5D 转脸的眼睛、帽子、头发各自跑开（2026-12-08 一代巴巴洛丝受击时会扭曲）
    seen = set()

    def once(o):
        if id(o) in seen:
            return False
        seen.add(id(o))
        return True
    sk = d.get('skeleton', {})
    for k in ('x', 'y', 'width', 'height'):
        if k in sk:
            sk[k] *= s
    for b in d.get('bones', []):
        for k in ('x', 'y', 'length'):
            if k in b:
                b[k] *= s
    for c in d.get('ik', []):
        if 'softness' in c:
            c['softness'] *= s
    for c in d.get('transform', []):
        for k in ('x', 'y'):
            if k in c:
                c[k] *= s
    path_modes = {}
    for c in d.get('path', []):
        pm, sm = c.get('positionMode', 'percent'), c.get('spacingMode', 'length')
        path_modes[c['name']] = (pm == 'fixed', sm in ('length', 'fixed'))
        if pm == 'fixed' and 'position' in c:
            c['position'] *= s
        if sm in ('length', 'fixed') and 'spacing' in c:
            c['spacing'] *= s
    for skin in d.get('skins', []):
        for slot in skin.get('attachments', {}).values():
            for att in slot.values():
                if not once(att):
                    continue
                t = att.get('type', 'region')
                if t in ('region', 'point'):
                    for k in ('x', 'y'):
                        if k in att:
                            att[k] *= s
                if t in ('region', 'mesh', 'linkedmesh'):
                    for k in ('width', 'height'):
                        if k in att:
                            att[k] *= s
                if t in ('mesh', 'path', 'boundingbox', 'clipping'):
                    _scale_vertices(att, s)
                if t == 'path' and 'lengths' in att:
                    att['lengths'] = [x * s for x in att['lengths']]
    for a in d.get('animations', {}).values():
        if not once(a):
            continue
        for b in a.get('bones', {}).values():
            for nk in b.get('translate', []):
                if not once(nk):
                    continue
                for k in ('x', 'y'):
                    if k in nk:
                        nk[k] *= s
                _scale_curve(nk, s, (0, 1), 2)
        for keys in a.get('ik', {}).values():
            for nk in keys:
                if not once(nk):
                    continue
                if 'softness' in nk:
                    nk['softness'] *= s
                _scale_curve(nk, s, (1,), 2)
        for pn, tls in a.get('path', {}).items():
            fixed_pos, len_spacing = path_modes.get(pn, (False, True))
            for tn, on in (('position', fixed_pos), ('spacing', len_spacing)):
                if not on:
                    continue
                for nk in tls.get(tn, []):
                    if not once(nk):
                        continue
                    if 'value' in nk:
                        nk['value'] *= s
                    _scale_curve(nk, s, (0,), 1)
        for slots in a.get('attachments', {}).values():
            for atts in slots.values():
                for tl in atts.values():
                    for nk in tl.get('deform', []):
                        if not once(nk):
                            continue
                        if 'vertices' in nk:
                            nk['vertices'] = [x * s for x in nk['vertices']]


# 背景、编辑参考线：一代有些主战者（尤其联动的）骨骼里自带整片背景（草地、天空、船……）。
# 战斗模型保留背景：二代的战斗头像框会按框的形状裁掉模型，背景正好铺满框内，和一代一样（用户要的效果）；
# 匹配界面的立绘没有框，背景会盖住整个画面，要隐藏。编辑用的参考线（_guide）两边都隐藏。
_BG_RE = re.compile(r'(^|[/_\s-])(bg|back_?ground|haikei|ground|field)(?=$|[/_\s\d-])', re.I)
_GUIDE_RE = re.compile(r'(^|/)_?guide', re.I)
_HEAD_RE = re.compile(r'^(head|face)(_|\d|$)', re.I)


def hide_background(d, keep_bg=False):
    """隐藏背景类插槽：去掉它们的图片附件（区域/网格），删掉对应的形变动作。返回隐藏了几个插槽。
    keep_bg：只隐藏编辑参考线，背景留着。头部所在骨骼链上的骨骼不算背景（防止整个人被当成背景）。"""
    pat = _GUIDE_RE if keep_bg else re.compile(f'{_BG_RE.pattern}|{_GUIDE_RE.pattern}', re.I)
    parent = {b['name']: b.get('parent') for b in d.get('bones', [])}

    def chain(b):
        seen = set()
        while b and b not in seen:
            seen.add(b)
            yield b
            b = parent.get(b)
    protect = set()
    for s in d.get('slots', []):
        if _HEAD_RE.search(s['name']) or _HEAD_RE.search(s.get('bone', '')):
            protect.update(chain(s.get('bone')))
    hidden = set()
    for s in d.get('slots', []):
        if _HEAD_RE.search(s['name']):
            continue
        if pat.search(s['name']) or any(pat.search(b) for b in chain(s.get('bone')) if b not in protect):
            hidden.add(s['name'])
    if not hidden:
        return 0
    removed = {}                                   # 插槽 → 删掉的附件名
    for skin in d.get('skins', []):
        atts = skin.get('attachments', {})
        for sn in hidden & set(atts):
            for an in list(atts[sn]):
                if atts[sn][an].get('type', 'region') in ('region', 'mesh', 'linkedmesh'):
                    del atts[sn][an]
                    removed.setdefault(sn, set()).add(an)
            if not atts[sn]:
                del atts[sn]
    for s in d.get('slots', []):
        if s['name'] in hidden:
            s.pop('attachment', None)
    for a in d.get('animations', {}).values():
        for slots in a.get('attachments', {}).values():
            for sn in list(slots):
                if sn in removed:
                    for an in list(slots[sn]):
                        if an in removed[sn]:
                            del slots[sn][an]
                    if not slots[sn]:
                        del slots[sn]
    return len(hidden)


# 骨骼待机首帧里的脸框（classic_face.py 画出来用 thumb 找的）→ 等效的头部框。按 246 位头部框正常的主战者统计：
# 头部框中心 ≈ 脸框中心往上 0.25 个脸框高，头部框高 ≈ 脸框高。这样摆放参数（FRAMES）不用重新标定，
# 头部框算错的（1302 拉姆只框到眼睛、1530/1906 只框到一小块、2003 被画面外的备用脸撑宽）按脸摆就对了。
FACE_HEAD = (0.0, 0.25, 0.98)
FACE_MIN_SCORE = 0.7      # 相关度低于这个不信（多半框到了别处）
FACE_MAX_RATIO = 2.5      # 原头部框比脸框大这么多倍以上：多半是脸框框小了（2005 只框到嘴、3204 的龙框到胸口）
# 例外：脸框贴着头部框顶部（脸顶离头部框顶不到这么多个脸高），是头部框被垂下来的长发撑大了，脸框是对的
# （2026-12-07 1602 蒂欧涅：头部框连长发高 580、脸框 162，按头部框中心摆，脸被推出头像框，框里只剩身体）
FACE_TOP_GAP = 0.6


def face_head(face, head=None):
    """骨骼脸框 [x0, y0, x1, y1, 相关度]（y 向上）→ 等效头部框；脸框不可信返回 None。"""
    if not face or len(face) < 5 or face[4] < FACE_MIN_SCORE or face[3] <= face[1]:
        return None
    h = face[3] - face[1]
    if head and head[3] > head[1] and (head[3] - head[1]) / h > FACE_MAX_RATIO:
        at_top = (head[3] - face[3]) <= FACE_TOP_GAP * h and head[0] <= (face[0] + face[2]) / 2 <= head[2]
        if not at_top:
            return None
    dx, dy, k = FACE_HEAD
    cx, cy, hh = (face[0] + face[2]) / 2 + dx * h, (face[1] + face[3]) / 2 + dy * h, k * h
    w = (face[2] - face[0]) * k
    return [round(cx - w / 2, 1), round(cy - hh / 2, 1), round(cx + w / 2, 1), round(cy + hh / 2, 1)]


def placement_head(leader, pack):
    """摆放用的头部框。打包时算的头部框可能把帽子、头饰、长发也算进去，人会被缩得太小：
    立绘里人物有正常身高的（不是 Q 版、小动物），头高最多按全身的 0.2 算。"""
    f = leader.get('frame') or {}
    head, body = f.get('head'), f.get('body')
    fh = face_head(f.get('face'), head)
    if fh and not is_chibi(leader, pack):
        return fh
    if not head or head[3] <= head[1] or not body or body[3] <= body[1]:
        return head
    cap = 0.2 * (body[3] - body[1])
    if not is_chibi(leader, pack) and head[3] - head[1] > cap:
        cy = (head[1] + head[3]) / 2
        return [head[0], cy - cap / 2, head[2], cy + cap / 2]
    return head


FULL_FIGURE = 680     # 一代立绘（1024×1024）里人物高过这个就算正常身高；Q 版、小动物明显更矮
VS_TOP = 950          # 匹配界面立绘（vs_*）：Q 版的头顶（耳朵）不高过这里，否则顶出画面（画面上沿约 1030）


def figure_height(leader, pack):
    """一代全身立绘（1024×1024）里人物的高度（像素），读不了返回 0。"""
    key = ('figure', leader['id'])
    cache = getattr(pack, '_figure', None)
    if cache is None:
        cache = pack._figure = {}
    if key not in cache:
        try:
            im = pack.image(leader['files']['base'])
            x0, y0, x1, y1 = _alpha_box(im)
            cache[key] = (y1 - y0) * 1024 / im.height        # 按 1024 高换算（高清数据包的立绘超分到了 2048）
        except (MemoryError, OSError):
            raise                                            # 一时读不了：记成 0 的话，后面都会当成不是 Q 版来摆
        except Exception:
            cache[key] = 0
    return cache[key]


def is_chibi(leader, pack):
    """Q 版、小动物：立绘里人物明显比正常人矮（乌萨奇 478、大耳狗 338，正常人 820～900）。"""
    return 0 < figure_height(leader, pack) < FULL_FIGURE


# 跨模块的名字放在最后导入：子模块互相调用，此时本模块的函数都已定义，循环导入不会出错
from .spine42 import (convert_skeleton)  # noqa: E402
from .opp_evolve import (_first_frame, opp_tail_info, steady_opponent_evolve)  # noqa: E402
from .pack import (add_vs_clip)  # noqa: E402
from .paint import (_alpha_box)  # noqa: E402
from .fx import (_anim_duration, merge_bg)  # noqa: E402
from .voice import (VOICE_MAP)  # noqa: E402
