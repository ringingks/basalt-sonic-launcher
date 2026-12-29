"""入口：python -m basalt_launcher → 托盘应用（PySide6 惰性导入）。
Entry: python -m basalt_launcher launches the tray app (PySide6 imported lazily).

--selftest：不启动 Qt 的自检（导入、内置数据、schema、目录布局、Qt 可用性），
用于诊断与冻结构建验证；--windowed 打包下 stdout 可能为 None，结果同时镜像到日志文件。
--selftest: Qt-free self-check (imports, bundled data, schema, layout, Qt
availability) for diagnostics and frozen-build verification; mirrors results
to a log file when stdout is unavailable (windowed builds).
"""

from __future__ import annotations

import sys
from pathlib import Path


def _say(line: str, log_file: Path | None = None) -> None:
    """打印一行；--windowed 下 stdout 可能为 None，则只写日志文件。
    Print one line; fall back to the log file when stdout is None (windowed)."""
    if sys.stdout is not None:
        try:
            print(line)
            sys.stdout.flush()
        except Exception:
            # 旧版 Windows 控制台代码页可能无法编码中文：自检不应因此失败。
            # Legacy Windows consoles may not encode CJK text; selftest must not fail.
            try:
                enc = getattr(sys.stdout, "encoding", None) or "utf-8"
                print(line.encode(enc, errors="replace").decode(enc, errors="replace"))
                sys.stdout.flush()
            except Exception:
                pass
    if log_file is not None:
        try:
            with open(log_file, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def selftest() -> int:
    """无 Qt 自检：逐项检查并报告；Qt 缺失只提示不算失败。
    Qt-free self-check with per-item reporting; missing Qt is reported, not fatal."""
    from basalt_launcher.core.paths import package_data_dir

    log_file: Path | None = None
    try:
        from basalt_launcher.core import AppSettings
        log_file = AppSettings().path.parent / "selftest.log"
    except Exception:
        pass
    if log_file is not None:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            log_file = None

    failures: list[str] = []

    def check(name: str, fn) -> None:
        try:
            detail = fn()
            _say(f"[ OK ] {name}" + (f" — {detail}" if detail else ""), log_file)
        except Exception as exc:  # 自检要报告一切，不放行 / selftest reports everything
            failures.append(name)
            _say(f"[FAIL] {name} — {type(exc).__name__}: {exc}", log_file)

    import basalt_launcher
    check("version", lambda: basalt_launcher.__version__)

    def _imports():
        import basalt_launcher.config  # noqa: F401
        import basalt_launcher.core  # noqa: F401
        import basalt_launcher.supervisor  # noqa: F401
        import basalt_launcher.updater  # noqa: F401
        return "config/core/supervisor/updater 导入正常"
    check("core module imports", _imports)

    def _flags():
        from basalt_launcher.config import FlagIndex
        idx = FlagIndex.bundled()
        total = sum(len(v) for v in idx.sections.values())
        if total == 0:
            raise RuntimeError("bundled flags.toml 为空 / bundled flags.toml is empty")
        return f"{total} 个 flag，段：{sorted(idx.sections)}"
    check("bundled flags.toml", _flags)

    def _schema():
        import json
        schema = json.loads((package_data_dir() / "basalt_config.schema.json").read_text(encoding="utf-8"))
        if "properties" not in schema:
            raise RuntimeError("schema 缺少 properties / schema has no properties")
        return "schema JSON 可解析"
    check("bundled schema", _schema)

    def _layout():
        import tempfile
        from basalt_launcher.core import AppState, AppSettings, BasaltLayout
        from basalt_launcher.config import ConfigStore
        with tempfile.TemporaryDirectory() as td:
            layout = BasaltLayout.standard(Path(td) / "install")
            for d in (layout.root, layout.versions, layout.config_dir,
                      layout.data_dir, layout.updates_dir, layout.models_dir):
                d.mkdir(parents=True, exist_ok=True)
            store = ConfigStore(layout, AppState(layout.data_dir / "state.json"))
            cfg = store.ensure_exists()  # 不存在时落默认配置 / creates default when missing
            ver = cfg.get("version")
            if ver != 2:
                raise RuntimeError(f"默认配置 version 异常：{ver}")
            spath = layout.config_dir / "settings.json"
            s = AppSettings(spath)
            s.set("poll_interval_sec", 3)
            s.save()
            if AppSettings(spath).get("poll_interval_sec") != 3:
                raise RuntimeError("设置往返失败 / settings round-trip failed")
            return "布局可写、默认配置与设置往返正常"
    check("layout + default config + settings", _layout)

    def _qt():
        try:
            from PySide6 import QtWidgets  # noqa: F401
            import PySide6
            return f"可用（{PySide6.__version__}）"
        except ImportError as exc:
            return f"不可用（无头环境属正常）：{exc}"
    check("PySide6 Qt（仅报告）", _qt)

    if failures:
        _say(f"selftest 失败 {len(failures)} 项：{failures}", log_file)
        return 1
    _say("selftest 全部通过 / all checks passed", log_file)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return selftest()
    try:
        # 绝对导入：PyInstaller 把入口脚本当顶层 __main__ 运行，相对导入会失败。
        # Absolute import: PyInstaller runs the entry script as top-level __main__.
        from basalt_launcher.ui.app import run
    except ImportError as exc:
        print("basalt-launcher 需要 PySide6：pip install -e . / PySide6 is required", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 1
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
