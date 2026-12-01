"""효과 버퍼 용량 확장 시 인덱스가 기존 Python 생성 방식과 같고 정점이 보존되는지 검사한다."""

import ctypes as ct
import unittest
from types import SimpleNamespace

import numpy as np

from ferrial_drive.rendering import pico_sword_burst
from ferrial_drive.rendering.index_buffers import quad_index_array, sequential_index_array
from ferrial_drive.rendering.pico_gun_effects import PicoGunEffects
from ferrial_drive.rendering.pico_sword_burst import PicoSwordBurst
from ferrial_drive.rendering.pico_sword_effects import (
    CONTACT_BANDS, QUAD_INDICES, _SwordContactBuffers, _fill_contact_indices_python)
from ferrial_drive.rendering.pico_ultimate_effects import PicoUltimateEffects
from ferrial_drive.rendering.primitive_batch import PrimitiveBatch


class Point(ct.Structure):
    _fields_ = [('x', ct.c_float), ('y', ct.c_float)]


class Color(ct.Structure):
    _fields_ = [(name, ct.c_ubyte) for name in ('r', 'g', 'b', 'a')]


class Vertex(ct.Structure):
    _fields_ = [('position', Point), ('color', Color), ('tex_coord', Point)]


def old_quad_indices(capacity):
    """변경 전 방식(제너레이터)을 그대로 옮긴 기준."""
    return (ct.c_int * (capacity * 6))(
        *(index * 4 + corner for index in range(capacity) for corner in (0, 1, 2, 0, 2, 3)))


def old_sword_indices(segments, slash_count, spark_count):
    """변경 전 _SwordContactBuffers 위상 채우기를 그대로 옮긴 기준."""
    columns = len(CONTACT_BANDS)
    ribbon_vertices = (segments + 1) * columns
    ribbon_indices = segments * (columns - 1) * 6
    slash_vertices = slash_count * ribbon_vertices
    vertex_count = slash_vertices + spark_count * 4
    index_count = slash_count * ribbon_indices + spark_count * 6
    indices = (ct.c_int * index_count)()
    cursor = 0
    if slash_count:
        ribbon = []
        for row in range(segments):
            for column in range(columns - 1):
                a = row * columns + column
                ribbon.extend((a, a + 1, a + columns + 1, a, a + columns + 1, a + columns))
        for slot in range(slash_count):
            base = slot * ribbon_vertices
            indices[cursor:cursor + ribbon_indices] = [base + i for i in ribbon]
            cursor += ribbon_indices
    for base in range(slash_vertices, vertex_count, 4):
        indices[cursor:cursor + 6] = [base + i for i in QUAD_INDICES]
        cursor += 6
    return list(indices)


CAPACITIES = (0, 1, 2, 3, 15, 16, 17, 31, 32, 33, 1000, 1024, 1025)


class IndexHelperTests(unittest.TestCase):
    def test_quad_indices_match_generator_for_many_capacities(self):
        for capacity in CAPACITIES:
            with self.subTest(capacity=capacity):
                self.assertEqual(list(quad_index_array(capacity)), list(old_quad_indices(capacity)))

    def test_sequential_indices(self):
        for count in (0, 1, 5, 1000):
            self.assertEqual(list(sequential_index_array(count)), list(range(count)))

    def test_array_type_is_c_int(self):
        array = quad_index_array(4)
        self.assertEqual(ct.sizeof(array), 4 * 6 * ct.sizeof(ct.c_int))
        self.assertEqual(ct.sizeof(ct.c_int), np.dtype(np.int32).itemsize)


class UltimateReserveTests(unittest.TestCase):
    def make(self):
        effects = object.__new__(PicoUltimateEffects)
        effects.renderer = SimpleNamespace(pico=SimpleNamespace(SDL_Vertex=Vertex))
        effects.capacity = 0
        return effects

    def test_reserve_growth_matches_generator(self):
        effects = self.make()
        for request in (1, 16, 17, 40, 41, 200, 1500):
            effects._reserve(request)
            with self.subTest(request=request):
                self.assertGreaterEqual(effects.capacity, request)
                self.assertEqual(list(effects.indices), list(old_quad_indices(effects.capacity)))
                self.assertEqual(len(effects.vertices), effects.capacity * 4)

    def test_reserve_without_growth_keeps_buffers(self):
        effects = self.make()
        effects._reserve(20)
        indices, vertices = effects.indices, effects.vertices
        effects._reserve(10)
        self.assertIs(effects.indices, indices)
        self.assertIs(effects.vertices, vertices)


