"""실제 검날 궤적의 Trail·에너지별 판정 면·전신 잔상. 창과 입력을 소유하지 않는다."""

from bisect import bisect_right
from dataclasses import dataclass
from math import ceil, cos, isfinite, pi, sin, sqrt

import numpy as np

from ferrial_drive.rendering.motion_vectors import target_phase
from ferrial_drive.rendering.part_metadata import PackedTrackRows
from ferrial_drive.rendering.part_metadata_archive import read_track_metadata
from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from .geometry import Capsule, Vec2, bounding_capsule, capsule_touches_circle, convex_hull, moving_circle_touches_polygon
from .sword_contact import SwordContactEffects


def camera_root(camera):
    """Unreal 직교 카메라의 지면 root를 원본 이미지 왼쪽 위 좌표로 투영한다."""
    forward = [b - a for a, b in zip(camera["position"], camera["target"])]
    length = sqrt(sum(v * v for v in forward))
    forward = [v / length for v in forward]
    right = [-forward[1], forward[0], 0]
    length = sqrt(sum(v * v for v in right))
    right = [v / length for v in right]
    up = [forward[1] * right[2] - forward[2] * right[1],
          forward[2] * right[0] - forward[0] * right[2],
          forward[0] * right[1] - forward[1] * right[0]]
    width, height = camera.get("size", [768, 768])
    scale = width / camera["width_cm"]
    offset = [-v for v in camera["target"]]
    return Vec2(width / 2 + sum(a * b for a, b in zip(offset, right)) * scale,
                height / 2 - sum(a * b for a, b in zip(offset, up)) * scale)


class BladeTrajectory:
    def __init__(self, clips):
        if not clips or any(not self._valid_times(rows) for rows in clips.values()):
            raise ValueError("검 궤적은 클립마다 시간 순서의 표본 두 개 이상이 필요하다.")
        self.clips = clips

    @staticmethod
    def _valid_times(rows):
        if len(rows) < 2:
            return False
        if isinstance(rows, PackedTrackRows):
            return all(rows.time_at(i - 1) < rows.time_at(i) for i in range(1, len(rows)))
        return not any(a[0] >= b[0] for a, b in zip(rows, rows[1:]))

    @classmethod
    def load(cls, path):
        data = read_track_metadata(path)
        if data.get("type") in ("sword_trail_sample", "sword_blade_projection"):
            return cls({name: rows if isinstance(rows, PackedTrackRows) else
                        [(row["time_seconds"], Vec2(*row["root"]), Vec2(*row["tip"]))
                               for row in rows] for name, rows in data["clips"].items()})
        clips = {}
        for clip in data["clips"]:
            rows = [row for row in data["samples"] if row["clip_index"] == clip["index"]]
            for direction, camera in data["cameras"].items():
                origin = camera_root(camera)
                clips[f"combo_{clip['index']:02}/{direction}"] = [
                    (row["clip_time_seconds"],
                     Vec2(*row["screen_top_left_px"][direction]["cutting_edge_root"]) - origin,
                     Vec2(*row["screen_top_left_px"][direction]["cutting_edge_tip"]) - origin)
                    for row in rows]
        return cls(clips)

    def pose(self, name, seconds, scale, reach_scale):
        rows = self.clips[name]
        if isinstance(rows, PackedTrackRows):
            next_index = bisect_right(range(len(rows)), seconds, key=rows.time_at)
            index = max(0, min(len(rows) - 2, next_index - 1))
            a, b = [(row["time_seconds"], Vec2(*row["root"]), Vec2(*row["tip"]))
                    for row in rows[index:index + 2]]
        else:
            index = max(0, min(len(rows) - 2, bisect_right(rows, seconds, key=lambda row: row[0]) - 1))
            a, b = rows[index:index + 2]
        fraction = max(0, min(1, (seconds - a[0]) / max(1e-9, b[0] - a[0])))
        root = (a[1] + (b[1] - a[1]) * fraction) * scale
        tip = (a[2] + (b[2] - a[2]) * fraction) * scale
        return root, root + (tip - root) * reach_scale


