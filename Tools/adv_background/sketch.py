"""계획서의 요소 상자로 밑그림 게이트 자료(구도·명암·게임 합성 모의·수치 보고)를 만든다.

python Tools/adv_background/sketch.py --scene 경로/scene.json [--out-dir 폴더] [--width 1920]
패스를 실행하지 않는다. 사용자가 밑그림을 확인하기 전에는 레이어 세분화(본 작화)로 넘어가지 않는다(사용자 게이트 2).
"""
import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools.adv_background.camera import Camera  # noqa: E402
from Tools.adv_background.canvas import Canvas, LineStyle  # noqa: E402
from Tools.adv_background.scene import load_scene  # noqa: E402

# ADV 화면(1920×1080) 값. 원본: ferrial_drive/ui/adv_application.py. 테스트가 원본과 같은지 검사한다.
ADV_SCREEN = (1920, 1080)
ADV_GRADIENT_TOP_PIXELS = 396
ADV_TEXT_AREA = (200, 524, 1520, 1009 - 524)          # x, y, 너비, 높이
ADV_SHADE = (3, 5, 8)
ADV_GRADIENT_POWER = 1.35

FACES = {  # 이름: (꼭짓점 인덱스, 법선). 꼭짓점은 corners()의 순서
    "top": ((4, 5, 7, 6), (0, 0, 1)),
    "near_s": ((0, 2, 6, 4), (-1, 0, 0)), "far_s": ((1, 3, 7, 5), (1, 0, 0)),
    "left_l": ((0, 1, 5, 4), (0, -1, 0)), "right_l": ((2, 3, 7, 6), (0, 1, 0)),
}


def corners(box):
    s0, s1, l0, l1, h0, h1 = box
    return [(s, l, h) for h in (h0, h1) for l in (l0, l1) for s in (s0, s1)]


def sun_vector(sun):
    """해를 향하는 단위 벡터. 방위 0=+s(길 안쪽), 90=+l(오른쪽), 고도는 지평선에서 위로."""
    az, el = math.radians(sun["azimuth_deg"]), math.radians(sun["elevation_deg"])
    return (math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el))


def ground_shadow(box, sun):
    """상자가 지면(h=0)에 드리우는 그림자 다각형(볼록 껍질)."""
    ds, dl, dh = sun_vector(sun)
    pts = []
    for s, l, h in corners(box):
        pts.append((s - ds * h / dh, l - dl * h / dh))
    return convex_hull(pts)


def convex_hull(points):
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def visible_faces(box, camera):
    """카메라(원점, 눈높이)에서 앞면으로 보이는 면 이름."""
    eye = (0.0, 0.0, camera.eye)
    out = []
    pts = corners(box)
    for name, (index, normal) in FACES.items():
        center = [sum(pts[i][k] for i in index) / 4 for k in range(3)]
        to_eye = [eye[k] - center[k] for k in range(3)]
        if sum(normal[k] * to_eye[k] for k in range(3)) > 1e-9:
            out.append(name)
    return out


def element_mask(box, camera):
    """요소 상자의 화면 점유 마스크(bool)."""
    mask = Image.new("L", (camera.width, camera.height))
    draw = ImageDraw.Draw(mask)
    pts = corners(box)
    for index, _ in FACES.values():
        face = camera.clip_near([pts[i] for i in index])
        if len(face) > 2:
            draw.polygon([camera.project(p) for p in face], fill=255)
    return np.asarray(mask) > 0


def adv_gradient_alpha(height):
    """ADV 하단 그러데이션 알파(0~1), 출력 높이에 맞춘 열 벡터."""
    scale = height / ADV_SCREEN[1]
    top = ADV_GRADIENT_TOP_PIXELS * scale
    rows = np.arange(height, dtype=np.float32)
    span = height - top
    t = np.clip((rows - top) / max(span - 1, 1), 0, 1)
    return np.where(rows >= top, t ** ADV_GRADIENT_POWER, 0)[:, None]


