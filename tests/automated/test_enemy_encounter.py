"""다수 적 교전의 공격 방향·회피·사망·승패와 기존 HUD 연결을 확인한다."""

import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.combat.enemy_encounter import EnemyEncounter, EnemyHit, EnemyProjectile
from tests.automated.legacy_enemy_encounter import LegacyEnemyEncounter
from ferrial_drive.combat.enemy_sprites import EnemySprite
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.encounter_view import EncounterView, use_shared_frame
from ferrial_drive.combat.training_ground import GroundProjection
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.break_feedback import BreakFeedback
from Tools.unit_test_runner.entrypoints import inspect_entrypoint

ROOT = Path(__file__).resolve().parents[2]
ENCOUNTER = ROOT / "samples/combat_test_v1_5/encounter.json"
CONFIG = ROOT / "samples/sword_movement/movement_config.json"


def world(kind="small", position=(510, 500), cls=EnemyEncounter):
    settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
    settings["spawns"] = [{"id": "test", "profile": kind, "position_m": position}]
    return cls(settings, map_size_m=1000, player_radius_m=2.5)


class EnemyRulesTests(unittest.TestCase):
    def test_cleared_running_encounter_skips_empty_substeps(self):
        encounter = world()
        enemy = encounter.enemies["test"]
        enemy.health = 0
        enemy.death_remaining_seconds = 0
        enemy.knockback_remaining_seconds = 0
        with patch.object(encounter, "_advance_enemies", side_effect=AssertionError("빈 적 서브스텝")):
            self.assertEqual(encounter.advance(.04, (500, 500), (501, 500)), ())
        self.assertAlmostEqual(encounter.elapsed_seconds, .04)

    def test_projectile_batch_matches_scalar_after_swap_removal(self):
        scalar, native = world(cls=LegacyEnemyEncounter), world()
        self.assertIsNone(scalar.movement_batch)
        for step in range(6):
            for encounter in (scalar, native):
                for name, x, y, remaining in (("expire", 5, 5, .1), ("hit", 499, 500, 100),
                                               ("fly", 400, 501, 300), ("edge", 999, 80, 80)):
                    origin = Vec2(x, y)
                    encounter.projectiles.append(EnemyProjectile(name + str(step), origin, origin,
                                                                 Vec2(1, 0), remaining, 120, 17))
                encounter._advance_projectiles(.05, Vec2(500, 498), Vec2(500, 502))
            self.assertEqual(scalar.hit_events, native.hit_events)
            self.assertEqual(list(scalar.projectiles), list(native.projectiles))

    def test_advance_limit_stops_before_first_enemy_in_lane_for_scalar_and_batch(self):
        worlds = [world("humanoid", (520, 500), cls) for cls in (LegacyEnemyEncounter, EnemyEncounter)]
        enemy = worlds[0].enemies["test"]
        contact = 2.5 + enemy.profile.radius_m + 1
        lane = enemy.profile.radius_m + 2.5
        cases = ((Vec2(500, 500), Vec2(1, 0), 20 - contact),
                 (Vec2(500, 500 + lane - .01), Vec2(1, 0), 20 - contact),
                 (Vec2(500, 500 + lane + .01), Vec2(1, 0), float("inf")),
                 (Vec2(518, 500), Vec2(1, 0), 0),
                 (Vec2(521, 500), Vec2(1, 0), float("inf")),
                 (Vec2(500, 500), Vec2(-1, 0), float("inf")))
        for encounter in worlds:
            for origin, direction, expected in cases:
                with self.subTest(batch=encounter.movement_batch is not None, origin=origin, direction=direction):
                    self.assertAlmostEqual(encounter.advance_limit_m(
                        origin, direction, lane_margin_m=2.5, stop_gap_m=1), expected)
        for encounter in worlds:
            encounter.enemies["test"].health = 0
            self.assertEqual(encounter.advance_limit_m(
                Vec2(500, 500), Vec2(1, 0), lane_margin_m=2.5, stop_gap_m=1), float("inf"))

    def test_shielded_enemy_ignores_damage_and_break_charge_but_can_be_countered(self):
        encounter = world("humanoid")
        enemy = encounter.enemies["test"]
        full = enemy.health
        encounter.set_shielded("test", True)
        self.assertEqual(encounter.damage_enemy("test", 50), (full, full))
        self.assertEqual(encounter.damage_enemy("test", 0), (full, full))
        self.assertEqual((enemy.health, encounter.shield_blocks, encounter.changed_health_ids), (full, 1, set()))
        self.assertFalse(encounter.add_break_impact("test", encounter.break_settings.capacity))
        self.assertEqual(encounter.break_ratio("test"), 0)
        # 카운터 제압은 보호와 상관없이 걸린다.
        self.assertTrue(encounter.counter_break("test", Vec2(1, 0)))
        self.assertEqual(enemy.phase, "break")
        encounter.set_shielded("test", False)
        self.assertEqual(encounter.damage_enemy("test", 50), (full, full - 50))
        encounter.set_shielded("later", True)  # 아직 투입하지 않은 적도 미리 보호할 수 있다.
        encounter.reset()
        self.assertEqual((encounter.shielded_ids, encounter.shield_blocks), (set(), 0))

    def test_alive_break_uses_its_own_motion_and_death_keeps_the_original(self):
        encounter = world("humanoid")
        enemy = encounter.enemies["test"]
        encounter.counter_break("test", Vec2(1, 0), .7)
        self.assertTrue(enemy.alive)
        enemy.remaining_seconds = .175
        sprite = EnemySprite(None, 1, 18, (5, 7), {}, {"break": 12, "knockdown": 8},
                            break_action_motion="knockdown")
        motion, direction, seconds = sprite.playback(enemy)
        self.assertEqual((motion, direction), ("knockdown", "w"))
        self.assertAlmostEqual(seconds, .525)
        enemy.health, enemy.death_remaining_seconds = 0, .25
        self.assertEqual(sprite.playback(enemy), ("break", "w", .75))

    def test_reaction_only_keeps_break_time_for_single_and_batched_enemies(self):
        for count in (1, 8):
            with self.subTest(count=count):
                settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
                settings["spawns"] = [{"id": str(i), "profile": "humanoid", "position_m": (510, 500 + i * 8)}
                                      for i in range(count)]
                encounter = EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)
                encounter.counter_break("0", Vec2(1, 0), .7)
                enemy = encounter.enemies["0"]
                encounter.advance_reactions(.2)
                self.assertEqual((enemy.phase, enemy.remaining_seconds), ("break", .7))
                encounter.advance(.1, (500, 500), (500, 500))
                self.assertEqual(enemy.phase, "break")
                self.assertAlmostEqual(enemy.remaining_seconds, .6)

    def test_break_keeps_partial_charge_then_drains_for_three_seconds(self):
        encounter = world("humanoid")
        player = (480, 500)
        enemy = encounter.enemies["test"]
        self.assertFalse(encounter.add_break_impact("test", 56))
        self.assertAlmostEqual(encounter.break_ratio("test"), .56)
        encounter.advance(2, player, player)
        self.assertAlmostEqual(encounter.break_ratio("test"), .56)
        self.assertTrue(encounter.add_break_impact("test", 44))
        self.assertEqual(encounter.break_ratio("test"), 1)
        self.assertEqual(enemy.phase, "break")
        before = enemy.position_m
        encounter.advance(2, player, player)
        self.assertEqual(enemy.position_m, before)
        self.assertAlmostEqual(encounter.break_ratio("test"), 1 / 3)
        self.assertFalse(encounter.add_break_impact("test", 100))
        self.assertFalse(encounter.counter_break("test", Vec2(1, 0)))
        self.assertAlmostEqual(enemy.remaining_seconds, 1)
        encounter.advance(1, player, player)
        self.assertEqual(enemy.phase, "move")
        self.assertEqual(encounter.break_ratio("test"), 0)
        self.assertFalse(encounter.add_break_impact("test", 100))
        encounter.advance(1, player, player)
        self.assertTrue(encounter.counter_break("test", Vec2(1, 0)))
        self.assertEqual(enemy.remaining_seconds, 3)
        self.assertEqual(encounter.break_ratio("test"), 1)

    def test_lethal_hit_clears_break_and_broken_pose_holds_last_frame(self):
        encounter = world("humanoid")
        enemy = encounter.enemies["test"]
        encounter.add_break_impact("test", 100)
        enemy.remaining_seconds = 1.5
        sprite = EnemySprite(None, 1, 18, (5, 7), {}, {"break": 12, "knockdown": 8},
                            break_action_motion="knockdown")
        self.assertAlmostEqual(sprite.playback(enemy)[-1], 8 / 12)
        encounter.damage_enemy("test", enemy.health)
        self.assertEqual(encounter.break_ratio("test"), 0)
        self.assertFalse(encounter.add_break_impact("test", 100))

    def test_break_display_animates_fill_and_follows_the_remaining_time(self):
        feedback = BreakFeedback()
        body = Rect(10, 20, 52, 52)
        feedback.update("test", body, .5, False, .11, {})
        self.assertGreater(feedback.animation.value, 0)
        self.assertLess(feedback.animation.value, .5)
        feedback.update("test", body, 1, True, .7, {})
        self.assertEqual(feedback.animation.value, 1)
        self.assertEqual(feedback.marker.visuals[0].body, body)
        self.assertEqual(feedback.marker.visuals[0].label_progress, 1)
        feedback.update("test", body, .5, True, .01, {})
        self.assertEqual(feedback.animation.value, .5)
        feedback.update("test", body, .0625, True, .01, {})
        self.assertEqual(feedback.opacity, .5)
        feedback.update("test", body, 0, False, .01, {})
        self.assertIsNone(feedback.marker)
        self.assertEqual(feedback.animation.value, 0)
        self.assertEqual(feedback.opacity, 0)

    def test_view_culling_preserves_edges_shake_and_dying_enemies(self):
        camera = LookAheadCamera(640, 480)
        projection = GroundProjection(25.6, .3209)
        with patch("ferrial_drive.combat.encounter_view.PrimitiveBatch"):
            view = EncounterView(None, camera, projection)
        camera.reset(projection.project((497, 508)))
        camera.update(camera.position, None, .4, target_zoom=.7)
        camera.feedback_offset_pixels = (-13, 9)
        enemies = []
        for x, y, alive, death in ((840, 680, True, 0), (-200, -200, True, 0),
                (200, 100, False, .1), (220, 110, False, 0), (840.01, 200, True, 0),
                (-200.01, -100, True, 0), (10000, 9000, True, 0)):
            position = Vec2(*projection.unproject(camera.screen_to_world((x, y))))
            enemies.append(SimpleNamespace(position_m=position, alive=alive, death_remaining_seconds=death))
        expected = []
        for enemy in enemies:
            x, foot = view.point(enemy.position_m)
            if (enemy.alive or enemy.death_remaining_seconds > 0) and -200 <= x <= 840 and -200 <= foot <= 680:
                expected.append((enemy, x, foot))
        with patch.object(view, "point", wraps=view.point) as project:
            self.assertEqual(list(view.visible_enemies(enemies, (640, 480))), expected)
        self.assertNotIn(enemies[-1].position_m, [call.args[0] for call in project.call_args_list])

    def test_crowd_uses_requested_formation_across_reset(self):
        for count in (900, 1000):
            with self.subTest(count=count):
                app = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, demo=True, mute=True,
                                           enemy_count=count, enemy_spacing_m=24)
                enemies = app.encounter.enemies
                self.assertEqual(len(enemies), count)
                self.assertEqual(enemies["crowd0001"].position_m.x - enemies["crowd0000"].position_m.x, 24)
                self.assertEqual(enemies["crowd0030"].profile, enemies["crowd0000"].profile)
                positions = [enemy.position_m for enemy in enemies.values()]
                app.encounter.reset()
                self.assertEqual([enemy.position_m for enemy in app.encounter.enemies.values()], positions)
        default = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, demo=True, mute=True)
        self.assertEqual(len(default.encounter.enemies), 30)
        self.assertIn("S1", default.encounter.enemies)

    def test_invalid_crowd_rejected_before_start(self):
        for count, spacing in ((0, 12), (900, 0), (900, float("nan")), (1000, 1000)):
            with self.subTest(count=count, spacing=spacing), self.assertRaises(ValueError):
                EncounterApplication(CONFIG, encounter_path=ENCOUNTER, demo=True, mute=True,
                                     enemy_count=count, enemy_spacing_m=spacing)

    def test_shared_frame_distance_and_lock(self):
        enemy = world(position=(516, 500)).enemies["test"]
        self.assertFalse(use_shared_frame(enemy, (500, 500), None, 16))
        enemy.position_m = Vec2(516, 501)
        self.assertTrue(use_shared_frame(enemy, (500, 500), None, 16))
        self.assertFalse(use_shared_frame(enemy, (500, 500), "test", 16))
        self.assertFalse(use_shared_frame(enemy, (500, 500), None, None))
        self.assertTrue(use_shared_frame(enemy, (500, 500), None, 0))
        self.assertFalse(use_shared_frame(enemy, (500, 500), "test", 0))

    def test_configured_attack_motion_uses_its_own_phase_frames(self):
        enemy = world("humanoid").enemies["test"]
        counts = dict(move=12, attack=12, hit=4, **{"break": 12}, rifle=18)
        resource = SimpleNamespace(data={"sample_fps": 24, "motions": dict.fromkeys(counts, tuple("01234567"))})
        sprite = EnemySprite(resource, 1, 16, (4, 8), {}, counts, {"ranged": {"motion": "rifle", "attack_frames": [6, 14]}})
        sprite.validate()
        enemy.phase, enemy.remaining_seconds = "active", enemy.profile.active_seconds
        for kind, expected in (("melee", ("attack", 4)), ("ranged", ("rifle", 6))):
            enemy.attack_kind = kind
            motion, _, seconds = sprite.playback(enemy)
            self.assertEqual((motion, seconds * 12), expected)
        sprite.attack_motions["ranged"]["attack_frames"] = [14, 19]
        with self.assertRaises(ValueError):
            sprite.validate()

    def test_gun_knockback_is_weak_and_frame_rate_independent(self):
        for kind, distance in (("small", .3), ("medium", .14), ("humanoid", .07)):
            for fps in (30, 60, 144):
                encounter = world(kind, (500, 500))
                enemy = encounter.enemies['test']
                enemy.phase, enemy.remaining_seconds = 'windup', .5
                encounter.knock_back('test', Vec2(3, 4), source='gun')
                for _ in range(fps):
                    encounter.advance_reactions(1 / fps)
                self.assertAlmostEqual(enemy.position_m.x, 500 + distance * .6)
                self.assertAlmostEqual(enemy.position_m.y, 500 + distance * .8)
                self.assertEqual(enemy.phase, 'windup')
                self.assertEqual(enemy.remaining_seconds, .5)
                self.assertEqual(enemy.knockback_remaining_seconds, 0)

    def test_continuous_gun_hits_do_not_cancel_enemy_attack(self):
        encounter = world('medium', (530, 500))
        for _ in range(30):
            encounter.knock_back('test', Vec2(1, 0), source='gun')
            encounter.advance(.03, (500, 500), (500, 500))
        self.assertGreater(encounter.shots_fired, 0)
        self.assertFalse(encounter.enemies['test'].knockback_interrupts)

    def test_gun_push_does_not_stack_velocity_or_overwrite_sword_reaction(self):
        encounter = world()
        enemy = encounter.enemies['test']
        encounter.knock_back('test', Vec2(1, 0), source='gun')
        velocity = enemy.knockback_velocity_mps
        for _ in range(10):
            encounter.knock_back('test', Vec2(1, 0), source='gun')
        self.assertEqual(enemy.knockback_velocity_mps, velocity)
        encounter.knock_back('test', Vec2(0, 1))
        encounter.advance_reactions(.02)
        reaction = enemy.knockback_velocity_mps, enemy.knockback_remaining_seconds
        encounter.knock_back('test', Vec2(1, 0), source='gun')
        self.assertEqual((enemy.knockback_velocity_mps, enemy.knockback_remaining_seconds), reaction)
        self.assertTrue(enemy.knockback_interrupts)

    def test_knockback_distance_matches_weight_and_frame_rate(self):
        for kind, distance in (("small", 3), ("medium", 1.4), ("humanoid", .7)):
            for fps in (30, 60, 144):
                encounter = world(kind, (500, 500))
                encounter.knock_back("test", Vec2(3, 4))
                remaining = encounter.knockback_seconds
                while remaining > 1e-9:
                    seconds = min(remaining, 1 / fps)
                    encounter.advance_reactions(seconds)
                    remaining -= seconds
                enemy = encounter.enemies["test"]
                self.assertAlmostEqual(enemy.position_m.x, 500 + distance * .6)
                self.assertAlmostEqual(enemy.position_m.y, 500 + distance * .8)
                self.assertEqual(enemy.knockback_remaining_seconds, 0)

    def test_knockback_interrupts_windup_and_lethal_motion_survives_victory(self):
        encounter = world("medium", (510, 500))
        encounter.advance(.1, (500, 500), (500, 500))
        encounter.knock_back("test", Vec2(1, 0))
        encounter.advance(.1, (500, 500), (500, 500))
        self.assertEqual(encounter.shots_fired, 0)
        enemy = encounter.enemies["test"]
        encounter.sync_health({"test": 0}, 100)
        self.assertEqual(encounter.result, "victory")
        before = enemy.position_m
        encounter.advance_reactions(.01)
        self.assertGreater(enemy.position_m.x, before.x)
        self.assertGreater(enemy.death_remaining_seconds, 0)
        encounter.advance_reactions(.3)
        self.assertEqual(enemy.death_remaining_seconds, 0)
        self.assertEqual(encounter.shots_fired, 0)
        encounter.reset()
        self.assertEqual(encounter.enemies["test"].knockback_remaining_seconds, 0)

    def test_knockback_stops_at_arena_boundary(self):
        radius = json.loads(ENCOUNTER.read_text(encoding="utf-8"))["profiles"]["small"]["radius_m"]
        encounter = world(position=(999.5 - radius, 500))
        encounter.knock_back("test", Vec2(1, 0))
        encounter.advance_reactions(.12)
        self.assertAlmostEqual(encounter.enemies["test"].position_m.x, 1000 - radius)

    def test_sprite_death_plays_once_even_without_knockback(self):
        encounter = world()
        encounter.sprite_death_seconds["small"] = 1.0
        enemy = encounter.enemies["test"]
        encounter.sync_health({"test": 0}, 100)
        self.assertEqual(enemy.death_remaining_seconds, 1.0)
        encounter.advance_reactions(.4)
        encounter.sync_health({"test": 0}, 100)
        self.assertAlmostEqual(enemy.death_remaining_seconds, .6)
        encounter.advance_reactions(1.0)
        self.assertEqual(enemy.death_remaining_seconds, 0)

    def test_damage_without_hud_clamps_and_does_not_repeat_death(self):
        encounter = world()
        enemy = encounter.enemies["test"]
        encounter.knock_back("test", Vec2(1, 0))
        maximum = enemy.health
        with self.assertRaises(ValueError):
            encounter.damage_enemy("test", -1)
        self.assertEqual(encounter.damage_enemy("test", 1), (maximum, maximum - 1))
        self.assertEqual(encounter.damage_enemy("test", maximum), (maximum - 1, 0))
        elapsed = encounter.death_seconds / 2
        encounter.advance_reactions(elapsed)
        self.assertEqual(encounter.damage_enemy("test", 1), (0, 0))
        self.assertAlmostEqual(enemy.death_remaining_seconds, encounter.death_seconds - elapsed)
        self.assertEqual(encounter.result, "victory")

    def test_ultimate_holds_defeat_until_finisher_ends(self):
        encounter = world()
        enemy = encounter.enemies["test"]
        maximum = enemy.health
        self.assertEqual(encounter.damage_enemy("test", 1, defer_defeat=True), (maximum, maximum - 1))
        self.assertFalse(enemy.defeat_deferred)
        self.assertEqual(encounter.damage_enemy("test", maximum, defer_defeat=True), (maximum - 1, 0))
        self.assertTrue(enemy.alive)
        self.assertEqual(encounter.damage_enemy("test", 1, defer_defeat=True), (0, 0))
        encounter.advance(.5, (500, 500), (500, 500))
        self.assertEqual(encounter.result, "running")
        self.assertTrue(enemy.alive)
        encounter.resolve_deferred_defeats(("test",))
        self.assertFalse(enemy.alive)
        self.assertEqual(encounter.result, "victory")

    def test_small_closes_distance_and_hits_once_per_attack(self):
        encounter = world(position=(520, 500))
        encounter.advance(.2, (500, 500), (500, 500))
        self.assertLess(encounter.enemies["test"].position_m.x, 520)
        encounter.advance(.82, (500, 500), (500, 500))
        self.assertEqual(encounter.hits, [("test", 35)])
        hit, = encounter.hit_events
        self.assertEqual((hit.attacker_id, hit.attack_kind, hit.damage), ("test", "melee", 35))
        self.assertEqual(hit.direction, encounter.enemies["test"].facing)

    def test_windup_keeps_direction_and_sideways_dodge_avoids_melee(self):
        encounter = world(position=(507, 500))
        encounter.advance(.1, (500, 500), (500, 500))
        facing = encounter.enemies["test"].facing
        encounter.advance(.4, (500, 500), (507, 520))
        self.assertEqual(encounter.enemies["test"].facing, facing)
        self.assertEqual(encounter.hits, [])
        # 타격 구간이 지날 때까지 진행해도 옆으로 피한 위치는 맞지 않는다.
        encounter.advance(.4, (507, 520), (507, 520))
        self.assertEqual(encounter.enemies["test"].phase, "recovery")
        self.assertEqual(encounter.hits, [])

    def test_medium_stays_ranged_even_when_close_and_retreats(self):
        encounter = world("medium", (510, 500))
        encounter.advance(.65, (500, 500), (500, 500))
        enemy = encounter.enemies["test"]
        self.assertEqual(enemy.attack_kind, "ranged")
        self.assertEqual(encounter.shots_fired, 1)
        encounter.advance(.2, (500, 500), (500, 500))
        self.assertGreater(enemy.position_m.x, 510)

    def test_sprite_plays_backward_walk_during_ranged_repositioning(self):
        encounter = world("medium", (510, 500))
        enemy = encounter.enemies["test"]
        sprite = EnemySprite(SimpleNamespace(data={"sample_fps": 24}), 1, 16, (7, 9), {},
                            {"move": 12, "attack": 12, "hit": 4, "break": 12})
        encounter.advance(.65, (500, 500), (500, 500))
        self.assertEqual(sprite.frame(enemy)[0], "attack/w")
        encounter.advance(.18, (500, 500), (500, 500))
        self.assertEqual(enemy.phase, "recovery")
        self.assertGreater(enemy.locomotion_step_m.x, 0)
        self.assertEqual(sprite.frame(enemy)[0], "move/w")
        frame = sprite.frame(enemy)[1]
        encounter.advance(.07, (500, 500), (500, 500))
        self.assertLess(sprite.frame(enemy)[1], frame)
        distance = enemy.locomotion_m
        encounter.knock_back("test", Vec2(1, 0))
        encounter.advance_reactions(.05)
        self.assertEqual(enemy.locomotion_m, distance)
        self.assertEqual(sprite.frame(enemy)[0], "hit/w")

    def test_humanoid_chooses_both_weapons_by_distance(self):
        for distance, kind in ((10, "melee"), (40, "ranged")):
            encounter = world("humanoid", (500 + distance, 500))
            encounter.advance(.01, (500, 500), (500, 500))
            self.assertEqual(encounter.enemies["test"].attack_kind, kind)

    def test_projectile_sweeps_against_moving_player_and_expires(self):
        encounter = world(position=(800, 800))
        encounter.projectiles = [EnemyProjectile("test", Vec2(490, 500), Vec2(490, 500), Vec2(1, 0), 100, 120, 17)]
        encounter.advance(.2, (500, 490), (500, 510))
        self.assertEqual(encounter.hits, [("test", 17)])
        hit, = encounter.hit_events
        self.assertEqual((hit.attacker_id, hit.attack_kind, hit.direction), ("test", "ranged", Vec2(1, 0)))
        self.assertEqual(encounter.projectiles, [])
        encounter.projectiles = [EnemyProjectile("test", Vec2(100, 100), Vec2(100, 100), Vec2(1, 0), 1, 120, 17)]
        encounter.advance(.1, (500, 500), (500, 500))
        self.assertEqual(encounter.projectiles, [])

    def test_death_cancels_windup_and_result_freezes_then_reset_restores(self):
        encounter = world("medium")
        encounter.advance(.1, (500, 500), (500, 500))
        encounter.sync_health({"test": 0}, 100)
        encounter.advance(3, (500, 500), (500, 500))
        self.assertEqual((encounter.result, encounter.shots_fired), ("victory", 0))
        self.assertAlmostEqual(encounter.elapsed_seconds, .1)
        encounter.reset()
        self.assertEqual((encounter.result, encounter.enemies["test"].health), ("running", 480))
        encounter.sync_health({"test": 0}, 0)
        self.assertEqual(encounter.result, "defeat")

    def test_enemy_fire_damage_is_consistent_at_common_frame_rates(self):
        values = []
        for fps in (30, 60, 144):
            encounter = world("medium", (530, 500))
            damage = 0
            for _ in range(fps * 3):
                damage += sum(amount for _, amount in encounter.advance(1 / fps, (500, 500), (500, 500)))
            values.append((damage, encounter.shots_fired))
        self.assertEqual(values, [values[0]] * 3)
        self.assertGreater(values[0][0], 0)


