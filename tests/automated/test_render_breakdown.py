"""직접 조작 입력·표본 상한·진단 후 원상 복구를 검사한다."""

from contextlib import contextmanager
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics.frame_benchmark import benchmark_program
from ferrial_drive.diagnostics.full_call_trace import FullCallTrace
from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown


class FullCallTraceTests(unittest.TestCase):
    def test_unlisted_python_and_c_calls_keep_their_parents(self):
        def child():
            return len("enemy")

        def parent():
            return child() + child()

        trace = FullCallTrace([3])
        with trace.phase(2, "draw_submit"):
            parent()
        with trace.phase(3, "draw_submit"):
            parent()
        self.assertEqual(set(trace.frames), {3})
        rows = trace.frames[3]["draw_submit"]["nodes"]
        child_id = next(index for index, row in enumerate(rows) if row[1].endswith(".child"))
        self.assertEqual(trace.frames[3]["draw_submit"]["python_locations"][child_id],
                         (child.__code__.co_filename, child.__code__.co_firstlineno))
        owner, _, calls, _, _ = rows[child_id]
        self.assertTrue(rows[owner][1].endswith(".parent"))
        self.assertEqual(calls, 2)
        self.assertTrue(any(row[:3] == (child_id, "[C] builtins.len", 2) for row in rows))
        self.assertEqual(rows[0][4], sum(row[3] for row in rows))
        measured = trace.frames[3]["draw_submit"]
        self.assertGreater(measured["profile_callback_count"], 0)
        self.assertGreater(measured["profile_callback_ns"], 0)
        self.assertEqual(measured["function_accounted_ns"], rows[0][4])
        self.assertEqual(measured["elapsed_ns"], measured["function_accounted_ns"]
                         + measured["profile_callback_ns"] + measured["accounting_residual_ns"])
        self.assertEqual(measured["accounting_residual_ns"], 0)
        self.assertGreaterEqual(measured["profile_setup_ns"], 0)
        self.assertGreaterEqual(measured["profile_finalize_ns"], 0)

    def test_exception_restores_profiler(self):
        trace = FullCallTrace([1])
        previous = sys.getprofile()
        with self.assertRaisesRegex(ValueError, "enemy"), trace.phase(1, "update"):
            raise ValueError("enemy")
        self.assertIs(sys.getprofile(), previous)
        self.assertIn("update", trace.frames[1])


class FakeTimer:
    available = True

    def __init__(self, pico):
        self.samples_ms = []

    def begin(self, sink=None):
        pass

    def end(self):
        self.samples_ms.append(1)

    def collect(self):
        pass

    def close(self):
        pass


class InteractiveBenchmarkTests(unittest.TestCase):
    def run_frames(self, interactive):
        events, deltas = [], []
        pico = SimpleNamespace(SDL_QUIT=256, SDL_RenderFlush=lambda renderer: None, renderer=None)
        app = SimpleNamespace(running=True, handle_event=events.append, update=deltas.append, draw=lambda: None)
        canvas = SimpleNamespace(pico=pico, present=lambda: None)
        key_down, key_up, quit_event = (SimpleNamespace(type=value) for value in (10, 11, 256))
        ticks = iter(i*.01 for i in range(200))
        with patch("ferrial_drive.runtime.poll_events", side_effect=[[key_down], [], [key_up], [quit_event]]), \
             patch("ferrial_drive.diagnostics.frame_benchmark.bind_gl", return_value=lambda: None), \
             patch("ferrial_drive.diagnostics.frame_benchmark.GpuFrameTimer", FakeTimer), \
             patch("ferrial_drive.diagnostics.frame_benchmark.process_memory", return_value={}), \
             patch("ferrial_drive.diagnostics.frame_benchmark.perf_counter", side_effect=lambda: next(ticks)):
            result = benchmark_program(app, canvas, interactive=interactive, frames=None if interactive else 10,
                                       warmup=0, paced=False, sample_capacity=2)
        return result, events, deltas

    def test_manual_forwards_key_events_and_uses_real_delta_with_bounded_samples(self):
        result, events, deltas = self.run_frames(True)
        self.assertEqual([event.type for event in events], [10, 11])
        self.assertEqual(len(deltas), 3)
        self.assertTrue(all(delta != 1/165 for delta in deltas))
        self.assertEqual(result["total_measured_frames"], 3)
        self.assertEqual(len(result["frames"]), 2)
        self.assertIsNone(result["fixed_update_seconds"])
        self.assertTrue(result["completed"])

    def test_auto_ignores_player_events_and_uses_fixed_delta(self):
        result, events, deltas = self.run_frames(False)
        self.assertFalse(events)
        self.assertTrue(all(delta == 1/165 for delta in deltas))
        self.assertFalse(result["completed"])


