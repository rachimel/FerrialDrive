"""SDL_RenderGeometry용 ctypes 인덱스 배열을 numpy로 만든다.

용량이 늘어나는 순간 Python 제너레이터로 인덱스를 만들면 한 프레임이 길어지므로 한 번에 채운다.
"""

import ctypes as ct

import numpy as np

QUAD_CORNERS = np.array((0, 1, 2, 0, 2, 3), dtype=np.int32)

if ct.sizeof(ct.c_int) != 4:
    raise RuntimeError("c_int가 32비트가 아니다.")


def quad_index_values(quads):
    """사각형 quads개의 삼각형 인덱스 (0,1,2,0,2,3)+4*n 을 int32로 만든다."""
    base = np.arange(quads, dtype=np.int32)[:, None] * 4
    return (base + QUAD_CORNERS).ravel()


def quad_index_array(quads):
    """quad_index_values를 담은 c_int 배열을 돌려준다."""
    array = (ct.c_int * (quads * 6))()
    if quads:
        np.frombuffer(array, dtype=np.int32)[:] = quad_index_values(quads)
    return array


def sequential_index_array(count):
    """0..count-1을 담은 c_int 배열을 돌려준다."""
    array = (ct.c_int * count)()
    if count:
        np.frombuffer(array, dtype=np.int32)[:] = np.arange(count, dtype=np.int32)
    return array
