"""替换结果检查（沙箱回放）：按工具当前的配置跑一遍真实的替换流程，写游戏目录的操作全部拦下不写，
再逐个检查「本来要写进游戏」的文件。检查项都来自真实出过的问题：

  1. 资源包读不出来            —— 2026-12-09 联动数据包按 lz4 保存、补零后读不出
  2. 平台标记和游戏原包不一样  —— 2026-12-09 手机加载电脑平台的包，卡面消失
  3. 引用了游戏不会加载的包    —— 2026-12-09 闪卡材质引用的闪卡图层贴图没加载，卡面一片白/一片黑
  4. Spine 骨骼引用了图集里没有的区域 —— 2026-12-08 洛拉米亚、44 位一代表情脸，开局弹「未能正常跳转」
  5. Spine 资源链：图集页要有材质贴图、骨骼资源指向包里的文本和图集、JSON 版本 4.2
  6. 材质引用的对象在被引用的包里不存在 —— 2026-12-09 联动闪卡材质的卡面主图还是国际服的对象编号，卡面纯白
  7. 换皮后的主战者名字不是来源皮肤的原版名字 —— 2026-12-10 来源皮肤自己也被换过时（互换、A←B 且 B←C）拿到改过的名字

不改游戏目录，也不动工具的数据目录（状态、备份放在临时目录；配置只读）。

用法：
    python tools/check_apply.py <游戏目录> [工具数据目录]
工具数据目录默认 %LOCALAPPDATA%\\SVWBSkinSwap（读里面的 config.json）。有问题时退出码为 1。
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
from svwb_skinswap import gamefs, classic  # noqa: E402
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
    sk = _sp.Skel(data)
    strs = sk.strings
    out = set()
    for s in sk.skins:
        for _slot, atts in s['slots'].items():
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
    return out


# 所有包都会用到、游戏启动就加载的共享着色器包（两个平台同名）
ALWAYS_LOADED = ('cab-71818e85',)


def sandbox(game):
    """拦下 gamefs 里写游戏目录的操作，返回记录列表 [(操作, 路径, 数据或 None)]。"""
    wrote = []
    F = gamefs.FS
    real = {k: getattr(F, k) for k in ('write_atomic', 'copy_in', 'remove', 'makedirs')}
    root = os.path.abspath(game).lower()

    def guard(name):
        def f(p, *a, **k):
            target = a[0] if name == 'copy_in' and a else p
            if os.path.abspath(str(target)).lower().startswith(root):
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
    b.demo = False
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


def main():
    sweep_stale_temp()
    tmp = tempfile.mkdtemp(prefix='svwb_check_')
    try:
        _run(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run(tmp):
    game = sys.argv[1]
    data_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'SVWBSkinSwap')
    t0 = time.time()
    wrote = sandbox(game)
    logs = []
    sw = SkinSwapper(game, tmp, log=lambda m, level='info': logs.append((level, m)))
    # 整体替换会跳过内容没变的文件（2026-12-11 提速）；检查要看到所有输出，这里当作上次写的都不在了，全部重写
    sw._settle_files = lambda: set()
    # 沙箱的状态是空的，替换时读「原版」会读到游戏里已经被工具改过的文件（来源皮肤、主数据都是改过的）：
    # 工具备份里有的文件一律用备份里的原版（只读，备份目录不写）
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
          f'用时 {time.time() - t0:.0f} 秒')
    sys.exit(1 if n_bad else 0)


if __name__ == '__main__':
    main()
