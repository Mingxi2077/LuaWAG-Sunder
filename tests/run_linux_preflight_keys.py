"""Check two native Linux path keys through one scripts reload."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


NESTED = "WagLib/init.lua"
LITERAL = r"WagLib\init.lua"
BOOT = r'''
local files = ...
if type(files) == "string" then return SOURCE_RECEIPT end

local base = wag.install_root .. "/Luminosa/"
package.path = base .. "?.lua"
local stage = files and "hot" or "cold"
local function record(value)
    wag.log.info("path-key " .. stage .. " " .. value)
end
if files then
    record("keys " .. table.concat(files, "|"))
    -- The new VM must serve both require calls from this candidate alone.
    assert(os.remove(base .. "WagLib/init.lua"))
    assert(os.remove(base .. [[WagLib\init.lua]]))
end
record("bootstrap " .. SOURCE_RECEIPT)
for _, name in ipairs({"WagLib.init", [[WagLib\init]]}) do
    local ok, value = pcall(require, name)
    record(name .. " => " .. (ok and value or tostring(value):match("^[^\n]+")))
end
if files then
    wag.hook.on_frame_ext = function() wag.engine.exit() end
else
    local command = assert(io.open("debug/command.txt", "a"))
    assert(command:write("reload scripts\n"))
    assert(command:close())
end
wag.boot.run()
'''


def run(engine):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        binary = root / "LuaWAG"
        shutil.copy2(engine, binary)
        (root / "debug").mkdir()
        base = root / "Luminosa"
        (base / "WagLib").mkdir(parents=True)
        for path, receipt in ((NESTED, "nested"), (LITERAL, "literal")):
            (base / path).write_text(BOOT.replace("SOURCE_RECEIPT", f'"{receipt}"'), encoding="utf-8")
        subprocess.run([binary, "--control=debug", "--non-interactive", "--no-focus-pause"],
                       cwd=root, check=True, timeout=15)
        lines = (root / "engine.log").read_text(encoding="utf-8-sig").splitlines()
        actual = [line.split("[script] path-key ", 1)[1] for line in lines if "[script] path-key " in line]
        expected = [
            "cold bootstrap nested", "cold WagLib.init => nested", r"cold WagLib\init => literal",
            f"hot keys {NESTED}|{LITERAL}",
            "hot bootstrap nested", "hot WagLib.init => nested", r"hot WagLib\init => literal",
        ]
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
