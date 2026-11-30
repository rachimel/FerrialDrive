"""타이틀 배경의 텍스처 업로드와 텍스처 삼각형 제출."""

from ctypes import c_char_p, c_int

import numpy as np


# SDL_Vertex와 같은 20바이트 배치다.
VERTEX = np.dtype([("position", "<f4", 2), ("color", "u1", 4), ("uv", "<f4", 2)])


def create_texture(p, image, *, additive=False):
    """RGBA PIL 이미지를 선형 보간 텍스처로 올린다."""
    width, height = image.size
    texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC,
                                  width, height)
    if not texture:
        raise RuntimeError("타이틀 배경 텍스처를 만들 수 없다.")
    blend = p.SDL_BLENDMODE_ADD if additive else p.SDL_BLENDMODE_BLEND
    if (p.SDL_UpdateTexture(texture, None, c_char_p(image.tobytes()), width * 4)
            or p.SDL_SetTextureBlendMode(texture, blend)
            or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)):
        p.SDL_DestroyTexture(texture)
        raise RuntimeError("타이틀 배경 텍스처를 준비할 수 없다.")
    return texture


def grid_indices(columns, rows):
    """(rows+1)×(columns+1) 격자 꼭짓점을 칸마다 삼각형 두 개로 잇는 순번."""
    first = (np.arange(rows)[:, None] * (columns + 1) + np.arange(columns)[None, :]).ravel()
    corners = np.stack((first, first + 1, first + columns + 2, first, first + columns + 2, first + columns + 1), 1)
    return corners.ravel().astype(np.intc)


def draw_mesh(renderer, texture, positions, uv, colors, indices):
    """positions·uv는 (N, 2), colors는 (N, 4) uint8이다."""
    renderer.flush_batch()
    p = renderer.pico
    vertices = np.empty(len(positions), VERTEX)
    vertices["position"] = positions
    vertices["color"] = colors
    vertices["uv"] = uv
    buffer = (p.SDL_Vertex * len(vertices)).from_buffer(vertices)
    faces = (c_int * len(indices)).from_buffer(indices)
    if p.SDL_RenderGeometry(p.renderer, texture, buffer, len(vertices), faces, len(indices)):
        raise RuntimeError("타이틀 배경 도형 제출 실패")
