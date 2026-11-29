import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
import run_phase4_render
from run_phase4_render import validate


class Phase4ValidationTests(unittest.TestCase):
    def fixture(self, output, case="sorted", wrong_breaks=False, stuck_pause=False, gpu="ready",
                targets=None, z_order=None, instanced=False, upload=None, mixed_batches=4, mixed_items=4225):
        pause = case == "pause"
        logical = [1, 2, 3, 3, 3, 3, 4, 5, 6, 7] if pause else list(range(1, 11))
        if stuck_pause:
            logical = [1, 2, 3, 3, 3, 3, 3, 3, 3, 3]
        count, batches, byte_count = (2049, 2, 221292) if pause else (65534, 32, 7077672)
        capacity, end = (1 if pause else 31), 1
        if wrong_breaks:
            capacity, end = 0, batches
        trace, scene, perf = [], [], []

        def event(frame, tag, value, stage="-"):
            trace.append(dict(t_ns=len(trace)*100, frame=frame, stage=stage, kind="event",
                              domain="draw", a=tag, b=value))

        light = case == "light-bands"
        mixed = case == "mixed-layer"
        if light:
            count, batches, byte_count, capacity, end = 0, 3, 324, 0, 3
        elif instanced:
            byte_count = count * 52
        if mixed:
            count, batches, byte_count, capacity, end = 0, mixed_batches, mixed_items*108, 0, 1
        if upload is not None:
            byte_count = upload
        if z_order is None:
            z_order = 0 if light else 527961089 if pause else 1803517697
        if not mixed:
            (output / "render-input.csv").write_text(f"case,count,z_order\n{case},{count},{z_order}\n")
        event(1, 4060, 0 if gpu == "unsupported" else 64)
        for cycle, frame in enumerate(logical, 1):
            event(frame, 4000, cycle)
            event(frame, 4042 if gpu == "unsupported" else 4040, cycle)
            if light:
                for stage, tag, target in targets:
                    event(frame, tag, target, stage)
            items = mixed_items if mixed else 3 if light else count
            state = batches - 1 if mixed else 0
            values = [2, 0, 20, 7, 2, 4, items, batches, byte_count,
                      state, capacity, end, state, 0, 2 if light else 0, int(light), int(light)]
            for tag, value in zip([*range(4010, 4016), *range(4020, 4031)], values):
                event(frame, tag, value)
            event(frame, 4001, cycle)
            scene.append(dict(cpu_frame=cycle, logical_frame=frame, output_w=640, output_h=360,
                              frame_w=640, frame_h=360))
            perf.append(dict(frame=frame, draw_calls=batches, containers=count, frame_ms=1.0,
                             light_lights=int(light), light_fill_ratio=float(light), light_commits=3 if light else 0))
        for cycle in range(1, 11):
            if gpu == "ready":
                for tag, value in ((4050, cycle), (4051, 1234), (4052, 0)):
                    event(logical[-1], tag, value)
            elif gpu == "pending":
                event(logical[-1], 4053, cycle)
        for name, rows in (("trace.csv", trace), ("render-fixture.csv", scene)):
            with (output / name).open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
        (output / "perf_log.jsonl").write_text("\n".join(json.dumps(r) for r in perf), encoding="utf-8")
        message = "着色器变体已预编译（16 个顶点批变体和 8 个容器实例变体）" if instanced else "fixture complete"
        (output / "engine.log").write_text(f"[L1] {message}\n", encoding="utf-8")

    def check(self, **kwargs):
        with tempfile.TemporaryDirectory(prefix="phase4-validator-") as folder:
            output = Path(folder)
            self.fixture(output, **kwargs)
            return validate(output, kwargs.get("case", "sorted"), 1, 5, 4)

    def test_wrong_capacity_attribution_is_rejected(self):
        with self.assertRaises(ValueError):
            self.check(wrong_breaks=True)

    def test_mixed_workload_checks_quads_across_batch_strategies(self):
        for batches in (3, 150):
            with self.subTest(batches=batches):
                self.assertEqual(self.check(case="mixed-layer", mixed_batches=batches)["gpu_ready"], 5)
        with self.assertRaisesRegex(ValueError, "items"):
            self.check(case="mixed-layer", mixed_items=4224)

    @unittest.skipUnless(shutil.which("luajit"), "LuaJIT is required for the headless draw recorder")
    def test_mixed_layer_draw_order(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / "work"
            package = Path(folder) / "package"
            for name in ("WagLib", "Lumi"):
                (package / "Luminosa" / name).mkdir(parents=True)
            (package / "LuaWAG.exe").touch()
            run_phase4_render.stage_fixture(package, work, "mixed-layer", 1, 65)
            subprocess.run([shutil.which("luajit"), Path(__file__).with_name("phase4_mixed_layer.lua").resolve()],
                           cwd=work, check=True)

    def test_instance_build_checks_actual_container_upload(self):
        self.assertEqual(self.check(instanced=True)["gpu_ready"], 5)
        with self.assertRaisesRegex(ValueError, "upload_bytes"):
            self.check(instanced=True, upload=65534*108)

    def test_pause_that_never_resumes_is_rejected(self):
        with self.assertRaises(ValueError):
            self.check(case="pause", stuck_pause=True)

    def test_supported_gpu_without_results_is_rejected(self):
        with self.assertRaises(ValueError):
            self.check(gpu="pending")

    def test_unsupported_gpu_is_explicit_cpu_only_result(self):
        self.assertEqual(self.check(gpu="unsupported").get("gpu_validation"), "unsupported")

    def test_valid_pause_and_resume_is_accepted(self):
        self.assertEqual(self.check(case="pause")["gpu_ready"], 5)

    def test_trace_checks_actual_spawn_order(self):
        with self.assertRaisesRegex(ValueError, "spawn.*order"):
            self.check(z_order=2499902977)  # reverse order reported under "sorted"

    def test_light_target_roles_and_restores_in_event_order(self):
        begin = [("render_begin", 4031, 71)]
        passes = []
        for target in (28, 95, 14, 28, 95):
            passes.extend([("scene_render", 4031, target), ("scene_render", 4032, 71)])
        present = [("present", 4032, 0), ("present", 4031, 0)]
        good = begin + passes + present
        self.assertEqual(self.check(case="light-bands", targets=good)["gpu_ready"], 5)
        for bad in ([(stage, tag, 0) for stage, tag, _ in good],
                    begin + [passes[1], passes[0]] + passes[2:] + present,
                    begin + passes[:3] + [("scene_render", 4032, 28)] + passes[4:] + present,
                    [(stage, tag, 95 if target == 14 else target) for stage, tag, target in good],
                    begin + passes + list(reversed(present))):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "target"):
                self.check(case="light-bands", targets=bad)


if __name__ == "__main__":
    unittest.main()
