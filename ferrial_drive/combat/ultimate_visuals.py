"""궁극기의 색·선·충격 프레이밍·명중 효과·화면 섬광·돌진 블러 표현.

규칙 상태(시전·피해·정산)는 UltimateCombat과 호출자가 갖는다. 이 객체는 시전마다 정한 표현 색과
충격 프레임만 소유하고, 효과 렌더러·블러 함수는 호출 시 받는다. 창·입력을 소유하지 않는다.
"""

from math import atan2, cos, hypot, radians, sin
from random import Random

from ferrial_drive.animation import smooth_step
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.hit_shockwaves import ENERGY_PARTICLE_LIFETIME_SECONDS
from ferrial_drive.combat.locomotion import direction_name
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.energy import energy_color

LINE_HEIGHT_PIXELS = 54
DEFAULT_SWORD_ANCHOR = (21, -66)


def rgb(color):
    value = color.removeprefix("#")
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))


class UltimateVisuals:
    def __init__(self, level_colors, projection, action_effects, hit_shockwaves, config):
        self.colors = tuple(level_colors) or ("#9DDFEA",)
        self.projection = projection
        self.action_effects = action_effects
        self.hit_shockwaves = hit_shockwaves
        self.impact_shake_pixels = config.get("ultimate_impact_shake_pixels", 72)
        self.orb_reach_multiplier = config.get("ultimate_orb_reach_multiplier", 1.5)
        self.orb_radius_multiplier = config.get("ultimate_orb_radius_multiplier", 2.0)
        self.player_blur = config.get("ultimate_player_blur")
        self.effect_color = self.accent_color = self.colors[0]
        self.impact_frame = None

    def begin(self, level, *, sword_cast, overdrive_red=None):
        """시전 레벨의 효과색을 고른다. Overdrive 검 궁극기는 강조색을 붉게 섞는다."""
        self.effect_color = self.colors[min(level, len(self.colors)) - 1]
        self.accent_color = self.effect_color
        if sword_cast and overdrive_red is not None:
            self.accent_color = energy_color(self.effect_color, overdrive_red, 1)
        self.impact_frame = None

    def line(self, cast):
        return tuple(Vec2(*self.projection.project((point.x, point.y))) + Vec2(0, -LINE_HEIGHT_PIXELS)
                     for point in (cast.area.start, cast.area.end))

    def rail_beam(self, cast, tracks, rail_duration, sprite_scale):
        """사격형 궁극기 빛줄기. 총구 추적이 있으면 시작점을 양손 총구의 중간 위치로 옮긴다."""
        start, end = self.line(cast)
        if tracks:
            direction = direction_name((cast.direction.x, cast.direction.y))
            offset = tracks.sample(f"ultimate_rail/{direction}", rail_duration * .5)
            beam = end - start
            start = Vec2(*self.projection.project((cast.origin.x, cast.origin.y))) + offset * sprite_scale * 2
            end = start + beam
        return start, end

    @staticmethod
    def frame_impact(bounds, window_size):
        """플레이어와 명중 적의 화면 사각형을 함께 담는 카메라 중심과 줌을 정한다."""
        left, top = (min(rect[axis] for rect in bounds) for axis in (0, 1))
        right, bottom = (max(rect[axis] + rect[axis + 2] for rect in bounds) for axis in (0, 1))
        width, height = window_size
        zoom = min(1.05, .84 * width / max(1, right - left), .69 * height / max(1, bottom - top))
        return ((left + right) / 2, (top + bottom) / 2), zoom

    def cut_angle(self, cast):
        dx, dy = self.projection.project((cast.direction.x, cast.direction.y))
        return atan2(dy, dx), (dx, dy)

    def emit_hit(self, effects, position, angle, intensity):
        """베기 자국과 궁극기 충격파를 내고 남은 효과 수명을 돌려준다."""
        lifetime = effects.emit_hit(position, angle, rgb(self.effect_color), intensity)
        if self.hit_shockwaves.emit((position.x, position.y), source="sword_ultimate", color=self.accent_color):
            lifetime = max(lifetime, self.hit_shockwaves.profiles["sword_ultimate"]["lifetime_seconds"])
        return lifetime

    def emit_accents(self, position, angle, target_id, contact, level):
        """첫 타의 에너지 구슬과 금속 불꽃. 불꽃 난수는 표적 이름으로 고정한다."""
        ring_radius = self.hit_shockwaves.profiles["sword_ultimate"]["radius_pixels"]
        self.hit_shockwaves.emit_energy_particles(
            (position.x, position.y), self.accent_color, sword=True,
            reach_pixels=ring_radius * self.orb_reach_multiplier, radius_multiplier=self.orb_radius_multiplier)
        lifetime = ENERGY_PARTICLE_LIFETIME_SECONDS[1]
        if contact:
            level = min(level, len(contact.level_size_scales))
            axis = Vec2(cos(angle), sin(angle))
            spark_lifetime = contact.emit_metal_sparks(position, axis, Random(sum(map(ord, target_id))),
                                                       level_scale=contact.level_size_scales[level - 1])
            lifetime = max(lifetime, spark_lifetime)
        return lifetime

    def draw(self, renderer, camera, cast, *, player_root, sword_anchor, sprite_scale, yaw):
        """검 궁극기의 베기 선과 칼끝 불꽃을 그린다. 시전 중이 아니면 남은 효과만 그린다."""
        cut = spark = None
        if cast is not None and cast.attack.travel_m:
            timing = cast.timing
            elapsed = cast.elapsed_seconds - timing.action_end_seconds
            delay = max(0, timing.impact_start_seconds - timing.action_end_seconds)
            if elapsed >= 0:
                if cast.hits_emitted:
                    elapsed = max(elapsed, delay)
                window = cast.impact_end_seconds - timing.impact_start_seconds
                cut = (*self.line(cast), elapsed, delay, window, rgb(self.accent_color))
            if cast.spark_visible:
                offset = sword_anchor if sword_anchor is not None else DEFAULT_SWORD_ANCHOR
                position = player_root + Vec2(*offset) * (sprite_scale / camera.zoom)
                phase = (cast.elapsed_seconds - timing.intro_seconds) / timing.spark_seconds
                spark = (position, radians(yaw) - .6, 1 - .75 * phase, rgb(self.effect_color))
        renderer.draw(camera, cut=cut, spark=spark)

    @staticmethod
    def screen_flash_opacity(cast):
        if not cast or not cast.attack.travel_m or not cast.hits_emitted:
            return 0
        elapsed = cast.elapsed_seconds - cast.timing.impact_start_seconds
        return 1 - smooth_step((elapsed - .02) / .10)

    def player_filter(self, cast, blur, camera, player_bounds, speed_mps):
        """돌진 중 기체에 진행 반대 방향의 방향성 블러를 건다. 조건이 아니면 None."""
        settings = self.player_blur
        if (not cast or not cast.attack.travel_m or not 0 < cast.action_progress < 1
                or not settings or not settings["strength"] or blur is None):
            return None
        dx, dy = self.projection.project((cast.direction.x, cast.direction.y))
        axis_length = hypot(dx, dy)
        zoom = camera.zoom
        limit = settings["max_length_pixels"]
        length = min(limit, speed_mps * axis_length * zoom * settings["shutter_seconds"])
        if length <= 1:
            return None
        left, top, width, height = player_bounds
        x, y = camera.world_to_screen((left, top))
        bounds = Rect(x, y, width * zoom, height * zoom)
        displacement = (-dx * length / axis_length, -dy * length / axis_length)
        return blur(bounds, displacement, settings["strength"], settings["samples"],
                    forward_bias=1, warp_amount=min(1, length / (limit * .7)))
