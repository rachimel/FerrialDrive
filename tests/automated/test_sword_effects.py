"""레벨별 검 범위·같은 면의 명중·중복 방지·잔상과 고속 타격 경계를 검사한다."""

import json
import ctypes as ct
from math import cos, pi
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.geometry import Vec2, point_in_polygon
from ferrial_drive.combat.movement_combat import AttackStep
from ferrial_drive.combat.sword_effects import BladeTrajectory, SwordEffects, SwordTarget, camera_root
from ferrial_drive.rendering.energy_tones import energy_tones

ROOT = Path(__file__).resolve().parents[2]


def settings():
    data = json.loads((ROOT / "samples/sword_movement/movement_config.json").read_text(encoding="utf-8"))["sword_effects"]
    data["active_phase_windows"] = [[0, 1]] * 4
    data["body_wind"]["enabled"] = False
    # 동작 검사는 튜닝 값과 분리한 고정 수치로 비교한다.
    for profile, reach, life, count, echo_life in zip(data["levels"],
            (1.3, 1.8, 2.4), (0.1, 0.18, 0.26), (0, 3, 6), (0.08, 0.15, 0.22)):
        profile.update(reach_scale=reach, trail_seconds=life, echo_count=count, echo_seconds=echo_life)
    data["thrust_width_ratio"] = 0.25
    return data


def make_effects(config=None):
    trajectory = BladeTrajectory({"combo_01/e": [(0, Vec2(), Vec2(100, 0)), (1, Vec2(), Vec2(100, 100))]})
    return SwordEffects(trajectory, config or settings(), scale=1, project=lambda point: point, easing="linear")


def step(start=0, end=1, strike_id=1, origin=(0, 0)):
    return AttackStep(strike_id, "combo_01/e", start, end, 1, end - start, origin, origin)


