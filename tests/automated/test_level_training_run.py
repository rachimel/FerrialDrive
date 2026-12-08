"""튜토리얼 맵 훈련 진행의 목표 판정·문 명령·패널 문구를 확인한다."""

from pathlib import Path
from types import SimpleNamespace
import unittest

from ferrial_drive.adv_scene import AdvScene
from ferrial_drive.level.layout import load_layout
from ferrial_drive.level.training_run import (TrainingRun, load_checkpoint_placements, load_training_checkpoints,
                                              load_training_objectives)

ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "game/tutorial_map.json"
SCENE = AdvScene.load(ROOT / "game/scenes/scene_04.json")


def controller(position, *, dash=False, boost=0.0):
    return SimpleNamespace(position_m=position, strong_dash=dash, state="dash" if dash else "idle",
                           boost_remaining_seconds=boost)


class TrainingRunTests(unittest.TestCase):
    def setUp(self):
        layout = load_layout(MAP)
        self.objectives = load_training_objectives(MAP, [gate.gate_id for gate in layout.gates])
        self.start = layout.player_start
        self.run = TrainingRun(SCENE.scripts["ko"], self.objectives, "ko")

    def skip_dialogue(self, position, **state):
        """ADV 대화는 넘기고 자동 대사는 시간을 흘려, 목표 대기나 끝에서 멈춘다."""
        for _ in range(200):
            step = self.run.director.step
            if step.mode == "adv":
                self.run.advance()
            elif step.mode in ("auto", "brief", "focus"):
                self.run.update(30, controller(position, **state))
            else:
                return step

    def test_every_scene_objective_has_settings_in_both_languages(self):
        used = {beat.objective_start or beat.objective_wait for beat in SCENE.scripts["ko"]} - {""}
        self.assertLessEqual(used, set(self.objectives))
        for objective in self.objectives.values():
            self.assertTrue(objective.text["ko"] and objective.text["en"])

    def test_training01_shows_the_course_then_completes_it_in_order(self):
        # 이동 목표를 시작하면 카메라가 코스를 비추는 동안 교전을 멈춘다.
        for _ in range(50):
            if self.run.director.step.mode == "focus":
                break
            self.run.advance() if self.run.director.step.mode == "adv" else self.run.update(30, controller(self.start))
        course = self.objectives["move_marker"].course
        self.assertEqual(len(course), 3)
        self.assertEqual(self.run.focus_points(), course)
        self.assertEqual(self.run.course_markers()[0][:2], (course, 0))
        step = self.skip_dialogue(self.start)
        self.assertEqual((step.mode, step.objective), ("wait", "move_marker"))
        self.assertEqual(self.run.focus_points(), ())
        self.assertEqual(self.run.pop_gate_commands(), [])
        text, distance = self.run.panel(self.start)
        self.assertEqual(text, "지정된 위치로 이동")
        self.assertGreater(distance, 10)
        # 순서를 건너뛴 지점은 인정하지 않는다.
        self.run.update(1 / 60, controller(course[1]))
        self.assertEqual(self.run.course_markers()[0][1], 0)
        for index, point in enumerate(course):
            self.assertNotIn("move_marker", self.run.director.completed)
            self.run.update(1 / 60, controller(point))
            if index == 1:
                # 마지막 지점 앞에서 출구 문을 미리 연다.
                self.assertEqual(self.run.pop_gate_commands(), [("gate_start", True)])
        self.assertIn("move_marker", self.run.director.completed)
        self.assertEqual(self.run.pop_gate_commands(), [("gate_start", True)])
        inside = course[-1]

        step = self.skip_dialogue(inside)
        self.assertEqual((step.mode, step.objective), ("wait", "dash"))
        self.assertEqual(self.run.panel(inside)[0], "닫히는 문을 대시로 통과")
        # 대시 목표가 진행되는 동안 통로의 문 세 개가 시간차로 여닫힌다.
        dash_gates = ("gate_dash_1", "gate_dash_2", "gate_dash_3")
        self.run.update(0.0, controller(inside))
        commands = self.run.pop_gate_commands()
        self.assertEqual(commands, [("gate_dash_1", True), ("gate_dash_2", False), ("gate_dash_3", False)])
        self.assertTrue({gate for gate, _ in commands} <= set(dash_gates))
        self.run.update(1.5, controller(inside))
        self.assertIn(("gate_dash_1", False), self.run.pop_gate_commands())
        # 통로 끝에 닿으면 끝나고 문을 모두 열어 둔다. 이후로는 여닫지 않는다.
        # 대시와 부스트를 해내기 전에는 끝 지점에 닿아도 끝나지 않는다.
        end = self.objectives["dash"].course[0]
        self.run.update(1 / 60, controller(end, dash=True))
        self.assertNotIn("dash", self.run.director.completed)
        self.assertTrue(self.run.practice_blocked)
        self.assertEqual(self.run.practiced["dash"], {"move", "dash"})
        self.run.pop_gate_commands()
        self.run.update(1 / 60, controller(end, boost=0.1))
        self.assertIn("dash", self.run.director.completed)
        self.assertEqual(self.run.pop_gate_commands(),
                         [(gate, True) for gate in (*dash_gates, "gate_training_entry")])
        self.run.update(3.0, controller(inside))
        self.assertEqual(self.run.pop_gate_commands(), [])

        # 표적 판정은 실행부가 알린다. 그 전까지 사격 훈련에서 기다린다.
        step = self.skip_dialogue(inside)
        self.assertEqual((step.mode, step.objective), ("wait", "gun_targets"))
        self.run.complete("gun_targets")
        self.assertNotEqual(self.run.director.step.objective, "gun_targets")

    def reach_wait(self, objective, alive=lambda enemy_id: True):
        """앞선 목표를 모두 끝내고 `objective` 대기까지 간다."""
        position = self.start
        for _ in range(50):
            step = self.skip_dialogue(position)
            if step.objective == objective:
                return step
            self.run.complete(step.objective)
        self.fail(f"{objective} 대기에 도달하지 못했다.")

    def test_targets_complete_when_all_are_down(self):
        self.reach_wait("gun_targets")
        down = {"G1", "G2", "G3"}
        self.run.update(1 / 60, controller(self.start), lambda enemy_id: enemy_id not in down)
        self.assertNotIn("gun_targets", self.run.director.completed)
        down.add("G4")
        self.run.update(1 / 60, controller(self.start), lambda enemy_id: enemy_id not in down)
        self.assertIn("gun_targets", self.run.director.completed)

    def test_drone_engages_at_guard_drill_and_events_count_only_while_active(self):
        self.reach_wait("melee_targets")
        self.run.pop_engage_commands()
        self.run.notify("counter", "D1")  # 카운터 훈련 전의 반격은 인정하지 않는다.
        self.run.complete("melee_targets")
        step = self.skip_dialogue(self.start)
        self.assertEqual(step.objective, "guard_block")
        self.assertEqual(self.run.pop_engage_commands(), ["D1"])
        # 가드 훈련은 에너지를 채워 두고 시작한다.
        self.assertEqual(self.run.pop_energy_commands(), [99])
        self.assertTrue(self.run.wants("guard_block"))
        self.run.notify("guard_block", "G1")  # 다른 적의 사건은 인정하지 않는다.
        self.assertNotIn("guard_block", self.run.director.completed)
        self.run.notify("guard_block", "D1", success=False, reason="off")
        self.assertIn("guard_block", self.run.director.completed)
        self.assertNotIn("dodge", self.run.director.completed)
        texts = []
        for _ in range(20):
            step = self.run.director.step
            if step.mode != "adv":
                break
            texts.append(step.beat.text)
            self.run.advance()
        self.assertEqual(texts[:2], ["가드 안 켰잖아. X부터 눌러.", "가드는 맞기 전에 켜 둬야 의미가 있어. 맞고 나서 켜면 늦는다."])
        self.assertNotIn("에너지가 바닥이면 가드도 소용없어. 계기판 봐.", texts)

    def test_drone_is_shielded_from_the_guard_drill_until_the_break_drill(self):
        self.reach_wait("guard_block")
        self.assertEqual(self.run.pop_shield_commands(), [("D1", True)])
        self.reach_wait("counter")
        self.assertEqual(self.run.pop_shield_commands(), [])
        self.reach_wait("break")
        self.assertEqual(self.run.pop_shield_commands(), [("D1", False)])

    def test_counter_recovers_the_drone_before_the_break_drill(self):
        self.reach_wait("counter")
        self.run.pop_recover_commands()
        self.run.notify("counter", "D1")
        self.assertEqual(self.run.pop_recover_commands(), ["D1"])
        self.reach_wait("break")
        self.run.notify("break", "D1")
        # Break 뒤에는 바로 Break Assault를 하므로 일으키지 않는다.
        self.assertEqual(self.run.pop_recover_commands(), [])

    def play_drill(self, objective, results):
        """(성공, 이유) 결과를 차례로 알리고, 그 목표를 벗어날 때까지 본 ADV 대사를 반환한다."""
        self.reach_wait(objective)
        results, texts = list(results), []
        for _ in range(300):
            step = self.run.director.step
            if step.mode == "adv":
                texts.append(step.beat.text)
                self.run.advance()
            elif step.mode in ("auto", "brief"):
                self.run.update(30, controller(self.start))
            elif step.objective == objective:
                self.assertTrue(self.run.wants(objective))
                success, reason = results.pop(0)
                self.run.notify(objective, "D1", success=success, reason=reason)
            else:
                break
        self.assertEqual(results, [])
        return texts

    def test_failed_dodge_repeats_with_shorter_scolding(self):
        texts = self.play_drill("dodge", [(False, "guarded"), (False, "hit"), (True, "")])
        self.assertEqual(texts.count("다시."), 2)
        self.assertIn("가드로 받았잖아. 이번엔 피하는 훈련이다. 가드 꺼.", texts)
        self.assertIn("봤는데 왜 맞아? 예고 보이면 바로 빠져.", texts)
        # 첫 실패만 길게 설명하고 두 번째부터는 짧게 다그친다.
        self.assertEqual(texts.count("생각보다 빨라서……."), 1)
        self.assertEqual(texts.count("또? 집중해."), 1)
        # 다시 해서 성공하면 첫 시도 칭찬은 하지 않는다.
        self.assertNotIn("좋아. 공격은 제대로 읽었네.", texts)
        self.assertIn("dodge", self.run.director.retried)
        self.assertEqual(self.run.director.step.objective, "counter")

    def test_first_try_guard_is_praised_without_retry(self):
        texts = self.play_drill("guard_block", [(True, "")])
        self.assertIn("좋아. 한 번에 받아 냈네.", texts)
        self.assertNotIn("다시.", texts)
        self.assertEqual(self.run.director.step.objective, "dodge")

    def test_checkpoint_start_restores_earlier_results(self):
        beats = SCENE.scripts["ko"]
        start = next(index for index, beat in enumerate(beats) if beat.checkpoint == "training_03")
        run = TrainingRun(beats, self.objectives, "ko", start=start)
        self.assertEqual(run.start_checkpoint, "training_03")
        self.assertEqual(set(run.restore_gates), {"gate_start", "gate_dash_1", "gate_dash_2", "gate_dash_3",
                                                  "gate_training_entry"})
        self.assertEqual(run.director.unlocked, {"core", "move", "ranged", "melee"})
        self.assertEqual(set(run.restore_defeated), {"G1", "G2", "G3", "G4", "M1", "M2", "M3", "M4"})
        self.assertEqual(run.director.step.beat.text.split(chr(10)), ["TRAINING 03", "DEFENSIVE CONTROL"])
        self.assertEqual(run.pop_checkpoints(), [])
        self.assertIn("training_03", load_training_checkpoints(MAP))
        fresh = TrainingRun(beats, self.objectives, "ko")
        self.assertEqual((fresh.start_checkpoint, fresh.restore_gates, fresh.restore_defeated), ("", (), ()))

    def test_every_training_title_card_is_a_checkpoint(self):
        names = [beat.checkpoint for beat in SCENE.scripts["ko"] if beat.checkpoint]
        self.assertEqual(names, ["training_01", "training_02", "training_03", "evaluation"])
        for beat in SCENE.scripts["ko"]:
            if beat.checkpoint:
                self.assertEqual((beat.kind, beat.when), ("title_card", ""))
        # 종합 평가 체크포인트만 적 배치를 바꾼다. 다시 시작할 위치도 따로 둔다.
        self.assertEqual(load_checkpoint_placements(MAP), {"evaluation": "evaluation"})
        self.assertIn("evaluation", load_training_checkpoints(MAP))

    def test_panel_progress_counts_course_points_and_present_targets(self):
        self.assertIsNone(self.run.course_progress())
        self.run.latest = "move_marker"
        self.assertEqual(self.run.course_progress(), (0, 3))
        self.assertIsNone(self.run.defeat_progress(lambda enemy_id: True, lambda enemy_id: True))
        self.run.latest = "gun_targets"
        targets = self.objectives["gun_targets"].defeat
        # 이번 판에 없는 적은 전체 수에서 빠지고, 쓰러진 적은 남은 수에서 빠진다.
        self.assertEqual(self.run.defeat_progress(lambda enemy_id: enemy_id != targets[0],
                                                  lambda enemy_id: enemy_id != targets[-1]),
                         (len(targets) - 2, len(targets) - 1))
        self.assertIsNone(self.run.course_progress())

    def test_adv_dialogue_freezes_time(self):
        self.assertEqual(self.run.director.step.mode, "adv")
        beat = self.run.director.step.beat
        self.run.update(100, controller(self.start))
        self.assertIs(self.run.director.step.beat, beat)

    def test_english_panel_text(self):
        self.run = TrainingRun(SCENE.script("en"), self.objectives, "en")
        self.skip_dialogue(self.start)
        self.assertEqual(self.run.panel(self.start)[0], "Move to the marked point")


if __name__ == "__main__":
    unittest.main()
