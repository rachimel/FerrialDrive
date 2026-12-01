"""고정 맵을 이동·전투 실행부에 연결한다. 바닥·벽·자동문·이동 충돌·미니맵을 한 곳에서 소유한다.

생성만으로는 GPU 자원을 만들지 않는다. 실행부가 창을 연 뒤 `open`, 종료할 때 `close`를 호출한다.
카메라와 투영은 `world_to_screen`·`screen_to_world`·`project`·`unproject`를 가진 객체를 받는다.
"""

from contextlib import ExitStack
from ctypes import byref, c_int, c_ubyte
from math import sqrt
from pathlib import Path

from .collision import MapCollision
from .gates import GateMotion
from .layout import load_layout
from .minimap import MinimapFit, map_walls
from .objectives import load_objectives
from .wall_mesh import body_screen_rect

# 앞쪽 벽·문이 기체를 가리는지 판정하는 몸체 높이(m). 외곽 표시 영역은 여백이 커서 쓰지 않는다.
BODY_HEIGHT_M = 9.0


class CombatStage:
    def __init__(self, path, *, player_radius_m, textured=True):
        self.layout = load_layout(path)
        self.radius_m = player_radius_m
        self.textured = textured
        self.collision = MapCollision(self.layout)
        self.gate_motion = GateMotion(self.collision, self.layout.walls["gate_open_seconds"])
        self.pico = self.renderer = self.projection = self.controller = None
        self.floor = self.walls = None
        self.minimap_fit = None
        # 맵 옆의 `<맵 이름>_objectives.json`이 있으면 순차 목표를 표시한다.
        objectives = Path(path).with_name(f"{Path(path).stem}_objectives.json")
        self.objectives = load_objectives(objectives, path) if objectives.is_file() else None
        self.hud = None
        self._start = self.layout.player_start
        # 실행부의 바닥 자리를 대신하므로 지면색 표본이 있음을 알린다.
        self.colors = True

    @property
    def player_start(self):
        return self._start

    def begin_encounter(self, name):
        """맵 JSON `encounters`의 배치로 시작점을 바꾸고 배치를 반환한다.

        교전 배치는 훈련 목표 순서의 중간에서 시작하므로 목표 패널은 표시하지 않는다.
        """
        placement = self.layout.encounters.get(name)
        if placement is None:
            raise ValueError(f"맵에 교전 배치가 없다: {name}")
        self._start = placement.player_start
        self.objectives = None
        return placement

    def constrain(self, position_m, target_m):
        """이동 조작기의 위치 제한. 벽과 문짝을 따라 미끄러진 위치를 반환한다."""
        return self.collision.move(position_m, target_m, self.radius_m)

    def check_projection(self, projection):
        border = self.layout.border
        if (abs(projection.pixels_per_meter - border["pixels_per_meter"]) > 1e-9
                or abs(projection.y_scale - border["y_scale"]) > 1e-9):
            raise ValueError("맵 테두리의 투영값이 게임 표시 설정과 다르다.")

    def open(self, renderer, projection, controller):
        from .floor_view import MapFloorView
        from .wall_view import WallView

        self.check_projection(projection)
        self.renderer, self.projection, self.controller = renderer, projection, controller
        self.pico = renderer.pico
        self.floor = MapFloorView(self.pico, self.layout, textured=self.textured)
        try:
            self.walls = WallView(self.pico, self.layout, textured=self.textured)
        except BaseException:
            self.floor.close()
            self.floor = None
            raise
        self.walls.set_openness(self.collision.openness)
        self.floor.set_openness(self.collision.openness)

    def bind_minimap(self, hud):
        """HUD 미니맵을 맵의 배율로 키우고 외곽선과 위치 환산을 맵 전체 기준으로 바꾼다."""
        self.hud = hud
        x, y, width, height = hud.view.layout["minimap"]
        # 같은 HUD에 다시 연결해도 배율이 누적되지 않게 원래 크기를 보관한다.
        base = getattr(hud, "minimap_base_size", None) or (width, height)
        hud.minimap_base_size = base
        width, height = (value * self.layout.minimap_scale for value in base)
        hud.view.layout["minimap"] = [x, y, width, height]
        self.minimap_fit = MinimapFit(self.layout.size_m, (width, height))
        hud.map_fit = self.minimap_fit
        if self.objectives is not None:
            hud.combat_overlay = self.draw_objective
        self._refresh_minimap()

    def draw_objective(self, view, opacity):
        """HUD가 교전 화면을 그린 뒤 호출한다."""
        from ferrial_drive.ui.objective_panel import draw_objective_panel

        current = self.objectives.current
        if current is None:
            draw_objective_panel(view, self.objectives.completed_text, None, opacity)
        else:
            draw_objective_panel(view, current.text, current.distance_m(self.controller.position_m), opacity)

    def _refresh_minimap(self):
        if self.hud is None:
            return
        opened = {gate.gate_id for gate in self.layout.gates if self.gate_motion.is_opening(gate.gate_id)}
        self.hud.config.data["v2"]["map_walls"] = map_walls(self.layout, self.minimap_fit, open_gates=opened)

    def toggle_gate(self, index):
        """`index`번째 게이트의 열기·닫기를 시작한다. 문 위에서는 닫지 않는다."""
        if not 0 <= index < len(self.layout.gates):
            return False
        gate_id = self.layout.gates[index].gate_id
        accepted = self.gate_motion.command(gate_id, not self.gate_motion.is_opening(gate_id),
                                            position=self.controller.position_m, radius=self.radius_m)
        if accepted:
            self._refresh_gates()
        return accepted

    def open_gate(self, gate_id, *, instant=False):
        """진행 이벤트가 문을 연다. 이미 열렸거나 열리는 중이면 그대로 둔다. `instant`면 연출 없이 연다."""
        if self.gate_motion.is_opening(gate_id) and not instant:
            return
        if self.gate_motion.command(gate_id, True, position=self.controller.position_m, radius=self.radius_m,
                                    instant=instant):
            self._refresh_gates()

    def close_gate(self, gate_id):
        """진행 이벤트가 문을 닫는다. 문 자리에 기체가 있으면 닫지 않고 False를 반환한다."""
        if not self.gate_motion.is_opening(gate_id):
            return True
        accepted = self.gate_motion.command(gate_id, False, position=self.controller.position_m,
                                            radius=self.radius_m)
        if accepted:
            self._refresh_gates()
        return accepted

    def reset(self):
        """모든 게이트를 닫는다. 위치 초기화는 이동 조작기가 한다."""
        for gate in self.layout.gates:
            self.gate_motion.command(gate.gate_id, False, position=self.player_start, radius=self.radius_m,
                                     instant=True)
        if self.objectives is not None:
            self.objectives.reset()
        self._refresh_gates()

    def update(self, delta_seconds):
        if self.objectives is not None:
            self.objectives.update(self.controller.position_m)
        if self.gate_motion.update(delta_seconds, position=self.controller.position_m, radius=self.radius_m):
            self._refresh_gates()

    def _refresh_gates(self):
        if self.walls is not None:
            self.walls.set_openness(self.collision.openness)
            self.floor.set_openness(self.collision.openness)
        self._refresh_minimap()

    def _view(self, camera):
        """카메라의 아핀 변환을 한 번만 구한다. 정점마다 카메라 함수를 부르지 않는다."""
        origin_x, origin_y = camera.world_to_screen(self.projection.project((0.0, 0.0)))
        unit_x, unit_y = camera.world_to_screen(self.projection.project((1.0, 1.0)))
        scale_x, scale_y = unit_x - origin_x, unit_y - origin_y

        def project(point):
            return origin_x + point[0] * scale_x, origin_y + point[1] * scale_y

        return project, scale_x, scale_y, origin_x, origin_y

    def _visible(self, view, window_size):
        _, scale_x, scale_y, origin_x, origin_y = view
        width, height = window_size
        return -origin_x / scale_x, -origin_y / scale_y, (width - origin_x) / scale_x, (height - origin_y) / scale_y

    def _lift_pixels(self, scale_x):
        return scale_x * sqrt(1 - self.projection.y_scale ** 2)

    def _submit(self, draw):
        """대기 중인 배치를 먼저 보내고, 직접 제출이 바꾸는 그리기 상태를 되돌린다."""
        flush = getattr(self.renderer, "flush_batch", None)
        if flush is not None:
            flush()
        p = self.pico
        color = [c_ubyte() for _ in range(4)]
        blend = c_int()
        p.SDL_GetRenderDrawColor(p.renderer, *map(byref, color))
        p.SDL_GetRenderDrawBlendMode(p.renderer, byref(blend))
        try:
            draw()
        finally:
            p.SDL_SetRenderDrawColor(p.renderer, *(value.value for value in color))
            p.SDL_SetRenderDrawBlendMode(p.renderer, blend.value)

    def draw(self, camera, window_size, map_size_m=None, *, grid=False):
        """바닥과 플레이어 뒤의 벽·문. 훈련장 바닥과 같은 호출 형태이며 눈금은 그리지 않는다."""
        view = self._view(camera)
        visible = self._visible(view, window_size)
        position = self.controller.position_m

        def submit():
            self.floor.draw(view[0], visible)
            self.walls.draw(view[0], self._lift_pixels(view[1]), visible, position_m=position,
                            radius_m=self.radius_m, front=False)

        self._submit(submit)

    def draw_front(self, camera, window_size):
        """플레이어보다 앞의 벽·문. 기체를 가리는 면은 반투명하게 그린다."""
        view = self._view(camera)
        visible = self._visible(view, window_size)
        position = self.controller.position_m
        lift = self._lift_pixels(view[1])
        body = body_screen_rect(view[0](position), self.radius_m, view[1], BODY_HEIGHT_M * lift)
        self._submit(lambda: self.walls.draw(view[0], lift, visible, position_m=position, radius_m=self.radius_m,
                                             front=True, body=body))

    def color_at(self, point_pixels, *, blend):
        """바닥 효과가 쓰는 지면색. 발생 지점 구역의 대표색을 흰색과 섞는다."""
        if not 0 <= blend <= 1:
            raise ValueError("바닥 색 합성 비율은 0~1이어야 한다.")
        zone = self.layout.zone_at(self.projection.unproject(point_pixels))
        color = self.layout.materials[zone.material].fallback_color if zone else self.layout.background_color
        channels = (int(color[index:index + 2], 16) for index in (1, 3, 5))
        return "#" + "".join(f"{round(255 * (1 - blend) + value * blend):02X}" for value in channels)

    def close(self):
        with ExitStack() as cleanup:
            for resource in (self.floor, self.walls):
                if resource is not None:
                    cleanup.callback(resource.close)
            self.floor = self.walls = self.hud = None
