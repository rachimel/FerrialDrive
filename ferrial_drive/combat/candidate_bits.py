"""후보 비트셋에서 가장 낮은 설정 비트를 찾는다."""

from llvmlite import ir
from numba import types
from numba.extending import intrinsic


@intrinsic
def first_set_bit(typing_context, word):
    def emit(context, builder, signature, args):
        return builder.cttz(args[0], ir.Constant(ir.IntType(1), 1))
    return types.intp(types.uint64), emit
