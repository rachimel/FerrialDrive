"""대상별 순간 피해 합산·숫자의 자릿수 크기·겹침 없는 배치·표시 수명."""

from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, radians, sin, tan
from random import Random
from typing import Callable
from weakref import ref

from ..animation import ScalarAnimation, smooth_step
from .components import Rect
from .popup_space import PopupSpace


@dataclass(frozen=True)
class DamageVisual:
    amount: int
    x: float
    y: float
    opacity: float
    owner: str = ""
    width_progress: float = 1.0
    height_progress: float = 1.0
    font_scale: float = 1.0


@dataclass
class DamagePopup:
    owner: str
    amount: int
    x: float
    y: float
    animation: ScalarAnimation
    font_scale: float
    width: float
    height: float
    offset_x_range: tuple[float, float]
    immediate_group: object | None = None
    live_group: ref | None = None

    @property
    def bounds(self):
        start, end = self.offset_x_range
        return Rect(self.x - self.width / 2 + start, self.y, self.width + end - start, self.height)


@dataclass
class PendingDamage:
    owner: str
    amount: int
    x: float
    y: float
    ready_seconds: float
    offset_x_range: tuple[float, float]
    direction: tuple[float, float] | None


MAX_DAMAGE_POPUPS = 96
TOTAL_OWNER = "total"


