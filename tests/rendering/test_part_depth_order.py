"""동일 깊이와 픽셀별 순서 교차를 실제 GLSL에서 검사한다."""

import ctypes as ct
from unittest import TestCase

from ferrial_drive.rendering.gl_pass import TexturedQuadPass
from ferrial_drive.rendering.part_depth_order import INSERTION_SORT_LIMIT, depth_order_shader
from test_native_gl_canvas import canvas


class PartDepthOrderTests(TestCase):
    def test_insertion_and_quick_sort_keep_order_across_pixels(self):
        with canvas("native_gl") as opened:
            for parts in (13, INSERTION_SORT_LIMIT + 1):
                with self.subTest(parts=parts):
                    self.check_shader(opened.pico, parts)

    def check_shader(self, pico, parts):
        program = b"#version 120\n" + f"#define PARTS {parts}\n".encode()
        program += b"""
void main() {
    int order[PARTS];
    float depths[PARTS];
    for(int i=0;i<PARTS;++i) {
        order[i]=i;
        depths[i]=mod(float(PARTS-1-i)+floor(gl_FragCoord.x)+floor(gl_FragCoord.y),7.0);
    }
""" + depth_order_shader(parts) + b"""
    int rank=int(floor(gl_FragCoord.x));
    gl_FragColor=vec4(float(order[rank])/255.0,0.0,0.0,1.0);
}
"""
        sampler = TexturedQuadPass(pico, fragment_shader=program)
        try:
            rect = pico.SDL_Rect(0, 0, parts, 3)
            sampler.draw(None, (parts, 3), rect, rect)
            pixels = (ct.c_ubyte * (parts * 3 * 4))()
            self.assertEqual(pico.SDL_RenderReadPixels(pico.renderer, ct.byref(rect), pico.SDL_PIXELFORMAT_RGBA32,
                                                       pixels, parts * 4), 0)
            for y in range(3):
                for x in range(parts):
                    depths = [(parts - 1 - i + x + 47 - y) % 7 for i in range(parts)]
                    expected = sorted(range(parts), key=depths.__getitem__)[x]
                    self.assertEqual(pixels[(y * parts + x) * 4], expected, (x, y))
        finally:
            sampler.close()
