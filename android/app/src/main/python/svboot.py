"""App 启动时（主线程）调用。
- 开发用：Android/data/io.github.svtoolbox/files/py/ 存在时优先从这里加载 Python 代码，
  改 Python 代码后用 adb push 到这里、重开 App 就生效，不用重新安装。正式版里这个目录不存在，没有影响。
- 热更新：只记下更新包目录（files/hotpatch）。真正加载放在 svapp.start 里（后台线程）：
  第一次导入工具包时 Chaquopy 要解压整个包（几十 MB），放在主线程会卡住界面（2026-12-08 新版打开就闪退）。"""
import os
import sys


def setup(ext_files_dir):
    os.environ.setdefault('SVTOOLBOX_HOTPATCH_ROOT', os.path.join(ext_files_dir, 'hotpatch'))
    d = os.path.join(ext_files_dir, 'py')
    if os.path.isdir(d) and d not in sys.path:
        sys.path.insert(0, d)
        os.environ['SVTOOLBOX_DEV_PY'] = d
        return d
    return ''


def activate_hotpatch():
    """svapp.start 开头调用（后台线程，导入工具包之前）。开发目录存在时不加载更新包。"""
    root = os.environ.get('SVTOOLBOX_HOTPATCH_ROOT')
    if not root or os.environ.get('SVTOOLBOX_DEV_PY') or os.environ.get('SVWB_HOTPATCH_ROOT'):
        return ''
    try:
        from svwb_skinswap import hotpatch
        return hotpatch.activate(root)
    except Exception as ex:
        print(f'热更新检查失败：{ex!r}')
        return ''
