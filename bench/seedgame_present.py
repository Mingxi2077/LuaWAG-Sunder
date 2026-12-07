"""Verify SeedGame's per-process Intel PresentMon service frame-event exports offline."""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path, PureWindowsPath
import sys

from run_phase2_draw import nearest_rank
from run_seedgame_render import ROOT, TOTAL, release_build, validate


APP = "LuaWAG.exe"
CAPTURE_VERSION = 2
DRAIN_SECONDS = 2
# The fixture has 942 cycles. The service captures two fewer frame events at the boundaries.
EDGE_BUDGET = 2
TIMINGS = ("BETWEEN_DISPLAY_CHANGE", "UNTIL_DISPLAYED", "DISPLAYED_TIME")
FIELDS = ("PROCESS_ID", "SWAP_CHAIN_ADDRESS", "PRESENT_START_QPC", *TIMINGS,
          "DROPPED_FRAMES", "PRESENT_MODE", "PRESENT_RUNTIME", "APPLICATION")
# PM_PRESENT_MODE and PM_GRAPHICS_RUNTIME, Intel PresentMon v2.5.1 PresentMonAPI.h.
MODES = {0: "Unknown", 1: "Hardware: Legacy Flip", 2: "Hardware: Legacy Copy to front buffer",
         3: "Hardware: Independent Flip", 4: "Composed: Flip", 5: "Composed: Copy with GPU GDI",
         6: "Composed: Copy with CPU GDI", 8: "Hardware Composed: Independent Flip"}
