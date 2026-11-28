"""HUD 네온과 빛띠의 CPU 마스크를 같은 표본·감쇠식으로 배열 계산한다."""

from math import ceil, exp

import numpy as np


def neon_glow_rgba(alpha, radius, rgb):
    """글자 알파의 가로·세로 Gaussian 합성곱과 RGBA8 포장."""
    pad = ceil(radius)
    source = np.pad(np.asarray(alpha, dtype=np.float64), pad)
    sigma = max(0.5, radius / 2)
    weights = [exp(-offset * offset / (2 * sigma * sigma)) for offset in range(-pad, pad + 1)]
    total = sum(weights)
    kernel = tuple((offset, weight / total) for offset, weight in zip(range(-pad, pad + 1), weights))
    height, width = source.shape
    horizontal = np.zeros_like(source)
    for offset, weight in kernel:
        left, right = max(0, -offset), min(width, width - offset)
        horizontal[:, left:right] += source[:, left + offset:right + offset] * weight
    blurred = np.zeros_like(source)
    for offset, weight in kernel:
        top, bottom = max(0, -offset), min(height, height - offset)
        blurred[top:bottom] += horizontal[top + offset:bottom + offset] * weight
    pixels = np.empty((height, width, 4), dtype=np.uint8)
    pixels[:, :, :3] = rgb
    pixels[:, :, 3] = np.rint(blurred).astype(np.uint8)
    return pixels


def soft_line_rgba(length, width_pixels):
    """기존 4배 표본과 둥근 끝의 제곱 감쇠를 유지한 흰색 RGBA8 마스크."""
    samples = 4
    radius = max(1.0, width_pixels / 2)
    pad = radius + 1
    width, height = ceil(length + pad * 2), ceil(pad * 2)
    x = (np.arange(width * samples, dtype=np.float64) + 0.5) / samples
    distances = np.maximum(0, np.maximum(pad - x, x - pad - length)) ** 2
    y = (np.arange(height * samples, dtype=np.float64) + 0.5) / samples
    vertical = (y - height / 2) ** 2
    coverage = np.maximum(0, 1 - (distances[None, :] + vertical[:, None]) / radius ** 2) ** 2
    pixels = np.full((height * samples, width * samples, 4), 255, dtype=np.uint8)
    pixels[:, :, 3] = np.rint(coverage * 255).astype(np.uint8)
    return pixels
