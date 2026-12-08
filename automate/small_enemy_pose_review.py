"""소형 적 포즈 표를 게임 렌더러(`SmallEnemyMeshBatch`)로 그려 검수 시트와 클립별 재생 GIF를 만든다.

- 시트: 클립마다 한 행, 진행률 7단계 열. `--compare`면 같은 열 아래에 절차 초안(bake_clips)을 함께 그린다.
- GIF: 클립별로 옆·3/4·정면 세 방향을 30fps로 재생한다. 걷기는 클립 보폭 속도로 흐르는 지면 눈금을 같이 그려
  지지발이 눈금과 함께 움직이는지(접지) 본다. 정상 속도와 1/2 속도를 따로 만든다.
- native_gl 창을 직접 열고 닫는다. 게임 에셋은 blockout 매니페스트와 포즈 표만 쓴다.

실행: python automate/small_enemy_pose_review.py --table 표.npz --output 폴더 [--compare] [--stride 1.2]
"""

import argparse
import json
from math import pi, radians, sin
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ferrial_drive.rendering.small_enemy_mesh import (CAMERA_ELEVATION_DEGREES, CLIPS, PIXELS_PER_METER, ROLES,  # noqa: E402
                                                      ROW_FLOATS, TEXTURE_KINDS, SmallEnemyMeshBatch, folder_uppers,
                                                      load_blockout,
                                                      load_part_mesh, load_pose_table)

BLOCKOUT = ROOT / "data/runtime/enemy_mesh/small_r28/blockout.json"
GROUND = (58, 62, 56)
TICK = (92, 98, 88)
VIEWS = (("side", 0.), ("three_quarter", -pi / 6), ("front", -pi / 2))  # 모델 yaw(+x가 화면 오른쪽)
SHEET_STEPS = 7


def read_frame(width, height):
    from OpenGL import GL as gl
    from PIL import Image

    gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, 0)
    gl.glPixelStorei(gl.GL_PACK_ALIGNMENT, 1)
    data = gl.glReadPixels(0, 0, width, height, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE)
    gl.glPixelStorei(gl.GL_PACK_ALIGNMENT, 4)
    return Image.frombytes("RGBA", (width, height), data).transpose(Image.FLIP_TOP_BOTTOM).convert("RGB")


class Stage:
    def __init__(self, canvas, batches):
        self.canvas, self.pico, self.batches = canvas, canvas.pico, batches

    def draw(self, placements, ticks=()):
        """placements: [(배치 번호, x, foot_y, yaw, scale, clip, seconds, role)]. ticks: [(x1, y1, x2, y2)]."""
        pico = self.pico
        pico.SDL_SetRenderDrawColor(pico.renderer, *GROUND, 255)
        pico.SDL_RenderClear(pico.renderer)
        pico.SDL_SetRenderDrawColor(pico.renderer, *TICK, 255)
        for x1, y1, x2, y2 in ticks:
            pico.SDL_RenderDrawLine(pico.renderer, int(x1), int(y1), int(x2), int(y2))
        for index, batch in enumerate(self.batches):
            chosen = sorted((row for row in placements if row[0] == index), key=lambda row: row[7])
            if not chosen:
                continue
            rows = np.zeros((len(chosen), ROW_FLOATS), dtype=np.float32)
            for i, (_, x, foot, yaw, scale, clip, seconds, role) in enumerate(chosen):
                clip_id = batch.clip_index[clip]
                rows[i, :12] = (x, foot, yaw, scale, clip_id, seconds, clip_id, seconds, 1., role, 0., 0.)
            counts = tuple(int(v) for v in np.bincount([row[7] for row in chosen], minlength=len(ROLES)))
            batch.upload_rows(rows)
            batch.draw_shadows(counts)
            batch.draw_bodies(counts)
        self.pico.fdrive_native_gl.external_draw()


def clip_lengths(batch):
    return batch.clip_seconds


def sheet(stage, size, scale, compare, output):
    from PIL import Image, ImageDraw

    width, height = size
    main = stage.batches[0]
    names = list(main.clip_names)
    rows_per_clip = 2 if compare else 1
    cell_w, cell_h = width / SHEET_STEPS, 150 * scale
    images = []
    for view, yaw in VIEWS[:2]:
        page = Image.new("RGB", (width, int(cell_h * rows_per_clip * len(names)) + 10), GROUND)
        for clip_row, name in enumerate(names):
            placements = []
            for step in range(SHEET_STEPS):
                ratio = step / (SHEET_STEPS - 1)
                for layer, batch in enumerate(stage.batches[:rows_per_clip]):
                    if name not in batch.clip_index:
                        continue  # 절차 초안에 없는 클립(사망 유형 등)
                    seconds = clip_lengths(batch)[name] * ratio * .9999
                    placements.append((layer, cell_w * (step + .5), cell_h * (layer + .78), yaw, scale, name,
                                       seconds, 0))
            stage.draw(placements)
            band = read_frame(width, height).crop((0, 0, width, int(cell_h * rows_per_clip)))
            page.paste(band, (0, int(cell_h * rows_per_clip * clip_row)))
            ImageDraw.Draw(page).text((6, int(cell_h * rows_per_clip * clip_row) + 4),
                                      f"{name}" + (" (top: pose table / bottom: procedural draft)" if compare else ""), fill=(230, 230, 230))
            stage.canvas.present()
        path = output / f"sheet_{view}.png"
        page.save(path)
        images.append(str(path))
    return images


