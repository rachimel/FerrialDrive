"""총 피격 플립북의 numpy 커널 정점이 기존 ctypes 구현(참조)과 바이트 단위로 같은지 확인한다.

아틀라스 없이 정점 생성만 검사한다. 참조 구현은 최적화 전 `_Flipbook.add`와 `_collect_flipbooks`를 옮긴 것이다.
"""

import ctypes as ct
from math import cos, exp, sin
import unittest
from types import SimpleNamespace

import numpy as np

from ferrial_drive.assets.hit_vfx import CELL_PIXELS, FRAME_COUNT, JET_ORIGIN_U, VARIANT_COUNT
from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.gun_hit_effects import GUN_HIT_SECONDS, GunHitSpawner
from ferrial_drive.rendering import pico_gun_hit_effects as module
from ferrial_drive.rendering.pico_gun_hit_effects import (
    DUST_ALPHA, DUST_COLOR, DUST_DRAG, DUST_END_COLOR, DUST_PROGRESS_SPAN, DUST_RADIUS_SCALE, DUST_RISE_SPEED,
    DUST_TRAVEL_SPEED_RATIO, FIRE_GLOW_ALPHA, FIRE_GLOW_COLOR, FIRE_MAIN_SIZE, FIRE_PROGRESS_SPAN,
    FIRE_PROGRESS_START, FIRE_SECONDS, FIRE_SIDE_ANGLE, FIRE_SIDE_ANGLE_SWING, FIRE_SIDE_DELAY_SECONDS,
    FIRE_SIDE_SIZE, FLIPBOOK_NAMES, FLIPBOOK_VERTICES, MAX_PUFFS, NORMAL_DUST_SECONDS, OVERDRIVE_DUST_RATIOS,
    OVERDRIVE_FIRE_COLOR, OVERDRIVE_GLOW_COLOR, ROW_VALUES, SMOKE_ALPHA,
    SMOKE_BACK_OFFSET, SMOKE_COLOR, SMOKE_DRAG, SMOKE_FADE_IN_SECONDS, SMOKE_LIT_COLOR, SMOKE_LIT_DELAY_SECONDS,
    SMOKE_LIT_FADE_SECONDS, SMOKE_ORIGIN_U, SMOKE_RADIUS_SCALE, SMOKE_RISE_SPEED, SMOKE_TILT_RADIANS,
    SMOKE_TRAVEL_SPEED_RATIO, VERTEX_DTYPE, _fill_flipbooks, _smooth, pack_hit)


class _SdlColor(ct.Structure):
    _fields_ = (("r", ct.c_ubyte), ("g", ct.c_ubyte), ("b", ct.c_ubyte), ("a", ct.c_ubyte))


class _SdlPoint(ct.Structure):
    _fields_ = (("x", ct.c_float), ("y", ct.c_float))


class _SdlVertex(ct.Structure):
    _fields_ = (("position", _SdlPoint), ("color", _SdlColor), ("tex_coord", _SdlPoint))


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


class _ReferenceFlipbook:
    """최적화 전 `_Flipbook`. 사각형마다 정점 속성을 ctypes로 직접 쓴다."""

    def __init__(self):
        self.vertices = (_SdlVertex * 4096)()
        self.count = 0

    def add(self, camera, x, y, size, turn, origin_u, variant, progress, rgb, alpha, *, mirror=False):
        position = min(.999, max(0., progress)) * (FRAME_COUNT - 1)
        first = int(position)
        inset = .5 / CELL_PIXELS
        cosine, sine = cos(turn), sin(turn)
        for frame, weight in ((first, 1.), (min(FRAME_COUNT - 1, first + 1), position - first)):
            if weight <= .02:
                continue
            corners = []
            for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
                local_x, local_y = (u - origin_u) * size, (v - .5) * size
                if mirror:
                    local_y = -local_y
                screen = camera.world_to_screen((x + local_x * cosine - local_y * sine,
                                                 y + local_x * sine + local_y * cosine))
                uv = ((frame + min(1 - inset, max(inset, u))) / FRAME_COUNT,
                      (variant + min(1 - inset, max(inset, v))) / VARIANT_COUNT)
                corners.append((screen, uv))
            opacity = round(255 * min(1., max(0., alpha * weight)))
            for corner in (0, 1, 2, 0, 2, 3):
                (screen_x, screen_y), (u, v) = corners[corner]
                vertex = self.vertices[self.count]
                vertex.position.x, vertex.position.y = screen_x, screen_y
                vertex.tex_coord.x, vertex.tex_coord.y = u, v
                vertex.color.r, vertex.color.g, vertex.color.b = rgb
                vertex.color.a = opacity
                self.count += 1


