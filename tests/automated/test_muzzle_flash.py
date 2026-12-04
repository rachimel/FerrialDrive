import unittest

import numpy as np

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.player_pose import Recoil
from ferrial_drive.rendering.muzzle_flash import (MAX_SMOKE, TILE_HEIGHT, TILE_WIDTH, VARIANTS, MuzzleFlashes,
                                                  flame_atlas)


class MuzzleFlashStateTest(unittest.TestCase):
    def test_consecutive_shots_never_repeat_a_shape(self):
        flashes = MuzzleFlashes()
        variants = []
        for _ in range(40):
            flashes.emit("smg", Vec2(), Vec2(1, 0))
            variants.append(flashes.flashes[-1].variant)
        self.assertTrue(all(a != b for a, b in zip(variants, variants[1:])))
        self.assertEqual(set(variants), set(range(VARIANTS)))

    def test_flash_steps_through_three_phases_in_three_frames(self):
        flashes = MuzzleFlashes()
        flashes.emit("smg", Vec2(), Vec2(1, 0))
        phases = []
        while flashes.flashes:
            phases.append(flashes.flashes[0].phase)
            flashes.update(1 / 60)
        self.assertEqual(phases, [0, 1, 2])

    def test_smoke_leaves_once_respects_density_and_stays_bounded(self):
        flashes = MuzzleFlashes()
        flashes.emit("shotgun", Vec2(), Vec2(1, 0))
        flashes.release_smoke(flashes.flashes[0], Vec2(), 0)
        self.assertFalse(flashes.smoke)
        for _ in range(60):
            flashes.emit("shotgun", Vec2(), Vec2(1, 0))
            flashes.release_smoke(flashes.flashes[-1], Vec2())
            flashes.release_smoke(flashes.flashes[-1], Vec2())
        self.assertEqual(len(flashes.smoke), MAX_SMOKE)
        flashes.update(1)
        self.assertFalse(flashes.smoke or flashes.flashes)

    def test_body_light_takes_the_brightest_flash_and_fades(self):
        flashes = MuzzleFlashes()
        self.assertIsNone(flashes.strongest())
        flashes.emit("shotgun", Vec2(), Vec2(1, 0))
        flashes.emit("smg", Vec2(), Vec2(1, 0))
        self.assertEqual(flashes.strongest().kind, "shotgun")
        first = flashes.light_level(flashes.flashes[0])
        flashes.update(.03)
        self.assertLess(flashes.light_level(flashes.flashes[0]), first)

    def test_unknown_style_keys_are_rejected(self):
        with self.assertRaises(ValueError):
            MuzzleFlashes({"smg": {"length": 3}})
        with self.assertRaises(ValueError):
            MuzzleFlashes({"length_pixels": 84})

    def test_atlas_tiles_keep_an_empty_border(self):
        atlas = flame_atlas()
        self.assertEqual(atlas.shape, (TILE_HEIGHT * 2, TILE_WIDTH * VARIANTS, 4))
        for row in (0, 1):
            for column in range(VARIANTS):
                tile = atlas[row * TILE_HEIGHT:(row + 1) * TILE_HEIGHT,
                             column * TILE_WIDTH:(column + 1) * TILE_WIDTH, 3]
                self.assertEqual(int(tile[[0, -1]].max()) + int(tile[:, [0, -1]].max()), 0)
                self.assertGreater(int(tile.max()), 200)


class _Skeleton:
    indices = {"hand": 0, "gun": 1, "body": 2}

    def descendants(self, name):
        return {"hand": {0, 1}, "gun": {1}, "body": {2}}[name]


class RecoilTest(unittest.TestCase):
    def test_shot_pushes_the_gun_back_raises_it_and_returns(self):
        recoil = Recoil({"bones": ["gun"], "pivot": "hand", "back_m": .4, "climb_degrees": 10,
                         "decay_seconds": .05}, _Skeleton())
        model = np.tile(np.eye(4, dtype=np.float32), (3, 1, 1))
        model[1, 0, 3] = 1.0
        recoil.step(1 / 60, True)
        self.assertEqual(recoil.level, 1)
        moved = model.copy()
        recoil.apply(moved)
        self.assertLess(moved[1, 0, 3], .62)
        self.assertGreater(moved[1, 1, 3], .1)
        np.testing.assert_array_equal(moved[[0, 2]], model[[0, 2]])
        recoil.step(1 / 60, False)
        self.assertTrue(0 < recoil.level < 1)
        recoil.step(1, False)
        self.assertEqual(recoil.level, 0)


if __name__ == "__main__":
    unittest.main()
