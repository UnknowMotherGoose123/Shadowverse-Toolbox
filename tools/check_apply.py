"""替换结果检查（沙箱回放）：按工具当前的配置跑一遍真实的替换流程，写游戏目录的操作全部拦下不写，
再逐个检查「本来要写进游戏」的文件。检查项都来自真实出过的问题：

  1. 资源包读不出来            —— 2026-12-09 联动数据包按 lz4 保存、补零后读不出
  2. 平台标记和游戏原包不一样  —— 2026-12-09 手机加载电脑平台的包，卡面消失
  3. 引用了游戏不会加载的包    —— 2026-12-09 闪卡材质引用的闪卡图层贴图没加载，卡面一片白/一片黑
  4. Spine 骨骼引用了图集里没有的区域 —— 2026-12-08 洛拉米亚、44 位一代表情脸，开局弹「未能正常跳转」
  5. Spine 资源链：图集页要有材质贴图、骨骼资源指向包里的文本和图集、JSON 版本 4.2
  6. 材质引用的对象在被引用的包里不存在 —— 2026-12-09 联动闪卡材质的卡面主图还是国际服的对象编号，卡面纯白
  7. 换皮后的主战者名字不是来源皮肤的原版名字 —— 2026-12-10 来源皮肤自己也被换过时（互换、A←B 且 B←C）拿到改过的名字

  10. 骨骼用了目标没备好的混合材质 —— 2027-01-01 玛莉亚（1002）换成一代蛟螭，滤色插槽拿到空材质，一开战就被踢回标题

不改游戏目录，也不动工具的数据目录（状态、备份放在临时目录；配置只读）。

  8. 增量替换（一键替换只重做有变化的项）和整套替换结果不一样 —— 2026-12-14 加增量替换时补：在虚拟游戏目录里
     从同一起点分别做增量和整套，游戏里的全部文件逐字节比、状态记录比（组合见 inc_equivalence）

  9. 替换中途取消后游戏文件或状态记录被改了 —— 2026-12-21 加「取消替换」时补：整套替换生成到一半时取消，
     要一个游戏文件都没写、状态记录和开始前一样

用法：
    python tools/check_apply.py <游戏目录> [工具数据目录] [--no-inc | --inc-only] [--no-guard] [--no-cancel]
工具数据目录默认 %LOCALAPPDATA%\\SVWBSkinSwap（读里面的 config.json）。有问题时退出码为 1。
--no-inc 只跑 1～7、10（和 9）；--inc-only 只跑 8；--no-guard 去掉增量替换的防漏改机制做对照（应该报出不一致）；
--no-cancel 不跑 9。
新出了问题、修好以后，把它的检查加到这里（check_bundle 里加一项），下次改动前跑一遍。
"""
import os
import shutil
import sys
import tempfile
import time
import threading
import warnings
from collections import deque

warnings.filterwarnings('ignore')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))

import UnityPy  # noqa: E402
from svwb_skinswap import gamefs, classic, stage  # noqa: E402
from svwb_skinswap.core import SkinSwapper, bundle_cabs  # noqa: E402
from svwb_skinswap.crypto import xor_file  # noqa: E402
from svwb_skinswap.texfit import _main_file, _cab_of  # noqa: E402
from svwb_skinswap.server import Backend  # noqa: E402

def _uvarint(b, p):
    v = shift = 0
    while True:
        x = b[p]
        p += 1
        v |= (x & 0x7F) << shift
        shift += 7
        if not x & 0x80:
            return v, p


def skel_regions(data):
    """二进制 4.2 骨骼里所有带贴图的附件（区域、网格、链接网格）实际用的图集区域名（有路径用路径，否则用附件名）。"""
    from svwb_skinswap import spine as _sp
    return set().union(*slot_regions(_sp.Skel(data)).values())


def slot_regions(sk):
    """{插槽序号: 这个插槽里带贴图的附件用的图集区域名}。sk：spine.Skel。"""
    strs = sk.strings
    res = {}
    for s in sk.skins:
        for slot, atts in s['slots'].items():
            out = res.setdefault(slot, set())
            for key_ref, a in atts.items():
                raw = a.raw
                flags = raw[0]
                if flags & 7 not in (0, 2, 3):
                    continue
                name = strs[key_ref - 1] if key_ref else None
                p = 1
                if flags & 8:
                    v, p = _uvarint(raw, p)
                    name = strs[v - 1] if v else None
                path = None
                if flags & 16:
                    v, p = _uvarint(raw, p)
                    path = strs[v - 1] if v else None
                base = path or name
                if flags & 64:
                    # 序列帧附件：区域名是 路径 + 帧号（按 digits 位补零，从 start 开始，共 count 帧）
                    if flags & 32:
                        p += 4
                    count, p = _uvarint(raw, p)
                    start, p = _uvarint(raw, p)
                    digits, p = _uvarint(raw, p)
                    for i in range(count):
                        out.add(base + str(start + i).zfill(digits))
                    continue
                out.add(base)
    return res


def atlas_region_pages(text):
    """图集文本 → {区域名: 页名}。"""
    out, page = {}, None
    for ln in text.replace('\r\n', '\n').split('\n'):
        if not ln.strip():
            page = None
        elif page is None:
            page = ln.strip()
        elif ':' not in ln:
            out[ln.strip()] = page
    return out


def missing_blend_materials(sda, skel, atlas_text):
    """骨骼资源要求按混合模式换材质、却没给某种混合模式备材质：返回 {(混合模式, 页名): 插槽个数}，没有问题返回空。
    游戏会给这些插槽一个空材质，开场立绘画到它时抛异常，一开战就被踢回标题（2027-01-01，玛莉亚 1002 ← 一代蛟螭 3504）。
    sda：SkeletonDataAsset 的类型树；skel：二进制骨骼；atlas_text：它的图集文本。"""
    from svwb_skinswap import spine as _sp
    bm = sda.get('blendModeMaterials') or {}
    if not bm.get('requiresBlendModeMaterials'):
        return {}
    have = {i: {x['pageName'] for x in bm.get(k) or [] if x['material']['m_PathID']}
            for i, k in ((1, 'additiveMaterials'), (2, 'multiplyMaterials'), (3, 'screenMaterials'))}
    sk, pages, out = _sp.Skel(skel), atlas_region_pages(atlas_text), {}
    for slot, regions in slot_regions(sk).items():
        mode = sk.slot_blends[slot]
        if not mode or (mode == 1 and not bm.get('applyAdditiveMaterial')):
            continue
        for page in {pages.get(r) for r in regions} - have[mode]:
            out[mode, page] = out.get((mode, page), 0) + 1
    return out


# 所有包都会用到、游戏启动就加载的共享着色器包（两个平台同名）
ALWAYS_LOADED = ('cab-71818e85',)


def game_roots(game):
    """检查时一律不许真写的目录（规范成小写绝对路径）：游戏目录，加上游戏在 LocalLow 里的另一份热更新代码。
    2026-12-18 以前漏了后面这份，每次检查都真的改到它。"""
    import glob as _g
    from svwb_skinswap import hotfix, parkpatch
    top = os.path.normcase(os.path.abspath(game))
    roots = set()
    for d in [game] + _g.glob(os.path.join(_g.escape(game), '*_Data')):
        for f in (hotfix.copies, parkpatch.copies):
            try:
                roots |= {os.path.normcase(os.path.dirname(os.path.abspath(p))) for p in f(d)}
            except Exception:
                pass
    return tuple([top + os.sep] + sorted(x + os.sep for x in roots if not x.startswith(top + os.sep)))


def sandbox(game):
    """拦下 gamefs 里写游戏目录的操作，返回记录列表 [(操作, 路径, 数据或 None)]。"""
    wrote = []
    F = gamefs.FS
    real = {k: getattr(F, k) for k in ('write_atomic', 'copy_in', 'remove', 'makedirs')}
    roots = game_roots(game)

    def guard(name):
        def f(p, *a, **k):
            target = a[0] if name == 'copy_in' and a else p
            if os.path.normcase(os.path.abspath(str(target))).startswith(roots):
                data = None
                if name == 'write_atomic' and a and isinstance(a[0], (bytes, bytearray)):
                    data = bytes(a[0])
                elif name == 'copy_in':
                    with open(p, 'rb') as fp:
                        data = fp.read()
                wrote.append((name, str(target), data))
                return None
            return real[name](p, *a, **k)
        return f
    for k in real:
        setattr(F, k, guard(k))
    return wrote


def backend_for(data_dir):
    """只借用 Backend 读配置、拼替换方案的那几个方法（不起线程、不写配置）。"""
    b = Backend.__new__(Backend)
    b.data_dir = data_dir
    b.cfg_path = os.path.join(data_dir, 'config.json')
    b.cache_dir = os.path.join(data_dir, 'cache')
    b.demo, b.sw, b.task = False, None, None
    b.lock = threading.RLock()
    b.logs = deque(maxlen=50)
    b.log_seq = 0
    b.log = lambda *a, **k: None
    b.cfg = b._load_cfg()
    return b


