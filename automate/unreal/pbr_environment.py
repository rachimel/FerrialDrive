"""Unreal 제작 장면의 면광원과 HDR을 게임의 PBR 조명으로 내보낸다."""

import argparse
from hashlib import sha256
import json
from math import hypot, pi
from pathlib import Path
import zlib


def prefilter(source, width=128, height=64, samples=128):
    import numpy as np

    u = (np.arange(width) + .5) / width
    v = (np.arange(height) + .5) / height
    longitude, latitude = np.meshgrid((u - .5) * (2 * np.pi), v * np.pi)
    directions = np.stack((np.sin(latitude) * np.cos(longitude), np.sin(latitude) * np.sin(longitude),
                           np.cos(latitude)), axis=-1).reshape(-1, 3)
    # 수직 방향 근처에서는 X축을 사용해 안정적인 접선 기저를 만든다.
    up = np.where((np.abs(directions[:, 2]) < .999)[:, None], (0, 0, 1), (1, 0, 0))
    tangent = np.cross(up, directions)
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    bitangent = np.cross(directions, tangent)

    indices = np.arange(samples, dtype=np.uint32)
    sequence = np.zeros(samples)
    for bit in range(samples.bit_length() - 1):
        sequence += ((indices >> bit) & 1) / 2 ** (bit + 1)
    sample_angle = 2 * np.pi * indices / samples
    src_h, src_w, _ = source.shape

    def radiance(vectors):
        # Blender HDR 원본에서 Y가 뒤집힌 Unreal 월드 좌표를 사용한다.
        x = ((np.arctan2(-vectors[..., 1], vectors[..., 0]) / (2 * np.pi) + .5) % 1) * src_w - .5
        y = np.clip(np.arccos(np.clip(vectors[..., 2], -1, 1)) / np.pi * src_h - .5, 0, src_h - 1)
        i, j = np.floor(x).astype(int), np.floor(y).astype(int)
        s, t = (x - i)[..., None], (y - j)[..., None]
        left, right = i % src_w, (i + 1) % src_w
        below = np.minimum(j + 1, src_h - 1)
        a = source[j, left] * (1 - s) + source[j, right] * s
        b = source[below, left] * (1 - s) + source[below, right] * s
        return a * (1 - t) + b * t

    def band(roughness):
        diffuse = roughness is None
        cosine = np.sqrt(1 - sequence) if diffuse else np.sqrt((1 - sequence) / (1 + (roughness ** 4 - 1) * sequence))
        sine = np.sqrt(1 - cosine * cosine)
        x, y = np.cos(sample_angle) * sine, np.sin(sample_angle) * sine
        rows = []
        for index in range(0, len(directions), 256):
            n = directions[index:index + 256, None, :]
            a, b = tangent[index:index + 256, None, :], bitangent[index:index + 256, None, :]
            half = a * x[None, :, None] + b * y[None, :, None] + n * cosine[None, :, None]
            rays = half if diffuse else 2 * cosine[None, :, None] * half - n
            weights = np.ones(samples) if diffuse else np.maximum(2 * cosine * cosine - 1, 0)
            rows.append((radiance(rays) * weights[None, :, None]).sum(axis=1) / weights.sum())
        pixels = np.concatenate(rows).reshape(height, width, 3)
        return np.pad(np.pad(pixels, ((0, 0), (1, 1), (0, 0)), mode="wrap"),
                      ((1, 1), (0, 0), (0, 0)), mode="edge")

    return np.concatenate([band(roughness) for roughness in (0, .2, .4, .6, .8, 1, None)])


def export(capture, source, output, exposure):
    import numpy as np
    from motion_vector_convert import read_pixels

    provenance = json.loads(capture.read_text(encoding="utf-8"))
    lighting = provenance["scene"]["lighting"]
    light, = lighting["source_lights"]
    if light["type"] != "AREA" or not lighting.get("environment") or not np.isfinite(exposure) or exposure <= 0:
        raise ValueError("HDR과 면광원이 기록된 렌더 장면, 양의 노출이 필요하다.")
    pixels = read_pixels(source)[..., :3]
    if pixels.shape[1] != pixels.shape[0] * 2 or not np.isfinite(pixels).all():
        raise ValueError("유한한 2:1 HDR 환경맵 원본이 필요하다.")
    w, h = 128, 64
    filtered = prefilter(np.maximum(pixels, 0), w, h) * lighting.get("environment_intensity", 1)
    peak = float(max(filtered.max(), .001))
    encoded = np.rint(np.sqrt(filtered / peak) * 255).astype(np.uint8)
    payload = zlib.compress(encoded.tobytes())
    matrix = light["matrix_world"]
    position = [matrix[0][3] * 100, -matrix[1][3] * 100, matrix[2][3] * 100]
    normal = [-matrix[0][2], matrix[1][2], -matrix[2][2]]
    norm = hypot(*normal)
    radius_m = lighting.get("attenuation_radius_cm", 10000) / 100
    width_m = light["size"]
    height_m = light["size_y"] if light["shape"] == "RECTANGLE" else width_m
    data = {
        "version": 1,
        "source_sha256": sha256(source.read_bytes()).hexdigest(),
        "unreal_environment": lighting["environment"],
        "environment": {"file": "environment.bin", "width": w + 2, "height": len(encoded),
                        "codec": "rgb8_zlib", "sha256": sha256(payload).hexdigest()},
        "environment_size": [w, h, len(encoded), peak],
        "key_position": [*position, hypot(width_m, height_m) / 2],
        "key_color": [*light["color"], light["energy"] * lighting.get("power_scale", 1) / pi],
        "key_direction": [*(axis / norm for axis in normal), 1 / radius_m ** 2],
        "shadow_light_vector": [position[0], position[1], position[2] - 220],
        "exposure": exposure,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    (output.parent / data["environment"]["file"]).write_bytes(payload)
    output.write_text(json.dumps(data, indent=2), encoding="utf-8")


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exposure", type=float, default=1.0)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else None)
    export(args.capture, args.source, args.output, args.exposure)
