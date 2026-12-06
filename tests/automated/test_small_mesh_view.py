"""소형 적 3D 메시 뷰의 재생 규칙·역할·방향·전환·피격 행 검사. GPU와 게임 에셋 없이 실행한다."""

import json
from math import atan2, isclose, pi
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from ferrial_drive.combat.enemy_encounter import EnemyProfile
from ferrial_drive.combat.small_mesh_view import (DEFAULT_ATTACK_CLIPS, SmallMeshView, load_death_types,
                                                  load_walk_types, model_yaw, role_of)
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
    instance.death_default, instance.death_clips = "death", {}
    instance.death_styles = {}
    instance.walk_default, instance.walk_clips, instance.walk_strides = "walk", {}, {}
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

    def test_death_clip_follows_kill_style(self):
        v = view()
        # 사망 유형 클립을 표에 덧붙인다. 강타 사망만 길게 둬 유지 시간이 가장 긴 클립을 따르는지 본다.
        v.batch.clip_index.update(death_gun=20, death_heavy=21)
        v.batch.clip_seconds.update(death_gun=1., death_heavy=1.5)
        v.death_clips = {"cut": "death", "blast": "death_gun", "heavy": "death_heavy"}
        self.assertAlmostEqual(v.death_seconds, 1.5)
        v.begin_frame(0., None, {"e1": "blast", "e2": "heavy", "e3": "delayed"})
        clip, seconds, _ = v.playback(enemy(alive=False, death_remaining_seconds=1.))
        self.assertEqual((clip, seconds), ("death_gun", .5))
        clip, seconds, _ = v.playback(enemy(alive=False, enemy_id="e2", death_remaining_seconds=0.))
        self.assertEqual((clip, seconds), ("death_heavy", 1.5))
        # 짧은 클립은 끝 자세에서 멈춘다.
        self.assertEqual(v.playback(enemy(alive=False, death_remaining_seconds=0.))[:2], ("death_gun", 1.))
        # 대응표에 없는 유형과 유형을 모르는 기체는 기본 클립이다.
        self.assertEqual(v.playback(enemy(alive=False, enemy_id="e3", death_remaining_seconds=1.))[0], "death")
        self.assertEqual(v.playback(enemy(alive=False, enemy_id="e9", death_remaining_seconds=1.))[0], "death")

    def test_load_death_types(self):
        self.assertEqual(load_death_types(None), ("death", {}))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "death_types.json"
            self.assertEqual(load_death_types(path), ("death", {}))
            path.write_text(json.dumps({"default_clip": "death", "kill_styles": {"blast": "death_gun"}}),
                            encoding="utf-8")
            self.assertEqual(load_death_types(path), ("death", {"blast": "death_gun"}))
            path.write_text(json.dumps({"kill_styles": {"blast": 3}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_death_types(path)

    def test_walk_clip_follows_role_and_stride(self):
        v = view()
        v.batch.clip_index.update(walk_guardian=30, walk_ranged=31)
        v.batch.clip_seconds.update(walk_guardian=2., walk_ranged=2.)
        v.walk_clips = {"guardian": "walk_guardian", "ranged": "walk_ranged"}
        v.walk_strides = {"walk": 18., "walk_guardian": 36.}  # 가디언 보폭이 기본의 두 배
        step = SimpleNamespace(x=1., y=0.)
        clip, seconds, _ = v.playback(enemy(profile=profile(role="guardian"), locomotion_step_m=step, locomotion_m=9.))
        self.assertEqual((clip, seconds), ("walk_guardian", .5))  # 9m ÷ 36m × 2초
        clip, seconds, _ = v.playback(enemy(profile=profile(role="ranged"), locomotion_step_m=step, locomotion_m=9.))
        self.assertEqual((clip, seconds), ("walk_ranged", 1.))  # 보폭 없는 클립은 stride_m
        # 같은 시간에 두 배 빨리 움직이면 위상도 두 배 나아간다(속도 비례).
        _, faster, _ = v.playback(enemy(profile=profile(role="ranged"), locomotion_step_m=step, locomotion_m=18.))
        self.assertAlmostEqual(faster, 2 * seconds)
        self.assertEqual(v.playback(enemy(profile=profile(role="buffer"), locomotion_step_m=step,
                                          locomotion_m=9.))[0], "walk")

    def test_load_walk_types(self):
        self.assertEqual(load_walk_types(None), ("walk", {}, {}))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "walk_types.json"
            path.write_text(json.dumps({"default_clip": "walk", "roles": {"guardian": "walk_guardian"},
                                        "stride_model_m": {"walk": 1.5, "walk_guardian": 1.5}}), encoding="utf-8")
            self.assertEqual(load_walk_types(path), ("walk", {"guardian": "walk_guardian"},
                                                     {"walk": 1.5, "walk_guardian": 1.5}))
            path.write_text(json.dumps({"stride_model_m": {"walk": 0}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_walk_types(path)


if __name__ == "__main__":
    unittest.main()
