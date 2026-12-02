"""근접 공격 예고의 시간·자세·신호와 총→검 카운터 발검 타이밍을 확인한다."""

from dataclasses import replace
import json
from math import cos, radians, sin
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.combat.attack_telegraph import cue_glint, phase_duration_seconds, windup_progress
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.enemy_encounter import EnemyEncounter, EnemyHit
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.movement_application import MovementApplication
from tests.automated.legacy_enemy_encounter import LegacyEnemyEncounter

ROOT = Path(__file__).resolve().parents[2]
ENCOUNTER = ROOT / "samples/combat_test_v1_5/encounter.json"
CONFIG = ROOT / "samples/sword_movement/movement_config.json"
PLAYER = (500, 500)


def world(kind="humanoid", position=(510, 500)):
    settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
    settings["spawns"] = [{"id": "test", "profile": kind, "position_m": position}]
    return EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)


class TelegraphTests(unittest.TestCase):
    def test_only_melee_uses_the_longer_windup(self):
        for name in ("samples/combat_test_v1_5/encounter.json", "game/training_encounter.json"):
            settings = json.loads((ROOT / name).read_text(encoding="utf-8"))
            for profile in settings["profiles"].values():
                expected = {"small": .7, "medium": .9, "humanoid": .8, "drone": .8}[profile["kind"]]
                self.assertEqual((profile["melee_windup_seconds"], profile["cue_lead_seconds"]), (expected, .45))
        encounter = world()
        enemy = encounter.enemies["test"]
        encounter._begin_attack(enemy, "melee")
        self.assertAlmostEqual(enemy.remaining_seconds, .8)
        encounter._begin_attack(enemy, "ranged")
        self.assertAlmostEqual(enemy.remaining_seconds, enemy.profile.windup_seconds)
        plain = replace(enemy.profile, melee_windup_seconds=0, cue_lead_seconds=0)
        self.assertEqual(phase_duration_seconds(plain, "windup", "melee"), plain.windup_seconds)
        self.assertAlmostEqual(windup_progress(plain, "melee", plain.windup_seconds / 4), .75)

    def test_windup_raises_holds_then_strikes(self):
        profile = world().enemies["test"].profile
        values = [windup_progress(profile, "melee", remaining) for remaining in (.8, .625, .45, .3, .12, .06, 0)]
        for found, expected in zip(values, (0, .3, .6, .6, .6, .8, 1)):
            self.assertAlmostEqual(found, expected)
        self.assertAlmostEqual(windup_progress(profile, "ranged", .15), .5)

    def test_glint_bursts_then_fades_out_by_the_hit(self):
        profile = world().enemies["test"].profile
        self.assertEqual(cue_glint(profile, .45, .15), (1, 1))
        samples = [cue_glint(profile, remaining, .15) for remaining in (.30, .22, .15, .08, .02, 0)]
        self.assertTrue(all(burst < 1e-9 for burst, _ in samples))
        fades = [fade for _, fade in samples]
        self.assertAlmostEqual(fades[0], 1)
        self.assertEqual(fades, sorted(fades, reverse=True))
        self.assertAlmostEqual(fades[2], .5)
        self.assertEqual(fades[-1], 0)

    def test_invalid_cue_settings_are_rejected(self):
        profile = world().enemies["test"].profile
        for changes in ({"cue_lead_seconds": .9}, {"strike_seconds": .45}, {"windup_hold_fraction": 1},
                        {"melee_windup_seconds": -1}):
            with self.assertRaises(ValueError):
                replace(profile, **changes)

    def test_cue_starts_at_the_lead_time_and_hit_follows_it(self):
        encounter = world()
        enemy = encounter.enemies["test"]
        encounter.advance(1 / 120, PLAYER, PLAYER)
        self.assertEqual((enemy.phase, enemy.attack_kind), ("windup", "melee"))
        cue_at = hit_at = None
        for frame in range(1, 400):
            encounter.advance(1 / 120, PLAYER, PLAYER)
            if cue_at is None and encounter.melee_cues():
                cue_at = frame / 120
            if encounter.hit_events:
                hit_at = frame / 120
                break
        self.assertIsNotNone(cue_at)
        self.assertIsNotNone(hit_at)
        self.assertAlmostEqual(hit_at - cue_at, .45, delta=2 / 120)
        self.assertEqual(encounter.melee_cues(), [])

    def test_break_cancels_the_cue(self):
        encounter = world()
        enemy = encounter.enemies["test"]
        encounter._begin_attack(enemy, "melee")
        enemy.remaining_seconds = .3
        self.assertEqual([found.enemy_id for found in encounter.melee_cues()], ["test"])
        encounter.counter_break("test", Vec2(1, 0))
        self.assertEqual(encounter.melee_cues(), [])

    def test_array_path_finds_the_same_cues(self):
        settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
        encounter = EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)
        if encounter.movement_batch is None:
            self.skipTest("Numba 배치 미사용")
        reference = LegacyEnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)
        for world in (encounter, reference):
            for index, enemy in enumerate(world.enemies.values()):
                world._begin_attack(enemy, "melee" if index % 2 else "ranged")
                enemy.remaining_seconds = .2 if index % 3 else .6
            list(world.enemies.values())[1].health = 0
        array_ids = sorted(enemy.enemy_id for enemy in encounter.melee_cues())
        scalar_ids = sorted(enemy.enemy_id for enemy in reference.melee_cues())
        self.assertTrue(array_ids)
        self.assertEqual(array_ids, scalar_ids)

    def test_warning_sound_plays_once_per_attack_and_only_nearby(self):
        app = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, enemy_count=2, demo=True, mute=True)
        app.sound_player = Mock()
        near, far = list(app.encounter.enemies.values())[:2]
        player = Vec2(*app.controller.position_m)
        near.position_m, far.position_m = player + Vec2(8, 0), player + Vec2(200, 0)
        for enemy in (near, far):
            app.encounter._begin_attack(enemy, "melee")
        far.remaining_seconds = .3
        app.announce_melee_cues()
        app.sound_player.play.assert_not_called()
        near.remaining_seconds = .4
        app.announce_melee_cues()
        app.announce_melee_cues()
        self.assertEqual(app.sound_player.play.call_count, 1)


