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
            app._announce_unlocks()
            snapshots["ready"] = (snapshot(app), app.key_prompts.current)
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
            app._start_encounter(app.campaign.routes["scene_05"])
            snapshots["after"] = snapshot(app)

        self.run_entry(play)
        boot, move, ranged, melee = (snapshots[key] for key in ("boot", "move", "ranged", "melee"))
        # 운용 준비 전에는 UI가 모두 숨고 조작도 막힌다. 로드아웃 01의 원거리 무기만 백웨폰 없이 든다.
        self.assertIn("resources", boot["hidden"])
        self.assertEqual(boot["allows"], set())
        self.assertEqual((boot["loadouts"], boot["back_weapon"], boot["kind"]), (1, None, "ranged"))
        ready, prompt = snapshots["ready"]
        self.assertNotIn("resources", ready["hidden"])
        self.assertEqual((ready["allows"], prompt), (set(), None))
        # 이동 훈련: HP·에너지·대시만
        self.assertNotIn("resources", move["hidden"])
        self.assertTrue({"weapons", "minimap", "ultimate", "cursor"} <= move["hidden"])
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