@dataclass(frozen=True)
class SwordSection:
    vertices: tuple
    root_a: Vec2
    tip_a: Vec2
    root_b: Vec2
    tip_b: Vec2
    created_seconds: float
    lifetime_seconds: float
    strike_id: int
    energy_level: int
    hit_vertices: tuple
    chevron: tuple = ()
    hit_capsule: Capsule | None = None
    color: str | None = None


@dataclass(frozen=True)
class AttackEcho:
    clip_name: str
    elapsed_seconds: float
    position_m: tuple
    created_seconds: float
    lifetime_seconds: float
    opacity: float
    tint: tuple = (1, 1, 1)
    tint_mix: float = 0
    pose_clip_name: str | None = None


@dataclass(frozen=True)
class SwordTarget:
    target_id: str
    center: Vec2
    radius_pixels: float
    material: str = "generic"
    position_m: tuple[float, float] | None = None
    eid: int | None = None

    @property
    def center_xy(self):
        return self.center.x, self.center.y

    def __post_init__(self):
        if self.position_m is not None and (len(self.position_m) != 2 or not all(map(isfinite, self.position_m))):
            raise ValueError("표적의 지면 위치는 유한한 2차원 미터 좌표여야 한다.")


@dataclass(frozen=True)
class BodyWind:
    center: Vec2
    arc: tuple
    energy_level: int
    radius_pixels: float
    band_width_pixels: float

    @property
    def triangles(self):
        return tuple((self.center, first, second) for first, second in zip(self.arc, self.arc[1:]))


def body_wind_sector(center, direction, settings, energy_level):
    """등 뒤의 열린 부채꼴을 닫지 않고 나머지를 삼각형으로 나눈다."""
    scales = settings.get("level_scales", (1, 1.25, 1.5))
    if (type(energy_level) is not int or not 1 <= energy_level <= 3 or len(scales) != 3
            or not all(isfinite(value) and value > 0 for value in scales)):
        raise ValueError("몸 주변 검풍은 에너지 1~3의 양수 크기 배율이 필요하다.")
    scale = scales[energy_level - 1]
    radius = settings.get("radius_pixels", 96) * scale
    band_width = settings.get("band_width_pixels", 18) * scale
    half_angle = settings.get("rear_half_angle_degrees", 30)
    segments = settings.get("segments", 30)
    offset = settings.get("center_offset_pixels", (0, -80))
    if (not isfinite(radius) or radius <= 0 or not isfinite(band_width) or not 0 < band_width <= radius
            or not isfinite(half_angle) or not 0 < half_angle < 180
            or type(segments) is not int or segments < 3 or len(offset) != 2
            or not all(isfinite(value) for value in offset)):
        raise ValueError("몸 주변 검풍의 반경·후방 제외 각도·분할 오류")
    center = center + Vec2(*offset)
    facing = SCREEN_DIRECTIONS.index(direction) * pi / 4
    start = facing - pi + half_angle * pi / 180
    sweep = 2 * pi - 2 * half_angle * pi / 180
    arc = tuple(center + Vec2(cos(start + sweep * i / segments), sin(start + sweep * i / segments)) * radius
                for i in range(segments + 1))
    return BodyWind(center, arc, energy_level, radius, band_width)


# 표적이 이 수 이상일 때만 AABB 사전 필터를 numpy로 벡터화한다. 그보다 적으면 배열 생성과 numpy 호출의
# 고정 비용이 파이썬 루프보다 커질 수 있어 기존 루프를 쓴다. 값은 추정이며 실측하지 않았다.
VECTOR_FILTER_MIN_TARGETS = 32


