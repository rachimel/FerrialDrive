"""실제 OpenGL 가드 막의 셰이더 컴파일·표시 방향·소멸·상태 복원을 확인한다."""

import unittest
from types import SimpleNamespace

import test_directional_blur as blur_tests
from ferrial_drive.combat.guard_field import GuardField
from ferrial_drive.ui.components import Rect


class GuardFieldRenderTests(unittest.TestCase):
    driver = "opengl"
    setUp = blur_tests.DirectionalBlurTests.setUp
    tearDown = blur_tests.DirectionalBlurTests.tearDown
    pixels = blur_tests.DirectionalBlurTests.pixels

    def draw(self, field):
        from ferrial_drive.rendering.pico_guard_field import PicoGuardField

        camera = SimpleNamespace(zoom=1, world_to_screen=lambda point: point)
        owner = PicoGuardField(self.renderer)
        try:
            owner.draw(camera, field, (48, 32), 24)
            return self.pixels()
        finally:
            owner.close()

    def blue(self, pixels, x, y):
        return pixels[(y * 96 + x) * 4 + 2]

    def test_field_is_brighter_on_the_hit_side_and_renderer_state_survives(self):
        field = GuardField()
        field.absorb((-1, 0), 90)
        field.update(.05)
        pixels = self.draw(field)
        right = sum(self.blue(pixels, x, y) for x in range(56, 74) for y in range(18, 46))
        left = sum(self.blue(pixels, x, y) for x in range(22, 40) for y in range(18, 46))
        self.assertGreater(left, 0)
        self.assertGreater(right, left * 1.2)
        self.renderer.rect(Rect(0, 0, 4, 4), "#FF0000")
        self.assertEqual(self.pixels()[:3], b"\xff\x00\x00")

    def test_inactive_field_draws_nothing(self):
        self.assertEqual(max(self.draw(GuardField())[::4]), 0)


class NativeGuardFieldRenderTests(GuardFieldRenderTests):
    driver = "native_gl"


if __name__ == "__main__":
    unittest.main()
