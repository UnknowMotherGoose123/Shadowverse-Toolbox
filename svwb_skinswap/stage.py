"""战场背景替换：把一张图片做成对战场地的背景。

做法参考「影之工坊（Shadowverse Atelier）」的天空盒替换（2026-12-06 分析它的 reduced_stage / battle_stages 模块）：
- 游戏对战时加载的场景是 `Scenes/BGb{场地:05}{_FullBake 或空}{_Reduction}`。游戏代码 BattleViewUtil.GetFieldSceneName
  里 GetReductionSceneSuffix() 不带参数时永远返回 `_Reduction`，`_FullBake` 看设置「全烘焙背景」，
  所以只要改 `_Reduction` 和 `_FullBake_Reduction` 两个场景。
- 把场景里所有渲染器关掉，在战场相机四周放六块面片围成盒子，按相机的视角把图片投影到六个面上，
  从相机看过去正好铺满屏幕；镜头晃动、转动也不会露边。
- 2026-12-21 以前是换天空盒（Skybox/Cubemap），会全黑：国服改过的渲染器 CustomRenderer.Setup 里，服务器开关
  IS_RENDERER_FIX（响应头 channel_switch 第 23 位）打开时不画天空盒，底色是黑的。所以不能再靠天空盒。
- 低画质时游戏直接显示 2D 图 Battle/Textures/FieldLow|FieldSuperLow/Field{场地:02}，也一起换成这张图。
新文件可能比原文件大，要打开「允许写入比原文件大的文件」。"""
import copy
import io
import math

import numpy as np
from PIL import Image
from .unitypy import UnityPy
from . import errlog

VER = 'stage-2026.12.26-1'      # 12-21：铺满改用面片盒子（不靠天空盒）、关掉场景的调色和雾、国际服能用；12-26：抬高泛光阈值
COVER = 'UI/BattleStage/utx_pict_stage_{}'
SCENES = ('Scenes/BGb{:05d}_Reduction', 'Scenes/BGb{:05d}_FullBake_Reduction')
FLATS = ('Battle/Textures/FieldLow/Field{:02d}', 'Battle/Textures/FieldSuperLow/Field{:02d}')
CAMERA = 'Work/FieldTest/BattleViewCameraSetting/BattleView_BGb{:05d}'
SHADER = 'shader'
BOX = 'CraftStageBox'
FOV = 60.0                       # 战场相机的竖直视角（读不到相机时用）
RENDERERS = ('MeshRenderer', 'SkinnedMeshRenderer', 'ParticleSystemRenderer', 'TrailRenderer', 'LineRenderer',
             'Terrain', 'BillboardRenderer')
# 场景自带的后处理调色（2026-12-21）：战场相机会对整个画面做一遍。4 号场地是曝光 -2、对比度 +30，
# 按公式中灰 118 只剩 21、白色也只有 122，稍暗的图看上去就是全黑，所以铺满时关掉。泛光另外处理，见 _tame_bloom
GRADING = frozenset(('ColorAdjustments', 'Tonemapping', 'LiftGammaGain', 'WhiteBalance', 'DepthOfField', 'Vignette',
                     'ShadowsMidtonesHighlights', 'SplitToning', 'ColorCurves', 'ChannelMixer', 'ChromaticAberration'))
# 泛光的亮度阈值（2026-12-26）：场景自带多在 0.3～1.25，图片里亮的地方会触发泛光，散开后整个画面蒙上一层白。
# 游戏换算成线性值 1.4^2.2 ≈ 2.1，从它的一半开始起作用，所以不超过 1 的图片碰不到，更亮的特效仍然发光
BLOOM_THRESHOLD = 1.4
FOG_OWNERS = ('LightEnvironment', 'SceneEnvironment')
FOG_FAR = (9000.0, 10000.0)
MESH_SWITCHER = 'Wizard2BattleMeshSwitcher'      # 按画质设置把一部分网格重新显示出来的组件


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
    """按构图参数从原图里裁出宽高比为 aspect 的一块（和 Atelier 的 source_crop 一样）。返回 RGB 图；原图是 RGBA 的保留透明度。"""
    r = norm_recipe(recipe)
    if img.mode not in ('RGB', 'RGBA'):
        img = img.convert('RGB')
    w = min(img.width, img.height * aspect) / r['zoom']
    h = w / aspect
    left = (img.width - w) * r['x']
    top = (img.height - h) * r['y']
    size = (max(1, round(w)), max(1, round(h)))
    out = img.resize(size, Image.LANCZOS, box=(left, top, min(img.width, left + w), min(img.height, top + h)))
    if r['white']:
        alpha = out.getchannel('A') if out.mode == 'RGBA' else None
        out = Image.blend(out, Image.new(out.mode, size, 'white'), r['white'] / 100)
        if alpha is not None:
            out.putalpha(alpha)                  # 只把颜色变白，透明的地方还是透明
    return out


