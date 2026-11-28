"""입력 순서를 유지하는 HUD 도형 큐와 재사용 SDL 전송 버퍼."""

from contextlib import contextmanager
from ctypes import byref, c_float, c_int
from functools import lru_cache, wraps
from itertools import islice
from struct import Struct


VERTEX = Struct("=ff4Bff")
QUAD = Struct("= " + "ff4Bff " * 4)
QUAD_INDICES = Struct("=6i")
@lru_cache(maxsize=64)
def polygon_indices(point_count, separate):
    fan = tuple(value for index in range(1, point_count - 1) for value in (0, index, index + 1))
    return (fan, tuple(range(len(fan)))) if separate else (range(point_count), fan)


SOLID_QUAD = Struct("= " + "ff4Bff " * 6)


def batch_barrier(function):
    """즉시 그리기·텍스처 수명 변경 전에 대기 도형을 제출한다."""
    @wraps(function)
    def guarded(self, *args, **kwargs):
        self.flush_batch()
        return function(self, *args, **kwargs)
    return guarded


class HudBatchQueue:
    """같은 상태의 연속 도형만 합친다. 창·렌더러의 수명은 호출자가 소유한다."""

    def __init__(self, pico, *, vertex_capacity=2048, rect_capacity=1024):
        if any(type(value) is not int or value < 1 for value in (vertex_capacity, rect_capacity)):
            raise ValueError('HUD 버퍼 용량은 양의 정수여야 한다.')
        self.pico = pico
        self.enabled = True
        self.depth = 0
        self.kind = None
        self.texture = None
        self.rgba = None
        self.contains_text = False
        self.vertex_count = self.index_count = self.rect_count = 0
        self.vertices = self.indices = self.rects = None
        self.rect_views = []
        self.solid_atlases = ()
        self.vertex_capacity = self.index_capacity = self.rect_capacity = 0
        self.initial_vertex_capacity = vertex_capacity
        self.initial_rect_capacity = rect_capacity
        self.scale_x, self.scale_y = c_float(), c_float()
        self.stats = {}
        self.reset_stats()

    def reset_stats(self):
        self.stats = dict(geometry_requests=0, rectangle_requests=0, geometry_submits=0,
                          rectangle_submits=0, vertices=0, rectangles=0, buffer_allocations=0,
                          text_requests=0, text_submits=0, filtered_requests=0)

    @property
    def active(self):
        return self.enabled and self.depth > 0

    @contextmanager
    def frame(self):
        if not self.enabled:
            yield
            return
        outer = self.depth == 0
        if outer:
            self.reset_stats()
        self.depth += 1
        try:
            yield
        except BaseException:
            self.discard()
            raise
        else:
            if outer:
                self.flush()
        finally:
            self.depth -= 1

    def discard(self):
        self.kind = self.texture = self.rgba = None
        self.vertex_count = self.index_count = self.rect_count = 0
        self.contains_text = False

    def unit_scale(self):
        native = getattr(self.pico, "fdrive_native_gl", None)
        if native is not None:
            return native.state.scale == (1, 1)
        self.pico.SDL_RenderGetScale(self.pico.renderer, byref(self.scale_x), byref(self.scale_y))
        return self.scale_x.value == 1 and self.scale_y.value == 1

    def _geometry_buffer(self, vertices, indices):
        if vertices <= self.vertex_capacity and indices <= self.index_capacity:
            return
        if self.kind is not None:
            self.flush()
        self.vertex_capacity = max(self.initial_vertex_capacity, vertices, self.vertex_capacity * 2)
        self.index_capacity = max(self.vertex_capacity * 3, indices)
        self.vertices = (self.pico.SDL_Vertex * self.vertex_capacity)()
        self.indices = (c_int * self.index_capacity)()
        self.stats['buffer_allocations'] += 1

    def _begin_geometry(self, count, indices, texture):
        if self.kind is not None and (self.kind != 'geometry' or self.texture is not texture):
            self.flush()
        self._geometry_buffer(count, indices)
        if self.vertex_count + count > self.vertex_capacity or self.index_count + indices > self.index_capacity:
            self.flush()
        self.kind, self.texture = 'geometry', texture
        return self.vertex_count

    def text_quad(self, points, rgba, texture, uv):
        self.texture_quad(points, rgba, texture, uv, text=True)

    def texture_quad(self, points, rgba, texture, uv, *, text=False):
        start = self._begin_geometry(4, 6, texture)
        red, green, blue, alpha = rgba
        QUAD.pack_into(self.vertices, start * VERTEX.size,
            *points[0], red, green, blue, alpha, *uv[0], *points[1], red, green, blue, alpha, *uv[1],
            *points[2], red, green, blue, alpha, *uv[2], *points[3], red, green, blue, alpha, *uv[3])
        self._finish_quad(start, text)

    def texture_rect(self, x, y, width, height, rgba, texture, uv, *, text=False):
        """축에 정렬된 텍스처 사각형을 정점 객체 없이 쓴다."""
        start = self._begin_geometry(4, 6, texture)
        right, bottom = x + width, y + height
        (u0, v0), _, (u1, v1), _ = uv
        QUAD.pack_into(self.vertices, start * VERTEX.size,
                       x, y, *rgba, u0, v0, right, y, *rgba, u1, v0,
                       right, bottom, *rgba, u1, v1, x, bottom, *rgba, u0, v1)
        self._finish_quad(start, text)

    def damage_quad(self, x, y, width, height, rgba, texture, uv):
        self.texture_rect(x, y, width, height, rgba, texture, uv, text=True)

    def _finish_quad(self, start, text):
        QUAD_INDICES.pack_into(self.indices, self.index_count * 4, start, start + 1, start + 2,
                              start, start + 2, start + 3)
        self.vertex_count += 4
        self.index_count += 6
        self.stats['geometry_requests'] += 1
        self.stats['vertices'] += 4
        if text:
            self.stats['text_requests'] += 1
            self.contains_text = True
        else:
            self.stats['filtered_requests'] += 1
        if not self.active:
            self.flush()

    def _solid_material(self):
        if not self.solid_atlases:
            return None, (0, 0)
        native = self.pico.fdrive_native_gl
        if native.draw_blend == self.pico.SDL_BLENDMODE_BLEND:
            for atlas in self.solid_atlases:
                if atlas.texture is not None and atlas.texture is self.texture:
                    return atlas.texture, atlas.solid_uv()
            for atlas in self.solid_atlases:
                if atlas.texture is not None:
                    return atlas.texture, atlas.solid_uv()
        return None, (0, 0)

    def solid_quad(self, points, rgba):
        """색이 같은 두 삼각형을 독립 정점 순서 그대로 버퍼에 쓴다."""
        texture, uv = self._solid_material()
        start = self._begin_geometry(6, 6, texture)
        first, second, third, fourth = points
        SOLID_QUAD.pack_into(self.vertices, start * VERTEX.size,
                            *first, *rgba, *uv, *second, *rgba, *uv, *third, *rgba, *uv,
                            *first, *rgba, *uv, *third, *rgba, *uv, *fourth, *rgba, *uv)
        QUAD_INDICES.pack_into(self.indices, self.index_count * 4, start, start + 1, start + 2,
                              start + 3, start + 4, start + 5)
        self.vertex_count += 6
        self.index_count += 6
        self.stats['geometry_requests'] += 2
        self.stats['vertices'] += 6
        if not self.active:
            self.flush()

    def polygon(self, points, rgba, *, texture=None, uv=None, colors=None, separate_triangles=False):
        """볼록 다각형을 입력 순서의 triangle fan으로 쌓는다."""
        point_count = len(points)
        if point_count < 3:
            return
        order, faces = polygon_indices(point_count, separate_triangles)
        count, indices = len(order), len(faces)
        solid_uv = (0, 0)
        if texture is None and uv is None:
            texture, solid_uv = self._solid_material()
        start = self._begin_geometry(count, indices, texture)
        pack, stride, buffer = VERTEX.pack_into, VERTEX.size, self.vertices
        for offset, source in enumerate(order, start):
            pack(buffer, offset * stride, *points[source], *(rgba if colors is None else colors[source]),
                 *(solid_uv if uv is None else uv[source]))
        end = self.index_count + indices
        # 독립 인덱스는 SDL software의 삼각형→사각형 재해석을 막는다.
        self.indices[self.index_count:end] = [start + face for face in faces] if start else faces
        self.index_count = end
        self.vertex_count += count
        self.stats['geometry_requests'] += 1
        self.stats['vertices'] += count
        if not self.active:
            self.flush()

    def colored_mesh(self, vertices, faces):
        """하나의 색상 정점 메시를 분할 없이 큐에 추가한다."""
        count, index_count = len(vertices), len(faces)
        if not count or not index_count:
            return
        texture, uv = self._solid_material()
        start = self._begin_geometry(count, index_count, texture)
        for offset, (x, y, rgba) in enumerate(vertices, start):
            VERTEX.pack_into(self.vertices, offset * VERTEX.size, x, y, *rgba, *uv)
        end = self.index_count + index_count
        self.indices[self.index_count:end] = [start + index for index in faces] if start else faces
        self.index_count = end
        self.vertex_count += count
        self.stats['geometry_requests'] += 1
        self.stats['vertices'] += count
        if not self.active:
            self.flush()

    def solid_rectangles(self, rectangles, rgba):
        """연속 표식은 버퍼 공간을 묶어서 확보하고 단색 정점을 직접 기록한다."""
        texture, uv = self._solid_material()
        if texture is not None:
            self.stats['rectangle_requests'] += 1
            rows = (row for row in rectangles if row[2] > 0 and row[3] > 0)
            limit = max(1, self.initial_vertex_capacity // 4)
            u, v = uv
            while chunk := tuple(islice(rows, limit)):
                count = len(chunk)
                start = self._begin_geometry(count * 4, count * 6, texture)
                index = self.index_count
                for x, y, width, height in chunk:
                    right, bottom = x + width, y + height
                    QUAD.pack_into(self.vertices, start * VERTEX.size,
                                   x, y, *rgba, u, v, right, y, *rgba, u, v,
                                   right, bottom, *rgba, u, v, x, bottom, *rgba, u, v)
                    QUAD_INDICES.pack_into(self.indices, index * 4,
                                          start, start + 1, start + 2, start, start + 2, start + 3)
                    start += 4
                    index += 6
                self.vertex_count += count * 4
                self.index_count += count * 6
                self.stats['geometry_requests'] += count
                self.stats['vertices'] += count * 4
                self.stats['filtered_requests'] += count
                self.stats['rectangles'] += count
                if not self.active:
                    self.flush()
            return
        self.rectangles(rectangles, rgba)

    def rectangles(self, rectangles, rgba):
        """같은 색의 연속 사각형을 SDL_RenderFillRects로 묶어 전달한다."""
        texture, uv = self._solid_material()
        if texture is not None:
            self.stats['rectangle_requests'] += 1
            for x, y, width, height in rectangles:
                if width > 0 and height > 0:
                    self.texture_rect(x, y, width, height, rgba, texture, (uv,) * 4)
                    self.stats['rectangles'] += 1
            return
        if self.kind is not None and (self.kind != 'rectangles' or self.rgba != rgba):
            self.flush()
        if self.rects is None:
            self.rect_capacity = self.initial_rect_capacity
            self.rects = (self.pico.SDL_Rect * self.rect_capacity)()
            self.rect_views = list(self.rects)
            self.stats['buffer_allocations'] += 1
        self.stats['rectangle_requests'] += 1
        for x, y, width, height in rectangles:
            if self.rect_count == self.rect_capacity:
                self.flush()
            self.kind, self.rgba = 'rectangles', rgba
            rect = self.rect_views[self.rect_count]
            rect.x, rect.y, rect.w, rect.h = x, y, width, height
            self.rect_count += 1
            self.stats['rectangles'] += 1
        if not self.active:
            self.flush()

    def flush(self):
        if self.kind is None:
            return
        p = self.pico
        try:
            if self.kind == 'geometry':
                result = p.SDL_RenderGeometry(p.renderer, self.texture, self.vertices, self.vertex_count,
                                              self.indices, self.index_count)
                self.stats['geometry_submits'] += 1
                self.stats['text_submits'] += int(self.contains_text)
            else:
                result = p.SDL_SetRenderDrawColor(p.renderer, *self.rgba)
                if not result:
                    result = p.SDL_RenderFillRects(p.renderer, self.rects, self.rect_count)
                self.stats['rectangle_submits'] += 1
            if result:
                raise RuntimeError('HUD 배치 제출 실패: ' + p.SDL_GetError().decode('utf-8', errors='replace'))
        finally:
            # 실패한 명령은 다음 프레임이나 정리 시 재실행하지 않는다.
            self.discard()

    def close(self):
        self.discard()
        self.vertices = self.indices = self.rects = None
        self.rect_views.clear()
        self.vertex_capacity = self.index_capacity = self.rect_capacity = 0
