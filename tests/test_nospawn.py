import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from basalt_launcher.core.nospawn import no_console_kwargs


class NoSpawnTest(unittest.TestCase):
    def test_returns_dict(self):
        kw = no_console_kwargs()
        self.assertIsInstance(kw, dict)

    def test_windows_only_key(self):
        kw = no_console_kwargs()
        if sys.platform == "win32":
            self.assertEqual(kw, {"creationflags": 0x08000000})
        else:
            self.assertEqual(kw, {})


if __name__ == "__main__":
    unittest.main()
