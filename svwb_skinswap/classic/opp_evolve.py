"""一代主战者：对手进化：人物藏起和显示的衔接、进化结束后回到待机的过渡。

2026-12-26 从convert.py 拆出来（纯搬家，函数体没改）。跨模块的名字在文件末尾导入，见 __init__.py 的说明。"""
import math

from ._base import (_jcopy)


# 对手进化（10_extra_b*）在对手头像框里播放（游戏原版：对手主战者不出框）。一代豪华皮肤的进化动作（extra_1_a/b/c）
# 是一代全屏进化演出，最外层几根骨骼带「运镜」：整个人往上推上千、甩到画面外、放大两倍（露米欧儿 ALL 平移
# (4079, 1096)、ALL_body_rotate 放大 2.1 倍）。自己进化出框全屏没问题，放在对手头像框里就只剩一截身体或空框
# （2026-12-07 现象：对手的进化动画看不到人像）。对手那几个动作里把头部往上、带着几乎整个人的骨骼换成
# 待机动作的时间轴，头部就一直在待机时框中心的位置（以头部为正中心播放），手臂、头发、表情照常播进化动作。
OPP_EVO_LOCK_SHARE = 0.95       # 带着人物根下几乎全部插槽的头部上级骨骼才算「整体运镜」，躯干、脖子这类局部骨骼不锁
SWAP_WINDOW = 0.034             # 藏起和显示相差 1 帧（30 帧/秒）以内算同一时刻
SWAP_SHARE = 0.5                # 同时显示出来的人物部件 ≥ 藏起来的一半 → 换身体，不是特写
EMPTY_SHARE = 0.35              # 藏起来以后人物部件剩不到这么多才算「框里空了」（璐米欧儿特写剩 2%；璐契儿 3328 剩 49%，
                                # 剩下的本身就是完整的一个人，按一半算会误判成特写，把藏起的那套也保持住 → 两层）
REAPPEAR_SHARE = 0.3           # 保持段里又新显示出这么多（相对藏之前的人物部件数）→ 人物回来了，停止保持


def _first_frame(tl):
    return tl[0] if tl and float(tl[0].get('time', 0) or 0) == 0 else None


