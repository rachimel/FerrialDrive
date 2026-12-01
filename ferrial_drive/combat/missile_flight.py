"""후방 무장 미사일의 발사·비행·연기·폭발 표시를 소유한다.

규칙 상태는 SwapActions가 갖는다. 이 모듈은 지면 좌표를 화면 표현으로 바꾸고 효과를 발생시킨다.
피해·Break 적용은 호출자가 넘긴 ``hit(target_id, damage)`` 콜백이 맡는다. 창·입력을 소유하지 않는다.
"""

from math import atan2, cos, degrees, sin

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.swap_actions import MissileBlastHits


class MissileFlight:
    def __init__(self, swap_actions, projection, action_effects):
        self.swap = swap_actions
        self.projection = projection
        self.effects = action_effects

    @property
    def visual_scale(self):
        return self.swap.settings.get("missile_visual_scale", 1)

    def busy(self):
        swap = self.swap
        return bool(swap.pending_missile or swap.followup_targets or swap.missiles or swap.blast_hits)

    def render_point(self, point, height):
        return Vec2(*self.projection.project((point.x, point.y))) + Vec2(0, -height)

    def nozzle(self, point, height, direction):
        axis = Vec2(*self.projection.project((direction.x, direction.y))).normalized(Vec2(1, 0))
        return self.render_point(point, height) - axis * (12 * self.visual_scale), axis

    def update(self, seconds, targets, player, facing, *, locked_target_id, energy_level, overdrive, hit, sound=None):
        """한 시뮬레이션 간격의 유도·발사·폭발을 처리하고 화면 흔들림 방향을 돌려준다.

        ``sound(name)``을 넘기면 발사·탄착이 있는 간격마다 ``missile_launch``·``missile_blast``를 한 번 요청한다.
        """
        swap, effects = self.swap, self.effects
        impacts, smoke = swap.steer(seconds, targets)
        launched = swap.launch(player, facing, targets.items(), seconds=seconds, energy_level=energy_level,
                               overdrive=overdrive, locked_target_id=locked_target_id)
        if sound is not None:
            if launched:
                sound("missile_launch")
            if impacts:
                sound("missile_blast")
        for missile in launched:
            origin, axis = self.nozzle(missile.position, missile.height_pixels, missile.direction)
            effects.emit("missile_launch", origin)
            effects.emit_missile_smoke(missile.trail_id, origin, axis, flight_seconds=0)
        for sample in smoke:
            origin, axis = self.nozzle(sample.position, sample.height_pixels, sample.direction)
            effects.emit_missile_smoke(sample.trail_id, origin, axis, sample.age_seconds,
                                       flight_seconds=sample.flight_seconds)
        radius = swap.blast_radius_m
        blasts = []
        for impact in impacts:
            center = self.render_point(impact.position, 0)
            effects.emit_missile_blast(center, radius * self.projection.pixels_per_meter, impact.age_seconds)
            hit_targets = tuple(target_id for target_id, point in targets.items()
                                if (point - impact.position).length <= radius)
            blasts.append(MissileBlastHits(impact, hit_targets, impact.age_seconds))
        shake = None
        for _, position, hit_targets, damage, index in swap.take_blast_hits(seconds, blasts):
            for target_id in hit_targets:
                hit(target_id, damage)
            axis = (position - player).normalized(facing) * (-1 if index == 1 else 1)
            shake = self.projection.project((axis.x, axis.y))
        return shake

    def flames(self):
        for missile in self.swap.missiles:
            origin, axis = self.nozzle(missile.position, missile.height_pixels, missile.direction)
            yield from self.effects.missile_flame(origin, axis, missile.age_seconds)

    def draw_smoke(self, smoke_renderer, camera):
        if not smoke_renderer or not self.effects.missile_trails:
            return
        heads = {}
        for missile in self.swap.missiles:
            origin, axis = self.nozzle(missile.position, missile.height_pixels, missile.direction)
            heads[missile.trail_id] = self.effects.missile_smoke_tail(origin, axis, missile.age_seconds)
        smoke_renderer.draw_smoke(self.effects.missile_trails, heads, camera)

    def draw(self, renderer, camera, *, smoke_renderer, player_mesh, sprite_scale, ground_particles):
        """지면 입자 렌더러가 없으면 연기·불꽃을 여기서 그린다. 있으면 지면 효과 패스가 그린다."""
        effects = self.effects
        if not ground_particles:
            self.draw_smoke(smoke_renderer, camera)
            for flame in self.flames():
                center = Vec2(*camera.world_to_screen(flame.position))
                axis = Vec2(cos(flame.angle), sin(flame.angle))
                half_length = axis * (flame.size[0] * camera.zoom / 2)
                effects.band(renderer, center - half_length, center + half_length,
                             flame.size[1] * camera.zoom / 6, flame.color, .9)
        scale = camera.zoom * self.visual_scale
        for missile in self.swap.missiles:
            yaw = degrees(atan2(missile.direction.y, missile.direction.x))
            point = self.render_point(missile.position, missile.height_pixels)
            x, y = camera.world_to_screen((point.x, point.y))
            if player_mesh is not None:
                player_mesh.paint(player_mesh.missile(yaw), x, y, sprite_scale * scale)
                continue
            axis = Vec2(*self.projection.project((missile.direction.x, missile.direction.y))).normalized(Vec2(1, 0))
            center = Vec2(x, y)
            effects.band(renderer, center - axis * 6, center + axis * 7, 2 * scale, "#D4DAD8", 1)
        if smoke_renderer:
            smoke_renderer.draw_blasts(effects.missile_blasts, camera)
