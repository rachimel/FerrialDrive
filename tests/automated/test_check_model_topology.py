"""토폴로지 검사(check_model_topology)의 순수 측정을 Blender 없이 기본 도형으로 검사한다."""
import math
import unittest

from Tools.blender_pipeline.check_model_topology import (face_categories, judge, measure_topology, normalize_request,
                                                         triangulate_face)


SHAPE_METRICS = ('ngons', 'needle_lt_10', 'needle_lt_20', 'poles', 'straight_border_points', 'crease', 'small_faces',
                 'density_jumps', 't_vertices', 'doubled_faces', 'flipped_faces', 'floating_vertices', 'nonmanifold_edges',
                 'warped_quads')


def shape_counts(result):
    return {key: result['counts'][key] for key in SHAPE_METRICS}


def cube():
    """한 변 1m 정육면체, 바깥 법선. 꼭짓점 번호 = x*4 + y*2 + z."""
    points = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return points, faces


def grid(nx, ny, size=1.0):
    """z=0 평면의 nx×ny 사각 격자(한 변 size m)."""
    points = [(i * size, j * size, 0.0) for j in range(ny + 1) for i in range(nx + 1)]
    faces = [(j * (nx + 1) + i, j * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i)
             for j in range(ny) for i in range(nx)]
    return points, faces


