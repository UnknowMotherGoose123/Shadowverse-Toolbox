"""初代影之诗（怀旧服）主战者 → 二代。

一代主战者是 Spine 3.8 的 JSON 骨骼，二代用 Spine 4.2 运行库。二代游戏按骨骼文本资源的名字判断格式
（名字里带 ".skel" 按二进制读，否则按 JSON 读，见 il2cpp 的 SkeletonDataAsset.GetSkeletonData），
所以这里把 3.8 的 JSON 转成 4.2 的 JSON，换进目标皮肤的模型包即可。
"""
import copy
import functools
import json
import math
import re
import threading

SPINE_VERSION = '4.2.38'
ALGO_VER = 'classic-2026.12.19-1'     # 生成算法有变化时改这里，让结果缓存失效（2026-12-19-1 进化时不再叠被替换的二代主战者自己的特效（WB_EVO_FX）；2026-12-18-4 进化时头顶（含头发帽子）统一放在离屏幕上沿 15% 处，下半身没画的几位放大到切口出屏，背景底图往下补长；-2 扣减 root 原点偏差并按全身居中右侧全景目标重标定 175 位 AUTO_EVO_TUNE，保证放大右移且完整显示全身；-1 为缺乏右移放大进化构图的一代主战者自动补齐 evo_tune 平移/缩放，同步补偿 noScale/onlyTranslation/相对变换约束防止骨骼扭曲；12-10-3 结算动作首尾 0.35 秒接上待机第一帧（bridge_to_idle，进结算、胜利接循环不再跳）；12-10-2 结算失败动作播完不再定格，在最后姿势上叠加待机动作（lose_then_idle）；12-10-1 骨骼改写成和原版一样的二进制 .skel（JSON 骨骼在游戏的异步加载里会静默失败，开局「未能正常跳转」）；12-09-1 对手进化结尾已经回到待机姿势时不再定住 0.4 秒（萝拉进化完「顿一下」），只差一点网格形变时过渡 0.1 秒；12-08-9 洛拉米亚我方进化时人物右移上移（EVO_TUNE）；赛马娘进化背景改回原版进化整帧（不用 192 像素的模糊背景层）；附件区域名按 path→name→附件名取（入场立绘图集精简误删 44 位一代的表情脸，开局「未能正常跳转」）+ 写骨骼前删掉找不到区域的附件 + 有剪裁附件时打开模型的剪裁开关（洛拉米亚进化绿条）；12-08-8 区域名两端的空格去掉（洛拉米亚、光辉妖精开局立绘和战斗模型加载失败）；12-08-7 称赞/道歉照官方怀旧皮肤对到一代 3/4 号（语音、动作、字幕一起换）；12-08-6 二次换算时共用的动作只缩放一次（放在怀旧巴巴洛丝等比例不同的目标上，受伤动作被乘 5 遍、一代巴巴洛丝受击时脸部扭曲）；12-08-5 双形态语音：圣辉女剑士进化后表情/投降/胜利改播进化形态台词（语音包加 *_evol 新事件，进化后动作改事件名，数据在 data/classic_evo_voice.zip）；12-08-2 圣辉女剑士等带 z_ 动作的一代主战者加进化后版本动作 *_evol（配合 hotfix 进化后立绘补丁）；12-08-3 进化后再进化（第 4 次 / 豪华皮肤第 2 次起播 10_extra_a1）也加进化后版本，不再闪回面罩放下；12-07：全9赛马娘vcol真修嘴+仅赛马娘进化缩放1.32 + 东海帝皇60fps待机/30fps表情；-9 待机帧统一裁切偶数对齐消抖 + 仅赛马娘结算放大底部贴齐；-10 头部框被长发撑大时改用脸框摆放（1602 蒂欧涅头被推出头像框）；12-08-1 对手进化不再叠成两层（换身体/特写段判断改按实际显示状态，卡缇亚、巴妮等）；-4 表情脸也合并进 default 皮肤（放在怀旧皮肤等用 default 的目标上时一代伊莉丝没脸））


def _jcopy(o):
    """JSON 结构（dict / list / 标量）的深拷贝，比 copy.deepcopy 快几倍（一项一代模型生成里约 3 秒，2026-12-11 提速）。
    骨骼数据都来自 json.loads，没有共享的子对象；遇到别的可变类型退回 copy.deepcopy。"""
    t = type(o)
    if t is dict:
        return {k: _jcopy(v) for k, v in o.items()}
    if t is list:
        return [_jcopy(v) for v in o]
    if t in (str, int, float, bool) or o is None:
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
    step = -(-h // n)

    def one(y0):
        y1 = min(h, y0 + step)
        a, b = max(0, y0 - pad), min(h, y1 + pad)
        return img.crop((0, a, w, b)).filter(flt).crop((0, y0 - a, w, y1 - a))
    with ThreadPoolExecutor(max_workers=n) as ex:
        parts = list(ex.map(one, range(0, h, step)))
    out = Image.new(img.mode, img.size)
    y = 0
    for part in parts:
        out.paste(part, (0, y))
        y += part.size[1]
    return out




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
        # 只补 JP/US 时放在这些皮肤上的一代主战者没有脸（2026-12-08 用户：「伊莉丝的 1P 脸都没了」，一代伊莉丝 7 的脸只在 skin_01）。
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
    整个骨骼加载失败（开局立绘、战斗模型、进化都不显示，2026-12-08 用户截图）。我们重打包图集时也是按去空格的名字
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
    声明与实际不一致时运行时按声明算 UV/绑定，会出紫块或错位（2026-12-03 用户反馈「放大变成一片紫色」）。"""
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
    from . import skelbin
    clean = {k: v for k, v in skel.items() if not str(k).startswith('_')}
    try:
        return base + '.skel', skelbin.json_to_skel(clean).decode('utf-8', 'surrogateescape')
    except Exception as ex:
        print(f'[一代主战者] {base}：骨骼转二进制失败（{ex!r}），这一个还用 JSON', flush=True)
        return base + '.json', dumps(skel)


def payload_name(payload, base):
    """skeleton_payload 生成的内容对应的资源名（重试时沿用）。"""
    return base + ('.json' if str(payload).lstrip().startswith('{') else '.skel')


# ------------------------------------------------------------------ 数据包（.svpack）
import io  # noqa: E402
import os  # noqa: E402
import threading  # noqa: E402
import zipfile  # noqa: E402

PACK_KIND = 'shadowverse-classic-leaders'
CLASS_ZH = {0: '中立', 1: '精灵', 2: '皇家护卫', 3: '巫师', 4: '龙族', 5: '死灵法师', 6: '吸血鬼', 7: '主教', 8: '复仇者', 99: '其他'}


class Pack:
    """一代主战者数据包（zip），支持单包或 [主包, 补充包1, ...] 叠加（后层文件与元数据覆盖前层）。"""

    def __init__(self, path, patches=None):
        if isinstance(path, (list, tuple)):
            paths = [p for p in path if p]
        else:
            paths = [path] + [p for p in (patches or ()) if p]
        if not paths:
            raise ValueError('没有提供数据包路径')
        self.path = paths[0]
        self.paths = list(paths)
        self._layers = []
        for p in paths:
            zf = zipfile.ZipFile(p)
            m = json.loads(zf.read('pack.json').decode('utf-8'))
            if m.get('kind') != PACK_KIND:
                zf.close()
                raise ValueError('不是一代主战者数据包')
            self._layers.append((p, zf, m, threading.Lock()))
        self._zf = self._layers[0][1]
        merged_leaders = {}
        order_ids = []
        base_meta = dict(self._layers[0][2])
        patch_notes = []
        for idx, (_p, _zf, m, _lk) in enumerate(self._layers):
            for L in m.get('leaders', []):
                lid = str(L['id'])
                if lid not in merged_leaders:
                    order_ids.append(lid)
                    merged_leaders[lid] = _jcopy(L)
                else:
                    cur = merged_leaders[lid]
                    for k, v in L.items():
                        if k == 'files' and isinstance(v, dict) and isinstance(cur.get('files'), dict):
                            cur['files'] = {**cur['files'], **v}
                        else:
                            cur[k] = _jcopy(v)
            if idx > 0 and m.get('upscaled'):
                patch_notes.append(str(m.get('upscaled')))
        base_meta['leaders'] = [merged_leaders[lid] for lid in order_ids]
        if patch_notes:
            u0 = str(base_meta.get('upscaled') or '').strip()
            base_meta['upscaled'] = u0 + ('\n' if u0 else '') + '\n'.join(patch_notes)
        if any(m.get('idle') for _, _, m, _ in self._layers):
            base_meta['idle'] = True
        self.meta = base_meta
        self.leaders = merged_leaders
        idents = []
        for p, _zf, m, _lk in self._layers:
            st = os.stat(p)
            idents.append(f'{st.st_size}-{int(st.st_mtime)}-{m.get("made", "")}')
        self.ident = '|'.join(idents)

    def read(self, name):
        for _p, zf, _m, lk in reversed(self._layers):
            try:
                zf.getinfo(name)
            except KeyError:
                continue
            with lk:
                return zf.read(name)
        raise KeyError(name)

    def has(self, name):
        for _p, zf, _m, lk in reversed(self._layers):
            try:
                zf.getinfo(name)
                return True
            except KeyError:
                continue
        return False

    def image(self, name):
        from PIL import Image
        im = Image.open(io.BytesIO(self.read(name)))
        if im.format == 'WEBP' and getattr(im, 'rawmode', '') == 'RGBA':
            # 2026-12-20 省内存：Pillow 读 WebP 时解码器的两块画布、解出的数据、图片、转换后的拷贝同时都在，
            # 一张 8192×8192 的图要 1.2 GB；这里解完立刻放掉解码器，图片直接用解出的数据，不再拷贝（像素完全一样）
            try:
                dec, im._decoder = im._decoder, None
                data = dec.get_next()[0]
                del dec
                return Image.frombuffer('RGBA', im.size, data, 'raw', 'RGBA', 0, 1)
            except Exception:                        # 别的 Pillow 版本内部不一样：照原来的方式读
                im = Image.open(io.BytesIO(self.read(name)))
        im.load()
        return im.convert('RGBA')

    def close(self):
        for _p, zf, _m, _lk in self._layers:
            try:
                zf.close()
            except Exception:
                pass


def leader_name(L):
    n = L.get('name') or {}
    return n.get('chs') or n.get('cht') or n.get('jpn') or str(L['id'])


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


# 用户手动微调摆放（2026-12-08 用户：「在一代主战者的那个页面加一个分页面，可以自己调主战者的入场立绘和主战者头像
# 在框内位置，并且要提供预览图」）。每位一代主战者、class / vs 各一套：x、y 是偏移（单位 = 该界面的标准头高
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


# 一代「进化后立绘」（2026-12-08 用户：「圣辉女剑士在一代里有两套立绘，进化后头盔面罩是抬起来的；
# 现在换进二代后，进化后还是进化前的样子」）。一代 is_evolve_skin=1 的主战者（数据包里只有 3917）骨骼里另有一整套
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
            # （2026-12-01 用户反馈「结算会循环播放战败动画」）→ 播一遍，之后在最后的姿势上叠加待机动作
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
# （2026-12-07 用户截图：「对手的进化动画看不到人像」）。对手那几个动作里把头部往上、带着几乎整个人的骨骼换成
# 待机动作的时间轴，头部就一直在待机时框中心的位置（用户：「以头部为正中心播放」），手臂、头发、表情照常播进化动作。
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
    # 2026-12-08 用户：「进化动画被错误的播放了两层」（卡缇亚 3906：0.1 秒普通身体换成 ex_ 进化身体、1.3 秒换回，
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
        # 保持到这里为止，之后照原动作播（2026-12-08 用户核验：「1002、2605、3328 还有两层」）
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
            # 贞德 3307 的 EX1_*），一起保持就是普通身体 + 进化部件叠在一起（2026-12-08 用户核验：「2602 头部错位」「3307」）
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
    # 2026-12-08 用户核验「2602 头部错位」：以前人物根外面的这些一律藏掉，巴妮进化时换上的那套身体也被藏了，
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


# 对手进化（10_extra_b*）播完「卡一下」（2026-12-07 用户：所有一代主战者都有，对手进化时）。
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
    import math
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
        # 一代动作结尾已经回到待机首帧的姿势、也没有要淡入淡出的部件时不留过渡（2026-12-09 用户：对手的萝拉进化完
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
    （呼吸、头发、衣摆），重复到 total 秒左右才循环。2026-12-10 用户：「一代的主战还是有卡结算后的结算动画的问题」——
    以前用 hold_end 停在最后一帧，结算界面里人物一动不动，像卡住了；二代原版这里是 6～13 秒一轮、一直在动的循环。
    叠加：旋转/位移/错切 = 失败末值 + (待机(t) − 待机(0))，缩放按比例；曲线控制点的时间跟着平移、数值同样换算。
    插槽（眨眼换图、颜色）、网格形变、绘制顺序、约束不叠加，保持失败表演最后的样子（表情不被待机的眼睛盖掉）。
    待机太短/没有、或表演本身已经很长时，退回 hold_end。neg、idle 都不改（可能和别的动作名共用同一个 dict）。"""
    import math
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
    """结算动作（11_result_win、12_result_lose_loop）首尾接上待机第一帧的姿势（2026-12-10 用户：「让一代的主战结算
    跟二代主战一样，不要有卡动画的问题」）。游戏切结算动作是硬切（PlayResultMotion/PlayWinLoopMotion 过渡时间传 0）：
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
    # 2.5D 转脸的眼睛、帽子、头发各自跑开（2026-12-08 用户：「一代巴巴洛丝受击时会扭曲」）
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
        except Exception:
            cache[key] = 0
    return cache[key]


def is_chibi(leader, pack):
    """Q 版、小动物：立绘里人物明显比正常人矮（乌萨奇 478、大耳狗 338，正常人 820～900）。"""
    return 0 < figure_height(leader, pack) < FULL_FIGURE


# ------------------------------------------------------------------ 立绘里脸的位置
# 一代每位主战者都有一张脸部特写小图（thumb，128×128，带金框），是从全身立绘里截的。用它在全身立绘（base）里反查，
# 就知道脸在哪、多大。以前按「透明区域最高点」当头顶来裁，头顶飘着长发、翅膀、武器的（亡冥狩魂者、璐米欧儿等）
# 会把脸挤出画面。2026-12-01 对数据包 279 位全部核对过，都框在脸上。
FACE_WORK = 256          # 在缩到这么宽的立绘上找
FACE_INNER = (0.2, 0.2, 0.8, 0.8)   # 只用特写图中间这块（去掉金框和背景）


def _ncc_map(F, T):
    """零均值归一化互相关（FFT）：F 图 H×W，T 模板 h×w，返回每个左上角位置的相关度。"""
    import numpy as np
    H, W = F.shape
    h, w = T.shape
    sz = (H + h, W + w)
    t = T - T.mean()
    tn = np.sqrt((t ** 2).sum()) + 1e-9
    fF = np.fft.rfft2(F, sz)
    fo = np.conj(np.fft.rfft2(np.ones((h, w)), sz))
    corr = np.fft.irfft2(fF * np.conj(np.fft.rfft2(t, sz)), sz)[:H - h + 1, :W - w + 1]
    s1 = np.fft.irfft2(fF * fo, sz)[:H - h + 1, :W - w + 1]
    s2 = np.fft.irfft2(np.fft.rfft2(F ** 2, sz) * fo, sz)[:H - h + 1, :W - w + 1]
    var = np.maximum(s2 - s1 ** 2 / (h * w), 1e-6)
    return corr / (np.sqrt(var) * tn)


def face_box(base, thumb):
    """脸部特写 thumb 在全身立绘 base 里的位置 [x0, y0, x1, y1, 相关度]（base 像素），找不到返回 None。"""
    import numpy as np
    from PIL import Image

    def gray(im):
        c = Image.new('RGBA', im.size, (128, 128, 128, 255))
        c.alpha_composite(_rgba(im))
        return np.asarray(c.convert('L'), np.float64)
    k = FACE_WORK / base.width
    F = gray(base.resize((FACE_WORK, max(1, round(base.height * k))), Image.BILINEAR))
    tw, th = thumb.size
    tin = thumb.crop((int(FACE_INNER[0] * tw), int(FACE_INNER[1] * th), int(FACE_INNER[2] * tw), int(FACE_INNER[3] * th)))
    best = None
    # 脸框边长约是立绘宽的 9%～50%（太小的会框到手、武器上的花纹）
    for n in sorted({int(round(v)) for v in np.geomspace(22, 130, 32)}):
        if n >= min(F.shape):
            continue
        m = _ncc_map(F, gray(tin.resize((n, n), Image.BILINEAR)))
        iy, ix = np.unravel_index(np.argmax(m), m.shape)
        sc = float(m[iy, ix])
        if best is None or sc > best[4]:
            best = [ix / k, iy / k, (ix + n) / k, (iy + n) / k, sc]
    if best is None or best[4] < 0.5:
        return None
    return [round(float(v), 1) for v in best[:4]] + [round(best[4], 3)]


def leader_face(leader, pack):
    """主战者全身立绘里的脸框 [x0, y0, x1, y1]：数据包里算好的（face），旧数据包现算（有缓存），算不出返回 None。"""
    f = leader.get('face')
    if f:
        # 脸框是在原立绘（1024）上算的；高清数据包按 base_scale（v2 为 4、旧高清包为 2）等比缩放
        k = float(leader.get('base_scale') or (2 if 'base' in (leader.get('upscaled_img') or []) else 1))
        return [v * k for v in f[:4]]
    cache = getattr(pack, '_face', None)
    if cache is None:
        cache = pack._face = {}
    key = leader['id']
    if key not in cache:
        try:
            files = leader['files']
            r = face_box(pack.image(files['base']), pack.image(files['thumb'])) if 'base' in files and 'thumb' in files else None
            cache[key] = r[:4] if r else None
        except Exception:
            cache[key] = None
    return cache[key]


# 各处静态立绘里脸框摆在哪：(中心 x, 中心 y, 脸框高) 都按输出图的宽/高算比例。
#   low / vs / pict：按以前（按人物高度裁）全部主战者的中位数，正常主战者看起来和以前一样，只是不再被长发、翅膀带偏；
#   deck（卡组横幅人物层）/ emblem（自走棋头像）：照二代原版的构图量的（以前的裁法脸常落在横幅底部被牌组名挡住，
#   亡冥狩魂者只剩一团紫色火焰露在框里）。
FACE_LAYOUT = {
    'low': (0.49, 0.435, 0.344),
    'vs': (0.49, 0.43, 0.32),
    'pict': (0.49, 0.305, 0.253),
    'deck': (0.42, 0.46, 0.33),
    'emblem': (0.5, 0.5, 0.55),
}
# 卡组横幅：人物层在游戏里比横幅边框高出 18.4%（顶上这截露在框外，原版只有头顶伸出去）。
# 这截里只留脸上方那一列（头顶、头饰），两边的长发、翅膀、武器淡掉，不然会戳到横幅外面。
DECK_OVER_TOP = 0.184


def adjust_box(box, hc, head_h, adjust):
    """静态立绘的裁剪框按「位置调整」改（2026-12-13 用户：「工具里面那个移动位置也得验证一下可用性」——
    低画质时对战开场显示 2D 图 vs_*_left_low，以前只按脸自动裁，调了位置看不出来）。
    跟骨骼的 place_params 同一套含义：以头部中心 hc 为原点放大 s 倍，再右移 x、上移 y 个头高（head_h，原图像素）。
    box/hc 都是原图像素坐标（y 向下）；adjust 为 None（不调整）原样返回。"""
    adj = norm_adjust(adjust)
    if not adj or head_h <= 0:
        return box
    left, top, right, bottom = box
    k = adj['s']
    nl = left - ((hc[0] - left) * (1 - k) + adj['x'] * head_h) / k
    nt = top - ((hc[1] - top) * (1 - k) - adj['y'] * head_h) / k
    return (nl, nt, nl + (right - left) / k, nt + (bottom - top) / k)


def face_crop(base, face, out_wh, layout, adjust=None):
    """按脸框裁全身立绘：脸框中心放到 layout 的 (cx, cy)，脸框高 = layout 的比例 × 输出高。
    adjust：「位置调整」的值（见 adjust_box），None = 不调整。"""
    cx, cy, fh = layout
    ow, oh = out_wh
    x0, y0, x1, y1 = face[:4]
    h = (y1 - y0) / fh
    w = h * ow / oh
    left = (x0 + x1) / 2 - cx * w
    top = (y0 + y1) / 2 - cy * h
    box = (left, top, left + w, top + h)
    if adjust:
        dx, dy, k = FACE_HEAD                     # 脸框 → 头部框（骨骼里 y 向上，这里 y 向下）
        f = y1 - y0
        box = adjust_box(box, ((x0 + x1) / 2 + dx * f, (y0 + y1) / 2 - dy * f), k * f, adjust)
    return _crop(base, box, out_wh)


def _deck_top_fade(img, face_cx, face_w):
    """卡组横幅人物层：露在框外的顶上一截只留脸上方那一列。face_cx / face_w：输出图里脸框中心 x、宽（像素）。"""
    import numpy as np
    from PIL import Image
    a = np.asarray(_rgba(img), np.float32).copy()
    H, W = a.shape[:2]
    band = DECK_OVER_TOP * H
    ys = (np.arange(H) + 0.5)[:, None]
    xs = (np.arange(W) + 0.5)[None, :]
    keep_x = np.clip((1.5 * face_w - np.abs(xs - face_cx)) / (0.6 * face_w), 0, 1)       # 脸中心两侧 0.9 个脸宽内全留
    keep_y = np.clip((ys - (band - 0.06 * H)) / (0.06 * H), 0, 1)                        # 框线上方很窄一条渐变
    a[..., 3] *= np.maximum(keep_x, keep_y)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), 'RGBA')


def deck_char(base, face, out_wh):
    """卡组横幅里的人物层（原版构图：脸在左中，右边三分之一会被卡牌挡住，底部被牌组名挡住）。"""
    cx, cy, fh = FACE_LAYOUT['deck']
    img = face_crop(base, face, out_wh, FACE_LAYOUT['deck'])
    ow, oh = out_wh
    fw = (face[2] - face[0]) / (face[3] - face[1]) * fh * oh
    return _deck_top_fade(img, cx * ow, fw)


# 对战开场（vs_* 骨骼）：屏幕中线约在 x=420，原版立绘最右大多画到 x=400～700，右边是硬切的竖边。
# 一代立绘横向铺得开的（璐米欧儿的翅膀到 1380、塞尔文到 1790）会越过中线把对面盖住，对面也是镜像的自己，
# 整屏看着像放大错位。在骨骼里加一个裁剪区，x 超过这里的部分不画（2026-12-01 用截图标定、原版 80 个骨骼核对）。
VS_CLIP_X = 600.0


def add_vs_clip(d, x_max=VS_CLIP_X):
    """给 4.2 JSON 骨骼加一个从最底层到最顶层的裁剪区：只画 x ≤ x_max（世界坐标，按根骨骼的初始变换换算）。"""
    import math
    bones = d.get('bones') or []
    if not bones:
        return False
    root = bones[0]
    rx, ry = root.get('x', 0.0), root.get('y', 0.0)
    r = math.radians(root.get('rotation', 0.0))
    shx, shy = math.radians(root.get('shearX', 0.0)), math.radians(root.get('shearY', 0.0))
    sx, sy = root.get('scaleX', 1.0), root.get('scaleY', 1.0)
    a, b = math.cos(r + shx) * sx, math.cos(r + math.pi / 2 + shy) * sy
    c, dd = math.sin(r + shx) * sx, math.sin(r + math.pi / 2 + shy) * sy
    det = a * dd - b * c
    if abs(det) < 1e-9:
        return False
    big = 100000.0
    verts = []
    for wx, wy in ((-big, -big), (x_max, -big), (x_max, big), (-big, big)):   # 世界坐标 → 根骨骼局部坐标
        px, py = wx - rx, wy - ry
        verts += [(dd * px - b * py) / det, (-c * px + a * py) / det]
    slots = d.setdefault('slots', [])
    if not slots or any(s['name'] == 'vs_clip' for s in slots):
        return False
    ui = next((i for i, s_ in enumerate(slots) if s_.get('bone') == 'uma'), None)
    slots.insert(0, {'name': 'vs_clip', 'bone': root['name'], 'attachment': 'vs_clip'})
    if ui is None:
        slots.append({'name': 'vs_clip_end', 'bone': root['name']})
    else:
        # 赛马娘的骨骼动画（两万多个三角形）不进裁剪区：裁剪会把每个三角形切开重建顶点，超过界面网格 65535 个顶点的上限，
        # 编号绕回去画成满屏碎片（2026-12-02 用户截图：对战准备界面的立绘全乱了）
        slots.insert(ui + 1, {'name': 'vs_clip_end', 'bone': root['name']})
    skins = d.setdefault('skins', [])
    default = next((s for s in skins if s.get('name') == 'default'), None)
    if default is None:
        default = {'name': 'default', 'attachments': {}}
        skins.insert(0, default)
    default.setdefault('attachments', {})['vs_clip'] = {
        'vs_clip': {'type': 'clipping', 'end': 'vs_clip_end', 'vertexCount': 4, 'vertices': [round(v, 3) for v in verts]}}
    return True


# ------------------------------------------------------------------ 位置调整预览（2026-12-08）
# 预览不跑 Spine（电脑版打包后、手机版都没有 Spine 运行库）：一代全身立绘 base 和骨骼待机首帧是同一套画，
# 立绘里的脸框（leader['face']，立绘像素）和骨骼里的脸框（leader['frame']['face']，骨骼单位、y 向上）都是用同一张
# 脸部特写找出来的 → 两个脸框对上就得到「立绘像素 → 一代骨骼坐标」的等比换算，再按 place_params 摆到二代坐标里画出来。
# 显示区域（二代骨骼坐标）：
#   class：对战头像框，可见区域约是圆心 (0, 220 − 0.35×135)、半径 1.9×135 的圆（离线渲染对照用的参考圈）；
#   vs：入场立绘，画面上沿约 y=1030，x > VS_CLIP_X 被裁掉不画，屏幕中线约 x=420。
PREVIEW_VIEW = {'class': (-300.0, -127.25, 300.0, 472.75), 'vs': (-480.0, 20.0, 660.0, 1060.0)}   # x0, y0, x1, y1
PREVIEW_SIZE = {'class': (360, 360), 'vs': (456, 416)}
PREVIEW_SRC_MAX = 1024          # 立绘缓存缩到这么大（4096 的高清立绘每次都解码太慢）
CLASS_RING = ((0.0, 220.0 - 0.35 * 135.0), 1.9 * 135.0)
VS_SCREEN_TOP = 1030.0
VS_MIDLINE = 420.0


def _preview_source(leader, pack):
    """(缩小的立绘 RGBA, a, bx, by, 近似?)：骨骼 x = a × 缓存像素 x + bx，骨骼 y = −a × 缓存像素 y + by。
    结果缓存在 pack 上（最多 12 位）。没有立绘或找不到脸返回 None。"""
    with _ADJ_PV_LOCK:                  # 界面拖滑块时会并发请求，同一位只解码一次立绘
        return _preview_source_locked(leader, pack)


_ADJ_PV_LOCK = threading.Lock()


def _preview_source_locked(leader, pack):
    import collections
    from PIL import Image
    cache = getattr(pack, '_adj_pv', None)
    if cache is None:
        cache = pack._adj_pv = collections.OrderedDict()
    key = str(leader['id'])
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    res = None
    files = leader.get('files') or {}
    pf = leader_face(leader, pack) if 'base' in files else None
    if pf and pf[3] > pf[1]:
        f = (leader.get('frame') or {})
        sf = f.get('face')
        approx = False
        if not (sf and len(sf) >= 5 and sf[4] >= FACE_MIN_SCORE and sf[3] > sf[1]):
            # 骨骼里没找到可信的脸：按摆放用的头部框反推脸框（FACE_HEAD 的逆运算），只是近似
            hd = placement_head(leader, pack)
            if not hd or hd[3] <= hd[1]:
                hd = None
            if hd:
                dx, dy, k = FACE_HEAD
                fh = (hd[3] - hd[1]) / k
                fcx, fcy = (hd[0] + hd[2]) / 2 - dx * fh, (hd[1] + hd[3]) / 2 - dy * fh
                sf = [fcx - fh / 2, fcy - fh / 2, fcx + fh / 2, fcy + fh / 2]
                approx = True
            else:
                sf = None
        if sf:
            im = pack.image(files['base'])
            z = min(1.0, PREVIEW_SRC_MAX / max(im.size))
            if z < 1:
                im = im.resize((max(1, round(im.width * z)), max(1, round(im.height * z))), Image.LANCZOS)
            a = (sf[3] - sf[1]) / ((pf[3] - pf[1]) * z)
            pcx, pcy = (pf[0] + pf[2]) / 2 * z, (pf[1] + pf[3]) / 2 * z
            scx, scy = (sf[0] + sf[2]) / 2, (sf[1] + sf[3]) / 2
            res = (im, a, scx - a * pcx, scy + a * pcy, approx)
    cache[key] = res
    while len(cache) > 12:
        cache.popitem(last=False)
    return res


def preview_place(leader, pack, kind, adjust=None):
    """预览和真实生成用同一套摆放参数 (s, ox, oy)（rewrite_spine_bundle 里 build_skeleton 的参数照抄）。"""
    chibi = kind == 'vs' and is_chibi(leader, pack)
    return place_params(placement_head(leader, pack), kind,
                        (leader.get('frame') or {}).get('body') if chibi else None, VS_TOP if chibi else None, adjust)


def preview_image(leader, pack, kind, adjust=None, fmt='JPEG'):
    """位置调整预览图（字节）：按 adjust 摆好的一代立绘 + 参考框线。没有立绘返回 None。"""
    import io as _io
    from PIL import Image, ImageDraw
    if kind not in PREVIEW_VIEW:
        raise ValueError(kind)
    src = _preview_source(leader, pack)
    if not src:
        return None
    im, a, bx, by, approx = src
    s, ox, oy = preview_place(leader, pack, kind, adjust)
    x0, y0, x1, y1 = PREVIEW_VIEW[kind]
    W, H = PREVIEW_SIZE[kind]
    ppu = W / (x1 - x0)
    # 输出像素 (u, v) → 缓存立绘像素：u = (s·(a·px + bx) + ox − x0)·ppu，v = (y1 − s·(−a·py + by) − oy)·ppu
    zk = s * a * ppu
    if zk <= 1e-9:
        return None
    cu = (s * bx + ox - x0) * ppu
    cv = (y1 - s * by - oy) * ppu
    layer = im.transform((W, H), Image.AFFINE, (1 / zk, 0, -cu / zk, 0, 1 / zk, -cv / zk), resample=Image.BICUBIC)
    U = lambda x: (x - x0) * ppu
    V = lambda y: (y1 - y) * ppu
    bg = Image.new('RGBA', (W, H), (52, 54, 62, 255))
    dim = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dim)
    if kind == 'class':
        (ccx, ccy), r = CLASS_RING
        # 框外压暗：画一个全图半透明黑，再在圆内挖空
        mask = Image.new('L', (W, H), 150)
        ImageDraw.Draw(mask).ellipse([U(ccx - r), V(ccy + r), U(ccx + r), V(ccy - r)], fill=0)
        dim = Image.new('RGBA', (W, H), (10, 10, 14, 255))
        dim.putalpha(mask)
    else:
        cut = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(cut).rectangle([U(VS_CLIP_X), 0, W, H], fill=(255, 255, 255, 255))
        layer = Image.composite(Image.new('RGBA', (W, H), (0, 0, 0, 0)), layer, cut.split()[3])   # 裁剪区外游戏里不画
        dd.rectangle([0, 0, W, V(VS_SCREEN_TOP)], fill=(10, 10, 14, 150))                      # 画面上沿外
        dd.rectangle([U(VS_CLIP_X), 0, W, H], fill=(10, 10, 14, 110))
    out = Image.alpha_composite(bg, layer)
    out = Image.alpha_composite(out, dim)
    d = ImageDraw.Draw(out)
    (hcx, hcy), hh = FRAMES[kind]
    if kind == 'class':
        (ccx, ccy), r = CLASS_RING
        d.ellipse([U(ccx - r), V(ccy + r), U(ccx + r), V(ccy - r)], outline=(255, 214, 90, 255), width=2)
    else:
        d.line([U(VS_CLIP_X), 0, U(VS_CLIP_X), H], fill=(255, 214, 90, 255), width=2)
        d.line([0, V(VS_SCREEN_TOP), W, V(VS_SCREEN_TOP)], fill=(255, 214, 90, 255), width=2)
        for yy in range(0, H, 12):                                                   # 屏幕中线（虚线）
            d.line([U(VS_MIDLINE), yy, U(VS_MIDLINE), yy + 6], fill=(170, 170, 190, 200), width=1)
    # 标准头部位置（自动摆放把头放在这里；红框 = 二代普通皮肤的头部大小）
    d.rectangle([U(hcx - hh * 0.45), V(hcy + hh / 2), U(hcx + hh * 0.45), V(hcy - hh / 2)], outline=(255, 80, 80, 200), width=1)
    buf = _io.BytesIO()
    if fmt.upper() == 'PNG':
        out.save(buf, 'PNG')
    else:
        out.convert('RGB').save(buf, 'JPEG', quality=86)
    return buf.getvalue()


# ------------------------------------------------------------------ 位置调整：在预览图上拖动/缩放（2026-12-14）
# 界面在预览图上按住拖动改左右/上下、滚轮或双指捏合改大小，要知道「预览图里一个头高是多少像素」「头部中心在哪」
# 才能把拖动的像素换算成调整值（不靠猜）。这里按和 preview_image / image_for 完全相同的算式给出来。
# 低画质对战开场的静态图（LeaderSkinVsLow/vs_*_left_low）也给一张只读预览，直接调 image_for 生成（和替换时同一个函数）。
VSLOW_ASSET = 'Battle/Textures/LeaderSkinVsLow/vs_0_left_low'   # image_for 只看路径里的 /LeaderSkinVs，编号无所谓
VSLOW_SIZE = (1024, 1024)       # 游戏里这张贴图的尺寸（2026-12-13 沙箱实测 vs_1406 / vs_1224_left_low 都是 1024×1024）


def preview_geom(leader, pack, kind):
    """preview_image 那张图的几何信息：{'w','h'：图的像素大小, 'unit'：调整值 1（一个标准头高）= 多少像素,
    'head'：[u, v] 不调整时头部中心的像素位置（缩放就以它为中心；调了 x/y 之后中心跟着平移 x·unit、−y·unit）}。
    换算和 place_params 一致：二代坐标 = 头部中心 + s·(自动摆放后的坐标 − 头部中心) + (x, y)·头高。"""
    if kind not in PREVIEW_VIEW:
        raise ValueError(kind)
    x0, y0, x1, y1 = PREVIEW_VIEW[kind]
    W, H = PREVIEW_SIZE[kind]
    ppu = W / (x1 - x0)
    (cx, cy), hh = FRAMES[kind]
    head = placement_head(leader, pack)
    s, ox, oy = preview_place(leader, pack, kind, None)
    if head and head[3] > head[1]:                 # 跟 place_params 里调整时取的原点一模一样
        hx, hy = s * (head[0] + head[2]) / 2 + ox, s * (head[1] + head[3]) / 2 + oy
    else:
        hx, hy = cx, cy
    out = {'w': W, 'h': H, 'unit': round(hh * ppu, 4), 'head': [round((hx - x0) * ppu, 3), round((y1 - hy) * ppu, 3)]}
    if kind == 'vs':
        out['mid'] = round((VS_MIDLINE - x0) * ppu, 3)        # 屏幕中线
        out['clip'] = round((VS_CLIP_X - x0) * ppu, 3)        # 裁剪线（右边游戏里不画）
    return out


def vslow_geom(leader, pack, wh=VSLOW_SIZE):
    """低画质开场静态图（image_for 的 LeaderSkinVs 分支）的几何信息，格式同 preview_geom。
    有脸框：face_crop 把脸框中心放在 FACE_LAYOUT['vs'] 的位置，头部中心 = 脸框中心 + FACE_HEAD 偏移；
    Q 版 / 找不到脸：portrait_crop，头部中心按画面中心算。两种情况一个头高都是 FACE_HEAD[2] × 0.32 × 图高（见 adjust_box）。"""
    ow, oh = wh
    cx, cy, fh = FACE_LAYOUT['vs']
    dx, dy, k = FACE_HEAD
    face = None if is_chibi(leader, pack) else leader_face(leader, pack)
    if face:
        head = [cx * ow + dx * fh * oh, cy * oh - dy * fh * oh]
    else:
        head = [ow / 2, oh / 2]
    return {'w': ow, 'h': oh, 'unit': round(k * fh * oh, 4), 'head': [round(head[0], 3), round(head[1], 3)],
            'mid': round(ow / 2, 3)}


class _OneImageCache:
    """给 image_for 用的数据包外壳：最近一张立绘解码结果留着（拖动时连续出图不用每次解码 4096 的大图）。
    别的属性读写都转给真正的数据包；立绘内容不变，生成结果和直接用数据包逐像素一样。"""
    _lock = threading.Lock()

    def __init__(self, pack):
        object.__setattr__(self, '_pk', pack)

    def __getattr__(self, k):
        return getattr(self._pk, k)

    def __setattr__(self, k, v):
        setattr(self._pk, k, v)

    def image(self, name):
        pk = self._pk
        with self._lock:
            hit = getattr(pk, '_vslow_img', None)
            if hit and hit[0] == name:
                return hit[1]
        im = pk.image(name)
        with self._lock:
            pk._vslow_img = (name, im)              # 只留一张（4096² 的 RGBA 一张就 64 MB）
        return im


def vslow_image(leader, pack, adjust=None):
    """低画质开场静态图（PIL RGBA，VSLOW_SIZE 大小），和替换时 image_for(...)(tex, 1024, 1024) 同一个函数生成。
    画不出来（没有全身立绘）返回 None。"""
    mk = image_for(VSLOW_ASSET, leader, _OneImageCache(pack), norm_adjust(adjust))
    return mk(None, *VSLOW_SIZE) if mk else None


def vslow_preview(leader, pack, adjust=None, size=None, fmt='JPEG'):
    """低画质开场静态图的预览（字节）。fmt='PNG' 且不给 size：原样输出 1024 的 RGBA（核对用）；
    否则缩到 size 见方、铺在预览底色上。画不出来返回 None。"""
    import io as _io
    from PIL import Image
    im = vslow_image(leader, pack, adjust)
    if im is None:
        return None
    buf = _io.BytesIO()
    if fmt.upper() == 'PNG' and not size:
        im.save(buf, 'PNG')
        return buf.getvalue()
    if size:
        z = max(64, min(VSLOW_SIZE[0], int(size)))
        im = im.resize((z, round(z * im.height / im.width)), Image.LANCZOS)
    out = Image.alpha_composite(Image.new('RGBA', im.size, (52, 54, 62, 255)), im)
    if fmt.upper() == 'PNG':
        out.save(buf, 'PNG')
    else:
        out.convert('RGB').save(buf, 'JPEG', quality=86)
    return buf.getvalue()


def skeleton_names_of(skel_bytes):
    """二代模型里原骨骼（二进制 .skel，个别是 JSON）的动作名，读不了返回 []。"""
    try:
        from . import spine as _spine
        js = _spine._json_skel(skel_bytes)
        if js is not None:
            return list(js.get('animations') or {})
        return _spine.Skel(skel_bytes).animation_names()
    except Exception:
        return []


# ------------------------------------------------------------------ 写进二代的资源包
def _premultiply(img):
    from PIL import Image, ImageChops
    if img.mode != 'RGBA' or img.height <= 1024:
        r, g, b, a = img.split()
        return Image.merge('RGBA', (ImageChops.multiply(r, a), ImageChops.multiply(g, a), ImageChops.multiply(b, a), a))
    out = Image.new('RGBA', img.size)                # 大图一条一条做：结果一样，不用同时多留三份整图
    for y in range(0, img.height, 512):
        out.paste(_premultiply(img.crop((0, y, img.width, min(img.height, y + 512)))), (0, y))
    return out


def _set_textures(env, todo):
    """todo: [(Texture2D 对象(已 read), PIL 图, pma[, 要改的属性])]。图的尺寸就是新纹理尺寸（可以和原来不同）。"""
    import math
    from . import texfit
    bufs = texfit._resS_bufs(env)
    texs = [o.read() for o in env.objects if o.type.name == 'Texture2D']
    by_id = {t.object_reader.path_id: t for t in texs}
    resized = False
    for item in todo:
        t0, img, pma = item[:3]
        t = by_id[t0.object_reader.path_id]
        # 第 4 项（可选）：顺带改的属性 {m_Name, m_TextureFormat, wrap: (U, V)}——要在这里改：先改好存一次再交进来，
        # 这里重新读出来的对象不带那些改动（2026-12-02 一代动态卡背的载体贴图格式没改成带透明的，出了黑斑）
        for k, v in (item[3] if len(item) > 3 else {}).items():
            if k == 'wrap':
                st = t.m_TextureSettings
                st.m_WrapU, st.m_WrapV, st.m_WrapW = int(v[0]), int(v[1]), int(v[0])
            elif k.startswith('m_TextureSettings.'):
                setattr(t.m_TextureSettings, k.split('.', 1)[1], v)
            else:
                setattr(t, k, v)
        w, h = img.size
        mips = t.m_MipCount or 1
        if mips > 1:
            mips = min(mips, int(math.log2(max(w, h))) + 1)
        new = texfit._encode(img, t.m_TextureFormat, w, h, mips, pma)
        sd = t.m_StreamData
        if (w, h) != (t.m_Width, t.m_Height) or (sd and sd.path and sd.size and len(new) != sd.size):
            resized = True
            t.m_Width, t.m_Height = w, h
            if t.m_MipCount is not None:
                t.m_MipCount = mips
            t.m_CompleteImageSize = len(new)
            if sd and sd.path and sd.size:
                node = texfit._node_name(sd.path)
                bufs[node] += b'\x00' * (-len(bufs[node]) % 16)
                sd.offset, sd.size = len(bufs[node]), len(new)
                bufs[node] += new
            else:
                t.image_data = new
        elif sd and sd.path and sd.size:
            node = texfit._node_name(sd.path)
            bufs[node][sd.offset:sd.offset + sd.size] = new
        else:
            t.image_data = new
        # 尺寸没变但格式变了（DXT1→DXT5 数据翻倍）时也要更新：记录的大小和实际数据对不上，游戏一加载就崩溃
        # （2026-12-02 用户：「一点更换卡背游戏会直接崩溃」）
        t.m_CompleteImageSize = len(new)
        t.save()
    if resized:
        bufs = texfit._compact_resS(env, bufs, texs)
    texfit._put_resS(env, bufs)


def _script_bytes(d):
    s = d.m_Script
    return s.encode('utf-8', 'surrogateescape') if isinstance(s, str) else bytes(s)


def _bleed_rgb(img, radii=(1, 2, 4, 8)):
    """将透明边缘的颜色按多级模糊从不透明区外延填色，防止放大采样在轮廓边缘混出黑边。"""
    import numpy as np
    from PIL import Image, ImageFilter
    rgba = np.asarray(_rgba(img))
    alpha = rgba[..., 3]
    known = alpha > 5                      # 透明度 > 2%
    if known.all() or not known.any():
        return img.convert('RGB')
    out = rgba[..., :3].copy()
    # 预乘后的 RGB 和透明度放进同一张 RGBA 图，一次模糊四个通道；全程整数，除法只算要填色的像素
    # （2026-12-10 提速：以前拆成 4 张单通道图、整张图转浮点运算，4096 贴图一次 2.6 秒 → 1.4 秒；结果只有取整差 1）
    pm = np.empty_like(rgba)
    pm[..., :3] = (rgba[..., :3].astype(np.uint16) * alpha[..., None]) // 255
    pm[..., 3] = alpha
    src = Image.fromarray(pm, 'RGBA')
    for r in radii:
        if known.all():
            break
        bl = np.asarray(_par_filter(src, ImageFilter.GaussianBlur(r), 4 * r + 16))
        ok = (bl[..., 3] > 2) & ~known      # 模糊后透明度 > 1%
        sel = bl[ok]
        out[ok] = np.clip(sel[:, :3].astype(np.float32) * 255.0 / sel[:, 3:4], 0, 255)
        known |= ok
    return Image.fromarray(out, 'RGB')


_BLEED_MEMO = {}     # 上一次扩色的原图和结果（_upscale_nonstatic_img 重试时复用；只留一张，省内存）

def _upscale_nonstatic_img(img, target_wh):
    """一代非静态主战者高清保锐超分：透明外延填色 + Lanczos 放大 + 温和两段保锐。"""
    from PIL import Image, ImageFilter
    if img.size == target_wh:
        return img
    rgba = _rgba(img)
    # 同一张原图放大两遍（超出预算时按小一点的尺寸重试）时，扩色结果一样，记下来复用（2026-12-11 提速）
    e = _BLEED_MEMO.get('e')                     # (原图, 扩色结果) 一个元组整取整存，多线程也不会拿错
    bled = e[1] if e is not None and e[0] is img else _bleed_rgb(rgba)
    _BLEED_MEMO['e'] = (img, bled)
    rgb = bled.resize(target_wh, Image.LANCZOS)
    rgb = _par_filter(rgb, ImageFilter.UnsharpMask(radius=1.1, percent=65, threshold=2), 16)
    alpha = rgba.getchannel('A').resize(target_wh, Image.LANCZOS)
    alpha = _par_filter(alpha, ImageFilter.UnsharpMask(radius=0.8, percent=35, threshold=3), 16)
    r, g, b = rgb.split()
    return Image.merge('RGBA', (r, g, b, alpha))


def _nonstatic_target_wh(img, kind, has_bg, tex_fmt, budget, hq=False):
    """估算非静态贴图在不超出 budget 与 8192 单页上限下的安全超分尺寸；不适合放大则返回 None。"""
    import math
    w0, h0 = img.size
    if max(w0, h0) > 4096 or min(w0, h0) < 512:
        return None
    # hq（允许突破 8192 合页限制）下无须在 8192 内预留特效高度，4096 图集可直接整数 2.0x 到 8192×8192
    h_reserve = 0 if (hq and not has_bg) else (1792 if has_bg else (768 if kind == 'class' else 0))
    s_dim = min(2.0, 8192 / w0, (8192 - h_reserve) / h0)
    if budget:
        bpp = 0.24 if tex_fmt == 25 else 0.19
        overhead = 1.25 if has_bg else (1.12 if kind == 'class' else 1.0)
        max_px = (budget * 0.84) / (bpp * overhead)
        s_budget = math.sqrt(max(1.0, max_px / max(1, w0 * h0)))
    else:
        s_budget = 1.5
    scale = int(min(s_dim, s_budget) * 8) / 8.0
    if scale < 1.25:
        return None
    nw = min(8192, max(4, int(round(w0 * scale / 4)) * 4))
    nh = min(8192 - h_reserve, max(4, int(round(h0 * scale / 4)) * 4))
    return (nw, nh) if (nw > w0 or nh > h0) else None


# 摆放参数（FRAMES、VS_TOP、VS_CLIP_X）是按二代普通皮肤的预制体标定的：骨骼单位 × SkeletonDataAsset.scale(0.01)
# × 节点缩放连乘 + 节点位移 = 预制体里的位置。二代普通皮肤基本一样（战斗模型 Spine 节点 0.15，入场立绘 Scale 节点
# 0.84 位移 (0.19, -0.26) 再乘 0.15），但怀旧皮肤（100000 起）完全不同：class_100012 是 Offset 0.8 上移 0.21 再乘 0.1，
# 一代主战者照二代的数值摆进去只剩一半大（2026-12-06 用户反馈「巴巴洛丝（怀旧）被错误地缩小」）。
# 写进去时按目标预制体的实际比例换算，显示出来就和放进二代普通皮肤一样大、一样的位置。
SPINE_REF = {'class': (0.0015, 0.0, 0.0), 'vs': (0.00126, 0.19, -0.26)}


def enable_clipping(env, skel):
    """骨骼里有剪裁附件时，把模型的 SkeletonAnimation.useClipping 打开（2026-12-08）。有的二代皮肤的模型组件
    关掉了剪裁（精灵 1001、巫师 1003、怀旧皮肤、1303、1305…；1003 是巫师特殊皮肤借底子的默认选择），一代骨骼
    靠剪裁遮罩藏住的部分会整条露出来（用户截图：洛拉米亚放在 1203 上，进化时长枪那里两条绿色长条）。返回改了几个组件。"""
    has_clip = any(isinstance(a, dict) and a.get('type') == 'clipping'
                   for sk in (skel.get('skins') or []) if isinstance(sk, dict)
                   for aa in (sk.get('attachments') or {}).values() for a in aa.values())
    if not has_clip:
        return 0
    n = 0
    for o in env.objects:
        if o.type.name != 'MonoBehaviour':
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            continue
        if 'useClipping' in tt and not tt['useClipping']:
            tt['useClipping'] = 1
            o.save_typetree(tt)
            n += 1
    return n


def spine_chain(env, skel_obj):
    """主骨骼在预制体里的显示比例：(k, px, py)，预制体里的位置 = k × 骨骼坐标 + (px, py)。
    k = SkeletonDataAsset.scale × Spine 节点到预制体根的节点缩放连乘（只看 x）。找不到返回 None。"""
    mbs = []
    for o in env.objects:
        if o.type.name == 'MonoBehaviour':
            try:
                mbs.append((o, o.read_typetree()))
            except Exception:
                pass
    sda = next(((o.path_id, float(tt.get('scale') or 0.01)) for o, tt in mbs
                if isinstance(tt.get('skeletonJSON'), dict) and tt['skeletonJSON'].get('m_PathID') == skel_obj.path_id), None)
    if not sda:
        return None
    go = next((tt['m_GameObject']['m_PathID'] for o, tt in mbs
               if isinstance(tt.get('skeletonDataAsset'), dict) and tt['skeletonDataAsset'].get('m_PathID') == sda[0]
               and isinstance(tt.get('m_GameObject'), dict)), None)
    trs, by_go = {}, {}
    for o in env.objects:
        if o.type.name in ('Transform', 'RectTransform'):
            try:
                tt = o.read_typetree()
            except Exception:
                continue
            trs[o.path_id] = tt
            by_go[tt['m_GameObject']['m_PathID']] = o.path_id
    cur = by_go.get(go)
    if cur is None:
        return None
    k, px, py, seen = sda[1], 0.0, 0.0, set()
    while cur in trs and cur not in seen:
        seen.add(cur)
        t = trs[cur]
        s, p = t['m_LocalScale']['x'], t['m_LocalPosition']
        px, py, k = p['x'] + s * px, p['y'] + s * py, k * s
        cur = (t.get('m_Father') or {}).get('m_PathID')
    return (k, px, py) if k > 1e-9 else None


def refit_to_chain(d, kind, chain):
    """按目标预制体的实际比例把摆好的骨骼整体换算过去（等比缩放 + 根骨骼平移），显示效果和放进二代普通皮肤一样。
    返回 (r, tx, ty)：新坐标 = r × 原坐标 + (tx, ty)；不用换算返回 None。"""
    ref = SPINE_REF.get(kind)
    if not ref or not chain:
        return None
    k0, x0, y0 = ref
    k, px, py = chain
    r, tx, ty = k0 / k, (x0 - px) / k, (y0 - py) / k
    if abs(r - 1) < 0.01 and abs(tx) < 2 and abs(ty) < 2:
        return None
    scale_skeleton(d, r)
    root = d['bones'][0]
    root['x'] = round(root.get('x', 0) + tx, 3)
    root['y'] = round(root.get('y', 0) + ty, 3)
    return r, tx, ty


def rewrite_spine_bundle(data_a, kind, leader, pack, head=None, budget=None, hq=False, adjust=None, evo_voice=True):
    """二代 Spine 预制体包（class_* 战斗模型 / vs_* 对战立绘）：骨骼换成一代的（转 4.2 JSON），图集、贴图跟着换。
    包里的对象、名字、引用关系都不动，只改这三样的内容（骨骼文本资源的名字去掉 .skel，游戏就按 JSON 读）。
    adjust：用户在「位置调整」里设的这一界面（kind）的偏移/缩放（2026-12-08），None = 自动摆放。
    evo_voice：这个目标的语音包也由一代替换生成（双形态语音的进化后新事件在里面）。False = 语音包不归一代管（普通换皮设了
    语音、没下载），进化后动作不改事件名，免得播不存在的事件没声音（2026-12-08）。"""
    import UnityPy
    env = UnityPy.load(data_a)
    tas = [o for o in env.objects if o.type.name == 'TextAsset']
    skels = [(o, o.read()) for o in tas]
    # 骨骼一般是二进制 .skel；阿尼亚（1406）的模型、对战立绘存成 .json（2026-12-04 全量测试发现，原来直接报「包里没有 Spine 骨骼」）
    skels = [(o, d) for o, d in skels if d.m_Name.endswith(('.skel', '.json'))]
    if not skels:
        raise ValueError('包里没有 Spine 骨骼')
    # 主骨骼：最大的那个（有的包另带背景骨骼 *_bg）
    o_sk, d_sk = max(skels, key=lambda x: len(_script_bytes(x[1])))
    sk_name = d_sk.m_Name
    base = sk_name[:-len('.skel')] if sk_name.endswith('.skel') else sk_name[:-len('.json')]
    names = skeleton_names_of(_script_bytes(d_sk)) or ['00_idle']
    d_at = next((o.read() for o in tas if o.read().m_Name == base + '.atlas'), None)
    tex = next((o.read() for o in env.objects if o.type.name == 'Texture2D' and o.read().m_Name == base), None)
    if d_at is None or tex is None:
        raise ValueError(f'找不到 {base} 的图集或贴图')
    sv1_src = json.loads(pack.read(leader['files']['skel']).decode('utf-8-sig'))
    chibi = kind == 'vs' and is_chibi(leader, pack)
    page_text_src = _flatten_single_atlas_page(pack.read(leader['files']['atlas']).decode('utf-8-sig'))
    sv1_src, page_text_src = trim_region_names(sv1_src, page_text_src)
    img_src = pack.image(leader['files']['tex'])
    wb_bytes = _script_bytes(d_sk)

    def _prepare_skel_and_img(static_budget):
        cur_sv1 = _jcopy(sv1_src)
        cur_pt = page_text_src
        cur_im = img_src
        if leader.get('static'):
            idle = static_idle(cur_sv1, leader, cur_im, cur_pt, kind, static_budget, pack=pack, hq=hq)
            if idle:
                cur_im, cur_pt = idle
        cur_wide = bool(cur_sv1.pop('_wide_cutin', False))
        bgd = classic_bg(leader) if kind == 'class' else None
        cur_sk = build_skeleton(cur_sv1, placement_head(leader, pack), kind, names,
                                body=(leader.get('frame') or {}).get('body') if chibi else None, max_top=VS_TOP if chibi else None,
                                emote=leader.get('emote'), bg=bgd[0] if bgd else None, adjust=adjust,
                                anim_map=leader.get('anim_map'))
        cur_bgn = cur_sk.pop('_bg_slots', 0)
        cur_place = cur_sk.pop('_place', (1.0, 0.0, 0.0))
        if kind == 'class':
            apply_evo_tune(cur_sk, leader, has_bg=bool(cur_bgn))
        fit = refit_to_chain(cur_sk, kind, spine_chain(env, o_sk))
        cur_cc = CUTIN_CENTER
        if fit:
            r, tx, ty = fit
            cur_place = (cur_place[0] * r, cur_place[1] * r + tx, cur_place[2] * r + ty)
            cur_cc = (CUTIN_CENTER[0] * r + tx, CUTIN_CENTER[1] * r + ty)
            if static_budget == budget:
                print(f'[一代主战者] {base} 的预制体比例和二代普通皮肤不同，骨骼按 {r:.3f} 倍换算', flush=True)
        inject_wb_events(cur_sk, wb_bytes, zero_evo=kind == 'class' and bool((leader.get('files') or {}).get('evo_se')),
                         evo_keys=evo_voice_keys(leader) if kind == 'class' and evo_voice else None)
        return cur_sk, cur_im, cur_pt, bgd, cur_bgn, cur_place, cur_wide, cur_cc

    skel, img, page_text, bgd, bg_n, place, wide_bg, cutin_center = _prepare_skel_and_img(budget)
    if kind == 'vs' and VS_TRIM and not leader.get('static'):
        # 入场立绘只播待机、还被立绘框裁掉下半身，却装着整张战斗模型贴图（进化部件、特效都在）：
        # 要放进二代原文件大小，只能整张缩小（2026-12-05 全量测试：83 位缩到 63%～95%，用户反馈入场立绘糊）。
        # 去掉用不到的附件、剩下的图块排紧，省出来的空间让纹理保持原尺寸甚至放大
        try:
            tr = trim_vs_atlas(skel, img, page_text)
            if tr:
                img, page_text = tr
        except Exception as ex:
            print(f'[一代主战者] 入场立绘贴图精简失败，用整张贴图：{ex!r}', flush=True)
    img_orig = img
    upscaled_wh = None if leader.get('static') else _nonstatic_target_wh(
        img_orig, kind, bool(bg_n), tex.m_TextureFormat, budget, hq=hq)
    if upscaled_wh:
        img = _upscale_nonstatic_img(img_orig, upscaled_wh)
    skel_pre = _jcopy(skel) if upscaled_wh else None

    def _pack_variant(cur_env, cur_sk_obj, cur_at_obj, cur_tx_obj, cur_img, cur_skel, fmt_override=None):
        if isinstance(cur_img, list):
            cur_img = cur_img.pop()              # 装在列表里传进来的：外面不再留着，用完就能释放
        if kind == 'class' and not leader.get('static'):
            from PIL import Image as _Image
            if hq:
                if cur_img.height > 8192:
                    sc_h = 8192 / cur_img.height
                    cur_img = cur_img.resize((max(4, round(cur_img.width * sc_h / 4) * 4), 8192), _Image.LANCZOS)
            elif bg_n and cur_img.height > 6400:
                sc_h = 6144 / cur_img.height
                cur_img = cur_img.resize((max(4, round(cur_img.width * sc_h / 4) * 4), 6144), _Image.LANCZOS)
            elif not bg_n and cur_img.height > 7168:
                sc_h = 7168 / cur_img.height
                cur_img = cur_img.resize((max(4, round(cur_img.width * sc_h / 4) * 4), 7168), _Image.LANCZOS)
        if bg_n:
            cur_img, cur_page = merge_bg_page(cur_img, page_text, bgd[2], bgd[1], max_h=16384 if hq else 7808)
        else:
            cur_page = page_text
        cutin = kind == 'class' and leader.get('static') and static_cutin(
            cur_skel, cur_img, cur_page, wide_bg=wide_bg, center=cutin_center,
            cutin_scale=UMA_CUTIN_SCALE if str(leader.get('id') or '') in UMA_IDS else None)
        cutin_box = cur_skel.pop('_cutin_box', None)
        if cutin:
            cur_img = cutin
        if WB_EVO_FX and kind == 'class' and not bg_n and not cutin and sum(1 for s_ in cur_skel.get('slots', []) if s_['name'].startswith('EF')) < 120:
            # 一代自己有进化背景（神殿等）或自带完整全屏进化特效（如 3308 艾希连德凛克 128 个 EF_ 槽位）时不再叠二代那个皮肤的进化特效
            fx = wb_fx_for(wb_bytes)
            if fx:
                try:
                    cur_img, cur_page, _n = graft_fx(cur_skel, fx, cur_tx_obj.image, cur_img, cur_page, max_h=16384 if hq else 8192)
                except Exception as ex:          # 特效拼不上不影响主体
                    print(f'[一代主战者] 二代进化特效移植失败：{ex!r}', flush=True)
        # 赛马娘进化背景用原版整帧时（不是宽幅的模糊背景层），整帧画面里已经画着一代的光斑等特效，不再叠一代粒子特效：
        # 粒子按一代镜头范围铺开，比整帧大好几倍，会在画面外糊一大片（2026-12-08 用户：「背景重了一层很糊的」）
        uma_full_frame = bool(cutin) and not wide_bg and str(leader.get('id') or '') in UMA_IDS
        if kind == 'class' and not uma_full_frame:
            pf = classic_pfx(leader, place, list(cur_skel.get('animations', {})), cutin_box=cutin_box)
            if pf:
                try:
                    cur_img, cur_page, _n = graft_fx(cur_skel, pf[0], pf[1], cur_img, cur_page, prefix='p1fx', max_h=16384 if hq else 8192)
                except Exception as ex:
                    print(f'[一代主战者] 一代粒子特效移植失败：{ex!r}', flush=True)
        if kind == 'class':
            settle_opponent_evolve(cur_skel)
            if str(leader.get('id') or '') in UMA_IDS:
                uma_result_scale(cur_skel)
        uma_reshow(cur_skel)
        uma_front(cur_skel)
        gone = drop_missing_regions(cur_skel, cur_page)
        if gone:
            print(f'[一代主战者] {base}：{len(gone)} 个附件的图集区域不存在，已去掉（{", ".join(sorted({g[3] for g in gone})[:6])}）', flush=True)
        enable_clipping(cur_env, cur_skel)
        sk_name_out, sk_bytes = skeleton_payload(cur_skel, base)
        cur_sk_obj.m_Name = sk_name_out
        cur_sk_obj.m_Script = sk_bytes
        cur_sk_obj.save()
        at_str = rename_atlas_page(cur_page, base + '.png')
        cur_at_obj.m_Script = at_str
        cur_at_obj.save()
        pma = _premultiply(cur_img)
        cur_img = None
        extra = ({'m_TextureFormat': fmt_override},) if fmt_override else ()
        _set_textures(cur_env, [(cur_tx_obj, pma, True, *extra)])
        return cur_env.file.save(packer=texfit_flags(cur_env)), sk_bytes, at_str, pma

    box, img = [img], None                  # 下面要再用时会重新赋值
    out, skel_bytes, atlas_str, pma_img = _pack_variant(env, d_sk, d_at, tex, box, skel)
    if upscaled_wh and budget and len(out) > budget:
        import math
        cur_scale = upscaled_wh[0] / img_orig.width
        fit_scale = cur_scale * math.sqrt((budget * 0.94) / len(out))
        retry_img = img_orig
        if fit_scale >= 1.15:
            rw = min(8192, max(4, int(round(img_orig.width * fit_scale / 4)) * 4))
            rh = min(8192, max(4, int(round(img_orig.height * fit_scale / 4)) * 4))
            if rw > img_orig.width or rh > img_orig.height:
                retry_img = _upscale_nonstatic_img(img_orig, (rw, rh))
        print(f'[一代主战者] 超分后 {len(out)} > 预算 {budget}，改用 {retry_img.size} 重试', flush=True)
        env2 = UnityPy.load(data_a)
        tas2 = [o.read() for o in env2.objects if o.type.name == 'TextAsset']
        sk2 = max((d for d in tas2 if d.m_Name == sk_name), key=lambda d: len(_script_bytes(d)))
        at2 = next(d for d in tas2 if d.m_Name == base + '.atlas')
        tx2 = next(o.read() for o in env2.objects if o.type.name == 'Texture2D' and o.read().m_Name == base)
        skel_retry = _jcopy(skel_pre) if retry_img is not img_orig else skel_pre
        out, skel_bytes, atlas_str, pma_img = _pack_variant(env2, sk2, at2, tx2, retry_img, skel_retry)
        if retry_img is not img_orig and len(out) > budget:
            env3 = UnityPy.load(data_a)
            tas3 = [o.read() for o in env3.objects if o.type.name == 'TextAsset']
            sk3 = max((d for d in tas3 if d.m_Name == sk_name), key=lambda d: len(_script_bytes(d)))
            at3 = next(d for d in tas3 if d.m_Name == base + '.atlas')
            tx3 = next(o.read() for o in env3.objects if o.type.name == 'Texture2D' and o.read().m_Name == base)
            out, skel_bytes, atlas_str, pma_img = _pack_variant(env3, sk3, at3, tx3, img_orig, skel_pre)
    if leader.get('static') and tex.m_TextureFormat == 25 and budget and len(out) > budget and not hq:
        env2 = UnityPy.load(data_a)
        tas2 = [o.read() for o in env2.objects if o.type.name == 'TextAsset']
        sk2 = max((d for d in tas2 if d.m_Name == sk_name), key=lambda d: len(_script_bytes(d)))
        at2 = next(d for d in tas2 if d.m_Name == base + '.atlas')
        tx2 = next(o.read() for o in env2.objects if o.type.name == 'Texture2D' and o.read().m_Name == base)
        sk2.m_Name = payload_name(skel_bytes, base)
        sk2.m_Script = skel_bytes
        sk2.save()
        at2.m_Script = atlas_str
        at2.save()
        _set_textures(env2, [(tx2, pma_img, True, {'m_TextureFormat': 12})])
        out = env2.file.save(packer=texfit_flags(env2))
    if leader.get('static') and budget and len(out) > budget:
        tight_bgt = max(int(budget * 0.40), int(budget * (budget * 0.90) / len(out)))
        img = pma_img = out = None                   # 重做一遍，前一遍的先放掉
        skel, img, page_text, bgd, bg_n, place, wide_bg, cutin_center = _prepare_skel_and_img(tight_bgt)
        env2 = UnityPy.load(data_a)
        tas2 = [o.read() for o in env2.objects if o.type.name == 'TextAsset']
        sk2 = max((d for d in tas2 if d.m_Name == sk_name), key=lambda d: len(_script_bytes(d)))
        at2 = next(d for d in tas2 if d.m_Name == base + '.atlas')
        tx2 = next(o.read() for o in env2.objects if o.type.name == 'Texture2D' and o.read().m_Name == base)
        out, skel_bytes, atlas_str, pma_img = _pack_variant(env2, sk2, at2, tx2, img, skel, fmt_override=None if hq else (12 if tex.m_TextureFormat == 25 else None))
        if hq and tex.m_TextureFormat == 25 and len(out) > budget:
            env3 = UnityPy.load(data_a)
            tas3 = [o.read() for o in env3.objects if o.type.name == 'TextAsset']
            sk3 = max((d for d in tas3 if d.m_Name == sk_name), key=lambda d: len(_script_bytes(d)))
            at3 = next(d for d in tas3 if d.m_Name == base + '.atlas')
            tx3 = next(o.read() for o in env3.objects if o.type.name == 'Texture2D' and o.read().m_Name == base)
            sk3.m_Name = payload_name(skel_bytes, base)
            sk3.m_Script = skel_bytes
            sk3.save()
            at3.m_Script = atlas_str
            at3.save()
            _set_textures(env3, [(tx3, pma_img, True, {'m_TextureFormat': 12})])
            out = env3.file.save(packer=texfit_flags(env3))
    return out


# ------------------------------------------------------------------ 赛马娘（一代 3D 主战者）待机动起来
# 一代赛马娘在战斗里是实时 3D 模型（待机时呼吸、眨眼、晃尾巴），数据包里只有三张静止立绘。
# 打包时用 3D 模型渲染待机动作一整圈（tools/build_classic_idle.py → data/classic_idle.zip，数据包不用重下），
# 战斗模型（class）里待机和表情动作改成逐帧切换渲染帧，对战入场立绘（vs）的待机也是。
# 2026-12-01 用户：「表情不要是静态画面，还有对战入场动画」。
# 2026-12-01 用户：「想办法让赛马娘主战者头像动起来」。
IDLE_SLOT = 'idle3d'
# 几个随工具打包的数据文件第一次用到时才打开：打开时先把全局变量设成 False，多线程（一代主战者并行生成）
# 同时进来，后来的线程会以为文件不存在、生成的结果缺特效还被缓存。打开过程要加锁
_LAZY_LOCK = threading.RLock()
_CLASSIC_IDLE = None
_IDLE_ZIP_LOCK = threading.Lock()


IDLE_DATA_NAME = '影之诗赛马娘动画数据.zip'
EVOHI_SLOT = 'evohi'       # 进化过场的高清人物层（叠在低清整帧 evolve 上面）
EVOHI_MAX = 1.8            # 高清人物层最多用到的分辨率（像素/1024 立绘坐标；全屏显示时约这么大）
HI_PRIORITY = 1.2          # 进化人物层的画质系数比待机/表情高这么多倍


def _classic_idle_zip():
    global _CLASSIC_IDLE
    with _LAZY_LOCK:
        if _CLASSIC_IDLE is None:
            import sys
            # 数据文件（几十 MB）放在工具 exe 旁边：影之诗赛马娘动画数据.zip（tools/build_classic_idle.py 生成）
            here = os.path.dirname(os.path.abspath(__file__))
            cands = [os.path.join(os.path.dirname(os.path.abspath(sys.executable)), IDLE_DATA_NAME),
                     os.path.join(here, '..', IDLE_DATA_NAME),
                     os.path.join(here, 'data', 'classic_idle.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_idle.zip'))
            _CLASSIC_IDLE = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _CLASSIC_IDLE = zipfile.ZipFile(c)
                        break
                    except Exception:
                        pass
    return _CLASSIC_IDLE or None


# ---------------------------------------------------------------- 骨骼待机动作的「拟合退化帧」清理
# 赛马娘的 3D 模型转 Spine（开发辅助/赛马娘3D/spine_export.py）时，每根骨骼每帧要拿受它影响的顶点做一次
# 最小二乘 2D 仿射拟合；骨骼转到画面外（面外旋转）时这些点在投影上接近共线，拟合会解出 shear≈±180°、
# translate 几百像素的退化矩阵。离骨骼原点远的顶点（比如权重 100% 绑在肩骨上、局部坐标还差 500 多单位的
# 接缝顶点）会被放大成几百单位的位移，游戏里就是「主战者头像每隔一两秒闪一下棕色/红色尖刺」
# （2026-12-02 用户录屏确认：入场立绘和对局头像都会闪）。
# 处理：把待机动作里病态时间点上的关键帧删掉，让前后正常关键帧之间线性插值过去；只动待机，表情动作保持原样
# （表情动作的尖刺是同一原因，全局删键会让部件脱节，后续改导出器根治）。
SPINE_SHEAR_MAX = 30.0       # 剪切角超过这个基本就是拟合翻转（度）
SPINE_SCALE_MIN = 0.2
SPINE_SCALE_MAX = 3.5
SPINE_SCALE_RATIO = 5.0      # 两个方向缩放差得太多也是退化
SPINE_SANITIZE_ITER = 6


def _sp_keys(tl):
    """时间轴 → [(时间, 关键帧)]。3.8/4.2 的第一帧都允许不写 time（等于 0）。"""
    return [(0.0 if i == 0 else float(k.get('time', 0.0)), k) for i, k in enumerate(tl or [])]


def _sp_val(kind, k):
    if kind == 'rotate':
        return k.get('angle', k.get('value', 0.0))
    return (k.get('x', 0.0), k.get('y', 0.0))


def _sp_sample(tl, t, kind):
    ks = _sp_keys(tl)
    if not ks:
        return None
    if t <= ks[0][0]:
        return _sp_val(kind, ks[0][1])
    for (t0, k0), (t1, k1) in zip(ks, ks[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / max(1e-9, t1 - t0)
            a, b = _sp_val(kind, k0), _sp_val(kind, k1)
            if kind == 'rotate':
                return a + (b - a) * f
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
    return _sp_val(kind, ks[-1][1])


def _sp_bad_at(tracks, t):
    sh = _sp_sample(tracks.get('shear'), t, 'shear')
    if sh and abs(sh[1]) > SPINE_SHEAR_MAX:
        return True
    sc = _sp_sample(tracks.get('scale'), t, 'scale')
    if sc:
        lo, hi = min(sc), max(sc)
        if lo < SPINE_SCALE_MIN or hi > SPINE_SCALE_MAX or (lo > 1e-9 and hi / lo > SPINE_SCALE_RATIO):
            return True
    return False


def _sp_unwrap_rotate(tl):
    """旋转时间轴按最短路径展开，避免删了关键帧之后插值绕一大圈。"""
    ks = _sp_keys(tl)
    if len(ks) < 2:
        return
    prev = _sp_val('rotate', ks[0][1])
    for _t, k in ks[1:]:
        cur = _sp_val('rotate', k)
        while cur - prev > 180.0:
            cur -= 360.0
        while cur - prev < -180.0:
            cur += 360.0
        prev = cur
        if 'angle' in k:
            k['angle'] = round(cur, 3)
        else:
            k['value'] = round(cur, 3)


def sanitize_spine_anims(skel, names=('idle',)):
    """清掉指定动作里「2D 仿射拟合退化」的病态关键帧（原地修改），返回删掉的关键帧数。"""
    dropped = 0
    anims = skel.get('animations') or {}
    for an in names:
        a = anims.get(an)
        if not a:
            continue
        for bn, tr in (a.get('bones') or {}).items():
            # 只清理原导出的骨骼（b0、b1…）。数据包后加的细分骨骼（2026-12-04 黄金船手臂修正）每根只管几个顶点，
            # 手指透视缩短时缩放本来就会小于 0.2、切变也大，按这个标准删关键帧反而把形状弄坏
            if not re.fullmatch(r'b\d+', bn):
                continue
            for _ in range(SPINE_SANITIZE_ITER):
                times = sorted({round(t, 4) for kind in ('rotate', 'translate', 'scale', 'shear')
                                for t, _k in _sp_keys(tr.get(kind))})
                bad = {t for t in times if _sp_bad_at(tr, t)}
                if not bad:
                    break
                for kind in ('rotate', 'translate', 'scale', 'shear'):
                    tl = tr.get(kind)
                    if not tl:
                        continue
                    keep, first = [], True
                    for i, k in enumerate(tl):
                        if first:                       # 首帧不能删（等于 0 时刻的绑定姿态）
                            first = False
                            keep.append(k)
                        elif round(_sp_keys(tl)[i][0], 4) not in bad:
                            keep.append(k)
                        else:
                            dropped += 1
                    if len(keep) != len(tl):
                        tr[kind] = keep
            _sp_unwrap_rotate(tr.get('rotate'))
    return dropped


def _mat_mul(m, n):
    """2x3 仿射矩阵相乘（Spine 的 a b c d x y 顺序）。"""
    a, b, c, d, x, y = m
    A, B, C, D, X, Y = n
    return (a * A + b * C, a * B + b * D,
            c * A + d * C, c * B + d * D,
            a * X + b * Y + x, c * X + d * Y + y)


SPINE_HEAD_CAP = 0.227      # 头/脸皮肤网格顶端这一截（占头部包围盒高度）在 3D 里被头发挡住


def trim_head_cap(skel, parts=('up30', 'up30_o'), frac=SPINE_HEAD_CAP):
    """把头部皮肤网格最上面一截三角形削掉（原地修改 4.2 骨骼 JSON），返回删掉的三角形数。

    赛马娘 3D 模型的头顶皮肤在 3D 里被头发按深度挡住；导成 2D 分层后头发是按整块绘制顺序盖的，
    发丝之间的缝里会露出一块块头顶皮肤（2026-12-02 用户：「额头这里有两块粉色的奇怪东西」）。
    这块皮肤下面本来就垫着深色头发，削掉不会留洞。切线按头部网格自身包围盒的比例算，class/vs 两种缩放都适用。"""
    bones = skel.get('bones') or []
    bidx = {b.get('name'): i for i, b in enumerate(bones)}
    cache = {}

    def wmat(name):
        if name in cache:
            return cache[name]
        b = bones[bidx[name]]
        m = _bone_mat(b)
        par = b.get('parent')
        if par in bidx:
            m = _mat_mul(wmat(par), m)
        cache[name] = m
        return m

    dropped = 0
    for sk in skel.get('skins') or []:
        atts = sk.get('attachments') or {}
        for slot in parts:
            for _an, att in (atts.get(slot) or {}).items():
                v, tris = att.get('vertices'), att.get('triangles')
                uvs = att.get('uvs') or []
                if not v or not tris:
                    continue
                pos, i = [], 0
                while i < len(v):
                    c = int(v[i])
                    wx = wy = 0.0
                    for k in range(c):
                        bi = int(v[i + 1 + 4 * k])
                        m = wmat(bones[bi].get('name')) if 0 <= bi < len(bones) else (1, 0, 0, 1, 0, 0)
                        lx, ly, w = v[i + 2 + 4 * k], v[i + 3 + 4 * k], v[i + 4 + 4 * k]
                        wx += w * (m[0] * lx + m[1] * ly + m[4])
                        wy += w * (m[2] * lx + m[3] * ly + m[5])
                    pos.append((wx, wy))
                    i += 1 + 4 * c
                ys = [q[1] for q in pos]
                cut = max(ys) - frac * (max(ys) - min(ys))
                keep = [t for t in range(len(tris) // 3)
                        if min(pos[tris[3 * t]][1], pos[tris[3 * t + 1]][1], pos[tris[3 * t + 2]][1]) <= cut]
                if len(keep) == len(tris) // 3:
                    continue
                used = sorted({q for t in keep for q in (tris[3 * t], tris[3 * t + 1], tris[3 * t + 2])})
                remap = {o: n for n, o in enumerate(used)}
                parsed, i = [], 0
                while i < len(v):
                    c = int(v[i])
                    parsed.append(list(v[i:i + 1 + 4 * c]))
                    i += 1 + 4 * c
                att['vertices'] = [x for o in used for x in parsed[o]]
                if len(uvs) == 2 * len(pos):
                    att['uvs'] = [uvs[2 * o + j] for o in used for j in (0, 1)]
                att['triangles'] = [remap[tris[3 * t + k]] for t in keep for k in range(3)]
                dropped += len(tris) // 3 - len(keep)
    return dropped


def _compact_mesh_att(att, keep_tris):
    """按保留的三角形元组列表 [(i0,i1,i2), …] 重建紧凑顶点/UV/索引，同时移除失效 edges。"""
    v = att.get('vertices') or []
    uvs = att.get('uvs') or []
    if not v or not keep_tris:
        return 0
    orig_nt = len(att.get('triangles') or []) // 3
    if len(keep_tris) == orig_nt and len(keep_tris) > 0:
        flat = [k for tri in keep_tris for k in tri]
        if flat == att.get('triangles'):
            return 0
    parsed, i = [], 0
    while i < len(v):
        c = int(v[i])
        parsed.append(list(v[i:i + 1 + 4 * c]))
        i += 1 + 4 * c
    used = sorted({q for tri in keep_tris for q in tri})
    remap = {o: n for n, o in enumerate(used)}
    att['vertices'] = [x for o in used for x in parsed[o]]
    if len(uvs) == 2 * len(parsed):
        att['uvs'] = [uvs[2 * o + j] for o in used for j in (0, 1)]
    att['triangles'] = [remap[q] for tri in keep_tris for q in tri]
    att.pop('edges', None)
    att.pop('hull', None)
    return orig_nt - len(keep_tris)


def _split_mesh_components(tris):
    """把三角形列表按共享顶点索引拆成连通分量。"""
    par = {}

    def find(x):
        while par.get(x, x) != x:
            par[x] = par.get(par[x], par[x])
            x = par[x]
        return x

    for i0, i1, i2 in tris:
        r0, r1, r2 = find(i0), find(i1), find(i2)
        if r1 != r0:
            par[r1] = r0
        if r2 != r0:
            par[r2] = r0
    comps = {}
    for tri in tris:
        comps.setdefault(find(tri[0]), []).append(tri)
    return list(comps.values())


def _eval_idle_world_pos(sk, atts, anim='idle', t=None):
    """按 setup + 动作 anim 的骨骼姿态计算每个启用槽的顶点世界坐标 (wx, wy)。
    t 为 None 时取每条时间轴的首个关键帧（原来的 idle 首帧行为）；否则取 time ≤ t 的最后一个关键帧（不插值，够判断正反面）。"""
    import math
    bones = [dict(b) for b in (sk.get('bones') or [])]
    bidx = {b.get('name'): i for i, b in enumerate(bones)}
    ab = ((sk.get('animations') or {}).get(anim) or {}).get('bones') or {}

    def key(tl):
        if t is None:
            return tl[0]
        k = tl[0]
        for x in tl:
            if x.get('time', 0.0) <= t + 1e-6:
                k = x
            else:
                break
        return k
    for bn, tl in ab.items():
        if bn not in bidx:
            continue
        b = bones[bidx[bn]]
        if tl.get('rotate'):
            k = key(tl['rotate'])
            b['rotation'] = b.get('rotation', 0.0) + k.get('angle', k.get('value', 0.0))
        if tl.get('translate'):
            k = key(tl['translate'])
            b['x'] = b.get('x', 0.0) + k.get('x', 0.0)
            b['y'] = b.get('y', 0.0) + k.get('y', 0.0)
        if tl.get('scale'):
            k = key(tl['scale'])
            b['scaleX'] = b.get('scaleX', 1.0) * k.get('x', 1.0)
            b['scaleY'] = b.get('scaleY', 1.0) * k.get('y', 1.0)
        if t is not None and tl.get('shear'):
            k = key(tl['shear'])
            b['shearX'] = b.get('shearX', 0.0) + k.get('x', 0.0)
            b['shearY'] = b.get('shearY', 0.0) + k.get('y', 0.0)

    def bmat(b):
        rot = math.radians(b.get('rotation', 0.0))
        sx, sy = b.get('scaleX', 1.0), b.get('scaleY', 1.0)
        shx, shy = math.radians(b.get('shearX', 0.0)), math.radians(b.get('shearY', 0.0))
        return (math.cos(rot + shx) * sx, -math.sin(rot + shy) * sy,
                math.sin(rot + shx) * sx, math.cos(rot + shy) * sy,
                b.get('x', 0.0), b.get('y', 0.0))

    wc = {}

    def wmat(name):
        if name not in wc:
            b = bones[bidx[name]]
            m = bmat(b)
            par = b.get('parent')
            if par in bidx:
                m = _mat_mul(wmat(par), m)
            wc[name] = m
        return wc[name]

    slot_pos, ymax_all = {}, 800.0
    for s in (sk.get('slots') or []):
        sn = s.get('name')
        an = s.get('attachment') or ''
        att = (atts.get(sn) or {}).get(an)
        if not att or not att.get('vertices') or not att.get('triangles'):
            continue
        v, pos, i = att['vertices'], [], 0
        while i < len(v):
            c = int(v[i])
            wx = wy = 0.0
            for k in range(c):
                bi = int(v[i + 1 + 4 * k])
                m = wmat(bones[bi].get('name')) if 0 <= bi < len(bones) else (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                lx, ly, w = v[i + 2 + 4 * k], v[i + 3 + 4 * k], v[i + 4 + 4 * k]
                wx += w * (m[0] * lx + m[1] * ly + m[4])
                wy += w * (m[2] * lx + m[3] * ly + m[5])
            pos.append((wx, wy))
            i += 1 + 4 * c
        if pos:
            slot_pos[sn] = pos
            ymax_all = max(ymax_all, max(q[1] for q in pos))
    return slot_pos, ymax_all


# 「内衬后置」（把纯脸插槽之后、看起来盖在眼颊上的小块挪到脸后面）关掉：2026-12-04 用户反馈无声铃鹿等用表情时眼睛没了、
# 待机刘海缺一块——被挪到脸后面的正是眼睛附近的部件。曼城茶座（用户确认效果正常）从来不走这一步，
# 用户要求「复刻曼城茶座的做法到所有赛马娘」：只做背面剔除 + 前刘海挪到脸前。
UMA_BACK_LINING = True
# 大块刘海挪到脸前时，原来会把其中「看着像穿帮内衬」的一部分三角形留在脸后面 → 被脸挡住，待机时刘海缺一块
# （2026-12-04 用户：「待机状态下的刘海也没了一部分」）。关掉：整块刘海一起挪到脸前。
# 2026-12-04 撤回：下面三项（整块挪刘海、表情里固定眼部骨骼、脸插槽多留三角形）离线对照 3D 原版后发现让无声铃鹿变差
# （思考表情原版是闭眼，固定眼部后变成睁眼斜视；打招呼/称赞眼睛被压低），用户：「最开始都修好了，现在又修烂了」。
# 恢复成原来的处理，只留真正的 bug 修复。开关留着，环境变量可以临时打开做离线对比。
UMA_BANG_SPLIT = os.environ.get('UMA_BANG_SPLIT', '1') == '1'
UMA_FREEZE_EYES = os.environ.get('UMA_FREEZE_EYES', '0') == '1'
UMA_FACE_EVER_FRONT = os.environ.get('UMA_FACE_EVER_FRONT', '1') == '1'
# 刘海和后脑勺连成一大块时逐个三角形挑出刘海挪到脸前（2026-12-04 特别周额头一条皮肤色带子）
UMA_BANG_TRI = False     # 试过，特别周的刘海部件剔除后已碎成小块、颜色也对不上，没效果，先关掉


def _tl_at(tl, t, fields, angle=False):
    """3.8/4.2 JSON 时间轴在 t 的值（线性插值；只有一个关键帧或越界时取端点）。"""
    if not tl:
        return None
    ks = [(k.get('time', 0.0), k) for k in tl]
    if t <= ks[0][0]:
        k = ks[0][1]
        return [k.get(f, 0.0 if f in ('angle', 'value', 'x', 'y') else 1.0) for f in fields]
    for (t0, k0), (t1, k1) in zip(ks, ks[1:]):
        if t0 <= t <= t1:
            u = 0.0 if t1 <= t0 or k0.get('curve') == 'stepped' else (t - t0) / (t1 - t0)
            return [k0.get(f, 0.0) + (k1.get(f, 0.0) - k0.get(f, 0.0)) * u for f in fields]
    k = ks[-1][1]
    return [k.get(f, 0.0) for f in fields]


def _flat_bone_mat(b, a, t):
    """扁平骨骼（都挂在根上）在动作 a 的 t 时刻的 2×3 变换（setup 叠加时间轴）。"""
    import math
    tl = (a.get('bones') or {}).get(b['name']) or {}
    rot = b.get('rotation', 0.0)
    if tl.get('rotate'):
        k = tl['rotate'][0]
        rot += _tl_at(tl['rotate'], t, ['angle' if 'angle' in k else 'value'])[0]
    x, y = b.get('x', 0.0), b.get('y', 0.0)
    if tl.get('translate'):
        dx, dy = _tl_at(tl['translate'], t, ['x', 'y'])
        x, y = x + dx, y + dy
    sx, sy = b.get('scaleX', 1.0), b.get('scaleY', 1.0)
    if tl.get('scale'):
        ks = tl['scale']
        mx, my = _tl_at([dict(k, x=k.get('x', 1.0), y=k.get('y', 1.0)) for k in ks], t, ['x', 'y'])
        sx, sy = sx * mx, sy * my
    shx, shy = b.get('shearX', 0.0), b.get('shearY', 0.0)
    if tl.get('shear'):
        dx, dy = _tl_at(tl['shear'], t, ['x', 'y'])
        shx, shy = shx + dx, shy + dy
    r1, r2 = math.radians(rot + shx), math.radians(rot + shy)
    return (math.cos(r1) * sx, -math.sin(r2) * sy, math.sin(r1) * sx, math.cos(r2) * sy, x, y)


def _mat_inv(m):
    a, b, c, d, x, y = m
    det = a * d - b * c
    if abs(det) < 1e-12:
        return None
    ia, ib, ic, id_ = d / det, -b / det, -c / det, a / det
    return (ia, ib, ic, id_, -(ia * x + ib * y), -(ic * x + id_ * y))


def freeze_uma_eyes(sk, fps=15.0):
    """赛马娘 3D 模型闭眼靠表情变形（眼皮盖下来 + 眼线贴图），骨骼动画表达不了：表情里眼睛被盖住、眼线又画不出来，
    脸上就只剩一块皮肤（2026-12-04 用户：无声铃鹿等用表情时眼睛没了；曼城茶座的表情本来就不闭眼，所以正常）。
    做法：找出只带动眼睛那一带的骨骼（脸插槽里主要影响脸框 45%～80% 高度的骨骼 + 整个落在这一带的小插槽的骨骼，
    不含头骨），在除待机以外的动作里改成「头骨当前变换 × 待机首帧时它相对头骨的变换」——眼睛跟着头动，保持睁眼。
    骨骼都直接挂在根上（每根每帧单独拟合），所以要按头骨换算，不能直接抄待机的数值。返回改了几根骨骼。"""
    import math
    skins = sk.get('skins') or []
    default = next((x for x in skins if x.get('name') == 'default'), None) if isinstance(skins, list) else None
    anims = sk.get('animations') or {}
    if not default or 'idle' not in anims:
        return 0
    atts = default.get('attachments') or {}
    bones = sk.get('bones') or []
    if any(b.get('parent') not in (None, bones[0].get('name')) for b in bones[1:]):
        return 0                                    # 不是扁平骨骼（不是这套导出的数据），不动

    def verts(att):
        v, i, out = att.get('vertices') or [], 0, []
        while i < len(v):
            c = int(v[i])
            out.append([(int(v[i + 1 + 4 * k]), v[i + 4 + 4 * k]) for k in range(c)])
            i += 1 + 4 * c
        return out
    slots = [x for x in sk.get('slots') or [] if x.get('attachment') and not x['name'].endswith('_o')
             and (atts.get(x['name']) or {}).get(x['attachment'])]
    if not slots:
        return 0

    def att_of(x):
        return atts[x['name']][x['attachment']]
    face = max(slots, key=lambda x: (min(att_of(x).get('uvs', [1])[0::2] or [1]) < 0.15) * len(att_of(x).get('triangles') or []))
    fatt = att_of(face)
    if len(fatt.get('triangles') or []) < 900 * 3:
        return 0
    wp = _eval_idle_world_pos(sk, atts)[0]
    fpos = wp.get(face['name'])
    fv = verts(fatt)
    if not fpos or len(fpos) != len(fv):
        return 0
    tot, inband = {}, {}
    for vw in fv:
        for b, x in vw:
            tot[b] = tot.get(b, 0.0) + x
    head = max(tot, key=tot.get)
    ys = [p[1] for p in fpos]
    xs = [p[0] for p in fpos]
    y0, y1 = min(ys) + 0.45 * (max(ys) - min(ys)), min(ys) + 0.80 * (max(ys) - min(ys))
    for vw, p in zip(fv, fpos):
        if y0 <= p[1] <= y1:
            for b, x in vw:
                inband[b] = inband.get(b, 0.0) + x
    chosen = {b for b, x in inband.items() if b != head and x > 0.8 * tot[b] and tot[b] > 0.5}
    for x in slots:
        if x is face or len(att_of(x).get('triangles') or []) > 1800:
            continue
        ps = wp.get(x['name'])
        if not ps:
            continue
        inside = sum(1 for p in ps if y0 - 5 <= p[1] <= y1 + 5 and min(xs) <= p[0] <= max(xs)) / len(ps)
        if inside > 0.95:
            for vw in verts(att_of(x)):
                for b, _w in vw:
                    if b != head:
                        chosen.add(b)
    if not chosen:
        return 0
    hb = bones[head]
    idle = anims['idle']
    mh0_inv = _mat_inv(_flat_bone_mat(hb, idle, 0.0))
    if mh0_inv is None:
        return 0
    rel = {b: _mat_mul(mh0_inv, _flat_bone_mat(bones[b], idle, 0.0)) for b in chosen}
    for an, a in anims.items():
        if an == 'idle':
            continue
        dur = max([k.get('time', 0.0) for tl in (a.get('bones') or {}).values() for kk in tl.values() for k in kk] or [0.0])
        n = max(1, int(round(dur * fps)))
        times = [round(dur * j / n, 4) for j in range(n + 1)]
        mh = [_flat_bone_mat(hb, a, t) for t in times]
        abones = a.setdefault('bones', {})
        for b in chosen:
            bd = bones[b]
            rk, tk, sk_, shk = [], [], [], []
            prev = None
            for t, m in zip(times, mh):
                aa, bb, cc, dd, x, y = _mat_mul(m, rel[b])
                sx, sy = math.hypot(aa, cc), math.hypot(bb, dd)
                r = math.degrees(math.atan2(cc, aa))
                shy = (math.degrees(math.atan2(-bb, dd)) - r + 180.0) % 360.0 - 180.0
                ang = r - bd.get('rotation', 0.0)
                if prev is not None:
                    ang = prev + ((ang - prev + 180.0) % 360.0 - 180.0)
                prev = ang
                rk.append({'time': t, 'angle': round(ang, 3)})
                tk.append({'time': t, 'x': round(x - bd.get('x', 0.0), 3), 'y': round(y - bd.get('y', 0.0), 3)})
                sk_.append({'time': t, 'x': round(sx / (bd.get('scaleX', 1.0) or 1.0), 5), 'y': round(sy / (bd.get('scaleY', 1.0) or 1.0), 5)})
                shk.append({'time': t, 'x': round(-bd.get('shearX', 0.0), 3), 'y': round(shy - bd.get('shearY', 0.0), 3)})
            abones[bd['name']] = {'rotate': rk, 'translate': tk, 'scale': sk_, 'shear': shk}
    return len(chosen)


def _eval_slot_world_pos(sk, att, anim, t):
    """快速计算单插槽网格在动作 anim 的 t 时刻各顶点世界坐标（只求该插槽涉及骨骼）。"""
    bones = sk['bones']
    v = att['vertices']
    mats = {}
    i = 0
    out = []
    while i < len(v):
        c = int(v[i])
        wx = wy = 0.0
        for m in range(c):
            bi = int(v[i + 1 + 4 * m])
            mat = mats.get(bi)
            if mat is None:
                mat = mats[bi] = _flat_bone_mat(bones[bi], anim, t)
            lx, ly, w = v[i + 2 + 4 * m], v[i + 3 + 4 * m], v[i + 4 + 4 * m]
            a_, b_, cc_, dd_, tx, ty = mat
            wx += (a_ * lx + b_ * ly + tx) * w
            wy += (cc_ * lx + dd_ * ly + ty) * w
        out.append((wx, wy))
        i += 1 + 4 * c
    return out


def _collect_uma_emote_motion(sk, slots, atts, pos0, face_idx, fsn, fy0):
    """从原始 drawOrder 提取真正大幅挥动手腕/前臂的手臂抬层关键帧（不再恢复背面三角，避免躯干/裙摆撕裂）。"""
    import numpy as np
    if face_idx is None:
        return {}, set(), {}
    emote_move = {}
    centroids0 = {sn: np.mean(pos0[sn], axis=0) for sn in pos0 if pos0[sn]}
    att_of = {}
    for s in slots:
        sn = s.get('name') or ''
        an_s = s.get('attachment') or ''
        if not an_s or sn.endswith('_o'):
            continue
        att = (atts.get(sn) or {}).get(an_s)
        ps0 = pos0.get(sn)
        if not att or not ps0 or not att.get('triangles'):
            continue
        att_of[sn] = att

    for an_, a_ in (sk.get('animations') or {}).items():
        if an_ in ('idle', 'extra_2'):
            continue
        dos = a_.get('drawOrder') or a_.get('draworder') or []
        if not dos:
            continue
        dur = max([k.get('time', 0.0) for tl in (a_.get('bones') or {}).values() for kk in tl.values() for k in kk] or [0.0])
        for j in range(5):
            ps_all = _eval_idle_world_pos(sk, atts, an_, dur * j / 4)[0]
            for sn, pst in ps_all.items():
                if sn not in att_of:
                    continue
                mv = float(np.linalg.norm(np.mean(pst, axis=0) - centroids0[sn]))
                if mv > emote_move.get((an_, sn), 0.0):
                    emote_move[(an_, sn)] = mv

    setup = [s.get('name') or '' for s in slots]
    setup_idx = {s: i for i, s in enumerate(setup)}
    uma_front_by_anim = {}
    for an_, a_ in (sk.get('animations') or {}).items():
        if an_ in ('idle', 'extra_2'):
            continue
        dos = a_.get('drawOrder') or a_.get('draworder') or []
        if not dos:
            continue
        uf_keys = []
        for kf in dos:
            offs = kf.get('offsets') or []
            if not offs:
                uf_keys.append({'time': kf.get('time', 0.0), 'slots': []})
                continue
            ord_ = _draw_decode(setup, offs)
            fi_k = ord_.index(fsn) if fsn in ord_ else face_idx
            front = []
            for oi, sn in enumerate(ord_):
                if sn.endswith('_o') or sn not in pos0 or sn not in att_of:
                    continue
                ps0 = pos0[sn]
                my = sum(p[1] for p in ps0) / len(ps0)
                if my >= fy0 - 50.0 or emote_move.get((an_, sn), 0.0) < 28.0:
                    continue
                nt_s = len(att_of[sn]['triangles']) // 3
                if nt_s <= 90 and oi > fi_k:
                    if f'{sn}_o' in setup_idx:
                        front.append(f'{sn}_o')
                    front.append(sn)
            uf_keys.append({'time': kf.get('time', 0.0), 'slots': front})
        if any(k['slots'] for k in uf_keys):
            uma_front_by_anim[an_] = uf_keys
    return {}, set(), uma_front_by_anim


def _sort_uma_face_layers(fatt, fpos, page_np, fy0, fh, keep_set=None):
    """按脸部图层重排闭合态三角形（口腔 -> 眼白 -> 眼球 -> 脸皮/眼皮 -> 暗色睫毛），返回重排后的三角形列表。"""
    import numpy as np
    ph, pw = page_np.shape[:2]
    ftris = fatt.get('triangles') or []
    fuvs = fatt.get('uvs') or []
    if not ftris or not fuvs or not fpos:
        return None
    ft_list = [(ftris[3 * k], ftris[3 * k + 1], ftris[3 * k + 2]) for k in range(len(ftris) // 3)]
    f_comps = _split_mesh_components(ft_list)
    if not f_comps:
        return None
    c0 = max(f_comps, key=len)
    u0m = min(fuvs[2 * v] for t in c0 for v in t)
    u0M = max(fuvs[2 * v] for t in c0 for v in t)
    v0m = min(fuvs[2 * v + 1] for t in c0 for v in t)
    v0M = max(fuvs[2 * v + 1] for t in c0 for v in t)
    eye_tris_set = set()
    eye_centers = []
    for c in f_comps:
        if 16 <= len(c) <= 36:
            us = [fuvs[2 * v] for t in c for v in t]
            vs = [fuvs[2 * v + 1] for t in c for v in t]
            if max(us) < u0m or min(us) > u0M or max(vs) < v0m or min(vs) > v0M:
                xs = [fpos[v][0] for t in c for v in t]
                ys = [fpos[v][1] for t in c for v in t]
                rad = max(float(np.hypot(np.array(xs) - np.mean(xs), np.array(ys) - np.mean(ys)).max()), 10.0)
                eye_centers.append((float(np.mean(xs)), float(np.mean(ys)), rad * 2.2))
                eye_tris_set.update(c)
    if not eye_centers:
        return None

    sample_w = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1 / 3, 1 / 3, 1 / 3), (0.5, 0.5, 0), (0, 0.5, 0.5), (0.5, 0, 0.5))
    layered = []
    for k, (i0, i1, i2) in enumerate(ft_list):
        if keep_set is not None and k not in keep_set:
            continue
        cx = (fpos[i0][0] + fpos[i1][0] + fpos[i2][0]) / 3.0
        cy = (fpos[i0][1] + fpos[i1][1] + fpos[i2][1]) / 3.0
        u = (fuvs[2 * i0] + fuvs[2 * i1] + fuvs[2 * i2]) / 3.0
        v = (fuvs[2 * i0 + 1] + fuvs[2 * i1 + 1] + fuvs[2 * i2 + 1]) / 3.0
        r, g, b, _ = [int(x) for x in page_np[min(ph - 1, max(0, int(v * ph))), min(pw - 1, max(0, int(u * pw)))]]
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        in_eye = any(((cx - ex) ** 2 + (cy - ey) ** 2) ** 0.5 <= rad for ex, ey, rad in eye_centers)
        min_lum = 255.0
        if in_eye and (i0, i1, i2) not in eye_tris_set:
            for a, b_, c_ in sample_w:
                uu = a * fuvs[2 * i0] + b_ * fuvs[2 * i1] + c_ * fuvs[2 * i2]
                vv = a * fuvs[2 * i0 + 1] + b_ * fuvs[2 * i1 + 1] + c_ * fuvs[2 * i2 + 1]
                rr, gg, bb, aa = [int(x) for x in page_np[min(ph - 1, max(0, int(vv * ph))), min(pw - 1, max(0, int(uu * pw)))]]
                if aa > 80:
                    ml = 0.299 * rr + 0.587 * gg + 0.114 * bb
                    if ml < min_lum:
                        min_lum = ml
        if (i0, i1, i2) in eye_tris_set:
            lay = 0
        elif cy < fy0 + 0.44 * fh and ((r > 150 and r - g > 30) or lum < 145):
            lay = -2
        elif in_eye and min(r, g, b) > 202 and (r - b) <= 11 and (r - g) <= 10:
            lay = -1
        elif in_eye and min_lum < 142:
            lay = 2
        else:
            lay = 1
        layered.append((lay, k, i0, i1, i2))
    layered.sort(key=lambda x: (x[0], x[1]))
    sorted_tups = [(i0, i1, i2) for _, _, i0, i1, i2 in layered]
    fatt['triangles'] = [v for t_ in sorted_tups for v in t_]
    return sorted_tups


def _build_uma_2state_face(sk, atts, slots, slot_pos, face_idx, page_np, fy0, fy1):
    """构建睁眼/闭眼双态脸部附件：睁眼帧保持原顺序不遮瞳孔，仅在闭眼帧切至含折叠眼皮与前景睫毛的 closed 附件。"""
    import numpy as np
    fsn = slots[face_idx].get('name') or ''
    fan = slots[face_idx].get('attachment') or ''
    fatt_src = (atts.get(fsn) or {}).get(fan)
    fpos = slot_pos.get(fsn)
    if not fatt_src or not fpos or not fatt_src.get('triangles') or not fatt_src.get('uvs'):
        return None, None, None, {}
    fatt_raw = _jcopy(fatt_src)
    ft = fatt_raw['triangles']
    fuvs = fatt_raw['uvs']
    ft_list = [(ft[3 * k], ft[3 * k + 1], ft[3 * k + 2]) for k in range(len(ft) // 3)]
    f_comps = _split_mesh_components(ft_list)
    if not f_comps:
        return fsn, fan, None, {}
    c0 = max(f_comps, key=len)
    u0m = min(fuvs[2 * v] for t in c0 for v in t)
    u0M = max(fuvs[2 * v] for t in c0 for v in t)
    v0m = min(fuvs[2 * v + 1] for t in c0 for v in t)
    v0M = max(fuvs[2 * v + 1] for t in c0 for v in t)
    fh = max(1e-3, fy1 - fy0)
    fxm = 0.5 * (min(p[0] for p in fpos) + max(p[0] for p in fpos))
    eye_tris_set, eye_centers, eye_cands = set(), [], []
    for c in f_comps:
        if 16 <= len(c) <= 36:
            us = [fuvs[2 * v] for t in c for v in t]
            vs = [fuvs[2 * v + 1] for t in c for v in t]
            if max(us) < u0m or min(us) > u0M or max(vs) < v0m or min(vs) > v0M:
                vs_u = sorted({v for t in c for v in t})
                xs = [fpos[v][0] for v in vs_u]
                ys = [fpos[v][1] for v in vs_u]
                mx, my = float(np.mean(xs)), float(np.mean(ys))
                rad = max(float(np.hypot(np.array(xs) - mx, np.array(ys) - my).max()), 8.0)
                eye_centers.append((mx, my, rad * 2.2))
                eye_tris_set.update(c)
                if len(c) == 24 and fy0 + 0.35 * fh <= my <= fy0 + 0.85 * fh:
                    eye_cands.append((mx, vs_u, rad))
    if not eye_centers:
        return fsn, fan, None, {}

    eyes_lr = []
    for side_c in ([c for c in eye_cands if c[0] < fxm], [c for c in eye_cands if c[0] >= fxm]):
        if side_c:
            best = max(side_c, key=lambda x: x[2])
            eyes_lr.append((best[1], best[2]))
    c0_verts = sorted({v for t in c0 for v in t})
    lid_verts = []
    if len(eyes_lr) == 2:
        for vs_u, rad in eyes_lr:
            ex0 = float(np.mean([fpos[v][0] for v in vs_u]))
            ey0 = float(np.mean([fpos[v][1] for v in vs_u]))
            lv = [v for v in c0_verts if abs(fpos[v][0] - ex0) <= rad * 1.1 and 0.1 * rad <= (fpos[v][1] - ey0) <= 1.5 * rad]
            rel0 = float(np.mean([fpos[v][1] - ey0 for v in lv])) / rad if lv else 0.0
            lid_verts.append((lv, rel0, rad))

    w0_list = [
        (fpos[i1][0] - fpos[i0][0]) * (fpos[i2][1] - fpos[i0][1]) - (fpos[i1][1] - fpos[i0][1]) * (fpos[i2][0] - fpos[i0][0])
        for i0, i1, i2 in ft_list
    ]
    eye_fold_idx = [
        k for k, (i0, i1, i2) in enumerate(ft_list)
        if (i0, i1, i2) not in eye_tris_set and w0_list[k] >= 0
        and any(((fpos[i0][0] + fpos[i1][0] + fpos[i2][0]) / 3.0 - ex) ** 2
                + ((fpos[i0][1] + fpos[i1][1] + fpos[i2][1]) / 3.0 - ey) ** 2 <= r * r
                for ex, ey, r in eye_centers)
    ]
    if not eye_fold_idx and len(eyes_lr) < 2:
        return fsn, fan, None, {}

    f_ever = set()
    closed_timelines = {}
    has_any_closed = False
    for an_, a_ in (sk.get('animations') or {}).items():
        if an_ == 'extra_2':
            continue
        dur = _anim_end(a_)
        n_samp = max(2, int(round(dur * 15)) + 1)
        keys = []
        last_st = None
        for j in range(n_samp):
            t_ = round(dur * j / max(1, n_samp - 1), 4)
            ps_ = _eval_slot_world_pos(sk, fatt_raw, a_, t_)
            if len(eyes_lr) == 2 and all(lv for lv, _, _ in lid_verts):
                exL = float(np.mean([ps_[v][0] for v in eyes_lr[0][0]]))
                eyL = float(np.mean([ps_[v][1] for v in eyes_lr[0][0]]))
                exR = float(np.mean([ps_[v][0] for v in eyes_lr[1][0]]))
                eyR = float(np.mean([ps_[v][1] for v in eyes_lr[1][0]]))
                dx, dy = exR - exL, eyR - eyL
                ln = max(1e-6, float(np.hypot(dx, dy)))
                ux, uy = -dy / ln, dx / ln
                if uy < 0:
                    ux, uy = -ux, -uy
                max_drop = -1.0
                for (vs_u, _r), (lv, rel0, rad) in zip(eyes_lr, lid_verts):
                    ex_t = float(np.mean([ps_[v][0] for v in vs_u]))
                    ey_t = float(np.mean([ps_[v][1] for v in vs_u]))
                    rel_t = float(np.mean([(ps_[v][0] - ex_t) * ux + (ps_[v][1] - ey_t) * uy for v in lv])) / rad
                    if rel0 - rel_t > max_drop:
                        max_drop = rel0 - rel_t
                is_closed = max_drop >= 0.38
            else:
                cf = sum(
                    1 for k in eye_fold_idx
                    if (ps_[ft_list[k][1]][0] - ps_[ft_list[k][0]][0]) * (ps_[ft_list[k][2]][1] - ps_[ft_list[k][0]][1])
                    - (ps_[ft_list[k][1]][1] - ps_[ft_list[k][0]][1]) * (ps_[ft_list[k][2]][0] - ps_[ft_list[k][0]][0]) < -1.0
                )
                is_closed = cf >= 3
            if is_closed:
                for k, (i0, i1, i2) in enumerate(ft_list):
                    if (ps_[i1][0] - ps_[i0][0]) * (ps_[i2][1] - ps_[i0][1]) - (ps_[i1][1] - ps_[i0][1]) * (ps_[i2][0] - ps_[i0][0]) < -0.5:
                        f_ever.add(k)
            st_ = 'closed' if is_closed else 'open'
            if st_ != last_st:
                keys.append({'time': t_, 'name': f'{fan}_closed' if st_ == 'closed' else fan})
                last_st = st_
        if any(k['name'] != fan for k in keys):
            has_any_closed = True
            closed_timelines[an_] = keys
        else:
            closed_timelines[an_] = [{'time': 0, 'name': fan}]
    if not has_any_closed:
        return fsn, fan, None, {}

    keep_set = {k for k in range(len(ft_list)) if w0_list[k] < 0 or k in f_ever}
    fatt_closed = _jcopy(fatt_raw)
    sorted_tups = _sort_uma_face_layers(fatt_closed, fpos, page_np, fy0, fy1 - fy0, keep_set=keep_set)
    if not sorted_tups:
        return fsn, fan, None, {}
    _compact_mesh_att(fatt_closed, sorted_tups)
    return fsn, fan, fatt_closed, closed_timelines


def _lift_uma_forehead_bangs(sk, atts, page_np, ref_match_dist, existing_names, fsn, fx0, fx1, fy0, fh):
    """把仍留在脸后方、但位于额头发际线区域（眼上且匹配参考图）的刘海三角形单拆并提到脸前。"""
    ph, pw = page_np.shape[:2]
    cur_slots = sk.get('slots') or []
    cur_fidx = next((i for i, s in enumerate(cur_slots) if s.get('name') == fsn), None)
    if cur_fidx is None or fh <= 1e-3:
        return 0
    pos_cur, _ = _eval_idle_world_pos(sk, atts, 'idle', 0.0)
    add_front = []
    for idx in range(cur_fidx):
        s = cur_slots[idx]
        sn = s.get('name') or ''
        an_s = s.get('attachment') or ''
        if not an_s or sn.endswith('_o'):
            continue
        att = (atts.get(sn) or {}).get(an_s)
        ps = pos_cur.get(sn)
        if not att or not ps or not att.get('triangles'):
            continue
        tris = att['triangles']
        uvs = att['uvs']
        if len(tris) // 3 < 120:
            continue
        col_hex = (s.get('color') or 'ffffffff').ljust(8, 'f')
        cr, cg, cb = [int(col_hex[j:j + 2], 16) / 255.0 for j in (0, 2, 4)]
        tri_tups = [(tris[3 * k], tris[3 * k + 1], tris[3 * k + 2]) for k in range(len(tris) // 3)]
        lift_idx = set()
        for k, (i0, i1, i2) in enumerate(tri_tups):
            cx = (ps[i0][0] + ps[i1][0] + ps[i2][0]) / 3.0
            cy = (ps[i0][1] + ps[i1][1] + ps[i2][1]) / 3.0
            if fx0 - 4 <= cx <= fx1 + 4 and cy >= fy0 + 0.68 * fh:
                u = (uvs[2 * i0] + uvs[2 * i1] + uvs[2 * i2]) / 3.0
                v = (uvs[2 * i0 + 1] + uvs[2 * i1 + 1] + uvs[2 * i2 + 1]) / 3.0
                samp = page_np[min(ph - 1, max(0, int(v * ph))), min(pw - 1, max(0, int(u * pw)))]
                if samp[3] > 128 and ref_match_dist(cx, cy, samp, cr, cg, cb) <= 80.0:
                    lift_idx.add(k)
        if len(lift_idx) >= 5:
            stay_tups = [t_ for k, t_ in enumerate(tri_tups) if k not in lift_idx]
            lift_tups = [t_ for k, t_ in enumerate(tri_tups) if k in lift_idx]
            if stay_tups and lift_tups:
                nsn = f'{sn}__f2'
                while nsn in existing_names:
                    nsn += '_'
                existing_names.add(nsn)
                latt = _jcopy(att)
                _compact_mesh_att(att, stay_tups)
                _compact_mesh_att(latt, lift_tups)
                atts[nsn] = {nsn: latt}
                add_front.append(dict(s, name=nsn, attachment=nsn))
    if add_front:
        sk['slots'] = cur_slots[:cur_fidx + 1] + add_front + cur_slots[cur_fidx + 1:]
    return len(add_front)


def clean_uma_spine(sk, page_img, ref_img, meta):
    """修正赛马娘 3D→2D Spine 网格的双面背面穿帮、前发被脸遮挡以及纯脸槽后方遮眼内衬。

    1. 背面剔除：同时导出正背面的网格仅保留前向三角（wa < 0），小单面高光片 (<=40) 保留。
    2. 前发前置：把本应在脸槽前显示、却错排在 face_idx 之前的前发组件与大型刘海组件移至 face_idx 之后
       （大组件下端若有严重穿帮且位于眉眼区内的内衬三角仍留在原层）。
    3. 内衬后置：对纯脸分槽（max(u) < 0.55，如 3601 p37）之后错盖在眼颊上的小块内衬组件移至 face_idx 之前。"""
    import numpy as np
    skins = sk.get('skins') or []
    default_skin = next((x for x in skins if x.get('name') == 'default'), None) if isinstance(skins, list) else None
    if not default_skin or not page_img or not ref_img or not meta or 'rect' not in meta:
        return 0
    atts = default_skin.get('attachments') or {}
    slots = sk.get('slots') or []
    # 数据包里已按 3D 深度分好层的（脸前的刘海拆成 *_zf、眉毛拆成 *_zm，见开发辅助 face_fix.py）：
    # 不再按参考帧颜色猜刘海、挪内衬（2、3 步），那两步会把侧面头发误挪到脸前（特别周左眼旁的深色楔形）
    layered = any(re.search(r'_z[fm](_o)?$', s.get('name') or '') for s in slots)
    slot_pos, ymax_all = _eval_idle_world_pos(sk, atts)

    head_cutoff = ymax_all - 300.0
    face_idx, face_box, face_is_pure, best_nt = None, None, False, 0
    for idx, s in enumerate(slots):
        sn = s.get('name') or ''
        pos = slot_pos.get(sn)
        att = (atts.get(sn) or {}).get(s.get('attachment') or '')
        if not pos or not att or sn.endswith('_o'):
            continue
        uvs = att.get('uvs') or []
        if not uvs:
            continue
        us, vs = uvs[0::2], uvs[1::2]
        ys = [q[1] for q in pos]
        xs = [q[0] for q in pos]
        nt = len(att.get('triangles') or []) // 3
        my = sum(ys) / len(ys)
        if my > head_cutoff and 1500 <= nt <= 2600 and nt > best_nt:
            best_nt = nt
            face_idx = idx
            face_box = (min(xs), max(xs), min(ys), max(ys))
            face_is_pure = max(us) < 0.55
    if face_idx is None:
        for idx, s in enumerate(slots):
            sn = s.get('name') or ''
            pos = slot_pos.get(sn)
            att = (atts.get(sn) or {}).get(s.get('attachment') or '')
            if not pos or not att or sn.endswith('_o'):
                continue
            uvs = att.get('uvs') or []
            if not uvs:
                continue
            us, vs = uvs[0::2], uvs[1::2]
            ys = [q[1] for q in pos]
            xs = [q[0] for q in pos]
            nt = len(att.get('triangles') or []) // 3
            if nt >= 900 and max(ys) > head_cutoff and min(us) < 0.15 and max(vs) > 0.70 and nt > best_nt:
                best_nt = nt
                face_idx = idx
                face_box = (min(xs), max(xs), min(ys), max(ys))
                face_is_pure = max(us) < 0.55

    rx0, ry0, rx1, ry1 = meta['rect']
    rw, rh = ref_img.size
    ref = np.array(ref_img.convert('RGBA'), dtype=np.float32)
    pw, ph = page_img.size
    page_np = np.array(page_img.convert('RGBA'), dtype=np.uint8)

    def ref_match_dist(cx, cy, samp, cr, cg, cb):
        fx = int(round((512.0 + cx - rx0) / max(rx1 - rx0, 1e-6) * (rw - 1)))
        fy = int(round((1024.0 - cy - ry0) / max(ry1 - ry0, 1e-6) * (rh - 1)))
        if not (0 <= fx < rw and 0 <= fy < rh):
            return 0.0
        nb = ref[max(0, fy - 3):min(rh, fy + 4), max(0, fx - 3):min(rw, fx + 4)]
        if np.max(nb[..., 3]) < 20:
            return 999.0
        sc = np.array([samp[0] * cr, samp[1] * cg, samp[2] * cb], dtype=np.float32)
        return float(np.min(np.sum(np.abs(nb[..., :3] - sc[None, None, :]), axis=-1)))

    fx0, fx1, fy0, fy1 = face_box if face_box else (0.0, 0.0, 0.0, 0.0)
    forehead_y = fy0 + 0.55 * (fy1 - fy0)
    # 闭眼时上眼皮/睫毛与手臂翻转面在待机首帧是背面：采样动作保留翻转正面过的三角形，重排脸部眼层，并保留表情手臂 drawOrder。
    ever_front, flip_slots, uma_front_by_anim = ({}, set(), {})
    fsn_2s = fan_2s = fatt_closed_2s = None
    closed_tl_2s = {}
    if not layered and face_idx is not None and not slots[face_idx].get('umaDyn'):
        fsn = slots[face_idx].get('name')
        if UMA_FACE_EVER_FRONT:
            fsn_2s, fan_2s, fatt_closed_2s, closed_tl_2s = _build_uma_2state_face(
                sk, atts, slots, slot_pos, face_idx, page_np, fy0, fy1)
            ever_front, flip_slots, uma_front_by_anim = _collect_uma_emote_motion(
                sk, slots, atts, slot_pos, face_idx, fsn, fy0)
    culled = 0
    reordered = 0
    existing_names = {s.get('name') for s in slots}
    face_slot_name = slots[face_idx].get('name') if face_idx is not None else None
    new_slots, back_slots, front_slots = [], [], []
    back_centers_by_slot = {}

    for idx, s in enumerate(slots):
        sn = s.get('name') or ''
        an = s.get('attachment') or ''
        pos = slot_pos.get(sn)
        att = (atts.get(sn) or {}).get(an)
        if not pos or not att or s.get('umaDyn'):
            # umaDyn：数据包里已按 3D 逐帧算好「哪些三角形朝前、按什么顺序画」的插槽（动作里切换附件），
            # 不能再按待机首帧静态剔除（2026-12-04 黄金船：表情里手翻转后一半的面被剔错，手碎成一片片）
            new_slots.append(s)
            continue
        tris = att['triangles']
        uvs = att['uvs']
        col_hex = (s.get('color') or 'ffffffff').ljust(8, 'f')
        cr, cg, cb = [int(col_hex[j:j + 2], 16) / 255.0 for j in (0, 2, 4)]

        neg_tris, pos_cnt = [], 0
        ever = ever_front.get(sn, set()) if sn in flip_slots else set()
        for t in range(len(tris) // 3):
            i0, i1, i2 = tris[3 * t], tris[3 * t + 1], tris[3 * t + 2]
            wa = (pos[i1][0] - pos[i0][0]) * (pos[i2][1] - pos[i0][1]) - (pos[i1][1] - pos[i0][1]) * (pos[i2][0] - pos[i0][0])
            if wa < 0 or t in ever:
                neg_tris.append((i0, i1, i2))
            else:
                pos_cnt += 1
        if neg_tris:
            kept = neg_tris
        elif pos_cnt <= 40:
            kept = [(tris[3 * t], tris[3 * t + 1], tris[3 * t + 2]) for t in range(len(tris) // 3)]
        else:
            culled += len(tris) // 3
            atts[sn].pop(an, None)
            continue

        stay_tris = kept
        # A) idx < face_idx：提升本应在脸上方的前发与大型刘海组件至 face_idx 之后
        if face_idx is not None and idx < face_idx and not sn.endswith('_o') and not layered:
            stay_tris, lift_tris = [], []
            for c_tris in _split_mesh_components(kept):
                cxs = [pos[tri[k]][0] for tri in c_tris for k in range(3)]
                cys = [pos[tri[k]][1] for tri in c_tris for k in range(3)]
                overlap_face = (min(cxs) < fx1 - 2 and max(cxs) > fx0 + 2
                                and max(cys) > fy0 + 0.35 * (fy1 - fy0) and min(cys) < fy1 + 20)
                if overlap_face:
                    match = tot = fh_match = fh_tot = 0
                    tri_dists = []
                    for i0, i1, i2 in c_tris:
                        cx = (pos[i0][0] + pos[i1][0] + pos[i2][0]) / 3.0
                        cy = (pos[i0][1] + pos[i1][1] + pos[i2][1]) / 3.0
                        if not (fx0 - 5 <= cx <= fx1 + 5 and fy0 <= cy <= fy1 + 30):
                            tri_dists.append((cy, 0.0, False))
                            continue
                        cu = (uvs[2 * i0] + uvs[2 * i1] + uvs[2 * i2]) / 3.0
                        cv = (uvs[2 * i0 + 1] + uvs[2 * i1 + 1] + uvs[2 * i2 + 1]) / 3.0
                        samp = page_np[min(ph - 1, max(0, int(cv * (ph - 1)))), min(pw - 1, max(0, int(cu * (pw - 1))))]
                        if samp[3] < 40:
                            tri_dists.append((cy, 0.0, False))
                            continue
                        d = ref_match_dist(cx, cy, samp, cr, cg, cb)
                        tri_dists.append((cy, d, True))
                        if fx0 <= cx <= fx1 and fy0 <= cy <= fy1:
                            tot += 1
                            if d <= 45.0:
                                match += 1
                        if fx0 - 5 <= cx <= fx1 + 5 and forehead_y <= cy <= fy1 + 30:
                            fh_tot += 1
                            if d <= 55.0:
                                fh_match += 1
                    is_v10 = tot >= 5 and match / tot >= 0.72
                    is_big = len(c_tris) >= 120 and fh_tot >= 15 and fh_match / fh_tot >= 0.62
                    if is_v10 or is_big:
                        for tri, (cy, d, valid_s) in zip(c_tris, tri_dists):
                            if UMA_BANG_SPLIT and is_big and not is_v10 and valid_s and cy < fy0 + 0.56 * (fy1 - fy0) and d > 80.0:
                                stay_tris.append(tri)
                            else:
                                lift_tris.append(tri)
                        continue
                    if UMA_BANG_TRI and len(c_tris) >= 120:
                        # 刘海和后脑勺头发连成一大块（特别周：都挂在头骨上，整块按平均深度排在脸后面，额头皮肤盖住刘海）：
                        # 整块不能挪（后脑勺会盖住脸），逐个三角形看——在脸框眼睛以上的部分，颜色和 3D 原版画面同位置一致
                        # （说明原版这里看得到头发，就是刘海）的挪到脸前，其余留在后面
                        for tri, (cy, d, valid_s) in zip(c_tris, tri_dists):
                            if valid_s and cy >= fy0 + 0.45 * (fy1 - fy0) and d <= 35.0:
                                lift_tris.append(tri)
                            else:
                                stay_tris.append(tri)
                        continue
                stay_tris.extend(c_tris)
            if lift_tris:
                reordered += 1
                new_sn = f'{sn}__f'
                while new_sn in existing_names:
                    new_sn += '_'
                existing_names.add(new_sn)
                new_att = _jcopy(att)
                _compact_mesh_att(new_att, lift_tris)
                atts[new_sn] = {new_sn: new_att}
                front_slots.append(dict(s, name=new_sn, attachment=new_sn))

        # B) idx > face_idx：仅在分离纯脸槽（face_is_pure）中把误排眼颊前的内衬小块退到 face 之前
        elif UMA_BACK_LINING and face_idx is not None and face_is_pure and idx > face_idx and face_box and not layered:
            stay_tris, hidden_tris = [], []
            for c_tris in _split_mesh_components(kept):
                cxs = [pos[tri[k]][0] for tri in c_tris for k in range(3)]
                cys = [pos[tri[k]][1] for tri in c_tris for k in range(3)]
                in_face_overlap = (len(c_tris) <= 65 and min(cxs) < fx1 - 5 and max(cxs) > fx0 + 5
                                   and min(cys) < fy0 + 0.72 * (fy1 - fy0) and max(cys) > fy0)
                if in_face_overlap:
                    mism = tot = 0
                    for i0, i1, i2 in c_tris:
                        cx = (pos[i0][0] + pos[i1][0] + pos[i2][0]) / 3.0
                        cy = (pos[i0][1] + pos[i1][1] + pos[i2][1]) / 3.0
                        cu = (uvs[2 * i0] + uvs[2 * i1] + uvs[2 * i2]) / 3.0
                        cv = (uvs[2 * i0 + 1] + uvs[2 * i1 + 1] + uvs[2 * i2 + 1]) / 3.0
                        samp = page_np[min(ph - 1, max(0, int(cv * (ph - 1)))), min(pw - 1, max(0, int(cu * (pw - 1))))]
                        if samp[3] < 40:
                            continue
                        tot += 1
                        if ref_match_dist(cx, cy, samp, cr, cg, cb) > 75.0:
                            mism += 1
                    if tot >= 1 and mism / tot >= 0.45:
                        hidden_tris.extend(c_tris)
                        continue
                stay_tris.extend(c_tris)
            if hidden_tris and not sn.endswith('_o'):
                reordered += 1
                new_sn = f'{sn}__b'
                while new_sn in existing_names:
                    new_sn += '_'
                existing_names.add(new_sn)
                new_att = _jcopy(att)
                _compact_mesh_att(new_att, hidden_tris)
                atts[new_sn] = {new_sn: new_att}
                back_slots.append(dict(s, name=new_sn, attachment=new_sn))
                back_centers_by_slot[sn] = [
                    ((pos[i0][0] + pos[i1][0] + pos[i2][0]) / 3.0, (pos[i0][1] + pos[i1][1] + pos[i2][1]) / 3.0)
                    for i0, i1, i2 in hidden_tris
                ]

        if stay_tris:
            culled += _compact_mesh_att(att, stay_tris)
            new_slots.append(s)
        else:
            culled += len(tris) // 3
            atts[sn].pop(an, None)

    if back_centers_by_slot:
        # 若 {sn} 有内衬三角移到了脸后 {sn}__b，把描边槽 {sn}_o 同位置的三角一并剔掉，避免额头悬空遗留孤立描边黑点
        for s_o in new_slots:
            sn_o = s_o.get('name') or ''
            if not sn_o.endswith('_o') or sn_o[:-2] not in back_centers_by_slot:
                continue
            an_o = s_o.get('attachment') or ''
            att_o = (atts.get(sn_o) or {}).get(an_o)
            pos_o = slot_pos.get(sn_o)
            if not att_o or not pos_o or not att_o.get('triangles'):
                continue
            bcs = back_centers_by_slot[sn_o[:-2]]
            to_list = att_o['triangles']
            kept_o = []
            for qt in range(len(to_list) // 3):
                i0, i1, i2 = to_list[3 * qt], to_list[3 * qt + 1], to_list[3 * qt + 2]
                cx = (pos_o[i0][0] + pos_o[i1][0] + pos_o[i2][0]) / 3.0
                cy = (pos_o[i0][1] + pos_o[i1][1] + pos_o[i2][1]) / 3.0
                if not any((cx - bx) ** 2 + (cy - by) ** 2 <= 9.0 for bx, by in bcs):
                    kept_o.append((i0, i1, i2))
            if kept_o and len(kept_o) < len(to_list) // 3:
                _compact_mesh_att(att_o, kept_o)
    if back_slots or front_slots:
        fi = next((i for i, x in enumerate(new_slots) if x.get('name') == face_slot_name), None)
        if fi is not None:
            b_anchor = fi - 1 if fi > 0 and (new_slots[fi - 1].get('name') or '') == f'{face_slot_name}_o' else fi
            new_slots = new_slots[:b_anchor] + back_slots + new_slots[b_anchor:fi + 1] + front_slots + new_slots[fi + 1:]
        else:
            new_slots = back_slots + new_slots + front_slots
    sk['slots'] = new_slots
    # 整条插槽被剔掉时，皮肤里那一项（哪怕只剩空字典）也要删：Spine 读骨骼时皮肤里出现不存在的插槽会直接报错
    # 「Couldn't find slot … for skin default」，整个骨骼加载失败——对战入场立绘不显示、战斗里变成洋红色块
    # （2026-12-04 用户：除了曼城茶座，其它赛马娘都这样；3601 的 p23_o、p0、p4 被整条剔除）。
    keep = {x.get('name') for x in new_slots}
    for sn in [k for k in atts if k not in keep]:
        del atts[sn]
    if not layered and face_idx is not None and not slots[face_idx].get('umaDyn') and UMA_BANG_SPLIT and face_box:
        reordered += _lift_uma_forehead_bangs(
            sk, atts, page_np, ref_match_dist, existing_names, face_slot_name, fx0, fx1, fy0, fy1 - fy0)
        keep = {x.get('name') for x in sk['slots']}
    if fatt_closed_2s and fsn_2s in atts and fan_2s in atts[fsn_2s]:
        atts[fsn_2s][f'{fan_2s}_closed'] = fatt_closed_2s
        anims_sk = sk.get('animations') or {}
        for an_, keys in closed_tl_2s.items():
            if an_ in anims_sk:
                anims_sk[an_].setdefault('slots', {}).setdefault(fsn_2s, {})['attachment'] = keys
    if uma_front_by_anim:
        anims_sk = sk.get('animations') or {}
        for an_, uf_keys in uma_front_by_anim.items():
            if an_ in anims_sk:
                filtered = [{'time': k['time'], 'slots': [s_ for s_ in k['slots'] if s_ in keep]} for k in uf_keys]
                if any(k['slots'] for k in filtered):
                    anims_sk[an_]['umaFront'] = filtered
    return culled + reordered


def _rgba(im):
    """已经是 RGBA 就直接用（convert 会再拷一份，8192×8192 的图一份 256 MB）。拿到的图只读，别改它。"""
    return im if im.mode == 'RGBA' else im.convert('RGBA')


class _Lazy:
    """还没解开的一张图：只知道大小和「怎么得到」，真要用时才 get()。（2026-12-20 省内存：赛马娘有上千帧，
    以前全部解开、整批裁剪、整批缩放，一位就要 3～4.4 GB）"""
    __slots__ = ('size', '_make')

    def __init__(self, size, make):
        self.size, self._make = tuple(size), make

    width = property(lambda self: self.size[0])
    height = property(lambda self: self.size[1])

    def get(self):
        im = self._make()
        if im.size != self.size:
            raise ValueError(f'图片大小和预计的不一样：{im.size} != {self.size}')
        return im


def _real(im):
    return im.get() if isinstance(im, _Lazy) else im


def _each_real(ims, fn):
    """按顺序对每张图做 fn(图)，图用完就放；几张几张地并行解（解 WebP、缩放时不占 Python 锁）。"""
    from concurrent.futures import ThreadPoolExecutor
    ims = list(ims)
    n = min(4, os.cpu_count() or 1)
    if n <= 1 or not any(isinstance(x, _Lazy) for x in ims):
        return [fn(_real(x)) for x in ims]
    out = []
    with ThreadPoolExecutor(max_workers=n) as ex:
        for i in range(0, len(ims), 16):
            for im in ex.map(_real, ims[i:i + 16]):
                out.append(fn(im))
    return out


def classic_idle(leader, pack=None):
    """这位赛马娘的 3D 渲染帧：(meta, [待机帧 PIL…], {动作: [表情帧 PIL…]}) 或 None。
    优先读取已整合在 .svpack 内 `idle/{id}/` 下的数据；不存在时回退读取外置 `影之诗赛马娘动画数据.zip`。"""
    from PIL import Image
    k = str(leader.get('id'))
    if pack is not None and pack.has(f'idle/{k}/meta.json'):
        prefix = f'idle/{k}/'
        read_bytes = pack.read
    else:
        z = _classic_idle_zip()
        if not z:
            return None
        prefix = f'{k}/'
        def read_bytes(name):
            with _IDLE_ZIP_LOCK:
                return z.read(name)
    try:
        meta = json.loads(read_bytes(f'{prefix}meta.json').decode('utf-8'))
        def lazy(name):
            with Image.open(io.BytesIO(read_bytes(name))) as im:         # 只看大小，不解开
                size = im.size
            return _Lazy(size, lambda: Image.open(io.BytesIO(read_bytes(name))).convert('RGBA'))
        frames = [lazy(f'{prefix}{i:03d}.webp') for i in range(meta['frames'])]
        emotes = {c: [lazy(f'{prefix}e/{c}/{i:03d}.webp') for i in range(e['frames'])]
                  for c, e in (meta.get('emotes') or {}).items()}
        eh = meta.get('evo_hi') or {}
        hi = [lazy(f'{prefix}x/{i:03d}.webp') for i in range(eh.get('frames', 0))]
        eb = meta.get('evo_bg') or {}
        if eb:
            meta['_evo_bg'] = [Image.open(io.BytesIO(read_bytes(f'{prefix}eb/{i:03d}.webp'))).convert('RGBA') for i in range(eb.get('frames', 0))]
    except KeyError:
        return None
    sp = None
    if meta.get('spine') and os.environ.get('UMA_SPINE'):
        try:
            sp = (json.loads(read_bytes(f'{prefix}s/skel.json').decode('utf-8')),
                  Image.open(io.BytesIO(read_bytes(f'{prefix}s/page.webp'))).convert('RGBA'))
        except KeyError:
            sp = None
    if sp:
        n = sanitize_spine_anims(sp[0])
        if n:
            print(f'[一代主战者] 骨骼待机动作清理拟合退化的关键帧 {n} 个', flush=True)
        ne = freeze_uma_eyes(sp[0]) if UMA_FREEZE_EYES else 0
        if ne:
            print(f'[一代主战者] 赛马娘表情里眼部骨骼保持睁眼姿势 {ne} 根', flush=True)
        nc = clean_uma_spine(sp[0], sp[1], _real(frames[0]), meta)
        if nc:
            print(f'[一代主战者] 赛马娘骨骼背面剔除与前后层重排处理 {nc} 项', flush=True)
    return (meta, frames, emotes, hi, sp) if frames else None


def _alpha_bbox(im):
    return im.getchannel('A').point(lambda v: 255 if v > 8 else 0).getbbox()


def _crop_lazy(im, box):
    if not isinstance(im, _Lazy):
        return im.crop(box)
    return _Lazy((box[2] - box[0], box[3] - box[1]), lambda: im.get().crop(box))


def _tight_crop_frames(fs, rect, pad=2, uniform=False):
    """按非透明像素（A>8）裁边，并换算每帧在 1024 立绘坐标中的精确 [x0,y0,x1,y1]。
    uniform=True 时整段共用所有帧的并集包围盒（消除 60fps 待机逐帧裁边宽高跳变引起的亚像素抖动）。"""
    rx0, ry0, rx1, ry1 = rect
    out_fs, out_rects = [], []
    if uniform and fs:
        fw, fh = fs[0].size
        ub = None
        for bb in _each_real(fs, _alpha_bbox):
            if bb:
                ub = bb if ub is None else (min(ub[0], bb[0]), min(ub[1], bb[1]), max(ub[2], bb[2]), max(ub[3], bb[3]))
        if not ub:
            ub = (0, 0, min(4, fw), min(4, fh))
        else:
            ub = (max(0, ub[0] - pad), max(0, ub[1] - pad), min(fw, ub[2] + pad), min(fh, ub[3] + pad))
        kx, ky = (rx1 - rx0) / fw, (ry1 - ry0) / fh
        ur = (rx0 + ub[0] * kx, ry0 + ub[1] * ky, rx0 + ub[2] * kx, ry0 + ub[3] * ky)
        for fr in fs:
            out_fs.append(_crop_lazy(fr, ub))
            out_rects.append(ur)
        return out_fs, out_rects
    for fr, bb in zip(fs, _each_real(fs, _alpha_bbox)):
        fw, fh = fr.size
        if not bb:
            bb = (0, 0, min(4, fw), min(4, fh))
        else:
            bx0, by0, bx1, by1 = bb
            bb = (max(0, bx0 - pad), max(0, by0 - pad), min(fw, bx1 + pad), min(fh, by1 + pad))
        kx, ky = (rx1 - rx0) / fw, (ry1 - ry0) / fh
        out_fs.append(_crop_lazy(fr, bb))
        out_rects.append((rx0 + bb[0] * kx, ry0 + bb[1] * ky, rx0 + bb[2] * kx, ry0 + bb[3] * ky))
    return out_fs, out_rects


def static_idle(sv1, leader, img, atlas_text, kind='class', budget=None, pack=None, hq=False):
    """3D 渲染帧排进贴图（_repack_static）、加进一代骨骼（3.8 dict，原地修改）。新插槽 IDLE_SLOT 放在 body 上面：
    一代 idle 动作改成逐帧切换待机帧（body 不显示）；战斗模型（class）里有渲染帧的表情动作（greet、damage……）也换成逐帧
    切换（只有战斗里看得到的上半身）；其余动作把 IDLE_SLOT 关掉、照旧用官方立绘。
    对战立绘（vs）用不到进化过场，进化帧直接去掉（vs 包更小，腾出地方放待机帧）。返回 (新贴图, 新图集文本) 或 None。"""
    got = classic_idle(leader, pack=pack)
    if not got:
        return None
    meta, frames, emotes, hi, sp = got
    if kind != 'class':
        emotes, hi = {}, []
    if sp and not os.environ.get('UMA_SPINE'):
        sp = None
    if sp:
        # 骨骼动画版（仅在 UMA_SPINE=1 时启用）：待机和表情都用骨骼网格
        frames, emotes = [], {}
    skins = sv1.get('skins') or []
    if isinstance(skins, dict):
        return None
    default = next((s for s in skins if s.get('name') == 'default'), None)
    atts = (default or {}).get('attachments') or {}
    body = atts.get('body', {}).get('body')
    if not body or 'idle' not in sv1.get('animations', {}):
        return None
    bx0, by0, bx1, by1 = meta['box']
    w, h = bx1 - bx0, by1 - by0
    if abs(body.get('width', 0) - w) > 1 or abs(body.get('height', 0) - h) > 1:
        return None                              # 数据包和渲染数据不是同一批做的，位置对不上就不用
    idle_rect = list(meta['rect'])
    view = meta.get('view')
    if frames and kind == 'class' and view and idle_rect[1] < view < idle_rect[3] - 8:
        # 战斗里只看得到上半身（屏幕下沿以下看不见）：待机帧也只留这一段，底边淡出，省下贴图给表情帧
        frames, idle_rect = _crop_view(frames, idle_rect, view)
    s_idle = frames[0].width / (idle_rect[2] - idle_rect[0]) if frames else 1.0
    idle_rects = []
    if frames:
        frames, idle_rects = _tight_crop_frames(frames, idle_rect, uniform=True)
    names = [f'{IDLE_SLOT}_{i:03d}' for i in range(len(frames))]
    evo_bg = meta.get('_evo_bg') if kind == 'class' else None
    drop_evolve = kind != 'class'
    # 画质按目标包大小分配：已恢复 1 级 mip，不再扣减 MIP_COST；细分骨骼 JSON 较大时扣除超出的压缩体积以稳进原包预算
    sp_extra = 0
    if sp:
        sp_json_len = len(json.dumps(sp[0], ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
        sp_extra = max(0, int(sp_json_len * 0.135) - 650000)
    eff_budget = max(int((budget or DEFAULT_BUDGET) * 0.45), (budget or DEFAULT_BUDGET) - sp_extra)
    # 逐帧紧致裁边去掉了透明空白，纯实色 3D 帧在 BC7+LZMA 下约 1.70 像素/字节（略低于含大面积透明留白的 2.22）
    px_per_byte = 1.70 if (kind == 'class' and frames) else PX_PER_BYTE.get(kind, 4.4)
    cap = eff_budget * px_per_byte
    regs = _atlas_regions(img, atlas_text) or []
    if evo_bg and any(n_.startswith('evolve_') for n_, _w, _h in regs):
        # 数据里的进化背景层（eb/，192 像素的远景缩略）进游戏只剩 96 像素、再拉满全屏：背景糊成一片，里面的人物被放大成
        # 一个巨大的模糊人影，和前面的高清人物层对不上（2026-12-08 用户：「赛马娘进化动画背景重了一层很糊的，原本的进化
        # 动画背景也没了」）。一代原图集里有原版进化整帧（1024 像素，和高清人物层同一构图）时改用它当背景层
        evo_bg = None
    a0 = sum(w_ * h_ for n_, w_, h_ in regs if not n_.startswith('evolve_'))
    aev = 0 if (drop_evolve or evo_bg) else sum(w_ * h_ for n_, w_, h_ in regs if n_.startswith('evolve_'))
    aeb = sum(fr.width * fr.height for fr in evo_bg) if evo_bg else 0.0
    idle_max = (1.5 if hq else 1.0) if kind == 'class' else 2.0          # hq 下允许待机发挥原生 1.5x；入场立绘最高 2.0x
    t_idle = min(s_idle, idle_max)
    groups = [(frames, t_idle / s_idle)] if frames else []
    emote_max = 1.5 if hq else 1.0
    emo_rects = {}
    for c, fs in emotes.items():
        r = meta['emotes'][c]['rect']
        s_e = fs[0].width / (r[2] - r[0])
        fs_t, rects_t = _tight_crop_frames(fs, r)
        emotes[c] = fs_t
        emo_rects[c] = rects_t
        groups.append((fs_t, min(s_e, emote_max) / s_e))
    k_hi = 0.0
    hi_map = (meta.get('evo_hi') or {}).get('keys')
    has_tight_rects = bool((meta.get('evo_hi') or {}).get('rects'))
    if hi:
        if sp and len(hi) > 12 and not has_tight_rects:
            # 非逐帧紧致裁边时，把 47 帧抽帧保留 11 帧关键帧省体积
            n_hi = len(hi)
            kept_hi = [i for i in range(n_hi) if i % 5 == 0 or i == n_hi - 1]
            hi_map, j_hi = [], 0
            for i in range(n_hi):
                while j_hi + 1 < len(kept_hi) and kept_hi[j_hi + 1] <= i:
                    j_hi += 1
                hi_map.append(j_hi)
            hi = [hi[i] for i in kept_hi]
        rh = meta['evo_hi']['rect']
        s_h = hi[0].width / (rh[2] - rh[0])
        k_hi = min(s_h, EVOHI_MAX * (0.94 if sp else 1.0)) / s_h
        aev *= 0.36                              # 有高清人物层时，低清整帧只剩模糊的背景，最多 0.6 倍
    room = max(cap - a0 - (750000 if evo_bg else 0), 1.0)
    k_sp = 1.0
    if sp:
        # 骨骼动画的图集是待机和表情的全部画面，最优先：有其它帧竞争时最多占 70%，独占（如 vs）时允许吃到 98%
        a_sp = sp[1].width * sp[1].height
        sp_share = 0.70 if (hi or frames or emotes) else 0.98
        k_sp = max(0.5, min(1.0, (room * sp_share / a_sp) ** 0.5))
        room = max(room - a_sp * k_sp * k_sp, 1.0)
    aoth = aev + aeb + sum(sum(fr.width * fr.height for fr in fs) * k * k for fs, k in groups)
    ahi = (sum(fr.width * fr.height for fr in hi) * k_hi * k_hi) if hi else 0.0
    # 高画质(hq)模式保留完整表情帧（避免10fps/7.5fps卡顿）；仅非hq或极端爆面积时抽帧到 10fps
    if emotes and (not hq or aoth + ahi > room * 6.0):
        meta = dict(meta, emotes={c: dict(e) for c, e in meta['emotes'].items()})
        for idx_c, c in enumerate(list(emotes)):
            fs, rects_c, e = emotes[c], emo_rects[c], meta['emotes'][c]
            n_ = len(fs)
            kept = [i for i in range(n_) if i % 3 != 2 or i == n_ - 1]
            newi, j = [], 0
            for i in range(n_):
                while j + 1 < len(kept) and kept[j + 1] <= i:
                    j += 1
                newi.append(j)
            fs_k = [fs[i] for i in kept]
            emotes[c] = fs_k
            emo_rects[c] = [rects_c[i] for i in kept]
            e['keys'] = [newi[i] for i in e['keys']]
            e['frames'] = len(kept)
            off = 1 if frames else 0
            groups[off + idx_c] = (fs_k, groups[off + idx_c][1])
        aoth = aev + aeb + sum(sum(fr.width * fr.height for fr in fs) * k * k for fs, k in groups)
    f = max(0.3, min(1.0, (room / max(aoth + ahi, 1.0)) ** 0.5))
    # 进化过场的高清人物层全屏显示，最需要清楚：画质系数比其它的高 HI_PRIORITY 倍（到 1 为止），严格受 room 上限约束不挤爆 BC7
    fe = min(1.0, f * HI_PRIORITY) if hi else f
    if hi:
        eb_budget = aeb if evo_bg else 0.0
        fe = min(fe, (max(room - eb_budget - aev * 0.36, 1.0) / max(ahi, 1.0)) ** 0.5)
        fe = max(0.3, min(1.0, fe))
        f = max(0.3, min(1.0, (max(room - ahi * fe * fe, 1.0) / max(aoth, 1.0)) ** 0.5))
    # 战斗待机常驻画面优先保清：在总预算不变的前提下给 idle 1.15 倍加权（最多 1.0），从表情均摊少量面积
    f_idle = f
    if frames and emotes and f < 0.99:
        a_idle = sum(fr.width * fr.height for fr in frames) * (groups[0][1] ** 2)
        a_emo = max(1.0, aoth - aev - aeb - a_idle)
        f_idle = min(1.0, f * 1.20)
        rem_emo = max(0.09 * a_emo, (aoth - aev - aeb) * f * f - a_idle * f_idle * f_idle)
        f = max(0.3, min(1.0, (rem_emo / a_emo) ** 0.5))
    align_m = _atlas_align(img, atlas_text)
    forced_w = None
    while True:
        tiles = [(nm, _scaled(fr, groups[0][1] * f_idle, align=align_m)) for nm, fr in zip(names, frames)]
        if sp:
            tiles.append(('uma_all', _scaled(sp[1], k_sp)))   # 骨骼动画的贴图（网格的贴图坐标相对区域，缩放不影响）
        for (c, fs), (_fs, k) in zip(emotes.items(), groups[1:]):
            tiles += [(f'emo_{c}_{i:03d}', _scaled(fr, k * f, align=align_m)) for i, fr in enumerate(fs)]
        if evo_bg:
            tiles += [(f'evolve_{i:03d}', fr) for i, fr in enumerate(evo_bg)]
        tiles += [(f'{EVOHI_SLOT}_{i:03d}', _scaled(fr, k_hi * fe, sharpen=True, align=align_m)) for i, fr in enumerate(hi)]
        keep = max(0.4, min(0.6, f)) if hi else max(0.5, min(1.0, f))
        area = a0 + (aev / (0.36 if hi else 1.0)) * keep * keep + sum(t.width * t.height for _n, t in tiles)
        width = forced_w or (16384 if area * 1.1 > 8192 * 15000 else 8192 if area * 1.1 > 4096 * 15000 else None)
        # 太高、还能再缩的先不真的画出来（只排位置）
        packed = _repack_static(img, atlas_text, tiles, drop_evolve or bool(evo_bg), keep, width,
                                accept=lambda _w, h_: h_ <= 16384 or (f <= 0.3 and fe <= 0.3))
        if packed is None:
            return None
        canvas, text = packed
        if canvas.height <= 16384 or (f <= 0.3 and fe <= 0.3):
            break
        if canvas.width < 16384:
            forced_w = 16384
            continue
        forced_w = None
        f, f_idle, fe, k_sp = max(0.3, f * 0.85), max(0.3, f_idle * 0.85), max(0.3, fe * 0.85), max(0.5, k_sp * 0.9)    # 贴图边长超过 16384（显卡上限）再缩
    print(f'[一代主战者] {kind} 渲染帧画质 {f:.2f}(待机{f_idle:.2f})，进化人物层 {fe:.2f}，骨骼动画贴图 {k_sp:.2f}（目标包 {(budget or 0) >> 10} KB，'
          f'贴图 {canvas.width}×{canvas.height}）', flush=True)
    if evo_bg:
        sv1['_wide_cutin'] = True
    if drop_evolve:
        atts.pop('evolve', None)
        sv1['slots'] = [s for s in sv1.get('slots', []) if s.get('name') != 'evolve']
        for a in sv1['animations'].values():
            (a.get('slots') or {}).pop('evolve', None)

    def place(rect):
        # 帧画面中心换到骨骼坐标（官方立绘裁切框左上角 = 骨骼 (-w/2, h)，y 向上）
        rx0, ry0, rx1, ry1 = rect
        return {'x': round((rx0 + rx1) / 2 - bx0 - w / 2, 2), 'y': round(h - ((ry0 + ry1) / 2 - by0), 2),
                'width': rx1 - rx0, 'height': ry1 - ry0}
    slots = sv1.setdefault('slots', [])
    bi = next((i for i, s in enumerate(slots) if s.get('name') == 'body'), len(slots) - 1)
    if sp:
        _merge_spine(sv1, sp[0], bx0, by0, w, h)
        slots = sv1['slots']
    slots.insert(bi + 1, {'name': IDLE_SLOT, 'bone': 'root'})
    mine = {nm: place(r_) for nm, r_ in zip(names, idle_rects)}
    for c in emotes:
        mine.update({f'emo_{c}_{i:03d}': place(r_) for i, r_ in enumerate(emo_rects[c])})
    default.setdefault('attachments', {})[IDLE_SLOT] = mine
    ev0 = (atts.get('evolve') or {}).get('evolve_000')
    if evo_bg and ev0:
        ev_atts = atts.setdefault('evolve', {})
        base_ev = {'x': ev0['x'], 'y': ev0['y'], 'width': ev0.get('width', 1024), 'height': ev0.get('height', ev0.get('width', 1024))}
        for nm_old in [k_ for k_ in list(ev_atts) if k_.startswith('evolve_') and int(k_[7:]) >= len(evo_bg)]:
            ev_atts.pop(nm_old, None)
        for i_eb in range(len(evo_bg)):
            ev_atts.setdefault(f'evolve_{i_eb:03d}', dict(base_ev))
    if hi and ev0:
        # 进化过场的高清人物层：和进化整帧一一对应（支持逐帧紧致 rects）
        rects_hi = (meta.get('evo_hi') or {}).get('rects')
        rh0 = meta['evo_hi']['rect']
        ex, ey, ew = ev0['x'], ev0['y'], ev0.get('width', 1024)
        kk = ew / 1024.0
        def _hi_att(idx):
            rh = rects_hi[idx] if rects_hi and idx < len(rects_hi) else rh0
            return {'x': round(ex + ((rh[0] + rh[2]) / 2 - 512) * kk, 2),
                    'y': round(ey - ((rh[1] + rh[3]) / 2 - 512) * kk, 2),
                    'width': round((rh[2] - rh[0]) * kk, 2),
                    'height': round((rh[3] - rh[1]) * kk, 2)}
        default['attachments'][EVOHI_SLOT] = {f'{EVOHI_SLOT}_{i:03d}': _hi_att(i) for i in range(len(hi))}
        ei = next((i for i, s_ in enumerate(slots) if s_.get('name') == 'evolve'), len(slots) - 1)
        slots.insert(ei + 1, {'name': EVOHI_SLOT, 'bone': 'root'})
    anims = sv1['animations']
    for a in anims.values():
        a.setdefault('slots', {})[IDLE_SLOT] = {'attachment': [{'time': 0, 'name': None}]}
        ev = (a['slots'].get('evolve') or {}).get('attachment')
        if evo_bg and ev0 and ev and any(k_.get('name') for k_ in ev):
            eb_fps = float((meta.get('evo_bg') or {}).get('fps', 15))
            n_eb = len(evo_bg)
            ev_new = [{'time': round(i_eb / eb_fps, 4), 'name': f'evolve_{i_eb:03d}'} for i_eb in range(n_eb)]
            ev_new.append({'time': round(n_eb / eb_fps, 4), 'name': None})
            a['slots']['evolve'] = {'attachment': ev_new}
            if hi:
                eh_fps = float((meta.get('evo_hi') or {}).get('fps', eb_fps))
                eh_keys = hi_map if hi_map is not None else list(range(len(hi)))
                ks_ev, last_ev = [], object()
                for t_i, hi_i in enumerate(eh_keys):
                    nm_new = f'{EVOHI_SLOT}_{hi_i:03d}' if hi_i < len(hi) else None
                    if nm_new != last_ev:
                        ks_ev.append({'time': round(t_i / eh_fps, 4), 'name': nm_new})
                        last_ev = nm_new
                ks_ev.append({'time': round(len(eh_keys) / eh_fps, 4), 'name': None})
                a['slots'][EVOHI_SLOT] = {'attachment': ks_ev}
        elif hi and ev0:
            if ev and any(k_.get('name') for k_ in ev) and (meta.get('evo_hi') or {}).get('fps') and hi_map is not None:
                # 新数据：高清人物层自带按时间排的帧号表（30 帧/秒），和原版整帧（15 帧/秒）各按自己的时间播
                eh_fps = float(meta['evo_hi']['fps'])
                ks_ev, last_ev = [], object()
                for t_i, hi_i in enumerate(hi_map):
                    nm_new = f'{EVOHI_SLOT}_{hi_i:03d}' if 0 <= hi_i < len(hi) else None
                    if nm_new != last_ev:
                        ks_ev.append({'time': round(t_i / eh_fps, 4), 'name': nm_new})
                        last_ev = nm_new
                ks_ev.append({'time': round(len(hi_map) / eh_fps, 4), 'name': None})
                a['slots'][EVOHI_SLOT] = {'attachment': ks_ev}
            elif ev:
                ks_ev, last_ev = [], object()
                for k_ in ev:
                    nm_k = k_.get('name')
                    if nm_k and hi_map is not None:
                        try:
                            nm_new = f'{EVOHI_SLOT}_{hi_map[int(nm_k.rsplit("_", 1)[-1])]:03d}'
                        except (ValueError, IndexError):
                            nm_new = EVOHI_SLOT + nm_k[len('evolve'):]
                    else:
                        nm_new = (EVOHI_SLOT + nm_k[len('evolve'):]) if nm_k else None
                    if nm_new != last_ev:
                        ks_ev.append({'time': k_['time'], 'name': nm_new})
                        last_ev = nm_new
                a['slots'][EVOHI_SLOT] = {'attachment': ks_ev}
            else:
                a['slots'][EVOHI_SLOT] = {'attachment': [{'time': 0, 'name': None}]}
    fps = float(meta['fps'])
    n = len(frames)
    if n:
        keys = [{'time': round(i / fps, 4), 'name': names[i]} for i in range(n)]
        keys.append({'time': round(n / fps, 4), 'name': names[0]})     # 动作长度正好一圈，循环接得上
        anims['idle'] = {'slots': {'body': {'attachment': [{'time': 0, 'name': None}]}, IDLE_SLOT: {'attachment': keys}}}
    for c in emotes:
        e = meta['emotes'][c]
        efps = float(e['fps'])
        ks, last = [], None
        for t, i in enumerate(e['keys']):
            if i != last:                       # 停住不动的那几帧只记一次
                ks.append({'time': round(t / efps, 4), 'name': f'emo_{c}_{i:03d}'})
                last = i
        end = round((len(e['keys']) - 1) / efps, 4)
        if ks[-1]['time'] < end:
            ks.append({'time': end, 'name': ks[-1]['name']})       # 动作长度 = 一代原动作长度
        anims[c] = {'slots': {'body': {'attachment': [{'time': 0, 'name': None}]}, IDLE_SLOT: {'attachment': ks}}}
    return canvas, text


UMA_RESHOW = 0.25       # 进化等「赛马娘缩成 0」的动作，结尾这么多秒里把赛马娘淡入回来


def _anim_end(a):
    """4.2 JSON 动作的时长（所有关键帧里最大的 time）。"""
    t = 0.0

    def walk(x):
        nonlocal t
        if isinstance(x, dict):
            if isinstance(x.get('time'), (int, float)):
                t = max(t, float(x['time']))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(a)
    return t


def _draw_decode(setup, offsets):
    """Spine drawOrder 偏移 → 这一帧的完整插槽顺序（照 Spine 运行库）。"""
    n = len(setup)
    pos = {s: i for i, s in enumerate(setup)}
    order = [-1] * n
    unchanged = []
    orig = 0
    for e in sorted(offsets, key=lambda e: pos[e['slot']]):
        si = pos[e['slot']]
        while orig != si:
            unchanged.append(orig)
            orig += 1
        order[orig + e['offset']] = orig
        orig += 1
    while orig < n:
        unchanged.append(orig)
        orig += 1
    ui = len(unchanged)
    for i in range(n - 1, -1, -1):
        if order[i] == -1:
            ui -= 1
            order[i] = unchanged[ui]
    return [setup[i] for i in order]


def _draw_encode(setup, order):
    """完整插槽顺序 → Spine drawOrder 偏移（先试只写变了位置的，解不回来就全写）。"""
    pos = {s: i for i, s in enumerate(setup)}
    offs = [{'slot': s, 'offset': i - pos[s]} for i, s in enumerate(order)]
    offs.sort(key=lambda e: pos[e['slot']])
    short = [e for e in offs if e['offset']]
    if _draw_decode(setup, short) == order:
        return short
    return offs


def uma_front(skel):
    """赛马娘手臂提到最前：数据包按 3D 深度逐帧算好「哪几个手臂/手插槽此时在身前」（动作里的 umaFront），
    这里按最终的插槽列表把它们移到赛马娘所有插槽的最前面，其余插槽保持冻结的顺序（不会像逐帧 drawOrder 那样让耳朵闪）。
    （2026-12-04 用户：黄金船称赞/吃惊时手被身体、蝴蝶结挡住，碎成一片片。）
    有这个标记时，其它没有 drawOrder 的动作补一个「回到默认顺序」的起始帧，免得做完表情手一直停在前面。返回改了几个动作。"""
    anims = skel.get('animations') or {}
    for s in skel.get('slots') or []:
        s.pop('umaDyn', None)                     # 数据包内部用的标记，不写进游戏的骨骼
    if not any('umaFront' in a for a in anims.values()):
        return 0
    slots = skel.get('slots') or []
    setup = [s['name'] for s in slots]
    uma = [s['name'] for s in slots if s.get('bone') == 'uma']
    n = 0
    for a in anims.values():
        keys = a.pop('umaFront', None)
        if keys is None:
            a.setdefault('drawOrder', [{'time': 0}])
            continue
        do = []
        for k in keys:
            fs = set(k.get('slots') or [])
            front = [x for x in setup if x in fs]
            t = k.get('time', 0)
            if not front or not uma:
                do.append({'time': t})
                continue
            rest = [x for x in setup if x not in fs]
            last = next((x for x in reversed(uma) if x not in fs), None)
            p = rest.index(last) + 1 if last else len(rest)
            offs = _draw_encode(setup, rest[:p] + front + rest[p:])
            do.append({'time': t, 'offsets': offs} if offs else {'time': t})
        a['drawOrder'] = do
        n += 1
    return n


def uma_reshow(skel):
    """赛马娘骨骼动画版：进化（10_extra_*）这类动作把赛马娘缩成 0、换成全屏进化画面，
    原来动作结束时露出来的是官方静态立绘（body），而且游戏没马上切回待机时就一直是静态图/空的
    （2026-12-04 用户：「进化之后模型消失」「用表情时模型消失」）。改成：结尾 UMA_RESHOW 秒把赛马娘淡入回来，
    静态立绘保持隐藏。返回改了几个动作。"""
    if not any(b.get('name') == 'uma' for b in skel.get('bones', [])):
        return 0
    att0 = {s_['name']: s_.get('attachment') for s_ in skel.get('slots', []) if s_.get('bone') == 'uma'}
    n = 0
    for name, a in (skel.get('animations') or {}).items():
        if not name.startswith('10_'):
            continue                              # 只管进化（10_extra_*）：其它动作该显示什么由 _merge_spine 决定
        sc = ((a.get('bones') or {}).get('uma') or {}).get('scale')
        if not sc or sc[0].get('x', 1) != 0:
            continue
        end = _anim_end(a)
        if end <= UMA_RESHOW:
            continue
        t0 = round(end - UMA_RESHOW, 4)
        # 阶梯曲线：t0 之前一直是 0，t0 直接回到原尺寸（这时全屏进化画面正在淡出，盖着它，不会像「蹦出来」）
        a['bones']['uma']['scale'] = [{'x': 0, 'y': 0, 'curve': 'stepped'}, {'time': t0, 'x': 1, 'y': 1}]
        sl = a.setdefault('slots', {})
        for sn, att in att0.items():
            if att:
                tl = sl.setdefault(sn, {}).setdefault('attachment', [])
                tl[:] = [k for k in tl if k.get('time', 0) < t0] + [{'time': t0, 'name': att}]
        body = sl.get('body', {}).get('attachment')
        if body:
            sl['body']['attachment'] = [{'time': 0, 'name': None}]
        n += 1
    return n


UMA_RESULT_SCALE = 1.58
UMA_RESULT_BOTTOM = -305.0


def uma_result_scale(skel, scale=UMA_RESULT_SCALE, y_bot=UMA_RESULT_BOTTOM):
    """仅赛马娘结算动画（11_result_* / 12_result_*）：战斗框下半身在腰部淡出，结算大图里会显得矮半截；
    按实际用到的 idle3d 帧世界坐标统一放大并把淡出底边对齐到结算屏幕下沿（y_bot），不影响待机和其它主战者。"""
    bones = skel.get('bones') or []
    if not bones:
        return 0
    root = bones[0]
    rn = root.get('name')
    if not rn:
        return 0
    skins = skel.get('skins') or []
    default = next((s for s in skins if s.get('name') == 'default'), None) if isinstance(skins, list) else None
    idle_atts = ((default or {}).get('attachments') or {}).get(IDLE_SLOT)
    if not idle_atts:
        return 0
    res_anims = [(an, a) for an, a in (skel.get('animations') or {}).items()
                 if an.startswith(('11_result_', '12_result_'))]
    if not res_anims:
        return 0
    used = []
    for _an, a in res_anims:
        for k in ((a.get('slots') or {}).get(IDLE_SLOT) or {}).get('attachment') or []:
            nm = k.get('name')
            if nm and nm in idle_atts:
                used.append(idle_atts[nm])
    if not used:
        used = [next(iter(idle_atts.values()))]
    ax_c = (min(u['x'] - u['width'] / 2 for u in used) + max(u['x'] + u['width'] / 2 for u in used)) / 2
    ay_bot = min(u['y'] - u['height'] / 2 for u in used)
    tx = round((1.0 - scale) * ax_c, 3)
    ty = round(y_bot - float(root.get('y', 0)) - scale * ay_bot, 3)
    s_val = round(scale, 4)
    n = 0
    for _an, a in res_anims:
        bt = a.setdefault('bones', {}).setdefault(rn, {})
        if 'translate' in bt:
            for k in bt['translate']:
                k['x'] = round(k.get('x', 0) + tx, 3)
                k['y'] = round(k.get('y', 0) + ty, 3)
        else:
            bt['translate'] = [{'time': 0, 'x': tx, 'y': ty}]
        if 'scale' in bt:
            for k in bt['scale']:
                k['x'] = round(k.get('x', 1) * s_val, 4)
                k['y'] = round(k.get('y', 1) * s_val, 4)
        else:
            bt['scale'] = [{'time': 0, 'x': s_val, 'y': s_val}]
        n += 1
    return n


def _merge_spine(sv1, sk, bx0, by0, w, h):
    """骨骼动画版（Spine 3.8 dict：骨骼 b0…、插槽/附件 p…、网格 path=all、坐标 x = 立绘像素 x − 512、y = 1024 − 像素 y）
    并进赛马娘静态骨骼 sv1（原地修改）：骨骼挂在新的 uma 骨骼下（换算到 sv1 的坐标：官方立绘裁切框左上角 = (−w/2, h)），
    插槽插在 body 后面（前后顺序时间轴的偏移量是相对位置，整块插进去仍然对），网格里的骨骼序号按合并后的顺序改。
    骨骼动画里有的动作（待机、表情）换成它的、隐藏官方立绘；其余动作（进化等）把 uma 缩成 0 藏起来。"""
    bones = sv1['bones']
    base = len(bones)
    bones.append({'name': 'uma', 'parent': bones[0]['name'], 'x': round(512 - bx0 - w / 2, 3), 'y': round(h - 1024 + by0, 3)})
    nb = len(sk['bones']) - 1
    for j in range(nb):
        sb = sk['bones'][j + 1]
        b = {'name': f'u{sb["name"]}', 'parent': 'uma'}
        if sb.get('x'):
            b['x'] = sb['x']
        if sb.get('y'):
            b['y'] = sb['y']
        bones.append(b)
    ren = lambda n_: 'u' + n_  # noqa: E731
    slots = sv1['slots']
    bi = next((i for i, s_ in enumerate(slots) if s_.get('name') == 'body'), len(slots) - 1)
    mine = []
    for s_ in sk['slots']:
        d_ = dict(s_, name=ren(s_['name']), bone='uma')
        if d_.get('attachment'):                  # 动态插槽初始可能没有附件（null），保持为空
            d_['attachment'] = ren(d_['attachment'])
        else:
            d_.pop('attachment', None)
        mine.append(d_)
    sv1['slots'] = slots[:bi + 1] + mine + slots[bi + 1:]
    default = next(s_ for s_ in sv1['skins'] if s_.get('name') == 'default')
    src = next(s_ for s_ in sk['skins'] if s_.get('name') == 'default')
    have = {s_['name'] for s_ in sk['slots']}
    for sn, atts in src['attachments'].items():
        if sn not in have or not atts:            # 插槽已不存在：皮肤里留着会让整个骨骼加载失败
            continue
        out = {}
        for an, att in atts.items():
            att = dict(att, path='uma_all')
            v = list(att['vertices'])
            i = 0
            while i < len(v):                     # 带权重的顶点：[骨骼数, (骨骼序号, x, y, 权重)…]
                c = int(v[i])
                for m in range(c):
                    v[i + 1 + 4 * m] = int(v[i + 1 + 4 * m]) - 1 + base + 1
                i += 1 + 4 * c
            att['vertices'] = v
            out[ren(an)] = att
        default['attachments'][ren(sn)] = out
    anims = sv1['animations']
    for an, a in sk['animations'].items():
        na = {'bones': {ren(bn): tl for bn, tl in a.get('bones', {}).items()},
              'slots': {'body': {'attachment': [{'time': 0, 'name': None}]}}}
        na['bones']['uma'] = {'scale': [{'time': 0, 'x': 1, 'y': 1}]}
        for sn, tls in (a.get('slots') or {}).items():  # 动态剔除插槽的附件切换（插槽名、附件名都要换成合并后的）
            if sn not in have:
                continue
            na['slots'][ren(sn)] = {kind: ([dict(k, name=ren(k['name']) if k.get('name') else None) for k in keys]
                                           if kind == 'attachment' else keys) for kind, keys in tls.items()}
        if a.get('umaFront'):                     # 数据包里按 3D 深度算好的「手臂在身前」时间段（插槽名换成合并后的）
            na['umaFront'] = [{'time': k.get('time', 0), 'slots': [ren(x) for x in k.get('slots', [])]}
                              for k in a['umaFront']]
        # 不拷贝逐帧 drawOrder：导出器按每帧深度估的前后顺序噪声很大（待机 95 帧里有几千次插槽互换），
        # 头发丝/耳朵会一帧在前一帧在后地跳（2026-12-02 用户：「头顶的耳朵一会在前面一会在后面」）。
        # 冻结成固定的插槽顺序，所有动作都用同一套前后关系。
        anims[an] = na
    # 导出数据里缺的表情（黄金船只导出了 7 个动作）用她自己的待机动画顶上，全程都是骨骼动画，
    # 不退回官方静态立绘（2026-12-04：曼城茶座 11 个动作齐全所以从来没这个问题）
    emote_like = {'greet', 'damage', 'positive', 'positive_2', 'negative', 'negative_2', 'negative_2_a', 'shock',
                  'think', 'extra_2'}
    base_an = 'idle' if 'idle' in sk['animations'] else next(iter(sk['animations']), None)
    if base_an:
        for an in emote_like:
            if an in anims and an not in sk['animations']:
                na = _jcopy(anims[base_an])
                for k in ('events',):
                    if k in anims[an]:
                        na[k] = anims[an][k]
                anims[an] = na
    u_slots = [ren(s_['name']) for s_ in sk['slots'] if s_.get('attachment')]
    for an, a in anims.items():
        if an not in sk['animations'] and an not in emote_like:
            a.setdefault('bones', {})['uma'] = {'scale': [{'time': 0, 'x': 0, 'y': 0}]}
            sl_a = a.setdefault('slots', {})
            for usn in u_slots:
                sl_a.setdefault(usn, {'attachment': [{'time': 0, 'name': None}]})


VIEW_FADE = 48          # 待机帧按战斗可见范围裁掉下半身时，底边淡出的高度（1024 坐标）


def _crop_view(frames, rect, view):
    """帧画面（覆盖 1024 坐标 rect）只留 y < view 的部分，底边 VIEW_FADE 淡出。返回 (新帧, 新 rect)。"""
    import numpy as np
    from PIL import Image
    k = frames[0].height / (rect[3] - rect[1])
    h = max(1, round((view - rect[1]) * k))
    n = max(1, round(VIEW_FADE * k))
    fade = np.ones(h, np.float32)
    fade[-n:] = np.linspace(1, 0, n + 1)[1:]

    def one(f):
        a = np.asarray(_real(f).crop((0, 0, f.width, h))).copy()
        a[..., 3] = (a[..., 3] * fade[:, None]).astype(np.uint8)
        return Image.fromarray(a, 'RGBA')
    out = [_Lazy((f.width, h), functools.partial(one, f)) if isinstance(f, _Lazy) else one(f) for f in frames]
    return out, [rect[0], rect[1], rect[2], rect[1] + h / k]


# 战斗模型包要塞回二代原包大小，贴图越大整体缩得越多（立绘跟着糊）。进化过场帧（47 帧全屏带背景）占了贴图大半，
# 播放时本来就放大到 CUTIN_SCALE 倍、四边羽化；目标包放不下时跟着待机、表情帧一起按比例缩（static_idle）。
EVOLVE_KEEP = 1.0


DEFAULT_BUDGET = 6 << 20   # 不知道目标包多大时按 6MB 算
PX_PER_BYTE = {'class': 2.22, 'vs': 4.5}   # 1 级 mip 下原生 BC7+LZMA 压缩后每字节约能放的像素（预留 JSON 与彩图空间，保证稳进 fmt=25）


def _atlas_align(img, atlas_text):
    """贴图相对图集声明尺寸更精细时的对齐粒度 m（如 2× 贴图需偶数像素，避免 round(w * ax) 裁掉/拉伸 1px）。"""
    m = re.search(r'size:\s*(\d+)\s*,\s*(\d+)', atlas_text.replace('\r\n', '\n'))
    if not m or img.width <= 0 or img.height <= 0:
        return 1
    ax, ay = float(m.group(1)) / img.width, float(m.group(2)) / img.height
    if ax <= 0 or ay <= 0:
        return 1
    return max(1, round(1 / min(ax, ay)))


def _scaled(im, k, sharpen=False, align=1):
    from PIL import Image, ImageFilter
    w, h = im.size
    tw, th = w, h
    if k < 0.98 or (align > 1 and (w % align or h % align)):
        sc = min(1.0, k)
        tw = max(4, align, round(w * sc / align) * align)
        th = max(4, align, round(h * sc / align) * align)
    if isinstance(im, _Lazy):
        return _Lazy((tw, th), lambda: _scaled(im.get(), k, sharpen, align))
    if (tw, th) != (w, h):
        im = im.resize((tw, th), Image.LANCZOS)
    if sharpen:
        r_, g_, b_, a_ = im.split()
        shp = Image.merge('RGB', (r_, g_, b_)).filter(ImageFilter.UnsharpMask(radius=0.8, percent=45, threshold=4))
        im = Image.merge('RGBA', (*shp.split(), a_))
    return im


def _atlas_regions(img, atlas_text):
    """图集里各区域的像素大小 [(名字, 宽, 高)]（按页尺寸换算到贴图像素）。"""
    W1, H1 = img.size
    text = atlas_text.replace('\r\n', '\n')
    m = re.search(r'size:\s*(\d+)\s*,\s*(\d+)', text)
    if not m:
        return None
    kx, ky = W1 / float(m.group(1)), H1 / float(m.group(2))
    return [(n, int(w) * kx, int(h) * ky) for n, w, h in
            re.findall(r'\n(\S+)\n\s*rotate: \w+\n\s*xy: \d+, \d+\n\s*size: (\d+), (\d+)', '\n' + text)]


VS_TRIM = True          # 入场立绘只保留用得到的图块（trim_vs_atlas）；对照测试时可关掉


def _prune_unused_attachments(skel):
    """删掉骨骼里永远不会显示的带贴图附件（不是任何插槽的初始附件，也不在任何动作的附件切换里），
    连带删掉它们的变形时间轴。返回还要用的图集区域名集合；有序列帧附件（sequence）等不好判断的情况返回 None（不精简）。"""
    skins = skel.get('skins')
    if isinstance(skins, dict):
        skins = [{'name': k, 'attachments': v} for k, v in skins.items()]
        skel['skins'] = skins
    if not skins:
        return None
    used = {(s['name'], s['attachment']) for s in skel.get('slots') or [] if s.get('attachment')}
    for a in (skel.get('animations') or {}).values():
        for sn, tl in (a.get('slots') or {}).items():
            for k in tl.get('attachment') or []:
                if k.get('name'):
                    used.add((sn, k['name']))
    textured = ('region', 'mesh', 'linkedmesh')
    # 用到的链接网格，它的父网格也得留着
    for s in skins:
        for sn, m in (s.get('attachments') or {}).items():
            for an, att in m.items():
                if att.get('sequence'):
                    return None
                if (sn, an) in used and att.get('type') == 'linkedmesh' and att.get('parent'):
                    used.add((sn, att['parent']))
    removed, paths = set(), set()
    for s in skins:
        atts = s.get('attachments') or {}
        for sn in list(atts):
            m = atts[sn]
            for an in list(m):
                att = m[an]
                if att.get('type', 'region') not in textured:
                    continue
                if (sn, an) in used:
                    paths.add(attachment_region(att, an))
                else:
                    del m[an]
                    removed.add((s.get('name'), sn, an))
            if not m:
                del atts[sn]
    if not removed:
        return paths
    _drop_anim_refs(skel, removed)
    return paths


def _drop_anim_refs(skel, removed):
    """删掉动作里针对已删附件 {(皮肤, 插槽, 附件)} 的形变/附件时间轴（Spine 4.2 读到找不到附件的形变会报错）。"""
    for a in (skel.get('animations') or {}).values():
        for key in ('attachments', 'deform'):
            tl = a.get(key)
            if not tl:
                continue
            for skn in list(tl):
                for sn in list(tl[skn]):
                    for an in list(tl[skn][sn]):
                        if (skn, sn, an) in removed:
                            del tl[skn][sn][an]
                    if not tl[skn][sn]:
                        del tl[skn][sn]
                if not tl[skn]:
                    del tl[skn]
            if not tl:
                del a[key]


def atlas_region_names(atlas_text):
    """图集文本里的全部区域名（Spine 4.2 读法：区域名行去掉两端空格）。"""
    out, in_page = set(), False
    for ln in atlas_text.replace('\r\n', '\n').split('\n'):
        st = ln.strip()
        if not st:
            in_page = False
            continue
        if not in_page:
            in_page = True          # 页名行
            continue
        if ':' in st:
            continue
        out.add(st)
    return out


def drop_missing_regions(skel, atlas_text):
    """保险（2026-12-08）：骨骼里引用了图集里没有的区域的附件直接删掉（连带动作里的形变和切换），返回删掉的
    [(皮肤, 插槽, 附件, 区域)]。Spine 4.2 读骨骼时只要有一个附件找不到区域，整个骨骼都加载失败：开局立绘失败时
    游戏弹「未能正常跳转至已开始的对战」（2026-12-08 用户日志：洛拉米亚 vs_1203、44 位一代的表情脸）。"""
    have = atlas_region_names(atlas_text)
    if not have:
        return []
    skins = skel.get('skins') or []
    if isinstance(skins, dict):
        skins = [{'name': k, 'attachments': v} for k, v in skins.items()]
        skel['skins'] = skins
    gone, removed = [], set()
    for _ in range(2):              # 第二遍删掉父网格已删的链接网格
        for sk in skins:
            atts = sk.get('attachments') or {}
            for sn in list(atts):
                for an in list(atts[sn]):
                    att = atts[sn][an]
                    t = att.get('type', 'region')
                    if t not in ('region', 'mesh', 'linkedmesh'):
                        continue
                    miss = att.get('sequence') is None and attachment_region(att, an) not in have
                    orphan = t == 'linkedmesh' and (sk.get('name'), sn, att.get('parent')) in removed
                    if miss or orphan:
                        del atts[sn][an]
                        removed.add((sk.get('name'), sn, an))
                        gone.append((sk.get('name'), sn, an, attachment_region(att, an)))
                if not atts[sn]:
                    del atts[sn]
    if removed:
        _drop_anim_refs(skel, removed)
    return gone


def _skyline_pack(sizes, PW, m=1, gap=0):
    """把 [(名字, 宽, 高)]（像素）排进宽 PW 的贴图：Skyline 紧凑排图，优先放 y 最低、横向放得下的区段。
    位置按 m 像素对齐，图块之间留 gap 像素。返回 ({名字: (x, y)}, 总高)。"""
    sky = [[0, PW, m]]
    pos = {}
    for nm, w, h in sorted(sizes, key=lambda x: (-x[2], -x[1])):
        pad = max(m, gap)
        need_m = 0 if w + pad > PW else pad
        w2 = min(PW, w + (-w % m) + need_m)
        h2 = h + (-h % m) + pad
        best = None
        for i0 in range(len(sky)):
            px = pad if (i0 == 0 and sky[0][0] == 0 and w + 2 * pad <= PW) else sky[i0][0]
            px += -px % m
            if px + w2 > PW:
                continue
            py, i1 = sky[i0][2], i0
            while i1 < len(sky) and sky[i1][1] < px + w2:
                py = max(py, sky[i1][2])
                i1 += 1
            if i1 >= len(sky):
                continue
            py = max(py, sky[i1][2])
            cand = (py, px, i0, i1)
            if best is None or cand < best:
                best = cand
        if best is None:
            py = max(s[2] for s in sky)
            px = 0 if w2 >= PW else pad
            pos[nm] = (px, py)
            sky = [[0, PW, py + h2]]
            continue
        py, px, i0, i1 = best
        pos[nm] = (px, py)
        new_sky = [list(s) for s in sky[:i0]]
        if px > sky[i0][0]:
            new_sky.append([sky[i0][0], px, sky[i0][2]])
        new_sky.append([px, px + w2, py + h2])
        if sky[i1][1] > px + w2:
            new_sky.append([px + w2, sky[i1][1], sky[i1][2]])
        new_sky.extend(list(s) for s in sky[i1 + 1:])
        merged = []
        for s0 in new_sky:
            if merged and merged[-1][2] == s0[2] and merged[-1][1] == s0[0]:
                merged[-1][1] = s0[1]
            else:
                merged.append(s0)
        sky = merged
    return pos, max(s[2] for s in sky)


def trim_vs_atlas(skel, img, atlas_text):
    """入场立绘：删掉永远不显示的附件（_prune_unused_attachments），图集只留还要用的区域、重新排紧。
    区域的旋转、裁边、原始尺寸等属性原样保留，只改位置（贴图像素和图集坐标比例不是 1:1 时按比例换算，保留亚像素偏移）。
    返回 (新贴图, 新图集文本)；不需要或做不了返回 None（此时骨骼可能已删掉无用附件，但旧图集仍然完整可用）。"""
    import math
    from PIL import Image
    text = atlas_text.replace('\r\n', '\n')
    if sum(1 for ln in text.split('\n') if ln.strip().lower().endswith('.png')) != 1:
        return None
    keep = _prune_unused_attachments(skel)
    if keep is None:
        return None
    head, regions, cur = [], [], None
    for ln in text.rstrip('\n').split('\n'):
        st = ln.strip()
        if cur is None and (not st or ':' in st or st.lower().endswith('.png')):
            head.append(ln)
            continue
        if not st:
            continue
        if ':' not in st:
            cur = {'name': st, 'lines': []}
            regions.append(cur)
            continue
        k, v = (x.strip() for x in st.split(':', 1))
        cur[k] = v.replace(' ', '')
        cur['lines'].append((k, ln))
    si = next((i for i, ln in enumerate(head) if ln.replace(' ', '').lower().startswith('size:')), None)
    if si is None or not regions:
        return None
    img = _rgba(img)
    W1, H1 = img.size
    Wa, Ha = (float(v) for v in head[si].split(':', 1)[1].split(','))
    ax, ay = Wa / W1, Ha / H1
    kept = [r for r in regions if r['name'] in keep]
    if len(kept) == len(regions) or not kept:
        return None
    tiles = []
    for r in kept:
        if 'xy' not in r or 'size' not in r:
            return None
        x, y = (float(v) for v in r['xy'].split(','))
        w, h = (float(v) for v in r['size'].split(','))
        if r.get('rotate', 'false') not in ('false', '0'):
            w, h = h, w                                   # 旋转的区域在贴图里占 高×宽
        px0, py0 = math.floor(x / ax), math.floor(y / ay)
        px1, py1 = min(W1, math.ceil((x + w) / ax)), min(H1, math.ceil((y + h) / ay))
        if px1 <= px0 or py1 <= py0:
            return None
        tiles.append((r, img.crop((px0, py0, px1, py1)), (x - px0 * ax, y - py0 * ay)))
    area = sum(t.width * t.height for _r, t, _o in tiles)
    m = max(1, round(1 / min(ax, ay)))
    PW = min(W1, max(max(t.width for _r, t, _o in tiles) + 4, int(math.sqrt(area * 1.25))))
    PW += -PW % 4
    pos, newH = _skyline_pack([(i, t.width, t.height) for i, (_r, t, _o) in enumerate(tiles)], PW, m, gap=2)
    newH += -newH % 4
    if newH > 8192 or PW * newH >= W1 * H1 * 0.97:
        return None
    canvas = Image.new('RGBA', (PW, newH), (0, 0, 0, 0))
    out = head[:]
    out[si] = f'size: {round(PW * ax)},{round(newH * ay)}'
    for i, (r, t, (ox, oy)) in enumerate(tiles):
        px, py = pos[i]
        canvas.paste(t, (px, py))
        nx, ny = px * ax + ox, py * ay + oy
        out.append(r['name'])
        for k, ln in r['lines']:
            if k == 'xy':
                ln = f'  xy: {round(nx)}, {round(ny)}'
            out.append(ln)
    return canvas, '\n'.join(out) + '\n'


def _repack_static(img, atlas_text, extra, drop_evolve=False, evolve_keep=None, width=None, accept=None):
    """赛马娘静态骨骼的贴图整张重排：原有区域抠出来（evolve_### 缩到 evolve_keep 倍，drop_evolve 时不要）+ extra
    [(区域名, PIL)]，按高度从高到低分层排进新贴图（宽 width，默认和原来一样）。返回 (新贴图, 新图集文本) 或 None。
    accept(宽, 高) 为假时不画，返回 (只有大小的 _Lazy, '')，调用的一方换个大小再来。"""
    from PIL import Image
    if img.mode != 'RGBA':
        img = img.convert('RGBA')
    W1, H1 = img.size
    keep = EVOLVE_KEEP if evolve_keep is None else evolve_keep
    head, regions, cur = [], [], None
    for ln in atlas_text.replace('\r\n', '\n').rstrip('\n').split('\n'):
        st = ln.strip()
        if cur is None and (not st or ':' in st or st.endswith('.png')):
            head.append(ln)
            continue
        if not st:
            continue
        if ':' not in st:
            cur = {'name': st}
            regions.append(cur)
            continue
        k, v = (x.strip() for x in st.split(':', 1))
        cur[k] = v.replace(' ', '')
    si = next((i for i, ln in enumerate(head) if ln.replace(' ', '').startswith('size:')), None)
    if si is None or not regions:
        return None
    Wa, Ha = (float(v) for v in head[si].split(':', 1)[1].split(','))
    ax, ay = Wa / W1, Ha / H1
    m = max(1, round(1 / min(ax, ay)))           # 贴图比图集坐标精细时，位置、大小按 m 像素对齐（图集坐标要是整数）
    tiles = []
    for r in regions:
        if r.get('rotate', 'false') != 'false' or r.get('offset', '0,0') != '0,0' or r.get('orig') != r.get('size'):
            return None
        if drop_evolve and r['name'].startswith('evolve_'):
            continue
        x, y = (int(v) for v in r['xy'].split(','))
        w, h = (int(v) for v in r['size'].split(','))
        px, py, pw, ph = round(x / ax), round(y / ay), round(w / ax), round(h / ay)
        size = (pw, ph)
        if r['name'].startswith('evolve_'):
            size = (max(1, round(pw * keep)), max(1, round(ph * keep)))

        def cut(box=(px, py, px + pw, py + ph), size=size, ev=r['name'].startswith('evolve_')):
            t = img.crop(box)
            return t.resize(size, Image.LANCZOS) if ev else t
        tiles.append((r['name'], _Lazy(size, cut)))
    tiles += list(extra)
    PW = max(width or W1, max((t.width for _n, t in tiles), default=0))
    # Skyline 紧凑排图：维护水平轮廓分段 [x0, x1, y]，优先放到 y 最低且横向能容纳的区段，消除超高图右侧空白浪费
    sky = [[0, PW, m]]
    pos = {}
    for nm, t in sorted(tiles, key=lambda x: (-x[1].height, -x[1].width)):
        need_m = 0 if t.width + m > PW else m
        w2 = min(PW, t.width + (-t.width % m) + need_m)
        h2 = t.height + (-t.height % m) + m
        best = None
        for i0 in range(len(sky)):
            px = m if (i0 == 0 and sky[0][0] == 0 and t.width + 2 * m <= PW) else sky[i0][0]
            if px + w2 > PW:
                continue
            py, i1 = sky[i0][2], i0
            while i1 < len(sky) and sky[i1][1] < px + w2:
                py = max(py, sky[i1][2])
                i1 += 1
            if i1 >= len(sky):
                continue
            py = max(py, sky[i1][2])
            cand = (py, px, i0, i1)
            if best is None or cand < best:
                best = cand
        if best is None:
            py = max(s[2] for s in sky)
            px = 0 if w2 >= PW else m
            pos[nm] = (px, py)
            sky = [[0, PW, py + h2]]
            continue
        py, px, i0, i1 = best
        pos[nm] = (px, py)
        new_sky = [list(s) for s in sky[:i0]]
        if px > sky[i0][0]:
            new_sky.append([sky[i0][0], px, sky[i0][2]])
        new_sky.append([px, px + w2, py + h2])
        if sky[i1][1] > px + w2:
            new_sky.append([px + w2, sky[i1][1], sky[i1][2]])
        new_sky.extend(list(s) for s in sky[i1 + 1:])
        merged = []
        for s0 in new_sky:
            if merged and merged[-1][2] == s0[2] and merged[-1][1] == s0[0]:
                merged[-1][1] = s0[1]
            else:
                merged.append(s0)
        sky = merged
    newH = max(s[2] for s in sky)
    newH += -newH % 4
    if accept and not accept(PW, newH):
        return _Lazy((PW, newH), lambda: None), ''
    canvas = Image.new('RGBA', (PW, newH), (0, 0, 0, 0))
    out = head[:]
    out[si] = f'size: {round(PW * ax)},{round(newH * ay)}'
    where = iter([pos[nm] for nm, _t in tiles])
    _each_real([t for _nm, t in tiles], lambda im: canvas.paste(im, next(where)))
    for nm, t in tiles:
        px, py = pos[nm]
        rw, rh = round(t.width * ax), round(t.height * ay)
        out += [nm, '  rotate: false', f'  xy: {round(px * ax)}, {round(py * ay)}', f'  size: {rw}, {rh}',
                f'  orig: {rw}, {rh}', '  offset: 0, 0', '  index: -1']
    return canvas, '\n'.join(out) + '\n'


# ------------------------------------------------------------------ 赛马娘（一代 3D 主战者）进化过场
# 打包时用 3D 模型渲染的进化帧（evolve_###，512 格子 = 1024 立绘坐标）是一代的全屏进化过场：带天空、湖面、晚霞等完整背景。
# 按立绘大小放在人物位置上，战场上就冒出一个小方块（2026-12-01 用户：「赛马娘主战者进化还是有问题」）。
# 放大到 CUTIN_SCALE 倍（大约占屏幕中间一半多），四边羽化淡出，不再叠二代目标皮肤的进化特效。
CUTIN_SCALE = 1.65
UMA_CUTIN_SCALE = 1.32         # 仅赛马娘（UMA_IDS）己方进化缩到 1.32；其余静态主战者保持 1.65 不变
CUTIN_CENTER = (0.0, 680.0)    # 己方战斗画面中心在二代战斗模型坐标里的位置（屏幕下沿 y≈0、上沿≈1085，2026-12-18 用两张 2560×1372 实机截图和渲染图配准量出；以前写的 1370 不对）
OPP_CUTIN_SCALE = 1.15
OPP_CUTIN_CENTER = (0.0, 220.0)  # 对手（10_extra_b*）进化的居中位置：对齐对手待机头身高度，不向下掉也不飞出屏幕顶部
CUTIN_FEATHER = 0.09


# 我方进化动作（10_extra_a*）里人物整体挪一下：{一代 ID: (右移, 上移, 放大)}，单位是二代普通皮肤战斗模型的骨骼坐标。
# 一代各人的进化动作里人物停在哪里差很多（进化中段头部上移量中位数只有 61，萝拉 464、赛菲 575、璐米欧儿 672），
# 和这些放在一起时，洛拉米亚进化画面只在下半屏（2026-12-08 用户：「帮我把进化动画移到右边，现在这个还是只在下半屏」）。
# 进化开始 0.25 秒内平滑挪过去，结束前 0.35 秒挪回来接待机；对手进化（10_extra_b*）保持一代原样。
EVO_TUNE = {'2808': (200.0, 250.0, 1.0)}
# 没有「进化时放大并右移、让出左边卡牌」构图的一代主战者（175 位）。2026-12-18 用户定：头顶离屏幕上沿 15%（y≈922）。
# 头顶 = 脸正上方头发/帽子的最高点，取动作 20%～80% 之间 13 个时刻的中位数；水平位置不变。例外（逐个看图定的）：
# 1203 安、307 伊莉雅斯菲尔、2008 诸星琪拉莉身后有大召唤物，本人放低一些，不然召唤物出屏；906、1806 动作前后高低差很大，取中间；
# 2908 艾瑟尔动作里有两个身影，对准的是披风展开、双枪开火的那个（侧身坐着的是藏在屏幕下面的备用姿势，别对错）；
# 3、8、101、103、105、303、307、405、407、2004、2006 下半身没画完，另外放大，让切口落在屏幕下沿以外。
AUTO_EVO_TUNE = {
    '1': (343.6, 453.73, 1.4), '2': (411.6, 446.55, 1.426), '3': (290.32, 136.93, 2.052), '4': (366.02, 472.2, 1.261), '5': (382.7, 466.83, 1.454),
    '6': (354.7, 387.68, 1.465), '7': (364, 350.17, 1.379), '8': (414.99, 401.46, 1.391), '101': (303.67, 415.49, 1.509), '102': (445.4, 554, 1.115),
    '103': (414.7, 599.05, 1.05), '104': (385.4, 494.16, 1.431), '105': (577.9, 482.87, 1.512), '106': (406.4, 409.82, 1.238), '107': (375.3, 407.21, 1.357),
    '302': (129.3, 300.04, 1.403), '303': (332.34, 312.37, 1.667), '304': (383.08, 374.87, 1.175), '305': (397.3, 253.42, 1.384), '306': (401.7, 517.15, 1.264),
    '307': (400.2, 88.8, 1.885), '401': (309.2, 443.17, 1.52), '402': (242.7, 454.01, 1.318), '403': (282.7, -45.25, 1.52), '404': (233.3, 428.23, 1.19),
    '405': (403.79, 322.1, 1.442), '406': (342.2, 300.04, 1.4), '407': (461.53, 72.89, 1.946), '408': (393.8, 284.22, 1.52), '504': (262, 528.28, 1.057),
    '508': (395.8, 186.47, 1.413), '601': (372.7, 304.7, 1.52), '603': (389, 289.64, 1.437), '701': (400.8, 326.97, 1.365), '702': (448.1, 411.38, 1.068),
    '703': (348.04, 195.23, 1.156), '704': (390.3, 367.06, 1.198), '705': (363.6, 194.05, 1.367), '706': (347.7, 380.26, 1.512), '708': (575.69, 339.82, 1.52),
    '801': (390.5, 303.8, 1.438), '802': (432, 448.39, 1.52), '803': (459.1, 481.1, 1.434), '804': (355.3, 377.68, 1.4), '805': (415.8, 417.62, 1.52),
    '806': (399.9, 452.09, 1.325), '807': (388.9, 553.83, 1.058), '808': (240.9, 468.06, 1.4), '901': (394, 313.22, 1.52), '903': (355.4, 533.22, 1.076),
    '905': (408.9, 423.81, 1.333), '906': (433.2, 548.48, 1.189), '907': (222.2, 307.26, 1.118), '908': (383.1, 487.37, 1), '1001': (350, 498.17, 1.4),
    '1003': (410.5, 420.65, 1.423), '1103': (390.8, 374.47, 1.52), '1110': (382.2, 239.02, 1.52), '1203': (298.8, 398.86, 1.051), '1301': (402.5, 468.12, 1.41),
    '1302': (390.2, 503.6, 1.4), '1306': (366.9, 547.4, 1.52), '1401': (362.5, 540.8, 1.035), '1402': (360.6, 540.85, 1.234), '1403': (404.5, 583.35, 1.002),
    '1404': (291.87, 502.59, 1.162), '1405': (385.7, 513.76, 1.4), '1406': (369.4, 521.05, 1.459), '1407': (407.1, 516.81, 1.327), '1408': (350.4, 415.64, 1.4),
    '1413': (425.4, 610.55, 1.074), '1520': (330.83, 394.14, 1.52), '1530': (400.2, 478.71, 1.33), '1601': (411.7, 484.67, 1.518), '1602': (404.8, 543.52, 1.52),
    '1603': (146.4, 325.76, 1.514), '1604': (376.4, 605.38, 1.148), '1605': (359.54, 559.09, 1.519), '1607': (364.6, 580.06, 1.124), '1608': (389.4, 462.12, 1.249),
    '1702': (391.4, 503.08, 1.4), '1703': (383.8, 430.21, 1.475), '1708': (388.5, 525.6, 1), '1803': (515.6, 428.67, 1.502), '1804': (240.4, 434.79, 1.437),
    '1805': (358.3, 485.48, 1.304), '1806': (297.7, 317.78, 1.52), '1807': (258.6, 498.47, 1.52), '1815': (368.2, 499.77, 1.4), '1901': (449.5, 521.31, 1.52),
    '1902': (411.8, 500.99, 1.217), '1903': (401.7, 595.01, 1), '1904': (389.5, 513.8, 1.222), '1905': (367.5, 595.52, 1.52), '1906': (337.1, 573.59, 1.02),
    '1907': (427.7, 441.17, 1.131), '1908': (380.9, 597.18, 1.093), '2001': (348.6, 526.78, 1.477), '2002': (340.9, 432.97, 1.52), '2004': (427, 405.68, 2.179),
    '2005': (352.7, 457.96, 1.52), '2006': (245.29, 467.01, 1.557), '2007': (491, 699.04, 1.31), '2008': (413.1, 458.47, 1), '2018': (284.9, 493.13, 1.4),
    '2103': (374.9, 566.2, 1), '2202': (371.1, 549.64, 1.215), '2208': (526.5, 519.88, 1.358), '2303': (345.6, 475.95, 1.519), '2307': (410.3, 424.62, 1.52),
    '2505': (386.1, 470.81, 1.4), '2507': (418.8, 224.59, 1.52), '2508': (412.1, 522.7, 1), '2518': (450, 482.61, 1.083), '2601': (370.7, 341.17, 1.445),
    '2602': (270.4, 486.7, 1.394), '2603': (439.5, 535.83, 1), '2604': (336.5, 603.65, 1), '2606': (287.6, 551.9, 1.04), '2607': (270.4, 418.18, 1.332),
    '2608': (380.1, 458.98, 1.319), '2701': (389.9, 477.92, 1.139), '2702': (345.3, 473.69, 1.445), '2703': (319, 507.04, 1.13), '2704': (420.1, 492.6, 1.2),
    '2705': (384.1, 469.93, 1.4), '2706': (432.1, 521.92, 1.081), '2707': (383.3, 477.68, 1.025), '2802': (308.5, 503.08, 1.13), '2803': (378.6, 451.01, 1.098),
    '2804': (396.25, 506.37, 1.037), '2805': (396.4, 432.55, 1.52), '2806': (383.2, 554.01, 1.153), '2807': (414, 484.93, 1.52), '2824': (214.7, 580.78, 1),
    '2901': (489.7, 501.53, 1.094), '2902': (395.4, 431.23, 1.15), '2903': (395.3, 335.65, 1.418), '2905': (325.4, 504.35, 1.512), '2906': (439.2, 389.67, 1.52),
    '2908': (396.5, 300.37, 1), '3002': (443.7, 517.73, 1.214), '3003': (352.9, 532.24, 1), '3101': (404.7, 498.76, 1.112), '3102': (438.7, 460.73, 1.22),
    '3103': (400.4, 477.55, 1.266), '3104': (391.4, 479.06, 1.298), '3105': (257.3, 468.54, 1.233), '3106': (360.5, 364.67, 1.252), '3107': (374.9, 499.08, 1.273),
    '3108': (400.6, 475.66, 1.196), '3111': (358.85, 471.01, 1), '3201': (441.3, 549.36, 1.057), '3204': (388.8, 571.03, 1.52), '3206': (378.9, 488.89, 1.52),
    '3208': (383.8, 521.82, 1.006), '3305': (411.3, 445.2, 1.469), '3318': (374.3, 334.96, 1.4), '3401': (432.3, 384.36, 1.52), '3402': (286.4, 492.02, 1.52),
    '3403': (441.7, 329.09, 1.019), '3405': (374.9, 485.84, 1), '3407': (381.4, 335.84, 1.52), '3502': (285.3, 459.9, 1.081), '3504': (383.6, 463.04, 1.12),
    '3505': (354.6, 427.86, 1.188), '3506': (407.9, 478.28, 1.093), '3516': (395.6, 454.35, 1), '3702': (262.8, 417.31, 1.462), '3704': (275.5, 460.1, 1.191),
    '3705': (268.3, 535.94, 1.406), '3706': (240, 357.74, 1.472), '3908': (377.18, 475.75, 1.4), '4207': (193.5, 375.27, 1.139), '500405': (400.6, 473.12, 1.323),
}
# 进化背景是一整张底图、下边缘直切的：人物上移后切边会露在屏幕里，把底图往下补长（上沿不动）。{ID: {插槽: 高度倍数}}
EVO_BG_DOWN = {
    '702': {'gr': 1.4, 'gr2': 1.19}, '2303': {'EX_bg1_A': 1.33}, '2702': {'bg_A': 1.52}, '2703': {'bg_A': 1.44}, '2705': {'bg_A': 1.36},
    '2706': {'bg_A': 1.55}, '2707': {'bg_A': 1.61}, '3702': {'bg_A': 1.3}, '3706': {'ef_BG': 1.19},
}
EVO_TUNE_BONE = 'evo_tune'
_NO_SCALE_INHERITS = ('noScale', 'noScaleOrReflection', 'onlyTranslation')


def _spine42_eval_bezier(t, t0, v0, cx1, cy1, cx2, cy2, t1, v1):
    """按 Spine 4.2 CurveTimeline.setBezier/getBezierValue 的 10 段前向差分规则求值，保证曲线与运行时完全对齐。"""
    tmpx = (t0 - cx1 * 2.0 + cx2) * 0.03
    tmpy = (v0 - cy1 * 2.0 + cy2) * 0.03
    dddfx = ((cx1 - cx2) * 3.0 - t0 + t1) * 0.006
    dddfy = ((cy1 - cy2) * 3.0 - v0 + v1) * 0.006
    ddfx = tmpx * 2.0 + dddfx
    ddfy = tmpy * 2.0 + dddfy
    dfx = (cx1 - t0) * 0.3 + tmpx + dddfx * 0.16666667
    dfy = (cy1 - v0) * 0.3 + tmpy + dddfy * 0.16666667
    x, y = t0 + dfx, v0 + dfy
    px, py = t0, v0
    for _ in range(9):
        if x >= t:
            return py + (t - px) / (x - px) * (y - py) if abs(x - px) > 1e-12 else y
        px, py = x, y
        dfx += ddfx
        dfy += ddfy
        ddfx += dddfx
        ddfy += dddfy
        x += dfx
        y += dfy
    if x >= t:
        return py + (t - px) / (x - px) * (y - py) if abs(x - px) > 1e-12 else y
    return y + (t - x) / (t1 - x) * (v1 - y) if abs(t1 - x) > 1e-12 else v1


def _eval_scale_tl(tl, t):
    """求原缩放时间轴 tl 在时刻 t 的值（t < 首帧时在 Spine 里保持默认 1.0）。"""
    if not tl:
        return (1.0, 1.0)
    k0 = tl[0]
    t0 = float(k0.get('time', 0.0))
    if t < t0 - 1e-6:
        return (1.0, 1.0)
    if t <= t0 + 1e-6 or len(tl) == 1:
        return (float(k0.get('x', 1.0)), float(k0.get('y', 1.0)))
    for idx in range(len(tl) - 1):
        a, b = tl[idx], tl[idx + 1]
        ta, tb = float(a.get('time', 0.0)), float(b.get('time', 0.0))
        if t <= tb or idx == len(tl) - 2:
            if t >= tb:
                return (float(b.get('x', 1.0)), float(b.get('y', 1.0)))
            ax, ay = float(a.get('x', 1.0)), float(a.get('y', 1.0))
            bx, by = float(b.get('x', 1.0)), float(b.get('y', 1.0))
            c = a.get('curve')
            if c == 'stepped':
                return (ax, ay)
            if isinstance(c, list) and len(c) == 8:
                return (_spine42_eval_bezier(t, ta, ax, float(c[0]), float(c[1]), float(c[2]), float(c[3]), tb, bx),
                        _spine42_eval_bezier(t, ta, ay, float(c[4]), float(c[5]), float(c[6]), float(c[7]), tb, by))
            u = (t - ta) / (tb - ta) if tb > ta else 0.0
            return (ax + (bx - ax) * u, ay + (by - ay) * u)
    kl = tl[-1]
    return (float(kl.get('x', 1.0)), float(kl.get('y', 1.0)))


def _eval_poly_1d(pts_1d, t):
    """线性插值 evo_tune 折线点序列 et_knots 在 t 处的缩放倍率。"""
    if t <= pts_1d[0][0]:
        return pts_1d[0][1]
    for i in range(len(pts_1d) - 1):
        t0, v0 = pts_1d[i]
        t1, v1 = pts_1d[i + 1]
        if t <= t1:
            return v0 if t1 <= t0 else v0 + (v1 - v0) * ((t - t0) / (t1 - t0))
    return pts_1d[-1][1]


def _mul_evo_scale_tl(tl, et_knots, tin, t2, dur, sc, power=1.0):
    """把原骨骼缩放时间轴乘上 evo_tune 的倍率曲线 s(t)^power：平台内原样保留曲线和阶跃，过渡段和跨段贝塞尔对齐节点重采样，避免局部骨骼脱节/扭曲。"""
    def mult(val, s):
        return val * (s ** power)

    if not tl:
        return [{'time': t_, 'x': round(s_ ** power, 4), 'y': round(s_ ** power, 4)} for t_, s_ in et_knots]
    orig = _jcopy(tl)
    eps = 1e-4
    t_last = float(orig[-1].get('time', 0.0))
    knot_ts = [t_ for t_, _ in et_knots]

    def sample_range(ts, te, hz=90.0):
        if te <= ts + 1e-6:
            return [ts]
        n = max(2, int(math.ceil((te - ts) * hz)))
        grid = [ts + (te - ts) * i / n for i in range(n + 1)]
        for kt in knot_ts:
            if ts + 1e-5 < kt < te - 1e-5:
                grid.append(kt)
        grid.sort()
        out = [grid[0]]
        for g in grid[1:]:
            if g - out[-1] > 1e-5:
                out.append(g)
        return out

    segs = []
    t_first = float(orig[0].get('time', 0.0))
    if t_first > eps:
        segs.append((0.0, t_first, 'stepped', {'x': 1.0, 'y': 1.0}, orig[0]))
    for idx in range(len(orig) - 1):
        a, b = orig[idx], orig[idx + 1]
        ta, tb = float(a.get('time', 0.0)), float(b.get('time', 0.0))
        if tb > ta + 1e-6:
            segs.append((ta, tb, a.get('curve'), a, b))
        else:
            segs.append((ta, tb, 'dup', a, b))
    if t_last < dur - eps:
        segs.append((t_last, dur, 'hold', orig[-1], orig[-1]))

    def split_pts(ta, tb):
        pts = [ta]
        if ta < tin - eps < tb:
            pts.append(tin)
        if ta < t2 - eps < tb:
            pts.append(t2)
        pts.append(tb)
        return pts

    kfs = []
    sp_ = sc ** power
    for ta, tb, curve, a, _b in segs:
        if curve == 'dup':
            s = _eval_poly_1d(et_knots, ta)
            kfs.append({'time': round(ta, 4), 'x': round(mult(float(a.get('x', 1.0)), s), 4),
                        'y': round(mult(float(a.get('y', 1.0)), s), 4), 'curve': 'stepped'})
            continue
        if ta >= tin - eps and tb <= t2 + eps:
            kf = {'time': round(ta, 4), 'x': round(float(a.get('x', 1.0)) * sp_, 4),
                  'y': round(float(a.get('y', 1.0)) * sp_, 4)}
            if curve == 'stepped':
                kf['curve'] = 'stepped'
            elif isinstance(curve, list) and len(curve) == 8:
                kf['curve'] = [curve[0], round(float(curve[1]) * sp_, 5), curve[2], round(float(curve[3]) * sp_, 5),
                               curve[4], round(float(curve[5]) * sp_, 5), curve[6], round(float(curve[7]) * sp_, 5)]
            elif isinstance(curve, list):
                kf['curve'] = list(curve)
            kfs.append(kf)
            continue
        if curve == 'stepped':
            ax, ay = float(a.get('x', 1.0)), float(a.get('y', 1.0))
            pts = split_pts(ta, tb)
            for sa, sb in zip(pts[:-1], pts[1:]):
                if sa >= tin - eps and sb <= t2 + eps:
                    kfs.append({'time': round(sa, 4), 'x': round(ax * sp_, 4),
                                'y': round(ay * sp_, 4), 'curve': 'stepped'})
                else:
                    for tt in [sa] + [kt for kt in knot_ts if sa + 1e-5 < kt < sb - 1e-5]:
                        s = _eval_poly_1d(et_knots, tt)
                        kfs.append({'time': round(tt, 4), 'x': round(mult(ax, s), 4), 'y': round(mult(ay, s), 4)})
                    s_end = _eval_poly_1d(et_knots, sb)
                    kfs.append({'time': round(max(sa, sb - 0.0002), 4), 'x': round(mult(ax, s_end), 4),
                                'y': round(mult(ay, s_end), 4), 'curve': 'stepped'})
            continue
        pts = split_pts(ta, tb)
        for sa, sb in zip(pts[:-1], pts[1:]):
            def _xy(tt, _a=a, _c=curve):
                return (float(_a.get('x', 1.0)), float(_a.get('y', 1.0))) if _c == 'hold' else _eval_scale_tl(orig, tt)
            if sa >= tin - eps and sb <= t2 + eps and not isinstance(curve, list):
                vx, vy = _xy(sa)
                kfs.append({'time': round(sa, 4), 'x': round(vx * sp_, 4), 'y': round(vy * sp_, 4)})
            else:
                for tt in sample_range(sa, sb, hz=90.0)[:-1]:
                    vx, vy = _xy(tt)
                    s = _eval_poly_1d(et_knots, tt)
                    kfs.append({'time': round(tt, 4), 'x': round(mult(vx, s), 4), 'y': round(mult(vy, s), 4)})
    t_end = max(dur, t_last)
    vx, vy = _eval_scale_tl(orig, t_end)
    s_end = _eval_poly_1d(et_knots, t_end)
    kfs.append({'time': round(t_end, 4), 'x': round(mult(vx, s_end), 4), 'y': round(mult(vy, s_end), 4)})
    return kfs


def apply_evo_tune(sk, leader, has_bg=False):
    """按 EVO_TUNE / AUTO_EVO_TUNE 给战斗模型加一根挂在根骨骼下的 evo_tune 骨骼（原来挂在根下的骨骼和插槽都改挂到它下面），
    只在我方进化动作里给它平移/缩放，并同步补偿 noScale/onlyTranslation 骨骼和相对缩放约束避免骨骼扭曲。没有设置返回 False，骨骼不变。"""
    lid = str((leader or {}).get('id'))
    t = EVO_TUNE.get(lid)
    if not t and not has_bg and not (leader or {}).get('static'):
        if sum(1 for sl in (sk.get('slots') or []) if str(sl.get('name', '')).startswith('EF')) < 120:
            t = AUTO_EVO_TUNE.get(lid)
    bones = sk.get('bones') or []
    if not t or not bones or any(b.get('name') == EVO_TUNE_BONE for b in bones):
        return False
    dx, dy, sc = t
    for sl_, k_ in (EVO_BG_DOWN.get(lid) or {}).items():
        for skn in sk.get('skins') or []:
            for att in (((skn.get('attachments') if isinstance(skn, dict) else None) or {}).get(sl_) or {}).values():
                if att.get('type', 'region') == 'region' and att.get('height'):
                    h_ = att['height']
                    att['height'] = h_ * k_
                    att['y'] = att.get('y', 0.0) - h_ * (k_ - 1) / 2 * att.get('scaleY', 1.0)
    root = bones[0]['name']
    for b in bones[1:]:
        if b.get('parent') == root:
            b['parent'] = EVO_TUNE_BONE
    for sl in sk.get('slots') or []:
        if sl.get('bone') == root:
            sl['bone'] = EVO_TUNE_BONE
    bones.insert(1, {'name': EVO_TUNE_BONE, 'parent': root})
    # 加权网格的顶点按骨骼序号绑定：新骨骼插在第 2 位，原来序号 ≥1 的都要加一，不然整个模型变形
    for skn in sk.get('skins') or []:
        for aa in ((skn.get('attachments') if isinstance(skn, dict) else None) or {}).values():
            for att in aa.values():
                t_ = att.get('type', 'region')
                v = att.get('vertices')
                if t_ not in ('mesh', 'path', 'boundingbox', 'clipping') or not v:
                    continue
                nv = len(att.get('uvs', [])) // 2 if t_ == 'mesh' else att.get('vertexCount', 0)
                if len(v) == nv * 2:
                    continue
                out, i = [], 0
                while i < len(v):
                    c = int(v[i])
                    out.append(c)
                    for j in range(c):
                        b, x, y, w = v[i + 1 + j * 4: i + 5 + j * 4]
                        out += [int(b) + (1 if int(b) >= 1 else 0), x, y, w]
                    i += 1 + c * 4
                att['vertices'] = out
    nosc_bones = {b['name'] for b in bones[1:] if b.get('inherit') in _NO_SCALE_INHERITS or b.get('transform') in _NO_SCALE_INHERITS}
    tf_world_scaled = {}
    for tf in sk.get('transform') or []:
        if tf.get('local'):
            continue
        if abs(float(tf.get('mixScaleX', 0))) > 1e-6 or abs(float(tf.get('mixScaleY', 0))) > 1e-6:
            for bn in tf.get('bones') or []:
                tf_world_scaled[bn] = tf
    n = 0
    seen_anims = set()
    for an, a in (sk.get('animations') or {}).items():
        if not an.startswith('10_extra_a') or id(a) in seen_anims:
            continue
        seen_anims.add(id(a))
        dur = _anim_duration(a)
        if dur <= 0.6:
            continue
        tin, tout = min(0.25, dur * 0.12), min(0.35, dur * 0.15)
        t2 = dur - tout
        ab_all = a.setdefault('bones', {})
        ab = ab_all.setdefault(EVO_TUNE_BONE, {})
        ab['translate'] = [{'time': t_, 'x': round(x_, 2), 'y': round(y_, 2)}
                           for t_, x_, y_ in _cutin_curve(0.0, tin, t2, dur, (dx, dy), (0.0, 0.0), steps=12)]
        if sc != 1.0:
            sc_pts = _cutin_curve(0.0, tin, t2, dur, (sc, sc), (1.0, 1.0), steps=12)
            et_knots = [(t_, round(x_, 4)) for t_, x_, _ in sc_pts]
            ab['scale'] = [{'time': t_, 'x': sx_, 'y': sx_} for t_, sx_ in et_knots]
            for bn in sorted(nosc_bones):
                tf = tf_world_scaled.get(bn)
                if tf and tf.get('relative'):
                    continue
                bt = ab_all.setdefault(bn, {})
                bt['scale'] = _mul_evo_scale_tl(bt.get('scale'), et_knots, tin, t2, dur, sc, power=1.0)
            for bn, tf in tf_world_scaled.items():
                if bn in nosc_bones:
                    continue
                if tf.get('relative'):
                    bt = ab_all.setdefault(bn, {})
                    bt['scale'] = _mul_evo_scale_tl(bt.get('scale'), et_knots, tin, t2, dur, sc, power=-1.0)
        n += 1
    return n > 0


def _cutin_curve(t0, t1, t2, t3, v_hold, v_rest=1.0, steps=5):
    """生成带平滑淡入/淡出（smoothstep 多段线性）的关键帧列表：t0..t1 从 v_rest→v_hold，t2..t3 从 v_hold→v_rest。"""
    ks = []
    for k in range(steps + 1):
        u = k / steps
        r = u * u * (3 - 2 * u)
        vx = v_rest[0] + (v_hold[0] - v_rest[0]) * r
        vy = v_rest[1] + (v_hold[1] - v_rest[1]) * r
        ks.append((round(t0 + (t1 - t0) * u, 4), vx, vy))
    for k in range(steps + 1):
        u = k / steps
        r = 1.0 - (u * u * (3 - 2 * u))
        vx = v_rest[0] + (v_hold[0] - v_rest[0]) * r
        vy = v_rest[1] + (v_hold[1] - v_rest[1]) * r
        t_cur = round(t2 + (t3 - t2) * u, 4)
        if t_cur > ks[-1][0] + 1e-4:
            ks.append((t_cur, vx, vy))
    return ks


def static_cutin(skel, img, atlas_text, wide_bg=False, center=None, cutin_scale=None):
    """用专用 cutin/cutin_bg 骨骼驱动进化过场动画（10_extra_a* 己方居中放大；10_extra_b* 对手就地居中缩放不飞出屏幕）
    并羽化进化帧四边。返回改好的贴图（PIL），没有进化帧返回 None。skel 原地修改。"""
    import numpy as np
    from PIL import Image
    n = 0
    bones = skel.setdefault('bones', [])
    root = (bones or [{}])[0]
    rx, ry = root.get('x', 0.0), root.get('y', 0.0)
    cx, cy = center or CUTIN_CENTER
    default_sk = next((s for s in skel.get('skins', []) if s.get('name') == 'default'), None)
    ev0 = (((default_sk or {}).get('attachments') or {}).get('evolve') or {}).get('evolve_000')
    if not ev0:
        return None
    bx, by = ev0.get('x', 0.0), ev0.get('y', 0.0)
    base_w = ev0.get('width', 0.0) or 1.0
    wx0, wy0 = rx + bx, ry + by

    if not any(b.get('name') == 'cutin' for b in bones):
        bones.append({'name': 'cutin', 'parent': root.get('name', 'root'), 'x': round(bx, 3), 'y': round(by, 3)})
    if not any(b.get('name') == 'cutin_bg' for b in bones):
        bones.append({'name': 'cutin_bg', 'parent': 'cutin', 'x': 0, 'y': 0})
    for sl_s in skel.get('slots', []):
        if sl_s.get('name') == 'evolve':
            sl_s['bone'] = 'cutin_bg'
        elif sl_s.get('name') == EVOHI_SLOT:
            sl_s['bone'] = 'cutin'

    for sk in skel.get('skins', []):
        atts = {an: att for an, att in ((sk.get('attachments') or {}).get('evolve') or {}).items() if an.startswith('evolve_')}
        his = (sk.get('attachments') or {}).get(EVOHI_SLOT) or {}
        for att in atts.values():
            att['x'] = round(att.get('x', 0.0) - bx, 2)
            att['y'] = round(att.get('y', 0.0) - by, 2)
            n += 1
        for h_ in his.values():
            h_['x'] = round(h_.get('x', 0.0) - bx, 2)
            h_['y'] = round(h_.get('y', 0.0) - by, 2)
    if not n:
        return None

    has_idle3d = bool((((default_sk or {}).get('attachments') or {}).get(IDLE_SLOT) or {}).get(f'{IDLE_SLOT}_000'))
    use_scale = cutin_scale if cutin_scale is not None else (UMA_CUTIN_SCALE if has_idle3d else CUTIN_SCALE)
    anims = skel.get('animations') or {}
    idle_tl = ((anims.get('00_idle') or anims.get('idle') or {}).get('slots') or {}).get(IDLE_SLOT, {}).get('attachment') or []
    idle_seq = [k_['name'] for k_ in idle_tl if k_.get('name')]
    idle_loop = idle_seq[:-1] if len(idle_seq) > 2 and idle_seq[-1] == idle_seq[0] else idle_seq
    idle_dt = (float(idle_tl[-1]['time']) / max(1, len(idle_loop))) if (len(idle_tl) > 1 and idle_loop) else (1.0 / 30.0)
    for an_name in list(anims):
        if not an_name.startswith('10_extra'):
            continue
        a = anims[an_name]
        sl_ = a.get('slots') or {}
        ev_tl = (sl_.get('evolve') or {}).get('attachment') or []
        if not (ev_tl and any(k_.get('name') for k_ in ev_tl)):
            continue
        # build_skeleton 对同源动作可能是浅拷贝引用，拆成独立副本以免 a*/b* 互相覆盖
        a = _jcopy(a)
        anims[an_name] = a
        dur = max((float(k_.get('time', 0.0)) for k_ in ev_tl), default=3.1333)
        tin = min(0.20, dur * 0.15)
        tout = min(0.33, dur * 0.25)
        is_opp = an_name.startswith('10_extra_b')
        tx = (OPP_CUTIN_CENTER[0] - wx0) if is_opp else (cx - wx0)
        ty = (OPP_CUTIN_CENTER[1] - wy0) if is_opp else (cy - wy0)
        sc = OPP_CUTIN_SCALE if is_opp else use_scale
        bg_sx, bg_sy = ((1.45, 1.04) if is_opp else (round(1.85 * CUTIN_SCALE / sc, 2), round(1.08 * CUTIN_SCALE / sc, 2))) if wide_bg else (1.0, 1.0)
        ab = a.setdefault('bones', {})
        ab['cutin'] = {
            'translate': [{'time': t_, 'x': round(x_, 2), 'y': round(y_, 2)}
                          for t_, x_, y_ in _cutin_curve(0.0, tin, dur - tout, dur, (tx, ty), (0.0, 0.0))],
            'scale': [{'time': t_, 'x': round(sx_, 4), 'y': round(sy_, 4)}
                      for t_, sx_, sy_ in _cutin_curve(0.0, tin, dur - tout, dur, (sc, sc), (1.0, 1.0))],
        }
        if wide_bg:
            ab['cutin_bg'] = {
                'scale': [{'time': t_, 'x': round(sx_, 4), 'y': round(sy_, 4)}
                          for t_, sx_, sy_ in _cutin_curve(0.0, tin, dur - tout, dur, (bg_sx, bg_sy), (1.0, 1.0))],
            }
        if has_idle3d and dur > UMA_RESHOW:
            asl = a.setdefault('slots', {})
            t_show = dur - UMA_RESHOW
            if len(idle_loop) > 2:
                # 结尾 UMA_RESHOW 秒按待机周期倒推接入循环尾部，在 dur 时刻正好无缝落回 idle3d_000（避免进化结束静态卡顿）
                k_steps = max(1, min(len(idle_loop) - 1, round(UMA_RESHOW / max(idle_dt, 1e-3))))
                n_loop = len(idle_loop)
                ks_id = [{'time': 0, 'name': None}]
                for j_s in range(k_steps):
                    nm_id = idle_loop[(n_loop - k_steps + j_s) % n_loop]
                    ks_id.append({'time': round(t_show + j_s * (UMA_RESHOW / k_steps), 4), 'name': nm_id})
                ks_id.append({'time': round(dur, 4), 'name': idle_loop[0]})
            else:
                ks_id = [{'time': 0, 'name': None}, {'time': round(t_show, 4), 'name': f'{IDLE_SLOT}_000'}]
            asl[IDLE_SLOT] = {'attachment': ks_id}
            asl['body'] = {'attachment': [{'time': 0, 'name': None}]}

    skel['_cutin_box'] = (0.0, 0.0, base_w)
    W1, H1 = img.size
    text = atlas_text.replace('\r\n', '\n')
    Wa = Ha = None
    for ln in text.split('\n'):
        if ln.replace(' ', '').startswith('size:'):
            Wa, Ha = (float(v) for v in ln.split(':', 1)[1].split(','))
            break
    kx, ky = W1 / (Wa or W1), H1 / (Ha or H1)
    regs = re.findall(r'\n(evolve_\d+)\n\s*rotate: \w+\n\s*xy: (\d+), (\d+)\n\s*size: (\d+), (\d+)', '\n' + text)
    out = _rgba(img).copy()                  # 只改各个进化帧那几块，不把整张图转成数组（那样要同时留三份）
    mask = None
    for _nm, x, y, w, h in regs:
        x0, y0 = int(round(int(x) * kx)), int(round(int(y) * ky))
        w1, h1 = int(round(int(w) * kx)), int(round(int(h) * ky))
        if mask is None or mask.shape != (h1, w1):
            fy = np.clip(np.minimum(np.arange(h1), np.arange(h1)[::-1]) / max(1.0, h1 * CUTIN_FEATHER), 0, 1)
            fx = np.clip(np.minimum(np.arange(w1), np.arange(w1)[::-1]) / max(1.0, w1 * CUTIN_FEATHER), 0, 1)
            f = np.outer(fy, fx)
            mask = f * f * (3 - 2 * f)                     # 平滑淡出
        box = (x0, y0, min(W1, x0 + w1), min(H1, y0 + h1))
        if box[2] <= x0 or box[3] <= y0:
            continue
        blk = np.array(out.crop(box))
        mh, mw = blk.shape[:2]
        blk[..., 3] = (blk[..., 3] * mask[:mh, :mw]).astype(np.uint8)
        out.paste(Image.fromarray(blk, 'RGBA'), (x0, y0))
    return out


# ------------------------------------------------------------------ 二代进化特效移植
# 二代每个皮肤的进化背景（全屏背景光、风、光环、魔法阵、烟雾……）都画在它自己的战斗骨骼里，换成一代骨骼后就没了
# （2026-12-01 用户反馈「进化效果的背景也没了」）。游戏外没法跑 Spine，所以打包时用官方运行库把每个二代战斗模型
# 进化动作里的特效层逐帧烘焙好（tools/build_classic_fx.py → data/wb_fx.zip：每帧的骨骼矩阵/顶点、颜色、显示哪张图），
# 替换时从玩家自己游戏里的二代贴图抠出这些图，拼到一代贴图下面，特效插槽和逐帧动画加进一代骨骼。
# 进化时要不要把被替换的二代主战者自己的特效叠到一代身上。2026-12-19 用户转来的反馈：「替换为一代主战者时候还是会有一部分
# 原主战的特效残留」→ 关掉。叠上来的是目标（特殊皮肤则是借来的底子）的火焰、光环、魔法阵，还混着刀穗、戒指、袖子高光这些身上的零件，
# 和一代主战者对不上。一代自己的进化背景（merge_bg）和粒子（classic_pfx）不受影响。
WB_EVO_FX = False
FX_SCALE = 0.5            # 特效图大多是模糊的光，半分辨率放进贴图就够了（显示大小不变）
_WB_FX = None


def _wb_fx_zip():
    global _WB_FX
    with _LAZY_LOCK:
        if _WB_FX is None:
            import sys
            cands = [os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'wb_fx.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'wb_fx.zip'))
            _WB_FX = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _WB_FX = zipfile.ZipFile(c)
                        break
                    except Exception:
                        pass
    return _WB_FX or None


def wb_fx_for(skel_bytes):
    """二代战斗骨骼（原版 .skel 字节）对应的烘焙特效；没有（9xxx 这类没有进化特效、或游戏更新换了骨骼）返回 None。"""
    import hashlib
    z = _wb_fx_zip()
    if not z:
        return None
    try:
        return json.loads(z.read(hashlib.sha1(skel_bytes).hexdigest() + '.json'))
    except KeyError:
        return None


def _bone_mat(b):
    import math
    r = math.radians(b.get('rotation', 0.0))
    shx, shy = math.radians(b.get('shearX', 0.0)), math.radians(b.get('shearY', 0.0))
    sx, sy = b.get('scaleX', 1.0), b.get('scaleY', 1.0)
    return (math.cos(r + shx) * sx, math.cos(r + math.pi / 2 + shy) * sy,
            math.sin(r + shx) * sx, math.sin(r + math.pi / 2 + shy) * sy, b.get('x', 0.0), b.get('y', 0.0))


def _decompose(a, b, c, d, x, y, prev_rot=None):
    """2x3 矩阵 → Spine 骨骼参数（旋转、缩放、Y 切变，X 切变为 0）。prev_rot：上一帧的旋转，展开成连续的角度。"""
    import math
    sx, sy = math.hypot(a, c), math.hypot(b, d)
    r = math.degrees(math.atan2(c, a)) if sx > 1e-9 else 0.0
    shy = (math.degrees(math.atan2(d, b)) - r - 90.0) if sy > 1e-9 else 0.0
    shy = (shy + 180.0) % 360.0 - 180.0
    if prev_rot is not None:
        r += round((prev_rot - r) / 360.0) * 360.0
    return r, sx, sy, shy, x, y


def _runs(vals):
    """逐帧的值 → 要留的帧（每段相同值的第一帧和最后一帧；中间线性插值不会走样）。"""
    keep = []
    n = len(vals)
    for i in range(n):
        if i == 0 or i == n - 1 or vals[i] != vals[i - 1] or vals[i] != vals[i + 1]:
            keep.append(i)
    return keep


def _pack_shelves(sizes, width):
    """简单货架装箱：[(w, h)] → [(x, y)]、总高。按高度从大到小排。"""
    order = sorted(range(len(sizes)), key=lambda i: -sizes[i][1])
    pos = [None] * len(sizes)
    x = y = row = 0
    for i in order:
        w, h = sizes[i]
        if x + w > width:
            x, y, row = 0, y + row + 2, 0
        pos[i] = (x, y)
        x += w + 2
        row = max(row, h)
    return pos, y + row


def graft_fx(d, fx, wb_img, img, atlas_text, prefix='wbfx', max_h=8192):
    """把烘焙的二代进化特效拼进一代骨骼 d（4.2 JSON，已摆放好）。wb_img：二代原贴图（预乘透明）；img：一代贴图（不预乘）。
    返回 (新贴图, 新图集文本, 加了几个特效插槽)；d 原地修改。"""
    import copy as _copy
    import math
    import numpy as np
    from PIL import Image
    anims = d.get('animations') or {}
    alias = fx.get('alias') or {}

    def fx_key(n):
        k = alias.get(n, n)
        b = evolved_base(n) if k not in fx['anims'] else None
        return alias.get(b, b) if b else k        # 进化后版本（10_extra_a1_evol 等，2026-12-08）用原名的二代特效
    use = {n: fx['anims'][fx_key(n)] for n in anims if fx_key(n) in fx['anims']}
    if not use or not fx.get('slots'):
        return img, atlas_text, 0
    atts = fx['atts']
    used = sorted({a for fa in use.values() for tr in fa['tracks'].values() for a in tr['att'] if a is not None and a >= 0})
    if not used:
        return img, atlas_text, 0
    W2, H2 = fx['page']
    kx, ky = wb_img.width / W2, wb_img.height / H2
    # 1) 抠图：每张特效图按 UV 范围在二代贴图上取矩形（去掉预乘），缩到 FX_SCALE，装进一代贴图下面的新区域
    rect_of, rects, att_rect = {}, [], {}
    for ai in used:
        uv = atts[ai]['uv']
        us, vs = uv[0::2], uv[1::2]
        x0, x1 = int(math.floor(min(us) * W2 * kx)), int(math.ceil(max(us) * W2 * kx))
        y0, y1 = int(math.floor(min(vs) * H2 * ky)), int(math.ceil(max(vs) * H2 * ky))
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(wb_img.width, max(x1, x0 + 1)), min(wb_img.height, max(y1, y0 + 1))
        key = (x0, y0, x1, y1)
        if key not in rect_of:
            rect_of[key] = len(rects)
            rects.append(key)
        att_rect[ai] = rect_of[key]
    W1, H1 = img.size
    scale = 1.0 if fx.get('cam_space') else FX_SCALE
    while True:
        sizes = [(max(1, min(W1, round((x1 - x0) * scale))), max(1, round((y1 - y0) * scale))) for x0, y0, x1, y1 in rects]
        pos, hh = _pack_shelves(sizes, W1)
        if H1 + hh + 2 <= max_h or scale < 0.1:
            break
        scale *= 0.8
    newH = H1 + hh + 2
    newH += -newH % 4
    canvas = Image.new('RGBA', (W1, newH), (0, 0, 0, 0))
    canvas.paste(_rgba(img), (0, 0))
    wb = _rgba(wb_img)
    for i, (x0, y0, x1, y1) in enumerate(rects):
        c = np.asarray(wb.crop((x0, y0, x1, y1)), np.float32)
        a = c[..., 3:4]
        c[..., :3] = np.where(a > 0, np.clip(c[..., :3] * 255.0 / np.maximum(a, 1), 0, 255), 0)
        tile = Image.fromarray(np.uint8(c + 0.5), 'RGBA').resize(sizes[i], Image.LANCZOS)
        canvas.paste(tile, (pos[i][0], H1 + 2 + pos[i][1]))
    # 图集：页尺寸改成新尺寸，追加特效区域（和原图集同一种写法）。图集坐标不一定等于贴图像素
    # （数据包里很多是 8192 的坐标配 4096 的图，UV 按比例算），按图集自己的坐标系换算
    lines = atlas_text.replace('\r\n', '\n').rstrip('\n').split('\n')
    new_fmt = any(ln.startswith('bounds:') for ln in lines)
    ax, ay = 1.0, 1.0
    for i, ln in enumerate(lines):
        if ln.replace(' ', '').startswith('size:'):
            Wa, Ha = (float(v) for v in ln.split(':', 1)[1].split(','))
            ax, ay = Wa / W1, Ha / H1
            nh = round(newH * ay)
            lines[i] = f'size:{round(Wa)},{nh}' if new_fmt else f'size: {round(Wa)},{nh}'
            break
    for i in range(len(rects)):
        x, y = round(pos[i][0] * ax), round((H1 + 2 + pos[i][1]) * ay)
        w, h = max(1, round(sizes[i][0] * ax)), max(1, round(sizes[i][1] * ay))
        if new_fmt:
            lines += [f'{prefix}_r{i}', f'bounds:{x},{y},{w},{h}']
        else:
            lines += [f'{prefix}_r{i}', '  rotate: false', f'  xy: {x}, {y}', f'  size: {w}, {h}', f'  orig: {w}, {h}',
                      '  offset: 0, 0', '  index: -1']
    new_atlas = '\n'.join(lines) + '\n'
    # 2) 骨骼：若已有 cutin 骨骼且是 cam_space 粒子，直接挂在 cutin 下跟着己方/对手两套位置同步平移缩放；否则抵消根骨骼初始变换
    bones = d['bones']
    root = bones[0]
    if fx.get('cam_space') and any(b.get('name') == 'cutin' for b in bones):
        fxb = {'name': prefix, 'parent': 'cutin', 'x': 0, 'y': 0}
    else:
        a, b, c, dd, x, y = _bone_mat(root)
        det = a * dd - b * c
        if abs(det) < 1e-9:
            return img, atlas_text, 0
        ia, ib, ic, idd = dd / det, -b / det, -c / det, a / det
        r, sx, sy, shy, _, _ = _decompose(ia, ib, ic, idd, 0, 0)
        fxb = {'name': prefix, 'parent': root['name'], 'x': round(-(ia * x + ib * y), 3), 'y': round(-(ic * x + idd * y), 3)}
        if abs(r) > 1e-6:
            fxb['rotation'] = round(r, 4)
        if abs(sx - 1) > 1e-6:
            fxb['scaleX'] = round(sx, 6)
        if abs(sy - 1) > 1e-6:
            fxb['scaleY'] = round(sy, 6)
        if abs(shy) > 1e-6:
            fxb['shearY'] = round(shy, 4)
    bones.append(fxb)
    slots = d.setdefault('slots', [])
    behind, mid, front = [], [], []
    for i, sl in enumerate(fx['slots']):
        bones.append({'name': f'{prefix}_{i}', 'parent': prefix})
        sd = {'name': f'{prefix}_{i}', 'bone': f'{prefix}_{i}'}
        if sl.get('blend', 'normal') != 'normal':
            sd['blend'] = sl['blend']
        if sl.get('layer') == 'mid':
            mid.append(sd)
        elif sl.get('behind'):
            behind.append(sd)
        else:
            front.append(sd)
    nbg = next((i for i, x in enumerate(slots) if not x['name'].startswith(BG_PREFIX)), len(slots))
    n_hi = next((i for i, x in enumerate(slots) if x['name'] == EVOHI_SLOT), None)
    if mid and n_hi is not None:
        # 人物背后且在 evolve 暗雾背景之上的特效层：插在 evohi 正前方
        d['slots'] = slots[:nbg] + behind + slots[nbg:n_hi] + mid + slots[n_hi:] + front
    else:
        d['slots'] = slots[:nbg] + behind + mid + slots[nbg:] + front
    skins = d.setdefault('skins', [])
    default = next((s for s in skins if s.get('name') == 'default'), None)
    if default is None:
        default = {'name': 'default', 'attachments': {}}
        skins.insert(0, default)
    datt = default.setdefault('attachments', {})
    # 非刚性的图（加权网格/有形变）：顶点直接用世界坐标，初始顶点取它第一次出现那帧，其余帧用形变
    setup_v = {}
    for fa in use.values():
        for tr in fa['tracks'].values():
            for ai, frames in (tr.get('dv') or {}).items():
                ai = int(ai)
                if ai not in setup_v:
                    setup_v[ai] = next(v for v in frames if v)
    for fa in use.values():
        for si_s, tr in fa['tracks'].items():
            si = int(si_s)
            for ai in {v for v in tr['att'] if v is not None and v >= 0}:
                at = atts[ai]
                x0, y0, x1, y1 = rects[att_rect[ai]]
                uv = at['uv']
                rel = []
                for j in range(0, len(uv), 2):
                    rel.append(round(min(1.0, max(0.0, (uv[j] * W2 * kx - x0) / (x1 - x0))), 5))
                    rel.append(round(min(1.0, max(0.0, (uv[j + 1] * H2 * ky - y0) / (y1 - y0))), 5))
                verts = at['v'] if at['v'] is not None else setup_v[ai]
                datt.setdefault(f'{prefix}_{si}', {})[f'a{ai}'] = {
                    'type': 'mesh', 'path': f'{prefix}_r{att_rect[ai]}', 'uvs': rel, 'triangles': at['tri'], 'vertices': verts}
    # 3) 动作：用到的二代进化动作里加特效的逐帧关键帧（各个动作先拆开，一代多个二代动作可能共用一个动画对象）
    for name, fa in use.items():
        an = anims[name] = _jcopy(anims[name])
        fps, n, dur = fa['fps'], fa['n'], fa['dur']
        times = [round(min(dur, f / fps), 4) for f in range(n)]
        for si_s, tr in fa['tracks'].items():
            si = int(si_s)
            sn = f'{prefix}_{si}'
            att = [(tr['att'][f] if f < len(tr['att']) and tr['att'][f] is not None else -1) for f in range(n)]
            if all(v < 0 for v in att):
                continue
            keys = [{'time': times[f], 'name': (f'a{att[f]}' if att[f] >= 0 else None)}
                    for f in range(n) if f == 0 or att[f] != att[f - 1]]
            if att[-1] >= 0:
                keys.append({'time': round(dur + 1.0 / fps, 4), 'name': None})
            st = an.setdefault('slots', {}).setdefault(sn, {})
            st['attachment'] = keys
            # 颜色（看不见的帧沿用前一帧）
            col, last = [], [1, 1, 1, 1]
            for f in range(n):
                v = tr['col'][f] if f < len(tr['col']) and tr['col'][f] is not None and att[f] >= 0 else last
                col.append(tuple(v))
                last = v
            st['rgba'] = [{'time': times[f], 'color': ''.join(f'{max(0, min(255, round(c * 255))):02x}' for c in col[f])}
                          for f in _runs(col)]
            # 骨骼矩阵：刚性图逐帧记矩阵；非刚性的帧骨骼保持单位矩阵（顶点已是世界坐标）
            mats, lastm = [], (1, 0, 0, 1, 0, 0)
            for f in range(n):
                if att[f] >= 0 and atts[att[f]]['v'] is None:
                    m = (1, 0, 0, 1, 0, 0)
                elif att[f] >= 0 and f < len(tr['m']) and tr['m'][f] is not None:
                    m = tuple(tr['m'][f])
                else:
                    m = lastm
                mats.append(m)
                lastm = m
            prs, prev = [], None
            for m in mats:
                p = _decompose(*m, prev_rot=prev)
                prev = p[0]
                prs.append(tuple(round(v, 3) for v in p))
            bt = an.setdefault('bones', {}).setdefault(sn, {})
            bt['rotate'] = [{'time': times[f], 'value': prs[f][0]} for f in _runs([p[0] for p in prs])]
            bt['scale'] = [{'time': times[f], 'x': prs[f][1], 'y': prs[f][2]} for f in _runs([p[1:3] for p in prs])]
            bt['shear'] = [{'time': times[f], 'y': prs[f][3]} for f in _runs([p[3] for p in prs])]
            bt['translate'] = [{'time': times[f], 'x': prs[f][4], 'y': prs[f][5]} for f in _runs([p[4:6] for p in prs])]
            # 非刚性图的形变
            for ai_s, frames in (tr.get('dv') or {}).items():
                ai = int(ai_s)
                base = setup_v[ai]
                vals = []
                for f in range(n):
                    v = frames[f] if f < len(frames) and frames[f] else None
                    if v:
                        vals.append(tuple(round(v[j] - base[j], 1) for j in range(len(base))))
                    else:
                        vals.append(vals[-1] if vals else tuple([0.0] * len(base)))
                dk = []
                for f in _runs(vals):
                    k = {'time': times[f]}
                    if any(vals[f]):
                        k['vertices'] = list(vals[f])
                    dk.append(k)
                an.setdefault('attachments', {}).setdefault('default', {}).setdefault(sn, {})[f'a{ai}'] = {'deform': dk}
    return canvas, new_atlas, len(fx['slots'])


# ------------------------------------------------------------------ 一代背景骨骼
# 部分豪华皮肤（3304 万花凤凰、3904、3918、4002、4601、4608）的一代模型里除了人物骨骼，还有一个背景骨骼（神殿、场景……），
# 和人物同位置同缩放、动作同名，一代进化时一起播；一代平时靠战场上的主战者框遮罩裁掉，二代没有这个遮罩，
# 所以只在二代的进化动作（10_extra_*）里显示。数据：data/classic_bg.zip（tools/build_classic_bg.py，数据包不用重下）。
# 2026-12-01 用户：「万花凤凰的进化背景是这样的」（神殿）。
BG_PREFIX = 'bg1_'
_CLASSIC_BG = None


def _classic_bg_zip():
    global _CLASSIC_BG
    with _LAZY_LOCK:
        if _CLASSIC_BG is None:
            import sys
            cands = [os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'classic_bg.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_bg.zip'))
            _CLASSIC_BG = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _CLASSIC_BG = zipfile.ZipFile(c)
                        break
                    except Exception:
                        pass
    return _CLASSIC_BG or None


def classic_bg(leader):
    """这位一代主战者的背景骨骼：(3.8 骨骼 dict, 图集文本, PIL RGBA 贴图) 或 None。"""
    from PIL import Image
    z = _classic_bg_zip()
    if not z:
        return None
    k = str(leader.get('id'))
    try:
        sk = json.loads(z.read(f'{k}/skel.json').decode('utf-8-sig'))
        at = z.read(f'{k}/skel.atlas').decode('utf-8-sig')
        im = Image.open(io.BytesIO(z.read(f'{k}/atlas.webp'))).convert('RGBA')
    except KeyError:
        return None
    return sk, at, im


def _weighted_offset(att, n_add):
    """加权顶点里的骨骼序号整体加 n_add（背景骨骼的骨骼排在人物骨骼后面）。"""
    t = att.get('type', 'region')
    v = att.get('vertices')
    if not v:
        return
    n = len(att.get('uvs', [])) // 2 if t == 'mesh' else att.get('vertexCount', 0)
    if len(v) == n * 2:
        return
    out, i = [], 0
    while i < len(v):
        c = int(v[i])
        out.append(c)
        for j in range(c):
            b, x, y, w = v[i + 1 + j * 4: i + 5 + j * 4]
            out += [int(b) + n_add, x, y, w]
        i += 1 + c * 4
    att['vertices'] = out


def merge_bg(d, bg38, s, ox, oy, src_of):
    """把一代背景骨骼（3.8 dict）并进已摆放好的人物骨骼 d（4.2 dict）：同样缩放 s、平移 (ox, oy)，
    骨骼/插槽/图片区域名字加 BG_PREFIX，插槽放在最底层、初始不显示；二代进化动作（10_extra_*）里按
    src_of[二代动作名] = 一代动作名 合并背景的同名动作，并让背景显示。返回加了几个插槽。"""
    import math
    P = BG_PREFIX
    bg = convert_skeleton(bg38, ())
    hide_background(bg, keep_bg=True)
    scale_skeleton(bg, s)
    bones_main = d['bones']
    root = bones_main[0]
    n_main = len(bones_main)
    rn = {b['name']: P + b['name'] for b in bg['bones']}
    for b in bg['bones']:
        b['name'] = rn[b['name']]
        if b.get('parent'):
            b['parent'] = rn[b['parent']]
    # 背景的根挂到人物的根下面：世界坐标 = 一代坐标 × s + (ox, oy)，扣掉人物根的初始变换
    broot = bg['bones'][0]
    a, b_, c, dd, rx, ry = _bone_mat(root)
    det = a * dd - b_ * c
    wx, wy = broot.get('x', 0.0) + ox, broot.get('y', 0.0) + oy
    px, py = wx - rx, wy - ry
    broot['x'] = round((dd * px - b_ * py) / det, 3)
    broot['y'] = round((-c * px + a * py) / det, 3)
    rr = math.degrees(math.atan2(c, a))
    if abs(rr) > 1e-6:
        broot['rotation'] = round(broot.get('rotation', 0.0) - rr, 4)
    broot['parent'] = root['name']
    bones_main += bg['bones']
    sl_ren = {sl['name']: P + sl['name'] for sl in bg.get('slots', [])}
    setup_att = {}
    for sl in bg.get('slots', []):
        sl['name'] = sl_ren[sl['name']]
        sl['bone'] = rn[sl['bone']]
        if sl.get('attachment'):
            setup_att[sl['name']] = sl.pop('attachment')       # 初始不显示（只在进化动作里显示）
    d['slots'] = bg.get('slots', []) + d.get('slots', [])
    for key in ('ik', 'transform', 'path', 'physics'):
        for cst in bg.get(key, []):
            cst['name'] = P + cst['name']
            if 'bones' in cst:
                cst['bones'] = [rn[x] for x in cst['bones']]
            if 'bone' in cst:
                cst['bone'] = rn[cst['bone']]
            if 'target' in cst:
                cst['target'] = sl_ren.get(cst['target']) if key == 'path' else rn.get(cst['target'], cst['target'])
            d.setdefault(key, []).append(cst)
    skins = d.setdefault('skins', [])
    for sk in bg.get('skins', []):
        dst = next((x for x in skins if x.get('name') == sk.get('name')), None)
        if dst is None:
            dst = next((x for x in skins if x.get('name') == 'default'), None)
        if dst is None:
            dst = {'name': 'default', 'attachments': {}}
            skins.insert(0, dst)
        for sn, atts in (sk.get('attachments') or {}).items():
            for an, att in atts.items():
                t = att.get('type', 'region')
                if t in ('region', 'mesh', 'linkedmesh'):
                    att['path'] = P + attachment_region(att, an)
                if t == 'clipping' and att.get('end'):
                    att['end'] = sl_ren.get(att['end'], att['end'])
                _weighted_offset(att, n_main)
            dst.setdefault('attachments', {})[sl_ren[sn]] = atts
    banims = bg.get('animations', {})
    tl_bone = lambda m: {rn.get(k, P + k): v for k, v in m.items()}  # noqa: E731
    n_added = 0
    for n, an in list(d.get('animations', {}).items()):
        if not n.startswith('10_extra'):
            continue
        ba = banims.get(src_of.get(n) or '') or {}
        an = d['animations'][n] = _jcopy(an)
        if ba.get('bones'):
            an.setdefault('bones', {}).update(tl_bone(ba['bones']))
        if ba.get('slots'):
            an.setdefault('slots', {}).update({sl_ren[k]: v for k, v in ba['slots'].items() if k in sl_ren})
        for key in ('ik', 'transform', 'path', 'physics'):
            if ba.get(key):
                an.setdefault(key, {}).update({P + k: v for k, v in ba[key].items()})
        for skn, slots in (ba.get('attachments') or {}).items():
            dst = an.setdefault('attachments', {}).setdefault(skn if skn in {x.get('name') for x in skins} else 'default', {})
            for sn, v in slots.items():
                if sn in sl_ren:
                    dst[sl_ren[sn]] = dict(v)
        # 背景动作没管的插槽：从动作开头就显示初始的图
        st = an.setdefault('slots', {})
        for sn, att in setup_att.items():
            if 'attachment' not in st.get(sn, {}):
                st.setdefault(sn, {})['attachment'] = [{'time': 0, 'name': att}]
        n_added += 1
    return len(bg.get('slots', [])) if n_added else 0


def merge_bg_page(img, atlas_text, bg_img, bg_atlas, max_h=8192):
    """背景骨骼的贴图拼到人物贴图下面，背景图集的区域（名字加 BG_PREFIX）换算进人物图集的坐标系。
    返回 (新贴图, 新图集文本)。两边图集坐标都不一定等于贴图像素（按各自 size 换算）。"""
    from PIL import Image
    W1, H1 = img.size
    lines = atlas_text.replace('\r\n', '\n').rstrip('\n').split('\n')
    new_fmt = any(ln.startswith('bounds:') for ln in lines)
    blines = bg_atlas.replace('\r\n', '\n').split('\n')
    # 背景图集（一代是 3.8 的旧写法）：页尺寸 + 各区域
    bWa = bHa = None
    regions, cur = [], None
    for ln in blines:
        st = ln.strip()
        if not st:
            continue
        if ':' not in st:
            if st.endswith('.png'):
                continue
            cur = {'name': st}
            regions.append(cur)
            continue
        k, v = (x.strip() for x in st.split(':', 1))
        if cur is None:
            if k == 'size':
                bWa, bHa = (float(x) for x in v.split(','))
            continue
        cur[k] = v
    bW, bH = bg_img.size
    bWa, bHa = bWa or bW, bHa or bH
    k = min(1.0, W1 / bW)
    if H1 < max_h - 64 and H1 + 2 + bH * k > max_h:
        k = min(k, (max_h - H1 - 4) / bH)
    pw, ph = max(1, round(bW * k)), max(1, round(bH * k))
    newH = H1 + 2 + ph
    newH += -newH % 4
    canvas = Image.new('RGBA', (W1, newH), (0, 0, 0, 0))
    canvas.paste(_rgba(img), (0, 0))
    canvas.paste(bg_img.resize((pw, ph), Image.LANCZOS) if (pw, ph) != (bW, bH) else bg_img, (0, H1 + 2))
    ax, ay = 1.0, 1.0
    for i, ln in enumerate(lines):
        if ln.replace(' ', '').startswith('size:'):
            Wa, Ha = (float(v) for v in ln.split(':', 1)[1].split(','))
            ax, ay = Wa / W1, Ha / H1
            nh = round(newH * ay)
            lines[i] = f'size:{round(Wa)},{nh}' if new_fmt else f'size: {round(Wa)},{nh}'
            break
    fx, fy = (bW / bWa) * k * ax, (bH / bHa) * k * ay          # 背景图集单位 → 人物图集单位
    for r in regions:
        if 'bounds' in r:
            x, y, w, h = (float(v) for v in r['bounds'].split(','))
        else:
            x, y = (float(v) for v in r.get('xy', '0,0').split(','))
            w, h = (float(v) for v in r.get('size', '0,0').split(','))
        if 'orig' in r:
            ow, oh = (float(v) for v in r['orig'].split(','))
        elif 'offsets' in r:
            ow, oh = (float(v) for v in r['offsets'].split(',')[2:4])
        else:
            ow, oh = w, h
        if 'offset' in r:
            offx, offy = (float(v) for v in r['offset'].split(','))
        elif 'offsets' in r:
            offx, offy = (float(v) for v in r['offsets'].split(',')[:2])
        else:
            offx = offy = 0.0
        rot = r.get('rotate', 'false')
        nx, ny = round(x * fx), round((H1 + 2) * ay + y * fy)
        nw, nh_ = max(1, round(w * fx)), max(1, round(h * fy))
        now, noh = max(1, round(ow * fx)), max(1, round(oh * fy))
        nox, noy = round(offx * fx), round(offy * fy)
        name = BG_PREFIX + r['name']
        if new_fmt:
            lines += [name, f'bounds:{nx},{ny},{nw},{nh_}']
            if (now, noh, nox, noy) != (nw, nh_, 0, 0):
                lines.append(f'offsets:{nox},{noy},{now},{noh}')
            if rot not in ('false', '0'):
                lines.append(f'rotate:{"90" if rot == "true" else rot}')
        else:
            lines += [name, f'  rotate: {rot}', f'  xy: {nx}, {ny}', f'  size: {nw}, {nh_}', f'  orig: {now}, {noh}',
                      f'  offset: {nox}, {noy}', f'  index: {r.get("index", "-1")}']
    return canvas, '\n'.join(lines) + '\n'



# ------------------------------------------------------------------ 一代专属进化粒子特效
# 一代豪华皮肤进化时同时生成 effect_skn_class_<id>_1..N（Unity 粒子：羽毛、闪光、光晕……），各自用启动延迟卡点。
# 打包时模拟 Unity 粒子烘焙成逐帧数据（tools/build_classic_pfx.py → data/classic_pfx.zip，坐标是一代骨骼单位），
# 替换时按人物摆放（缩放 s、平移 ox/oy）换算，用 graft_fx 加进二代进化动作（10_extra_*）。2026-12-01 用户：「粒子特效也加上」。
_CLASSIC_PFX = None


def _classic_pfx_zip():
    global _CLASSIC_PFX
    with _LAZY_LOCK:
        if _CLASSIC_PFX is None:
            import sys
            cands = [os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'classic_pfx.zip')]
            if getattr(sys, '_MEIPASS', None):
                cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_pfx.zip'))
            _CLASSIC_PFX = False
            for c in cands:
                if os.path.isfile(c):
                    try:
                        _CLASSIC_PFX = zipfile.ZipFile(c)
                        break
                    except Exception:
                        pass
    return _CLASSIC_PFX or None


def classic_pfx(leader, place, anim_names, cutin_box=None):
    """→ (fx dict, 贴图页 PIL 预乘) 或 None。place = (s, ox, oy)：一代骨骼坐标 → 摆放后的坐标。"""
    from PIL import Image
    z = _classic_pfx_zip()
    if not z:
        return None
    k = str(leader.get('id'))
    try:
        fx = json.loads(z.read(f'{k}.json'))
        page = Image.open(io.BytesIO(z.read(f'{k}.webp'))).convert('RGBA')
    except KeyError:
        return None
    if fx.get('cam_space'):
        if cutin_box:
            cx, cy, w_cutin = cutin_box
            s, ox, oy = w_cutin / 1024.0, cx, cy
        else:
            s, ox, oy = place
        for an in fx['anims'].values():
            for tr in an['tracks'].values():
                tr['m'] = [[m[0] * s, m[1] * s, m[2] * s, m[3] * s, m[4] * s + ox, m[5] * s + oy] for m in tr['m']]
        fx['alias'] = {n: 'evo' for n in anim_names if n.startswith('10_extra')}
        return fx, page
    if str((leader.get('battle') or {}).get('is_3D', '0')) == '1':
        return None              # 赛马娘：一代是 3D 模型，未按镜头投影的特效应跳过
    s, ox, oy = place
    for an in fx['anims'].values():
        for tr in an['tracks'].values():
            tr['m'] = [[m[0] * s, m[1] * s, m[2] * s, m[3] * s, m[4] * s + ox, m[5] * s + oy] for m in tr['m']]
    fx['alias'] = {n: 'evo' for n in anim_names if n.startswith('10_extra')}
    return fx, page


def _anim_duration(a):
    """JSON 动画里最大的时间点（秒）。循环代替递归、只往字典和列表里钻（2026-12-11 提速，结果不变）。"""
    best = 0.0
    stack = [a]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            t = x.get('time')
            if isinstance(t, (int, float)):
                f = float(t)
                if f > best:
                    best = f
            stack.extend(v for v in x.values() if isinstance(v, (dict, list)))
        elif isinstance(x, list):
            stack.extend(v for v in x if isinstance(v, (dict, list)))
    return best


def inject_wb_events(skel, wb_skel, zero_evo=False, evo_keys=None):
    """二代主战者的语音靠骨骼动画里的事件触发（动作播到某处发出 1_JP/dx_btl_<ID>_03_1_jpn，游戏再播 Wwise 语音）。
    一代骨骼里只有一代自己的 vo_* 事件，游戏不认，换成一代模型后表情、进化等全都没声音（2026-11-30 实测）。
    这里把目标皮肤二代骨骼里每个动作的语音事件（日语、英语各一个）原样搬进一代骨骼的同名动作：
    时间用一代这个动作原来语音事件的时间（和一代的口型对得上），没有就用二代的时间（不超过动作长度）；一代的 vo_* 事件去掉。
    wb_skel 是 4.2 二进制骨骼（读不出来就什么都不做）。返回搬进来的事件关键帧个数。
    evo_keys：双形态语音（evo_voice_keys，2026-12-08）。进化后版本动作（N_evol，进化 10_extra 除外）里编号在其中的语音事件
    改名成 …_NN_k_evol_jpn / _eng（游戏去掉 _jpn/_eng 后播 Play_dx_btl_<ID>_NN_k_evol，语音包里由 rewrite_voice_pck 加），
    进化前的动作还是原名。evo_keys 为空时和以前完全一样。"""
    from . import spine
    try:
        defs, per = spine.voice_events(wb_skel)
    except Exception:
        return 0
    used = {k['name'] for ks in per.values() for k in ks}
    if not used:
        return 0
    import copy
    n = 0
    anims = skel.get('animations') or {}
    # 几个二代动作常共用一代同一个动画对象（受伤 1～5 都借一代的受伤动画）：先记下一代语音事件的时间，再拆成各自一份
    t_old = {id(a): min((float(e.get('time', 0)) for e in a.get('events') or []), default=None) for a in anims.values()}
    seen = set()
    renamed = {}                              # {新事件名: 原事件名}（双形态语音）
    for an in list(anims):
        a = anims[an]
        t_cls = t_old.get(id(a))
        if id(a) in seen:
            a = anims[an] = _jcopy(a)
        seen.add(id(a))
        a.pop('events', None)
        # 进化后版本（N_evol，2026-12-08）播的是同一句二代语音：按原名找事件
        wb = per.get(an) or per.get(evolved_base(an) or '') or []
        if not wb:
            continue
        dur = _anim_duration(a)
        t0 = min(k['time'] for k in wb)
        evs = []
        # 双形态语音：进化后版本动作改播进化形态（新事件名，见函数说明）
        evol = bool(evo_keys) and not per.get(an) and evolved_base(an) is not None and not an.startswith('10_extra')
        for k in wb:
            t = (t_cls + (k['time'] - t0)) if t_cls is not None else k['time']      # 日/英两个事件之间的相对间隔保持
            if zero_evo and an.startswith('10_extra'):
                # 有专属进化音效：进化语音事件挪到动作开头（音效从进化一开始就响，台词在语音包里按原时间往后挪，见 evo_voice_delay）
                t = k['time'] - t0
            if dur:
                t = min(t, dur)
            name = k['name']
            m = re.search(r'_(\d{2}_\d+)(_jpn|_eng)?$', name) if evol else None
            if m and m.group(1) in evo_keys:
                name = name[:m.end(1)] + EVOLVED_SUFFIX + (m.group(2) or '')
                renamed[name] = k['name']
            e = {'time': round(max(t, 0.0), 4), 'name': name}
            if k.get('volume', 1.0) != 1.0:
                e['volume'] = k['volume']
            if k.get('balance', 0.0):
                e['balance'] = k['balance']
            evs.append(e)
        a['events'] = sorted(evs, key=lambda e: e['time'])
        n += len(evs)
    skel['events'] = {d['name']: {'int': d['int'], 'float': d['float'], 'string': d['string'] or '',
                                  **({'audio': d['audio'], 'volume': d.get('volume', 1.0), 'balance': d.get('balance', 0.0)}
                                     if d['audio'] is not None else {})}
                      for d in defs if d['name'] in used}
    for new, old in renamed.items():          # 改名后的事件定义照抄原事件的（只有名字不同）
        if old in skel['events']:
            skel['events'][new] = dict(skel['events'][old])
    return n


def texfit_flags(env):
    from . import texfit
    return texfit._flags(env)


# ------------------------------------------------------------------ 图片类资源
def _full_rect_sprite(tt):
    """把 Sprite 的网格换成覆盖整块区域的矩形（原来贴着人物轮廓的紧密网格会把新人物裁掉）。不支持返回 None。"""
    import struct
    from . import texfit
    rd = tt['m_RD']
    vd = rd['m_VertexData']
    chans = vd['m_Channels']
    if not chans or chans[0]['dimension'] < 2 or chans[0]['format'] != 0 or tt['m_SpriteAtlas']['m_PathID']:
        return None
    strides = {}
    for c in chans:
        if c['dimension']:
            size = texfit._VFMT_SIZE.get(c['format'])
            if size is None:
                return None
            strides[c['stream']] = max(strides.get(c['stream'], 0), c['offset'] + size * c['dimension'])
    n = 4
    starts, pos = {}, 0
    for st in sorted(strides):
        pos = (pos + 15) // 16 * 16
        starts[st] = pos
        pos += strides[st] * n
    raw = bytearray(pos)
    ppu = tt['m_PixelsToUnits']
    r = tt['m_Rect']
    w, h = r['width'] / ppu, r['height'] / ppu
    px, py = tt['m_Pivot']['x'], tt['m_Pivot']['y']
    x0, x1, y0, y1 = -px * w, (1 - px) * w, -py * h, (1 - py) * h
    p = chans[0]
    for i, (x, y) in enumerate(((x0, y1), (x1, y1), (x0, y0), (x1, y0))):
        off = starts[p['stream']] + i * strides[p['stream']] + p['offset']
        struct.pack_into('<3f' if p['dimension'] >= 3 else '<2f', raw, off, *((x, y, 0.0) if p['dimension'] >= 3 else (x, y)))
    out = _jcopy(tt)
    ro = out['m_RD']
    ro['m_VertexData']['m_VertexCount'] = n
    ro['m_VertexData']['m_DataSize'] = bytes(raw) if isinstance(vd['m_DataSize'], (bytes, bytearray)) else list(raw)
    ib = struct.pack('<6H', 0, 1, 2, 2, 1, 3)
    ro['m_IndexBuffer'] = ib if isinstance(rd['m_IndexBuffer'], (bytes, bytearray)) else list(ib)
    sm = _jcopy(rd['m_SubMeshes'][0])
    sm.update(firstByte=0, indexCount=6, topology=0, baseVertex=0, firstVertex=0, vertexCount=n)
    if 'localAABB' in sm:
        sm['localAABB'] = {'m_Center': {'x': (x0 + x1) / 2, 'y': (y0 + y1) / 2, 'z': 0.0},
                           'm_Extent': {'x': (x1 - x0) / 2, 'y': (y1 - y0) / 2, 'z': 0.0}}
    ro['m_SubMeshes'] = [sm]
    ro['settingsRaw'] = rd['settingsRaw'] & ~0x40          # 网格类型：紧密 → 整块矩形
    tr = rd['textureRect']
    ro['textureRect'] = {**tr, 'x': r['x'], 'y': r['y'], 'width': r['width'], 'height': r['height']}
    ro['textureRectOffset'] = {'x': 0.0, 'y': 0.0}
    if 'm_PhysicsShape' in out:
        out['m_PhysicsShape'] = []
    return out


def paint_bundle(data_a, make_image, bits=0, scale=1.0):
    """make_image(纹理名, 宽, 高) → 直通透明度的 PIL RGBA 图（尺寸等于宽高）或 None（这张不换）。
    纹理尺寸、格式不变；用到这张纹理的紧密网格 Sprite 改成整块矩形。
    放不进原文件时的后备办法：scale < 1 贴图降分辨率（Sprite 区域按比例换算，游戏里显示大小不变）；
    bits > 0 每通道只留这么多位（会出现色带，最后才用）。"""
    import UnityPy
    from . import texfit
    env = UnityPy.load(data_a)
    by_tex = texfit._sprites_by_texture(env)
    todo = []
    for o in env.objects:
        if o.type.name != 'Texture2D':
            continue
        t = o.read()
        if getattr(make_image, 'needs_orig', False):
            img = make_image(t.m_Name, t.m_Width, t.m_Height, lambda t=t: t.image)
        else:
            img = make_image(t.m_Name, t.m_Width, t.m_Height)
        if img is None:
            continue
        img = img.convert('RGBA')
        if img.size != (t.m_Width, t.m_Height):
            img = img.resize((t.m_Width, t.m_Height))
        W, H = t.m_Width, t.m_Height
        w, h = W, H
        sprites = by_tex.get(o.path_id, [])
        if scale < 1 and sprites:
            w, h = max(4, round(W * scale / 4) * 4), max(4, round(H * scale / 4) * 4)
        for so in sprites:
            tt = so.read_typetree()
            if tt['m_RD']['settingsRaw'] & 0x40 and tt['m_RD']['m_VertexData']['m_VertexCount'] > 4:
                tt = _full_rect_sprite(tt) or tt
            if (w, h) != (W, H):
                sc = texfit._transplant_sprite(tt, tt, (W, H), (w, h), (W, H))
                if sc is None:
                    w, h = W, H              # 换算不了就不降分辨率
                else:
                    tt = sc
            so.save_typetree(tt)
        if (w, h) != (W, H):
            from PIL import Image as _I
            img = img.resize((w, h), _I.LANCZOS)
        if bits:
            img = texfit.posterize(img, bits)
        todo.append((t, img, False))
    if not todo:
        return None
    _set_textures(env, todo)
    return env.file.save(packer=texfit_flags(env))


def _alpha_box(img):
    bb = img.getchannel('A').point(lambda v: 255 if v > 24 else 0).getbbox()
    return bb or (0, 0, img.width, img.height)


CROP_MAX_PX = 36_000_000      # _crop 画布超过这么多像素先缩原图（约 144 MB RGBA）


def _crop(img, box, out_wh, fill=(0, 0, 0, 0)):
    """按 box（可超出原图）裁剪并缩放到 out_wh；大图（如入场立绘）自动防暗边并做温和保锐。"""
    from PIL import Image, ImageFilter
    bw, bh = box[2] - box[0], box[3] - box[1]
    if bw * bh > CROP_MAX_PX and bw > 2 * out_wh[0]:
        # 裁剪框特别大（位置调整缩小到 0.3 倍时框会放大 3 倍多，高清立绘能到上万像素见方、画布几百 MB）：
        # 先把原图缩到「框 = 输出 2 倍宽」再裁。平常的框达不到这个大小，结果和以前一样
        z = 2 * out_wh[0] / bw
        img = img.resize((max(1, round(img.width * z)), max(1, round(img.height * z))), Image.LANCZOS)
        box = [v * z for v in box]
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    canvas = Image.new('RGBA', (x1 - x0, y1 - y0), fill)
    canvas.paste(img, (-x0, -y0))            # 背景全透明，直接复制像素（带透明度）
    if max(out_wh) >= 512 and fill == (0, 0, 0, 0):
        # 先缩小再扩色（2026-12-10 提速：以前在裁剪框原尺寸——常有几千像素见方——上做 3 轮模糊扩色再缩小，每张 1 秒多）。
        # Pillow 缩放 RGBA 时会先预乘透明度，边缘本来就不会混出黑边；扩色只是让透明区有合理的颜色
        # （游戏里贴图过滤、压缩块不混黑），在缩小后的图上做就够了，像素少几十倍。
        small = canvas.convert('RGBA').resize(out_wh, Image.LANCZOS)
        rgb = _bleed_rgb(small, radii=(1, 2, 4))
        rgb = rgb.filter(ImageFilter.UnsharpMask(radius=0.8, percent=35, threshold=2))
        r, g, b = rgb.split()
        return Image.merge('RGBA', (r, g, b, small.getchannel('A')))
    return canvas.resize(out_wh, Image.LANCZOS)


def portrait_crop(base, out_wh, head_ratio, top_pad=0.06, cx_bias=0.0, adjust=None, layout='vs'):
    """从一代全身立绘（透明背景）裁人物上半身：头顶留 top_pad，画面高度 = 人物高 × head_ratio。
    Q 版、小动物（乌萨奇等）人物矮、头占比大，裁上半身只剩耳朵或半张脸：整只放进画面（上下各留一点边）。
    adjust：「位置调整」的值；没有脸框可用，按画面中心、一个头高 = 正常主战者在这张图里的头高（FACE_LAYOUT[layout]）算。"""
    x0, y0, x1, y1 = _alpha_box(base)
    bh = y1 - y0
    ow, oh = out_wh
    if bh < FULL_FIGURE * base.height / 1024:
        h = bh * (1 + 2 * top_pad)
        w = h * ow / oh
        if w < (x1 - x0) * 1.04:                  # 横向也要放得下（竖长的图）
            w = (x1 - x0) * 1.04
            h = w * oh / ow
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    else:
        h = bh * head_ratio
        w = h * ow / oh
        cx = (x0 + x1) / 2 + cx_bias * w
        top = y0 - h * top_pad
        box = (cx - w / 2, top, cx + w / 2, top + h)
    if adjust:
        box = adjust_box(box, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                         (box[3] - box[1]) * FACE_LAYOUT[layout][2] * FACE_HEAD[2], adjust)
    return _crop(base, box, out_wh)


def cover(img, out_wh):
    """等比缩放铺满 out_wh，居中裁掉多余部分。"""
    from PIL import Image
    ow, oh = out_wh
    s = max(ow / img.width, oh / img.height)
    im = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    l, t = (im.width - ow) // 2, (im.height - oh) // 2
    return im.crop((l, t, l + ow, t + oh))


def contain(img, out_wh):
    """等比缩放放进 out_wh，四周透明。"""
    from PIL import Image
    ow, oh = out_wh
    s = min(ow / img.width, oh / img.height)
    im = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    c = Image.new('RGBA', out_wh, (0, 0, 0, 0))
    c.alpha_composite(im, ((ow - im.width) // 2, (oh - im.height) // 2))
    return c


def image_for(asset_name, leader, pack, vs_adjust=None, class_adjust=None):
    """二代某个图片资源该画什么：返回 make_image 函数（给 paint_bundle 用），不认识的资源返回 None。
    vs_adjust：「位置调整」里入场立绘那套值，只用于 LeaderSkinVs / LeaderSkinVsLow（低画质对战开场、卡组详情的立绘图）。
    class_adjust：「位置调整」里战斗头像框那套值，只用于 LeaderSkinLow（低画质时对战里的主战者静态图，2026-12-17）。"""
    f = leader['files']
    get = lambda k: pack.image(f[k]) if k in f else None  # noqa: E731
    n = asset_name

    def maker(fn):
        def mk(tex, w, h):
            try:
                return fn(w, h)
            except Exception:
                return None
        return mk
    def by_face(kind, head_ratio, top_pad=0.06, adjust=None):
        """按脸定位裁全身立绘；Q 版、找不到脸的，用以前按人物高度裁的办法。"""
        def fn(w, h):
            base = get('base')
            face = None if is_chibi(leader, pack) else leader_face(leader, pack)
            if not face:
                return portrait_crop(base, (w, h), head_ratio, top_pad, adjust=adjust,
                                     layout=kind if kind in ('vs', 'low') else 'vs')
            if kind == 'deck':
                return deck_char(base, face, (w, h))
            return face_crop(base, face, (w, h), FACE_LAYOUT[kind], adjust=adjust)
        return fn
    if '/LeaderSkinLow/' in n:                         # 战斗低配模式的静态立绘（胸像）
        # 低画质时对战里显示这张图而不是骨骼：跟着「位置调整」的战斗头像框那套值走（2026-12-17 用户：「游戏内实际情况
        # 跟功能里面调整完的位置不一样」——以前只调了骨骼，低画质下调了等于没调）。没调过的输出逐像素和以前一样
        return maker(by_face('low', 0.55, adjust=norm_adjust(class_adjust)))
    if '/LeaderSkinVs' in n:                           # 低画质对战开场（VsLow）、卡组详情的立绘图（近景）
        return maker(by_face('vs', 0.56, adjust=norm_adjust(vs_adjust)))
    if '/utx_pict_leader_' in n:                       # 职业/主战者选择的大立绘
        return maker(by_face('pict', 0.75, 0.03))
    if n.endswith('_char') and '/Deck/' in n:          # 卡组横幅里的人物
        return maker(by_face('deck', 0.36, 0.03))
    if '/utx_btn_class_leader_' in n or '/utx_btn_vs_leader_' in n:
        return maker(lambda w, h: get('head').resize((w, h)))
    if '/utx_btn_leader_skin_' in n:
        return maker(lambda w, h: contain(get('profile') or get('head'), (w, h)))
    if '/LeaderSkinThumbnail/' in n or '/LeaderSkinHologram/' in n or '/ShopLeaderSkinThumbnail/' in n:
        return maker(lambda w, h: cover(get('profile') or get('head'), (w, h)))
    if n.startswith('Card/Header/log_leader_'):
        return maker(lambda w, h: cover(get('log'), (w, h)) if 'log' in f else None)
    if '/HeroEmblem/' in n:                            # 自走棋的玩家头像（圆形大头）
        return maker(by_face('emblem', 0.3, 0.05))
    return None


# ------------------------------------------------------------------ 主战者选择界面的边框（2026-12-08）
# 用户：「在选择主战者界面，如果替换后的主战者有自己的专属边框用专属的，没有的就用游戏默认边框」。
# 游戏（View.dll BtnLeaderSkinChoice.GetSprite / DeckEditUtil.GetLeaderSkinPath）选主战者、换皮肤列表直接显示
# UI/ClassChar/utx_btn_leader_skin_{id}（580×580 圆章）和 utx_btn_class_leader_{id}（200×200 方形头像），
# 边框是画在这两张图里的，不按 SkinType 另加：豪华/专属边框皮肤的圆章画的是它的战斗边框（≈战斗边框 ×1.02，
# 中心 (290,291)），普通皮肤是同一个金色盾形默认框；方形头像所有二代皮肤都是同一个细金框。
# 一代主战者以前圆章只画了人物（没有边框）、方形头像用一代自带的一代框。现在：
#   圆章：对战里显示一代边框（挂上边框槽位）→ 画同一张一代边框；否则 → 二代默认盾形框（从游戏里普通皮肤的圆章求出来）
#   方形头像：二代没有专属方形框，一律用二代默认细金框
UI_FRAME_VER = 'uiframe-1'          # 这两种图的画法变了改这里（进生成缓存键）
MEDAL_FRAME_SCALE = 1.02            # 圆章里的边框 ≈ 战斗边框（500×480）× 1.02，中心 (290, 291)（量了 15 个专属边框皮肤）
MEDAL_FRAME_CENTER = (290 / 580, 291 / 580)


def ui_frame_template(images):
    """从多张同尺寸、同一个默认边框的二代图（普通皮肤的圆章 / 方形头像）求出边框层：
    逐像素取中位数，各图之间几乎不变的像素就是边框（人物和背景每张都不一样）。
    返回 (边框 RGBA, 外形 L)；外形 = 整个图标的不透明范围（窗口 + 边框）。图太少返回 None。"""
    import numpy as np
    from PIL import Image
    ims = [im.convert('RGBA') for im in images if im is not None]
    if len(ims) < 5:
        return None
    size = max({im.size for im in ims}, key=lambda s: sum(1 for im in ims if im.size == s))
    arr = np.stack([np.asarray(im, np.float32) for im in ims if im.size == size])
    if len(arr) < 5:
        return None
    med = np.median(arr, axis=0)
    dev = np.median(np.abs(arr - med), axis=0)[..., :3].max(-1)
    w = np.clip((24.0 - dev) / 16.0, 0.0, 1.0) * (med[..., 3] / 255.0)       # 软过渡，边框和人物交界不生硬
    frame = med.copy()
    frame[..., 3] = 255.0 * w
    if (w > 0.5).sum() < 0.01 * w.size:
        return None                                       # 没找到共同的边框（游戏改版了？）→ 按旧画法
    return (Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8), 'RGBA'),
            Image.fromarray(np.clip(med[..., 3], 0, 255).astype(np.uint8), 'L'))


def _medal_bg(head, size):
    """圆章背景：取一代头像（自带背景）上面两个角的颜色做径向渐变（中间亮、四周暗），跟二代圆章的底色风格接近。"""
    import numpy as np
    from PIL import Image
    a = np.asarray(head.convert('RGB'), np.float32)
    H, W = a.shape[:2]
    m, p = max(1, int(W * 0.08)), max(2, int(W * 0.16))
    col = np.median(np.concatenate([a[m:m + p, m:m + p].reshape(-1, 3),
                                    a[m:m + p, W - m - p:W - m].reshape(-1, 3)]), axis=0)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    r = np.hypot(xx - size * 0.5, yy - size * 0.42) / (size * 0.62)
    k = np.clip(1.25 - 0.65 * r, 0.45, 1.25)[..., None]
    return Image.fromarray(np.clip(col * k, 0, 255).astype(np.uint8), 'RGB').convert('RGBA')


MEDAL_FACE = (0.5, 0.36, 0.2)       # 圆章里脸框的位置/大小（照二代圆章：脸在中间偏上，露出上半身）


def medal_maker(leader, pack, fk=None, template=None):
    """一代主战者的选择界面圆章（utx_btn_leader_skin_*）画笔：人物 + 边框。
    fk：一代边框键（frame_key 的结果，对战里也挂这套一代边框时给）→ 画 data/classic_frames.zip 里同一张边框；
    否则用 template（二代默认盾形框，ui_frame_template 的结果，或返回它的函数）。两样都拿不到返回 None（按旧画法）。"""
    f = leader['files']

    def mk(tex, w, h):
        import numpy as np
        from PIL import Image
        try:
            S = 580
            if fk:
                fr_im = _read_frame_asset(f'leader/{fk}.png') or _read_frame_asset('leader/default.png')
                mask = _read_frame_asset('mask.png')
                if fr_im is None or mask is None:
                    return None
                s = MEDAL_FRAME_SCALE
                fw, fh = round(fr_im.width * s), round(fr_im.height * s)
                x0, y0 = round(S * MEDAL_FRAME_CENTER[0] - fw / 2), round(S * MEDAL_FRAME_CENTER[1] - fh / 2)
                frame = Image.new('RGBA', (S, S), (0, 0, 0, 0))
                frame.paste(fr_im.resize((fw, fh), Image.LANCZOS), (x0, y0))
                shape = Image.new('L', (S, S), 0)
                shape.paste(mask.getchannel('A').resize((fw, fh), Image.LANCZOS), (x0, y0))
                shape = Image.fromarray(np.maximum(np.asarray(shape), np.asarray(frame.getchannel('A'))), 'L')
            else:
                tpl = template() if callable(template) else template
                if not tpl:
                    return None
                frame, shape = tpl
                if frame.size != (S, S):
                    frame, shape = frame.resize((S, S), Image.LANCZOS), shape.resize((S, S), Image.LANCZOS)
            head = pack.image(f['head']) if 'head' in f else None
            art = _medal_bg(head, S) if head is not None else Image.new('RGBA', (S, S), (40, 40, 40, 255))
            if 'base' in f:
                base = pack.image(f['base'])
                face = None if is_chibi(leader, pack) else leader_face(leader, pack)
                fig = face_crop(base, face, (S, S), MEDAL_FACE) if face else portrait_crop(base, (S, S), 0.75, 0.03)
            else:
                fig = contain(pack.image(f['profile']) if 'profile' in f else head, (S, S))
            art.alpha_composite(fig.convert('RGBA'))
            a = np.asarray(art).copy()
            a[..., 3] = (a[..., 3].astype(np.float32) * np.asarray(shape, np.float32) / 255.0).astype(np.uint8)
            out = Image.fromarray(a, 'RGBA')
            out.alpha_composite(frame)
            return out if (w, h) == (S, S) else out.resize((w, h), Image.LANCZOS)
        except Exception:
            return None
    return mk


def class_icon_maker(leader, pack, template):
    """一代主战者的方形头像（utx_btn_class_leader_*）画笔：一代头像去掉一代自带的框，套二代默认细金框。
    template：ui_frame_template 的结果（或返回它的函数）；拿不到返回 None（按旧画法，保留一代框）。"""
    f = leader['files']

    def mk(tex, w, h):
        import numpy as np
        from PIL import Image
        try:
            tpl = template() if callable(template) else template
            if not tpl or 'head' not in f:
                return None
            frame, shape = tpl
            S = frame.size
            head = pack.image(f['head'])
            ins = round(head.width * 0.085)            # 一代头像四周的一代框（缺角处最宽约 22/256）
            inner = head.crop((ins, ins, head.width - ins, head.height - ins))
            bb = shape.point(lambda v: 255 if v > 128 else 0).getbbox() or (0, 0) + S
            art = Image.new('RGBA', S, (0, 0, 0, 0))
            art.paste(cover(inner, (bb[2] - bb[0], bb[3] - bb[1])), bb[:2])
            a = np.asarray(art).copy()
            a[..., 3] = (a[..., 3].astype(np.float32) * np.asarray(shape, np.float32) / 255.0).astype(np.uint8)
            out = Image.fromarray(a, 'RGBA')
            out.alpha_composite(frame)
            return out if out.size == (w, h) else out.resize((w, h), Image.LANCZOS)
        except Exception:
            return None
    return mk


# ------------------------------------------------------------------ 一代主战者战斗边框 & 进化点边框
# 从一代资源提取并重绘贴合二代圆形轮廓的边框包（tools/build_classic_frames.py → data/classic_frames.zip）
CLASSIC_FRAME_KEYS = frozenset({
    '3301', '3302', '3303', '3304', '3306', '3307', '3315', '3328',
    '3901', '3903', '3904', '3905', '3906', '3912', '3917', '3918',
    '4002', '4201', '4413', '4601', '4602', '4603', '4604', '4606',
    '4607', '4608', '4615',
})
# 赛马娘（3601..3608, 3617）：已切纯 3D 高清序列帧并补齐黄金船 10 表情与道具修复，放开全部赛马娘可选
UMA_IDS = frozenset({'3601', '3602', '3603', '3604', '3605', '3606', '3607', '3608', '3617'})
EXCLUDED_IDS = frozenset()
_FRAME_ZIP_LOCK = None


def frame_key(cid: str) -> str:
    """一代主战者编号 → 边框资源键（专用边框 / 赛马娘 uma / 三丽鸥 sn / 通用框 default）。
    附加边框包（classic_frames_add.zip）里有 leader/<编号>.png 的也算专用边框。"""
    cid = str(cid or '')
    if cid in CLASSIC_FRAME_KEYS or cid in _add_frame_keys():
        return cid
    if cid.startswith('36'):
        return 'uma'
    if cid.startswith('43'):
        return 'sn'
    return 'default'


def _classic_frames_zip():
    """查找随工具打包的一代边框包 data/classic_frames.zip；没有时返回 None。"""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, 'data', 'classic_frames.zip')]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', 'classic_frames.zip'))
    return next((p for p in cands if os.path.isfile(p)), None)


# 附加一代边框（2026-12-13 用户给的「路西法1530_进化与主战边框资源包」）：classic_frames.zip 是外壳自带的大文件，
# 更新包只记校验值、改了它旧外壳就得重下安装包；新加的边框放这个小包，随更新包下发。读边框时先查它、再查 classic_frames.zip。
# 结构和 classic_frames.zip 一样（leader/<编号>.png 500×480 主战圆环），另可带 evo/<编号>_active.png、
# evo/<编号>_super_active.png：自己画好的进化点/超进化点外圈层（中间镂空，叠在游戏原来的光球上，见 _overlay_evo_bezel）。
FRAMES_ADD = 'classic_frames_add.zip'
# 自带外圈在「不能进化」时：新颜色 = 0.576×原色 + 0.224×灰度（调暗加部分去色；照资源包作者给的成品拟合，普通和超进化一样，误差 0.25）
EVO_DIM_KEEP, EVO_DIM_GRAY = 0.576, 0.224
_ADD_KEYS = None


def _frames_add_zip():
    """附加一代边框包 data/classic_frames_add.zip；没有时返回 None。"""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, 'data', FRAMES_ADD)]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', FRAMES_ADD))
    return next((p for p in cands if os.path.isfile(p)), None)


def _add_frame_keys():
    """附加边框包里有主战圆环的一代编号（集合；读一次缓存）。"""
    global _ADD_KEYS
    if _ADD_KEYS is None:
        import zipfile
        keys = set()
        zp = _frames_add_zip()
        if zp:
            try:
                with zipfile.ZipFile(zp) as zf:
                    for n in zf.namelist():
                        m = re.match(r'^leader/(\w+)\.png$', n)
                        if m:
                            keys.add(m.group(1))
            except Exception:
                pass
        _ADD_KEYS = frozenset(keys)
    return _ADD_KEYS


def frame_sig(cid) -> str:
    """一代主战者用到的附加边框的指纹（进生成缓存键：附加边框换了图，已经替换过的也会重画）；
    不用附加边框时返回 ''（键和以前一样，旧缓存照用）。"""
    import hashlib
    import zipfile
    fk = frame_key(cid)
    if fk not in _add_frame_keys():
        return ''
    h = hashlib.sha1()
    try:
        with zipfile.ZipFile(_frames_add_zip()) as zf:
            names = set(zf.namelist())
            for n in (f'leader/{fk}.png', f'evo/{fk}_active.png', f'evo/{fk}_super_active.png'):
                if n in names:
                    h.update(n.encode() + b'\0' + zf.read(n))
    except Exception:
        return ''
    return 'fadd:' + h.hexdigest()[:12]


def _read_frame_asset(subpath: str):
    """从附加边框包或 classic_frames.zip 读出一张 RGBA Image（附加包优先）；都没有返回 None。"""
    import io
    import threading
    import zipfile
    from PIL import Image
    global _FRAME_ZIP_LOCK
    if _FRAME_ZIP_LOCK is None:
        _FRAME_ZIP_LOCK = threading.Lock()
    for zp in (_frames_add_zip(), _classic_frames_zip()):
        if not zp:
            continue
        with _FRAME_ZIP_LOCK:
            try:
                with zipfile.ZipFile(zp, 'r') as zf:
                    if subpath not in zf.namelist():
                        continue
                    return Image.open(io.BytesIO(zf.read(subpath))).convert('RGBA')
            except Exception:
                continue
    return None


def _bilinear_rgba(arr, sx, sy):
    import numpy as np
    h, w = arr.shape[:2]
    valid = (sx >= 0) & (sx <= w - 1) & (sy >= 0) & (sy <= h - 1)
    sx_c = np.clip(sx, 0, w - 1)
    sy_c = np.clip(sy, 0, h - 1)
    x0 = np.floor(sx_c).astype(np.int32)
    y0 = np.floor(sy_c).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    wx = (sx_c - x0)[..., None]
    wy = (sy_c - y0)[..., None]
    af = arr.astype(np.float32)
    rgb = af[..., :3] * (af[..., 3:4] / 255.0)
    pre = np.concatenate([rgb, af[..., 3:4]], axis=-1)
    c = (pre[y0, x0] * (1 - wx) * (1 - wy) +
         pre[y0, x1] * wx * (1 - wy) +
         pre[y1, x0] * (1 - wx) * wy +
         pre[y1, x1] * wx * wy)
    c[~valid] = 0.0
    out = np.zeros_like(c)
    a = c[..., 3:4]
    out[..., :3] = np.where(a > 1e-3, c[..., :3] / (np.maximum(a, 1e-3) / 255.0), 0.0)
    out[..., 3:4] = a
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def _wrap_evo_bezel(frame_im, orig_im, is_super: bool, dim: bool):
    """用同一张重绘后的一代圆形主战者边框（500x480）包住二代进化点/超进化点中央光球。"""
    import numpy as np
    from PIL import Image
    w, h = orig_im.size
    orb = np.array(orig_im.convert('RGBA'), dtype=np.uint8)
    cx, cy = w * 0.5, h * 0.5
    if is_super:
        r_orb = h * (42.0 / 136.0)
        r_out = h * (63.0 / 136.0)
    else:
        r_orb = min(w, h) * (35.0 / 116.0)
        r_out = min(w, h) * (53.5 / 116.0)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.hypot(xx - cx, yy - cy)
    orb_mask = np.clip((r_orb + 2.5 - dist) / 3.0, 0.0, 1.0)
    orb[..., 3] = np.round(orb[..., 3].astype(np.float32) * orb_mask).astype(np.uint8)

    fr = np.array(frame_im.convert('RGBA'), dtype=np.uint8)
    theta = np.arctan2(yy - cy, xx - cx)
    r_sv2_in = (206.0 * 195.0) / np.sqrt((195.0 * np.cos(theta)) ** 2 + (206.0 * np.sin(theta)) ** 2)
    t_band = (dist - (r_orb - 1.5)) / max(8.0, (r_out - (r_orb - 1.5)))
    r_f = r_sv2_in + t_band * 40.0
    sx = 250.0 + r_f * np.cos(theta)
    sy = 240.0 + r_f * np.sin(theta)
    bez = _bilinear_rgba(fr, sx, sy)
    bez_mask = np.clip((dist - (r_orb - 3.0)) / 2.5, 0.0, 1.0)
    bez[..., 3] = np.round(bez[..., 3].astype(np.float32) * bez_mask).astype(np.uint8)
    if dim:
        bez[..., :3] = np.round(bez[..., :3].astype(np.float32) * 0.62).astype(np.uint8)
    return Image.alpha_composite(Image.fromarray(orb, 'RGBA'), Image.fromarray(bez, 'RGBA'))


def _overlay_evo_bezel(layer_im, orig_im, is_super: bool, dim: bool):
    """附加边框包里自己画好的进化点/超进化点外圈层（中间镂空）叠在二代原来的中央光球上。
    光球的取法和 _wrap_evo_bezel 一样（原图在光球半径 +2.5 内保留、往外羽化）；「不能进化」用游戏原来那张灰光球，
    外圈按 EVO_DIM_KEEP/EVO_DIM_GRAY 调暗去色。资源包作者给的成品就是这样合成的（可用状态外圈逐像素一致）。"""
    import numpy as np
    from PIL import Image
    w, h = orig_im.size
    orb = np.array(orig_im.convert('RGBA'), dtype=np.uint8)
    r_orb = h * (42.0 / 136.0) if is_super else min(w, h) * (35.0 / 116.0)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.hypot(xx - w * 0.5, yy - h * 0.5)
    orb[..., 3] = np.round(orb[..., 3].astype(np.float32) * np.clip((r_orb + 2.5 - dist) / 3.0, 0.0, 1.0)).astype(np.uint8)
    lay = layer_im.convert('RGBA')
    if lay.size != (w, h):
        lay = lay.resize((w, h), Image.LANCZOS)
    lay = np.array(lay, dtype=np.uint8)
    if dim:
        rgb = lay[..., :3].astype(np.float32)
        gray = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
        lay[..., :3] = np.clip(np.round(rgb * EVO_DIM_KEEP + gray[..., None] * EVO_DIM_GRAY), 0, 255).astype(np.uint8)
    return Image.alpha_composite(Image.fromarray(orb, 'RGBA'), Image.fromarray(lay, 'RGBA'))


def frame_image_for(asset_name: str, cid: str):
    """为一代主战者的战斗边框、遮罩、进化点/超进化点框及法线贴图生成替换画笔；未启用边框包或无关资源返回 None。"""
    if not _classic_frames_zip():
        return None
    fk = frame_key(cid)
    n = asset_name
    if n.endswith('_nm') and n.startswith('UI/LeaderSkinFrame/utx_base_btl_'):
        def mk_nm(tex, w, h):
            from PIL import Image
            return Image.new('RGBA', (w, h), (255, 128, 128, 128))
        return mk_nm
    if re.match(r'^UI/LeaderSkinFrame/utx_base_btl_leader_\d+$', n):
        def mk_leader(tex, w, h):
            from PIL import Image
            im = _read_frame_asset(f'leader/{fk}.png') or _read_frame_asset('leader/default.png')
            return im.resize((w, h), Image.Resampling.LANCZOS) if im else None
        return mk_leader
    if re.match(r'^Battle/Textures/LeaderSkin/Mask/utx_encampment_mask_\d+$', n):
        def mk_mask(tex, w, h):
            from PIL import Image
            im = _read_frame_asset('mask.png')
            return im.resize((w, h), Image.Resampling.LANCZOS) if im else None
        return mk_mask
    m = re.match(r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_\d+_(super_)?(active|disable)$', n)
    if m:
        is_super = bool(m.group(1))
        dim = m.group(2) == 'disable'

        def mk_evo(tex, w, h, orig_fn=None):
            if orig_fn is None:
                return None
            # 附加边框包里有自己画的外圈（如路西法 1530 的黄刀/红十字剑）就用它，没有就拿主战圆环绕一圈
            lay = _read_frame_asset(f'evo/{fk}_{"super_" if is_super else ""}active.png')
            if lay is not None:
                return _overlay_evo_bezel(lay, orig_fn(), is_super, dim)
            im = _read_frame_asset(f'leader/{fk}.png') or _read_frame_asset('leader/default.png')
            if not im:
                return None
            return _wrap_evo_bezel(im, orig_fn(), is_super, dim)
        mk_evo.needs_orig = True
        return mk_evo
    return None


# ------------------------------------------------------------------ 语音
# 二代对战语音包 dx_btl_<id> 的事件（Play_dx_btl_<id>_NN_k）→ 一代台词表的表情编号（emotion_id），按顺序取第一个有语音的。
# 一代：1 打招呼 2 感谢 3 道歉 4 称赞 5 惊讶 6 困惑 8 挑衅 12~14 对战中台词 15 败北 16 投降 17~19 进化 20~24 受伤 25~27 其它
VOICE_MAP = {
    '01_1': [20], '01_2': [21, 20], '01_3': [22, 20], '01_4': [23, 21], '01_5': [24, 22],
    '02_1': [15], '02_2': [16, 15],
    # 称赞（05）↔ 一代 3 号「謝罪」、道歉（06）↔ 一代 4 号「賞賛」：照游戏官方的怀旧皮肤（100001 烈焰·琉璃、100002 叮当天使、
    # 100003 路西法、100012 巴巴洛丝都是一代原声），它们的 05_1/06_1 语音时长分别等于一代 3、4 号，ET_good/ET_sorry 字幕也是一代 3、4 号
    # 的台词。以前按名字对成 05→4、06→3，放在怀旧皮肤上时字幕和官方对调；游戏主数据被换回官方时字幕和语音也对不上
    # （2026-12-08 用户：「巴巴洛丝主战者语音字幕不对」）。动作（anim_source）也按这里取，三样一起换
    '03_1': [1], '04_1': [2], '05_1': [3], '06_1': [4], '07_1': [5], '08_1': [6], '09_1': [8],
    '10_1': [17], '10_2': [18, 17], '10_3': [19, 17],
    # 胜利（11_result_win）：一代的胜利台词没写进台词表（没有文字），是 14 号语音（用户确认巴巴洛丝的胜利台词是「真不愧是我」；
    # 圣辉女剑士 3917 的写法「普通:进化」里 14 号和败北/投降一样两种形态都有，12、13 号只有普通形态 → 14 号是进化后也会说的胜利）。
    # 以前对到 25（待机闲聊）/ 4（称赞对手）都不对。没有 14 号退到第三句进化台词。2026-12-01
    '11_1': [14, 19, 8], '12_1': [12], '13_1': [13], '14_1': [14],
}

# 双形态语音（2026-12-08 用户：「圣辉的女剑士应该是双形态语音，切换立绘后是使用另一个版本的语音」）。
# 一代台词表里把语音写成「普通:进化」两种形态的（voice_id = 3917_000_001:3917_000_001_evo），全部 281 位里只有 3917 圣辉女剑士：
# 打招呼、感谢、道歉、称赞、惊讶、困惑、挑衅、14 号胜利、败北、投降败北这 10 句有进化形态（进化 1～3 本来就只有进化形态）。
# 数据包当时只收了普通形态，进化形态的 10 段 acb 放在随工具分发的 data/classic_evo_voice.zip
# （tools/build_classic_pack.py --evo-voice 从一代导出包里取，index.json 记着每段对应的一代 voice_id，和台词表对得上才用）。
# 游戏怎么播语音（反编译 View.bytes / Application.bytes，只读）：LeaderSkinSpineObject.OnAnimationEvent 取 Spine 事件名按 '/'
# 分开的最后一段、去掉 _jpn/_eng，PlayVoice 拼成 "Play_" + 名字 → BattleSoundHelper.Play → Wizard2AudioManager.Play 里
# AudioManager.GetIDFromString(名字) 算出 Wwise ID 直接播（语音组 2 不走任何名单，也不按编号重拼）。
# 所以：语音包银行里加新事件 Play_dx_btl_<ID>_NN_k_evol（复制出新的动作和声音对象，声音挂在原声音同一个混音器下，媒体换成进化形态），
# 进化后版本动作（*_evol，见 add_evolved_variants）里的语音事件改名成 1_JP/dx_btl_<ID>_NN_k_evol_jpn（inject_wb_events）。
# 字幕：BattleEmoteNotification.GetEmoteText 按表情类型拼 ET_<类型>_<皮肤ID> 查文字，和进化与否无关。hotfix 的 OnEmote 补丁
# 进化后把皮肤 ID 加上 ZEVO_LABEL_OFFSET 再查，core._classic_evo_labels 写那组标签（进化形态文字用 evo_texts）。
EVO_VOICE_ZIP = 'classic_evo_voice.zip'
_EVO_VOICE_INDEX = None


def _classic_evo_voice_zip():
    """随工具分发的 data/classic_evo_voice.zip（双形态语音的进化形态）；没有时返回 None。"""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, 'data', EVO_VOICE_ZIP)]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', EVO_VOICE_ZIP))
    return next((p for p in cands if os.path.isfile(p)), None)


def _evo_voice_index():
    """classic_evo_voice.zip 里的 index.json：{一代主战者 ID: {'voices': {表情编号: {'voice_id', 'file'}}, 'text': {...}}}。"""
    global _EVO_VOICE_INDEX
    if _EVO_VOICE_INDEX is None:
        idx = {}
        zp = _classic_evo_voice_zip()
        if zp:
            import zipfile
            try:
                with zipfile.ZipFile(zp) as z:
                    idx = json.loads(z.read('index.json').decode('utf-8'))
            except Exception:
                idx = {}
        _EVO_VOICE_INDEX = idx
    return _EVO_VOICE_INDEX


def _evo_voice_bytes(name):
    import zipfile
    with zipfile.ZipFile(_classic_evo_voice_zip()) as z:
        return z.read(name)


def evo_voices(leader):
    """{表情编号(str): zip 里的文件名}：这位一代主战者有进化形态、而且和台词表（「普通:进化」写法的进化那半）对得上的语音。
    台词表里没有「普通:进化」写法的（除 3917 外全部）直接返回空 dict，生成结果和以前一样。
    普通形态用的是玩家自己的音频（Mod 制作器，不是 .acb）的那句不算，免得进化后把玩家换的台词换回一代原声。"""
    dual = {}
    for e in leader.get('emote') or []:
        v = str(e.get('voice_id') or '')
        if ':' in v:
            dual[str(e.get('emotion_id'))] = v.split(':', 1)[1].strip()
    if not dual:
        return {}
    ent = (_evo_voice_index().get(str(leader.get('id'))) or {}).get('voices') or {}
    have = leader.get('voices') or {}
    return {eid: x['file'] for eid, x in ent.items()
            if dual.get(eid) and x.get('voice_id') == dual[eid] and str(have.get(eid) or '').lower().endswith('.acb')}


def evo_texts(leader):
    """{表情编号(str): {chs, cht, jpn, …}}：evo_voices 里那几句的进化形态台词文字（进化后字幕，core._classic_evo_labels 用）。"""
    ev = evo_voices(leader)
    if not ev:
        return {}
    tx = (_evo_voice_index().get(str(leader.get('id'))) or {}).get('text') or {}
    return {e: tx[e] for e in ev if tx.get(e)}


def evo_voice_keys(leader):
    """{二代语音编号 'NN_k': 表情编号(str)}：进化后要改播进化形态的（rewrite_voice_pck 加新事件、inject_wb_events 改事件名，
    两边用同一份，对得上）。按 rewrite_voice_pck 选普通台词的规则取 VOICE_MAP 里第一个有语音的表情编号，它有进化形态才算；
    进化 10_x 不算（进化台词本来就只有进化形态）。"""
    evo = evo_voices(leader)
    if not evo:
        return {}
    keep = bool(leader.get('voice_keep'))
    out = {}
    for key, cands in VOICE_MAP.items():
        if key.startswith('10_'):
            continue
        e = next((e for e in cands[:1 if keep else None] if str(e) in leader['voices']), None)
        if e is not None and str(e) in evo:
            out[key] = str(e)
    return out
# 语音写成 Wwise 的 ADPCM（PTADPCM，fmt 标记 0x8311，插件 0x20001，放在银行内存里），照抄游戏里现成的 ADPCM 音频：
# 每帧 36 字节 = 两个 16 位历史采样 + 1 字节表序号 + 31 字节（62 个 4 位码，低 4 位先），一帧 64 个采样；
# 新采样 = 表[序号][码].步长 + 2×前一个 − 前两个。表和解码流程见 vgmstream 的 ptadpcm_decoder.c，已用游戏原生音频验证。
# 为什么不用 PCM：PCM 比原来的 Vorbis 大 4 倍，语音包放不进原文件大小；游戏按索引里登记的大小读文件，变大的语音包整包无声。
ADPCM_PLUGIN = 0x00020001
PT_FRAME = 36
PT_SAMPLES = 2 + (PT_FRAME - 5) * 2                    # 64
_PT_TABLE = [
    [(-14, 2), (-10, 2), (-7, 1), (-5, 1), (-3, 0), (-2, 0), (-1, 0), (0, 0), (0, 0), (1, 0), (2, 0), (3, 0), (5, 1), (7, 1), (10, 2), (14, 2)],
    [(-28, 3), (-20, 3), (-14, 2), (-10, 2), (-7, 1), (-5, 1), (-3, 1), (-1, 0), (1, 0), (3, 1), (5, 1), (7, 1), (10, 2), (14, 2), (20, 3), (28, 3)],
    [(-56, 4), (-40, 4), (-28, 3), (-20, 3), (-14, 2), (-10, 2), (-6, 2), (-2, 1), (2, 1), (6, 2), (10, 2), (14, 2), (20, 3), (28, 3), (40, 4), (56, 4)],
    [(-112, 5), (-80, 5), (-56, 4), (-40, 4), (-28, 3), (-20, 3), (-12, 3), (-4, 2), (4, 2), (12, 3), (20, 3), (28, 3), (40, 4), (56, 4), (80, 5), (112, 5)],
    [(-224, 6), (-160, 6), (-112, 5), (-80, 5), (-56, 4), (-40, 4), (-24, 4), (-8, 3), (8, 3), (24, 4), (40, 4), (56, 4), (80, 5), (112, 5), (160, 6), (224, 6)],
    [(-448, 7), (-320, 7), (-224, 6), (-160, 6), (-112, 5), (-80, 5), (-48, 5), (-16, 4), (16, 4), (48, 5), (80, 5), (112, 5), (160, 6), (224, 6), (320, 7), (448, 7)],
    [(-896, 8), (-640, 8), (-448, 7), (-320, 7), (-224, 6), (-160, 6), (-96, 6), (-32, 5), (32, 5), (96, 6), (160, 6), (224, 6), (320, 7), (448, 7), (640, 8), (896, 8)],
    [(-1792, 9), (-1280, 9), (-896, 8), (-640, 8), (-448, 7), (-320, 7), (-192, 7), (-64, 6), (64, 6), (192, 7), (320, 7), (448, 7), (640, 8), (896, 8), (1280, 9), (1792, 9)],
    [(-3584, 10), (-2560, 10), (-1792, 9), (-1280, 9), (-896, 8), (-640, 8), (-384, 8), (-128, 7), (128, 7), (384, 8), (640, 8), (896, 8), (1280, 9), (1792, 9), (2560, 10), (3584, 10)],
    [(-7168, 11), (-5120, 11), (-3584, 10), (-2560, 10), (-1792, 9), (-1280, 9), (-768, 9), (-256, 8), (256, 8), (768, 9), (1280, 9), (1792, 9), (2560, 10), (3584, 10), (5120, 11), (7168, 11)],
    [(-14336, 11), (-10240, 11), (-7168, 11), (-5120, 11), (-3584, 10), (-2560, 10), (-1536, 10), (-512, 9), (512, 9), (1536, 10), (2560, 10), (3584, 10), (5120, 11), (7168, 11), (10240, 11), (14336, 11)],
    [(-28672, 11), (-20480, 11), (-14336, 11), (-10240, 11), (-7168, 11), (-5120, 11), (-3072, 11), (-1024, 10), (1024, 10), (3072, 11), (5120, 11), (7168, 11), (10240, 11), (14336, 11), (20480, 11), (28672, 11)],
]
_PT_STEPS = [[s for s, _ in row] for row in _PT_TABLE]     # 每行的步长按码值升序


def pt_encode(x):
    """int16 单声道采样 → PTADPCM 数据，结果按采样内容缓存（纯 Python 逐采样编码，一代 5 位要 3 秒多；2026-12-10 提速）。"""
    import hashlib
    import numpy as np
    from . import texfit
    key = hashlib.sha1(b'pt-1|' + np.asarray(x, np.int16).tobytes()).hexdigest()
    data = texfit.cache_get(key, '.pta')
    if data is None:
        data = _pt_encode(x)
        texfit.cache_put(key, '.pta', data)
    return data


def _pt_encode(x):
    """int16 单声道采样（list 或 ndarray）→ PTADPCM 数据（36 字节一帧）。每个采样挑预测误差最小的码（步长升序，二分找）。"""
    import bisect
    import struct
    x = [int(v) for v in x]
    n = len(x)
    frames = max(1, -(-n // PT_SAMPLES))
    x += [0] * (frames * PT_SAMPLES - n)
    out = bytearray()
    idx = 0
    for f in range(frames):
        base = f * PT_SAMPLES
        h2, h1 = x[base], x[base + 1]
        frame = bytearray(struct.pack('<hhB', h2, h1, idx))
        nib = []
        for k in range(base + 2, base + PT_SAMPLES):
            pred = 2 * h1 - h2
            steps = _PT_STEPS[idx]
            want = x[k] - pred
            j = bisect.bisect_left(steps, want)
            if j == 16 or (j > 0 and want - steps[j - 1] <= steps[j] - want):
                j -= 1
            # 算上解码端的截断（clamp16），可能要换邻近的码
            best, be = j, None
            for c in (j - 1, j, j + 1):
                if 0 <= c < 16:
                    v = steps[c] + pred
                    v = -32768 if v < -32768 else 32767 if v > 32767 else v
                    e = abs(x[k] - v)
                    if be is None or e < be:
                        best, be = c, e
            v = steps[best] + pred
            v = -32768 if v < -32768 else 32767 if v > 32767 else v
            idx = _PT_TABLE[idx][best][1]
            h2, h1 = h1, v
            nib.append(best)
        for i in range(0, len(nib), 2):
            frame.append(nib[i] | (nib[i + 1] << 4))
        out += frame
    return bytes(out)


def pt_decode(data):
    """PTADPCM → int16 列表（自检/测试用，流程同 vgmstream）。"""
    import struct
    out = []
    for b in range(0, len(data) - PT_FRAME + 1, PT_FRAME):
        h2, h1 = struct.unpack_from('<hh', data, b)
        idx = min(data[b + 4], 11)
        out += [h2, h1]
        for i in range((PT_FRAME - 5) * 2):
            byte = data[b + 5 + i // 2]
            st, idx = _PT_TABLE[idx][(byte >> 4) if i & 1 else (byte & 15)]
            v = st + 2 * h1 - h2
            v = -32768 if v < -32768 else 32767 if v > 32767 else v
            h2, h1 = h1, v
            out.append(v)
    return out


def make_wem(x, sr):
    """int16 单声道采样 → Wwise ADPCM 的 wem（块布局照抄游戏原生的：fmt 28 字节、hash、data 从第 80 字节开始）。
    返回 (wem, 缓存 ID)：缓存 ID 是 hash 块的前 4 字节，声音对象里要填同一个值。"""
    import hashlib
    import struct
    data = pt_encode(x)
    n = len(x)
    fmt = struct.pack('<HHIIHHHHII', 0x8311, 1, sr, sr * PT_FRAME // PT_SAMPLES, PT_FRAME, 4, 10, 0, 0x4101, n)
    h = hashlib.md5(data).digest()
    body = (b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt)) + fmt + b'hash' + struct.pack('<I', 16) + h
            + b'data' + struct.pack('<I', len(data)) + data)
    return b'RIFF' + struct.pack('<I', len(body)) + body, struct.unpack('<I', h[:4])[0]


def _resample(y, sr, rate):
    """float 单声道 → 新采样率（频域截断/补零，带限，不依赖 scipy）。两头补零减少首尾的环绕失真。"""
    import numpy as np
    if rate == sr:
        return y
    pad = 256
    z = np.concatenate([np.zeros(pad), y, np.zeros(pad)])
    n2 = max(1, int(round(len(z) * rate / sr)))
    Y = np.fft.rfft(z)
    m = n2 // 2 + 1
    Y2 = np.zeros(m, complex)
    k = min(m, len(Y))
    Y2[:k] = Y[:k]
    out = np.fft.irfft(Y2, n2) * (n2 / len(z))
    p2 = int(round(pad * rate / sr))
    return out[p2:len(out) - p2]


EVO_SE_GAIN = 1.4


def evo_voice_delay(leader, pack):
    """{二代进化语音编号 k: 一代进化动作里台词开口的时间（秒）}。专属进化音效从进化一开始就播（和一代一样），
    台词要在语音包里往后挪这么多（骨骼里的进化语音事件挪到了动作开头，见 inject_wb_events 的 zero_evo）。"""
    try:
        sv1 = json.loads(pack.read(leader['files']['skel']).decode('utf-8-sig'))
    except Exception:
        return {}
    have = set(sv1.get('animations', {}))
    out = {}
    for k in (1, 2, 3):
        a = (leader.get('anim_map') or {}).get(f'10_extra_a{k}')
        if a not in have:
            a = anim_source(f'10_extra_a{k}', have, leader.get('emote'))
        evs = (sv1['animations'].get(a) or {}).get('events') or [] if a else []
        ts = [float(e.get('time', 0)) for e in evs]
        out[str(k)] = min(ts) if ts else 0.0
    return out


def shrink_voice_pck(data, limit, log=None):
    """普通换皮的语音包（来源换成目标名字后的 .pck）比原文件大时：把里面流式的 Wwise Vorbis 语音解码，
    按原文件大小从高往低挑采样率，重编成 ADPCM 放进银行内存（和一代语音同一套写法），一句不删。
    返回 (新的 pck, 采样率) 或 None（解不了码、或最低档也放不下）。"""
    import struct
    import numpy as np
    from . import wwise, wwvorbis
    pk = wwise.Pck(data)
    streamed = {s['id']: s['payload'] for s in pk.sounds}
    refs = []                                    # [(银行序号, {声音对象: 媒体 ID})]
    for bi, bk in enumerate(pk.banks):
        hirc = next((b for t, b in wwise.bnk_sections(bk['payload']) if t == b'HIRC'), None)
        if hirc is None:
            continue
        m = {}
        for t, iid, raw in wwise.hirc_items(hirc):
            if t == 2:
                st, mid = struct.unpack_from('<BI', raw, 13)
                if st != 0 and mid in streamed:
                    m[iid] = mid
        if m:
            refs.append((bi, m))
    pcm = {}
    for mid in sorted({mid for _, m in refs for mid in m.values()}):
        try:
            sr, x = wwvorbis.decode(streamed[mid])
        except Exception:
            continue
        # 去掉首尾静音（各留 20 毫秒，和一代语音一样），腾出空间给更高的采样率
        pcm[mid] = (np.asarray(_voice_samples(x, sr), np.float64), sr)
    if not pcm:
        return None
    refs = [(bi, {s: mid for s, mid in m.items() if mid in pcm}) for bi, m in refs]
    done = set(pcm)
    top = max(sr for _, sr in pcm.values())
    rates = [r for r in VOICE_RATES if r <= top] or [VOICE_RATES[-1]]
    base = len(data) - sum(len(streamed[mid]) for mid in done)
    cache = {}

    def wem(mid, rate):
        if (mid, rate) not in cache:
            y, sr = pcm[mid]
            z = _resample(y, sr, rate)
            cache[(mid, rate)] = make_wem(np.clip(np.round(z * 32767), -32768, 32767).astype(np.int32).tolist(), rate)
        return cache[(mid, rate)]

    def build(rate):
        p2 = wwise.Pck(data)
        for bi, m in refs:
            if not m:
                continue
            media = {mid: wem(mid, rate) for mid in set(m.values())}
            p2.banks[bi]['payload'] = _bank_rebuild(p2.banks[bi]['payload'], m, media)
        p2.sounds = [s for s in p2.sounds if s['id'] not in done]
        return p2.build()

    for rate in rates:
        need = sum(-(-int(round(len(y) * rate / sr)) // PT_SAMPLES) * PT_FRAME + 112 for y, sr in pcm.values())
        if base + need > limit:
            continue
        out = build(rate)
        if len(out) <= limit:
            if log:
                log(f'{len(pcm)} 段语音重编成 ADPCM {rate} Hz')
            return out, rate
    return None


def _mix(a, b):
    """两段单声道 float 叠在一起（从头对齐，长度取长的），太响就整体压一点。"""
    import numpy as np
    n = max(len(a), len(b))
    y = np.zeros(n, np.float64)
    y[:len(a)] += a
    y[:len(b)] += b
    peak = float(np.abs(y).max()) if n else 0.0
    return y * (0.98 / peak) if peak > 0.98 else y


def decode_audio(raw):
    """普通音频文件（wav / mp3 / ogg / flac / m4a …）→ (采样率, float 数组 (n,) 或 (n, 声道))。先用 PyAV，没有再按 PCM wav 读。"""
    import numpy as np
    try:
        import av
    except ImportError:
        av = None
    if av is not None:
        with av.open(io.BytesIO(raw)) as ctn:
            st = next((x for x in ctn.streams if x.type == 'audio'), None)
            if st is None:
                raise ValueError('文件里没有音频')
            sr = int(st.codec_context.sample_rate or 44100)
            rs = av.AudioResampler(format='fltp', layout='mono', rate=sr)
            chunks = []
            for fr in ctn.decode(st):
                for f2 in rs.resample(fr):
                    chunks.append(f2.to_ndarray().reshape(-1))
            for f2 in rs.resample(None):
                chunks.append(f2.to_ndarray().reshape(-1))
        if not chunks:
            raise ValueError('音频是空的')
        return sr, np.concatenate(chunks).astype(np.float64)
    import wave
    with wave.open(io.BytesIO(raw), 'rb') as wf:
        ch, sw, sr = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
        data = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError('只支持 16 位 wav（或装上 PyAV）')
    a = np.frombuffer(data, '<i2').astype(np.float64) / 32768.0
    return sr, a.reshape(-1, ch)


def _voice_samples(pcm, sr):
    """解码出来的一代语音（float (n, ch)）→ 单声道、去掉首尾静音（各留 20 毫秒）。"""
    import numpy as np
    y = pcm.mean(axis=1) if pcm.ndim == 2 else pcm
    loud = np.nonzero(np.abs(y) > 0.004)[0]
    if len(loud):
        keep = int(sr * 0.02)
        y = y[max(0, loud[0] - keep):loud[-1] + keep]
    return y


def _bank_rebuild(bnk, sound_patch, media):
    """sound_patch：{声音对象 ID: 新的媒体 ID}（改成内存中的 ADPCM）；media：{媒体 ID: (wem, 缓存 ID)}。
    返回新银行：加上 DIDX/DATA 段（在 BKHD 之后），声音对象改编码/存放方式/缓存 ID/大小。"""
    import struct
    from . import wwise
    secs = wwise.bnk_sections(bnk)
    didx, data = bytearray(), bytearray()
    for mid, (w, _) in sorted(media.items()):          # Wwise 按媒体 ID 二分查找，必须升序
        data += b'\x00' * (-len(data) % 16)
        didx += struct.pack('<III', mid, len(data), len(w))
        data += w
    out = bytearray()
    for tag, body in secs:
        if tag in (b'DIDX', b'DATA'):
            continue                          # 原来的（若有）不要了，下面重写（语音包本来都是流式的，没有这两段）
        if tag == b'HIRC':
            items = wwise.hirc_items(bytes(body))
            parts = []
            for t, iid, raw in items:
                raw = bytearray(raw)
                if t == 2 and iid in sound_patch:
                    mid = sound_patch[iid]
                    w, cache = media[mid]
                    # 类型(1) 长度(4) ID(4) | 插件(4) 存放方式(1) 媒体ID(4) 缓存ID(4) 内存大小(4) 标志(1)
                    struct.pack_into('<IBIII', raw, 9, ADPCM_PLUGIN, 0, mid, cache, len(w))
                parts.append(bytes(raw))
            body = struct.pack('<I', len(items)) + b''.join(parts)
        if tag == b'BKHD' and media:
            # 原生银行会在 BKHD 末尾补零，让 DATA 段的数据从 16 字节边界开始
            pad = (-(len(out) + 8 + len(body) + 8 + len(didx) + 8)) % 16
            body = bytes(body) + b'\x00' * pad
        out += tag + struct.pack('<I', len(body)) + body
        if tag == b'BKHD' and media:
            out += b'DIDX' + struct.pack('<I', len(didx)) + didx
            out += b'DATA' + struct.pack('<I', len(data)) + data
    return bytes(out)


def _hirc_children(raw):
    """混音器（HIRC 类型 7）条目末尾的子对象列表 → (在 raw 里的位置, [子对象 ID])；认不出返回 None。
    二代全部 132 个日语语音包里，声音对象的父对象都是混音器、子列表都在条目最末（2026-12-08 扫描）。"""
    import struct
    for n in range(1, 1024):
        p = len(raw) - 4 * n - 4
        if p < 9:
            return None
        if struct.unpack_from('<I', raw, p)[0] == n:
            return p, list(struct.unpack_from(f'<{n}I', raw, p + 4))
    return None


def _bank_add_evol(bnk, adds):
    """双形态语音（2026-12-08）：给银行加「进化后」新事件。adds：[(原事件 ID, 新事件 ID, 复制声音?)]。
    复制声音：原事件的每个动作复制一份（新 ID），播放目标是声音对象的也复制一份（新 ID，参数照抄，之后 _bank_rebuild 换成
    进化形态的媒体），新声音登记进原声音所在混音器的子列表（Wwise 加载银行时由父对象按子列表把声音挂进层级，不登记的话
    混音器上的音量/总线设置跟不上）。找不到父混音器、或不复制声音（放不下）时，新事件直接用原事件的动作（播普通形态，不会没声音）。
    新对象按 Wwise 的加载顺序放：声音放在原有声音后面（混音器之前），动作、事件放在最后（事件加载时要找得到动作）。
    返回 (新银行, {新事件 ID: [新声音 ID]})。"""
    import struct
    from . import wwise
    secs = wwise.bnk_sections(bnk)
    hirc = next((b for t, b in secs if t == b'HIRC'), None)
    if hirc is None or not adds:
        return bnk, {}
    items = [list(x) for x in wwise.hirc_items(bytes(hirc))]
    by_id = {iid: (t, raw) for t, iid, raw in items}
    used = set(by_id)

    def new_id(seed):
        v = wwise.fnv1(seed)
        while v in used or v == 0:
            v = (v + 1) & 0xFFFFFFFF
        used.add(v)
        return v
    parent_of = {}
    for t, iid, raw in items:
        if t == 7:
            c = _hirc_children(raw)
            for x in (c[1] if c else ()):
                parent_of.setdefault(x, iid)
    new_sounds, new_tail, child_add, made_all = [], [], {}, {}
    for ev, nev, clone in adds:
        if by_id.get(ev, (0,))[0] != 4 or nev in used:
            continue
        used.add(nev)
        raw = by_id[ev][1]
        n, p = wwise._varint(raw, 9)
        acts = list(struct.unpack_from(f'<{n}I', raw, p))
        made, new_acts = [], []
        if clone and acts and all(by_id.get(a, (0,))[0] == 3 for a in acts):
            tgt = {a: struct.unpack_from('<I', by_id[a][1], 11)[0] for a in acts}    # 动作：类型(2) 目标(4)
            if all(by_id.get(s, (0,))[0] != 2 or s in parent_of for s in tgt.values()):
                smap, nacts = {}, []
                for i, a in enumerate(acts):
                    s = tgt[a]
                    if by_id.get(s, (0,))[0] == 2:
                        if s not in smap:
                            ns = new_id(f'{nev}#sound{len(smap)}')
                            r2 = bytearray(by_id[s][1])
                            struct.pack_into('<I', r2, 5, ns)
                            new_sounds.append([2, ns, bytes(r2)])
                            child_add.setdefault(parent_of[s], []).append(ns)
                            smap[s] = ns
                        s = smap[s]
                    na = new_id(f'{nev}#action{i}')
                    r2 = bytearray(by_id[a][1])
                    struct.pack_into('<I', r2, 5, na)
                    struct.pack_into('<I', r2, 11, s)
                    new_acts.append([3, na, bytes(r2)])
                    nacts.append(na)
                acts, made = nacts, list(smap.values())
        evr = bytearray(raw)
        struct.pack_into('<I', evr, 5, nev)
        struct.pack_into(f'<{len(acts)}I', evr, p, *acts)
        new_tail += new_acts + [[4, nev, bytes(evr)]]
        made_all[nev] = made
    if not made_all:
        return bnk, {}
    for it in items:
        if it[1] in child_add:
            pos, kids = _hirc_children(it[2])
            kids = sorted(kids + child_add[it[1]])
            r2 = it[2][:pos] + struct.pack(f'<I{len(kids)}I', len(kids), *kids)
            it[2] = r2[:1] + struct.pack('<I', len(r2) - 5) + r2[5:]
    last_sound = max((i for i, it in enumerate(items) if it[0] == 2), default=-1)
    items = items[:last_sound + 1] + new_sounds + items[last_sound + 1:] + new_tail
    body = struct.pack('<I', len(items)) + b''.join(it[2] for it in items)
    out = bytearray()
    for tag, b in secs:
        out += tag + struct.pack('<I', len(body if tag == b'HIRC' else b)) + (body if tag == b'HIRC' else b)
    return bytes(out), made_all


# 采样率按原文件大小从高往低挑（一句都不删，放不下只降采样率）
# 每 1000 Hz 一档（Wwise ADPCM 任意采样率都行，引擎自己重采样）：挑放得下的最高一档，不在 32k/24k 之间整档往下跳
VOICE_RATES = tuple(sorted({48000, 44100, 22050, 11025} | set(range(47000, 7999, -1000)), reverse=True))


def _voice_plan(data_a, a_id):
    """读出语音包里每个银行认得出的 Play 事件：([(银行序号, 事件 ID, 'NN_k', [声音对象 ID], {声音对象 ID: 媒体 ID})],
    没认出来的事件还在用的流式音频 ID 集合)。"""
    import struct
    from . import wwise
    pk = wwise.Pck(data_a)
    plan, handled, all_media = [], set(), set()
    for bi, bk in enumerate(pk.banks):
        hirc = next((b for t, b in wwise.bnk_sections(bk['payload']) if t == b'HIRC'), None)
        if hirc is None:
            continue
        actions, events, sounds = {}, {}, {}
        for t, iid, raw in wwise.hirc_items(hirc):
            body = raw[9:]
            if t == 2:
                sounds[iid] = struct.unpack_from('<IBI', body, 0)[2]
            elif t == 3:
                actions[iid] = struct.unpack_from('<HI', body, 0)[1]
            elif t == 4:
                n, p = wwise._varint(body, 0)
                events[iid] = list(struct.unpack_from(f'<{n}I', body, p))
        all_media.update(sounds.values())
        names = wwise.resolve_events(f'dx_btl_{a_id}', str(a_id), list(events))
        for ev, tpl in names.items():
            if not tpl.startswith('Play_'):
                continue
            m = re.search(r'_(\d+_\d+)$', tpl)
            snds = [actions[x] for x in events[ev] if x in actions and actions[x] in sounds]
            plan.append((bi, ev, m.group(1) if m else '', snds, sounds))
            handled.update(sounds[x] for x in snds)
    return plan, all_media - handled


def rewrite_voice_pck(data_a, a_id, leader, pack, log=None, limit=None):
    """二代对战语音包（dx_btl_<A>.pck）：每个事件播放一代对应台词（解码后编成 ADPCM、放进银行内存）；一代没有的台词静音。
    limit：原文件大小（游戏按索引里登记的大小读文件，写进去不能比它大）。一句都不删，按大小从高往低选采样率；
    最低档也放不下返回 None（保留二代原语音）。"""
    import numpy as np
    from . import hca, wwise
    keep_missing = bool(leader.get('voice_keep'))      # Mod 制作器「只换其中几句」：没给的台词保留原皮肤的
    plan, other_media = _voice_plan(data_a, a_id)
    voices, encoded = {}, {}

    evo_se = (leader.get('files') or {}).get('evo_se')
    delays = {}

    def voice(eid):
        """eid：表情编号；('evo', 表情编号或 None) = 进化台词混上专属进化音效（没有台词就只有音效）。"""
        if eid not in voices:
            if isinstance(eid, tuple):
                if 'se' not in voices:
                    sr, pcm = hca.decode_acb(pack.read(evo_se), hca.SHADOWVERSE_KEY)
                    voices['se'] = (_voice_samples(pcm, sr), sr)
                se, se_sr = voices['se']
                if eid[1] is None:
                    voices[eid] = (se, se_sr)
                else:
                    y, sr = voice(eid[1])
                    # 音效从进化开头播，台词按一代开口的时间往后挪
                    lag = int(round(delays.get(eid[2], 0.0) * sr)) if len(eid) > 2 else 0
                    y = np.concatenate([np.zeros(lag), y]) if lag > 0 else y
                    # 音效在一代是单独的音效声道，混进台词里容易被盖住：音量提一点（_mix 太响会整体压回去）
                    voices[eid] = (_mix(y, (_resample(se, se_sr, sr) if se_sr != sr else se) * EVO_SE_GAIN), sr)
            elif isinstance(eid, str) and eid.startswith('evo:'):
                # 双形态语音的进化形态（'evo:<表情编号>'，随工具分发的 classic_evo_voice.zip，2026-12-08）
                sr, pcm = hca.decode_acb(_evo_voice_bytes(evo_files[eid[4:]]), hca.SHADOWVERSE_KEY)
                voices[eid] = (_voice_samples(pcm, sr), sr)
            else:
                vp = leader['voices'][str(eid)]
                if str(vp).lower().endswith(('.acb', '.awb')):
                    sr, pcm = hca.decode_acb(pack.read(vp), hca.SHADOWVERSE_KEY)
                else:
                    sr, pcm = decode_audio(pack.read(vp))      # Mod 制作器：玩家自己的 wav / mp3 …
                voices[eid] = (_voice_samples(pcm, sr), sr)
        return voices[eid]

    def wem(eid, rate):
        if (eid, rate) not in encoded:
            y, sr = voice(eid)
            z = _resample(y, sr, rate)
            encoded[(eid, rate)] = make_wem(np.clip(np.round(z * 32767), -32768, 32767).astype(np.int32).tolist(), rate)
        return encoded[(eid, rate)]

    # 每个事件用哪句一代语音（{(银行, 事件): 表情编号 或 None}）
    choice = {(bi, ev): next((e for e in (VOICE_MAP.get(key) or [])[:1 if keep_missing else None]
                              if str(e) in leader['voices']), None) if snds else None
              for bi, ev, key, snds, _ in plan}
    if evo_se:
        # 一代进化时，进化台词和这位主战者专属的进化音效一起播（豪华皮肤、联动等 29 位有）。二代按 BaseSkinId 加载进化音效库，
        # 一代主战者借的是普通皮肤（不能指向特殊皮肤，见 core），只能把音效混进进化台词里一起放
        delays = evo_voice_delay(leader, pack)
        for bi, ev, key, snds, _ in plan:
            if snds and key.startswith('10_'):
                choice[(bi, ev)] = ('evo', choice[(bi, ev)], key.split('_', 1)[1])
    eids = sorted({e for e in choice.values() if e is not None}, key=repr)
    # 双形态语音（2026-12-08，见 EVO_VOICE_ZIP 的说明）：{(银行, 原事件): (新事件 Play_dx_btl_<ID>_NN_k_evol 的 ID, 'evo:<表情编号>',
    # 新媒体 ID)}。没有进化形态语音的主战者这里是空的，下面的生成和以前逐字节一样
    evo_files = evo_voices(leader)
    evo_keys = evo_voice_keys(leader)
    evol = {}
    if evo_keys:
        taken = {m for *_, sounds in plan for m in sounds.values()} | {s['id'] for s in wwise.Pck(data_a).sounds}
        vmid = {}                         # 同一句进化形态台词只存一份媒体（胜利 11_1 和 14_1 都是 14 号）
        for bi, ev, key, snds, _ in plan:
            if (snds and key in evo_keys and choice.get((bi, ev)) is not None
                    and ev == wwise.fnv1(f'Play_dx_btl_{a_id}_{key}')):
                name = f'Play_dx_btl_{a_id}_{key}{EVOLVED_SUFFIX}'
                veid = 'evo:' + evo_keys[key]
                if (bi, veid) not in vmid:
                    mid = wwise.fnv1(name + '#media')
                    while mid in taken or mid == 0:
                        mid = (mid + 1) & 0xFFFFFFFF
                    taken.add(mid)
                    vmid[(bi, veid)] = mid
                evol[(bi, ev)] = (wwise.fnv1(name), veid, vmid[(bi, veid)])
    evo_e = sorted({v for _, v, _ in evol.values()})

    def build(rate, silent=False, evo=True):
        pk = wwise.Pck(data_a)
        per_bank = {}
        for bi, ev, key, snds, sounds in plan:
            per_bank.setdefault(bi, ([], sounds))[0].append((ev, snds, None if silent else choice[(bi, ev)]))
        for bi, (evs, sounds) in per_bank.items():
            sound_patch, media, silence, canon = {}, {}, {}, {}
            for ev, snds, eid in evs:
                if eid is None:
                    if not keep_missing:
                        silence[ev] = None
                    continue
                if eid not in canon:                  # 同一句一代语音只存一份，用到它的事件共用
                    canon[eid] = sounds[snds[0]]
                    media[canon[eid]] = wem(eid, rate)
                for sid in snds:
                    sound_patch[sid] = canon[eid]
            bk = pk.banks[bi]
            payload = bk['payload']
            adds = [(ev, nev, evo and not silent) for (b2, ev), (nev, _, _) in evol.items() if b2 == bi]
            if adds:
                # 进化后的新事件：复制出的声音换成进化形态（放不下时 evo=False：新事件照播普通形态，骨骼里改了名的事件也有声音）
                payload, made = _bank_add_evol(payload, adds)
                for (b2, ev), (nev, veid, mid) in evol.items():
                    if b2 != bi:
                        continue
                    if made.get(nev):
                        media[mid] = wem(veid, rate)
                        for sid in made[nev]:
                            sound_patch[sid] = mid
                    if ev in silence:
                        silence[nev] = None
            bnk = _bank_rebuild(payload, sound_patch, media)
            if silence:
                bnk = wwise.retarget_events(bnk, silence)
            bk['payload'] = bnk
        # 认出来的事件原来的流式音频都用不上了（换成了内存里的 ADPCM，或静音）；
        # keep_missing 时没给新台词的事件照旧播原来的，它们的音频要留着
        handled = {sounds[x] for bi, ev, key, snds, sounds in plan for x in snds
                   if not keep_missing or choice[(bi, ev)] is not None}
        if keep_missing:
            handled -= {sounds[x] for bi, ev, key, snds, sounds in plan for x in snds if choice[(bi, ev)] is None}
        pk.sounds = [s for s in pk.sounds if s['id'] not in handled or s['id'] in other_media]
        return pk.build()

    top = max([voice(e)[1] for e in eids] or [44100])
    rates = [r for r in VOICE_RATES if r <= top] or [VOICE_RATES[-1]]
    n_ev = sum(1 for v in choice.values() if v is not None)
    n_sil = len(choice) - n_ev

    def note(rate):
        if log:
            msg = f'语音：{n_ev} 个事件换成一代台词（{len(eids)} 句，ADPCM {rate} Hz）'
            if n_sil:
                msg += f'，{n_sil} 个事件一代没有对应台词（{"保留原声" if keep_missing else "静音"}）'
            if any(isinstance(e, tuple) for e in eids):
                msg += '；进化时混入了专属进化音效'
            if evo_e:
                msg += (f'；进化后另用 {len(evo_e)} 句进化形态台词' if evo_on
                        else '；进化形态台词放不进这个语音包，进化后仍用普通形态')
            log(msg)

    evo_on = bool(evo_e)
    if limit is None:
        note(rates[0])
        return build(rates[0])
    base = len(build(rates[0], silent=True))
    # 有进化形态台词时先连它们一起放，所有采样率都放不下再不带它们试一遍（新事件改成播普通形态）
    for evo_on in ((True, False) if evo_e else (False,)):
        use = eids + (evo_e if evo_on else [])
        for rate in rates:
            need = sum(-(-int(round(len(voice(e)[0]) * rate / voice(e)[1])) // PT_SAMPLES) * PT_FRAME + 96 for e in use)
            if base + need > limit:
                continue
            out = build(rate, evo=evo_on)
            if len(out) <= limit:
                note(rate)
                return out
    if log:
        secs = sum(len(voice(e)[0]) / voice(e)[1] for e in eids)
        log(f'语音：这个皮肤的语音包只有 {limit // 1024} KB，一代台词共 {secs:.0f} 秒，降到 {rates[-1]} Hz 也放不下，'
            f'保留了二代原语音（换一个语音包大一些的皮肤当目标就能放下）')
    return None
