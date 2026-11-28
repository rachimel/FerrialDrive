"""교전의 묶음 제출을 실제 파츠·그림자 개별 제출 픽셀과 대조한다."""

import ctypes as ct
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.encounter_view import EncounterView
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.enemy_sprites import load_enemy_part_sprites
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.projectile_storage import EnemyProjectile
from ferrial_drive.combat.training_ground import GroundProjection
from ferrial_drive.diagnostics.timing import TimingRecorder
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.rendering.enemy_crowd_atlas import EnemyCrowdAtlas
from ferrial_drive.rendering.part_atlas_residency import AtlasFrameBudget
from ferrial_drive.rendering.part_shadow_map import GROUND_GEOMETRY_BUDGET_BYTES, MAX_GROUND_GEOMETRY_POSES
from ferrial_drive.rendering.pose_copy_batch import MIN_POSE_COPIES
from ferrial_drive.settings import GameSettings
from ferrial_drive.ui.pico_renderer import PicoRenderer


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 GPU 검사는 선택 실행한다.")
class EnemyBatchGpuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        combat = ROOT / "samples/combat_test_v1_5/encounter.json"
        movement = ROOT / "samples/sword_movement/movement_config.json"
        catalog = combat.parent / json.loads(combat.read_text(encoding="utf8"))["rendering"]["enemy_part_sprites"]
        upper_lower = json.loads(movement.read_text(encoding="utf8"))["upper_lower"]
        light = movement.parent / (Path(upper_lower["mesh_gameplay"]) / "lighting.json"
                                   if "mesh_gameplay" in upper_lower else upper_lower["pbr_lighting"])
        if not catalog.is_file() or not light.is_file():
            raise unittest.SkipTest("로컬 적 파츠와 조명 에셋이 필요하다.")
        cls.catalog, cls.light = catalog, light
        canvas = cls.enterClassContext(PicoCanvas(512, 512, "기체 묶음 픽셀 검사",
                                                 driver=getattr(cls, "driver", "opengl"), vsync=False))
        cls.pico = canvas.pico
        cls.sprites = load_enemy_part_sprites(catalog, cls.pico, light, GameSettings(texture_quality="medium"), TimingRecorder())
        if not cls.sprites:
            raise AssertionError("비교할 적 기종이 없다.")
        for sprite in cls.sprites.values():
            cls.addClassCleanup(sprite.close)

    def capture(self, paint):
        import numpy as np
        p = self.pico
        p.SDL_SetRenderDrawColor(p.renderer, 140, 170, 200, 255)
        p.SDL_RenderClear(p.renderer)
        paint()
        pixels = np.empty((512, 512, 4), dtype=np.uint8)
        self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                               pixels.ctypes.data_as(ct.c_void_p), 2048), 0)
        return pixels[:, :, :3].astype("int16")

    def compare(self, reference, batched, tolerance):
        import numpy as np
        baseline, result = self.capture(reference), self.capture(batched)
        mask = np.any(baseline != [140, 170, 200], axis=2) | np.any(result != [140, 170, 200], axis=2)
        self.assertGreater(mask.sum(), 100)
        difference = np.abs(baseline - result)[mask]
        self.assertLess(difference.mean(), 1)
        self.assertLessEqual(difference.max(), tolerance)
        np.testing.assert_array_equal(result, self.capture(batched))

    def test_first_move_and_attack_use_preloaded_pages_and_metadata(self):
        sprites = load_enemy_part_sprites(self.catalog, self.pico, self.light, GameSettings(texture_quality="medium"),
                                          TimingRecorder(), AtlasFrameBudget())
        for sprite in sprites.values():
            self.addCleanup(sprite.close)
        for kind, sprite in sprites.items():
            with self.subTest(kind=kind):
                resource = sprite.resource
                catalog = resource.catalog
                for motion in ("move", "attack"):
                    self.assertTrue(set(catalog.data["motions"][motion].values()) <= catalog.records.keys())
                self.assertLessEqual(resource.estimated_bytes, resource.cache_budget_bytes * 3 // 4)
                poses = [("move", direction, .125) for direction in ("s", "sw", "w", "nw", "n", "ne", "e", "se")]
                poses.extend(("attack", direction, .125) for direction in ("s", "n"))
                uploads = resource.cache.uploads
                sprite.prepare_frame(poses)
                self.assertEqual([sprite.display_playback(pose) for pose in poses], poses)
                self.assertEqual(resource.cache.uploads, uploads)
                self.assertIsNone(resource.residency.prefetch)

    def test_overlap_preserves_order_and_each_interpolation_phase(self):
        for kind, sprite in self.sprites.items():
            for motion in ("move", "attack", "break"):
                with self.subTest(kind=kind, motion=motion):
                    resource = sprite.resource
                    scale = 1 / resource.data["pixel_scale"]
                    clip = sprite.part_clip(motion, "s")
                    requests = [(i, motion, "0", (1 + i % 10 + i * .003) / 24,
                                 120 + (i % 7) * 35.7, 135 + (i // 7) * 16.35) for i in range(68)]
                    requests.append((68, motion, "0", requests[0][3], 240, 110))

                    def reference():
                        for _, _, _, seconds, x, y in requests:
                            resource.draw(clip, seconds, x, y, scale=scale, sample_shadow=False)

                    def batched():
                        copies = sprite.prepare_bodies(requests, scale)
                        self.assertEqual(len(copies), len(requests))
                        self.assertEqual(sprite.body_batch.submits, 2)
                        self.assertIs(copies[0][0], copies[68][0])
                        self.assertIsNot(copies[0][0], copies[10][0])
                        for enemy_id, *_ in requests:
                            sprite.body_batch.copy(copies[enemy_id])

                    self.compare(reference, batched, 4)

    def test_upscaled_sheet_preserves_individual_filters_and_order(self):
        from ferrial_drive.rendering.enemy_part_batch import EnemyPartBatch, EnemyUpscaleScratch
        from ferrial_drive.rendering.part_upscale import PartUpscaler

        scratch = EnemyUpscaleScratch(self.pico)
        self.addCleanup(scratch.close)
        for kind, sprite in self.sprites.items():
            resource = sprite.resource
            previous_mode = resource.upscaler.aa_mode
            self.addCleanup(self.set_upscale_mode, resource, previous_mode)
            batch = EnemyPartBatch(resource, scratch=scratch)
            self.addCleanup(batch.close)
            rows = [(i, motion, direction, (i + 1.23) / 24, 155 + i % 4 * 27.5, 160 + i * 18.25)
                    for i, (motion, direction) in enumerate(
                        (("move", "0"), ("attack", "2"), ("move", "0"), ("move", "4"),
                         ("attack", "2"), ("move", "4"), ("move", "0"), ("attack", "2")))]
            for mode, factor in (("off", 1.2), ("off", 1.85), ("smaa", 1.2), ("smaa", 1.85)):
                self.set_upscale_mode(resource, mode)
                with self.subTest(kind=kind, mode=mode, factor=factor):
                    scale = factor / resource.data["pixel_scale"]

                    def reference():
                        # 개별 확대 타깃의 이전 포즈 잔상을 픽셀 기준 이미지에 섞지 않는다.
                        original = resource.upscaler
                        try:
                            for _, motion, d, seconds, x, y in rows:
                                resource.upscaler = PartUpscaler(self.pico, mode)
                                try:
                                    resource.draw(f"{motion}/u{d}l{d}", seconds, x, y, scale=scale, sample_shadow=False)
                                finally:
                                    resource.upscaler.close()
                        finally:
                            resource.upscaler = original

                    def batched(direct_sheet=False):
                        copies = batch.prepare(rows, scale, direct_sheet=direct_sheet)
                        self.assertEqual(len(copies), len(rows))
                        self.assertEqual(batch.submits, 3)
                        for enemy_id, *_ in rows:
                            batch.copy(copies[enemy_id])

                    self.compare(reference, batched, 8)
                    if mode == "off":
                        with patch.object(resource, "stream_budget", AtlasFrameBudget()):
                            self.compare(reference, lambda: batched(direct_sheet=True), 8)

    @staticmethod
    def set_upscale_mode(resource, mode):
        with resource.upscaler.prepare_aa(mode) as apply:
            if apply:
                apply()

    def test_shared_gl_sheets_match_sdl_pixels_and_return_to_sdl(self):
        from ferrial_drive.rendering.enemy_gl_sheet import EnemyGlSheet

        for use_layers in (True, False):
            with self.subTest(use_layers=use_layers), patch.object(EnemyGlSheet, "use_smaa_layers", use_layers):
                self._compare_shared_gl_sheets()

    def _compare_shared_gl_sheets(self):
        from ferrial_drive.rendering.enemy_part_batch import EnemyPartBatch, EnemyUpscaleScratch

        scratch = EnemyUpscaleScratch(self.pico)
        self.addCleanup(scratch.close)
        batches = []
        for sprite in self.sprites.values():
            resource = sprite.resource
            self.addCleanup(self.set_upscale_mode, resource, resource.upscaler.aa_mode)
            self.set_upscale_mode(resource, "smaa")
            resource.residency.require((("move", "0"), ("attack", "2")))
            batch = EnemyPartBatch(resource, scratch=scratch)
            self.addCleanup(batch.close)
            batches.append(batch)

        def paint(direct, factor):
            prepared = []
            for index, batch in enumerate(batches):
                resource = batch.resource
                x = 100 + index * 125
                requests = [(1, "move", "0", .08, x, 230), (2, "attack", "2", .15, x + 14, 240)]
                with patch.object(resource, "stream_budget", AtlasFrameBudget()):
                    copies = batch.prepare(requests, factor / resource.data["pixel_scale"], direct_sheet=direct)
                self.assertEqual(len(copies), 2)
                prepared.append((batch, copies))
            for batch, copies in prepared:
                for record in copies.values():
                    batch.copy(record)
            p = self.pico
            p.SDL_SetRenderDrawColor(p.renderer, 10, 70, 180, 255)
            p.SDL_RenderDrawLine(p.renderer, 10, 12, 300, 163)

        for factor in (.9, 1.4, 1.85):
            with self.subTest(factor=factor):
                self.compare(lambda: paint(False, factor), lambda: paint(True, factor), 0)
        gl_sheet = scratch.gl_sheet
        self.assertIsNotNone(gl_sheet)
        self.assertEqual(len(gl_sheet.targets), 4 + len(batches))
        sampler = batches[-1].painter.sampler
        output = batches[-1].output
        self.pico.SDL_RenderFlush(self.pico.renderer)

        def state():
            return (sampler.integer(0x8CA6), sampler.integer(0x8B8D), sampler.integer(0x84E0),
                    sampler.integer(0x0BA2, 4), sampler.glIsEnabled(0x0BE2), sampler.glIsEnabled(0x0C11))

        before = state()
        with (self.assertRaisesRegex(RuntimeError, "드로우 실패"),
              gl_sheet.frame(sampler, (output.texture,)),
              gl_sheet.target(output.texture, output.size), gl_sheet.batch(sampler, blend=False)):
            raise RuntimeError("드로우 실패")
        self.assertEqual(state(), before)
        for batch in batches:
            batch.output.close(gl_sheet)
        self.assertEqual(len(gl_sheet.targets), 4)

    def test_shadow_geometry_cache_respects_rig_size_and_recent_use(self):
        for kind, sprite in self.sprites.items():
            with self.subTest(kind=kind):
                shadow = sprite.resource.shadow_map
                self.assertEqual(shadow.vertex_data.size, len(shadow.caster_indices) * 8 * 3 * 4)
                self.assertEqual(shadow.index_count, len(shadow.caster_indices) * 12 * 3)
                shadow.ground_geometry.clear()
                self.addCleanup(shadow.ground_geometry.clear)
                limit = shadow.ground_geometry_limit
                self.assertGreater(limit, 1)
                keys = [("move", 0, (i / 4, i / 4)) for i in range(limit + 1)]
                first = shadow.pose_geometry(keys[0], True)
                for key in keys[1:limit]:
                    shadow.pose_geometry(key, True)
                self.assertIs(shadow.pose_geometry(keys[0], True), first)
                shadow.pose_geometry(keys[-1], True)
                self.assertIn(keys[0], shadow.ground_geometry)
                self.assertNotIn(keys[1], shadow.ground_geometry)
                entries = shadow.ground_geometry.values()
                self.assertLessEqual(len(entries), MAX_GROUND_GEOMETRY_POSES)
                self.assertLessEqual(sum(len(vertices) for vertices, _ in entries), GROUND_GEOMETRY_BUDGET_BYTES)

    def test_depth_tiles_query_once_and_restore_on_failure(self):
        from ferrial_drive.rendering.enemy_shadow_batch import EnemyShadowBatch

        resource = next(iter(self.sprites.values())).resource
        shadow = resource.shadow_map
        sampler = shadow.depth_sampler
        motion = next(iter(shadow.tracks))
        vertices, _ = shadow.pose_geometry((motion, 0, (0, 0)), False)
        tiles = [((0, 0), vertices), ((shadow.ground_size, 0), vertices)]
        batch = EnemyShadowBatch(resource)
        self.addCleanup(batch.close)
        self.pico.SDL_RenderFlush(self.pico.renderer)

        def state():
            integers = tuple(sampler.integer(key, count) for key, count in
                             ((0x0BA2, 4), (0x0C10, 4), (0x8B8D, 1), (0x8CA6, 1), (0x8CAA, 1),
                              (0x85B5, 1), (0x8894, 1), (0x0B72, 1), (0x0B74, 1)))
            flags = tuple(sampler.glIsEnabled(key) for key in (0x0B71, 0x0B44, 0x0C11))
            clear = ct.c_double()
            shadow.GetDoublev(0x0B73, ct.byref(clear))
            return integers, flags, clear.value

        original = state()
        with (patch.object(sampler, "glGetIntegerv", wraps=sampler.glGetIntegerv) as integers,
              patch.object(shadow, "GetDoublev", wraps=shadow.GetDoublev) as clear,
              patch.object(shadow, "MapBufferRange", wraps=shadow.MapBufferRange) as upload,
              patch.object(shadow, "DrawElementsBaseVertex", wraps=shadow.DrawElementsBaseVertex) as draw):
            shadow.render_depth_tiles(batch.texture, tiles)
        self.assertEqual(clear.call_count, 1)
        self.assertEqual(integers.call_count, 8)
        self.assertEqual(upload.call_count, 1)
        self.assertEqual([call.args[-1] for call in draw.call_args_list], [0, shadow.vertex_count])
        self.assertEqual(state(), original)
        with patch.object(shadow, "MapBufferRange", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "정점 버퍼 매핑 실패"):
                shadow.render_depth_tiles(batch.texture, tiles)
        self.assertEqual(state(), original)

    def test_shared_pose_copies_preserve_pixels_overlap_and_rounding(self):
        sprite = self.sprites["small"]
        cache = sprite.shared_frames()
        if cache.copy_batch is None:
            self.skipTest("Numba가 필요하다.")
        points = [(-4.5, 100.5), (100.5, 112.5), (104.5, 116.5), (250.25, 185.75),
                  (503.5, 490.5)] * 3
        pose = sprite.part_clip("move", "s"), 3 / 24
        def render(placements):
            return cache.draw_shadows(pose, placements, .85, .5, 3)

        def individual():
            for point in points:
                render([point])

        p = self.pico
        sx, sy = ct.c_float(), ct.c_float()
        p.SDL_RenderGetScale(p.renderer, ct.byref(sx), ct.byref(sy))
        self.addCleanup(p.SDL_RenderSetScale, p.renderer, sx.value, sy.value)
        for scale in (1, .75):
            p.SDL_RenderSetScale(p.renderer, scale, scale)
            baseline = self.capture(individual)
            before = cache.copy_batch.submits
            result = self.capture(lambda: render(points))
            self.assertEqual(cache.copy_batch.submits, before + 1)
            self.assertTrue((baseline != [140, 170, 200]).any())
            self.assertTrue((baseline == result).all())
            self.capture(lambda: render(points[:MIN_POSE_COPIES - 1]))
            self.assertEqual(cache.copy_batch.submits, before + 1)

    def test_shadows_across_tile_eviction_and_instance_limit(self):
        for kind, sprite in self.sprites.items():
            with self.subTest(kind=kind):
                scale = 1 / sprite.resource.data["pixel_scale"]
                groups = []
                for face in ("s", "ne", "w", "n", "sw", "e", "se", "nw"):
                    for i in range(10):
                        n = len(groups)
                        points = [(130 + n % 8 * 27.5, 140 + n % 5 * 23.8), (145 + n % 8 * 26.1, 155 + n % 5 * 22.7)]
                        groups.append(((sprite.part_clip("move", face), i / 24), points))

                def reference():
                    for pose, positions in groups:
                        sprite.draw_ground_shadows(pose, positions, scale, .45, 3)

                def batched():
                    count, submits = sprite.draw_near_shadows(groups, scale, .45, 3)
                    self.assertEqual((count, submits), (160, 3))

                self.compare(reference, batched, 8)

    def test_shared_body_runs_keep_depth_order_lock_and_attack_effects(self):
        config = json.loads((ROOT / "samples/combat_test_v1_5/encounter.json").read_bytes())
        config["rendering"]["shared_frame_distance_m"] = 10
        config["spawns"] = [{"id": str(i), "profile": "medium" if i == 8 else "small",
                             "position_m": [500 + (i % 3) * 2, 500 + i * .8]} for i in range(20)]
        encounter = EnemyEncounter(config, map_size_m=1000, player_radius_m=2.5)
        active = encounter.enemies["8"]
        active.phase, active.attack_kind = "active", "ranged"
        projection = GroundProjection(8, .5)
        camera = LookAheadCamera(512, 512)
        camera.reset(projection.project((500, 500)))
        renderer = PicoRenderer({"small": ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"}, {"small": 12})
        self.addCleanup(renderer.close)
        view = EncounterView(renderer, camera, projection, backend="immediate")
        self.addCleanup(view.primitives.close)
        view.sprites = self.sprites

        def draw():
            view.draw(encounter, {}, (512, 512), player_position_m=(400, 400), locked_id="13")

        with patch.object(view, "_shared_body_key", return_value=None):
            baseline = self.capture(draw)
            expected = dict(view.primitives.stats)
        result = self.capture(draw)
        self.assertTrue((baseline != [140, 170, 200]).any())
        self.assertTrue((result == baseline).all())
        self.assertEqual(view.primitives.stats, expected)
        self.assertEqual(expected["shared_frame_draws"], 19)

    def test_single_far_enemy_uses_atlas_without_preparing_pbr(self):
        import numpy as np

        path = ROOT / "samples/combat_test_v1_5/encounter.json"
        config = json.loads(path.read_bytes())
        atlas_path = (path.parent / config["rendering"]["enemy_repacked_sprites"]).with_name("crowd_atlas.json")
        if not atlas_path.is_file():
            self.skipTest("로컬 군집 아틀라스가 필요하다.")
        config["spawns"] = [{"id": "far", "profile": "small", "position_m": [500, 500]}]
        encounter = EnemyEncounter(config, map_size_m=1000, player_radius_m=2.5)
        projection = GroundProjection(8, .5)
        camera = LookAheadCamera(512, 512)
        camera.reset(projection.project((500, 500)))
        renderer = PicoRenderer({"small": ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"}, {"small": 12})
        self.addCleanup(renderer.close)
        view = EncounterView(renderer, camera, projection, backend="immediate")
        self.addCleanup(view.primitives.close)
        view.crowd_atlas = EnemyCrowdAtlas(self.pico, atlas_path)
        self.addCleanup(view.crowd_atlas.close)
        sprite = self.sprites["small"]
        view.sprites = {"small": sprite}

        with patch.object(sprite, "prepare_frame") as prepare, patch.object(sprite.resource, "get") as get:
            pixels = self.capture(lambda: view.draw(encounter, {}, (512, 512), player_position_m=(400, 400)))
            shadow_pixels = self.capture(lambda: view.draw(encounter, {}, (512, 512), player_position_m=(400, 400),
                                                           shadow_opacity=.5))
            prepare.assert_not_called()
            get.assert_not_called()
        self.assertEqual(view.primitives.stats["crowd_atlas_draws"], 1)
        self.assertEqual(view.primitives.stats["pbr_pose_requests"], 0)
        self.assertEqual(view.primitives.stats["shadow_draws"], 1)
        self.assertGreater(np.any(pixels != shadow_pixels, axis=2).sum(), 0)
        self.assertGreater(np.any(pixels[200:270, 200:312] != [140, 170, 200], axis=2).sum(), 100)

        with patch.object(sprite, "prepare_frame") as prepare:
            view.draw(encounter, {}, (512, 512), player_position_m=(400, 400), locked_id="far")
            prepare.assert_called_once()
        self.assertEqual(view.primitives.stats["crowd_atlas_draws"], 0)

    def test_fixed_atlas_batches_preserve_overlap_locks_and_attack_effects(self):
        import numpy as np

        path = ROOT / "samples/combat_test_v1_5/encounter.json"
        config = json.loads(path.read_bytes())
        atlas_path = (path.parent / config["rendering"]["enemy_repacked_sprites"]).with_name("crowd_atlas.json")
        if not atlas_path.is_file():
            self.skipTest("로컬 군집 아틀라스가 필요하다.")
        config["spawns"] = [{"id": str(i), "profile": "small" if i % 2 else "medium",
                             "position_m": [501 + (i % 3) * .7, 499 + i * .36]} for i in range(24)]
        encounter = EnemyEncounter(config, map_size_m=1000, player_radius_m=2.5)
        for index, kind in ((7, "melee"), (12, "ranged")):
            enemy = encounter.enemies[str(index)]
            enemy.phase, enemy.attack_kind = "active", kind
            enemy.remaining_seconds = enemy.profile.active_seconds * .5
        projection = GroundProjection(10, .5)
        camera = LookAheadCamera(512, 512)
        camera.reset(projection.project((500, 500)))
        renderer = PicoRenderer({"small": ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"}, {"small": 12})
        self.addCleanup(renderer.close)
        view = EncounterView(renderer, camera, projection, backend="immediate")
        self.addCleanup(view.primitives.close)
        view.sprites = self.sprites
        atlas = view.crowd_atlas = EnemyCrowdAtlas(self.pico, atlas_path)
        self.addCleanup(atlas.close)

        def draw():
            view.draw(encounter, {}, (512, 512), player_position_m=(400, 400), locked_id="17",
                      shadow_opacity=.54)

        with patch.object(view, "batch_crowd_atlas", False):
            baseline = self.capture(draw)
        with patch.object(atlas, "_submit_quads", wraps=atlas._submit_quads) as submits:
            batched = self.capture(draw)
        self.assertEqual(view.primitives.stats["crowd_atlas_draws"], 23)
        self.assertEqual(view.primitives.stats["crowd_atlas_batched_bodies"], 21)
        # 그림자 1묶음과 두 공격 이펙트·록온으로 나뉜 본체 4묶음
        self.assertEqual(submits.call_count, 5)
        self.assertGreater(np.any(baseline[200:305, 201:321] != [140, 170, 200], axis=2).sum(), 100)
        self.assertLessEqual(np.abs(batched - baseline).max(), 1)

        with patch("ferrial_drive.rendering.enemy_crowd_atlas.MAX_QUADS", 6), \
                patch.object(atlas, "_submit_quads", wraps=atlas._submit_quads) as submits:
            split = self.capture(draw)
        self.assertEqual(submits.call_count, 9)
        np.testing.assert_array_equal(split, batched)

        if getattr(self.pico, "fdrive_native_gl", None):
            view.upload_crowd_frame = True
            streamed = self.capture(draw)
            stats = view.primitives.stats
            self.assertEqual(stats["crowd_frame_uploads"], 1)
            self.assertEqual(stats["crowd_frame_instances"], 46)
            self.assertGreater(stats["crowd_frame_submits"], 1)
            self.assertLessEqual(np.abs(streamed - batched).max(), 1)

            view.upload_crowd_frame = False
            view.compute_crowd_frame = True
            computed = self.capture(draw)
            stats = view.primitives.stats
            self.assertEqual(stats["crowd_compute_dispatches"], 1)
            self.assertGreater(stats["crowd_compute_input_bytes"], 0)
            self.assertGreater(stats["crowd_frame_submits"], 1)
            self.assertLessEqual(np.abs(computed - batched).max(), 1)

            view.force_crowd_layers = True
            stages = []
            config["spawns"].append({"id": "human", "profile": "humanoid", "position_m": [501, 503]})
            encounter = EnemyEncounter(config, map_size_m=1000, player_radius_m=2.5)
            for owner, x in (("human", 503), ("12", 502), ("7", 501)):
                point = Vec2(x, 501)
                encounter.projectiles.append(EnemyProjectile(owner, point, point, Vec2(1, 0), 100, 5, 1))

            draw_bodies = view._draw_bodies
            prepare_compute = atlas.prepare_compute
            compute_kinds = set()
            owners = {view.point(bullet.position_m, 48)[0]: encounter.enemies[bullet.owner].profile.kind
                      for bullet in encounter.projectiles}

            def record_bodies(rows, *args, **kwargs):
                stages.append((rows[0][2].profile.kind, "body"))
                draw_bodies(rows, *args, **kwargs)

            def record_projectiles(segments, flush):
                self.assertEqual(len(segments), 1)
                stages.append((owners[segments[0][2]], "attack"))

            def record_compute(scope, runs, *args, **kwargs):
                runs = [tuple(run) for run in runs]
                compute_kinds.update(row[2].profile.kind for run in runs for row in run)
                return prepare_compute(scope, runs, *args, **kwargs)

            expected = [(kind, part) for kind in ("small", "medium", "humanoid") for part in ("body", "attack")]
            with (patch.object(view, "_draw_bodies", side_effect=record_bodies),
                  patch.object(atlas, "prepare_compute", side_effect=record_compute),
                  patch.object(view, "draw_projectiles", side_effect=record_projectiles)):
                self.capture(draw)
                self.assertEqual(stages, expected)
                self.assertIn("medium", compute_kinds)
                self.assertGreaterEqual(view.primitives.stats["crowd_layered_body_submits"], 2)
                self.assertEqual(view.primitives.stats["crowd_frame_submits"],
                                 1 + view.primitives.stats["crowd_layered_body_submits"])
                stages.clear()
                view.compute_crowd_frame = False
                self.capture(draw)
                self.assertEqual(stages, expected)
                self.assertEqual(view.primitives.stats["crowd_layered_body_submits"], 0)

    def test_tall_crowd_atlas_draws_body_and_shadow_below_square_extent(self):
        width, height = 1024, 1088
        pixels = bytearray(width * height * 4)
        for y in range(1050, 1082):
            start = (width * y + 8) * 4
            pixels[start:start + 128] = bytes((70, 22, 14, 255) if y < 1066 else (0, 0, 0, 255)) * 32
        body = [8, 1050, 32, 16, -16, -32, 32, 16]
        shadow = [8, 1066, 32, 16, -16, -8, 32, 16]
        fallen_shadow = [8, 1066, 32, 16, -24, -8, 48, 16]
        document = {"version": 3, "size": [width, height],
                    "profiles": {"humanoid": {"move": {"starts": [0], "directions": {"s": [body]}}}},
                    "shadows": {"humanoid": {"s": shadow}},
                    "shadow_clips": {"humanoid": {"knockdown": {"starts": [0, .5],
                                      "directions": {"s": [shadow, fallen_shadow]}}}}}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "crowd_atlas.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            path.with_suffix(".rgba.zlib").write_bytes(zlib.compress(pixels))
            atlas = EnemyCrowdAtlas(self.pico, path)
        self.addCleanup(atlas.close)
        placement = ("humanoid", ("move", "s", 0), 100, 120, 1)
        ground = ("humanoid", "s", 100, 120, 1, 16)
        self.assertEqual(atlas._shadow_rect(*ground, ("knockdown", "s", .2))[1], (84, 112, 32, 16))
        self.assertEqual(atlas._shadow_rect(*ground, ("knockdown", "s", .6))[1], (76, 112, 48, 16))
        shadows = [(*ground, ("knockdown", "s", .6))]
        self.assertTrue(atlas.supports(*placement[:2]))

        def draw(batched):
            atlas.draw_shadows(shadows, .6, batched=batched)
            if batched:
                atlas.draw_bodies([placement])
            else:
                atlas.draw(*placement)

        self.compare(lambda: draw(False), lambda: draw(True), 1)

    def test_deferred_shades_both_profiles_once_and_keeps_body_placement(self):
        from ferrial_drive.rendering.enemy_deferred_pbr import EnemyDeferredPbr

        requests = {"small": [("a", "move", "0", .18, 180, 240), ("b", "attack", "1", .35, 210, 265)],
                    "medium": [("c", "move", "3", .4, 260, 240), ("d", "attack", "4", .5, 275, 260)]}
        deferred = EnemyDeferredPbr(self.pico)
        self.addCleanup(deferred.close)

        def draw_reference():
            for kind, rows in requests.items():
                sprite = self.sprites[kind]
                records = sprite.prepare_bodies(rows, .7)
                self.assertEqual(len(records), 2)
                for enemy_id, *_ in rows:
                    sprite.body_batch.copy(records[enemy_id])

        def draw_deferred():
            records = deferred.prepare(requests, self.sprites, .7)
            self.assertEqual((len(records), deferred.light_submits), (4, 1))
            for rows in requests.values():
                for enemy_id, *_ in rows:
                    deferred.copy(records[enemy_id])

        self.compare(draw_reference, draw_deferred, 8)

    def test_deferred_texture_tracking_preserves_surface_and_depth_pixels(self):
        import numpy as np
        from ferrial_drive.rendering.atlas_texture_cache import AtlasTextureBindings
        from ferrial_drive.rendering.enemy_deferred_pbr import EnemyDeferredPbr

        requests = {"small": [("a", "move", "0", .18, 200, 250),
                              ("b", "move", "1", .40, 205, 251),
                              ("c", "attack", "2", .35, 212, 255)]}
        ranks = {"a": 3, "b": 2, "c": 1}
        for depth in (False, True):
            with self.subTest(depth=depth):
                renderer = EnemyDeferredPbr(self.pico, screen_depth=depth, batch_upload=depth)
                self.addCleanup(renderer.close)

                def draw():
                    records = renderer.prepare(requests, self.sprites, .7, body_depth_ranks=ranks if depth else None)
                    self.assertEqual(len(records), len(ranks))
                    for enemy_id in ranks:
                        renderer.copy(records[enemy_id])

                self.capture(draw)
                with patch.object(AtlasTextureBindings, "__enter__", return_value=None):
                    baseline = self.capture(draw)
                self.assertGreater(np.any(baseline != [140, 170, 200], axis=2).sum(), 100)
                np.testing.assert_array_equal(baseline, self.capture(draw))

    def test_deferred_depth_skips_covered_tile_pixels_and_preserves_blending(self):
        import numpy as np
        from ferrial_drive.rendering.enemy_deferred_pbr import EnemyDeferredPbr

        requests = {"small": [("behind", "move", "0", .18, 202, 230),
                              ("front", "move", "0", .18001, 204, 230)]}
        ranks = {"behind": 2, "front": 1}
        baseline = EnemyDeferredPbr(self.pico)
        uniforms = EnemyDeferredPbr(self.pico, screen_depth=True, batch_upload=False)
        experiment = EnemyDeferredPbr(self.pico, screen_depth=True)
        cached = EnemyDeferredPbr(self.pico, screen_depth=True, cache_keypose_samples=True)
        fp16 = EnemyDeferredPbr(self.pico, screen_depth=True, cache_keypose_samples=True, keypose_samples_fp16=True)
        offsets = EnemyDeferredPbr(self.pico, screen_depth=True, cache_keypose_samples=True,
                                   keypose_samples_fp16=True, keypose_samples_offsets=True)
        for renderer in (baseline, uniforms, experiment, cached, fp16, offsets):
            self.addCleanup(renderer.close)

        def draw(renderer, *, behind_only=False):
            records = renderer.prepare(requests, self.sprites, .7, body_depth_ranks=ranks)
            self.assertEqual(len(records), len(ranks))
            for enemy_id in sorted(ranks, key=ranks.get, reverse=True):
                if not behind_only or enemy_id == "behind":
                    renderer.copy(records[enemy_id])

        def compare_fp16(renderer, reference, tiles):
            result = self.capture(lambda: draw(renderer))
            error = np.abs(reference - result)
            nonbackground = np.any(reference != [140, 170, 200], axis=2) | np.any(result != [140, 170, 200], axis=2)
            self.assertEqual(renderer.keypose_cached_tiles, tiles)
            mean_error = error[nonbackground].mean()
            self.assertLess(mean_error, .5)
            self.assertLess(np.any(error[nonbackground] > 4, axis=1).mean(), .01)
            np.testing.assert_array_equal(result, self.capture(lambda: draw(renderer)))
            return mean_error

        reference = self.capture(lambda: draw(baseline))
        result = self.capture(lambda: draw(experiment))
        np.testing.assert_array_equal(reference, result)
        np.testing.assert_array_equal(self.capture(lambda: draw(uniforms)), result)
        np.testing.assert_array_equal(self.capture(lambda: draw(cached)), result)
        self.assertEqual(cached.keypose_cached_tiles, 2)
        self.assertGreater(cached.keypose_buffer.storage_bytes, 16)
        absolute_error = compare_fp16(fp16, result, 2)
        self.assertLessEqual(compare_fp16(offsets, result, 2), absolute_error)
        self.assertEqual(fp16.keypose_buffer.sample_bytes * 2, cached.keypose_buffer.sample_bytes)
        self.assertLessEqual(fp16.keypose_buffer.storage_bytes, cached.keypose_buffer.storage_bytes)
        self.assertEqual(offsets.keypose_buffer.storage_bytes, fp16.keypose_buffer.storage_bytes)
        self.assertEqual((experiment.depth_submits, experiment.depth_bodies, experiment.depth_tested_tiles), (1, 2, 2))
        self.assertEqual((uniforms.instance_uploads, uniforms.instance_upload_bytes), (6, 192))
        self.assertEqual((experiment.instance_uploads, experiment.instance_upload_bytes), (1, 96))

        full = self.capture(lambda: draw(baseline, behind_only=True))
        culled = self.capture(lambda: draw(experiment, behind_only=True))
        background = np.array([140, 170, 200])
        removed = np.any(full != background, axis=2) & np.all(culled == background, axis=2)
        self.assertGreater(removed.sum(), 50)
        self.assertGreater(np.any(culled != background, axis=2).sum(), 20)

        requests["small"].append(("reused", "move", "0", .18, 414, 465))
        ranks["reused"] = 3
        result = self.capture(lambda: draw(experiment))
        np.testing.assert_array_equal(self.capture(lambda: draw(uniforms)), result)
        np.testing.assert_array_equal(self.capture(lambda: draw(cached)), result)
        self.assertEqual(cached.keypose_cached_tiles, 1)
        compare_fp16(fp16, result, 1)
        compare_fp16(offsets, result, 1)
        self.assertEqual((experiment.depth_bodies, experiment.depth_tested_tiles), (3, 1))
        self.assertEqual((experiment.instance_uploads, experiment.instance_upload_bytes), (1, 144))

        requests["small"] = [("behind", "move", "0", .18, 12, 230)]
        requests["medium"] = [("front", "attack", "4", .500012, 21, 230)]
        del ranks["reused"]
        result = self.capture(lambda: draw(experiment))
        # 클리핑된 쿼드의 픽셀 중심을 두 패스에서 같게 계산할 때 최종 RGBA8에 반올림 차이가 날 수 있다.
        np.testing.assert_allclose(self.capture(lambda: draw(cached)), result, rtol=0, atol=1)
        self.assertEqual(cached.keypose_cached_tiles, 2)
        compare_fp16(fp16, result, 2)
        compare_fp16(offsets, result, 2)

        del requests["medium"]
        del ranks["front"]
        result = self.capture(lambda: draw(experiment))
        np.testing.assert_array_equal(self.capture(lambda: draw(cached)), result)
        np.testing.assert_array_equal(self.capture(lambda: draw(fp16)), result)
        np.testing.assert_array_equal(self.capture(lambda: draw(offsets)), result)
        self.assertEqual(cached.keypose_cached_tiles, 0)
        self.assertEqual(fp16.keypose_cached_tiles, 0)
        self.assertEqual(offsets.keypose_cached_tiles, 0)

    def test_deferred_box_mask_submits_both_profiles_once(self):
        import numpy as np
        from ferrial_drive.rendering.enemy_shadow_batch import EnemyBoxMask

        mask = EnemyBoxMask(self.pico)
        self.addCleanup(mask.close)
        groups = {"small": [(("move/u0l0", .18), [(200, 260), (213, 255)])],
                  "medium": [(("move/u3l3", .4), [(242, 264)])]}
        pixels = self.capture(lambda: self.assertEqual(mask.draw(groups, self.sprites, 1, .5, (512, 512)), 3))
        self.assertEqual(mask.submits, 1)
        self.assertGreater(np.any(pixels != [140, 170, 200], axis=2).sum(), 100)

    def test_one_shadow_tile_spans_multiple_placement_batches(self):
        sprite = self.sprites["medium"]
        scale = .77 / sprite.resource.data["pixel_scale"]
        points = [(35.25 + i % 9 * 51, 72.75 + i // 9 * 42) for i in range(71)]
        groups = [((sprite.part_clip("move", "se"), .125), points),
                  ((sprite.part_clip("attack", "n"), .25), points[-3:])]

        def individual():
            for pose, positions in groups:
                sprite.draw_ground_shadows(pose, positions, scale, .55, 3)

        def batched():
            self.assertEqual(sprite.draw_near_shadows(groups, scale, .55, 3), (74, 2))

        self.compare(individual, batched, 8)

    def test_shared_texture_can_cross_only_disjoint_bodies(self):
        sprite = self.sprites["small"]
        cache = sprite.shared_frames()
        zoom = 1 / (sprite.scale * sprite.resource.data["pixel_scale"])
        renderer = PicoRenderer({}, {})
        self.addCleanup(renderer.close)
        view = EncounterView(renderer, None, None, backend="immediate")
        self.addCleanup(view.primitives.close)
        enemy = SimpleNamespace(profile=SimpleNamespace(kind="small"), phase="move")
        rows = []
        placements = [("s", 90), ("e", 430)] * 4 + [("e", 97), ("s", 99)]
        for i, (direction, x) in enumerate(placements):
            rows.append((210 + i, x, enemy, sprite, ("move", direction, 0.), True))

        def paint():
            for foot, x, _, _, (motion, direction, _), _ in rows:
                cache.draw(sprite.part_clip(motion, direction), 0, x, foot, sprite.scale * zoom)

        baseline = self.capture(paint)
        runs = list(view._body_runs(rows, zoom))
        self.assertEqual([(key[3], len(points)) for key, points, _ in runs], [("s", 4), ("e", 5), ("s", 1)])

        def batched():
            for (_, _, motion, direction, index), points, _ in runs:
                cache.draw_bodies(sprite.part_clip(motion, direction), index, points, sprite.scale * zoom)

        self.assertTrue((baseline != [140, 170, 200]).any())
        self.assertTrue((baseline == self.capture(batched)).all())


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 GPU 검사는 선택 실행한다.")
class NativeCrowdUploadTests(unittest.TestCase):
    driver = "native_gl"
    setUpClass = classmethod(EnemyBatchGpuTests.setUpClass.__func__)
    capture = EnemyBatchGpuTests.capture
    test_frame_upload_preserves_order = EnemyBatchGpuTests.test_fixed_atlas_batches_preserve_overlap_locks_and_attack_effects

    def test_world_smaa_resolves_once_before_the_hud_and_restores_transforms(self):
        from ferrial_drive.rendering.smaa import WorldSmaa
        from ferrial_drive.ui.components import Rect

        p = self.pico
        renderer = PicoRenderer({}, {})
        self.addCleanup(renderer.close)
        world = WorldSmaa(p, TimingRecorder())
        self.addCleanup(world.close)
        target = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_TARGET, 192, 128)
        self.assertTrue(target)
        self.addCleanup(p.SDL_DestroyTexture, target)
        self.assertEqual(p.SDL_SetRenderTarget(p.renderer, target), 0)
        self.addCleanup(p.SDL_SetRenderTarget, p.renderer, None)
        p.SDL_RenderSetScale(p.renderer, 2, 2)
        p.SDL_RenderSetViewport(p.renderer, ct.byref(p.SDL_Rect(5, 4, 90, 60)))
        p.SDL_RenderSetClipRect(p.renderer, ct.byref(p.SDL_Rect(0, 0, 60, 50)))
        transform = renderer.draw_transform()
        with world.frame(renderer):
            self.assertEqual(renderer.draw_transform(), transform)
            renderer.clear("#182838")
            renderer.rect(Rect(4, 4, 32, 24), "#B0C0D0")
            renderer.rect(Rect(22, 10, 24, 18), "#406080")
        self.assertEqual(world.report()["draws"], 1)
        self.assertEqual(world.report()["size"], (192, 128))
        self.assertEqual(renderer.draw_transform(), transform)
        renderer.rect(Rect(36, 36, 7, 7), "#11E755")
        pixels = (ct.c_ubyte * (192 * 128 * 4))()
        self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32, pixels, 192 * 4), 0)
        for x, y, expected in ((30, 28, (176, 192, 208)), (74, 48, (64, 96, 128)),
                               (87, 85, (17, 231, 85))):
            pixel = (y * 192 + x) * 4
            self.assertEqual(tuple(pixels[pixel:pixel + 3]), expected)
        self.assertEqual(p.SDL_SetRenderTarget(p.renderer, None), 0)
        with world.frame(renderer):
            renderer.clear("#182838")
        self.assertEqual(world.report()["draws"], 2)
        self.assertEqual(world.report()["size"], renderer.draw_transform()[2])

    def test_program_binary_reuses_disk_and_rebuilds_changed_or_invalid_entries(self):
        from ferrial_drive.rendering.gl_program import FRAGMENT_STAGE, VERTEX_STAGE, ShaderProgram
        from ferrial_drive.rendering.program_binary_cache import ProgramBinaryCache

        stages = ((VERTEX_STAGE, b"#version 120\nvoid main(){gl_Position=gl_Vertex;}"),
                  (FRAGMENT_STAGE, b"#version 120\nvoid main(){gl_FragColor=vec4(0.25);}"))
        changed = (stages[0], (FRAGMENT_STAGE, stages[1][1].replace(b"0.25", b"0.50")))
        with TemporaryDirectory() as folder:
            try:
                cold = ProgramBinaryCache(self.pico, folder)
                warm = ProgramBinaryCache(self.pico, folder)
            except RuntimeError as error:
                self.skipTest(str(error))
            with patch.object(self.pico, "fdrive_program_cache", cold, create=True):
                ShaderProgram(self.pico, stages).close()
                ShaderProgram(self.pico, stages).close()
            self.assertEqual((cold.stats["source_links"], cold.stats["memory_hits"]), (1, 1))
            key = warm.key(stages)
            self.assertNotEqual(key, warm.key(changed))
            with patch.object(self.pico, "fdrive_program_cache", warm, create=True):
                ShaderProgram(self.pico, stages).close()
                self.assertEqual(warm.stats["disk_hits"], 1)
                ShaderProgram(self.pico, changed).close()
                self.assertEqual(warm.stats["source_links"], 1)
                warm.memory.pop(key)
                (Path(folder) / f"{key}.bin").write_bytes(b"incomplete")
                ShaderProgram(self.pico, stages).close()
            self.assertEqual((warm.stats["rejected"], warm.stats["source_links"]), (1, 2))

    def test_humanoid_instanced_tiles_preserve_overlap_and_pose_shadows(self):
        import numpy as np

        from ferrial_drive.combat.humanoid_mesh import HumanoidMesh

        path = ROOT / "game/training_encounter.json"
        config = json.loads(path.read_bytes())
        catalog = path.parent / config["rendering"]["humanoid_runtime_mesh"]
        if not catalog.is_file():
            self.skipTest("로컬 인간형 glTF 패키지가 필요하다.")
        config["spawns"] = [{"id": f"human-{i}", "profile": "humanoid",
                             "position_m": [484 + i * 3, 496 + (i % 3) * 3]} for i in range(11)]
        encounter = EnemyEncounter(config, map_size_m=1000, player_radius_m=2.5)
        for i, enemy in enumerate(encounter.enemies.values()):
            enemy.phase = "active"
            enemy.attack_kind = "ranged" if i % 2 else "melee"
            enemy.remaining_seconds = enemy.profile.active_seconds * (i+1) / 12
            enemy.facing = Vec2(1 if i % 2 else -1, .4)
        projection = GroundProjection(10, .5)
        camera = LookAheadCamera(512, 512)
        camera.reset(projection.project((500, 500)))
        renderer = PicoRenderer({"small": ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"}, {"small": 12})
        self.addCleanup(renderer.close)
        for aa, bicubic in (("off", False), ("smaa", False), ("off", True)):
            with self.subTest(aa=aa, bicubic=bicubic):
                view = EncounterView(renderer, camera, projection, backend="immediate")
                self.addCleanup(view.close)
                view.show_test_status = False
                view.force_crowd_layers = True
                mesh = view.humanoid_mesh = HumanoidMesh(self.pico, catalog, self.light,
                    GameSettings(texture_quality="high", upscale_aa=aa), TimingRecorder(), 1.25,
                    bicubic_upscale=bicubic)

                def draw():
                    view.draw(encounter, {}, (512, 512), shadow_opacity=.54, shadow_softness_pixels=2)

                reference = self.capture(draw)
                mesh.use_instances = True
                result = self.capture(draw)
                report = mesh.mesh.instance_batch.report()
                self.assertEqual((report["body_instances"], report["shadow_instances"]), (11, 11))
                self.assertLess(report["body_submits"], 11)
                self.assertEqual(report["shadow_submits"], 1 if bicubic else 2)
                if bicubic:
                    self.assertEqual(report["body_submits"], 1)
                self.assertEqual(view.primitives.stats["humanoid_mesh_draws"], 11)
                delta = np.abs(reference - result)
                changed = np.any(delta > 6, axis=2)
                self.assertLess(float(delta.mean()), .03)
                self.assertLess(np.count_nonzero(changed), 160 if aa == "off" else 80,
                                (int(delta.max()), float(delta.mean())))

    def test_humanoid_mesh_uses_animated_pose_and_transition_without_atlas(self):
        import numpy as np

        from ferrial_drive.combat.humanoid_mesh import HumanoidMesh

        path = ROOT / "game/training_encounter.json"
        config = json.loads(path.read_bytes())
        catalog = path.parent / config["rendering"]["humanoid_runtime_mesh"]
        if not catalog.is_file():
            self.skipTest("로컬 인간형 glTF 패키지가 필요하다.")
        config["spawns"] = [{"id": "human", "profile": "humanoid", "position_m": [500, 500]}]
        encounter = EnemyEncounter(config, map_size_m=1000, player_radius_m=2.5)
        enemy = encounter.enemies["human"]
        projection = GroundProjection(10, .5)
        camera = LookAheadCamera(512, 512)
        camera.reset(projection.project((500, 500)))
        renderer = PicoRenderer({"small": ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"}, {"small": 12})
        self.addCleanup(renderer.close)
        view = EncounterView(renderer, camera, projection, backend="immediate")
        self.addCleanup(view.close)
        view.show_test_status = False
        view.force_crowd_layers = True
        mesh = view.humanoid_mesh = HumanoidMesh(self.pico, catalog, self.light,
            GameSettings(texture_quality="high", upscale_aa="off"), TimingRecorder(), 1.25)
        self.assertEqual(mesh.mesh.texture_size, 256)

        def draw():
            view.draw(encounter, {}, (512, 512), shadow_opacity=.54)

        a = self.capture(draw)
        first = mesh.poses[enemy.eid][2]
        enemy.phase, enemy.attack_kind = "active", "ranged"
        enemy.remaining_seconds = enemy.profile.active_seconds
        encounter.elapsed_seconds += 1 / 60
        self.capture(draw)
        found = mesh.poses[enemy.eid][2]
        self.assertEqual(mesh.poses[enemy.eid][1], "fire")
        np.testing.assert_allclose(first.joint_matrices, found.joint_matrices, atol=1e-6)
        encounter.elapsed_seconds += 1 / 60
        enemy.remaining_seconds -= 1 / 60
        b = self.capture(draw)
        self.assertFalse(np.allclose(mesh.poses[enemy.eid][2].joint_matrices, found.joint_matrices))
        self.assertGreater(int(np.any(a != b, axis=2).sum()), 100)
        self.assertEqual(view.primitives.stats["humanoid_mesh_draws"], 1)
        self.assertEqual(view.primitives.stats["shadow_draws"], 1)

    def test_humanoid_batched_poses_match_single_pose(self):
        import numpy as np

        from ferrial_drive.combat.humanoid_mesh import HumanoidMesh

        path = ROOT / "game/training_encounter.json"
        config = json.loads(path.read_bytes())
        catalog = path.parent / config["rendering"]["humanoid_runtime_mesh"]
        if not catalog.is_file():
            self.skipTest("로컬 인간형 glTF 패키지가 필요하다.")
        mesh = HumanoidMesh(self.pico, catalog, self.light,
                            GameSettings(texture_quality="high", upscale_aa="off"), TimingRecorder(), 1.25)
        self.addCleanup(mesh.close)
        runtime = mesh.mesh
        previous = runtime.enemy_body("move", .037, True, 0).local_transforms
        requests = []
        for name, duration in mesh.durations.items():
            for t, yaw, source, weight in ((-.31, -185, None, 1), (0., 48, previous, 0),
                                           (duration * .67, 128, previous, .455), (duration + .1, 215, None, 1)):
                requests.append((name, t, yaw, source, weight))
        expected = [runtime.enemy_body(name, t, name == "move", yaw, blend_from=source, weight=weight)
                    for name, t, yaw, source, weight in requests]
        for one, batched in zip(expected, runtime.enemy_bodies(requests), strict=True):
            for key, values in one.local_transforms.items():
                np.testing.assert_allclose(batched.local_transforms[key], values, rtol=1e-6, atol=1e-6)
            np.testing.assert_allclose(batched.joint_matrices, one.joint_matrices, rtol=1e-6, atol=1e-6)
            np.testing.assert_allclose(batched.palettes[0][1], one.palettes[0][1], rtol=1e-6, atol=1e-6)
            np.testing.assert_allclose(runtime.enemy_anchor(batched, mesh.muzzle_bone, mesh.muzzle_offset_m),
                                       runtime.enemy_anchor(one, mesh.muzzle_bone, mesh.muzzle_offset_m), atol=1e-4)

    def test_compute_keeps_depth_order_across_workgroups_and_compacts_culled_rows(self):
        from contextlib import ExitStack

        import numpy as np

        from ferrial_drive.diagnostics.gpu_profile import Uhd630Profile

        width = 1024
        pixels = bytearray(width * width * 4)
        for y in range(4, 20):
            start = (y * width + 4) * 4
            pixels[start:start + 32 * 4] = bytes((128, 0, 0, 128)) * 16 + bytes((0, 0, 128, 128)) * 16
        poses = [[4, 4, 16, 16, -8, -16, 16, 16], [20, 4, 16, 16, -8, -16, 16, 16]]
        document = {"version": 2, "size": width, "profiles": {
            "small": {"move": {"starts": [0, .5], "directions": {"s": poses}}}},
            "shadow_clips": {"small": {"move": {"starts": [0, .5], "directions": {"s": poses[::-1]}}}}}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "crowd_atlas.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            path.with_suffix(".rgba.zlib").write_bytes(zlib.compress(pixels))
            atlas = EnemyCrowdAtlas(self.pico, path)
        self.addCleanup(atlas.close)

        profile = SimpleNamespace(kind="small", hit_radius_pixels=16)
        enemy = SimpleNamespace(profile=profile, alive=True)
        fallen = SimpleNamespace(profile=profile, alive=False)
        sprite = SimpleNamespace(scale=1.)
        runs = [[(140.5 + index // 12, 380.5 if index % 7 == 0 else 120.5 + index % 12,
                  enemy if index % 9 else fallen, sprite, ("move", "s", .5 if index % 2 else .4999999999), None)
                 for index in range(135)],
                [(140, 380, enemy, sprite, ("move", "s", 0), None),
                 (141, 122, enemy, sprite, ("move", "s", .5), None)]]
        placed = sorted((row for run in runs for row in run), key=lambda row: row[0])

        def baseline():
            atlas.draw_shadows([("small", "s", x, foot, 1., 7.2, playback)
                                for foot, x, actor, _, playback, _ in placed if actor.alive and x <= 320],
                               .54, batched=True)
            for rows in runs:
                atlas.draw_bodies(("small", row[4], row[1], row[0], 1.) for row in rows if row[1] <= 320)

        def compute():
            with ExitStack() as scope:
                frame, start = atlas.prepare_compute(scope, runs, 1., True, (0, 0, 320, 512), sort_shadows=True)
                self.assertEqual(frame.upload_bytes, len(placed) * 64 + (len(runs) + 1 + start) * 8)
                frame.draw(atlas.texture, 0, start, round(.54 * 255))
                for rows in runs:
                    frame.draw(atlas.texture, start, len(rows), 255)
                    start += len(rows)

        expected = self.capture(baseline)
        with Uhd630Profile(self.pico) as guard:
            actual = self.capture(compute)
        self.assertFalse(guard.violations)
        self.assertTrue(np.any(expected != [140, 170, 200]))
        self.assertLessEqual(np.abs(expected - actual).max(), 1)