class MetricTests(unittest.TestCase):
    def test_clean_quad_has_no_findings(self):
        points, faces = grid(1, 1)
        result = measure_topology(points, faces)
        self.assertEqual(set(shape_counts(result).values()), {0})
        self.assertEqual(result['stats']['triangles'], 2)
        self.assertEqual(result['counts']['open_edges'], 4)
        self.assertEqual(result['counts']['uv_missing'], 1)            # UV를 주지 않으면 UV 없음
        self.assertIsNone(result['counts']['sharp_not_seam'])
        self.assertIsNone(result['counts']['internal_faces'])          # 요청하지 않으면 재지 않는다

    def test_grid_border_midpoints_are_straight_points(self):
        # 정의상 격자 판의 테두리 중간 점(3×3 격자는 변마다 2개)도 일직선 테두리 점이다
        result = measure_topology(*grid(3, 3))
        self.assertEqual(result['counts']['straight_border_points'], 8)
        self.assertEqual({k: v for k, v in shape_counts(result).items() if k != 'straight_border_points'},
                         dict.fromkeys([k for k in SHAPE_METRICS if k != 'straight_border_points'], 0))

    def test_hexagon_is_ngon(self):
        points = [(math.cos(k * math.pi / 3), math.sin(k * math.pi / 3), 0.0) for k in range(6)]
        result = measure_topology(points, [tuple(range(6))])
        self.assertEqual(result['counts']['ngons'], 1)
        self.assertEqual(result['stats']['max_sides'], 6)
        self.assertEqual(result['stats']['triangles'], 4)
        self.assertEqual(judge('Hex', result['counts'], {'ngons': 0}, {'ngons': 'error'})[0], ['ngons:Hex:1'])

    def test_needle_triangle_and_thin_quad(self):
        # 최소각 약 5.7°(10° 미만), 약 14°(10~20°), 길쭉한 사각형(어느 대각선으로 나눠도 바늘)
        points = [(0, 0, 0), (1, 0, 0), (0.5, 0.05, 0), (3, 0, 0), (4, 0, 0), (3.5, 0.125, 0),
                  (6, 0, 0), (7, 0, 0), (7, 0.05, 0), (6, 0.05, 0)]
        result = measure_topology(points, [(0, 1, 2), (3, 4, 5), (6, 7, 8, 9)])
        self.assertEqual(result['faces']['needle_lt_10'], [0, 2])
        self.assertEqual(result['faces']['needle_lt_20'], [0, 1, 2])

    def test_quad_split_picks_better_diagonal(self):
        points = [(0, 0, 0), (4, 0, 0), (4.2, 1, 0), (0, 1, 0)]
        tris = triangulate_face(points, (0, 1, 2, 3))
        self.assertEqual(len(tris), 2)
        self.assertGreater(measure_topology(points, [(0, 1, 2, 3)])['stats']['min_angle_deg'], 10)

    def test_fan_pole(self):
        n = 10
        points = [(0.0, 0.0, 0.0)] + [(math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n), 0.0) for k in range(n)]
        faces = [(0, 1 + k, 1 + (k + 1) % n) for k in range(n)]
        result = measure_topology(points, faces)
        self.assertEqual(result['vertices']['poles'], [0])
        self.assertEqual(measure_topology(points, faces, thresholds={'pole_faces': 11})['counts']['poles'], 0)

    def test_straight_border_point(self):
        # 사각형 판의 아래 테두리 중간에 점 하나(일직선), 판은 삼각형 3개
        points = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0)]
        faces = [(0, 1, 4), (1, 3, 4), (1, 2, 3)]
        result = measure_topology(points, faces)
        self.assertEqual(result['vertices']['straight'], [1])
        # 테두리 점을 살짝 들어 올려 꺾으면(약 11°) 허용각 3° 밖
        bent = list(points)
        bent[1] = (1, 0.1, 0)
        self.assertEqual(measure_topology(bent, faces)['counts']['straight_border_points'], 0)

    def test_sharp_edges_make_panel_border(self):
        points, faces = grid(2, 1)
        sharp = [(1, 4)]   # 가운데 세로 변을 sharp로: 양끝 점(1, 4)은 테두리 변이 3개라 일직선 점이 아니다
        result = measure_topology(points, faces, sharp_edges=sharp)
        self.assertEqual(result['vertices']['straight'], [])
        self.assertEqual(result['stats']['sharp_edges'], 1)
        self.assertEqual(measure_topology(points, faces)['vertices']['straight'], [1, 4])

    def test_fold_crease_and_curved(self):
        # 2×2 판을 가운데 선(x=1)에서 8° 접는다 → 잔 꺾임 변 2개, 곡면 후보 아님
        angle = math.radians(8)
        points = [(min(x, 1) + max(x - 1, 0) * math.cos(angle), y, max(x - 1, 0) * math.sin(angle))
                  for y in range(3) for x in range(3)]
        _, faces = grid(2, 2)
        result = measure_topology(points, faces)
        self.assertEqual(result['counts']['crease'], 2)
        # sharp로 표시하면 판 경계라 잔 꺾임이 아니다
        self.assertEqual(measure_topology(points, faces, sharp_edges=[(1, 4), (4, 7)])['counts']['crease'], 0)
        # 1°와 20°는 범위 밖
        for degrees in (1, 20):
            a = math.radians(degrees)
            bent = [(min(x, 1) + max(x - 1, 0) * math.cos(a), y, max(x - 1, 0) * math.sin(a))
                    for y in range(3) for x in range(3)]
            self.assertEqual(measure_topology(bent, faces)['counts']['crease'], 0)

    def test_cylinder_strip_crease_unless_marked_curved(self):
        # 반지름 1, 10° 간격 원호 띠 6칸 → 안쪽 꺾임 변 5개(각 10°)
        n = 6
        points = [(math.cos(math.radians(10 * k)), math.sin(math.radians(10 * k)), z) for z in (0, 1) for k in range(n + 1)]
        faces = [(k, k + 1, n + 2 + k, n + 1 + k) for k in range(n)]
        result = measure_topology(points, faces)
        self.assertEqual(result['counts']['crease'], 5)               # 표시 없으면 곡면으로 추정하지 않는다
        marked = measure_topology(points, faces, curved_faces=range(n))
        self.assertEqual(marked['counts']['crease'], 0)
        self.assertEqual(marked['stats']['crease_in_curved_panel'], 5)

    def test_straight_point_at_curved_junction(self):
        # 곡면 판 표시 면과 평판 면이 열린 테두리의 일직선 점을 공유하면 따로 센다
        points, faces = grid(2, 1)
        result = measure_topology(points, faces, curved_faces=[0])
        self.assertEqual(result['vertices']['straight'], [1, 4])
        self.assertEqual(result['stats']['straight_at_curved_junction'], 2)
        self.assertEqual(measure_topology(points, faces, curved_faces=[0, 1])['stats']['straight_at_curved_junction'], 0)

    def test_small_face_and_density_jump(self):
        # 1m 판 옆에 5mm 폭 띠(0.005m² ≥ 1cm²), 띠 옆에 0.1mm 높이 삼각형 조각(0.5cm²)
        points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1.005, 0, 0), (1.005, 1, 0), (1.0051, 0.5, 0)]
        faces = [(0, 1, 2, 3), (1, 4, 5, 2), (4, 6, 5)]
        result = measure_topology(points, faces)
        self.assertEqual(result['faces']['small_faces'], [2])
        self.assertEqual(result['counts']['density_jumps'], 2)       # 판-띠(비 200), 띠-조각(비 100)
        self.assertEqual(measure_topology(points, faces, thresholds={'density_ratio': 1000})['counts']['density_jumps'], 0)

    def test_floating_vertex_and_nonmanifold_edge(self):
        points, faces = grid(1, 1)
        self.assertEqual(measure_topology(points + [(5, 5, 5)], faces)['vertices']['floating_vertices'], [4])
        # 변 (0, 1) 하나에 면 셋
        fin = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1, 0, 1), (0, 0, 1), (1, -1, 0), (0, -1, 0)]
        result = measure_topology(fin, [(0, 1, 2, 3), (1, 0, 5, 4), (0, 1, 6, 7)])
        self.assertEqual(result['edges']['nonmanifold_edges'], [(0, 1)])

    def test_doubled_faces(self):
        points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 0), (1, 0, 0), (0, 1, 0)]
        same_index = measure_topology(points, [(0, 1, 2), (2, 1, 0)])
        self.assertEqual(same_index['faces']['doubled_faces'], [1])
        same_place = measure_topology(points, [(0, 1, 2), (3, 4, 5)])       # 다른 꼭짓점, 같은 위치
        self.assertEqual(same_place['faces']['doubled_faces'], [1])
        moved = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 0.001), (1, 0, 0.001), (0, 1, 0.001)]
        self.assertEqual(measure_topology(moved, [(0, 1, 2), (3, 4, 5)])['counts']['doubled_faces'], 0)

    def test_flipped_face(self):
        points, faces = grid(3, 1)
        faces[1] = tuple(reversed(faces[1]))
        result = measure_topology(points, faces)
        self.assertEqual(result['faces']['flipped_faces'], [1])
        self.assertEqual(result['stats']['inconsistent_winding_edges'], 2)
        self.assertEqual(measure_topology(*cube())['counts']['flipped_faces'], 0)

    def test_t_vertex(self):
        # 왼쪽 큰 판의 오른쪽 변(1-2) 중간에 오른쪽 두 판의 꼭짓점 6이 놓였지만 연결되지 않았다
        points = [(0, 0, 0), (1, 0, 0), (1, 2, 0), (0, 2, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0), (2, 2, 0)]
        faces = [(0, 1, 2, 3), (1, 4, 5, 6), (6, 5, 7, 2)]
        self.assertEqual(measure_topology(points, faces)['vertices']['t_vertices'], [6])
        apart = list(points)
        apart[6] = (1.01, 1, 0)                                          # 1cm 떨어지면 허용 거리 밖
        self.assertEqual(measure_topology(apart, faces)['counts']['t_vertices'], 0)
        joined = [(0, 1, 6, 2, 3), (1, 4, 5, 6), (6, 5, 7, 2)]          # 연결하면 T자가 아니다(대신 5각)
        self.assertEqual(measure_topology(points, joined)['counts']['t_vertices'], 0)

    def test_internal_face(self):
        points, faces = cube()
        points = points + [(0.2, 0.2, 0.5), (0.8, 0.2, 0.5), (0.8, 0.8, 0.5), (0.2, 0.8, 0.5)]
        faces = faces + [(8, 9, 10, 11)]
        result = measure_topology(points, faces, internal=True)
        self.assertEqual(result['faces']['internal_faces'], [6])
        self.assertEqual(measure_topology(*cube(), internal=True)['counts']['internal_faces'], 0)

    def test_warped_quad(self):
        points = [(0, 0, 0), (1, 0, 0), (1, 1, 0.1), (0, 1, 0)]
        self.assertEqual(measure_topology(points, [(0, 1, 2, 3)])['faces']['warped_quads'], [0])
        self.assertEqual(measure_topology(points, [(0, 1, 2, 3)], thresholds={'warped_quad_deg': 20})['counts']['warped_quads'], 0)

    def test_render_vertices_and_seam_mismatch(self):
        points, faces = grid(2, 1)                                       # 꼭짓점 6, 가운데 변 (1, 4)
        uvs = [[points[v][:2] for v in f] for f in faces]
        plain = measure_topology(points, faces, face_uvs=uvs)
        self.assertEqual((plain['stats']['render_vertices'], plain['counts']['uv_missing']), (6, 0))
        self.assertEqual((plain['counts']['sharp_not_seam'], plain['counts']['seam_not_sharp']), (0, 0))
        sharp = measure_topology(points, faces, sharp_edges=[(1, 4)], face_uvs=uvs)
        self.assertEqual((sharp['stats']['render_vertices'], sharp['counts']['sharp_not_seam']), (8, 1))
        split_uvs = [uvs[0], [(u + 0.5, v) for u, v in uvs[1]]]           # 오른쪽 판 UV를 떼어 이음을 만든다
        seam = measure_topology(points, faces, face_uvs=split_uvs)
        self.assertEqual((seam['stats']['render_vertices'], seam['counts']['seam_not_sharp']), (8, 1))
        both = measure_topology(points, faces, sharp_edges=[(1, 4)], face_uvs=split_uvs)
        self.assertEqual((both['stats']['render_vertices'], both['counts']['sharp_not_seam'],
                          both['counts']['seam_not_sharp']), (8, 0, 0))   # 경계를 맞추면 복제가 한 번
        material = measure_topology(points, faces, face_uvs=uvs, face_materials=[0, 1])
        self.assertEqual((material['stats']['render_vertices'], material['stats']['material_border_edges']), (8, 1))
        flat = measure_topology(points, faces, face_uvs=uvs, flat_faces=[0])
        self.assertEqual((flat['stats']['render_vertices'], flat['counts']['sharp_not_seam']), (8, 1))
        with self.assertRaises(ValueError):
            measure_topology(points, faces, face_uvs=[uvs[0]])

    def test_face_categories_priority(self):
        points = [(0, 0, 0), (1, 0, 0), (0.5, 0.01, 0), (2, 0, 0), (3, 0, 0), (3, 1, 0), (2.5, 1.5, 0), (2, 1, 0)]
        faces = [(0, 1, 2), (3, 4, 5, 6, 7)]
        result = measure_topology(points, faces)
        self.assertEqual(face_categories(2, faces, result), ['needle', 'ngon'])
        flipped_points, flipped_faces = grid(3, 1)
        flipped_faces[1] = tuple(reversed(flipped_faces[1]))
        categories = face_categories(3, flipped_faces, measure_topology(flipped_points, flipped_faces))
        self.assertEqual(categories[1], 'manifold')

    def test_input_errors(self):
        with self.assertRaises(ValueError):
            measure_topology([(0, 0, 0), (1, 0, 0)], [(0, 1)])
        with self.assertRaises(ValueError):
            measure_topology([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 3)])
        with self.assertRaises(ValueError):
            measure_topology([(0, 0, 0), (1, 0, 0), (0, float('nan'), 0)], [(0, 1, 2)])
        with self.assertRaises(ValueError):
            measure_topology([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 1)])
        with self.assertRaises(ValueError):
            measure_topology([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], thresholds={'crease_min_deg': 20})


