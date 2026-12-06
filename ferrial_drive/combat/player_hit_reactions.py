"""적 공격에 HP가 줄어든 플레이어의 장갑 파편·불똥 상태. 판정·피해·렌더러를 소유하지 않는다.

명중 반응의 입자 상태를 근접·원거리별로 한 벌씩 쓴다. 길이는 투영 월드 픽셀, 시간은 초다.
"""

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.gun_hit_reactions import GunHitReactions

KINDS = ("melee", "ranged")


class PlayerHitReactions:
    def __init__(self, settings=None):
        settings = dict(settings or {})
        unknown = set(settings) - set(KINDS)
        if unknown:
            raise ValueError("플레이어 피격 반응의 알 수 없는 종류다: " + ", ".join(sorted(unknown)))
        self.kinds = {kind: GunHitReactions(settings.get(kind)) for kind in KINDS}

    @property
    def density(self):
        return self.kinds["melee"].density

    @density.setter
    def density(self, value):
        for reactions in self.kinds.values():
            reactions.density = value

    @property
    def active(self):
        return any(reactions.active for reactions in self.kinds.values())

    def reset(self):
        for reactions in self.kinds.values():
            reactions.reset()

    def update(self, delta_seconds):
        for reactions in self.kinds.values():
            reactions.update(delta_seconds)

    def impact(self, kind, contact, incoming, foot, *, y_scale=1.):
        """incoming은 공격이 플레이어로 향하는 화면 방향이다. 파편은 공격이 온 쪽으로 튄다."""
        if kind not in self.kinds:
            kind = "melee"
        away = Vec2(-incoming.x, -incoming.y)
        self.kinds[kind].impact("player", contact, away, foot, y_scale=y_scale)
