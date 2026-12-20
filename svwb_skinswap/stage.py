"""战场背景替换：把一张图片做成对战场地的背景。

做法参考「影之工坊（Shadowverse Atelier）」的天空盒替换（2026-12-06 分析它的 reduced_stage / battle_stages 模块）：
- 游戏对战时加载的场景是 `Scenes/BGb{场地:05}{_FullBake 或空}{_Reduction}`。游戏代码 BattleViewUtil.GetFieldSceneName
  里 GetReductionSceneSuffix() 不带参数时永远返回 `_Reduction`，`_FullBake` 看设置「全烘焙背景」，
  所以只要改 `_Reduction` 和 `_FullBake_Reduction` 两个场景。
- 场景的 RenderSettings 指向本包里的天空盒材质。把它的着色器换成 shader 包里的 Skybox/Cubemap
  （场景的外部引用里本来就有 shader 包），贴图换成新建的立方体贴图，再把场景里所有渲染器关掉，
  屏幕上就只剩天空盒——也就是这张图。
- 立方体贴图六个面按战场相机（Work/FieldTest/BattleViewCameraSetting/BattleView_BGb{场地}
  里 BattleFieldCamera 的朝向）把图片投影上去，从相机看过去正好铺满屏幕。
- 低画质时游戏直接显示 2D 图 Battle/Textures/FieldLow|FieldSuperLow/Field{场地:02}，也一起换成这张图。
新文件比原文件大（立方体贴图 12～48 MB），要打开「允许写入比原文件大的文件」。"""
import copy
import io
import math

import numpy as np
from PIL import Image
import UnityPy

VER = 'stage-2026.12.13-1'      # 12-13：相机按场景给的实际位置算；新增「中间一块」
COVER = 'UI/BattleStage/utx_pict_stage_{}'
SCENES = ('Scenes/BGb{:05d}_Reduction', 'Scenes/BGb{:05d}_FullBake_Reduction')
FLATS = ('Battle/Textures/FieldLow/Field{:02d}', 'Battle/Textures/FieldSuperLow/Field{:02d}')
CAMERA = 'Work/FieldTest/BattleViewCameraSetting/BattleView_BGb{:05d}'
SHADER = 'shader'
BACKDROP = 'CraftStageBackdrop'
FOV = 60.0                       # 战场相机的竖直视角（读不到相机时用）
RENDERERS = ('MeshRenderer', 'SkinnedMeshRenderer', 'ParticleSystemRenderer', 'TrailRenderer', 'LineRenderer',
             'Terrain', 'BillboardRenderer')


def stage_ids(rows):
    """游戏里有封面图的场地 ID（升序）。"""
    out = set()
    pre = COVER.format('')
    for n in rows:
        if n.startswith(pre):
            t = n[len(pre):]
            if t.isdigit():
                out.add(int(t))
    return sorted(out)


PANEL_KEYS = ('size', 'px', 'py', 'feather', 'opacity')


def norm_recipe(v):
    """构图参数：zoom 1～5（放大倍数），x/y 0～1（裁剪框在原图里的位置），white 0～100（和白色混合的程度）。
    mode：'sky' 铺满整个背景（默认，天空盒）/ 'panel' 中间一块（2026-12-13，保留原场景，图片放在画面中间）。
    中间一块时另有：size 20～100（占画面高度的百分比）、px/py -45～45（中心偏离画面中心，占画面宽/高的百分比，
    py 向上为正）、feather 0～40（边缘渐隐宽度，占图片短边的百分比）、opacity 10～100（不透明度）。
    铺满模式不输出这些字段（旧配置的比较值和缓存键不变）。"""
    v = v if isinstance(v, dict) else {}

    def num(k, lo, hi, d):
        try:
            x = float(v.get(k, d))
        except (TypeError, ValueError):
            x = d
        return min(hi, max(lo, x)) if x == x else d
    out = {'zoom': round(num('zoom', 1, 5, 1), 3), 'x': round(num('x', 0, 1, 0.5), 3),
           'y': round(num('y', 0, 1, 0.5), 3), 'white': round(num('white', 0, 100, 0))}
    if v.get('mode') == 'panel':
        out.update({'mode': 'panel', 'size': round(num('size', 20, 100, 60)), 'px': round(num('px', -45, 45, 0)),
                    'py': round(num('py', -45, 45, 0)), 'feather': round(num('feather', 0, 40, 12)),
                    'opacity': round(num('opacity', 10, 100, 100))})
    return out


def is_panel(recipe):
    return isinstance(recipe, dict) and recipe.get('mode') == 'panel'


