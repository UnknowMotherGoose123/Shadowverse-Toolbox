"""手机版：扫不到游戏目录时的补救和说明（2026-12-19 用户转来的反馈：安卓国际服用了 Shizuku 也扫描不到，手动添加也不行，
files 文件夹里只有两项）。

安装包里的 svapp.scan_game_dirs 只看 files 和 files/Persistent 里有没有 meta、dat。这里：
- 把影之诗各个包在 Android/data 下的整棵目录看一遍，meta 和 dat 放得更深也能找到；
- 还是没有，就说清楚装的是哪个服、文件夹里实际有什么、怎么判断是没下载完还是存在读不到的私有目录；
- 同样的内容写进「诊断」报告（原来没有游戏目录时只写一句「没有游戏目录」，看不出原因）。
放在 svwb_skinswap 里而不是 svapp / svdiag：更新包只带这个包，装更新包就能用上。只读，不改任何文件。
"""
import os
import posixpath
import re

PKG_RE = re.compile(r'(?i)yzs|shadowverse')       # 不用 svapp 那条带 cygames 的：赛马娘等别的 Cygames 游戏也会算进来
MAX_NAMES = 8


def _tree(root):
    """root 下所有条目 [(相对路径, 是否目录, 大小)]；目录不存在或没权限返回 None。"""
    from svmobile import GameFs
    if GameFs.list(root) is None:
        return None
    fd = GameFs.listTreeFd(root)
    if fd < 0:
        return None
    out = []
    with os.fdopen(fd, 'r', encoding='utf-8') as fp:
        for line in fp:
            p = line.rstrip('\n').split('\t', 3)
            if len(p) == 4:
                out.append((p[3], p[0] == 'd', int(p[1])))
    return out


def _users():
    from svmobile import glist
    try:
        return ['0'] + sorted({n for d, _, _, n in (glist('/storage/emulated') or []) if d and n.isdigit() and n != '0'})
    except Exception:
        return ['0']


def label(pkg):
    low = pkg.lower()
    return ('国服 B 站版' if 'yzs' in low and 'bili' in low else '国服' if 'yzs' in low
            else '国际服' if 'worldsbeyond' in low or 'shadowversewb' in low else '影之诗')


def scan():
    """→ [{'pkg', 'user', 'root', 'tree', 'dirs'}]：每个影之诗包一项；dirs = 里面同时有 meta 文件和 dat 文件夹的目录。"""
    from svmobile import glist
    out = []
    for u in _users():
        base = f'/storage/emulated/{u}/Android/data'
        for d, _, _, n in (glist(base) or []):
            if not d or not PKG_RE.search(n):
                continue
            root = f'{base}/{n}'
            tree = _tree(root)
            metas = {posixpath.dirname(r) for r, is_dir, _ in tree or [] if not is_dir and posixpath.basename(r) == 'meta'}
            dats = {posixpath.dirname(r) for r, is_dir, _ in tree or [] if is_dir and posixpath.basename(r) == 'dat'}
            # 工具自己放在游戏目录旁边的备份不算
            dirs = [posixpath.join(root, r) if r else root for r in sorted(metas & dats) if not r.startswith('svtoolbox_backup')]
            out.append({'pkg': n, 'user': u, 'root': root, 'tree': tree, 'dirs': dirs})
    return out


def usable(infos):
    return [d for i in infos for d in i['dirs']]


def _mb(n):
    return f'{n / 1073741824:.1f} GB' if n >= 1073741824 else f'{n / 1048576:.0f} MB' if n >= 1048576 else '不到 1 MB'


def _files_of(info):
    """files 文件夹第一层的名字；files 不存在返回 None。"""
    tree = info['tree'] or []
    if not any(r == 'files' and d for r, d, _ in tree):
        return None
    return [r[6:] + ('/' if d else '') for r, d, _ in tree if r.startswith('files/') and '/' not in r[6:]]


def explain(infos):
    """给界面看的说明：为什么没有可用的游戏目录，接下来怎么做。"""
    if not infos:
        return ('手机上没有找到影之诗的数据文件夹。请先打开游戏、登录并等资源下载完，再点「重新扫描」。')
    parts = []
    for i in infos:
        name = f'{label(i["pkg"])}（{i["pkg"]}）' + ('' if i['user'] == '0' else '（双开）')
        if i['tree'] is None:
            parts.append(f'找到了{name}，但它的数据文件夹打不开。请确认 Shizuku 正在运行，再点「重新扫描」。')
            continue
        names = _files_of(i)
        total = sum(s for _, d, s in i['tree'] if not d)
        what = ('没有 files 文件夹' if names is None else 'files 文件夹是空的' if not names
                else 'files 文件夹里只有：' + '、'.join(names[:MAX_NAMES]) + (f' 等 {len(names)} 项' if len(names) > MAX_NAMES else ''))
        parts.append(f'找到了{name}，但里面没有游戏资源（meta 文件和 dat 文件夹）。{what}，总共 {_mb(total)}。')
    parts.append('先进游戏把资源下载完，再点「重新扫描」。如果早就下载完了，到手机「设置 → 应用 → 影之诗 → 存储」看「数据」有多大：'
                 '有好几 GB，说明游戏把资源存进了它自己的私有目录，Shizuku 没有权限读，手机上就用不了；'
                 '只有几百 MB，说明资源还没下载完。还弄不清就点「诊断」，把报告发给作者。')
    return ''.join(parts)


def report(infos):
    """诊断报告里追加的一节：每个影之诗包的目录里实际有什么。"""
    from svmobile import GameFs, glist
    L = ['', '=' * 8 + ' 影之诗各版本的数据放在哪 ' + '=' * 8]
    try:
        who = str(GameFs.whoami())
    except Exception as ex:
        who = f'读不了（{ex}）'
    L.append(f'文件服务身份：{who}（uid=2000 读不了应用的私有目录，uid=0 可以）')
    if not infos:
        L.append('Android/data 下没有影之诗的文件夹')
    for i in infos:
        L.append(f'-- {i["root"]}（{label(i["pkg"])}）')
        if i['tree'] is None:
            L.append('   打不开')
        else:
            agg = {}
            for r, d, s in i['tree']:
                k = '/'.join(r.split('/')[:2])
                n, t, isd = agg.get(k, (0, 0, False))
                agg[k] = (n + (not d), t + (0 if d else s), isd or d or r != k)
            L.append(f'   共 {len(i["tree"])} 项，{_mb(sum(s for _, d, s in i["tree"] if not d))}；'
                     f'有 meta 和 dat 的位置：{"、".join(i["dirs"]) or "没有"}')
            for k in sorted(agg)[:60]:
                n, t, isd = agg[k]
                L.append(f'   {k}{"/" if isd else ""}  {n} 个文件  {t} 字节')
        for top in ('Android/obb', 'Android/media'):
            t = _tree(f'/storage/emulated/{i["user"]}/{top}/{i["pkg"]}')
            if t:
                L.append(f'   {top} 下另有 {len(t)} 项，{_mb(sum(s for _, d, s in t if not d))}：' + '、'.join(r for r, _, _ in t[:10]))
        priv = f'/data/user/{i["user"]}/{i["pkg"]}/files'
        try:
            names = glist(priv)
        except Exception:
            names = None
        L.append(f'   私有目录 {priv}：' + ('没有权限读' if names is None else '、'.join(n for _, _, _, n in names[:20]) or '空的'))
    return '\n'.join(L)
