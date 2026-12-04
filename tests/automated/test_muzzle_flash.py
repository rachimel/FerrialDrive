import unittest

import numpy as np

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.player_pose import LivePoseAttachments, Recoil
from ferrial_drive.rendering.muzzle_particles import CAPACITY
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


class MuzzleParticleTest(unittest.TestCase):
    def test_shot_throws_sparks_forward_and_all_particles_expire(self):
        flashes = MuzzleFlashes()
        flashes.emit("shotgun", Vec2(0, -80), Vec2(1, 0), shooter=Vec2(), y_scale=.5)
        pools = flashes.particles.pools
        # 불똥은 화면의 총구를 알게 된 첫 표시에서 한 번만 난다.
        self.assertFalse(len(pools["sparks"]))
        flashes.release_sparks(flashes.flashes[0], Vec2(30, -90))
        flashes.release_sparks(flashes.flashes[0], Vec2(500, 500))
        self.assertLess(float(pools["sparks"]["position"][:, 0].max()), 60)
        self.assertGreater(len(pools["sparks"]), 15)
        self.assertTrue((pools["sparks"]["velocity"][:, 0] > 0).all())
        self.assertTrue(len(pools["motes"]) and len(pools["dust"]) and len(pools["rings"]) == 1)
        # 먼지·충격파는 총구가 아니라 발밑 앞의 바닥에서 난다.
        self.assertAlmostEqual(float(pools["rings"]["position"][0, 1]), 0)
        flashes.update(2)
        self.assertEqual(flashes.particles.count, 0)

    def test_zero_density_and_missing_ground_are_respected(self):
        flashes = MuzzleFlashes()
        flashes.emit("shotgun", Vec2(), Vec2(1, 0), shooter=Vec2(), density=0)
        flashes.release_sparks(flashes.flashes[-1], Vec2())
        self.assertEqual(flashes.particles.count, 0)
        flashes.emit("shotgun", Vec2(), Vec2(1, 0))
        self.assertFalse(len(flashes.particles.pools["dust"]) or len(flashes.particles.pools["rings"]))

    def test_pools_stay_bounded_during_sustained_fire(self):
        flashes = MuzzleFlashes()
        for _ in range(80):
            flashes.emit("shotgun", Vec2(), Vec2(1, 0), shooter=Vec2())
            flashes.release_sparks(flashes.flashes[-1], Vec2())
        for name, pool in flashes.particles.pools.items():
            self.assertLessEqual(len(pool), CAPACITY[name])

    def test_flame_fades_out_before_the_rear_edge(self):
        atlas = flame_atlas()
        for row in (0, 1):
            for column in range(VARIANTS):
                rear = atlas[row * TILE_HEIGHT:(row + 1) * TILE_HEIGHT, column * TILE_WIDTH + 2, 3]
                self.assertLess(int(rear.max()), 24)


class DisplayProjectionTest(unittest.TestCase):
    def test_anchor_projects_with_the_scale_the_mesh_is_drawn_with(self):
        data = {"camera": {"position": [0, 1000, 0], "target": [0, 0, 0], "width_cm": 1000, "size": [500, 500]},
                "attachments": {}}
        sampler = type("Sampler", (), {"anchor_cm": lambda self, matrices, label: (100.0, 0.0, 200.0)})()
        tracks = LivePoseAttachments(type("Catalog", (), {"data": data})(), sampler, None,
                                     display_pixels_per_cm=.4)
        shown = tracks.project_matrices(None, "muzzle")
        self.assertAlmostEqual(abs(shown.x), 40)
        self.assertAlmostEqual(shown.y, -80)
        self.assertAlmostEqual(tracks.pixels_per_cm, .5)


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
