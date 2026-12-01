"""샷건·톤파·필살기·카운터의 독립적인 월드 이펙트."""

from dataclasses import dataclass
from math import atan2, cos, degrees, pi, sin, tau

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.ground_effects import GroundParticle
from .sword_trail_geometry import ribbon_edges


MISSILE_SMOKE_LIFETIME_SECONDS = .58
MISSILE_BLAST_LIFETIME_SECONDS = .54

# 아래 표현 값의 길이·폭·속도는 확대 전 픽셀, 시간은 초, 각도는 라디안, 알파는 0~1이다.
# phase는 효과 수명 대비 진행 비율(0~1)이다.

# 연속 번호의 각도를 겹치지 않게 흩는 황금각 근사
SCATTER_ANGLE = 2.39996

# 미사일 분사 화염. 길이는 발사 직후부터 줄어든다. 층은 (길이 비율, 폭, 색)
FLAME_START_LENGTH, FLAME_SHRINK_LENGTH = 54, 18
FLAME_SHRINK_SECONDS = .15
FLAME_CENTER_RATIO = .44
FLAME_SMOKE_START_RATIO = .85
FLAME_LAYERS = ((1., 22, "#FF792E"), (.64, 10, "#FFF0B8"))

# 톤파 휘두름 리본. 표시 구간과 길이는 phase 단위다.
RIBBON_START_PHASE, RIBBON_END_PHASE = .22, .78
RIBBON_TAIL_PHASE = .29
RIBBON_FADE_IN_PHASE, RIBBON_FADE_OUT_PHASE = .12, .24
RIBBON_STEPS = 8
RIBBON_MIN_LENGTH = 2
RIBBON_WIDTH = 5
RIBBON_TIP_TAPER = .55
RIBBON_FILL_ALPHA, RIBBON_EDGE_ALPHA = .72, .88
TONFA_RANGE_ALPHA = .54                 # 바닥의 타격 범위 윤곽

# 카운터: 맞부딪친 선. 층은 (두께, 색, 알파)
COUNTER_BLADE_TILT = .45
COUNTER_LINE_LENGTH, COUNTER_LINE_GROWTH = 150, 150
COUNTER_LINE_MIN_THICKNESS = .6
COUNTER_LINE_LAYERS = ((15, "#FF8A2A", .55), (7, "#FFD36A", .85), (2.4, "#FFFFFF", 1))
# 카운터: 파편 광선. 시작 거리의 흩어짐은 (최소 비율, 변화 비율)
COUNTER_RAYS = 14
COUNTER_RAY_START, COUNTER_RAY_TRAVEL = 18, 150
COUNTER_RAY_TRAVEL_MIN, COUNTER_RAY_TRAVEL_SPREAD = .55, .45
COUNTER_RAY_LENGTH, COUNTER_RAY_LENGTH_SPREAD = 28, 60
COUNTER_RAY_WIDTH = 5.2
COUNTER_RAY_COLOR = "#FFE7A3"
# 카운터: 충격 고리 (크기 비율, 색, 알파)와 중심 불꽃
COUNTER_RING_RADIUS, COUNTER_RING_GROWTH = 20, 130
COUNTER_RINGS = ((1., "#FFFFFF", .9), (.68, "#FFB347", .8))
COUNTER_SPARK_RADIUS, COUNTER_SPARK_MIN_RADIUS = 70, 12
COUNTER_SPARK_COLOR = "#FFF3B0"

# 범위 카운터 충격파
WAVE_TRAVEL_PHASE = .6                  # 이 시점에 앞면이 끝까지 간다.
WAVE_BULGE_RATIO = .55
WAVE_ARC_SEGMENTS = 12
WAVE_FRONT_HALF_WIDTH_PIXELS = 3        # 화면 픽셀
WAVE_SIDE_ALPHA = .45
WAVE_COLOR = "#FFD27A"

# 착지 먼지. 거리의 흩어짐은 (최소 비율, 변화 비율)
LANDING_PUFFS, LANDING_SMALL_PUFFS = 11, 5
DUST_START_DISTANCE, DUST_TRAVEL = 24, 70
DUST_TRAVEL_MIN, DUST_TRAVEL_SPREAD = .6, .4
DUST_GROUND_RATIO = .42                 # 바닥에 눕힌 세로 비율
DUST_RISE = 16
DUST_RADIUS, DUST_GROWTH = 9, 13
DUST_FADE_POWER = 1.5
DUST_COLOR, DUST_ALPHA = "#BFA88A", .34

