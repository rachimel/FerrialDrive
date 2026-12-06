# 조작 데모 팝업 등장·퇴장과 전 단계 영상 수업

- **기록 ID:** `FDLOG-20261206-lesson-popup-motion`
- 대화 범위: 2026-12-06 KST. 작성 시각: 2026-12-06 KST(시·분 미확인). 개별 발언 시각은 미확인이다. [[FDLOG_MISSING_TIME:FDLOG-20261206-lesson-popup-motion:scope]] 검색 단서: `조작 팝업 나올시 등장과 퇴장 애니메이션`, `key_prompt는 제거`, `수업 먼저 만들기`.
- **상태:** 구현·자동 검사·실제 창 검사·프레임 캡처 확인 완료. 사용자 직접 플레이·연출 체감 승인, SCENE 05 실제 진행에서의 Overdrive 수업은 미확인.

## 1. 사용자가 제안한 것

- **사용자 제안 1 (U1):** 조작 팝업이 나올 때 등장·퇴장 애니메이션을 추가하고 시안을 보여 달라고 했다.
- **사용자 제안 2 (U2):** 대상은 구버전 조작 안내가 아니라 영상 시연 팝업이라고 정정했다.
- **사용자 제안 3 (U3):** 시안 중 B안(위에서 내려옴 + 행 순차)을 골랐다.
- **사용자 제안 4 (U4):** `key_prompt`를 제거하고 모두 영상 시연으로 대체하자고 했다.
- **사용자 제안 5 (U5):** 영상 수업이 없는 단계가 있다는 보고를 받고 "수업 먼저 만들기"를 골랐다.

## 2. 사용자 제안 중 AI가 수용한 것

- U2: 대상을 `lesson_popup.py`의 큰 데모 모달과 연습 카드로 바꾸고 시안을 다시 만들었다. 이유·의도는 직접 제시되지 않았다. [[FDLOG_MISSING_REASON:FDLOG-20261206-lesson-popup-motion:U2]] 검색 단서: `구버전으로 얘기하고 있음`.
- U3: B안을 실제 코드로 구현했다.
- U4: 수업이 없던 여섯 단계(`move`·`melee`·`guard`·`counter`·`assault`·`overdrive`)가 있어 바로 지우면 안내가 사라진다고 보고했고, U5의 순서(수업 먼저)에 따라 수업을 만든 뒤 `key_prompt.py`·`key_hints`를 제거했다.
- U5: 수업 여섯 개와 영상을 먼저 만들었다.

## 3. AI가 제안한 것

- **AI 제안 1 (A1):** 등장·퇴장 3안. A 확대+페이드(공통 `PopupMotion` 재사용), B 위에서 내려옴+행 순차, C 상단선 펼침+세로 열림. 추천은 B였다(A는 약하고 C는 전투 중 산만하다는 판단).
- **AI 제안 2 (A2):** 여섯 단계 수업 설계안(수업·붙는 목표·해낸 동작 판정·새 훅).
- **AI 제안 3 (A3):** Overdrive는 붙일 목표가 없어 SCENE 05 첫 웨이브 `wave_assault`에 걸고, 그 자리에서 해낼 수 없으므로 연습 카드는 남기지 않는다(`card: false`).

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1: U3에서 B안을 골랐다. 시안 확인 뒤 "애니메이션은 괜찮음"이라고 했다.
- A2: 설계안 제시 직후 "ㅇㅇ 일단 괜찮은데"라는 응답이 있었으나 대상이 A2인지 시안인지 확정할 근거가 부족하다. [[FDLOG_MISSING_ACCEPTANCE:FDLOG-20261206-lesson-popup-motion:A2]] 검색 단서: `일단 괜찮은데`.
- A3: 사용자 응답 없음. 추천안을 기본으로 구현했다(구현상 판단). 확인 대기.

## 5. 반영 후 발견한 문제

- **I1 — 사용자 지적:** AI가 대상을 구버전 `key_prompt`로 잘못 잡았다.
- **I2 — 반영 중 AI 발견(구현 전부터 있던 문제):** 기반 클래스의 `guard_player_damage`가 `direction` 인자를 받는데 `game/application.py`의 훈련용 오버라이드는 받지 않아, 가드 녹화 중 `TypeError`가 났다. 훈련 중 가드로 맞으면 실제 게임에서도 같은 오류가 난다.
- **I3 — 반영 중 AI 발견:** 카운터 영상의 첫 녹화에서 전환이 드론 타격 뒤(active 구간 시작)라 카운터가 성립하지 않았다.
- **I4 — 반영 중 AI 발견:** 녹화기의 공격 입력은 마우스 이벤트를 거치지 않아 근접 타격 판정 표시(`_training_attacked`)가 서지 않았다. 녹화기 한정이다.
- **I5 — 반영 후 AI 발견:** 수업이 늘어 기존 검사 둘이 깨졌다. 수업 없는 목표 예시로 `move_marker`를 쓰던 검사, 그리고 가드 수업 모달이 교전을 멈춰 드론 공격을 못 받는 실제 창 검사.
- **I6 — 반영 중 AI 발견:** 큰 팝업이 끝나는 프레임의 시간이 카드 등장 시계에 더해져 카드가 0.16초 늦게 출발했다.

