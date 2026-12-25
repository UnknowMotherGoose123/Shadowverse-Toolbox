"""exe 入口（PyInstaller 打包用），也可以直接 python run_skinswap.py 运行。

热更新（svwb_skinswap/hotpatch.py）：exe 打包时带的是「外壳」，启动时先看数据目录里有没有更新的代码包，
有就从更新包加载；更新包里的代码导入失败就退回 exe 自带的版本。"""
import multiprocessing
import os
import sys


def _hotpatch_root():
    # 和 server.pick_data_dir 一致：exe 旁边有 data 文件夹（便携模式）就用它，否则用 %LOCALAPPDATA%\SVWBSkinSwap
    if getattr(sys, 'frozen', False):
        portable = os.path.join(os.path.dirname(sys.executable), 'data')
        if os.path.isdir(portable):
            return os.path.join(portable, 'hotpatch')
    return os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SVWBSkinSwap', 'hotpatch')


def _load_main():
    patched = ''
    try:
        from svwb_skinswap import hotpatch
        if getattr(sys, 'frozen', False) or os.environ.get('SVWB_HOTPATCH_DEV'):
            patched = hotpatch.activate(_hotpatch_root())
    except Exception as ex:
        print(f'热更新检查失败：{ex!r}', flush=True)
        hotpatch = None
    try:
        from svwb_skinswap.server import main
        return main
    except Exception as ex:
        if not patched or hotpatch is None:
            raise
        print(f'更新包 v{patched} 的代码加载失败，改用工具自带的版本：{ex!r}', flush=True)
        hotpatch.fallback(f'v{patched} 加载失败：{ex!r}'[:300])
        from svwb_skinswap.server import main
        return main


if __name__ == '__main__':
    if '--multiprocessing-fork' in sys.argv:
        try:                            # 子进程：先切到和主进程同一份代码，再交给 multiprocessing
            from svwb_skinswap import hotpatch
            if os.environ.get('SVWB_PATCH_VERSION'):
                hotpatch.activate(_hotpatch_root(), count=False)
        except Exception:
            pass  # 子进程没有更新包可用时，用自带的代码
        multiprocessing.freeze_support()
        sys.exit(0)
    multiprocessing.freeze_support()
    sys._svwb_downloader = True
    if sys.argv[1:2] == ['--resource-downloader']:
        from svwb_dl.gui import main
        del sys.argv[1]
        sys.exit(main())
    _load_main()()
