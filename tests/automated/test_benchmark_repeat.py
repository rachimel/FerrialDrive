"""캡처 시간 제외·두 FPS 예산·반복 편차 판정과 paint 분해 계측의 복원을 창 없이 검사한다."""

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics.benchmark_repeat import compare_runs
from ferrial_drive.diagnostics.benchmark_report import render_report
from ferrial_drive.diagnostics.frame_benchmark import benchmark_program, summarize_frames


class Clock:
    now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def run(mean, **changes):
    result = {"status": "completed", "instrumentation": {"detailed": False, "full_call_frames": []},
              "report_replay": {"input_sha256": "a", "finished_frame": None, "checkpoint_states": {}},
              "benchmark": {"completed": True, "work_ms": dict.fromkeys(("mean", "p50", "p95", "p99", "max"), mean)}}
    result.update(changes)
    return result


class CaptureExclusionTests(unittest.TestCase):
    def test_capture_time_is_excluded_from_phases_and_fps(self):
        clock = Clock()
        app = SimpleNamespace(running=True, update=lambda dt: clock.advance(.001),
                              draw=lambda: clock.advance(.002))
        canvas = SimpleNamespace(pico=SimpleNamespace(), present=lambda: clock.advance(.003))
        module = "ferrial_drive.diagnostics.frame_benchmark."
        with patch("ferrial_drive.runtime.poll_events", return_value=[]), \
             patch(module + "bind_gl", return_value=lambda: None), \
             patch(module + "flush_sdl_renderer"), patch(module + "perf_counter", clock), \
             patch(module + "process_memory", return_value={}):
            result = benchmark_program(app, canvas, frames=3, warmup=0, paced=False, measure_gpu_draw=False,
                                       capture_frame=lambda number: clock.advance(1))
        row = result["frames"][0]
        self.assertAlmostEqual(row["capture_ms"], 1000)
        self.assertAlmostEqual(row["draw_submit_ms"], 2)
        self.assertAlmostEqual(row["present_ms"], 3)
        self.assertAlmostEqual(row["work_ms"], 6)
        self.assertAlmostEqual(row["interval_ms"], 6)
        self.assertAlmostEqual(result["observed_fps"], 1000 / 6)
        self.assertAlmostEqual(result["excluded_capture_seconds"], 3)
        self.assertIn("화면 캡처 3.00초", render_report({"benchmark": result}))


class AliveBucketTests(unittest.TestCase):
    def test_frames_record_combat_state_and_report_buckets(self):
        clock = Clock()
        enemy = SimpleNamespace(alive=True)
        enemies = type("Enemies", (dict,), {"storage": None})(a=enemy, b=SimpleNamespace(alive=True))
        batch = SimpleNamespace(living_count=lambda storage: sum(row.alive for row in enemies.values()))
        encounter = SimpleNamespace(result="running", enemies=enemies, projectiles=[1, 2], movement_batch=batch)
        steps = []

        def update(dt):
            steps.append(dt)
            if len(steps) == 2:
                enemy.alive = False
            if len(steps) == 3:
                encounter.result = "victory"
                enemies["b"].alive = False
            clock.advance(.02 if len(steps) == 2 else .001)

        app = SimpleNamespace(running=True, update=update, draw=lambda: None, encounter=encounter)
        canvas = SimpleNamespace(pico=SimpleNamespace(), present=lambda: None)
        module = "ferrial_drive.diagnostics.frame_benchmark."
        with patch("ferrial_drive.runtime.poll_events", return_value=[]), \
             patch(module + "bind_gl", return_value=lambda: None), \
             patch(module + "flush_sdl_renderer"), patch(module + "perf_counter", clock), \
             patch(module + "process_memory", return_value={}):
            result = benchmark_program(app, canvas, frames=3, warmup=0, paced=False, measure_gpu_draw=False,
                                       target_fps=60)
        self.assertEqual([(row["alive_enemies"], row["combat_result"], row["enemy_projectiles"])
                          for row in result["frames"]],
                         [(2, "running", 2), (1, "running", 2), (0, "victory", 2)])
        self.assertAlmostEqual(result["frames"][1]["work_ms"], 20)
        text = render_report({"benchmark": result})
        self.assertIn("| 교전 중 · 1기 | 1 | 20.00 | 20.00 | 20.00 |", text)
        self.assertIn("| 교전 중 · 2~10기 | 1 | 1.00 |", text)
        self.assertIn("| 교전 종료 뒤 · 승리 | 1 |", text)
        self.assertNotIn("교전 중 · 0기", text)
        self.assertIn("| 2 | 20.00 | 0.00 | 20.00 | 0.00 | 0.00 | 1 | running |", text)

    def test_gpu_results_follow_their_frame_and_drawn_buckets(self):
        from ferrial_drive.diagnostics.texture_metrics import GpuFrameTimer
        timer = GpuFrameTimer.__new__(GpuFrameTimer)
        timer.available, timer.pending, timer.samples_ms, timer.active, timer.sinks = True, [], [], None, {}
        issued, ready = [], set()

        def generate(count, pointer):
            issued.append(len(issued) + 1)
            pointer._obj.value = issued[-1]

        def availability(query, name, pointer):
            pointer._obj.value = query in ready

        def result(query, name, pointer):
            pointer._obj.value = query * 1_000_000

        timer.glGenQueries, timer.glGetQueryObjectiv, timer.glGetQueryObjectui64v = generate, availability, result
        timer.glBeginQuery = timer.glEndQuery = timer.glDeleteQueries = lambda *args: None
        sinks = [{}, {}, {}]
        for sink in sinks:
            timer.begin(sink)
            timer.end()
        ready.update((2, 3))  # 첫 결과가 늦어도 다른 프레임에 섞이지 않는다.
        timer.collect()
        self.assertEqual(sinks, [{}, {"gpu_draw_ms": 2.0}, {"gpu_draw_ms": 3.0}])
        rows = [dict(work_ms=w, update_ms=1, draw_submit_ms=2, events_ms=0, present_ms=0, interval_ms=w,
                     alive_enemies=900, enemy_projectiles=0, combat_result="running", drawn_enemies=n, **gpu)
                for w, n, gpu in ((10, 40, {"gpu_draw_ms": 4}), (22, 600, {"gpu_draw_ms": 18}), (24, 650, {}))]
        summary = summarize_frames(rows, target_fps=60, expected_frames=3, elapsed_seconds=1)
        text = render_report({"benchmark": {**summary, "frames": rows}})
        self.assertIn("| 1~50기 | 1 | 10.00 | 10.00 | 1.00 | 2.00 | 4.00 | 4.00 | 1 |", text)
        self.assertIn("| 501~700기 | 2 | 23.00 | 24.00 | 1.00 | 2.00 | 18.00 | 18.00 | 1 |", text)

    def test_reports_without_combat_state_omit_section(self):
        rows = [dict.fromkeys(("work_ms", "events_ms", "update_ms", "draw_submit_ms", "present_ms",
                               "interval_ms"), 5)]
        result = summarize_frames(rows, target_fps=60, expected_frames=1, elapsed_seconds=1)
        self.assertNotIn("생존 적 수별 구간", render_report({"benchmark": {**result, "frames": rows}}))


