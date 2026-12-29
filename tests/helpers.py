"""共享测试助手。Shared test helpers."""

from __future__ import annotations

import os
import shlex
import socket
import sys
import time
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def stub_exec_line() -> str:
    """把 basalt 命令转发到桩模块的 exec 行。The exec line forwarding to the stub."""
    return "exec " + shlex.quote(sys.executable) + " -m basalt_launcher.stub.basalt_stub \"$@\""


def make_stub_wrapper(bin_dir: Path) -> Path:
    """在 bin_dir 放一个 sh 包装器，把 basalt 命令转发到桩模块。
    Drop an sh wrapper in bin_dir forwarding the basalt command to the stub.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / "basalt"
    wrapper.write_text("#!/bin/sh\n" + stub_exec_line() + "\n")
    wrapper.chmod(0o755)
    return wrapper


def make_wrapper_lines(extra: list[str]) -> list[str]:
    """包装器脚本行：可选前置动作 + 转发到桩。Wrapper script lines.
    """
    return ["#!/bin/sh"] + extra + [stub_exec_line()]


def wait_until(pred, timeout: float = 15.0, interval: float = 0.1) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(interval)
    return bool(pred())


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False

