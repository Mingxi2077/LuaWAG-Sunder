import csv
import json
from contextlib import nullcontext
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))
from run_seedgame_render import COLUMNS, PHASES, TOTAL
from seedgame_present import analyze
import run_seedgame_present as collector


FIELDS = ("PROCESS_ID SWAP_CHAIN_ADDRESS PRESENT_START_QPC BETWEEN_DISPLAY_CHANGE UNTIL_DISPLAYED "
          "DISPLAYED_TIME DROPPED_FRAMES PRESENT_MODE PRESENT_RUNTIME APPLICATION").split()


def events(pid, count=TOTAL - 2):
    # A non-machine-default frequency and a start above 2**53 exercise tick arithmetic.
    return [dict(zip(FIELDS, (pid, 0, 2**54 + 50_000*i, 20 if i else "nan", 4,
                              20, 0, 5, 0, "LuaWAG.exe"))) for i in range(count)]


class PresentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "1-seedgame"
        self.folder.mkdir()
        self.path = self.folder / "frame-events.csv"
        self.rows = events(71)
        self.meta = dict(qpc_hz=2_500_000, trace=False, probe=False, middleware_file_version="2.5.1.1")
        self.metadata()

    def metadata(self):
        (self.root / "capture.json").write_text(json.dumps(self.meta))

    def write(self, fields=FIELDS):
        with self.path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(self.rows)

    def read(self):
        self.write()
        return analyze(self.path, 71)

    def test_display_pairs_span_a_drop_and_exclude_both_unpaired_edges(self):
        self.rows[0].update(BETWEEN_DISPLAY_CHANGE=1234, DISPLAYED_TIME=43)
        self.rows[1].update(DROPPED_FRAMES=1, BETWEEN_DISPLAY_CHANGE="nan",
                            UNTIL_DISPLAYED="nan", DISPLAYED_TIME="nan")
        self.rows[2].update(UNTIL_DISPLAYED=7, BETWEEN_DISPLAY_CHANGE=43, DISPLAYED_TIME=17)
        self.rows[3]["BETWEEN_DISPLAY_CHANGE"] = 17
        self.rows[-1]["DISPLAYED_TIME"] = 4321
        r = self.read()
        self.assertEqual((r["presents"], r["displayed"], r["dropped"]), (TOTAL - 2, TOTAL - 3, 1))
        self.assertEqual(r["drop_fraction"], 1/(TOTAL - 2))
        self.assertEqual(r["display_interval_ms"], dict(n=TOTAL - 4, p50=20, p95=20, p99=20, max=43))
        self.assertEqual(r["display_latency_ms"], dict(n=TOTAL - 3, p50=4, p95=4, p99=4, max=7))
        self.assertEqual(r["unpaired_edges_ms"], dict(first_between_display_change=1234, last_displayed_time=4321))
        self.assertEqual(r["chain_scope"], "pid_only")
        self.assertEqual(r["displayed_modes"], {"Composed: Copy with GPU GDI": TOTAL - 3})
        self.assertAlmostEqual(r["pair_check"]["max_qpc_error_ms"], 0)
        json.dumps(r, allow_nan=False)

    def test_nan_edges_and_identifiable_chain(self):
        for row in self.rows:
            row.update(SWAP_CHAIN_ADDRESS=42, PRESENT_RUNTIME=1)
        self.rows[-1]["DISPLAYED_TIME"] = "nan"
        r = self.read()
        self.assertEqual(r["chain_scope"], "swap_chain")
        self.assertEqual(list(r["unpaired_edges_ms"].values()), [None, None])
        self.assertEqual(r["coverage"]["event_span_ms"], 20 * (TOTAL - 3))

    def test_wrong_owner_mixed_chain_and_duplicate_or_reversed_ticks(self):
        for field, value in (("PROCESS_ID", 710), ("APPLICATION", "dwm.exe"), ("APPLICATION", "NotLuaWAG.exe"),
                             ("SWAP_CHAIN_ADDRESS", 12), ("PRESENT_RUNTIME", 1),
                             ("PRESENT_START_QPC", self.rows[4]["PRESENT_START_QPC"]),
                             ("PRESENT_START_QPC", self.rows[3]["PRESENT_START_QPC"])):
            with self.subTest(field=field, value=value):
                old = self.rows[5][field]
                self.rows[5][field] = value
                with self.assertRaises(ValueError):
                    self.read()
                self.rows[5][field] = old

    def test_missing_metrics_or_disagreeing_independent_display_observations(self):
        for field, value in (("DISPLAYED_TIME", "nan"), ("UNTIL_DISPLAYED", "nan"),
                             ("BETWEEN_DISPLAY_CHANGE", "nan"), ("BETWEEN_DISPLAY_CHANGE", 22),
                             ("DISPLAYED_TIME", 21), ("UNTIL_DISPLAYED", 5),
                             ("DROPPED_FRAMES", "nan"), ("PRESENT_MODE", 0)):
            with self.subTest(field=field, value=value):
                old = self.rows[100][field]
                self.rows[100][field] = value
                with self.assertRaises(ValueError):
                    self.read()
                self.rows[100][field] = old

    def test_missing_column_and_invalid_clock_frequency(self):
        self.write(FIELDS[1:])
        with self.assertRaisesRegex(ValueError, "PROCESS_ID"):
            analyze(self.path, 71)
        for hz in (0, -10, True):
            self.meta["qpc_hz"] = hz
            self.metadata()
            with self.assertRaisesRegex(ValueError, "qpc_hz"):
                self.read()

    def test_short_and_overlong_capture(self):
        for n in (18, TOTAL - 3, TOTAL + 3):
            self.rows = events(71, n)
            with self.assertRaisesRegex(ValueError, str(TOTAL)):
                self.read()

    def test_no_display_single_endpoint_and_isolated_interval(self):
        for row in self.rows:
            row.update(DROPPED_FRAMES=1, DISPLAYED_TIME="nan", UNTIL_DISPLAYED="nan", BETWEEN_DISPLAY_CHANGE="nan")
        for shown in range(3):
            if shown:
                self.rows[100+shown].update(DROPPED_FRAMES=0, DISPLAYED_TIME=20, UNTIL_DISPLAYED=3, BETWEEN_DISPLAY_CHANGE=20)
            with self.subTest(shown=shown), self.assertRaisesRegex(ValueError, "display"):
                self.read()

    def make_runs(self):
        package = self.root / "build/bin/LuaWAG-Luminosa-ver0.2.1"
        package.mkdir(parents=True)
        (package / "LuaWAG.exe").write_bytes(b"unit test fixture")
        build = package.parents[1]
        (build / "CMakeCache.txt").write_text(
            f"CMAKE_CACHEFILE_DIR:INTERNAL={build.as_posix()}\nCMAKE_PROJECT_NAME:STATIC=LuaWAG\n"
            "CMAKE_BUILD_TYPE:STRING=Release\nCMAKE_PROJECT_VERSION:STATIC=0.2.1\n"
            "WAG_DEVTOOLS_TRACE:BOOL=OFF\nWAG_DEVTOOLS_PROBE:BOOL=OFF\n", encoding="utf-8")
        self.meta.update(package=str(package), api_version="3.3.0", middleware_file_version="2.5.1.1")
        self.metadata()
        for i, pid in enumerate((71, 92, 113), 1):
            folder = self.root / f"{i}-seedgame"
            (folder / "debug").mkdir(parents=True)
            self.path, self.rows = folder / "frame-events.csv", events(pid)
            for row in self.rows:
                row["PRESENT_START_QPC"] += (i - 1) * 100_000_000
            self.write()
            (folder / "pid.txt").write_text(str(pid))
            (folder / "debug/session.json").write_text(json.dumps(dict(pid=pid, started_at=1000)))
            (folder / "engine.log").write_text(
                "[L1][test][script] seedgame（rep saved frames=360）\n"
                "[L1][test][script] seedgame（rep loaded frames=360 grains=360）\n"
                "[L1][test][script] seedgame-render PASS\n", encoding="utf-8")
            (folder / "stderr.log").write_text("")
            with (folder / "phase.csv").open("w", newline="") as phase, (folder / "perf_log.jsonl").open("w") as perf:
                writer = csv.writer(phase)
                writer.writerow(COLUMNS)
                cycle = frame = 0
                for count, action, mode, *state_override in PHASES:
                    paused = (state_override[0] == "paused") if state_override else mode in ("pause", "replay_pause")
                    for _ in range(count):
                        cycle += 1
                        frame += int(not paused)
                        writer.writerow((cycle, frame, action, mode, "paused" if paused else "normal", 60, 0, 640, 360, 1280, 720))
                        print(json.dumps(dict(session=1000, t=1000+cycle*20, frame=frame, target_fps=60,
                                              frame_ms=1, draw_calls=1)), file=perf)

    def cli(self):
        return subprocess.run([sys.executable, "-B", str(BENCH / "seedgame_present.py"), "--runs", str(self.root)],
                              capture_output=True, text=True)

    def test_three_round_cli_verifies_package_sessions_and_cycle_spans(self):
        self.make_runs()
        cli = self.cli()
        self.assertEqual(cli.returncode, 0, cli.stderr)
        summary = json.loads((self.root / "summary.json").read_text())
        self.assertEqual([r["pid"] for r in summary["runs"]], [71, 92, 113])
        for r in summary["runs"]:
            self.assertEqual(r["validated_cycles"], TOTAL)
            self.assertEqual(r["coverage"]["event_minus_diagnostic_ms"], -40)

    def test_bad_run_or_build_evidence_never_publishes_a_partial_summary(self):
        self.make_runs()
        folder = self.root / "3-seedgame"
        for path, bad, message in ((folder/"pid.txt", "71", "duplicate PID"), (folder/"pid.txt", "114", "session"),
                                   (folder/"engine.log", "", "scenario PASS"), (folder/"stderr.log", "[devtools][probe]", "probe"),
                                   (self.root/"capture.json", json.dumps(dict(self.meta, trace=True)), "trace"),
                                   (self.root/"build/CMakeCache.txt", "", "CMAKE_PROJECT_NAME")):
            with self.subTest(path=path, bad=bad):
                original = path.read_bytes()
                path.write_text(bad)
                cli = self.cli()
                self.assertNotEqual(cli.returncode, 0)
                self.assertIn(message, cli.stderr)
                self.assertFalse((self.root / "summary.json").exists())
                path.write_bytes(original)

    def test_full_count_compressed_timeline(self):
        self.make_runs()
        for i, row in enumerate(self.rows):
            row.update(PRESENT_START_QPC=2**54 + 2500*i, BETWEEN_DISPLAY_CHANGE=1, DISPLAYED_TIME=1)
        self.write()
        cli = self.cli()
        self.assertNotEqual(cli.returncode, 0)
        self.assertIn("span", cli.stderr)

    def formal_manifest(self):
        self.meta.pop("middleware_file_version")
        self.meta.update(capture_version=2, middleware="PresentMonAPI2.dll", runs=[])
        for index, pid in enumerate((71, 92, 113)):
            first = 2**54 + index * 100_000_000
            last = first + (len(self.rows) - 1) * 50_000
            self.meta["runs"].append(dict(pid=pid, events=len(self.rows), prelaunch_qpc=first,
                                          tracking_ready_qpc=first + 1, exit_observed_qpc=last,
                                          last_read_qpc=last + 2 * self.meta["qpc_hz"]))
        self.metadata()
        return self.meta["runs"][0]

    def test_clock_origins_and_last_read_boundary(self):
        run = self.formal_manifest()
        # A submission can precede tracking readiness, and its display can follow observed exit.
        for row in self.rows:
            row["UNTIL_DISPLAYED"] = 2000
        self.assertEqual(self.read()["coverage"]["lifecycle_scope"], "prelaunch_to_last_read")
        for row in self.rows:
            row["UNTIL_DISPLAYED"] += 1000 / self.meta["qpc_hz"]
        with self.assertRaisesRegex(ValueError, "last_read_qpc"):
            self.read()
        for row in self.rows:
            row["UNTIL_DISPLAYED"] = 4
        for shift, bound in ((-1, "prelaunch_qpc"), (1, "exit_observed_qpc")):
            with self.subTest(bound=bound):
                for i, row in enumerate(self.rows):
                    row["PRESENT_START_QPC"] = run["prelaunch_qpc"] + 50_000*i + shift
                with self.assertRaisesRegex(ValueError, bound):
                    self.read()

    def test_manifest_matches_rounds_counts_and_drain(self):
        run = self.formal_manifest()
        for field, bad in (("pid", 777), ("events", TOTAL - 3), ("events", float(TOTAL - 2)),
                           ("prelaunch_qpc", run["tracking_ready_qpc"] + 1),
                           ("tracking_ready_qpc", run["exit_observed_qpc"] + 1),
                           ("last_read_qpc", run["exit_observed_qpc"] - 1),
                           ("last_read_qpc", run["last_read_qpc"] - 1)):
            with self.subTest(field=field, bad=bad):
                old = run[field]
                run[field] = bad
                self.metadata()
                with self.assertRaises(ValueError):
                    self.read()
                run[field] = old
        run.pop("prelaunch_qpc")
        self.metadata()
        with self.assertRaisesRegex(ValueError, "prelaunch_qpc"):
            self.read()
        self.meta["runs"].pop()
        self.metadata()
        with self.assertRaisesRegex(ValueError, "runs"):
            self.read()

    def test_old_captures_keep_only_supported_bounds(self):
        self.assertEqual(self.read()["coverage"]["lifecycle_scope"], "no_run_manifest")
        self.formal_manifest()
        self.meta.pop("capture_version")
        for run in self.meta["runs"]:
            del run["prelaunch_qpc"]
        self.metadata()
        self.assertEqual(self.read()["coverage"]["lifecycle_scope"], "exit_and_last_read")
        for row in self.rows:
            row["PRESENT_START_QPC"] += self.meta["qpc_hz"] * 86400
        with self.assertRaisesRegex(ValueError, "exit_observed_qpc"):
            self.read()

    def test_deleting_formal_manifest_cannot_select_legacy(self):
        self.formal_manifest()
        del self.meta["runs"]
        self.metadata()
        with self.assertRaisesRegex(ValueError, "runs"):
            self.read()
        del self.meta["capture_version"]
        self.metadata()
        with self.assertRaisesRegex(ValueError, "runs"):
            self.read()

    def test_cli_checks_formal_manifest_against_all_three_files(self):
        self.make_runs()
        self.formal_manifest()
        cli = self.cli()
        self.assertEqual(cli.returncode, 0, cli.stderr)
        summary = json.loads((self.root / "summary.json").read_text())
        self.assertEqual([r["coverage"]["lifecycle_scope"] for r in summary["runs"]],
                         ["prelaunch_to_last_read"] * 3)
        for row in self.rows:  # Last round; the relative intervals stay identical.
            row["PRESENT_START_QPC"] += 86400 * self.meta["qpc_hz"]
        self.write()
        cli = self.cli()
        self.assertNotEqual(cli.returncode, 0)
        self.assertIn("3-seedgame", cli.stderr)
        self.assertIn("exit_observed_qpc", cli.stderr)

    def test_collector_samples_each_lower_bound_before_launch_without_a_window(self):
        order = []
        clock = Mock(hz=10_000_000)
        def now():
            order.append("qpc")
            return len(order)
        clock.now.side_effect = now
        def launch(package, folder, observe):
            order.append("launch")
            observe(Mock(pid=100 + len(order)))
        def observed(dll, session, query, game, folder, clock):
            return dict(pid=game.pid, events=TOTAL - 2)
        output = self.root / "captured"
        args = ["capture", "--middleware", "test.dll", "--pipe", "test", "--package",
                str(self.root / "package"), "--out", str(output)]
        with patch.object(sys, "argv", args), patch.multiple(
                collector, launch=launch, observe_process=observed, Windows=lambda: clock,
                release_build=lambda p: p.parent, validate=lambda _: None,
                load_api=lambda _: (None, "3.3.0"), frame_query=lambda *_: nullcontext((None, None))), \
                patch.object(collector.subprocess, "run"):
            collector.main()
        meta = json.loads((output / "capture.json").read_text())
        self.assertEqual(order, ["qpc", "launch"] * 3)
        self.assertEqual(meta["capture_version"], 2)
        self.assertEqual([r["prelaunch_qpc"] for r in meta["runs"]], [1, 3, 5])


if __name__ == "__main__":
    unittest.main()
