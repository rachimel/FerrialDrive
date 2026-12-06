"""소형 적 3D 메시 뷰의 재생 규칙·역할·방향·전환·피격 행 검사. GPU와 게임 에셋 없이 실행한다."""

from math import atan2, isclose, pi
from types import SimpleNamespace
import unittest

from ferrial_drive.combat.enemy_encounter import EnemyProfile
from ferrial_drive.combat.small_mesh_view import DEFAULT_ATTACK_CLIPS, SmallMeshView, model_yaw, role_of
from ferrial_drive.rendering.small_enemy_mesh import CLIPS, ROLES, ROW_FLOATS


def profile(**changes):
    values = dict(name="소형", kind="small", health=100, radius_m=1.5, height_pixels=24, hit_radius_pixels=24,
                  speed_mps=48, melee_reach_m=9, melee_damage=10, preferred_range_m=1, fire_range_m=2, shot_damage=1,
                  projectile_speed_mps=70, projectile_range_m=100, windup_seconds=.4, active_seconds=.2,
                  recovery_seconds=.5, color="#FFFFFF")
    values.update(changes)
    return EnemyProfile(**values)


def enemy(**changes):
    values = dict(alive=True, phase="move", facing=SimpleNamespace(x=1., y=0.),
                  locomotion_step_m=SimpleNamespace(x=0., y=0.), locomotion_m=0., death_remaining_seconds=0.,
                  enemy_id="e1", eid=1, break_duration_seconds=3., remaining_seconds=0.,
                  knockback_remaining_seconds=0., knockback_duration_seconds=.3, attack_kind="melee",
                  profile=profile())
    values.update(changes)
    return SimpleNamespace(**values)


def view():
    """GL 배치 없이 재생 규칙만 쓰는 뷰. 클립 길이는 절차 초안과 같다."""
    instance = SmallMeshView.__new__(SmallMeshView)
    names = [name for name, _, _ in CLIPS]
    instance.batch = SimpleNamespace(clip_index={name: index for index, name in enumerate(names)},
                                     clip_seconds={name: seconds for name, seconds, _ in CLIPS})
    instance.display_scale, instance.stride_m, instance.transition_seconds = .5, 18., .08
    instance.attack_clips = DEFAULT_ATTACK_CLIPS
    instance.held_enemy_id = None
    instance.elapsed_seconds = 0.
    instance.states = {}
    instance.hit_reactions = None
    instance.jolt_pixels = 1.
    return instance


class SmallMeshViewTest(unittest.TestCase):
    def test_role_from_profile_or_attacks(self):
        self.assertEqual(role_of(profile(role="guardian")), "guardian")
        self.assertEqual(role_of(profile()), "assault")
        self.assertEqual(role_of(profile(attacks=("melee", "ranged"))), "ranged")

    def test_yaw_turns_screen_down_into_model_south(self):
        # 교전 +y는 화면 아래, 모델 +y는 북쪽(화면 위)이다.
        self.assertAlmostEqual(model_yaw(0, 1), -pi / 2)
        self.assertAlmostEqual(model_yaw(1, 0), 0)

    def test_state_to_clip(self):
        v = view()
        self.assertEqual(v.playback(enemy(alive=False, death_remaining_seconds=.25))[:2], ("death", .75))
        clip, seconds, _ = v.playback(enemy(phase="break", remaining_seconds=2.))
        self.assertEqual(clip, "break")
        self.assertAlmostEqual(seconds, 1.)
        clip, seconds, _ = v.playback(enemy(knockback_remaining_seconds=.15))
        self.assertEqual(clip, "hit")
        self.assertAlmostEqual(seconds, .2)
        for phase, clip in (("windup", "windup"), ("active", "attack"), ("recovery", "recovery")):
            self.assertEqual(v.playback(enemy(phase=phase, remaining_seconds=.1))[0], clip)
        self.assertEqual(v.playback(enemy(phase="active", attack_kind="ranged", remaining_seconds=.1))[0], "fire")

    def test_walk_phase_and_backwards(self):
        v = view()
        forward = enemy(locomotion_step_m=SimpleNamespace(x=0., y=1.), locomotion_m=9.)
        clip, seconds, yaw = v.playback(forward)
        self.assertEqual(clip, "walk")
        self.assertAlmostEqual(seconds, .5)
        self.assertAlmostEqual(yaw, -pi / 2)  # 이동 방향(화면 아래)을 본다
        backwards = enemy(locomotion_step_m=SimpleNamespace(x=-1., y=0.), locomotion_m=9.)
        clip, seconds, yaw = v.playback(backwards)
        self.assertAlmostEqual(seconds, -.5)
        self.assertAlmostEqual(yaw, 0)  # 뒷걸음은 바라보는 방향을 유지한다

    def test_transition_blends_previous_clip(self):
        v = view()
        v.elapsed_seconds = 1.
        self.assertEqual(v._transition(1, "walk", .3), ("walk", .3, 1.))
        v.elapsed_seconds = 1.5
        self.assertEqual(v._transition(1, "walk", .8), ("walk", .8, 1.))
        v.elapsed_seconds = 1.54
        previous, seconds, weight = v._transition(1, "windup", .0)
        self.assertEqual((previous, seconds, weight), ("walk", .8, 0.))
        v.elapsed_seconds = 1.58
        previous, _, weight = v._transition(1, "windup", .04)
        self.assertEqual(previous, "walk")
        self.assertTrue(isclose(weight, .5))
        v.elapsed_seconds = 1.7
        self.assertEqual(v._transition(1, "windup", .16)[2], 1.)

    def test_hit_tilt_follows_bullet_on_ground(self):
        v = view()
        reaction = SimpleNamespace(direction=SimpleNamespace(x=0., y=-1.))
        reactions = SimpleNamespace(reactions={"e1": reaction}, style={"jolt_pixels": 10.},
                                    offset=lambda r: SimpleNamespace(x=0., y=-5.), flash_level=lambda r: .7)
        v.begin_frame(0., reactions)
        angle, amount, flash = v._hit(enemy())
        # 화면 위로 진행한 탄 → 모델 북쪽(+y)으로 기운다.
        self.assertAlmostEqual(angle, atan2(1, 0))
        self.assertAlmostEqual(amount, .5)
        self.assertAlmostEqual(flash, .7)
        reactions.offset = lambda r: SimpleNamespace(x=0., y=5.)  # 되돌아오는 진동은 반대쪽
        self.assertAlmostEqual(v._hit(enemy())[0], atan2(1, 0) + pi)

    def test_rows_sorted_by_role_with_counts(self):
        v = view()
        placed = [(100., 10., enemy(eid=1, profile=profile(role="buffer"))),
                  (90., 20., enemy(eid=2, enemy_id="e2")),
                  (80., 30., enemy(eid=3, enemy_id="e3", profile=profile(role="ranged")))]
        rows = v.rows(placed, zoom=2.)
        self.assertEqual(rows.shape, (3, ROW_FLOATS))
        self.assertEqual(v.counts, (1, 1, 0, 1))
        self.assertEqual(rows[:, 9].tolist(), [ROLES.index("assault"), ROLES.index("ranged"), ROLES.index("buffer")])
        self.assertEqual(rows[0, 3], 1.)  # display_scale × zoom


if __name__ == "__main__":
    unittest.main()
