"""API 중첩 이중 집계·예외 복구·Draw 경과 보존을 검사한다."""

from types import SimpleNamespace
import unittest

from ferrial_drive.diagnostics import draw_api_probe
from ferrial_drive.diagnostics.draw_api_probe import DrawApiProbe, category


class DrawApiProbeTests(unittest.TestCase):
    def test_nested_call_and_zero_frames_preserve_accounting(self):
        probe = DrawApiProbe()
        probe.owner = SimpleNamespace(stack=[["hud", 0, 0, ("hud",)]], instrumentation_ns=0, enemy_probe=None)
        inner = probe.wrap("glDrawArrays", lambda: 12)
        outer = probe.wrap("glDrawElements", inner, "PyOpenGL")
        self.assertEqual(outer(), 12)
        with probe.frame(1):
            self.assertEqual(outer(), 12)
        with probe.frame(2):
            pass
        result = probe.report()
        self.assertEqual(len(result["functions"]), 1)
        entry = result["functions"][0]
        self.assertEqual((entry["function"], entry["scope"], entry["calls_per_frame"]),
                         ("glDrawElements", ["hud"], .5))
        self.assertEqual(entry["wall_ms"]["count"], 2)
        self.assertEqual(entry["wall_ms"]["min"], 0)
        for row in result["frames"]:
            self.assertEqual(row["wall_ns"], sum(row[key] for key in
                ("api_wall_ns", "api_probe_ns", "scope_probe_ns", "auxiliary_probe_ns", "outside_api_ns")))
            self.assertGreaterEqual(row["outside_api_ns"], 0)

    def test_exception_and_context_restore(self):
        from OpenGL import GL
        original = GL.glDrawArrays
        probe = DrawApiProbe()
        def fail():
            raise ValueError("draw failed")
        with self.assertRaisesRegex(ValueError, "draw failed"), probe:
            with probe.frame(1):
                probe.wrap("glDrawArrays", fail)()
        self.assertIs(GL.glDrawArrays, original)
        self.assertIsNone(draw_api_probe.ACTIVE_PROBE)
        self.assertIsNone(probe.current)
        self.assertEqual(probe.depth, 0)
        self.assertEqual(probe.report()["functions"][0]["calls"], 1)

    def test_api_categories_keep_readback_separate(self):
        self.assertEqual(category("glGetBufferSubData"), "query_readback")
        self.assertEqual(category("glBufferSubData"), "upload_storage_map")
        self.assertEqual(category("glMemoryBarrier"), "sync_flush_barrier")
        self.assertEqual(category("glDispatchCompute"), "draw_dispatch")


if __name__ == "__main__":
    unittest.main()
