"""Measure completed collision settlements in the real SeedGame play/replay fixture."""

import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path

from collision_trace import runtime_trace, validate_settlement_time
from run_phase2_draw import expect, nearest_rank
from run_seedgame_render import ENGINE, launch, release_build, validate


COUNTS = ("requests", "items", "candidates", "hits")


def check_cycle(phase, row):
    cycle = phase["cpu_frame"]
    if row["cpu_frame"] != cycle:
        raise ValueError(f"cycle {cycle}: observation belongs to {row['cpu_frame']}")
    if phase["state"] == "paused":
        if any(row[field] != "" for field in (*COUNTS, "ms")):
            raise ValueError(f"cycle {cycle}: paused cycle has a settlement")
        return None
    counts = {key: int(row[key]) for key in COUNTS}
    elapsed = float(row["ms"])
    if min(counts.values()) < 0 or counts["hits"] > counts["candidates"] or not math.isfinite(elapsed) or elapsed < 0:
        raise ValueError(f"cycle {cycle}: invalid collision statistics {row}")
    if counts["requests"] == 0 and (any(counts.values()) or elapsed != 0):
        raise ValueError(f"cycle {cycle}: empty request queue carried stale statistics")
    expected = int(phase["action"] in ("play", "replay"))
    expect(counts["requests"], expected, f"cycle {cycle} SeedGame group-pair requests")
    return dict(**counts, ms=elapsed)


def verify_trace(phase, stats, sample):
    label = f"native collision cycle {phase['cpu_frame']}"
    expect((sample["cpu_frame"], sample["logical_frame"]), (int(phase["cpu_frame"]), int(phase["frame"])), label)
    if stats is None:
        expect(sample["path"], "pause_drop", label)
        expect(sample["dropped_requests"], 0, label + " SeedGame pause registrations")
        validate_settlement_time(sample, None)
        return
    expect(sample["path"], "pair" if stats["requests"] else "empty", label)
    validate_settlement_time(sample, stats["ms"])
    observed = (sample["request_count"], sample["items"], sample["unique_candidates"], sample["hits"])
    expect(observed, tuple(stats[key] for key in COUNTS), label)
    for request in sample["requests"]:
        expect((request["kind"], request["group_a"], request["group_b"]), ("pair", 1, 3), label)


def summarize(folder, *, trace=False):
    phases, diagnostics = validate(folder)
    native = runtime_trace(folder, trace, len(phases))
    groups = defaultdict(list)
    replay_check = {"play": [], "replay": []}
    unsettled = 0
    with (folder / "collision-stats.csv").open(encoding="utf-8-sig", newline="") as stream:
        for phase, diag, row in zip(phases, diagnostics, csv.DictReader(stream), strict=True):
            stats = check_cycle(phase, row)
            if trace:
                sample = native[int(phase["cpu_frame"]) - 1]
                verify_trace(phase, stats, sample)
            if stats is None:
                unsettled += 1
                continue
            # perf_log serializes frame_ms to three decimals; settlement is nested within that frame.
            if stats["ms"] > diag["frame_ms"] + 0.000501:
                raise ValueError(f"cycle {phase['cpu_frame']}: collision settlement exceeds frame work")
            action = phase["action"]
            if action in replay_check:
                replay_check[action].append(tuple(stats[k] for k in COUNTS))
            record = dict(**stats, frame_ms=diag["frame_ms"])
            if trace and sample["path"] == "pair":
                record.update(grid_entries=sample["grid_entries"], rebuild_ns=sample["rebuild_ns"],
                              candidate_ns=sample["candidate_ns"], unique_candidates=sample["unique_candidates"],
                              request_scans=sample["request_scans"], query_ns=sum(r["query_ns"] for r in sample["requests"]),
                              callback_ns=sum(r["callback_ns"] for r in sample["requests"]))
            groups[action].append(record)
    if replay_check["play"] != replay_check["replay"]:
        raise ValueError("collision counts differ between recording and replay")
    report = {}
    for action, rows in groups.items():
        metrics = {}
        for key in dict.fromkeys(key for row in rows for key in row):
            values = [row[key] for row in rows if key in row]
            metrics[key] = dict(n=len(values), min=min(values), p50=nearest_rank(values, .5),
                                p95=nearest_rank(values, .95), max=max(values))
        # Compare quantiles after subtracting each cycle's own settlement.
        # This is an optimistic direct-time bound, not a measured parallel speedup.
        without_settlement = [max(0.0, row["frame_ms"] - row["ms"]) for row in rows]
        bound = {name: metrics["frame_ms"][name] - nearest_rank(without_settlement, prob)
                 for name, prob in (("p50", .5), ("p95", .95))}
        report[action] = dict(cycles=len(rows), metrics=metrics, max_direct_saving_ms=bound)
    return dict(cycles=len(phases), unsettled=unsettled, actions=report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Windows or Linux Release package")
    parser.add_argument("--trace", action="store_true", help="require and cross-check native collision spans")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    package, out = args.package.resolve(), args.out.resolve()
    if args.rounds < 1 or out.is_relative_to(package):
        parser.error("provide positive rounds and a new output directory outside the package")
    release_build(package, require_trace=args.trace, executable=ENGINE)
    out.mkdir(parents=True)
    for i in range(1, args.rounds + 1):
        folder = out / f"{i}-seedgame"
        folder.mkdir()
        launch(package, folder, collision_stats=True)
        report = summarize(folder, trace=args.trace)
        (folder / "collision-summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"PASS {folder.name}: {report['cycles']} cycles, {report['unsettled']} unsettled", flush=True)


if __name__ == "__main__":
    main()
