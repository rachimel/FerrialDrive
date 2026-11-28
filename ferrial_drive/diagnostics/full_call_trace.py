"""선택한 프레임의 동기 Python 호출과 CPython이 노출하는 C 호출을 기록한다."""

from contextlib import contextmanager, nullcontext
import sys
from time import perf_counter_ns


class FullCallTrace:
    def __init__(self, frames):
        self.requested = frozenset(frames)
        self.frames = {}
        self.python_names = {}

    def phase(self, frame, phase):
        if frame not in self.requested:
            return nullcontext()
        return self._capture(self.frames.setdefault(frame, {}), phase)

    @contextmanager
    def _capture(self, phases, phase):
        setup_started = perf_counter_ns()
        # 노드는 최초 호출 순서로 저장한다. 같은 호출 경로의 재호출은 합산한다.
        rows = [[None, phase, 1, 0]]
        nodes = {}
        locations = {}
        stack = [0]
        boundary = sys._getframe()
        begin = last = perf_counter_ns()
        callback_ns = 0
        callback_count = 0

        def profile(frame, event, arg):
            nonlocal last, callback_ns, callback_count
            if frame is boundary:
                return
            now = perf_counter_ns()
            parent = stack[-1]
            rows[parent][3] += now - last
            if event == "call" or event == "c_call":
                if event == "call":
                    code = frame.f_code
                    name = self.python_names.get(code)
                    if name is None:
                        name = f"{frame.f_globals.get('__name__', '?')}.{code.co_qualname}"
                        self.python_names[code] = name
                    identity = code
                else:
                    module = f"{arg.__module__}." if arg.__module__ else ""
                    name = f"[C] {module}{arg.__qualname__}"
                    identity = name
                key = (parent, identity)
                node = nodes.get(key)
                if node is None:
                    node = nodes[key] = len(rows)
                    rows.append([parent, name, 0, 0])
                    if event == "call":
                        locations[node] = (code.co_filename, code.co_firstlineno)
                rows[node][2] += 1
                stack.append(node)
            elif len(stack) > 1:
                stack.pop()
            last = perf_counter_ns()
            callback_ns += last - now
            callback_count += 1

        previous = sys.getprofile()
        if previous is not None:
            raise RuntimeError("전체 호출 캡처는 다른 CPython 프로파일러와 별도로 실행해야 한다.")
        sys.setprofile(profile)
        try:
            yield
        finally:
            sys.setprofile(previous)
            boundary = None
            end = perf_counter_ns()
            rows[stack[-1]][3] += end - last
            inclusive = [row[3] for row in rows]
            for index in range(len(rows) - 1, 0, -1):
                inclusive[rows[index][0]] += inclusive[index]
            result = {"elapsed_ns": end - begin, "python_locations": locations,
                      "nodes": [(*row, elapsed) for row, elapsed in zip(rows, inclusive, strict=True)],
                      "profile_callback_ns": callback_ns, "profile_callback_count": callback_count,
                      "profile_setup_ns": begin - setup_started,
                      "function_accounted_ns": inclusive[0],
                      "accounting_residual_ns": end - begin - inclusive[0] - callback_ns}
            result["profile_finalize_ns"] = perf_counter_ns() - end
            phases[phase] = result

    def report(self):
        return {"requested_frames": sorted(self.requested),
                "columns": ["parent_index", "function", "calls", "self_wall_ns", "wall_ns"],
                "semantics": "메인 스레드 동기 호출. CPython 프로파일 콜백 내부 시간을 제외한 경과 추정치. "
                             "콜백·준비·집계 시간을 별도 기록한다. 이벤트 전달·타이머 호출의 잔여 비용과 캐시/대기 변화는 역산하지 않는다. "
                             "제너레이터 재개는 호출로 집계. 메인 스레드 밖·네이티브 함수 내부·GPU 실행은 별도 계측.",
                "frames": self.frames}
