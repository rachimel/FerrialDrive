"""Overdrive 총탄 폭발 플립북의 배치 규약. 생성 도구와 렌더러가 함께 쓴다."""

from pathlib import Path


BLAST_ATLAS_DIRECTORY = Path(__file__).resolve().parents[2] / "data/runtime/images/vfx/overdrive_blast_v1"
BLAST_ATLAS_NAME = "overdrive_blast"
# 가로가 시간 순서의 프레임, 세로가 모양 변형이다. 폭발 원점은 셀 중앙이다.
CELL_PIXELS = 256
FRAME_COUNT = 12
VARIANT_COUNT = 3
