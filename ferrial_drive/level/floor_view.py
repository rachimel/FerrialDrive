"""맵의 재질 바닥·가장자리 테두리·게이트를 Pico2D 렌더러의 삼각형으로 그린다.

창·입력·시간 갱신은 실행하는 쪽이 관리한다. 투영은 `project(point_m) -> 화면 픽셀` 함수로 받는다.
"""

from ctypes import c_int
from math import hypot

from .border import border_tiles, boundary_loops, fitted_tiles, screen_offset, threshold_tiles
from .layout import tile_polygon
from .lighting import gate_shadow_layers, lightmap_pieces


def rgba(color, alpha=255):
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16), alpha


class TriangleBatch:
    """한 텍스처의 월드 고정 삼각형. 정점 위치만 프레임마다 다시 투영한다."""

    def __init__(self, pico, pieces, color):
        self.pieces = []
        for points, uv in pieces:
            xs, ys = zip(*points)
            self.pieces.append((min(xs), min(ys), max(xs), max(ys), points, uv))
        self.color = color
        capacity = max(1, sum(len(piece[4]) for piece in self.pieces))
        self.vertices = (pico.SDL_Vertex * capacity)()
        self.indices = (c_int * (capacity * 3))()

    def build(self, project, visible_m):
        left, top, right, bottom = visible_m
        used = count = 0
        for x0, y0, x1, y1, points, uv in self.pieces:
            if x1 < left or x0 > right or y1 < top or y0 > bottom:
                continue
            for point, texel in zip(points, uv):
                vertex = self.vertices[used]
                vertex.position.x, vertex.position.y = project(point)
                vertex.color.r, vertex.color.g, vertex.color.b, vertex.color.a = self.color
                vertex.tex_coord.x, vertex.tex_coord.y = texel
                used += 1
            for corner in range(1, len(points) - 1):
                first = used - len(points)
                self.indices[count] = first
                self.indices[count + 1] = first + corner
                self.indices[count + 2] = first + corner + 1
                count += 3
        return used, count


