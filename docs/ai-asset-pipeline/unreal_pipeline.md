# Unreal 제작과 게임용 메시·아틀라스 인계

## 현행 경로

공통 제작은 **Blender 모델링·UV·재질 → 리그 없는 FBX 형상 인계 → Unreal 새 리깅·애니메이션 → 전체 동작 검수** 순서다. 게임용 출력은 대상에 따라 다음 경로를 사용한다.

- **플레이어**는 Unreal에서 glTF 스킨 메시와 AnimSequence를 내보낸다. 메시 카탈로그와 전투 메타데이터를 FDrive에 연결해 Pico2D의 직접 OpenGL 경로에서 GPU 스키닝으로 표시한다.
- **적과 2D 에셋**은 Unreal에서 PNG 파츠와 JSON을 프리렌더한다. 출력 규격에 따라 Asset Tool에서 RGBA 시트로 조립하거나 독립 PBR 파츠를 패킹해 Pico2D에서 재생한다.

| 담당 | 책임 |
| --- | --- |
| Blender | 형상·UV·재질 원본. 모델 원본 `.blend`는 보존한다. |
| Unreal | 새 골격·웨이트·제어점·동작·3D 부착·파지, 플레이어 glTF 내보내기, 2D 프리렌더 |
| Asset Tool | RGBA 프레임 가져오기·시트 패킹·파츠 상태·레이어 순서·프레임별 순서·2D 미리보기·메카 출력 |
| Pico2D·FDrive | 플레이어 메시 스키닝·합성, 적 아틀라스 로딩·재생. Unreal은 제작 환경에서 사용한다. |

기존 Blender 리그·본·웨이트·Constraint는 새 리그에 재사용하지 않는다. FBX는 모델 형상 교환용이다.

## 플레이어 glTF 출력과 연결

