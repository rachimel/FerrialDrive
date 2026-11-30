"""튜토리얼 맵 바닥·배치 미리보기
금속 바닥·입체 벽·게이트·이동 충돌·훈련 지점·HUD 미니맵을 게임 투영과 평면도로 확인한다.
전투는 연결하지 않는다.
"""

import argparse
import ctypes as ct
import json
from math import hypot, sqrt
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_PRESETS = [
    {"id": "textured", "label": "금속 바닥", "args": []},
    {"id": "demo", "label": "공개 단색 시연", "args": ["--demo"]},
]
sys.path.insert(0, str(ROOT))

from ferrial_drive.level.collision import MapCollision
from ferrial_drive.level.floor_view import MapFloorView, TriangleBatch, rgba, stroke
from ferrial_drive.level.gates import GateMotion
from ferrial_drive.level.layout import load_layout
from ferrial_drive.level.minimap import MinimapFit, map_walls
from ferrial_drive.level.wall_mesh import body_screen_rect
from ferrial_drive.level.wall_view import WallView
from ferrial_drive.rendering.canvas import PicoCanvas, default_game_render_driver
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.config import UiConfig

MAP_PATH = ROOT / "game/tutorial_map.json"
HUD_CONFIG_PATH = ROOT / "samples/ui_unit_test_v2/ui_config.json"
PRESENTATION_PATH = ROOT / "samples/sword_movement/movement_config.json"
FONT_PATH = ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"
WINDOW_SIZE = (1600, 900)
MOVE_SPEED_MPS = 50
FAST_SPEED_MPS = 100
BOOST_SPEED_MPS = 250
PLAYER_RADIUS_M = 2.5
PLAYER_HEIGHT_M = 9  # 가림 확인용 기체 대체 상자의 높이
OVERVIEW_MARGIN_PIXELS = 40
MARKER_GROUPS = (("move_markers", "#58D8FF", 7.0, "이동"), ("gun_targets", "#FFB24A", 5.0, "사격"),
                 ("melee_targets", "#FF6A5C", 5.0, "근접"))


class MinimapPreview:
    """본편 HUD의 미니맵 그리기에 튜토리얼 맵의 외곽선과 위치를 전달한다."""

    def __init__(self, layout):
        from ferrial_drive.ui.hud_renderer import PicoV2Renderer
        from ferrial_drive.ui.hud_view import UiV2View

        self.layout = layout
        config = UiConfig(HUD_CONFIG_PATH)
        self.renderer = PicoV2Renderer(config.font_paths, config.font_sizes)
        self.view = UiV2View(config, self.renderer)
        x, y, width, height = self.view.layout["minimap"]
        self.view.layout["minimap"] = [x, y, width * layout.minimap_scale, height * layout.minimap_scale]
        self.rect = Rect(*self.view.layout["minimap"])
        self.fit = MinimapFit(layout.size_m, (self.rect.width, self.rect.height))
        self.config = config
        self.set_open_gates(())

    def set_open_gates(self, open_gates):
        self.config.data["v2"]["map_walls"] = map_walls(self.layout, self.fit, open_gates=open_gates)

    def draw(self, player_m, facing):
        hud = SimpleNamespace(radar_contacts=())
        with self.renderer.scaled(self.view.style["map_scale"], self.view.layout["minimap"][:2]):
            self.view.minimap(hud, 1, player_position=self.fit.point(player_m), player_facing=facing)
            for name, color, _, _ in MARKER_GROUPS:
                for point in getattr(self.layout, name):
                    self.dot(point, color)
            self.dot(self.layout.guard_drone, "#C58BFF")
        self.renderer.flush_batch()

    def dot(self, point_m, color):
        u, v = self.fit.point(point_m)
        self.renderer.rect(Rect(self.rect.x + u * self.rect.width - 1.5, self.rect.y + v * self.rect.height - 1.5,
                                3, 3), color, 1)

    def close(self):
        self.renderer.close()


