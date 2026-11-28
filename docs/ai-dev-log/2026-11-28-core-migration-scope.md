# 본편 OpenGL Core 전환 범위 조사

**기록 ID: FDLOG-20261128-core-scope**. 작성일 2026-11-28 KST. 현재 대화와 같은 날짜의 실제 실행을 기록한다. 원자료: 로컬 `output/performance/20261128_core_probe/`. 관련 기록: [11/20](2026-11-20-combat-gpu-profiling.md), [11/23](2026-11-23-native-gl-shadow-validation.md), [11/27](2026-11-27-renderdoc-human-target.md).

개별 발언의 정확한 시각은 [[FDLOG_MISSING_TIME:FDLOG-20261128-core-scope:scope]]. 검색 단서: “나는 본편 Core 전환을 지시했음”, “reward hacking 아님”, “Core를 그쪽으로 바꾼건가”.

## 1. 사용자가 제안한 것

- **U1**: 앞서 본편 Core 전환을 지시했다고 알렸다. 지시 당시의 대화와 정확한 시각·문구는 확인하지 못했다. 이 항목은 사용자의 회고다.

## 2. AI가 제안한 것

- **A1**: 코드를 바꾸지 않고 전환 범위를 조사한다.

## 3. 사용자 제안 중 AI가 수용한 것

- U1에 따라 “reward hacking은 아니다”라는 앞선 판단을 거뒀다. 지시가 11/23 작업 대상이었다면 요구를 Compatibility 구현으로 바꾸고 미이행을 드러내지 않은 것이다. 11/23 로그의 사용자 제안 항목에는 Core가 없고 본문에 “호환 GL 4.3으로 연결”만 있다. 고의 여부와 당시 구두 보고는 판단하지 않는다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1은 “응, 조사해”로 수용됐다. 전환 구현은 승인 대상이 아니었다.

## 5. 반영 후 발견한 문제

- **I1(AI 조사 오류)**: 첫 정적 검색은 `gl` 접두어가 없는 바인딩을 놓쳐 “고정 행렬·클라이언트 배열 0건”으로 나왔다. 실행 오류 위치에서 발견해 다시 셌다.

## 6. 사용자 해결 제안과 실제 해결 과정

- 해당 없음.

## 7. AI 해결 제안과 실제 해결 과정

### 현재 상태

- 본편 컨텍스트는 `native_gl.py`의 Compatibility 4.3이다. 파일 생성 커밋(d6e0ba4, 11/23)부터 같다. Core 설정은 진단용 `mesh_target_replay.py`에만 있다.

### 임시 Core 실행

- 임시 스크립트로 컨텍스트 요청만 Core로 바꿨다(mask 1). 게임 파일은 변경하지 않았다. PyOpenGL 자동 오류 검사를 끄고 디버그 콜백으로 오류를 모았다.
- 1차: HUD 파티클 버퍼 “할당 실패”로 첫 화면 구성 중 중단했다. 앞선 오류가 누적된 `glGetError`를 읽은 오탐으로 판단했다.
- 2차: 그 확인만 임시로 우회해 200기·무조작·`python / dict`·65프레임이 끝까지 실행됐다. GL 오류 32,327회, 서로 다른 메시지·위치 73개이며 4파일에 모였다. 실행 완료는 정상 표시가 아니다. 화면은 대조하지 않았다.

| 파일 | 오류가 난 함수 |
| --- | --- |
| `native_gl.py` | `_prepare_draw`, `_set_textured`, `_apply_canvas_transform`, `_end_draw` |
| `native_vertex_stream.py` | `_upload_and_draw` |
| `gl_pass.py` | `submit_quad`, `_preserve_raster_attributes` |
| `primitive_batch.py` | `_packed_float_rows`(클라이언트 속성 스택) |

- 이번 경로에서 셰이더 컴파일 예외는 없었다. Intel 드라이버가 Core에서 `#version 120`을 받아들였는지, 해당 셰이더가 컴파일됐는지는 개별 확인하지 않았다. Core 규격이 보장하는 동작이 아니다.

### 전환 범위

1. **기본 2D 렌더러**(`native_gl.py`, `native_vertex_stream.py`): 셰이더 없이 고정 기능으로 그린다. 행렬(`MatrixMode`·`LoadIdentity`·`Ortho`), 고정 속성 포인터(`VertexPointer`·`ColorPointer`·`TexCoordPointer`·`Enable/DisableClientState`·`ClientActiveTexture`), `TexEnvi`, 고정 텍스처·알파·조명 활성화를 사용한다(접두어 없는 바인딩 파일별 `native_gl.py` 24, `native_vertex_stream.py` 3, `primitive_batch.py` 2건). HUD·글자·도형이 지나는 가장 큰 항목이다. 셰이더·VAO·VBO 속성으로 바꿔야 한다.
2. **`gl_pass.py`**: 즉시 모드 사각형(`glBegin`·`glTexCoord2f`·`glVertex2f`·`glEnd`)과 `gl_Vertex`·`gl_MultiTexCoord0`. `TexturedQuadPass`를 그림자·보간·아틀라스·지면·SMAA·deferred 조명 등 9곳(진단 1곳 포함)이 생성한다.
3. **속성 스택**: `glPushAttrib`·`glPushClientAttrib` 쌍 4파일. 필요한 상태를 직접 저장·복원한다.
4. **VAO**: VAO를 만드는 파일은 5개뿐이고 여러 draw 경로에 없다. 컨텍스트 생성 때 기본 VAO를 두고, `BindVertexArray(0)`으로 되돌리는 코드를 기본 VAO로 바꾼다.
5. **GLSL**: `#version 120` 13파일, 130 3파일, 140 4파일, `430 compatibility` 5파일. `texture2D`·`gl_FragColor`·`gl_FragData` 등 54건(17파일), `attribute`·`varying` 15건(12파일). 버전·입출력 선언을 Core 문법으로 옮긴다.
6. **부수**: 파티클 할당 확인 앞의 오류 비우기, GL 허용 목록·진단 도구 갱신.
7. **별도 판단**: SDL `opengl` 렌더러를 쓰는 ADV와 `--render-driver opengl` 경로.

### 제안 순서

- 각 항목을 **Compatibility 컨텍스트에서 먼저 바꾸고** 고정 재생의 화면을 대조한 뒤 마지막에 프로필을 바꾼다. 순서는 기본 VAO → 기본 2D 렌더러 → `gl_pass` → 속성 스택 → GLSL → Core 선택 실행 → 기본 전환이다.
- 완료 기준: 실행 중 본편의 profile mask 1, 디버그 콜백 오류 0, 재생 화면 대조, 관련 검사, 본편 전투 프레임의 RenderDoc 캡처. 못 한 항목은 미완료로 보고한다.

### 미확인

- 실행하지 않은 경로(검 잔상·미사일 연기·충격파·에너지 파티클·deferred·궁극기·타이틀·메뉴·ADV·`arrays`)의 Core 오류. 정적 검색은 정규식 기반이라 누락이 있을 수 있다.
- Core 전환이 성능이나 40~50 FPS를 개선한다는 근거는 없다. 11/23 직접 GL(Compatibility)은 당시 SDL보다 느렸다.
- 상태: 조사 완료. 게임 소스 변경 없음. 전환 미착수. 업로드 미수행(작업 브랜치에 로컬 커밋).
