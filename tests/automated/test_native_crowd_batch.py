"""C++ 군집 패킹의 순서·정밀도·실패 복구를 기존 Python 경로와 대조한다."""

import random
import os
from itertools import groupby
from types import SimpleNamespace
import unittest

from ferrial_drive.rendering.crowd_compute_frame import CrowdComputeFrame
from ferrial_drive.rendering.native_crowd_batch import load_module


@unittest.skipUnless(os.environ.get("FDRIVE_CPP_TESTS") == "1", "C++ 빌드 후 선택 검사")
class NativeCrowdBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_module()

    def setUp(self):
        self.storage = self.module.create()
        self.streams = {("small", "move", "s"): (4, 3, 24, 90),
                        ("other", "idle", "n"): (16, 1, 48, -120)}

    def runs(self):
        rng = random.Random(318)
        runs = [[], [], []]
        for i in range(257):
            kind, motion, direction = ("small", "move", "s") if i % 2 else ("other", "idle", "n")
            enemy = SimpleNamespace(profile=SimpleNamespace(kind=kind, hit_radius_pixels=9 + i % 5), alive=i % 7 != 0)
            runs[i % 3].append((rng.choice([4., -8., 3.5]), rng.uniform(-1000, 1000), enemy,
                                SimpleNamespace(scale=.8 + i / 1000), (motion, direction, i / 60), None))
        return [[], *runs, []]

    def compare(self, runs, zoom, shadows, sort):
        reference = CrowdComputeFrame.__new__(CrowdComputeFrame)
        reference.cpp_batch = None
        reference.body_streams = self.streams
        packed = [b"", b""]
        def capture(seeds, spans, count, bounds):
            packed[:] = seeds.tobytes(), spans.tobytes()
        reference._dispatch = capture
        expected = reference.prepare(runs, zoom, shadows, (-10., -20., 400., 300.), sort_shadows=sort)
        actual = self.module.prepare_submit(self.storage, runs, self.streams, zoom, shadows, sort, None, None, None)
        self.assertEqual(actual, (expected, reference.instances - expected, reference.command_slots, reference.upload_bytes))
        self.assertEqual(self.module.snapshot(self.storage), tuple(packed))

    def test_seed_bytes_spans_and_equal_depth_order_match(self):
        for zoom in (.125, 1., 1.375):
            for shadows in (False, True):
                for sort in (False, True):
                    with self.subTest(zoom=zoom, shadows=shadows, sort=sort):
                        self.compare(self.runs(), zoom, shadows, sort)

    def test_empty_and_reused_storage(self):
        for runs in (self.runs(), [], [[]], self.runs()[:2]):
            self.compare(runs, 1., True, True)

    def test_groupby_children_are_consumed_before_advancing_parent(self):
        rows = self.runs()[1]
        groups = [list(group) for _, group in groupby(rows, key=lambda row: row[2].profile.kind)]
        self.compare(groups, 1., True, False)
        expected = self.module.snapshot(self.storage)
        lazy = (group for _, group in groupby(rows, key=lambda row: row[2].profile.kind))
        self.module.prepare_submit(self.storage, lazy, self.streams, 1., True, False, None, None, None)
        self.assertEqual(self.module.snapshot(self.storage), expected)

    def test_invalid_rows_raise_and_next_batch_recovers(self):
        for runs in ([[()]], [[(0, 1, None, None, (), None)]]):
            with self.assertRaises(ValueError):
                self.module.prepare_submit(self.storage, runs, self.streams, 1., True, False, None, None, None)
        self.compare(self.runs(), 1., True, True)

    def test_missing_stream_and_nonfinite_input_raise(self):
        runs = self.runs()
        with self.assertRaises(KeyError):
            self.module.prepare_submit(self.storage, runs, {}, 1., True, False, None, None, None)
        with self.assertRaises(ValueError):
            self.module.prepare_submit(self.storage, runs, self.streams, float('nan'), True, False, None, None, None)


if __name__ == "__main__":
    unittest.main()
