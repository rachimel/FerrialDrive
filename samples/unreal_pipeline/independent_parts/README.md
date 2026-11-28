# 독립 파츠 보간·깊이 합성 수치 시연

직접 작성한 사각형 두 개가 움직이며 깊이 순서를 바꾼다. 실제 공통 CPU 보간·합성 함수를 사용한다. 게임 이미지·모델·Unreal 프로젝트가 필요하지 않다.

환경: Python 3.11+, NumPy 2.x, Pillow 11~13. 프로젝트 루트에서 실행한다.

```powershell
python automate/run.py unreal-part-demo --request samples/unreal_pipeline/independent_parts/rectangles.json --output output/independent_parts_demo
```

`phase_0.png`·`phase_1.png`에서는 파란 사각형이 겹친 영역의 앞에 있고, `phase_2.png`에서는 빨간 사각형이 앞으로 나온다. `report.json`은 지정한 픽셀의 색상 검사를 기록한다. 재실행은 새 출력 경로를 사용하며 샘플 원본은 수정하지 않는다.

이 시연은 숫자 입력의 CPU 기준 구현을 확인한다. 네이티브 MRQ 캡처·EXR 변환·메카 파지·혼합 방향·게임 셰이더·실시간 성능을 검증하지 않는다. 실제 출력 명령과 제한은 [제작 안내](../../../docs/ai-asset-pipeline/unreal_pipeline.md#독립-파츠-모션-출력)를 따른다.

## 실제 GPU 경로 시연

같은 사각형 입력에서 게임용 패킹·벡터·깊이 데이터를 준비하고 실제 Pico2D OpenGL 셰이더를 CPU 기준과 비교한다. Pico2D·SDL OpenGL 환경이 추가로 필요하다. 게임 에셋이나 Unreal은 필요하지 않다.

```powershell
python automate/run.py part-atlas --demo --output output/independent_parts_gpu_demo
python automate/run.py part-gpu-check --catalog output/independent_parts_gpu_demo/gpu/catalog.json --output output/independent_parts_gpu_check
```

`quality.json`과 CPU/GPU 비교 PNG를 확인한다. 새 출력 경로를 사용한다. 이 검사는 기본 도형의 보간·깊이 순서·색상 합성을 검증하며 실제 메카·게임 전체 성능의 검증과는 구분한다. [메카 시험 범위](../../../docs/unit-tests/independent_part_composition.md)를 따른다.

같은 도형을 30fps SDL 호환 시트로 패킹할 수 있다. 본체·그림자 PNG와 두 레이어의 기준점을 가진 `mech.json`이 생성된다.

```powershell
python automate/run.py player-atlas-sheets --demo --output output/player_atlas_sheets_demo
```