def panel_source(img, recipe):
    """中间一块用的图：按 zoom/x/y 在原图里裁一块同宽高比的区域，混白，边缘渐隐、乘不透明度。返回 RGBA。"""
    r = norm_recipe(recipe)
    out = crop(img, img.width / max(1, img.height), r).convert('RGBA')
    feather = r.get('feather', 0) / 100
    opacity = r.get('opacity', 100) / 100
    w, h = out.size
    if feather > 0 or opacity < 1:
        f = max(1.0, min(w, h) * feather)
        xs = np.minimum(np.arange(w) + 0.5, w - np.arange(w) - 0.5) / f
        ys = np.minimum(np.arange(h) + 0.5, h - np.arange(h) - 0.5) / f
        ax = np.clip(xs, 0, 1)
        ay = np.clip(ys, 0, 1)
        a = np.outer(ay, ax) if feather > 0 else np.ones((h, w))
        a = a * a * (3 - 2 * a)                     # smoothstep，过渡更柔和
        arr = np.asarray(out).copy()
        arr[..., 3] = np.clip(arr[..., 3] * a * opacity + 0.5, 0, 255).astype(np.uint8)
        out = Image.fromarray(arr, 'RGBA')
    return out


def panel_rect(view_w, view_h, img_aspect, recipe):
    """中间一块在画面里的位置（像素）：(左, 上, 宽, 高)。宽不超过画面宽。"""
    r = norm_recipe(recipe)
    h = view_h * r['size'] / 100
    w = h * img_aspect
    if w > view_w:
        w, h = view_w, view_w / img_aspect
    cx = view_w / 2 + view_w * r['px'] / 100
    cy = view_h / 2 - view_h * r['py'] / 100
    return cx - w / 2, cy - h / 2, w, h


def compose_flat(base, img, recipe):
    """低画质 2D 背景图：原图中间叠上这块图（和 3D 场景里的位置比例一致）。返回 RGBA。"""
    src = panel_source(img, recipe)
    base = base.convert('RGBA')
    left, top, w, h = panel_rect(base.width, base.height, src.width / max(1, src.height), recipe)
    piece = src.resize((max(1, round(w)), max(1, round(h))), Image.LANCZOS)
    x0, y0 = round(left), round(top)
    cx0, cy0 = max(0, -x0), max(0, -y0)                 # 偏出画面的部分裁掉
    cx1, cy1 = min(piece.width, base.width - x0), min(piece.height, base.height - y0)
    out = base.copy()
    if cx1 > cx0 and cy1 > cy0:
        out.alpha_composite(piece.crop((cx0, cy0, cx1, cy1)), (x0 + cx0, y0 + cy0))
    return out


def crop(img, aspect, recipe):
    """按构图参数从原图里裁出宽高比为 aspect 的一块（和 Atelier 的 source_crop 一样）。返回 RGB 图。"""
    r = norm_recipe(recipe)
    if img.mode != 'RGB':
        img = img.convert('RGB')
    w = min(img.width, img.height * aspect) / r['zoom']
    h = w / aspect
    left = (img.width - w) * r['x']
    top = (img.height - h) * r['y']
    size = (max(1, round(w)), max(1, round(h)))
    out = img.resize(size, Image.LANCZOS, box=(left, top, min(img.width, left + w), min(img.height, top + h)))
    if r['white']:
        out = Image.blend(out, Image.new('RGB', size, 'white'), r['white'] / 100)
    return out


def _quat(q):
    x, y, z, w = q.x, q.y, q.z, q.w
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def camera(plain, override=None):
    """战场相机的朝向（3×3，相机坐标 → 世界坐标）和竖直视角。
    override = field_override(场景)：按游戏运行时的实际相机算（2026-12-13 起；芙莉莲 502 等场地和预制体不一样）。"""
    if override:
        m, fov, _ = camera_world(plain, override)
        return _rot_only(m), fov
    env = UnityPy.load(plain)
    tr, fov = None, None
    for o in env.objects:
        if o.type.name == 'Transform':
            t = o.read()
            try:
                if t.m_GameObject.read().m_Name == 'BattleFieldCamera':
                    tr = t
            except Exception:
                pass
    for o in env.objects:
        if o.type.name == 'Camera':
            try:
                c = o.read()
                if c.m_GameObject.read().m_Name == 'BattleFieldCamera':
                    fov = float(c.field_of_view)
            except Exception:
                pass
    basis = np.eye(3)
    while tr is not None:
        basis = _quat(tr.m_LocalRotation) @ basis
        tr = tr.m_Father.read() if tr.m_Father.m_PathID else None
    return basis, (fov if fov and 10 < fov < 120 else FOV)


def find_shader(plain, name):
    """shader 包里某个着色器的位置：(包内文件名 CAB-…, path_id)。"""
    env = UnityPy.load(plain)
    for o in env.objects:
        if o.type.name == 'Shader':
            try:
                if o.read().m_ParsedForm.m_Name == name:
                    return o.assets_file.name, o.path_id
            except Exception:
                pass
    raise ValueError(f'shader 包里没有着色器 {name}')


def sky_shader(plain):
    """shader 包里 Skybox/Cubemap 着色器的位置：(包内文件名 CAB-…, path_id)。"""
    return find_shader(plain, 'Skybox/Cubemap')


