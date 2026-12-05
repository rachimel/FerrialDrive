"""플레이어 자동 가드의 계산·훈련장 연결과 밸런스 CSV 기본 적용 검사."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from ferrial_drive.combat.balance_csv import (DEFAULT_BALANCE_CSV, load_combat_balance_csv, load_default_balance,
                                              split_encounter_overrides)
from automate.balance_export import DEFAULT_ENCOUNTERS, apply_balance, encounter_overrides_for
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.energy import EnergyAmount
from ferrial_drive.combat.guard import GuardSettings, resolve_guard
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.combat.movement_launcher import launch_movement_test
from ferrial_drive.ui.movement_hud import MovementHud
from game.application import GameApplication

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "samples/sword_movement/movement_config.json"


class GuardRuleTests(unittest.TestCase):
    def resolve(self, damage, **options):
        options = {"level": 3, "energy": 700, **options}
        return resolve_guard(GuardSettings(), damage, **options)

    def test_ratio_then_level_limit_then_break(self):
        rows = ((75, 38, 37), (140, 90, 50), (150, 100, 50), (151, 151, 0))
        for damage, taken, reduced in rows:
            result = self.resolve(damage)
            self.assertEqual((result.damage, result.reduced), (taken, reduced), damage)
        self.assertTrue(self.resolve(151).broken)
        self.assertFalse(self.resolve(150).broken)

    def test_limit_follows_level_before_the_hit(self):
        self.assertEqual([self.resolve(75, level=level).damage for level in (1, 2, 3)], [50, 40, 38])

    def test_energy_shortage_reduces_only_what_it_can_pay(self):
        result = self.resolve(75, energy=10)
        self.assertEqual((result.damage, result.reduced, result.energy_cost), (65, 10, 10))
        self.assertEqual(self.resolve(75, energy=0).damage, 75)

    def test_cost_ratio(self):
        result = resolve_guard(GuardSettings(energy_cost_per_damage=2), 75, level=3, energy=20)
        self.assertEqual((result.reduced, result.energy_cost), (10, 20))

    def test_disabled_and_broken_spend_nothing(self):
        for result in (self.resolve(75, enabled=False), self.resolve(200)):
            self.assertEqual((result.reduced, result.energy_cost), (0, 0))

    def test_free_skips_only_the_cost(self):
        result = self.resolve(140, energy=0, free=True)
        self.assertEqual((result.reduced, result.energy_cost), (50, 0))
        self.assertTrue(self.resolve(151, free=True).broken)

    def test_threshold_must_leave_room_for_the_limit(self):
        with self.assertRaises(ValueError):
            GuardSettings(break_threshold=100)


class GuardApplicationTests(unittest.TestCase):
    def setUp(self):
        self.app = MovementApplication(CONFIG, demo=True, mute=True)
        self.app.hud = MovementHud(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                                   ROOT / "samples/ui_unit_test_v2/hud_sample.json",
                                   overdrive_settings=self.app.overdrive_settings,
                                   energy_settings=self.app.energy_settings)
        self.app.bind_hud_world()

    def hp(self):
        return self.app.hud.state.hud.player_health.current

    def charge(self, amount, overdrive_amount=0):
        self.app.hud.set_energy_amount(EnergyAmount(amount, overdrive_amount, self.app.energy_settings))

    def test_hit_spends_energy_and_still_takes_damage(self):
        self.charge(700 - 1)
        before = self.hp()
        self.app.apply_player_damage(75)
        self.assertEqual(before - self.hp(), 38)
        # 경감한 피해 37에 1당 에너지 2를 쓴다.
        self.assertAlmostEqual(self.app.hud.energy_amount.amount, 699 - 37 * 2)

    def test_toggle_off_takes_full_damage(self):
        self.charge(500)
        self.app.toggle_guard()
        before = self.hp()
        self.app.apply_player_damage(75)
        self.assertEqual(before - self.hp(), 75)
        self.assertAlmostEqual(self.app.hud.energy_amount.amount, 500)
        self.assertEqual(self.app.hud.state.guard_status, "off")

    def test_depleted_guard_resumes_when_energy_returns(self):
        self.charge(0)
        self.app.sync_guard_status()
        self.assertEqual(self.app.hud.state.guard_status, "depleted")
        self.charge(100)
        self.app.sync_guard_status()
        self.assertEqual(self.app.hud.state.guard_status, "on")

    def test_standby_is_free(self):
        self.charge(700, 200)
        self.assertTrue(self.app.hud.overdrive_controller.ready)
        before = self.hp()
        self.app.apply_player_damage(75)
        self.assertEqual(before - self.hp(), 38)
        self.assertAlmostEqual(self.app.hud.energy_amount.amount, 700)

    def test_break_hit_disables_the_guard_until_it_restores(self):
        self.charge(500)
        self.app.apply_player_damage(151)
        self.assertEqual(self.app.hud.state.guard_status, "broken")
        self.assertAlmostEqual(self.app.hud.energy_amount.amount, 500)
        self.assertAlmostEqual(self.app.guard_broken_seconds, 5)
        before = self.hp()
        self.app.apply_player_damage(75)
        self.assertEqual(before - self.hp(), 75)
        self.assertAlmostEqual(self.app.hud.energy_amount.amount, 500)
        # 해제 중의 추가 강타는 대기 시간을 늘리지 않는다.
        self.app.guard_broken_seconds = 2
        self.app.apply_player_damage(151)
        self.assertEqual(self.app.guard_broken_seconds, 2)
        self.app.guard_broken_seconds = 0
        self.app.sync_guard_status()
        self.assertEqual(self.app.hud.state.guard_status, "on")

    def test_toggling_does_not_skip_the_restore_wait(self):
        self.charge(500)
        self.app.apply_player_damage(151)
        self.app.toggle_guard()
        self.assertEqual(self.app.hud.state.guard_status, "off")
        self.app.toggle_guard()
        self.assertEqual(self.app.hud.state.guard_status, "broken")
        self.assertFalse(self.app.guard_active())

    def test_no_broken_icon_without_an_active_guard(self):
        for amount, toggle, expected in ((0, False, "depleted"), (500, True, "off")):
            self.charge(amount)
            if toggle:
                self.app.toggle_guard()
            self.app.apply_player_damage(151)
            self.assertEqual(self.app.hud.state.guard_status, expected)

    def test_icon_images_exist(self):
        settings = self.app.hud.config.data["v2"]["style"]["guard_icon"]
        for path in settings["images"].values():
            self.assertTrue((self.app.hud.config.path.parent / path).is_file(), path)

    def test_reset_turns_guard_back_on(self):
        self.app.toggle_guard()
        self.app.playback = Mock()  # 화면 자원이 없는 상태의 초기화
        self.app.reset()
        self.assertTrue(self.app.guard_enabled)

    def test_x_key_toggles_guard(self):
        pico = SimpleNamespace(SDL_KEYDOWN=1, SDL_KEYUP=2, SDL_MOUSEBUTTONUP=3, SDL_MOUSEBUTTONDOWN=4,
                               SDL_MOUSEMOTION=5, SDL_WINDOWEVENT=6, SDL_BUTTON_LEFT=1,
                               SDLK_F10=10, SDLK_q=11, SDLK_x=12)
        self.app.pico = pico
        event = SimpleNamespace(type=pico.SDL_KEYDOWN, key=pico.SDLK_x, repeat=False)
        self.app.hud.scene = "combat"
        with (patch.object(self.app.hud, "pointer", return_value=None),
              patch.object(self.app.hud, "transition", Mock(active=False)),
              patch.object(type(self.app.hud), "blocking", new_callable=PropertyMock, return_value=False)):
            self.app.handle_event(event)
        self.assertFalse(self.app.guard_enabled)


class GuardBalanceCsvTests(unittest.TestCase):
    def test_guard_rows_override_the_training_values(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "balance.csv"
            path.write_text("key,value,description\nguard.reduction_ratio,0.4,시험\n"
                            "guard.limit_lv3,40,시험\nguard.break_threshold,180,시험\n", encoding="utf-8")
            app = MovementApplication(CONFIG, demo=True, mute=True,
                                      balance_overrides=load_combat_balance_csv(path))
        self.assertEqual((app.guard_settings.reduction_ratio, app.guard_settings.limit_lv3,
                          app.guard_settings.break_threshold), (0.4, 40, 180))


class DefaultBalanceCsvTests(unittest.TestCase):
    def test_release_json_matches_the_sheet(self):
        """배포본은 JSON만 읽는다. 어긋나면 balance-export로 반영한다."""
        movement, enemy = split_encounter_overrides(load_combat_balance_csv(DEFAULT_BALANCE_CSV))
        _, changes = apply_balance(CONFIG.read_bytes().decode("utf-8"), movement)
        self.assertEqual(changes, [])
        used = set()
        for path in DEFAULT_ENCOUNTERS:
            text = path.read_bytes().decode("utf-8")
            chosen = encounter_overrides_for(text, enemy)
            used.update(chosen)
            self.assertEqual(apply_balance(text, chosen)[1], [], path.name)
        self.assertEqual(set(enemy) - used, set())

    def test_export_changes_only_different_numbers_and_keeps_the_layout(self):
        text = "\r\n".join(('{', '  "tonfa": {"damage": 76,   "reach_m": 50},', '  "levels": [[1, 2]]', '}', ''))
        updated, changes = apply_balance(text, {("tonfa", "damage"): 76, ("tonfa", "reach_m"): 25.0,
                                                ("levels", 0, 1): 2.5})
        self.assertEqual(updated, text.replace("50", "25").replace("[1, 2]", "[1, 2.5]"))
        self.assertEqual(len(changes), 2)

    def test_export_rejects_a_path_missing_from_the_json(self):
        with self.assertRaises(ValueError):
            apply_balance('{"tonfa": {}}', {("tonfa", "reach_m"): 25.0})

    def test_missing_default_sheet_uses_the_json(self):
        with patch("ferrial_drive.combat.balance_csv.DEFAULT_BALANCE_CSV", Path("missing_balance.csv")):
            self.assertIsNone(load_default_balance())
            self.assertIsNone(self.launched_options()["balance_overrides"])

    def launched_options(self, *arguments):
        created = []
        with (patch("sys.argv", ["test", "--demo", *arguments]),
              patch("ferrial_drive.runtime.run_application",
                    side_effect=lambda create, **_: created.append(create))):
            launch_movement_test(description="검사")
        return created[0].keywords

    def test_test_launcher_reads_the_sheet_by_default_and_can_skip_it(self):
        expected = load_combat_balance_csv(DEFAULT_BALANCE_CSV)
        self.assertEqual(self.launched_options()["balance_overrides"], expected)
        self.assertIsNone(self.launched_options("--no-balance-csv")["balance_overrides"])

    def test_game_reads_the_sheet_by_default(self):
        class Stop(Exception):
            pass

        with patch.object(EncounterApplication, "__init__", side_effect=Stop) as parent:
            with self.assertRaises(Stop):
                GameApplication()
        self.assertEqual(parent.call_args.kwargs["balance_overrides"],
                         load_combat_balance_csv(DEFAULT_BALANCE_CSV))


if __name__ == "__main__":
    unittest.main()
