import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from basalt_launcher.core.webui_stats import fetch_json, parse_webui_stats


class ParseTest(unittest.TestCase):
    def test_exact_schema(self):
        # basalt 真实 schema：live.tok_s / live.prefill_tok_s_mean / engine.expert_total
        got = parse_webui_stats({
            "live": {"tok_s": 307.7, "prefill_tok_s_mean": 14467.0,
                     "slots": {"active": 1, "total": 2}},
            "engine": {"expert_total": 256},
        })
        self.assertEqual(got["decode_tps"], 307.7)
        self.assertEqual(got["prefill_tps"], 14467.0)
        self.assertEqual(got["expert_count"], 256)
        self.assertEqual(got["slots_busy"], 1)

    def test_fallback_legacy_keys(self):
        got = parse_webui_stats({"decode_tps": 12.5, "prefill_tps": 3, "expert_pct": 50})
        self.assertEqual(got["decode_tps"], 12.5)
        self.assertEqual(got["prefill_tps"], 3)
        self.assertEqual(got["expert_count"], 50)

    def test_nested_and_alternates(self):
        got = parse_webui_stats({"data": {"tok_per_s_decode": "12.5", "cache_hit_pct": 69}})
        self.assertEqual(got["decode_tps"], 12.5)
        self.assertEqual(got["cache_pct"], 69)

    def test_garbage(self):
        # 垃圾输入：各桶全 None / all buckets None on garbage
        self.assertTrue(all(v is None for v in parse_webui_stats(None).values()))
        self.assertTrue(all(v is None for v in parse_webui_stats("x").values()))


class SystemStateTest(unittest.TestCase):
    def test_exact_ram_gpu(self):
        # basalt 真实 schema：ram.{used,total}_gib 与 gpu.{used,total}_mib
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({
            "ram": {"used_gib": 12.3, "total_gib": 32.0},
            "gpu": {"used_mib": 7000, "total_mib": 8000},
        })
        self.assertAlmostEqual(got["mem_used"], 12.3)
        self.assertAlmostEqual(got["mem_total"], 32.0)
        self.assertAlmostEqual(got["vram_used"], 7000 / 1024)
        self.assertAlmostEqual(got["vram_total"], 8000 / 1024)

    def test_plain_gb_keys(self):
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({
            "mem_used_gb": 12.3, "mem_total_gb": 32.0,
            "vram_used_gb": 6.8, "vram_total_gb": 8.0,
        })
        self.assertAlmostEqual(got["mem_used"], 12.3)
        self.assertAlmostEqual(got["vram_used"], 6.8)

    def test_nested_bytes_normalized(self):
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({"memory": {"used_bytes": 12 * 1024**3, "total_bytes": 32 * 1024**3}})
        self.assertAlmostEqual(got["mem_used"], 12.0)
        self.assertAlmostEqual(got["mem_total"], 32.0)

    def test_nested_ram_gpu(self):
        # ram/gpu 嵌套任意层也应定位到 / locate nested ram/gpu dicts at any depth
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({"system": {"hw": {"ram": {"used_gib": 8.0, "total_gib": 32.0},
                                                    "gpu": {"used_mib": 4096, "total_mib": 8192}}}})
        self.assertAlmostEqual(got["mem_used"], 8.0)
        self.assertAlmostEqual(got["mem_total"], 32.0)
        self.assertAlmostEqual(got["vram_used"], 4.0)
        self.assertAlmostEqual(got["vram_total"], 8.0)

    def test_gpu_family_not_feeding_mem(self):
        # gpu 系键（含 mem_used 字样）不得喂内存桶 / gpu-family keys must not feed mem
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({"system": {"gpu": {"mem_used": 7000, "mem_total": 8000}}})
        self.assertIsNone(got.get("mem_used"))
        self.assertIsNone(got.get("mem_total"))

    def test_bytes_suffix(self):
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({"ram": {"used_bytes": 8 * 1024**3, "total_bytes": 32 * 1024**3},
                                  "gpu": {"used_bytes": 4 * 1024**3, "total_bytes": 8 * 1024**3}})
        self.assertAlmostEqual(got["mem_used"], 8.0)
        self.assertAlmostEqual(got["vram_used"], 4.0)

    def test_hardware_snapshot(self):
        # 真机 hardware 快照：ram_used/ram_total 内存、mem_used/mem_total 显存（字节）
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({"hardware": {
            "ram_used": 12 * 1024**3, "ram_total": 32 * 1024**3,
            "mem_used": 7 * 1024**3, "mem_total": 8 * 1024**3,
        }})
        self.assertAlmostEqual(got["mem_used"], 12.0)
        self.assertAlmostEqual(got["mem_total"], 32.0)
        self.assertAlmostEqual(got["vram_used"], 7.0)
        self.assertAlmostEqual(got["vram_total"], 8.0)

    def test_machine_exact_schema(self):
        # basalt ui_state.py 真实 schema：machine.ram gib / machine.gpu mib
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({"machine": {
            "ram": {"used_gib": 12.3, "total_gib": 32.0},
            "gpu": {"used_mib": 7000, "total_mib": 8000, "util_pct": 40},
        }})
        self.assertAlmostEqual(got["mem_used"], 12.3)
        self.assertAlmostEqual(got["mem_total"], 32.0)
        self.assertAlmostEqual(got["vram_used"], 7000 / 1024)
        self.assertAlmostEqual(got["vram_total"], 8000 / 1024)

    def test_machine_ram_none(self):
        from basalt_launcher.core.webui_stats import parse_system_state
        got = parse_system_state({"machine": {"ram": None,
                                              "gpu": {"used_mib": 1024, "total_mib": 8192}}})
        self.assertIsNone(got.get("mem_used"))
        self.assertAlmostEqual(got.get("vram_used"), 1.0)

    def test_stream_file(self):
        import tempfile
        from basalt_launcher.core.webui_stats import fetch_system_state
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as fh:
            fh.write("data: {\"mem_used_gb\": 1.0, \"mem_total_gb\": 2.0}\n")
            path = fh.name
        got = fetch_system_state(Path(path).as_uri(), timeout=2.0)
        Path(path).unlink()
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["mem_used"], 1.0)

    def test_missing_returns_none(self):
        from basalt_launcher.core.webui_stats import fetch_system_state
        self.assertIsNone(fetch_system_state("http://127.0.0.1:1/nope", timeout=0.5))


if __name__ == "__main__":
    unittest.main()