RUNTIMES = {0: "Unknown", 1: "DXGI", 2: "D3D9"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def metric(row, name, where):
    try:
        value = float(row[name])
    except (TypeError, ValueError):
        raise ValueError(f"{where}: invalid {name}={row[name]!r}") from None
    if math.isnan(value):  # The service writes NaN for unavailable timing observations.
        return None
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{where}: invalid {name}={value}")
    return value


def distribution(values):
    return dict(n=len(values), p50=nearest_rank(values, .50), p95=nearest_rank(values, .95),
                p99=nearest_rank(values, .99), max=max(values))


def capture_manifest(meta):
    hz = meta.get("qpc_hz")
    if type(hz) is not int or hz <= 0:
        raise ValueError(f"invalid capture.json qpc_hz={hz!r}")
    versioned = "capture_version" in meta
    if versioned and (type(meta["capture_version"]) is not int or meta["capture_version"] != CAPTURE_VERSION):
        raise ValueError(f"unsupported capture_version={meta['capture_version']!r}")
    records = meta.get("runs")
    if not versioned and "runs" not in meta and meta.get("middleware_file_version") and not (
            {"middleware", "pipe", "build", "build_type", "scope"} & meta.keys()):
        return None  # The original service probe exported no lifecycle manifest.
    if not isinstance(records, list) or len(records) != 3:
        raise ValueError("capture.json runs must contain the three launch records in order")

    manifest = {}
    pids = set()
    previous_read = 0
    for index, run in enumerate(records, 1):
        folder = f"{index}-seedgame"
        if not isinstance(run, dict):
            raise ValueError(f"capture.json runs: invalid record for {folder}")
        required = ["pid", "events", "tracking_ready_qpc", "exit_observed_qpc", "last_read_qpc"]
        if versioned or "prelaunch_qpc" in run:
            required.append("prelaunch_qpc")
        for name in required:
            if type(run.get(name)) is not int or run[name] <= 0:
                raise ValueError(f"{folder}: invalid capture.json {name}={run.get(name)!r}")
        ready, exit_seen, last_read = (run[k] for k in ("tracking_ready_qpc", "exit_observed_qpc", "last_read_qpc"))
        start = run.get("prelaunch_qpc", ready)
        if not previous_read <= start <= ready <= exit_seen <= last_read:
            raise ValueError(f"{folder}: out-of-order capture.json lifecycle QPC bounds")
        if last_read - exit_seen < DRAIN_SECONDS * hz:
            raise ValueError(f"{folder}: last_read_qpc precedes the end of the post-exit drain")
        if run["pid"] in pids:
            raise ValueError(f"{folder}: duplicate PID {run['pid']} in capture.json runs")
        pids.add(run["pid"])
        manifest[folder] = run
        previous_read = last_read
    return manifest


def read_events(path, pid, hz, manifest):
    if type(pid) is not int or pid <= 0:
        raise ValueError(f"invalid PID {pid!r}")
    run = None
    if manifest is not None:
        run = manifest.get(path.parent.name)
        if run is None or run["pid"] != pid:
            raise ValueError(f"{path}: PID {pid} does not match its capture.json runs entry")
    tick_ms = 1000 / hz
    ticks, latencies, intervals = [], [], []
    modes, displayed_modes, missing = Counter(), Counter(), Counter()
    chain = previous = first_between = None
    max_qpc_error = max_duration_error = 0.
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames or []
        if len(header) != len(set(header)):
            raise ValueError(f"{path}: duplicate CSV column")
        absent = set(FIELDS) - set(header)
        if absent:
            raise ValueError(f"{path}: missing columns {sorted(absent)}")
        for row in reader:
            where = f"{path}:{reader.line_num}"
            if row["PROCESS_ID"] != str(pid) or PureWindowsPath(row["APPLICATION"] or "").name.casefold() != APP.casefold():
                raise ValueError(f"{where}: expected PID {pid} {APP}, found {row['PROCESS_ID']} {row['APPLICATION']}")
            try:
                qpc = int(row["PRESENT_START_QPC"])
                address = int(row["SWAP_CHAIN_ADDRESS"], 0)
                runtime = int(row["PRESENT_RUNTIME"])
                mode_id = int(row["PRESENT_MODE"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"{where}: invalid event identity: {error}") from None
            if qpc <= 0 or (ticks and qpc <= ticks[-1]):
                raise ValueError(f"{where}: invalid or non-increasing PRESENT_START_QPC={qpc}")
            if run is not None:
                if "prelaunch_qpc" in run and qpc < run["prelaunch_qpc"]:
                    raise ValueError(f"{where}: submission {qpc} precedes prelaunch_qpc")
                if qpc > run["exit_observed_qpc"]:
                    raise ValueError(f"{where}: submission {qpc} follows exit_observed_qpc")
            if address < 0 or runtime not in RUNTIMES or (address == 0 and runtime != 0):
                raise ValueError(f"{where}: invalid or unidentified chain {(address, runtime)}")
            if chain is not None and (address, runtime) != chain:
                raise ValueError(f"{where}: mixed swap chain addresses/runtimes {chain}, {(address, runtime)}")
            chain = (address, runtime)
            ticks.append(qpc)
            dropped = row["DROPPED_FRAMES"]
            if dropped not in ("0", "1") or mode_id not in MODES or (mode_id == 0 and dropped == "0"):
                raise ValueError(f"{where}: invalid DROPPED_FRAMES={dropped!r} or PRESENT_MODE={mode_id}")
            mode = MODES[mode_id]
            modes[mode] += 1
            between, latency, duration = [metric(row, name, where) for name in TIMINGS]
            for name, value in zip(TIMINGS, (between, latency, duration)):
                if value is None:
                    missing[name] += 1
            if dropped == "1":
                if any(value is not None for value in (between, latency, duration)):
                    raise ValueError(f"{where}: display timing on a dropped frame")
                continue
            if latency is None:
                raise ValueError(f"{where}: missing UNTIL_DISPLAYED on displayed frame")
            # Compare relative times, keeping absolute QPC integer even above 2**53.
            if run is not None and latency > (run["last_read_qpc"] - qpc) * tick_ms + 1e-9:
                raise ValueError(f"{where}: displayed endpoint follows last_read_qpc")
            if previous is None:
                first_between = between
            else:
                prev_qpc, prev_latency, prev_duration = previous
                if between is None or between <= 0 or prev_duration is None or prev_duration <= 0:
                    raise ValueError(f"{where}: missing or zero paired BETWEEN_DISPLAY_CHANGE / previous DISPLAYED_TIME")
                # Subtract integer ticks before conversion. The absolute QPC may exceed double precision.
                elapsed = (qpc - prev_qpc) * tick_ms + (latency - prev_latency)
                qpc_error, duration_error = abs(elapsed - between), abs(prev_duration - between)
                if elapsed <= 0 or max(qpc_error, duration_error) > tick_ms + 1e-9:
                    raise ValueError(f"{where}: BETWEEN_DISPLAY_CHANGE={between}, display endpoint delta={elapsed}, "
                                     f"previous DISPLAYED_TIME={prev_duration} ms")
                max_qpc_error = max(max_qpc_error, qpc_error)
                max_duration_error = max(max_duration_error, duration_error)
                intervals.append(between)
            displayed_modes[mode] += 1
            latencies.append(latency)
            previous = (qpc, latency, duration)

    presents, displayed = len(ticks), len(latencies)
    if run is not None and presents != run["events"]:
        raise ValueError(f"{path}: {presents} rows vs {run['events']} events in capture.json")
    if abs(presents - TOTAL) > EDGE_BUDGET:
        raise ValueError(f"{path}: {presents} events for {TOTAL} cycles, edge budget {EDGE_BUDGET}")
    if len(intervals) < 2:
        raise ValueError(f"{path}: {displayed} displayed frames, {len(intervals)} paired display intervals")
    address, runtime = chain
    dropped = presents - displayed
    result = dict(pid=pid, application=APP, swap_chain_address=address, present_runtime=runtime,
                  runtime_name=RUNTIMES[runtime], chain_scope="pid_only" if address == 0 else "swap_chain",
                  swap_chain_identifiable=bool(address), presents=presents, displayed=displayed, dropped=dropped,
                  drop_fraction=dropped / presents, present_modes=dict(modes), displayed_modes=dict(displayed_modes),
                  missing_rows={field: missing[field] for field in TIMINGS},
                  display_latency_ms=distribution(latencies), display_interval_ms=distribution(intervals),
                  unpaired_edges_ms=dict(first_between_display_change=first_between, last_displayed_time=previous[2]),
                  pair_check=dict(n=len(intervals), tolerance_ms=tick_ms + 1e-9, max_qpc_error_ms=max_qpc_error,
                                  max_previous_displayed_time_error_ms=max_duration_error),
                  coverage=dict(expected_cycles=TOTAL, max_count_difference=EDGE_BUDGET, event_minus_cycles=presents-TOTAL,
                                first_present_qpc=ticks[0], last_present_qpc=ticks[-1],
                                event_span_ms=(ticks[-1] - ticks[0]) * tick_ms))
    scope = "no_run_manifest"
    if run is not None:
        scope = "prelaunch_to_last_read" if "prelaunch_qpc" in run else "exit_and_last_read"
    result["coverage"]["lifecycle_scope"] = scope
    return result, ticks


def analyze(path, pid):
    """Return a JSON-safe report for one frame-events.csv using its parent run set's capture.json."""
    path = Path(path)
    meta = read_json(path.parent.parent / "capture.json")
    manifest = capture_manifest(meta)
    result, _ = read_events(path, pid, meta["qpc_hz"], manifest)
    return result


def compare_spans(coverage, ticks, perf, hz):
    # Compare elapsed times only. QPC and the engine diagnostic clock have different epochs.
    diag = [r["t"] for r in perf]
    diag_span = diag[-1] - diag[0]
    event_span = coverage["event_span_ms"]
    if len(diag) >= len(ticks):
        longer, length, scale, other_span = diag, len(ticks), 1, event_span
    else:
        longer, length, scale, other_span = ticks, len(diag), 1000 / hz, diag_span
    # Only boundary exclusions are candidates. This is a coverage check, not a frame-ID join.
    residual = min(abs((longer[i + length - 1] - longer[i]) * scale - other_span)
                   for i in range(len(longer) - length + 1))
    # Diagnostics are stamped in whole ms at a different point of the render cycle.
    slack = 1 + 1000 / min(perf[0]["target_fps"], perf[-1]["target_fps"])
    if residual > slack:
        raise ValueError(f"event span {event_span:.4f} vs diagnostic span {diag_span} ms; "
                         f"closest boundary-trimmed difference {residual:.4f} exceeds {slack:.4f} ms")
    coverage.update(diagnostic_span_ms=diag_span, event_minus_diagnostic_ms=event_span-diag_span,
                    closest_trimmed_span_difference_ms=residual, allowed_trimmed_span_difference_ms=slack)


def summarize_runs(runs):
    meta = read_json(runs / "capture.json")
    manifest = capture_manifest(meta)
    if meta.get("trace") is not False or meta.get("probe") is not False:
        raise ValueError("capture.json must identify a trace/probe-off package")
    package = meta.get("package")
    if not isinstance(package, str) or not package:
        raise ValueError("missing capture.json package")
    build = release_build(ROOT / package)
    results, seen = [], set()
    for index in range(1, 4):
        folder = runs / f"{index}-seedgame"
        pid = int((folder / "pid.txt").read_text(encoding="utf-8-sig").strip())
        if pid in seen:
            raise ValueError(f"{folder}: duplicate PID {pid}")
        seen.add(pid)
        session = read_json(folder / "debug/session.json")
        if session.get("pid") != pid:
            raise ValueError(f"{folder}: pid.txt {pid} disagrees with session PID {session.get('pid')}")
        phases, perf = validate(folder)
        stderr = (folder / "stderr.log").read_bytes()
        if (folder / "trace.csv").exists() or any(tag in stderr for tag in (b"[devtools][trace]", b"[devtools][probe]")):
            raise ValueError(f"{folder}: trace/probe output in uninstrumented run")
        result, ticks = read_events(folder / "frame-events.csv", pid, meta["qpc_hz"], manifest)
        compare_spans(result["coverage"], ticks, perf, meta["qpc_hz"])
        result.update(run=folder.name, validated_cycles=len(phases))
        results.append(result)
    return dict(capture=meta, verified_release_build=str(build), runs=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, required=True, help="directory with capture.json and 1/2/3-seedgame")
    args = parser.parse_args()
    try:
        summary = summarize_runs(args.runs)
        output = args.runs / "summary.json"
        output.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        print(output)
    except (OSError, ValueError, csv.Error) as error:
        sys.exit(f"SeedGame display: {error}")
