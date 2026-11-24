"""배경의 지정 영역에서 불꽃을 흔들고, 같은 위치에서 불똥을 튀긴다."""

from ctypes import byref, c_char_p
from dataclasses import dataclass
from math import exp, tau
from random import Random

import numpy as np

from ferrial_drive.animation import smooth_step
from ferrial_drive.ui.components import Rect


FIRE_FPS = 30
FIRE_FRAME_COUNT = 54
EMBER_GRAVITY_PIXELS_PER_SECOND_SQUARED = 205
EMBER_DRAG_PER_SECOND = 2.2
EMBER_BURSTS_PER_SOURCE = 4
EMBERS_PER_BURST = 4
EMBER_TAIL_SECONDS = .025
FALLBACK_SIZE = (1920, 1080)
FALLBACK_REGIONS = ((290, 810, 72, 36), (1010, 874, 88, 36), (1460, 852, 66, 32))


def _fire_patch_frames(source, phase):
    """가장자리를 고정한 채 불꽃 주변의 작은 패치만 미리 계산한다."""
    height, width = source.shape[:2]
    yy, xx = np.indices((height, width), dtype=np.float32)
    edge = np.minimum(np.minimum(xx, width - 1 - xx), np.minimum(yy, height - 1 - yy))
    weight = np.clip(edge / 5, 0, 1)
    weight *= weight * (3 - 2 * weight)
    lift = 1 - yy / (height - 1)
    rgb = source.astype(np.float32)
    frames = []
    for index in range(FIRE_FRAME_COUNT):
        time = index * tau / FIRE_FRAME_COUNT
        x_wave = 3.4 * np.sin(4 * time + 5 * lift + phase) + 1.4 * np.sin(7 * time + xx / 13 + phase)
        y_wave = 3.6 * np.sin(5 * time + xx / 9 + phase) + 1.5 * np.sin(8 * time + phase)
        sx = np.clip(xx + weight * lift * x_wave, 0, width - 1)
        sy = np.clip(yy + weight * y_wave, 0, height - 1)
        x0, y0 = sx.astype(np.intp), sy.astype(np.intp)
        x1, y1 = np.minimum(x0 + 1, width - 1), np.minimum(y0 + 1, height - 1)
        dx, dy = np.modf(sx)[0][..., None], np.modf(sy)[0][..., None]
        top_left, bottom_left = rgb[y0, x0], rgb[y1, x0]
        top = top_left + (rgb[y0, x1] - top_left) * dx
        bottom = bottom_left + (rgb[y1, x1] - bottom_left) * dx
        pixels = top + (bottom - top) * dy
        red, blue = pixels[..., 0], pixels[..., 2]
        warmth = np.clip((red - blue - 24) / 115, 0, 1) * np.clip((red - 65) / 105, 0, 1)
        flicker = .19 * np.sin(3 * time + xx / 12 + phase) + .11 * np.sin(8 * time + phase)
        pixels[..., :3] *= (1 + flicker * weight * warmth)[..., None]
        frames.append(np.rint(np.clip(pixels, 0, 255)).astype(np.uint8).tobytes())
    return tuple(frames)


@dataclass(frozen=True)
class Ember:
    x: float
    y: float
    speed_x: float
    rise_speed: float
    lifetime_seconds: float
    period_seconds: float
    phase_seconds: float
    size: float

    def position(self, age_seconds):
        drag = (1 - exp(-EMBER_DRAG_PER_SECOND * age_seconds)) / EMBER_DRAG_PER_SECOND
        y = self.y - self.rise_speed * age_seconds + .5 * EMBER_GRAVITY_PIXELS_PER_SECOND_SQUARED * age_seconds ** 2
        return self.x + self.speed_x * drag, y


class AdvFire:
    def __init__(self, pico, *, size=FALLBACK_SIZE, pixels=None, regions=()):
        self.pico = pico
        self.width, self.height = size
        self.patches = ()
        self.frame_index = None
        if pixels is not None and regions:
            rgba = np.frombuffer(pixels, dtype=np.uint8).reshape(self.height, self.width, 4)
            patches = []
            for index, (x, y, width, height) in enumerate(regions):
                if x + width > self.width or y + height > self.height:
                    raise ValueError("ADV 불꽃 영역이 배경 이미지 범위를 벗어났다.")
                rect = pico.SDL_Rect(x, y, width, height)
                frames = _fire_patch_frames(rgba[y:y + height, x:x + width], phase=index * 1.63)
                patches.append((rect, frames))
            self.patches = tuple(patches)
        elif not regions:
            # 불꽃 영역을 지정하지 않은 ADV에서도 화면 하단에서 짧게 튄다.
            regions = tuple((self.width * x / FALLBACK_SIZE[0], self.height * y / FALLBACK_SIZE[1],
                             self.width * width / FALLBACK_SIZE[0], self.height * height / FALLBACK_SIZE[1])
                            for x, y, width, height in FALLBACK_REGIONS)

        rng = Random(380)
        embers = []
        for x, y, width, height in regions:
            for _ in range(EMBER_BURSTS_PER_SOURCE):
                period = rng.uniform(1.75, 3.15)
                phase = rng.uniform(0, period)
                origin_x = x + width * rng.uniform(.2, .8)
                for _ in range(EMBERS_PER_BURST):
                    rise_speed = rng.uniform(85, 212)
                    floor_time = 1.95 * rise_speed / EMBER_GRAVITY_PIXELS_PER_SECOND_SQUARED
                    lifetime = min(rng.uniform(.52, 1.24), floor_time)
                    embers.append(Ember(origin_x + rng.uniform(-4, 4), y + height * rng.uniform(.55, .78),
                                        rng.uniform(-140, 193), rise_speed, lifetime,
                                        period, phase - rng.uniform(0, .11), rng.uniform(1.1, 2.2)))
        self.embers = tuple(embers)

    def update_texture(self, texture, elapsed_seconds):
        frame_index = int(elapsed_seconds * FIRE_FPS) % FIRE_FRAME_COUNT
        if frame_index == self.frame_index:
            return
        for rect, frames in self.patches:
            if self.pico.SDL_UpdateTexture(texture, byref(rect), c_char_p(frames[frame_index]), rect.w * 4):
                raise RuntimeError("ADV 불꽃 영역 갱신 실패")
        self.frame_index = frame_index

    def draw_embers(self, renderer, target, elapsed_seconds, opacity):
        scale_x, scale_y = target.w / self.width, target.h / self.height
        for ember in self.embers:
            age = (elapsed_seconds + ember.phase_seconds) % ember.period_seconds
            if age >= ember.lifetime_seconds:
                continue
            progress = age / ember.lifetime_seconds
            alpha = opacity * (1 - progress) ** 1.3
            x, y = ember.position(age)
            tail_x, tail_y = ember.position(max(0, age - EMBER_TAIL_SECONDS))
            head_x, head_y = target.x + x * scale_x, target.y + y * scale_y
            renderer.line(target.x + tail_x * scale_x, target.y + tail_y * scale_y,
                          head_x, head_y, "#F46F31", .65 * alpha)
            size = max(1, ember.size * scale_x * (1 - .5 * progress))
            color = "#FFD18A" if progress < .34 else "#DD5727"
            renderer.rect(Rect(head_x - size / 2, head_y - size / 2, size, size), color, .95 * alpha)
