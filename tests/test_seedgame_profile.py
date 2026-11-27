import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from seedgame_profile import STAGES, stage_durations


class SeedGameStageTests(unittest.TestCase):
    def setUp(self):
        self.events, self.samples = [], []
        # Two different active render cycles share the paused logical frame.
        for source, previous in ((1, 0), (2, 1)):
            self.samples.append(dict(cpu_frame=source, logical_frame=1))
            for stage_id, stage in enumerate(STAGES, 1):
                frame = previous if stage == "frame_begin" else 1
                self.emit(stage, "enter", stage_id, 0, frame)
                if stage == "render_begin":
                    self.emit("-", "event", 4000, source, frame)
                if stage == "present":
                    self.emit(stage, "mark", 4061, 0, frame)
                    self.emit(stage, "mark", 4062, 0, frame)
                    self.emit(stage, "event", 4001, source, frame)
                self.emit(stage, "exit", stage_id, 0, frame)
                if stage == "ext_render_end":
                    self.emit("-", "mark", 0xE0F0, 0, frame)

    def emit(self, stage, kind, tag, value, frame):
        self.events.append(dict(stage=stage, kind=kind, domain="draw" if kind == "event" else "core",
                                a=tag, b=value, frame=frame,
                                t_ns=len(self.events)*1000))

    def read(self):
        return stage_durations(self.events, self.samples)

    def test_two_paused_cycles_each_keep_their_query(self):
        self.assertEqual([r["blend_query_us"] for r in self.read()], [1.0, 1.0])

    def test_repeated_logical_id_cannot_hide_wrong_source_cycle(self):
        next(r for r in self.events if r["a"] == 4000)["b"] = 2
        with self.assertRaises(ValueError):
            self.read()

    def test_first_stage_uses_previous_logical_frame(self):
        self.events[0]["frame"] = 1
        with self.assertRaises(ValueError):
            self.read()

    def test_missing_end_marker_is_rejected(self):
        self.events.remove(next(r for r in self.events if r["a"] == 4062))
        with self.assertRaises(ValueError):
            self.read()

    def test_early_query_after_flush_cannot_pass_at_equal_timestamps(self):
        for r in self.events:
            r["t_ns"] = 1000
            if r["a"] in (4061, 4062):
                r.update(a=r["a"]+2, stage="-")
        with self.assertRaises(ValueError):
            self.read()

    def test_wrong_query_domain_or_logic_frame_is_rejected(self):
        mark = next(r for r in self.events if r["a"] == 4061)
        for field, bad in (("domain", "draw"), ("frame", 8)):
            with self.subTest(field=field):
                old, mark[field] = mark[field], bad
                with self.assertRaises(ValueError):
                    self.read()
                mark[field] = old

    def test_stage_pair_missing_from_one_cycle_is_rejected(self):
        self.events.pop()
        with self.assertRaises(ValueError):
            self.read()

    def test_old_traces_omit_unavailable_query_timing(self):
        self.events = [r for r in self.events if r["kind"] != "mark"]
        self.assertTrue(all("blend_query_us" not in r for r in self.read()))

    def test_query_is_between_sort_and_emit_even_when_clock_ticks_coincide(self):
        self.events = [r for r in self.events if r["a"] not in (4061, 4062)]
        for index in reversed([i for i, r in enumerate(self.events) if r["a"] == 0xE0F0]):
            boundary = self.events[index]
            self.events[index+1:index+1] = [dict(boundary, a=tag) for tag in (4067,4065,4066,4068)]
        self.assertEqual([r["blend_query_location"] for r in self.read()], ["after_sort", "after_sort"])
        begin = next(i for i, r in enumerate(self.events) if r["a"] == 4065)
        self.events[begin-1], self.events[begin] = self.events[begin], self.events[begin-1]
        with self.assertRaises(ValueError):
            self.read()

    def test_new_format_boundaries_cannot_hide_missing_queries(self):
        for r in self.events:
            if r["a"] in (4061, 4062):
                r.update(a=r["a"]+6, stage="-")
        with self.assertRaises(ValueError):
            self.read()


if __name__ == "__main__":
    unittest.main()
