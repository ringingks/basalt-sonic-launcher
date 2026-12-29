"""
stub：basalt 测试替身。stub: the fake basalt used by tests and demos.
"""

import shlex
import sys
from pathlib import Path

STUB_MAIN = Path(__file__).parent / "basalt_stub.py"


def make_executable_wrapper(tag: str, bin_dir: Path, python: str | None = None) -> Path:
    """
    在版本目录 bin/ 下生成可执行的 basalt 替身脚本（POSIX 用 shell 包装，
    Windows 用 .bat 包装）。tag 仅作目录语境，不参与脚本内容。
    Create an executable fake-basalt wrapper under a version bin/ dir.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = bin_dir / ("basalt.exe" if sys.platform == "win32" else "basalt")
    py = python or sys.executable
    if sys.platform == "win32":
        exe.write_text(
            "@echo off\r\n\"" + py + "\"" + " \"" + str(STUB_MAIN) + "\" %*\r\n",
            encoding="utf-8",
        )
    else:
        script = "#!/bin/sh\nexec " + shlex.quote(py) + " " + shlex.quote(str(STUB_MAIN)) + " \"$@\"\n"
        exe.write_text(script, encoding="utf-8")
        exe.chmod(0o755)
    return exe


__all__ = ["STUB_MAIN", "make_executable_wrapper"]

