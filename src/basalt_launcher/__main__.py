"""入口：python -m basalt_launcher → 托盘应用（PySide6 惰性导入）。
Entry: python -m basalt_launcher launches the tray app (PySide6 imported lazily)."""

from __future__ import annotations

import sys


def main() -> int:
    try:
        from .ui.app import run
    except ImportError as exc:
        print("basalt-launcher 需要 PySide6：pip install -e . / PySide6 is required", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 1
    return run()


if __name__ == "__main__":
    raise SystemExit(main())

