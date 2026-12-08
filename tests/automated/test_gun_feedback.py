"""총 강철 불꽃의 재질·상한·수명과 레벨별 Trail 색상 전송을 확인한다."""

from math import pi
import os
import tempfile
from pathlib import Path
import unittest
from ctypes import byref, c_int, c_ubyte
from unittest.mock import patch

from ferrial_drive.rendering.muzzle_flash import MuzzleFlashes
from ferrial_drive.assets.hit_vfx import HIT_ATLAS_NAMES
from ferrial_drive.combat.gun_contact import GunContactEffects
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.ranged_combat import RangedCombat
from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.rendering.energy_tones import energy_tones
from ferrial_drive.rendering.pico_gun_effects import PicoGunEffects
from ferrial_drive.ui.pico_renderer import PicoRenderer


class GunFeedbackTests(unittest.TestCase):
    def test_explosions_shrink_without_stale_vertices_and_restore_blend_on_failure(self):
        import pico2d.pico2d as pico

        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(128, 128, '폭발 배치 수명'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                camera = LookAheadCamera(128, 128)
                camera.reset((100, 80))
                camera.feedback_offset_pixels = (7, -3)
                camera.zoom_animation.start_value = camera.zoom_animation.end_value = .85
                contact = GunContactEffects()
                for index in range(24):
                    contact.emit(Vec2(100, 80), Vec2(1, 0), 'metal', seed=index)
                    contact.emit_explosion(Vec2(100, 80), (76.8, 24.6), seed=index)
                original = pico.SDL_RenderGeometry
                counts = []

                def submit(target, image, vertices, count, indices, index_count):
                    self.assertTrue(all(0 <= i < count for i in indices[:index_count]))
                    counts.append(count)
                    return original(target, image, vertices, count, indices, index_count)

                with patch.object(pico, 'SDL_RenderGeometry', side_effect=submit):
                    effects.draw_contacts(camera, contact, (80, 184, 242))
                    crowded, first_draw = counts[0], len(counts)
                    contact.reset()
                    contact.emit(Vec2(100, 80), Vec2(1, 0), 'metal', seed=3)
                    effects.draw_contacts(camera, contact, (80, 184, 242))
                # 각 그리기의 첫 제출이 폭발·불똥 묶음이다.
                self.assertGreater(crowded, counts[first_draw])
                spark = contact.sparks[0]
                start = spark.origin - spark.velocity * .028
                expected = camera.world_to_screen((start.x, start.y))
                first = effects.contact_vertices[0].position
                self.assertAlmostEqual(first.x, expected[0], places=3)
                self.assertAlmostEqual(first.y, expected[1], places=3)
                pico.SDL_SetRenderDrawBlendMode(pico.renderer, pico.SDL_BLENDMODE_BLEND)
                with patch.object(pico, 'SDL_RenderGeometry', return_value=-1), self.assertRaises(RuntimeError):
                    effects.draw_contacts(camera, contact, (80, 184, 242))
                blend = c_int()
                pico.SDL_GetRenderDrawBlendMode(pico.renderer, byref(blend))
                self.assertEqual(blend.value, pico.SDL_BLENDMODE_BLEND)
                contact.update(1)
                with patch.object(pico, 'SDL_RenderGeometry') as draw:
                    effects.draw_contacts(camera, contact, (80, 184, 242))
                    draw.assert_not_called()
            finally:
                effects.close()
                renderer.close()

    def test_explosion_is_bounded_expires_and_renders_in_one_batch_without_texture_upload(self):
        import pico2d.pico2d as pico
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(192, 192, '국소 폭발 표시'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                contact = GunContactEffects({'explosion': {'max_count': 2}})
                for seed in range(3):
                    contact.emit_explosion(Vec2(96, 96), (76.8, 24.64512), seed=seed)
                self.assertEqual(len(contact.explosions), 2)
                camera = LookAheadCamera(192, 192)
                camera.reset((96, 96))
                for seconds in (0, .04, .1):
                    contact.update(seconds)
                    with patch.object(pico, 'SDL_CreateTexture', side_effect=AssertionError('표시 중 생성')), \
                         patch.object(pico, 'SDL_UpdateTexture', side_effect=AssertionError('표시 중 업로드')), \
                         patch.object(pico, 'SDL_RenderGeometry', wraps=pico.SDL_RenderGeometry) as draw:
                        effects.draw(camera, (), contact=contact, color='#FF263D')
                        self.assertEqual(draw.call_count, 1)
                        self.assertIsNone(draw.call_args.args[1])
                        colors = [(v.color.r, v.color.g, v.color.b) for v in draw.call_args.args[2]]
                        self.assertIn((255, 38, 61), colors)
                contact.update(.3)
                self.assertFalse(contact.explosions)
                contact.emit_explosion(Vec2(), (10, 5))
                contact.reset()
                self.assertFalse(contact.explosions)
            finally:
                effects.close()
                renderer.close()

    def test_muzzle_flash_reuses_textures_follows_barrel_and_expires(self):
        import pico2d.pico2d as pico

        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(128, 128, '총구 화염 재사용'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                camera = LookAheadCamera(128, 128)
                camera.reset((64, 64))
                camera.zoom_animation.start_value = camera.zoom_animation.end_value = 1
                flashes, textures = MuzzleFlashes(), effects.muzzle_renderer
                with patch.object(pico, 'SDL_CreateTexture', side_effect=AssertionError('표시 중 텍스처 생성')), \
                     patch.object(pico, 'SDL_UpdateTexture', side_effect=AssertionError('표시 중 픽셀 전송')):
                    flashes.emit('smg', Vec2(64, 64), Vec2(1, 0))
                    barrel = [Vec2(60, 64)]
                    drawn = []
                    original = pico.SDL_RenderGeometry

                    def submit(target, image, vertices, count, indices, index_count):
                        drawn.append((image, [(v.position.x, v.position.y, v.color.r, v.color.g, v.color.b)
                                              for v in vertices]))
                        return original(target, image, vertices, count, indices, index_count)

                    def paint():
                        drawn.clear()
                        renderer.clear('#000000')
                        with patch.object(pico, 'SDL_RenderGeometry', side_effect=submit):
                            effects.draw(camera, (), flashes=flashes, anchor=lambda flash: barrel[0],
                                         color='#50B8F2')
                        return [row for image, row in drawn if image == textures.flame]

                    outer, core = paint()
                    self.assertTrue(all(v[2:] == (80, 184, 242) for v in outer))
                    # 심지는 에너지색을 거의 흰색까지 올린다.
                    self.assertTrue(all(min(v[2:]) >= 230 for v in core))
                    first_x = min(v[0] for v in outer)
                    pixels = (c_ubyte * (128 * 128 * 4))()
                    self.assertEqual(pico.SDL_RenderReadPixels(pico.renderer, None,
                        pico.SDL_PIXELFORMAT_RGBA32, pixels, 128 * 4), 0)
                    self.assertGreater(sum(pixels[i] > 200 for i in range(0, len(pixels), 4)), 10)
                    barrel[0] = Vec2(40, 64)
                    flashes.update(.001)
                    self.assertAlmostEqual(min(v[0] for v in paint()[0]), first_x - 20, places=3)
                    held = min(v[0] for v in paint()[0])
                    flashes.update(.033)
                    barrel[0] = Vec2(10, 20)
                    last = paint()
                    self.assertEqual(len(last), 1)  # 마지막 단계에는 심지가 없다.
                    self.assertLess(min(v[0] for v in last[0]), held - 20)  # 끝까지 총구를 따라간다.
                    followed = min(v[0] for v in last[0])
                    barrel[0] = None
                    self.assertAlmostEqual(min(v[0] for v in paint()[0]), followed, places=3)  # 못 읽으면 마지막 위치다.
                    flashes.update(.02)
                    self.assertFalse(flashes.flashes)
                    self.assertFalse(paint())
            finally:
                owned = 9 + bool(effects.muzzle_renderer.ground) + len(effects.hit_effects.textures) + bool(effects.overdrive_blasts.texture)
                with patch.object(pico, 'SDL_DestroyTexture', wraps=pico.SDL_DestroyTexture) as destroy:
                    effects.close()
                    effects.close()
                    self.assertEqual(destroy.call_count, owned)
                renderer.close()

    def test_muzzle_ground_light_scales_with_floor_colour(self):
        import pico2d.pico2d as pico

        with PicoCanvas(128, 128, '총구 바닥 조명', driver='native_gl'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                camera = LookAheadCamera(128, 128)
                camera.reset((64, 64))
                camera.zoom_animation.start_value = camera.zoom_animation.end_value = 1
                flashes = MuzzleFlashes()
                flashes.emit('smg', Vec2(64, 64), Vec2(1, 0))
                sample = (c_ubyte * 4)()
                spot = pico.SDL_Rect(64, 64, 1, 1)
                lit = []
                for ground in ('#000000', '#404040'):
                    renderer.clear(ground)
                    effects.muzzle_renderer.draw_ground(camera, flashes, (80, 184, 242), Vec2(9, 64), .5)
                    renderer.flush_batch()
                    self.assertEqual(pico.SDL_RenderReadPixels(pico.renderer, spot,
                        pico.SDL_PIXELFORMAT_RGBA32, sample, 4), 0)
                    lit.append(tuple(sample)[:3])
                # 바닥색에 비례해 밝히므로 검은 틈은 검게 남는다.
                self.assertEqual(lit[0], (0, 0, 0))
                self.assertTrue(64 < lit[1][0] < lit[1][1] < lit[1][2] <= 128, lit[1])
            finally:
                effects.close()
                renderer.close()

    def test_level_trail_length_grows_without_extending_behind_muzzle(self):
        import pico2d.pico2d as pico

        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(512, 128, '레벨별 총탄 Trail'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer, {'length_pixels': 108})
            try:
                camera = LookAheadCamera(512, 128)
                camera.reset((256, 64))
                gun = RangedCombat()
                for seconds, expected in ((.3, (108, 135, 162)), (.01, (11, 11, 11))):
                    gun.reset()
                    gun.update(seconds, Vec2(20, 64), Vec2(1000, 64), firing=True, aiming=True, max_shots=1)
                    for level, length in enumerate(expected, 1):
                        lengths = []
                        original = pico.SDL_RenderGeometry
                        def submit(target, image, vertices, count, indices, index_count):
                            from math import pi, hypot
                            a, b = vertices[0].position, vertices[1].position
                            lengths.append(hypot(b.x - a.x, b.y - a.y))
                            return original(target, image, vertices, count, indices, index_count)
                        with patch.object(pico, 'SDL_RenderGeometry', side_effect=submit):
                            effects.draw(camera, (gun,), energy_level=level)
                        self.assertAlmostEqual(lengths[0], length, places=4)
            finally:
                effects.close()
                renderer.close()

    def test_gun_hit_keeps_actual_contact_on_every_material_and_expires(self):
        effect = GunContactEffects({'energy_impact': {'max_impacts': 2}})
        point = Vec2(37, 53)
        for material in ('generic', 'metal', 'steel'):
            effect.emit(point, Vec2(2, 0), material)
        self.assertEqual(len(effect.hits), 2)
        for hit in effect.hits:
            self.assertEqual(hit.contact, (37, 53))
            self.assertAlmostEqual(abs(hit.back_angle), pi)
            self.assertLessEqual(abs(hit.center[0] - 37), 15)
            self.assertLessEqual(abs(hit.center[1] - 53), 13)
        self.assertEqual(len(effect.sparks), 8)
        effect.update(0)
        self.assertEqual(len(effect.hits), 2)
        effect.update(.36)
        self.assertFalse(effect.hits)
        effect.emit(point, Vec2(1, 0), 'generic')
        effect.reset()
        self.assertFalse(effect.hits)
        self.assertFalse(effect.sparks)

    def test_heavy_hits_keep_their_cadence_and_repeat_after_reset(self):
        def fire(effect, shots, interval):
            accents = []
            for _ in range(shots):
                effect.emit(Vec2(), Vec2(1, 0), 'metal')
                accents.append(effect.hits[-1].accent)
                effect.update(interval)
            return accents

        effect = GunContactEffects()
        first = fire(effect, 60, 1 / 15)
        gaps = [b - a for a, b in zip(*(lambda rows: (rows, rows[1:]))([i for i, v in enumerate(first) if v]))]
        self.assertTrue(gaps)
        self.assertTrue(all(3 <= gap <= 5 for gap in gaps), gaps)
        effect.reset()
        self.assertEqual(fire(effect, 60, 1 / 15), first)
        # 한 순간에 여러 발이 맞아도 강타는 하나다.
        effect.reset()
        self.assertEqual(sum(fire(effect, 30, 0)), 1)

    def test_only_heavy_hits_carry_pops_and_the_larger_spark_shower(self):
        effect = GunContactEffects({'energy_impact': {'max_impacts': 64}})
        for _ in range(30):
            effect.emit(Vec2(), Vec2(1, 0), 'metal')
            effect.update(.13)
        spawner = effect.hit_spawner
        spawner.reset()
        hits = [spawner.spawn(Vec2(), Vec2(1, 0), index * .13) for index in range(30)]
        self.assertEqual({(hit.accent, len(hit.pops), len(hit.shower)) for hit in hits},
                         {(False, 0, 8), (True, 3, 28)})

    def test_hit_effect_shows_flipbooks_for_heavy_hits_and_survives_missing_atlases(self):
        import pico2d.pico2d as pico
        from ferrial_drive.rendering.pico_gun_hit_effects import PicoGunHitEffects

        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(256, 256, '총 피격 효과'):
            renderer = PicoRenderer({}, {})
            with self.assertWarnsRegex(RuntimeWarning, 'hit-vfx-atlas'):
                bare = PicoGunHitEffects(renderer, atlas_directory=Path('missing-atlas-directory'))
            try:
                with tempfile.TemporaryDirectory() as temporary:
                    from PIL import Image
                    for name in HIT_ATLAS_NAMES:
                        Image.new('RGBA', (192 * 8, 192 * 3), (255, 255, 255, 255)).save(
                            Path(temporary) / f'{name}.png')
                    full = PicoGunHitEffects(renderer, atlas_directory=Path(temporary))
                try:
                    camera = LookAheadCamera(256, 256)
                    camera.reset((128, 128))
                    contact = GunContactEffects()
                    while not (contact.hits and contact.hits[-1].accent):
                        contact.update(.13)
                        contact.emit(Vec2(128, 128), Vec2(1, 0), 'generic')
                    contact.hits = contact.hits[-1:]
                    contact.update(.02)
                    pixels = (c_ubyte * (256 * 256 * 4))()
                    for effects, textured in ((bare, False), (full, True)):
                        vertices = effects.vertices
                        renderer.clear('#101820')
                        effects.draw(camera, contact, (80, 184, 242))
                        self.assertIs(effects.vertices, vertices)
                        self.assertEqual(effects.stats['hits'], 1)
                        self.assertEqual(bool(effects.books['fire'].count), textured)
                        self.assertEqual(bool(effects.books['smoke'].count), textured)
                        self.assertFalse(effects.books['jet'].count)
                        self.assertEqual(pico.SDL_RenderReadPixels(pico.renderer, None,
                            pico.SDL_PIXELFORMAT_RGBA32, pixels, 256 * 4), 0)
                        self.assertGreater(sum(max(pixels[i:i + 3]) > 80 for i in range(0, len(pixels), 4)), 200)
                    contact.update(1)
                    full.draw(camera, contact, (80, 184, 242))
                    self.assertEqual(full.stats, dict(hits=0, submits=0))
                finally:
                    full.close()
            finally:
                bare.close()
                renderer.close()

    def test_sparks_are_metal_only_bounded_and_expire_without_new_hits(self):
        effect = GunContactEffects({'max_sparks': 9})
        effect.emit(Vec2(), Vec2(1, 0), 'generic')
        self.assertFalse(effect.sparks)
        for index in range(10):
            effect.emit(Vec2(), Vec2(1, 0), 'steel', seed=index)
        self.assertEqual(len(effect.sparks), 9)
        self.assertTrue(all(spark.velocity.x < 0 for spark in effect.sparks))
        effect.update(0)
        self.assertEqual(len(effect.sparks), 9)
        effect.update(.24)
        self.assertFalse(effect.sparks)
        effect.reset()
        self.assertEqual(effect.time_seconds, 0)

    def test_metal_sparks_remain_visible_on_ground_after_one_tenth_second(self):
        import pico2d.pico2d as pico
        from ferrial_drive.ui.components import Rect

        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(192, 192, '금속 불똥 가시성'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                contact = GunContactEffects()
                contact.emit(Vec2(120, 96), Vec2(1, 0), 'metal', seed=1)
                contact.hits.clear()  # 금속 불똥의 가시성만 독립 확인한다.
                contact.update(.1)
                for zoom in (1, .85):
                    camera = LookAheadCamera(192, 192)
                    camera.reset((96, 96))
                    camera.zoom_animation.start_value = camera.zoom_animation.end_value = zoom
                    renderer.rect(Rect(0, 0, 192, 192), '#544C38')
                    pico.SDL_SetRenderDrawBlendMode(pico.renderer, pico.SDL_BLENDMODE_BLEND)
                    effects.draw(camera, (), contact=contact)
                    previous = c_int()
                    pico.SDL_GetRenderDrawBlendMode(pico.renderer, byref(previous))
                    self.assertEqual(previous.value, pico.SDL_BLENDMODE_BLEND)
                    pixels = (c_ubyte * (192 * 192 * 4))()
                    self.assertEqual(pico.SDL_RenderReadPixels(pico.renderer, None,
                        pico.SDL_PIXELFORMAT_RGBA32, pixels, 192 * 4), 0)
                    bright = sum(pixels[i] > 150 and pixels[i + 1] > 135 and pixels[i + 2] > 110
                                 for i in range(0, len(pixels), 4))
                    self.assertGreaterEqual(bright, 20, f'불똥 대비 부족: zoom={zoom}')
            finally:
                effects.close()
                renderer.close()

    def test_energy_flash_renders_current_energy_color_and_visible_pixels(self):
        import pico2d.pico2d as pico
        from ferrial_drive.ui.components import Rect

        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(128, 128, '에너지 명중 확인'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                camera = LookAheadCamera(128, 128)
                camera.reset((64, 64))
                for color in ('#50B8F2', '#78D0FF', '#A0E6FF', '#FF263D'):
                    contact = GunContactEffects()
                    contact.emit(Vec2(64, 64), Vec2(1, 0), 'generic')
                    contact.update(.04)
                    renderer.rect(Rect(0, 0, 128, 128), '#202020')
                    original, colors = pico.SDL_RenderGeometry, []
                    def submit(target, image, vertices, count, indices, index_count):
                        colors.extend((v.color.r, v.color.g, v.color.b) for v in vertices[:count])
                        return original(target, image, vertices, count, indices, index_count)
                    with patch.object(pico, 'SDL_RenderGeometry', side_effect=submit):
                        effects.draw(camera, (), contact=contact, color=color)
                    # 가시 본체는 현재 에너지색의 채도를 올린 색이다.
                    self.assertIn(energy_tones(color)['body'], colors)
                    self.assertNotIn((0, 255, 0), colors)
                    pixels = (c_ubyte * (128 * 128 * 4))()
                    self.assertEqual(pico.SDL_RenderReadPixels(pico.renderer, None,
                        pico.SDL_PIXELFORMAT_RGBA32, pixels, 128 * 4), 0)
                    self.assertGreater(sum(max(pixels[i:i + 3]) > 80
                        for i in range(0, len(pixels), 4)), 30)
            finally:
                effects.close()
                renderer.close()

    def test_enemy_tracers_batch_projected_segments_and_skip_empty_frames(self):
        import pico2d.pico2d as pico
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(128, 128, "적 탄환 배치"):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                with (patch.object(renderer, "flush_batch", wraps=renderer.flush_batch) as flush,
                      patch.object(pico, "SDL_RenderGeometry", wraps=pico.SDL_RenderGeometry) as submit):
                    effects.draw_enemy_projectiles([], lambda: None)
                    self.assertFalse(flush.called)
                    effects.draw_enemy_projectiles([(10, 20, 40, 20), (80, 100, 80, 50)], lambda: None)
                    # 같은 정점 배열을 알파 혼합 층과 가산 코어 층으로 두 번 제출한다.
                    self.assertEqual(submit.call_count, 2)
                    (_, base, vertices, count, _, indices), (_, core, *_rest) = (c.args for c in submit.call_args_list)
                    self.assertIs(base, effects.bolt_base_texture)
                    self.assertIs(core, effects.bolt_core_texture)
                    self.assertEqual((count, indices), (8, 12))
                    # 머리 앞 12px·뒤 58px. 첫 탄은 +x, 둘째 탄은 -y 방향이다.
                    self.assertAlmostEqual(vertices[1].position.x, 40 + 12)
                    self.assertAlmostEqual(vertices[0].position.x, 40 - 58)
                    self.assertAlmostEqual(vertices[5].position.y, 50 - 12)
            finally:
                effects.close()
                renderer.close()

    def test_melee_flash_uses_contact_direction_and_expires(self):
        contact = GunContactEffects({"energy_impact": {"max_impacts": 2}})
        for x in range(3):
            contact.emit_melee(Vec2(x, 3), Vec2(0, -5))
        self.assertEqual([impact.origin.x for impact in contact.melee_impacts], [1, 2])
        self.assertEqual(contact.melee_impacts[-1].direction, Vec2(0, -1))
        contact.update(contact.melee_impacts[-1].lifetime_seconds)
        self.assertFalse(contact.melee_impacts)

    def test_energy_color_is_carried_by_vertices_without_rebaking_texture(self):
        import pico2d.pico2d as pico
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), PicoCanvas(128, 128, '총 피드백 확인'):
            renderer = PicoRenderer({}, {})
            effects = PicoGunEffects(renderer)
            try:
                camera = LookAheadCamera(128, 128)
                camera.reset((64, 64))
                gun = RangedCombat()
                gun.update(.01, Vec2(20, 64), Vec2(1000, 64), firing=True, max_shots=1)
                texture = effects.texture
                original = pico.SDL_RenderGeometry
                for color in ('#50B8F2', '#78D0FF', '#A0E6FF', '#FF263D'):
                    colors = []
                    def submit(target, image, vertices, count, indices, index_count):
                        colors.extend((vertex.color.r, vertex.color.g, vertex.color.b) for vertex in vertices[:count])
                        return original(target, image, vertices, count, indices, index_count)
                    with patch.object(pico, 'SDL_RenderGeometry', side_effect=submit):
                        effects.draw(camera, (gun,), color=color)
                    expected = tuple(int(color[index:index+2], 16) for index in (1, 3, 5))
                    head = tuple((value + 510) // 3 for value in expected)
                    self.assertEqual(colors, [expected, head, head, expected])
                    self.assertEqual(effects.texture, texture)
            finally:
                effects.close()
                renderer.close()


if __name__ == '__main__':
    unittest.main()
