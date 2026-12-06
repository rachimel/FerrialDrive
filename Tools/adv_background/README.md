# ADV 배경 공통 코어

ADV 정적 배경을 3D 좌표에서 계산해 레이어 PSD로 만드는 공통 모듈이다. 씬마다 다른 값은 `scene.json`, 씬 고유 형태는 패스 함수에 둔다. 그림체 기준은 [그림체 요구사항](../../docs/ai-asset-pipeline/art_style_requirements.md), 제작 경험과 개선 근거는 [SCENE 00 과정 분석](../../docs/ai-asset-pipeline/adv_background_scene00_review.md)을 따른다.

## 구성

| 파일 | 역할 |
| --- | --- |
| `camera.py` | `Camera`: 장면 (s 길 방향, l 가로, h 높이, m) → 출력 화소 투영, 근평면 클리핑, 소실점, 배율 보정(`blur`, `odd`) |
| `canvas.py` | `Canvas`: supersample 캔버스의 다각형·필압 선·윤곽, `LineStyle`(먹색·거리별 굵기), `rgba`, `quad` |
| `layers.py` | `LayerStack`: 레이어 목록, 띠 단위 병렬 합성, `tint`, 가이드 정렬, 단계 비교판. `Workers`: 순서와 무관한 계산만 맡는 스레드 |
| `seeds.py` | `element_rng(scene_id, element_id, salt)`: 요소 ID별 독립 난수 |
| `scene.py` | `scene.json` 읽기, `SceneContext`(패스 함수의 유일한 인자), 패스 import |
| `build.py` | 실행 진입점: 패스 실행 → 병합 → PSD·미리보기·보고서 저장 → 재개방 대조 |
| `psd_io.py` | 그룹 PSD 저장(그룹 통과 모드, 99 가이드 숨김, 병합 이미지 직접 기록)과 재개방 대조 |
| `plan.py` | 계획서(`scene.json`의 `plan`) 검사와 승인용 `plan.md` 출력. 필수 체크리스트는 요구사항 문서에서 읽는다 |
| `sketch.py` | 밑그림 게이트 자료: 요소 상자의 구도 선화·해 방향 명암·ADV 합성 모의·수치 보고 |
| `loop.py` | 패스 작화 반복: Sonnet 작업 지시서(`brief`), Opus 검수 자료(`packet`), 판정 기록(`record`), 정지 판정(`status`) |
| `check_psd_match.py` | 독립 검사: 두 PSD의 레이어 단위 대조 |
| `check_region_diff.py` | 독립 검사: 이전 판 대비 허용 구역 밖 화소 변화 보고·차이 지도 |
| `legacy.py` | SCENE 00 v33 빌더(exec 연쇄)를 코어 위에서 돌리는 호환 계층. 새 씬은 쓰지 않는다 |

모듈을 import해도 창이나 빌드가 시작되지 않는다. 빌드는 `build.py`를 실행할 때만 한다.

## scene.json

```json
{
  "scene_id": "basic_street",
  "version": 1,
  "output": {"dir": "out", "name": "{scene_id}_v{version:02d}"},
  "camera": {
    "base_size": [1920, 1080], "output_width": 1920, "supersample": 3,
    "focal_px": 1500.0, "center_px": [700.0, 560.0], "eye_m": 1.6,
    "yaw": {"atan": [400, 1500.0]},
    "zoom": {"k": 1.5, "pivot": [1050.0, 435.0], "target": [940.0, 345.0]},
    "near_m": 0.6
  },
  "line": {"ink": [42, 36, 44], "depth_bands": [[8, 4.6], [24, 2.5]], "far_width": 1.1},
  "threads": 4,
  "data": {},
  "passes": [{"id": "sky", "module": "passes.py", "function": "build_sky"}]
}
```

- 필수: `scene_id`, `version`, `camera`, `passes`. 상대 경로는 `scene.json` 폴더 기준이다.
- `camera`의 화소 값(`focal_px`, `center_px`, `zoom`)은 `base_size` 화면 기준이며 출력 배율 `output_width / base_width`를 곱한다. 출력 기준은 FHD(1920×1080)다. `yaw`는 라디안 수 또는 `{"atan": [가로, 초점]}`이다. `zoom`은 선택이다.
- `line.depth_bands`는 `[카메라 깊이 상한 m, 기준 화면 굵기 px]` 순서이며 그 이후는 `far_width`다.
- `data`는 패스가 읽는 씬 값(배치·색·광원)이다. 코드에 좌표를 박지 않고 여기에 둔다.
- `passes` 순서가 레이어 순서다. 하늘은 다른 패스가 의존하지 않는 별도 패스로 둔다.

## 제작 흐름과 사용자 게이트

