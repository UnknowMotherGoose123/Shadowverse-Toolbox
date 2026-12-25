#!/usr/bin/env python3
"""发布前真的启动一次打好的 exe（GitHub 打包流程和 release.py build 都跑），有一项不过退出码就是 1。

    python tools/check_exe.py dist/Shadowverse-Toolbox.exe

不需要游戏：
  1. exe --smoke：模块、原生组件、网页文件、图片 / 视频 / 贴图编码都能用（svwb_skinswap/smoke.py）
  2. 用演示模式启动，取首页和它引用的全部脚本样式、几个接口，核对版本号，再让它正常退出
exe 复制到临时目录里跑（旁边有 data 文件夹 = 便携模式），不碰这台电脑上的设置，也不会挤掉正开着的工具。
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_ROOT = 'C:\\Temp' if os.name == 'nt' else tempfile.gettempdir()
LOW = getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)


def fetch(url, post=False):
    req = urllib.request.Request(url, data=b'{}' if post else None,
                                 headers={'X-SVWB': '1', 'Content-Type': 'application/json'} if post else {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def smoke(exe, data, env):
    r = subprocess.run([exe, '--smoke', '--data-dir', data], cwd=os.path.dirname(exe), env=env, timeout=300, creationflags=LOW)
    p = os.path.join(data, 'smoke.txt')
    text = ''
    if os.path.isfile(p):
        with open(p, encoding='utf-8') as fp:
            text = fp.read()
    print(text or '没有写出检查结果')
    if r.returncode or not text.endswith('OK\n'):
        raise RuntimeError(f'组件检查没通过（退出码 {r.returncode}）')


def start(exe, data, env, version):
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    base, end = f'http://127.0.0.1:{port}', time.time() + 90
    p = subprocess.Popen([exe, '--demo', '--no-browser', '--port', str(port), '--data-dir', data],
                         cwd=os.path.dirname(exe), env=env, creationflags=LOW)
    try:
        while True:
            try:
                ping = json.loads(fetch(base + '/api/ping'))
                break
            except OSError:
                if p.poll() is not None:
                    raise RuntimeError(f'启动后自己退出了（退出码 {p.returncode}）') from None
                if time.time() > end:
                    raise RuntimeError('90 秒还没启动好') from None
                time.sleep(0.5)
        if ping.get('version') != version:
            raise RuntimeError(f'版本号不对：代码是 {version}，exe 报 {ping.get("version")}')
        page = fetch(base + '/').decode('utf-8')
        if 'id="btnResources"' not in page or not json.loads(fetch(base + '/api/state'))['game'].get('resourceDownloader'):
            raise RuntimeError('标题栏缺少内置资源下载器入口')
        refs = re.findall(r'<(?:script|link)\b[^>]*?\b(?:src|href)="([^"?#:]+\.(?:js|css))', page)
        if len(refs) < 5 or not all(len(fetch(f'{base}/{r.lstrip("/")}')) for r in refs):
            raise RuntimeError(f'网页不完整（{len(refs)} 个脚本和样式）')
        for api in ('state', 'skins', 'card_styles', 'checkup'):
            json.loads(fetch(f'{base}/api/{api}'))
        fetch(base + '/api/quit', post=True)
        code = p.wait(30)
        if code:
            raise RuntimeError(f'退出时出错（退出码 {code}）')
        print(f'通过  能启动、能打开界面（{len(refs)} 个脚本和样式、4 个接口）、能正常退出')
    finally:
        if p.poll() is None:                       # 单文件 exe 有两层进程，一起结束
            if os.name == 'nt':
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], capture_output=True)
            p.kill()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.path.insert(0, ROOT)
    from svwb_skinswap.version import VERSION
    os.makedirs(TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_exe_', dir=TMP_ROOT)
    try:
        data = os.path.join(tmp, 'data')
        os.makedirs(data)
        exe = shutil.copy2(sys.argv[1], tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith(('SVWB_', 'SVTOOLBOX_', 'PYTHON'))}
        env.update(LOCALAPPDATA=data, APPDATA=data)
        smoke(exe, data, env)
        start(exe, data, env, VERSION)
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as ex:
        print(f'\nexe 启动检查没通过：{ex}')
        return 1
    finally:
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not os.path.exists(tmp):
                break
            time.sleep(0.5)
    print('\nexe 启动检查通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
