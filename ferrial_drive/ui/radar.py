"""화면 밖 적의 방향 표식 계산과 이동 상태별 레이더·미니맵 전환. 입력·렌더러와 독립이다."""

from math import atan2, hypot, tau

from ferrial_drive.animation import ScalarAnimation


def offscreen_sectors(contacts, center, width, height, sector_count):
    """화면 밖 적을 방향 구획마다 하나로 합친다. 거리 한도는 없다.

    반환은 구획 순서의 (화면 가장자리 밖 픽셀 거리, 중심 기준 dx, dy, 적 수)다. 거리와 방향은
    구획에서 화면에 가장 가까운 적의 값이다.
    """
    x, y = center
    sectors = {}
    for contact in contacts:
        if contact.kind != "enemy":
            continue
        screen_x, screen_y = contact.screen_x, contact.screen_y
        over_x = -screen_x if screen_x < 0 else max(0, screen_x - width)
        over_y = -screen_y if screen_y < 0 else max(0, screen_y - height)
        if not over_x and not over_y:
            continue
        dx, dy = screen_x - x, screen_y - y
        if not dx and not dy:
            continue
        sector = int(atan2(dy, dx) / tau % 1 * sector_count) % sector_count
        outside = hypot(over_x, over_y)
        held = sectors.get(sector)
        if held is None:
            sectors[sector] = [outside, dx, dy, 1]
            continue
        held[3] += 1
        if outside < held[0]:
            held[:3] = outside, dx, dy
    return [tuple(sectors[sector]) for sector in sorted(sectors)]


class RadarMotion:
    def __init__(self, settings):
        self.settings = settings
        self.scale = ScalarAnimation(1, 1, 0)
        self.solid_ratio = ScalarAnimation(0, 0, 0)
        self.minimap_range = ScalarAnimation(1, 1, 0)

    def update(self, movement_state, delta_seconds):
        duration = self.settings["transition_seconds"]
        targets = (("scale", self.settings["scale_by_state"][movement_state]),
                   ("solid_ratio", float(movement_state in ("dash", "boost"))),
                   ("minimap_range", self.settings.get("minimap_range_by_state", {}).get(movement_state, 1.0)))
        for name, target in targets:
            animation = getattr(self, name)
            if target != animation.end_value:
                animation = ScalarAnimation(animation.value, target, duration)
                setattr(self, name, animation)
            animation.update(delta_seconds)
