"""실시간 FK 앵커가 구운 부착점과 같은 공간·회전 규칙을 따르는지 검사한다. 로컬 게임 데이터가 필요하다."""

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "data/runtime/player_mesh/r01/catalog.json"
GAMEPLAY = ROOT / "data/runtime/player_mesh/gameplay_r02"
# 키 시각의 구운 점과 FK 점은 수치 오차 수준이어야 한다. 키 사이는 Unreal 곡선과 glTF 선형 보간 차이가 있다.
KEY_TOLERANCE_CM = 1.0


@unittest.skipUnless(CATALOG.exists() and (GAMEPLAY / "bone_anchors.json").exists(), "로컬 플레이어 메시 데이터 없음")
class LivePoseAttachmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ferrial_drive.combat.player_pose import LivePoseAttachments, PlayerPoseSampler
        from ferrial_drive.combat.upper_lower import PoseAttachments, UpperLowerCatalog

        catalog = UpperLowerCatalog.load(GAMEPLAY / "attachments.json")
        cls.sampler = PlayerPoseSampler(CATALOG, GAMEPLAY / "bone_anchors.json")
        held = lambda motion: ("weapon_sword",) if motion.startswith("combo_") else ()
        cls.live = LivePoseAttachments(catalog, cls.sampler, held, smooth=True)
        cls.baked = PoseAttachments(catalog, smooth=True)

    def key_times(self, motion):
        times = self.sampler.motion(motion).times
        return [float(t) for t in times[::3]]

    def compare(self, motion, labels, angles):
        for attachments in (self.live, self.baked):
            attachments.begin_frame(angles, angles, (), 0)
        worst = 0.0
        for seconds in self.key_times(motion):
            for label in labels:
                live = self.live.point(motion, seconds, label)
                baked = self.baked.point(motion, seconds, label)
                worst = max(worst, max(abs(a - b) for a, b in zip(live, baked)))
        return worst

    def test_blade_follows_upper_yaw_like_baked_points(self):
        for motion in ("combo_01", "combo_02", "combo_03", "combo_04"):
            for angles in ((0.0, 0.0), (30.0, -60.0), (135.0, 90.0)):
                with self.subTest(motion=motion, angles=angles):
                    self.assertLess(self.compare(motion, ("blade_root", "blade_tip"), angles), KEY_TOLERANCE_CM)

    def test_ground_anchors_follow_lower_yaw_like_baked_points(self):
        labels = ("sole_l", "sole_r", "calf_nozzle_l", "calf_nozzle_r")
        for motion in ("dash_loop", "boost_loop", "idle_loop"):
            for angles in ((0.0, 0.0), (-45.0, 120.0)):
                with self.subTest(motion=motion, angles=angles):
                    self.assertLess(self.compare(motion, labels, angles), KEY_TOLERANCE_CM)

    def test_unknown_label_falls_back_to_baked_points(self):
        self.live.begin_frame((0.0, 0.0), (0.0, 0.0), (), 0)
        spec = self.live.tracks["idle_loop"]
        extra = next((label for label in spec["samples"][0]["points"] if label not in self.sampler.anchors), None)
        if extra is None:
            self.skipTest("모든 부착점이 실시간 앵커로 덮인다.")
        self.assertEqual(self.live.point("idle_loop", 0.1, extra), self.baked.point("idle_loop", 0.1, extra))

    def test_repeated_pose_request_reuses_matrices(self):
        first = self.sampler.matrices("combo_01", 0.1, False, 10.0, 0.0, upper_held=("weapon_sword",))
        second = self.sampler.matrices("combo_01", 0.1, False, 10.0, 0.0, upper_held=("weapon_sword",))
        self.assertIs(first, second)


SETTINGS = ROOT / "samples/sword_movement/pose_dynamics.json"


