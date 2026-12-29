"""端到端集成：启动/停止/改配置/重启/更新全链路（桩 basalt）。
End-to-end integration: start/stop/config-edit/restart/update with the stub."""

import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path

import helpers
from helpers import SRC, free_port, make_stub_wrapper, make_wrapper_lines, wait_until

from basalt_launcher.config import ConfigStore, FlagIndex
from basalt_launcher.core import AppState, BasaltLayout
from basalt_launcher.supervisor import BasaltController, ServerState
from basalt_launcher.updater.download import download_asset
from basalt_launcher.updater.install import Installer
from basalt_launcher.updater.schedule import UpdateSchedule
from basalt_launcher.updater.verify import verify_asset_sha256


class FakeOpener:
    def __init__(self, data: bytes):
        self.data = data

    def __call__(self, url: str, offset: int):
        return 200, io.BytesIO(self.data[offset:])


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.layout = BasaltLayout.standard(self.root)
        self.layout.versions.mkdir(parents=True, exist_ok=True)
        make_stub_wrapper(self.layout.version_dir("v1") / "bin")
        self.app_state = AppState(self.layout.data_dir / "state.json")
        self.app_state.set("installed_tag", "v1")
        self.store = ConfigStore(self.layout, self.app_state, FlagIndex.bundled())
        self.port = free_port()
        data = self.store.ensure_exists()
        data["models"] = [{"model": "m.basalt", "alias": "m"}]
        data["server"]["port"] = self.port
        self.store.save(data, reason="seed")
        self.ctrl = BasaltController(
            self.layout, self.app_state, port=self.port, poll_interval=0.15,
            startup_timeout=12.0,
            extra_env={"PYTHONPATH": SRC},
        )

    def tearDown(self):
        if self.ctrl.state not in (ServerState.STOPPED, ServerState.FAILED):
            self.ctrl.stop()
        self._tmp.cleanup()

    def test_full_lifecycle(self):
        self.ctrl.start()
        self.assertTrue(wait_until(lambda: self.ctrl.state == ServerState.RUNNING),
                        self.ctrl.detail)
        # 运行中的配置指纹：漂移检测的基准。Baseline hash of the running config.
        self.store.record_running()
        # 运行中改配置：出现漂移提示；停止后再启动，漂移消失。
        # Edit while running: drift appears; restart clears it.
        cfg = self.store.load()
        cfg["server"]["max_queue"] = 7
        self.store.save(cfg, reason="edit")
        self.assertTrue(self.store.drift())
        self.ctrl.stop()
        self.assertEqual(self.ctrl.state, ServerState.STOPPED)
        self.ctrl.start()
        self.assertTrue(wait_until(lambda: self.ctrl.state == ServerState.RUNNING),
                        self.ctrl.detail)
        # 用新配置重启后记录指纹：漂移应消失。Record after restart: drift clears.
        self.store.record_running()
        self.assertFalse(self.store.drift())

    def test_update_flow(self):
        marker = self.root / "v2-ran"
        # 构造 v2 包：包装器先打标记再转发到桩。
        # Build the v2 archive: the wrapper touches a marker, then forwards.
        lines = make_wrapper_lines(["touch \"" + str(marker) + "\""])
        import tarfile
        build = self.root / "build-v2"
        (build / "bin").mkdir(parents=True)
        exe = build / "bin" / "basalt"
        exe.write_text("\n".join(lines) + "\n")
        exe.chmod(0o755)
        archive = self.root / "v2.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(exe, arcname="bin/basalt")
        payload = archive.read_bytes()
        sha = hashlib.sha256(payload).hexdigest()
        # 下载（假网络）+ 校验 + 安装。Download (fake network), verify, install.
        self.layout.updates_dir.mkdir(parents=True, exist_ok=True)
        res = download_asset("https://example.com/v2.tar.gz",
                             self.layout.updates_dir / "v2.tar.gz",
                             expected_sha256=sha, opener=FakeOpener(payload))
        verify_asset_sha256(res.path, sha)
        old_pp = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = (SRC + os.pathsep + old_pp) if old_pp else SRC
        try:
            outcome = Installer(self.layout, self.ctrl, self.app_state).install(
                "v2", res.path, restart=False)
        finally:
            if old_pp is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = old_pp
        self.assertTrue(outcome.success, outcome.message)
        self.assertEqual(self.app_state.get("installed_tag"), "v2")
        # 安装期的暂存复检也会触发标记；清掉后重启，标记必须再现。
        # Staged rechecks also run the wrapper; clear it, restart, expect it back.
        if marker.exists():
            marker.unlink()
        self.ctrl.start()
        self.assertTrue(wait_until(lambda: self.ctrl.state == ServerState.RUNNING),
                        self.ctrl.detail)
        self.assertTrue(marker.exists(), "v2 wrapper never ran")
        self.ctrl.stop()


class ScheduleTest(unittest.TestCase):
    def test_once_per_day(self):
        with tempfile.TemporaryDirectory() as td:
            state = AppState(Path(td) / "state.json")
            sched = UpdateSchedule(state)
            self.assertTrue(sched.is_due("2026-12-29"))
            sched.mark_checked("2026-12-29")
            self.assertFalse(sched.is_due("2026-12-29"))
            self.assertTrue(sched.is_due("2026-12-30"))


if __name__ == "__main__":
    unittest.main()