def _quat(q):
    x, y, z, w = q.x, q.y, q.z, q.w
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def find_shader(plain, name):
    """shader 包里某个着色器的位置：(包内文件名 CAB-…, path_id)。"""
    env = UnityPy.load(plain)
    for o in env.objects:
        if o.type.name == 'Shader':
            try:
                if o.read().m_ParsedForm.m_Name == name:
                    return o.assets_file.name, o.path_id
            except Exception:
                errlog.note()
    raise ValueError(f'shader 包里没有着色器 {name}')


# ------------------------------------------------------------ 战场相机的实际位置（2026-12-13）
# 游戏对战时 BattleView.SetFieldCameraPosRotFromField 调 FieldBase.SetFieldCamera(战场相机的父物体 CameraRoot)：
# CameraRoot 的局部位置/角度换成场景里 FieldBase 组件（Field01、Field00502…）的 _cameraPosition/_cameraRotation
# （_bgCameraAspectSettings 按屏幕宽高比另给位置，场景里一般是空的）。预制体 BattleView_BGb{场地} 里的 CameraRoot
# 只是编辑时的值：1～7 号和场景里一样，芙莉莲 502 等不一样。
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
            errlog.note()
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
                errlog.note()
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


def camera_fixed(override):
    """没有相机预设时（国际服）用的战场相机，返回值和 camera_world 一样。固定部分是国服 13 个场地的预制体里读出来的
    （全都相同，也和两服 Scenes/Battle 场景里的一致），场地之间的差别只在 override = field_override(场景)。"""
    if not override:
        raise ValueError('读不到这个场地的镜头位置')
    m = (_trs((0, 0, 0), np.eye(3), [1 / 512] * 3) @ _trs((0, -200, -950), _euler((-10, 0, 0)), [1, 1, 1])
         @ _trs(override[0], _euler(override[1]), [1, 1, 1]))
    return m, FOV, 0.3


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
# 自定义背景的一种选项：一张图放在正中心，只盖住对战场地的一部分。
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
            errlog.note()
            continue
    if not depths:
        return near * 6
    d = float(np.percentile(depths, 10)) * 0.8
    d = min(max(d, near * 3), float(np.median(depths)) * 0.5)
    return max(d, near * 1.5)


def _ref(fid, pid):
    return {'m_FileID': fid, 'm_PathID': pid}


