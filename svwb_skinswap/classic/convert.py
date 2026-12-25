"""一代主战者：Spine 3.8 JSON → 4.2 JSON，骨骼摆放、动作改成二代的名字、对手进化的位置。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import json
import math
import re

from ._base import (SPINE_VERSION, _jcopy)


# ------------------------------------------------------------------ Spine 3.8 JSON → 4.2 JSON
def _wrap180(d):
    """把角度差折到 [-180, 180]（3.8 的旋转时间轴按最短路径插值，4.x 直接线性插值）。"""
    return d - (16384 - int(16384.499999999996 - d / 360)) * 360


def _bezier(key, t1, t2, v1s, v2s):
    """3.8 的归一化贝塞尔 (c1,c2,c3,c4) → 4.x 每个通道的 [cx1, cy1, cx2, cy2]（时间/数值的绝对坐标）。"""
    c = key.get('curve')
    if isinstance(c, list):
        c1, c2, c3, c4 = (list(c) + [0, 0, 1, 1])[:4]
    else:
        c1, c2, c3, c4 = c, key.get('c2', 0), key.get('c3', 1), key.get('c4', 1)
    dt = t2 - t1
    out = []
    for v1, v2 in zip(v1s, v2s):
        dv = v2 - v1
        out += [round(t1 + c1 * dt, 5), round(v1 + c2 * dv, 5), round(t1 + c3 * dt, 5), round(v1 + c4 * dv, 5)]
    return out


def _curve_timeline(keys, getter, setter):
    """通用：逐帧取各通道数值（getter），写出 4.x 关键帧（setter），并换算曲线。"""
    out = []
    vals = [getter(k) for k in keys]
    for i, k in enumerate(keys):
        nk = {}
        t = k.get('time', 0)
        if t:
            nk['time'] = t
        setter(nk, vals[i])
        c = k.get('curve')
        if c is not None and i + 1 < len(keys):
            if c == 'stepped':
                nk['curve'] = 'stepped'
            else:
                nk['curve'] = _bezier(k, t, keys[i + 1].get('time', 0), vals[i], vals[i + 1])
        out.append(nk)
    return out


def _color4(hexs):
    hexs = (hexs or 'ffffffff').ljust(8, 'f')
    return [int(hexs[i:i + 2], 16) / 255 for i in range(0, 8, 2)]


def _color3(hexs):
    hexs = (hexs or 'ffffff')[:6].ljust(6, 'f')
    return [int(hexs[i:i + 2], 16) / 255 for i in range(0, 6, 2)]


def _rotate(keys):
    vals, prev = [], None
    for k in keys:
        a = k.get('angle', 0)
        if prev is not None:
            a = prev + _wrap180(a - prev)
        vals.append(a)
        prev = a
    ks = [dict(k, _v=v) for k, v in zip(keys, vals)]
    return _curve_timeline(ks, lambda k: [k['_v']], lambda nk, v: nk.__setitem__('value', round(v[0], 4)))


def _xy(keys, default):
    def setter(nk, v):
        nk['x'], nk['y'] = v
    return _curve_timeline(keys, lambda k: [k.get('x', default), k.get('y', default)], setter)


def _convert_animation(a):
    out = {}
    if 'slots' in a:
        slots = {}
        for sn, tls in a['slots'].items():
            s = {}
            for tn, keys in tls.items():
                if tn == 'attachment':
                    s['attachment'] = [{k2: v for k2, v in k.items() if k2 in ('time', 'name')} for k in keys]
                elif tn == 'color':
                    s['rgba'] = _curve_timeline(keys, lambda k: _color4(k.get('color')),
                                                lambda nk, v, keys=keys: None)
                    for nk, k in zip(s['rgba'], keys):
                        nk['color'] = k.get('color', 'ffffffff')
                elif tn == 'twoColor':
                    s['rgba2'] = _curve_timeline(keys, lambda k: _color4(k.get('light')) + _color3(k.get('dark')),
                                                 lambda nk, v: None)
                    for nk, k in zip(s['rgba2'], keys):
                        nk['light'] = k.get('light', 'ffffffff')
                        nk['dark'] = k.get('dark', 'ffffff')
            slots[sn] = s
        out['slots'] = slots
    if 'bones' in a:
        bones = {}
        for bn, tls in a['bones'].items():
            b = {}
            for tn, keys in tls.items():
                if tn == 'rotate':
                    b['rotate'] = _rotate(keys)
                elif tn in ('translate', 'shear'):
                    b[tn] = _xy(keys, 0)
                elif tn == 'scale':
                    b[tn] = _xy(keys, 1)
            bones[bn] = b
        out['bones'] = bones
    if 'ik' in a:
        ik = {}
        for n, keys in a['ik'].items():
            def setter(nk, v, src=None):
                nk['mix'], nk['softness'] = v
            tl = _curve_timeline(keys, lambda k: [k.get('mix', 1), k.get('softness', 0)], setter)
            for nk, k in zip(tl, keys):
                for f in ('bendPositive', 'compress', 'stretch'):
                    if f in k:
                        nk[f] = k[f]
            ik[n] = tl
        out['ik'] = ik
    if 'transform' in a:
        tr = {}
        for n, keys in a['transform'].items():
            def setter(nk, v):
                nk['mixRotate'], nk['mixX'], nk['mixY'], nk['mixScaleX'], nk['mixScaleY'], nk['mixShearY'] = v
            tr[n] = _curve_timeline(keys, lambda k: [k.get('rotateMix', 1), k.get('translateMix', 1), k.get('translateMix', 1),
                                                     k.get('scaleMix', 1), k.get('scaleMix', 1), k.get('shearMix', 1)], setter)
        out['transform'] = tr
    if 'path' in a:
        pa = {}
        for n, tls in a['path'].items():
            p = {}
            for tn, keys in tls.items():
                if tn in ('position', 'spacing'):
                    p[tn] = _curve_timeline(keys, lambda k, tn=tn: [k.get(tn, 0)],
                                            lambda nk, v: nk.__setitem__('value', v[0]))
                elif tn == 'mix':
                    def setter(nk, v):
                        nk['mixRotate'], nk['mixX'], nk['mixY'] = v
                    p['mix'] = _curve_timeline(keys, lambda k: [k.get('rotateMix', 1), k.get('translateMix', 1),
                                                                k.get('translateMix', 1)], setter)
            pa[n] = p
        out['path'] = pa
    deform = a.get('deform') or a.get('ffd')
    if deform:
        att = {}
        for skin, slots in deform.items():
            for sn, atts in slots.items():
                for an, keys in atts.items():
                    tl = []
                    for i, k in enumerate(keys):       # 形变只有一个通道：每段从 0 走到 1
                        nk = {}
                        t = k.get('time', 0)
                        if t:
                            nk['time'] = t
                        for f in ('offset', 'vertices'):
                            if f in k:
                                nk[f] = k[f]
                        c = k.get('curve')
                        if c is not None and i + 1 < len(keys):
                            nk['curve'] = 'stepped' if c == 'stepped' else _bezier(k, t, keys[i + 1].get('time', 0), [0], [1])
                        tl.append(nk)
                    att.setdefault(skin, {}).setdefault(sn, {})[an] = {'deform': tl}
        out['attachments'] = att
    do = a.get('drawOrder') or a.get('draworder')
    if do:
        out['drawOrder'] = do
    if 'umaFront' in a:                          # 赛马娘手臂提到最前的标记，写出骨骼前由 uma_front 转成 drawOrder
        out['umaFront'] = a['umaFront']
    if 'events' in a:
        out['events'] = a['events']
    return out


def convert_skeleton(d, extra_skins=('JP', 'US')):
    """Spine 3.8 的骨骼 JSON（dict）→ 4.2 的 JSON（dict）。extra_skins：额外补的空皮肤（二代按 ID 调 SetSkin）。"""
    d = _jcopy(d)
    sk = d.get('skeleton', {})
    if str(sk.get('spine') or '').startswith('4.'):
        return _normalize_4x(d, extra_skins)
    out = {'skeleton': {k: sk[k] for k in ('hash', 'x', 'y', 'width', 'height') if k in sk}}
    out['skeleton']['spine'] = SPINE_VERSION
    bones = []
    for b in d.get('bones', []):
        b = dict(b)
        if 'transform' in b:
            b['inherit'] = b.pop('transform')
        bones.append(b)
    out['bones'] = bones
    out['slots'] = d.get('slots', [])
    if d.get('ik'):
        out['ik'] = d['ik']
    if d.get('transform'):
        trs = []
        for t in d['transform']:
            t = dict(t)
            rm, tm, sm, hm = (t.pop(k, 1) for k in ('rotateMix', 'translateMix', 'scaleMix', 'shearMix'))
            t.update(mixRotate=rm, mixX=tm, mixY=tm, mixScaleX=sm, mixScaleY=sm, mixShearY=hm)
            trs.append(t)
        out['transform'] = trs
    if d.get('path'):
        ps = []
        for p in d['path']:
            p = dict(p)
            rm, tm = p.pop('rotateMix', 1), p.pop('translateMix', 1)
            p.update(mixRotate=rm, mixX=tm, mixY=tm)
            ps.append(p)
        out['path'] = ps
    skins = d.get('skins', [])
    if isinstance(skins, dict):                       # 3.7 及以前：{皮肤名: {槽: {附件}}}
        skins = [{'name': n, 'attachments': a} for n, a in skins.items()]
    for s in skins:
        for sl in s.get('attachments', {}).values():
            for att in sl.values():
                if att.get('type') == 'linkedmesh' and 'deform' in att:
                    att['timelines'] = att.pop('deform')
    have = {s['name'] for s in skins}
    # 一代有的主战者把表情脸（眼睛、嘴）放在 skin_01、skin_02…（按台词的 face_id 切换），default 里只有身体。
    # 二代只会 SetSkin("JP"/"US")，补的皮肤里放第一套表情（待机用的 face 1），不然脸是空的
    face = next((s for s in skins if s['name'] == 'skin_01'), None)
    for n in extra_skins:
        if n not in have:
            skins.append({'name': n, 'attachments': _jcopy(face.get('attachments', {})) if face else {}})
    if face and extra_skins:
        # default 里也放一份：游戏对编号带 10000 的怀旧皮肤和 1105、100012 用 SetSkin("default")（spine.leader_skin_mode），
        # 只补 JP/US 时放在这些皮肤上的一代主战者没有脸（2026-12-08 伊莉丝的 1P 脸都没了，一代伊莉丝 7 的脸只在 skin_01）。
        # 同一插槽同名的以 skin_01 为准，和 JP 皮肤（先找 JP、找不到再找 default）显示的一样
        dflt = next((s for s in skins if s['name'] == 'default'), None)
        if dflt is None:
            dflt = {'name': 'default', 'attachments': {}}
            skins.insert(0, dflt)
        for sn, atts in (face.get('attachments') or {}).items():
            dflt.setdefault('attachments', {}).setdefault(sn, {}).update(_jcopy(atts))
    out['skins'] = skins
    if d.get('events'):
        out['events'] = d['events']
    out['animations'] = {n: _convert_animation(a) for n, a in d.get('animations', {}).items()}
    if face:
        for a in out['animations'].values():      # 形变动作按皮肤名找附件：skin_01 的也给补的皮肤一份
            att = a.get('attachments')
            if att and 'skin_01' in att:
                for n in extra_skins:
                    if n not in have:
                        att[n] = _jcopy(att['skin_01'])
                if extra_skins:                   # default 也合并一份（同上）
                    for sn, v in att['skin_01'].items():
                        att.setdefault('default', {}).setdefault(sn, {}).update(_jcopy(v))
    return out


def _normalize_4x(d, extra_skins=('JP', 'US')):
    """Spine 4.0～4.2 导出的骨骼 JSON（Mod 制作器里玩家自己的骨骼）：格式和 4.2 基本一样，只补齐 4.2 的写法
    （骨骼 transform → inherit）和二代要的空皮肤，动作、约束原样保留。"""
    sk = d.get('skeleton', {})
    sk['spine'] = SPINE_VERSION
    for b in d.get('bones', []):
        if 'transform' in b and 'inherit' not in b:
            b['inherit'] = b.pop('transform')
    skins = d.get('skins', [])
    if isinstance(skins, dict):
        skins = [{'name': n, 'attachments': a} for n, a in skins.items()]
    have = {s['name'] for s in skins}
    face = next((s for s in skins if s['name'] == 'skin_01'), None)
    for n in extra_skins:
        if n not in have:
            skins.append({'name': n, 'attachments': _jcopy(face.get('attachments', {})) if face else {}})
    d['skins'] = skins
    d.setdefault('animations', {})
    return d


def attachment_region(att, key):
    """带贴图附件实际用的图集区域名：path → name → 附件名（和 Spine 4.2 SkeletonJson 一样；一代 3.8 有的附件
    把区域写在 name 里，如 face2 → face_01_2）。"""
    return att.get('path') or att.get('name') or key


def trim_region_names(sv1, atlas_text):
    """去掉图集区域名和附件 path 两端的空格，返回 (骨骼, 图集文本)（骨骼原地改）。
    一代有区域名末尾多一个空格的（洛拉米亚 2808 的 ex_waist_acc_L_2、ex_waistweapon_L_1，光辉妖精 3201 的 fx_light_yellow）：
    一代的 3.8 运行时连空格一起比对，能对上；二代的 4.2 读图集时去掉了空格，骨骼里的 path 还带着，就找不到区域，
    整个骨骼加载失败（开局立绘、战斗模型、进化都不显示，2026-12-08 出现过）。我们重打包图集时也是按去空格的名字
    判断用没用到，会把这几块当成没用的丢掉。附件名（动作里引用的键）不动，只补一个去掉空格的 path。"""
    for sk in sv1.get('skins') or []:
        atts = sk.get('attachments') if isinstance(sk, dict) and 'attachments' in sk else (sk if isinstance(sk, dict) else {})
        for aa in (atts or {}).values():
            if not isinstance(aa, dict):
                continue
            for n, a in aa.items():
                if not isinstance(a, dict) or a.get('type', 'region') not in ('region', 'mesh', 'linkedmesh'):
                    continue
                pth = attachment_region(a, n)
                if isinstance(pth, str) and pth != pth.strip():
                    a['path'] = pth.strip()
    lines = atlas_text.replace('\r\n', '\n').split('\n')
    changed = False
    for i, ln in enumerate(lines):
        if ln.strip() and ':' not in ln and not ln.startswith((' ', '\t')) and ln != ln.strip():
            lines[i] = ln.strip()
            changed = True
    return sv1, ('\n'.join(lines) if changed else atlas_text)


def _flatten_single_atlas_page(atlas_text):
    """把把同一张大贴图拆成多页头部的 Spine .atlas（如 3308 艾希连德凛克的 class_3308.png + class_3308_Multiply.png）
    合并回唯一的第 1 页：二代只有一个同名材质，多页会让第 2 页区域丢材质且后续改 size: 只改到第 1 页导致 UV 错位。"""
    lines = atlas_text.replace('\r\n', '\n').split('\n')
    pages = [i for i, ln in enumerate(lines) if ln.strip().lower().endswith('.png')]
    if len(pages) <= 1:
        return atlas_text
    sizes = []
    for pi in pages:
        sz = next((ln.split(':', 1)[1].replace(' ', '') for ln in lines[pi + 1:pi + 7] if ln.strip().lower().startswith('size:')), None)
        sizes.append(sz)
    if not sizes[0] or any(s != sizes[0] for s in sizes[1:]):
        return atlas_text
    out = []
    i = 0
    first_done = False
    while i < len(lines):
        ln = lines[i]
        if ln.strip().lower().endswith('.png'):
            if not first_done:
                first_done = True
                out.append(ln)
                i += 1
                continue
            if out and not out[-1].strip():
                out.pop()
            i += 1
            while i < len(lines) and (not lines[i].strip() or ':' in lines[i]) and not lines[i].startswith(' '):
                i += 1
            continue
        out.append(ln)
        i += 1
    return '\n'.join(out)


def rename_atlas_page(atlas_text, new_page, size=None):
    """把 atlas 里唯一一页的图片名换成 new_page（二代按材质贴图名对页；若原图集带冗余同名页头则一并合并成单页）。
    size=(w, h)：同时把 size: 行改成实际贴图尺寸——经典包里有声明 8192 但贴图只有 4096 的旧包，
    声明与实际不一致时运行时按声明算 UV/绑定，会出紫块或错位（2026-12-03 现象：放大变成一片紫色）。"""
    lines = _flatten_single_atlas_page(atlas_text).replace('\r\n', '\n').split('\n')
    for i, ln in enumerate(lines):
        if ln.strip():
            if ln.strip().endswith('.png'):
                lines[i] = new_page
            break
    if size and size[0] > 0 and size[1] > 0:
        for i, ln in enumerate(lines):
            if ln.strip().lower().startswith('size:'):
                lines[i] = 'size: %d,%d' % (int(size[0]), int(size[1]))
                break
    return '\n'.join(lines)


def dumps(d):
    return json.dumps(d, ensure_ascii=False, separators=(',', ':'))


def skeleton_payload(skel, base):
    """写进游戏的骨骼：(资源名, TextAsset 内容)。默认转成和原版一样的二进制 base.skel（2026-12-10：游戏在线程池里异步
    加载 JSON 骨骼会静默失败，开局弹「未能正常跳转」；原版 223 个立绘/模型全是二进制）。转不了时退回 JSON（base.json），
    写日志。TextAsset 的内容在 UnityPy 里是字符串，二进制按 surrogateescape 放进去，保存时原样写回字节。"""
    from .. import skelbin
    clean = {k: v for k, v in skel.items() if not str(k).startswith('_')}
    try:
        return base + '.skel', skelbin.json_to_skel(clean).decode('utf-8', 'surrogateescape')
    except Exception as ex:
        print(f'[一代主战者] {base}：骨骼转二进制失败（{ex!r}），这一个还用 JSON', flush=True)
        return base + '.json', dumps(skel)


def payload_name(payload, base):
    """skeleton_payload 生成的内容对应的资源名（重试时沿用）。"""
    return base + ('.json' if str(payload).lstrip().startswith('{') else '.skel')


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
    d = convert_skeleton(sv1_json if isinstance(sv1_json, dict) else json.loads(sv1_json), skins)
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
    have = set(src)
    out, src_of = {}, {}
    for n in wb_anims:
        a = (anim_map or {}).get(n)
        if a not in have:
            # anim_map：Mod 制作器里指定的对应（玩家自己的骨骼动作名和一代对不上）；没指定的按一代的规则找
            a = anim_source(n, have, emote)
        src_of[n] = a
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


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .pack import (add_vs_clip)  # noqa: E402
from .paint import (_alpha_box)  # noqa: E402
from .fx import (_anim_duration, merge_bg)  # noqa: E402
from .voice import (VOICE_MAP)  # noqa: E402
