# 교전 CPU 비용 전수조사와 1차 정리

**기록 ID: FDLOG-20261201-cpu-cost-survey**. 작성일 2026-12-01 KST. 현재 대화의 실제 작업이다. 개별 발언 시각은 [[FDLOG_MISSING_TIME:FDLOG-20261201-cpu-cost-survey:scope]]. 검색 단서: “CPU쪽 최적화 어떻게 할 건지”, “전수조사해서 기존 누적 비용도”, “추천 순서로 진행”, “병합해”.

## 1. 사용자가 제안한 것

- **U1**: 연출 강화로 CPU 사용량이 늘었을 것이니 CPU 최적화 계획을 세워 확인받고 Sonnet 서브에이전트에 맡기라고 했다.
- **U2**: 신규 연출만이 아니라 전수조사로 기존 누적 비용도 함께 정리하도록 계획을 다시 짜라고 했다.
- **U3**: AI 추천 순서(1차 W1~W4 병렬 → 확인 후 2차, 3차는 HUD 분해 측정 뒤 결정)로 진행하라고 했다.
- **U4**: 1차 결과 병합을 승인했다.
- 이유·의도는 U1의 “연출 강화로 CPU가 늘었을 것” 외에 직접 밝히지 않았다 [[FDLOG_MISSING_REASON:FDLOG-20261201-cpu-cost-survey:U2-U4]].

## 2. 사용자 제안 중 AI가 수용한 것

- U1~U4 수용. 성능 측정은 사용자 승인이 없어 실행하지 않았다(기존 규칙: 요청 전 벤치마크 금지). 검증은 동일성 검사와 자동 검사로만 했다.

## 3. AI가 제안한 것

- **A1 (조사 방법)**: 11-30 직접 조작 보고서(`report/interactive/20261130_120700_967954`)의 느린 프레임 1,505개에서 함수별 자체 시간 순위를 만들고(계측 래퍼 포함 값이라 순위로만 사용), `ferrial_drive/` 전체에서 적·표적·입자를 도는 Python 루프 88곳, 줄 단위 도형 호출, 용량 확장 시 Python 인덱스 생성을 수집해 프레임 경로 여부를 호출 위치로 판정했다.
- **A2 (작업 묶음)**: 파일이 겹치지 않는 묶음으로 나눴다.
  - 1차(결과 불변): W1 에너지 오브·금속 파편 배열 저장소, W2 총 피격 플립북 numba, W3 검 판정 AABB 사전 필터, W4 효과 버퍼 인덱스 numpy.
  - 2차(외관 확인 필요): W5 근접 예고 섬광(`encounter_view._draw_melee_cues`, 적마다 `line` 10회와 `circle` 2회)을 `FlashQuadInstances`로, W6 `combat_action_effects`의 띠·리본 `filled_triangle`을 단일 기하로.
  - 3차: W7 `bind_hud_world` 배열 1차 판정, W8 지면 입자 배열화, W9 HUD(프레임당 포함 4.3ms, 텍스트·패널·마스크 캐시 미스) 구성요소별 측정 후 결정.
- 제외 판정: 적 이동(`_step`, numba), 적 그리기(배열 경로), HUD 표적 가시성·레이더(`TargetColumns`), 카운터 대상 선별(`melee_windup_rows`)은 이미 배열·JIT 경로다.
- 이유: 12-01 연출 이후 실측이 없어 정적 조사와 이전 보고서 순위를 함께 썼다. 결과 불변 작업을 먼저 해 위험이 낮은 것부터 반영한다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1·A2와 실행 순서는 U3 “추천 순서로 진행”으로 수용됐다. 2차·3차는 착수하지 않았다.

## 5. 반영 후 발견한 문제

