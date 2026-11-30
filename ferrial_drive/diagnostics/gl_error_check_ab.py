"""PyOpenGL 호출별 오류 검사의 켬·끔을 검 교전 고정 입력으로 번갈아 재생하고 비교한다.

plain은 상세 계측과 GPU 질의를 끈 프레임 시간 비교, detail은 구간 구성을 보는 별도 실행이다.
두 모드의 ms는 서로 비교하지 않는다. import만으로는 실행하지 않는다.
"""

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
from statistics import mean, median
import subprocess
import sys

from ferrial_drive.gl_error_check import ENVIRONMENT

ROOT = Path(__file__).resolve().parents[2]
BEST_PERFORMANCE = "ded574b5-45a0-4f42-8737-46345c09c238"
CONDITIONS = (("on", "1"), ("off", "0"))
ROUNDS = {"plain": 4, "detail": 2}
# 1~300프레임은 적이 모이는 대기 구간이고 301프레임부터 검 공격이다.
ATTACK_FIRST_FRAME = 301
REPLAY = ("--scenario", "combat", "--report-replay", "samples/hardware_profile_benchmark/combat_sword_input.json",
          "--enemy-count", "1000", "--enemy-spacing-m", "24", "--player-hp", "1000000000",
          "--quality", "high", "--upscale-aa", "smaa", "--warmup", "20", "--frames", "650",
          "--target-fps", "60", "--unpaced", "--mute", "--no-resource-limits", "--gpu-profile", "none")
FRAME_KEYS = ("work_ms", "update_ms", "draw_submit_ms", "draw_call_ms")
STATE_KEYS = ("alive_enemies", "enemy_projectiles", "combat_result", "drawn_enemies")
SECTIONS = ("render.total", "world.mesh_player", "player.mesh.pose", "player.mesh.shadow", "player.mesh.submit",
            "world.enemies.draw_total", "world.enemies.humanoid.bodies", "world.enemies.humanoid.prepare_poses",
            "world.enemies.humanoid.shadows", "world.ground", "world.ground_effects", "hud.total")


def run_order(rounds):
    """회차마다 순서를 뒤집어 시간에 따른 속도 변화가 한쪽에만 쌓이지 않게 한다."""
    for number in range(1, rounds + 1):
        pair = CONDITIONS if number % 2 else CONDITIONS[::-1]
        for name, value in pair:
            yield number, name, value


def command(mode, output):
    measurement = ("--no-gpu-timer",) if mode == "plain" else ("--detail",)
    return [sys.executable, str(ROOT / "tests/hardware_profile_benchmark.py"), *REPLAY, *measurement,
            "--output", str(output)]


def source_fingerprint(root=ROOT):
    """실행 사이에 다른 작업이 코드나 설정을 바꿨는지 판정한다."""
    digest = hashlib.sha256()
    paths = [path for folder in ("ferrial_drive", "game", "samples", "tests")
             for path in (root / folder).rglob("*") if path.suffix in (".py", ".json", ".pyd")]
    for path in sorted(paths):
        if "__pycache__" not in path.parts:
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def power_mode():
    if os.name != "nt":
        return None
    import ctypes as ct
    from uuid import UUID

    value = (ct.c_ubyte * 16)()
    if ct.WinDLL("powrprof").PowerGetEffectiveOverlayScheme(ct.byref(value)):
        return None
    return str(UUID(bytes_le=bytes(value)))


def load_run(path):
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    benchmark = report.get("benchmark") or {}
    return {"status": report.get("status"), "completed": benchmark.get("completed"),
            "check_active": report.get("pyopengl_per_call_error_check"),
            "frames": benchmark.get("frames") or [], "breakdown": report.get("draw_breakdown") or {}}


def run_problems(run, name, reference_states):
    """비교에 쓸 수 없는 이유. 빈 목록이면 사용할 수 있다."""
    problems = []
    if run["status"] != "completed" or not run["completed"]:
        problems.append("측정 미완료")
    if run["check_active"] is not (name == "on"):
        problems.append(f"실제 오류 검사 상태가 {name}과 다름")
    if reference_states is not None and states(run) != reference_states:
        problems.append("게임 상태가 첫 실행과 다름")
    return problems


def states(run):
    return [tuple(frame.get(key) for key in STATE_KEYS) for frame in run["frames"]]


def metrics(run, mode):
    if mode == "plain":
        attack = run["frames"][ATTACK_FIRST_FRAME - 1:]
        if not attack:
            return {}
        values = {key: mean(frame[key] for frame in attack) for key in FRAME_KEYS if key in attack[0]}
        work = sorted(frame["work_ms"] for frame in attack)
        values["work_p95_ms"] = work[min(len(work) - 1, int(.95 * len(work)))]
        return values
    breakdown = run["breakdown"]
    total = breakdown.get("frames") or 0
    if not total:
        return {}
    rows = {row["name"]: row for row in breakdown["timings"]["measurements"]}
    values = {name: rows[name]["total_ns"] / total / 1e6 for name in SECTIONS if name in rows}
    values["계측 기록 비용"] = breakdown["instrumentation_overhead_ms_per_frame"]
    return values


