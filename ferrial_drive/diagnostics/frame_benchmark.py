"""공통 실행 규약의 프로그램에 연결하는 자동·직접 조작 프레임 벤치마크."""

from collections import deque
from contextlib import nullcontext
from itertools import count
from math import ceil, isfinite
import os
from statistics import mean
from time import perf_counter, sleep, thread_time_ns

from ferrial_drive.rendering.gl_pass import flush_sdl_renderer

from .texture_metrics import GpuFrameTimer, bind_gl, process_memory
from .scope_memory import ScopeMemory


def _thread_cycle_reader():
    if os.name != "nt":
        return None
    import ctypes as ct

    kernel = ct.WinDLL("kernel32")
    current_thread = kernel.GetCurrentThread
    current_thread.argtypes, current_thread.restype = (), ct.c_void_p
    query = kernel.QueryThreadCycleTime
    query.argtypes, query.restype = (ct.c_void_p, ct.POINTER(ct.c_uint64)), ct.c_int
    thread, cycles = current_thread(), ct.c_uint64()

    def read():
        return cycles.value if query(thread, ct.byref(cycles)) else None

    return read


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return {"count": len(values), "mean": mean(values), "min": ordered[0],
            **{f"p{p}": ordered[ceil(len(values)*p/100)-1] for p in (50, 95, 99)}, "max": ordered[-1]}


# 최소 보장 60 FPS와 권장 165 FPS. 선택한 목표와 무관하게 모든 보고서에서 함께 판정한다.
BUDGET_TIERS_FPS = (("minimum", 60), ("recommended", 165))


def budget_tiers(work, *, complete):
    tiers = {}
    for name, fps in BUDGET_TIERS_FPS:
        budget = 1000 / fps
        missed = sum(value > budget for value in work)
        tiers[name] = {"fps": fps, "budget_ms": budget, "deadline_miss_count": missed,
                       "deadline_miss_percent": missed / len(work) * 100 if work else None,
                       "all_work_within_budget": complete and bool(work) and missed == 0}
    return tiers


def summarize_frames(rows, *, target_fps, expected_frames, elapsed_seconds):
    budget = 1000 / target_fps
    work = [r["work_ms"] for r in rows]
    missed = sum(value > budget for value in work)
    complete = bool(rows) if expected_frames is None else len(rows) == expected_frames
    observed_fps = len(rows) / elapsed_seconds if elapsed_seconds > 0 else 0
    cpu_ms = {key: distribution([r[key] for r in rows]) for key in
              ("events_ms", "update_ms", "draw_submit_ms", "present_ms", "interval_ms")}
    for phase in ("update", "draw_submit", "present"):
        key = phase + "_thread_cpu_ms"
        if rows and key in rows[0]:
            cpu_ms[key] = distribution([r[key] for r in rows])
    return {"completed": complete, "target_fps": target_fps, "budget_ms": budget,
            "observed_fps": observed_fps,
            "target_met": complete and bool(rows) and missed == 0 and observed_fps >= target_fps * .99,
            "target_criterion": "측정 전부 완료·work 예산 초과 0회·실측 FPS가 목표의 99% 이상",
            "deadline_miss_count": missed, "deadline_miss_percent": missed / len(rows)*100 if rows else None,
            "all_work_within_budget": complete and bool(rows) and missed == 0,
            "work_ms": distribution(work), "budget_tiers": budget_tiers(work, complete=complete),
            "cpu_ms": cpu_ms,
            "semantics": "wall 시간은 OS 선점·드라이버 대기를 포함한다. interval은 프레임 제한 대기 포함. "
                         "*_thread_cpu_ms는 해당 구간을 실행한 메인 스레드의 CPU 시간이다. "
                         "Windows의 짧은 구간은 여러 프레임을 묶어 해석한다."}


def combat_state_sample(program):
    """update를 마친 프레임의 생존 적 수·적 탄환 수·교전 상태. 교전이 없으면 비운다."""
    encounter = getattr(program, "encounter", None)
    if encounter is None:
        return {}
    batch = getattr(encounter, "movement_batch", None)
    alive = (batch.living_count(encounter.enemies.storage) if batch is not None
             else sum(enemy.alive for enemy in encounter.enemies.values()))
    sample = {"alive_enemies": alive, "enemy_projectiles": len(encounter.projectiles),
              "combat_result": encounter.result}
    view = getattr(program, "encounter_view", None)
    drawn = view.primitives.stats.get("placed_enemies") if view is not None else None
    if drawn is not None:
        sample["drawn_enemies"] = drawn  # 화면과 여유 폭 안의 그리기 대상
    return sample


