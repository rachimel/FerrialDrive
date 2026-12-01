"""실제 명중 사건에서 생성하는 짧은 충격파. 판정·피해·카메라·렌더러와 독립이다."""

from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, sin, tau
from random import Random

from .metal_debris import MetalDebris
from .sword_burst import SwordBursts


ENERGY_PARTICLE_LIFETIME_SECONDS = (.22, .43)
MAX_ENERGY_PARTICLES = 4096
# 검 명중 한 번의 에너지 오브 수
SWORD_ENERGY_PARTICLES = 48
# 타격 형태가 먼저 보이도록 흩어지는 에너지 오브는 늦게, 조금 작게 보인다. 흡수 오브는 그대로다.
ENERGY_PARTICLE_DELAY_SECONDS = .08
ENERGY_PARTICLE_RADIUS_SCALE = .72
# 검 충격파 크기 배율의 기준이 되는 검 충격파 반경
SWORD_BURST_REFERENCE_RADIUS_PIXELS = 104


@dataclass(frozen=True)
class EnergyParticle:
    origin: tuple
    travel: tuple
    radius: float
    birth: float
    lifetime: float
    color: str
    rgb: tuple


@dataclass(frozen=True)
class HitShockwave:
    origin: tuple[float, float]
    direction: tuple[float, float]
    created_seconds: float
    lifetime_seconds: float
    radius_pixels: float
    thickness_pixels: float
    opacity: float
    color: str
    source: str
    forward_travel_pixels: float = 0


