# Basalt Launcher 可行性报告与实施方案（最终版）

> 项目目录：/home/dsh/CodingWorks/basalt-launcher（原拟置于 CodingWorks/nanook，该目录为空；按 Master 指示迁移至本目录）
> 状态：调研与决策已闭合（2026-12-28 ~ 12-29 四轮讨论合并）；Master 已下达开工口令（2026-12-29）。
> 上游取证方式：GitHub API + raw.githubusercontent.com 只读取证（jesdga95/basalt @ main，取证时间 2026-12-28 ~ 12-29）。

## 1. 目标与范围

为开源项目 Basalt（本地 LLM 推理引擎，MIT）做一个 Windows 桌面「运行管理面板」，聚焦三件事：

1. Basalt 服务器进程的启动 / 停止 / 重启 / 守护；
2. 启动参数（basalt_config.json 与命令行选项）的可视配置；
3. 上游快速迭代下的更新检测、自动下载、手动确认安装。

明确不做：监控、聊天、Benchmark、请求分析——Basalt 内置 web console 已完整覆盖（面板留跳转链接即可）。

### 决策清单（已全部确认）

| # | 决策项 | 结论 |
|---|--------|------|
| 1 | 平台 | 仅 Windows x64（资产固定 windows-x64.zip；驱动比对 R580+） |
| 2 | 形态 | 原生桌面应用（非 Web UI），托盘常驻 |
| 3 | 技术栈 | Python + PySide6（Qt 6） |
| 4 | 退出策略 | 关窗→托盘常驻，basalt 继续运行；显式退出时提供「同时停止 basalt」选项 |
| 5 | 更新检测 | 每天首次开启面板时检测一次；仅 stable（releases/latest 天然排除 prerelease/draft） |
| 6 | 更新下载 | 自动：minisig 验签 → SHA-256 → min_driver 比对，全链路校验 |
| 7 | 更新安装 | 手动一键触发；安装前用新版二进制跑 config check + doctor 复检；失败自动回滚旧版 |
| 8 | 规模 | 单机 |
| 9 | 监控/聊天 | 不做，跳转内置控制台 |

## 2. 上游项目取证摘要

### 2.1 项目基本面

- 仓库 github.com/jesdga95/basalt；MIT；C++（引擎）+ Python（serve/ 服务层）+ 原生 JS（内置 console，无构建系统）。
- 10608 star / 1837 fork；created 2026-10-06；2026-12-28 仍在推送；default branch main。
- 定位：NVIDIA Blackwell（x64 sm_120；Arm64 sm_121 = DGX Spark / RTX Spark）上的本地 LLM 推理引擎；MoE 专家可放系统内存；多 GPU；speaks OpenAI + Anthropic + llama.cpp/KoboldCpp 兼容 API。
- 13+ 模型：Qwen3.8-Flash-Next、DeepSeek-V4.1-Flash、Qwen3.8-27B、Qwen4-35B-A3B、Qwen3.6-35B-A3B（opt-in）、Hy4.1-flash、Hy4-flash、Inkling 2 Mini、ERNIE-5.5-Flash、Gemma 4、GLM-5.3-Flash、Mistral 5 Nano、Muse Glimmer 1.5。

### 2.2 启动与配置体系（功能②的依据）

- 启动：bin/basalt.exe serve --config basalt_config.json [options]；官方文档停止方式只有 Ctrl+C（无守护化设计 → 面板接管）。
- 配置 v2 三块：models[] / engine{} / server{}；支持 // 注释；优先级 命令行 > 配置文件 > 默认值；配置只在启动时读取，改动必须重启生效。
- 机器可读元数据：basalt_config.schema.json（61KB JSON Schema）；data/flags.toml（120KB 单一事实源，字段 flag/value/type/default/min/models/except/scope/forward/label/by_hand/path/help/doc；上游用它生成解析器、schema 与文档）。
- 校验：basalt config check FILE --json——用服务器自己的 reader（serve/config.py），不启动、不碰 GPU，逐条给 {path, message}，退出码 0/1/2。
- 安全边界：api-key / api-key-file 只能命令行（不能进配置文件）；by_hand flag（访问控制/程序/被覆盖文件/调试类）内置控制台也改不了；内置配置编辑器端点 /api/config/read|check|merge|save 仅限服务器本机页面（localhost）。
- 备份与漂移：内置编辑器保存时自动留 basalt_config.prev.json；文件与启动状态漂移有黄箭头提示。
- 关键 server 选项：host/port/web-host/web-port/api-key(-file)/allowed-host/cors-origin/fit-max-tokens/open/lazy/idle-unload/idle-sleep(仅Linux)/model-cache-mib(仅Linux)/max-loaded-models/max-queue/queue-timeout/min-free-vram-mib/grammar/script-filter/listen-fd(仅Linux)。
- 模型条目键：model/alias/gpu/gpu-mode(peer|split|pool|tensor)/gpu-share/peer-reserve-mib/kv(按模型不同枚举)/max-context(默认8192)/max-running/kv-pool。

