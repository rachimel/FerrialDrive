"""피격 충격파의 실제 피해 연결·상한·합산·수명과 GPU/SDL 표시를 확인한다."""

from ctypes import c_ubyte
from math import pi
import os
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch

from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.hit_shockwaves import EnergyParticle, HitShockwaves
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.combat.ranged_combat import GunImpact
from ferrial_drive.diagnostics.gpu_profile import Uhd630Profile
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.rendering.pico_energy_particles import visible_orbs
from ferrial_drive.rendering.pico_hit_shockwaves import PicoHitShockwaves
from ferrial_drive.ui.pico_renderer import PicoRenderer
from ferrial_drive.ui.movement_hud import MovementHud


ROOT = Path(__file__).resolve().parents[2]


def assert_offscreen_geometry(test, canvas, renderer, draw, width, height):
    p = canvas.pico
    camera = LookAheadCamera(width, height)
    camera.reset((width / 2, height / 2))
    effects = HitShockwaves()
    effects.emit((-160, height / 2), source="sword_ultimate")
    effects.particles.append(EnergyParticle((-9, height / 2), (5, 0), 18, 0, .5, "#50B8F2", (.31, .72, .95)))
    effects.update(.10)
    pixels = (c_ubyte * (width * height * 4))()

    def capture():
        renderer.clear("#101820")
        draw.draw(camera, effects)
        test.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32, pixels, width * 4), 0)
        return bytes(pixels)

    expected = capture()
    test.assertGreater(max(expected[::4]), 16)
    effects.emit((width + 800, height / 2), source="sword_ultimate")
    effects.particles.extend([EnergyParticle((width + 800, height / 2), (5, 0), 18, 0, .5,
                                            "#50B8F2", (.31, .72, .95))] * 64)
    orbs = draw.energy_particles
    if orbs.native:
        with patch.object(orbs.native, "render", wraps=orbs.native.render) as submit:
            test.assertEqual(capture(), expected)
        test.assertEqual(submit.call_args.args[1], 1)
    else:
        test.assertEqual(capture(), expected)
        test.assertEqual(orbs.capacity, 32)
    test.assertEqual(draw.stats["effects"], 1)
    test.assertEqual(len(effects.waves), 2)
    test.assertEqual(len(effects.particles), 65)


def assert_gun_ring_animation(test, canvas, renderer, draw, width, height, *, overdrive=False):
    effects = HitShockwaves({"gun_ring_visible": True})
    cx, cy = width // 2, height // 2
    camera = LookAheadCamera(width, height)
    camera.reset((cx, cy))
    effects.emit((cx, cy), source="gun", color="#FFFFFF", direction=(1, 1), overdrive=overdrive)
    radius = 96 if overdrive else 64
    test.assertEqual(effects.waves[0].radius_pixels, radius)
    p = canvas.pico
    pixels = (c_ubyte * (width * height * 4))()
    samples = []
    for delta in (.015, .068):
        effects.update(delta)
        renderer.clear("#101820")
        draw.draw(camera, effects)
        test.assertEqual(draw.stats["submits"], 1)
        test.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                               pixels, width * 4), 0)
        test.assertEqual(pixels[4 * (cy * width + cx)], 16)
        horizontal = [pixels[4 * (cy * width + cx + d)] for d in range(radius + 2)]
        vertical = [pixels[4 * ((cy + d) * width + cx)] for d in range(radius + 2)]
        test.assertEqual(horizontal[-1], 16)
        test.assertEqual(vertical[-1], 16)
        xs = [d for d, r in enumerate(horizontal) if r > 19]
        ys = [d for d, r in enumerate(vertical) if r > 19]
        test.assertTrue(xs and ys)
        # 파면의 작은 요철과 래스터화 오차를 함께 허용한다.
        test.assertLessEqual(abs(max(xs) - max(ys)), 2)
        peak = max(horizontal)
        half_peak = 16 + (peak - 16) / 2
        samples.append((max(xs), sum(red > half_peak for red in horizontal), peak))
    test.assertGreater(samples[1][0], samples[0][0])
    test.assertGreater(samples[1][0], radius * .85)
    test.assertLess(samples[1][1], samples[0][1])
    test.assertLess(samples[1][2], samples[0][2])
    test.assertEqual(draw.stats["buffer_allocations"], 0)
    effects.update(.06)
    draw.draw(camera, effects)
    test.assertEqual(draw.stats["submits"], 0)


