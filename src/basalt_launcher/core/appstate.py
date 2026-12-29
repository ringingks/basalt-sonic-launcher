"""
面板级 JSON 状态：安装版本标记、更新检查日期、配置哈希等，单文件整体读写。
Panel-level JSON state: installed-version marker, update-check date, config hashes;
one file, read/written as a whole.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any


class AppState:
    """
    data/state.json 的轻量封装；损坏时把旧文件挪开并从空状态继续。
    Thin wrapper over data/state.json; on corruption the old file is kept aside
    and state restarts empty.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self._data = loaded
        except (ValueError, OSError):
            try:
                self.path.replace(self.path.with_suffix(".corrupt.json"))
            except OSError:
                pass

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
        self.save()

    def save(self) -> None:
        with self._lock:
            snapshot = dict(self._data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

