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
