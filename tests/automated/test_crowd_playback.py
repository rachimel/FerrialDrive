"""C++ 재생 자세 계산이 EnemySprite.playback과 적마다 정확히 같은지 검사한다."""

from math import cos, pi, sin
import os
from random import Random
from types import SimpleNamespace
import unittest

import numpy as np

from ferrial_drive.combat.enemy_sprites import EnemySprite
from ferrial_drive.combat.enemy_storage import PHASES, EnemyActors, EncounterEnemy
from ferrial_drive.combat.entity_storage import EntityRegistry
from ferrial_drive.combat.geometry import Vec2


def make_sprite(stride_m, *, ranged_motion, break_action):
    counts = {"move": 13, "attack": 24, "shoot": 30, "hit": 5, "break": 7, "broken_hold": 19}
    attack_motions = {"ranged": {"motion": "shoot", "attack_frames": (11, 17)}} if ranged_motion else {}
    return EnemySprite(resource=None, scale=1.0, stride_m=stride_m, attack_frames=(7, 13), muzzle_offsets={},
                       part_counts=counts, attack_motions=attack_motions, break_action_motion=break_action)


PROFILES = (SimpleNamespace(kind="small", radius_m=1.5, speed_mps=38, melee_reach_m=7, fire_range_m=80,
                            preferred_range_m=25, windup_seconds=.32, active_seconds=.14, recovery_seconds=.65),
            SimpleNamespace(kind="medium", radius_m=2.8, speed_mps=20, melee_reach_m=7, fire_range_m=95,
                            preferred_range_m=36, windup_seconds=.5, active_seconds=.1, recovery_seconds=.8),
            SimpleNamespace(kind="humanoid", radius_m=2.5, speed_mps=32, melee_reach_m=11, fire_range_m=85,
                            preferred_range_m=23, windup_seconds=.3, active_seconds=.18, recovery_seconds=.5,
                            melee_windup_seconds=.8, cue_lead_seconds=.45, strike_seconds=.12,
                            windup_hold_fraction=.6))


def vector(rng):
    choice = rng.randrange(4)
    if choice == 0:
        return Vec2()
    if choice == 1:  # 8방향 경계와 그 주변
        angle = (rng.randrange(16) + .5 * rng.randrange(2)) * pi / 8 + rng.choice((-1e-12, 0, 1e-12))
        return Vec2(cos(angle), sin(angle))
    if choice == 2:
        return Vec2(rng.choice((-1, 0, 1)), rng.choice((-1, 0, 1)))
    return Vec2(rng.uniform(-3, 3), rng.uniform(-3, 3))


@unittest.skipUnless(os.environ.get("FDRIVE_CPP_TESTS") == "1", "FDRIVE_CPP_TESTS=1에서 실행한다.")
class CrowdPlaybackTests(unittest.TestCase):
    def test_random_states_match_python_playback_exactly(self):
        from ferrial_drive.combat.crowd_playback import CrowdPlaybackTable
        sprites = (make_sprite(2.4, ranged_motion=False, break_action=None),
                   make_sprite(4.1, ranged_motion=True, break_action="broken_hold"),
                   make_sprite(3.2, ranged_motion=True, break_action=None))
        table = CrowdPlaybackTable(list(zip(sprites, PROFILES)))
        rng = Random(1128)
        count = 20000
        actors = EnemyActors(EntityRegistry(), count)
        slots = np.empty(count, np.int32)
        for index in range(count):
            slot = slots[index] = rng.randrange(3)
            push = rng.choice((0, 0, 0, rng.uniform(0, .2)))
            actors[str(index)] = EncounterEnemy(
                str(index), PROFILES[slot], Vec2(), rng.choice((0, 180, 180, 180)),
                facing=vector(rng), phase=rng.choice(PHASES), attack_kind=rng.choice(("melee", "ranged")),
                remaining_seconds=rng.choice((0, rng.uniform(0, 1.2))), travel_m=0,
                locomotion_m=rng.uniform(-500, 500), locomotion_step_m=vector(rng),
                knockback_remaining_seconds=push, knockback_duration_seconds=rng.uniform(.05, .3),
                death_remaining_seconds=rng.uniform(0, .5), break_duration_seconds=rng.choice((0, rng.uniform(.2, 3))),
                defeat_deferred=rng.random() < .1)
        storage = actors.storage
        views = storage.views
        rows = np.arange(count)
        expected = [sprites[slots[row]].playback(views[row]) for row in rows]
        found = table.decode(*table.compute(storage, rows, slots))
        mismatched = [index for index, pair in enumerate(zip(found, expected)) if pair[0] != pair[1]]
        self.assertEqual(mismatched, [], [(found[i], expected[i]) for i in mismatched[:3]])
        # 모든 분기가 표본에 들어갔는지 확인한다.
        self.assertEqual({motion for motion, _, _ in found},
                         {"move", "attack", "shoot", "hit", "break", "broken_hold"})
        # 임의 순서·부분 집합과 빈 입력
        picked = rows[::-7]
        self.assertEqual(table.decode(*table.compute(storage, picked, slots[picked])), expected[::-7])
        self.assertEqual(table.decode(*table.compute(storage, rows[:0], slots[:0])), [])
        for bad_rows, bad_slots in ((np.array([10**9]), slots[:1]), (rows[:1], np.array([3])), (rows[:2], slots[:1])):
            with self.assertRaises(ValueError):
                table.compute(storage, bad_rows, bad_slots)


if __name__ == "__main__":
    unittest.main()
