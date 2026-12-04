# 저장소 폴더·재생성 산출물 정리

- **기록 ID:** `FDLOG-20261204-folder-cleanup`
- 대화 시각/범위: 2026-12-03~2026-12-04 KST의 한 대화. 개별 발언 시각 [[FDLOG_MISSING_TIME:FDLOG-20261204-folder-cleanup:scope]] — 대화 기록에서 아래 검색 단서로 찾는다.
- 기록 작성 시각: 2026-12-04 KST (시·분은 기록하지 않음)
- 근거: 같은 대화의 발언 “일단 폴더 정리를 해야할듯?”, “응, 1번부터”, “응, 지워”, “바로 지워” / 커밋 `1d6da3d5`, 이 기록의 커밋.
- 상태: 삭제·이동 반영, 자동 검사와 실제 창 단기 실행 확인, 커밋(미푸시).

## 1. 사용자가 제안한 것

- **사용자 제안 1 (U1):** 저장소 폴더 정리. 이유는 직접 밝히지 않았다 [[FDLOG_MISSING_REASON:FDLOG-20261204-folder-cleanup:U1]] — 대화 기록의 “폴더 정리”에서 확인한다.
- **사용자 제안 2 (U2):** `study.txt`를 `docs/`로 옮긴다(선택지 응답). `concept/` PNG 4장은 직접 그린 그림이므로 커밋을 유지한다(사용자 답변).
- **사용자 제안 3 (U3):** `data/runtime/part_motion`의 미사용 변형은 보관 이동 대신 바로 삭제한다.
- **사용자 제안 5 (U5):** `automate/workspace`는 옛 작업 기록(W2)만 지우고 Unreal 캐시(W1)는 둔다(“W2만 지워”). 캐시를 남긴 이유는 밝히지 않았다.
- **사용자 제안 4 (U4):** `frame_interpolation` 미사용분 삭제와 함께 `automate/texture_compare.py`의 기본 카탈로그도 수정한다(“지우고 기본값도 수정”).

## 2. 사용자 제안 중 AI가 수용한 것

- U1 → 수용. 조사 후 위험이 낮은 순서(worktree → `output/` → 루트 → `data/`)로 나누어 단계마다 확인받고 진행했다.
- U2 → 수용. `docs/study/real_time_rendering_particles.txt`로 이동(`1d6da3d5`). 파일명은 구현상 판단이다.
- U3 → 수용.
- U4 → 수용. 기본값을 다른 경로로 바꾸지 않고, `--catalog`·`--demo`가 없으면 안내 후 종료하도록 했다(구현상 판단).

## 3. AI가 제안한 것

- **AI 제안 1 (A1):** 병합된 에이전트 worktree 8개와 브랜치 삭제. 미병합 `worktree-agent-a41bf5a1…`(커밋 `9a7dc35e`)은 유지.
- **AI 제안 2 (A2):** `output/` 정리 등급 T1(검토 캡처)·T2(`output/performance` 계측)·T3a(대체된 r03·r04)를 삭제하고, T3b(런타임에 반영한 Unreal 프리렌더 원본 약 15GB)는 재렌더 비용 때문에 보류.
- **AI 제안 3 (A3):** `part_motion`에서 현행 설정이 참조하지 않는 플레이어 2D 아틀라스 실험본(P1), `player_pbr_24`의 `profiles/`(P2, `lighting.json`·`environment.bin` 유지), 적 쪽 미사용 변형(P3) 삭제.
- **AI 제안 6 (A6):** `automate/workspace`를 W1(Unreal DDC·캐시·`part_24_20261119`의 CachedAssetRegistry, 약 1.5GB)과 W2(코드·설정·샘플·테스트·`data/`·현행 문서가 `automate/workspace/<이름>` 경로로 참조하지 않는 11-11~11-22 작업 기록, 약 1.89GB)로 나눠 삭제를 제안. 남은 `output/` 산출물과 연결된 작업, 11-25 이후 작업, `prerender_host`·`retained_inputs`·`unreal*`·샘플 데모 입력·provenance 연결 작업은 유지.
- **AI 제안 5 (A5):** `data/runtime/frame_interpolation`에서 UI v2 미리보기(`ferrial_drive/ui/preview.py`)가 `samples/ui_unit_test_v2/ui_config.json`으로 읽는 `ui_v2_matched`만 남기고 11-12~11-17 보간 실험본 12개 삭제. 프리렌더 `provenance.json`의 참조는 출처 기록 필드라 로드에 쓰이지 않는다.
- **AI 제안 4 (A4):** 루트의 `combat_balance.csv`(개발/배포 판별 기준), `audit.py`·`git-audit-report.html`(발표 iframe 참조), 실행 파일은 설계상 루트에 둔다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1 → 명시 수용(“응, 1번부터”).
- A2 → 명시 수용(“응, 진행해”, T2는 유지 목록 제시 후 “응, 지워”).
- A3 → 명시 수용(“바로 지워”).
- A5 → 명시 수용(“지우고 기본값도 수정”).
- A6 → 부분 수용. W2만 수용, W1은 보류(U5).
- A4 → 별도 응답 없이 다음 단계로 진행. 명시 수용 근거 부족 [[FDLOG_MISSING_ACCEPTANCE:FDLOG-20261204-folder-cleanup:A4]] — 대화의 3번 정리 응답에서 확인한다.

