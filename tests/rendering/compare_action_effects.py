"""행동 효과(띠·리본·불꽃·충격파)의 기존 그리기와 일괄 제출을 같은 입력으로 그려 대조 이미지를 만든다.

숨긴 창의 실제 렌더러로 <효과>_<위상>_<줌>_{before,after,diff}.png와 차이 요약(metrics.json·metrics.md)을
output/visual_compare/w6_action_effects/에 저장한다. before는 tests/automated/legacy_action_effects.py의
가로줄 채우기·선분 반복, after는 현행 CombatActionEffects다. 성능 측정은 하지 않는다.

    python tests/rendering/compare_action_effects.py [--driver native_gl|opengl] [--out 폴더]
"""

import argparse
from ctypes import c_ubyte
import json
import os
from math import cos, pi, sin
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.rendering import PicoCanvas
from ferrial_drive.rendering.combat_action_effects import CombatActionEffects
from ferrial_drive.ui.pico_renderer import PicoRenderer
from tests.automated.legacy_action_effects import LegacyActionEffects

WIDTH, HEIGHT = 800, 450
BACKGROUND = "#20252B"
PHASES = (("p10", .1), ("p50", .5), ("p90", .9))
ZOOMS = (("z100", 1.0), ("z060", .6))
CENTER = Vec2(WIDTH / 2, HEIGHT / 2)


def camera_for(zoom):
    return SimpleNamespace(zoom=zoom, world_to_screen=lambda point: (CENTER.x + point[0] * zoom,
                                                                     CENTER.y + point[1] * zoom))


def draw_emitted(effects_class, emit):
    """효과 하나를 만들어 (렌더러, 카메라, 위상)에서 그리는 case 함수."""
    def draw(renderer, camera, phase):
        effects = effects_class()
        emit(effects)
        effect = effects.effects[0]
        effect.elapsed_seconds = phase * effect.duration_seconds
        effects.draw(renderer, camera)
    return draw


def ribbon_case(effects_class):
    def draw(renderer, camera, phase):
        zoom = camera.zoom

        def hand_at(value):
            angle = pi * (1.15 - 1.3 * value)
            return Vec2(CENTER.x + 220 * zoom * cos(angle), CENTER.y + 120 * zoom * sin(angle))

        # 위상 표본은 리본이 보이는 구간(.22~.78)에 맞춰 옮긴다.
        effects_class.draw_tonfa_ribbon(renderer, hand_at, .3 + .45 * (phase - .1) / .8, zoom, "#50B8F2")
    return draw


def spark_case(effects_class, radius):
    def draw(renderer, camera, phase):
        effects_class.spark(renderer, CENTER.x, CENTER.y, radius * (.6 + phase) * camera.zoom, 1 - phase, "#FFD88A")
    return draw


def band_case(effects_class, length, width, color, opacity):
    def draw(renderer, camera, phase):
        half = Vec2(cos(.4), sin(.4)) * (length * (1 - .5 * phase) * camera.zoom / 2)
        effects_class.band(renderer, CENTER - half, CENTER + half, width * camera.zoom, color, opacity * (1 - phase / 2))
    return draw


def cases(effects_class):
    return {
        "shotgun": draw_emitted(effects_class, lambda fx: fx.emit("shotgun", Vec2(-60, 20), Vec2(60, -30))),
        "rail_ultimate": draw_emitted(effects_class, lambda fx: fx.emit("rail_ultimate", Vec2(-300, 60),
                                                                          Vec2(300, -80))),
        "tonfa_ribbon": ribbon_case(effects_class),
        "spark": spark_case(effects_class, 60),
        "spark_small": spark_case(effects_class, 12),
        "counter_wave": draw_emitted(effects_class, lambda fx: fx.emit_counter_wave(Vec2(-250, 0), Vec2(150, 0),
                                                                                   Vec2(0, 110))),
        "band_flame": band_case(effects_class, 54, 22 / 6, "#FF792E", .9),
        "band_missile_body": band_case(effects_class, 13, 5, "#D4DAD8", 1),
    }


def read_pixels(pico):
    data = (c_ubyte * (WIDTH * HEIGHT * 4))()
    if pico.SDL_RenderReadPixels(pico.renderer, None, pico.SDL_PIXELFORMAT_RGBA32, data, WIDTH * 4):
        raise RuntimeError("화면 읽기 실패")
    return np.frombuffer(bytes(data), dtype=np.uint8).reshape(HEIGHT, WIDTH, 4).copy()


