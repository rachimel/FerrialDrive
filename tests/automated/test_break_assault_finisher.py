"""Break Assault 피니셔의 타임라인, 휩쓸기 결과, 제압 타이머 정지, 게임 루프 연결을 확인한다."""

from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.break_assault import (BreakAssaultCast, BreakAssaultSettings, KATANA_MOTION,
                                                SHOTGUN_MOTION)
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.geometry import Vec2

ROOT = Path(__file__).resolve().parents[2]
ENCOUNTER = ROOT / "samples/combat_test_v1_5/encounter.json"
CONFIG = ROOT / "samples/sword_movement/movement_config.json"
SWEEP = {"radius_m": 18, "splash_damage": 120, "cripple_health_ratio": .15}


def settings():
    return BreakAssaultSettings.from_config(json.loads(CONFIG.read_text(encoding="utf-8"))["break_assault"])


def world(positions, kind="humanoid"):
    values = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
    values["spawns"] = [{"id": name, "profile": kind, "position_m": position}
                        for name, position in positions.items()]
    return EnemyEncounter(values, map_size_m=1000, player_radius_m=2.5)


class TimelineTests(unittest.TestCase):
    def test_paired_katana_motion_plays_as_authored_and_shotgun_is_retimed(self):
        config = settings()
        self.assertAlmostEqual(config.duration_seconds, 2.3333)
        for seconds in (0, .25, .9167, 1.5, 2.3333):
            self.assertAlmostEqual(config.motion_seconds(seconds), seconds)
        shotgun = [config.motion_seconds(step / 100, SHOTGUN_MOTION) for step in range(234)]
        self.assertEqual(shotgun, sorted(shotgun))
        self.assertEqual(config.motion_seconds(config.duration_seconds, SHOTGUN_MOTION), 3)
        # 샷건은 기존 3초 동작의 타격 시점을 새 타격 시각에 맞춘다.
        for (cast_time, _), motion_time in zip(config.hits, (.4, .7, .9, 1.534)):
            self.assertAlmostEqual(config.motion_seconds(cast_time, SHOTGUN_MOTION), motion_time)
        cast = BreakAssaultCast(config, "x", SHOTGUN_MOTION, Vec2(), Vec2(1, 0), 1, .3, 5, elapsed_seconds=1.5)
        self.assertAlmostEqual(cast.motion_seconds, 1.534)
        self.assertEqual([config.zoom_at(t) for t in (0, 1.0, 1.5, 2.1)], [1.35, 1.55, 1.68, 1.15])
        self.assertEqual((config.fade_at(.5), config.fade_at(1.5)), (0, 0))
        self.assertGreater(config.fade_at(1.3), .25)

    def test_player_retreats_about_twelve_metres_and_victim_is_held_only_between_hits(self):
        config = settings()
        cast = BreakAssaultCast(config, "x", KATANA_MOTION, Vec2(), Vec2(1, 0), 10, .3, 5)
        retreat = (cast.position_at(config.launch_seconds) - cast.position_at(config.duration_seconds)).length
        self.assertAlmostEqual(retreat, 12, places=6)
        for elapsed, held in ((.1, False), (.25, True), (1.3, True), (1.5, False)):
            cast.elapsed_seconds = elapsed
            self.assertEqual(cast.victim_lift_pixels is not None, held, elapsed)

    def test_invalid_timeline_is_rejected(self):
        config = settings()
        for changes in ({"motion_curve": ((0, 0), (2.3333, 3), (1, 2))}, {"hit_stops_seconds": (.1,)},
                        {"shotgun_motion_curve": ((0, 0), (1, 3))},
                        {"sweep_radius_m": 0}, {"cripple_health_ratio": 1}, {"aftermath_seconds": 1}):
            with self.assertRaises(ValueError):
                replace(config, **changes)


class SweepRuleTests(unittest.TestCase):
    def make(self):
        encounter = world({"main": [520, 500], "broken": [530, 505], "standing": [520, 512],
                           "weak": [525, 495], "outside": [560, 500]})
        for name in ("main", "broken", "outside"):
            encounter.counter_break(name, Vec2(1, 0))
        encounter.enemies["weak"].health = 50
        return encounter

    def test_only_broken_enemies_are_finished_and_others_survive(self):
        results = {name: (outcome, damage) for name, outcome, damage in self.make().finisher_sweep("main", **SWEEP)}
        self.assertEqual(list(results)[0], "main")
        self.assertEqual(results["main"], ("kill", 1200))
        self.assertEqual(results["broken"], ("kill", 1200))
        self.assertEqual(results["standing"], ("splash", 120))
        self.assertEqual(results["weak"], ("splash", 49))
        self.assertNotIn("outside", results)

    def test_cripple_profile_keeps_a_floor_and_dies_when_already_below_it(self):
        encounter = self.make()
        for enemy in encounter.enemies.values():
            enemy.profile = replace(enemy.profile, finisher_result="cripple")
        encounter.enemies["broken"].health = 180
        results = {name: (outcome, damage) for name, outcome, damage in encounter.finisher_sweep("main", **SWEEP)}
        self.assertEqual(results["main"], ("cripple", 1020))
        self.assertEqual(results["broken"], ("kill", 180))
        with self.assertRaises(ValueError):
            replace(encounter.enemies["main"].profile, finisher_result="stun")

    def test_held_break_does_not_expire_and_resumes_after_release(self):
        for count in (1, 10):
            with self.subTest(enemies=count):
                positions = {f"e{index}": [520 + index * 12, 700] for index in range(count)}
                encounter = world(positions)
                for name in positions:
                    encounter.counter_break(name, Vec2(1, 0), .3)
                encounter.hold_breaks(["e0"])
                held = encounter.enemies["e0"]
                for _ in range(120):
                    encounter.advance(1 / 60, (500, 500), (500, 500))
                self.assertEqual(held.phase, "break")
                self.assertAlmostEqual(held.remaining_seconds, .5, delta=.02)
                self.assertGreater(held.break_duration_seconds - held.remaining_seconds, 1.9)
                if count > 1:
                    self.assertNotEqual(encounter.enemies["e1"].phase, "break")
                encounter.release_held_breaks()
                for _ in range(40):
                    encounter.advance(1 / 60, (500, 500), (500, 500))
                self.assertNotEqual(held.phase, "break")


