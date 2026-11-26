import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


TOOL = Path(__file__).resolve().parents[1] / "tools" / "build_bmp_frames.py"


def bmp(width, colors):
    # One 24-bit BGR row, padded to a four-byte boundary like draw_contract.
    row = b"".join(bytes(reversed(rgb)) for rgb in colors)
    row += b"\0" * (-len(row) % 4)
    return (struct.pack("<2sIHHI", b"BM", 54 + len(row), 0, 0, 54)
            + struct.pack("<IiiHHIIiiII", 40, width, 1, 1, 24, 0, len(row), 0, 0, 0, 0)
            + row)


def snapshot(directory):
    return {p.relative_to(directory): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in directory.rglob("*") if p.is_file()}


class BmpFramesTest(unittest.TestCase):
    def setUp(self):
        self.sdl = Path(os.environ["WAG_TEST_SDL3"]).resolve()
        self.lua = Path(os.environ["WAG_TEST_LUAJIT"]).resolve()
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.declaration = self.work / "local-input.json"
        self.out = self.work / "published"
        self.shared = self.work / "shared.bmp"
        self.initial = bmp(3, [(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        self.changed = bmp(3, [(255, 0, 0), (0, 255, 0), (255, 255, 0)])
        self.other = bmp(1, [(255, 255, 255)])
        self.shared.write_bytes(self.initial)
        (self.work / "other.bmp").write_bytes(self.other)
        self.spec = {"namespace": "test-game", "frames": {
            "walk": {"bmp": "shared.bmp", "rects": [[0, 0, 1, 1], [2, 0, 1, 1]]},
            "wide": {"bmp": "shared.bmp", "rects": [[1, 0, 2, 1]]},
            "sign": {"bmp": "other.bmp", "rects": [[0, 0, 1, 1]]},
        }}
        self.expected = {
            "walk": [[0, 0, 1, 1], [2, 0, 1, 1]],
            "wide": [[1, 0, 2, 1]],
            "sign": [[0, 0, 1, 1]],
        }

    def build(self, output=None, error=None, declaration=None):
        self.declaration.write_text(
            json.dumps(self.spec) if declaration is None else declaration, encoding="utf-8")
        run = subprocess.run(
            [sys.executable, str(TOOL), "--sdl3", str(self.sdl),
             str(self.declaration), str(output or self.out)],
            capture_output=True, text=True, cwd=self.work,
        )
        if error is not None:
            self.assertNotEqual(run.returncode, 0, run.stdout)
            self.assertIn(error, run.stderr)
            return
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def read_catalog(self, output=None):
        probe = self.work / "read_catalog.lua"
        probe.write_text("""
local root = assert(arg[1])
local catalog = assert(dofile(root .. "/catalog.lua"))
print(catalog.namespace)
for name, row in pairs(catalog.frames) do
    print(name, row.bmp, row.table)
    for _, rect in ipairs(dofile(root .. "/" .. row.table)) do
        print(rect.x, rect.y, rect.w, rect.h)
    end
end
""", encoding="utf-8")
        run = subprocess.run([str(self.lua), str(probe), str(output or self.out)],
                             capture_output=True, text=True, cwd=self.work)
        self.assertEqual(run.returncode, 0, run.stderr)
        namespace, *lines = run.stdout.splitlines()
        self.assertEqual(namespace, "test-game")
        bindings, rects = {}, {}
        for line in lines:
            cols = line.split("\t")
            if len(cols) == 3:
                name, image, table = cols
                bindings[name] = (image, table)
                rects[name] = []
            else:
                rects[name].append([int(field) for field in cols])
        return bindings, rects

    def assert_cold_equivalent(self):
        cold = self.work / "cold"
        self.assertEqual(self.build(cold)["built"], sorted(self.spec["frames"]))
        bindings, rects = self.read_catalog(cold)
        self.assertEqual(self.read_catalog(), (bindings, rects))
        live = {"catalog.lua"} | {p for row in bindings.values() for p in row}
        self.assertEqual({p.as_posix() for p in snapshot(cold)}, live)
        for path in live:
            self.assertEqual((self.out / path).read_bytes(), (cold / path).read_bytes(), path)

    def read_selected_colors(self):
        bindings, rects = self.read_catalog()
        selected = {"walk": 1, "wide": 0, "sign": 0}
        result = {}
        for name, frame in selected.items():
            # The fixture is one row of 24-bit BGR. Select by the emitted Lua rectangle.
            x, y, w, h = rects[name][frame]
            self.assertEqual((y, h), (0, 1))
            data = (self.out / bindings[name][0]).read_bytes()
            (offset,) = struct.unpack_from("<I", data, 10)
            result[name] = [tuple(reversed(data[i:i + 3]))
                            for i in range(offset + x * 3, offset + (x + w) * 3, 3)]
        return result

    def test_build_real_artifacts_then_noop_and_move_without_rebuild(self):
        self.assertEqual(self.build(), {
            "built": ["sign", "walk", "wide"], "reused": [], "decoded_sources": 2})
        bindings, rects = self.read_catalog()
        self.assertEqual(rects, self.expected)
        self.assertEqual(bindings["walk"][0], bindings["wide"][0])
        self.assertNotEqual(bindings["walk"][1], bindings["wide"][1])
        self.assertEqual((self.out / bindings["walk"][0]).read_bytes(), self.initial)
        self.assertEqual((self.out / bindings["sign"][0]).read_bytes(), self.other)
        # Set old mtimes so even a rewrite within one clock tick is detectable.
        for path in snapshot(self.out):
            os.utime(self.out / path, ns=(1_600_000_000_000_000_000,) * 2)
        before = snapshot(self.out)
        noop = {"built": [], "reused": ["sign", "walk", "wide"], "decoded_sources": 0}
        self.assertEqual(self.build(), noop)
        self.assertEqual(snapshot(self.out), before)
        self.shared.rename(self.work / "moved.bmp")
        for name in ("walk", "wide"):
            self.spec["frames"][name]["bmp"] = "moved.bmp"
        self.assertEqual(self.build(), noop)
        self.assertEqual(snapshot(self.out), before)

    def test_same_mtime_bytes_rebuild_both_branches_only(self):
        self.build()
        old, _ = self.read_catalog()
        self.assertEqual(self.read_selected_colors(), {
            "walk": [(0, 0, 255)], "wide": [(0, 255, 0), (0, 0, 255)],
            "sign": [(255, 255, 255)],
        })
        for path in old["sign"]:
            os.utime(self.out / path, ns=(1_600_000_000_000_000_000,) * 2)
        independent = [(self.out / p).stat().st_mtime_ns for p in old["sign"]]
        st = self.shared.stat()
        self.shared.write_bytes(self.changed)
        os.utime(self.shared, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(self.shared.stat().st_mtime_ns, st.st_mtime_ns)
        self.assertEqual(self.shared.stat().st_size, st.st_size)
        self.assertEqual(self.build(), {
            "built": ["walk", "wide"], "reused": ["sign"], "decoded_sources": 1})
        new, rects = self.read_catalog()
        self.assertEqual(rects, self.expected)
        self.assertEqual(new["sign"], old["sign"])
        self.assertEqual([(self.out / p).stat().st_mtime_ns for p in new["sign"]], independent)
        self.assertEqual(self.read_selected_colors(), {
            "walk": [(255, 255, 0)], "wide": [(0, 255, 0), (255, 255, 0)],
            "sign": [(255, 255, 255)],
        })
        for name in ("walk", "wide"):
            self.assertNotEqual(new[name][1], old[name][1])
            self.assertEqual((self.out / new[name][0]).read_bytes(), self.changed)
        self.assert_cold_equivalent()

    def test_rect_parameter_edit_rebuilds_only_its_branch(self):
        self.build()
        old, _ = self.read_catalog()
        self.spec["frames"]["wide"]["rects"] = [[0, 0, 2, 1]]
        self.assertEqual(self.build(), {
            "built": ["wide"], "reused": ["sign", "walk"], "decoded_sources": 1})
        new, rects = self.read_catalog()
        self.assertEqual(new["walk"], old["walk"])
        self.assertEqual(new["wide"][0], old["wide"][0])
        self.assertNotEqual(new["wide"][1], old["wide"][1])
        self.expected["wide"] = [[0, 0, 2, 1]]
        self.assertEqual(rects, self.expected)
        self.assert_cold_equivalent()

    def test_bad_bmp_or_out_of_bounds_does_not_publish(self):
        self.build()
        before = snapshot(self.out)
        # An earlier, valid branch is dirty too; it must not leak out of the candidate.
        (self.work / "other.bmp").write_bytes(bmp(1, [(0, 0, 0)]))
        for data, error in ((bmp(2, [(255, 0, 0), (0, 255, 0)]), "outside 2x1"),
                            (bmp(0, []), "dimensions"),
                            (b"BM", "decode")):
            with self.subTest(error=error):
                self.shared.write_bytes(data)
                self.build(error=error)
                self.assertEqual(snapshot(self.out), before)
                cold = self.work / "rejected"
                self.build(cold, error=error)
                self.assertFalse(cold.exists())

    def test_missing_declaration_source_is_not_an_explicit_remove(self):
        self.build()
        old, _ = self.read_catalog()
        before = snapshot(self.out)
        self.shared.rename(self.work / "offline.bmp")
        self.build(error="shared.bmp")
        self.assertEqual(snapshot(self.out), before)
        (self.work / "offline.bmp").rename(self.shared)
        del self.spec["frames"]["wide"]
        self.assertEqual(self.build(), {
            "built": [], "reused": ["sign", "walk"], "decoded_sources": 0})
        new, rects = self.read_catalog()
        self.assertEqual(new, {k: old[k] for k in ("sign", "walk")})
        del self.expected["wide"]
        self.assertEqual(rects, self.expected)
        self.assert_cold_equivalent()

    def test_reserved_namespace_is_rejected_before_publication(self):
        self.spec["namespace"] = "__test-game"
        self.build(error="reserved prefix '__'")
        self.assertFalse(self.out.exists())

    def test_duplicate_branch_is_rejected_before_publication(self):
        self.build(error="duplicate JSON key 'walk'", declaration="""{
            "namespace": "test-game",
            "frames": {
                "walk": {"bmp": "shared.bmp", "rects": [[0, 0, 1, 1]]},
                "walk": {"bmp": "other.bmp", "rects": [[0, 0, 1, 1]]}
            }
        }""")
        self.assertFalse(self.out.exists())

    def assert_modified_object_rejected(self, kind, change):
        self.build()
        bindings, _ = self.read_catalog()
        path = self.out / bindings["walk"][kind]
        original, st = path.read_bytes(), path.stat()
        modified = change(original)
        self.assertNotEqual(modified, original)
        self.assertEqual(len(modified), len(original))
        path.write_bytes(modified)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(path.stat().st_mtime_ns, st.st_mtime_ns)
        # A valid candidate change must not be written ahead of the integrity check.
        self.spec["frames"]["sign"]["rects"] *= 2
        before = snapshot(self.out)
        self.build(error=f"modified output: {path}")
        self.assertEqual(snapshot(self.out), before)
        path.write_bytes(original)
        self.spec["frames"]["sign"]["rects"].pop()
        self.assertEqual(self.build(), {
            "built": [], "reused": ["sign", "walk", "wide"], "decoded_sources": 0})

    def test_modified_bmp_output_is_not_reused(self):
        self.assert_modified_object_rejected(0, lambda _: self.changed)

    def test_modified_frame_table_output_is_not_reused(self):
        self.assert_modified_object_rejected(1, lambda original: original.replace(b"x = 2", b"x = 1"))


if __name__ == "__main__":
    unittest.main()
