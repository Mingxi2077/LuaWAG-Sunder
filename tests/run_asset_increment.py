"""Windows and Linux Release acceptance for the BMP frame table's live consumer."""

import argparse
from contextlib import contextmanager
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from test_bmp_frames import TOOL, bmp


# hero frame 0, hero frame 1, stripe frame 0, independent sign, background
INITIAL = "ff0000 0000ff 00ff00 ffffff 000000"
UPDATED = {1: "ff0000 ffff00 ff0000 ffffff 000000",
           2: "00ffff ff00ff 00ff00 ffffff 000000"}
TRACE_CSV = "debug/asset-increment-trace.csv"
WINDOWS = os.name == "nt"
ENGINE = "LuaWAG.exe" if WINDOWS else "LuaWAG"
PROBE = "input_batch_inject.dll" if WINDOWS else "package_root_probe.so"


def expect(label, actual, expected):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def write_inputs(work, revision=0):
    red, green, blue = (255, 0, 0), (0, 255, 0), (0, 0, 255)
    yellow, white = (255, 255, 0), (255, 255, 255)
    atlas = {0: [red, green, blue], 1: [red, green, yellow],
             2: [(0, 255, 255), green, (255, 0, 255)]}[revision]
    (work / "atlas.bmp").write_bytes(bmp(3, atlas))
    (work / "sign.bmp").write_bytes(bmp(1, [white]))
    spec = {"namespace": "acceptance", "frames": {
        "hero": {"bmp": "atlas.bmp", "rects": [[0, 0, 1, 1], [2, 0, 1, 1]]},
        "stripe": {"bmp": "atlas.bmp", "rects": [[0 if revision == 1 else 1, 0, 1, 1]]},
        "sign": {"bmp": "sign.bmp", "rects": [[0, 0, 1, 1]]},
    }}
    (work / "input.json").write_text(json.dumps(spec), encoding="utf-8")


def build(sdl, work, output, built, reused, decoded):
    run = subprocess.run([sys.executable, str(TOOL), "--sdl3", str(sdl),
                          str(work / "input.json"), str(output)],
                         capture_output=True, text=True, timeout=15)
    if run.returncode:
        raise RuntimeError(f"BMP build {output} exited {run.returncode}: {run.stderr.strip()}")
    expect(f"build {output}", json.loads(run.stdout),
           {"built": built, "reused": reused, "decoded_sources": decoded})


def stage_package(package, probe, root, generation):
    project = root / "Luminosa" / "Project"
    project.mkdir(parents=True)
    (root / "debug").mkdir()
    (root / "debug" / "finalizers.txt").write_text("", encoding="ascii")
    shutil.copy2(package / ENGINE, root)
    for library in package.glob("*.dll" if WINDOWS else "*.so*"):
        shutil.copy2(library, root)
    for directory in ("WagLib", "Lumi/Basic"):
        shutil.copytree(package / "Luminosa" / directory, root / "Luminosa" / directory)
    shutil.copy2(probe, project / PROBE)
    shutil.copy2(Path(__file__).with_name("asset_increment.lua"), project / "main.lua")
    write_generation(root, generation)


def write_generation(root, generation, broken=False):
    source = f'return "{generation}"\n'
    theme = root / "Luminosa" / "Theme"
    theme.mkdir(exist_ok=True)
    (theme / "late.lua").write_text(source, encoding="ascii")
    if broken:
        source = "@\n"
    (root / "Luminosa" / "Project" / "asset_generation.lua").write_text(source, encoding="ascii")