### 2.3 运行控制面（功能①的依据）

- 状态 HTTP：/health（loaded、load.percent、load.gib；可配 --health-loading 返回 503 带进度）、/metrics（Prometheus）、/props、/slots、/status、/v1/status。
- 控制 HTTP：/v1/load、/v1/unload、/sleep、/wake、/pause（{unload:true} 释放显存）、/v1/vram、/v1/trace、/v1/cache/clear、/v1/answer_now。
- OpenAPI 3.1 在 /openapi.json（/docs Swagger、/redoc ReDoc）。
- 退出码语义：78 = 配置被拒（明确不重试）；启动期加载失败即结束服务器；运行期加载失败 15s 后自动重试（多模型 1 次 / 单模型 2 次）——面板自重启策略据此区分。
- 进程树：官方原文 basalt serve runs the Python server as a child，Python 层再管引擎 → basalt.exe → python → engine 三层树，停止必须杀整树（Windows Job Object）。
- 日志：serve/api/logs.py 提供有界 SSE 日志环（after/limit，最多 8 路流）。

### 2.4 发布与更新机制（功能③的依据）

- 节奏：0.7.3(12-10) → 0.8.0(12-15) → 0.9.0(12-18) → 0.10.0(12-19) → 0.11.0(12-23)，13 天 5 版；main 领先 release。
- 资产：basalt-vX.Y.Z-windows-x64.zip（约 106MB；另有 linux/arm64 包）+ release.json + release.json.minisig。
- release.json（schema 1）：{schema, version, tag, commit, min_driver, assets:[{name, platform, size, sha256, cuda_version}]}；min_driver 为驱动主版本（读自 data/min-driver.txt）；格式文档 docs/release-manifest.md。
- 验签：公钥钉死在文档与验签程序中：RWRhA2IaIZdjqpYwsI09d0kn79OedZqql6BE0BIpxuM49IRvLdET+a65；官方命令 minisign -Vm release.json -P <key>；官方推荐顺序：先验签、再逐包核 SHA-256；无签名的 v* tag 发不出来（CI 强制）。换钥随新版本发布 → 面板将公钥做版本化常量。
- changelog：仓库内 docs/changelog/X.Y.Z.md，CI 强制骨架（tools/check_changelog.py）：标题、Summary 行 ≤280 字符（= GitHub Release body 首段与 Discord 公告）、Highlights 3-6 条、## Upgrading（永不为空，逐条列出自上一版移除的全部 flag）、Contributors。0.11.0 样本：No flag or config key is removed. + 新增 flag 清单 + 默认值变更。
- 破坏性变更：patch 版可改名/移除 flag，无 shims，移除即破坏配置（0.8.0 实删 --kv q4_0、--kv-pool off、--pool-affinity pcores）。
- 模型包格式独立演进：.basalt v2（单文件）/ v3（分卷）；v1→v2 有迁移工具；引擎升级不必然要求重下权重。
- 版本信号：本地 basalt --version（版本+commit）；上游 tag vX.Y.Z；CMakeLists project(basalt VERSION 0.11.0)。
- stable-only 实现：GitHub API GET /repos/jesdga95/basalt/releases/latest 天然返回最新非 draft 非 prerelease。

## 3. Windows 平台约束（取证：docs/platforms.md + Windows limitations 节）

