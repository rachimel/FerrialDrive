"""실제 명중 사건에서 생성하는 짧은 충격파. 판정·피해·카메라·렌더러와 독립이다."""

from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, sin, tau
from random import Random

import numpy as np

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


# 오브 저장 행: 원점 x·y, 이동 x·y, 반경, 탄생(초), 수명(초), 색 r·g·b, 색 번호
ORB_ORIGIN_X, ORB_ORIGIN_Y, ORB_TRAVEL_X, ORB_TRAVEL_Y, ORB_RADIUS, ORB_BIRTH, ORB_LIFETIME = range(7)
ORB_RED, ORB_GREEN, ORB_BLUE, ORB_COLOR_ID = range(7, 11)
ORB_COLUMNS = 11


class EnergyParticleStore:
    """오브 상태를 고정 열의 numpy 배열로 보관한다. 리스트처럼 순회·추가·길이 조회가 된다."""

    def __init__(self, capacity=MAX_ENERGY_PARTICLES):
        self.data = np.empty((capacity, ORB_COLUMNS))
        self.count = 0
        self.colors = []
        self._color_ids = {}

    def __len__(self):
        return self.count

    def __bool__(self):
        return self.count > 0

    @property
    def rows(self):
        """살아 있는 행의 뷰. 다음 갱신·추가 전까지만 유효하다."""
        return self.data[:self.count]

    def _make(self, row):
        return EnergyParticle((row[ORB_ORIGIN_X], row[ORB_ORIGIN_Y]), (row[ORB_TRAVEL_X], row[ORB_TRAVEL_Y]),
                              row[ORB_RADIUS], row[ORB_BIRTH], row[ORB_LIFETIME],
                              self.colors[int(row[ORB_COLOR_ID])], (row[ORB_RED], row[ORB_GREEN], row[ORB_BLUE]))

    def __iter__(self):
        return (self._make(row) for row in self.rows.tolist())

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self._make(row) for row in self.rows[index].tolist()]
        return self._make(self.rows[index].tolist())

    def color_id(self, color):
        found = self._color_ids.get(color)
        if found is None:
            found = self._color_ids[color] = len(self.colors)
            self.colors.append(color)
        return found

    def _reserve(self, count):
        if count > len(self.data):
            grown = np.empty((max(count, len(self.data) * 2), ORB_COLUMNS))
            grown[:self.count] = self.data[:self.count]
            self.data = grown

    def add_rows(self, block):
        """(n, 열) 행을 뒤에 붙인다. 호출자가 수 상한을 관리한다."""
        end = self.count + len(block)
        self._reserve(end)
        self.data[self.count:end] = block
        self.count = end

    def append(self, particle):
        self.extend((particle,))

    def extend(self, particles):
        block = [(*p.origin, *p.travel, p.radius, p.birth, p.lifetime, *p.rgb, self.color_id(p.color))
                 for p in particles]
        if block:
            self.add_rows(np.array(block, dtype=float))

    def trim_oldest(self, limit):
        """상한을 넘으면 오래된 것부터 버린다."""
        if self.count > limit:
            self.data[:limit] = self.data[self.count - limit:self.count]
            self.count = limit

    def prune(self, now_seconds):
        """now - birth < lifetime 인 행만 순서를 유지한 채 남긴다."""
        rows = self.rows
        keep = now_seconds - rows[:, ORB_BIRTH] < rows[:, ORB_LIFETIME]
        kept = int(np.count_nonzero(keep))
        if kept != self.count:
            self.data[:kept] = rows[keep]
            self.count = kept

    def clear(self):
        self.count = 0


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
        # 사용자 설정: 흩어지는 오브·파편 비율과 충격파 표시. 흡수 오브와 플레이어 피격 신호는 줄이지 않는다.
        self.particle_density = 1
        self.impact_visible = True
        self.reset()

    @staticmethod
    def _validate_color(color):
        if not isinstance(color, str) or len(color) != 7 or not color.startswith("#"):
            raise ValueError("충격파 색은 #RRGGBB다.")
        try:
            int(color[1:], 16)
        except ValueError as error:
            raise ValueError("충격파 색은 #RRGGBB다.") from error

    def set_preferences(self, particle_density, impact_visible):
        self.particle_density = self.debris.density = self.sword_bursts.density = particle_density
        self.impact_visible = impact_visible

    def reset(self):
        self.time_seconds = 0
        self.particles = EnergyParticleStore()
        self.waves = []
        self.last_emission = {}
        self.debris.reset()
        self.sword_bursts.reset()

    def update(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("충격파 갱신 시간은 0 이상의 유한한 초다.")
        self.time_seconds += seconds
        self.particles.prune(self.time_seconds)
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
        scattered = []
        color_id = self.particles.color_id(color)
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
            lifetime = rng.uniform(*ENERGY_PARTICLE_LIFETIME_SECONDS)
            if carried:
                carriers.append(EnergyParticle(origin, (cos(angle)*distance, sin(angle)*distance), radius,
                                               birth, lifetime, color, rgb))
            else:
                scattered.append((origin[0], origin[1], cos(angle)*distance, sin(angle)*distance, radius,
                                  birth, lifetime, *rgb, color_id))
        if sword:
            # 검은 흩어지는 잔광을 절반만 남긴다. 흡수되는 오브와 총의 오브 수는 줄이지 않는다.
            scattered = scattered[::2]
        if self.particle_density < 1:
            scattered = scattered[::2] if self.particle_density > 0 else []
        if scattered:
            self.particles.add_rows(np.array(scattered, dtype=float))
        self.particles.trim_oldest(MAX_ENERGY_PARTICLES)
        return tuple(carriers)

    def emit(self, origin, *, source="enemy", color="#9DDFEA", key=None, direction=(1, 0),
             energy_level=1, overdrive=False, heavy=False, cut_axis=None):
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
        visible = self.impact_visible or source == "player"
        if visible and len(self.waves) >= self.max_count:
            # 다수 적 명중 때문에 플레이어의 피격 신호가 먼저 사라지지 않게 한다.
            index = next((i for i, wave in enumerate(self.waves) if wave.source != "player"), None)
            if index is None:
                if source != "player":
                    return False
                index = 0
            self.waves.pop(index)
        if key is not None:
            self.last_emission[key] = self.time_seconds
        if visible:
            self.waves.append(HitShockwave(tuple(origin), axis, self.time_seconds, color=(self.player_color
                              if source == "player" else color), source=source, **profile))
        if source in ("sword", "gun"):
            self.debris.spawn(origin, axis, source, self.time_seconds, overdrive=overdrive)
        if source == "sword" and self.impact_visible:
            # 베인 틈과 직각 파열은 화면의 베임선을, 속도선과 불티는 베어 나가는 방향을 따른다.
            cut_x, cut_y = cut_axis if cut_axis is not None and hypot(*cut_axis) > 1e-9 else axis
            self.sword_bursts.spawn(origin, atan2(axis[1], axis[0]), atan2(cut_y, cut_x),
                                    profile["radius_pixels"] / SWORD_BURST_REFERENCE_RADIUS_PIXELS,
                                    heavy, self.time_seconds)
        return True
