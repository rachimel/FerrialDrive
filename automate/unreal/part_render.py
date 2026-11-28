"""원본 동작·분리 메시를 재사용하는 파츠 렌더의 입력과 재생 표를 준비한다."""

import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUPPORTED_SAMPLE_FPS = (12, 24, 30, 48)
DEFAULT_PART_SAMPLE_FPS = 24


def read(path):
    path = Path(path)
    return json.loads((path if path.is_absolute() else ROOT / path).read_text(encoding="utf-8-sig"))


def project_point(point, camera, size):
    def unit(values):
        length = math.sqrt(sum(value * value for value in values))
        return [value / length for value in values]
    forward = unit([b - a for a, b in zip(camera["position"], camera["target"])])
    right = unit([-forward[1], forward[0], 0])
    up = [-forward[2] * right[1], forward[2] * right[0], forward[0] * right[1] - forward[1] * right[0]]
    offset = [a - b for a, b in zip(point, camera["target"])]
    scale = size[0] / camera["width_cm"]
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))
    return [size[0] / 2 + dot(offset, right) * scale, size[1] / 2 - dot(offset, up) * scale,
            dot([a - b for a, b in zip(point, camera["position"])], forward)]


def segment_anchors(source, segment, camera, size, fps, tracking=None):
    from automate.unreal.pose_math import from_euler, rotate
    tracking = tracking or read(source["tracking"]["output"])
    names = ("Root", "waist", "head", "hand_l", "hand_r", "slot_l", "slot_r", "weapon_gun", "weapon_sword", "scabbard")
    result = []
    rotation = from_euler([0, segment["yaw_degrees"], 0])
    for frame in range(segment["count"]):
        phase = frame * tracking["sample_hz"] / fps
        left = min(int(phase), len(tracking["samples"]) - 1)
        right = min(left + 1, len(tracking["samples"]) - 1)
        a, b = tracking["samples"][left]["extra_bones"], tracking["samples"][right]["extra_bones"]
        # 높이 보정이 들어간 동작도 고정된 바닥 피벗으로 출력한다.
        root_axes = 2 if source.get("allow_vertical_root") else 3
        if any(abs(value) > .001 for value in a["Root"]["position_cm"][:root_axes]):
            raise ValueError("움직이는 Root의 독립 파츠 기준점은 별도 검증이 필요하다.")
        points = {}
        for name in names:
            if name in a:
                position = [x + (y - x) * (phase - left) for x, y in zip(a[name]["position_cm"], b[name]["position_cm"])]
                points[name] = project_point(rotate(rotation, position), camera, size)
        result.append(points)
    return result


def schedule(motions, directions, *, fps=12):
    if type(fps) is not int or fps not in SUPPORTED_SAMPLE_FPS:
        raise ValueError("출력 표본은 12·24·30·48fps 중 하나여야 한다.")
    if not directions or len(set(directions)) != len(directions) or any(type(d) is not int or not 0 <= d < 8 for d in directions):
        raise ValueError("중복 없는 0~7 방향 목록이 필요하다.")
    result, cursor = [], 0
    for name, source in motions.items():
        count = source["frame_count"]
        if source.get("fps", 12) != 12 or type(count) is not int or count < 1:
            raise ValueError("12fps 원본 동작이 필요하다.")
        intervals, remainder = divmod(count * fps, 12)
        if remainder:
            raise ValueError(f"동작 끝점이 {fps}fps 표본과 일치하지 않는다: {name}")
        for direction in directions:
            samples = intervals + 1
            result.append({"name": name, "direction": direction, "yaw_degrees": direction * 45,
                           "start": cursor, "count": samples, "source_frame_count": count,
                           "duration_seconds": count / 12, "loop": bool(source.get("loop")),
                           "animation": source["animation_asset"], "attachments": source.get("attachments", [])})
            cursor += samples
    return result, cursor


