"""Compare native SeedGame geometry windows with a validated baseline render trace."""

import json
import re
from datetime import datetime


NATIVE_STATS = re.compile(r"^\[L1\]\[([^\]]+Z)\]\[debug\] 渲染统计")
FRAME_RATE = re.compile(r"^\[L1\]\[([^\]]+Z)\]\[debug\] 帧率（fps=[\d.]+\s+每帧=(\d+\.\d{3}) ms）$")
COUNTERS = re.compile(r"（提交=(\d+) flush=(\d+) 顶点=(\d+) 图元=(\d+)）")
QUAD_UPLOAD_BYTES = 4 * 24 + 6 * 2  # renderer::vertex and uint16_t fan indices
WINDOW_MS = 1000  # frame_pipeline polls once per cycle, then resets the epoch to that poll.


def validate_geometry(folder, reference_samples):
    """Return windows, covered_cycles and tail_cycles for this all-quad fixture.

    reference_samples is the complete, validated sequence from render_trace.summarize.
    Native geometry counts are window totals. The final partial window is not logged.
    """
    with (folder / "perf_log.jsonl").open(encoding="utf-8-sig") as stream:
        perf = [json.loads(line) for line in stream]
    if len(perf) != len(reference_samples):
        raise ValueError(f"cycle count: perf {len(perf)}, reference {len(reference_samples)}")

    cycle_at_submissions = {}
    item_totals = [0]
    times = []
    submissions = 0
    for cycle, (row, sample) in enumerate(zip(perf, reference_samples), 1):
        actual, stamp = row["draw_calls"], row.get("t")
        if type(stamp) is not int or (times and stamp < times[-1]):
            raise ValueError(f"cycle {cycle}: missing or non-monotonic diagnostic timestamp {stamp!r}")
        times.append(stamp)
        if sample["cpu_frame"] != cycle:
            raise ValueError(f"reference cycle {cycle}: got CPU frame {sample['cpu_frame']}")
        if actual != sample["batches"] or actual < 1:
            raise ValueError(f"cycle {cycle}: draw_calls={actual}, reference batches={sample['batches']}"
                             " (positive batches required)")
        items = sample["items"]
        if items < actual or sample["upload_bytes"] != items * QUAD_UPLOAD_BYTES:
            raise ValueError(f"reference cycle {cycle}: incompatible with quad geometry: "
                             f"{items} items, {actual} batches, {sample['upload_bytes']} upload bytes")
        submissions += actual
        cycle_at_submissions[submissions] = cycle
        item_totals.append(item_totals[-1] + items)

    windows = covered = reported_submissions = 0
    rate_ms = None
    # The epoch starts after the first perf row and before the second.
    epoch_upper_ms = times[1] if len(times) > 1 else None
    with (folder / "engine.log").open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            rate = FRAME_RATE.match(line)
            if rate:
                if rate_ms is not None:
                    raise ValueError(f"engine.log:{line_no}: missing geometry for preceding frame-rate window")
                rate_ms = round(datetime.fromisoformat(rate[1]).timestamp() * 1000)
                mean_frame_us = int(rate[2].replace(".", ""))
                continue
            header = NATIVE_STATS.match(line)
            if not header:
                continue
            if rate_ms is None:
                raise ValueError(f"engine.log:{line_no}: missing frame-rate record for geometry window")
            counters = COUNTERS.fullmatch(line.rstrip(), header.end())
            if not counters:
                raise ValueError(f"engine.log:{line_no}: malformed native render statistics")
            batches, flushes, vertices, primitives = map(int, counters.groups())
            reported_submissions += batches
            end = cycle_at_submissions.get(reported_submissions)
            if end is None or end <= covered:
                raise ValueError(f"engine.log:{line_no}: no advancing cycle boundary at "
                                 f"{reported_submissions} cumulative submissions")
            label = f"engine.log:{line_no}, cycles {covered + 1}-{end}"
            if flushes != batches:
                raise ValueError(f"{label}: {flushes} flushes for {batches} submissions")
            if vertices != 4 * primitives:
                raise ValueError(f"{label}: incompatible with quad geometry: "
                                 f"{vertices} vertices for {primitives} primitives")
            expected_items = item_totals[end] - item_totals[covered]
            if primitives != expected_items:
                raise ValueError(f"{label}: expected {expected_items} quads, got {primitives}")
            # The closing cycle writes perf, samples the steady clock, then logs
            # FPS and geometry before the next cycle can write perf.
            if rate_ms < times[end - 1] or (end < len(times) and rate_ms > times[end]):
                raise ValueError(f"{label}: native window timestamp {rate_ms} outside closing cycle")
            geometry_ms = round(datetime.fromisoformat(header[1]).timestamp() * 1000)
            if geometry_ms < rate_ms or (end < len(times) and geometry_ms > times[end]):
                raise ValueError(f"{label}: geometry timestamp {geometry_ms} outside the closing cycle after FPS {rate_ms}")
            epoch_lower_ms = times[covered - 1] if covered else times[0]
            if rate_ms - epoch_lower_ms + 1 < WINDOW_MS:
                raise ValueError(f"{label}: wall timestamps cannot cover the native period")
            # A stalled closing cycle can take arbitrarily long. Only an earlier
            # poll already past the deadline proves a missing intermediate window.
            if end == 1 or (end > covered + 1 and times[end - 2] - epoch_upper_ms > WINDOW_MS):
                raise ValueError(f"{label}: incorrect native window boundary")
            # Logging can be delayed after the steady-clock poll. Each FPS row
            # independently bounds elapsed time (mean rounded to 0.001 ms).
            timed_cycles = end - covered if windows else end - 1
            elapsed_upper_ns = timed_cycles * (mean_frame_us * 1000 + 500)
            if elapsed_upper_ns < WINDOW_MS * 1_000_000:
                raise ValueError(f"{label}: recorded mean and cycle count cannot cover the native period")
            elapsed_upper_ms = (elapsed_upper_ns + 999_999) // 1_000_000
            epoch_upper_ms = min(rate_ms, epoch_upper_ms + elapsed_upper_ms)
            rate_ms = None
            windows += 1
            covered = end

    if rate_ms is not None:
        raise ValueError("missing geometry for final frame-rate window in engine.log")
    if not windows:
        raise ValueError("missing native render statistics windows in engine.log")
    # The final perf stamp precedes its poll. Both wall stamps truncate
    # to ms, so exactly 1000 ms can still be a partial tail.
    tail_ms = times[-1] - epoch_upper_ms
    if tail_ms > WINDOW_MS:
        raise ValueError(f"missing native geometry window after cycle {covered}: tail spans {tail_ms} ms")
    return dict(windows=windows, covered_cycles=covered, tail_cycles=len(times) - covered)
