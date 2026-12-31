from __future__ import annotations

import sys
import time
from collections import deque

from PySide6.QtCore import QRectF, QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QPen, QFont, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..core import webui_stats
from ..supervisor import ServerState
from ..supervisor.health import health_url, probe

IS_WINDOWS = sys.platform == "win32"
BG = QColor(13, 17, 23)
FG = QColor(230, 237, 243)
MUT = QColor(125, 133, 144)
TRACK = QColor(38, 44, 51)


def mono_font(size: float, bold: bool = False) -> QFont:
    f = QFont("Consolas" if IS_WINDOWS else "DejaVu Sans Mono")
    f.setPointSizeF(size)
    f.setBold(bold)
    return f


class UsedBar(QWidget):
    """单段已用条：亮段=已用，空轨=余量 / single-segment used bar."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._frac = 0.0
        self.setFixedHeight(10)
        self.setMinimumWidth(160)

    def set_frac(self, frac: float) -> None:
        self._frac = max(0.0, min(1.0, frac))
        self.update()

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rr = QRectF(self.rect())
        rr.setHeight(6)
        rr.moveCenter(self.rect().center())
        p.setPen(Qt.NoPen)
        p.setBrush(TRACK)
        p.drawRoundedRect(rr, 3, 3)
        w1 = self._frac * rr.width()
        p.setBrush(FG)
        p.drawRoundedRect(QRectF(rr.left(), rr.top(), w1, rr.height()), 3, 3)


class Spark(QWidget):
    """迷你趋势线：最近 N 采样折线 / mini sparkline of recent samples."""

    def __init__(self, tick: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._data: deque = deque(maxlen=40)
        self._tick = tick
        self.setMinimumHeight(56)

    def push(self, value: float) -> None:
        self._data.append(float(value))
        self.update()

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        p.setFont(mono_font(8))
        p.setPen(MUT)
        p.drawText(r.right() - 36, 10, self._tick)
        n = len(self._data)
        if n < 2:
            return
        peak = max(max(self._data), 1.0)
        pts = [
            QPointF(
                r.left() + i * (r.width() - 40) / (n - 1),
                r.bottom() - 4 - (v / peak) * (r.height() - 22),
            )
            for i, v in enumerate(self._data)
        ]
        pen = QPen(QColor(201, 209, 217), 1.5)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPolyline(pts)


class EngineMetricsPanel(QFrame):
    """basalt webui 风格指标面板：解码/预填充/专家三栏。
    轮询间隔由设置 engine_poll_interval_sec 控制（1/3/5/15/30/60s 单选）。
    Webui-style metrics panel; poll cadence from engine_poll_interval_sec setting."""

    def __init__(self, ctrl, settings=None, parent: QWidget | None = None):
        super().__init__(parent)
        self._ctrl = ctrl
        self._settings = settings
        self.setObjectName("webuiPanel")
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(8)
        self._head = QLabel("引擎指标 / Engine metrics")
        self._head.setObjectName("webuiHead")
        self._head.setFont(mono_font(9))
        root.addWidget(self._head)
        cols = QHBoxLayout()
        cols.setSpacing(24)
        self._decode_num = self._big(cols, "解码  上次请求", "tok/s", "500")
        self._prefill_num = self._big(cols, "预填充  上次请求", "tok/s", "20k")
        self._expert_num = self._big(cols, "专家  routed", "experts", "")
        root.addLayout(cols)
        self._cap = QLabel("")
        self._cap.setObjectName("webuiSub")
        self._cap.setFont(mono_font(8))
        root.addWidget(self._cap)
        self._timer = QTimer(self)
        self._run_since: float | None = None
        self._last_poll = 0.0
        self._threads: list = []
        self._probe_cache: tuple = (0.0, False)
        self._probe_busy = False
        # 1s 心跳，内部按设置间隔门控 / 1s heartbeat gated by setting interval
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

    def _big(self, cols: QHBoxLayout, title: str, unit: str, tick: str):
        box = QVBoxLayout()
        box.setSpacing(4)
        t = QLabel(title)
        t.setObjectName("webuiHead")
        t.setFont(mono_font(9))
        box.addWidget(t)
        row = QHBoxLayout()
        row.setSpacing(6)
        num = QLabel("—")
        num.setObjectName("webuiNum")
        num.setFont(mono_font(24, True))
        u = QLabel(unit)
        u.setObjectName("webuiUnit")
        u.setFont(mono_font(10))
        u.setAlignment(Qt.AlignBottom)
        row.addWidget(num)
        row.addWidget(u)
        row.addStretch(1)
        box.addLayout(row)
        sub = QLabel("")
        sub.setObjectName("webuiSub")
        sub.setFont(mono_font(9))
        box.addWidget(sub)
        self._subs = self._subs if hasattr(self, "_subs") else {}
        if tick == "500":
            viz: QWidget = Spark("500")
            self._spark_decode = viz
        elif tick == "20k":
            viz = Spark("20k")
            self._spark_prefill = viz
        else:
            viz = QWidget()
            viz.setMinimumHeight(56)
        box.addWidget(viz, 1)
        self._subs[title] = sub
        cols.addLayout(box, 1)
        return num

    def _url(self) -> str:
        override = self._ctrl.app_state.get("webui_stats_url")
        if override:
            return str(override)
        return "http://127.0.0.1:" + str(self._ctrl.port) + "/api/state/stream"

    def _running(self) -> bool:
        """basalt 是否在跑：状态机优先，健康探针异步缓存，不阻塞 UI。
        State machine first; health probe async with cache, never blocks UI."""
        if self._ctrl.state in (ServerState.STARTING, ServerState.RUNNING):
            return True
        self._kick_probe()
        return self._probe_cache[1]

    def _kick_probe(self) -> None:
        ts, _val = self._probe_cache
        if self._probe_busy or time.time() - ts < 2.0:
            return
        self._probe_busy = True
        from .windows import run_async  # 延迟导入避免循环 / lazy import, no cycle
        run_async(lambda w: self._probe_task(),
                  lambda ok: self._set_probe(ok),
                  lambda err: self._set_probe(False),
                  self._threads)

    def _probe_task(self):
        try:
            snap = probe(health_url(self._ctrl.host, self._ctrl.port), timeout=0.8)
            return bool(getattr(snap, "reachable", False))
        except Exception:  # noqa: BLE001
            return False

    def _set_probe(self, ok) -> None:
        self._probe_cache = (time.time(), bool(ok))
        self._probe_busy = False

    def _on_tick(self) -> None:
        now = time.time()
        interval = 3.0
        if self._settings is not None:
            interval = max(1.0, float(self._settings.get("engine_poll_interval_sec") or 3))
        if now - self._last_poll < interval:
            return
        self._last_poll = now
        self._poll()

    def _poll(self) -> None:
        now = time.time()
        # basalt 正常运行 15 秒后才开始轮询 / polling starts 15s after running begins
        if not self._running():
            self._run_since = None
            self._head.setText("引擎指标 / Engine metrics（basalt 未运行）")
            self._dash("basalt 未运行 / basalt not running")
            return
        if self._run_since is None:
            self._run_since = now
        if now - self._run_since < 15:
            self._head.setText("引擎指标 / Engine metrics（启动中，15s 后轮询）")
            self._dash("basalt 启动中，15s 后开始轮询 / polling starts 15s after start")
            return
        url = self._url()
        try:
            payload = webui_stats.fetch_stream_event(url, timeout=1.5)
        except Exception:  # noqa: BLE001
            payload = None
        if payload is None:
            self._dash("统计接口不可达 / stats endpoint unreachable: " + url)
            return
        vals = webui_stats.parse_webui_stats(payload)
        self._apply(vals, url)

    def _dash(self, reason: str) -> None:
        self._decode_num.setText("—")
        self._prefill_num.setText("—")
        self._expert_num.setText("—")
        for sub in self._subs.values():
            sub.setText("")
        self._cap.setText(reason)

    def _interval_text(self) -> int:
        if self._settings is not None:
            return int(self._settings.get("engine_poll_interval_sec") or 3)
        return 3

    def _apply(self, vals: dict, url: str) -> None:
        self._head.setText(
            "引擎指标 / Engine metrics（basalt webui · 轮询 "
            + str(self._interval_text()) + "s）")
        dec = vals.get("decode_tps")
        pre = vals.get("prefill_tps")
        exp = vals.get("expert_count")
        slots = vals.get("slots_busy")
        cache = vals.get("cache_pct")
        self._decode_num.setText("—" if dec is None else f"{dec:,.1f}")
        self._prefill_num.setText("—" if pre is None else f"{pre:,.0f}")
        self._expert_num.setText("—" if exp is None else f"{exp:,.0f}")
        if dec is not None:
            self._spark_decode.push(dec)
        if pre is not None:
            self._spark_prefill.push(pre)
        self._subs["解码  上次请求"].setText(
            "" if slots is None else f"{slots:.0f} 个槽位 · 忙")
        self._subs["预填充  上次请求"].setText(
            "" if cache is None else f"{cache:.0f}% 已缓存")
        self._subs["专家  routed"].setText("engine.expert_total")
        self._cap.setText("数据源 " + url + " · " + time.strftime("%H:%M:%S"))
