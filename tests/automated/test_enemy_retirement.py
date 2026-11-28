"""사망 처리가 끝난 적의 활성 버퍼 퇴장과 ID 조회 유지를 창 없이 검사한다."""

from pathlib import Path
from random import Random
import unittest

from ferrial_drive.combat.encounter_application import EncounterApplication


ROOT = Path(__file__).resolve().parents[2]


class EnemyRetirementTests(unittest.TestCase):
    def make_app(self, count):
        app = EncounterApplication(ROOT / "samples/sword_movement/movement_config.json",
            encounter_path=ROOT / "samples/combat_test_v1_5/encounter.json",
            enemy_count=count, enemy_spacing_m=6, player_hp=10**9, demo=True, mute=True)
        app.hud = app.hud_type(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                              ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        app.hud.reset_training()
        app.controller.health = app.hud.state.hud.player_health
        app.bind_hud_world()
        return app

    def kill(self, app, keys):
        for key in keys:
            app.hud.damage_targets([(key, 10**9)])
            app.encounter.damage_enemy(key, 10**9)

    def step(self, app, frames=1):
        position = app.controller.position_m
        for _ in range(frames):
            app.sync_encounter_health()
            app.encounter.advance(1 / 60, position, position)
            app.bind_hud_world()
            app.sync_encounter_health()
            app.retire_defeated_enemies()
            app.hud.update_world_view(1 / 60)

    def check_storage(self, app):
        enemies = app.encounter.enemies
        storage = enemies.storage
        self.assertEqual([view._key for view in storage.views], list(enemies))
        for row, view in enumerate(storage.views):
            self.assertEqual(storage.index(view.eid), row)
            self.assertEqual((view._record.x, view._record.y), (storage.records[row].x, storage.records[row].y))

    def test_survivor_only_remains_and_dead_stay_addressable(self):
        app = self.make_app(300)
        enemies = app.encounter.enemies
        keys = list(enemies)
        survivor = keys[137]
        before = {key: (enemies[key].position_m, enemies[key].profile) for key in keys}
        order = Random(3).sample([key for key in keys if key != survivor], len(keys) - 1)
        # 일부씩 죽여 중간 행 제거와 여러 구간 압축을 거친다.
        for start in range(0, len(order), 71):
            self.kill(app, order[start:start + 71])
            self.step(app, 3)
            self.check_storage(app)
        self.step(app, 90)
        self.check_storage(app)
        self.assertEqual(list(enemies), [survivor])
        self.assertEqual(len(enemies), 1)
        self.assertEqual(list(app.hud.enemies), [survivor])
        self.assertEqual((len(enemies.retired), enemies.total_count), (299, 300))
        self.assertEqual(app.encounter.result, "running")
        dead = order[0]
        self.assertIn(dead, enemies)
        self.assertIn(dead, app.hud.enemies)
        self.assertFalse(enemies[dead].alive)
        self.assertIs(enemies.get(dead).profile, before[dead][1])
        self.assertEqual(app.hud.enemies[dead]["health"].current, 0)
        self.assertEqual(dict(enemies.all_items()).keys(), set(keys))
        self.kill(app, [survivor])
        self.step(app, 90)
        self.assertEqual((len(enemies), len(app.hud.enemies), app.encounter.result), (0, 0, "victory"))
        self.step(app, 5)  # 활성 적이 없어도 갱신할 수 있다.
        app.encounter.reset()
        self.assertEqual((len(enemies), len(enemies.retired)), (300, 0))
        self.check_storage(app)

    def test_death_presentation_and_deferred_defeat_stay_active(self):
        app = self.make_app(100)
        enemies = app.encounter.enemies
        dying, deferred = list(enemies)[:2]
        app.encounter.sprite_death_seconds = {kind: .5 for kind in ("small", "medium", "humanoid")}
        app.hud.damage_targets([(deferred, 10**9)], overkill=True)
        app.encounter.damage_enemy(deferred, 10**9, defer_defeat=True)
        self.kill(app, [dying])
        self.step(app, 6)
        self.assertIn(dying, list(enemies))  # 사망 연출 중
        self.assertIn(deferred, list(enemies))  # 처치 보류
        self.step(app, 60)
        self.assertNotIn(dying, list(enemies))
        self.assertIn(deferred, list(enemies))
        app.hud.resolve_ultimate_defeats([deferred])
        app.encounter.resolve_deferred_defeats([deferred])
        self.step(app, 60)
        self.assertNotIn(deferred, list(enemies))
        self.assertNotIn(deferred, list(app.hud.enemies))
        self.check_storage(app)


if __name__ == "__main__":
    unittest.main()
