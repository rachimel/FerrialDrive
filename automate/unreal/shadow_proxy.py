"""리그에 연결된 저폴리 그림자 비교 후보를 출력한다."""

from collections import defaultdict
from math import inf


def build_shadow_proxy(plan, trackers, *, anchor_bone=None):
    import unreal

    bounds = defaultdict(lambda: [[inf] * 3, [-inf] * 3])
    rest = {"Root": [0, 0, 0], **{bone["name"]: bone["position_cm"] for bone in plan["bones"]}}
    for part in plan["parts"]:
        mesh = unreal.load_asset(part["asset"])
        box = mesh.get_bounding_box()
        lower, upper = bounds[part["bone"]]
        origin = rest[part["bone"]]
        for axis, component in enumerate(("x", "y", "z")):
            lower[axis] = min(lower[axis], getattr(box.min, component) - origin[axis])
            upper[axis] = max(upper[axis], getattr(box.max, component) - origin[axis])
    bones = sorted(bounds)
    clips = {}
    for name, track in trackers.items():
        clips[name] = {"hz": track["sample_hz"], "poses": [
            [row["extra_bones"][bone]["position_cm"] + row["extra_bones"][bone]["rotation_xyzw"] for bone in bones]
            for row in track["samples"]]}
    anchor = anchor_bone or ("waist" if "waist" in bounds else "Root" if "Root" in bounds else bones[0])
    if anchor not in bounds:
        raise ValueError("그림자 기준 본에 연결된 파츠가 필요하다: " + anchor)
    return {"space": "Unreal world cm", "bones": bones, "bounds": [bounds[bone] for bone in bones],
            "anchor_bone": anchor, "clips": clips}
