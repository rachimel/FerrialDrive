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


if __name__ == "__main__":
    unittest.main()
