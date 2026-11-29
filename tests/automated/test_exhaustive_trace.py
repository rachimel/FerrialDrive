"""전수 호출 추적의 호출 종류 누락·시간 회계·스레드·복구를 검사한다."""

import csv
import ctypes as ct
import functools
import gzip
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest

import numpy as np

from ferrial_drive.diagnostics.exhaustive_trace import ExhaustiveTrace


class Plain:
    def __init__(self):
        self.value = abs(-1)


def leaf():
    return len("enemy")


def parent():
    return leaf() + leaf()


def recurse(depth):
    return recurse(depth - 1) if depth else 0


def failing():
    int("x")


def numbers():
    yield leaf()
    yield leaf()


def by_name(rows, name, phase="update"):
    return [row for row in rows if row["phase"] == phase and row["function"].endswith(name)]


class ExhaustiveTraceTests(unittest.TestCase):
    def capture(self, work, frames=(1,), trace=None):
        trace = trace or ExhaustiveTrace()
        for frame in frames:
            with trace.phase(frame, "update"):
                work()
        return trace, trace.summary()

    def test_python_and_c_calls_are_counted_per_frame(self):
        trace, rows = self.capture(parent, frames=(1, 2))
        self.assertEqual(by_name(rows, ".leaf")[0]["calls_total"], 4)
        self.assertEqual(by_name(rows, "builtins.len")[0]["calls_per_frame"], 2)
        paths = [row["path"] for row in trace.path_rows()]
        self.assertTrue(any(path.endswith(".parent > " + __name__ + ".leaf > [C] builtins.len") for path in paths))

    def test_warmup_and_unrequested_frames_are_skipped(self):
        trace, _ = self.capture(parent, frames=(-1, 0, 1, 2), trace=ExhaustiveTrace([2]))
        self.assertEqual({row["frame"] for row in trace.frame_rows}, {2})

    @unittest.skipUnless(os.name == "nt", "Windows ctypes")
    def test_calls_invisible_to_setprofile_are_recorded(self):
        named = ct.WinDLL("kernel32").GetTickCount
        unnamed = ct.WINFUNCTYPE(ct.c_uint)(ct.cast(named, ct.c_void_p).value)
        registered = ct.WINFUNCTYPE(ct.c_uint)(ct.cast(named, ct.c_void_p).value)
        values = np.arange(4)
        trace = ExhaustiveTrace()
        trace.register(registered, "[gl] glExample")

        def work():
            named()
            unnamed()
            registered()
            np.add(values, values)
            float("1")
            Plain()
            functools.partial(leaf)()

        _, rows = self.capture(work, trace=trace)
        names = {row["function"] for row in rows}
        for expected in ("[ctypes] GetTickCount", "[gl] glExample", "[ufunc] numpy.add",
                         "[type] builtins.float", "[type] functools.partial"):
            self.assertIn(expected, names)
        self.assertTrue(any(name.startswith("[ctypes] 이름 없음") for name in names))
        self.assertEqual(by_name(rows, "Plain.__init__")[0]["calls_total"], 1)
        self.assertTrue(any(row["path"].endswith("Plain > " + __name__ + ".Plain.__init__ > [C] builtins.abs")
                            for row in trace.path_rows()))
        self.assertFalse(trace.unmatched_returns)

    def test_accounting_matches_between_functions_paths_and_frames(self):
        trace, rows = self.capture(lambda: (parent(), recurse(5)), frames=(1, 2, 3))
        accounted = sum(row["main_accounted_ns"] for row in trace.frame_rows)
        own = sum(values[1] for values in trace.frame_functions.values())
        self.assertEqual(own, accounted)
        for row in trace.frame_rows:
            self.assertEqual(row["main_residual_ns"], 0)
        for values in trace.frame_functions.values():
            if values[0]:
                self.assertLessEqual(values[1], values[2])
        # 재귀는 가장 바깥 호출만 포함 시간에 더한다.
        recursion = by_name(rows, ".recurse")[0]
        self.assertEqual(recursion["calls_total"], 18)
        self.assertLessEqual(recursion["inclusive_ms_per_frame"] * 1e6 * 3, accounted)

    def test_exceptions_and_generators_keep_the_stack_balanced(self):
        def work():
            try:
                failing()
            except ValueError:
                pass
            list(numbers())
            leaf()

        trace, _ = self.capture(work)
        paths = [row["path"] for row in trace.path_rows()]
        self.assertTrue(any(path.endswith(".work > " + __name__ + ".leaf") for path in paths))
        self.assertFalse(any("failing > " + __name__ + ".leaf" in path for path in paths))
        self.assertFalse(trace.unmatched_returns)

    def test_other_threads_are_recorded_separately(self):
        def work():
            thread = threading.Thread(target=parent, name="worker-probe")
            thread.start()
            thread.join()

        _, rows = self.capture(work)
        self.assertEqual({row["thread"] for row in by_name(rows, ".leaf")}, {"worker-probe"})

    def test_ctypes_helpers_are_named_and_calibration_runs(self):
        buffer = ct.create_string_buffer(b"enemy")

        def work():
            ct.string_at(buffer)
            ct.cast(buffer, ct.c_void_p)

        _, rows = self.capture(work)
        self.assertFalse(any("이름 없음" in row["function"] for row in rows))
        residual = ExhaustiveTrace.calibrate(count=2000, repeats=3)
        self.assertEqual(set(residual), {"python_calls", "c_calls"})
        self.assertIsNone(sys.monitoring.get_tool(sys.monitoring.PROFILER_ID))

    def test_exception_releases_the_tool_and_write_keeps_every_row(self):
        trace = ExhaustiveTrace()
        with self.assertRaisesRegex(ValueError, "enemy"), trace.phase(1, "update"):
            raise ValueError("enemy")
        self.assertIsNone(sys.monitoring.get_tool(sys.monitoring.PROFILER_ID))
        self.capture(parent, frames=(2,), trace=trace)
        with TemporaryDirectory() as folder:
            output = Path(folder) / "trace"
            meta = trace.write(output)
            with (output / "functions.csv").open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(len(list(csv.DictReader(stream))), meta["function_rows"])
            table = (output / "functions.md").read_text(encoding="utf-8")
            # 구간마다 머리글 한 줄과 구분선 한 줄이 있다.
            self.assertEqual(sum(line.startswith("| ") for line in table.splitlines())
                             - 2 * table.count("\n## "), meta["function_rows"])
            with gzip.open(output / "frame_functions.csv.gz", "rt", encoding="utf-8") as stream:
                self.assertEqual(sum(1 for _ in stream) - 1, len(trace.frame_functions))


if __name__ == "__main__":
    unittest.main()
