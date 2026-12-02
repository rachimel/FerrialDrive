"""Break Assault 타격의 전용 효과 상태. 검광·금속 파편·접촉 불꽃을 공용 전투 효과와 따로 가진다.

공용 검 효과의 개수·구성을 조정해도 피니셔가 바뀌지 않도록 수치를 여기서 고정한다. 렌더러와 독립이다.
"""

from math import hypot

from .finisher_slash import FinisherSlashes
from .gun_contact import GunContactEffects
from .metal_debris import MetalDebris


# 타격 한 번의 접촉 불꽃 수
FINISHER_SPARKS_PER_HIT = 10
FINISHER_DEBRIS = {"sword_count": 20, "sword_plate_count": 4, "gun_count_range": (2, 3)}
# 월드 픽셀 기준 검광 크기. 타격별 배율을 곱한다.
FINISHER_SLASH_SIZE = 1.158


class FinisherEffects:
    def __init__(self, contact_settings=None):
        self.contact = GunContactEffects({**(contact_settings or {}), "sparks_per_hit": FINISHER_SPARKS_PER_HIT})
        self.debris = MetalDebris(FINISHER_DEBRIS)
        self.slashes = FinisherSlashes()
        self.slashes_visible = True
        self.time_seconds = 0.

    def reset(self):
        self.contact.reset()
        self.debris.reset()
        self.slashes.reset()
        self.time_seconds = 0.

    def update(self, seconds):
        """타격 정지 중에도 실제 시간으로 흐른다."""
        self.contact.update(seconds)
        self.time_seconds += seconds
        self.debris.prune(self.time_seconds)
        self.slashes.prune(self.time_seconds)

    def hit(self, origin, travel, cut_axis, *, source, heavy=False, scale=1.):
        """origin은 월드 픽셀, travel과 cut_axis는 화면 방향이다. source는 sword 또는 gun이다."""
        length = hypot(*travel)
        axis = (travel[0] / length, travel[1] / length) if length > 1e-9 else (1., 0.)
        self.debris.spawn(origin, axis, source, self.time_seconds)
        if source == "sword" and self.slashes_visible:
            self.slashes.spawn(origin, axis, cut_axis, FINISHER_SLASH_SIZE * scale, heavy, self.time_seconds)

    @property
    def contact_active(self):
        contact = self.contact
        return bool(contact.hits or contact.sparks or contact.explosions or contact.melee_impacts)
