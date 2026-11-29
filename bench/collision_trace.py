"""Decode serial collision TRACE CSV with summarize(csv.DictReader(stream)) or the CLI.

One dict per main_logic stage, keyed by the render trace's process-wide cpu_frame.
The first CPU id may be any positive id; subsequent ids must be consecutive.
logical_frame can repeat or restart. path is empty/check_one/pair/pause_drop.
request_count is the incoming queue length. requests lists executed queries in order.
unique_candidates counts all distinct broadphase pairs before group filtering.
request_scans sums entries visited by queries. A lone pair can visit only its
matching group pairs; pair requests sharing the full cache each visit all pairs.
query_ns includes filtering, overlap tests and result collection. callback_ns covers
call_collision, including Lua result-table setup. candidate_ns is paid once per grid.
Skipped spans are None. Empty Main settles zero requests. Pause has dropped_requests and
drop_ns, with None for settlement metrics. Complete unmarked legacy stages yield [];
unmatched main_logic boundaries or incomplete collision samples raise ValueError.
validate_settlement_time(sample, public_ms) checks the same cycle's Lua stats().ms.
All spans subtract two CSV t_ns values on the trace's steady_clock. They include
elapsed time and probe overhead.
--format cycles-csv and --format requests-csv print joinable tables; None is blank.
"""

import argparse
import csv
import json
import math
import re
import sys
from collections import deque


CYCLE, MAIN, PAUSE, FINISH = range(5000, 5004)
REBUILD_BEGIN, REBUILD_END, GRID_ENTRIES = range(5010, 5013)
CANDIDATE_BEGIN, CANDIDATE_END = 5020, 5021
PAIR, ONE, QUERY_END = range(5030, 5033)
CALLBACK_BEGIN, CALLBACK_END = 5040, 5041
WIDE_COUNTS = {MAIN, PAUSE, REBUILD_END, GRID_ENTRIES, CANDIDATE_END, QUERY_END, CALLBACK_BEGIN}
CYCLE_COLUMNS = ("cpu_frame", "logical_frame", "path", "request_count", "dropped_requests",
                 "items", "grid_entries", "unique_candidates", "request_scans", "hits",
                 "settle_ns", "drop_ns", "rebuild_ns", "candidate_ns")
REQUEST_COLUMNS = ("cpu_frame", "logical_frame", "request_index", "kind", "group_a", "group_b",
                   "scans", "hits", "query_ns", "callback_ns")


