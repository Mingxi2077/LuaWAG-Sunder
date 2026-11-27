"""Exercise package.path traversal and the selected install tree across a scripts reload."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


DRIVER = r'''
local root = wag.install_root
local base = root .. "/Luminosa/"
local function read(path)
    local f = assert(io.open(path, "rb"))
    local value = assert(f:read("*a"))
    assert(f:close())
    return value
end
local function write(path, value)
    local f = assert(io.open(path, "wb"))
    assert(f:write(value))
    assert(f:close())
end
local cold = read("debug/command.txt") == ""
local phase = cold and "cold" or "hot"
local function record(value) wag.log.info("path-walk " .. phase .. " " .. value) end
function GameInit()
    record("tree " .. TREE .. "/" .. read(root .. "/tree.txt"))
    if CASE == "search" then
        local external = root .. "/external/?.lua"
        local fallback = root .. "/fallback/?.lua"
        local saved = package.path
        for _, entry in ipairs({
            {"missing", base .. "missing/../?.lua;" .. external},
            {"file", base .. "plain/../?.lua;" .. external},
            {"born", base .. "born/../?.lua;" .. external},
            {"gone", base .. "gone/../?.lua;" .. external},
            {"nested", "Luminosa/sub/empty/../../?.lua;" .. external},
            {"deleted", base .. "sub/?.lua;" .. external},
            {"external-first", external .. ";" .. base .. "?.lua"},
            {"external-gone", base .. "gone/../../external/?.lua;" .. fallback},
            {"external-born", base .. "born/../../external/?.lua;" .. fallback},
        }) do
            package.loaded.m = nil
            package.path = entry[2]
            record(entry[1] .. " " .. require("m"))
        end
        package.path = saved
    end
    if cold and CASE == "reject" then write(base .. "Project/invalid_a.lua", "local =") end
end
local frame = 0
function ExtFrameFunc()
    frame = frame + 1
    if not cold then wag.engine.exit(); return end
    if frame == 1 then
        write("debug/command.txt", "reload scripts\n")
    elseif frame == 2 then
        local status = read(root .. "/debug/reload_status.json")
        if status:find('"phase":"rejected"', 1, true) then
            record("old VM after rejection")
            wag.engine.exit()
            return
        end
        assert(status:find('"phase":"ready"', 1, true), status)
        if CASE == "search" then
            assert(os.rename(base .. "gone", base .. "born"))
            assert(os.rename(base .. "sub", root .. "/removed"))
            assert(os.remove(base .. "m.lua"))
            write(root .. "/external/m.lua", 'return "external-hot"')
        elseif CASE == "retarget" then
            assert(os.rename("spare-link", "link"))
            assert(read("link/../cart/tree.txt") == "B")
            record("link now B")
        end
    end
end
'''


def run(engine, case):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        binary = work / engine.name
        shutil.copy2(engine, binary)
        for lib in engine.parent.glob("*.dll" if os.name == "nt" else "*.so*"):
            shutil.copy2(lib, work)
        if (engine.parent / "lib").is_dir():
            shutil.copytree(engine.parent / "lib", work / "lib", symlinks=True)
        a = work if case == "search" else work / "real/cart"
        b = work / "cart"
        for tree, root in ([("A", a)] if case == "search" else [("A", a), ("B", b)]):
            base = root / "Luminosa"
            shutil.copytree(engine.parent / "Luminosa/WagLib", base / "WagLib")
            (base / "Project").mkdir()
            (base / "Project/main.lua").write_text(
                f'local TREE, CASE = "{tree}", "{case}"\n' + DRIVER, encoding="utf-8")
            (root / "tree.txt").write_text(tree)
            (root / "debug").mkdir()
        if case == "search":
            base = a / "Luminosa"
            (base / "sub/empty").mkdir(parents=True)
            (base / "gone").mkdir()
            (base / "plain").touch()
            (a / "external").mkdir()
            (a / "fallback").mkdir()
            for path, value in [(base / "m.lua", "managed"), (base / "sub/m.lua", "sub"),
                                (a / "external/m.lua", "external"), (a / "fallback/m.lua", "fallback")]:
                path.write_text(f'return "{value}"')
            args = []
        else:
            (work / "debug").mkdir()
            (work / "real/nest").mkdir()
            if os.name == "nt":
                subprocess.run(["cmd", "/d", "/c", "mklink", "/J", "link", "real\\nest"],
                               cwd=work, check=True)
            else:
                (work / "link").symlink_to("real/nest", target_is_directory=True)
            if case == "retarget":
                (work / "spare-link").symlink_to("cart", target_is_directory=True)
                if not (work / "link/../cart").samefile(a):
                    raise AssertionError("initial --root did not resolve to A")
            if case == "bad-decoy":
                (b / "Luminosa/Project/invalid_b.lua").write_text("local =")
            args = ["--root=link/../cart"]
        (work / "debug/command.txt").touch()
        env = dict(os.environ, WAG_TRACE_CSV="trace.csv", WAG_PROBE_DIR=".")
        subprocess.run([binary, *args, "--control=debug", "--non-interactive", "--no-focus-pause"],
                       cwd=work, env=env, check=True, timeout=15)
        prefix = "[script] path-walk "
        selected = b if os.name == "nt" and case == "root" else a
        log = (selected / "engine.log").read_text(encoding="utf-8-sig").splitlines()
        errors = [line for line in log if line.startswith(("[L2]", "[L3]", "[L4]"))]
        if errors:
            raise AssertionError(f"{case}: unexpected engine diagnostics\n" + "\n".join(errors))
        if case == "retarget":
            link = work / "link"
            if not link.is_symlink() or not link.samefile(b) or not (link / "../cart").samefile(b):
                raise AssertionError("retargeted link and original --root must resolve to B")
        actual = [line.split(prefix, 1)[1] for line in log if prefix in line]
        status = json.loads((selected / "debug/reload_status.json").read_text(encoding="utf-8-sig"))
        expected = []
        for phase in ("cold", "hot"):
            if phase == "hot" and case == "reject":
                expected.append("cold old VM after rejection")
                break
            expected.append(f"{phase} tree " + ("B/B" if selected == b else "A/A"))
            if case == "retarget" and phase == "cold":
                expected.append("cold link now B")
            if case == "search":
                external = "external" if phase == "cold" else "external-hot"
                first = "managed" if os.name == "nt" else external
                for label, value in [("missing", first), ("file", first), ("born", first),
                                     ("gone", "managed"), ("nested", "managed"), ("deleted", "sub"),
                                     ("external-first", external),
                                     ("external-gone", external if os.name == "nt" or phase == "cold" else "fallback"),
                                     ("external-born", external if os.name == "nt" or phase == "hot" else "fallback")]:
                    expected.append(f"{phase} {label} {value}")
        want_status = ("rejected", 1) if case == "reject" else ("committed", 0)
        if (actual != expected or status["reload_id"] != 1 or
                (status["phase"], status["total_errors"]) != want_status):
            raise AssertionError(f"{case}: expected {expected!r}, {want_status}\ngot {actual!r}, {status}")
        if case == "reject":
            if not status["old_state_usable"] or status["errors"][0]["path"] != "Project/invalid_a.lua":
                raise AssertionError(status)
        print(f"{case}: {status['phase']} | " + " | ".join(actual))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    cases = ["search", "root"]
    if os.name != "nt":
        cases.extend(["reject", "bad-decoy", "retarget"])
    parser.add_argument("--case", choices=cases)
    args = parser.parse_args()
    for case in ([args.case] if args.case else cases):
        run(args.engine.resolve(), case)
