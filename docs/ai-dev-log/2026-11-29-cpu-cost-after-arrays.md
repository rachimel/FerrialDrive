# 배열 승격 전후 시간과 남은 CPU 비용

**기록 ID: FDLOG-20261129-cpu-after-arrays**. 작성일 2026-11-29 KST. 현재 대화의 실제 실행을 기록한다. 원자료: 로컬 `output/performance/20261129_cpu/`(`aot_ab`, `breakdown`, `discard`). 선행 기록: [기본값 승격](2026-11-29-array-path-default.md).

개별 발언의 정확한 시각은 [[FDLOG_MISSING_TIME:FDLOG-20261129-cpu-after-arrays:scope]]. 검색 단서: “CPU 비용을 줄여야겠다”, “AOT로 띄워줘”.

## 1. 사용자가 제안한 것

- **U1**: CPU 비용이 더 크다는 설명을 근거로 CPU 비용을 줄여야 한다고 했다.
- **U2**: 아무 조작도 하지 않을 테니 다시 측정하고, 벤치마크 창을 항상 위(Always on Top)로 띄우도록 했다.

## 2. 사용자 제안 중 AI가 수용한 것

- U1: 줄이기 전에 측정하고, “CPU가 더 크다”는 추정을 대조 실험으로 확인했다.
- U2: 진행 중이던 측정을 중단하고 처음부터 다시 쟀다. 저장소 코드는 바꾸지 않고 임시 실행 스크립트에서 창을 항상 위로 설정했으며 모든 실행의 창 플래그를 확인했다. “AOT”의 뜻은 사용자가 “Always on Top”으로 확정했다.

## 3. AI가 제안한 것

- **A1**: 계측 없는 `python`+`dict` / 기본값 교차 4회씩, 이후 함수별 추적을 분리한다.
- **A2**: 래스터라이저를 끈 대조(`GL_RASTERIZER_DISCARD`)로 픽셀 작업이 프레임 시간을 제한하는지 확인한다.
- **A3**: 다음 대상은 `bind_hud_world`의 적별 Python 갱신을 배열 기반으로 바꾸는 것이다. 비용이 한 곳에 모여 있고 적 수에 비례하기 때문이다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A3는 확인 대기다. [[FDLOG_MISSING_ACCEPTANCE:FDLOG-20261129-cpu-after-arrays:A3]] A1·A2에 대한 별도 응답은 없다.

## 5. 반영 후 발견한 문제

- **I1**: 새 기본값 4회는 반복 편차 판정에 불합격했다(중앙값 17.73ms, 최대 편차 7.8%, 첫 실행 19.10ms). `python`+`dict`는 합격했다(20.04ms, 2.9%).
- **I2**: `--call-profile`(cProfile) 결과는 `_adjust_thread_count`의 자체 시간 11.249초가 누적 0.001초보다 크고, 자체 시간 합 48.84ms가 프레임 평균 32.17ms를 넘는다. 전체를 폐기했다. 작업 스레드에 의한 귀속 오류로 추정하며 원인은 확인하지 않았다.

## 6. 사용자 해결 제안과 실제 해결 과정

- 해당 없음. 환경 통제(무조작, 항상 위)는 U2다.

## 7. AI 해결 제안과 실제 해결 과정

