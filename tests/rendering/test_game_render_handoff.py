"""본편의 타이틀·ADV·교전이 창과 native 렌더러 하나를 계속 쓰는지 확인한다."""

import ctypes as ct
import unittest
from time import perf_counter

from ferrial_drive.runtime import run_application
from game.application import GameApplication, GameRenderSession, NEW_GAME_FADE_SECONDS


class GameRenderHandoffTests(unittest.TestCase):
    def test_menu_adv_combat_share_one_native_window(self):
        session = GameRenderSession("native_gl")
        entries = []
        states = []

        class ProbeGame(GameApplication):
            def enter(self):
                super().enter()
                entries.append((self.render_driver, hasattr(self.pico, "fdrive_native_gl"),
                                ct.addressof(self.pico.window.contents)))
                self.step = 0
                # 타이틀 복귀 때 교전 메모리 정리로 앱을 다시 띄우는 경로는 같은 창을 재사용한다.
                if len(entries) == 1:
                    self.perform_hud_action("new_game")
                    self.new_game_started_at = perf_counter() - NEW_GAME_FADE_SECONDS

            def draw(self):
                super().draw()
                self.step += 1
                if len(entries) > 1:
                    states.append((self.hud.scene, self.adv is not None, None, hasattr(self.pico, "fdrive_native_gl")))
                    self.running = False
                    return
                # SCENE 04(기초 훈련·종합 평가)는 맵 진행으로 교전 화면에서 플레이한다.
                route = self.encounter_route or self.training_route
                states.append((self.hud.scene, self.adv is not None, route.scene.scene_id if route else None,
                               hasattr(self.pico, "fdrive_native_gl")))
                if self.step == 2:
                    self.new_game_started_at = self.new_game_black_at = None
                    self.adv.set_scene(self.campaign.routes["scene_04"].scene, self.adv.playback.language)
                    self.adv.finished = True
                elif self.step == 4:
                    self._enter_adv("scene_05_result")
                elif self.step == 6:
                    self.adv.leave_requested = True

        run_application(lambda: ProbeGame(demo=True, mute=True, render_session=session),
                        title="본편 렌더러 유지 검사", frame_limit=12)
        # ADV·교전 전환에서 렌더러를 바꾸거나 창을 다시 만들지 않는다.
        self.assertEqual({entry[:2] for entry in entries}, {("native_gl", True)})
        self.assertEqual(len({entry[2] for entry in entries}), 1)
        self.assertTrue(all(state[3] for state in states))
        visited = [state[:3] for state in states]
        self.assertIn(("menu", True, None), visited)
        self.assertIn(("combat", False, "scene_04"), visited)
        adv_after_combat = visited.index(("combat", False, "scene_04")) + 1
        self.assertTrue(any(adv for _, adv, _ in visited[adv_after_combat:]))
        self.assertEqual(visited[-1], ("menu", False, None))


if __name__ == "__main__":
    unittest.main()
