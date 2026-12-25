"""影之诗 Mod 包格式（Mod 制作器导出、工具箱「第三方 Mod 导入」读取），说明见 docs/Mod格式说明.md。

一个 Mod 就是一个 .zip：
    mod.json            清单（格式标记、类型、底子 ID、名字、作者、版本、名字/字幕标签……）
    labels.txt          名字/字幕（「键=文字」一行一条，可选；工具箱老版本也能读）
    preview.png         预览图（可选）
    assets/<资源名>     已经生成好的游戏资源（明文：Unity 包 UnityFS / Wwise 语音包 AKPK），
                        路径就是游戏资源索引里的资源名，如 assets/Prefabs/LeaderSkin/class_1003
资源都是「底子」（主战者皮肤 / 卡背）自己的名字，工具箱套到别的皮肤、卡背上时再改编号。
"""
import io
import json
import re
import time
import zipfile

FORMAT = 'svwb-mod'
FORMAT_VERSION = 1
MANIFEST = 'mod.json'
LABELS = 'labels.txt'
PREVIEW = 'preview.png'
ASSET_DIR = 'assets/'
KINDS = ('leader', 'sleeve')
KIND_NAMES = {'leader': '主战者', 'sleeve': '卡背'}

SLEEVE_RE = re.compile(r'^Sleeve/Materials/sleeve_(\d+)_M$')


def sleeve_id(name):
    """卡背材质包的资源名 → 卡背 ID（不是卡背资源返回 None）。"""
    m = SLEEVE_RE.match(str(name or ''))
    return m.group(1) if m else None


def is_manifest(js):
    return isinstance(js, dict) and js.get('format') == FORMAT


def norm_manifest(js):
    """读进来的 mod.json → 规范字段（缺的补默认值，类型不对的丢掉）。不是本格式返回 None。"""
    if not is_manifest(js):
        return None
    kind = js.get('kind') if js.get('kind') in KINDS else 'leader'
    try:
        fmt_ver = int(float(js.get('formatVersion') or 1))
    except (TypeError, ValueError, OverflowError):
        fmt_ver = 1
    labels = js.get('labels') if isinstance(js.get('labels'), dict) else {}
    out = {
        'format': FORMAT,
        'formatVersion': fmt_ver,
        'kind': kind,
        'name': str(js.get('name') or '')[:60],
        'author': str(js.get('author') or '')[:40],
        'version': str(js.get('version') or '')[:20],
        'description': str(js.get('description') or '')[:500],
        'baseId': str(js.get('baseId') or ''),
        'baseName': str(js.get('baseName') or '')[:60],
        'server': str(js.get('server') or ''),
        'maker': str(js.get('maker') or ''),
        'made': str(js.get('made') or ''),
        'labels': {str(k): str(v) for k, v in labels.items() if isinstance(v, (str, int, float))},
        'sleeve': js.get('sleeve') if isinstance(js.get('sleeve'), dict) else {},
        'leader': js.get('leader') if isinstance(js.get('leader'), dict) else {},
    }
    return out


def labels_text(labels):
    """{键: 文字} → labels.txt 的内容（换行写成 \\n）。"""
    return '\n'.join(f'{k}={str(v).replace(chr(13), "").replace(chr(10), chr(92) + "n")}'
                     for k, v in sorted(labels.items())) + '\n'


def write_zip(path, manifest, assets, preview_png=None, extra=None):
    """写出 Mod 包。manifest：清单 dict（format 等会补上）；assets：[(资源名, 明文字节)]；preview_png：PNG 字节。
    extra：[(包内文件名, 字节)]，附带的说明文件之类（导入时不读）。返回写进清单的完整 manifest。"""
    import hashlib
    man = dict(manifest)
    man['format'] = FORMAT
    man['formatVersion'] = FORMAT_VERSION
    man.setdefault('made', time.strftime('%Y-%m-%d %H:%M:%S'))
    man['assets'] = []
    labels = man.get('labels') or {}
    tmp = path + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, data in assets:
            arc = ASSET_DIR + name
            # Unity 包本身已压缩，再压没用，直接存
            ct = zipfile.ZIP_STORED if data[:7] == b'UnityFS' else zipfile.ZIP_DEFLATED
            zf.writestr(zipfile.ZipInfo(arc, time.localtime()[:6]), data, compress_type=ct)
            man['assets'].append({'name': name, 'file': arc, 'size': len(data), 'sha1': hashlib.sha1(data).hexdigest()})
        if preview_png:
            zf.writestr(PREVIEW, preview_png)
            man['preview'] = PREVIEW
        for arc, data in extra or ():
            zf.writestr(zipfile.ZipInfo(arc, time.localtime()[:6]), data, compress_type=zipfile.ZIP_DEFLATED)
        if labels:
            zf.writestr(LABELS, labels_text(labels).encode('utf-8'))
        zf.writestr(MANIFEST, json.dumps(man, ensure_ascii=False, indent=1).encode('utf-8'))
    import os
    os.replace(tmp, path)
    return man


def read_zip_manifest(path_or_bytes):
    """读 Mod 包里的 mod.json（规范化后），不是本格式返回 None。"""
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    try:
        with zipfile.ZipFile(src) as zf:
            return norm_manifest(json.loads(zf.read(MANIFEST).decode('utf-8-sig')))
    except Exception:
        return None