def _bridge_body_hidden(asl, body_slots, setup_att, dur, idle_vis=None, person_extra=None, head_slots=()):
    """进化特写段：一代豪华进化会在同一时刻把人物的部件全部切成「无图片」（换成全屏特写），对手头像框里就只剩背景。
    找出这种「大量人物部件同时被藏起来」的时间段，段内这些部件保持藏起来之前的图片。眨眼、换表情这类零散切换不动。
    只管动作中间开始的段：0 秒那一批是「这套动作不用的另一套部件」（另一版尾巴、手臂），最后一刻是收尾，
    保持它们会和正在用的部件叠成重影（露米欧儿 0 秒藏 115 个、1.9 秒特写藏 113 个、3.667 秒收尾藏 81 个）。
    asl：动作的 slots（原地改）；body_slots：人物根下的插槽名；setup_att：插槽 → 初始图片；dur：动作时长。
    返回保持显示的插槽数。"""
    def tm(k):
        return round(float(k.get('time', 0) or 0), 4)
    off_t = {}
    times = set()
    for sn in body_slots:
        for k in (asl.get(sn) or {}).get('attachment') or []:
            times.add(tm(k))
            if k.get('name') is None:
                off_t[tm(k)] = off_t.get(tm(k), 0) + 1
    times = sorted(times)
    need = max(3, 0.3 * len(body_slots))

    # 数「框里还有多少人物」时，人物根外面、待机时显示的部件也算（巴妮 2602、贞德 3307：进化时换上的那套身体挂在
    # 人物根外面，只数人物根下面会以为框空了，把原来那套也保持住 → 两层）；真正保持的仍然只有人物根下的部件
    person = list(dict.fromkeys(list(body_slots) + sorted(person_extra if person_extra is not None else (idle_vis or ()))))
    body_set = set(body_slots)

    def shown(t, strict=False):
        """t 时刻显示着的人物部件（strict：只算 t 之前的关键帧，即「刚要藏起来之前」）。"""
        out = set()
        for sn in person:
            att = setup_att.get(sn)
            for k in (asl.get(sn) or {}).get('attachment') or []:
                kt = tm(k)
                if kt < t or (not strict and kt <= t):
                    att = k.get('name')
            if att:
                out.add(sn)
        return out
    # 2026-12-08 进化动画被错误的播放了两层（卡缇亚 3906：0.1 秒普通身体换成 ex_ 进化身体、1.3 秒换回，
    # 以前把这种「换一套身体」也当特写，藏起来的那套一直保持显示，和换上的那套叠成两个人；全量排查 71 位一代主战者有这个问题）。
    # 现在按实际显示状态判断：
    # ① 特写（藏起来以后人物部件剩不到一半）：保持藏起来的那套，显示的部件一恢复到一半以上就停，不会一直叠到动作结束；
    # ② 换身体（同时换上了另一套）：换上的那套比藏起来的那套更像待机时的样子（idle_vis，如 1.3 秒换回普通身体）→ 不管；
    #    反过来是从普通身体换成进化身体（卡缇亚 0.1 秒）：一代这段是全屏运镜，进化身体在对手头像框外面，框里会空一秒多
    #    → 对手版保持普通身体、这段时间藏起换上的进化身体，等普通身体回来。框里始终只有一个人。
    #    idle_vis 为 None（调用方没给待机信息）时换身体一律不管。
    n = 0
    for t0 in sorted(t for t, c in off_t.items() if c >= need and 0 < t < dur - 1e-3):
        was = shown(t0, strict=True)
        hidden = (was - shown(t0)) & body_set
        if len(hidden) < need:
            continue
        after = shown(t0 + SWAP_WINDOW)
        # 段内又换上一批新部件（佩可莉姆 1002：1.0 秒换成画面外的一套、1.53 秒再换成画面里的一套）→ 人物回到画面了，
        # 保持到这里为止，之后照原动作播（2026-12-08 核验：1002、2605、3328 还有两层）
        t_new = next((t for t in times if t > t0 + SWAP_WINDOW and len(shown(t) - after) >= REAPPEAR_SHARE * len(was)),
                     float('inf'))
        suppress = set()
        if len(after) >= EMPTY_SHARE * len(was):
            new_in = after - was
            if (idle_vis is None or len(new_in) < need
                    or len(hidden & idle_vis) <= len(new_in & idle_vis)):
                continue
            if any(h in was and h in after for h in head_slots):
                continue      # 头没换、接着用在新身体上（巴妮 2602）：保留普通身体头会跟着新身体走开 → 错位，照原动作播
            suppress = new_in
            # 只保持普通身体（待机里显示的部件）：藏起来的那批里还夹着前一段用的另一套进化部件（巴妮 2602 的 ex01_*、
            # 贞德 3307 的 EX1_*），一起保持就是普通身体 + 进化部件叠在一起（2026-12-08 核验：2602 头部错位「3307」）
            hidden = hidden & idle_vis
            # 普通身体回来一半以上 → 保持到这里为止
            t1 = next((t for t in times if t > t0 + SWAP_WINDOW
                       and len(shown(t) & hidden) >= SWAP_SHARE * len(hidden)), float('inf'))
        else:
            # 原来那套回来、或者换上了另一套，人物部件恢复到一半以上 → 保持到这里为止
            t1 = next((t for t in times if t > t0 + SWAP_WINDOW and len(shown(t)) >= SWAP_SHARE * len(was)),
                      float('inf'))
        t1 = min(t1, t_new)
        for sn in sorted(suppress):
            tl = (asl.get(sn) or {}).get('attachment') or []
            back = None
            for k in tl:                              # 段结束时它本来该是什么样
                if tm(k) <= t1:
                    back = k.get('name')
            keep = [k for k in tl if not (t0 <= tm(k) < t1)]
            keep.append({'time': t0, 'name': None})
            if t1 != float('inf') and not any(tm(k) == round(t1, 4) for k in keep):
                keep.append({'time': t1, 'name': back})
            keep.sort(key=tm)
            asl.setdefault(sn, {})['attachment'] = keep
        for sn in sorted(hidden):
            tl = (asl.get(sn) or {}).get('attachment')
            if not tl or not any(tm(k) == t0 and k.get('name') is None for k in tl):
                continue
            ks = [k for k in tl if tm(k) < t0]
            prev = ks[-1].get('name') if ks else setup_att.get(sn)
            if prev is None:
                continue                          # 本来就没显示
            back = None
            for k in tl:                              # 保持段结束时原动作里它该是什么样（多半是还藏着）
                if tm(k) <= t1:
                    back = k.get('name')
            keep = [k for k in tl if not (t0 <= tm(k) < t1)]
            keep.append({'time': t0, 'name': prev})
            if t1 != float('inf') and not any(tm(k) == round(t1, 4) for k in keep):
                # 不补这一帧，它会一直显示到自己的下一个关键帧，和换上的那套叠成两层（璐契儿 3328：保持到 2.43 秒）
                keep.append({'time': t1, 'name': back})
            keep.sort(key=tm)
            asl[sn]['attachment'] = keep
            n += 1
    return n


