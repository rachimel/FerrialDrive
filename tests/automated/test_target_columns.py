"""표적 배열 경로가 dict 경로와 같은 시야·레이더 결과를 내는지 창 없이 검사한다."""

from contextlib import contextmanager
from dataclasses import replace
from math import hypot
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

    @contextmanager
    def dict_oracle(self, hud):
        """dict 반복 경로를 비교 기준으로 쓰는 동안만 항목에 접근 함수의 좌표를 채운다."""
        values = {key: (hud.target_position(key), hud.target_bounds(key)) for key in hud.enemies}
        for key, (position, bounds) in values.items():
            hud.enemies[key].update(position=position, world_bounds=bounds)
        try:
            yield
        finally:
            for key in values:
                del hud.enemies[key]["position"], hud.enemies[key]["world_bounds"]

    def assert_same(self, hud):
        columns = hud.target_columns
        self.assertTrue(columns.matches(hud.enemies))
        counts = []
        for with_radar in (False, True):
            hud._visible_geometry = None
            found = MovementHud._world_contacts(hud, with_radar)
            with self.dict_oracle(hud):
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

    def test_distance_switch_and_cursor_match_dict_path(self):
        app = self.make_app(300)
        hud = app.hud
        hud.distance_switch = dict(hud.distance_switch, enabled=True)
        columns = hud.target_columns
        visible = hud._world_contacts(False)[0]
        self.assertGreater(len(visible), 20)
        # 선택 표적, 전환 상태, 기준 거리를 바꿔 가며 두 경로의 선호 표적과 후보 집합을 비교한다.
        ordered = sorted(visible)
        ratios = sorted(hud._screen_distances()(key) for key in ordered)
        # 실제 거리와 정확히 같은 기준값으로 '<'와 '<=' 경계를 확인한다.
        limits = (0.05, ratios[len(ratios) // 3], ratios[len(ratios) // 2], ratios[-1], 10.0)
        outcomes = set()
        for selected in (ordered[0], ordered[len(ordered) // 2], ordered[-1]):
            for far_ratio in limits:
                for closer_ratio in (0.1, 0.6, 1.0):
                    for active in (False, True):
                        hud.distance_switch.update(far_ratio=far_ratio, near_ratio=0.0, closer_ratio=closer_ratio)
                        results = []
                        for backend in (columns, None):
                            with self.dict_oracle(hud):
                                hud.target_columns = backend
                                hud.selected_target_id = selected
                                hud.distance_switch_active = active
                                hud.manual_lock_remaining_seconds = 0
                                preferred, found, delay = hud.distance_switch_preference(set(visible), 0)
                                results.append((preferred, set(found), delay, hud.distance_switch_active))
                                hud.target_columns = columns
                        hud.target_columns = columns
                        self.assertEqual(results[0], results[1], (selected, far_ratio, closer_ratio, active))
                        outcomes.add((results[0][0] is None, results[0][0] == selected, len(results[0][1])))
        self.assertGreater(len(outcomes), 3)

        # 커서 최근접. 적 위치와 정확히 같은 점, 두 적의 중점, 화면 밖을 포함한다.
        positions = [hud.target_position(key) for key in ordered]
        cursors = [positions[0], positions[-1], tuple((a + b) / 2 for a, b in zip(positions[0], positions[1])),
                   (0.0, 0.0), tuple(hud.player_world)]
        for mx, my in cursors:
            expected = min((hypot(hud.target_position(key)[0] - mx, hud.target_position(key)[1] - my), key)
                           for key in visible)
            self.assertEqual(columns.nearest(visible, mx, my), expected)
        self.assertIsNone(columns.nearest(set(), 0, 0))
        self.assertEqual(columns.ids_closer_than(set(), 1.0, 0, 0), set())

    def test_equal_distances_break_ties_by_id(self):
        app = self.make_app(100)
        columns = app.hud.target_columns
        keys = columns.keys[:6]
        for column, (dx, dy) in enumerate(((3, 4), (4, 3), (-3, 4), (5, 0), (0, -5), (9, 9))):
            columns.x[column], columns.y[column] = dx, dy
        self.assertEqual(columns.nearest(set(keys), 0, 0), min((5.0, key) for key in keys[:5]))
        self.assertEqual(columns.ids_closer_than(set(keys), 5.0, 0, 0), set())
        self.assertEqual(columns.ids_closer_than(set(keys), 5.000001, 0, 0), set(keys[:5]))

    def test_projection_scale_matches_screen_distances(self):
        app = self.make_app(100)
        columns = app.hud.target_columns
        keys = set(columns.keys[:40])
        origin_x, origin_y, zoom, half_width, half_height = 13.25, -7.5, 2.5, 960.0, 540.0
        exact = {key: hypot((app.hud.target_position(key)[0] - origin_x) * zoom / half_width,
                            (app.hud.target_position(key)[1] - origin_y) * zoom / half_height) for key in keys}
        projection = origin_x, origin_y, zoom, half_width, half_height
        self.assertEqual(columns.nearest(keys, *projection), min((value, key) for key, value in exact.items()))
        limit = sorted(exact.values())[len(exact) // 2]
        self.assertEqual(columns.ids_closer_than(keys, limit, *projection),
                         {key for key, value in exact.items() if value < limit})

    def test_small_encounter_keeps_columns(self):
        app = self.make_app(20)
        visible, contacts = self.assert_same(app.hud)
        self.assertTrue(visible)
        self.assertTrue(contacts)


if __name__ == "__main__":
    unittest.main()
