"""
环形日志缓冲：核心层写日志，UI 日志页读取快照，核心层因此不依赖 Qt。
Ring-buffer log: the core writes lines, the UI reads snapshots; the core stays Qt-free.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class LogLine:
    ts: float
    level: str
    message: str


class LogRing:
    """
    有界日志环（默认 500 条），线程安全。Bounded log ring (500 lines by default).
    """

    def __init__(self, maxlen: int = 500):
        self._lines: deque[LogLine] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(self, level: str, message: str) -> None:
        with self._lock:
            self._lines.append(LogLine(time.time(), level, message))

    def snapshot(self) -> list[LogLine]:
        with self._lock:
            return list(self._lines)

    def handler(self) -> logging.Handler:
        """
        把 logging 记录转发进环的 Handler。A logging.Handler forwarding records into the ring.
        """
        ring = self

        class _RingHandler(logging.Handler):
            _ring_handler = True

            def emit(self, record: logging.LogRecord) -> None:
                ring.add(record.levelname, record.getMessage())

        return _RingHandler()


def setup_logging(ring: LogRing | None = None, log_file=None) -> LogRing:
    """
    给根 logger 装一个转发 handler（可重复调用，旧 handler 会被替换）。
    Attach a forwarding handler to the root logger; repeated calls replace the old one.
    """
    if ring is None:
        ring = LogRing()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        if getattr(h, "_ring_handler", False):
            root.removeHandler(h)
    root.addHandler(ring.handler())
    ring.add("INFO", "logging initialised")
    return ring

