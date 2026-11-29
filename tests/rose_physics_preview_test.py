"""로제 Live2D 머리 물리 미리보기
같은 모델을 물리 끔(왼쪽)과 켬(오른쪽)으로 나란히 재생한다. 로컬 로제 샘플과 live2d-py 환경이 필요하다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

UNIT_TEST_ENTRYPOINT = "standalone"

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = (ROOT / 'data/source/rose_live2d/rose_parts_20261127'
                 / 'cubism_sample_20261128_v039_earshadow/RoseSample.model3.json')
OUTPUT_DIR = ROOT / 'output/rose_physics_preview'
FIXED_DT = 1.0 / 60.0
BAR_HEIGHT = 92


class Preview:
    def __init__(self, args):
        import live2d
        import pygame
        from OpenGL import GL
        sys.path.insert(0, str(ROOT / 'Tools/portrait_editor'))
        from physics_preview import PhysicsPair, SwayInput

        self.live2d, self.pygame, self.gl = live2d, pygame, GL
        pygame.display.init()
        pygame.font.init()
        self.size = (args.width, args.height)
        pygame.display.set_mode(self.size, pygame.OPENGL | pygame.DOUBLEBUF | pygame.RESIZABLE)
        self.model_label = Path(args.model).resolve().parent.name
        pygame.display.set_caption(f'로제 머리 물리 미리보기 — {self.model_label}')
        live2d.init()
        live2d.glInit()
        self.pair = PhysicsPair(live2d, args.model)
        self.sway = SwayInput()
        self.font = pygame.font.SysFont('malgungothic', 17)
        self.overlay = int(GL.glGenTextures(1))
        self.face = True
        self.show_values = False
        self.zoom_factor = 1.0
        self.user_pan = [0.0, 0.0]
        self.camera = None
        self.expression_index = -1
        self.dragging = None
        self.running = True

    # ---- 카메라 ----
    def pane_size(self):
        return max(1, self.size[0] // 2), max(1, self.size[1] - BAR_HEIGHT)

    def fit_camera(self):
        """중립 정점 범위로 전신 또는 머리 영역의 배율과 위치를 계산한다."""
        import numpy as np
        GL = self.gl
        model = self.pair.without_physics
        width, height = self.pane_size()
        GL.glViewport(0, BAR_HEIGHT, width, height)
        model.Resize(width, height)

        def projected(points, scale, dx, dy):
            model.SetScale(scale)
            model.SetOffset(dx, dy)
            model.Draw()
            matrix = np.asarray(model.GetMvp(), dtype=float).reshape(4, 4, order='F')
            clip = np.column_stack([points, np.zeros(len(points)), np.ones(len(points))]) @ matrix.T
            return clip[:, :2] / clip[:, 3:4]

        vertices = np.concatenate([
            np.asarray(model.GetDrawableVertices(index), dtype=float).reshape(-1, 2)
            for index in range(len(model.GetDrawableIds()))])
        low, high = vertices.min(axis=0), vertices.max(axis=0)
        if self.face:
            span = high[1] - low[1]
            center = np.array([(low[0] + high[0]) / 2, high[1] - span * 0.11])
            frame = np.array([[center[0], high[1] - span * 0.22], [center[0], high[1]]])
        else:
            center = (low + high) / 2
            frame = np.array([[center[0], low[1]], [center[0], high[1]]])
        ys = projected(frame, 1.0, 0.0, 0.0)[:, 1]
        scale = 1.84 / max(1e-6, abs(ys[1] - ys[0]))
        point = center[None, :]
        origin = projected(point, scale, 0.0, 0.0)[0]
        axis_x = projected(point, scale, 1.0, 0.0)[0] - origin
        axis_y = projected(point, scale, 0.0, 1.0)[0] - origin
        offset = np.linalg.solve(np.column_stack([axis_x, axis_y]), -origin)
        self.camera = (float(scale), float(offset[0]), float(offset[1]))

    # ---- 그리기 ----
    def draw(self):
        GL = self.gl
        if self.camera is None:
            self.fit_camera()
        width, height = self.pane_size()
        GL.glViewport(0, 0, *self.size)
        GL.glDisable(GL.GL_SCISSOR_TEST)
        GL.glClearColor(0.12, 0.17, 0.19, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        scale, dx, dy = self.camera
        for column, model in enumerate(self.pair.models):
            GL.glViewport(column * width, BAR_HEIGHT, width, height)
            GL.glEnable(GL.GL_SCISSOR_TEST)
            GL.glScissor(column * width, BAR_HEIGHT, width, height)
            model.Resize(width, height)
            model.SetScale(scale * self.zoom_factor)
            model.SetOffset(dx * self.zoom_factor + self.user_pan[0],
                            dy * self.zoom_factor + self.user_pan[1])
            model.Draw()
        GL.glDisable(GL.GL_SCISSOR_TEST)
        self.draw_overlay()

    def slider_rect(self):
        return self.pygame.Rect(24, self.size[1] - 30, self.size[0] - 48, 12)

    def draw_overlay(self):
        pygame, GL = self.pygame, self.gl
        width, height = self.size
        surface = pygame.Surface(self.size, pygame.SRCALPHA)

        def text(value, position, color=(235, 240, 242)):
            surface.blit(self.font.render(value, True, color), position)

        half = width // 2
        pygame.draw.line(surface, (255, 90, 160, 255), (half, 0), (half, height - BAR_HEIGHT), 2)
        text(f'물리 끔 · {self.model_label}', (16, 12))
        text('물리 켬', (half + 16, 12))
        swing = self.pair.swing_values(self.pair.with_physics)
        if len(swing) > 6 and not self.show_values:
            # 값이 많으면 화면을 가리지 않도록 요약만 표시한다.
            strongest = max(map(abs, swing.values()), default=0.0)
            text(f'흔들림 {len(swing)}개 · 최대 {strongest:.3f} · V 목록', (half + 16, 40), (150, 220, 255))
        else:
            for row, (name, value) in enumerate(swing.items()):
                text(f'{name.replace("Param", "").replace("Swing", "")}: {value:+.3f}',
                     (half + 16, 40 + row * 22), (150, 220, 255))
        pygame.draw.rect(surface, (14, 20, 24, 255), (0, height - BAR_HEIGHT, width, BAR_HEIGHT))
        expression = ('기본' if self.expression_index < 0
                      else self.pair.expression_ids[self.expression_index])
        mode = '자동' if self.sway.auto else '수동'
        text(f'{mode} · 각도 {self.sway.angle_deg:+.1f}도 · 진폭 {self.sway.amplitude_deg:.0f}도 · '
             f'{self.sway.frequency_hz:.1f}Hz · 표정 {expression}', (24, height - BAR_HEIGHT + 8))
        text('Space 자동/정지  ↑↓ 진폭  ←→ 속도  E 표정  F 얼굴/전신  V 값 목록  휠 확대  우클릭 이동  R 초기화  S 캡처',
             (24, height - BAR_HEIGHT + 32), (150, 165, 172))
        track = self.slider_rect()
        pygame.draw.rect(surface, (70, 84, 92, 255), track)
        ratio = (self.sway.angle_deg + self.sway.limit_deg) / (2 * self.sway.limit_deg)
        pygame.draw.circle(surface, (255, 90, 160, 255),
                           (track.left + int(ratio * track.width), track.centery), 10)

        GL.glViewport(0, 0, width, height)
        GL.glUseProgram(0)
        GL.glBindVertexArray(0)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_STENCIL_TEST)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glColorMask(True, True, True, True)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glEnable(GL.GL_TEXTURE_2D)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.overlay)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA, width, height, 0, GL.GL_RGBA,
                        GL.GL_UNSIGNED_BYTE, pygame.image.tobytes(surface, 'RGBA'))
        GL.glMatrixMode(GL.GL_PROJECTION)
        GL.glLoadIdentity()
        GL.glOrtho(0, width, height, 0, -1, 1)
        GL.glMatrixMode(GL.GL_MODELVIEW)
        GL.glLoadIdentity()
        GL.glColor4f(1, 1, 1, 1)
        GL.glBegin(GL.GL_QUADS)
        for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
            GL.glTexCoord2f(u, v)
            GL.glVertex2f(u * width, v * height)
        GL.glEnd()
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
        GL.glDisable(GL.GL_TEXTURE_2D)

    def read_frame(self):
        GL = self.gl
        data = GL.glReadPixels(0, 0, *self.size, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
        return self.pygame.transform.flip(
            self.pygame.image.frombytes(bytes(data), self.size, 'RGBA'), False, True)

    def capture(self, name):
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUTPUT_DIR / name
        self.pygame.image.save(self.read_frame(), str(path))
        return path

    # ---- 입력 ----
    def set_slider(self, x):
        track = self.slider_rect()
        ratio = (x - track.left) / max(1, track.width)
        self.sway.set_manual((ratio * 2 - 1) * self.sway.limit_deg)

    def handle(self, event):
        pygame = self.pygame
        sway = self.sway
        if event.type == pygame.QUIT:
            self.running = False
        elif event.type == pygame.VIDEORESIZE:
            self.size = (max(800, event.w), max(500, event.h))
            self.camera = None
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                self.running = False
            elif event.key == pygame.K_SPACE:
                if sway.auto:
                    # 입력을 중앙에 멈춰 여운을 확인한다.
                    sway.set_manual(0.0)
                else:
                    sway.auto = True
                    sway.phase = 0.0
            elif event.key in (pygame.K_UP, pygame.K_DOWN):
                step = 5 if event.key == pygame.K_UP else -5
                sway.amplitude_deg = max(0, min(sway.limit_deg, sway.amplitude_deg + step))
            elif event.key in (pygame.K_LEFT, pygame.K_RIGHT):
                step = 0.2 if event.key == pygame.K_RIGHT else -0.2
                sway.frequency_hz = max(0.2, min(3.0, sway.frequency_hz + step))
            elif event.key == pygame.K_e and self.pair.expression_ids:
                self.expression_index += 1
                if self.expression_index >= len(self.pair.expression_ids):
                    self.expression_index = -1
                self.pair.set_expression(None if self.expression_index < 0
                                         else self.pair.expression_ids[self.expression_index])
            elif event.key == pygame.K_v:
                self.show_values = not self.show_values
            elif event.key == pygame.K_f:
                self.face = not self.face
                self.reset_view()
            elif event.key == pygame.K_r:
                self.reset_view()
                self.sway.__init__()
            elif event.key == pygame.K_s:
                print('캡처:', self.capture('manual_capture.png'))
        elif event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1 and self.slider_rect().inflate(24, 20).collidepoint(event.pos):
                self.dragging = 'slider'
                self.set_slider(event.pos[0])
            elif event.button == 3:
                self.dragging = 'pan'
        elif event.type == pygame.MOUSEBUTTONUP:
            self.dragging = None
        elif event.type == pygame.MOUSEMOTION:
            if self.dragging == 'slider':
                self.set_slider(event.pos[0])
            elif self.dragging == 'pan':
                width, height = self.pane_size()
                self.user_pan[0] += event.rel[0] * 2.0 / width
                self.user_pan[1] -= event.rel[1] * 2.0 / height
        elif event.type == pygame.MOUSEWHEEL:
            self.zoom_factor = max(0.3, min(5.0, self.zoom_factor * 1.12 ** event.y))

    def reset_view(self):
        self.camera = None
        self.zoom_factor = 1.0
        self.user_pan = [0.0, 0.0]

    def update(self):
        self.pair.step(self.sway.step(FIXED_DT), FIXED_DT)

    def run(self, seconds):
        clock = self.pygame.time.Clock()
        elapsed = 0.0
        while self.running:
            for event in self.pygame.event.get():
                self.handle(event)
            self.update()
            self.draw()
            self.pygame.display.flip()
            clock.tick(60)
            elapsed += FIXED_DT
            if seconds and elapsed >= seconds:
                self.running = False

    def verify(self):
        """고정 입력으로 두 화면의 물리 값과 픽셀 차이를 기록한다."""
        pygame = self.pygame

        def pane_difference(frame):
            width, height = self.pane_size()
            changed = 0
            for y in range(150, height, 2):
                for x in range(4, width - 4, 2):
                    left, right = frame.get_at((x, y)), frame.get_at((x + width, y))
                    if max(abs(left[i] - right[i]) for i in range(3)) > 16:
                        changed += 1
            return changed

        report = {'moments': []}
        # (이름, 프레임 수, 자동 흔들기)
        moments = (('rest', 2, False), ('sway', 80, True), ('release', 8, False), ('settled', 240, False))
        peak = {name: 0.0 for name in self.pair.swing_ids}
        off_peak = 0.0
        self.sway.set_manual(0.0)
        for name, frames, auto in moments:
            if auto:
                self.sway.auto = True
            else:
                self.sway.set_manual(0.0)
            for _ in range(frames):
                self.update()
                for key, value in self.pair.swing_values(self.pair.with_physics).items():
                    peak[key] = max(peak[key], abs(value))
                off = self.pair.swing_values(self.pair.without_physics).values()
                off_peak = max([off_peak, *map(abs, off)])
            pygame.event.pump()
            self.draw()
            path = self.capture(f'verify_{name}.png')
            report['moments'].append({
                'name': name, 'angle_deg': round(self.sway.angle_deg, 3),
                'swing_on': {k: round(v, 4) for k, v in
                             self.pair.swing_values(self.pair.with_physics).items()},
                'different_samples': pane_difference(self.read_frame()), 'capture': path.name})
            pygame.display.flip()
        report['swing_peak_on'] = {k: round(v, 4) for k, v in peak.items()}
        report['swing_peak_off'] = round(off_peak, 6)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUTPUT_DIR / 'verification.json').write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if off_peak > 1e-6 or not all(value > 0.01 for value in peak.values()):
            raise SystemExit('검사 실패: 물리 켬/끔의 파라미터 반응이 기대와 다르다.')

    def close(self):
        self.pair.close()
        self.gl.glDeleteTextures([self.overlay])
        self.live2d.dispose()
        self.pygame.quit()


def main(argv=None):
    parser = argparse.ArgumentParser(description='로제 Live2D 머리 물리 미리보기')
    parser.add_argument('--model', type=Path, default=DEFAULT_MODEL, help='model3.json 경로')
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--height', type=int, default=820)
    parser.add_argument('--seconds', type=float, default=0.0, help='지정 시간 뒤 자동 종료(초)')
    parser.add_argument('--verify', action='store_true', help='고정 입력 확인과 캡처 저장')
    args = parser.parse_args(argv)
    if not args.model.is_file():
        raise SystemExit(f'모델 파일이 없다: {args.model}\n--model로 model3.json을 지정한다.')
    try:
        import live2d  # noqa: F401
    except ImportError:
        raise SystemExit('live2d-py가 없는 Python이다. 프로젝트 루트에서 실행한다:\n'
                         r'.\.venv-capability-test\Scripts\python.exe tests\rose_physics_preview_test.py')
    preview = Preview(args)
    try:
        if args.verify:
            preview.verify()
        else:
            preview.run(args.seconds)
    finally:
        preview.close()


if __name__ == '__main__':
    main()