class ProbeRestorationTests(unittest.TestCase):
    def test_ground_particle_clock_tracks_adjacent_stages_without_double_counting(self):
        probe = RenderBreakdown(None, ground_effects_detail=True)
        probe.step(True)
        with patch("ferrial_drive.diagnostics.render_breakdown.perf_counter_ns",
                   side_effect=[0, 10, 20, 50, 60, 70, 80, 90, 100, 120, 130]):
            with probe.scope("ground.particle_processing"):
                clock = probe._ground_particle_clock()
                clock.start()
                clock.mark("motion")
                clock.mark("project_geometry")
        self.assertEqual(probe.self_ns, {"ground.particle_processing": 50, "ground.particle.motion": 30,
                                        "ground.particle.project_geometry": 10})
        self.assertEqual(probe.instrumentation_ns, 40)

    def test_ground_detail_leaves_clock_overhead_outside_particle_time(self):
        probe = RenderBreakdown(None, ground_effects_detail=True)
        probe.step(True)
        with patch("ferrial_drive.diagnostics.render_breakdown.perf_counter_ns",
                   side_effect=[0, 10, 20, 30, 60, 70, 100, 110]):
            with probe.scope("world.ground_effects"):
                self.assertEqual(probe._ground_sample("ground.particle.motion", lambda: 7, (), {}), 7)
        report = probe.report()
        paths = {tuple(row["stack"]): row["self_wall_ns"] for row in report["flamegraph_stacks"]}
        self.assertEqual(paths, {("world.ground_effects",): 40,
                                 ("world.ground_effects", "ground.particle.motion"): 30})
        self.assertEqual(probe.instrumentation_ns, 40)
        self.assertEqual(report["ground_effects_detail_calls"], {"ground.particle.motion": 1})

    def test_flamegraph_keeps_same_scope_separate_under_each_caller(self):
        probe = RenderBreakdown(None)
        ticks = [0, 10, 20, 30, 60, 70, 100, 110,
                 200, 210, 220, 230, 280, 290, 300, 310]
        with patch("ferrial_drive.diagnostics.render_breakdown.perf_counter_ns", side_effect=ticks):
            with probe.scope("warmup"):
                pass
            probe.step(True)
            for caller in ("update", "draw"):
                with probe.scope(caller), probe.scope("shared"):
                    pass

        report = probe.report()
        self.assertEqual(report["flamegraph_order"], "first_call")
        paths = {tuple(row["stack"]): row["self_wall_ns"] for row in report["flamegraph_stacks"]}
        self.assertEqual(paths, {("update",): 40, ("update", "shared"): 30,
                                 ("draw",): 20, ("draw", "shared"): 50})
        self.assertEqual(probe.instrumentation_ns, 80)
        self.assertEqual(list(paths), [("update", "shared"), ("update",), ("draw", "shared"), ("draw",)])

    def test_inherited_method_restored_without_instance_override(self):
        class Target:
            def draw(self):
                return 42

        target = Target()
        probe = RenderBreakdown(None, detailed=True)
        probe.method(target, "draw", "world.total")
        probe.method(target, "draw", "world.total")
        probe.step(True)
        self.assertEqual(target.draw(), 42)
        self.assertEqual(probe.report()["timings"]["measurements"][0]["calls"], 1)
        probe.close()
        self.assertNotIn("draw", target.__dict__)
        self.assertEqual(target.draw(), 42)

    def test_scanline_flush_is_counted_by_texture_not_trigger(self):
        scanline, another_texture = object(), object()
        pico = SimpleNamespace(SDL_RenderGeometry=lambda: 0)
        queue = SimpleNamespace(kind="geometry", texture=another_texture, contains_text=False,
                                flush=lambda: pico.SDL_RenderGeometry())
        renderer = SimpleNamespace(batch_queue=queue, scanline_textures={"pattern": scanline})
        probe = RenderBreakdown(None, detailed=True)
        self.addCleanup(probe.close)
        probe._install_sdl_counts(pico)
        probe._install_hud_submissions(renderer)
        probe.step(True)
        with probe.scope("hud.total"):
            with probe.scope("renderer.scanline_layer"):
                queue.flush()
            queue.texture = scanline
            with probe.scope("renderer.text"):
                queue.flush()
        report = probe.report()
        calls = report["sdl_calls_per_frame"]
        self.assertEqual(calls["hud.total"]["SDL_RenderGeometry"], 2)
        self.assertEqual(calls["hud.submit.scanlines"]["SDL_RenderGeometry"], 1)
        self.assertEqual(calls["hud.submit.other_textured"]["SDL_RenderGeometry"], 1)
        self.assertEqual(report["hud_submit_triggers_per_frame"]["scanlines"], {"renderer.text": 1})
        self.assertNotIn("renderer.scanline_layer", calls)

    def test_blur_exception_preserves_context_cleanup(self):
        cleanup = []

        @contextmanager
        def blur(*a):
            try:
                yield
            finally:
                cleanup.append(True)

        renderer = SimpleNamespace(directional_blur=blur)
        probe = RenderBreakdown(None, detailed=True)
        probe._install_blur(renderer)
        probe.step(True)
        with self.assertRaisesRegex(ValueError, "inner"):
            with renderer.directional_blur():
                raise ValueError("inner")
        self.assertEqual(cleanup, [True])
        probe.close()
        self.assertIs(renderer.directional_blur, blur)


if __name__ == "__main__":
    unittest.main()
