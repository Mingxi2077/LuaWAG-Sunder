"""Run the release executable against its packaged Lua runtime on an X11 desktop."""

import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time


FIXTURE = Path(__file__).with_name("linux_input_window.lua")


def command(*args, check=True):
    return subprocess.run(args, capture_output=True, text=True, timeout=8, check=check,
                          env=dict(os.environ, LC_ALL="C"))


def xdo(*args):
    return command("xdotool", *args).stdout.strip()


def window(*criteria):
    result = xdo("search", "--sync", "--onlyvisible", "--all", *criteria).splitlines()
    if len(result) != 1 or not result[0].isdecimal():
        raise RuntimeError(f"expected one test window for {criteria}, got {result}")
    return result[0]


def check_focus(label, wid):
    actual = xdo("getwindowfocus", "-f")
    # On WSLg FocusOut may precede the host assigning focus to the new window.
    deadline = time.monotonic() + 4
    while actual == "0" and time.monotonic() < deadline:
        time.sleep(0.02)
        actual = xdo("getwindowfocus", "-f")
    if actual != wid:
        raise RuntimeError(f"{label}: X11 focus expected {wid}, got {actual}")
    print(f"  {label}: X11 focus={actual}, expected={wid}", flush=True)


@contextmanager
def peer_window(root):
    peer = subprocess.Popen(["xmessage", "-title", root.name, "Sunder input focus target"], cwd=root)
    try:
        yield window("--name", f"^{re.escape(root.name)}$")
    finally:
        stop(peer)


def geometry(wid):
    fields = dict(line.split("=", 1) for line in xdo("getwindowgeometry", "--shell", wid).splitlines())
    return f"{fields['WIDTH']}x{fields['HEIGHT']}"


def iconic(wid):
    state = command("xprop", "-id", wid, "WM_STATE", "_NET_WM_STATE").stdout
    return "window state: Iconic" in state or "_NET_WM_STATE_HIDDEN" in state


@dataclass
class Frame:
    number: int
    branch: str
    state: str
    focus: str
    edge: str
    event: str
    down: str
    press: str
    release: str
    request: str
    output: str
    scene: str
    renders: int

    @classmethod
    def parse(cls, line):
        number, *fields, renders = line.rstrip("\n").split("\t")
        return cls(int(number), *fields, int(renders))


class Frames:
    def __init__(self, stream, process):
        self.stream = stream
        self.process = process
        self.last = None

    def wait(self, label, *, edge_kind=None, **values):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            line = self.stream.readline()
            if not line:
                if self.process.poll() is not None:
                    raise RuntimeError(f"{label}: engine exited {self.process.returncode}")
                time.sleep(0.01)
                continue
            row = Frame.parse(line)
            if row.state != row.branch or (self.last and
                    row.number != self.last.number + (row.branch == "normal")):
                raise AssertionError(f"{label}: wrong logic branch or frame progression: {self.last} -> {row}")
            self.last = row
            if edge_kind is not None and row.edge.partition("/")[0] != edge_kind:
                continue
            if all(getattr(row, k) == v for k, v in values.items()):
                return row
        raise AssertionError(f"{label}: expected {values}, last frame {self.last}")

    def focus_transition(self, label, edge, before, after):
        kind, focus, *_ = edge.split("/")
        callback = self.wait(label, edge_kind=kind)
        if (callback.edge, callback.focus, callback.branch) != (edge, focus, before):
            raise AssertionError(f"{label}: expected {edge} on {before} callback cycle, got {callback}")
        # Read one actual pipeline cycle. Paused cycles can share a logical frame number.
        following = self.wait(label)
        if (following.focus, following.branch) != (focus, after):
            raise AssertionError(f"{label}: expected {after} immediately after {callback}, got {following}")
        print(f"  {label}: {edge} on {before} frame={callback.number}, "
              f"next cycle {after} frame={following.number}", flush=True)
        return following

    def stable(self, label, *, first=None, rendering=True, **values):
        if first is None:
            first = self.wait(label, **values)
        elif any(getattr(first, k) != v for k, v in values.items()):
            raise AssertionError(f"{label}: expected {values}, got {first}")
        last = first
        for _ in range(3):
            row = self.wait(label)
            if (any(getattr(row, k) != v for k, v in values.items())
                    or row.renders != last.renders + int(rendering)):
                raise AssertionError(f"{label}: {first} -> {last} -> {row}")
            last = row
        print(f"  {label}: {first.number}..{last.number} {last.state} "
              f"focus={last.focus} output={last.output} scene={last.scene} "
              f"render_delta={last.renders - first.renders}", flush=True)

    def after_external_observation(self):
        # Only subsequent engine samples can speak for the just-observed WM state.
        self.stream.seek(0, os.SEEK_END)
        self.last = None


