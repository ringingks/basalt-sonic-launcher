# Basalt Launcher

Basalt 本地推理引擎的 **Windows 桌面管理面板**（单机、托盘常驻、非 Web UI）。
A Windows desktop management panel for the Basalt inference engine (single machine, tray-resident, native UI).

## 范围（与可行性报告一致）

- **启动 / 停止**：管理 basalt 进程树（basalt.exe → python → 引擎），Windows 用 Job Object 整树终止，POSIX 用进程组；健康轮询 /health 显示加载状态。
- **启动参数配置**：基于 basalt `data/flags.toml` 与 `basalt_config.schema.json` 元数据生成表单；保存即校验（jsonschema + 可选 `basalt config check`）；备份 `.prev.json`、历史快照、运行漂移提示；带 `//` 注释的配置可加载（保存时提示注释会被剥离）。
- **更新**：每日首次启动自动检测 stable 发布（GitHub Releases）→ 自动下载（断点续传、sha256 校验）→ minisign 验签（公钥钉死）→ **手动一键安装**（停服→解压→config check→doctor→切换；失败自动回滚）。安装触发永远手动。
- 不做监控面板、不做多机、不做远程——basalt 自带 console 覆盖这些。

## 目录

```
src/basalt_launcher/
  core/        目录布局、应用状态/设置、日志环
  supervisor/  进程树（Job Object）、状态机、健康探测、控制器
  config/      flags.toml/schema 解析、配置存储（备份/历史/漂移/注释剥离）
  updater/     发布检测、下载、验签、安装回滚、每日调度
  ui/          PySide6 托盘 + 主窗口（核心层零 Qt 依赖，经事件桥接线）
  stub/        假 basalt（doctor/config check/serve/health），供无 GPU 环境测试
tests/         单元 + 桩集成测试（50+ 用例，含真实 v0.11.0 清单验签）
docs/          可行性报告、M0 真机验证清单
tools/         Windows 打包脚本
```

## 开发运行

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
python -m basalt_launcher          # 托盘应用（Qt offscreen 也可冒烟）
.venv/bin/python -m unittest discover -s tests   # 测试
```

## Windows 可执行包

发布包为 `basalt-launcher.exe` 加 `_internal/` 目录（PyInstaller onedir），双击 exe 即可运行。

- 首次运行建目录：`%LOCALAPPDATA%\basalt\{versions,config,models,data}`；面板设置存 `%APPDATA%\basalt-launcher\settings.json`。
- 主窗口关闭后留在系统托盘；右键托盘图标可重新打开或退出（「设置」里可勾选退出时同时停止 basalt）。
- 打包：在 Windows + Python 3.12 上运行 `tools\build-windows.ps1`（`pyinstaller` 的 spec 为 `basalt-launcher.spec`）；离线构建把 wheels 放在 `tools\wheels\` 或传 `-WheelsDir`。
- **PySide6 必须 < 6.10**：6.10+ 的 Windows wheel 缺 `icuuc.dll`，`import QtCore` 会直接失败；项目已锁定 `>=6.6,<6.10`，当前使用 6.8.3。

## 验证状态

- 本机（Linux，Python 3.12）：unittest 53 项全量通过；含 basalt 桩端到端（启停/配置/更新/回滚）、UI offscreen 冒烟与真实 v0.11.0 release.json+minisig 验签。
- Windows 冻结包（Wine 9 交叉构建）：`basalt-launcher.exe --selftest` 全部通过；offscreen 启动冒烟通过（进程稳定存活并建好目录布局）。
- 待真机（Windows）：`docs/m0-checklist.md` 14 项——进程树 Job Object 语义、0xC0000135 预检、真实下载与安装、托盘交互、每日检测。

## 许可

MIT。与 basalt 上游（jesdga95/basalt）无从属关系；本面板是独立工具。