class FinisherLoopTests(unittest.TestCase):
    def setUp(self):
        self.app = app = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, enemy_count=4, demo=True, mute=True)
        hud_config = ROOT / "samples/ui_unit_test_v2"
        app.hud = app.hud_type(hud_config / "ui_config.json", hud_config / "hud_sample.json")
        app.break_assault_settings = settings()
        app.player_mesh = Mock()
        app.controller.health = Mock(current=1000)
        player = Vec2(*app.controller.position_m)
        self.main, self.broken, self.standing, self.blocker = list(app.encounter.enemies.values())[:4]
        for enemy, offset in ((self.main, (30, 0)), (self.broken, (36, 8)), (self.standing, (34, -10)),
                              (self.blocker, (15, 1))):
            enemy.position_m = player + Vec2(*offset)
        for enemy in (self.main, self.broken):
            app.encounter.counter_break(enemy.enemy_id, Vec2(1, 0))
            enemy.knockback_remaining_seconds = 0
        app.nearest_assault_target = Mock(return_value=self.main)
        app.bind_hud_world()
        app.hud.resolve_enemy_damage = app.encounter.damage_enemy
        app.weapon_animation.kind = app.weapon_animation.target_kind = "melee"

    def test_start_shoves_the_path_holds_breaks_and_makes_the_player_invulnerable(self):
        app = self.app
        self.assertTrue(app.start_break_assault())
        self.assertGreater(self.blocker.knockback_remaining_seconds, 0)
        self.assertEqual(set(app.encounter._held_breaks), {self.main.enemy_id, self.broken.enemy_id})
        health = app.hud.state.hud.player_health.current
        app.apply_player_damage(300, (1, 0))
        self.assertEqual(app.hud.state.hud.player_health.current, health)

    def test_weak_hits_never_kill_and_the_final_hit_resolves_the_sweep(self):
        app = self.app
        self.assertTrue(app.start_break_assault())
        cast = app.break_assault
        app.hud.damage_target(self.main.enemy_id, self.main.health - 40)
        app.sync_encounter_health()
        cast.elapsed_seconds = 1.0
        # 약타는 접촉 거리에 설정한 틈을 둔 위치에서 닿는다.
        self.main.position_m = cast.position_at(.58) + cast.direction * (
            cast.contact_radius_m + cast.settings.weak_contact_gap_m)
        app.bind_hud_world()
        app.apply_break_assault_hits(cast, (0, 1, 2))
        app.sync_encounter_health()
        self.assertEqual(self.main.health, 1)
        self.assertGreater(app.combat_clock.stop_remaining_seconds, 0)
        app.combat_clock.reset()
        self.main.position_m = cast.position_at(cast.settings.hits[-1][0]) + cast.direction * 4
        self.broken.position_m = self.main.position_m + Vec2(5, 6)
        self.standing.position_m = self.main.position_m + Vec2(-3, -9)
        app.bind_hud_world()
        standing_health = self.standing.health
        app.apply_break_assault_hits(cast, (3,))
        app.sync_encounter_health()
        self.assertEqual((self.main.health, self.broken.health, self.standing.health),
                         (0, 0, standing_health - 120))
        self.assertAlmostEqual(app.combat_clock.stop_remaining_seconds, .16)
        self.assertEqual(app.encounter._held_breaks, {})
        kinds = {effect.kind for effect in app.action_effects.effects}
        self.assertTrue({"finisher_sweep", "debris"} <= kinds)
        self.assertNotIn("counter", kinds)
        self.assertGreater(self.main.knockback_remaining_seconds, 0)
        cast.elapsed_seconds = 2.05
        app.finish_assault_effects(cast)
        app.finish_assault_effects(cast)
        self.assertEqual(sum(effect.kind == "landing_dust" for effect in app.action_effects.effects), 1)


if __name__ == "__main__":
    unittest.main()
