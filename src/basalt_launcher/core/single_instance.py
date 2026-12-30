"""单实例互斥锁：跨平台文件锁，防止启动第二个启动器实例。
Single-instance mutex: cross-platform file lock preventing a second launcher.

QLocalServer 命名管道在个别 Windows 环境会失效，故文件锁作为第二道保险：
两道锁任一被占用即视为已有实例在运行。进程退出时文件锁自动释放，无残留。
QLocalServer named pipes can fail on some Windows setups, so the file lock is
a second guard: either lock being held means an instance is already running.
The file lock is released automatically on process exit; no stale leftovers.
"""

from __future__ import annotations

import os
from pathlib import Path


def default_lock_path() -> Path:
    """机器级全局锁路径：与 basalt 主目录无关，不同解压目录也互斥。
    Machine-global lock path: independent of the basalt root so copies
    extracted to different directories still collide.
    """
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return base / "basalt-launcher" / "launcher.lock"


class SingleInstanceLock:
    """文件锁：acquire() 成功才允许继续；release() 或进程退出释放。
    File lock: acquire() must succeed to continue; release() or exit frees it."""

    def __init__(self, path: Path | str):
        self._path = Path(path)
        self._fh = None

    @property
    def path(self) -> Path:
        return self._path

    def acquire(self) -> bool:
        """尝试加锁；已被其他进程占用时返回 False。
        Try to lock; return False when another process holds it."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self._path, "a+", encoding="utf-8")
            self._fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if self._fh is not None:
                self._fh.close()
                self._fh = None
            return False

    def release(self) -> None:
        """释放锁并关闭句柄；重复调用安全。
        Release the lock and close the handle; repeat calls are safe."""
        if self._fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self._fh.close()
        self._fh = None