@contextmanager
def engine(root, trace=False):
    env = dict(os.environ, WAG_TRACE_CSV=TRACE_CSV) if trace else None
    process = subprocess.Popen([str(root / ENGINE), "--non-interactive", "--no-focus-pause",
                                "--control=debug"], cwd=root, env=env,
                               creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
    try:
        yield process
        expect(f"{root.name} engine exit", process.wait(timeout=15), 0)
        errors = [line for line in log_lines(root)
                  if line.startswith(("[L2]", "[L3]", "[L4]"))]
        expect(f"{root.name} engine errors", errors, [])
    except Exception as error:
        tail = "\n".join(log_lines(root)[-25:])
        raise RuntimeError(f"{root.name}: {error}\nEngine log tail:\n{tail}") from error
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def log_lines(root):
    log = root / "engine.log"
    if log.is_file():
        return log.read_text(encoding="utf-8", errors="replace").splitlines()
    return []


def finalizers(root, generations):
    expected = "".join(f"{name} begin 1\n{name} spawned 1 5 5\n" for name in generations)
    actual = (root / "debug" / "finalizers.txt").read_text(encoding="ascii")
    expect(f"{root.name} finalizer entries and native spawns", actual, expected)


def pixels(root, process, stage, expected, output=None):
    path = root / "debug" / f"{stage}.rgb"
    deadline = time.monotonic() + 15
    # Lua renames a closed file, so the runner never observes a partial sample.
    while not path.is_file():
        if process.poll() is not None and not path.is_file():
            raise RuntimeError(f"{stage} capture missing (engine exit {process.returncode})")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"waiting for {stage} capture")
        time.sleep(0.01)
    rgb = path.read_bytes().strip().decode("ascii")
    expect(f"{stage} output RGB", rgb, expected)
    receipt = json.loads((root / "debug" / f"{stage}.capture.json").read_text(encoding="ascii"))
    if output is not None:
        expect(f"{stage} output size vs initial", receipt["output"], output)
    expect(f"{stage} capture generation", receipt["generation"], "initial" if stage == "rejected" else stage)
    expect(f"{stage} late candidate", receipt["late"], receipt["generation"])
    for key in ("capture_tick", "capture_render", "read_tick"):
        if type(receipt[key]) is not int or receipt[key] < 1:
            raise AssertionError(f"{stage}: invalid {key}: {receipt[key]!r}")
    expect(f"{stage} next-frame read", receipt["read_tick"], receipt["capture_tick"] + 1)
    if stage in ("g1", "g2"):
        expect(f"{stage} first active render", receipt["capture_render"], 1)
    elif stage != "rejected" and receipt["capture_tick"] < 2:
        raise AssertionError(f"{stage}: cold capture before display configuration applied")
    # G2/cold may already have exited by the time the host sees their RGB marker;
    # their final close is checked after process.wait(), not concurrently here.
    if stage in ("initial", "rejected", "g1"):
        finalizers(root, ["initial"] if stage == "g1" else [])
    print(f"PASS {stage}: {rgb}; capture={receipt}", flush=True)
    return rgb, receipt["output"]


def reload_status(root, phase, reload_id, old_usable, total_errors):
    status = json.loads((root / "debug" / "reload_status.json").read_text(encoding="utf-8"))
    expected = {"phase": phase, "reload_id": reload_id, "scope": "scripts",
                "old_state_usable": old_usable, "total_errors": total_errors, "truncated": False}
    expect(f"reload {reload_id} status", {key: status[key] for key in expected}, expected)
    expect(f"reload {reload_id} error list length", len(status["errors"]), total_errors)
    return status


def increment(sdl, work, live, revision):
    write_inputs(work, revision)
    build(sdl, work, live, ["hero", "stripe"], ["sign"], 1)
    build(sdl, work, live, [], ["hero", "sign", "stripe"], 0)


def full_rebuild(sdl, work, live, cold):
    build(sdl, work, cold, ["hero", "sign", "stripe"], [], 2)
    # The incremental store also retains old objects. Compare only the cold build's live files.
    for path in cold.rglob("*"):
        if path.is_file():
            relative = path.relative_to(cold)
            expect(f"full rebuild {relative}", (live / relative).read_bytes(), path.read_bytes())


