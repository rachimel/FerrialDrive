"""HUD 항목 원본(legacy_target_sync)과 배열 원본의 HUD 표적 좌표가 같은 진행에서 일치하는지 창 없이 검사한다."""

from dataclasses import replace
from pathlib import Path
import unittest

from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.geometry import Vec2
from tests.automated.legacy_target_sync import LegacyTargetApplication


ROOT = Path(__file__).resolve().parents[2]


class TargetSourceParityTests(unittest.TestCase):
    def make_app(self, application, count):
        app = application(ROOT / "samples/sword_movement/movement_config.json",
            encounter_path=ROOT / "samples/combat_test_v1_5/encounter.json",
            enemy_count=count, enemy_spacing_m=4, player_hp=10**9, demo=True, mute=True)
        app.hud = app.hud_type(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                               ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        app.hud.reset_training()
        app.controller.health = app.hud.state.hud.player_health
        app.bind_hud_world()
        return app

    def step(self, app, frames):
        position = app.controller.position_m
        for _ in range(frames):
            app.sync_encounter_health()
            app.encounter.advance(1 / 60, position, position)
            app.bind_hud_world()
            app.sync_encounter_health()
            app.retire_defeated_enemies()
            app.hud.update_world_view(1 / 60)

    def state(self, app):
        hud = app.hud
        keys = [*hud.enemies, *hud.enemies.retired]
        coordinates = {key: (hud.target_position(key), hud.target_anchor(key), hud.target_bounds(key),
                             hud.target_position_m(key)) for key in keys}
        visible, contacts = hud._world_contacts(True)
        return coordinates, visible, contacts, hud.selected_target_id

    def compare(self, apps, label):
        expected, found = (self.state(app) for app in apps)
        self.assertEqual(set(found[0]), set(expected[0]), label)
        for key, values in expected[0].items():
            self.assertEqual(found[0][key], values, (label, key))
        self.assertEqual(found[1:], expected[1:], label)

    def run_pair(self, apps, label, operation, frames=3):
        for app in apps:
            operation(app)
            self.step(app, frames)
        self.compare(apps, label)

    def kill(self, app, keys):
        for key in keys:
            app.hud.damage_targets([(key, 10**9)])
            app.encounter.damage_enemy(key, 10**9)

    def assert_array_source(self, app):
        """배열 경로의 활성 교전 항목에는 좌표를 쓰지 않는다."""
        for key, entry in app.hud.enemies.items():
            self.assertNotIn("position", entry, key)

    def run_scenario(self, count):
        apps = self.make_app(LegacyTargetApplication, count), self.make_app(EncounterApplication, count)
        self.assertEqual(len(apps[1].encounter.enemies), count)
        self.assertTrue(apps[1].hud.enemies)
        self.assert_array_source(apps[1])
        self.compare(apps, "시작")
        self.run_pair(apps, "이동", lambda app: None, 30)
        keys = list(apps[0].encounter.enemies)

        def push(app):
            for key in keys[:5]:
                app.encounter.enemies[key].position_m += Vec2(3, 1.25)
        self.run_pair(apps, "위치 변경", push)

        # 처치 보류: 체력 0에서도 남아 있다가 해제 뒤 퇴장한다.
        deferred = keys[-3:]

        def defer(app):
            app.hud.damage_targets([(key, 10**9) for key in deferred], overkill=True)
            for key in deferred:
                app.encounter.damage_enemy(key, 10**9, defer_defeat=True)
        self.run_pair(apps, "처치 보류", defer, 10)

        def resolve(app):
            app.hud.resolve_ultimate_defeats(deferred)
            app.encounter.resolve_deferred_defeats(deferred)
        self.run_pair(apps, "보류 해제", resolve, 1)

        # 사망 연출 중과 퇴장 뒤의 마지막 위치. 일부씩 죽여 배열을 여러 번 다시 만든다.
        alive = [key for key in keys if key not in deferred]
        doomed = alive[:max(0, len(alive) - 6)]
        for index in range(0, len(doomed), 17):
            chunk = doomed[index:index + 17]
            self.run_pair(apps, f"처치 {index}", lambda app: self.kill(app, chunk), 2)
        self.run_pair(apps, "퇴장 완료", lambda app: None, 150)
        self.assertTrue(apps[0].hud.enemies.retired)
        self.assert_array_source(apps[1])

    def test_encounter_sizes_around_array_threshold(self):
        for count in (1, 7, 63, 64, 65, 200):
            with self.subTest(count=count):
                self.run_scenario(count)

    def test_all_enemies_defeated(self):
        """적이 0기가 된 뒤에도 좌표 접근·접촉 결과가 같다."""
        apps = self.make_app(LegacyTargetApplication, 7), self.make_app(EncounterApplication, 7)
        keys = list(apps[0].encounter.enemies)
        self.run_pair(apps, "전멸", lambda app: self.kill(app, keys), 2)
        self.run_pair(apps, "전멸 뒤 퇴장", lambda app: None, 150)
        for app in apps:
            self.assertFalse(app.encounter.enemies.storage.views and any(e.alive for e in app.encounter.enemies.values()))
            self.assertEqual(app.sword_targets, [])

    def test_geometry_replacement_and_reset(self):
        """형상 변경·같은 ID 교체·부활·리셋 뒤에도 두 경로의 좌표가 같다."""
        apps = self.make_app(LegacyTargetApplication, 40), self.make_app(EncounterApplication, 40)
        keys = list(apps[0].encounter.enemies)

        def reshape(app):
            enemy = app.encounter.enemies[keys[0]]
            enemy.profile = replace(enemy.profile, height_pixels=enemy.profile.height_pixels + 7)
            app.enemy_sprite_bounds[enemy.profile.kind] = (-80, -120, 160, 200)
        self.run_pair(apps, "형상 변경", reshape)

        def swap(app):
            enemies = app.encounter.enemies
            enemies[keys[1]] = replace(enemies[keys[1]].__deepcopy__({}), position_m=Vec2(5, 5))
        self.run_pair(apps, "같은 ID 교체", swap)

        def zoom(app):
            app.enemy_sprite_scale *= 1.25
        self.run_pair(apps, "스프라이트 배율", zoom)

        def reset(app):
            app.encounter.reset()
            app.hud.enemies.clear()
            app.hud.target_columns and app.hud.target_columns.invalidate()
        self.run_pair(apps, "교전 리셋", reset)
        self.run_pair(apps, "리셋 뒤 진행", lambda app: None, 30)
        self.assertEqual(len(apps[1].hud.enemies), 40)


if __name__ == "__main__":
    unittest.main()
