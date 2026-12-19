# -*- coding: utf-8 -*-
"""暗金卡框：让「有暗金框版本」的卡显示官方暗金框。

官方的卡框不是卡面资源：游戏按主数据 CardStyleResource 的第 5 列（FrameId）去加载
Card/Frame/{FrameId:03d}/ 下的贴图和材质。有暗金框版本的卡，资源索引里有两套风格：
基础风格（FrameId=0）和暗金风格（FrameId=101），两套卡面资源其实一样，只有卡框不同；
但它们都是风格插画（…02），不是卡的默认插画（…00），所以补的行只借卡框，卡面资源用卡自己的。

但只改原有行的 FrameId 不够，也会改坏别的显示（比如战场上的衍生物会跟着来源卡的风格
显示边框）：集合等界面显示卡框时，用的是「玩家给这张卡装备的风格」（CardStyleId），
没装备时传的是 CardStyleId.None 哨兵，按 (StyleId, CardId) 精确查查不到行，游戏就直接
走默认银色框。所以这里补一行 StyleId = 哨兵值、FrameId = 101 的卡框行，让「没装备风格」
的查询也能命中；原有风格行一律不动。没有暗金框版本的卡完全不动。

哨兵值官方没有公开，这里按最可能的 0 / -1 两个都补一行（多出来的那行没有代码会查到，
不影响游戏）。补几百行后主数据会比原来大十几字节，`core.fit_size` 会自动把最大的几张表
重新高强度压缩一遍腾出空间。全程只改主数据，不改游戏代码和资源。

2026-12-07 起按卡选择：界面上卡牌风格列表里逐张打开「暗金框」，只给选中的卡补行（原来一个总开关给所有
有暗金版本的卡都加，没装风格的原版卡面也带暗金框）。
"""

GOLD_FRAME = 101
SENTINELS = (0, -1)            # 猜测的 CardStyleId.None 数值（0 = 结构体默认值，-1 = 常见的「无效」值）


def is_main_card(cid):
    """卡本身（普通版 …0、闪卡版 …1，以及欢迎卡/初始卡组等同名副本），不是它带出来的关联卡。
    官方一套暗金风格里还带着这张卡的纹章（「纹章：…」）、激奏形态（「激奏：…」），卡号末位是 2、3：
    它们只在「装备了暗金风格的那张卡」召唤出来时才跟着显示暗金框；给它们也补「没装备风格也用暗金框」，
    对手的、别的卡做出来的同名纹章也全变成暗金框（2026-12-01 用户：「有一些没有暗金框的卡片也错误的获得了暗金边框」）。"""
    return int(cid) % 10 in (0, 1)


def _token_ids(mm):
    """衍生物卡（卡表第 4 列卡包编号 8xxxx，比如 81001）：一套暗金风格里还带着主卡召唤/变出来的衍生物
    （风格 1010410 = 主卡 10124110 + 衍生物 86224110 及复刻），它们只在「装备了暗金风格的主卡」做出来时才跟着
    显示暗金框；不能给它们补「没装备风格也用暗金框」（2026-12-02 用户：「有些没有暗金框的也显示了暗金框」）。
    复刻版（第 2 列指向原卡）按原卡算。"""
    try:
        cm = {r[0]: r for r in mm.table('CardMaster')}
    except Exception:
        return set()
    out = set()
    for cid, r in cm.items():
        base = cm.get(r[1], r)
        try:
            if int(base[3]) >= 80000:
                out.add(cid)
        except (TypeError, ValueError, IndexError):
            pass
    return out


def gold_base_cards(mm):
    """有暗金框版本的卡，按普通卡 ID（CardMaster[6] NormalCardId）归并：界面上按这张卡逐张选要不要暗金框。"""
    cm = {r[0]: r for r in mm.table('CardMaster')}
    return {cm[c][6] if c in cm else c for c in gold_cards(mm)}


def gold_cards(mm):
    """有暗金框版本的卡 ID 集合（资源索引里存在 FrameId=101 风格行的主卡本身，不含纹章/激奏、衍生物等关联卡）。"""
    csr = mm.table('CardStyleResource')
    tokens = _token_ids(mm)
    return {r[1] for r in csr if r[4] == GOLD_FRAME and is_main_card(r[1]) and r[1] not in tokens}


