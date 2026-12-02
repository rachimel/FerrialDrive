"""연출 설정의 기본값 유지·저장·메뉴 입력·효과 객체 반영을 검사한다."""

from dataclasses import fields, replace
from pathlib import Path
import json
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ferrial_drive.combat.camera_impact import CameraImpact
from ferrial_drive.combat.combat_clock import CombatClock
from ferrial_drive.combat.hit_shockwaves import HitShockwaves
from ferrial_drive.settings import EffectPreferences, GameSettings, GameSettingsStore
from ferrial_drive.ui.config import UiConfig
from game.settings_menu import CONTENT_X, EFFECT_ROWS, FOOTER_Y, GameSettingsMenu

OFF = EffectPreferences(screen_shake_percent=0, screen_flash_percent=0, particle_percent=0, camera_zoom=False,
                        motion_blur=False, screen_shade=False, overdrive_screen=False, impact_effects=False,
                        sword_trail=False, hit_stop=False)


def movement_application():
    from ferrial_drive.combat.movement_application import MovementApplication

    app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json")
    app.game_settings = GameSettings("low")
    app.pico = None
    return app


def burst(density, visible):
    effects = HitShockwaves()
    effects.set_preferences(density, visible)
    effects.emit((0, 0), source="sword")
    carriers = effects.emit_energy_particles((0, 0), "#50B8F2", sword=True, collect=True)
    return effects, carriers


class EffectPreferenceTests(unittest.TestCase):
    def test_old_settings_keep_production_effects_and_changes_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            store.path.write_text('{"version":1,"graphics":{}}', encoding="utf-8")
            self.assertEqual(store.load().effects, EffectPreferences())
            self.assertTrue(store.load().adv.screen_effects)
            saved = replace(store.load(), effects=OFF, adv=replace(store.load().adv, screen_effects=False))
            store.save(saved)
            self.assertEqual(store.load(), saved)
            self.assertEqual(json.loads(store.path.read_text(encoding="utf-8"))["effects"]["particle_percent"], 0)
        for invalid in ({"particle_percent": 75}, {"screen_shake_percent": 50.0}, {"camera_zoom": 1}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                EffectPreferences(**invalid)
        with self.assertRaises(ValueError):
            EffectPreferences.from_document({"unknown": True})

    def test_menu_tab_covers_every_field_and_saves_only_on_save(self):
        self.assertEqual({name for name, _, _ in EFFECT_ROWS},
                         {field.name for field in fields(EffectPreferences)} | {"adv_screen_effects"})
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            menu = GameSettingsMenu(store)
            config = UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json")
            menu.enable_buttons(config)
            menu.open("effects")
            menu.update(1)
            rows = [button for button in menu.buttons(config) if button.action.startswith("fx_")]
            self.assertEqual(len(rows), 8 + 3 * 3)
            self.assertTrue(all(button.rect.x >= CONTENT_X and button.rect.y + button.rect.height < FOOTER_Y
                                for button in rows))

            def click(button_id):
                box = next(button.rect for button in menu.buttons(config) if button.button_id == button_id)
                for kind in ("down", "up"):
                    menu.pointer(kind, box.x + box.width / 2, box.y + box.height / 2, config)

            by_action = {button.action: button.button_id for button in rows}
            click(by_action["fx_particle_percent=50"])
            click(by_action["fx_motion_blur"])
            click(by_action["fx_adv_screen_effects"])
            self.assertEqual((menu.draft.effects.particle_percent, menu.draft.effects.motion_blur,
                              menu.draft.adv.screen_effects), (50, False, False))
            menu.cancel()
            self.assertFalse(store.path.exists())
            menu.open("effects")
            menu.perform("fx_hit_stop")
            menu.perform("fx_screen_flash_percent=0")
            self.assertEqual(menu.perform("settings_save"), "settings_saved")
            self.assertEqual(store.load().effects, EffectPreferences(hit_stop=False, screen_flash_percent=0))

    def test_saving_applies_to_running_combat_and_defaults_restore(self):
        app = movement_application()
        self.assertEqual((app.camera_impact.scale, app.combat_clock.hold_enabled, app.hit_shockwaves.particle_density,
                          app.hit_shockwaves.impact_visible, app.state_zoom("없는 상태")), (1, True, 1, True, 1))
        with app.prepare_settings(replace(app.game_settings, effects=OFF)) as apply:
            self.assertEqual(app.camera_impact.scale, 1)
            apply()
        self.assertEqual((app.camera_impact.scale, app.dash_camera_kick.scale, app.combat_clock.hold_enabled),
                         (0, 0, False))
        self.assertEqual((app.hit_shockwaves.debris.density, app.hit_shockwaves.sword_bursts.density,
                          app.finisher_effects.debris.density, app.gun_contact.density,
                          app.action_effects.density), (0, 0, 0, 0, 0))
        self.assertFalse(app.finisher_effects.slashes_visible)
        self.assertEqual(app.action_fade_opacity(), 0)
        for state in app.config.get("camera_zoom", {}).get("scale_by_state", {}):
            self.assertEqual(app.state_zoom(state), 1)
        with app.prepare_settings(replace(app.game_settings, effects=EffectPreferences())) as apply:
            apply()
        self.assertEqual((app.camera_impact.scale, app.combat_clock.hold_enabled, app.gun_contact.density),
                         (1, True, 1))
        self.assertTrue(app.finisher_effects.slashes_visible)

    def test_shake_scale_and_hit_stop(self):
        for scale in (1, .5, 0):
            impact = CameraImpact(amplitude_pixels=20)
            impact.scale = scale
            impact.trigger(1, (1, 0))
            impact.update(.01)
            if scale == 1:
                full = impact.offset_pixels
            self.assertEqual(impact.offset_pixels, tuple(value * scale for value in full))
        clock = CombatClock()
        clock.hold_enabled = False
        clock.hold(.2, .3, .5)
        self.assertEqual(clock.advance(.1), CombatClock().advance(.1))

    def test_particles_thin_without_touching_absorbed_energy(self):
        full, full_carriers = burst(1, True)
        half, half_carriers = burst(.5, True)
        none, none_carriers = burst(0, False)
        self.assertEqual((len(full_carriers), len(half_carriers), len(none_carriers)), (4, 4, 4))
        self.assertGreater(len(full.particles), len(half.particles))
        self.assertEqual(len(none.particles), 0)
        self.assertGreater(len(full.debris.pieces), len(half.debris.pieces))
        self.assertEqual(len(none.debris.pieces), 0)
        self.assertEqual((len(full.waves), len(none.waves)), (1, 0))
        # 끈 상태에서도 명중 판정 결과와 플레이어 피격 신호는 남는다.
        self.assertTrue(none.emit((0, 0), source="player"))
        self.assertEqual(len(none.waves), 1)

    def test_adv_broadcast_effect_follows_the_preference(self):
        from types import SimpleNamespace
        from ferrial_drive.ui.adv_application import AdvApplication

        app = AdvApplication("ko", mute=True)
        app.tv_effect = object()
        app.opening_background = SimpleNamespace(texture=object())
        self.assertTrue(app._tv_news_ready)
        app.screen_effects = False
        self.assertFalse(app._tv_news_ready)


if __name__ == "__main__":
    unittest.main()
