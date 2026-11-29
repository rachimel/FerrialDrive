"""배치 표적 좌표의 순서·사망·처치 보류와 HUD 좌표 공유를 검사한다."""

from dataclasses import replace
from pathlib import Path
import unittest

from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.geometry import Vec2


ROOT = Path(__file__).resolve().parents[2]


class TargetSyncTests(unittest.TestCase):
    def make_app(self, count):
        app = EncounterApplication(ROOT / 'samples/sword_movement/movement_config.json',
            encounter_path=ROOT / 'samples/combat_test_v1_5/encounter.json',
            enemy_count=count, demo=True, mute=True)
        app.hud = app.hud_type(ROOT / 'samples/ui_unit_test_v2/ui_config.json',
                              ROOT / 'samples/ui_unit_test_v2/hud_sample.json')
        return app

    def test_batch_positions_preserve_live_order_and_projection(self):
        app = self.make_app(1000)
        batch = app.encounter.movement_batch
        if batch is None:
            self.skipTest('NumPy·Numba가 필요하다.')
        enemies = list(app.encounter.enemies.values())
        enemies[4].health = 0
        enemies[5].health = 0
        enemies[5].defeat_deferred = True
        enemies[64].position_m = Vec2(123.125, 789.3125)
        ppm, scale = 7.1, .37
        found = list(batch.living_positions(app.encounter.enemies.storage, ppm, scale))
        expected = [(e, e.position_xy, e.position_xy[0] * ppm, e.position_xy[1] * ppm * scale)
                    for e in enemies if e.alive]
        self.assertEqual(found, expected)
        app.encounter.reset()
        found = list(batch.living_positions(app.encounter.enemies.storage, ppm, scale))
        self.assertEqual([e for e, *_ in found], list(app.encounter.enemies.values()))

    def test_batch_sync_keeps_snapshots_and_refreshes_hud_body_position(self):
        app = self.make_app(1000)
        app.bind_hud_world()
        enemy = next(iter(app.encounter.enemies.values()))
        key = enemy.enemy_id
        old = app.find_sword_target(key)
        if app.hud.target_columns is None:
            app.hud.enemies[key]['body_position'] = (0., 0.)
        has_body = lambda: app.hud.target_anchor(key) != app.hud.target_position(key)
        enemy.position_m += Vec2(1, 2)
        app.bind_hud_world()
        self.assertFalse(has_body())
        self.assertNotEqual(old.position_m, app.find_sword_target(key).position_m)
        target = app.targets_by_id[key]
        self.assertEqual(app.hud.target_position_m(key), target.position_m)
        self.assertEqual(app.hud.target_position(key), target.center_xy)
        app.enemy_sprite_bounds[enemy.profile.kind] = (-8, -12, 16, 20)
        app.bind_hud_world()
        self.assertTrue(has_body())
        center = target.center_xy
        enemy.profile = replace(enemy.profile, height_pixels=enemy.profile.height_pixels + 3)
        app.bind_hud_world()
        self.assertNotEqual(target.center_xy, center)
        app.enemy_sprite_bounds.clear()
        app.bind_hud_world()
        self.assertFalse(has_body())
        enemy.health = 0
        app.bind_hud_world()
        self.assertNotIn(key, app.targets_by_id)
