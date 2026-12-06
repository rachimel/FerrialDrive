"""맵 훈련 교관 반응: 진행기 끼어들기, 단계별 분노·불합격, 칭찬, 반항 점수와 실제 SCENE 04 연결을 확인한다."""

from pathlib import Path
from types import SimpleNamespace
import unittest

from ferrial_drive.adv_campaign import AdvCampaign
from ferrial_drive.adv_scene import AdvBeat
from ferrial_drive.level.layout import load_layout
from ferrial_drive.level.training_run import TrainingRun, load_training_objectives
from ferrial_drive.training_director import TrainingDirector
from ferrial_drive.training_reactions import REACTION_KINDS, TrainingReactions, load_reactions

ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "game/tutorial_map.json"
CAMPAIGN = AdvCampaign(ROOT / "game/scenes/campaign.json")
REACTIONS = CAMPAIGN.routes["scene_04"].reactions


def line(text, display="auto"):
    return AdvBeat("dialogue", text, speaker="로제", display=display)


def waiting_director():
    return TrainingDirector([AdvBeat("cue", "이동", objective_start="move"), AdvBeat("narration", "대기", objective_wait="move"),
                             line("좋아.", "adv")])


def texts(reaction):
    return [beat.text for beat in reaction.beats]


class InterjectionTests(unittest.TestCase):
    def test_nag_shows_while_waiting_then_returns_to_the_wait(self):
        director = waiting_director()
        self.assertTrue(director.interject([line("움직여.")]))
        self.assertEqual((director.step.mode, director.step.beat.text, director.frozen), ("auto", "움직여.", False))
        director.update(30)
        self.assertEqual((director.step.mode, director.step.objective), ("wait", "move"))
        self.assertFalse(director.interjecting)

    def test_nag_is_refused_outside_a_wait_unless_anywhere(self):
        director = TrainingDirector([line("설명.", "adv")])
        self.assertFalse(director.interject([line("움직여.")]))
        self.assertTrue(director.interject([line("빠르네.")], anywhere=True))
        director.update(30)
        self.assertEqual(director.step.beat.text, "설명.")

    def test_completing_the_objective_drops_the_remaining_nags(self):
        director = waiting_director()
        director.interject([line("움직여."), line("빨리.")])
        director.complete("move")
        self.assertEqual((director.step.mode, director.step.beat.text), ("adv", "좋아."))

    def test_game_over_replaces_a_nag_and_ends_in_game_over(self):
        director = waiting_director()
        director.interject([line("움직여.")])
        self.assertTrue(director.interject([line("불합격.", "adv")], game_over=True))
        self.assertTrue(director.blocking and director.frozen)
        director.update(30)  # 클릭 대화는 시간으로 넘어가지 않는다.
        self.assertEqual(director.step.beat.text, "불합격.")
        director.advance()
        self.assertTrue(director.game_over)
        self.assertEqual(director.step.mode, "game_over")
        self.assertFalse(director.interject([line("또.")], game_over=True))


