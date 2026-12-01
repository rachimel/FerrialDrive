"""이동·전투 독립 테스트의 공통 실행 옵션. import만으로 창을 열지 않는다."""

import argparse
from functools import partial
from pathlib import Path


def launch_movement_test(*, description, application_type=None, encounter_path=None, window_title=None, mesh_catalog=None,
                         settings_file=None):
    from csv import Error as CsvError
    from ferrial_drive.combat.balance_csv import (DEFAULT_BALANCE_CSV, load_combat_balance_csv,
                                                  load_default_balance)
    from ferrial_drive.combat.movement_application import MovementApplication
    from ferrial_drive.rendering.canvas import default_game_render_driver
    from ferrial_drive.runtime import run_application

    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--config", type=Path, default=root / "samples/sword_movement/movement_config.json")
    balance = parser.add_mutually_exclusive_group()
    balance.add_argument("--balance-csv", type=Path, nargs="?", const=DEFAULT_BALANCE_CSV,
                         help="시작 시 전투 수치를 덮어쓸 CSV. 생략하면 combat_balance.csv가 있을 때 읽는다.")
    balance.add_argument("--no-balance-csv", action="store_true",
                         help="CSV를 읽지 않고 설정 JSON의 전투 수치를 쓴다.")
    parser.add_argument("--ultimate-save", type=Path, help="로드아웃별 필살기 성장 저장 파일")
    parser.add_argument("--demo", action="store_true", help="게임 에셋 없는 기본 도형 시연")
    if application_type is None and encounter_path is None:
        parser.add_argument("--break-assault-shotgun", action="store_true", help="아킴보 샷건을 든 상태로 훈련 시작")
        parser.add_argument("--tutorial-map", action="store_true",
                            help="적 없이 튜토리얼 맵을 걷는다. 6~0 키로 게이트 1~5를 여닫는다.")
        parser.add_argument("--training-encounter", type=Path, default=root / "game/training_encounter.json",
                            help="훈련장 적 종류·출현·전투 수치 JSON")
    if encounter_path is not None:
        parser.add_argument("--encounter", type=Path, default=encounter_path, help="적 종류·출현·전투 수치 JSON")
        parser.add_argument("--enemy-count", type=int, help="기본 출현 배치를 대체할 적 수")
        parser.add_argument("--enemy-spacing-m", type=float, default=12, help="부하 시험 대형의 기체 중심 간격(m)")
        parser.add_argument("--player-hp", type=int, help="교전 시작·재시작 때의 플레이어 최대 HP")
    parser.add_argument("--mute", action="store_true", help="효과음 없이 실행")
    parser.add_argument("--frames", type=int)
    parser.add_argument("--render-driver", choices=("opengl", "native_gl"), default=default_game_render_driver())
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--capture-frame", type=int, default=1)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--script", type=Path, help="60Hz 사전 지정 입력 JSON")
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--hang-log", type=Path, nargs="?", const=Path(),
                        help="응답 지연 구간과 스택을 기록한다. 경로를 생략하면 새 진단 파일에 쓴다.")
    parser.add_argument("--settings-file", type=Path, default=settings_file, help="게임 사용자 설정 저장 경로")
    parser.add_argument("--theme-file", type=Path, help="외부 편집기와 공유할 HUD 테마 파일")
    parser.add_argument("--preview-frame", type=Path, help="외부 도구의 축소 미리보기 출력")
    parser.add_argument("--preview-control", type=Path, help="외부 도구의 시연 상태 요청")
    parser.add_argument("--preview-hidden", action="store_true", help="별도 창 대신 외부 도구에 화면 전달")
    parser.add_argument("--stream-frame", type=Path, help="발표 페이지용 실시간 화면 JPEG 출력")
    parser.add_argument("--stream-control", type=Path, help="발표 페이지의 키·마우스 입력 JSON")
    parser.add_argument("--record-directory", type=Path, help="기체 주변의 연속 검토 이미지")
    parser.add_argument("--record-step", type=int, default=2)
    parser.add_argument("--mesh-catalog", type=Path, default=mesh_catalog, help="비교할 플레이어 메시 카탈로그")
    parser.add_argument("--mesh-texture-size", type=int, choices=(256, 512), help="플레이어 메시 텍스처 해상도")
    args = parser.parse_args()
    practice_shotgun = getattr(args, "break_assault_shotgun", False)
    tutorial_map = getattr(args, "tutorial_map", False)
    if tutorial_map and practice_shotgun:
        parser.error("튜토리얼 맵에서는 Break Assault 연습을 시작할 수 없다.")
    if practice_shotgun and args.demo:
        parser.error("샷건 Break Assault 연습은 플레이어 메시가 필요하다.")
    balance_overrides = None
    if not args.no_balance_csv:
        try:
            balance_overrides = (load_default_balance() if args.balance_csv is None
                                 else load_combat_balance_csv(args.balance_csv))
        except (OSError, UnicodeError, ValueError, CsvError) as error:
            parser.error(str(error))
    program_type = application_type or MovementApplication
    ultimate_save = args.ultimate_save
    if ultimate_save is None and not args.script:
        ultimate_save = Path(args.settings_file or root / "data/settings/game_settings.json").with_name("training_ultimate.json")
    encounter_options = {}
    if encounter_path is not None:
        if args.player_hp is not None and args.player_hp < 1:
            parser.error("--player-hp는 양수 정수여야 한다.")
        encounter_options = dict(encounter_path=args.encounter, enemy_count=args.enemy_count,
                                 enemy_spacing_m=args.enemy_spacing_m, player_hp=args.player_hp,
                                 enable_break_assault=True)
    elif tutorial_map:
        encounter_options = {"map_path": root / "game/tutorial_map.json"}
    elif application_type is None and not args.demo:
        from ferrial_drive.combat.encounter_application import EncounterApplication

        program_type = EncounterApplication
        encounter_options = {"encounter_path": args.training_encounter,
                             "enable_break_assault": True, "practice_shotgun": practice_shotgun}
    create_program = partial(
        program_type, args.config, demo=args.demo, capture=args.capture, capture_frame=args.capture_frame,
        report=args.report, script=args.script, profile=args.profile,
        record_directory=args.record_directory, record_step=args.record_step,
        settings_file=args.settings_file,
        balance_overrides=balance_overrides,
        ultimate_save=ultimate_save,
        mute=args.mute, theme_file=args.theme_file, preview_frame=args.preview_frame,
        preview_control=args.preview_control, preview_hidden=args.preview_hidden,
        stream_frame=args.stream_frame, stream_control=args.stream_control,
        mesh_catalog=args.mesh_catalog, mesh_texture_size=args.mesh_texture_size, **encounter_options)
    title = window_title or "Ferrial Drive | 이동·전투·UI V2"
    if args.hang_log is None:
        run_application(create_program, title=title, frame_limit=args.frames, render_driver=args.render_driver)
    else:
        from ferrial_drive.diagnostics.frame_stalls import default_stall_log, record_frame_stalls

        path = default_stall_log() if args.hang_log == Path() else args.hang_log
        print(f"멈춤 진단 로그 {path}", flush=True)
        with record_frame_stalls(path) as mark:
            run_application(create_program, title=title, frame_limit=args.frames, render_driver=args.render_driver,
                            record_phase=mark)