- **I1**: 서브에이전트 worktree가 `feature/crowd-array-path`가 아니라 `main`(cd947623)에서 갈라져 대상 코드가 없었다. W2가 발견해 보고했다.
- **I2**: 셸 기본 `python`에 numpy가 없어 검사가 import 오류로 실패했다. worktree에는 Git 제외 대상 `automate/runtime/audio`가 없어 `test_sound_effects` 13개가 실패한다(base 메인 체크아웃에서는 통과).
- **I3**: W1과 W4가 사각형 인덱스 생성 함수를 각각 만들었다.
- **I4**: 병합 시점에 다른 작업이 메인 작업 트리에서 `hit_shockwaves.py`를 미커밋 수정 중이라 W1을 함께 병합할 수 없었다.

## 6. 사용자 해결 제안과 실제 해결 과정

- 해당 없음.

## 7. AI 해결 제안과 실제 해결 과정

- I1: 각 worktree 브랜치만 `e980f1f9`로 reset하도록 지시하고 W2는 새 worktree로 재시작했다. 최종 보고의 base를 직접 확인했다.
- I2: 프로젝트 `.venv/Scripts/python.exe` 사용을 지시했다. 같은 인터프리터로 base 메인 체크아웃 전체 검사 1,626개 통과(건너뜀 130)를 확인해 소리 실패를 worktree 환경 차이로 판정했다.
- I3: W1 쪽 `quad_index_buffer`를 지우고 `index_buffers.quad_index_array`·`quad_index_values`를 쓰게 했다(a8dfd0e7).
- I4: W2·W3·W4만 먼저 병합했다(8d7b590d, bed261b3, c8ba24d4). W1은 해당 파일이 커밋된 뒤 병합한다.
- 반영 내용:
  - W1: `EnergyParticleStore`(float64 행, 상한 4,096, 오래된 것부터 버림)와 `DebrisStore`, `pack_orb_rows` 벡터화, 인덱스 numpy. 리스트 호환 API 유지, 난수 순서 보존.
  - W2: 플립북 사각형을 numba `_fill_flipbooks`로 SDL_Vertex 버퍼에 채운다. `world_to_screen`과 같은 산술 순서, 피격별 정적 행·색조 캐시.
  - W3: `TargetBoundsFilter`. 표적 32개 이상에서 AABB 후보를 numpy로 고르고 원래 순서로 정밀 판정한다. 32는 측정하지 않은 구현상 판단이다.
  - W4: `index_buffers.py` 공용 함수, 필살기·총탄·검 접촉·검 충격파 인덱스 numpy 생성.
- 확인: 각 묶음의 동일성 검사(W1 13개, W2 5개, W3 4개, W4 11개)가 이전 구현과 바이트·명중 순서 단위로 같다. W1~W4 결합 상태에서 `FDRIVE_GPU_TESTS=1` 전체 1,634개 중 실패는 소리 13개(환경)와 base에서도 실패하는 GPU 4개(`test_part_upscale_preserves_pixels_and_sdl_clip_with_batched_gl_state` off·smaa, `test_real_shader_texture_guard_and_restoration_after_failure`, `test_filtered_masks_preserve_cold_warm_clip_scale_and_noise`)뿐이다.
- 미확인: CPU 시간 이득(측정 미승인), 실제 창의 화면 대조와 직접 플레이, W3 임계값의 적정성, `draw_contacts` 최대 9.67ms가 인덱스 재생성 때문이라는 가설.
- 남은 Python 비용: 총탄 트레이서·접촉 효과의 용량 확장 시 정점 뷰 리스트, SDL 대체 경로의 오브·웨이브 루프, 오브 생성의 난수 루프(순서 보존).
- 상태(1차 기록 시점): W2·W3·W4 커밋·병합, W1 병합 대기, 미업로드.

## 2차 (2026-12-02 KST)

