import json
import math
from pathlib import Path
import tempfile
import unittest

from ferrial_drive.combat.balance_csv import (apply_encounter_overrides, balance_field, load_combat_balance_csv,
                                              split_encounter_overrides)
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.enemy_roles import RoleSettings
from automate.balance_export import encounter_overrides_for


ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "samples/enemy_roles/encounter.json"
PLAYER = (500., 500.)


def sample_settings():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def small(role, **values):
    base = {"name": role, "kind": "small", "health": 100, "radius_m": 1.5, "height_pixels": 24,
            "hit_radius_pixels": 24, "speed_mps": 40, "melee_reach_m": 7, "melee_damage": 10,
            "preferred_range_m": 30, "fire_range_m": 60, "shot_damage": 5, "projectile_speed_mps": 45,
            "projectile_range_m": 90, "windup_seconds": .32, "active_seconds": .14, "recovery_seconds": .6,
            "color": "#FFFFFF", "melee_windup_seconds": .7, "cue_lead_seconds": .45, "strike_seconds": .12,
            "windup_hold_fraction": .6, "role": role, "attacks": ["melee"]}
    base.update(values)
    return base


def encounter(spawns, **roles):
    settings = {"profiles": {"assault": small("assault"), "ranged": small("ranged", attacks=["ranged"]),
                             "guardian": small("guardian"), "buffer": small("buffer")},
                "roles": roles, "spawns": [{"id": key, "profile": profile, "position_m": list(position)}
                                           for key, profile, position in spawns]}
    return EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)


