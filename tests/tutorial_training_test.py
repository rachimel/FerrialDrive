"""튜토리얼 플레이
본편의 SCENE 04 맵 훈련(이동·대시, 사격, 근접·방어)과 종합 평가를 타이틀·앞선 ADV 없이 바로 플레이한다.
종합 평가를 마치거나 메뉴로 나가면 종료한다. 체크포인트 저장은 임시 폴더를 쓰며 실제 캠페인 저장은 바꾸지 않는다.
하드웨어 벤치마크를 선택하면 상세 함수·메모리 보고서를 저장한다. 추가 옵션 --no-instrumentation은 계측을 끈다.
"""

from argparse import ArgumentParser
from functools import partial
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_SUPPORTS_HARDWARE_BENCHMARK = True
UNIT_TEST_PRESETS = (
    {"id": "full", "label": "처음부터", "args": []},
    {"id": "training_02", "label": "TRAINING 02부터", "args": ["--checkpoint", "training_02"]},
    {"id": "training_03", "label": "TRAINING 03부터", "args": ["--checkpoint", "training_03"]},
    {"id": "evaluation", "label": "종합 평가부터", "args": ["--checkpoint", "evaluation"]},
)
TRAINING_SCENE_ID = "scene_04"
CHECKPOINTS = ("training_01", "training_02", "training_03", "evaluation")


def checkpoint_position(beats, checkpoint):
    """체크포인트 항목의 맵 훈련 위치. 지정하지 않으면 처음이다."""
    if checkpoint is None:
        return 0
    return next(index for index, beat in enumerate(beats) if beat.checkpoint == checkpoint)


def tutorial_application(checkpoint=None, **options):
    """본편 실행부를 맵 훈련에서 시작하고 훈련 밖으로 나갈 때 종료하게 만든다."""
    from game.application import GameApplication

    class TutorialApplication(GameApplication):
        completed = False

        def create_loading_screen(self, pico, settings):
            return None  # 타이틀 스플래시는 건너뛴다. 교전 로딩 화면은 본편 그대로 나온다.

        def enter(self):
            super().enter()
            if not self.running:
                return
            route = self.campaign.routes[TRAINING_SCENE_ID]
            beats = route.scene.script(self.game_settings.language)
            self._start_training(route, start=checkpoint_position(beats, checkpoint))

        def _enter_adv(self, scene_id, *, intro=False):
            # 종합 평가가 끝나면 본편은 결과 ADV로 넘어간다. 여기서는 종료한다.
            self.completed = True
            print("튜토리얼 완료")
            self.running = False

        def _return_to_title(self):
            self.running = False

    return TutorialApplication(**options)


def launch_hardware_benchmark(options):
    """같은 훈련을 벤치마크 엔진의 training 장면으로 실행한다."""
    import hardware_profile_benchmark as benchmark

    options = [option for option in options if option != "--hardware-benchmark"]
    options, instrumentation = benchmark.split_instrumentation(options)
    sys.argv = [str(ROOT / "tests/hardware_profile_benchmark.py"), "--scenario", "training", *instrumentation, *options]
    return benchmark.main()


def main(argv=None):
    options = sys.argv[1:] if argv is None else list(argv)
    if "--hardware-benchmark" in options:
        return launch_hardware_benchmark(options)
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--checkpoint", choices=CHECKPOINTS, help="시작할 훈련 단계(evaluation은 종합 평가). 생략하면 처음부터다.")
    parser.add_argument("--demo", action="store_true", help="제작 에셋 없이 기본 도형으로 실행한다.")
    parser.add_argument("--mute", action="store_true", help="효과음을 끈다.")
    parser.add_argument("--frames", type=int, help="지정한 프레임 수를 표시한 후 종료한다.")
    args = parser.parse_args(argv)
    if args.frames is not None and args.frames < 1:
        parser.error("--frames는 양수 정수여야 한다.")

    sys.path.insert(0, str(ROOT))
    from ferrial_drive.rendering.canvas import default_game_render_driver
    from ferrial_drive.runtime import run_application
    from game.application import GameRenderSession

    with TemporaryDirectory(prefix="fdrive_tutorial_") as save_dir:
        create = partial(tutorial_application, args.checkpoint, demo=args.demo, mute=args.mute,
                         adv_save_dir=Path(save_dir),
                         render_session=GameRenderSession(default_game_render_driver()))
        run_application(create, title="Ferrial Drive - 튜토리얼", frame_limit=args.frames)


if __name__ == "__main__":
    raise SystemExit(main())