class _Quads:
    """往场景里加贴图面片：内置 Quad 网格 + 无光照透明材质，物体放在战场相机画的第 8 层。
    照着场景里现成的物体复制一份再改；贴图、材质放在 sharedAssets（和场景其它资源一起），物体放在场景文件。"""

    def __init__(self, env, shader_ref):
        rend = next((o for o in env.objects if o.type.name == 'MeshRenderer'), None)
        self.mat_tpl = next((o for o in env.objects if o.type.name == 'Material'), None)
        if rend is None or self.mat_tpl is None:
            raise ValueError('场景里没有可以参照的渲染物体')
        self.scene, self.shared = rend.assets_file, self.mat_tpl.assets_file
        self.tex_tpl = next((o for o in self.shared.objects.values() if o.type.name == 'Texture2D'), None)
        if self.tex_tpl is None:
            raise ValueError('场景里没有可以参照的贴图')
        self.tpl = {k: next((o for o in self.scene.objects.values() if o.type.name == k), None)
                    for k in ('GameObject', 'Transform', 'MeshFilter', 'MeshRenderer')}
        if not all(self.tpl.values()):
            raise ValueError('场景里缺少可以参照的物体')
        cab, self.shader_pid = shader_ref
        self.i_shared = _ext_index(self.scene, self.shared.name) if self.scene is not self.shared else 0
        self.i_default = _ext_index(self.scene, 'unity default resources')
        self.i_shader = _ext_index(self.shared, cab)
        if self.i_shared is None or self.i_default is None or self.i_shader is None:
            raise ValueError('场景没有引用需要的资源文件（内置网格或 shader 包），这个场地不能用自定义背景图')
        if any(o.type.name == 'GameObject' and o.read().m_Name.startswith((PANEL, BOX)) for o in self.scene.objects.values()):
            raise ValueError('场景里已经有自定义背景面片了（读到的不是原版场景）')
        self.mobile = int(getattr(self.scene, 'target_platform', 0) or 0) == 13

    @staticmethod
    def _new(af, template, tree):
        o = copy.copy(template)
        o.path_id = max(af.objects) + 1
        af.objects[o.path_id] = o
        o.save_typetree(tree)
        return o.path_id

    def add(self, name, data, w, h, fmt, center, rot, sx, sy, queue):
        """data：编码好的贴图；center/rot：面片中心和朝向（世界坐标）；sx/sy：宽高；queue：渲染队列。"""
        t = self.tex_tpl.read_typetree()
        t.update({'m_Name': name, 'm_ForcedFallbackFormat': 4, 'm_DownscaleFallback': False,
                  'm_IsAlphaChannelOptional': False, 'm_Width': w, 'm_Height': h, 'm_CompleteImageSize': len(data),
                  'm_MipsStripped': 0, 'm_TextureFormat': fmt, 'm_MipCount': 1, 'm_IsReadable': False,
                  'm_StreamingMipmaps': False, 'm_ImageCount': 1, 'm_TextureDimension': 2, 'm_LightmapFormat': 0,
                  'm_ColorSpace': 1, 'image data': data, 'm_StreamData': {'offset': 0, 'size': 0, 'path': ''}})
        t['m_TextureSettings'] = dict(t['m_TextureSettings'], m_FilterMode=1, m_Aniso=1, m_MipBias=0.0,
                                      m_WrapU=1, m_WrapV=1, m_WrapW=1)
        if 'm_PlatformBlob' in t:
            t['m_PlatformBlob'] = b'' if isinstance(t['m_PlatformBlob'], (bytes, bytearray)) else []
        tex_id = self._new(self.shared, self.tex_tpl, t)

        m = self.mat_tpl.read_typetree()
        m.update({'m_Name': name, 'm_Shader': _ref(self.i_shader, self.shader_pid), 'm_ValidKeywords': [],
                  'm_InvalidKeywords': [], 'm_LightmapFlags': 4, 'm_EnableInstancingVariants': False,
                  'm_DoubleSidedGI': False, 'm_CustomRenderQueue': queue, 'stringTagMap': [], 'disabledShaderPasses': []})
        props = m['m_SavedProperties']
        props['m_TexEnvs'] = [('_MainTex', {'m_Texture': _ref(0, tex_id), 'm_Scale': {'x': 1.0, 'y': 1.0},
                                            'm_Offset': {'x': 0.0, 'y': 0.0}})]
        for key in ('m_Ints', 'm_Floats', 'm_Colors'):
            if key in props:
                props[key] = []
        if 'm_BuildTextureStacks' in m:
            m['m_BuildTextureStacks'] = []
        mat_id = self._new(self.shared, self.mat_tpl, m)

        base = max(self.scene.objects) + 1
        go_id, tr_id, mf_id, mr_id = base, base + 1, base + 2, base + 3
        g = self.tpl['GameObject'].read_typetree()
        g.update({'m_Component': [{'component': _ref(0, x)} for x in (tr_id, mf_id, mr_id)], 'm_Layer': 8,
                  'm_Name': name, 'm_Tag': 0, 'm_IsActive': True})
        tt = self.tpl['Transform'].read_typetree()
        tt.update({'m_GameObject': _ref(0, go_id),
                   'm_LocalRotation': dict(zip('xyzw', (float(x) for x in _mat_quat(rot)))),
                   'm_LocalPosition': dict(zip('xyz', (float(x) for x in center))),
                   'm_LocalScale': {'x': float(sx), 'y': float(sy), 'z': 1.0},
                   'm_Children': [], 'm_Father': _ref(0, 0)})
        f = self.tpl['MeshFilter'].read_typetree()
        f.update({'m_GameObject': _ref(0, go_id), 'm_Mesh': _ref(self.i_default, QUAD_PID)})
        rr = self.tpl['MeshRenderer'].read_typetree()
        rr.update({'m_GameObject': _ref(0, go_id), 'm_Enabled': True, 'm_CastShadows': 0, 'm_ReceiveShadows': 0,
                   'm_DynamicOccludee': 0, 'm_StaticShadowCaster': 0, 'm_LightProbeUsage': 0,
                   'm_ReflectionProbeUsage': 0, 'm_LightmapIndex': 65535, 'm_LightmapIndexDynamic': 65535,
                   'm_StaticBatchInfo': {'firstSubMesh': 0, 'subMeshCount': 0}, 'm_StaticBatchRoot': _ref(0, 0),
                   'm_ProbeAnchor': _ref(0, 0), 'm_LightProbeVolumeOverride': _ref(0, 0), 'm_SortingOrder': 0,
                   'm_Materials': [_ref(self.i_shared, mat_id)]})
        for key in ('m_AdditionalVertexStreams', 'm_EnlightenVertexStream'):
            if key in rr:
                rr[key] = _ref(0, 0)
        for k, tree in (('GameObject', g), ('Transform', tt), ('MeshFilter', f), ('MeshRenderer', rr)):
            self._new(self.scene, self.tpl[k], tree)


