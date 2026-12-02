# ADV 배경 코어 시연

게임 에셋 없이 기본 도형으로 [ADV 배경 공통 코어](../../Tools/adv_background/README.md)를 시연한다.

## basic_street

| 패스 | 내용 |
| --- | --- |
| `sky` | 하늘 그러데이션. 다른 패스가 의존하지 않는 교체 가능한 층 |
| `ground` | 도로·보도 밑색과 연석선 |
| `buildings` | 왼쪽 건물 열. 건물마다 `ctx.rng("building_NN")`로 폭·높이·색을 정한다 |
| `light` | 쿨톤 그늘(도로, 곱하기)과 따뜻한 직사광(벽면, 곱하기) |
| `guide` | 숨김 가이드: 수평선과 소실점 투영선 |

## 실행 환경

numpy, Pillow, psd-tools(`Tools/adv_background/requirements.txt`). 프로젝트 루트에서 실행한다.

```powershell
python automate/run.py adv-plan --scene samples/adv_background/basic_street/scene.json --out output/adv_background/basic_street_plan.md
python automate/run.py adv-sketch --scene samples/adv_background/basic_street/scene.json --out-dir output/adv_background/basic_street_sketch
python automate/run.py adv-background --scene samples/adv_background/basic_street/scene.json
python automate/run.py adv-background --scene samples/adv_background/basic_street/scene.json --until ground --width 480
python automate/run.py adv-loop brief --scene samples/adv_background/basic_street/scene.json --pass buildings
python automate/run.py adv-loop packet --scene samples/adv_background/basic_street/scene.json --pass buildings --width 960
python automate/run.py adv-loop status --scene samples/adv_background/basic_street/scene.json
```

## 확인할 결과

- 계획서: `ok: true`, `plan.md` 6절에 공통 필수 13개 + 건물 입면·실외 건물 조건부(F4, F19) + 고유 X1.
- 검수 자료: `output/adv_background/basic_street_review/buildings/attempt_01/`의 `diff_map.png`에 빨강(구역 밖 변화)이 없고 `packet.json`의 `must_not_cover_pixels`가 0. 같은 폴더가 있으면 새로 만들지 않으므로 다시 시연할 때는 `basic_street_review`를 지운다.
- 밑그림: `_sheet.png`에 구도(빨강 `left_row`)·명암(건물 정면 직사광, 도로 바깥 지면 어두움)·합성 모의. 보고서에서 `left_row`의 `top_visible`이 `false`(눈높이 1.6m < 15m).

- 출력: `output/adv_background/basic_street/basic_street_v01.psd`, `_preview.png`, `_report.json`. 다시 실행하면 같은 판이라 멈춘다. 새로 만들려면 출력 폴더를 지우거나 `--out-dir`을 바꾼다.
- 보고서의 `check.ok`가 `true`(레이어 10개, 재개방 불일치 0, 병합 차이 0).
- PSD를 열면 `00 하늘`·`30 도로·보도`·`40 왼쪽 건물`·`90 조명` 그룹과 숨긴 `99 가이드`가 있다.
- `scene.json`에서 `sky` 패스를 빼도 나머지 레이어는 그대로 만들어진다.
- `--until ground`는 PSD 없이 `basic_street_v01_until_ground.png`만 저장한다.

샘플 출력은 `output/` 아래 재생성 가능한 결과이며 커밋하지 않는다.
