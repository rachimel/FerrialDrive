"""맵 훈련 진행기의 표시 순서·목표 대기·조건 판정과 씬 데이터 검증을 확인한다."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ferrial_drive.adv_scene import AdvBeat, AdvScene
from ferrial_drive.training_director import TrainingDirector, auto_seconds


def beat(kind, text, **options):
    return AdvBeat(kind, text, speaker="로제" if kind == "dialogue" else "", **options)


class TrainingDirectorTests(unittest.TestCase):
    def test_default_display_hides_narration_and_shows_dialogue_in_adv(self):
        director = TrainingDirector([beat("narration", "설명"), beat("cue", "지시"),
                                     beat("dialogue", "좋아."), beat("title_card", "TRAINING 01\nMOVE")])
        self.assertEqual((director.step.mode, director.step.beat.text), ("adv", "좋아."))
        self.assertTrue(director.blocking)
        director.update(10)
        self.assertEqual(director.step.beat.text, "좋아.")
        director.advance()
        self.assertEqual(director.step.beat.kind, "title_card")
        director.advance()
        self.assertTrue(director.finished)

    def test_auto_lines_advance_by_time_without_blocking(self):
        lines = ["앞에 표시된 지점 보이지?", "거기까지 이동해."]
        director = TrainingDirector([beat("dialogue", text, display="auto") for text in lines])
        self.assertEqual(director.step.mode, "auto")
        self.assertFalse(director.blocking)
        director.advance()
        self.assertEqual(director.step.beat.text, lines[0])
        director.update(auto_seconds(lines[0]) - .01)
        self.assertEqual(director.step.beat.text, lines[0])
        # 한 번의 긴 갱신으로 여러 줄을 지나간다.
        director.update(.01 + auto_seconds(lines[1]))
        self.assertTrue(director.finished)

    def test_objective_starts_without_waiting_and_waits_until_complete(self):
        director = TrainingDirector([
            beat("cue", "목표: 지정된 위치로 이동", objective_start="move"),
            beat("dialogue", "거기까지 이동해.", display="auto"),
            beat("narration", "플레이어가 이동을 완료한다.", objective_wait="move"),
            beat("dialogue", "좋아."),
        ])
        self.assertEqual(director.pop_started(), ["move"])
        self.assertEqual(director.pop_started(), [])
        self.assertEqual(director.active, {"move": "목표: 지정된 위치로 이동"})
        # 목표를 기다리기 전의 지시는 조작을 막는 브리핑이다.
        self.assertEqual(director.step.mode, "brief")
        self.assertTrue(director.frozen)
        director.update(60)
        self.assertEqual((director.step.mode, director.step.objective), ("wait", "move"))
        self.assertFalse(director.blocking)
        director.complete("other")
        self.assertEqual(director.step.mode, "wait")
        director.complete("move")
        self.assertEqual((director.step.mode, director.step.beat.text), ("adv", "좋아."))
        self.assertEqual(director.active, {})

    def test_objective_completed_early_does_not_wait(self):
        director = TrainingDirector([
            beat("cue", "목표", objective_start="move"),
            beat("dialogue", "기다려.", display="auto"),
            beat("narration", "완료", objective_wait="move"),
            beat("dialogue", "벌써?"),
        ])
        director.complete("move")
        director.update(60)
        self.assertEqual(director.step.beat.text, "벌써?")

    def test_when_is_judged_when_the_beat_is_reached(self):
        director = TrainingDirector([
            beat("dialogue", "공격 준비."),
            beat("dialogue", "봤는데 왜 맞아?", when="defense_failed"),
            beat("dialogue", "잘 읽었네.", when="defense_first_try"),
        ])
        director.set_flag("defense_first_try")
        director.advance()
        self.assertEqual(director.step.beat.text, "잘 읽었네.")

    def test_retry_reopens_a_failed_objective(self):
        director = TrainingDirector([
            beat("cue", "목표", objective_start="guard"),
            beat("narration", "대기", objective_wait="guard"),
            beat("dialogue", "왜 맞아?", when="failed"),
            beat("dialogue", "다시.", when="failed", objective_retry="guard"),
            beat("dialogue", "좋아."),
        ])
        director.pop_started()
        director.set_flag("failed")
        director.complete("guard", failed=True)
        self.assertEqual(director.step.beat.text, "왜 맞아?")
        director.advance()
        director.advance()
        self.assertEqual((director.step.mode, director.step.objective), ("wait", "guard"))
        self.assertEqual(director.pop_started(), ["guard"])
        self.assertEqual(director.active, {"guard": "목표"})
        director.clear_flag("failed")
        director.complete("guard")
        self.assertEqual(director.step.beat.text, "좋아.")
        self.assertEqual(director.retried, {"guard"})

    def test_retry_needs_an_earlier_wait(self):
        with self.assertRaises(ValueError):
            TrainingDirector([beat("dialogue", "다시.", objective_retry="guard"),
                              beat("narration", "대기", objective_wait="guard")])

    def test_checkpoints_are_reported_once_and_start_skips_earlier_objectives(self):
        beats = [
            beat("title_card", "T1", checkpoint="t1"),
            beat("cue", "이동", objective_start="move"),
            beat("narration", "대기", objective_wait="move"),
            beat("title_card", "T2", checkpoint="t2"),
            beat("cue", "사격", objective_start="shoot"),
            beat("narration", "대기", objective_wait="shoot"),
        ]
        director = TrainingDirector(beats)
        self.assertEqual(director.pop_checkpoints(), [("t1", 0)])
        director.advance()
        director.complete("move")
        self.assertEqual(director.pop_checkpoints(), [("t2", 3)])
        self.assertEqual(director.pop_checkpoints(), [])

        resumed = TrainingDirector(beats, start=3)
        self.assertEqual(resumed.pop_checkpoints(), [])
        self.assertEqual(resumed.completed, {"move"})
        self.assertEqual(resumed.step.beat.text, "T2")
        resumed.advance()
        self.assertEqual(resumed.pop_started(), ["shoot"])
        with self.assertRaises(ValueError):
            TrainingDirector(beats, start=len(beats))

    def test_focus_line_freezes_combat_for_the_longer_of_line_and_tour(self):
        director = TrainingDirector([
            beat("cue", "목표", objective_start="move"),
            beat("dialogue", "보이지?", display="auto", camera_focus="move"),
            beat("dialogue", "가.", display="auto"),
        ], focus_seconds=lambda objective: 10.0)
        self.assertEqual((director.step.mode, director.step.objective), ("focus", "move"))
        self.assertTrue(director.frozen)
        self.assertFalse(director.blocking)
        director.update(9.9)
        self.assertEqual(director.step.mode, "focus")
        director.update(.2)
        self.assertEqual((director.step.mode, director.step.beat.text), ("auto", "가."))
        self.assertFalse(director.frozen)

    def test_unlocks_accumulate_and_scenes_without_unlocks_open_everything(self):
        beats = [beat("dialogue", "부팅", display="auto"),
                 beat("dialogue", "준비 완료.", display="auto", unlock=("core",)),
                 beat("title_card", "T1", checkpoint="t1"),
                 beat("narration", "표적", unlock=("ranged",)),
                 beat("dialogue", "쏴.")]
        director = TrainingDirector(beats)
        self.assertEqual(director.unlocked, set())
        director.update(60)
        self.assertEqual(director.unlocked, {"core"})
        director.advance()
        self.assertEqual(director.unlocked, {"core", "ranged"})
        self.assertEqual(TrainingDirector(beats, start=2).unlocked, {"core"})
        self.assertEqual(TrainingDirector([beat("dialogue", "좋아.")]).unlocked,
                         {"core", "move", "ranged", "melee", "guard", "counter", "assault", "overdrive"})

    def test_instructions_for_an_objective_finished_early_are_skipped(self):
        beats = [
            beat("cue", "목표", objective_start="move"),
            beat("dialogue", "저기 보이지?", display="auto"),
            beat("dialogue", "거기까지 가.", display="auto"),
            beat("narration", "대기", objective_wait="move"),
            beat("dialogue", "좋아. 다음.", display="auto"),
        ]
        director = TrainingDirector(beats)
        self.assertEqual(director.step.beat.text, "저기 보이지?")
        # 지시 도중에 끝내면 남은 지시를 건너뛰고 바로 다음 반응으로 간다.
        director.complete("move")
        self.assertEqual(director.step.beat.text, "좋아. 다음.")
        # 클릭 대화가 사이에 있으면 그 대화는 건너뛰지 않는다.
        talk = TrainingDirector([beat("cue", "목표", objective_start="move"),
                                 beat("dialogue", "설명", display="auto"), beat("dialogue", "잘 들어."),
                                 beat("narration", "대기", objective_wait="move")])
        talk.complete("move")
        self.assertEqual(talk.step.beat.text, "설명")

    def test_instructions_before_a_wait_are_frozen_briefings_and_can_be_skipped(self):
        director = TrainingDirector([
            beat("cue", "목표", objective_start="shoot"),
            beat("dialogue", "표적 보이지?", display="auto"),
            beat("dialogue", "쏴.", display="auto"),
            beat("narration", "대기", objective_wait="shoot"),
            beat("dialogue", "좋아.", display="auto"),
        ])
        self.assertEqual((director.step.mode, director.frozen, director.blocking), ("brief", True, False))
        director.advance()  # 클릭으로 넘긴다.
        self.assertEqual(director.step.beat.text, "쏴.")
        director.update(60)
        self.assertEqual((director.step.mode, director.frozen), ("wait", False))
        director.complete("shoot")
        # 목표 뒤의 반응 대사는 조작 중에 흐른다.
        self.assertEqual((director.step.mode, director.step.beat.text, director.frozen), ("auto", "좋아.", False))

    def test_live_line_before_a_wait_keeps_the_controls(self):
        director = TrainingDirector([
            beat("cue", "목표", objective_start="break"),
            beat("narration", "대기", objective_wait="break"),
            beat("dialogue", "지금이야!", display="live", objective_start="assault"),
            beat("narration", "대기", objective_wait="assault"),
            beat("dialogue", "좋아."),
        ])
        director.complete("break")
        self.assertEqual((director.step.mode, director.step.beat.text, director.frozen), ("auto", "지금이야!", False))
        self.assertIn("assault", director.active)
        # 외침이 끝나기 전에 해내면 남은 외침을 건너뛴다.
        director.complete("assault")
        self.assertEqual(director.step.beat.text, "좋아.")
        waiting = TrainingDirector([
            beat("dialogue", "지금이야!", display="live", objective_start="assault"),
            beat("narration", "대기", objective_wait="assault"),
        ])
        waiting.update(60)
        self.assertEqual((waiting.step.mode, waiting.step.objective), ("wait", "assault"))

    def test_only_title_cards_and_paused_lines_stop_time(self):
        director = TrainingDirector([
            beat("title_card", "T1"),
            beat("dialogue", "그냥 대화"),
            beat("dialogue", "멈추는 대화", pause=True),
            beat("title_card", "T2", pause=False),
        ])
        seen = []
        for _ in range(4):
            seen.append((director.step.beat.text, director.frozen, director.stops_time))
            director.advance()
        self.assertEqual(seen, [("T1", True, True), ("그냥 대화", True, False),
                                ("멈추는 대화", True, True), ("T2", True, False)])

    def test_invalid_time_is_rejected(self):
        director = TrainingDirector([beat("dialogue", "좋아.", display="auto")])
        for value in (-1, float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                director.update(value)


class Scene04TrainingTests(unittest.TestCase):
    ORDER = ["move_marker", "dash", "gun_targets", "melee_targets", "guard_block", "dodge", "counter", "break",
             "break_assault"]

    def play(self, language, *defense_flags):
        scene = AdvScene.load(Path(__file__).resolve().parents[2] / "game/scenes/scene_04.json")
        director = TrainingDirector(scene.script(language))
        started, shown = [], []
        for _ in range(500):
            started += director.pop_started()
            step = director.step
            if step.mode == "finished":
                break
            if step.mode == "adv":
                shown.append(step.beat.text)
                director.advance()
            elif step.mode in ("auto", "brief", "focus"):
                shown.append(step.beat.text)
                director.update(60)
            else:
                if step.objective == "dodge":
                    for flag in defense_flags:
                        director.set_flag(flag)
                director.complete(step.objective)
        return director, started, shown

    def test_every_objective_starts_in_order_and_the_scene_finishes(self):
        for language in ("ko", "en"):
            with self.subTest(language=language):
                director, started, _ = self.play(language, "dodge_first_try")
                self.assertTrue(director.finished)
                self.assertEqual(started, self.ORDER)
                self.assertEqual(director.completed, set(self.ORDER))

    def test_defense_reaction_follows_the_result(self):
        _, _, failed = self.play("ko", "dodge_failed", "dodge_failed_hit", "dodge_failed_first")
        _, _, clean = self.play("ko", "dodge_first_try")
        self.assertIn("봤는데 왜 맞아? 예고 보이면 바로 빠져.", failed)
        self.assertNotIn("봤는데 왜 맞아? 예고 보이면 바로 빠져.", clean)
        self.assertIn("좋아. 공격은 제대로 읽었네.", clean)
        # 플레이 장면을 설명하는 내레이션은 맵에 띄우지 않는다.
        self.assertNotIn("플레이어가 이동을 완료한다.", clean)

    def test_break_moment_does_not_take_the_controls_away(self):
        scene = AdvScene.load(Path(__file__).resolve().parents[2] / "game/scenes/scene_04.json")
        director = TrainingDirector(scene.script("ko"), start=next(
            index for index, row in enumerate(scene.script("ko")) if row.checkpoint == "training_03"))
        for _ in range(200):
            step = director.step
            if step.mode == "wait" and step.objective == "break":
                break
            if step.mode == "adv":
                director.advance()
            elif step.mode == "wait":
                director.complete(step.objective)
            else:
                director.update(60)
        self.assertNotIn("assault", director.unlocked)
        director.complete("break")
        self.assertEqual((director.step.mode, director.frozen), ("auto", False))
        self.assertIn("assault", director.unlocked)
        self.assertIn("break_assault", director.active)


class CampaignStageTests(unittest.TestCase):
    def test_training_and_evaluation_are_played_on_the_map(self):
        from ferrial_drive.adv_campaign import AdvCampaign

        campaign = AdvCampaign(Path(__file__).resolve().parents[2] / "game/scenes/campaign.json")
        # 기초 훈련과 종합 평가는 한 씬이다. 패배하면 맵 위에 패배 대사를 띄우고 평가 시작부터 다시 한다.
        training = campaign.routes["scene_04"]
        self.assertEqual((training.stage, training.encounter, training.next_scene, training.on_defeat),
                         ("map_training", None, "scene_05_result", "scene_05_defeat"))
        self.assertNotIn("scene_05", campaign.routes)
        self.assertIsNone(campaign.routes["scene_05_defeat"].next_scene)
        self.assertTrue(all(route.stage is None for key, route in campaign.routes.items() if key != "scene_04"))

    def test_evaluation_waves_follow_the_script_only_on_the_map(self):
        scene = AdvScene.load(Path(__file__).resolve().parents[2] / "game/scenes/scene_04.json")
        cases = ((), ("rebellion_mild",), ("rebellion_severe",))
        for language, extra in ((language, extra) for language in ("ko", "en") for extra in cases):
            with self.subTest(language=language, flags=extra):
                beats = scene.script(language)
                start = next(index for index, beat in enumerate(beats) if beat.checkpoint == "evaluation")
                self.assertEqual(beats[start].text, "종합 모의전")
                director = TrainingDirector(beats, flags={"scripted_waves", *extra}, start=start)
                started = []
                for _ in range(200):
                    started += director.pop_started()
                    step = director.step
                    if step.mode == "finished":
                        break
                    if step.mode == "adv":
                        director.advance()
                    elif step.mode in ("auto", "brief", "focus"):
                        director.update(60)
                    else:
                        director.complete(step.objective)
                self.assertTrue(director.finished)
                # 반항 등급이 있으면 인간형 뒤에 증원 페이즈가 붙는다.
                self.assertEqual(started, ["arena_entry", "wave_assault", "wave_gunner", "wave_heavy",
                                           "wave_humanoid"] + ["wave_reinforce"] * bool(extra))
                # ADV로 재생하면 웨이브 항목은 건너뛴다.
                plain = TrainingDirector(beats, start=start)
                self.assertEqual(plain.active, {})

    def test_stage_must_be_known_and_not_an_encounter(self):
        from ferrial_drive.adv_campaign import AdvCampaign

        scene = (Path(__file__).resolve().parents[2] / "game/scenes/scene_04.json").read_bytes()
        cases = ((None, None), ("arena", "맵 훈련 연결 오류"), ("map_training", "맵 훈련 연결 오류"))
        for stage, message in cases:
            with self.subTest(stage=stage), TemporaryDirectory() as folder:
                Path(folder, "scene_04.json").write_bytes(scene)
                entry = {"source": "scene_04.json"}
                if stage:
                    entry["stage"] = stage
                if stage == "map_training":
                    # 맵 훈련과 교전 진입을 한 씬에 함께 둘 수 없다.
                    entry.update(encounter="training", next="scene_04")
                path = Path(folder, "campaign.json")
                path.write_text(json.dumps({"start": "scene_04", "scenes": [entry]}), encoding="utf-8")
                if message is None:
                    AdvCampaign(path)
                else:
                    with self.assertRaisesRegex(ValueError, message):
                        AdvCampaign(path)


class CheckpointSlotTests(unittest.TestCase):
    def test_auto_slot_is_listed_only_for_campaign_loading(self):
        from ferrial_drive.adv_campaign import AdvCampaign
        from ferrial_drive.adv_scene import AdvPlayback
        from ferrial_drive.ui.adv_application import AdvApplication

        campaign = AdvCampaign(Path(__file__).resolve().parents[2] / "game/scenes/campaign.json")
        scene = campaign.routes["scene_04"].scene
        with TemporaryDirectory() as folder:
            app = AdvApplication("ko", scene=scene, scenes=campaign.scenes, save_dir=Path(folder))
            self.assertEqual(app._listed_slots("load"), ("1", "2", "3", "auto"))
            self.assertEqual(app._listed_slots("save"), ("1", "2", "3"))
            app.storage.save("auto", AdvPlayback(scene, "ko", position=24))
            loaded = app.storage.load("auto")
            self.assertEqual((loaded.scene.scene_id, loaded.position, loaded.current.checkpoint),
                             ("scene_04", 24, "training_02"))
            single = AdvApplication("ko", scene=scene, save_dir=Path(folder))
            self.assertEqual(single._listed_slots("load"), ("1", "2", "3"))


class TrainingBeatDataTests(unittest.TestCase):
    def load(self, row):
        document = {"id": "x", "revision": 1, "scripts": {"ko": [row]}}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "scene.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            return AdvScene.load(path)

    def test_training_fields_are_validated(self):
        valid = self.load({"kind": "cue", "text": "목표", "objective_start": "move", "display": "auto"})
        self.assertEqual(valid.scripts["ko"][0].objective_start, "move")
        unlocked = self.load({"kind": "cue", "text": "목표", "unlock": ["core", "ranged"]})
        self.assertEqual(unlocked.scripts["ko"][0].unlock, ("core", "ranged"))
        self.assertEqual(self.load({"kind": "dialogue", "speaker": "로제", "text": "x", "display": "live"})
                         .scripts["ko"][0].display, "live")
        for row in ({"kind": "cue", "text": "x", "display": "popup"},
                    {"kind": "cue", "text": "x", "unlock": ["ultimate"]},
                    {"kind": "cue", "text": "x", "camera_focus": "move"},
                    {"kind": "cue", "text": "x", "objective_start": "Move"},
                    {"kind": "cue", "text": "x", "objective_start": "a", "objective_wait": "a"}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.load(row)


if __name__ == "__main__":
    unittest.main()