- **U5**: “2차 진행해. 지금 변경된게 많아서 cpu 최적화 하기 좋은시기”. **U6**: W5·W6 병합 승인 “병합해”. 개별 시각 [[FDLOG_MISSING_TIME:FDLOG-20261201-cpu-cost-survey:U5-U6]].
- **I5 (AI 조사 오류)**: 전수조사에서 근접 예고 섬광이 적마다 ctypes로 선을 그린다고 보고했으나, 실제로는 `PrimitiveBatch`가 행을 쌓아 인스턴싱 1회로 제출한다. 비용은 적마다 행 패킹 약 60~120회다. 착수 전에 정정하고 W5를 외관 변화 없는 작업으로 바꿨다.
- **I6**: W1 병합 시 다른 작업이 같은 파일에 검 오브 절반 남기기, 검 파편 기본 9개, Overdrive 총 파편 3발에 1번을 커밋해 충돌했다. 공유 작업 트리의 병합은 취소하고 W1 worktree에서 해결했다(`scattered[::2]`, 저장소 + `gun_overdrive_hits`). 동일성 검사의 기준 구현을 현행 동작으로 갱신하고 Overdrive 간격 검사를 추가해 병합했다(4bda4e1b).
- **W5 (AI 제안 수정안)**: `PrimitiveBatch.circle` 행 생성 numpy화, `append_rows`·`rgba_columns` 추가, `_draw_melee_cues`가 적별 선 10개·원 2개 행을 numpy로 만들고 섬광 최대 범위가 캔버스 밖인 적은 건너뛴다(여유 4px). 화면 안 적의 행 바이트·순서가 기존과 같다(`test_melee_cue_rows.py` 13개). 브랜치 `worktree-agent-a51f11de57b558e67`. 다른 작업의 `encounter_view.py`(드론 그리기)가 커밋된 뒤 W5 worktree에서 HEAD를 충돌 없이 합치고(1f8ce204) 근접 예고·교전·카운터 관련 검사 통과를 확인해 병합했다.
- **W6**: `PicoRenderer.triangles`·`polyline`·`circle_outline` 추가. 샷건 섬광, 레일 필살기 빔, 톤파 리본, 미사일 불꽃·본체 `band`를 `SDL_RenderGeometry` 1회로, 스파크 원과 카운터 웨이브 호를 연결선으로 제출한다. 정점·색·알파는 기존 삼각형과 같다(`test_action_effect_geometry.py` 7개).
  - 외관: 기존 가로줄 채우기는 `native_gl`의 선 끝점 규칙으로 줄 끝 픽셀이 빠져 띠 안쪽 대각선에 구멍이 줄지었고 얇은 광선이 점선처럼 끊겼다. 새 경로는 채워져 가장자리가 최대 1px 다르다. 차이 픽셀은 모두 도형 경계 위다(`tests/rendering/compare_action_effects.py`, 효과 8종 × 위상 3 × 줌 2). AI가 6배 확대 대조를 직접 확인했고 사용자가 확대 대조를 본 뒤 “병합해”로 병합을 승인했다(6b3cdb3d). 외관 자체의 명시 평가는 받지 않았다.
  - SDL opengl 경로의 스파크·카운터 웨이브 이음새 차이(최대 56/255)는 남는다.
- 확인: 메인 작업 트리에서 W6 관련 53개 통과. `tests/rendering`의 오류 24개는 `test_compute_particles`의 `driver` 속성 부재(테스트 기반 문제)와 다른 작업이 미커밋 수정 중인 ADV 일시정지 화면이다. W6 변경 파일과 무관하다.
- 미확인: 성능 이득(측정 미승인), 실제 교전 화면, 사용자 직접 플레이.
- 상태: W1~W6 병합, 3차(W7~W9) 미착수, 미업로드.

## 자료구조 정리와 3차 (2026-12-02 KST)

