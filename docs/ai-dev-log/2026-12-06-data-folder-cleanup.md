# data/ 폴더 정리와 대사 스크립트 위치

- **기록 ID:** `FDLOG-20261206-data-folder-cleanup`
- 대화 시각/범위: 2026-12-06 KST의 한 대화. 개별 발언 시각 [[FDLOG_MISSING_TIME:FDLOG-20261206-data-folder-cleanup:scope]] — 대화 기록에서 아래 검색 단서로 찾는다.
- 기록 작성 시각: 2026-12-06 KST (시·분은 기록하지 않음)
- 근거: 같은 대화의 발언 “데이터 파일 너무 난잡함”, “문서 먼저 고치면 안되지.”, “먼저 조사하고 이동 정리하고 문서 갱신해야지”, “아카이브에 왜 보내?”, “그냥 삭제하세요”, “잘 보이는 위치에 놔둬.”, “샘플 참조만 제거”, “cc0 두 폴더 삭제”, “adv_scene00만 삭제” / 커밋 `18e743f0`, `00d55da1`, `86853013`, `133a8d5b`, `14cf621f`, 이 기록의 커밋.
- 상태: 이동·삭제·문서 갱신 반영, 자동 검사와 샘플 창 단기 실행 확인, 커밋(미푸시). 남은 `candidates/` 일부는 결정 보류.

## 1. 사용자가 제안한 것

- **사용자 제안 1 (U1):** `data/`가 난잡하니 정리한다. 최상위 목록 캡처를 첨부했다.
  - 이유·판단 근거: “너무 난잡함”이라고 직접 밝혔다. 구체적인 불편 지점은 말하지 않았다.
- **사용자 제안 2 (U2):** 작업 순서는 조사 → 이동·정리 → 문서 갱신이다(“문서 먼저 고치면 안되지.”). 이유는 직접 밝히지 않았다. AI의 해석 — 사용자 확인 전: 문서는 정리가 끝난 실제 구조를 적어야 한다.
- **사용자 제안 3 (U3):** 채택된 후보라면 `candidates`에 둘 이유가 없다는 지적(“채택되었다면 candidates에 두는 이유가 없잖아?”). 후보 폴더는 채택 전 작업물만 둔다는 기준이다.
- **사용자 제안 4 (U4):** 후보를 `99_Archives`에 보내지 말고 지우거나 남긴다(“아카이브에 왜 보내?”, “그냥 삭제하세요”). 근거를 물은 뒤 AI가 철회했다. 12-04 정리에서도 미사용분은 바로 삭제했다.
- **사용자 제안 5 (U5):** 씬 스크립트·대사를 잘 보이는 위치에 둔다(“어디있는지 안보여.”, “잘 보이는 위치에 놔둬.”). 위치는 AI 후보 중 1번으로 정했다.
- **사용자 제안 6 (U6):** 샘플의 cc0 참조만 제거하고(“샘플 참조만 제거”), 이어서 `enemy_cc0_*` 두 폴더와 `adv_scene00`을 각각 지정해 삭제한다.
  - 이유: 후보에서 채택 여부가 불분명한 것은 정리 대상이다(U3의 연장). `adv_scene00`은 “만 삭제”로 범위를 제한했다.
- 제안 시각·출처: 위 인용 발언, 날짜 수준만 확인.

## 2. 사용자 제안 중 AI가 수용한 것

- U1 → 수용. 읽기 전용 조사 후 구조와 위험을 보고하고 이동 정리를 진행했다.
- U2 → 수용. AI가 문서 보정(A)을 먼저 제안했으나 사용자가 순서를 정정했고, 조사 → 이동·삭제 → `data/README.md` 갱신 순으로 진행했다.
- U3 → 수용. 채택 여부를 샘플 실행으로 확인한 뒤 cc0는 채택되지 않았음을 확인했다.
- U4 → 수용. `99_Archives` 근거가 AGENTS.md의 작업 공간 규칙을 프로젝트 내부에 넓게 적용한 AI의 오류임을 밝히고 철회했다(I3).
- U5 → 수용. `game/scenes/`로 이동했다.
- U6 → 수용. 참조 0건과 링크 0개를 확인한 뒤 삭제했다.

