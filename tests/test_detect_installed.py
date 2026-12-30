"""
版本自动识别的单元测试：state 为空时从 versions/ 识别并写回。
Unit tests for auto-detecting installed tag from versions/ and persisting.
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from basalt_launcher.core.appstate import AppState
from basalt_launcher.core.paths import BasaltLayout
from basalt_launcher.supervisor.basalt import BasaltController


class DetectInstalledTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.layout = BasaltLayout.standard(self.root)
        self.app_state = AppState(self.layout.data_dir / "state.json")
        self.ctrl = BasaltController(self.layout, self.app_state)

    def tearDown(self):
        self._tmp.cleanup()

    def _mk_version(self, tag: str) -> None:
        d = self.layout.version_dir(tag) / "bin"
        d.mkdir(parents=True, exist_ok=True)
        (d / ("basalt.exe" if sys.platform == "win32" else "basalt")).write_text("x")

    def test_detects_newest_and_persists(self):
        # 空登记簿：识别最新版本并写回 / empty registry detects newest and persists
        self._mk_version("v0.9.0")
        self._mk_version("v0.11.0")
        self.assertEqual(self.ctrl.installed_tag, "v0.11.0")
        self.assertEqual(self.app_state.get("installed_tag"), "v0.11.0")

    def test_none_when_no_versions(self):
        # 无版本目录：返回 None 且不写登记簿 / no versions dir -> None, no write
        self.assertIsNone(self.ctrl.installed_tag)
        self.assertIsNone(self.app_state.get("installed_tag"))

    def test_existing_state_not_overwritten(self):
        # 登记簿已有记录：不被目录扫描覆盖 / existing registry entry wins
        self.app_state.set("installed_tag", "v0.3.0")
        self._mk_version("v0.11.0")
        self.assertEqual(self.ctrl.installed_tag, "v0.3.0")


class DetectFallbackLayoutTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.layout = BasaltLayout.standard(self.root)
        self.app_state = AppState(self.layout.data_dir / "state.json")
        self.ctrl = BasaltController(self.layout, self.app_state)

    def tearDown(self):
        self._tmp.cleanup()

    def test_root_bin_layout_detected(self):
        # 无 versions/ 时认 root/bin 布局，tag 取主目录名 / root/bin layout detected
        name = "basalt.exe" if sys.platform == "win32" else "basalt"
        d = self.root / "bin"
        d.mkdir()
        (d / name).write_text("x")
        self.assertEqual(self.ctrl.installed_tag, self.root.name)
        self.assertEqual(self.ctrl.exe_path(), d / name)

    def test_root_exe_layout_detected(self):
        # exe 直接在主目录根也认 / exe at root also accepted
        name = "basalt.exe" if sys.platform == "win32" else "basalt"
        (self.root / name).write_text("x")
        self.assertEqual(self.ctrl.installed_tag, self.root.name)
        self.assertEqual(self.ctrl.exe_path(), self.root / name)


class GlobalLockTest(unittest.TestCase):
    def test_lock_path_machine_global_and_mutex(self):
        # 锁路径机器级全局；同路径两锁互斥 / machine-global path; same-path locks mutex
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        self.addCleanup(lambda: os.environ.pop("XDG_DATA_HOME", None))
        os.environ["XDG_DATA_HOME"] = tmp
        from basalt_launcher.core.single_instance import (
            SingleInstanceLock,
            default_lock_path,
        )
        p = default_lock_path()
        self.assertEqual(p, default_lock_path())
        self.assertEqual(p, Path(tmp) / "basalt-launcher" / "launcher.lock")
        l1 = SingleInstanceLock(p)
        l2 = SingleInstanceLock(p)
        self.assertTrue(l1.acquire())
        self.assertFalse(l2.acquire())
        l1.release()
        self.assertTrue(l2.acquire())
        l2.release()


if __name__ == "__main__":
    unittest.main()