class MapPreview:
    def __init__(self, pico, layout, *, textured, pixels_per_meter, y_scale):
        self.pico, self.layout = pico, layout
        self.pixels_per_meter, self.y_scale = pixels_per_meter, y_scale
        self.floor = MapFloorView(pico, layout, textured=textured)
        self.walls = WallView(pico, layout, textured=textured)
        self.collision = MapCollision(layout)
        self.gate_motion = GateMotion(self.collision, layout.walls["gate_open_seconds"])
        self.gate_message = ""
        self.minimap = MinimapPreview(layout)
        self.facing = (1, 0)
        self.position = list(layout.player_start)
        self.zoom = 1.0
        self.overview = False
        self.frame_status = ""

    def projection(self, size):
        width, height = size
        if self.overview:
            # 평면도는 배치 확인용이라 세로를 줄이지 않는다.
            map_width, map_height = self.layout.size_m
            margin = self.floor.margin_m
            scale_x = scale_y = min((width - OVERVIEW_MARGIN_PIXELS * 2) / (map_width + margin),
                                    (height - OVERVIEW_MARGIN_PIXELS * 2) / (map_height + margin))
            center = map_width / 2, map_height / 2
        else:
            scale_x = self.pixels_per_meter * self.zoom
            scale_y = scale_x * self.y_scale
            center = tuple(self.position)

        def project(point):
            return ((point[0] - center[0]) * scale_x + width / 2,
                    (point[1] - center[1]) * scale_y + height / 2)

        half = width / 2 / scale_x, height / 2 / scale_y
        return project, (center[0] - half[0], center[1] - half[1], center[0] + half[0], center[1] + half[1])

    def draw(self, size, font):
        project, visible = self.projection(size)
        self.floor.draw(project, visible, flat=self.overview)
        for name, color, radius, _ in MARKER_GROUPS:
            for point in getattr(self.layout, name):
                self.ring(project, point, radius, color)
        self.ring(project, self.layout.guard_drone, 6.0, "#C58BFF")
        self.ring(project, self.position, PLAYER_RADIUS_M, "#FFFFFF")
        if not self.overview:
            self.draw_walls_and_body(project, visible)
            self.minimap.draw(self.position, self.facing)
        if font is not None:
            self.draw_labels(size, font, project)

    def draw_walls_and_body(self, project, visible):
        scale = self.pixels_per_meter * self.zoom
        lift_pixels = scale * sqrt(1 - self.y_scale ** 2)
        foot_x, foot_y = project(self.position)
        half, tall = PLAYER_RADIUS_M * scale, PLAYER_HEIGHT_M * lift_pixels
        body = body_screen_rect((foot_x, foot_y), PLAYER_RADIUS_M, scale, tall)
        position = tuple(self.position)
        self.walls.draw(project, lift_pixels, visible, position_m=position, radius_m=PLAYER_RADIUS_M, front=False)
        p = self.pico
        p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_BLEND)
        rect = p.SDL_Rect(round(foot_x - half), round(foot_y - tall), round(half * 2), round(tall))
        p.SDL_SetRenderDrawColor(p.renderer, 214, 226, 240, 90)
        p.SDL_RenderFillRect(p.renderer, ct.byref(rect))
        p.SDL_SetRenderDrawColor(p.renderer, 255, 255, 255, 230)
        p.SDL_RenderDrawRect(p.renderer, ct.byref(rect))
        self.walls.draw(project, lift_pixels, visible, position_m=position, radius_m=PLAYER_RADIUS_M, front=True,
                        body=body)

    def move(self, direction, speed_mps, delta_seconds):
        length = hypot(*direction)
        if not length:
            return
        step = speed_mps * delta_seconds / length
        target = self.position[0] + direction[0] * step, self.position[1] + direction[1] * step
        self.position = list(self.collision.move(self.position, target, PLAYER_RADIUS_M))
        self.facing = direction

    def toggle_gate(self, index, *, instant=False):
        if not 0 <= index < len(self.layout.gates):
            return
        gate_id = self.layout.gates[index].gate_id
        opened = not self.gate_motion.is_opening(gate_id)
        if not self.gate_motion.command(gate_id, opened, position=self.position, radius=PLAYER_RADIUS_M,
                                        instant=instant):
            self.gate_message = f" | 게이트 {index + 1} 위에 있어 닫지 않음"
            return
        self.gate_message = f" | 게이트 {index + 1} {'열기' if opened else '닫기'}"
        self.refresh_gates()

    def update(self, delta_seconds):
        moved = self.gate_motion.update(delta_seconds, position=self.position, radius=PLAYER_RADIUS_M)
        if moved:
            self.refresh_gates()

    def refresh_gates(self):
        self.walls.set_openness(self.collision.openness)
        self.floor.set_openness(self.collision.openness)
        # 미니맵은 열리기 시작하면 문 선을 지운다.
        self.minimap.set_open_gates({gate.gate_id for gate in self.layout.gates
                                     if self.gate_motion.is_opening(gate.gate_id)})

    def ring(self, project, center, radius_m, color):
        """지면의 마름모 표식. 게임 이동 마커의 대체 표시다."""
        x, y = center
        corners = ((x - radius_m, y), (x, y - radius_m), (x + radius_m, y), (x, y + radius_m))
        batch = TriangleBatch(self.pico, [stroke(a, b, 0.7) for a, b in zip(corners, corners[1:] + corners[:1])],
                              rgba(color))
        self.floor.submit(None, batch, project, (x - radius_m * 2, y - radius_m * 2,
                                                  x + radius_m * 2, y + radius_m * 2))

    def draw_labels(self, size, font, project):
        width, height = size

        def text(position, value, color=(232, 236, 242)):
            x, y = position
            if -200 < x < width and 0 < y < height:
                font.draw(int(x), int(height - y), value, color)

        for zone in self.layout.zones:
            if zone.label:
                x, y = project(zone.label_at)
                text((x - len(zone.label) * 7, y), zone.label)
        for name, _, _, label in MARKER_GROUPS:
            for index, point in enumerate(getattr(self.layout, name), 1):
                x, y = project(point)
                text((x - 18, y - 14), f"{label} {index}")
        x, y = project(self.layout.guard_drone)
        text((x - 28, y - 14), "방어 드론")
        zone = self.layout.zone_at(self.position)
        mode = "평면도" if self.overview else f"게임 투영 x{self.zoom:.2f}"
        state = f"{mode} | 위치 {self.position[0]:.0f}, {self.position[1]:.0f}m | " \
                f"구역 {zone.surface_id if zone else '밖'}"
        text((16, height - 44), state + self.gate_message + self.frame_status)
        text((16, height - 16), "WASD 이동  Shift 가속  Space 부스트  1~5 게이트  Q/E 확대  Tab 평면도  Esc 종료")
        if self.floor.missing_textures:
            text((16, height - 72), f"텍스처 없음(단색 표시): {', '.join(self.floor.missing_textures)}", (255, 190, 90))

    def close(self):
        self.minimap.close()
        self.walls.close()
        self.floor.close()


