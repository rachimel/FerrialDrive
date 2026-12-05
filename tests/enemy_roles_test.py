"""Enemy Roles Test · 소형 4역할 무리
소형 돌격·원거리·가디언·버퍼 30기(편성 60/20/10/10)와 교전한다. 가디언 막(흰 링)·버퍼 강화(붉은 링)와
역할 표식은 임시 바닥 표시로 그린다. 수치는 combat_balance.csv의 enemy.*·enemy_role.* 행을 따른다.
WASD 이동, Shift 대시, Space 부스트, 좌클릭 공격, E/F 무기/로드아웃, V 필살기, F5 재시작.
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_PRESETS = (
    {"id": "standard", "label": "기본 편성 · 30기", "args": []},
    {"id": "no_marks", "label": "링만 표시 · 30기", "args": ["--no-role-marks"]},
)


def main():
    sys.path.insert(0, str(ROOT))
    show_marks = "--no-role-marks" not in sys.argv[1:]
    sys.argv = [argument for argument in sys.argv if argument != "--no-role-marks"]
    from ferrial_drive.combat.encounter_application import EncounterApplication
    from ferrial_drive.combat.enemy_role_view import EnemyRoleOverlay
    from ferrial_drive.combat.movement_launcher import launch_movement_test
    from game.practice_hud import PLAYER_HUD_PRESET, PracticeHud

    class EnemyRolesTestApplication(EncounterApplication):
        hud_type = PracticeHud

        def __init__(self, *args, **options):
            super().__init__(*args, **options)
            # 본편과 같은 플레이어·무장 구성을 쓴다.
            self.config["hud"]["preset"] = str(PLAYER_HUD_PRESET)

        def enter(self):
            super().enter()
            self.encounter_view.role_overlay = EnemyRoleOverlay(show_marks=show_marks)

    return launch_movement_test(description=__doc__, application_type=EnemyRolesTestApplication,
                                encounter_path=ROOT / "samples/enemy_roles/encounter.json",
                                window_title="Ferrial Drive | Enemy Roles Test")


if __name__ == "__main__":
    raise SystemExit(main())
