"""单实例互斥锁单测：同路径二次加锁失败、释放后可重加。
Single-instance lock tests: second acquire on same path fails; re-acquire after release."""

import tempfile
import unittest
from pathlib import Path

from basalt_launcher.core.single_instance import SingleInstanceLock


class SingleInstanceLockTest(unittest.TestCase):
    def test_second_acquire_fails_then_release_allows(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "launcher.lock"
            first = SingleInstanceLock(path)
            second = SingleInstanceLock(path)
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(second.acquire())
            second.release()

    def test_release_is_idempotent_and_paths_independent(self):
        with tempfile.TemporaryDirectory() as td:
            a = SingleInstanceLock(Path(td) / "a.lock")
            b = SingleInstanceLock(Path(td) / "b.lock")
            self.assertTrue(a.acquire())
            self.assertTrue(b.acquire())
            a.release()
            a.release()  # 重复释放安全 / repeat release is safe
            self.assertTrue(SingleInstanceLock(Path(td) / "a.lock").acquire())
            b.release()


if __name__ == "__main__":
    unittest.main()
