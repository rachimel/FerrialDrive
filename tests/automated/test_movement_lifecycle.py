"""교전 앱의 부분 종료와 보고서 실패 시 자원 반환을 검사한다."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.combat.encounter_application import EncounterApplication
from game.application import GameApplication


class MovementLifecycleTests(unittest.TestCase):
    @staticmethod
    def application(closed):
        app = MovementApplication.__new__(MovementApplication)
        for name in ("player_mesh", "ultimate_effects", "missile_effect_renderer", "shockwave_renderer",
                     "overdrive_screen", "world_smaa", "sound_player", "gun_renderer", "sword_renderer",
                     "ground_effect_renderer", "ground", "hud", "renderer"):
            setattr(app, name, None)
        app.player_mesh = type("Mesh", (), {"close": lambda self: closed.append("mesh")})()
        app.renderer = type("Renderer", (), {"close": lambda self: closed.append("renderer")})()
        app.profile_path = app.report_path = None
        app.playback = None
        return app

    def test_report_failure_still_releases_resources(self):
        closed = []
        app = self.application(closed)
        with TemporaryDirectory() as directory:
            blocker = Path(directory) / "file"
            blocker.write_text("block", encoding="utf-8")
            app.report_path = blocker / "report.json"
            app.playback = object()
            with self.assertRaises(OSError):
                app.exit()
        self.assertEqual(closed, ["mesh", "renderer"])

    def test_one_close_failure_does_not_skip_remaining_resources(self):
        closed = []
        app = self.application(closed)

        def fail():
            closed.append("mesh")
            raise RuntimeError("close failed")

        app.player_mesh.close = fail
        with self.assertRaisesRegex(RuntimeError, "close failed"):
            app.exit()
        self.assertEqual(closed, ["mesh", "renderer"])


class GameLifecycleTests(unittest.TestCase):
    def test_adv_close_failure_still_releases_title_hud_and_encounter(self):
        closed = []
        app = GameApplication.__new__(GameApplication)
        app.reload_on_exit = True
        app.pico = object()
        app.title_background = type("Background", (), {
            "shade": True, "close": lambda self, pico: closed.append("background")})()
        app.title_music = type("Music", (), {"close": lambda self: closed.append("music")})()
        app.combat_music = type("Music", (), {"close": lambda self: closed.append("combat_music")})()
        app.training_adv = type("Adv", (), {"exit": lambda self: closed.append("training_adv")})()
        app.hud = type("Hud", (), {
            "menu_audio": type("Audio", (), {"close": lambda self: closed.append("audio")})(),
            "graphics_settings": type("Settings", (), {
                "close_preview": lambda self: closed.append("preview")})()})()

        def fail_adv_close():
            closed.append("adv")
            raise RuntimeError("adv close failed")

        with patch.object(app, "_close_adv", side_effect=fail_adv_close), \
                patch.object(EncounterApplication, "exit", lambda self: closed.append("encounter")):
            with self.assertRaisesRegex(RuntimeError, "adv close failed"):
                app.exit()
        self.assertEqual(closed, ["training_adv", "adv", "combat_music", "music", "preview", "audio",
                                  "background", "encounter"])


if __name__ == "__main__":
    unittest.main()
