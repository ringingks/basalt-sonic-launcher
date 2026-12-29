"""
更新检测时机：每天第一次启动面板时检测一次（日期变化即到期），另提供手动检测。
Update-check timing: once per day on first panel launch (due when the date
changes), plus a manual check button.
"""

from __future__ import annotations

import datetime as _dt

from ..core.appstate import AppState

KEY = "last_update_check_date"


class UpdateSchedule:
    """
    记录并判断「今天是否已检测过」。核心层不依赖 Qt。
    Remember and decide whether today already saw a check. Qt-free.
    """

    def __init__(self, app_state: AppState):
        self.app_state = app_state

    def is_due(self, today: str | None = None) -> bool:
        today = today or _dt.date.today().isoformat()
        return self.app_state.get(KEY) != today

    def mark_checked(self, today: str | None = None) -> None:
        self.app_state.set(KEY, today or _dt.date.today().isoformat())
        self.app_state.save()

