"""
面板自身的应用设置（与 basalt 的目录布局分开存放）：安装根目录、退出策略等。
The panel settings (kept apart from the basalt layout): install root, quit policy.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any


def portable_base() -> Path | None:
    """
    便携主目录：冻结包取 exe 所在目录，开发运行取仓库根；无法判定时返回 None。
    Portable main dir: exe dir when frozen, repo root in dev; None when undeterminable.
    """
    try:
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).resolve().parent
        else:
            # src/basalt_launcher/core/appsettings.py -> repo root
            base = Path(__file__).resolve().parents[3]
    except OSError:
        return None
    return base if base.is_dir() else None


def _writable(base: Path) -> bool:
    """
    可写探测：建删一个探针文件。
    Writability probe: create then remove a probe file.
    """
    try:
        base.mkdir(parents=True, exist_ok=True)
        probe = base / ".write-probe"
        with open(probe, "w", encoding="utf-8"):
            pass
        probe.unlink()
        return True
    except OSError:
        return False


def legacy_settings_path() -> Path:
    """
    旧位置（Windows %APPDATA%、其余 ~/.config），仅作迁移来源。
    Legacy location, kept only as migration source.
    """
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "basalt-launcher" / "settings.json"


def settings_path() -> Path:
    """
    设置文件位置：优先便携主目录；不可写时退回旧位置。
    Settings file: portable main dir first; legacy dir only when not writable.
    """
    base = portable_base()
    if base is not None and _writable(base):
        return base / "settings.json"
    return legacy_settings_path()


def migrate_legacy_settings(new_path: Path) -> bool:
    """
    把旧 settings.json 迁到新位置并清理旧文件（目录空则删）；失败不抛。
    Migrate legacy settings.json to the new path and clean up; never raises.
    """
    legacy = legacy_settings_path()
    if legacy == new_path or not legacy.exists() or new_path.exists():
        return False
    try:
        new_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy, new_path)
    except OSError:
        return False
    try:
        legacy.unlink()
        legacy.parent.rmdir()
    except OSError:
        pass  # 清理失败则保留旧文件，不影响新位置 / keep legacy on cleanup failure
    return True


DEFAULTS: dict[str, Any] = {
    "root_dir": None,        # 安装树根目录，例如 D:\Basalt。Install tree root.
    "stop_on_exit": False,   # 退出面板时是否顺带停止 basalt。Stop basalt on quit.
    "startup_timeout_sec": 120,
    "poll_interval_sec": 2,
    "engine_poll_interval_sec": 3,
    "theme": "dark",         # 界面主题：dark / light。UI theme.
}


class AppSettings:
    """
    settings.json 的读写；未知键原样保留。Read/write settings.json; unknown keys kept.
    """

    def __init__(self, path: Path | None = None):
        if path is None:
            self.path = settings_path()
            # 首次以便携路径启动时迁移旧设置 / migrate legacy settings on first portable start
            migrate_legacy_settings(self.path)
        else:
            self.path = Path(path)
        self._data: dict[str, Any] = dict(DEFAULTS)
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self._data.update(loaded)
        except (ValueError, OSError):
            pass

    def get(self, key: str) -> Any:
        return self._data.get(key, DEFAULTS.get(key))

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)
