"""본편의 native 교전과 Pico2D ADV 사이 창·자원 재생성을 확인한다."""

import unittest
from time import perf_counter

from ferrial_drive.runtime import run_application
from game.application import GameApplication, GameRenderSession, NEW_GAME_FADE_SECONDS


class GameRenderHandoffTests(unittest.TestCase):
    def test_menu_adv_combat_use_separate_renderers(self):
        session = GameRenderSession("native_gl")
        entries = []
        drawn = []

        class ProbeGame(GameApplication):
            def enter(self):
                super().enter()
                entries.append((self.render_driver, hasattr(self.pico, "fdrive_native_gl"),
                                bool(self.pico.SDL_GetRenderer(self.pico.window)),
                                self.adv is not None,
                                self.encounter_route.scene.scene_id if self.encounter_route else None))
                if len(entries) == 1:
                    self.perform_hud_action("new_game")
                    self.new_game_started_at = perf_counter() - NEW_GAME_FADE_SECONDS
                elif len(entries) == 2:
                    self.new_game_started_at = self.new_game_black_at = None
                    self.adv.set_scene(self.campaign.routes["scene_05"].scene, self.adv.playback.language)

            def draw(self):
                super().draw()
                stage = len(entries)
                drawn.append(stage)
                if stage == 2:
                    self.adv.finished = True
                elif stage == 3:
                    self._enter_adv("scene_05_result")
                elif stage == 4:
                    self.adv.leave_requested = True

        run_application(lambda: ProbeGame(demo=True, mute=True, render_session=session),
                        title="본편 렌더러 전환 검사", frame_limit=5)
        self.assertEqual(entries, [
            ("native_gl", True, False, False, None),
            ("opengl", False, True, True, None),
            ("native_gl", True, False, False, "scene_05"),
            ("opengl", False, True, True, None),
            ("native_gl", True, False, False, None),
        ])
        self.assertEqual(drawn, [2, 3, 4, 5, 5])


if __name__ == "__main__":
    unittest.main()
