# 독립 파츠 GPU 합성 시험

적과 독립 파츠 카탈로그는 전용 `part-gpu-check`에서 GPU 합성을 검증한다. 런타임 플레이어는 메시를 사용한다. `tests/part_composition_test.py`는 저폴리 플레이어의 전투·무장 부착·그림자 비교 진입점이다. [플레이어 런타임](../rendering.md#플레이어-메시와-적-아틀라스)

## 데이터 준비와 검증

```powershell
python automate/run.py part-atlas --catalog data/candidates/독립파츠/part_catalog.json --motion combo_02 --output data/runtime/part_motion/새후보 --legacy-catalog data/runtime/upper_lower/기존후보/catalog.json --direction-capture output/독립렌더/provenance.json --vector-divisor 2 --compact-energy
python automate/run.py part-gpu-check --catalog data/runtime/part_motion/새후보/catalog.json --output output/파츠GPU검사
```

동작별 GPU 후보는 `part-atlas --merge 후보1/catalog.json 후보2/catalog.json --output 통합후보/catalog.json`으로 연결한다. 방향과 압축을 함께 비교할 때는 `part-gpu-check --mode angles --compare-catalog 원본/catalog.json`을 사용한다.

기존 `UniqueFrames`·패킹·텍스처 디코더·Pico2D SDL/OpenGL 연결을 재사용한다. 한 방향에 색상·양방향 벡터·에너지·깊이의 4페이지를 만든다. 벡터는 축별 절반 크기로 필터링하고 셰이더에서 파츠 픽셀 단위의 변위를 복원한다. 에너지 마스크는 RGB 편차가 2/255 이내인 페이지를 R8로 적재하며, 편차가 큰 페이지는 RGB8을 사용한다. 깊이 A는 유효 영역이며 원본 float32 깊이는 보존한다. 필드가 여러 페이지로 나뉘면 제작을 거부한다.

품질별 파츠 카탈로그를 준비한 뒤 `part-atlas --quantize-vectors 높음/catalog.json 보통/catalog.json 낮음/catalog.json --output 변환후보`로 벡터를 변환한다. 변위의 X·Y를 프레임 사각형별 범위에 맞춰 RG8로 저장한다. 세 품질은 변환한 벡터를 공유하며 색상·마스크·깊이 파일은 기존 카탈로그의 페이지를 참조한다. Combat Test는 RG8 카탈로그가 있으면 우선 사용하고 기존 RGBA 벡터 카탈로그도 읽을 수 있다.

RG8 후보는 `part-atlas --repack 높음/catalog.json 보통/catalog.json 낮음/catalog.json --output 재패킹후보`로 재배치한다. 타일마다 1px 여백을 두고 페이지 가로·세로만 4픽셀에 정렬한다. 픽셀과 크기가 같은 타일을 공유하며, 여러 동작·방향의 페이지는 단일 페이지 적재량 증가가 작은 쌍을 묶는다. 프레임 메타데이터와 방향 간 대응 데이터는 유지한다.

재패킹한 색상은 `part-atlas --compress-colors 높음/catalog.json 보통/catalog.json 낮음/catalog.json --color-codec oodle --output 압축후보`로 Oodle BC7·zlib로 변환한다. `--color-codec ktx`로 별도 KTX2 후보를 만든다. 두 변환은 `automate/texture_compare.local.json`의 SDK 경로를 사용한다. 색상 타일마다 여백을 4픽셀 경계에 맞추고 가장자리 픽셀을 복제한다. 벡터·에너지·깊이는 두 후보에서 재패킹한 페이지를 공유한다. Oodle 후보가 빠진 설치에서는 재패킹 RGBA·RG8 프로필을 읽는다.

GPU에서 파츠마다 색상·마스크·깊이를 같은 벡터로 보간하고 픽셀별 깊이 순서로 합성한다. 캡처의 카메라와 깊이로 인접 방향의 픽셀 변위를 재구성한다.

## 이전 플레이어 파츠 시험 조건

당시 이동 테스트는 상·하체 방향을 24Hz로 표본화하고 표시 시점에서 최단 각도로 보간했다. 혼합 방향에서는 상체를 하체의 허리에 맞췄다. 조준과 총 이동의 총·총구는 상체를 따랐다.

높음·보통·낮음의 색상·마스크는 파츠 원본 해상도의 100%·75%·50%다. 깊이는 원본 크기, 벡터는 축별 절반 크기를 사용한다. 현행 30 FPS 지면 그림자와 SDL 호환 본체는 별도 시트를 쓴다. 파츠 경로의 R8 그림자는 품질별로 축당 50%·25%·12.5% 크기의 제작 데이터를 읽는다. SDL의 소프트웨어 표시는 8방향을 선택한다.

일반 훈련장은 논리 GPU 텍스처 256MiB에서 상주 그림자 크기를 빼고, 남은 예산과 방향 리소스 32개 한도로 동작 데이터를 보관한다. 현재 프레임에 필요한 상하체와 잔상은 축출 대상에서 제외한다. 각도 변화로 가까운 방향 경계를 예측하면 다음 방향 하나의 CPU 페이지를 준비한다. 렌더 스레드는 신규 페이지를 프레임당 최대 한 장 올린다. 실제 표시 시점까지 준비가 덜 된 페이지는 필요 시 읽는다. 같은 프레임의 일반 미스는 최대 4개 CPU 작업으로 페이지 읽기와 디코드를 진행한다. 같은 OpenGL 컨텍스트에서 업로드 후 그리며 페이지마다 GPU 전체 완료를 기다리지 않는다.

파츠 셰이더는 색상과 에너지 강도를 합성할 때 같은 좌표의 깊이가 유효한지 확인한다. BC7에서 투명 영역에 작은 알파 값이 생겨도 깊이가 없는 픽셀은 투명하게 유지한다.

## 이전 파츠 시험의 결과와 제한

이전 전체 아틀라스는 빠른 공격의 중간 시각과 방향 전환의 세부 윤곽에 왜곡이 남았다. 아래 수치는 초기 콤보 02 시험 결과다. [전체 30fps 개발 기록](../ai-dev-log/2026-11-18-player-atlas-full-30.md) · [초기 콤보 02 연결](../ai-dev-log/2026-11-18-part-gpu-integration.md)

- 직접 작성한 사각형 시연 5개 표본: 실제 GPU/CPU 알파 IoU 최솟값 1.0.
- 메카 8방향×4시각 32개 표본: 실제 GPU/CPU 알파 IoU 최솟값 약 0.99664, 평균 premultiplied RGBA 오차 최댓값 약 0.000859.
- 훈련장 300프레임 자동 재생에서 파츠 draw 109회, 에너지 마스크·공격 잔상·OFF/ON 복귀를 확인했다. 캡처를 AI가 확인했으며 사용자 직접 조작·사용감 승인은 미수행이다.
- 콤보 02, 한 기체·동일 지면 그림자·scale=1, 준비 60/측정 960프레임에서 텍스처 논리 적재량은 기존 443.13MiB→한 방향 104.06MiB(약 76.5% 감소)다. 가장 큰 두 방향과 그림자는 166.94MiB다. 8방향 전체는 464.94MiB로 기존보다 약 4.9% 크다. 물리 VRAM이나 전체 게임 메모리 감소율이 아니다.
- 같은 측정에서 draw+SDL flush의 `GL_TIME_ELAPSED` 평균은 약 0.00717→0.07164ms, CPU draw 제출 평균은 약 0.288→0.332ms다. GPU 전용 점유 시간·전체 전투 FPS·여러 기체 부하를 뜻하지 않는다.

**기존 자세 표와 저장된 애니메이션 재생용 데이터의 중간 자세가 다르다.** 원시 키는 120Hz지만 재생용 데이터는 0.5초에 15프레임/16키(30fps)다. 급하게 꺾이는 중간 시각에서 기존 자세 표와 실루엣이 달라진다. GPU/CPU 합성 일치는 이 차이의 해결 근거가 아니다. 원본 애니메이션은 수정하지 않았으며, 전체 동작 전환 전에는 출력과 검 궤적의 평가 기준을 통일하고 다시 확인해야 한다.

혼합 방향 64개를 한 시각에서 비교했다. 실제 두 방향을 섞을 때의 장비 파지·자체 그림자와 전체 동작의 직접 조작감은 계속 확인한다.
