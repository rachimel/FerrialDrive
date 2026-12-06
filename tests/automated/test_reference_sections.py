"""측정 단면 추출(reference_sections)과 윤곽 재표본·깊이 측정 인자 해석을 검사한다. numpy가 필요하다."""
import math
import unittest

import numpy as np

from Tools.blender_pipeline.measure_depth import parse_exclude
from Tools.blender_pipeline.model_panels import body_rings, fit_plane, polar_resample, resample_contour
from Tools.blender_pipeline.reference_sections import (convex_hull, gaussian_tracks, inset_polygon, interp_window, align_ring, part_block_points, part_loft_sections, x_window, part_sections, reduce_corners, simplify_closed,
                                                       slice_contour, smooth_sections)


def area(poly):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1])) / 2


class ResampleContourTests(unittest.TestCase):
    def test_starts_on_plus_x_and_is_counter_clockwise(self):
        square = [(1, 1), (1, -1), (-1, -1), (-1, 1)]  # 시계 방향 입력
        ring = resample_contour(square, 8)
        self.assertEqual(len(ring), 8)
        self.assertAlmostEqual(ring[0][0], 1); self.assertAlmostEqual(ring[0][1], 0)
        self.assertGreater(area(ring), 0)
        self.assertGreater(ring[1][1], ring[0][1])  # +x에서 +y 쪽으로 진행

    def test_body_rings_accept_measured_points(self):
        rings = body_rings([{'z': 0, 'points': [(1, 1), (-1, 1), (-1, -1), (1, -1)]},
                            {'z': 1, 'x': [-1, 1], 'y': [-1, 1]}], points=16)
        self.assertEqual([len(r) for r in rings], [16, 16])
        self.assertEqual(rings[0][0][2], 0)


class SliceContourTests(unittest.TestCase):
    ys = np.round(np.arange(0, 1.01, .1), 3)

    def test_contour_from_front_and_back_rows(self):
        front = np.where((self.ys >= .2) & (self.ys <= .6), .3, np.nan)
        back = np.where((self.ys >= .2) & (self.ys <= .6), -.2, np.nan)
        poly = slice_contour(front, back, self.ys, (0, 1))
        self.assertEqual(len(poly), 10)
        self.assertEqual(poly[0], (.3, .2)); self.assertEqual(poly[-1], (-.2, .2))
        self.assertAlmostEqual(abs(area(poly)), .5 * .4)

    def test_window_and_missing_rows(self):
        front = np.full_like(self.ys, .3); back = np.full_like(self.ys, -.2)
        poly = slice_contour(front, back, self.ys, (.45, .75))
        self.assertAlmostEqual(min(p[1] for p in poly), .5); self.assertAlmostEqual(max(p[1] for p in poly), .7)
        self.assertIsNone(slice_contour(np.full_like(self.ys, np.nan), back, self.ys, (0, 1)))

    def test_inset_shrinks_counter_clockwise_polygon(self):
        sq = [(1, -1), (1, 1), (-1, 1), (-1, -1)]
        small = inset_polygon(sq, .1)
        self.assertLess(area(small), area(sq))
        self.assertAlmostEqual(small[0][0], .9); self.assertAlmostEqual(small[0][1], -.9)

    def test_miter_limit_keeps_wedge_tip(self):
        wedge = [(0, -.1), (1, 0), (0, .1)]                 # 앞(+x)으로 뾰족한 쐐기
        long_tip = max(p[0] for p in inset_polygon(wedge, .02))
        short_tip = max(p[0] for p in inset_polygon(wedge, .02, miter_limit=1))
        self.assertAlmostEqual(long_tip, 1 - .06, places=6)  # 기본 한도 3배
        self.assertAlmostEqual(short_tip, 1 - .02, places=6)

    def test_window_interpolation_and_part_sections(self):
        self.assertEqual(interp_window([[0, 0, 1], [2, 1, 3]], 1), (.5, 2.0))
        zs = np.round(np.arange(0, 1.01, .02), 3)
        ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.tile(np.where(np.abs(ys) <= .5, .4, np.nan), (len(zs), 1))
        back = np.tile(np.where(np.abs(ys) <= .5, -.4, np.nan), (len(zs), 1))
        data = {'zs': zs, 'ys': ys, 'front': front, 'back': back}
        out = part_sections(data, {'name': 'Box', 'z': [.2, .4], 'dz': .1, 'y': [[0, -1, 1]], 'inset': .05, 'points': 16})
        self.assertEqual([s['z'] for s in out], [.2, .3, .4])
        xs = [p[0] for p in out[0]['points']]
        self.assertAlmostEqual(max(xs), .35, places=3)
        with self.assertRaises(ValueError):
            part_sections(data, {'name': 'Empty', 'z': [.2, .2], 'y': [[0, .8, 1]]})


