"""fmod_toolkit 的空壳：UnityPy 一导入 UnityPy.export 就要它，但工具从不把 AudioClip 转成 wav。

真的 fmod_toolkit 带着专有的 fmod.dll，不能和 GPL 的 x264、x265 放进同一个 exe，所以打包时换成这个文件
（build_exe.py 的 --paths）。手机版 android/app/src/main/python/fmod_toolkit.py 是同样的做法。
"""


def raw_to_wav(*args, **kwargs):
    raise NotImplementedError('安装包不带 FMOD，不能把 Unity 音频转成 wav（工具用不到）')
