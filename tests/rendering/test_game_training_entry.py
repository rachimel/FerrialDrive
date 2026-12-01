"""본편에서 맵 훈련 씬(SCENE 04)에 들어가는 경로가 모두 맵 훈련으로 열리는지 실제 창에서 확인한다."""

import tempfile
import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvPlayback
from ferrial_drive.runtime import run_application
from game.application import GameApplication, GameRenderSession


class GameTrainingEntryTests(unittest.TestCase):
    def run_entry(self, enter_scene04):
        """`enter_scene04(app)`로 SCENE 04에 들어간 뒤의 상태를 반환한다."""
        states = []

        class ProbeGame(GameApplication):
            def enter(self):
                super().enter()
                self.step = 0
                self._play_adv("scene_03")

            def draw(self):
                super().draw()
                self.step += 1
                if self.step == 2:
                    enter_scene04(self)
                elif self.step == 4:
                    states.append((self.adv is not None, self.training is not None, self.hud.scene,
                                   self.training.director.position if self.training else None,
                                   tuple(self.controller.position_m)))
                    self.running = False

        with tempfile.TemporaryDirectory() as folder:
            run_application(lambda: ProbeGame(demo=True, mute=True, adv_save_dir=Path(folder),
                                              render_session=GameRenderSession("native_gl")),
                            title="맵 훈련 진입 검사", frame_limit=12)
        return states

    def assert_training_from_start(self, states):
        self.assertEqual(len(states), 1)
        adv_open, training, scene, position, _ = states[0]
        self.assertFalse(adv_open)
        self.assertTrue(training)
        self.assertEqual(scene, "combat")
        # 저장 위치와 상관없이 처음부터 진행한다(첫 대사에서 멈춘다).
        self.assertEqual(position, 0)

    def test_slot_load_inside_scene04_opens_map_training(self):
        def load(app):
            scene = app.campaign.routes["scene_04"].scene
            app.adv.storage.save("1", AdvPlayback(scene, "ko", position=30))
            app.adv._load("1")
        self.assert_training_from_start(self.run_entry(load))

    def test_jump_past_scene03_opens_map_training(self):
        def jump(app):
            app.adv._jump_scene()
        self.assert_training_from_start(self.run_entry(jump))


if __name__ == "__main__":
    unittest.main()
