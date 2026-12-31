"""
ui.theme：参考 ComfyUI-Mie-Package-Launcher 风格的配色、QSS 与运行时图标。
ui.theme: palette, QSS and runtime-drawn icons inspired by ComfyUI-Mie-Package-Launcher.

只用 PySide6 的 QtCore/QtGui/QtWidgets，不依赖 QtSvg 或外部图标资源；
icon 全部用 QPainter 绘制，避免冻结包缺插件。
Only QtCore/QtGui/QtWidgets are used; no QtSvg or external icon plugin in frozen builds.
"""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)

from ..core.paths import package_data_dir

DARK: dict[str, str] = {
    "root_bg": "#111827",
    "content_bg": "#1F2937",
    "card_bg": "#1F2937",
    "card_border": "#374151",
    "sidebar_grad_top": "#1F2937",
    "sidebar_grad_bottom": "#111827",
    "sidebar_border": "rgba(255, 255, 255, 0.06)",
    "sidebar_text": "#FFFFFF",
    "sidebar_text_muted": "#9CA3AF",
    "label": "#E5E7EB",
    "label_muted": "#9CA3AF",
    "label_dim": "#6B7280",
    "group_bg": "rgba(0, 0, 0, 0.20)",
    "group_border": "#374151",
    "group_title": "#E5E7EB",
    "input_bg": "rgba(0, 0, 0, 0.30)",
    "input_border": "#4B5563",
    "input_text": "#E5E7EB",
    "input_readonly_bg": "#1F2937",
    "input_readonly_text": "#9CA3AF",
    "primary_bg": "#7F56D9",
    "primary_hover": "#9E77ED",
    "primary_pressed": "#53389E",
    "btn_secondary_bg": "rgba(255, 255, 255, 0.05)",
    "btn_secondary_border": "#4B5563",
    "btn_secondary_text": "#E5E7EB",
    "btn_secondary_pressed": "rgba(255, 255, 255, 0.10)",
    "btn_ghost_border": "rgba(255, 255, 255, 0.12)",
    "btn_ghost_text": "#E5E7EB",
    "btn_disabled_bg": "rgba(255, 255, 255, 0.03)",
    "btn_disabled_border": "#2B3442",
    "btn_disabled_text": "#6B7280",
    "accent": "#6366F1",
    "accent_hover": "#5258CF",
    "nav_hover": "rgba(255, 255, 255, 0.06)",
    "nav_active": "#7F56D9",
    "theme_switch_bg": "rgba(0, 0, 0, 0.20)",
    "selection_bg": "#4B3A6E",
    "selection_text": "#FFFFFF",
    "scroll_handle": "#526078",
    "scroll_handle_hover": "#71809A",
    "log_bg": "#0B1220",
    "log_text": "#D1D5DB",
    "warning_bg": "#473820",
    "warning_text": "#FDE68A",
    "warning_border": "#6B4E1F",
}

