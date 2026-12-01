"""3차 발표 HTML을 제공하고, 조작 장의 미리보기에 실제 훈련장을 실시간으로 보내는 로컬 서버.

127.0.0.1에서만 열린다. 실행할 수 있는 명령은 PRESETS에 고정한 것뿐이며 요청에서 인자·경로를 받지 않는다.
게임은 창을 숨기고 --stream-frame으로 JPEG를 쓰며, 서버는 이를 MJPEG로 보낸다.
페이지가 고른 연출(demo_sequences.json)은 --stream-control 파일로 넘겨 게임이 실제로 재생한다.
발표용 적 설정·설정 사본과 실행 로그는 output/presentation_server/에 둔다.
"""

import argparse
import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import threading
import time
import webbrowser

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "output/presentation_server"
PAGE = "/docs/presentation/Ferrial_Drive_3rd_Presentation.html"
ENEMY_HEALTH = 10_000_000  # 발표 중 적이 쓰러지지 않게 하는 체력
FRAME = OUTPUT / "stream.jpg"
CONTROL = OUTPUT / "control.json"
KEPT_EVENTS = 256
SEQUENCES = Path(__file__).with_name("demo_sequences.json")


def sequence(name):
    data = json.loads(SEQUENCES.read_text(encoding="utf-8"))
    entries = data.get(name) if not name.startswith("_") else None
    return entries if isinstance(entries, list) else None


def game_python():
    venv = ROOT / ".venv/Scripts/python.exe"
    return str(venv if venv.is_file() else Path(sys.executable))


def invincible_training_encounter():
    """원본 훈련장 적 설정은 그대로 두고, 모든 적 체력을 올린 사본을 만든다.

    렌더링 자원 경로는 원본 파일 기준 상대 경로라 사본 위치에서도 찾도록 절대 경로로 바꾼다."""
    source = ROOT / "game/training_encounter.json"
    data = json.loads(source.read_text(encoding="utf-8-sig"))

    def absolute(value):
        if isinstance(value, str) and value.endswith(".json"):
            return str((source.parent / value).resolve())
        if isinstance(value, list):
            return [absolute(item) for item in value]
        return value

    data["rendering"] = {key: absolute(value) for key, value in data.get("rendering", {}).items()}
    for profile in data.get("profiles", {}).values():
        if "health" in profile:
            profile["health"] = ENEMY_HEALTH
    path = OUTPUT / "training_encounter_invincible.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def presentation_settings():
    """사용자 설정 사본에서 하단 사용키 표시만 끈다."""
    source = ROOT / "data/settings/game_settings.json"
    data = json.loads(source.read_text(encoding="utf-8-sig")) if source.is_file() else {}
    data.setdefault("interface", {})["show_key_hints"] = False
    path = OUTPUT / "settings.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


PRESETS = {
    "stream": lambda: [game_python(), str(ROOT / "tests/sword_movement_test.py"),
                       "--training-encounter", str(invincible_training_encounter()),
                       "--settings-file", str(presentation_settings()),
                       "--preview-hidden", "--stream-frame", str(FRAME), "--stream-control", str(CONTROL)],
}


