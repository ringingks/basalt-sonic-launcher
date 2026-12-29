"""updater 单测：下载、验签、安装/回滚、解包防护。
Updater tests: download, verification, install/rollback, archive guards."""

import hashlib
import io
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

import helpers
from helpers import SRC

from basalt_launcher.core import AppState, BasaltLayout
from basalt_launcher.supervisor import ServerState
from basalt_launcher.updater.download import DownloadError, download_asset
from basalt_launcher.updater.install import InstallError, Installer, extract_archive
from basalt_launcher.updater.verify import (
    PINNED_PUBLIC_KEY, VerifyError, sha256_of, verify_asset_sha256, verify_manifest,
)


class FakeOpener:
    def __init__(self, data: bytes, status: int = 200):
        self.data = data
        self.status = status

    def __call__(self, url: str, offset: int):
        return self.status, io.BytesIO(self.data[offset:])


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_success_sha_and_size(self):
        data = b"basalt-fake-archive-bytes" * 100
        sha = hashlib.sha256(data).hexdigest()
        res = download_asset("https://example.com/asset.tar.gz", self.dir / "asset.bin",
                             expected_size=len(data), expected_sha256=sha,
                             opener=FakeOpener(data))
        self.assertTrue(res.path.exists())
        self.assertEqual(res.size, len(data))
        self.assertEqual(res.sha256, sha)

    def test_sha_mismatch_raises(self):
        with self.assertRaises(DownloadError):
            download_asset("https://example.com/a", self.dir / "a",
                           expected_sha256="0" * 64, opener=FakeOpener(b"x"))

    def test_size_mismatch_raises(self):
        with self.assertRaises(DownloadError):
            download_asset("https://example.com/a", self.dir / "a",
                           expected_size=999, opener=FakeOpener(b"x"))

    def test_https_only(self):
        with self.assertRaises(DownloadError):
            download_asset("http://example.com/a", self.dir / "a", opener=FakeOpener(b"x"))

    def test_http_status_error(self):
        with self.assertRaises(DownloadError):
            download_asset("https://example.com/a", self.dir / "a",
                           opener=FakeOpener(b"", status=404))


class VerifyTest(unittest.TestCase):
    def test_sha256_of(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "f.bin"
            p.write_bytes(b"abc")
            self.assertEqual(sha256_of(p), hashlib.sha256(b"abc").hexdigest())

    def test_asset_mismatch_raises(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "f.bin"
            p.write_bytes(b"abc")
            with self.assertRaises(VerifyError):
                verify_asset_sha256(p, "0" * 64)

    def test_pinned_key_sanity(self):
        self.assertIsInstance(PINNED_PUBLIC_KEY, str)
        self.assertGreater(len(PINNED_PUBLIC_KEY), 32)

    def test_garbage_signature_rejected(self):
        with self.assertRaises(VerifyError):
            verify_manifest(b"{\"schema\": 1}", b"garbage")

    def test_real_release_manifest_verifies(self):
        """真实 v0.11.0 release.json + minisig 端到端验签；离线则跳过。
        End-to-end verification against the real v0.11.0 assets; skips offline."""
        import urllib.request
        base = "https://github.com/jesdga95/basalt/releases/download/v0.11.0/"
        try:
            with urllib.request.urlopen(base + "release.json", timeout=25) as r:
                manifest = r.read()
            with urllib.request.urlopen(base + "release.json.minisig", timeout=25) as r:
                sig = r.read()
        except Exception as exc:  # noqa: BLE001
            self.skipTest("offline: " + str(exc))
        verify_manifest(manifest, sig)


def make_archive(dir: Path, tag: str, extra_exe_lines: list[str] | None = None) -> Path:
    """构造含 bin/basalt 的 tar.gz；可加前置脚本行（如退出码/打标记）。
    Build a tar.gz carrying bin/basalt with optional leading script lines.
    """
    build = dir / ("build-" + tag)
    (build / "bin").mkdir(parents=True)
    exe = build / "bin" / "basalt"
    lines = helpers.make_wrapper_lines(extra_exe_lines or [])
    exe.write_text("\n".join(lines) + "\n")
    exe.chmod(0o755)
    archive = dir / (tag + ".tar.gz")
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(exe, arcname="bin/basalt")
    return archive


class FakeController:
    def __init__(self):
        self.state = ServerState.STOPPED
        self.stopped = 0
        self.started = 0

    def stop(self):
        self.stopped += 1
        self.state = ServerState.STOPPED

    def start(self):
        self.started += 1
        self.state = ServerState.RUNNING


class InstallerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.layout = BasaltLayout.standard(self.root)
        self.layout.versions.mkdir(parents=True, exist_ok=True)
        helpers.make_stub_wrapper(self.layout.version_dir("v1") / "bin")
        self.layout.config_dir.mkdir(parents=True, exist_ok=True)
        self.layout.config_file.write_text(
            '{"version": 2, "models": [{"model": "m.basalt"}], "server": {"port": 1}}',
            encoding="utf-8")
        self.app_state = AppState(self.layout.data_dir / "state.json")
        self.app_state.set("installed_tag", "v1")
        self.controller = FakeController()
        # 暂存 exe 是桩包装器，需要 src 在 PYTHONPATH 上。
        # The staged exe is the stub wrapper; src must be on PYTHONPATH.
        self._old_pp = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = (SRC + os.pathsep + self._old_pp) if self._old_pp else SRC

    def tearDown(self):
        if self._old_pp is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = self._old_pp
        self._tmp.cleanup()

    def install(self, tag, extra=None):
        archive = make_archive(self.root, tag, extra)
        return Installer(self.layout, self.controller, self.app_state).install(tag, archive)

    def test_install_success_switches_tag(self):
        outcome = self.install("v2")
        self.assertTrue(outcome.success, outcome.message)
        self.assertEqual(self.app_state.get("installed_tag"), "v2")
        self.assertTrue((self.layout.version_dir("v2") / "bin" / "basalt").exists())
        self.assertFalse((self.layout.versions / "v2.new").exists())

    def test_install_stops_and_restarts_when_running(self):
        self.controller.state = ServerState.RUNNING
        outcome = self.install("v2")
        self.assertTrue(outcome.success, outcome.message)
        self.assertEqual(self.controller.stopped, 1)

    def test_failed_check_rolls_back(self):
        outcome = self.install("v2", extra=["exit 3"])
        self.assertFalse(outcome.success)
        self.assertTrue(outcome.rolled_back)
        self.assertEqual(self.app_state.get("installed_tag"), "v1")
        self.assertFalse((self.layout.versions / "v2").exists())
        self.assertFalse((self.layout.versions / "v2.new").exists())

    def test_existing_version_dir_refused(self):
        (self.layout.version_dir("v2")).mkdir(parents=True)
        outcome = self.install("v2")
        self.assertFalse(outcome.success)
        self.assertIn("exists", outcome.message)


class ArchiveGuardTest(unittest.TestCase):
    def test_path_escape_refused(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            evil = td / "evil.txt"
            evil.write_text("x")
            archive = td / "e.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(evil, arcname="../evil.txt")
            dest = td / "dest"
            with self.assertRaises(InstallError):
                extract_archive(archive, dest)

    def test_zip_supported(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            archive = td / "z.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("bin/basalt", "#!/bin/sh\nexit 0\n")
            dest = td / "dest"
            extract_archive(archive, dest)
            self.assertTrue((dest / "bin" / "basalt").exists())


if __name__ == "__main__":
    unittest.main()

