"""
supervisor：basalt 进程树监管（Job Object、状态机、健康探测、控制器）。
supervisor: basalt process-tree supervision (job object, state machine, health,
controller).
"""

from .basalt import BasaltController, ControllerError, ToolResult
from .health import HealthSnapshot, health_url, probe
from .process import ProcessHandle, ProcessTreeManager
from .state import ServerState, StateEvent, StateMachine

__all__ = [
    "BasaltController", "ControllerError", "ToolResult",
    "HealthSnapshot", "health_url", "probe",
    "ProcessHandle", "ProcessTreeManager",
    "ServerState", "StateEvent", "StateMachine",
]

