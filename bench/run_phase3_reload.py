"""Windows Release warm reload benchmark. No engine probes in the paired runs."""

import argparse
import csv
import ctypes as C
from ctypes import wintypes as W
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from typing import NamedTuple


BENCH = Path(__file__).resolve().parent
CASES = {"small": (8, 2 * 1024), "large": (160, 16 * 1024), "zero": (8, 2 * 1024)}
COMMAND = b"reload scripts\n"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CSV_HEADER = "event,generation,qpc,ext,main,render,width,height".split(",")
ARTIFACTS = (
    "engine.log", "engine.full.log", "trace.csv", "debug/command.txt",
    "debug/stage.txt", "debug/observed-status.json", "debug/reload_status.json",
    "debug/old-events.csv", "debug/new-events.csv",
)

# This DLL is only a Lua-callable clock. QueryPerformanceCounter has the same
# epoch in both VMs and in the Python sampler; Lua seconds and polling do not.
CLOCK_SOURCE = r"""
#include <windows.h>
typedef void (__cdecl *push_number)(void *, double);
__declspec(dllexport) int luaopen_phase3_clock(void *L) {
    static push_number push;
    LARGE_INTEGER ticks;
    if (!push)
        push = (push_number)GetProcAddress(GetModuleHandleW(L"lua51.dll"), "lua_pushnumber");
    if (!push || !QueryPerformanceCounter(&ticks) || ticks.QuadPart >= (1LL << 53))
        return 0;
    push(L, (double)ticks.QuadPart);
    return 1;
}
"""


class Sample(NamedTuple):
    qpc: int
    working_set_bytes: int
    private_bytes: int
    lifetime_peak_working_set_bytes: int
    lifetime_peak_pagefile_usage_bytes: int


class MemoryCounters(C.Structure):
    _fields_ = [("cb", W.DWORD), ("PageFaultCount", W.DWORD)] + [
        (name, C.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage", "PrivateUsage",
        )
    ]


class Windows:
    def __init__(self):
        k = C.WinDLL("kernel32", use_last_error=True)
        self.counter = k.QueryPerformanceCounter
        self.counter.argtypes = [C.POINTER(C.c_longlong)]
        self.counter.restype = W.BOOL
        k.QueryPerformanceFrequency.argtypes = self.counter.argtypes
        k.QueryPerformanceFrequency.restype = W.BOOL
        value = C.c_longlong()
        if not k.QueryPerformanceFrequency(C.byref(value)):
            raise C.WinError(C.get_last_error())
        self.hz = value.value
        self.open = k.OpenProcess
        self.open.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        self.open.restype = W.HANDLE
        self.close = k.CloseHandle
        self.close.argtypes = [W.HANDLE]
        self.close.restype = W.BOOL
        self.memory = k.K32GetProcessMemoryInfo
        self.memory.argtypes = [W.HANDLE, C.POINTER(MemoryCounters), W.DWORD]
        self.memory.restype = W.BOOL

    def now(self):
        value = C.c_longlong()
        if not self.counter(C.byref(value)):
            raise C.WinError(C.get_last_error())
        return value.value

    def sample(self, handle):
        begin = self.now()
        m = MemoryCounters(cb=C.sizeof(MemoryCounters))
        if not self.memory(handle, C.byref(m), m.cb):
            raise C.WinError(C.get_last_error())
        end = self.now()
        return Sample((begin + end) // 2, m.WorkingSetSize, m.PrivateUsage,
                      m.PeakWorkingSetSize, m.PeakPagefileUsage)


def build_clock(work, cc):
    source, dll = work / "reload_clock.c", work / "reload_clock.dll"
    source.write_text(CLOCK_SOURCE, encoding="ascii")
    env = os.environ.copy()
    env["PATH"] = str(Path(cc).parent) + os.pathsep + env["PATH"]
    subprocess.run([str(cc), "-O2", "-shared", "-o", str(dll), str(source)],
                   check=True, timeout=30, creationflags=NO_WINDOW, env=env)
    return dll


def payload(index, size):
    code = f'return "{index:03d}' + "x" * (size - len('return "000"\n')) + '"\n'
    return code.encode("ascii")