class GunTracerTests(unittest.TestCase):
    def make(self):
        effects = object.__new__(PicoGunEffects)
        effects.renderer = SimpleNamespace(pico=SimpleNamespace(SDL_Vertex=Vertex))
        effects.tracer_capacity = 0
        effects.tracer_vertices = effects.tracer_indices = None
        effects.tracer_views = []
        return effects

    def test_growth_matches_generator_and_preserves_vertices(self):
        effects = self.make()
        count = 0
        for number in range(40):
            count = effects._add_tracer(count, (number, 0), (number, 10 + number), 4, (1, 2, 3), (4, 5, 6), 200)
            capacity = effects.tracer_capacity
            self.assertEqual(list(effects.tracer_indices), list(old_quad_indices(capacity)))
            self.assertEqual(len(effects.tracer_vertices), capacity * 4)
        self.assertEqual(count, 40)
        # 확장을 거친 뒤에도 먼저 쓴 정점이 보존되어야 한다. 시작점 a의 x는 number + 2다.
        for number in range(40):
            first = effects.tracer_vertices[number * 4]
            self.assertAlmostEqual(first.position.x, number + 2, places=4)
            self.assertEqual((first.color.r, first.color.g, first.color.b, first.color.a), (1, 2, 3, 200))
        corners = ((0, 0), (1, 0), (1, 1), (0, 1))
        for index, vertex in enumerate(effects.tracer_vertices):
            self.assertEqual((vertex.tex_coord.x, vertex.tex_coord.y), corners[index % 4])


class SwordContactTests(unittest.TestCase):
    def test_topology_indices_match_old_method(self):
        pico = SimpleNamespace(SDL_Vertex=Vertex)
        columns = len(CONTACT_BANDS)
        for segments in (1, 2, 7, 24):
            for slashes, sparks in ((0, 1), (1, 0), (1, 5), (3, 4), (8, 33), (0, 64)):
                buffers = _SwordContactBuffers()
                vertex_count, index_count = buffers.prepare(pico, segments, slashes, sparks)
                expected = old_sword_indices(segments, slashes, sparks)
                with self.subTest(segments=segments, slashes=slashes, sparks=sparks):
                    self.assertEqual(index_count, len(expected))
                    self.assertEqual(list(buffers.indices)[:index_count], expected)
                    self.assertEqual(vertex_count, slashes * (segments + 1) * columns + sparks * 4)

    def test_python_fallback_matches_numpy_path(self):
        pico = SimpleNamespace(SDL_Vertex=Vertex)
        buffers = _SwordContactBuffers()
        _, index_count = buffers.prepare(pico, 6, 3, 9)
        fallback = (ct.c_int * index_count)()
        _fill_contact_indices_python(fallback, 6, len(CONTACT_BANDS), 3, 9)
        self.assertEqual(list(fallback), list(buffers.indices)[:index_count])

    def test_growth_sequence_keeps_indices_correct(self):
        pico = SimpleNamespace(SDL_Vertex=Vertex)
        buffers = _SwordContactBuffers()
        for segments, slashes, sparks in ((4, 1, 2), (4, 2, 2), (4, 2, 2), (6, 9, 70), (3, 1, 0), (6, 9, 70)):
            _, index_count = buffers.prepare(pico, segments, slashes, sparks)
            self.assertEqual(list(buffers.indices)[:index_count], old_sword_indices(segments, slashes, sparks))


class SwordBurstReserveTests(unittest.TestCase):
    def make(self):
        burst = object.__new__(PicoSwordBurst)
        burst.renderer = SimpleNamespace(pico=SimpleNamespace(SDL_Vertex=Vertex))
        burst.capacity = 0
        return burst

    def test_reserve_matches_old_sequence(self):
        burst = self.make()
        for request in (1, 8, 9, 20, 21):
            burst._reserve(request)
            longest = max(pico_sword_burst.LAYER_VERTICES) * burst.capacity
            with self.subTest(request=request):
                self.assertEqual(list(burst.indices), list(range(longest)))
                self.assertEqual(len(burst.vertices), sum(pico_sword_burst.LAYER_VERTICES) * burst.capacity)


class PrimitiveBatchReserveTests(unittest.TestCase):
    def test_reserve_preserves_rows_and_counts_allocations(self):
        batch = object.__new__(PrimitiveBatch)
        batch.data, batch.capacity, batch.count = None, 0, 0
        batch.stats = {'buffer_allocations': 0}
        batch._reserve(1)
        self.assertEqual(batch.capacity, 1024)
        row_floats = 12
        for index in range(batch.capacity * row_floats):
            batch.data[index] = index
        batch.count = batch.capacity
        batch._reserve(batch.count + 1)
        self.assertEqual(batch.capacity, 2048)
        self.assertEqual(batch.stats['buffer_allocations'], 2)
        self.assertEqual(list(batch.data[:1024 * row_floats]), list(range(1024 * row_floats)))


if __name__ == "__main__":
    unittest.main()