def steady_opponent_evolve(d, anims, idle):
    """anims：二代动作名 → 动作（原地替换 10_extra_b*）；idle：一代待机动作。返回 (锁住的骨骼, 隐藏的插槽)。
    人物根：头部往上第一根「没带上全部插槽」的最高骨骼（露米欧儿是 ALL；背景、进化特写挂在它外面的 ALL_sc_upper 下）。
    1. 锁运镜：人物根、它上面的骨骼、以及带着人物根下 OPP_EVO_LOCK_SHARE 以上插槽的头部上级骨骼，换成待机的时间轴；
    2. 隐藏进化特写：人物根外面、不是背景、待机时也看不到的插槽（EX_weapon、EX4_leg 这种全屏特写的大手大脚），
       在头像框里只会剩一截看不出是什么的东西挡住人物。背景（BG_*）留着当框里的底；
    3. 特写段人物保持显示（_bridge_body_hidden），不然那一秒多框里只有背景。"""
    names = [n for n in anims if n.startswith('10_extra_b') and anims[n]]
    slots = d.get('slots', [])
    if not names or any(s.get('name') == 'evolve' for s in slots):
        return [], []                 # 赛马娘这类：进化是渲染好的过场帧，static_cutin 单独处理对手版
    parent = {b['name']: b.get('parent') for b in d.get('bones', [])}

    def chain(b):
        seen = set()
        while b and b not in seen:
            seen.add(b)
            yield b
            b = parent.get(b)
    heads = {s.get('bone') for s in slots if _HEAD_RE.search(s['name']) or _HEAD_RE.search(s.get('bone') or '')}
    vis = [s.get('bone') for s in slots if s.get('attachment')]
    if not heads or not vis:
        return [], []
    total = len(vis)
    cnt = {}
    for b in vis:
        for x in chain(b):
            cnt[x] = cnt.get(x, 0) + 1
    lock, body_roots = set(), set()
    for h in heads:
        ch = list(chain(h))
        part = [x for x in ch if cnt.get(x, 0) < total]
        broot = part[-1] if part else ch[-1]
        body_roots.add(broot)
        ref = cnt.get(broot, total)
        for x in ch[1:]:                          # 头部骨骼本身不锁：点头、转头照常
            if cnt.get(x, 0) >= OPP_EVO_LOCK_SHARE * ref:
                lock.add(x)
    idle = idle or {}
    idle_sl = idle.get('slots') or {}

    def idle_visible(s):
        st = idle_sl.get(s['name']) or {}
        att = s.get('attachment')
        k = _first_frame(st.get('attachment'))
        if k is not None:
            att = k.get('name')
        if not att:
            return False
        col = s.get('color')
        k = _first_frame(st.get('rgba')) or _first_frame(st.get('rgba2'))
        if k is not None:
            col = k.get('color') or k.get('light') or col
        return not (isinstance(col, str) and len(col) >= 8 and col[6:8].lower() == '00')
    setup_att = {s['name']: s.get('attachment') for s in slots}
    # 人物的头：只认人物根下面、待机时显示的那个（普通的头）。卡缇亚的蝙蝠 ex_bat_head_1 也叫 head、挂在人物根外面；
    # 她的进化身体 ex_head 和蝙蝠一起出现，但那时普通的头是藏着的 → 蝙蝠照旧当特写藏掉
    head_slots = [s['name'] for s in slots if (_HEAD_RE.search(s['name']) or _HEAD_RE.search(s.get('bone') or ''))
                  and body_roots & set(chain(s.get('bone'))) and idle_visible(s)]

    idle_body = [s['name'] for s in slots if body_roots & set(chain(s.get('bone')))
                 and idle_visible(s) and s['name'] not in head_slots]

    on_memo = {}            # (动作, 插槽, 时间) → 显不显示：对每个外部插槽都要把头部、身体插槽重判一遍，记下来（2026-12-11 提速）

    def with_head(sn):
        """这个插槽是不是「顶替普通身体、接在普通的头上」的一整套身体（巴妮 2602 的 ex02_*：进化时普通身体藏起来，
        换上挂在人物根外面的这套，头还是原来的头）：和普通的头同时显示、并且当时普通身体大半藏着。
        露米欧儿那种全屏特写（头都不在）、卡缇亚的蝙蝠 / 希耶提的 Ga_* / 娜哈特的箱子这类和普通身体一起出现的同伴，都不算。"""
        for n in names:
            asl0 = anims[n].get('slots') or {}

            def on(x, t, _n=n, _asl=asl0):
                key = (_n, x, t)
                v = on_memo.get(key)
                if v is None:
                    att = setup_att.get(x)
                    for k in (_asl.get(x) or {}).get('attachment') or []:
                        if float(k.get('time', 0) or 0) <= t + 1e-6:
                            att = k.get('name')
                    v = on_memo[key] = bool(att)
                return v
            ts = {0.0} | {float(k.get('time', 0) or 0) for x in [sn] + head_slots + idle_body
                          for k in (asl0.get(x) or {}).get('attachment') or []}
            for t in ts:
                if (on(sn, t) and any(on(h, t) for h in head_slots)
                        and sum(on(x, t) for x in idle_body) < SWAP_SHARE * max(1, len(idle_body))):
                    return True
        return False
    outside = [s for s in slots
               if not (body_roots & set(chain(s.get('bone'))))
               and not _BG_RE.search(s['name']) and not _BG_RE.search(s.get('bone') or '')
               and not idle_visible(s)]
    # 2026-12-08 核验：2602 头部错位：以前人物根外面的这些一律藏掉，巴妮进化时换上的那套身体也被藏了，
    # 只剩共用的头跟着那套身体的姿势动，和保持住的普通身体错开。和头一起显示过的不藏，按原动作播
    body_extra = {s['name'] for s in outside if with_head(s['name'])}
    hide = sorted(s['name'] for s in outside if s['name'] not in body_extra)
    if not lock and not hide:
        return [], []
    body_slots = [s['name'] for s in slots if body_roots & set(chain(s.get('bone')))]
    idle_vis = {s['name'] for s in slots if idle_visible(s)               # 背景不算人物（特写时背景还在，会被当成框里有人）
                and not _BG_RE.search(s['name']) and not _BG_RE.search(s.get('bone') or '')}
    person_extra = idle_vis | body_extra
    idle_b = idle.get('bones') or {}
    for n in names:
        a = _jcopy(anims[n])
        dur = _anim_duration(a)
        ab = a.setdefault('bones', {})
        for bn in lock:
            tl = _jcopy(idle_b.get(bn) or {})
            for k in list(tl):
                # 只留进化动作时长以内的关键帧：待机更长，多出来的帧会把对手进化演出拖长
                tl[k] = [f for f in tl[k] if float(f.get('time', 0) or 0) <= dur + 1e-6]
                if not tl[k]:
                    del tl[k]
            if tl:
                ab[bn] = tl
            else:
                ab.pop(bn, None)
        asl = a.setdefault('slots', {})
        for sn in hide:
            asl[sn] = {'attachment': [{'time': 0, 'name': None}]}
        _bridge_body_hidden(asl, body_slots, setup_att, dur, idle_vis, person_extra, head_slots)
        anims[n] = a
    return sorted(lock), hide


