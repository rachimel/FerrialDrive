"""본편에서 맵 훈련 씬(SCENE 04)에 들어가는 경로가 모두 맵 훈련으로 열리는지 실제 창에서 확인한다."""

import tempfile
import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvPlayback
from ferrial_drive.runtime import run_application
from ferrial_drive.ui.state import Health
from game.application import CAMPAIGN_PATH, GameApplication, GameRenderSession
from ferrial_drive.adv_campaign import AdvCampaign

CAMPAIGN_SCENE04 = AdvCampaign(CAMPAIGN_PATH).routes["scene_04"].scene
# 로컬 전용 실제 에셋. 없으면 공개 도형(demo)으로 실행한다.
PLAYER_MESH = Path(__file__).resolve().parents[2] / "data/runtime/player_mesh"


class GameTrainingEntryTests(unittest.TestCase):
    def run_entry(self, enter_scene04, inspect=None, *, demo=True):
        """`enter_scene04(app)`로 SCENE 04에 들어간 뒤의 상태를 반환한다. `inspect(app)`의 결과도 덧붙인다.

        `demo=False`는 로컬 실제 에셋으로 실행한다(플레이어 메시가 필요한 Break Assault 시전용)."""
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
            run_application(lambda: ProbeGame(demo=demo, mute=True, adv_save_dir=Path(folder),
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
            while run.director.position < 10:
                if run.director.step.mode == "adv":
                    run.advance()
                else:
                    run.director.update(60)

        def inspect(app):
            saved = app.training_adv.storage.load("auto")
            return saved.position, saved.current.checkpoint, app._training_notice, app._training_notice_seconds > 0

        states = self.run_entry(jump_and_reach_checkpoint, inspect)
        self.assertEqual(states[0][5], (10, "training_01", "체크포인트 저장됨", True))

    def test_instructor_fail_restarts_from_the_last_checkpoint(self):
        def fail_first_drill(app):
            app.adv._jump_scene()
            app._update_adv(0)
            run = app.training
            for _ in range(200):
                step = run.director.step
                if step.mode == "wait":
                    break
                run.advance() if step.mode == "adv" else run.update(60, app.controller)
            for _, position in run.pop_checkpoints():
                app._save_training_checkpoint(position)
            # 이동 지시 뒤 가만히 있어 분노가 가득 찬 상황을 만든다.
            run.reactions.anger = run.reactions.config.anger_max - 1
            run.reactions.report("idle", ("move_marker",))
            run._show_reactions()
            for _ in range(20):
                if not run.director.blocking:
                    break
                run.advance()
            app._update_training(0.016)

        def inspect(app):
            run = app.training
            return run.director.position, run.game_over, run.reactions.failed, app._training_restart_position

        states = self.run_entry(fail_first_drill, inspect)
        # 새 진행으로 바뀌어 TRAINING 01 제목 카드(체크포인트)부터 다시 시작한다.
        self.assertEqual(states[0][5], (10, False, False, 10))

    def test_guard_drill_counts_a_real_drone_hit_on_the_guard(self):
        results = {}

        def stand_and_take_hits(app):
            app.adv._jump_scene()
            app._update_adv(0)
            app._close_training()
            start = next(index for index, beat in enumerate(CAMPAIGN_SCENE04.scripts["ko"])
                         if beat.checkpoint == "training_03")
            app._start_training(app.campaign.routes["scene_04"], start=start)
            run = app.training

            def close_lessons():
                # 조작 데모 수업 팝업은 교전을 멈춘다. 플레이어처럼 확인해 닫는다.
                while app.lesson_board and app.lesson_board.modal:
                    app.lesson_board.update(1.0)
                    app.lesson_board.confirm()

            def play_until(objective, seconds):
                # 대화·지시는 넘기고, 조작할 수 있으면 제자리에 서서 드론 공격을 받는다.
                for _ in range(int(seconds * 60)):
                    if objective in run.director.completed:
                        return True
                    if run.director.blocking or run.director.step.mode == "brief":
                        run.advance()
                    close_lessons()
                    app._update_training(1 / 60)
                return objective in run.director.completed

            # 막기 단계에 들어오면 에너지를 채우고, 가드를 켜 두면 실제 공격을 가드가 줄여 성공한다.
            for _ in range(600):
                if run.director.step.mode == "wait":
                    break
                run.advance() if run.director.blocking or run.director.step.mode == "brief" else None
                app._update_training(1 / 60)
            app._update_training(1 / 60)  # 목표를 조작할 수 있게 되면 수업 팝업이 열린다.
            close_lessons()
            results["energy"] = app.hud.energy_amount.amount
            app.guard_enabled = True
            app.sync_guard_status()
            results["guard"] = (play_until("guard_block", 30), "guard_block" in run.director.failed)
            # 피하기 단계에서 가드를 켠 채 맞으면 '가드로 받음' 실패로 다시 시작한다.
            for _ in range(600):
                if run.director.step.mode == "wait" and run.director.step.objective == "dodge":
                    break
                run.advance() if run.director.blocking or run.director.step.mode == "brief" else None
                app._update_training(1 / 60)
            failed = False
            for _ in range(30 * 60):
                if "dodge_failed_guarded" in run.director.flags:
                    failed = True
                    break
                close_lessons()
                app._update_training(1 / 60)
            results["dodge"] = failed

        self.run_entry(stand_and_take_hits)
        self.assertGreaterEqual(results["energy"], 99)
        self.assertEqual(results["guard"], (True, False))
        self.assertTrue(results["dodge"])

    @staticmethod
    def evaluation_start(run):
        return next(index for index, beat in enumerate(run.director.beats) if beat.checkpoint == "evaluation")

    def test_arriving_at_evaluation_swaps_enemies_but_keeps_the_mech(self):
        arrival = {}

        def arrive_as_rebel(app):
            app.adv._jump_scene()
            app._update_adv(0)
            run = app.training
            # 기초 훈련을 끝까지 진행해 종합 평가 제목 카드에 도착한다.
            for _ in range(400):
                step = run.director.step
                if step.beat is not None and step.beat.checkpoint == "evaluation":
                    break
                if step.mode == "adv":
                    run.advance()
                elif step.mode == "wait":
                    run.complete(step.objective)
                else:
                    run.update(60, app.controller)
            arrival["position"] = (app.controller.position_m[0] + 30.0, app.controller.position_m[1] + 20.0)
            app.controller.position_m = arrival["position"]
            maximum = app.hud.state.hud.player_health.maximum
            app.hud.set_hud(player_health=Health(maximum * 0.2, maximum))
            run.reactions.rebellion = 100  # 남은 분노가 심함 기준(90)을 넘었다.
            arrival["run"] = run
            app._update_training(1 / 60)

        def inspect(app):
            run = app.training
            health = app.hud.state.hud.player_health
            waves = {name: len(rows) for name, rows in app.encounter.waves.items()}
            return (run is arrival["run"], tuple(app.controller.position_m), health.current == health.maximum, waves,
                    sorted(flag for flag in run.director.flags if flag.startswith("rebellion")),
                    run.director.step.beat.text, app._rebellion_grade)

        states = self.run_entry(arrive_as_rebel, inspect)
        same_run, position, full, waves, flags, text, grade = states[0][5]
        # 씬을 바꾸지 않고 같은 진행에서 적만 평가 배치로 바뀐다. 기체 위치는 그대로, HP는 가득 찬다.
        self.assertTrue(same_run)
        self.assertEqual(position, arrival["position"])
        self.assertTrue(full)
        self.assertEqual(waves, {"assault": 28, "gunner": 20, "heavy": 11, "humanoid": 3, "reinforce": 48})
        self.assertEqual((flags, grade), (["rebellion_severe"], 2))
        self.assertEqual(text, "종합 모의전")

    def test_evaluation_defeat_restarts_on_the_map_and_lowers_the_grade_once(self):
        result = {}

        def lose_as_rebel(app):
            app.adv._jump_scene()
            app._update_adv(0)
            route = app.training_route
            result["start"] = start = self.evaluation_start(app.training)
            app._close_training()
            app._rebellion_grade = 2
            app._start_training(route, start=start)
            run, shown = app.training, []
            # 기체가 쓰러진 판정을 만들고, 맵 위에 뜬 패배 대사를 넘긴다.
            for _ in range(600):
                if app.training is not run:
                    break
                app.encounter.result = "defeat"
                app._update_training(1 / 60)
                step = run.director.step
                if run.director.interjecting and step.mode == "adv":
                    shown.append(step.beat.text)
                    run.advance()
            result["shown"] = shown
            result["ended"] = app.adv is None and app.training is not None and app.training is not run

        def inspect(app):
            run = app.training
            waves = {name: len(rows) for name, rows in app.encounter.waves.items()}
            return (waves, sorted(flag for flag in run.director.flags if flag.startswith("rebellion")),
                    (app._rebellion_grade, app._rebellion_eased), run.director.position)

        states = self.run_entry(lose_as_rebel, inspect)
        waves, flags, grade, position = states[0][5]
        # ADV로 나가지 않고 맵에서 패배 대사 3줄을 띄운 뒤 평가 시작부터 다시 한다.
        self.assertTrue(result["ended"])
        self.assertEqual(len(result["shown"]), 3)
        self.assertEqual(position, result["start"])
        # 등급을 한 단계 내려 약간 등급 배치와 완화 대사 조건으로 재도전한다.
        self.assertEqual(grade, (1, True))
        self.assertEqual(waves, {"assault": 22, "gunner": 16, "heavy": 8, "humanoid": 2, "reinforce": 18})
        self.assertEqual(flags, ["rebellion_eased", "rebellion_mild"])

    def test_hud_and_controls_open_in_stages_and_limits_are_lifted_after_training(self):
        snapshots = {}

        def snapshot(app):
            view = app.hud.view
            hud = app.hud.state.hud
            return {"hidden": view.hidden_parts,
                    "allows": {action for action in ("move", "attack", "swap", "guard") if app.training_allows(action)},
                    "loadouts": len(hud.loadouts), "back_weapon": hud.loadouts[0].ranged.auxiliary_kind,
                    "kind": hud.active_weapon_kind}

        def play(app):
            app.adv._jump_scene()
            app._update_adv(0)
            run = app.training
            snapshots["boot"] = snapshot(app)
            # "운용 준비 완료."에서 HUD만 보이고, 이동은 이동 목표의 지시가 끝난 뒤에 연다.
            for _ in range(50):
                if "core" in run.director.unlocked:
                    break
                run.advance() if run.director.step.mode == "adv" else run.update(.5, app.controller)
            app._apply_training_hud()
            snapshots["ready"] = snapshot(app)
            for label, objective in (("move", "move_marker"), ("ranged", "gun_targets"), ("melee", "melee_targets")):
                for _ in range(200):
                    step = run.director.step
                    if step.mode == "wait" and step.objective == objective:
                        break
                    if step.mode == "adv":
                        run.advance()
                    elif step.mode == "wait":
                        run.complete(step.objective)
                    else:
                        run.update(60, app.controller)
                app._apply_training_hud()
                snapshots[label] = snapshot(app)
            snapshots["guard_on_at_melee"] = app.guard_enabled
            cooldown = app.hud.state.ultimate_cooldown_seconds
            app.perform_hud_action("ultimate")
            app.perform_hud_action("loadout")
            snapshots["blocked"] = (app.hud.state.ultimate_cooldown_seconds == cooldown,
                                    app.hud.state.hud.active_loadout_index)
            app._start_encounter(app.campaign.routes["scene_04"])
            snapshots["after"] = snapshot(app)

        self.run_entry(play)
        boot, move, ranged, melee = (snapshots[key] for key in ("boot", "move", "ranged", "melee"))
        # 운용 준비 전에는 UI가 모두 숨고 조작도 막힌다. 로드아웃 01의 원거리 무기만 백웨폰 없이 든다.
        self.assertIn("resources", boot["hidden"])
        self.assertEqual(boot["allows"], set())
        self.assertEqual((boot["loadouts"], boot["back_weapon"], boot["kind"]), (1, None, "ranged"))
        ready = snapshots["ready"]
        self.assertNotIn("resources", ready["hidden"])
        self.assertEqual(ready["allows"], set())
        # 이동 훈련: HP·에너지·대시만
        self.assertNotIn("resources", move["hidden"])
        self.assertTrue({"weapons", "minimap", "ultimate"} <= move["hidden"])
        self.assertEqual(move["allows"], {"move"})
        # 원거리 훈련: 기관단총 카드와 조준점
        self.assertFalse({"weapons", "ranged_card", "cursor"} & ranged["hidden"])
        self.assertTrue({"melee_card", "swap_slot", "ultimate"} <= ranged["hidden"])
        self.assertEqual(ranged["allows"], {"move", "attack"})
        # 근접 훈련: 도검 카드와 무기 전환. 필살기·로드아웃 탭은 끝까지 숨긴다. 가드는 방어 훈련에서 연다.
        self.assertFalse({"melee_card", "swap_slot"} & melee["hidden"])
        self.assertEqual(melee["hidden"], {"ultimate", "loadout_tabs"})
        self.assertEqual(melee["allows"], {"move", "attack", "swap"})
        self.assertFalse(snapshots["guard_on_at_melee"])
        self.assertEqual(snapshots["blocked"], (True, 0))
        # 평가 교전에서는 다시 모두 보이고 로드아웃 2세트로 돌아온다.
        after = snapshots["after"]
        self.assertEqual((after["hidden"], after["loadouts"], after["back_weapon"]), (frozenset(), 2, "back_weapon"))

    def test_briefing_lines_block_controls_until_the_objective_starts(self):
        from types import SimpleNamespace
        results = []

        def play(app):
            app.adv._jump_scene()
            app._update_adv(0)
            run = app.training
            press = lambda key: app.handle_event(SimpleNamespace(type=app.pico.SDL_KEYDOWN, key=key, repeat=False))
            for _ in range(300):
                step = run.director.step
                if step.mode == "brief" and step.beat.text.startswith("표적"):
                    press(app.pico.SDLK_d)
                    results.append(("brief", run.director.frozen, sorted(app.keys)))
                    press(app.pico.SDLK_SPACE)  # 넘기기
                elif step.mode == "wait" and step.objective == "gun_targets":
                    press(app.pico.SDLK_d)
                    results.append(("wait", run.director.frozen, sorted(app.keys)))
                    return
                elif step.mode == "adv":
                    run.advance()
                elif step.mode == "wait":
                    run.complete(step.objective)
                else:
                    run.update(60, app.controller)

        self.run_entry(play)
        self.assertEqual(results[0], ("brief", True, []))
        self.assertEqual(results[-1], ("wait", False, ["d"]))

    def start_training03(self, app):
        """TRAINING 03 체크포인트부터 맵 훈련을 시작하고 한 프레임씩 진행하는 함수들을 돌려준다."""
        app.adv._jump_scene()
        app._update_adv(0)
        app._close_training()
        start = next(index for index, beat in enumerate(CAMPAIGN_SCENE04.scripts["ko"])
                     if beat.checkpoint == "training_03")
        app._start_training(app.campaign.routes["scene_04"], start=start)
        run = app.training

        def close_lessons():
            while app.lesson_board and app.lesson_board.modal:
                app.lesson_board.update(1.0)
                app.lesson_board.confirm()

        def step(frames=1):
            for _ in range(frames):
                if run.director.blocking or run.director.step.mode == "brief":
                    run.advance()
                app._update_training(1 / 60)

        def reach_wait(objective, *, finish_earlier=True):
            """`objective`의 대기까지 간다. 앞 목표는 드론이 착지한 뒤 대신 끝낸다."""
            for _ in range(3600):
                current = run.director.step
                if current.mode == "wait" and current.objective == objective:
                    return True
                if current.mode == "wait" and finish_earlier:
                    # 수업 팝업은 교전을 멈추므로 먼저 닫아야 드론이 착지한다.
                    close_lessons()
                    if not app.enemy_drops.active:
                        run.complete(current.objective)
                step()
            return False

        return run, step, reach_wait, close_lessons

    def test_drone_is_protected_until_the_break_drill(self):
        results = {}

        def drive(app):
            run, step, reach_wait, close_lessons = self.start_training03(app)
            results["guard"] = reach_wait("guard_block")
            for _ in range(900):  # 수업 팝업을 닫고 드론이 착지할 때까지 기다린다.
                close_lessons()
                step()
                if "D1" in app.encounter.enemies and not app.enemy_drops.active:
                    break
            drone = app.encounter.enemies["D1"]
            full = drone.health
            # 본편의 피해·제압 누적 경로로 때린다.
            app.hud.damage_target("D1", 100)
            app.apply_break_impact("D1", "pdw_impact", scale=1000)
            results["shielded"] = (drone.health == full, drone.phase != "break", app.encounter.shield_blocks,
                                   app.hud.state.hud.combo_count)
            results["counter"] = ("counter" in run.director.unlocked, app.resolve_swap_counter(None))
            for _ in range(run.reactions.config.early_attack_hits):
                app.hud.damage_target("D1", 100)
            step()
            results["scolded"] = run.reactions.counts.get("early_attack", 0)
            results["break"] = reach_wait("break")
            step()
            close_lessons()
            step()
            app.hud.damage_target("D1", 100)
            results["open"] = (drone.health, "D1" in app.encounter.shielded_ids)
            results["full"] = full

        self.run_entry(drive)
        self.assertTrue(results["guard"])
        self.assertEqual(results["shielded"], (True, True, 1, 0))
        self.assertEqual(results["counter"], (False, False))
        self.assertEqual(results["scolded"], 1)
        self.assertTrue(results["break"])
        self.assertEqual(results["open"], (results["full"] - 100, False))

    def test_break_moment_keeps_the_controls_and_assault_follows(self):
        results = {}

        def drive(app):
            run, step, reach_wait, close_lessons = self.start_training03(app)
            results["reached"] = reach_wait("break")
            step()  # 조작할 수 있게 되면 Assault 수업을 Break 전에 미리 보여 준다.
            results["lesson"] = app.lesson_board.modal.lesson_id if app.lesson_board.modal else None
            results["locked"] = app.training_allows("assault")
            close_lessons()
            step(30)
            results["card"] = getattr(app._lesson_card(), "lesson_id", None)
            # 실제 제압 누적 경로로 드론을 무너뜨린다.
            app.apply_break_impact("D1", "pdw_impact", scale=1000)
            step()
            director = run.director
            results["moment"] = (director.step.mode, director.frozen, director.step.beat.text,
                                 app.lesson_board.modal is None, getattr(app._lesson_card(), "lesson_id", None),
                                 app.training_allows("assault"), "break_assault" in director.active)
            drone = app.encounter.enemies["D1"]
            results["broken"] = drone.phase
            results["mesh"] = bool(app.player_mesh)
            if not results["mesh"]:
                return
            # 드론 바로 앞에서 시전한다(거리·벽 조건은 이 검사의 대상이 아니다).
            app.controller.position_m = (drone.position_m.x - 12, drone.position_m.y)
            app.perform_hud_action("break_assault")
            results["cast"] = app.break_assault is not None
            for _ in range(20 * 60):
                if "break_assault" in director.completed:
                    break
                step()
            results["assault"] = "break_assault" in director.completed

        # 실제 플레이어 메시가 있어야 Break Assault를 시전한다. 없으면 Break 순간까지만 확인한다.
        self.run_entry(drive, demo=not PLAYER_MESH.exists())
        self.assertTrue(results["reached"])
        self.assertEqual((results["lesson"], results["locked"], results["card"]), ("assault", False, "assault"))
        self.assertEqual(results["moment"], ("auto", False, "지금이야! 들어가!", True, "assault", True, True))
        self.assertEqual(results["broken"], "break")
        if not results["mesh"]:
            self.skipTest("로컬 플레이어 메시가 없어 Break Assault 시전은 확인하지 않았다.")
        self.assertTrue(results["cast"])
        self.assertTrue(results["assault"])

    def test_auto_slot_restores_training03(self):
        def load_checkpoint(app):
            scene = app.campaign.routes["scene_04"].scene
            # 저장 위치는 조건 없는 대사만 센 ADV 재생 위치다.
            position = next(index for index, beat in enumerate(AdvPlayback(scene, "ko").beats)
                            if beat.checkpoint == "training_03")
            app.adv.storage.save("auto", AdvPlayback(scene, "ko", position=position))
            app.adv._load("auto")

        def inspect(app):
            gates = app.stage.gate_motion
            return (app.training.start_checkpoint,
                    all(gates.is_opening(gate) for gate in ("gate_start", "gate_training_entry")),
                    not any(app._training_enemy_alive(enemy_id) for enemy_id in ("G1", "G4", "M1", "M4")),
                    app._training_enemy_alive("D1"))

        states = self.run_entry(load_checkpoint, inspect)
        adv_open, training, _, position, player, restored = states[0]
        beats = CAMPAIGN_SCENE04.scripts["ko"]
        training03 = next(index for index, beat in enumerate(beats) if beat.checkpoint == "training_03")
        self.assertEqual((adv_open, training, position), (False, True, training03))
        self.assertEqual(restored, ("training_03", True, True, True))
        # 체크포인트 시작점 [820, 380] 단위 = ((820 + 40) * 0.5, (380 + 53) * 0.5) 미터
        self.assertAlmostEqual(player[0], 430, delta=1)
        self.assertAlmostEqual(player[1], 216.5, delta=1)


if __name__ == "__main__":
    unittest.main()