# ------------------------------------------------------------ 战场相机的实际位置（2026-12-13）
# 游戏对战时 BattleView.SetFieldCameraPosRotFromField 调 FieldBase.SetFieldCamera(战场相机的父物体 CameraRoot)：
# CameraRoot 的局部位置/角度换成场景里 FieldBase 组件（Field01、Field00502…）的 _cameraPosition/_cameraRotation
# （_bgCameraAspectSettings 按屏幕宽高比另给位置，场景里一般是空的）。预制体 BattleView_BGb{场地} 里的 CameraRoot
# 只是编辑时的值：1～7 号和场景里一样，芙莉莲 502 等不一样（以前的天空盒按预制体算，这些场地角度会偏）。
# 预制体根节点缩放 0.002，所以相机世界坐标 = 0.002 ×（Field 节点 × 场景给的 CameraRoot）——
# 用场景网格投影核对过：1 号 421 个网格 400 个在相机前方，502 号 154 个全在前方。
def _euler(e):
    """Unity 欧拉角（度；先 z 再 x 再 y）→ 3×3。"""
    x, y, z = [math.radians(float(a)) for a in e]
    rx = np.array([[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]])
    ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    rz = np.array([[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]])
    return ry @ rx @ rz


def _trs(pos, rot, scale):
    m = np.eye(4)
    m[:3, :3] = rot * np.asarray(scale, dtype=float)
    m[:3, 3] = pos
    return m


def _tr_local(t):
    p, s = t.m_LocalPosition, t.m_LocalScale
    return _trs([p.x, p.y, p.z], _quat(t.m_LocalRotation), [s.x, s.y, s.z])


def field_component(env):
    """场景里的 FieldBase 组件（类名 Field01 / Field00502 这种）的数据；找不到返回 None。"""
    for o in env.objects:
        if o.type.name != 'MonoBehaviour':
            continue
        try:
            sc = o.read().m_Script
            name = sc.read().m_ClassName if sc.m_PathID else ''
        except Exception:
            continue
        if name.startswith('Field') and name[5:].isdigit():
            try:
                return o.read_typetree()
            except Exception:
                return None
    return None


def field_override(scene_plain):
    """场景给战场相机的 (位置, 欧拉角)；读不到返回 None（按预制体里的算）。"""
    try:
        tr = field_component(UnityPy.load(scene_plain))
        p, r = tr['_cameraPosition'], tr['_cameraRotation']
        return [p['x'], p['y'], p['z']], [r['x'], r['y'], r['z']]
    except Exception:
        return None


def camera_world(plain, override=None):
    """战场相机的世界变换（4×4，含预制体根节点的缩放）、竖直视角、近裁剪面。override = field_override(场景)。"""
    env = UnityPy.load(plain)
    tr, fov, near = None, None, 0.3
    for o in env.objects:
        if o.type.name == 'Camera':
            try:
                c = o.read()
                if c.m_GameObject.read().m_Name == 'BattleFieldCamera':
                    fov = float(c.field_of_view)
                    near = float(c.near_clip_plane)
                    for t in env.objects:
                        if t.type.name == 'Transform' and t.read().m_GameObject.m_PathID == c.m_GameObject.m_PathID:
                            tr = t.read()
            except Exception:
                pass
    chain = []
    while tr is not None:
        chain.append(tr)
        tr = tr.m_Father.read() if tr.m_Father.m_PathID else None
    if not chain:
        raise ValueError('预制体里没有战场相机 BattleFieldCamera')
    m = np.eye(4)
    for t in reversed(chain):
        if override and t.m_GameObject.read().m_Name == 'CameraRoot':
            m = m @ _trs(override[0], _euler(override[1]), [1, 1, 1])
        else:
            m = m @ _tr_local(t)
    return m, (fov if fov and 10 < fov < 120 else FOV), near


def _rot_only(m):
    r = m[:3, :3].copy()
    return r / np.linalg.norm(r, axis=0)


def _mat_quat(r):
    """正交矩阵 → 四元数 (x, y, z, w)。"""
    t = np.trace(r)
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        return ((r[2, 1] - r[1, 2]) / s, (r[0, 2] - r[2, 0]) / s, (r[1, 0] - r[0, 1]) / s, 0.25 * s)
    i = int(np.argmax(np.diag(r)))
    j, k = (i + 1) % 3, (i + 2) % 3
    s = math.sqrt(1.0 + r[i, i] - r[j, j] - r[k, k]) * 2
    q = [0.0, 0.0, 0.0, 0.0]
    q[i] = 0.25 * s
    q[j] = (r[j, i] + r[i, j]) / s
    q[k] = (r[k, i] + r[i, k]) / s
    q[3] = (r[k, j] - r[j, k]) / s
    return tuple(q)