| 约束 | 事实与对策 |
|------|-----------|
| 系统 | Windows 10 1903+ x64（AVX2） |
| 驱动 | R580 分支+（x64 包用 CUDA 13.0.2 构建；NVIDIA 自 13.0 起不发布 Windows 最低值 → 用现行驱动） |
| cuBLAS 13 | 需 cublas64_13.dll + cublasLt64_13.dll 可被加载（NVIDIA redist zip 下载） |
| VC++ 运行库 | v0.9.0+ 压缩包需 VC++ v14 Redistributable；缺失时连 basalt.exe doctor 都 0xC0000135 静默退出 → 面板首启显式预检 |
| commit charge | 专家放 RAM 的模型吃 commit（RAM+页面文件）；doctor 有 Windows 专属 commit 检查 → 纳入启动前置 |
| 大页权限 | Lock pages in memory（Administrators）缺失 → 引擎降级 4KiB 页并在启动时说明 → 面板提示项 |
| TDR | 接显示器的 GPU 可能触发驱动超时 → 抬注册表 HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers 下 TdrDelay（提示项） |
| 输出可复现 | 驱动桌面的卡 VRAM 启动间漂移 → greedy 输出可能不同；要可复现 pin expert-cache + 抬 vram-reserve-mib（配置模板预置） |
| 功能差异 | idle-sleep、model-cache-mib 仅 Linux → Windows 版配置 UI 置灰注明 |
| 上游质量覆盖 | CI 无 GPU 卡、质量未在 Windows 实测、问题以 windows 标签上报 → Windows 路径回归风险偏高，更新前预检价值更大 |

## 4. 技术栈（Python，已确认）

| 层 | 选型 | 说明 |
|----|------|------|
| UI | PySide6（Qt 6） | QSystemTrayIcon 托盘、Qt Widgets 表单、QScintilla JSON 编辑；LGPL 对单机内部工具无合规问题 |
| 配置解析 | tomllib（标准库 ≥3.11）+ jsonschema | 读 flags.toml、校验 basalt_config.schema.json |
| 验签 | py-minisign（PyPI 已核实，纯 Python） | 配钉死公钥验 release.json.minisig |
| HTTP | 标准库 urllib（检测链路）/ 下载环节按需引入 httpx | 检测零外部依赖，可在非 Windows 环境单测 |
| 打包 | PyInstaller / Nuitka 单 exe | 开机自启走注册表 Run 项 / 启动文件夹 |
| 上游红利 | basalt 的 serve/、tools/check_changelog.py、tools/release_manifest.py 均为 Python | changelog/清单解析逻辑可直接参考复用 |

## 5. 架构设计

### 5.1 目录布局（根治官方「用户数据混住安装目录」）

官方惯例把 basalt_config.json 放在安装包目录（bin/、serve/、pyproject.toml、uv.lock 旁），升级覆盖安装目录会威胁用户数据。面板改为：

```
D:\Basalt\
├── versions\v0.10.0\ … v0.11.0\   多版本并存；升级=新增目录；回滚=切回旧目录
├── config\basalt_config.json      集中管理，以绝对路径传 --config，升级不动它
├── models\                        权重包，独立
├── data\                          面板设置：上次检测日期、下载缓存、安装历史
└── api-key.txt                    经 --api-key-file 注入，UI 掩码
```

### 5.2 模块划分

```
basalt_launcher/
├── core/        paths（目录布局）、settings（面板设置含 last-check-date）
├── supervisor/  进程监管：Windows Job Object 树管理、状态机、自重启策略（区分退出码 78）
├── config/      metadata（flags.toml+schema 元数据）、editor（读写+config check 调用）、drift（漂移检测）
├── updater/     releases（每日检测）、changelog（Upgrading 解析+flags diff）、download（验签下载）、install（并行安装+回滚）
└── ui/          tray、main_window、config_form、update_panel
```

### 5.3 启停状态机

stopped → 预检（doctor --json + config check --json + VC++/cuBLAS 显式探测）→ starting → loading（轮询 /health 至 loaded:true）→ running → stopping（Job Object 树杀：优雅→超时→强杀，超时参数 M0 实测）。

自重启：退出码 78 → 不重试、提示修配置；其他失败 → 退避重试（与 basalt 内部 15s 重试对齐，避免打架）。

## 6. 三大功能设计

### 6.1 启动/停止

- 预检清单：driver ≥ R580、cuBLAS DLL、VC++ redist、commit charge、端口占用、模型文件存在性、大页权限提示。
- 启动命令：bin\basalt.exe serve --config <绝对路径>（api-key 经 --api-key-file）；控制台窗口形态 M0 定。
- 开机自启：面板自启 + 按用户策略决定是否自动拉起 basalt。

