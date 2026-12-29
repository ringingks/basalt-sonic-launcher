"""
config：flags.toml 元数据与配置存储。config: flag metadata and the config store.
"""

from .flags import SCOPES, FieldMeta, FlagEntry, FlagIndex, bundled_index, parse_flags_toml
from .store import ConfigError, ConfigStore, SaveResult, default_config

__all__ = [
    "SCOPES", "FieldMeta", "FlagEntry", "FlagIndex", "bundled_index",
    "parse_flags_toml", "ConfigError", "ConfigStore", "SaveResult", "default_config",
]

