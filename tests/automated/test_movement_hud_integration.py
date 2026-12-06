"""이동·UI 공유 좌표·명중·입력·정지·초기화 연결을 검사한다."""

from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
import json
from tempfile import TemporaryDirectory
from unittest.mock import Mock
import unittest

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.combat.sword_effects import SwordTarget
from ferrial_drive.combat.training_ground import GroundProjection
from ferrial_drive.animation import ScalarAnimation
from ferrial_drive.ui.energy import EnergyCharge
from ferrial_drive.ui.movement_hud import MovementHud


ROOT = Path(__file__).resolve().parents[2]


class MovementHudIntegrationTests(unittest.TestCase):
    def test_counter_totals_reset_only_after_exit_and_next_hit_starts_fresh(self):
        from ferrial_drive.ui.preview import HudPreview
        hud = self.hud
        hud.transition.update(1)
        hud.damage_target("A", 25)
        HudPreview.update(hud, 0)
        motion = hud.counter_motion
        end_seconds = motion.enter_seconds + motion.hold_seconds + motion.exit_seconds
        HudPreview.update(hud, end_seconds - .001)
        self.assertGreater(motion.visual.fraction, 0)
        self.assertEqual((hud.state.hud.combo_count, hud.state.hud.total_damage_dealt), (1, 25))
        health = hud.enemies["A"]["health"]
        HudPreview.update(hud, .002)
        self.assertEqual(motion.visual.fraction, 0)
        self.assertEqual((hud.state.hud.combo_count, hud.state.hud.total_damage_dealt), (0, 0))
        for counter in (hud.hit_counter, hud.damage_counter):
            self.assertEqual((counter.previous_value, counter.value, counter.latest_value), (0, 0, 0))
            self.assertFalse(counter.visual.moving)
        self.assertEqual(hud.enemies["A"]["health"], health)
        hud.damage_target("A", 13)
        HudPreview.update(hud, .01)
        self.assertEqual((hud.state.hud.combo_count, hud.state.hud.total_damage_dealt), (1, 13))
        self.assertTrue(motion.visual.entering)

    def test_hit_during_counter_exit_continues_totals_and_pause_freezes_expiry(self):
        from ferrial_drive.ui.preview import HudPreview
        hud = self.hud
        hud.transition.update(1)
        hud.damage_target("A", 25)
        HudPreview.update(hud, 0)
        motion = hud.counter_motion
        HudPreview.update(hud, motion.enter_seconds + motion.hold_seconds + motion.exit_seconds / 2)
        self.assertTrue(motion.visual.exiting)
        hud.damage_target("A", 13)
        HudPreview.update(hud, .01)
        self.assertEqual((hud.state.hud.combo_count, hud.state.hud.total_damage_dealt), (2, 38))
        self.assertTrue(motion.visual.entering)
        hud.pause.request(True)
        age = motion.age
        HudPreview.update(hud, 10)
        self.assertEqual(motion.age, age)
        self.assertEqual((hud.state.hud.combo_count, hud.state.hud.total_damage_dealt), (2, 38))

    def test_overdrive_does_not_shorten_accumulation_window_but_keeps_existing_popup_speed(self):
        from ferrial_drive.ui.preview import HudPreview
        hud = self.hud
        hud.scene = 'combat'
        hud.transition.update(1)
        hud.apply_target('A')
        hud.perform('overdrive')
        hud.damage_target('A', 25)
        HudPreview.update(hud, .05)
        self.assertFalse(hud.damage_numbers.visuals)
        self.assertAlmostEqual(hud.damage_numbers.elapsed_seconds, .05)
        hud.damage_target('A', 13)
        HudPreview.update(hud, .05)
        self.assertEqual([v.amount for v in hud.damage_numbers.visuals], [38])
        self.assertAlmostEqual(hud.damage_numbers.popups[0].animation.elapsed_seconds, 0)
        HudPreview.update(hud, .01)
        self.assertAlmostEqual(hud.damage_numbers.popups[0].animation.elapsed_seconds, .02)

    def test_instant_damage_updates_gameplay_now_but_shows_one_sum_after_window_and_freezes_on_pause(self):
        from ferrial_drive.ui.preview import HudPreview
        hud = self.hud
        hud.scene = 'combat'
        hud.transition.update(1)
        hud.apply_target('A')
        before = hud.enemies['A']['health'].current
        hud.damage_target('A', 25)
        hud.damage_target('A', 13)
        self.assertEqual(hud.enemies['A']['health'].current, before - 38)
        self.assertEqual(hud.state.hud.total_damage_dealt, 38)
        self.assertEqual(hud.state.hud.combo_count, 2)
        self.assertTrue(hud.pending_recovery)
        self.assertFalse(hud.particle_system.commands)
        self.assertFalse(hud.damage_numbers.visuals)
        hud.pause.request(True)
        HudPreview.update(hud, .5)
        self.assertEqual(hud.damage_numbers.elapsed_seconds, 0)
        self.assertFalse(hud.damage_numbers.visuals)
        hud.pause.reset()
        HudPreview.update(hud, .1)
        self.assertEqual([(v.owner, v.amount) for v in hud.damage_numbers.visuals], [('A', 38)])
        hud.damage_target('A', 5)
        self.assertTrue(hud.damage_numbers.pending)
        hud.reset_training()
        self.assertFalse(hud.damage_numbers.pending)
        self.assertFalse(hud.damage_numbers.visuals)

    def place_range_target(self, offset_m, height_pixels=80):
        position_m = tuple(a + b for a, b in zip(self.app.controller.position_m, offset_m))
        ground = Vec2(*self.app.projection.project(position_m))
        self.app.sword_targets = [SwordTarget("A", ground + Vec2(0, -height_pixels), 26, position_m=position_m)]
        self.app.bind_hud_world()
        self.hud.mouse = self.app.camera.world_to_screen((ground.x, ground.y - height_pixels))

    def test_acquisition_uses_visible_body_and_zoom_instead_of_distance_or_aiming(self):
        px, py = self.hud.player_world
        half_width, _ = self.app.camera.screen_center
        for zoom in (.5, 1, 2):
            self.app.camera.zoom_animation = ScalarAnimation(zoom, zoom, 0)
            for aiming in (False, True):
                self.hud.aiming = aiming
                for beyond, expected in ((25, "A"), (27, None)):
                    self.hud.apply_target(None)
                    self.hud.auto_target.reset()
                    center = Vec2(px + half_width / zoom + beyond, py)
                    self.app.sword_targets = [SwordTarget("A", center, 26, position_m=(1e6, 1e6))]
                    self.app.bind_hud_world()
                    self.hud.update_world_view(0)
                    self.assertEqual(self.hud.selected_target_id, expected)

    def test_manual_lock_uses_current_view_while_auto_acquisition_stays_player_centered(self):
        px, py = self.hud.player_world
        half_width, _ = self.app.camera.screen_center
        self.app.camera.zoom_animation = ScalarAnimation(1, 1, 0)
        # 카메라를 오른쪽으로 치우쳐, 화면에는 보이지만 플레이어 중심 화면 밖인 적을 만든다.
        self.app.camera.position = (px + 300, py)
        near = SwordTarget("A", Vec2(px + 100, py), 26, position_m=(0, 0))
        edge = SwordTarget("B", Vec2(px + half_width + 200, py), 26, position_m=(0, 0))
        self.app.sword_targets = [near, edge]
        self.app.bind_hud_world()
        self.hud.apply_target(None)
        self.hud.auto_target.reset()
        self.hud.mouse = self.app.camera.world_to_screen((edge.center.x, edge.center.y))
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.assertNotIn("B", self.hud.visible_candidate_ids())
        self.assertEqual(self.hud.select_mouse_target(), "B")
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "B")
        # 화면 이탈로 해제한 적은 Q로도 바로 되잡지 않는다.
        self.hud.apply_target(None)
        self.hud.auto_target.reset()
        self.hud.visibility_released_ids = {"B"}
        self.assertEqual(self.hud.select_mouse_target(), "A")

    def test_manual_lock_stays_pinned_until_repeated_input_or_target_loss(self):
        px, py = self.hud.player_world
        half_width, _ = self.app.camera.screen_center
        self.app.camera.zoom_animation = ScalarAnimation(1, 1, 0)
        self.app.camera.position = (px, py)
        self.hud.distance_switch.update(enabled=True)
        near = SwordTarget("A", Vec2(px + 60, py), 26, position_m=(0, 0))
        far = SwordTarget("B", Vec2(px + half_width * .9, py), 26, position_m=(0, 0))
        self.app.sword_targets = [near, far]
        self.app.bind_hud_world()
        self.hud.apply_target(None)
        self.hud.auto_target.reset()
        on_near, on_far = (self.app.camera.world_to_screen((t.center.x, t.center.y)) for t in (near, far))
        self.hud.mouse = on_far
        self.assertEqual(self.hud.select_mouse_target(), "B")
        self.assertEqual(self.hud.manual_lock_id, "B")
        # 거리 교체와 마우스 교체 조건이 오래 이어져도 고정 표적을 유지한다.
        self.hud.mouse = on_near
        for _ in range(100):
            self.hud.update_world_view(.1)
        self.assertEqual(self.hud.selected_target_id, "B")
        self.assertEqual([v.target_id for v in self.hud.lock_motion.visuals if v.pinned], ["B"])
        # 고정 표적을 다시 고르면 선택은 둔 채 자동 록온으로 돌아간다.
        self.hud.mouse = on_far
        self.assertEqual(self.hud.select_mouse_target(), "B")
        self.assertIsNone(self.hud.manual_lock_id)
        self.assertFalse(any(v.pinned for v in self.hud.lock_motion.visuals))
        self.hud.mouse = on_near
        for _ in range(20):
            self.hud.update_world_view(.1)
        self.assertEqual(self.hud.selected_target_id, "A")
        # 고정 표적이 사망하면 고정이 풀리고 자동 선택이 이어받는다.
        self.hud.mouse = on_far
        self.hud.select_mouse_target()
        entry = self.hud.enemies["B"]
        entry["health"] = replace(entry["health"], current=0)
        self.hud.target_activity_changed("B")
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.assertIsNone(self.hud.manual_lock_id)
        # 플레이어가 화면을 벗어나 해제되거나 초기화해도 고정은 남지 않는다.
        self.hud.mouse = on_near
        self.hud.select_mouse_target()
        self.assertEqual(self.hud.manual_lock_id, "A")
        self.app.camera.position = (px + half_width * 10, py)
        self.hud.update_world_view(0)
        self.assertIsNone(self.hud.selected_target_id)
        self.assertIsNone(self.hud.manual_lock_id)
        self.hud.set_manual_lock("A")
        self.hud.reset_training()
        self.assertIsNone(self.hud.manual_lock_id)

    def test_encounter_visibility_reuses_geometry_and_rechecks_health(self):
        self.place_range_target((0, 0))
        hud = self.hud
        hud.track_encounter_geometry(True)
        visible, radar = hud._world_contacts(True)
        self.assertIn("A", visible)
        self.assertTrue(radar)
        entry = hud.enemies["A"]
        health = entry["health"]
        entry["health"] = replace(health, current=0)
        self.assertNotIn("A", hud._world_contacts(False)[0])
        self.assertNotIn("A", hud._world_contacts(True)[0])
        entry["defeat_deferred"] = True
        self.assertEqual(hud._world_contacts(True), (visible, radar))
        entry["health"] = health
        self.place_range_target((10000, 10000))
        self.assertNotIn("A", hud._world_contacts(False)[0])

    def test_visible_acquisition_and_unlimited_retention_survive_aim_release_and_reset(self):
        self.place_range_target((10, 0))
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.hud.aiming = True
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.hud.aiming = False
        self.place_range_target((0, 300))
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.place_range_target((0, 300.001))
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.place_range_target((0, 1000))
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.hud.reset_training()
        self.assertFalse(self.hud.visibility_released_ids)

    def test_release_only_when_body_fully_outside_and_ignore_camera_shake(self):
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        half_width, half_height = self.app.camera.screen_center
        self.app.camera.position = (0, 0)
        self.app.camera.zoom_animation = ScalarAnimation(1, 1, 0)
        self.app.camera.feedback_offset_pixels = (-10000, -10000)
        # 화면 네 가장자리에서 중심이 밖이어도 기체가 1px 보이면 유지한다.
        for left, top in ((-half_width - 19, 0), (half_width - 1, 0),
                          (0, -half_height - 19), (0, half_height - 1)):
            self.hud.player_world_bounds = (left, top, 20, 20)
            self.hud.update_world_view(0)
            self.assertEqual(self.hud.selected_target_id, "A")
        self.hud.player_world_bounds = (half_width, 0, 20, 20)
        self.hud.update_world_view(0)
        self.assertIsNone(self.hud.selected_target_id)
        self.assertIsNone(self.hud.auto_target.pending_id)

    def test_offscreen_released_target_does_not_repeat_acquisition_before_it_fits(self):
        self.place_range_target((10, 0))
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.place_range_target((200, 0))
        px, py = self.hud.player_world
        self.app.camera.position = (px + 4000, py)
        self.hud.update_world_view(0)
        self.assertIsNone(self.hud.selected_target_id)
        self.app.camera.position = (px, py)
        for _ in range(3):
            self.hud.update_world_view(1)
            self.assertIsNone(self.hud.selected_target_id)
        self.place_range_target((10, 0))
        self.hud.update_world_view(0)
        self.assertEqual(self.hud.selected_target_id, "A")

    def test_camera_does_not_reacquire_on_changing_pose_at_release_edge(self):
        from math import sin
        root = self.hud.player_world
        self.app.sword_targets = [SwordTarget("A", Vec2(root[0] + 2000, root[1]), 26),
                                  SwordTarget("B", Vec2(root[0] + 2010, root[1]), 26)]
        self.app.bind_hud_world()
        self.hud.auto_target.reset("A")
        self.hud.apply_target("A")
        previous, transitions, released = None, [], False
        for frame in range(900):
            self.app.bind_hud_world()
            self.hud.player_world_bounds = (root[0] - 38, root[1] - 100, 80 + 12 * sin(frame / 20), 110)
            self.hud.update_world_view(1 / 60)
            selected = self.hud.selected_target_id
            if selected != previous:
                transitions.append(selected)
                previous = selected
            before = self.app.camera.position[0]
            self.app.camera.update(root, None, 1 / 60,
                                   focus_world=(root[0] + 2000, root[1]) if selected else None)
            if selected is None:
                released = True
            if released:
                self.assertLessEqual(self.app.camera.position[0], before)
        self.assertEqual(transitions, ["A", None])

    def test_player_visibility_follows_zoom_at_the_screen_edge(self):
        px, py = self.hud.player_world
        self.app.camera.position = (px, py)
        half_width, _ = self.app.camera.screen_center
        for zoom in (.5, 1, 2):
            self.app.camera.zoom_animation = ScalarAnimation(zoom, zoom, 0)
            self.hud.player_world_bounds = (px + (half_width - 1) / zoom, py, 20, 20)
            self.assertTrue(self.hud.player_intersects_view())
            self.hud.player_world_bounds = (px + (half_width + 1) / zoom, py, 20, 20)
            self.assertFalse(self.hud.player_intersects_view())

    def prepare_screen_switch(self, second_ratio=.3):
        self.hud.distance_switch["enabled"] = True
        px, py = self.hud.player_world
        half_width, _ = self.app.camera.screen_center
        self.app.sword_targets = [SwordTarget("A", Vec2(px + .85 * half_width, py), 26),
                                  SwordTarget("B", Vec2(px + second_ratio * half_width, py), 26)]
        self.app.bind_hud_world()
        self.hud.auto_target.reset("A")
        self.hud.apply_target("A")
        self.app.mouse = self.hud.mouse = self.app.camera.world_to_screen((px + .85 * half_width, py))

    def test_far_target_switches_to_closer_after_delay_without_cursor_switching_back(self):
        self.prepare_screen_switch()
        self.hud.update_world_view(0)
        self.hud.update_world_view(.249)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.hud.update_world_view(.001)
        self.assertEqual(self.hud.selected_target_id, "B")
        for _ in range(180):
            self.hud.update_world_view(1 / 60)
            self.assertEqual(self.hud.selected_target_id, "B")

    def test_screen_switch_keeps_current_without_sufficiently_closer_candidate(self):
        self.prepare_screen_switch(.7)
        self.hud.update_world_view(0)
        self.hud.update_world_view(2)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.hud.enemies.pop("B")
        self.hud.update_world_view(2)
        self.assertEqual(self.hud.selected_target_id, "A")

    def test_q_key_pins_mouse_nearest_and_second_press_releases(self):
        import pico2d.pico2d as pico
        self.prepare_screen_switch()
        self.hud.auto_target.reset("B")
        self.hud.apply_target("B")
        self.app.pico, self.app.running = pico, True
        key = SimpleNamespace(type=pico.SDL_KEYDOWN, key=pico.SDLK_q, repeat=False)
        self.app.handle_event(key)
        self.assertTrue(self.app.running)
        self.assertEqual(self.hud.selected_target_id, "A")
        for _ in range(50):
            self.hud.update_world_view(.1)
        self.assertEqual((self.hud.selected_target_id, self.hud.manual_lock_id), ("A", "A"))
        key.repeat = True
        self.app.handle_event(key)
        self.assertEqual(self.hud.manual_lock_id, "A")
        key.repeat = False
        self.app.paused = True
        self.app.handle_event(key)
        self.assertEqual(self.hud.manual_lock_id, "A")
        self.app.paused = False
        self.app.handle_event(key)
        self.assertIsNone(self.hud.manual_lock_id)
        self.hud.update_world_view(0)
        self.hud.update_world_view(.25)
        self.assertEqual(self.hud.selected_target_id, "B")
        key.key = pico.SDLK_F10
        self.app.handle_event(key)
        self.assertFalse(self.app.running)

    def test_escape_during_pause_transition_keeps_combat_and_menu_in_sync(self):
        import pico2d.pico2d as pico

        self.app.pico = pico
        self.app.script = None
        self.hud.scene = "combat"
        self.hud.transition.request("combat")
        self.hud.transition.update(1)
        key = SimpleNamespace(type=pico.SDL_KEYDOWN, key=pico.SDLK_ESCAPE, repeat=False)
        self.app.handle_event(key)
        self.assertTrue(self.app.paused)
        self.hud.update(self.app.controller, 0, paused=self.app.paused, interpolation=False)
        self.assertTrue(self.hud.pause.opened)
        self.app.handle_event(key)
        self.assertTrue(self.app.paused)
        self.assertTrue(self.hud.pause.opened)
        self.hud.pause.update(1)
        self.app.handle_event(key)
        self.assertFalse(self.app.paused)
        self.hud.update(self.app.controller, 0, paused=self.app.paused, interpolation=False)
        self.assertFalse(self.hud.pause.opened)

    def test_overdrive_does_not_accelerate_target_switch_timer(self):
        self.hud.set_energy_charge(EnergyCharge(3.5))
        self.hud.perform("overdrive")
        self.hud.update_world_view = Mock()
        self.hud.update(self.app.controller, .1, paused=False, interpolation=False)
        self.hud.update_world_view.assert_called_once_with(.1)

    def setUp(self):
        self.app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True)
        self.hud = MovementHud(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                               ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        self.app.hud = self.hud
        position = self.app.projection.project((505, 500))
        self.target = SwordTarget("A", Vec2(position[0], position[1] - 80), 26)
        self.app.sword_targets = [self.target]
        self.app.mouse = self.app.camera.world_to_screen((self.target.center.x, self.target.center.y))
        self.app.bind_hud_world()

    def test_hud_preserves_camera_position_and_velocity_and_uses_target_projection(self):
        self.app.camera.velocity_pixels_per_second = (90, 30)
        before = self.app.camera.position
        self.hud.update_world_view(0)
        self.hud.update_world_view(1.1)
        self.assertEqual(self.app.camera.position, before)
        self.assertEqual(self.app.camera.velocity_pixels_per_second, (90, 30))
        self.assertEqual(self.hud.selected_target_id, "A")
        body = self.hud.state.target_body
        expected = self.app.camera.world_to_screen((self.target.center.x, self.target.center.y))
        self.assertEqual((body.x + body.width / 2, body.y + body.height / 2), expected)

    def test_actual_target_hit_drives_health_counters_damage_popup_and_absorption(self):
        self.hud.apply_target("A")
        before = self.hud.enemies["A"]["health"].current
        self.hud.damage_target("A")
        hud = self.hud.state.hud
        self.assertLess(hud.target.health.current, before)
        self.assertEqual(hud.combo_count, 1)
        self.assertEqual(hud.total_damage_dealt, before - hud.target.health.current)
        self.assertFalse(self.hud.damage_numbers.popups)
        self.hud.damage_numbers.update(.1)
        self.assertEqual(len(self.hud.damage_numbers.popups), 1)
        self.assertTrue(self.hud.pending_recovery)
        self.assertFalse(self.hud.particle_system.commands)
        total = hud.total_damage_dealt
        self.hud.perform("damage_player")
        self.assertEqual(self.hud.state.hud.total_damage_dealt, total)

    def test_ultimate_damage_batches_keep_live_totals_and_balanced_groups(self):
        from ferrial_drive.combat.ultimate import UltimateAttack, UltimateCast

        for single in (False, True):
            with self.subTest(single=single):
                app, hud = self.app, self.hud
                hud.reset_training()
                app.game_settings = replace(app.game_settings, damage_number_single=single)
                attack = UltimateAttack(100, 25, damage_total=2400, hit_count=18)
                timing = replace(app.ultimate.loadouts[0].timing, hit_effect_sweep_seconds=0)
                cast = UltimateCast(attack, timing, Vec2(), Vec2(1, 0))
                app.ultimate.cast = cast
                app.sword_targets = [SwordTarget(str(i), Vec2(i, 0), 20, position_m=(10, 0)) for i in range(200)]
                app.target_hits = {target.target_id: 0 for target in app.sword_targets}
                app.bind_hud_world()
                base = hud.state.hud.combo_count
                hud.hit_counter.set_value = Mock(wraps=hud.hit_counter.set_value)
                cast.elapsed_seconds = timing.impact_start_seconds
                app.apply_ultimate_hits(1)
                numbers = hud.damage_numbers
                popups = [numbers.total] if single else list(numbers.popups)
                self.assertEqual(len(numbers.visuals), 1 if single else 96)
                first = attack.damage_at(0)
                self.assertEqual(sum(p.amount for p in popups), 200 * first)
                expected_sizes = [200] if single else [2] * 88 + [3] * 8
                self.assertEqual(sorted(p.amount // first for p in popups), expected_sizes)
                if not single:
                    # 갱신 중인 필살기 묶음은 시전이 끝날 때까지 남는다.
                    numbers.update(10)
                    self.assertEqual(numbers.popups, popups)
                cast.elapsed_seconds = cast.impact_end_seconds + .001
                app.apply_ultimate_hits(17)
                current = [numbers.total] if single else numbers.popups
                self.assertEqual([id(p) for p in current], [id(p) for p in popups])
                self.assertEqual(sum(p.amount for p in popups), 200 * 2400)
                self.assertEqual(hud.state.hud.combo_count - base, 3600)
                self.assertEqual(hud.hit_counter.set_value.call_count, 2)
                self.assertEqual(set(app.target_hits.values()), {18})
                numbers.update(10)
                self.assertFalse(numbers.visuals)

    def test_unselected_hit_keeps_lock_and_pending_switch_and_damage_owner(self):
        self.hud.enemies["B"] = {**self.hud.enemies["A"], "position": (300, 200), "name": "B"}
        self.hud.apply_target("A")
        self.hud.auto_target.pending_id = "B"
        self.hud.auto_target.pending_seconds = 0.4
        selected_health = self.hud.state.hud.target.health
        before = self.hud.enemies["B"]["health"].current
        self.hud.damage_target("B", 9)
        self.assertEqual(self.hud.enemies["B"]["health"].current, before - 9)
        self.assertEqual(self.hud.selected_target_id, "A")
        self.assertEqual(self.hud.state.hud.target.health, selected_health)
        self.assertEqual(self.hud.auto_target.pending_id, "B")
        self.assertEqual(self.hud.auto_target.pending_seconds, 0.4)
        self.hud.damage_numbers.update(.1)
        self.assertEqual(self.hud.damage_numbers.popups[0].owner, "B")

    def test_hit_without_lock_does_not_acquire_target(self):
        self.hud.damage_target("A", 9)
        self.assertIsNone(self.hud.selected_target_id)
        self.assertIsNone(self.hud.state.hud.target)
        self.assertEqual(self.hud.state.hud.total_damage_dealt, 9)

    def test_recovery_and_overdrive_are_not_overwritten_by_movement_updates(self):
        self.hud.set_energy_charge(EnergyCharge(3.5))
        self.app.update_hud(0.05)
        self.assertEqual(EnergyCharge.from_state(self.hud.state).total, 3.5)
        self.hud.perform("overdrive")
        self.app.update_hud(0.05)
        self.assertTrue(self.hud.state.overdrive)
        self.assertEqual(self.app.energy_level, 3)

    def test_sword_hits_apply_energy_damage_to_health_popup_and_total(self):
        self.app.playback = Mock()
        self.app.current_energy_color = Mock(return_value="#9DDFEA")
        self.app.sword_effects = SimpleNamespace(hits=[(1, "A")], update=Mock())
        for level, damage in ((1, 60), (2, 80), (3, 100)):
            with self.subTest(level=level):
                self.hud.reset_training()
                self.app.bind_hud_world()
                self.app.set_energy_level(level)
                self.app.target_hits = {"A": 0}
                before = self.hud.enemies["A"]["health"].current
                self.app.update(1 / 60)
                self.assertEqual(before - self.hud.enemies["A"]["health"].current, damage)
                self.assertEqual(self.hud.state.hud.total_damage_dealt, damage)
                self.assertEqual(self.hud.state.hud.combo_count, 1)
                self.hud.damage_numbers.update(.1)
                self.assertEqual(self.hud.damage_numbers.popups[0].amount, damage)
                self.assertEqual(self.app.target_hits["A"], 1)

    def test_explicit_damage_clamps_to_remaining_health_without_changing_debug_damage(self):
        debug_damage = self.hud.config.data["sample_actions"]["damage_target"]
        before = self.hud.enemies["A"]["health"].current
        self.hud.damage_target("A", before + 40)
        self.assertEqual(self.hud.enemies["A"]["health"].current, 0)
        self.assertEqual(self.hud.state.hud.total_damage_dealt, before)
        self.hud.damage_numbers.update(.1)
        self.assertEqual(self.hud.damage_numbers.popups[0].amount, before)
        self.assertEqual(self.hud.config.data["sample_actions"]["damage_target"], debug_damage)
        self.hud.damage_target("A", 120)
        self.assertEqual(self.hud.state.hud.combo_count, 1)

    def test_pause_freezes_damage_and_energy_effect_times(self):
        self.hud.damage_target("A")
        self.hud.perform("overdrive")
        before = self.hud.damage_numbers.visuals
        particle_time = list(self.hud.particle_system.commands)
        self.hud.update(self.app.controller, 0.4, paused=True, interpolation=True)
        self.assertEqual(self.hud.damage_numbers.visuals, before)
        self.assertEqual(self.hud.particle_system.commands, particle_time)
        self.assertTrue(self.hud.blocking)

    def test_reset_restores_targets_and_clears_effects_without_detaching_world_camera(self):
        self.hud.damage_target("A")
        self.hud.perform("overdrive")
        self.hud.reset_training()
        self.app.bind_hud_world()
        self.hud.update_world_view(0)
        self.hud.update_world_view(1.1)
        self.assertIs(self.hud.camera, self.app.camera)
        self.assertEqual(self.hud.state.hud.combo_count, 0)
        self.assertEqual(self.hud.state.hud.total_damage_dealt, 0)
        self.assertFalse(self.hud.state.overdrive)
        self.assertFalse(self.hud.damage_numbers.popups)
        health = self.hud.enemies["A"]["health"]
        self.assertEqual(health.current, health.maximum)

    def test_debug_and_movement_keys_are_distinct_and_scene_blocks_input(self):
        import pico2d.pico2d as p
        self.app.pico = p
        self.app.handle_event(SimpleNamespace(type=p.SDL_KEYDOWN, key=p.SDLK_d, repeat=False))
        self.assertIn("d", self.app.keys)
        opened = self.hud.dialogue_motion.opened
        self.app.handle_event(SimpleNamespace(type=p.SDL_KEYDOWN, key=p.SDLK_b, repeat=False))
        self.assertEqual(self.hud.dialogue_motion.opened, not opened)
        before = self.hud.state.hud.player_health.current
        self.app.handle_event(SimpleNamespace(type=p.SDL_KEYDOWN, key=p.SDLK_F2, repeat=False))
        self.assertLess(self.hud.state.hud.player_health.current, before)
        self.hud.scene = "menu"
        before = self.hud.state.hud.player_health
        self.app.handle_event(SimpleNamespace(type=p.SDL_KEYDOWN, key=p.SDLK_F2, repeat=False))
        self.assertEqual(self.hud.state.hud.player_health, before)
        self.assertFalse(self.app.keys)

    def test_local_icon_paths_survive_training_reset_and_cover_both_loadouts(self):
        icon = ROOT / "samples/ui_unit_test_v2/icons/counter_slot.png"
        with TemporaryDirectory() as directory:
            manifest = Path(directory) / "icons.json"
            manifest.write_text(json.dumps({"version": 1,
                "slot_images": {"counter": str(icon)},
                "weapon_images": {"도검": str(icon), "PDW": str(icon)}}, ensure_ascii=False), encoding="utf-8")
            self.hud.load_icon_manifest(manifest)
            self.hud.reset_training()
        for loadout in self.hud.state.hud.loadouts:
            self.assertEqual(loadout.melee.image_path, str(icon))
            self.assertEqual(loadout.ranged.image_path, str(icon))
        self.assertEqual(self.hud.config.data["v2"]["style"]["shared_swap_slot"]["images"]["counter"], str(icon))

    def test_preview_controls_are_limited_and_not_repeated_every_frame(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "control.json"
            self.app.preview_control_path = path
            self.app.perform_hud_action = Mock()
            path.write_text(json.dumps({"action": "swap"}), encoding="utf-8")
            self.app.apply_preview_control()
            self.app.apply_preview_control()
            self.app.perform_hud_action.assert_called_once_with("swap")
            path.write_text(json.dumps({"action": "unknown_action"}), encoding="utf-8")
            self.app.apply_preview_control()
            self.app.perform_hud_action.assert_called_once()
            path.write_text("[]", encoding="utf-8")
            self.app.apply_preview_control()


if __name__ == "__main__":
    unittest.main()