# 피니셔 휩쓸기. 고리는 (크기 비율, 색, 알파)
SWEEP_FADE_POWER = 1.4
SWEEP_RINGS = ((1., "#FFFFFF", .6), (.9, "#FFB347", .5), (.74, "#FF6A2A", .32))
SWEEP_SLASHES = 12
SWEEP_SLASH_ANGLE_OFFSET = .13
SWEEP_SLASH_RADIUS_RATIO = .82
SWEEP_SLASH_LENGTH, SWEEP_SLASH_LENGTH_STEP = 60, 40
SWEEP_SLASH_SHRINK = .5
SWEEP_SLASH_WIDTH = 7
SWEEP_SLASH_COLOR = "#FFE7A3"

# 장갑 파편. 속도는 픽셀/초, 중력은 픽셀/초²의 절반값(위치 식의 t² 계수)
DEBRIS_PIECES = 14
DEBRIS_FADE_RATE = 2.5
DEBRIS_SPEED, DEBRIS_SPEED_SPREAD = 150, 210
DEBRIS_VERTICAL_RATIO = .55
DEBRIS_LIFT_SPEED = 240
DEBRIS_HALF_GRAVITY = 620
DEBRIS_HEADING_STEP_DEGREES = 37
DEBRIS_LENGTH, DEBRIS_LENGTH_STEP = 13, 13
DEBRIS_WIDTH_RATIO = .55
DEBRIS_HOT_EVERY = 4
DEBRIS_HOT_COLOR, DEBRIS_COLOR = "#FF9A3C", "#2A2E33"

# 공용 불꽃: 선의 방향(반지름 비율)과 중심 점
SPARK_AXES = ((1, 0), (0, .78), (.42, .42), (.42, -.42))
SPARK_CORE_RATIO = .14
SPARK_CORE_COLOR = "#FFFFFF"

# 샷건 총구 섬광
SHOTGUN_FLASH_RAYS = (-2, -1, 0, 1, 2)
SHOTGUN_RAY_SPREAD = .23
SHOTGUN_RAY_LENGTH, SHOTGUN_RAY_GROWTH = 34, 35
SHOTGUN_RAY_WIDTH = 3                   # 가장 바깥에서 한 칸마다 1씩 줄어든다.
SHOTGUN_INNER_COLOR, SHOTGUN_OUTER_COLOR = "#FFF3BD", "#FF8848"
SHOTGUN_SPARK_RADIUS, SHOTGUN_SPARK_COLOR = 12, "#FFD88A"

# 레일 필살기 빔. 층은 (폭 비율, 색, 알파)
RAIL_MIN_WIDTH, RAIL_FADING_WIDTH = 4, 11
RAIL_BANDS = ((2, "#6859F5", .38), (1, "#85D9FF", .78), (.23, "#F7FFFF", 1))
RAIL_SPARK_SCALE, RAIL_SPARK_COLOR = 2, "#B8C2FF"

