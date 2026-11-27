"""Exercise the MinGW runtime deployment with the package's real PE imports, without a window."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    package = args.package.resolve(strict=True)
    build = package.parent.parent
    cache = dict(re.findall(r"^(CMAKE_(?:COMMAND|CXX_COMPILER|OBJDUMP)):[^=]+=(.+)$",
                            (build / "CMakeCache.txt").read_text(encoding="utf-8"), re.M))
    tools = Path(cache["CMAKE_CXX_COMPILER"]).parent
    objdump = Path(cache["CMAKE_OBJDUMP"])
    system = Path(os.environ["SystemRoot"]) / "System32"
    child_env = dict(os.environ, PATH=str(system), LC_ALL="C")
    with tempfile.TemporaryDirectory(dir=build) as folder:
        work = Path(folder)
        outside = work / "outside"
        outside.mkdir()
        for name in ("package", "windows", "发行包"):
            dest = work / name
            dest.mkdir()
            exe = dest / "LuaWAG.exe"
            # The production build stages the same direct DLLs before running the closure script.
            for filename in (exe.name, "SDL3.dll", "lua51.dll"):
                shutil.copyfile(package / filename, dest / filename)
            subprocess.run([cache["CMAKE_COMMAND"], "-DCMAKE_GET_RUNTIME_DEPENDENCIES_TOOL=objdump",
                            f"-DCMAKE_GET_RUNTIME_DEPENDENCIES_COMMAND={objdump}",
                            f"-DWAG_EXE={exe}", f"-DWAG_DEST_DIR={dest}",
                            f"-DWAG_APP_DIR={dest}", f"-DWAG_MINGW_BIN={tools}",
                            "-P", ROOT / "cmake/copy_runtime_closure.cmake"], env=child_env, check=True)

            pending = [exe]
            inspected = set()
            while pending:
                binary = pending.pop()
                if binary in inspected:
                    continue
                inspected.add(binary)
                listing = subprocess.check_output([objdump, "-p", binary.name], cwd=dest, env=child_env)
                for raw in re.findall(rb"DLL Name: ([^\r\n]+)", listing):
                    dll = raw.strip().decode("ascii")
                    if dll.lower().startswith(("api-ms-", "ext-ms-")) or (system / dll).is_file():
                        continue
                    dependency = dest / dll
                    if not dependency.is_file():
                        raise AssertionError(f"{name}: {binary.name} needs missing {dll}")
                    pending.append(dependency)
            shipped = set(dest.glob("*.dll"))
            if shipped != inspected - {exe}:
                raise AssertionError(f"{name}: unexpected DLLs in {sorted(f.name for f in shipped)}")

            # Load the application's SDL in a fresh OS process. Its own directory and
            # System32 suffice; neither the working directory nor a developer PATH helps.
            subprocess.run([sys.executable, "-I", "-B", "-c",
                            "import ctypes,sys; s=ctypes.CDLL(sys.argv[1]); "
                            "assert s.SDL_GetVersion() >= 3004000", dest / "SDL3.dll"],
                           cwd=outside, env=child_env, check=True)
            print(f"PASS {name}: {', '.join(sorted(f.name for f in shipped))}")


if __name__ == "__main__":
    main()
