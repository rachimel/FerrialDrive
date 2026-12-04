"""Combat Test v1.5 · 소형·중형·인간형 교전
기존 이동·검·기관단총·록온·HUD에 소형 22기·중형 6기·인간형 2기의 전투를 연결한다.
WASD 이동, Shift 대시, Space 부스트, 좌클릭 공격, E/F 무기/로드아웃, V 필살기, F5 재시작.
F11 제압 연습, C Break Assault.
하드웨어 벤치마크를 선택하면 상세 함수·메모리 보고서를 저장한다. 추가 옵션 --no-instrumentation은 계측을 끈다.
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_SUPPORTS_HARDWARE_BENCHMARK = True
UNIT_TEST_PRESETS = (
    {"id": "standard", "label": "기본 교전 · 30기", "args": []},
    {"id": "combat_180", "label": "180기 · HP 10만",
     "args": ["--enemy-count", "180", "--player-hp", "100000"]},
    {"id": "combat_500", "label": "500기 · HP 10만",
     "args": ["--enemy-count", "500", "--player-hp", "100000"]},
    {"id": "crowd_1000", "label": "1,000기 · 24m · HP 10만",
     "args": ["--enemy-count", "1000", "--enemy-spacing-m", "24", "--player-hp", "100000"]},
)


def launch_hardware_benchmark():
    from hardware_profile_benchmark import main as benchmark_main

    options = list(sys.argv[1:])
    options.remove("--hardware-benchmark")
    count_index = options.index("--enemy-count") + 1 if "--enemy-count" in options else None
    enemy_count = options[count_index] if count_index is not None and count_index < len(options) else None
    defaults = ["--scenario", "combat"]
    if "--no-instrumentation" in options:
        # 상세 함수·메모리 계측을 끈다. CPU·GPU를 나눠 보도록 프레임당 GPU 질의 하나는 유지한다.
        options = [option for option in options if option != "--no-instrumentation"]
        if {"--detail", "--memory-paths"} & set(options):
            raise SystemExit("--no-instrumentation은 --detail·--memory-paths와 함께 사용할 수 없다.")
    else:
        defaults.extend(("--detail", "--memory-paths"))
    if enemy_count == "180":
        if "--quality" not in options:
            defaults.extend(("--quality", "medium"))
        if "--upscale-aa" not in options:
            defaults.extend(("--upscale-aa", "off"))
    elif enemy_count == "1000":
        defaults.append("--no-resource-limits")
        if "--gpu-profile" not in options:
            defaults.extend(("--gpu-profile", "none"))
    sys.argv = [str(ROOT / "tests/hardware_profile_benchmark.py"), *defaults, *options]
    return benchmark_main()


def main():
    sys.path.insert(0, str(ROOT))
    if "--hardware-benchmark" in sys.argv[1:]:
        return launch_hardware_benchmark()
    from ferrial_drive.combat.encounter_application import EncounterApplication
    from ferrial_drive.combat.movement_launcher import launch_movement_test
    from ferrial_drive.diagnostics.live_system_status import LiveSystemStatus
    from game.practice_hud import PLAYER_HUD_PRESET, PracticeHud

    class CombatTestApplication(EncounterApplication):
        hud_type = PracticeHud

        def __init__(self, *args, **options):
            super().__init__(*args, **options)
            # 본편과 같은 플레이어·무장 구성을 쓴다.
            self.config["hud"]["preset"] = str(PLAYER_HUD_PRESET)

        def handle_event(self, event):
            menu = self.hud.graphics_settings if self.hud else None
            # 설정 화면의 펼친 목록은 ESC로 목록만 닫는다.
            if menu is not None and menu.opened and menu.handle_widgets(event, self.pico):
                return
            super().handle_event(event)

        def enter(self):
            self.system_status = None
            super().enter()
            self.system_status = LiveSystemStatus(self.pico, "Ferrial Drive | Combat Test v1.5")

        def draw_scene(self, *, preview_due=False):
            scene = super().draw_scene(preview_due=preview_due)
            if self.system_status is not None:
                self.system_status.draw(self.renderer, self.window_size)
            return scene

        def after_present(self):
            super().after_present()
            if self.system_status is not None:
                self.system_status.after_present()

        def exit(self):
            try:
                super().exit()
            finally:
                if self.system_status is not None:
                    self.system_status.close()

    return launch_movement_test(description=__doc__, application_type=CombatTestApplication,
                         encounter_path=ROOT / "samples/combat_test_v1_5/encounter.json",
                         window_title="Ferrial Drive | Combat Test v1.5")


if __name__ == "__main__":
    raise SystemExit(main())
