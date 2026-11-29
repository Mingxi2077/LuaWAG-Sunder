import csv
import io
import math
import sys
import unittest
from pathlib import Path

from bench.collision_trace import summarize, validate_settlement_time, write_csv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from render_trace import summarize as render_samples
from seedgame_profile import STAGES, stage_durations


def cycle(cpu, frame, events):
    """CSV shape and tag numbers are the producer/consumer interface."""
    def row(time, kind, domain, tag, value):
        return dict(t_ns=str(cpu * 1000 + time), frame=str(frame), stage="main_logic",
                    kind=kind, domain=domain, a=str(tag), b=str(value))

    return [row(0, "enter", "core", 6, 0), row(1, "event", "collide", 5000, cpu),
            *(row(time, "event", "collide", tag, value) for time, tag, value in events),
            row(999, "exit", "core", 6, 0)]


class CollisionTraceTests(unittest.TestCase):
    def test_shared_grid_and_disjoint_query_callback_spans(self):
        # The first check_one precedes candidate generation. The last two pair
        # requests both visit the same three unique pairs.
        rows = cycle(12, 1, [
            (5, 5001, 3), (10, 5010, 1), (30, 5011, 4), (31, 5012, 10),
            (40, 5031, 8), (50, 5032, 4), (52, 5040, 1), (66, 5041, 0),
            (70, 5020, 0), (100, 5021, 3),
            (102, 5030, 0x0102), (120, 5032, 3), (122, 5040, 2), (140, 5041, 0),
            (150, 5030, 0x0203), (159, 5032, 3), (161, 5040, 0), (166, 5041, 0),
            (170, 5003, 0)])
        sample, = summarize(iter(rows))
        self.assertEqual((sample["path"], sample["items"], sample["grid_entries"],
                          sample["unique_candidates"], sample["request_scans"], sample["hits"]),
                         ("pair", 4, 10, 3, 10, 3))
        self.assertEqual((sample["settle_ns"], sample["rebuild_ns"], sample["candidate_ns"]),
                         (165, 20, 30))
        self.assertEqual([(r["kind"], r["group_a"], r["group_b"], r["scans"], r["hits"],
                           r["query_ns"], r["callback_ns"]) for r in sample["requests"]],
                         [("check_one", None, 8, 4, 1, 10, 14), ("pair", 1, 2, 3, 2, 18, 18),
                          ("pair", 2, 3, 3, 0, 9, 5)])
        # Disjoint stages total 124 ns, enclosed by 165 ns of Main settlement.
        for ms in ("0.000124000", 0.000165):
            self.assertIsNone(validate_settlement_time(sample, ms))
        for ms in ("0.000123999", "0.000165001"):
            with self.subTest(ms=ms), self.assertRaises(ValueError):
                validate_settlement_time(sample, ms)

    def test_repeated_and_reset_labels_empty_pause_and_stale_source(self):
        empty = [(15, 5001, 0), (16, 5003, 0)]
        rows = cycle(7, 9, empty) + cycle(8, 9, [(12, 5002, 2), (25, 5003, 0)])
        rows += cycle(9, 9, [(12, 5002, 0), (14, 5003, 0)])
        rows += cycle(10, 1, [(5, 5001, 1), (11, 5010, 0), (16, 5011, 2), (17, 5012, 0),
                              (19, 5031, 4), (27, 5032, 0), (29, 5040, 0), (32, 5041, 0),
                              (40, 5003, 0)])
        samples = summarize(rows)
        self.assertEqual([(s["cpu_frame"], s["logical_frame"], s["path"]) for s in samples],
                         [(7, 9, "empty"), (8, 9, "pause_drop"), (9, 9, "pause_drop"),
                          (10, 1, "check_one")])
        self.assertEqual(samples[0]["hits"], 0)
        self.assertIsNone(samples[0]["rebuild_ns"])
        self.assertEqual([s["dropped_requests"] for s in samples[1:3]], [2, 0])
        for sample in samples[1:3]:
            self.assertIsNone(sample["settle_ns"])
            self.assertIsNone(sample["hits"])
            self.assertEqual(sample["requests"], [])
        one = samples[-1]
        self.assertEqual((one["items"], one["grid_entries"], one["request_scans"]), (2, 0, 0))
        self.assertIsNone(one["candidate_ns"])
        self.assertEqual(one["requests"][0]["callback_ns"], 3)

    def test_empty_candidate_generation_is_measured(self):
        rows = cycle(1, 1, [(2, 5001, 1), (3, 5010, 1), (4, 5011, 0), (5, 5012, 0),
                            (6, 5020, 0), (7, 5021, 0), (8, 5030, 0x0102), (9, 5032, 0),
                            (10, 5040, 0), (11, 5041, 0), (12, 5003, 0)])
        sample, = summarize(rows)
        self.assertEqual((sample["candidate_ns"], sample["unique_candidates"]), (1, 0))

    def test_only_a_lone_pair_may_scan_a_subset_of_the_cache(self):
        def rows(scans, hits, mixed=False):
            events = [(5001, 2 if mixed else 1), (5010, 1), (5011, 4), (5012, 8),
                      (5020, 0), (5021, 6), (5030, 0x0102), (5032, scans), (5040, hits), (5041, 0)]
            if mixed:
                events.extend([(5031, 2), (5032, 4), (5040, 0), (5041, 0)])
            events.append((5003, 0))
            return cycle(1, 1, [(i, tag, value) for i, (tag, value) in enumerate(events, 2)])

        for scans, hits in ((0, 0), (4, 3), (6, 3)):
            with self.subTest(scans=scans):
                sample, = summarize(rows(scans, hits))
                self.assertEqual((sample["unique_candidates"], sample["request_scans"], sample["hits"]),
                                 (6, scans, hits))
        for scans, hits, mixed in ((7, 3, False), (2, 3, False), (4, 3, True)):
            with self.subTest(scans=scans, hits=hits, mixed=mixed), self.assertRaises(ValueError):
                summarize(rows(scans, hits, mixed))

    def test_legacy_trace_has_no_samples(self):
        begin, _, end = cycle(1, 1, [])
        self.assertEqual(summarize([begin, dict(begin, kind="event", domain="draw", a="4000"), end]), [])

    def test_unique_candidate_bound_uses_both_items_and_grid_entries(self):
        def pair_cycle(items, entries, pairs):
            return cycle(109, 109, [(2, 5001, 1), (3, 5010, 1), (4, 5011, items), (5, 5012, entries),
                                    (6, 5020, 0), (7, 5021, pairs), (8, 5030, 0x0103), (9, 5032, pairs),
                                    (10, 5040, 0), (11, 5041, 0), (12, 5003, 0)])

        for items, entries, pairs in ((17, 0, 0), (17, 1, 0), (17, 3, 3), (3, 17, 3), (17, 77, 84)):
            with self.subTest(items=items, entries=entries, pairs=pairs):
                sample, = summarize(pair_cycle(items, entries, pairs))
                self.assertEqual(sample["unique_candidates"], pairs)

        for items, entries, pairs in ((17, 0, 1), (17, 1, 84), (17, 3, 4), (3, 17, 4)):
            with self.subTest(items=items, entries=entries, pairs=pairs):
                with self.assertRaisesRegex(ValueError, "109.*unique candidates"):
                    summarize(pair_cycle(items, entries, pairs))

    def test_cpu_cycles_may_start_late_but_must_be_consecutive(self):
        empty = [(3, 5001, 0), (8, 5003, 0)]
        a, b, c = (cycle(i, 7, empty) for i in (469, 470, 471))
        self.assertEqual([s["cpu_frame"] for s in summarize(a + b + c)], [469, 470, 471])
        with self.assertRaises(ValueError):
            summarize(a + c)

    def test_unmarked_stages_still_require_matching_boundaries(self):
        begin, _, end = cycle(7, 1, [])
        self.assertEqual(summarize([begin, end]), [])
        for rows in ([begin], [end], [begin, dict(end, frame="2")],
                     [begin, dict(begin, stage="frame_begin"), end]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                summarize(rows)

    def test_public_time_on_empty_main_and_pause(self):
        empty, pause = summarize(cycle(7, 1, [(3, 5001, 0), (8, 5003, 0)])
                                 + cycle(8, 1, [(3, 5002, 2), (8, 5003, 0)]))
        self.assertIsNone(validate_settlement_time(empty, "0.000000000"))
        for missing in (None, ""):
            self.assertIsNone(validate_settlement_time(pause, missing))
            with self.assertRaises(ValueError):
                validate_settlement_time(empty, missing)
        for stale in (0, "0.000000000", 0.2):
            with self.assertRaises(ValueError):
                validate_settlement_time(pause, stale)
        with self.assertRaises(ValueError):
            validate_settlement_time(empty, "0.000000001")

    def test_public_time_precision_and_invalid_values(self):
        sample, = summarize(cycle(1, 1, [(2, 5001, 1), (4, 5010, 0), (9, 5011, 2), (10, 5012, 0),
                                        (20, 5031, 7), (39, 5032, 2), (45, 5040, 1), (51, 5041, 0),
                                        (62, 5003, 0)]))
        # check_one skips candidate generation. 5 + 19 + 6 = 30 ns, outer span = 60 ns.
        for ms in (0.000030, 0.000060, (30 - 0.0005) / 1e6, (60 + 0.0005) / 1e6,
                   math.nextafter(0.000060, math.inf)):
            self.assertIsNone(validate_settlement_time(sample, ms))
        for ms in (None, "", "nan", "inf", -1, 1e308, (30 - 0.00051) / 1e6, (60 + 0.00051) / 1e6):
            with self.subTest(ms=ms), self.assertRaises(ValueError):
                validate_settlement_time(sample, ms)
        # At this scale one binary rounding step is larger than the CSV half-digit.
        outer_ms = 10_000_000.0
        long_sample = dict(sample, settle_ns=10_000_000_000_000)
        self.assertIsNone(validate_settlement_time(long_sample, math.nextafter(outer_ms, math.inf)))
        with self.assertRaises(ValueError):
            validate_settlement_time(long_sample, outer_ms + 0.000001)

    def test_render_stage_parser_with_pre_frame_event(self):
        # A resource target bind can be recorded before the first frame_begin.
        def row(stage, kind, tag, value, domain="draw"):
            return dict(t_ns=0, frame=int(stage != "frame_begin"), stage=stage,
                        kind=kind, domain=domain, a=tag, b=value)

        rows = [row("-", "event", 4031, 13)]
        for i, stage in enumerate(STAGES, 1):
            if stage == "render_begin":
                rows.extend([row("-", "event", 4000, 1), row("-", "event", 4042, 1)])
            rows.append(row(stage, "enter", i, 0, "core"))
            if stage == "main_logic":
                rows.extend(cycle(1, 1, [(2, 5001, 0), (3, 5003, 0)])[1:-1])
            if stage == "present":
                for tag in (*range(4010, 4016), *range(4020, 4031)):
                    rows.append(row(stage, "event", tag, 0))
                rows.append(row(stage, "event", 4001, 1))
            rows.append(row(stage, "exit", i, 0, "core"))
        for i, event in enumerate(rows):
            event["t_ns"] = i * 100
        old = [r for r in rows if r["domain"] != "collide"]
        render = render_samples(rows)
        self.assertEqual(render, render_samples(old))
        self.assertEqual(stage_durations(rows, render), stage_durations(old, render))
        self.assertEqual(summarize(rows)[0]["cpu_frame"], render[0]["cpu_frame"])

    def test_csv_tables_join_by_cpu_frame(self):
        rows = cycle(4, 2, [(2, 5001, 1), (3, 5010, 0), (4, 5011, 1), (5, 5012, 0),
                            (8, 5031, 7), (9, 5032, 1), (10, 5040, 0), (11, 5041, 0),
                            (12, 5003, 0)])
        rows += cycle(5, 2, [(2, 5002, 1), (12, 5003, 0)])
        samples = summarize(rows)
        tables = []
        for table in ("cycles-csv", "requests-csv"):
            out = io.StringIO()
            write_csv(samples, table, out)
            tables.append(list(csv.DictReader(io.StringIO(out.getvalue()))))
        cycles, requests = tables
        self.assertEqual([(r["cpu_frame"], r["hits"]) for r in cycles], [("4", "0"), ("5", "")])
        self.assertEqual([(r["cpu_frame"], r["request_index"], r["group_b"], r["hits"])
                          for r in requests], [("4", "0", "7", "0")])

    def test_reject_incomplete_or_mixed_cycles(self):
        rows = cycle(8, 4, [(3, 5001, 0), (8, 5003, 0)])
        duplicate = cycle(9, 4, [(3, 5001, 0), (8, 5003, 0)])
        duplicate[1]["b"] = "8"
        for broken in (rows[:-2], rows[:2] + rows[3:], rows[:3] + [dict(rows[3], frame="5")],
                       rows[:3] + [dict(rows[3], stage="ext_logic")], rows + duplicate,
                       rows[:3] + [rows[-1]] + cycle(9, 4, []),
                       rows[:3] + [dict(rows[3], t_ns="0")]):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                summarize(broken)

    def test_wide_candidate_and_scan_counts(self):
        rows = cycle(3, 4, [(2, 5001, 1), (3, 5010, 1), (4, 5011, 100000), (5, 5012, 100000),
                            (6, 5020, 0), (7, 5121, 1), (8, 5021, 2), (9, 5030, 1),
                            (10, 5132, 1), (11, 5032, 2), (12, 5040, 1), (13, 5041, 0),
                            (14, 5003, 0)])
        sample, = summarize(rows)
        self.assertEqual((sample["unique_candidates"], sample["request_scans"]),
                         (4294967298, 4294967298))
        # With 92,682 items the bound fits one word, but the decoded count exceeds it.
        fewer_items = [dict(row, b="92682") if row["a"] == "5011" else row for row in rows]
        with self.assertRaisesRegex(ValueError, "4294967298 unique candidates"):
            summarize(fewer_items)
        del rows[8]  # high word has lost its matching low word
        with self.assertRaises(ValueError):
            summarize(rows)


if __name__ == "__main__":
    unittest.main()
