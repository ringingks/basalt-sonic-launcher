# Windows 打包脚本：在 Windows + Python 3.12 环境执行。
# Build script: run on Windows with Python 3.12 in the venv.
# 用法: .\tools\build-windows.ps1
# 离线模式: 把 wheels 目录放到本脚本旁（或传 -WheelsDir 路径），自动改用 --no-index 本地安装。
# Offline mode: place a wheels dir next to this script (or pass -WheelsDir) to install locally.
param([string]$WheelsDir = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot\..
if (-not (Test-Path .venv)) { python -m venv .venv }
$offlineArgs = @()
$wheels = if ($WheelsDir) { $WheelsDir } elseif (Test-Path "$PSScriptRoot\wheels") { "$PSScriptRoot\wheels" } else { "" }
if ($wheels -and (Test-Path $wheels)) {
  $offlineArgs = @("--no-index", "--find-links", $wheels)
  Write-Host "检测到本地 wheels，离线安装 / offline wheels detected: $wheels"
}
.\.venv\Scripts\python.exe -m pip install @offlineArgs -e . pyinstaller
.\.venv\Scripts\pyinstaller --noconfirm --windowed --name basalt-launcher
  --collect-all PySide6
  --add-data "src/basalt_launcher/data;basalt_launcher/data"
  src\basalt_launcher\__main__.py
Write-Host "dist/basalt-launcher/ 生成完毕 / build done"