class GameProcess:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.preset = None
        self.events = []
        self.next_id = 1

    def running(self):
        return self.process is not None and self.process.poll() is None

    def write_control(self):
        """Windows에서는 게임이 읽는 중인 파일을 교체하지 못할 수 있어 잠깐씩 다시 시도한다."""
        temporary = CONTROL.with_suffix(".tmp")
        payload = json.dumps({"events": self.events[-KEPT_EVENTS:]})
        for attempt in range(20):
            try:
                temporary.write_text(payload, encoding="utf-8")
                temporary.replace(CONTROL)
                return True
            except OSError:
                time.sleep(0.01)
        return False

    def add_events(self, events):
        with self.lock:
            for event in events:
                self.events.append([self.next_id, *event])
                self.next_id += 1
            self.write_control()

    def launch(self, preset):
        with self.lock:
            if self.running():
                return False
            OUTPUT.mkdir(parents=True, exist_ok=True)
            FRAME.unlink(missing_ok=True)
            self.events, self.next_id = [], 1
            # 첫 갱신에서 대기 연출로 안내 패널을 닫는다.
            self.events.append([self.next_id, "play", sequence("idle")])
            self.next_id += 1
            self.write_control()
            log = (OUTPUT / f"{preset}.log").open("w", encoding="utf-8")
            self.process = subprocess.Popen(PRESETS[preset](), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            self.preset = preset
            return True

    def heartbeat(self):
        """게임이 서버 생존을 알 수 있게 입력 파일을 주기적으로 다시 쓴다(live_stream.ORPHAN_SECONDS)."""
        while True:
            time.sleep(1)
            try:
                with self.lock:
                    if self.running():
                        self.write_control()
            except Exception as error:  # 생존 신호가 멈추면 게임이 꺼지므로 어떤 오류에도 계속한다.
                print(f"생존 신호 오류: {error}", flush=True)

    def stop(self):
        with self.lock:
            if self.running():
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()

    def status(self):
        with self.lock:
            running = self.running()
            return {"running": running, "preset": self.preset, "streaming": running and FRAME.is_file(),
                    "exit_code": None if self.process is None or running else self.process.returncode}


GAME = GameProcess()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        # 발표 파일을 고친 뒤 새로고침하면 바로 반영되게 한다.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise ValueError
        return body

    def do_GET(self):
        if self.path == "/":
            self.send_response(302)
            self.send_header("Location", PAGE)
            self.end_headers()
        elif self.path == "/api/status":
            self.send_json(200, GAME.status())
        elif self.path.startswith("/api/stream"):
            self.stream()
        else:
            super().do_GET()

    def stream(self):
        """게임이 쓰는 JPEG가 바뀔 때마다 MJPEG 한 장으로 보낸다."""
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        last = None
        try:
            while True:
                try:
                    signature = FRAME.stat().st_mtime_ns
                    data = FRAME.read_bytes() if signature != last else None
                except OSError:
                    data = None
                if data:
                    last = signature
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                    self.wfile.flush()
                elif not GAME.running() and last is not None:
                    return
                time.sleep(1 / 120)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def do_POST(self):
        try:
            body = self.read_json()
        except (ValueError, AttributeError):
            self.send_json(400, {"error": "잘못된 요청"})
            return
        if self.path == "/api/launch":
            preset = body.get("preset")
            if preset not in PRESETS:
                self.send_json(400, {"error": "없는 실행 항목"})
                return
            started = GAME.launch(preset)
            self.send_json(200 if started else 409, {"started": started, **GAME.status()})
        elif self.path == "/api/play":
            name = body.get("name")
            entries = sequence(name) if isinstance(name, str) else None
            if entries is None:
                self.send_json(400, {"error": "없는 연출"})
                return
            if GAME.running():
                GAME.add_events([("play", entries)])
            self.send_json(200, {"played": GAME.running()})
        elif self.path == "/api/stop":
            GAME.stop()
            self.send_json(200, GAME.status())
        else:
            self.send_json(404, {"error": "없는 경로"})

    def log_message(self, format, *args):
        if self.path.startswith(("/api/launch", "/api/stop")):
            super().log_message(format, *args)


class PresentationServer(ThreadingHTTPServer):
    # Windows의 SO_REUSEADDR는 같은 포트의 중복 실행을 허용하므로 끈다. 이미 켜져 있으면 바인드가 실패한다.
    allow_reuse_address = False
    daemon_threads = True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="서버만 켜고 브라우저는 열지 않는다")
    args = parser.parse_args(argv)
    url = f"http://localhost:{args.port}/"
    try:
        server = PresentationServer(("127.0.0.1", args.port), Handler)
    except OSError:
        # 이미 켜진 발표 서버가 있으면 새로 띄우지 않고 페이지만 연다.
        print(f"이미 실행 중: {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        return
    server.daemon_threads = True
    threading.Thread(target=GAME.heartbeat, name="game-heartbeat", daemon=True).start()
    print(f"발표: {url}  (종료: Ctrl+C)", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        GAME.stop()
        server.server_close()


if __name__ == "__main__":
    main()
