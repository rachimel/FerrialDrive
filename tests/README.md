# 직접 실행 확인

Pico2D가 설치된 Python으로 실행하거나 Unit Test Runner에서 파일을 선택·드롭한다. Runner는 별도 프로세스로 실행하며 새 파일을 실행하면 이전 테스트를 종료한다.

| 진입점 | 확인 범위 |
| --- | --- |
| [`adv_scene_test.py`](../docs/unit-tests/adv_scene.md) | 한·영 프롤로그, 저장·스킵·AUTO·Backlog |
| `sword_movement_test.py` | 이동·검 4타·부스트·보간·훈련 표적·UI v2·카타나/샷건 Break Assault |
| [`tutorial_map_test.py`](../docs/unit-tests/tutorial_map.md) | 튜토리얼 맵 바닥·벽·자동문·이동 충돌·HUD 미니맵 |
| [`tutorial_training_test.py`](../docs/unit-tests/tutorial_map.md#튜토리얼만-플레이) | 본편 SCENE 04 맵 훈련만 플레이, TRAINING 02·03부터 시작 선택, 하드웨어 벤치마크 체크박스 |
| `part_composition_test.py` | 저폴리 플레이어 메시·무장 부착·메시 그림자 비교 |
| `combat_test_v1_5.py` | 30·180·1,000기 교전과 하드웨어 벤치마크 체크박스 |
| [`enemy_roles_test.py`](../docs/enemy_roster.md#26-ai-구현-직접-플레이-전) | 소형 4역할 무리 AI·가디언 막·버퍼 강화와 임시 범위 표시 |
| `hardware_profile_benchmark.py` | 벤치마크 실행 엔진·직접 CLI 진입점 |
| `asset_loader_test.py` | 2D 에셋 툴 |
| [`rose_physics_preview_test.py`](../docs/tool-usage/portrait_editor.md#로제-머리-물리-미리보기) | 로제 Live2D 머리 물리 끔·켬 비교, 로컬 샘플·live2d-py 환경 필요 |
| [`rose_pose_preview_test.py`](../docs/tool-usage/portrait_editor.md#로제-포즈-미리보기) | 로제 Live2D 포즈 전환·상의 교체 재생, 로컬 모델·live2d-py 환경 필요 |
| `texture_compression_test.py` | 텍스처 압축·화질·저장량 비교 |
| [`small_enemy_3d_bench.py`](../docs/small_enemy_3d_feasibility.md) | 소형 적 군집 아틀라스 vs 3D 인스턴스 메시의 동작 세트·프레임·GPU·메모리 비교(본편 연결은 `combat/small_mesh_view.py`) |
| [`private_bytes_probe.py`](../docs/small_enemy_3d_feasibility.md#57-empty-구성의-private-bytes-약-750mib) | GL 창·NumPy import 단계별 프로세스 커밋 추적(Runner 숨김, 직접 CLI) |
| [`loading_boot_test.py`](../docs/unit-tests/loading_boot.md) | 교전 로딩화면의 입장·렌더 스레드 로딩·격자 퇴장 |
| `massive_energy_particle_stress.py` | GPU 입자 부하·단계별 시간 비교 |

~~~text
python tests/sword_movement_test.py
python tests/sword_movement_test.py --demo
~~~

이동·UI 조작은 [훈련장 안내](../samples/sword_movement/README.md), UI 범위는 [공통 명세](../docs/unit-tests/ui_unit_test.md)를 따른다. `--demo`는 실제 게임 에셋 없이 공개 도형·수치로 실행한다.

Combat Test Runner 선택창의 하드웨어 벤치마크 체크박스는 현재 기본 플레이어 메시의 30·180·1,000기 부하를 제공한다. 별도 메시 비교는 벤치마크 엔진의 명령줄 프리셋을 사용한다. [직접 조작과 보고서](../docs/tool-usage/hardware_profile_benchmark.md#combat-test-연결과-보고서)

`automated/`는 화면을 직접 조작하는 프로그램 목록과 분리한 자동 검사다. Unreal 수치·이관 검사도 이 폴더에서 실행한다. `rendering/`은 실제 GPU 픽셀 검사를 담는다. 자동 검사 통과와 사용자 직접 조작·외관 승인은 구분한다.

행동 효과(띠·리본·불꽃·충격파) 전후 화면은 `python tests/rendering/compare_action_effects.py [--driver native_gl|opengl]`로 숨긴 창에서 그려 `output/visual_compare/w6_action_effects/`에 PNG와 차이 요약(`metrics.json`·`metrics.md`)을 저장한다. 사용자 외관 확인용이며 성능 측정은 하지 않는다.

본편 렌더러 유지 검사는 `python -m unittest discover -s tests/rendering -p test_game_render_handoff.py -q`로 실행한다. 실제 창에서 타이틀→ADV→교전→ADV→타이틀이 같은 창과 `native_gl`로 이어지는지 확인한다.

## 자동 검사 실행

C++ 군집 후보는 빌드 후 `FDRIVE_CPP_TESTS=1`로 `test_native_crowd_batch.py`를 선택 실행한다. 입력 바이트·동일 깊이 순서·지연 반복자·빈 입력·실패 복구를 기존 Python과 대조한다. `tests/rendering/test_native_crowd_batch.py`는 별도 실행하며 공개 수치 데이터로 GPU 명령·가시 인스턴스와 SSBO 범위·프로그램 바인딩 복원을 검사한다. 실제 교전 회귀는 `FDRIVE_GPU_TESTS=1`, `FDRIVE_CROWD_BACKEND=cpp`를 지정한 `test_enemy_batch.py -k frame_upload`로 실행한다. Python GL 기능 가드를 켜는 다른 검사에는 C++ 후보를 연결하지 않는다.

`test_hud_panel_atlas.py`는 선택형 패널 공용 페이지의 픽셀, 연속 제출 묶기, LRU 퇴출·슬롯 재사용, 용량 제한과 복사 실패 시 상태 복원을 검사한다. `FDRIVE_GPU_TESTS=1`이면 native GL 공용 페이지와 SDL 호환 경로를 함께 실행한다. 기본 렌더러는 개별 마스크를 유지하며 실제 성능 대조는 하드웨어 벤치마크의 `--compare baseline shared_hud_panel_atlas`를 사용한다.

`test_hud_preparation.py`는 미니맵 표식 일괄 기록, HIT/DAMAGE 투영 형상 재사용, 대화 텍스트 직접 큐 기록을 검사한다. 기본 소프트웨어 검사와 `FDRIVE_GPU_TESTS=1`의 SDL OpenGL·native GL 검사에서 전후 픽셀을 대조한다. 고정 수치 입력의 자동 검사는 실제 교전 재생과 직접 조작 검증을 대신하지 않는다.

`test_target_sync.py`는 배치 표적 동기화의 생존 순서·처치 보류·좌표 투영·리셋·이전 스냅샷 보존과 HUD 본체 좌표의 생성/제거를 검사한다. `test_new_combat_actions.py`와 `test_movement_hud_integration.py`의 표적·HUD 동작 검사도 함께 실행한다.

적 공간 탐색은 `grid_incremental` 하나만 사용한다. 전수 밀어내기 대조는 `python -m unittest discover -s tests/automated -p 'test_enemy*.py' -q`로 실행한다. 격자는 교전 구역을 덮는 조밀 격자이며 칸 수 상한을 넘으면 셀 크기를 키운다. `test_enemy_grid_candidates.py`는 전수 밀어내기와 기존 해시 격자 후보에 대조하고, 적 갱신 전체는 `legacy_enemy_encounter.py`(테스트 전용 Python 기준)와 매 틱 대조한다.

Pico2D가 설치된 프로젝트 Python에서 `python -m unittest discover -s tests/automated -q`로 기본 검사를 실행한다. `FDRIVE_GPU_TESTS=1`을 설정하면 `automated/` 안의 선택형 실제 OpenGL 검사가 추가된다. Windows PowerShell에서는 `$env:FDRIVE_GPU_TESTS='1'`로 설정한 프로세스에서 실행한다. `rendering/`의 실제 GPU 픽셀 검사는 별도 진입점이며 기본 자동 검사 개수에 포함되지 않는다. 건너뛴 검사는 통과로 세지 않는다.

초기 1대1 도형 전투 프로토타입은 `tests/prototype/`에 보존한다. 현재 게임의 기본 자동 검사에는 포함되지 않으며 `python -m unittest discover -s tests/prototype -q`로 별도 실행한다. 현재 교전 경로는 `tests/automated/`의 이동·교전·HUD 검사를 사용한다.
