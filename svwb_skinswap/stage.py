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

VER = 'stage-2026.12.06-1'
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


def norm_recipe(v):
    """构图参数：zoom 1～5（放大倍数），x/y 0～1（裁剪框在原图里的位置），white 0～100（和白色混合的程度）。"""
    v = v if isinstance(v, dict) else {}

    def num(k, lo, hi, d):
        try:
            x = float(v.get(k, d))
        except (TypeError, ValueError):
            x = d
        return min(hi, max(lo, x)) if x == x else d
    return {'zoom': round(num('zoom', 1, 5, 1), 3), 'x': round(num('x', 0, 1, 0.5), 3),
            'y': round(num('y', 0, 1, 0.5), 3), 'white': round(num('white', 0, 100, 0))}


def crop(img, aspect, recipe):
    """按构图参数从原图里裁出宽高比为 aspect 的一块（和 Atelier 的 source_crop 一样）。返回 RGB 图。"""
    r = norm_recipe(recipe)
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


def camera(plain):
    """战场相机的朝向（3×3，相机坐标 → 世界坐标）和竖直视角。"""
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


def sky_shader(plain):
    """shader 包里 Skybox/Cubemap 着色器的位置：(包内文件名 CAB-…, path_id)。"""
    env = UnityPy.load(plain)
    for o in env.objects:
        if o.type.name == 'Shader':
            try:
                if o.read().m_ParsedForm.m_Name == 'Skybox/Cubemap':
                    return o.assets_file.name, o.path_id
            except Exception:
                pass
    raise ValueError('shader 包里没有天空盒着色器 Skybox/Cubemap')


def _sample(rgb, mx, my):
    try:
        import cv2
        return cv2.remap(rgb, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    except ImportError:
        pass
    # 没有 OpenCV（手机版）：双线性插值
    h, w = rgb.shape[:2]
    x0 = np.floor(mx).astype(np.int32)
    y0 = np.floor(my).astype(np.int32)
    fx = (mx - x0)[..., None]
    fy = (my - y0)[..., None]
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    x0 = np.clip(x0, 0, w - 1)
    y0 = np.clip(y0, 0, h - 1)
    f = rgb.astype(np.float32)
    top = f[y0, x0] * (1 - fx) + f[y0, x1] * fx
    bot = f[y1, x0] * (1 - fx) + f[y1, x1] * fx
    return np.clip(top * (1 - fy) + bot * fy + 0.5, 0, 255).astype(np.uint8)


def project_faces(img, basis, fov, size, fmt, cancel=None):
    """把图片按相机投影到立方体贴图的六个面，按贴图格式 fmt 编码后拼在一起。"""
    from .texfit import encode_image
    rgb = np.ascontiguousarray(np.asarray(img.convert('RGBA')))
    h, w = rgb.shape[:2]
    axis = (np.arange(size, dtype=np.float32) + 0.5) * 2 / size - 1
    tan = math.tan(math.radians(fov) / 2)
    basis = basis.astype(np.float32)
    parts = []
    for face in range(6):
        pixels = np.empty((size, size, 4), np.uint8)
        for row in range(0, size, 128):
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
            pixels[row:row + 128] = _sample(rgb, mx, my)
        # encode_image 按 2D 贴图的习惯会上下翻转（Unity 2D 贴图从最下一行存起）；立方体贴图的面要从最上一行存起
        # （和 Atelier 直接用 etcpak 编码一致），先翻一次抵消
        parts.append(encode_image(Image.fromarray(pixels, 'RGBA').transpose(Image.FLIP_TOP_BOTTOM), fmt))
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
    return [(k, v['sha1'], v['zoom'], v['x'], v['y'], v['white']) for k, v in norm_stages(d).items()]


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
