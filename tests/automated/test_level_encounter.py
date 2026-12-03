"""튜토리얼 맵의 평가 교전 배치와 적·적 탄환의 직사각형 경계를 확인한다."""

import json
from pathlib import Path
import unittest

from ferrial_drive.combat.enemy_encounter import EnemyEncounter, EnemyProjectile
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.level.collision import MapCollision
from ferrial_drive.level.layout import contains, load_layout
from tests.automated.legacy_enemy_encounter import LegacyEnemyEncounter

ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "game/tutorial_map.json"
GAME_ENCOUNTER = ROOT / "game/training_encounter.json"
ENCOUNTER = ROOT / "samples/combat_test_v1_5/encounter.json"
BOUNDS = (600.0, 50.0, 900.0, 400.0)


def bounded(count, position=(880, 380), cls=EnemyEncounter):
    settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
    settings["spawns"] = [{"id": str(i), "profile": "small", "position_m": [position[0] - i * 3, position[1]]}
                          for i in range(count)]
    return cls(settings, map_size_m=1000, player_radius_m=2.5, bounds_m=BOUNDS)


class EvaluationPlacementTests(unittest.TestCase):
    def setUp(self):
        self.layout = load_layout(MAP)
        self.placement = self.layout.encounters["evaluation"]

    def test_bounds_are_the_arena_rectangle(self):
        arena = next(zone for zone in self.layout.zones if zone.surface_id == "arena")
        xs, ys = [p[0] for p in arena.polygon], [p[1] for p in arena.polygon]
        self.assertEqual(self.placement.enemy_bounds_m, (min(xs), min(ys), max(xs), max(ys)))

    def test_player_starts_inside_the_arena_clear_of_walls(self):
        start = self.placement.player_start
        arena = next(zone for zone in self.layout.zones if zone.surface_id == "arena")
        self.assertTrue(contains(arena.polygon, start))
        collision = MapCollision(self.layout)
        self.assertEqual(collision.move(start, start, 2.5), start)

    def spawned(self, grade):
        """실행부처럼 반항 등급보다 높은 min_rebellion 출현을 빼고 모든 웨이브를 투입한다."""
        settings = json.loads(GAME_ENCOUNTER.read_text(encoding="utf-8"))
        settings["spawns"] = [dict(row) for row in self.placement.spawns if row.get("min_rebellion", 0) <= grade]
        encounter = EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5,
                                   bounds_m=self.placement.enemy_bounds_m)
        # 평가 적은 모두 웨이브다. 대본 순서대로 투입하며 출현 위치는 평가장 안이어야 한다.
        self.assertEqual(len(encounter.enemies), 0)
        # 증원 웨이브는 반항 등급이 있을 때만 있다.
        self.assertEqual(list(encounter.waves), ["assault", "gunner", "heavy", "humanoid"] + ["reinforce"] * (grade > 0))
        for wave in list(encounter.waves):
            encounter.spawn_wave(wave)
        return encounter

    def test_game_encounter_spawns_fit_the_arena(self):
        encounter = self.spawned(0)
        self.assertEqual(set(encounter.enemies),
                         {*(f"A{n}" for n in range(1, 13)), *(f"S{n}" for n in range(1, 10)),
                          *(f"K{n}" for n in range(1, 5)), "H1"})
        self.assertEqual({enemy.profile.kind for enemy in encounter.enemies.values()},
                         {"small", "medium", "humanoid"})

    def test_rebellion_grades_add_enemies(self):
        base = set(self.spawned(0).enemies)
        mild = set(self.spawned(1).enemies) - base
        severe = set(self.spawned(2).enemies) - base
        self.assertEqual({key for key in mild if not key.startswith("R")},
                         {*(f"A{n}" for n in range(13, 17)), "S10", "S11", "S12", "K5", "K6"})
        self.assertEqual({key for key in severe - mild if not key.startswith("R")},
                         {*(f"A{n}" for n in range(17, 21)), "S13", "S14", "S15", "K7", "K8"})
        # 증원 페이즈는 등급 1에서 13기, 등급 2에서 35기다.
        self.assertEqual((sum(key.startswith("R") for key in mild), sum(key.startswith("R") for key in severe)),
                         (13, 35))
        # 증원은 등급 1에서 인간형 1기, 등급 2에서 3기다.
        humanoids = [enemy for key, enemy in self.spawned(2).enemies.items()
                     if key.startswith("R") and enemy.profile.kind == "humanoid"]
        self.assertEqual(len(humanoids), 3)
        objectives = json.loads((ROOT / "game/tutorial_map_training.json").read_text(encoding="utf-8"))["objectives"]
        listed = {enemy for objective in objectives.values() for enemy in objective.get("defeat", ())}
        # 추가 적도 웨이브 격파 목표에 들어 있어야 등급이 있을 때 남겨 두고 넘어가지 않는다.
        self.assertLessEqual(set(self.spawned(2).enemies), listed)

    def training_encounter(self, count=None, cls=EnemyEncounter):
        placement = self.layout.encounters["training"]
        settings = json.loads(GAME_ENCOUNTER.read_text(encoding="utf-8"))
        settings["spawns"] = [dict(row) for row in placement.spawns][:count]
        encounter = cls(settings, map_size_m=1000, player_radius_m=2.5,
                                   bounds_m=placement.enemy_bounds_m)
        encounter.clear_wins = placement.clear_wins
        encounter.reset()
        # 훈련 적은 모두 웨이브라 교전 시작 때는 없다. 목표가 부르는 순서대로 투입한다.
        for wave in list(encounter.waves):
            encounter.spawn_wave(wave)
        return encounter

    def test_training_waves_spawn_on_demand_and_waves_block_victory(self):
        placement = self.layout.encounters["training"]
        settings = json.loads(GAME_ENCOUNTER.read_text(encoding="utf-8"))
        settings["spawns"] = [dict(row) for row in placement.spawns]
        encounter = EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5,
                                   bounds_m=placement.enemy_bounds_m)
        encounter.clear_wins = True
        encounter.reset()
        self.assertEqual(len(encounter.enemies), 0)
        self.assertEqual(list(encounter.waves), ["gun", "melee", "drone"])
        encounter.update_result()
        self.assertEqual(encounter.result, "running")
        self.assertEqual(encounter.spawn_wave("gun"), ["G1", "G2", "G3", "G4"])
        for enemy_id in ("G1", "G2", "G3", "G4"):
            encounter.damage_enemy(enemy_id, 10_000)
        encounter.update_result()
        self.assertEqual(encounter.result, "running")
        for wave in list(encounter.waves):
            for enemy_id in encounter.spawn_wave(wave):
                encounter.damage_enemy(enemy_id, 10_000)
        encounter.update_result()
        self.assertEqual(encounter.result, "victory")
        with self.assertRaises(KeyError):
            encounter.spawn_wave("gun")

    def check_passive_until_engaged(self, encounter):
        player = self.layout.encounters["training"].player_start
        start = {key: (enemy.position_m.x, enemy.position_m.y) for key, enemy in encounter.enemies.items()}
        for _ in range(120):
            encounter.advance(1 / 60, player, player)
        for key, enemy in encounter.enemies.items():
            self.assertEqual((enemy.position_m.x, enemy.position_m.y), start[key])
            self.assertEqual(enemy.phase, "move")
        self.assertEqual(encounter.result, "running")
        encounter.set_passive("D1", False)
        target = (start["D1"][0] - 30, start["D1"][1])
        for _ in range(60):
            encounter.advance(1 / 60, target, target)
        drone = encounter.enemies["D1"]
        self.assertLess(drone.position_m.x, start["D1"][0] - 5)
        self.assertEqual(encounter.enemies["G1"].position_m.x, start["G1"][0])

    def test_training_enemies_stay_passive_until_the_drone_engages(self):
        # 기준 구현과 배치 경로 모두에서 같은 규칙을 확인한다.
        self.check_passive_until_engaged(self.training_encounter(count=None, cls=LegacyEnemyEncounter))
        self.check_passive_until_engaged(self.training_encounter(count=None))
        # 적이 8기 미만이어도 같은 규칙이다. 드론과 표적 일부로 확인한다.
        for cls in (LegacyEnemyEncounter, EnemyEncounter):
            small = self.training_encounter(count=None, cls=cls)
            small.settings["spawns"] = [row for row in small.settings["spawns"] if row["id"] in ("G1", "D1")]
            small.reset()
            for wave in list(small.waves):
                small.spawn_wave(wave)
            self.check_passive_until_engaged(small)

    def test_unknown_zone_is_rejected(self):
        from tempfile import TemporaryDirectory

        data = json.loads(MAP.read_text(encoding="utf-8"))
        data["encounters"]["evaluation"]["enemy_zone"] = "missing"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "map.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_layout(path)


