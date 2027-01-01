# 开发说明

[← 回到 README](../README.md)

## 从源码运行和打包

需要 Windows 和 Python 3.11 或更高版本。

```powershell
pip install -r requirements.txt
python run_skinswap.py
```

打包成单个 exe：

```powershell
pip install -r requirements-lock.txt
python tools\build_exe.py
```

`requirements-lock.txt` 把版本和文件校验值都写死了（用 `tools\lock_deps.py` 生成），只适用于 64 位 Windows + Python 3.13。用别的 Python 版本打包时改装 `requirements.txt` 和 `pyinstaller`。

输出在 `dist\`。推送 `v*` 形式的标签（例如 `v2.0.0`）后，GitHub Actions 会自动打包，并把 exe 和更新包附到对应的 Release 上，见 `.github/workflows/build.yml`。发布前会先跑 `tools\check_exe.py`：把刚打好的 exe 真的启动一次，打不开就不发布。本机打包以后也可以自己跑：

```powershell
python tools\check_exe.py dist\Shadowverse-Toolbox.exe
```

更新包要有作者的签名才能拖进工具安装（Ed25519，见 `svwb_skinswap/patchsig.py`）。公钥写在代码里；私钥不在仓库里，GitHub 上打包时从仓库的 Secrets 读 `SVTOOLBOX_PATCH_KEY`，没有它时打标签发版会直接失败。自己维护一个分支时，用 `python tools\patch_key.py new` 生成一把，把公钥换进 `PATCH_KEYS`。

手机版 App 在 `android/` 目录（Gradle 工程，Java + 内嵌 Python 的 [Chaquopy](https://chaquo.com/chaquopy/)）：需要 JDK 17、Android SDK（android-36、NDK 29、cmake 3.31）和一份 Python 3.13（打包时 Chaquopy 用来编译 Python 代码，用环境变量 `SVTOOLBOX_PYTHON` 指定 `python.exe` 的位置；不指定时由 Chaquopy 在系统里找）。电脑版的 `svwb_skinswap` 会原样打进 App；手机上缺的几个本地库（ASTC/ETC 贴图编解码）由 `android/native/` 编成 `libsvtex.so`，`android/app/src/main/python/` 里有同名的兼容模块。

```powershell
cd android
gradle assembleDebug
```

正式版签名的密钥不在仓库里：`signing.properties`（`storeFile`、`storePassword`、`keyAlias`、`keyPassword`）默认放在 `E:\AndroidDev\keystore\`，也可以用环境变量 `SVTOOLBOX_SIGNING` 指定，没有它时 `assembleRelease` 只出未签名的包。工程路径里有中文时，安卓的编译工具会出错，可以先用 `subst` 映射成一个英文盘符再编译。建议从一份干净的仓库副本编译，免得把工作目录里没提交的文件打进 App。

自检（不开窗口；第一条不需要游戏，只查打包有没有打全，第二条连游戏一起查，结果写在数据目录的 `smoke.txt`、`selftest.txt`）：

```powershell
Shadowverse-Toolbox.exe --smoke
Shadowverse-Toolbox.exe --selftest --game E:\Shadowverse
```

只读演示模式（替换和还原只模拟进度，不写任何游戏文件，改界面时用）：

```powershell
python -m svwb_skinswap --demo
```

## 跑测试

一条命令跑完全部离线测试并统计覆盖率，大约两分钟，不需要游戏：

```powershell
python tools\run_tests.py
```

只跑其中几份就写上名字，例如 `python tools\run_tests.py formats safety`。推送到 main 或提 PR 时，GitHub Actions 会自动跑同样的测试和静态检查（`.github/workflows/test.yml`）。

离线测试只跑到约三分之一的代码：游戏代码补丁（`hotfix/`、`hotfix_intl.py`、`parkpatch.py`、`fps.py`）要用游戏自己的程序文件，赛马娘和大部分一代素材的处理要用数据包，这些都不能放进仓库。所以改了替换流程后，还要在装了游戏的电脑上跑一遍完整替换检查（在沙箱里进行，不改真正的游戏文件）：

```powershell
python tools\check_apply.py E:\Shadowverse
```

## 目录结构

```
run_skinswap.py          入口
svwb_skinswap/
  server.py              本地 HTTP 后端（只接受本机发来的请求）和界面后台类 Backend
  server_*.py            base 公共部分、config 配置、content 各类设置、tasks 后台任务、tracker 记牌器和 120 帧、record 战绩、
                         system 体检和更新、hooks 手机版会替换掉的两个函数
  webwin.py              主窗口：没有系统标题栏的 WebView2 窗口（没有 WebView2 时退回 Edge 应用窗口）
  core.py                替换的核心类 SkinSwapper；各部分在下面几个文件里
  core_*.py              base 公共部分、meta 读游戏资源、backup 备份和还原、apply 替换前后的准备和收尾、run 替换主流程、
                         swap 普通换皮的排计划和并行生成、compute 单项怎么生成和缓存、classic 一代主战者、
                         classic_gen 一代的并行生成、cards 卡牌和主数据、scene 场景类
  errlog.py              被忽略的错误留下记录（日志和体检报告里能看到）
  memuse.py              内存控制：按剩余内存排队、大结果暂存硬盘、进程内存上限
  procwatch.py           等后台进程的结果，但不无限期地等
  texfit.py              纹理缩放（预乘透明度）、多进程 BC7 编码、LZMA
  usm.py                 CRI USM 视频解析、补齐、VP9 重编码
  spine.py / skelbin.py  Spine 4.2 二进制骨骼解析与改写 / JSON 骨骼转二进制
  wwise.py               Wwise 音频包（AKPK/BNK）事件改写
  wwvorbis.py / hca.py   Wwise Vorbis、CRI HCA 音频解码
  master.py              主数据（MessagePack + LZ4）读写
  gamefs.py              游戏目录的读写（电脑版直接读写；手机版换成经 Shizuku 的实现）
  remote.py              从官方资源服务器取回资源原版（国服、国际服）
  classic/               一代（怀旧服）主战者移植到二代：convert 骨骼转换、pack 数据包、paint 贴图和边框、uma 赛马娘、fx 特效、voice 语音
  sleeve1.py             一代卡背数据包的读取
  cards1.py              一代卡面数据包的读取
  cardvoice.py           一代卡牌语音写进二代卡牌语音包
  thirdmod.py            第三方主战者 Mod 扫描、识别、导入
  modexport.py           把被别的 Mod 改过的主战者导出成 Mod 包
  modformat.py           Mod 包格式
  stage.py               战场背景
  titlescreen.py         登录界面
  xstyle.py              国际服独有的卡牌风格
  hotfix/                国服游戏代码补丁（HybridCLR 程序集）：points 补丁点、foil 普卡闪卡、evo 一代进化、tracker 记牌器、oppo 记牌器里对手公开的内容、boost 魔力增幅次数、result 战绩的输赢和卡组名、diag 诊断、ops 总入口
  hotfix_intl.py         国际服的游戏代码补丁（GameAssembly.dll 的原生机器码，按特征自动定位）
  parkpatch.py           乐园小人、登录界面用的代码补丁（Presentation.bytes）
  darkframe.py           暗金卡框（主数据补卡框行）
  fps.py / fps_intl.py   120 帧补丁（国服 / 国际服）
  cardtracker.py         国服记牌器：读游戏日志算牌库剩余、对手手里的衍生牌
  battlestats.py         战绩：存每局结果，按卡组汇总
  gamelaunch.py          电脑版启动游戏：国服跳过启动器直启主程序（失败回退启动器）、国际服一键启动
  phonelog.py            手机记牌器：跟着系统日志读，去掉前缀交给 cardtracker
  memtracker.py          国际服记牌器：只读游戏内存
  trackerwin.py          记牌器小窗（置顶、透明度）
  checkup.py             体检页
  privacy.py             导出日志和体检报告时遮掉用户名、玩家编号、昵称
  smoke.py               打包有没有打全的自查（--smoke）
  metakey.py             自动获取国际服 meta 口令（调试器在 sqlite3_key_v2 上临时下断点，读完恢复）
  intl.py                国际服 meta 解密（SQLite3MC）
  crypto.py              缓存文件的异或加解密
  winpick.py             Windows 原生“选择文件夹”对话框
  updates.py             检查新版本、取更新说明、下载并校验新版（Windows 自带的 WinHTTP）
  hotpatch.py            热更新包：只更新工具的 Python 代码和网页
  patchsig.py            更新包的作者签名（Ed25519 验签）
  phonedirs.py           手机版扫不到游戏目录时的补救和诊断
  web/                   界面（HTML/CSS/JS，app*.js 由 index.html 按顺序加载；cinema.* 是剧场舞台界面，mobile.* 是手机界面，tracker.html 是记牌器小窗）
