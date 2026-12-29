"""
ui.windows：主窗口与各面板——状态 / 配置 / 更新 / 设置 / 日志。
ui.windows: main window and panels - status / config / update / settings / log.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QDesktopServices, QIntValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from ..config import ConfigStore, FlagIndex
from ..core import AppState, BasaltLayout, LogRing
from ..supervisor import BasaltController, ControllerError, ServerState, StateEvent
from ..updater.download import download_asset
from ..updater.install import Installer
from ..updater.releases import (
    parse_manifest, parse_version, select_windows_x64, fetch_latest_release,
)
from ..updater.schedule import UpdateSchedule
from ..updater.verify import verify_manifest


class CoreBridge(QObject):
    """
    核心层到 UI 的事件桥：控制器在后台线程发事件，Qt 以队列连接送达主线程。
    Bridges core-layer events to the UI: the controller emits from a background
    thread; Qt delivers via queued connections on the main thread.
    """

    event = Signal(object)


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


def run_async(fn: Callable, on_done, on_fail, keep: list) -> None:
    """
    把 fn 放进 QThread 执行；keep 列表持有线程防止被回收。
    Run fn on a QThread; the keep list holds the thread against GC.
    """
    thread = QThread()
    worker = _Worker(fn)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.done.connect(on_done)
    worker.failed.connect(on_fail)
    worker.done.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(thread.deleteLater)
    keep.append(thread)
    thread.start()


def _http_get_bytes(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "basalt-launcher"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


STATE_COLORS = {
    ServerState.STOPPED: "#909399",
    ServerState.STARTING: "#e6a23c",
    ServerState.RUNNING: "#67c23a",
    ServerState.STOPPING: "#e6a23c",
    ServerState.FAILED: "#f56c6c",
}


class StatusPanel(QWidget):
    """
    状态面板：启停控制、健康信息、doctor 与 config check 输出。
    Status panel: start/stop controls, health info, doctor and config-check output.
    """

    def __init__(self, ctrl: BasaltController, layout: BasaltLayout,
                 store: ConfigStore, parent: QWidget | None = None):
        super().__init__(parent)
        self._ctrl = ctrl
        self._layout = layout
        self._store = store
        self._threads: list = []
        root = QVBoxLayout(self)
        head = QHBoxLayout()
        self._dot = QLabel("●")
        self._state_label = QLabel("stopped")
        self._detail_label = QLabel("")
        head.addWidget(self._dot)
        head.addWidget(self._state_label)
        head.addWidget(self._detail_label, 1)
        root.addLayout(head)
        self._health_label = QLabel("")
        root.addWidget(self._health_label)
        self._version_label = QLabel("")
        root.addWidget(self._version_label)
        buttons = QHBoxLayout()
        self._btn_start = QPushButton("启动 / Start")
        self._btn_stop = QPushButton("停止 / Stop")
        self._btn_restart = QPushButton("重启 / Restart")
        self._btn_console = QPushButton("打开控制台 / Console")
        self._btn_doctor = QPushButton("doctor")
        self._btn_check = QPushButton("config check")
        for b in (self._btn_start, self._btn_stop, self._btn_restart,
                  self._btn_console, self._btn_doctor, self._btn_check):
            buttons.addWidget(b)
        root.addLayout(buttons)
        self._output = QPlainTextEdit()
        self._output.setReadOnly(True)
        self._output.setMaximumBlockCount(2000)
        root.addWidget(self._output, 1)
        self._btn_start.clicked.connect(self._start)
        self._btn_stop.clicked.connect(self._stop)
        self._btn_restart.clicked.connect(self._restart)
        self._btn_console.clicked.connect(self._open_console)
        self._btn_doctor.clicked.connect(self._doctor)
        self._btn_check.clicked.connect(self._check_config)
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self.refresh_health)
        self._timer.start()
        self.refresh_buttons()

    def refresh_buttons(self) -> None:
        state = self._ctrl.state
        self._dot.setText("●")
        self._dot.setStyleSheet("color: " + STATE_COLORS.get(state, "#909399"))
        self._state_label.setText(state.value)
        self._btn_start.setEnabled(state == ServerState.STOPPED)
        self._btn_stop.setEnabled(state in (ServerState.STARTING, ServerState.RUNNING))
        self._btn_restart.setEnabled(state in (ServerState.STARTING, ServerState.RUNNING))
        running = state in (ServerState.STARTING, ServerState.RUNNING)
        self._btn_doctor.setEnabled(not running)
        self._btn_check.setEnabled(not running)
        self._version_label.setText(
            "当前版本 / installed: " + str(self._ctrl.installed_tag or "无 / none"))

    def apply_event(self, event) -> None:
        self._detail_label.setText(str(getattr(event, "detail", "") or ""))
        self.refresh_buttons()

    def refresh_health(self) -> None:
        snap = self._ctrl.last_health
        if snap is None or not getattr(snap, "reachable", False):
            self._health_label.setText("")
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

    def _start(self) -> None:
        self._ctrl.port = self._config_port()
        try:
            self._ctrl.start()
        except ControllerError as exc:
            QMessageBox.warning(self, "无法启动 / cannot start", str(exc))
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
                  lambda err: self._output.appendPlainText("重启失败 / restart failed: " + err),
                  self._threads)

    def _open_console(self) -> None:
        data = self._store.load() if self._store.path.exists() else {}
        server = (data or {}).get("server") or {}
        port = server.get("web-port") or self._config_port()
        QDesktopServices.openUrl("http://" + self._ctrl.host + ":" + str(port) + "/")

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


class ConfigPanel(QWidget):
    """
    配置面板：models[] 列表 + server/entry 字段表单；保存走 ConfigStore
    （备份、历史、schema 校验），并提示与运行实例的漂移。

    Config panel: models[] list plus server/entry field forms; saving goes through
    ConfigStore (backup, history, schema validation) and warns about drift from the
    running instance.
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
        root = QVBoxLayout(self)
        self._drift_banner = QLabel("⚠ 配置与运行实例不一致，重启 basalt 后生效 / config drifted; restart to apply")
        self._drift_banner.setStyleSheet("color: #e6a23c; background: #fdf6ec; padding: 4px;")
        self._drift_banner.hide()
        root.addWidget(self._drift_banner)
        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("模型列表 / models"))
        self._model_list = QListWidget()
        left.addWidget(self._model_list, 1)
        row = QHBoxLayout()
        btn_add = QPushButton("添加 / Add")
        btn_remove = QPushButton("移除 / Remove")
        row.addWidget(btn_add)
        row.addWidget(btn_remove)
        left.addLayout(row)
        body.addLayout(left)
        self._form_scroll = QScrollArea()
        self._form_scroll.setWidgetResizable(True)
        self._form_host = QWidget()
        self._form_layout = QVBoxLayout(self._form_host)
        self._form_scroll.setWidget(self._form_host)
        body.addWidget(self._form_scroll, 1)
        root.addLayout(body, 1)
        bottom = QHBoxLayout()
        self._status_label = QLabel("")
        bottom.addWidget(self._status_label, 1)
        btn_reload = QPushButton("重新加载 / Reload")
        btn_save = QPushButton("保存 / Save")
        bottom.addWidget(btn_reload)
        bottom.addWidget(btn_save)
        root.addLayout(bottom)
        btn_add.clicked.connect(self._add_model)
        btn_remove.clicked.connect(self._remove_model)
        btn_reload.clicked.connect(self.reload)
        btn_save.clicked.connect(self.save)
        self._model_list.currentRowChanged.connect(lambda _i: self._rebuild_entry_form())
        self._drift_timer = QTimer(self)
        self._drift_timer.setInterval(3000)
        self._drift_timer.timeout.connect(self._refresh_drift)
        self._drift_timer.start()
        self.reload()

    # ---- 数据装载 / data loading ----

    def reload(self) -> None:
        try:
            data = self._store.load()
        except Exception as exc:  # noqa: BLE001
            self._status_label.setText("加载失败 / load failed: " + str(exc))
            return
        self._data = data
        self._model_list.clear()
        for entry in data.get("models") or []:
            if isinstance(entry, dict):
                name = str(entry.get("alias") or entry.get("model") or "?")
                self._model_list.addItem(name)
        if self._model_list.count() > 0:
            self._model_list.setCurrentRow(0)
        self._rebuild_server_form(data.get("server") or {})
        self._rebuild_engine_form(data.get("engine") or {})
        self._rebuild_entry_form()
        self._status_label.setText("已加载 / loaded: " + str(self._store.path))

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
        else:
            edit = QLineEdit()
            edit.setPlaceholderText("" if fm.default is None else str(fm.default))
            if current is not None:
                edit.setText(str(current))
            widget = edit
        note = fm.help or ""
        if fm.by_hand:
            note += " [by_hand：上游要求人工处理 / upstream marks this manual]"
        widget.setToolTip(note)
        return widget

    def _collect(self, widgets: dict[str, QWidget]) -> dict:
        out: dict = {}
        for name, widget in widgets.items():
            if isinstance(widget, QCheckBox):
                out[name] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                out[name] = widget.currentText()
            else:
                text = widget.text().strip()
                if text:
                    out[name] = _coerce(text)
        return out

    def _rebuild_server_form(self, server_data: dict) -> None:
        self._clear_form()
        group = QGroupBox("server 块 / server block")
        form = QFormLayout(group)
        for name in self._index.keys_of_scope("server", ("server",)):
            fm = self._index.field_meta("server", name)
            if fm is None:
                continue
            widget = self._make_widget(fm, server_data.get(name))
            form.addRow(fm.label, widget)
            self._server_widgets[name] = widget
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
        for name in keys:
            fm = self._index.field_meta("engine", name)
            if fm is None:
                continue
            widget = self._make_widget(fm, engine_data.get(name))
            form.addRow(fm.label, widget)
            self._engine_widgets[name] = widget
        insert_at = max(self._form_layout.count() - 1, 0)
        self._form_layout.insertWidget(insert_at, group)

    def _rebuild_entry_form(self) -> None:
        if self._entry_group is not None:
            idx = self._form_layout.indexOf(self._entry_group)
            if idx >= 0:
                self._form_layout.removeWidget(self._entry_group)
            self._entry_group.deleteLater()
            self._entry_group = None
        entries = self._data.get("models") or []
        row = self._model_list.currentRow()
        entry_data = entries[row] if 0 <= row < len(entries) and isinstance(entries[row], dict) else {}
        group = QGroupBox("模型条目 / model entry" + ("" if entry_data else "（先添加模型）"))
        form = QFormLayout(group)
        self._entry_widgets = {}
        for name in self._index.keys_of_scope("server", ("entry", "model-entry")):
            fm = self._index.field_meta("server", name)
            if fm is None:
                continue
            widget = self._make_widget(fm, entry_data.get(name))
            form.addRow(fm.label, widget)
            self._entry_widgets[name] = widget
        insert_at = max(self._form_layout.count() - 1, 0)
        self._form_layout.insertWidget(insert_at, group)
        self._entry_group = group

    def _clear_form(self) -> None:
        while self._form_layout.count():
            item = self._form_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._server_widgets = {}
        self._engine_widgets = {}
        self._entry_group = None

    # ---- 模型增删 / model add & remove ----

    def _add_model(self) -> None:
        path, ok = QInputDialog.getText(self, "添加模型 / add model",
                                        ".basalt 文件路径 / path to .basalt file:")
        if not ok or not path.strip():
            return
        alias, ok2 = QInputDialog.getText(self, "添加模型 / add model",
                                          "别名（可留空）/ alias (may be empty):")
        if not ok2:
            return
        entry: dict = {"model": path.strip()}
        if alias.strip():
            entry["alias"] = alias.strip()
        data = self._store.load()
        data.setdefault("models", []).append(entry)
        self._store.save(data, reason="add model")
        self.reload()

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
        self._refresh_drift()

    def _refresh_drift(self) -> None:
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
        self._installed_label = QLabel("")
        root.addWidget(self._installed_label)
        self._latest_label = QLabel("")
        root.addWidget(self._latest_label)
        self._summary_label = QLabel("")
        self._summary_label.setWordWrap(True)
        root.addWidget(self._summary_label)
        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.hide()
        root.addWidget(self._progress)
        row = QHBoxLayout()
        self._btn_check = QPushButton("立即检测 / Check now")
        self._btn_install = QPushButton("安装并重启 / Install & restart")
        self._btn_install.setEnabled(False)
        row.addWidget(self._btn_check)
        row.addWidget(self._btn_install)
        row.addStretch(1)
        root.addLayout(row)
        self._status_label = QLabel("")
        self._status_label.setWordWrap(True)
        root.addWidget(self._status_label)
        self._btn_check.clicked.connect(self.check_now)
        self._btn_install.clicked.connect(self._install)
        self.refresh_installed()

    def refresh_installed(self) -> None:
        self._installed_label.setText(
            "当前版本 / installed: " + str(self._ctrl.installed_tag or "无 / none"))

    def check_now(self) -> None:
        self._set_status("检测中… / checking…")
        self._btn_check.setEnabled(False)
        run_async(self._check_task, self._on_checked, self._on_failed, self._threads)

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
        self._latest_label.setText("最新 stable / latest: " + info.tag + "（" + info.published_at[:10] + "）")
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
        installer = Installer(self._layout, self._ctrl, self._app_state)
        run_async(lambda _w: installer.install(tag, archive, restart=True),
                  lambda outcome: self._on_installed(outcome),
                  lambda err: self._on_install_failed(err), self._threads)

    def _on_installed(self, outcome) -> None:
        self.refresh_installed()
        self._btn_install.setEnabled(False)
        self._set_status(str(getattr(outcome, "message", outcome)))

    def _on_install_failed(self, err: str) -> None:
        self._btn_install.setEnabled(True)
        self._set_status("安装失败（已回滚）/ install failed (rolled back): " + err)

    def _set_status(self, text: str) -> None:
        self._status_label.setText(text)


