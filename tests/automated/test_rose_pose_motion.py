"""로제 포즈 전환 동작의 창 없는 검사. Live2D와 모델 없이 공개 포즈 값만 사용한다."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Tools/portrait_editor'))
import rose_pose_motion as motion  # noqa: E402

CONFIG = motion.load_poses()


def new_player():
    names = {name for pose in CONFIG['poses'] for name in pose['values']}
    names |= {motion.OUTFIT_PARAM, 'ParamBreath', 'ParamRoseArm', 'ParamRoseToeVR',
              'ParamAngleX', 'ParamAngleZ', 'ParamBodyAngleX', 'ParamBodyAngleY', 'ParamBodyAngleZ',
              motion.FINGER_PARAM, motion.GRIP_PARAM,
              *motion.EYE_PARAMS}
    defaults = {name: 1.0 if name in motion.EYE_PARAMS else 0.0 for name in names}
    ranges = {name: (-10.0, 10.0) if 'Body' in name else (-45.0, 45.0) for name in names}
    return motion.PoseMotion(defaults, ranges, CONFIG)


def play(player, frames):
    return [player.step(1 / 60) for _ in range(frames)]


class RosePoseMotionTest(unittest.TestCase):
    def test_every_pose_reaches_its_target(self):
        player = new_player()
        for index in range(len(player.poses)):
            player.select(index)
            play(player, 240)
            for name, value in player.target.items():
                self.assertAlmostEqual(player.current[name], value, delta=0.05, msg=f'{index} {name}')

    def test_outfit_switches_once_without_intermediate_value(self):
        player = new_player()
        player.select(2)  # 깔보기: 한 손 허리
        values = [frame[motion.OUTFIT_PARAM] for frame in play(player, 90)]
        self.assertEqual(set(values), {0.0, 1.0})
        first = values.index(1.0)
        self.assertTrue(all(value == 1.0 for value in values[first:]))
        self.assertAlmostEqual((first + 1) / 60, motion.OUTFIT_SWAP_SEC, delta=1 / 60)

    def test_toggle_then_select_keeps_outfit_binary(self):
        player = new_player()
        play(player, 30)
        player.toggle_outfit()
        seen = [player.step(1 / 60)[motion.OUTFIT_PARAM]]
        player.select(1)  # 교체 도중 팔짱 포즈를 선택
        seen += [frame[motion.OUTFIT_PARAM] for frame in play(player, 60)]
        self.assertTrue(set(seen) <= {0.0, 1.0})
        self.assertEqual(seen[-1], 0.0)

    def test_body_angles_stay_inside_soft_limit(self):
        player = new_player()
        peak = 0.0
        for index in (1, 2, 3, 4, 5, 6, 7, 0):
            player.select(index)
            for frame in play(player, 60):
                peak = max(peak, *(abs(value) for name, value in frame.items() if 'BodyAngle' in name))
        self.assertGreater(peak, motion.SOFT_KNEE)
        self.assertLess(peak, motion.SOFT_LIMIT)

    def test_idle_does_not_change_step_result(self):
        player = new_player()
        values = player.step(1 / 60)
        before = dict(values)
        moved = player.idle(values, 1.7)
        self.assertEqual(values, before)
        self.assertNotEqual(moved['ParamBodyAngleX'], values['ParamBodyAngleX'])

    def test_every_pose_has_hand_motion(self):
        for pose in CONFIG['poses']:
            self.assertTrue(pose.get('hands'), pose['id'])

    def test_each_pose_moves_only_the_hands_it_declares(self):
        for index, pose in enumerate(CONFIG['poses']):
            player = new_player()
            player.select(index)
            frames = play(player, 420)
            for key, name in (('tap', motion.FINGER_PARAM), ('grip', motion.GRIP_PARAM)):
                values = [frame[name] for frame in frames[60:]]
                self.assertTrue(all(-0.05 <= value <= 1.0 for value in values), pose['id'])
                if key in pose.get('hands', {}):
                    self.assertGreater(max(values) - min(values), 0.3, f"{pose['id']} {key}")
                else:
                    self.assertLess(max(values), 0.1, f"{pose['id']} {key}")

    def test_sigh_taps_twice_per_cycle(self):
        player = new_player()
        sigh = next(i for i, pose in enumerate(player.poses) if pose['id'] == 'sigh')
        spec = player.hands[sigh]['tap']
        player.select(sigh)
        # 첫 묶음만 본다. 다음 묶음이 시작하기 두 프레임 전까지 재생한다
        values = [frame[motion.FINGER_PARAM] for frame in play(player, int((spec['start'] + spec['cycle']) * 60) - 2)]
        rises = sum(1 for a, b in zip(values, values[1:]) if a <= 0.0 < b)
        self.assertEqual(rises, len(spec['beats']))
        self.assertGreater(max(values), 0.9)

    def test_grip_has_no_jumps_even_when_poses_change_mid_motion(self):
        player = new_player()
        values = []
        # 쥐는 도중, 버티는 도중에도 다른 포즈로 바꾼다
        for index, frames in ((5, 90), (3, 70), (0, 200), (1, 175), (2, 40), (7, 130), (5, 55), (0, 300)):
            player.select(index)
            values += [frame[motion.GRIP_PARAM] for frame in play(player, frames)]
        self.assertLess(max(abs(b - a) for a, b in zip(values, values[1:])), 0.2)

    def test_finger_does_not_jump_up_when_poses_change_mid_tap(self):
        player = new_player()
        values = []
        for index, frames in ((5, 50), (3, 40), (7, 66), (0, 60)):
            player.select(index)
            values += [frame[motion.FINGER_PARAM] for frame in play(player, frames)]
        # 내려치기는 빠르게 하되, 드는 쪽은 한 프레임에 튀지 않는다
        self.assertLess(max(b - a for a, b in zip(values, values[1:])), 0.35)

    def test_transition_reaches_every_pose_and_stays(self):
        player = new_player()
        for index in range(len(player.poses)):
            player.select(index)
            play(player, 60)
            for name, value in player.target.items():
                self.assertAlmostEqual(player.current[name], value, delta=1e-6, msg=f'{index} {name}')

    def test_transition_does_not_overshoot_or_swing_back(self):
        for name in ('ParamAngleZ', 'ParamAngleX', 'ParamBodyAngleZ'):
            player = new_player()
            player.select(1)
            values = [frame[name] for frame in play(player, 60)]
            self.assertTrue(all(b >= a - 1e-6 for a, b in zip(values, values[1:])), name)
            self.assertLessEqual(max(values), player.target[name] + 1e-6, name)

    def test_transition_has_no_jump_when_interrupted(self):
        player = new_player()
        values = []
        for index, frames in ((1, 12), (2, 9), (0, 15), (1, 60)):
            player.select(index)
            values += [frame['ParamAngleZ'] for frame in play(player, frames)]
        steps = [b - a for a, b in zip(values, values[1:])]
        # 한 프레임의 속도 변화가 작아야 방향 전환이 끊겨 보이지 않는다
        self.assertLess(max(abs(b - a) for a, b in zip(steps, steps[1:])), 1.5)

    def test_transition_swap_dips_once_and_returns(self):
        player = new_player()
        player.toggle_outfit()
        values = [frame['ParamBodyAngleY'] for frame in play(player, 60)]
        self.assertLess(max(abs(b - a) for a, b in zip([0.0, *values], values)), 1.0)  # 첫 프레임부터 튀지 않는다
        self.assertLess(min(values), -2.0)
        self.assertLessEqual(max(values), 1e-6)
        self.assertAlmostEqual(values[-1], 0.0, delta=1e-6)

    def test_unknown_hand_setting_is_rejected(self):
        with self.assertRaises(ValueError):
            motion.gesture_spec(motion.GRIP_DEFAULTS, {'speed': 1.0})

    def test_invalid_pose_value_is_rejected(self):
        with self.assertRaises(ValueError):
            motion.PoseMotion({}, {}, CONFIG)


if __name__ == '__main__':
    unittest.main()
