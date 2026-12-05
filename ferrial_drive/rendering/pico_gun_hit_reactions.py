"""총 명중의 접점 조명·광선·파편 표시. 총구 화염 표시가 로딩에서 만든 텍스처를 빌려 쓴다."""

from ferrial_drive.combat.geometry import Vec2

# 장갑을 뚫고 나가는 쇳가루의 색. Overdrive는 에너지색을 쓴다.
METAL_RGB = (255, 168, 78)
QUAD_UVS = ((0, 0), (1, 0), (1, 1), (0, 1))


class PicoGunHitReactions:
    def __init__(self, muzzle_renderer):
        self.shared = muzzle_renderer

    def draw_ground(self, camera, reactions, energy_rgb, y_scale):
        """바닥을 그린 직후, 적보다 먼저 부른다."""
        if not reactions.active:
            return
        shared, style = self.shared, reactions.style
        shared.renderer.flush_batch()
        for reaction in reactions.reactions.values() if shared.ground else ():
            level = reactions.light_level(reaction)
            if level <= 0:
                continue
            wide = style["light_radius_pixels"] * (.75 + .25 * reaction.strength)
            corners = tuple(reaction.foot + Vec2(x * wide, y * wide * y_scale)
                            for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)))
            rgb = energy_rgb if reaction.overdrive else METAL_RGB
            strength = style["light_strength"] * level
            shared._quad(camera, shared.ground, corners, QUAD_UVS,
                         tuple(round(channel * strength) for channel in rgb), 1)
        shared.particles.draw_ground(camera, reactions.particles, METAL_RGB, shared.smoke, shared.ring)

    def draw(self, camera, reactions, energy_rgb, *, overdrive=False):
        """적 위에 가산 합성하는 접점 블룸·관통 광선·불똥이다."""
        if not reactions.active:
            return
        shared, style = self.shared, reactions.style
        shared.renderer.flush_batch()
        for reaction in reactions.reactions.values():
            level = reactions.glow_level(reaction)
            if level <= 0:
                continue
            rgb = energy_rgb if reaction.overdrive else METAL_RGB
            radius = style["glow_radius_pixels"] * (.7 + .3 * reaction.strength)
            shared._square(camera, shared.glow, reaction.contact, radius * (1.25 - .25 * level), rgb,
                           style["glow_opacity"] * level)
        for lance in reactions.lances:
            t = lance.age_seconds / style["lance_seconds"]
            side = Vec2(-lance.direction.y, lance.direction.x)
            length = style["lance_length_pixels"] * (.55 + .45 * min(1., t * 2.5)) * (.7 + .3 * lance.strength)
            tail = lance.origin + lance.direction * (length * .45 * t)
            head = lance.origin + lance.direction * length
            wide = style["lance_width_pixels"] * (1 - .6 * t)
            corners = (tail - side * wide, head - side * wide, head + side * wide, tail + side * wide)
            rgb = energy_rgb if overdrive else METAL_RGB
            shared._quad(camera, shared.spark, corners, QUAD_UVS,
                         tuple((channel + 255) // 2 for channel in rgb), (1 - t) ** .8)
        shared.particles.draw_air(camera, reactions.particles, energy_rgb if overdrive else METAL_RGB,
                                  shared.spark, shared.glow)