- **U7~U12**: 클러스터링·계산기하 적용 가능성 질문, “격자는 하나만 만들고 자료구조를 바꿔보자”, “프레임워크에서 사용하는 자료구조 전수조사해서 성능과 확장성 고려해서 바꿀 곳”, numba 필수안 “(a)로”, 1·2순위 착수, “3차 W7~W9 중 가능한 것 착수”, 병합 승인 “같이 병합해”. heapdict 등 자료구조 라이브러리 설치도 제안했다. 개별 시각 [[FDLOG_MISSING_TIME:FDLOG-20261201-cpu-cost-survey:U7-U12]].
- **I7 (AI 조사 오류)**: 적 분리 격자가 “두 벌 만들어진다”고 답했으나, 실제로는 적 8기 미만·numba 없음일 때의 Python 경로(`EnemySpacing`)와 배치 경로가 배타적이었다. 정정 후 구현 단일화로 범위를 바꿨다.
- **A3 (자료구조 전수조사)**: 1순위 적 상태 복제(`EnemyRecord`→`EncounterTarget`·HUD dict 좌표·`TargetColumns`·`sword_targets`), 2순위 수명 효과 목록 약 10곳의 제각각 구현, 3순위 적 격자. 외부 라이브러리는 불필요로 판정했다(`heapq` 사용처 2곳은 감소 키가 필요 없고 heapdict는 순수 Python이라 느림, KD-tree·정렬 컨테이너는 지금 구조에 맞지 않음). 사용자는 추가로 반대하지 않았다.
- **W10 (U: numba 필수)**: 적 이동을 numba 배치 경로 하나로 통합, `EnemySpacing`·Python 갱신 경로 삭제(테스트 전용 `legacy_enemy_encounter.py`·`legacy_enemy_spacing.py`로 보존). 해시 버킷 격자를 교전 구역 기준 조밀 격자(가장자리 덧댐, 칸 수 상한 `max(65536, 적 수×64)` 초과 시 셀 2배)로 바꿨다. 0~64기·증원·carry·리셋을 기준과 매 틱 비트 단위 대조.
- **P1**: 교전 표적 좌표 원본을 `TargetColumns` 하나로 두고 HUD 항목에는 이름·체력만 남겼다. 적 64기 분기, `FDRIVE_TARGET_BACKEND`·dict 좌표 경로, `release` 되돌려 쓰기를 제거하고 퇴장 좌표는 `TargetColumns.retired`에 보관. 기준은 `legacy_target_sync.py`(1·7·63·64·65·200기 대조). `EncounterTarget`·`sword_targets` 복제는 `movement_application.py`(다른 작업 수정 중)와 검 판정 반복 비용 측정이 필요해 남겼다.
- **P2-A**: 공통 열 저장소 `ferrial_drive/timed_store.py`(`TimedRowStore`)를 브랜치 `worktree-agent-a41bf5a1bec2f7d8f`(9a7dc35e)에 만들었다. 데미지 팝업은 경과 누적·외부 객체 변경 구조라 이전하지 않기로 사용자가 결정했다. 저장소는 B단계(총 피격·지면 입자·W1 저장소) 첫 이전과 함께 병합한다. 팝업을 대상으로 고른 것은 AI가 코드를 읽지 않고 분류한 오류였다.
- **W9 (기존 보고서 재집계, 새 측정 없음)**: 11-30 직접 조작 보고서(5,159프레임, 12-01 연출·W1~P1 이전)의 호출 스택 기준 HUD 그리기 평균 4.34ms/프레임. 패널 배경 0.85, 자원 0.78, `hud.total` 자체 0.47, 대화 0.46, 무기 0.44, 레이더 0.24, 미니맵 0.24, 원근 카운터 0.22, 데미지 팝업 0.16. 종류별로 구성요소 Python 로직 약 1.8, 텍스트 약 0.66, 제출 약 0.65, 마스크 평균 0.29이나 느린 프레임에서 `_filtered_texture` 8회 3~5ms 급등. 계측 비용 1.54ms/프레임은 HUD 몫이 분리되지 않았다. 레이더·미니맵 내부와 마스크 급등 계기는 하위 계측과 새 직접 조작 보고서가 필요하다.
- W7은 P1, W8은 P2-B에 흡수했다.
- 확인: 병합 대상(W10+P1, 다른 작업의 2d1a0a9f·43c586f7 병합 후)에서 `FDRIVE_GPU_TESTS=1` 전체 1,813개 중 실패는 worktree 소리 검사와 기존 GPU 4건. 메인 작업 트리에서 적 이동·격자·교전·표적·HUD 관련 검사 통과. `test_level_encounter.py` 충돌은 양쪽 변경(등급 검사 + 기준 클래스 인자)을 모두 살려 해결했다.
- 미확인: 성능(측정 미승인). 특히 적 64기 미만도 numpy 표적 경로를 타므로 소수 교전의 고정비 증가 가능성, 조밀 격자의 갱신마다 비우기 비용. 실제 화면·직접 플레이.
- 상태: W10·P1 병합(7a04ff84), P2-A 저장소 병합 보류, P2-B·`EncounterTarget` 뷰 전환·W9 세부 계측 미착수, 미업로드.

