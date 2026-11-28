"""GPU 중첩 질의의 준비 전 조회·예외 종료·미완료 자원 정리를 검사한다."""

import ctypes as ct
import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics.enemy_render_probe import GpuTimestamps
from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown


class FakeQueries:
    def __init__(self):
        self.next_id = 1
        self.tick = 0
        self.values = {}
        self.deleted = []
        self.ready = False
        self.reads = 0

    def bind(self, pico, name, result, args):
        return getattr(self, name)

    def glGenQueries(self, count, array):
        for i in range(count):
            array[i] = self.next_id
            self.next_id += 1

    def glQueryCounter(self, query, target):
        self.tick += 1000
        self.values[query] = self.tick

    def glGetQueryObjectiv(self, query, name, value):
        ct.cast(value, ct.POINTER(ct.c_int))[0] = self.ready

    def glGetQueryObjectui64v(self, query, name, value):
        self.reads += 1
        ct.cast(value, ct.POINTER(ct.c_uint64))[0] = self.values[query]

    def glDeleteQueries(self, count, array):
        self.deleted.extend(array[i] for i in range(count))


class GpuTimestampTests(unittest.TestCase):
    def test_class_lookup_is_measured_and_inherited_override_is_removed(self):
        class Base:
            def draw(self, value):
                return value + 1

        class Renderer(Base):
            pass

        renderer = Renderer()
        probe = RenderBreakdown(None, detailed=True)
        probe.method(Renderer, "draw", "hud.detail.class_lookup")
        probe.step(True)
        self.assertEqual(type(renderer).draw(renderer, 4), 5)
        self.assertEqual(probe.report()["timings"]["measurements"][0]["calls"], 1)
        probe.close()
        self.assertNotIn("draw", Renderer.__dict__)
        self.assertIs(Renderer.draw, Base.draw)

    def test_nested_exception_finishes_queries_without_blocking_read(self):
        fake = FakeQueries()
        with patch("ferrial_drive.diagnostics.enemy_render_probe.raw_bind_gl", fake.bind):
            timer = GpuTimestamps(None)
        with self.assertRaises(ValueError):
            with timer.scope(7, "body"):
                with timer.scope(7, "submit"):
                    raise ValueError("draw failed")
        timer.collect()
        self.assertEqual(fake.reads, 0)
        self.assertEqual(len(timer.pending), 2)
        fake.ready = True
        timer.collect()
        self.assertEqual(timer.samples, [(7, "submit", .001), (7, "body", .003)])
        self.assertEqual(timer.pending, [])
        self.assertEqual(sorted(fake.deleted), [1, 2, 3, 4])
        timer.close()
        self.assertEqual(len(fake.deleted), 4)

    def test_close_releases_pending_queries_without_wait(self):
        fake = FakeQueries()
        with patch("ferrial_drive.diagnostics.enemy_render_probe.raw_bind_gl", fake.bind):
            timer = GpuTimestamps(None)
        with timer.scope(1, "shadow"):
            pass
        timer.close()
        self.assertEqual(timer.pending, [])
        self.assertEqual(fake.reads, 0)
        self.assertEqual(fake.deleted, [1, 2])


if __name__ == "__main__":
    unittest.main()
