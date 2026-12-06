"""레이더 상태 전환·일시정지와 줌 중 조준 좌표·복귀를 검사한다."""

from math import cos, hypot, sin, tau
from pathlib import Path
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.ui.config import UiConfig
from ferrial_drive.ui.state import RadarContact
from ferrial_drive.ui.view import UiView
from ferrial_drive.ui.movement_hud import MovementHud
from ferrial_drive.ui.radar import RadarMotion


ROOT = Path(__file__).resolve().parents[2]
UI_CONFIG = ROOT / "samples/ui_unit_test_v2/ui_config.json"


class RadarZoomTests(unittest.TestCase):
    def setUp(self):
        self.config = UiConfig(UI_CONFIG)
        self.motion = RadarMotion(self.config.data["radar"]["motion"])

    def test_state_sizes_use_enlarged_idle_radius_and_recover(self):
        radius = self.config.data["radar"]["radius_pixels"]
        self.assertEqual(radius, 360)
        for state, scale, solid in (("run", .9, 0), ("dash", .75, 1), ("boost", .7, 1), ("idle", 1, 0)):
            self.motion.update(state, .21)
            self.assertAlmostEqual(radius * self.motion.scale.value, radius * scale)
            self.assertEqual(self.motion.solid_ratio.value, solid)

    def test_transition_restarts_from_current_value_without_jump_and_is_bounded(self):
        self.motion.update("dash", .1)
        self.assertAlmostEqual(self.motion.scale.value, .875)
        self.assertAlmostEqual(self.motion.solid_ratio.value, .5)
        self.motion.update("boost", 0)
        self.assertAlmostEqual(self.motion.scale.value, .875)
        self.motion.update("boost", .1)
        self.assertGreater(self.motion.scale.value, .7)
        self.assertLess(self.motion.scale.value, .875)
        self.motion.update("idle", .3)
        self.assertEqual(self.motion.scale.value, 1)
        self.assertEqual(self.motion.solid_ratio.value, 0)

    def test_transition_duration_is_independent_of_frame_rate(self):
        for fps in (30, 60, 120):
            motion = RadarMotion(self.config.data["radar"]["motion"])
            for _ in range(fps // 10):
                motion.update("dash", 1 / fps)
            self.assertAlmostEqual(motion.scale.value, .875)

    def test_dashing_ring_and_distant_arrows_are_opaque_but_scene_fade_remains(self):
        renderer = Mock()
        view = UiView(self.config, renderer)
        contact = RadarContact(4, 0, 2600, 540)
        view.radar((contact,), .7, center=(960, 540), scale=.75, solid_ratio=1)
        self.assertAlmostEqual(renderer.ring.call_args.args[2], 360 * .75)
        self.assertEqual(renderer.ring.call_args.args[-1], .7)
        self.assertEqual(renderer.filled_triangle.call_args.args[-1], .7)
        view.radar((contact,), 1, center=(960, 540))
        self.assertEqual(renderer.ring.call_args.args[-1], .2)
        self.assertLessEqual(renderer.filled_triangle.call_args.args[-1], self.config.data["radar"]["arrow_opacity"])

    def test_pause_and_reset_preserve_motion_contract(self):
        hud = MovementHud(UI_CONFIG, ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True)
        app.controller.state = "dash"
        hud.update(app.controller, .1, paused=False, interpolation=False)
        before = hud.state.radar_scale, hud.state.radar_solid_ratio
        hud.update(app.controller, .5, paused=True, interpolation=False)
        self.assertEqual((hud.state.radar_scale, hud.state.radar_solid_ratio), before)
        hud.reset_training()
        self.assertEqual(hud.state.radar_scale, 1)
        self.assertEqual(hud.state.radar_solid_ratio, 0)

    def test_zoom_changes_screen_distance_and_keeps_mouse_world_inverse(self):
        camera = LookAheadCamera(1920, 1080)
        camera.reset((3000, 4000))
        for target in (.9, .85, 1):
            camera.update((3000, 4000), None, .21, target_zoom=target)
            point = (3200, 3900)
            screen = camera.world_to_screen(point)
            self.assertAlmostEqual(screen[0] - 960, 200 * target)
            for expected, actual in zip(point, camera.screen_to_world(screen)):
                self.assertAlmostEqual(expected, actual)
        camera.reset((3000, 4000))
        self.assertEqual(camera.zoom, 1)

    def test_zoom_retarget_has_no_position_jump_at_zero_time(self):
        camera = LookAheadCamera(1920, 1080)
        camera.update((0, 0), None, .1, target_zoom=.9)
        self.assertAlmostEqual(camera.zoom, .95)
        screen = camera.world_to_screen((400, 100))
        camera.update((0, 0), None, 0, target_zoom=.85)
        self.assertEqual(camera.world_to_screen((400, 100)), screen)
        camera.update((0, 0), None, .21, target_zoom=.85)
        self.assertEqual(camera.zoom, .85)

    def test_invalid_zoom_is_rejected(self):
        for zoom in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                LookAheadCamera(1920, 1080).update((0, 0), None, .1, target_zoom=zoom)

    def test_application_uses_configured_zoom_and_freezes_when_paused(self):
        app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True)
        zoom = app.config["camera_zoom"]
        scales, steps = zoom["scale_by_state"], int(zoom["transition_seconds"] / .1) + 1
        self.assertEqual(app.camera.zoom, scales["idle"])
        self.assertLess(scales["boost"], scales["dash"])
        self.assertLess(scales["dash"], scales["idle"])
        app.playback = Mock()
        app.controller.update = Mock()
        app.controller.state = "dash"
        app.controller.strong_dash = True
        app.keys = {"d", "left_shift"}
        app.update(.1)
        self.assertGreater(app.camera.zoom, scales["dash"])
        self.assertLess(app.camera.zoom, scales["idle"])
        for _ in range(steps):
            app.update(.1)
        self.assertEqual(app.camera.zoom, scales["dash"])
        app.controller.state = "boost"
        app.update(.1)
        before = app.camera.zoom
        app.paused = True
        app.update(.5)
        self.assertEqual(app.camera.zoom, before)
        app.paused = False
        for _ in range(steps):
            app.update(.1)
        self.assertEqual(app.camera.zoom, scales["boost"])
        app.controller.state = "idle"
        for _ in range(steps):
            app.update(.1)
        self.assertEqual(app.camera.zoom, scales["idle"])

    def test_reset_starts_at_given_zoom_without_transition(self):
        camera = LookAheadCamera(1920, 1080, zoom_transition_seconds=.45)
        camera.reset((0, 0), .85)
        self.assertEqual(camera.zoom, .85)
        camera.update((0, 0), None, .1, target_zoom=.85)
        self.assertEqual(camera.zoom, .85)
        for zoom in (0, -1, float("nan")):
            with self.assertRaises(ValueError):
                camera.reset((0, 0), zoom)


