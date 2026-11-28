"""PBR 파츠 카탈로그와 방향별 프레임·코팅 메타데이터."""

from collections import OrderedDict
from math import isfinite
from pathlib import Path

from .atlas_json import read_atlas_json
from .part_metadata import pack_direction_metadata, pack_shadow_metadata
from .part_motion_atlas import MAX_PARTS
from .part_pbr import COAT_CHANNELS
from .texture_page_work import ResolvedTexturePage, texture_page_key


class PartMotionCatalog:
    def __init__(self, source, *, part_spaces=None, max_records=32, packed=False, metadata_archive=None,
                 resolve_pages=False):
        self.coat_folder = self.coat_members = None
        self.records = OrderedDict()
        self.max_records = max(2, max_records)
        self.source = Path(source).resolve()
        self.packed = packed
        self.metadata_archive = metadata_archive
        cached = metadata_archive.read(self.source) if metadata_archive else None
        self.data = read_atlas_json(self.source) if cached is None else cached
        if part_spaces:
            spaces = self.data.setdefault("part_spaces", {})
            for name, parts in part_spaces.items():
                spaces.setdefault(name, {}).update(parts)
        self.texture_scale = self.data.get("texture_scale") or 1 / (self.data.get("texture_divisor") or 1)
        layout = self.data.get("part_pages")
        self.paged = layout is not None
        self.resolve_pages = resolve_pages and not self.paged
        self.frame_crop = self.paged and layout.get("geometry_crop") == "frame"
        if self.paged and layout.get("version") != 1:
            raise ValueError("지원하지 않는 파츠 페이지 형식이다.")
        if self.data.get("type") != "part_motion_gpu" or self.data.get("version") != 1:
            raise ValueError("독립 파츠 GPU 카탈로그 v1이 필요하다.")
        self.part_count = len(self.data["parts"])
        if not 1 <= self.part_count <= MAX_PARTS:
            raise ValueError("지원 범위의 파츠 수가 필요하다.")
        self.surface = self.data.get("surface_encoding") == "world_normal_rgb_energy_a"
        self.pbr = self.data.get("material_channels") == ["Metallic", "Roughness", "Specular"]
        coat_index = self.data.get("coat_index")
        if coat_index:
            if not self.pbr:
                raise ValueError("코팅 데이터는 PBR 아틀라스에 연결해야 한다.")
            index_path = (self.source.parent / coat_index).resolve()
            if not index_path.is_relative_to(self.source.parent):
                raise ValueError("코팅 인덱스가 품질 폴더 밖에 있다.")
            coat_data = read_atlas_json(index_path)
            members = {path for row in self.data["motions"].values() for path in row.values()}
            if tuple(coat_data["channels"]) != COAT_CHANNELS or set(coat_data["members"]) != members:
                raise ValueError("코팅 인덱스의 프레임 범위 또는 채널이 PBR 아틀라스와 다르다.")
            self.coat_folder = index_path.parent
            self.coat_members = coat_data["members"]
        if self.surface and self.paged:
            raise ValueError("표면 시험본은 방향별 페이지를 사용한다.")
        if packed and cached is None:
            pack_shadow_metadata(self.data)

    def has_direction(self, motion, direction):
        return self.data["motions"][motion][direction] in self.records

    def read_direction(self, motion, direction):
        """방향 원본을 준비한다. 카탈로그의 LRU는 호출 스레드가 갱신한다."""
        relative = self.data["motions"][motion][direction]
        return self._read_direction(relative, self.source.parent / relative)

    def direction(self, motion, direction, *, prepared=None):
        relative = self.data["motions"][motion][direction]
        path = self.source.parent / relative
        if relative not in self.records:
            self.records[relative] = self._read_direction(relative, path) if prepared is None else prepared
            if len(self.records) > self.max_records:
                self.records.popitem(last=False)
        self.records.move_to_end(relative)
        data = self.records[relative]
        spaces = self.data.get("part_spaces", {}).get(motion, {})
        if spaces:
            clip = data["clip"]
            parts = {name: dict(spec, space=spaces[name]) if name in spaces else spec
                     for name, spec in clip["parts"].items()}
            data = dict(data, clip=dict(clip, parts=parts))
        return path, data

    def _read_direction(self, relative, path):
        coat_path = self.coat_folder / self.coat_members[relative] if self.coat_members else None
        if coat_path and not coat_path.resolve().is_relative_to(self.coat_folder):
            raise ValueError("코팅 프레임이 코팅 폴더 밖에 있다.")
        if self.metadata_archive is not None:
            cached = self.metadata_archive.read(path, coat=coat_path)
            if cached is not None:
                return self._prepare_page_paths(cached, path.parent)
        data = read_atlas_json(path)
        clip = data.get("clip", {})
        if (keys := clip.get("keyframe_seconds")) is not None:
            if (len(keys) < 2 or keys[0] != 0 or keys[-1] != clip["duration_seconds"]
                    or not all(isfinite(value) for value in keys)
                    or any(a >= b for a, b in zip(keys, keys[1:]))
                    or any(len(spec["frames"]) != len(keys) for spec in clip["parts"].values())):
                raise ValueError(f"파츠 키 포즈 시각 또는 프레임이 올바르지 않다: {path}")
        if coat_path:
            coat_path = coat_path.resolve()
            coat = read_atlas_json(coat_path)
            page = coat["page"]
            texture = (coat_path.parent / page["file"]).resolve()
            if not texture.is_relative_to(self.coat_folder):
                raise ValueError("코팅 페이지가 코팅 폴더 밖에 있다.")
            spec = dict(page, file=str(texture))
            if self.resolve_pages:
                spec = ResolvedTexturePage(spec, (texture, page["sha256"]))
            data["pages"]["coat"] = [spec]
            data["frames"]["coat"] = coat["frames"]
            for part, spec in data["clip"]["parts"].items():
                for frame, tile in zip(spec["frames"], coat["parts"][part], strict=True):
                    frame["coat"] = tile
        if self.packed:
            pack_direction_metadata(data)
        return self._prepare_page_paths(data, path.parent)

    def _prepare_page_paths(self, data, directory):
        if not self.resolve_pages:
            return data
        pages = {kind: [page if isinstance(page, ResolvedTexturePage)
                        else ResolvedTexturePage(page, texture_page_key(page, directory)) for page in group]
                 for kind, group in data["pages"].items()}
        return dict(data, pages=pages)
