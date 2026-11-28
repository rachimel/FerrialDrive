"""전체 KeyFrame 위상·변위 계약과 선택적 실제 OpenGL 보간 품질을 검사한다."""

import ctypes as ct
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ferrial_drive.rendering.gl_pass import TexturedQuadPass
from ferrial_drive.rendering.motion_vectors import (EASING_CODES, MotionClip, MotionPair, decode_vector,
                                                    encode_vector, frame_interval, load_clip,
                                                    premultiply_rgba, target_phase)
from ferrial_drive.rendering.part_upscale import render_target
from ferrial_drive.rendering.pico_interpolation import PicoFrameInterpolator
from samples.frame_interpolation.fixture import build_clip, reference_shader


ROOT = Path(__file__).resolve().parents[2]
SCENE_CONFIG = ROOT / "samples/frame_interpolation/scenes.json"


def pixel_metrics(reference, candidate):
    if len(reference) != len(candidate) or len(reference) % 4:
        raise ValueError("같은 크기의 RGBA 비교가 필요하다.")
    union = intersection = error = 0
    for index in range(0, len(reference), 4):
        ra, ca = reference[index + 3], candidate[index + 3]
        if ra or ca:
            union += 1
            error += sum(abs(reference[index + c] - candidate[index + c]) for c in range(4))
        if ra >= 128 and ca >= 128:
            intersection += 1
    mask_union = sum(reference[i] >= 128 or candidate[i] >= 128 for i in range(3, len(reference), 4))
    return {"premultiplied_mae_in_visible_union": error / (max(1, union) * 4 * 255),
            "alpha_iou": intersection / mask_union if mask_union else 1.0}


