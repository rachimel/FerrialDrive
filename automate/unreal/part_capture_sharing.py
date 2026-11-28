"""동일한 네이티브 파츠 포즈 열의 캡처 시퀀스를 공유한다."""

from hashlib import sha256
import struct


def _transform_values(transform):
    p, r, s = transform.translation, transform.rotation, transform.scale3d
    return p.x, p.y, p.z, r.x, r.y, r.z, r.w, s.x, s.y, s.z


def pose_signatures(plan, groups, definitions):
    """부모 본을 포함한 저장 AnimSequence의 전체 키를 기준으로 비교한다."""
    import unreal

    parents = {row["name"]: row["parent"] for row in plan["bones"]}
    bones_by_part = {}
    for part, meshes in groups.items():
        names = {mesh["bone"] for mesh in meshes}
        for bone in tuple(names):
            while (bone := parents.get(bone)) is not None:
                names.add(bone)
        bones_by_part[part] = tuple(sorted(names | {"Root"}))
    # MAP_Render의 숨은 전신 PoseMaster도 색상 패스의 그림자를 만든다.
    # 동일한 파츠 자세만으로 다른 전신 포즈의 렌더를 건너뛸 수 없다.
    all_bones = tuple(sorted(set(parents).union(*bones_by_part.values())))
    by_motion = {}
    local_by_motion = {}
    for motion, definition in definitions.items():
        animation = unreal.load_asset(definition["animation_asset"])
        if not isinstance(animation, unreal.AnimSequence):
            raise ValueError(f"AnimSequence를 읽지 못했다: {motion}")
        substeps = definition.get("bake_substeps", 1)
        rate = definition.get("fps", 12) * substeps
        count = definition["frame_count"] * substeps + 1
        track = {}
        for index in range(count):
            time = index / rate
            track[index] = {bone: struct.pack("<10d", *_transform_values(
                unreal.AnimationLibrary.get_bone_pose_for_time(animation, bone, time, False))) for bone in all_bones}
        def signature(bones):
            frames = [b"".join(row[bone] for bone in bones) for row in track.values()]
            static = all(frame == frames[0] for frame in frames[1:])
            digest = sha256(frames[0] if static else b"".join(frames)).hexdigest()
            return static, digest, 0 if static else rate

        by_motion[motion] = signature(all_bones)
        for part, bones in bones_by_part.items():
            local_by_motion[motion, part] = signature(bones)
    return by_motion, local_by_motion


def capture_plans(metadata, plan, groups, definitions):
    by_motion, local_by_motion = pose_signatures(plan, groups, definitions)
    shared = {part: plan_segments(metadata["segments"], by_motion) for part in groups}
    local = {part: plan_segments(metadata["segments"], {name: local_by_motion[name, part] for name in definitions})
             for part in groups}
    metadata["pose_only_sharing_frame_counts"] = {part: row["frame_count"] for part, row in local.items()}
    if metadata.get("plan_only"):
        metadata["pose_only_sharing"] = local
    return local if metadata.get("surface_mode") == "pbr" else shared


def plan_segments(segments, signatures):
    """정지는 중간 표본 하나를 참조하고, 동적 열은 같은 시간축의 열을 참조한다."""
    representatives, packed, samples = {}, [], []
    cursor = 0
    for segment in segments:
        static, pose, rate = signatures[segment["name"]]
        count = segment["count"]
        shape = 3 if static else count
        key = segment["direction"], static, pose, rate, shape
        if key not in representatives:
            representatives[key] = cursor
            packed.append(dict(segment, start=cursor, count=shape))
            cursor += shape
        start = representatives[key]
        samples.extend([start + 1, start + 1, True] if static else [start + frame, start + count - 1 - frame, False]
                       for frame in range(count))
    return {"segments": packed, "frame_count": cursor, "samples": samples}