def _tame_bloom(env):
    """抬高泛光阈值，图片不会泛白。不能只关掉泛光或把强度改成 0：游戏进对战时会重新打开并改写强度
    （BattleVolumeController.FadeBattleBloom），但不改阈值。"""
    for o in env.objects:
        if o.type.name == 'MonoBehaviour' and _script_name(o) == 'Bloom':
            t = o.read_typetree()
            p = t.get('threshold')
            if p and not (p.get('m_OverrideState') and p['m_Value'] >= BLOOM_THRESHOLD):
                t['threshold'] = dict(p, m_OverrideState=type(p['m_OverrideState'])(1), m_Value=BLOOM_THRESHOLD)
                o.save_typetree(t)


def _save_checked(env, name, count):
    """存成新的场景包（LZ4），重新读一遍确认面片都在。"""
    out = env.file.save(packer='lz4')
    if sum(o.type.name == 'GameObject' and o.read().m_Name.startswith(name) for o in UnityPy.load(out).objects) != count:
        raise RuntimeError('改写后的场景里没有找到新加的面片')
    return out


def add_panel(plain, img, cam, fov, near, shader_ref, recipe, cancel=None):
    """在战场场景里加「中间一块」：img 是原图（RGB/RGBA），按 recipe 的 size/px/py/feather/opacity 摆放。
    cam = camera_world 的结果。返回新的场景包（LZ4）。"""
    from .texfit import encode_image
    env = UnityPy.load(plain)
    quads = _Quads(env, shader_ref)
    _tame_bloom(env)
    # 贴图：渐隐边缘的图，最长边不超过 2048，宽高取 4 的倍数（块压缩）
    src = panel_source(img, recipe)
    k = min(1.0, PANEL_MAX / max(src.size))
    w = max(4, int(round(src.width * k / 4)) * 4)
    h = max(4, int(round(src.height * k / 4)) * 4)
    piece = src.resize((w, h), Image.LANCZOS)
    fmt = 47 if quads.mobile else 12             # 手机 ETC2_RGBA8，电脑 DXT5
    if cancel is not None and cancel.is_set():
        from .usm import Cancelled
        raise Cancelled()
    data = encode_image(piece, fmt)

    # 摆放：相机前方 d 处，正对相机；高度 = 画面高 × size%，中心按 px/py 偏移
    r_cam = _rot_only(cam)
    d = _panel_depth(env, cam, near)
    view_h = 2 * d * math.tan(math.radians(fov) / 2)
    view_w = view_h * 16 / 9
    left, top, pw, ph = panel_rect(view_w, view_h, w / h, recipe)
    ox = left + pw / 2 - view_w / 2
    oy = view_h / 2 - (top + ph / 2)
    quads.add(PANEL, data, w, h, fmt, cam[:3, 3] + r_cam @ np.array([ox, oy, d]), r_cam, pw, ph, 3100)
    return _save_checked(env, PANEL, 1)