class Checker:
    def __init__(self, sw, written=None):
        self.sw = sw
        self.rows = sw._rows()
        self.deps = sw._deps()
        self._cabs = {}
        self.written = written or {}        # 这次替换要写进游戏的包 {资源名: 明文}：查引用时以新内容为准
        self._ids = {}

    def _data(self, name):
        if name in self.written:
            return self.written[name]
        try:
            return self.sw._read_orig(self.rows[name])
        except Exception:
            return None

    def objects_of_cab(self, name, cab):
        """name 这个包里 CAB 为 cab 的序列化文件里的全部对象编号（读不出返回 None）。"""
        key = (name, cab)
        if key not in self._ids:
            ids = None
            try:
                env = UnityPy.load(self._data(name))
                for fname, f in env.file.files.items():
                    if fname.lower() == cab and hasattr(f, 'objects'):
                        ids = set(f.objects.keys())
            except Exception:
                pass
            self._ids[key] = ids
        return self._ids[key]

    def cabs(self, name):
        if name not in self._cabs:
            try:
                data = self.sw._read_orig(self.rows[name])
                self._cabs[name] = {c.lower() for c in bundle_cabs(data)} if data else set()
            except Exception:
                self._cabs[name] = set()
        return self._cabs[name]

    def loaded_with(self, name):
        """加载 name 时游戏会一起加载的包（meta 依赖表，递归）里的全部 CAB。"""
        seen, todo, out = set(), [name], set()
        while todo:
            n = todo.pop()
            for d in self.deps.get(n, ()):
                if d in seen or d not in self.rows:
                    continue
                seen.add(d)
                out |= self.cabs(d)
                todo.append(d)
        return out

    @staticmethod
    def blend_probs(tt, nm, local):
        """骨骼资源 tt（类型树）里有没有插槽会拿到空材质，返回问题列表。local：按引用取包里的对象。"""
        sk_obj = local(tt['skeletonJSON'])
        if sk_obj is None:
            return []
        t = sk_obj.read()
        if not t.m_Name.endswith('.skel'):
            return []                         # JSON 骨骼只有原版 1406，它不换材质
        raw = t.m_Script.encode('utf-8', 'surrogateescape') if isinstance(t.m_Script, str) else bytes(t.m_Script)
        text = ''
        for x in tt['atlasAssets']:
            at = local(local(x).read_typetree()['atlasFile'])
            if at is not None:
                s = at.read().m_Script
                text += (s if isinstance(s, str) else bytes(s).decode('utf-8', 'ignore')).strip('\r\n') + '\n\n'
        try:
            miss = missing_blend_materials(tt, raw, text)
        except Exception as ex:
            return [f'{nm}：查混合材质时出错：{ex!r}'[:200]]
        kinds = {1: '叠加', 2: '正片叠底', 3: '滤色'}
        return [f'{nm}：{n} 个「{kinds[m]}」插槽没有对应的材质（图集页 {page}），游戏画到会报错'
                for (m, page), n in sorted(miss.items(), key=str)]

    def check_bundle(self, name, data):
        """返回问题列表（字符串）。"""
        probs = []
        try:
            env = UnityPy.load(data)
            m = _main_file(env.file)
            objs = list(env.objects)
            for o in objs:
                o.read_typetree()
        except Exception as ex:
            return [f'资源包读不出来：{ex!r}'[:200]]

        # 2. 平台标记
        try:
            orig = self.sw._read_orig(self.rows[name])
            if orig:
                om = _main_file(UnityPy.load(orig).file)
                if getattr(om, '_m_target_platform', None) != getattr(m, '_m_target_platform', None):
                    probs.append(f'平台标记 {getattr(m, "_m_target_platform", None)}，游戏原包是 '
                                 f'{getattr(om, "_m_target_platform", None)}（加载不了）')
        except Exception:
            pass

        # 自定义战场背景：泛光阈值没抬高的话，亮的图片会让整个画面泛白
        if any(o.type.name == 'GameObject' and o.read().m_Name.startswith((stage.PANEL, stage.BOX)) for o in objs):
            low = [o for o in objs if o.type.name == 'MonoBehaviour' and stage._script_name(o) == 'Bloom'
                   and o.read_typetree()['threshold']['m_Value'] < stage.BLOOM_THRESHOLD - 1e-4]
            if low:
                probs.append(f'战场背景：{len(low)} 处泛光阈值没有抬高，图片会泛白')

        # 3. 外部引用都要能加载到
        own = {c.lower() for c in env.file.files.keys()}
        ok = own | self.loaded_with(name)
        # 只算真正被对象引用的外部文件（并入共享包以后，引用表里会留下没人用的旧条目，游戏不会去加载它们）
        used_fids = set()

        def walk(x):
            if isinstance(x, dict):
                if 'm_FileID' in x and 'm_PathID' in x:
                    if x['m_FileID'] and x['m_PathID']:
                        used_fids.add(x['m_FileID'])
                    return
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        for o in objs:
            # AssetBundle 对象的预加载表会列出全部外部依赖，被引用的包没加载时那一项只是空着，不影响显示
            if o.type.name in ('Texture2D', 'TextAsset', 'AudioClip', 'Mesh', 'AssetBundle'):
                continue
            try:
                walk(o.read_typetree())
            except Exception:
                pass
        ext = {_cab_of(m.externals[i - 1].path).lower() for i in used_fids if 0 < i <= len(m.externals)}
        miss = sorted(c for c in ext - ok if c.startswith('cab-') and not c.startswith(ALWAYS_LOADED))
        if miss:
            probs.append(f'引用了 {len(miss)} 个游戏不会随它加载的包（贴图/材质会缺）：{", ".join(miss[:4])}'
                         + ('…' if len(miss) > 4 else ''))

        # 5. Spine 资源链（2026-12-09 补）：图集资源每一页的图片要有对应的材质贴图（spine-unity 按名字找，找不到加载骨骼
        #    就报错）；骨骼资源要指向包里的骨骼文本和图集资源；JSON 骨骼写的版本要是 4.2（游戏的运行库不认别的版本）
        by_id = {o.path_id: o for o in objs}

        def local(pp):
            return by_id.get(pp.get('m_PathID')) if isinstance(pp, dict) and pp.get('m_FileID') == 0 else None
        for o in objs:
            if o.type.name != 'MonoBehaviour':
                continue
            try:
                tt = o.read_typetree()
            except Exception:
                continue
            nm = tt.get('m_Name', '?')
            if 'atlasFile' in tt and 'materials' in tt:
                af = local(tt['atlasFile'])
                if af is None:
                    probs.append(f'{nm}：图集资源没有图集文本')
                    continue
                at = af.read()
                txt = at.m_Script if isinstance(at.m_Script, str) else bytes(at.m_Script).decode('utf-8', 'ignore')
                pages, new_page = [], True
                for ln in txt.replace('\r\n', '\n').split('\n'):
                    if not ln.strip():
                        new_page = True
                    elif new_page:
                        pages.append(os.path.splitext(ln.strip())[0])
                        new_page = False
                texnames = set()
                for mp in tt['materials']:
                    mo = local(mp)
                    if mo is None:
                        continue
                    for k, v in mo.read_typetree()['m_SavedProperties']['m_TexEnvs']:
                        if k == '_MainTex':
                            to = local(v['m_Texture'])
                            if to is not None:
                                texnames.add(to.read().m_Name)
                miss_p = [p for p in pages if p not in texnames]
                if miss_p:
                    probs.append(f'{nm}：图集页 {miss_p[:3]} 没有对应的材质贴图（有 {sorted(texnames)[:3]}）')
            if 'skeletonJSON' in tt and 'atlasAssets' in tt:
                if local(tt['skeletonJSON']) is None:
                    probs.append(f'{nm}：骨骼资源没有骨骼文本')
                if not tt['atlasAssets'] or any(local(x) is None for x in tt['atlasAssets']):
                    probs.append(f'{nm}：骨骼资源的图集资源不在包里')
                    continue
                probs += self.blend_probs(tt, nm, local)

        # 6. 材质引用的外部对象要真的存在（按这次写进游戏的新内容查）
        dep_names = set()
        todo = [name]
        while todo:
            n_ = todo.pop()
            for d in self.deps.get(n_, ()):
                if d in self.rows and d not in dep_names:
                    dep_names.add(d)
                    todo.append(d)
        cab_owner = {}
        for d in dep_names:
            for c in self.cabs(d):
                cab_owner[c] = d
        for o in objs:
            if o.type.name != 'Material':
                continue
            try:
                tt = o.read_typetree()
            except Exception:
                continue
            for k_, v_ in tt['m_SavedProperties']['m_TexEnvs']:
                t_ = v_['m_Texture']
                fid = t_.get('m_FileID') or 0
                if not (0 < fid <= len(m.externals)) or not t_.get('m_PathID'):
                    continue
                cab = _cab_of(m.externals[fid - 1].path).lower()
                owner = cab_owner.get(cab)
                if not owner:
                    continue
                ids = self.objects_of_cab(owner, cab)
                if ids is not None and t_['m_PathID'] not in ids:
                    probs.append(f'材质 {tt.get("m_Name")} 的 {k_} 引用的对象在 {owner} 里不存在（显示成一片白）')

        # 4. Spine：JSON 骨骼引用的区域都要在图集里
        texts, skels = {}, {}
        for o in objs:
            if o.type.name == 'TextAsset':
                t = o.read()
                s = t.m_Script
                if t.m_Name.endswith('.skel'):
                    skels[t.m_Name] = s.encode('utf-8', 'surrogateescape') if isinstance(s, str) else bytes(s)
                    continue
                texts[t.m_Name] = s if isinstance(s, str) else bytes(s).decode('utf-8', 'ignore')
        atlases = [v for k, v in texts.items() if k.endswith('.atlas')]
        if atlases:
            import json
            have = set().union(*(classic.atlas_region_names(a) for a in atlases))
            # 二进制骨骼（2026-12-10 起一代主战者也写成二进制）：区域名按原样比（运行库读图集时去掉两端空格，引用不去）
            for k, v in skels.items():
                try:
                    bad = {r for r in skel_regions(v) if r not in have}
                except Exception as ex:
                    probs.append(f'Spine 骨骼 {k} 解析不了：{ex!r}'[:200])
                    continue
                if bad:
                    probs.append(f'Spine 骨骼 {k} 有 {len(bad)} 个区域图集里没有（整个骨骼会加载失败）：'
                                 + '、'.join(repr(x) for x in sorted(bad)[:5]))
            for k, v in texts.items():
                if not k.endswith('.json') or not v.lstrip().startswith('{'):
                    continue
                try:
                    skel = json.loads(v)
                except Exception as ex:
                    probs.append(f'Spine 骨骼 {k} 不是合法的 JSON：{ex}')
                    continue
                ver = str((skel.get('skeleton') or {}).get('spine') or '')
                if not ver.startswith('4.2'):
                    probs.append(f'Spine 骨骼 {k} 写的版本是「{ver}」，游戏只认 4.2')
                skins = skel.get('skins') or []
                if isinstance(skins, dict):
                    skins = [{'attachments': x} for x in skins.values()]
                bad = set()
                for sk in skins:
                    for slot in (sk.get('attachments') or {}).values():
                        for an, a in (slot or {}).items():
                            if isinstance(a, dict) and a.get('type', 'region') in ('region', 'mesh'):
                                r = classic.attachment_region(a, an)
                                if r not in have:
                                    bad.add(r)
                if bad:
                    probs.append(f'Spine 骨骼 {k} 有 {len(bad)} 个区域图集里没有（整个骨骼会加载失败）：'
                                 + '、'.join(sorted(bad)[:5]))
        return probs


