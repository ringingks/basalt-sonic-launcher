# M0 真机验证清单（Windows x64）

目标环境：Win11 26H2 x64 · RTX PRO 4500 Blackwell（sm_120，32GB）· basalt stable（v0.11.0 起）。
本清单在 Master 的 Windows 机器上执行；本机（Linux 开发环境）已验证的部分见 README「验证状态」。

## 前置

- [ ] Python 3.12+，`pip install -e .` 成功，`python -m basalt_launcher` 能起托盘
- [ ] basalt v0.11.0 windows-x64 解压到面板布局 `versions/v0.11.0/`（含 `bin/basalt.exe`、`data/flags.toml`）
- [ ] 驱动 R580+ 分支；VC++ v14 Redistributable；CUDA 13 cuBLAS DLL（cublas64_13.dll / cublasLt64_13.dll）

## 验证项

| # | 项目 | 步骤 | 预期 |
| --- | --- | --- | --- |
| 1 | 启动与识别 | 起面板 | 托盘出现；状态页显示已安装版本 v0.11.0 |
| 2 | doctor | 状态页点「doctor」 | 通过（或明确报出缺 cuBLAS/驱动，文案可读） |
| 3 | 缺 redist 预检 | 临时卸载/改名 VC++ redist 后启动 basalt | 面板报 FAILED「疑似缺少 VC++ v14 Redistributable（0xC0000135）」；恢复后正常 |
| 4 | 配置表单 | 配置页改 port / max-context → 保存 | `basalt_config.prev.json` 出现；历史 +1；无漂移黄条 |
| 5 | 启动 | 点「启动」 | 状态 Starting→Running；健康显示加载百分比 |
| 6 | **进程树停止** | Running 时任务管理器确认 basalt.exe→python→引擎多层进程；点「停止」 | 全部子进程消失，无残留（Job Object 生效） |
| 7 | 配置错误路径 | 配置改非法值（如 max-running=999）后启动 | 面板报「配置错误（退出码 78）」 |
| 8 | 手动检查更新 | 更新页「检查更新」 | 列出 stable 发布；已是最新时显示最新 |
| 9 | 断网失败 | 断网点检查 | 显示失败；同日再开面板会重试（不记日期） |
| 10 | 真实下载+验签 | 下载上一 stable（如 v0.10.0，~100MB） | sha256 与 minisig 均通过，出现「安装并重启」按钮 |
| 11 | 手动安装+回滚 | 点安装 | 停服→解压→config check→doctor→切换；失败路径（故意弄坏 check）自动回滚旧版 |
| 12 | 每日检测 | 系统日期拨到次日→重启面板 | 自动触发一次检测 |
| 13 | 退出策略 | 勾选「退出时停止 basalt」→ 托盘退出 | basalt 进程树随之终止 |
| 14 | 单实例 | 再开一次面板 | 第二实例提示已运行并退出 |

> 注：UI 运行时冒烟（tests/test_ui.py，offscreen）在缺 libGL 的 Linux 容器里自动跳过；
> Windows 真机首次启动（上表第 1 项）即承担 UI 运行时验证。有 libGL 的环境可加跑
> `QT_QPA_PLATFORM=offscreen python -m unittest tests.test_ui -v`。

## 记录

每项记：通过 / 失败 / 现象与日志（`data/logs/` 下 basalt 启动日志 + 面板日志环导出）。