def _dust(rgb, overdrive):
    return tuple(int(value * ratio) for value, ratio in zip(rgb, OVERDRIVE_DUST_RATIOS)) if overdrive else rgb


def _reference_collect(books, camera, hit, age):
    smoke, jet, fire, glow = (books[name] for name in FLIPBOOK_NAMES)
    x, y = hit.center
    kind = int(hit.turn * 997) % VARIANT_COUNT
    if hit.accent:
        t = age / GUN_HIT_SECONDS
        for index, (ox, oy, angle, speed, radius, turn, _spin) in enumerate(hit.puffs):
            travel = speed * SMOKE_TRAVEL_SPEED_RATIO * (1 - exp(-SMOKE_DRAG * age)) / SMOKE_DRAG
            lit = 1 - _smooth((age - SMOKE_LIT_DELAY_SECONDS) / SMOKE_LIT_FADE_SECONDS)
            smoke.add(camera, x + ox + cos(angle) * travel + cos(hit.back_angle) * SMOKE_BACK_OFFSET,
                      y + oy + sin(angle) * travel + sin(hit.back_angle) * SMOKE_BACK_OFFSET - SMOKE_RISE_SPEED * age,
                      radius * SMOKE_RADIUS_SCALE, sin(turn) * SMOKE_TILT_RADIANS, SMOKE_ORIGIN_U,
                      (kind + index) % VARIANT_COUNT, t, _dust(_mix(SMOKE_COLOR, SMOKE_LIT_COLOR, lit), hit.overdrive),
                      SMOKE_ALPHA * _smooth(age / SMOKE_FADE_IN_SECONDS))
        if age < FIRE_SECONDS:
            side = (hit.back_angle
                    + (1 if kind % 2 else -1) * (FIRE_SIDE_ANGLE + FIRE_SIDE_ANGLE_SWING * sin(hit.turn)))
            for angle, size, variant, delay in (
                    (hit.back_angle, FIRE_MAIN_SIZE, kind, 0.),
                    (side, FIRE_SIDE_SIZE, (kind + 1) % VARIANT_COUNT, FIRE_SIDE_DELAY_SECONDS)):
                local = (age - delay) / (FIRE_SECONDS - delay)
                if local < 0:
                    continue
                arguments = (camera, x, y, size * hit.size, angle, JET_ORIGIN_U, variant,
                             FIRE_PROGRESS_START + FIRE_PROGRESS_SPAN * local)
                fire.add(*arguments, OVERDRIVE_FIRE_COLOR if hit.overdrive else (255, 255, 255), 1.,
                         mirror=cos(angle) < 0)
                glow.add(*arguments, OVERDRIVE_GLOW_COLOR if hit.overdrive else FIRE_GLOW_COLOR,
                         FIRE_GLOW_ALPHA * (1 - age / FIRE_SECONDS),
                         mirror=cos(angle) < 0)
    elif age < NORMAL_DUST_SECONDS:
        t = age / NORMAL_DUST_SECONDS
        _ox, _oy, angle, speed, radius, _turn, _spin = hit.puffs[0]
        travel = speed * DUST_TRAVEL_SPEED_RATIO * (1 - exp(-DUST_DRAG * age)) / DUST_DRAG
        jet.add(camera, x + cos(angle) * travel, y + sin(angle) * travel - DUST_RISE_SPEED * age,
                radius * DUST_RADIUS_SCALE, angle, JET_ORIGIN_U, kind, t * DUST_PROGRESS_SPAN,
                _dust(_mix(DUST_COLOR, DUST_END_COLOR, t), hit.overdrive), DUST_ALPHA, mirror=cos(angle) < 0)


def _make_camera(position, zoom, offset):
    camera = LookAheadCamera(1280, 720)
    camera.reset(position)
    camera.feedback_offset_pixels = offset
    camera.zoom_animation.start_value = camera.zoom_animation.end_value = zoom
    return camera


def _kernel_flipbooks(camera, hits, ages):
    """실제 코드와 같은 경로(행 채우기, 보기 벡터, 층 구간)로 정점을 만든다."""
    rows = np.zeros((len(hits), ROW_VALUES))
    for index, (hit, age) in enumerate(zip(hits, ages)):
        pack_hit(rows[index], hit, age)
    capacity = len(hits)
    starts, total = [], 0
    for count in FLIPBOOK_VERTICES:
        starts.append(total)
        total += capacity * count
    vertices = np.zeros(total, dtype=VERTEX_DTYPE)
    cursor = np.array(starts, dtype=np.int64)
    view = np.array((*camera.position, camera.zoom, *camera.screen_center, *camera.feedback_offset_pixels))
    _fill_flipbooks(vertices, cursor, rows, view)
    return {name: vertices[starts[number]:cursor[number]] for number, name in enumerate(FLIPBOOK_NAMES)}