# ------------------------------------------------------------ 中间一块（2026-12-13）
# 用户：「自定义背景加个选择项，做成一张图在正中心只覆盖对战一部分场地」。
# 原场景不动（机关、互动照旧），在场景里加一个根物体：第 8 层（战场相机只画这一层，场景渲染器都在这层），
# 网格用引擎内置 Quad（unity default resources 的 10210，场景本来就引用这个文件），材质用 shader 包里的
# Mobile/Particles/Alpha Blended（无光照、按贴图透明度混合），贴图是带渐隐边缘的这张图。
# 摆在战场相机正前方、比场景物体都近的地方，正对相机；卡牌、界面是别的相机画的，盖在它上面。
PANEL = 'CraftStagePanel'
PANEL_SHADER = 'Mobile/Particles/Alpha Blended'
QUAD_PID = 10210
PANEL_MAX = 2048


def _ext_index(af, name):
    """af 的外部引用里文件名为 name 的序号（FileID，从 1 开始）；没有返回 None。"""
    name = name.lower()
    for i, e in enumerate(af.externals, 1):
        if e.path.replace('\\', '/').split('/')[-1].lower() == name:
            return i
    return None


def _panel_depth(env, cam, near):
    """面片离相机多远：比画面里场景物体的近处还近一些，又不贴着近裁剪面（相机晃动时不至于穿过去）。"""
    inv = np.linalg.inv(cam)
    depths = []
    for o in env.objects:
        if o.type.name != 'MeshFilter':
            continue
        try:
            mf = o.read()
            if not mf.m_Mesh.m_PathID:
                continue
            aabb = mf.m_Mesh.read().m_LocalAABB
            go = mf.m_GameObject.read()
            t = None
            for c in go.m_Component:
                x = getattr(c, 'component', c).read()
                if type(x).__name__ == 'Transform':
                    t = x
                    break
            m = np.eye(4)
            while t is not None:
                m = _tr_local(t) @ m
                t = t.m_Father.read() if t.m_Father.m_PathID else None
            c, e = aabb.m_Center, aabb.m_Extent
            p = m @ np.array([c.x, c.y, c.z, 1.0])
            q = inv @ p
            # 相机坐标里的深度（inv 含 1/0.002 的缩放，乘回世界单位）
            z = q[2] * np.linalg.norm(cam[:3, 2])
            ext = max(e.x, e.y, e.z) * np.linalg.norm(m[:3, :3], axis=0).max()
            if z > 0:
                depths.append(max(z - ext, 0.0))
        except Exception:
            continue
    if not depths:
        return near * 6
    d = float(np.percentile(depths, 10)) * 0.8
    d = min(max(d, near * 3), float(np.median(depths)) * 0.5)
    return max(d, near * 1.5)