def _decode(events, logical_frame):
    def take(*tags):
        if not events or events[0][0] not in tags:
            got = events[0][0] if events else "end of stage"
            raise ValueError(f"collision frame {logical_frame}: expected {tags}, got {got}")
        return events.popleft()

    _, cpu, _ = take(CYCLE)
    mode, count, begin = take(MAIN, PAUSE)
    paused = mode == PAUSE
    sample = dict(cpu_frame=cpu, logical_frame=logical_frame, path="pause_drop" if paused else "empty",
                  request_count=count, dropped_requests=count if paused else 0, requests=[],
                  settle_ns=None, drop_ns=None, rebuild_ns=None, candidate_ns=None,
                  items=None, grid_entries=None, unique_candidates=None, request_scans=None, hits=None)
    if not paused:
        sample.update(items=0, grid_entries=0, unique_candidates=0, request_scans=0, hits=0)
    if not paused and count:
        _, grid, start = take(REBUILD_BEGIN)
        _, items, end = take(REBUILD_END)
        _, entries, _ = take(GRID_ENTRIES)
        if grid not in (0, 1) or (not grid and entries):
            raise ValueError(f"collision cycle {cpu}: inconsistent grid rebuild")
        sample.update(path="pair" if grid else "check_one", items=items, grid_entries=entries,
                      rebuild_ns=end - start)
        for _ in range(count):
            building = bool(events and events[0][0] == CANDIDATE_BEGIN)
            if building:
                if not grid or sample["candidate_ns"] is not None:
                    raise ValueError(f"collision cycle {cpu}: unexpected candidate generation")
                _, _, start = take(CANDIDATE_BEGIN)
                _, pairs, end = take(CANDIDATE_END)
                # A represented item needs at least one grid entry, even if it spans several cells.
                max_pairs = math.comb(min(items, entries), 2)
                if pairs > max_pairs:
                    raise ValueError(f"collision cycle {cpu}: {pairs} unique candidates exceed {max_pairs} "
                                     f"for {items} items and {entries} grid entries")
                sample.update(candidate_ns=end - start, unique_candidates=pairs)
            kind, groups, start = take(PAIR, ONE)
            _, scans, end = take(QUERY_END)
            _, hits, call = take(CALLBACK_BEGIN)
            _, _, returned = take(CALLBACK_END)
            if kind == PAIR:
                unique = sample["unique_candidates"]
                if (sample["candidate_ns"] is None or groups > 0xffff or scans > unique
                        or (count > 1 and scans != unique)):
                    raise ValueError(f"collision cycle {cpu}: pair query disagrees with candidate cache")
            elif building or groups > 0xff or scans not in (0, items):
                raise ValueError(f"collision cycle {cpu}: inconsistent check_one query")
            if hits > scans:
                raise ValueError(f"collision cycle {cpu}: hits exceed scans")
            sample["requests"].append(dict(kind="pair" if kind == PAIR else "check_one",
                                           group_a=groups >> 8 if kind == PAIR else None,
                                           group_b=groups & 0xff, scans=scans, hits=hits,
                                           query_ns=end - start, callback_ns=returned - call))
            sample["request_scans"] += scans
            sample["hits"] += hits
        if grid and sample["candidate_ns"] is None:
            raise ValueError(f"collision cycle {cpu}: grid rebuilt without a pair query")
    _, _, end = take(FINISH)
    if events:
        raise ValueError(f"collision cycle {cpu}: trailing collision events")
    sample["drop_ns" if paused else "settle_ns"] = end - begin
    return sample


def summarize(rows):
    samples = []
    logical_frame = None
    events = deque()
    high = None
    unmarked_stage = False
    last_time = -1
    for row in rows:
        time = int(row["t_ns"])
        if time < last_time:
            raise ValueError("trace timestamps are not ordered")
        last_time = time
        stage, kind, domain = row["stage"], row["kind"], row["domain"]
        tag = int(row["a"])
        if high and (stage, kind, domain, tag) != ("main_logic", "event", "collide", high[0]):
            raise ValueError("missing adjacent low word for collision count")
        if logical_frame is not None and stage != "main_logic" and kind in ("enter", "exit"):
            raise ValueError(f"unclosed main_logic before {stage} {kind}")
        if stage == "main_logic" and kind == "enter":
            if logical_frame is not None:
                raise ValueError("overlapping main_logic stages")
            logical_frame = int(row["frame"])
        elif stage == "main_logic" and kind == "exit":
            if int(row["frame"]) != logical_frame:
                raise ValueError("unmatched main_logic exit")
            if events:
                sample = _decode(events, logical_frame)
                cpu = sample["cpu_frame"]
                if cpu == 0:
                    raise ValueError("collision CPU cycle id must be positive")
                if samples and cpu != samples[-1]["cpu_frame"] + 1:
                    raise ValueError(f"nonconsecutive collision CPU cycles: {samples[-1]['cpu_frame']} -> {cpu}")
                samples.append(sample)
            else:
                unmarked_stage = True
            logical_frame = None
        elif domain == "collide" and 5000 <= tag < 5200:
            if (stage, kind, int(row["frame"])) != ("main_logic", "event", logical_frame):
                raise ValueError("collision event outside its main_logic stage")
            value = int(row["b"])
            if not 0 <= value < 2**32:
                raise ValueError("invalid collision payload")
            if tag - 100 in WIDE_COUNTS:
                if not value:
                    raise ValueError("empty high word for collision count")
                high = (tag - 100, value)
            else:
                if high:
                    value |= high[1] << 32
                    high = None
                events.append((tag, value, time))
    if logical_frame is not None or high or (samples and unmarked_stage):
        raise ValueError("incomplete collision trace")
    return samples


