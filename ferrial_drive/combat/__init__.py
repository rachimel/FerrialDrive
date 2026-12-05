"""창·에셋·입력 장치와 독립된 전투 규칙."""

# 하위 모듈의 import 순서와 무관하게, 이 패키지의 어떤 모듈보다 먼저 NumPy 시작 설정을 건다.
from .numeric_runtime import configure_combat_blas

configure_combat_blas()

from .config import Arena, CombatConfig, Wall, load_scenario
from .simulation import CombatInput, CombatWorld, Vec2

__all__ = ["Arena", "CombatConfig", "CombatInput", "CombatWorld", "Vec2", "Wall", "load_scenario"]
