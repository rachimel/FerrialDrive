"""비교 시트 도구의 요청 검사·배치 계산·합성을 bpy 없이 검사한다."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('compare_sheet', ROOT / 'Tools' / 'blender_pipeline' / 'compare_sheet.py')
compare_sheet = importlib.util.module_from_spec(SPEC)
sys.modules['compare_sheet'] = compare_sheet
SPEC.loader.exec_module(compare_sheet)

try:
    from PIL import Image
except ImportError:
    Image = None


def request(**changes):
    base = {
        'output': 'sheet.png', 'title': '시험', 'px_per_m': 100,
        'frame': {'center': [0, 0, 1], 'height': 2.0, 'width': 1.5},
        'views': ['front', 'left'],
        'rows': [{'label': '기준', 'source': 'ref.glb', 'modes': ['texture']},
                 {'label': '후보', 'source': 'candidate.blend'}],
    }
    base.update(changes)
    return base


class CompareSheetRequestTest(unittest.TestCase):
    def test_defaults_and_layout(self):
        config = compare_sheet.check_request(request(modes=['two_tone', 'clay']))
        self.assertEqual(compare_sheet.cell_size(config['frame'], config['px_per_m']), (150, 200))
        labels = [line['label'] for line in compare_sheet.expand_rows(config)]
        self.assertEqual(labels, ['기준', '후보 2색', '후보 단색'])
        self.assertEqual(compare_sheet.sheet_size(config),
                         (compare_sheet.LABEL_WIDTH + 150 * 2, compare_sheet.TITLE_HEIGHT + 200 * 3))
        self.assertEqual(config['dark_materials'], ['Frame'])
        self.assertEqual(config['rows'][0]['weld_distance'], 0.0)
        self.assertFalse(config['show_emission'])
        self.assertTrue(compare_sheet.check_request(request(show_emission=True))['show_emission'])

    def test_image_row_is_single_line(self):
        rows = [{'label': '콘셉트', 'image': 'concept.png', 'crops': {'front': [0, 0, 10, 20]}},
                {'label': '후보', 'source': 'candidate.blend'}]
        config = compare_sheet.check_request(request(rows=rows, modes=['two_tone', 'clay']))
        lines = compare_sheet.expand_rows(config)
        self.assertEqual([(line['row'], line['mode']) for line in lines], [(0, None), (1, 'two_tone'), (1, 'clay')])

    def test_rejects_bad_input(self):
        bad = [
            request(views=['top']),
            request(modes=['xray']),
            request(frame={'center': [0, 0, 0], 'height': 0, 'width': 1}),
            request(rows=[]),
            request(rows=[{'label': '둘 다', 'source': 'a.blend', 'image': 'b.png'}]),
            request(rows=[{'label': '확장자', 'source': 'a.obj'}]),
            request(rows=[{'label': '그림', 'image': 'b.png', 'crops': {'front': [5, 0, 5, 9]}}]),
            request(output='sheet.jpg'),
            request(unknown=1),
            request(px_per_m=20000),
            request(show_emission=1),
        ]
        for item in bad:
            with self.assertRaises(ValueError):
                compare_sheet.check_request(item)

    def test_cell_name_is_stable(self):
        self.assertEqual(compare_sheet.cell_name(3, 'clay', 'back_left'), 'r03_clay_back_left.png')


@unittest.skipIf(Image is None, 'Pillow가 없다.')
class CompareSheetComposeTest(unittest.TestCase):
    def test_compose_places_cells_and_image_crops(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            concept = folder / 'concept.png'
            Image.new('RGB', (40, 40), (10, 200, 10)).save(concept)
            rows = [{'label': '콘셉트', 'image': str(concept), 'crops': {'front': [0, 0, 20, 20]}},
                    {'label': '후보', 'source': 'candidate.blend', 'modes': ['clay']}]
            config = compare_sheet.check_request(request(rows=rows, output=str(folder / 'out' / 'sheet.png')))
            width, height = compare_sheet.cell_size(config['frame'], config['px_per_m'])
            for view in config['views']:
                Image.new('RGB', (width, height), (200, 10, 10)).save(folder / compare_sheet.cell_name(1, 'clay', view))
            size = compare_sheet.compose(config, folder)
            self.assertEqual(size, compare_sheet.sheet_size(config))
            sheet = Image.open(folder / 'out' / 'sheet.png')
            left, top = compare_sheet.LABEL_WIDTH, compare_sheet.TITLE_HEIGHT
            self.assertEqual(sheet.getpixel((left + width // 2, top + height // 2)), (10, 200, 10))
            self.assertEqual(sheet.getpixel((left + width + width // 2, top + height // 2)), (255, 255, 255))
            self.assertEqual(sheet.getpixel((left + width // 2, top + height + height // 2)), (200, 10, 10))


if __name__ == '__main__':
    unittest.main()
