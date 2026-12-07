"""App 启动时调用。
- 开发用：Android/data/io.github.svtoolbox/files/py/ 存在时优先从这里加载 Python 代码，
  改 Python 代码后用 adb push 到这里、重开 App 就生效，不用重新安装。正式版里这个目录不存在，没有影响。
- 热更新：files/hotpatch/ 里装了比 App 自带更新的代码包时，从更新包加载（svwb_skinswap/hotpatch.py）。"""
import os
import sys


def setup(ext_files_dir):
    d = os.path.join(ext_files_dir, 'py')
    if os.path.isdir(d) and d not in sys.path:
        sys.path.insert(0, d)
        return d
    if not os.environ.get('SVWB_HOTPATCH_ROOT'):          # 界面重建时会再调一次，只处理一次
        try:
            from svwb_skinswap import hotpatch
            hotpatch.activate(os.path.join(ext_files_dir, 'hotpatch'))
        except Exception as ex:
            print(f'热更新检查失败：{ex!r}')
    return ''