class HitShockwaveTests(unittest.TestCase):
    def test_sword_size_at_hit_and_overdrive_override(self):
        effects = HitShockwaves()
        for level, overdrive, scale in ((1, False, 1.), (2, False, 1.18),
                                        (3, False, 1.38), (1, True, 1.65)):
            effects.emit((0, 0), source="sword", energy_level=level, overdrive=overdrive)
            wave = effects.waves[-1]
            self.assertAlmostEqual(wave.radius_pixels, 144 * scale / 1.65)
            self.assertAlmostEqual(wave.forward_travel_pixels, 19.2 * scale / 1.65)
            self.assertAlmostEqual(wave.thickness_pixels, 18 * (scale / 1.65) ** .5)
        self.assertEqual(max(wave.radius_pixels for wave in effects.waves), 144)
        effects.emit((0, 0), source="gun")
        self.assertEqual(effects.waves[-1].forward_travel_pixels, 0)

    def test_gun_radii_and_repeated_overdrive_hits(self):
        effects = HitShockwaves()
        for level, overdrive, radius in ((1, False, 64), (2, False, 64), (3, False, 96), (1, True, 96)):
            effects.emit((0, 0), source="gun", energy_level=level, overdrive=overdrive)
            self.assertEqual(effects.waves[-1].radius_pixels, radius)
        key = ("enemy", "A")
        self.assertTrue(effects.emit((0, 0), source="gun", overdrive=True, key=key))
        effects.update(1 / 30)
        self.assertTrue(effects.emit((0, 0), source="gun", overdrive=True, key=key))
        self.assertFalse(effects.emit((0, 0), source="enemy", key=key))

    def test_sword_ultimate_uses_separate_ring_settings(self):
        effects = HitShockwaves({"sword_ultimate": {"radius_pixels": 512, "lifetime_seconds": .30}})
        effects.emit((10, 20), source="sword_ultimate", color="#50B8F2")
        effects.emit((10, 20), source="gun", energy_level=3)
        ultimate, gun = effects.waves
        self.assertEqual((ultimate.radius_pixels, ultimate.color, ultimate.lifetime_seconds), (512, "#50B8F2", .30))
        self.assertEqual((gun.radius_pixels, gun.lifetime_seconds), (96, .12))
        effects.update(.29)
        self.assertEqual(effects.waves, [ultimate])
        effects.update(.02)
        self.assertFalse(effects.waves)

    def test_collected_orbs_pay_the_hit_budget_once_on_arrival(self):
        hud = MovementHud(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                          ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        fx = HitShockwaves()
        fx.particle_random.seed(17)
        for sword, count, scattered in ((False, 2, 22), (True, 4, 22)):
            fx.reset()
            selected = fx.emit_energy_particles((100, 180), "#50B8F2", sword=sword, collect=True)
            self.assertEqual((len(selected), len(fx.particles)), (count, scattered))
            hud.absorb(carriers=selected)
            flights = list(hud.collecting_orbs)
            budget = hud.config.data["v2"]["energy_absorption"]["gain_ratio"]
            self.assertAlmostEqual(sum(f.gain for f in flights), budget)
            for f in flights:
                self.assertAlmostEqual(f.gain/budget, f.particle.radius/sum(p.radius for p in selected))
                self.assertFalse(f.advance(f.delay, hud.camera))
                self.assertEqual(f.pose(hud.camera)[:2], f.scatter(hud.camera, f.delay))
            fx.reset()
            for f in flights:
                self.assertTrue(f.advance(f.duration + .001, hud.camera))
                self.assertFalse(f.advance(.1, hud.camera))
            hud.collecting_orbs.clear()

    def test_metal_debris_follows_accepted_sword_and_gun_hits_within_its_limit(self):
        effects = HitShockwaves()
        for source in ("enemy", "player", "sword_ultimate"):
            effects.emit((0, 0), source=source)
        self.assertFalse(effects.debris.pieces)
        self.assertTrue(effects.emit((10, 20), source="sword", key="A"))
        self.assertEqual(len(effects.debris.pieces), 9)
        self.assertFalse(effects.emit((10, 20), source="sword", key="A"))
        self.assertEqual(len(effects.debris.pieces), 9)
        effects.emit((10, 20), source="gun")
        self.assertIn(len(effects.debris.pieces), (11, 12))
        for _ in range(20):
            effects.emit((10, 20), source="sword")
        self.assertEqual(len(effects.debris.pieces), 160)
        effects.update(.3)
        self.assertFalse(effects.waves)
        self.assertEqual(len(effects.debris.pieces), 160)
        effects.update(.7)
        self.assertFalse(effects.debris.pieces)
        effects.emit((10, 20), source="sword")
        effects.reset()
        self.assertFalse(effects.debris.pieces)
        disabled = HitShockwaves({"metal_debris": {"enabled": False}})
        disabled.emit((0, 0), source="sword")
        self.assertFalse(disabled.debris.pieces)

    def test_scattered_orbs_appear_after_the_impact_and_collected_orbs_do_not_wait(self):
        effects = HitShockwaves()
        carriers = effects.emit_energy_particles((0, 0), "#50B8F2", sword=True, collect=True)
        self.assertTrue(all(orb.birth == 0 for orb in carriers))
        self.assertTrue(all(abs(orb.birth - .08) < 1e-9 for orb in effects.particles))
        self.assertEqual(list(visible_orbs(effects, (400, 400), 1, 800, 800)), [])
        effects.update(.09)
        self.assertEqual(len(list(visible_orbs(effects, (400, 400), 1, 800, 800))), len(effects.particles))

    def test_debris_is_visible_in_one_submit_and_leaves_no_pixels_after_expiry(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(192, 192, "파편 표시") as canvas:
            renderer = PicoRenderer({}, {})
            draw = PicoHitShockwaves(renderer)
            try:
                p = canvas.pico
                pixels = (c_ubyte * (192 * 192 * 4))()
                camera = LookAheadCamera(192, 192)
                camera.reset((96, 96))
                effects = HitShockwaves()
                effects.emit((96, 96), source="sword")
                effects.update(.1)

                def lit():
                    renderer.clear("#101820")
                    count = draw.draw_debris(camera, effects)
                    self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                                            pixels, 192 * 4), 0)
                    return count, sum(pixels[i] > 70 for i in range(0, len(pixels), 4))

                with patch.object(p, "SDL_RenderGeometry", wraps=p.SDL_RenderGeometry) as submit:
                    count, visible = lit()
                    self.assertEqual(submit.call_count, 1)
                self.assertEqual(count, 9)
                self.assertGreater(visible, 100)
                buffers = draw.debris.vertices
                effects.update(.05)
                lit()
                self.assertIs(draw.debris.vertices, buffers)
                effects.update(1)
                self.assertEqual(lit(), (0, 0))
            finally:
                draw.close()
                renderer.close()

    def test_gun_ring_is_hidden_by_default_while_its_state_and_debris_remain(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(192, 192, "총탄 고리 숨김") as canvas:
            renderer = PicoRenderer({}, {})
            draw = PicoHitShockwaves(renderer)
            try:
                camera = LookAheadCamera(192, 192)
                camera.reset((96, 96))
                effects = HitShockwaves()
                effects.emit((96, 96), source="gun")
                effects.update(.04)
                draw.draw(camera, effects)
                self.assertEqual(draw.stats["submits"], 0)
                self.assertEqual(len(effects.waves), 1)
                self.assertTrue(effects.debris.pieces)
            finally:
                draw.close()
                renderer.close()

    def test_sword_bursts_split_normal_and_heavy_strength_and_keep_their_limits(self):
        effects = HitShockwaves()
        effects.emit((0, 0), source="gun")
        self.assertFalse(effects.sword_bursts.items)
        effects.emit((0, 0), source="sword", direction=(0, -1), cut_axis=(3, 3))
        effects.emit((0, 0), source="sword", direction=(0, -1), heavy=True)
        normal, heavy = effects.sword_bursts.items
        self.assertAlmostEqual(normal.along, -pi / 2)
        self.assertAlmostEqual(normal.cut, pi / 4)
        self.assertEqual(heavy.cut, heavy.along)
        # 흰 선은 베임선 하나만 남기므로 베기에는 속도선과 직선 검광이 없다.
        for name, counts in (("streaks", (0, 0)), ("embers", (12, 44)), ("smears", (0, 0)),
                             ("lances", (4, 5)), ("lines", (2, 5)), ("seam_sparks", (3, 8))):
            self.assertEqual((len(getattr(normal, name)), len(getattr(heavy, name))), counts, name)
        sweeps = HitShockwaves()
        sweeps.emit((0, 0), source="sword", sweep=True)
        sweeps.emit((0, 0), source="sword", sweep=True, heavy=True)
        for name, counts in (("streaks", (30, 96)), ("embers", (60, 240)), ("smears", (2, 3)),
                             ("lances", (0, 0)), ("lines", (0, 0)), ("seam_sparks", (0, 0))):
            self.assertEqual(tuple(len(getattr(item, name)) for item in sweeps.sword_bursts.items), counts, name)
        # 강타 상한을 넘으면 평타 강도로 낮추고, 전체 상한을 넘으면 오래된 것부터 지운다.
        for _ in range(12):
            effects.emit((0, 0), source="sword", heavy=True)
        self.assertEqual(len(effects.sword_bursts.items), 8)
        self.assertLessEqual(sum(item.heavy for item in effects.sword_bursts.items), 3)
        effects.update(.65)
        self.assertEqual(len(effects.sword_bursts.items), 8)
        effects.update(.02)
        self.assertFalse(effects.sword_bursts.items)
        effects.emit((0, 0), source="sword")
        effects.reset()
        self.assertFalse(effects.sword_bursts.items)
        disabled = HitShockwaves({"sword_burst": {"enabled": False}})
        disabled.emit((0, 0), source="sword")
        self.assertFalse(disabled.sword_bursts.items)

    def test_only_the_last_combo_strike_is_heavy_and_cut_follows_the_drawn_slash(self):
        app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True)
        app.combat = SimpleNamespace(attack_steps=[SimpleNamespace(strike_id=7, clip_name="combo_04/e"),
                                                   SimpleNamespace(strike_id=6, clip_name="combo_03/e")])
        self.assertTrue(app.is_finishing_strike(7))
        self.assertFalse(app.is_finishing_strike(6))
        self.assertFalse(app.is_finishing_strike(99))
        mark = SimpleNamespace(strike_id=7, target_id="A", points=(Vec2(0, 0), Vec2(5, 5), Vec2(10, 20)))
        app.sword_effects = SimpleNamespace(contact_effects=SimpleNamespace(slashes=[mark]))
        self.assertEqual(app.slash_axis(7, "A"), (10, 20))
        self.assertIsNone(app.slash_axis(7, "B"))

    def test_sword_burst_layers_draw_heavier_hits_larger_and_clear_after_expiry(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(512, 512, "검 충격파") as canvas:
            renderer = PicoRenderer({}, {})
            draw = PicoHitShockwaves(renderer)
            try:
                p = canvas.pico
                camera = LookAheadCamera(512, 512)
                camera.reset((256, 256))
                pixels = (c_ubyte * (512 * 512 * 4))()
                lit, vertices = [], draw.bursts.vertices
                for heavy in (False, True):
                    effects = HitShockwaves({"metal_debris": {"enabled": False}})
                    effects.emit((256, 256), source="sword", heavy=heavy)
                    effects.update(.06)
                    renderer.clear("#101820")
                    draw.draw_overlay(camera, effects)
                    self.assertLessEqual(draw.bursts.stats["submits"], 8)
                    self.assertIs(draw.bursts.vertices, vertices)
                    self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                                           pixels, 512 * 4), 0)
                    lit.append(sum(pixels[i] > 90 for i in range(0, len(pixels), 4)))
                self.assertGreater(lit[0], 300)
                self.assertGreater(lit[1], lit[0] * 1.8)
                effects.update(1)
                draw.draw_overlay(camera, effects)
                self.assertEqual(draw.bursts.stats, dict(bursts=0, submits=0))
            finally:
                draw.close()
                renderer.close()

    def test_merge_priority_expiry_reset_and_disabled(self):
        effects = HitShockwaves({"max_count": 3})
        self.assertTrue(effects.emit((10, 20), source="player", key="player"))
        self.assertFalse(effects.emit((10, 20), source="player", key="player"))
        for i in range(6):
            effects.emit((i, 20), key=("enemy", i))
        self.assertEqual(len(effects.waves), 3)
        self.assertEqual(effects.waves[0].source, "player")
        effects.update(.04)
        self.assertFalse(effects.last_emission)
        self.assertTrue(effects.emit((10, 20), source="player", key="player"))
        effects.update(1)
        self.assertFalse(effects.waves)
        effects.reset()
        self.assertEqual(effects.time_seconds, 0)
        self.assertFalse(effects.last_emission)
        self.assertFalse(HitShockwaves({"enabled": False}).emit((1, 2)))

    def test_actual_player_damage_and_enemy_contact_keep_gameplay_and_pause(self):
        app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True)
        app.hud = MovementHud(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                              ROOT / "samples/ui_unit_test_v2/hud_sample.json")
        app.bind_hud_world()
        before = app.hud.state.hud.player_health.current
        app.apply_player_damage(0)
        self.assertFalse(app.hit_shockwaves.waves)
        app.apply_player_damage(25)
        self.assertEqual(app.hud.state.hud.player_health.current, before - 25)
        self.assertEqual([wave.source for wave in app.hit_shockwaves.waves], ["player"])
        app.hit_shockwaves.reset()
        # 정지 표적의 좌표만 지정하고 그리기 자원은 불러오지 않는다.
        app.hud.enemies["test"] = {"health": app.hud.state.hud.player_health}
        impact = GunImpact(Vec2(91, 73), Vec2(0, -4), 25)
        app.on_gun_hit("test", impact)
        self.assertEqual(app.hit_shockwaves.waves[0].origin, (91, 73))
        self.assertEqual(app.hit_shockwaves.waves[0].source, "gun")
        self.assertEqual(app.hit_shockwaves.waves[0].direction, (0, -1))
        self.assertEqual(app.hit_shockwaves.waves[0].radius_pixels, 64)
        app.hit_shockwaves.reset()
        app.set_energy_level(3)
        app.on_gun_hit("test", impact)
        self.assertEqual(app.hit_shockwaves.waves[0].radius_pixels, 96)
        app.paused = True
        age = app.hit_shockwaves.time_seconds
        app.update(.05)
        self.assertEqual(app.hit_shockwaves.time_seconds, age)
        app.hit_shockwaves.reset()
        self.assertFalse(app.hit_shockwaves.waves)

    def test_software_visibility_buffer_reuse_and_expiry(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(192, 192, "충격파 표시") as canvas:
            renderer = PicoRenderer({}, {})
            draw = PicoHitShockwaves(renderer)
            try:
                effects = HitShockwaves()
                effects.emit((96, 96), source="player")
                effects.update(.06)
                camera = LookAheadCamera(192, 192)
                camera.reset((96, 96))
                renderer.clear("#101820")
                draw.draw(camera, effects)
                self.assertEqual(draw.stats["submits"], 1)
                data, vertices, indices = draw.data, draw.vertices, draw.indices
                effects.update(.02)
                draw.draw(camera, effects)
                self.assertIs(draw.data, data)
                self.assertIs(draw.vertices, vertices)
                self.assertIs(draw.indices, indices)
                self.assertEqual(draw.stats["buffer_allocations"], 0)
                pixels = (c_ubyte * (192 * 192 * 4))()
                p = canvas.pico
                self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                                        pixels, 192 * 4), 0)
                self.assertGreater(sum(pixels[i] > 60 for i in range(0, len(pixels), 4)), 100)
                for direction in ((1, 0), (0, 1)):
                    effects.reset()
                    effects.emit((96, 96), source="player", direction=direction)
                    effects.update(.06)
                    renderer.clear("#101820")
                    draw.draw(camera, effects)
                    self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                                           pixels, 192 * 4), 0)
                    visible = [i for i in range(192 * 192) if pixels[4 * i] > 40]
                    xs, ys = [i % 192 for i in visible], [i // 192 for i in visible]
                    width, height = max(xs) - min(xs), max(ys) - min(ys)
                    if direction[0]:
                        self.assertGreater(height, width * 2)
                    else:
                        self.assertGreater(width, height * 2)
                effects.reset()
                effects.emit((96, 96), source="sword", direction=(0, -1))
                effects.update(.045)
                draw.draw(camera, effects)
                self.assertEqual(draw.stats["submits"], 0)
                effects.update(1)
                draw.draw(camera, effects)
                self.assertEqual(draw.stats["submits"], 0)
                assert_gun_ring_animation(self, canvas, renderer, draw, 192, 192)
                assert_offscreen_geometry(self, canvas, renderer, draw, 192, 192)
            finally:
                draw.close()
                renderer.close()


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 OpenGL 선택 실행")
class ShockwaveGlTests(unittest.TestCase):
    def test_gpu_draw_uses_one_submit_reuses_data_and_passes_feature_guard(self):
        environment = dict(os.environ)
        environment.pop("SDL_VIDEODRIVER", None)
        with patch.dict(os.environ, environment, clear=True), PicoCanvas(800, 240, "충격파 GPU") as canvas:
            with Uhd630Profile(canvas.pico) as guard:
                renderer = PicoRenderer({}, {})
                draw = PicoHitShockwaves(renderer)
                try:
                    self.assertIsNotNone(draw.native)
                    effects = HitShockwaves()
                    effects.emit((200, 120), source="player")
                    effects.emit((230, 120), color="#50B8F2")
                    camera = LookAheadCamera(800, 240)
                    camera.reset((400, 120))
                    for age in (.04, .08, .04):
                        effects.update(age)
                        renderer.clear("#101820")
                        with patch.object(draw.native, "glDrawArraysInstanced",
                                          wraps=draw.native.glDrawArraysInstanced) as submit:
                            draw.draw(camera, effects)
                            self.assertEqual(submit.call_count, 1)
                        self.assertEqual(draw.stats["upload_bytes"], len(effects.waves) * 48)
                    effects.reset()
                    effects.emit((400, 120), source="sword", direction=(1, 0), heavy=True)
                    effects.update(.045)
                    renderer.clear("#101820")
                    draw.draw_overlay(camera, effects)
                    self.assertEqual(draw.bursts.stats, dict(bursts=1, submits=5))
                    p = canvas.pico
                    pixels = (c_ubyte * (800 * 240 * 4))()
                    self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                                            pixels, 800 * 4), 0)
                    self.assertGreater(sum(max(pixels[i:i + 3]) > 150 for i in range(0, len(pixels), 4)), 400)
                    assert_gun_ring_animation(self, canvas, renderer, draw, 800, 240, overdrive=True)
                    assert_offscreen_geometry(self, canvas, renderer, draw, 800, 240)
                    orbs = draw.energy_particles
                    effects.reset()
                    effects.particles.extend(
                        [EnergyParticle((300, 120), (0, 0), 4, 0, .5, "#FFFFFF", (1, 1, 1))] * 1025)
                    with patch.object(orbs.native, "render", wraps=orbs.native.render) as submit:
                        orbs.draw(camera, effects)
                    self.assertEqual([call.args[1] for call in submit.call_args_list], [1024, 1])
                    self.assertFalse(guard.violations)
                finally:
                    draw.close()
                    renderer.close()


if __name__ == "__main__":
    unittest.main()