## 3. AI가 제안한 것

- **AI 제안 1 (A1):** 조사 결과와 함께 `README` 문서 보정(A)과 참조 조사(B)부터 진행한다. 위험이 낮다는 판단이었으나 U2로 정정됐다.
- **AI 제안 2 (A2):** 이동·정리안 — `tutorial_demos`를 `runtime/`으로, `references/` 낱장 png를 하위 폴더로, 빈 `runtime/upper_lower` 삭제, 참조 없는 `candidates/` 11개를 보관.
  - 이유·판단 근거: `tutorial_demos`는 `game/application.py:48`·`automate/tutorial_demo.py`가 읽는 런타임 데이터이고, 낱장 png는 참조 0건이었다. 보관 부분은 U4로 정정됐다.
- **AI 제안 3 (A3):** `candidates/`를 참조 기준으로 분류. 코드·샘플·작업본 JSON이 참조하는 폴더는 유지하고, 참조 없는 것만 정리 후보로 둔다.
- **AI 제안 4 (A4):** 대사 스크립트 위치 후보 — `game/scenes/`(추천) 또는 루트 `scenes/`. 이유는 `game/`에 `tutorial_map*.json`·`adv_voices.json` 같은 런타임 JSON이 이미 있다는 점.
- **AI 제안 5 (A5):** cc0 스프라이트의 사용 여부를 샘플 실행으로 확인하고, 안 쓰이면 샘플 참조를 떼는 방안.
- 제시 시각·출처: 대화 중 답변, 날짜 수준만 확인.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1 → 처음에는 수용(“응, A·B 진행”)했으나 곧 순서를 정정(U2). 문서 선행 부분은 거절.
- A2 → 명시 수용(“응, 진행해”). 단 `candidates/` 보관은 U4로 대체됐다.
- A3 → 분류에 따라 4개 삭제를 명시 수용(“ㅇㅇ 그냥 삭제하세요”). 삭제 지정이 없는 `mech_sketch`·`tutorial_*`와 참조가 있는 폴더는 **결정 보류**.
- A4 → 명시 수용(“응, 1번”).
- A5 → 명시 수용(“응, 확인해”).

## 5. 반영 후 발견한 문제

- **I1:** 첫 참조 검색이 `.gitignore`를 따라 `data/`·`Tools/*/workspace`·`automate/workspace` 안의 JSON을 못 봤다. AI가 검색 결과의 공백을 의심해 무시 규칙 없이 재검색했다.
- **I2:** AI가 ADV 자료가 4곳에 흩어져 있다고 잘못 판단했다. `source/adv`(원본), `runtime/adv`(오프닝 아트), `local/adv`(세이브), `candidates/adv_*`(후보)로 역할이 달랐다. AI가 정정했다.
- **I3:** AI가 `99_Archives` 규칙을 근거로 `data/99_Archives/`를 제안했다. 규칙은 작업 공간 단위의 구분이었다. 사용자의 질문으로 확인해 철회했다.
- **I4:** `catalog.*.json`의 `candidates/combo_rework_*`는 `data/candidates`가 아니라 `player_mesh/r01/candidates/` 하위 상대경로였다(오탐). 대상 폴더 존재 확인으로 구분했다.
- **I5:** 대사·씬 스크립트가 `docs/tutorial/`에 있어 사용자가 찾지 못했다. 게임이 읽는 런타임 데이터가 문서 폴더에 있었다. 사용자가 발견했다.
- **I6:** 삭제의 영향. `enemy_cc0_v1`을 입력으로 쓴 `automate/workspace/enemy_cc0_v1/`의 Unreal 요청은 재실행할 수 없다. `adv_scene00` 삭제로 SCENE 00 v33 빌더 원본이 없어졌다. AI가 삭제 전에 알렸다.

