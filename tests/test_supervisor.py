"""supervisor 集成单测：用桩 basalt 验证启动/停止/状态/工具命令/进程树。
Supervisor integration tests against the stub basalt."""

import os
import tempfile
import unittest
from pathlib import Path

import helpers
from helpers import free_port, make_stub_wrapper, pid_alive, wait_until

from basalt_launcher.config import ConfigStore, FlagIndex
from basalt_launcher.core import AppState, BasaltLayout
from basalt_launcher.supervisor import BasaltController, ControllerError, ServerState


def build(root: Path, port: int, tag: str = "v0.0.0-test", extra_env: dict | None = None):
    layout = BasaltLayout.standard(root)
    layout.versions.mkdir(parents=True, exist_ok=True)
    make_stub_wrapper(layout.version_dir(tag) / "bin")
    app_state = AppState(layout.data_dir / "state.json")
    app_state.set("installed_tag", tag)
    store = ConfigStore(layout, app_state, FlagIndex.bundled())
    data = store.ensure_exists()
    data["models"] = [{"model": "m.basalt", "alias": "m"}]
    data["server"]["port"] = port
    store.save(data, reason="seed")
    env = {"PYTHONPATH": helpers.SRC}
    env.update(extra_env or {})
    ctrl = BasaltController(layout, app_state, port=port, poll_interval=0.15,
                            startup_timeout=12.0, extra_env=env)
    return ctrl, layout, app_state, store


class SupervisorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_start_running_stop(self):
        ctrl, layout, app_state, store = build(self.root, free_port())
        try:
            ctrl.start()
            self.assertTrue(wait_until(lambda: ctrl.state == ServerState.RUNNING),
                            "never reached RUNNING: " + ctrl.detail)
            self.assertEqual(ctrl.last_health.load_percent, 100.0)
            ctrl.stop()
            self.assertEqual(ctrl.state, ServerState.STOPPED)
        finally:
            if ctrl.state not in (ServerState.STOPPED, ServerState.FAILED):
                ctrl.stop()

    def test_double_start_raises(self):
        ctrl, layout, app_state, store = build(self.root, free_port())
        try:
            ctrl.start()
            with self.assertRaises(ControllerError):
                ctrl.start()
        finally:
            if ctrl.state not in (ServerState.STOPPED, ServerState.FAILED):
                ctrl.stop()

    def test_missing_version_raises(self):
        ctrl, layout, app_state, store = build(self.root, free_port())
        app_state.set("installed_tag", "v-nope")
        with self.assertRaises(ControllerError):
            ctrl.start()

    def test_config_error_exit_78(self):
        ctrl, layout, app_state, store = build(
            self.root, free_port(), extra_env={"STUB_EXIT_CODE": "78"})
        try:
            ctrl.start()
            self.assertTrue(wait_until(lambda: ctrl.state == ServerState.FAILED))
            self.assertIn("78", ctrl.detail)
        finally:
            if ctrl.state not in (ServerState.STOPPED, ServerState.FAILED):
                ctrl.stop()

    def test_tool_commands(self):
        ctrl, layout, app_state, store = build(self.root, free_port())
        doc = ctrl.doctor()
        self.assertEqual(doc.code, 0)
        self.assertIn("ok", doc.output)
        chk = ctrl.config_check()
        self.assertEqual(chk.code, 0)

    @unittest.skipIf(os.name == "nt", "POSIX process-group semantics")
    def test_process_tree_killed(self):
        pidfile = self.root / "child.pid"
        ctrl, layout, app_state, store = build(
            self.root, free_port(),
            extra_env={"STUB_CHILDREN": "1", "STUB_PIDFILE": str(pidfile)})
        try:
            ctrl.start()
            self.assertTrue(wait_until(lambda: ctrl.state == ServerState.RUNNING))
            child_pid = int(pidfile.read_text())
            self.assertTrue(pid_alive(child_pid))
            ctrl.stop()
            self.assertTrue(wait_until(lambda: not pid_alive(child_pid)),
                            "child survived tree kill")
        finally:
            if ctrl.state not in (ServerState.STOPPED, ServerState.FAILED):
                ctrl.stop()


if __name__ == "__main__":
    unittest.main()

