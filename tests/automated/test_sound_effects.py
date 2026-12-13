"""효과음 사건 중복·타이밍·채널 상한·장치 실패와 WAV 형식을 검사한다."""

from pathlib import Path
from array import array
from copy import deepcopy
from dataclasses import replace
import json
from math import cos, log10, pi, sin, sqrt
from random import Random
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import warnings
import wave

from automate.sound_effects import SAMPLE_RATE, process_samples, write_wav
from ferrial_drive.audio.effects import SoundEffects
from ferrial_drive.audio.processing import (continuous_friction, diffuse_tail, focused_whoosh, layered_burst,
                                            limit, peaking_eq, post_process)
from ferrial_drive.combat.movement_audio import MovementSoundCues
from ferrial_drive.combat.movement_combat import AttackStep


ROOT = Path(__file__).resolve().parents[2]
BANK = ROOT / "samples/sound_effects/sound_bank.json"


class SoundCueTests(unittest.TestCase):
    def setUp(self):
        self.player = Mock()
        self.cues = MovementSoundCues(self.player, [[0.3, 0.8]] * 4, easing="linear")
        self.controller = SimpleNamespace(boost_remaining_seconds=0)

    def step(self, start, end, strike_id=1, clip="combo_01/e"):
        return AttackStep(strike_id, clip, start, end, 1, end-start, (0, 0), (0, 0))

    def test_swing_waits_for_active_window_and_plays_once_per_strike(self):
        self.cues.update(0.2, self.controller, [self.step(0, 0.2)], [])
        self.player.play.assert_not_called()
        self.cues.update(0.2, self.controller, [self.step(0.2, 0.4)], [])
        self.cues.update(0.2, self.controller, [self.step(0.4, 0.6)], [])
        self.player.play.assert_called_once_with("swing_1", energy_level=1)
        self.cues.update(0.5, self.controller, [self.step(0, 0.5, 2, "combo_02/e")], [])
        self.assertEqual(self.player.play.call_count, 2)

    def test_skipped_windows_and_multiple_attacks_in_one_frame_are_preserved(self):
        self.cues.update(1, self.controller,
            [self.step(0, 1), self.step(0, 0.7, 2, "combo_04/e")], [(1, "A"), (1, "B")])
        self.assertEqual([call.args[0] for call in self.player.play.call_args_list],
                         ["swing_1", "swing_4", "hit"])

    def test_boost_preparation_is_silent_and_finished_boost_still_plays(self):
        self.cues.update(0.01, self.controller, [], [], prepare_before_seconds=0.08)
        self.player.play.assert_not_called()
        self.cues.update(0.4, self.controller, [], [], prepare_before_seconds=0.07)
        self.player.play.assert_called_once_with("boost")

    def test_zero_preparation_boost_and_reset(self):
        self.controller.boost_remaining_seconds = 0.2
        self.cues.update(0.01, self.controller, [], [])
        self.cues.update(0.01, self.controller, [], [])
        self.player.play.assert_called_once_with("boost")
        self.cues.reset()
        self.cues.update(0.01, self.controller, [self.step(0, 0.5)], [])
        self.assertEqual(self.player.play.call_count, 3)

    def test_normal_attack_footstep_plays_once_before_swing_and_resets(self):
        motion = json.loads(BANK.read_text(encoding="utf-8"))["motion"]
        cues = MovementSoundCues(self.player, [[.3, .8]] * 4, easing="linear", motion=motion)
        cues.update(.1, self.controller, [self.step(0, .1)], [])
        self.player.play.assert_not_called()
        cues.update(.1, self.controller, [self.step(.1, .2)], [])
        self.player.play.assert_called_once_with("step", gain=.3)
        cues.update(.2, self.controller, [self.step(.2, .4)], [])
        cues.update(.1, self.controller, [self.step(.4, .5)], [])
        self.assertEqual([call.args[0] for call in self.player.play.call_args_list], ["step", "swing_1"])
        cues.reset()
        self.player.reset_mock()
        cues.update(.4, self.controller, [self.step(0, .4)], [])
        self.assertEqual([call.args[0] for call in self.player.play.call_args_list], ["step", "swing_1"])

    def test_attack_steps_crossed_in_one_frame_play_for_each_grounded_strike(self):
        motion = json.loads(BANK.read_text(encoding="utf-8"))["motion"]
        cues = MovementSoundCues(self.player, [[.3, .8]] * 4, easing="linear", motion=motion)
        cues.update(.8, self.controller, [self.step(0, .5, 1), self.step(0, .5, 2, "combo_02/e")], [])
        self.assertEqual([call.args[0] for call in self.player.play.call_args_list],
                         ["step", "swing_1", "step", "swing_2"])

    def test_sliding_and_boosted_strikes_do_not_emit_delayed_footsteps(self):
        motion = json.loads(BANK.read_text(encoding="utf-8"))["motion"]
        cues = MovementSoundCues(self.player, [[.3, .8]] * 4, easing="linear", motion=motion)
        for name in ("dash", "boosting"):
            cues.reset()
            self.player.reset_mock()
            cues.update(.25, self.controller, [replace(self.step(0, .25), **{name: True})], [])
            cues.update(.25, self.controller, [self.step(.25, .5)], [])
            self.assertEqual([call.args[0] for call in self.player.play.call_args_list], ["swing_1"])

    def test_run_contacts_follow_animation_phase_and_scrape_has_sparse_debris(self):
        for phase in (0.1, 0.2, 0.6, 0.7):
            self.cues.update(0.016, self.controller, [], [], run_phase=phase)
        self.assertEqual([call.args[0] for call in self.player.play.call_args_list], ["step", "step"])
        self.player.reset_mock()
        self.cues.update(0.016, self.controller, [], [], scraping=True)
        self.cues.update(0.016, self.controller, [], [], scraping=True)
        self.player.play.assert_called_once_with("pebble")
        self.player.set_loop.assert_called_with("scrape", True, gain=1)
        self.cues.update(0.01, self.controller, [], [])
        self.player.set_loop.assert_called_with("scrape", False, gain=1)

    def test_swing_and_hit_receive_current_energy_level(self):
        self.cues.update(0.5, self.controller, [self.step(0, 0.5)], [(1, "A")], energy_level=3)
        self.assertEqual([call.kwargs for call in self.player.play.call_args_list],
                         [{"energy_level": 3}, {"energy_level": 3}])

    def test_dash_scrape_gain_restores_without_affecting_other_scraping(self):
        motion = json.loads(BANK.read_text(encoding="utf-8"))["motion"]
        cues = MovementSoundCues(self.player, [[.3, .8]] * 4, motion=motion)
        cues.update(.01, self.controller, [], [], scraping=True, dashing=True)
        self.player.set_loop.assert_called_with("scrape", True, gain=.85)
        cues.update(.01, self.controller, [], [], scraping=True, dashing=False)
        self.player.set_loop.assert_called_with("scrape", True, gain=1)
        self.controller.boost_remaining_seconds = .2
        cues.update(.01, self.controller, [], [], scraping=True, dashing=True)
        self.player.set_loop.assert_called_with("scrape", True, gain=1)

    def test_contact_sound_requires_hit_and_metal_scrape_requires_metal_target(self):
        self.cues.update(.01, self.controller, [], [], hit_materials={"A":"metal"})
        self.player.play.assert_not_called()
        self.cues.update(.1, self.controller, [], [(1,"B")], hit_materials={"A":"metal", "B":"generic"})
        self.player.play.assert_called_once_with("hit", energy_level=1)
        self.player.reset_mock()
        self.cues.update(.1, self.controller, [], [(1,"A"), (1,"B")], hit_materials={"A":"metal"})
        self.assertEqual([call.args[0] for call in self.player.play.call_args_list], ["hit", "hit_metal"])

    def test_dash_turbine_stops_during_boost_and_preparation(self):
        self.cues.update(.01, self.controller, [], [], dashing=True, scraping=True, dash_output=.3)
        self.assertIn(unittest.mock.call("dash_jet", True, gain=.3), self.player.set_loop.call_args_list)
        self.cues.update(.01, self.controller, [], [], dashing=True, scraping=True)
        self.assertIn(unittest.mock.call("dash_jet", True, gain=1), self.player.set_loop.call_args_list)
        self.assertEqual(sum(call.args == ("dash_ignite",) for call in self.player.play.call_args_list), 1)
        self.player.reset_mock()
        self.cues.update(.01, self.controller, [], [], dashing=True, prepare_before_seconds=.08)
        self.assertIn(unittest.mock.call("dash_jet", False, gain=1), self.player.set_loop.call_args_list)
        self.controller.boost_remaining_seconds = .2
        self.player.reset_mock()
        self.cues.update(.01, self.controller, [], [], dashing=True)
        self.assertIn(unittest.mock.call("dash_jet", False, gain=1), self.player.set_loop.call_args_list)

    def test_complete_metal_mix_replaces_base_hit_without_affecting_generic_contacts(self):
        self.player.bank = {"hit_metal": {"replaces_hit": True}}
        cues = MovementSoundCues(self.player, [[.3, .8]] * 4)
        cues.update(.1, self.controller, [], [(1, "A")], energy_level=3, hit_materials={"A": "metal"})
        self.player.play.assert_called_once_with("hit_metal", energy_level=3)
        self.player.reset_mock()
        cues.update(.1, self.controller, [], [(1, "B")], hit_materials={"B": "generic"})
        self.player.play.assert_called_once_with("hit", energy_level=1)
        self.player.reset_mock()
        cues.update(.1, self.controller, [], [(1, "A"), (1, "B")], hit_materials={"A": "metal"})
        self.player.play.assert_called_once_with("hit_metal", energy_level=1)

    def test_combo_metal_hit_plays_cut_by_attack_then_combo_impact(self):
        self.player.bank = {"hit_metal": {"replaces_hit": True}, "hit_metal_combo": {},
                            "hit_cut_light": {}, "hit_cut_heavy": {}}
        cues = MovementSoundCues(self.player, [[.3, .8]] * 4)
        impacts = lambda: [call.args[0] for call in self.player.play.call_args_list if "hit" in call.args[0]]
        cues.update(.1, self.controller, [self.step(0, .1, 1, "combo_01/e")], [(1, "A")], hit_materials={"A": "metal"})
        self.assertEqual(impacts(), ["hit_cut_light", "hit_metal_combo"])
        self.player.reset_mock()
        cues.update(.1, self.controller, [self.step(0, .1, 2, "combo_04/e")], [(2, "A")], hit_materials={"A": "metal"})
        self.assertEqual(impacts(), ["hit_cut_heavy", "hit_metal_combo"])
        self.player.reset_mock()
        # 일반 표적, 타격 번호를 모르는 직접 호출(궁극기·Break Assault)은 기존 사건을 쓴다.
        cues.update(.1, self.controller, [self.step(0, .1, 3, "combo_02/e")], [(3, "B")], hit_materials={"B": "generic"})
        self.assertEqual(impacts(), ["hit"])
        self.player.reset_mock()
        cues.play_sword_impact(2, metal_hit=True)
        self.assertEqual(impacts(), ["hit_metal"])

    def test_dash_ignition_plays_once_per_entry_and_restarts_after_leaving(self):
        for _ in range(5):
            self.cues.update(.016,self.controller,[],[],dashing=True)
        self.player.play.assert_called_once_with("dash_ignite")
        self.cues.update(.016,self.controller,[],[],dashing=False)
        self.cues.update(.016,self.controller,[],[],dashing=True)
        self.assertEqual(self.player.play.call_count,2)
        self.cues.reset()
        self.player.reset_mock()
        self.cues.update(.016,self.controller,[],[],dashing=True)
        self.player.play.assert_called_once_with("dash_ignite")

    def test_stop_loops_releases_dash_and_scrape_and_next_dash_reignites(self):
        # 본편 훈련은 대사·팝업·종료 때 update를 거른다. 이때 반복음이 마지막 상태로 남지 않아야 한다.
        self.cues.update(.016, self.controller, [], [], dashing=True, scraping=True)
        self.player.reset_mock()
        self.cues.stop_loops()
        self.player.set_loop.assert_any_call("dash_jet", False)
        self.player.set_loop.assert_any_call("scrape", False)
        self.player.play.assert_not_called()
        self.cues.update(.016, self.controller, [], [], dashing=True)
        self.player.play.assert_called_once_with("dash_ignite")