def exercise(game, root, frames, x11, focus_only):
    layout = dict(request="640x480", scene="320x120")

    def key(action, name):
        actual = xdo("getwindowfocus", "-f")
        if actual != game:
            raise RuntimeError(f"before {action} {name}: X11 focus moved from test window {game} to {actual}")
        command(x11, game, action, name)

    def focus_cycle(label, resumed):
        # Mapping and closing our peer lets the host WM route both focus transitions.
        start = frames.last.number
        with peer_window(root) as peer:
            first = frames.focus_transition(label + " loss", "lost/0/0", resumed, "paused")
            frames.stable(label + " loss", first=first, focus="0", state="paused", down="0")
            check_focus(label + " peer", peer)
            if focus_only:
                # WSLg can leave focus on the host after our peer closes.
                # Remap only the test client to ask for a real gain event.
                xdo("windowunmap", "--sync", game)
        if focus_only:
            xdo("windowmap", "--sync", game)
        first = frames.focus_transition(label + " gain", "gained/1", "paused", resumed)
        frames.stable(label + " return", first=first, focus="1", state=resumed, down="0")
        check_focus(label + " game", game)
        if resumed == "paused" and frames.last.number != start:
            raise AssertionError(f"user pause advanced from {start} to {frames.last.number}")

    frames.stable("initial", focus="1", state="normal", output="640x480", **layout)
    check_focus("initial game", game)
    if geometry(game) != "640x480":
        raise AssertionError(f"initial X11 client {geometry(game)}")

    key("keydown", "z")
    held = frames.wait("Z down", event="key_down", down="1", press="1", focus="1")
    print(f"  Z {held.event}: down={held.down} press={held.press} frame={held.number}", flush=True)
    focus_cycle("automatic pause", "normal")
    key("keyup", "z")
    if focus_only:
        key("key", "q")
        return

    key("key", "p")
    frames.stable("user pause", focus="1", state="paused")
    focus_cycle("user pause", "paused")
    key("key", "r")
    frames.stable("user resume", focus="1", state="normal")

    xdo("windowsize", "--sync", game, "704", "400")
    frames.stable("external resize", focus="1", state="normal", output="704x400", **layout)
    if geometry(game) != "704x400":
        raise AssertionError(f"resized X11 client {geometry(game)}")

    # Leave our helper focused throughout minimization.
    with peer_window(root) as peer:
        frames.focus_transition("before minimize loss", "lost/0/0", "normal", "paused")
        check_focus("before minimize", peer)
        xdo("windowminimize", game)
        deadline = time.monotonic() + 3
        while not iconic(game) and time.monotonic() < deadline:
            time.sleep(0.05)
        minimized = iconic(game)
        client = geometry(game)
        print(f"  minimize: WM iconic/hidden={minimized}, X11 client={client}", flush=True)
        if minimized:
            frames.after_external_observation()
            frames.stable("minimized", focus="0", state="paused", output=client,
                          rendering=0 not in map(int, client.split("x")), **layout)
            if not iconic(game):
                raise AssertionError("window left the minimized state during sampling")
        xdo("windowmap", "--sync", game)
    frames.focus_transition("restored focus gain", "gained/1", "paused", "normal")
    frames.stable("restored", focus="1", state="normal", output="704x400", **layout)

    # Ask the real server once. Record rejection, clamping or an observed zero client.
    zero = command(x11, game, "zero-height", "704", check=False)
    if zero.returncode and "BadValue" not in zero.stderr:
        raise RuntimeError(f"zero-height resize: {zero.stderr}")
    client = geometry(game)
    zero_client = 0 in map(int, client.split("x"))
    frames.after_external_observation()
    frames.stable("after zero-height request", rendering=not zero_client, output=client, **layout)
    print(f"  zero-height request: exit={zero.returncode}, X11 client={client}, "
          f"zero-size sleep={'observed' if zero_client else 'unverified'} "
          f"{zero.stderr.strip()}", flush=True)
    if client != "704x400":
        xdo("windowsize", "--sync", game, "704", "400")
    frames.stable("final geometry", focus="1", state="normal", output="704x400", **layout)
    key("keydown", "z")
    frames.wait("fresh Z down after restore", event="key_down", down="1", press="1", release="0")
    key("keyup", "z")
    frames.wait("fresh Z up after restore", event="key_up", down="0", press="0", release="1")
    key("key", "q")
    return minimized


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def run(exe, x11, focus_only):
    with tempfile.TemporaryDirectory(prefix="sunder-x11-") as directory, ExitStack() as cleanup:
        root = Path(directory)
        lumi = root / "Luminosa"
        (lumi / "Project").mkdir(parents=True)
        for name in ("WagLib", "Lumi"):
            shutil.copytree(exe.parent / "Luminosa" / name, lumi / name)
        binary = Path(shutil.copy2(exe, root / exe.name))
        shutil.copyfile(FIXTURE, lumi / "Project/main.lua")
        trace = root / "frames.tsv"
        trace.touch()
        proc = subprocess.Popen([binary, "--non-interactive"], cwd=root,
                                env=dict(os.environ, SDL_VIDEO_DRIVER="x11", WAG_SHOW_DIALOG="0"))
        cleanup.callback(stop, proc)
        try:
            actual = Path(f"/proc/{proc.pid}/exe").readlink()
            if actual != binary:
                raise RuntimeError(f"expected private executable {binary}, got {actual}")
            print(f"  pid={proc.pid} executable={actual}", flush=True)
            game = window("--pid", str(proc.pid), "--name", "^LuaWAG$")
            with trace.open(encoding="ascii") as stream:
                minimized = exercise(game, root, Frames(stream, proc), x11, focus_only)
            if proc.wait(timeout=6) != 0:
                raise RuntimeError(f"engine exited {proc.returncode}")
            return minimized
        except Exception:
            if trace.exists():
                markers = [line for line in trace.read_text().splitlines()
                           if line.split("\t")[4:6] != ["-", "-"]]
                print(f"focus/key callbacks: {markers[-12:]}", flush=True)
            print(f"X11 focus at failure: {xdo('getwindowfocus', '-f')}, "
                  f"engine pid={proc.pid}", flush=True)
            log = root / "engine.log"
            if log.exists():
                print("\n".join(log.read_text(encoding="utf-8-sig").splitlines()[-16:]), flush=True)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True, help="path to the packaged Linux executable")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--focus-only", action="store_true",
                        help="run only the held-Z, peer focus, automatic pause and resume scenario")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    exe = args.exe.resolve(strict=True)
    verified = 0
    with tempfile.TemporaryDirectory(prefix="sunder-x11-tool-") as build:
        x11 = Path(build) / "window-event"
        subprocess.run(["cc", FIXTURE.with_name("linux_input_x11.c"),
                        "-Wall", "-Wextra", "-lX11", "-o", x11], check=True)
        for i in range(1, args.rounds + 1):
            print(f"X11 round {i}/{args.rounds}: {exe}", flush=True)
            minimized = run(exe, x11, args.focus_only)
            if minimized:
                verified += 1
    print(f"host focus and automatic pause/resume {args.rounds}/{args.rounds}")
    if args.focus_only:
        raise SystemExit(0)
    print(f"geometry/restore {args.rounds}/{args.rounds}; WM minimization verified {verified}/{args.rounds}")
    raise SystemExit(0 if verified == args.rounds else 77)
