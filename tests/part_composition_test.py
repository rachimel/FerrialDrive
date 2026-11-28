"""저폴리 플레이어 메시 비교
이동·전투 훈련장에서 14,719 삼각형 후보의 무장 부착·가동과 그림자를 확인한다.
F12는 연속 조준과 8방향 표시를 전환한다.
"""

from pathlib import Path
import sys

UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_PRESETS = (
    {"id": "mesh_lod_256", "label": "저폴리 14,719개 · 256²",
     "args": ["--mesh-catalog", "data/runtime/player_mesh/lod_r02_256/catalog.json", "--mesh-texture-size", "256"]},
    {"id": "mesh_lod_512", "label": "저폴리 14,719개 · 512²",
     "args": ["--mesh-texture-size", "512"]},
    {"id": "mesh_full_256", "label": "원본 79,849개 · 256²",
     "args": ["--mesh-catalog", "data/runtime/player_mesh/r01/catalog.json", "--mesh-texture-size", "256"]},
)


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from ferrial_drive.combat.movement_launcher import launch_movement_test
    from ferrial_drive.settings import GameSettings, GameSettingsStore
    settings = root / "automate/workspace/player_mesh_comparison/settings.json"
    if not settings.exists():
        GameSettingsStore(settings).save(GameSettings(texture_quality="high"))
    catalog = root / "data/runtime/player_mesh/lod_r02/catalog.json"
    launch_movement_test(description=__doc__, window_title="Ferrial Drive | 저폴리 플레이어 메시",
                         mesh_catalog=catalog,
                         settings_file=settings)


if __name__ == "__main__":
    main()