class ReactionRuleTests(unittest.TestCase):
    def setUp(self):
        self.config = load_reactions(REACTIONS, "ko")
        self.reactions = TrainingReactions(self.config, "ko")

    def idle(self, seconds, objective="move_marker"):
        self.reactions.update(seconds, (objective,), controllable=True, acting=False)

    def test_has_every_kind_and_other_languages_fall_back_to_korean(self):
        english = load_reactions(REACTIONS, "en")
        self.assertEqual(set(self.config.kinds), set(REACTION_KINDS))
        for kind in REACTION_KINDS:
            self.assertEqual(self.config.kinds[kind].tiers, english.kinds[kind].tiers, kind)
        self.assertEqual(self.config.praise_tiers, english.praise_tiers)

    def test_idle_nags_escalate_then_fail_the_stage(self):
        self.reactions.start_objective("move_marker")
        self.idle(self.config.idle_seconds - 0.1)
        self.assertEqual(self.reactions.pending, [])
        self.idle(0.2)
        first = self.reactions.pop()
        self.assertFalse(first.game_over)
        self.idle(self.config.idle_repeat_seconds)
        self.assertNotEqual(texts(self.reactions.pop()), texts(first))
        self.idle(self.config.idle_repeat_seconds * 2)
        self.reactions.pending.clear()
        self.idle(self.config.idle_repeat_seconds)
        failed = self.reactions.pop()
        self.assertTrue(failed.game_over and self.reactions.failed)
        self.assertEqual((failed.beats[-1].kind, failed.beats[-1].pause), ("title_card", True))

    def test_input_and_uncontrollable_time_do_not_count_as_idle(self):
        self.reactions.start_objective("move_marker")
        for _ in range(100):
            self.reactions.update(1, ("move_marker",), controllable=True, acting=True)
            self.reactions.update(1, ("move_marker",), controllable=False, acting=False)
        self.assertEqual((self.reactions.pending, self.reactions.anger), ([], 0))

    def test_shooting_in_the_melee_drill_is_not_scolded(self):
        self.reactions.start_objective("melee_targets")
        for _ in range(20):
            self.reactions.update(1, ("melee_targets",), controllable=True, acting=True, shots=3)
        self.assertEqual((self.reactions.pending, self.reactions.anger), ([], 0))

    def test_spray_needs_a_streak_without_hits(self):
        self.reactions.start_objective("gun_targets")
        for _ in range(self.config.spray_shots * 2):
            self.reactions.update(0.05, ("gun_targets",), controllable=True, acting=True, shots=1, hits=1)
        self.assertEqual(self.reactions.anger, 0)
        self.reactions.update(0.05, ("gun_targets",), controllable=True, acting=True, shots=self.config.spray_shots)
        self.assertEqual(self.reactions.counts, {"spray": 1})

    def test_hitting_the_shielded_drone_is_scolded_after_a_few_hits(self):
        self.reactions.start_objective("guard_block")
        hits = self.config.early_attack_hits
        self.reactions.update(0.1, ("guard_block",), controllable=True, acting=True, blocked_hits=hits - 1)
        self.assertEqual(self.reactions.pending, [])
        self.reactions.update(0.1, ("guard_block",), controllable=True, acting=True, blocked_hits=1)
        self.assertIn("잠가", texts(self.reactions.pop())[0])
        self.assertEqual(self.reactions.counts, {"early_attack": 1})
        # 재발 대기 중에는 다시 말하지 않고, 다음 목표에서는 명중 수를 새로 센다.
        self.reactions.update(0.1, ("guard_block",), controllable=True, acting=True, blocked_hits=hits)
        self.assertEqual(self.reactions.pending, [])
        self.reactions.start_objective("dodge")
        self.reactions._cooldowns.clear()
        self.reactions.update(0.1, ("dodge",), controllable=True, acting=True, blocked_hits=hits - 1)
        self.assertEqual(self.reactions.pending, [])

    def test_guarding_without_attacking_in_the_break_drill(self):
        self.reactions.start_objective("break")
        self.reactions.update(self.config.guard_only_seconds + 0.1, ("break",), controllable=True, acting=True,
                              guarding=True)
        self.assertEqual(self.reactions.counts, {"guard_only": 1})

    def test_finishing_a_stage_turns_its_anger_into_rebellion(self):
        self.reactions.start_objective("gun_targets")
        self.reactions.complete_objective("gun_targets")
        self.reactions.start_objective("melee_targets")
        for _ in range(3):
            self.reactions.report("idle", ("melee_targets",))
        self.reactions.complete_objective("melee_targets")
        self.assertEqual((self.reactions.rebellion, self.reactions.anger, self.reactions.stage), (75, 0, ""))
        self.assertEqual(self.reactions.grade, 1)
        self.reactions.rebellion = self.config.rebellion_grades[1]
        self.assertEqual(self.reactions.grade, 2)

    def test_each_stage_has_its_own_anger(self):
        self.reactions.start_objective("move_marker")
        self.reactions.report("off_course", ("move_marker",))
        self.reactions.start_objective("gun_targets")
        self.assertEqual(self.reactions.anger, 0)

    def test_fast_clean_objective_is_praised_and_calms_anger(self):
        self.reactions.start_objective("gun_targets")
        self.reactions.anger = 30
        self.reactions.update(1, ("gun_targets",), controllable=True, acting=True)
        self.reactions.complete_objective("gun_targets")
        self.assertEqual(self.reactions.anger, 30 - self.config.praise_anger)
        self.assertIn("잘하네", texts(self.reactions.pop())[0])

    def test_slow_or_scolded_objective_is_not_praised(self):
        self.reactions.start_objective("dash")
        self.reactions.update(self.config.praise_seconds["dash"] + 1, ("dash",), controllable=True, acting=True)
        self.reactions.complete_objective("dash")
        self.reactions.start_objective("gun_targets")
        self.reactions.report("spray", ("gun_targets",))
        self.reactions.pending.clear()
        self.reactions.complete_objective("gun_targets")
        self.assertEqual(self.reactions.pending, [])


