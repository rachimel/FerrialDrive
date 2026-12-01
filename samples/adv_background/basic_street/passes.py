"""공개 시연용 거리 장면의 패스. 기본 도형만 쓰며 게임 에셋을 읽지 않는다.

각 함수는 SceneContext 하나를 받는다. 전역 상태 없이 ctx로 카메라·레이어·요소별 난수를 쓴다.
"""
import numpy as np
from PIL import Image, ImageDraw

from Tools.adv_background.canvas import quad, rgba


def build_sky(ctx):
    """하늘은 교체 가능한 별도 층이다. 다른 패스는 이 결과에 의존하지 않는다."""
    c = ctx.data["colors"]
    w, h = ctx.camera.width, ctx.camera.height
    t = np.clip(np.arange(h, dtype=np.float32) / max(ctx.camera.hy, 1.0), 0, 1)[:, None, None]
    rgb = np.array(c["sky_top"], np.float32) * (1 - t) + np.array(c["sky_bottom"], np.float32) * t
    pixels = np.concatenate([np.broadcast_to(rgb, (h, w, 3)), np.full((h, w, 1), 255, np.float32)], axis=-1)
    ctx.add("00 하늘", "하늘 그러데이션", Image.fromarray((pixels + .5).astype(np.uint8), "RGBA"))


def build_ground(ctx):
    r, c = ctx.data["road"], ctx.data["colors"]
    near, far = 0.7, r["length_m"]
    road, walk, line = ctx.canvas(), ctx.canvas(), ctx.canvas()
    road.poly([(near, r["left_m"], 0), (far, r["left_m"], 0), (far, r["right_m"], 0), (near, r["right_m"], 0)], rgba(c["road"]))
    for a, b in ((r["left_m"] - r["walk_m"], r["left_m"]), (r["right_m"], r["right_m"] + r["walk_m"])):
        walk.poly([(near, a, 0), (far, a, 0), (far, b, 0), (near, b, 0)], rgba(c["walk"]))
    for l in (r["left_m"], r["right_m"]):
        line.stroke((1.2, l, 0), (far, l, 0))
    ctx.add("30 도로·보도", "도로 밑색", road, obj="ground")
    ctx.add("30 도로·보도", "보도 밑색", walk, obj="ground")
    ctx.add("30 도로·보도", "연석선", line, obj="ground")


def build_buildings(ctx):
    """왼쪽 건물 열. 건물마다 요소 ID별 난수라 한 건물을 바꿔도 다른 건물은 그대로다."""
    b, c = ctx.data["buildings"], ctx.data["colors"]
    plane = b["plane_l_m"]
    face, glass, line = ctx.canvas(), ctx.canvas(), ctx.canvas()
    s = b["start_s_m"]
    walls = []
    for index in range(b["count"]):
        rng = ctx.rng(f"building_{index:02d}")
        width = rng.uniform(*b["width_m"])
        height = rng.uniform(*b["height_m"])
        color = c["walls"][rng.randrange(len(c["walls"]))]
        s0, s1 = s, s + width
        walls.append((s0, s1, height))
        face.poly(quad(plane, s0, s1, 0, height), rgba(color))
        line.outline(quad(plane, s0, s1, 0, height))
        bays, floors = max(2, int(width / 2.4)), max(2, int(height / 3.2))
        step = width / bays
        for i in range(bays):
            a0, a1 = s0 + step * (i + .28), s0 + step * (i + .72)
            for f in range(floors):
                lo = 1.0 + f * 3.2
                hi = lo + 1.9
                if hi > height - .6:
                    continue
                glass.poly(quad(plane, a0, a1, lo, hi), rgba(c["glass"]))
                line.outline(quad(plane, a0, a1, lo, hi), width=.9)
        s = s1
    ctx.shared["walls"] = walls
    ctx.add("40 왼쪽 건물", "벽 밑색", face, obj="left")
    ctx.add("40 왼쪽 건물", "창 유리", glass, obj="left")
    ctx.add("40 왼쪽 건물", "선화", line, obj="left")


def build_light(ctx):
    """쿨톤 그늘 + 따뜻한 직사광. 해가 오른쪽에서 들어와 왼쪽 열 벽면은 빛을 받고 도로는 그늘이다."""
    c = ctx.data["colors"]
    owner_left = np.zeros((ctx.camera.height, ctx.camera.width), np.float32)
    for group, name, image, *_ in ctx.layers:
        if group.startswith("40 ") and name == "벽 밑색":
            owner_left = np.asarray(image, np.float32)[..., 3] / 255
    ground = np.zeros_like(owner_left)
    for group, name, image, *_ in ctx.layers:
        if group.startswith("30 ") and name != "연석선":
            ground = np.maximum(ground, np.asarray(image, np.float32)[..., 3] / 255)
    ground = ground * (1 - owner_left)
    ctx.add("90 조명", "그늘 (곱하기)", ctx.tint(c["shade"], ground * .8), "multiply")
    ctx.add("90 조명", "직사광 (곱하기)", ctx.tint(c["light"], owner_left), "multiply")


def build_guide(ctx):
    """숨김 가이드: 수평선과 소실점 투영선."""
    w, h = ctx.camera.width, ctx.camera.height
    vp = ctx.camera.vanishing_point()
    guide = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(guide)
    draw.line([(0, ctx.camera.hy), (w, ctx.camera.hy)], fill=(0, 190, 255, 255), width=2)
    for y in range(-400, h + 400, 120):
        draw.line([vp, (0, y)], fill=(0, 220, 90, 255), width=1)
    ctx.add("99 가이드", "수평선과 소실점", guide, visible=False)
