"""Spine 4.2 JSON 骨骼 → 二进制 .skel（和游戏原版一样的格式）。

2026-12-10：开局「未能正常跳转至已开始的对战」查到最后是游戏在线程池里异步加载骨骼时静默失败。游戏原版 223 个立绘/模型
全是二进制 .skel（只有阿尼亚 1406 例外），工具生成的一代主战者全是 JSON、而且大 5～10 倍——游戏这条异步加载路只在二进制上
被官方用过。所以生成时改成写二进制。

格式按官方 spine-core 4.2（spine-core-42.js 的 SkeletonBinary，游戏原版文件头是 4.2.38）逐项对应；读 JSON 时的默认值、
曲线、颜色按 SkeletonJson 的规则换算，保证游戏读二进制得到的骨骼数据和读 JSON 一样（tools/skelbin_check.js 逐项比对）。
不写 nonessential 部分（编辑器才用的颜色、图标、网格边线等，原版也没有）。
"""
import struct

VERSION = '4.2.38'

INHERIT = {'normal': 0, 'onlytranslation': 1, 'norotationorreflection': 2, 'noscale': 3, 'noscaleorreflection': 4}
BLEND = {'normal': 0, 'additive': 1, 'multiply': 2, 'screen': 3}
POSITION_MODE = {'fixed': 0, 'percent': 1}
SPACING_MODE = {'length': 0, 'fixed': 1, 'percent': 2, 'proportional': 3}
ROTATE_MODE = {'tangent': 0, 'chain': 1, 'chainscale': 2}
SEQUENCE_MODE = {'hold': 0, 'once': 1, 'loop': 2, 'pingpong': 3, 'oncereverse': 4, 'loopreverse': 5, 'pingpongreverse': 6}

BONE_TL = {'rotate': (0, ('value',), 0), 'translate': (1, ('x', 'y'), 0), 'translatex': (2, ('value',), 0),
           'translatey': (3, ('value',), 0), 'scale': (4, ('x', 'y'), 1), 'scalex': (5, ('value',), 1),
           'scaley': (6, ('value',), 1), 'shear': (7, ('x', 'y'), 0), 'shearx': (8, ('value',), 0),
           'sheary': (9, ('value',), 0)}
BONE_INHERIT = 10
SLOT_TL = {'attachment': 0, 'rgba': 1, 'rgb': 2, 'rgba2': 3, 'rgb2': 4, 'alpha': 5}
PHYSICS_TL = {'inertia': 0, 'strength': 1, 'damping': 2, 'mass': 4, 'wind': 5, 'gravity': 6, 'mix': 7}
PHYSICS_RESET = 8
CURVE_LINEAR, CURVE_STEPPED, CURVE_BEZIER = 0, 1, 2


class SkelBinError(Exception):
    pass


def _enum(table, name, default):
    if name is None:
        return table[default]
    key = str(name).lower()
    if key not in table:
        raise SkelBinError(f'不认识的取值 {name!r}')
    return table[key]


def _rgba(hexstr, default='ffffffff'):
    """'rrggbbaa'（或 'rrggbb'，透明度当 ff）→ 无符号 32 位整数（rgba8888，最高字节是 r）。"""
    s = (hexstr or default).strip().lstrip('#')
    if len(s) == 6:
        s += 'ff'
    if len(s) != 8:
        raise SkelBinError(f'颜色格式不对：{hexstr!r}')
    return int(s, 16)


