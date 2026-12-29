# -*- mode: python ; coding: utf-8 -*-
# Basalt Launcher Windows 打包 spec：只收集应用实际用到的 Qt 模块（Core/Gui/Widgets/Network），
# 由 PyInstaller 的 PySide6 hooks 自动带上对应 DLL 与平台插件。
# Lean spec: only Core/Gui/Widgets/Network are used; PyInstaller's PySide6 hooks add Qt DLLs/plugins.

datas = [('src/basalt_launcher/data', 'basalt_launcher/data')]
hiddenimports = ['PySide6.QtNetwork']

a = Analysis(
    ['src/basalt_launcher/__main__.py'],
    pathex=['src'],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='basalt-launcher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='basalt-launcher',
)
