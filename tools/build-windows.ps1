# Windows 打包脚本：在 Windows + Python 3.12 环境执行。
# Build script: run on Windows with Python 3.12 in the venv.
# 用法: .\tools\build-windows.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot\..
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -e . pyinstaller
.\.venv\Scripts\pyinstaller --noconfirm --windowed --name basalt-launcher
  --collect-all PySide6
  --add-data "src/basalt_launcher/data;basalt_launcher/data"
  src\basalt_launcher\__main__.py
Write-Host "dist/basalt-launcher/ 生成完毕 / build done"
