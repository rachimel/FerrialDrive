# 프레임 보간 검사 입력

`fixture.py`는 이동·회전·가림의 공개 도형과 수치 모션 벡터를 만든다. `tests/automated/test_frame_interpolation.py`에서 공통 보간·블러 경로와 픽셀을 검사한다.

수치 검사는 `python -m unittest discover -s tests/automated -p test_frame_interpolation.py`로 실행한다. 실제 OpenGL 픽셀 검사는 `FDRIVE_GPU_TESTS=1`을 설정해 같은 진입점으로 실행한다.

[위상·데이터·검증 범위](../../docs/unit-tests/frame_interpolation.md)를 따른다.
