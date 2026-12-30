"""
便携主目录设置路径与旧位置迁移的单元测试。
Unit tests for portable settings path and legacy migration.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from basalt_launcher.core import appsettings
from basalt_launcher.core.appsettings import (
    AppSettings,
    legacy_settings_path,
    migrate_legacy_settings,
    portable_base,
    settings_path,
)


class PortableSettingsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _legacy_env(self):
        # 非 win32 平台走 XDG_CONFIG_HOME；构造旧位置 / legacy dir via XDG
        self.addCleanup(lambda: os.environ.pop("XDG_CONFIG_HOME", None))
        os.environ["XDG_CONFIG_HOME"] = str(self.tmp / "xdg")

    def test_frozen_uses_exe_dir(self):
        # 冻结包：设置随 exe 放在主目录 / frozen: settings beside exe
        exe_dir = self.tmp / "bin"
        exe_dir.mkdir()
        self.addCleanup(lambda: setattr(sys, "frozen", False))
        sys.frozen = True
        orig_exe = sys.executable  # 先捕获原值再打补丁 / capture original before patching
        self.addCleanup(lambda: setattr(sys, "executable", orig_exe))
        sys.executable = str(exe_dir / "app.exe")
        self.assertEqual(portable_base(), exe_dir)
        self.assertEqual(settings_path(), exe_dir / "settings.json")

    def test_dev_uses_repo_root(self):
        # 开发运行：设置随仓库根 / dev: settings at repo root
        self.assertFalse(getattr(sys, "frozen", False))
        root = Path(appsettings.__file__).resolve().parents[3]
        self.assertEqual(portable_base(), root)

    def test_legacy_fallback_when_not_writable(self):
        # 主目录不可写时退回旧位置 / fallback to legacy when main dir unwritable
        self._legacy_env()
        self.addCleanup(lambda: setattr(appsettings, "portable_base", portable_base))
        appsettings.portable_base = lambda: None
        self.assertEqual(settings_path(), legacy_settings_path())

    def test_migrate_copies_and_cleans(self):
        # 迁移：复制旧文件、删旧文件与空目录 / migrate copies then cleans legacy
        self._legacy_env()
        legacy = legacy_settings_path()
        legacy.parent.mkdir(parents=True)
        legacy.write_text(json.dumps({"theme": "light"}), encoding="utf-8")
        new = self.tmp / "main" / "settings.json"
        self.assertTrue(migrate_legacy_settings(new))
        self.assertEqual(json.loads(new.read_text(encoding="utf-8"))["theme"], "light")
        self.assertFalse(legacy.exists())
        self.assertFalse(legacy.parent.exists())
        # 新位置已存在时不再迁移 / no-op when new path exists
        self.assertFalse(migrate_legacy_settings(new))

    def test_appsettings_default_migrates(self):
        # 默认构造即触发迁移 / default AppSettings() triggers migration
        self._legacy_env()
        main_dir = self.tmp / "main"
        legacy = legacy_settings_path()
        legacy.parent.mkdir(parents=True)
        legacy.write_text(json.dumps({"root_dir": "D:/basalt"}), encoding="utf-8")
        self.addCleanup(lambda: setattr(appsettings, "portable_base", portable_base))
        appsettings.portable_base = lambda: main_dir
        s = AppSettings()
        self.assertEqual(s.path, main_dir / "settings.json")
        self.assertEqual(s.get("root_dir"), "D:/basalt")
        self.assertFalse(legacy.exists())


if __name__ == "__main__":
    unittest.main()