def _color_bytes(hexstr, n):
    s = (hexstr or 'ff' * n).strip().lstrip('#')
    if len(s) < 2 * n:
        s = s + 'ff' * (n - len(s) // 2)
    try:
        color = bytes.fromhex(s[:2 * n])
        if len(color) == n:
            return color
    except ValueError:
        pass  # 非标准写法仍按原来的逐通道规则解析
    return bytes(int(s[i:i + 2], 16) for i in range(0, 2 * n, 2))


class _W:
    def __init__(self):
        self.b = bytearray()
        self.strings = []
        self.string_index = {}

    # ---- 基本类型（大端，和 DataView 默认一样）
    def byte(self, v):
        self.b += struct.pack('>b', v) if v < 0 else struct.pack('>B', v & 0xFF)

    def ubyte(self, v):
        self.b.append(v & 0xFF)

    def boolean(self, v):
        self.ubyte(1 if v else 0)

    def int32(self, v):
        self.b += struct.pack('>I', v & 0xFFFFFFFF)

    def float(self, v):
        self.b += struct.pack('>f', float(v))

    def varint(self, v, optimize_positive=True):
        v = int(v)
        if not optimize_positive:
            v = ((v << 1) ^ (v >> 31)) & 0xFFFFFFFF
        else:
            v &= 0xFFFFFFFF
        while True:
            if v > 0x7F:
                self.ubyte((v & 0x7F) | 0x80)
                v >>= 7
            else:
                self.ubyte(v)
                return

    def string(self, s):
        if s is None:
            self.varint(0)
            return
        data = str(s).encode('utf-8')
        if any(b >= 0xF0 for b in data):
            raise SkelBinError(f'名字里有 4 字节的字符，运行库读不了：{s!r}')
        self.varint(len(data) + 1)
        self.b += data

    def ref(self, s):
        """字符串表引用：0 = null，其余是表里的序号 + 1。"""
        if s is None:
            self.varint(0)
            return
        s = str(s)
        if s == '':
            raise SkelBinError('字符串表里不能有空字符串')
        i = self.string_index.get(s)
        if i is None:
            raise SkelBinError(f'字符串 {s!r} 没有登记进字符串表')
        self.varint(i + 1)


def _getv(m, k, d):
    v = m.get(k) if isinstance(m, dict) else None
    return d if v is None else v


class _Doc:
    """解析好的骨骼 JSON：各种清单，和「名字 → 序号」对照表（二进制里互相引用都写序号）。"""

    def __init__(self, d):
        self.d = d
        self.bones = d.get('bones') or []
        self.slots = d.get('slots') or []
        self.iks = d.get('ik') or []
        self.tcs = d.get('transform') or []
        self.pcs = d.get('path') or []
        self.phs = d.get('physics') or []
        self.skins = d.get('skins') or []
        if isinstance(self.skins, dict):                     # 3.x 写法 {皮肤名: 附件}
            self.skins = [{'name': k, 'attachments': v} for k, v in self.skins.items()]
        self.events = d.get('events') or {}
        self.anims = d.get('animations') or {}

        self.bone_i = {b['name']: i for i, b in enumerate(self.bones)}
        self.slot_i = {s['name']: i for i, s in enumerate(self.slots)}
        self.ik_i = {c['name']: i for i, c in enumerate(self.iks)}
        self.tc_i = {c['name']: i for i, c in enumerate(self.tcs)}
        self.pc_i = {c['name']: i for i, c in enumerate(self.pcs)}
        self.ph_i = {c['name']: i for i, c in enumerate(self.phs)}
        self.ev_names = list(self.events)
        self.ev_i = {n: i for i, n in enumerate(self.ev_names)}

        # 皮肤顺序：二进制里默认皮肤（default）写在最前面、不能带骨骼和约束；没有附件的默认皮肤不写
        default = self.default = next((s for s in self.skins if s.get('name') == 'default'), None)
        self.others = [s for s in self.skins if s is not default]
        if default is not None and any(default.get(k) for k in ('bones', 'ik', 'transform', 'path', 'physics')):
            raise SkelBinError('默认皮肤带了骨骼或约束，二进制里放不下')
        self.has_default = bool(default and any((default.get('attachments') or {}).values()))
        self.skin_order = ([default] if self.has_default else []) + self.others
        self.skin_i = {s['name']: i for i, s in enumerate(self.skin_order)}


def _write_strings_index(w, doc):
    """登记字符串表：所有按引用写的字符串。"""
    refs = []

    def need(s):
        if s is not None and s != '':
            refs.append(str(s))
    for s in doc.slots:
        need(s.get('attachment'))
    for sk in doc.skins:
        for slot_name, atts in (sk.get('attachments') or {}).items():
            for key, a in atts.items():
                need(key)
                nm = _getv(a, 'name', key)
                need(nm)
                t = _getv(a, 'type', 'region')
                if t in ('region', 'mesh', 'linkedmesh'):
                    need(_getv(a, 'path', nm))
                if t == 'linkedmesh':
                    need(a.get('parent'))
    for an in doc.anims.values():
        for sm in (an.get('slots') or {}).values():
            for k in sm.get('attachment') or []:
                need(k.get('name'))
        for sk in (an.get('attachments') or an.get('deform') or {}).values():
            for sm in sk.values():
                for key in sm:
                    need(key)
    for s in refs:
        if s not in w.string_index:
            w.string_index[s] = len(w.strings)
            w.strings.append(s)


def _write_head(w, doc, version):
    sk = doc.d.get('skeleton') or {}
    w.int32(0)                                        # 哈希（低位、高位）都写 0 = 没有
    w.int32(0)
    w.string(version)
    for k in ('x', 'y', 'width', 'height'):
        w.float(_getv(sk, k, 0))
    w.float(_getv(sk, 'referenceScale', 100))
    w.boolean(False)                                  # nonessential
    w.varint(len(w.strings))
    for s in w.strings:
        w.string(s)


def _write_bones(w, doc):
    """骨骼。"""
    w.varint(len(doc.bones))
    for i, b in enumerate(doc.bones):
        w.string(b['name'])
        if i == 0:
            if b.get('parent'):
                raise SkelBinError('第一根骨骼必须是根骨骼')
        else:
            p = b.get('parent')
            if p not in doc.bone_i or doc.bone_i[p] >= i:
                raise SkelBinError(f'骨骼 {b["name"]} 的父骨骼 {p!r} 不在它前面（二进制只能有一根根骨骼）')
            w.varint(doc.bone_i[p])
        w.float(_getv(b, 'rotation', 0))
        w.float(_getv(b, 'x', 0))
        w.float(_getv(b, 'y', 0))
        w.float(_getv(b, 'scaleX', 1))
        w.float(_getv(b, 'scaleY', 1))
        w.float(_getv(b, 'shearX', 0))
        w.float(_getv(b, 'shearY', 0))
        w.float(_getv(b, 'length', 0))
        w.ubyte(_enum(INHERIT, b.get('inherit', b.get('transform')), 'normal'))
        w.boolean(_getv(b, 'skin', False))


def _write_slots(w, doc):
    """插槽。"""
    w.varint(len(doc.slots))
    for s in doc.slots:
        w.string(s['name'])
        if s.get('bone') not in doc.bone_i:
            raise SkelBinError(f'插槽 {s["name"]} 的骨骼不存在')
        w.varint(doc.bone_i[s['bone']])
        w.int32(_rgba(s.get('color')))
        dark = s.get('dark')
        w.int32(int(dark.strip().lstrip('#')[:6], 16) if dark else -1)
        w.ref(s.get('attachment'))
        w.varint(_enum(BLEND, s.get('blend'), 'normal'))


def _write_ik(w, doc):
    """IK 约束。"""
    w.varint(len(doc.iks))
    for c in doc.iks:
        w.string(c['name'])
        w.varint(_getv(c, 'order', 0))
        w.varint(len(c['bones']))
        for bn in c['bones']:
            w.varint(doc.bone_i[bn])
        w.varint(doc.bone_i[c['target']])
        mix, soft = float(_getv(c, 'mix', 1)), float(_getv(c, 'softness', 0))
        flags = 0
        if _getv(c, 'skin', False):
            flags |= 1
        if _getv(c, 'bendPositive', True):
            flags |= 2
        if _getv(c, 'compress', False):
            flags |= 4
        if _getv(c, 'stretch', False):
            flags |= 8
        if _getv(c, 'uniform', False):
            flags |= 16
        if mix != 0:                                  # 不写 = 0（IkConstraintData 默认）
            flags |= 32
            if mix != 1:
                flags |= 64
        if soft != 0:
            flags |= 128
        w.ubyte(flags)
        if flags & 64:
            w.float(mix)
        if flags & 128:
            w.float(soft)


def _write_transforms(w, doc):
    """变换约束（数值全部显式写出：不写的项运行库按 0，而 JSON 的默认是 1）。"""
    w.varint(len(doc.tcs))
    for c in doc.tcs:
        w.string(c['name'])
        w.varint(_getv(c, 'order', 0))
        w.varint(len(c['bones']))
        for bn in c['bones']:
            w.varint(doc.bone_i[bn])
        w.varint(doc.bone_i[c['target']])
        f1 = (1 if _getv(c, 'skin', False) else 0) | (2 if _getv(c, 'local', False) else 0) \
            | (4 if _getv(c, 'relative', False) else 0) | 8 | 16 | 32 | 64 | 128
        w.ubyte(f1)
        w.float(_getv(c, 'rotation', 0))
        w.float(_getv(c, 'x', 0))
        w.float(_getv(c, 'y', 0))
        w.float(_getv(c, 'scaleX', 0))
        w.float(_getv(c, 'scaleY', 0))
        w.ubyte(1 | 2 | 4 | 8 | 16 | 32 | 64)
        mix_x = _getv(c, 'mixX', 1)
        mix_sx = _getv(c, 'mixScaleX', 1)
        w.float(_getv(c, 'shearY', 0))
        w.float(_getv(c, 'mixRotate', 1))
        w.float(mix_x)
        w.float(_getv(c, 'mixY', mix_x))
        w.float(mix_sx)
        w.float(_getv(c, 'mixScaleY', mix_sx))
        w.float(_getv(c, 'mixShearY', 1))


def _write_paths(w, doc):
    """路径约束。"""
    w.varint(len(doc.pcs))
    for c in doc.pcs:
        w.string(c['name'])
        w.varint(_getv(c, 'order', 0))
        w.boolean(_getv(c, 'skin', False))
        w.varint(len(c['bones']))
        for bn in c['bones']:
            w.varint(doc.bone_i[bn])
        w.varint(doc.slot_i[c['target']])
        pm = _enum(POSITION_MODE, c.get('positionMode'), 'percent')
        sm = _enum(SPACING_MODE, c.get('spacingMode'), 'length')
        rm = _enum(ROTATE_MODE, c.get('rotateMode'), 'tangent')
        w.ubyte(pm | (sm << 1) | (rm << 3) | 128)
        w.float(_getv(c, 'rotation', 0))
        w.float(_getv(c, 'position', 0))
        w.float(_getv(c, 'spacing', 0))
        mix_x = _getv(c, 'mixX', 1)
        w.float(_getv(c, 'mixRotate', 1))
        w.float(mix_x)
        w.float(_getv(c, 'mixY', mix_x))


def _write_physics(w, doc):
    """物理约束。"""
    w.varint(len(doc.phs))
    for c in doc.phs:
        w.string(c['name'])
        w.varint(_getv(c, 'order', 0))
        w.varint(doc.bone_i[c['bone']])
        flags = (1 if _getv(c, 'skin', False) else 0) | 2 | 4 | 8 | 16 | 32 | 64 | 128
        w.ubyte(flags)
        for k in ('x', 'y', 'rotate', 'scaleX', 'shearX'):
            w.float(_getv(c, k, 0))
        w.float(_getv(c, 'limit', 5000))
        fps = _getv(c, 'fps', 60)
        if not (1 <= round(fps) <= 255) or abs(round(fps) - fps) > 1e-6:
            raise SkelBinError(f'物理约束帧率 {fps} 二进制写不下')
        w.ubyte(int(round(fps)))
        w.float(_getv(c, 'inertia', 1))
        w.float(_getv(c, 'strength', 100))
        w.float(_getv(c, 'damping', 1))
        w.float(1 / _getv(c, 'mass', 1))
        w.float(_getv(c, 'wind', 0))
        w.float(_getv(c, 'gravity', 0))
        f2 = 0
        for bit, k in ((1, 'inertiaGlobal'), (2, 'strengthGlobal'), (4, 'dampingGlobal'), (8, 'massGlobal'),
                       (16, 'windGlobal'), (32, 'gravityGlobal'), (64, 'mixGlobal')):
            if _getv(c, k, False):
                f2 |= bit
        w.ubyte(f2 | 128)
        w.float(_getv(c, 'mix', 1))


def _write_vertices(w, a, vertex_count):
    vs = a.get('vertices') or []
    weighted = len(vs) != vertex_count * 2
    w.varint(vertex_count)
    if not weighted:
        for v in vs:
            w.float(v)
        return False
    i = 0
    for _ in range(vertex_count):
        n = int(vs[i])
        i += 1
        w.varint(n)
        for _ in range(n):
            w.varint(int(vs[i]))
            w.float(vs[i + 1])
            w.float(vs[i + 2])
            w.float(vs[i + 3])
            i += 4
    if i != len(vs):
        raise SkelBinError('加权顶点数据长度不对')
    return True


def _write_sequence(w, sq):
    w.varint(_getv(sq, 'count', 0))
    w.varint(_getv(sq, 'start', 1))
    w.varint(_getv(sq, 'digits', 0))
    w.varint(_getv(sq, 'setup', 0))


def _att_region(w, doc, a, nm, flags):
    """图片附件。"""
    path = _getv(a, 'path', nm)
    color = _rgba(a.get('color'))
    sq = a.get('sequence')
    rot = _getv(a, 'rotation', 0)
    flags |= 0 | (16 if path != nm else 0) | (32 if color != 0xFFFFFFFF else 0) | (64 if sq else 0) | (128 if rot != 0 else 0)
    w.ubyte(flags)
    if flags & 8:
        w.ref(nm)
    if flags & 16:
        w.ref(path)
    if flags & 32:
        w.int32(color)
    if flags & 64:
        _write_sequence(w, sq)
    if flags & 128:
        w.float(rot)
    w.float(_getv(a, 'x', 0))
    w.float(_getv(a, 'y', 0))
    w.float(_getv(a, 'scaleX', 1))
    w.float(_getv(a, 'scaleY', 1))
    w.float(a['width'])
    w.float(a['height'])


def _att_boundingbox(w, doc, a, nm, flags):
    """包围盒附件。"""
    vc = int(a['vertexCount'])
    weighted = len(a.get('vertices') or []) != vc * 2
    flags |= 1 | (16 if weighted else 0)
    w.ubyte(flags)
    if flags & 8:
        w.ref(nm)
    _write_vertices(w, a, vc)


def _att_mesh(w, doc, a, nm, flags):
    """网格附件。"""
    path = _getv(a, 'path', nm)
    color = _rgba(a.get('color'))
    sq = a.get('sequence')
    uvs = a.get('uvs') or []
    vc = len(uvs) // 2
    weighted = len(a.get('vertices') or []) != vc * 2
    flags |= 2 | (16 if path != nm else 0) | (32 if color != 0xFFFFFFFF else 0) | (64 if sq else 0) | (128 if weighted else 0)
    w.ubyte(flags)
    if flags & 8:
        w.ref(nm)
    if flags & 16:
        w.ref(path)
    if flags & 32:
        w.int32(color)
    if flags & 64:
        _write_sequence(w, sq)
    tris = a.get('triangles') or []
    # 二进制不单独存三角形个数，按「2×顶点数 − 外轮廓点数 − 2」算：外轮廓点数只影响编辑器，按三角形个数反推
    hull = int(_getv(a, 'hull', 0))
    if (vc * 2 - hull - 2) * 3 != len(tris):
        hull = vc * 2 - 2 - len(tris) // 3
        if hull < 0 or len(tris) % 3:
            raise SkelBinError(f'网格 {nm} 的三角形个数（{len(tris)}）二进制写不下')
    w.varint(hull)
    _write_vertices(w, a, vc)
    for v in uvs:
        w.float(v)
    for t_ in tris:
        w.varint(int(t_))


def _att_linkedmesh(w, doc, a, nm, flags):
    """共用网格附件。"""
    path = _getv(a, 'path', nm)
    color = _rgba(a.get('color'))
    sq = a.get('sequence')
    flags |= 3 | (16 if path != nm else 0) | (32 if color != 0xFFFFFFFF else 0) | (64 if sq else 0) \
        | (128 if _getv(a, 'timelines', True) else 0)
    w.ubyte(flags)
    if flags & 8:
        w.ref(nm)
    if flags & 16:
        w.ref(path)
    if flags & 32:
        w.int32(color)
    if flags & 64:
        _write_sequence(w, sq)
    sn = a.get('skin')
    w.varint(doc.skin_i[sn] if sn else doc.skin_i.get('default', 0))
    w.ref(a['parent'])


def _att_path(w, doc, a, nm, flags):
    """路径附件。"""
    vc = int(a['vertexCount'])
    weighted = len(a.get('vertices') or []) != vc * 2
    flags |= 4 | (16 if _getv(a, 'closed', False) else 0) | (32 if _getv(a, 'constantSpeed', True) else 0) \
        | (64 if weighted else 0)
    w.ubyte(flags)
    if flags & 8:
        w.ref(nm)
    _write_vertices(w, a, vc)
    lengths = a.get('lengths') or []
    n_len = vc // 3
    for i in range(n_len):
        w.float(lengths[i] if i < len(lengths) else 0)


def _att_point(w, doc, a, nm, flags):
    """点附件。"""
    w.ubyte(flags | 5)
    if flags & 8:
        w.ref(nm)
    w.float(_getv(a, 'rotation', 0))
    w.float(_getv(a, 'x', 0))
    w.float(_getv(a, 'y', 0))


def _att_clipping(w, doc, a, nm, flags):
    """裁剪附件。"""
    vc = int(a['vertexCount'])
    weighted = len(a.get('vertices') or []) != vc * 2
    flags |= 6 | (16 if weighted else 0)
    w.ubyte(flags)
    if flags & 8:
        w.ref(nm)
    end = a.get('end')
    # JSON 没写结束插槽时运行库是 null；二进制必须给一个序号，用 0 号插槽之前……只能指向某个插槽，写最后一个
    w.varint(doc.slot_i[end] if end in doc.slot_i else len(doc.slots) - 1)
    _write_vertices(w, a, vc)


ATTACHMENTS = {'region': _att_region, 'boundingbox': _att_boundingbox, 'mesh': _att_mesh, 'linkedmesh': _att_linkedmesh,
               'path': _att_path, 'point': _att_point, 'clipping': _att_clipping}


def _write_attachment(w, doc, key, a):
    """一个附件。各类型开头都一样：类型和标志一个字节（8 = 名字和键不同，要另外写名字）。"""
    nm = _getv(a, 'name', key)
    t = _getv(a, 'type', 'region')
    if t not in ATTACHMENTS:
        raise SkelBinError(f'不认识的附件类型 {t!r}')
    ATTACHMENTS[t](w, doc, a, nm, 8 if nm != key else 0)


def _write_skin_attachments(w, doc, sk):
    atts = sk.get('attachments') or {}
    items = [(s, m) for s, m in atts.items() if m]
    w.varint(len(items))
    for slot_name, m in items:
        if slot_name not in doc.slot_i:
            raise SkelBinError(f'皮肤 {sk.get("name")} 里的插槽 {slot_name} 不存在')
        w.varint(doc.slot_i[slot_name])
        w.varint(len(m))
        for key, a in m.items():
            w.ref(key)
            _write_attachment(w, doc, key, a)


def _write_skins(w, doc):
    """皮肤：默认皮肤在最前。"""
    if doc.has_default:
        _write_skin_attachments(w, doc, doc.default)
    else:
        w.varint(0)
    w.varint(len(doc.others))
    for sk in doc.others:
        w.string(sk['name'])
        for k, idx in (('bones', doc.bone_i),):
            lst = sk.get(k) or []
            w.varint(len(lst))
            for x in lst:
                w.varint(idx[x])
        for k, idx in (('ik', doc.ik_i), ('transform', doc.tc_i), ('path', doc.pc_i), ('physics', doc.ph_i)):
            lst = sk.get(k) or []
            w.varint(len(lst))
            for x in lst:
                w.varint(idx[x])
        _write_skin_attachments(w, doc, sk)


def _write_events(w, doc):
    """事件定义。"""
    w.varint(len(doc.ev_names))
    for n in doc.ev_names:
        e = doc.events[n] or {}
        w.string(n)
        w.varint(_getv(e, 'int', 0), False)
        w.float(_getv(e, 'float', 0))
        w.string(_getv(e, 'string', ''))
        audio = e.get('audio')
        w.string(audio)
        if audio:
            w.float(_getv(e, 'volume', 1))
            w.float(_getv(e, 'balance', 0))


_CURVE_PACK = {n: struct.Struct(f'>{4 * n}f').pack for n in range(1, 8)}


def _curve(w, key, channels):
    """写一段曲线（这一帧到下一帧）：返回用掉的贝塞尔个数。"""
    c = key.get('curve') if isinstance(key, dict) else None
    if c is None:
        w.ubyte(CURVE_LINEAR)
        return 0
    if c == 'stepped':
        w.ubyte(CURVE_STEPPED)
        return 0
    if not isinstance(c, list) or len(c) < 4 * channels:
        raise SkelBinError(f'曲线数据不够（要 {4 * channels} 个数，有 {len(c) if isinstance(c, list) else c!r}）')
    w.ubyte(CURVE_BEZIER)
    if channels in _CURVE_PACK and len(c) == 4 * channels:
        try:
            w.b += _CURVE_PACK[channels](*c)
            return channels
        except (TypeError, struct.error):
            pass  # 数字字符串等仍然逐个转为 float
    for i in range(4 * channels):
        w.float(c[i])
    return channels


def _count_bezier(keys, channels):
    n = 0
    for k in keys[:-1]:
        c = k.get('curve') if isinstance(k, dict) else None
        if isinstance(c, list):
            n += channels
    return n


def _t(k):
    return _getv(k, 'time', 0)


_FRAME1 = struct.Struct('>ff').pack
_FRAME2 = struct.Struct('>fff').pack


def _write_value_timeline(w, keys, names, default):
    """骨骼/路径/物理的单、双通道时间轴。每帧一次打包，曲线写在下一帧的值后面。"""
    buf = w.b
    channels = len(names)
    x, y = names[0], names[1] if channels == 2 else None
    previous = None
    for frame in keys:
        k = frame if isinstance(frame, dict) else {}
        t, a = k.get('time'), k.get(x)
        t = 0.0 if t is None else float(t)
        a = default if a is None else float(a)
        if y is None:
            buf += _FRAME1(t, a)
        else:
            b = k.get(y)
            buf += _FRAME2(t, a, default if b is None else float(b))
        if previous is not None:
            if previous.get('curve') is None:
                buf.append(CURVE_LINEAR)
            else:
                _curve(w, previous, channels)
        previous = k


def _tl_slots(w, doc, an):
    """插槽时间轴：换附件、颜色、透明度。返回写了几条时间轴。"""
    n_tl = 0
    slots_map = {s: m for s, m in (an.get('slots') or {}).items() if m}
    items = []
    for sn, sm in slots_map.items():
        tls = [(k, v) for k, v in sm.items() if v and k in SLOT_TL]
        if tls:
            items.append((sn, tls))
    w.varint(len(items))
    for sn, tls in items:
        w.varint(doc.slot_i[sn])
        w.varint(len(tls))
        for tn, keys in tls:
            n_tl += 1
            w.ubyte(SLOT_TL[tn])
            w.varint(len(keys))
            if tn == 'attachment':
                for k in keys:
                    w.float(_t(k))
                    w.ref(k.get('name'))
                continue
            if tn == 'alpha':
                w.varint(_count_bezier(keys, 1))
                w.float(_t(keys[0]))
                w.ubyte(round(_getv(keys[0], 'value', 0) * 255))
                for f in range(len(keys) - 1):
                    w.float(_t(keys[f + 1]))
                    w.ubyte(round(_getv(keys[f + 1], 'value', 0) * 255))
                    _curve(w, keys[f], 1)
                continue
            nch = {'rgba': 4, 'rgb': 3, 'rgba2': 7, 'rgb2': 6}[tn]
            w.varint(_count_bezier(keys, nch))

            def col(k):
                if tn == 'rgba':
                    return _color_bytes(k.get('color'), 4)
                if tn == 'rgb':
                    return _color_bytes(k.get('color'), 3)
                if tn == 'rgba2':
                    return _color_bytes(k.get('light'), 4) + _color_bytes(k.get('dark'), 3)
                return _color_bytes(k.get('light'), 3) + _color_bytes(k.get('dark'), 3)
            w.float(_t(keys[0]))
            w.b += col(keys[0])
            for f in range(len(keys) - 1):
                w.float(_t(keys[f + 1]))
                w.b += col(keys[f + 1])
                _curve(w, keys[f], nch)
    return n_tl


def _tl_bones(w, doc, an):
    """骨骼时间轴。返回写了几条时间轴。"""
    n_tl = 0
    bones_map = {b: m for b, m in (an.get('bones') or {}).items() if m}
    items = []
    for bn, bm in bones_map.items():
        tls = [(k, v) for k, v in bm.items() if v and (k in BONE_TL or k == 'inherit')]
        if tls:
            items.append((bn, tls))
    w.varint(len(items))
    for bn, tls in items:
        w.varint(doc.bone_i[bn])
        w.varint(len(tls))
        for tn, keys in tls:
            n_tl += 1
            if tn == 'inherit':
                w.ubyte(BONE_INHERIT)
                w.varint(len(keys))
                for k in keys:
                    w.float(_t(k))
                    w.ubyte(_enum(INHERIT, k.get('inherit'), 'normal'))
                continue
            typ, names, default = BONE_TL[tn]
            w.ubyte(typ)
            w.varint(len(keys))
            w.varint(_count_bezier(keys, len(names)))
            _write_value_timeline(w, keys, names, default)
    return n_tl


def _tl_ik(w, doc, an):
    """IK 约束时间轴。返回写了几条时间轴。"""
    n_tl = 0
    ik_map = {c: m for c, m in (an.get('ik') or {}).items() if m}
    w.varint(len(ik_map))
    for cn, keys in ik_map.items():
        n_tl += 1
        w.varint(doc.ik_i[cn])
        w.varint(len(keys))
        w.varint(_count_bezier(keys, 2))

        def ik_flags(k, prev):
            mix, soft = float(_getv(k, 'mix', 1)), float(_getv(k, 'softness', 0))
            fl = 0
            if mix != 0:
                fl |= 1
                if mix != 1:
                    fl |= 2
            if soft != 0:
                fl |= 4
            if _getv(k, 'bendPositive', True):
                fl |= 8
            if _getv(k, 'compress', False):
                fl |= 16
            if _getv(k, 'stretch', False):
                fl |= 32
            if prev is not None:
                c = prev.get('curve')
                if c == 'stepped':
                    fl |= 64
                elif isinstance(c, list):
                    fl |= 128
            return fl, mix, soft
        for f, k in enumerate(keys):
            fl, mix, soft = ik_flags(k, keys[f - 1] if f else None)
            w.ubyte(fl)
            w.float(_t(k))
            if fl & 2:
                w.float(mix)
            if fl & 4:
                w.float(soft)
            if f and fl & 128:
                c = keys[f - 1]['curve']
                if len(c) < 8:
                    raise SkelBinError('IK 曲线数据不够')
                for i in range(8):
                    w.float(c[i])
    return n_tl


def _tl_transforms(w, doc, an):
    """变换约束时间轴。返回写了几条时间轴。"""
    n_tl = 0
    tc_map = {c: m for c, m in (an.get('transform') or {}).items() if m}
    w.varint(len(tc_map))
    for cn, keys in tc_map.items():
        n_tl += 1
        w.varint(doc.tc_i[cn])
        w.varint(len(keys))
        w.varint(_count_bezier(keys, 6))

        def tvals(k):
            mx, msx = _getv(k, 'mixX', 1), _getv(k, 'mixScaleX', 1)
            return (_getv(k, 'mixRotate', 1), mx, _getv(k, 'mixY', mx), msx, _getv(k, 'mixScaleY', msx), _getv(k, 'mixShearY', 1))
        w.float(_t(keys[0]))
        for v in tvals(keys[0]):
            w.float(v)
        for f in range(len(keys) - 1):
            w.float(_t(keys[f + 1]))
            for v in tvals(keys[f + 1]):
                w.float(v)
            _curve(w, keys[f], 6)
    return n_tl


def _tl_paths(w, doc, an):
    """路径约束时间轴。返回写了几条时间轴。"""
    n_tl = 0
    pc_map = {c: m for c, m in (an.get('path') or {}).items() if m}
    w.varint(len(pc_map))
    for cn, pm in pc_map.items():
        tls = [(k, v) for k, v in pm.items() if v and k in ('position', 'spacing', 'mix')]
        w.varint(doc.pc_i[cn])
        w.varint(len(tls))
        for tn, keys in tls:
            n_tl += 1
            if tn == 'mix':
                w.ubyte(2)
                w.varint(len(keys))
                w.varint(_count_bezier(keys, 3))

                def pvals(k):
                    mx = _getv(k, 'mixX', 1)
                    return (_getv(k, 'mixRotate', 1), mx, _getv(k, 'mixY', mx))
                w.float(_t(keys[0]))
                for v in pvals(keys[0]):
                    w.float(v)
                for f in range(len(keys) - 1):
                    w.float(_t(keys[f + 1]))
                    for v in pvals(keys[f + 1]):
                        w.float(v)
                    _curve(w, keys[f], 3)
            else:
                w.ubyte(0 if tn == 'position' else 1)
                w.varint(len(keys))
                w.varint(_count_bezier(keys, 1))
                _write_value_timeline(w, keys, ('value',), 0)
    return n_tl


def _tl_physics(w, doc, an):
    """物理约束时间轴（序号 + 1；名字为空 = 全部，写 0）。返回写了几条时间轴。"""
    n_tl = 0
    ph_map = {c: m for c, m in (an.get('physics') or {}).items() if m}
    w.varint(len(ph_map))
    for cn, pm in ph_map.items():
        tls = [(k, v) for k, v in pm.items() if v and (k in PHYSICS_TL or k == 'reset')]
        w.varint(doc.ph_i[cn] + 1 if cn else 0)
        w.varint(len(tls))
        for tn, keys in tls:
            n_tl += 1
            if tn == 'reset':
                w.ubyte(PHYSICS_RESET)
                w.varint(len(keys))
                for k in keys:
                    w.float(_t(k))
                continue
            w.ubyte(PHYSICS_TL[tn])
            w.varint(len(keys))
            w.varint(_count_bezier(keys, 1))
            _write_value_timeline(w, keys, ('value',), 0)
    return n_tl


def _tl_attachments(w, doc, an):
    """附件时间轴（网格形变、序列帧）。返回写了几条时间轴。"""
    n_tl = 0
    att_map = an.get('attachments') or an.get('deform') or {}
    sk_items = [(sn, m) for sn, m in att_map.items() if m]
    w.varint(len(sk_items))
    for skn, sm in sk_items:
        if skn not in doc.skin_i:
            raise SkelBinError(f'动作里的皮肤 {skn} 不存在（或是空的默认皮肤）')
        w.varint(doc.skin_i[skn])
        sl_items = [(s, m) for s, m in sm.items() if m]
        w.varint(len(sl_items))
        for sln, am in sl_items:
            w.varint(doc.slot_i[sln])
            a_items = []
            for an_, tm in am.items():
                tm = tm if isinstance(tm, dict) and ('deform' in tm or 'sequence' in tm) else {'deform': tm}
                for tn, keys in tm.items():
                    if keys:
                        a_items.append((an_, tn, keys))
            w.varint(len(a_items))
            for an_, tn, keys in a_items:
                n_tl += 1
                w.ref(an_)
                if tn == 'deform':
                    w.ubyte(0)
                    w.varint(len(keys))
                    w.varint(_count_bezier(keys, 1))
                    w.float(_t(keys[0]))
                    for f, k in enumerate(keys):
                        vs = k.get('vertices')
                        if not vs:
                            w.varint(0)
                        else:
                            w.varint(len(vs))
                            w.varint(_getv(k, 'offset', 0))
                            for v in vs:
                                w.float(v)
                        if f == len(keys) - 1:
                            break
                        w.float(_t(keys[f + 1]))
                        _curve(w, k, 1)
                elif tn == 'sequence':
                    w.ubyte(1)
                    w.varint(len(keys))
                    last_delay = 0
                    for k in keys:
                        delay = _getv(k, 'delay', last_delay)
                        mode = _enum(SEQUENCE_MODE, k.get('mode'), 'hold')
                        w.float(_t(k))
                        w.int32(mode | (int(_getv(k, 'index', 0)) << 4))
                        w.float(delay)
                        last_delay = delay
                else:
                    raise SkelBinError(f'不认识的附件时间轴 {tn}')
    return n_tl


def _tl_draw_order(w, doc, an):
    """绘制顺序。返回写了几条时间轴。"""
    n_tl = 0
    dos = an.get('drawOrder') or an.get('draworder') or []
    if dos:
        n_tl += 1
    w.varint(len(dos))
    for k in dos:
        w.float(_t(k))
        offs = k.get('offsets') or []
        offs = sorted(offs, key=lambda o: doc.slot_i[o['slot']])
        w.varint(len(offs))
        for o in offs:
            w.varint(doc.slot_i[o['slot']])
            w.varint(int(o['offset']))
    return n_tl


def _tl_events(w, doc, an):
    """事件。返回写了几条时间轴。"""
    n_tl = 0
    evs = an.get('events') or []
    if evs:
        n_tl += 1
    w.varint(len(evs))
    for k in evs:
        nm = k['name']
        if nm not in doc.ev_i:
            raise SkelBinError(f'事件 {nm} 没有定义')
        e = doc.events[nm] or {}
        w.float(_t(k))
        w.varint(doc.ev_i[nm])
        w.varint(_getv(k, 'int', _getv(e, 'int', 0)), False)
        w.float(_getv(k, 'float', _getv(e, 'float', 0)))
        w.string(k.get('string') if 'string' in k else None)
        if e.get('audio'):
            w.float(_getv(k, 'volume', 1))
            w.float(_getv(k, 'balance', 0))
    return n_tl


def _write_animation(w, doc, an):
    """一个动作。时间轴条数写在最前面，要写完才知道，所以先写进另一个缓冲区。"""
    body = _W()
    body.strings, body.string_index = w.strings, w.string_index
    n_tl = sum(write(body, doc, an) for write in (
        _tl_slots, _tl_bones, _tl_ik, _tl_transforms, _tl_paths, _tl_physics, _tl_attachments, _tl_draw_order, _tl_events))
    w.varint(n_tl)
    w.b += body.b


def json_to_skel(d, version=VERSION):
    """Spine 4.2 JSON（已解析成 dict）→ 二进制 .skel 字节。认不出的数据抛 SkelBinError。"""
    w, doc = _W(), _Doc(d)
    _write_strings_index(w, doc)
    _write_head(w, doc, version)
    for write in (_write_bones, _write_slots, _write_ik, _write_transforms, _write_paths, _write_physics, _write_skins,
                  _write_events):
        write(w, doc)
    w.varint(len(doc.anims))
    for name, an in doc.anims.items():
        w.string(name)
        _write_animation(w, doc, an)
    return bytes(w.b)
