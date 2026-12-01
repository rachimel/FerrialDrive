"""샷건·톤파·필살기·카운터의 독립적인 월드 이펙트."""

from dataclasses import dataclass
from math import atan2, cos, degrees, pi, sin, tau

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.ground_effects import GroundParticle
from .sword_trail_geometry import ribbon_edges


MISSILE_SMOKE_LIFETIME_SECONDS = .58
MISSILE_BLAST_LIFETIME_SECONDS = .54


@dataclass
class MissileTrailPoint:
    position: Vec2
    distance_pixels: float
    age_seconds: float = 0

    def next_point(self, position, age_seconds):
        return MissileTrailPoint(position, self.distance_pixels + (position - self.position).length, age_seconds)


@dataclass
class MissileBlast:
    position: Vec2
    radius_pixels: float
    age_seconds: float = 0


@dataclass
class ActionEffect:
    kind: str
    origin: Vec2
    end: Vec2
    duration_seconds: float
    elapsed_seconds: float = 0
    edge: tuple[Vec2, ...] = ()
    color: str = "#FFFFFF"


class CombatActionEffects:
    DURATIONS = {"shotgun": .14, "tonfa": .18, "rail_ultimate": .36,
                 "counter": .45, "counter_wave": .42, "landing_dust": .5, "landing_dust_small": .4,
                 "finisher_sweep": .45, "debris": .7, "break": .36, "missile_launch": .15}

    def __init__(self):
        self.effects = []
        self.missile_trails = {}
        self.missile_blasts = []

    def reset(self):
        self.effects.clear()
        self.missile_trails.clear()
        self.missile_blasts.clear()

    def emit(self, kind, origin, end=None):
        self.effects.append(ActionEffect(kind, origin, origin if end is None else end, self.DURATIONS[kind]))

    def emit_tonfa(self, ground_origin, edge, color):
        self.effects.append(ActionEffect("tonfa", ground_origin, ground_origin, self.DURATIONS["tonfa"],
                                         edge=edge, color=color))

    def emit_counter_wave(self, origin, end, side):
        """범위 카운터의 충격파. side는 캡슐 반경만큼 옆으로 간 화면 벡터다."""
        self.effects.append(ActionEffect("counter_wave", origin, end, self.DURATIONS["counter_wave"], edge=(side,)))

    def emit_finisher_sweep(self, ground, radius_x, radius_y):
        """결정타가 바닥을 따라 휩쓰는 고리. 반지름은 화면 축별 월드 픽셀이다."""
        self.effects.append(ActionEffect("finisher_sweep", ground, ground, self.DURATIONS["finisher_sweep"],
                                         edge=(Vec2(radius_x, radius_y),)))

    def emit_break(self, origin, color):
        self.effects.append(ActionEffect("break", origin, origin, self.DURATIONS["break"], color=color))

    def emit_missile_smoke(self, trail_id, nozzle, axis, age_seconds=0, *, flight_seconds):
        position = self.missile_smoke_tail(nozzle, axis, flight_seconds)
        points = self.missile_trails.setdefault(trail_id, [])
        point = points[-1].next_point(position, age_seconds) if points else MissileTrailPoint(position, 0, age_seconds)
        points.append(point)

    def emit_missile_blast(self, position, radius_pixels, age_seconds):
        self.missile_blasts.append(MissileBlast(position, radius_pixels, age_seconds))

    @staticmethod
    def missile_flame_length(flight_seconds):
        return 54 - 18 * min(1., flight_seconds / .15)

    @classmethod
    def missile_smoke_tail(cls, nozzle, axis, flight_seconds):
        return nozzle - axis * (cls.missile_flame_length(flight_seconds) * .85)

    @classmethod
    def missile_flame(cls, nozzle, axis, flight_seconds):
        length = cls.missile_flame_length(flight_seconds)
        angle = atan2(axis.y, axis.x)
        for scale, width, color in ((1., 22, "#FF792E"), (.64, 10, "#FFF0B8")):
            plume_length = length * scale
            center = nozzle - axis * (plume_length * .44)
            yield GroundParticle("missile_flame", (center.x, center.y), (0, 0), (plume_length, width),
                                 angle, 1, 0, color, growth=0)

    @staticmethod
    def draw_tonfa_ribbon(renderer, hand_at, phase, zoom, color):
        if not .22 < phase < .78:
            return
        tail = max(.22, phase - .29)
        steps = 8
        points = [hand_at(tail + (phase - tail) * i / steps) for i in range(steps + 1)]
        if any(point is None for point in points) or (points[-1] - points[0]).length < 2 * zoom:
            return
        opacity = min(1., (phase - .22) / .12, (.78 - phase) / .24)
        widths = [5 * zoom * weight * (1 - .55 * weight ** 4)
                  for weight in (i / steps for i in range(steps + 1))]
        edges = ribbon_edges(points, widths)
        for index, ((a, b), (c, d)) in enumerate(zip(edges, edges[1:]), 1):
            alpha = opacity * index / steps
            renderer.filled_triangle((a.x, a.y), (b.x, b.y), (d.x, d.y), color, alpha * .72)
            renderer.filled_triangle((a.x, a.y), (d.x, d.y), (c.x, c.y), color, alpha * .72)
            renderer.line(b.x, b.y, d.x, d.y, color, alpha * .88)

    def update(self, seconds):
        for effect in self.effects:
            effect.elapsed_seconds += seconds
        self.effects[:] = [effect for effect in self.effects if effect.elapsed_seconds < effect.duration_seconds]
        for trail_id, points in tuple(self.missile_trails.items()):
            for point in points:
                point.age_seconds += seconds
            points[:] = [point for point in points if point.age_seconds < MISSILE_SMOKE_LIFETIME_SECONDS]
            if not points:
                del self.missile_trails[trail_id]
        for blast in self.missile_blasts:
            blast.age_seconds += seconds
        self.missile_blasts[:] = [blast for blast in self.missile_blasts
                                  if blast.age_seconds < MISSILE_BLAST_LIFETIME_SECONDS]

    @staticmethod
    def band(renderer, start, end, width, color, opacity):
        axis = (end - start).normalized(Vec2(1, 0))
        side = Vec2(-axis.y, axis.x) * width
        a, b, c, d = start + side, end + side, end - side, start - side
        renderer.filled_triangle((a.x, a.y), (b.x, b.y), (c.x, c.y), color, opacity)
        renderer.filled_triangle((a.x, a.y), (c.x, c.y), (d.x, d.y), color, opacity)

    @classmethod
    def draw_counter(cls, renderer, center, axis, phase, zoom):
        """칼이 맞부딪친 선, 사방으로 뻗는 섬광, 두 겹의 충격 고리."""
        opacity = 1 - phase
        fast = 1 - opacity ** 4
        side = Vec2(-axis.y, axis.x)
        blade = (side + axis * .45).normalized(Vec2(0, 1))
        length = (150 + 150 * fast) * zoom
        heading = degrees(atan2(blade.y, blade.x))
        for width, color, strength in ((15, "#FF8A2A", .55), (7, "#FFD36A", .85), (2.4, "#FFFFFF", 1)):
            thickness = max(.6, width * zoom * opacity ** 2)
            renderer.effect_shape("streak", center.x, center.y, 2 * length, 2 * thickness, color,
                                  opacity * strength, heading)
        # 길이와 각도를 어긋나게 둔 파편 광선은 뒤로 날아가며 짧아진다.
        for index in range(14):
            angle = index * 2.39996
            ray = Vec2(cos(angle), sin(angle))
            inner = (18 + 150 * fast * (.55 + .45 * (index * 7 % 5) / 4)) * zoom
            reach = (28 + 60 * (index * 3 % 7) / 6) * zoom * opacity
            middle = center + ray * (inner + reach / 2)
            renderer.effect_shape("streak", middle.x, middle.y, reach, 5.2 * zoom * opacity, "#FFE7A3",
                                  opacity, degrees(angle))
        for scale, color, strength in ((1., "#FFFFFF", .9), (.68, "#FFB347", .8)):
            radius = (20 + 130 * fast) * zoom * scale
            renderer.effect_shape("ring", center.x, center.y, 2 * radius, 2 * radius, color,
                                  opacity ** 2 * strength)
        cls.spark(renderer, center.x, center.y, (70 * opacity ** 2 + 12) * zoom, opacity, "#FFF3B0")

    @staticmethod
    def draw_counter_wave(renderer, camera, effect, phase):
        """캡슐 범위를 따라 앞으로 밀려가는 충격파 앞면과 양쪽 경계."""
        reach = 1 - (1 - min(1., phase / .6)) ** 3
        opacity = 1 - phase
        along = effect.end - effect.origin
        front = effect.origin + along * reach
        side = effect.edge[0]
        forward = along.normalized(Vec2(1, 0)) * (side.length * .55)
        arc = [front + side * cos(angle) + forward * sin(angle)
               for angle in ((step / 12) * pi for step in range(13))]
        outline = [effect.origin + side, *arc, effect.origin - side]
        points = [Vec2(*camera.world_to_screen((point.x, point.y))) for point in outline]
        for index, (a, b) in enumerate(zip(points, points[1:])):
            front_edge = 0 < index < len(points) - 2
            for offset in range(-3, 4) if front_edge else (0,):
                renderer.line(a.x + offset, a.y, b.x + offset, b.y, "#FFD27A",
                              opacity * ((1 - abs(offset) / 4) if front_edge else .45))

    @staticmethod
    def draw_landing_dust(renderer, ground, phase, zoom, puffs):
        """착지한 자리에서 바닥을 따라 퍼지는 먼지."""
        spread = 1 - (1 - phase) ** 3
        opacity = (1 - phase) ** 1.5
        for index in range(puffs):
            angle = index * 2.39996
            distance = (24 + 70 * spread * (.6 + .4 * (index * 5 % 4) / 3)) * zoom
            x = ground.x + cos(angle) * distance
            y = ground.y + sin(angle) * distance * .42 - 16 * spread * zoom * (index % 3) / 2
            radius = (9 + 13 * spread) * zoom
            renderer.effect_shape("disc", x, y, 2 * radius, 2 * radius, "#BFA88A", opacity * .34)

    @staticmethod
    def draw_finisher_sweep(renderer, center, radius, phase, zoom):
        """주 대상에서 휩쓰는 범위까지 퍼지는 바닥 고리와 바깥으로 긋는 베임선."""
        spread = 1 - (1 - phase) ** 4
        opacity = (1 - phase) ** 1.4
        width, height = radius.x * zoom * spread, radius.y * zoom * spread
        # 범위만 읽히게 옅게 그려 두 기체의 자세를 가리지 않는다.
        for scale, color, strength in ((1., "#FFFFFF", .6), (.9, "#FFB347", .5), (.74, "#FF6A2A", .32)):
            renderer.effect_shape("ring", center.x, center.y, 2 * width * scale, 2 * height * scale, color,
                                  opacity * strength)
        for index in range(12):
            angle = index * tau / 12 + .13
            x, y = center.x + cos(angle) * width * .82, center.y + sin(angle) * height * .82
            heading = degrees(atan2(sin(angle) * height, cos(angle) * width))
            renderer.effect_shape("streak", x, y, (60 + 40 * (index % 3)) * zoom * (1 - phase * .5),
                                  7 * zoom * opacity, "#FFE7A3", opacity, heading)

    @staticmethod
    def draw_debris(renderer, origin, elapsed_seconds, phase, zoom):
        """부서져 튀는 장갑 조각. 위로 던져진 뒤 떨어지며 방향과 속도는 번호로 정한다."""
        opacity = min(1., (1 - phase) * 2.5)
        for index in range(14):
            angle = index * 2.39996
            speed = 150 + 210 * (index * 7 % 5) / 4
            vx, vy = cos(angle) * speed, sin(angle) * speed * .55 - 240
            x = origin.x + vx * elapsed_seconds * zoom
            y = origin.y + (vy * elapsed_seconds + 620 * elapsed_seconds ** 2) * zoom
            heading = degrees(atan2(vy + 1240 * elapsed_seconds, vx)) + index * 37
            length = (13 + 13 * (index % 3)) * zoom
            color = "#FF9A3C" if index % 4 == 0 else "#2A2E33"
            renderer.effect_shape("streak", x, y, length, length * .55, color, opacity, heading)

    @staticmethod
    def spark(renderer, x, y, radius, opacity, color):
        for dx, dy in ((1, 0), (0, .78), (.42, .42), (.42, -.42)):
            renderer.line(x - dx * radius, y - dy * radius, x + dx * radius, y + dy * radius, color, opacity)
        renderer.circle(x, y, max(1, radius * .14), "#FFFFFF", opacity)

    def draw(self, renderer, camera):
        zoom = camera.zoom
        for effect in self.effects:
            phase = effect.elapsed_seconds / effect.duration_seconds
            opacity = 1 - phase
            start, end = (Vec2(*camera.world_to_screen((p.x, p.y))) for p in (effect.origin, effect.end))
            axis = (end - start).normalized(Vec2(1, 0))
            if effect.kind == "shotgun":
                side = Vec2(-axis.y, axis.x)
                for index in (-2, -1, 0, 1, 2):
                    tip = start + (axis + side * (.23 * index)) * ((34 + phase * 35) * zoom)
                    color = "#FFF3BD" if abs(index) < 2 else "#FF8848"
                    self.band(renderer, start, tip, max(1, (3 - abs(index)) * zoom * opacity), color, opacity)
                self.spark(renderer, start.x, start.y, 12 * zoom, opacity, "#FFD88A")
            elif effect.kind == "tonfa":
                edge = [Vec2(*camera.world_to_screen((p.x, p.y))) for p in effect.edge]
                outline = (end, *edge, end)
                for a, b in zip(outline, outline[1:]):
                    renderer.line(a.x, a.y, b.x, b.y, effect.color, opacity * .54)
            elif effect.kind == "rail_ultimate":
                width = (4 + 11 * opacity) * zoom
                self.band(renderer, start, end, width * 2, "#6859F5", opacity * .38)
                self.band(renderer, start, end, width, "#85D9FF", opacity * .78)
                self.band(renderer, start, end, width * .23, "#F7FFFF", opacity)
                self.spark(renderer, start.x, start.y, width * 2, opacity, "#B8C2FF")
            elif effect.kind == "counter":
                self.draw_counter(renderer, start, axis, phase, zoom)
            elif effect.kind == "counter_wave":
                self.draw_counter_wave(renderer, camera, effect, phase)
            elif effect.kind in ("landing_dust", "landing_dust_small"):
                self.draw_landing_dust(renderer, start, phase, zoom, 11 if effect.kind == "landing_dust" else 5)
            elif effect.kind == "finisher_sweep":
                self.draw_finisher_sweep(renderer, start, effect.edge[0], phase, zoom)
            elif effect.kind == "debris":
                self.draw_debris(renderer, start, effect.elapsed_seconds, phase, zoom)
            elif effect.kind == "break":
                radius = (16 + 62 * phase) * zoom
                renderer.effect_shape("ring", start.x, start.y, 2 * radius, 2 * radius, effect.color, opacity)
                self.spark(renderer, start.x, start.y, radius * .5, opacity * opacity, effect.color)
            elif effect.kind == "missile_launch":
                self.spark(renderer, start.x, start.y, (7 + 7 * phase) * zoom, opacity, "#FFD391")
