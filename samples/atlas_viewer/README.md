# 파츠 아틀라스 뷰어 시연

파란색과 주황색 기본 도형을 패킹한 아틀라스로 페이지 배치와 타일 참조를 확인한다. 입력 도형은 [독립 파츠 샘플](../unreal_pipeline/independent_parts/rectangles.json)을 사용한다.

Python, Pillow, NumPy와 Tk가 필요하다. 프로젝트 루트에서 실행한다.

```powershell
python automate/part_atlas.py --demo --output output/atlas_viewer_demo
python Tools/atlas_viewer/run.py output/atlas_viewer_demo/gpu/catalog.json
```

`demo` 모션의 방향 `0`에서 컬러 페이지의 사각형 배치를 확인한다. 타일을 클릭하면 `body` 또는 `lower_body`와 프레임 번호, 아틀라스 좌표를 표시한다. 채널에서 에너지 마스크, 깊이, 모션 벡터를 확인할 수 있다. 에너지 마스크는 발광이 없는 검은색 샘플이다.

실제 플레이어 데이터를 보려면 인자 없이 실행한다. 다른 품질이나 코덱의 페이지는 **카탈로그 열기**에서 해당 `catalog.json`을 선택한다. KTX2 컬러를 표시하려면 프로젝트의 `libktx`가 필요하다.
