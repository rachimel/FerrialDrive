"""파일로 정의한 ADV 순서와 전투 분기를 읽는다."""

import json
from dataclasses import dataclass
from pathlib import Path
import re

from .adv_scene import AdvScene


@dataclass(frozen=True)
class AdvRoute:
    scene: AdvScene
    next_scene: str | None = None
    encounter: str | None = None
    on_defeat: str | None = None
    # "map_training"이면 ADV 대신 튜토리얼 맵에서 씬을 플레이한다.
    stage: str | None = None
    # 맵 훈련에서 교관 반응(재촉·오조작·불합격) 설정 파일. 없으면 반응하지 않는다.
    reactions: Path | None = None


class AdvCampaign:
    def __init__(self, path):
        path = Path(path).resolve()
        root = path.parent
        document = json.loads(path.read_text(encoding="utf-8"))
        self.start = document["start"]
        self.routes = {}
        for entry in document["scenes"]:
            file = (root / entry["source"]).resolve()
            if not file.is_relative_to(root):
                raise ValueError("ADV 스크립트 경로가 목록 폴더 밖이다.")
            scene = AdvScene.load(file)
            if not re.fullmatch(r"[a-z0-9_]+", scene.scene_id) or scene.scene_id in self.routes:
                raise ValueError(f"ADV 씬 ID 오류: {scene.scene_id}")
            if set(scene.scripts) != {"ko", "en"} or type(scene.revision) is not int or scene.revision < 1:
                raise ValueError(f"ADV 씬 언어 또는 판본 오류: {scene.scene_id}")
            reactions = None
            if entry.get("reactions"):
                reactions = (root / entry["reactions"]).resolve()
                if not reactions.is_relative_to(root) or not reactions.is_file() or not entry.get("stage"):
                    raise ValueError(f"ADV 반응 설정 경로 오류: {scene.scene_id}")
            self.routes[scene.scene_id] = AdvRoute(scene, entry.get("next"), entry.get("encounter"),
                                                    entry.get("on_defeat"), entry.get("stage"), reactions)
        if self.start not in self.routes:
            raise ValueError("ADV 시작 씬이 없다.")
        for route in self.routes.values():
            if any(target is not None and target not in self.routes for target in (route.next_scene, route.on_defeat)):
                raise ValueError(f"ADV 연결 대상이 없다: {route.scene.scene_id}")
            if route.encounter not in (None, "training") or (route.encounter and not route.next_scene):
                raise ValueError(f"ADV 전투 연결 오류: {route.scene.scene_id}")
            if route.stage not in (None, "map_training") or (route.stage and route.encounter):
                raise ValueError(f"ADV 맵 훈련 연결 오류: {route.scene.scene_id}")
            if route.on_defeat and not (route.encounter or route.stage):
                raise ValueError(f"ADV 패배 연결에 전투가 없다: {route.scene.scene_id}")

    @property
    def scenes(self):
        return {key: route.scene for key, route in self.routes.items()}
