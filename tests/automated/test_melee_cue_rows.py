"""PrimitiveBatch 행 블록·원 벡터화와 근접 예고 섬광의 행 바이트 동일성을 확인한다."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from ferrial_drive.combat.attack_telegraph import cue_glint
from ferrial_drive.combat.encounter_view import EncounterView, MELEE_CUE_BURST_SECONDS, MELEE_CUE_COLOR
from ferrial_drive.rendering import primitive_batch
from ferrial_drive.rendering.primitive_batch import INSTANCE_ROW, PrimitiveBatch, _circle_points
from ferrial_drive.ui.pico_renderer import PicoRenderer


def make_batch(backend="batched"):
    renderer = SimpleNamespace(pico=object(), rgba=PicoRenderer.rgba)
    with patch.object(primitive_batch, "HudBatchQueue"):
        batch = PrimitiveBatch(renderer, backend=backend)
    # frame() 밖에서 쓰므로 통계 초기값을 frame()과 같게 둔다.
    batch.stats = dict(backend=backend, primitives=0, geometry_submits=0, text_submits=0,
                       instance_upload_bytes=0, buffer_allocations=0)
    return batch


def reference_circle(batch, x, y, radius, color, opacity=1):
    """벡터화 이전의 Python 루프 구현(참조)."""
    segments = max(24, round(radius * 2))
    end = batch.count + segments
    if end > batch.capacity:
        batch._reserve(end)
    points = iter(_circle_points(segments))
    u, v = next(points)
    first_x, first_y = round(x + u * radius) + .5, round(y + v * radius) + .5
    r, g, b, a = batch.renderer.rgba(color, opacity)
    rgba = r / 255, g / 255, b / 255, a / 255
    offset = batch.count * INSTANCE_ROW.size
    for u, v in points:
        second_x, second_y = round(x + u * radius) + .5, round(y + v * radius) + .5
        INSTANCE_ROW.pack_into(batch.data, offset, first_x, first_y, second_x, second_y, *rgba, 1)
        offset += INSTANCE_ROW.size
        first_x, first_y = second_x, second_y
    batch.count = end
    batch.stats['primitives'] += segments


def reference_melee_cues(view, encounter, zoom):
    """행 블록 이전의 _draw_melee_cues(참조). 화면 밖 컬링 없음."""
    r = view.primitives
    for enemy in encounter.melee_cues() if view.show_melee_cues else ():
        profile = enemy.profile
        burst, fade = cue_glint(profile, enemy.remaining_seconds, MELEE_CUE_BURST_SECONDS)
        if fade <= 0:
            continue
        size = (.45 + .55 * fade) * zoom
        x, foot = view.point(enemy.position_m)
        y = foot + view._head_offset_pixels(profile) * zoom
        reach = (34 + 76 * burst) * size
        for offset in (-2, -1, 0, 1, 2):
            opacity = (1 - .3 * abs(offset)) * fade
            length = reach * (1 - .22 * abs(offset))
            r.line(x - length, y + offset, x + length, y + offset, MELEE_CUE_COLOR, opacity)
            r.line(x + offset, y - length * .4, x + offset, y + length * .4, MELEE_CUE_COLOR, opacity)
        reference_circle(r, x, y, (11 + 17 * burst) * size, MELEE_CUE_COLOR, (.6 + .3 * burst) * fade)
        reference_circle(r, x, y, (4 + 7 * burst) * size, "#FFFFFF", fade)


class FakeView(EncounterView):
    def __init__(self, primitives, show=True):
        self.primitives = primitives
        self.show_melee_cues = show

    def point(self, position):
        return position

    def _head_offset_pixels(self, profile):
        return -profile.head


PROFILE = SimpleNamespace(cue_lead_seconds=.5, head=70)


def fake_encounter(placements):
    """placements: (x, 접지 y, 남은 초) 목록."""
    enemies = [SimpleNamespace(profile=PROFILE, remaining_seconds=remaining, position_m=(x, y))
               for x, y, remaining in placements]
    return SimpleNamespace(melee_cues=lambda: enemies)


def used_bytes(batch):
    return bytes(batch.data)[:batch.count * INSTANCE_ROW.size]


def row_set(batch):
    return np.frombuffer(batch.data, dtype=np.float32).reshape(-1, 12)[:batch.count].copy()


class CircleRowTests(unittest.TestCase):
    def test_circle_rows_are_byte_identical_to_python_loop(self):
        cases = [(64.3, 40.7, 3.2, "#FF4A32", .5), (100, 100, 12.5, "#FFFFFF", 1), (-5.5, 7.5, 28.0, "#102030", .31),
                 (33.5, 33.5, 27.99, "#FF0000", 0), (200.25, 90.75, 5.5, "#00FF00", 1.4),
                 (10.5, 10.5, 40.5, "#123456", .999), (0, 0, 0.25, "#FFFFFF", .2)]
        new, old = make_batch(), make_batch()
        for case in cases * 3:
            new.circle(*case)
            reference_circle(old, *case)
        self.assertEqual(new.count, old.count)
        self.assertEqual(used_bytes(new), used_bytes(old))
        self.assertEqual(new.stats['primitives'], old.stats['primitives'])

    def test_circle_rounding_ties_follow_half_even(self):
        new, old = make_batch(), make_batch()
        for x in np.arange(0, 6, .5):
            new.circle(float(x), float(x) + .5, 2.5, "#FFFFFF")
            reference_circle(old, float(x), float(x) + .5, 2.5, "#FFFFFF")
        self.assertEqual(used_bytes(new), used_bytes(old))

    def test_rgba_columns_match_renderer_rgba(self):
        batch = make_batch()
        opacities = [0, .001, .5, .499, 1, 1.7, -.3, .6 * .7, .9 * .333]
        columns = batch.rgba_columns("#FF4A32", opacities)
        for opacity, column in zip(opacities, columns):
            r, g, b, a = batch.renderer.rgba("#FF4A32", opacity)
            expected = np.array((r / 255, g / 255, b / 255, a / 255), dtype=np.float32)
            np.testing.assert_array_equal(column.astype(np.float32), expected)


class AppendRowsTests(unittest.TestCase):
    def test_append_rows_grows_capacity_and_counts_primitives(self):
        batch = make_batch()
        rows = np.arange(1500 * 12, dtype=np.float32).reshape(1500, 12)
        batch.append_rows(rows[:3])
        self.assertEqual((batch.capacity, batch.stats['buffer_allocations']), (1024, 1))
        batch.append_rows(rows[3:1100])
        self.assertEqual((batch.capacity, batch.stats['buffer_allocations']), (2048, 2))
        batch.append_rows(rows[1100:])
        self.assertEqual((batch.capacity, batch.count, batch.stats['primitives']), (2048, 1500, 1500))
        np.testing.assert_array_equal(row_set(batch), rows)
        batch.append_rows(rows[:0])
        self.assertEqual(batch.count, 1500)

    def test_append_rows_interleaves_with_line_and_circle_in_order(self):
        new, old = make_batch(), make_batch()
        new.line(1, 2, 3, 4, "#FF0000", .5)
        old.line(1, 2, 3, 4, "#FF0000", .5)
        new.append_rows(row_set(old))
        new.circle(20, 20, 4, "#FFFFFF")
        old.line(1, 2, 3, 4, "#FF0000", .5)
        reference_circle(old, 20, 20, 4, "#FFFFFF")
        self.assertEqual(used_bytes(new), used_bytes(old))

    def test_immediate_backend_rejects_row_blocks(self):
        with self.assertRaises(ValueError):
            make_batch("immediate").append_rows(np.zeros((1, 12), dtype=np.float32))


class MeleeCueRowTests(unittest.TestCase):
    ZOOM_CASES = (.6, 1, 1.7)
    SIZE = (400, 300)

    def run_both(self, placements, zoom, size=SIZE, show=True):
        encounter = fake_encounter(placements)
        new_view, old_view = FakeView(make_batch(), show), FakeView(make_batch(), show)
        new_view._draw_melee_cues(encounter, zoom, size)
        reference_melee_cues(old_view, encounter, zoom)
        return new_view.primitives, old_view.primitives

    def test_on_screen_enemies_match_reference_bytes(self):
        placements = [(120.4, 180.2, .5), (200, 150, .45), (260.7, 90.1, .3), (50.5, 250, .1),
                      (300, 200, .02), (330.2, 40.9, .49), (150.5, 120.5, .25), (90, 90, .0)]
        for zoom in self.ZOOM_CASES:
            new, old = self.run_both(placements, zoom)
            self.assertGreater(old.count, 0)
            self.assertEqual(new.count, old.count)
            self.assertEqual(used_bytes(new), used_bytes(old))
            self.assertEqual(new.stats['primitives'], old.stats['primitives'])

    def test_no_enemy_or_hidden_cues_add_no_rows(self):
        new, old = self.run_both([], 1)
        self.assertEqual((new.count, old.count), (0, 0))
        new, _ = self.run_both([(100, 100, .4)], 1, show=False)
        self.assertEqual(new.count, 0)

    def test_without_window_size_nothing_is_culled(self):
        encounter = fake_encounter([(-900, 100, .4), (100, 100, .4)])
        new_view, old_view = FakeView(make_batch()), FakeView(make_batch())
        new_view._draw_melee_cues(encounter, 1)
        reference_melee_cues(old_view, encounter, 1)
        self.assertEqual(used_bytes(new_view.primitives), used_bytes(old_view.primitives))

    def test_fully_offscreen_enemies_are_culled_and_visible_rows_unchanged(self):
        width, height = self.SIZE
        screen = [(100, 100, .45), (320, 220, .3)]
        outside = [(-400, 100, .45), (width + 400, 100, .45), (100, -400, .45), (100, height + 500, .45)]
        for zoom in self.ZOOM_CASES:
            mixed = [screen[0], outside[0], outside[1], screen[1], outside[2], outside[3]]
            new, full = self.run_both(mixed, zoom)
            only_screen, reference = self.run_both(screen, zoom)
            self.assertEqual(used_bytes(new), used_bytes(only_screen))
            self.assertEqual(used_bytes(new), used_bytes(reference))
            self.assertGreater(full.count, new.count)

    def test_culled_geometry_never_touches_canvas(self):
        """컬링된 적의 모든 행은 캔버스 밖이다(선 굵기·끝 정사각형의 1px 여유 포함)."""
        width, height = self.SIZE
        culled = 0
        for zoom in self.ZOOM_CASES:
            for remaining in np.linspace(.01, .5, 8):
                for x in range(-500, width + 500, 37):
                    for y in (-300, -60, 100, height + 30, height + 300):
                        new, old = self.run_both([(x, y, float(remaining))], zoom)
                        if new.count == old.count:
                            self.assertEqual(used_bytes(new), used_bytes(old))
                            continue
                        culled += 1
                        self.assertEqual(new.count, 0)
                        rows = row_set(old)
                        horizontal = (rows[:, [0, 2]] + 1 < 0) | (rows[:, [0, 2]] - 1 > width)
                        vertical = (rows[:, [1, 3]] + 1 < 0) | (rows[:, [1, 3]] - 1 > height)
                        self.assertTrue((horizontal.all(axis=1) | vertical.all(axis=1)).all())
        self.assertGreater(culled, 0)

    def test_border_enemies_are_kept(self):
        width, height = self.SIZE
        for zoom in self.ZOOM_CASES:
            for x, y in ((0, 0), (width, height), (-5, 150), (width + 5, 150), (200, -3)):
                new, old = self.run_both([(x, y + 70 * zoom, .45)], zoom)
                self.assertEqual(used_bytes(new), used_bytes(old))

    def test_immediate_backend_uses_original_calls_and_still_culls(self):
        calls = []
        renderer = SimpleNamespace(pico=object(), rgba=PicoRenderer.rgba,
                                   line=lambda *a: calls.append("line"), circle=lambda *a: calls.append("circle"))
        with patch.object(primitive_batch, "HudBatchQueue"):
            batch = PrimitiveBatch(renderer, backend="immediate")
        batch.stats = dict(primitives=0)
        encounter = fake_encounter([(100, 150, .4), (5000, 150, .4)])
        FakeView(batch)._draw_melee_cues(encounter, 1, self.SIZE)
        burst, fade = cue_glint(PROFILE, .4, MELEE_CUE_BURST_SECONDS)
        size = .45 + .55 * fade
        circle_lines = sum(max(24, round(radius * 2)) for radius in
                           ((11 + 17 * burst) * size, (4 + 7 * burst) * size))
        # 원은 PrimitiveBatch.circle의 즉시 경로가 line()으로 푼다.
        self.assertEqual(calls.count("line"), 10 + circle_lines)


if __name__ == "__main__":
    unittest.main()
