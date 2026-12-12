import copy
import json
import os


import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from project import Project, Mosaic, key
from terrain import make_context, reconstruct, quantize, repair
from exporter import export, validate, read_height
from projection import equirectangular


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.p = Project(rows=2, cols=2)
        self.p.o.resolution = 129
        self.p.o.sector_x = 400
        self.p.o.sector_z = 600
        self.p.o.quality = 96
        self.p.o.formats = ["RAW16", "PNG16", "TIFF16", "Máscaras", "Importador Unity"]
        self.p.o.auto_circle = False
        whole = Image.new("RGB", (192, 192), (252, 252, 244))
        draw = ImageDraw.Draw(whole)
        draw.ellipse((1, 1, 190, 190), fill=(84, 124, 164))
        draw.ellipse((32, 28, 155, 158), fill=(204, 220, 172))
        draw.ellipse((53, 52, 79, 80), fill=(124, 172, 196))
        draw.line((78, 67, 113, 67, 147, 72), fill=(124, 172, 196), width=2)
        draw.ellipse((93, 24, 107, 38), fill=(180, 155, 135))
        draw.ellipse((96, 25, 103, 34), fill=(252, 252, 252))
        draw.rectangle((123, 20, 125, 22), fill=(204, 220, 172))
        draw.line((24, 119, 63, 119), fill=(110, 132, 95), width=1)
        self.img = whole
        paths = []
        for r in range(2):
            for c in range(2):
                suffix = ".webp" if r == 0 and c == 1 else ".png"
                path = self.root / f"row-{r + 1}-column-{c + 1}{suffix}"
                part = whole.crop((c * 96, r * 96, c * 96 + 96, r * 96 + 96))
                if r == 1 and c == 0:
                    part = part.convert("RGBA")
                if r == 1 and c == 1:
                    part = part.resize((95, 96))
                part.save(path, lossless=True)
                paths.append(path)
        self.notes = self.p.import_files(paths)

    def tearDown(self):
        self.temp.cleanup()

    def data(self):
        ctx = make_context(self.p)
        xy = (np.arange(192, dtype="f") + .5) / 96
        return ctx, reconstruct(ctx, xy, xy)

    def test_numeric_grid_import_and_diagnostics(self):
        p = Project(rows=1, cols=10)
        names = ["row-1-column-10.png", "row-1-column-1.png", "row-2-column-1.png", "row-1-column-8.webp", "bad.png"]
        for n in names:
            self.img.save(self.root / n)
        (self.root / names[3]).write_bytes(b"corrupt")
        notes = p.import_files([self.root / n for n in names + [names[0]]])
        self.assertEqual(set(p.tiles), {"1,1", "1,10"})
        self.assertTrue(all(any(s in n for n in notes) for s in ("Ilegible", "Duplicado", "Fuera de", "Ausentes: 8", "Sin coordenadas")))
        self.assertTrue(self.p.tiles["2,1"].alpha)
        self.assertEqual(self.p.tiles["2,2"].width, 95)
        self.assertEqual(self.p.tiles["1,2"].fmt, "WEBP")

    def test_topography_and_snow(self):
        ctx, d = self.data()
        for layer, y, x in [("ext", 3, 3), ("ocean", 94, 12), ("lake", 65, 64), ("river", 67, 101), ("land", 21, 124), ("land", 28, 100)]:
            self.assertTrue(d[layer][y, x], (layer, y, x))
        self.assertFalse(d["ext"][28, 100])
        self.assertGreater(d["height"][28, 100], 2000)
        self.assertGreater(d["height"][65, 64], self.p.o.sea)
        self.assertLess(d["height"][94, 12], 0)
        self.assertLess(d["height"][94, 12], d["height"][94, 30])
        self.assertFalse(d["valid"][3, 3])
        self.assertTrue(np.isfinite(d["height"]).all())

    def test_lines_and_islands(self):
        rgb = np.array(self.img)
        xy = (np.arange(192, dtype="f") + .5) / 96
        out, mask = repair(self.p, rgb, xy, xy)
        self.assertGreater(mask[119, 40:62].sum(), 10)
        self.assertLess(np.linalg.norm(out[119, 54].astype(float) - rgb[118, 54]), np.linalg.norm(rgb[119, 54].astype(float) - rgb[118, 54]))
        self.assertEqual(mask[67, 101], 0)
        self.assertTrue(np.array_equal(out[21, 124], rgb[21, 124]))

    def test_white_sector_missing_and_alpha(self):
        self.p = Project(rows=4, cols=4)
        self.p.o.quality = 32
        path = self.root / "row-1-column-1.png"
        Image.new("RGB", (64, 64), (252, 252, 244)).save(path)
        self.p.import_files([path])
        ctx = make_context(self.p)
        xy = (np.arange(128, dtype="f") + .5) / 32
        d = reconstruct(ctx, xy, xy)
        self.assertTrue(d["ext"][0, 0])
        self.assertFalse(d["present"][10, 50])
        self.assertFalse(d["ext"][10, 50])
        self.assertEqual(d["height"][0, 0], self.p.o.minimum)
        self.p.o.outside = "Océano profundo"
        self.assertTrue(reconstruct(ctx, xy, xy)["valid"][0, 0])

    def test_rotated_global_and_project_roundtrip(self):
        p = Project(rows=2, cols=2)
        path = self.root / "world.png"
        self.img.save(path)
        p.import_files([path], whole=True)
        p.tiles["1,1"].rotation = 90
        p.tiles["1,1"].mirror = True
        p.edits = [dict(tool="Elevar", x=.7, y=.7, radius=.25, value=50)]
        dst = self.root / "saved" / "atlas.ehmap"
        p.save(dst)
        loaded = Project.load(dst)
        self.assertEqual(p.signature(), loaded.signature())
        a = Mosaic(p).sample(np.array([.3]), np.array([.7]))
        self.assertTrue(np.array_equal(a, Mosaic(loaded).sample(np.array([.3]), np.array([.7]))))

    def test_linear_scale(self):
        self.assertEqual(quantize(np.array([-9000, -8000, 0, 8000, 9000]), self.p.o).tolist(), [0, 0, 32768, 65535, 65535])

    def test_export_bytes_orientation_edges_resume(self):
        p = self.p
        o = p.o
        o.amplitude = 150
        o.submarine = 220
        o.thermal = 2
        o.hydraulic = 3
        o.endian = "Big"
        o.flip = True
        o.formats += ["Global"]
        ctx = make_context(p)
        dest = self.root / "output"
        def interrupt(n, total, msg):
            if n == 1:
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            export(ctx, dest, interrupt)
        checkpoint = json.loads((dest / ".eh-export.json").read_text())
        self.assertEqual(len(checkpoint["done"]), 1)
        raw = next((dest / "Heightmaps/RAW16").glob("*"))
        old = raw.stat().st_mtime_ns
        report = export(ctx, dest)
        self.assertEqual(raw.stat().st_mtime_ns, old)
        self.assertEqual((report["count"], report["maximum"], report["incorrect"]), (4, 0, 0))
        m = json.loads((dest / "Metadata/world_metadata.json").read_text())
        self.assertEqual(m["tiles"][0]["position"], [0, -8000, 600])
        arrays = []
        for t in m["tiles"]:
            files = t["files"]
            h = read_height(dest / files["RAW16"], "RAW16", o)
            a = np.array(Image.open(dest / files["PNG16"]))
            self.assertEqual(a.dtype, np.uint16)
            self.assertTrue(np.array_equal(a, np.asarray(h)[::-1]))
            self.assertTrue(np.array_equal(a, np.array(Image.open(dest / files["TIFF16"]))))
            self.assertEqual((dest / files["RAW16"]).read_bytes(), a.astype(">u2").tobytes())
            self.assertGreater(np.unique(a).size, 256)
            arrays.append(h.copy())
        self.assertEqual(len({arrays[0][-1, -1], arrays[1][-1, 0], arrays[2][0, -1], arrays[3][0, 0]}), 1)
        globe = np.fromfile(dest / "Heightmaps/Global/world.r16", ">u2").reshape(257, 257)[::-1]
        self.assertTrue(np.array_equal(globe[:129, :129], arrays[0]))
        changed = np.array(Image.open(dest / m["tiles"][0]["files"]["PNG16"]))
        changed[20, -1] ^= 37
        Image.fromarray(changed).save(dest / m["tiles"][0]["files"]["PNG16"])
        self.assertEqual(validate(dest, m["tiles"], o, "PNG16")["incorrect"], 1)
        self.assertEqual(export(ctx, dest)["maximum"], 0)

    def test_sparse_border_and_endianness(self):
        self.p.tiles.pop("1,2")
        self.p.tiles.pop("2,1")
        self.p.o.mode = "Plano"
        self.p.o.formats = ["RAW16"]
        dest = self.root / "sparse"
        ctx = make_context(self.p)
        export(ctx, dest)
        raw = np.fromfile(dest / "Heightmaps/RAW16/row-1-column-1.r16", "<u2").reshape(129, 129)
        self.assertGreater(raw[95, -1], 0)
        self.assertTrue((dest / "Masks/Validity/row-1-column-1.png").exists())
        self.assertFalse((dest / "Heightmaps/RAW16/row-1-column-2.r16").exists())

    def test_projection_and_edits(self):
        self.p.o.mode = "Planetario"
        self.p.o.projection = "Ortográfica"
        ctx, d = self.data()
        heights, valid = equirectangular(ctx, d, 256)
        self.assertTrue(valid[64, 128])
        self.assertFalse(valid[:, :64].any() or valid[:, 192:].any())
        self.assertGreater(valid.mean(), .35)  # La ilustración deja un anillo sin datos dentro del disco.
        self.p.edits.append(dict(tool="Elevar", x=1, y=1, radius=.2, value=200))
        ctx, e = self.data()
        self.assertGreater(e["height"][95, 95], d["height"][95, 95] + 150)

    def test_bounded_maximum_resolution(self):
        self.p.rows = self.p.cols = 1
        self.p.tiles = {"1,1": self.p.tiles["1,1"]}
        self.p.o.ram = 256
        self.p.o.resolution = 4097
        self.p.o.formats = ["RAW16"]
        ctx = make_context(self.p)
        from exporter import Blocks
        blocks = Blocks(ctx, lambda: None)
        for i in range(8):
            d = blocks.get(i, 0)
        self.assertEqual(d["height"].shape, (128, 128))
        self.assertLess(sum(a.nbytes for v in blocks.cache.values() for a in v.values()), 2 * 1024**2)

    def test_external_cache_decodes_rgba_once(self):
        from sources import large_map
        self.p.o.cache_dir = str(self.root / "cache")
        src = self.root / "row-2-column-1.png"
        mapped = large_map(src, self.p.o)
        with Image.open(src) as original:
            np.testing.assert_array_equal(mapped, np.asarray(original.convert("RGBA")))
        del mapped
        def unexpected(*args):
            self.fail("Se volvió a decodificar una fuente en caché.")
        restored = large_map(src, self.p.o, unexpected)
        self.assertEqual(restored.shape, (96, 96, 4))
        del restored

    def test_diagonal_only_corner_validation(self):
        p = self.p
        p.tiles.pop("1,2")
        p.tiles.pop("2,1")
        p.o.formats = ["RAW16"]
        dst = self.root / "diagonal"
        result = export(make_context(p), dst)
        self.assertEqual((result["count"], result["corners"], result["bad_corners"]), (0, 1, []))
        m = json.loads((dst / "Metadata/world_metadata.json").read_text())
        raw = dst / m["tiles"][0]["files"]["RAW16"]
        with raw.open("r+b") as f:
            f.seek(-2, 2)
            original = int.from_bytes(f.read(2), "little")
            f.seek(-2, 2)
            f.write((original ^ 1).to_bytes(2, "little"))
        self.assertEqual(validate(dst, m["tiles"], p.o, "RAW16")["bad_corners"], [dict(grid_row=1, grid_column=1, delta=1)])

    def test_real_tiles_if_provided(self):
        import re
        root = Path(os.environ.get("HEIGHTMAP_STUDIO_MAP_DIR", Path(__file__).resolve().parents[2]))
        paths = []
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("Library", "Temp", "Logs", "Windows_Builds", "Heightmap_Export")]
            paths.extend(Path(folder) / f for f in files if re.search(r"row-\d+-column-\d+.*\.(png|webp)$", f, re.I))
        if not paths:
            self.skipTest("No hay sectores reales junto al proyecto.")
        p = Project()
        p.import_files(paths)
        self.assertTrue(p.tiles)
        p.o.resolution = 129
        p.o.formats = ["RAW16"]
        p.o.profile = "TerreSculptor"
        report = export(make_context(p), self.root / "real")
        self.assertEqual(report["maximum"], 0)
        self.assertFalse(report["bad_corners"])
