"""검 Trail을 따르는 명중 베임선과 재질별 금속 마찰 입자. 창·판정과 독립이다."""

from dataclasses import dataclass
from math import cos, isfinite, pi, sin
from random import Random

from .geometry import Vec2

# 베임선 획의 등장·유지 시간(초)과 첫 순간에 더하는 폭 비율.
SLASH_APPEAR_SECONDS = .035
SLASH_HOLD_SECONDS = .045
SLASH_PUNCH_SECONDS = .06
SLASH_PUNCH_RATIO = .55


@dataclass
class SlashMark:
    strike_id: int
    target_id: str
    points: tuple
    size_scale: float = 1
    material: str = "generic"
    angle_offset_degrees: float = 0
    spark_angle_offset_degrees: float = 0
    age_seconds: float = 0


@dataclass(frozen=True)
class MetalSpark:
    origin: Vec2
    velocity: Vec2
    created_seconds: float
    lifetime_seconds: float
    width_pixels: float
    size_scale: float = 1


class SwordContactEffects:
    def __init__(self, settings):
        self.settings = settings
        self.level_size_scales = tuple(settings.get("level_size_scales", (1, 1, 1)))
        if len(self.level_size_scales) != 3 or any(not isfinite(scale) or scale <= 0 for scale in self.level_size_scales):
            raise ValueError("명중 효과 크기는 에너지 1~3단계별 양수 유한 배율이어야 한다.")
        for name in ("slash_seconds", "spark_seconds", "spark_speed_pixels_per_second",
                     "slash_width_pixels", "spark_width_pixels"):
            if not isfinite(settings[name]) or settings[name] <= 0:
                raise ValueError("명중 효과 시간·속도·너비는 양수 유한값이다.")
        for name in ("sparks_per_hit", "max_sparks", "max_slashes"):
            if type(settings[name]) is not int or settings[name] < 1:
                raise ValueError("명중 효과 입자·베임선 상한은 양수 정수다.")
        if settings["slash_seconds"] <= SLASH_HOLD_SECONDS:
            raise ValueError("베임선은 유지 시간 뒤에 사라질 시간이 필요하다.")
        jitter, angle = settings.get("size_jitter", 0.1), settings.get("angle_jitter_degrees", 6)
        if not isfinite(jitter) or not 0 <= jitter < 1 or not isfinite(angle) or not 0 <= angle <= 45:
            raise ValueError("명중 크기 변주는 0~1 미만, 각도 변주는 0~45도여야 한다.")
        if not .5 < settings.get("slash_front_peak_ratio", .825) < 1:
            raise ValueError("베임선의 앞쪽 끝 길이 비율은 0.5 초과 1 미만이다.")
        self.reset()

    def reset(self):
        self.time_seconds = 0
        self.slashes, self.sparks = [], []

    def slash_stroke(self, mark):
        """첫 프레임부터 전체 길이를 보이고, 베는 방향으로 지우며 가늘어지는 획.

        (시작점, 끝점, 시작 쪽에서 지운 길이 비율, 폭 배율)을 돌려준다.
        """
        start, end = mark.points[0], mark.points[-1]
        axis = end - start
        appear = 1 - (1 - min(1., mark.age_seconds / SLASH_APPEAR_SECONDS)) ** 3
        decay = min(1., max(0., (mark.age_seconds - SLASH_HOLD_SECONDS)
                            / (self.settings["slash_seconds"] - SLASH_HOLD_SECONDS)))
        punch = 1 + SLASH_PUNCH_RATIO * (1 - min(1., mark.age_seconds / SLASH_PUNCH_SECONDS))
        return (start - axis * (.04 * appear), end + axis * (.10 * appear),
                decay ** 1.7 * .92, (1 - decay) ** 1.25 * punch * mark.size_scale)

    def metal_spark_lifetime(self, random):
        """불꽃을 만들지 않고 emit_metal_sparks가 돌려줄 수명을 계산한다. 같은 난수 순서를 쓴다."""
        if not self.settings.get("enabled", True):
            return 0
        lifetime = 0
        for _ in range(self.settings["sparks_per_hit"]):
            random.random()  # 각도
            random.random()  # 속도
            lifetime = max(lifetime, self.settings["spark_seconds"] * random.uniform(0.65, 1))
            random.random()  # 폭
        return lifetime

    def emit_metal_sparks(self, origin, axis, random, *, size_scale=1, level_scale=1):
        if not self.settings.get("enabled", True):
            return 0
        lifetime = 0
        width_scale = size_scale * level_scale
        for _ in range(self.settings["sparks_per_hit"]):
            angle = random.uniform(-0.85, 0.85)
            direction = Vec2(axis.x * cos(angle) - axis.y * sin(angle), axis.x * sin(angle) + axis.y * cos(angle))
            speed = self.settings["spark_speed_pixels_per_second"] * random.uniform(0.45, 1.25) * size_scale
            seconds = self.settings["spark_seconds"] * random.uniform(0.65, 1)
            width = self.settings["spark_width_pixels"] * random.uniform(0.6, 1) * width_scale
            self.sparks.append(MetalSpark(origin, direction * speed, self.time_seconds, seconds, width,
                                         size_scale=level_scale))
            lifetime = max(lifetime, seconds)
        if len(self.sparks) > self.settings["max_sparks"]:
            del self.sparks[:-self.settings["max_sparks"]]
        return lifetime

    def update(self, seconds, hits, sections, targets, *, energy_level=1):
        if type(energy_level) is not int or not 1 <= energy_level <= 3:
            raise ValueError("명중 효과의 에너지 레벨은 1~3 정수여야 한다.")
        level_scale = self.level_size_scales[energy_level - 1]
        self.time_seconds += seconds
        paths = {}
        for section in sections:
            path = paths.setdefault(section.strike_id, [section.tip_a])
            path.append(section.tip_b)
        for mark in self.slashes:
            mark.age_seconds += seconds
        self.slashes = [mark for mark in self.slashes if mark.age_seconds < self.settings["slash_seconds"]]
        self.sparks = [spark for spark in self.sparks
                       if self.time_seconds - spark.created_seconds < spark.lifetime_seconds]
        if not self.settings.get("enabled", True):
            self.slashes, self.sparks = [], []
            return
        targets = {target.target_id: target for target in targets}
        for strike_id, target_id in hits:
            target = targets.get(target_id)
            path = paths.get(strike_id)
            if target is None or not path:
                continue
            # 표적에 가장 가까운 실제 검날 이동 구간의 접선으로 흩뿌린다.
            pairs = list(zip(path, path[1:]))
            start, end = min(pairs, key=lambda pair: ((pair[0] + pair[1]) * 0.5 - target.center).length)
            tangent = (end - start).normalized(Vec2(1, 0))
            origin = target.center
            random = Random(strike_id * 97 + sum(map(ord, target_id)))
            jitter = self.settings.get("size_jitter", 0.1)
            size_scale = random.uniform(1 - jitter, 1 + jitter)
            contact_scale = size_scale * level_scale
            angle_jitter = self.settings.get("angle_jitter_degrees", 6)
            slash_angle = random.uniform(-angle_jitter, angle_jitter)
            spark_angle = random.uniform(-angle_jitter, angle_jitter)

            def rotate(degrees):
                angle = degrees * pi / 180
                return Vec2(tangent.x * cos(angle) - tangent.y * sin(angle),
                            tangent.x * sin(angle) + tangent.y * cos(angle))

            slash_axis, spark_axis = rotate(slash_angle), rotate(spark_angle)
            half_length = min(48, target.radius_pixels + 12) * self.settings.get("slash_length_scale", 1) * contact_scale
            peak_ratio = self.settings.get("slash_front_peak_ratio",0.825)
            points = (origin - slash_axis * half_length, origin,
                      origin + slash_axis * half_length * (2 * peak_ratio - 1), origin + slash_axis * half_length)
            self.slashes.append(SlashMark(strike_id, target_id, points, size_scale=contact_scale,
                material=target.material, angle_offset_degrees=slash_angle, spark_angle_offset_degrees=spark_angle))
            if target.material == "metal":
                self.emit_metal_sparks(origin, spark_axis, random, size_scale=size_scale, level_scale=level_scale)
        self.slashes = self.slashes[-self.settings["max_slashes"]:]
