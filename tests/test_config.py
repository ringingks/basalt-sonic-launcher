"""配置模块单测：flags 元数据、存取、校验、漂移、历史。
Config module tests: flag metadata, store round-trip, validation, drift, history.
"""

import json
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401 - puts src/ on sys.path

from basalt_launcher.config import ConfigStore, FlagIndex, default_config
from basalt_launcher.core import AppState, BasaltLayout


class FlagIndexTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.idx = FlagIndex.bundled()

    def test_sections_present(self):
        for name in ("engine", "server", "bench", "launcher"):
            self.assertIn(name, self.idx.sections)
            self.assertGreater(len(self.idx.entries(name)), 0)

    def test_field_meta_kinds(self):
        port = self.idx.field_meta("server", "port")
        self.assertEqual(port.kind, "int")
        self.assertEqual(port.default, 8080)
        lazy = self.idx.field_meta("server", "lazy")
        self.assertEqual(lazy.kind, "switch")

    def test_entry_scope_keys(self):
        keys = self.idx.keys_of_scope("server", ("entry", "model-entry"))
        self.assertIn("model", keys)
        self.assertIn("gpu", keys)
        self.assertNotIn("api-key", keys)  # command-line 不入文件。CLI-only stays out.

    def test_by_hand_entries_exist(self):
        self.assertTrue(any(e.by_hand for e in self.idx.entries("server")))


class ConfigStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.layout = BasaltLayout.standard(self._tmp.name)
        self.layout.config_dir.mkdir(parents=True, exist_ok=True)
        self.store = ConfigStore(
            self.layout, AppState(self.layout.data_dir / "state.json"), FlagIndex.bundled()
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_ensure_exists_writes_default(self):
        data = self.store.ensure_exists()
        self.assertTrue(self.store.path.exists())
        self.assertEqual(data["version"], 2)
        self.assertEqual(data["server"]["port"], 8080)

    def test_save_makes_backup_and_history(self):
        self.store.ensure_exists()
        data = self.store.load()
        data["server"]["port"] = 9090
        res = self.store.save(data, reason="test")
        self.assertTrue(res.ok)
        self.assertTrue(self.store.path.with_suffix(".prev.json").exists())
        # init 一次 + test 一次 = 两份快照。One init + one test save.
        self.assertEqual(len(self.store.history()), 2)

    def test_validation_empty_models(self):
        errs = self.store.validate({"version": 2, "models": [], "server": {"port": 1}})
        self.assertTrue(any("models" in e for e in errs))

    def test_validation_ok_with_model(self):
        cfg = {"version": 2, "models": [{"model": "m.basalt", "alias": "m"}],
               "server": {"port": 1}}
        self.assertEqual(self.store.validate(cfg), [])

    def test_drift_after_edit(self):
        self.store.ensure_exists()
        self.store.record_running()
        self.assertFalse(self.store.drift())
        data = self.store.load()
        data["server"]["max_queue"] = 5
        self.store.save(data, reason="edit")
        self.assertTrue(self.store.drift())

    def test_comments_detection(self):
        self.store.path.write_text(
            json.dumps(default_config()) + "\n// 注释行\n", encoding="utf-8")
        # 带注释的文件必须能加载（剥离注释后解析）。A commented file must load.
        loaded = self.store.load()
        self.assertEqual(loaded["version"], 2)
        res = self.store.save(loaded, reason="c")
        self.assertTrue(res.comments_dropped)


class ResolveConfigFileTest(unittest.TestCase):
    """配置文件解析：主目录根部 basalt_config.json 优先（basalt 实际落点），
    config/basalt_config.json 兜底。
    Config resolution: root-level basalt_config.json wins (basalt's real file);
    config/basalt_config.json is the fallback."""

    def test_root_wins_when_both_exist(self):
        # 两处都有文件时主目录优先 / root wins when both exist
        with tempfile.TemporaryDirectory() as tmp:
            layout = BasaltLayout.standard(tmp)
            layout.config_dir.mkdir()
            layout.config_file.write_text("{}", encoding="utf-8")
            (layout.root / "basalt_config.json").write_text("{}", encoding="utf-8")
            self.assertEqual(layout.resolve_config_file(), layout.root / "basalt_config.json")

    def test_falls_back_to_root_level(self):
        with tempfile.TemporaryDirectory() as tmp:
            layout = BasaltLayout.standard(tmp)
            (layout.root / "basalt_config.json").write_text("{}", encoding="utf-8")
            self.assertEqual(layout.resolve_config_file(), layout.root / "basalt_config.json")

    def test_default_when_neither_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            layout = BasaltLayout.standard(tmp)
            self.assertEqual(layout.resolve_config_file(), layout.config_file)

    def test_store_uses_resolved_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            layout = BasaltLayout.standard(tmp)
            (layout.root / "basalt_config.json").write_text(
                json.dumps(default_config()), encoding="utf-8")
            state = AppState(layout.data_dir)
            store = ConfigStore(layout, state)
            self.assertEqual(store.path, layout.root / "basalt_config.json")
            self.assertEqual(store.load()["version"], 2)


if __name__ == "__main__":
    unittest.main()