## W9 세부 계측과 맵 훈련 Live2D 측정 (2026-12-02 KST)

- **U13~U15**: “W9 세부 계측 넣고, live2d 들어가서 렉도 좀 생길거임”, “일단 제출”, “combat_test에서는 Live2D 시연을 못해, 트레이닝 너가 돌리면서 측정해봐”, 측정 구성 확인 뒤 “측정 돌려”. 개별 시각 [[FDLOG_MISSING_TIME:FDLOG-20261201-cpu-cost-survey:U13-U15]].
- **계측 추가(41c96e78)**: 직접 조작 보고서에 패널 마스크 생성(호출 구성요소·크기·새 키/재생성·밀려난 수·생성 시간)과 Live2D 구간(`update`·`draw`·`_render`·합성·본편 렌더러 비우기·전용 컨텍스트 전환)을 기록한다. 원격에 올렸다(2a990709..41c96e78).
- **I8 (AI 가설 정정)**: Live2D `_render`가 GPU 완료까지 CPU를 멈춘다고 설명했으나 `glWaitSync`는 GPU 쪽 대기다. 측정 전에 정정했다.
- **측정(사용자 승인 구성)**: `tests/tutorial_training_test.py`로 SCENE 04 맵 훈련을 열고 로제(통신) 첫 대사에서 입력 없이 정지. native_gl, 현재 그래픽 설정, 무음, 60FPS 제한. 조건 A(Live2D 켬, 계측 없음)·B(모델 없는 환경 경로 `portrait=None`)·C(A + Live2D 구간 계측) × 3회 교대, 준비 180·측정 1,200프레임. 값은 `update` 시작~`present` 뒤 CPU 작업 시간(프레임당 시계 2회는 모든 조건 공통). 측정 직전 다른 프로세스 CPU는 python 4.1%·Discord 5.1% 등. 하네스는 저장소 밖(scratchpad)이다.
- 결과(ms, 3,600프레임 합산): A 평균 6.38·p95 9.02·p99 10.63, B 평균 4.62·p95 5.94·p99 7.41, C 평균 6.31·p95 9.06. **Live2D 총비용 A−B 평균 +1.76ms(회차 +1.39~+2.36), p95 +3.09.** 계측 비용 C−A 평균 −0.07(회차 −0.29~+0.06)로 회차 간 잡음(B 실행 평균 4.17~4.95) 안에 있어 분리되지 않았다.
- C 분해: 모델을 다시 그린 프레임(41%, 설정 `model_fps` 24)의 Live2D 자체 합계 평균 3.16ms(p95 4.05) — `_render` 자체 2.35(포즈 값 계산·Cubism `Update`·`Draw`·`glFlush`·`glWaitSync` 미분리), 전용 컨텍스트 진입 0.51·복귀 0.12, 합성 0.14, 본편 렌더러 비우기 0.002. 다시 그리지 않는 프레임은 0.08ms.
- 판단: 이 정지 장면에서는 60FPS 예산(16.67ms) 안이다. 교전이 움직이는 중 통신창이 겹치는 프레임에서는 다시 그리는 프레임마다 약 3ms가 더해진다는 가설이며 미측정이다.
- 미확인: GPU 실행 시간(GPUView 미사용), 교전 진행 중 통신창, ADV 전체 화면 스탠딩, `_render` 내부 분해(`--full-call-frames` 필요), 사용자 직접 플레이 체감.
