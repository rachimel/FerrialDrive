"""궁극기 효과 생성 제한이 게임 결과를 바꾸지 않고 효과 수만 줄이는지 창 없이 검사한다."""

import json
from pathlib import Path
from random import seed
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.combat.effect_budget import EffectBudget, select_requests, spread_indices
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.sword_contact import SwordContactEffects
from ferrial_drive.combat.ultimate_visuals import UltimateVisuals


ROOT = Path(__file__).resolve().parents[2]


class EffectBudgetTests(unittest.TestCase):
    def test_allows_full_capacity_then_refills_over_lifetime(self):
        budget = EffectBudget(10, .5)
        self.assertEqual(budget.take(7, 1.0), 7)
        self.assertEqual(budget.take(7, 1.0), 3)
        self.assertEqual(budget.take(7, 1.0), 0)
        self.assertEqual(budget.take(7, 1.25), 5)
        self.assertEqual(budget.take(100, 9.0), 10)

    def test_fractional_refill_accumulates(self):
        budget = EffectBudget(2, 1.0)
        budget.take(2, 0.0)
        self.assertEqual([budget.take(5, step / 8) for step in range(1, 9)], [0, 0, 0, 1, 0, 0, 0, 1])

    def test_selection_is_even_and_keeps_priority(self):
        self.assertEqual(spread_indices(4, 9), {0, 1, 2, 3})
        self.assertEqual(spread_indices(100, 4), {12, 37, 62, 87})
        self.assertEqual(spread_indices(10, 0), set())
        chosen = select_requests(EffectBudget(4, 1.0), 100, 0.0, priority=[3])
        self.assertEqual(len(chosen), 4)
        self.assertIn(3, chosen)
        empty = EffectBudget(1, 1.0)
        empty.take(1, 0.0)
        self.assertEqual(select_requests(empty, 5, 0.0, priority=[2]), {2})


class SparkLifetimeTests(unittest.TestCase):
    def test_skipped_spark_lifetime_matches_emitted_lifetime(self):
        config = json.loads((ROOT / "samples/sword_movement/movement_config.json").read_text(encoding="utf-8"))
        contact = SwordContactEffects(config["sword_effects"]["contact_effects"])
        for number in range(50):
            name = f"crowd{number:04d}"
            self.assertEqual(contact.metal_spark_lifetime(UltimateVisuals.spark_random(name)),
                             contact.emit_metal_sparks(Vec2(0, 0), Vec2(1, 0), UltimateVisuals.spark_random(name),
                                                       level_scale=1.25))


class UltimateEffectBudgetParityTests(unittest.TestCase):
    def run_cast(self, count, *, limited):
        seed(7)
        app = EncounterApplication(ROOT / "samples/sword_movement/movement_config.json",
            encounter_path=ROOT / "samples/combat_test_v1_5/encounter.json",
            enemy_count=count, enemy_spacing_m=1.2, player_hp=10**9, demo=True, mute=True)
        app.hud = app.hud_type(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                              ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        app.hud.reset_training()
        app.controller.health = app.hud.state.hud.player_health
        app.bind_hud_world()
        app.aim = Mock(return_value=(1, 0))
        app.set_energy_level(3)
        app.hud.set_energy_amount(app.hud.energy_amount.recover(100))
        self.assertTrue(app.start_ultimate())
        flashes = []
        app.ultimate_effects = Mock()
        app.ultimate_effects.emit_hit.side_effect = lambda position, *args: flashes.append(position) or .23
        shockwaves = app.hit_shockwaves
        waves, energy, sparks = [], [], []
        # 공개 demo에는 접촉 효과가 없어 설정의 값으로 연결해 불꽃 경로도 검사한다.
        config = json.loads((ROOT / "samples/sword_movement/movement_config.json").read_text(encoding="utf-8"))
        contact = SwordContactEffects(config["sword_effects"]["contact_effects"])
        app.sword_effects = SimpleNamespace(contact_effects=contact)
        original_wave, original_energy = shockwaves.emit, shockwaves.emit_energy_particles
        shockwaves.emit = lambda *a, **k: waves.append(1) or original_wave(*a, **k)
        shockwaves.emit_energy_particles = lambda *a, **k: energy.append(1) or original_energy(*a, **k)
        original_sparks = contact.emit_metal_sparks
        contact.emit_metal_sparks = lambda *a, **k: sparks.append(1) or original_sparks(*a, **k)
        cast, trace = app.ultimate.cast, []
        everything = patch("ferrial_drive.combat.ultimate_visuals.select_requests",
                           lambda budget, number, now, priority=(): set(range(number)))
        if not limited:
            everything.start()
            self.addCleanup(everything.stop)
        for _ in range(600):
            app.apply_ultimate_hits(app.move_ultimate(1 / 40))
            trace.append((round(cast.elapsed_seconds, 6), app.hud.state.hud.total_damage_dealt,
                          app.hud.state.hud.combo_count, len(app.hud.pending_recovery), cast.shake_count))
            if cast.finished:
                break
        if not limited:
            everything.stop()
        self.assertTrue(cast.finished)
        enemies = {key: (enemy.health, enemy.defeat_deferred) for key, enemy in app.encounter.enemies.all_items()}
        return dict(targets=len(cast.target_ids), trace=trace, enemies=enemies,
                    hit_end=cast.hit_effect_end_seconds, duration=cast.duration_seconds,
                    recovery=sorted(app.hud.pending_recovery),
                    counts=(len(flashes), len(waves), len(energy), len(sparks)))

    def assert_same_game(self, full, limited):
        for key in ("targets", "trace", "enemies", "recovery"):
            self.assertEqual(limited[key], full[key], key)
        # 생략한 효과의 수명도 반영하므로 연출 종료 시점까지 같아야 한다.
        for key in ("hit_end", "duration"):
            self.assertEqual(limited[key], full[key], key)

    def test_small_cast_is_unchanged(self):
        full, limited = self.run_cast(12, limited=False), self.run_cast(12, limited=True)
        self.assertGreater(full["targets"], 0)
        self.assert_same_game(full, limited)
        self.assertEqual(limited["counts"], full["counts"])

    def test_crowded_cast_keeps_game_results_and_creates_fewer_effects(self):
        full, limited = self.run_cast(1000, limited=False), self.run_cast(1000, limited=True)
        self.assertGreater(full["targets"], 150)
        self.assert_same_game(full, limited)
        for index, name in enumerate(("섬광", "충격파", "에너지 입자", "불꽃")):
            self.assertLessEqual(limited["counts"][index], full["counts"][index], name)
        self.assertGreater(full["counts"][3], 0)
        self.assertLess(limited["counts"][2], full["counts"][2])
        self.assertLess(limited["counts"][3], full["counts"][3])
        print(f"\n표적 {full['targets']}: 섬광·충격파·입자·불꽃 {full['counts']} -> {limited['counts']}")


if __name__ == "__main__":
    unittest.main()