def apply_to_master(mm, want=None):
    """把暗金框写进主数据，返回新增的行数（0 表示没有要补的）。
    want：要暗金框的普通卡 ID（界面上逐张选；同一张卡的普通版、闪卡版、欢迎卡等按 CardMaster[6] NormalCardId 一起补）。
    None = 所有有暗金版本的卡（原来的全局开关；2026-12-07 用户：「暗金框应该是每张卡区分，不是用一个开关所有的，
    这样原版卡面也会误出现暗金框」，界面已改成逐张选，只有旧调用会传 None）。"""
    rows = [list(r) for r in mm.table('CardStyleResource')]
    tokens = _token_ids(mm)
    cm = {r[0]: r for r in mm.table('CardMaster')}
    cards = {r[1] for r in rows if r[4] == GOLD_FRAME and is_main_card(r[1]) and r[1] not in tokens}
    if want is not None:
        want = {int(c) for c in want}
        cards = {c for c in cards if c in want or (c in cm and cm[c][6] in want)}
    if not cards:
        return 0
    have = {(r[0], r[1]) for r in rows}
    add = []
    for cid in sorted(cards):
        src = next((r for r in rows if r[1] == cid and r[4] == GOLD_FRAME), None)
        if src is None:
            continue
        for sid in SENTINELS:
            if (sid, cid) in have:
                continue
            nr = list(src)
            nr[0] = sid             # 哨兵 StyleId，让「没装备风格」也能查到这一行
            nr[4] = GOLD_FRAME      # 暗金框
            # 只借暗金框，卡面还用卡自己的：官方暗金/基础风格行的插画是风格插画（…02），不是卡的默认插画（…00）。
            # 原来整行照抄，没装风格的暗金卡全被显示成风格插画（2026-12-07 用户朋友：「没有替换正义的卡面风格，
            # 但是他被替换成了别的卡面风格」），卡面互换、风格替换对这些卡也失效
            c = cm.get(cid)
            if c is not None:
                nr[2] = c[2]        # CardResourceId：卡默认的资源（之后的风格/异画替换由 sync_sentinels 跟上）
                nr[3] = c[4]        # CardTextId：卡默认的文本
            nr[5] = 0               # StyleEffectId：没装风格没有风格特效
            add.append(nr)
            have.add((sid, cid))
    if not add:
        return 0
    # 这张表按 StyleId 分组（实测升序），新加的哨兵行排在最前；同组内保持原顺序
    rows = add + rows
    rows.sort(key=lambda r: r[0])
    mm.set_table('CardStyleResource', rows, high=True)
    return len(add)


# ---------------------------------------------------------------- 兑换券专属入场特效（2026-12-17）
# 兑换券换来的卡牌风格在 CardStyleResource[5] StyleEffectId 里带一个专属的落场特效编号（只有兑换券风格有，
# 28 张卡；六法则没有）。出牌时游戏按 (卡ID, 卡主人装备的风格) 查这一行（View.bytes PutCardFromHandVfx /
# SetCardToPlayOppoVfx / TransformVfx 的构造函数），编号不为 0 就加载 Battle/Effect/Prefab/cmn_card_set_{编号}_2，
# 高画质再加 _3（SetCardToPlayAllyVfx.PlayStyleFrameEffect 等）。没装风格时查的是 CardStyleId.None 哨兵，
# 和暗金框同一个办法：给选中的卡补（或在暗金框补过的）哨兵行填上这个编号，不用改游戏代码。
# 哨兵行 FrameId 保持 0（不开暗金框时），战场/手牌卡框按 FrameId 0 走默认框，和查不到一样。

def _starter_map(mm):
    try:
        return {r[0]: r[1] for r in mm.table('StarterCardIdMapper')}
    except Exception:
        return {}