class UltimateDamageGroups:
    """한 시전의 피격 위치를 균등 분할하고 묶음마다 같은 숫자를 갱신한다."""

    def __init__(self, positions, *, damage_per_enemy):
        targets = sorted(positions, key=positions.__getitem__)
        count = min(len(targets), MAX_DAMAGE_POPUPS)
        self.group_by_target = {}
        self.centers = []
        self.maximum_amounts = []
        self.popups = {}
        for group in range(count):
            members = targets[group * len(targets) // count:(group + 1) * len(targets) // count]
            self.group_by_target.update(dict.fromkeys(members, group))
            self.centers.append(tuple(sum(axis) / len(members) for axis in zip(*(positions[t] for t in members))))
            self.maximum_amounts.append(len(members) * damage_per_enemy)

    def show(self, numbers, amounts):
        numbers.make_room(sum(group not in self.popups for group in amounts))
        for group, amount in amounts.items():
            popup = self.popups.get(group)
            if popup is None:
                x, y = self.centers[group]
                popup = numbers.create_group_popup(group, self.maximum_amounts[group], x, y)
                popup.live_group = ref(self)
                self.popups[group] = popup
            popup.amount += amount
            popup.font_scale = numbers.digit_scale(popup.amount)

    def finish(self):
        for popup in self.popups.values():
            popup.live_group = None


class DamageNumbers:
    def __init__(self, duration_seconds: float, scatter_x_pixels: float, scatter_y_pixels: float,
                 *, measure_text: Callable[[str], tuple[float, float]],
                 digit_scales=(1.0,), gap_pixels=6, overall_scale=1.0,
                 cone_half_angle_degrees=45.0, spawn_min_radius_pixels=48.0, spawn_max_radius_pixels=84.0,
                 cone_expand_hits=4,
                 width_expand_seconds: float = 0.10, height_expand_seconds: float = 0.12,
                 accumulation_seconds: float = 0.0, total_offset_pixels=(120.0, -130.0)):
        if not isfinite(duration_seconds) or duration_seconds <= 0:
            raise ValueError("피해 숫자 표시 시간은 양수인 초 단위 값이어야 한다.")
        if not all(isfinite(value) and value >= 0 for value in (scatter_x_pixels, scatter_y_pixels)):
            raise ValueError("피해 숫자 분산 범위는 0 이상의 유한한 픽셀 값이어야 한다.")
        if not all(isfinite(value) and value >= 0 for value in
                   (width_expand_seconds, height_expand_seconds)):
            raise ValueError("피해 숫자 펼침 시간은 0 이상의 유한한 초 단위 값이어야 한다.")
        if 2 * (width_expand_seconds + height_expand_seconds) >= duration_seconds:
            raise ValueError("피해 숫자 등장·퇴장 시간의 합은 전체 표시 시간보다 짧아야 한다.")
        digit_scales = tuple(digit_scales)
        if not digit_scales or not all(isfinite(value) and value > 0 for value in digit_scales):
            raise ValueError("피해 숫자 자릿수 배율은 양수인 유한한 값이어야 한다.")
        if any(first > second for first, second in zip(digit_scales, digit_scales[1:])):
            raise ValueError("피해 숫자의 자릿수가 늘어날 때 배율이 줄어들 수 없다.")
        if not isfinite(gap_pixels) or gap_pixels < 0:
            raise ValueError("피해 숫자 간격은 0 이상의 유한한 픽셀 값이어야 한다.")
        if not isfinite(overall_scale) or overall_scale <= 0:
            raise ValueError("피해 숫자 전체 배율은 양수인 유한한 값이어야 한다.")
        if not isfinite(cone_half_angle_degrees) or not 0 < cone_half_angle_degrees < 90:
            raise ValueError("피해 숫자 부채꼴의 반각은 0도 초과 90도 미만이어야 한다.")
        if type(cone_expand_hits) is not int or cone_expand_hits < 2:
            raise ValueError("피해 숫자 부채꼴이 완전히 넓어지는 적중 횟수는 2 이상의 정수여야 한다.")
        if (not all(isfinite(value) for value in (spawn_min_radius_pixels, spawn_max_radius_pixels))
                or not 0 <= spawn_min_radius_pixels <= spawn_max_radius_pixels):
            raise ValueError("피해 숫자 생성 반경은 0 이상의 최소·최대 픽셀 값이어야 한다.")
        if not callable(measure_text):
            raise ValueError("실제 표시 글꼴의 크기를 측정하는 함수가 필요하다.")
        if not isfinite(accumulation_seconds) or accumulation_seconds < 0:
            raise ValueError("피해 합산 구간은 0 이상의 유한한 초 단위 값이어야 한다.")
        if len(total_offset_pixels) != 2 or not all(isfinite(value) for value in total_offset_pixels):
            raise ValueError("합계 숫자의 플레이어 기준 위치는 유한한 두 픽셀 값이어야 한다.")
        self.total_offset_pixels = tuple(total_offset_pixels)
        self.single = False
        self.total: DamagePopup | None = None
        self.accumulation_seconds = accumulation_seconds
        self.elapsed_seconds = 0.0
        self.pending: dict[str, PendingDamage] = {}
        self.duration_seconds = duration_seconds
        self.width_expand_seconds = width_expand_seconds
        self.height_expand_seconds = height_expand_seconds
        self.scatter_x_pixels = scatter_x_pixels
        self.scatter_y_pixels = scatter_y_pixels
        self.measure_text = measure_text
        self.digit_scales = digit_scales
        self.gap_pixels = gap_pixels
        self.overall_scale = overall_scale
        self.cone_half_angle = radians(cone_half_angle_degrees)
        self.cone_expand_hits = cone_expand_hits
        self._directed_hit_counts: dict[str, int] = {}
        self.spawn_min_radius_pixels = spawn_min_radius_pixels
        self.spawn_max_radius_pixels = spawn_max_radius_pixels
        self.random = Random()
        self.popups: list[DamagePopup] = []
        self.space = PopupSpace()
        self.immediate = {}
        self.space_dirty = False

    def add(self, owner: str, amount: int, x: float, y: float, *, offset_x_range=(0.0, 0.0),
            direction: tuple[float, float] | None = None, immediate_group=None):
        """방향은 화면 기준 오른쪽 +X·아래쪽 +Y이며 연속 적중은 owner별로 센다."""
        if type(amount) is not int:
            raise ValueError("피해량은 정수여야 한다.")
        if amount <= 0:
            return
        if not all(isfinite(value) for value in (x, y)):
            raise ValueError("피격 좌표는 유한한 픽셀 값이어야 한다.")
        if (len(offset_x_range) != 2 or not all(isfinite(value) for value in offset_x_range)
                or offset_x_range[0] > offset_x_range[1]):
            raise ValueError("장면 이동 범위는 순서가 맞는 유한한 두 픽셀 값이어야 한다.")
        if direction is not None:
            if len(direction) != 2 or not all(isfinite(value) for value in direction):
                raise ValueError("피해 숫자 공격 방향은 유한한 2차원 벡터여야 한다.")
            length = hypot(*direction)
            if not isfinite(length) or length == 0:
                raise ValueError("피해 숫자 공격 방향은 길이가 0이 아닌 유한한 벡터여야 한다.")
        if immediate_group is not None:
            self._add_immediate(owner, amount, x, y, offset_x_range, direction, immediate_group)
            return
        if self.accumulation_seconds > 0:
            pending = self.pending.get(owner)
            if pending is None:
                self.pending[owner] = PendingDamage(owner, amount, x, y,
                    self.elapsed_seconds + self.accumulation_seconds, tuple(offset_x_range),
                    tuple(direction) if direction is not None else None)
            else:
                # 첫 명중의 마감과 위치를 고정해 연사 중에도 표시를 계속 미루지 않는다.
                pending.amount += amount
            return
        if self.make_room(1):
            self._create_popup(owner, amount, x, y, offset_x_range, direction)

    def set_single(self, single):
        """표시 방식이 바뀌면 이전 방식의 숫자를 지운다."""
        if single != self.single:
            self.single = single
            self.clear()

    def add_total(self, amount):
        """적에게 준 피해를 숫자 하나에 누적한다. 재적중은 수명을 갱신하고 사라진 뒤에는 새로 센다."""
        if amount <= 0:
            return
        total = self.total
        if total is None:
            # 좌표는 플레이어 화면 위치에서의 간격이며 표시하는 쪽이 플레이어 위치를 더한다.
            total = self.total = DamagePopup(TOTAL_OWNER, 0, *self.total_offset_pixels,
                ScalarAnimation(0, 1, self.duration_seconds), 1.0, 0, 0, (0, 0))
        else:
            total.animation.elapsed_seconds = min(total.animation.elapsed_seconds,
                self.width_expand_seconds + self.height_expand_seconds)
        total.amount += amount
        total.font_scale = self.digit_scale(total.amount)

    def make_room(self, count):
        """오래된 숫자부터 지워 자리를 비우고 만들 수 있는 개수를 반환한다. 갱신 중인 묶음은 남긴다."""
        excess = len(self.popups) + count - MAX_DAMAGE_POPUPS
        if excess > 0:
            idle = [popup for popup in self.popups
                    if popup.live_group is None or popup.live_group() is None]
            idle.sort(key=lambda popup: popup.animation.elapsed_seconds, reverse=True)
            removed = {id(popup) for popup in idle[:excess]}
            if removed:
                self.popups = [popup for popup in self.popups if id(popup) not in removed]
                self._rebuild_space()
        return max(0, min(count, MAX_DAMAGE_POPUPS - len(self.popups)))

    def _add_immediate(self, owner, amount, x, y, offset_x_range, direction, group):
        key = owner, id(group)
        index = self.immediate.get(key)
        if index is not None:
            popup = self.popups[index]
            amount += popup.amount
            scale, width, height = self._popup_metrics(amount)
            if scale == popup.font_scale and width <= popup.width and height <= popup.height:
                popup.amount = amount
                return
            # 커진 숫자는 새 자리를 예약하고 이전 예약은 다음 수명 갱신에서 회수한다.
        elif not self.make_room(1):
            return
        popup = self._create_popup(owner, amount, x, y, offset_x_range, direction)
        if index is None:
            self.immediate[key] = len(self.popups) - 1
        else:
            self.popups[index] = self.popups.pop()
            self.space_dirty = True
        popup.immediate_group = group
        popup.animation.update(self.width_expand_seconds + self.height_expand_seconds)

    def digit_scale(self, amount):
        return self.overall_scale * self.digit_scales[min(len(str(amount)), len(self.digit_scales)) - 1]

    def _popup_metrics(self, amount):
        text = str(amount)
        scale = self.digit_scale(amount)
        width, height = self.measure_text(text)
        if not all(isfinite(value) and value > 0 for value in (width, height)):
            raise ValueError("피해 숫자의 측정 크기는 양수인 유한한 픽셀 값이어야 한다.")
        return scale, width * scale, height * scale

    def create_group_popup(self, group, maximum, x, y):
        """밀집한 묶음은 인접 열의 빈 높이를 비교해 최종 자릿수의 공간을 한 번 확보한다."""
        scale, width, height = self._popup_metrics(maximum)
        gap = self.gap_pixels
        best = None
        for column in (0, -1, 1, -2, 2, -3, 3):
            cx = x + column * (width + gap)
            top = y - height
            limits = self.space.limits(cx, top, width, height, gap)
            if limits:
                top = limits[0]
            candidate = ((cx - x) ** 2 + (top + height - y) ** 2, cx, top)
            if best is None or candidate[0] < best[0]:
                best = candidate
            if candidate[0] == 0:
                break
        _, cx, top = best
        animation = ScalarAnimation(0, 1, self.duration_seconds)
        animation.update(self.width_expand_seconds + self.height_expand_seconds)
        popup = DamagePopup(f"ultimate:{group}", 0, cx, top, animation, scale, width, height, (0, 0))
        self.popups.append(popup)
        self.space.add(popup.bounds)
        return popup

    def _create_popup(self, owner, amount, x, y, offset_x_range, direction):
        scale, width, height = self._popup_metrics(amount)
        start, end = offset_x_range
        # 장면 전환 때 플레이어는 고정되고 타겟 숫자는 이동하므로 이동 폭도 예약한다.
        center_offset = (start + end) / 2
        if direction is None:
            x += self.random.uniform(-self.scatter_x_pixels, self.scatter_x_pixels)
            y += self.random.uniform(-self.scatter_y_pixels, self.scatter_y_pixels)
            x, y = self._vacant_position(x + center_offset, y, width + end - start, height)
        else:
            length = hypot(*direction)
            unit = (direction[0] / length, direction[1] / length)
            hit_count = self._directed_hit_counts.get(owner, 0)
            spread = self.cone_half_angle * min(1.0, hit_count / (self.cone_expand_hits - 1))
            x, y = self._vacant_cone_position(x + center_offset, y, width + end - start, height, unit, spread)
            self._directed_hit_counts[owner] = min(hit_count + 1, self.cone_expand_hits - 1)
        x -= center_offset
        popup = DamagePopup(owner, amount, x, y,
                            ScalarAnimation(0, 1, self.duration_seconds), scale, width, height, (start, end))
        self.popups.append(popup)
        self.space.add(popup.bounds)
        return popup

    def _vacant_cone_position(self, origin_x, origin_y, width, height, direction, spread):
        """중심 배치각을 점차 넓히고, 완성 크기는 최대 부채꼴 안에서 기존 숫자를 피한다."""
        gap = self.gap_pixels
        dx, dy = direction
        tangent = tan(self.cone_half_angle)
        forward = abs(dx) * width / 2 + abs(dy) * height / 2
        sideways = abs(dy) * width / 2 + abs(dx) * height / 2
        radius = max(self.random.uniform(self.spawn_min_radius_pixels, self.spawn_max_radius_pixels),
                     forward + sideways / tangent + gap + 1e-6)
        angle = atan2(dy, dx)
        offset = self.random.uniform(-spread, spread)
        # 회전한 사각형의 네 모서리를 포함하는 두 반평면을 중심에서 검사한다.
        planes = ((dx * tangent + dy, dy * tangent - dx),
                  (dx * tangent - dy, dy * tangent + dx))
        rays = []
        for delta in dict.fromkeys((offset, 0., -spread / 2, spread / 2, -spread / 4, spread / 4)):
            ux, uy = cos(angle + delta), sin(angle + delta)
            minimum = 0.
            for a, b in planes:
                slope = a * ux + b * uy
                if slope <= 0:
                    minimum = float("inf")
                    break
                minimum = max(minimum, (abs(a) * width + abs(b) * height) / (2 * slope))
            rays.append((ux, uy, minimum))
        step = max(16., height + gap, width / 2 + gap)
        for ring in range(48):
            distance = radius + step * ring
            for ux, uy, minimum in rays:
                if distance < minimum:
                    continue
                cx = origin_x + ux * distance
                top = origin_y + uy * distance - height / 2
                if not self.space.blocked(cx, top, width, height, gap):
                    return cx, top
        # 조밀하면 중심 축을 따라 전체 예약 영역 바깥으로 한 번에 이동한다.
        left, top, right, bottom = self.space.bounds
        if abs(dx) >= abs(dy):
            edge = right + width / 2 + gap if dx > 0 else left - width / 2 - gap
            distance = (edge - origin_x) / dx
        else:
            edge = bottom + height / 2 + gap if dy > 0 else top - height / 2 - gap
            distance = (edge - origin_y) / dy
        distance = max(radius, distance + 1e-6)
        return origin_x + dx * distance, origin_y + dy * distance - height / 2

    def _vacant_position(self, x, y, width, height):
        limits = self.space.limits(x, y, width, height, self.gap_pixels)
        if limits is None:
            return x, y
        up, down, left, right = limits
        return min(((x, up), (x, down), (left, y), (right, y)),
                   key=lambda point: (point[0] - x) ** 2 + (point[1] - y) ** 2)

    def _rebuild_space(self):
        self.space = PopupSpace()
        self.space_dirty = False
        self.immediate.clear()
        for index, popup in enumerate(self.popups):
            self.space.add(popup.bounds)
            if popup.immediate_group is not None:
                self.immediate[popup.owner, id(popup.immediate_group)] = index

    def update(self, delta_seconds, *, accumulation_delta_seconds=None):
        """표시 애니메이션 시간과 실제 초 기준 피해 합산 시간을 구분한다."""
        if not isfinite(delta_seconds) or delta_seconds < 0:
            raise ValueError("피해 숫자 갱신 시간은 0 이상의 유한한 초 단위 값이어야 한다.")
        if accumulation_delta_seconds is None:
            accumulation_delta_seconds = delta_seconds
        if not isfinite(accumulation_delta_seconds) or accumulation_delta_seconds < 0:
            raise ValueError("피해 합산 갱신 시간은 0 이상의 유한한 초 단위 값이어야 한다.")
        self.elapsed_seconds += accumulation_delta_seconds
        self._advance_popups(delta_seconds)
        if self.total is not None:
            self.total.animation.update(delta_seconds)
            if self.total.animation.finished:
                self.total = None
        self._release_pending(delta_seconds, accumulation_delta_seconds)
        self._prune_hit_counts()

    def _advance_popups(self, delta_seconds):
        for popup in self.popups:
            if popup.live_group is not None and popup.live_group() is not None:
                continue
            popup.animation.update(delta_seconds)
        remaining = [popup for popup in self.popups if not popup.animation.finished]
        if self.space_dirty or len(remaining) != len(self.popups):
            self.popups = remaining
            self._rebuild_space()

    def _release_pending(self, delta_seconds, accumulation_delta_seconds):
        animation_speed = delta_seconds / accumulation_delta_seconds if accumulation_delta_seconds else 1
        due = []
        for owner, pending in list(self.pending.items()):
            if self.elapsed_seconds + 1e-9 < pending.ready_seconds:
                continue
            del self.pending[owner]
            overdue = max(0, self.elapsed_seconds - pending.ready_seconds) * animation_speed
            if overdue < self.duration_seconds:
                due.append((pending, overdue))
        if not due:
            return
        # 한 프레임의 초과분은 만들지 않고 나중에 시작한 묶음을 남긴다.
        slots = self.make_room(min(len(due), MAX_DAMAGE_POPUPS))
        for pending, overdue in due[len(due) - slots:]:
            self._create_popup(pending.owner, pending.amount, pending.x, pending.y,
                               pending.offset_x_range, pending.direction)
            self.popups[-1].animation.update(overdue)

    def _prune_hit_counts(self):
        if not self._directed_hit_counts:
            return
        active_owners = {popup.owner for popup in self.popups} | self.pending.keys()
        self._directed_hit_counts = {owner: count for owner, count in self._directed_hit_counts.items()
                                    if owner in active_owners}

    def clear(self, owner: str | None = None):
        if owner is None:
            self.popups.clear()
            self.pending.clear()
            self.total = None
            self.elapsed_seconds = 0.0
            self._directed_hit_counts.clear()
        else:
            self.popups = [popup for popup in self.popups if popup.owner != owner]
            self.pending.pop(owner, None)
            self._directed_hit_counts.pop(owner, None)
        self._rebuild_space()

    @property
    def visuals(self) -> tuple[DamageVisual, ...]:
        visuals = []
        popups = self.popups if self.total is None else (*self.popups, self.total)
        for popup in popups:
            elapsed = popup.animation.elapsed_seconds
            # 남은 시간을 같은 펼침 곡선에 넣어 세로→가로 순서로 되감는다.
            phase_seconds = min(elapsed, self.duration_seconds - elapsed)
            width = (smooth_step(phase_seconds / self.width_expand_seconds)
                     if self.width_expand_seconds > 0 else 1.0)
            if phase_seconds < self.width_expand_seconds:
                height = 0.0
            else:
                height = (smooth_step((phase_seconds - self.width_expand_seconds) / self.height_expand_seconds)
                          if self.height_expand_seconds > 0 else 1.0)
            visuals.append(DamageVisual(popup.amount, popup.x, popup.y, 1.0, popup.owner,
                                        width, height, popup.font_scale))
        return tuple(visuals)