def _sample(rgb, mx, my):
    try:
        import cv2
        return cv2.remap(rgb, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    except ImportError:
        pass
    # 没有 OpenCV（手机版，以及电脑 exe：打包时排除了 OpenCV）：双线性插值。
    # 2026-12-13 提速：以前每 128 行就把整张原图转一次浮点（2730×1535 的图每次 67 MB，6 个面 192 次），
    # 一个场地 4096 的图要 23 秒；现在只取用到的四个邻点再转浮点，公式和运算顺序不变，结果逐字节一样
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


def project_faces(img, fov, size, fmt, only=range(6), cancel=None):
    """把图片按相机的视角投影到盒子的六个面（相机坐标，顺序同 BOX_FACES），返回 {面: 按贴图格式 fmt 编码的数据}。
    图片以外的方向用图片边缘的颜色延伸。"""
    from .texfit import encode_image
    rgb = np.ascontiguousarray(np.asarray(img if img.mode == 'RGBA' else img.convert('RGBA')))
    h, w = rgb.shape[:2]
    axis = (np.arange(size, dtype=np.float32) + 0.5) * 2 / size - 1
    tan = math.tan(math.radians(fov) / 2)
    faces = [None] * 6

    def strip(job):
        face, row = job
        if cancel is not None and cancel.is_set():
            from .usm import Cancelled
            raise Cancelled()
        u, v = np.meshgrid(axis, axis[row:row + 128])
        one = np.ones_like(u)
        xyz = [(one, -v, -u), (-one, -v, u), (u, one, v), (u, -one, -v), (u, -v, one), (-u, -v, -one)][face]
        d = np.stack(xyz, -1)
        depth = np.maximum(d[..., 2], 1e-4) * tan
        mx = np.clip((0.5 + d[..., 0] / (2 * depth * w / h)) * w, 0, w - 1).astype(np.float32)
        my = np.clip((0.5 - d[..., 1] / (2 * depth)) * h, 0, h - 1).astype(np.float32)
        faces[face][row:row + 128] = _sample(rgb, mx, my)

    def encode(face):
        return encode_image(Image.fromarray(faces[face], 'RGBA'), fmt)
    # 六个面、每面按 128 行切条，互不相关，多线程同时算（numpy/OpenCV 计算时放开 GIL；2026-12-13 提速：
    # 4096 的图 23 秒 → 见提交说明）。手机内存小、核少，两个线程
    import os
    from concurrent.futures import ThreadPoolExecutor
    n = max(2, min(16, (os.cpu_count() or 2) - 2)) if os.name == 'nt' else 2
    with ThreadPoolExecutor(max_workers=n) as ex:
        out, only = {}, list(only)
        for group in (only[:2], only[2:4], only[4:]):  # 两面一批：六面 4096 的图同时在内存里要 400 MB（2026-12-20）
            for f in group:
                faces[f] = np.empty((size, size, 4), np.uint8)
            list(ex.map(strip, [(f, r) for f in group for r in range(0, size, 128)]))
            out.update(zip(group, ex.map(encode, group)))
            for f in group:
                faces[f] = None
    return out


def _script_name(o):
    """MonoBehaviour 的类名；读不出来返回空字符串。"""
    try:
        sc = o.read().m_Script
        return sc.read().m_ClassName if sc.m_PathID else ''
    except Exception:
        errlog.note()
        return ''


def _clear_scene(env):
    """铺满前先把场景清空：渲染器、调色、雾全关，清空会把网格重新显示出来的名单。
    雾按组件里的参数在运行时重新设置，所以场景设置和组件两边都要关；再把起点推到很远，被别的代码重新打开也没影响。"""
    for o in env.objects:
        if o.type.name in RENDERERS:
            r = o.read()
            if getattr(r, 'm_Enabled', False):
                r.m_Enabled = False
                r.save()
        elif o.type.name == 'RenderSettings':
            t = o.read_typetree()
            t.update({'m_Fog': False, 'm_LinearFogStart': FOG_FAR[0], 'm_LinearFogEnd': FOG_FAR[1]})
            o.save_typetree(t)
        elif o.type.name == 'MonoBehaviour':
            name = _script_name(o)
            if name in FOG_OWNERS:
                t = o.read_typetree()
                if '_enableFog' in t:
                    t['_enableFog'] = type(t['_enableFog'])(0)
                    if '_fogParam' in t:
                        t['_fogParam'] = dict(t['_fogParam'], x=FOG_FAR[0], y=FOG_FAR[1])
                    o.save_typetree(t)
            elif name in GRADING:
                t = o.read_typetree()
                if t.get('active'):
                    t['active'] = 0
                    o.save_typetree(t)
            elif name == MESH_SWITCHER:
                # 不能用停用组件代替：停用后游戏切画质时仍会直接调用它，把原来的网格全部恢复
                t = o.read_typetree()
                for k in ('ReductionMesh', 'HiddenOriginalMeshList', 'AnimationObjectRenderers'):
                    if k in t:
                        t[k] = []
                o.save_typetree(t)


# 盒子六个面在相机坐标里的 右/上/前（和 project_faces 的投影方向一致）；第 4 面是正前方
BOX_FACES = (((0, 0, -1), (0, 1, 0), (1, 0, 0)), ((0, 0, 1), (0, 1, 0), (-1, 0, 0)),
             ((1, 0, 0), (0, 0, -1), (0, 1, 0)), ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
             ((1, 0, 0), (0, 1, 0), (0, 0, 1)), ((-1, 0, 0), (0, 1, 0), (0, 0, -1)))
BOX_HALF = 500.0                 # 半边长（世界单位）：够远，镜头平移时画面不跟着晃；相机远裁剪面是 10000
BOX_QUEUE = 2510                 # 透明阶段里最先画，场上的特效（3000 起）盖在它上面


def rebuild_scene(plain, img, cam, fov, shader_ref, size=None, cancel=None, face_cache=None):
    """改写一个战场场景：原来的东西全关，换成围着战场相机的六块面片。cam = camera_world 的结果。返回新的场景包（LZ4）。
    face_cache：同一个场地的两个场景共用投影结果（{(尺寸, 格式): 数据}）。"""
    env = UnityPy.load(plain)
    quads = _Quads(env, shader_ref)
    _clear_scene(env)                                   # 先清空再加面片，不然新面片也被关掉
    _tame_bloom(env)
    size = size or (4096 if img.width > 1600 else 2048)
    side = min(size, 1024)                              # 画面基本都在正前方那面，其它面只有边上一窄条
    fmt = 45 if quads.mobile else 10                    # 手机 ETC2_RGB，电脑 DXT1
    faces = (face_cache or {}).get((size, fmt))
    if faces is None:
        faces = project_faces(img, fov, size, fmt, (4,), cancel)
        faces.update(project_faces(img, fov, side, fmt, (0, 1, 2, 3, 5), cancel))
        if face_cache is not None:
            face_cache[(size, fmt)] = faces
    r_cam = _rot_only(cam)
    for k, axes in enumerate(BOX_FACES):
        rot = r_cam @ np.array(axes, dtype=float).T
        n = size if k == 4 else side
        # 边长多放一点点，两面相接的地方不留缝
        quads.add(f'{BOX}{k}', faces[k], n, n, fmt, cam[:3, 3] + rot[:, 2] * BOX_HALF, rot,
                  BOX_HALF * 2.001, BOX_HALF * 2.001, BOX_QUEUE)
    return _save_checked(env, BOX, 6)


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
# 场景之间能互相替换，比如把场景 1 换成芙莉莲联动场景。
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