class EncounterIntegrationTests(unittest.TestCase):
    def test_enemy_melee_contact_requires_player_health_loss(self):
        from ferrial_drive.ui.movement_hud import MovementHud

        app = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, demo=True, mute=True)
        app.hud = MovementHud(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                              ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        hit = EnemyHit("S1", "melee", 10, Vec2(1, 0))
        app.on_enemy_hit(replace(hit, damage=0))
        app.on_enemy_hit(replace(hit, attack_kind="ranged"))
        self.assertFalse(app.gun_contact.melee_impacts)
        with patch.object(app, "resolve_swap_counter", return_value=True):
            app.on_enemy_hit(replace(hit, attacker_id="removed"))
        self.assertFalse(app.gun_contact.melee_impacts)
        app.on_enemy_hit(hit)
        self.assertEqual(len(app.gun_contact.melee_impacts), 1)
        self.assertEqual(app.gun_contact.melee_impacts[0].direction, Vec2(1, 0))

    def test_title_continue_preserves_test_world_and_timers(self):
        from types import SimpleNamespace
        import pico2d.pico2d as pico

        program = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, demo=True, mute=True)
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(*program.window_size, "타이틀 복귀 확인"):
            try:
                program.enter()
                program.hud.scene = "combat"
                program.hud.transition.update(1)
                program.controller.position_m = (510, 510)
                program.gun.ammo = 13
                program.hud.perform("damage_player", damage_amount=17)
                program.hud.damage_target("S1", 60)
                program.hud.perform("overdrive")
                program.sync_encounter_health()
                program.paused = True
                program.hud.pause.request(True)
                program.hud.pause.update(1)

                def snapshot():
                    return (program.controller.position_m, program.gun.ammo, program.gun.elapsed_seconds,
                            program.hud.state.hud.player_health, program.encounter.elapsed_seconds,
                            program.hud.state.overdrive_remaining_seconds,
                            tuple((enemy.enemy_id, enemy.health, enemy.position_m, enemy.phase)
                                  for enemy in program.encounter.enemies.values()))

                def click(scene, action):
                    button = next(button for button in program.hud.config.buttons[scene] if button.action == action)
                    for kind in (pico.SDL_MOUSEBUTTONDOWN, pico.SDL_MOUSEBUTTONUP):
                        program.handle_event(SimpleNamespace(type=kind, button=pico.SDL_BUTTON_LEFT,
                            x=button.rect.x + 20, y=button.rect.y + 20))

                before = snapshot()
                click("pause", "show_menu")
                for _ in range(20):
                    program.update(.1)
                self.assertEqual(program.hud.scene, "menu")
                self.assertEqual(snapshot(), before)
                program.keys.add("w")
                click("menu", "continue")
                self.assertEqual(program.hud.scene, "combat")
                self.assertFalse(program.paused)
                self.assertFalse(program.keys)
                self.assertFalse(program.attack_held)
                self.assertEqual(snapshot(), before)
                program.hud.transition.update(1)
                program.update(1 / 60)
                self.assertGreater(program.encounter.elapsed_seconds, before[4])
            finally:
                program.exit()

    def test_real_gun_hit_pushes_enemy_in_unprojected_bullet_direction(self):
        program = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, demo=True, mute=True)
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(*program.window_size, '총탄 넉백 확인'):
            try:
                program.enter()
                program.hud.scene = 'combat'
                enemy = program.encounter.enemies['S1']
                enemy.position_m = Vec2(510, 500)
                program.bind_hud_world()
                program.hud.apply_target('S1')
                program.controller.facing = (1, 0)
                program.weapon_animation.request('ranged')
                program.weapon_animation.update(2, program.weapon_durations)
                program.gun.settings = replace(program.gun.settings, hip_spread_degrees=1e-9)
                program.request_primary_attack()
                program.update_guns(.1, program.projection.project(program.controller.position_m))
                self.assertEqual(program.target_hits['S1'], 1)
                self.assertAlmostEqual(program.encounter.break_ratio("S1"), .08)
                self.assertFalse(enemy.knockback_interrupts)
                self.assertAlmostEqual(enemy.knockback_remaining_seconds, .06)
                impact = program.gun.hit_details[1]
                direction = Vec2(*program.projection.unproject((impact.direction.x, impact.direction.y))).normalized()
                origin = enemy.position_m
                program.encounter.advance_reactions(.06)
                self.assertAlmostEqual(enemy.position_m.x, origin.x + direction.x * .3)
                self.assertAlmostEqual(enemy.position_m.y, origin.y + direction.y * .3)
            finally:
                program.exit()

    def test_runner_detects_standalone_without_import(self):
        result = inspect_entrypoint(ROOT / "tests/combat_test_v1_5.py")
        self.assertEqual(result, "standalone")

    def test_real_pico_hud_health_lock_death_pause_and_reset(self):
        program = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, demo=True, mute=True)
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(*program.window_size, "교전 확인"):
            try:
                program.enter()
                expected_ids = {f"{prefix}{index}" for prefix, count in (("S", 22), ("M", 6), ("H", 2))
                                for index in range(1, count + 1)}
                self.assertEqual(set(program.hud.enemies), expected_ids)
                self.assertEqual(program.hud.enemies["H1"]["health"].maximum, 1200)
                self.assertEqual(program.hud.enemies["S1"]["health"].maximum, 180)
                program.hud.scene = "combat"
                program.hud.transition.update(1)
                program.hud.apply_target(None)
                view = program.hud.view
                with patch.object(view.renderer, "text") as target_text:
                    view.target(program.hud.state, 1, 0, draw_marker=False)
                    target_text.assert_not_called()
                    program.hud.apply_target("S1")
                    view.target(program.hud.state, 1, 0, draw_marker=False)
                    target_text.assert_not_called()
                # 표적 이름은 HP 막대 아래에 한 번 쓴다.
                with patch.object(view.renderer, "text") as combat_text:
                    view.combat(program.hud.state, lock_visuals=())
                    self.assertEqual([call.args[0] for call in combat_text.call_args_list
                                      if call.args[3] == "target_name"], [program.hud.enemies["S1"]["name"]])
                program.draw_targets()
                # 안내 띠는 월드 블러 밖 단계에서 그린다.
                program.draw_world_overlays()
                stats = program.encounter_view.primitives.stats
                self.assertGreater(stats["placed_enemies"], 1)
                self.assertEqual(stats["text_submits"], 1)
                program.hud.damage_target("S1", 60)
                self.assertEqual(program.encounter.enemies["S1"].health, 120)
                program.hud.damage_target("S2", 1)
                self.assertEqual(program.encounter.enemies["S2"].health, 179)
                program.encounter.damage_enemy("S1", 3)
                program.update(.05)
                self.assertEqual(program.encounter.enemies["S1"].health, 117)
                self.assertEqual(program.hud.state.hud.target.health.current, 117)
                self.assertEqual(program.hud.state.hud.total_damage_dealt, 61)
                self.assertEqual(program.hud.selected_target_id, "S1")
                program.on_sword_hit(999, "S1")
                self.assertGreater(program.encounter.enemies["S1"].knockback_remaining_seconds, 0)
                before = program.encounter.elapsed_seconds
                reaction_before = program.encounter.enemies["S1"].knockback_remaining_seconds
                program.paused = True
                program.update(.1)
                self.assertEqual(program.encounter.elapsed_seconds, before)
                self.assertEqual(program.encounter.enemies["S1"].knockback_remaining_seconds, reaction_before)
                program.paused = False
                program.hud.pause.update(1)
                program.hud.pause.request(False)
                program.hud.pause.update(1)
                initial_health = program.hud.state.hud.player_health.current
                enemy = program.encounter.enemies["S2"]
                enemy.position_m = Vec2(507, 500)
                enemy.facing = Vec2(-1, 0)
                enemy.phase, enemy.attack_kind, enemy.remaining_seconds = "active", "melee", .1
                program.update(.05)
                self.assertLess(program.hud.state.hud.player_health.current, initial_health)
                for enemy_id in program.hud.enemies:
                    program.hud.damage_target(enemy_id, 99999)
                program.update(.05)
                self.assertEqual(program.encounter.result, "victory")
                self.assertEqual(program.hud.state.hud.radar_contacts, ())
                program.gun_contact.emit(Vec2(), Vec2(1, 0), 'metal')
                before = program.controller.position_m, program.encounter.elapsed_seconds
                program.keys = {"d"}
                program.update(.1)
                self.assertEqual((program.controller.position_m, program.encounter.elapsed_seconds), before)
                program.update(.1)
                program.update(program.gun_contact.lifetime_seconds)
                self.assertFalse(program.gun_contact.sparks)
                program.draw()
                program.reset()
                self.assertEqual(program.encounter.result, "running")
                self.assertEqual(program.hud.enemies["S1"]["health"].current, 180)
                self.assertEqual(program.hud.state.hud.player_health.current, initial_health)
                program.hud.perform("damage_player", damage_amount=99999)
                program.update(.05)
                self.assertEqual(program.encounter.result, "defeat")
            finally:
                program.exit()


if __name__ == "__main__":
    unittest.main()
