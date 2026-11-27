"""Run the real audio loader from outside a Linux package, with matching WAV names in cwd."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import wave


DIRECTORIES = (r"\music", r"\\server\share", "C:/music", r"C:\music", "music")
PROJECT = r'''
local audio = require("WagLib.audio")
function GameInit()
    local dirs = {DIRECTORIES}
    for _, dir in ipairs(dirs) do
        audio.set_dir(dir)
        local frames = math.floor(wag.audio.duration(audio.load("tone.wav")) * 44100 + 0.5)
        assert(frames == 256, dir .. " loaded " .. frames .. " frames")
    end
    wag.log.info("audio-set-dir verified " .. #dirs .. " package WAVs")
end
function ExtFrameFunc() wag.engine.exit() end
'''


def write_wav(path, frames):
    path.parent.mkdir(parents=True)
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, 44100, 0, "NONE", ""))
        out.writeframes(bytes(4 * frames))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    package = parser.parse_args().package.resolve(strict=True)
    with tempfile.TemporaryDirectory() as folder:
        root, cwd = Path(folder) / "发行包", Path(folder) / "cwd"
        shutil.copytree(package, root, symlinks=True,
                        ignore=shutil.ignore_patterns("Project", "debug", "*.log"))
        project = root / "Luminosa/Project"
        project.mkdir()
        entries = ", ".join("[[" + name + "]]" for name in DIRECTORIES)
        (project / "main.lua").write_text(PROJECT.replace("DIRECTORIES", entries), encoding="utf-8")
        for name in DIRECTORIES:
            write_wav(root / name / "tone.wav", 256)
            write_wav(cwd / name / "tone.wav", 512)
        env = dict(os.environ, SDL_AUDIO_DRIVER="dummy", SDL_VIDEO_DRIVER="offscreen", WAG_SHOW_DIALOG="0")
        result = subprocess.run([root / "LuaWAG", "--non-interactive", "--no-focus-pause"],
                                cwd=cwd, env=env, timeout=15)
        log = (root / "engine.log").read_text(encoding="utf-8-sig")
        if result.returncode or f"][script] audio-set-dir verified {len(DIRECTORIES)} package WAVs" not in log:
            raise AssertionError(log)
        print(f"PASS {len(DIRECTORIES)} native directory spellings selected the package WAV")


if __name__ == "__main__":
    main()
