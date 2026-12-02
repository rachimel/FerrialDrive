"""총탄 직격·폭발·적 근접 접촉의 효과 상태와 금속 불꽃. 판정·피해·카메라·렌더러를 소유하지 않는다."""

from dataclasses import dataclass
from math import cos, isfinite, sin
from random import Random

from .geometry import Vec2
from .gun_hit_effects import GUN_HIT_SECONDS, GunHitSpawner
from .overdrive_blast import MAX_BLASTS, OVERDRIVE_BLAST_SECONDS, OverdriveBlastSpawner

# Overdrive는 에너지 폭발이 주역이라 직격 금속 불꽃을 이 수까지만 남긴다.
OVERDRIVE_SPARKS_PER_HIT = 3


@dataclass(frozen=True)
class GunMetalSpark:
    origin: Vec2
    velocity: Vec2
    created_seconds: float
    lifetime_seconds: float
    width_pixels: float


@dataclass(frozen=True)
class GunEnergyImpact:
    origin: Vec2
    direction: Vec2
    created_seconds: float
    lifetime_seconds: float
    radius_pixels: float


@dataclass(frozen=True)
class GunExplosion:
    origin: Vec2
    radii_pixels: Vec2
    created_seconds: float
    lifetime_seconds: float
    seed: int


class GunContactEffects:
    def __init__(self, settings=None):
        settings = settings or {}
        self.density = 1  # 사용자 설정의 금속 불꽃 비율 (1, 0.5, 0)
        self.sparks_per_hit = settings.get("sparks_per_hit", 4)
        self.max_sparks = settings.get("max_sparks", 128)
        self.lifetime_seconds = settings.get("lifetime_seconds", .24)
        self.speed_pixels_per_second = settings.get("speed_pixels_per_second", 900)
        self.width_pixels = settings.get("width_pixels", 3.2)
        energy = settings.get("energy_impact", {})
        self.impact_seconds = energy.get("lifetime_seconds", .16)
        self.impact_radius_pixels = energy.get("radius_pixels", 36)
        self.max_impacts = energy.get("max_impacts", 64)
        explosion = settings.get("explosion", {})
        self.explosion_seconds = explosion.get("lifetime_seconds", .28)
        self.max_explosions = explosion.get("max_count", 48)
        self.explosion_rays = explosion.get("rays", 10)
        if any(type(v) is not int or v < 1 for v in (self.sparks_per_hit, self.max_sparks, self.max_impacts)):
            raise ValueError("총 명중 불꽃 수·상한은 양수 정수다.")
        if any(type(v) is not int or v < 1 for v in (self.max_explosions, self.explosion_rays)):
            raise ValueError("폭발 표시 상한·광선 수는 양수 정수다.")
        if not all(isfinite(v) and v > 0 for v in
                   (self.lifetime_seconds, self.speed_pixels_per_second, self.width_pixels,
                    self.impact_seconds, self.impact_radius_pixels, self.explosion_seconds)):
            raise ValueError("총 명중 불꽃의 시간·속도·너비는 양수 유한값이다.")
        self.hit_spawner = GunHitSpawner()
        self.blast_spawner = OverdriveBlastSpawner()
        self.reset()

    def reset(self):
        self.time_seconds = 0
        self.sparks = []
        self.hits = []
        self.hit_spawner.reset()
        self.melee_impacts = []
        self.explosions = []
        self.blast_spawner.reset()
        self.blasts = []

    def update(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("총 불꽃 갱신은 0 이상의 유한한 초다.")
        self.time_seconds += seconds
        self.sparks = [spark for spark in self.sparks
                       if self.time_seconds - spark.created_seconds < spark.lifetime_seconds]
        self.hits = [hit for hit in self.hits if self.time_seconds - hit.created_seconds < GUN_HIT_SECONDS]
        if self.melee_impacts:
            self.melee_impacts = [hit for hit in self.melee_impacts
                                  if self.time_seconds - hit.created_seconds < hit.lifetime_seconds]
        self.explosions = [blast for blast in self.explosions
                           if self.time_seconds - blast.created_seconds < blast.lifetime_seconds]
        if self.blasts:
            self.blasts = [blast for blast in self.blasts
                           if self.time_seconds - blast.created_seconds < OVERDRIVE_BLAST_SECONDS]

    def emit_explosion(self, position, radii_pixels, *, seed=0):
        if not all(isfinite(v) and v > 0 for v in radii_pixels):
            raise ValueError("폭발 표시 반경은 양수 유한 픽셀 두 값이다.")
        self.explosions.append(GunExplosion(position, Vec2(*radii_pixels), self.time_seconds,
                                           self.explosion_seconds, seed))
        self.explosions = self.explosions[-self.max_explosions:]

    def emit_melee(self, position, direction):
        """적 근접 공격으로 HP가 줄어든 접촉점에 방향성 섬광을 남긴다."""
        self.melee_impacts.append(GunEnergyImpact(position, direction.normalized(Vec2(1, 0)), self.time_seconds,
                                            self.impact_seconds * .65, self.impact_radius_pixels * 1.35))
        if len(self.melee_impacts) > self.max_impacts:
            del self.melee_impacts[:-self.max_impacts]

    def emit(self, position, direction, material, *, seed=0, overdrive=False):
        direction = direction.normalized(Vec2(1, 0))
        hit = self.hit_spawner.spawn(position, direction, self.time_seconds, overdrive=overdrive)
        self.hits.append(hit)
        if len(self.hits) > self.max_impacts:
            del self.hits[:-self.max_impacts]
        if overdrive:
            blast = self.blast_spawner.spawn(hit.center, self.time_seconds)
            if blast is not None:
                self.blasts.append(blast)
                del self.blasts[:-MAX_BLASTS]
        if material not in ("metal", "steel"):
            return
        random = Random(seed)
        backward = direction * -1
        count = min(OVERDRIVE_SPARKS_PER_HIT, self.sparks_per_hit) if overdrive else self.sparks_per_hit
        count = round(count * self.density)
        for _ in range(count):
            angle = random.uniform(-1.1, 1.1)
            velocity = Vec2(backward.x * cos(angle) - backward.y * sin(angle),
                            backward.x * sin(angle) + backward.y * cos(angle))
            velocity = velocity * (self.speed_pixels_per_second * random.uniform(.45, 1))
            self.sparks.append(GunMetalSpark(position, velocity, self.time_seconds,
                self.lifetime_seconds * random.uniform(.65, 1), self.width_pixels))
        self.sparks = self.sparks[-self.max_sparks:]