class MapFloorView:
    def __init__(self, pico, layout, *, textured=True):
        self.pico, self.layout = pico, layout
        self.textures = {}
        self.missing_textures = []
        self.batches = []
        self.lightmap = self.lightmap_batch = None
        self.gate_shadows = []
        # 조명은 조명 설정이 있는 맵의 재질 표시에서만 그린다.
        self.lit = textured and layout.lighting is not None
        try:
            if textured:
                self._load_textures()
            self._build_batches()
            self._build_edges()
            self.set_openness({gate.gate_id: 0.0 for gate in layout.gates})
        except BaseException:
            self.close()
            raise

    def _load_textures(self):
        p = self.pico
        for name, material in self.layout.materials.items():
            if name == "wall":
                continue  # 벽 아틀라스는 WallView가 소유한다.
            if not material.texture.is_file():
                self.missing_textures.append(name)
                continue
            texture = p.IMG_LoadTexture(p.renderer, str(material.texture).encode("utf-8"))
            if not texture:
                raise OSError(f"바닥 텍스처를 열 수 없다: {material.texture}")
            p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)
            self.textures[name] = texture
        if self.layout.lighting is not None:
            self._load_lightmap(self.layout.lighting["texture"])

    def _load_lightmap(self, path):
        p = self.pico
        if not path.is_file():
            self.missing_textures.append("lightmap")
            return
        self.lightmap = p.IMG_LoadTexture(p.renderer, str(path).encode("utf-8"))
        if not self.lightmap:
            raise OSError(f"라이트맵을 열 수 없다: {path}")
        p.SDL_SetTextureScaleMode(self.lightmap, p.SDL_ScaleModeLinear)
        p.SDL_SetTextureBlendMode(self.lightmap, p.SDL_BLENDMODE_BLEND)
        self.lightmap_batch = TriangleBatch(p, lightmap_pieces(self.layout), (255, 255, 255, 255))

    def set_openness(self, openness):
        """`{게이트 id: 0~1}`에 맞춰 문짝이 바닥에 드리우는 그림자를 다시 만든다."""
        if not self.lit:
            return
        self.gate_shadows = [TriangleBatch(self.pico, [(points, ((0, 0),) * len(points)) for points in pieces],
                                           (0, 0, 0, alpha))
                             for pieces, alpha in gate_shadow_layers(self.layout, openness) if pieces]

    def _build_batches(self):
        # 구역을 모두 그린 뒤 바닥 표시를 겹친다.
        for surfaces in (self.layout.zones, self.layout.floor_marks):
            grouped = {}
            for surface in surfaces:
                material = self.layout.materials[surface.material]
                grouped.setdefault(surface.material, []).extend(
                    (points, uv) for _, _, points, uv in tile_polygon(surface.polygon, material.tile_m))
            for name, pieces in grouped.items():
                self.batches.append(self._material_batch(name, pieces))

    def _build_edges(self):
        """바깥 띠와 바닥 가장자리의 테두리 타일, 게이트를 만든다."""
        border = self.layout.border
        scale = border["pixels_per_meter"], border["y_scale"]
        loops = boundary_loops([zone.polygon for zone in self.layout.zones])
        self.rim_batches = []
        for pixels, color in ((border["rim_pixels"] + border["edge_pixels"], border["edge_color"]),
                              (border["rim_pixels"], border["rim_color"])):
            pieces = [piece for loop in loops for piece in band(loop, screen_offset(loop, pixels, *scale))]
            self.rim_batches.append(TriangleBatch(self.pico, pieces, rgba(color)))
        tiles = [piece for loop in loops
                 for piece in border_tiles(loop, border["width_pixels"], border["length_pixels"], *scale)]
        # 바닥 재질이 바뀌는 출입구는 방의 테두리를 같은 폭·칸 간격의 문턱으로 잇는다.
        tiles += [piece for line in self.layout.thresholds
                  for piece in threshold_tiles(*line, border["width_pixels"], border["length_pixels"], *scale)]
        self.border_batch = self._material_batch(border["material"], tiles)
        self.gate_batch = self._material_batch(
            "gate", [piece for gate in self.layout.gates
                     for piece in fitted_tiles(gate.polygon, border["gate_segment_pixels"], *scale)])
        # 화면 두께를 월드로 되돌리면 세로가 더 크다. 가시 범위 여유는 세로 기준으로 잡는다.
        self.margin_m = (border["rim_pixels"] + border["edge_pixels"]) * 2 / scale[0] / scale[1]

    def _material_batch(self, name, pieces):
        texture = self.textures.get(name)
        color = (255, 255, 255, 255) if texture else rgba(self.layout.materials[name].fallback_color)
        return name, texture, TriangleBatch(self.pico, pieces, color)

    def draw(self, project, visible_m, *, flat=False):
        """`visible_m`은 (왼쪽, 위, 오른쪽, 아래) 월드 미터 범위다.

        `flat`은 크게 축소한 평면도용이다. 밉맵 없는 타일의 격자 얼룩을 피해 대체 색만 칠한다.
        """
        p = self.pico
        margin = self.margin_m
        wide = (visible_m[0] - margin, visible_m[1] - margin, visible_m[2] + margin, visible_m[3] + margin)
        p.SDL_SetRenderDrawColor(p.renderer, *rgba(self.layout.background_color))
        p.SDL_RenderClear(p.renderer)
        for batch in self.rim_batches:
            self.submit(None, batch, project, wide)
        # 구역 → 바닥 표시 → 게이트 → 테두리 순서로 겹친다. 테두리는 표시와 게이트 위에서도 이어진다.
        for name, texture, batch in (*self.batches, self.gate_batch, self.border_batch):
            if flat:
                batch.color, previous = rgba(self.layout.materials[name].fallback_color), batch.color
                self.submit(None, batch, project, wide)
                batch.color = previous
            else:
                self.submit(texture, batch, project, wide)
        if not flat:
            self._draw_lighting(project, wide)

    def _draw_lighting(self, project, visible_m):
        """바닥을 모두 그린 뒤 검은색의 알파 합성으로 어둡게 한다. 벽과 기체는 이 뒤에 그린다."""
        if self.lightmap_batch is not None:
            self.submit(self.lightmap, self.lightmap_batch, project, visible_m)
        if self.gate_shadows:
            self.pico.SDL_SetRenderDrawBlendMode(self.pico.renderer, self.pico.SDL_BLENDMODE_BLEND)
            for batch in self.gate_shadows:
                self.submit(None, batch, project, visible_m)

    def submit(self, texture, batch, project, visible_m):
        vertex_count, index_count = batch.build(project, visible_m)
        if not vertex_count:
            return
        p = self.pico
        if p.SDL_RenderGeometry(p.renderer, texture, batch.vertices, vertex_count, batch.indices, index_count) != 0:
            raise RuntimeError("맵 삼각형 제출 실패")

    def close(self):
        for texture in self.textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.textures.clear()
        if self.lightmap:
            self.pico.SDL_DestroyTexture(self.lightmap)
        self.lightmap = self.lightmap_batch = None
        self.gate_shadows = []
        self.batches = []


def band(loop, other):
    """같은 꼭짓점 수의 두 경계 사이를 변마다 사각형으로 채운다."""
    count = len(loop)
    return [((loop[index], loop[(index + 1) % count], other[(index + 1) % count], other[index]), ((0, 0),) * 4)
            for index in range(count)]


def stroke(start, end, width_m):
    """선분을 끝이 반폭만큼 늘어난 사각형으로 만든다. 꺾이는 모서리의 틈을 메운다."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = hypot(dx, dy)
    if not length:
        raise ValueError("길이가 0인 선분이다.")
    ux, uy = dx / length * width_m / 2, dy / length * width_m / 2
    points = ((start[0] - ux + uy, start[1] - uy - ux), (end[0] + ux + uy, end[1] + uy - ux),
              (end[0] + ux - uy, end[1] + uy + ux), (start[0] - ux - uy, start[1] - uy + ux))
    return points, ((0, 0),) * 4