def add_panel(plain, img, cam, fov, near, shader_ref, recipe, cancel=None):
    """在战场场景里加「中间一块」：img 是原图（RGB/RGBA），按 recipe 的 size/px/py/feather/opacity 摆放。
    cam = camera_world 的结果。返回新的场景包（LZ4）。"""
    from .texfit import encode_image
    env = UnityPy.load(plain)
    rend = [o for o in env.objects if o.type.name == 'MeshRenderer']
    mats = [o for o in env.objects if o.type.name == 'Material']
    if not rend or not mats:
        raise ValueError('场景里没有可以参照的渲染物体')
    scene_af = rend[0].assets_file
    shared_af = mats[0].assets_file
    tex_tpl = next((o for o in shared_af.objects.values() if o.type.name == 'Texture2D'), None)
    if tex_tpl is None:
        raise ValueError('场景里没有可以参照的贴图')
    tpl = {k: next((o for o in scene_af.objects.values() if o.type.name == k), None)
           for k in ('GameObject', 'Transform', 'MeshFilter', 'MeshRenderer')}
    if not all(tpl.values()):
        raise ValueError('场景里缺少可以参照的物体')
    i_shared = _ext_index(scene_af, shared_af.name) if scene_af is not shared_af else 0
    i_default = _ext_index(scene_af, 'unity default resources')
    cab, shader_pid = shader_ref
    i_shader = _ext_index(shared_af, cab)
    if i_shared is None or i_default is None or i_shader is None:
        raise ValueError('场景没有引用需要的资源文件（内置网格或 shader 包），这个场地不能用「中间一块」')
    if any(o.type.name == 'GameObject' and o.read().m_Name == PANEL for o in scene_af.objects.values()):
        raise ValueError('场景里已经有自定义背景面片了（读到的不是原版场景）')

    # 贴图：渐隐边缘的图，最长边不超过 2048，宽高取 4 的倍数（块压缩）
    src = panel_source(img, recipe)
    k = min(1.0, PANEL_MAX / max(src.size))
    w = max(4, int(round(src.width * k / 4)) * 4)
    h = max(4, int(round(src.height * k / 4)) * 4)
    piece = src.resize((w, h), Image.LANCZOS)
    tp = int(getattr(scene_af, 'target_platform', 0) or 0)
    fmt = 47 if tp in (13,) else 12              # 手机 ETC2_RGBA8，电脑 DXT5
    if cancel is not None and cancel.is_set():
        from .usm import Cancelled
        raise Cancelled()
    data = encode_image(piece, fmt)

    # 摆放：相机前方 d 处，正对相机；高度 = 画面高 × size%，中心按 px/py 偏移
    r_cam = _rot_only(cam)
    pos_cam = cam[:3, 3]
    d = _panel_depth(env, cam, near)
    view_h = 2 * d * math.tan(math.radians(fov) / 2)
    view_w = view_h * 16 / 9
    left, top, pw, ph = panel_rect(view_w, view_h, w / h, recipe)
    ox = left + pw / 2 - view_w / 2
    oy = view_h / 2 - (top + ph / 2)
    center = pos_cam + r_cam @ np.array([ox, oy, d])
    quat = _mat_quat(r_cam)

    def new(af, template, tree):
        o = copy.copy(template)
        o.path_id = max(af.objects) + 1
        af.objects[o.path_id] = o
        o.save_typetree(tree)
        return o.path_id

    def ref(fid, pid):
        return {'m_FileID': fid, 'm_PathID': pid}

    # 贴图、材质放在 sharedAssets（和场景其它资源一起），物体放在场景文件
    t = tex_tpl.read_typetree()
    t.update({'m_Name': PANEL, 'm_ForcedFallbackFormat': 4, 'm_DownscaleFallback': False,
              'm_IsAlphaChannelOptional': False, 'm_Width': w, 'm_Height': h, 'm_CompleteImageSize': len(data),
              'm_MipsStripped': 0, 'm_TextureFormat': fmt, 'm_MipCount': 1, 'm_IsReadable': False,
              'm_StreamingMipmaps': False, 'm_ImageCount': 1, 'm_TextureDimension': 2, 'm_LightmapFormat': 0,
              'm_ColorSpace': 1, 'image data': data, 'm_StreamData': {'offset': 0, 'size': 0, 'path': ''}})
    t['m_TextureSettings'] = dict(t['m_TextureSettings'], m_FilterMode=1, m_Aniso=1, m_MipBias=0.0,
                                  m_WrapU=1, m_WrapV=1, m_WrapW=1)
    if 'm_PlatformBlob' in t:
        t['m_PlatformBlob'] = b'' if isinstance(t['m_PlatformBlob'], (bytes, bytearray)) else []
    tex_id = new(shared_af, tex_tpl, t)

    m = mats[0].read_typetree()
    m.update({'m_Name': PANEL, 'm_Shader': ref(i_shader, shader_pid), 'm_ValidKeywords': [],
              'm_InvalidKeywords': [], 'm_LightmapFlags': 4, 'm_EnableInstancingVariants': False,
              'm_DoubleSidedGI': False, 'm_CustomRenderQueue': 3100, 'stringTagMap': [], 'disabledShaderPasses': []})
    props = m['m_SavedProperties']
    props['m_TexEnvs'] = [('_MainTex', {'m_Texture': ref(0, tex_id), 'm_Scale': {'x': 1.0, 'y': 1.0},
                                        'm_Offset': {'x': 0.0, 'y': 0.0}})]
    for key in ('m_Ints', 'm_Floats', 'm_Colors'):
        if key in props:
            props[key] = []
    if 'm_BuildTextureStacks' in m:
        m['m_BuildTextureStacks'] = []
    mat_id = new(shared_af, mats[0], m)

    base = max(scene_af.objects) + 1
    go_id, tr_id, mf_id, mr_id = base, base + 1, base + 2, base + 3
    g = tpl['GameObject'].read_typetree()
    g.update({'m_Component': [{'component': ref(0, x)} for x in (tr_id, mf_id, mr_id)], 'm_Layer': 8,
              'm_Name': PANEL, 'm_Tag': 0, 'm_IsActive': True})
    tt = tpl['Transform'].read_typetree()
    tt.update({'m_GameObject': ref(0, go_id),
               'm_LocalRotation': dict(zip('xyzw', (float(x) for x in quat))),
               'm_LocalPosition': dict(zip('xyz', (float(x) for x in center))),
               'm_LocalScale': {'x': float(pw), 'y': float(ph), 'z': 1.0},
               'm_Children': [], 'm_Father': ref(0, 0)})
    f = tpl['MeshFilter'].read_typetree()
    f.update({'m_GameObject': ref(0, go_id), 'm_Mesh': ref(i_default, QUAD_PID)})
    rr = tpl['MeshRenderer'].read_typetree()
    rr.update({'m_GameObject': ref(0, go_id), 'm_Enabled': True, 'm_CastShadows': 0, 'm_ReceiveShadows': 0,
               'm_DynamicOccludee': 0, 'm_StaticShadowCaster': 0, 'm_LightProbeUsage': 0,
               'm_ReflectionProbeUsage': 0, 'm_LightmapIndex': 65535, 'm_LightmapIndexDynamic': 65535,
               'm_StaticBatchInfo': {'firstSubMesh': 0, 'subMeshCount': 0}, 'm_StaticBatchRoot': ref(0, 0),
               'm_ProbeAnchor': ref(0, 0), 'm_LightProbeVolumeOverride': ref(0, 0), 'm_SortingOrder': 0,
               'm_Materials': [ref(i_shared, mat_id)]})
    for key in ('m_AdditionalVertexStreams', 'm_EnlightenVertexStream'):
        if key in rr:
            rr[key] = ref(0, 0)
    for template, tree in ((tpl['GameObject'], g), (tpl['Transform'], tt), (tpl['MeshFilter'], f),
                           (tpl['MeshRenderer'], rr)):
        new(scene_af, template, tree)
    out = env.file.save(packer='lz4')
    check = UnityPy.load(out)
    if not any(o.type.name == 'GameObject' and o.read().m_Name == PANEL for o in check.objects):
        raise RuntimeError('改写后的场景里没有找到新加的面片')
    return out


