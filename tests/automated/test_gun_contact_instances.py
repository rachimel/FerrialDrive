"""총기 효과 GPU 경로의 수명·데이터 재사용과 SDL 픽셀 대조를 검사한다."""

from ctypes import byref, c_int, c_ubyte
import os
import unittest
from unittest.mock import patch

from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.gun_contact import GunContactEffects
from ferrial_drive.diagnostics.gpu_profile import Uhd630Profile
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.rendering.gun_contact_instances import GunContactInstances
from ferrial_drive.rendering.pico_gun_effects import PicoGunEffects
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.pico_renderer import PicoRenderer


class GunInstanceDataTests(unittest.TestCase):
    def test_prepare_reuses_storage_and_discards_expired_or_reset_effects(self):
        instances = GunContactInstances.__new__(GunContactInstances)
        instances.capacity, instances.max_rows, instances.count = 0, 16384, 0
        instances.data = None
        contact = GunContactEffects()
        contact.emit(Vec2(80, 90), Vec2(1, 0), "metal")
        contact.emit_explosion(Vec2(80, 90), (60, 20), seed=7)
        groups = instances.prepare(contact)
        self.assertEqual([row[2] for row in groups], [1, 4])
        self.assertEqual(instances.count, 5)
        data = instances.data
        contact.update(.05)
        instances.prepare(contact)
        self.assertIs(instances.data, data)
        self.assertEqual(instances.stats["buffer_allocations"], 0)
        self.assertAlmostEqual(instances.data[4], .05)
        contact.reset()
        self.assertEqual([row[2] for row in instances.prepare(contact)], [0, 0])
        self.assertEqual(instances.count, 0)


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 OpenGL 선택 실행")
class GunInstanceGlTests(unittest.TestCase):
    def test_gpu_matches_sdl_with_camera_clip_target_and_restores_state(self):
        import pico2d.pico2d as p
        environment = dict(os.environ)
        environment.pop("SDL_VIDEODRIVER", None)
        with patch.dict(os.environ, environment, clear=True), PicoCanvas(256, 192, "총기 GPU 픽셀 대조"):
            with Uhd630Profile(p) as guard:
                renderer = PicoRenderer({}, {})
                effects = PicoGunEffects(renderer)
                target = None
                try:
                    self.assertIsNotNone(effects.contact_instances)
                    camera = LookAheadCamera(256, 192)
                    camera.reset((128, 96))
                    camera.feedback_offset_pixels = (3.25, -2.5)
                    camera.zoom_animation.start_value = camera.zoom_animation.end_value = .85
                    target = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA8888,
                                                 p.SDL_TEXTUREACCESS_TARGET, 256, 192)
                    self.assertTrue(target)
                    for offscreen in (False, True):
                        p.SDL_SetRenderTarget(p.renderer, target if offscreen else None)
                        for age in (0, .05, .15, .27):
                            contact = GunContactEffects({"explosion": {"rays": 7}})
                            for seed, direction in enumerate((Vec2(1, 0), Vec2(-1, .5))):
                                contact.emit(Vec2(70 + seed * 95, 70), direction, "metal", seed=seed)
                            contact.emit_explosion(Vec2(130, 120), (64, 20), seed=23)
                            contact.update(age)
                            # 직격 효과는 두 경로가 같은 SDL 제출을 쓰므로 폭발·불똥만 대조한다.
                            contact.hits.clear()
                            images = []
                            for draw in (effects._draw_contacts_sdl, effects.draw_contacts):
                                renderer.clear("#101820")
                                with renderer.clip(Rect(20, 15, 210, 160)):
                                    draw(camera, contact, (80, 184, 242))
                                pixels = (c_ubyte * (256 * 192 * 4))()
                                self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None,
                                    p.SDL_PIXELFORMAT_RGBA32, pixels, 256 * 4), 0)
                                images.append(bytes(pixels))
                            delta = [abs(a - b) for a, b in zip(*images)]
                            self.assertLess(sum(delta) / len(delta), .1, (offscreen, age))
                            self.assertLessEqual(max(delta), 6, (offscreen, age))
                    blend = c_int()
                    p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_BLEND)
                    contact.reset()
                    contact.emit(Vec2(100, 80), Vec2(1, 0), "metal")
                    native = effects.contact_instances
                    # SDL의 지연 상태를 확정한 뒤 실제 GL 상태를 비교한다.
                    p.SDL_RenderDrawPoint(p.renderer, -1000000, -1000000)
                    p.SDL_RenderFlush(p.renderer)
                    keys = (0x8B8D, 0x84E0, 0x80C9, 0x80C8, 0x80CB, 0x80CA, 0x0CF5, 0x88EF)
                    previous = tuple(native.integer(key) for key in keys)
                    with patch.object(native, "glDrawArraysInstanced", side_effect=RuntimeError("제출 실패")):
                        with self.assertRaisesRegex(RuntimeError, "제출 실패"):
                            effects.draw_contacts(camera, contact, (255, 38, 61))
                    self.assertEqual(tuple(native.integer(key) for key in keys), previous)
                    contact.update(1)
                    effects.draw_contacts(camera, contact, (255, 38, 61))
                    self.assertEqual(effects.contact_instances.stats["submits"], 0)
                    p.SDL_GetRenderDrawBlendMode(p.renderer, byref(blend))
                    self.assertEqual(blend.value, p.SDL_BLENDMODE_BLEND)
                    self.assertFalse(guard.violations)
                finally:
                    p.SDL_SetRenderTarget(p.renderer, None)
                    if target:
                        p.SDL_DestroyTexture(target)
                    effects.close()
                    renderer.close()


if __name__ == "__main__":
    unittest.main()
