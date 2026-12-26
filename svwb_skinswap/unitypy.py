"""UnityPy 用到时才载入（2026-12-25）：它一载入要生成几百个类，约 0.4 秒，占工具载入时间的将近一半，
而打开界面、读皮肤列表都用不到。各模块从这里取 UnityPy，用法不变（UnityPy.load(…)），第一次用到时才真正载入。

工具对 UnityPy 的调整用 on_load 登记。不管谁先载入它（手机版的诊断、测试和制作脚本是直接 import 的），
载入完马上做这些调整，做完别处才拿得到（import 自己的锁）。
"""
import sys
from importlib.machinery import PathFinder

NAME = 'UnityPy'
_setup = []


class _Loader:
    """照原来的方式载入，载入完接着做调整；别的（读包里的资源等）都转给原来的。"""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    def create_module(self, spec):
        return self._real.create_module(spec)

    def exec_module(self, module):
        self._real.exec_module(module)
        for fn in list(_setup):
            fn(module)


class _UnityPyHook:
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name != NAME:
            return None
        for f in [*sys.meta_path, PathFinder]:              # exe、手机版各有自己的查找器：问排在后面的
            find = getattr(f, 'find_spec', None)
            if find is None or getattr(f, '__name__', '') == cls.__name__:
                continue
            spec = find(name, path, target)
            if spec is not None:
                if spec.loader is not None:
                    spec.loader = _Loader(spec.loader)
                return spec
        return None


def on_load(fn):
    """登记载入后要做的调整 fn(UnityPy)。已经载入了就马上做。"""
    _setup.append(fn)
    mod = sys.modules.get(NAME)
    if mod is not None:
        fn(mod)
    return fn


class _Lazy:
    def __getattr__(self, name):
        import UnityPy as mod
        return getattr(mod, name)

    def __setattr__(self, name, value):
        import UnityPy as mod
        setattr(mod, name, value)


UnityPy = _Lazy()
# 更新包的代码载入失败、换回自带的时会再执行一遍这里：旧的那个去掉
sys.meta_path[:] = [f for f in sys.meta_path if getattr(f, '__name__', '') != _UnityPyHook.__name__]
sys.meta_path.insert(0, _UnityPyHook)
