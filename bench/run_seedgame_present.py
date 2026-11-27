"""Capture three independent SeedGame runs with the PresentMon service frame API."""

import argparse
from contextlib import ExitStack, contextmanager
import csv
import ctypes as C
import json
from pathlib import Path
import subprocess
import sys
import time

from run_phase3_reload import Windows
from run_seedgame_render import launch, release_build, validate
from seedgame_present import CAPTURE_VERSION, DRAIN_SECONDS


# PresentMonAPI.h, API 3.3. These are PM_METRIC identifiers and frame-event types.
METRICS = (
    ("PROCESS_ID", 89, C.c_uint32), ("SWAP_CHAIN_ADDRESS", 1, C.c_uint64),
    ("PRESENT_START_QPC", 77, C.c_uint64), ("BETWEEN_DISPLAY_CHANGE", 80, C.c_double),
    ("UNTIL_DISPLAYED", 81, C.c_double), ("DISPLAYED_TIME", 17, C.c_double),
    ("DROPPED_FRAMES", 16, C.c_uint8), ("PRESENT_MODE", 20, C.c_int32),
    ("PRESENT_RUNTIME", 21, C.c_int32), ("APPLICATION", 0, C.c_char * 260),
)
BATCH = 128
CAPTURE_SECONDS = 150


class Version(C.Structure):
    _fields_ = [(name, C.c_uint16) for name in ("major", "minor", "patch")] + [
        ("tag", C.c_char * 22), ("hash", C.c_char * 8), ("config", C.c_char * 4)]


class QueryElement(C.Structure):
    _fields_ = [("metric", C.c_int32), ("stat", C.c_int32), ("device", C.c_uint32),
                ("index", C.c_uint32), ("offset", C.c_uint64), ("size", C.c_uint64)]


class Frame(C.Structure):
    _fields_ = [(name, kind) for name, _, kind in METRICS]


def check_status(status, function, args):
    if status:
        raise RuntimeError(f"{function.__name__} returned PM_STATUS {status}")
    return status


def load_api(path):
    dll = C.CDLL(str(path.resolve(strict=True)))
    ptr, handle, u32 = C.POINTER, C.c_void_p, C.c_uint32
    signatures = {
        "pmGetApiVersion": [ptr(Version)],
        "pmOpenSessionWithPipe": [ptr(handle), C.c_char_p], "pmCloseSession": [handle],
        "pmRegisterFrameQuery": [handle, ptr(handle), ptr(QueryElement), C.c_uint64, ptr(u32)],
        "pmFreeFrameQuery": [handle], "pmStartTrackingProcess": [handle, u32],
        "pmConsumeFrames": [handle, u32, ptr(C.c_uint8), ptr(u32)],
        "pmStopTrackingProcess": [handle, u32],
    }
    for name, args in signatures.items():
        function = getattr(dll, name)
        function.argtypes, function.restype, function.errcheck = args, C.c_int32, check_status
    version = Version()
    dll.pmGetApiVersion(C.byref(version))
    api_version = f"{version.major}.{version.minor}.{version.patch}"
    if version.major != 3 or version.minor < 3:
        raise ValueError(f"PresentMon API {api_version} is incompatible with the 3.3 frame query")
    return dll, api_version


@contextmanager
def frame_query(dll, pipe):
    session, query = C.c_void_p(), C.c_void_p()
    elements = (QueryElement * len(METRICS))(*(QueryElement(metric) for _, metric, _ in METRICS))
    stride = C.c_uint32()
    with ExitStack() as cleanup:
        dll.pmOpenSessionWithPipe(C.byref(session), pipe.encode("utf-8"))
        if not session:
            raise RuntimeError("pmOpenSessionWithPipe returned a null session")
        cleanup.callback(dll.pmCloseSession, session)
        dll.pmRegisterFrameQuery(session, C.byref(query), elements, len(elements), C.byref(stride))
        if not query:
            raise RuntimeError("pmRegisterFrameQuery returned a null query")
        cleanup.callback(dll.pmFreeFrameQuery, query)
        for element, (name, _, kind) in zip(elements, METRICS):
            expected = (getattr(Frame, name).offset, C.sizeof(kind))
            if (element.offset, element.size) != expected:
                raise ValueError(f"{name}: API offset/size {(element.offset, element.size)}, expected {expected}")
        if stride.value != C.sizeof(Frame):
            raise ValueError(f"API frame stride {stride.value}, expected {C.sizeof(Frame)}")
        yield session, query


