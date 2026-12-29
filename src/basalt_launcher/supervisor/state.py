"""
服务器状态机：STOPPED/STARTING/RUNNING/STOPPING/FAILED 及允许的迁移。
Server state machine: STOPPED/STARTING/RUNNING/STOPPING/FAILED with guarded transitions.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable


class ServerState(Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FAILED = "failed"


ALLOWED: dict[ServerState, set[ServerState]] = {
    ServerState.STOPPED: {ServerState.STARTING},
    ServerState.STARTING: {ServerState.RUNNING, ServerState.STOPPING, ServerState.FAILED, ServerState.STOPPED},
    ServerState.RUNNING: {ServerState.STOPPING, ServerState.FAILED},
    ServerState.STOPPING: {ServerState.STOPPED, ServerState.FAILED},
    ServerState.FAILED: {ServerState.STARTING, ServerState.STOPPING},
}


@dataclass(frozen=True)
class StateEvent:
    state: ServerState
    detail: str


class StateMachine:
    """
    带迁移守卫的状态机；on_change 在每次迁移（含 RUNNING 的明细刷新）后调用。
    State machine with guards; on_change fires on each transition, including RUNNING
    detail refreshes.
    """

    def __init__(self, on_change: Callable[[StateEvent], None] | None = None):
        self._state = ServerState.STOPPED
        self._detail = ""
        self._on_change = on_change

    @property
    def state(self) -> ServerState:
        return self._state

    @property
    def detail(self) -> str:
        return self._detail

    def can(self, new: ServerState) -> bool:
        return new in ALLOWED.get(self._state, set())

    def transition(self, new: ServerState, detail: str = "") -> bool:
        """
        执行迁移；非法迁移返回 False。RUNNING 同态迁移仅刷新明细。
        Perform the transition; illegal ones return False. A RUNNING self-transition only
        refreshes the detail.
        """
        if new is self._state:
            if new is ServerState.RUNNING:
                self._detail = detail or self._detail
                if self._on_change is not None:
                    self._on_change(StateEvent(state=new, detail=self._detail))
                return True
            return False
        if not self.can(new):
            return False
        self._state = new
        self._detail = detail
        if self._on_change is not None:
            self._on_change(StateEvent(state=new, detail=detail))
        return True