def font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_guides(draw, camera, color=(150, 200, 230)):
    w, h = camera.width, camera.height
    vp = camera.vanishing_point()
    draw.line([(0, camera.hy), (w, camera.hy)], fill=color, width=2)
    for y in range(-h, 2 * h + 1, max(h // 9, 40)):
        draw.line([vp, (0, y)], fill=color + (90,) if len(color) == 3 else color, width=1)
        draw.line([vp, (w, y)], fill=color + (90,) if len(color) == 3 else color, width=1)


def composition(elements, focus, camera, style):
    canvas = Canvas(camera, style)
    image = Image.new("RGBA", (camera.width, camera.height), (250, 250, 248, 255))
    guide = Image.new("RGBA", image.size)
    draw_guides(ImageDraw.Draw(guide), camera)
    image.alpha_composite(guide)
    for e in elements:
        pts = corners(e["box"])
        color = (210, 60, 40) if e["id"] == focus else (42, 36, 44)
        for a, b in ((0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)):
            canvas.stroke(pts[a], pts[b], 1.6 if e["id"] == focus else 1.0, color)
    image.alpha_composite(canvas.done())
    draw = ImageDraw.Draw(image)
    label_font = font(max(12, camera.width // 90))
    margin = label_font.size if hasattr(label_font, "size") else 12
    for e in elements:
        s0, s1, l0, l1, h0, h1 = e["box"]
        anchor = ((s0 + s1) / 2, (l0 + l1) / 2, h1)
        if camera.depth(anchor[0], anchor[1]) > camera.near:
            x, y = camera.project(anchor)
            x = min(max(x, margin * 3), camera.width - margin * 3)      # 화면 밖 요소도 라벨은 가장자리에 남긴다
            y = min(max(y - 4, margin + 4), camera.height - 4)
            draw.text((x, y), e["id"], fill=(210, 60, 40) if e["id"] == focus else (30, 90, 160),
                      font=label_font, anchor="mb")
    return image.convert("RGB")


def value_study(elements, sun, camera, style):
    """흑백 명암: 지면, 지면 그림자, 해 방향에 따른 면 밝기. 상자끼리의 그림자는 계산하지 않는다."""
    canvas = Canvas(camera, style)
    sky_tone, ground_tone, shadow_tone, shade_tone = 186, 140, 78, 88   # 직사광 면은 160~245
    far = max([e["box"][1] for e in elements] + [60.0]) * 2
    canvas.poly([(camera.near + .1, -far, 0), (far, -far, 0), (far, far, 0), (camera.near + .1, far, 0)],
                (ground_tone,) * 3 + (255,))
    for e in elements:
        if e["box"][4] <= 0.01:
            hull = ground_shadow(e["box"], sun)
            if len(hull) > 2:
                canvas.poly([(s, l, 0.002) for s, l in hull], (shadow_tone,) * 3 + (255,))
    d = sun_vector(sun)
    order = sorted(elements, key=lambda e: -camera.depth((e["box"][0] + e["box"][1]) / 2, (e["box"][2] + e["box"][3]) / 2))
    for e in order:
        pts = corners(e["box"])
        for name in visible_faces(e["box"], camera):
            index, normal = FACES[name]
            facing = sum(normal[k] * d[k] for k in range(3))
            tone = int(160 + 85 * facing) if facing > 0 else shade_tone
            canvas.poly([pts[i] for i in index], (tone,) * 3 + (255,))
            canvas.outline([pts[i] for i in index], width=.8, heavy_bottom=1)
    sky = Image.new("RGBA", (camera.width, camera.height), (sky_tone,) * 3 + (255,))
    sky.alpha_composite(canvas.done())
    return sky.convert("RGB")


def game_mock(values):
    """명암본 위에 ADV 하단 그러데이션과 글자 영역·대사 줄 자리를 얹는다(기본 투명도 0%)."""
    w, h = values.size
    rgb = np.asarray(values, np.float32)
    alpha = adv_gradient_alpha(h)[..., None]
    rgb = rgb * (1 - alpha) + np.array(ADV_SHADE, np.float32) * alpha
    image = Image.fromarray((rgb + .5).astype(np.uint8))
    draw = ImageDraw.Draw(image)
    sx, sy = w / ADV_SCREEN[0], h / ADV_SCREEN[1]
    x, y, tw, th = ADV_TEXT_AREA
    draw.rectangle([x * sx, y * sy, (x + tw) * sx, (y + th) * sy], outline=(120, 170, 210), width=1)
    for row in range(3):                                  # 대사 3줄 자리(줄 높이 60px)
        top = (y + 40 + row * 60) * sy
        draw.rectangle([x * sx, top, (x + tw * (.9 - .18 * row)) * sx, top + 30 * sy], fill=(230, 232, 236))
    return image


def report(config, camera):
    plan = config.get("plan", {})
    elements, focus = plan.get("elements", []), plan.get("focus")
    total = camera.width * camera.height
    text_top = ADV_TEXT_AREA[1] * camera.height / ADV_SCREEN[1]
    rows = np.arange(camera.height)[:, None]
    out = {"vanishing_point_px": [round(v, 1) for v in camera.vanishing_point()],
           "horizon_y_px": round(camera.hy, 1), "size_px": [camera.width, camera.height],
           "sun": plan.get("sun"), "elements": []}
    for e in elements:
        mask = element_mask(e["box"], camera)
        area = int(mask.sum())
        faces = visible_faces(e["box"], camera)
        hidden = int((mask & (rows >= text_top)).sum())
        pts = [camera.project(p) for p in camera.clip_near(corners(e["box"]))]
        cut = any(not (0 <= x <= camera.width and 0 <= y <= camera.height) for x, y in pts)
        out["elements"].append({
            "id": e["id"], "screen_share": round(area / total, 4),
            "under_dialogue_ratio": round(hidden / area, 3) if area else None,
            "visible_faces": faces, "top_visible": "top" in faces, "cut_by_frame": cut,
        })
    if focus:
        shares = {x["id"]: x["screen_share"] for x in out["elements"]}
        out["focus"] = {"id": focus, "screen_share": shares.get(focus),
                        "rank": sorted(shares, key=shares.get, reverse=True).index(focus) + 1 if focus in shares else None}
    return out


def sheet(images, labels, cell_width=960):
    cell_height = round(cell_width * images[0].height / images[0].width)
    out = Image.new("RGB", (cell_width * 2 + 8, (cell_height + 26) * ((len(images) + 1) // 2)), "white")
    draw = ImageDraw.Draw(out)
    for i, (image, label) in enumerate(zip(images, labels)):
        x, y = (i % 2) * (cell_width + 8), (i // 2) * (cell_height + 26)
        draw.text((x + 4, y + 4), label, fill="black", font=font(16))
        out.paste(image.resize((cell_width, cell_height), Image.LANCZOS), (x, y + 24))
    return out


def run(scene_path, out_dir=None, width=None):
    config = load_scene(scene_path)
    plan = config.get("plan")
    if not plan or not plan.get("elements") or not plan.get("sun"):
        raise SystemExit("plan.elements와 plan.sun이 필요하다. 먼저 plan.py로 계획서를 검사한다.")
    camera = Camera.from_config(config["camera"], width)
    style = LineStyle.from_config(config.get("line"))
    out = Path(out_dir) if out_dir else config["_root"] / "sketch"
    out.mkdir(parents=True, exist_ok=True)
    name = f"{config['scene_id']}_sketch"
    comp = composition(plan["elements"], plan.get("focus"), camera, style)
    values = value_study(plan["elements"], plan["sun"], camera, style)
    mock = game_mock(values)
    data = report(config, camera)
    for suffix, image in (("composition", comp), ("values", values), ("game_mock", mock)):
        image.save(out / f"{name}_{suffix}.png")
    sheet([comp, values, mock],
          ["1 composition: boxes, horizon, vanishing lines", "2 values: sun shading and ground shadows",
           "3 game mock: ADV gradient and text area"]).save(out / f"{name}_sheet.png")
    (out / f"{name}_report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out_dir": str(out), **data}, ensure_ascii=False, indent=2))
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scene", required=True, type=Path)
    parser.add_argument("--out-dir", type=Path, help="출력 폴더(기본: scene.json 옆 sketch/)")
    parser.add_argument("--width", type=int, help="출력 가로 화소")
    args = parser.parse_args()
    run(args.scene, args.out_dir, args.width)


if __name__ == "__main__":
    main()
