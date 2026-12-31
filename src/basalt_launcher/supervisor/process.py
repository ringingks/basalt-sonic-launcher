"""
进程树管理：Windows 用 Job Object（关闭句柄即杀全树），POSIX 用新会话 + 进程组信号。
Process tree management: a Windows Job Object (closing the handle kills the whole
tree); on POSIX a new session plus signals to the whole process group.
"""

from __future__ import annotations

import os
import signal
import subprocess

from ..core.nospawn import no_console_kwargs
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import IO

IS_WINDOWS = sys.platform == "win32"

# Windows 常量（仅 win32 路径使用）。Windows constants (win32 path only).
CREATE_NO_WINDOW = 0x08000000
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOBOBJECT_BASIC_LIMIT_INFORMATION_CLASS = 2


def _kernel32():
    """配置好原型的 kernel32；HANDLE 在 64 位下是指针宽度，必须显式声明。
    Configured kernel32; HANDLE is pointer-sized on 64-bit and must be typed."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                            ctypes.c_void_p, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    return k32


@dataclass
class ProcessHandle:
    pid: int
    popen: subprocess.Popen
    job_handle: int | None = None  # Windows：Job Object 句柄。Job Object handle.


class ProcessTreeManager:
    """
    启动一个命令并拥有它的整棵进程树；停止时整树终止。
    Spawns a command and owns its whole process tree; stopping kills the tree.
    """

    def spawn(
        self,
        cmd: list[str],
        cwd: Path | str | None = None,
        env: dict[str, str] | None = None,
        stdout: IO | None = None,
        stderr: IO | None = None,
    ) -> ProcessHandle:
        if IS_WINDOWS:
            return self._spawn_windows(cmd, cwd, env, stdout, stderr)
        popen = subprocess.Popen(
            cmd, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
            start_new_session=True,
        )
        return ProcessHandle(pid=popen.pid, popen=popen)

    def _spawn_windows(self, cmd, cwd, env, stdout, stderr) -> ProcessHandle:
        """
        先创建进程，随即指派进 Job；basalt.exe 之后派生的 python/引擎自动继承 Job。
        Create the process, then assign it to the job; children spawned later inherit it.
        """
        popen = subprocess.Popen(
            cmd, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
            creationflags=CREATE_NO_WINDOW,
        )
        job = self._create_job()
        if job is not None and self._assign(job, popen):
            return ProcessHandle(pid=popen.pid, popen=popen, job_handle=job)
        # 指派失败：退回 taskkill /T 兜底（停止路径已覆盖）。
        # Assignment failed: taskkill /T remains as the stop-path fallback.
        return ProcessHandle(pid=popen.pid, popen=popen)

    def _create_job(self) -> int | None:
        """
        创建带 KILL_ON_JOB_CLOSE 的 Job Object；任何失败返回 None（走 taskkill 兜底）。
        Create a job with KILL_ON_JOB_CLOSE; any failure yields None (taskkill fallback).
        """
        try:
            import ctypes
            from ctypes import wintypes

            class BasicLimit(ctypes.Structure):  # noqa: N801
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.ULONG),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.ULONG),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.ULONG),
                    ("SchedulingClass", wintypes.ULONG),
                ]

            kernel32 = _kernel32()
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                return None
            info = BasicLimit()
            info.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = kernel32.SetInformationJobObject(
                job, JOBOBJECT_BASIC_LIMIT_INFORMATION_CLASS,
                ctypes.byref(info), ctypes.sizeof(info),
            )
            if not ok:
                kernel32.CloseHandle(job)
                return None
            return int(job)
        except Exception:  # noqa: BLE001 - 非 Windows 或 API 异常都走兜底
            return None

    def _assign(self, job: int, popen: subprocess.Popen) -> bool:
        try:
            handle = getattr(popen, "_handle", None)
            if not handle:
                return False
            handle = int(handle)
            return bool(_kernel32().AssignProcessToJobObject(job, handle))
        except Exception:  # noqa: BLE001
            return False

    def stop(self, handle: ProcessHandle, grace: float = 10.0) -> int | None:
        """
        终止整棵树并回收直接子进程；返回退出码（可能为 None）。
        Kill the whole tree and reap the direct child; return its exit code (maybe None).
        """
        already = handle.popen.poll()
        if already is not None:
            return already
        if IS_WINDOWS and handle.job_handle:
            self._close_job(handle)
        elif IS_WINDOWS:
            self._taskkill(handle.pid)
        else:
            self._kill_group(handle.pid, signal.SIGTERM)
        try:
            return handle.popen.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            if IS_WINDOWS:
                self._taskkill(handle.pid)
            else:
                self._kill_group(handle.pid, signal.SIGKILL)
            try:
                return handle.popen.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                return handle.popen.poll()

    def _close_job(self, handle: ProcessHandle) -> None:
        try:
            _kernel32().CloseHandle(handle.job_handle)
        except Exception:  # noqa: BLE001
            pass
        finally:
            handle.job_handle = None

    @staticmethod
    def _taskkill(pid: int) -> None:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15,
                           **no_console_kwargs())
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _kill_group(pid: int, sig: int) -> None:
        try:
            pgid = os.getpgid(pid)
        except (ProcessLookupError, PermissionError):
            return
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass
