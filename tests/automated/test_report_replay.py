"""직접 조작 보고서의 시전·발사 단서와 고정 입력 파일 왕복을 검사한다."""

import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace as State
import unittest
from unittest.mock import Mock

from ferrial_drive.diagnostics.report_replay import ReportReplay


def make_app():
    hud = State(state=State(hud=State(active_loadout_index=0, active_weapon_kind="ranged"), overdrive=False),
                enemies={}, energy_amount=1, damage_numbers=State(random=Random()), absorption=State(random=Random()))
    return State(hud=hud, encounter=State(result="running"), mouse=None, window_size=(640, 480),
                 keys=set(), attack_held=False, loadout_fade_seconds=0, second_loadout=False, tonfa=None,
                 overdrive_settings=State(duration_seconds=10), hit_shockwaves=State(particle_random=Random()),
                 ultimate=State(can_cast=lambda *_: True), start_ultimate=Mock(return_value=True),
                 combat=State(request_boost=Mock()), movement=Mock(), aim=Mock(), release_attack=Mock(),
                 set_energy_level=Mock(), request_primary_attack=Mock(), perform_hud_action=Mock())


class ReportReplayTests(unittest.TestCase):
    def test_rejects_out_of_order_source_frames_before_playback(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            path.write_text(json.dumps(dict(input_mode="interactive", scenario="combat",
                benchmark={"frames": [{"session_ms": 10}, {"session_ms": 9}]})), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "시간순"):
                ReportReplay(path)

    def test_missing_fast_frame_does_not_restart_cast_and_inputs_round_trip(self):
        frames = [
            {"session_ms": 0, "combat_state": {"weapon_kind": "ranged"},
             "combat_events": [{"type": "gun_fire"}], "function_timings_ns": {}},
            {"session_ms": 19, "function_timings_ns": {"update.ultimate_move": [1, 20, 5]}},
            {"session_ms": 41},
            {"session_ms": 68, "function_timings_ns": {"update.ultimate_move": [1, 20, 5]}}]
        with TemporaryDirectory() as folder:
            source = Path(folder) / "report.json"
            source.write_text(json.dumps(dict(input_mode="interactive", scenario="combat",
                                              benchmark={"frames": frames})), encoding="utf8")
            capture, first = ReportReplay(source), make_app()
            for i in range(len(frames)):
                capture.step(first, i)
            first.request_primary_attack.assert_called()
            first.start_ultimate.assert_called_once()
            self.assertEqual(capture.actions, [[2, "ultimate", True]])
            self.assertAlmostEqual(capture.deltas[2], .022)
            tape = Path(folder) / "combat-input.json"
            expected = capture.save(tape)
            playback, second = ReportReplay(tape), make_app()
            for i in range(len(frames)):
                playback.step(second, i)
            self.assertEqual(playback.save(Path(folder) / "copy.json"), expected)
            self.assertEqual(first.request_primary_attack.call_count, second.request_primary_attack.call_count)
            self.assertEqual(first.perform_hud_action.call_args_list, second.perform_hud_action.call_args_list)
            self.assertEqual(playback.actions, capture.actions)
