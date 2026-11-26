"""Replay the phase 2 draw workloads using an unpacked Windows Release package."""

import argparse
import csv
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple


BENCH = Path(__file__).resolve().parent
FIXTURE_COLUMNS = ("frame", "width", "height", "collection_ms", "batch_rows", "killed", "rebuilt")
PERF_COLUMNS = ("containers", "draw_calls", "light_lights", "target_fps", "frame_ms")
ARTIFACTS = ("engine.log", "debug/perf_log.jsonl", "draw-collection.csv")
SUMMARY_COLUMNS = ("frame_p50_ms", "frame_p95_ms", "collection_p50_ms", "collection_p95_ms")
TIMING = ("A/B uses diagnostic frame_ms (whole-frame work, excluding FPS limiter sleep). "
          "collection_ms uses Lua os.clock around emit_containers, rounded to whole milliseconds "
          "(coarse timing).")


class Case(NamedTuple):
    count: int
    spread: bool = False
    visible_stride: int = 1  # 0 hides all, otherwise draw zero-based indices divisible by the stride.
    kind: str = "static"
    survivor_layout: str = ""


CASES = {
    "dense-visible": Case(65534),
    "spread-visible": Case(65534, spread=True),
    "dense-hidden": Case(65534, visible_stride=0),
    "spread-hidden": Case(65534, spread=True, visible_stride=0),
    "spread-quarter": Case(65534, spread=True, visible_stride=4),
    "medium": Case(262136),
    "large-visible": Case(950000),
    "large-hidden": Case(950000, visible_stride=0),
    "dynamic": Case(65534, kind="dynamic"),
    "churn": Case(65534, kind="churn"),
    "spread-churn": Case(66196, spread=True, visible_stride=4, kind="churn"),
    "spread-churn-after-full": Case(66196, spread=True, visible_stride=4, kind="churn", survivor_layout="spaced"),
    "spread-churn-after-full-prefix": Case(66196, spread=True, visible_stride=4, kind="churn", survivor_layout="prefix"),
}


def fixture(case, warmup, samples):
    original = (BENCH / "draw_collection.lua").read_text(encoding="utf-8")
    # Share the standalone fixture's viewport, clock target, BMP and class setup.
    init, _ = original.split("    local spec = { class = 1, img = img }\n")
    _, setup = init.split("function GameInit()\n")
    scene = (BENCH / "phase2_draw.lua").read_text(encoding="utf-8")
    return (
        f"local count, warmup, samples = {case.count}, {max(1, warmup)}, {samples}\n"
        f"local spread, visible_stride = {str(case.spread).lower()}, {case.visible_stride}\n"
        f'local survivor_layout = "{case.survivor_layout}"\n'
        f'local kind = "{case.kind}"\n'
        "local function init_image_and_class()\n"
        "    wag.space.set_render_size(640, 360)\n"
        + setup + "    return img\nend\n" + scene
    )


def stage_package(package, work, source):
    project = work / "Luminosa" / "Project"
    project.mkdir(parents=True)
    (work / "debug").mkdir()
    for name in ("WagLib", "Lumi"):
        shutil.copytree(package / "Luminosa" / name, work / "Luminosa" / name)
    for dll in package.glob("*.dll"):
        shutil.copy2(dll, work / dll.name)
    shutil.copy2(package / "LuaWAG.exe", work / "LuaWAG.exe")
    (project / "main.lua").write_text(source, encoding="utf-8")


