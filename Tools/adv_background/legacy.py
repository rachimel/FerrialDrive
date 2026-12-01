"""SCENE 00 v33 빌더(exec 연쇄 전역 이름)를 코어 위에서 돌리는 호환 계층.

새 씬은 이 모듈을 쓰지 않는다. SCENE 00 빌더의 정의부를 갈아끼워 코어가 같은 결과를 내는지
검증하고, 그 빌더를 계속 다시 만들 수 있게 하는 용도다.
"""
import json
import math
from pathlib import Path

from .camera import Camera
from .canvas import Canvas as CoreCanvas, LineStyle, quad, rgba
from .layers import LayerStack, Workers


def legacy_namespace(scene_path, output_width=None, threads=None):
    """build_layers.py가 기대하는 전역 이름 dict. 값은 scene.json의 camera·line에서 계산한다."""
    config = json.loads(Path(scene_path).read_text(encoding="utf-8"))
    cam_cfg = config["camera"]
    camera = Camera.from_config(cam_cfg, output_width)
    style = LineStyle.from_config(config.get("line"))
    workers = Workers(threads if threads is not None else config.get("threads"))
    stack = LayerStack(camera.width, camera.height, workers)
    zoom = cam_cfg["zoom"]

    class Canvas(CoreCanvas):
        """인자 없이 만드는 기존 방식. 하위 클래스(VanCanvas 등)도 그대로 동작한다."""

        def __init__(self):
            super().__init__(camera, style)

    def depth_width(z):
        return style.depth_width(z)

    return {
        "CAMERA": camera, "LINE_STYLE": style, "WORKERS": workers, "STACK": stack,
        "W0": camera.base_width, "H0": camera.base_height, "S": camera.supersample,
        "OUT_W": camera.width, "RS": camera.rs, "W": camera.width, "H": camera.height,
        "GB": camera.blur, "ODD": camera.odd,
        "BASE_F": float(cam_cfg["focal_px"]), "BASE_CX": float(cam_cfg["center_px"][0]),
        "BASE_HY": float(cam_cfg["center_px"][1]), "EYE": camera.eye, "T": camera.yaw,
        "K": float(zoom["k"]), "PIVOT": tuple(zoom["pivot"]), "TARGET": tuple(zoom["target"]),
        "F0": float(cam_cfg["focal_px"]) * float(zoom["k"]), "F": camera.focal,
        "CX": camera.cx, "HY": camera.hy, "VP1": camera.vanishing_point(), "NEAR": camera.near,
        "INK": style.ink,
        "cam": camera.cam, "P": camera.project, "clip_near": camera.clip_near, "depth_width": depth_width,
        "THREADS": workers.threads, "POOL": workers.pool, "parallel": workers.map,
        "done_all": stack.done_all, "Canvas": Canvas, "layers": stack.layers, "add": stack.add,
        "alpha_box": stack.alpha_box, "blend_stack": stack.blend_stack, "rgba": rgba, "quad": quad,
        "math": math,
    }
