"""Break Assault 피니셔의 타임라인, 휩쓸기 결과, 제압 타이머 정지, 게임 루프 연결을 확인한다."""

from dataclasses import replace
import json
from math import pi
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import numpy as np

from ferrial_drive.combat.assault_camera import AssaultCameraRig
from ferrial_drive.combat.break_assault import (BreakAssaultCast, BreakAssaultSettings, KATANA_MOTION,
                                                SHOTGUN_MOTION)
from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.cinematic_blur import CinematicBlur
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.finisher_effects import FinisherEffects
from ferrial_drive.combat.finisher_impact import FinisherImpact
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.level.combat_stage import CombatStage
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.rendering.pico_finisher_impact import impact_layers, letterbox_vertices
from ferrial_drive.rendering.pico_finisher_slash import ADDITIVE_LAYERS, PicoFinisherSlash
from ferrial_drive.ui.pico_renderer import PicoRenderer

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

    def test_cinematic_blur_follows_camera_work_and_grows_as_the_wave_fades(self):
        blur = CinematicBlur()
        blur.track((0, 0), 1.0, (0, 0), active=True)
        self.assertIsNone(blur.request((640, 360)))
        blur.track((20, 0), 1.1, (0, 0), active=True)
        displacement, amount, center = blur.request((640, 360))
        self.assertTrue(displacement[0] < 0 and amount > .05 and center == (640, 360))
        blur.track((900, 0), 2.0, (0, 0), active=True)
        displacement, amount, _ = blur.request((640, 360))
        self.assertAlmostEqual(-displacement[0], blur.settings.max_length_pixels)
        self.assertAlmostEqual(amount, blur.settings.max_zoom_amount)
        for _ in range(30):
            blur.track((900, 0), 2.0, (0, 0), active=True)
        self.assertIsNone(blur.request((640, 360)))
        # 충격파는 옅어질수록 강해졌다가 사라질 때 풀리고, 중심은 충격파 자리다.
        amounts = [blur.wave_amount(age) for age in (.05, .2, .4, .55, .8, 1.1)]
        self.assertEqual((amounts[0], amounts[-1]), (0, 0))
        self.assertTrue(amounts[1] < amounts[2] < amounts[3] > amounts[4] > 0)
        self.assertEqual(blur.request((640, 360), .55, (100, 200))[2], (100, 200))
        blur.track((900, 0), 2.0, (0, 0), active=False)
        self.assertIsNone(blur.previous)

    def test_the_finisher_slash_renderer_draws_its_own_layers_and_clears_after_expiry(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(512, 512, "피니셔 검광") as canvas:
            renderer = PicoRenderer({}, {})
            draw = PicoFinisherSlash(renderer)
            effects = FinisherEffects()
            view = LookAheadCamera(512, 512)
            try:
                effects.hit((0, 0), (1, 0), (1, 0), source="sword", heavy=True)
                effects.update(.03)
                renderer.clear("#000000")
                self.assertEqual(draw.prepare(view, effects.slashes.items, effects.time_seconds), 1)
                draw.draw_back()
                draw.draw_front()
                self.assertEqual(draw.stats["submits"], len(ADDITIVE_LAYERS))
                effects.update(.7)
                self.assertEqual(draw.prepare(view, effects.slashes.items, effects.time_seconds), 0)
                draw.draw_back()
                draw.draw_front()
                self.assertEqual(draw.stats["submits"], 0)
            finally:
                draw.close()
                renderer.close()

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

    def test_finisher_effects_keep_their_own_counts_apart_from_the_shared_sword_effects(self):
        effects = FinisherEffects({"sparks_per_hit": 1})
        effects.hit((0, 0), (1, 0), (0, 1), source="sword", heavy=True)
        effects.hit((0, 0), (-1, 0), (1, 0), source="sword")
        heavy, normal = effects.slashes.items
        self.assertEqual((len(heavy.streaks), len(heavy.embers), len(heavy.smears)), (96, 240, 3))
        self.assertEqual((len(normal.streaks), len(normal.embers), len(normal.smears)), (30, 60, 2))
        # 검광은 베임선을 따라 이동 방향에 가까운 쪽으로 빠져나간다.
        self.assertAlmostEqual(heavy.smears[0][0], pi / 2, delta=.07)
        self.assertAlmostEqual(abs(normal.smears[0][0]), pi, delta=.07)
        self.assertEqual(len(effects.debris.pieces), 40)
        effects.contact.emit(Vec2(0, 0), Vec2(1, 0), "metal")
        self.assertEqual(len(effects.contact.sparks), 10)
        effects.update(.7)
        self.assertFalse(effects.slashes.items)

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

    def test_walls_stop_the_push_and_the_throw_and_block_an_unreachable_target(self):
        app = self.app
        origin = Vec2(*app.controller.position_m)
        direction = (self.main.position_m - origin).normalized(Vec2(1, 0))
        wall_x = self.main.position_m.x + direction.x * 20
        stop = lambda previous, wanted: (min(wanted[0], wall_x), wanted[1])
        app.stage = Mock(constrain=Mock(side_effect=stop))
        self.assertTrue(app.start_break_assault())
        cast = app.break_assault
        self.assertAlmostEqual(cast.room_m * direction.x, 20, delta=.5)
        cast.throw_from_m = cast.victim_position_at(cast.settings.hits[-1][0])
        cast.elapsed_seconds = cast.settings.duration_seconds
        for position in (cast.victim_position_at(cast.elapsed_seconds), cast.thrown_position()):
            self.assertLessEqual(position.x, wall_x + .05)
        self.setUp()
        app = self.app
        blocked_x = app.controller.position_m[0] + 10
        app.stage = Mock(constrain=Mock(side_effect=lambda previous, wanted: (min(wanted[0], blocked_x), wanted[1])))
        self.assertFalse(app.start_break_assault())
        self.assertIsNone(app.break_assault)

    def test_the_real_tutorial_map_limits_how_far_the_push_path_reaches(self):
        app = self.app
        stage = CombatStage(ROOT / "game/tutorial_map.json", player_radius_m=2.5, textured=False)
        placement = stage.begin_encounter("evaluation")
        start = Vec2(*placement.spawns[0]["position_m"])
        app.stage = stage
        # 평가장 안의 짧은 직선은 그대로 지나고, 맵 끝을 넘는 긴 직선은 벽에서 멈춘다.
        self.assertEqual(app.open_distance_m(start, Vec2(1, 0), 20, 2.5), 20)
        reach = app.open_distance_m(start, Vec2(1, 0), 900, 2.5)
        self.assertTrue(20 <= reach < 900, reach)
        wall = start + Vec2(1, 0) * reach
        self.assertEqual(tuple(round(v, 3) for v in stage.constrain((wall.x, wall.y), (wall.x, wall.y))),
                         (round(wall.x, 3), round(wall.y, 3)))

    def test_the_game_casts_without_debug_controls_but_cannot_force_a_break(self):
        app = self.app
        app.debug_controls = False
        broken = set(app.encounter.broken_ids)
        app.perform_hud_action("practice_break")
        self.assertEqual(set(app.encounter.broken_ids), broken)
        app.perform_hud_action("break_assault")
        self.assertIsNotNone(app.break_assault)

    def test_no_finisher_hit_opens_a_seam(self):
        app = self.app
        self.assertTrue(app.start_break_assault())
        cast = app.break_assault
        for index in range(3):
            self.main.position_m = cast.victim_position_at(cast.settings.hits[index][0])
            app.bind_hud_world()
            app.apply_break_assault_hits(cast, (index,))
        # 피니셔는 전용 검광만 만들고 공용 검 충격파를 쓰지 않는다.
        self.assertEqual(len(app.finisher_effects.slashes.items), 3)
        self.assertFalse(app.hit_shockwaves.sword_bursts.items)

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
