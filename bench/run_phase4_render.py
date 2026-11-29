"""Validate developer render observations on real GL; these instrumented timings are not speedup claims."""

import argparse
import csv
from functools import cache
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from render_trace import summarize
from run_phase2_draw import expect, nearest_rank, stage_package


BENCH = Path(__file__).resolve().parent
CASES = {"empty": 0, "sorted": 65534, "reverse": 65534,
         "shuffled": 65534, "small-shuffled": 2048, "large-shuffled": 262136, "large-sorted": 262136,
         "texture-blocks": 4096, "texture-alternate": 4096,
         "blend-blocks": 4096, "blend-alternate": 4096, "light-bands": 0, "pause": 2049, "mixed-layer": 0}
# A diagnostic light shader measures pass boundaries, not a project's lighting quality/cost.
LIGHT_VS = """#version 330 core
layout(location=0) in vec2 corner;
layout(location=1) in vec2 center;
layout(location=2) in vec2 extent;
layout(location=3) in vec4 color;
layout(location=7) in float flags;
uniform vec4 u_light_space;
out vec2 world;
flat out vec3 tint;
flat out float selfOnly;
void main() {
    world=center+(corner-0.5)*extent;
    gl_Position=vec4((world-u_light_space.xy)/u_light_space.zw*2.0-1.0,0.0,1.0);
    tint=color.rgb; selfOnly=flags;
}
"""
LIGHT_FS = """#version 330 core
in vec2 world;
flat in vec3 tint;
flat in float selfOnly;
uniform sampler2D u_band_mask;
uniform vec4 u_band_space;
out vec4 frag;
void main() {
    float coverage=selfOnly>0.0 ? texture(u_band_mask,(world-u_band_space.xy)/u_band_space.zw).r : 1.0;
    frag=vec4(tint*coverage,1.0);
}
"""


def bmp(red, green, blue):
    pixels = bytes((blue, green, red)) * 2 + bytes(2)
    return (struct.pack("<2sIHHI", b"BM", 70, 0, 0, 54)
            + struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 16, 0, 0, 0, 0) + pixels * 2)


@cache
def expected_z_order(case):
    count = CASES[case]
    order = range(count)
    if "shuffled" in case:
        order = list(order)
        seed = 1234567
        for size in range(count, 1, -1):
            seed = (1664525 * seed + 1013904223) % 2**32
            index = seed % size
            order[size-1], order[index] = order[index], order[size-1]
    elif case == "reverse":
        order = reversed(order)
    signature = 0
    for z in order:
        signature = (signature * 257 + z + 1) % 2**32
    return signature


def check_spawn_order(output, case, historical):
    if case == "mixed-layer":
        return "not-applicable"  # Script quads only, no container spawns.
    path = output / "render-input.csv"
    if not path.is_file():
        if historical:
            return "unrecorded"
        raise ValueError("missing render-input.csv with the actual spawn order")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        expected = [dict(case=case, count=str(CASES[case]), z_order=str(expected_z_order(case)))]
        expect(list(csv.DictReader(stream)), expected, "fixture spawn order")
    return "verified"


def check_light_targets(events, cycle):
    label = f"cycle {cycle} light targets"
    if not events:
        raise ValueError(f"{label}: no target events")
    scene = events[0][2]
    passes = list(dict.fromkeys(target for stage, tag, target in events
                                if stage == "scene_render" and tag == 4031))
    if len(passes) != 3 or len({0, scene, *passes}) != 5:
        raise ValueError(f"{label}: expected distinct scene, occluder, light and band targets")
    occluder, light, band = passes
    begin = [("render_begin", 4031, scene)]
    # Creating or resizing the scene FBO binds it temporarily, then restores the default.
    if events[:2] == begin + [("render_begin", 4032, 0)]:
        begin += [("render_begin", 4032, 0), ("render_begin", 4031, scene)]
    end = [("present", 4032, 0), ("present", 4031, 0)]
    hot = [occluder, light, band, occluder, light]
    # First use can allocate each light target with one extra bind/restore pair.
    cold = [occluder, occluder, light, light, band, band, occluder, light]
    for path in ([hot, cold] if cycle == 1 else [hot]):
        expected = begin.copy()
        for target in path:
            expected.extend([("scene_render", 4031, target), ("scene_render", 4032, scene)])
        if events == expected + end:
            return
    raise ValueError(f"{label}: incorrect bind/restore order: {events}")


