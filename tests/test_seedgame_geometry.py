import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from seedgame_geometry import validate_geometry


class SeedGameGeometryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.samples = [
            dict(cpu_frame=1, batches=2, items=5, upload_bytes=540),
            dict(cpu_frame=2, batches=1, items=3, upload_bytes=324),
            dict(cpu_frame=3, batches=3, items=7, upload_bytes=756),
            dict(cpu_frame=4, batches=1, items=2, upload_bytes=216),
        ]
        self.draws = [2, 1, 3, 1]
        self.times = [0, 1000, 2000, 2500]
        self.emitted = [1000, 2000, 3000]
        self.windows = ["提交=3 flush=3 顶点=32 图元=8", "提交=3 flush=3 顶点=28 图元=7"]

    def validate(self, *, omit_stats=(), omit_pairs=(), timed_counts=None):
        perf = (json.dumps({"draw_calls": n, "t": t}) for n, t in zip(self.draws, self.times))
        (self.folder / "perf_log.jsonl").write_text("\n".join(perf), encoding="utf-8")
        log = []
        for i, (ms, row) in enumerate(zip(self.emitted, self.windows)):
            if i in omit_pairs:
                continue
            stamp = datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds")
            prefix = f"[L1][{stamp.replace('+00:00', 'Z')}][debug] "
            elapsed = ms - (self.emitted[i - 1] if i else self.times[0])
            mean = elapsed / (timed_counts[i] if timed_counts else 1)
            log.append(prefix + f"帧率（fps={1000 / mean:.1f}  每帧={mean:.3f} ms）")
            if i not in omit_stats:
                log.append(prefix + f"渲染统计（{row}）")
        (self.folder / "engine.log").write_text("\n".join(log), encoding="utf-8-sig")
        return validate_geometry(self.folder, self.samples)

    def test_variable_windows_and_unreported_tail(self):
        self.assertEqual(self.validate(), dict(windows=2, covered_cycles=3, tail_cycles=1))
        self.windows.append("提交=1 flush=1 顶点=8 图元=2")
        self.times[-1] = 3000
        self.assertEqual(self.validate(), dict(windows=3, covered_cycles=4, tail_cycles=0))

    def test_geometry_stamp_belongs_to_the_same_closing_cycle_as_fps(self):
        self.times[2] = 2100
        self.emitted[:2] = [1100, 2100]
        expected = self.validate()
        log = self.folder / "engine.log"
        original = log.read_text(encoding="utf-8-sig").splitlines()

        def replay(geometry_stamp):
            lines = original.copy()
            lines[1] = lines[1].replace("00:00:01.100Z", geometry_stamp)
            log.write_text("\n".join(lines), encoding="utf-8")
            return validate_geometry(self.folder, self.samples)

        for stamp in ("00:00:01.099Z", "00:00:02.101Z", "00:20:01.100Z"):
            with self.subTest(stamp=stamp), self.assertRaisesRegex(ValueError, "geometry timestamp"):
                replay(stamp)
        self.assertEqual(replay("00:00:01.101Z"), expected)
        self.assertEqual(replay("00:00:02.100Z"), expected)

    def test_missing_one_or_more_native_statistics(self):
        self.times[-1] = 3000
        self.windows.append("提交=1 flush=1 顶点=8 图元=2")
        for missing in ((1,), (2,), (1, 2)):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "missing"):
                self.validate(omit_stats=missing)

    def test_entire_trailing_pair_deleted(self):
        self.times[-1] = self.emitted[2] = 3010
        self.windows.append("提交=1 flush=1 顶点=8 图元=2")
        for missing in ((2,), (1, 2)):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "window"):
                self.validate(omit_pairs=missing)

    def test_missing_interior_pair_with_identical_geometry(self):
        self.samples = [dict(cpu_frame=i+1, batches=1, items=1, upload_bytes=108) for i in range(5)]
        self.draws = [1] * 5
        self.times = [0, 1000, 2010, 3020, 3500]
        self.emitted = self.times[1:4]
        self.windows = ["提交=2 flush=2 顶点=8 图元=2"] + ["提交=1 flush=1 顶点=4 图元=1"] * 2
        self.assertEqual(self.validate()["windows"], 3)
        with self.assertRaisesRegex(ValueError, "window"):
            self.validate(omit_pairs=(1,))

    def test_slow_closing_cycle_and_fast_partial_tail(self):
        # A long stall produces one window on the next poll, even after several seconds.
        self.times[1:] = [8000, 14000, 14000]
        self.emitted[:2] = self.times[1:3]
        for i in range(1, 121):
            self.draws.append(1)
            self.samples.append(dict(cpu_frame=4+i, batches=1, items=1, upload_bytes=108))
            self.times.append(14000 + i*8)
        self.assertEqual(self.validate()["tail_cycles"], 121)

    def test_millisecond_rounding_preserves_a_subsecond_tail(self):
        # A poll at 2000.9 ms and a final poll at 3000.1 ms truncate to stamps 1000 ms apart.
        self.times[-1] = 3000
        self.assertEqual(self.validate()["tail_cycles"], 1)

    def test_native_period_uses_rounded_mean_and_excludes_epoch_initialization(self):
        self.windows = ["提交=7 flush=7 顶点=68 图元=17"]
        self.times = [0, 300, 650, 1000]
        self.emitted = [1000]
        # Three timed cycles give a printed 333.333 ms mean.
        self.assertEqual(self.validate(timed_counts=[3])["covered_cycles"], 4)
        self.emitted[-1] = self.times[-1] = 900
        with self.assertRaisesRegex(ValueError, "period"):
            self.validate(timed_counts=[3])
        log = self.folder / "engine.log"
        log.write_text(log.read_text(encoding="utf-8-sig").replace("300.000 ms", "333.333 ms"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "period"):
            validate_geometry(self.folder, self.samples)

    def test_missing_quad_at_same_batch_count(self):
        self.windows[1] = "提交=3 flush=3 顶点=24 图元=6"
        with self.assertRaisesRegex(ValueError, "cycles 3-3"):
            self.validate()

    def test_boundary_inside_cycle_or_past_end(self):
        for batches in (0, 1, 8):
            with self.subTest(batches=batches):
                self.windows[0] = f"提交={batches} flush={batches} 顶点=32 图元=8"
                with self.assertRaisesRegex(ValueError, "boundary"):
                    self.validate()

    def test_same_window_submissions_but_different_cycles(self):
        self.draws[:2] = [1, 2]
        with self.assertRaisesRegex(ValueError, "cycle 1"):
            self.validate()

    def test_zero_batch_or_incomplete_capture(self):
        self.draws.pop()
        with self.assertRaisesRegex(ValueError, "cycle count"):
            self.validate()
        self.draws.append(0)
        self.samples[-1]["batches"] = 0
        with self.assertRaisesRegex(ValueError, "cycle 4"):
            self.validate()

    def test_upload_size_checked_even_in_unreported_tail(self):
        self.samples[-1]["upload_bytes"] = 156  # Two triangles.
        with self.assertRaisesRegex(ValueError, "quad"):
            self.validate()

    def test_native_non_quad_and_wrong_flush_count(self):
        for row, error in [("提交=3 flush=3 顶点=31 图元=8", "quad"),
                           ("提交=3 flush=2 顶点=32 图元=8", "flush")]:
            with self.subTest(row=row):
                self.windows[0] = row
                with self.assertRaisesRegex(ValueError, error):
                    self.validate()

    def test_missing_or_malformed_native_window(self):
        self.windows = []
        with self.assertRaisesRegex(ValueError, "missing"):
            self.validate()
        self.windows = ["提交=3 flush=3 顶点=32 图元=8", "提交=3 flush=3"]
        with self.assertRaisesRegex(ValueError, "malformed"):
            self.validate()


if __name__ == "__main__":
    unittest.main()