1. 편집용 Unreal 프로젝트와 저장된 `SkeletalMesh`·`AnimSequence`를 보존한다. 본체·무장·동작의 골격과 바인드 행렬, 파지·장착 기준을 확인한다.
2. `python automate/run.py unreal-units --unreal UnrealEditor.exe --project 프로젝트.uproject --request 요청.json`으로 `operation=runtime_mesh_export` 요청을 실행한다. `assets`는 출력 ID와 저장된 Unreal 에셋 경로의 대응이다. glTF Exporter를 활성화하고 `output/` 아래 새 경로와 `report` 경로를 지정한다. 보고서에서 삼각형·스킨·재질·동작 채널을 확인한다.
3. glTF와 상대 참조 `.bin`·재질 텍스처를 `data/runtime/player_mesh/`의 후보 폴더에 함께 둔다. `catalog.json`에 `meshes.player`, `meshes.akimbo`, `meshes.back`, `meshes.missile` 배열과 `motions`의 게임 동작별 glTF 경로를 연결한다. `upper_lower.runtime_mesh`는 이 카탈로그, `upper_lower.mesh_gameplay`는 전투 메타데이터 폴더를 가리킨다.
4. 검날·총구·접지·장착점과 동작 시각을 Unreal에서 검수한 동작에 맞춰 확인한다. 전투 메타데이터 폴더에는 `metadata.json`, `attachments.json`, 검날·총구·접지 등의 추적 파일과 `lighting.json`이 참조하는 환경 파일을 함께 둔다. `player-mesh-metadata`는 기존 PBR 카탈로그의 시간·범위·추적값을 옮기는 이관 도구다.
5. 훈련장에서 전체 동작, 혼합 방향, 무장 전환, 접지·검 궤적, 자체·지면 그림자를 실제 표시 크기로 확인한다. 저폴리 후보는 같은 골격·동작과 텍스처 해상도로 원본과 비교한다. 기본 형상 반영은 승인된 후보에 적용한다. [실행·카탈로그 규약](../rendering.md#플레이어-메시와-적-아틀라스) · [자동화](../../automate/README.md) · [비교 실행](../../tests/README.md)

## 공통 표면 이관

기존 Blender 리그 제외는 표면 정보의 폐기를 뜻하지 않는다. Blender 원본의 형상·부품 ID·기존 UV·재질 슬롯·텍스처·표면 마스크·에너지 마스크는 보존한다. FBX의 복잡한 Blender 노드 변환과 텍스처 자동 연결을 보장하지 않으므로 실제로 저장된 Unreal 재질/텍스처와 재로딩 표시까지 확인한다.

`automate/unreal/model_source.py`의 `inspect_surface`는 이미지 경로·패킹·색 공간·UV·노드 연결·광원/환경광을 조사한다. `surface_source.py`는 원본을 저장하지 않고 이관 후보의 새 UV0에 최종 색·거칠기·금속성·노멀·에너지 마스크·코팅 값을 베이크하며 기존 UV도 유지한다. 절차적 표면과 높이/범프 보정은 노멀에 포함한다. 원본 텍스처와 마스크는 별도로 계속 보존한다. `surface_assets.py`는 새 Unreal 경로에 이미지를 가져와 색상은 sRGB, 수치/마스크는 비색상, 노멀은 Normal Map 설정으로 연결하고, 형상 위치·크기와 재질 슬롯을 대조한다. 기존 Skeleton을 사용하는 새 표면 후보에서 애니메이션을 재사용한다.

### 2D 프리렌더의 표면 채널

적과 2D 파츠는 Unreal에서 재질을 적용한 상태로 프리렌더한다. 에너지 마스크는 무조명 전용 재질/장면에서 같은 포즈·카메라·캔버스로 별도 출력하고 `energy_mask` 시트로 인계한다. 표면 마스크가 제어한 결과는 PBR/코팅 베이크에 포함되고 원본 RGB 마스크는 Blender 원본과 이미지에 보존한다.

런타임 코팅은 완료한 PBR 캡처를 재사용한다. `unreal-part-render` 요청에 `capture_coat: true`, 기존 `prepared_capture`, 새 `workspace`·`output`·`asset_root`를 지정한다. `parts`에는 원본 코팅 강도가 0보다 큰 파츠를 넣는다. Unreal GBuffer의 Clear Coat와 Clear Coat Roughness를 같은 정방향 포즈로 캡처한다. `unreal-coat-pack --native 기존/캡처 --capture 새/코팅캡처 --profiles 런타임/품질폴더 --coverage 범위.json`은 원본과 같은 피사체 알파 및 표본 수를 확인하고 세 품질 카탈로그에 RG8 코팅 페이지를 연결한다. 범위 JSON은 전체 파츠 이름과 원본 코팅 강도 최댓값을 대응한다.

일부 파츠의 포즈를 수정한 PBR 캡처는 `reuse_surface_capture`로 완료한 원본을 참조할 수 있다. 카메라·재질 조건, 출력 표본 시각, 메시와 조상 본을 포함한 저장 애니메이션 키가 일치하는 파츠를 재사용한다. WorldPosition 보정에 쓰는 대표 파츠는 새로 렌더한다. `provenance.json`에서 실제 재사용 파츠를 확인한다. `unreal-part-convert --reuse-converted`는 그 캡처의 변환본을 지정하고 원본 해시와 카메라·깊이 기준을 다시 대조한다. 재사용 파츠의 코팅은 원래 정방향 캡처 시퀀스에서 읽어 새 패킹 자료의 알파와 대조한다.

광원 위치·방향·크기·색, 환경광과 노출/색 관리 기준을 함께 기록한다. Blender의 W와 Unreal의 광도 단위는 직접 동등하지 않으므로 이관 초기값과 실제 외관 대조/보정 완료를 구분한다. 기본 재질·임시 방향광을 쓴 검토 결과는 자세 진단용이며 원래 외관을 복원한 최종 렌더가 아니다.

### 광원 위치 변환

현재 형상 인계의 축 규약은 Blender 미터 좌표 `(x,y,z)` → Unreal 센티미터 좌표 `(100x,-100y,100z)`다. 모델 루트의 월드 변환을 형상에서 제거한 경우 광원에도 같은 역변환을 먼저 적용한다.

`p_UE = 100 × diag(1,-1,1) × xyz(inverse(M_root) × [p_Blender,1])`

`M_root`는 인계 전 모델 루트의 월드 행렬이다. 원점·회전이 같고 균일 배율만 `s`이면 `(100x/s,-100y/s,100z/s)`로 줄어든다. 역방향은 Unreal 좌표의 단위·Y축을 되돌린 뒤 `M_root`를 곱한다. 다른 FBX 축 프리셋을 쓰면 해당 프리셋의 기저 변환을 사용한다. 회전은 Euler 값의 부호만 임의로 바꾸지 않고 방향 벡터를 같은 기저로 변환한다.

루트 역변환은 `lighting_transfer.normalize_lights`, 축·센티미터 변환은 `render_units.py`가 담당한다. Unreal 기준에서 조명 위치를 수정하면 요청에도 해당 좌표를 반영한다. 이 위치 변환을 노출·광도·색상의 완전한 일치로 확대하지 않는다. 조명 범위가 모델까지 닿는지도 별도로 확인한다.

## 2D 프리렌더와 파츠 경계

리그·손/무기 부착·3D 위치·파지·가림 관계는 Unreal에서 유지한다. 툴에서 새 3D 리그나 조명을 만들지 않는다. 출력 단위는 본체·손/무기·수납부·그림자·에너지 마스크 등 실제 조립 단위다. 모델의 작은 장식을 모두 개별 이미지로 출력하는 규칙이 아니다.

새 보간 출력의 제작 방향은 **파츠별 색상·양방향 모션 벡터 프리렌더 → 파츠별 보간 → 가림을 반영한 합성**이다. 독립 캡처 후보는 다른 파츠의 색상을 숨겨 전체 표면을 확보하고 깊이를 함께 출력한다. CPU 기준 구현에서 파츠마다 색상·깊이를 함께 보간한 뒤 픽셀별 깊이 순서로 합성한다. 색상·에너지 마스크·벡터의 시간·카메라·좌표·기준점을 맞춘다. 게임의 기존 Stencil Layers·전신 아틀라스 재생을 이 구조의 연결 완료로 간주하지 않는다. 현재 게임 지원 범위는 [프레임 보간](../unit-tests/frame_interpolation.md)을 따른다.

장비 조합의 재사용 단위는 **무기를 제외한 상체·하체와 좌우 장착무기 각각**으로 분리한다. 손에 든 무기와 슬롯에 수납·전개된 무기를 본체 색상에 미리 합치지 않는다. 무기별 색상·에너지 마스크·양방향 벡터를 독립 출력하고, 원본 부착 선언·파츠별 상/하체 추종 공간·손/슬롯/무기 본 기준점을 기록한다. 무기 ID·사용 손·장착 슬롯·파지/수납/전개 상태의 게임용 최종 규약은 별도 연결 대상이다. 좌우는 메카 자신의 기준이며 수납은 오른손 무기→왼쪽 슬롯, 왼손 무기→오른쪽 슬롯이다. 무기 종류로 좌우를 고정하지 않는다. 다른 손·슬롯의 출력을 단순 반전해서 재사용할 수 있다고 가정하지 않는다.

같은 기체의 상부·하부 동작은 공통으로 재사용한다. 공통 동작과 조합별 동작을 구분하고 같은 동작을 무기 조합마다 중복 제작하지 않는다. 실제 출력의 상하체 경계·공유 피봇·허리 연결·프레임과 가림 관계를 확인한 조합을 사용한다. 파츠가 분리돼 있다는 사실만으로 서로 다른 자세의 이미지 조합까지 검증됐다고 간주하지 않는다.

Unreal Actor Layer에 출력 단위를 부여하고 Movie Render Queue의 Stencil Clip Layers로 출력한다. `unreal-units`가 부품 목록을 출력 단위별 Skeletal Mesh와 Actor로 구성한다. 모든 단위는 기존 Unreal Skeleton을 공유하며 숨긴 전체 메시 `PoseMaster`를 Leader Pose로 따른다. 전체 메시 하나가 숨김 그림자를 투사하고 분리 메시의 중복 그림자는 끈다. 공유 골격의 동일 포즈와 같은 카메라·크기·프레임·기준점을 사용한다. 수동으로 파츠를 숨기며 따로 찍는 방식으로 그림자·반사가 유지됐다고 가정하지 않는다.

현재 파츠 정합 프리셋은 자동 노출·블룸·모션블러와 다중 픽셀 후처리를 끄고 공간/시간 샘플을 각각 1로 사용한다. 자동 노출을 유지한 레이어는 색상이 달라질 수 있다. 최종 안티앨리어싱 품질을 변경하면 전체 참조와 재합성을 다시 비교한다. Alpha Output과 Custom Depth-Stencil Pass의 Enabled with Stencil 설정이 필요하다.

레이어의 알파·가림 결과는 해당 3D 조합에 종속된다. 가려진 부분까지 복원되는 범용 교체 이미지가 아니다. 장비 교체로 3D 가림·그림자·파지가 달라지면 Unreal에서 그 조합을 다시 출력한다. 지면 그림자는 아래 전용 패스로 출력한다. 본체 표면의 자체 음영은 색상 이미지에 유지한다. 에너지 마스크의 별도 출력은 표면 이관 후보에서 확인하며, 기본 형상 진단 결과와 구분한다.

## 출력 단위 제작

`python automate/run.py unreal-units --unreal UnrealEditor.exe --project 프로젝트.uproject --request 분리요청.json`으로 전용 작업 프로세스에서 생성한다. 현재 사용자 에디터를 조작하지 않는다.

분리 요청은 프로젝트 루트 기준 `rig_plan`(부품의 `id/asset/bone`), 기존 Unreal `source_mesh`, `groups={출력ID:[부품ID]}`, 새 `/Game/MechLab/RenderUnits_*`의 `asset_root`, `size`, `camera={position,target,width_cm}`, 새 `automate/workspace/`의 `report`를 받는다. 부품 누락·중복·빈 그룹을 거부한다. 출력 Mesh마다 전체 본 이름과 순서를 확인한다. `reuse_mesh_root`는 같은 Skeleton의 이미 생성한 분리 메시를 재사용할 때만 사용한다.

`animation`에는 같은 Skeleton의 저장된 AnimSequence를 지정한다. 생략하면 Rest Pose다. `validation_motion=true`일 때만 손목 진단 동작을 생성하며 `animation`과 함께 사용할 수 없다. `frame_count`는 1~12(기본 2), 표시 속도는 12fps다. `MAP_Render/LS_Render`와 분리 전 비교용 `MAP_Reference/LS_Reference`를 별도로 생성하고 기존 경로를 덮어쓰지 않는다. 사용자의 제작용 FK/Control Rig 키를 수정하지 않는다.

출력 단위는 제작 입력의 `groups`로 정한다. 기존 Head 분리 Stencil 후보는 9개 색상 레이어를 사용하며, 상·하체 독립 모션 후보는 아래의 10개 단위를 사용한다. 각 단위에 같은 프레임·기준점의 에너지 마스크를 연결하고 지면 그림자는 별도 파츠로 다룬다. 분리는 새 출력 후보에 적용하며 원본 리그를 보존한다. 이 규격과 활성 게임 Atlas 교체·장비 조합 공유의 완료 상태는 구분한다.

## 독립 파츠 모션 출력

`unreal-part-render`는 전용 Unreal worker에서 저장된 AnimSequence의 원래 키·길이·부착 자세를 재사용한다. 요청은 `source_request`(기존 자세 표 제작 요청), `motions`, `directions`(0~7), 새 `workspace`, 새 `/Game/MechLab/RenderUnits_*`의 `asset_root`, 새 `output`을 받는다. 기본 표본 속도는 24 FPS이며 12·24·30·48 FPS를 지정할 수 있다. 원본 재생 시간과 양 끝 자세를 유지하며 끝점이 표본 시각에 맞는 동작을 받는다.

`split_back_weapon: true`에서 Body의 `subarm` 도킹 암을 독립 `back_weapon`으로 출력한다. 멀티미사일 포드는 현재 플레이어의 제작 입력과 훈련장 장착·발사 경로에 포함되지 않는다.

`split_arms: true`에서 Body의 좌·우 어깨, 상박, 하박을 `left_arm`과 `right_arm`으로 출력한다. 손은 `left_hand`·`right_hand`를 사용한다. 두 분리를 함께 적용하면 현재 플레이어 출력은 총 13파츠다.

```powershell
python automate/run.py unreal-part-render --unreal UnrealEditor.exe --project 프로젝트.uproject --request 독립출력.json --timeout 7200
python automate/run.py unreal-part-convert --source output/독립렌더 --output data/candidates/독립파츠/attack_30
python automate/run.py unreal-part-review --catalog data/candidates/독립파츠/part_catalog.json --capture output/독립렌더 --output output/독립검사 --intermediates
python automate/run.py unreal-part-catalog --validate data/candidates/독립파츠/part_catalog.json --output output/독립검사/파일검증.json
```

- 기존 분리 Mesh의 출력 단위를 재사용한다. 현행 상·하체 후보는 `body`·`lower_body`·`head`·좌우 손·총·검·칼집·좌우 슬롯의 10개 단위다. 부품 수는 입력 제작 계획에 따라 달라지며 작은 장식마다 이미지를 만들지 않는다.
- 파츠당 정방향 색상/모션 벡터/WorldDepth, 역방향 색상/모션 벡터, 같은 시각의 Energy Mask를 출력한다. 전신 참조는 `reference_multiplier`(현재 시험 2) 배의 속도로 별도 출력한다. 같은 프로젝트의 worker는 직렬 실행한다.
- `canvas_factor`는 캔버스와 직교 폭을 함께 늘려 기존 픽셀 밀도를 유지한다. `prepared_scene`은 이미 검증한 분리 장면 보고서 재사용용이며 원본 Mesh·파츠·실제 카메라의 일치를 확인한다. 출력 후보와 원본 경로는 구분한다.
- 변환은 Blender를 EXR 디코더로만 사용한다. 파츠 전체 동작의 공통 영역을 여백 4px와 함께 크롭하고, 색상/마스크 PNG·기존 `signed16_rgba_x64` 벡터·zlib 압축 float32 깊이·기존 MotionPair JSON을 저장한다. 빈 파츠·캔버스 잘림·마스크 알파 불일치·유효하지 않은 깊이는 확인 대상이다.
- `part_catalog.json`은 원본 해시·프레임별 투영 기준점·부착 선언·상/하체 추종 공간·크롭·클립별 FPS를 포함한다. 혼합 FPS 통합은 하위 후보의 파일을 복사하지 않고 경로만 연결하며 중복 동작과 원본 해시 충돌을 거부한다. 깊이 보정에는 투영 기준점의 **차이**를 사용한다. WorldDepth의 절대 원점은 본 추적과 다를 수 있다.
- `manifest.json`의 전체 크기 PNG는 색상·마스크 교환용 원자료다. 독립 캡처에는 가려진 표면도 들어 있으므로 픽셀별 깊이 합성이 필요하다. MotionPair 로더와 CPU 기준 합성을 재사용한다. 이전 플레이어 콤보 02의 훈련장 검수와 현재 독립 파츠 검사 진입점은 시험 문서에 기록한다. [실행·확인 범위](../unit-tests/independent_part_composition.md)

검사는 같은 상·하체 방향의 전신 참조와 깊이 재합성을 비교한다. `--all-pairs`는 모든 구간의 중간 시각을 비교하고, `--endpoint-stride`는 원본 시각 검사 표본 간격을 지정한다. `composed.gif`는 d0의 원본 표본을 원래 시간으로 재생하는 2배 확대 미리보기이며 중간 보간 재생은 아니다. 결과의 수치·이미지 검사와 사용자 승인은 구분한다. 게임 에셋 없는 [공개 시연](../../samples/unreal_pipeline/independent_parts/README.md)은 CPU 기준과 선택 GPU 비교 경로를 제공한다.

독립 파츠의 숨겨진 Master는 원래 전신의 그림자를 유지한다. 따라서 표면 음영은 원래 장착 상태에 종속된다. 상·하체 방향 혼합, 새 장비 조합의 음영, 지면 그림자 재사용, 파지 변화와 실제 게임 성능은 별도 검증 대상이다. 고정 조합의 실루엣 일치를 범용 장비 교체나 혼합 방향의 완료로 확대하지 않는다.

## 그림자 전용 패스

렌더 요청에 `"shadow":{"receiver_layer":"shadow_receiver","part_id":"shadow"}`를 지정한다. 출력 장면에는 중성 회색 또는 흰색 불투명 수신면과 중성 조명이 필요하다. 권장 기준은 같은 조명 품질·카메라·포즈를 유지하고 전체 메시의 그림자 투사만 끈 별도 장면이다. `unreal-units`의 `shadow_reference_only` 요청이 `MAP_Clear/LS_Clear`를 만들며, 렌더 요청 `shadow.reference`의 `map/sequence`에 지정한다. 원래 출력 장면의 조명이나 그림자 설정은 변경하지 않는다. 수신면의 가림/알파가 다르면 실패한다. 두 이미지의 화면 공간 밝기 비율을 검정 RGB와 가변 알파의 RGBA 그림자로 변환한다.

단순 시연용 기존 요청은 `r.ShadowQuality=0` 기준 렌더도 지원한다. 이 방식은 광원 종류에 따라 그림자 외의 지면 밝기까지 바뀔 수 있으므로 실제 면광원 출력에서는 별도 기준 장면을 사용한다.

`shadow/*.png`는 다른 파츠와 동일한 캔버스·기준점을 사용하며 조립 순서 맨 아래에 들어간다. 가려진 지면 영역은 투명하게 유지한다. 수신면 자체와 그림자 없는 기준 이미지는 진단용이며 최종 조립 파츠에서 제외한다. 변환 완료 전에는 `native_manifest.json`만 쓰고, 후처리 완료 후 `manifest.json`을 생성한다. 가져오기는 `shadow_pending`이 남은 입력을 거부한다.

이 방식은 중성 수신면의 **표시 색상 밝기 비율**이며 임의 바닥 재질의 물리 조명 복원은 아니다. 컬러 조명/바닥, 매우 어두운 기준면은 거부한다. 장비 조합이나 조명·카메라가 바뀌면 해당 조합을 다시 렌더한다. 색상 레이어에 있는 자체 음영을 제거하는 기능은 아니다.

구성 근거: [Epic 모듈형 캐릭터의 Leader Pose](https://dev.epicgames.com/documentation/unreal-engine/working-with-modular-characters-in-unreal-engine), [Epic MRQ 렌더 패스](https://dev.epicgames.com/documentation/unreal-engine/cinematic-render-passes-in-unreal-engine).

### 128px 파츠 베이크 후보

- 기존 정면 `idle_loop` 캡처의 전신 높이 216px를 기준으로 캔버스를 768px에서 456px로 줄인다. 직교 카메라의 월드 범위는 유지하고 피봇·부착점을 새 픽셀 밀도로 투영한다. 전신 높이는 자세와 방향에 따라 달라진다.
- `unreal-part-render`의 요청에 `sample_fps: 24`, `capture_side: 456`, `share_capture_poses: true`, `upscale_filter: "bounded_bicubic"`을 넣는다. 이동 테스트 기준 `pixel_scale`은 `1.5 / presentation.sprite_scale`이며 현 설정에서 `2.3671875`다. 색상 패스에는 숨은 전신 메시의 그림자가 포함되므로 `share_capture_poses`는 같은 방향에서 전신의 이동·회전·스케일 열을 비교한다. 정지 열은 대표 중간 프레임을 읽고 벡터는 0으로 기록한다. 동적 열의 벡터는 동일한 전체 변환 열에서만 공유한다.
- `plan_only: true`로 Unreal에서 렌더 전에 공유 계획을 확인한다. `pose_only_sharing_frame_counts`는 파츠와 부모 본만 비교했을 때의 계획이다. 완료된 네이티브 캡처를 `unreal-part-audit --source <출력 폴더들> --output <검사 JSON>`으로 검증한다. 동일 설정의 공유 전 캡처에 `--pose-plan <provenance.json>`을 주면 파츠 자세만 같았던 원본과 대표 프레임을 직접 대조한다.

### 베이스 컬러·월드 노멀 분리 시험

- `surface_mode: "audit"`과 `share_capture_poses: false`는 같은 표본에서 기존 컬러 PNG와 조명 없는 BaseColor·WorldNormal EXR을 출력한다. `unreal-surface-audit`가 같은 파츠·방향에서 알파 경계를 정렬한 뒤 8비트로 변환한 표면 바이트를 비교한다. Python의 OpenEXR·Pillow·NumPy를 사용한다.
- `surface_mode: "runtime"`은 숨은 그림자 캐스터를 끈 컬러 장면에서 BaseColor·WorldNormal과 깊이·벡터를 뽑는다. 에너지는 기존 경로를 사용한다. 변환 시 알파는 본체 커버리지에서 가져오며 노멀 PNG는 별도 파일로 보관한다. 첫 파츠의 WorldPosition으로 카메라 깊이 오프셋을 확인한다.
- `unreal-part-convert` → `part-atlas` → `part-atlas --merge`에서 런타임 베이스 컬러와 별도 노멀/에너지 RGBA 페이지를 만든다. 시험판은 단일 방향의 상하체 자세를 사용한다. 그림자 캐스터는 리그의 본별 저폴리 상자로 구성하고 512×512 광원 깊이를 본체의 명암과 바닥 투영에 함께 사용한다.
- 전용 Unreal worker를 스크립트로 실행한다. 완료 후 `python automate/run.py unreal-part-audit --source 캡처폴더 --output 검사.json`으로 별도 캡처된 컬러·에너지의 정확 중복을 집계한다. 이어서 기존 `unreal-part-convert`와 파츠 패킹을 사용한다.
- GPU는 저해상도에서 깊이·방향·모션을 합성하고, 배율이 1을 넘을 때 합성된 프리멀티플라이 알파 이미지를 경계 제한 Bicubic으로 확대한다. 1.5배 기준에서 128px는 약 192px다. 네이티브 128px 후보는 외관과 이동 테스트 검증 후 기본 에셋으로 선택한다.

## 2D 프리렌더 실행과 인계

- 렌더: `python automate/run.py unreal-render --unreal UnrealEditor.exe --project 프로젝트.uproject --request 렌더요청.json`.
- Unreal 시작 스크립트: `automate/unreal/prerender.py`. 저장된 맵·Camera Cut이 있는 Sequence·Actor Layer·12fps·최대 12프레임을 입력한다. 기존 렌더 큐와 출력 폴더를 덮어쓰지 않는다.
- 성공 시 `manifest.json`, 파츠별 RGBA PNG, 전체 참조 이미지와 `status.json`을 출력한다. 성공 콜백과 파일 존재 확인 전에는 완료 manifest를 쓰지 않는다.
- 툴 인계: `python automate/run.py asset --request 가져오기.json`. 요청은 `{"version":1,"operation":"unreal.import","source":"렌더폴더/manifest.json","output":"새묶음폴더"}`다. 요청 내부 경로는 요청 파일 위치 기준이다.
- 결과 `mech.json`을 기존 Asset Tool에서 열면 파츠 선택·레이어 순서·상태·프레임 미리보기를 사용한다. `plan.create`로 편집 작업본을 만들고 `plan.update/export`로 기존 경로를 재사용한다.
- 프레임 크기·기준점·FPS·파츠 목록·RGBA 채널을 검사한 뒤 시트를 저장한다. 파츠 이름은 안전한 ID이며 모든 프레임에 같은 파츠가 있어야 한다. 부분 입력·없는 파일·기존 출력은 거부한다.

manifest v1은 `type=unreal_prerender`, `asset_id`, `size=[폭,높이]`, `pivot=[x,y]`(bottom-left), `layers={파츠ID:{name,anchor}}`, `clips=[{name,fps,frames:[{파츠ID:PNG상대경로}],order,order_overrides,events}]`다. PNG는 같은 전체 캔버스를 사용하며 임의 크롭을 하지 않는다. 레이어별 시트는 기존 SSheet v1, 메카 묶음은 기존 v2다. 원본 프레임 번호·맵·Sequence 등의 출처는 `render_provenance.json`에 보존한다.

## 보존·검증 범위

모델 원본은 `data/`, 사용자 Unreal 편집 프로젝트는 `Tools/unreal_pipeline/workspace/`, 자동화 진입점·런타임·필수 요청은 [automate](../../automate/README.md), 재생성 가능한 렌더와 검증 결과는 `output/`에 둔다. AI 생성 모델·이미지·프로젝트는 공개 저장소에 넣지 않는다.

2D 출력은 [기본 도형 시연](../../samples/unreal_pipeline/README.md)으로 실제 렌더→툴 패킹→재합성을 확인한다. 실제 메카의 파지·간섭·재질·그림자·전체 동작은 별도로 검수한다. 모든 색상 단위에는 같은 시각의 에너지 마스크를 연결한다. 독립 모션 깊이 합성과 Stencil 시트 조립은 각각 검증하고 통짜 메시와 분리 메시의 경계 차이를 기록한다. 이전 플레이어 프리렌더 검증은 [검 Idle 표면 인계](../ai-dev-log/2026-11-11-unreal-sword-idle-surface.md) · [Head 분리와 전투 후보](../ai-dev-log/2026-11-16-animation-candidates-head-energy.md) · [무기 포함 독립 파츠](../ai-dev-log/2026-11-18-independent-part-rerender.md)를 참고한다.

[애니메이션 흐름](animation_workflow.md), [제어점 편집](../tool-usage/unreal_animation_editing.md), [툴 자동화](../tool-usage/asset_tool_automation.md)를 따른다.