class SettingsPanel(QWidget):
    """
    设置面板：退出策略、启动超时、轮询间隔、安装根目录（只读展示）。
    Settings panel: quit policy, startup timeout, poll interval, install root (read-only).
    """

    def __init__(self, settings, layout: BasaltLayout, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        form = QFormLayout()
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
        form.addRow(QLabel("安装根目录 / install root:"), QLabel(str(layout.root)))
        root.addLayout(form)
        root.addStretch(1)


class LogPanel(QWidget):
    """
    日志面板：应用日志环的只读视图。Read-only view of the app log ring.
    """

    def __init__(self, ring: LogRing, parent: QWidget | None = None):
        super().__init__(parent)
        self._ring = ring
        root = QVBoxLayout(self)
        self._view = QPlainTextEdit()
        self._view.setReadOnly(True)
        self._view.setMaximumBlockCount(500)
        root.addWidget(self._view)
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()

    def _refresh(self) -> None:
        try:
            snapshot = self._ring.snapshot()
        except Exception:  # noqa: BLE001
            return
        lines = ["[" + line.level + "] " + line.message for line in snapshot[-200:]]
        if lines:
            self._view.setPlainText(chr(10).join(lines))


class MainWindow(QWidget):
    """
    主窗口：五个面板的容器；事件桥连到状态面板。
    Main window: container for the five panels; the event bridge feeds the status panel.
    """

    def __init__(self, layout, store, index, ctrl, app_state, settings, ring, bridge, schedule):
        super().__init__()
        self.setWindowTitle("Basalt Launcher 0.1.0")
        self.resize(860, 640)
        tabs = QTabWidget()
        self.status_panel = StatusPanel(ctrl, layout, store)
        self.config_panel = ConfigPanel(store, index, ctrl)
        self.update_panel = UpdatePanel(layout, app_state, ctrl, schedule)
        self.settings_panel = SettingsPanel(settings, layout)
        self.log_panel = LogPanel(ring)
        tabs.addTab(self.status_panel, "状态 / Status")
        tabs.addTab(self.config_panel, "配置 / Config")
        tabs.addTab(self.update_panel, "更新 / Update")
        tabs.addTab(self.settings_panel, "设置 / Settings")
        tabs.addTab(self.log_panel, "日志 / Log")
        root = QVBoxLayout(self)
        root.addWidget(tabs)
        bridge.event.connect(self.status_panel.apply_event)