class RequestTests(unittest.TestCase):
    def test_defaults_and_overrides(self):
        request = normalize_request({'name_patterns': ['*__RT'], 'thresholds': {'needle_deg': 5},
                                     'severity': {'needle_lt_10': 'error'}, 'limits': {'crease': 10}})
        self.assertEqual(request['thresholds']['needle_deg'], 5)
        self.assertEqual(request['severity']['needle_lt_10'], 'error')
        self.assertEqual(request['severity']['ngons'], 'error')
        self.assertEqual(request['mesh_source'], 'original')
        self.assertIsNone(request['render'])
        counts = dict.fromkeys(request['limits'], 0)
        counts.update(needle_lt_10=1, needle_lt_20=4, straight_border_points=2, crease=10, open_edges=40,
                      internal_faces=None, sharp_not_seam=None)
        errors, warnings = judge('A', counts, request['limits'], request['severity'])
        self.assertEqual(errors, ['needle_lt_10:A:1'])
        self.assertEqual(warnings, ['straight_border_points:A:2'])   # needle_lt_20·열린 변은 보고만, crease는 한도 안
        counts.update(needle_lt_10=0, t_vertices=1, uv_missing=1)
        errors, warnings = judge('A', counts, request['limits'], request['severity'])
        self.assertEqual(errors, ['t_vertices:A:1'])                  # 매니폴드 항목은 기본 오류
        self.assertEqual(warnings, ['straight_border_points:A:2', 'uv_missing:A:1'])
        relaxed = normalize_request({'severity': {'t_vertices': 'warning'}})
        self.assertEqual(relaxed['severity']['t_vertices'], 'warning')

    def test_bad_requests(self):
        bad = [{'unknown': 1}, {'mesh_source': 'final'}, {'severity': {'ngons': 'warning'}}, {'limits': {'ngons': 3}},
               {'thresholds': {'pole_faces': 2.5}}, {'render': {'output_dir': 'relative/dir'}},
               {'render': {'output_dir': 'C:/x', 'views': ['top']}}, {'objects': 'Body'},
               {'internal_faces': 'yes'}, {'uv_layer': ''}]
        for config in bad:
            with self.assertRaises(ValueError, msg=str(config)):
                normalize_request(config)


if __name__ == '__main__':
    unittest.main()
