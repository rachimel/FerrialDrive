# C++ 군집 패킹 시연

게임 에셋 없이 직접 작성한 1,000개 수치 행으로 기존 Python 패킹과 C++ 입력 바이트·순서를 비교한다. 현재 Python의 개발 헤더·라이브러리, CMake 3.20 이상과 C++17 컴파일러, 프로젝트 Python 의존성이 필요하다. Windows MSVC에서 검증한다.

```text
python automate/run.py render-batch
python samples/native_crowd_batch/demo.py
```

출력은 `output/performance/native_crowd_demo.json`이다. 원본 수치 데이터는 변경하지 않는다. 창과 GPU 없이 패킹 CPU 비용만 비교하며 실제 교전의 객체 접근·GPU 제출·프레임 성능을 대신하지 않는다. C++ 모듈은 사용 중인 Python 버전·아키텍처에 맞게 다시 빌드한다.

## 재생 자세 계산 (렌더 미연결)

같은 확장의 `playback`은 적 레코드에서 동작·방향·초를 계산한다. 규칙의 기준은 `EnemySprite.playback`이다. 빌드 뒤 `FDRIVE_CPP_TESTS=1`로 `python -m unittest tests.automated.test_crowd_playback`을 실행해 무작위 상태의 완전 일치를 확인한다. 게임 에셋 없이 실행한다.

## 선별·정렬·배열 패킹 (렌더 미연결)

`select`는 화면 후보 선별과 계층 정렬을, `pack_submit`은 배열 입력의 패킹·제출을 담당한다. 검사는 `FDRIVE_CPP_TESTS=1`로 `python -m unittest tests.automated.test_crowd_layout`을 실행한다. 게임 에셋과 GPU 없이 실제 Python 패커의 바이트와 대조한다.

## 렌더에 선택형 연결

기본 경로인 `arrays`는 계층·Compute 교전 렌더에서 선별부터 패킹까지 배열 경로를 쓴다. `FDRIVE_CROWD_BACKEND=python`으로 대조한다. 지원하지 않는 조건은 기존 행 경로와 `cpp` 패커를 쓴다. 비교에는 `--gpu-profile none`을 사용한다. 위의 '렌더 미연결' 설명 중 선별·정렬·패킹과 재생 자세는 이 선택에서 연결된다.