class BudgetTierTests(unittest.TestCase):
    def test_both_budgets_are_reported_regardless_of_selected_target(self):
        rows = [dict.fromkeys(("work_ms", "events_ms", "update_ms", "draw_submit_ms", "present_ms",
                               "interval_ms"), value) for value in (5, 10, 20, 500)]
        result = summarize_frames(rows, target_fps=60, expected_frames=4, elapsed_seconds=1)
        self.assertEqual(result["budget_tiers"]["minimum"]["deadline_miss_count"], 2)
        self.assertEqual(result["budget_tiers"]["recommended"]["deadline_miss_count"], 3)
        report = render_report({"benchmark": {**result, "frames": rows}})
        self.assertIn("| 권장 | 165 | 6.06 | 3 | 75.00 | False |", report)
        self.assertIn("| 4 | 500.00 |", report)


class RepeatTests(unittest.TestCase):
    def test_stable_and_unstable_runs(self):
        self.assertTrue(compare_runs([run(value) for value in (20, 20.2, 19.8, 20.4)])["stable"])
        report = compare_runs([run(value) for value in (25.65, 33.4, 34.8, 35.4)])
        self.assertTrue(report["valid"])
        self.assertFalse(report["stable"])

    def test_unusable_runs_are_rejected(self):
        base = run(20)
        ended, traced, captured, other = (deepcopy(base) for _ in range(4))
        ended["report_replay"]["finished_frame"] = 277
        traced["instrumentation"]["detailed"] = True
        captured["report_replay"]["checkpoint_states"] = {"95": {}}
        other["report_replay"]["input_sha256"] = "b"
        for bad in (ended, traced, captured, other):
            report = compare_runs([base, base, base, bad])
            self.assertFalse(report["valid"])
            self.assertFalse(report["stable"])
        self.assertFalse(compare_runs([base] * 3)["valid"])


class PaintBreakdownTests(unittest.TestCase):
    def test_wrappers_are_installed_only_when_detailed_and_restored(self):
        from ferrial_drive.diagnostics.interactive_frame_trace import InteractiveFrameTrace
        from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown
        from ferrial_drive.rendering import part_painter
        from ferrial_drive.rendering.instanced_quads import InstancedQuads

        originals = (part_painter.bind_atlas_textures, part_painter.PartPainter.upload,
                     InstancedQuads.draw_instances)
        for detailed in (False, True):
            probe = RenderBreakdown(SimpleNamespace(), detailed=detailed)
            InteractiveFrameTrace(probe, SimpleNamespace())._install_paint_breakdown()
            self.assertEqual(part_painter.PartPainter.upload is not originals[1], detailed)
            probe.close()
            self.assertEqual((part_painter.bind_atlas_textures, part_painter.PartPainter.upload,
                              InstancedQuads.draw_instances), originals)


if __name__ == "__main__":
    unittest.main()
