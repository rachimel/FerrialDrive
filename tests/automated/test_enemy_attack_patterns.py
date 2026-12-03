"""적 프로필의 공격 종류 지정·연사·돌진을 배치 경로와 테스트 전용 Python 기준 구현에서 대조한다."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from ferrial_drive.combat.enemy_encounter import EnemyEncounter, EnemyProfile
from ferrial_drive.combat.geometry import Vec2
from tests.automated.legacy_enemy_encounter import LegacyEnemyEncounter
from tests.automated.test_enemy_movement_batch import assert_same_world

ROOT = Path(__file__).resolve().parents[2]
GAME_ENCOUNTER = ROOT / "game/training_encounter.json"


def pair(profile, position, **changes):
    """플레이어(500, 500) 앞에 적 한 기를 둔 (기준, 배치) 교전."""
    config = json.loads(GAME_ENCOUNTER.read_text(encoding="utf-8"))
    config["profiles"][profile].update(changes)
    config["spawns"] = [{"id": "e", "profile": profile, "position_m": list(position)}]
    return tuple(cls(deepcopy(config), map_size_m=1000, player_radius_m=2.5)
                 for cls in (LegacyEnemyEncounter, EnemyEncounter))


def run(case, worlds, frames, player=(500., 500.)):
    """두 경로를 같은 입력으로 진행하며 매 틱 대조하고 배치 쪽 명중·사격 기록을 모은다."""
    hits, shots = [], []
    for _ in range(frames):
        for world in worlds:
            world.advance(1 / 60, player, player)
        assert_same_world(case, worlds)
        hits += worlds[1].hit_events
        shots.append(worlds[1].shots_fired)
    return hits, shots


class AttackKindTests(unittest.TestCase):
    def test_kind_rule_stays_the_default(self):
        profiles = EnemyEncounter(json.loads(GAME_ENCOUNTER.read_text(encoding="utf-8")),
                                  map_size_m=1000, player_radius_m=2.5).profiles
        self.assertEqual((profiles["eval_assault"].uses_melee, profiles["eval_assault"].uses_ranged), (True, False))
        self.assertEqual((profiles["eval_heavy"].uses_melee, profiles["eval_heavy"].uses_ranged), (False, True))
        self.assertEqual((profiles["humanoid"].uses_melee, profiles["humanoid"].uses_ranged), (True, True))

    def test_small_gunner_fires_when_its_profile_allows_it(self):
        # 소형이어도 사격을 지정하면 유지 거리 밖에서 탄을 쏜다.
        worlds = pair("eval_gunner", (560, 500))
        _, shots = run(self, worlds, 120)
        self.assertGreater(shots[-1], 0)
        plain = pair("eval_gunner", (560, 500), attacks=[], burst_count=1)
        _, shots = run(self, plain, 120)
        self.assertEqual(shots[-1], 0)

    def test_invalid_patterns_are_rejected(self):
        base = json.loads(GAME_ENCOUNTER.read_text(encoding="utf-8"))["profiles"]["humanoid"]
        for change in ({"attacks": ["laser"]}, {"burst_count": 0}, {"burst_count": 2.0},
                       {"lunge_range_m": 5}, {"lunge_speed_mps": 0}, {"lunge_range_m": float("nan")}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                EnemyProfile(**{**base, **change})
        medium = json.loads(GAME_ENCOUNTER.read_text(encoding="utf-8"))["profiles"]["eval_heavy"]
        with self.assertRaises(ValueError):
            EnemyProfile(**{**medium, "lunge_range_m": 30, "lunge_speed_mps": 100})


class BurstTests(unittest.TestCase):
    def test_burst_fires_its_count_then_recovers(self):
        worlds = pair("eval_gunner", (560, 500))
        _, shots = run(self, worlds, 60)
        enemy = worlds[1].enemies["e"]
        # 첫 사격 한 번에 3발을 쏘고 회복으로 넘어간다.
        first = shots.index(next(count for count in shots if count))
        self.assertEqual(max(shots[:first + 20]), 3)
        self.assertIn(enemy.phase, ("recovery", "move", "windup"))

    def test_follow_up_shots_aim_at_the_moving_player(self):
        worlds = pair("eval_gunner", (560, 500))
        for frame in range(90):
            player = (500., 500. + frame * .5)
            for world in worlds:
                world.advance(1 / 60, player, player)
            assert_same_world(self, worlds)
        directions = {(round(bullet.direction.x, 3), round(bullet.direction.y, 3))
                      for bullet in worlds[1].projectiles}
        self.assertGreater(len(directions), 1)


class LungeTests(unittest.TestCase):
    def test_humanoid_lunges_from_range_and_hits(self):
        worlds = pair("humanoid", (525, 500))
        start = worlds[1].enemies["e"].position_m.x
        hits, _ = run(self, worlds, 90)
        self.assertTrue(any(hit.attack_kind == "melee" for hit in hits))
        # 근접 거리(13m)보다 먼 곳에서 시작해 타격 중 다가왔다.
        self.assertLess(worlds[1].enemies["e"].position_m.x, start - 5)

    def test_lunge_stops_at_the_player_body(self):
        worlds = pair("humanoid", (515, 500))
        run(self, worlds, 90)
        enemy = worlds[1].enemies["e"]
        self.assertGreaterEqual((enemy.position_m - Vec2(500, 500)).length,
                                enemy.profile.radius_m + 2.5 - 1e-6)

    def test_without_lunge_the_humanoid_does_not_close_in_while_striking(self):
        worlds = pair("humanoid", (510, 500), lunge_range_m=0, lunge_speed_mps=0)
        enemy = worlds[1].enemies["e"]
        positions = []
        for _ in range(60):
            for world in worlds:
                world.advance(1 / 60, (500., 500.), (500., 500.))
            assert_same_world(self, worlds)
            if enemy.phase == "active":
                positions.append(enemy.position_m.x)
        self.assertTrue(positions)
        self.assertEqual(len(set(positions)), 1)


if __name__ == "__main__":
    unittest.main()
