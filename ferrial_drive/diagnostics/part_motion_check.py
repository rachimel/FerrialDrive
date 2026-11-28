"""실제 OpenGL 파츠 합성을 CPU 기준과 비교하고 같은 동작의 기존 경로를 계측한다."""

import argparse
from contextlib import ExitStack, contextmanager
import ctypes as ct
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def read_pixels(pico, width, height):
    import numpy as np
    buffer = (ct.c_ubyte * (width * height * 4))()
    pico.SDL_RenderFlush(pico.renderer)
    if pico.SDL_RenderReadPixels(pico.renderer, None, pico.SDL_PIXELFORMAT_RGBA32, buffer, width * 4):
        raise RuntimeError("GPU 비교 픽셀을 읽을 수 없다.")
    return np.frombuffer(buffer, np.uint8).reshape(height, width, 4).copy()


@contextmanager
def target(pico, width, height):
    previous = pico.SDL_GetRenderTarget(pico.renderer)
    texture = pico.SDL_CreateTexture(pico.renderer, pico.SDL_PIXELFORMAT_RGBA32, pico.SDL_TEXTUREACCESS_TARGET, width, height)
    if not texture:
        raise RuntimeError("비교용 렌더 타깃을 만들 수 없다.")
    try:
        if pico.SDL_SetRenderTarget(pico.renderer, texture):
            raise RuntimeError("비교용 렌더 타깃에 연결할 수 없다.")
        yield
    finally:
        pico.SDL_SetRenderTarget(pico.renderer, previous)
        pico.SDL_DestroyTexture(texture)


