"""샷건·톤파·필살기·카운터의 독립적인 월드 이펙트."""

from dataclasses import dataclass
from math import atan2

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
                 "counter": .25, "break": .36, "missile_launch": .15}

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
                radius = (12 + 37 * phase) * zoom
                renderer.circle(start.x, start.y, radius, "#FFCA65", opacity)
                self.spark(renderer, start.x, start.y, radius * .8, opacity, "#FFF3B0")
            elif effect.kind == "break":
                radius = (16 + 62 * phase) * zoom
                renderer.circle(start.x, start.y, radius, effect.color, opacity)
                self.spark(renderer, start.x, start.y, radius * .5, opacity * opacity, effect.color)
            elif effect.kind == "missile_launch":
                self.spark(renderer, start.x, start.y, (7 + 7 * phase) * zoom, opacity, "#FFD391")
