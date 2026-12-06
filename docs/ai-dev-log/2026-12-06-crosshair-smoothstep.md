# 크로스헤어 탄퍼짐 smoothstep 보간

- **기록 ID:** `FDLOG-20261206-crosshair-smoothstep`
- 대화 시각/범위: 2026-12-06 KST, 플레이어 피격 작업 직후 요청 한 건. 개별 발언 시각은 모른다 [[FDLOG_MISSING_TIME:FDLOG-20261206-crosshair-smoothstep:scope]]
- 기록 작성 시각: 2026-12-06 KST(분 단위 미기록)
- 근거: 사용자 발화 “조준할 때나 크로스헤어 이동할 때 smoothstep 보간 ㄱㄱ”, [UI 명세](../unit-tests/ui_unit_test.md).
- 상태: 구현·자동 검사 완료. 직접 플레이로 느낌 확인 미실시.

## 1. 사용자가 제안한 것

- **U1:** 조준·크로스헤어 이동에 smoothstep 보간 적용. 이유는 직접 밝히지 않음 [[FDLOG_MISSING_REASON:FDLOG-20261206-crosshair-smoothstep:U1]]

## 2. 사용자 제안 중 AI가 수용한 것

- U1 → 반영. 단 “이동”의 범위는 AI가 해석했다(아래 A1).

## 3. AI가 제안한 것

- **A1:** 크로스헤어 중심은 마우스 1:1로 두고, 조준·해제·무기 교체로 단번에 바뀌는 탄퍼짐(좌우 원호 간격)만 smoothstep으로 보간. 이유: 중심을 늦추면 실제 조준 방향과 어긋나 입력 지연이 생긴다. 조준 방향 자체는 이미 `AimFollow`가 지수 보간한다.
- **A2:** 기본 0.12초, `movement_config.json`의 `crosshair.spread_transition_seconds`.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1·A2 → 확인 대기 [[FDLOG_MISSING_ACCEPTANCE:FDLOG-20261206-crosshair-smoothstep:A1-A2]]

## 5. 반영 후 발견한 문제

- 없음(구현 중 검사 식 오류 한 건은 테스트 쪽 오류였고 수정).

## 6. 사용자 해결 제안과 실제 해결 과정

- 해당 없음.

## 7. AI 해결 제안과 실제 해결 과정

- 해당 없음.

## 확인 상태

- `SmoothedValue` 단위 검사 4건과 기존 크로스헤어·UI 검사 통과.
- 직접 플레이·0.12초의 체감·프레임 비용 미확인. 중심 위치 보간이 필요하면 별도 결정이 필요하다.
