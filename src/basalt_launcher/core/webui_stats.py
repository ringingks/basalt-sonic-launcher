from __future__ import annotations

import json
import urllib.request

# basalt webui 统计字段候选名：接口 schema 未定，逐个候选取 / candidate key names.
DECODE_KEYS = ("decode_tps", "decode_tok_s", "decode_tokens_per_s", "tok_per_s_decode")
PREFILL_KEYS = ("prefill_tps", "prefill_tok_s", "prefill_tokens_per_s")
EXPERT_KEYS = ("expert_pct", "expert_percent", "expert_load")
SLOTS_KEYS = ("slots_busy", "busy_slots")
CACHE_KEYS = ("prompt_cache_pct", "cached_pct", "cache_hit_pct")


def pick(d: dict, keys: tuple) -> float | None:
    for k in keys:
        if k in d and d[k] is not None:
            try:
                return float(d[k])
            except (TypeError, ValueError):
                continue
    return None


def _num(value):
    """数值化，失败 None / coerce to float, None on failure."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pct(value):
    """百分比归一：bool→100/0，<=1 的浮点视为比例×100 / normalize percent."""
    if isinstance(value, bool):
        return 100.0 if value else 0.0
    v = _num(value)
    if v is None:
        return None
    return v * 100.0 if v <= 1.0 else v


def _heuristic_stats(payload, out: dict) -> None:
    """回退启发式：递归键名子串匹配，仅补 out 中仍为 None 的桶。
    Fallback heuristics: recursive substring matching, fills only None buckets."""
    for path, value in _walk(payload):
        low = path.lower()
        if out["prefill_tps"] is None and "prefill" in low:
            out["prefill_tps"] = _num(value)
        elif out["decode_tps"] is None and (
            "decode" in low
            or (("tps" in low or "per_s" in low or "speed" in low or "rate" in low)
                and "prefill" not in low)
        ):
            out["decode_tps"] = _num(value)
        elif out["expert_count"] is None and "expert" in low:
            out["expert_count"] = _num(value)
        elif out["cache_pct"] is None and "cache" in low and ("pct" in low or "ratio" in low):
            out["cache_pct"] = _pct(value)
        elif out["slots_busy"] is None and "slot" in low and ("busy" in low or "active" in low):
            out["slots_busy"] = _num(value)


def parse_webui_stats(payload) -> dict:
    """归一化 basalt 状态帧：精确字段优先（live.tok_s 等），启发式回退。
    Normalize basalt state frames: exact fields first, heuristics as fallback.

    精确 schema 依 basalt serve/service_status.py：live.{tok_s, prefill_tok_s_mean, slots},
    engine.expert_total。Exact schema per basalt serve/service_status.py.
    """
    out = {"decode_tps": None, "prefill_tps": None, "expert_count": None,
           "slots_busy": None, "cache_pct": None}
    if not isinstance(payload, dict):
        return out
    live = payload.get("live")
    if isinstance(live, dict):
        out["decode_tps"] = _num(live.get("tok_s"))
        out["prefill_tps"] = _num(live.get("prefill_tok_s_mean"))
        slots = live.get("slots")
        if isinstance(slots, dict):
            out["slots_busy"] = _num(slots.get("active"))
    eng = payload.get("engine")
    if isinstance(eng, dict):
        out["expert_count"] = _num(eng.get("expert_total"))
    if any(v is None for k, v in out.items() if k != "cache_pct"):
        _heuristic_stats(payload, out)
    return out


def fetch_json(url: str, timeout: float = 2.0):
    """GET JSON，失败抛异常由调用方软处理 / fetch JSON, caller soft-handles errors."""
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


import re
import time as _time

_MEM_USED_RE = re.compile(r"(mem|memory).*(used|usage)|(used|usage).*(mem|memory)", re.I)
_MEM_TOTAL_RE = re.compile(r"(mem|memory).*(total|capacity)|(total|capacity).*(mem|memory)", re.I)
_VRAM_USED_RE = re.compile(r"(vram|gpu).*(used|usage)|(used|usage).*(vram|gpu)", re.I)
_VRAM_TOTAL_RE = re.compile(r"(vram|gpu).*(total|capacity)|(total|capacity).*(vram|gpu)", re.I)


def _to_gb(value) -> float | None:
    """单位归一为 GB：>1e9 视为字节、>1e6 视为 MB、其余视为 GB。
    Normalize units to GB: >1e9 bytes, >1e6 MB, else GB."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v > 1e9:
        return v / 1024**3
    if v > 1e6:
        return v / 1024
    return v


def _named_dict(payload, names):
    """深度优先找首个父键匹配任一名字的 dict / first dict under a key matching names."""
    if not isinstance(payload, dict):
        return None
    for key, value in payload.items():
        if isinstance(value, dict):
            if any(n in str(key).lower() for n in names):
                return value
            found = _named_dict(value, names)
            if found is not None:
                return found
    return None


def _pair_gb(d: dict) -> tuple[float, float] | None:
    """从 dict 取 (已用, 总量) GB：gib/bytes/mib 后缀自适应 / used,total in GB by suffix."""
    for used_key, total_key, scale in (
        ("used_gib", "total_gib", 1.0),
        ("used_bytes", "total_bytes", 1024.0 ** 3),
        ("used_mib", "total_mib", 1024.0),
    ):
        u, t = _num(d.get(used_key)), _num(d.get(total_key))
        if u is not None and t is not None:
            return u / scale, t / scale
    return None


