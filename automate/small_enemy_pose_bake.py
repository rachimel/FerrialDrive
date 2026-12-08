"""Unreal에서 출력한 r28 소형 적 glTF 동작을 게임 포즈 표(npz)로 굽는다.

- 입력: `runtime_mesh_export` 출력 폴더(`mesh.gltf`와 클립별 `<이름>.gltf`).
- `GltfAsset`·`MeshSkeleton`·`SkinMotion`으로 30fps 샘플 → palette(월드 × 역바인드) → glTF 기저를 Blender
  모델 기저로 바꾸고(바인드 관절 위치와 blockout 피봇으로 구한 부호 순열) → 포즈 표 본 순서로 재배치한다.
- 출력: `table` (F,14,4,4) float32 열 우선, `info` (C,4) start·frames·loop·fps, `clips` 이름 배열.
  `small_enemy_mesh.bake_clips`와 같은 규약(반복 클립은 끝 프레임 제외, 단발은 끝 자세 포함)이다.
- 역할별 걷기: 표 옆 `walk_types.json`에 역할 → 걷기 클립과 클립별 보폭(모델 m/주기)을 쓴다.
- 사망 유형: 표 옆 `death_types.json`에 처치 연출 키(cut·delayed·blast·heavy) → 사망 클립 대응을 쓴다.
- 검사: 바인드 palette가 단위 행렬인지, 관절 위치가 blockout 피봇과 같은지, 선택한 설계 키와의 차이.

실행: python automate/small_enemy_pose_bake.py --gltf 출력폴더 --output data/runtime/enemy_mesh/small_r28/pose_table.npz
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "automate"))

from ferrial_drive.rendering.runtime_mesh import GltfAsset, MeshSkeleton, SkinMotion  # noqa: E402
from ferrial_drive.rendering.small_enemy_mesh import load_pose_table  # noqa: E402
import small_enemy_motion as motion  # noqa: E402

FPS = 30
PIVOT_TOLERANCE_M = 1e-4
IDENTITY_TOLERANCE = 1e-5


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def gltf_basis(skeleton, rig):
    """바인드 관절 위치(glTF)를 blockout 피봇(Blender m)에 맞추는 3×3 부호 순열."""
    bind = skeleton.world_pose(skeleton.bind_pose)
    pivots = rig.bone_positions()
    names = list(motion.BONE_NAMES)
    source = np.array([bind[skeleton.indices[name], :3, 3] for name in names], dtype=float)
    target = np.array([pivots[name] for name in names], dtype=float)
    solved, *_ = np.linalg.lstsq(source, target, rcond=None)
    basis = np.round(solved.T)
    if not (np.allclose(np.abs(basis).sum(axis=0), 1) and np.allclose(np.abs(basis).sum(axis=1), 1)):
        raise ValueError(f"glTF→Blender 기저가 부호 순열이 아니다: {solved.T}")
    error = float(np.abs(source @ basis.T - target).max())
    if error > PIVOT_TOLERANCE_M:
        raise ValueError(f"바인드 관절과 blockout 피봇이 {error:.6f}m 어긋난다.")
    return basis, error


def to_blender(palette, basis):
    change = np.eye(4)
    change[:3, :3] = basis
    return change @ palette @ np.linalg.inv(change)


def bake(folder, rig, clips=motion.CLIPS):
    folder = Path(folder)
    mesh = GltfAsset(folder / "mesh.gltf")
    skeleton = MeshSkeleton(mesh)
    missing = set(motion.BONE_NAMES) - set(skeleton.indices)
    if missing:
        raise ValueError(f"glTF 골격에 포즈 표 본이 없다: {sorted(missing)}")
    basis, pivot_error = gltf_basis(skeleton, rig)
    order = [skeleton.indices[name] for name in motion.BONE_NAMES]
    bind_palette = skeleton.palette(skeleton.world_pose(skeleton.bind_pose))[order]
    identity_error = float(np.abs(bind_palette - np.eye(4)).max())
    if identity_error > IDENTITY_TOLERANCE:
        raise ValueError(f"바인드 palette가 단위 행렬이 아니다: {identity_error}")
    packed, report = [], {"basis_gltf_to_blender": basis.tolist(), "bind_pivot_error_m": pivot_error,
                          "bind_palette_identity_error": identity_error, "clips": {}}
    for name, frames, loop in clips:
        path = folder / f"{name}.gltf"
        asset = GltfAsset(path)
        clip = SkinMotion.load(asset, skeleton)
        seconds = motion.clip_seconds(frames)
        if abs(clip.duration_seconds - seconds) > 1e-3:
            raise ValueError(f"{name} 길이 {clip.duration_seconds:.4f}s가 설계 {seconds:.4f}s와 다르다.")
        count = round(seconds * FPS) + (0 if loop else 1)
        times = np.arange(count) / FPS
        pose = clip.sample_many(times, loop)
        palette = skeleton.palette(skeleton.world_pose(pose))[:, order]
        table = np.array([[to_blender(matrix, basis) for matrix in frame] for frame in palette])
        # 설계 키(12fps)와 같은 시각의 차이.
        keys = motion.key_matrices(rig, name, frames, loop)
        key_times = np.arange(frames + 1) / motion.KEY_FPS
        sampled = clip.sample_many(key_times, False)
        at_keys = skeleton.palette(skeleton.world_pose(sampled))[:, order]
        at_keys = np.array([[to_blender(matrix, basis) for matrix in frame] for frame in at_keys])
        report["clips"][name] = {"gltf": path.name, "sha256": sha256(path), "seconds": seconds, "frames": count,
                                 "loop": loop, "key_frames_12fps": frames,
                                 "max_key_deviation": float(np.abs(at_keys - keys).max())}
        packed.append((name, table, loop))
    return motion.pack_table(packed), report


def table_checks(rig, table, info, names):
    """최종 표 기준: 클립별 최저 정점 높이와 걷기 지지발의 프레임당 월드 미끄러짐(클립 보폭 속도 반영)."""
    geometry = rig.geometry
    vertices = np.hstack((geometry.positions, np.ones((len(geometry.positions), 1))))
    bones = geometry.attributes[:, 0].astype(int)
    rows = table.transpose(0, 1, 3, 2).astype(float)
    result = {}
    for name, (start, count, loop, fps) in zip(names, info):
        frames = rows[int(start):int(start + count)]
        lowest = [float(np.einsum("nj,nj->n", frame[bones][:, 2, :], vertices).min()) for frame in frames]
        result[name] = {"min_z_m": round(min(lowest), 4), "frame_of_min": int(np.argmin(lowest))}
        if name in motion.WALK_BY_CLIP:
            speed = motion.WALK_BY_CLIP[name].stride_m / (count / fps)
            slips = {}
            for index, leg in enumerate(motion.LEGS):
                foot = np.append(rig.rest_feet[leg], 1)
                world = np.array([(frame[3 + index * 3] @ foot)[:3] + (speed * i / fps, 0, 0)
                                  for i, frame in enumerate(frames)])
                planted = world[:, 2] < rig.rest_feet[leg][2] + .005
                steps = np.linalg.norm(np.diff(world[:, :2], axis=0), axis=1)[planted[1:] & planted[:-1]]
                slips[leg] = round(float(steps.max()) if len(steps) else 0., 5)
            result[name]["planted_slip_m_per_frame"] = slips
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gltf", required=True, help="runtime_mesh_export 출력 폴더")
    parser.add_argument("--output", required=True)
    parser.add_argument("--only", nargs="*", help="일부 클립만 굽는다(첫 클립 검증용).")
    parser.add_argument("--target", choices=tuple(motion.TARGETS), default="r28",
                        help="동작 대상 형상(small_enemy_motion.py와 같은 이름).")
    args = parser.parse_args(argv)
    rig = motion.Rig(motion.configure(args.target))
    clips = [row for row in motion.CLIPS if not args.only or row[0] in args.only]
    packed, report = bake(args.gltf, rig, clips)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(output, **packed)
    table, info, names = load_pose_table(output)
    report["checks"] = table_checks(rig, table, info, names)
    # 본편이 처치 연출(kill style)로 사망 클립을 고르는 대응표. 원본은 automate/small_enemy_death_types.json이다.
    death_map = {"version": 1, "default_clip": motion.DEATH_DOCUMENT["default_clip"],
                 "kill_styles": {style: recipe.clip for recipe in motion.DEATH_RECIPES for style in recipe.kill_styles
                                 if recipe.clip in names},
                 "clips": [recipe.clip for recipe in motion.DEATH_RECIPES if recipe.clip in names]}
    (output.parent / "death_types.json").write_text(json.dumps(death_map, indent=1, ensure_ascii=False), encoding="utf-8")
    report["death_types"] = death_map
    # 역할 → 걷기 클립과 클립별 보폭(모델 m/주기). 원본은 automate/small_enemy_walk_types.json이다.
    walk_map = {"version": 1, "default_clip": motion.WALK_DOCUMENT["default_clip"],
                "roles": {role: gait.clip for gait in motion.WALK_GAITS for role in gait.roles if gait.clip in names},
                "stride_model_m": {gait.clip: gait.stride_m for gait in motion.WALK_GAITS if gait.clip in names}}
    (output.parent / "walk_types.json").write_text(json.dumps(walk_map, indent=1, ensure_ascii=False), encoding="utf-8")
    report["walk_types"] = walk_map
    report.update({"output": str(output), "sha256": sha256(output), "table_shape": list(table.shape),
                   "info": info.tolist(), "names": list(names), "blockout_sha256": sha256(motion.BLOCKOUT),
                   "target": args.target, "source_gltf": str(args.gltf)})
    if "part_mesh" in motion.TARGETS[args.target]:
        report["part_mesh_sha256"] = sha256(ROOT / motion.TARGETS[args.target]["part_mesh"])
    output.with_suffix(".json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "info"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
