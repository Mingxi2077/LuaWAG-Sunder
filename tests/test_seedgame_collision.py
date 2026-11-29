import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from seedgame_collision import check_cycle, verify_trace


class CollisionCycleTests(unittest.TestCase):
    def test_pause_is_explicitly_unsettled(self):
        pause = dict(cpu_frame="4", state="paused", action="pause")
        row = dict(cpu_frame="4", requests="", items="", candidates="", hits="", ms="")
        self.assertIsNone(check_cycle(pause, row))
        with self.assertRaises(ValueError):
            check_cycle(pause, dict(row, requests="1"))

    def test_play_requires_a_real_settlement_for_its_own_cycle(self):
        play = dict(cpu_frame="3", state="normal", action="play")
        row = dict(cpu_frame="3", requests="1", items="10", candidates="7", hits="1", ms="0.012")
        self.assertEqual(check_cycle(play, row)["items"], 10)
        for change in (dict(cpu_frame="2"), dict(ms="nan"), dict(requests="0"), dict(hits="8")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_cycle(play, dict(row, **change))

        with self.assertRaises(ValueError):
            check_cycle(dict(play, action="menu"), row)

    def test_paused_seedgame_does_not_register_collision_requests(self):
        phase = dict(cpu_frame="4", frame="3", state="paused", action="pause")
        native = dict(cpu_frame=4, logical_frame=3, path="pause_drop", dropped_requests=2)
        with self.assertRaises(ValueError):
            verify_trace(phase, None, native)

    def test_public_pair_candidates_match_unfiltered_trace_count(self):
        phase = dict(cpu_frame="8", frame="7", state="normal", action="play")
        stats = dict(requests=1, items=4, candidates=6, hits=2, ms=0.000010)
        request = dict(kind="pair", group_a=1, group_b=3, scans=3, hits=2, query_ns=3, callback_ns=2)
        sample = dict(cpu_frame=8, logical_frame=7, path="pair", request_count=1, items=4,
                      unique_candidates=6, request_scans=3, hits=2, settle_ns=12,
                      rebuild_ns=1, candidate_ns=2, requests=[request])
        verify_trace(phase, stats, sample)
        with self.assertRaises(ValueError):
            verify_trace(phase, dict(stats, candidates=3), sample)
