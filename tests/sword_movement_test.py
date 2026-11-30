"""이동·UI 훈련장
1km 훈련장에서 검 콤보·총 사격/조준·무기 전환과 레벨/Overdrive 발광을 확인한다.
WASD 약출력 대시, Shift 강출력, Space 부스트, 좌클릭 공격, 우클릭 조준, E/F 무기/로드아웃, V 필살기.
F11 제압 연습, C Break Assault.
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_PRESETS = (
    {"id": "standard", "label": "기본 훈련장", "args": []},
    {"id": "break_assault_shotgun", "label": "Break Assault · 샷건 시작", "args": ["--break-assault-shotgun"]},
    {"id": "mesh_lod_256", "label": "저폴리 플레이어 · 256²",
     "args": ["--mesh-catalog", "data/runtime/player_mesh/lod_r02_256/catalog.json", "--mesh-texture-size", "256"]},
    {"id": "balance", "label": "밸런스 CSV", "args": ["--balance-csv"]},
    {"id": "tutorial_map", "label": "튜토리얼 맵 걷기 · 실제 기체", "args": ["--tutorial-map"]},
)


def main():
    sys.path.insert(0, str(ROOT))
    from ferrial_drive.combat.movement_launcher import launch_movement_test

    launch_movement_test(description=__doc__)


if __name__ == "__main__":
    main()
