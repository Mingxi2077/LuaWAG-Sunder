"""Opt-in project tool: copy BMP bytes and build LuaWAG frame tables."""

import argparse
import ctypes as c
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


RULE = "bmp-frame-table-v1"


class Surface(c.Structure):
    # Public SDL_Surface prefix, through h.
    _fields_ = [("flags", c.c_uint32), ("format", c.c_uint32),
                ("w", c.c_int), ("h", c.c_int)]


def open_decoder(path):
    sdl = c.CDLL(str(path.resolve()))
    sdl.SDL_IOFromConstMem.argtypes = [c.c_char_p, c.c_size_t]
    sdl.SDL_IOFromConstMem.restype = c.c_void_p
    sdl.SDL_LoadBMP_IO.argtypes = [c.c_void_p, c.c_bool]
    sdl.SDL_LoadBMP_IO.restype = c.POINTER(Surface)
    sdl.SDL_DestroySurface.argtypes = [c.POINTER(Surface)]
    sdl.SDL_DestroySurface.restype = None
    sdl.SDL_GetError.restype = c.c_char_p
    sdl.SDL_GetVersion.restype = c.c_int
    return sdl


def dimensions(sdl, source, data):
    stream = sdl.SDL_IOFromConstMem(data, len(data))
    surface = sdl.SDL_LoadBMP_IO(stream, True) if stream else None
    if not surface:
        error = sdl.SDL_GetError().decode("utf-8", errors="replace")
        raise ValueError(f"{source}: BMP decode failed: {error}")
    try:
        w, h = surface.contents.w, surface.contents.h
        if w <= 0 or h <= 0:
            raise ValueError(f"{source}: invalid BMP dimensions {w}x{h}")
        return w, h
    finally:
        sdl.SDL_DestroySurface(surface)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError(f"expected a namespace or logical name (letters, digits, _ or -): {value!r}")
    return value


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def frame_table(name, rects):
    if not 1 <= len(rects) <= 65535:
        raise ValueError(f"{name}: expected 1..65535 frames")
    lines = ["return {"]
    for index, (x, y, rw, rh) in enumerate(rects):
        if any(type(v) is not int or not 0 <= v <= 65535 for v in (x, y, rw, rh)):
            raise ValueError(f"{name}: frame {index} requires integers in 0..65535")
        if rw == 0 or rh == 0:
            raise ValueError(f"{name}: frame {index} {rects[index]} is empty")
        lines.append(f"    {{ x = {x}, y = {y}, w = {rw}, h = {rh} }},")
    return ("\n".join(lines) + "\n}\n").encode("ascii")


def check_object(path, expected):
    try:
        actual = path.read_bytes()
    except FileNotFoundError:
        return False
    if actual != expected:
        raise ValueError(f"modified output: {path}; restore it or build into a fresh directory")
    return True


def write_atomic(path, data):
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    pending = Path(temp.name)
    try:
        with temp:
            temp.write(data)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def build(declaration, output, sdl):
    spec = json.loads(declaration.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    namespace = identifier(spec["namespace"])
    if namespace.startswith("__"):
        raise ValueError("namespace cannot start with the engine's reserved prefix '__'")
    catalog = [f'return {{ namespace = "{namespace}", frames = {{']
    sources, sizes, checked_bmps, pending = {}, {}, {}, {}
    built, reused = [], []
    for name, entry in sorted(spec["frames"].items()):
        identifier(name)
        source = (declaration.parent / entry["bmp"]).resolve()
        if source.suffix.lower() != ".bmp":
            raise ValueError(f"{source}: expected a .bmp source")
        if source not in sources:
            data = source.read_bytes()
            sources[source] = (sha256(data).hexdigest(), data)
        digest, data = sources[source]
        rects = entry["rects"]
        key = sha256(json.dumps(
            [RULE, sdl.SDL_GetVersion(), namespace, "frames", name, digest, rects],
            separators=(",", ":"),
        ).encode("ascii")).hexdigest()
        bmp_path, lua_path = f"objects/{digest}.bmp", f"objects/{key}.lua"
        if digest not in checked_bmps:
            checked_bmps[digest] = check_object(output / bmp_path, data)
        bmp_exists = checked_bmps[digest]
        table_data = frame_table(name, rects)
        table_exists = check_object(output / lua_path, table_data)
        if bmp_exists and table_exists:
            reused.append(name)
        else:
            if digest not in sizes:
                sizes[digest] = dimensions(sdl, source, data)
            w, h = sizes[digest]
            for index, (x, y, rw, rh) in enumerate(rects):
                if x + rw > w or y + rh > h:
                    raise ValueError(f"{name}: frame {index} {rects[index]} outside {w}x{h}")
            if not table_exists:
                pending[lua_path] = table_data
            if not bmp_exists:
                pending[bmp_path] = data
            built.append(name)
        catalog.append(f'    ["{name}"] = {{ bmp = "{bmp_path}", table = "{lua_path}" }},')

    # Validate every branch before writing. Keep old objects so an older catalog
    # can still be consumed; only the atomically replaced catalog binds objects.
    catalog_data = ("\n".join(catalog) + "\n} }\n").encode("ascii")
    published = output / "catalog.lua"
    for path, data in pending.items():
        target = output / path
        target.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(target, data)
    if not published.is_file() or published.read_bytes() != catalog_data:
        output.mkdir(parents=True, exist_ok=True)
        write_atomic(published, catalog_data)
    return {"built": built, "reused": reused, "decoded_sources": len(sizes)}


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Local JSON example:
  {"namespace":"demo","frames":{"walk":{"bmp":"sprites.bmp","rects":[[0,0,16,16]]}}}
BMP paths are relative to the input. Omit a branch to unbind it.
Namespaces cannot start with the engine-reserved "__" prefix.
Use a fresh output directory for a cold build. Keep output outside the
engine's auto-scanned Lua directories; only catalog.lua binds live objects.
Modified BMP or frame-table outputs are rejected, not reused.

In GameInit, given the output directory root and a registered container class:
  local catalog = dofile(root .. "/catalog.lua")
  local branch = assert(catalog.frames.walk)
  local img = wag.image.load_from_file(catalog.namespace .. ":frames:walk", root .. "/" .. branch.bmp)
  wag.image.define_frames(img, dofile(root .. "/" .. branch.table))
  wag.container.spawn(pool, { class = 1, img = img, frame = 0 })
Use a distinct image name per branch, even when branches share the BMP.
Call wag.draw.emit_containers() in MainRenderFunc. Runtime loading/upload
is separate from the tool's built/reused/decoded_sources counts.""",
    )
    parser.add_argument("--sdl3", type=Path, required=True, help="SDL3 library from the engine build")
    parser.add_argument("declaration", type=Path, help="local JSON input (not an engine config)")
    parser.add_argument("output", type=Path, help="dedicated tool output directory")
    args = parser.parse_args()
    try:
        result = build(args.declaration, args.output, open_decoder(args.sdl3))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
