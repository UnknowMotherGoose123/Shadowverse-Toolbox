"""打包成单个 exe：在项目根目录运行
    pip install -r requirements.txt pyinstaller
    python tools\\build_exe.py
输出：dist\\Shadowverse-Toolbox.exe
"""
import os
import shutil
import subprocess
import sys
import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


AV_PACK = 'av.tar.xz'            # 和 tools/rth_av.py 里的名字一致


def is_av(name):
    return name.replace('\\', '/').split('/')[0] in ('av', 'av.libs')


def pack_av(a, build_dir):
    """PyAV（自带整套 FFmpeg，70 MB）从 exe 的文件清单里拿出来，压成一个 av.tar.xz 再放回去。由 spec 文件调用（见 write_spec）。
    单文件 exe 每次启动都要把所有文件解压到临时目录，而视频组件只有换视频、解码语音时才用：
    平时不解压，第一次 import av 时由 tools/rth_av.py 解开。xz 也比 exe 自己的压缩小 9 MB 左右。"""
    import lzma
    move = {n: src for n, src, _ in a.binaries + a.datas if is_av(n)}
    if not any(n.startswith('av.libs') for n in move):
        raise SystemExit('没找到 av.libs，视频组件没法单独打包')
    out = os.path.join(build_dir, AV_PACK)
    # 先放 av.libs：同类文件挨着，压得更小
    names = sorted(move, key=lambda n: (not n.startswith('av.libs'), os.path.splitext(n)[1], n))
    filters = [{'id': lzma.FILTER_X86}, {'id': lzma.FILTER_LZMA2, 'preset': 9}]
    with lzma.open(out, 'wb', filters=filters) as fp, tarfile.open(fileobj=fp, mode='w') as tar:
        for n in names:
            tar.add(move[n], n.replace('\\', '/'), recursive=False)
    # 解码一代主战者大图用的 libwebp 另放一份在外面：不到 1 MB，不用为它解开整套视频组件（svwb_skinswap/webpdec.py）
    webp = [(os.path.join('webp', os.path.basename(n)), src, 'BINARY') for n, src in move.items()
            if os.path.basename(n).startswith(('libwebp-', 'libsharpyuv-'))]
    if len(webp) != 2:
        raise SystemExit(f'av.libs 里的 libwebp 和以前不一样：{webp}')
    a.binaries = [x for x in a.binaries if not is_av(x[0])] + webp
    a.datas = [x for x in a.datas if not is_av(x[0])] + [(AV_PACK, out, 'DATA')]
    print(f'视频组件：{len(names)} 个文件，{sum(os.path.getsize(p) for p in move.values()) / 1048576:.1f} MB '
          f'→ {os.path.getsize(out) / 1048576:.1f} MB')


def write_spec(build_dir, args):
    """用 pyi-makespec 生成 spec 文件，在收集完文件之后插一句 pack_av。返回 spec 的路径。"""
    from PyInstaller.utils.cliutils import makespec
    old, sys.argv = sys.argv, ['pyi-makespec', '--specpath', build_dir] + args
    try:
        makespec.run()
    finally:
        sys.argv = old
    path = os.path.join(build_dir, args[args.index('--name') + 1] + '.spec')
    with open(path, encoding='utf-8') as fp:
        text = fp.read()
    if text.count('\npyz = PYZ(') != 1:
        raise SystemExit('认不出 PyInstaller 生成的 spec 文件，视频组件没法单独打包')
    text = text.replace('\npyz = PYZ(', f'\nimport sys\nsys.path.insert(0, {os.path.dirname(os.path.abspath(__file__))!r})\n'
                        f'import build_exe\nbuild_exe.pack_av(a, {build_dir!r})\npyz = PYZ(')
    with open(path, 'w', encoding='utf-8') as fp:
        fp.write(text)
    return path


def check_no_fmod(exe):
    """exe 里不能有 FMOD：不能有名字带 fmod 的文件，Python 模块只允许 tools/stubs 里的空壳 fmod_toolkit。"""
    from PyInstaller.archive.readers import CArchiveReader
    arc = CArchiveReader(exe)
    names = list(arc.toc)
    if AV_PACK in arc.toc:
        import io
        with tarfile.open(fileobj=io.BytesIO(arc.extract(AV_PACK)), mode='r:xz') as tar:
            names += tar.getnames()
    bad = [n for n in names if 'fmod' in n.lower()]
    mods = [m for n, e in arc.toc.items() if e[4] == 'z' for m in arc.open_embedded_archive(n).toc if 'fmod' in m.lower()]
    if os.path.basename(exe) == 'ShadowverseToolbox.exe':
        modules = {m for n, e in arc.toc.items() if e[4] == 'z' for m in arc.open_embedded_archive(n).toc}
        missing = {'svwb_dl.gui', 'svwb_dl.locate', 'svwb_dl.engine', 'svwb_dl.manifest', 'tkinter', 'ssl'} - modules
        if missing:
            raise SystemExit(f'内置资源下载器缺少模块：{sorted(missing)}')
    if bad or mods not in ([], ['fmod_toolkit']):
        raise SystemExit(f'exe 里的 FMOD 没去干净，不能发布：文件 {bad[:10]}，模块 {mods[:10]}')