class TargetBoundsFilter:
    """한 번의 update 안에서 표적 좌표·반경 배열을 늦게 한 번만 만들어 AABB 후보를 고른다.

    update 호출 중에는 표적이 움직이지 않으므로 서브스텝마다 다시 만들지 않는다.
    후보는 원래 targets 순서를 유지하며, 기존 루프의 AABB 제외 식과 같은 float64 비교를 쓴다.
    """

    def __init__(self, targets):
        self.targets = targets
        self.vectorized = isinstance(targets, (list, tuple)) and len(targets) >= VECTOR_FILTER_MIN_TARGETS
        self._arrays = None

    def _xy_radius(self):
        if self._arrays is None:
            targets = self.targets
            xy = np.array([t.center_xy for t in targets], dtype=np.float64).reshape(-1, 2)
            radii = np.array([t.radius_pixels for t in targets], dtype=np.float64)
            self._arrays = xy[:, 0], xy[:, 1], radii
        return self._arrays

    def _outside(self, bounds):
        xs, ys, radii = self._xy_radius()
        return ((xs + radii < bounds[0]) | (ys + radii < bounds[1])
                | (xs - radii > bounds[2]) | (ys - radii > bounds[3]))

    def candidates(self, bounds_list):
        """주어진 경계 중 하나라도 통과하는 표적을 원래 순서로 돌려준다. 소규모면 표적 전체를 돌려준다."""
        if not self.vectorized:
            return self.targets
        passed = ~self._outside(bounds_list[0])
        for bounds in bounds_list[1:]:
            passed |= ~self._outside(bounds)
        targets = self.targets
        return [targets[i] for i in np.flatnonzero(passed).tolist()]


