"""폭발 반경의 지면/화면 혼합 좌표·경계·출현 순서를 기존 판정과 대조한다."""

from math import nextafter, inf
from random import Random
import unittest

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.ranged_combat import GunImpact, explosion_targets
from ferrial_drive.combat.sword_effects import SwordTarget
from ferrial_drive.combat.training_ground import GroundProjection


def reference_targets(impact, primary, targets, projection):
    offset = Vec2(*projection.unproject((impact.position.x - primary.center.x,
                                        impact.position.y - primary.center.y)))
    for target in targets:
        if primary.position_m is not None and target.position_m is not None:
            delta = Vec2(*target.position_m) - Vec2(*primary.position_m) - offset
        else:
            delta = Vec2(*projection.unproject((target.center.x - impact.position.x,
                                               target.center.y - impact.position.y)))
        if delta.length <= impact.explosion_radius_m:
            yield target


class ExplosionRadiusTests(unittest.TestCase):
    def test_ground_and_fallback_match_original_order_for_offset_hits(self):
        random = Random(318)
        for projection in (GroundProjection(25.6, .3209), GroundProjection(1, 1)):
            for grounded in (True, False):
                primary = SwordTarget('primary', Vec2(913, 277), 20,
                                      position_m=(37.25, 61.125) if grounded else None)
                targets = [SwordTarget(str(i), Vec2(random.uniform(-100, 1200), random.uniform(-300, 900)), 20,
                                       position_m=(random.uniform(0, 100), random.uniform(0, 100))
                                       if i % 3 else None) for i in range(1000)]
                targets.insert(218, primary)
                for radius in (0, .125, 3, 35, 1000):
                    impact = GunImpact(Vec2(937.5, 266.25), Vec2(1, 0), 10, radius, 5)
                    expected = list(reference_targets(impact, primary, targets, projection))
                    actual = list(explosion_targets(impact, primary, iter(targets), projection))
                    with self.subTest(grounded=grounded, radius=radius, projection=projection):
                        self.assertEqual([id(t) for t in actual], [id(t) for t in expected])

    def test_radius_includes_boundary_and_distinguishes_adjacent_floats(self):
        projection = GroundProjection(1, 1)
        primary = SwordTarget('primary', Vec2(), 20, position_m=(0, 0))
        for grounded in (True, False):
            targets = [SwordTarget(name, Vec2(x, 0), 20, position_m=(x, 0) if grounded else None)
                       for name, x in (('outside', nextafter(3, inf)), ('boundary', 3),
                                       ('inside', nextafter(3, 0)), ('opposite', -3))]
            impact = GunImpact(Vec2(), Vec2(1, 0), 10, 3, 5)
            self.assertEqual([t.target_id for t in explosion_targets(impact, primary, targets, projection)],
                             ['boundary', 'inside', 'opposite'])


if __name__ == '__main__':
    unittest.main()
