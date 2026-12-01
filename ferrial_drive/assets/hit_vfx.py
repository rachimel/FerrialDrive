"""총 피격 화염·먼지 플립북의 배치 규약. 생성 도구와 렌더러가 함께 쓴다."""

from pathlib import Path


HIT_ATLAS_DIRECTORY = Path(__file__).resolve().parents[2] / "data/runtime/images/vfx/gun_hit_v1"
# 아틀라스 한 장은 가로가 시간 순서의 프레임, 세로가 모양 변형이다.
CELL_PIXELS = 192
FRAME_COUNT = 8
VARIANT_COUNT = 3
# 셀 안의 분출 원점. 화염과 평타 먼지는 +U 방향으로 뿜고, 강타 먼지는 셀 중앙이 원점이다.
JET_ORIGIN_U = .2
HIT_ATLAS_NAMES = ("hit_fire", "hit_smoke", "hit_dust_jet")
