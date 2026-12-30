"""
配置存储：basalt_config.json 的读、写（备份+历史）、校验（schema+未知键提示）、
漂移检测（文件与启动时版本不一致）。v1 用纯 JSON 往返，不保留 // 注释——
原文件始终备份在 basalt_config.prev.json，需要注释保留编辑请用 basalt 自带 console。

Config store: read, write (backup + history), validate (schema + unknown keys),
drift detection. v1 round-trips plain JSON and does not preserve // comments;
the original is always kept as basalt_config.prev.json.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from ..core.appstate import AppState
from ..core.paths import package_data_dir

HISTORY_KEEP = 20


def strip_comments(text: str) -> str:
    """
    剥离字符串之外的 // 注释：basalt 配置允许注释而 JSON 本身不允许；
    字符串内的内容（如 URL）不受影响。
    Strip //-comments outside JSON strings; string contents stay untouched.
    """
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


class ConfigError(RuntimeError):
    """
    配置读取/解析失败。Config read/parse failure.
    """


@dataclass
class SaveResult:
    ok: bool
    message: str
    backup: Path | None = None
    comments_dropped: bool = False


def default_config(port: int = 8080) -> dict:
    """
    最小可用配置（README 惯例：version 2 + models[] + server{}）。
    Minimal usable config following the README convention.
    """
    return {"version": 2, "models": [], "server": {"port": port}}


class ConfigStore:
    """
    围绕 layout.config_file 的全部操作。核心层不依赖 Qt。
    All operations around layout.config_file. Qt-free.
    """

    def __init__(self, layout, app_state: AppState, flag_index=None):
        self.layout = layout
        self.app_state = app_state
        self.flag_index = flag_index

    @property
    def path(self) -> Path:
        return self.layout.resolve_config_file()

    @property
    def history_dir(self) -> Path:
        return self.layout.data_dir / "config-history"

    def exists(self) -> bool:
        return self.path.exists()

    def load_text(self) -> str:
        if not self.exists():
            raise ConfigError("配置文件不存在 / config file missing: " + str(self.path))
        return self.path.read_text(encoding="utf-8")

    def load(self) -> dict:
        text = self.load_text()
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            # basalt 配置允许 // 注释而 JSON 本身不允许：剥离注释后重试。
            # basalt configs allow //-comments plain JSON does not: retry stripped.
            try:
                data = json.loads(strip_comments(text))
            except json.JSONDecodeError as exc:
                raise ConfigError("JSON 解析失败 / JSON parse failed: " + str(exc)) from exc
        if not isinstance(data, dict):
            raise ConfigError("配置顶层必须是对象 / top level must be an object")
        return data

    def ensure_exists(self) -> dict:
        """
        不存在则写入最小默认配置。Write the minimal default config if missing.
        """
        if not self.exists():
            self.save(default_config(), reason="init")
        return self.load()

    def file_hash(self) -> str | None:
        if not self.exists():
            return None
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def save(self, data: dict, reason: str = "panel") -> SaveResult:
        """
        写回配置：先备份当前文件（basalt_config.prev.json），再写新内容，
        并存一份历史快照。备份保留原始注释。
        Write config: back up the current file first, write the new content,
        and keep a history snapshot. The backup preserves original comments.
        """
        backup: Path | None = None
        comments_dropped = False
        if self.exists():
            text = self.path.read_text(encoding="utf-8")
            comments_dropped = "//" in text
            backup = self.path.with_suffix(".prev.json")
            shutil.copy2(self.path, backup)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        self.path.write_text(payload, encoding="utf-8")
        self._snapshot(payload, reason)
        msg = "配置已保存 / saved"
        if comments_dropped:
            msg += "（原文件含注释，已备份至 .prev.json；注释未保留）"
        return SaveResult(True, msg, backup, comments_dropped)

    def _snapshot(self, payload: str, reason: str) -> None:
        hist = self.history_dir
        hist.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe_reason = "".join(c if c.isalnum() or c in "-_" else "_" for c in reason)[:24]
        (hist / (stamp + "_" + safe_reason + ".json")).write_text(payload, encoding="utf-8")
        snaps = sorted(hist.glob("*.json"))
        for old in snaps[:-HISTORY_KEEP]:
            old.unlink(missing_ok=True)

    def history(self) -> list[Path]:
        if not self.history_dir.exists():
            return []
        return sorted(self.history_dir.glob("*.json"))

    # ---- 校验 / validation ----

    def validate(self, data: dict) -> list[str]:
        """
        返回问题列表（空=通过）：JSON Schema 校验 + 未知键提示。
        Return problems (empty = ok): JSON Schema check plus unknown-key hints.
        """
        problems: list[str] = []
        try:
            import jsonschema
            schema_path = package_data_dir() / "basalt_config.schema.json"
            if schema_path.exists():
                schema = json.loads(schema_path.read_text(encoding="utf-8"))
                validator = jsonschema.validators.validator_for(schema)(schema)
                errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
                for err in errors[:10]:
                    loc = "/".join(str(p) for p in err.path) or "<root>"
                    problems.append(loc + ": " + err.message)
        except ImportError:
            problems.append("jsonschema 未安装，跳过 schema 校验 / jsonschema missing, schema check skipped")
        except Exception as exc:  # noqa: BLE001
            problems.append("schema 校验异常 / schema check error: " + str(exc))
        problems.extend(self._unknown_key_hints(data))
        return problems

    def _unknown_key_hints(self, data: dict) -> list[str]:
        """
        server 块与 models[] 条目里的未知键提示（依据 flags.toml 元数据）。
        Unknown-key hints for the server block and model entries (from flags.toml).
        """
        if self.flag_index is None:
            return []
        hints: list[str] = []
        server_keys = set(self.flag_index.keys_of_scope("server", ("server",)))
        for key in (data.get("server") or {}):
            if key not in server_keys:
                hints.append("server." + str(key) + ": 未知键（不在 flags.toml）/ unknown key")
        entry_keys = set(self.flag_index.keys_of_scope("server", ("entry", "model-entry")))
        entry_keys |= {"model", "alias"}
        for i, entry in enumerate(data.get("models") or []):
            if not isinstance(entry, dict):
                hints.append("models[" + str(i) + "]: 必须是对象 / must be an object")
                continue
            for key in entry:
                if key not in entry_keys:
                    hints.append("models[" + str(i) + "]." + str(key) + ": 未知键 / unknown key")
        return hints

    # ---- 漂移检测 / drift ----

    def record_running(self) -> None:
        """
        启动 basalt 前调用：记住当前文件哈希。Call before starting basalt.
        """
        self.app_state.set("running_config_hash", self.file_hash())
        self.app_state.save()

    def drift(self) -> bool:
        """
        文件哈希与启动时记录不一致 = 运行期间文件被改过。
        True when the file changed since basalt was started with it.
        """
        started = self.app_state.get("running_config_hash")
        if started is None:
            return False
        return self.file_hash() != started
