"""같은 조건의 반복 벤치마크 편차를 판정한다. 창을 열지 않고 측정도 실행하지 않는다."""

import argparse
import json
from pathlib import Path
from statistics import median


MIN_RUNS = 4
MAX_MEAN_DEVIATION_PERCENT = 5.0

# 하나라도 다르면 같은 실험이 아니다.
CONDITION_PATHS = (
    "scenario", "input_mode", "demo", "resolution", "render_driver", "audio_muted", "upscale_aa",
    "settings", "profile", "auto_input", "combat_cycle", "config_snapshot", "player_health_initial",
    "crowd_backend", "target_backend", "report_replay.input_sha256", "draw_breakdown.combat_activity.initial_enemies",
    "benchmark.target_fps", "benchmark.warmup_frames", "benchmark.measured_frames", "benchmark.paced",
    "actual_gl.renderer",
)


def lookup(result, path):
    for key in path.split("."):
        if not isinstance(result, dict):
            return None
        result = result.get(key)
    return result


def run_problems(result):
    """성능 판정 표본으로 쓸 수 없는 사유. 빈 목록이면 사용할 수 있다."""
    problems = []
    if result.get("status") != "completed" or not lookup(result, "benchmark.completed"):
        problems.append("측정을 완료하지 못했다.")
    enabled = sorted(key for key, value in (result.get("instrumentation") or {}).items() if value)
    if enabled:
        problems.append("계측 옵션이 켜져 있다: " + ", ".join(enabled))
    if lookup(result, "report_replay.checkpoint_states"):
        problems.append("화면 캡처를 실행했다.")
    finished = lookup(result, "report_replay.finished_frame")
    if finished is not None:
        problems.append(f"{finished}번 프레임에 교전이 끝났다.")
    if lookup(result, "benchmark.work_ms.mean") is None:
        problems.append("프레임 작업 시간이 없다.")
    return problems


def compare_runs(results, *, labels=None, limit_percent=MAX_MEAN_DEVIATION_PERCENT):
    """work 평균의 중앙값 대비 최대 편차로 합격을 판정한다. P99 편차는 참고값이다."""
    labels = labels or [f"run {index}" for index in range(1, len(results) + 1)]
    problems = [f"{label}: {problem}" for label, result in zip(labels, results)
                for problem in run_problems(result)]
    if len(results) < MIN_RUNS:
        problems.append(f"반복 실행이 {len(results)}회다. {MIN_RUNS}회 이상 필요하다.")
    for path in CONDITION_PATHS:
        if any(lookup(result, path) != lookup(results[0], path) for result in results[1:]):
            problems.append("실행 조건이 다르다: " + path)
    report = {"valid": not problems, "problems": problems, "limit_percent": limit_percent,
              "runs": [], "stable": False}
    if problems:
        return report
    report["runs"] = [{"label": label, **{key: result["benchmark"]["work_ms"][key]
                                           for key in ("mean", "p50", "p95", "p99", "max")}}
                      for label, result in zip(labels, results)]
    for key in ("mean", "p99"):
        values = [row[key] for row in report["runs"]]
        center = median(values)
        report[key + "_median_ms"] = center
        report[key + "_max_deviation_percent"] = max(abs(value - center) for value in values) / center * 100
    report["stable"] = report["mean_max_deviation_percent"] <= limit_percent
    return report


def render_comparison(report):
    lines = ["# 반복 측정 편차", ""]
    if not report["valid"]:
        return "\n".join(lines + ["판정 불가. 성능 비교에 사용하지 않는다.", ""] +
                         ["- " + problem for problem in report["problems"]]) + "\n"
    lines += ["| 실행 | 평균 ms | p50 | p95 | p99 | 최대 |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for row in report["runs"]:
        lines.append(f"| {row['label']} | " + " | ".join(f"{row[key]:.2f}" for key in
                     ("mean", "p50", "p95", "p99", "max")) + " |")
    verdict = "합격" if report["stable"] else "불합격"
    lines += ["", f"판정: **{verdict}**. 평균의 중앙값 {report['mean_median_ms']:.2f}ms, "
              f"최대 편차 {report['mean_max_deviation_percent']:.1f}% (합격선 {report['limit_percent']:.1f}%).",
              f"참고: P99 최대 편차 {report['p99_max_deviation_percent']:.1f}%.",
              "합격은 반복성만 뜻한다. 편차보다 작은 전후 차이는 개선으로 확정하지 않는다."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+", help="같은 조건으로 측정한 report.json 경로")
    parser.add_argument("--limit-percent", type=float, default=MAX_MEAN_DEVIATION_PERCENT)
    args = parser.parse_args()
    report = compare_runs([json.loads(path.read_text(encoding="utf-8")) for path in args.reports],
                          labels=[path.parent.name for path in args.reports], limit_percent=args.limit_percent)
    print(render_comparison(report), end="")
    return 0 if report["stable"] else (1 if report["valid"] else 2)


if __name__ == "__main__":
    raise SystemExit(main())
