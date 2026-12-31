"""子进程控制台窗口抑制参数 / child console window suppression."""
import subprocess

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def no_console_kwargs() -> dict:
    """Windows 返回 CREATE_NO_WINDOW 避免子控制台闪窗；其他平台空字典。
    On Windows return CREATE_NO_WINDOW so child consoles don't flash; empty elsewhere."""
    return {"creationflags": _NO_WINDOW} if _NO_WINDOW else {}
