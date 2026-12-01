"""Break Assault 피니셔의 타임라인, 휩쓸기 결과, 제압 타이머 정지, 게임 루프 연결을 확인한다."""

from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

import numpy as np

from ferrial_drive.combat.assault_camera import AssaultCameraRig
from ferrial_drive.combat.break_assault import (BreakAssaultCast, BreakAssaultSettings, KATANA_MOTION,
                                                SHOTGUN_MOTION)
from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.finisher_impact import FinisherImpact
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.sword_burst import SwordBursts
from ferrial_drive.rendering.pico_finisher_impact import impact_layers, letterbox_vertices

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
        self.assertAlmostEqual(config.duration_seconds, 2.75)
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
        self.assertEqual((config.fade_at(.5), config.fade_at(1.5)), (0, 0))
        self.assertGreater(config.fade_at(1.3), .25)

    def test_player_retreats_about_fifteen_metres_and_victim_is_held_only_between_hits(self):
        config = settings()
        cast = BreakAssaultCast(config, "x", KATANA_MOTION, Vec2(), Vec2(1, 0), 10, .3, 5)
        retreat = (cast.position_at(config.launch_seconds) - cast.position_at(config.duration_seconds)).length
        self.assertAlmostEqual(retreat, 15, places=6)
        for elapsed, held in ((.1, False), (.25, True), (1.3, True), (1.5, False)):
            cast.elapsed_seconds = elapsed
            self.assertEqual(cast.victim_lift_pixels is not None, held, elapsed)

    def test_push_keeps_the_authored_contact_spacing_at_every_hit(self):
        config = settings()
        cast = BreakAssaultCast(config, "x", KATANA_MOTION, Vec2(), Vec2(1, 0), 10, .3, 5,
                                target_start_m=Vec2(15.3, 0))
        for index, (time, _) in enumerate(config.hits):
            spacing = (cast.victim_position_at(time) - cast.position_at(time)).length
            # 앞의 두 타는 접촉 거리에 틈을 두고, 뒤의 두 타는 남은 틈을 파고든다.
            self.assertAlmostEqual(spacing, 5.3 if index < 2 else 5, places=6, msg=index)
        # 타격 사이에는 대상이 먼저 밀려나 간격이 벌어졌다가 다시 붙는다.
        self.assertGreater((cast.victim_position_at(.4) - cast.position_at(.4)).length, 8)
        self.assertAlmostEqual(cast.victim_position_at(2.3).x - 15.3, 34)
        cast.push_scale = .5
        self.assertAlmostEqual(cast.victim_position_at(2.3).x - 15.3, 17)
        self.assertAlmostEqual((cast.victim_position_at(1.5) - cast.position_at(1.5)).length, 5, places=6)

    def test_chase_cannot_pass_the_target_or_miss_a_hit(self):
        config = settings()
        for follow in (((0, 0), (.3, 9), (2.3333, 34)), ((0, 0), (2.3333, 34))):
            with self.subTest(follow=follow), self.assertRaises(ValueError):
                replace(config, follow_push_m=follow)

    def test_camera_follows_its_shots_and_closes_the_letterbox_at_the_ends(self):
        camera = settings().camera
        for row in camera.shots:
            self.assertAlmostEqual(camera.shot_at(row[0]).zoom, row[1])
        self.assertEqual(camera.letterbox_at(0, 2.75), 0)
        self.assertAlmostEqual(camera.letterbox_at(1, 2.75), camera.letterbox_ratio)
        self.assertAlmostEqual(camera.letterbox_at(2.75, 2.75), 0)
        rig = AssaultCameraRig(camera, 1.0)
        self.assertAlmostEqual(rig.zoom_at(0), 1.0)
        rig.punch(3)
        punched = rig.zoom_at(1.5)
        rig.advance(1)
        self.assertGreater(punched, rig.zoom_at(1.5) * 1.4)
        rig.kick((1, 0), 100)
        self.assertAlmostEqual(rig.offset_pixels(.2)[0], 100)
        rig.advance(camera.final_kick_seconds * .15)
        # elastic은 반대쪽으로 넘어갔다가 제자리로 돌아온다.
        self.assertLess(rig.offset_pixels(.2)[0], 0)
        rig.advance(1)
        self.assertEqual(rig.offset_pixels(.2), (0, 0))
        self.assertEqual(rig.rumble_offset(.2), (0, 0))
        self.assertNotEqual(rig.rumble_offset(1.1), (0, 0))

    def test_letterbox_is_translucent_and_fades_out_toward_the_screen_centre(self):
        vertices = letterbox_vertices((1280, 720), 108, .7, .2)
        top = vertices[vertices["y"] < 360]
        self.assertEqual((int(top["alpha"].max()), int(top["alpha"][top["y"] == top["y"].max()].max())), (178, 0))
        self.assertEqual((float(vertices["y"].min()), float(vertices["y"].max())), (0, 720))
        self.assertAlmostEqual(float(top["y"].max()), 108, places=4)

    def test_final_impact_builds_finite_vertices_and_expires(self):
        impact = FinisherImpact()
        view = LookAheadCamera(1280, 720)
        self.assertEqual(impact_layers(view, impact), [])
        impact.trigger((20, -40), (0, 0), (460, 230), .1)
        for step in (0, .1, .25, .1):
            impact.update(step)
            layers = impact_layers(view, impact)
            for layer in layers:
                self.assertEqual(len(layer) % 3, 0)
                self.assertTrue(np.isfinite(layer["x"]).all() and np.isfinite(layer["y"]).all())
            self.assertTrue(layers)
        impact.update(1)
        self.assertFalse(impact.active)

    def test_only_a_requested_sweep_drops_the_seam_and_the_perpendicular_burst(self):
        bursts = SwordBursts()
        bursts.spawn((0, 0), 0, 0, 1, True, 0)
        bursts.spawn((0, 0), 0, 0, 1, True, 0, sweep=True)
        usual, sweep = bursts.items
        self.assertGreater(usual.strength.seam_scale, 0)
        self.assertTrue(usual.lances and usual.lines and usual.seam_sparks)
        self.assertEqual((sweep.strength.seam_scale, sweep.lances, sweep.lines, sweep.seam_sparks), (0, (), (), ()))
        self.assertEqual(len(sweep.smears), 3)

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
        for enemy, offset in ((self.main, (30, 0)), (self.broken, (62, 8)), (self.standing, (34, -10)),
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

    def test_casting_with_the_gun_out_equips_the_sword_without_a_swap_action(self):
        for switching in (False, True):
            with self.subTest(switching=switching):
                self.setUp()
                app = self.app
                app.hud.set_hud(active_weapon_kind="ranged")
                app.weapon_animation.kind = app.weapon_animation.target_kind = "ranged"
                if switching:
                    app.weapon_animation.request("melee")
                self.assertTrue(app.start_break_assault())
                self.assertEqual((app.break_assault.motion, app.weapon_animation.kind, app.weapon_animation.switching,
                                  app.hud.state.hud.active_weapon_kind), (KATANA_MOTION, "melee", False, "melee"))
                if app.swap_actions:
                    self.assertFalse(app.swap_actions.pending_counter or app.swap_actions.pending_missile)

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
        self.assertAlmostEqual(app.combat_clock.stop_remaining_seconds, .22)
        self.assertEqual(app.encounter._held_breaks, {})
        kinds = {effect.kind for effect in app.action_effects.effects}
        self.assertIn("debris", kinds)
        self.assertTrue(app.finisher_impact.active)
        self.assertNotIn("counter", kinds)
        start = self.main.position_m
        self.assertEqual(cast.throw_from_m, start)
        cast.elapsed_seconds = cast.settings.hits[-1][0] + cast.settings.primary_throw_seconds
        app.carry_assault_target(cast, cast.elapsed_seconds - 1 / 60)
        self.assertAlmostEqual((self.main.position_m - start).length, cast.settings.primary_throw_m * cast.push_scale,
                               places=3)
        cast.elapsed_seconds = 2.2
        dust = lambda: sum(effect.kind == "landing_dust" for effect in app.action_effects.effects)
        before = dust()
        app.finish_assault_effects(cast)
        app.finish_assault_effects(cast)
        self.assertEqual(dust() - before, 1)


if __name__ == "__main__":
    unittest.main()