def ground_ticks(origin_x, foot_y, scale, offset_m, width, yaw):
    """옆 보기 지면 눈금. offset_m만큼 뒤로 흐른다."""
    if yaw != 0.:
        return []
    k = PIXELS_PER_METER * scale
    y_scale = sin(radians(CAMERA_ELEVATION_DEGREES))
    ticks = []
    spacing = .5
    first = -6.
    for i in range(int(12 / spacing) + 1):
        x = first + i * spacing - (offset_m % spacing)
        sx = origin_x + x * k
        if 0 <= sx <= width:
            for lane in (-3.2, 0., 3.2):
                sy = foot_y - lane * y_scale * k
                ticks.append((sx, sy - 3, sx, sy + 3))
    return ticks


def gifs(stage, size, scale, stride_m, output, speeds=(1., .5)):
    width, height = size
    batch = stage.batches[0]
    lengths = clip_lengths(batch)
    walk_seconds = lengths["walk"]
    strides, role_clips = {}, {}
    walk_map = Path(stage.table_path).parent / "walk_types.json"
    if walk_map.is_file():
        document = json.loads(walk_map.read_text(encoding="utf-8"))
        strides, role_clips = document["stride_model_m"], document["roles"]
    results = []
    for name in batch.clip_names:
        seconds = lengths[name]
        loop = name.startswith("walk")
        hold = 0. if loop else .35
        for speed in speeds:
            frames = []
            total = (seconds + hold) / speed
            count = max(2, round(total * 30))
            for index in range(count):
                t = min(seconds * .9999, index / 30 * speed)
                ticks, placements = [], []
                for column, (view, yaw) in enumerate(VIEWS):
                    x = width * (column + .5) / len(VIEWS)
                    foot = height * .7
                    placements.append((0, x, foot, yaw, scale, name, t, 0))
                    if loop:
                        ticks += ground_ticks(x, foot, scale, strides.get(name, stride_m) * t / seconds, width, yaw)
                stage.draw(placements, ticks)
                frames.append(read_frame(width, height))
                stage.canvas.present()
            path = output / f"{name}_{'normal' if speed == 1 else 'half'}.gif"
            frames[0].save(path, save_all=True, append_images=frames[1:], duration=round(1000 / 30), loop=0)
            results.append(str(path))
    # 역할 4종 걷기
    frames = []
    clips = [role_clips.get(role, "walk") for role in ROLES]
    for index in range(round(max(lengths[clip] for clip in clips) * 2 * 30)):
        t = index / 30
        placements = [(0, width * (role + .5) / len(ROLES), height * .7, -pi / 6, scale * .8, clips[role],
                       t % lengths[clips[role]], role) for role in range(len(ROLES))]
        stage.draw(placements)
        frames.append(read_frame(width, height))
        stage.canvas.present()
    path = output / "walk_roles.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=round(1000 / 30), loop=0)
    results.append(str(path))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--compare", action="store_true", help="절차 초안(bake_clips)을 시트에 함께 그린다.")
    parser.add_argument("--stride", type=float, default=1.2, help="걷기 한 주기의 몸체 전진(모델 m).")
    parser.add_argument("--scale", type=float, default=1.6)
    parser.add_argument("--sheet-scale", type=float, default=1.)
    parser.add_argument("--no-gif", action="store_true")
    parser.add_argument("--part-mesh", help="텍스처 강체 부품 하체 폴더(lower.npz·basecolor/normal/energy.png).")
    parser.add_argument("--lighting", help="플레이어 조명 파일(lighting.json). 주면 게임과 같은 PBR로 그린다.")
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    from ferrial_drive.rendering.canvas import PicoCanvas

    geometry = load_blockout(BLOCKOUT)
    if args.part_mesh:
        folder = Path(args.part_mesh)
        geometry = load_part_mesh(folder / "lower.npz", geometry, {kind: folder / f"{kind}.png" for kind in TEXTURE_KINDS},
                                  folder_uppers(folder))
    table = load_pose_table(args.table)
    size = (1500, 420)
    report = {"table": str(args.table), "clips": list(table[2]), "info": table[1].tolist()}
    with PicoCanvas(*size, "Small Enemy Pose Review", driver="native_gl", vsync=False) as canvas:
        lighting = Path(args.lighting) if args.lighting else None
        batches = [SmallEnemyMeshBatch(canvas.pico, geometry, pose_table=table, lighting=lighting)]
        if args.compare:
            batches.append(SmallEnemyMeshBatch(canvas.pico, geometry, lighting=lighting))
        try:
            stage = Stage(canvas, batches)
            stage.table_path = args.table
            report["sheets"] = sheet(stage, size, args.sheet_scale, args.compare, output)
            if not args.no_gif:
                report["gifs"] = gifs(stage, size, args.scale, args.stride, output)
        finally:
            for batch in batches:
                batch.close()
    report["procedural_clips"] = [name for name, _, _ in CLIPS] if args.compare else None
    (output / "review.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "info"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