def stage_package(package, work, clock, case, warmup):
    count, size = CASES[case]
    luminosa = work / "Luminosa"
    source = package / "Luminosa"
    for layer in source.iterdir():
        if layer.name.casefold() == "project":
            continue
        if layer.is_dir():
            shutil.copytree(layer, luminosa / layer.name)
        else:
            luminosa.mkdir(exist_ok=True)
            shutil.copy2(layer, luminosa)
    project = luminosa / "Project"
    project.mkdir(parents=True)
    for dll in package.glob("*.dll"):
        shutil.copy2(dll, work / dll.name)
    shutil.copy2(package / "LuaWAG.exe", work)
    shutil.copy2(clock, work)
    shutil.copy2(BENCH / "phase3_reload.lua", project / "main.lua")
    # Theme is in the broad preflight but is not an auto-executed layer.
    padding = luminosa / "Theme" / "phase3_reload_payload"
    padding.mkdir(parents=True)
    for index in range(1, count + 1):
        (padding / f"chunk_{index:03d}.lua").write_bytes(payload(index, size))
    debug = work / "debug"
    debug.mkdir()
    (debug / "stage.txt").write_text("old", encoding="ascii")
    (debug / "reload-case.txt").write_text(f"{'zero' if case == 'zero' else 'render'} {warmup}",
                                          encoding="ascii")
    # Read the actual staged sources before launch. This is warm-cache by design,
    # not a promise about page residency when a particular preflight starts.
    paths = sorted(p for p in luminosa.rglob("*.lua") if p.is_file() and p.suffix == ".lua")
    return {p.relative_to(luminosa).as_posix(): len(p.read_bytes()) for p in paths}


def capture(win, work, output, timeout, sample_ms):
    env = os.environ.copy()
    env["WAG_PROBE_EVERY"] = "0"
    env["WAG_TRACE_CSV"] = "trace.csv"
    samples = []
    exit_sample = None
    with (output / "process.log").open("wb") as log:
        proc = subprocess.Popen(
            [str(work / "LuaWAG.exe"), "--non-interactive", "--no-focus-pause", "--control=debug"],
            cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
        )
        handle = None
        try:
            # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
            handle = win.open(0x0400 | 0x0010, False, proc.pid)
            if not handle:
                raise C.WinError(C.get_last_error())
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"engine exceeded {timeout:g}s")
                try:
                    samples.append(win.sample(handle))
                except OSError:
                    if proc.poll() is None:
                        raise
                    break
                time.sleep(sample_ms / 1000)
            # A terminated process may no longer expose memory counters.
            try:
                exit_sample = win.sample(handle)
            except OSError:
                pass
            return proc.returncode, samples, exit_sample
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if handle:
                win.close(handle)
            write_csv(output / "memory.csv", Sample._fields, (s._asdict() for s in samples))
            for name in ARTIFACTS:
                path = work / name
                if path.is_file():
                    shutil.copy2(path, output / path.name)


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerows(rows)


def expect(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected!r}, got {actual!r}")


def events(path, sequence, generation):
    with path.open(newline="", encoding="ascii") as stream:
        reader = csv.DictReader(stream)
        expect(reader.fieldnames, CSV_HEADER, f"{path.name} columns")
        rows = list(reader)
    expect([r["event"] for r in rows], sequence, f"{generation} event sequence")
    expect({r["generation"] for r in rows}, {generation}, f"{path.name} generation")
    result = {r["event"]: {key: int(r[key]) for key in CSV_HEADER[2:]} for r in rows}
    ticks = [r["qpc"] for r in result.values()]
    if ticks != sorted(ticks) or not all(0 < t < 2**53 for t in ticks):
        raise ValueError(f"{path.name}: invalid QPC order or range")
    return result


