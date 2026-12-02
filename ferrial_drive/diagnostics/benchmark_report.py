"""저장된 벤치마크 JSON으로 Markdown과 Flamegraph를 생성한다. 창을 열지 않는다."""

import argparse
from collections import Counter
import json
from math import ceil
from pathlib import Path

from .benchmark_flamegraph import write_flamegraph, write_frame_flamegraph


def number(value, digits=2):
    return "미측정" if value is None else f"{value:.{digits}f}"


def cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def budget_tier_details(benchmark):
    tiers = benchmark.get("budget_tiers")
    if not tiers:
        return []
    labels = {"minimum": "최소 보장", "recommended": "권장"}
    lines = ["", "| 등급 | 목표 FPS | 예산 ms | 초과 횟수 | 초과 % | 전 프레임 예산 이내 |",
             "| --- | ---: | ---: | ---: | ---: | --- |"]
    for name, tier in tiers.items():
        lines.append(f"| {labels.get(name, name)} | {tier['fps']} | {number(tier['budget_ms'])} | "
                     f"{tier['deadline_miss_count']} | {number(tier['deadline_miss_percent'])} | "
                     f"{tier['all_work_within_budget']} |")
    return lines + ["", "등급 판정은 프레임 작업 시간만 사용한다. 실측 FPS와 프레임 대기는 반영하지 않는다."]


DRAW_PARTS = (("draw_submit_ms", "그리기 단계 전체"), ("draw_call_ms", "└ 게임 그리기 호출"),
              ("draw_flush_ms", "└ flush"), ("draw_measure_ms", "└ 측정용 시작·종료 호출"))
INCLUDED_COSTS = (("draw_record_ms", "그리기 단계 · 함수 구간 기록"),
                  ("draw_memory_read_ms", "그리기 단계 · 메모리 카운터 조회"),
                  ("update_record_ms", "갱신 · 함수 구간 기록"),
                  ("update_memory_read_ms", "갱신 · 메모리 카운터 조회"))


def draw_stage_details(benchmark):
    """그리기 단계를 나누고 그 안에 섞인 계측 비용을 따로 보인다. 분해 값이 없는 원자료는 건너뛴다."""
    frames = [row for row in benchmark.get("frames", ()) if "draw_call_ms" in row]
    if not frames:
        return []

    def table_row(key, label):
        values = [row[key] for row in frames if key in row]
        if not values:
            return f"| {label} | 미측정 | 미측정 | 미측정 | 미측정 |"
        cells = (sum(values) / len(values), nearest_rank(values, .5), nearest_rank(values, .95), max(values))
        return f"| {label} | " + " | ".join(number(value) for value in cells) + " |"

    header = ["| 구간(ms) | 평균 | p50 | p95 | 최대 |", "| --- | ---: | ---: | ---: | ---: |"]
    return ["", "## 그리기 단계 분해", "",
            f"분포 표본 {len(frames)}프레임이다. `draw_submit_ms`는 순수한 렌더 제출 시간이 아니라 켜 둔 계측을 포함한 "
            "그리기 단계 전체의 wall 시간이다. 아래 세 구간의 평균을 더하면 전체 평균이 된다. 백분위는 더하지 않는다.",
            "", *header, *(table_row(key, label) for key, label in DRAW_PARTS), "",
            "계측 비용 중 직접 잰 항목이다. 위 구간에 이미 포함돼 있으므로 더하지 않는다. "
            "메모리 조회는 함수 구간 시간에도 포함된다.", "",
            *header, *(table_row(key, label) for key, label in INCLUDED_COSTS), "",
            "- 게임 그리기 호출에는 대상 선택·데이터 준비·업로드·GL 호출·드라이버 대기와 계측 비용이 섞여 있다.",
            "- flush에는 남은 정점의 제출과 그 안의 드라이버 대기가 포함된다. GPU 실행 시간이 아니다.",
            "- 감싼 함수의 진입·복귀, 보조 계측, 캐시·대기 변화는 분리하지 않았다. "
            "표의 값을 빼도 계측 없는 실행 시간이 되지 않는다."]


ALIVE_BUCKETS = (("0기", 0, 0), ("1기", 1, 1), ("2~10기", 2, 10), ("11~100기", 11, 100),
                 ("101~500기", 101, 500), ("501기 이상", 501, None))


def nearest_rank(values, fraction):
    ordered = sorted(values)
    return ordered[max(0, ceil(len(ordered) * fraction) - 1)]


