import io
import unittest
from contextlib import nullcontext, redirect_stdout
from unittest.mock import patch

import run_linux_input_window as window


def run_focus_trace(*, loss_branch="normal", gain_branch="paused", late_loss=0, late_gain=0):
    rows = []
    number = 0

    def cycle(branch, focus, *, edge="-", event="-", down=0, press=0):
        nonlocal number
        number += branch == "normal"
        fields = (number, branch, branch, focus, edge, event, down, press, 0,
                  "640x480", "640x480", "320x120", len(rows))
        rows.append("\t".join(map(str, fields)) + "\n")

    for _ in range(4):
        cycle("normal", 1)
    cycle("normal", 1, event="key_down", down=1, press=1)
    cycle("normal", 1, down=1)  # The host can take time to transfer focus.
    cycle(loss_branch, 0, edge="lost/0/0")
    for _ in range(late_loss):
        cycle("normal", 0)
    for _ in range(6):
        cycle("paused", 0)
    cycle(gain_branch, 1, edge="gained/1")
    for _ in range(late_gain):
        cycle("paused", 1)
    for _ in range(6):
        cycle("normal", 1)

    frames = window.Frames(io.StringIO("".join(rows)), None)
    # Replay the real reader and focus-only exercise; replace only its X11 operations.
    with patch.multiple(window, xdo=lambda *args: "game", command=lambda *args: None,
                        geometry=lambda wid: "640x480", check_focus=lambda *args: None,
                        peer_window=lambda root: nullcontext("peer")), redirect_stdout(io.StringIO()):
        window.exercise("game", None, frames, None, focus_only=True)


class FocusCycleTests(unittest.TestCase):
    def test_changes_take_effect_on_the_next_cycle(self):
        run_focus_trace()

    def test_rejects_two_extra_main_cycles_after_loss(self):
        with self.assertRaisesRegex(AssertionError, "loss"):
            run_focus_trace(late_loss=2)

    def test_rejects_two_extra_pause_cycles_after_gain(self):
        with self.assertRaisesRegex(AssertionError, "gain"):
            run_focus_trace(late_gain=2)

    def test_rejects_switching_on_the_callback_cycle(self):
        for label, change in (("loss", {"loss_branch": "paused"}), ("gain", {"gain_branch": "normal"})):
            with self.subTest(label=label), self.assertRaisesRegex(AssertionError, label):
                run_focus_trace(**change)


if __name__ == "__main__":
    unittest.main()