def quality_check(source, output, *, hidden=True):
    import numpy as np
    from PIL import Image
    from automate.unreal.check_part_render import compose_frame, preview
    from ferrial_drive.rendering.canvas import PicoCanvas
    from ferrial_drive.rendering.pico_part_motion import PicoPartMotion
    from ferrial_drive.diagnostics import TimingRecorder
    source = Path(source).resolve()
    data = json.loads(source.read_text(encoding="utf-8"))
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    timings = TimingRecorder(enabled=True, session="part-gpu-quality")
    rows = []
    width, height = data["size"]
    with PicoCanvas(max(320, width), max(240, height), "Ferrial Drive | 파츠 GPU 비교") as canvas:
        pico = canvas.pico
        if hidden:
            pico.SDL_HideWindow(pico.window)
        sprite = PicoPartMotion(pico, source, timings=timings)
        try:
            with target(pico, width, height):
                for motion, directions in data["motions"].items():
                    member = data
                    if "members" in data:
                        path = source.parent / data["members"][motion]
                        member = json.loads(path.read_text(encoding="utf-8"))
                    raw_path = Path(member["source"])
                    raw = json.loads(raw_path.read_text(encoding="utf-8"))
                    for direction in directions:
                        key = motion + "/d" + direction
                        clip = raw["clips"][key]
                        name = motion + "/u" + direction + "l" + direction
                        sprite.prepare_frame([name])
                        times = [0, .25, .5, .75, 1] if motion == "demo" else [0, 2 / clip["fps"], (len(clip["anchors"]) // 2 - .5) / clip["fps"], clip["duration_seconds"]]
                        for index, seconds in enumerate(times):
                            pico.SDL_SetRenderDrawColor(pico.renderer, 0, 0, 0, 0)
                            pico.SDL_RenderClear(pico.renderer)
                            sprite.draw(name, seconds, *data["pivot_top_left"], scale=1 / data["pixel_scale"])
                            actual_bytes = read_pixels(pico, width, height)
                            actual = actual_bytes.astype(np.float32) / 255
                            position = min(seconds * clip["fps"], len(clip["anchors"]) - 1)
                            frame = min(int(position), len(clip["anchors"]) - 2)
                            phase = position - frame
                            with timings.scope("reference.compose"):
                                expected = compose_frame(raw_path, raw, clip, frame, phase)
                            premultiplied = expected.copy()
                            premultiplied[..., :3] *= premultiplied[..., 3:4]
                            a, b = actual[..., 3] > .5, expected[..., 3] > .5
                            union = a | b
                            row = {"clip": key, "seconds": seconds, "source_endpoint": abs(position - round(position)) < .000001,
                                   "alpha_iou": float((a & b).sum() / max(1, union.sum())),
                                   "mean_premultiplied_error": float(np.abs(actual - premultiplied)[union].mean()) if union.any() else 0,
                                   "maximum_alpha_error": float(np.abs(actual[..., 3] - expected[..., 3]).max())}
                            rows.append(row)
                            if index in (1, 2):
                                straight = actual.copy()
                                np.divide(straight[..., :3], straight[..., 3:4], out=straight[..., :3], where=straight[..., 3:4] > 0)
                                preview(straight, expected, output / f"{motion}_d{direction}_{index}.png", labels=("CPU 합성 기준", "GPU 파츠 합성"))
                            if direction == "0":
                                Image.fromarray(actual_bytes).save(output / f"gpu_{motion}_{index}.png")
                report = {"scope": "동일 원본 픽셀의 실제 OpenGL/CPU 비교. 사용자 직접 입력 승인은 별도다.", "cases": rows,
                          "minimum_alpha_iou": min(r["alpha_iou"] for r in rows),
                          "maximum_mean_premultiplied_error": max(r["mean_premultiplied_error"] for r in rows),
                          "renderer": sprite.report()}
        finally:
            sprite.close()
    (output / "quality.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    timings.write_json(output / "timing.json")
    print(json.dumps({k: v for k, v in report.items() if k not in ("cases", "renderer")}), flush=True)
    return report


def angle_check(source, baseline, output, motion, *, hidden=True, pbr_lighting=None):
    import numpy as np
    from PIL import Image
    from ferrial_drive.rendering.canvas import PicoCanvas
    from ferrial_drive.rendering.pico_part_motion import PicoPartMotion
    from ferrial_drive.rendering.direction_reprojection import direction_banks

    output = Path(output)
    output.mkdir(parents=True)
    rows = []
    with PicoCanvas(768, 768, "Ferrial Drive | 방향 벡터 압축 비교") as canvas:
        pico = canvas.pico
        if hidden:
            pico.SDL_HideWindow(pico.window)
        with ExitStack() as stack:
            sprites = []
            for path in (baseline, source):
                sprite = PicoPartMotion(pico, path, pbr_lighting=pbr_lighting)
                stack.callback(sprite.close)
                sprite.energy_color = (.18, .4, 1)
                sprites.append(sprite)
            data = sprites[1].data
            stack.enter_context(target(pico, *data["size"]))
            for row_index, (upper, lower) in enumerate(((0, 0), (22.5, 22.5), (337.5, 337.5), (337.5, 67.5), (45, 90))):
                name = f"{motion}/u0l0"
                spans = sprites[1].angular_span(name, (upper, lower), sprites[1].data["quality"])
                if spans is None and (upper, lower) != (0, 0):
                    raise ValueError("검사할 방향 보간 구간이 없다.")
                for seconds in (0, .125, .25):
                    images = []
                    for sprite in sprites:
                        sprite.prepare_frame([name], sprite.data["quality"], angular_pose=(name, spans) if spans else None)
                        pico.SDL_SetRenderDrawColor(pico.renderer, 0, 0, 0, 0)
                        pico.SDL_RenderClear(pico.renderer)
                        sprite.draw(name, seconds, *data["pivot_top_left"], scale=1 / data["pixel_scale"], angular_span=spans)
                        images.append(read_pixels(pico, *data["size"]))
                    first, second = images
                    a, b = first[..., 3] > 127, second[..., 3] > 127
                    union = a | b
                    if not union.any():
                        raise RuntimeError("방향 보간 검사에서 빈 프레임을 출력했다.")
                    rows.append({"yaw": [upper, lower], "seconds": seconds,
                                 "directions": direction_banks(spans) if spans else (0,),
                                 "alpha_iou": float((a & b).sum() / union.sum()),
                                 "mean_rgba_error": float(np.abs(first.astype(np.int16) - second)[union].mean() / 255),
                                 "identical": np.array_equal(first, second)})
                    if seconds == .125:
                        for label, pixels in zip(("original", "compact"), images):
                            Image.fromarray(pixels).save(output / f"{row_index}_{label}.png")
            result = {"minimum_alpha_iou": min(row["alpha_iou"] for row in rows),
                      "maximum_mean_rgba_error": max(row["mean_rgba_error"] for row in rows),
                      "cases": rows, "renderer": sprites[1].report()}
    (output / "angles.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("minimum_alpha_iou", "maximum_mean_rgba_error")}), flush=True)


def mixed_check(source, legacy_atlas, output, *, motion="combo_02", source_frame=2, hidden=True):
    import numpy as np
    from ferrial_drive.rendering.canvas import PicoCanvas
    from ferrial_drive.rendering.pico_motion_atlas import PicoAtlasSprite
    from ferrial_drive.rendering.pico_part_motion import PicoPartMotion
    from automate.unreal.check_part_render import preview
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    rows, worst = [], None
    with PicoCanvas(768, 768, "Ferrial Drive | 혼합 방향 비교") as canvas:
        pico = canvas.pico
        if hidden:
            pico.SDL_HideWindow(pico.window)
        parts = old = None
        try:
            parts = PicoPartMotion(pico, source, mixed_directions=True, max_directions=8)
            old = PicoAtlasSprite(pico, legacy_atlas)
            duration = parts.get(motion, 0)["data"]["clip"]["duration_seconds"]
            frame = source_frame
            seconds = frame / 12
            if not 0 <= seconds <= duration:
                raise ValueError("비교 프레임이 동작 길이를 벗어났다.")
            width, height = parts.data["size"]
            scale = 1 / parts.data["pixel_scale"]
            x, y = parts.data["pivot_top_left"]
            with target(pico, width, height):
                for upper in range(8):
                    for lower in range(8):
                        name = f"{motion}/u{upper}l{lower}"
                        parts.prepare_frame([name])
                        images = []
                        for backend in (old, parts):
                            pico.SDL_SetRenderDrawColor(pico.renderer, 0, 0, 0, 0)
                            pico.SDL_RenderClear(pico.renderer)
                            if backend is old:
                                old.draw_frame(name, frame, x, y, scale=scale)
                            else:
                                parts.draw(name, seconds, x, y, scale=scale)
                            images.append(read_pixels(pico, width, height).astype(np.float32) / 255)
                        reference, actual = images
                        a, b = reference[..., 3] > .5, actual[..., 3] > .5
                        union = a | b
                        row = {"upper": upper, "lower": lower, "seconds": seconds,
                               "alpha_iou": float((a & b).sum() / max(1, union.sum())),
                               "mean_premultiplied_error": float(np.abs(reference - actual)[union].mean())}
                        rows.append(row)
                        if worst is None or row["alpha_iou"] < worst[0]:
                            worst = row["alpha_iou"], reference.copy(), actual.copy()
                for image in worst[1:]:
                    np.divide(image[..., :3], image[..., 3:4], out=image[..., :3], where=image[..., 3:4] > 0)
                preview(worst[2], worst[1], output / "worst.png", labels=("기존 자세 표", "파츠 혼합 방향"))
        finally:
            if parts:
                parts.close()
            if old:
                old.close()
    result = {"cases": rows, "minimum_alpha_iou": min(r["alpha_iou"] for r in rows),
              "maximum_mean_premultiplied_error": max(r["mean_premultiplied_error"] for r in rows),
              "scope": "한 원본 시각의 64방향 조합 비교. 자체 음영 차이와 전체 동작은 미검증이다."}
    (output / "mixed.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "cases"}), flush=True)
    return result


def benchmark(source, output, *, mode, legacy_atlas, motion="combo_02", upper=0, lower=0, scale=1, frames=240, hidden=True):
    from PIL import Image
    from ferrial_drive.diagnostics import TimingRecorder
    from ferrial_drive.diagnostics.frame_benchmark import benchmark_program
    from ferrial_drive.rendering.canvas import PicoCanvas
    from ferrial_drive.rendering.pico_motion_atlas import PicoAtlasSprite
    from ferrial_drive.rendering.pico_part_motion import PicoPartMotion
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    timings = TimingRecorder(enabled=True, session="part-benchmark-" + mode)
    with PicoCanvas(640, 640, "Ferrial Drive | 파츠 경로 계측") as canvas:
        pico = canvas.pico
        if hidden:
            pico.SDL_HideWindow(pico.window)
        name = f"{motion}/u{upper}l{lower}"
        body = shadow = None
        try:
            if mode == "parts":
                body = PicoPartMotion(pico, source, timings=timings, mixed_directions=True)
                body.prepare_frame([name])
                relative = body.data["shadow_sources"][motion]
                shadow = PicoAtlasSprite(pico, body.source.parent / relative, timings=timings)
                duration = body.get(motion, upper)["data"]["clip"]["duration_seconds"]
            else:
                body = PicoAtlasSprite(pico, legacy_atlas, timings=timings)
                index = json.loads(Path(source).read_text(encoding="utf-8"))
                reference = Path(source).parent / index["motions"][motion][str(upper)]
                duration = json.loads(reference.read_text(encoding="utf-8"))["clip"]["duration_seconds"]

            class ActorProgram:
                running = True
                seconds = 0

                def update(self, seconds):
                    self.seconds = (self.seconds + seconds) % duration

                def draw(self):
                    pico.SDL_SetRenderDrawColor(pico.renderer, 16, 31, 39, 255)
                    pico.SDL_RenderClear(pico.renderer)
                    frame = min(int(self.seconds * 12), round(duration * 12))
                    with timings.scope("actor.draw"):
                        (shadow or body).draw_frame("shadow/" + name, frame, 320, 450, scale=scale, opacity=.55)
                        if mode == "parts":
                            body.draw(name, self.seconds, 320, 450, scale=scale)
                        else:
                            body.draw_frame(name, frame, 320, 450, scale=scale)

            program = ActorProgram()
            result = benchmark_program(program, canvas, target_fps=240, frames=frames, warmup=60, paced=False)
            result.update(mode=mode, motion=motion, directions=[upper, lower], scale=scale, duration_seconds=duration,
                          texture_payload_bytes=body.estimated_bytes + (shadow.estimated_bytes if shadow else 0),
                          scope="한 기체 본체와 동일 기존 지면 그림자. 다른 게임 리소스는 제외한다.")
            if mode == "parts":
                result["parts"] = body.report()
            program.seconds = duration / 2
            program.draw()
            Image.fromarray(read_pixels(pico, 640, 640)).save(output / "frame.png")
        finally:
            if body:
                body.close()
            if shadow:
                shadow.close()
    (output / "benchmark.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    timings.write_json(output / "timing.json")
    print(json.dumps({key: value for key, value in result.items() if key != "frames"}, ensure_ascii=False), flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("check", "angles", "mixed", "baseline", "parts"), default="check")
    parser.add_argument("--compare-catalog", type=Path)
    parser.add_argument("--pbr-lighting", type=Path, help="PBR 방향 비교의 공통 조명과 환경 맵 설정")
    parser.add_argument("--legacy-atlas", type=Path)
    parser.add_argument("--motion", default="combo_02")
    parser.add_argument("--upper", type=int, default=0)
    parser.add_argument("--lower", type=int, default=0)
    parser.add_argument("--scale", type=float, default=1)
    parser.add_argument("--frames", type=int, default=240)
    parser.add_argument("--source-frame", type=int, default=2)
    parser.add_argument("--visible", action="store_true")
    args = parser.parse_args()
    if args.mode == "check":
        quality_check(args.catalog, args.output, hidden=not args.visible)
    elif args.mode == "angles":
        if args.compare_catalog is None:
            parser.error("--mode angles에는 --compare-catalog가 필요하다.")
        angle_check(args.catalog, args.compare_catalog, args.output, args.motion, hidden=not args.visible,
                    pbr_lighting=args.pbr_lighting)
    elif args.mode == "mixed":
        mixed_check(args.catalog, args.legacy_atlas, args.output, motion=args.motion, source_frame=args.source_frame, hidden=not args.visible)
    else:
        benchmark(args.catalog, args.output, mode=args.mode, legacy_atlas=args.legacy_atlas, motion=args.motion,
                  upper=args.upper, lower=args.lower, scale=args.scale, frames=args.frames, hidden=not args.visible)
