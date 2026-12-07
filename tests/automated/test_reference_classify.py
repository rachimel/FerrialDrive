"""기준 메시 가져오기의 텍스처 다수결 재질 분류(classify) 순수 계산을 Blender 없이 검사한다."""
import unittest

from Tools.blender_pipeline.model_reference import (SAMPLE_POINTS, check_classify, check_reference_operation,
                                                    color_matches, dark_faces, extra_faces, triangle_color_ratios,
                                                    triangle_dark_ratio)

# 2x1 텍스처: 왼쪽 픽셀 검정, 오른쪽 픽셀 흰색
PIXELS = [0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0]


class ClassifyTests(unittest.TestCase):
    def test_sample_points_stay_inside_triangle(self):
        self.assertEqual(len(SAMPLE_POINTS), 21)
        self.assertTrue(all(a > 0 and b > 0 and a + b < 1 for a, b in SAMPLE_POINTS))

    def test_triangle_ratio_counts_dark_samples(self):
        self.assertEqual(triangle_dark_ratio(PIXELS, 2, 1, [(0.05, 0.1), (0.45, 0.1), (0.05, 0.9)], 0.3), 1.0)
        self.assertEqual(triangle_dark_ratio(PIXELS, 2, 1, [(0.55, 0.1), (0.95, 0.1), (0.55, 0.9)], 0.3), 0.0)
        # 이음에 걸친 삼각형: 한 점만 어두운 쪽에 있으면 중심 한 점 판정과 달리 일부만 어둡다
        ratio = triangle_dark_ratio(PIXELS, 2, 1, [(0.2, 0.1), (0.9, 0.1), (0.9, 0.9)], 0.3)
        self.assertTrue(0.0 < ratio < 0.5)

    def test_faces_split_by_area_weighted_ratio(self):
        hits = [(0, 1.0, 1.0), (0, 3.0, 0.0),      # 넓이 가중 0.25 → 밝음
                (1, 1.0, 0.0), (1, 3.0, 1.0),      # 0.75 → 어두움
                (2, 2.0, 0.5)]                     # 정확히 0.5는 어둡지 않다
        dark, covered = dark_faces(hits, 0.5)
        self.assertEqual(dark, {1})
        self.assertEqual(covered, {0, 1, 2})
        self.assertEqual(dark_faces(hits, 0.2)[0], {0, 1, 2})

    def test_classify_input_is_checked(self):
        checked = check_classify({'luminance_max': 0.3, 'materials': ['Armor', 'Frame']})
        self.assertEqual((checked['dark_ratio'], checked['distance']), (0.5, 0.004))
        self.assertIsNone(check_classify(None))
        for bad in ({'materials': ['A', 'B']}, {'luminance_max': 2, 'materials': ['A', 'B']},
                    {'luminance_max': 0.3, 'materials': ['A']}, {'luminance_max': 0.3, 'materials': ['A', 'A']},
                    {'luminance_max': 0.3, 'materials': ['A', 'B'], 'distance': 0},
                    {'luminance_max': 0.3, 'materials': ['A', 'B'], 'dark_ratio': -1},
                    {'luminance_max': 0.3, 'materials': ['A', 'B'], 'threshold': 1}):
            with self.assertRaises(ValueError):
                check_classify(bad)

    def test_extra_material_rules_are_checked(self):
        rule = {'material': 'Energy', 'hue': [170, 200], 'saturation': [0.4, 1], 'value': [0.3, 1]}
        checked = check_classify({'luminance_max': 0.3, 'materials': ['Armor', 'Frame'], 'extra_materials': [rule]})
        self.assertEqual(checked['extra_materials'][0]['ratio'], 0.5)
        self.assertEqual(check_classify({'luminance_max': 0.3, 'materials': ['A', 'B']})['extra_materials'], [])
        base = {'luminance_max': 0.3, 'materials': ['Armor', 'Frame']}
        for bad in ([{'material': 'Energy'}],                                  # 색 조건 없음
                    [dict(rule, material='Frame')],                           # 기본 재질과 겹침
                    [rule, rule],                                             # 추가 재질끼리 겹침
                    [dict(rule, ratio=0)], [dict(rule, hue=[0, 400])],
                    [dict(rule, saturation=[0.8, 0.2])], [dict(rule, threshold=1)], rule):
            with self.assertRaises(ValueError):
                check_classify(dict(base, extra_materials=bad))

    def test_color_rule_matches_hsv_ranges(self):
        cyan = {'hue': [170, 200], 'saturation': [0.4, 1.0], 'value': [0.3, 1.0]}
        self.assertTrue(color_matches((0.1, 0.7, 0.75), cyan))
        self.assertFalse(color_matches((0.6, 0.62, 0.64), cyan))   # 회색: 채도 부족
        self.assertFalse(color_matches((0.1, 0.2, 0.9), cyan))     # 파랑: 색상 밖
        self.assertFalse(color_matches((0.02, 0.14, 0.15), cyan))  # 어두운 청록: 명도 부족
        red = {'hue': [340, 20]}                                    # 0°를 넘어 감는 범위
        self.assertTrue(color_matches((0.9, 0.1, 0.2), red))
        self.assertTrue(color_matches((0.9, 0.2, 0.1), red))
        self.assertFalse(color_matches((0.1, 0.9, 0.1), red))

    def test_triangle_color_ratios_and_extra_faces(self):
        # 3x1 텍스처: 청록 | 검정 | 흰색
        pixels = [0.1, 0.7, 0.75, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0]
        rules = [{'hue': [170, 200], 'saturation': [0.4, 1], 'ratio': 0.5}, {'value': [0.9, 1], 'ratio': 0.9}]
        self.assertEqual(triangle_color_ratios(pixels, 3, 1, [(0.02, 0.1), (0.3, 0.1), (0.02, 0.9)], rules), (1.0, 0.0))
        self.assertEqual(triangle_color_ratios(pixels, 3, 1, [(0.7, 0.1), (0.98, 0.1), (0.7, 0.9)], rules), (0.0, 1.0))
        hits = [(0, 1.0, (1.0, 0.0)), (0, 1.0, (0.0, 0.0)),   # 넓이 가중 0.5 = ratio → 첫 규칙(이상)
                (1, 1.0, (1.0, 1.0)),                          # 두 규칙 모두 맞으면 앞 규칙이 먼저
                (2, 3.0, (0.0, 1.0)), (2, 1.0, (0.0, 0.0)),    # 둘째 규칙 0.75 < 0.9 → 없음
                (3, 1.0, (0.0, 0.95))]
        chosen, covered = extra_faces(hits, rules)
        self.assertEqual(chosen, {0: 0, 1: 0, 3: 1})
        self.assertEqual(covered, {0, 1, 2, 3})

    def test_operation_rejects_classify_with_single_material(self):
        base = {'op': 'import_reference_mesh', 'name': 'Ref', 'source': 'data/x.glb',
                'classify': {'luminance_max': 0.3, 'materials': ['Armor', 'Frame']}}
        self.assertEqual(check_reference_operation(base)['classify']['materials'], ['Armor', 'Frame'])
        self.assertIsNone(check_reference_operation({k: v for k, v in base.items() if k != 'classify'})['classify'])
        with self.assertRaises(ValueError):
            check_reference_operation(dict(base, material='Armor'))


if __name__ == '__main__':
    unittest.main()