class SwordEffectTests(unittest.TestCase):
    def test_contact_numba_matches_python_vertex_buffer(self):
        import pico2d.pico2d as pico
        from ferrial_drive.combat.sword_contact import MetalSpark, SlashMark, SwordContactEffects
        from ferrial_drive.rendering.pico_sword_effects import PicoSwordEffects

        config = settings()["contact_effects"]
        contact = SwordContactEffects(config)
        contact.time_seconds = .25
        contact.slashes = [
            SlashMark(1, str(index), (Vec2(100.33 + index * .17, 100.71),
                                      Vec2(120.23 + index * .17, 130.19),
                                      Vec2(160.84 + index * .17, 160.47)),
                      material="metal", age_seconds=age)
            for index, age in enumerate((.01, .15, .25, .4, .58))
        ]
        contact.sparks = [
            MetalSpark(Vec2(120, 130), Vec2(75, -30), .15, .3, 2),
            MetalSpark(Vec2(90.33, 200.71), Vec2(-45, 25), .04, .3, 1.5, .85),
            MetalSpark(Vec2(78, 52), Vec2(0, 0), .20, .3, 3),
        ]
        camera = SimpleNamespace(position=(15.27, -12.81), screen_center=(960, 540),
                                 feedback_offset_pixels=(1.75, -.5), zoom=1.37)
        submitted = []

        def capture(_renderer, _texture, vertices, vertex_count, indices, index_count):
            submitted.append((ct.string_at(vertices, vertex_count * ct.sizeof(pico.SDL_Vertex)),
                              tuple(indices[:index_count])))
            return 0

        fake = SimpleNamespace(SDL_Vertex=pico.SDL_Vertex, renderer=None, SDL_BLENDMODE_BLEND=1, SDL_BLENDMODE_ADD=2,
                               SDL_GetRenderDrawBlendMode=lambda _renderer, mode: None,
                               SDL_SetRenderDrawBlendMode=lambda _renderer, mode: None,
                               SDL_RenderGeometry=capture)
        effects = SimpleNamespace(contact_effects=contact)
        for compiled in (False, True):
            renderer = PicoSwordEffects(SimpleNamespace(pico=fake))
            if renderer._contact_kernel is None:
                self.skipTest("Numba를 사용할 수 없다.")
            if not compiled:
                renderer._contact_kernel = None
                renderer._spark_kernel = None
            renderer.draw_contacts(effects, camera)
        self.assertEqual(len(submitted), 4)
        self.assertEqual(submitted[:2], submitted[2:])

    def test_contact_buffers_keep_storage_and_reindex_sparks_after_ribbons_expire(self):
        import pico2d.pico2d as pico
        from ferrial_drive.rendering.pico_sword_effects import _SwordContactBuffers

        buffers = _SwordContactBuffers()
        vertex_count, index_count = buffers.prepare(pico, 2, 1, 1)
        vertices, indices = buffers.vertices, buffers.indices
        self.assertEqual((vertex_count, index_count), (19, 54))
        self.assertEqual(indices[48:54], [15, 16, 17, 15, 17, 18])
        self.assertEqual(buffers.prepare(pico, 2, 0, 1), (4, 6))
        self.assertEqual(indices[:6], [0, 1, 2, 0, 2, 3])
        self.assertEqual(buffers.prepare(pico, 2, 0, 0), (0, 0))
        self.assertEqual(buffers.prepare(pico, 2, 1, 1), (19, 54))
        self.assertIs(buffers.vertices, vertices)
        self.assertIs(buffers.indices, indices)
        self.assertTrue(all(0 <= index < vertex_count for index in indices[:index_count]))

    def test_slash_tones_keep_hue_and_do_not_invent_color_for_grey(self):
        tones = energy_tones("#9DDFEA")
        self.assertEqual(tones["core"], (255, 255, 255))
        for name in ("glow", "body", "pale"):
            red, green, blue = tones[name]
            self.assertTrue(red < green <= blue, name)
        self.assertLess(tones["glow"][0], tones["body"][0])
        self.assertLess(tones["body"][0], tones["pale"][0])
        for name in ("body", "pale"):
            self.assertEqual(len(set(energy_tones("#FFFFFF")[name])), 1, name)

    def test_slash_draws_blended_layers_before_the_additive_core(self):
        import pico2d.pico2d as pico
        from ferrial_drive.combat.sword_contact import SlashMark, SwordContactEffects
        from ferrial_drive.rendering.pico_sword_effects import PicoSwordEffects

        contact = SwordContactEffects(settings()["contact_effects"])
        contact.slashes = [SlashMark(1, "A", (Vec2(0, 0), Vec2(50, 0), Vec2(80, 0), Vec2(100, 0)))]
        modes, counts = [], []
        fake = SimpleNamespace(SDL_Vertex=pico.SDL_Vertex, renderer=None, SDL_BLENDMODE_BLEND=1, SDL_BLENDMODE_ADD=2,
                               SDL_GetRenderDrawBlendMode=lambda _renderer, mode: None,
                               SDL_SetRenderDrawBlendMode=lambda _renderer, mode: modes.append(mode),
                               SDL_RenderGeometry=lambda *args: counts.append(args[-1]) or 0)
        camera = SimpleNamespace(position=(0, 0), screen_center=(0, 0), feedback_offset_pixels=(0, 0), zoom=1)
        PicoSwordEffects(SimpleNamespace(pico=fake)).draw_contacts(
            SimpleNamespace(contact_effects=contact), camera)
        self.assertEqual(modes[:2], [1, 2])
        self.assertEqual(counts[0], 2 * counts[1])

    def test_contact_slash_follows_actual_tip_path_and_sparks_require_metal(self):
        for material in ("generic", "metal"):
            effect = make_effects()
            target = SwordTarget("inside", Vec2(50,25), 3, material)
            effect.update(.5, [step(0,.5)], 1, [target])
            contact = effect.contact_effects
            self.assertEqual(len(contact.slashes), 1)
            mark = contact.slashes[0]
            self.assertEqual(mark.points[1], target.center)
            self.assertEqual(mark.target_id, target.target_id)
            pairs = [(s.tip_a,s.tip_b) for s in effect.sections]
            a,b = min(pairs,key=lambda pair: ((pair[0]+pair[1])*.5-target.center).length)
            direction = (mark.points[-1]-mark.points[0]).normalized()
            base = (b-a).normalized()
            self.assertGreaterEqual(direction.x*base.x+direction.y*base.y, cos(6*pi/180)-1e-8)
            self.assertEqual(mark.material, material)
            self.assertEqual(bool(contact.sparks), material == "metal")
            life = max(effect.settings["contact_effects"][key] for key in ("slash_seconds", "spark_seconds"))
            effect.update(life + .01, [], 1, [target])
            self.assertFalse(contact.slashes)
            self.assertFalse(contact.sparks)

    def test_misses_emit_no_contact_vfx_and_reset_clears_hit_particles(self):
        effect = make_effects()
        effect.update(.5, [step(0,.5)], 1)
        self.assertFalse(effect.contact_effects.slashes)
        self.assertFalse(effect.contact_effects.sparks)
        effect.update(.3, [step(.5,.8)], 1, [SwordTarget("A",Vec2(50,60),40,"metal")])
        self.assertTrue(effect.contact_effects.sparks)
        effect.reset()
        self.assertFalse(effect.contact_effects.slashes)
        self.assertFalse(effect.contact_effects.sparks)

    def test_slash_shows_full_length_at_once_then_erases_along_the_cut_while_thinning(self):
        effect = make_effects()
        target = SwordTarget("A",Vec2(50,25),3)
        effect.update(.5,[step(0,.5)],1,[target])
        contact = effect.contact_effects
        mark = contact.slashes[0]
        life = contact.settings["slash_seconds"]
        strokes = []
        for age in (0, .03, .045, .1, .16, life):
            mark.age_seconds = age
            strokes.append(contact.slash_stroke(mark))
        start, end, erase, width = strokes[0]
        self.assertEqual((start, end, erase), (mark.points[0], mark.points[-1], 0))
        self.assertGreater(width, mark.size_scale)
        self.assertEqual([stroke[2] for stroke in strokes[:3]], [0, 0, 0])
        erased = [stroke[2] for stroke in strokes[2:]]
        widths = [stroke[3] for stroke in strokes]
        self.assertEqual(erased, sorted(erased))
        self.assertGreater(erased[-1], .9)
        self.assertEqual(widths, sorted(widths, reverse=True))
        self.assertEqual(widths[-1], 0)
        self.assertGreater((strokes[1][1] - strokes[1][0]).length, (end - start).length)

    def test_contact_size_and_angles_are_bounded_and_stay_fixed_after_spawn(self):
        scales = []
        for strike_id in range(1,21):
            effect = make_effects()
            effect.update(.5,[step(0,.5,strike_id)],1,[SwordTarget("A",Vec2(50,25),3,"metal")])
            mark = effect.contact_effects.slashes[0]
            self.assertTrue(.9 <= mark.size_scale <= 1.1)
            self.assertLessEqual(abs(mark.angle_offset_degrees),6)
            self.assertLessEqual(abs(mark.spark_angle_offset_degrees),6)
            state = (mark.points,mark.size_scale,mark.angle_offset_degrees,mark.spark_angle_offset_degrees)
            effect.update(.01,[],1)
            self.assertEqual(state,(mark.points,mark.size_scale,mark.angle_offset_degrees,mark.spark_angle_offset_degrees))
            scales.append(mark.size_scale)
        self.assertGreater(len(set(scales)),10)

    def test_higher_energy_extends_real_collision_and_visible_geometry_together(self):
        target = SwordTarget("outside", Vec2(210, 105), 1)
        maxima, hits = [], []
        for level in (1, 2, 3):
            effect = make_effects()
            effect.update(1, [step()], level, [target])
            maxima.append(max(v.x for s in effect.hit_sections for v in s.vertices))
            hits.append(effect.hits[:])
            self.assertTrue(all(s in effect.hit_sections for s in effect.sections))
        self.assertLess(maxima[0], maxima[1])
        self.assertLess(maxima[1], maxima[2])
        self.assertEqual(hits[:2], [[], []])
        self.assertEqual(hits[2], [(1, "outside")])

    def test_contact_sizes_scale_with_energy_without_changing_spark_count_speed_or_lifetime(self):
        baseline = None
        for level, size_scale in ((1, 1), (2, 1.25), (3, 1.5)):
            with self.subTest(level=level):
                effect = make_effects()
                effect.update(.5, [step(0, .5)], level, [SwordTarget("A", Vec2(50, 25), 3, "metal")])
                contact = effect.contact_effects
                mark = contact.slashes[0]
                spark = contact.sparks[0]
                sizes = ((mark.points[-1] - mark.points[0]).length, mark.size_scale, spark.width_pixels)
                if baseline is None:
                    baseline = sizes, spark.velocity.length, spark.lifetime_seconds, len(contact.sparks)
                for actual, base in zip(sizes, baseline[0]):
                    self.assertAlmostEqual(actual, base * size_scale)
                self.assertEqual(spark.size_scale, size_scale)
                self.assertAlmostEqual(spark.velocity.length, baseline[1])
                self.assertEqual(spark.lifetime_seconds, baseline[2])
                self.assertEqual(len(contact.sparks), baseline[3])
                effect.update(.01, [], 1)
                self.assertEqual(mark.size_scale, sizes[1])
                self.assertEqual(spark.size_scale, size_scale)

    def test_one_hit_per_target_per_strike_and_next_strike_can_hit_again(self):
        effect = make_effects()
        target = SwordTarget("inside", Vec2(50, 25), 3)
        effect.update(0.5, [step(0, 0.5)], 3, [target])
        self.assertEqual(effect.hits, [(1, "inside")])
        effect.update(0.5, [step(0.5, 1)], 3, [target])
        self.assertEqual(effect.hits, [])
        effect.update(1, [step(strike_id=2)], 3, [target])
        self.assertEqual(effect.hits, [(2, "inside")])

    def test_fading_visual_trail_has_no_lingering_hitbox(self):
        effect = make_effects()
        effect.update(1, [step()], 3)
        self.assertTrue(effect.sections)
        effect.update(0.01, [], 3, [SwordTarget("late", Vec2(50, 50), 2)])
        self.assertTrue(effect.sections)
        self.assertEqual(effect.hit_sections, [])
        self.assertEqual(effect.hits, [])

    def test_windup_and_recovery_do_not_emit_or_hit(self):
        config = settings()
        config["active_phase_windows"] = [[0.4, 0.6]] * 4
        effect = make_effects(config)
        effect.update(0.3, [step(0, 0.3)], 3)
        self.assertEqual(effect.sections, [])
        self.assertEqual(effect.echoes, [])
        effect.update(0.3, [step(0.7, 1)], 3)
        self.assertEqual(effect.hit_sections, [])

    def test_frame_rates_and_whole_strike_in_one_update_do_not_tunnel(self):
        for fps in (1, 30, 60, 144):
            effect, hits = make_effects(), []
            for index in range(fps):
                effect.update(1 / fps, [step(index / fps, (index + 1) / fps)], 3,
                              [SwordTarget("thin", Vec2(120, 60), 0.2)])
                hits.extend(effect.hits)
            self.assertEqual(hits, [(1, "thin")])

    def test_echo_limits_level_drop_and_expiry(self):
        for level, count in ((1, 0), (2, 3), (3, 6)):
            effect = make_effects()
            effect.update(1, [step()], level)
            self.assertEqual(len(effect.echoes), count)
            self.assertTrue(all(e.position_m == (0, 0) for e in effect.echoes))
            effect.update(0.3, [], level)
            self.assertEqual(effect.echoes, [])
            self.assertEqual(effect.sections, [])
        effect = make_effects()
        effect.update(1, [step()], 3)
        effect.update(0, [], 1)
        self.assertEqual(effect.echoes, [])

    def test_strike_boundaries_do_not_join_distant_ribbons(self):
        effect = make_effects()
        first = step(0, 0.5)
        second = step(0, 0.5, strike_id=2, origin=(1000, 0))
        effect.update(1, [first, second], 3)
        for section in effect.hit_sections:
            self.assertLess(max(v.x for v in section.vertices) - min(v.x for v in section.vertices), 300)

    def test_dash_extends_visible_and_real_reach_beyond_normal_strike(self):
        normal, dash = make_effects(), make_effects()
        target = SwordTarget("dash_only", Vec2(300, 150), 1)
        normal.update(1, [step()], 3, [target])
        dash_step = AttackStep(1, "combo_01/e", 0, 1, 1, 1, (0, 0), (0, 0), dash=True)
        dash.update(1, [dash_step], 3, [target])
        self.assertEqual(normal.hits, [])
        self.assertEqual(dash.hits, [(1, "dash_only")])
        self.assertGreater(max(v.x for s in dash.hit_sections for v in s.vertices),
                           max(v.x for s in normal.hit_sections for v in s.vertices))

    def test_sample_and_camera_root_are_independent_of_game_assets(self):
        sample = BladeTrajectory.load(ROOT / "samples/sword_movement/trail_sample.json")
        self.assertEqual(len(sample.clips), 32)
        root, tip = sample.pose("combo_01/e", 0.25, 1, 1)
        _, enlarged = sample.pose("combo_01/e", 0.25, 1, 1.3)
        self.assertAlmostEqual((enlarged - root).length, (tip - root).length * 1.3)
        camera = {"position": [0, -10, 10], "target": [0, 0, 0], "size": [100, 100], "width_cm": 100}
        self.assertEqual(camera_root(camera), Vec2(50, 50))

    def test_invalid_level_and_time_fail(self):
        for seconds, level in ((-1, 1), (float("nan"), 1), (0, 0), (0, 4), (0, True)):
            with self.assertRaises(ValueError):
                make_effects().update(seconds, [], level)

    def test_training_reset_precedes_same_frame_dash_energy_and_attack_inputs(self):
        from ferrial_drive.combat.movement_application import MovementApplication
        app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True)
        app.playback = Mock()
        app.script = [{"frame": 1, "reset": True, "keys": ["left_shift"],
                       "energy_level": 3, "attack_held": True}]
        app.update(1 / 60)
        self.assertEqual(app.keys, {"left_shift"})
        self.assertEqual(app.energy_level, 3)
        self.assertTrue(app.attack_held)

    def test_y_margin_relaxes_hit_without_distorting_visible_trail(self):
        trajectory = BladeTrajectory({"combo_01/e": [(0, Vec2(), Vec2(100, 0)),
                                                     (1, Vec2(), Vec2(110, 0))]})
        results = []
        for margin in (0, 1.5):
            config = settings()
            config["hit_y_margin_m"] = margin
            effect = SwordEffects(trajectory, config, scale=1, project=lambda value: value,
                                  easing="linear", y_pixels_per_meter=8)
            target = SwordTarget("y_near_miss", Vec2(60, 10), 1)
            effect.update(1, [step()], 1, [target])
            results.append(effect.hits[:])
            self.assertFalse(point_in_polygon(target.center, effect.hit_sections[-1].vertices))
        self.assertEqual(results, [[], [(1, "y_near_miss")]])

    def test_thrust_chevron_faces_tip_and_both_wings_are_in_hit_polygon(self):
        trajectory = BladeTrajectory({"combo_03/e": [(0, Vec2(), Vec2(100, 0)),
                                                     (1, Vec2(), Vec2(110, 0))]})
        effect = SwordEffects(trajectory, settings(), scale=1, project=lambda value: value, easing="linear")
        thrust = AttackStep(1, "combo_03/e", 0, 1, 1, 1, (0, 0), (0, 0))
        effect.update(1, [thrust], 3)
        section = effect.hit_sections[-1]
        left, tip, right = section.chevron
        self.assertGreater(tip.x, left.x)
        self.assertGreater(tip.x, right.x)
        self.assertGreater(left.y, tip.y)
        self.assertLess(right.y, tip.y)
        self.assertTrue(all(point_in_polygon(wing, section.hit_vertices) for wing in section.chevron))

    def test_level_one_thrust_total_width_is_quarter_original_blade_length(self):
        config = settings()
        trajectory = BladeTrajectory({"combo_03/e": [(0, Vec2(), Vec2(100, 0)),
                                                     (1, Vec2(), Vec2(110, 0))]})
        for level in (1, 2, 3):
            for dash in (False, True):
                with self.subTest(level=level, dash=dash):
                    effect = SwordEffects(trajectory, config, scale=1, project=lambda value: value, easing="linear")
                    thrust = AttackStep(1, "combo_03/e", 0, 1, 1, 1, (0, 0), (0, 0), dash=dash)
                    effect.update(1, [thrust], level)
                    left, _, right = effect.hit_sections[-1].chevron
                    growth = config["levels"][level - 1]["reach_scale"] / config["levels"][0]["reach_scale"]
                    if dash:
                        growth *= config["dash_reach_scale"]
                    self.assertAlmostEqual((left - right).length, 110 * 0.25 * growth, delta=1e-5)

    def test_rebased_level_one_preserves_previous_level_three_and_higher_levels_are_stronger(self):
        config = json.loads((ROOT / "samples/sword_movement/movement_config.json").read_text(encoding="utf-8"))["sword_effects"]
        first, second, third = config["levels"]
        # 색상은 별도 표현 설정이다. 범위·수명·잔상의 기준만 보존한다.
        for name, value in {"reach_scale": 2.9, "trail_seconds": 0.26, "trail_opacity": 0.5,
                            "echo_count": 0, "echo_seconds": 0.22, "echo_opacity": 0.3}.items():
            self.assertEqual(first[name], value)
        for name in ("reach_scale", "trail_seconds", "trail_opacity", "echo_count", "echo_tint_mix"):
            self.assertLess(first[name], second[name])
            self.assertLess(second[name], third[name])
        # 돌찌르기 폭은 범위를 키워도 유지한다. 폭 계산이 레벨 1 reach_scale로 나누므로 비율은 이전 값(2.4 기준)을 보존한다.
        self.assertAlmostEqual(config["thrust_width_ratio"], 0.25 * 2.4 / 1.3)
        self.assertGreater(config["thrust_outer_half_width_pixels"], config["thrust_core_half_width_pixels"])
        self.assertGreater(config["thrust_core_half_width_pixels"], 0)

    def test_echo_keeps_energy_color_from_creation_and_blend_amount(self):
        effect = make_effects()
        effect.update(1, [step()], 3, energy_color="#FF0000")
        self.assertTrue(effect.echoes)
        self.assertTrue(all(e.tint == (1, 0, 0) for e in effect.echoes))

        self.assertTrue(all(e.tint_mix == effect.profiles[2]["echo_tint_mix"] for e in effect.echoes))
        effect.update(0.001, [], 3, energy_color="#0000FF")
        self.assertTrue(all(e.tint == (1, 0, 0) for e in effect.echoes))

    def test_trail_color_can_change_without_recoloring_echoes(self):
        effect = make_effects()
        effect.update(.3, [step(0, .3)], 3, energy_color="#0000FF", trail_color="#FF0000")
        self.assertTrue(effect.sections)
        self.assertTrue(all(section.color == "#FF0000" for section in effect.sections))
        self.assertTrue(effect.echoes)
        self.assertTrue(all(echo.tint == (0, 0, 1) for echo in effect.echoes))


if __name__ == "__main__":
    unittest.main()


class SwordMultiWindowTests(unittest.TestCase):
    """한 타격의 여러 유효 구간은 구간마다 같은 표적을 다시 맞힌다."""

    def target(self):
        # 칼날은 0→1초 동안 0°→45°를 쓴다. 0.5초 무렵(약 27°)에 지나는 길목의 표적.
        return SwordTarget("t", Vec2(80, 40), 12, "generic", None)

    def run_windows(self, windows):
        config = settings()
        config["active_phase_windows"] = [windows] + [[0, 1]] * 3
        effects = make_effects(config)
        effects.update(1, [step()], 1, [self.target()])
        return [target for _, target in effects.hits]

    def test_single_window_hits_once(self):
        self.assertEqual(self.run_windows([0, 1]), ["t"])

    def test_two_windows_covering_the_target_hit_twice(self):
        self.assertEqual(self.run_windows([[0, .6], [.4, 1]]), ["t", "t"])

    def test_window_that_misses_the_target_adds_no_hit(self):
        self.assertEqual(self.run_windows([[0, .6], [.95, 1]]), ["t"])
