"""총탄에 맞은 적의 점멸·튕김과 관통 파편·광선·접점 조명의 상태. 판정·피해·렌더러를 소유하지 않는다.

길이는 투영 월드 픽셀, 시간은 초다.
"""

from dataclasses import dataclass
from math import cos, exp, isfinite, pi

from ferrial_drive.rendering.muzzle_particles import MuzzleParticles
from .geometry import Vec2

DEFAULTS = {
    "flash_seconds": .085, "flash_interval_seconds": .115, "flash_strength": 1.,
    "jolt_pixels": 11., "jolt_seconds": .15, "jolt_hz": 12., "max_strength": 1.9,
    "burst_interval_seconds": .05, "exit_distance_pixels": 28., "dust_reach_pixels": 46.,
    "lance_seconds": .075, "lance_length_pixels": 190., "lance_width_pixels": 9.,
    "glow_seconds": .09, "glow_radius_pixels": 62., "glow_opacity": .28,
    "light_seconds": .13, "light_radius_pixels": 165., "light_strength": .65,
    "spray": {
        "spark_count": 8, "spark_speed_pixels": 1350, "spark_spread_degrees": 21, "spark_lifetime_seconds": .24,
        "spark_width_pixels": 2.1, "mote_count": .5, "mote_lifetime_seconds": .45, "dust_count": 1.5,
        "dust_radius_pixels": 19, "dust_speed_pixels": 120, "dust_opacity": .55, "dust_lifetime_seconds": .36,
        "ring_radius_pixels": 0,
    },
}
# 한 번에 남기는 적 반응·광선 수의 상한
MAX_REACTIONS = 64
MAX_LANCES = 24


@dataclass
class HitReaction:
    direction: Vec2
    strength: float
    contact: Vec2
    foot: Vec2
    overdrive: bool
    age_seconds: float = 0.
    flash_age_seconds: float = 0.
    burst_age_seconds: float = 0.


@dataclass
class ExitLance:
    origin: Vec2
    direction: Vec2
    strength: float
    age_seconds: float = 0.


class GunHitReactions:
    def __init__(self, settings=None):
        settings = dict(settings or {})
        spray = {**DEFAULTS["spray"], **settings.pop("spray", {})}
        unknown = set(settings) - set(DEFAULTS) | set(spray) - set(DEFAULTS["spray"])
        if unknown:
            raise ValueError("총 명중 반응의 알 수 없는 설정이다: " + ", ".join(sorted(unknown)))
        self.style = {**DEFAULTS, **settings, "spray": spray}
        values = [value for key, value in self.style.items() if key != "spray"]
        if any(not isfinite(value) or value <= 0 for value in values):
            raise ValueError("총 명중 반응의 시간·크기·세기는 양수 유한값이다.")
        if any(not isfinite(value) or value < 0 for value in spray.values()):
            raise ValueError("총 명중 파편 설정은 0 이상의 유한값이다.")
        self.density = 1  # 사용자 설정의 파편 비율 (1, 0.5, 0)
        self.particles = MuzzleParticles(seed=811)
        self.reset()

    def reset(self):
        self.reactions = {}
        self.lances = []
        self.particles.reset()

    @property
    def active(self):
        return bool(self.reactions or self.lances or self.particles.count)

    def impact(self, target_id, contact, direction, foot, *, strength=1., y_scale=1., overdrive=False):
        """direction은 탄의 화면 진행 방향, contact는 접점, foot은 맞은 적의 발밑이다."""
        style = self.style
        direction = direction.normalized(Vec2(1, 0))
        reaction = self.reactions.pop(target_id, None)
        if reaction is None:
            reaction = HitReaction(direction, min(strength, style["max_strength"]), contact, foot, overdrive)
            burst = True
        else:
            # 같은 순간의 산탄과 연사는 한 반응에 힘을 더한다.
            remaining = reaction.strength * exp(-reaction.age_seconds * 3 / style["jolt_seconds"])
            reaction.strength = min(style["max_strength"], max(strength, remaining + strength * .18))
            reaction.direction, reaction.contact, reaction.foot = direction, contact, foot
            reaction.overdrive = overdrive
            reaction.age_seconds = 0.
            # 연사 중에도 흰 점멸이 켜졌다 꺼지도록 간격을 둔다.
            if reaction.flash_age_seconds >= style["flash_interval_seconds"]:
                reaction.flash_age_seconds = 0.
            burst = reaction.burst_age_seconds >= style["burst_interval_seconds"]
        # 최근에 맞은 적을 뒤에 두어 상한을 넘으면 오래된 것부터 버린다.
        self.reactions[target_id] = reaction
        while len(self.reactions) > MAX_REACTIONS:
            del self.reactions[next(iter(self.reactions))]
        if not burst:
            return
        reaction.burst_age_seconds = 0.
        reach = direction * style["exit_distance_pixels"]
        exit_point = contact + reach
        self.lances.append(ExitLance(exit_point, direction, reaction.strength))
        del self.lances[:-MAX_LANCES]
        self.particles.emit_air(style["spray"], exit_point, direction, self.density)
        ground = foot + Vec2(direction.x, direction.y * y_scale) * style["dust_reach_pixels"]
        self.particles.emit_ground(style["spray"], ground, direction, y_scale=y_scale, density=self.density)

    def update(self, delta_seconds):
        if not isfinite(delta_seconds) or delta_seconds < 0:
            raise ValueError("총 명중 반응 갱신은 0 이상의 유한한 초다.")
        style = self.style
        lifetime = max(style["jolt_seconds"], style["flash_seconds"], style["glow_seconds"], style["light_seconds"])
        for key, reaction in list(self.reactions.items()):
            reaction.age_seconds += delta_seconds
            reaction.flash_age_seconds += delta_seconds
            reaction.burst_age_seconds += delta_seconds
            if reaction.age_seconds >= lifetime:
                del self.reactions[key]
        for lance in self.lances:
            lance.age_seconds += delta_seconds
        self.lances = [lance for lance in self.lances if lance.age_seconds < style["lance_seconds"]]
        self.particles.update(delta_seconds)

    def flash_level(self, reaction):
        """0~1. 켜진 직후에는 가득 차고 뒤의 60%에서 꺼진다."""
        t = reaction.flash_age_seconds / self.style["flash_seconds"]
        if t >= 1:
            return 0.
        return min(1., (1 - t) / .6) * min(1., self.style["flash_strength"])

    def offset(self, reaction):
        """맞은 몸체를 탄 방향으로 밀었다가 감쇠 진동으로 되돌리는 표시 오프셋."""
        style = self.style
        if reaction.age_seconds >= style["jolt_seconds"]:
            return Vec2()
        amplitude = (style["jolt_pixels"] * reaction.strength
                     * exp(-reaction.age_seconds * 3 / style["jolt_seconds"])
                     * cos(2 * pi * style["jolt_hz"] * reaction.age_seconds))
        return reaction.direction * amplitude

    def glow_level(self, reaction):
        return max(0., 1 - reaction.age_seconds / self.style["glow_seconds"])

    def light_level(self, reaction):
        return max(0., 1 - reaction.age_seconds / self.style["light_seconds"]) ** 1.5