| 단계 | 담당 | 도구 | 사용자 |
| --- | --- | --- | --- |
| 1. 계획서 | Opus 작성 | `adv-plan`: 빠진 항목·연결 오류 검사, `plan.md` 출력 | **게이트 1:** 계획서 승인 |
| 2. 밑그림 | Opus 작성·선행 검토 | `adv-sketch`: 구도·명암·게임 합성 모의·보고 | **게이트 2:** 밑그림 확인 |
| 3. 패스 작화 | Sonnet 제작, Opus 패스별 검수 | `adv-loop brief` → `adv-background --until` → `adv-loop packet` → `adv-loop record` | `adv-loop status`가 정지일 때만 |
| 4. 최종 | Opus 게임 합성 확인 | `adv-background`(PSD·보고서) | **게이트 3:** 최종 OK |

- 판은 저장한 PSD 판본으로 세며 배경 1개당 10판 이내다. 밑그림 이전 구도 시안은 세지 않는다.
- 같은 방식으로 2회 개선이 없거나, 10판에서 필수 항목이 남으면 멈추고 보고한다(`adv-loop status`가 판정).

## 패스 작화 반복 (`loop.py`)

Opus 세션이 패스마다 다음을 반복한다. Sonnet은 서브에이전트로 띄우고 작업 지시서를 그대로 넘긴다.

1. `adv-loop brief --pass X`: 수정 대상 함수, 그릴 요소(box·몸체·이유), 덮으면 안 되는 요소, 합격 기준, 용어, 금지, 지난 수정 요청, 실행 명령, 정지 조건, 보고 형식. 같은 방식이 한 번 실패했으면 다른 방식을 쓰라고 적는다.
2. Sonnet 작업 후 `adv-loop packet --pass X`: `before.png`(이전 패스까지)·`after.png`(이 패스까지)·`diff_map.png`·`game_mock.png`·`zoom_2x.png`·`checklist.md`·`packet.json`. 검수 폴더는 `scene.json`의 `review.dir`(기본 `review/`) 아래 `패스/attempt_NN`이다.
3. Opus가 `after.png`·`game_mock.png`를 실제 표시 크기로 보고 체크리스트를 판정한 뒤 `adv-loop record --verdict pass|fix|stop --approach 방식 --failed ID,ID --notes ...`.
4. `adv-loop status`: 패스별 시도·마지막 판정·같은 방식 연속 실패, 저장 판 수와 예산, 정지 신호. 정지면 종료 코드 2.

자동 표시: 변화가 담당 요소(`covers`, 선 여유 9px 확장) 밖에 있으면 비율을, 덮으면 안 되는 요소(`must_not_cover`) 위에 있으면 화소 수를 적는다. `covers`가 빈 패스(조명 등)는 전역 패스로 보고 구역 밖 검사를 하지 않는다. 변화는 색 차이(채널 최대 3 초과)로만 잡으므로 같은 색으로 덮인 곳은 변화 없음으로 나온다. 자동 표시는 판정 보조이며 외관 판단을 대신하지 않는다.

## 계획서 (`plan`)

`scene.json`에 둔다. 필수: `purpose`, `screen_role`(`beats`, `must_read`), `references`(출처·사용 조건·가져올 것/않을 것), `focus`(주 시선 요소 id), `sun`(`azimuth_deg` 0=+s 길 안쪽·90=+l 오른쪽, `elevation_deg`), `elements`, `pass_plan`, `terms`(추상어 정의). 선택: `conditions`(조건부 필수 범주: 파손·건물 입면·실외 건물·불·연기·인물), `scene_checks`(이 씬 고유 확인 항목), `palette`, `effects_realtime`, `budget_versions`(1~10), `open_questions`.

- `elements[]`: `id`, `kind`, `box`([s0, s1, l0, l1, h0, h1] m), `body`(붙는 몸체), `material`, `reason`(존재 이유), `connects`(연결 요소). 존재 이유가 없는 요소는 넣지 않는다.
- `pass_plan[]`: `pass`, `covers`(그리는 요소), `must_not_cover`(덮으면 안 되는 요소), `criteria`(합격 기준). 모든 패스와 모든 요소가 연결돼야 검사를 통과한다.
- `plan.md` 6절은 [요구사항](../../docs/ai-asset-pipeline/art_style_requirements.md) 필수 목록의 공통 항목 + `conditions` 조건부 + `scene_checks`다.

## 밑그림 (`sketch.py`)

패스를 실행하지 않고 `plan.elements`의 상자로 만든다. 출력은 `sketch/` 아래 `_composition`, `_values`, `_game_mock`, `_sheet` PNG와 `_report.json`이다.

- 구도: 요소 상자 선화와 ID, 수평선, 소실점 투영선. 주 시선 요소는 빨강.
- 명암(흑백): 해 방향에 따른 면 밝기와 지면 그림자. 상자끼리 드리우는 그림자는 계산하지 않는다.
- 게임 합성 모의: ADV 하단 그러데이션(기본 투명도 0%)과 글자 영역·대사 3줄 자리. 값은 `ferrial_drive/ui/adv_application.py`와 같고 자동 검사가 대조한다. 실제 게임 화면 캡처를 대신하지 않는다.
- 보고: 소실점·수평선, 요소별 화면 점유율·대화창 글자 영역 아래 비율·보이는 면(지붕 윗면 여부)·화면 잘림, 주 시선 요소의 점유 순위.