class SwordEffects:
    def __init__(self, trajectory, settings, *, scale, project, easing="accelerate", y_pixels_per_meter=1,
                 hitbox_type="polygon"):
        if hitbox_type not in ("polygon","capsule"):
            raise ValueError("근접 판정은 polygon 또는 capsule이다.")
        self.hitbox_type = hitbox_type
        self.trajectory, self.settings = trajectory, settings
        self.scale, self.project, self.easing = scale, project, easing
        self.y_pixels_per_meter = y_pixels_per_meter
        self.profiles = settings["levels"]
        if (len(self.profiles) != 3 or any(
                not isfinite(p["reach_scale"]) or p["reach_scale"] <= 0
                or not isfinite(p["trail_seconds"]) or p["trail_seconds"] <= 0
                or type(p["echo_count"]) is not int or p["echo_count"] < 0
                or p["echo_seconds"] <= 0 or p["echo_interval_seconds"] <= 0
                or not 0 <= p["echo_opacity"] <= 1
                or not 0 <= p.get("echo_tint_mix", 0) <= 1 for p in self.profiles)):
            raise ValueError("검 효과는 양수 범위·수명의 에너지 1~3 프로필이 필요하다.")
        if (not isfinite(settings["sample_seconds"]) or settings["sample_seconds"] <= 0
                or type(settings["max_sections"]) is not int or settings["max_sections"] <= 0
                or not isfinite(y_pixels_per_meter) or y_pixels_per_meter <= 0
                or settings.get("hit_y_margin_m", 0) < 0):
            raise ValueError("검 효과 표본 간격·상한·투영 배율은 양수이며 Y 여유는 0 이상이어야 한다.")
        subdivisions = settings.get("trail_render_subdivisions", 3)
        if type(subdivisions) is not int or not 1 <= subdivisions <= 3:
            raise ValueError("검 Trail 표시 분할 수는 1~3 정수다.")
        self.contact_effects = SwordContactEffects(settings["contact_effects"]) if "contact_effects" in settings else None
        self.reset()

    def reset(self):
        self.time_seconds = 0
        self.sections, self.hit_sections, self.echoes, self.hits = [], [], [], []
        self.hit_contacts = {}
        self._hit_strike_id, self._hit_targets = None, set()
        self._next_echo_seconds = 0
        self.body_winds = []
        self.last_collision_checks = 0
        if self.contact_effects:
            self.contact_effects.reset()

    def active_windows(self, clip_name):
        """타격 번호의 유효 위상 구간 목록. 설정은 [시작, 끝] 하나 또는 그 목록이다."""
        windows = self.settings["active_phase_windows"][int(clip_name[6:8]) - 1]
        return [tuple(windows)] if not isinstance(windows[0], (list, tuple)) else [tuple(w) for w in windows]

    def _windows(self, step):
        result = []
        for low, high in self.active_windows(step.clip_name):
            bounds = []
            for boundary in (low, high):
                a, b = 0.0, 1.0
                for _ in range(24):
                    middle = (a + b) / 2
                    if target_phase(middle, easing=self.easing) < boundary:
                        a = middle
                    else:
                        b = middle
                bounds.append((a + b) / 2 * step.duration_seconds)
            result.append(tuple(bounds))
        return result

    def swap_trail(self, clip_name, start_seconds, end_seconds, position_m, energy_level, color, *, trajectory=None):
        """발검·납도 궤적의 표시 면을 기존 Trail로 만들고 카운터 판정에 반환한다."""
        profile = self.profiles[energy_level - 1]
        origin = Vec2(*self.project(position_m))
        trajectory = trajectory or self.trajectory
        blade_samples = []
        for time in (start_seconds, end_seconds):
            try:
                root, tip = trajectory.pose(clip_name, time, self.scale, profile["reach_scale"])
            except KeyError:
                return ()
            blade_samples.extend((root + origin, tip + origin))
        root_a, tip_a, root_b, tip_b = blade_samples
        blade = tip_b - root_b
        side = Vec2(-blade.y, blade.x).normalized(Vec2(0, 1)) * self.settings["half_width_pixels"]
        vertices = convex_hull([point + offset for point in blade_samples for offset in (side, side * -1)])
        if len(vertices) < 3:
            return ()
        self.sections.append(SwordSection(vertices, root_a, tip_a, root_b, tip_b, self.time_seconds,
                                         profile["trail_seconds"], -1, energy_level, (), color=color))
        return vertices

    def update(self, seconds, steps, energy_level, targets=(), *, energy_color=None, trail_color=None, reach_multiplier=1):
        if not isfinite(reach_multiplier) or reach_multiplier <= 0:
            raise ValueError("검 범위 배율은 양수 유한값이어야 한다.")
        if not isfinite(seconds) or seconds < 0 or type(energy_level) is not int or not 1 <= energy_level <= 3:
            raise ValueError("시간은 0 이상의 유한값, 에너지 레벨은 1~3 정수여야 한다.")
        profile = self.profiles[energy_level - 1]
        energy_color = energy_color or profile.get("color", "#9DDFEA")
        trail_color = trail_color or energy_color
        tint = tuple(int(energy_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        frame_start = self.time_seconds
        self.time_seconds += seconds
        self.last_collision_checks = 0
        self.hit_sections, self.hits = [], []
        self.hit_contacts.clear()
        self.body_winds = []
        cursor = 0
        bounds_filter = TargetBoundsFilter(targets)
        for step in steps:
            # 한 타격에 유효 구간이 여러 개면 구간마다 같은 적을 다시 맞힐 수 있다.
            for window_index, (window_start, window_end) in enumerate(self._windows(step)):
                low, high = max(step.start_seconds, window_start), min(step.end_seconds, window_end)
                if high <= low or step.end_seconds <= step.start_seconds:
                    continue
                fraction_a = (low - step.start_seconds) / (step.end_seconds - step.start_seconds)
                fraction_b = (high - step.start_seconds) / (step.end_seconds - step.start_seconds)
                count = max(1, ceil((fraction_b - fraction_a) * step.real_seconds / self.settings["sample_seconds"]))
                previous = None
                for index in range(count + 1):
                    fraction = fraction_a + (fraction_b - fraction_a) * index / count
                    elapsed = step.start_seconds + (step.end_seconds - step.start_seconds) * fraction
                    position = tuple(a + (b - a) * fraction for a, b in zip(step.start_position_m, step.end_position_m))
                    origin = Vec2(*self.project(position))
                    source_seconds = target_phase(elapsed / step.duration_seconds, easing=self.easing) * step.duration_seconds
                    reach = profile["reach_scale"] * reach_multiplier * (self.settings.get("dash_reach_scale", 1) if step.dash else 1)
                    root, tip = self.trajectory.pose(step.clip_name, source_seconds, self.scale, reach)
                    root, tip = root + origin, tip + origin
                    created = frame_start + cursor + fraction * step.real_seconds
                    if previous is not None:
                        before_root, before_tip = previous
                        normal = Vec2(-(tip - root).y, (tip - root).x).normalized() * self.settings["half_width_pixels"]
                        points = [p + offset for p in (before_root, before_tip, root, tip)
                                  for offset in (normal, normal * -1)]
                        chevron = ()
                        if step.clip_name.split("/")[0] in self.settings.get("thrust_motions", ("combo_03",)):
                            for base, end in ((before_root, before_tip), (root, tip)):
                                axis = end - base
                                width = (axis.length * self.settings.get("thrust_width_ratio", 0.25)
                                         / (2 * self.profiles[0]["reach_scale"]))
                                side = Vec2(-axis.y, axis.x).normalized(Vec2(0, 1)) * width
                                back = end - axis * 0.35
                                wings = (back + side, end, back - side)
                                points.extend(wings)
                            chevron = wings
                        margin_m = (self.settings.get("capsule_margin_m",self.settings.get("hit_y_margin_m",0))
                                    if self.hitbox_type == "capsule" else self.settings.get("hit_y_margin_m",0))
                        margin_pixels = margin_m*self.y_pixels_per_meter
                        capsule = None
                        if self.hitbox_type == "capsule":
                            axis_start = Vec2((before_root.x+root.x)*.5,(before_root.y+root.y)*.5)
                            axis_end = Vec2((before_tip.x+tip.x)*.5,(before_tip.y+tip.y)*.5)
                            capsule = bounding_capsule(points,axis_start,axis_end,margin_pixels)
                            vertices,hit_vertices = tuple(points),()
                        else:
                            vertices = convex_hull(points)
                            margin = Vec2(0,margin_pixels)
                            hit_vertices = convex_hull([p+offset for p in vertices for offset in (margin,margin*-1)])
                        section = SwordSection(vertices, before_root, before_tip, root, tip, created,
                                               profile["trail_seconds"], step.strike_id, energy_level, hit_vertices, chevron,capsule,
                                               color=trail_color)
                        self.sections.append(section)
                        self.hit_sections.append(section)
                        if self._hit_strike_id != (step.strike_id, window_index):
                            self._hit_strike_id, self._hit_targets = (step.strike_id, window_index), set()
                        if capsule is not None:
                            bounds = (min(capsule.start.x, capsule.end.x) - capsule.radius,
                                      min(capsule.start.y, capsule.end.y) - capsule.radius,
                                      max(capsule.start.x, capsule.end.x) + capsule.radius,
                                      max(capsule.start.y, capsule.end.y) + capsule.radius)
                        else:
                            bounds = (min(point.x for point in hit_vertices), min(point.y for point in hit_vertices),
                                      max(point.x for point in hit_vertices), max(point.y for point in hit_vertices))
                        for target in bounds_filter.candidates((bounds,)):
                            if target.target_id in self._hit_targets:
                                continue
                            x, y = target.center_xy
                            radius = target.radius_pixels
                            if (x + radius < bounds[0] or y + radius < bounds[1]
                                    or x - radius > bounds[2] or y - radius > bounds[3]):
                                continue
                            self.last_collision_checks += 1
                            center = target.center
                            contact = (capsule_touches_circle(capsule, center, radius) if capsule else
                                       moving_circle_touches_polygon(center, center, radius, hit_vertices))
                            if contact:
                                self._hit_targets.add(target.target_id)
                                self.hits.append((step.strike_id, target.target_id))
                                # 같은 칼날 지점의 표본 간 변위로 접촉 순간의 진행축을 구한다.
                                blade = tip - root
                                offset = target.center - root
                                length_sq = blade.x * blade.x + blade.y * blade.y
                                blade_fraction = (max(0, min(1, (offset.x * blade.x + offset.y * blade.y) / length_sq))
                                            if length_sq > 1e-9 else 1)
                                point = root + blade * blade_fraction
                                previous_point = before_root + (before_tip - before_root) * blade_fraction
                                normal = point - target.center
                                contact = target.center + normal.normalized() * min(normal.length, target.radius_pixels)
                                self.hit_contacts[(step.strike_id, target.target_id)] = (contact, point - previous_point)
                    if profile["echo_count"] and created + 1e-9 >= self._next_echo_seconds:
                        self.echoes.append(AttackEcho(step.clip_name, elapsed, position, created,
                                                    profile["echo_seconds"], profile["echo_opacity"],
                                                    tint, profile.get("echo_tint_mix", 0),
                                                    (self.trajectory.echo_clip_name(step.clip_name,elapsed)
                                                     if hasattr(self.trajectory,"echo_clip_name") else None)))
                        self._next_echo_seconds = created + profile["echo_interval_seconds"]
                    previous = root, tip
                wind_settings = self.settings.get("body_wind", {})
                if wind_settings.get("enabled", False):
                    origins = [Vec2(*self.project(tuple(a + (b - a) * fraction for a, b in
                               zip(step.start_position_m, step.end_position_m)))) for fraction in (fraction_a, fraction_b)]
                    winds = [body_wind_sector(origin, step.clip_name.rsplit("/", 1)[1], wind_settings, energy_level)
                             for origin in origins]
                    # 이동 중에도 각 삼각형만 쓸어 검사한다. 전체 볼록 외곽은 후방 빈틈을 메우므로 금지한다.
                    if self.hitbox_type == "capsule":
                        swept = []
                        for before,after in zip(winds[0].triangles,winds[1].triangles):
                            a = Vec2((before[0].x+after[0].x)*.5,(before[0].y+after[0].y)*.5)
                            b = Vec2((before[1].x+before[2].x+after[1].x+after[2].x)*.25,
                                     (before[1].y+before[2].y+after[1].y+after[2].y)*.25)
                            swept.append(bounding_capsule(before+after,a,b))
                    else:
                        swept = [convex_hull(before+after) for before,after in zip(winds[0].triangles,winds[1].triangles)]
                    swept_bounds = []
                    for volume in swept:
                        if self.hitbox_type == "capsule":
                            swept_bounds.append((min(volume.start.x, volume.end.x) - volume.radius,
                                                 min(volume.start.y, volume.end.y) - volume.radius,
                                                 max(volume.start.x, volume.end.x) + volume.radius,
                                                 max(volume.start.y, volume.end.y) + volume.radius))
                        else:
                            swept_bounds.append((min(point.x for point in volume), min(point.y for point in volume),
                                                 max(point.x for point in volume), max(point.y for point in volume)))
                    for target in bounds_filter.candidates(swept_bounds) if swept_bounds else ():
                        if target.target_id in self._hit_targets:
                            continue
                        x, y = target.center_xy
                        radius = target.radius_pixels
                        for volume, bounds in zip(swept, swept_bounds):
                            if (x + radius < bounds[0] or y + radius < bounds[1]
                                    or x - radius > bounds[2] or y - radius > bounds[3]):
                                continue
                            self.last_collision_checks += 1
                            center = target.center
                            contact = (capsule_touches_circle(volume, center, radius)
                                       if self.hitbox_type == "capsule" else moving_circle_touches_polygon(
                                           center, center, radius, volume))
                            if contact:
                                self._hit_targets.add(target.target_id)
                                self.hits.append((step.strike_id,target.target_id))
                                break
                    # 끝난 유효 구간의 검풍은 공간에 남기지 않는다.
                    if step.end_seconds <= window_end + 1e-9:
                        self.body_winds = [winds[1]]
                    else:
                        self.body_winds = []
            cursor += step.real_seconds
        self.sections = [s for s in self.sections if self.time_seconds - s.created_seconds < s.lifetime_seconds]
        self.sections = self.sections[-self.settings["max_sections"]:]
        self.echoes = [e for e in self.echoes if self.time_seconds - e.created_seconds < e.lifetime_seconds]
        self.echoes = self.echoes[-profile["echo_count"]:] if profile["echo_count"] else []
        if self.contact_effects:
            self.contact_effects.update(seconds, self.hits, self.sections, targets, energy_level=energy_level)

    def opacity(self, item):
        return max(0, 1 - (self.time_seconds - item.created_seconds) / item.lifetime_seconds)