def benchmark_program(program, canvas, *, target_fps=165, frames=600, warmup=120, paced=True,
                      before_step=None, interactive=False, sample_capacity=3600, on_status=None, on_sample=None,
                      measure_gpu_draw=True, should_continue=None, frame_trace=None, measure_phase_memory=False,
                      replay_deltas=None, capture_frame=None, full_call_trace=None, draw_api_probe=None,
                      record_cost_ns=None, memory_read_ns=None):
    """직접 조작은 실제 경과 시간·전체 입력을 사용한다. 창·enter/exit는 호출자가 소유한다."""
    from ferrial_drive.runtime import poll_events

    if not isfinite(target_fps) or target_fps <= 0:
        raise ValueError("목표 FPS는 양수 유한값이어야 한다.")
    if ((frames is None and not interactive) or (frames is not None and (type(frames) is not int or frames < 1))
            or type(warmup) is not int or warmup < 0 or type(sample_capacity) is not int or sample_capacity < 1):
        raise ValueError("측정은 1프레임 이상, 준비는 0프레임 이상이어야 한다.")
    pico = canvas.pico
    finish = bind_gl(pico, "glFinish", None, [])
    timer = GpuFrameTimer(pico) if measure_gpu_draw else None
    thread_cycles = _thread_cycle_reader() if frame_trace is not None else None
    rows = deque(maxlen=sample_capacity) if interactive else []
    phase_memory = ScopeMemory(process_memory) if measure_phase_memory else None
    total_measured = 0
    total_capture_seconds = 0
    gpu_rows = []
    peak_private = 0
    measured_start = None
    budget_ms = 1000 / target_fps
    finish()
    previous_start = perf_counter()
    status_start, status_frames = previous_start, 0
    try:
        for index in count():
            if frames is not None and index >= warmup + frames:
                break
            if should_continue is not None and not should_continue(index):
                break
            if index == warmup:
                finish()
                measured_start = perf_counter()
            started = perf_counter()
            measured = index >= warmup
            number = index - warmup + 1
            phase = nullcontext if full_call_trace is None else lambda name: full_call_trace.phase(number, name)
            if measured and frame_trace is not None:
                frame_trace.begin()
            delta_seconds = started - previous_start
            previous_start = started
            with phase("events"):
                for event in poll_events(pico, accept_text=getattr(program, "accept_text", False)):
                    if event.type == pico.SDL_QUIT:
                        program.running = False
                    elif interactive:
                        program.handle_event(event)
                    if not program.running:
                        break
                if not program.running:
                    break
                if before_step is not None:
                    before_step(program, index, index == warmup)
            trace_update = measured and frame_trace is not None
            memory = phase_memory if measured else None
            if memory:
                memory.begin("update")
            cycles_started = thread_cycles() if trace_update and thread_cycles else None
            thread_started = thread_time_ns() if trace_update else 0
            events_done = perf_counter()
            # 누적 계측 카운터의 구간 차이로 갱신과 그리기의 비용을 나눈다.
            counters = {}
            if record_cost_ns is not None:
                counters["record"] = record_cost_ns
            if memory_read_ns is not None or phase_memory is not None:
                counters["memory_read"] = lambda: ((memory_read_ns() if memory_read_ns is not None else 0)
                                                   + (phase_memory.read_ns if phase_memory is not None else 0))
            before_update = {key: read() for key, read in counters.items()}
            update_dt = delta_seconds if interactive else 1 / target_fps
            if replay_deltas is not None and measured:
                update_dt = replay_deltas[index - warmup]
            with phase("update"):
                program.update(update_dt)
            if not program.running:
                break
            updated = perf_counter()
            after_update = {key: read() for key, read in counters.items()}
            thread_updated = thread_time_ns() if trace_update else 0
            cycles_ended = thread_cycles() if cycles_started is not None else None
            if memory:
                memory.switch("draw_submit")
            gpu_sink = {}
            if measured and timer:
                timer.begin(gpu_sink)
            with phase("draw_submit"):
                with draw_api_probe.frame(number) if measured and draw_api_probe else nullcontext():
                    call_started = perf_counter()
                    program.draw()
                    call_done = perf_counter()
                    flush_sdl_renderer(pico)
                    flushed = perf_counter()
            if measured and timer:
                timer.end()
            drawn = perf_counter()
            after_draw = {key: read() for key, read in counters.items()}
            thread_drawn = thread_time_ns() if trace_update else 0
            # 캡처는 present 전의 화면을 읽어야 한다. 걸린 시간은 모든 성능 구간에서 제외한다.
            if measured and capture_frame is not None:
                capture_frame(index - warmup + 1)
            captured = perf_counter()
            thread_captured = thread_time_ns() if trace_update else 0
            capture_seconds = 0 if capture_frame is None else captured - drawn
            total_capture_seconds += capture_seconds
            if memory:
                memory.switch("present")
            with phase("present"):
                canvas.present()
                if getattr(program, "after_present", None) is not None:
                    program.after_present()
            presented = perf_counter()
            thread_presented = thread_time_ns() if trace_update else 0
            if memory:
                memory.switch(None)
            if paced:
                remaining = 1 / target_fps - (perf_counter() - started)
                if remaining > 0:
                    sleep(remaining)
            ended = perf_counter()
            if measured:
                if memory:
                    memory.switch("report_sample")
                total_measured += 1
                row = {"events_ms": (events_done-started)*1000, "update_ms": (updated-events_done)*1000,
                       "draw_submit_ms": (drawn-updated)*1000, "present_ms": (presented-captured)*1000,
                       "work_ms": (presented-started-capture_seconds)*1000,
                       "interval_ms": (ended-started-capture_seconds)*1000}
                # 세 값의 합은 draw_submit_ms다. 계측 항목은 이 안에 포함된 값이라 더하지 않는다.
                row.update(draw_call_ms=(call_done-call_started)*1000, draw_flush_ms=(flushed-call_done)*1000,
                           draw_measure_ms=(call_started-updated + drawn-flushed)*1000)
                for key in counters:
                    row[f"update_{key}_ms"] = (after_update[key] - before_update[key]) / 1e6
                    row[f"draw_{key}_ms"] = (after_draw[key] - after_update[key]) / 1e6
                if capture_frame is not None:
                    row["capture_ms"] = capture_seconds*1000
                # 단계 시간을 모두 잰 뒤에 읽는다. 계측 옵션과 무관하게 적 수별 구간을 나눈다.
                row.update(combat_state_sample(program))
                if frame_trace is not None:
                    row.update(frame=total_measured, session_ms=(started - measured_start)*1000,
                               update_thread_cpu_ms=(thread_updated - thread_started) / 1e6,
                               draw_submit_thread_cpu_ms=(thread_drawn - thread_updated) / 1e6,
                               present_thread_cpu_ms=(thread_presented - thread_captured) / 1e6)
                    if cycles_ended is not None:
                        row["update_thread_cpu_cycles"] = cycles_ended - cycles_started
                    frame_trace.finish(row, budget_ms)
                rows.append(row)
                if timer:
                    gpu_rows.append((row, gpu_sink))
                    if interactive:
                        del gpu_rows[:-sample_capacity]
            if index % 30 == 0:
                peak_private = max(peak_private, process_memory().get("private_bytes", 0))
                if on_sample is not None:
                    on_sample(index, "warmup" if not measured else "measurement")
            if interactive and timer:
                # 장시간 직접 조작에서 GPU 표본을 무제한 보관하지 않는다.
                del timer.samples_ms[:-sample_capacity]
            if memory:
                row["frame"] = total_measured
                memory.finish(row, "phase_memory")
            if on_status is not None:
                status_frames += 1
                if ended-status_start >= 1:
                    on_status({"fps": status_frames/(ended-status_start), "warming_up": not measured})
                    status_start, status_frames = ended, 0
        ended = perf_counter()
        elapsed = ended - measured_start - total_capture_seconds if measured_start is not None else 0
        finish()
        if timer:
            timer.collect()
        # 결과가 도착하지 않은 프레임에는 GPU 값을 만들지 않는다.
        for row, sink in gpu_rows:
            row.update(sink)
        sample_elapsed = sum(row["interval_ms"] for row in rows) / 1000
        expected = min(frames, sample_capacity) if interactive and frames is not None else frames
        result = summarize_frames(rows, target_fps=target_fps, expected_frames=expected,
                                  elapsed_seconds=sample_elapsed if interactive else elapsed)
        if frames is not None and total_measured != frames:
            result.update(completed=False, target_met=False, all_work_within_budget=False)
            for tier in result["budget_tiers"].values():
                tier["all_work_within_budget"] = False
        result.update({"excluded_capture_seconds": total_capture_seconds, "warmup_frames": warmup, "measured_frames": len(rows), "paced": paced, "vsync": False,
                       "interactive": interactive, "total_measured_frames": total_measured,
                       "sample_capacity": sample_capacity if interactive else None,
                       "sample_window_seconds": sample_elapsed, "session_observed_fps": total_measured / elapsed if elapsed else 0,
                       "fixed_update_seconds": None if interactive or replay_deltas is not None else 1 / target_fps, "elapsed_seconds": elapsed,
                       "gpu_draw_elapsed_ms": distribution(timer.samples_ms) if timer else None,
                       "gpu_timer_available": bool(timer and timer.available),
                       "gpu_semantics": "draw+SDL flush의 GL_TIME_ELAPSED. GPU 전용 실행 시간과 다르며 제출 간격을 포함한다.",
                       "process_memory_after": process_memory(), "sampled_peak_private_bytes": peak_private,
                       "frames": list(rows)})
        if phase_memory:
            result["phase_memory"] = phase_memory.report()
        if frame_trace is not None:
            result["function_scopes"] = dict(frame_trace.probe.scope_functions)
            result["function_timing_columns"] = ["calls", "wall_ns", "self_wall_ns"]
        return result
    finally:
        if frame_trace is not None:
            frame_trace.stop()
        if timer:
            timer.close()
