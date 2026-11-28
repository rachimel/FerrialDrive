"""네온·빛띠 배열 계산이 기존 스칼라 마스크의 RGBA8을 보존하는지 검사한다."""

from math import ceil, exp
import unittest

import numpy as np

from ferrial_drive.ui.glow_pixels import neon_glow_rgba, soft_line_rgba


def reference_neon(alpha, radius, rgb):
    pad = ceil(radius)
    height, width = alpha.shape[0] + pad * 2, alpha.shape[1] + pad * 2
    mask = [0] * (width * height)
    for y, row in enumerate(alpha.tolist()):
        start = (y + pad) * width + pad
        mask[start:start + len(row)] = row
    sigma = max(.5, radius / 2)
    weights = [exp(-offset * offset / (2 * sigma * sigma)) for offset in range(-pad, pad + 1)]
    total = sum(weights)
    kernel = tuple((offset, weight / total) for offset, weight in zip(range(-pad, pad + 1), weights))
    horizontal = [sum(mask[y * width + x + offset] * weight for offset, weight in kernel
                      if 0 <= x + offset < width) for y in range(height) for x in range(width)]
    blurred = [sum(horizontal[(y + offset) * width + x] * weight for offset, weight in kernel
                   if 0 <= y + offset < height) for y in range(height) for x in range(width)]
    return b''.join(bytes((*rgb, round(a))) for a in blurred)


def reference_line(length, width_pixels):
    samples = 4
    radius = max(1., width_pixels / 2)
    pad = radius + 1
    width, height = ceil(length + pad * 2), ceil(pad * 2)
    distances = tuple(max(0, pad - (x + .5) / samples, (x + .5) / samples - pad - length) ** 2
                      for x in range(width * samples))
    result = bytearray()
    for y in range(height * samples):
        vertical = ((y + .5) / samples - height / 2) ** 2
        for horizontal in distances:
            coverage = max(0, 1 - (horizontal + vertical) / radius ** 2) ** 2
            result.extend((255, 255, 255, round(coverage * 255)))
    return bytes(result)


class GlowPixelsTests(unittest.TestCase):
    def test_neon_matches_scalar_edges_colors_and_fractional_radii(self):
        random = np.random.default_rng(318)
        for shape in ((1, 1), (3, 7), (19, 13), (24, 96)):
            for radius in (0, .5, 1, 2.25, 4, 6):
                alpha = random.integers(0, 256, shape, dtype=np.uint8)
                rgb = (101, 220, 200)
                with self.subTest(shape=shape, radius=radius):
                    actual = neon_glow_rgba(alpha, radius, rgb)
                    self.assertEqual(actual.tobytes(), reference_neon(alpha, radius, rgb))
                    self.assertTrue(actual.flags.c_contiguous)

    def test_soft_line_matches_scalar_subpixel_sizes_and_wide_glow(self):
        for length in (.125, 1, 17.25, 48, 63.713, 125.375):
            for width in (.5, 1, 3.25, 8, 16, 32):
                with self.subTest(length=length, width=width):
                    actual = soft_line_rgba(length, width)
                    self.assertEqual(actual.tobytes(), reference_line(length, width))
                    self.assertTrue(actual.flags.c_contiguous)


if __name__ == '__main__':
    unittest.main()
