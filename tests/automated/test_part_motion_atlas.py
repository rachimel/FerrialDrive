"""깊이 정밀도·혼합 기준점·그림자 전용 참조와 기존/파츠 경로 전환을 검사한다."""

import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from ferrial_drive.rendering.part_motion_atlas import decode_depth, encode_depth, frame_state, merge_motion_catalogs, shadow_view


class PartDataTests(unittest.TestCase):
    def test_capture_shares_exact_tracks_only_within_a_camera_direction(self):
        from automate.unreal.part_capture_sharing import plan_segments

        clips = [{"name": name, "direction": angle, "count": count}
                 for name, angle, count in (("still", 0, 8), ("hold", 0, 5), ("hold", 1, 5),
                                            ("walk", 0, 4), ("stride", 0, 4))]
        result = plan_segments(clips, {"still": (True, "S", 0), "hold": (True, "S", 0),
                                       "walk": (False, "W", 120), "stride": (False, "W", 120)})
        self.assertEqual(result["frame_count"], 10)
        self.assertEqual(result["samples"][:13], [[1, 1, True]] * 13)
        self.assertEqual(result["samples"][13:18], [[4, 4, True]] * 5)
        self.assertEqual(result["samples"][18:], [[6, 9, False], [7, 8, False], [8, 7, False], [9, 6, False]] * 2)

    def test_paged_bc7_preserves_blocks_and_reads_independent_ranges(self):
        import numpy as np
        from ferrial_drive.rendering.part_atlas_pages import PageWriter, extract_tile, pack_tiles
        from ferrial_drive.rendering.texture_page_work import TexturePageArchive, TexturePageWork

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            writer = PageWriter(root)
            archive = TexturePageArchive()
            try:
                offset = 0
                expected = []
                for marker in (37, 98):
                    pixels = np.full((2, 3, 16), marker, np.uint8)
                    key, tile, _ = extract_tile("color", pixels, {"rect": [5, 1, 3, 5], "page": 0})
                    page, = pack_tiles({key: tile}, 32, True)
                    spec = writer.write("color", page, {key: tile})
                    self.assertEqual(spec["offset"], offset)
                    offset += spec["length"]
                    expected.append((spec, tile.tobytes()))
                for spec, blocks in expected:
                    work = TexturePageWork(dict(spec, file=root / "pages/color.bin"), root, archive=archive)
                    work.run()
                    decoded = work.take_result()
                    self.assertTrue(decoded.compressed)
                    self.assertEqual(decoded.pixels, blocks)
            finally:
                archive.close()

    def test_paged_mask_crop_keeps_original_offset_and_zero_border(self):
        import numpy as np
        from ferrial_drive.rendering.part_atlas_pages import extract_tile

        pixels = np.zeros((12, 16, 1), np.uint8)
        pixels[4:6, 7:10] = 255
        key, tile, info = extract_tile("energy", pixels, {"rect": [2, 1, 12, 10], "page": 0})
        self.assertEqual(info["mask_crop"], [4, 2, 12, 10])
        self.assertEqual(key[:2], (5, 4))
        self.assertTrue(np.all(tile[1:-1, 1:-1] == 255))
        self.assertFalse(tile[0].any())

    def test_frame_geometry_crop_keeps_bc7_alignment_and_logical_origin(self):
        import numpy as np
        from ferrial_drive.rendering.part_atlas_pages import extract_tile, visible_depth_bounds

        depth = np.zeros((12, 24, 4), np.uint8)
        depth[6:8, 15:18, 3] = 255
        depth_descriptor = {"rect": [2, 1, 20, 10], "page": 0}
        bounds, = visible_depth_bounds(depth, [depth_descriptor])
        self.assertEqual(bounds, (13, 5, 16, 7, 20, 10))
        key, _, info = extract_tile("depth", depth, depth_descriptor, bounds)
        self.assertEqual(key[:2], (7, 6))
        self.assertEqual(info["frame_crop"], [11, 3, 20, 10])

        blocks = np.arange(4 * 6 * 16, dtype=np.uint8).reshape(4, 6, 16)
        key, tile, info = extract_tile("color", blocks, {"rect": [1, 1, 20, 10], "page": 0}, bounds)
        self.assertEqual(key[:2], (10, 9))
        self.assertEqual(info["frame_crop"], [8, 0, 20, 10])
        self.assertTrue(np.array_equal(tile, blocks[:3, 2:5]))

    def test_prefetch_uploads_one_page_per_frame_and_finishes_on_demand(self):
        from concurrent.futures import Future
        from collections import OrderedDict
        from ferrial_drive.rendering.part_atlas_residency import DirectionPrefetch, PartAtlasResidency

        sprite = PartAtlasResidency.__new__(PartAtlasResidency)
        sprite.source = Path("catalog.json")
        sprite.cache_budget_bytes = None
        sprite.resources, sprite.loads = OrderedDict(), 0
        sprite.prefetch_uploads = sprite.prefetch_completed = 0
        key = ("idle", "2")
        pages = {kind: kind for kind in ("color", "depth", "vector")}
        requests = {page: {"key": page} for page in pages.values()}
        stage = sprite.prefetch = DirectionPrefetch(key, {"pages": pages}, requests)
        entries = {}

        def acquire(page, folder, *, prepared):
            entries[page["key"]] = prepared

        sprite.cache = SimpleNamespace(entries=entries, acquire=acquire)
        for page in pages.values():
            future = Future()
            future.set_result(None)
            stage.jobs[page] = SimpleNamespace(take_result=lambda key=page: key), future
        sprite._advance_prefetch(set())
        self.assertEqual(set(entries), {"color"})
        self.assertNotIn(key, sprite.resources)
        sprite._advance_prefetch(set())
        self.assertEqual(set(entries), {"color", "depth"})
        self.assertNotIn(key, sprite.resources)
        sprite.require((key,))
        self.assertEqual(set(entries), {"color", "depth", "vector"})
        self.assertEqual(sprite.resources[key]["pages"], pages)
        self.assertIsNone(sprite.prefetch)
        self.assertEqual((sprite.prefetch_uploads, sprite.loads), (2, 1))

    def test_prefetch_projects_the_next_direction_across_angle_wrap(self):
        from unittest.mock import Mock
        from ferrial_drive.rendering.part_atlas_residency import PartAtlasResidency

        sprite = PartAtlasResidency.__new__(PartAtlasResidency)
        sprite.prefetch = None
        sprite.resources = {("idle", "7"), ("idle", "0")}
        sprite.catalog = SimpleNamespace(data={"motions": {"idle": dict.fromkeys(map(str, range(8)))}})
        sprite.last_yaw_pose = "idle", (350, 350)
        sprite._start_prefetch = Mock()
        sprite.prepare_adjacent("idle", (355, 355), sprite.resources, allow_upload=False)
        sprite._start_prefetch.assert_called_once_with(("idle", "1"), sprite.resources)

    def test_stream_polls_all_page_sizes_without_waiting(self):
        from concurrent.futures import Future
        from ferrial_drive.rendering.part_atlas_residency import AtlasFrameBudget, PartAtlasResidency

        key = ("idle", "0")
        pages = {"small": {"file": "small", "codec": "rgba_zlib", "width": 64, "height": 64},
                 "large": {"file": "large", "codec": "rgba_zlib", "width": 512, "height": 512}}
        entries, events = {}, []

        class Work:
            def __init__(self, page, *_args, **_kwargs):
                self.name = page["file"]

            def run(self):
                events.append(f"decode {self.name}")

            def take_result(self):
                return self.name

        def submit(run):
            future = Future()
            submitted.append((run, future))
            return future

        def acquire(page, _folder, *, prepared=None):
            self.assertIsNotNone(prepared)
            entries[page["file"]] = prepared

        submitted = []
        cache = SimpleNamespace(entries=entries, acquire=acquire, ktx_library=None)
        catalog = SimpleNamespace(source=Path("catalog.json"), paged=False, has_direction=lambda *_: True)
        residency = PartAtlasResidency(catalog, cache, None, max_directions=8, budget_bytes=None)
        residency._worker_pool = lambda: SimpleNamespace(submit=submit)
        residency._describe_direction = lambda key, **kwargs: ({"pages": {name: name for name in pages}}, pages)
        budget = AtlasFrameBudget()
        with patch("ferrial_drive.rendering.part_atlas_residency.TexturePageWork", Work):
            residency.stream((key,), (), budget)
            self.assertEqual(events, [])
            self.assertEqual(len(submitted), 2)
            self.assertNotIn(key, residency.resources)
            run, future = submitted[1]
            run()
            future.set_result(None)
            budget.reset()
            residency.stream((key,), (), budget)
            self.assertEqual(events, ["decode small"])
            self.assertEqual(list(entries), ["small"])
            self.assertNotIn(key, residency.resources)
            run, future = submitted[0]
            run()
            future.set_result(None)
            budget.reset()
            residency.stream((key,), (), budget)
            self.assertEqual(residency.resources[key]["pages"], {"small": "small", "large": "large"})
            self.assertEqual(residency.threaded_pages, 2)

    def test_byte_budget_evicts_old_pages_and_keeps_needed_shared_pages(self):
        from collections import OrderedDict
        from ferrial_drive.rendering.part_atlas_residency import PartAtlasResidency

        sprite = PartAtlasResidency.__new__(PartAtlasResidency)
        sprite.max_directions, sprite.cache_budget_bytes = 8, 90
        sprite.resources = OrderedDict((key, {"keys": pages}) for key, pages in (
            (("old", "0"), ("old",)),
            (("previous", "0"), ("shared",)),
            (("active", "0"), ("current",)),
        ))
        released = []
        sprite.cache = SimpleNamespace(gpu_storage_bytes=95)

        def release(page):
            released.append(page)
            sprite.cache.gpu_storage_bytes -= {"old": 30, "shared": 40, "current": 25}[page]

        sprite.cache.release = release
        sprite.evict({("active", "0")}, incoming_bytes=20, shared_pages={"shared"})
        self.assertEqual(released, ["old"])
        self.assertEqual(list(sprite.resources), [("previous", "0"), ("active", "0")])

    def test_color_padding_keeps_bc7_blocks_within_one_tile(self):
        import numpy as np
        from ferrial_drive.rendering.part_atlas_compression import _aligned_color_page

        pixels = np.zeros((5, 9, 4), np.uint8)
        pixels[:, :3] = (255, 0, 0, 255)
        pixels[:, 3:6] = (0, 255, 0, 255)
        pixels[:, 6:] = pixels[:, :3]
        source_rects = [(0, 0, 3, 5), (3, 0, 3, 5), (6, 0, 3, 5)]
        page = SimpleNamespace(spec={"codec": "rgba_zlib"}, tiles=dict.fromkeys(source_rects),
                               pixels=lambda: pixels)
        canvas, rects = _aligned_color_page(page, 64)
        self.assertEqual(rects[source_rects[0]], rects[source_rects[2]])
        self.assertNotEqual(rects[source_rects[0]], rects[source_rects[1]])
        for source_x, source_y, w, h in source_rects:
            x, y, width, height = rects[source_x, source_y, w, h]
            self.assertEqual((width, height, (x - 1) % 4, (y - 1) % 4), (w, h, 0, 0))
            block_area = canvas[y-1:y+7, x-1:x+7]
            self.assertEqual(block_area.shape, (8, 8, 4))
            self.assertTrue(np.all(block_area == pixels[source_y, source_x]))

    def test_shared_gpu_page_skips_a_second_decode_and_keeps_motion_cache_keys(self):
        from ferrial_drive.rendering.atlas_texture_cache import AtlasTextureCache
        from ferrial_drive.rendering.part_atlas_residency import PartAtlasResidency
        from ferrial_drive.rendering.part_motion_catalog import PartMotionCatalog

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = {"file": "shared.bin", "sha256": "shared"}
            atlas = {"pages": {"vector": [page]}}
            (root / "atlas.json").write_text(json.dumps(atlas), encoding="utf-8")
            manifest = root / "catalog.json"
            manifest.write_text(json.dumps({"type": "part_motion_gpu", "version": 1, "parts": ["body"],
                                            "motions": {"a": {"0": "atlas.json"}, "b": {"0": "atlas.json"}}}),
                                encoding="utf-8")
            catalog = PartMotionCatalog(manifest)
            entries, submitted = {}, []

            def acquire(spec, folder, *, prepared):
                key = AtlasTextureCache.page_key(spec, folder)
                if key not in entries:
                    self.assertIsNotNone(prepared)
                    entries[key] = object()
                else:
                    self.assertIsNone(prepared)
                return key, entries[key]

            def decode(pages, *args, **kwargs):
                submitted.extend(pages)
                yield from pages

            cache = SimpleNamespace(page_key=AtlasTextureCache.page_key, entries=entries, acquire=acquire,
                                    ktx_library=None)
            sprite = PartAtlasResidency(catalog, cache, None, max_directions=32, budget_bytes=None)
            self.addCleanup(lambda: sprite.executor.shutdown(wait=True))
            with patch("ferrial_drive.rendering.part_atlas_residency.decoded_pages", decode):
                sprite.require((("a", "0"), ("b", "0")))
                first = sprite.get("a", 0)
                self.assertIs(first, sprite.get("a", "0"))
                second = sprite.get("b", 0)
                self.assertIs(first["data"], second["data"])
                self.assertEqual(len(catalog.records), 1)
                self.assertIs(first["pages"]["vector"], second["pages"]["vector"])
            self.assertEqual(submitted, [{**page, "file": root / "shared.bin"}])
            self.assertEqual(sprite.loads, 2)
            self.assertEqual(tuple(sprite.resources), (("a", "0"), ("b", "0")))

    def test_repacking_shares_identical_tiles_and_preserves_each_vector_scale(self):
        import zlib
        from ferrial_drive.rendering.part_atlas_repack import repack_catalogs

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            motions = {"idle": {}}
            for direction, (x, scale) in enumerate(((2, 1), (5, 2))):
                folder = root / f"d{direction}"
                folder.mkdir()
                pixels = bytearray(16 * 8 * 2)
                for y in range(4):
                    start = ((y + 2) * 16 + x) * 2
                    pixels[start:start + 8] = bytes((40, 128)) * 4
                packed = zlib.compress(pixels)
                (folder / "vector.bin").write_bytes(packed)
                page = dict(file="vector.bin", codec="rg8_zlib", width=16, height=8,
                            sha256=hashlib.sha256(packed).hexdigest())
                frame = dict(page=0, rect=[x, 2, 4, 4], flow_step=[scale, 0])
                (folder / "atlas.json").write_text(json.dumps({"pages": {"vector": [page]},
                    "frames": {"vector": [frame, frame]}}), encoding="utf-8")
                motions["idle"][str(direction)] = f"d{direction}/atlas.json"
            source = root / "catalog.json"
            source.write_text(json.dumps(dict(type="part_motion_gpu", version=1, quality="medium", motions=motions)),
                              encoding="utf-8")

            destination = root / "repacked"
            stats = repack_catalogs([source], destination)["medium"]
            self.assertEqual((stats["pages_before"], stats["pages_after"], stats["tiles_after"]), (2, 1, 1))
            catalog = destination / "medium/catalog.json"
            directions = json.loads(catalog.read_text(encoding="utf-8"))["motions"]["idle"]
            manifests = [catalog.parent / path for path in directions.values()]
            a, b = [json.loads(path.read_text(encoding="utf-8")) for path in manifests]
            self.assertEqual(a["pages"], b["pages"])
            self.assertEqual(a["frames"]["vector"][0]["rect"], b["frames"]["vector"][1]["rect"])
            self.assertEqual([atlas["frames"]["vector"][0]["flow_step"] for atlas in (a, b)], [[1, 0], [2, 0]])
            page = a["pages"]["vector"][0]
            raw = zlib.decompress((manifests[0].parent / page["file"]).read_bytes())
            self.assertEqual(raw[:12], bytes((40, 128)) * 6)

    def test_rg8_vectors_preserve_zero_and_use_a_separate_range_per_frame_and_axis(self):
        import numpy as np
        import zlib
        from ferrial_drive.rendering.motion_vectors import encode_vector
        from ferrial_drive.rendering.part_vector_quantization import quantize_page
        from ferrial_drive.rendering.texture_codecs import unpack_payload

        source = [(0, 0), (-40, 8), (-3.25, 1.5), (1, 0), (0.5, 0)]
        raw = b"".join(encode_vector(*vector) for vector in source)
        packed, steps, error = quantize_page(raw, 5, 1, [(0, 0, 3, 1), (3, 0, 2, 1)])
        decoded, compressed = unpack_payload("rg8_zlib", zlib.compress(packed), 5, 1)
        self.assertFalse(compressed)
        self.assertEqual(len(decoded), len(raw) // 2)
        codes = np.frombuffer(decoded, np.uint8).reshape(5, 2).astype(np.int16) - 128
        self.assertEqual(codes[0].tolist(), [0, 0])
        np.testing.assert_allclose(codes[1] * steps[0], source[1], atol=1e-12)
        np.testing.assert_allclose(codes[3] * steps[1], source[3], atol=1e-12)
        np.testing.assert_allclose(codes[4] * steps[1], source[4], atol=1 / 254)
        self.assertLessEqual(error, 40 / 254)

    def test_direction_banks_wrap_and_use_independent_upper_lower_intervals(self):
        from ferrial_drive.rendering.direction_reprojection import direction_banks, direction_span
        state = direction_span(337.5, 67.5)
        self.assertEqual(state, ((7, 0, .5), (1, 2, .5)))
        self.assertEqual(direction_banks(state), (7, 0, 1, 2))
        self.assertEqual(direction_banks(direction_span(45, 67.5)), (1, 2))
        self.assertIsNone(direction_span(45, 405))

    def test_angle_samples_hold_between_30_hz_ticks(self):
        from ferrial_drive.combat.movement_application import MovementApplication
        app = SimpleNamespace(mesh_data=object(), config={"upper_lower": {"direction_sample_fps": 30}},
                              part_angle_remainder_seconds=0, part_angles=None, upper_lower_angles=lambda: (6, 20))
        MovementApplication.update_part_angles(app, (354, 0), .025)
        self.assertEqual(app.part_angles, (354, 0))
        app.upper_lower_angles = lambda: (30, 50)
        MovementApplication.update_part_angles(app, (6, 20), .025)
        self.assertAlmostEqual(app.part_angles[0], 14)
        self.assertAlmostEqual(app.part_angles[1], 30)

    def test_draw_blends_between_direction_samples_across_zero(self):
        from ferrial_drive.combat.movement_application import MovementApplication
        app = MovementApplication.__new__(MovementApplication)
        app.mesh_data = object()
        app.config = {"upper_lower": {"direction_sample_fps": 30}}
        app.part_step_directions = False
        app.interpolation_enabled = True
        app.previous_part_angles = (354, 0)
        app.part_angles = (14, 30)
        app.part_angle_remainder_seconds = 1 / 60
        self.assertEqual(app.part_render_angles("gun_aim_hold"), (4, 15))

    def test_depth_keeps_invalid_background_and_submillimeter_precision(self):
        import numpy as np
        source = np.array([[2103.3916, 2500.123, 2922.4844, np.inf]], np.float32)
        pixels = encode_depth(source, 2100, 900)
        actual = decode_depth(pixels, 4, 1, 2100, 900)
        np.testing.assert_allclose(actual[:, :3], source[:, :3], atol=.00003, rtol=0)
        self.assertTrue(np.isinf(actual[0, 3]))
        with self.assertRaises(ValueError):
            encode_depth(source, 2200, 100)

    def test_mixed_pose_keeps_lower_and_moves_upper_to_its_waist(self):
        a = {"fps": 2, "duration_seconds": 1, "loop": False,
             "anchors": [{"waist": [5, 10, 200]} for _ in range(3)],
             "parts": {"body": {"crop": [0, 0, 10, 10], "space": "upper", "frames": [0, 1, 2]},
                       "leg": {"crop": [0, 10, 10, 10], "space": "lower", "frames": [3, 4, 5]}}}
        b = copy.deepcopy(a)
        b["anchors"] = [{"waist": [12, 3, 230]} for _ in range(3)]
        b["parts"]["leg"]["frames"] = [6, 7, 8]
        state = frame_state(a, b, .25)
        self.assertEqual(state["alpha"], .5)
        self.assertEqual(state["parts"][0]["shift"], [7, -7, 30])
        self.assertEqual(state["parts"][1]["shift"], [0, 0, 0])
        self.assertEqual(state["parts"][1]["a"], 6)
        self.assertEqual(frame_state(a, a, 1)["first"], 1)
        self.assertEqual(frame_state(a, a, 1)["alpha"], 1)
        self.assertEqual(frame_state(a, a, .25)["parts"][0]["shift"], [0, 0, 0])

    def test_surface_profile_falls_back_for_missing_motion_or_angular_span(self):
        from types import SimpleNamespace
        from ferrial_drive.rendering.pico_pose_table import PicoPoseTable

        table = PicoPoseTable.__new__(PicoPoseTable)
        table.quality = "high"
        baked = SimpleNamespace(enabled=True, direction_enabled=True,
                                angular_span=lambda *args: "baked span", supports=lambda *args: True)
        surface = SimpleNamespace(angular_span=lambda *args: None,
                                  supports=lambda name, _: name == "idle_loop/u0l0")
        table.parts, table.surface_parts = baked, surface
        self.assertEqual(table.select_parts("idle_loop/u0l0", (0, 0)), (surface, None))
        self.assertEqual(table.select_parts("idle_loop/u0l0", (8, 0)), (baked, "baked span"))
        self.assertEqual(table.select_parts("dash_loop/u0l0", (0, 0)), (baked, "baked span"))

    def test_shadow_view_removes_body_and_reuses_original_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "original.json"
            data = {"version": 1, "divisor": 1, "color_alpha_mode": "premultiplied", "vector_encoding": "signed16_rgba_x64",
                    "pages": {"color": [{"file": "body.bin"}, {"file": "shadow.bin"}], "vector": [{"file": "zero.bin"}]},
                    "frames": {"color": [{"page": 0, "rect": [0, 0, 4, 4]}, {"page": 1, "rect": [0, 0, 4, 4]}],
                               "vector": [{"page": 0, "rect": [0, 0, 4, 4]}]},
                    "clips": {"combo/u0l0": {"pairs": [[0, 0, 0, 0]]}, "shadow/combo/u0l0": {"pairs": [[1, 1, 0, 0]]}}}
            source.write_text(json.dumps(data), encoding="utf-8")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            output = root / "view" / "shadow.json"
            shadow_view(source, output)
            result = json.loads(output.read_text())
            self.assertEqual(list(result["clips"]), ["shadow/combo/u0l0"])
            self.assertEqual(result["pages"]["color"][0]["file"], "../shadow.bin")
            self.assertEqual(result["clips"]["shadow/combo/u0l0"]["pairs"], [[0, 0, 0, 0]])
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)

    def test_merged_index_keeps_each_motion_projection_and_relative_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            members = []
            for index in range(2):
                name = f"attack_{index}"
                path = root / name / "catalog.json"
                path.parent.mkdir()
                path.write_text(json.dumps({"version": 1, "type": "part_motion_gpu", "direction_sample_fps": 30,
                                            "motions": {name: {"0": "d0/atlas.json"}},
                                            "shadow_sources": {name: "shadow.json"},
                                            "direction_correspondence": {"pairs": [[index, index + 1]]}}), encoding="utf-8")
                members.append(path)
            merged = merge_motion_catalogs(members, root / "combined/catalog.json")
            self.assertEqual(merged["motions"]["attack_1"]["0"], "../attack_1/d0/atlas.json")
            self.assertEqual(merged["shadow_sources"]["attack_0"], "../attack_0/shadow.json")
            self.assertEqual(merged["direction_correspondence_by_motion"]["attack_1"]["pairs"], [[1, 2]])


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 GPU 검사는 선택 실행한다.")
class PartCompositionGpuTests(unittest.TestCase):
    def test_bicubic_upscale_preserves_premultiplied_edges_and_orientation(self):
        import numpy as np
        from ferrial_drive.diagnostics.part_motion_check import read_pixels, target
        from ferrial_drive.rendering.canvas import PicoCanvas
        from ferrial_drive.rendering.part_upscale import PartUpscaler

        with PicoCanvas(32, 32, "Ferrial Drive 파츠 확대 검사") as canvas:
            p = canvas.pico
            p.SDL_HideWindow(p.window)
            scaler = PartUpscaler(p)
            try:
                with target(p, 12, 12):
                    p.SDL_SetRenderDrawColor(p.renderer, 0, 0, 0, 0)
                    p.SDL_RenderClear(p.renderer)
                    with scaler.native_target(8, 8):
                        p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_NONE)
                        p.SDL_SetRenderDrawColor(p.renderer, 128, 0, 0, 128)
                        p.SDL_RenderFillRect(p.renderer, p.SDL_Rect(0, 0, 8, 3))
                    scaler.draw(8, 8, p.SDL_Rect(0, 0, 12, 12))
                    pixels = read_pixels(p, 12, 12).astype(np.int16)
                    self.assertTrue((pixels[:3, :, 3] == 128).all())
                    self.assertFalse(pixels[6:].any())
                    self.assertTrue((np.abs(pixels[..., 0] - pixels[..., 3]) <= 1).all())
            finally:
                scaler.close()

    def test_glowing_color_without_valid_depth_stays_transparent(self):
        import zlib
        from ferrial_drive.diagnostics.part_motion_check import read_pixels, target
        from ferrial_drive.rendering.canvas import PicoCanvas
        from ferrial_drive.rendering.pico_part_motion import PicoPartMotion

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pages, frames = {}, {}
            pixels_by_kind = {
                "color": bytes((32, 64, 255, 255)) * 16,
                "depth": (bytes((0, 0, 0, 255)) * 2 + bytes(8)) * 4,
                "vector": bytes((128, 128)) * 16,
                "energy": bytes((255,)) * 16,
            }
            for kind, pixels in pixels_by_kind.items():
                data = zlib.compress(pixels)
                file = f"{kind}.bin"
                (root / file).write_bytes(data)
                codec = {"energy": "a8_zlib", "vector": "rg8_zlib"}.get(kind, "rgba_zlib")
                pages[kind] = [dict(file=file, width=4, height=4, codec=codec, sha256=hashlib.sha256(data).hexdigest())]
                frames[kind] = [dict(rect=[0, 0, 4, 4])]
            sample = dict(color=0, depth=0, energy=0, forward=0, backward=0)
            clip = dict(fps=2, duration_seconds=.5, loop=False, anchors=[{"waist": [0, 0, 100]}] * 2,
                        depth_range=[100, 1], parts={"body": dict(crop=[0, 0, 4, 4], space="upper", frames=[sample] * 2)})
            (root / "atlas.json").write_text(json.dumps(dict(pages=pages, frames=frames, clip=clip)), encoding="utf-8")
            source = root / "catalog.json"
            source.write_text(json.dumps(dict(type="part_motion_gpu", version=1, quality="high", parts=["body"],
                pixel_scale=1, pivot_top_left=[0, 0], motions={"demo": {"0": "atlas.json"}})), encoding="utf-8")
            with PicoCanvas(32, 32, "Ferrial Drive 파츠 깊이 검사") as canvas:
                pico = canvas.pico
                pico.SDL_HideWindow(pico.window)
                sprite = PicoPartMotion(pico, source)
                try:
                    sprite.energy_color, sprite.energy_mask_gain = (.1, .6, 1), 4
                    with target(pico, 4, 4):
                        for seconds in (0, .25, .5):
                            with self.subTest(seconds=seconds):
                                pico.SDL_SetRenderDrawColor(pico.renderer, 0, 0, 0, 0)
                                pico.SDL_RenderClear(pico.renderer)
                                sprite.prepare_frame(["demo/u0l0"])
                                sprite.draw("demo/u0l0", seconds, 0, 0)
                                pixels = read_pixels(pico, 4, 4)
                                self.assertTrue((pixels[:, :2, 3] == 255).all())
                                self.assertFalse(pixels[:, 2:].any())
                finally:
                    sprite.close()


