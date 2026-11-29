"""Run reproducible Lua collision requests in an unpacked Windows package."""

import argparse
from collections import Counter
import csv
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import NamedTuple

from collision_trace import runtime_trace, validate_settlement_time
from run_phase2_draw import expect, nearest_rank, stage_package
from run_seedgame_render import ROOT, cmake_settings, release_build


class Case(NamedTuple):
    quartets: int
    pools: int
    per_tile: int
    shape: str
    action: str


# Each comparison changes one of size, pool placement, density, shape or requests.
CASES = {f"small-{a}": Case(12, 1, 1, "mixed", a) for a in ("none", "one", "pair", "multi")}
CASES.update({f"cross-{a}": Case(1024, 4, 1, "mixed", a) for a in ("none", "one", "pair", "multi")})
CASES.update({"single-pair": Case(1024, 1, 1, "mixed", "pair"),
              "points-pair": Case(1024, 4, 1, "points", "pair"),
              "dense-pair": Case(1024, 4, 4, "mixed", "pair"),
              "dense-multi": Case(1024, 4, 4, "mixed", "multi")})
REQUESTS = {"none": (), "one": ("one",), "pair": ("forward",), "multi": ("one", "forward", "reverse")}
GROUPS = {"forward": ("pair", 1, 2), "reverse": ("pair", 2, 1), "one": ("check_one", None, 2)}
ARTIFACTS = ("engine.log", "debug/perf_log.jsonl", "debug/errors.jsonl", "trace.csv",
             "pools.csv", "ordered-hits.csv", "collision.csv")


def build_identity(package, require_trace):
    package = package.resolve()
    build = release_build(package, require_trace=require_trace)
    settings = cmake_settings(build / "CMakeCache.txt", {
        b"CMAKE_PROJECT_NAME", b"CMAKE_PROJECT_VERSION", b"CMAKE_HOME_DIRECTORY", b"CMAKE_BUILD_TYPE",
        b"CMAKE_GENERATOR", b"CMAKE_CXX_COMPILER", b"CMAKE_CXX_FLAGS", b"CMAKE_CXX_FLAGS_RELEASE",
        b"WAG_DEVTOOLS_TRACE", b"WAG_DEVTOOLS_PROBE", b"WAG_TRACE_RECORDS",
    })
    source = settings.get("CMAKE_HOME_DIRECTORY")
    if not source or Path(source).resolve() != ROOT:
        raise ValueError(f"{build}: expected CMAKE_HOME_DIRECTORY {ROOT}, got {source}")
    return dict(package=str(package), build_dir=str(build), cmake=settings,
                scope="instrumented_collision_trace" if require_trace else "uninstrumented_release_frame_time")


def ordered_hits(case, request):
    # Only enumerate known overlaps inside each tile. For mixed geometry A overlaps B/C,
    # D overlaps C only. In the points control all four centres are distinct.
    if case.shape == "points":
        return []

    def side_index(i):
        return (i - 1) % case.pools, i

    pairs = []
    for start in range(0, case.quartets, case.per_tile):
        bases = range(4*start, 4*(start+case.per_tile), 4)
        for a in bases:
            for b in bases:
                if request == "one":
                    if a == 0:
                        pairs.extend([(1, b+2), (1, b+3)])
                else:
                    pairs.extend([(a+1, b+2), (a+1, b+3)])
                    pairs.append((a+4, b+3))
        if request == "one":
            break
    # Pair callbacks follow sorted side-table index pairs, oriented to the requested groups.
    pairs.sort(key=lambda pair: sorted(map(side_index, pair)))
    return [(b, a) for a, b in pairs] if request == "reverse" else pairs


