"""
ui.windows：主窗口与各面板——状态 / 配置 / 更新 / 设置 / 日志。
ui.windows: main window and panels - status / config / update / settings / log.
"""

from __future__ import annotations

import json
import sys
import time
import threading
import urllib.request
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIntValidator
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPlainTextEdit, QProgressBar, QProgressDialog, QPushButton,
    QScrollArea, QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from .. import __version__
from ..config import ConfigStore, FlagIndex
from ..core import AppState, BasaltLayout, LogRing, RootError, RootSwitchCancelled
from ..core.webui_stats import fetch_system_state
from .enginepanel import EngineMetricsPanel, UsedBar
from ..core.rootdir import (
    check_disk_space, copy_root_data, ensure_writable_dir, format_bytes,
    portable_default_root, root_kind, validate_root_target,
)
from ..supervisor import BasaltController, ControllerError, ServerState, StateEvent
from ..supervisor.health import health_url, probe
from ..updater.download import download_asset
from ..updater.install import Installer
from ..updater.releases import (
    parse_manifest, parse_version, select_windows_x64, fetch_latest_release,
)
from ..updater.schedule import UpdateSchedule
from ..updater.verify import verify_manifest
from . import theme as ui_theme


class CoreBridge(QObject):
    """
    核心层到 UI 的事件桥：控制器在后台线程发事件，Qt 以队列连接送达主线程。
    Bridges core-layer events to the UI: the controller emits from a background
    thread; Qt delivers via queued connections on the main thread.
    """

    event = Signal(object)


class _Relay(QObject):
    """
    主线程回调中转：worker 的信号经队列连接送到这里（对象亲和主线程），
    再调用普通 Python 回调，避免回调在后台线程里操作界面。
    Main-thread callback relay: worker signals are queued to this main-thread
    object before invoking plain Python callbacks, keeping UI work off workers.
    """

    def __init__(self, on_done, on_fail, on_progress=None):
        super().__init__()
        self._on_done = on_done
        self._on_fail = on_fail
        self._on_progress = on_progress

    def handle_done(self, result) -> None:
        self._on_done(result)

    def handle_fail(self, error: str) -> None:
        self._on_fail(error)

    def handle_progress(self, value: int) -> None:
        if self._on_progress is not None:
            self._on_progress(value)


class _Worker(QObject):
    """
    后台任务包装：fn(worker) 的返回值经 done 外发，异常经 failed 外发。
    Background task wrapper: fn(worker) result goes out via done, errors via failed.
    """

    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            result = self._fn(self)
        except Exception as exc:  # noqa: BLE001 - 任何异常都要回传 UI
            self.failed.emit(str(exc))
            return
        self.done.emit(result)


def run_async(fn: Callable, on_done, on_fail, keep: list, on_progress=None) -> None:
    """
    把 fn 放进 QThread 执行；keep 列表持有线程防止被回收；可选进度回调。
    Run fn on a QThread; keep holds the thread against GC; optional progress hook.
    """
    thread = QThread()
    worker = _Worker(fn)
    relay = _Relay(on_done, on_fail, on_progress)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.done.connect(relay.handle_done)
    worker.failed.connect(relay.handle_fail)
    worker.progress.connect(relay.handle_progress)
    worker.done.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(thread.deleteLater)
    keep.append(thread)
    # 必须同时持有 worker：只保留 QThread 时，Python 侧 worker 会被 GC，
    # thread.started 的槽不会执行（后台动作看起来“没反应”）。
    # Keep the worker alive too: owning only the QThread lets the Python worker
    # be GC'd, so the started slot never runs and background actions silently stall.
    keep.append(worker)
    keep.append(relay)
    thread.start()


