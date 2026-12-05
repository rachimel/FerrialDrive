# 훈련 장면 직접 조작 벤치마크와 NumPy 시작 메모리

- **기록 ID:** `FDLOG-20261205-training-benchmark-scene`
- 대화 범위: 2026-12-05 KST. 작성 시각: 2026-12-05 21:50 KST. 개별 발언 시각은 미확인이다. [[FDLOG_MISSING_TIME:FDLOG-20261205-training-benchmark-scene:scope]] 검색 단서: `훈련이랑 컴뱃 선택할 수 있게`, `이거 때문일걸?`.
- **상태:** 구현·자동 검사·짧은 실제 창 실행 확인 완료. 사용자 직접 조작 보고서·커밋·업로드는 미수행.

## 1. 사용자가 제안한 것

- **사용자 제안 1 (U1):** 직접 조작 벤치마크에서 훈련과 컴뱃을 고를 수 있게 한다. 이유는 직접 밝히지 않았다. 앞선 발언은 `최적화의 시간이다`였다.
- **사용자 제안 2 (U2):** 2 GiB 상한에서 로딩이 죽는 원인으로 다른 세션의 조사 결과를 제시했다. 벤치가 본편의 BLAS 스레드 설정을 거치지 않고 NumPy를 처음 불러와 OpenBLAS가 작업 스레드마다 메모리를 예약한다는 내용이다.

## 2. 사용자 제안 중 AI가 수용한 것

- U1 → 수용. `훈련`을 본편 SCENE 04 맵 훈련(튜토리얼 플레이)으로 해석했다. AI의 해석 — 사용자 확인 전.
- U2 → 수용하고 범위를 넓혔다. 벤치만의 문제가 아니라 본편 import 경로에서도 같은 증상을 확인했다(I2).

## 3. AI가 제안한 것

- **AI 제안 1 (A1), 구현상 판단:** 2026-11-25에 정한 Combat Test 규약을 그대로 따른다. 벤치 엔진에 `--scenario training`·`--checkpoint`를 추가하고 튜토리얼 플레이에 `UNIT_TEST_SUPPORTS_HARDWARE_BENCHMARK`를 선언한다. 근거: `GameApplication`이 `EncounterApplication`의 하위 클래스라 같은 계측을 쓸 수 있다. [기존 규약](2026-11-25-combat-benchmark-checkbox-system-info.md)
- **AI 제안 2 (A2), 구현상 판단:** training 장면은 직접 조작만 받는다. 자동 입력·입력 재생은 교전 전용 초기화에 의존해 막았다.
- **AI 제안 3 (A3), 구현상 판단:** 계측 선택(`--no-instrumentation`) 처리를 벤치 엔진의 공통 함수로 옮겨 두 테스트가 같이 쓴다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1~A3 → 확인 대기. 구현 보고만 했다.

## 5. 반영 후 발견한 문제

- **I1:** 상세 계측 설치가 `EnemyEncounter._think`를 찾지 못해 실패했다. 적 이동을 배치 경로로 통합한 커밋(97428b29)에서 `_think`·`_move`가 삭제된 뒤 계측 목록이 남아 있었다. Runner 체크박스의 기본 실행(상세 계측)이 combat에서도 실패하는 상태였다. 구현 전부터 있던 문제다.
- **I2:** 기본 2 GiB 상한에서 훈련과 combat 30기 모두 로딩 중 커밋 2,044 MiB에서 종료됐다. 소형 4역할 AI 커밋(a533ddab)의 `enemy_roles.py`가 NumPy를 불러오는데, `enemy_encounter.py`에서 그 import가 BLAS 스레드 설정보다 앞에 있었다. 본편(`game.application`) import에서도 같은 순서였다. 구현 전부터 있던 문제다.

## 6. 사용자 해결 제안과 실제 해결 과정

- I2 ↔ U2: 사용자가 원인 가설을 제시했다. AI가 import 순서별 Private Bytes를 재서 확인했다. 24 논리 CPU 장치에서 `import numpy`만으로 +2,960 MiB, `OPENBLAS_NUM_THREADS=1`에서 +7 MiB였다.

## 7. AI 해결 제안과 실제 해결 과정

- I1 ↔ A: 계측 목록에서 삭제된 두 이름을 뺐다. 적 갱신은 기존 `update.enemies.advance`·`movement_step`으로 남는다.
- I2 ↔ A: `ferrial_drive/combat/__init__.py`에서 설정을 먼저 호출해 하위 모듈의 import 순서와 무관하게 했다. 본편·교전·이동 진입 모듈을 새 프로세스에서 불러 설정이 NumPy보다 먼저 걸리는지 보는 자동 검사를 추가했다. 수정 전 코드에서 이 검사가 실패하는 것을 확인했다.
- **확인 결과 (V1):** `import game.application`의 Private Bytes 증가 +2,997 MiB → +44 MiB. 2 GiB 상한·상세 계측·무음 90프레임 실행에서 훈련(TRAINING 02 시작)과 combat 30기가 `completed`로 끝났다. 로딩 후 Private Bytes는 훈련 1,064 MiB, combat 737 MiB였다. 관련 자동 검사 68개 통과(1개 건너뜀).
- **미검증:** 사용자 직접 조작의 장시간 실행, 훈련 완료·메뉴 종료 때의 보고서 저장, Runner 선택창의 실제 표시, 프레임 시간의 성능 해석. 90프레임 실행의 FPS·ms는 연결 확인용이며 성능 근거로 쓰지 않는다.