def save_frame(pico, path, size):
    width, height = size
    pixels = (ct.c_ubyte * (width * height * 4))()
    if pico.SDL_RenderReadPixels(pico.renderer, None, pico.SDL_PIXELFORMAT_RGBA32, pixels, width * 4) != 0:
        raise RuntimeError("화면 읽기 실패")
    surface = pico.SDL_CreateRGBSurfaceWithFormatFrom(ct.cast(pixels, ct.c_void_p), width, height, 32, width * 4,
                                                      pico.SDL_PIXELFORMAT_RGBA32)
    if not surface:
        raise RuntimeError("출력 표면 생성 실패")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if pico.IMG_SavePNG(surface, str(path).encode("utf-8")) != 0:
            raise OSError(f"PNG 저장 실패: {path}")
    finally:
        pico.SDL_FreeSurface(surface)


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--demo", action="store_true", help="로컬 텍스처 없이 단색으로 표시")
    parser.add_argument("--map", type=Path, default=MAP_PATH)
    parser.add_argument("--render-driver", default=None)
    parser.add_argument("--overview", action="store_true")
    parser.add_argument("--position", type=float, nargs=2, metavar=("X_M", "Y_M"))
    parser.add_argument("--zoom", type=float, default=1.0)
    parser.add_argument("--open", type=int, nargs="*", default=[], metavar="번호", help="열린 상태로 시작할 게이트 1~5")
    parser.add_argument("--openness", type=float, nargs=2, action="append", default=[], metavar=("번호", "비율"),
                        help="캡처용: 게이트를 열림 비율 0~1에 둔다")
    parser.add_argument("--capture", type=Path, help="한 화면을 PNG로 저장하고 종료")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_arguments(argv)
    layout = load_layout(args.map)
    presentation = json.loads(PRESENTATION_PATH.read_text(encoding="utf-8"))["presentation"]
    driver = args.render_driver or default_game_render_driver()
    with PicoCanvas(*WINDOW_SIZE, "Ferrial Drive - 튜토리얼 맵", driver=driver, vsync=True) as canvas:
        import pico2d

        pico = canvas.pico
        font = pico2d.load_font(str(FONT_PATH), 18)
        preview = MapPreview(pico, layout, textured=not args.demo,
                             pixels_per_meter=presentation["pixels_per_meter"],
                             y_scale=presentation["projection_y_scale"])
        preview.overview, preview.zoom = args.overview, args.zoom
        if args.position:
            preview.position = list(args.position)
        for number in args.open:
            preview.toggle_gate(number - 1, instant=True)
        for number, ratio in args.openness:
            preview.collision.set_openness(layout.gates[int(number) - 1].gate_id, ratio)
        preview.walls.set_openness(preview.collision.openness)
        preview.floor.set_openness(preview.collision.openness)
        try:
            if args.capture:
                preview.draw(WINDOW_SIZE, font)
                save_frame(pico, args.capture, WINDOW_SIZE)
            else:
                run(canvas, pico2d, preview, font)
        finally:
            preview.close()
            del font
    return 0


