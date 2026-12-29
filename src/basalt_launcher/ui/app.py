"""ui.app：应用入口——目录准备、核心组件接线、托盘与每日更新检测。
ui.app: application entry - directory setup, core wiring, tray, daily update check.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .. import __version__
from ..config import ConfigStore, FlagIndex
from ..core import AppSettings, AppState, BasaltLayout, LogRing, setup_logging
from ..supervisor import BasaltController
from ..updater.schedule import UpdateSchedule
from .windows import CoreBridge, MainWindow


def _app_icon() -> QIcon:
    """运行时绘制托盘/窗口图标，避免冻结包依赖外部 SVG 插件。
    Draw the tray/window icon at runtime; avoids an external SVG plugin in frozen builds."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2b6cb0"))
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    painter.setPen(QColor("#ffffff"))
    font = QFont()
    font.setPixelSize(40)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(QRect(0, 0, 64, 64), Qt.AlignmentFlag.AlignCenter, "B")
    painter.end()
    return QIcon(pixmap)


def default_root(settings: AppSettings) -> Path:
    """
    安装根目录：设置优先，否则 Windows 用 %LOCALAPPDATA%/basalt，其余 ~/.basalt。
    Install root: settings first; else %LOCALAPPDATA%/basalt on Windows, ~/.basalt elsewhere.
    """
    configured = settings.get("root_dir")
    if configured:
        return Path(str(configured))
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        return base / "basalt"
    return Path.home() / ".basalt"


def run() -> int:
    """
    启动托盘应用；返回 QApplication 的退出码。
    Launch the tray app; return the QApplication exit code.
    """
    app = QApplication(sys.argv)
    app.setApplicationName("basalt-launcher")
    app.setApplicationVersion(__version__)
    icon = _app_icon()
    app.setWindowIcon(icon)

    # 单实例：已有实例在监听则直接退出（避免双托盘与端口争用）。
    # Single instance: exit when another instance already listens.
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    lock = QLocalServer()
    lock_name = "basalt-launcher-" + user
    if not lock.listen(lock_name):
        print("basalt-launcher 已在运行 / already running", file=sys.stderr)
        return 0
    app.aboutToQuit.connect(lambda: QLocalServer.removeServer(lock_name))
    # 托盘常驻：关掉窗口不退出进程（退出策略见设置面板）。
    # Tray-resident: closing the window does not quit (quit policy in settings).
    app.setQuitOnLastWindowClosed(False)

    settings = AppSettings()
    root = default_root(settings)
    layout = BasaltLayout.standard(root)
    for directory in (layout.root, layout.versions, layout.config_dir,
                      layout.models_dir, layout.data_dir, layout.updates_dir):
        directory.mkdir(parents=True, exist_ok=True)

    ring = LogRing()
    setup_logging(ring)
    app_state = AppState(layout.data_dir / "state.json")
    index = FlagIndex.load(layout, app_state.get("installed_tag"))
    store = ConfigStore(layout, app_state, index)
    try:
        # 首次运行落一份默认配置，避免启停与首装因配置文件缺失直接失败。
        # Create a default config on first run so start/install don't fail on a missing file.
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
                        bridge, schedule)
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
