"""호출 경로별 상주·커밋 변화와 누락 프레임 처리를 검증한다."""

import unittest

from ferrial_drive.diagnostics.scope_memory import OUTSIDE, ScopeMemory


class ScopeMemoryTests(unittest.TestCase):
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