def launch(package, output, source, timeout):
    with tempfile.TemporaryDirectory(prefix="luawag-phase2-") as folder:
        work = Path(folder)
        stage_package(package, work, source)
        try:
            subprocess.run(
                [str(work / "LuaWAG.exe"), "--non-interactive", "--no-focus-pause", "--diagnostics", "--control=debug"],
                cwd=work, timeout=timeout, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        finally:
            for name in ARTIFACTS:
                path = work / name
                if path.is_file():
                    shutil.copyfile(path, output / path.name)
    log = (output / "engine.log").read_text(encoding="utf-8-sig").splitlines()
    errors = [line for line in log if line.startswith(("[L2]", "[L3]", "[L4]"))]
    if not log or errors:
        raise ValueError(f"Invalid engine log in {output}: {errors[0] if errors else 'empty'}")


def expect(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected}, got {actual}")


def nearest_rank(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1]


def validate_frames(output, case, warmup, samples):
    with (output / "draw-collection.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        expect(tuple(reader.fieldnames or ()), FIXTURE_COLUMNS, "fixture CSV columns")
        fixture_rows = list(reader)
    with (output / "perf_log.jsonl").open(encoding="utf-8-sig") as stream:
        perf_rows = [json.loads(line) for line in stream]
    setup = int(warmup == 0)
    first_sample = setup + warmup + 1
    total = setup + warmup + samples
    expect(len(fixture_rows), total, "fixture frames")
    expect(len(perf_rows), total, "diagnostic frames")

    batch_size = (case.count + 63) // 64 if case.kind == "dynamic" else 0
    churn_size = (case.count + 99) // 100 if case.kind == "churn" else 0
    live = case.count - churn_size
    stride = case.visible_stride
    visible = math.ceil(case.count / stride) if stride else 0
    if churn_size and stride:
        visible -= math.ceil(case.count / math.lcm(stride, 100))
    draws = math.ceil(visible / 2048)
    # Release builds report actual geometry totals for each complete statistics window.
    # All frames of these workloads submit the same number of quads, including setup.
    stats = re.findall(r"提交=(\d+) flush=\d+ 顶点=(\d+) 图元=(\d+)",
                       (output / "engine.log").read_text(encoding="utf-8-sig"))
    if total >= 120 and not stats:
        raise ValueError("Missing renderer geometry statistics")
    for submissions, vertices, primitives in stats:
        if draws:
            frames, remainder = divmod(int(submissions), draws)
            expect(remainder, 0, "render window complete batches")
            if frames < 1:
                raise ValueError("Empty render window for a visible workload")
            expect(int(primitives), visible * frames, "render window collected quads")
            expect(int(vertices), visible * frames * 4, "render window submitted vertices")
        else:
            expect(tuple(map(int, (submissions, vertices, primitives))), (0, 0, 0), "hidden workload geometry")
    rows = []
    for frame, (scene, perf) in enumerate(zip(fixture_rows, perf_rows), 1):
        expect(int(scene["frame"]), frame, "fixture frame")
        expect(perf["frame"], frame, "diagnostic frame")
        for name, value in (("batch_rows", batch_size), ("killed", churn_size),
                            ("rebuilt", churn_size if frame > 1 else 0)):
            expect(int(scene[name]), value, f"frame {frame} {name}")
        for name, value in (("containers", live), ("draw_calls", draws),
                            ("light_lights", 0), ("target_fps", 60)):
            expect(perf[name], value, f"frame {frame} {name}")
        size = int(scene["width"]), int(scene["height"])
        if frame >= first_sample:
            expect(size, (640, 360), f"frame {frame} framebuffer size")
        elif min(size) <= 0:
            raise ValueError(f"frame {frame} framebuffer size must be positive, got {size}")
        for name, value in (("frame_ms", perf["frame_ms"]), ("collection_ms", scene["collection_ms"])):
            ms = float(value)
            if not math.isfinite(ms) or ms < 0:
                raise ValueError(f"frame {frame} {name}: invalid duration {value}")
        rows.append({**scene, **{name: perf[name] for name in PERF_COLUMNS},
                     "setup": int(frame <= setup), "warmup": int(setup < frame < first_sample)})

    with (output / "frames.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, ("setup", "warmup", *FIXTURE_COLUMNS, *PERF_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
    return tuple(
        nearest_rank([float(row[name]) for row in rows[first_sample - 1:]], p)
        for name in ("frame_ms", "collection_ms") for p in (0.50, 0.95)
    )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=f"{TIMING} P50/P95 use nearest rank after warmup. Omit --case to run all cases. "
               "Each case writes raw diagnostics and frames.csv. Keep the window unminimized.",
    )
    parser.add_argument("--package", required=True, type=Path, help="directory containing LuaWAG.exe and Luminosa")
    parser.add_argument("--out", required=True, type=Path, help="new results directory outside the release package")
    parser.add_argument("--case", action="append", choices=CASES, help="workload to replay (repeatable)")
    parser.add_argument("--warmup", type=int, default=30,
                        help="warmup frames (default: 30); with zero, exclude one canvas setup frame")
    parser.add_argument("--samples", type=int, default=90, help="timed frames (default: 90)")
    args = parser.parse_args()
    if args.warmup < 0 or args.samples < 1:
        parser.error("--warmup must be nonnegative and --samples must be positive")
    package, output = args.package.resolve(), args.out.resolve()
    if not (package / "LuaWAG.exe").is_file():
        parser.error(f"LuaWAG.exe not found in {package}")
    if output == package or package in output.parents:
        parser.error("--out must be outside --package")
    output.mkdir(parents=True)
    print(TIMING, flush=True)
    cases = dict.fromkeys(args.case or CASES)
    with (output / "summary.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("case", "warmup", "samples", *SUMMARY_COLUMNS))
        for name in cases:
            result = output / name
            result.mkdir()
            print(f"Running {name} in {result}", flush=True)
            case = CASES[name]
            launch(package, result, fixture(case, args.warmup, args.samples),
                   timeout=max(150, args.warmup + args.samples))
            summary = validate_frames(result, case, args.warmup, args.samples)
            writer.writerow((name, args.warmup, args.samples, f"{summary[0]:.3f}", f"{summary[1]:.3f}",
                             f"{summary[2]:.0f}", f"{summary[3]:.0f}"))
            print(f"PASS {name} A/B frame P50/P95={summary[0]:.3f}/{summary[1]:.3f} ms, "
                  f"coarse collection P50/P95={summary[2]:.0f}/{summary[3]:.0f} ms", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"phase2 draw: {error}")