class BlockPointsTests(unittest.TestCase):
    def test_simplify_keeps_square_corners(self):
        sq = [(x / 10, 0) for x in range(10)] + [(1, y / 10) for y in range(10)] +              [(1 - x / 10, 1) for x in range(10)] + [(0, 1 - y / 10) for y in range(10)]
        out = simplify_closed(sq, .01)
        self.assertEqual(sorted((round(x, 6), round(y, 6)) for x, y in out), [(0, 0), (0, 1), (1, 0), (1, 1)])

    def test_block_points_from_box_depth(self):
        zs = np.round(np.arange(0, 1.01, .02), 3); ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.tile(np.where(np.abs(ys) <= .5, .4, np.nan), (len(zs), 1))
        back = np.tile(np.where(np.abs(ys) <= .5, -.4, np.nan), (len(zs), 1))
        pts = part_block_points({'zs': zs, 'ys': ys, 'front': front, 'back': back},
                                {'name': 'Box', 'z': [.2, .4], 'dz': .2, 'y': [[0, -1, 1]]})
        self.assertEqual(len(pts), 8)                       # 높이 2개 × 사각 꼭짓점 4개
        self.assertEqual({p[2] for p in pts}, {.2, .4})


class LoftSectionTests(unittest.TestCase):
    def test_reduce_keeps_corners_of_dense_square(self):
        sq = [(x / 10, 0) for x in range(10)] + [(1, y / 10) for y in range(10)] + \
             [(1 - x / 10, 1) for x in range(10)] + [(0, 1 - y / 10) for y in range(10)]
        self.assertEqual(sorted(reduce_corners(sq, 4)), [(0, 0), (0, 1), (1, 0), (1, 1)])

    def test_reduce_pads_small_section(self):
        tri = [(0, 0), (1, 0), (0, 1)]
        out = reduce_corners(tri, 5)
        self.assertEqual(len(out), 5)
        self.assertTrue(set(tri) <= set(out))

    def test_align_ring_finds_shift(self):
        prev = [(1, 0), (0, 1), (-1, 0), (0, -1)]
        ring = [(0, -1.1), (1.1, 0), (0, 1.1), (-1.1, 0)]
        self.assertEqual(align_ring(prev, ring)[0], (1.1, 0))

    def test_loft_sections_have_matching_corners(self):
        zs = np.round(np.arange(0, 1.01, .02), 3); ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.array([np.where(np.abs(ys) <= .3 + .2 * z, .4, np.nan) for z in zs])   # 위로 넓어지는 상자
        back = np.array([np.where(np.abs(ys) <= .3 + .2 * z, -.4, np.nan) for z in zs])
        out = part_loft_sections({'zs': zs, 'ys': ys, 'front': front, 'back': back},
                                 {'name': 'B', 'z': [.2, .6], 'dz': .2, 'y': [[0, -1, 1]], 'corners': 4, 'track_smooth': 1})
        self.assertEqual([len(s['points']) for s in out], [4, 4, 4])
        for a, b in zip(out[0]['points'], out[2]['points']):     # 같은 번호는 같은 모서리(부호 유지)
            self.assertEqual(np.sign(a[1]), np.sign(b[1])); self.assertEqual(np.sign(a[0]), np.sign(b[0]))

    def test_end_taper_adds_shrunken_tip(self):
        zs = np.round(np.arange(0, 1.01, .02), 3); ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.tile(np.where(np.abs(ys) <= .5, .4, np.nan), (len(zs), 1))
        back = np.tile(np.where(np.abs(ys) <= .5, -.4, np.nan), (len(zs), 1))
        out = part_loft_sections({'zs': zs, 'ys': ys, 'front': front, 'back': back},
                                 {'name': 'B', 'z': [.3, .5], 'dz': .1, 'y': [[0, -1, 1]], 'corners': 4, 'track_smooth': 1,
                                  'end_taper': {'bottom': [.1, .2]}})
        self.assertEqual(out[0]['z'], .2)
        self.assertLess(max(abs(p[1]) for p in out[0]['points']), .11)

    def test_track_median_removes_single_jump(self):
        zs = np.round(np.arange(0, 1.01, .02), 3); ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.tile(np.where(np.abs(ys) <= .5, .4, np.nan), (len(zs), 1))
        back = np.tile(np.where(np.abs(ys) <= .5, -.4, np.nan), (len(zs), 1))
        front[25] = np.where(np.abs(ys) <= .5, .7, np.nan)         # z 0.5 한 단면만 튄다
        out = part_loft_sections({'zs': zs, 'ys': ys, 'front': front, 'back': back},
                                 {'name': 'B', 'z': [.3, .7], 'dz': .1, 'y': [[0, -1, 1]], 'corners': 4,
                                  'track_median': 3, 'track_smooth': 1})
        self.assertAlmostEqual(max(p[0] for p in out[2]['points']), .4, places=3)

    def test_end_taper_per_axis_narrows_width_only(self):
        zs = np.round(np.arange(0, 1.01, .02), 3); ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.tile(np.where(np.abs(ys) <= .5, .4, np.nan), (len(zs), 1))
        back = np.tile(np.where(np.abs(ys) <= .5, -.4, np.nan), (len(zs), 1))
        out = part_loft_sections({'zs': zs, 'ys': ys, 'front': front, 'back': back},
                                 {'name': 'B', 'z': [.3, .5], 'dz': .1, 'y': [[0, -1, 1]], 'corners': 4, 'track_smooth': 1,
                                  'end_taper': {'bottom': [.1, 1.0, .1]}})
        tip = out[0]['points']
        self.assertLess(max(abs(p[1]) for p in tip), .06)
        self.assertGreater(max(abs(p[0]) for p in tip), .35)

    def test_track_fit_follows_linear_taper(self):
        zs = np.round(np.arange(0, 1.01, .02), 3); ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.array([np.where(np.abs(ys) <= .3 + .2 * z, .4, np.nan) for z in zs])
        back = np.array([np.where(np.abs(ys) <= .3 + .2 * z, -.4, np.nan) for z in zs])
        out = part_loft_sections({'zs': zs, 'ys': ys, 'front': front, 'back': back},
                                 {'name': 'B', 'z': [.2, .8], 'dz': .1, 'y': [[0, -1, 1]], 'corners': 4, 'track_fit': 1, 'track_smooth': 1})
        widths = [max(p[1] for p in s['points']) for s in out]
        for z, w in zip([s['z'] for s in out], widths):
            self.assertAlmostEqual(w, .3 + .2 * z, delta=.025)