def _http_get_bytes(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "basalt-launcher"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _card(title: str = "", subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
    """圆角卡片容器。Rounded card container."""
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    if title:
        label = QLabel(title)
        label.setObjectName("cardTitle")
        layout.addWidget(label)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setObjectName("cardSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)
    return card, layout


def _style_form(form: QFormLayout) -> None:
    """统一表单间距与对齐。Unify form spacing and alignment."""
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(9)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


def _repolish(widget: QWidget) -> None:
    """动态属性改变后重算 QSS。Re-polish QSS after a dynamic property changes."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


# 五档状态色（与 theme.py heroCard QSS 同源同步；渐变见 QSS）。
# Five-tier state palette, kept in sync with the heroCard QSS in theme.py.
STATE_COLORS = {
    ServerState.STOPPED: "#4B5563",
    ServerState.STARTING: "#65A30D",
    ServerState.RUNNING: "#16A34A",
    ServerState.STOPPING: "#AEBB4E",
    ServerState.FAILED: "#EF4444",
}

STATE_DISPLAY = {
    ServerState.STOPPED: "已停止 / Stopped",
    ServerState.STARTING: "启动中 / Starting",
    ServerState.RUNNING: "运行中 / Running",
    ServerState.STOPPING: "正在停止 / Stopping",
    ServerState.FAILED: "异常 / Failed",
}


class StatusPanel(QWidget):
    """
    状态面板：启停控制、健康信息、doctor 与 config check 输出。
    Status panel: start/stop controls, health info, doctor and config-check output.
    """

    def __init__(self, ctrl: BasaltController, layout: BasaltLayout,
                 store: ConfigStore, settings=None, parent: QWidget | None = None):
        super().__init__(parent)
        self._ctrl = ctrl
        self._layout = layout
        self._store = store
        self._settings = settings
        self._threads: list = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        # 状态主卡：颜色随状态变化（QSS 动态属性 state）。
        # Hero status card: colour follows the state via the QSS state property.
        self._hero = QFrame()
        self._hero.setObjectName("heroCard")
        self._hero.setProperty("state", "stopped")
        hero = QVBoxLayout(self._hero)
        hero.setContentsMargins(22, 20, 22, 20)
        hero.setSpacing(6)
        top = QHBoxLayout()
        self._dot = QLabel("●")
        self._dot.setObjectName("heroDot")
        caption = QLabel("BASALT 服务状态 / SERVICE STATUS")
        caption.setObjectName("heroCaption")
        top.addWidget(self._dot)
        top.addWidget(caption)
        top.addStretch(1)
        hero.addLayout(top)
        self._state_label = QLabel("stopped")
        self._state_label.setVisible(False)
        self._metrics: dict = {}
        self._metrics_at: dict = {}
        body = QHBoxLayout()
        body.setSpacing(24)
        left = QVBoxLayout()
        left.setSpacing(6)
        self._state_display = QLabel("已停止 / Stopped")
        self._state_display.setObjectName("heroState")
        left.addWidget(self._state_display)
        self._detail_label = QLabel("")
        self._detail_label.setObjectName("heroDetail")
        self._detail_label.setWordWrap(True)
        left.addWidget(self._detail_label)
        self._health_label = QLabel("")
        self._health_label.setObjectName("heroHealth")
        self._health_label.setWordWrap(True)
        left.addWidget(self._health_label)
        body.addLayout(left)
        body.addStretch(1)
        # 右列：内存/显存全量已用条（空轨=余量） / right column: used bars
        self._bars_wrap = QWidget()
        bars_box = QVBoxLayout(self._bars_wrap)
        bars_box.setContentsMargins(0, 0, 0, 0)
        bars_box.setSpacing(6)
        self._mem_label = QLabel("")
        self._mem_label.setObjectName("heroDetail")
        self._mem_bar = UsedBar()
        self._vram_label = QLabel("")
        self._vram_label.setObjectName("heroDetail")
        self._vram_bar = UsedBar()
        for x in (self._mem_label, self._mem_bar, self._vram_label, self._vram_bar):
            bars_box.addWidget(x)
        self._bars_wrap.setMaximumWidth(300)
        body.addWidget(self._bars_wrap)
        hero.addLayout(body)
        root.addWidget(self._hero)
        # 引擎指标面板（basalt webui 风格） / engine metrics panel
        self._engine = EngineMetricsPanel(ctrl, self._settings)
        root.addWidget(self._engine)

        controls_card, controls_layout = _card(
            "控制 / Controls", "启动、停止与运行检查 / Start, stop and diagnostics"
        )
        self._version_label = QLabel("")
        self._version_label.setObjectName("metaValue")
        controls_layout.addWidget(self._version_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        # 启动与停止合并为单一切换按钮：动作由实际运行态决定。
        # Start and stop merged into one toggle; the action follows real running state.
        self._btn_toggle = QPushButton("启动 / Start")
        self._btn_toggle.setObjectName("primaryButton")
        self._btn_restart = QPushButton("重启 / Restart")
        self._btn_console = QPushButton("打开控制台 / Console")
        buttons.addWidget(self._btn_toggle)
        buttons.addWidget(self._btn_restart)
        buttons.addWidget(self._btn_console)
        buttons.addStretch(1)
        controls_layout.addLayout(buttons)
        self._output_sink: Callable[[str], None] | None = None
        root.addWidget(controls_card)

        self._btn_toggle.clicked.connect(self._toggle_start_stop)
        self._btn_restart.clicked.connect(self._restart)
        self._btn_console.clicked.connect(self._open_console)
        self._probe_cache: tuple = (0.0, False)
        self._probe_busy = False
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self.refresh_health)
        self._timer.start()
        self.refresh_buttons()

    def refresh_buttons(self) -> None:
        state = self._ctrl.state
        self._state_label.setText(state.value)
        self._state_display.setText(STATE_DISPLAY.get(state, state.value))
        self._hero.setProperty("state", state.value)
        _repolish(self._hero)
        running = self._probe_running()
        self._btn_toggle.setText("停止 / Stop" if running else "启动 / Start")
        # 切换按钮常可用：动作由探针决定的实际运行态给出。
        # Toggle stays enabled; the probe decides whether a click stops or starts.
        self._btn_toggle.setEnabled(True)
        # 重启按钮保持常可用：内部先停后启，任何状态下都安全。
        # Restart stays always enabled: it stops then starts, safe in any state.
        self._btn_restart.setEnabled(True)
        if state == ServerState.FAILED:
            self._btn_toggle.setToolTip(
                "当前为 FAILED：可直接重试；建议先看日志与「自检」页 / "
                "state is failed: retry allowed; inspect logs first")
        else:
            self._btn_toggle.setToolTip("")
        self._version_label.setText(
            "当前版本 / installed: " + str(self._ctrl.installed_tag or "无 / none"))
        self.refresh_health()

    def _probe_running(self) -> bool:
        """状态机非 RUNNING 时用健康探针判断 basalt 是否实际在跑，
        让异常退出后启停按钮恢复可操作，而不是锁死。
        Probe health when the state machine says not running, so start/stop
        recover after an unexpected exit instead of locking disabled."""
        if self._ctrl.state in (ServerState.STARTING, ServerState.RUNNING):
            return True
        try:
            snap = probe(health_url(self._ctrl.host, self._ctrl.port), timeout=0.5)
            return bool(getattr(snap, "reachable", False))
        except Exception:  # noqa: BLE001
            return False

    def apply_event(self, event) -> None:
        self._detail_label.setText(str(getattr(event, "detail", "") or ""))
        self.refresh_buttons()

    def _fetch_basalt_state(self) -> dict | None:
        """拉取 basalt api/state/stream 系统资源事件，失败软返回 None。
        Fetch system-resource event from basalt api/state/stream; None on failure."""
        try:
            url = (
                "http://" + self._ctrl.host + ":" + str(self._ctrl.port)
                + "/api/state/stream"
            )
            return fetch_system_state(url, timeout=1.5)
        except Exception:  # noqa: BLE001
            return None

    def _refresh_metrics(self) -> None:
        """右列条：内存/显存全量已用，节奏 5s/10s；未运行时隐藏右列与面板。
        Right-column bars: system mem/VRAM used, 5s/10s cadence; hidden when stopped."""
        running = self._probe_running()
        self._bars_wrap.setVisible(running)
        if not running:
            return
        now = time.time()
        at = self._metrics_at
        got = self._metrics
        if now - at.get("api", 0.0) >= 5:
            at["api"] = now
            got["api"] = self._fetch_basalt_state()
        state = got.get("api") or {}
        # 内存优先 basalt api/state/stream，缺失时退回本地系统读数。
        # Prefer basalt state stream for mem; fall back to local readings.
        mem_used = state.get("mem_used")
        mem_total = state.get("mem_total")
        vram_used = state.get("vram_used")
        vram_total = state.get("vram_total")
        if mem_used is not None and mem_total:
            self._mem_label.setText(
                f"内存已用 {mem_used:.1f}/{mem_total:.1f} GB（余 {mem_total - mem_used:.1f} GB）")
            self._mem_bar.set_frac(mem_used / mem_total)
        else:
            self._mem_label.setText("内存已用 N/A")
            self._mem_bar.set_frac(0.0)
        if vram_used is not None and vram_total:
            self._vram_label.setText(
                f"显存已用 {vram_used:.1f}/{vram_total:.1f} GB（余 {vram_total - vram_used:.1f} GB）")
            self._vram_bar.set_frac(vram_used / vram_total)
        else:
            self._vram_label.setText("显存已用 N/A（basalt 未上报）")
            self._vram_bar.set_frac(0.0)

    def refresh_health(self) -> None:
        self._refresh_metrics()
        state = self._ctrl.state
        if state in (ServerState.STARTING, ServerState.STOPPING):
            self._health_label.setText("等待 basalt 就绪… / waiting for basalt")
            return
        if state != ServerState.RUNNING and self._probe_running():
            self._health_label.setText(
                "服务实际在运行（状态机：" + state.value + "） / "
                "actually running (state: " + state.value + ")")
            return
        if state != ServerState.RUNNING:
            self._health_label.setText("服务未运行 / service is not running")
            return
        snap = self._ctrl.last_health
        if snap is None or not getattr(snap, "reachable", False):
            self._health_label.setText("等待健康检查… / waiting for health check")
            return
        parts = ["健康 / health: reachable"]
        if getattr(snap, "loaded", False):
            parts.append("模型已加载 / loaded")
        pct = getattr(snap, "load_percent", None)
        gib = getattr(snap, "load_gib", None)
        if pct is not None:
            parts.append("load " + str(int(pct)) + "%")
        if gib is not None:
            parts.append(str(gib) + " GiB")
        self._health_label.setText("  ".join(parts))

    def _config_port(self) -> int:
        try:
            data = self._store.load()
        except Exception:  # noqa: BLE001 - 端口读取失败用默认值
            return 8080
        server = data.get("server") or {}
        try:
            return int(server.get("port", 8080))
        except (TypeError, ValueError):
            return 8080

    def _toggle_start_stop(self) -> None:
        """单一切换按钮：实际在跑则停止，否则启动。
        Single toggle: stop when actually running, otherwise start."""
        if self._probe_running():
            self._stop()
        else:
            self._start()

    def _start(self) -> None:
        self._ctrl.port = self._config_port()
        if self._ctrl.installed_tag is None:
            # 未安装版本时给可操作指引，而不是只丢一句错误。
            # Actionable guidance when no version is installed.
            exe_name = "basalt.exe" if sys.platform == "win32" else "basalt"
            root = self._ctrl.layout.root
            QMessageBox.information(
                self, "无法启动 / cannot start",
                "没有识别到已安装的 basalt 版本：以下位置均没有可执行文件。\n"
                "已查找位置:\n"
                "  " + str(root / "versions" / "*" / "bin" / exe_name) + "\n"
                "  " + str(root / "bin" / exe_name) + "\n"
                "  " + str(root / exe_name) + "\n"
                "安装：到「更新」页点安装；若已手动解压 basalt："
                "把可执行文件放到上述任一位置。")
            return
        try:
            self._ctrl.start()
        except ControllerError as exc:
            QMessageBox.warning(self, "无法启动 / cannot start", str(exc))
        except Exception as exc:  # noqa: BLE001 - 冻结包 windowed 丢 stderr，任何异常都要可见
            # Windowed frozen builds drop stderr: never fail silently.
            self._output.appendPlainText("启动异常 / start error: " + repr(exc))
            QMessageBox.critical(
                self, "无法启动 / cannot start",
                "未处理异常 / unhandled exception: " + type(exc).__name__ + ": " + str(exc))
        self.refresh_buttons()

    def _stop(self) -> None:
        run_async(lambda w: self._ctrl.stop(), lambda _r: self.refresh_buttons(),
                  lambda err: self._output.appendPlainText("停止失败 / stop failed: " + err),
                  self._threads)

    def _restart(self) -> None:
        def task(worker):
            self._ctrl.stop()
            self._ctrl.port = self._config_port()
            self._ctrl.start()
            return True
        run_async(task, lambda _r: self.refresh_buttons(),
                  lambda err: (self._output_sink or (lambda _t: None))("重启失败 / restart failed: " + err),
                  self._threads)

    def _open_console(self) -> None:
        data = self._store.load() if self._store.path.exists() else {}
        server = (data or {}).get("server") or {}
        port = server.get("web-port") or self._config_port()
        QDesktopServices.openUrl("http://" + self._ctrl.host + ":" + str(port) + "/")

class CheckPanel(QWidget):
    """
    自检页：doctor 与 config check 按钮及其输出。
    Check page: doctor and config check buttons plus their stdout/stderr.
    """

    def __init__(self, ctrl, parent: QWidget | None = None):
        super().__init__(parent)
        self._ctrl = ctrl
        self._threads: list = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)
        card, layout_body = _card(
            "自检 / Check", "运行 basalt doctor 与 config check；stdout / stderr 显示在下方。"
        )
        row = QHBoxLayout()
        row.setSpacing(8)
        self._btn_doctor = QPushButton("doctor")
        self._btn_doctor.setObjectName("ghostButton")
        self._btn_doctor.setToolTip("运行 basalt doctor，检查驱动与运行环境 / check drivers and runtime")
        self._btn_check = QPushButton("config check")
        self._btn_check.setObjectName("ghostButton")
        self._btn_check.setToolTip("运行 basalt config check，检查当前配置 / validate the current config")
        row.addWidget(self._btn_doctor)
        row.addWidget(self._btn_check)
        row.addStretch(1)
        layout_body.addLayout(row)
        self._output = QPlainTextEdit()
        self._output.setObjectName("console")
        self._output.setReadOnly(True)
        self._output.setMaximumBlockCount(2000)
        self._output.setMinimumHeight(320)
        layout_body.addWidget(self._output, 1)
        root.addWidget(card, 1)
        self._btn_doctor.clicked.connect(self._doctor)
        self._btn_check.clicked.connect(self._check_config)
        self._probe_cache: tuple = (0.0, False)
        self._probe_busy = False
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._refresh_enabled)
        self._timer.start()
        self._refresh_enabled()

    def append(self, text: str) -> None:
        """供外部（如状态页重启失败信息）追加输出 / external append sink."""
        self._output.appendPlainText(text)

    def _probe_running(self) -> bool:
        """健康探针异步化：UI 只读缓存，后台线程探测，避免阻塞卡顿。
        Async health probe: UI reads cache only; worker thread probes."""
        if self._ctrl.state in (ServerState.STARTING, ServerState.RUNNING):
            return True
        ts, val = self._probe_cache
        if not self._probe_busy and time.time() - ts >= 2.0:
            self._probe_busy = True
            run_async(lambda w: self._probe_task(),
                      lambda ok: self._set_probe(ok),
                      lambda err: self._set_probe(False),
                      self._threads)
        return val

    def _probe_task(self):
        try:
            snap = probe(health_url(self._ctrl.host, self._ctrl.port), timeout=0.8)
            return bool(getattr(snap, "reachable", False))
        except Exception:  # noqa: BLE001
            return False

    def _set_probe(self, ok) -> None:
        self._probe_cache = (time.time(), bool(ok))
        self._probe_busy = False

    def _refresh_enabled(self) -> None:
        running = self._probe_running()
        self._btn_doctor.setEnabled(not running)
        self._btn_check.setEnabled(not running)

    def _doctor(self) -> None:
        self._output.appendPlainText("--- doctor ---")
        run_async(lambda w: self._ctrl.doctor(),
                  lambda res: self._output.appendPlainText(str(res.output)),
                  lambda err: self._output.appendPlainText("doctor 失败: " + err),
                  self._threads)

    def _check_config(self) -> None:
        self._output.appendPlainText("--- config check ---")
        run_async(lambda w: self._ctrl.config_check(),
                  lambda res: self._output.appendPlainText(str(res.output)),
                  lambda err: self._output.appendPlainText("config check 失败: " + err),
                  self._threads)


def _coerce(text: str):
    """
    表单文本归一化：先试 int，再试 float，原样保留 string。
    Normalize form text: int first, then float, else keep the string.
    """
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


# 简视字段清单：默认只展示最常用的键；其余隐藏但保存时仍保留原值。
# Simple-view keys: only these show by default; hidden keys keep values on save.
SIMPLE_SERVER = {"port"}
SIMPLE_ENTRY = {"model", "alias", "max-running"}
SIMPLE_ENGINE = {"max-context"}


class ConfigPanel(QWidget):
    """
    配置面板：models[] 列表 + server/engine/entry 字段表单；保存走 ConfigStore
    （备份、历史、schema 校验），并提示与运行实例的漂移。
    Config panel: models[] list plus server/engine/entry forms; saving goes through
    ConfigStore (backup, history, schema validation) and warns about drift.
    """

    def __init__(self, store: ConfigStore, index: FlagIndex,
                 ctrl: BasaltController, parent: QWidget | None = None):
        super().__init__(parent)
        self._store = store
        self._index = index
        self._ctrl = ctrl
        self._server_widgets: dict[str, QWidget] = {}
        self._engine_widgets: dict[str, QWidget] = {}
        self._entry_widgets: dict[str, QWidget] = {}
        self._entry_group: QWidget | None = None
        self._data: dict = {}
        self._dirty = False
        self._loaded_hash: str | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        self._drift_banner = QLabel(
            "⚠ 配置与运行实例不一致，重启 basalt 后生效 / config drifted; restart to apply")
        self._drift_banner.setObjectName("warningBanner")
        self._drift_banner.setWordWrap(True)
        self._drift_banner.hide()
        root.addWidget(self._drift_banner)
        self._path_label = QLabel("")
        self._path_label.setObjectName("statusText")
        self._path_label.setWordWrap(True)
        root.addWidget(self._path_label)
        # 双页签：模型列表与字段表单分开，避免横向挤压导致按钮截字。
        # Two tabs: models list and field forms separated; avoids cramped truncation.
        tabs = QTabWidget()
        models_tab = QWidget()
        models_layout = QHBoxLayout(models_tab)
        models_layout.setContentsMargins(0, 0, 0, 0)
        models_layout.setSpacing(12)
        left_card, left_layout = _card(
            "模型列表 / Models", "选中一个条目；条目字段在右侧编辑器中修改。"
        )
        self._model_list = QListWidget()
        left_layout.addWidget(self._model_list, 1)
        row = QHBoxLayout()
        row.setSpacing(8)
        btn_add = QPushButton("添加 / Add")
        btn_remove = QPushButton("移除 / Remove")
        btn_add_manual = QPushButton("手填 / manual")
        btn_add_manual.setObjectName("ghostButton")
        row.addWidget(btn_add)
        row.addWidget(btn_remove)
        row.addWidget(btn_add_manual)
        left_layout.addLayout(row)
        models_layout.addWidget(left_card, 1)
        # 条目编辑器：完全接管 models[] 条目字段，展开开关仅作用本卡。
        # Entry editor: fully owns models[] entry fields; expand toggle scoped here.
        entry_card, entry_layout = _card(
            "条目编辑器 / Entry", "选中 models[] 条目的全部字段；展开开关仅影响本卡。"
        )
        self._entry_scroll = QScrollArea()
        self._entry_scroll.setWidgetResizable(True)
        self._entry_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._entry_host = QWidget()
        self._entry_host.setObjectName("formHost")
        self._entry_host_layout = QVBoxLayout(self._entry_host)
        self._entry_host_layout.setContentsMargins(0, 0, 4, 0)
        self._entry_host_layout.setSpacing(12)
        self._entry_scroll.setWidget(self._entry_host)
        entry_layout.addWidget(self._entry_scroll, 1)
        entry_mode_row = QHBoxLayout()
        entry_mode_row.setSpacing(8)
        entry_mode_row.addStretch(1)
        self._entry_simple = True
        btn_entry_mode = QPushButton("展开字段 / expanded")
        btn_entry_mode.setObjectName("ghostButton")
        btn_entry_mode.setCheckable(True)
        btn_entry_mode.setToolTip("展开条目全部字段；默认简视 / expand all entry fields; simple by default")
        btn_entry_mode.toggled.connect(self._set_entry_simple)
        entry_mode_row.addWidget(btn_entry_mode)
        entry_layout.addLayout(entry_mode_row)
        models_layout.addWidget(entry_card, 2)
        tabs.addTab(models_tab, "模型列表 / Models")
        right_card, right_layout = _card(
            "配置字段 / Fields",
            "server{} 与 engine{} 全局字段来自 flags.toml 元数据；models[] 条目在「模型列表」页签编辑。默认简视常用字段，底部可展开。",
        )
        self._form_scroll = QScrollArea()
        self._form_scroll.setWidgetResizable(True)
        self._form_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._form_host = QWidget()
        self._form_host.setObjectName("formHost")
        self._form_layout = QVBoxLayout(self._form_host)
        self._form_layout.setContentsMargins(0, 0, 4, 0)
        self._form_layout.setSpacing(12)
        self._form_scroll.setWidget(self._form_host)
        right_layout.addWidget(self._form_scroll, 1)
        # 「显示全部字段」仅对配置字段页签生效，置于该页签内底部。
        # "show all" only applies to the Fields tab; placed inside it.
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        mode_row.addStretch(1)
        self._simple = True
        btn_mode = QPushButton("显示全部字段 / show all")
        btn_mode.setObjectName("ghostButton")
        btn_mode.setCheckable(True)
        btn_mode.setToolTip("勾选展开 flags.toml 全部字段；默认简视 / expand every field; simple by default")
        btn_mode.toggled.connect(self._set_simple_mode)
        mode_row.addWidget(btn_mode)
        right_layout.addLayout(mode_row)
        tabs.addTab(right_card, "配置字段 / Fields")
        root.addWidget(tabs, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self._status_label = QLabel("")
        self._status_label.setObjectName("statusText")
        self._status_label.setWordWrap(True)
        bottom.addWidget(self._status_label, 1)
        btn_reload = QPushButton("重新加载 / Reload")
        btn_reload.setObjectName("ghostButton")
        btn_save = QPushButton("保存 / Save")
        btn_save.setObjectName("primaryButton")
        bottom.addWidget(btn_reload)
        bottom.addWidget(btn_save)
        root.addLayout(bottom)
        btn_add.clicked.connect(self._add_model)
        btn_add_manual.clicked.connect(self._add_model_manual)
        btn_remove.clicked.connect(self._remove_model)
        btn_reload.clicked.connect(self.reload)
        btn_save.clicked.connect(self.save)
        self._model_list.currentRowChanged.connect(lambda _i: self._rebuild_entry_form())
        # 外部配置改动不再周期轮询；下次启动器启动时读取。
        # External config changes are no longer polled; picked up on next launcher start.
        self.reload()

    # ---- 数据装载 / data loading ----

    def reload(self) -> None:
        try:
            data = self._store.load()
        except Exception as exc:  # noqa: BLE001
            self._status_label.setText("加载失败 / load failed: " + str(exc))
            return
        self._data = data
        # 重建表单期间屏蔽选中信号，避免重复触发 model entry 重建。
        # Block selection signals while repopulating to avoid a redundant entry rebuild.
        self._model_list.blockSignals(True)
        self._model_list.clear()
        for entry in data.get("models") or []:
            if isinstance(entry, dict):
                name = str(entry.get("alias") or entry.get("model") or "?")
                self._model_list.addItem(name)
        if self._model_list.count() > 0:
            self._model_list.setCurrentRow(0)
        self._model_list.blockSignals(False)
        self._rebuild_server_form(data.get("server") or {})
        self._rebuild_engine_form(data.get("engine") or {})
        self._rebuild_entry_form()
        self._status_label.setText("已加载 / loaded: " + str(self._store.path))
        self._path_label.setText("引用配置 / using: " + str(self._store.path))
        self._dirty = False
        self._check_drift()
        try:
            self._loaded_hash = self._store.file_hash()
        except Exception:  # noqa: BLE001
            self._loaded_hash = None

    def _make_widget(self, fm, current):
        kind = fm.kind
        if kind in ("switch", "bool"):
            widget: QWidget = QCheckBox()
            value = current if current is not None else fm.default
            widget.setChecked(bool(value))
        elif kind == "choice" and fm.choices:
            combo = QComboBox()
            combo.addItems(list(fm.choices))
            text = str(current if current is not None else (fm.default or ""))
            if text in fm.choices:
                combo.setCurrentText(text)
            widget = combo
        elif kind == "int":
            edit = QLineEdit()
            edit.setValidator(QIntValidator())
            edit.setPlaceholderText("" if fm.default is None else str(fm.default))
            if current is not None:
                edit.setText(str(current))
            widget = edit
        elif kind == "path":
            edit = QLineEdit()
            edit.setPlaceholderText("" if fm.default is None else str(fm.default))
            if current is not None:
                edit.setText(str(current))
            browse = QPushButton("…")
            browse.setFixedWidth(28)
            browse.setToolTip("浏览选择文件 / browse for file")
            browse.clicked.connect(lambda _=False, e=edit: self._browse_path(e))
            holder = QWidget()
            hbox = QHBoxLayout(holder)
            hbox.setContentsMargins(0, 0, 0, 0)
            hbox.setSpacing(4)
            hbox.addWidget(edit, 1)
            hbox.addWidget(browse)
            widget = holder
        else:
            edit = QLineEdit()
            edit.setPlaceholderText("" if fm.default is None else str(fm.default))
            if current is not None:
                edit.setText(str(current))
            widget = edit
        primary = widget if isinstance(widget, QLineEdit) else widget.findChild(QLineEdit)
        if primary is not None:
            primary.textChanged.connect(self._mark_dirty)
        combo = widget if isinstance(widget, QComboBox) else widget.findChild(QComboBox)
        if combo is not None:
            combo.currentTextChanged.connect(self._mark_dirty)
        chk = widget if isinstance(widget, QCheckBox) else widget.findChild(QCheckBox)
        if chk is not None:
            chk.toggled.connect(self._mark_dirty)
        note = fm.help or ""
        if fm.by_hand:
            note += " [by_hand：上游要求人工处理 / upstream marks this manual]"
        widget.setToolTip(note)
        return widget

    def _mark_dirty(self, *_args) -> None:
        """标记有未保存编辑，防自动重载覆盖用户输入 / mark unsaved edits."""
        self._dirty = True

    def _collect(self, widgets: dict[str, QWidget]) -> dict:
        out: dict = {}
        for name, widget in widgets.items():
            if isinstance(widget, QCheckBox):
                out[name] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                out[name] = widget.currentText()
            else:
                edit = widget if isinstance(widget, QLineEdit) else widget.findChild(QLineEdit)
                text = edit.text().strip() if edit is not None else ""
                if text:
                    out[name] = _coerce(text)
        return out

    def _rebuild_server_form(self, server_data: dict) -> None:
        self._clear_form()
        group = QGroupBox("server 块 / server block")
        form = QFormLayout(group)
        _style_form(form)
        for name in self._index.keys_of_scope("server", ("server",)):
            fm = self._index.field_meta("server", name)
            if fm is None:
                continue
            widget = self._make_widget(fm, server_data.get(name))
            self._server_widgets[name] = widget
            if self._simple and name not in SIMPLE_SERVER:
                continue
            form.addRow(fm.label, widget)
        self._form_layout.addWidget(group)
        self._form_layout.addStretch(1)

    def _rebuild_engine_form(self, engine_data: dict) -> None:
        """engine 块表单：max-context / kv / 显存等全局引擎参数。
        Engine-block form: global engine parameters such as max-context / kv / VRAM."""
        keys = self._index.configurable_engine_keys()
        if not keys:
            return
        group = QGroupBox("engine 块 / engine block（对所有模型生效 / applies to all models）")
        form = QFormLayout(group)
        _style_form(form)
        for name in keys:
            fm = self._index.field_meta("engine", name)
            if fm is None:
                continue
            widget = self._make_widget(fm, engine_data.get(name))
            self._engine_widgets[name] = widget
            if self._simple and name not in SIMPLE_ENGINE:
                continue
            form.addRow(fm.label, widget)
        insert_at = max(self._form_layout.count() - 1, 0)
        self._form_layout.insertWidget(insert_at, group)

    def _rebuild_entry_form(self) -> None:
        if self._entry_group is not None:
            self._entry_group.setParent(None)
            self._entry_group.deleteLater()
            self._entry_group = None
        entries = self._data.get("models") or []
        row = self._model_list.currentRow()
        entry_data = entries[row] if 0 <= row < len(entries) and isinstance(entries[row], dict) else {}
        group = QGroupBox("模型条目 / model entry" + ("" if entry_data else "（先添加模型）"))
        form = QFormLayout(group)
        _style_form(form)
        self._entry_widgets = {}
        for name in self._index.keys_of_scope("server", ("entry", "model-entry")):
            fm = self._index.field_meta("server", name)
            if fm is None:
                continue
            widget = self._make_widget(fm, entry_data.get(name))
            self._entry_widgets[name] = widget
            if self._entry_simple and name not in SIMPLE_ENTRY:
                continue
            form.addRow(fm.label, widget)
        while self._entry_host_layout.count():
            old_item = self._entry_host_layout.takeAt(0)
            old_widget = old_item.widget()
            if old_widget is not None:
                old_widget.setParent(None)
                old_widget.deleteLater()
        self._entry_host_layout.addWidget(group, 1)
        self._entry_group = group

    def _clear_form(self) -> None:
        while self._form_layout.count():
            item = self._form_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._server_widgets = {}
        self._engine_widgets = {}
        self._entry_group = None

    # ---- 模型增删 / model add & remove ----

    def _add_model(self) -> None:
        """添加模型：文件选择器自动填路径，别名默认取文件名。
        Add a model: the file picker fills the path; alias defaults to the file stem."""
        start = str(self._store.layout.models_dir)
        path, _sel = QFileDialog.getOpenFileName(
            self, "选择模型文件 / choose model file", start,
            "模型文件 / model files (*.basalt *.gguf *.safetensors *.bin);;所有文件 / all files (*)")
        if not path:
            return
        self._finish_add_model(path)

    def _add_model_manual(self) -> None:
        """手填路径兜底（老流程）。Manual path entry fallback (legacy flow)."""
        path, ok = QInputDialog.getText(self, "添加模型 / add model",
                                        ".basalt 文件路径 / path to .basalt file:")
        if not ok or not path.strip():
            return
        self._finish_add_model(path.strip())

    def _finish_add_model(self, path: str) -> None:
        stem = Path(path).stem
        alias, ok2 = QInputDialog.getText(self, "添加模型 / add model",
                                          "别名（可留空）/ alias (may be empty):",
                                          QLineEdit.Normal, stem)
        if not ok2:
            return
        entry: dict = {"model": path.strip()}
        if alias.strip():
            entry["alias"] = alias.strip()
        data = self._store.load()
        data.setdefault("models", []).append(entry)
        self._store.save(data, reason="add model")
        self.reload()

    def _browse_path(self, edit: QLineEdit) -> None:
        """路径字段旁的「…」按钮：选文件写回输入框。
        The "..." button beside a path field: pick a file and write it into the edit."""
        path, _sel = QFileDialog.getOpenFileName(self, "选择文件 / choose file", "",
                                                 "所有文件 / all files (*)")
        if path:
            edit.setText(path)

    def _remove_model(self) -> None:
        row = self._model_list.currentRow()
        if row < 0:
            return
        data = self._store.load()
        models = data.get("models") or []
        if 0 <= row < len(models):
            models.pop(row)
            self._store.save(data, reason="remove model")
            self.reload()

    # ---- 保存 / save ----

    def save(self) -> None:
        data = self._store.load()
        data["server"] = self._collect(self._server_widgets)
        if self._engine_widgets:
            data["engine"] = self._collect(self._engine_widgets)
        row = self._model_list.currentRow()
        models = data.get("models") or []
        if 0 <= row < len(models) and isinstance(models[row], dict):
            collected = self._collect(self._entry_widgets)
            models[row] = {**models[row], **collected}
            data["models"] = models
        result = self._store.save(data, reason="ui save")
        problems = self._store.validate(data) if result.ok else []
        text = result.message
        if problems:
            text += "；校验提示 / validate: " + "; ".join(problems[:4])
        if result.ok and self._ctrl.state in (ServerState.STARTING, ServerState.RUNNING):
            text += "。basalt 正在运行：重启后生效 / restart basalt to apply"
        self._status_label.setText(text)
        self._check_drift()

    def _set_simple_mode(self, show_all: bool) -> None:
        """简视 ↔ 全量切换：重建三块表单；隐藏字段仍保留取值，保存不丢数据。
        Toggle simple ↔ full view: rebuild the three forms; hidden fields keep their
        values so saving never drops them."""
        self._simple = not show_all
        data = self._data or {}
        self._rebuild_server_form(data.get("server") or {})
        self._rebuild_engine_form(data.get("engine") or {})

    def _set_entry_simple(self, show_all: bool) -> None:
        """条目编辑器简视 ↔ 全量：仅重建模型列表页签内的条目表单。
        Entry editor simple ↔ full toggle; rebuilds entry form in Models tab only."""
        self._entry_simple = not show_all
        self._rebuild_entry_form()

    def _check_drift(self) -> None:
        """drift 横幅仅显式事件（装载/保存）时评估；外部改动下次启动时读取。
        Drift banner evaluated on explicit events (load/save) only."""
        try:
            drifted = self._store.drift()
        except Exception:  # noqa: BLE001
            drifted = False
        self._drift_banner.setVisible(drifted)


class UpdatePanel(QWidget):
    """
    更新面板：每日首次启动自动检测（也可手动），发现新版即自动下载并验签，
    安装永远由用户手动一键触发。
    Update panel: auto-check on first launch each day (manual button too); a newer
    stable release is auto-downloaded and verified; installation is always a manual
    one-click action by the user.
    """

    def __init__(self, layout: BasaltLayout, app_state: AppState,
                 ctrl: BasaltController, schedule: UpdateSchedule,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._layout = layout
        self._app_state = app_state
        self._ctrl = ctrl
        self._schedule = schedule
        self._threads: list = []
        self._pending: dict | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)
        card, layout_body = _card(
            "版本更新 / Version update",
            "每日首次启动自动检测 GitHub 官方 stable 发布；安装前会校验 minisign 签名与 SHA-256。",
        )
        info_row = QHBoxLayout()
        info_row.setSpacing(28)
        installed_box = QVBoxLayout()
        installed_box.setSpacing(2)
        installed_caption = QLabel("当前版本 / INSTALLED")
        installed_caption.setObjectName("cardSubtitle")
        self._installed_label = QLabel("")
        self._installed_label.setObjectName("metaValue")
        installed_box.addWidget(installed_caption)
        installed_box.addWidget(self._installed_label)
        latest_box = QVBoxLayout()
        latest_box.setSpacing(2)
        latest_caption = QLabel("最新版本 / LATEST")
        latest_caption.setObjectName("cardSubtitle")
        self._latest_label = QLabel("尚未检测 / not checked")
        self._latest_label.setObjectName("versionValue")
        latest_box.addWidget(latest_caption)
        latest_box.addWidget(self._latest_label)
        info_row.addLayout(installed_box)
        info_row.addLayout(latest_box)
        info_row.addStretch(1)
        layout_body.addLayout(info_row)
        self._summary_label = QLabel("")
        self._summary_label.setObjectName("cardSubtitle")
        self._summary_label.setWordWrap(True)
        layout_body.addWidget(self._summary_label)
        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.hide()
        layout_body.addWidget(self._progress)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._btn_check = QPushButton("立即检测 / Check now")
        self._btn_install = QPushButton("安装并重启 / Install & restart")
        self._btn_install.setObjectName("primaryButton")
        self._btn_install.setEnabled(False)
        row.addWidget(self._btn_check)
        row.addWidget(self._btn_install)
        row.addStretch(1)
        layout_body.addLayout(row)
        self._status_label = QLabel("")
        self._status_label.setObjectName("statusText")
        self._status_label.setWordWrap(True)
        layout_body.addWidget(self._status_label)
        root.addWidget(card)
        root.addStretch(1)
        self._btn_check.clicked.connect(self.check_now)
        self._btn_install.clicked.connect(self._install)
        self.refresh_installed()

    def refresh_installed(self) -> None:
        self._installed_label.setText(str(self._ctrl.installed_tag or "无 / none"))

    def check_now(self) -> None:
        self._set_status("检测中… / checking…")
        self._btn_check.setEnabled(False)
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.show()
        run_async(self._check_task, self._on_checked, self._on_failed, self._threads,
                  on_progress=self._set_progress)

    def _set_progress(self, value: int) -> None:
        if self._progress.isVisible():
            self._progress.setValue(max(0, min(100, int(value))))

    def _check_task(self, worker):
        info = fetch_latest_release()
        installed = self._ctrl.installed_tag
        try:
            newer = parse_version(info.tag) > parse_version(installed or "v0.0.0")
        except ValueError:
            newer = info.tag != installed
        if not newer:
            # 已是最新：不下载整包，直接返回。Up to date: skip downloading the whole asset.
            return {"info": info, "asset": None, "dest": None}
        base = "https://github.com/jesdga95/basalt/releases/download/" + info.tag + "/"
        worker.progress.emit(5)
        manifest_bytes = _http_get_bytes(base + "release.json")
        sig_bytes = _http_get_bytes(base + "release.json.minisig")
        verify_manifest(manifest_bytes, sig_bytes)
        manifest = parse_manifest(json.loads(manifest_bytes.decode("utf-8")))
        asset = select_windows_x64(manifest)
        if asset is None:
            raise RuntimeError("该版本没有 windows-x64 资产 / no windows-x64 asset")
        worker.progress.emit(10)
        dest = self._layout.updates_dir / asset.name

        def prog(done: int, total: int | None) -> None:
            if total:
                worker.progress.emit(10 + int(done * 85 / total))

        download_asset(base + asset.name, dest, expected_size=asset.size,
                       expected_sha256=asset.sha256, progress=prog)
        worker.progress.emit(100)
        return {"info": info, "asset": asset, "dest": dest}

    def _on_checked(self, result) -> None:
        # 仅检测成功才记日期；失败留给下次启动重试。
        # Mark the check date only on success; failures retry next launch.
        self._schedule.mark_checked()
        self._progress.hide()
        self._btn_check.setEnabled(True)
        info = result["info"]
        self._latest_label.setText(info.tag + " · " + info.published_at[:10])
        self._summary_label.setText(info.summary)
        newer = result.get("asset") is not None
        if newer:
            self._pending = result
            self._btn_install.setEnabled(True)
            size_gib = result["asset"].size / (1024 ** 3)
            self._set_status("已下载并验签（" + str(round(size_gib, 1)) + " GiB），可安装 / downloaded & verified")
        else:
            self._pending = None
            self._btn_install.setEnabled(False)
            self._set_status("已是最新 / already up to date")

    def _on_failed(self, err: str) -> None:
        self._progress.hide()
        self._btn_check.setEnabled(True)
        self._set_status("检测失败（下次启动自动重试）/ check failed (will retry): " + err)

    def _install(self) -> None:
        if self._pending is None:
            return
        answer = QMessageBox.question(
            self, "安装并重启 / install & restart",
            "将停止 basalt、安装新版并尝试用新版重启。确定？ / Stop basalt, install, then restart. Proceed?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        tag = self._pending["info"].tag
        archive = self._pending["dest"]
        self._set_status("安装中… / installing…")
        self._btn_install.setEnabled(False)
        self._progress.setRange(0, 0)
        self._progress.show()
        installer = Installer(self._layout, self._ctrl, self._app_state)
        run_async(lambda _w: installer.install(tag, archive, restart=True),
                  lambda outcome: self._on_installed(outcome),
                  lambda err: self._on_install_failed(err), self._threads)

    def _on_installed(self, outcome) -> None:
        self._progress.hide()
        self._progress.setRange(0, 100)
        self.refresh_installed()
        self._btn_install.setEnabled(False)
        self._set_status(str(getattr(outcome, "message", outcome)))

    def _on_install_failed(self, err: str) -> None:
        self._progress.hide()
        self._progress.setRange(0, 100)
        self._btn_install.setEnabled(True)
        self._set_status("安装失败（已回滚）/ install failed (rolled back): " + err)

    def _set_status(self, text: str) -> None:
        self._status_label.setText(text)


class SettingsPanel(QWidget):
    """
    设置面板：basalt 安装目录（可选择、复制迁移）、退出策略、启动超时、轮询间隔。
    Settings panel: selectable basalt root (with copy migration), quit policy,
    startup timeout and poll interval.
    """

    def __init__(self, settings, layout: BasaltLayout,
                 ctrl: BasaltController | None = None,
                 on_restart: Callable[[], None] | None = None,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._settings = settings
        self._layout = layout
        self._ctrl = ctrl
        self._on_restart = on_restart
        self._threads: list = []
        self._busy = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        root_card, root_layout = _card(
            "basalt 安装目录 / Install directory",
            "basalt 的程序、模型与数据都放在这个目录。默认是启动器同级的 basalt 目录；"
            "更改后会自动重启启动器。复制不会删除旧目录。",
        )
        self._root_value = QLineEdit(str(layout.root))
        self._root_value.setObjectName("pathField")
        self._root_value.setReadOnly(True)
        self._root_value.setToolTip(str(layout.root))
        root_layout.addWidget(self._root_value)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._btn_change = QPushButton("更改目录… / Change…")
        self._btn_change.setObjectName("primaryButton")
        self._btn_open = QPushButton("打开目录 / Open")
        self._btn_reset = QPushButton("恢复默认 / Default")
        row.addWidget(self._btn_change)
        row.addWidget(self._btn_open)
        row.addWidget(self._btn_reset)
        row.addStretch(1)
        root_layout.addLayout(row)
        self._root_status = QLabel("")
        self._root_status.setObjectName("statusText")
        self._root_status.setWordWrap(True)
        root_layout.addWidget(self._root_status)
        root.addWidget(root_card)

        behavior_card, behavior_layout = _card(
            "行为 / Behavior", "启动超时与轮询间隔在下次启动启动器时生效。",
        )
        form = QFormLayout()
        _style_form(form)
        self._chk_stop = QCheckBox("退出面板时停止 basalt / stop basalt on quit")
        self._chk_stop.setChecked(bool(settings.get("stop_on_exit")))
        self._chk_stop.toggled.connect(lambda v: settings.set("stop_on_exit", bool(v)))
        form.addRow(self._chk_stop)
        self._spin_timeout = QSpinBox()
        self._spin_timeout.setRange(10, 3600)
        self._spin_timeout.setValue(int(settings.get("startup_timeout_sec") or 120))
        self._spin_timeout.setSuffix(" 秒 / sec")
        self._spin_timeout.valueChanged.connect(lambda v: settings.set("startup_timeout_sec", v))
        form.addRow(QLabel("启动超时（下次启动生效）/ startup timeout:"), self._spin_timeout)
        self._spin_poll = QSpinBox()
        self._spin_poll.setRange(1, 60)
        self._spin_poll.setValue(int(settings.get("poll_interval_sec") or 2))
        self._spin_poll.setSuffix(" 秒 / sec")
        self._spin_poll.valueChanged.connect(lambda v: settings.set("poll_interval_sec", v))
        form.addRow(QLabel("健康轮询间隔（下次启动生效）/ poll interval:"), self._spin_poll)
        # 引擎指标轮询间隔：固定单选，立即生效 / engine poll: fixed choices, immediate
        self._combo_engine = QComboBox()
        for _v in (1, 3, 5, 15, 30, 60):
            self._combo_engine.addItem(f"{_v}s", _v)
        _cur = int(settings.get("engine_poll_interval_sec") or 3)
        self._combo_engine.setCurrentIndex(max(self._combo_engine.findData(_cur), 0))
        self._combo_engine.currentIndexChanged.connect(
            lambda _i: settings.set(
                "engine_poll_interval_sec", self._combo_engine.currentData()))
        form.addRow(QLabel("引擎指标轮询间隔 / engine metrics poll:"), self._combo_engine)
        behavior_layout.addLayout(form)
        root.addWidget(behavior_card)
        root.addStretch(1)

        self._btn_change.clicked.connect(self._choose_root)
        self._btn_open.clicked.connect(self._open_root)
        self._btn_reset.clicked.connect(self._reset_root)

    # ---- 安装目录 / install root ----

    def _set_root_controls_enabled(self, enabled: bool) -> None:
        for button in (self._btn_change, self._btn_open, self._btn_reset):
            button.setEnabled(enabled)

    def _choose_root(self) -> None:
        if self._busy:
            return
        start = str(self._layout.root) if self._layout.root.exists() else str(self._layout.root.parent)
        chosen = QFileDialog.getExistingDirectory(
            self, "选择 basalt 安装目录 / Choose install directory", start,
            QFileDialog.Option.ShowDirsOnly,
        )
        if not chosen:
            return
        self._apply_root(Path(chosen))

    def _reset_root(self) -> None:
        if self._busy:
            return
        self._apply_root(portable_default_root())

    def _open_root(self) -> None:
        path = self._layout.root
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.warning(self, "目录不存在 / Directory missing", str(path))

    def _apply_root(self, target: Path) -> None:
        """校验目标、询问迁移方式、停服并执行复制/切换。
        Validate the target, ask about migration, stop basalt and switch."""
        if self._busy:
            return
        old_root = Path(self._layout.root)
        try:
            target = validate_root_target(target, old_root)
        except RootError as exc:
            QMessageBox.warning(self, "目录不可用 / Invalid directory", str(exc))
            return
        kind = root_kind(target)
        action = ""
        if kind == "file":
            QMessageBox.warning(self, "目录不可用 / Invalid directory", str(target) + " 是文件 / is a file")
            return
        if kind == "layout":
            answer = QMessageBox.question(
                self, "已有 basalt 数据 / Existing basalt data",
                "目标目录已包含 basalt 数据：\n\n" + str(target)
                + "\n\n直接使用该目录？当前目录的数据不会复制过去。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            action = "adopt"
        elif kind == "nonempty":
            QMessageBox.warning(
                self, "目录不可用 / Directory not usable",
                "目标目录非空，且不是 basalt 数据目录。\n"
                + "请选择空目录或已有的 basalt 数据目录。\n\n" + str(target),
            )
            return
        else:
            box = QMessageBox(self)
            box.setWindowTitle("复制现有数据？ / Copy existing data?")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText(
                "新目录：\n" + str(target) + "\n\n"
                + "把当前目录的 basalt 数据（versions / config / models / data / api-key.txt）"
                + "复制过去，还是只切换到空目录？\n\n复制不会删除当前目录。"
            )
            btn_copy = box.addButton("复制并切换 / Copy & switch", QMessageBox.ButtonRole.AcceptRole)
            btn_switch = box.addButton("仅切换 / Switch only", QMessageBox.ButtonRole.ActionRole)
            box.addButton("取消 / Cancel", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(btn_copy)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_copy:
                action = "copy"
            elif clicked is btn_switch:
                action = "switch"
            else:
                return

        try:
            ensure_writable_dir(target)
            if action == "copy":
                check_disk_space(old_root, target)
        except RootError as exc:
            QMessageBox.warning(self, "目录不可用 / Invalid directory", str(exc))
            return

        state = self._ctrl.state if self._ctrl is not None else ServerState.STOPPED
        was_running = state in (ServerState.STARTING, ServerState.RUNNING)
        if state in (ServerState.STARTING, ServerState.RUNNING, ServerState.STOPPING):
            answer = QMessageBox.question(
                self, "需要停止 basalt / Stop basalt first",
                "更改目录前需要先停止 basalt。是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        cancel_event = threading.Event()
        dialog: QProgressDialog | None = None
        if action == "copy":
            dialog = QProgressDialog("正在复制现有数据… / Copying data…", "取消 / Cancel", 0, 100, self)
            dialog.setWindowTitle("切换安装目录 / Switching install directory")
            dialog.setWindowModality(Qt.WindowModality.WindowModal)
            dialog.setMinimumDuration(0)
            dialog.setAutoClose(False)
            dialog.setAutoReset(False)
            dialog.setValue(0)
            dialog.canceled.connect(cancel_event.set)
            dialog.show()
        self._busy = True
        self._set_root_controls_enabled(False)
        self._root_status.setText("正在切换目录… / switching install directory…")

        def task(worker):
            if self._ctrl is not None and self._ctrl.state != ServerState.STOPPED:
                final = self._ctrl.stop()
                if final != ServerState.STOPPED:
                    raise RootError("无法停止 basalt / cannot stop basalt: " + final.value)
            if action == "copy":
                def report(done: int, total: int) -> None:
                    pct = 100 if not total else int(done * 100 / total)
                    worker.progress.emit(pct)
                return copy_root_data(old_root, target, progress=report,
                                      cancel=cancel_event.is_set)
            return {"files": 0, "bytes": 0, "target": str(target)}

        def close_dialog() -> None:
            nonlocal dialog
            if dialog is not None:
                dialog.blockSignals(True)
                # QProgressDialog.close() 在模态进度框里可能进入嵌套事件循环；
                # 用 hide() 收起再延迟销毁，避免回调卡死。
                # QProgressDialog.close() can spin a nested loop while modal;
                # hide it instead, then delete it later.
                dialog.hide()
                dialog.deleteLater()
                dialog = None

        def on_progress(value: int) -> None:
            if dialog is not None and dialog.isVisible():
                dialog.setValue(max(0, min(100, int(value))))

        def on_done(result) -> None:
            close_dialog()
            self._settings.set("root_dir", str(target))
            self._root_value.setText(str(target))
            self._root_value.setToolTip(str(target))
            extra = ""
            if action == "copy":
                extra = (" · 已复制 " + str(int(result.get("files", 0))) + " 个文件 / "
                         + format_bytes(int(result.get("bytes", 0))))
            self._root_status.setText("已切换到新目录" + extra + "，正在重启启动器… / switched; relaunching…")
            if self._on_restart is None:
                self._root_status.setText("已保存新目录；请手动重启启动器后生效 / saved; restart the launcher")
                self._busy = False
                self._set_root_controls_enabled(False)
                return
            QTimer.singleShot(600, self._on_restart)

        def on_fail(err: str) -> None:
            close_dialog()
            self._busy = False
            self._set_root_controls_enabled(True)
            self._root_status.setText("切换失败 / switch failed: " + err)
            if was_running and self._ctrl is not None and self._ctrl.state == ServerState.STOPPED:
                try:
                    self._ctrl.start()
                except Exception as exc:  # noqa: BLE001
                    self._root_status.setText(self._root_status.text() + "；重启旧 basalt 失败 / restart failed: " + str(exc))
            if "取消" in err or "cancelled" in err.lower():
                QMessageBox.information(self, "已取消 / Cancelled", "已取消切换，目录未改变。")
            else:
                QMessageBox.warning(self, "切换失败 / Switch failed", err)

        run_async(task, on_done, on_fail, self._threads, on_progress=on_progress)


class LogPanel(QWidget):
    """
    日志面板：实时跟踪 basalt 进程日志（data/logs/basalt-*.log）；
    basalt 尚未启动时退回显示启动器事件。Read-only view.
    Log panel: tails the basalt process log (data/logs/basalt-*.log); falls
    back to launcher events when basalt has never started. Read-only view.
    """

    def __init__(self, ring: LogRing, ctrl=None, parent: QWidget | None = None):
        super().__init__(parent)
        self._ring = ring
        self._ctrl = ctrl
        self._log_path: Path | None = None
        self._offset = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)
        card, layout_body = _card(
            "运行日志 / Run log",
            "实时读取 basalt 进程输出（data/logs/basalt-*.log）；basalt 未启动时显示启动器事件。",
        )
        self._path_label = QLabel("")
        self._path_label.setObjectName("statusText")
        self._path_label.setWordWrap(True)
        layout_body.addWidget(self._path_label)
        self._view = QPlainTextEdit()
        self._view.setObjectName("console")
        self._view.setReadOnly(True)
        self._view.setMaximumBlockCount(500)
        layout_body.addWidget(self._view, 1)
        root.addWidget(card, 1)
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()

    def _refresh(self) -> None:
        path = self._latest_log_path()
        if path is not None:
            if str(path) != str(self._log_path):
                self._log_path = path
                self._offset = 0
                self._view.clear()
            try:
                size = path.stat().st_size
            except OSError:
                return
            if size < self._offset:
                self._offset = 0  # 文件被重写 / file was rewritten
                self._view.clear()
            self._path_label.setText("日志文件 / log file: " + str(path))
            if size <= self._offset:
                return
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    fh.seek(self._offset)
                    chunk = fh.read()
                    self._offset = fh.tell()
            except OSError:
                return
            if chunk:
                self._view.appendPlainText(chunk.rstrip("\n"))
            return
        # basalt 日志还没产生：退回启动器事件 / no basalt log yet: launcher events
        self._log_path = None
        self._path_label.setText("basalt 尚未启动；显示启动器事件 / basalt not started; launcher events")
        try:
            snapshot = self._ring.snapshot()
        except Exception:  # noqa: BLE001
            return
        lines = ["[" + line.level + "] " + line.message for line in snapshot[-200:]]
        if lines:
            self._view.setPlainText(chr(10).join(lines))

    def _latest_log_path(self) -> Path | None:
        """当前或最近一次 basalt 日志文件 / current or latest basalt log file."""
        if self._ctrl is None:
            return None
        cur = self._ctrl.current_log_path
        if cur is not None and Path(cur).exists():
            return Path(cur)
        try:
            logs = sorted(
                self._ctrl.layout.data_dir.glob("logs/basalt-*.log"),
                key=lambda p: p.stat().st_mtime,
            )
        except OSError:
            return None
        return logs[-1] if logs else None


class MainWindow(QWidget):
    """
    主窗口：左侧导航栏 + 右侧内容区；事件桥连到状态面板。
    Main window: sidebar navigation plus content area; the bridge feeds the status panel.
    """

    PAGES = (
        ("状态 / Status", "status", "启停 basalt 并查看健康状态 / Start, stop and monitor basalt"),
        ("Basalt 配置中心 / Basalt Config Center", "config", "模型、server 与 engine 参数 / Models, server and engine settings"),
        ("更新 / Update", "update", "从 GitHub 官方发布获取新版本 / Official stable releases from GitHub"),
        ("设置 / Settings", "settings", "安装目录、退出策略与轮询参数 / Install root, quit policy and polling"),
        ("日志 / Log", "log", "启动器运行日志 / Launcher application log"),
        ("自检 / Check", "check", "doctor、config check 及其输出 / doctor, config check and their output"),
    )

    def __init__(self, layout, store, index, ctrl, app_state, settings, ring, bridge, schedule,
                 on_restart: Callable[[], None] | None = None):
        super().__init__()
        self._settings = settings
        self._on_restart = on_restart
        self.setObjectName("root")
        self.setWindowTitle("Basalt Launcher " + __version__)
        self.resize(1120, 760)
        self.setMinimumSize(960, 640)

        initial_theme = ui_theme.normalize_mode(settings.get("theme") or "dark")
        self._theme = ui_theme.apply_theme(QApplication.instance(), initial_theme)
        self._theme_mode = initial_theme
        self._apply_titlebar_theme()

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_sidebar())

        content = QWidget()
        content.setObjectName("content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(28, 22, 28, 24)
        content_layout.setSpacing(14)
        self._page_title = QLabel("")
        self._page_title.setObjectName("pageTitle")
        self._page_subtitle = QLabel("")
        self._page_subtitle.setObjectName("pageSubtitle")
        self._page_subtitle.setWordWrap(True)
        content_layout.addWidget(self._page_title)
        content_layout.addWidget(self._page_subtitle)

        self.status_panel = StatusPanel(ctrl, layout, store, settings)
        self.check_panel = CheckPanel(ctrl)
        self.status_panel._output_sink = self.check_panel.append
        self.config_panel = ConfigPanel(store, index, ctrl)
        self.update_panel = UpdatePanel(layout, app_state, ctrl, schedule)
        self.settings_panel = SettingsPanel(settings, layout, ctrl=ctrl, on_restart=on_restart)
        self.log_panel = LogPanel(ring, ctrl)
        self._stack = QStackedWidget()
        for panel in (self.status_panel, self.config_panel, self.update_panel,
                      self.settings_panel, self.log_panel, self.check_panel):
            self._stack.addWidget(panel)
        content_layout.addWidget(self._stack, 1)
        outer.addWidget(content, 1)
        bridge.event.connect(self.status_panel.apply_event)
        self._theme_buttons[initial_theme].setChecked(True)
        self._select_page(0)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(236)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(18, 22, 18, 18)
        layout.setSpacing(6)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(ui_theme.app_pixmap(42))
        logo.setFixedSize(42, 42)
        brand_row.addWidget(logo)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand_title = QLabel("Basalt")
        brand_title.setObjectName("brandTitle")
        brand_sub = QLabel("启动器 / Launcher")
        brand_sub.setObjectName("brandSubtitle")
        brand_text.addWidget(brand_title)
        brand_text.addWidget(brand_sub)
        brand_row.addLayout(brand_text)
        brand_row.addStretch(1)
        layout.addLayout(brand_row)
        layout.addSpacing(18)
        section = QLabel("导航 / NAVIGATION")
        section.setObjectName("navSection")
        layout.addWidget(section)
        layout.addSpacing(2)
        self._nav_buttons: list[QPushButton] = []
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        for index, (title, _kind, _subtitle) in enumerate(self.PAGES):
            button = QPushButton(title)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(42)
            button.setIconSize(QSize(18, 18))
            button.clicked.connect(lambda _checked, i=index: self._select_page(i))
            self._nav_group.addButton(button, index)
            self._nav_buttons.append(button)
            layout.addWidget(button)
        layout.addStretch(1)
        theme_switch = QFrame()
        theme_switch.setObjectName("themeSwitch")
        theme_layout = QHBoxLayout(theme_switch)
        theme_layout.setContentsMargins(4, 4, 4, 4)
        theme_layout.setSpacing(2)
        self._theme_buttons: dict[str, QPushButton] = {}
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        for mode, label in (("dark", "深色"), ("light", "浅色")):
            button = QPushButton(label)
            button.setObjectName("themeButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIconSize(QSize(14, 14))
            button.setMinimumHeight(30)
            button.clicked.connect(lambda _checked, m=mode: self._set_theme(m))
            self._theme_group.addButton(button)
            self._theme_buttons[mode] = button
            theme_layout.addWidget(button)
        layout.addWidget(theme_switch)
        layout.addSpacing(6)
        version = QLabel("Basalt Launcher v" + __version__)
        version.setObjectName("sidebarVersion")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(version)
        return sidebar

    def _refresh_icons(self) -> None:
        for button, (_title, kind, _subtitle) in zip(self._nav_buttons, self.PAGES):
            color = "#FFFFFF" if button.isChecked() else self._theme["sidebar_text"]
            button.setIcon(ui_theme.nav_icon(kind, color))
        for mode, button in self._theme_buttons.items():
            color = "#FFFFFF" if button.isChecked() else self._theme["sidebar_text_muted"]
            button.setIcon(ui_theme.nav_icon("moon" if mode == "dark" else "sun", color))

    def _select_page(self, index: int) -> None:
        if not 0 <= index < len(self.PAGES):
            return
        self._stack.setCurrentIndex(index)
        self._nav_buttons[index].setChecked(True)
        title, _kind, subtitle = self.PAGES[index]
        self._page_title.setText(title)
        self._page_subtitle.setText(subtitle)
        self._refresh_icons()

    def _set_theme(self, mode: str) -> None:
        mode = ui_theme.normalize_mode(mode)
        self._theme_mode = mode
        self._theme = ui_theme.apply_theme(QApplication.instance(), mode)
        self._apply_titlebar_theme()
        self._settings.set("theme", mode)
        self._theme_buttons[mode].setChecked(True)
        self._refresh_icons()
        self.status_panel.refresh_buttons()

    def _apply_titlebar_theme(self) -> None:
        """Windows 原生标题栏跟随深/浅主题。Match the native title bar to the theme."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = ctypes.c_void_p(int(self.winId()))
            value = ctypes.c_int(1 if self._theme_mode == "dark" else 0)
            dwmapi = ctypes.windll.dwmapi
            for attribute in (20, 19):
                result = dwmapi.DwmSetWindowAttribute(
                    hwnd, ctypes.c_uint(attribute), ctypes.byref(value),
                    ctypes.c_uint(ctypes.sizeof(value)),
                )
                if result == 0:
                    break
        except Exception:
            pass
