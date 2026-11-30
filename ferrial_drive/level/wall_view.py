"""벽과 자동문을 플레이어 뒤와 앞의 두 묶음으로 그린다. 창·입력은 실행하는 쪽이 관리한다."""

from ctypes import c_int

from .floor_view import rgba
from .wall_mesh import ATLAS_ROWS, ATLAS_SIZE, covers, gate_quads, in_front, wall_quads

COVER_ALPHA = 105
FALLBACK_COLORS = {"face": "#3A414C", "pillar": "#5A6472", "cap": "#20252C", "edge": "#8A94A3", "gate_top": "#333B45",
                   "gate_face": "#2E353E", "door_lead": "#3D454F", "door_top_lead": "#4A535E",
                   "gate_end": "#1C2128"}


class WallView:
    def __init__(self, pico, layout, *, textured=True):
        self.pico, self.layout = pico, layout
        self.texture = None
        self.missing_texture = False
        path = layout.materials["wall"].texture
        if textured and path.is_file():
            self.texture = pico.IMG_LoadTexture(pico.renderer, str(path).encode("utf-8"))
            if not self.texture:
                raise OSError(f"벽 텍스처를 열 수 없다: {path}")
            pico.SDL_SetTextureScaleMode(self.texture, pico.SDL_ScaleModeLinear)
            pico.SDL_SetTextureBlendMode(self.texture, pico.SDL_BLENDMODE_BLEND)
        else:
            self.missing_texture = textured
        self.static = [self._prepare(quad) for quad in wall_quads(layout)]
        self.gate_layouts = {gate.gate_id: gate for gate in layout.gates}
        self.openness = {gate_id: 0.0 for gate_id in self.gate_layouts}
        self.gates = {gate_id: self._gate_pieces(gate_id) for gate_id in self.gate_layouts}
        # 열리는 중에는 칸이 잘리기만 한다. 세로 문의 끝면 두 장까지 담을 여유를 둔다.
        capacity = len(self.static) + sum(len(pieces) + 2 for pieces in self.gates.values())
        self.vertices = (pico.SDL_Vertex * (capacity * 4))()
        self.indices = (c_int * (capacity * 6))()
        self.quads = ()
        self._sort()

    def _prepare(self, quad):
        top, bottom = ATLAS_ROWS[quad.region]
        height = ATLAS_SIZE[1]
        uv = []
        for u, v in quad.uv:
            # 이웃 영역이 번지지 않도록 반 텍셀 안쪽을 읽는다.
            row = min(bottom - 0.5, max(top + 0.5, top + v * (bottom - top)))
            uv.append((u, row / height))
        if self.texture:
            color = tuple(round(255 * quad.shade) for _ in range(3))
        else:
            color = tuple(round(value * quad.shade) for value in rgba(FALLBACK_COLORS[quad.region])[:3])
        xs, ys, zs = zip(*quad.points)
        return quad, (min(xs), min(ys), max(xs), max(ys), max(zs)), tuple(uv), color

    def _gate_pieces(self, gate_id):
        return [self._prepare(quad)
                for quad in gate_quads(self.gate_layouts[gate_id], self.layout, self.openness[gate_id])]

    def _sort(self):
        quads = list(self.static)
        for pieces in self.gates.values():
            quads += pieces
        self.quads = tuple(sorted(quads, key=lambda row: row[0].depth))

    def set_openness(self, openness):
        """`{게이트 id: 0~1}`. 값이 바뀐 문만 다시 만든다."""
        changed = [gate_id for gate_id, value in openness.items() if self.openness[gate_id] != value]
        for gate_id in changed:
            self.openness[gate_id] = openness[gate_id]
            self.gates[gate_id] = self._gate_pieces(gate_id)
        if changed:
            self._sort()

    def draw(self, project, lift_pixels, visible_m, *, position_m, radius_m, front, body=None):
        """플레이어의 지면 위치보다 뒤(`front=False`) 또는 앞의 면을 그린다.

        `lift_pixels`는 높이 1m의 화면 픽셀이다. 앞쪽 면이 화면의 `body` 사각형과 겹치면 반투명하게 그린다.
        """
        left, top, right, bottom = visible_m
        origin = project((0, 0))
        meters_per_screen_y = project((0, 1))[1] - origin[1]
        used = count = 0
        for quad, bounds, uv, color in self.quads:
            if in_front(quad, position_m, radius_m) != front:
                continue
            x0, y0, x1, y1, tall = bounds
            if x1 < left or x0 > right or y1 < top or y0 - tall * lift_pixels / meters_per_screen_y > bottom:
                continue
            screen = []
            for x, y, z in quad.points:
                sx, sy = project((x, y))
                screen.append((sx, sy - z * lift_pixels))
            alpha = COVER_ALPHA if front and body is not None and covers(screen, body) else 255
            for (sx, sy), (u, v) in zip(screen, uv):
                vertex = self.vertices[used]
                vertex.position.x, vertex.position.y = sx, sy
                vertex.color.r, vertex.color.g, vertex.color.b, vertex.color.a = *color, alpha
                vertex.tex_coord.x, vertex.tex_coord.y = u, v
                used += 1
            for offset in (0, 1, 2, 0, 2, 3):
                self.indices[count] = used - 4 + offset
                count += 1
        if not used:
            return
        p = self.pico
        p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_BLEND)
        if p.SDL_RenderGeometry(p.renderer, self.texture, self.vertices, used, self.indices, count) != 0:
            raise RuntimeError("벽 삼각형 제출 실패")

    def close(self):
        if self.texture:
            self.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
