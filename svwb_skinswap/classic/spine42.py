"""一代主战者：Spine 3.8 JSON → 4.2 JSON，图集页名和骨骼文本的读写。

2026-12-26 从convert.py 拆出来（纯搬家，函数体没改）。跨模块的名字在文件末尾导入，见 __init__.py 的说明。"""
import json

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
