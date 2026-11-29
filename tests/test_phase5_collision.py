import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from run_phase5_collision import Case, ROOT, build_identity, main, ordered_hits, read_csv, validate, workload


class CollisionWorkloadTests(unittest.TestCase):
    def test_pool_side_table_order_and_group_orientation(self):
        # Spawn ordinals A B C D; two striped pools are visited A C, then B D.
        case = Case(1, 2, 1, "mixed", "multi")
        self.assertEqual(ordered_hits(case, "forward"), [(1, 3), (1, 2), (4, 3)])
        self.assertEqual(ordered_hits(case, "reverse"), [(3, 1), (2, 1), (3, 4)])
        self.assertEqual(ordered_hits(case, "one"), [(1, 3), (1, 2)])

    def test_separate_tiles_and_local_density(self):
        for shape, per_tile in (("mixed", 12), ("points", 0)):
            case = Case(6, 2, 2, shape, "multi")
            hits = ordered_hits(case, "forward")
            self.assertEqual(len(hits), 3 * per_tile)
            self.assertTrue(all((a-1)//8 == (b-1)//8 for a, b in hits))

    def test_pair_scans_count_both_groups_in_each_occupied_cell(self):
        # Two quartets per tile, three tiles. Mixed spans overlap in both cells.
        for shape, unique, filtered, hits in (("mixed", 84, 48, 36), ("points", 36, 24, 0)):
            with self.subTest(shape=shape):
                case = Case(6, 2, 2, shape, "pair")
                pair = workload(case, "pair")
                self.assertEqual((pair["public_candidates"], pair["work"]["forward"]),
                                 (unique, (filtered, hits)))
                multi = workload(case, "multi")
                self.assertEqual(multi["public_candidates"], 24 + 2*unique)
                self.assertEqual(multi["work"]["forward"], (unique, hits))
                self.assertEqual(multi["work"]["reverse"], (unique, hits))

    def fixture(self, dest):
        case = Case(1, 1, 1, "mixed", "multi")
        (dest / "engine.log").write_text("[L1][time][main] LuaWAG 启动\n"
                                         "[L1][time][main] 诊断导出已开启（--diagnostics）\n"
                                         "[L1][time][engine] 引擎关闭\n", encoding="utf-8")
        (dest / "stderr.log").write_bytes(b"")
        (dest / "pools.csv").write_text("pool,live\n1,4\n")
        (dest / "ordered-hits.csv").write_text(
            "request,left,right\nforward,1,2\nforward,1,3\nforward,4,3\n"
            "reverse,2,1\nreverse,3,1\nreverse,3,4\none,1,2\none,1,3\n")
        (dest / "collision.csv").write_text(
            "cpu_frame,logical_frame,observed_ext,phase,action,requests,items,candidates,hits,ms,forward,reverse,one\n"
            "1,1,2,proof,multi,3,4,16,8,0.7,3,3,2\n"
            "2,2,3,warmup,multi,3,4,16,8,0.9,3,3,2\n"
            "3,3,4,sample,multi,3,4,16,8,0.2,3,3,2\n")
        perf = [dict(frame=i, containers=4, frame_ms=t, draw_calls=0)
                for i, t in enumerate([2.0, 3.0, 1.5, 5.0], 1)]
        (dest / "perf_log.jsonl").write_text("".join(json.dumps(p) + "\n" for p in perf))
        return case

    def test_frame_interval_and_release_without_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            case = self.fixture(dest)
            report = validate(dest, case, 1, 1)
            self.assertEqual((report["frame_ms_p95"], report["collision_ms_p50"]), (1.5, 0.2))
            self.assertEqual(report["expected_unique_candidates"], 6)
            with (dest / "frames.csv").open() as stream:
                self.assertEqual([r["phase"] for r in csv.DictReader(stream)],
                                 ["proof", "warmup", "sample", "readout"])
            with self.assertRaisesRegex(ValueError, "trace"):
                validate(dest, case, 1, 1, require_trace=True)

    def test_release_collision_time_fits_its_rounded_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            case = self.fixture(dest)
            path = dest / "collision.csv"
            original = path.read_text()
            # Sample cycle 3 reports 1.500 ms; its stats are read at Ext cycle 4.
            for public_ms, valid in (("1.500499000", True), ("1.500501000", True),
                                     ("1.500501001", False), ("2.500000000", False)):
                with self.subTest(public_ms=public_ms):
                    path.write_text(original.replace(",0.2,3,3,2", f",{public_ms},3,3,2"))
                    if valid:
                        self.assertEqual(validate(dest, case, 1, 1)["collision_ms_p50"], float(public_ms))
                    else:
                        with self.assertRaisesRegex(ValueError, "sample cycle 3.*frame"):
                            validate(dest, case, 1, 1)

    def test_same_counts_cannot_hide_wrong_order_or_skipped_traversal(self):
        changes = [
            ("ordered-hits.csv", "forward,1,2\nforward,1,3", "forward,1,3\nforward,1,2"),
            ("collision.csv", "4,16,8", "4,10,8"),
            ("collision.csv", "0.2,3,3,2", "0.2,2,3,3"),
            ("collision.csv", "3,3,4,sample", "3,3,3,sample"),
            ("pools.csv", "1,4", "1,3"),
        ]
        for name, old, new in changes:
            with self.subTest(name=name, old=old), tempfile.TemporaryDirectory() as folder:
                dest = Path(folder)
                case = self.fixture(dest)
                path = dest / name
                path.write_text(path.read_text().replace(old, new))
                with self.assertRaises(ValueError):
                    validate(dest, case, 1, 1)

    def write_trace(self, dest, durations_ms, grid=6, unique=6, reverse_group=0x0201, *, single_scans=None):
        # Multi deliberately delivers in a different order than registration.
        requests = ((5030, 0x0102, unique, 3), (5031, 2, 4, 2), (5030, reverse_group, unique, 3))
        if single_scans is not None:
            requests = ((5030, 0x0102, single_scans, 3),)
        with (dest / "trace.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("t_ns", "frame", "stage", "kind", "domain", "a", "b"))
            start = 0
            for cycle, elapsed_ms in enumerate([*durations_ms, 0], 1):
                elapsed = round(elapsed_ms * 1_000_000)  # trace.csv stores t_ns.
                events = [(5000, cycle), (5001, len(requests) if elapsed else 0)]
                if elapsed:
                    events += [(5010, 1), (5011, 4), (5012, grid), (5020, 0), (5021, unique)]
                    for tag, group, scans, hits in requests:
                        events += [(tag, group), (5032, scans), (5040, hits), (5041, 0)]
                events.append((5003, 0))
                writer.writerow((start, cycle, "main_logic", "enter", "core", 6, 0))
                for i, (tag, value) in enumerate(events, 1):
                    # Place the expensive work inside rebuild, between its two marks.
                    stamp = start + i + (elapsed - len(events) + 3 if elapsed and i >= 4 else 0)
                    writer.writerow((stamp, cycle, "main_logic", "event", "collide", tag, value))
                start += elapsed + 100
                writer.writerow((start, cycle, "main_logic", "exit", "core", 6, 0))
        self.trace_dump_log(dest)

    def test_single_pair_checks_public_candidates_and_physical_visits_independently(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            case = self.fixture(dest)._replace(action="pair")
            proof = dest / "ordered-hits.csv"
            proof.write_text(proof.read_text().split("reverse,")[0])
            stats = dest / "collision.csv"
            rows = stats.read_text().replace(",multi,3,4,16,8,", ",pair,1,4,6,3,").replace(",3,3,2\n", ",3,-1,-1\n")
            stats.write_text(rows)
            self.write_trace(dest, [0.7, 0.9, 0.2], single_scans=4)
            report = validate(dest, case, 1, 1, require_trace=True)
            self.assertEqual((report["expected_public_candidates"], report["expected_request_scans"]), (6, 4))
            stats.write_text(rows.replace(",pair,1,4,6,3,", ",pair,1,4,4,3,"))
            with self.assertRaisesRegex(ValueError, "Lua stats"):
                validate(dest, case, 1, 1, require_trace=True)
            stats.write_text(rows)
            self.write_trace(dest, [0.7, 0.9, 0.2], single_scans=6)
            with self.assertRaisesRegex(ValueError, "trace requests"):
                validate(dest, case, 1, 1, require_trace=True)

    def test_trace_grid_and_named_requests_have_independent_expectations(self):
        for grid, unique, reverse_group, valid in ((6, 6, 0x0201, True), (4, 6, 0x0201, False),
                                                   (6, 5, 0x0201, False), (6, 6, 0x0102, False)):
            with self.subTest(grid=grid, unique=unique, group=reverse_group), tempfile.TemporaryDirectory() as folder:
                dest = Path(folder)
                case = self.fixture(dest)
                self.write_trace(dest, [0.7, 0.9, 0.2], grid, unique, reverse_group)
                if valid:
                    self.assertEqual(validate(dest, case, 1, 1, require_trace=True)["trace"], "collision")
                    self.trace_dump_log(dest, dropped=2)
                    with self.assertRaisesRegex(ValueError, "dropped"):
                        validate(dest, case, 1, 1, require_trace=True)
                    self.trace_dump_log(dest, extra=1)
                    with self.assertRaisesRegex(ValueError, "records"):
                        validate(dest, case, 1, 1, require_trace=True)
                    (dest / "stderr.log").write_text("")
                    with self.assertRaisesRegex(ValueError, "stderr.log"):
                        validate(dest, case, 1, 1, require_trace=True)
                else:
                    with self.assertRaises(ValueError):
                        validate(dest, case, 1, 1, require_trace=True)

    def test_shift_public_ms_within_cycles_8_to_31_preserves_quantiles_but_breaks_envelope(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            case = self.fixture(dest)
            base = next(read_csv(dest / "collision.csv"))
            rows = []
            perf = []
            for cycle in range(1, 33):
                perf.append(json.dumps(dict(frame=cycle, containers=4, draw_calls=0, frame_ms=40)))
                if cycle < 32:
                    phase = "proof" if cycle == 1 else "warmup" if cycle < 8 else "sample"
                    rows.append(dict(base, phase=phase, cpu_frame=cycle, logical_frame=cycle,
                                     observed_ext=cycle+1, ms=cycle))
            (dest / "perf_log.jsonl").write_text("\n".join(perf))
            self.write_trace(dest, range(1, 32))
            with patch("run_phase5_collision.read_csv",
                       side_effect=lambda p: iter(rows) if p.name == "collision.csv" else read_csv(p)):
                validate(dest, case, 6, 24, require_trace=True)
                times = [r["ms"] for r in rows[7:31]]
                for r, shifted in zip(rows[7:31], times[1:] + times[:1], strict=True):
                    r["ms"] = shifted
                with self.assertRaisesRegex(ValueError, "8"):
                    validate(dest, case, 6, 24, require_trace=True)

    @staticmethod
    def trace_dump_log(dest, dropped=0, extra=0):
        count = len((dest / "trace.csv").read_text().splitlines()) - 1 + extra
        (dest / "stderr.log").write_text(
            f"[devtools][trace] 已写 trace.csv（{count} 条，环满丢弃 {dropped} 条）\n", encoding="utf-8")

    def test_no_request_clears_previous_action_with_zero_warmup(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            case = self.fixture(dest)._replace(action="none")
            path = dest / "ordered-hits.csv"
            path.write_text(path.read_text().split("reverse,")[0])
            path = dest / "collision.csv"
            path.write_text(path.read_text().splitlines()[0] + "\n"
                            "1,1,2,proof,pair,1,4,6,3,1,3,-1,-1\n"
                            "2,2,3,sample,none,0,0,0,0,0,-1,-1,-1\n"
                            "3,3,4,sample,none,0,0,0,0,0,-1,-1,-1\n")
            self.assertEqual(validate(dest, case, 0, 2)["collision_ms_p95"], 0)
            path.write_text(path.read_text().replace("0,0,0,0,0,-1", "0,0,0,0,1,-1"))
            with self.assertRaisesRegex(ValueError, "empty settlement"):
                validate(dest, case, 0, 2)

    def test_legacy_trace_cannot_pass_either_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            case = self.fixture(dest)
            header = "t_ns,frame,stage,kind,domain,a,b\n"
            stages = "".join(f"{i*10+j},{i},main_logic,{kind},core,6,0\n"
                             for i in range(1, 5) for j, kind in enumerate(("enter", "exit")))
            path = dest / "trace.csv"
            path.write_text(header + stages)
            self.trace_dump_log(dest)
            for required in (False, True):
                with self.subTest(required=required), self.assertRaisesRegex(ValueError, "trace"):
                    validate(dest, case, 1, 1, require_trace=required)

    def test_mode_is_bound_to_owning_release_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            package = build / "bin/LuaWAG-Luminosa-ver0.2.0"
            package.mkdir(parents=True)
            exe = package / "LuaWAG.exe"
            cache = build / "CMakeCache.txt"
            for trace in (False, True):
                binary = b"exe:" + (b"WAG_TRACE_CSV" if trace else b"plain")
                config = (f"CMAKE_CACHEFILE_DIR:INTERNAL={build.as_posix()}\n"
                          f"CMAKE_HOME_DIRECTORY:INTERNAL={ROOT.as_posix()}\n"
                          "CMAKE_PROJECT_NAME:STATIC=LuaWAG\nCMAKE_PROJECT_VERSION:STATIC=0.2.0\n"
                          f"WAG_DEVTOOLS_TRACE:BOOL={'ON' if trace else 'OFF'}\n"
                          "WAG_DEVTOOLS_PROBE:BOOL=OFF\nCMAKE_BUILD_TYPE:STRING=Release\n")
                cache.write_text(config, encoding="utf-8")
                exe.write_bytes(binary)
                ident = build_identity(package, trace)
                self.assertEqual(ident["package"], str(package.resolve()))
                self.assertEqual(ident["cmake"]["WAG_DEVTOOLS_TRACE"], "ON" if trace else "OFF")
                for wrong_cache, wrong_binary in (
                    (config.replace("PROBE:BOOL=OFF", "PROBE:BOOL=ON"), binary),
                    (config.replace("TYPE:STRING=Release", "TYPE:STRING=Debug"), binary),
                    (config.replace(ROOT.as_posix(), build.as_posix()), binary),
                    (config, binary + b"WAG_PROBE_EVERY"),
                    (config, b"plain" if trace else b"WAG_TRACE_CSV"),
                ):
                    cache.write_text(wrong_cache, encoding="utf-8")
                    exe.write_bytes(wrong_binary)
                    args = ["bench", "--package", str(package), "--out", str(build/"out")]
                    with self.subTest(trace=trace, wrong_cache=wrong_cache, wrong_binary=wrong_binary), \
                            patch.object(sys, "argv", args + (["--require-trace"] if trace else [])), \
                            patch("run_phase5_collision.launch") as launch, self.assertRaises(ValueError):
                        main()
                    launch.assert_not_called()
                    self.assertFalse((build / "out").exists())


if __name__ == "__main__":
    unittest.main()
