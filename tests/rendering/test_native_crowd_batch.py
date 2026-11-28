"""C++ 군집 제출의 GPU 출력과 SSBO 범위·프로그램·일반 바인딩 복원을 확인한다."""

import ctypes as ct
from types import SimpleNamespace
import unittest

from OpenGL import GL

from ferrial_drive.rendering.crowd_compute_frame import CrowdComputeFrame
from ferrial_drive.rendering.native_crowd_batch import NativeCrowdBatch
from test_native_gl_canvas import canvas


class NativeCrowdGpuTests(unittest.TestCase):
    def test_gpu_commands_instances_and_binding_ranges_match(self):
        with canvas("native_gl") as opened:
            source, shadow = object(), object()
            atlas = SimpleNamespace(tile_uv={id(source): (0., 0., 1., 1.), id(shadow): (0., 0., 1., 1.)},
                profiles={"small": {"move": {"starts": [0.], "directions": {"s": [(source, (-8, -12, 16, 12))]}}}},
                shadow_clips={}, shadows={}, shadow_source=shadow)
            frame = CrowdComputeFrame(opened.pico, atlas)
            native_batch = NativeCrowdBatch(frame)
            buffers = tuple(GL.glGenBuffers(7))
            try:
                # 기본 바인딩과 범위 바인딩이 서로 다르고, 0번 offset이 아닌 상태를 보존한다.
                alignment = int(GL.glGetIntegerv(GL.GL_SHADER_STORAGE_BUFFER_OFFSET_ALIGNMENT))
                for name in buffers:
                    GL.glBindBuffer(GL.GL_COPY_WRITE_BUFFER, name)
                    GL.glBufferData(GL.GL_COPY_WRITE_BUFFER, alignment + 256, None, GL.GL_DYNAMIC_DRAW)
                for i in range(5):
                    GL.glBindBufferRange(GL.GL_SHADER_STORAGE_BUFFER, i, buffers[i], alignment, 128)
                GL.glBindBuffer(GL.GL_SHADER_STORAGE_BUFFER, buffers[5])
                GL.glBindBuffer(GL.GL_COPY_WRITE_BUFFER, buffers[6])
                GL.glUseProgram(frame.shader.handle)
                rows = []
                for i in range(139):
                    enemy = SimpleNamespace(profile=SimpleNamespace(kind="small", hit_radius_pixels=18), alive=i % 5 != 0)
                    rows.append((float(i % 11), float(i - 70), enemy, SimpleNamespace(scale=1.25), ("move", "s", .3), None))
                runs = [rows[:73], [], rows[73:]]

                def state():
                    indexed = []
                    for i in range(5):
                        name, start, size = ct.c_int(), ct.c_int64(), ct.c_int64()
                        frame.get_indexed(GL.GL_SHADER_STORAGE_BUFFER_BINDING, i, ct.byref(name))
                        frame.get_indexed_size(GL.GL_SHADER_STORAGE_BUFFER_START, i, ct.byref(start))
                        frame.get_indexed_size(GL.GL_SHADER_STORAGE_BUFFER_SIZE, i, ct.byref(size))
                        indexed.append((name.value, start.value, size.value))
                    return (int(GL.glGetIntegerv(GL.GL_CURRENT_PROGRAM)),
                            int(GL.glGetIntegerv(GL.GL_COPY_WRITE_BUFFER_BINDING)),
                            int(GL.glGetIntegerv(GL.GL_SHADER_STORAGE_BUFFER_BINDING)), indexed)

                def read(name, size):
                    old = int(GL.glGetIntegerv(GL.GL_COPY_READ_BUFFER_BINDING))
                    try:
                        GL.glBindBuffer(GL.GL_COPY_READ_BUFFER, name)
                        return bytes(GL.glGetBufferSubData(GL.GL_COPY_READ_BUFFER, 0, size))
                    finally:
                        GL.glBindBuffer(GL.GL_COPY_READ_BUFFER, old)

                before = state()
                for shadows in (False, True):
                    for sort in (False, True):
                        outputs = []
                        for backend in (None, native_batch):
                            frame.cpp_batch = backend
                            frame.prepare(runs, .75, shadows, (-30., -100., 30., 100.), sort_shadows=sort)
                            self.assertEqual(state(), before)
                            commands = read(frame.compute_buffers[3], len(frame.command_slots) * 16)
                            instances = read(frame.buffers[1], frame.instances * 32)
                            import struct
                            visible = []
                            for first, slot in frame.command_slots.items():
                                count = struct.unpack_from("=4I", commands, slot * 16)[1]
                                visible.append(instances[first * 32:(first + count) * 32])
                            outputs.append((commands, visible))
                        self.assertEqual(outputs[0], outputs[1])
                self.assertEqual(GL.glGetError(), GL.GL_NO_ERROR)
            finally:
                GL.glUseProgram(0)
                for i in range(5):
                    GL.glBindBufferBase(GL.GL_SHADER_STORAGE_BUFFER, i, 0)
                GL.glBindBuffer(GL.GL_COPY_WRITE_BUFFER, 0)
                GL.glBindBuffer(GL.GL_SHADER_STORAGE_BUFFER, 0)
                GL.glDeleteBuffers(len(buffers), buffers)
                frame.close()


if __name__ == "__main__":
    unittest.main()
