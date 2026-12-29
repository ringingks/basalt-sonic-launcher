"""
/health 探测：把 basalt 的健康端点宽容解析成面板用的快照。
Health probe: parse the /health endpoint tolerantly into a panel-facing snapshot.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.request import urlopen


@dataclass
class HealthSnapshot:
    reachable: bool = False
    loaded: bool = False
    load_percent: float | None = None
    load_gib: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    error: str = ""


def health_url(host: str, port: int) -> str:
    """
    通配监听地址（0.0.0.0 等）在探测时换成回环地址。
    Wildcard listen addresses become loopback for probing.
    """
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "*", "") else host
    return "http://" + probe_host + ":" + str(port) + "/health"


def probe(url: str, timeout: float = 3.0) -> HealthSnapshot:
    """
    GET /health；任何异常都折成 reachable=False 的快照而非抛出。
    GET /health; every error folds into a reachable=False snapshot instead of raising.
    """
    try:
        with urlopen(url, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001 - 探测失败是常态，不是崩溃
        return HealthSnapshot(error=str(exc))
    snap = HealthSnapshot(reachable=True)
    try:
        data = json.loads(body)
    except ValueError:
        snap.raw = {"body": body[:200]}
        return snap
    if not isinstance(data, dict):
        return snap
    snap.raw = data
    snap.loaded = bool(data.get("loaded", False))
    load = data.get("load")
    if isinstance(load, dict):
        pct = load.get("percent")
        gib = load.get("gib")
        if isinstance(pct, (int, float)):
            snap.load_percent = float(pct)
        if isinstance(gib, (int, float)):
            snap.load_gib = float(gib)
    return snap