def build(name, tmp_name, script, extra):
    icon = os.path.join(ROOT, 'tools', 'app_icon.ico')
    if not os.path.exists(icon):
        subprocess.check_call([sys.executable, os.path.join(ROOT, 'tools', 'make_icon.py'), icon])
    dist = os.path.join(ROOT, 'dist')
    build_dir = os.path.join(ROOT, 'build', tmp_name)
    os.makedirs(build_dir, exist_ok=True)
    spec = write_spec(build_dir, ['--onefile', '--windowed', '--name', tmp_name, '--icon', icon] + extra + [os.path.join(ROOT, script)])
    subprocess.check_call([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
                           '--distpath', dist, '--workpath', build_dir, spec], cwd=ROOT)
    src = os.path.join(dist, tmp_name + '.exe')
    check_no_fmod(src)
    dst = os.path.join(dist, name + '.exe')
    if os.path.exists(dst):
        os.remove(dst)
    shutil.move(src, dst)
    print('完成：', dst, round(os.path.getsize(dst) / 1048576, 1), 'MB')


def src_files():
    """算源码指纹要看的文件（相对 svwb_skinswap，用 /）：全部 .py 和打进 exe 的数据。"""
    pkg = os.path.join(ROOT, 'svwb_skinswap')
    # .py 递归（2026-12-21：拆出 classic/、hotfix/ 等子包后，只看顶层会漏掉子包里的改动）
    names = []
    for root, dirs, files in os.walk(pkg):
        dirs[:] = sorted(d for d in dirs if d not in ('__pycache__', 'data', 'native'))
        for f in sorted(files):
            rel = os.path.relpath(os.path.join(root, f), pkg).replace(os.sep, '/')
            if f.endswith('.py') and rel != '_build.py':
                names.append(rel)
    names.sort()
    # data/ 递归（native_master、avatar_thumbs 等子目录也打进 exe）；native/ 下的 dll（语音校验值伪造用）也算进去。
    # xstyles.zip 不打进 exe（2.5.4 起下载到数据目录），跳过免得白读（复核修正）
    for sub in ('data', 'native'):
        base = os.path.join(pkg, sub)
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d != '__pycache__')
            for f in sorted(files):
                if sub == 'native' and not f.lower().endswith('.dll'):
                    continue
                if f == 'xstyles.zip':
                    continue
                names.append(os.path.relpath(os.path.join(root, f), pkg).replace(os.sep, '/'))
    return names


def src_hash():
    """svwb_skinswap 下的 .py 和 data/ 里的文件（打进 exe 的）的内容哈希。"""
    import hashlib
    pkg = os.path.join(ROOT, 'svwb_skinswap')
    h = hashlib.sha1()
    for rel in src_files():
        p = os.path.join(pkg, rel)
        if not os.path.isfile(p):
            continue
        h.update(rel.encode('utf-8') + b'\0')
        with open(p, 'rb') as fp:
            for chunk in iter(lambda: fp.read(1 << 20), b''):
                h.update(chunk)
    return h.hexdigest()


