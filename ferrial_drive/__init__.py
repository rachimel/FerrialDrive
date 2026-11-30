"""게임과 독립 테스트가 공유하는 모듈. import 시 실행하지 않는다."""

from .gl_error_check import configure as _configure_gl_error_check

# OpenGL.GL보다 먼저 적용해야 하는 설정이다. 창이나 실행 루프를 만들지 않는다.
_configure_gl_error_check()
