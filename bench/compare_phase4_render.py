"""Alternate two uninstrumented Release packages on identical render workloads."""

import argparse
from bisect import bisect_left, bisect_right
import csv
from datetime import datetime
import json
import math
import re
from pathlib import Path
import subprocess
import sys

from run_phase2_draw import expect, nearest_rank
from run_phase4_render import CASES, check_spawn_order, launch, scene_items
from run_seedgame_render import release_build
from seedgame_geometry import COUNTERS, WINDOW_MS


NATIVE_WINDOW = re.compile(r"^\[L1\]\[([^\]]+)\]\[debug\] (帧率|渲染统计)")
RATE_VALUES = re.compile(r"（fps=\d+(?:\.\d+)?\s+每帧=(\d+\.\d{3}) ms）")


def check_geometry(log, times, batches, items):
    """Check native windows against a fixed batch count or one observed count per cycle."""
    fixed_batches = isinstance(batches, int)
    units_per_cycle = batches if fixed_batches else items
    if not fixed_batches:
        expect(len(batches), len(times), "A/B batch count coverage")
    windows = covered_min = covered_max = 0
    rate_ms = last_stats_ms = None
    for line in log:
        header = NATIVE_WINDOW.match(line)
        if header is None:
            continue
        timestamp, record = header.groups()
        stamp = round(datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%f%z").timestamp() * 1000)
        if record == "帧率":
            rate = RATE_VALUES.fullmatch(line, header.end())
            if not rate:
                raise ValueError(f"malformed native frame-rate record: {line}")
            if rate_ms is not None:
                raise ValueError("missing native geometry for previous frame-rate window")
            mean_us = int(rate[1].replace(".", ""))
            rate_ms = stamp
            continue
        if rate_ms is None or rate_ms > stamp:
            raise ValueError("native geometry without preceding frame-rate window")
        counters = COUNTERS.fullmatch(line, header.end())
        if not counters:
            raise ValueError(f"malformed native geometry: {line}")
        submissions, flushes, vertices, primitives = map(int, counters.groups())
        expect(flushes, submissions, "A/B native flush count")

        # A cycle writes perf before both native lines, then starts its successor.
        # Millisecond ties can leave a range for the zero-batch fixture.
        low = max(covered_min + 1, bisect_left(times, stamp))
        high = bisect_right(times, rate_ms)
        if units_per_cycle:
            cycles, remainder = divmod(submissions if fixed_batches else primitives, units_per_cycle)
            end = covered_max + cycles
            if remainder or cycles == 0 or not low <= end <= high:
                raise ValueError(f"native geometry window ends at {end}, expected cycles {low}..{high}")
            if not fixed_batches:
                expect(submissions, sum(batches[covered_max:end]), "A/B native submissions")
            low = high = end
        else:
            expect(submissions, 0, "A/B empty submissions")
            if low > high:
                raise ValueError("empty native window has no advancing CPU cycle")
            cycles = 0
        expect((vertices, primitives), (cycles*items*4, cycles*items), "A/B native geometry")
        # The first poll sets the epoch. The printed mean is rounded to 0.001 ms.
        # For tied empty frames, keep every end that could span the full period.
        mean_upper_ns = mean_us * 1000 + 500
        min_timed_cycles = (WINDOW_MS * 1_000_000 + mean_upper_ns - 1) // mean_upper_ns
        low = max(low, (covered_min if windows else 1) + min_timed_cycles)
        if low > high:
            raise ValueError("recorded mean and cycle count cannot cover the native period")
        # The steady-clock epoch is set after the boundary cycle's perf row, before
        # the native report (before cycle 2 for the initial epoch). Wall stamps are in ms.
        epoch_earliest = times[max(covered_min - 1, 0)]
        epoch_latest = times[1] if last_stats_ms is None else last_stats_ms
        if rate_ms - epoch_earliest + 1 < WINDOW_MS:
            raise ValueError("native geometry window is shorter than one second")
        if low >= 2 and times[low-2] - epoch_latest > WINDOW_MS:
            raise ValueError("missing complete native geometry window between reports")
        windows += 1
        covered_min, covered_max = low, high
        last_stats_ms, rate_ms = stamp, None
    if not windows or rate_ms is not None:
        raise ValueError("missing native renderer statistics for a complete one-second window")
    if times[-1] - last_stats_ms > WINDOW_MS:
        raise ValueError("unreported geometry tail contains a full second")
    return dict(geometry_windows=windows, covered_cycles_min=covered_min, covered_cycles_max=covered_max,
                tail_cycles_min=len(times)-covered_max, tail_cycles_max=len(times)-covered_min)


def validate_plain(output, case, warmup, samples, *, historical=False):
    """Replay saved metrics; historical=True permits a missing order record, reported as unrecorded."""
    order_status = check_spawn_order(output, case, historical)
    if (output / "trace.csv").exists():
        raise ValueError("A/B package contains render trace instrumentation")
    log = (output / "engine.log").read_text(encoding="utf-8-sig").splitlines()
    if not log or any(line.startswith(("[L2]", "[L3]", "[L4]")) for line in log):
        raise ValueError("A/B engine log contains an unexpected error")
    with (output / "render-fixture.csv").open(encoding="utf-8-sig", newline="") as stream:
        scene = list(csv.DictReader(stream))
    perf = [json.loads(line) for line in (output / "perf_log.jsonl").read_text(encoding="utf-8-sig").splitlines()]
    if len({row["session"] for row in perf}) != 1:
        raise ValueError("A/B diagnostics combine different sessions")
    if any(b["t"] < a["t"] for a,b in zip(perf,perf[1:])):
        raise ValueError("A/B diagnostic wall clock moved backwards")
    expect((len(scene), len(perf)), (warmup+samples, warmup+samples), "A/B complete frame count")
    count = CASES[case]
    batches = 3 if case == "light-bands" else count if "alternate" in case else (count+2047)//2048
    items = scene_items(case)
    window_batches = [row["draw_calls"] for row in perf] if case == "mixed-layer" else batches
    coverage = check_geometry(log, [row["t"] for row in perf], window_batches, items)
    for cycle, (fixture, row) in enumerate(zip(scene, perf), 1):
        logical = cycle - min(max(cycle - (warmup+2), 0), 3) if case == "pause" else cycle
        expect(int(fixture["cpu_frame"]), cycle, "A/B cycle")
        expect(int(fixture["logical_frame"]), logical, "A/B logical frame")
        expect(row["frame"], logical, "A/B diagnostic frame")
        expect(row["containers"], count, "A/B live count")
        if case != "mixed-layer":
            expect(row["draw_calls"], batches, "A/B draw batches")
        elif row["draw_calls"] < 1:
            raise ValueError(f"cycle {cycle}: missing mixed-layer draw calls")
        expect(row["target_fps"], 60, "A/B target frame rate")
        expect(row["light_lights"], 1 if case == "light-bands" else 0, "A/B maximum pass lights")
        expect(row["light_commits"], 3 if case == "light-bands" else 0, "A/B light commit count")
        fill = row["light_fill_ratio"]
        if not math.isfinite(fill) or (fill <= 0 if case == "light-bands" else fill != 0):
            raise ValueError("A/B unexpected light fill estimate")
        if not math.isfinite(row["frame_ms"]) or row["frame_ms"] < 0:
            raise ValueError("A/B invalid frame duration")
        if cycle > warmup:
            expect(tuple(int(fixture[k]) for k in ("output_w", "output_h", "frame_w", "frame_h")),
                   (640,360,640,360), "A/B render/output geometry")
    values = [row["frame_ms"] for row in perf[warmup:]]
    # Consecutive diagnostic timestamps also expose limiter/OS scheduling effects;
    # they are neither GPU time nor physical display intervals.
    intervals = [b["t"]-a["t"] for a,b in zip(perf[warmup:-1],perf[warmup+1:])]
    return dict(spawn_order=order_status, **coverage,
                frame_p50_ms=nearest_rank(values,.5), frame_p95_ms=nearest_rank(values,.95),
                cycle_p50_ms=nearest_rank(intervals,.5), cycle_p95_ms=nearest_rank(intervals,.95))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=30)
    parser.add_argument("--samples", type=int, default=90)
    args = parser.parse_args()
    if args.rounds < 1 or args.warmup < 1 or args.samples < 6:
        parser.error("rounds/warmup must be positive; samples must be at least 6")
    packages = dict(baseline=args.baseline.resolve(), candidate=args.candidate.resolve())
    output = args.out.resolve()
    if any(output == path or path in output.parents for path in packages.values()):
        parser.error("output must be outside both packages")
    for package in set(packages.values()):
        release_build(package)
    expect(packages["candidate"].name, packages["baseline"].name, "A/B LuaWAG project version")
    output.mkdir(parents=True)
    rows = []
    for round_no in range(1,args.rounds+1):
        order = ("baseline","candidate") if round_no % 2 else ("candidate","baseline")
        for case in dict.fromkeys(args.case or ("sorted","reverse","shuffled","small-shuffled",
                                                "large-sorted","large-shuffled","light-bands")):
            for build in order:
                dest = output / f"{round_no}-{case}-{build}"
                dest.mkdir()
                launch(packages[build],dest,case,args.warmup,args.samples,0)
                result = dict(round=round_no,case=case,build=build,
                              **validate_plain(dest,case,args.warmup,args.samples))
                rows.append(result)
                with (output / "summary.csv").open("w",encoding="utf-8",newline="") as stream:
                    writer = csv.DictWriter(stream,result.keys())
                    writer.writeheader()
                    writer.writerows(rows)
                print(f"PASS {round_no} {case} {build}: frame P50/P95 "
                      f"{result['frame_p50_ms']:.3f}/{result['frame_p95_ms']:.3f} ms",flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError,ValueError,subprocess.SubprocessError) as error:
        sys.exit(f"phase4 compare: {error}")