def validate(output, case, warmup, checked, exit_code):
    expect(exit_code, 0, "engine exit code")
    expect((output / "command.txt").read_bytes(), COMMAND, "control file")
    expect((output / "stage.txt").read_bytes(), b"new", "stage file")
    session = None
    for file, phase, usable in (
        ("observed-status.json", "ready", True), ("reload_status.json", "committed", False),
    ):
        status = json.loads((output / file).read_text(encoding="utf-8-sig"))
        expected = dict(scope="scripts", phase=phase, reload_id=1, old_state_usable=usable,
                        total_errors=0, errors=[])
        expect({key: status[key] for key in expected}, expected, file)
        if not status["session"]:
            raise ValueError(f"{file}: empty reload session")
        if session is not None:
            expect(status["session"], session, "reload session")
        session = status["session"]
    log = (output / "engine.log").read_text(encoding="utf-8-sig").splitlines()
    issues = [line for line in log if line.startswith(("[L2]", "[L3]", "[L4]"))]
    expect(issues, [], "engine errors")
    preflights = [line for line in log if re.match(r"^\[L1\]\[[^]]+\]\[reload\] reload scripts .* checked=", line)]
    expect(len(preflights), 1, "preflight receipts")
    match = re.search(r"checked=(\d+) errors=(\d+)", preflights[0])
    if match is None:
        raise ValueError(f"invalid preflight line: {preflights[0]}")
    actual_checked, errors = map(int, match.groups())
    expect((actual_checked, errors), (checked, 0), "actual preflight files/errors")

    old = events(output / "old-events.csv", ["init", "request", "ready"], "old")
    sequence = ["init", "exit"] if case == "zero" else [
        "init", "first_ext", "first_main", "render_frame_main", "first_render", "exit",
    ]
    new = events(output / "new-events.csv", sequence, "new")
    def counts(row):
        return row["ext"], row["main"], row["render"]
    expect(counts(old["init"]), (0, 0, 0), "old init counts")
    expect(counts(old["request"]), (warmup + 2, warmup + 1, warmup), "request frame counts")
    expect(counts(old["ready"]), (warmup + 3, warmup + 2, warmup + 1), "ready frame counts")
    expect(counts(new["init"]), (0, 0, 0), "new init counts")
    if new["init"]["qpc"] < old["ready"]["qpc"]:
        raise ValueError("new init preceded old ready")
    if case == "zero":
        expect(counts(new["exit"]), (0, 0, 0), "commit-with-exit counts")
    else:
        expect(counts(new["first_ext"]), (1, 0, 0), "first Ext counts")
        expect((new["first_main"]["main"], new["first_main"]["render"]), (1, 0), "first Main counts")
        extent = new["first_render"]
        expect((extent["width"], extent["height"]), (640, 360), "first render extent")
        e, m, _ = counts(extent)
        if not 1 <= m <= e:
            raise ValueError(f"invalid first render logic counts: ext={e} main={m}")
        expect(counts(extent), (e, m, 1), "first render counts")
        expect(counts(new["render_frame_main"]), (e, m, 1), "logic in first render's frame")
        expect(counts(new["exit"]), (e, m, 1), "exit counts")
    return session, actual_checked, old, new


def measurements(hz, old, new, samples, exit_sample):
    def ms(a, b):
        return (b - a) * 1000 / hz
    request, ready, init = old["request"]["qpc"], old["ready"]["qpc"], new["init"]["qpc"]
    stop = new.get("first_render", new["exit"])["qpc"]
    before = [s for s in samples if s.qpc <= request]
    interval = [s for s in samples if request <= s.qpc <= stop]
    if not before:
        raise ValueError("missing pre-request memory sample")
    lifetime = samples + ([exit_sample] if exit_sample else [])
    result = {
        "qpc_hz": hz, "request_qpc": request, "ready_qpc": ready, "new_init_qpc": init,
        "interval_end_qpc": stop,
        "request_to_ready_observed_ms": ms(request, ready),
        "ready_observed_to_new_init_ms": ms(ready, init),
        "request_to_new_init_ms": ms(request, init),
        "request_to_first_ext_ms": None,
        "request_to_first_main_ms": None,
        "request_to_first_render_frame_main_ms": None,
        "request_to_first_render_ms": None,
        "interval_samples": len(interval),
        "pre_request_sample_age_ms": ms(before[-1].qpc, request),
        "interval_first_sample_offset_ms": ms(request, interval[0].qpc) if interval else None,
        "interval_last_sample_gap_ms": ms(interval[-1].qpc, stop) if interval else None,
        "interval_max_sample_gap_ms": max(
            ms(a, b) for a, b in zip([request] + [s.qpc for s in interval],
                                     [s.qpc for s in interval] + [stop])),
        "lifetime_counters_queried_after_exit": exit_sample is not None,
    }
    for name in ("first_ext", "first_main", "render_frame_main", "first_render"):
        if name in new:
            result[f"request_to_{'first_render_frame_main' if name == 'render_frame_main' else name}_ms"] = (
                ms(request, new[name]["qpc"]))
    for metric in ("working_set_bytes", "private_bytes"):
        result[f"pre_request_{metric}"] = getattr(before[-1], metric)
        result[f"interval_last_sample_{metric}"] = getattr(interval[-1], metric) if interval else None
        result[f"interval_sampled_peak_{metric}"] = max((getattr(s, metric) for s in interval), default=None)
    for metric in ("lifetime_peak_working_set_bytes", "lifetime_peak_pagefile_usage_bytes"):
        result[metric] = max(getattr(s, metric) for s in lifetime)
    return result


