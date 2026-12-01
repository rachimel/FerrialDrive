"""궁극기의 색·선·충격 프레이밍·명중 효과·화면 섬광·돌진 블러 표현.

규칙 상태(시전·피해·정산)는 UltimateCombat과 호출자가 갖는다. 이 객체는 시전마다 정한 표현 색과
충격 프레임만 소유하고, 효과 렌더러·블러 함수는 호출 시 받는다. 창·입력을 소유하지 않는다.
"""

from math import atan2, cos, hypot, radians, sin
from random import Random

from ferrial_drive.animation import smooth_step
from ferrial_drive.combat.effect_budget import EffectBudget, select_requests
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.hit_shockwaves import (ENERGY_PARTICLE_DELAY_SECONDS, ENERGY_PARTICLE_LIFETIME_SECONDS,
                                                 MAX_ENERGY_PARTICLES,
                                                 SWORD_ENERGY_PARTICLES)
from ferrial_drive.combat.locomotion import direction_name
from ferrial_drive.rendering.pico_ultimate_effects import HIT_LIFETIME_SECONDS
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.energy import energy_color

LINE_HEIGHT_PIXELS = 54
# 마지막 에너지 오브가 사라지기까지의 시간
ENERGY_VISIBLE_SECONDS = ENERGY_PARTICLE_DELAY_SECONDS + ENERGY_PARTICLE_LIFETIME_SECONDS[1]
DEFAULT_SWORD_ANCHOR = (21, -66)
# 섬광 렌더러에는 보관 상한이 없어 궁극기에서 동시에 유지할 목표 수를 정한다.
MAX_HIT_FLASHES = 768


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
        self._budgets = {}

    def begin(self, level, *, sword_cast, overdrive_red=None):
        """시전 레벨의 효과색을 고른다. Overdrive 검 궁극기는 강조색을 붉게 섞는다."""
        self.effect_color = self.colors[min(level, len(self.colors)) - 1]
        self.accent_color = self.effect_color
        if sword_cast and overdrive_red is not None:
            self.accent_color = energy_color(self.effect_color, overdrive_red, 1)
        self.impact_frame = None
        self._budgets = {}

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

    def _select(self, name, capacity, lifetime_seconds, count, now_seconds, priority):
        budget = self._budgets.get(name)
        if budget is None or (budget.capacity, budget.lifetime_seconds) != (capacity, lifetime_seconds):
            budget = self._budgets[name] = EffectBudget(capacity, lifetime_seconds)
        return select_requests(budget, count, now_seconds, priority)

    def emit_frame(self, effects, hits, now_seconds, *, accent, contact, level, priority_id=None):
        """한 프레임의 타격 효과를 예산 안에서 만들고 가장 긴 남은 수명을 돌려준다.

        hits는 (표적 ID, 위치, 각도, 강도, 첫 타 여부)다. accent(위치, 각도, ID, energy=, sparks=)는
        첫 타의 보조 효과를 만든다. 생략한 효과도 수명에는 반영해 연출 종료 시점을 앞당기지 않는다.
        """
        if not hits:
            return 0
        shockwaves = self.hit_shockwaves
        wave_lifetime = shockwaves.profiles["sword_ultimate"]["lifetime_seconds"]
        priority = [index for index, hit in enumerate(hits) if hit[0] == priority_id]
        flashes = self._select("flash", MAX_HIT_FLASHES, HIT_LIFETIME_SECONDS, len(hits), now_seconds, priority)
        waves = (self._select("wave", shockwaves.max_count, wave_lifetime, len(hits), now_seconds, priority)
                 if shockwaves.enabled else set())
        lifetime = HIT_LIFETIME_SECONDS
        if shockwaves.enabled:
            lifetime = max(lifetime, wave_lifetime)
        for index, (_, position, angle, intensity, _) in enumerate(hits):
            if index in flashes:
                lifetime = max(lifetime, self.emit_flash(effects, position, angle, intensity))
            if index in waves:
                self.emit_wave(position)
        first = [hit for hit in hits if hit[4]]
        if not first:
            return lifetime
        priority = [index for index, hit in enumerate(first) if hit[0] == priority_id]
        energy = self._select("energy", MAX_ENERGY_PARTICLES // SWORD_ENERGY_PARTICLES,
                              ENERGY_VISIBLE_SECONDS, len(first), now_seconds, priority)
        sparks, has_sparks = set(), bool(contact and contact.settings.get("enabled", True))
        if has_sparks:
            spark_seconds = contact.settings["spark_seconds"]
            capacity = max(1, contact.settings["max_sparks"] // contact.settings["sparks_per_hit"])
            sparks = self._select("sparks", capacity, spark_seconds, len(first), now_seconds, priority)
        for index, (target_id, position, angle, _, _) in enumerate(first):
            if index in energy or index in sparks:
                lifetime = max(lifetime, accent(position, angle, target_id,
                                                energy=index in energy, sparks=index in sparks))
            if has_sparks and index not in sparks:
                lifetime = max(lifetime, contact.metal_spark_lifetime(self.spark_random(target_id)))
        return max(lifetime, ENERGY_VISIBLE_SECONDS)

    @staticmethod
    def spark_random(target_id):
        """불꽃 난수는 표적 이름으로 고정한다."""
        return Random(sum(map(ord, target_id)))

    def emit_flash(self, effects, position, angle, intensity):
        return effects.emit_hit(position, angle, rgb(self.effect_color), intensity)

    def emit_wave(self, position):
        return self.hit_shockwaves.emit((position.x, position.y), source="sword_ultimate", color=self.accent_color)

    def emit_hit(self, effects, position, angle, intensity):
        """베기 자국과 궁극기 충격파를 내고 남은 효과 수명을 돌려준다."""
        lifetime = self.emit_flash(effects, position, angle, intensity)
        if self.emit_wave(position):
            lifetime = max(lifetime, self.hit_shockwaves.profiles["sword_ultimate"]["lifetime_seconds"])
        return lifetime

    def emit_accents(self, position, angle, target_id, contact, level, *, energy=True, sparks=True):
        """첫 타의 에너지 구슬과 금속 불꽃. 불꽃 난수는 표적 이름으로 고정한다."""
        lifetime = 0
        if energy:
            ring_radius = self.hit_shockwaves.profiles["sword_ultimate"]["radius_pixels"]
            self.hit_shockwaves.emit_energy_particles(
                (position.x, position.y), self.accent_color, sword=True,
                reach_pixels=ring_radius * self.orb_reach_multiplier, radius_multiplier=self.orb_radius_multiplier)
            lifetime = ENERGY_VISIBLE_SECONDS
        if contact and sparks:
            level = min(level, len(contact.level_size_scales))
            axis = Vec2(cos(angle), sin(angle))
            spark_lifetime = contact.emit_metal_sparks(position, axis, self.spark_random(target_id),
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
