# Basalt Launcher

Basalt 本地推理引擎的 Windows 桌面运行管理面板：进程启停 / 启动参数配置 / 更新检测与安装。
Windows desktop management panel for the Basalt local LLM inference engine: process supervision / launch-parameter configuration / update detection & install.

- 可行性报告与实施方案：[docs/feasibility-report.md](docs/feasibility-report.md)
- 技术栈：Python >= 3.11 + PySide6 + tomllib + jsonschema + py-minisign
- 目标平台：Windows x64（纯逻辑模块跨平台，可在任意环境单测）

## 开发

```bash
python3 -m unittest discover -s tests -v   # 纯逻辑单测（无需 GPU / Windows / 第三方依赖）
```

模块划分与实施顺序见可行性报告第 5.2 / 9 节。