## 패스 함수 규약

```python
def build_buildings(ctx):          # ctx: SceneContext
    rng = ctx.rng("building_03")   # 요소마다 따로. 패스 단위 공유 난수를 쓰지 않는다
    face = ctx.canvas()
    face.poly(quad(-6.6, 2, 8, 0, 12), rgba((204, 196, 184)))
    ctx.add("40 왼쪽 건물", "벽 밑색", face, obj="left")
    ctx.shared["walls"] = ...      # 뒤 패스에 넘길 계산 결과
```

- `ctx.camera`, `ctx.style`, `ctx.data`, `ctx.layers`, `ctx.add`, `ctx.tint`, `ctx.canvas()`, `ctx.rng(id)`, `ctx.shared`, `ctx.workers`를 쓴다.
- 그룹 이름은 `NN 이름` 형식이며 `99`로 시작하면 숨김 가이드다. 혼합은 `normal`·`multiply`·`screen`만 받는다.
- 패스 모듈은 일반 import로 불러온다. 다른 패스 파일을 `exec`로 이어붙이지 않는다. 판본마다 파이썬 파일을 복사하지 않고 `version`과 Git으로 관리한다.

## 실행

```powershell
python automate/run.py adv-plan --scene samples/adv_background/basic_street/scene.json
python automate/run.py adv-sketch --scene samples/adv_background/basic_street/scene.json
python automate/run.py adv-background --scene samples/adv_background/basic_street/scene.json
python automate/run.py adv-background --scene 경로/scene.json --until buildings
```

| 옵션 | 내용 |
| --- | --- |
| `--until 패스id` | 그 패스까지만 실행하고 `이름_until_패스id.png`만 저장(중간 화면) |
| `--width` | 출력 가로 화소. 빠른 확인용 축소 |
| `--threads` | 합성·축소·대조 스레드 수 |
| `--out-dir` | 출력 폴더 |
| `--full-check` | psd-tools 재합성까지 대조(느림) |

출력: `이름.psd`, `이름_preview.png`, `이름_report.json`(패스별 레이어 수·시간, 재개방 대조, 해시). 같은 판 파일이 있으면 덮어쓰지 않고 멈춘다. 판을 올릴 때는 `scene.json`의 `version`을 올린다.

## 검사

```powershell
python Tools/adv_background/check_region_diff.py 이전_preview.png 새_preview.png --allow 1449,396,1485,423 --map 차이.png
python Tools/adv_background/check_psd_match.py 기준.psd 후보.psd
```

- `check_region_diff`: 국소 수정이 허용 구역만 바꿨는지 본다. 구역 밖 변화 비율이 `--max-outside-ratio`(기본 0)를 넘으면 실패다. 차이 지도는 구역 안 변화 초록, 밖 변화 빨강이다.
- `check_psd_match`: 리팩터링·코어 교체 뒤 레이어 단위 동일성을 본다.
- 자동 검사 통과는 외관 승인이 아니다. 판정은 [요구사항 등급](../../docs/ai-asset-pipeline/art_style_requirements.md)의 필수·권장을 실제 표시 크기에서 본다.

## 의존성

`numpy`, `Pillow`(루트 `requirements.txt`)와 `psd-tools==1.27.0`(`requirements.txt`, `requirements-tools.txt`에 포함). PSD 저장·대조에만 필요하며 `--until` 중간 화면은 psd-tools 없이 동작한다.

## SCENE 00과의 관계

- SCENE 00 v33 빌더(로컬 `data/candidates/adv_scene00/20261130_layers/`)는 exec 연쇄 구조였고 이 코어로 다시 쓰지 않았다. 2026-12-06에 이 후보 폴더를 삭제해 빌더 원본은 더 없다. 현행 배경 결과물은 `data/runtime/adv/`에 있다.
- 코어 검증(2026-12-02): v33 빌더 사본에서 정의부(카메라·캔버스·레이어·합성)와 저장부(PSD 쓰기·대조)만 `legacy.py`와 `psd_io.py`로 바꿔 실행했다. 원본 실행과 PSD가 바이트 단위로 같았다(242레이어, `check_psd_match` 불일치 0, 미리보기 해시 동일, 빌드 약 2분). 원본 폴더 파일은 수정하지 않았다.
- 요소 ID별 시드는 새 씬부터 쓴다. SCENE 00의 패스 단위 공유 난수는 그대로다.

## 시연

[basic_street 샘플](../../samples/adv_background/README.md)은 기본 도형만으로 하늘·지면·건물·조명·가이드 패스를 실행한다.