## 5. 반영 후 발견한 문제

- **I1:** `output/performance`의 `checkout` 폴더 6개에 실제 `data/runtime`·`data/candidates`·`data/settings`를 가리키는 정션 18개가 있었다. 재귀 삭제 시 원본이 지워질 위험. AI가 T2 삭제 전 용량 대조 이상(122GB 대 17.6GB)으로 발견.
- **I2:** `output/`을 입력으로 읽는 규칙 위반 두 곳. `ferrial_drive/diagnostics/renderdoc_capture.py:112`가 `output/performance/enemy_1000_20261127/baseline_a/combat-input.json`을 읽는다. `data/candidates/mech_sketch/20261201_mood/`의 분석 스크립트가 T1에서 삭제된 `output/hud_redesign_20261201`·`output/adv_scene_00_fire`의 PNG를 읽었다. 정리 전부터 있던 문제다.
- **I3:** 성능 전후 비교 기준선이 `output/performance`와 함께 사라졌다. 다음 비교에서는 기준선을 다시 측정해야 한다.

## 6. 사용자 해결 제안과 실제 해결 과정

- 해당 없음. 이 대화에서 사용자가 I1~I3의 해결 방법을 제시하지 않았다.

## 7. AI 해결 제안과 실제 해결 과정

- I1 ↔ A2: 정션 18개를 링크만 해제(`Directory.Delete(path, false)`)하고 잔존 링크 0을 확인한 뒤 삭제했다. T1 삭제 전후와 T2 삭제 후 `data/` 하위 용량·파일 수를 대조해 변화가 없음을 확인했다(`candidates`의 35개 증가는 같은 날 다른 작업분).
- I2: `enemy_1000_20261127`(입력 파일)과 `test_scratch`(테스트 출력)는 유지했다. 입력 파일의 `data/` 이동은 미수행.
- I3: 미해결. 기록만 남긴다.

## 확인 상태

- 삭제: worktree 8개, `output/` 하위 82개와 `output/performance` 하위 370개(`output/` 43GB→21GB), `part_motion` 40개 항목(8.5GB→약 0.56GB), 루트 `__pycache__/`.
- 문서: `docs/tool-usage/atlas_memory_options.md`의 `part-surface-downsample` 예시 경로를 자리표시자로 변경. `Tools/atlas_viewer/run.py`의 플레이어 프리셋은 파일이 없으면 목록에서 빠지므로 코드는 그대로 두었다.
- 참조 검사: `game/*.json`·Combat Test 샘플·`movement_config.json`에서 시작한 재귀 참조 8,071개 중 누락 1개. 누락은 HUD 아이콘 `render_report.json`의 출처 기록 필드로, 정리 전부터 없던 파일이다.
- 자동 검사: 아틀라스·적·런타임 관련 32개 모듈 273개 실행, 패키지 경로 import 오류 1개는 폴더 기준 재실행으로 통과(GPU·에셋 필요 37개 건너뜀).
- 실제 창: `tests/combat_test_v1_5.py`·`tests/sword_movement_test.py`를 `--frames 240 --mute`로 실행, 정상 종료와 적·플레이어 표시를 캡처로 확인. 직접 플레이는 미검증.
- `frame_interpolation`: 12개 삭제(4.3GB→112MB, `ui_v2_matched`만 유지). `automate/texture_compare.py`는 카탈로그 미지정 시 종료하며 `--demo` 준비 성공을 확인했다. `docs/unit-tests/texture_compression.md`의 실행 예시를 `--catalog` 지정 방식으로 갱신했다. 재귀 참조 재검사에서 새 누락 0개, `test_ui_v2_interpolation`·`test_texture_comparison` 통과(GPU 필요 항목 건너뜀), 이동 훈련장 240프레임 실행 화면이 삭제 전과 같음을 캡처로 확인했다.
- `automate/workspace`: W2 53개 삭제(5.75GB→3.87GB). 링크 0 확인 후 삭제했고, 삭제 후 경로 참조 재검사에서 지운 폴더를 가리키는 참조 0개, `test_unreal_*` 44개 통과. W1 캐시와 보류한 T3b 산출물의 요청 `akimbo_combat_20261122`는 유지. 지운 실험은 같은 요청으로 재실행할 수 없다.
- 커밋: `1d6da3d5`(study.txt 이동), `16578d1c`(기록·문서), `f1cc148c`(`frame_interpolation`·`texture_compare`), 이후 이 기록 보강 커밋. 미푸시. `data/`·`output/`은 Git 추적 대상이 아니다.
