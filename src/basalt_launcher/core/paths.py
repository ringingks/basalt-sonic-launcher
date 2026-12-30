"""面板管理的目录布局：多版本并存、配置集中、数据与安装分离。
Directory layout managed by the panel: parallel versions, centralized config,
data separated from installs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BasaltLayout:
    """一台机器上 Basalt 相关目录的约定位置（见可行性报告 5.1 节）。
    Conventional locations of Basalt-related directories on one machine
    (feasibility report section 5.1)."""

    root: Path          # 安装树根目录，例如 D:\Basalt。Install tree root, e.g. D:\Basalt.
    versions: Path      # versions/：每版本一个子目录，升级=新增，回滚=切回。Per-version dirs.
    config_dir: Path    # config/：集中存放 basalt_config.json。Centralized config dir.
    config_file: Path   # config/basalt_config.json。The config file path.
    models_dir: Path    # models/：权重包，独立于版本。Weight packs, version-independent.
    data_dir: Path      # data/：面板设置、下载缓存、安装历史。Panel data dir.
    updates_dir: Path   # data/updates/：已下载待安装的发布包。Downloaded pending releases.
    api_key_file: Path  # api-key.txt：经 --api-key-file 注入，UI 掩码。API key file.

    @classmethod
    def standard(cls, root: str | Path) -> "BasaltLayout":
        """按约定生成各路径；不创建目录（由调用方决定时机）。
        Build the conventional paths; directories are not created here —
        callers decide when to create them."""
        root = Path(root)
        return cls(
            root=root,
            versions=root / "versions",
            config_dir=root / "config",
            config_file=root / "config" / "basalt_config.json",
            models_dir=root / "models",
            data_dir=root / "data",
            updates_dir=root / "data" / "updates",
            api_key_file=root / "api-key.txt",
        )

    def version_dir(self, tag: str) -> Path:
        """某发布 tag（如 v0.11.0）的安装目录。Install dir for a release tag."""
        return self.versions / tag

    def resolve_config_file(self) -> Path:
        """配置文件解析：优先 config/basalt_config.json；不存在但主目录根部有
        basalt_config.json（basalt 的默认落点）时用后者；都没有则返回 config/ 路径
        作为待创建位置。Resolve the config path: prefer config/basalt_config.json;
        fall back to a root-level basalt_config.json (basalt default location);
        else return the config/ path as the place to create one."""
        if self.config_file.exists():
            return self.config_file
        legacy = self.root / "basalt_config.json"
        if legacy.exists():
            return legacy
        return self.config_file


def package_data_dir() -> Path:
    """
    包内数据目录（flags.toml、schema 快照）：冻结环境优先 sys._MEIPASS
    （PyInstaller 把 --add-data 解包到那里），开发态用 __file__ 相对路径。
    Bundled data dir (flags.toml, schema snapshot): prefer sys._MEIPASS when
    frozen (PyInstaller unpacks --add-data there); fall back to __file__.
    """
    import sys
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "basalt_launcher" / "data"
    return Path(__file__).parent.parent / "data"