def schedule(sides, cases, pairs):
    for pair in range(1, pairs + 1):
        order = sides if pair % 2 else sides[::-1]
        for case in cases:
            # The zero-frame control is a correctness case, not a paired latency sample.
            if case != "zero" or pair == 1:
                for position, side in enumerate(order, 1):
                    yield case, pair, position, side


METRICS = (
    "request_to_ready_observed_ms", "ready_observed_to_new_init_ms", "request_to_new_init_ms",
    "request_to_first_ext_ms", "request_to_first_main_ms", "request_to_first_render_frame_main_ms",
    "request_to_first_render_ms", "interval_sampled_peak_working_set_bytes",
    "interval_sampled_peak_private_bytes", "lifetime_peak_working_set_bytes",
    "lifetime_peak_pagefile_usage_bytes",
)


def summaries(out, runs):
    paired, summary = [], []
    def summarize(case, side, metric, values):
        if values:
            summary.append(dict(case=case, side=side, metric=metric, n=len(values),
                                median=statistics.median(values), minimum=min(values), maximum=max(values)))
    for case in dict.fromkeys(r["case"] for r in runs):
        rows = [r for r in runs if r["case"] == case]
        for metric in METRICS:
            for side in dict.fromkeys(r["side"] for r in rows):
                summarize(case, side, metric, [r[metric] for r in rows
                                              if r["side"] == side and r[metric] is not None])
            values = []
            for pair in sorted({r["pair"] for r in rows}):
                members = [r for r in rows if r["pair"] == pair]
                by_side = {r["side"]: r[metric] for r in members}
                if case != "zero" and len(by_side) == 2 and None not in by_side.values():
                    a, b = by_side["A"], by_side["B"]
                    values.append(b - a)
                    paired.append(dict(case=case, pair=pair, order="".join(r["side"] for r in members),
                                       metric=metric, A=a, B=b, B_minus_A=b - a))
            summarize(case, "B_minus_A", metric, values)
    write_csv(out / "paired.csv", ("case", "pair", "order", "metric", "A", "B", "B_minus_A"), paired)
    write_csv(out / "summary.csv", ("case", "side", "metric", "n", "median", "minimum", "maximum"), summary)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Run on an idle Windows desktop. This launches GUI windows. "
               "Times use QPC; ready and init are observed Lua boundaries, render is hook submission, "
               "not presentation. Interval peaks are sampled, not allocator high-water marks.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--baseline", type=Path, help="unpacked final Phase 2 package (side A)")
    source.add_argument("--package", type=Path, help="single unpacked package (including trace builds)")
    parser.add_argument("--candidate", type=Path, help="unpacked Phase 3 package (side B)")
    parser.add_argument("--trace", action="store_true", help="single package: require a non-empty trace.csv")
    parser.add_argument("--out", type=Path, required=True, help="new output directory outside the packages")
    parser.add_argument("--case", action="append", choices=CASES, help="repeatable; defaults to small, large, zero")
    parser.add_argument("--pairs", type=int, help="pairs (default 4), or repetitions for a single package (default 1)")
    parser.add_argument("--warmup", type=int, default=30, help="old active render frames (default 30)")
    parser.add_argument("--timeout", type=float, default=30, help="per-process seconds (default 30)")
    parser.add_argument("--sample-ms", type=float, default=2, help="sampler sleep in milliseconds (default 2)")
    parser.add_argument("--cc", type=Path, help="MinGW GCC for the fixture clock DLL")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows required")
    if bool(args.baseline) != bool(args.candidate) or (args.trace and args.baseline):
        parser.error("use --baseline with --candidate, or --package [--trace]")
    pairs = args.pairs if args.pairs is not None else (4 if args.baseline else 1)
    minimum = 2 if args.baseline else 1
    if not (minimum <= pairs <= 40 and 1 <= args.warmup <= 600 and
            math.isfinite(args.timeout) and 0 < args.timeout <= 300 and
            math.isfinite(args.sample_ms) and 1 <= args.sample_ms <= 100):
        parser.error(f"require {minimum}..40 pairs/repetitions, 1..600 warmup, "
                     "0 < timeout <= 300 and 1..100 sample-ms")
    out = args.out.resolve()
    packages = ({"A": args.baseline.resolve(), "B": args.candidate.resolve()} if args.baseline else
                {"single": args.package.resolve()})
    for side, package in packages.items():
        if not (package / "LuaWAG.exe").is_file() or not (package / "Luminosa/WagLib/init.lua").is_file():
            parser.error(f"package {side} is missing its executable or bootstrap")
        if out == package or package in out.parents:
            parser.error("--out must be outside the packages")
    tree_cc = BENCH.parents[1] / "LuaWAG-main/build/stage1-frame-trace/tools/ucrt64/bin/gcc.exe"
    cc = args.cc.resolve() if args.cc else (tree_cc if tree_cc.is_file() else shutil.which("gcc"))
    if not cc or not Path(cc).is_file():
        parser.error("MinGW GCC not found; pass --cc")
    out.mkdir(parents=True)
    win = Windows()
    runs, shapes = [], {}
    with tempfile.TemporaryDirectory(prefix="luawag-phase3-clock-") as clock_dir:
        clock = build_clock(Path(clock_dir), cc)
        cases = dict.fromkeys(args.case or CASES)
        for case, pair, position, side in schedule(tuple(packages), cases, pairs):
            run_out = out / f"{case}-{pair:02d}-{side}"
            run_out.mkdir()
            package = packages[side]
            try:
                with tempfile.TemporaryDirectory(prefix="luawag-phase3-reload-") as temp:
                    work = Path(temp)
                    files = stage_package(package, work, clock, case, args.warmup)
                    (run_out / "shape.json").write_text(json.dumps(files, indent=2), encoding="utf-8")
                    expect(tuple(files), shapes.setdefault(case, tuple(files)), "staged Lua path set")
                    code, samples, last = capture(win, work, run_out, args.timeout, args.sample_ms)
                trace = run_out / "trace.csv"
                trace_exists = trace.is_file() and trace.stat().st_size > 0
                if args.trace or args.baseline:
                    expect(trace_exists, args.trace, "non-empty trace CSV")
                session, checked, old, new = validate(run_out, case, args.warmup, len(files), code)
                payload_files, payload_size = CASES[case]
                row = dict(case=case, pair=pair, position=position, side=side, package=side,
                           session=session, reload_id=1, warmup=args.warmup, sample_ms=args.sample_ms,
                           payload_files=payload_files, payload_bytes_per_file=payload_size,
                           staged_lua_bytes=sum(files.values()), staged_lua_files=len(files),
                           preflight_checked=checked, new_ext=new["exit"]["ext"], new_main=new["exit"]["main"],
                           new_render=new["exit"]["render"], trace_csv=trace_exists,
                           **measurements(win.hz, old, new, samples, last))
                runs.append(row)
                write_csv(out / "runs.csv", row.keys(), runs)
                summaries(out, runs)
                print(f"PASS {run_out.name}: checked={checked} new render={row['new_render']} "
                      f"request -> first render={row['request_to_first_render_ms']} ms", flush=True)
            except (OSError, ValueError, KeyError, IndexError, TypeError) as err:
                (run_out / "failure.txt").write_text(str(err), encoding="utf-8")
                parser.exit(1, f"FAIL {run_out.name}: {type(err).__name__}; see the local failure.txt\n")


if __name__ == "__main__":
    main()