LIGHT: dict[str, str] = {
    "root_bg": "#F8FAFC",
    "content_bg": "#FFFFFF",
    "card_bg": "#FFFFFF",
    "card_border": "#E5E7EB",
    "sidebar_grad_top": "#F1F5F9",
    "sidebar_grad_bottom": "#E2E8F0",
    "sidebar_border": "#E5E7EB",
    "sidebar_text": "#1F2937",
    "sidebar_text_muted": "#4B5563",
    "label": "#0F172A",
    "label_muted": "#4B5563",
    "label_dim": "#64748B",
    "group_bg": "#F1F5F9",
    "group_border": "#CBD5E1",
    "group_title": "#0F172A",
    "input_bg": "#FFFFFF",
    "input_border": "#94A3B8",
    "input_text": "#0F172A",
    "input_readonly_bg": "#F1F5F9",
    "input_readonly_text": "#475569",
    "primary_bg": "#7F56D9",
    "primary_hover": "#9E77ED",
    "primary_pressed": "#53389E",
    "btn_secondary_bg": "#F3F4F6",
    "btn_secondary_border": "#94A3B8",
    "btn_secondary_text": "#1F2937",
    "btn_secondary_pressed": "#E5E7EB",
    "btn_ghost_border": "rgba(0, 0, 0, 0.10)",
    "btn_ghost_text": "#1F2937",
    "btn_disabled_bg": "#F3F4F6",
    "btn_disabled_border": "#E5E7EB",
    "btn_disabled_text": "#94A3B8",
    "accent": "#6366F1",
    "accent_hover": "#5258CF",
    "nav_hover": "rgba(0, 0, 0, 0.05)",
    "nav_active": "#7F56D9",
    "theme_switch_bg": "#FFFFFF",
    "selection_bg": "#E8DDF9",
    "selection_text": "#25163B",
    "scroll_handle": "#8995AA",
    "scroll_handle_hover": "#637189",
    "log_bg": "#0F172A",
    "log_text": "#E5E7EB",
    "warning_bg": "#FEF3C7",
    "warning_text": "#854D0E",
    "warning_border": "#F5D78E",
}


def normalize_mode(mode) -> str:
    """归一化主题名。Normalize the theme name."""
    return "light" if str(mode).strip().lower() in ("light", "亮色", "浅色") else "dark"


class Theme:
    """当前主题的颜色集合。Color set of the active theme."""

    def __init__(self, mode: str = "dark"):
        self.mode = normalize_mode(mode)
        self.is_dark = self.mode == "dark"
        self.colors = dict(DARK if self.is_dark else LIGHT)

    def __getitem__(self, key: str) -> str:
        return self.colors[key]

    def get(self, key: str, default: str = "") -> str:
        return self.colors.get(key, default)


def theme_for(mode: str = "dark") -> Theme:
    return Theme(mode)