class FlipbookParityTests(unittest.TestCase):
    def setUp(self):
        spawner = GunHitSpawner(seed=11)
        direction = Vec2(1, 0)
        # 뒤쪽 절반은 Overdrive 색 경로를 함께 비교한다.
        self.hits = [spawner.spawn(Vec2(300 + index * 7, 200 - index * 3), direction, index * .13,
                                   overdrive=index >= 20)
                     for index in range(40)]
        self.assertTrue(any(hit.accent for hit in self.hits[20:]))
        self.assertTrue(any(not hit.accent for hit in self.hits[20:]))
        self.assertTrue(any(hit.accent for hit in self.hits))
        self.assertTrue(any(not hit.accent for hit in self.hits))

    def test_vertices_match_reference_for_all_ages_and_cameras(self):
        cameras = (_make_camera((0, 0), 1., (0, 0)), _make_camera((412.5, -97.25), .85, (7, -3)),
                   _make_camera((-1000.3, 650.7), 1.37, (-11.5, 4.25)))
        ages = (0., .004, .013, .02, .033, .05, .0651, .09, .12, .1299, .13, .2, .2399, .24, .3, .3599)
        checked = {name: 0 for name in FLIPBOOK_NAMES}
        for camera in cameras:
            for age in ages:
                hits = self.hits
                kernel = _kernel_flipbooks(camera, hits, [age] * len(hits))
                books = {name: _ReferenceFlipbook() for name in FLIPBOOK_NAMES}
                for hit in hits:
                    _reference_collect(books, camera, hit, age)
                for name in FLIPBOOK_NAMES:
                    reference = books[name]
                    self.assertEqual(len(kernel[name]), reference.count, (name, age))
                    expected = bytes(reference.vertices)[:reference.count * ct.sizeof(_SdlVertex)]
                    self.assertEqual(kernel[name].tobytes(), expected, (name, age))
                    checked[name] += reference.count
        # 모든 층이 실제로 정점을 만들어 비교됐는지 확인한다.
        self.assertTrue(all(checked.values()), checked)

    def test_mixed_ages_in_one_frame_keep_hit_order(self):
        camera = _make_camera((50., 20.), 1.1, (2, 5))
        ages = [(index * .0237) % GUN_HIT_SECONDS for index in range(len(self.hits))]
        kernel = _kernel_flipbooks(camera, self.hits, ages)
        books = {name: _ReferenceFlipbook() for name in FLIPBOOK_NAMES}
        for hit, age in zip(self.hits, ages):
            _reference_collect(books, camera, hit, age)
        for name in FLIPBOOK_NAMES:
            reference = books[name]
            self.assertEqual(kernel[name].tobytes(),
                             bytes(reference.vertices)[:reference.count * ct.sizeof(_SdlVertex)], name)

    def test_vertex_layout_matches_sdl_vertex(self):
        self.assertEqual(VERTEX_DTYPE.itemsize, ct.sizeof(_SdlVertex))

    def test_round_matches_python_half_even(self):
        # 커널의 round는 Python과 같은 짝수 방향 반올림이어야 한다.
        for value in (.5, 1.5, 2.5, 127.5, 254.5, 254.4999, 0., 255.):
            alpha = value / 255
            row = np.zeros((1, ROW_VALUES))
            row[0, :11] = (0., 0., 0., 0., 1., 0., 0., 0., 0., 0., 0.)
            row[0, module.PUFF_COUNT_AT] = 1
            at = module.PUFF_AT
            row[0, at:at + 7] = (0., 0., 0., 0., 1., 0., 0.)
            vertices = np.zeros(sum(FLIPBOOK_VERTICES), dtype=VERTEX_DTYPE)
            cursor = np.array((0, 0, 0, 0), dtype=np.int64)
            cursor[1] = FLIPBOOK_VERTICES[0]
            module._flip_add(vertices, cursor, 1, np.array((0., 0., 1., 0., 0., 0., 0.)), 0., 0., 1., 0., .2, 0,
                             0., 10, 20, 30, alpha, False)
            self.assertEqual(int(vertices[FLIPBOOK_VERTICES[0]]["alpha"]),
                             round(255 * min(1., max(0., alpha * 1.))), value)

    def test_pack_hit_rejects_too_many_puffs(self):
        hit = self.hits[0]
        crowded = SimpleNamespace(**{name: getattr(hit, name) for name in (
            "center", "back_angle", "size", "accent", "turn", "spikes", "ricochets", "pops", "shower",
            "overdrive")},
            puffs=hit.puffs[:1] * (MAX_PUFFS + 1))
        with self.assertRaises(ValueError):
            pack_hit(np.zeros(ROW_VALUES), crowded, 0.)


if __name__ == "__main__":
    unittest.main()
