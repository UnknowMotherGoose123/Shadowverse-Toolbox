"""手机版：扫不到游戏目录时的补救和说明（2026-12-19：安卓国际服用了 Shizuku 也扫描不到，手动添加也不行，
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


def _resource_dirs(root, tree):
    metas, dats = set(), set()
    for path, is_dir, _ in tree or []:
        parent, name = posixpath.split(path)
        if name == ('dat' if is_dir else 'meta') and 'svtoolbox_backup' not in parent.split('/'):
            (dats if is_dir else metas).add(parent)
    return [posixpath.join(root, r) if r else root for r in sorted(metas & dats)]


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
            dirs = _resource_dirs(root, tree)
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


def _identity():
    try:
        from svmobile import GameFs
        return str(GameFs.whoami())
    except Exception:
        return '未知'


def _permission_hint(who):
    if re.search(r'\buid=0\b', who):
        return '文件服务已使用 Root。工具箱目前只支持在共享存储中替换，未验证私有目录的文件归属和游戏读取权限。'
    if re.search(r'\buid=2000\b', who):
        return '当前为调试权限，无法读写游戏私有目录。'
    return '无法确认文件服务权限，请检查 Shizuku 服务和授权。'


def compatibility(dirs):
    """仅报告可观察到的状态。找到资源不代表有写入权限，首页检测不试写游戏。"""
    who = _identity()
    mode = ('root' if re.search(r'\buid=0\b', who) else
            'shell' if re.search(r'\buid=2000\b', who) else 'unknown')
    found = sum(bool(d.get('persist')) for d in dirs)
    if mode == 'unknown':
        hint = '无法确认文件服务权限。打开 Shizuku 检查服务是否运行、工具箱是否获授权，再返回点「重新扫描」。'
    elif not found:
        hint = '先登录游戏并下载资源，退出后重新扫描。仍未找到请点「诊断」。' + _permission_hint(who)
    elif found > 1:
        hint = '发现多个资源目录，请按区服和实际使用的账号空间选择。退出游戏后再替换。'
    else:
        hint = '已找到资源，请确认区服并退出游戏后再替换。'
    return {'mode': mode, 'found': found, 'hint': hint}


def explain(infos):
    """给界面看的说明：为什么没有可用的游戏目录，接下来怎么做。"""
    if not infos:
        return '共享存储中没有找到影之诗的数据文件夹。请先登录游戏并下载资源，再点「重新扫描」。' + _permission_hint(_identity())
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
        parts.append(f'找到了{name}，但可见目录里未找到配套的 meta 文件和 dat 文件夹。{what}，可见文件共 {_mb(total)}。')
    parts.append('游戏资源下载完成后点「重新扫描」。若已下载完，请点「诊断」查看其他存储位置。'
                 '仅凭应用占用空间无法确定资源位置。' + _permission_hint(_identity()))
    return ''.join(parts)


def _extra_locations(infos):
    """仅作诊断。外置卷可能只留有旧副本，不能自动选为写入目标。"""
    from svmobile import glist
    volumes = [(f'/storage/emulated/{u}', ('obb', 'media')) for u in _users()]
    try:
        storage = glist('/storage')
        if storage is None:
            yield '无法列举外置存储'
        for d, _, _, n in storage or []:
            if d and re.fullmatch(r'(?i)[0-9a-f]{4}-[0-9a-f]{4}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', n):
                volumes.append((f'/storage/{n}', ('data', 'obb', 'media')))
    except Exception:
        yield '无法列举外置存储'
    for volume, folders in volumes:
        for folder in folders:
            base = f'{volume}/Android/{folder}'
            try:
                entries = glist(base)
                if entries is None:
                    yield f'{base} 不存在或不可读'
                packages = {pkg for d, _, _, pkg in entries or [] if d and PKG_RE.search(pkg)}
                if entries is None:
                    packages.update(i['pkg'] for i in infos)
                for pkg in sorted(packages):
                    root = f'{base}/{pkg}'
                    tree = _tree(root)
                    if tree is None:
                        yield f'{root} 不存在或不可读'
                        continue
                    size = _mb(sum(s for _, is_dir, s in tree if not is_dir))
                    dirs = '、'.join(_resource_dirs(root, tree)) or '没有'
                    yield f'{root} 共 {len(tree)} 项，{size}，有 meta 和 dat 的位置：{dirs}'
            except Exception:
                yield f'{base} 扫描未完成'


def report(infos):
    """诊断报告里追加的一节：每个影之诗包的目录里实际有什么。"""
    from svmobile import glist
    L = ['', '=' * 8 + ' 影之诗各版本的数据放在哪 ' + '=' * 8]
    who = _identity()
    L.append(f'文件服务身份：{who}。' + _permission_hint(who))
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
        priv = f'/data/user/{i["user"]}/{i["pkg"]}/files'
        try:
            names = glist(priv)
        except Exception:
            names = None
        L.append(f'   私有目录 {priv}：' + ('不存在或没有权限读' if names is None else '可列目录，未测试写入和游戏加载'))
    L.append('其他存储位置（仅供排查，不能确定游戏正在使用这些文件）')
    L.extend(_extra_locations(infos))
    return '\n'.join(L)
