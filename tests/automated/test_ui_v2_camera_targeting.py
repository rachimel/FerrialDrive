"""월드/화면 변환·시선 카메라·최근접 자동 선택의 대기 경계를 검사한다."""

import unittest
from math import hypot

from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.mouse_targeting import MouseAutoTargeting
from ferrial_drive.combat.targeting import TargetCandidate


class CameraTargetingTests(unittest.TestCase):
    def test_visibility_limits_new_targets_while_the_active_target_is_retained(self):
        targeting = MouseAutoTargeting()
        a, b = TargetCandidate("a", (250, 0)), TargetCandidate("b", (280, 0))
        self.assertIsNone(targeting.update((a, b), (250, 0), 0, acquisition_ids=set()))
        self.assertEqual(targeting.update((a, b), (250, 0), 0, acquisition_ids={"a"}), "a")
        self.assertEqual(targeting.update((a, b), (280, 0), 2, acquisition_ids=set()), "a")
        self.assertIsNone(targeting.pending_id)
        targeting.update((a, b), (280, 0), 0, acquisition_ids={"b"})
        self.assertEqual(targeting.update((a, b), (280, 0), 0.99, acquisition_ids={"b"}), "a")
        self.assertEqual(targeting.update((a, b), (280, 0), 0.01, acquisition_ids={"b"}), "b")

    def test_visible_ids_match_selector_state_across_retention_ties_and_target_loss(self):
        generic, indexed = MouseAutoTargeting(), MouseAutoTargeting()
        enemies = {"a": {"position": (-1, 0)}, "b": {"position": (1, 0)}}
        for visible, retained, preferred, dt in (
                ({"a", "b"}, False, None, 0), ({"b"}, True, "b", 0),
                ({"b"}, True, "b", 1), (set(), True, "b", 0),
                ({"a"}, False, "b", .25), (set(), False, None, 0)):
            keys = visible | ({generic.selected_id} if retained else set())
            generic.update_positions(((key, enemies[key]["position"]) for key in keys),
                                     (0, 0), dt, acquisition_ids=visible, preferred_id=preferred)
            indexed.update_visible(lambda key: enemies[key]["position"], visible, retained, (0, 0), dt, preferred, None)
            self.assertEqual(vars(generic), vars(indexed))

    def test_camera_velocity_tracks_displacement_and_clears_on_reset_or_zero_time(self):
        camera = LookAheadCamera(1920, 1080)
        camera.reset((640, 360))
        camera.update((640, 360), (1500, 540), 0.02)
        self.assertAlmostEqual(camera.velocity_pixels_per_second[0], (camera.position[0] - 640) / 0.02)
        self.assertEqual(camera.velocity_pixels_per_second[1], 0)
        camera.update((640, 360), (1500, 540), 0)
        self.assertEqual(camera.velocity_pixels_per_second, (0, 0))
        camera.reset((640, 360))
        self.assertEqual(camera.velocity_pixels_per_second, (0, 0))

    def test_camera_deadzone_direction_limit_and_inverse_transform(self):
        camera = LookAheadCamera(1280, 720)
        player = (1000, 2000)
        camera.reset(player)
        camera.update(player, (720, 360), 1)
        self.assertEqual(camera.position, player)
        camera.update(player, (0, 0), 3)
        self.assertLess(camera.position[0], player[0])
        self.assertLess(camera.position[1], player[1])
        self.assertLessEqual(hypot(*(a - b for a, b in zip(camera.position, player))), 120)
        point = (725, 1830)
        restored = camera.screen_to_world(camera.world_to_screen(point))
        for a, b in zip(point, restored):
            self.assertAlmostEqual(a, b)
        screen_player = camera.world_to_screen(player)
        self.assertGreater(screen_player[0], 640)
        self.assertGreater(screen_player[1], 360)

    def test_camera_smoothing_matches_split_updates_and_returns_without_mouse(self):
        a, b = LookAheadCamera(1280, 720), LookAheadCamera(1280, 720)
        for camera in (a, b):
            camera.reset((640, 360))
        a.update((640, 360), (1000, 360), 1)
        for _ in range(60):
            b.update((640, 360), (1000, 360), 1 / 60)
        self.assertAlmostEqual(a.position[0], b.position[0])
        a.update((640, 360), None, 3)
        self.assertAlmostEqual(a.position[0], 640, places=5)

    def test_new_closest_enemy_waits_a_full_second_from_first_observation(self):
        targeting = MouseAutoTargeting()
        targeting.reset("a")
        a = TargetCandidate("a", (100, 0))
        b = TargetCandidate("b", (200, 0))
        self.assertEqual(targeting.update((a, b), (200, 0), 5, acquisition_ids={"a", "b"}), "a")
        self.assertEqual(targeting.pending_seconds, 0)
        self.assertEqual(targeting.update((a, b), (200, 0), 0.99, acquisition_ids={"a", "b"}), "a")
        self.assertEqual(targeting.update((a, b), (200, 0), 0.01, acquisition_ids={"a", "b"}), "b")

    def test_changing_best_candidate_restarts_margin_and_invalid_current_clears(self):
        targeting = MouseAutoTargeting()
        targeting.reset("a")
        entries = (TargetCandidate("a", (100, 0)), TargetCandidate("b", (200, 0)))
        targeting.update(entries, (200, 0), 0, acquisition_ids={"a", "b"})
        targeting.update(entries, (200, 0), 0.8, acquisition_ids={"a", "b"})
        targeting.update(entries, (100, 0), 0.1, acquisition_ids={"a", "b"})
        self.assertIsNone(targeting.pending_id)
        targeting.update(entries, (200, 0), 0.8, acquisition_ids={"a", "b"})
        self.assertEqual(targeting.pending_seconds, 0)
        self.assertEqual(targeting.update(entries[1:], (200, 0), 0.2, acquisition_ids={"a", "b"}), "b")
        self.assertIsNone(targeting.pending_id)
        self.assertIsNone(targeting.update((), (200, 0), 0, acquisition_ids={"a", "b"}))

    def test_locked_camera_centers_midpoint_independent_of_cursor_and_frame_rate(self):
        cameras = []
        for fps in (30, 60, 144):
            camera = LookAheadCamera(1280, 720)
            camera.reset((0, 0))
            for _ in range(fps):
                camera.update((0, 0), (-1000, 1000), 1 / fps, focus_world=(400, 200))
            cameras.append(camera)
        for camera in cameras[1:]:
            for a, b in zip(camera.position, cameras[0].position):
                self.assertAlmostEqual(a, b)
        camera = cameras[0]
        camera.update((0, 0), None, 3, focus_world=(400, 200))
        self.assertAlmostEqual(camera.position[0], 200, places=5)
        self.assertAlmostEqual(camera.position[1], 100, places=5)
        a, b = camera.world_to_screen((0, 0)), camera.world_to_screen((400, 200))
        self.assertAlmostEqual((a[0] + b[0]) / 2, camera.screen_center[0], places=5)
        camera.update((0, 0), None, 3)
        self.assertAlmostEqual(camera.position[0], 0, places=5)

    def test_auto_selection_depends_on_mouse_position_not_just_angle(self):
        targeting = MouseAutoTargeting(switch_margin_seconds=0)
        entries = (TargetCandidate("near", (100, 0)), TargetCandidate("far", (300, 0)))
        self.assertEqual(targeting.update(entries, (110, 0), 0, acquisition_ids={"near", "far"}), "near")
        self.assertEqual(targeting.update(entries, (290, 0), 0, acquisition_ids={"near", "far"}), "far")


if __name__ == "__main__":
    unittest.main()
