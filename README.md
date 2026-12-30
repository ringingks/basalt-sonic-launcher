# Basalt Launcher

Basalt 本地推理引擎的 **Windows 桌面管理面板**（单机、托盘常驻、非 Web UI）。
A Windows desktop management panel for the Basalt inference engine (single machine, tray-resident, native UI).

## 范围（与可行性报告一致）

- **启动 / 停止**：管理 basalt 进程树（basalt.exe → python → 引擎），Windows 用 Job Object 整树终止，POSIX 用进程组；健康轮询 /health 显示加载状态。
- **启动参数配置**：基于 basalt `data/flags.toml` 与 `basalt_config.schema.json` 元数据生成表单；保存即校验（jsonschema + 可选 `basalt config check`）；备份 `.prev.json`、历史快照、运行漂移提示；带 `//` 注释的配置可加载（保存时提示注释会被剥离）。
- **目录可选**：basalt 数据目录可在首次启动时选择，也可在「设置」页随时更改；默认是启动器同级的 `basalt` 目录。更改目录支持复制现有数据（校验文件数/字节数，旧目录保留）或只切换到空目录；目标已有 basalt 数据时可接管；切换后自动重启启动器。
- **更新**：每日首次启动自动检测 stable 发布（GitHub Releases）→ 自动下载（断点续传、sha256 校验）→ minisign 验签（公钥钉死）→ **手动一键安装**（停服→解压→config check→doctor→切换；失败自动回滚）。安装触发永远手动。
- **界面**：左侧导航栏 + 卡片内容区，深色/浅色主题可切换（默认深色，主题选择持久化）；视觉风格参考 ComfyUI-Mie-Package-Launcher。
- 不做监控面板、不做多机、不做远程——basalt 自带 console 覆盖这些。

## 目录

```
src/basalt_launcher/
  core/        目录布局、根目录选择/复制迁移、应用状态/设置、日志环
  supervisor/  进程树（Job Object）、状态机、健康探测、控制器
  config/      flags.toml/schema 解析、配置存储（备份/历史/漂移/注释剥离）
  updater/     发布检测、下载、验签、安装回滚、每日调度
  ui/          PySide6 托盘 + 主窗口、主题/QSS 与运行时图标（核心层零 Qt 依赖，经事件桥接线）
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

- 首次运行：选择 basalt 数据目录，默认是**启动器同级的 `basalt` 目录**（`<exe 所在目录>\basalt`，含 `versions/config/models/data`）；取消则使用默认目录。只有启动器目录不可写时才退回旧版 `%LOCALAPPDATA%\basalt`。面板自身设置仍存 `%APPDATA%\basalt-launcher\settings.json`。
- 更改目录：在「设置」页点「更改目录…」。运行中的 basalt 会先确认停止；目标为空时可选「复制并切换」（默认，旧目录保留）或「仅切换」；目标已有 basalt 数据时可接管；不会覆盖非空且无 basalt 数据的目录。完成并复制成功后自动重启启动器。
- 旧版迁移：若 `settings.json` 没有 `root_dir` 而旧默认目录 `%LOCALAPPDATA%\basalt` 已有数据，首次启动会询问是否继续使用旧目录。
- 界面：左侧导航 + 卡片 + 深/浅主题；默认深色，可在左侧栏底部切换，主题写入 `settings.json` 的 `theme`。主窗口保留 Windows 原生标题栏，并让标题栏跟随深/浅主题。
- 主窗口关闭后留在系统托盘；右键托盘图标可重新打开或退出（「设置」里可勾选退出时同时停止 basalt）。
- 打包：在 Windows + Python 3.12 上运行 `tools\build-windows.ps1`（`pyinstaller` 的 spec 为 `basalt-launcher.spec`）；离线构建把 wheels 放在 `tools\wheels\` 或传 `-WheelsDir`。
- **PySide6 必须 < 6.10**：6.10+ 的 Windows wheel 缺 `icuuc.dll`，`import QtCore` 会直接失败；项目已锁定 `>=6.6,<6.10`，当前使用 6.8.3。

## 验证状态

- 本机（Linux，Python 3.12）：unittest 68 项全量通过；含根目录默认值/复制/取消迁移、basalt 桩端到端（启停/配置/更新/回滚）、界面主题切换与设置页换目录（复制+复制校验+重启回调）、UI offscreen 冒烟。
- Windows 冻结包（Wine 9 交叉构建）：`basalt-launcher.exe --selftest` 全部通过；offscreen 启动冒烟通过（进程稳定存活并建好目录布局）。
- 待真机（Windows）：`docs/m0-checklist.md` 14 项——进程树 Job Object 语义、0xC0000135 预检、真实下载与安装、托盘交互、每日检测。

## 许可

MIT。与 basalt 上游（jesdga95/basalt）无从属关系；本面板是独立工具。
