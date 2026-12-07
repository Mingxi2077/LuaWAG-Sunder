import csv
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from run_seedgame_render import BENCH, ROOT, COLUMNS, PHASES, compare_round, launch, release_build, stage_seedgame, validate


class SeedGameRunnerTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_native_stage_uses_real_seedgame_and_media(self):
        package = self.folder / "package"
        work = self.folder / "work"
        for lib in ("Lumi", "WagLib"):
            (package / "Luminosa" / lib).mkdir(parents=True)
            (package / "Luminosa" / lib / "from_package.lua").touch()
        exe = "LuaWAG.exe" if os.name == "nt" else "LuaWAG"
        (package / exe).touch(mode=0o755)
        library = "dep.dll" if os.name == "nt" else "libdep.so.1"
        (package / library).write_bytes(b"runtime dependency")
        font = stage_seedgame(package, work)
        project = work / "Luminosa/Project"
        self.assertTrue(os.access(work / exe, os.X_OK))
        self.assertEqual((work / library).read_bytes(), (package / library).read_bytes())
        for lib in ("Lumi", "WagLib"):
            self.assertTrue((work / "Luminosa" / lib / "from_package.lua").is_file())
        for source in (ROOT / "Projects/SeedGame").rglob("*"):
            if source.suffix in (".lua", ".glsl"):
                self.assertEqual((project / source.relative_to(ROOT / "Projects/SeedGame")).read_bytes(),
                                 source.read_bytes())
        self.assertEqual((project / "zz_seedgame_render.lua").read_bytes(), (BENCH / "seedgame_render.lua").read_bytes())
        self.assertEqual((project / "audio/game.ogg").read_bytes(), (ROOT / "tests/seedgame-tone.ogg").read_bytes())
        for name in ("se_cancel00", "se_ch02", "se_bonus"):
            with wave.open(str(project / "audio" / f"{name}.wav")) as sound:
                self.assertEqual(sound.getparams()[:4], (2, 2, 44100, 1024))
                self.assertEqual(sound.readframes(1024), b"\x00\x04" * 2048)
        self.assertTrue(font)
        self.assertGreater((project / "江西拙楷2.0.ttf").stat().st_size, 0)

    def write_run(self, *, started_at=1000, repeat_pause=False):
        (self.folder / "debug").mkdir(exist_ok=True)
        (self.folder / "debug/session.json").write_text(json.dumps({"started_at": started_at}))
        (self.folder / "engine.log").write_text(
            "[L1][test][script] seedgame（rep saved frames=360）\n"
            "[L1][test][script] seedgame（rep loaded frames=360 grains=360）\n"
            "[L1][test][script] seedgame-render PASS\n", encoding="utf-8")
        cycle = frame = 0
        with (self.folder / "phase.csv").open("w", newline="") as phase, \
                (self.folder / "perf_log.jsonl").open("w") as perf:
            writer = csv.writer(phase)
            writer.writerow(COLUMNS)
            for count, action, mode, *state_override in PHASES:
                paused = (state_override[0] == "paused") if state_override else mode in ("pause", "replay_pause")
                for index in range(count):
                    cycle += 1
                    frame += int(not paused)
                    writer.writerow((cycle, frame, action, mode, "paused" if paused else "normal",
                                     60, 0, 640, 360, 1280, 720))
                    diag = dict(frame=frame, t=1000 + cycle, session=1000, frame_ms=1, target_fps=60,
                                draw_calls=1, containers=0, light_lights=0, light_occluders=0,
                                light_commits=0, light_fill_ratio=0)
                    if action == "pause" and index == 1:
                        diag["t"] -= 1  # Two cycles may share a millisecond and a frozen frame.
                        diag["frame_ms"] = 1 if repeat_pause else 2
                    print(json.dumps(diag), file=perf)

    def test_session_mismatch(self):
        self.write_run(started_at=999)
        with self.assertRaisesRegex(ValueError, "diagnostic session"):
            validate(self.folder)

    def test_long_recording_checks_the_entire_v2_file(self):
        self.write_run()
        directions = ["0 1"] * 75 + ["1 0"] * 75
        steps = (directions * 2 + ["0 1"] * 60)
        jumps = {3, 64, 125, 186, 247, 308}
        lines = [b"seedgame-rep 2", b"360", b"360"]
        lines.extend(f"{direction} {int(i in jumps)}".encode() for i, direction in enumerate(steps, 1))
        good = b"\n".join(lines) + b"\n"
        recording = self.folder / "seedgame.rep"
        recording.write_bytes(good)
        validate(self.folder)
        for pos, wrong in ((0, b"seedgame-rep 1"), (1, b"0360"), (2, b"0"),
                           (2 + 76, b"0 1 0"), (2 + 308, b"0 1 0"), (2 + 360, b"0 0 0")):
            bad = lines.copy()
            bad[pos] = wrong
            recording.write_bytes(b"\n".join(bad) + b"\n")
            with self.subTest(pos=pos), self.assertRaisesRegex(ValueError, "seedgame.rep"):
                validate(self.folder)
        for bad in (good[:-1], good[:-6], good + b"0 1 0\n", good.replace(b"\n", b"\r\n")):
            recording.write_bytes(bad)
            with self.subTest(length=len(bad)), self.assertRaisesRegex(ValueError, "seedgame.rep"):
                validate(self.folder)

    def test_historical_run_without_recording_reports_receipt_only(self):
        self.write_run()
        message = io.StringIO()
        with redirect_stderr(message):
            validate(self.folder)
        self.assertIn("receipt only", message.getvalue())
        log = self.folder / "engine.log"
        log.write_text(log.read_text(encoding="utf-8").replace("grains=360", "grains=0"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "receipt"):
            validate(self.folder)

    def test_fresh_launch_requires_its_own_recording(self):
        # A successful child exit and a file left in the output folder do not supply its recording.
        (self.folder / "seedgame.rep").touch()
        with patch("run_seedgame_render.stage_seedgame"), patch("run_seedgame_render.subprocess.Popen") as popen:
            popen.return_value.__enter__.return_value.wait.return_value = 0
            with self.assertRaisesRegex((ValueError, FileNotFoundError), "seedgame.rep"):
                launch(self.folder, self.folder)

    def test_duplicate_paused_diagnostic(self):
        self.write_run()
        validate(self.folder)
        self.write_run(repeat_pause=True)
        with self.assertRaisesRegex(ValueError, "consecutive identical diagnostic"):
            validate(self.folder)

    def test_resolution_mismatch(self):
        self.write_run()
        rows, perf = validate(self.folder)
        for field in ("frame_w", "frame_h", "output_w", "output_h"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                other = dict(rows[0], **{field: "800"})
                compare_round((rows[:1], perf[:1]), ([other], perf[:1]))

    def test_paired_builds_reject_different_release_flags(self):
        from run_seedgame_render import compare_build_options
        baseline, candidate = self.folder / "base", self.folder / "candidate"
        baseline.mkdir()
        candidate.mkdir()
        settings = ("CMAKE_GENERATOR:INTERNAL=Ninja\nCMAKE_CXX_COMPILER:FILEPATH=/usr/bin/c++\n"
                    "CMAKE_CXX_FLAGS:STRING=\nCMAKE_CXX_FLAGS_RELEASE:STRING=-O3\n"
                    "CMAKE_EXE_LINKER_FLAGS:STRING=\nCMAKE_EXE_LINKER_FLAGS_RELEASE:STRING=\n")
        for build in (baseline, candidate):
            (build / "CMakeCache.txt").write_text(settings, encoding="utf-8")
        compare_build_options(baseline, candidate)
        (candidate / "CMakeCache.txt").write_text(settings.replace("-O3", "-O0"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "CMAKE_CXX_FLAGS_RELEASE"):
            compare_build_options(baseline, candidate)

    def test_probe_package(self):
        package = self.folder / "bin/LuaWAG-Luminosa-ver0.2.1"
        package.mkdir(parents=True)
        (package / "LuaWAG.exe").write_bytes(b"fixture")
        cache = self.folder / "CMakeCache.txt"
        settings = (f"CMAKE_CACHEFILE_DIR:INTERNAL={self.folder.as_posix()}\n"
                    "CMAKE_PROJECT_NAME:STATIC=LuaWAG\nCMAKE_PROJECT_VERSION:STATIC=0.2.1\n"
                    "CMAKE_BUILD_TYPE:STRING=Release\nWAG_DEVTOOLS_TRACE:BOOL=OFF\n")
        cache.write_text(settings + "WAG_DEVTOOLS_PROBE:BOOL=OFF\n", encoding="utf-8")
        self.assertEqual(release_build(package), self.folder)
        cache.write_text(settings + "WAG_DEVTOOLS_PROBE:BOOL=ON\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "WAG_DEVTOOLS_PROBE"):
            release_build(package)


if __name__ == "__main__":
    unittest.main()