def run(canvas, pico2d, preview, font):
    held = set()
    previous = perf_counter()
    intervals = []
    while True:
        for event in pico2d.get_events():
            if event.type == pico2d.SDL_QUIT or (event.type == pico2d.SDL_KEYDOWN and event.key == pico2d.SDLK_ESCAPE):
                return
            if event.type == pico2d.SDL_KEYDOWN:
                held.add(event.key)
                if event.key == pico2d.SDLK_TAB:
                    preview.overview = not preview.overview
                elif pico2d.SDLK_1 <= event.key <= pico2d.SDLK_5:
                    preview.toggle_gate(event.key - pico2d.SDLK_1)
            elif event.type == pico2d.SDL_KEYUP:
                held.discard(event.key)
        now = perf_counter()
        intervals.append(now - previous)
        delta_seconds, previous = min(now - previous, 0.05), now
        if sum(intervals) >= 1:
            preview.frame_status = (f" | {len(intervals) / sum(intervals):.0f}FPS"
                                    f" 최장 {max(intervals) * 1000:.1f}ms")
            intervals.clear()
        speed = FAST_SPEED_MPS if {pico2d.SDLK_LSHIFT, pico2d.SDLK_RSHIFT} & held else MOVE_SPEED_MPS
        if pico2d.SDLK_SPACE in held:
            speed = BOOST_SPEED_MPS
        direction = ((pico2d.SDLK_d in held) - (pico2d.SDLK_a in held),
                     (pico2d.SDLK_s in held) - (pico2d.SDLK_w in held))
        preview.move(direction, speed, delta_seconds)
        preview.update(delta_seconds)
        zoom_direction = (pico2d.SDLK_e in held) - (pico2d.SDLK_q in held)
        preview.zoom = min(2.0, max(0.25, preview.zoom * (1 + zoom_direction * delta_seconds)))
        preview.draw(WINDOW_SIZE, font)
        canvas.present()
        pico2d.delay(0.001)


if __name__ == "__main__":
    raise SystemExit(main())
