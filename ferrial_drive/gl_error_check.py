"""PyOpenGL의 GL 호출별 오류 검사 설정과 자원 생성 직후의 명시적 확인.

설정은 `OpenGL.GL`을 처음 import하기 전에만 적용되므로 패키지 초기화에서 호출한다.
"""

import os
from pathlib import Path
import sys

ENVIRONMENT = "FDRIVE_GL_ERROR_CHECK"
AUTOMATED_CHECK_FOLDERS = ("automated", "rendering")


def automated_check_run(main=None):
    """unittest로 시작했거나 자동 검사 폴더의 파일을 직접 실행한 프로세스인지 판정한다."""
    main = sys.modules.get("__main__") if main is None else main
    name = getattr(getattr(main, "__spec__", None), "name", "") or ""
    if name.split(".")[0] == "unittest":
        return True
    source = getattr(main, "__file__", None)
    if not source:
        return False
    folder = Path(source).resolve().parent
    return folder.name in AUTOMATED_CHECK_FOLDERS and folder.parent.name == "tests"


def configure(environ=os.environ, *, main=None):
    """게임과 직접 실행 테스트는 호출별 검사를 끄고 자동 검사에서만 켠다.

    환경 변수를 지정하면 0은 끄고 그 밖의 값은 켠다. PyOpenGL이 없는 실행 환경에서는 None이다.
    """
    try:
        import OpenGL
    except ImportError:
        return None
    value = environ.get(ENVIRONMENT)
    OpenGL.ERROR_CHECKING = value != "0" if value else automated_check_run(main)
    return OpenGL.ERROR_CHECKING


def per_call_check_active():
    """설정값이 아니라 GL 호출에 실제로 연결된 검사 여부를 읽는다."""
    from OpenGL.raw.GL import _errors

    return _errors._error_checker is not None


def raise_if_gl_error(gl, stage):
    """로딩에서 자원을 만든 직후 호출한다. 프레임마다 부르지 않는다."""
    error = gl.glGetError()
    if error:
        raise RuntimeError(f"GL 자원 생성 실패({stage}): 0x{int(error):04X}")