@unittest.skipUnless(CATALOG.exists() and (GAMEPLAY / "bone_anchors.json").exists(), "로컬 플레이어 메시 데이터 없음")
class PoseBlendDynamicsTests(unittest.TestCase):
    FRAME = 1 / 60

    def setUp(self):
        import json
        import numpy as np
        from ferrial_drive.combat.player_pose import PlayerPoseSampler

        self.np = np
        self.sampler = PlayerPoseSampler(CATALOG, GAMEPLAY / "bone_anchors.json")
        self.sampler.configure(json.loads(SETTINGS.read_text(encoding="utf-8")))
        self.plain = PlayerPoseSampler(CATALOG, GAMEPLAY / "bone_anchors.json")

    def pose(self, sampler, name, seconds=0.1, held=(), display=False):
        return sampler.matrices(name, seconds, False, 0.0, 0.0, upper_held=held, display=display)

    def joint(self, matrices, bone):
        return matrices[self.sampler.skeleton.indices[bone], :3, 3]

    def test_resting_dynamics_match_plain_fk(self):
        self.sampler.observe("idle_loop", self.FRAME, (0, 0), 0)
        self.np.testing.assert_allclose(self.pose(self.sampler, "idle_loop"), self.pose(self.plain, "idle_loop"),
                                        atol=1e-5)

    def test_motion_change_blends_then_settles(self):
        self.sampler.observe("idle_loop", self.FRAME, (0, 0), 0)
        self.pose(self.sampler, "idle_loop", display=True)
        self.sampler.observe("dash_loop", self.FRAME, (0, 0), 0)
        start = self.pose(self.sampler, "dash_loop")
        target = self.pose(self.plain, "dash_loop")
        source = self.pose(self.plain, "idle_loop")
        head = lambda m: self.joint(m, "head")
        self.assertGreater(self.np.linalg.norm(head(start) - head(target)), 1e-3)
        self.assertLess(self.np.linalg.norm(head(start) - head(source)),
                        self.np.linalg.norm(head(target) - head(source)))
        for _ in range(30):
            self.sampler.observe("dash_loop", self.FRAME, (0, 0), 0)
        self.np.testing.assert_allclose(self.pose(self.sampler, "dash_loop"), target, atol=1e-5)

    def test_forward_acceleration_leans_upper_body_and_keeps_feet(self):
        held = ("weapon_gun",)
        for step in range(12):
            self.sampler.observe("gun_aim_hold", self.FRAME, (step * 8.0, 0), 0)
        leaned = self.pose(self.sampler, "gun_aim_hold", held=held)
        plain = self.pose(self.plain, "gun_aim_hold", held=held)
        self.assertGreater(self.joint(leaned, "head")[0], self.joint(plain, "head")[0] + 0.05)
        for bone in ("foot_l", "foot_r", "pelvis"):
            self.np.testing.assert_allclose(self.joint(leaned, bone), self.joint(plain, bone), atol=1e-5)
        grip = lambda m: self.np.linalg.norm(self.joint(m, "weapon_gun") - self.joint(m, "hand_r"))
        self.assertAlmostEqual(grip(leaned), grip(plain), places=4)

    def test_fire_kick_returns_to_rest(self):
        self.sampler.observe("gun_aim_hold", self.FRAME, (0, 0), 0, events=("shotgun_fire",))
        for _ in range(3):
            self.sampler.observe("gun_aim_hold", self.FRAME, (0, 0), 0)
        kicked = self.pose(self.sampler, "gun_aim_hold", held=("weapon_gun",))
        plain = self.pose(self.plain, "gun_aim_hold", held=("weapon_gun",))
        self.assertLess(self.joint(kicked, "head")[0], self.joint(plain, "head")[0] - 0.02)
        for _ in range(180):
            self.sampler.observe("gun_aim_hold", self.FRAME, (0, 0), 0)
        self.np.testing.assert_allclose(self.pose(self.sampler, "gun_aim_hold", held=("weapon_gun",)), plain,
                                        atol=1e-3)

    def test_attachment_offset_moves_rigidly_with_chest(self):
        for step in range(12):
            self.sampler.observe("idle_loop", self.FRAME, (step * 8.0, 0), 30.0)
        leaned = self.pose(self.sampler, "idle_loop")
        offset = self.sampler.attachment_offset
        self.assertIsNotNone(offset)
        chest = self.sampler.skeleton.indices["chest"]
        plain = self.plain.matrices("idle_loop", 0.1, False, 0.0, 0.0)
        self.np.testing.assert_allclose(offset @ plain[chest], leaned[chest], atol=1e-4)

    def test_preview_matches_the_pose_drawn_later_and_keeps_state(self):
        held = ("weapon_gun",)
        events = ("gun_fire",)
        for step in range(4):
            self.sampler.observe("gun_aim_hold", self.FRAME, (step * 8.0, 0), 0)
            self.pose(self.sampler, "gun_aim_hold", held=held, display=True)
        before = self.pose(self.sampler, "gun_aim_hold", held=held).copy()
        offset = self.sampler.attachment_offset.copy()
        early = self.sampler.preview("gun_aim_fire", 0.01, False, 0.0, 0.0, delta_seconds=self.FRAME,
                                     velocity_mps=(32.0, 0), observed_yaw_degrees=0, events=events,
                                     upper_held=held).copy()
        self.np.testing.assert_array_equal(self.pose(self.sampler, "gun_aim_hold", held=held), before)
        self.np.testing.assert_array_equal(self.sampler.attachment_offset, offset)
        self.sampler.observe("gun_aim_fire", self.FRAME, (32.0, 0), 0, events)
        drawn = self.pose(self.sampler, "gun_aim_fire", 0.01, held=held, display=True)
        self.np.testing.assert_allclose(early, drawn, atol=1e-6)

    def test_teleport_is_not_read_as_acceleration(self):
        self.sampler.observe("idle_loop", self.FRAME, (0, 0), 0)
        self.sampler.observe("idle_loop", self.FRAME, (5000, 0), 0)
        self.assertEqual(self.sampler.dynamics.rotations(), {})


if __name__ == "__main__":
    unittest.main()