class EnemyBoundsTests(unittest.TestCase):
    def test_default_bounds_are_the_whole_ground(self):
        settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
        settings["spawns"] = [{"id": "a", "profile": "small", "position_m": [500, 500]}]
        self.assertEqual(EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5).bounds_m,
                         (0.0, 0.0, 1000, 1000))

    def test_invalid_bounds_and_outside_spawns_are_rejected(self):
        for bounds in ((900, 50, 600, 400), (0, 0, float("nan"), 10), (0, 0, 10)):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                settings = json.loads(ENCOUNTER.read_text(encoding="utf-8"))
                settings["spawns"] = [{"id": "a", "profile": "small", "position_m": [5, 5]}]
                EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5, bounds_m=bounds)
        with self.assertRaises(ValueError):
            bounded(1, position=(950, 200))

    def check_chase_stays_inside(self, encounter):
        # 경계 밖 남동쪽의 플레이어를 쫓아도 몸체는 경계 안쪽 반지름 위치에 멈춘다.
        player = (980.0, 480.0)
        for _ in range(240):
            encounter.advance(1 / 60, player, player)
        for enemy in encounter.enemies.values():
            radius = enemy.profile.radius_m
            x, y = enemy.position_m.x, enemy.position_m.y
            self.assertTrue(BOUNDS[0] + radius - 1e-6 <= x <= BOUNDS[2] - radius + 1e-6, x)
            self.assertTrue(BOUNDS[1] + radius - 1e-6 <= y <= BOUNDS[3] - radius + 1e-6, y)
        self.assertTrue(any(abs(enemy.position_m.x - (BOUNDS[2] - enemy.profile.radius_m)) < 1e-6
                            for enemy in encounter.enemies.values()))

    def test_scalar_chase_stays_inside(self):
        encounter = bounded(1, cls=LegacyEnemyEncounter)
        self.assertIsNone(encounter.movement_batch)
        self.check_chase_stays_inside(encounter)

    def test_batch_chase_stays_inside(self):
        for count in (1, 8):
            with self.subTest(count=count):
                encounter = bounded(count)
                self.check_chase_stays_inside(encounter)

    def test_projectiles_expire_at_the_bounds_in_both_paths(self):
        scalar = bounded(1, cls=LegacyEnemyEncounter)
        native = bounded(1)
        for encounter in (scalar, native):
            for name, x, y in (("inside", 700, 200), ("leaves", 898, 200), ("left", 601, 300)):
                direction = Vec2(-1, 0) if name == "left" else Vec2(1, 0)
                encounter.projectiles.append(EnemyProjectile(name, Vec2(x, y), Vec2(x, y), direction,
                                                             300, 120, 17))
            encounter._advance_projectiles(.05, Vec2(100, 900), Vec2(100, 900))
        self.assertEqual([bullet.owner for bullet in scalar.projectiles], ["inside"])
        self.assertEqual(list(scalar.projectiles), list(native.projectiles))


if __name__ == "__main__":
    unittest.main()