def main():
    # GitHub Actions 的 Windows 机器上输出被重定向时默认是 cp1252，打印中文会直接报错退出
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    # 构建号写进 svwb_skinswap/_build.py（不进仓库）：和同一个提交打出来的更新包一样，同版本号时靠它比新旧
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    from build_patch import build_number
    with open(os.path.join(ROOT, 'svwb_skinswap', '_build.py'), 'w', encoding='utf-8') as fp:
        fp.write(f'BUILD = {build_number()}\n')
        # 源码和数据包的内容哈希（2026-12-14）：增量替换按它判断工具代码变没变（core._code_fp）。
        # 同一个提交带着没提交的改动打出来的 exe 构建号一样，靠它区分
        fp.write(f'SRC_HASH = {src_hash()!r}\n')
    extra = []
    # 语音包校验值搜索（长度除以 32 余数不到 8 的语音包，native/xxclaw.c 编译）、二代进化特效烘焙数据（一代主战者用）
    for rel, dst in ((r'svwb_skinswap\native\xxclaw.dll', 'svwb_skinswap/native'),
                     (r'svwb_skinswap\data\wb_fx.zip', 'svwb_skinswap/data'),
                     # 一代豪华皮肤的背景骨骼（3304 万花凤凰的神殿等 6 位，tools/build_classic_bg.py）
                     (r'svwb_skinswap\data\classic_bg.zip', 'svwb_skinswap/data'),
                     # 一代豪华皮肤的专属进化粒子特效（烘焙好的逐帧数据，tools/build_classic_pfx.py）
                     (r'svwb_skinswap\data\classic_pfx.zip', 'svwb_skinswap/data'),
                     # 一代主战者重绘边框 & 进化/超进化点边框（tools/build_classic_frames.py）
                     (r'svwb_skinswap\data\classic_frames.zip', 'svwb_skinswap/data'),
                     (r'svwb_skinswap\data\classic_frames_add.zip', 'svwb_skinswap/data'),   # 附加一代边框（路西法 1530，2026-12-13）
                     # 双形态语音的进化形态（3917 圣辉女剑士 10 句，tools/build_classic_pack.py --evo-voice，2026-12-08）
                     (r'svwb_skinswap\data\classic_evo_voice.zip', 'svwb_skinswap/data'),
                     # 国际服联动风格（xstyles.zip，26 MB）2.5.4 起不打进 exe：发布页单独附一份，卡牌风格页点按钮下载（xstyle.py）
                     # 赛马娘的 3D 渲染帧太大，不打进 exe：影之诗赛马娘动画数据.zip 放在 exe 旁边（classic._classic_idle_zip）
                     # Wwise Vorbis 解码用的 aoTuV 打包码本（来自 ww2ogg），普通换皮语音放不下时重编要用
                     (r'svwb_skinswap\data\packed_codebooks_aoTuV_603.bin', 'svwb_skinswap/data')):
        if os.path.exists(os.path.join(ROOT, rel)):
            extra += ['--add-data', os.path.join(ROOT, rel) + os.pathsep + dst]
    build('Shadowverse-Toolbox', 'ShadowverseToolbox', 'run_skinswap.py', extra + [
        '--add-data', os.path.join(ROOT, 'svwb_skinswap', 'data', 'avatar_thumbs') + os.pathsep + 'svwb_skinswap/data/avatar_thumbs',
        '--add-data', os.path.join(ROOT, 'svwb_skinswap', 'web') + os.pathsep + 'svwb_skinswap/web',
        # 各服原版主数据（游戏里那份被别的 Mod 改过时用，core.NATIVE_MASTER_DIR）
        '--add-data', os.path.join(ROOT, 'svwb_skinswap', 'data', 'native_master') + os.pathsep + 'svwb_skinswap/data/native_master',
        '--collect-all', 'UnityPy',
        '--collect-all', 'texture2ddecoder',
        # etcpak / astc_encoder 只要模块本身；collect-all 会把 .iobj/.ipdb 调试文件（约 11MB）也打进去
        '--collect-submodules', 'etcpak',
        '--collect-submodules', 'astc_encoder',
        # FMOD 是专有软件，不能和 GPL 的 x264、x265（PyAV 自带）放进同一个 exe：UnityPy.export 导入时要的
        # fmod_toolkit 换成 tools/stubs 里的空壳，打包后由 check_no_fmod 核对
        '--paths', os.path.join(ROOT, 'tools', 'stubs'), '--exclude-module', 'pyfmodex',
        '--collect-all', 'archspec',          # etcpak、astc_encoder 用它判断 CPU 指令集（需要其 json 数据）
        '--collect-all', 'av',                # 视频放不进原文件时重新编码成 VP9（含 FFmpeg/libvpx），打包时单独压成一份（pack_av）
        '--runtime-hook', os.path.join(ROOT, 'tools', 'rth_scan.py'),
        '--runtime-hook', os.path.join(ROOT, 'tools', 'rth_av.py'),
        '--collect-submodules', 'PIL',
        '--collect-submodules', 'svwb_skinswap',
        # numpy 不再排除：一代主战者语音（HCA 解码）要用，hca.py 直接导入，PyInstaller 自带钩子会收集
        # 资源下载器与主程序共用 exe，下载器窗口和 HTTPS 需要 Tk、ssl 和证书。
        '--add-data', os.path.join(ROOT, 'tools', 'app_icon.ico') + os.pathsep + '.',
        '--collect-data', 'certifi', '--exclude-module', 'PIL.ImageTk',
        '--exclude-module', 'cv2',             # 战场背景投影有纯 numpy 的插值，不带 OpenCV（约 50MB）
        '--exclude-module', 'requests', '--exclude-module', 'urllib3',
        '--exclude-module', 'chardet', '--exclude-module', 'charset_normalizer', '--exclude-module', 'idna',
        '--exclude-module', 'cryptography', '--exclude-module', 'Crypto', '--exclude-module', 'OpenSSL',
        '--exclude-module', 'PIL.AvifImagePlugin', '--exclude-module', 'PIL._avif',
        '--exclude-module', '_hashlib',           # 哈希用 Python 内置实现，不带 OpenSSL（libcrypto 5.7MB）
        '--exclude-module', 'PIL.ImageCms', '--exclude-module', 'PIL._imagingcms',
        '--exclude-module', 'PIL.ImageQt', '--exclude-module', 'PIL.ImageShow',
        '--exclude-module', 'setuptools', '--exclude-module', 'pkg_resources', '--exclude-module', 'distutils',
        '--exclude-module', 'xmlrpc',
        '--exclude-module', 'fsspec.implementations.http', '--exclude-module', 'fsspec.implementations.http_sync',
        '--exclude-module', 'aiohttp',
    ])


if __name__ == '__main__':
    main()
