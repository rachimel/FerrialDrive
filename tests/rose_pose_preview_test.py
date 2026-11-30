"""로제 Live2D 포즈 미리보기
팔짱과 한 손 허리 포즈를 역동적인 전환과 머리 물리로 재생한다. 로컬 로제 v042 모델과 live2d-py 환경이 필요하다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

UNIT_TEST_ENTRYPOINT = "standalone"

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = (ROOT / 'data/source/rose_live2d/rose_parts_20261127'
                 / 'cubism_sample_20261130_v042_pose/RoseSample.model3.json')
OUTPUT_DIR = ROOT / 'output/rose_pose_preview'
BACKGROUND = (0.12, 0.17, 0.19, 1.0)
SIZE = (720, 960)
AUTO_HOLD_SEC = 2.2
KEY_HELP = '1~8·←→ 포즈 | H 상의 | A 자동 | F 얼굴/전신 | I 대기 동작 | S 캡처 | Esc'


class Preview:
    """창·입력·시간 갱신·Live2D 자원을 소유한다. 포즈 동작은 rose_pose_motion이 담당한다."""

    def __init__(self, model_path, pose_path=None, hidden=False):
        import live2d
        import pygame
        from OpenGL import GL
        sys.path.insert(0, str(ROOT / 'Tools/portrait_editor'))
        import rose_pose_motion as motion
        from physics_preview import model_json_variant

        self.live2d, self.pygame, self.gl, self.motion = live2d, pygame, GL, motion
        pygame.display.init()
        pygame.display.set_mode(SIZE, pygame.OPENGL | pygame.DOUBLEBUF | (pygame.HIDDEN if hidden else 0))
        live2d.init()
        live2d.glInit()
        self.model = None
        try:
            model_path = Path(model_path).resolve()
            self.model = live2d.Model()
            self.model.LoadFromJsonString(model_json_variant(model_path, True), True,
                                          model_path.parent.as_posix() + '/')
            self.model.SetAutoBlink(False)
            self.model.SetAutoBreath(False)
            ids = list(self.model.GetParamIds())
            if motion.OUTFIT_PARAM not in ids:
                raise SystemExit(f'상의 교체 파라미터 {motion.OUTFIT_PARAM}가 없는 모델이다: {model_path}')
            posable = [name for name in ids if 'Swing' not in name]
            self.swing_ids = [name for name in ids if 'Swing' in name]
            config = motion.load_poses(pose_path or motion.POSE_FILE)
            self.player = motion.PoseMotion(
                {name: self.model.GetParamDefaultById(name) for name in posable},
                {name: (self.model.GetParamMinById(name), self.model.GetParamMaxById(name)) for name in posable},
                config)
            self.cameras = {face: motion.fit_camera(self.model, SIZE, face) for face in (False, True)}
        except BaseException:
            self.close()
            raise
        self.face = False
        self.idle = True
        self.auto = False
        self.hold = 0.0
        self.time_sec = 0.0
        self.running = True

    def draw(self, values, delta_sec):
        GL = self.gl
        GL.glViewport(0, 0, *SIZE)
        GL.glClearColor(*BACKGROUND)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        for name, value in values.items():
            self.model.SetSaveParamById(name, value)
        self.model.Update(delta_sec)
        scale, dx, dy = self.cameras[self.face]
        self.model.Resize(*SIZE)
        self.model.SetScale(scale)
        self.model.SetOffset(dx, dy)
        self.model.Draw()

    def advance(self, delta_sec):
        self.time_sec += delta_sec
        if self.auto:
            self.hold += delta_sec
            if self.hold > AUTO_HOLD_SEC:
                self.hold = 0.0
                self.player.select(self.player.index + 1)
        values = self.player.step(delta_sec)
        if self.idle:
            values = self.player.idle(values, self.time_sec)
        self.draw(values, delta_sec)
        return values

    def caption(self):
        pose = self.player.poses[self.player.index]['label']
        outfit = '한 손 허리' if self.player.target[self.motion.OUTFIT_PARAM] > 0.5 else '팔짱'
        return f'로제 포즈 {self.player.index + 1}. {pose} · {outfit} · 자동 {"켬" if self.auto else "끔"} | {KEY_HELP}'

    def capture(self, name):
        GL, pygame = self.gl, self.pygame
        raw = GL.glReadPixels(0, 0, *SIZE, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
        surface = pygame.transform.flip(pygame.image.frombytes(bytes(raw), SIZE, 'RGBA'), False, True)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUTPUT_DIR / name
        pygame.image.save(surface, str(path))
        return path

    def handle(self, event):
        pygame = self.pygame
        if event.type == pygame.QUIT:
            self.running = False
            return
        if event.type != pygame.KEYDOWN:
            return
        number = event.key - pygame.K_1
        if event.key == pygame.K_ESCAPE:
            self.running = False
        elif 0 <= number < min(9, len(self.player.poses)):
            self.auto = False
            self.player.select(number)
        elif event.key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.auto = False
            self.player.select(self.player.index + (1 if event.key == pygame.K_RIGHT else -1))
        elif event.key == pygame.K_h:
            self.auto = False
            self.player.toggle_outfit()
        elif event.key == pygame.K_a:
            self.auto, self.hold = not self.auto, 0.0
        elif event.key == pygame.K_f:
            self.face = not self.face
        elif event.key == pygame.K_i:
            self.idle = not self.idle
        elif event.key == pygame.K_s:
            print('캡처:', self.capture('manual_capture.png'))

    def run(self, seconds=0.0):
        print(KEY_HELP)
        clock = self.pygame.time.Clock()
        elapsed = 0.0
        while self.running:
            delta = min(clock.tick(60) / 1000, 0.05)
            for event in self.pygame.event.get():
                self.handle(event)
            self.advance(delta)
            self.pygame.display.set_caption(self.caption())
            self.pygame.display.flip()
            elapsed += delta
            if seconds and elapsed >= seconds:
                self.running = False

    def verify(self):
        """숨긴 창에서 모든 포즈와 상의 교체를 재생해 값과 화면을 확인한다."""
        pygame, outfit = self.pygame, self.motion.OUTFIT_PARAM
        report = {'poses': []}
        failures = []
        self.idle = False
        for index, pose in enumerate(self.player.poses):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_1 + index))
            for event in pygame.event.get():
                self.handle(event)
            outfits, peak = set(), 0.0
            for _ in range(240):
                values = self.advance(1 / 60)
                outfits.add(values[outfit])
                peak = max([peak, *(abs(self.model.GetParamValueById(name)) for name in self.swing_ids)])
                if any(not self.player.ranges[k][0] <= v <= self.player.ranges[k][1] for k, v in values.items()):
                    failures.append(f'{pose["label"]}: 범위를 벗어난 값')
                    break
            remaining = max(abs(self.player.current[k] - self.player.target[k]) for k in self.player.target)
            shot = self.capture(f'verify_{index + 1}_{pose["id"]}.png')
            drawn = len({tuple(pygame.image.load(str(shot)).get_at((x, y)))
                         for x in range(0, SIZE[0], 24) for y in range(0, SIZE[1], 24)})
            report['poses'].append({'label': pose['label'], 'outfit': self.player.target[outfit],
                                    'remaining': round(remaining, 4), 'swing_peak': round(peak, 3),
                                    'sampled_colors': drawn})
            if not outfits <= {0.0, 1.0}:
                failures.append(f'{pose["label"]}: 상의 값에 중간값')
            if remaining > 0.05:
                failures.append(f'{pose["label"]}: 목표에 도달하지 않음')
            if drawn < 20:
                failures.append(f'{pose["label"]}: 화면이 비어 있음')
        before = self.player.target[outfit]
        for key in (pygame.K_h, pygame.K_a, pygame.K_f, pygame.K_i):
            self.handle(pygame.event.Event(pygame.KEYDOWN, key=key))
        toggled = [self.advance(1 / 60)[outfit] for _ in range(30)][-1]
        if toggled == before or not (self.auto and self.face and self.idle):
            failures.append('H·A·F·I 키 반응이 기대와 다름')
        for _ in range(180):
            self.advance(1 / 60)
        self.capture('verify_face.png')
        if not max(item['swing_peak'] for item in report['poses']) > 0.05:
            failures.append('머리 물리 반응이 없음')
        report['failures'] = failures
        (OUTPUT_DIR / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                      encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if failures:
            raise SystemExit('검사 실패: ' + '; '.join(failures))

    def close(self):
        if self.model is not None:
            self.model.DestroyRenderer()
            self.model = None
        self.live2d.dispose()
        self.pygame.quit()


def main(argv=None):
    parser = argparse.ArgumentParser(description='로제 Live2D 포즈 미리보기')
    parser.add_argument('--model', type=Path, default=DEFAULT_MODEL, help='model3.json 경로')
    parser.add_argument('--poses', type=Path, help='포즈 값 JSON 경로')
    parser.add_argument('--seconds', type=float, default=0.0, help='지정 시간 뒤 자동 종료(초)')
    parser.add_argument('--verify', action='store_true', help='숨긴 창에서 포즈·키 처리 확인과 캡처 저장')
    args = parser.parse_args(argv)
    if not args.model.is_file():
        raise SystemExit(f'모델 파일이 없다: {args.model}\n로컬 전용 모델이다. --model로 model3.json을 지정한다.')
    try:
        import live2d  # noqa: F401
    except ImportError:
        raise SystemExit('live2d-py가 없는 Python이다. 프로젝트 루트에서 실행한다:\n'
                         r'.\.venv-capability-test\Scripts\python.exe tests\rose_pose_preview_test.py')
    preview = Preview(args.model, args.poses, hidden=args.verify)
    try:
        if args.verify:
            preview.verify()
        else:
            preview.run(args.seconds)
    finally:
        preview.close()


if __name__ == '__main__':
    main()
