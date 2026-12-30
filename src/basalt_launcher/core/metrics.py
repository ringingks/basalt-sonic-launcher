"""系统资源指标采集：basalt 进程 RAM / 显存、目录占用与盘符余量。
System resource metrics: basalt process RAM / VRAM, directory size, disk free.

所有函数失败软返回 None，UI 显示 N/A，绝不向上抛异常。
All functions fail soft (None on failure); UI shows N/A; never raise upward.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def process_rss_mb(pid: int) -> float | None:
    """进程常驻内存（MB）：Windows 走 psapi，Linux 走 /proc，其他返回 None。
    Process resident memory in MB: psapi on Windows, /proc on Linux, else None."""
    if pid <= 0:
        return None
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.OpenProcess(0x0400, False, pid)
            if not handle:
                handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return None
            try:
                ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                    handle, ctypes.byref(counters), counters.cb
                )
                return counters.WorkingSetSize / 1024 / 1024 if ok else None
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        else:
            text = (Path("/proc") / str(pid) / "status").read_text(
                encoding="utf-8", errors="replace"
            )
            for line in text.splitlines():
                if line.startswith("VmRSS:"):
                    return float(line.split()[1]) / 1024.0
    except Exception:  # noqa: BLE001
        return None
    return None


_VRAM_CACHE: tuple[float, dict] = (0.0, {})


def process_vram_mb(pid: int) -> float | None:
    """NVIDIA 显存占用（MB）：nvidia-smi 查询并缓存 10 秒；无 N 卡或失败返回 None。
    NVIDIA VRAM in MB via nvidia-smi, cached 10s; None without NVIDIA or on failure."""
    if pid <= 0 or sys.platform != "win32":
        return None
    now = time.time()
    if now - _VRAM_CACHE[0] > 10:
        table: dict = {}
        try:
            out = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-compute-apps=pid,used_memory",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            for line in out.stdout.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) == 2:
                    try:
                        table[int(parts[0])] = float(parts[1])
                    except ValueError:
                        continue
        except Exception:  # noqa: BLE001
            table = {}
        _VRAM_CACHE[:] = (now, table)
    return _VRAM_CACHE[1].get(pid)


_DIR_CACHE: dict = {}


def dir_size_bytes(path: Path, max_age: float = 60.0) -> int | None:
    """目录大小（字节），缓存 max_age 秒；不存在返回 None。
    Directory size in bytes, cached max_age seconds; None when missing."""
    key = str(path)
    now = time.time()
    hit = _DIR_CACHE.get(key)
    if hit is not None and now - hit[0] <= max_age:
        return hit[1]
    if not path.exists():
        return None
    total = 0
    try:
        for root_dir, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += (Path(root_dir) / name).stat().st_size
                except OSError:
                    continue
    except OSError:
        return None
    _DIR_CACHE[key] = (now, total)
    return total


def disk_free_total_gb(path: Path) -> tuple[float, float] | None:
    """所在盘符的可用 / 总容量（GB）；失败返回 None。
    Free / total GB of the drive hosting path; None on failure."""
    try:
        usage = shutil.disk_usage(str(path))
        return usage.free / 1024**3, usage.total / 1024**3
    except OSError:
        return None
