"""Check native Project filenames through WagLib cold boot and one scripts reload."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


WAGLIB = Path(__file__).resolve().parents[1] / "runtime/Luminosa/WagLib"
DRIVER = r'''
local command = assert(io.open("debug/command.txt", "ab"))
local cold = assert(command:seek("end")) == 0
local files = wag.fs.list_files(wag.install_root .. "/Luminosa/Project", true)
wag.log.info("project-path " .. (cold and "cold" or "hot") .. " list " .. table.concat(files, "|"))
if cold then
    assert(command:write("reload scripts\n"))
else
    function ExtFrameFunc() wag.engine.exit() end
end
assert(command:close())
'''


def run(engine):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Control replies and diagnostic exports use the executable's directory.
        binary = root / engine.name
        shutil.copy2(engine, binary)
        for library in engine.parent.glob("*.dll" if os.name == "nt" else "*.so*"):
            shutil.copy2(library, root)
        lib = engine.parent / "lib"
        if lib.is_dir():
            shutil.copytree(lib, root / "lib", symlinks=True)
        (root / "debug").mkdir()
        base = root / "Luminosa"
        shutil.copytree(WAGLIB, base / "WagLib")
        (base / "Nosa").mkdir()
        (base / "Nosa/driver.lua").write_text(DRIVER, encoding="utf-8")
        project = base / "Project"
        (project / "part").mkdir(parents=True)
        (project / "part/foo.lua").write_text('wag.log.info("project-path loaded nested")', encoding="utf-8")

        listing = "part/foo.lua"
        loads = ["loaded nested"]
        if os.name != "nt":
            (project / r"part\foo.lua").write_text('wag.log.info("project-path loaded literal")', encoding="utf-8")
            listing += r"|part\foo.lua"
            loads.append("loaded literal")

        env = dict(os.environ, WAG_TRACE_CSV="trace.csv", WAG_PROBE_DIR=".")
        subprocess.run([binary, "--control=debug", "--non-interactive",
                        "--no-focus-pause"], cwd=root, env=env, check=True, timeout=15)
        log = (root / "engine.log").read_text(encoding="utf-8-sig")
        prefix = "[script] project-path "
        actual = [line.split(prefix, 1)[1] for line in log.splitlines() if prefix in line]
        expected = [f"cold list {listing}", *loads, f"hot list {listing}", *loads]
        if actual != expected:
            raise AssertionError(f"expected {expected!r}\nobserved {actual!r}")
        status = json.loads((root / "debug/reload_status.json").read_text(encoding="utf-8-sig"))
        if (status["reload_id"], status["phase"], status["total_errors"]) != (1, "committed", 0):
            raise AssertionError(status)
        print("\n".join(actual))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    run(parser.parse_args().engine)
