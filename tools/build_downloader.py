"""把资源下载工具打包成单个 exe：在项目根目录运行
    pip install pyinstaller xxhash certifi
    python tools\\build_downloader.py
输出：dist\\影之诗资源下载工具.exe
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = '影之诗资源下载工具'
TMP = 'SVWBDownloader'


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding='utf-8', errors='replace')
    icon = os.path.join(ROOT, 'tools', 'app_icon.ico')
    dist, work = os.path.join(ROOT, 'dist'), os.path.join(ROOT, 'build', TMP)
    cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
           '--name', TMP, '--icon', icon, '--add-data', icon + os.pathsep + '.',
           '--distpath', dist, '--workpath', work, '--specpath', work,
           '--hidden-import', 'svwb_skinswap.updates', '--collect-data', 'certifi']
    for m in ('PIL', 'numpy', 'UnityPy', 'setuptools', 'pkg_resources', 'distutils', 'xmlrpc', 'unittest', 'pydoc', 'multiprocessing',
              'requests', 'urllib3'):
        cmd += ['--exclude-module', m]
    subprocess.check_call([*cmd, os.path.join(ROOT, 'run_downloader.py')], cwd=ROOT)
    src, dst = os.path.join(dist, TMP + '.exe'), os.path.join(dist, NAME + '.exe')
    tmp = tempfile.mkdtemp(prefix='svwb_dlcheck_')
    try:
        out = os.path.join(tmp, 'out.json')
        subprocess.run([src, '--selftest', out], timeout=180, check=True, env=dict(os.environ, LOCALAPPDATA=tmp))
        with open(out, encoding='utf-8') as fp:
            res = json.load(fp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('自检：', json.dumps(res, ensure_ascii=False))
    if not res.get('ok'):
        raise SystemExit('自检没通过')
    os.replace(src, dst)
    print('完成：', dst, round(os.path.getsize(dst) / 1048576, 1), 'MB')


if __name__ == '__main__':
    main()
