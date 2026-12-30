"""UI 冒烟测试：offscreen 平台构建主窗口，跑通桩控制器的事件到界面。
UI smoke tests: build the main window offscreen and drive the stub controller
events into the widgets. Skipped entirely when PySide6 is unavailable.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

try:
    # 必须探到 QtWidgets：无 libGL 的 Linux 容器里 import PySide6 本体成功，
    # 但 QtWidgets 会因 libGL.so.1 缺失抛 ImportError。
    # Must probe QtWidgets itself: bare `import PySide6` succeeds on libGL-less
    # containers while QtWidgets raises ImportError.
    from PySide6 import QtWidgets  # noqa: F401
    HAS_QT = True
except ImportError:
    HAS_QT = False

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@unittest.skipUnless(HAS_QT, "PySide6 未安装 / PySide6 not installed")
class UiSmokeTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.root_path = root
        self.restarted: list[int] = []
        from basalt_launcher.config import ConfigStore, FlagIndex
        from basalt_launcher.core import AppSettings, AppState, BasaltLayout
        from basalt_launcher.supervisor import BasaltController
        from basalt_launcher.ui.windows import CoreBridge, MainWindow
        from basalt_launcher.updater.schedule import UpdateSchedule

        layout = BasaltLayout.standard(root / "install")
        self.layout = layout
        for d in (layout.root, layout.versions, layout.config_dir, layout.data_dir,
                  layout.updates_dir, layout.models_dir):
            d.mkdir(parents=True, exist_ok=True)
        # 桩版 basalt：sh 包装器转发到 stub 模块。Stub basalt: sh wrapper.
        bin_dir = layout.version_dir("vstub") / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        wrapper = bin_dir / ("basalt.exe" if sys.platform == "win32" else "basalt")
        self.wrapper_name = wrapper.name
        py = sys.executable
        wrapper.write_text("#!/bin/sh\nexec \"" + py + "\" -m basalt_launcher.stub.basalt_stub \"$@\"\n")
        wrapper.chmod(0o755)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")

        self.app_state = AppState(layout.data_dir / "state.json")
        self.app_state.set("installed_tag", "vstub")
        self.index = FlagIndex.bundled()
        self.store = ConfigStore(layout, self.app_state, self.index)
        data = self.store.ensure_exists()
        data["server"]["port"] = 18097
        data["models"] = [{"model": "m.basalt", "alias": "m"}]
        self.store.save(data, reason="ui-test")
        settings = AppSettings(root / "settings.json")
        self.bridge = CoreBridge()
        self.ctrl = BasaltController(
            layout, self.app_state, port=18097, poll_interval=0.2,
            startup_timeout=15, extra_env=env,
            on_event=self.bridge.event.emit,
        )
        self.window = MainWindow(layout, self.store, self.index, self.ctrl,
                                 self.app_state, settings, None, self.bridge,
                                 UpdateSchedule(self.app_state),
                                 on_restart=lambda: self.restarted.append(1))

    def tearDown(self):
        try:
            self.ctrl.stop()
        except Exception:
            pass
        self.window.close()
        self._tmp.cleanup()

    def pump(self, seconds: float = 0.5) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)

    def test_window_builds_and_form_populated(self):
        self.window.show()
        self.pump(0.3)
        status = self.window.status_panel
        self.assertEqual(status._state_label.text(), "stopped")
        config = self.window.config_panel
        # 服务器表单应已按 flags 元数据生成出控件。Server form built from metadata.
        self.assertGreater(config._form_layout.count(), 0)

    def test_engine_block_form_roundtrip(self):
        config = self.window.config_panel
        self.assertIn("max-context", config._engine_widgets)
        config._engine_widgets["max-context"].setText("16384")
        config.save()
        self.assertEqual(self.store.load().get("engine", {}).get("max-context"), 16384)

    def test_state_events_reach_ui(self):
        self.window.show()
        self.pump(0.2)
        self.ctrl.start()
        deadline = time.monotonic() + 15
        while self.ctrl.state.value != "running" and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.05)
        self.assertEqual(self.ctrl.state.value, "running")
        # 控制器后台线程发事件，队列连接需主线程事件循环送达。
        # Controller emits from its thread; queued delivery needs the event loop.
        deadline = time.monotonic() + 5
        while (self.window.status_panel._state_label.text() != "running"
               and time.monotonic() < deadline):
            self.app.processEvents()
            time.sleep(0.05)
        self.assertEqual(self.window.status_panel._state_label.text(), "running")

    def test_theme_switch_persists(self):
        from PySide6.QtWidgets import QApplication
        self.window._set_theme("light")
        self.assertEqual(self.window.settings_panel._settings.get("theme"), "light")
        sheet = QApplication.instance().styleSheet()
        self.assertIn("#F8FAFC", sheet)
        self.assertFalse(self.window._theme_buttons["light"].icon().isNull())
        self.window._set_theme("dark")
        self.assertEqual(self.window.settings_panel._settings.get("theme"), "dark")
        self.assertIn("#111827", QApplication.instance().styleSheet())

    def test_settings_root_is_editable_and_sidebar_nav_ready(self):
        panel = self.window.settings_panel
        self.assertEqual(panel._root_value.text(), str(self.layout.root))
        self.assertTrue(panel._root_value.isReadOnly())
        self.assertTrue(panel._btn_change.isEnabled())
        self.assertEqual(len(self.window._nav_buttons), 5)
        self.assertEqual(self.window._nav_buttons[0].text(), "状态 / Status")
        self.assertTrue(self.window._nav_buttons[0].isChecked())

    def test_background_callback_runs_on_main_thread(self):
        from PySide6.QtCore import QThread
        from basalt_launcher.ui.windows import run_async
        results = []
        keep = []

        def done(value):
            results.append((value, QThread.currentThread() is self.app.thread()))

        run_async(lambda _w: 7, done, lambda err: results.append((err, False)), keep)
        deadline = time.monotonic() + 5
        while not results and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertEqual(results, [(7, True)])

    def test_root_switch_copy_and_restart(self):
        from PySide6.QtWidgets import QMessageBox as RealMessageBox
        from basalt_launcher.ui import windows as ui_windows

        calls = []

        class FakeMessageBox(RealMessageBox):
            def exec(self):
                for button in self.buttons():
                    if "复制并切换" in button.text():
                        self._test_clicked = button
                return 0

            def clickedButton(self):
                return getattr(self, "_test_clicked", None)

            @staticmethod
            def question(*_args, **_kwargs):
                return RealMessageBox.StandardButton.Yes

            @staticmethod
            def warning(*args, **_kwargs):
                calls.append(("warning", args))
                return RealMessageBox.StandardButton.Ok

            @staticmethod
            def information(*args, **_kwargs):
                calls.append(("info", args))
                return RealMessageBox.StandardButton.Ok

        target = self.root_path / "new-install"
        original = ui_windows.QMessageBox
        ui_windows.QMessageBox = FakeMessageBox
        try:
            self.window.settings_panel._apply_root(target)
            deadline = time.monotonic() + 6
            while not self.restarted and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.02)
        finally:
            ui_windows.QMessageBox = original
        self.assertEqual(self.restarted, [1])
        self.assertEqual(
            self.window.settings_panel._settings.get("root_dir"), str(target))
        self.assertEqual(self.window.settings_panel._root_value.text(), str(target))
        self.assertTrue((target / "versions" / "vstub" / "bin" / self.wrapper_name).exists())
        self.assertTrue((target / "config" / "basalt_config.json").exists())
        # 旧目录保留。The old directory is preserved.
        self.assertTrue((self.layout.version_dir("vstub") / "bin" / self.wrapper_name).exists())
        self.assertEqual(calls, [])

    def test_first_run_default_is_beside_launcher_and_cancel_uses_it(self):
        from unittest import mock
        from basalt_launcher.core import AppSettings
        from basalt_launcher.ui import app as ui_app

        settings = AppSettings(self.root_path / "first-run.json")
        portable = self.root_path / "portable" / "basalt"
        legacy = self.root_path / "legacy" / "basalt"
        with mock.patch.object(ui_app, "portable_default_root", return_value=portable), \
             mock.patch.object(ui_app, "legacy_default_root", return_value=legacy), \
             mock.patch.object(ui_app.QFileDialog, "getExistingDirectory", return_value=""), \
             mock.patch.object(ui_app.QMessageBox, "question") as question:
            chosen = ui_app.choose_initial_root(settings)
        self.assertEqual(chosen, portable)
        self.assertEqual(settings.get("root_dir"), str(portable))
        self.assertTrue(portable.is_dir())
        question.assert_not_called()


if __name__ == "__main__":
    unittest.main()
