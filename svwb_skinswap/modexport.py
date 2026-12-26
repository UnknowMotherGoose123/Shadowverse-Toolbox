"""把游戏里「被别的 Mod 改过」的主战者资源单独导出成 Mod 包（2026-12-13）。

用户以前用别人做的 Mod 替换过主战者，工具启动时 foreign_scan 能认出这些文件（内容和资源索引记的官方原版对不上、
工具里又没有替换记录）。这里按主战者归组，给每个文件写清楚是什么（头像 / 边框 / 语音……），
用户勾选后打成本工具的 Mod 包格式（modformat：mod.json + assets/<资源名> + labels.txt + preview.png），
另附一份「内容说明.txt」，解压就能看到这个 Mod 换了哪些东西。导出的包可以用「第三方 Mod 导入」重新读进来，
套到别的主战者上。
"""
import io
import os
import re

from . import errlog
from . import modformat
from .crypto import xor_file

# 分组：(键, 名字)，界面和说明文件都按这个顺序列
GROUPS = [
    ('model', '主战者模型'),
    ('vs', '对战立绘'),
    ('avatar', '头像'),
    ('frame', '边框'),
    ('evolve', '进化演出'),
    ('voice', '语音'),
    ('sfx', '音效'),
    ('home', '主页插画'),
    ('text', '名字/字幕'),
    ('other', '其他'),
]
GROUP_NAMES = dict(GROUPS)

LANGS = {'Japanese(JP)': '日语', 'English(US)': '英语', 'Chinese(PRC)': '中文', 'Chinese(Taiwan)': '繁体中文',
         'Korean': '韩语', 'Korean(Korea)': '韩语'}