class MotionContractTests(unittest.TestCase):
    def test_signed_subpixel_vectors_and_out_of_range(self):
        for value in ((0, 0), (42.5, -11.25), (-512, 511.984375)):
            self.assertEqual(decode_vector(encode_vector(*value)), value)
        for value in (float("nan"), float("inf"), 512, -513):
            with self.assertRaises(ValueError):
                encode_vector(value, 0)

    def test_smoothstep_is_applied_once_to_whole_keyframe_span(self):
        goal = target_phase(0.25)
        self.assertEqual(goal, 0.15625)
        index, alpha = frame_interval(goal, 6)
        self.assertEqual(index, 0)
        self.assertEqual(alpha, 0.9375)
        # 원본 경계를 통과해도 전체 목표 위상의 속도가 끊기지 않는다.
        left, right = target_phase(0.5 - 1e-5), target_phase(0.5 + 1e-5)
        self.assertAlmostEqual((right - left) / 2e-5, 1.5, places=6)
        self.assertEqual(frame_interval(target_phase(1), 6), (5, 1))
        self.assertEqual(target_phase(0.25, start=0.2, end=0.8), 0.29375)
        self.assertEqual(target_phase(0.25, easing="linear"), 0.25)

    def test_accelerated_phase_keeps_duration_and_increases_playback_speed(self):
        self.assertEqual(target_phase(0, easing="accelerate"), 0)
        self.assertEqual(target_phase(1, easing="accelerate"), 1)
        self.assertEqual(target_phase(0.5, easing="accelerate"), 0.1875)
        samples = [target_phase(index/100, easing="accelerate") for index in range(101)]
        speeds = [b-a for a, b in zip(samples, samples[1:])]
        self.assertTrue(all(0 < a < b for a, b in zip(speeds, speeds[1:])))
        self.assertAlmostEqual(sum(speeds), 1)

    def test_quint_phase_keeps_endpoints_and_defers_motion_until_late_in_strike(self):
        self.assertEqual(target_phase(0, easing="quint_in"), 0)
        self.assertEqual(target_phase(1, easing="quint_in"), 1)
        self.assertEqual(target_phase(0.5, easing="quint_in"), 1/32)
        self.assertLess(target_phase(0.5, easing="quint_in"), target_phase(0.5, easing="accelerate"))
        samples = [target_phase(index/100, easing="quint_in") for index in range(101)]
        speeds = [b-a for a, b in zip(samples, samples[1:])]
        self.assertTrue(all(0 < a < b for a, b in zip(speeds, speeds[1:])))

    def test_invalid_phase_size_and_time(self):
        for value in (-0.1, 1.1, float("inf"), float("nan"), True):
            with self.assertRaises(ValueError):
                target_phase(value)
        for width, duration in ((0, 1), (1, 0), (1, float("nan"))):
            with self.assertRaises(ValueError):
                MotionPair(width, 1, bytes(4), bytes(4), bytes(4), bytes(4), duration)
        with self.assertRaises(ValueError):
            MotionPair(2, 2, bytes(4), bytes(4), bytes(4), bytes(4), 1)
        with self.assertRaises(ValueError):
            MotionClip(())

    def test_premultiplication_keeps_transparent_color_out(self):
        self.assertEqual(premultiply_rgba(bytes((255, 128, 64, 0, 200, 100, 50, 128))),
                         bytes((0, 0, 0, 0, 100, 50, 25, 128)))

    def test_dataset_relative_paths_and_boundary_continuity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "f.rgba").write_bytes(encode_vector(2, -1))
            (root / "b.rgba").write_bytes(encode_vector(-2, 1))
            data = {"schema_version": 1, "size_pixels": [1, 1], "duration_seconds": 0.1,
                    "origin": "top_left", "vector_units": "pixels_per_pair",
                    "vector_encoding": "signed16_rgba_x64", "image_a": "a.png", "image_b": "b.png",
                    "forward_a_to_b": "f.rgba", "backward_b_to_a": "b.rgba"}
            manifest = root / "pair.json"
            manifest.write_text(json.dumps(data), encoding="utf-8")
            colors = {"a.png": bytes((255, 0, 0, 255)), "b.png": bytes((0, 255, 0, 255))}
            def read_image(path):
                self.assertEqual(path.parent, root)
                return 1, 1, colors[path.name]
            clip = load_clip(manifest, read_image)
            self.assertEqual(decode_vector(clip.pairs[0].forward), (2, -1))
            with self.assertRaises(ValueError):
                MotionClip((clip.pairs[0], clip.pairs[0]))
            data["vector_units"] = "pixels_per_second"
            manifest.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_clip(manifest, read_image)


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 OpenGL 검사는 선택 실행한다.")
class MotionGpuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pico2d.pico2d as pico
        from ferrial_drive.rendering import PicoCanvas

        cls.pico = pico
        environment = patch.dict(os.environ, SDL_VIDEODRIVER="windows")
        environment.start()
        cls.addClassCleanup(environment.stop)
        create = pico.SDL_CreateWindow

        def hidden(title, x, y, width, height, flags):
            return create(title, x, y, width, height, (flags & ~pico.SDL_WINDOW_SHOWN) | pico.SDL_WINDOW_HIDDEN)

        canvas = PicoCanvas(1232, 690, "FDrive interpolation GPU check")
        with patch.object(pico, "SDL_CreateWindow", side_effect=hidden):
            canvas.open()
        cls.addClassCleanup(canvas.close)
        cls.interpolator = PicoFrameInterpolator(pico)
        cls.addClassCleanup(cls.interpolator.close)
        config = json.loads(SCENE_CONFIG.read_text(encoding="utf-8"))
        cls.scenes = config["scenes"]
        cls.clips = [build_clip(scene, config["size_pixels"], config["duration_seconds"])
                     for scene in cls.scenes]

    def setUp(self):
        self.phase = .43
        self.easing = "smoothstep"
        self.blur_direction = "trailing"
        self.direction = 1
        self.blur_strength = .65
        self.reference = None
        self.addCleanup(self.close_reference)
        self.select_scene(0)

    def close_reference(self):
        if self.reference is not None:
            self.reference.close()
            self.reference = None

    def select_scene(self, index):
        self.close_reference()
        self.interpolator.set_clip(self.clips[index])
        self.reference = TexturedQuadPass(
            self.pico, fragment_shader=reference_shader(self.scenes[index]),
            extra_uniforms=("phase", "blurSpan", "easing", "blurBias", "playbackDirection", "blurStrength"))

    def read_mode_pixels(self, mode, *, shutter_seconds=0):
        p, pair = self.pico, self.interpolator.pair
        size = pair.width, pair.height
        target = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_TARGET, *size)
        self.assertTrue(target)
        destination = p.SDL_Rect(0, 0, *size)
        try:
            with render_target(p, target):
                if mode == "reference":
                    with self.reference.batch():
                        self.reference.glUniform1f(self.reference.uniforms["phase"], self.phase)
                        self.reference.glUniform1f(self.reference.uniforms["blurSpan"],
                                                   shutter_seconds / self.interpolator.clip.duration_seconds)
                        self.reference.glUniform1f(self.reference.uniforms["blurStrength"], self.blur_strength)
                        self.reference.glUniform1f(self.reference.uniforms["blurBias"],
                                                   {"trailing": -.5, "leading": .5}[self.blur_direction])
                        self.reference.glUniform1f(self.reference.uniforms["playbackDirection"], self.direction)
                        self.reference.glUniform1i(self.reference.uniforms["easing"], EASING_CODES[self.easing])
                        self.reference.draw(self.interpolator.textures[0], size, destination, destination)
                else:
                    self.interpolator.draw(self.phase, destination, mode=mode, easing=self.easing,
                                           shutter_seconds=shutter_seconds, blur_direction=self.blur_direction,
                                           playback_direction=self.direction, blur_strength=self.blur_strength)
                buffer = ct.create_string_buffer(pair.width * pair.height * 4)
                self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                                        buffer, pair.width * 4), 0)
                return buffer.raw
        finally:
            p.SDL_DestroyTexture(target)

    def test_translation_improves_over_hold_and_blend(self):
        reference = self.read_mode_pixels("reference")
        motion = pixel_metrics(reference, self.read_mode_pixels("motion"))
        for mode in ("hold", "blend"):
            self.assertLess(motion["premultiplied_mae_in_visible_union"],
                            pixel_metrics(reference, self.read_mode_pixels(mode))["premultiplied_mae_in_visible_union"] * 0.25)
        self.assertGreater(motion["alpha_iou"], 0.97)

    def test_endpoints_and_easing_gpu_match_reference(self):
        for easing in ("linear", "smoothstep", "accelerate", "quint_in"):
            self.easing = easing
            for phase in (0, 0.25, 0.5, 0.75, 1):
                self.phase = phase
                expected = self.read_mode_pixels("reference")
                actual = self.read_mode_pixels("motion")
                metrics = pixel_metrics(expected, actual)
                # 중간 시점은 이미 래스터화한 경계를 다시 샘플하므로 직접 도형과 필터 폭이 다르다.
                tolerance = 0.003 if phase in (0, 1) else 0.03
                self.assertLess(metrics["premultiplied_mae_in_visible_union"], tolerance,
                                msg=f"{easing=} {phase=} {metrics=}")
                self.assertGreater(metrics["alpha_iou"], 0.97)

    def test_motion_blur_changes_image_and_crosses_source_boundary(self):
        self.phase = 0.5
        sharp = self.read_mode_pixels("motion")
        blurred = self.read_mode_pixels("motion", shutter_seconds=0.12)
        self.assertNotEqual(sharp, blurred)
        reference = self.read_mode_pixels("reference", shutter_seconds=0.12)
        self.assertLess(pixel_metrics(reference, blurred)["premultiplied_mae_in_visible_union"], 0.02)

    def test_directional_blur_and_reverse_playback(self):
        self.phase = 0.43
        self.direction = 1
        self.blur_direction = "trailing"
        trailing = self.read_mode_pixels("motion", shutter_seconds=0.12)
        self.blur_direction = "leading"
        leading = self.read_mode_pixels("motion", shutter_seconds=0.12)
        self.assertNotEqual(trailing, leading)
        self.blur_direction = "trailing"
        self.direction = -1
        reversed_trailing = self.read_mode_pixels("motion", shutter_seconds=0.12)
        self.assertEqual(reversed_trailing, leading)
        self.direction = 1

    def test_blur_strength_zero_is_sharp_and_full_strength_changes_image(self):
        self.phase = 0.43
        sharp = self.read_mode_pixels("motion")
        self.blur_strength = 0
        zero = self.read_mode_pixels("motion", shutter_seconds=0.12)
        self.assertEqual(sharp, zero)
        self.blur_strength = 1
        full = self.read_mode_pixels("motion", shutter_seconds=0.12)
        self.assertNotEqual(sharp, full)
        self.blur_strength = 0.65

    def test_gl_state_sdl_and_resource_replacement(self):
        s, p = self.interpolator.sampler, self.pico
        p.SDL_RenderDrawPoint(p.renderer, -1000000, -1000000)
        p.SDL_RenderFlush(p.renderer)
        state = (s.integer(0x8B8D), s.integer(0x84E0), s.integer(0x0BA2, 4))
        self.interpolator.draw(0.43, p.SDL_Rect(16, 16, 288, 288))
        self.assertEqual((s.integer(0x8B8D), s.integer(0x84E0), s.integer(0x0BA2, 4)), state)
        self.select_scene(1)
        self.read_mode_pixels("motion")
        self.select_scene(2)
        self.assertEqual(len(self.interpolator.textures), 4)
        p.SDL_SetRenderDrawColor(p.renderer, 255, 0, 0, 255)
        p.SDL_RenderDrawPoint(p.renderer, 0, 0)
        data = self.read_mode_pixels("motion")
        self.assertEqual(len(data), 192 * 192 * 4)


if __name__ == "__main__":
    unittest.main()