def observe_process(dll, session, query, game, folder, clock):
    frames = (Frame * BATCH)()
    buffer = C.cast(frames, C.POINTER(C.c_uint8))
    names = [name for name, _, _ in METRICS]
    with (folder / "frame-events.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(names)
        dll.pmStartTrackingProcess(session, game.pid)
        try:
            ready = clock.now()
            exit_seen = None
            total = 0
            while True:
                count = C.c_uint32(BATCH)
                dll.pmConsumeFrames(query, game.pid, buffer, C.byref(count))
                if count.value > BATCH:
                    raise ValueError(f"pmConsumeFrames returned {count.value} records for {BATCH} slots")
                read_at = clock.now()
                for frame in frames[:count.value]:
                    writer.writerow([getattr(frame, name) for name in names[:-1]] +
                                    [frame.APPLICATION.decode("utf-8")])
                total += count.value
                if exit_seen is None and game.poll() is not None:
                    exit_seen = clock.now()
                if exit_seen is not None and read_at - exit_seen >= DRAIN_SECONDS * clock.hz and count.value < BATCH:
                    break
                if read_at - ready >= CAPTURE_SECONDS * clock.hz:
                    raise TimeoutError(f"PID {game.pid}: capture exceeded {CAPTURE_SECONDS}s after {total} events")
                if count.value < BATCH:
                    time.sleep(.04)
        finally:
            dll.pmStopTrackingProcess(session, game.pid)
    return dict(pid=game.pid, tracking_ready_qpc=ready, exit_observed_qpc=exit_seen,
                last_read_qpc=read_at, events=total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--middleware", required=True, type=Path, help="loadable matching PresentMonAPI2 DLL")
    parser.add_argument("--pipe", required=True, help=r"service pipe base, e.g. \\.\pipe\pm2_igs")
    parser.add_argument("--package", required=True, type=Path, help="Release build/bin/<package>")
    parser.add_argument("--out", required=True, type=Path, help="new runs directory outside the package")
    args = parser.parse_args()
    package, out = args.package.resolve(), args.out.resolve()
    if out.is_relative_to(package):
        parser.error("--out must be outside the package")
    build = release_build(package)
    pipe = args.pipe if args.pipe.startswith("\\\\") else "\\\\.\\pipe\\" + args.pipe
    dll, version = load_api(args.middleware)
    clock = Windows()
    rounds = []
    with frame_query(dll, pipe) as (session, query):
        out.mkdir(parents=True, exist_ok=False)
        for number in range(1, 4):
            folder = out / f"{number}-seedgame"
            folder.mkdir()

            def observe(game):
                record = observe_process(dll, session, query, game, folder, clock)
                rounds.append(dict(prelaunch_qpc=prelaunch_qpc, **record))

            prelaunch_qpc = clock.now()
            launch(package, folder, observe)
            validate(folder)
            print(f"{folder.name}: PID {rounds[-1]['pid']}, {rounds[-1]['events']} frame events", flush=True)
    capture = dict(capture_version=CAPTURE_VERSION, qpc_hz=clock.hz, api_version=version, middleware=str(args.middleware.resolve()),
                   pipe=pipe, package=str(package), build=str(build), build_type="Release",
                   trace=False, probe=False, runs=rounds, scope="Raw PresentMon frame events for each "
                   "launched PID. Tracking starts after process creation. Drain for two seconds after "
                   "observed exit. Display timing is inferred by the service.")
    (out / "capture.json").write_text(json.dumps(capture, indent=2) + "\n", encoding="utf-8")
    subprocess.run([sys.executable, str(Path(__file__).with_name("seedgame_present.py")),
                    "--runs", str(out)], check=True)


if __name__ == "__main__":
    main()