class OffscreenRadarTests(unittest.TestCase):
    def setUp(self):
        self.config = UiConfig(UI_CONFIG)
        self.settings = self.config.data["radar"]

    def arrows(self, *screen_points, center=(960, 540)):
        renderer = Mock()
        contacts = tuple(RadarContact(0, 0, x, y) for x, y in screen_points)
        UiView(self.config, renderer).radar(contacts, 1, center=center)
        return [(call.args[:3], call.args[-1]) for call in renderer.filled_triangle.call_args_list]

    def test_only_offscreen_enemies_get_arrows(self):
        self.assertEqual(self.arrows((1600, 540), (0, 0), (1920, 1080), (960, 900)), [])
        self.assertEqual(len(self.arrows((1921, 540), (960, -1))), 2)
        # 플레이어가 화면 가장자리에 있으면 링 안쪽 거리의 화면 밖 적도 표시한다.
        self.assertEqual(len(self.arrows((960, 1100), center=(960, 1000))), 1)

    def test_far_enemy_keeps_minimum_arrow_without_range_limit(self):
        (near,), (far,), (farther,) = (self.arrows((x, 540)) for x in (1921, 10000, 10 ** 7))
        self.assertGreater(near[1], far[1])
        self.assertAlmostEqual(far[1], self.settings["arrow_opacity"] * self.settings["arrow_min_opacity"])
        self.assertEqual(far, farther)

    def test_same_sector_merges_into_one_wider_arrow_at_the_nearest_enemy(self):
        def width(arrow):
            (_, left, right), _ = arrow
            return hypot(left[0] - right[0], left[1] - right[1])

        (single,) = self.arrows((2100, 545))
        (merged,) = self.arrows((3000, 546), (2100, 545), (4000, 547))
        self.assertEqual(merged[0][0], single[0][0])
        self.assertEqual(merged[1], single[1])
        self.assertGreater(width(merged), width(single))
        (full,) = self.arrows(*((2100, 545),) * 50)
        self.assertAlmostEqual(width(full), width(single) * self.settings["cluster_width_scale"])

    def test_arrow_count_is_bounded_by_sectors(self):
        points = [(960 + 5000 * cos(step / 200 * tau), 540 + 5000 * sin(step / 200 * tau))
                  for step in range(200)]
        self.assertEqual(len(self.arrows(*points)), self.settings["sector_count"])


