"""
ui.app：应用入口——目录准备、核心组件接线、托盘、主题与每日更新检测。
ui.app: application entry - directory setup, core wiring, tray, theme, daily update check.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont, QFontDatabase, QIcon
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QMenu, QMessageBox, QSystemTrayIcon,
)

from .. import __version__
from ..config import ConfigStore, FlagIndex
from ..core import (
    AppSettings, AppState, BasaltLayout, LogRing, RootError,
    ensure_writable_dir, legacy_default_root, portable_default_root, setup_logging,
)
from ..core.rootdir import default_root as resolve_default_root, has_basalt_layout, root_kind
from ..supervisor import BasaltController
from ..updater.schedule import UpdateSchedule
from .theme import app_icon, apply_theme
from .windows import CoreBridge, MainWindow


def _app_icon() -> QIcon:
    """运行时绘制的托盘/窗口图标（紫色圆角 B）。
    Runtime-drawn tray/window icon (purple rounded B)."""
    return app_icon()


def default_root(settings: AppSettings) -> Path:
    """
    安装根目录：设置优先，否则用启动器同级的 basalt 目录。
    Install root: settings first, otherwise ./basalt beside the launcher.
    """
    return resolve_default_root(settings)


def _set_app_font(app: QApplication) -> None:
    """挑一个本机存在的 UI 字体；QSS 只负责字号/颜色。
    Pick an installed UI font; QSS only handles size/colour."""
    try:
        families = set(QFontDatabase.families())
    except Exception:  # noqa: BLE001 - 字体探测失败就用 Qt 默认
        families = set()
    for family in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI",
                   "Noto Sans CJK SC", "Noto Sans SC", "WenQuanYi Micro Hei",
                   "DejaVu Sans"):
        if family in families:
            font = QFont(family)
            font.setPointSize(9)
            app.setFont(font)
            return


def choose_initial_root(settings: AppSettings) -> Path:
    """
    首次启动：root_dir 未设置时让用户选目录，默认是启动器同级的 basalt 目录；
    取消则使用默认。若启动器目录不可写，退回旧的 %LOCALAPPDATA%/basalt；
    若旧默认目录已有数据而新默认目录没有，先询问是否继续使用旧目录。
    First run: prompt for the data directory (default ./basalt beside the
    launcher; cancel uses the default). Falls back to the legacy %LOCALAPPDATA%
    root when the launcher dir is not writable, and preserves existing legacy
    data after asking the user.
    """
    configured = settings.get("root_dir")
    if configured:
        return Path(str(configured)).expanduser()

    default = portable_default_root()
    fallback_note = ""
    try:
        ensure_writable_dir(default)
    except RootError as exc:
        fallback = legacy_default_root()
        try:
            ensure_writable_dir(fallback)
        except RootError:
            fallback = Path.home() / "basalt"
            ensure_writable_dir(fallback)
        default = fallback
        fallback_note = (
            "启动器所在目录不可写，默认数据目录改用：\n" + str(default)
            + "\n\n" + str(exc)
        )

    legacy = legacy_default_root()
    if (default != legacy and has_basalt_layout(legacy)
            and not has_basalt_layout(default)):
        answer = QMessageBox.question(
            None, "发现已有数据 / Existing data found",
            "检测到旧版默认目录里已有 basalt 数据：\n\n" + str(legacy)
            + "\n\n继续使用这个旧目录吗？\n"
            + "「是」使用旧目录；\n「否」重新选择目录（默认 " + str(default) + "）。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            settings.set("root_dir", str(legacy))
            return legacy

    if fallback_note:
        QMessageBox.information(None, "默认目录不可用 / Default directory unavailable", fallback_note)

    while True:
        chosen = QFileDialog.getExistingDirectory(
            None, "选择 basalt 数据目录 / Choose basalt data directory", str(default)
        )
        target = Path(chosen) if chosen else default
        if chosen and root_kind(target) == "nonempty":
            QMessageBox.warning(
                None, "目录不可用 / Directory not usable",
                "该目录非空，且不包含 basalt 数据（versions/config/data）。\n"
                + "请选择空目录或已有的 basalt 数据目录。\n\n" + str(target),
            )
            continue
        try:
            ensure_writable_dir(target)
        except RootError as exc:
            QMessageBox.warning(None, "目录不可写 / Directory not writable", str(exc))
            continue
        settings.set("root_dir", str(target))
        return target


def _relaunch_launcher(app: QApplication) -> None:
    """释放单实例锁前先拉起新进程（新进程带重试标记），随后退出当前进程。
    Spawn a new instance (with a lock-retry flag) before quitting the current one."""
    env = dict(os.environ)
    env["BASALT_LAUNCHER_RELAUNCH"] = "1"
    if getattr(sys, "frozen", False):
        program = sys.executable
        args: list[str] = []
        cwd = Path(sys.executable).resolve().parent
    else:
        program = sys.executable
        args = ["-m", "basalt_launcher"]
        cwd = Path.cwd()
        src_dir = str(Path(__file__).resolve().parents[2])
        old_path = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = src_dir + (os.pathsep + old_path if old_path else "")
    kwargs: dict = {
        "cwd": str(cwd), "env": env, "close_fds": True,
        "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([program] + args, **kwargs)
    except OSError as exc:
        QMessageBox.warning(
            None, "无法自动重启 / cannot relaunch",
            "设置已经保存，请手动关闭并重新打开启动器。\n\n" + str(exc),
        )
        return
    app.quit()


def run() -> int:
    """
    启动托盘应用；返回 QApplication 的退出码。
    Launch the tray app; return the QApplication exit code.
    """
    app = QApplication(sys.argv)
    app.setApplicationName("basalt-launcher")
    app.setApplicationVersion(__version__)
    try:
        app.setStyle("Fusion")
    except Exception:  # noqa: BLE001 - 某些平台无 Fusion
        pass
    _set_app_font(app)

    settings = AppSettings()
    apply_theme(app, str(settings.get("theme") or "dark"))
    icon = _app_icon()
    app.setWindowIcon(icon)

    # 单实例双保险：文件级互斥锁（QLocalServer 管道在个别环境会失效）。
    # Single-instance belt-and-braces: file mutex (QLocalServer can fail).
    from basalt_launcher.core.single_instance import SingleInstanceLock
    from basalt_launcher.core.single_instance import default_lock_path
    # 锁放机器级全局路径：换解压目录不再绕过互斥 / machine-global: different extract dirs collide
    file_lock = SingleInstanceLock(default_lock_path())
    if not file_lock.acquire():
        QMessageBox.warning(
            None, "启动器已在运行 / already running",
            "检测到另一个 basalt-launcher 实例正在运行，本窗口即将退出。 / "
            "Another basalt-launcher instance is running; this window will exit.",
        )
        return 0
    app.aboutToQuit.connect(file_lock.release)

    # 单实例：已有实例在监听则直接退出（避免双托盘与端口争用）。
    # 目录切换后的自动重启会带重试标记，等旧进程释放锁。
    # Single instance: exit when another instance already listens; a relaunch
    # retries briefly so the old process can release the lock.
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    lock = QLocalServer()
    lock_name = "basalt-launcher-" + user
    relaunching = os.environ.pop("BASALT_LAUNCHER_RELAUNCH", "") == "1"
    attempts = 80 if relaunching else 1
    for attempt in range(attempts):
        if lock.listen(lock_name):
            break
        if attempt == attempts - 1:
            # 冻结包 windowed 模式丢 stderr：必须弹窗，否则用户毫无感知。
            # Windowed frozen builds discard stderr: a dialog is mandatory.
            print("basalt-launcher 已在运行 / already running", file=sys.stderr)
            QMessageBox.warning(
                None, "启动器已在运行 / already running",
                "检测到另一个 basalt-launcher 实例正在监听，本窗口即将退出。 / "
                "Another basalt-launcher instance is listening; this window will exit.",
            )
            return 0
        time.sleep(0.1)
    app.aboutToQuit.connect(lambda: QLocalServer.removeServer(lock_name))
    # 托盘常驻：关掉窗口不退出进程（退出策略见设置面板）。
    # Tray-resident: closing the window does not quit (quit policy in settings).
    app.setQuitOnLastWindowClosed(False)

    root = choose_initial_root(settings)
    layout = BasaltLayout.standard(root)
    try:
        for directory in (layout.root, layout.versions, layout.config_dir,
                          layout.models_dir, layout.data_dir, layout.updates_dir):
            directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        QMessageBox.critical(
            None, "无法创建数据目录 / Cannot create data directory",
            "无法使用目录：\n" + str(root) + "\n\n" + str(exc)
            + "\n\n请在“设置”中换一个可写目录（或删除 settings.json 重新选择）。",
        )
        return 1

    ring = LogRing()
    setup_logging(ring)
    app_state = AppState(layout.data_dir / "state.json")
    index = FlagIndex.load(layout, app_state.get("installed_tag"))
    store = ConfigStore(layout, app_state, index)
    try:
        # 首次运行落一份默认配置，避免启停与首装因配置文件缺失直接失败。
        # Create a default config on first run so start/install do not fail on a missing file.
        store.ensure_exists()
    except Exception as exc:  # noqa: BLE001 - UI 会显示具体错误；不让启动崩溃
        print("配置初始化失败 / config init failed:", exc, file=sys.stderr)
    schedule = UpdateSchedule(app_state)

    bridge = CoreBridge()
    ctrl = BasaltController(
        layout, app_state,
        poll_interval=float(settings.get("poll_interval_sec") or 2),
        startup_timeout=float(settings.get("startup_timeout_sec") or 120),
        on_event=bridge.event.emit,
    )

    window = MainWindow(layout, store, index, ctrl, app_state, settings, ring,
                        bridge, schedule,
                        on_restart=lambda: _relaunch_launcher(app))
    window.setWindowIcon(icon)
    window.show()

    tray_menu = QMenu()
    act_show = tray_menu.addAction("显示主窗口 / Show window")
    act_show.triggered.connect(lambda: (window.show(), window.raise_()))
    tray_menu.addSeparator()
    act_quit = tray_menu.addAction("退出 / Quit")

    def do_quit() -> None:
        if settings.get("stop_on_exit") and ctrl.state.value in ("starting", "running"):
            ctrl.stop()
        app.quit()

    act_quit.triggered.connect(do_quit)

    tray = QSystemTrayIcon(app)
    tray.setIcon(icon)
    tray.setToolTip("Basalt Launcher " + __version__)
    tray.setContextMenu(tray_menu)
    tray.activated.connect(lambda reason: window.show() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()

    # 每日首次启动自动检测更新（失败不记日期，下次启动重试）。
    # Auto-check on first launch each day; failures retry on the next launch.
    if schedule.is_due():
        QTimer.singleShot(1500, window.update_panel.check_now)

    return app.exec()
