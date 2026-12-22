# 第三方组件和许可

影之诗工具箱自己写的代码用 [MIT 许可](LICENSE)。安装包和仓库里还带有下面这些第三方组件，它们**各按自己的许可**，不受本项目的 MIT 许可影响。

- 电脑版按用 [requirements-lock.txt](requirements-lock.txt) 里的依赖打出的 exe 整理，版本号见那个文件；手机版按 v2.6.8 的 APK 整理。
- 许可全文以各组件自带的许可文件和上游仓库为准。
- 发现遗漏或写错，请提 [Issue](../../issues)。

## 电脑版（exe）

### 主要组件

| 组件 | 用途 | 许可 |
| --- | --- | --- |
| [Python](https://www.python.org/) 及其标准库（含 SQLite、libffi、Expat 等） | 运行环境 | PSF-2.0，所含组件各按自己的许可 |
| [PyInstaller](https://pyinstaller.org/) 启动器 | 打包成单个 exe | GPL-2.0-or-later，带允许分发任意许可程序的例外 |
| Microsoft Visual C++ 运行库 | 运行环境 | 微软的可再发行条款 |
| [UnityPy](https://github.com/K0lb3/UnityPy)、[tpk_ar](https://pypi.org/project/tpk_ar/) | 读写 Unity 资源包 | MIT |
| [Pillow](https://python-pillow.github.io/) | 图片处理（内含 FreeType、libjpeg-turbo、libwebp 等） | MIT-CMU，内含的库见其自带许可 |
| [NumPy](https://numpy.org/)（含 OpenBLAS） | 数值计算 | BSD-3-Clause 等，见其自带许可 |
| [PyAV](https://github.com/PyAV-Org/PyAV) | 调用 FFmpeg | BSD-3-Clause |
| [python-lz4](https://github.com/python-lz4/python-lz4) | 压缩 | BSD-3-Clause |
| [python-xxhash](https://github.com/ifduyue/python-xxhash) | 校验 | BSD-2-Clause |
| [msgpack](https://github.com/msgpack/msgpack-python) | 读写主数据 | Apache-2.0 |
| [Brotli](https://github.com/google/brotli) | 压缩 | MIT |
| [etcpak](https://github.com/K0lb3/etcpak)、[texture2ddecoder](https://github.com/K0lb3/texture2ddecoder)、[astc-encoder-py](https://github.com/K0lb3/astc-encoder-py) | 贴图编解码 | MIT，内含的上游代码见下面的[贴图编解码库](#贴图编解码库) |
| [archspec](https://github.com/archspec/archspec) | 判断 CPU 类型（etcpak、astc-encoder-py 的依赖） | Apache-2.0 OR MIT |
| [attrs](https://github.com/python-attrs/attrs) | UnityPy 的依赖 | MIT |
| [fsspec](https://github.com/fsspec/filesystem_spec) | UnityPy 的依赖 | BSD-3-Clause |

自己打包时，如果电脑上还装了别的 Python 包，PyInstaller 可能会把工具用不到的包也放进 exe。已知的有 [psutil](https://github.com/giampaolo/psutil)（BSD-3-Clause）、[pywin32](https://github.com/mhammond/pywin32)（PSF）、[defusedxml](https://github.com/tiran/defusedxml) 和 [typing_extensions](https://github.com/python/typing_extensions)（PSF-2.0）。

### FFmpeg 和随 PyAV 附带的编解码库

工具只用它把视频重新编码成 VP9，以及解码 Vorbis 音频。PyAV 的官方安装包把下面这些库作为一整套附带，exe 原样带上了它们，没有修改：

| 组件 | 许可 |
| --- | --- |
| [FFmpeg](https://ffmpeg.org/)（libavcodec、libavformat 等） | 库自己报告为 LGPL-3.0-or-later；这一份启用了下面的 x264 和 x265 |
| [x264](https://www.videolan.org/developers/x264.html) | **GPL-2.0-or-later** |
| [x265](https://bitbucket.org/multicoreware/x265_git) | **GPL-2.0-or-later** |
| [LAME](https://lame.sourceforge.io/)（编在 libavcodec 里） | LGPL-2.0-or-later |
| [libvpx](https://chromium.googlesource.com/webm/libvpx)、[Opus](https://opus-codec.org/)、[libwebp](https://chromium.googlesource.com/webm/libwebp)（含 libsharpyuv） | BSD-3-Clause |
| [dav1d](https://code.videolan.org/videolan/dav1d) | BSD-2-Clause |
| [SVT-AV1](https://gitlab.com/AOMediaCodec/SVT-AV1) | BSD-3-Clause-Clear 和 AOMedia 专利许可 1.0 |
| [libvmaf](https://github.com/Netflix/vmaf) | BSD-2-Clause-Patent |
| [libvpl](https://github.com/intel/libvpl) | MIT |
| [GNU libiconv](https://www.gnu.org/software/libiconv/)、[FriBidi](https://github.com/fribidi/fribidi) | LGPL-2.1-or-later |
| [FreeType](https://freetype.org/) | FreeType License 或 GPL-2.0，任选其一 |
| [HarfBuzz](https://github.com/harfbuzz/harfbuzz) | MIT 类许可（Old MIT） |
| [zlib](https://zlib.net/)、[libunibreak](https://github.com/adah1972/libunibreak) | Zlib |
| GCC 运行库（libgcc、libstdc++） | GPL-3.0-or-later，带 GCC 运行库例外 |
| winpthreads（MinGW-w64） | MIT 和 BSD 类许可 |

构建脚本和所用源码的出处见 [PyAV-Org/pyav-ffmpeg](https://github.com/PyAV-Org/pyav-ffmpeg)。

### FMOD

v2.6.8 之后打包的 exe 不再包含 **FMOD Engine**（Firelight Technologies Pty Ltd 的专有软件）。UnityPy 导入时需要的 fmod_toolkit 换成了本项目自己写的空壳（`tools/stubs/fmod_toolkit.py`），工具用不到它的音频转换功能。v2.6.8 和更早的 exe 里带有 `fmod.dll`，它受 [FMOD 的许可条款](https://www.fmod.com/licensing)约束。

## 手机版（APK）

| 组件 | 用途 | 许可 |
| --- | --- | --- |
| [Chaquopy](https://github.com/chaquo/chaquopy) | 在 App 里运行 Python | MIT |
| [Python](https://www.python.org/) 3.13（含 OpenSSL、SQLite 等） | 运行环境 | PSF-2.0；OpenSSL 为 Apache-2.0；SQLite 为公有领域 |
| [Shizuku API](https://github.com/RikkaApps/Shizuku-API) 13.1.5 | 以 adb 身份读写游戏目录 | MIT |
| UnityPy 1.25.4、tpk_ar 0.2.4（源码在 `android/pyvendor/`） | 读写 Unity 资源包 | MIT |
| msgpack 1.2.4（源码在 `android/pyvendor/`） | 读写主数据 | Apache-2.0 |
| NumPy 1.26.2、OpenBLAS 0.2.20 | 数值计算 | BSD-3-Clause 等 |
| Pillow 11.0.0 | 图片处理 | MIT-CMU |
| lz4 4.3.3、fsspec | 压缩、UnityPy 依赖 | BSD-3-Clause |
| Brotli 1.1.0、attrs | 压缩、UnityPy 依赖 | MIT |
| libjpeg-turbo 1.5.3 | Pillow 的依赖 | IJG 和 BSD 类许可 |
| [FreeType](https://freetype.org/) 2.9.1 | Pillow 的依赖 | FreeType License 或 GPL-2.0，任选其一 |
| libgfortran 4.9（GCC 运行库） | OpenBLAS 的依赖 | GPL-3.0-or-later，带 GCC 运行库例外 |
| LLVM libc++ | 运行库 | Apache-2.0，带 LLVM 例外 |
| `libsvtex.so` | 贴图编解码 | 见[贴图编解码库](#贴图编解码库) |

## 贴图编解码库

手机版的源码在 `android/native/third_party/`，各文件夹里有许可文件；电脑版用的是对应的 Python 包。

| 组件 | 版权声明 | 许可 |
| --- | --- | --- |
| etcpak 的 Python 封装 | Copyright (c) 2021 K0lb3 | MIT |
| [etcpak](https://github.com/wolfpld/etcpak) | Copyright (c) 2013-2026, Bartosz Taudul | BSD-3-Clause |
| bc7enc | Richard Geldreich, Jr. | MIT 或公有领域 |
| bcdec | Sergii "iOrange" Kudlai | MIT 或 Unlicense |
| getopt | Copyright (c) 2012-2017, Kim Grasman | BSD-3-Clause |
| texture2ddecoder | Copyright (c) 2020 K0lb3 | MIT |
| [FP16](https://github.com/Maratyszcza/FP16) | Copyright (c) 2017 Facebook Inc.、Georgia Institute of Technology；Copyright 2019 Google LLC | MIT |
| crunch（`crunch/`） | Copyright (c) 2010-2016 Richard Geldreich, Jr. | 改过的 Zlib 许可，要求署名 |
| crunch 的 Unity 版（`unitycrunch/`） | Copyright (c) 2010-2016 Richard Geldreich, Jr. and Binomial LLC | Zlib |
| astc-encoder-py | Copyright (c) 2024 Rudolf Kolbe | MIT |
| [astcenc](https://github.com/ARM-software/astc-encoder) | Copyright 2011-2024 Arm Limited | Apache-2.0 |

按 crunch 许可的要求署名：**Crunch Library Copyright (c) 2010-2016 Richard Geldreich, Jr.**

## 移植或参考的代码和数据

| 文件 | 来源 | 许可 |
| --- | --- | --- |
| `svwb_skinswap/hca.py`、`hca_tables.py`，以及 `classic/voice.py` 里的 PTADPCM 解码 | [vgmstream](https://github.com/vgmstream/vgmstream) | ISC，Copyright (c) vgmstream contributors |
| `svwb_skinswap/wwvorbis.py`、`data/packed_codebooks_aoTuV_603.bin` | [ww2ogg](https://github.com/hcs64/ww2ogg)，Copyright (c) 2002, Xiph.org Foundation；Copyright (c) 2009-2016, Adam Gashlin | BSD-3-Clause |

## 不属于第三方组件的部分

- **游戏数据**：`svwb_skinswap/data/` 里除 `packed_codebooks_aoTuV_603.bin` 以外的文件来自游戏或在游戏素材上加工，版权归 Cygames 等原权利人所有，说明见 [README](README.md#版权与许可)。
- **[Shizuku](https://shizuku.rikka.app/)、WebView2**：需要用户自己安装或由系统自带，不在安装包里。
