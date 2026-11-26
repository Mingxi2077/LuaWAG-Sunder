"""Summarize one complete reload attempt from a developer trace."""

import argparse
import csv
import json
from pathlib import Path


def summarize(rows):
    rows = list(rows)
    times = [int(row["t_ns"]) for row in rows]
    if times != sorted(times):
        raise ValueError("trace timestamps are not ordered")
    markers = {}
    events = []
    for index, row in enumerate(rows):
        tag = int(row["a"])
        if tag in (*range(3000, 3009), *range(3010, 3017), 3020, 3021, 3022):
            expected = ("event", "resource") if tag in (3003, 3007, 3008, 3020, 3021, 3022) else ("mark", "core")
            if (row["kind"], row["domain"]) != expected:
                raise ValueError(f"incorrect kind/domain for tag {tag}")
            markers.setdefault(tag, []).append(index)
            events.append((index, tag))

    def single(tag, optional=False):
        matches = markers.get(tag, [])
        if optional and not matches:
            return None
        if len(matches) != 1:
            raise ValueError(f"expected one tag {tag}, got {len(matches)}")
        return matches[0]

    start, end = single(3000), single(3006)
    scan = single(3001, optional=True)
    if not start < end or (scan is not None and not start < scan < end):
        raise ValueError("incorrect preflight ordering")
    low, high = single(3007), single(3008)
    if not end < low < high:
        raise ValueError("incorrect candidate payload ordering")

    def span(begin, finish, name):
        edges = [(i, tag) for i, tag in events if tag in (begin, finish)]
        if len(edges) % 2:
            raise ValueError(f"incomplete {name} span")
        elapsed = 0
        for (i, a), (j, b) in zip(edges[::2], edges[1::2]):
            if (a, b) != (begin, finish) or scan is None or not scan < i < j < end:
                raise ValueError(f"incorrect {name} span ordering")
            elapsed += times[j] - times[i]
        return elapsed if edges else None

    result = {
        "scan_ns": None if scan is None else times[scan] - times[start],
        "preflight_ns": times[end] - times[start],
        "read_ns": span(3002, 3003, "read"),
        "compile_ns": span(3004, 3005, "compile"),
        "file_reads": len(markers.get(3003, [])),
        "files_compiled": len(markers.get(3005, [])),
        "raw_source_bytes": sum(int(rows[i]["b"]) for i in markers.get(3003, [])),
        "candidate_source_peak_bytes": int(rows[low]["b"]) | (int(rows[high]["b"]) << 32),
    }
    commit = [single(tag, optional=True) for tag in range(3010, 3017)]
    present = [i for i in commit if i is not None]
    if present and (present != sorted(present) or present[0] <= high):
        raise ValueError("incorrect commit ordering")
    if commit != present + [None] * (len(commit) - len(present)):
        raise ValueError("incomplete commit span")
    begin, close_begin, close_end, clear_end, assemble_begin, assemble_end, success = commit
    if begin is not None:
        io_events = [tag for _, tag in events if 3002 <= tag <= 3005]
        if not io_events or io_events != [3002, 3003, 3004, 3005] * result["files_compiled"]:
            raise ValueError("incomplete read/compile sequence for committed candidate")

    def delta(a, b):
        return None if a is None or b is None else times[b] - times[a]

    logic = render = None
    if success is not None:
        asleep = ["frame_begin", "main_logic"]
        active = [*asleep, "render_begin", "scene_render", "ext_render_end", "snapshot", "present"]
        orders = tuple([s for s in order for _ in range(2)] for order in (asleep, active))
        stages = [i for i in range(success + 1, len(rows)) if
                  rows[i]["kind"] in ("enter", "exit") and rows[i]["stage"] in active]
        if stages:
            starts = [j for j, i in enumerate(stages) if
                      (rows[i]["stage"], rows[i]["kind"]) == ("frame_begin", "enter")]
            if not starts or starts[0] != 0:
                raise ValueError("missing post-commit frame_begin")
            ends = [*starts[1:], len(stages)]
            for a, b in zip(starts, ends):
                round_rows = stages[a:b]
                round_stages = [rows[i]["stage"] for i in round_rows]
                kinds = [rows[i]["kind"] for i in round_rows]
                if round_stages not in orders or kinds != ["enter", "exit"] * (len(round_rows) // 2):
                    raise ValueError("incomplete or unordered logic/present round")
                # frame_begin is recorded before the pipeline updates the frame label.
                if len({rows[i]["frame"] for i in round_rows[2:]}) != 1:
                    raise ValueError("logic/present records refer to distinct frames")
                if logic is None:
                    logic = round_rows[3]
                if round_stages[-1] == "present" and render is None:
                    render = round_rows[-1]
    result.update(
        commit_ns=delta(begin, success),
        old_close_ns=delta(close_begin, close_end),
        clear_ns=delta(close_end, clear_end),
        assemble_ns=delta(assemble_begin, assemble_end),
        preflight_start_to_logic_ns=delta(start, logic),
        preflight_start_to_render_ns=delta(start, render),
        commit_to_logic_ns=delta(success, logic),
        commit_to_render_ns=delta(success, render),
    )
    for tag, name in ((3020, "source_decodes"), (3021, "source_uploads"), (3022, "snapshot_crop_blits")):
        result[name] = None if render is None else sum(
            int(rows[i]["b"]) for i in markers.get(tag, []) if assemble_begin <= i <= render)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    with parser.parse_args().trace.open(encoding="utf-8-sig", newline="") as stream:
        print(json.dumps(summarize(csv.DictReader(stream)), indent=2))


if __name__ == "__main__":
    main()
