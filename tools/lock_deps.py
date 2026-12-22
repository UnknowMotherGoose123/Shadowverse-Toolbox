#!/usr/bin/env python3
"""生成 requirements-lock.txt：打包和自动检查用的依赖，每个都写死版本和文件校验值。

requirements.txt 只写「至少要哪个版本」，照它装，今天和下个月装到的可能不一样：同一份代码打出来的 exe 会不同，
依赖出了坏版本也会直接进发布版。锁定后装到的永远是同一批文件，想升级时重新运行这个脚本，跑过测试再提交。

    python tools/lock_deps.py          要用 64 位 Windows 的 Python 3.13（和 .github/workflows/build.yml 一致）

不会装到这台电脑上，只向 PyPI 查询和下载包信息。写完会列出和上次相比的变化：看到版本变低了要先查原因。
不要给 pip 加 --only-binary=:all:：UnityPy 1.25.3 起依赖的 tpk_ar 只有源码包，加了以后 pip 不报错，
而是悄悄退回不需要它的 UnityPy 1.25.2（2026-12-21）。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'requirements-lock.txt')
PYTHON = (3, 13)
EXTRA = ['pyinstaller']             # 只有打包用得到的，不写在 requirements.txt 里
HEAD = '''\
# 由 tools/lock_deps.py 生成，不要手改。只适用于 64 位 Windows + Python 3.13（打包和自动检查的环境）；
# 其它环境从源码运行请用 requirements.txt。
# 标了「源码包」的没有现成安装包，安装时现场构建；构建用的工具由 pip 临时下载，不在这份清单里。
'''


def resolve():
    """照 requirements.txt 解析出来的全部包：[(名字, 版本, 校验值, 是不是源码包)]"""
    tmp = tempfile.mkdtemp(prefix='svwb_lock_')
    try:
        report = os.path.join(tmp, 'report.json')       # 不走管道：pip 按系统编码（GBK）输出，遇到外文作者名会出错
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--dry-run', '--ignore-installed', '--quiet',
                        '--disable-pip-version-check', '--report', report,
                        '-r', os.path.join(ROOT, 'requirements.txt'), *EXTRA], check=True)
        with open(report, encoding='utf-8') as fp:
            found = json.load(fp)['install']
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return sorted((x['metadata']['name'].lower(), x['metadata']['version'],
                   x['download_info']['archive_info']['hashes']['sha256'],
                   not x['download_info']['url'].endswith('.whl')) for x in found)


def main():
    if sys.version_info[:2] != PYTHON or sys.platform != 'win32' or sys.maxsize < 2 ** 32:
        print(f'要用 64 位 Windows 的 Python {PYTHON[0]}.{PYTHON[1]} 运行（打包用的就是它），现在是 {sys.version.split()[0]}')
        return 1
    old = {}
    if os.path.isfile(OUT):
        with open(OUT, encoding='utf-8') as fp:
            old = dict(re.findall(r'^([\w.-]+)==(\S+)', fp.read(), re.M))
    rows = resolve()
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fp:
        fp.write(HEAD)
        for name, ver, sha, source in rows:
            fp.write(f'{name}=={ver} --hash=sha256:{sha}{"  # 源码包" if source else ""}\n')
    new = {name: ver for name, ver, *_ in rows}
    print(f'写好 {os.path.basename(OUT)}：{len(rows)} 个包，其中源码包：'
          + ('、'.join(name for name, _, _, source in rows if source) or '没有'))
    changed = [k for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)]
    print('和上次相比：' + ('没有变化' if not changed else ''))
    for k in changed:
        print(f'  {k}：{old.get(k, "没有")} → {new.get(k, "去掉了")}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
