"""튜토리얼 조작 데모 영상을 본편 맵 훈련에서 사전 지정 입력으로 녹화한다.

    python automate/run.py tutorial-demo            # 모든 영상
    python automate/run.py tutorial-demo dash boost # 지정한 영상

결과는 `data/runtime/tutorial_demos/<이름>.jpg`(프레임 격자)와 `<이름>.json`(프레임 크기·속도·눌린 동작)이다.
녹화 중에는 창이 열린다. 기체·효과 외형이 바뀌면 다시 녹화한다. 영상에는 AI 생성 모델이 찍히므로 Git에 넣지 않는다.
"""

import argparse
import ctypes as ct
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/runtime/tutorial_demos"
# 갱신 간격(초), 저장 간격(갱신 수), 화면 가운데에서 자르는 크기, 저장 크기, 격자 열 수
STEP_SECONDS, KEEP_EVERY = 1 / 30, 1
CROP_SIZE, FRAME_SIZE, COLUMNS = (960, 540), (640, 360), 8
# 영상 이름 → (녹화할 목표, 길이(갱신 수))
CLIPS = {"move": ("move_marker", 96), "dash": ("dash", 96), "boost": ("dash", 96), "fire": ("gun_targets", 82),
         "melee": ("melee_targets", 120), "guard": ("guard_block", 110), "counter": ("counter", 90),
         "assault": ("break_assault", 150), "overdrive": ("move_marker", 120)}
# 카운터 영상: 드론의 타격 예고가 끝나기 이 시간(초) 전에 무기를 전환한다.
COUNTER_LEAD_SECONDS = 0.2
# 적을 마주 보는 영상의 시작 거리(월드 미터)
FACE_DISTANCE_M = {"melee": 26.0, "guard": 15.0, "counter": 15.0, "assault": 20.0}
# 이동 영상의 시작 위치(시작 구역의 넓은 곳, 월드 미터)와 조준 화면 좌표
MOVE_START_M, MOVE_AIM_PIXELS = (25.0, 105.5), (1450, 540)


def input_at(name, frame):
    """갱신 번호의 (apply_input_entry 항목, 눌린 동작 목록)."""
    shown = []
    if name == "move":
        right, up = 6 <= frame < 40, 40 <= frame < 74
        keys = (["d"] if right else []) + (["w"] if up else [])
        return {"keys": keys, "mouse": MOVE_AIM_PIXELS}, (["move_right"] if right else []) + (["move_up"] if up else [])
    if name == "overdrive":
        move = 44 <= frame < 100
        entry = {"keys": ["d"] if move else [], "mouse": MOVE_AIM_PIXELS}
        if frame == 30:
            entry["ui_action"] = "activate_overdrive"
        return entry, (["overdrive"] if 30 <= frame < 40 else []) + (["move_right"] if move else [])
    if name == "melee":
        swap = 4 <= frame < 14
        move = 16 <= frame < 28
        click = next((start for start in (30, 50, 70, 90) if start <= frame < start + 8), None)
        entry = {"keys": ["d"] if move else []}
        if frame == 4:
            entry["weapon"] = "melee"
        if click is not None and frame == click:
            entry["attack"] = True
        return entry, (["swap"] if swap else []) + (["move_right"] if move else []) \
            + (["attack"] if click is not None else [])
    if name == "guard":
        return {"keys": []}, ["guard"] if 5 <= frame < 14 else []
    if name == "counter":
        return {"keys": []}, []
    if name == "assault":
        entry = {"keys": []}
        if frame == 4:
            entry["ui_action"] = "break_assault"
        return entry, ["assault"] if 4 <= frame < 14 else []
    if name == "fire":
        hold = 30 <= frame < 78
        entry = {"keys": [], "aiming": True}
        if frame == 30:
            entry.update(attack_held=True, attack=True)
        if frame == 78:
            entry["attack_held"] = False
        return entry, (["lock"] if 12 <= frame < 21 else []) + (["attack"] if hold else [])
    end = 84 if name == "dash" else 76
    move = 6 <= frame < end
    dash = (24 <= frame < 54) if name == "dash" else (16 <= frame < 30)
    keys = ["d"] if move else []
    if move:
        shown.append("move_right")
    if dash:
        keys.append("left_shift")
        shown.append("dash")
    entry = {"keys": keys, "mouse": MOVE_AIM_PIXELS}
    if name == "boost":
        entry["boost"] = frame in (28, 54)
        if 28 <= frame < 37 or 54 <= frame < 63:
            shown.append("boost")
    return entry, shown


