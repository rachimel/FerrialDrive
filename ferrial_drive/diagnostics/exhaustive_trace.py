"""sys.monitoring 기반 전수 호출 추적.

모든 측정 프레임·모든 Python 스레드의 Python 호출과, Python 바이트코드에서 직접 부른
모든 호출 가능 객체(C 함수·ctypes·ufunc·Numba 디스패처·생성자)를 기록한다.
연산자·첨자·속성 접근, C 코드가 직접 부르는 C 함수, 네이티브·드라이버 내부는 호출로 보이지 않으며
그 시간은 부른 쪽의 자체 시간에 남는다.
"""

from collections import Counter, defaultdict
from contextlib import nullcontext
import csv
import ctypes
import gc
import gzip
import json
from math import ceil
import sys
import threading
from time import perf_counter_ns
from types import FunctionType, MethodType

_HERE = (lambda: None).__code__.co_filename
_ROOT = "<구간 루트>"
_monitoring = sys.monitoring
_events = _monitoring.events
_ENTER_EVENTS = ("PY_START", "PY_RESUME", "PY_THROW")
_LEAVE_EVENTS = ("PY_RETURN", "PY_YIELD", "PY_UNWIND")
# 필터가 이 파일의 코드를 제외하므로 보정 대상은 다른 파일명으로 컴파일한다.
_CALIBRATION = """
def _empty():
    pass
def python_calls(count):
    for _ in range(count):
        _empty()
def c_calls(count):
    for _ in range(count):
        len(())
"""


class _Thread:
    """한 스레드·한 구간의 호출 트리. 노드 번호는 부모보다 자식이 항상 크다."""

    def __init__(self, ident):
        self.ident = ident
        self.name = None
        self.nodes = {}
        self.parent = [-1]
        self.function = [0]
        self.outermost = [True]
        self.calls = [0]
        self.own = [0]
        self.total_calls = [0]
        self.total_own = [0]
        self.total_inclusive = [0]
        self.maximum_inclusive = [0]
        self.stack = [(0, None)]
        self.touched = {0}
        self.last = 0