def prepare(request):
    from automate.unreal.render_units import partition_parts
    from automate.unreal.pose_table import upper_bone_names
    if request.get("reference_multiplier", 4) not in (2, 4):
        raise ValueError("중간 시각 비교용 참조 배수는 2 또는 4여야 한다.")
    original = read(request["source_request"])
    scene = read(original["scene_template"])["scenes"][original.get("scene_index", 20)]
    scene = json.loads(json.dumps(scene))
    plan = read(original["rig_plan"])
    splits = {}
    if request.get("split_back_weapon"):
        splits["back_weapon"] = {"subarm"}
    if request.get("split_arms"):
        for side, label in (("l", "left_arm"), ("r", "right_arm")):
            splits[label] = {f"{bone}_{side}" for bone in ("shoulder_upper", "shoulder_lower", "arm_upper", "arm_lower")}
    if splits:
        body = scene["groups"]["body"]
        for name, bones in splits.items():
            ids = {part["id"] for part in plan["parts"] if part["bone"] in bones}
            if not ids or not ids.issubset(body) or name in scene["groups"]:
                raise ValueError("Body에 분리할 부품이 필요하다: " + name)
            scene["groups"][name] = [part for part in body if part in ids]
            body = [part for part in body if part not in ids]
        scene["groups"]["body"] = body
        scene.pop("reuse_mesh_root", None)
        for name in ("body", *splits):
            scene.get("reuse_meshes", {}).pop(name, None)
    groups = partition_parts(plan, scene["groups"])
    names = request.get("motions", list(original["motions"]))
    if not names or len(names) != len(set(names)) or any(name not in original["motions"] for name in names):
        raise ValueError("기존 제작 요청의 동작 목록이 필요하다.")
    motions = {name: read(original["motions"][name]) for name in names}
    fps = request.get("sample_fps", DEFAULT_PART_SAMPLE_FPS)
    segments, count = schedule(motions, request.get("directions", list(range(8))), fps=fps)
    ownership = {}
    hashes = {}
    for path in [request["source_request"], original["rig_plan"], original["scene_template"],
                 *(original["motions"][name] for name in names)]:
        hashes[path] = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
    for name, source in motions.items():
        tracking_path = source["tracking"]["output"]
        hashes[tracking_path] = hashlib.sha256((ROOT / tracking_path).read_bytes()).hexdigest()
        uniform_space = original.get("uniform_space")
        if uniform_space not in (None, "upper", "lower"):
            raise ValueError("전체 포즈의 추종 공간은 upper 또는 lower다.")
        upper = upper_bone_names(plan, source.get("attachments", []), motion=name) if uniform_space is None else ()
        ownership[name] = {}
        for key, parts in groups.items():
            spaces = {uniform_space} if uniform_space else {"upper" if part["bone"] in upper else "lower" for part in parts}
            if len(spaces) != 1:
                raise ValueError("서로 다른 추종 공간이 섞인 출력 단위: " + key)
            ownership[name][key] = spaces.pop()
    workspace = ROOT / request["workspace"]
    if not workspace.resolve().is_relative_to(ROOT / "automate/workspace"):
        raise ValueError("자동화 작업본 경로가 필요하다.")
    workspace.mkdir(parents=True, exist_ok=True)
    scene.update(asset_root=request["asset_root"] + "/Seed", animation=next(iter(motions.values()))["animation_asset"],
                 frame_count=2, report=str(workspace / "seed.json"))
    factor = request.get("canvas_factor", 1)
    if factor < 1:
        raise ValueError("기존 픽셀 밀도를 유지하는 캔버스 여백만 추가할 수 있다.")
    scene["size"] = [round(value * factor) for value in scene["size"]]
    scene["camera"]["width_cm"] *= factor
    capture_side = request.get("capture_side")
    if capture_side is not None:
        if type(capture_side) is not int or capture_side < 16 or scene["size"][0] != scene["size"][1]:
            raise ValueError("정사각 출력의 capture_side는 16 이상의 정수여야 한다.")
        scene["size"] = [capture_side, capture_side]
    pixel_scale = request.get("pixel_scale", original.get("pixel_scale", 1))
    if isinstance(pixel_scale, bool) or not isinstance(pixel_scale, (int, float)) or not math.isfinite(pixel_scale) or pixel_scale <= 0:
        raise ValueError("pixel_scale은 양의 유한한 배율이어야 한다.")
    trackers = {name: read(source["tracking"]["output"]) for name, source in motions.items()}
    for segment in segments:
        segment["anchors"] = segment_anchors(motions[segment["name"]], segment, scene["camera"], scene["size"], fps,
                                             trackers[segment["name"]])
    metadata = {"version": 1, "type": "independent_part_capture", "fps": fps, "segments": segments,
                "frame_count": count, "size": scene["size"], "camera": scene["camera"],
                "pixel_scale": pixel_scale, "parts": list(groups),
                "part_counts": {key: len(parts) for key, parts in groups.items()}, "ownership": ownership,
                "rig_plan": original["rig_plan"], "sources": {name: original["motions"][name] for name in names},
                "source_sha256": hashes, "source_poses_modified": False,
                "reference_scope": "canonical equal upper/lower directions; mixed-direction relighting remains unverified"}
    surface = request.get("surface_mode")
    if surface not in (None, "audit", "runtime", "pbr"):
        raise ValueError("표면 출력 모드는 audit·runtime·pbr 중 하나여야 한다.")
    if surface:
        metadata["surface_mode"] = surface
        if request.get("reuse_capture") or surface == "audit" and request.get("share_capture_poses"):
            raise ValueError("표면 비교는 독립 캡처를 필요로 한다.")
        if surface in ("runtime", "pbr"):
            from automate.unreal.shadow_proxy import build_shadow_proxy
            metadata["shadow_proxy"] = build_shadow_proxy(plan, trackers, anchor_bone=original.get("shadow_anchor_bone"))
    if request.get("share_capture_poses"):
        from automate.unreal.part_capture_sharing import capture_plans
        if request.get("plan_only"):
            metadata["plan_only"] = True
        metadata["capture_sharing"] = capture_plans(metadata, plan, groups, motions)
    if request.get("upscale_filter") == "bounded_bicubic":
        metadata["upscale_filter"] = "bounded_bicubic"
    return scene, metadata