def _setfx_count(mm):
    """{普通卡 ID: {特效编号: 出现次数}}。只由主数据决定，记在主数据对象上（界面每秒要用几次，重新解两张表要十几毫秒）；
    set_table 改过的不记。返回的不要改。"""
    keep = getattr(mm, 'changed', True) == {}
    cnt = getattr(mm, '_setfx_count', None) if keep else None
    if cnt is not None:
        return cnt
    cnt = {}
    csr = mm.table('CardStyleResource')
    cm = {r[0]: r for r in mm.table('CardMaster')}
    tokens = _token_ids(mm)
    starter = _starter_map(mm)
    for r in csr:
        fx, cid = r[5], r[1]
        if not fx or r[0] in SENTINELS:
            continue
        if is_main_card(cid) and cid not in tokens:
            base = cm[cid][6] if cid in cm else cid
        elif cid in starter and starter[cid] in cm:
            base = cm[starter[cid]][6]
        else:
            continue
        c = cnt.setdefault(base, {})
        c[fx] = c.get(fx, 0) + 1
    if keep:
        mm._setfx_count = cnt
    return cnt


def setfx_cards(mm, exists=None):
    """有兑换券专属入场特效的卡：{普通卡 ID: 特效编号}。exists(编号) 判断 cmn_card_set_{编号}_2 在不在资源索引里：
    官方数据个别行填了不存在的编号（拉拉安瑟姆的欢迎卡 10804000），同一张卡取存在且出现最多的那个。"""
    out = {}
    for base, c in _setfx_count(mm).items():
        ok = [f for f in c if exists is None or exists(f)]
        if ok:
            out[base] = max(ok, key=lambda f: (c[f], -f))
    return out


def apply_setfx(mm, want, exists=None):
    """给 want（普通卡 ID）里有兑换券特效的卡补哨兵行的 StyleEffectId，返回改/加的行数。
    要在 apply_to_master（暗金框）之后调用：暗金框补过的哨兵行直接填编号，没有的新加一行（FrameId 0）。
    覆盖这张卡的普通/闪卡/欢迎卡（按 CardMaster[6]）和初始卡组副本（StarterCardIdMapper 指向它的卡），
    不碰纹章/激奏和其它衍生物。"""
    fxmap = setfx_cards(mm, exists)
    want = {int(c) for c in want or []} & set(fxmap)
    if not want:
        return 0
    rows = [list(r) for r in mm.table('CardStyleResource')]
    cm = {r[0]: r for r in mm.table('CardMaster')}
    tokens = _token_ids(mm)
    starter = _starter_map(mm)
    targets = {}
    for cid, c in cm.items():
        if is_main_card(cid) and cid not in tokens and c[6] in want:
            targets[cid] = fxmap[c[6]]
        elif cid in starter and starter[cid] in cm and cm[starter[cid]][6] in want:
            targets[cid] = fxmap[cm[starter[cid]][6]]
    # 只给官方风格里带特效的那些卡号补（欢迎卡等官方本来就在风格里），别的同名卡不动
    styled = {r[1] for r in rows if r[5] and r[0] not in SENTINELS}
    targets = {c: f for c, f in targets.items() if c in styled}
    have = {(r[0], r[1]): r for r in rows}
    n, add = 0, []
    for cid in sorted(targets):
        fx = targets[cid]
        for sid in SENTINELS:
            r = have.get((sid, cid))
            if r is not None:
                if r[5] != fx:
                    r[5] = fx
                    n += 1
                continue
            c = cm[cid]
            tmpl = next(x for x in rows if x[1] == cid)
            nr = list(tmpl)
            nr[0], nr[2], nr[3], nr[4], nr[5] = sid, c[2], c[4], 0, fx
            add.append(nr)
            have[(sid, cid)] = nr
    if not n and not add:
        return 0
    rows = add + rows
    rows.sort(key=lambda r: r[0])
    mm.set_table('CardStyleResource', rows, high=True)
    return n + len(add)


def sync_sentinels(mm):
    """哨兵行（StyleId 0/-1）的卡面资源跟上 CardMaster 最终的资源：卡牌风格替换只改 CardMaster[2]，
    暗金卡没装风格时游戏查到的是哨兵行，不跟上的话风格替换对暗金卡不生效。返回改了的行数。"""
    rows = mm.table('CardStyleResource')
    cm = {r[0]: r for r in mm.table('CardMaster')}
    n = 0
    for r in rows:
        if r[0] in SENTINELS:
            c = cm.get(r[1])
            if c is not None and r[2] != c[2]:
                r[2] = c[2]
                n += 1
    if n:
        mm.set_table('CardStyleResource', rows, high=True)
    return n