class ExhaustiveTrace:
    def __init__(self, frames=None):
        """frames가 없으면 1번 이후의 모든 측정 프레임을 기록한다."""
        self.requested = None if frames is None else frozenset(frames)
        self.functions = [(_ROOT, "")]
        self._function_ids = {}
        self._code_ids = {}
        self._labels = {}
        self._kept = []
        self._trees = {}
        self.frame_functions = defaultdict(lambda: [0, 0, 0])
        self.frame_rows = []
        self.gc_rows = []
        self.unmatched_returns = Counter()  # 스레드 이름별
        self._lock = threading.Lock()
        # ctypes가 내부에서 주소로 만든 보조 함수는 __name__이 없다.
        for name in ("_cast", "_string_at", "_wstring_at", "_memoryview_at", "memmove", "memset"):
            function = getattr(ctypes, name, None)
            if function is not None:
                self.register(function, f"[ctypes] ctypes.{name.lstrip('_')}")

    def register(self, function, label):
        """이름 없는 호출 객체(주소로 만든 ctypes 함수 등)의 표시 이름을 등록한다."""
        self._kept.append(function)
        self._labels[id(function)] = label

    def phase(self, frame, phase):
        if frame < 1 or (self.requested is not None and frame not in self.requested):
            return nullcontext()
        return _Capture(self, frame, phase)

    @staticmethod
    def calibrate(count=20000, repeats=5):
        """콜백 시간을 뺀 뒤에도 호출 한 번에 남는 비용을 빈 함수로 추정한다(ns/호출)."""
        namespace = {}
        exec(compile(_CALIBRATION, "<fdrive-calibration>", "exec"), namespace)
        result = {}
        for kind in ("python_calls", "c_calls"):
            work = namespace[kind]
            samples = []
            for _ in range(repeats):
                started = perf_counter_ns()
                work(count)
                plain = perf_counter_ns() - started
                probe = ExhaustiveTrace()
                with probe.phase(1, "calibration"):
                    work(count)
                samples.append((probe.frame_rows[0]["main_accounted_ns"] - plain) / count)
            result[kind] = sorted(samples)[repeats // 2]
        return result

    def _direct_events(self):
        """함수의 자체 시간에 잔여 비용을 남기는 호출 수. 자기 진입과 직접 자식 호출을 센다."""
        own, children = defaultdict(int), defaultdict(int)
        for (_, phase), tree in self._trees.items():
            for node in range(1, len(tree.parent)):
                calls = tree.total_calls[node]
                own[tree.name, phase, tree.function[node]] += calls
                parent = tree.parent[node]
                children[tree.name, phase, tree.function[parent]] += calls
        return own, children

    # 이름 -----------------------------------------------------------------
    def _function_id(self, name, location=""):
        key = (name, location)
        found = self._function_ids.get(key)
        if found is None:
            with self._lock:
                found = self._function_ids.get(key)
                if found is None:
                    found = len(self.functions)
                    self.functions.append(key)
                    self._function_ids[key] = found
        return found

    def _python_id(self, code, frame):
        found = self._code_ids.get(code)
        if found is None:
            module = frame.f_globals.get("__name__", "?") if frame is not None else "?"
            found = self._code_ids[code] = self._function_id(
                f"{module}.{code.co_qualname}", f"{code.co_filename}:{code.co_firstlineno}")
        return found

    def _callable_name(self, function, code, offset):
        label = self._labels.get(id(function))
        if label is not None:
            return label
        kind = type(function)
        if isinstance(function, ctypes._CFuncPtr):
            name = getattr(function, "__name__", None)
            if name:
                return f"[ctypes] {name}"
            line = next((row for start, end, row in code.co_lines() if start <= offset < end), None)
            return f"[ctypes] 이름 없음 @ {code.co_qualname}:{line}"
        if isinstance(function, type):
            return f"[type] {function.__module__}.{function.__qualname__}"
        if hasattr(kind, "py_func") or kind.__name__ == "CPUDispatcher":
            inner = getattr(function, "py_func", None)
            return f"[numba] {getattr(inner, '__module__', '?')}.{getattr(inner, '__qualname__', '?')}"
        if kind.__name__ == "ufunc":
            return f"[ufunc] numpy.{function.__name__}"
        module = getattr(function, "__module__", None)
        name = getattr(function, "__qualname__", None) or getattr(function, "__name__", None)
        if not name:
            name = f"{kind.__module__}.{kind.__qualname__} 객체"
        return f"[C] {module + '.' if isinstance(module, str) and module else ''}{name}"

    # 수집 -----------------------------------------------------------------
    def _run(self, capture):
        frame, phase = capture.frame, capture.phase
        threads = capture.threads
        ident = threading.get_ident
        clock = perf_counter_ns
        counters = capture.counters

        def state(now):
            key = ident()
            found = threads.get(key)
            if found is None:
                tree = self._trees.get((key, phase))
                if tree is None:
                    tree = self._trees[key, phase] = _Thread(key)
                tree.stack = [(0, None)]
                # 구간 도중 처음 본 스레드는 그 이전 시간을 알 수 없다.
                tree.last = capture.begin if key == capture.owner else now
                found = threads[key] = tree
            if found.name is None:
                # 시작 직후의 스레드는 아직 등록 전이다. 콜백에서는 threading의 잠금을 잡지 않는다.
                thread = threading._active.get(key)
                if thread is not None:
                    found.name = thread.name
            return found

        def finish(now):
            done = clock()
            counters[0] += done - now
            counters[1] += 1
            if ident() == capture.owner:
                counters[2] += done - now
            return done

        def enter(tree, function_id, key):
            parent = tree.stack[-1][0]
            node = tree.nodes.get((parent, function_id))
            if node is None:
                node = tree.nodes[parent, function_id] = len(tree.parent)
                tree.parent.append(parent)
                tree.function.append(function_id)
                ancestor, outer = parent, True
                while ancestor > 0:
                    if tree.function[ancestor] == function_id:
                        outer = False
                        break
                    ancestor = tree.parent[ancestor]
                tree.outermost.append(outer)
                for column in (tree.calls, tree.own, tree.total_calls, tree.total_own,
                               tree.total_inclusive, tree.maximum_inclusive):
                    column.append(0)
            tree.calls[node] += 1
            tree.touched.add(node)
            tree.stack.append((node, key))

        def leave(tree, key):
            stack = tree.stack
            for depth in range(len(stack) - 1, 0, -1):
                if stack[depth][1] == key:
                    del stack[depth:]
                    return True
            return False

        def py_enter(code, *_):
            now = clock()
            if code.co_filename == _HERE:
                return
            tree = state(now)
            node = tree.stack[-1][0]
            tree.own[node] += now - tree.last
            tree.touched.add(node)
            enter(tree, self._python_id(code, sys._getframe(1)), code)
            tree.last = finish(now)

        def py_leave(code, *_):
            now = clock()
            if code.co_filename == _HERE:
                return
            tree = state(now)
            node = tree.stack[-1][0]
            tree.own[node] += now - tree.last
            tree.touched.add(node)
            # 추적 전에 시작한 프레임의 반환은 대응하는 진입이 없다.
            leave(tree, code)
            tree.last = finish(now)

        def call(code, offset, function, _argument):
            now = clock()
            # Python 함수는 PY_START가 기록한다. C_RETURN도 발생하지 않는다.
            if code.co_filename == _HERE or type(function) is FunctionType or type(function) is MethodType:
                return
            tree = state(now)
            node = tree.stack[-1][0]
            tree.own[node] += now - tree.last
            tree.touched.add(node)
            enter(tree, self._function_id(self._callable_name(function, code, offset)), id(function))
            tree.last = finish(now)

        def c_leave(code, _offset, function, _argument):
            now = clock()
            if code.co_filename == _HERE or type(function) is FunctionType or type(function) is MethodType:
                return
            tree = state(now)
            node = tree.stack[-1][0]
            tree.own[node] += now - tree.last
            tree.touched.add(node)
            if not leave(tree, id(function)):
                # 추적 구간 전에 시작해 대기하던 C 호출의 반환이 여기에 해당한다.
                self.unmatched_returns[tree.name or f"thread-{tree.ident}"] += 1
            tree.last = finish(now)

        callbacks = {name: py_enter for name in _ENTER_EVENTS}
        callbacks.update({name: py_leave for name in _LEAVE_EVENTS})
        callbacks.update(CALL=call, C_RETURN=c_leave, C_RAISE=c_leave)
        return callbacks, state

    def _close(self, capture, end):
        capture.threads.get(capture.owner) or capture.state(capture.begin)
        for tree in capture.threads.values():
            tree.own[tree.stack[-1][0]] += end - tree.last
        main = None
        for key, tree in capture.threads.items():
            inclusive = {}
            for node in tree.touched:
                inclusive[node] = tree.own[node]
            # 자식만 갱신된 조상도 포함해야 하므로 조상을 먼저 채운다.
            for node in tuple(inclusive):
                ancestor = tree.parent[node]
                while ancestor >= 0 and ancestor not in inclusive:
                    inclusive[ancestor] = tree.own[ancestor]
                    ancestor = tree.parent[ancestor]
            for node in sorted(inclusive, reverse=True):
                if node:
                    inclusive[tree.parent[node]] += inclusive[node]
            name = tree.name = tree.name or f"thread-{tree.ident}"
            for node, elapsed in inclusive.items():
                tree.total_calls[node] += tree.calls[node]
                tree.total_own[node] += tree.own[node]
                tree.total_inclusive[node] += elapsed
                tree.maximum_inclusive[node] = max(tree.maximum_inclusive[node], elapsed)
                row = self.frame_functions[capture.frame, name, capture.phase, tree.function[node]]
                row[0] += tree.calls[node]
                row[1] += tree.own[node]
                if tree.outermost[node]:
                    row[2] += elapsed
            if key == capture.owner:
                main = inclusive[0]
            for node in tree.touched:
                tree.calls[node] = tree.own[node] = 0
            tree.touched = set()
        self.frame_rows.append({
            "frame": capture.frame, "phase": capture.phase, "elapsed_ns": end - capture.begin,
            "main_accounted_ns": main, "main_callback_ns": capture.counters[2],
            "main_residual_ns": end - capture.begin - main - capture.counters[2],
            "callback_ns_all_threads": capture.counters[0],
            "callback_count_all_threads": capture.counters[1], "setup_ns": capture.begin - capture.setup,
            "finalize_ns": perf_counter_ns() - end, "threads": len(capture.threads)})

    # 출력 -----------------------------------------------------------------
    def summary(self, residual=None):
        """스레드·구간·함수별 전체 행. 백분위의 분모는 그 구간을 기록한 모든 프레임이다."""
        phase_frames = defaultdict(set)
        for row in self.frame_rows:
            phase_frames[row["phase"]].add(row["frame"])
        series = defaultdict(list)
        for (frame, thread, phase, function), values in self.frame_functions.items():
            series[thread, phase, function].append(values)
        rows = []
        for (thread, phase, function), values in series.items():
            total = len(phase_frames[phase])
            name, location = self.functions[function]
            row = {"thread": thread, "phase": phase, "function": name, "location": location,
                   "frames_called": sum(1 for v in values if v[0]), "frames_total": total,
                   "calls_total": sum(v[0] for v in values)}
            row["calls_per_frame"] = row["calls_total"] / total
            for label, index in (("self", 1), ("inclusive", 2)):
                ordered = sorted(v[index] for v in values)
                zeros = total - len(ordered)
                row[f"{label}_ms_per_frame"] = sum(ordered) / total / 1e6
                for percent in (50, 95, 99):
                    position = ceil(total * percent / 100) - 1 - zeros
                    row[f"{label}_p{percent}_ms"] = ordered[position] / 1e6 if position >= 0 else 0.0
                row[f"{label}_max_ms"] = ordered[-1] / 1e6
            rows.append(row)
        if residual:
            own_calls, child_calls = self._direct_events()
            per_call = sum(residual.values()) / len(residual)
            ids = {key: index for index, key in enumerate(self.functions)}
            for row in rows:
                key = row["thread"], row["phase"], ids[row["function"], row["location"]]
                # 잔여 비용이 호출한 쪽과 불린 쪽에 절반씩 남는다고 가정한 추정이다.
                row["estimated_residual_ms_per_frame"] = ((own_calls.get(key, 0) + child_calls.get(key, 0))
                                                          * per_call / 2 / row["frames_total"] / 1e6)
        rows.sort(key=lambda r: (r["thread"] != "MainThread", r["thread"], r["phase"],
                                 -r["self_ms_per_frame"]))
        return rows

    def path_rows(self):
        phase_frames = defaultdict(set)
        for row in self.frame_rows:
            phase_frames[row["phase"]].add(row["frame"])
        for tree, phase in sorted(((tree, phase) for (_, phase), tree in self._trees.items()),
                                  key=lambda item: (item[0].name, item[1], item[0].ident)):
            thread = tree.name
            children = defaultdict(list)
            for node in range(1, len(tree.parent)):
                children[tree.parent[node]].append(node)
            total = len(phase_frames[phase])
            stack = [(0, ())]
            while stack:
                node, prefix = stack.pop()
                path = prefix + (self.functions[tree.function[node]][0] if node else phase,)
                yield {"thread": thread, "phase": phase, "node": node, "parent": tree.parent[node],
                       "depth": len(path) - 1, "path": " > ".join(path),
                       "calls_per_frame": tree.total_calls[node] / total,
                       "self_ms_per_frame": tree.total_own[node] / total / 1e6,
                       "inclusive_ms_per_frame": tree.total_inclusive[node] / total / 1e6,
                       "inclusive_max_ms": tree.maximum_inclusive[node] / 1e6}
                stack.extend((child, path) for child in sorted(children[node],
                             key=lambda child: tree.total_inclusive[child]))

    def write(self, output):
        """모든 함수·경로·프레임 행을 잘라내지 않고 저장한다."""
        output.mkdir(parents=True, exist_ok=True)
        residual = self.calibrate()
        functions = self.summary(residual)
        _write_csv(output / "functions.csv", functions)
        paths = list(self.path_rows())
        _write_csv(output / "paths.csv", paths)
        _write_csv(output / "frames.csv", self.frame_rows)
        with gzip.open(output / "frame_functions.csv.gz", "wt", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("frame", "thread", "phase", "function", "location", "calls", "self_ns", "inclusive_ns"))
            for (frame, thread, phase, function), values in sorted(self.frame_functions.items()):
                writer.writerow((frame, thread, phase, *self.functions[function], *values))
        frames = len({row["frame"] for row in self.frame_rows})
        meta = {"frames": frames, "functions": len({(r["function"], r["location"]) for r in functions}),
                "function_rows": len(functions), "path_rows": len(paths),
                "threads": sorted({row["thread"] for row in functions}),
                "unmatched_c_returns": dict(self.unmatched_returns),
                "residual_ns_per_call": residual,
                "gc": {"collections": len(self.gc_rows), "total_ms": sum(r[3] for r in self.gc_rows) / 1e6,
                       "columns": ["frame", "phase", "generation", "ns"], "rows": self.gc_rows},
                "per_frame_ms": {key: sum(row[key + "_ns"] for row in self.frame_rows) / max(frames, 1) / 1e6
                                 for key in ("elapsed", "main_accounted", "main_callback", "main_residual",
                                             "setup", "finalize")},
                "events_per_frame": sum(r["callback_count_all_threads"] for r in self.frame_rows) / max(frames, 1),
                "semantics": __doc__}
        (output / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        _write_markdown(output / "functions.md", meta, functions)
        return meta


class _Capture:
    def __init__(self, owner, frame, phase):
        self.trace, self.frame, self.phase = owner, frame, phase

    def __enter__(self):
        self.setup = perf_counter_ns()
        tool = _monitoring.PROFILER_ID
        if _monitoring.get_tool(tool) is not None or sys.getprofile() is not None:
            raise RuntimeError("전수 호출 추적은 다른 CPython 프로파일러와 별도로 실행해야 한다.")
        self.owner = threading.get_ident()
        self.threads = {}
        self.counters = [0, 0, 0]  # 전체 콜백 ns, 횟수, 구간을 연 스레드의 콜백 ns
        self.gc_started = None
        callbacks, self.state = self.trace._run(self)
        _monitoring.use_tool_id(tool, "fdrive-exhaustive")
        mask = 0
        for name, function in callbacks.items():
            event = getattr(_events, name)
            _monitoring.register_callback(tool, event, function)
            # C_RETURN·C_RAISE는 CALL을 켜면 함께 발생하며 따로 설정할 수 없다.
            if name not in ("C_RETURN", "C_RAISE"):
                mask |= event
        self.callback_names = tuple(callbacks)
        gc.callbacks.append(self._gc)
        self.begin = perf_counter_ns()
        _monitoring.set_events(tool, mask)
        return self

    def __exit__(self, *_):
        tool = _monitoring.PROFILER_ID
        _monitoring.set_events(tool, 0)
        end = perf_counter_ns()
        gc.callbacks.remove(self._gc)
        for name in self.callback_names:
            _monitoring.register_callback(tool, getattr(_events, name), None)
        _monitoring.free_tool_id(tool)
        self.trace._close(self, end)
        return False

    def _gc(self, stage, information):
        if stage == "start":
            self.gc_started = perf_counter_ns()
        elif self.gc_started is not None:
            self.trace.gc_rows.append((self.frame, self.phase, information["generation"],
                                       perf_counter_ns() - self.gc_started))
            self.gc_started = None


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        if rows:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def _write_markdown(path, meta, rows):
    lines = ["# 전수 호출 함수 표", "",
             "계측 중의 시간이다. 순위·구성·호출 수에 사용하고 평상시 성능으로 해석하지 않는다.",
             "단위는 ms/프레임이며 모든 함수를 싣는다. 포함 시간끼리는 합산하지 않는다.", "",
             f"- 프레임 {meta['frames']}, 함수 {meta['functions']}, 호출 경로 {meta['path_rows']}, "
             f"이벤트 {meta['events_per_frame']:.0f}/프레임",
             "- 프레임당 ms: " + ", ".join(f"{k} {v:.2f}" for k, v in meta["per_frame_ms"].items()),
             f"- GC {meta['gc']['collections']}회, 합 {meta['gc']['total_ms']:.1f}ms (함수 시간과 겹친다)",
             f"- 스레드별 대응 없는 C 반환 {meta['unmatched_c_returns'] or '없음'}",
             "- MainThread가 아닌 구간의 시간에는 큐 대기 같은 유휴 시간이 포함된다. 메인 스레드 시간과 더하지 않는다.",
             "- 콜백을 빼고도 남는 비용(ns/호출, 빈 함수 추정): "
             + ", ".join(f"{k} {v:.0f}" for k, v in meta["residual_ns_per_call"].items()),
             "- `잔여 추정`은 자체 시간에 섞인 계측 비용의 추정치다. 자체 시간에서 빼지 않았다. "
             "빈 함수 기준이라 실제 장면의 캐시 영향은 반영하지 않는다."]
    section = None
    for row in rows:
        if section != (row["thread"], row["phase"]):
            section = row["thread"], row["phase"]
            lines += ["", f"## {section[0]} · {section[1]}", "",
                      "| 함수 | 위치 | 호출 | 자체 | 잔여 추정 | 포함 | 자체 P95 | 자체 P99 | 자체 최대 | 포함 P95 "
                      "| 포함 P99 | 호출 프레임 |",
                      "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        name = row["function"].replace("|", "\\|")
        location = row["location"].replace("\\", "/").split("FerrialDrive/")[-1]
        lines.append(f"| {name} | {location} | {row['calls_per_frame']:.2f} | {row['self_ms_per_frame']:.4f} | "
                     f"{row['estimated_residual_ms_per_frame']:.4f} | "
                     f"{row['inclusive_ms_per_frame']:.4f} | {row['self_p95_ms']:.4f} | {row['self_p99_ms']:.4f} | "
                     f"{row['self_max_ms']:.4f} | {row['inclusive_p95_ms']:.4f} | {row['inclusive_p99_ms']:.4f} | "
                     f"{row['frames_called']}/{row['frames_total']} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
