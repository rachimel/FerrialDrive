"""플레이어의 렌더 이미지와 독립된 시간·부착점 자료."""

from dataclasses import dataclass
from pathlib import Path

from ferrial_drive.assets.sprites import SpriteClip, SpriteFrame
from ferrial_drive.json_io import read_json
from .upper_lower import UpperLowerCatalog


@dataclass(frozen=True, slots=True)
class PlayerClipResource:
    clips: dict

    @classmethod
    def load(cls, rows):
        return cls({name: SpriteClip(row["fps"], tuple(SpriteFrame(tuple(frame["rect"]), tuple(frame["pivot"]),
                                                                 frame.get("duration_ms"))
                                                      for frame in row["frames"]))
                    for name, row in rows.items()})

    def lookup(self):
        return dict.fromkeys(self.clips, self)


class PlayerMeshData:
    def __init__(self, root):
        self.root = Path(root)
        data = read_json(self.root / "metadata.json")
        if data["version"] != 1:
            raise ValueError("지원하지 않는 플레이어 동작 메타데이터다.")
        self.projection = data["projection"]
        self.combat_motions = data["combat_motions"]
        self.movement = PlayerClipResource.load(data["movement"])
        self.attacks = PlayerClipResource.load(data["attacks"])
        self.poses = UpperLowerCatalog.load(self.path("attachments.json"))

    def path(self, name):
        return self.root / name

    def reuse_lower(self, motion, state):
        row = self.combat_motions.get(motion, {})
        return bool(row.get("reuse_lower") or (row.get("reuse_lower_while_moving") and state != "idle"))
