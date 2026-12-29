"""
flags.toml 元数据：basalt 全部 flag/配置键的单一事实源（上游生成）。面板用它生成
表单字段（名称、类型、默认值、help、scope、by_hand）。优先读已安装版本自带的
flags.toml，读不到则用包内快照。

flags.toml metadata: the upstream single source of truth for every basalt flag
and config key. The panel turns it into form fields. Prefer the installed
version copy; fall back to the bundled snapshot.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..core.paths import package_data_dir

# scope 决定配置键落点：server=server{} 块；entry/model-entry=models[] 条目；
# command-line=只能命令行。scope decides where a key lives in the config file.
SCOPES = ("server", "entry", "model-entry", "command-line")

# 数值类 type 词表（上游 engine/server 的取值口径）。Numeric type words upstream uses.
INT_TYPES = {"int", "i64", "count", "running-count"}


@dataclass
class FlagEntry:
    section: str          # engine / server / bench / launcher
    name: str             # flag name without dashes, e.g. port, max-context
    flag: dict[str, Any] = field(default_factory=dict)
    help: str = ""
    doc: dict[str, Any] = field(default_factory=dict)

    @property
    def scope(self) -> str:
        return str(self.flag.get("scope", "server"))

    @property
    def by_hand(self) -> bool:
        return bool(self.flag.get("by_hand", False))

    @property
    def hidden(self) -> bool:
        return bool(self.flag.get("hidden", False))

    @property
    def default(self) -> Any:
        return self.flag.get("default")


@dataclass
class FieldMeta:
    """表单字段元数据（由 FlagEntry 归一化而来）。Form field metadata."""

    name: str
    scope: str
    kind: str             # switch / bool / int / float / choice / string / path / list
    label: str
    default: Any = None
    choices: list[str] = field(default_factory=list)
    help: str = ""
    by_hand: bool = False


def parse_flags_toml(text: str) -> dict[str, list[FlagEntry]]:
    """
    解析 flags.toml 文本 → {section: [FlagEntry]}。条目形如 <name>.flag/.help/.doc。
    Parse flags.toml text into {section: [FlagEntry]}.
    """
    data = tomllib.loads(text)
    out: dict[str, list[FlagEntry]] = {}
    for section, table in data.items():
        if not isinstance(table, dict):
            continue
        entries: dict[str, dict[str, Any]] = {}
        for name, facts in table.items():
            if not isinstance(facts, dict):
                continue
            slot = entries.setdefault(name, {"flag": {}, "help": "", "doc": {}})
            for key in ("flag", "help", "doc", "doc_in"):
                if key in facts:
                    value = facts[key]
                    if key == "help" and isinstance(value, str):
                        slot["help"] = value
                    elif key == "doc" and isinstance(value, dict):
                        slot["doc"] = value
                    elif key == "flag" and isinstance(value, dict):
                        slot["flag"] = value
        out[section] = [
            FlagEntry(section=section, name=name, flag=slot["flag"],
                      help=slot["help"], doc=slot["doc"])
            for name, slot in entries.items()
        ]
    return out


class FlagIndex:
    """
    已加载的 flag 元数据。kind 归一化规则见 _field_meta。
    Loaded flag metadata; _field_meta normalises widget kinds.
    """

    def __init__(self, sections: dict[str, list[FlagEntry]], source: str):
        self.sections = sections
        self.source = source

    @classmethod
    def bundled(cls) -> "FlagIndex":
        text = (package_data_dir() / "flags.toml").read_text(encoding="utf-8")
        return cls(parse_flags_toml(text), "bundled")

    @classmethod
    def load(cls, layout=None, installed_tag: str | None = None) -> "FlagIndex":
        """优先已安装版本目录，其次包内快照。Installed copy first, bundled fallback."""
        if layout is not None and installed_tag:
            base = layout.version_dir(installed_tag)
            for rel in ("data/flags.toml", "serve/data/flags.toml", "flags.toml"):
                candidate = base / rel
                if candidate.exists():
                    try:
                        return cls(parse_flags_toml(candidate.read_text(encoding="utf-8")),
                                   str(candidate))
                    except (tomllib.TOMLDecodeError, OSError):
                        break
        return cls.bundled()

    def entries(self, section: str) -> list[FlagEntry]:
        return self.sections.get(section, [])

    def entry(self, section: str, name: str) -> FlagEntry | None:
        for e in self.entries(section):
            if e.name == name:
                return e
        return None

    def keys_of_scope(self, section: str, scopes: tuple[str, ...]) -> list[str]:
        return [e.name for e in self.entries(section) if e.scope in scopes]

    def configurable_engine_keys(self) -> list[str]:
        """engine 块可写键：位于 schema 的 engineFlags 内，且非 by_hand / hidden。
        Keys editable in the config engine block: declared in the schema's
        engineFlags and not marked by_hand / hidden."""
        import json
        try:
            schema = json.loads(
                (package_data_dir() / "basalt_config.schema.json").read_text(encoding="utf-8"))
            allowed = set((schema.get("$defs", {}).get("engineFlags", {})
                           .get("properties", {}) or {}).keys())
        except (OSError, ValueError):
            allowed = set()
        return [e.name for e in self.entries("engine")
                if e.name in allowed and not e.by_hand and not e.hidden]

    def field_meta(self, section: str, name: str) -> FieldMeta | None:
        e = self.entry(section, name)
        if e is None:
            return None
        return _field_meta(e)


def _field_meta(e: FlagEntry) -> FieldMeta:
    flag = e.flag
    value = flag.get("value")
    action = str(flag.get("action", ""))
    ftype = str(flag.get("type", ""))
    choices: list[str] = []
    kind = "string"
    if value is None and (action == "switch" or ftype == "switch"):
        kind = "switch"
    elif action == "on-off" or value == "on|off":
        kind = "bool"
    elif isinstance(value, str) and "|" in value:
        kind = "choice"
        choices = [c for c in value.split("|") if c]
    elif ftype in INT_TYPES or value == "N":
        kind = "int"
    elif ftype == "f64":
        kind = "float"
    elif flag.get("path") or ftype == "path":
        kind = "path"
    elif ftype == "custom" and isinstance(value, str) and ("LIST" in value or "list" in value.lower()):
        kind = "list"
    elif ftype == "choice":
        kind = "choice"
        choices = [str(c) for c in flag.get("choices", [])]
    label = str(flag.get("label", "") or e.name)
    help_text = e.help or str(e.doc.get("text", ""))
    return FieldMeta(name=e.name, scope=e.scope, kind=kind, label=label,
                     default=e.default, choices=choices, help=help_text,
                     by_hand=e.by_hand)


@lru_cache(maxsize=4)
def bundled_index() -> FlagIndex:
    return FlagIndex.bundled()