QSS_TEMPLATE = r"""
* { outline: 0; }
QWidget { color: @label@; font-size: 13px; }
QWidget#root, QMainWindow { background: @root_bg@; }
QWidget#content { background: @root_bg@; }
QStackedWidget { background: transparent; border: none; }
QStackedWidget > QWidget { background: transparent; }
QLabel { background: transparent; }

QFrame#sidebar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 @sidebar_grad_top@, stop:1 @sidebar_grad_bottom@);
    border-right: 1px solid @sidebar_border@;
}
QLabel#brandTitle { color: @sidebar_text@; font-size: 19px; font-weight: 700; }
QLabel#brandSubtitle { color: @sidebar_text_muted@; font-size: 11px; }
QLabel#navSection { color: @sidebar_text_muted@; font-size: 10px; font-weight: 600; letter-spacing: 1px; }
QPushButton#navButton {
    background: transparent; color: @sidebar_text@;
    border: none; border-radius: 10px; text-align: left;
    padding: 9px 14px; font-size: 13px;
}
QPushButton#navButton:hover { background: @nav_hover@; }
QPushButton#navButton:checked { background: @nav_active@; color: #FFFFFF; font-weight: 600; }
QFrame#themeSwitch {
    background: @theme_switch_bg@; border: 1px solid @sidebar_border@; border-radius: 10px;
}
QPushButton#themeButton {
    background: transparent; border: none; border-radius: 8px;
    padding: 6px 8px; color: @sidebar_text_muted@; font-size: 12px;
}
QPushButton#themeButton:hover { background: @nav_hover@; color: @sidebar_text@; }
QPushButton#themeButton:checked { background: @primary_bg@; color: #FFFFFF; font-weight: 600; }
QLabel#sidebarVersion { color: @sidebar_text_muted@; font-size: 11px; }

QLabel#pageTitle { font-size: 22px; font-weight: 700; color: @label@; }
QLabel#pageSubtitle { font-size: 12px; color: @label_muted@; }

QFrame#card { background: @card_bg@; border: 1px solid @card_border@; border-radius: 12px; }
QLabel#cardTitle { font-size: 15px; font-weight: 700; color: @label@; }
QLabel#cardSubtitle { font-size: 12px; color: @label_muted@; }

QFrame#heroCard { border-radius: 14px; border: 1px solid transparent; }
QFrame#heroCard[state="stopped"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4B5563, stop:1 #374151);
}
QFrame#heroCard[state="starting"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #65A30D, stop:1 #36530B);
}
QFrame#heroCard[state="stopping"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #AEBB4E, stop:1 #7E8A3A);
}
QFrame#heroCard[state="running"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #16A34A, stop:1 #166534);
}
QFrame#heroCard[state="failed"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #EF4444, stop:1 #B91C1C);
}
QLabel#heroCaption { color: rgba(255, 255, 255, 0.78); font-size: 11px; font-weight: 600; letter-spacing: 1px; }
QLabel#heroState { color: #FFFFFF; font-size: 26px; font-weight: 700; }
QLabel#heroDetail { color: rgba(255, 255, 255, 0.88); font-size: 12px; }
QFrame#webuiPanel { background: #0D1117; border: 1px solid #21262D; border-radius: 10px; }
QLabel#webuiHead { color: #7D8590; font-size: 10px; letter-spacing: 1px; }
QLabel#webuiNum { color: #E6EDF3; font-size: 24px; font-weight: 700; }
QLabel#webuiUnit { color: #7D8590; font-size: 10px; }
QLabel#webuiSub { color: #7D8590; font-size: 9px; }
QLabel#heroHealth { color: rgba(255, 255, 255, 0.92); font-size: 12px; font-weight: 500; }
QLabel#heroDot { color: #FFFFFF; font-size: 14px; }

QPushButton {
    background: @btn_secondary_bg@; color: @btn_secondary_text@;
    border: 1px solid @btn_secondary_border@; border-radius: 8px;
    padding: 7px 14px; font-size: 13px; font-weight: 500;
}
QPushButton:hover { border-color: @accent@; }
QPushButton:pressed { background: @btn_secondary_pressed@; }
QPushButton:disabled {
    color: @btn_disabled_text@; border-color: @btn_disabled_border@; background: @btn_disabled_bg@;
}
QPushButton#primaryButton {
    background: @primary_bg@; color: #FFFFFF; border: 1px solid @primary_bg@; font-weight: 600;
}
QPushButton#primaryButton:hover { background: @primary_hover@; border-color: @primary_hover@; }
QPushButton#primaryButton:pressed { background: @primary_pressed@; }
QPushButton#primaryButton:disabled {
    background: @btn_disabled_bg@; border-color: @btn_disabled_border@; color: @btn_disabled_text@;
}
QPushButton#ghostButton { background: transparent; border: 1px solid @btn_ghost_border@; color: @btn_ghost_text@; }
QPushButton#ghostButton:hover { background: @nav_hover@; }

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit, QListWidget {
    background: @input_bg@; color: @input_text@;
    border: 1px solid @input_border@; border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: @accent@; selection-color: #FFFFFF;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus, QListWidget:focus {
    border-color: @accent@;
}
QLineEdit#pathField { background: @input_readonly_bg@; color: @input_readonly_text@; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    color: @btn_disabled_text@; background: @input_readonly_bg@;
}
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url("@chevron_icon@"); width: 10px; height: 6px; }
QComboBox QAbstractItemView {
    background: @content_bg@; color: @label@; border: 1px solid @card_border@;
    selection-background-color: @accent@; selection-color: #FFFFFF; outline: 0; padding: 4px;
}
QSpinBox::up-button, QSpinBox::down-button { width: 18px; background: transparent; border: none; }
QSpinBox::up-arrow { image: url("@chevron_up_icon@"); width: 8px; height: 5px; }
QSpinBox::down-arrow { image: url("@chevron_icon@"); width: 8px; height: 5px; }

QCheckBox { spacing: 8px; color: @label@; }
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid @input_border@; border-radius: 4px;
    background: @input_bg@;
}
QCheckBox::indicator:hover { border-color: @accent@; }
QCheckBox::indicator:checked { background: @accent@; border-color: @accent@; image: url("@check_icon@"); }

QGroupBox {
    background: @group_bg@; border: 1px solid @group_border@; border-radius: 10px;
    margin-top: 16px; padding: 14px 12px 10px 12px; font-weight: 600; color: @group_title@;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: @group_title@; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QWidget#formHost { background: transparent; }
QListWidget { outline: 0; }
QListWidget::item { padding: 7px 8px; border-radius: 6px; margin: 1px 0; }
QListWidget::item:hover { background: @nav_hover@; }
QListWidget::item:selected { background: @selection_bg@; color: @selection_text@; }

QProgressBar {
    background: @group_bg@; border: 1px solid @group_border@; border-radius: 5px;
    text-align: center; color: @label_muted@; min-height: 12px; max-height: 12px; font-size: 10px;
}
QProgressBar::chunk { background: @accent@; border-radius: 5px; }
QPlainTextEdit#console {
    background: @log_bg@; color: @log_text@; border: 1px solid @card_border@;
    border-radius: 8px; padding: 8px;
    font-family: Consolas, "Cascadia Mono", "Courier New", monospace; font-size: 12px;
}
QLabel#statusText { color: @label_muted@; font-size: 12px; }
QLabel#warningBanner {
    background: @warning_bg@; color: @warning_text@; border: 1px solid @warning_border@;
    border-radius: 8px; padding: 7px 10px;
}
QLabel#versionValue { font-size: 15px; font-weight: 700; color: @label@; }
QLabel#metaValue { color: @label@; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: @scroll_handle@; border-radius: 4px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: @scroll_handle_hover@; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: @scroll_handle@; border-radius: 4px; min-width: 24px; }
QScrollBar::handle:horizontal:hover { background: @scroll_handle_hover@; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

QToolTip {
    background: @content_bg@; color: @label@; border: 1px solid @card_border@; padding: 4px;
}
QMenu { background: @content_bg@; color: @label@; border: 1px solid @card_border@; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 4px; }
QMenu::item:selected { background: @nav_hover@; }
QDialog { background: @root_bg@; }
QMessageBox { background: @content_bg@; }
QMessageBox QLabel { color: @label@; }
QProgressDialog { background: @content_bg@; }
QProgressDialog QLabel { color: @label@; }
"""