## 6. 사용자 해결 제안과 실제 해결 과정

- I3 ↔ U4: 아카이브 대신 삭제 또는 유지. 실제로 `data/99_Archives`를 만들지 않았고, 지정된 폴더만 삭제했다.
- I5 ↔ U5: 잘 보이는 위치로 이동. `game/scenes/`로 11개 JSON을 `git mv`하고 로더·테스트·문서 경로를 고쳤다. 줄거리 md 두 개와 대본 형식 안내는 `docs/tutorial/`에 남겼다.
- I6 ↔ U6: 사용자가 영향을 알고 삭제를 지시했다. 영향은 해결하지 않고 받아들였다.

## 7. AI 해결 제안과 실제 해결 과정

- I1 ↔ A3: 무시 규칙 없이 `rg --no-ignore`로 재검색하고 `data/runtime` 카탈로그·작업본 JSON의 참조를 집계했다.
- I2 ↔ A3: 역할별 표로 정정하고 `data/README.md`에 반영했다.
- I3 ↔ A2: 근거 오적용을 인정하고 남김/삭제 분류로 바꿨다. 삭제한 것은 `adv_scene_00`, `adv_backgrounds`, `enemy_humanoid_shock_bot`, `part_surface_20261119`, `enemy_cc0_v1`, `enemy_cc0_break_r1`, `adv_scene00`.
- I4 ↔ A3: `data/runtime/player_mesh/r01/candidates` 존재를 확인하고 실제 의존에서 제외했다.
- I6 ↔ A5: cc0 참조가 폴백 전용(`encounter_application.py:297-308`, `:321-330`)임을 코드와 파일 열기 기록으로 확인했다. 두 샘플 JSON에서 `candidates` 줄을 제거한 뒤 폴더를 삭제했다.
- 이동: `tutorial_demos` → `data/runtime/tutorial_demos`(코드 2줄·문서), `references/` 낱장 8개 → `back_weapon/`·`hud_ui/`, 빈 `runtime/upper_lower` 삭제.

## 확인 상태

- 삭제: `candidates/` 7개 폴더(약 3.1GB; `adv_scene00` 2.7GB 포함), 빈 폴더 1개. 삭제 전 링크 0개를 확인했다. Git 추적 밖이라 되돌릴 수 없다.
- 문서: `data/README.md`를 현재 구조로 갱신했다. `game/scenes/`·`tutorial_demos` 경로를 가리키는 문서 링크를 고쳤고, `Tools/adv_background/README.md`의 삭제된 후보 폴더 설명을 정정했다.
- 자동 검사: 씬 경로 관련 8개 모듈 83개 통과, `test_enemy_encounter` 35개 통과. 새 경로에서 캠페인(9씬)·`scene_00`·`TUTORIAL_DEMO_DIRECTORY` 로드를 확인했다.
- 실제 창: `combat_test_v1_5`·`enemy_roles_test`를 `--frames 240 --mute`로 실행해 정상 종료를 확인했다. 파일 열기 기록에서 `data/candidates` 접근은 0건이었다. 화면 캡처 대조와 직접 플레이는 하지 않았다.
- 미검증: 본편에서 ADV를 직접 재생하는 확인, 훈련 데모 팝업 화면, 240프레임을 넘는 장시간 실행에서의 폴백 동작.
- 결정 보류: `mech_sketch`, `tutorial_*` 5개 폴더의 유지·삭제. 참조가 있어 유지 중인 폴더는 `adv_scene01`, `enemy_concept`, `enemy_training_drone`, `mech_concept`, `player_mech_remodel`, `upper_lower_*` 2개.
- 커밋: `18e743f0`(`game/scenes` 이동), `00d55da1`(`tutorial_demos` 이동), `86853013`(`data/README`), `133a8d5b`(샘플 참조 제거), `14cf621f`(adv_background 안내), 이 기록의 커밋. 미푸시. `data/`는 Git 추적 대상이 아니라 이동·삭제는 커밋에 없다.
