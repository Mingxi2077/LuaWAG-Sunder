"""Run the historical 360-step SeedGame recording and replay from outside the package."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import wave

from run_phase2_draw import expect


BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
ENGINE = "LuaWAG.exe" if os.name == "nt" else "LuaWAG"
SIZE_FIELDS = ("frame_w", "frame_h", "output_w", "output_h")
COLUMNS = ("cpu_frame", "frame", "action", "mode", "state", "target", "bullets", *SIZE_FIELDS)
# Mode at Ext entry, before the named action reaches the real game.
PHASES = (
    (60, "menu", "menu"), (1, "start", "menu"), (180, "play", "play"),
    (1, "open_pause", "play"), (75, "pause", "pause"), (1, "resume_pause", "pause"),
    (180, "play", "play"), (1, "open_save", "play"), (1, "release_save", "pause"),
    (1, "save_request", "pause"), (1, "deferred_menu", "pause", "normal"),
    (1, "load", "menu"), (180, "replay", "replay"),
    (1, "open_replay_pause", "replay"), (75, "replay_pause", "replay_pause"),
    (1, "resume_replay_pause", "replay_pause"), (180, "replay", "replay"),
    (1, "eof", "replay"), (1, "exit", "menu"),
)
TOTAL = sum(phase[0] for phase in PHASES)
WORKLOAD_FIELDS = ("frame", "target_fps", "containers", "draw_calls", "light_lights",
                   "light_occluders", "light_commits", "light_fill_ratio")


def cmake_text(value):
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return value.decode("mbcs") if os.name == "nt" else os.fsdecode(value)


def cmake_settings(cache, keys):
    settings = {}
    with cache.open("rb") as stream:
        for line in stream:
            typed_key, sep, value = line.rstrip(b"\r\n").partition(b"=")
            key = typed_key.partition(b":")[0]
            if sep and key in keys:
                settings[key.decode("ascii")] = cmake_text(value)
    return settings


def release_build(package, *, require_trace=False, executable="LuaWAG.exe"):
    """Accept the owning single-config Release output. Ordinary A/B excludes both tools."""
    package = package.resolve()
    build = package.parent.parent
    cache = build / "CMakeCache.txt"
    if not cache.is_file():
        raise ValueError(f"A/B needs a CMake build/bin/<package> output; missing {cache}")
    settings = cmake_settings(cache, {b"CMAKE_PROJECT_NAME", b"CMAKE_BUILD_TYPE", b"CMAKE_CONFIGURATION_TYPES",
                                      b"CMAKE_CACHEFILE_DIR", b"CMAKE_PROJECT_VERSION",
                                      b"WAG_DEVTOOLS_TRACE", b"WAG_DEVTOOLS_PROBE"})
    for key, value in (("CMAKE_PROJECT_NAME", "LuaWAG"), ("CMAKE_BUILD_TYPE", "Release"),
                       ("WAG_DEVTOOLS_TRACE", "ON" if require_trace else "OFF"), ("WAG_DEVTOOLS_PROBE", "OFF")):
        expect(settings.get(key), value, f"{cache} {key}")
    if settings.get("CMAKE_CONFIGURATION_TYPES"):
        raise ValueError(f"{cache}: A/B requires a single-config Release build")
    expect(Path(settings["CMAKE_CACHEFILE_DIR"]).resolve(), build, "owning CMake build directory")
    expected = build / "bin" / ("LuaWAG-Luminosa-ver" + settings["CMAKE_PROJECT_VERSION"])
    expect(package, expected, "CMake runtime output directory")
    exe = package / executable
    # Both environment names live inside their respective compile-time branches in seam.cpp.
    # This also catches a traced/probed executable copied over an otherwise valid build output.
    binary = exe.read_bytes()
    for marker in (b"WAG_TRACE_CSV", b"WAG_PROBE_EVERY"):
        if require_trace and marker == b"WAG_TRACE_CSV":
            if marker not in binary:
                raise ValueError(f"{exe}: missing compiled WAG_TRACE_CSV support")
        elif marker in binary:
            raise ValueError(f"{exe}: compiled with {marker.decode()} support")
    return build


def system_font():
    if os.name == "nt":
        fonts = Path(os.environ["WINDIR"]) / "Fonts"
        font = fonts / "simhei.ttf"
        return font if font.is_file() else fonts / "segoeui.ttf"
    # The sample draws Chinese text. The engine accepts individual faces, not TTC collections.
    listing = subprocess.check_output(["fc-list", "-f", "%{file}\n", ":charset=4e2d"])
    for filename in sorted(set(os.fsdecode(listing).splitlines())):
        font = Path(filename)
        if font.suffix.lower() in {".ttf", ".otf"}:
            return font
    raise ValueError("SeedGame needs a single-face Chinese font, e.g. Ubuntu fonts-droid-fallback")


def stage_seedgame(package, work):
    project = work / "Luminosa/Project"
    project.mkdir(parents=True)
    (work / "debug").mkdir()
    for name in ("WagLib", "Lumi"):
        shutil.copytree(package / "Luminosa" / name, work / "Luminosa" / name)
    shutil.copy2(package / ENGINE, work / ENGINE)
    for library in package.glob("*.dll" if os.name == "nt" else "lib*.so*"):
        shutil.copy2(library, work / library.name)

    example = ROOT / "Projects/SeedGame"
    for module in example.glob("*.lua"):
        shutil.copyfile(module, project / module.name)
    shutil.copytree(example / "shaders", project / "shaders")
    shutil.copyfile(BENCH / "seedgame_render.lua", project / "zz_seedgame_render.lua")

    audio = project / "audio"
    audio.mkdir()
    shutil.copyfile(ROOT / "tests/seedgame-tone.ogg", audio / "game.ogg")
    for name in ("se_cancel00", "se_ch02", "se_bonus"):
        with wave.open(str(audio / f"{name}.wav"), "wb") as sound:
            sound.setparams((2, 2, 44100, 0, "NONE", ""))
            sound.writeframes(b"\x00\x04" * 2048)  # Historical 1024-frame stereo fixture.
    font = system_font()
    shutil.copyfile(font, project / "江西拙楷2.0.ttf")
    return font.name


def check_recording(path):
    """Check the v2 bytes produced by the fixed 360-step input sequence in seedgame_render.lua."""
    with path.open("rb") as recording:
        expect(recording.readline(), b"seedgame-rep 2\n", f"{path} version")
        expect(recording.readline(), b"360\n", f"{path} step count")
        expect(recording.readline(), b"360\n", f"{path} total grains")
        for step in range(1, 361):
            direction = "0 1" if (step - 1) // 75 % 2 == 0 else "1 0"
            jump = int(step % 61 == 3)
            expect(recording.readline(), f"{direction} {jump}\n".encode("ascii"), f"{path} step {step}")
        expect(recording.read(1), b"", f"{path} end after 360 inputs")


def launch(package, output, observe=None, *, collision_stats=False):
    with tempfile.TemporaryDirectory(prefix="luawag-seedgame-") as folder:
        work = Path(folder) / "package"
        external = Path(folder) / "cwd"
        external.mkdir()
        font = stage_seedgame(package, work)
        if collision_stats:
            shutil.copyfile(BENCH / "seedgame_collision.lua",
                            work / "Luminosa/Project/zzz_seedgame_collision.lua")
        env = {k: v for k, v in os.environ.items() if not (k.startswith("WAG_") and k.endswith("_SELFTEST"))}
        env.update(WAG_SHOW_DIALOG="0", WAG_TRACE_CSV="trace.csv", WAG_PROBE_EVERY="0", WAG_BENCH_FONT=font)
        try:
            with (output / "stderr.log").open("wb") as stderr:
                command = [str(work / ENGINE), "--non-interactive", "--no-focus-pause",
                           "--diagnostics", f"--control={work / 'debug'}"]
                with subprocess.Popen(command, cwd=external, env=env, stderr=stderr,
                                      creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as game:
                    try:
                        if observe is not None:
                            observe(game)
                        status = game.wait(timeout=150)
                    except BaseException:
                        game.kill()
                        raise
                    if status:
                        raise subprocess.CalledProcessError(status, command)
                    if observe is not None:
                        (output / "pid.txt").write_text(str(game.pid), encoding="ascii")
            if (external / "seedgame.rep").exists():
                raise ValueError("SeedGame wrote its recording to the external working directory")
            check_recording(work / "seedgame.rep")
        finally:
            for path in (external / "phase.csv", external / "collision-stats.csv", external / "trace.csv",
                         work / "engine.log", work / "debug/perf_log.jsonl", work / "debug/session.json",
                         work / "seedgame.rep"):
                if path.is_file():
                    dest = output / ("debug/session.json" if path.name == "session.json" else path.name)
                    dest.parent.mkdir(exist_ok=True)
                    shutil.copyfile(path, dest)


def validate(output):
    log = (output / "engine.log").read_text(encoding="utf-8-sig").splitlines()
    for line in log:
        if line.startswith(("[L2]", "[L3]", "[L4]")) or "][script] seedgame-render FAIL" in line:
            raise ValueError(line)
    expect(sum(line.endswith("][script] seedgame-render PASS") for line in log), 1, "scenario PASS")
    recording = output / "seedgame.rep"
    if recording.exists():
        check_recording(recording)
    else:
        # Older archives saved the engine log but did not export the recording.
        receipts = [line.split("][script] ", 1)[1] for line in log
                    if "][script] seedgame（rep saved " in line or "][script] seedgame（rep loaded " in line]
        expect(receipts, ["seedgame（rep saved frames=360）", "seedgame（rep loaded frames=360 grains=360）"],
               f"{output} historical replay receipts")
        print(f"{output}: historical replay receipt only (seedgame.rep not archived)", file=sys.stderr)
    with (output / "phase.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        expect(tuple(reader.fieldnames or ()), COLUMNS, "phase.csv columns")
        rows = list(reader)
    with (output / "perf_log.jsonl").open(encoding="utf-8-sig") as stream:
        perf = [json.loads(line) for line in stream]
    expect((len(rows), len(perf)), (TOTAL, TOTAL), "complete fixture/diagnostic cycles")
    session = json.loads((output / "debug/session.json").read_text(encoding="utf-8-sig")).get("started_at")
    if type(session) is not int or session <= 0:
        raise ValueError(f"invalid diagnostic started_at: {session!r}")
    expected = (
        (action, mode, state_override)
        for count, action, mode, *state_override in PHASES
        for _ in range(count)
    )
    logical, target = 0, 60
    play, replay = [], []
    previous = None
    last_time = session
    for cycle, ((action, mode, state_override), row, diag) in enumerate(zip(expected, rows, perf), 1):
        state = state_override[0] if state_override else (
            "paused" if mode in ("pause", "replay_pause") else "normal"
        )
        logical += int(state == "normal")
        label = f"cycle {cycle} ({action})"
        timestamp = diag.get("t")
        if type(timestamp) is not int or timestamp < last_time:
            raise ValueError(f"{label}: invalid diagnostic time {timestamp!r} after {last_time}")
        if diag == previous:
            raise ValueError(f"{label}: consecutive identical diagnostic records")
        previous, last_time = diag, timestamp
        if any(int(row[key]) <= 0 for key in SIZE_FIELDS):
            raise ValueError(f"{label}: invalid pixel dimensions {tuple(row[key] for key in SIZE_FIELDS)}")
        expect((row["action"], row["mode"], row["state"]), (action, mode, state), label)
        expect((int(row["cpu_frame"]), int(row["frame"]), diag["frame"]),
               (cycle, logical, logical), label + " frame IDs")
        expect(int(row["target"]), target, label + " target FPS at entry")
        target = diag["target_fps"]  # Diagnostics observe the project after this cycle's update.
        if target not in range(30, 61, 5):
            raise ValueError(f"{label}: invalid SeedGame target FPS {target!r}")
        expect(diag["session"], session, label + " diagnostic session")
        ms = diag["frame_ms"]
        if type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0:
            raise ValueError(f"{label}: invalid frame_ms {ms!r}")
        bullets = int(row["bullets"])
        if bullets < 0 or diag["draw_calls"] <= 0:
            raise ValueError(f"{label}: bullets={bullets}, draw_calls={diag['draw_calls']}")
        if action == "play":
            play.append((row["target"], bullets))
        elif action == "replay":
            replay.append((row["target"], bullets))
    expect(replay, play, "replay vs recorded target FPS and bullets")
    return rows, perf


def compare_round(baseline, candidate):
    base_rows, base_perf = baseline
    cand_rows, cand_perf = candidate
    for cycle, (left, right, diag_left, diag_right) in enumerate(zip(base_rows, cand_rows, base_perf, cand_perf), 1):
        for field in COLUMNS:
            expect(right[field], left[field], f"A/B cycle {cycle} phase.{field}")
        for field in WORKLOAD_FIELDS:
            expect(diag_right[field], diag_left[field], f"A/B cycle {cycle} perf.{field}")


def compare_build_options(baseline, candidate):
    keys = (b"CMAKE_GENERATOR", b"CMAKE_CXX_COMPILER", b"CMAKE_CXX_FLAGS",
            b"CMAKE_CXX_FLAGS_RELEASE", b"CMAKE_EXE_LINKER_FLAGS", b"CMAKE_EXE_LINKER_FLAGS_RELEASE")
    left = cmake_settings(baseline / "CMakeCache.txt", keys)
    right = cmake_settings(candidate / "CMakeCache.txt", keys)
    for encoded in keys:
        name = encoded.decode("ascii")
        if name not in left or name not in right or left[name] != right[name]:
            raise ValueError(f"A/B requires matching {name}: {left.get(name)!r} vs {right.get(name)!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help=f"directory containing {ENGINE} and Luminosa")
    parser.add_argument("--compare", type=Path, metavar="CAND",
                        help="alternate two CMake Release build/bin/<package> outputs with TRACE and PROBE OFF")
    parser.add_argument("--out", type=Path, required=True, help="new output directory outside the package")
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    output = args.out.resolve()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    if args.compare:
        packages = {"baseline": args.package.resolve(), "candidate": args.compare.resolve()}
    else:
        packages = {"seedgame": args.package.resolve()}
    for package in packages.values():
        if not (package / ENGINE).is_file():
            parser.error(f"missing {ENGINE} in {package}")
        if output == package or package in output.parents:
            parser.error("--out must be outside each package")
    if args.compare:
        builds = {p: release_build(p, executable=ENGINE) for p in set(packages.values())}
        compare_build_options(builds[packages["baseline"]], builds[packages["candidate"]])
        if packages["baseline"] == packages["candidate"]:
            print("A/A control: both runs use the same Release package.", flush=True)
        # release_build verified each package name against its cached project version.
        if packages["baseline"].name != packages["candidate"].name:
            parser.error("baseline and candidate must use the same LuaWAG project version")
    output.mkdir(parents=True)
    for number in range(1, args.rounds + 1):
        results = {}
        for name in (packages if number % 2 else reversed(packages)):
            dest = output / f"{number}-{name}"
            dest.mkdir()
            print(f"Running round {number} in {dest}", flush=True)
            launch(packages[name], dest)
            if args.compare and (dest / "trace.csv").exists():
                raise ValueError(f"A/B requires untraced packages: {dest / 'trace.csv'}")
            results[name] = validate(dest)
        if args.compare:
            compare_round(results["baseline"], results["candidate"])
        print(f"PASS round {number}: {TOTAL} cycles, 360 recording and 360 replay steps", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"seedgame render: {error}")
