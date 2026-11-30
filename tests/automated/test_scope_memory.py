"""호출 경로별 상주·커밋 변화와 누락 프레임 처리를 검증한다."""

import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics.scope_memory import OUTSIDE, ScopeMemory


class ScopeMemoryTests(unittest.TestCase):
    def test_counter_read_time_accumulates_only_around_reads(self):
        memory = ScopeMemory(lambda: {"available": True, "working_set_bytes": 0, "private_bytes": 0})
        with patch("ferrial_drive.diagnostics.scope_memory.perf_counter_ns", side_effect=[0, 5, 10, 17, 20, 29]):
            memory.begin()
            memory.switch("draw_submit")
            memory.finish({"frame": 1})
        self.assertEqual(memory.read_ns, 5 + 7 + 9)

    def test_nested_paths_release_and_missing_sample(self):
        samples = iter([10, 11, 15, 12, 18, 20, 20, None])

        def read():
            value = next(samples)
            return {"available": value is not None, "working_set_bytes": value, "private_bytes": value}

        memory = ScopeMemory(read)
        memory.begin()
        with memory.scope(("update.targets",)):
            with memory.scope(("update.targets", "update.hud.world_view")):
                pass
        row = {"frame": 7}
        memory.finish(row)
        paths = row["memory_paths"]
        self.assertEqual(paths[OUTSIDE]["working_set_bytes"], 3)
        self.assertEqual(paths["update.targets"]["working_set_bytes"], 10)
        self.assertEqual(paths["update.targets / update.hud.world_view"]["working_set_bytes"], -3)
        self.assertEqual(sum(v["private_bytes"] for v in paths.values()), 10)
        self.assertEqual(memory.totals["update.targets"]["working_set_bytes_max_frame"], 7)
        memory.begin()
        missing = {"frame": 8}
        memory.finish(missing)
        self.assertNotIn("memory_paths", missing)
        self.assertEqual((memory.valid_frames, memory.missing_frames), (1, 1))