def _asset(name: str) -> str:
    """包内 UI 资源（用于 QSS 的 PNG）。Bundled UI asset path for QSS."""
    return (package_data_dir() / "ui" / name).as_posix()


def build_stylesheet(theme: Theme) -> str:
    """把主题 token 替换进 QSS 模板。Substitute theme tokens into the QSS template."""
    tokens: dict[str, str] = dict(theme.colors)
    suffix = "gray" if theme.is_dark else "slate"
    tokens["chevron_icon"] = _asset("chevron-down-" + suffix + ".png")
    tokens["chevron_up_icon"] = _asset("chevron-up-" + suffix + ".png")
    tokens["check_icon"] = _asset("check.png")
    qss = QSS_TEMPLATE
    for key in sorted(tokens, key=len, reverse=True):
        qss = qss.replace("@" + key + "@", str(tokens[key]))
    return qss


def apply_theme(app, mode: str = "dark") -> Theme:
    """应用主题到 QApplication 并返回 Theme。Apply and return the active theme."""
    theme = theme_for(mode)
    if app is not None:
        app.setStyleSheet(build_stylesheet(theme))
    return theme


# ---- 运行时图标 / runtime-drawn icons ----

def _icon_pixmap(draw, color: str, size: int = 48) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(size / 24.0, size / 24.0)
    draw(painter, QColor(color))
    painter.end()
    return pixmap


