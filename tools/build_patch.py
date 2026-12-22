"""生成热更新包（svwb_skinswap/hotpatch.py 的格式）：
    python tools/build_patch.py [输出目录，默认 dist] [--android] [--require-sign]
→ 电脑版 <输出目录>/Shadowverse-Toolbox-v<版本>-patch-r<运行环境>.zip
  手机版 <输出目录>/Shadowverse-Toolbox-v<版本>-patch-r<运行环境>-android.zip
电脑版和手机版分开出包（2026-12-09 起手机版和电脑版分开推送更新包——国际服联动风格的
数据是电脑版资源，手机上卡面消失）。patch.json 记 platform，工具只认自己平台的包（hotpatch.inspect）。
手机版的名字把 -android 放在 .zip 前面：2.4.9 及更早的工具认 -patch-r<数字>.zip 结尾的附件，这样旧电脑版不会误下手机包。

有签名私钥（tools/patch_key.py）时给 patch.json 签名；没有签名的包不能拖进工具安装。--require-sign：没有私钥就报错（发版用）。

里面是 svwb_skinswap 的全部 .py、web/、小的数据文件和原版主数据；
大的数据包和原生组件（BIG 里列的）只在 patch.json 里记 SHA-256，安装时从外壳（exe / APK）自带的那份核对后复制。
这些大文件或第三方库有变化时，要把 hotpatch.SHELL_RUNTIME 加一（旧外壳就会改走完整安装包）。
"""
import hashlib
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, 'svwb_skinswap')
BIG = ['native/xxclaw.dll', 'data/wb_fx.zip', 'data/classic_bg.zip', 'data/classic_pfx.zip', 'data/classic_frames.zip']
SKIP_DIRS = {'__pycache__'}
# 不随工具分发：赛马娘动画放在 exe 旁边；联动风格数据包（26 MB）2.5.4 起在发布页单独附一份，用户点按钮才下载（xstyle.py）
SKIP_FILES = {'data/classic_idle.zip', 'data/xstyles.zip', '_build.py'}


def build_number():
    """构建号：打包那个提交的时间（同一个提交打出来的 exe、电脑包、手机包一样）；拿不到 git 就用当前时间。
    可以用环境变量 SVWB_BUILD 指定。版本号相同时比它（hotpatch.ver_key）。"""
    import subprocess
    import time
    if os.environ.get('SVWB_BUILD', '').isdigit():
        return int(os.environ['SVWB_BUILD'])
    try:
        return int(subprocess.check_output(['git', 'log', '-1', '--format=%ct'], cwd=ROOT,
                                           stderr=subprocess.DEVNULL).decode().strip())
    except Exception:
        return int(time.time())


def sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def wanted(rel):
    """包里的这个文件（相对 svwb_skinswap 的路径，用 /）要不要放进更新包。
    .py 不管在哪一层都要（2026-12-21 拆分 classic/、hotfix/ 等子包后，原来只收顶层 .py 会漏掉子包，
    装了更新包就打不开）；另外是网页和数据；native/ 下的原生组件随外壳。"""
    f = rel.rsplit('/', 1)[-1]
    if rel in BIG or rel in SKIP_FILES or f.endswith(('.pyc', '.pyo')):
        return False
    parts = rel.split('/')
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return False
    if parts[0] == 'native':
        return False
    return rel.endswith('.py') or parts[0] in ('web', 'data')


def collect(pkg=PKG):
    """要放进更新包的文件，按路径排好：[相对路径]。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(pkg):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for f in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, f), pkg).replace(os.sep, '/')
            if wanted(rel):
                out.append(rel)
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    plat = 'android' if '--android' in sys.argv[1:] else 'windows'
    out_dir = args[0] if args else os.path.join(ROOT, 'dist')
    sys.path.insert(0, ROOT)
    from svwb_skinswap.version import VERSION
    from svwb_skinswap import patchsig
    from svwb_skinswap.hotpatch import SHELL_RUNTIME
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    import patch_key
    seed = patch_key.load()
    if seed is None and '--require-sign' in sys.argv[1:]:
        raise SystemExit('没有签名私钥，不出更新包（见 tools/patch_key.py）')
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f'Shadowverse-Toolbox-v{VERSION}-patch-r{SHELL_RUNTIME}'
                       + ('-android' if plat == 'android' else '') + '.zip')
    data = {}
    for rel in BIG:
        p = os.path.join(PKG, rel)
        if os.path.isfile(p):
            data[rel] = sha256(p)
    # 先列出要放进包的文件，把每个的 SHA-256 写进 patch.json 的 files（2026-12-08：更新包可以直接拖进工具窗口安装，
    # 本地文件没有 GitHub 给的整包 SHA-256，安装前靠这份清单逐个核对；旧外壳不认 files，会忽略）
    items = []
    for rel in collect():
        p = os.path.join(PKG, rel)
        with open(p, 'rb') as fp:               # 读一次：算哈希和写进包的是同一份内容
            items.append((zipfile.ZipInfo.from_file(p, 'svwb_skinswap/' + rel), fp.read()))
    man = {'version': VERSION, 'runtime': SHELL_RUNTIME, 'platform': plat, 'build': build_number(), 'data': data,
           'files': {zi.filename: hashlib.sha256(b).hexdigest() for zi, b in items}}
    if seed:
        patchsig.sign_manifest(man, seed)
    n = len(items)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr('patch.json', json.dumps(man, ensure_ascii=False, indent=1))
        for zi, b in items:
            z.writestr(zi, b, zipfile.ZIP_DEFLATED, 9)
    print(f'完成（{plat}）：{out}（{n} 个文件，{os.path.getsize(out) / 1048576:.1f} MB，运行环境 r{SHELL_RUNTIME}，'
          f'外壳提供 {len(data)} 个大文件，{"已签名" if seed else "没有签名：不能拖进工具安装"}）')


if __name__ == '__main__':
    main()
