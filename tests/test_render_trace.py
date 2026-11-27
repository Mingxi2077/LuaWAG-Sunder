import unittest

from bench.render_trace import summarize


class RenderTraceTests(unittest.TestCase):
    def rows(self, events):
        return [dict(t_ns=str(i * 100), frame="7", stage="-", kind="event",
                     domain="draw", a=str(tag), b=str(value))
                for i, (tag, value) in enumerate(events)]

    def sample(self, source, status=4040):
        # Literal timings: 20 us emit contains 7 us submission => 13 us batching.
        values = [3, 5, 20, 7, 2, 4, 2049, 2, 221292, 0, 1, 1, 0, 0, 0, 0, 0]
        tags = [*range(4010, 4016), *range(4020, 4031)]
        return [(4000, source), (status, source), *zip(tags, values), (4001, source)]

    def test_delayed_gpu_result_keeps_source_even_with_same_logical_frame(self):
        first, second = self.sample(11), self.sample(12)
        rows = self.rows(first + second[:2] + [(4050, 11), (4051, 123), (4052, 1)]
                         + second[2:] + [(4053, 12)])
        result = summarize(rows)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["cpu_frame"], 11)
        self.assertEqual(result[0]["logical_frame"], 7)
        self.assertEqual(result[0]["batch_us"], 13)
        self.assertEqual(result[0]["gpu_ns"], 4294967419)
        self.assertEqual(result[0]["gpu_status"], "ready")
        self.assertIsNone(result[1]["gpu_ns"])
        self.assertEqual(result[1]["gpu_status"], "pending_at_exit")

    def test_unavailable_samples_are_not_zero_duration(self):
        result = summarize(self.rows(self.sample(1, 4041) + self.sample(2, 4042)))
        self.assertEqual([r["gpu_status"] for r in result], ["skipped", "unsupported"])
        self.assertEqual([r["gpu_ns"] for r in result], [None, None])

    def test_own_result_cannot_arrive_while_source_sample_is_open(self):
        sample = self.sample(11)
        for result in ([(4050, 11), (4051, 0), (4052, 0)], [(4054, 11)]):
            rows = self.rows(sample[:2] + result + sample[2:])
            for row in rows[1:2 + len(result)]:
                row["stage"] = "render_begin"
            with self.subTest(result=result), self.assertRaisesRegex(ValueError, "source 11"):
                summarize(rows)

    def test_ambiguous_wrap_is_explicit_missing_duration(self):
        result = summarize(self.rows(self.sample(1) + [(4054, 1)]))
        self.assertEqual(result[0]["gpu_status"], "wrap_ambiguous")
        self.assertIsNone(result[0]["gpu_ns"])

    def test_missing_counter_is_rejected(self):
        events = [e for e in self.sample(1, 4041) if e[0] != 4022]
        with self.assertRaises(ValueError):
            summarize(self.rows(events))

    def break_sample(self, bins, state=3, texture=2, blend=2):
        totals = {4021: state + 2, 4023: state, 4026: texture, 4027: blend}
        events = [(tag, totals.get(tag, value)) for tag, value in self.sample(1, 4042)]
        return events[:1] + [(0x5000, 1)] + events[1:-1] + bins + events[-1:]

    def test_overlapping_breaks_and_legacy_samples(self):
        bins = [(0x5003, 2), (0x5080, 1)]
        new, old = summarize(self.rows(self.break_sample(bins) + self.sample(2, 4042)))
        self.assertEqual(new["state_break_combinations"], {"texture+blend": 2, "inv_size": 1})
        self.assertNotIn("state_break_combinations", old)
        empty, = summarize(self.rows(self.break_sample([], 0, 0, 0)))
        self.assertEqual(empty["state_break_combinations"], {})

    def test_invalid_state_break_combinations(self):
        good = [(0x5003, 2), (0x5080, 1)]
        for events in (self.break_sample([]), self.break_sample(good[:1]),
                       self.break_sample([(0x5001, 2), (0x5080, 1)]),
                       self.break_sample([(0x5002, 2), (0x5080, 1)]),
                       self.break_sample(good + [(0x5004, 0)]),
                       self.break_sample([(0x5003, 1), (0x5003, 1), (0x5080, 1)]),
                       self.break_sample([(0x5000, 1)] + good),
                       self.break_sample([(0x5181, 1)] + good),
                       self.break_sample(good)[0:1] + self.break_sample(good)[2:],
                       self.sample(1, 4042) + good):
            with self.subTest(events=events), self.assertRaises(ValueError):
                summarize(self.rows(events))
        for key, value in (("frame", "9"), ("kind", "mark"), ("domain", "core")):
            rows = self.rows(self.break_sample(good))
            rows[-2][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize(rows)

    def test_state_break_count_crosses_32_bits(self):
        events = self.break_sample([(0x51ff, 1), (0x50ff, 0)], 0, 0, 0)
        for tag in (4021, 4023, 4026, 4027):
            pos = next(i for i, e in enumerate(events) if e[0] == tag)
            events.insert(pos, (tag + 100, 1))
        row, = summarize(self.rows(events))
        self.assertEqual(row["state_break_combinations"],
                         {"texture+blend+alpha+vcolor+fog+shader+params+inv_size": 4294967296})

    def test_full_width_metrics_are_reassembled_before_sample_checks(self):
        events = self.sample(1, 4041)
        words = {4012: (3, 0), 4013: (2, 7), 4020: (0xffffffff, 0xffffffff),
                 4021: (1, 2), 4022: (1, 108), 4024: (1, 1)}
        wide = []
        for tag, value in events:
            if tag in words:
                high, value = words[tag]
                wide.append((tag + 100, high))
            wide.append((tag, value))
        first, old = summarize(self.rows(wide + self.sample(2, 4041)))
        self.assertEqual(first["upload_bytes"], 4294967404)
        self.assertEqual(first["items"], 18446744073709551615)
        self.assertEqual(first["batches"], 4294967298)
        self.assertEqual(first["batch_us"], 4294967289)
        self.assertEqual(old["upload_bytes"], 221292)

    def test_metric_high_word_requires_its_own_adjacent_low_word(self):
        events = self.sample(1, 4041)
        upload = events.index((4022, 221292))
        for label, pos, inserted in (
            ("wrong metric", upload, [(4120, 1)]),
            ("duplicate high", upload, [(4122, 1), (4122, 2)]),
            ("zero high", upload, [(4122, 0)]),
            ("intervening unrelated row", upload, [(4122, 1), (999, 0)]),
            ("after low", upload + 1, [(4122, 1)]),
            ("outside sample", len(events), [(4122, 1)]),
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                summarize(self.rows(events[:pos] + inserted + events[pos:]))

    def test_metric_words_must_share_draw_context(self):
        events = self.sample(1, 4041)
        upload = events.index((4022, 221292))
        events.insert(upload, (4122, 1))
        for field, value in (("frame", "8"), ("stage", "present"),
                             ("domain", "core"), ("kind", "mark"), ("b", str(2**32))):
            rows = self.rows(events)
            rows[upload][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                summarize(rows)

    def test_declared_gpu_width_must_agree_with_issue_status(self):
        for bits, status in ((0, 4040), (0, 4041), (64, 4042)):
            events = [(4060, bits)] + self.sample(1, status)
            if status == 4040:
                events.append((4053, 1))
            with self.subTest(bits=bits, status=status), self.assertRaises(ValueError):
                summarize(self.rows(events))

    def test_completed_gpu_duration_fits_declared_width(self):
        def duration(bits, low, high):
            prefix = [] if bits is None else [(4060, bits)]
            events = prefix + self.sample(1) + [(4050, 1), (4051, low), (4052, high)]
            return summarize(self.rows(events))[0]["gpu_ns"]

        for bits, low, high in ((16, 65536, 0), (32, 48, 1), (33, 0, 2)):
            with self.subTest(bits=bits), self.assertRaisesRegex(ValueError, "width"):
                duration(bits, low, high)
        self.assertEqual(duration(16, 65535, 0), 65535)
        self.assertEqual(duration(33, 0xffffffff, 1), 2**33 - 1)
        self.assertEqual(duration(64, 0xffffffff, 0xffffffff), 2**64 - 1)
        self.assertEqual(duration(None, 48, 1), 2**32 + 48)

    def test_wrap_ambiguous_requires_a_narrow_counter_when_width_is_known(self):
        events = self.sample(1) + [(4054, 1)]
        with self.assertRaisesRegex(ValueError, "width"):
            summarize(self.rows([(4060, 64)] + events))
        self.assertEqual(summarize(self.rows([(4060, 32)] + events))[0]["gpu_status"], "wrap_ambiguous")

    def test_gpu_width_is_declared_once_before_first_sample(self):
        events = self.sample(1, 4042)
        for label, invalid in (
            ("duplicate", [(4060, 0), (4060, 0)] + events),
            ("inside sample", events[:1] + [(4060, 0)] + events[1:]),
            ("after sample", events + [(4060, 0)]),
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                summarize(self.rows(invalid))
        for prefix in ([(999, 0), (4031, 0), (4060, 0)], []):
            with self.subTest(prefix=prefix):
                self.assertEqual(summarize(self.rows(prefix + events))[0]["gpu_status"], "unsupported")

    def test_pending_query_without_terminal_record_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize(self.rows(self.sample(1)))

    def test_unknown_gpu_source_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize(self.rows(self.sample(1, 4041) + [(4050, 99), (4051, 1), (4052, 0)]))

    def test_duplicate_source_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize(self.rows(self.sample(1, 4041) * 2))

    def test_incomplete_timestamp_pair_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize(self.rows(self.sample(1) + [(4050, 1), (4051, 10)]))

    def test_duplicate_gpu_result_is_rejected(self):
        result = [(4050, 1), (4051, 10), (4052, 0)]
        with self.assertRaises(ValueError):
            summarize(self.rows(self.sample(1) + result * 2))

    def test_impossible_cpu_time_nesting_is_rejected(self):
        events = [(tag, 21 if tag == 4013 else value) for tag, value in self.sample(1, 4041)]
        with self.assertRaises(ValueError):
            summarize(self.rows(events))

    def test_truncated_trace_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize(self.rows(self.sample(1, 4041)[1:]))

    def test_counter_from_another_logical_frame_is_rejected(self):
        rows = self.rows(self.sample(1, 4041))
        rows[2]["frame"] = "8"
        with self.assertRaises(ValueError):
            summarize(rows)

    def test_gpu_words_must_share_reading_context(self):
        rows = self.rows(self.sample(1) + [(4050, 1), (4051, 10), (4052, 0)])
        rows[-1]["frame"] = "8"
        with self.assertRaises(ValueError):
            summarize(rows)

    def test_other_events_cannot_split_gpu_payload(self):
        rows = self.rows(self.sample(1) + [(4050, 1), (4051, 10), (4052, 0)])
        other = dict(rows[-2], kind="mark", domain="core", a="999")
        rows.insert(len(rows)-2, other)
        with self.assertRaises(ValueError):
            summarize(rows)

    def test_new_sample_after_exit_retirement_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize(self.rows(self.sample(1) + [(4053, 1)] + self.sample(2, 4041)))


if __name__ == "__main__":
    unittest.main()