def workload(case, action):
    requests = REQUESTS[action]
    n, k = 4 * case.quartets, case.per_tile
    grid = "forward" in requests
    # Mixed: all 4k share the right cell, A/C also share the left. Points: 2k
    # per cell with no duplicates. No two tiles share a cell.
    mixed = case.shape == "mixed"
    pairs_per_tile = math.comb(4*k, 2) if mixed else 2 * math.comb(2*k, 2)
    unique = (case.quartets // k) * pairs_per_tile if grid else 0
    pair_hits = case.quartets * k * 3 if mixed else 0
    # Mixed: 2k objects from each group share the right cell. Points: each
    # cell contains k from each group. Count each cross-group pair once.
    pair_scans = case.quartets * k * (4 if mixed else 2) if action == "pair" else unique
    work = {r: (n, 2*k if mixed else 0) if r == "one" else (pair_scans, pair_hits) for r in requests}
    return dict(items=n if requests else 0,
                grid_entries=case.quartets * (6 if case.shape == "mixed" else 4) if grid else 0,
                unique_candidates=unique, public_candidates=sum(n if r == "one" else unique for r in requests),
                work=work)


def fixture(case, warmup, samples):
    source = Path(__file__).with_name("phase5_collision.lua").read_text(encoding="utf-8")
    return (f"local quartets,pool_count,per_tile={case.quartets},{case.pools},{case.per_tile}\n"
            f'local shape,action,warmup,samples="{case.shape}","{case.action}",{warmup},{samples}\n' + source)


def launch(package, output, case, warmup, samples, *, source=None):
    if source is None:
        source = fixture(case, warmup, samples)
    with tempfile.TemporaryDirectory(prefix="luawag-phase5-") as folder:
        work = Path(folder)
        stage_package(package, work, source)
        env = {k: v for k, v in os.environ.items()
               if not (k.startswith("WAG_") and (k.endswith("_SELFTEST") or k.startswith("WAG_PROBE_")))}
        env.update(WAG_PROBE_EVERY="0", WAG_TRACE_CSV=str(work / "trace.csv"))
        try:
            with (output / "stdout.log").open("wb") as stdout, (output / "stderr.log").open("wb") as stderr:
                subprocess.run([str(work / "LuaWAG.exe"), "--non-interactive", "--no-focus-pause", "--diagnostics"],
                               cwd=work, env=env, stdout=stdout, stderr=stderr, check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=max(90, (warmup+samples)//20))
        finally:
            for name in ARTIFACTS:
                path = work / name
                if path.is_file():
                    shutil.copyfile(path, output / path.name)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def check_geometry(output, case, proof_action):
    n = case.quartets * 4
    expect([(int(r["pool"]), int(r["live"])) for r in read_csv(output / "pools.csv")],
           [(p+1, len(range(p, n, case.pools))) for p in range(case.pools)], "live objects per pool")
    rows = iter(read_csv(output / "ordered-hits.csv"))
    for name in GROUPS:
        if name in REQUESTS[proof_action]:
            for i, (a, b) in enumerate(ordered_hits(case, name), 1):
                row = next(rows, None)
                expect(row, dict(request=name, left=str(a), right=str(b)), f"{name} ordered hit {i}")
    expect(next(rows, None), None, "end of ordered hits")


def check_trace(frame, cycle, action, expected):
    work = expected["work"]
    expect((frame["cpu_frame"], frame["logical_frame"]), (cycle, cycle), f"cycle {cycle} trace identity")
    path = {"none": "empty", "one": "check_one", "pair": "pair", "multi": "pair"}[action]
    expect(frame["path"], path, f"cycle {cycle} trace path")
    for key in ("items", "grid_entries", "unique_candidates"):
        expect(frame[key], expected[key], f"cycle {cycle} trace {key}")
    # Inter-request delivery order is not a public guarantee. Compare each named request.
    actual = Counter((r["kind"], r["group_a"], r["group_b"], r["scans"], r["hits"]) for r in frame["requests"])
    expect(actual, Counter((*GROUPS[r], *counts) for r, counts in work.items()), f"cycle {cycle} trace requests")


def duration(value, label):
    ms = float(value)
    if not math.isfinite(ms) or ms < 0:
        raise ValueError(f"{label}: invalid duration {value}")
    return ms


def validate(output, case, warmup, samples, *, require_trace=False):
    log = (output / "engine.log").read_text(encoding="utf-8-sig").splitlines()
    errors = [line for line in log if line.startswith(("[L2]", "[L3]", "[L4]"))]
    if not log or errors:
        raise ValueError(f"{output}: invalid engine log: {errors[:1]}")
    if (not any(line.endswith("][main] LuaWAG 启动") for line in log)
            or not any(line.endswith("][main] 诊断导出已开启（--diagnostics）") for line in log)
            or not log[-1].endswith("][engine] 引擎关闭")):
        raise ValueError(f"{output}: engine.log missing startup, diagnostics or normal shutdown")
    total = 1 + warmup + samples + 1  # proof, actual workload warmup and samples, final Ext readout
    proof_action = "pair" if case.action == "none" else case.action
    check_geometry(output, case, proof_action)
    stats = list(read_csv(output / "collision.csv"))
    perf = [json.loads(line) for line in (output / "perf_log.jsonl").read_text(encoding="utf-8-sig").splitlines()]
    expect((len(stats), len(perf)), (total-1, total), "settled actions and complete perf cycles")
    trace = runtime_trace(output, require_trace, total)
    frames = []
    for cycle, diag in enumerate(perf, 1):
        phase = ("proof" if cycle == 1 else "readout" if cycle == total else
                 "warmup" if cycle <= 1 + warmup else "sample")
        action = proof_action if phase == "proof" else "none" if phase == "readout" else case.action
        expected = workload(case, action)
        work = expected["work"]
        label = f"{phase} cycle {cycle}"
        expect((diag["frame"], diag["containers"], diag["draw_calls"]),
               (cycle, 4*case.quartets, 0), f"{label} perf")
        row = dict(cpu_frame=cycle, logical_frame=diag["frame"], phase=phase, action=action,
                   frame_ms=duration(diag["frame_ms"], label), collision_ms=None)
        if phase != "readout":
            s = stats[cycle-1]
            expect((int(s["cpu_frame"]), int(s["logical_frame"]), int(s["observed_ext"]), s["phase"], s["action"]),
                   (cycle, cycle, cycle+1, phase, action), f"{label} source of Lua stats")
            for name in GROUPS:
                expect(int(s[name]), work[name][1] if name in work else -1, f"{label} {name} callback hits")
            counts = len(work), expected["items"], expected["public_candidates"], sum(v[1] for v in work.values())
            expect(tuple(int(s[k]) for k in ("requests", "items", "candidates", "hits")), counts, f"{label} Lua stats")
            row["collision_ms"] = duration(s["ms"], label)
            # perf_log rounds frame_ms to three decimal places.
            if row["collision_ms"] > row["frame_ms"] + 0.000501:
                raise ValueError(f"{label}: collision {row['collision_ms']} ms exceeds frame "
                                 f"{row['frame_ms']} ms plus 0.000501 ms tolerance")
            if not work:
                expect(row["collision_ms"], 0, f"{label} empty settlement")
        if trace:
            sample = trace[cycle-1]
            check_trace(sample, cycle, action, expected)
            if phase != "readout":
                validate_settlement_time(sample, row["collision_ms"])
        frames.append(row)

    with (output / "frames.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, frames[0].keys())
        writer.writeheader()
        writer.writerows(frames)
    if trace:
        (output / "collision-trace.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")
    expected = workload(case, case.action)
    result = dict(**case._asdict(), containers=4*case.quartets, warmup=warmup, samples=samples,
                  trace="collision" if trace else "absent",
                  expected_grid_entries=expected["grid_entries"], expected_unique_candidates=expected["unique_candidates"],
                  expected_public_candidates=expected["public_candidates"],
                  expected_request_scans=sum(v[0] for v in expected["work"].values()),
                  expected_hits=sum(v[1] for v in expected["work"].values()))
    for key in ("frame_ms", "collision_ms"):
        values = [f[key] for f in frames if f["phase"] == "sample"]
        for percentile in (50, 95):
            result[f"{key}_p{percentile}"] = nearest_rank(values, percentile / 100)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Omit --case for the full suite. "
                                     "frame_ms is perf work time excluding the limiter sleep.")
    parser.add_argument("--package", type=Path, required=True, help="this checkout's Release build/bin/<package>")
    parser.add_argument("--out", type=Path, required=True, help="new output directory outside the package")
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--require-trace", action="store_true",
                        help="use TRACE ON / PROBE OFF for collision attribution; default requires OFF / OFF")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--warmup", type=int, default=6)
    parser.add_argument("--samples", type=int, default=24)
    args = parser.parse_args()
    package, out = args.package.resolve(), args.out.resolve()
    if args.rounds < 1 or args.samples < 1 or args.warmup < 0:
        parser.error("rounds and samples must be positive and warmup nonnegative")
    if not (package / "LuaWAG.exe").is_file() or out.is_relative_to(package):
        parser.error("provide an unpacked Windows package and an output directory outside it")
    identity = build_identity(package, args.require_trace)
    cases = {name: fixture(CASES[name], args.warmup, args.samples) for name in dict.fromkeys(args.case or CASES)}
    run = dict(build=identity, rounds=args.rounds, warmup=args.warmup, samples=args.samples,
               sample_cycles_inclusive=[2+args.warmup, 1+args.warmup+args.samples],
               frame_ms="CPU frame work excluding limiter sleep; synthetic serial Lua requests",
               cases={name: CASES[name]._asdict() for name in cases})
    out.mkdir(parents=True)
    (out / "run.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    with (out / "summary.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = None
        for round_no in range(1, args.rounds+1):
            for name, source in cases.items():
                dest = out / f"{round_no}-{name}"
                dest.mkdir()
                print(f"Running {dest.name}", flush=True)
                case = CASES[name]
                launch(package, dest, case, args.warmup, args.samples, source=source)
                result = dict(round=round_no, case=name,
                              **validate(dest, case, args.warmup, args.samples, require_trace=args.require_trace))
                if writer is None:
                    writer = csv.DictWriter(stream, result.keys())
                    writer.writeheader()
                writer.writerow(result)
                stream.flush()
                print(f"PASS {dest.name} frame P50/P95 {result['frame_ms_p50']:.3f}/{result['frame_ms_p95']:.3f} ms",
                      flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"phase5 collision: {error}")
