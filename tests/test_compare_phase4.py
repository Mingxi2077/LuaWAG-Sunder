import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from compare_phase4_render import check_geometry, main, validate_plain


class PlainRenderValidationTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Six complete frames, one batch of 2048 quads each; first frame is warmup.
        self.perf = [dict(session=1, frame=i, containers=2048, draw_calls=1, target_fps=60,
                          frame_ms=i/10, t=i*17, light_lights=0,light_commits=0,light_fill_ratio=0)
                     for i in range(1,7)]
        self.scene = [dict(cpu_frame=i, logical_frame=i, output_w=640, output_h=360,
                           frame_w=640, frame_h=360) for i in range(1,7)]
        # The first (unmeasured) inter-frame interval spans a second.
        for row in self.perf[1:]:
            row["t"] += 1000
        self.header = "[L1][1970-01-01T00:00:01.102Z][debug] "
        self.stats = "渲染统计（提交=6 flush=6 顶点=49152 图元=12288）"
        self.rate = "帧率（fps=5.0  每帧=200.000 ms）"
        self.log = self.header + self.rate + "\n" + self.header + self.stats
        self.input = self.path / "render-input.csv"
        self.input.write_text("case,count,z_order\nsmall-shuffled,2048,4133327104\n")

    def validate(self, case="small-shuffled", *, historical=False):
        (self.path / "engine.log").write_text(self.log,encoding="utf-8")
        (self.path / "perf_log.jsonl").write_text("\n".join(json.dumps(r) for r in self.perf),encoding="utf-8")
        with (self.path / "render-fixture.csv").open("w",newline="",encoding="utf-8") as stream:
            writer = csv.DictWriter(stream,self.scene[0].keys())
            writer.writeheader()
            writer.writerows(self.scene)
        return validate_plain(self.path, case, 1, 5, historical=historical)

    def test_measured_interval_excludes_warmup(self):
        result = self.validate()
        self.assertEqual([result[k] for k in ("frame_p50_ms", "frame_p95_ms", "cycle_p50_ms", "cycle_p95_ms")],
                         [.4, .6, 17, 17])
        self.assertEqual((result["covered_cycles_min"], result["covered_cycles_max"]), (6, 6))
        self.assertEqual((result["tail_cycles_min"], result["tail_cycles_max"]), (0, 0))

    def test_sorted_spawn_sequence_cannot_be_labelled_fixed_shuffle(self):
        self.input.write_text("case,count,z_order\nsmall-shuffled,2048,2876507136\n")
        with self.assertRaisesRegex(ValueError, "spawn.*order"):
            self.validate()

    def test_new_run_requires_order_evidence(self):
        self.input.unlink()
        with self.assertRaisesRegex(ValueError, "render-input"):
            self.validate()
        self.assertEqual(self.validate(historical=True)["spawn_order"], "unrecorded")

    def test_native_geometry_source_flush_and_window(self):
        good = self.log
        for bad in (good.replace("[debug] 渲染", "[script] 渲染"),
                    good.replace("flush=6", "flush=0"),
                    good + "\n" + good,
                    good + "\n" + self.header + "帧率（fps=60.0  每帧=16.667 ms）",
                    good + "\n" + self.header + "渲染统计（提交=）",
                    good.replace(".102Z", ".051Z")):
            self.log = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.validate()

    def test_mixed_layer_window_counts_quads_with_varying_draw_calls(self):
        self.input.unlink()
        for index, row in enumerate(self.perf):
            row.update(containers=0, draw_calls=4 + index)
        self.log = self.log.replace(self.stats, "渲染统计（提交=39 flush=39 顶点=101400 图元=25350）")
        self.assertEqual(self.validate("mixed-layer")["covered_cycles_min"], 6)
        self.perf[2]["draw_calls"] += 1
        with self.assertRaisesRegex(ValueError, "submissions"):
            self.validate("mixed-layer")

    def test_unreported_full_second_is_not_a_partial_tail(self):
        self.log = self.log.replace(self.rate, "帧率（fps=2.0  每帧=500.000 ms）")
        self.log = self.log.replace(".102Z", ".051Z").replace("=6 ", "=3 ").replace("49152", "24576").replace("12288", "6144")
        self.perf[-1]["t"] = 2150
        with self.assertRaisesRegex(ValueError, "tail"):
            self.validate()

    def test_impossibly_short_native_window(self):
        # Both periodic lines and all submission counts agree, but only 85 ms elapsed.
        self.perf[0]["t"] += 1000
        with self.assertRaisesRegex(ValueError, "second"):
            self.validate()

    def test_complete_native_rate_and_first_window_mean(self):
        original = self.log
        for rate, error in (("帧率", "frame-rate"), (self.rate + " trailing", "frame-rate"),
                            (self.rate.replace("5.0", "5..0"), "frame-rate"),
                            ("帧率（fps=1000.0  每帧=1.000 ms）", "mean"),
                            (self.rate.replace("200.000", "199.999"), "mean")):
            self.log = original.replace(self.rate, rate)
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, error):
                self.validate()

    def test_later_window_counts_all_its_cycles_and_allows_rounded_zero_fps(self):
        log = []
        for second, rate, count in ((25, "fps=0.0  每帧=25000.000 ms", 2),
                                    (26, "fps=1.0  每帧=1000.000 ms", 1)):
            header = f"[L1][1970-01-01T00:00:{second}.000Z][debug] "
            log.extend([header + f"帧率（{rate}）",
                        header + f"渲染统计（提交={count} flush={count} 顶点={count*4} 图元={count}）"])
        self.assertEqual(check_geometry(log, [0, 25000, 26000], 1, 1)["geometry_windows"], 2)
        log[2] = log[2].replace("1000.000", "500.000")
        with self.assertRaisesRegex(ValueError, "mean"):
            check_geometry(log, [0, 25000, 26000], 1, 1)

    def test_fixed_batches_keyword(self):
        times = [row["t"] for row in self.perf]
        result = check_geometry(self.log.splitlines(), times, batches=1, items=2048)
        self.assertEqual(result["covered_cycles_min"], 6)

    def test_per_frame_batches_follow_native_window_boundaries(self):
        times = [0, 1000, 2000]
        log = []
        for second, submissions, quads in ((1, 7, 16), (2, 5, 8)):
            header = f"[L1][1970-01-01T00:00:0{second}.000Z][debug] "
            log.extend([header + "帧率（fps=1.0  每帧=1000.000 ms）",
                        header + f"渲染统计（提交={submissions} flush={submissions} 顶点={4*quads} 图元={quads}）"])
        self.assertEqual(check_geometry(log, times, batches=[3, 4, 5], items=8)["geometry_windows"], 2)
        # Same total, but one submission has moved into the wrong window.
        with self.assertRaisesRegex(ValueError, "submissions"):
            check_geometry(log, times, batches=[3, 5, 4], items=8)
        with self.assertRaisesRegex(ValueError, "batch count coverage"):
            check_geometry(log, times, batches=[3, 4], items=8)

    def test_empty_frame_clock_tie_reports_bounds(self):
        self.input.write_text("case,count,z_order\nempty,0,0\n")
        for row in self.perf:
            row.update(containers=0, draw_calls=0)
        self.log = self.log.replace(self.stats, "渲染统计（提交=0 flush=0 顶点=0 图元=0）").replace(".102Z", ".085Z")
        self.log = self.log.replace(self.rate, "帧率（fps=3.0  每帧=333.333 ms）")
        result = self.validate("empty")
        self.assertEqual((result["covered_cycles_min"], result["covered_cycles_max"]), (4, 5))
        self.assertEqual((result["tail_cycles_min"], result["tail_cycles_max"]), (1, 2))
        # Three timed cycles at 333.333 ms may cover one second after rounding.
        # At 250 ms only the later of the tied boundaries remains possible.
        original = self.log
        self.log = original.replace("3.0  每帧=333.333", "4.0  每帧=250.000")
        result = self.validate("empty")
        self.assertEqual((result["covered_cycles_min"], result["covered_cycles_max"]), (5, 5))
        self.log = self.log.replace("250.000", "249.999")
        with self.assertRaisesRegex(ValueError, "mean"):
            self.validate("empty")
        self.log = original
        # No geometry to count. A missing first reporting period must still be detected.
        for row in self.perf[3:]:
            row["t"] += 1100
        self.log = self.log.replace("01.085Z", "02.202Z")
        with self.assertRaisesRegex(ValueError, "missing"):
            self.validate("empty")

    def test_validate_both_builds_before_launch(self):
        def package(build, version, probe):
            path = build / "bin" / ("LuaWAG-Luminosa-ver" + version)
            path.mkdir(parents=True)
            (path / "LuaWAG.exe").write_bytes(b"test")
            (build / "CMakeCache.txt").write_text(
                f"CMAKE_CACHEFILE_DIR:INTERNAL={build.as_posix()}\nCMAKE_PROJECT_NAME:STATIC=LuaWAG\n"
                f"CMAKE_PROJECT_VERSION:STATIC={version}\nCMAKE_BUILD_TYPE:STRING=Release\n"
                f"WAG_DEVTOOLS_TRACE:BOOL=OFF\nWAG_DEVTOOLS_PROBE:BOOL={probe}\n", encoding="utf-8")
            return path
        base = package(self.path / "base", "0.2.0", "OFF")
        for i, (version, probe, reason) in enumerate((("0.2.0", "ON", "PROBE"), ("0.3.0", "OFF", "version"))):
            cand = package(self.path / str(i), version, probe)
            args = ["compare", "--baseline", str(base), "--candidate", str(cand), "--out", str(self.path / "out")]
            with self.subTest(reason=reason), patch.object(sys, "argv", args), \
                    patch("compare_phase4_render.launch", side_effect=AssertionError("reached launch")), \
                    self.assertRaisesRegex(ValueError, reason):
                main()
            self.assertFalse((self.path / "out").exists())

    def test_trace_build_is_rejected(self):
        (self.path / "trace.csv").write_text("",encoding="utf-8")
        with self.assertRaises(ValueError): self.validate()

    def test_same_batch_count_cannot_hide_missing_vertices(self):
        self.log = self.log.replace("49152", "49128").replace("12288", "12282")
        with self.assertRaises(ValueError): self.validate()

    def test_absent_statistics_is_not_accepted(self):
        self.log = "[L1] started\n"
        with self.assertRaises(ValueError): self.validate()

    def test_incomplete_frames_is_rejected(self):
        self.perf.pop()
        with self.assertRaises(ValueError): self.validate()

    def test_invalid_frame_time_is_rejected(self):
        self.perf[2]["frame_ms"] = float("nan")
        with self.assertRaises(ValueError): self.validate()

    def test_wrong_geometry_is_rejected(self):
        self.scene[3]["frame_w"] = 320
        with self.assertRaises(ValueError): self.validate()

    def test_mixed_sessions_is_rejected(self):
        self.perf[3]["session"] = 2
        with self.assertRaises(ValueError): self.validate()

    def test_backwards_wall_clock_is_rejected(self):
        self.perf[3]["t"] = 0
        with self.assertRaises(ValueError): self.validate()

    def test_missing_light_work_is_rejected(self):
        self.input.write_text("case,count,z_order\nlight-bands,0,0\n")
        self.log = self.log.replace("提交=6 flush=6 顶点=49152 图元=12288", "提交=18 flush=18 顶点=72 图元=18")
        for row in self.perf:
            row.update(containers=0,draw_calls=3)
        with self.assertRaises(ValueError): self.validate("light-bands")

    def test_nonlight_workload_cannot_hide_extra_light_work(self):
        self.perf[3]["light_commits"] = 1
        with self.assertRaises(ValueError): self.validate()


if __name__ == "__main__":
    unittest.main()
