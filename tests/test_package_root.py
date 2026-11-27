import tempfile
import unittest
from pathlib import Path

import run_package_root as fixture


class PackageRootTests(unittest.TestCase):
    def setUp(self):
        self.receipts = [
            "context x11 4.5 core", "vendor Mesa", "renderer Device A (GPU)",
            "version 4.5 (Core Profile) Mesa 24.0", "rgb 255 0 0",
            "order layer-a-high 255 0 0", "order layer-b-high 0 0 255",
            "order z-a-high 255 0 0", "order z-b-high 0 0 255", "exit",
        ]

    def check(self):
        return fixture.checked_receipts(self.receipts, "x11", (255, 0, 0))

    def test_active_device_and_observed_order(self):
        details = self.check()
        self.assertEqual(details["gl_renderer"], "Device A (GPU)")
        self.assertEqual(details["order_pixels"], {
            "layer-a-high": [255, 0, 0], "layer-b-high": [0, 0, 255],
            "z-a-high": [255, 0, 0], "z-b-high": [0, 0, 255],
        })

    def test_wrong_backend_empty_device_and_wrong_winners(self):
        for index, wrong in [(0, "context wayland 4.5 core"), (2, "renderer "),
                             (4, "rgb 0 255 0"), (5, "order layer-a-high 0 0 255"),
                             (6, "order layer-b-high 255 0 0"), (7, "order z-a-high 0 0 255"),
                             (8, "order z-b-high 255 0 0")]:
            with self.subTest(wrong=wrong):
                saved = self.receipts[index]
                self.receipts[index] = wrong
                with self.assertRaises(ValueError):
                    self.check()
                self.receipts[index] = saved

    def check_trace(self, middle):
        def present(frame):
            return [f"{frame},present,enter,core,12,0", f"{frame},present,event,core,6000,1",
                    f"{frame},present,exit,core,12,0"]

        rows = [row for frame in range(1, 31)
                for row in (middle if frame == 15 else present(frame))]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trace.csv"
            path.write_text("frame,stage,kind,domain,a,b\n" + "\n".join(rows) + "\n")
            return fixture.checked_swaps(path)

    def test_swap_inside_present_with_unrelated_events(self):
        self.assertEqual(self.check_trace([
            "15,-,event,core,6000,1", "15,present,enter,core,12,0",
            "15,present,event,draw,4032,0", "15,present,event,core,6000,1",
            "15,present,event,draw,4020,1", "15,present,exit,core,12,0",
        ]), 30)

    def test_invalid_present_intervals(self):
        enter = "15,present,enter,core,12,0"
        swap = "15,present,event,core,6000,1"
        end = "15,present,exit,core,12,0"
        cases = {
            "before enter": [swap, enter, end], "after exit": [enter, end, swap],
            "orphan swap": [swap], "missing exit": [enter, swap],
            "missing enter": [swap, end], "duplicate enter": [enter, enter, swap, end],
            "duplicate exit": [enter, swap, end, end], "missing swap": [enter, end],
            "duplicate swap": [enter, swap, swap, end], "missing frame": [],
            "repeated interval": [enter, swap, end, enter, swap, end],
            "failed swap": [enter, "15,present,event,core,6000,0", end],
            "wrong swap frame": [enter, "16,present,event,core,6000,1", end],
            "wrong exit frame": [enter, swap, "16,present,exit,core,12,0"],
            "wrong stage": [enter, "15,-,event,core,6000,1", end],
            "wrong domain": [enter, "15,present,event,draw,6000,1", end],
        }
        for label, rows in cases.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                self.check_trace(rows)
