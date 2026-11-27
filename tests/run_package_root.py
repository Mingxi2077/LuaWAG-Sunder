"""Check the default root, desktop GL pixels, draw order and swaps from outside a Release package."""

import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))
from run_phase4_render import bmp
from run_seedgame_render import release_build


ENGINE = "LuaWAG.exe" if os.name == "nt" else "LuaWAG"
PROBE = "package_root_probe" + (".dll" if os.name == "nt" else ".so")
BLUE = (0, 0, 255)


def stage_package(package, dest):
    # Preserve the native runtime layout (including Linux lib/ and SONAME links).
    # Start with fresh logs and a single Project script for both platforms.
    def skip_runtime_data(directory, names):
        return {"Luminosa", "debug", "engine.log", "engine.full.log"} if Path(directory) == package else ()

    shutil.copytree(package, dest, symlinks=True, ignore=skip_runtime_data)
    project = dest / "Luminosa/Project"
    project.mkdir(parents=True)
    (dest / "debug").mkdir()
    for name in ("WagLib", "Lumi"):
        shutil.copytree(package / "Luminosa" / name, dest / "Luminosa" / name)
    shutil.copyfile(ROOT / "tests/package_root.lua", project / "main.lua")


def checked_receipts(receipts, expected_driver, color):
    context = re.fullmatch(r"context (\S+) (\d+)\.(\d+) core", receipts[0]) if receipts else None
    if not context or (int(context[2]), int(context[3])) < (3, 3):
        raise ValueError(f"expected desktop GL 3.3+ core, got {receipts[:1]}")
    if context[1] != expected_driver:
        raise ValueError(f"expected SDL video driver {expected_driver}, got {context[1]}")
    details = dict(expected_driver=expected_driver, driver=context[1], gl=f"{context[2]}.{context[3]} core")
    for index, field in enumerate(("vendor", "renderer", "version"), 1):
        entry = receipts[index:index+1]
        key, _, value = entry[0].partition(" ") if entry else ("", "", "")
        if key != field or not value.strip():
            raise ValueError(f"missing GL {field}: {entry}")
        details["gl_" + field] = value

    order = {"layer-a-high": color, "layer-b-high": BLUE, "z-a-high": color, "z-b-high": BLUE}
    expected = ["rgb %d %d %d" % color]
    expected.extend(f"order {label} %d %d %d" % rgb for label, rgb in order.items())
    expected.append("exit")
    if receipts[4:] != expected:
        raise ValueError(f"pixel/order/exit mismatch: expected {expected}, got {receipts[4:]}")
    details["order_pixels"] = {label: list(rgb) for label, rgb in order.items()}
    return details


def checked_swaps(path):
    expected = ((frame, kind) for frame in range(1, 31) for kind in ("enter", "swap", "exit"))
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["stage"] != "present" or row["domain"] != "core":
                continue
            kind = row["kind"]
            if kind == "event" and row["a"] == "6000":
                if row["b"] != "1":
                    raise ValueError(f"SDL_GL_SwapWindow failed at frame {row['frame']}")
                kind = "swap"
            elif kind not in ("enter", "exit"):
                continue
            want = next(expected, None)
            got = (int(row["frame"]), kind)
            if got != want:
                raise ValueError(f"unexpected present record: expected {want}, got {got}")
    missing = next(expected, None)
    if missing is not None:
        raise ValueError(f"incomplete present interval: expected {missing} before end of trace")
    return 30


def run(package, probe, output, color, decoy, expected_driver, trace):
    output.mkdir()
    with tempfile.TemporaryDirectory() as folder:
        package_copy = Path(folder) / "发行包"
        external = Path(folder) / "外部工作目录"
        assets = Path("Luminosa/Project")
        stage_package(package, package_copy)
        (external / assets).mkdir(parents=True)
        (package_copy / assets / "color.bmp").write_bytes(bmp(*color))
        (package_copy / assets / "blue.bmp").write_bytes(bmp(*BLUE))
        (external / assets / "color.bmp").write_bytes(bmp(*decoy))
        shutil.copyfile(probe, package_copy / assets / PROBE)
        env = dict(os.environ, WAG_SHOW_DIALOG="0", SDL_VIDEO_DRIVER=expected_driver)
        if os.name == "nt":
            env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        if trace:
            env["WAG_TRACE_CSV"] = str(output / "trace.csv")
        with (output / "stderr.log").open("wb") as err:
            try:
                result = subprocess.run([str(package_copy / ENGINE), "--non-interactive", "--no-focus-pause"],
                                        cwd=external, env=env, stderr=err, timeout=30, check=False)
            finally:
                log = package_copy / "engine.log"
                if log.is_file():
                    shutil.copyfile(log, output / "engine.log")
                if (external / "engine.log").is_file():
                    shutil.copyfile(external / "engine.log", output / "cwd-engine.log")
        result.check_returncode()
        lines = (output / "engine.log").read_text(encoding="utf-8-sig").splitlines()
        for line in lines:
            if line.startswith(("[L2]", "[L3]", "[L4]")) and not re.fullmatch(
                r"\[L2\]\[[^]]+\]\[draw\] 快照图片加载耗时偏高（L2）（package-root-pixel \| [0-9]+\.[0-9]+ ms）", line
            ):
                raise ValueError(f"unexpected engine diagnostic: {line}")
        receipts = [match[1] for line in lines
                    if (match := re.fullmatch(r"\[L1\]\[[^]]+\]\[script\] package-root (.+)", line))]
        observed = Path((external / "observed-root.txt").read_text(encoding="utf-8"))
        if not observed.is_absolute() or observed.resolve() != package_copy.resolve():
            raise ValueError(f"expected installation root {package_copy}, got {observed}")
        details = checked_receipts(receipts, expected_driver, color)
        return dict(package=str(package), default_root_verified=True, **details,
                    pixel=color, decoy=decoy, exit=result.returncode,
                    verified_swaps=checked_swaps(output / "trace.csv") if trace else None)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--package", required=True, type=Path)
    args.add_argument("--out", required=True, type=Path)
    args.add_argument("--expect-driver", choices=("windows",) if os.name == "nt" else ("x11", "wayland"),
                      required=os.name != "nt", default="windows" if os.name == "nt" else None,
                      help="request this SDL video backend and verify it on the active window")
    args.add_argument("--probe", type=Path, help="package_root_probe module (default: owning build/tests)")
    args.add_argument("--trace", action="store_true", help="also check SDL's return for each normal-frame swap")
    opts = args.parse_args()
    package, out = opts.package.resolve(), opts.out.resolve()
    build = release_build(package, require_trace=opts.trace, executable=ENGINE)
    probe = (opts.probe or build / "tests" / PROBE).resolve(strict=True)
    if out.is_relative_to(package):
        args.error("--out must be outside the runtime package")
    out.mkdir(parents=True)
    red, green = (255, 0, 0), (0, 255, 0)
    records = [run(package, probe, out / name, color, decoy, opts.expect_driver, opts.trace)
               for name, color, decoy in (("red", red, green), ("green", green, red))]
    (out / "summary.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for r in records:
        print(f"PASS {r['driver']} GL {r['gl']} ({r['gl_renderer']}) pixel={r['pixel']} "
              f"cwd-decoy={r['decoy']} draw-order=4/4 swaps={r['verified_swaps']}")


if __name__ == "__main__":
    main()
