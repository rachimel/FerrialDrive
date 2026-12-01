"""W6 이전의 띠·리본·불꽃·충격파 그리기 방식(가로줄 채우기·선분 반복)을 고정해 둔 대조용 사본.

현행 CombatActionEffects와 같은 입력에서 정점·선분·화면을 비교하는 검사와 대조 이미지 스크립트만 쓴다.
게임 코드는 이 모듈을 import하지 않는다.
"""

from math import cos, pi, sin

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.rendering import combat_action_effects as fx
from ferrial_drive.rendering.sword_trail_geometry import ribbon_edges


class LegacyActionEffects(fx.CombatActionEffects):
    @classmethod
    def submit_bands(cls, renderer, bands):
        for start, end, width, color, opacity in bands:
            for first, second, third, tri_color, tri_opacity in cls.band_triangles(
                    start, end, width, color, opacity):
                renderer.filled_triangle(first, second, third, tri_color, tri_opacity)

    @staticmethod
    def draw_tonfa_ribbon(renderer, hand_at, phase, zoom, color):
        if not fx.RIBBON_START_PHASE < phase < fx.RIBBON_END_PHASE:
            return
        tail = max(fx.RIBBON_START_PHASE, phase - fx.RIBBON_TAIL_PHASE)
        steps = fx.RIBBON_STEPS
        points = [hand_at(tail + (phase - tail) * i / steps) for i in range(steps + 1)]
        if any(point is None for point in points) or (points[-1] - points[0]).length < fx.RIBBON_MIN_LENGTH * zoom:
            return
        opacity = min(1., (phase - fx.RIBBON_START_PHASE) / fx.RIBBON_FADE_IN_PHASE,
                      (fx.RIBBON_END_PHASE - phase) / fx.RIBBON_FADE_OUT_PHASE)
        widths = [fx.RIBBON_WIDTH * zoom * weight * (1 - fx.RIBBON_TIP_TAPER * weight ** 4)
                  for weight in (i / steps for i in range(steps + 1))]
        edges = ribbon_edges(points, widths)
        for index, ((a, b), (c, d)) in enumerate(zip(edges, edges[1:]), 1):
            alpha = opacity * index / steps
            renderer.filled_triangle((a.x, a.y), (b.x, b.y), (d.x, d.y), color, alpha * fx.RIBBON_FILL_ALPHA)
            renderer.filled_triangle((a.x, a.y), (d.x, d.y), (c.x, c.y), color, alpha * fx.RIBBON_FILL_ALPHA)
            renderer.line(b.x, b.y, d.x, d.y, color, alpha * fx.RIBBON_EDGE_ALPHA)

    @staticmethod
    def spark(renderer, x, y, radius, opacity, color):
        for dx, dy in fx.SPARK_AXES:
            renderer.line(x - dx * radius, y - dy * radius, x + dx * radius, y + dy * radius, color, opacity)
        renderer.circle(x, y, max(1, radius * fx.SPARK_CORE_RATIO), fx.SPARK_CORE_COLOR, opacity)

    @staticmethod
    def draw_counter_wave(renderer, camera, effect, phase):
        reach = 1 - (1 - min(1., phase / fx.WAVE_TRAVEL_PHASE)) ** 3
        opacity = 1 - phase
        along = effect.end - effect.origin
        front = effect.origin + along * reach
        side = effect.edge[0]
        forward = along.normalized(Vec2(1, 0)) * (side.length * fx.WAVE_BULGE_RATIO)
        arc = [front + side * cos(angle) + forward * sin(angle)
               for angle in ((step / fx.WAVE_ARC_SEGMENTS) * pi for step in range(fx.WAVE_ARC_SEGMENTS + 1))]
        outline = [effect.origin + side, *arc, effect.origin - side]
        points = [Vec2(*camera.world_to_screen((point.x, point.y))) for point in outline]
        for index, (a, b) in enumerate(zip(points, points[1:])):
            front_edge = 0 < index < len(points) - 2
            half = fx.WAVE_FRONT_HALF_WIDTH_PIXELS
            for offset in range(-half, half + 1) if front_edge else (0,):
                renderer.line(a.x + offset, a.y, b.x + offset, b.y, fx.WAVE_COLOR,
                              opacity * ((1 - abs(offset) / (half + 1)) if front_edge else fx.WAVE_SIDE_ALPHA))
