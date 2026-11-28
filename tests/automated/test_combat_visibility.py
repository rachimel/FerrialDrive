"""두 HUD 시야와 군집 적 선별의 경계·순서·상태 동등성을 검사한다."""

import json
from pathlib import Path
from random import Random
from types import SimpleNamespace
import unittest

from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.encounter_view import EncounterView
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.projectile_storage import EnemyProjectile
from ferrial_drive.combat.training_ground import GroundProjection
from ferrial_drive.ui.movement_hud import MovementHud


class CombatVisibilityTests(unittest.TestCase):
    def test_projectile_tail_culling_and_spawn_order_after_removal(self):
        root = Path(__file__).resolve().parents[2]
        settings = json.loads((root / "samples/combat_test_v1_5/encounter.json").read_bytes())
        world = EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)
        if world.movement_batch is None:
            self.skipTest("군집 배치 백엔드 없음")
        view = EncounterView.__new__(EncounterView)
        view.camera = LookAheadCamera(640, 480)
        view.camera.reset((320, 240))
        view.projection = GroundProjection(10, .5)
        for i in range(40):
            point = Vec2(65 if i == 0 else i * 2, 60)
            world.projectiles.append(EnemyProjectile(f"owner-{i}", point, point, Vec2(1, 0), 100, 5, 1))
        for _ in range(2):
            reference = SimpleNamespace(projectiles=world.projectiles)
            expected = list(view._visible_projectiles(reference, (640, 480)))
            self.assertTrue(expected)
            self.assertEqual(list(view._visible_projectiles(world, (640, 480))), expected)
            expected_with_owner = list(view._visible_projectiles(reference, (640, 480), include_owner=True))
            self.assertEqual(list(view._visible_projectiles(world, (640, 480), include_owner=True)), expected_with_owner)
            world.projectiles.discard(world.projectiles[1])

    def test_hud_matches_both_original_viewports(self):
        hud = MovementHud.__new__(MovementHud)
        hud._visible_geometry = None
        hud._tracks_encounter_geometry = False
        hud.camera = LookAheadCamera(640, 480)
        rng = Random(93)
        hud.enemies = {}
        for index in range(1000):
            point = rng.uniform(-800, 800), rng.uniform(-500, 500)
            entry = {"position": point, "health": SimpleNamespace(current=index % 3),
                     "defeat_deferred": index % 7 == 0}
            if index % 5:
                entry["world_bounds"] = (*point, rng.uniform(1, 130), rng.uniform(1, 160))
            hud.enemies[index] = entry
        for zoom in (.5, 1., 1.85):
            hud.camera.update((0, 0), None, 1, target_zoom=zoom)
            for hud.player_world in ((0, 0), (-51, 37), (500, -250)):
                expected = set()
                for key, entry in hud.enemies.items():
                    bounds = entry.get("world_bounds", (*entry["position"], 1, 1))
                    if (hud.target_is_active(entry) and hud.bounds_intersect_view(bounds)
                            and hud.bounds_intersect_view(bounds, hud.player_world)):
                        expected.add(key)
                self.assertEqual(hud.visible_candidate_ids(), expected)
        hud.enemies = {"defeated": {"health": SimpleNamespace(current=0)}}
        self.assertEqual(hud.visible_candidate_ids(), set())

    def test_dense_cull_preserves_order_and_death_states(self):
        root = Path(__file__).resolve().parents[2]
        settings = json.loads((root / "samples/combat_test_v1_5/encounter.json").read_bytes())
        settings["spawns"] = [{"id": str(i), "profile": "small", "position_m": [i + 12, 12]}
                              for i in range(90)]
        world = EnemyEncounter(settings, map_size_m=1000, player_radius_m=2.5)
        if world.movement_batch is None:
            self.skipTest("군집 배치 백엔드 없음")
        view = EncounterView.__new__(EncounterView)
        view.camera = LookAheadCamera(640, 480)
        view.projection = GroundProjection(16, .5)
        for i, enemy in enumerate(world.enemies.values()):
            enemy.health = i % 2
            enemy.death_remaining_seconds = .1 if i % 3 == 0 else 0
            enemy.defeat_deferred = i % 5 == 0
        for position in ((0, 0), (590, 210), (1400, 100)):
            view.camera.reset(position)
            regular = list(view.visible_enemies(world.enemies.values(), (640, 480)))
            batched = list(view.visible_enemies(world.enemies.values(), (640, 480), encounter=world))
            self.assertEqual(batched, regular)
