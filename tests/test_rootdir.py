"""
根目录选择/迁移的核心测试：默认值、目标分类、校验、复制与取消。
Core tests for root selection/migration: defaults, classification, validation, copy, cancel.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from basalt_launcher.core import (
    AppSettings, RootError, RootSwitchCancelled, copy_root_data, default_root,
    ensure_writable_dir, portable_default_root, root_kind, validate_root_target,
)
from basalt_launcher.core.rootdir import check_disk_space, measure_copy


def make_tree(root: Path) -> Path:
    (root / "versions" / "v1" / "bin").mkdir(parents=True)
    (root / "versions" / "v1" / "bin" / "basalt.exe").write_text("bin", encoding="utf-8")
    (root / "config").mkdir(parents=True)
    (root / "config" / "basalt_config.json").write_text("{}", encoding="utf-8")
    (root / "models").mkdir(parents=True)
    (root / "models" / "m.basalt").write_text("model", encoding="utf-8")
    (root / "data" / "logs").mkdir(parents=True)
    (root / "data" / "state.json").write_text("{}", encoding="utf-8")
    (root / "data" / "logs" / "a.log").write_text("log", encoding="utf-8")
    (root / "api-key.txt").write_text("key", encoding="utf-8")
    return root


class RootDirTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.old = make_tree(self.tmp / "old")

    def tearDown(self):
        self._tmp.cleanup()

    def test_default_root_is_portable_beside_launcher(self):
        base = self.tmp / "app"
        self.assertEqual(portable_default_root(base), base / "basalt")
        settings = AppSettings(self.tmp / "settings.json")
        self.assertEqual(default_root(settings, base), base / "basalt")
        settings.set("root_dir", str(self.tmp / "custom"))
        self.assertEqual(default_root(settings, base), self.tmp / "custom")

    def test_default_theme_is_dark(self):
        settings = AppSettings(self.tmp / "settings.json")
        self.assertEqual(settings.get("theme"), "dark")

    def test_root_kind(self):
        self.assertEqual(root_kind(self.tmp / "missing"), "missing")
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertEqual(root_kind(empty), "empty")
        self.assertEqual(root_kind(self.old), "layout")
        nonempty = self.tmp / "nonempty"
        nonempty.mkdir()
        (nonempty / "readme.txt").write_text("x", encoding="utf-8")
        self.assertEqual(root_kind(nonempty), "nonempty")
        f = self.tmp / "file.txt"
        f.write_text("x", encoding="utf-8")
        self.assertEqual(root_kind(f), "file")

    def test_validate_rejects_bad_targets(self):
        with self.assertRaises(RootError):
            validate_root_target("relative/path", self.old)
        with self.assertRaises(RootError):
            validate_root_target(self.old, self.old)
        with self.assertRaises(RootError):
            validate_root_target(self.old / "inner", self.old)
        with self.assertRaises(RootError):
            validate_root_target(self.tmp, self.old)
        with self.assertRaises(RootError):
            validate_root_target(Path(self.old.anchor), self.old)
        f = self.tmp / "file.txt"
        f.write_text("x", encoding="utf-8")
        with self.assertRaises(RootError):
            validate_root_target(f, self.old)
        self.assertEqual(validate_root_target(self.tmp / "new", self.old), self.tmp / "new")

    def test_ensure_writable_dir(self):
        target = self.tmp / "a" / "b"
        ensure_writable_dir(target)
        self.assertTrue(target.is_dir())
        self.assertEqual(list(target.glob(".basalt-write-test-*")), [])

    def test_measure_and_disk_space(self):
        files, total = measure_copy(self.old)
        self.assertEqual(files, 6)
        self.assertGreater(total, 0)
        self.assertEqual(check_disk_space(self.old, self.tmp / "new"), total)

    def test_copy_root_data(self):
        target = self.tmp / "new"
        progress: list[tuple[int, int]] = []
        result = copy_root_data(self.old, target, progress=lambda d, t: progress.append((d, t)))
        self.assertEqual(result["files"], 6)
        self.assertEqual((target / "versions" / "v1" / "bin" / "basalt.exe").read_text(encoding="utf-8"), "bin")
        self.assertEqual((target / "models" / "m.basalt").read_text(encoding="utf-8"), "model")
        self.assertEqual((target / "api-key.txt").read_text(encoding="utf-8"), "key")
        self.assertEqual((target / "data" / "logs" / "a.log").read_text(encoding="utf-8"), "log")
        self.assertEqual(progress[-1][0], progress[-1][1])
        self.assertEqual(list(self.tmp.glob("new.migrating-*")), [])
        # 旧目录保持不变。The old directory is left intact.
        self.assertTrue((self.old / "data" / "state.json").exists())

    def test_copy_into_existing_empty_target(self):
        target = self.tmp / "new"
        target.mkdir()
        copy_root_data(self.old, target)
        self.assertTrue((target / "config" / "basalt_config.json").exists())

    def test_copy_rejects_non_empty_target(self):
        target = self.tmp / "new"
        target.mkdir()
        (target / "keep.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(RootError):
            copy_root_data(self.old, target)
        self.assertTrue((target / "keep.txt").exists())

    def test_copy_cancel_cleans_temp(self):
        target = self.tmp / "new"
        with self.assertRaises(RootSwitchCancelled):
            copy_root_data(self.old, target, cancel=lambda: True)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.tmp.glob("new.migrating-*")), [])
        self.assertTrue((self.old / "data" / "state.json").exists())


if __name__ == "__main__":
    unittest.main()
