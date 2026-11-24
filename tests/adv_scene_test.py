"""독립 ADV · SCENE 00
한국어·영어 프롤로그 재생과 저장, 스킵, 자동 진행, Backlog를 확인한다.
"""

from argparse import ArgumentParser
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ferrial_drive.runtime import run_application
from ferrial_drive.ui.adv_application import AdvApplication as AdvSceneTest, LANGUAGES


UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_PRESETS = (
    {"id": "ko", "label": "한국어", "args": ["--language", "ko"]},
    {"id": "en", "label": "English", "args": ["--language", "en"]},
)

def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=LANGUAGES, help="언어 선택 화면을 건너뛴다.")
    parser.add_argument("--mute", action="store_true", help="대사 비프를 끈다.")
    parser.add_argument("--frames", type=int, help="지정한 프레임을 그린 후 종료한다.")
    args = parser.parse_args()
    if args.frames is not None and args.frames < 1:
        parser.error("--frames는 양수 정수여야 한다.")
    run_application(lambda: AdvSceneTest(args.language, mute=args.mute), title="Ferrial Drive · ADV",
                    frame_limit=args.frames)


if __name__ == "__main__":
    main()
