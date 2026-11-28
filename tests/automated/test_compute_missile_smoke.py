"""미사일 연기의 CPU 기준 화면과 Compute Shader 및 GL 상태를 대조한다."""

import ctypes as ct
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.rendering.combat_action_effects import MissileTrailPoint
from ferrial_drive.rendering.compute_missile_smoke import SSBO, SSBO_BINDING, SSBO_SIZE, SSBO_START, smoke_inputs
from ferrial_drive.rendering.pico_missile_effects import PicoMissileEffects, SMOKE_REPEAT_PIXELS


class MissileSmokeInputTests(unittest.TestCase):
    def test_upload_keeps_trail_order_and_reserves_space_for_multiple_texture_turns(self):
        first = MissileTrailPoint(Vec2(8, 10), 0, .2)
        second = MissileTrailPoint(Vec2(32, 42), 345, .1)
        trails = {8: [first, second], 3: [first], 5: [first], 4: []}
        points, ranges, count = smoke_inputs(trails, {8: Vec2(32, 42), 3: Vec2(14, 18)}, SMOKE_REPEAT_PIXELS)
        self.assertEqual(list(ranges), [0, 2, 0, 5, 2, 2, 5, 3])
        self.assertEqual(list(points)[-4:], [14, 18, 0, 10])
        self.assertEqual(count, 8)
        self.assertEqual(trails, {8: [first, second], 3: [first], 5: [first], 4: []})

    def test_non_opengl_renderer_uses_sdl(self):
        renderer = SimpleNamespace(pico=object())
        with patch("ferrial_drive.rendering.pico_missile_effects.renderer_name", return_value="software"):
            effects = PicoMissileEffects(renderer, {})
        self.addCleanup(effects.close)
        self.assertIsNone(effects.compute_smoke)

    def test_opengl_without_vertex_shader_storage_uses_sdl(self):
        renderer = SimpleNamespace(pico=object())
        with patch("ferrial_drive.rendering.pico_missile_effects.renderer_name", return_value="opengl"), patch(
            "ferrial_drive.rendering.pico_missile_effects.bind_gl", side_effect=(lambda _: b"4.3", lambda *_: None),
        ):
            effects = PicoMissileEffects(renderer, {})
        self.addCleanup(effects.close)
        self.assertIsNone(effects.compute_smoke)


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 GPU 검사는 선택 실행한다.")
class ComputeMissileSmokeGpuTests(unittest.TestCase):
    SIZE = 192

    @classmethod
    def setUpClass(cls):
        import pico2d.pico2d as pico
        from ferrial_drive.rendering.canvas import PicoCanvas

        cls.pico = pico
        window = pico.SDL_CreateWindow
        with patch.dict(os.environ, SDL_VIDEODRIVER="windows"), patch.object(
            pico, "SDL_CreateWindow",
            side_effect=lambda title, x, y, w, h, flags: window(
                title, x, y, w, h, (flags & ~pico.SDL_WINDOW_SHOWN) | pico.SDL_WINDOW_HIDDEN,
            ),
        ):
            cls.canvas = PicoCanvas(cls.SIZE, cls.SIZE, "미사일 연기 GPU 대조").open()
        cls.addClassCleanup(cls.canvas.close)
        temporary = TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.texture = Path(temporary.name) / "smoke.png"
        surface = pico.SDL_CreateRGBSurfaceWithFormat(0, 32, 32, 32, pico.SDL_PIXELFORMAT_RGBA32)
        if not surface:
            raise RuntimeError("연기 검사용 표면 생성 실패")
        try:
            pixels = (ct.c_ubyte * (32 * 32 * 4)).from_address(surface.contents.pixels)
            for y in range(32):
                for x in range(32):
                    offset = (y * 32 + x) * 4
                    pixels[offset:offset + 4] = (80 + x * 4, 64 + y * 5, 184, (x + y) * 4)
            if pico.IMG_SavePNG(surface, os.fsencode(cls.texture)) != 0:
                raise RuntimeError("연기 검사용 텍스처 저장 실패")
        finally:
            pico.SDL_FreeSurface(surface)

    def setUp(self):
        self.p = self.pico
        self.renderer = SimpleNamespace(pico=self.p, flush_batch=lambda: None)
        self.trails = {
            1: [MissileTrailPoint(Vec2(x, y), distance, age) for x, y, distance, age in (
                (10, 53, 0, .55), (42, 65, 115, .39), (96, 55, 230, .31),
                (128, 69, 380, .23), (102, 93, 432, .13), (89, 101, 451, .04),
            )],
            2: [MissileTrailPoint(Vec2(x, y), distance, age) for x, y, distance, age in (
                (9, 105, 13, .47), (37, 94, 54, .34), (74, 67, 100, .27),
                (74, 67, 100, .27), (144, 48, 340, .1), (174, 28, 376, .03),
            )],
        }
        self.heads = {1: Vec2(54, 99), 2: Vec2(174, 28)}
        self.camera = SimpleNamespace(zoom=.92, world_to_screen=lambda point: (
            point[0] * .92 + 5, point[1] * .92 + 7,
        ))

    def effects(self, backend, textured):
        effects = PicoMissileEffects(
            self.renderer, {"smoke": self.texture} if textured else {}, smoke_backend=backend,
        )
        self.addCleanup(effects.close)
        return effects

    def pixels(self, effects):
        p = self.p
        p.SDL_SetRenderDrawColor(p.renderer, 20, 28, 37, 120)
        p.SDL_RenderClear(p.renderer)
        effects.draw_smoke(self.trails, self.heads, self.camera)
        p.SDL_SetRenderDrawColor(p.renderer, 255, 87, 21, 255)
        p.SDL_RenderFillRect(p.renderer, p.SDL_Rect(50, 70, 9, 11))
        data = (ct.c_ubyte * (self.SIZE ** 2 * 4))()
        self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32, data, self.SIZE * 4), 0)
        return bytes(data)

    def test_cpu_and_compute_pixels_with_scaled_clipped_render_target(self):
        p = self.p
        target = p.SDL_CreateTexture(
            p.renderer, p.SDL_PIXELFORMAT_RGBA8888, p.SDL_TEXTUREACCESS_TARGET, self.SIZE, self.SIZE,
        )
        self.assertTrue(target)
        self.addCleanup(p.SDL_DestroyTexture, target)
        for textured in (False, True):
            cpu, compute = self.effects("cpu", textured), self.effects("compute", textured)
            self.assertIsNotNone(compute.compute_smoke)
            for destination in (None, target):
                with self.subTest(textured=textured, target=bool(destination)):
                    p.SDL_SetRenderTarget(p.renderer, destination)
                    try:
                        p.SDL_RenderSetScale(p.renderer, .82, .89)
                        p.SDL_RenderSetViewport(p.renderer, ct.byref(p.SDL_Rect(10, 8, 157, 148)))
                        p.SDL_RenderSetClipRect(p.renderer, ct.byref(p.SDL_Rect(22, 12, 106, 110)))
                        expected, actual = self.pixels(cpu), self.pixels(compute)
                        differences = [abs(a - b) for a, b in zip(expected, actual)]
                        self.assertGreater(sum(expected[index] != 20 for index in range(0, len(expected), 4)), 1000)
                        self.assertLess(sum(differences) / len(differences), .2)
                        self.assertLessEqual(max(differences), 5)
                    finally:
                        p.SDL_RenderSetScale(p.renderer, 1, 1)
                        p.SDL_RenderSetViewport(p.renderer, None)
                        p.SDL_RenderSetClipRect(p.renderer, None)
                        p.SDL_SetRenderTarget(p.renderer, None)

    def test_generated_segments_skip_cpu_mesh_and_restore_buffer_range(self):
        from ferrial_drive.diagnostics.gpu_profile import bind_gl

        effects = self.effects("compute", True)
        compute = effects.compute_smoke
        self.assertIsNotNone(compute)
        storage = ct.c_uint()
        alignment = compute.integer(0x90DF)  # GL_SHADER_STORAGE_BUFFER_OFFSET_ALIGNMENT
        compute.glGenBuffers(1, ct.byref(storage))
        self.addCleanup(compute.glDeleteBuffers, 1, ct.byref(storage))
        compute.glBindBuffer(SSBO, storage.value)
        compute.glBufferData(SSBO, alignment * 2, None, 0x88E8)
        compute.glBindBufferRange(SSBO, 1, storage.value, alignment, alignment)
        try:
            with patch("ferrial_drive.rendering.pico_missile_effects.smoke_sections",
                       side_effect=AssertionError("CPU 연기 메시 생성")), patch.object(
                           compute, "glBufferData", side_effect=AssertionError("첫 발사 버퍼 할당"),
                       ), patch.object(compute, "glDispatchCompute", wraps=compute.glDispatchCompute) as dispatch:
                self.pixels(effects)
                dispatch.assert_called_once_with(len(self.trails), 1, 1)
            get_error = bind_gl(self.p, "glGetError", ct.c_uint, [])
            self.assertEqual(get_error(), 0)
            self.assertEqual(compute.integer(SSBO_BINDING), storage.value)
            for query in (SSBO_START, SSBO_SIZE):
                value = ct.c_int64()
                compute.glGetInteger64i_v(query, 1, ct.byref(value))
                self.assertEqual(value.value, alignment)
        finally:
            compute.glBindBufferBase(SSBO, 1, 0)
