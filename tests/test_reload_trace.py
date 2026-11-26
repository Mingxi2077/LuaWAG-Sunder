import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from reload_trace import summarize


def trace(*events):
    return [
        {"t_ns": str(index * 1000), "frame": "1", "stage": stage,
         "kind": kind, "domain": domain, "a": str(tag), "b": str(value)}
        for index, (kind, domain, tag, value, stage) in enumerate(events)
    ]


def tag(number, value=0):
    kind = "event" if number in (3003, 3007, 3008) or number >= 3020 else "mark"
    return (kind, "resource" if kind == "event" else "core", number, value, "-")


def edge(name, kind):
    return (kind, "core", 0, 0, name)


def stage(name):
    return edge(name, "enter"), edge(name, "exit")


PREFLIGHT = (tag(3000), tag(3001), tag(3002), tag(3003, 32), tag(3004),
             tag(3005), tag(3002), tag(3003, 64), tag(3004), tag(3005),
             tag(3006), tag(3007, 93), tag(3008))
COMMIT = tuple(tag(i) for i in range(3010, 3017))
LOGIC = stage("frame_begin") + stage("main_logic")
ACTIVE = sum((stage(name) for name in ("render_begin", "scene_render", "ext_render_end", "snapshot", "present")), ())


class ReloadTraceTest(unittest.TestCase):
    def test_attributes_only_post_commit_rounds(self):
        result = summarize(trace(*PREFLIGHT, *LOGIC, *ACTIVE, *COMMIT, *LOGIC, *ACTIVE))
        self.assertEqual(result["raw_source_bytes"], 96)
        self.assertEqual(result["candidate_source_peak_bytes"], 93)
        self.assertEqual(result["scan_ns"], 1000)
        self.assertEqual(result["read_ns"], 2000)
        self.assertEqual(result["compile_ns"], 2000)
        self.assertEqual(result["commit_to_logic_ns"], 4000)
        self.assertEqual(result["commit_to_render_ns"], 14000)

    def test_commit_can_have_no_frame(self):
        result = summarize(trace(*PREFLIGHT, *LOGIC, *ACTIVE, *COMMIT))
        self.assertIsNone(result["commit_to_logic_ns"])
        self.assertIsNone(result["commit_to_render_ns"])

    def test_logic_without_active_render(self):
        result = summarize(trace(*PREFLIGHT, *COMMIT, *LOGIC))
        self.assertEqual(result["commit_to_logic_ns"], 4000)
        self.assertIsNone(result["commit_to_render_ns"])

    def test_incomplete_span_is_not_a_zero(self):
        with self.assertRaisesRegex(ValueError, "read"):
            summarize(trace(*[event for event in PREFLIGHT if event[2] != 3003], *COMMIT))

    def test_missing_present_enter_is_not_a_frame_receipt(self):
        with self.assertRaisesRegex(ValueError, "present"):
            summarize(trace(*PREFLIGHT, *COMMIT, *LOGIC, *stage("render_begin"), edge("present", "exit")))

    def test_success_requires_compiled_bootstrap(self):
        with self.assertRaisesRegex(ValueError, "compile"):
            summarize(trace(tag(3000), tag(3001), tag(3006), tag(3007), tag(3008), *COMMIT))

    def test_render_from_another_frame_is_rejected(self):
        rows = trace(*PREFLIGHT, *COMMIT, *LOGIC, *ACTIVE)
        for row in rows[-2:]:
            row["frame"] = "2"
        with self.assertRaisesRegex(ValueError, "distinct frames"):
            summarize(rows)

    def test_sleeping_round_does_not_consume_render_receipt(self):
        result = summarize(trace(*PREFLIGHT, *COMMIT, *LOGIC, *LOGIC, *ACTIVE))
        self.assertEqual(result["commit_to_logic_ns"], 4000)
        self.assertEqual(result["commit_to_render_ns"], 18000)

    def test_partial_active_render_is_not_sleep(self):
        with self.assertRaisesRegex(ValueError, "present"):
            summarize(trace(*PREFLIGHT, *COMMIT, *LOGIC, *stage("scene_render"), *stage("snapshot")))


if __name__ == "__main__":
    unittest.main()