class HitShockwaves:
    def __init__(self, settings=None):
        settings = settings or {}
        self.enabled = settings.get("enabled", True)
        self.max_count = settings.get("max_count", 768)
        self.merge_seconds = settings.get("merge_seconds", .035)
        self.player_color = settings.get("player_color", "#FFE1B0")
        self.player_height_ratio = settings.get("player_height_ratio", .55)
        self.profiles = {}
        for source, radius, lifetime, width, opacity in (
                ("sword", 144, .20, 18, .98), ("enemy", 72, .16, 9, .65),
                ("gun", 64, .12, 6, .5), ("player", 90, .18, 10, .85),
                ("sword_ultimate", 448, .27, 24, .85)):
            self.profiles[source] = dict(radius_pixels=radius, lifetime_seconds=lifetime,
                                         thickness_pixels=width, opacity=opacity)
            if source == "sword":
                self.profiles[source]["forward_travel_pixels"] = 19.2
            self.profiles[source].update(settings.get(source, {}))
        gun = self.profiles["gun"]
        self.gun_level_3_profile = dict(gun, radius_pixels=settings.get(
            "gun_level_3_radius_pixels", gun["radius_pixels"] * 1.5))
        if (type(self.enabled) is not bool or type(self.max_count) is not int or self.max_count < 1
                or not isfinite(self.merge_seconds) or self.merge_seconds < 0):
            raise ValueError("충격파 활성·상한·합산 시간 설정 오류")
        self._validate_color(self.player_color)
        if not isfinite(self.player_height_ratio) or not 0 <= self.player_height_ratio <= 1:
            raise ValueError("플레이어 충격파의 높이 비율은 0~1이다.")
        for profile in (*self.profiles.values(), self.gun_level_3_profile):
            travel = profile.get("forward_travel_pixels", 0)
            if not isfinite(travel) or travel < 0:
                raise ValueError("충격파 전진 거리는 0 이상의 유한한 픽셀 값이다.")
            if (any(not isfinite(profile[key]) or profile[key] <= 0 for key in
                    ("radius_pixels", "lifetime_seconds", "thickness_pixels"))
                    or not isfinite(profile["opacity"]) or not 0 <= profile["opacity"] <= 1
                    or profile["thickness_pixels"] > profile["radius_pixels"]):
                raise ValueError("충격파 반경·수명·두께·불투명도 설정 오류")
        scales = tuple(settings.get("sword_size_by_energy_level", (1., 1.18, 1.38)))
        od_scale = settings.get("sword_overdrive_size", 1.65)
        if len(scales) != 3 or any(not isfinite(scale) or scale <= 0 for scale in (*scales, od_scale)):
            raise ValueError("검 충격파 배율은 에너지 3단계 및 Overdrive별 양수다.")
        sword = self.profiles["sword"]
        max_scale = max(*scales, od_scale)
        # 검 설정의 길이·전진 거리·두께는 가장 큰 단계의 값이다.
        self.sword_profiles = tuple(dict(sword, radius_pixels=sword["radius_pixels"] * scale,
                                         thickness_pixels=sword["thickness_pixels"] * scale ** .5,
                                         forward_travel_pixels=sword["forward_travel_pixels"] * scale)
                                    for scale in (value / max_scale for value in (*scales, od_scale)))
        self.debris = MetalDebris(settings.get("metal_debris"))
        self.sword_bursts = SwordBursts(settings.get("sword_burst"))
        # 총탄 직격은 가시 섬광이 접점을 맡는다. 고리 상태는 남기고 표시만 끈다.
        self.gun_ring_visible = settings.get("gun_ring_visible", False)
        self.particle_random = Random()
        self.reset()

    @staticmethod
    def _validate_color(color):
        if not isinstance(color, str) or len(color) != 7 or not color.startswith("#"):
            raise ValueError("충격파 색은 #RRGGBB다.")
        try:
            int(color[1:], 16)
        except ValueError as error:
            raise ValueError("충격파 색은 #RRGGBB다.") from error

    def reset(self):
        self.time_seconds = 0
        self.particles = []
        self.waves = []
        self.last_emission = {}
        self.debris.reset()
        self.sword_bursts.reset()

    def update(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("충격파 갱신 시간은 0 이상의 유한한 초다.")
        self.time_seconds += seconds
        self.particles = [p for p in self.particles if self.time_seconds - p.birth < p.lifetime]
        self.waves = [wave for wave in self.waves
                      if self.time_seconds - wave.created_seconds < wave.lifetime_seconds]
        self.debris.prune(self.time_seconds)
        self.sword_bursts.prune(self.time_seconds)
        self.last_emission = {key: time for key, time in self.last_emission.items()
                              if self.time_seconds - time < self.merge_seconds}

    def emit_energy_particles(self, origin, color, *, sword, collect=False, reach_pixels=None, radius_multiplier=1):
        rng = self.particle_random
        count = SWORD_ENERGY_PARTICLES if sword else 24
        reach = (180 if sword else 124.5) if reach_pixels is None else reach_pixels
        if not isfinite(reach) or reach <= 0 or not isfinite(radius_multiplier) or radius_multiplier <= 0:
            raise ValueError("에너지 오브 확산 거리와 크기 배율은 양수 유한값이어야 한다.")
        rgb = tuple(int(color[i:i+2], 16) / 255 for i in (1, 3, 5))
        phase = rng.random() * tau
        chosen = set(rng.sample(range(count), 4 if sword else 2)) if collect else set()
        carriers = []
        start = len(self.particles)
        for i in range(count):
            angle = phase + (i + rng.uniform(-.32, .32)) * tau / count
            distance = reach * rng.uniform(.12, 1.) ** .68
            # 굵은 오브 사이에 작은 잔광이 더 많이 남는다.
            radius = (2.4 + 6.8 * rng.random() ** 2) * (1 if sword else .85) * radius_multiplier
            carried = i in chosen
            birth = self.time_seconds
            if not carried:
                birth += ENERGY_PARTICLE_DELAY_SECONDS
                radius *= ENERGY_PARTICLE_RADIUS_SCALE
            (carriers if carried else self.particles).append(EnergyParticle(
                origin, (cos(angle)*distance, sin(angle)*distance), radius, birth,
                rng.uniform(*ENERGY_PARTICLE_LIFETIME_SECONDS), color, rgb))
        if sword:
            # 검은 흩어지는 잔광을 절반만 남긴다. 흡수되는 오브와 총의 오브 수는 줄이지 않는다.
            self.particles[start:] = self.particles[start::2]
        if len(self.particles) > MAX_ENERGY_PARTICLES:
            del self.particles[:-MAX_ENERGY_PARTICLES]
        return tuple(carriers)

    def emit(self, origin, *, source="enemy", color="#9DDFEA", key=None, direction=(1, 0),
             energy_level=1, overdrive=False, heavy=False, cut_axis=None, burst_scale=1., sweep=False):
        if source not in self.profiles:
            raise ValueError(f"지원하지 않는 충격파 종류다. {source!r}")
        profile = self.profiles[source]
        if source in ("sword", "gun") and (type(energy_level) is not int or not 1 <= energy_level <= 3):
            raise ValueError("충격파 에너지 단계는 1~3이다.")
        if source == "sword":
            profile = self.sword_profiles[3 if overdrive else energy_level - 1]
        elif source == "gun" and (energy_level == 3 or overdrive):
            profile = self.gun_level_3_profile
        if len(origin) != 2 or not all(map(isfinite, origin)):
            raise ValueError("충격파 원점은 유한한 2차원 월드 픽셀 좌표다.")
        self._validate_color(color)
        dx, dy = direction
        length = hypot(dx, dy)
        if not isfinite(length):
            raise ValueError("충격파 방향은 유한해야 한다.")
        axis = (dx / length, dy / length) if length > 1e-9 else (1, 0)
        if not self.enabled:
            return False
        # Overdrive의 30발/초 간격은 기본 합산 시간보다 짧다.
        if key is not None and not (source == "gun" and overdrive):
            previous = self.last_emission.get(key)
            if previous is not None and self.time_seconds - previous < self.merge_seconds:
                return False
        if len(self.waves) >= self.max_count:
            # 다수 적 명중 때문에 플레이어의 피격 신호가 먼저 사라지지 않게 한다.
            index = next((i for i, wave in enumerate(self.waves) if wave.source != "player"), None)
            if index is None:
                if source != "player":
                    return False
                index = 0
            self.waves.pop(index)
        if key is not None:
            self.last_emission[key] = self.time_seconds
        self.waves.append(HitShockwave(tuple(origin), axis, self.time_seconds, color=(self.player_color
                          if source == "player" else color), source=source, **profile))
        if source in ("sword", "gun"):
            self.debris.spawn(origin, axis, source, self.time_seconds, overdrive=overdrive)
        if source == "sword":
            # 베인 틈과 직각 파열은 화면의 베임선을, 속도선과 불티는 베어 나가는 방향을 따른다.
            cut_x, cut_y = cut_axis if cut_axis is not None and hypot(*cut_axis) > 1e-9 else axis
            if sweep:
                # 가로 쓸기는 베임선을 따라, 이동 방향에 가까운 쪽으로 빠져나간다.
                side = 1 if cut_x * axis[0] + cut_y * axis[1] >= 0 else -1
                along = atan2(cut_y * side, cut_x * side)
            else:
                along = atan2(axis[1], axis[0])
            self.sword_bursts.spawn(origin, along, atan2(cut_y, cut_x),
                                    profile["radius_pixels"] / SWORD_BURST_REFERENCE_RADIUS_PIXELS * burst_scale,
                                    heavy, self.time_seconds, sweep=sweep)
        return True
