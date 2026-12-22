# 参与开发

欢迎报告问题和提交改动。怎么从源码运行、打包和代码的目录结构见[开发说明](docs/development.md)，各功能的原理见[工作原理](docs/how-it-works.md)。

## 报告问题

到 [Issues](../../issues) 按模板填写。工具里「设置 → 体检」的「导出体检报告」会把检查结果和日志打成一个压缩包，附上它最有用。你的 Windows 用户名、电脑名、玩家编号和昵称会自动遮掉，游戏目录会留着（查问题要用），上传前可以打开看一眼。

## 准备环境

Windows 64 位、Python 3.12 以上（打包用 3.13；3.11 也能跑，但不统计覆盖率）：

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python tools\run_tests.py
```

`run_tests.py` 跑完全部离线测试，不需要装游戏，大约两分钟。

## 改代码时

- **不能写坏别人的游戏文件。** 所有写入都要先备份、能还原，写到一半出错也要能恢复。写文件的代码集中在 `core_run.py`、`core_backup.py`、`gamefs.py`，不要在别处直接写游戏目录。
- **出错不能悄悄吞掉。** 能继续的错误在 `except` 里调用 `errlog.note()`，它会记进日志和体检报告；确实不用记的，在那一行写明原因。
- **函数尽量短**，新写的不超过 150 行。
- **注释写「为什么」**：说明现象、原因和取舍；从改动记录里看得出来的不用写。
- 改了「生成的内容」时，要把对应的缓存版本号加一（例如 `classic.ALGO_VER`、`FIT_CACHE_VER`），不然用户会一直用旧缓存。
- 界面文字和文档用简体中文。

前两条之外的规则由 `tools/test_quality.py` 和 `ruff.toml` 检查。

## 提交之前

1. `python tools\run_tests.py` 全部通过。覆盖率不能低于脚本里的下限，加了新功能要一起加测试。
2. `pip install ruff` 后运行 `ruff check`，没有报错。
3. 动了替换流程的，还要在装了游戏的电脑上跑 `python tools\check_apply.py <游戏目录>`。它在临时目录里完整替换一遍并检查每个资源包，不改真正的游戏文件。

第 1、2 步在推送或提 PR 后也会自动跑；第 3 步需要游戏文件，自动检查跑不了，请在 PR 里写明跑过没有。

## 升级依赖

`requirements.txt` 写最低版本；`requirements-lock.txt` 写死打包用的版本，由 `tools/lock_deps.py` 生成，不要手改。升级后重新生成、跑完测试再提交。

## 不要提交的东西

游戏安装包、从游戏里提取的整包资源、签名密钥、账号信息和日志。
