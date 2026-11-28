"""C++ 군집 선별·정렬·패킹이 기존 Python 선별 규칙·패커와 정확히 같은지 검사한다."""

from itertools import groupby
import os
from random import Random
from types import SimpleNamespace
import unittest

import numpy as np

from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from ferrial_drive.combat.encounter_view import use_shared_frame
from ferrial_drive.combat.enemy_storage import PHASES, EnemyActors, EncounterEnemy
from ferrial_drive.combat.entity_storage import EntityRegistry
from ferrial_drive.combat.geometry import Vec2
from tests.automated.test_crowd_playback import PROFILES, make_sprite, vector


WIDTH, HEIGHT = 640, 360


@unittest.skipUnless(os.environ.get("FDRIVE_CPP_TESTS") == "1", "FDRIVE_CPP_TESTS=1에서 실행한다.")
class CrowdLayoutTests(unittest.TestCase):
    def setUp(self):
        from ferrial_drive.combat.crowd_layout import CrowdLayout
        from ferrial_drive.combat.crowd_playback import CrowdPlaybackTable
        sprites = (make_sprite(2.4, ranged_motion=False, break_action=None),
                   make_sprite(4.1, ranged_motion=True, break_action="broken_hold"))
        self.entries = list(zip(sprites, (SimpleNamespace(**vars(profile), hit_radius_pixels=radius)
                                          for profile, radius in zip(PROFILES, (24, 36)))))
        table = CrowdPlaybackTable(self.entries)
        rng = Random(7)
        self.streams = {}
        for _, profile in self.entries:
            for motion in table.motion_names:
                for facing in SCREEN_DIRECTIONS:
                    if rng.random() < .85:  # 일부 자세는 군집 아틀라스에 없다.
                        self.streams[profile.kind, motion, facing] = (
                            len(self.streams), rng.randrange(1, 9), rng.randrange(999),
                            rng.choice((-1, 1)) * rng.randrange(1, 999))
        self.layout = CrowdLayout(table, self.entries, self.streams)
        count = self.count = 3000
        actors = self.actors = EnemyActors(EntityRegistry(), count)
        self.slots = np.empty(count, np.int32)
        for index in range(count):
            slot = self.slots[index] = rng.randrange(2)
            actors[str(index)] = EncounterEnemy(
                str(index), self.entries[slot][1], Vec2(rng.uniform(-90, 90), rng.uniform(-90, 90)),
                rng.choice((0, 180, 180)), facing=vector(rng), phase=rng.choice(PHASES),
                attack_kind=rng.choice(("melee", "ranged")), remaining_seconds=rng.uniform(0, 1),
                locomotion_m=rng.uniform(-50, 50), locomotion_step_m=vector(rng),
                death_remaining_seconds=rng.uniform(0, .5), defeat_deferred=rng.random() < .1)
        self.rows = np.arange(count, dtype=np.int64)
        self.row_slots = self.slots.copy()
        self.row_slots[::11] = -1  # 별도 메시처럼 군집이 될 수 없는 적
        self.layers = np.where(self.row_slots < 0, 2, self.layout.layers[self.slots]).astype(np.int32)
        self.motions, self.directions, self.seconds = table.compute(actors.storage, self.rows, self.slots)
        self.playbacks = table.decode(self.motions, self.directions, self.seconds)
        # 정수 좌표로 화면 경계값과 발 위치 동률을 만든다.
        self.xs = np.array([rng.randrange(-230, WIDTH + 231) for _ in range(count)], float)
        self.foots = np.array([rng.choice((-201., -200., HEIGHT + 200., HEIGHT + 201., rng.randrange(-220, 580)))
                               for _ in range(count)])

    def select(self, shared_distance, candidate_margin, locked):
        return self.layout.select(self.actors.storage.records, self.rows, self.row_slots, self.layers,
            self.xs, self.foots, self.motions, self.directions, (WIDTH, HEIGHT),
            candidate_margin=candidate_margin, margin=200, player_position_m=(3.0, -4.0),
            shared_distance_m=shared_distance, locked_row=locked)

    def expected_rows(self, shared_distance, candidate_margin, locked):
        views = self.actors.storage.views
        inside = lambda i, pad: -pad <= self.xs[i] <= WIDTH + pad and -pad <= self.foots[i] <= HEIGHT + pad
        placed = []
        for i in range(self.count):
            if not inside(i, candidate_margin):
                continue
            slot = self.row_slots[i]
            motion, facing, _ = self.playbacks[i]
            shared = bool(slot >= 0 and use_shared_frame(views[i], (3.0, -4.0), views[locked].enemy_id, shared_distance)
                          and (self.entries[slot][1].kind, motion, facing) in self.streams)
            if (not shared or views[i].phase == "active") and not inside(i, 200):
                continue
            placed.append((self.foots[i], i, shared))
        placed.sort(key=lambda row: (self.layers[row[1]], row[0]))
        return placed

    def check_bytes(self, order, crowd, zoom, shadows, sort_shadows):
        from ferrial_drive.rendering.crowd_compute_frame import CrowdComputeFrame
        views = self.actors.storage.views
        rows = [(self.foots[i].item(), self.xs[i].item(), views[i], self.entries[self.slots[i]][0],
                 self.playbacks[i], bool(flag)) for i, flag in zip(order, crowd)]
        kinds = [self.entries[self.slots[i]][1].kind if flag else None for i, flag in zip(order, crowd)]
        captured = []
        # 실제 Python 패커를 실행하고 GL 제출 직전의 바이트를 가로챈다.
        frame = SimpleNamespace(cpp_batch=None, body_streams=self.streams,
            _dispatch=lambda seeds, ranges, *_: captured.extend((seeds.tobytes(), ranges.tobytes())))
        runs = ([row for _, row in group] for kind, group in groupby(zip(kinds, rows), lambda pair: pair[0])
                if kind is not None)
        shadow_count = CrowdComputeFrame.prepare(frame, runs, zoom, shadows, (0, 0, 1, 1), sort_shadows=sort_shadows)
        batch = self.layout.module.create()
        result = self.layout.pack_submit(batch, self.actors.storage.records, self.rows[order], self.row_slots[order],
            self.layers[order], self.xs[order], self.foots[order], self.motions[order], self.directions[order],
            self.seconds[order], crowd, zoom, shadows, sort_shadows)
        self.assertEqual(result, (shadow_count, frame.instances - shadow_count, frame.command_slots,
                                  frame.upload_bytes))
        self.assertEqual(list(self.layout.module.snapshot(batch)), captured or [b"", b""])

    def test_selection_order_and_packed_bytes_match_python(self):
        for shared_distance, candidate_margin in ((0, 201), (25.0, 201), (None, 200)):
            order, crowd = self.select(shared_distance, candidate_margin, 17)
            expected = self.expected_rows(shared_distance, candidate_margin, 17)
            self.assertEqual(order.tolist(), [i for _, i, _ in expected])
            self.assertEqual(crowd.astype(bool).tolist(), [shared for _, _, shared in expected])
            self.assertEqual(crowd.any(), shared_distance is not None)
            self.assertFalse(crowd.all())
            for zoom, shadows, sort_shadows in ((1.0, True, True), (1.85, True, False), (.37, False, True)):
                self.check_bytes(order, crowd, zoom, shadows, sort_shadows)

    def test_empty_input_and_unsupported_pose(self):
        batch = self.layout.module.create()
        blank = np.zeros(0, np.int64)
        pick = lambda array, key: array[key]

        def pack(key, flags):
            arrays = (self.rows, self.row_slots, self.layers, self.xs, self.foots,
                      self.motions, self.directions, self.seconds)
            return self.layout.pack_submit(batch, self.actors.storage.records,
                *(pick(array, key) for array in arrays), flags, 1.0, True, True)

        self.assertEqual(pack(blank, np.zeros(0, np.uint8)), (0, 0, {}, 0))
        missing = next(i for i in range(self.count) if self.row_slots[i] >= 0
                       and (self.entries[self.slots[i]][1].kind, *self.playbacks[i][:2]) not in self.streams)
        with self.assertRaises(ValueError):
            pack(slice(missing, missing + 1), np.ones(1, np.uint8))
        with self.assertRaises(ValueError):
            pack(slice(0, 2), np.ones(1, np.uint8))


if __name__ == "__main__":
    unittest.main()
