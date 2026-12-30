"""
core：目录布局、应用状态、应用设置、日志环。
core: directory layout, app state, app settings, log ring.
"""

from .appsettings import AppSettings
from .appstate import AppState
from .logging import LogLine, LogRing, setup_logging
from .paths import BasaltLayout
from .rootdir import (
    RootError, RootSwitchCancelled, copy_root_data, default_root,
    ensure_writable_dir, legacy_default_root, portable_default_root,
    root_kind, validate_root_target,
)

__all__ = [
    "AppSettings", "AppState", "LogLine", "LogRing", "setup_logging", "BasaltLayout",
    "RootError", "RootSwitchCancelled", "copy_root_data", "default_root",
    "ensure_writable_dir", "legacy_default_root", "portable_default_root",
    "root_kind", "validate_root_target",
]