# 对手进化（10_extra_b*）播完「卡一下」（2026-12-07：所有一代主战者都有，对手进化时）。
# 游戏的对手进化（反编译 View.bytes：BattleLeaderView.EvolutionMotionAsync）：播 10_extra_b*（不循环）→ 固定等 2.5 秒
# （皮肤的 EvolveStagingParam 没开 UseAnimationFrameEnd 时）→ 等这个动作整段播完 → PlayIdleMotion(0)：混合时间 0，
# 直接切回待机。一代的进化动作做完以后，整段动作还被并进来的二代进化特效、一代粒子、台词事件拉长（雪华 3301：人 3.33 秒
# 做完，动作 4.25 秒），中间人物定在进化的最后一个姿势一动不动；播完再硬切回待机姿势 → 看着就是「卡一下再跳回去」。
# 做法：人物部分（打包前就有的骨骼、插槽、网格形变、约束、绘制顺序）在一代动作结束后 OPP_TAIL_BLEND 秒内过渡到待机首帧，
# 接着照播待机，播到待机循环的边界、并且不早于原来的动作结尾和游戏的 2.5 秒；游戏切回待机时正好接上待机开头，看不出切换。
# 并进来的特效、一代背景（不是人物的插槽）在原来的结尾时刻回到初始状态（和以前切回待机时一样消失）。我方进化不动。
OPP_TAIL_BLEND = 0.4
OPP_TAIL_BLEND_SMALL = 0.1      # 只差一点网格形变时的过渡（3 帧，看不出停顿）
OPP_TAIL_MIN_END = 2.6          # 游戏至少等 2.5 秒才切回待机：动作比这短，人也会定在最后一帧
_BONE_DEFAULT = {'rotate': {'value': 0.0}, 'translate': {'x': 0.0, 'y': 0.0}, 'scale': {'x': 1.0, 'y': 1.0},
                 'shear': {'x': 0.0, 'y': 0.0}, 'translatex': {'value': 0.0}, 'translatey': {'value': 0.0},
                 'scalex': {'value': 1.0}, 'scaley': {'value': 1.0}, 'shearx': {'value': 0.0}, 'sheary': {'value': 0.0}}


def opp_tail_info(d, anims):
    """build_skeleton 里记下对手进化动作的人物部分：一代动作本身的时长、当时已有的骨骼/插槽/约束名字
    （之后并进来的特效、背景不算人物）。没有对手进化动作返回 None。"""
    ends = {n: _anim_duration(a) for n, a in anims.items() if n.startswith('10_extra_b') and a}
    ends = {n: t for n, t in ends.items() if t > 1e-3}
    if not ends:
        return None
    return {'end': ends, 'bones': [b['name'] for b in d.get('bones', [])], 'slots': [s['name'] for s in d.get('slots', [])],
            'ik': [c['name'] for c in d.get('ik') or []], 'transform': [c['name'] for c in d.get('transform') or []]}


def _kt(k):
    return float(k.get('time', 0) or 0)


def _shift_key(k, dt, voff=0.0):
    """关键帧挪后 dt 秒。4.x 的贝塞尔曲线是绝对坐标：偶数位是时间（一起挪），奇数位是数值（旋转整圈偏移时一起加）。"""
    nk = dict(k)
    nk['time'] = round(_kt(k) + dt, 5)
    c = k.get('curve')
    if isinstance(c, list):
        c = list(c)
        for i in range(0, len(c) - 1, 2):
            c[i] = round(c[i] + dt, 5)
            if voff:
                c[i + 1] = c[i + 1] + voff
        nk['curve'] = c
    if voff and isinstance(nk.get('value'), (int, float)):
        nk['value'] = nk['value'] + voff
    return nk


def _push_key(out, k):
    """追加关键帧；和上一帧同一时刻就替换上一帧（Spine 不要两个同时刻的关键帧）。"""
    if out and _kt(k) <= _kt(out[-1]) + 1e-5:
        out[-1] = k
    else:
        out.append(k)


def _vals(k):
    return {f: v for f, v in k.items() if f not in ('time', 'curve')}


