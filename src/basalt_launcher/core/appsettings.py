"""
面板自身的应用设置（与 basalt 的目录布局分开存放）：安装根目录、退出策略等。
The panel settings (kept apart from the basalt layout): install root, quit policy.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def settings_path() -> Path:
    """
    设置文件位置：Windows 用 %APPDATA%，其余平台用 ~/.config。
    Settings file location: %APPDATA% on Windows, ~/.config elsewhere.
    """
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "basalt-launcher" / "settings.json"


DEFAULTS: dict[str, Any] = {
    "root_dir": None,        # 安装树根目录，例如 D:\Basalt。Install tree root.
    "stop_on_exit": False,   # 退出面板时是否顺带停止 basalt。Stop basalt on quit.
    "startup_timeout_sec": 120,
    "poll_interval_sec": 2,
    "theme": "dark",         # 界面主题：dark / light。UI theme.
}


class AppSettings:
    """
    settings.json 的读写；未知键原样保留。Read/write settings.json; unknown keys kept.
    """

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else settings_path()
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
