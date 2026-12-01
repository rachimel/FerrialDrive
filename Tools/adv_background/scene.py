"""scene.json을 읽고 패스 함수에 넘기는 실행 문맥을 만든다."""
import importlib.util
import json
from pathlib import Path

from .camera import Camera
from .canvas import Canvas, LineStyle
from .layers import LayerStack, Workers
from .seeds import element_rng

REQUIRED = ("scene_id", "version", "camera", "passes")


def load_scene(path):
    """scene.json을 읽어 필수 항목을 검사한 dict. 상대 경로는 scene.json 폴더 기준이다."""
    path = Path(path).resolve()
    config = json.loads(path.read_text(encoding="utf-8"))
    missing = [key for key in REQUIRED if key not in config]
    if missing:
        raise ValueError(f"{path.name}에 필수 항목이 없다: {', '.join(missing)}")
    ids = [step["id"] for step in config["passes"]]
    if len(ids) != len(set(ids)):
        raise ValueError(f"패스 id가 중복된다: {ids}")
    config["_root"] = path.parent
    return config


class SceneContext:
    """패스 함수가 받는 유일한 인자. 전역 상태 대신 이 객체로 카메라·레이어·난수를 쓴다.

    shared는 패스 사이에 넘길 계산 결과(소유자 지도 등)를 담는 dict다.
    """

    def __init__(self, config, output_width=None, threads=None):
        self.config = config
        self.scene_id = config["scene_id"]
        self.root = config["_root"]
        self.data = config.get("data", {})
        self.camera = Camera.from_config(config["camera"], output_width)
        self.style = LineStyle.from_config(config.get("line"))
        self.workers = Workers(threads if threads is not None else config.get("threads"))
        self.stack = LayerStack(self.camera.width, self.camera.height, self.workers)
        self.shared = {}

    @property
    def layers(self):
        return self.stack.layers

    def canvas(self):
        return Canvas(self.camera, self.style)

    def add(self, group, name, image, blend="normal", visible=True, obj=None):
        self.stack.add(group, name, image, blend, visible, obj)

    def tint(self, color, alpha):
        return self.stack.tint(color, alpha)

    def rng(self, element_id, salt=0):
        """요소 ID별 독립 난수. 패스 안에서 요소마다 따로 받는다."""
        return element_rng(self.scene_id, element_id, salt)


def load_pass_functions(config):
    """passes 목록의 (id, 함수)를 import로 불러온다. 같은 모듈 파일은 한 번만 불러온다."""
    modules, steps = {}, []
    for step in config["passes"]:
        module_path = (config["_root"] / step["module"]).resolve()
        if module_path not in modules:
            spec = importlib.util.spec_from_file_location(f"adv_pass_{len(modules)}_{module_path.stem}", module_path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            modules[module_path] = module
        function = getattr(modules[module_path], step["function"], None)
        if not callable(function):
            raise ValueError(f"패스 {step['id']}: {module_path.name}에 함수 {step['function']}가 없다")
        steps.append((step["id"], function))
    return steps