# (正则, 分组, 说明)；按顺序匹配第一个。说明里的 {lang} 换成语音语言
_RULES = [
    (r'^Prefabs/LeaderSkin/class_\d+$', 'model', '对战中的主战者（模型/动画）'),
    (r'^Battle/Textures/LeaderSkinLow/class_', 'model', '对战中的主战者（低画质图）'),
    (r'^Prefabs/LeaderSkin/vs_', 'vs', '对战开场 VS 立绘'),
    (r'^Battle/Textures/LeaderSkinVsLow/', 'vs', '对战开场 VS 立绘（低画质）'),
    (r'^Battle/Textures/LeaderSkinVs/', 'vs', '对战开场 VS 立绘'),
    (r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_\d+_super_active', 'frame', '超进化点边框（可用时）'),
    (r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_\d+_super_(disable|enable)', 'frame', '超进化点边框（不可用时）'),
    (r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_\d+_active', 'frame', '进化点边框（可用时）'),
    (r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_\d+_(disable|enable)', 'frame', '进化点边框（不可用时）'),
    (r'^UI/LeaderSkinFrame/utx_base_btl_evo_frame_', 'frame', '进化点边框'),
    (r'^UI/LeaderSkinFrame/utx_base_btl_leader_', 'frame', '对战主战者边框'),
    (r'^UI/BattleLeaderSkinBG/', 'frame', '对战主战者边框底图'),
    (r'^Battle/Textures/LeaderSkin/Mask/', 'frame', '对战主战者区域遮罩'),
    (r'^UI/LeaderSkinThumbnail/', 'avatar', '皮肤列表缩略图'),
    (r'^UI/LeaderSkinHologram/', 'avatar', '皮肤缩略图（闪卡）'),
    (r'^UI/Shop/', 'avatar', '商店缩略图'),
    (r'^UI/ClassChar/utx_btn_class_leader_', 'avatar', '选职业按钮头像'),
    (r'^UI/ClassChar/utx_btn_leader_skin_', 'avatar', '选皮肤按钮头像'),
    (r'^UI/ClassChar/utx_pict_leader_', 'avatar', '主战者头像'),
    (r'^UI/Deck/utx_tex_deck_set_leader_\d+_char', 'avatar', '卡组封面人物'),
    (r'^UI/Deck/', 'avatar', '卡组封面'),
    (r'^Card/Header/', 'avatar', '对战记录/卡组头像'),
    (r'^UI/ArtCollection/Textures/LeaderConfront/', 'avatar', '收藏界面对决头像'),
    (r'^Battle/Timeline/', 'evolve', '进化动画（时间轴）'),
    (r'^Battle/Effect/Prefab/cmn_high_evo_', 'evolve', '进化特效'),
    (r'^Battle/Effect/Prefab/', 'evolve', '进化/激昂特效'),
    (r'^sound/[^/]+/d/([^/]+)/dx_btl_', 'voice', '对战语音（{lang}）'),
    (r'^sound/[^/]+/d/([^/]+)/dx_fesbattle_', 'voice', '活动对战语音（{lang}）'),
    (r'^sound/[^/]+/d/([^/]+)/dx_home_', 'home', '主页语音（{lang}）'),
    (r'^sound/[^/]+/d/([^/]+)/', 'voice', '语音（{lang}）'),
    (r'^sound/[^/]+/f/fx_evo_', 'sfx', '进化音效'),
    (r'^sound/[^/]+/f/bg_', 'home', '主页背景音'),
    (r'^sound/[^/]+/f/', 'sfx', '音效'),
    (r'^Prefabs/UI/HomeIllustration/', 'home', '主页插画'),
    (r'^UI/Home/', 'home', '主页插画'),
    (r'^UI/ArtCollection/Textures/BG/', 'home', '收藏界面主页插画'),
    (r'BattleDungeon', 'other', '地下城相关'),
    (r'Warchess', 'other', '战棋相关'),
    (r'^UI/BattlePass/', 'other', '通行证图'),
    (r'^movie/', 'other', '视频'),
]
_RULES = [(re.compile(p), g, d) for p, g, d in _RULES]


def describe(name):
    """资源名 → (分组键, 中文说明)。"""
    for rx, g, d in _RULES:
        m = rx.search(name)
        if m:
            if '{lang}' in d:
                lang = m.group(1) if m.groups() else ''
                d = d.format(lang=LANGS.get(lang, lang or '未知语言'))
            return g, d
    return 'other', '其他资源'


def summary(groups):
    """{分组键: 个数} → 「头像 3、边框 2、语音 1」。"""
    return '、'.join(f'{GROUP_NAMES[g]} {groups[g]}' for g, _ in GROUPS if groups.get(g))


def _game_labels(sw, rows):
    """游戏里现在那份主数据（可能被 Mod 改过）的文字标签 {键: 文字}；读不到返回 {}。"""
    from . import gamefs
    from .thirdmod import _labels_from_master
    mrow = rows.get(modformat_master())
    if not mrow:
        return {}
    try:
        raw = gamefs.FS.read(sw._path(mrow['h']))
    except OSError:
        return {}
    for buf in ([xor_file(raw, mrow['e'])] if mrow.get('e') else []) + [raw]:
        got = _labels_from_master(buf)
        if got is not None:
            return got
    return {}


def modformat_master():
    """主数据的资源名（core 引用 modexport 前就已载入，这里延迟导入免得循环引用）。"""
    from .core import MASTER_NAME
    return MASTER_NAME


def changed_labels(sw, rows=None):
    """被 Mod 改过的文字标签，按皮肤 ID 归组：{皮肤 ID: {键: 文字}}（和官方原版主数据逐条比）。"""
    from .thirdmod import label_sid
    rows = rows or sw._rows()
    now = _game_labels(sw, rows)
    if not now:
        return {}
    orig = {}
    try:
        mm = sw._master(rows)
        if mm is not None:
            orig = {str(r[0]): str(r[1]) for r in mm.table('MasterTextLabel') if len(r) > 1 and isinstance(r[1], str)}
    except Exception:
        orig = {}
    if not orig:
        return {}                       # 没有原版可比：分不出哪些是 Mod 改的，不导
    out = {}
    for k, v in now.items():
        if orig.get(k) != v:
            sid = label_sid(k)
            if sid:
                out.setdefault(sid, {})[k] = v
    return out


def list_foreign(sw, found, names=None, rows=None):
    """foreign_scan 的结果（只传不是本工具替换的那部分）→ 按主战者归组的列表，给界面显示：
    [{'sid','name','files':[{'name','group','groupName','detail','size'}],'groups':{键:个数},'summary','labels'}]。"""
    rows = rows or sw._rows()
    names = names or {}
    master_touched = any(n == modformat_master() for _h, n, _s in found)
    labels = changed_labels(sw, rows) if master_touched else {}
    by = {}
    for _h, n, sid in found:
        if not sid or n not in rows:
            continue
        g, d = describe(n)
        by.setdefault(sid, []).append({'name': n, 'group': g, 'groupName': GROUP_NAMES[g], 'detail': d,
                                       'size': _file_size(sw, rows[n])})
    out = []
    for sid in sorted(set(by) | set(labels), key=lambda s: (len(s), s)):
        files = sorted(by.get(sid, []), key=lambda f: ([k for k, _ in GROUPS].index(f['group']), f['detail'], f['name']))
        groups = {}
        for f in files:
            groups[f['group']] = groups.get(f['group'], 0) + 1
        lb = labels.get(sid) or {}
        if lb:
            groups['text'] = len(lb)
        out.append({'sid': sid, 'name': names.get(sid, sid), 'files': files, 'groups': groups,
                    'summary': summary(groups), 'labels': [{'key': k, 'text': v} for k, v in sorted(lb.items())]})
    return out


def _file_size(sw, row):
    try:
        return os.path.getsize(sw._path(row['h']))
    except OSError:
        return 0


def _plain(raw, row):
    """游戏里那份加密文件 → 明文（Unity 包 / 语音包）。"""
    if row.get('e'):
        data = xor_file(raw, row['e'])
        if data[:7] == b'UnityFS' or data[:4] == b'AKPK' or raw[:7] != b'UnityFS':
            return data
    return raw


def _preview(assets):
    """从导出的资源里挑一张图做预览（缩略图 > 头像 > 对战立绘 > 模型）。返回 PNG 字节或 None。"""
    try:
        from .unitypy import UnityPy
        from PIL import Image
    except Exception:
        return None
    order = ('UI/LeaderSkinThumbnail/', 'UI/ClassChar/', 'Battle/Textures/LeaderSkinVs/', 'Prefabs/LeaderSkin/vs_',
             'UI/Deck/', 'Prefabs/LeaderSkin/class_')

    def rank(a):
        for i, p in enumerate(order):
            if a[0].startswith(p):
                return i
        return len(order)
    for name, data in sorted(assets, key=rank):
        if rank((name,)) >= len(order) or data[:7] != b'UnityFS':
            continue
        try:
            env = UnityPy.load(data)
            texs = [o.read() for o in env.objects if o.type.name == 'Texture2D']
            if not texs:
                continue
            im = max(texs, key=lambda t: t.m_Width * t.m_Height).image.convert('RGBA')
            im.thumbnail((360, 360), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, 'PNG', compress_level=6)
            return buf.getvalue()
        except Exception:
            errlog.note()
            continue
    return None


def safe_filename(s):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', ' ', str(s)).strip().strip('.')
    return s[:80] or 'Mod'


def export(sw, item, out_dir, picked=None, with_labels=True, mod_name='', author='', base_name=''):
    """把 list_foreign 里的一项导出成 Mod 包。picked：要导出的资源名（None = 全部）。返回 (zip 路径, 说明文字)。"""
    from . import gamefs
    rows = sw._rows()
    sid = item['sid']
    files = [f for f in item['files'] if picked is None or f['name'] in picked]
    labels = {x['key']: x['text'] for x in item.get('labels') or []} if with_labels else {}
    if not files and not labels:
        raise ValueError('没有选要导出的内容')
    assets, contents, groups, skipped = [], [], {}, []
    for f in files:
        row = rows.get(f['name'])
        try:
            raw = gamefs.FS.read(sw._path(row['h'])) if row else None
        except OSError:
            raw = None
        if not raw:
            skipped.append(f['name'])
            continue
        data = _plain(raw, row)
        assets.append((f['name'], data))
        contents.append({'name': f['name'], 'group': f['group'], 'groupName': f['groupName'], 'detail': f['detail']})
        groups[f['group']] = groups.get(f['group'], 0) + 1
    if labels:
        groups['text'] = len(labels)
    if not assets and not labels:
        raise ValueError('选中的文件都读不到（游戏文件可能被删了或正被占用）')
    base_name = base_name or item.get('name') or sid
    summ = summary(groups)
    title = mod_name.strip() if mod_name and mod_name.strip() else f'{base_name} Mod'
    lines = [f'这个 Mod 替换的是：{base_name}（皮肤 ID {sid}）', f'内容：{summ}', '']
    for g, gname in GROUPS:
        sub = [c for c in contents if c['group'] == g]
        if g == 'text' and labels:
            lines.append(f'【{gname}】{len(labels)} 条')
            lines += [f'  {k} = {v.replace(chr(10), " / ")}' for k, v in sorted(labels.items())]
            lines.append('')
        elif sub:
            lines.append(f'【{gname}】{len(sub)} 个')
            lines += [f'  {c["detail"]}    {c["name"]}' for c in sub]
            lines.append('')
    if skipped:
        lines.append('读不到、没有导出的文件：' + '、'.join(skipped))
    lines.append('由 Shadowverse-Toolbox 从游戏里被改过的文件导出；用工具的「第三方 Mod 导入」可以重新导入、套到别的主战者上。')
    readme = '\r\n'.join(lines) + '\r\n'
    man = {
        'kind': 'leader', 'name': title[:60], 'author': (author or '')[:40], 'baseId': sid, 'baseName': base_name,
        'description': f'从游戏里导出的 Mod：{summ}'[:500], 'maker': 'Shadowverse-Toolbox 导出', 'labels': labels,
        'contents': contents, 'groups': {GROUP_NAMES[g]: n for g, n in groups.items()},
    }
    os.makedirs(out_dir, exist_ok=True)
    stem = safe_filename(f'{title}（{"+".join(GROUP_NAMES[g].replace("/", "") for g, _ in GROUPS if groups.get(g))}）')
    path = os.path.join(out_dir, stem + '.zip')
    k = 2
    while os.path.exists(path):
        path = os.path.join(out_dir, f'{stem} ({k}).zip')
        k += 1
    modformat.write_zip(path, man, assets, _preview(assets), extra=[('内容说明.txt', readme.encode('utf-8-sig'))])
    return path, summ, skipped