class EnemyRoleRuleTest(unittest.TestCase):
    def test_membership_follows_radius_and_excludes_buffer_self(self):
        world = encounter([("G", "guardian", (600, 500)), ("B", "buffer", (600, 510)),
                           ("near", "assault", (608, 500)), ("far", "assault", (640, 500))])
        world.roles.refresh(world, type("P", (), {"x": 500., "y": 500.})())
        self.assertEqual(world.roles.shielded_ids, {"G", "B", "near"})
        self.assertIn("G", world.roles.boosted_ids)
        self.assertNotIn("B", world.roles.boosted_ids)
        self.assertEqual(world.ranged_damage_multiplier("near"), .5)
        self.assertEqual(world.ranged_damage_multiplier("far"), 1.)

    def test_boost_keeps_melee_cue_window_and_scales_recovery(self):
        world = encounter([("B", "buffer", (600, 500)), ("A", "assault", (605, 500))])
        world.roles.boosted_ids = frozenset({"A"})
        roles = world.roles
        self.assertAlmostEqual(roles.windup_seconds("A", .7, .45), .45 + .25 * .75)
        self.assertAlmostEqual(roles.windup_seconds("other", .7, .45), .7)
        self.assertAlmostEqual(roles.recovery_seconds("A", .6), .45)
        world.roles.refresh(world, type("P", (), {"x": 500., "y": 500.})())
        speed = world.movement_batch.bodies(world.enemies.storage)["speed"]
        self.assertAlmostEqual(float(speed[1]), 40 * 1.3)

    def test_supports_stay_behind_pack_and_never_attack(self):
        world = EnemyEncounter(sample_settings(), map_size_m=1000, player_radius_m=2.5)
        for _ in range(600):
            for hit in world.advance(1 / 60, PLAYER, PLAYER):
                self.assertNotIn(hit[0][0], "GB")
        settings = world.roles.settings
        limits = {"G": settings.support.min_player_distance_m, "B": settings.buffer.min_player_distance_m}
        for key, enemy in world.enemies.items():
            if key[0] in "GB":
                limit = limits[key[0]]
                self.assertEqual(enemy.phase, "move")
                distance = ((enemy.position_m.x - PLAYER[0]) ** 2 + (enemy.position_m.y - PLAYER[1]) ** 2) ** .5
                # 포위한 돌격의 간격 밀어내기로 최소 거리보다 조금 안쪽까지 밀릴 수 있다.
                self.assertGreater(distance, limit - 3)

    def test_assaults_surround_player_from_many_directions(self):
        world = EnemyEncounter(sample_settings(), map_size_m=1000, player_radius_m=2.5)
        for _ in range(300):
            world.advance(1 / 60, PLAYER, PLAYER)
        sectors = {int((math.degrees(math.atan2(enemy.position_m.y - PLAYER[1], enemy.position_m.x - PLAYER[0]))
                        % 360) // 45) for key, enemy in world.enemies.items() if key[0] == "A"}
        self.assertGreaterEqual(len(sectors), 6)

    def test_spacing_radius_differs_by_role(self):
        world = EnemyEncounter(sample_settings(), map_size_m=1000, player_radius_m=2.5)
        for _ in range(300):
            world.advance(1 / 60, PLAYER, PLAYER)
        enemies = list(world.enemies.items())
        for index, (key, enemy) in enumerate(enemies):
            for other_key, other in enemies[index + 1:]:
                if "G" in (key[0], other_key[0]) or "B" in (key[0], other_key[0]):
                    minimum = enemy.profile.spacing_m + other.profile.spacing_m
                    self.assertGreater((enemy.position_m - other.position_m).length, minimum * .7, (key, other_key))

    def test_encounters_without_support_roles_skip_role_rules(self):
        settings = {"profiles": {"assault": small("")},
                    "spawns": [{"id": "A", "profile": "assault", "position_m": [600, 500]}]}
        world = EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)
        self.assertIsNone(world.roles)
        self.assertEqual(world.ranged_damage_multiplier("A"), 1.)

    def test_role_settings_reject_invalid_values(self):
        with self.assertRaises(ValueError):
            RoleSettings.from_config({"guardian": {"ranged_damage_multiplier": 1.5}})
        with self.assertRaises(ValueError):
            RoleSettings.from_config({"buffer": {"radius_m": 0}})
        with self.assertRaises(ValueError):
            RoleSettings.from_config({"healer": {}})


class EnemyBalanceCsvTest(unittest.TestCase):
    def test_enemy_keys_map_to_encounter_paths(self):
        self.assertEqual(balance_field("enemy.small_assault.health")[:2],
                         (("encounter", "profiles", "small_assault", "health"), int))
        self.assertEqual(balance_field("enemy_role.buffer.speed_multiplier")[:2],
                         (("encounter", "roles", "buffer", "speed_multiplier"), float))
        self.assertIsNone(balance_field("enemy.small_assault.color"))
        self.assertIsNone(balance_field("enemy_role.healer.radius_m"))

    def test_csv_overrides_only_profiles_present_in_encounter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "balance.csv"
            path.write_text("key,value,description\n"
                            "sword.damage_lv1,60,검\n"
                            "enemy.small_assault.health,140,돌격\n"
                            "enemy.missing.health,10,없음\n"
                            "enemy_role.guardian.radius_m,9,막\n", encoding="utf-8")
            movement, enemy = split_encounter_overrides(load_combat_balance_csv(path))
        self.assertEqual(list(movement), [("combat", "damage_by_energy_level", 0)])
        settings = sample_settings()
        applied = apply_encounter_overrides(settings, enemy)
        self.assertEqual(settings["profiles"]["small_assault"]["health"], 140)
        self.assertEqual(settings["roles"]["guardian"]["radius_m"], 9)
        self.assertNotIn(("profiles", "missing", "health"), applied)

    def test_export_picks_existing_profiles_and_rejects_missing_fields(self):
        text = SAMPLE.read_text(encoding="utf-8")
        chosen = encounter_overrides_for(text, {("profiles", "small_ranged", "shot_damage"): 20,
                                                ("profiles", "missing", "health"): 1})
        self.assertEqual(chosen, {("profiles", "small_ranged", "shot_damage"): 20})
        with self.assertRaises(ValueError):
            encounter_overrides_for(text, {("profiles", "small_ranged", "lunge_speed_mps"): 3})

    def test_zero_rules_follow_field(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "balance.csv"
            path.write_text("key,value,description\nenemy.small_assault.lunge_range_m,0,\n"
                            "enemy_role.guardian.ranged_damage_multiplier,0,\n", encoding="utf-8")
            self.assertEqual(len(load_combat_balance_csv(path)), 2)
            path.write_text("key,value,description\nenemy.small_assault.health,0,\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_combat_balance_csv(path)


if __name__ == "__main__":
    unittest.main()
