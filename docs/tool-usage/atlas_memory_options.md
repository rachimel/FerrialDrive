# 아틀라스 용량과 무손실 채널 단축

지정한 아틀라스의 채널을 무손실로 단축하고 결과를 검증한다. 디스크 크기, 논리 페이로드, GPU 할당량과 프로세스 커밋을 구분한다.

현행 전투에서 방향별 아틀라스 적재는 적에 적용한다. 플레이어 관련 패킹 명령은 이전 파츠 출력의 재현과 비교에 사용한다. [플레이어 메시 런타임](../rendering.md#플레이어-메시와-적-아틀라스)

## 지원 형식

- 기본 이동 색상은 기존 BC7 비트스트림을 그대로 유지한다. 벡터의 RGBA signed16 데이터도 그대로 유지한다.
- 자세표 색상 프레임은 RGBA를 유지한다. RGB가 모든 픽셀에서 0인 그림자만 알파 전용 `a8_zlib`로 분리·재패킹한다. GPU R8과 swizzle로 `(0,0,0,A)`를 복원한다.
- 에너지 마스크는 셰이더가 사용하지 않는 알파만 제거한 `rgb8_zlib`다. RGB·해상도·프레임 수·피봇·재생 정보는 유지한다. GPU RGB8로 적재한다.
- 프레임·페이지·클립 참조는 기존 로더 규약을 따른다. 클립당 채널별 최대 2페이지 제한을 검사한다. 결과는 지정한 후보 폴더에 저장한다.

## 제작·독립 검증

Python·NumPy로 동작하며 제작·검증 모듈 import는 창을 열지 않는다. 원본 경로에 덮어쓰지 않는다. 후보는 `data/runtime/`의 새 폴더를 사용한다.

```text
python automate/run.py atlas-compact prepare --catalog 원본_자세표/catalog.json --output 새_자세표_폴더
python automate/run.py atlas-compact verify --catalog 새_자세표_폴더/catalog.json --report output/performance/검증.json
python automate/run.py atlas-compact prepare --manifest 원본_BC7/atlas.json --output 새_기본아틀라스_폴더
python automate/run.py atlas-compact verify --manifest 새_기본아틀라스_폴더/atlas.json
```

`--catalog`는 자세표의 RGBA 색상/그림자를 분리한다. `--manifest`는 이미 BC7인 기본 색상을 재인코딩하지 않고 에너지 알파만 제거한다. 모든 새 페이지의 SHA-256과 원본 명세 해시를 보존한다. 별도 검증은 원본 RGBA 복원·에너지 RGB·프레임/클립/피봇·벡터 참조를 대조한다. 단축 후보를 다시 원본처럼 변환하지 않는다.

[게임 없는 최소 시연](../../samples/atlas_compact/README.md)과 `tests/automated/test_atlas_compact.py`를 제공한다. 실제 GPU 검사는 `FDRIVE_GPU_TESTS=1`로 선택한다. 고품질·중품질·저품질 실제 자세 화면의 필터링 반올림은 별도 픽셀 비교로 기록한다.

## 에너지 R8에 대한 제약

현재 입력은 RGB가 같지 않고 페이지 전체의 지배 채널도 없다. 알파 제거와 RGB 보존은 `max(sample(mask).rgb)`를 유지한다. 각 픽셀의 RGB max를 먼저 계산한 R8은 일반적으로 같지 않다. 인접 RGB가 `(1,0,0)`과 `(0,1,0)`이면 중간점의 기존 max는 0.5지만, 미리 max한 R8의 보간값은 1이다. 해당 방식을 무손실 절감으로 사용하지 않는다.

## PBR 재질·코팅 축소

높음·보통·낮음 품질 폴더의 Material·Coat 타일을 각 축 50%로 박스 필터링한다. 홀수 크기는 올림한다. 색상·노멀/에너지·벡터·깊이 페이지는 원본을 참조한다. 이 변환은 반사 특성의 공간 해상도를 낮춘다.

```text
python automate/run.py part-surface-downsample --profiles data/runtime/part_motion/player_pbr_24/profiles --output data/runtime/part_motion/player_pbr_24/profiles/material_coat_half_r01
```

Python에 NumPy와 Pillow가 필요하다. 출력에는 품질별 카탈로그와 재질·코팅 페이지, 변환한 채널의 GPU 논리 크기와 디스크 크기를 담은 `statistics.json`이 포함된다.

## PBR 키포즈 아틀라스

각 모션에서 본의 위치·회전과 화면상 파츠 이동을 검사해 저장할 포즈를 고른다. 시작·끝 포즈를 보존하며 방향마다 같은 키 시각을 쓴다. 키 사이 양방향 벡터를 패킹하고 표시는 프레임마다 GPU에서 합성한다. 원래 표본 속도는 허리 정렬·포구 좌표와 전투 시간에 사용한다.

```text
python automate/run.py part-sparse-atlas --catalog 원본_품질폴더/catalog.json --output 새_품질폴더
```

제작 환경에 NumPy가 필요하다. `--motion 이름`은 비교용 모션만 변환하고 여러 번 지정할 수 있다. `--error-pixels` 기본값은 1.5다. 중간 프레임의 근사 오차가 생기므로 키의 개수와 시각, 원본·후보 텍스처 바이트를 `statistics.json`에 기록한다.

키 타일만 새 페이지에 저장한다. BC7 타일은 원래 4×4 블록을 복사하고, 나머지 채널은 픽셀 단위로 배치한다. 여러 페이지 너비를 비교해 면적을 줄인다.

### Hermite 벡터와 표면 압축 후보

신규 전투 PBR 파츠는 `part-atlas --all-motion-profiles`로 품질 세 가지를 만든다. `part-atlas --quantize-vectors`로 포즈별 벡터를 RG8로 바꾸고 `part-atlas --compress-colors`로 색상을 BC7로 압축한다. 두 단계가 방향 명세 경로를 바꾸므로 코팅 인덱스는 이후 `unreal-coat-pack`으로 연결한다. Hermite 패킹의 입력에 단일 RG8 벡터 페이지가 있는지 확인한다. 재질·코팅은 `part-surface-downsample`로 각 축 절반으로 맞춘다. `part-gpu-check --mode angles --compare-catalog`에 `--pbr-lighting 조명.json`을 전달해 같은 조명에서 원본과 가림·보간을 비교한다.

```text
python automate/run.py part-sparse-atlas --catalog 원본_품질폴더/catalog.json --output 새_품질폴더 --hermite --error-pixels 6 --max-key-span 6 --max-flow-path 24 --depth16 --surface-bc7-library 로컬_Oodle.dll
```

- 키 사이에서 원본 벡터를 합성해 양방향 끝 변위를 저장한다. 중간 표본의 진행을 끝 변위에 사영해 방향마다 Hermite 양끝 기울기 두 개를 굽는다. 런타임은 기울기로 벡터의 적용 비율을 계산한다. 포즈의 시간, 허리 기준점, 그림자 트랙은 기존 시각을 쓴다.
- `--depth16`은 깊이를 16비트로 양자화하되 필터링에 쓰는 유효도 8비트를 유지해 RGB8에 저장한다. `--surface-bc7-library`는 노멀 RGB와 발광 알파를 선형 BC7로 인코딩한다. 두 옵션은 따로 끌 수 있다.
- `--preserve-motion 동작명`을 반복하면 해당 모션은 기존 키 선택과 선형 벡터 위상을 유지한다. 세 표본 기준은 후보 생성용이며, 실제 표시 크기의 접지·검 궤적·가림을 확인해 적용 범위를 정한다.
- 기존 전투 번들의 일부 동작을 재사용할 때는 남긴 동작의 방향 명세·파츠 공간·그림자 트랙·코팅 인덱스를 함께 맞춘다. 추가 번들과 동작 이름이 중복되지 않는지 확인하고 실제 로더로 구성이 열리는지 검사한다.

이전 플레이어 비교에서는 `player_pbr_24/profiles/hermite_r02/{high,medium,low}/catalog_combat.json`이 기본 이동과 추가 전투 파츠를 함께 참조했다. 백웨폰의 `back_deploy` 전용 번들은 방향별 선적재를 시험했다. [Hermite 파츠 기록](../ai-dev-log/2026-11-21-hermite-atlas-trial.md) · [백웨폰 선적재 기록](../ai-dev-log/2026-11-22-back-deploy-preload.md)

## 적의 방향별 아틀라스 제한

본편과 교전 테스트는 `rendering.enemy_primary_part_sprites`의 첫 사용 가능한 카탈로그를 읽는다. 단일 경로나 우선순위 배열을 사용한다. 이 카탈로그 옆에 `crowd_atlas.json`과 `enemy_compact_parts.json`이 있으면 압축 적 카탈로그를 선택한다. 기존 카탈로그에서는 `rendering.enemy_compact_sprites.catalog` 설정을 계속 사용한다. 원거리 군집 시트는 가로 1,024px에 64px 셀을 배치한다. 적 기종·동작·그림자가 들어갈 만큼 행을 늘려 본체와 그림자를 같은 텍스처에서 배치 제출한다. Shock Bot Break의 그림자는 같은 시트에서 포즈 구간에 맞춰 선택한다.

근거리와 록온은 `(모션, 방향)`에 필요한 PBR 페이지의 주소와 적재 상태를 조회한다. 페이지가 준비되는 동안 같은 기종·동작·방향의 군집 포즈를 표시한다. Shock Bot도 24fps 파츠 표본을 High·Medium·Low로 패킹하며, BC7 색상·축소 RG8 벡터·희소 키포즈·박스 그림자를 사용한다.

전투 중 방향 카탈로그의 JSON 읽기·파싱, 코팅 검증과 페이지 경로 정규화는 워커에서 처리한다. 페이지 자체의 읽기·해시 검사·디코드도 크기에 관계없이 같은 풀을 사용한다. 아직 화면에 필요한 다른 방향과 예측 방향의 메타데이터도 업로드에 앞서 준비할 수 있다. 렌더 스레드는 완료된 메타데이터의 캐시 키를 재사용해 상주 여부를 확인하고 준비된 페이지만 예산 안에서 업로드한다. 시작할 때 반드시 필요한 방향은 선적재 단계에서 확보한다.

- 압축 적 카탈로그의 PBR 텍스처 캐시는 기본 기종당 32 MiB다. 군집 시트나 압축 카탈로그가 로컬에 없으면 해당 기종의 일반 PBR 카탈로그로 실행한다. Shock Bot의 PBR 카탈로그가 없으면 기존 본체 시트를 사용한다.
- 별도 시험에서는 `rendering.enemy_atlas_cache_mib`로 기종별 캐시, `rendering.enemy_atlas_preload_mib`로 군집 시트 없이 시작할 때의 추가 일괄 선적재 예산을 지정한다. 후자를 생략하면 캐시의 3/4을 사용한다. 예산은 아틀라스 텍스처에 적용한다.
- 하드웨어 보고서에는 실제 선택한 적 카탈로그, GPU 논리 할당, 올라온 방향·동작 수, PBR 요청과 대체 표시의 프레임 표본을 기록한다.

## CPU 방향·자세 메타데이터 패킹

기본 로더는 원본 JSON을 읽는다. 선택 시험에서는 플레이어·무장·적의 방향 타일과 파츠 인덱스를 16비트 정수와 필드 플래그로 저장한다. 그림자 본 자세와 접지·상하체 부착점·총구·검 궤적은 원본 배정밀도로 저장한다. 인덱스로 해당 레코드만 펼치며, 입력 규격이나 정수 범위가 다른 표는 기존 형태로 남긴다.

- `python automate/run.py part-metadata-cache --catalog 품질/catalog.json --track 추적.json --output output/performance/metadata.zip`으로 검증한 방향 카탈로그와 추적 파일을 준비한다. `--catalog`와 `--track`은 반복할 수 있다. 방향별 JSON과 코팅 정보는 카탈로그를 따라 읽으며 출력은 새 파일에 둔다.
- 같은 PowerShell 세션에서 `$env:FDRIVE_PACKED_PART_METADATA = (Resolve-Path 'output/performance/metadata.zip').Path`를 지정하고 게임 또는 교전 벤치마크를 실행한다. 로컬 경로와 원본의 크기·수정 시각을 기준으로 저장본을 찾는다. 원본이 바뀌거나 레코드를 읽을 수 없으면 해당 원본 JSON으로 읽는다.
- `0`은 기본 JSON, `1`은 로딩 시 JSON을 읽고 패킹하는 비교용 설정이다. 환경 변수가 필요한 명령 창에만 적용하고, 비교가 끝나면 `Remove-Item Env:FDRIVE_PACKED_PART_METADATA`로 해제한다. GPU 페이지, 업로드 정책, 아틀라스 해상도는 동일하다.
- 기본 경로 후보의 비교는 원본·패킹본에서 같은 움직임, 입력, 품질로 수행한다. 1,000기 추적으로 커밋 급증을 찾고, 상세 계측을 끈 별도 교전에서 프레임 시간을 비교한다. 저장본의 값 일치, 화면 비교, 실제 내장 GPU의 공유 메모리는 각각 검증한다. [에셋 없는 시연](../../samples/part_metadata_cache/README.md)