def _tail_timeline(etl, itl, default, t0, t1, L, loops, rot=False, hold=False):
    """数值类时间轴（骨骼、颜色、约束、网格形变）：一代动作 t0 以前照旧 → t0 保持最后的值 → t1 到待机首帧 → 接 loops 遍待机。
    hold：过渡期间一直保持最后的值，t1 才跳到待机（只带着淡出部件的骨骼：部件已经透明，跳了看不见）。"""
    out = [dict(k) for k in (etl or []) if _kt(k) <= t0 + 1e-6]
    if out:
        out[-1] = {f: v for f, v in out[-1].items() if f != 'curve'}     # 后面接的是新加的过渡帧，原来的曲线不再适用
        last = _vals(out[-1])
    else:
        last = dict(default)
    ik = list(itl or [])
    first = _vals(ik[0]) if ik and _kt(ik[0]) <= 1e-6 else dict(default)
    off = 0.0
    if rot:                                     # 旋转差整圈时按最近的走，别转一大圈（整圈不影响画面）
        off = 360.0 * round((float(last.get('value', 0.0)) - float(first.get('value', 0.0))) / 360.0)
    _push_key(out, {'time': round(t0, 5), **last})
    if hold:
        _push_key(out, {'time': round(t1 - 0.002, 5), **last})
    if not ik or loops <= 0:
        f2 = dict(first)
        if off:
            f2['value'] = float(f2.get('value', 0.0)) + off
        _push_key(out, {'time': round(t1, 5), **f2})
        return out
    if _kt(ik[0]) > 1e-6:
        _push_key(out, {'time': round(t1, 5), **{f: (v + off if f == 'value' and rot else v) for f, v in first.items()}})
    for n in range(loops):
        for k in ik:
            _push_key(out, _shift_key(k, t1 + n * L, off))
    return out


def _tail_steps(etl, itl, first_default, t0, tm, t1, L, loops):
    """阶跃类时间轴（插槽图片、绘制顺序）：过渡中点 tm 换成待机首帧的状态，再接 loops 遍待机。"""
    out = [dict(k) for k in (etl or []) if _kt(k) <= t0 + 1e-6]
    ik = list(itl or [])
    if ik and _kt(ik[0]) <= 1e-6:
        first = {f: v for f, v in ik[0].items() if f != 'time'}
    else:
        first = dict(first_default)
    _push_key(out, {'time': round(tm, 5), **first})
    for n in range(loops):
        for k in ik:
            _push_key(out, {**{f: v for f, v in k.items() if f != 'time'}, 'time': round(_kt(k) + t1 + n * L, 5)})
    return out


# 一代动作结尾和待机首帧算「同一个姿势」的误差：角度（度）、位移（单位）、缩放/切变/约束混合（比例）、网格顶点（单位）
POSE_EPS = {'rotate': 1.0, 'translate': 1.0, 'translatex': 1.0, 'translatey': 1.0, 'scale': 0.01, 'scalex': 0.01,
            'scaley': 0.01, 'shear': 1.0, 'shearx': 1.0, 'sheary': 1.0}


def _first_vals(tl, default):
    """时间轴在 0 时刻的值（第一个关键帧不在 0 时刻、或没有时间轴时用初始值）。"""
    if tl and _kt(tl[0]) <= 1e-6:
        return {**default, **_vals(tl[0])}
    return dict(default)


def _last_vals(tl, default, t0):
    ks = [k for k in (tl or []) if _kt(k) <= t0 + 1e-6]
    return {**default, **_vals(ks[-1])} if ks else dict(default)


def _pose_gap(a, idle, body_b, body_s, t0, setup):
    """人物在一代动作 t0 时刻的姿势和待机首帧差多少：2 差得明显（骨骼数值、插槽显示的图、网格形变超过 30 单位），
    1 只有小幅网格形变，0 一样。setup：{插槽: 初始显示的图}。"""
    level = 0
    ab, ib = a.get('bones') or {}, idle.get('bones') or {}
    for bn in body_b:
        et, it = ab.get(bn) or {}, ib.get(bn) or {}
        for kind in set(et) | set(it):
            dflt = _BONE_DEFAULT.get(kind)
            if dflt is None:
                continue
            e, i = _last_vals(et.get(kind), dflt, t0), _first_vals(it.get(kind), dflt)
            for f, dv in dflt.items():
                ev, iv = e.get(f, dv), i.get(f, dv)
                if isinstance(ev, (int, float)) and isinstance(iv, (int, float)):
                    dv_ = float(ev) - float(iv)
                    if kind == 'rotate':
                        dv_ = (dv_ + 180.0) % 360.0 - 180.0          # 转了整圈算同一个角度
                    if abs(dv_) > POSE_EPS.get(kind, 1.0):
                        return 2
    asl, isl = a.get('slots') or {}, idle.get('slots') or {}
    for sn in body_s:
        et, it = asl.get(sn) or {}, isl.get(sn) or {}
        if 'attachment' in et or 'attachment' in it:
            d0 = {'name': setup.get(sn)}
            if _last_vals(et.get('attachment'), d0, t0).get('name') != _first_vals(it.get('attachment'), d0).get('name'):
                return 2
    idf = idle.get('attachments') or idle.get('deform') or {}
    for skn, ss in (a.get('attachments') or a.get('deform') or {}).items():
        for sn, aa in ss.items():
            if sn not in body_s:
                continue
            for an, tt in aa.items():
                e = _last_vals(tt.get('deform') if isinstance(tt, dict) else None, {}, t0)
                i = _first_vals((((idf.get(skn) or {}).get(sn) or {}).get(an) or {}).get('deform'), {})
                ev = [0.0] * int(e.get('offset', 0)) + list(e.get('vertices') or [])
                iv = [0.0] * int(i.get('offset', 0)) + list(i.get('vertices') or [])
                n = max(len(ev), len(iv))
                ev += [0.0] * (n - len(ev))
                iv += [0.0] * (n - len(iv))
                mx = max([abs(x - y) for x, y in zip(ev, iv)] or [0.0])
                if mx > 30.0:
                    return 2
                if mx > 1.0:
                    level = 1
    return level