def alive_bucket_details(benchmark):
    """교전 중 프레임을 생존 적 수로 나누고, 교전 종료 뒤 프레임은 따로 둔다."""
    frames = [row for row in benchmark.get("frames", ()) if "alive_enemies" in row]
    if not frames:
        return []
    groups = [(f"교전 중 · {label}", [row for row in frames if row["combat_result"] == "running"
               and row["alive_enemies"] >= low and (high is None or row["alive_enemies"] <= high)])
              for label, low, high in ALIVE_BUCKETS]
    groups += [(f"교전 종료 뒤 · {label}", [row for row in frames if row["combat_result"] == result])
               for label, result in (("승리", "victory"), ("패배", "defeat"))]
    budget = 1000 / benchmark["target_fps"] if benchmark.get("target_fps") else None
    lines = ["", "### 생존 적 수별 구간", "",
             f"보존한 {len(frames)}프레임 전체를 나눈다. 느린 프레임만 고른 값이 아니다. 생존 수는 각 프레임의 update 뒤 값이다.",
             "", "| 구간 | 프레임 | 작업 평균 ms | p50 | p95 | update 평균 | draw 전체 평균 | 평균 간격 FPS | 예산 초과 % | 적 탄환 평균 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for label, rows in groups:
        if not rows:
            continue
        mean = lambda key: sum(row.get(key, 0) for row in rows) / len(rows)
        work = [row["work_ms"] for row in rows]
        interval = mean("interval_ms")
        missed = None if budget is None else 100 * sum(value > budget for value in work) / len(work)
        lines.append(f"| {label} | {len(rows)} | {number(mean('work_ms'))} | {number(nearest_rank(work, .5))} | "
                     f"{number(nearest_rank(work, .95))} | {number(mean('update_ms'))} | {number(mean('draw_submit_ms'))} | "
                     f"{number(1000 / interval if interval else None)} | {number(missed)} | {number(mean('enemy_projectiles'))} |")
    return lines


DRAWN_BUCKETS = (("0기", 0, 0), ("1~50기", 1, 50), ("51~150기", 51, 150), ("151~300기", 151, 300),
                 ("301~500기", 301, 500), ("501~700기", 501, 700), ("701기 이상", 701, None))


def drawn_bucket_details(benchmark):
    """교전 중 프레임을 그리기 대상 적 수로 나눠 CPU 단계와 GPU 경과를 나란히 둔다."""
    frames = [row for row in benchmark.get("frames", ())
              if "drawn_enemies" in row and row.get("combat_result") == "running"]
    if not frames:
        return []
    budget = 1000 / benchmark["target_fps"] if benchmark.get("target_fps") else None
    lines = ["", "### 그린 적 수별 구간", "",
             f"교전 중 {len(frames)}프레임 전체를 나눈다. 그린 적 수는 화면과 여유 200px 안의 그리기 대상이며 겹침에 가려진 적을 포함한다.",
             "draw 전체는 CPU 경과이고 GPU는 같은 프레임의 draw+flush 질의 값이다. GPU 값에는 제출 간격이 포함될 수 있어 GPU 병목을 확정하지 않는다.",
             "", "| 그린 적 | 프레임 | 작업 평균 ms | p95 | update 평균 | draw 전체 평균 | GPU 평균 ms | GPU p95 | GPU 표본 | 평균 간격 FPS | 예산 초과 % | 생존 적 평균 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for label, low, high in DRAWN_BUCKETS:
        rows = [row for row in frames if row["drawn_enemies"] >= low and (high is None or row["drawn_enemies"] <= high)]
        if not rows:
            continue
        mean = lambda key: sum(row.get(key, 0) for row in rows) / len(rows)
        work = [row["work_ms"] for row in rows]
        gpu = [row["gpu_draw_ms"] for row in rows if "gpu_draw_ms" in row]
        interval = mean("interval_ms")
        missed = None if budget is None else 100 * sum(value > budget for value in work) / len(work)
        lines.append(f"| {label} | {len(rows)} | {number(mean('work_ms'))} | {number(nearest_rank(work, .95))} | "
                     f"{number(mean('update_ms'))} | {number(mean('draw_submit_ms'))} | "
                     f"{number(sum(gpu) / len(gpu) if gpu else None)} | {number(nearest_rank(gpu, .95) if gpu else None)} | "
                     f"{len(gpu)} | {number(1000 / interval if interval else None)} | {number(missed)} | "
                     f"{number(mean('alive_enemies'))} |")
    return lines


def worst_frame_details(benchmark, limit=5):
    """계측 옵션과 무관하게 급등 프레임을 드러낸다. 평균에는 이 프레임들이 포함돼 있다."""
    frames = [row for row in benchmark.get("frames", ()) if "work_ms" in row]
    if not frames:
        return []
    ranked = sorted(enumerate(frames, 1), key=lambda item: -item[1]["work_ms"])[:limit]
    lines = ["", "### 가장 느린 프레임", "",
             "| 프레임 | 작업 ms | events | update | draw 전체 | present | 생존 적 | 교전 상태 |",
             "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for position, row in ranked:
        phases = " | ".join(number(row.get(key)) for key in
                            ("events_ms", "update_ms", "draw_submit_ms", "present_ms"))
        lines.append(f"| {row.get('frame', position)} | {number(row['work_ms'])} | {phases} | "
                     f"{row.get('alive_enemies', '—')} | {row.get('combat_result', '—')} |")
    return lines


def slow_frame_details(benchmark):
    if "function_timing_columns" not in benchmark:
        return []
    rows = sorted((row for row in benchmark.get("frames", ()) if "combat_events" in row),
                  key=lambda row: (-row["work_ms"], row["frame"]))
    lines = ["", "## 느린 프레임과 전투 이벤트", "",
             f"보존한 표본에서 작업 예산 {number(benchmark.get('budget_ms'))}ms를 넘긴 {len(rows)}프레임이다. "
             "시간은 첫 측정 프레임 기준이며, 함수별 wall 시간에는 대기와 하위 호출이 포함된다. "
             "자체 시간은 계측된 하위 호출을 뺀 값이다."]
    if not rows:
        return lines
    lines += ["", "| 프레임 / 시간 | 작업 ms | 전투 이벤트 / 상태 | 함수별 시간 (포함 / 자체 ms · 호출 수) |",
              "| --- | ---: | --- | --- |"]
    labels = benchmark.get("function_scopes", {})
    for row in rows:
        event_lines, relevant = [], set()
        for event in row["combat_events"]:
            kind = event["type"]
            if kind == "gun_fire":
                followup = " · 후속" if event["followup"] else ""
                event_lines.append(f"총격 {event['count']}회 · 총기 슬롯 {event['gun_slot']}{followup}")
                relevant.add("RangedCombat.fire_followup" if event["followup"] else "RangedCombat.update")
            elif kind == "back_weapon_fire":
                event_lines.append(f"백웨폰 미사일 {event['count']}발")
                relevant.add("SwapActions.launch")
            elif kind == "loadout_transition_start":
                event_lines.append("로드아웃 전환 시작")
                relevant.add("MovementApplication.perform_hud_action")
            elif kind == "loadout_changed":
                event_lines.append(f"로드아웃 {event['from']} → {event['to']}")
                relevant.add("MovementHud.perform(loadout)")
        masks = row.get("hud_panel_masks", ())
        if masks:
            restored = sum(e["reason"] == "restored" for e in masks)
            callers = ", ".join(sorted({e["hud"] for e in masks}))
            event_lines.append(f"패널 마스크 {len(masks)}개 생성 {number(sum(e['build_ns'] for e in masks) / 1e6)}ms"
                               f" (새 키 {len(masks) - restored} · 재생성 {restored}) · {callers}")
        relevant.update(scope for scope in row["function_timings_ns"] if scope.startswith("Live2DPortrait."))
        state = row["combat_state"]
        weapon = {"ranged": "원거리", "melee": "근접"}.get(state["weapon_kind"], state["weapon_kind"])
        transition = " · 전환 중" if state["loadout_transition"] else ""
        event_lines.append(f"로드아웃 {state['loadout']} · {weapon}{transition}")
        timings = sorted(row["function_timings_ns"].items(), key=lambda item: -item[1][2])
        functions = [f"`{labels.get(scope, scope)}` {number(wall / 1e6)} / {number(own / 1e6)} · {calls}회"
                     for index, (scope, (calls, wall, own)) in enumerate(timings) if index < 5 or scope in relevant]
        lines.append(f"| {row['frame']} / {number(row['session_ms'] / 1000)}초 | {number(row['work_ms'])} | "
                     f"{cell('<br>'.join(event_lines))} | {cell('<br>'.join(functions))} |")
    lines += ["", "표에 자체 시간 상위 5개와 이벤트에 해당하는 함수를 표시한다. 해당 프레임의 전체 함수는 원자료에 있다."]
    return lines


def panel_mask_details(benchmark):
    """보존한 프레임 표본의 패널 마스크 생성을 HUD 구성요소별로 모은다. 생성이 없으면 절을 만들지 않는다."""
    frames = benchmark.get("frames", ())
    rows = [row for row in frames if row.get("hud_panel_masks")]
    if not rows:
        return []
    groups = {}
    for row in rows:
        for e in row["hud_panel_masks"]:
            group = groups.setdefault(e["hud"], dict(count=0, restored=0, evicted=0, ns=0, frames=set(), sizes=set()))
            group["count"] += 1
            group["restored"] += e["reason"] == "restored"
            group["evicted"] += e["evicted"]
            group["ns"] += e["build_ns"]
            group["frames"].add(row["frame"])
            group["sizes"].add((e["width"], e["height"], e["samples"]))
    lines = ["", "## 패널 마스크 생성", "",
             f"보존한 표본 {len(frames)}프레임 중 {len(rows)}프레임에서 마스크를 새로 그렸다. 새 키는 처음 본 모양·색·배율이고, "
             "재생성은 그린 적 있으나 캐시에서 밀려나 다시 그린 키다. 크기 종류가 많으면 모양이 움직이는 패널이다. "
             "생성 시간은 렌더 타깃 그리기만이며 GPU 실행은 포함하지 않는다.", "",
             "| HUD 구성요소 | 생성 수 | 재생성 | 밀려난 마스크 | 생성 프레임 | 크기 종류 | 합계 ms | 생성당 ms |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, g in sorted(groups.items(), key=lambda item: -item[1]["ns"]):
        lines.append(f"| {cell(name)} | {g['count']} | {g['restored']} | {g['evicted']} | {len(g['frames'])} | "
                     f"{len(g['sizes'])} | {number(g['ns'] / 1e6)} | {number(g['ns'] / 1e6 / g['count'], 3)} |")
    worst = sorted(rows, key=lambda row: -sum(e["build_ns"] for e in row["hud_panel_masks"]))[:10]
    lines += ["", "| 프레임 | 작업 ms | 생성 수 | 생성 ms | 구성요소 (새 키 / 재생성) |", "| ---: | ---: | ---: | ---: | --- |"]
    for row in worst:
        masks = row["hud_panel_masks"]
        parts = {}
        for e in masks:
            pair = parts.setdefault(e["hud"], [0, 0])
            pair[e["reason"] == "restored"] += 1
        detail = ", ".join(f"{name} {new} / {old}" for name, (new, old) in parts.items())
        lines.append(f"| {row['frame']} | {number(row.get('work_ms'))} | {len(masks)} | "
                     f"{number(sum(e['build_ns'] for e in masks) / 1e6)} | {cell(detail)} |")
    return lines


def atlas_reset_details(benchmark):
    frames = benchmark.get("frames", ())
    resets = {row["frame"] for row in frames if any(e["reset"] for e in row.get("hud_atlas_uploads", ()))}
    if not resets:
        return []
    lines = ["", "## 고정 HUD 아틀라스 초기화", "",
             "초기화 유발 항목과 해당 프레임·바로 다음 프레임의 비용 상위 8개 업로드다. "
             "복구는 직전 페이지에 있던 키를 뜻한다. 전체 항목과 키는 JSON에 기록한다.", "",
             "| 프레임 | HUD | 문자열 | 글꼴 / 종류 | 상태 | 표면 ms | 패킹 ms | 업로드 ms | 조회 전체 ms |",
             "| ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: |"]
    for row in frames:
        if row["frame"] not in resets and row["frame"] - 1 not in resets:
            continue
        entries = sorted(row.get("hud_atlas_uploads", ()), key=lambda e: -e["total_ns"])
        for i, e in enumerate(entries):
            if i >= 8 and not e["reset"]:
                continue
            status = "복구" if e["restored"] else "새 키"
            if e["reset"]:
                status += " · 초기화 유발"
            costs = " | ".join(number(e.get(k, 0) / 1e6, 3)
                               for k in ("surface_ns", "atlas_pack_ns", "atlas_upload_ns", "total_ns"))
            lines.append(f"| {row['frame']} | {cell(e['hud'])} | {cell(e['text'])} | "
                         f"{cell(e['role'])} / {e['kind']} | {status} | {costs} |")
    return lines


def dialogue_frame_details(benchmark):
    rows = sorted((row for row in benchmark.get("frames", ()) if "dialogue_timings_ns" in row),
                  key=lambda row: (-row["work_ms"], row["frame"]))
    if not rows:
        return []
    lines = ["", "## 느린 프레임의 대화창", "",
             "대화창 안에서 계측한 포함 시간이다. 본문 배치·글자 측정은 텍스트에 포함한다. "
             "스캔라인 내부의 호출은 스캔라인에 집계한다.", "",
             "| 프레임 / 시간 | 작업 ms | 대화창 합계 ms | 텍스트 ms | 필터 폴리곤 ms | 스캔라인 ms | 기타 ms |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in rows:
        timings = row["dialogue_timings_ns"]
        phases = " | ".join(number(timings[key] / 1e6) if key in timings else "—"
                            for key in ("text", "filtered_polygons", "scanlines", "other"))
        lines.append(f"| {row['frame']} / {number(row['session_ms'] / 1000)}초 | {number(row['work_ms'])} | "
                     f"{number(sum(timings.values()) / 1e6)} | {phases} |")
    return lines


def live_combat_frames(benchmark):
    return sorted((row for row in benchmark.get("frames", ()) if row.get("live_combat_stacks")),
                  key=lambda row: (-row["work_ms"], row["frame"]))


def frame_flamegraph_path(row):
    return f"flamegraphs/frame-{row['frame']:06d}.svg"


def live_combat_frame_details(rows):
    if not rows:
        return []
    lines = ["", "## 느린 프레임의 전투 모션", "",
             "`draw_live_combat_motion`을 실행한 예산 초과 프레임이다. 각 호출 경로의 자체 시간을 "
             "가장 가까운 계측 구간에 한 번만 집계했다. 그림자 준비에는 캐스터 표면 생성이 포함된다.", "",
             "| 프레임 / 시간 | 작업 ms | 모션 합계 ms | 포즈 준비 | 그림자 준비 | 그림자 제출 | 파츠 합성 | 기타 | Flamegraph |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    phase_order = ("pose_prepare", "shadow_prepare", "shadow_submit", "parts_compose", "other")
    for row in rows:
        phase_ns = Counter()
        for entry in row["live_combat_stacks"]:
            phase = next((scope.split(".", 2)[1] for scope in reversed(entry["stack"])
                          if scope.startswith("live_combat.")), "other")
            phase_ns[phase] += entry["self_wall_ns"]
        phases = " | ".join(number(phase_ns[key] / 1e6) if key in phase_ns else "—" for key in phase_order)
        lines.append(f"| {row['frame']} / {number(row['session_ms'] / 1000)}초 | {number(row['work_ms'])} | "
                     f"{number(sum(phase_ns.values()) / 1e6)} | {phases} | [열기]({frame_flamegraph_path(row)}) |")
    return lines


def memory_summary(result):
    samples = result.get("resource_samples", [])
    part = result.get("part_renderer") or {}

    def peak(values):
        return max((value for value in values if value is not None), default=None)

    return {
        "ram_working_set": peak(row["ram"].get("peak_working_set_bytes") for row in samples),
        "ram_private": peak(row["ram"].get("private_bytes") for row in samples),
        "vram_dedicated": peak(row["vram"].get("dedicated_bytes") for row in samples),
        "gpu_shared": peak(row["vram"].get("shared_bytes") for row in samples),
        "gpu_local": peak(row.get("dxgi", {}).get("local_bytes") for row in samples),
        "gpu_nonlocal": peak(row.get("dxgi", {}).get("nonlocal_bytes") for row in samples),
        "atlas_storage": part.get("peak_gpu_storage_bytes"),
        "atlas_uploads": part.get("uploaded_bytes"),
        "atlas_reads_on_upload": part.get("read_bytes_on_upload"),
    }


def mib(value):
    return number(value / 2**20 if value is not None else None)


def render_report(result, limits=None, *, flamegraph=False, ground_flamegraph=False):
    """누락·실패 결과는 미측정으로 표시하고 실제 측정값만 표로 만든다."""
    lines = ["# 전투 성능 측정 보고서", "", "## 실행 조건", "",
             "| 항목 | 값 |", "| --- | --- |"]
    profile = result.get("profile", {})
    settings = result.get("settings", {})
    part = result.get("part_renderer") or {}
    mesh = result.get("player_mesh")
    if mesh:
        player_rows = (
            ("플레이어 메시 카탈로그", mesh.get("source", "미확인")),
            ("플레이어 텍스처 품질 / 해상도", f"{settings.get('texture_quality', '미확인')} / {mesh.get('texture_size')}²"),
            ("플레이어 메시 GPU 저장량(MiB)", mib(mesh.get("gpu_storage_bytes"))),
            ("플레이어 메시 삼각형 합계", sum(mesh.get("triangles", {}).values())),
            ("메시 제출 누계 / 본체·그림자·잔상·투사체",
             " / ".join(str(mesh.get(name, "미확인")) for name in
                        ("body_draws", "shadow_draws", "echo_draws", "missile_draws"))),
        )
    else:
        player_rows = (
            ("텍스처 품질 / 파츠 가로·세로 배율", f"{settings.get('texture_quality', '미확인')} / {part.get('texture_scale', '미확인')}"),
            ("파츠 캡처 FPS / 방향 보간 Hz", f"{part.get('capture_sample_fps', '미확인')} / {part.get('direction_sample_fps', '미확인')}"),
        )
    for name, value in (
        ("상태", result.get("status", "미확인")), ("측정 시각", result.get("measured_at", "미확인")),
        ("장면 / 입력", f"{result.get('scenario', '미확인')} / {result.get('input_mode', '미확인')}"),
        ("도형 시연", result.get("demo", "미확인")),
        ("해상도", result.get("resolution", "미확인")),
        *player_rows,
        ("GPU", result.get("actual_gl", {}).get("renderer", "미확인")),
        ("CPU", result.get("host", {}).get("processor_name", result.get("host", {}).get("processor", "미확인"))),
        ("자원 제한 사용", profile.get("resource_limits_enabled", "미확인")),
        ("자원 제한 요청", profile.get("resource_limits", "미확인")),
        ("GPU 기능 가드", profile.get("gpu_profile", "미확인")),
        ("기능 위반", result.get("gpu_profile", {}).get("violations", "미확인 / 가드 비활성")),
        ("군집 backend / 표적 backend",
         f"{result.get('crowd_backend', '미확인')} / {result.get('target_backend', '미확인')}"),
        ("군집 backend 대체 사유", result.get("crowd_backend_reason") or "없음"),
        ("PyOpenGL 호출별 오류 검사",
         {True: "켬", False: "끔"}.get(result.get("pyopengl_per_call_error_check"), "미확인")),
        ("계측 옵션", result.get("instrumentation", "미확인")),
        ("로딩 시간(초)", number(result.get("load_seconds"))),
    ):
        lines.append(f"| {name} | {cell(value)} |")
    if trace := result.get("full_call_trace"):
        lines += ["", f"[전수 호출 함수 표]({trace['file']}) · 추적 프레임 {trace['frames']}",
                  "전체 호출 프로파일러의 비용이 해당 프레임의 작업 시간에 포함된다."]
    if replay := result.get("report_replay"):
        lines += ["", f"직접 조작 보고서 기반 입력 재구성. 원본 {cell(replay['source'])}, 시드 {replay['seed']}.",
                  "이동·커서·근접 입력과 궁극기 시작 시점은 추정값이다."]
        if replay.get("input_sha256"):
            lines.append(f"[프레임별 입력]({replay['input_file']}) SHA-256 `{replay['input_sha256']}`.")
        if replay.get("checkpoint_states"):
            lines.append("화질 대조용 실행. 캡처가 GPU 동기화를 바꾸므로 성능 판정에는 사용하지 않는다.")
    elif result.get("auto_input"):
        lines += ["", "자동 입력: `" + cell(json.dumps(result["auto_input"], ensure_ascii=False)) + "`."]
        if result.get("combat_cycle", result.get("atlas_cycle")):
            lines.append("측정 중 원형 조준·이동·무기 교체를 연속 실행한다.")
        else:
            lines.append("2초 주기 초기화·무장 전환·조준 비용을 포함한다.")
    if result.get("error"):
        lines += ["", "실행 오류: " + cell(result["error"])]
    if stop := result.get("memory_stop"):
        lines += ["", f"커밋 메모리 상한에 가까워 {stop['frame']}번째 프레임을 시작하기 전에 종료했다. "
                  f"사용량 {mib(stop['commit_bytes'])} MiB / 상한 {mib(stop['limit_bytes'])} MiB. "
                  f"종료 여유 {mib(stop['reserve_bytes'])} MiB."]

    benchmark = result.get("benchmark")
    if benchmark is not None:
        lines += ["", "## 프레임 측정", "",
                  f"목표 {number(benchmark.get('target_fps'))} FPS / 예산 {number(benchmark.get('budget_ms'))}ms. "
                  f"완료: {benchmark.get('completed')}. 목표 충족: {benchmark.get('target_met')}.",
                  f"실측 {number(benchmark.get('observed_fps'))} FPS. "
                  f"예산 초과 {benchmark.get('deadline_miss_count', '미측정')}회 "
                  f"({number(benchmark.get('deadline_miss_percent'))}%).",
                  f"준비 {benchmark.get('warmup_frames')}프레임 / 측정 전체 {benchmark.get('total_measured_frames')}프레임 / "
                  f"분포 표본 {benchmark.get('measured_frames')}프레임. "
                  f"프레임 대기: {benchmark.get('paced')}. VSync: {benchmark.get('vsync')}.", "",
                  "| 구간(ms) | 평균 | p50 | p95 | p99 | 최대 |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
        rows = [("프레임 작업", benchmark.get("work_ms"))]
        rows += list(benchmark.get("cpu_ms", {}).items())
        rows.append(("GPU draw elapsed", benchmark.get("gpu_draw_elapsed_ms")))
        for label, values in rows:
            values = values or {}
            lines.append("| " + label + " | " + " | ".join(number(values.get(key)) for key in ("mean", "p50", "p95", "p99", "max")) + " |")
        lines += budget_tier_details(benchmark)
        lines += draw_stage_details(benchmark)
        lines += alive_bucket_details(benchmark)
        lines += drawn_bucket_details(benchmark)
        lines += worst_frame_details(benchmark)
        if excluded := benchmark.get("excluded_capture_seconds"):
            lines += ["", f"화면 캡처 {number(excluded)}초는 구간·작업 시간과 실측 FPS에서 제외했다. "
                      "읽기 되돌림은 GPU를 동기화하므로 앞뒤 프레임에 영향이 남는다."]
        lines += slow_frame_details(benchmark)
        lines += panel_mask_details(benchmark)
        lines += atlas_reset_details(benchmark)
        lines += dialogue_frame_details(benchmark)
        lines += live_combat_frame_details(live_combat_frames(benchmark))
    else:
        lines += ["", "프레임 측정값 없음. 실행 실패를 성능 통과로 판정하지 않는다."]

    if benchmark and "phase_memory" in benchmark:
        memory = benchmark["phase_memory"]
        lines += ["", "## 프레임 구간별 메모리 변화", "",
                  f"전체 유효 {memory['valid_frames']}프레임 · 조회 실패 {memory['missing_frames']}프레임. "
                  "프로세스 전체의 구간 전후 차이다. update는 아래 함수별 측정과 겹친다.", "",
                  "| 구간 | Working Set 순변화 MiB | 최대 증가 MiB (프레임) | Private Bytes 순변화 MiB | 최대 증가 MiB (프레임) |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for phase, values in memory["paths"].items():
            cells = [phase]
            for key in ("working_set_bytes", "private_bytes"):
                cells.append(f"{values[key]/2**20:+.2f}")
                cells.append(f"{values.get(key + '_max_growth', 0)/2**20:.2f} ({values.get(key + '_max_frame', '—')})")
            lines.append("| " + " | ".join(cells) + " |")
    probe = result.get("draw_breakdown", {})
    if "memory_paths" in probe:
        memory = probe["memory_paths"]
        lines += ["", "## 호출 경로별 메모리 변화", "",
                  f"측정 {memory['valid_frames']}프레임 · 카운터 조회 실패 {memory['missing_frames']}프레임. "
                  "프레임 안에서 관측한 프로세스 전체 변화다. 다른 스레드와 OS의 상주 페이지 변동도 포함한다.",
                  "", "| 경로 | 호출 | Working Set 순변화 MiB | 증가 프레임 | 최대 증가 MiB (프레임) | Private Bytes 순변화 MiB |",
                  "| --- | ---: | ---: | ---: | ---: | ---: |"]
        for path, values in sorted(memory["paths"].items(), key=lambda item: -item[1]["working_set_bytes"]):
            peak = values.get("working_set_bytes_max_growth", 0) / 2**20
            frame = values.get("working_set_bytes_max_frame", "—")
            lines.append(f"| {path} | {values.get('calls', '—')} | {values['working_set_bytes']/2**20:+.2f} "
                         f"| {values.get('working_set_bytes_growth_frames', 0)} | {peak:.2f} ({frame}) "
                         f"| {values['private_bytes']/2**20:+.2f} |")
    if flamegraph:
        lines += ["", "## Flamegraph", "",
                  "[Flamegraph 열기](flamegraph.svg). 계측 구간의 호출 경로와 누적 wall 시간을 표시한다. "
                  "블록에 마우스를 올리면 경로 전체와 포함·자체 시간을 볼 수 있다."]
    if ground_flamegraph:
        lines += ["", "[지면 효과 확대 Flamegraph](ground-effects-flamegraph.svg). 지면 효과 시간만을 분모로 표시한다."]
    ground_gpu = [(label, probe.get("gpu_pass_elapsed_ms", {}).get(name) or {}) for name, label in (
        ("ground_effects_upload", "인스턴스 데이터 업로드"), ("ground_effects_draw", "인스턴스 그리기"))]
    if any(values.get("count") for _, values in ground_gpu):
        lines += ["", "## 지면 효과 GPU 시간", "",
                  "GL 시간 질의의 호출당 경과 시간이다.", "",
                  "| 구간 | 표본 수 | 평균 ms | P95 ms | 최대 ms |", "| --- | ---: | ---: | ---: | ---: |"]
        for label, values in ground_gpu:
            lines.append("| " + label + " | " + " | ".join(number(values.get(key))
                         for key in ("count", "mean", "p95", "max")) + " |")
    combat = probe.get("combat_activity")
    if combat and not combat.get("sampled_frames") and result.get("report_replay"):
        lines += ["", "## 교전 부하", "", f"초기 적 {combat['initial_enemies']}기. 교전 상태의 프레임별 집계는 상세 실행에 기록한다."]
    elif combat:
        lines += ["", "## 교전 부하", "",
                  f"초기 적 {combat['initial_enemies']}기. 실행 상태가 running인 표본 "
                  f"{combat['running_frames']} / {combat['sampled_frames']}프레임. "
                  f"Overdrive {combat['overdrive_frames']}프레임. "
                  f"일시정지·메뉴 {combat.get('paused_frames', '미측정')}프레임. "
                  f"원거리 무장 {combat.get('ranged_frames', '미측정')}프레임.", "",
                  "| 항목 | 평균 | 최대 |", "| --- | ---: | ---: |"]
        for key in ("alive_enemies", "enemy_projectiles", "player_projectiles"):
            lines.append(f"| {key} | {number(combat['mean'].get(key))} | {combat['peak'].get(key, '미측정')} |")
        lines += ["", f"생존 적 최소 {combat['alive_min']}기. 마지막 교전 상태: {combat['final_result']}.",
                  "적 수·투사체 수는 각 측정 update 직후 표본이다. 종료·일시정지 구간이 포함되면 별도 조작 구간으로 재측정한다.",
                  "마지막 적 렌더링 통계(전체 평균 아님): `" + cell(json.dumps(combat.get("enemy_rendering_last"), ensure_ascii=False)) + "`."]

    frames = probe.get("frames", 0)
    if probe.get("ground_effects_backend"):
        stats = probe.get("ground_effects_per_frame", {})
        lines += ["", "## 지면 효과 배치", "",
                  f"경로: {probe['ground_effects_backend']}. 앞·뒤 레이어 합산 프레임 평균: "
                  f"입자 제출 {number(stats.get('particles'))}개, 드로우 {number(stats.get('submits'))}회, "
                  f"업로드 {number(stats.get('upload_bytes'))}bytes, 버퍼 재할당 {number(stats.get('buffer_allocations'))}회."]
    measurements = probe.get("timings", {}).get("measurements", [])
    if frames and measurements:
        lines += ["", "## 처리 구간", "", "부모와 자식의 inclusive wall 시간은 중복된다. "
                  "큰 값은 조사 후보이며 GPU 병목이나 제거 가능한 비용으로 확정하지 않는다.", "",
                  f"전체 측정 {frames}프레임의 평균이며 일시정지·메뉴 프레임을 포함한다. "
                  "프레임 분포 표본과 대상이 다르면 두 표의 값을 빼거나 비율로 만들지 않는다.", "",
                  "| 구간 | 호출/프레임 | 포함 ms/프레임 | 자체 ms/프레임 |",
                  "| --- | ---: | ---: | ---: |"]
        for row in measurements[:25]:
            label = row["name"]
            lines.append(f"| {label} | {number(row['calls']/frames)} | {number(row['total_ns']/frames/1e6)} | "
                         f"{number(probe.get('self_ms_per_frame', {}).get(label))} |")
    if result.get("comparisons"):
        lines += ["", "## 조건별 측정", "", "각 회차의 측정값을 개별 표시한다. 상단 프레임 표는 마지막 조건이다.", "",
                  "| 회차 | 조건 | FPS | work p95(ms) | 예산 초과(%) | 완료 | 생존 적 평균 | 진행 프레임 |",
                  "| --- | --- | ---: | ---: | ---: | --- | ---: | ---: |"]
        for row in result["comparisons"]:
            values = row["benchmark"]
            activity = row.get("draw_breakdown", {}).get("combat_activity") or {}
            lines.append(f"| {row['round']} | {row['variant']} | {number(values.get('observed_fps'))} | "
                         f"{number((values.get('work_ms') or {}).get('p95'))} | "
                         f"{number(values.get('deadline_miss_percent'))} | {values.get('completed')} | "
                         f"{number(activity.get('mean', {}).get('alive_enemies'))} | {activity.get('running_frames', '미측정')} |")

    if result.get("resource_samples") is not None:
        memory = memory_summary(result)
        lines += ["", "## 메모리와 아틀라스", "", "| 지표 | MiB |", "| --- | ---: |"]
        for key, label in (("ram_working_set", "프로세스 RAM 최대 Working Set"),
                           ("ram_private", "프로세스 최대 Private Bytes 표본"),
                           ("vram_dedicated", "WDDM 전용 GPU 메모리 최대 표본"),
                           ("gpu_shared", "WDDM 공유 GPU 메모리 최대 표본"),
                           ("gpu_local", "DXGI 로컬 GPU 세그먼트 최대 표본"),
                           ("gpu_nonlocal", "DXGI 비로컬 GPU 세그먼트 최대 표본"),
                           ("atlas_storage", "플레이어 GPU 아틀라스 저장량 피크"),
                           ("atlas_uploads", "플레이어 텍스처 업로드 누계"),
                           ("atlas_reads_on_upload", "업로드한 페이지의 압축 파일 크기 누계")):
            lines.append(f"| {label} | {mib(memory[key])} |")
        part = result.get("part_renderer") or {}
        hits, misses = part.get("cache_hits"), part.get("cache_misses")
        total = hits + misses if hits is not None and misses is not None else 0
        if total:
            lines += ["", f"앱의 아틀라스 페이지 캐시 hit {hits:,} ({hits / total:.1%}), miss {misses:,} ({misses / total:.1%}). "
                      f"집계 범위는 {part.get('cache_scope', '리소스 조회')}다."]
        cache = result.get("gpu_hardware_texture_cache") or {}
        if not cache.get("available"):
            lines += ["", "GPU 하드웨어 텍스처 캐시 hit/miss 비율은 미수집. " + cell(cache.get("reason", ""))]
        lines += ["", "VRAM과 Private Bytes의 피크는 시작·종료 및 30프레임 간격의 표본 기준이다. 아틀라스 저장량은 텍스처 페이로드 기준이다."]
        if result.get("dxgi_sampling") == "outside_frames_or_pdh_missing":
            lines += ["", "DXGI는 로딩 직후·측정 종료 후와 PDH 값이 없는 표본에서만 조회한다. "
                      "PDH 값이 있으면 DXGI 최대 표본은 프레임 중의 피크가 아니다."]

    limits = limits or {}
    ground_rows = [row for row in result.get("comparisons", [])
                   if row.get("draw_breakdown", {}).get("ground_effects_per_frame")]
    if ground_rows:
        lines += ["", "## 지면 효과 조건별 측정", "",
                  "| 회차 | 조건 | 지면 효과 ms/프레임 | 입자 제출/프레임 | 드로우/프레임 |",
                  "| --- | --- | ---: | ---: | ---: |"]
        for row in ground_rows:
            breakdown = row["draw_breakdown"]
            measurement = next((item for item in breakdown["timings"]["measurements"]
                                if item["name"] == "world.ground_effects"), None)
            milliseconds = measurement["total_ns"] / max(1, breakdown["frames"]) / 1e6 if measurement else None
            stats = breakdown["ground_effects_per_frame"]
            lines.append(f"| {row['round']} | {row['variant']} | {number(milliseconds)} | "
                         f"{number(stats.get('particles'))} | {number(stats.get('submits'))} |")
    verified = "비활성" if limits.get("enabled") is False else limits.get("verified", "미확인")
    lines += ["", "## 자원과 해석 범위", "",
              f"최대 프로세스 커밋: {number(limits.get('peak_process_commit_bytes') / 1024**2 if limits.get('peak_process_commit_bytes') is not None else None)}MiB. "
              f"Windows 제한 검증: {verified}.",
              "GPU 메모리 표본: `" + cell(json.dumps(result.get("gpu_memory"), ensure_ascii=False)) + "`.",
              "- CPU 시간 상한·커밋 상한·GPU 기능 가드는 기준 하드웨어의 처리량을 재현하지 않는다.",
              "- wall 시간에는 선점·드라이버 대기가 포함된다. GPU elapsed는 draw+SDL flush 제출 간격을 포함할 수 있다.",
              "- 직접 조작의 프레임 분포는 최근 최대 3,600개, 처리 구간·교전 부하는 전체 측정 구간이다.",
              "- 상세 계측·cProfile의 오버헤드는 보정하지 않는다. 동일 조건으로 비교하고 FPS 판정은 가벼운 별도 실행으로 확인한다.",
              "- 기능 위반·실행 오류·측정 미완료는 목표 충족으로 해석하지 않는다.",
              "", "원자료: [report.json](report.json), [timings.json](timings.json), [limits_final.json](limits_final.json).", ""]
    return "\n".join(lines)


def write_report(source, *, destination=None):
    source = Path(source)
    limits_path = source.with_name("limits_final.json")
    limits = json.loads(limits_path.read_text(encoding="utf-8")) if limits_path.is_file() else None
    destination = Path(destination) if destination is not None else source.with_suffix(".md")
    result = json.loads(source.read_text(encoding="utf-8"))
    flamegraph = write_flamegraph(result, destination.with_name("flamegraph.svg"))
    ground_flamegraph = any(row.get("draw_breakdown", {}).get("ground_effects_detail")
                            for row in (result.get("comparisons") or [result])) and write_flamegraph(
        result, destination.with_name("ground-effects-flamegraph.svg"), root="world.ground_effects")
    for row in live_combat_frames(result.get("benchmark") or {}):
        graph = destination.parent / frame_flamegraph_path(row)
        graph.parent.mkdir(exist_ok=True)
        write_frame_flamegraph(row, graph)
    destination.write_text(render_report(result, limits, flamegraph=flamegraph,
                                       ground_flamegraph=ground_flamegraph), encoding="utf-8")
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="측정된 report.json 경로")
    args = parser.parse_args()
    print(write_report(args.report))


if __name__ == "__main__":
    main()