def _sample(rgb, mx, my):
    try:
        import cv2
        return cv2.remap(rgb, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    except ImportError:
        pass
    # 没有 OpenCV（手机版，以及电脑 exe：打包时排除了 OpenCV）：双线性插值。
    # 2026-12-13 提速：以前每 128 行就把整张原图转一次浮点（2730×1535 的图每次 67 MB，6 个面 192 次），
    # 一个场地 4096 天空盒要 23 秒；现在只取用到的四个邻点再转浮点，公式和运算顺序不变，结果逐字节一样
    h, w = rgb.shape[:2]
    x0 = np.floor(mx).astype(np.int32)
    y0 = np.floor(my).astype(np.int32)
    fx = (mx - x0)[..., None]
    fy = (my - y0)[..., None]
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    x0 = np.clip(x0, 0, w - 1)
    y0 = np.clip(y0, 0, h - 1)
    f = lambda yy, xx: rgb[yy, xx].astype(np.float32)
    top = f(y0, x0) * (1 - fx) + f(y0, x1) * fx
    bot = f(y1, x0) * (1 - fx) + f(y1, x1) * fx
    return np.clip(top * (1 - fy) + bot * fy + 0.5, 0, 255).astype(np.uint8)


def project_faces(img, basis, fov, size, fmt, cancel=None):
    """把图片按相机投影到立方体贴图的六个面，按贴图格式 fmt 编码后拼在一起。"""
    from .texfit import encode_image
    rgb = np.ascontiguousarray(np.asarray(img if img.mode == 'RGBA' else img.convert('RGBA')))
    h, w = rgb.shape[:2]
    axis = (np.arange(size, dtype=np.float32) + 0.5) * 2 / size - 1
    tan = math.tan(math.radians(fov) / 2)
    basis = basis.astype(np.float32)
    faces = [None] * 6

    def strip(job):
        face, row = job
        if cancel is not None and cancel.is_set():
            from .usm import Cancelled
            raise Cancelled()
        u, v = np.meshgrid(axis, axis[row:row + 128])
        one = np.ones_like(u)
        xyz = [(one, -v, -u), (-one, -v, u), (u, one, v), (u, -one, -v), (u, -v, one), (-u, -v, -one)][face]
        d = np.stack(xyz, -1) @ basis
        depth = np.maximum(d[..., 2], 1e-4) * tan
        mx = np.clip((0.5 + d[..., 0] / (2 * depth * w / h)) * w, 0, w - 1).astype(np.float32)
        my = np.clip((0.5 - d[..., 1] / (2 * depth)) * h, 0, h - 1).astype(np.float32)
        faces[face][row:row + 128] = _sample(rgb, mx, my)

    def encode(face):
        # encode_image 按 2D 贴图的习惯会上下翻转（Unity 2D 贴图从最下一行存起）；立方体贴图的面要从最上一行存起
        # （和 Atelier 直接用 etcpak 编码一致），先翻一次抵消
        return encode_image(Image.fromarray(faces[face], 'RGBA').transpose(Image.FLIP_TOP_BOTTOM), fmt)
    # 六个面、每面按 128 行切条，互不相关，多线程同时算（numpy/OpenCV 计算时放开 GIL；2026-12-13 提速：
    # 4096 天空盒 23 秒 → 见提交说明）。手机内存小、核少，两个线程
    import os
    from concurrent.futures import ThreadPoolExecutor
    n = max(2, min(16, (os.cpu_count() or 2) - 2)) if os.name == 'nt' else 2
    with ThreadPoolExecutor(max_workers=n) as ex:
        parts = []
        for group in ((0, 1), (2, 3), (4, 5)):        # 两面一批：六面 4096 的图同时在内存里要 400 MB（2026-12-20）
            for f in group:
                faces[f] = np.empty((size, size, 4), np.uint8)
            list(ex.map(strip, [(f, r) for f in group for r in range(0, size, 128)]))
            parts += ex.map(encode, group)            # map 按面的顺序返回，拼起来和逐个算一样
            for f in group:
                faces[f] = None
    return b''.join(parts)


def _cube_format(env):
    """立方体贴图用的格式：电脑版 DXT1（10），手机版 ETC2_RGB（45）。按场景包的目标平台判断。"""
    try:
        tp = int(getattr(env.objects[0].assets_file, 'target_platform', 0) or 0)
    except Exception:
        tp = 0
    return 45 if tp in (13,) else 10


def rebuild_scene(plain, img, basis, fov, shader_ref, size=None, cancel=None, face_cache=None):
    """改写一个战场场景：天空盒换成这张图，其它渲染器全关。返回新的场景包（LZ4）。
    face_cache：同一个场地的两个场景共用投影结果（{(尺寸, 格式): 数据}）。"""
    env = UnityPy.load(plain)
    rs = next(o for o in env.objects if o.type.name == 'RenderSettings')
    ptr = rs.read().m_SkyboxMaterial
    af = rs.assets_file
    if ptr.m_FileID:
        # 材质在同一个包的另一个文件里（如 sharedassets）：按外部引用的文件名找
        name = af.externals[ptr.m_FileID - 1].path.replace('\\', '/').split('/')[-1].lower()
        af = next((o.assets_file for o in env.objects
                   if o.assets_file.name.lower() == name and o.path_id == ptr.m_PathID), None)
        if af is None:
            raise ValueError('场景的天空盒材质不在场景包里')
    src = af.objects[ptr.m_PathID]
    cubes = [o for o in af.objects.values() if o.type.name == 'Cubemap']
    if not cubes:
        raise ValueError('场景里没有立方体贴图可以借用')
    cube = next((o for o in cubes if o.read().m_Name == BACKDROP), None)
    if cube is None:
        cube = copy.copy(cubes[0])
        cube.path_id = max(af.objects) + 1
        af.objects[cube.path_id] = cube
    tex = cube.read()
    size = size or (4096 if img.width > 1600 else 2048)
    fmt = _cube_format(env)
    tex.m_Name = BACKDROP
    tex.m_Width = tex.m_Height = size
    tex.m_ColorSpace = 1
    tex.m_TextureFormat = fmt
    tex.m_MipCount = 1
    tex.m_ImageCount = 6
    fkey = (size, fmt)
    if face_cache is not None and fkey in face_cache:
        faces = face_cache[fkey]
    else:
        faces = project_faces(img, basis, fov, size, fmt, cancel)
        if face_cache is not None:
            face_cache[fkey] = faces
    tex.image_data = faces
    tex.m_CompleteImageSize = size * size // 2
    tex.m_StreamData.path = ''
    tex.m_StreamData.size = 0
    tex.m_StreamData.offset = 0
    tex.save()
    cab, shader_pid = shader_ref
    idx = next((i for i, e in enumerate(af.externals, 1) if e.path.replace('\\', '/').split('/')[-1].lower() == cab.lower()),
               None)
    if idx is None:
        raise ValueError('场景没有引用 shader 包，没法换天空盒着色器')
    tree = src.read_typetree()
    tree['m_Shader'] = {'m_FileID': idx, 'm_PathID': shader_pid}
    props = tree['m_SavedProperties']
    props['m_TexEnvs'] = [('_Tex', {'m_Texture': {'m_FileID': 0, 'm_PathID': cube.path_id},
                                    'm_Scale': {'x': 1.0, 'y': 1.0}, 'm_Offset': {'x': 0.0, 'y': 0.0}})]
    props['m_Floats'] = [('_Exposure', 1.0), ('_Rotation', 0.0)]
    props['m_Colors'] = [('_Tint', {'r': 0.5, 'g': 0.5, 'b': 0.5, 'a': 1.0})]
    src.save_typetree(tree)
    for o in env.objects:
        if o.type.name in RENDERERS:
            r = o.read()
            if getattr(r, 'm_Enabled', False):
                r.m_Enabled = False
                r.save()
    out = env.file.save(packer='lz4')
    check = UnityPy.load(out)
    if not any(o.type.name == 'Cubemap' and o.read().m_Width == size for o in check.objects):
        raise RuntimeError('改写后的场景里没有找到新的天空盒贴图')
    return out


def preview(img, recipe, aspect=740 / 416, width=740):
    """界面预览用：按构图裁出来的图（PNG 字节）。"""
    out = crop(img, aspect, recipe)
    out.thumbnail((width, round(width / aspect)), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, 'PNG')
    return buf.getvalue()


def norm_stages(d):
    """战场背景设置统一成 {str 场地 ID: {'sid': int, 'file': str, 'sha1': str, 'zoom', 'x', 'y', 'white'}}。"""
    out = {}
    if not isinstance(d, dict):
        return out
    for k in sorted(d, key=lambda x: int(x) if str(x).isdigit() else 0):
        v = d.get(k)
        if not isinstance(v, dict) or not v.get('file') or not v.get('sha1'):
            continue
        try:
            sid = int(v.get('sid', k))
        except (TypeError, ValueError):
            continue
        out[str(sid)] = dict({'sid': sid, 'file': str(v['file']), 'sha1': str(v['sha1'])}, **norm_recipe(v))
    return out


def stages_sig(d):
    """比较用：只看场地、图片摘要和构图。"""
    return [(k, v['sha1'], v['zoom'], v['x'], v['y'], v['white']) + tuple(v.get(x) for x in ('mode',) + PANEL_KEYS)
            for k, v in norm_stages(d).items()]


# ------------------------------------------------------------ 场景互换（2026-12-12）
# 用户：「场景间能互相替换，把场景 1 替换成芙莉莲联动场景」。
# 游戏对战时按场地编号查主数据 BattleFieldMaster（[0]场地 [1]开始 [2]结束 [3]SceneId [4]BGM），
# 场景（Scenes/BGb{SceneId}…）、场景音效（Sound/BGb{SceneId}_Sound）、开场转场音效、低画质场景、开场演出
# 都按 [3] SceneId 加载（View.bytes：LoadBattleField / LoadLowQualityField / BattleStartDirectionInfo /
# BattleStartTimelineNotifyAsync），BGM 按 [4]（BattleBgmController.GetBgmId）。
# 所以把目标场地那一行的 [3]（和可选的 [4]）改成来源场景的，就整套换过去了：不搬场景文件、不改游戏代码。
# 同一个场景的变体场地（芙莉莲 1051～1055 都是场景 502，只差 BGM）正好给出这个场景能用的几首 BGM。
FIELD_TABLE = 'BattleFieldMaster'
FIELD_NAMES = {502: '芙莉莲联动'}          # 游戏的选场地界面只有封面图没有名字；用户提过的才标


def norm_stage_swaps(d):
    """场景互换配置：{目标场地(str): {'scene': 来源场景(int), 'bgm': BGM 名（'' = 保持目标场地原来的）}}。"""
    out = {}
    if not isinstance(d, dict):
        return out
    for k, v in d.items():
        try:
            t = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, dict):
            sc, bgm = v.get('scene'), v.get('bgm')
        else:
            sc, bgm = v, ''
        try:
            sc = int(sc)
        except (TypeError, ValueError):
            continue
        bgm = str(bgm or '')
        if not all(c.isalnum() or c == '_' for c in bgm) or len(bgm) > 64:
            bgm = ''
        if t > 0 and sc > 0:
            out[str(t)] = {'scene': sc, 'bgm': bgm}
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def field_rows(mm):
    """原版 BattleFieldMaster：{场地: (SceneId, BGM)}。没有这张表（国际服旧版等）返回空。"""
    if FIELD_TABLE not in mm.header:
        return {}
    out = {}
    for r in mm.original_table(FIELD_TABLE):
        try:
            out[int(r[0])] = (int(r[3]), str(r[4]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def scene_bgms(fields):
    """每个场景在游戏里配过的 BGM（按场地编号排序、去重）：{SceneId: [BGM…]}，第一首是场景自己那个场地的。"""
    out = {}
    for fid in sorted(fields, key=lambda f: (f != fields[f][0], f)):
        sc, bgm = fields[fid]
        lst = out.setdefault(sc, [])
        if bgm and bgm not in lst:
            lst.append(bgm)
    return out


def apply_swaps(mm, swaps, scenes_ok=None):
    """把场景互换写进主数据。scenes_ok：可用的来源场景（场景文件已下载），None = 不检查。
    返回 (改了几行, 跳过的 [(目标, 原因)])。"""
    swaps = norm_stage_swaps(swaps)
    if not swaps or FIELD_TABLE not in mm.header:
        return 0, [(int(k), '游戏主数据里没有场地表') for k in swaps]
    fields = field_rows(mm)
    bgms = {b for _s, b in fields.values()}
    scenes = {s for s, _b in fields.values()} | set(scenes_ok or ())
    tab = mm.table(FIELD_TABLE)
    n, skipped = 0, []
    seen = set()
    for r in tab:
        k = str(r[0])
        s = swaps.get(k)
        if not s:
            continue
        seen.add(k)
        if s['scene'] not in scenes or (scenes_ok is not None and s['scene'] not in scenes_ok):
            skipped.append((int(k), f'场景 {s["scene"]} 没有下载'))
            continue
        orig = fields.get(int(r[0]))
        bgm = s['bgm'] if s['bgm'] in bgms else (orig[1] if orig else r[4])
        if r[3] != s['scene'] or r[4] != bgm:
            r[3], r[4] = s['scene'], bgm
            n += 1
    skipped += [(int(k), '游戏里没有这个场地') for k in swaps if k not in seen]
    if n:
        mm.set_table(FIELD_TABLE, tab, high=True)
    return n, skipped
