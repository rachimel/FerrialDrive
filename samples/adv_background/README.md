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
python automate/run.py adv-background --scene samples/adv_background/basic_street/scene.json
python automate/run.py adv-background --scene samples/adv_background/basic_street/scene.json --until ground --width 480
```

## 확인할 결과

- 출력: `output/adv_background/basic_street/basic_street_v01.psd`, `_preview.png`, `_report.json`. 다시 실행하면 같은 판이라 멈춘다. 새로 만들려면 출력 폴더를 지우거나 `--out-dir`을 바꾼다.
- 보고서의 `check.ok`가 `true`(레이어 10개, 재개방 불일치 0, 병합 차이 0).
- PSD를 열면 `00 하늘`·`30 도로·보도`·`40 왼쪽 건물`·`90 조명` 그룹과 숨긴 `99 가이드`가 있다.
- `scene.json`에서 `sky` 패스를 빼도 나머지 레이어는 그대로 만들어진다.
- `--until ground`는 PSD 없이 `basic_street_v01_until_ground.png`만 저장한다.

샘플 출력은 `output/` 아래 재생성 가능한 결과이며 커밋하지 않는다.
