"""직접 조작의 느린 프레임과 보고서 탐색 목록을 창 없이 검증한다."""

from collections import deque
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.diagnostics.benchmark_archive import default_benchmark_output, write_interactive_index
from ferrial_drive.diagnostics.benchmark_report import render_report, slow_frame_details
from ferrial_drive.diagnostics.frame_benchmark import benchmark_program
from ferrial_drive.diagnostics.interactive_frame_trace import InteractiveFrameTrace
from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown


class Gun:
    shots_fired = 0

    def update(self, fired=0):
        self.shots_fired += fired

    def fire_followup(self):
        self.shots_fired += 1


class InteractiveCaptureTests(unittest.TestCase):
    def test_phase_memory_covers_periodic_sample_and_evicted_frames(self):
        usage = {"available": True, "working_set_bytes": 100, "private_bytes": 200}

        def allocate(amount):
            usage["working_set_bytes"] += amount
            usage["private_bytes"] += 2 * amount

        app = SimpleNamespace(running=True, update=lambda dt: allocate(1), draw=lambda: allocate(2),
                              after_present=lambda: allocate(4))
        pico = SimpleNamespace(renderer=None, SDL_RenderFlush=lambda renderer: allocate(8))
        canvas = SimpleNamespace(pico=pico, present=lambda: allocate(16))
        with patch("ferrial_drive.runtime.poll_events", return_value=[]), \
             patch("ferrial_drive.diagnostics.frame_benchmark.bind_gl", return_value=lambda: None), \
             patch("ferrial_drive.diagnostics.frame_benchmark.process_memory", side_effect=usage.copy):
            result = benchmark_program(app, canvas, interactive=True, frames=30, warmup=1, paced=False,
                                       measure_gpu_draw=False, measure_phase_memory=True, sample_capacity=1,
                                       on_sample=lambda index, phase: allocate(32))
        row, = result["frames"]
        self.assertEqual(row["frame"], 30)
        summary = result["phase_memory"]
        self.assertEqual(summary["valid_frames"], 30)
        for phase, delta in (("update", 1), ("draw_submit", 10), ("present", 20), ("report_sample", 32)):
            self.assertEqual(row["phase_memory"][phase]["working_set_bytes"], delta)
            self.assertEqual(row["phase_memory"][phase]["private_bytes"], 2 * delta)
            frames = 1 if phase == "report_sample" else 30
            self.assertEqual(summary["paths"][phase]["private_bytes"], 2 * delta * frames)
        self.assertEqual(summary["paths"]["report_sample"]["working_set_bytes_max_frame"], 30)
        self.assertIn("| report_sample |", render_report({"benchmark": result}))

    def test_draw_stage_parts_sum_and_counters_split_by_phase(self):
        usage = {"available": True, "working_set_bytes": 0, "private_bytes": 0}
        cost = {"record": 0, "memory": 0}

        def spend(record, memory):
            cost["record"] += record * 1_000_000
            cost["memory"] += memory * 1_000_000

        app = SimpleNamespace(running=True, update=lambda dt: spend(2, 3), draw=lambda: spend(5, 7))
        pico = SimpleNamespace(renderer=None, SDL_RenderFlush=lambda renderer: spend(11, 0))
        canvas = SimpleNamespace(pico=pico, present=lambda: spend(100, 100))
        with patch("ferrial_drive.runtime.poll_events", return_value=[]), \
             patch("ferrial_drive.diagnostics.frame_benchmark.bind_gl", return_value=lambda: None), \
             patch("ferrial_drive.diagnostics.frame_benchmark.process_memory", side_effect=usage.copy):
            options = dict(interactive=True, frames=3, warmup=1, paced=False, measure_gpu_draw=False)
            result = benchmark_program(app, canvas, record_cost_ns=lambda: cost["record"],
                                       memory_read_ns=lambda: cost["memory"], **options)
            plain = benchmark_program(app, canvas, **options)
        for row in result["frames"]:
            parts = row["draw_call_ms"] + row["draw_flush_ms"] + row["draw_measure_ms"]
            self.assertAlmostEqual(parts, row["draw_submit_ms"], places=6)
            self.assertEqual((row["update_record_ms"], row["draw_record_ms"],
                              row["update_memory_read_ms"], row["draw_memory_read_ms"]), (2, 16, 3, 7))
        report = render_report({"benchmark": result})
        self.assertIn("## 그리기 단계 분해", report)
        self.assertIn("| 그리기 단계 · 함수 구간 기록 | 16.00 | 16.00 | 16.00 | 16.00 |", report)
        self.assertNotIn("record_ms", "".join(plain["frames"][0]))
        self.assertIn("| 그리기 단계 · 함수 구간 기록 | 미측정 |", render_report({"benchmark": plain}))
        for row in plain["frames"]:
            del row["draw_call_ms"]
        self.assertNotIn("## 그리기 단계 분해", render_report({"benchmark": plain}))

    def test_combat_events_follow_actual_calls_and_match_retained_frame(self):
        hud = SimpleNamespace(state=SimpleNamespace(hud=SimpleNamespace(active_loadout_index=0,
                                                                        active_weapon_kind="ranged")),
                              view=SimpleNamespace(), renderer=SimpleNamespace())
        gun = Gun()
        app = SimpleNamespace(running=True, hud=hud, guns=[gun], loadout_fade_seconds=0,
                              swap_actions=SimpleNamespace(launch=lambda launches: (object(),) * launches),
                              draw=lambda: None)

        def perform(action):
            if action == "loadout":
                hud.state.hud.active_loadout_index = 1

        def action(name):
            if name == "loadout":
                app.loadout_fade_seconds = .28

        def update(seconds):
            if app.loadout_fade_seconds:
                gun.update(2)
                gun.fire_followup()
                app.swap_actions.launch(3)
                hud.perform("loadout")
                app.loadout_fade_seconds = 0
            else:
                gun.update(0)
                app.swap_actions.launch(0)

        hud.perform, app.perform_hud_action, app.update = perform, action, update
        app.handle_event = lambda event: app.perform_hud_action(event.action)
        pico = SimpleNamespace(SDL_QUIT=256, SDL_RenderFlush=lambda renderer: None, renderer=None)
        canvas = SimpleNamespace(pico=pico, present=lambda: None)
        probe = RenderBreakdown(app)
        self.addCleanup(probe.close)
        trace = InteractiveFrameTrace(probe, canvas).install()
        ticks = iter(index * .01 for index in range(200))
        events = deque([[], [], [SimpleNamespace(type=10, action="loadout")], []])
        with patch("ferrial_drive.runtime.poll_events", side_effect=lambda *a, **kw: events.popleft()), \
             patch("ferrial_drive.diagnostics.frame_benchmark.bind_gl", return_value=lambda: None), \
             patch("ferrial_drive.diagnostics.frame_benchmark.GpuFrameTimer",
                   return_value=Mock(samples_ms=[], available=False)), \
             patch("ferrial_drive.diagnostics.frame_benchmark.process_memory", return_value={}), \
             patch("ferrial_drive.diagnostics.frame_benchmark.perf_counter", side_effect=lambda: next(ticks)):
            result = benchmark_program(app, canvas, interactive=True, frames=3, warmup=1, paced=False,
                                       target_fps=60, sample_capacity=2, frame_trace=trace)

        action_frame, idle_frame = result["frames"]
        self.assertEqual((action_frame["frame"], idle_frame["frame"]), (2, 3))
        self.assertEqual(action_frame["combat_events"], [
            {"type": "loadout_transition_start"},
            {"type": "gun_fire", "gun_slot": 1, "count": 2, "followup": False},
            {"type": "gun_fire", "gun_slot": 1, "count": 1, "followup": True},
            {"type": "back_weapon_fire", "count": 3},
            {"type": "loadout_changed", "from": 1, "to": 2},
        ])
        self.assertEqual(idle_frame["combat_events"], [])
        self.assertEqual(action_frame["function_timings_ns"]["RangedCombat.update"][0], 1)
        self.assertIn("SwapActions.launch", action_frame["function_timings_ns"])
        markdown = "\n".join(slow_frame_details(result))
        for label in ("총격 2회", "백웨폰 미사일 3발", "로드아웃 1 → 2", "RangedCombat.update"):
            self.assertIn(label, markdown)
        self.assertFalse(trace.recording)
        self.assertFalse(probe.active)

    def test_frame_within_budget_has_no_detail(self):
        probe = RenderBreakdown(None)
        trace = InteractiveFrameTrace(probe, None)
        trace.begin()
        trace.timing(("draw",), 2_000_000, 2_000_000)
        row = {"work_ms": 4}
        trace.finish(row, budget_ms=16.67)
        self.assertEqual(row, {"work_ms": 4})

    def test_dialogue_keeps_nested_text_and_scanline_cost_in_their_parent_phase(self):
        renderer = SimpleNamespace(text=lambda: None, filtered_polygons=lambda: None)
        renderer.rich_text = lambda: renderer.text()
        view = SimpleNamespace(_panel_probe=None, panel_scanlines=lambda: renderer.filtered_polygons())

        def draw_dialogue():
            renderer.text()
            renderer.rich_text()
            renderer.filtered_polygons()
            view.panel_scanlines()

        view.dialogue = draw_dialogue
        hud = SimpleNamespace(state=SimpleNamespace(hud=SimpleNamespace(active_loadout_index=0,
                                                                        active_weapon_kind="ranged")),
                              view=view, renderer=renderer)
        probe = RenderBreakdown(SimpleNamespace(hud=hud, guns=[]))
        self.addCleanup(probe.close)
        trace = InteractiveFrameTrace(probe, SimpleNamespace(pico=None)).install()
        with patch("ferrial_drive.diagnostics.render_breakdown.perf_counter_ns",
                   side_effect=range(0, 100_000_000, 1_000_000)):
            trace.begin()
            view.dialogue()
            fast = {"work_ms": 12}
            trace.finish(fast, 16.67)
            trace.begin()
            renderer.text()
            view._panel_probe = object()
            view.dialogue()
            view._panel_probe = None
            view.dialogue()
            slow = {"work_ms": 25}
            trace.finish(slow, 16.67)

        self.assertNotIn("dialogue_timings_ns", fast)
        timings = slow["dialogue_timings_ns"]
        self.assertEqual(timings, {"text": 4_000_000, "filtered_polygons": 1_000_000,
                                   "scanlines": 3_000_000, "other": 5_000_000})
        self.assertEqual(sum(timings.values()), slow["function_timings_ns"]["hud.draw.dialogue"][1])

    def test_live_combat_phases_only_save_slow_frames_and_keep_nested_paths(self):
        from ferrial_drive.rendering.part_shadow_map import PartShadowMap
        from ferrial_drive.rendering.pico_part_motion import PicoPartMotion

        body = PicoPartMotion.__new__(PicoPartMotion)
        shadow = PartShadowMap.__new__(PartShadowMap)

        def draw(sprite):
            sprite.prepare_draw()
            sprite.prepare_shadow()

        hud = SimpleNamespace(state=SimpleNamespace(hud=SimpleNamespace(active_loadout_index=1,
                                                                        active_weapon_kind="ranged")),
                              view=SimpleNamespace(), renderer=SimpleNamespace())
        app = SimpleNamespace(hud=hud, guns=[], draw_live_combat_motion=lambda: body.draw())
        probe = RenderBreakdown(app)
        with patch.object(PicoPartMotion, "draw", draw), \
             patch.object(PicoPartMotion, "prepare_draw", lambda sprite: None, create=True), \
             patch.object(PicoPartMotion, "prepare_shadow", lambda sprite: shadow.render_depth(), create=True), \
             patch.object(PartShadowMap, "render_depth", lambda shadow: None, create=True), \
             patch("ferrial_drive.diagnostics.render_breakdown.perf_counter_ns",
                   side_effect=range(0, 100_000_000, 1_000_000)):
            trace = InteractiveFrameTrace(probe, SimpleNamespace(pico=None)).install()
            try:
                app.draw_live_combat_motion()
                trace.begin()
                app.draw_live_combat_motion()
                fast = {"work_ms": 10}
                trace.finish(fast, 16.67)
                trace.begin()
                body.draw()
                app.draw_live_combat_motion()
                slow = {"work_ms": 30}
                trace.finish(slow, 16.67)
            finally:
                probe.close()

        self.assertNotIn("live_combat_stacks", fast)
        self.assertEqual(slow["flamegraph_order"], "first_call")
        stacks = slow["live_combat_stacks"]
        self.assertEqual(sum(row["self_wall_ns"] for row in stacks),
                         slow["function_timings_ns"][trace.live_combat_root][1])
        phases = {tuple(scope.split(".")[1] for scope in row["stack"] if scope.startswith("live_combat."))
                  for row in stacks}
        self.assertTrue({("parts_compose", "pose_prepare"),
                         ("parts_compose", "shadow_prepare", "shadow_submit")} <= phases)
        root = trace.live_combat_root
        measurement = next(row for row in probe.report()["timings"]["measurements"] if row["name"] == root)
        self.assertEqual(measurement["calls"], 2)
        self.assertTrue(all(row["stack"][0] == root for row in stacks))


class InteractiveIndexTests(unittest.TestCase):
    def test_index_includes_legacy_and_new_manual_reports(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            sources = {
                root / "report" / "legacy-direct": "interactive",
                default_benchmark_output(root, "new-direct", interactive=True): "interactive",
                root / "report" / "legacy-auto": "auto",
                default_benchmark_output(root, "new-auto", interactive=False): "auto",
                root / "report" / "broken": None,
            }
            for directory, mode in sources.items():
                directory.mkdir(parents=True)
                (directory / "report.json").write_text(json.dumps({"input_mode": mode, "status": "completed"}),
                                                        encoding="utf-8")
            notice = write_interactive_index(root).read_text(encoding="utf-8")
            self.assertIn("legacy-direct/report.json", notice)
            self.assertIn("interactive/new-direct/report.json", notice)
            for unrelated in ("legacy-auto", "new-auto", "broken"):
                self.assertNotIn(unrelated, notice)
            self.assertTrue(all(directory.is_dir() for directory in sources))
