"""개별 피해 숫자의 겹침·크기·고정 위치와 TV 펼침 연결을 확인한다."""

from dataclasses import replace
from math import atan2, cos, hypot, pi, sin, sqrt
from pathlib import Path
from random import Random
import runpy
from types import SimpleNamespace
import unittest

from ferrial_drive.ui.damage import DamageNumbers, DamageVisual
from ferrial_drive.ui.view import UiView


class DamagePopupTests(unittest.TestCase):
    def test_approximate_layout_reserves_dense_mixed_sizes_and_large_sweeps(self):
        rng = Random(318)
        numbers = self.make_numbers()
        for i in range(150):
            x, y = rng.randrange(-250, 251), rng.randrange(-250, 251)
            offset = (-1200, 400) if i % 35 == 0 else (0, 12)
            direction = (1, -1) if i % 3 else None
            numbers.add(str(i), rng.randrange(1, 10000), x, y,
                        direction=direction, offset_x_range=offset)
            new = numbers.popups[-1].bounds
            gap = numbers.gap_pixels
            for popup in numbers.popups[:-1]:
                old = popup.bounds
                self.assertTrue(new.x + new.width + gap <= old.x or old.x + old.width + gap <= new.x
                                or new.y + new.height + gap <= old.y or old.y + old.height + gap <= new.y)

    def test_targets_keep_independent_deadlines_and_first_hit_position(self):
        numbers = self.make_numbers(accumulation_seconds=.1)
        numbers.add('A', 25, 640, 360)
        numbers.update(.05)
        numbers.add('B', 13, 800, 420)
        numbers.add('A', 13, 1000, 500)
        numbers.update(.05)
        self.assertEqual([(v.owner, v.amount) for v in numbers.visuals], [('A', 38)])
        self.assertEqual((numbers.popups[0].x, numbers.popups[0].y), (640, 360))
        self.assertEqual(list(numbers.pending), ['B'])
        numbers.update(.05)
        self.assertEqual([(v.owner, v.amount) for v in numbers.visuals], [('A', 38), ('B', 13)])

    def test_short_window_sums_same_owner_once_without_merging_other_targets(self):
        numbers = self.make_numbers(accumulation_seconds=.1)
        numbers.add('A', 25, 640, 360, direction=(1, 0))
        numbers.add('A', 13, 640, 360, direction=(1, 0))
        numbers.add('B', 13, 700, 420, direction=(1, 0))
        self.assertFalse(numbers.popups)
        numbers.update(.099)
        self.assertFalse(numbers.visuals)
        numbers.update(.001)
        self.assertEqual([(v.owner, v.amount) for v in numbers.visuals], [('A', 38), ('B', 13)])
        self.assertEqual(len(numbers.pending), 0)
        self.assertAlmostEqual(numbers.popups[0].animation.elapsed_seconds, 0)

    def test_continuous_hits_do_not_extend_first_deadline_or_change_shown_sum(self):
        numbers = self.make_numbers(accumulation_seconds=.1)
        numbers.add('A', 9, 640, 360)
        numbers.update(.06)
        numbers.add('A', 9, 650, 370)
        numbers.update(.04)
        first = numbers.popups[0]
        self.assertEqual(first.amount, 18)
        self.assertEqual(first.font_scale, 1)
        numbers.add('A', 5, 650, 370)
        numbers.update(.1)
        self.assertEqual([v.amount for v in numbers.visuals], [18, 5])
        self.assertEqual(first.amount, 18)

    def test_ultimate_numbers_show_immediately_and_update_per_target(self):
        numbers = self.make_numbers(accumulation_seconds=.1)
        cast = object()
        numbers.add("near", 92, 400, 300, immediate_group=cast)
        self.assertEqual([(v.owner, v.amount, v.height_progress) for v in numbers.visuals], [("near", 92, 1)])
        numbers.add("far", 92, 680, 360, immediate_group=cast)
        numbers.add("near", 92, 400, 300, immediate_group=cast)
        self.assertEqual({v.owner: v.amount for v in numbers.visuals}, {"near": 184, "far": 92})
        numbers.add("near", 92, 400, 300, immediate_group=cast)
        self.assertEqual({v.owner: v.amount for v in numbers.visuals}, {"near": 276, "far": 92})
        self.assertFalse(numbers.pending)
        self.assertEqual(len(numbers.popups), 2)

    def test_accumulation_frame_rates_remainder_and_long_frame_expiry(self):
        for fps in (30, 60, 144):
            numbers = self.make_numbers(accumulation_seconds=.1)
            numbers.add('A', 25, 640, 360)
            for _ in range(round(fps * .2)):
                numbers.update(1 / fps)
            self.assertEqual([v.amount for v in numbers.visuals], [25])
            self.assertAlmostEqual(numbers.popups[0].animation.elapsed_seconds,
                                   round(fps * .2) / fps - .1)
            numbers.clear()
            numbers.add('A', 13, 640, 360)
            numbers.update(2)
            self.assertFalse(numbers.pending)
            self.assertFalse(numbers.visuals)

    def test_clear_removes_unshown_damage_and_invalid_window_is_rejected(self):
        numbers = self.make_numbers(accumulation_seconds=.1)
        numbers.add('A', 25, 640, 360)
        numbers.add('B', 13, 700, 360)
        numbers.clear('A')
        numbers.update(.1)
        self.assertEqual([(v.owner, v.amount) for v in numbers.visuals], [('B', 13)])
        numbers.add('A', 5, 640, 360)
        numbers.clear()
        numbers.update(1)
        self.assertFalse(numbers.visuals)
        self.assertFalse(numbers.pending)
        for value in (-.1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                self.make_numbers(accumulation_seconds=value)

    def test_cap_replaces_oldest_for_direct_immediate_and_accumulated_numbers(self):
        numbers = self.make_numbers()
        for i in range(96):
            numbers.add(str(i), 1, i * 200, 0)
            numbers.update(.001)
        numbers.add('new', 1, 0, 400)
        owners = [popup.owner for popup in numbers.popups]
        self.assertEqual((len(owners), owners[0], owners[-1]), (96, '1', 'new'))
        group = object()
        numbers.add('immediate', 1, 0, 600, immediate_group=group)
        numbers.add('immediate', 1, 0, 600, immediate_group=group)
        self.assertEqual(len(numbers.popups), 96)
        self.assertEqual([p.amount for p in numbers.popups if p.owner == 'immediate'], [2])
        self.assertNotIn('1', {popup.owner for popup in numbers.popups})

        numbers = self.make_numbers(accumulation_seconds=.1)
        for i in range(250):
            numbers.add(str(i), 1, i * 200, 0)
        numbers.update(.1)
        self.assertFalse(numbers.pending)
        self.assertEqual([popup.owner for popup in numbers.popups], [str(i) for i in range(154, 250)])

    def test_cap_keeps_live_ultimate_groups_and_skips_when_all_are_live(self):
        from ferrial_drive.ui.damage import UltimateDamageGroups
        numbers = self.make_numbers()
        for i in range(96):
            numbers.add(str(i), 1, i * 200, 0)
        groups = UltimateDamageGroups({i: (i * 200, 400) for i in range(200)}, damage_per_enemy=10)
        groups.show(numbers, dict.fromkeys(range(96), 5))
        self.assertEqual(len(numbers.popups), 96)
        self.assertEqual({id(p) for p in numbers.popups}, {id(p) for p in groups.popups.values()})
        numbers.add('blocked', 1, 0, 900)
        self.assertEqual(len(numbers.popups), 96)
        self.assertNotIn('blocked', {popup.owner for popup in numbers.popups})
        groups.finish()
        numbers.add('after', 1, 0, 900)
        self.assertEqual((len(numbers.popups), numbers.popups[-1].owner), (96, 'after'))

    def test_single_total_accumulates_refreshes_lifetime_and_restarts_after_expiry(self):
        numbers = self.make_numbers(accumulation_seconds=.1, total_offset_pixels=(30, -40))
        numbers.add('before', 1, 0, 0)
        numbers.set_single(True)
        self.assertFalse(numbers.pending)
        numbers.add_total(25)
        total = numbers.total
        numbers.update(numbers.duration_seconds - .01)
        numbers.add_total(13)
        self.assertIs(numbers.total, total)
        self.assertEqual([(v.owner, v.amount, v.x, v.y, v.height_progress) for v in numbers.visuals],
                         [('total', 38, 30, -40, 1.0)])
        numbers.update(numbers.duration_seconds)
        self.assertFalse(numbers.visuals)
        numbers.add_total(7)
        self.assertEqual(numbers.total.amount, 7)
        numbers.set_single(False)
        self.assertFalse(numbers.visuals)

    def make_numbers(self, **kwargs):
        settings = dict(measure_text=lambda text: (len(text) * 20, 36),
                        digit_scales=(0.75, 1, 1.3, 1.6, 1.9), gap_pixels=6,
                        width_expand_seconds=0.05, height_expand_seconds=0.06)
        settings.update(kwargs)
        return DamageNumbers(1.15, 0, 0, **settings)

    def test_digit_boundaries_scale_up_and_cap_without_hiding_the_amount(self):
        numbers = self.make_numbers()
        for amount in (9, 10, 99, 100, 999, 1000, 9999, 10000, 999999):
            numbers.add("target", amount, 640, 360)
        expected = (0.75, 1, 1, 1.3, 1.3, 1.6, 1.6, 1.9, 1.9)
        self.assertEqual(tuple(visual.font_scale for visual in numbers.visuals), expected)
        self.assertEqual(numbers.visuals[-1].amount, 999999)

    def test_burst_reserves_full_size_for_all_owners_before_expansion(self):
        numbers = self.make_numbers()
        for index, amount in enumerate((9, 99, 999, 9999, 99, 10000, 5, 875, 26, 1000)):
            old_positions = [(popup.x, popup.y) for popup in numbers.popups]
            numbers.add("player" if index % 2 else "target", amount, 640, 360)
            self.assertEqual([(popup.x, popup.y) for popup in numbers.popups[:-1]], old_positions)
        self.assertTrue(all(visual.height_progress == 0 for visual in numbers.visuals))
        for index, popup in enumerate(numbers.popups):
            a = popup.bounds
            for other in numbers.popups[index+1:]:
                b = other.bounds
                self.assertTrue(a.x + a.width + 6 <= b.x or b.x + b.width + 6 <= a.x
                                or a.y + a.height + 6 <= b.y or b.y + b.height + 6 <= a.y)
        positions = [(popup.x, popup.y) for popup in numbers.popups]
        numbers.update(0.3)
        self.assertTrue(all(visual.height_progress == 1 for visual in numbers.visuals))
        self.assertEqual([(popup.x, popup.y) for popup in numbers.popups], positions)

    def test_expiration_and_owner_clear_free_positions_without_moving_survivors(self):
        numbers = self.make_numbers()
        numbers.add("target", 99, 640, 360)
        numbers.add("player", 99, 640, 360)
        survivor = numbers.popups[-1].bounds
        numbers.clear("target")
        self.assertEqual(numbers.popups[0].bounds, survivor)
        numbers.add("target", 99, 640, 360)
        self.assertEqual((numbers.popups[-1].x, numbers.popups[-1].y), (640, 360))
        numbers.update(2)
        self.assertEqual(numbers.visuals, ())
        numbers.add("target", 99, 640, 360)
        self.assertEqual((numbers.popups[-1].x, numbers.popups[-1].y), (640, 360))

    def test_random_scatter_is_used_once_and_positions_stay_fixed(self):
        numbers = DamageNumbers(1.15, 64, 44, measure_text=lambda text: (20, 36))
        numbers.random.seed(7)
        numbers.add("target", 9, 640, 360)
        first = numbers.visuals[0]
        self.assertTrue(576 <= first.x <= 704)
        self.assertTrue(316 <= first.y <= 404)
        numbers.update(0.7)
        self.assertEqual((first.x, first.y), (numbers.visuals[0].x, numbers.visuals[0].y))

    def test_fixed_player_and_sliding_target_stay_separate_through_scene_transition(self):
        numbers = self.make_numbers()
        numbers.add("target", 99, 640, 360, offset_x_range=(0, 36))
        numbers.add("player", 99, 686, 360)
        target, player = numbers.popups
        for shift in (0, 9, 18, 27, 36):
            left, right = target.x + shift - target.width / 2, target.x + shift + target.width / 2
            fixed = player.bounds
            self.assertTrue(right + 6 <= fixed.x or left >= fixed.x + fixed.width + 6
                            or target.y + target.height + 6 <= fixed.y
                            or target.y >= fixed.y + fixed.height + 6)

    def test_scaled_tv_motion_keeps_center_and_one_pixel_line(self):
        calls, rects = [], []
        renderer = SimpleNamespace(text_size=lambda *args: (60, 36),
                                   text=lambda *args, **kwargs: calls.append((args, kwargs)),
                                   rect=lambda rect, *args: rects.append(rect))
        config = SimpleNamespace(colors={"damage_number": "#FF625D", "accent": "#91AEBB"})
        view = UiView(config, renderer)
        visual = DamageVisual(999, 640, 360, 1, "player", 0.5, 0, 1.3)
        view.damage_number(visual, 1, 36)
        self.assertEqual(rects[-1].height, 1)
        self.assertEqual(rects[-1].width, 60 * 1.3 * 0.5)
        center = 360 + 36 * 1.3 / 2
        self.assertAlmostEqual(rects[-1].y + 0.5, center)
        for phase in (0.2, 1, 0.6):
            view.damage_number(replace(visual, width_progress=1, height_progress=phase), 1, 36)
            args, kwargs = calls[-1]
            self.assertEqual(args[1], 640)
            self.assertAlmostEqual(args[2] + 36 * kwargs["scale_y"] / 2, center)
            self.assertEqual(kwargs["scale_x"], 1.3)

    def test_overall_scale_reduces_every_digit_tier_and_reserved_size(self):
        normal, smaller = self.make_numbers(), self.make_numbers(overall_scale=0.9)
        for amount in (9, 99, 999, 9999, 10000):
            normal.add("target", amount, 640, 360)
            smaller.add("target", amount, 640, 360)
            before, after = normal.popups[-1], smaller.popups[-1]
            self.assertAlmostEqual(after.font_scale, before.font_scale * 0.9)
            self.assertAlmostEqual(after.width, before.width * 0.9)
            self.assertAlmostEqual(after.height, before.height * 0.9)

    def test_consecutive_hits_widen_from_axis_then_reset_after_expiration_or_clear(self):
        numbers = self.make_numbers(spawn_min_radius_pixels=1000, spawn_max_radius_pixels=1000)
        numbers.random.uniform = lambda low, high: low + (high - low) * 0.85
        angles = []
        for _ in range(4):
            previous = [(popup.x, popup.y) for popup in numbers.popups]
            numbers.add("target", 9, 640, 360, direction=(1, 0))
            popup = numbers.popups[-1]
            angles.append(atan2(popup.y + popup.height / 2 - 360, popup.x - 640))
            self.assertEqual([(item.x, item.y) for item in numbers.popups[:-1]], previous)
        self.assertAlmostEqual(angles[0], 0)
        self.assertTrue(all(first < second for first, second in zip(angles, angles[1:])))
        self.assertLessEqual(angles[-1], pi / 4)
        # 다른 대상의 연속 적중 상태는 독립적이다.
        numbers.add("other", 9, 640, 5000, direction=(1, 0))
        other = numbers.popups[-1]
        self.assertAlmostEqual(other.y + other.height / 2, 5000)
        numbers.clear("target")
        numbers.add("target", 9, 640, 360, direction=(1, 0))
        self.assertAlmostEqual(numbers.popups[-1].y + numbers.popups[-1].height / 2, 360)
        numbers.update(2)
        numbers.add("target", 9, 640, 360, direction=(1, 0))
        self.assertAlmostEqual(numbers.popups[-1].y + numbers.popups[-1].height / 2, 360)

    def test_entire_popup_stays_in_forward_cone_for_eight_directions_and_bursts(self):
        for index in range(8):
            angle = index * pi / 4
            direction = (cos(angle), sin(angle))
            numbers = self.make_numbers(overall_scale=0.9)
            numbers.random.seed(7)
            for amount in (9, 99, 999, 9999, 10000, 125, 1, 256):
                old_positions = [(item.x, item.y) for item in numbers.popups]
                numbers.add("target", amount, 640, 360, direction=direction, offset_x_range=(0, 36))
                self.assertEqual([(item.x, item.y) for item in numbers.popups[:-1]], old_positions)
                popup = numbers.popups[-1]
                # 실측 완료 크기의 네 모서리도 적 중심 기준 ±45도 안에 있어야 한다.
                for x in (popup.x - popup.width / 2, popup.x + popup.width / 2):
                    for y in (popup.y, popup.y + popup.height):
                        dx, dy = x - 640, y - 360
                        forward = dx * direction[0] + dy * direction[1]
                        self.assertGreater(forward, 0)
                        self.assertGreaterEqual(forward / hypot(dx, dy), sqrt(0.5) - 1e-8)
            for position, first in enumerate(numbers.popups):
                a = first.bounds
                for second in numbers.popups[position + 1:]:
                    b = second.bounds
                    self.assertTrue(a.x + a.width + 6 <= b.x or b.x + b.width + 6 <= a.x
                                    or a.y + a.height + 6 <= b.y or b.y + b.height + 6 <= a.y)


    def test_invalid_layout_inputs_are_rejected_and_zero_damage_is_ignored(self):
        for settings in ({"digit_scales": ()}, {"digit_scales": (1, 0.5)},
                         {"digit_scales": (float("nan"),)}, {"gap_pixels": -1},
                         {"overall_scale": 0}, {"overall_scale": float("nan")},
                         {"cone_half_angle_degrees": 0}, {"cone_half_angle_degrees": 90},
                         {"cone_expand_hits": 1}, {"cone_expand_hits": 2.5}, {"cone_expand_hits": True},
                         {"spawn_min_radius_pixels": -1}, {"spawn_max_radius_pixels": 1}):
            with self.assertRaises(ValueError):
                self.make_numbers(**settings)
        numbers = self.make_numbers()
        numbers.add("target", 0, 640, 360)
        self.assertEqual(numbers.visuals, ())
        with self.assertRaises(ValueError):
            numbers.add("target", 3.5, 640, 360)
        with self.assertRaises(ValueError):
            numbers.add("target", 3, float("inf"), 360)
        with self.assertRaises(ValueError):
            self.make_numbers(measure_text=lambda text: (0, 36)).add("target", 3, 640, 360)
        for direction in ((0, 0), (float("nan"), 1), (1,)):
            with self.assertRaises(ValueError):
                numbers.add("target", 3, 640, 360, direction=direction)


if __name__ == "__main__":
    unittest.main()