class SceneConnectionTests(unittest.TestCase):
    def setUp(self):
        layout = load_layout(MAP)
        self.objectives = load_training_objectives(MAP, [gate.gate_id for gate in layout.gates])
        self.start = layout.player_start
        scene = CAMPAIGN.routes["scene_04"].scene
        self.run = TrainingRun(scene.scripts["ko"], self.objectives, "ko",
                               reactions=TrainingReactions(load_reactions(REACTIONS, "ko"), "ko"))

    def body(self, position):
        return SimpleNamespace(position_m=position, strong_dash=False, state="idle", boost_remaining_seconds=0.0)

    def until_wait(self):
        for _ in range(200):
            step = self.run.director.step
            if step.mode == "adv":
                self.run.advance()
            elif step.mode in ("auto", "brief", "focus"):
                self.run.update(30, self.body(self.start))
            else:
                return step

    def test_reaction_stages_name_real_scene_objectives(self):
        config = load_reactions(REACTIONS, "ko")
        used = {beat.objective_wait for beat in CAMPAIGN.routes["scene_04"].scene.scripts["ko"]} - {""}
        self.assertLessEqual(set(config.stages), used)
        self.assertLessEqual(set(config.praise_seconds), used)

    def test_standing_still_in_the_first_drill_fails_and_ends_in_game_over(self):
        self.assertEqual(self.until_wait().objective, "move_marker")
        for _ in range(400):
            self.run.observe(0.1, self.body(self.start), acting=False)
            self.run.update(0.1, self.body(self.start))
            if self.run.director.blocking:
                self.run.advance()
            if self.run.game_over:
                break
        self.assertTrue(self.run.game_over)
        self.assertEqual(self.run.reactions.rebellion, 0)

    def after_melee_drill(self, *, melee):
        """근접 표적 대기까지 진행해 근접 공격 여부를 알리고 목표를 끝낸 뒤 처음 보이는 대사."""
        for _ in range(50):
            step = self.until_wait()
            if step.objective == "melee_targets":
                break
            self.run.complete(step.objective)
        self.run.observe(0.1, self.body(self.start), acting=True, attacking=True, melee=melee)
        self.run.complete("melee_targets")
        return self.until_wait_or_line()

    def until_wait_or_line(self):
        for _ in range(50):
            step = self.run.director.step
            if step.mode == "adv" and step.beat.kind == "dialogue":
                return step.beat.text
            self.run.advance() if step.mode == "adv" else self.run.update(30, self.body(self.start))
        return None

    def test_melee_drill_ending_depends_on_drawing_the_blade(self):
        self.assertEqual(self.after_melee_drill(melee=True), "좋아. 다음.")
        self.setUp()
        self.assertEqual(self.after_melee_drill(melee=False), "……야.")

    def test_moving_away_from_the_marker_is_called_out(self):
        self.until_wait()
        x, y = self.objectives["move_marker"].course[0]
        self.run.observe(0.1, self.body((x, y)), acting=True)
        self.run.observe(0.1, self.body((x - 40, y)), acting=True)
        self.assertEqual(self.run.director.step.beat.text, "어디 가? 마커는 그쪽이 아니야.")
        self.assertFalse(self.run.director.frozen)


if __name__ == "__main__":
    unittest.main()
