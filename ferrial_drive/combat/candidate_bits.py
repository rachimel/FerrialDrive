"""비어 있지 않은 후보 워드만 추적하는 64진 계층 비트셋."""

import numpy as np
from llvmlite import ir
from numba import types
from numba.extending import intrinsic, register_jitable


def allocate_candidates(count):
    sizes = [max(1, (count + 63) // 64)]
    while sizes[-1] > 1:
        sizes.append((sizes[-1] + 63) // 64)
    offsets = np.zeros(len(sizes), dtype=np.intp)
    for level in range(1, len(sizes)):
        offsets[level] = offsets[level - 1] + sizes[level - 1]
    # 최초 확보·용량 증가 때만 초기화한다. 모든 후보를 소비하면 다시 빈 상태다.
    # 용량별로 고정된 계층 수를 Numba 타입에 포함해 짧은 전파 루프를 특수화한다.
    return np.zeros(sum(sizes), dtype=np.uint64), tuple(offsets.tolist())


@intrinsic
def first_set_bit(typing_context, word):
    def emit(context, builder, signature, args):
        return builder.cttz(args[0], ir.Constant(ir.IntType(1), 1))
    return types.intp(types.uint64), emit


@register_jitable(inline="always")
def add_candidate(words, offsets, index):
    slot = index >> 6
    bit = np.uint64(1) << np.uint64(index & 63)
    previous = words[slot]
    words[slot] = previous | bit
    if previous:
        return
    # 빈 잎이 처음 사용될 때만 상위의 사용 표시를 전파한다.
    for level in range(1, len(offsets)):
        parent = slot >> 6
        address = offsets[level] + parent
        previous = words[address]
        words[address] = previous | (np.uint64(1) << np.uint64(slot & 63))
        if previous:
            break
        slot = parent


@register_jitable(inline="always")
def first_word(words, offsets):
    # 호출자는 루트가 비어 있지 않음을 확인한다.
    slot = 0
    for level in range(len(offsets) - 1, 0, -1):
        slot = (slot << 6) + first_set_bit(words[offsets[level] + slot])
    return slot


@register_jitable(inline="always")
def consume_candidate(words, offsets, slot, word):
    remaining = word & (word - np.uint64(1))
    words[slot] = remaining
    if remaining:
        return
    # 마지막 후보를 소비한 잎만 사용 표시에서 제거한다.
    for level in range(1, len(offsets)):
        parent = slot >> 6
        address = offsets[level] + parent
        remaining = words[address] & ~(np.uint64(1) << np.uint64(slot & 63))
        words[address] = remaining
        if remaining:
            break
        slot = parent
