"""군집 렌더 경로를 정한다.

환경 변수가 없으면 arrays를 쓴다. C++ 확장이나 계측 조건 때문에 쓸 수 없으면 python으로
대체하고 사유를 남긴다. 환경 변수로 직접 지정한 경로는 대체하지 않는다.
"""

from functools import lru_cache
import os
import sys

from ferrial_drive.diagnostics.gpu_profile import _ACTIVE
from .native_crowd_batch import load_module


ENVIRONMENT = "FDRIVE_CROWD_BACKEND"
BACKENDS = ("python", "cpp", "arrays")
DEFAULT_BACKEND = "arrays"
# 이전에 빌드한 확장에는 일부 함수가 없을 수 있다.
REQUIRED_FUNCTIONS = ("create", "prepare_submit", "playback", "select", "pack_submit")


def resolve_crowd_backend():
    """(사용할 경로, 대체 사유)를 돌려준다. 대체하지 않았으면 사유는 None이다."""
    requested = os.environ.get(ENVIRONMENT)
    if requested is not None:
        if requested not in BACKENDS:
            raise ValueError(f"{ENVIRONMENT}는 python, cpp 또는 arrays다.")
        return requested, None
    reason = _fallback_reason()
    if reason is None:
        return DEFAULT_BACKEND, None
    _announce(reason)
    return "python", reason


def _fallback_reason():
    # 단계 계측은 Python의 CrowdComputeFrame._dispatch를 감싼다. C++ 경로는 이 함수를 거치지 않는다.
    if os.environ.get("FDRIVE_GPU_STAGE_PROBE"):
        return "FDRIVE_GPU_STAGE_PROBE는 Python 내부 단계를 계측한다."
    if os.environ.get("FDRIVE_DRAW_API_PROBE") == "1":
        return "FDRIVE_DRAW_API_PROBE는 Python GL 호출을 계측한다."
    if _ACTIVE.get() is not None:
        return "Python GL 인자 가드는 C++의 GL 호출을 검사하지 못한다."
    try:
        module = load_module()
    except (RuntimeError, ImportError, OSError) as error:
        return f"C++ 확장을 불러올 수 없다. {error}"
    missing = [name for name in REQUIRED_FUNCTIONS if not hasattr(module, name)]
    if missing:
        return (f"C++ 확장이 오래됐다. 없는 함수: {', '.join(missing)}. "
                "python automate/run.py render-batch로 다시 빌드한다.")
    return None


@lru_cache(maxsize=None)
def _announce(reason):
    """같은 사유는 프로세스에서 한 번만 알린다."""
    print(f"군집 렌더를 python 경로로 대체한다. {reason}", file=sys.stderr, flush=True)