def _walk(node, prefix=""):
    """深度遍历 dict/list 产出 (路径键, 值) / yield (path key, value) pairs."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(v, prefix + "/" + str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, prefix + "/" + str(i))
    else:
        yield prefix, node


def parse_system_state(payload) -> dict:
    """从 basalt api/state/stream 事件提取系统资源占用（GB 口径）。
    Extract system resource usage (GB-normalized) from a state stream event.

    schema 未定：按键名模式递归匹配（mem/vram × used/total），单位自适应。
    Schema unknown: recursive key-pattern matching with unit normalization.
    """
    out: dict = {}
    if not isinstance(payload, dict):
        return out
    # 真机 hardware 快照优先：ram_used/ram_total（内存）、mem_used/mem_total（显存），
    # 字节口径经 _to_gb 归一。Master 2026-12-31 确认真实字段在 hardware 下。
    # Real-machine hardware snapshot first: ram_* (RAM), mem_* (VRAM), bytes via _to_gb.
    hw = payload.get("hardware")
    if isinstance(hw, dict):
        u, t = _num(hw.get("ram_used")), _num(hw.get("ram_total"))
        if u is not None and t is not None:
            out["mem_used"], out["mem_total"] = _to_gb(u), _to_gb(t)
        u, t = _num(hw.get("mem_used")), _num(hw.get("mem_total"))
        if u is not None and t is not None:
            out["vram_used"], out["vram_total"] = _to_gb(u), _to_gb(t)
    # 真机 hardware 快照优先：ram_used/ram_total（内存）、mem_used/mem_total（显存），
    # 字节口径经 _to_gb 归一。Master 2026-12-31 确认真实字段在 hardware 下。
    # Real-machine hardware snapshot first: ram_* (RAM), mem_* (VRAM), bytes via _to_gb.
    hw = payload.get("hardware")
    if isinstance(hw, dict):
        u, t = _num(hw.get("ram_used")), _num(hw.get("ram_total"))
        if u is not None and t is not None:
            out["mem_used"], out["mem_total"] = _to_gb(u), _to_gb(t)
        u, t = _num(hw.get("mem_used")), _num(hw.get("mem_total"))
        if u is not None and t is not None:
            out["vram_used"], out["vram_total"] = _to_gb(u), _to_gb(t)
    # 精确 schema 优先（basalt serve/util/ui_state.py）：machine.ram.{used,total}_gib
    # 与 machine.gpu.{used,total}_mib；ram 可能为 None（ram_total 缺失）。
    # Exact schema first per basalt ui_state.py: machine.ram gib, machine.gpu mib.
    machine = payload.get("machine")
    if not isinstance(machine, dict):
        machine = payload
    for _key, _uk, _tk, _scale, _bucket in (
        ("ram", "used_gib", "total_gib", 1.0, "mem"),
        ("gpu", "used_mib", "total_mib", 1.0 / 1024.0, "vram"),
    ):
        _d = machine.get(_key)
        if isinstance(_d, dict):
            _u, _t = _num(_d.get(_uk)), _num(_d.get(_tk))
            if _u is not None and _t is not None:
                out[_bucket + "_used"] = _u * _scale
                out[_bucket + "_total"] = _t * _scale
    # 名字定位优先：ram/memory/mem 键下的 dict 供内存，gpu/vram/card 供显存，
    # 二者互不串扰（修复真机内存条错显显存值）。
    # Name-based isolation: ram-family feeds memory, gpu-family feeds VRAM.
    if "mem_used" not in out:
        mem = _named_dict(payload, ("ram", "memory", "mem"))
        if isinstance(mem, dict):
            pair = _pair_gb(mem)
            if pair is not None:
                out["mem_used"], out["mem_total"] = pair
    if "vram_used" not in out:
        gpu = _named_dict(payload, ("gpu", "vram", "card"))
        if isinstance(gpu, dict):
            pair = _pair_gb(gpu)
            if pair is not None:
                out["vram_used"], out["vram_total"] = pair
    for path, value in _walk(payload):
        gb = _to_gb(value)
        if gb is None:
            continue
        low = path.lower()
        gpu_like = ("gpu" in low or "vram" in low)
        if _MEM_USED_RE.search(path) and "mem_used" not in out and not gpu_like:
            out["mem_used"] = gb
        elif _MEM_TOTAL_RE.search(path) and "mem_total" not in out and not gpu_like:
            out["mem_total"] = gb
        elif _VRAM_USED_RE.search(path) and "vram_used" not in out:
            out["vram_used"] = gb
        elif _VRAM_TOTAL_RE.search(path) and "vram_total" not in out:
            out["vram_total"] = gb
    return out


def fetch_stream_event(url: str, timeout: float = 2.0):
    """读取流（SSE data: 行或裸 JSON 行）中首个可解析 JSON 事件。
    Read the first parseable JSON event from a stream (SSE `data:` line or raw line).

    失败/超时/无匹配返回 None。失败或超时返回 None。
    """
    deadline = _time.time() + timeout
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            for raw in resp:
                if _time.time() > deadline:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if line.startswith("data:"):
                    line = line[5:].strip()
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    return payload
    except Exception:  # noqa: BLE001
        return None
    return None


def fetch_system_state(url: str, timeout: float = 2.0) -> dict | None:
    """读取 basalt api/state/stream 首个含系统资源字段的事件。
    Read the first state-stream event carrying system resource fields."""
    payload = fetch_stream_event(url, timeout=timeout)
    if payload is None:
        return None
    state = parse_system_state(payload)
    return state or None
