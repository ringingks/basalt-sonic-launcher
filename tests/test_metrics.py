import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from basalt_launcher.core.metrics import (
    dir_size_bytes,
    disk_free_total_gb,
    process_rss_mb,
    process_vram_mb,
)


class MetricsTest(unittest.TestCase):
    def test_rss_self(self):
        # 自身进程 RAM 应可读到 / own process RAM readable
        val = process_rss_mb(os.getpid())
        self.assertIsNotNone(val)
        self.assertGreater(val, 0)

    def test_rss_bad_pid(self):
        self.assertIsNone(process_rss_mb(0))
        self.assertIsNone(process_rss_mb(999999999))

    def test_vram_non_windows(self):
        if sys.platform == "win32":
            self.skipTest("windows-only path")
        self.assertIsNone(process_vram_mb(os.getpid()))

    def test_dir_size_and_cache(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.bin").write_bytes(b"x" * 10)
            (root / "sub").mkdir()
            (root / "sub" / "b.bin").write_bytes(b"y" * 5)
            self.assertEqual(dir_size_bytes(root, max_age=0), 15)
            (root / "c.bin").write_bytes(b"z" * 7)
            # 缓存期内不重算 / cached value returned within max_age
            self.assertEqual(dir_size_bytes(root, max_age=60), 15)
            self.assertEqual(dir_size_bytes(root, max_age=0), 22)

    def test_dir_size_missing(self):
        self.assertIsNone(dir_size_bytes(Path("/nonexistent-dir-xyz"), max_age=0))

    def test_disk_free_total(self):
        with tempfile.TemporaryDirectory() as td:
            val = disk_free_total_gb(Path(td))
            self.assertIsNotNone(val)
            free, total = val
            self.assertGreater(total, free)
            self.assertGreater(free, 0)


if __name__ == "__main__":
    unittest.main()