class SoundPlayerTests(unittest.TestCase):
    def test_same_sample_tails_duck_without_reducing_new_attacks_or_other_sounds(self):
        player = self.player
        sample, other = sorted(player.sounds)[:2]
        player.bank["repeat_test"] = {"layers": [{"files": [sample], "volume": .4}]}
        player.bank["other_test"] = {"layers": [{"files": [other], "volume": .4}]}
        player.tail_mix_budgets[sample] = .6
        player.set_volume(1.0)
        self.assertTrue(player.play("repeat_test"))
        self.assertTrue(player.play("other_test"))
        self.assertTrue(player.play("repeat_test"))
        older, unrelated, newest = tuple(player.voices)
        original = round(128 * .4)
        with patch.object(player.mixer.lib, "fd_volume", wraps=player.mixer.lib.fd_volume) as volume:
            player.update(.03)
            reduced = round(player.voices[older]["current_volume"])
            self.assertLess(reduced, original)
            volume.assert_called_once_with(player.voices[older]["handle"], reduced / 128)
        self.assertTrue(player.mixer.lib.fd_playing(player.voices[older]["handle"]))
        player._release(newest)
        player.update(.045)
        self.assertLess(reduced, round(player.voices[older]["current_volume"]))
        self.assertLess(round(player.voices[older]["current_volume"]), original)

    def test_event_tail_budget_groups_different_variation_files(self):
        player = self.player
        first, second = sorted(player.sounds)[:2]
        player.bank["variation_test"] = {"layers": [{"files": [first, second], "volume": .5}]}
        player.tail_mix_budgets["variation_test"] = .6
        player.set_volume(1.0)
        self.assertTrue(player.play("variation_test"))
        self.assertTrue(player.play("variation_test"))
        older, newest = tuple(player.voices)
        self.assertEqual(player.voices[older]["tail_sample"], "variation_test")
        self.assertEqual(player.voices[newest]["tail_sample"], "variation_test")
        player.update(.03)
        self.assertLess(round(player.voices[older]["current_volume"]), round(128 * .5))
        self.assertEqual(round(player.voices[newest]["current_volume"]), round(128 * .5))

    def test_duck_lowers_target_loop_then_restores_after_release(self):
        player = self.player
        loop_sample, hit_sample = sorted(player.sounds)[:2]
        player.bank["duck_loop"] = {"layers": [{"files": [loop_sample], "volume": .5}]}
        player.bank["duck_hit"] = {"duck": {"events": ["duck_loop"], "gain": .4, "attack_seconds": .01,
                                            "hold_seconds": .1, "release_seconds": .1},
                                   "layers": [{"files": [hit_sample], "volume": .5}]}
        player.set_volume(1.0)
        player.set_loop("duck_loop", True)
        loop_voice = next(voice for voice in player.voices.values() if voice["event"] == "duck_loop")
        base = loop_voice["volume"]
        with patch.object(player.mixer.lib, "fd_volume", wraps=player.mixer.lib.fd_volume) as volume:
            self.assertTrue(player.play("duck_hit"))
            player.update(.05)
            self.assertAlmostEqual(loop_voice["duck_applied"], .4)
            volume.assert_called_with(loop_voice["handle"], round(base * .4) / 128)
            # 유지 중에도 지속음 음량 갱신은 덕킹 배율을 유지한다.
            player.set_loop("duck_loop", True)
            volume.assert_called_with(loop_voice["handle"], round(base * .4) / 128)
            player.update(.1)
            self.assertGreater(loop_voice["duck_applied"], .4)
            player.update(.2)
            self.assertNotIn("duck_applied", loop_voice)
            volume.assert_called_with(loop_voice["handle"], base / 128)
        self.assertEqual(player.ducks, [])
        self.assertEqual(player.duck_scale("duck_hit"), 1.0)

    def test_event_tail_budget_keeps_all_layers_of_newest_play(self):
        player = self.player
        first, second = sorted(player.sounds)[:2]
        player.bank["layered_test"] = {"layers": [{"files": [first], "volume": .4}, {"files": [second], "volume": .4}]}
        player.tail_mix_budgets["layered_test"] = 1.0
        player.set_volume(1.0)
        self.assertTrue(player.play("layered_test"))
        player.update(.03)
        # 같은 호출의 두 레이어는 서로를 이전 꼬리로 보지 않는다.
        self.assertTrue(all(round(voice["current_volume"]) == round(128 * .4) for voice in player.voices.values()))
        self.assertTrue(player.play("layered_test"))
        player.update(.03)
        volumes = [round(voice["current_volume"]) for voice in player.voices.values()]
        self.assertTrue(all(value < round(128 * .4) for value in volumes[:2]))
        self.assertEqual(volumes[2:], [round(128 * .4)] * 2)

    def test_volume_change_stops_in_progress_fade_and_applies_to_next_playback(self):
        player = self.player
        sample = next(iter(player.sounds))
        player.bank["volume_test"] = {"fade_in_seconds": .18, "layers": [{"files": [sample], "volume": .5}]}
        player.set_loop("volume_test", True, gain=.8)
        channel = next(iter(player.voices))
        player.set_volume(0)
        self.assertNotIn(channel, player.voices)
        with patch.object(player.mixer, "play", wraps=player.mixer.play) as play:
            self.assertTrue(player.play("volume_test", gain=.5))
            self.assertEqual(play.call_args.args[2], 0)
            player.set_volume(.2)
            self.assertTrue(player.play("volume_test", gain=.5))
            self.assertEqual(play.call_args.args[2], round(128 * .2 * .5 * .5))

    def test_event_can_keep_original_pitch_while_other_events_follow_overdrive(self):
        player = self.player
        sample = next(iter(player.sounds))
        for name, follow in (('fixed_explosion', False), ('scaled_hit', True)):
            player.bank[name] = {'follow_rate_multiplier': follow,
                                 'layers': [{'files': [sample], 'volume': .4}]}
        player.set_rate_multiplier(1.1)
        with patch.object(player.mixer, "play", wraps=player.mixer.play) as play:
            self.assertTrue(player.play('fixed_explosion'))
            self.assertEqual(play.call_args.args[1], 1)
            self.assertTrue(player.play('scaled_hit'))
            self.assertAlmostEqual(play.call_args.args[1], 1.1)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        bank = json.loads(BANK.read_text(encoding="utf-8"))["events"]
        for name in {name for row in bank.values() for layer in row["layers"] for name in layer["files"]}:
            # 공개 가능한 고정 신호로 자원 수명·재생률만 검사한다.
            write_wav(self.directory / name, [((i % 32)/32-0.5)*0.2 for i in range(8820)])
        self.player = SoundEffects(BANK, self.directory, offline=True)

    def tearDown(self):
        self.player.close()
        self.temporary.cleanup()

    def test_master_limiter_holds_summed_peak_and_passes_quiet_signal(self):
        tone = lambda amplitude, frequency: [amplitude * sin(2 * pi * frequency * i / SAMPLE_RATE) for i in range(22050)]
        write_wav(self.directory / "loud.wav", tone(0.9, 200))
        write_wav(self.directory / "quiet.wav", tone(0.3, 300))

        def render(names):
            mixer = type(self.player.mixer)(offline=True)
            try:
                for name in names:
                    mixer.play(mixer.load(self.directory / name), 1.0, 128, False, 0)
                pcm = array("h", mixer.render(26000))
            finally:
                mixer.close()
            return [value / 32768 for value in pcm[0::2]]

        loud = render(["loud.wav", "loud.wav"])
        self.assertLessEqual(max(map(abs, loud)), 0.981)
        quiet = render(["quiet.wav"])
        reference = tone(0.3, 300)
        # 미리 보기 지연(약 2ms) 뒤에는 한계 아래 신호가 그대로 지나간다.
        lag = next(index for index, value in enumerate(quiet) if abs(value) > 0.01) - \
            next(index for index, value in enumerate(reference) if abs(value) > 0.01)
        self.assertTrue(80 <= lag <= 100)
        self.assertLess(max(abs(a - b) for a, b in zip(quiet[lag:lag + 20000], reference[:20000])), 0.002)

    def test_follow_layer_picks_same_variation_index(self):
        first, second, third = sorted(self.player.sounds)[:3]
        self.player.bank["paired"] = {"layers": [
            {"files": [first, second, third], "volume": .3},
            {"files": [third, first, first], "volume": .3, "follow_layer": 0}]}
        for _ in range(12):
            self.assertTrue(self.player.play("paired"))
            picked = [self.player.previous_choices[("paired", index)] for index in (0, 1)]
            self.assertEqual(picked[1], third if picked[0] == first else first)
            self.player.stop()

    def test_channel_limit_cooldown_and_owned_channel_cleanup(self):
        player = self.player
        self.assertTrue(player.play("hit"))
        self.assertFalse(player.play("hit"))
        player.update(0.07)
        self.assertTrue(player.play("hit"))
        while player.play("swing_1"):
            pass
        self.assertFalse(player.play("swing_1"))
        player.close()
        self.assertFalse(player.voices)
        self.assertIsNone(player.mixer.engine)
        self.assertFalse(player.play("hit"))
        self.assertFalse(player.sounds)

    def test_layer_cooldown_preserves_other_layers_and_resets_with_the_player(self):
        player = self.player
        base, ricochet = sorted(player.sounds)[:2]
        player.bank["metal_test"] = {"cooldown_seconds": 0.06, "layers": [
            {"files": [base], "cooldown_seconds": 0.25},
            {"files": [ricochet]},
        ]}
        self.assertTrue(player.play("metal_test"))
        player.update(0.03)
        self.assertFalse(player.play("metal_test"))
        player.update(0.05)
        self.assertTrue(player.play("metal_test"))
        self.assertEqual(player.layer_counts, {base: 1, ricochet: 2})
        player.update(0.18)
        self.assertTrue(player.play("metal_test"))
        self.assertEqual(player.layer_counts, {base: 2, ricochet: 3})
        player.reset()
        self.assertTrue(player.play("metal_test"))
        self.assertEqual(player.layer_counts, {base: 3, ricochet: 4})

    def test_device_and_missing_asset_failures_leave_game_running(self):
        with patch("ferrial_drive.audio.effects.MiniAudioMixer", side_effect=OSError("오디오 장치 실패")):
            with self.assertWarnsRegex(RuntimeWarning, "오디오 장치"):
                player = SoundEffects(BANK, self.directory, warn_missing_files=False)
        self.assertFalse(player.play("boost"))
        missing_directory = self.directory / "missing"
        with self.assertWarnsRegex(RuntimeWarning, "효과음이 없다"):
            player = SoundEffects(BANK, missing_directory, offline=True)
        self.assertTrue(player.disabled_reason)
        self.assertEqual(player.channels, ())
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            player = SoundEffects(BANK, missing_directory, offline=True, warn_missing_files=False)
        self.assertEqual(player.channels, ())
        self.assertFalse(player.play("boost"))

    def test_level_layers_are_mixed_from_shared_samples(self):
        player = self.player
        self.assertTrue(player.play("swing_1", energy_level=1))
        self.assertNotIn("energy_swing.wav", player.layer_counts)
        self.assertTrue(player.play("swing_1", energy_level=2))
        self.assertEqual(player.layer_counts["energy_swing.wav"], 1)
        self.assertTrue(player.play("swing_1", energy_level=3))
        self.assertEqual(player.layer_counts["energy_swing.wav"], 2)
        self.assertTrue(any(player.mixer.render(512)))
        player.stop()
        self.assertEqual(player.voices, {})

    def test_scrape_loop_stays_alive_without_restart_and_stops_with_owned_channels(self):
        player = self.player
        for _ in range(4):
            player.set_loop("scrape", True)
        self.assertEqual(player.play_counts["scrape"], 1)
        self.assertTrue(player.voices)
        self.assertTrue(all(voice["loop"] for voice in player.voices.values()))
        player.set_loop("scrape", False)
        self.assertFalse(any(voice["loop"] for voice in player.voices.values()))
        player.mixer.render(44100)
        player.update(1)
        self.assertFalse(player.voices)
        player.stop()
        self.assertFalse(player.voices)

    def test_pitch_changes_rendered_duration_and_preserves_shared_sample(self):
        player = self.player
        sample = next(iter(player.sounds))
        player.bank["tone"] = {"layers": [{"files": [sample]}]}
        for rate, expected_frames in ((1, 8820), (2, 4410), (.5, 17640)):
            self.assertTrue(player.play("tone", rate=rate))
            self.assertTrue(any(player.mixer.render(expected_frames - 256)))
            player.update(0)
            self.assertEqual(len(player.voices), 1)
            player.mixer.render(512)
            player.update(0)
            self.assertFalse(player.voices)

    def test_event_and_sample_gains_survive_loop_volume_updates(self):
        player = self.player
        player.event_gains["scrape"] = 0.75
        player.sample_gains["ski_slide.wav"] = 0.5
        with patch.object(player.mixer, "play", wraps=player.mixer.play) as play, \
             patch.object(player.mixer.lib, "fd_volume", wraps=player.mixer.lib.fd_volume) as set_volume:
            player.set_loop("scrape", True)
            player.set_loop("scrape", True, gain=0.5)
        gains = (0.55 * 0.75 * 0.5, 0.24 * 0.75)
        self.assertEqual([call.args[2] for call in play.call_args_list],
                         [round(128 * player.volume * gain) for gain in gains])
        self.assertEqual([call.args[1] for call in set_volume.call_args_list],
                         [round(128 * player.volume * gain * .5) / 128 for gain in gains])
        self.assertEqual(player.play_counts["scrape"], 1)

    def test_five_overlapping_four_layer_hits_keep_all_layers(self):
        player = self.player
        sample = next(iter(player.sounds))
        player.bank['four_layer_hit'] = {'layers': [{'files': [sample], 'volume': .1} for _ in range(4)]}
        for _ in range(5):
            self.assertTrue(player.play('four_layer_hit'))
        self.assertEqual(player.dropped_layers, 0)
        self.assertEqual(player.layer_counts[sample], 20)

    def test_overdrive_rate_restarts_loop_once_and_restores_normal_rate(self):
        player = self.player
        player.set_loop("scrape", True)
        player.set_rate_multiplier(1.1)
        player.set_loop("scrape", True)
        self.assertEqual(player.play_counts["scrape"], 2)
        self.assertTrue(any(player.mixer.render(1024)))
        player.set_rate_multiplier(1.1)
        player.set_loop("scrape", True)
        self.assertEqual(player.play_counts["scrape"], 2)
        player.set_rate_multiplier(1)
        player.set_loop("scrape", True)
        self.assertEqual(player.play_counts["scrape"], 3)

    def test_user_bank_replaces_dry_swings_and_adds_events_without_required_game_assets(self):
        names = ["chosen_1.wav", "chosen_2.wav"]
        for name in names:
            write_wav(self.directory / name, [0.1] * 4410)
        overlay = self.directory / "bank.json"
        overlay.write_text(json.dumps({"files": {name: name for name in names},
            "replace_files": {"swing_air.wav": names, "swing_thrust.wav": names},
            "events": {"counter": {"layers": [{"files": [names[0]]}]}}}), encoding="utf-8")
        player = SoundEffects(BANK, self.directory, offline=True, user_bank=overlay)
        try:
            self.assertNotIn("swing_air.wav", player.sounds)
            player.play("swing_1")
            player.play("swing_1")
            self.assertTrue(all(player.layer_counts[name] == 1 for name in names))
            self.assertTrue(player.play("counter"))
        finally:
            player.close()

    def test_processing_outputs_finite_faded_pcm_with_headroom(self):
        random = Random(22)
        source = [random.uniform(-0.5, 0.5) for _ in range(22050)]
        recipes = json.loads((ROOT / "samples/sound_effects/processing.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temporary:
            for name, row in recipes.items():
                if row.get("processor"):
                    continue
                samples = process_samples(source, row)
                if not row.get("loop"):
                    self.assertEqual(len(samples), round(row["duration_seconds"] * SAMPLE_RATE))
                    self.assertEqual(samples[0], 0)
                    self.assertEqual(samples[-1], 0)
                self.assertLessEqual(max(abs(value) for value in samples), 0.580001)
                path = Path(temporary) / f"{name}.wav"
                write_wav(path, samples)
                with wave.open(str(path)) as wav_source:
                    self.assertEqual((wav_source.getnchannels(), wav_source.getsampwidth(), wav_source.getframerate()),
                                     (1, 2, SAMPLE_RATE))


class SoundActionIntegrationTests(unittest.TestCase):
    def setUp(self):
        from ferrial_drive.combat.movement_application import MovementApplication
        from ferrial_drive.ui.movement_hud import MovementHud
        self.app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True)
        self.app.hud = MovementHud(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                                   ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        self.app.sound_player = Mock()

    def test_lock_on_sound_plays_once_for_each_new_target(self):
        self.app.last_lock_sound_target_id = self.app.hud.selected_target_id
        self.app.hud.selected_target_id = "B"
        self.app.sync_lock_on_sound()
        self.app.sync_lock_on_sound()
        self.app.sound_player.play.assert_called_once_with("lock_on")

        self.app.hud.selected_target_id = None
        self.app.sync_lock_on_sound()
        self.app.sound_player.play.assert_called_once_with("lock_on")

        self.app.hud.selected_target_id = "A"
        self.app.sync_lock_on_sound()
        self.assertEqual(self.app.sound_player.play.call_count, 2)

        self.app.paused = True
        self.app.hud.selected_target_id = "B"
        self.app.sync_lock_on_sound()
        self.app.paused = False
        self.app.sync_lock_on_sound()
        self.assertEqual(self.app.sound_player.play.call_count, 2)

    def test_counter_ui_action_does_not_play_hit_sound(self):
        self.app.perform_hud_action("counter")
        self.app.perform_hud_action("counter")
        self.app.sound_player.play.assert_not_called()

    def test_ultimate_requires_readiness_and_does_not_replay_during_cooldown(self):
        self.app.perform_hud_action("ultimate")
        self.app.sound_player.play.assert_not_called()
        self.app.set_energy_level(3)
        self.app.hud.set_energy_amount(self.app.hud.energy_amount.recover(100))
        self.app.perform_hud_action("ultimate")
        self.app.perform_hud_action("ultimate")
        self.app.sound_player.play.assert_called_once_with("ultimate")
        start = self.app.ultimate.cast.timing.action_start_seconds
        self.app.move_ultimate(start - .01)
        self.app.sound_player.play.assert_called_once_with("ultimate")
        self.app.move_ultimate(.02)
        self.app.move_ultimate(.10)
        self.assertEqual([call.args for call in self.app.sound_player.play.call_args_list],
                         [("ultimate",), ("sword_ultimate_dash",)])

    def test_ultimate_finisher_plays_once_with_the_last_sword_hit(self):
        self.app.set_energy_level(3)
        self.app.hud.set_energy_amount(self.app.hud.energy_amount.recover(100))
        self.app.sword_targets = [SimpleNamespace(target_id="A", material="metal")]
        self.app.sound_cues = Mock()
        self.assertTrue(self.app.start_ultimate())
        cast = self.app.ultimate.cast
        cast.capture_hit_targets([("A", cast.origin)])
        remaining_at_finisher = []
        self.app.sound_player.play.side_effect = lambda name, **_: (
            remaining_at_finisher.append(len(cast.target_hit_schedule)) if name == "ultimate_finisher" else None)
        with patch.object(self.app.hud, "enemies", {"A": {"health": SimpleNamespace(current=100000)}}), \
                patch.object(self.app.hud, "damage_targets", return_value=False), \
                patch.object(self.app.hud, "target_position", return_value=(0, 0)), \
                patch.object(self.app, "mark_target_hit"), patch.object(self.app, "resolve_ultimate_defeats"):
            while self.app.ultimate.cast:
                self.app.apply_ultimate_hits(self.app.move_ultimate(1 / 60))
        self.assertGreater(self.app.sound_cues.play_sword_impact.call_count, 1)
        self.assertEqual(remaining_at_finisher, [0])

    def test_pause_stops_audio_and_reset_resets_cues(self):
        self.app.paused = True
        self.app.update(0.1)
        self.app.sound_player.stop.assert_called_once()
        self.app.playback = Mock()
        self.app.sound_cues = Mock()
        self.app.reset()
        self.app.sound_cues.reset.assert_called_once()


class SoundProcessingTests(unittest.TestCase):
    def test_burst_varispeed_rises_continuously_without_shifting_layer_duration(self):
        source = [sin(2*pi*500*i/SAMPLE_RATE) for i in range(SAMPLE_RATE//2)]
        recipe = {"duration_seconds": .4, "layers": [
            {"source_index":0,"source_start_seconds":0,"source_end_seconds":.4,
             "duration_seconds":.4,"gain":1,"rate_start":.75,"rate_end":1.25,
             "attack_seconds":.002,"hold_seconds":.4,"decay_seconds":1,
             "highpass_hz":50,"lowpass_hz":6000}]}
        result = layered_burst([source], SAMPLE_RATE, recipe)
        def crossings(start, end):
            values = result[round(start*SAMPLE_RATE):round(end*SAMPLE_RATE)]
            return sum(a < 0 <= b for a,b in zip(values,values[1:]))
        self.assertEqual(len(result), round(.4*SAMPLE_RATE))
        self.assertGreater(crossings(.28,.36), crossings(.04,.12)*1.25)

    def test_layered_burst_preserves_headroom_and_adds_a_decaying_tail(self):
        random = Random(57)
        source = [random.uniform(-.6, .6) for _ in range(SAMPLE_RATE // 2)]
        recipe = {"duration_seconds": .3, "peak": .74, "layers": [
            {"source_index": 0, "source_start_seconds": 0, "source_end_seconds": .25,
             "duration_seconds": .2, "offset_seconds": .015, "gain": 1,
             "attack_seconds": .004, "hold_seconds": .035, "decay_seconds": .04,
             "highpass_hz": 180, "lowpass_hz": 5500}],
            "reverb": {"duration_seconds": .25, "pre_delay_seconds": .02, "taps": 12,
                       "wet": .4, "damping_hz": 3200}}
        result = layered_burst([source], SAMPLE_RATE, recipe)
        self.assertEqual(len(result), round(.3 * SAMPLE_RATE) + round(.25 * SAMPLE_RATE))
        self.assertAlmostEqual(max(map(abs, result)), .74)
        self.assertEqual(result[:round(.015 * SAMPLE_RATE)], [0] * round(.015 * SAMPLE_RATE))
        self.assertEqual(result[-1], 0)
        energy = lambda low, high: sum(v*v for v in result[round(low*SAMPLE_RATE):round(high*SAMPLE_RATE)])
        self.assertGreater(energy(.3, .45), 0)
        self.assertLess(energy(.3, .45), energy(.03, .18))
        self.assertEqual(result, layered_burst([source], SAMPLE_RATE, recipe))

    def test_layered_burst_drive_raises_average_level_at_same_peak_and_skips_null_filters(self):
        random = Random(58)
        source = [random.uniform(-.6, .6) * (1 if index % 400 < 20 else .2) for index in range(SAMPLE_RATE // 2)]
        recipe = {"duration_seconds": .3, "peak": .8, "layers": [
            {"source_index": 0, "source_start_seconds": 0, "source_end_seconds": .3,
             "duration_seconds": .3, "gain": 1, "attack_seconds": .002, "hold_seconds": .2, "decay_seconds": .1,
             "highpass_hz": None, "lowpass_hz": None}]}
        plain = layered_burst([source], SAMPLE_RATE, recipe)
        driven = layered_burst([source], SAMPLE_RATE, recipe | {"drive": 3.0})
        self.assertAlmostEqual(max(map(abs, plain)), .8)
        self.assertAlmostEqual(max(map(abs, driven)), .8)
        self.assertGreater(sum(v * v for v in driven), sum(v * v for v in plain) * 1.5)
        with self.assertRaises(ValueError):
            layered_burst([source], SAMPLE_RATE, recipe | {"drive": 0})

    def test_diffuse_tail_dry_zero_keeps_only_the_delayed_reflections(self):
        impulse = [1.0] + [0.0] * 999
        recipe = {"duration_seconds": .05, "pre_delay_seconds": .01, "taps": 8, "wet": 1, "damping_hz": 6000}
        mixed = diffuse_tail(impulse, SAMPLE_RATE, recipe)
        tail = diffuse_tail(impulse, SAMPLE_RATE, recipe | {"dry": 0})
        self.assertAlmostEqual(mixed[0] - tail[0], 1.0)
        self.assertTrue(all(abs(value) < 1e-9 for value in tail[:round(.009 * SAMPLE_RATE)]))
        self.assertGreater(sum(value * value for value in tail), 0)
        with self.assertRaises(ValueError):
            diffuse_tail(impulse, SAMPLE_RATE, recipe | {"dry": 1.5})

    def test_layered_burst_checks_layer_bounds_and_rejects_silent_sources(self):
        source = [.1, -.1] * 500
        recipe = {"duration_seconds": .1, "layers": [
            {"source_index": 0, "source_start_seconds": 0, "source_end_seconds": .02,
             "duration_seconds": .05, "offset_seconds": 0, "gain": 1,
             "attack_seconds": .002, "hold_seconds": .01, "decay_seconds": .01,
             "highpass_hz": 200, "lowpass_hz": 4000}]}
        for changes in ({"offset_seconds": .08}, {"source_end_seconds": 1}, {"attack_seconds": 0}):
            invalid = deepcopy(recipe)
            invalid["layers"][0].update(changes)
            with self.assertRaises(ValueError):
                layered_burst([source], SAMPLE_RATE, invalid)
        with self.assertRaises(ValueError):
            layered_burst([[0] * 1000], SAMPLE_RATE, recipe)

    def test_peaking_eq_boosts_only_near_center_frequency(self):
        def gain_db(frequency):
            tone = [sin(2 * pi * frequency * index / SAMPLE_RATE) for index in range(SAMPLE_RATE // 4)]
            boosted = peaking_eq(tone, SAMPLE_RATE, 220, 8, 0.7)
            rms = lambda values: sqrt(sum(value * value for value in values[2000:]) / len(values[2000:]))
            return 20 * log10(rms(boosted) / rms(tone))
        self.assertAlmostEqual(gain_db(220), 8, delta=0.2)
        self.assertLess(abs(gain_db(8000)), 0.3)
        with self.assertRaises(ValueError):
            peaking_eq([0.0] * 10, SAMPLE_RATE, SAMPLE_RATE, 4)

    def test_post_process_time_stretch_trim_delay_and_reverb(self):
        tone = [sin(2 * pi * 440 * index / SAMPLE_RATE) * min(1, index / 4410) for index in range(SAMPLE_RATE)]
        faster = post_process(tone, SAMPLE_RATE, [{"type": "time_stretch", "speed": 2}])
        self.assertLess(abs(len(faster) - len(tone) / 2), 600)
        # 피치는 유지된다: 영교차 간격이 원래 주기(약 100샘플)와 같다.
        middle = faster[len(faster) // 4:len(faster) // 4 + 4410]
        crossings = sum(1 for a, b in zip(middle, middle[1:]) if a < 0 <= b)
        self.assertAlmostEqual(crossings, 44, delta=2)
        burst = [0.0] * 4410 + [1.0, -1.0] * 100 + [0.0] * 4410
        trimmed = post_process(burst, SAMPLE_RATE, [{"type": "trim_to_peak", "lead_seconds": 0.01, "fade_in_seconds": 0.001}])
        self.assertAlmostEqual(len(burst) - len(trimmed), 4410 - 441, delta=150)
        delayed = post_process(burst, SAMPLE_RATE, [{"type": "delay", "seconds": 0.05}])
        self.assertEqual(delayed[:2205], [0.0] * 2205)
        self.assertEqual(len(delayed), len(burst) + 2205)
        wet = post_process(burst, SAMPLE_RATE, [{"type": "reverb", "duration_seconds": 0.3, "wet": 0.3, "damping_hz": 2000}])
        self.assertGreater(len(wet), len(burst))
        with self.assertRaises(ValueError):
            post_process(burst, SAMPLE_RATE, [{"type": "delay", "seconds": -1}])

    def test_limit_raises_average_level_and_holds_peaks_near_ceiling(self):
        decay = [sin(2 * pi * 300 * index / SAMPLE_RATE) * 0.9 * (0.2 + 0.8 * (index < 200))
                 for index in range(SAMPLE_RATE // 4)]
        limited = limit(decay, SAMPLE_RATE, 9, ceiling=0.9)
        rms = lambda values: sqrt(sum(value * value for value in values) / len(values))
        self.assertGreater(20 * log10(rms(limited) / rms(decay)), 6)
        self.assertLess(max(map(abs, limited)), 1.0)
        self.assertLess(max(map(abs, limited[1000:])), 0.91)
        with self.assertRaises(ValueError):
            limit(decay, SAMPLE_RATE, 6, ceiling=1.2)

    def test_post_process_resamples_overlays_at_relative_level_and_normalizes(self):
        body = [sin(2 * pi * 200 * index / SAMPLE_RATE) * 0.5 for index in range(SAMPLE_RATE // 2)]
        lowered = post_process(body, SAMPLE_RATE, [{"type": "resample", "rate": 0.5, "fade_out_seconds": 0.01}])
        self.assertEqual(len(lowered), len(body) * 2)
        self.assertEqual(lowered[-1], 0)
        overlay = [sin(2 * pi * 3000 * index / SAMPLE_RATE) for index in range(SAMPLE_RATE)]
        step = {"type": "overlay", "source_index": 0, "source_start_seconds": 0.1, "duration_seconds": 0.2,
                "delay_seconds": 0.1, "relative_db": -6, "reference_seconds": 0.1, "fade_out_seconds": 0.001}
        mixed = post_process(body, SAMPLE_RATE, [step], [overlay])
        delay = round(0.1 * SAMPLE_RATE)
        self.assertEqual(mixed[:delay], body[:delay])
        added = [after - before for after, before in zip(mixed[delay:delay + 4410], body[delay:delay + 4410])]
        rms = lambda values: sqrt(sum(value * value for value in values) / len(values))
        self.assertAlmostEqual(20 * log10(rms(added) / rms(body[:4410])), -6, delta=0.2)
        normalized = post_process(body, SAMPLE_RATE, [{"type": "normalize", "peak": 0.9}])
        self.assertAlmostEqual(max(map(abs, normalized)), 0.9)
        for invalid in ({"type": "echo"}, step | {"source_start_seconds": 0.9}, {"type": "normalize", "peak": 1.2}):
            with self.assertRaises(ValueError):
                post_process(body, SAMPLE_RATE, [invalid], [overlay])

    def test_whoosh_keeps_core_and_rejects_high_frequency_hiss(self):
        recipe = json.loads((ROOT / "samples/sound_effects/boost_processing.json").read_text(encoding="utf-8"))
        recipe.update(focus_start_hz=3000, focus_end_hz=3000)
        recipe.pop("reverb", None)
        source = [0.3*sin(2*pi*3000*i/SAMPLE_RATE) + 0.3*sin(2*pi*9000*i/SAMPLE_RATE) for i in range(SAMPLE_RATE)]
        result = focused_whoosh(source, SAMPLE_RATE, recipe)

        def amplitude(frequency):
            real = sum(v*cos(2*pi*frequency*i/SAMPLE_RATE) for i,v in enumerate(result))
            imaginary = sum(v*sin(2*pi*frequency*i/SAMPLE_RATE) for i,v in enumerate(result))
            return 2*sqrt(real*real+imaginary*imaginary)/len(result)

        self.assertEqual(len(result), round((recipe["end_seconds"]-recipe["start_seconds"])*SAMPLE_RATE))
        self.assertGreater(amplitude(3000), 0.03)
        self.assertLess(amplitude(9000)/amplitude(3000), 0.12)
        self.assertEqual((result[0], result[-1]), (0, 0))

    def test_circular_friction_has_no_empty_edges_or_rhythmic_volume_drop(self):
        random = Random(19)
        sources = [[random.uniform(-1,1)*(0.1+0.8*abs(sin(i/730))) for i in range(SAMPLE_RATE)] for _ in range(3)]
        recipe = json.loads((ROOT / "samples/sound_effects/processing.json").read_text(encoding="utf-8"))["ski_slide"]
        result = continuous_friction(sources, SAMPLE_RATE, recipe)
        hop = round(SAMPLE_RATE*0.1)
        rms = [sqrt(sum(v*v for v in result[i:i+hop])/len(result[i:i+hop])) for i in range(0,len(result),hop)]
        self.assertLess(20*log10(max(rms)/min(rms)), 4)
        self.assertGreater(min(rms), 0.01)
        delta_rms = sqrt(sum((b-a)**2 for a,b in zip(result,result[1:]))/(len(result)-1))
        self.assertLess(abs(result[-1]-result[0]), delta_rms*5)

    def test_reverb_preserves_start_and_adds_fading_non_looping_tail(self):
        recipe = json.loads((ROOT / "samples/sound_effects/boost_processing.json").read_text(encoding="utf-8"))["reverb"]
        source = [0.6] + [0.0]*2204
        result = diffuse_tail(source, SAMPLE_RATE, recipe)
        self.assertEqual(result[0], source[0])
        self.assertEqual(len(result), len(source)+round(recipe["duration_seconds"]*SAMPLE_RATE))
        self.assertGreater(sum(v*v for v in result[len(source):]), 0)
        self.assertLess(sum(v*v for v in result[-4410:]), sum(v*v for v in result[4410:8820]))
        self.assertEqual(result[-1], 0)


if __name__ == "__main__":
    unittest.main()