def _settled(etl, itl, default, t0):
    """待机没有这条时间轴、一代动作结尾已经是初始值：保持就行，不用补关键帧（省掉进化里几百根不动的骨骼）。"""
    if itl:
        return False
    ks = [k for k in (etl or []) if _kt(k) <= t0 + 1e-6]
    last = _vals(ks[-1]) if ks else default
    for f, dv in default.items():
        v = last.get(f, dv)
        if isinstance(dv, (int, float)) and not isinstance(dv, bool):
            if not isinstance(v, (int, float)) or abs(float(v) - float(dv)) > 1e-4:
                return False
        elif v != dv:
            return False
    return all(f in default for f in last)


def _bones_used(skel, slots, active=None):
    """这些插槽的显示用到的骨骼：插槽骨骼和上级、加权网格（及包围盒、裁剪、路径）绑定的骨骼和上级，
    再加上约束里被它们牵动的目标骨骼。active：起作用的约束名（None = 全算）；局部约束只看目标骨骼自己，不连上级。"""
    bones = skel.get('bones') or []
    names = [b['name'] for b in bones]
    parent = {b['name']: b.get('parent') for b in bones}
    slot_bone = {sl['name']: sl.get('bone') for sl in skel.get('slots') or []}
    used = set()

    def add(b):
        while b and b not in used:
            used.add(b)
            b = parent.get(b)
    for sn in slots:
        add(slot_bone.get(sn))
    for sk in skel.get('skins') or []:
        for sn, atts in (sk.get('attachments') or {}).items():
            if sn not in slots:
                continue
            for at in atts.values():
                v = at.get('vertices')
                if not v:
                    continue
                n = len(at.get('uvs') or []) // 2 if at.get('type', 'region') == 'mesh' else at.get('vertexCount', 0)
                if len(v) == n * 2:
                    continue                    # 不加权：只跟插槽骨骼走
                i = 0
                while i < len(v):
                    c = int(v[i])
                    for k in range(c):
                        bi = int(v[i + 1 + 4 * k])
                        if 0 <= bi < len(names):
                            add(names[bi])
                    i += 1 + 4 * c
    for _ in range(3):                          # 约束：被约束的骨骼要用，目标骨骼也得用
        for ck in ('ik', 'transform', 'path', 'physics'):
            for c in skel.get(ck) or []:
                if active is not None and c.get('name') not in active:
                    continue
                bs = c.get('bones') or ([c['bone']] if c.get('bone') else [])
                if any(b in used for b in bs):
                    if c.get('local'):
                        used.add(c.get('target'))
                    else:
                        add(c.get('target'))
                    for b in bs:
                        add(b)
    return used


def _active_constraints(skel, anim, idle, t0):
    """进化结尾（t0）和待机里混合值不全为 0 的约束（混合值全 0 的约束不起作用，比如进化后半段就关掉的腰带跟随）。"""
    out = set()
    for ck in ('ik', 'transform', 'path', 'physics'):
        for c in skel.get(ck) or []:
            nm = c.get('name')
            if ck == 'ik':
                fields = {'mix': 1}
            elif ck == 'transform':
                mx, msx = c.get('mixX', 1), c.get('mixScaleX', 1)
                fields = {'mixRotate': c.get('mixRotate', 1), 'mixX': mx, 'mixY': c.get('mixY', mx), 'mixScaleX': msx,
                          'mixScaleY': c.get('mixScaleY', msx), 'mixShearY': c.get('mixShearY', 1)}
            else:
                out.add(nm)                     # 路径、物理约束少见，按起作用算（宁可多动）
                continue
            setup = {f: c.get(f, v) for f, v in fields.items()}
            if ck == 'ik':
                setup = {'mix': c.get('mix', 1)}
            et = ((anim.get(ck) or {}).get(nm)) or []
            it = ((idle.get(ck) or {}).get(nm)) or []
            ks = [k for k in et if _kt(k) <= t0 + 1e-6]
            states = [dict(setup, **_vals(ks[-1])) if ks else setup] + [dict(setup, **_vals(k)) for k in it]
            if not it:
                states.append(setup)
            if any(abs(float(st.get(f, 0) or 0)) > 1e-6 for st in states for f in fields):
                out.add(nm)
    return out


def _state_at(tl, t, field, default):
    """时间轴在 t 时刻（阶跃取值：最后一个不晚于 t 的关键帧）的 field；t 为 None 取 0 秒那一帧（第一帧不在 0 秒就是初始值）。"""
    ks = list(tl or [])
    if t is None:
        return ks[0].get(field, default) if ks and _kt(ks[0]) <= 1e-6 else default
    ks = [k for k in ks if _kt(k) <= t + 1e-6]
    return ks[-1].get(field, default) if ks else default


def _alpha_of(c):
    c = str(c or 'ffffffff')
    return int(c[6:8], 16) if len(c) >= 8 else 255