def checked_light_trace(rows):
    # summarize exposes binds and restores separately. Check their interleaving in the source.
    events = None
    for row in rows:
        if (row["kind"], row["domain"]) == ("event", "draw"):
            tag, value = int(row["a"]), int(row["b"])
            if tag == 4000:
                events = []
            elif events is not None and tag in (4031, 4032):
                events.append((row["stage"], tag, value))
            elif tag == 4001 and events is not None:
                check_light_targets(events, value)
                events = None
        yield row


def scene_items(case):
    if case == "mixed-layer":
        return 1 + 2048 + 2048 + 128  # Background, atlas, particles, translucent overlays.
    return 3 if case == "light-bands" else CASES[case]


def stage_fixture(package, work, case, warmup, total):
    source = (f'local kind,count,warmup,total="{case}",{CASES[case]},{warmup},{total}\n'
              + (BENCH / "phase4_render.lua").read_text(encoding="utf-8"))
    stage_package(package, work, source)
    project = work / "Luminosa/Project"
    (project / "white.bmp").write_bytes(bmp(255, 255, 255))
    if case == "mixed-layer":
        shutil.copytree(BENCH / "mixed_layer", project / "mixed_layer")
        (project / "black.bmp").write_bytes(bmp(0, 0, 0))
    else:
        (project / "blue.bmp").write_bytes(bmp(0, 0, 255))
        (project / "light.vs").write_text(LIGHT_VS, encoding="ascii")
        (project / "light.fs").write_text(LIGHT_FS, encoding="ascii")