class LoftFinishTests(unittest.TestCase):
    """모서리 로프트 마감: 균등 재표본·볼록 껍질·높이 가우시안."""

    def test_resample_gives_fixed_count_and_front_start(self):
        zs = np.round(np.arange(0, 1.01, .02), 3); ys = np.round(np.arange(-1, 1.01, .02), 3)
        front = np.tile(np.where(np.abs(ys) <= .5, .4, np.nan), (len(zs), 1))
        back = np.tile(np.where(np.abs(ys) <= .5, -.4, np.nan), (len(zs), 1))
        out = part_loft_sections({'zs': zs, 'ys': ys, 'front': front, 'back': back},
                                 {'name': 'B', 'z': [.2, .6], 'dz': .1, 'y': [[0, -1, 1]], 'corners': 4, 'track_smooth': 1,
                                  'resample': 12})
        self.assertTrue(all(len(s['points']) == 12 for s in out))
        for s in out:   # 모든 높이가 +x 쪽 같은 위치에서 시작한다(꼬임 없음)
            self.assertAlmostEqual(s['points'][0][0], .4, places=3); self.assertAlmostEqual(s['points'][0][1], 0, places=2)

    def test_convex_hull_drops_dent(self):
        dented = [(1, 0), (.5, .2), (0, 0), (0, 1), (1, 1)]   # 아래 변 가운데가 안으로 든 오목점
        hull = convex_hull(dented)
        self.assertNotIn((.5, .2), hull)
        self.assertEqual(len(hull), 4)

    def test_gaussian_tracks_flattens_bump_keeps_slope(self):
        secs = [{'z': round(z, 2), 'points': [[.4 + .2 * z + (.05 if abs(z - .5) < .01 else 0), 0], [-.4, 0], [0, .3]]}
                for z in np.arange(0, 1.01, .05)]
        out = gaussian_tracks(secs, .1)
        mid = [s for s in out if s['z'] == .5][0]['points'][0][0]
        self.assertLess(abs(mid - (.4 + .2 * .5)), .02)                      # 한 단면 혹은 펴진다
        self.assertAlmostEqual(out[5]['points'][0][0], .4 + .2 * .25, delta=.01)   # 완만한 기울기는 남는다