# Break 고리와 미사일 발사 불꽃
BREAK_RADIUS, BREAK_GROWTH = 16, 62
BREAK_SPARK_RATIO = .5
LAUNCH_SPARK_RADIUS, LAUNCH_SPARK_GROWTH = 7, 7
LAUNCH_SPARK_COLOR = "#FFD391"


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
        return FLAME_START_LENGTH - FLAME_SHRINK_LENGTH * min(1., flight_seconds / FLAME_SHRINK_SECONDS)

    @classmethod
    def missile_smoke_tail(cls, nozzle, axis, flight_seconds):
        return nozzle - axis * (cls.missile_flame_length(flight_seconds) * FLAME_SMOKE_START_RATIO)

    @classmethod
    def missile_flame(cls, nozzle, axis, flight_seconds):
        length = cls.missile_flame_length(flight_seconds)
        angle = atan2(axis.y, axis.x)
        for scale, width, color in FLAME_LAYERS:
            plume_length = length * scale
            center = nozzle - axis * (plume_length * FLAME_CENTER_RATIO)
            yield GroundParticle("missile_flame", (center.x, center.y), (0, 0), (plume_length, width),
                                 angle, 1, 0, color, growth=0)

    @staticmethod
    def draw_tonfa_ribbon(renderer, hand_at, phase, zoom, color):
        if not RIBBON_START_PHASE < phase < RIBBON_END_PHASE:
            return
        tail = max(RIBBON_START_PHASE, phase - RIBBON_TAIL_PHASE)
        steps = RIBBON_STEPS
        points = [hand_at(tail + (phase - tail) * i / steps) for i in range(steps + 1)]
        if any(point is None for point in points) or (points[-1] - points[0]).length < RIBBON_MIN_LENGTH * zoom:
            return
        opacity = min(1., (phase - RIBBON_START_PHASE) / RIBBON_FADE_IN_PHASE,
                      (RIBBON_END_PHASE - phase) / RIBBON_FADE_OUT_PHASE)
        widths = [RIBBON_WIDTH * zoom * weight * (1 - RIBBON_TIP_TAPER * weight ** 4)
                  for weight in (i / steps for i in range(steps + 1))]
        edges = ribbon_edges(points, widths)
        for index, ((a, b), (c, d)) in enumerate(zip(edges, edges[1:]), 1):
            alpha = opacity * index / steps
            renderer.filled_triangle((a.x, a.y), (b.x, b.y), (d.x, d.y), color, alpha * RIBBON_FILL_ALPHA)
            renderer.filled_triangle((a.x, a.y), (d.x, d.y), (c.x, c.y), color, alpha * RIBBON_FILL_ALPHA)
            renderer.line(b.x, b.y, d.x, d.y, color, alpha * RIBBON_EDGE_ALPHA)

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
        blade = (side + axis * COUNTER_BLADE_TILT).normalized(Vec2(0, 1))
        length = (COUNTER_LINE_LENGTH + COUNTER_LINE_GROWTH * fast) * zoom
        heading = degrees(atan2(blade.y, blade.x))
        for width, color, strength in COUNTER_LINE_LAYERS:
            thickness = max(COUNTER_LINE_MIN_THICKNESS, width * zoom * opacity ** 2)
            renderer.effect_shape("streak", center.x, center.y, 2 * length, 2 * thickness, color,
                                  opacity * strength, heading)
        # 길이와 각도를 어긋나게 둔 파편 광선은 뒤로 날아가며 짧아진다.
        for index in range(COUNTER_RAYS):
            angle = index * SCATTER_ANGLE
            ray = Vec2(cos(angle), sin(angle))
            inner = (COUNTER_RAY_START + COUNTER_RAY_TRAVEL * fast
                     * (COUNTER_RAY_TRAVEL_MIN + COUNTER_RAY_TRAVEL_SPREAD * (index * 7 % 5) / 4)) * zoom
            reach = (COUNTER_RAY_LENGTH + COUNTER_RAY_LENGTH_SPREAD * (index * 3 % 7) / 6) * zoom * opacity
            middle = center + ray * (inner + reach / 2)
            renderer.effect_shape("streak", middle.x, middle.y, reach, COUNTER_RAY_WIDTH * zoom * opacity,
                                  COUNTER_RAY_COLOR, opacity, degrees(angle))
        for scale, color, strength in COUNTER_RINGS:
            radius = (COUNTER_RING_RADIUS + COUNTER_RING_GROWTH * fast) * zoom * scale
            renderer.effect_shape("ring", center.x, center.y, 2 * radius, 2 * radius, color,
                                  opacity ** 2 * strength)
        cls.spark(renderer, center.x, center.y,
                  (COUNTER_SPARK_RADIUS * opacity ** 2 + COUNTER_SPARK_MIN_RADIUS) * zoom, opacity,
                  COUNTER_SPARK_COLOR)

    @staticmethod
    def draw_counter_wave(renderer, camera, effect, phase):
        """캡슐 범위를 따라 앞으로 밀려가는 충격파 앞면과 양쪽 경계."""
        reach = 1 - (1 - min(1., phase / WAVE_TRAVEL_PHASE)) ** 3
        opacity = 1 - phase
        along = effect.end - effect.origin
        front = effect.origin + along * reach
        side = effect.edge[0]
        forward = along.normalized(Vec2(1, 0)) * (side.length * WAVE_BULGE_RATIO)
        arc = [front + side * cos(angle) + forward * sin(angle)
               for angle in ((step / WAVE_ARC_SEGMENTS) * pi for step in range(WAVE_ARC_SEGMENTS + 1))]
        outline = [effect.origin + side, *arc, effect.origin - side]
        points = [Vec2(*camera.world_to_screen((point.x, point.y))) for point in outline]
        for index, (a, b) in enumerate(zip(points, points[1:])):
            front_edge = 0 < index < len(points) - 2
            half = WAVE_FRONT_HALF_WIDTH_PIXELS
            for offset in range(-half, half + 1) if front_edge else (0,):
                renderer.line(a.x + offset, a.y, b.x + offset, b.y, WAVE_COLOR,
                              opacity * ((1 - abs(offset) / (half + 1)) if front_edge else WAVE_SIDE_ALPHA))

    @staticmethod
    def draw_landing_dust(renderer, ground, phase, zoom, puffs):
        """착지한 자리에서 바닥을 따라 퍼지는 먼지."""
        spread = 1 - (1 - phase) ** 3
        opacity = (1 - phase) ** DUST_FADE_POWER
        for index in range(puffs):
            angle = index * SCATTER_ANGLE
            distance = (DUST_START_DISTANCE + DUST_TRAVEL * spread
                        * (DUST_TRAVEL_MIN + DUST_TRAVEL_SPREAD * (index * 5 % 4) / 3)) * zoom
            x = ground.x + cos(angle) * distance
            y = ground.y + sin(angle) * distance * DUST_GROUND_RATIO - DUST_RISE * spread * zoom * (index % 3) / 2
            radius = (DUST_RADIUS + DUST_GROWTH * spread) * zoom
            renderer.effect_shape("disc", x, y, 2 * radius, 2 * radius, DUST_COLOR, opacity * DUST_ALPHA)

    @staticmethod
    def draw_finisher_sweep(renderer, center, radius, phase, zoom):
        """주 대상에서 휩쓰는 범위까지 퍼지는 바닥 고리와 바깥으로 긋는 베임선."""
        spread = 1 - (1 - phase) ** 4
        opacity = (1 - phase) ** SWEEP_FADE_POWER
        width, height = radius.x * zoom * spread, radius.y * zoom * spread
        # 범위만 읽히게 옅게 그려 두 기체의 자세를 가리지 않는다.
        for scale, color, strength in SWEEP_RINGS:
            renderer.effect_shape("ring", center.x, center.y, 2 * width * scale, 2 * height * scale, color,
                                  opacity * strength)
        for index in range(SWEEP_SLASHES):
            angle = index * tau / SWEEP_SLASHES + SWEEP_SLASH_ANGLE_OFFSET
            x = center.x + cos(angle) * width * SWEEP_SLASH_RADIUS_RATIO
            y = center.y + sin(angle) * height * SWEEP_SLASH_RADIUS_RATIO
            heading = degrees(atan2(sin(angle) * height, cos(angle) * width))
            length = ((SWEEP_SLASH_LENGTH + SWEEP_SLASH_LENGTH_STEP * (index % 3)) * zoom
                      * (1 - phase * SWEEP_SLASH_SHRINK))
            renderer.effect_shape("streak", x, y, length, SWEEP_SLASH_WIDTH * zoom * opacity,
                                  SWEEP_SLASH_COLOR, opacity, heading)

    @staticmethod
    def draw_debris(renderer, origin, elapsed_seconds, phase, zoom):
        """부서져 튀는 장갑 조각. 위로 던져진 뒤 떨어지며 방향과 속도는 번호로 정한다."""
        opacity = min(1., (1 - phase) * DEBRIS_FADE_RATE)
        for index in range(DEBRIS_PIECES):
            angle = index * SCATTER_ANGLE
            speed = DEBRIS_SPEED + DEBRIS_SPEED_SPREAD * (index * 7 % 5) / 4
            vx = cos(angle) * speed
            vy = sin(angle) * speed * DEBRIS_VERTICAL_RATIO - DEBRIS_LIFT_SPEED
            x = origin.x + vx * elapsed_seconds * zoom
            y = origin.y + (vy * elapsed_seconds + DEBRIS_HALF_GRAVITY * elapsed_seconds ** 2) * zoom
            heading = (degrees(atan2(vy + 2 * DEBRIS_HALF_GRAVITY * elapsed_seconds, vx))
                       + index * DEBRIS_HEADING_STEP_DEGREES)
            length = (DEBRIS_LENGTH + DEBRIS_LENGTH_STEP * (index % 3)) * zoom
            color = DEBRIS_HOT_COLOR if index % DEBRIS_HOT_EVERY == 0 else DEBRIS_COLOR
            renderer.effect_shape("streak", x, y, length, length * DEBRIS_WIDTH_RATIO, color, opacity, heading)

    @staticmethod
    def spark(renderer, x, y, radius, opacity, color):
        for dx, dy in SPARK_AXES:
            renderer.line(x - dx * radius, y - dy * radius, x + dx * radius, y + dy * radius, color, opacity)
        renderer.circle(x, y, max(1, radius * SPARK_CORE_RATIO), SPARK_CORE_COLOR, opacity)

    def draw(self, renderer, camera):
        zoom = camera.zoom
        for effect in self.effects:
            phase = effect.elapsed_seconds / effect.duration_seconds
            opacity = 1 - phase
            start, end = (Vec2(*camera.world_to_screen((p.x, p.y))) for p in (effect.origin, effect.end))
            axis = (end - start).normalized(Vec2(1, 0))
            if effect.kind == "shotgun":
                side = Vec2(-axis.y, axis.x)
                for index in SHOTGUN_FLASH_RAYS:
                    tip = start + (axis + side * (SHOTGUN_RAY_SPREAD * index)) * (
                        (SHOTGUN_RAY_LENGTH + phase * SHOTGUN_RAY_GROWTH) * zoom)
                    color = SHOTGUN_INNER_COLOR if abs(index) < 2 else SHOTGUN_OUTER_COLOR
                    self.band(renderer, start, tip, max(1, (SHOTGUN_RAY_WIDTH - abs(index)) * zoom * opacity),
                              color, opacity)
                self.spark(renderer, start.x, start.y, SHOTGUN_SPARK_RADIUS * zoom, opacity, SHOTGUN_SPARK_COLOR)
            elif effect.kind == "tonfa":
                edge = [Vec2(*camera.world_to_screen((p.x, p.y))) for p in effect.edge]
                outline = (end, *edge, end)
                for a, b in zip(outline, outline[1:]):
                    renderer.line(a.x, a.y, b.x, b.y, effect.color, opacity * TONFA_RANGE_ALPHA)
            elif effect.kind == "rail_ultimate":
                width = (RAIL_MIN_WIDTH + RAIL_FADING_WIDTH * opacity) * zoom
                for scale, color, strength in RAIL_BANDS:
                    self.band(renderer, start, end, width * scale, color, opacity * strength)
                self.spark(renderer, start.x, start.y, width * RAIL_SPARK_SCALE, opacity, RAIL_SPARK_COLOR)
            elif effect.kind == "counter":
                self.draw_counter(renderer, start, axis, phase, zoom)
            elif effect.kind == "counter_wave":
                self.draw_counter_wave(renderer, camera, effect, phase)
            elif effect.kind in ("landing_dust", "landing_dust_small"):
                puffs = LANDING_PUFFS if effect.kind == "landing_dust" else LANDING_SMALL_PUFFS
                self.draw_landing_dust(renderer, start, phase, zoom, puffs)
            elif effect.kind == "finisher_sweep":
                self.draw_finisher_sweep(renderer, start, effect.edge[0], phase, zoom)
            elif effect.kind == "debris":
                self.draw_debris(renderer, start, effect.elapsed_seconds, phase, zoom)
            elif effect.kind == "break":
                radius = (BREAK_RADIUS + BREAK_GROWTH * phase) * zoom
                renderer.effect_shape("ring", start.x, start.y, 2 * radius, 2 * radius, effect.color, opacity)
                self.spark(renderer, start.x, start.y, radius * BREAK_SPARK_RATIO, opacity * opacity, effect.color)
            elif effect.kind == "missile_launch":
                self.spark(renderer, start.x, start.y, (LAUNCH_SPARK_RADIUS + LAUNCH_SPARK_GROWTH * phase) * zoom, opacity,
                           LAUNCH_SPARK_COLOR)
