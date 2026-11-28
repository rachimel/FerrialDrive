"""기존 동작을 파츠별로 분리해 색상·에너지·양방향 벡터·깊이를 MRQ로 출력한다."""

import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
EXECUTOR = None


def validate_camera(camera, scene):
    import math
    position = camera.get_actor_location()
    forward = camera.get_actor_forward_vector()
    actual = [position.x, position.y, position.z]
    direction = [b - a for a, b in zip(scene["camera"]["position"], scene["camera"]["target"])]
    length = math.sqrt(sum(value * value for value in direction))
    expected = [value / length for value in direction]
    if (any(abs(a - b) > .001 for a, b in zip(actual, scene["camera"]["position"]))
            or any(abs(a - b) > .0001 for a, b in zip((forward.x, forward.y, forward.z), expected))
            or abs(camera.camera_component.ortho_width - scene["camera"]["width_cm"]) > .001
            or abs(camera.camera_component.aspect_ratio - scene["size"][0] / scene["size"][1]) > .0001):
        raise ValueError("재사용 장면의 카메라와 출력 요청이 다르다.")


def packed_sequence(prefix, name, master, camera, metadata, *, reverse=False, multiplier=1):
    import unreal
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    sequence = tools.create_asset(name, prefix, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    sequence.set_display_rate(unreal.FrameRate(metadata["fps"] * multiplier, 1))
    count = metadata["frame_count"] * multiplier
    sequence.set_playback_start(0)
    sequence.set_playback_end(count)
    binding = sequence.add_possessable(master)
    animation_track = binding.add_track(unreal.MovieSceneSkeletalAnimationTrack)
    transform = binding.add_track(unreal.MovieScene3DTransformTrack).add_section()
    transform.set_range(0, count)
    channels = transform.get_all_channels()
    if len(channels) < 9:
        raise RuntimeError("변환 채널 9개를 찾을 수 없다.")
    for index, channel in enumerate(channels[:9]):
        channel.set_default(1.0 if index >= 6 else 0.0)
    for segment in metadata["segments"]:
        start = segment["start"] * multiplier
        end = start + segment["count"] * multiplier
        section = animation_track.add_section()
        params = section.get_editor_property("params")
        animation = unreal.load_asset(segment["animation"])
        if not isinstance(animation, unreal.AnimSequence):
            raise FileNotFoundError(segment["animation"])
        params.set_editor_property("animation", animation)
        params.set_editor_property("reverse", reverse)
        params.set_editor_property("end_frame_offset", unreal.FrameNumber(-1))
        section.set_editor_property("params", params)
        section.set_range(start, end)
        channels[5].add_key(unreal.FrameNumber(start), float(segment["yaw_degrees"]),
                            interpolation=unreal.MovieSceneKeyInterpolation.CONSTANT)
    camera_binding = sequence.add_possessable(camera)
    cut = sequence.add_track(unreal.MovieSceneCameraCutTrack).add_section()
    cut.set_range(0, count)
    identity = unreal.MovieSceneObjectBindingID()
    identity.set_editor_property("guid", camera_binding.get_id())
    cut.set_camera_binding_id(identity)
    unreal.EditorAssetLibrary.save_loaded_asset(sequence)
    return sequence, count


def isolated_map(source, destination, selected, *, shadowless=False):
    import unreal
    if not unreal.EditorLoadingAndSavingUtils.load_map(source):
        raise RuntimeError("분리 메시 장면을 열 수 없다: " + source)
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    master, camera, found = None, None, False
    for actor in actors.get_all_level_actors():
        if isinstance(actor, unreal.SkeletalMeshActor):
            label = actor.get_actor_label()
            actor.skeletal_mesh_component.set_visibility(label == selected)
            if label == selected:
                found = True
            if label == "PoseMaster":
                master = actor
                if shadowless:
                    actor.skeletal_mesh_component.set_cast_shadow(False)
                    actor.skeletal_mesh_component.set_editor_property("cast_hidden_shadow", False)
        elif isinstance(actor, unreal.StaticMeshActor):
            actor.static_mesh_component.set_visibility(False)
        elif isinstance(actor, unreal.CameraActor):
            camera = actor
    if not found or master is None or camera is None:
        raise ValueError("출력 파츠·공유 포즈·카메라가 필요하다: " + selected)
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    unreal.EditorLoadingAndSavingUtils.save_map(world, destination)
    unreal.EditorLoadingAndSavingUtils.load_map(destination)
    current = actors.get_all_level_actors()
    master = next(actor for actor in current if actor.get_actor_label() == "PoseMaster")
    camera = next(actor for actor in current if isinstance(actor, unreal.CameraActor))
    return master, camera


def reusable_surface_parts(source, scene, metadata):
    """광원이 구워지지 않는 동일 파츠·포즈 캡처만 연결한다."""
    from part_capture_sharing import pose_signatures
    from part_render import read
    from render_units import partition_parts

    path = (ROOT / source).resolve()
    if not path.is_relative_to(ROOT / "output") or not read(path / "status.json")["success"]:
        raise ValueError("완료된 파츠 표면 캡처만 재사용할 수 있다.")
    prior = read(path / "provenance.json")
    for field in ("surface_mode", "camera", "size", "fps", "pixel_scale"):
        if metadata[field] != prior[field]:
            raise ValueError("다른 파츠 표면 캡처 조건이다: " + field)
    def timeline(capture):
        return [{key: value for key, value in segment.items() if key not in ("animation", "anchors")}
                for segment in capture["segments"]]
    if timeline(metadata) != timeline(prior):
        raise ValueError("다른 파츠 표면 캡처 시퀀스다.")
    if metadata["surface_mode"] != "pbr" or scene["source_mesh"] != prior["scene"]["source_mesh"]:
        raise ValueError("같은 골격의 PBR 캡처가 필요하다.")
    plan, prior_plan = read(metadata["rig_plan"]), read(prior["rig_plan"])
    definitions = {p["id"]: p for p in plan["parts"]}
    prior_parts = {p["id"]: p for p in prior_plan["parts"]}
    source_request = read(prior["request"]["source_request"])
    original = read(source_request["scene_template"])["scenes"][source_request.get("scene_index", 20)]
    for field in ("energy_materials", "non_emissive_materials", "reference_energy", "lighting", "light_rotation"):
        if scene.get(field) != original.get(field):
            raise ValueError("파츠 캡처의 재질·광원 조건이 다르다: " + field)
    current_motions = {name: read(definition) for name, definition in metadata["sources"].items()}
    prior_motions = {name: read(definition) for name, definition in prior["sources"].items()}
    _, current_signatures = pose_signatures(plan, partition_parts(plan, scene["groups"]), current_motions)
    _, prior_signatures = pose_signatures(prior_plan, partition_parts(prior_plan, original["groups"]), prior_motions)
    output = {}
    for name, ids in scene["groups"].items():
        if (metadata["parts"][0] == name or prior["scene"]["parts"].get(name, {}).get("parts") != ids
                or any(definitions[part] != prior_parts.get(part) for part in ids)
                or scene.get("reuse_meshes", {}).get(name) != original.get("reuse_meshes", {}).get(name)
                or any(current_signatures[motion, name] != prior_signatures.get((motion, name)) for motion in current_motions)
                or metadata.get("capture_sharing", {}).get(name, {}).get("samples")
                != prior.get("capture_sharing", {}).get(name, {}).get("samples")):
            continue
        # WorldPosition의 표면 좌표 보정은 새 대표 파츠에서 측정한다.
        reused = Path(prior.get("reused_outputs", {}).get(name, path / name)).resolve()
        if not reused.is_relative_to(ROOT / "output") or not reused.is_dir():
            raise ValueError("재사용할 원본 표면 패스가 없다: " + name)
        output[name] = str(reused)
    return output


def start(request):
    import unreal
    from part_render import prepare
    from render_units import prepare as prepare_units
    from motion_vector_capture import configure
    global EXECUTOR
    prefix = request["asset_root"]
    output = (ROOT / request["output"]).resolve()
    if not prefix.startswith("/Game/MechLab/RenderUnits_") or unreal.EditorAssetLibrary.list_assets(prefix, recursive=True):
        raise ValueError("새 파츠 출력 후보 에셋 경로가 필요하다.")
    if not output.is_relative_to(ROOT / "output") or output.exists():
        raise ValueError("새 렌더 출력 경로가 필요하다.")
    subsystem = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
    queue = subsystem.get_queue()
    if queue.get_jobs():
        raise RuntimeError("기존 렌더 큐를 덮어쓰지 않는다.")
    scene, metadata = prepare(request)
    if request.get("plan_only"):
        output.mkdir(parents=True)
        (output / "provenance.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        (output / "status.json").write_text(json.dumps({"success": True, "phase": "plan"}), encoding="utf-8")
        unreal.SystemLibrary.quit_editor()
        return
    reused = {}
    if request.get("reuse_capture"):
        previous = (ROOT / request["reuse_capture"]).resolve()
        if not previous.is_relative_to(ROOT / "output") or not json.loads((previous / "status.json").read_text())["success"]:
            raise ValueError("완료한 후보의 네이티브 렌더만 재사용할 수 있다.")
        old = json.loads((previous / "provenance.json").read_text())
        for key in ("fps", "segments", "size", "camera", "source_sha256", "reference_multiplier"):
            current = request.get(key, 4) if key == "reference_multiplier" else metadata[key]
            if current != old[key]:
                raise ValueError("출력 재사용 조건이 다르다: " + key)
        if metadata.get("capture_sharing") != old.get("capture_sharing"):
            raise ValueError("출력 재사용 조건이 다르다: capture_sharing")
        for name, ids in scene["groups"].items():
            prior = old["scene"]["parts"].get(name)
            if prior and prior["parts"] == ids:
                reused[name] = str(previous / name)
                scene.setdefault("reuse_meshes", {})[name] = prior["mesh"]
        reused["reference"] = str(previous / "reference")
    if request.get("reuse_surface_capture"):
        reused.update(reusable_surface_parts(request["reuse_surface_capture"], scene, metadata))
    if request.get("prepared_scene"):
        seed = json.loads((ROOT / request["prepared_scene"]).read_text(encoding="utf-8"))
        prepared_groups = {name: part["parts"] for name, part in seed["parts"].items()}
        if seed["source_mesh"] != scene["source_mesh"] or prepared_groups != scene["groups"]:
            raise ValueError("준비된 분리 메시와 현재 원본이 다르다.")
    else:
        prepare_units(scene)
        seed = json.loads(Path(scene["report"]).read_text(encoding="utf-8"))
    output.mkdir(parents=True)
    from part_render import project_point
    pivot = seed["pivot"]
    if request.get("capture_side"):
        x, top, _ = project_point([0, 0, 0], scene["camera"], scene["size"])
        pivot = [x, scene["size"][1] - top]
    metadata.update(engine=unreal.SystemLibrary.get_engine_version(), pivot=pivot,
                    scene=seed, request=request, jobs=[], reused_outputs=reused)
    jobs = metadata["jobs"]
    surface = metadata.get("surface_mode")
    runtime_surface = surface in ("runtime", "pbr")
    base = {"asset_root": prefix, "output": request["output"], "size": metadata["size"],
            "pivot": metadata["pivot"], "actor_layers": []}
    for part in metadata["parts"]:
        if part in reused:
            continue
        asset = prefix + "/" + part
        timeline = metadata.get("capture_sharing", {}).get(part, metadata)
        timeline = {**timeline, "fps": metadata["fps"]}
        master, camera = isolated_map(seed["map"], asset + "/MAP_Color", part, shadowless=runtime_surface)
        validate_camera(camera, scene)
        for reverse, label in ((False, "forward"), (True, "reverse")):
            if reverse and surface == "audit":
                break
            sequence, count = packed_sequence(asset, "LS_" + label, master, camera, timeline, reverse=reverse)
            depth = not reverse and surface != "audit"
            spec = {**base, "map": asset + "/MAP_Color", "depth_pass": depth,
                    "surface_passes": bool(surface and not reverse),
                    "material_passes": surface == "pbr" and not reverse,
                    "world_position_pass": runtime_surface and not reverse and part == metadata["parts"][0]}
            job = configure(queue, spec, part + "/" + label, sequence, metadata["fps"], count, surface != "audit")
            jobs.append({**job, "part": part, "pass": label, "depth": depth})
        if surface == "audit":
            continue
        master, camera = isolated_map(seed["energy_map"], asset + "/MAP_Energy", part)
        validate_camera(camera, scene)
        sequence, count = packed_sequence(asset, "LS_Energy", master, camera, timeline)
        job = configure(queue, {**base, "map": asset + "/MAP_Energy", "mask_pass": True},
                        part + "/energy", sequence, metadata["fps"], count, False)
        jobs.append({**job, "part": part, "pass": "energy"})
    multiplier = request.get("reference_multiplier", 4)
    if "reference" not in reused and not surface:
        asset = prefix + "/Reference"
        master, camera = isolated_map(seed["reference_map"], asset + "/MAP_Reference", "PoseMaster")
        validate_camera(camera, scene)
        sequence, count = packed_sequence(asset, "LS_Reference", master, camera, metadata, multiplier=multiplier)
        jobs.append(configure(queue, {**base, "map": asset + "/MAP_Reference"}, "reference", sequence,
                              metadata["fps"] * multiplier, count, False))
    metadata["reference_multiplier"] = multiplier
    (output / "provenance.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    execute(request, queue, metadata)


def start_prepared(request):
    import hashlib
    import os
    import shutil
    import unreal
    from motion_vector_capture import configure
    source = (ROOT / request["prepared_capture"]).resolve()
    output = (ROOT / request["output"]).resolve()
    if not source.is_relative_to(ROOT / "output") or not output.is_relative_to(ROOT / "output") or output.exists():
        raise ValueError("기존 준비 보고서와 새 출력 경로가 필요하다.")
    metadata = json.loads(source.read_text(encoding="utf-8"))
    if metadata.get("type") != "independent_part_capture":
        raise ValueError("분리 렌더 준비 보고서가 아니다.")
    for path, digest in metadata["source_sha256"].items():
        if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
            raise ValueError("준비 후 원본이 변경됐다: " + path)
    prefix = metadata.get("asset_root") or metadata["request"]["asset_root"]
    if not prefix.startswith("/Game/MechLab/RenderUnits_"):
        raise ValueError("이 작업의 준비 후보만 재사용한다.")
    subsystem = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
    queue = subsystem.get_queue()
    if queue.get_jobs():
        raise RuntimeError("기존 렌더 큐를 덮어쓰지 않는다.")
    base = {"output": request["output"], "size": metadata["size"], "actor_layers": [], "pivot": metadata["pivot"]}
    jobs, reused = [], []
    planned = metadata["jobs"]
    if request.get("only_jobs"):
        names = request["only_jobs"]
        if (metadata.get("surface_mode") != "audit" or len(names) != len(set(names))
                or not set(names) <= {job["name"] for job in planned}):
            raise ValueError("표면 비교의 준비된 패스만 선택해 다시 출력할 수 있다.")
        planned = [job for job in planned if job["name"] in names]
        metadata["parts"] = [job["part"] for job in planned]
    for old in planned:
        existing = source.parent / old["name"]
        if request.get("resume_completed") and capture_job_complete(existing, old):
            reused.append(old)
            for field in existing.iterdir():
                if not field.is_dir():
                    continue
                target = output / old["name"] / field.name
                target.mkdir(parents=True, exist_ok=True)
                for frame in field.iterdir():
                    if frame.suffix.lower() not in (".png", ".exr"):
                        continue
                    try:
                        os.link(frame, target / frame.name)
                    except OSError:
                        shutil.copyfile(frame, target / frame.name)
            continue
        part = old.get("part")
        map_path = (prefix + "/" + part + ("/MAP_Energy" if old["pass"] == "energy" else "/MAP_Color")
                    if part else prefix + "/Reference/MAP_Reference")
        if not unreal.EditorAssetLibrary.does_asset_exist(map_path):
            raise FileNotFoundError(map_path)
        sequence = unreal.load_asset(old["sequence"])
        spec = {**base, "map": map_path, "depth_pass": old.get("depth", False),
                "surface_passes": old.get("surface_passes", False), "material_passes": old.get("material_passes", False),
                "mask_pass": old.get("pass") == "energy",
                "world_position_pass": old.get("world_position_pass", False)}
        configured = configure(queue, spec, old["name"], sequence, old["fps"], old["frames"], old["vectors"])
        jobs.append({**old, **configured})
    output.mkdir(parents=True, exist_ok=True)
    metadata.update(prepared_from=request["prepared_capture"], asset_root=prefix, request=request,
                    jobs=[*reused, *jobs], resumed_jobs=[job["name"] for job in reused])
    (output / "provenance.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    execute(request, queue, metadata)


def coat_buffer_material(folder):
    import unreal

    library = unreal.MaterialEditingLibrary
    material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "M_ClearCoatBuffer", folder, unreal.Material, unreal.MaterialFactoryNew())
    material.set_editor_property("material_domain", unreal.MaterialDomain.MD_POST_PROCESS)
    scene = library.create_material_expression(material, unreal.MaterialExpressionSceneTexture)
    scene.set_editor_property("scene_texture_id", unreal.SceneTextureId.PPI_BASE_COLOR)
    output = library.create_material_expression(material, unreal.MaterialExpressionCustom)
    output.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    argument = unreal.CustomInput()
    argument.set_editor_property("input_name", "SceneColor")
    output.set_editor_property("inputs", [argument])
    output.set_editor_property("code", """
        float2 uv = GetDefaultSceneTextureUV(Parameters, PPI_BaseColor);
        FGBufferData data = GetGBufferData(uv, false);
        return data.ShadingModelID == SHADINGMODELID_CLEAR_COAT ?
            float3(data.CustomData.xy, 0.0) : float3(0.0, 0.0, 0.0);
    """)
    if not library.connect_material_expressions(scene, "Color", output, "SceneColor"):
        raise RuntimeError("Unreal GBuffer 입력 연결 실패")
    if not library.connect_material_property(output, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR):
        raise RuntimeError("코팅 후처리 출력 연결 실패")
    library.recompile_material(material)
    unreal.EditorAssetLibrary.save_loaded_asset(material)
    return material.get_path_name()


def start_coat(request):
    import unreal
    from motion_vector_capture import configure

    source = (ROOT / request["prepared_capture"]).resolve()
    output = (ROOT / request["output"]).resolve()
    if (not source.is_relative_to(ROOT / "output") or output.exists() or
            not output.is_relative_to(ROOT / "output")):
        raise ValueError("완료한 기존 캡처와 새 코팅 출력 경로가 필요하다.")
    metadata = json.loads(source.read_text(encoding="utf-8"))
    if metadata.get("surface_mode") != "pbr" or not json.loads(
            (source.parent / "status.json").read_text(encoding="utf-8"))["success"]:
        raise ValueError("완료한 PBR 캡처가 필요하다.")
    prefix = metadata["request"]["asset_root"]
    planned = {job["part"]: (prefix, job) for job in metadata["jobs"] if job.get("pass") == "forward"}
    for part, reused in metadata.get("reused_outputs", {}).items():
        path = Path(reused).resolve()
        if part not in metadata["parts"] or not path.is_relative_to(ROOT / "output"):
            continue
        original = json.loads((path.parent / "provenance.json").read_text(encoding="utf-8"))
        for job in original["jobs"]:
            if job.get("part") == part and job.get("pass") == "forward":
                planned[part] = (original["request"]["asset_root"], job)
                break
    selected = request.get("parts", metadata["parts"])
    if not selected or set(selected) - planned.keys() or len(selected) != len(set(selected)):
        raise ValueError("준비된 코팅 출력 파츠를 지정한다.")
    queue = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem).get_queue()
    if queue.get_jobs():
        raise RuntimeError("기존 렌더 큐를 덮어쓰지 않는다.")
    folder = request["asset_root"]
    if not folder.startswith("/Game/MechLab/RenderUnits_") or unreal.EditorAssetLibrary.list_assets(folder, recursive=True):
        raise ValueError("코팅 패스용 새 에셋 경로가 필요하다.")
    material = coat_buffer_material(folder)
    jobs = []
    for part in selected:
        part_prefix, plan = planned[part]
        frame_count = min(plan["frames"], request.get("frame_limit", plan["frames"]))
        if frame_count < 1:
            raise ValueError("코팅 패스 표본 수는 양수다.")
        spec = {"map": part_prefix + "/" + part + "/MAP_Color", "output": request["output"],
                "size": metadata["size"], "pivot": metadata["pivot"], "actor_layers": [], "coat_pass": material}
        sequence = unreal.load_asset(plan["sequence"])
        job = configure(queue, spec, part, sequence, plan["fps"], frame_count, False)
        jobs.append({**job, "part": part, "depth": False})
    output.mkdir(parents=True)
    capture = {"prepared_capture": request["prepared_capture"], "parts": selected, "jobs": jobs,
               "size": metadata["size"], "source_sha256": metadata["source_sha256"],
               "frame_limit": request.get("frame_limit")}
    (output / "provenance.json").write_text(json.dumps(capture, indent=2), encoding="utf-8")
    execute(request, queue, capture)


def capture_job_complete(folder, job):
    required = {"FinalImage": ".png"}
    if job["vectors"]:
        required["FinalImageMotionVectors"] = ".exr"
    if job.get("depth"):
        required["FinalImageWorldDepth"] = ".exr"
    if job.get("surface_passes"):
        required.update(FinalImageBaseColor=".exr", FinalImageWorldNormal=".exr")
    if job.get("material_passes"):
        from motion_vector_capture import MATERIAL_BUFFER_PASSES
        required.update({"FinalImage" + field: ".exr" for field in MATERIAL_BUFFER_PASSES})
    if job.get("world_position_pass"):
        required["FinalImageWorldPosition"] = ".exr"
    if job.get("coat_pass"):
        required["FinalImageClearCoat"] = ".exr"
    for field, suffix in required.items():
        images = {image.stem for image in (folder / field).glob("*" + suffix) if image.stat().st_size > 0}
        if images != {f"{index:04d}" for index in range(job["frames"])}:
            return False
    return True


def execute(request, queue, metadata):
    import unreal
    global EXECUTOR
    output = ROOT / request["output"]
    jobs = metadata["jobs"]
    subsystem = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
    errors = []

    def failed(executor, pipeline, fatal, error_text):
        errors.append(str(error_text))

    def finished(executor, success):
        for job in jobs:
            if not capture_job_complete(output / job["name"], job):
                errors.append(f"출력 파일 누락: {job['name']}")
        status = {"success": bool(success) and not errors, "phase": "complete" if success and not errors else "failed",
                  "errors": errors, "jobs": len(jobs), "parts": len(metadata["parts"])}
        (output / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
        unreal.SystemLibrary.quit_editor()

    if not queue.get_jobs():
        finished(None, True)
        return
    EXECUTOR = unreal.MoviePipelinePIEExecutor()
    EXECUTOR.on_executor_errored_delegate.add_callable_unique(failed)
    EXECUTOR.on_executor_finished_delegate.add_callable_unique(finished)
    unreal.EditorPythonScripting.set_keep_python_script_alive(True)
    subsystem.render_queue_with_executor_instance(EXECUTOR)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(Path(__file__).parent))
    import unreal
    request = json.loads(Path(os.environ["FD_MOTION_REQUEST"]).read_text(encoding="utf-8-sig"))
    try:
        if request.get("capture_coat"):
            start_coat(request)
        elif request.get("prepared_capture"):
            start_prepared(request)
        else:
            start(request)
    except Exception:
        output = ROOT / request["output"]
        output.mkdir(parents=True, exist_ok=True)
        (output / "status.json").write_text(json.dumps({"success": False, "error": traceback.format_exc()}), encoding="utf-8")
        unreal.SystemLibrary.quit_editor()
