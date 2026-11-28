"""직접 OpenGL의 모든 일반 정점 제출을 VBO 범위에 올린다."""

import ctypes as ct

from ferrial_drive.diagnostics.gpu_profile import bind_gl


ARRAY_BUFFER = 0x8892
ELEMENT_BUFFER = 0x8893
TRIANGLES = 0x0004
QUADS = 0x0007
UNSIGNED_INT = 0x1405
STATIC_DRAW = 0x88E4
STAGING_BYTES = 512 * 1024
BUFFER_BYTES = 2 * 1024**2
STREAM_DRAW = 0x88E0
PRIMITIVE_VERTICES = {0x0000: 1, 0x0001: 2, 0x0004: 3, 0x0007: 4}


class NativeVertexStream:
    def __init__(self, renderer, stride):
        self.renderer = renderer
        self.stride = stride
        self.buffer = ct.c_uint()
        # Core에는 사각형 모드가 없다. 대각선 1-3 분할은 기존 GL_QUADS 화면(Intel)과 대조해 정했다.
        self.quad_buffer = ct.c_uint()
        self.quad_capacity = 0
        self.staging = (ct.c_ubyte * STAGING_BYTES)()
        self.start = ct.addressof(self.staging)
        self.commands = []
        self.used = 0
        self.next_offset = BUFFER_BYTES
        u, i, size, ptr = ct.c_uint, ct.c_int, ct.c_ssize_t, ct.c_void_p
        for method, parameters in {
            "GenBuffers": [i, ptr], "DeleteBuffers": [i, ptr], "BufferData": [u, size, ptr, u],
            "BufferSubData": [u, size, size, ptr], "DrawElementsBaseVertex": [u, i, u, ptr, i],
        }.items():
            setattr(self, method, bind_gl(renderer.pico, "gl" + method, None, parameters))

    def append(self, vertices, count, mode, blend, texture, indices, index_count):
        stride = self.stride
        vertex_bytes = count * stride
        index_bytes = index_count * ct.sizeof(ct.c_uint) if indices else 0
        size = vertex_bytes + index_bytes
        if size > STAGING_BYTES:
            # 큰 단일 제출은 앞선 그룹을 먼저 그린 뒤 원본에서 바로 올린다.
            self.submit()
            self._draw_direct(vertices, vertex_bytes, indices, index_bytes, mode, blend, texture, count,
                              index_count)
            return True
        start = (self.used + stride - 1) // stride * stride
        if start + size > STAGING_BYTES:
            self.submit()
            start = 0
        ct.memmove(self.start + start, vertices, vertex_bytes)
        index_offset = start + vertex_bytes
        if index_bytes:
            ct.memmove(self.start + index_offset, indices, index_bytes)
        self.used = start + size
        first = start // stride
        primitive = PRIMITIVE_VERTICES.get(mode)
        if not index_bytes and primitive and count % primitive == 0 and self.commands:
            previous_mode, previous_blend, previous_texture, base, previous_count, _, previous_indices = self.commands[-1]
            if (not previous_indices and previous_count % primitive == 0 and base + previous_count == first
                    and (previous_mode, previous_blend, previous_texture) == (mode, blend, texture)):
                self.commands[-1] = mode, blend, texture, base, previous_count + count, 0, 0
                return True
        self.commands.append((mode, blend, texture, first, count, index_offset, index_count if index_bytes else 0))
        return True

    def submit(self):
        if not self.commands:
            return
        try:
            self._upload_and_draw(self.used, self.commands,
                                  lambda offset: self.BufferSubData(ARRAY_BUFFER, offset, self.used, self.staging))
        finally:
            self.commands.clear()
            self.used = 0

    def _draw_direct(self, vertices, vertex_bytes, indices, index_bytes, mode, blend, texture, count, index_count):
        # c_void_p 인자는 ctypes 배열·포인터·bytes를 그대로 받는다.
        def upload(offset):
            self.BufferSubData(ARRAY_BUFFER, offset, vertex_bytes, vertices)
            if index_bytes:
                self.BufferSubData(ARRAY_BUFFER, offset + vertex_bytes, index_bytes, indices)

        command = mode, blend, texture, 0, count, vertex_bytes, index_count if index_bytes else 0
        self._upload_and_draw(vertex_bytes + index_bytes, (command,), upload)

    def _upload_and_draw(self, size, commands, upload):
        renderer = self.renderer
        renderer._prepare_draw()
        if not self.buffer.value:
            self.GenBuffers(1, ct.byref(self.buffer))
        renderer.BindBuffer(ARRAY_BUFFER, self.buffer.value)
        renderer.BindBuffer(ELEMENT_BUFFER, self.buffer.value)
        try:
            offset = self.next_offset
            if offset + size > BUFFER_BYTES:
                # GPU가 참조 중인 저장소는 드라이버가 보유하고 다음 그룹은 새 저장소에 쓴다.
                # 2MiB보다 큰 단일 제출만 그 크기로 재지정하고, 다음 그룹에서 기본 크기로 돌아온다.
                self.BufferData(ARRAY_BUFFER, max(BUFFER_BYTES, size), None, STREAM_DRAW)
                offset = 0
            upload(offset)
            self.next_offset = BUFFER_BYTES if size > BUFFER_BYTES else (offset + size + 3) & ~3
            renderer.VertexAttribPointer(0, 2, 0x1406, 0, self.stride, offset)
            renderer.VertexAttribPointer(1, 4, 0x1401, 1, self.stride, offset + 8)
            renderer.VertexAttribPointer(2, 2, 0x1406, 0, self.stride, offset + 12)
            for mode, blend, texture, first, count, index_offset, index_count in commands:
                renderer._draw_material(blend, texture)
                if index_count:
                    self.DrawElementsBaseVertex(mode, index_count, 0x1405, offset + index_offset, first)
                elif mode == QUADS:
                    self._draw_quads(first, count // 4)
                else:
                    renderer.DrawArrays(mode, first, count)
        finally:
            renderer.BindBuffer(ELEMENT_BUFFER, 0)
            renderer.BindBuffer(ARRAY_BUFFER, 0)

    def _draw_quads(self, first, quads):
        if not quads:
            return
        renderer = self.renderer
        if not self.quad_buffer.value:
            self.GenBuffers(1, ct.byref(self.quad_buffer))
        renderer.BindBuffer(ELEMENT_BUFFER, self.quad_buffer.value)
        if quads > self.quad_capacity:
            capacity = max(quads, 2 * self.quad_capacity, 4096)
            indices = (ct.c_uint * (6 * capacity))(*(
                4 * quad + corner for quad in range(capacity) for corner in (0, 1, 3, 1, 2, 3)))
            self.BufferData(ELEMENT_BUFFER, ct.sizeof(indices), indices, STATIC_DRAW)
            self.quad_capacity = capacity
        self.DrawElementsBaseVertex(TRIANGLES, 6 * quads, UNSIGNED_INT, 0, first)
        renderer.BindBuffer(ELEMENT_BUFFER, self.buffer.value)

    def close(self):
        if self.quad_buffer.value:
            self.DeleteBuffers(1, ct.byref(self.quad_buffer))
            self.quad_buffer.value = 0
            self.quad_capacity = 0
        if self.buffer.value:
            self.DeleteBuffers(1, ct.byref(self.buffer))
            self.buffer.value = 0
