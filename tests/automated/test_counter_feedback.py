"""전투 시계의 정지·슬로, 범위 카운터 판정, 성공 연출의 게임 루프 연결을 확인한다."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.combat.combat_clock import CombatClock
from ferrial_drive.combat.counter_feedback import CounterFeedback, CounterFeedbackSettings
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.rendering.combat_action_effects import CombatActionEffects
from ferrial_drive.rendering.effect_shapes import SHAPES, shape_rows

ROOT = Path(__file__).resolve().parents[2]
ENCOUNTER = ROOT / "samples/combat_test_v1_5/encounter.json"
CONFIG = ROOT / "samples/sword_movement/movement_config.json"
PLAYER = Vec2(500, 500)
SWEEP = {"length_m": 30, "radius_m": 10, "ripple_seconds": .1, "throw_seconds": .35,
         "throw_distance_m_by_kind": {"small": 6, "medium": 4.5, "humanoid": 4}}


def world(positions, kind="small"):
    settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
    settings["spawns"] = [{"id": name, "profile": kind, "position_m": position}
                          for name, position in positions.items()]
    return EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)


class CombatClockTests(unittest.TestCase):
    def test_stop_then_slow_then_recover_to_real_time(self):
        clock = CombatClock()
        self.assertEqual(clock.advance(1 / 60), 1 / 60)
        clock.hold(.1, .3, .3, .1)
        self.assertEqual(clock.advance(.06), 0)
        # 한 갱신이 정지와 슬로에 걸치면 정지가 끝난 뒤의 시간만 느리게 흐른다.
        self.assertAlmostEqual(clock.advance(.06), .02 * .3)
        self.assertAlmostEqual(clock.advance(.18), .18 * .3)
        recovering = [clock.advance(.02) for _ in range(5)]
        self.assertEqual(recovering, sorted(recovering))
        self.assertLess(recovering[-1], .02)
        self.assertEqual(clock.advance(.02), .02)

    def test_new_hold_keeps_the_longer_remainder_and_reset_clears(self):
        clock = CombatClock()
        clock.hold(.2, .5, .5)
        clock.hold(.05, .1, .1)
        self.assertEqual(clock.advance(.19), 0)
        clock.reset()
        self.assertEqual(clock.advance(.19), .19)
        for bad in ((-.1,), (.1, .2, 0), (.1, .1, .5, .2)):
            with self.assertRaises(ValueError):
                clock.hold(*bad)

    def test_feedback_timeline_ends_by_itself(self):
        feedback = CounterFeedback(CounterFeedbackSettings())
        self.assertEqual((feedback.framing, feedback.flash_opacity), (False, 0))
        feedback.start(PLAYER)
        self.assertEqual((feedback.framing, feedback.flash_opacity), (True, .6))
        feedback.update(.1)
        self.assertEqual((feedback.framing, feedback.flash_opacity), (True, 0))
        feedback.update(.4)
        self.assertFalse(feedback.framing)
        with self.assertRaises(ValueError):
            CounterFeedbackSettings(capsule_radius_m=0)


class CounterSweepTests(unittest.TestCase):
    def test_capsule_toward_the_attacker_breaks_only_enemies_inside_it_in_distance_order(self):
        encounter = world({"attacker": [509, 500], "near": [515, 508], "far": [529, 495],
                           "side": [515, 515], "behind": [485, 500], "beyond": [545, 500]})
        encounter.counter_sweep("attacker", PLAYER, **SWEEP)
        self.assertEqual(encounter.counter_events, [("attacker", True)])
        start = {name: encounter.enemies[name].position_m for name in ("near", "far", "side")}
        for _ in range(30):
            encounter.advance(1 / 120, (500, 500), (500, 500))
        self.assertEqual([name for name, broke in encounter.counter_events if broke], ["attacker", "near", "far"])
        self.assertEqual(encounter.broken_ids, {"attacker", "near", "far"})
        for name in ("near", "far"):
            self.assertGreater((encounter.enemies[name].position_m - PLAYER).length,
                               (start[name] - PLAYER).length)

    def test_configured_throw_distance_covers_every_enemy_kind(self):
        # 설정의 표는 기본값을 통째로 바꾸므로 새 적 유형이 빠지면 카운터 성공 순간 KeyError가 난다.
        from ferrial_drive.combat.enemy_encounter import ENEMY_KINDS
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        settings = CounterFeedbackSettings.from_config(config["counter_feedback"])
        self.assertEqual(set(settings.throw_distance_m_by_kind), set(ENEMY_KINDS))

    def test_thrown_enemies_fly_the_configured_distance_away_from_the_player(self):
        encounter = world({"attacker": [509, 500]}, "humanoid")
        encounter.counter_sweep("attacker", PLAYER, **SWEEP)
        for _ in range(60):
            encounter.advance(1 / 120, (500, 500), (500, 500))
        position = encounter.enemies["attacker"].position_m
        self.assertAlmostEqual(position.x, 513, delta=.05)
        self.assertAlmostEqual(position.y, 500, delta=.05)
        self.assertEqual(encounter.enemies["attacker"].phase, "break")

    def test_distant_attacker_is_hit_and_immune_enemy_is_only_pushed(self):
        encounter = world({"attacker": [570, 500], "immune": [512, 500]})
        encounter.break_immune_until["immune"] = 100
        encounter.counter_sweep("attacker", PLAYER, **SWEEP)
        # 시차 0.04초와 밀림 0.35초가 끝난 직후. 그 뒤에는 다시 다가온다.
        for _ in range(47):
            encounter.advance(1 / 120, (500, 500), (500, 500))
        self.assertEqual(dict(encounter.counter_events), {"attacker": True, "immune": False})
        self.assertEqual(encounter.broken_ids, {"attacker"})
        # 충격파가 닿기 전 0.04초 동안 약 1.5m 다가온 뒤 6m 밀린다.
        self.assertAlmostEqual(encounter.enemies["immune"].position_m.x, 512 - 38 * .04 + 6, delta=.15)

    def test_reset_drops_waiting_throws(self):
        encounter = world({"attacker": [509, 500], "near": [520, 500]})
        encounter.counter_sweep("attacker", PLAYER, **SWEEP)
        encounter.reset()
        for _ in range(30):
            encounter.advance(1 / 120, (500, 500), (500, 500))
        self.assertEqual((encounter.counter_events, encounter.broken_ids), ([], set()))


class EffectCostTests(unittest.TestCase):
    """큰 효과를 가로줄·선분 단위로 그리면 한 프레임의 호출이 수천 번이 되므로 호출 수를 묶는다."""

    def test_counter_effects_use_a_few_draws_per_frame(self):
        camera = SimpleNamespace(zoom=1.25, world_to_screen=lambda point: (point[0] + 960, point[1] + 540))
        emitters = {"counter": (lambda fx: fx.emit("counter", Vec2(), Vec2(1, 0)), 30),
                    "landing_dust": (lambda fx: fx.emit("landing_dust", Vec2()), 11),
                    "break": (lambda fx: fx.emit_break(Vec2(), "#FFAA55"), 30),
                    "counter_wave": (lambda fx: fx.emit_counter_wave(Vec2(), Vec2(768, 0), Vec2(0, 180)), 90)}
        for name, (emit, limit) in emitters.items():
            with self.subTest(effect=name):
                effects, renderer = CombatActionEffects(), Mock()
                emit(effects)
                while effects.effects:
                    renderer.reset_mock()
                    effects.draw(renderer, camera)
                    self.assertLessEqual(len(renderer.method_calls), limit)
                    effects.update(1 / 60)
                self.assertFalse(any(call[0] in ("filled_triangle", "ring")
                                     for call in renderer.method_calls))

    def test_effect_shapes_are_white_with_soft_alpha(self):
        for name in SHAPES:
            width, height, rows = shape_rows(name)
            self.assertEqual((len(rows), len(rows[0])), (height, width * 4))
            alpha = rows[height // 2][3::4]
            self.assertEqual(max(alpha), 255)
            self.assertEqual(rows[0][3], 0)
        self.assertEqual(shape_rows("ring")[2][128][128 * 4 + 3], 0)
        self.assertEqual(shape_rows("disc")[2][32][32 * 4 + 3], 255)


class CounterLoopTests(unittest.TestCase):
    def setUp(self):
        self.app = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, enemy_count=2, demo=True, mute=True)
        dummy = patch.dict(os.environ, SDL_VIDEODRIVER="dummy")
        dummy.start()
        self.addCleanup(dummy.stop)
        canvas = PicoCanvas(*self.app.window_size, "카운터 연출 확인")
        canvas.__enter__()
        self.addCleanup(canvas.__exit__, None, None, None)
        self.app.enter()
        self.addCleanup(self.app.exit)
        self.app.hud.scene = "combat"
        self.app.hud.transition.update(1)
        self.app.update(1 / 60)
        self.app.draw()

    def test_hit_stop_freezes_combat_while_screen_feedback_runs(self):
        app = self.app
        app.combat_clock.hold(.1, .2, .3)
        app.counter_feedback.start(Vec2(*app.controller.position_m) + Vec2(10, 0))
        app.camera_impact.trigger("test", (1, 0), amplitude_pixels=40)
        app.action_effects.emit("counter", Vec2(), Vec2(1, 0))
        enemy = next(iter(app.encounter.enemies.values()))
        before = (app.encounter.elapsed_seconds, enemy.position_m, app.swap_actions.cooldown, app.camera.zoom)
        shake = app.camera.feedback_offset_pixels
        for _ in range(4):
            app.update(1 / 60)
        self.assertEqual((app.encounter.elapsed_seconds, enemy.position_m, app.swap_actions.cooldown), before[:3])
        self.assertGreater(app.camera.zoom, before[3])
        self.assertNotEqual(app.camera.feedback_offset_pixels, shake)
        self.assertGreater(app.action_effects.effects[0].elapsed_seconds, .05)
        elapsed = app.encounter.elapsed_seconds
        for _ in range(6):
            app.update(1 / 60)
        # 정지 0.1초 뒤에는 전투가 0.3배로 다시 흐른다.
        self.assertGreater(app.encounter.elapsed_seconds, elapsed)
        self.assertLess(app.encounter.elapsed_seconds - elapsed, 6 / 60 * .5)

    def test_pause_does_not_consume_the_hit_stop_and_reset_clears_it(self):
        app = self.app
        app.combat_clock.hold(.1)
        app.paused = True
        app.update(.1)
        self.assertEqual(app.combat_clock.stop_remaining_seconds, .1)
        app.paused = False
        app.counter_landings = [(10, "x")]
        app.reset()
        self.assertEqual((app.combat_clock.stop_remaining_seconds, app.counter_landings), (0, []))

    def test_landing_adds_dust_and_a_second_shake_for_the_countered_enemy(self):
        app = self.app
        first, second = list(app.encounter.enemies.values())[:2]
        app.action_effects.reset()
        app.camera_impact.reset()
        app.primary_landing_id = first.enemy_id
        app.counter_landings = [(0, first.enemy_id), (0, second.enemy_id), (1000, first.enemy_id)]
        app.land_countered_enemies()
        self.assertEqual([effect.kind for effect in app.action_effects.effects],
                         ["landing_dust", "landing_dust_small"])
        self.assertEqual(app.camera_impact.active_amplitude_pixels, 24)
        self.assertEqual(len(app.counter_landings), 1)


if __name__ == "__main__":
    unittest.main()
