"""군집 이동의 순차 충돌과 같은 틱의 전투 결과를 테스트 전용 Python 기준 구현과 대조한다."""

from copy import deepcopy
import json
from math import sin
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from ferrial_drive.combat.enemy_encounter import EnemyEncounter, crowd_spawns
from ferrial_drive.combat.geometry import Vec2
from tests.automated.legacy_enemy_encounter import LegacyEnemyEncounter


ROOT = Path(__file__).resolve().parents[2]


def settings(count):
    config = json.loads((ROOT / "samples/combat_test_v1_5/encounter.json").read_bytes())
    config["spawns"] = crowd_spawns(config["spawns"], count, 4, (500, 500), 1000)
    return config


def make_pair(count, *, test_class=EnemyEncounter):
    """같은 설정의 (기준, 대상) 교전. 적이 0기면 모든 적을 웨이브 "all"에 둔다."""
    config = settings(max(1, count))
    if count == 0:
        config["spawns"] = [{**row, "wave": "all"} for row in config["spawns"]]
    return tuple(cls(deepcopy(config), map_size_m=1000, player_radius_m=2.5)
                 for cls in (LegacyEnemyEncounter, test_class))


def assert_same_world(case, worlds):
    a, b = worlds
    case.assertEqual(a.enemies, b.enemies)
    case.assertEqual(a.projectiles, b.projectiles)
    case.assertEqual(a.hit_events, b.hit_events)
    case.assertEqual(a.shots_fired, b.shots_fired)
    case.assertEqual(a.elapsed_seconds, b.elapsed_seconds)
    case.assertEqual(a.result, b.result)


