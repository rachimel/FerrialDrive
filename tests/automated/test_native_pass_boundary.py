"""native GL 셰이더 패스 경계가 상태를 조회하지 않고 복원하는지 가짜 GL로 확인한다."""

from types import SimpleNamespace
import unittest

from ferrial_drive.rendering.enemy_gl_sheet import EnemyGlSheet
from ferrial_drive.rendering.gl_pass import COLOR_BUFFER_STATE, SdlOpenGLPass
from ferrial_drive.rendering.native_gl import NativeGlRenderer, TargetState
from ferrial_drive.rendering.pico_runtime_mesh import _mesh_bindings

MESH_FUNCTIONS = ("BindBufferBase", "BindBuffer", "BindRenderbuffer", "BindFramebuffer", "DepthFunc", "DepthMask",
                  "CullFace", "FrontFace", "ClearDepth")
NATIVE_FUNCTIONS = ("UseProgram", "BindVertexArray", "ActiveTexture", "BindTexture", "BlendEquationSeparate",
                    "ColorMask", "Disable", "Enable", "Viewport", "Scissor")
PASS_FUNCTIONS = ("glUseProgram", "glEnable", "glDisable", "glBlendEquationSeparate", "glBlendFuncSeparate",
                  "glViewport", "glUniform1f", "glUniform2f", "glActiveTexture", "glBindTexture")


def recorder(calls, name):
    return lambda *args: calls.append((name, *args))


def forbidden(*args):
    raise AssertionError("native 패스 경계에서 GL 상태를 조회했다.")


def fake_native(calls):
    native = NativeGlRenderer.__new__(NativeGlRenderer)
    native.vertex_stream = None
    native._draw_ready = False
    native._pass_owner = None
    native.target = None
    native.drawable_size = (1920, 1080)
    native.state = native.screen = TargetState()
    native.default_vao = SimpleNamespace(value=1)
    for name in NATIVE_FUNCTIONS:
        setattr(native, name, recorder(calls, name))
    native.GetIntegerv = forbidden
    return native


def fake_pass(native, calls, program):
    sampler = SdlOpenGLPass.__new__(SdlOpenGLPass)
    sampler.pico = SimpleNamespace(fdrive_native_gl=native)
    sampler.depth = 0
    sampler.shader = SimpleNamespace(handle=program)
    sampler.uniforms = {"outputSize": 0, "targetFlip": 1}
    for name in PASS_FUNCTIONS:
        setattr(sampler, name, recorder(calls, name))
    sampler.integer = sampler.glGetIntegerv = sampler.glIsEnabled = forbidden
    return sampler


class NativePassBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.native = fake_native(self.calls)
        self.sampler = fake_pass(self.native, self.calls, 7)

    def restored(self, start):
        return self.calls[start:]

    def test_batch_restores_contract_and_renderer_values_without_queries(self):
        # 2배율 논리 좌표의 부분 뷰포트와 클립을 가진 화면 타깃
        self.native.state = TargetState((2.0, 2.0), (10, 20, 300, 200), (5, 6, 50, 40))
        with self.sampler.batch(raster_attributes=COLOR_BUFFER_STATE):
            self.assertEqual(self.sampler.viewport, (20, 40, 600, 400))
            self.assertEqual(self.sampler.output_size, (1920, 1080))
            self.assertEqual(self.sampler.target_flip, 1)
            self.assertIn(("glUseProgram", 7), self.calls)
            start = len(self.calls)
        self.assertEqual(self.restored(start), [
            ("UseProgram", 0), ("ActiveTexture", 0x84C0), ("BindTexture", 0x0DE1, 0),
            ("BlendEquationSeparate", 0x8006, 0x8006), ("ColorMask", 1, 1, 1, 1),
            ("Disable", 0x0B44), ("Disable", 0x0B71),
            ("Viewport", 20, 640, 600, 400), ("Enable", 0x0C11), ("Scissor", 30, 948, 100, 80),
        ])
        self.assertEqual(self.sampler.depth, 0)

    def test_render_target_values_come_from_renderer(self):
        self.native.target = SimpleNamespace(width=256, height=128, framebuffer=9)
        self.native.state = TargetState()
        with self.sampler.batch():
            self.assertEqual(self.sampler.output_size, (256, 128))
            self.assertEqual(self.sampler.target_flip, -1)
            self.assertEqual(self.sampler.viewport, (0, 0, 256, 128))
            start = len(self.calls)
        self.assertEqual(self.restored(start)[-2:], [("Viewport", 0, 0, 256, 128), ("Disable", 0x0C11)])

    def test_same_pass_reenters_but_another_pass_is_rejected(self):
        other = fake_pass(self.native, self.calls, 8)
        with self.sampler.batch():
            with self.sampler.batch():
                self.assertEqual(self.sampler.depth, 2)
            with self.assertRaisesRegex(RuntimeError, "중첩"):
                with other.batch():
                    pass
            self.assertEqual(self.sampler.depth, 1)
        with other.batch():
            pass

    def test_failure_inside_pass_releases_owner(self):
        with self.assertRaisesRegex(ValueError, "그리기 실패"):
            with self.sampler.batch():
                raise ValueError("그리기 실패")
        self.assertIsNone(self.native._pass_owner)
        self.assertEqual(self.sampler.depth, 0)
        self.assertIn(("UseProgram", 0), self.calls)

    def test_enemy_sheet_frame_owns_one_pass_and_restores_framebuffer(self):
        self.native.target = SimpleNamespace(width=640, height=360, framebuffer=9)
        sheet = EnemyGlSheet.__new__(EnemyGlSheet)
        sheet.pico = self.sampler.pico
        texture = object()
        sheet.targets = {id(texture): (texture, 3, SimpleNamespace(value=11))}
        sheet.intermediate = ()
        sheet.smaa_layers = None
        sheet.clear_color = None
        for name in ("glBindFramebuffer", "glColorMask", "glClearBufferfv"):
            setattr(sheet, name, recorder(self.calls, name))
        other = fake_pass(self.native, self.calls, 8)
        with sheet.frame(self.sampler, (texture,)):
            with sheet.target(texture, (64, 32)), sheet.batch(self.sampler):
                with self.sampler.batch():  # 시트가 설정한 sampler는 다시 진입해도 통과한다.
                    pass
            with self.assertRaisesRegex(RuntimeError, "EnemyGlSheet"):
                with other.batch():
                    pass
        self.assertIsNone(self.native._pass_owner)
        framebuffers = [call[2] for call in self.calls if call[0] == "glBindFramebuffer"]
        self.assertEqual(framebuffers, [11, 9])
        self.assertEqual(self.calls[-2:], [("Viewport", 0, 0, 640, 360), ("Disable", 0x0C11)])

    def mesh_scope(self, *, initializing):
        for name in MESH_FUNCTIONS:
            setattr(self.native, name, recorder(self.calls, name))
        mesh = SimpleNamespace(pico=self.sampler.pico)
        return _mesh_bindings(mesh, initializing=initializing)

    def test_mesh_state_returns_to_contract_without_queries(self):
        self.native.target = SimpleNamespace(width=256, height=128, framebuffer=9)
        with self.sampler.batch(), self.mesh_scope(initializing=False):
            start = len(self.calls)
        restored = self.calls[start:]
        self.assertEqual(restored[:4], [("BindBufferBase", 0x90D2, 0, 0), ("BindBufferBase", 0x90D2, 1, 0),
                                        ("BindVertexArray", 1), ("BindFramebuffer", 0x8CA9, 9)])
        units = [call[1] - 0x84C0 for call in restored if call[0] == "ActiveTexture"]
        self.assertEqual(units[:4], [3, 2, 1, 0])
        for call in (("Disable", 0x8037), ("DepthFunc", 0x0201), ("DepthMask", 1), ("CullFace", 0x0405),
                     ("FrontFace", 0x0901), ("ClearDepth", 1.0)):
            self.assertIn(call, restored)
        self.assertNotIn("BindBuffer", [call[0] for call in restored])
        self.assertNotIn("BindRenderbuffer", [call[0] for call in restored])

    def test_mesh_initialization_also_clears_resource_bindings_after_failure(self):
        with self.assertRaisesRegex(ValueError, "생성 실패"):
            with self.sampler.batch(), self.mesh_scope(initializing=True):
                raise ValueError("생성 실패")
        self.assertIn(("BindBuffer", 0x8892, 0), self.calls)
        self.assertIn(("BindRenderbuffer", 0x8D41, 0), self.calls)
        self.assertIn(("BindFramebuffer", 0x8CA9, 0), self.calls)
        self.assertIsNone(self.native._pass_owner)

    def test_mesh_state_requires_a_shader_pass(self):
        with self.assertRaisesRegex(RuntimeError, "패스 안에서만"):
            with self.mesh_scope(initializing=False):
                pass

    def test_mesh_without_native_gl_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "직접 OpenGL"):
            _mesh_bindings(SimpleNamespace(pico=SimpleNamespace()))

    def test_local_scopes_use_contract_values_and_query_only_unlisted_names(self):
        queried = []
        self.sampler.integer = lambda name: queried.append(name) or 99
        self.assertEqual([self.sampler.outer_binding(name) for name in (0x85B5, 0x8894, 0x88EF, 0x0CF5, 0x0CF2)],
                         [1, 0, 0, 4, 0])
        self.assertEqual(self.sampler.outer_storage_binding(6), 0)
        self.assertEqual(queried, [])
        self.assertEqual(self.sampler.outer_binding(0x8C2C), 99)  # 감사하지 않은 버퍼 텍스처 바인딩
        self.assertEqual(queried, [0x8C2C])

    def test_sdl_local_scopes_keep_querying(self):
        self.sampler.pico = SimpleNamespace()
        self.sampler.integer = lambda name: 99
        self.sampler.glGetIntegeri_v = lambda name, index, value: setattr(value._obj, "value", 40 + index)
        self.assertEqual(self.sampler.outer_binding(0x85B5), 99)
        self.assertEqual(self.sampler.outer_binding(0x0CF5), 99)
        self.assertEqual(self.sampler.outer_storage_binding(2), 42)

    def texture_upload_bindings(self):
        with self.native._bind_texture(31):
            start = len(self.calls)
        return self.calls[start:]

    def test_texture_binding_outside_pass_restores_the_recorded_texture(self):
        for ready, recorded, expected in ((True, 12, 12), (True, None, 0), (False, 12, 0)):
            with self.subTest(draw_ready=ready, recorded=recorded):
                self.native._draw_ready, self.native._actual_texture = ready, recorded
                self.assertEqual(self.texture_upload_bindings(),
                                 [("BindTexture", 0x0DE1, expected), ("ActiveTexture", 0x84C0)])

    def test_texture_binding_inside_pass_still_queries(self):
        values = {0x84E0: 0x84C2, 0x8069: 17}
        self.native.integer = values.__getitem__
        with self.sampler.batch():
            self.assertEqual(self.texture_upload_bindings(),
                             [("BindTexture", 0x0DE1, 17), ("ActiveTexture", 0x84C2)])

    def test_pixel_unpack_restores_defaults_without_queries(self):
        for name in ("BindBuffer", "PixelStorei"):
            setattr(self.native, name, recorder(self.calls, name))
        with self.native._pixel_transfer(pack=False, row_length=64):
            start = len(self.calls)
        self.assertEqual(self.calls[start:], [
            ("PixelStorei", 0x0CF0, 0), ("PixelStorei", 0x0CF2, 0), ("PixelStorei", 0x0CF3, 0),
            ("PixelStorei", 0x0CF4, 0), ("PixelStorei", 0x0CF5, 4), ("BindBuffer", 0x88EC, 0)])

    def test_attribute_stack_is_rejected_on_native(self):
        with self.assertRaisesRegex(RuntimeError, "속성 스택"):
            with self.sampler.preserve_texture_bindings():
                pass


if __name__ == "__main__":
    unittest.main()