def validate_settlement_time(sample, public_ms):
    """Validate one summarize() sample against its independently observed Lua time.

    Accept numeric milliseconds or the CSV ms field. Empty Main requires exactly
    zero. Pause requires None or an empty CSV field. Return None on success and
    raise ValueError on a mismatch. The caller joins by the settled cpu_frame.
    """
    cpu = sample["cpu_frame"]
    missing = public_ms is None or public_ms == ""
    if sample["path"] == "pause_drop":
        if not missing:
            raise ValueError(f"collision cycle {cpu}: Pause has public settlement {public_ms!r} ms")
        return
    if missing:
        raise ValueError(f"collision cycle {cpu}: missing public settlement time")
    public_ns = float(public_ms) * 1_000_000
    if not math.isfinite(public_ns) or public_ns < 0:
        raise ValueError(f"collision cycle {cpu}: invalid public settlement {public_ms!r} ms")
    if sample["path"] == "empty":
        if public_ns != 0:
            raise ValueError(f"collision cycle {cpu}: empty Main has public settlement {public_ms!r} ms")
        return

    inner_ns = sample["rebuild_ns"] + (sample["candidate_ns"] or 0)
    inner_ns += sum(r["query_ns"] + r["callback_ns"] for r in sample["requests"])
    outer_ns = sample["settle_ns"]
    # Half the last %.9f millisecond digit, plus binary rounding in converting to ns.
    tolerance_ns = 0.0005 + 2 * math.ulp(public_ns)
    if inner_ns - public_ns > tolerance_ns or public_ns - outer_ns > tolerance_ns:
        raise ValueError(f"collision cycle {cpu}: public settlement {public_ms!r} ms "
                         f"outside [{inner_ns}, {outer_ns}] ns")


def runtime_trace(output, require_trace, total):
    """Check the process's saved stderr and trace.csv. Return all cycles, or [] for plain Release."""
    path = output / "trace.csv"
    stderr = (output / "stderr.log").read_text(encoding="utf-8-sig", errors="replace")
    if "[devtools][probe]" in stderr:
        raise ValueError(f"{output}: probe output in stderr.log")
    if not require_trace:
        if path.exists() or "[devtools][trace]" in stderr:
            raise ValueError(f"{output}: trace output in ordinary Release run")
        return []
    if not path.is_file():
        raise ValueError(f"{output}: missing required trace.csv")
    receipt = re.findall(r"^\[devtools\]\[trace\] 已写 (?:.*[/\\])?trace\.csv（(\d+) 条，环满丢弃 (\d+) 条）$",
                         stderr, flags=re.MULTILINE)
    if len(receipt) != 1:
        raise ValueError(f"{output}: expected one trace dump receipt in stderr.log, got {len(receipt)}")
    records, dropped = map(int, receipt[0])
    if dropped:
        raise ValueError(f"{output}: {dropped} dropped trace records")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        trace = summarize(reader)
        if reader.line_num - 1 != records:
            raise ValueError(f"{output}: {reader.line_num - 1} trace records, stderr.log reports {records}")
    if len(trace) != total:
        raise ValueError(f"{output}: expected {total} complete phase 5 collision trace cycles, got {len(trace)}")
    return trace


def write_csv(samples, table, stream):
    """Write one cycle or executed request per row. Request indices start at zero."""
    if table == "cycles-csv":
        writer = csv.DictWriter(stream, CYCLE_COLUMNS, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(samples)
    elif table == "requests-csv":
        writer = csv.DictWriter(stream, REQUEST_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for sample in samples:
            for index, request in enumerate(sample["requests"]):
                writer.writerow(dict(cpu_frame=sample["cpu_frame"], logical_frame=sample["logical_frame"],
                                     request_index=index, **request))
    else:
        raise ValueError(f"unknown collision table {table}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace")
    parser.add_argument("--format", choices=("json", "cycles-csv", "requests-csv"), default="json")
    args = parser.parse_args()
    with open(args.trace, encoding="utf-8-sig", newline="") as stream:
        samples = summarize(csv.DictReader(stream))
    if args.format == "json":
        print(json.dumps(samples, indent=2))
    else:
        write_csv(samples, args.format, sys.stdout)


if __name__ == "__main__":
    main()