def launch(package, output, case, warmup, samples, drain):
    total = warmup + samples + drain
    if case == "pause" and total < warmup + 6:
        raise ValueError("pause workload needs a frame after resume (samples + drain >= 6)")
    with tempfile.TemporaryDirectory(prefix="luawag-phase4-") as folder:
        work = Path(folder)
        stage_fixture(package, work, case, warmup, total)
        env = os.environ.copy()
        for name in list(env):
            if name.startswith("WAG_") and (name.endswith("_SELFTEST") or name.startswith("WAG_PROBE_")):
                del env[name]
        env["WAG_PROBE_EVERY"] = "0"
        env["WAG_TRACE_CSV"] = str(work / "trace.csv")
        try:
            with (output / "stdout.log").open("w", encoding="utf-8") as stdout, \
                    (output / "stderr.log").open("w", encoding="utf-8") as stderr:
                subprocess.run([str(work / "LuaWAG.exe"), "--non-interactive", "--no-focus-pause", "--diagnostics"],
                               cwd=work, env=env, stdout=stdout, stderr=stderr, check=True,
                               timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
        finally:
            for name in ("trace.csv", "engine.log", "debug/perf_log.jsonl", "render-fixture.csv", "render-input.csv"):
                path = work / name
                if path.is_file():
                    shutil.copyfile(path, output / path.name)


def validate(output, case, warmup, samples, drain, *, historical=False):
    """Historical replay reads saved files only. Old runs have no observed input signature."""
    order_status = check_spawn_order(output, case, historical)
    lines = (output / "engine.log").read_text(encoding="utf-8-sig").splitlines()
    errors = [line for line in lines if line.startswith(("[L2]", "[L3]", "[L4]"))]
    if not lines or errors:
        raise ValueError(f"invalid engine run: {errors}")
    with (output / "trace.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        frames = summarize(checked_light_trace(rows) if case == "light-bands" else rows)
    with (output / "render-fixture.csv").open(encoding="utf-8-sig", newline="") as stream:
        scene = list(csv.DictReader(stream))
    perf = [json.loads(line) for line in (output / "perf_log.jsonl").read_text(encoding="utf-8-sig").splitlines()]
    total = warmup + samples + drain
    expect((len(frames), len(scene), len(perf)), (total, total, total), "complete CPU cycles")
    count = CASES[case]
    items = scene_items(case)
    light = case == "light-bands"
    expected = dict(items=items, selected_commits=2 if light else 0, empty_commits=int(light), mask_passes=int(light))
    # For the mixed scene, batching and upload size are measurements of how the renderer handles these quads.
    if case != "mixed-layer":
        instanced = any("着色器变体已预编译" in line and "个容器实例变体" in line for line in lines)
        bytes_per_item = 52 if instanced and not light else 108
        batches = 3 if light else count if "alternate" in case else (count+2047)//2048
        state = count-1 if "alternate" in case else 1 if "blocks" in case else 0
        expected.update(batches=batches, upload_bytes=items*bytes_per_item, state_breaks=state,
                        capacity_breaks=batches-1 if count and state == 0 else 0,
                        segment_end_breaks=3 if light else int(count > 0), texture_breaks=state if "texture" in case else 0,
                        blend_breaks=state if "blend" in case else 0)
    for i, (frame, fixture, diag) in enumerate(zip(frames, scene, perf), 1):
        expect(frame["cpu_frame"], i, "source CPU cycle")
        expect(int(fixture["cpu_frame"]), i, "fixture CPU cycle")
        expect(frame["logical_frame"], int(fixture["logical_frame"]), "logical frame")
        logical = i - min(max(i - (warmup + 2), 0), 3) if case == "pause" else i
        expect(frame["logical_frame"], logical, "pause/freeze/resume progression")
        expect(diag["frame"], frame["logical_frame"], "diagnostic logical frame")
        for key, value in expected.items():
            expect(frame[key], value, f"cycle {i} {key}")
        expect(diag["draw_calls"], frame["batches"], "diagnostic regular batches")
        if items and not frame["batches"]:
            raise ValueError(f"cycle {i}: missing draw batches")
        expect(diag["containers"], count, "live containers")
        if i > warmup:
            expect(tuple(int(fixture[k]) for k in ("output_w", "output_h", "frame_w", "frame_h")),
                   (640, 360, 640, 360), "stable render/output geometry")
        frame["frame_ms"] = diag["frame_ms"]
        if case not in ("reverse", "mixed-layer") and "shuffled" not in case:
            expect(frame["sort_us"], 0, "ordered input does not sort")
        if case == "light-bands":
            expect(diag["light_lights"], 1, "max selected light count")
            if not diag["light_fill_ratio"] > 0:
                raise ValueError("missing hot light fill estimate")
    measured = frames[warmup:warmup+samples]
    if (case == "reverse" or "shuffled" in case) and not any(frame["sort_us"] > 0 for frame in measured):
        raise ValueError("unordered workload did not exercise sorting")
    if case == "pause" and len({frame["logical_frame"] for frame in frames}) == total:
        raise ValueError("pause workload did not freeze logical frame")
    result = {"gpu_ready": sum(f["gpu_status"] == "ready" for f in measured), "samples": samples,
              "spawn_order": order_status}
    statuses = {f["gpu_status"] for f in measured}
    if statuses == {"unsupported"}:
        result["gpu_validation"] = "unsupported"
    elif statuses == {"ready"}:
        result["gpu_validation"] = "passed"
    else:
        raise ValueError(f"incomplete measured GPU coverage: {result['gpu_ready']}/{samples}, {sorted(statuses)}")
    for key in ("frame_ms", "sort_check_us", "sort_us", "batch_us", "submit_us", "swap_cpu_us", "gpu_ns"):
        values = [f[key] for f in measured if f[key] is not None]
        for p in (.5, .95):
            result[f"{key}_p{int(p*100)}"] = nearest_rank(values, p) if values else None
    if not historical:
        (output / "frames.json").write_text(json.dumps(frames, indent=2), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=8)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--drain", type=int, default=4)
    args = parser.parse_args()
    if min(args.rounds, args.warmup, args.samples, args.drain) < 1:
        parser.error("rounds/warmup/samples/drain must be positive")
    package, output = args.package.resolve(), args.out.resolve()
    if output == package or package in output.parents:
        parser.error("output must be outside package")
    output.mkdir(parents=True)
    results = []
    for round_no in range(1, args.rounds+1):
        for case in dict.fromkeys(args.case or CASES):
            dest = output / f"{round_no}-{case}"
            dest.mkdir()
            launch(package, dest, case, args.warmup, args.samples, args.drain)
            result = dict(round=round_no, case=case, **validate(dest, case, args.warmup, args.samples, args.drain))
            results.append(result)
            with (output / "summary.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, result.keys())
                writer.writeheader()
                writer.writerows(results)
            print(f"CPU PASS {round_no} {case}: GPU {result['gpu_validation']} {result['gpu_ready']}/{args.samples}, "
                  f"CPU frame P50 {result['frame_ms_p50']:.3f} ms", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"phase4 render: {error}")