## 6. 사용자 해결 제안과 실제 해결 과정

- I1: U2(정정)가 곧 해결 지시였다. 시안을 `lesson_popup_motion.html`로 다시 만들었다.
- I2~I6: 해당 사용자 제안 없음.

## 7. AI 해결 제안과 실제 해결 과정

- U1·U2·U3 ↔ A1: `ui/lesson_motion.py`를 새로 만들어 등장·퇴장 진행을 시간만 받는 순수 로직으로 두고, `lesson_popup.py`의 두 그리기 함수가 요소별 (투명도, x·y 이동)을 적용하게 했다. 등장은 암막 → 번호판·제목 판(왼쪽) → 영상 면·설명·키 줄(줄마다 0.06초)·확인 버튼 순서로 약 0.8초, 퇴장은 모두 함께 위로 12px 오르며 0.2초다. 카드는 오른쪽에서 들어와 오른쪽으로 빠진다. 큰 팝업이 나간 뒤 카드가 들어오고 `H` 재오픈은 반대다. 시계는 기존 연출 시계(`_marker_seconds`)를 쓴다(구현상 판단). 시간 상수는 모듈 상단에 있고 설정 JSON으로는 옮기지 않았다.
- U4·U5 ↔ A2·A3: `tutorial_map_training.json`에 수업 6개를 추가하고 목표에 연결했다(이동 `move_marker`, 근접 `melee_targets`, 가드 `guard_block`, 카운터 `counter`, Assault `break_assault`, Overdrive `wave_assault`). 번호는 설정 순서라 진행 순서(이동·대시·부스트·사격·근접·가드·카운터·Assault·Overdrive)로 배치했다. 해낸 동작 훅은 `game/application.py`에 근접 타격·무기 전환·Overdrive 발동(`perform_hud_action`)·가드 토글·카운터·Assault로 추가했다. 수업에 `card: false` 옵션을 더했다. `automate/tutorial_demo.py`에 영상 여섯 개(총 8개)를 추가해 녹화했다. 이후 `key_prompt.py`·`key_hints`·관련 호출·`load_training_key_hints`를 제거했다. `MOUSE_SIZE`는 `lesson_popup.py`로 옮겼고 `show_key_hints`(사용키 표시)는 다른 기능이라 건드리지 않았다.
- I2: 오버라이드에 `direction=None`을 받아 기반으로 넘기게 했다.
- I3: 카운터 전환을 타격 예고가 끝나기 0.2초 전(`COUNTER_LEAD_SECONDS`)으로 앞당겼다. 재녹화에서 `counter` 기록과 목표 완료를 확인했다.
- I4: 녹화기가 공격 입력 때 같은 표시를 세운다. 재녹화에서 `melee` 기록을 확인했다.
- I5: 수업 없는 목표 검사는 `arena_entry`로 바꿨고, 실제 창 검사에 수업 모달을 확인해 닫는 단계를 넣었다.
- I6: 큰 팝업이 보이던 프레임의 시간은 카드에 주지 않는다. 새 검사가 발견했다.
- 확인: 자동 검사 `test_lesson_motion`(10개)·`test_training_lessons`·`test_level_training_run`·`test_training_director`·`test_guard_field` 통과, 실제 창 검사 `test_game_training_entry` 11개 통과. 영상 8개를 새로 녹화해 프레임을 직접 열어 의도한 동작을 확인했다. 녹화 중 해낸 동작 기록이 `move`·`melee`(`swap`·`melee`)·`guard`·`counter`·`assault`·`overdrive`로 나왔고 가드·카운터·Assault 목표는 완료됐다. 실제 창에서 가드 수업의 등장·퇴장·카드 전환·`H` 재오픈·카드 퇴장을 프레임 캡처로 확인했다. 영상 제작 도구는 `output/mockups/`의 시안 HTML 두 개(Git 제외)를 임시로 썼다.
- 미확인: 사람의 직접 플레이와 연출 체감, SCENE 05에서 Overdrive 수업이 실제로 뜨는지(수업 구성만 검사), 가드 외 수업 팝업의 등장 캡처, 영어 문구, 가드 시안의 시간 값 조정 여부.
- 남은 점: 영상은 AI 생성 모델이 찍혀 `data/tutorial_demos/`에 두며 Git에 넣지 않는다. 기체·효과가 바뀌면 다시 녹화한다. Overdrive 영상의 STANDBY 구간은 화면 변화가 약하다.
