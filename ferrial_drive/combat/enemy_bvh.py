"""출현 순서의 작은 몸체 묶음을 감싸는 CPU BVH."""

import numpy as np
from llvmlite import ir
from numba import njit, prange, types
from numba.extending import intrinsic, register_jitable


BVH_LEAF_SIZE = 8
BVH_MARGIN_M = 1.0


@intrinsic
def overlap_bounds(typing_context, min_x, max_x, min_y, max_y, x, y, reach):
    """네 경계의 독립 비교를 LLVM 벡터로 표현한다. 거리 판정·밀어내기는 포함하지 않는다."""
    def emit(context, builder, signature, args):
        vector = ir.VectorType(ir.DoubleType(), 4)
        left = right = limit = ir.Constant(vector, None)
        for lane, (a, b) in enumerate(((0, 4), (4, 1), (2, 5), (5, 3))):
            index = ir.Constant(ir.IntType(32), lane)
            left = builder.insert_element(left, args[a], index)
            right = builder.insert_element(right, args[b], index)
            limit = builder.insert_element(limit, args[6], index)
        comparison = builder.fcmp_ordered("<", builder.fsub(left, right), limit)
        result = builder.extract_element(comparison, ir.Constant(ir.IntType(32), 0))
        for lane in range(1, 4):
            bit = builder.extract_element(comparison, ir.Constant(ir.IntType(32), lane))
            result = builder.and_(result, bit)
        return result
    return types.boolean(*(types.float64 for _ in range(7))), emit


@register_jitable(inline="always")
def merge_bounds(bounds, node):
    left, right = node * 2, node * 2 + 1
    bounds[0, node] = min(bounds[0, left], bounds[0, right])
    bounds[1, node] = max(bounds[1, left], bounds[1, right])
    bounds[2, node] = min(bounds[2, left], bounds[2, right])
    bounds[3, node] = max(bounds[3, left], bounds[3, right])
    bounds[4, node] = max(bounds[4, left], bounds[4, right])


@register_jitable(inline="always")
def pack_center(bodies, bounds, leaf_base, index):
    offset = leaf_base * 2 + index
    bounds[0, offset] = bodies[index].x
    bounds[2, offset] = bodies[index].y
    bounds[4, offset] = bodies[index].radius if bodies[index].health > 0 else -1.


@register_jitable(inline="always")
def write_leaf(bodies, bounds, leaf_base, slot):
    node = leaf_base + slot
    min_x = min_y = np.inf
    max_x = max_y = -np.inf
    radius = -1.
    for index in range(slot * BVH_LEAF_SIZE, min(len(bodies), (slot + 1) * BVH_LEAF_SIZE)):
        offset = leaf_base * 2 + index
        r = bounds[4, offset]
        if r >= 0:
            x, y = bounds[0, offset], bounds[2, offset]
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)
            radius = max(radius, r)
    bounds[0, node], bounds[1, node] = min_x - BVH_MARGIN_M, max_x + BVH_MARGIN_M
    bounds[2, node], bounds[3, node] = min_y - BVH_MARGIN_M, max_y + BVH_MARGIN_M
    bounds[4, node] = radius


@njit(cache=True)
def reduce_minimum(source, destination):
    for i in range(len(destination)):
        destination[i] = min(source[i * 2], source[i * 2 + 1])


@njit(cache=True)
def reduce_maximum(source, destination):
    for i in range(len(destination)):
        destination[i] = max(source[i * 2], source[i * 2 + 1])


@register_jitable
def _merge_level(bounds, first):
    # 분리된 연속 입력/출력 뷰로 LLVM의 루프 벡터화를 허용한다.
    for field in range(5):
        if field == 0 or field == 2:
            reduce_minimum(bounds[field, first * 2:first * 4], bounds[field, first:first * 2])
        else:
            reduce_maximum(bounds[field, first * 2:first * 4], bounds[field, first:first * 2])


@njit(cache=True)
def build_bvh(bodies, bounds, leaf_base):
    for index in range(len(bodies)):
        pack_center(bodies, bounds, leaf_base, index)
    for slot in range(leaf_base):
        write_leaf(bodies, bounds, leaf_base, slot)
    first = leaf_base // 2
    while first:
        _merge_level(bounds, first)
        first //= 2


@njit(cache=True, parallel=True)
def build_bvh_parallel(bodies, bounds, leaf_base):
    for index in prange(len(bodies)):
        pack_center(bodies, bounds, leaf_base, index)
    for slot in prange(leaf_base):
        write_leaf(bodies, bounds, leaf_base, slot)
    first = leaf_base // 2
    while first >= 256:
        for node in prange(first, first * 2):
            merge_bounds(bounds, node)
        first //= 2
    while first:
        _merge_level(bounds, first)
        first //= 2


@register_jitable
def refit_bvh(bodies, bounds, leaf_base, index):
    offset = leaf_base * 2 + index
    bounds[0, offset], bounds[2, offset] = bodies[index].x, bodies[index].y
    slot = index // BVH_LEAF_SIZE
    node = leaf_base + slot
    x, y = bodies[index].x, bodies[index].y
    if bounds[0, node] <= x <= bounds[1, node] and bounds[2, node] <= y <= bounds[3, node]:
        return
    write_leaf(bodies, bounds, leaf_base, slot)
    node //= 2
    while node:
        a, b, c, d, r = bounds[0, node], bounds[1, node], bounds[2, node], bounds[3, node], bounds[4, node]
        merge_bounds(bounds, node)
        if (a == bounds[0, node] and b == bounds[1, node] and c == bounds[2, node]
                and d == bounds[3, node] and r == bounds[4, node]):
            break
        node //= 2