def run_mixed_combat(case, worlds, frames=160):
    """같은 좌표·벽·연쇄 밀림 및 근접/사격을 한 교전에 섞고 매 틱 대조한다."""
    for world in worlds:
        for i, enemy in enumerate(world.enemies.values()):
            if i < 9:
                enemy.position_m = Vec2(3 + i // 3 * 2, 3)
            if i % 5 == 0:
                enemy.profile = world.profiles["humanoid"]
    start = (500, 500)
    names = set(worlds[0].enemies)
    for frame in range(frames):
        end = (500 + 14 * sin(frame / 33), 500 + 5 * sin(frame / 11))
        for world in worlds:
            if frame in (4, 16, 37) and "crowd0021" in names:
                world.knock_back("crowd0021", Vec2(1., .4), source="sword" if frame == 16 else "gun")
            if frame == 17 and "crowd0021" in names:
                world.damage_enemy("crowd0021", 10000)
            if frame == 44 and "crowd0015" in names:
                world.enemies["crowd0015"].position_m = Vec2(502, 499)
            world.advance((1 / 120, 1 / 60, 1 / 30)[frame % 3], start, end)
        assert_same_world(case, worlds)
        start = end


class EnemyMovementRequirementTests(unittest.TestCase):
    def test_every_encounter_size_uses_the_batch(self):
        for count in (0, 1, 7, 8, 64):
            with self.subTest(count=count):
                self.assertIsNotNone(make_pair(count)[1].movement_batch)

    def test_missing_numba_fails_with_clear_error(self):
        # numba가 없으면 Python 대체 경로 없이 한국어 오류로 멈춘다.
        with patch.dict(sys.modules, {"numba": None}), self.assertRaisesRegex(RuntimeError, "numba"):
            EnemyEncounter(settings(64), map_size_m=1000, player_radius_m=2.5)

    def test_disabled_jit_fails_with_clear_error(self):
        from numba import config
        with patch.object(config, "DISABLE_JIT", True), self.assertRaisesRegex(RuntimeError, "numba"):
            EnemyEncounter(settings(1), map_size_m=1000, player_radius_m=2.5)


class EnemyMovementBatchTests(unittest.TestCase):
    def setUp(self):
        self.reference, self.batch = make_pair(64)
        self.worlds = self.reference, self.batch

    def assert_same_world(self):
        assert_same_world(self, self.worlds)

    def test_living_count_excludes_defeat_but_includes_deferred_defeat(self):
        world = self.batch
        a, b, *_ = world.enemies.values()
        a.health, b.health = 0, 0
        b.defeat_deferred = True
        self.assertEqual(world.movement_batch.living_count(world.enemies.storage), len(world.enemies) - 1)

    def test_mixed_combat_matches_every_tick(self):
        run_mixed_combat(self, self.worlds)
        self.assertGreater(self.batch.shots_fired, 0)

    def test_small_and_empty_encounters_match_every_tick(self):
        # 8기 미만과 0기에서도 기준과 매 틱 일치해야 한다.
        for count in (0, 1, 2, 3, 7, 8, 9):
            with self.subTest(count=count):
                worlds = make_pair(count)
                if not count:
                    for world in worlds:
                        self.assertEqual(len(world.enemies), 0)
                        world.advance(1 / 60, (500, 500), (500, 501))
                        world.advance_reactions(.1)
                        self.assertEqual(world.advance_limit_m(Vec2(500, 500), Vec2(1, 0), lane_margin_m=2.5,
                                                              stop_gap_m=1), float("inf"))
                        world.spawn_wave("all")
                assert_same_world(self, worlds)
                run_mixed_combat(self, worlds, 90)
                self.assertGreater(worlds[0].elapsed_seconds, 0)

    def test_wave_growth_matches_the_reference(self):
        for count in (3, 12):
            with self.subTest(count=count):
                config = settings(count + 20)
                for row in config["spawns"][count:]:
                    row["wave"] = "late"
                worlds = tuple(cls(deepcopy(config), map_size_m=1000, player_radius_m=2.5)
                               for cls in (LegacyEnemyEncounter, EnemyEncounter))
                start = (500, 500)
                for frame in range(60):
                    end = (500 + frame * .2, 500)
                    if frame == 20:
                        for world in worlds:
                            self.assertEqual(world.spawn_wave("late"), [row["id"] for row in config["spawns"][count:]])
                    for world in worlds:
                        world.advance(1 / 60, start, end)
                    assert_same_world(self, worlds)
                    start = end

    def test_carry_matches_the_reference(self):
        for world in self.worlds:
            world.carry("crowd0003", Vec2(2000, -30))
        self.assert_same_world()
        start = (500, 500)
        for frame in range(30):
            end = (500 + frame, 500)
            for world in self.worlds:
                world.advance(1 / 60, start, end)
            self.assert_same_world()
            start = end

    def test_reactions_after_combat_growth_and_reset(self):
        for world in self.worlds:
            extra = deepcopy(world.enemies["crowd0001"])
            extra.enemy_id = "extra"
            world.enemies[extra.enemy_id] = extra
            world.knock_back("extra", Vec2(-1, .25))
            world.knock_back("crowd0001", Vec2(1, 0), source="gun")
            world.damage_enemy("crowd0001", 10000)
            world.update_result(player_health=0)
        for seconds in (0., .017, .045, .25):
            for world in self.worlds:
                world.advance_reactions(seconds)
            self.assert_same_world()
        for world in self.worlds:
            world.reset()
        self.assert_same_world()

    def test_shared_flow_retains_contact_rules_and_survives_reset(self):
        self.batch.enable_pursuit_flow()
        flow = self.batch.pursuit_flow
        self.batch.reset()
        self.assertIs(self.batch.movement_batch.flow, flow)
        self.reference.reset()
        for world in self.worlds:
            world.advance(1 / 60, (500, 500), (500, 500))
        self.assert_same_world()
        for world in self.worlds:
            world.advance(1 / 60, (903, 686), (903, 686))
        self.assertNotEqual(self.batch.enemies["crowd0001"].position_xy,
                            self.reference.enemies["crowd0001"].position_xy)
