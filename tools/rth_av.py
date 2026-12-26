"""exe 启动时最先运行（PyInstaller 的 runtime hook）：第一次 import av 时才解开视频组件。

PyAV 带着整套 FFmpeg，70 MB，只有换视频、解码语音时才用。打包时压成 av.tar.xz（tools/build_exe.py 的 pack_av），
平时启动不解压。解到这次运行的临时目录里，退出时和其它文件一起删掉。
替换用的子进程和主进程共用同一个临时目录，会同时来解：各自解到自己的文件夹再改名，先改好的算数。
"""
import os
import sys


def _unpack(base):
    import lzma
    import shutil
    import tarfile
    import time
    done = os.path.join(base, 'av')               # 最后才改名出来的，有它就是全解好了
    pack = os.path.join(base, 'av.tar.xz')
    if os.path.isdir(done) or not os.path.isfile(pack):
        return
    tmp = os.path.join(base, f'av_{os.getpid()}.tmp')
    try:
        with lzma.open(pack) as fp, tarfile.open(fileobj=fp, mode='r|') as tar:
            tar.extractall(tmp, filter='data')
        for n in ('av.libs', 'av'):
            for i in range(100):
                try:
                    os.rename(os.path.join(tmp, n), os.path.join(base, n))
                    break
                except OSError:
                    # 别的进程先放好了；或者杀毒软件正在查刚写出来的文件，等一下再试
                    if os.path.isdir(os.path.join(base, n)):
                        break
                    if i == 99:
                        raise
                    time.sleep(0.1)
        for _ in range(100):                      # 对方刚改好 av.libs、还没改 av：等它
            if os.path.isdir(done):
                break
            time.sleep(0.1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _Finder:
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name == 'av':
            try:
                _unpack(sys._MEIPASS)
            except Exception as ex:               # 磁盘满、压缩包没解压完整：用到它的地方都按「没有这个组件」处理
                raise ImportError(f'视频组件解不开：{ex!r}', name=name) from ex
            import importlib
            importlib.invalidate_caches()
        return None                               # 只负责解开，照常由后面的查找器去找


sys.meta_path.insert(0, _Finder)
