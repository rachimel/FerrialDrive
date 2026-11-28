"""표적 배열 경로가 dict 경로와 같은 시야·레이더 결과를 내는지 창 없이 검사한다."""

from dataclasses import replace
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.ui.movement_hud import MovementHud
from ferrial_drive.ui.target_columns import create_target_columns


ROOT = Path(__file__).resolve().parents[2]


class TargetColumnTests(unittest.TestCase):
    def make_app(self, count):
        app = EncounterApplication(ROOT / "samples/sword_movement/movement_config.json",
            encounter_path=ROOT / "samples/combat_test_v1_5/encounter.json",
            enemy_count=count, enemy_spacing_m=4, demo=True, mute=True)
        with patch.dict(os.environ, {"FDRIVE_TARGET_BACKEND": "columns"}):
            app.hud = app.hud_type(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                                  ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        if app.encounter.movement_batch is None:
            self.skipTest("NumPy·Numba가 필요하다.")
        app.hud.enemies = {}
        app.controller.health = app.hud.state.hud.player_health
        app.bind_hud_world()
        return app

    def assert_same(self, hud):
        columns = hud.target_columns
        self.assertTrue(columns.matches(hud.enemies))
        counts = []
        for with_radar in (False, True):
            hud._visible_geometry = None
            found = MovementHud._world_contacts(hud, with_radar)
            hud.target_columns = None
            try:
                hud._visible_geometry = None
                expected = MovementHud._world_contacts(hud, with_radar)
            finally:
                hud.target_columns, hud._visible_geometry = columns, None
            self.assertEqual(found, expected)
            counts.append((len(found[0]), len(found[1])))
        return counts[1]

    def test_default_backend_is_columns(self):
        with patch.dict(os.environ):
            os.environ.pop("FDRIVE_TARGET_BACKEND", None)
            self.assertIsNotNone(create_target_columns())

    def test_backend_selection(self):
        for value, expected in (("dict", False), ("columns", True)):
            with patch.dict(os.environ, {"FDRIVE_TARGET_BACKEND": value}):
                self.assertEqual(create_target_columns() is not None, expected)
        with patch.dict(os.environ, {"FDRIVE_TARGET_BACKEND": "cpp"}), self.assertRaises(ValueError):
            create_target_columns()

    def test_movement_health_defeat_and_replacement(self):
        app = self.make_app(200)
        hud, enemies = app.hud, app.encounter.enemies
        visible, contacts = self.assert_same(hud)
        self.assertTrue(visible)
        self.assertTrue(contacts)

        near = sorted(hud._world_contacts(False)[0])[:4]
        for key in near[:2]:
            enemies[key].position_m += Vec2(300, 1.25)
        app.bind_hud_world()
        self.assert_same(hud)

        # 처치 보류는 체력 0에서도 활성이며, 해제하면 빠진다.
        deferred, killed = near[2], near[3]
        hud.damage_targets([(deferred, 10**6)], overkill=True)
        self.assertIn(deferred, hud._world_contacts(False)[0])
        self.assert_same(hud)
        hud.resolve_ultimate_defeats([deferred])
        self.assertNotIn(deferred, hud._world_contacts(False)[0])
        self.assert_same(hud)
        hud.damage_targets([(killed, 10**6)])
        self.assertNotIn(killed, hud._world_contacts(False)[0])
        self.assert_same(hud)

        # 교전 쪽 체력 동기화와 사망 뒤 갱신.
        enemy = enemies[near[0]]
        enemy.health = 0
        app.encounter.changed_health_ids.add(near[0])
        app.sync_encounter_health()
        app.bind_hud_world()
        self.assert_same(hud)

        # 같은 ID의 적 교체.
        key = near[1]
        enemies[key] = replace(enemies[key].__deepcopy__({}), position_m=Vec2(*app.controller.position_m) + Vec2(3, 3))
        app.bind_hud_world()
        self.assert_same(hud)

    def test_profile_and_sprite_geometry_changes(self):
        app = self.make_app(100)
        enemy = next(iter(app.encounter.enemies.values()))
        enemy.profile = replace(enemy.profile, height_pixels=enemy.profile.height_pixels + 7)
        app.bind_hud_world()
        self.assert_same(app.hud)
        app.enemy_sprite_bounds[enemy.profile.kind] = (-80, -120, 160, 200)
        app.bind_hud_world()
        self.assert_same(app.hud)

    def test_small_encounter_uses_dict_path(self):
        app = self.make_app(20)
        self.assertFalse(app.hud.target_columns.matches(app.hud.enemies))
        self.assertTrue(app.hud._world_contacts(True)[0])


if __name__ == "__main__":
    unittest.main()