def validate_trace(root, reloads):
    path = root / TRACE_CSV
    if not path.is_file():
        raise AssertionError(f"{path} missing; --trace requires a WAG_DEVTOOLS_TRACE build")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))

    first_frame = next((i for i, row in enumerate(rows)
                        if row["kind"] == "enter" and row["stage"] == "frame_begin"
                        and row["frame"] == "0"), None)
    if first_frame is None:
        raise AssertionError(f"{path}: initial frame missing, possibly overwritten by the trace ring")

    # GL names owned by file/snapshot images, including retired images awaiting
    # deletion. This is a texture count, not bytes or driver-resident GPU memory.
    # This fixture creates no font atlas images: every deletion must match a
    # previously observed file/snapshot creation that is still held.
    live = {}
    held = [0]
    created = {"3023": 0, "3024": 0}
    deleted = 0
    for row in rows:
        if row["kind"] == "event" and row["domain"] == "resource":
            tag, texture = row["a"], int(row["b"])
            if tag in created:
                if texture == 0 or texture in live:
                    raise AssertionError(f"{path}: invalid/duplicate live image texture {texture}")
                live[texture] = tag
                created[tag] += 1
            elif tag == "3025":
                if texture not in live:
                    raise AssertionError(f"{path}: unmatched image texture deletion {texture}")
                del live[texture]
                deleted += 1
        held.append(len(live))
    expect(f"{root.name} file image creations", created["3023"], 9 if reloads else 3)
    expect(f"{root.name} snapshot image creations", created["3024"], 20 if reloads else 5)
    expect(f"{root.name} startup image textures", held[first_frame], 3)
    expect(f"{root.name} image texture peak", max(held), 9 if reloads else 8)
    # The remaining three source images and last crop are released with the GL
    # context, not by glDeleteTextures. Do not invent deletion events at shutdown.
    expect(f"{root.name} image textures at trace end", held[-1], 4)
    expect(f"{root.name} matched image deletions", deleted, 25 if reloads else 4)
    ownership = {"unit": "image texture count (file + snapshot; includes pending deletion)",
                 "peak": max(held), "remaining_at_trace_end": held[-1], "generations": []}

    phases = ("3000", "3006", "3010", "3014", "3015", "3016")
    marks = [(i, row["a"]) for i, row in enumerate(rows)
             if row["kind"] == "mark" and row["domain"] == "core" and row["a"] in phases]
    expect(f"{root.name} reload trace order", [tag for _, tag in marks],
           ["3000", "3006"] + ["3000", "3006", "3010", "3014", "3015", "3016"] * 2
           if reloads else [])

    def count(label, begin, end, sources, crops):
        totals = dict.fromkeys(("3020", "3021", "3022"), 0)
        for row in rows[begin:end]:
            if row["kind"] == "event" and row["domain"] == "resource" and row["a"] in totals:
                totals[row["a"]] += int(row["b"])
        expect(f"{label} source decodes", totals["3020"], sources)
        expect(f"{label} source uploads", totals["3021"], sources)
        expect(f"{label} crop blits", totals["3022"], crops)

    count("old startup" if reloads else "cold startup", 0, first_frame, 3, 0)
    if reloads:
        reject_start, reject_end = (i for i, _ in marks[:2])
        fix_start = marks[2][0]
        if first_frame >= reject_start:
            raise AssertionError(f"{path}: rejection precedes the first frame")
        count("initial", first_frame, reject_start, 0, 5)
        count("rejected preflight", reject_start, reject_end, 0, 0)
        count("reject/correction", reject_end, fix_start, 0, 5)
        for revision, offset in ((1, 2), (2, 8)):
            start, _, _, assemble, assembled, committed = (i for i, _ in marks[offset:offset + 6])
            end = marks[offset + 6][0] if offset + 6 < len(marks) else len(rows)
            count(f"g{revision} before assembly", start, assemble, 0, 0)
            count(f"g{revision} assembly", assemble, assembled, 3, 0)
            count(f"g{revision} commit after assembly", assembled, committed, 0, 0)
            count(f"g{revision} first-render readback", committed, end, 0, 5)
            expect(f"g{revision} image textures before assembly", held[assemble], 4)
            expect(f"g{revision} image textures after assembly", held[assembled], 7)
            expect(f"g{revision} assembly image texture peak", max(held[assemble:assembled + 1]), 7)
            ownership["generations"].append({"generation": revision,
                "before_assembly": held[assemble], "after_assembly": held[assembled],
                "peak_through_readback": max(held[start:end + 1])})
    else:
        count("cold-full", first_frame, len(rows), 0, 5)
    print(f"PASS {root.name} trace: source decodes/uploads, crop blits; "
          f"image ownership={json.dumps(ownership, sort_keys=True)}", flush=True)


