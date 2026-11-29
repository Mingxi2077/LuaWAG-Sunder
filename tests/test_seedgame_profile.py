import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from seedgame_profile import STAGES, profile, stage_durations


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


class SeedGamePresentationReportTests(unittest.TestCase):
    def report(self, traced, query_markers=True):
        actions = ("play", "resume_pause", "play", "replay", "replay",
                   "resume_replay_pause", "replay", "replay")
        phases, perf = [], []
        for index, action in enumerate(actions):
            row = dict(action=action, bullets=0)
            if traced:
                for key in ("items", "frame_begin_us", "render_begin_us", "scene_render_us",
                            "ext_logic_us", "main_logic_us", "post_render_hooks_us", "sort_check_us",
                            "sort_us", "batch_us", "submit_us", "present_blit_us", "gpu_ns"):
                    row[key] = 0
                row.update(swap_cpu_us=99 if index % 2 == 0 else 1, gpu_status="ready")
                if query_markers:
                    row.update(blend_query_us=100 - row["swap_cpu_us"], blend_query_location="after_sort")
            phases.append(row)
            perf.append(dict(frame_ms=index + 1, draw_calls=1))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / ("trace.csv" if traced else "stderr.log")).touch()
            with patch("seedgame_profile.validate", return_value=(phases, perf)), patch("seedgame_profile.read_trace"):
                return profile(folder)

    def test_sum_uses_same_cycle_before_quantiles(self):
        result = self.report(traced=True)
        for part in ("replay_before_pause", "replay_after_resume"):
            self.assertEqual(result[part]["cycles"], 2)
            self.assertEqual(result[part]["blend_query_swap_us"], [100, 100])
            self.assertEqual(result[part]["blend_query_us"][1] + result[part]["swap_cpu_us"][1], 198)

    def test_resume_groups_without_query_markers(self):
        for traced in (False, True):
            with self.subTest(traced=traced):
                result = self.report(traced, query_markers=False)
                self.assertEqual(result["play_before_pause"]["frame_ms"], [1, 1])
                self.assertEqual(result["play_after_resume"]["frame_ms"], [3, 3])
                self.assertEqual(result["replay_before_pause"]["frame_ms"], [4, 5])
                self.assertEqual(result["replay_after_resume"]["frame_ms"], [7, 8])
                self.assertNotIn("blend_query_swap_us", result["replay"])


if __name__ == "__main__":
    unittest.main()
