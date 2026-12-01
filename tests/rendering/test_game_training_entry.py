"""본편에서 맵 훈련 씬(SCENE 04)에 들어가는 경로가 모두 맵 훈련으로 열리는지 실제 창에서 확인한다."""

import tempfile
import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvPlayback
from ferrial_drive.runtime import run_application
from game.application import GameApplication, GameRenderSession


class GameTrainingEntryTests(unittest.TestCase):
    def run_entry(self, enter_scene04, inspect=None):
        """`enter_scene04(app)`로 SCENE 04에 들어간 뒤의 상태를 반환한다. `inspect(app)`의 결과도 덧붙인다."""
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
                                   tuple(self.controller.position_m), inspect(self) if inspect else None))
                    self.running = False

        with tempfile.TemporaryDirectory() as folder:
            run_application(lambda: ProbeGame(demo=True, mute=True, adv_save_dir=Path(folder),
                                              render_session=GameRenderSession("native_gl")),
                            title="맵 훈련 진입 검사", frame_limit=12)
        return states

    def assert_training_from_start(self, states):
        self.assertEqual(len(states), 1)
        adv_open, training, scene, position, _, _ = states[0]
        self.assertFalse(adv_open)
        self.assertTrue(training)
        self.assertEqual(scene, "combat")
        # 저장 위치와 상관없이 처음부터 진행한다(첫 대사에서 멈춘다).
        self.assertEqual(position, 0)

    def test_hud_leaves_the_title_even_while_the_first_line_pauses_combat(self):
        def jump(app):
            app.adv._jump_scene()

        def inspect(app):
            return app.training.director.blocking, app.hud.transition.active, app.hud.transition.target

        states = self.run_entry(jump, inspect)
        self.assertEqual(states[0][5], (True, False, "combat"))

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

    def test_checkpoint_is_saved_with_a_notice(self):
        def jump_and_reach_checkpoint(app):
            app.adv._jump_scene()
            app._update_adv(0)  # 맵 훈련을 연다.
            run = app.training
            while run.director.position < 14:
                if run.director.step.mode == "adv":
                    run.advance()
                else:
                    run.director.update(60)

        def inspect(app):
            saved = app.training_adv.storage.load("auto")
            return saved.position, saved.current.checkpoint, app._training_notice, app._training_notice_seconds > 0

        states = self.run_entry(jump_and_reach_checkpoint, inspect)
        self.assertEqual(states[0][5], (14, "training_01", "체크포인트 저장됨", True))

    def test_auto_slot_restores_training03(self):
        def load_checkpoint(app):
            scene = app.campaign.routes["scene_04"].scene
            app.adv.storage.save("auto", AdvPlayback(scene, "ko", position=51))
            app.adv._load("auto")

        def inspect(app):
            gates = app.stage.gate_motion
            return (app.training.start_checkpoint,
                    all(gates.is_opening(gate) for gate in ("gate_start", "gate_training_entry")),
                    not any(app._training_enemy_alive(enemy_id) for enemy_id in ("G1", "G4", "M1", "M4")),
                    app._training_enemy_alive("D1"))

        states = self.run_entry(load_checkpoint, inspect)
        adv_open, training, _, position, player, restored = states[0]
        self.assertEqual((adv_open, training, position), (False, True, 51))
        self.assertEqual(restored, ("training_03", True, True, True))
        # 체크포인트 시작점 [820, 380] 단위 = ((820 + 40) * 0.5, (380 + 53) * 0.5) 미터
        self.assertAlmostEqual(player[0], 430, delta=1)
        self.assertAlmostEqual(player[1], 216.5, delta=1)


if __name__ == "__main__":
    unittest.main()