tools/
  build_exe.py           PyInstaller 打包脚本
  build_patch.py         生成热更新包
  patch_key.py           生成、检查更新包的签名私钥
  check_exe.py           真的启动一次打好的 exe
  stubs/                 打包时顶替真包的空壳（fmod_toolkit：不把专有的 FMOD 带进 exe）
  release.py             发版前检查、打包、发版后核对
  run_tests.py           跑全部离线测试并统计覆盖率
  lock_deps.py           生成 requirements-lock.txt
  test_package.py        检查打包清单和对外接口是否齐全
  test_quality.py        检查没有吞掉错误的地方、没有新的长函数
  test_minigame.py       拼一个迷你游戏目录，真的替换、增量替换、还原一遍
  test_web.py            用看不见窗口的 Edge 打开界面，像用户一样点一遍
  check_apply.py         在沙箱里跑一遍完整替换，检查写出的资源包
  test_*.py              各模块的自测
android/                 手机版 App（Gradle 工程）
  app/src/main/java/     界面外壳、Shizuku 文件服务（以 adb 身份读写游戏目录）
  app/src/main/python/   手机版入口 svapp.py、经 Shizuku 的文件访问 svfs.py、贴图库兼容模块
  native/                贴图编解码本地库 libsvtex.so（astcenc、texture2ddecoder、etcpak）
  pyvendor/              打进 App 的纯 Python 依赖（UnityPy、tpk_ar、msgpack）
```