class CounterDrawTests(unittest.TestCase):
    def setUp(self):
        self.app = MovementApplication(CONFIG, demo=True, mute=True)
        self.app.weapon_animation.kind = self.app.weapon_animation.target_kind = "ranged"
        # 데모는 발검 구간을 콤보 클립으로 바꿔 계산하므로 본편 경로로 확인한다.
        self.app.demo = False
        self.app.sword_effects = Mock()
        self.app.sword_effects.swap_trail.return_value = (Vec2(-2, -2), Vec2(2, -2), Vec2(2, 2), Vec2(-2, 2))
        self.app.sword_swap_trajectory = None

    def swap_to_sword(self):
        speed = self.app.counter_draw_speed("swap", "melee")
        self.app.weapon_animation.request("melee", draw_only_speed=speed)
        self.app.swap_actions.swapped(0, sword_transition=True, back_weapon_equipped=False)
        return speed

    def counters_at(self, arrival_seconds, step=.001):
        self.setUp()
        self.swap_to_sword()
        for _ in range(round(arrival_seconds / step)):
            self.app.update_swap_trail(step, False)
            self.app.weapon_animation.update(step, self.app.weapon_durations)
        return self.app.swap_actions.counter(Vec2(3, 0), Vec2(1, 0))

    def test_ready_counter_skips_the_holster_and_opens_in_the_configured_window(self):
        self.assertAlmostEqual(self.swap_to_sword(), 1.125)
        self.assertEqual(self.app.weapon_animation.queue, ["sword_draw"])
        for arrival, expected in ((.07, False), (.09, True), (.18, True), (.275, True), (.30, False)):
            with self.subTest(arrival=arrival):
                self.assertEqual(self.counters_at(arrival), expected)

    def test_only_the_front_arc_is_countered_in_every_facing(self):
        for facing_degrees in (0, 90, 180, 270, 37):
            facing = Vec2(cos(radians(facing_degrees)), sin(radians(facing_degrees)))
            for offset, expected in ((0, True), (99, True), (-100, True), (101, False), (-101, False),
                                     (180, False)):
                with self.subTest(facing=facing_degrees, offset=offset):
                    self.setUp()
                    self.swap_to_sword()
                    for _ in range(100):
                        self.app.update_swap_trail(.001, False)
                        self.app.weapon_animation.update(.001, self.app.weapon_durations)
                    angle = radians(facing_degrees + offset)
                    self.assertEqual(self.app.swap_actions.counter(Vec2(cos(angle), sin(angle)) * 9, facing), expected)

    def test_enemy_melee_hit_is_countered_without_damage_through_the_game_hook(self):
        for offset in (Vec2(9, 0), Vec2(-9, 0), Vec2(0, 9), Vec2(0, -9)):
            with self.subTest(offset=(offset.x, offset.y)):
                app = EncounterApplication(CONFIG, encounter_path=ENCOUNTER, enemy_count=1, demo=True, mute=True)
                swap = app.swap_actions
                swap.swapped(0, sword_transition=True, back_weapon_equipped=False)
                swap.blade_swept((Vec2(),), "sword_draw")
                player = Vec2(*app.controller.position_m)
                app.controller.facing = offset.x / 9, offset.y / 9
                hit = EnemyHit("enemy", "melee", 75, offset * (-1 / 9), player + offset, player)
                app.hud = Mock()
                app.action_effects = Mock()
                with (patch("ferrial_drive.combat.movement_application.replace"),
                        patch.object(app, "start_counter_feedback") as feedback):
                    self.assertTrue(app.resolve_swap_counter(hit))
                feedback.assert_called_once_with(hit)

    def test_draw_speed_resets_after_the_swap(self):
        self.swap_to_sword()
        self.app.weapon_animation.update(.45, {})
        self.assertEqual((self.app.weapon_animation.kind, self.app.weapon_animation.switching), ("melee", False))
        self.assertEqual(self.app.weapon_animation.switch_speed, 2)

    def test_cooldown_other_actions_and_directions_keep_the_full_swap(self):
        self.assertIsNone(self.app.counter_draw_speed("loadout", "melee"))
        self.assertIsNone(self.app.counter_draw_speed("swap", "ranged"))
        self.app.swap_actions.cooldown = 1
        self.assertIsNone(self.app.counter_draw_speed("swap", "melee"))
        self.swap_to_sword()
        self.assertEqual(self.app.weapon_animation.queue, ["gun_holster", "sword_draw"])
        self.assertEqual(self.app.weapon_animation.switch_speed, 2)


if __name__ == "__main__":
    unittest.main()