def sweep_stale_temp(hours=12):
    """删掉系统临时目录里超过 hours 小时没动过的 svwb_* 文件夹：以前的检查、测试脚本跑完没清理，
    每个几百 MB，几天就能堆满 C 盘。只动 svwb_ 开头的，正在用的（最近改过的）不碰。"""
    root = tempfile.gettempdir()
    cut = time.time() - hours * 3600
    try:
        names = os.listdir(root)
    except OSError:
        return
    for n in names:
        p = os.path.join(root, n)
        try:
            if n.startswith('svwb_') and os.path.isdir(p) and not os.path.islink(p) and os.path.getmtime(p) < cut:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def use_user_backups(sw, data_dir):
    """沙箱的状态是空的，替换时读「原版」会读到游戏里已经被工具改过的文件（来源皮肤、主数据都是改过的）：
    工具备份里有的文件一律用备份里的原版（只读，备份目录不写）。"""
    import glob as _glob
    _bk = {os.path.basename(x): x for x in _glob.glob(os.path.join(data_dir, 'backup', '*', '*'))}
    _ro = sw._read_orig

    def _read_orig(row, *a, **k):
        bp = _bk.get(row.get('h'))
        if bp and os.path.getsize(bp) == row.get('l'):
            with open(bp, 'rb') as fp:
                return xor_file(fp.read(), row['e'])
        return _ro(row, *a, **k)
    sw._read_orig = _read_orig


# ============================================================ 增量替换 vs 整套替换（2026-12-14）
# 「一键替换」默认只重做设置有变化的项（core.SkinSwapper.apply_auto）。这里在虚拟的游戏目录里，从同一个起点出发，
# 分别用增量和整套做同一个方案，比「游戏里应有的全部文件内容」逐字节一致、状态记录一致。
# 组合：改一项 / 改一个换皮 / 同时改多项 / 两项共用输出只改其中一项（普通换皮借一代主战者的边框、
# 自定义卡面放在联动风格的卡上）/ 游戏更新冲掉一部分 / 工具升级标记 / 增量写到一半出错。
# --no-guard：去掉防漏改机制（闭包、冲突检测、自校验、跨组有效签名、跳过标记）做对照，应该报出不一致。

class VFS:
    """虚拟游戏目录：读游戏目录里的文件先看覆盖层；写、删只进覆盖层（真实游戏目录只读）。"""
    NAMES = ('getsize', 'exists', 'isfile', 'stat_key', 'read', 'write_atomic', 'copy_out', 'copy_in',
             'remove', 'makedirs', 'listdir')

    def __init__(self, game):
        self.roots = game_roots(game)
        self.over = {}                    # 规范路径 → 内容 bytes / None（删掉了）
        self.fail_after = None            # 测试中途出错：再写这么多个资源文件后抛异常
        self.fail_copy_in = False         # 测试：还原（拷回备份）资源文件时就出错
        self.real = {k: getattr(type(gamefs.FS), k).__get__(gamefs.FS) for k in self.NAMES}

    def k(self, p):
        return os.path.normcase(os.path.abspath(str(p)))

    def mine(self, k):
        return k.startswith(self.roots)

    def real_bytes(self, k):
        try:
            with open(k, 'rb') as fp:
                return fp.read()
        except OSError:
            return None

    def install(self):
        R, ov = self.real, self
        import zlib

        def getsize(p):
            k = ov.k(p)
            if k in ov.over:
                return -1 if ov.over[k] is None else len(ov.over[k])
            return R['getsize'](p)

        def exists(p):
            k = ov.k(p)
            return (ov.over[k] is not None) if k in ov.over else R['exists'](p)

        def isfile(p):
            k = ov.k(p)
            return (ov.over[k] is not None) if k in ov.over else R['isfile'](p)

        def stat_key(p):
            k = ov.k(p)
            if k in ov.over:
                v = ov.over[k]
                return None if v is None else ('vfs', len(v), zlib.crc32(v))
            return R['stat_key'](p)

        def read(p):
            k = ov.k(p)
            if k in ov.over:
                if ov.over[k] is None:
                    raise FileNotFoundError(p)
                return ov.over[k]
            return R['read'](p)

        def put(k, data, count=True):
            if count and ov.fail_after is not None and os.sep + 'dat' + os.sep in k:
                if ov.fail_after <= 0:
                    raise OSError('（测试）模拟写到一半游戏启动、文件被占用')
                ov.fail_after -= 1
            ov.over[k] = data

        def write_atomic(p, data):
            k = ov.k(p)
            if ov.mine(k):
                return put(k, bytes(data))
            return R['write_atomic'](p, data)

        def copy_out(src, dst):
            k = ov.k(src)
            if k in ov.over:
                if ov.over[k] is None:
                    raise FileNotFoundError(src)
                with open(dst, 'wb') as fp:
                    fp.write(ov.over[k])
                return
            return R['copy_out'](src, dst)

        def copy_in(src, dst):
            k = ov.k(dst)
            if ov.mine(k):
                if ov.fail_copy_in and os.sep + 'dat' + os.sep in k:
                    raise OSError('（测试）模拟还原到一半游戏启动、文件被占用')
                with open(src, 'rb') as fp:
                    return put(k, fp.read(), False)      # 还原（拷回备份）不算，测的是写新内容写到一半
            return R['copy_in'](src, dst)

        def remove(p):
            k = ov.k(p)
            if ov.mine(k):
                ov.over[k] = None
                return
            return R['remove'](p)

        def makedirs(p):
            if ov.mine(ov.k(p)):
                return
            return R['makedirs'](p)

        def listdir(p):
            kd = ov.k(p)
            names = set(R['listdir'](p))
            for k, v in ov.over.items():
                if os.path.dirname(k) == kd:
                    (names.add if v is not None else names.discard)(os.path.basename(k))
            return sorted(names)
        for n, f in (('getsize', getsize), ('exists', exists), ('isfile', isfile), ('stat_key', stat_key),
                     ('read', read), ('write_atomic', write_atomic), ('copy_out', copy_out), ('copy_in', copy_in),
                     ('remove', remove), ('makedirs', makedirs), ('listdir', listdir)):
            setattr(gamefs.FS, n, f)

    def diff(self, a, b):
        """两份覆盖层「游戏里实际的内容」不一样的路径（没在覆盖层里的按真实游戏文件算）。"""
        out = []
        for k in sorted(set(a) | set(b)):
            va = a[k] if k in a else self.real_bytes(k)
            vb = b[k] if k in b else self.real_bytes(k)
            if va != vb:
                out.append(k)
        return out