class XWindowTests(unittest.TestCase):
    def test_keyed_x_window_interpolates(self):
        self.assertEqual(x_window({'x': [-1, 1]}, 3), [-1, 1])
        self.assertIsNone(x_window({}, 3))
        lo, hi = x_window({'x': [[0, -1, .4], [2, -1, .8]]}, 1)
        self.assertAlmostEqual(lo, -1); self.assertAlmostEqual(hi, .6)


class PolarResampleTests(unittest.TestCase):
    def test_square_directions(self):
        ring = polar_resample([(1, 1), (-1, 1), (-1, -1), (1, -1)], 8)
        self.assertAlmostEqual(ring[0][0], 1); self.assertAlmostEqual(ring[0][1], 0)
        self.assertAlmostEqual(ring[2][0], 0); self.assertAlmostEqual(ring[2][1], 1)
        self.assertAlmostEqual(ring[1][0], 1); self.assertAlmostEqual(ring[1][1], 1)

    def test_l_shape_falls_back_to_hull(self):
        # 얇은 L자는 무게중심이 윤곽 밖이다 → 볼록 껍질 위 점으로 재표본
        l_shape = [(0, 0), (3, 0), (3, .2), (.2, .2), (.2, 3), (0, 3)]
        ring = polar_resample(l_shape, 16)
        self.assertEqual(len(ring), 16)
        for x, y in ring:  # 껍질: x>=0, y>=0, x+y<=3.2 (꼭짓점 (3,.2)-(.2,3) 변 위 포함)
            self.assertGreaterEqual(x, -1e-9); self.assertGreaterEqual(y, -1e-9)
            self.assertLessEqual(x + y, 3.2 + 1e-9)

    def test_measured_rings_are_kept_when_count_matches(self):
        pts = polar_resample([(1, 1), (-1, 1), (-1, -1), (1, -1)], 8)
        ring = body_rings([{'z': 0, 'points': pts}, {'z': 1, 'points': pts}], points=8)[0]
        self.assertEqual([(round(x, 9), round(y, 9)) for x, y, _ in ring], [(round(x, 9), round(y, 9)) for x, y in pts])


class SmoothSectionsTests(unittest.TestCase):
    def test_smoothing_removes_single_spike_and_keeps_circle(self):
        n = 16
        circle = [(math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n)) for i in range(n)]
        spiky = [list(p) for p in circle]
        spiky[4] = [p * 1.6 for p in spiky[4]]
        secs = [{'z': z, 'points': circle} for z in (0, .1)] + [{'z': .2, 'points': spiky}] + [{'z': z, 'points': circle} for z in (.3, .4)]
        out = smooth_sections(secs, 3, 3)
        r_spike = math.hypot(*out[2]['points'][4])
        self.assertLess(r_spike, 1.2)                       # 튀는 점이 줄어든다
        self.assertAlmostEqual(math.hypot(*out[0]['points'][10]), 1, places=6)  # 영향 없는 곳은 그대로
        self.assertEqual([s['z'] for s in out], [0, .1, .2, .3, .4])

    def test_smoothing_keeps_asymmetric_shape_without_noise(self):
        poly = [(.6, -.3), (.6, .5), (-.4, .5), (-.4, -.3), (.1, -.5)]
        ring = polar_resample(poly, 24)
        secs = [{'z': z, 'points': ring} for z in (0, .1, .2)]
        out = smooth_sections(secs, 1, 3)
        for a, b in zip(out[1]['points'], ring):
            self.assertAlmostEqual(a[0], b[0], places=9); self.assertAlmostEqual(a[1], b[1], places=9)


class FitPlaneTests(unittest.TestCase):
    def test_plane_through_tilted_points(self):
        pts = [(x, y, .5 * x + 2) for x in (0, 1, 2) for y in (0, 1, 3)]
        n, c = fit_plane(pts)
        n = n / np.linalg.norm(n)
        self.assertAlmostEqual(abs(np.dot(n, [-.5, 0, 1]) / np.linalg.norm([-.5, 0, 1])), 1, places=9)
        self.assertAlmostEqual(c[2], .5 * c[0] + 2, places=9)


class MeasureDepthArgsTests(unittest.TestCase):
    def test_exclude_rules(self):
        self.assertEqual(parse_exclude('y>0.2,z>6.85,x<-0.6'), [(1, '>', .2), (2, '>', 6.85), (0, '<', -.6)])
        self.assertEqual(parse_exclude(''), [])
        with self.assertRaises(ValueError):
            parse_exclude('w>1')


if __name__ == '__main__':
    unittest.main()