### 6.2 启动参数配置

- 双层 UI：flags.toml + schema 驱动的表单（按模型条件化枚举，如 kv；Linux-only 项置灰）+ JSON 专家编辑器（实时校验）。
- 保存闭环：编辑 → config check --json → 失败阻断并定位 → 写 config\ + 面板版本历史 → 一键重启生效 → doctor 复检。
- 漂移检测：记录启动命令行 + 配置哈希，文件被外部修改即提示（与上游黄箭头同语义）。

### 6.3 更新（检测 → 通知 → 自动下载 → 手动安装）

- 触发：面板设置持久化 last-check-date；开启面板时若 ≠ 今天 → 检测；另留手动检测按钮。
- 数据源：releases/latest（stable-only）→ tag 对比本地 basalt --version。
- 通知内容：Release body 首段 Summary + docs/changelog/X.Y.Z.md 的 ## Upgrading 节 + flags diff 预检（已装版 vs 新版 flags.toml，命中「配置在用但已移除/改名」红色告警）。
- 自动下载：选 windows-x64 包 → 后台下载（进度/续传）→ 先 minisig 验签、再 SHA-256、再 min_driver 比对 → 存 data\updates\。
- 手动安装（一键）：解压到 versions\vNew\ → 新版二进制 config check + doctor → 通过则切换并重启 → /health 确认 → 失败自动回滚旧版；旧版目录保留。

## 7. 风险与 M0 验证清单

1. 进程树停止语义：basalt.exe → python → engine 的树杀行为、显存释放、优雅信号（Windows 无 SIGTERM 语义）——需 Blackwell 卡 Windows 机器实测，定「优雅→超时→强杀」参数。
2. 0xC0000135 缺运行库静默失败：设计显式预检（VC++ redist 注册表项 / cuBLAS DLL 存在性）。
3. py-minisign 在目标 Python 版本的可用性（PyPI 包名已核实；版本维护状态待实测）→ 备选：移植纯 Python Ed25519 验签或调 minisign.exe。
4. GitHub API 限速（未认证 60 次/小时/IP）→ 每日一次检测足够；下载走 release 资产 URL，不占 API。
5. 上游迭代快 → 元数据全部从「已装发布树 / 上游仓库」解析，不手工拷贝；面板钉住适配的 basalt 版本范围。
6. 大包（约 106MB）加载数分钟 → 安装窗口的用户体验（进度、可取消、回滚）。

## 8. 里程碑与工作量（1 名全栈）

| 里程碑 | 内容 | 周期 |
|--------|------|------|
| M0 | 验证清单 1-3 实测（需 Windows + Blackwell 环境） | ~1 周 |
| M1 MVP | 托盘常驻 + 启停闭环 + 配置编辑闭环 + 每日检测通知 + 自动下载验签 | 2-3 周 |
| M2 | 一键安装 + 回滚 + flags diff 预检 + 漂移检测 + 面板自更新 | 1.5-2.5 周 |
| 合计 | | 4.5-6.5 周 |

注：本开发机为 Linux，可完成编码与纯逻辑单测；M0 实测项需 Master 提供 Windows + Blackwell 机器。

## 9. 实施顺序（开工后）

1. 仓库骨架：pyproject、包结构、core/paths、core/settings（本次已落地）。
2. updater/releases.py + changelog 解析 + 单测（纯逻辑，Linux 可验）（本次启动）。
3. supervisor 状态机 + Job Object（Windows API via ctypes）。
4. config metadata / editor / drift。
5. ui：tray → main_window → config_form → update_panel。
6. download / install 管线 + 回滚。
7. 打包（PyInstaller）+ 开机自启。

## 附：证据来源

- GitHub API：repos/jesdga95/basalt（元数据、releases、contents）。
- raw 文档：README.md、docs/console.md、docs/configuration/index.md、docs/running.md、docs/api.md、docs/install.md、docs/platforms.md、docs/changelog/index.md、docs/changelog/0.8.0.md、docs/changelog/0.11.0.md、docs/basalt-file-changelog.md、docs/release-manifest.md、data/flags.toml（头部）、tools/release_manifest.py、pyproject.toml、CMakeLists.txt。
- 取证时间：2026-12-28 ~ 12-29（main 分支）。