def discontinuity(image):
    """네 이웃 중 하나와 색이 다른 칸. 도형·겹 층의 경계와 가장자리 계단이 여기에 든다."""
    mask = np.zeros(image.shape[:2], dtype=bool)
    for axis in (0, 1):
        different = (image.take(range(1, image.shape[axis]), axis=axis)
                     != image.take(range(image.shape[axis] - 1), axis=axis)).any(axis=2)
        low, high = [slice(None)] * 2, [slice(None)] * 2
        low[axis], high[axis] = slice(0, -1), slice(1, None)
        mask[tuple(low)] |= different
        mask[tuple(high)] |= different
    return mask


def measure(before, after, background):
    delta = np.abs(before.astype(int) - after.astype(int))
    changed = delta.max(axis=2) > 0
    drawn = ((before != background).any(axis=2)) | ((after != background).any(axis=2))
    boundary = discontinuity(before) | discontinuity(after)
    count = int(changed.sum())
    edge = int((changed & boundary).sum())
    result = {"changed_pixels": count, "max_channel_diff": int(delta.max()),
              "drawn_pixels": int(drawn.sum()), "changed_over_8": int((delta.max(axis=2) > 8).sum()),
              "changed_on_boundary": edge, "changed_off_boundary": count - edge}
    if count:
        ys, xs = np.nonzero(changed)
        result["changed_bbox"] = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    result["location"] = "없음" if not count else "경계만" if edge == count else "경계 밖 포함"
    return result, delta


def diff_image(before, delta, background):
    rows = (before.astype(float) * .25 + np.array(background, dtype=float) * .0)
    image = np.clip(rows, 0, 255)
    magnitude = delta.max(axis=2)
    changed = magnitude > 0
    image[changed, 0] = np.minimum(255, 140 + magnitude[changed] * 3)
    image[changed, 1] = 20
    image[changed, 2] = np.minimum(255, 80 + magnitude[changed])
    image[..., 3] = 255
    return image.astype(np.uint8)


def save(path, pixels):
    Image.fromarray(pixels[..., :3], "RGB").save(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--driver", choices=("native_gl", "opengl"), default="native_gl")
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "visual_compare" / "w6_action_effects")
    arguments = parser.parse_args()
    out = arguments.out if arguments.driver == "native_gl" else arguments.out / "sdl_opengl"
    out.mkdir(parents=True, exist_ok=True)

    import pico2d.pico2d as pico

    with patch.dict(os.environ):
        os.environ.pop("SDL_VIDEODRIVER", None)
        create_window = pico.SDL_CreateWindow

        def hidden(title, x, y, width, height, flags):
            return create_window(title, x, y, width, height, (flags & ~pico.SDL_WINDOW_SHOWN) | pico.SDL_WINDOW_HIDDEN)

        with patch.object(pico, "SDL_CreateWindow", hidden):
            canvas = PicoCanvas(WIDTH, HEIGHT, "행동 효과 대조", driver=arguments.driver).open()
        renderer = PicoRenderer({}, {})
        try:
            background = np.array(PicoRenderer.rgba(BACKGROUND, 1), dtype=np.uint8)
            before_cases, after_cases = cases(LegacyActionEffects), cases(CombatActionEffects)
            report = []
            for name in before_cases:
                for phase_name, phase in PHASES:
                    for zoom_name, zoom in ZOOMS:
                        camera = camera_for(zoom)
                        images = []
                        for table in (before_cases, after_cases):
                            renderer.clear(BACKGROUND)
                            table[name](renderer, camera, phase)
                            renderer.flush_batch()
                            images.append(read_pixels(pico))
                        before, after = images
                        stats, delta = measure(before, after, background)
                        stem = f"{name}_{phase_name}_{zoom_name}"
                        save(out / f"{stem}_before.png", before)
                        save(out / f"{stem}_after.png", after)
                        save(out / f"{stem}_diff.png", diff_image(before, delta, background))
                        report.append({"image": stem, **stats})
        finally:
            renderer.close()
            canvas.close()
    (out / "metrics.json").write_text(json.dumps({"driver": arguments.driver, "size": [WIDTH, HEIGHT],
                                                  "background": BACKGROUND, "cases": report},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# 행동 효과 전후 차이 ({arguments.driver})", "",
             "| 이미지 | 그려진 픽셀 | 차이 픽셀 | 최대 채널 차이 | 8 초과 | 경계 위 | 경계 밖 | 위치 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    lines += [f"| {row['image']} | {row['drawn_pixels']} | {row['changed_pixels']} | {row['max_channel_diff']} | "
              f"{row['changed_over_8']} | {row['changed_on_boundary']} | {row['changed_off_boundary']} | {row['location']} |"
              for row in report]
    (out / "metrics.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(report)}개 대조 이미지와 metrics를 {out}에 저장했다.")


if __name__ == "__main__":
    main()
