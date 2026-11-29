"""Summarize one validated SeedGame run by action, including asynchronous GPU timing."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import re

from render_trace import summarize as render_samples
from run_phase2_draw import expect, nearest_rank
from run_seedgame_render import compare_round, validate
from seedgame_geometry import validate_geometry


# SeedGame stays awake through both pauses. frame_begin precedes the new logical label.
STAGES = ("frame_begin", "rate_control", "event_consume", "input_sample", "ext_logic",
          "main_logic", "render_begin", "scene_render", "ext_render_end", "snapshot",
          "state_apply", "present")
STEADY = ("menu", "play", "pause", "replay", "replay_pause")


def stage_durations(events, samples):
    cycles = []
    has_blend_markers = False
    has_sort_boundaries = False
    for event in events:
        kind, stage, tag = event["kind"], event["stage"], int(event["a"])
        if (kind, stage) == ("enter", "frame_begin"):
            cycles.append([])
        if kind in ("enter", "exit") or (kind == "event" and tag in (4000, 4001)):
            if not cycles:
                raise ValueError("stage or render sample outside CPU cycle")
            cycles[-1].append(event)
        elif kind == "mark" and (4061 <= tag <= 4068 or tag == 0xE0F0):
            if not cycles:
                raise ValueError("blend query outside CPU cycle")
            if tag != 0xE0F0:
                has_blend_markers = True
            if tag in (4067, 4068):
                has_sort_boundaries = True
            cycles[-1].append(event)
    expect(len(cycles), len(samples), "SeedGame CPU cycle count")
    result = []
    previous_logic_frame = 0
    for cycle, sample in zip(cycles, samples):
        identity = [int(r["b"]) for r in cycle if r["kind"] == "event"]
        expect(identity, [sample["cpu_frame"]] * 2, "render sample in owning CPU cycle")
        spans = [r for r in cycle if r["kind"] in ("enter", "exit")]
        expect(len(spans), 2 * len(STAGES), "complete active CPU stage spans")
        edges = iter(spans)
        times = {}
        for stage in STAGES:
            start, end = next(edges), next(edges)
            expect((start["stage"], start["kind"], end["stage"], end["kind"]),
                   (stage, "enter", stage, "exit"), "CPU stage boundaries")
            label = previous_logic_frame if stage == "frame_begin" else sample["logical_frame"]
            expect((int(start["frame"]), int(end["frame"])), (label, label), "CPU stage logical frame")
            times[stage + "_us"] = (int(end["t_ns"]) - int(start["t_ns"])) / 1000
        ends = {r["stage"]: r for r in spans if r["kind"] == "exit"}
        starts = {r["stage"]: r for r in spans if r["kind"] == "enter"}
        times["post_render_hooks_us"] = (int(ends["present"]["t_ns"]) -
                                         int(ends["ext_render_end"]["t_ns"])) / 1000
        if has_blend_markers:
            all_marks = [r for r in cycle if r["kind"] == "mark"]
            flush = [r for r in all_marks if int(r["a"]) == 0xE0F0]
            expect(len(flush), 1, "one end_frame flush boundary")
            marks = [r for r in all_marks if 4061 <= int(r["a"]) <= 4066]
            labels = [int(r["a"]) for r in marks]
            position = {id(r): i for i, r in enumerate(cycle)}
            for mark in all_marks:
                expect((mark["domain"], int(mark["frame"])), ("core", sample["logical_frame"]), "mark owner")
            expect(flush[0]["stage"], "-", "flush boundary stage")
            boundaries = [r for r in all_marks if int(r["a"]) in (4067, 4068)]
            if has_sort_boundaries or labels == [4065, 4066]:
                expect([int(r["a"]) for r in boundaries], [4067, 4068], "sort/emit boundaries")
                sorted_at, emit_at = (position[id(r)] for r in boundaries)
                if (any(r["stage"] != "-" for r in boundaries) or not
                        position[id(flush[0])] < sorted_at < emit_at < position[id(starts["snapshot"])]):
                    raise ValueError("incorrect sort/emit boundary order")
            if labels == [4061, 4062]:
                region = "present"
                stage = "present"
                left, right = starts[stage], ends[stage]
            elif labels == [4063, 4064]:
                region = "before_flush"
                stage = "-"
                left, right = ends["ext_render_end"], flush[0]
            elif labels == [4065, 4066]:
                region = "after_sort"
                stage = "-"
                left, right = boundaries
            else:
                raise ValueError("expected one complete blend query per CPU cycle")
            expect([r["stage"] for r in marks], [stage, stage], "blend query stage")
            if not (position[id(left)] < position[id(marks[0])] < position[id(marks[1])] < position[id(right)]
                    and position[id(ends["ext_render_end"])] < position[id(flush[0])] < position[id(starts["snapshot"])]):
                raise ValueError(f"blend query marks outside {region} span")
            begin, finish = (int(r["t_ns"]) for r in marks)
            times["blend_query_us"] = (finish - begin) / 1000
            times["blend_query_location"] = region
        result.append(times)
        previous_logic_frame = sample["logical_frame"]
    return result


def read_trace(folder, phases, perf):
    with (folder / "trace.csv").open(encoding="utf-8-sig", newline="") as stream:
        events = list(csv.DictReader(stream))
    receipt = re.findall(r"\[devtools\]\[trace\] 已写 .*?（(\d+) 条，环满丢弃 (\d+) 条）",
                         (folder / "stderr.log").read_text(encoding="utf-8", errors="replace"))
    expect(receipt, [(str(len(events)), "0")], "complete developer trace dump")
    samples = render_samples(events)
    expect(len(samples), len(phases), "all SeedGame render samples")
    times = stage_durations(events, samples)
    for row, diag, sample, durations in zip(phases, perf, samples, times):
        expect((sample["cpu_frame"], sample["logical_frame"], sample["batches"]),
               (int(row["cpu_frame"]), int(row["frame"]), diag["draw_calls"]), "render source/diagnostic join")
        row.update(durations, **sample)
    return samples


def profile(folder, require_trace=False, geometry_reference=None):
    phases, perf = validate(folder)
    geometry = None
    expected = None
    if geometry_reference is not None:
        ref_phases, ref_perf = validate(geometry_reference)
        compare_round((ref_phases, ref_perf), (phases, perf))
        expected = read_trace(geometry_reference, ref_phases, ref_perf)
        geometry = validate_geometry(folder, expected)
    traced = (folder / "trace.csv").is_file()
    if not traced and (require_trace or "[devtools][trace]" in (folder / "stderr.log").read_text(
            encoding="utf-8", errors="replace")):
        raise ValueError("trace output is missing")
    if traced:
        samples = read_trace(folder, phases, perf)
        if expected is not None:
            for sample, ref in zip(samples, expected):
                for field in ("items", "batches", "upload_bytes", "selected_commits", "empty_commits", "mask_passes"):
                    expect(sample[field], ref[field], f"CPU cycle {sample['cpu_frame']} traced {field}")
    groups = defaultdict(list)
    resumed = set()
    for row, diag in zip(phases, perf):
        row.update(frame_ms=diag["frame_ms"], draw_calls=diag["draw_calls"], bullets=int(row["bullets"]))
        if "blend_query_us" in row:
            row["blend_query_swap_us"] = row["blend_query_us"] + row["swap_cpu_us"]
        action = row["action"]
        if action == "resume_pause":
            resumed.add("play")
        elif action == "resume_replay_pause":
            resumed.add("replay")
        groups[action if action in STEADY else "transition"].append(row)
        if action in ("play", "replay"):
            groups[action + ("_after_resume" if action in resumed else "_before_pause")].append(row)
            # The fixture records bullet count at Ext entry, before the game update.
            groups[action + ("_entry_bullets_lt20" if row["bullets"] < 20 else
                             "_entry_bullets_20to39" if row["bullets"] < 40 else "_entry_bullets_ge40")].append(row)
    result = {}
    for action, rows in groups.items():
        metrics = ["frame_ms", "draw_calls", "bullets"]
        entry = {"cycles": len(rows)}
        if traced:
            metrics.extend(("items", "frame_begin_us", "render_begin_us", "scene_render_us", "ext_logic_us",
                            "main_logic_us", "post_render_hooks_us", "sort_check_us",
                            "sort_us", "batch_us", "submit_us", "present_blit_us", "swap_cpu_us", "gpu_ns"))
            if "blend_query_us" in rows[0]:
                metrics.extend(("blend_query_us", "blend_query_swap_us"))
                entry["blend_query_locations"] = sorted({r["blend_query_location"] for r in rows})
            statuses = defaultdict(int)
            for row in rows:
                statuses[row["gpu_status"]] += 1
            entry["gpu_status"] = dict(statuses)
        for key in metrics:
            values = [r[key] for r in rows if r[key] is not None]
            entry[key] = ([nearest_rank(values, .50), nearest_rank(values, .95)] if values else None)
        result[action] = entry
    if geometry is not None:
        result["geometry_coverage"] = geometry
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__ + " Metric pairs are P50/P95.")
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--require-trace", action="store_true", help="require all CPU stage and GPU source records")
    parser.add_argument("--geometry-reference", type=Path, help="check complete geometry windows against a traced run")
    args = parser.parse_args()
    print(json.dumps(profile(args.run, args.require_trace, args.geometry_reference), indent=2))