def _link_tree(src, dst):
    """备份目录快照：硬链接（备份文件写好后不会再改，只会新建/删除），不占空间、很快。"""
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    if not os.path.isdir(src):
        return

    def cp(a, b):
        try:
            os.link(a, b)
        except OSError:
            shutil.copy2(a, b)
    shutil.copytree(src, dst, copy_function=cp)


STATE_KEYS = ('applied', 'card_art', 'card_style', 'xstyles', 'card_style_keepvoice', 'card_style_facevoice', 'card_quiet', 'card_faces',
              'foil_scenes', 'classic_evo1', 'classic_zevo', 'vsown', 'frame_gold', 'frame_gold_cards', 'card_setfx', 'names',
              'avatar', 'park', 'title', 'pet', 'classic', 'classic_noframe', 'classic_addframe', 'classic_hosts', 'classic_adjust', 'classic_vsimg_adj', 'sleeve_fx', 'custom_cards',
              'stages', 'stage_swaps', 'classic_algo', 'classic_ident', 'hotfix', 'grow', 'logic')


def _canon(x):
    """比较用：列表不计顺序（增量时没重做的一代主战者排在前面，整套按方案顺序）。"""
    import json as _j
    if isinstance(x, dict):
        return {str(k): _canon(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return sorted((_canon(v) for v in x), key=lambda v: _j.dumps(v, sort_keys=True, default=str))
    return x


def state_view(st):
    v = {k: _canon(st.get(k)) for k in STATE_KEYS}
    v['files'] = {h: [r.get('name'), r.get('new'), sorted(r.get('groups') or [])] for h, r in (st.get('files') or {}).items()}
    v['inc.sigs'] = (st.get('inc') or {}).get('sigs')
    v['inc_dirty'] = bool(st.get('inc_dirty'))
    return v


class IncTester:
    def __init__(self, game, data_dir, tmp, no_guard=False):
        import copy
        self.copy = copy
        self.game, self.data_dir, self.tmp = game, data_dir, tmp
        self.vfs = VFS(game)
        self.vfs.install()
        self.logs = []
        self.sw = SkinSwapper(game, tmp, log=lambda m, level='info': self.logs.append((level, m)))
        use_user_backups(self.sw, data_dir)
        # 自定义卡面、战场背景、Mod 的图片读用户数据目录里的（只读）；测试自己加的自定义卡面图放临时目录
        self.sw.stages_dir = os.path.join(data_dir, 'stages')
        self.sw.mods_dir = os.path.join(data_dir, 'mods')
        self.sw.custom_cards_dir = os.path.join(tmp, 'test_custom_cards')
        if os.path.isdir(os.path.join(data_dir, 'custom_cards')):
            shutil.copytree(os.path.join(data_dir, 'custom_cards'), self.sw.custom_cards_dir)
        self.b = backend_for(data_dir)
        self.cfg0 = copy.deepcopy(self.b.cfg)
        self.no_guard = no_guard
        self.results = []

    # ---- 起点 / 快照
    def snap(self, tag):
        d = os.path.join(self.tmp, 'snap_' + tag)
        _link_tree(self.sw.backup_dir, os.path.join(d, 'backup'))
        import json as _j
        return {'over': dict(self.vfs.over), 'state': _j.dumps(self.sw.state), 'dir': d}

    def restore(self, s):
        import json as _j
        self.vfs.over = dict(s['over'])
        self.vfs.fail_after = None
        self.vfs.fail_copy_in = False
        _link_tree(os.path.join(s['dir'], 'backup'), self.sw.backup_dir)
        self.sw.state = _j.loads(s['state'])
        self.sw._save_state()

    def run(self, cfg, full):
        self.b.cfg = self.copy.deepcopy(cfg)
        self.b._sync_sw(self.sw)
        swaps = self.b._engine_swaps()
        t0 = time.time()
        _c, report, info = self.sw.apply_auto(swaps, full=full)
        info['secs'] = time.time() - t0
        info['report'] = report
        return info

    def case(self, name, cfg, prep=None, mid_fail=None, expect=None):
        """从起点 S0 出发：prep(self) 改游戏/状态 → 增量 → 记结果；再从 S0 出发 → prep → 整套；比较。
        expect：'inc' 应该走增量 / 'full' 应该整套 / None 不管。"""
        print(f'\n【{name}】', flush=True)
        self.restore(self.s0)
        if prep:
            prep(self)
        note = ''
        if mid_fail is not None:
            self.vfs.fail_after = mid_fail
            try:
                self.run(cfg, False)
                note = '（没能在写到一半时出错）'
                self.results.append((name, False, '这项改动写的文件太少，没有在写到一半时出错，用例要换一项改动'))
            except Exception as ex:
                note = f'第一次增量写到一半出错：{ex}；状态记录 inc_dirty={self.sw.state.get("inc_dirty")}'
            self.vfs.fail_after = None
            print('  ' + note, flush=True)
            if not self.sw.state.get('inc_dirty'):
                self.results.append((name, False, '写到一半出错后没有标记「未收尾」'))
                print('  ✗ 写到一半出错后没有标记「未收尾」')
        n_log = len(self.logs)
        inc = self.run(cfg, False)
        over_i, st_i = dict(self.vfs.over), state_view(self.sw.state)
        seg = next((m for _lv, m in self.logs[n_log:] if m.startswith('增量替换：算变化')), '')
        self.restore(self.s0)
        if prep:
            prep(self)
        full = self.run(cfg, True)
        over_f, st_f = dict(self.vfs.over), state_view(self.sw.state)
        # 公平计时：第一次增量时这组的新内容还没算过（缓存是冷的），整套是在它之后跑的。再从起点用热缓存跑一次增量
        hot = None
        if mid_fail is None and inc['mode'] == 'inc':
            self.restore(self.s0)
            if prep:
                prep(self)
            hot = self.run(cfg, False)['secs']
        fdiff = self.vfs.diff(over_i, over_f)
        sdiff = sorted(k for k in st_f if st_i.get(k) != st_f.get(k))
        mode = (f'增量，重做 {len(inc["groups"])} 项：{"、".join(inc["groups"]) or "（只重算主数据和游戏代码）"}'
                if inc['mode'] == 'inc' else f'整套（{inc["why"]}）')
        print(f'  增量路径：{mode}；用时 {inc["secs"]:.1f} 秒（缓存热时 {hot if hot is None else round(hot, 1)} 秒；'
              f'整套 {full["secs"]:.1f} 秒）' + (f'\n  {seg}' if seg else ''))
        ok = not fdiff and not sdiff
        why = []
        if fdiff:
            why.append(f'{len(fdiff)} 个游戏文件和整套替换的不一样：' + '、'.join(self._fname(k) for k in fdiff[:6]))
        if sdiff:
            why.append('状态记录不一样：' + '、'.join(sdiff[:8]))
            if 'files' in sdiff:
                fi, ff = st_i['files'], st_f['files']
                dd = [h for h in set(fi) | set(ff) if fi.get(h) != ff.get(h)]
                why.append('（files 不同 ' + '、'.join(f'{(fi.get(h) or ff.get(h))[0]}：增量 {fi.get(h) and fi[h][1:]} / 整套 {ff.get(h) and ff[h][1:]}' for h in dd[:3]) + '）')
        if expect and inc['mode'] != expect:
            why.append(f'应该走{"增量" if expect == "inc" else "整套"}，实际走了{"增量" if inc["mode"] == "inc" else "整套"}')
            ok = ok and self.no_guard     # 去掉机制时走哪条路不作要求
        print(('  ✓ 和整套替换逐字节一致、状态一致' if ok else '  ✗ ' + '；'.join(why)), flush=True)
        self.results.append((name, ok, '；'.join(why), inc['mode'], hot if hot is not None else inc['secs'],
                             full['secs'], len(inc['groups'])))
        return ok

    def against_full(self, name, cfg, act, extra=None, prep=None):
        """从起点出发做 act(self)（出异常算问题），结果和「从起点按 cfg 整套替换」比；extra(self) 返回额外问题列表。
        prep(self)：两边都先做的准备（结果和之前替换过什么有关时用，比如借到的边框位置优先沿用上次的）。"""
        print(f'\n【{name}】', flush=True)
        self.restore(self.s0)
        if prep:
            prep(self)
        why = []
        try:
            act(self)
        except Exception as ex:
            why.append(f'出错：{ex!r}'[:200])
        if extra:
            why += extra(self)
        over_a, st_a = dict(self.vfs.over), state_view(self.sw.state)
        self.restore(self.s0)
        if prep:
            prep(self)
        self.run(cfg, True)
        over_f, st_f = dict(self.vfs.over), state_view(self.sw.state)
        fdiff = self.vfs.diff(over_a, over_f)
        sdiff = sorted(k for k in st_f if st_a.get(k) != st_f.get(k))
        if fdiff:
            why.append(f'{len(fdiff)} 个游戏文件和整套替换的不一样：' + '、'.join(self._fname(k) for k in fdiff[:6]))
        if sdiff:
            why.append('状态记录不一样：' + '、'.join(sdiff[:8]))
        ok = not why
        print(('  ✓ 和整套替换逐字节一致、状态一致' if ok else '  ✗ ' + '；'.join(why)), flush=True)
        self.results.append((name, ok, '；'.join(why)))
        return ok

    def sync(self, cfg):
        self.b.cfg = self.copy.deepcopy(cfg)
        self.b._sync_sw(self.sw)
        return self.b._engine_swaps()

    def _fname(self, k):
        h = os.path.basename(k)
        rows = getattr(self, '_byh', None)
        if rows is None:
            rows = self._byh = {r['h']: n for n, r in self.sw._rows().items()}
        return short_name(rows.get(h) or k)


def short_name(n):
    return n if len(n) < 60 else '…' + n[-57:]


def tone(freq, sec=0.4):
    """测试用的一小段声音（WAV 字节）。"""
    import io
    import math
    import struct
    import wave
    b = io.BytesIO()
    with wave.open(b, 'wb') as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(b''.join(struct.pack('<h', int(9000 * math.sin(6.2832 * freq * i / 22050)))
                               for i in range(int(22050 * sec))))
    return b.getvalue()


def voice_cases(T, cfg, rows):
    """5a. 2026-12-22 一代卡面连语音一起换：两张卡（一张在游戏里有卡牌风格、一张没有），增量和整套要一样，语音包要真的写了；
    之后只替换别的项，装了风格的那张不能被改回风格图（主数据是整份重算的）。"""
    import copy
    import hashlib
    from PIL import Image
    from svwb_skinswap import cardvoice
    from svwb_skinswap.core_base import MASTER_NAME
    from svwb_skinswap.master import MasterMemory
    sw = T.sw
    mm = MasterMemory(sw._read_orig(rows[MASTER_NAME]))
    crm = {r[0]: r[38] for r in mm.table('CardResourceMaster')}
    bank = {r[0]: crm.get(r[2]) for r in mm.table('CardMaster') if r[5] == 0}     # 界面里只能选普通版；闪卡版的文件和 cards 组共用，查不出漏改
    have = sw._card_banks(rows, {b for b in bank.values() if b})
    busy = sw._custom_hidden() | {int(k) for k in T.cfg0.get('custom_cards') or {}}       # 工具里另选了风格、异画的以那边为准
    free = [c for c, b in sorted(bank.items()) if c not in busy and any(sw._file_ok(d) for _n, d in have.get(b) or [])]
    styled = {r[1] for r in mm.table('CardStyleResource')}                  # 游戏里有风格的卡
    picks = [next((c for c in free if (c in styled) == w), None) for w in (True, False)]
    picks = [c for c in picks if c]
    if not picks:
        print('（没有能换语音的卡，跳过「一代卡牌语音」组合）')
        return
    d = sw.custom_cards_dir
    os.makedirs(d, exist_ok=True)
    Image.new('RGB', (600, 800), (200, 90, 30)).save(os.path.join(d, 'voice_test.png'))
    with open(os.path.join(d, 'voice_test.zip'), 'wb') as fp:
        fp.write(cardvoice.pack_lines({'1': tone(400), '2': tone(500), '3': tone(600), '4': tone(700)}))

    def ref(f):
        with open(os.path.join(d, f), 'rb') as fp:
            return {'file': f, 'sha1': hashlib.sha1(fp.read()).hexdigest(), 'src': '1000110100'}
    cc = copy.deepcopy(T.cfg0.get('custom_cards') or {})
    for c in picks:
        cc[str(c)] = {'cid': c, 'fit': 'cover', 'evoSame': True, 'normal': ref('voice_test.png'), 'voice': ref('voice_test.zip')}
    c5 = cfg(custom_cards=cc)
    T.case(f'一代卡面连语音一起换：{"、".join(map(str, picks))}', c5, expect='inc')
    want = {dst['h'] for c in picks for _n, dst in have[bank[c]] if sw._file_ok(dst)}
    miss = want - set(sw.state.get('files') or {})
    print(f'  {"✗" if miss else "✓"} 应该换的 {len(want)} 个卡牌语音包，写了 {len(want) - len(miss)} 个', flush=True)
    T.results.append(('一代卡牌语音包真的写了', not miss, f'少写 {len(miss)} 个' if miss else ''))
    c6 = copy.deepcopy(c5)
    c6['card_art'] = list(c6.get('card_art') or [])[:-1] or [10174110]
    T.case('有风格的卡换了一代卡面：之后只改别的项', c6, prep=lambda t: t.run(c5, True), expect='inc')
    # 2026-12-24 同时选着卡牌风格时一代语音让位；取消风格后要补写，后来才选风格的要换回原版语音包
    sid = {r[1]: r[0] for r in mm.table('CardStyleResource')}.get(picks[0])
    if sid:
        c7 = copy.deepcopy(c5)
        c7['card_style'] = dict(c7.get('card_style') or {}, **{str(picks[0]): sid})
        T.case('一代语音因为选了风格没换：取消风格后要补上', c5, prep=lambda t: t.run(c7, True), expect='inc')
        T.case('一代语音换好后又选了风格：语音包换回原版', c7, prep=lambda t: t.run(c5, True), expect='inc')
        c8 = dict(copy.deepcopy(c7), card_style_facevoice=[picks[0]])
        T.case('选了风格的卡语音改用一代的', c8, prep=lambda t: t.run(c7, True), expect='inc')
        got = {dst['h'] for _n, dst in have[bank[picks[0]]] if sw._file_ok(dst)} <= set(sw.state.get('files') or {})
        T.results.append(('选了风格的卡，一代语音真的写了', got, '' if got else '语音包没写'))
        T.case('选了风格的卡语音从一代改回风格的', c7, prep=lambda t: t.run(c8, True), expect='inc')


def addframe_cases(T, cfg, rows):
    """5c. 2026-12-24 没有专属边框的皮肤放一代主战者也带边框：打开、关掉、用着的小头像包被换皮占走、只替换选中的。
    直接核对写出去的内容：主数据、小头像包里多了能按名字读到的精灵图、原来的头像没变、别的皮肤的边框一张没动、代码补丁名单。"""
    import copy
    from svwb_skinswap import hotfix
    from svwb_skinswap.core_base import MASTER_NAME
    from svwb_skinswap.core_classic import FRAME_ASSETS
    from svwb_skinswap.master import MasterMemory
    sw = T.sw
    if sw.is_intl() or not sw.classic_pack:
        print('（国际服或没有一代数据包，跳过「另外加边框」组合）')
        return
    T.restore(T.s0)
    T.sync(cfg())
    swaps0 = [list(x) for x in T.cfg0.get('swaps') or []]
    pairs0 = [[str(a), str(c)] for a, c in T.cfg0.get('classic') or []]
    used = {a for a, _ in pairs0} | {str(y) for x in swaps0 for y in x[:2]}
    down = {c['id'] for c in sw.catalogue() if c['downloaded']}
    can = sorted((sw.classic_add_targets(rows) & down) - used, key=int)
    cids = [c for c in sorted(sw.classic_pack.leaders) if c not in {c for _a, c in pairs0}][:3]
    if len(can) < 4 or len(cids) < 3:
        print('（没有能加边框的普通皮肤，跳过「另外加边框」组合）')
        return
    three, x = can[:3], can[3]

    def frames_written(st):
        return {r['name'] for r in (st.get('files') or {}).values() if r['name'].startswith(FRAME_ASSETS)}
    frames0 = frames_written(json_loads(T.s0['state']))

    def pics(raw):
        """包里 {(名字, 类型)} 和原来那张贴图的像素。"""
        env = UnityPy.load(raw)
        ab = next(o for o in env.objects if o.type.name == 'AssetBundle').read_typetree()
        kind = {o.path_id: o for o in env.objects}
        tex = next(kind[v['asset']['m_PathID']] for _k, v in ab['m_Container'] if kind[v['asset']['m_PathID']].type.name == 'Texture2D')
        return [(k, kind[v['asset']['m_PathID']].type.name) for k, v in ab['m_Container']], tex.read().image.tobytes()

    def look(t, want):
        """现在写进（虚拟）游戏目录的样子对不对。want：应该带边框的普通皮肤。返回问题列表。"""
        st, why = t.sw.state, []
        hosts, files = st.get('classic_hosts') or {}, st.get('files') or {}
        flat = [h for hs in hosts.values() for h in hs]
        if set(hosts) != set(want) or len(set(flat)) != 6 * len(want):
            why.append(f'小头像包分得不对：{hosts}')
        by = {str(r[0]): r for r in MasterMemory(xor_file(gamefs.FS.read(t.sw._path(rows[MASTER_NAME]['h'])), rows[MASTER_NAME]['e'])).table('LeaderSkinMaster')}
        orig, chk = t.sw._lsm(), Checker(t.sw)
        for a in three:
            if (by[a][6], by[a][9]) != ((2, 0) if a in want else (orig[a][6], orig[a][9])):
                why.append(f'{a} 的主数据不对：{by[a][6]}、{by[a][9]}')
        for a, hs in hosts.items():
            for h in hs:
                n = f'Card/Header/log_leader_{h}'
                if f'skin:{a}' not in ((files.get(rows[n]['h']) or {}).get('groups') or []):
                    why.append(f'{n} 没写，或者没记到 {a} 名下')
                    continue
                now = xor_file(gamefs.FS.read(t.sw._path(rows[n]['h'])), rows[n]['e'])
                (keys, px), (keys0, px0) = pics(now), pics(t.sw._read_orig(rows[n]))
                if keys != keys0 + [(n, 'Sprite')] or px != px0:
                    why.append(f'{n} 里的东西不对：{keys}，原来的头像{"没变" if px == px0 else "变了"}')
                why += chk.check_bundle(n, now)
        if frames_written(st) != frames0:
            why.append(f'动了别的皮肤的边框：{sorted(frames_written(st) ^ frames0)[:4]}')
        act = hotfix.live_copies(hotfix.status(t.sw.data_dir))
        if not act or any(s.get('frames') != {int(a): tuple(map(int, hs)) for a, hs in hosts.items()} for s in act):
            why.append(f'代码补丁名单不对：{[(s.get("evo"), s.get("frames")) for s in act]}')
        return why

    def note(name, want, why=None):
        why = look(T, want) if why is None else why
        print('  ✓ 主数据、边框图、代码名单都对，别的皮肤和原来的头像都没动' if not why else '  ✗ ' + '；'.join(why[:5]), flush=True)
        T.results.append((name, not why, '；'.join(why)))
    c1 = cfg(classic=pairs0 + [[a, c] for a, c in zip(three, cids)], classic_addframe=three)
    T.case(f'普通皮肤带一代边框：{"、".join(three)}', c1, expect='inc')
    note('带边框写出去的内容', three)
    c2 = dict(copy.deepcopy(c1), classic_addframe=three[1:])
    T.case(f'{three[0]} 改成不带边框，其它照旧', c2, prep=lambda t: t.run(c1, True), expect='inc')
    note('改成不带边框后写出去的内容', three[1:])
    T.restore(T.s0)
    T.run(c1, True)
    busy = next((h for hs in T.sw.state['classic_hosts'].values() for h in hs if h in down), None)
    if not busy:
        T.results.append(('小头像包被占走的组合', False, '没找到能拿来换皮的小头像包'))
        return
    c3 = dict(copy.deepcopy(c1), swaps=copy.deepcopy(swaps0) + [[busy, x, ['portrait']]])
    T.case(f'用着的小头像包被换皮占走：{busy} ← {x}', c3, prep=lambda t: t.run(c1, True), expect='inc')
    note('小头像包被占走后写出去的内容', three)

    def pick(t):
        t.sw.apply(t.sync(c3), only={f'skin:{busy}'})
        note('只替换选中的占走小头像包后写出去的内容', three, look(t, three))
        t.run(c3, False)
    T.against_full(f'只替换选中的 {busy} ← {x} 后再一键替换', c3, pick, prep=lambda t: t.run(c1, True))


def busy_revert_case(T, cfg):
    """审查 7：增量替换要换回原版的文件正被占用。允许报错、允许留着「没做完」的标记、也允许自动改成整套做完；
    不允许的是：下次一键替换说「没有需要改的」，游戏里却和整套替换的结果不一样。"""
    sw = T.sw
    print('\n【审查 7：还原时文件被占用，不能把没做完的当成做完】', flush=True)
    T.restore(T.s0)
    swaps = T.sync(cfg)
    T.vfs.fail_copy_in = True
    try:
        sw.apply_auto(swaps)
        err = ''
    except Exception as ex:
        err = str(ex)
    T.vfs.fail_copy_in = False
    if not err:                       # 像 server._do_apply 那样记上指纹
        sw.state['fp'] = 'test-fp'
        sw.state['code_stat'] = {p: list(gamefs.FS.stat_key(p) or []) for p in sw.code_files()}
    T.b.sw = sw
    skip = T.b._quick_skip_ok('test-fp')
    over, st = dict(T.vfs.over), state_view(sw.state)
    T.restore(T.s0)
    T.run(cfg, True)
    full = state_view(sw.state)
    diff = len(T.vfs.diff(over, dict(T.vfs.over))) + sum(st.get(k) != full.get(k) for k in full)
    ok = not (skip and diff)
    print(f'  （{"报错：" + err if err else "没报错"}；下次{"会" if skip else "不会"}快速跳过；和整套替换有 {diff} 处不同）')
    print('  ✓ 没有把没做完的当成做完' if ok else '  ✗ 没做完，下次一键替换却会说「没有需要改的」', flush=True)
    T.results.append(('审查 7：还原时文件被占用', ok, '' if ok else '没做完却会被快速跳过'))


def inc_equivalence(game, data_dir, tmp, no_guard=False):
    """增量替换和整套替换等价检查。返回有问题的组合数。"""
    import copy
    if no_guard:
        os.environ['SVWB_INC_NO_GUARD'] = '1'
        print('\n==== 去掉防漏改机制（对照）：增量 vs 整套等价检查 ====', flush=True)
    else:
        os.environ.pop('SVWB_INC_NO_GUARD', None)
        print('\n==== 增量替换 vs 整套替换 等价检查 ====', flush=True)
    T = IncTester(game, data_dir, tmp, no_guard)
    sw, cfg0 = T.sw, T.cfg0
    t0 = time.time()
    # 起点 S0：按用户现在的配置整套替换一次（增量记录从这里开始有）
    info = T.run(cfg0, True)
    print(f'起点：整套替换用时 {info["secs"]:.0f} 秒，写了 {len(sw.state.get("files") or {})} 个文件', flush=True)
    multi = [r for r in (sw.state.get('files') or {}).values() if len(r.get('groups') or []) > 1]
    print(f'  其中 {len(multi)} 个文件由多项共同写成：'
          + '、'.join(f'{short_name(r["name"])}（{"+".join(r["groups"])}）' for r in multi[:4]), flush=True)
    T.s0 = T.snap('s0')
    rows = sw._rows()

    def cfg(**kw):
        c = copy.deepcopy(cfg0)
        c.update(kw)
        return c

    # 1. 改一项（卡面异画少一张：cards 组）
    art = list(cfg0.get('card_art') or [])
    c1 = cfg(card_art=art[:-1]) if art else cfg(card_art=[10174110])
    T.case('改一项：卡面异画少一张', c1, expect='inc')
    # 2. 改一个换皮（只换其中几部分）
    swaps0 = [list(x) for x in cfg0.get('swaps') or []]
    if swaps0:
        s2 = copy.deepcopy(swaps0)
        s2[-1] = [s2[-1][0], s2[-1][1], ['model', 'voice', 'subtitle']]
        T.case(f'改一个换皮：{s2[-1][0]} 只换模型、语音、字幕', cfg(swaps=s2), expect='inc')
    # 3. 同时改多项：异画 + 战场构图 + 乐园小人 + 删一张主页插画
    st3 = copy.deepcopy(cfg0.get('stages') or {})
    for v in st3.values():
        v['zoom'] = round(float(v.get('zoom', 1)) * 1.25, 3)
    c3 = cfg(card_art=c1['card_art'], stages=st3, avatar=(cfg0.get('avatar') or [])[:-1],
             home_swaps=(cfg0.get('home_swaps') or [])[1:])
    T.case('同时改多项：异画 + 战场背景构图 + 乐园小人 + 取消一张主页插画', c3, expect='inc')
    # 4. 两项共用输出、只改其中一项：普通换皮把放了一代主战者（带专属边框）的皮肤当来源 → 那位一代主战者不挂边框
    ft = sw.classic_frame_targets(rows)
    pairs = [(str(a), str(c)) for a, c in cfg0.get('classic') or []]
    tgt = next((a for a, _c in pairs if a in ft), None)
    x = cc = None
    if tgt:
        cat = sw.catalogue()
        used = {str(x[0]) for x in swaps0} | {a for a, _ in pairs} | {str(x[1]) for x in swaps0}
        x = next((c['id'] for c in cat if c['downloaded'] and sw.classic_plain(c) and c['id'] not in used), None)
        if x:
            s4 = copy.deepcopy(swaps0) + [[x, tgt, ['evolve']]]
            T.case(f'共用输出只改一项：新换皮 {x} ← {tgt}（{tgt} 上的一代主战者因此不挂边框）', cfg(swaps=s4), expect='inc')
    else:
        print('（方案里没有挂专属边框的一代主战者，跳过「借边框」组合）')
    # 5. 共用输出：给联动风格的卡加一张自定义卡面（联动风格让位，同一批卡牌文件换成自定义卡面写）
    xs = sorted(sw.xstyles_effective())
    if xs:
        from PIL import Image
        d = sw.custom_cards_dir
        os.makedirs(d, exist_ok=True)
        Image.new('RGB', (600, 800), (40, 120, 200)).save(os.path.join(d, 'test.png'))
        import hashlib
        h1 = hashlib.sha1(open(os.path.join(d, 'test.png'), 'rb').read()).hexdigest()
        cc = {str(xs[0]): {'cid': xs[0], 'fit': 'cover', 'evoSame': True, 'normal': {'file': 'test.png', 'sha1': h1}}}
        T.case(f'共用输出只改一项：联动风格卡 {xs[0]} 换成自定义卡面', cfg(custom_cards=cc), expect='inc')
    else:
        print('（没有生效的联动风格，跳过「自定义卡面占联动风格的卡」组合）')
    voice_cases(T, cfg, rows)
    addframe_cases(T, cfg, rows)
    c1s = next((b for _a, b in cfg0.get('sleeves') or [] if sw.sleeve1 and str(b).startswith('c1_') and sw.sleeve1.fx(b)), None)
    if c1s:
        T.case(f'只调一代动态卡背的特效亮度：{c1s}', cfg(sleeve_fx={c1s: 60}), expect='inc')
    if not sw.is_intl():
        T.case('只开伙伴显示', cfg(pet_show=1000100), expect='inc')
    # 5b. 一个文件由两项共写（状态记录里标成两项），只改其中一项：另一项也要一起重做（共享输出闭包）
    if len(swaps0) >= 2:
        A, B = str(swaps0[0][0]), str(swaps0[1][0])

        def share(t):
            st = t.sw.state
            fs = st['files']
            ha = next((h for h, r in fs.items() if r.get('groups') == [f'skin:{A}']), None)
            if ha:
                fs[ha]['groups'] = sorted([f'skin:{A}', f'skin:{B}'])
                sg = st['inc']['sigs']
                fs[ha]['sig'] = t.sw._file_sig(fs[ha]['groups'], sg, t.sw._global_sig(sg))
            t.sw._save_state()
        s5 = copy.deepcopy(swaps0)
        s5[1] = [s5[1][0], s5[1][1], ['model', 'voice', 'subtitle']]
        T.case(f'一个文件由 {A}、{B} 两项共写，只改 {B}', cfg(swaps=s5), prep=share, expect='inc')
    # 6. 游戏更新冲掉一部分：两个换皮文件、主数据、游戏代码换回原版（设置不变）
    files0 = json_loads(T.s0['state']).get('files') or {}
    from svwb_skinswap.core import MASTER_NAME

    def wipe(t):
        hs = [h for h, r in files0.items() if r.get('name') == MASTER_NAME]
        hs += [h for h, r in files0.items() if (r.get('groups') or [''])[0].startswith('skin:')][:2]
        for h in hs:
            t.vfs.over.pop(t.vfs.k(t.sw._path(h)), None)
        for p in (json_loads(t.s0['state']).get('hotfix') or {}):
            t.vfs.over.pop(t.vfs.k(p), None)
    T.case('游戏更新冲掉一部分：主数据、两个换皮文件、游戏代码变回原版', cfg0, prep=wipe, expect='inc')

    # 7. 工具升级标记（旧版状态缺新字段）：要整套，且合并成一条提示
    def old_state(t):
        st = t.sw.state
        st.pop('vsown', None)
        st.pop('classic_evo1', None)
        st['sleeve1_algo'] = 'old'
        t.sw._save_state()
    T.restore(T.s0)
    old_state(T)
    T.b.cfg = copy.deepcopy(cfg0)
    T.b._sync_sw(sw)
    from svwb_skinswap.core import reason_kind
    ups = [r for r in sw.update_reasons(T.b._engine_swaps()) if reason_kind(r) == 'upgrade']
    print(f'\n工具升级标记：找到 {len(ups)} 条升级要重做的原因（合并成一条提示）：' + ' | '.join(u[:30] for u in ups))
    if len(ups) < 2 and not no_guard:
        T.results.append(('升级原因合并', False, f'只找到 {len(ups)} 条升级原因'))
    T.case('工具升级标记（旧版状态）', cfg0, prep=old_state, expect='full')
    # 8. 增量写到一半出错（游戏中途启动）：要标记未收尾，下次整套，结果一样
    T.case('增量写到一半出错，再点一键替换', c3, mid_fail=1, expect='full')      # 要用会写好几个文件的改动

    # ---- 2026-12-14 增量替换专项审查查出的问题（每项都先在没修的代码上确认能报出，修好后通过）----
    # 审查 1：游戏开着（hold_meta）时资源索引指纹的缓存被记到新 meta 名下 → 游戏更新后本该整套却走增量
    print('\n【审查 1：游戏开着时资源索引指纹不能张冠李戴】', flush=True)
    T.restore(T.s0)
    r1 = sw._rows()
    fp1 = sw._rows_fp(r1)
    r2 = dict(r1)                                   # 模拟游戏更新后新读的资源表：有一项换了哈希
    k1 = next(iter(r2))
    r2[k1] = dict(r2[k1], h='AAAAAAAAAAAAAAAAAAAAAAAAAA')
    sw.hold_meta = True
    try:
        sw._rows_fp(r1)                             # 游戏开着时拿旧表算一次
    finally:
        sw.hold_meta = False
    fp2 = sw._rows_fp(r2)
    ok1 = fp2 != fp1
    print('  ✓ 新资源表的指纹和旧表不同' if ok1 else '  ✗ 新资源表拿到了旧表的指纹（游戏更新后会误走增量）', flush=True)
    T.results.append(('审查 1：游戏开着时资源索引指纹缓存', ok1, '' if ok1 else '新资源表拿到了旧表的指纹'))

    # 审查 3：「只替换选中的」遇到共用文件冲突，不能停在已经还原了一半的状态
    if xs:
        def pick_conflict(t):
            swaps_ = t.sync(cfg(custom_cards=cc))
            t.sw.apply(swaps_, only={f'customcard:{xs[0]}'})
        T.against_full(f'审查 3：只替换选中的（联动风格卡 {xs[0]} 换自定义卡面）遇到共用文件', cfg(custom_cards=cc),
                       pick_conflict)

    # 审查 4：「只替换选中的」按旧设置做出来的组要按实际用的设置记签名，之后一键替换才不会漏改
    if tgt and x:
        c4 = cfg(swaps=copy.deepcopy(swaps0) + [[x, tgt, ['evolve']]])

        def pick_then_inc(t):
            swaps_ = t.sync(c4)
            t.sw.apply(swaps_, only={f'skin:{tgt}'})      # 只替换 tgt：新换皮 X←tgt 还没应用，tgt 照旧挂边框
            t.run(c4, False)                                # 再点一键替换
        T.against_full(f'审查 4：只替换选中的 {tgt}（{x}←{tgt} 还没应用）后再一键替换', c4, pick_then_inc)

    # 审查 5：增量替换期间界面改了自定义卡面，替换结束不能把它恢复成旧值
    print('\n【审查 5：替换期间界面改的设置不能被替换结束时覆盖】', flush=True)
    T.restore(T.s0)
    T.sync(c1)
    new_cc = {}
    orig_ccf = sw._custom_card_files

    def ccf(*a, **k):
        sw.custom_cards = new_cc                  # 模拟界面在替换中途保存了新的自定义卡面设置
        return orig_ccf(*a, **k)
    sw._custom_card_files = ccf
    try:
        sw.apply_auto(T.b._engine_swaps())
    finally:
        sw.__dict__.pop('_custom_card_files', None)
    ok5 = sw.custom_cards is new_cc
    print('  ✓ 保留了界面新改的设置' if ok5 else '  ✗ 替换结束把界面新改的设置恢复成了开始时的旧值', flush=True)
    T.results.append(('审查 5：替换期间界面改的设置', ok5, '' if ok5 else '被恢复成旧值'))

    busy_revert_case(T, c1)

    bad = [r for r in T.results if not r[1]]
    print(f'\n增量等价检查：{len(T.results)} 项，{len(bad)} 项有问题；用时 {time.time() - t0:.0f} 秒', flush=True)
    for r in T.results:
        if len(r) > 4:
            print(f'  {"✓" if r[1] else "✗"} {r[0]}：{"增量" if r[3] == "inc" else "整套"} {r[4]:.1f}s / 整套 {r[5]:.1f}s')
        elif not r[1]:
            print(f'  ✗ {r[0]}：{r[2]}')
    # 清掉快照
    shutil.rmtree(os.path.join(tmp, 'snap_s0'), ignore_errors=True)
    return len(bad)


def json_loads(s):
    import json as _j
    return _j.loads(s)


def main():
    sweep_stale_temp()
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    flags = {a for a in sys.argv[1:] if a.startswith('--')}
    sys.argv = [sys.argv[0]] + args
    tmp = tempfile.mkdtemp(prefix='svwb_check_')
    try:
        bad = 0
        if '--inc-only' not in flags:
            bad += _run(tmp)
            if '--no-cancel' not in flags:
                bad += cancel_check(tmp)
        if '--no-inc' not in flags:
            game = args[0]
            data_dir = args[1] if len(args) > 1 else os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'SVWBSkinSwap')
            # 换一个干净的状态（贴图、生成结果的缓存留着，省时间）
            tmp2 = os.path.join(tmp, 'inc')
            os.makedirs(tmp2, exist_ok=True)
            for n in ('texcache', 'fitcache'):
                if os.path.isdir(os.path.join(tmp, n)) and not os.path.exists(os.path.join(tmp2, n)):
                    os.rename(os.path.join(tmp, n), os.path.join(tmp2, n))
            bad += inc_equivalence(game, data_dir, tmp2, no_guard='--no-guard' in flags)
        sys.exit(1 if bad else 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cancel_check(tmp):
    """9. 整套替换生成到第 3 项时点「取消替换」：要报「已取消」、一个游戏文件都没写、状态记录和开始前一样。
    用一个空的状态目录（没有缓存，生成真的在跑）。返回有问题的个数。"""
    import json as _j
    from svwb_skinswap.core import ApplyCancelled
    game = sys.argv[1]
    data_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'SVWBSkinSwap')
    tmpc = os.path.join(tmp, 'cancel')
    os.makedirs(tmpc, exist_ok=True)
    wrote = sandbox(game)
    t0 = time.time()
    try:
        sw = SkinSwapper(game, tmpc, log=lambda m, level='info': None)
        sw._settle_files = lambda: set()
        use_user_backups(sw, data_dir)
        b = backend_for(data_dir)
        b._sync_sw(sw)
        swaps = b._engine_swaps()
        before = _j.dumps(sw.state or {}, sort_keys=True, default=str)
        asked = []

        def prog(k, n, text):
            if k >= 3 and not asked:
                asked.append(sw.request_cancel())
        try:
            sw.apply(swaps, progress=prog)
            res = '做完了（没来得及取消）'
        except ApplyCancelled:
            res = '已取消'
        except Exception as ex:
            res = f'出错：{ex!r}'[:200]
        after = _j.dumps(sw.state or {}, sort_keys=True, default=str)
        direct = [(op, os.path.basename(path)) for op, path, _d in wrote if op != 'makedirs']
        probs = []
        if asked and not asked[0]:
            probs.append('生成途中点取消被拒绝了（还没开始写游戏文件，应该能取消）')
        if asked and res != '已取消':
            probs.append(f'点了取消，结果是：{res}')
        if res == '已取消' and direct:
            probs.append(f'取消了却写了 {len(direct)} 次游戏文件：{direct[:5]}')
        if res == '已取消' and after != before:
            probs.append('取消后状态记录和开始前不一样')
        if not asked:
            print('（取消检查：方案太小，生成不到第 3 项就做完了，没有检查）', flush=True)
        for p in probs:
            print(f'✗ 取消：{p}', flush=True)
        print(f'取消检查：{res}，写游戏文件 {len(direct)} 次，状态记录{"没变" if after == before else "变了"}，'
              f'用时 {time.time() - t0:.0f} 秒', flush=True)
        return len(probs)
    finally:
        for k in ('write_atomic', 'copy_in', 'remove', 'makedirs'):
            gamefs.FS.__dict__.pop(k, None)


def _run(tmp):
    """原有检查：按当前配置整套替换一次，逐个检查要写进游戏的资源包。返回有问题的个数。"""
    game = sys.argv[1]
    data_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'SVWBSkinSwap')
    t0 = time.time()
    wrote = sandbox(game)
    logs = []
    sw = SkinSwapper(game, tmp, log=lambda m, level='info': logs.append((level, m)))
    # 整体替换会跳过内容没变的文件（2026-12-11 提速）；检查要看到所有输出，这里当作上次写的都不在了，全部重写
    sw._settle_files = lambda: set()
    use_user_backups(sw, data_dir)
    b = backend_for(data_dir)
    b._sync_sw(sw)
    swaps = b._engine_swaps()
    print(f'按 {b.cfg_path} 的配置在沙箱里替换（{len(swaps)} 组换皮，状态放在 {tmp}）……', flush=True)
    changed, report = sw.apply(swaps)
    for line in report:
        if any(w in line for w in ('失败', '出错', '跳过', '可能')):
            print('  替换报告：', line.strip()[:160])
    ck = Checker(sw)
    byh = {r['h']: n for n, r in ck.rows.items()}
    written = {}
    for op, path, data in wrote:
        nm_ = byh.get(os.path.basename(path)) if data is not None else None
        if nm_:
            p_ = xor_file(data, ck.rows[nm_]['e'])
            if p_.startswith(b'UnityFS'):
                written[nm_] = p_
    ck.written = written
    n_ok = n_bad = n_skip = 0
    for op, path, data in wrote:
        if data is None:
            continue
        name = byh.get(os.path.basename(path))
        if not name:
            n_skip += 1
            continue
        plain = xor_file(data, ck.rows[name]['e'])
        if not plain.startswith(b'UnityFS'):
            n_skip += 1                    # 语音包、视频、主数据等不是资源包的文件
            continue
        probs = ck.check_bundle(name, plain)
        if probs:
            n_bad += 1
            for p in probs:
                print(f'✗ {name}：{p}')
        else:
            n_ok += 1
    # 7. 名字：每个带字幕的换皮 A←B，A 的名字要等于 B 的原版名字（原版从工具备份里读，读不到就跳过这项）
    try:
        import glob as _glob
        from svwb_skinswap.core import MASTER_NAME, swap_list, wants
        from svwb_skinswap.master import MasterMemory
        mr = ck.rows[MASTER_NAME]
        bk = _glob.glob(os.path.join(data_dir, 'backup', '**', mr['h']), recursive=True)
        new_m = next((xor_file(dd, mr['e']) for _op, pp, dd in wrote if dd is not None and os.path.basename(pp) == mr['h']), None)
        if bk and new_m:
            orig = {r[0]: r[1] for r in MasterMemory(xor_file(open(bk[0], 'rb').read(), mr['e'])).original_table('MasterTextLabel')}
            now = {r[0]: r[1] for r in MasterMemory(new_m).table('MasterTextLabel')}
            for a, b_, parts in swap_list(swaps):
                if str(b_).isdigit() and wants(parts, 'subtitle') and f'LSPT_N{a}' in now and f'LSPT_N{b_}' in orig:
                    if now[f'LSPT_N{a}'] != orig[f'LSPT_N{b_}']:
                        n_bad += 1
                        print(f'✗ 名字：{a} ← {b_} 叫「{now[f"LSPT_N{a}"]}」，应该是「{orig[f"LSPT_N{b_}"]}」')
        else:
            print('（没找到原版主数据备份，跳过名字检查）')
    except Exception as ex:
        print(f'（名字检查出错：{ex!r}）')
    print(f'检查了 {n_ok + n_bad} 个资源包：{n_bad} 个有问题；另有 {n_skip} 个不是资源包的文件没查。'
          f'用时 {time.time() - t0:.0f} 秒', flush=True)
    # 2026-12-21 重构时加：SVWB_CHECK_DUMP=<文件> 把「要写进游戏的每个文件」的内容哈希写成清单，
    # 拆分代码前后各跑一次（固定 PYTHONHASHSEED=0）逐行比，证明输出逐字节没变
    dump = os.environ.get('SVWB_CHECK_DUMP')
    if dump:
        import hashlib
        lines = sorted(f'{op}\t{os.path.basename(path)}\t'
                       f'{hashlib.sha256(data).hexdigest() if data is not None else "-"}' for op, path, data in wrote)
        with open(dump, 'w', encoding='utf-8', newline='\n') as fp:
            fp.write('\n'.join(lines) + '\n')
        print(f'输出清单（{len(lines)} 项）写到 {dump}', flush=True)
    for k in ('write_atomic', 'copy_in', 'remove', 'makedirs'):      # 撤掉拦截（后面的增量检查换成虚拟游戏目录）
        gamefs.FS.__dict__.pop(k, None)
    return n_bad


if __name__ == '__main__':
    main()