def compare(runs):
    """runs는 {(회차, 조건): 지표}. 같은 회차의 쌍만 끔-켬 차이를 낸다."""
    rounds = sorted({number for number, _ in runs})
    pairs = [number for number in rounds if (number, "on") in runs and (number, "off") in runs]
    keys = list(dict.fromkeys(key for values in runs.values() for key in values))
    rows = []
    for key in keys:
        sides = {name: [runs[number, name][key] for number in pairs if key in runs[number, name]]
                 for name, _ in CONDITIONS}
        differences = [runs[number, "off"][key] - runs[number, "on"][key] for number in pairs
                       if key in runs[number, "on"] and key in runs[number, "off"]]
        if not differences:
            continue
        spread = {name: max(abs(value - median(values)) for value in values) / median(values) * 100
                  if median(values) else 0 for name, values in sides.items()}
        rows.append({"key": key, "on": median(sides["on"]), "off": median(sides["off"]),
                     "difference": median(differences), "difference_min": min(differences),
                     "difference_max": max(differences), "spread_on": spread["on"],
                     "spread_off": spread["off"], "same_sign": len({value > 0 for value in differences}) == 1})
    return len(pairs), rows


def render_summary(mode, records, rows, pairs):
    scope = ("상세 계측·GPU 질의를 끈 실행. 301~650프레임(검 공격)의 실행별 평균이다."
             if mode == "plain" else
             "상세 계측 실행. 대기를 포함한 650프레임 전체의 프레임당 구간 평균이며 계측 비용의 영향이 남는다.")
    lines = [f"# PyOpenGL 호출별 오류 검사 켬·끔 비교 ({mode})", "", scope,
             "켬·끔은 각 조건의 실행 중앙값, 차이는 같은 회차의 끔-켬이다. 음수는 끔이 빠르다.",
             "고정 입력은 검 공격만 포함한다. 직접 조작의 체감과 FPS를 대신하지 않는다.", "",
             f"사용한 회차 쌍: {pairs}.", "",
             "| 항목(ms) | 켬 | 끔 | 차이 중앙값 [최소, 최대] | 편차 켬/끔(%) | 모든 쌍의 방향 일치 |",
             "| --- | ---: | ---: | ---: | ---: | --- |"]
    for row in rows:
        lines.append(f"| {row['key']} | {row['on']:.2f} | {row['off']:.2f} | {row['difference']:+.2f} "
                     f"[{row['difference_min']:+.2f}, {row['difference_max']:+.2f}] | "
                     f"{row['spread_on']:.1f} / {row['spread_off']:.1f} | {'예' if row['same_sign'] else '아니오'} |")
    lines += ["", "편차가 5%를 넘거나 방향이 갈리는 항목은 이득 크기를 확정하지 않는다.", "",
              "## 실행별 상태", "", "| 회차 | 조건 | 전원 모드 | 판정 |", "| ---: | --- | --- | --- |"]
    for record in records:
        lines.append(f"| {record['round']} | {record['name']} | {record['power']} | "
                     f"{', '.join(record['problems']) or '사용'} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=tuple(ROUNDS), default="plain")
    parser.add_argument("--rounds", type=int, help="조건별 실행 횟수. 기본 plain 4회, detail 2회")
    parser.add_argument("--dry-run", action="store_true", help="실행하지 않고 순서와 명령만 출력한다.")
    parser.add_argument("--allow-other-power-mode", action="store_true",
                        help="전원 모드가 최고 성능이 아니어도 실행한다.")
    args = parser.parse_args(argv)
    rounds = args.rounds if args.rounds is not None else ROUNDS[args.mode]
    if rounds < 1:
        parser.error("--rounds는 1 이상이다.")
    output = ROOT / "output/performance" / f"{datetime.now():%Y%m%d_%H%M%S}_glcheck_{args.mode}"
    order = list(run_order(rounds))
    if args.dry_run:
        for number, name, value in order:
            print(f"회차 {number} · {name} · {ENVIRONMENT}={value}")
        print(subprocess.list2cmdline(command(args.mode, output / "r1_on")))
        return 0
    started_mode = power_mode()
    if started_mode != BEST_PERFORMANCE and not args.allow_other_power_mode:
        print(f"전원 모드가 최고 성능이 아니다({started_mode}). 바꾼 뒤 다시 실행한다.")
        return 2
    output.mkdir(parents=True)
    fingerprint = source_fingerprint()
    records, usable, reference = [], {}, None
    for index, (number, name, value) in enumerate(order, 1):
        # 벤치마크가 출력 폴더를 직접 만들며 이미 있으면 덮어쓰지 않고 중단한다.
        directory = output / f"r{number}_{name}"
        print(f"[{index}/{len(order)}] 회차 {number} · 오류 검사 {name} 실행 중. 창을 만지지 않는다.", flush=True)
        before = power_mode()
        with (output / f"r{number}_{name}.log").open("w", encoding="utf-8", errors="replace") as log:
            code = subprocess.run(command(args.mode, directory), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                  env={**os.environ, ENVIRONMENT: value, "PYTHONIOENCODING": "utf-8"}).returncode
        after = power_mode()
        if code != 0 or not (directory / "report.json").is_file():
            print(f"실행 실패(종료 코드 {code}). 로그: {output / f'r{number}_{name}.log'}")
            return 1
        run = load_run(directory / "report.json")
        problems = run_problems(run, name, reference)
        if reference is None and not problems:
            reference = states(run)
        if before != started_mode or after != started_mode:
            problems.append("전원 모드 변경")
        if source_fingerprint() != fingerprint:
            problems.append("실행 중 코드·설정 변경")
        records.append({"round": number, "name": name, "power": after, "problems": problems})
        if problems:
            print("  비교에서 제외:", ", ".join(problems))
        else:
            usable[number, name] = metrics(run, args.mode)
    pairs, rows = compare(usable)
    summary = output / "summary.md"
    summary.write_text(render_summary(args.mode, records, rows, pairs), encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(
        {"mode": args.mode, "pairs": pairs, "records": records, "rows": rows, "source": fingerprint},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n요약: {summary}")
    return 0 if pairs == rounds else 1


if __name__ == "__main__":
    raise SystemExit(main())