def save_clip(name, frames, pressed):
    from PIL import Image

    rows = (len(frames) + COLUMNS - 1) // COLUMNS
    sheet = Image.new("RGB", (COLUMNS * FRAME_SIZE[0], rows * FRAME_SIZE[1]))
    for index, frame in enumerate(frames):
        sheet.paste(frame, (index % COLUMNS * FRAME_SIZE[0], index // COLUMNS * FRAME_SIZE[1]))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    sheet.save(OUTPUT / f"{name}.jpg", quality=90)
    info = {"version": 1, "columns": COLUMNS, "frame_size": FRAME_SIZE,
            "frames_per_second": 1 / (STEP_SECONDS * KEEP_EVERY), "keys": pressed}
    (OUTPUT / f"{name}.json").write_text(json.dumps(info), encoding="utf-8")


def record(name):
    sys.path.insert(0, str(ROOT))
    from PIL import Image

    from ferrial_drive.runtime import run_application
    from ferrial_drive.ui.hud_view import HUD_PARTS
    from game.application import GameApplication, GameRenderSession

    objective, length = CLIPS[name]
    random.seed(7)

    class Recorder(GameApplication):
        drawn, demo_frame, recording, aim_screen = 0, -1, False, None
        focus_enemy, swap_frame = None, None
        frames, pressed = [], []

        def create_loading_screen(self, pico, settings):
            return None

        def enter(self):
            super().enter()
            if self.running:
                self._start_training(self.campaign.routes["scene_04"])
                self.lesson_board = None  # 녹화에는 수업 팝업을 띄우지 않는다.

        def _apply_training_hud(self):
            if not self.recording:
                return super()._apply_training_hud()
            self.hud.view.hidden_parts = frozenset(set(HUD_PARTS) - {"cursor", "targets"})

        def go_to_objective(self):
            for _ in range(60 * 240):
                run = self.training
                if run.latest == objective and run.director.step.mode == "wait":
                    return
                if run.director.blocking or run.director.step.mode == "brief":
                    run.advance()
                    continue
                if run.director.step.mode == "wait" and run.latest:
                    markers = run.course_markers()
                    if markers:
                        run.practice(*run.objectives[run.latest].require_practice)
                        points, index, _ = markers[0]
                        self.controller.position_m = tuple(points[index])
                    else:
                        for enemy_id in run.objectives[run.latest].defeat:
                            enemy = self.encounter.enemies.get(enemy_id)
                            if enemy and enemy.health > 0:
                                self.encounter.damage_enemy(enemy_id, enemy.health)
                        if run.objectives[run.latest].event:
                            run.complete(run.latest)  # 가드·카운터 등 사건 목표는 녹화 대상이 아니면 넘긴다.
                self._update_training(1 / 60)
            raise RuntimeError(f"녹화할 목표에 도달하지 못했다: {objective}")

        def place(self, position):
            self.controller.position_m = position
            self.camera.reset(self.projection.project(position))

        def face_enemy(self, clip):
            """목표의 적(근접 표적 또는 드론) 왼쪽에 서서 마주 본다. 드론은 이 자리에서 기다리게 한다."""
            run = self.training
            ids = run.objectives[objective].defeat or (run.objectives[objective].enemy,)
            enemies = [self.encounter.enemies[i] for i in ids]
            center = [sum(getattr(e.position_m, axis) for e in enemies) / len(enemies) for axis in "xy"]
            self.place((center[0] - FACE_DISTANCE_M[clip], center[1]))
            first = min(enemies, key=lambda e: (e.position_m.x - center[0] + FACE_DISTANCE_M[clip]) ** 2
                        + (e.position_m.y - center[1]) ** 2)
            self.aim_screen = tuple(int(v) for v in self.camera.world_to_screen(
                self.projection.project((first.position_m.x, first.position_m.y))))
            self.focus_enemy = first
            if clip == "assault":
                self.encounter._start_break(first, 8.0)  # 사전 지정 입력의 전제: 드론은 Break 상태다.

        def prepare(self):
            self.go_to_objective()
            run = self.training
            run.reactions = None
            for _ in range(150):
                self._update_training(1 / 60)
            if name == "fire":
                targets = [self.encounter.enemies[i] for i in run.objectives[objective].defeat]
                center = [sum(getattr(e.position_m, axis) for e in targets) / len(targets) for axis in "xy"]
                self.place((center[0] - 20, center[1]))
                first = min(targets, key=lambda e: (e.position_m.x - center[0] + 20) ** 2
                            + (e.position_m.y - center[1]) ** 2)
                self.aim_screen = tuple(int(v) for v in self.camera.world_to_screen(
                    self.projection.project((first.position_m.x, first.position_m.y))))
            elif name in FACE_DISTANCE_M:
                self.face_enemy(name)
            else:
                self.place(MOVE_START_M)
            self.recording = True
            self.hud.combat_overlay = None
            self.training_adv.draw_comm = self.training_adv.draw_overlay = lambda *args, **kwargs: None
            for _ in range(20):
                self.step_input(0)
                self._update_training(1 / 60)

        def step_input(self, frame):
            entry, shown = input_at(name, frame)
            if name in FACE_DISTANCE_M:
                entry["mouse"] = self.aim_screen
            if name == "guard" and frame == 5:
                self.toggle_guard()
            if name == "overdrive" and frame == 2:
                self.hud.overdrive_controller.observe_charge(4)  # STANDBY를 띄운다. 발동은 사전 지정 입력이다.
            if name == "counter":
                shown = self.counter_input()
            if name == "fire":
                entry["mouse"] = self.aim_screen
                if frame == 12:
                    self.bind_hud_world()
                    self.hud.mouse = self.aim_screen
                    self.hud.select_mouse_target()
            if entry.get("attack"):
                self._training_attacked = True  # 실제 입력은 마우스 클릭 이벤트가 같은 표시를 세운다.
            self.apply_input_entry(entry)
            return shown

        def counter_input(self):
            """드론의 근접 타격이 닿는 순간 무기를 전환한다. 시점은 드론 상태(`phase`)에서 읽는다."""
            drone = self.focus_enemy
            if os.environ.get("TUTORIAL_DEMO_PROBE"):
                print(f"probe {self.demo_frame} {drone.phase} {drone.remaining_seconds:.3f}", flush=True)
            if (self.swap_frame is None and drone.phase == "windup"
                    and drone.remaining_seconds <= COUNTER_LEAD_SECONDS):
                self.swap_frame = self.demo_frame
                self.perform_hud_action("swap")
            if self.swap_frame is not None and self.demo_frame - self.swap_frame < 10:
                return ["swap"]
            return []

        def update(self, delta_seconds):
            if not self.recording:
                return super().update(delta_seconds)
            self.demo_frame += 1
            shown = self.step_input(self.demo_frame)
            if self.demo_frame % KEEP_EVERY == 0:
                self.pressed.append(shown)
            super().update(STEP_SECONDS)

        def draw(self):
            super().draw()
            self.drawn += 1
            if self.drawn == 3:
                self.prepare()
            elif self.recording and self.demo_frame >= 0:
                if self.demo_frame % KEEP_EVERY == 0:
                    self.frames.append(self.grab())
                if self.demo_frame >= length - 1:
                    save_clip(name, self.frames, self.pressed[:len(self.frames)])
                    done = sorted(self.training.practiced.get(objective, ()))
                    print(f"{name}: {len(self.frames)}프레임 저장, 해낸 동작 {done}, "
                          f"완료 {objective in self.training.director.completed}", flush=True)
                    self.running = self.recording = False

        def grab(self):
            pico = self.hud.view.renderer.pico
            self.hud.view.renderer.flush_batch()
            width, height = ct.c_int(), ct.c_int()
            pico.SDL_GetRendererOutputSize(pico.renderer, ct.byref(width), ct.byref(height))
            pixels = (ct.c_ubyte * (width.value * height.value * 4))()
            if pico.SDL_RenderReadPixels(pico.renderer, None, pico.SDL_PIXELFORMAT_RGBA32, pixels, width.value * 4):
                raise RuntimeError("화면 읽기 실패")
            screen = Image.frombuffer("RGBA", (width.value, height.value), bytes(pixels), "raw", "RGBA", 0, 1)
            left, top = (width.value - CROP_SIZE[0]) // 2, (height.value - CROP_SIZE[1]) // 2
            return screen.convert("RGB").crop((left, top, left + CROP_SIZE[0], top + CROP_SIZE[1])).resize(
                FRAME_SIZE, Image.LANCZOS)

    with tempfile.TemporaryDirectory() as folder:
        run_application(lambda: Recorder(mute=True, adv_save_dir=Path(folder),
                                         render_session=GameRenderSession("native_gl")),
                        title="조작 데모 녹화", frame_limit=length + 40)
    if not Recorder.frames or len(Recorder.frames) < length // KEEP_EVERY:
        raise SystemExit(f"{name}: 녹화를 끝내지 못했다.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", nargs="*", help=f"녹화할 영상: {', '.join(CLIPS)}")
    parser.add_argument("--single", choices=CLIPS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.single:
        record(args.single)
        return
    if unknown := set(args.clips) - set(CLIPS):
        parser.error(f"없는 영상: {', '.join(sorted(unknown))}")
    for name in args.clips or CLIPS:
        # 앱 하나는 영상 하나만 녹화한다. 이전 녹화의 교전 상태를 이어받지 않는다.
        subprocess.run([sys.executable, __file__, "--single", name], cwd=ROOT, check=True, timeout=300)


if __name__ == "__main__":
    main()