def _pen(color: QColor, width: float = 1.8) -> QPen:
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _draw_nav(kind: str, painter: QPainter, color: QColor) -> None:
    painter.setPen(_pen(color))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "status":
        path = QPainterPath()
        path.moveTo(2.5, 12)
        path.lineTo(7.5, 12)
        path.lineTo(10.0, 6.5)
        path.lineTo(13.5, 17.5)
        path.lineTo(16.0, 12)
        path.lineTo(21.5, 12)
        painter.drawPath(path)
    elif kind == "config":
        for y in (6, 12, 18):
            painter.drawLine(QPointF(3, y), QPointF(21, y))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(8, 6), 2.3, 2.3)
        painter.drawEllipse(QPointF(15, 12), 2.3, 2.3)
        painter.drawEllipse(QPointF(11, 18), 2.3, 2.3)
    elif kind == "update":
        painter.drawArc(QRectF(4, 4, 16, 16), 60 * 16, 260 * 16)
        painter.drawLine(QPointF(16.2, 3.4), QPointF(20.2, 6.6))
        painter.drawLine(QPointF(20.2, 6.6), QPointF(15.8, 7.4))
    elif kind == "settings":
        painter.drawEllipse(QPointF(12, 12), 4.0, 4.0)
        for index in range(8):
            angle = index * math.pi / 4.0
            x1 = 12 + 6.2 * math.cos(angle)
            y1 = 12 + 6.2 * math.sin(angle)
            x2 = 12 + 9.3 * math.cos(angle)
            y2 = 12 + 9.3 * math.sin(angle)
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif kind == "log":
        painter.drawRoundedRect(QRectF(4, 3, 16, 18), 2, 2)
        for y, x2 in ((8, 16), (12, 16), (16, 13)):
            painter.drawLine(QPointF(8, y), QPointF(x2, y))
    elif kind == "check":
        # 自检图标：圆圈 + 对勾 / circle with a check mark
        painter.drawEllipse(QPointF(12, 12), 8.0, 8.0)
        path = QPainterPath()
        path.moveTo(8.2, 12.2)
        path.lineTo(11.0, 15.0)
        path.lineTo(16.0, 9.2)
        painter.drawPath(path)
    elif kind == "moon":
        outer = QPainterPath()
        outer.addEllipse(QRectF(4, 3, 16, 18))
        inner = QPainterPath()
        inner.addEllipse(QRectF(9.5, 0.5, 15, 16))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPath(outer.subtracted(inner))
    elif kind == "sun":
        painter.drawEllipse(QPointF(12, 12), 4.2, 4.2)
        for index in range(8):
            angle = index * math.pi / 4.0
            painter.drawLine(
                QPointF(12 + 6.4 * math.cos(angle), 12 + 6.4 * math.sin(angle)),
                QPointF(12 + 9.2 * math.cos(angle), 12 + 9.2 * math.sin(angle)),
            )
    else:
        painter.drawEllipse(QPointF(12, 12), 8.0, 8.0)


def nav_icon(kind: str, color: str) -> QIcon:
    """导航/主题按钮的线条图标。Line icon for navigation and theme buttons."""
    return QIcon(_icon_pixmap(lambda p, c: _draw_nav(kind, p, c), color))


def app_pixmap(size: int = 64) -> QPixmap:
    """应用图标：紫色圆角底 + 白色 B（运行时绘制，无外部资源）。"""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#9E77ED"))
    gradient.setColorAt(1.0, QColor("#53389E"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    margin = max(1, round(size * 0.04))
    radius = size * 0.24
    painter.drawRoundedRect(
        QRectF(margin, margin, size - 2 * margin, size - 2 * margin), radius, radius
    )
    painter.setPen(QColor("#FFFFFF"))
    font = painter.font()
    font.setBold(True)
    font.setPixelSize(max(8, int(size * 0.58)))
    painter.setFont(font)
    painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "B")
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    """应用/托盘图标。Application/tray icon."""
    return QIcon(app_pixmap(64))