def _tail_fade(etl, itl, setup_c, t0, t1, L, loops, out_):
    """rgba 时间轴做淡出（out_=True：t0 → t1 透明度降到 0）或淡入（t0 透明 → t1 待机首帧的颜色），再接 loops 遍待机。"""
    out = [dict(k) for k in (etl or []) if _kt(k) <= t0 + 1e-6]
    if out:
        out[-1] = {f: v for f, v in out[-1].items() if f != 'curve'}
    ce = str(out[-1].get('color', setup_c)) if out else setup_c
    ik = list(itl or [])
    ci = str(ik[0].get('color', setup_c)) if ik and _kt(ik[0]) <= 1e-6 else setup_c
    if out_:
        _push_key(out, {'time': round(t0, 5), 'color': ce})
        _push_key(out, {'time': round(t1 - 0.002, 5), 'color': ce[:6] + '00'})
    else:
        _push_key(out, {'time': round(t0, 5), 'color': ci[:6] + '00'})
    if not ik or loops <= 0 or _kt(ik[0]) > 1e-6:
        _push_key(out, {'time': round(t1, 5), 'color': ci})
    for n in range(loops):
        for k in ik:
            _push_key(out, _shift_key(k, t1 + n * L))
    return out


def _slot_color_default(s, kind):
    c = (s.get('color') or 'ffffffff').lower()
    dk = (s.get('dark') or '000000').lower()
    return {'rgba': {'color': c}, 'rgb': {'color': c[:6]}, 'alpha': {'value': int(c[6:8] or 'ff', 16) / 255.0},
            'rgba2': {'light': c, 'dark': dk[:6]}, 'rgb2': {'light': c[:6], 'dark': dk[:6]}}.get(kind)


