"""updater.releases 的离线单测：纯逻辑，不需要网络 / GPU / Windows。
Offline unit tests for updater.releases: pure logic, no network/GPU/Windows needed."""

import sys
import unittest
from pathlib import Path

# src 布局未安装时也能导入被测包。
# Make the src layout importable without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from basalt_launcher.updater import releases as R

# 取自上游 docs/release-manifest.md 的 schema 1 示例。
# Fixture taken from the schema-1 example in upstream docs/release-manifest.md.
MANIFEST_FIXTURE = {
    "schema": 1,
    "version": "0.7.4",
    "tag": "v0.7.4",
    "commit": "0123456789abcdef0123456789abcdef01234567",
    "min_driver": 580,
    "assets": [
        {"name": "basalt-v0.7.4-linux-x64.tar.gz", "platform": "linux-x64",
         "size": 123456789, "sha256": "ab" * 32, "cuda_version": "13.0.2"},
        {"name": "basalt-v0.7.4-windows-x64.zip", "platform": "windows-x64",
         "size": 111000000, "sha256": "cd" * 32, "cuda_version": "13.0.2"},
    ],
}

# releases/latest 的响应样本（Summary 行为上游约定的 body 首段）。
# Sample releases/latest payload (the Summary line is the upstream-convention
# first paragraph of the body).
RELEASE_FIXTURE = {
    "tag_name": "v0.11.0",
    "name": "v0.11.0",
    "prerelease": False,
    "draft": False,
    "published_at": "2026-12-23T00:00:00Z",
    "body": "Summary: 分卷包与 DeepSeek-V4.1 原生包。\n\n## Highlights\n- a\n- b\n",
}


class ParseVersionTest(unittest.TestCase):
    def test_parses_valid_tag(self):
        self.assertEqual(R.parse_version("v0.11.0"), (0, 11, 0))

    def test_rejects_bad_tag(self):
        for bad in ("0.11.0", "v0.11", "vX.Y.Z", ""):
            with self.assertRaises(ValueError):
                R.parse_version(bad)


class ParseManifestTest(unittest.TestCase):
    def test_parses_schema1(self):
        m = R.parse_manifest(MANIFEST_FIXTURE)
        self.assertEqual(m.schema, 1)
        self.assertEqual(m.min_driver, 580)
        self.assertEqual(len(m.assets), 2)

    def test_rejects_unknown_schema(self):
        bad = dict(MANIFEST_FIXTURE, schema=2)
        with self.assertRaises(R.ManifestError):
            R.parse_manifest(bad)

    def test_rejects_missing_field(self):
        bad = {k: v for k, v in MANIFEST_FIXTURE.items() if k != "min_driver"}
        with self.assertRaises(R.ManifestError):
            R.parse_manifest(bad)

    def test_rejects_bad_commit(self):
        bad = dict(MANIFEST_FIXTURE, commit="not-hex")
        with self.assertRaises(R.ManifestError):
            R.parse_manifest(bad)


class AssetSelectionTest(unittest.TestCase):
    def test_selects_windows_x64(self):
        m = R.parse_manifest(MANIFEST_FIXTURE)
        a = R.select_windows_x64(m)
        self.assertIsNotNone(a)
        assert a is not None
        self.assertEqual(a.name, "basalt-v0.7.4-windows-x64.zip")
        self.assertEqual(a.size, 111000000)


class ReleaseParsingTest(unittest.TestCase):
    def test_parses_release_and_summary(self):
        info = R.parse_release(RELEASE_FIXTURE)
        self.assertEqual(info.version, (0, 11, 0))
        self.assertFalse(info.prerelease)
        self.assertFalse(info.draft)
        self.assertEqual(info.summary, "分卷包与 DeepSeek-V4.1 原生包。")

    def test_manifest_parsed_when_supplied(self):
        info = R.parse_release(RELEASE_FIXTURE, manifest_obj=MANIFEST_FIXTURE)
        self.assertIsNotNone(info.manifest)
        assert info.manifest is not None
        self.assertEqual(info.manifest.tag, "v0.7.4")


class FetchInjectionTest(unittest.TestCase):
    def test_fetch_uses_injected_callable(self):
        def fake_fetch(url: str):
            self.assertEqual(url, R.API_LATEST_RELEASE)
            return RELEASE_FIXTURE
        info = R.fetch_latest_release(fetch=fake_fetch)
        self.assertEqual(info.tag, "v0.11.0")


class VersionCompareTest(unittest.TestCase):
    def test_orders_versions(self):
        self.assertGreater(R.parse_version("v0.11.0"), R.parse_version("v0.9.0"))
        self.assertGreater(R.parse_version("v0.10.0"), R.parse_version("v0.9.9"))
        self.assertEqual(R.parse_version("v0.11.0"), R.parse_version("v0.11.0"))


if __name__ == "__main__":
    unittest.main()