- 조건: 1,000기 고정 재생, high·SMAA, 650프레임, 대기 없음, 무음, GL 가드 없음. Unit Test Runner·창 없는 Roblox 프로세스 등은 켜져 있었다. 측정 전 전체 CPU 사용률은 한 번의 3초 표본에서 약 20%였고 그중 Unit Test Runner가 약 1코어였다. CPU 클록 변화는 기록하지 않았다.
- 계측 없는 8회(`work` 평균의 중앙값, `python`+`dict` → 기본값): 평균 20.04 → 17.73ms, P50 20.79 → 18.52, P95 28.01 → 24.52, P99 39.97 → 30.24. 인접한 네 쌍의 평균 차이는 -1.23·-2.07·-2.56·-2.12ms이고 두 묶음의 평균 범위는 겹치지 않는다(19.47~20.34 대 17.35~19.10). I1 때문에 감소 크기는 확정하지 않는다. 재시도로 합격 표본을 고르지 않았다.
- 단계 평균(중앙값, 기본값): events 0.05, update 5.32, draw 제출 12.07, present 0.28ms. 16.67ms 초과 프레임은 63.9%(이전 69.5%). draw 제출은 드라이버 대기를 포함한다.
- GPU 질의 실행: draw+flush `GL_TIME_ELAPSED` 평균 17.67ms. CPU 제출 공백이 포함되어 단독으로 병목을 가리지 못한다.
- A2: 8회(교차). 작업 평균 중앙값 정상 18.95 / 픽셀 작업 제거 19.18ms(범위 17.93~19.12 / 18.37~19.90). GPU 질의 경과는 16.95 → 14.59ms. 종료 시점에도 설정이 켜져 있었다. **이 장면의 프레임 시간은 픽셀 처리에 제한되지 않는다.** 정점·Compute GPU 작업과 드라이버 대기는 남아 있으므로 CPU 계산만의 한계라고 확정하지 않는다.
- 전수 호출(`FullCallTrace`, 12프레임: 31 138 147 182 271 351 360 377 396 446 495 513, 메인 스레드): 함수 1,448개, 음수·자체>포함 노드 0, 회계 잔차 0. 추적 단계 합 약 98ms/프레임 중 콜백 45.3ms, 마무리 2.7ms를 따로 기록했다. 순위·구성에만 사용한다. 전체 표는 `full-call-trace.json`이다. 네이티브·드라이버 내부, C++ 확장 내부, 다른 스레드는 범위 밖이며 일부 프레임의 결과다.
- 전수 추적의 자체 시간 상위: `enemy_movement_batch._step` 1.78, `bind_hud_world` 1.72(포함 4.26), `round` 1.07(약 3,700회), `Struct.pack_into` 0.94, `_screen_distances.distance_ratio` 0.77(약 977회) ms. `bind_hud_world`는 프레임당 `TargetEntries.get` 약 830회·`EncounterTarget.place` 약 584회를 호출한다.
- 등록 구간 계측(650프레임, `--replay-slow-frames`+적 렌더 probe, 작업 평균 23.47ms로 계측 없는 값보다 큼, 분리한 기록 비용 2.16ms/프레임, 래퍼 진입 비용은 미분리): render 14.92, world 7.68(적 그리기 5.26), HUD 포함 6.48, update 5.86ms.
- HUD 포함 시간(ms/프레임, 부모·자식은 합산하지 않는다): resources 1.27, panel_backgrounds 1.03, weapons 0.98, dialogue 0.53, perspective_counter 0.52, radar 0.43, minimap 0.39, damage_popups 0.34, player_health 0.30, absorption 0.17, auxiliary 0.17, ultimate_icon 0.15, target 0.04. 하위: renderer.text 0.79(54.6회), filtered_polygons 0.64(31.1회), text.enqueue 0.55, text.atlas_lookup 0.44, world_contacts 0.33, solid_rectangles 0.30, colored_rects 0.30, radar_geometry 0.28, flush_batch 0.26, text.measure 0.12, text.atlas_upload 0.19ms. HUD 갱신은 update.hud 0.96, update.hud.world_view 0.93, update.targets 1.02ms.
- 적 렌더 준비 단계: body_and_effect_submit 2.25, shadow_submit 1.12, humanoid_poses 0.77, crowd_buffer_prepare 0.30, visible_playback_classify 0.24, layer_projectile_grouping 0.14ms.
- 미완료: 전체 프레임의 전수 추적, 적 종류별 GPU 패스(이번 CPU 분석에서 제외), HUD 모든 구성요소의 레이아웃·정점·업로드 단계별 분해, 계측 콜백 외 비용의 분리. **병목 분석은 부분 완료다.**
- 후속(“응, 시작해”로 A3 착수 지시): 구현 전에 크기와 읽는 쪽을 확인했다. 원자료 로컬 `output/performance/20261129_targets/`. 프레임당 1~2회 호출되는 함수만 감싼 2회 실행(670프레임 평균, 두 실행 값): `bind_hud_world` 1.13·1.18ms 중 `living_positions` 0.16·0.15, `TargetColumns.sync` 0.10·0.11ms이며 적별 Python 반복과 나머지는 약 0.9ms다. `update_world_view` 0.93·0.95ms(2회/프레임) 중 `distance_switch_preference` 0.37·0.37, `_world_contacts` 0.35·0.35, `update_visible` 0.08·0.09ms다. 두 번 호출 중 하나는 사격 전에 시간 0으로 표적을 확정하는 의도된 호출이다.
- 읽는 쪽: 적별 값(`hud.enemies` 항목의 `position` 등과 `EncounterTarget`)을 읽는 코드가 HUD·전투 여러 파일에 있다. 반복을 없애려면 배열을 원본으로 바꾸고 읽는 쪽을 함께 옮겨야 하며, 놓치면 오류 없이 이전 좌표를 읽는다. 설계 변경이므로 사용자 확인 전까지 구현하지 않는다.
- 대안(확인 대기): `distance_switch_preference`와 커서 최근접 선택을 기존 `columns` 배열 계산으로 바꾼다. 두 구간의 현재 합은 약 0.46ms이며 감소량의 상한이다. 위 전면 전환의 선행 작업이기도 하다.
- 상태: 코드 변경 없음. 커밋·업로드 미수행.