class MinimapZoomTests(unittest.TestCase):
    def setUp(self):
        self.config = UiConfig(UI_CONFIG)
        self.motion = RadarMotion(self.config.data["radar"]["motion"])

    def test_dash_and_boost_widen_range_with_radar_transition(self):
        for state, expected in (("run", 1), ("dash", 1.333), ("boost", 1.429), ("idle", 1)):
            self.motion.update(state, .21)
            self.assertAlmostEqual(self.motion.minimap_range.value, expected)
        self.motion.update("dash", .1)
        self.assertAlmostEqual(self.motion.minimap_range.value, (1 + 1.333) / 2)

    def draw_markers(self, contacts, range_scale, player_position=(0.25, 0.5)):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from ferrial_drive.ui.hud_view import UiV2View

        renderer = MagicMock()
        view = UiV2View(self.config, renderer)
        view._panel_draw_phase = "content"
        view.minimap(SimpleNamespace(radar_contacts=contacts), 1, player_position=player_position,
                     range_scale=range_scale)
        rect = view.layout["minimap"]
        return [call.args[0] for call in renderer.rect.call_args_list], rect

    def test_zoom_out_keeps_marker_size_and_scales_offset_from_player(self):
        contact = RadarContact(.5, -.5, 0, 0)
        far = RadarContact(1.3, 0, 0, 0)
        (near_marker,), rect = self.draw_markers((contact, far), 1)
        x, y, width, height = rect
        px, py = x + .25 * width, y + .5 * height
        self.assertEqual((near_marker.width, near_marker.height), (4, 4))
        self.assertAlmostEqual(near_marker.x + 2, px + .5 * width * .43)
        self.assertAlmostEqual(near_marker.y + 2, py + .5 * height * .43)
        zoomed, _ = self.draw_markers((contact, far), 1.429)
        self.assertEqual(len(zoomed), 2)
        self.assertEqual({(m.width, m.height) for m in zoomed}, {(4, 4)})
        self.assertAlmostEqual(zoomed[0].x + 2, px + .5 / 1.429 * width * .43)
        self.assertAlmostEqual(zoomed[1].x + 2, px + 1.3 / 1.429 * width * .43)

    def test_state_rejects_range_below_one(self):
        from ferrial_drive.ui.hud_state import HudV2State

        with self.assertRaises(ValueError):
            HudV2State(hud=None, energy_ratio=0, energy_level=1, minimap_range=.9)


if __name__ == "__main__":
    unittest.main()