def acceptance(package, sdl, probe, work, build_only, trace=False):
    live = work / "same-process"
    cold = {revision: work / f"cold-g{revision}" for revision in (1, 2)}
    if not build_only:
        stage_package(package, probe, live, "initial")
        for revision, root in cold.items():
            stage_package(package, probe, root, f"cold-g{revision}")
    write_inputs(work)
    live_assets = live / "published"
    build(sdl, work, live_assets, ["hero", "sign", "stripe"], [], 2)
    if build_only:
        for revision, root in cold.items():
            increment(sdl, work, live_assets, revision)
            full_rebuild(sdl, work, live_assets, root / "published")
        print("PASS build-only: initial, G1/G2 increments, noops and cold-full artifacts (no engine launched)")
        return

    with engine(live, trace) as process:
        initial, output = pixels(live, process, "initial", INITIAL)
        increment(sdl, work, live_assets, 1)
        write_generation(live, "g1", broken=True)
        (live / "debug" / "reject.ready").touch()
        pixels(live, process, "rejected", initial, output)
        rejected = reload_status(live, "rejected", 1, True, 1)
        expect("rejected script", rejected["errors"][0]["path"], "Project/asset_generation.lua")
        if "unexpected symbol near '@'" not in rejected["errors"][0]["message"]:
            raise AssertionError(f"expected injected syntax error, got {rejected['errors']!r}")
        write_generation(live, "g1")
        (live / "debug" / "fix.ready").touch()
        pixels(live, process, "g1", UPDATED[1], output)
        committed = reload_status(live, "committed", 2, False, 0)
        expect("reload session after fix", committed["session"], rejected["session"])
        # Freeze G1's full-build reference before changing the source for G2.
        full_rebuild(sdl, work, live_assets, cold[1] / "published")
        increment(sdl, work, live_assets, 2)
        write_generation(live, "g2")
        (live / "debug" / "second.ready").touch()
        pixels(live, process, "g2", UPDATED[2], output)
        second = reload_status(live, "committed", 3, False, 0)
        expect("reload session after second commit", second["session"], rejected["session"])
    finalizers(live, ["initial", "g1", "g2"])
    if trace:
        validate_trace(live, reloads=True)

    full_rebuild(sdl, work, live_assets, cold[2] / "published")
    for revision, root in cold.items():
        with engine(root, trace) as process:
            pixels(root, process, f"cold-g{revision}", UPDATED[revision], output)
        finalizers(root, [f"cold-g{revision}"])
        if trace:
            validate_trace(root, reloads=False)
    print("PASS asset increment: same-process rejection, G1 and G2 commits; "
          "both first active renders equal their cold full rebuilds")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path, required=True, help="Release package directory")
    parser.add_argument("--sdl3", type=Path, required=not WINDOWS,
                        help="engine SDL3 shared library (Windows default: package SDL3.dll)")
    parser.add_argument("--probe", "--probe-dll", type=Path,
                        help="readback module (Linux default: build/tests/package_root_probe.so; "
                             "Windows: input_batch_inject.dll)")
    parser.add_argument("--build-only", action="store_true", help="verify builds without launching the engine")
    parser.add_argument("--trace", action="store_true", help="validate runtime image counts in a trace-enabled package")
    args = parser.parse_args()
    if args.trace and args.build_only:
        parser.error("--trace requires live acceptance, not --build-only")
    package = args.package_dir.resolve()
    probe = args.probe
    if not WINDOWS and probe is None:
        probe = package.parent.parent / "tests" / PROBE
    if not args.build_only and (probe is None or not probe.is_file()):
        parser.error(f"live acceptance requires a compiled readback module; check --probe ({probe})")
    sdl = args.sdl3 or package / "SDL3.dll"
    with tempfile.TemporaryDirectory(prefix="luawag-asset-increment-") as directory:
        acceptance(package, sdl.resolve(), probe, Path(directory), args.build_only, args.trace)


if __name__ == "__main__":
    main()