class PoseReplacementTests(unittest.TestCase):
    def test_prepares_swap_parts_without_looking_for_a_full_body_pose_table(self):
        from unittest.mock import Mock
        from ferrial_drive.rendering.pico_pose_table import PicoPoseTable
        table = PicoPoseTable.__new__(PicoPoseTable)
        table.parts_only = True
        table.quality = "high"
        table.parts = Mock()
        table.parts.angular_span.return_value = ((0, 1, .2), (0, 0, 0))
        table.get, table.evict = Mock(), Mock()
        name, angles = "sword_sheath/u0l0", (9, 0)
        table.prepare_frame([], part_only_pose=(name, angles))
        table.parts.prepare_frame.assert_called_once_with(
            [name], "high", angular_pose=(name, table.parts.angular_span.return_value), yaw_pose=(name, angles))
        table.get.assert_not_called()

    def test_replacement_releases_old_body_and_reverts_without_changing_sources(self):
        from ferrial_drive.rendering.pico_pose_table import PicoPoseTable
        instances = []

        class Sprite:
            estimated_bytes = 100

            def __init__(self, pico, path, **options):
                self.path, self.closed, self.calls = path, False, []
                instances.append(self)

            def close(self):
                self.closed = True

            def draw_frame(self, *args, **options):
                self.calls.append((args, options))

        class Parts:
            enabled, estimated_bytes = True, 15

            def supports(self, name, quality):
                return self.enabled and quality == "high" and name == "combo/u0l0"

            def prepare_frame(self, names, quality):
                pass

            def draw(self, *args, **options):
                self.last = args, options

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            part = Parts()
            part.source = root / "catalog.json"
            part.data = {"quality": "high", "shadow_sources": {"combo": "shadow.json"}}
            clip = {"pixel_scale": 1, "pivot": [0, 0], "source_size": [4, 4]}
            data = {"clips": {"combo/u0l0": clip}, "pages": {"color": [{"codec": "rgba_zlib", "width": 4, "height": 4}]}}
            for path in (root / "full.json", root / "shadow.json"):
                path.write_text(json.dumps(data), encoding="utf-8")
            catalog = SimpleNamespace(directory=root, motions={"combo": {"variants": {"high": "full.json"}, "source_frame_count": 6, "frames": 7}})
            with patch("ferrial_drive.rendering.pico_pose_table.PicoAtlasSprite", Sprite):
                table = PicoPoseTable(None, catalog, "high", parts=part)
                original = instances[0]
                table.prepare_frame(["combo/u0l0"])
                self.assertTrue(original.closed)
                self.assertEqual(list(table.sprites), ["shadow/combo"])
                table.draw_echo("combo/u0l0", .19, 10, 20, easing="linear", opacity=.5)
                self.assertAlmostEqual(part.last[0][1], .19)
                table.draw_frame("combo/u0l0", 2, 10, 20, shadow=True)
                self.assertEqual(instances[-1].calls[-1][0][0], "shadow/combo/u0l0")
                part.enabled = False
                table.prepare_frame(["combo/u0l0"])
                self.assertEqual(list(table.sprites), ["combo"])
                table.close()
