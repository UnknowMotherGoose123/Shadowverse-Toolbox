"""生成热更新包（svwb_skinswap/hotpatch.py 的格式）：
    python tools/build_patch.py [输出目录，默认 dist]
→ <输出目录>/Shadowverse-Toolbox-v<版本>-patch-r<运行环境>.zip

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
SKIP_FILES = {'data/classic_idle.zip'}         # 不随工具分发（放在 exe 旁边）


def sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'dist')
    sys.path.insert(0, ROOT)
    from svwb_skinswap.version import VERSION
    from svwb_skinswap.hotpatch import SHELL_RUNTIME
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f'Shadowverse-Toolbox-v{VERSION}-patch-r{SHELL_RUNTIME}.zip')
    data = {}
    for rel in BIG:
        p = os.path.join(PKG, rel)
        if os.path.isfile(p):
            data[rel] = sha256(p)
    man = {'version': VERSION, 'runtime': SHELL_RUNTIME, 'data': data}
    n = 0
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr('patch.json', json.dumps(man, ensure_ascii=False, indent=1))
        for dirpath, dirnames, filenames in os.walk(PKG):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for f in sorted(filenames):
                p = os.path.join(dirpath, f)
                rel = os.path.relpath(p, PKG).replace(os.sep, '/')
                if rel in BIG or rel in SKIP_FILES or f.endswith(('.pyc', '.pyo')):
                    continue
                top = rel.split('/')[0]
                if not (rel.endswith('.py') and '/' not in rel) and top not in ('web', 'data'):
                    continue                    # 只要包里的 .py、网页和数据（native/ 下的原生组件随外壳）
                z.write(p, 'svwb_skinswap/' + rel)
                n += 1
    print(f'完成：{out}（{n} 个文件，{os.path.getsize(out) / 1048576:.1f} MB，运行环境 r{SHELL_RUNTIME}，'
          f'外壳提供 {len(data)} 个大文件）')


if __name__ == '__main__':
    main()
