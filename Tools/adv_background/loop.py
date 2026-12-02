"""패스 작화 반복(3단계): Sonnet 작업 지시서, Opus 검수 자료, 검수 기록, 정지 판정.

python Tools/adv_background/loop.py brief  --scene scene.json --pass 패스id [--out brief.md]
python Tools/adv_background/loop.py packet --scene scene.json --pass 패스id [--width 960]
python Tools/adv_background/loop.py record --scene scene.json --pass 패스id --verdict pass|fix|stop
                                          --approach 방식이름 [--failed P1,F2] [--notes 메모] [--packet 폴더]
python Tools/adv_background/loop.py status --scene scene.json

계획서·밑그림 게이트를 통과한 씬에서 쓴다. 판정은 Opus가 packet을 보고 내리며, 이 도구는 자료와 정지 신호만 만든다.
자동 표시(구역 밖 변화 등)는 검수 보조이며 외관 판단을 대신하지 않는다.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools.adv_background import build  # noqa: E402
from Tools.adv_background.camera import Camera  # noqa: E402
from Tools.adv_background.check_region_diff import save_map  # noqa: E402
from Tools.adv_background.plan import DEFAULT_BUDGET, required_checklist  # noqa: E402
from Tools.adv_background.scene import load_scene  # noqa: E402
from Tools.adv_background.sketch import element_mask, game_mock  # noqa: E402

KST = timezone(timedelta(hours=9))
CHANGE_THRESHOLD = 3          # 채널 차이 최댓값이 이보다 크면 변화
MASK_MARGIN_PX = 9            # 선 굵기·필압 끝이 상자 밖으로 나가는 여유(홀수, 출력 화소)
SAME_APPROACH_LIMIT = 2       # 같은 방식 연속 실패 허용 횟수
FORBIDDEN = (
    "Tools/adv_background 코어 수정(부족한 기능은 보고만 한다)",
    "다른 패스 함수와 이 패스가 그리지 않는 요소의 레이어 수정",
    "exec·문자열 치환으로 다른 파일을 이어붙이기, 판본별 파이썬 파일 복사",
    "패스 단위 공유 난수: 요소마다 ctx.rng(요소id)를 쓴다",
    "완성 화면을 흐리거나 섞는 가공(요구사항 B1), 불·연기 굽기(M7), 수채 질감(C7)",
    "계획서에 없는 요소 추가",
)


def review_dir(config):
    """검수 자료·기록 폴더. scene.json의 review.dir(상대 경로는 scene.json 기준), 기본 review/."""
    return (config["_root"] / config.get("review", {}).get("dir", "review")).resolve()


def log_path(config):
    return review_dir(config) / "log.jsonl"


def read_log(config):
    path = log_path(config)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def pass_entry(config, pass_id):
    plan = config.get("plan") or {}
    entry = next((p for p in plan.get("pass_plan", []) if p.get("pass") == pass_id), None)
    step = next((p for p in config["passes"] if p["id"] == pass_id), None)
    if step is None:
        raise SystemExit(f"패스 {pass_id}가 scene.json passes에 없다")
    if entry is None:
        raise SystemExit(f"패스 {pass_id}의 pass_plan이 없다. 계획서부터 채운다(adv-plan).")
    return step, entry


def brief(scene_path, pass_id):
    """패스 하나의 Sonnet 작업 지시서(Markdown)."""
    config = load_scene(scene_path)
    step, entry = pass_entry(config, pass_id)
    plan = config["plan"]
    elements = {e["id"]: e for e in plan.get("elements", [])}
    history = [r for r in read_log(config) if r["pass"] == pass_id]
    lines = [f"# 패스 작업 지시서: {config['scene_id']} / {pass_id}", "",
             f"- 수정 대상: `{step['module']}`의 `{step['function']}`과 이 패스만 쓰는 보조 함수",
             f"- scene.json `data` 수정 허용 키: {', '.join(entry.get('data_keys', [])) or '없음(필요하면 보고)'}",
             f"- 판 예산: {plan.get('budget_versions', DEFAULT_BUDGET)}판, 이 패스 시도 {len(history)}회 기록됨", "",
             "## 그릴 요소", ""]
    for element_id in entry.get("covers", []) or []:
        e = elements[element_id]
        lines.append(f"- `{element_id}` {e['kind']}: box {e['box']} m, 몸체 {e['body']}, 재질 {e['material']}, "
                     f"이유 {e['reason']}, 연결 {', '.join(e.get('connects', [])) or '-'}")
    if not entry.get("covers"):
        lines.append("- 없음(화면 전체에 작용하는 패스)")
    lines += ["", f"덮으면 안 되는 요소: {', '.join(entry.get('must_not_cover', [])) or '없음'}", "",
              "## 합격 기준(이 패스)", ""] + [f"- {c}" for c in entry.get("criteria", [])]
    lines += ["", "## 용어 정의", ""] + [f"- **{k}**: {v}" for k, v in plan.get("terms", {}).items()]
    lines += ["", "## 금지", ""] + [f"- {x}" for x in FORBIDDEN]
    fixes = [r for r in history if r["verdict"] == "fix"]
    if fixes:
        lines += ["", "## 지난 검수의 수정 요청", ""]
        for r in fixes[-3:]:
            lines.append(f"- 시도 {r['attempt']} ({r['approach']}): 실패 {', '.join(r.get('failed', [])) or '-'} — {r.get('notes', '')}")
        same = [r for r in fixes if r["approach"] == fixes[-1]["approach"]]
        if len(same) >= SAME_APPROACH_LIMIT - 1:
            lines.append(f"- 방식 `{fixes[-1]['approach']}`은 이미 실패했다. 같은 방식이면 한 번 더 실패 시 정지된다. 다른 방식을 제안·적용한다.")
    scene_arg = Path(scene_path).as_posix()
    lines += ["", "## 실행", "", "```powershell",
              f"python automate/run.py adv-background --scene {scene_arg} --until {pass_id} --width 960",
              f"python automate/run.py adv-loop packet --scene {scene_arg} --pass {pass_id}",
              "```", "",
              "## 멈추고 보고할 조건", "",
              "- 코어 기능이 부족하다", "- 계획서의 요소·좌표가 모순된다", "- 같은 방식으로 두 번 개선이 없다",
              "- 덮으면 안 되는 요소를 건드리지 않고는 기준을 맞출 수 없다", "",
              "## 보고 형식", "",
              "- 바꾼 함수와 줄 범위, 쓴 방식 이름(approach, 짧은 영문 kebab-case), packet 폴더 경로",
              "- 스스로 확인한 합격 기준과 남은 문제. 판정은 Opus가 한다."]
    return "\n".join(lines) + "\n"


def dilated(mask, size=MASK_MARGIN_PX):
    if not mask.any():
        return mask
    image = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(size))
    return np.asarray(image) > 0


def union_mask(config, camera, element_ids):
    elements = {e["id"]: e for e in config["plan"].get("elements", [])}
    mask = np.zeros((camera.height, camera.width), bool)
    for element_id in element_ids:
        mask |= element_mask(elements[element_id]["box"], camera)
    return mask


def change_flags(before, after, cover, protect):
    """패스 전후 변화 분류. cover가 비면 전역 패스로 보고 구역 밖 검사는 하지 않는다."""
    a = np.asarray(before.convert("RGB")).astype(int)
    b = np.asarray(after.convert("RGB")).astype(int)
    changed = np.abs(a - b).max(axis=-1) > CHANGE_THRESHOLD
    total = changed.size
    flags = {"changed_ratio": round(float(changed.sum()) / total, 5), "global_pass": not cover.any()}
    if cover.any():
        outside = changed & ~cover
        flags["outside_cover_ratio"] = round(float(outside.sum()) / total, 5)
    violated = changed & protect & ~cover
    flags["must_not_cover_pixels"] = int(violated.sum())
    return flags, changed


def packet(scene_path, pass_id, width=None, out_dir=None):
    """Opus 검수 자료: 이전 패스까지/이 패스까지 화면, 차이 지도, 게임 합성 모의, 확대, 체크리스트."""
    config = load_scene(scene_path)
    step, entry = pass_entry(config, pass_id)
    ids = [p["id"] for p in config["passes"]]
    index = ids.index(pass_id)
    attempts = [r for r in read_log(config) if r["pass"] == pass_id]
    out = Path(out_dir) if out_dir else review_dir(config) / pass_id / f"attempt_{len(attempts) + 1:02d}"
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out}가 이미 있다. 기록(record) 후 새 시도로 만든다.")
    out.mkdir(parents=True, exist_ok=True)
    camera = Camera.from_config(config["camera"], width)
    name = build.output_paths(config, out)[1]
    if index > 0:
        build.run(scene_path, until=ids[index - 1], width=width, out_dir=out, quiet=True)
        (out / f"{name}_until_{ids[index - 1]}.png").replace(out / "before.png")
        before = Image.open(out / "before.png").convert("RGB")
    else:
        before = Image.new("RGB", (camera.width, camera.height))
        before.save(out / "before.png")
    build.run(scene_path, until=pass_id, width=width, out_dir=out, quiet=True)
    (out / f"{name}_until_{pass_id}.png").replace(out / "after.png")
    after = Image.open(out / "after.png").convert("RGB")
    cover = dilated(union_mask(config, camera, entry.get("covers", [])))
    protect = union_mask(config, camera, entry.get("must_not_cover", []))
    flags, changed = change_flags(before, after, cover, protect)
    save_map(out / "diff_map.png", changed, cover)
    game_mock(after).save(out / "game_mock.png")
    if cover.any():
        ys, xs = np.nonzero(cover)
        box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
        crop = after.crop(box)
        crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS).save(out / "zoom_2x.png")
        flags["cover_bbox_px"] = list(box)
    accepted = [r for r in attempts if r["verdict"] == "pass" and r.get("packet")]
    if accepted and (Path(accepted[-1]["packet"]) / "after.png").exists():
        previous = Image.open(Path(accepted[-1]["packet"]) / "after.png").convert("RGB")
        if previous.size == after.size:
            flags["vs_last_accepted_changed_ratio"] = change_flags(previous, after, cover, protect)[0]["changed_ratio"]
    plan = config["plan"]
    auto = []
    if flags["must_not_cover_pixels"]:
        auto.append(f"덮으면 안 되는 요소 영역 변화 {flags['must_not_cover_pixels']}화소(diff_map 빨강 확인)")
    if flags.get("outside_cover_ratio", 0) > 0:
        auto.append(f"담당 요소 밖 변화 {flags['outside_cover_ratio']:.3%}(그림자·조명 등 의도 여부 확인)")
    lines = [f"# 검수 자료: {config['scene_id']} / {pass_id} / {out.name}", "",
             "실제 표시 크기 판정은 `after.png`와 `game_mock.png`, 확대 `zoom_2x.png`는 여유 항목·원인 추적용이다.", "",
             "## 자동 표시", ""] + ([f"- {a}" for a in auto] or ["- 없음"]) + [
             "", "## 이 패스 합격 기준", ""] + [f"- [ ] {c}" for c in entry.get("criteria", [])]
    lines += ["", "## 필수(표시 크기)", ""]
    lines += [f"- [ ] {i} {t}" for i, t, _ in required_checklist(plan.get("conditions", []))]
    lines += [f"- [ ] {c['id']} {c['text']}" for c in plan.get("scene_checks", [])]
    lines += ["", "## 기록", "", "```powershell",
              f"python automate/run.py adv-loop record --scene {Path(scene_path).as_posix()} --pass {pass_id} "
              f"--verdict pass|fix|stop --approach 방식이름 --failed ID,ID --notes \"...\" --packet {out.as_posix()}",
              "```"]
    (out / "checklist.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    data = {"scene_id": config["scene_id"], "pass": pass_id, "packet": str(out), "flags": flags, "auto_flags": auto}
    (out / "packet.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def record(scene_path, pass_id, verdict, approach, failed=(), notes="", packet_dir=None):
    if verdict not in ("pass", "fix", "stop"):
        raise SystemExit("verdict는 pass, fix, stop 중 하나다")
    if not approach:
        raise SystemExit("approach(시도한 방식 이름)가 필요하다. 같은 방식 반복 판정에 쓴다.")
    config = load_scene(scene_path)
    pass_entry(config, pass_id)
    attempts = [r for r in read_log(config) if r["pass"] == pass_id]
    entry = {"time": datetime.now(KST).isoformat(timespec="seconds"), "pass": pass_id,
             "attempt": len(attempts) + 1, "verdict": verdict, "approach": approach,
             "failed": [f for f in failed if f], "notes": notes,
             "packet": str(Path(packet_dir).resolve()) if packet_dir else None}
    path = log_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def versions_saved(config):
    out, _ = build.output_paths(config)
    return sorted(p.name for p in out.glob("*_report.json")) if out.exists() else []


def status(scene_path):
    """패스별 상태와 정지 신호. stop 신호가 있으면 사용자 보고 전 진행하지 않는다."""
    config = load_scene(scene_path)
    plan = config.get("plan") or {}
    log = read_log(config)
    budget = plan.get("budget_versions", DEFAULT_BUDGET)
    saved = versions_saved(config)
    passes, signals = [], []
    for step in config["passes"]:
        rows = [r for r in log if r["pass"] == step["id"]]
        last = rows[-1] if rows else None
        streak, approach = 0, None
        for r in reversed(rows):
            if r["verdict"] != "fix" or (approach and r["approach"] != approach):
                break
            approach, streak = r["approach"], streak + 1
        passes.append({"pass": step["id"], "attempts": len(rows), "last": last["verdict"] if last else None,
                       "failed": last.get("failed", []) if last else [], "same_approach_fails": streak,
                       "approach": approach})
        if streak >= SAME_APPROACH_LIMIT:
            signals.append(f"정지: {step['id']}에서 방식 `{approach}`이 연속 {streak}회 실패. 전략을 바꾸고 사용자에게 보고한다.")
        if last and last["verdict"] == "stop":
            signals.append(f"정지: {step['id']} 검수가 stop으로 기록됐다. {last.get('notes', '')}")
    open_items = sorted({f for p in passes if p["last"] != "pass" for f in p["failed"]})
    if len(saved) >= budget:
        if open_items or any(p["last"] != "pass" for p in passes):
            signals.append(f"정지: 예산 {budget}판 도달, 미통과 {', '.join(open_items) or '패스 있음'}. 사용자에게 보고한다.")
        else:
            signals.append(f"예산 {budget}판 도달: 모든 패스 통과. 미해결 권장·여유는 기록하고 종료한다.")
    return {"scene_id": config["scene_id"], "budget_versions": budget, "versions_saved": len(saved),
            "passes": passes, "signals": signals, "stop": any(s.startswith("정지") for s in signals)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("brief", "packet", "record", "status"):
        p = sub.add_parser(command)
        p.add_argument("--scene", required=True, type=Path)
        if command != "status":
            p.add_argument("--pass", dest="pass_id", required=True)
    sub.choices["brief"].add_argument("--out", type=Path)
    sub.choices["packet"].add_argument("--width", type=int, help="검수 자료 가로 화소(기본: 출력 해상도)")
    sub.choices["packet"].add_argument("--out-dir", type=Path)
    rec = sub.choices["record"]
    rec.add_argument("--verdict", required=True)
    rec.add_argument("--approach", required=True)
    rec.add_argument("--failed", default="")
    rec.add_argument("--notes", default="")
    rec.add_argument("--packet", type=Path)
    args = parser.parse_args()
    if args.command == "brief":
        text = brief(args.scene, args.pass_id)
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        print(text)
    elif args.command == "packet":
        print(json.dumps(packet(args.scene, args.pass_id, args.width, args.out_dir), ensure_ascii=False, indent=2))
    elif args.command == "record":
        print(json.dumps(record(args.scene, args.pass_id, args.verdict, args.approach,
                                args.failed.split(","), args.notes, args.packet), ensure_ascii=False, indent=2))
    else:
        result = status(args.scene)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(2 if result["stop"] else 0)


if __name__ == "__main__":
    main()
