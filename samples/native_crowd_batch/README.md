# C++ 군집 패킹 시연

게임 에셋 없이 직접 작성한 1,000개 수치 행으로 기존 Python 패킹과 C++ 입력 바이트·순서를 비교한다. 현재 Python의 개발 헤더·라이브러리, CMake 3.20 이상과 C++17 컴파일러, 프로젝트 Python 의존성이 필요하다. Windows MSVC에서 검증한다.

```text
python automate/run.py render-batch
python samples/native_crowd_batch/demo.py
```

출력은 `output/performance/native_crowd_demo.json`이다. 원본 수치 데이터는 변경하지 않는다. 창과 GPU 없이 패킹 CPU 비용만 비교하며 실제 교전의 객체 접근·GPU 제출·프레임 성능을 대신하지 않는다. C++ 모듈은 사용 중인 Python 버전·아키텍처에 맞게 다시 빌드한다.
