"""교전 로딩화면
중앙선 입장, 렌더 스레드의 로딩 중 화면, 격자 셀 퇴장을 가짜 로딩과 가짜 교전 화면으로 재생한다.
R로 다시 재생하고 Esc로 닫는다. 로딩 중 F10은 로딩 취소다.
"""

import argparse
import json
from pathlib import Path
import sys
from time import perf_counter, sleep

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_PRESETS = [
    {"id": "normal", "label": "3.5초 로딩", "args": []},
    {"id": "short", "label": "즉시 끝나는 로딩", "args": ["--seconds", "0.2"]},
    {"id": "long", "label": "14초 로딩(팁 교체)", "args": ["--seconds", "14"]},
]
sys.path.insert(0, str(ROOT))

from game.boot_loading import BootLoading, capture_screen
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.runtime import poll_events
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.loading import LoadingCancelled
from ferrial_drive.ui.pico_renderer import PicoRenderer

FONT = ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"
WINDOW_SIZE = (960, 540)
# [시간 비율, 진행률, 단계 이름]. 본편 로딩처럼 구간 사이에서 메인 스레드가 막힌다.
STAGES = ((0, 0, "교전 준비"), (.04, .03, "화면 준비"), (.1, .10, "총탄·총구 화염 준비"),
          (.34, .41, "총탄·총구 화염 준비"), (.7, .87, "효과 준비"), (.8, .93, "훈련장 준비"),
          (.9, .95, "플레이어 메시 준비"), (1, .98, "효과음 준비"))
# 검증용으로 남기는 프레임: (구간, 구간 안의 초)
CAPTURE_POINTS = (("enter", .2), ("enter", .6), ("load", .6), ("exit", .3), ("exit", .55), ("exit", .85))


def fake_screen(renderer, title, color):
    def draw():
        width, height = WINDOW_SIZE
        renderer.clear(color)
        for column in range(0, width, 60):
            renderer.rect(Rect(column, 0, 1, height), "#FFFFFF", .08)
        for row in range(0, height, 60):
            renderer.rect(Rect(0, row, width, 1), "#FFFFFF", .08)
        renderer.rect(Rect(width / 2 - 40, height / 2 - 40, 80, 80), "#E2A24A", .8)
        renderer.text(title, width / 2, height / 2 + 62, "body", "#FFFFFF", align="center")

    return draw


def fake_loading(loading, seconds, heavy):
    """단계 사이를 잠으로 채우고, 한 단계는 GIL을 쥐는 JSON 해석으로 끊김을 만든다."""
    started = perf_counter()
    for ratio, progress, label in STAGES:
        rest = started + seconds * ratio - perf_counter()
        if rest > 0:
            sleep(rest)
        loading.show(progress, label)
        if label == "효과 준비":
            json.loads(heavy)


def capture_probe():
    waiting = list(CAPTURE_POINTS)

    def probe(phase, seconds):
        if waiting and phase == waiting[0][0] and seconds >= waiting[0][1]:
            phase, at = waiting.pop(0)
            return f"{phase}_{int(at * 100):03d}"

    return probe


def play(canvas, seconds, capture_directory=None):
    pico = canvas.pico
    renderer = PicoRenderer({"body": FONT}, {"body": 20})
    try:
        previous = capture_screen(pico, fake_screen(renderer, "이전 화면", "#1C2A38"))
        battle = fake_screen(renderer, "교전 화면 · R 다시 재생 · Esc 닫기", "#27332D")
        loading = BootLoading(pico, previous=previous, probe=capture_probe() if capture_directory else None)
        began = perf_counter()
        try:
            fake_loading(loading, seconds, "[" + "[1.5, 2, \"x\"]," * 60000 + "0]")
            loading.finish(battle)
        finally:
            loading.close()
        elapsed = perf_counter() - began
        stamps = [stamp for stamp, _ in loading.frame_stamps]
        gaps = sorted(b - a for a, b in zip(stamps, stamps[1:]))
        print(f"로딩화면 {elapsed:.2f}초, 프레임 {len(stamps)}, 최대 간격 "
              f"{(gaps[-1] if gaps else 0) * 1000:.0f}ms, GL 오류 {loading.gl_errors}, "
              f"스레드 오류 {loading.failure}, 본편 GL 오류 {pico.fdrive_native_gl.GetError()}")
        if capture_directory:
            from PIL import Image

            capture_directory.mkdir(parents=True, exist_ok=True)
            for name, (width, height, data) in loading.captures.items():
                Image.frombytes("RGBA", (width, height), data).convert("RGB").save(capture_directory / f"{name}.png")
        return battle, renderer
    except BaseException:
        renderer.close()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=3.5, help="가짜 로딩 시간(초)")
    parser.add_argument("--capture", type=Path, help="구간별 프레임을 저장할 폴더")
    parser.add_argument("--once", action="store_true", help="한 번 재생하고 닫는다.")
    args = parser.parse_args()
    with PicoCanvas(*WINDOW_SIZE, "Ferrial Drive · 교전 로딩화면", driver="native_gl") as canvas:
        pico, renderer = canvas.pico, None
        try:
            replay = True
            while True:
                if replay:
                    if renderer is not None:
                        renderer.close()
                        renderer = None
                    battle, renderer = play(canvas, args.seconds, args.capture)
                    replay = False
                    if args.once:
                        return
                for event in poll_events(pico):
                    if event.type == pico.SDL_QUIT or (event.type == pico.SDL_KEYDOWN
                                                       and event.key == pico.SDLK_ESCAPE):
                        return
                    if event.type == pico.SDL_KEYDOWN and event.key == pico.SDLK_r:
                        replay = True
                if not replay:
                    battle()
                    canvas.present()
                    sleep(1 / 60)
        except LoadingCancelled:
            print("로딩 취소")
        finally:
            if renderer is not None:
                renderer.close()


if __name__ == "__main__":
    main()
