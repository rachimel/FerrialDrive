# 밸런스 수치: 개발은 CSV, 배포는 JSON

- **기록 ID:** `FDLOG-20261201-balance-source`
- 대화 시각/범위: 하드코딩·매직넘버 점검 후속 대화. 개별 발언 시각 [[FDLOG_MISSING_TIME:FDLOG-20261201-balance-source:scope]] 검색 단서: “csv로 개발에서는 조정하고”.
- 기록 작성 시각: 2026-12-01 16:15 KST 이후.
- 근거: 같은 대화의 발언, `automate/balance_export.py`, `tests/automated/test_guard.py`.
- 상태: **반영·자동 검사**.

## 1. 사용자가 제안한 것

- **사용자 제안 1 (U1):** 개발에서는 CSV로 조정하고 배포에서는 JSON으로 처리한다.
  - 이유·판단 근거: [[FDLOG_MISSING_REASON:FDLOG-20261201-balance-source:U1]] 검색 단서: U1의 발언. 직전 맥락은 수치가 여러 곳에 있다는 점검이다.

## 2. 사용자 제안 중 AI가 수용한 것

- U1 → 수용. CSV를 편집 원본, JSON을 반영 결과로 둔다.

## 3. AI가 제안한 것

- 구현 전에 따로 확인받은 제안은 없다. 아래는 구현상 판단이며 사용자 확인 전이다.
  - `balance-export`로 달라진 숫자만 JSON에 반영해 기존 서식을 유지한다.
  - 기본 CSV 파일의 유무로 개발·배포를 구분한다. 배포 빌드 설정은 아직 없다.
  - CSV와 JSON이 같은지 자동 검사한다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- 해당 없음. 확인 전이다.

## 5. 반영 후 발견한 문제

- 해당 없음. 반영 후 확인된 문제는 아직 없다.

## 6. 사용자 해결 제안과 실제 해결 과정

- 해당 없음.

## 7. AI 해결 제안과 실제 해결 과정

- 해당 없음.

## 확인 상태

- 반영: `tonfa.reach_m`의 JSON 값을 본편에 적용하던 CSV 값 25로 맞췄다. 기존의 의도적 차이 허용 검사는 일치 검사로 바꿨다.
- 자동 검사: `.venv`에서 `test_guard`·`test_new_combat_actions`·`test_runner_presets` 74개 통과, `balance-export --check` 통과.
- 미검증: 직접 플레이, CSV를 제외한 배포 구성.
- 남은 일: 본편 설정 JSON은 아직 `samples/`에 있다. 코드의 수치 기본값도 남아 있다.
- 커밋·업로드: 하지 않았다.