def settle_opponent_evolve(skel):
    """对手进化动作结尾接上待机（见上面的说明）。原地修改，返回处理的动作数。build_skeleton 记的 _opp_tail 用完就删。"""
    info = skel.pop('_opp_tail', None)
    anims = skel.get('animations') or {}
    # 有「进化后立绘」的（2026-12-08）：对手进化完游戏切去播的是进化后待机（hotfix._zevo_bodies），结尾就接它
    idle = anims.get('00_idle' + EVOLVED_SUFFIX) or anims.get('00_idle')
    if not info or not idle or any(s.get('name') == 'evolve' for s in skel.get('slots', [])):
        return 0                                # 赛马娘这类渲染帧过场：uma_reshow 已经在结尾淡回待机
    L = _anim_duration(idle)
    body_b, body_s = set(info['bones']), set(info['slots'])
    slot_of = {s['name']: s for s in skel.get('slots', [])}
    cons = {k: {c['name']: c for c in skel.get(k) or [] if c['name'] in set(info.get(k) or [])} for k in ('ik', 'transform')}
    done = 0
    for name, t0 in info['end'].items():
        a0 = anims.get(name)
        if not a0:
            continue
        a = _jcopy(a0)                   # 同一个一代动作可能被我方进化共用，拆开再改
        d_orig = _anim_duration(a)
        # 插槽先分类：只在进化造型里显示的部件（狐狸尾巴、进化后的袖子……）淡出、只在待机里显示的从透明淡入；
        # 两边都显示、只是换了图（表情等）的在过渡中点换
        asl, isl = a.setdefault('slots', {}), idle.get('slots') or {}
        fades, shown = {}, set()                # shown：过渡期间或之后还看得见的部件
        for sn in body_s:
            et, it = asl.get(sn) or {}, isl.get(sn) or {}
            s = slot_of.get(sn) or {}
            setup_att, setup_c = s.get('attachment'), (s.get('color') or 'ffffffff').lower()
            ea = _state_at(et.get('attachment'), t0, 'name', setup_att)
            ia = _state_at(it.get('attachment'), None, 'name', setup_att)
            ve = ea is not None and _alpha_of(_state_at(et.get('rgba'), t0, 'color', setup_c)) > 0
            vi = ia is not None and _alpha_of(_state_at(it.get('rgba'), None, 'color', setup_c)) > 0
            idle_any = any(k.get('name') is not None for k in it.get('attachment') or []) or ia is not None
            idle_alpha = max([_alpha_of(_state_at(it.get('rgba'), None, 'color', setup_c))] +
                             [_alpha_of(k.get('color')) for k in it.get('rgba') or []])
            simple = (set(et) | set(it)) <= {'attachment', 'rgba'}
            if simple and ea != ia and ve != vi:
                fades[sn] = 'out' if ve else 'in'
            if (idle_any and idle_alpha > 0) or (ve and fades.get(sn) != 'out') or not simple:
                shown.add(sn)
        # 骨骼：过渡到待机首帧；只带着淡出（或一直看不见）部件的骨骼原地不动，
        # 不然部件会一边淡出一边甩回它在待机里的停放位置（雪华的狐狸形态部件停在一百多单位外）
        keep_moving = _bones_used(skel, shown, _active_constraints(skel, a, idle, t0))
        # 一代动作结尾已经回到待机首帧的姿势、也没有要淡入淡出的部件时不留过渡（2026-12-09：对手的萝拉进化完
        # 「顿一下」——萝拉的对手进化本来就收在待机姿势，0.4 秒的过渡什么都不用变，人物原地定住 12 帧）。
        # 只比较看得见的部件用到的骨骼：进化形态专用部件（EX_*）、特效骨骼停在哪里都看不见
        gap = 2 if fades else _pose_gap(a, idle, body_b & keep_moving, shown, t0, {k: v.get('attachment') for k, v in slot_of.items()})
        blend = (1 / 30, OPP_TAIL_BLEND_SMALL, OPP_TAIL_BLEND)[gap]
        t1 = t0 + blend
        tm = t0 + blend / 2
        end_need = max(d_orig, OPP_TAIL_MIN_END)
        loops = max(1, math.ceil((end_need - t1) / L - 1e-6)) if L > 1e-3 else 0
        ab, ib = a.setdefault('bones', {}), idle.get('bones') or {}
        for bn in body_b:
            et, it = ab.get(bn) or {}, ib.get(bn) or {}
            kinds = [k for k in set(et) | set(it) if k in _BONE_DEFAULT]
            if not kinds:
                continue
            kinds = [k for k in kinds if not _settled(et.get(k), it.get(k), _BONE_DEFAULT[k], t0)]
            if not kinds:
                continue
            nt = ab.setdefault(bn, {})
            for kind in kinds:
                nt[kind] = _tail_timeline(et.get(kind), it.get(kind), _BONE_DEFAULT[kind], t0, t1, L, loops,
                                          rot=kind == 'rotate', hold=bn not in keep_moving)
        # 插槽：按上面的分类淡入淡出 / 中点换图；颜色渐变
        for sn in body_s:
            et, it = asl.get(sn) or {}, isl.get(sn) or {}
            kinds = set(et) | set(it)
            if not kinds:
                continue
            s = slot_of.get(sn) or {}
            nt = asl.setdefault(sn, {})
            setup_att, setup_c = s.get('attachment'), (s.get('color') or 'ffffffff').lower()
            fade = fades.get(sn)
            if fade:
                nt['attachment'] = _tail_steps(et.get('attachment'), it.get('attachment'), {'name': setup_att},
                                               t0, t1 if fade == 'out' else t0, t1, L, loops)
                nt['rgba'] = _tail_fade(et.get('rgba'), it.get('rgba'), setup_c, t0, t1, L, loops, fade == 'out')
                continue
            for kind in kinds:
                if kind == 'attachment':
                    if _settled(et.get(kind), it.get(kind), {'name': s.get('attachment')}, t0):
                        continue
                    nt[kind] = _tail_steps(et.get(kind), it.get(kind), {'name': s.get('attachment')}, t0, tm, t1, L, loops)
                elif _slot_color_default(s, kind) is not None:
                    if _settled(et.get(kind), it.get(kind), _slot_color_default(s, kind), t0):
                        continue
                    nt[kind] = _tail_timeline(et.get(kind), it.get(kind), _slot_color_default(s, kind), t0, t1, L, loops)
        # 并进来的特效、背景：原来的结尾时刻回到初始图片（以前这一刻切回待机，它们就消失了）
        for sn, tl in asl.items():
            if sn in body_s or not (tl or {}).get('attachment'):
                continue
            att = tl['attachment']
            setup = (slot_of.get(sn) or {}).get('attachment')
            if _kt(att[-1]) < d_orig - 1e-6 and att[-1].get('name') != setup:
                att.append({'time': round(d_orig, 5), 'name': setup})
        # 网格形变
        ad, idf = a.setdefault('attachments', {}), idle.get('attachments') or {}
        keys = set()
        for src_ in (ad, idf):
            for skn, ss in src_.items():
                for sn, aa in ss.items():
                    if sn in body_s:
                        for an, tt in aa.items():
                            if 'deform' in tt:
                                keys.add((skn, sn, an))
        for skn, sn, an in keys:
            e = ((ad.get(skn) or {}).get(sn) or {}).get(an) or {}
            i = ((idf.get(skn) or {}).get(sn) or {}).get(an) or {}
            ad.setdefault(skn, {}).setdefault(sn, {}).setdefault(an, {})['deform'] = \
                _tail_timeline(e.get('deform'), i.get('deform'), {}, t0, t1, L, loops)
        if not ad:
            a.pop('attachments', None)
        # 约束
        for ck, defs in cons.items():
            at_, it_ = a.get(ck) or {}, idle.get(ck) or {}
            for cn, c in defs.items():
                if cn not in at_ and cn not in it_:
                    continue
                if ck == 'ik':
                    dflt = {'mix': c.get('mix', 1), 'softness': c.get('softness', 0), 'bendPositive': c.get('bendPositive', True),
                            'compress': c.get('compress', False), 'stretch': c.get('stretch', False)}
                else:
                    mx, msx = c.get('mixX', 1), c.get('mixScaleX', 1)
                    dflt = {'mixRotate': c.get('mixRotate', 1), 'mixX': mx, 'mixY': c.get('mixY', mx), 'mixScaleX': msx,
                            'mixScaleY': c.get('mixScaleY', msx), 'mixShearY': c.get('mixShearY', 1)}
                a.setdefault(ck, {})[cn] = _tail_timeline(at_.get(cn), it_.get(cn), dflt, t0, t1, L, loops)
        # 绘制顺序
        if a.get('drawOrder') or idle.get('drawOrder'):
            a['drawOrder'] = _tail_steps(a.get('drawOrder'), idle.get('drawOrder'), {}, t0, tm, t1, L, loops)
        anims[name] = a
        done += 1
    return done


# 跨模块的名字放在最后导入：子模块互相调用，此时本模块的函数都已定义，循环导入不会出错
from .convert import (EVOLVED_SUFFIX, _BG_RE, _HEAD_RE)  # noqa: E402
from .fx import (_anim_duration)  # noqa: E402
