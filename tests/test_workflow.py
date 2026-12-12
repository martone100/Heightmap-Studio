import ctypes
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image, ImageDraw
from PySide6 import QtWidgets as W
from project import Project
from terrain import make_context
from exporter import export


class Workflow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        rgb = Image.new("RGB", (176, 176), (124, 172, 196))
        draw = ImageDraw.Draw(rgb)
        draw.ellipse((26, 35, 144, 157), fill=(204, 220, 172))
        draw.ellipse((89, 56, 124, 91), fill=(180, 155, 135))
        self.path = self.root / "row-1-column-1.png"
        rgb.save(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_grid_of_100(self):
        p = Project()
        p.o.resolution = 129
        p.o.quality = 16
        p.o.formats = ["RAW16"]
        p.o.sector_x = p.o.sector_z = 400
        p.o.amplitude = 20
        p.import_files([self.path], whole=True)
        result = export(make_context(p), self.root / "export")
        self.assertEqual((result["count"], result["maximum"]), (180, 0))

    def test_maximum_export(self):
        p = Project(rows=1, cols=1)
        p.o.resolution = 4097
        p.o.quality = 64
        p.o.ram = 512
        p.o.sector_x = p.o.sector_z = 800
        p.o.formats = ["RAW16"]
        p.import_files([self.path])
        dst = self.root / "export"
        export(make_context(p), dst)
        raw = dst / "Heightmaps/RAW16/row-1-column-1.r16"
        self.assertEqual(raw.stat().st_size, 4097**2 * 2)
        a = np.memmap(raw, mode="r", dtype="<u2", shape=(4097, 4097))
        self.assertGreater(a[1600, 2300], a[1600, 200])
        del a

    def test_desktop_flow(self):
        import studio
        app = W.QApplication.instance() or W.QApplication([])
        with patch.object(studio, "HOME", self.root / "home"):
            ui = studio.Studio(recovery=False)
            ui.show()
            ui.p.rows = ui.p.cols = 1
            ui.p.o.quality = 48
            ui.p.import_files([self.path])
            ui.forms()
            def wait():
                limit = time.monotonic() + 35
                while ui.worker and time.monotonic() < limit:
                    app.processEvents()
                    time.sleep(.015)
                self.assertIsNone(ui.worker)
                self.assertTrue(ui.ready, ui.status.text())
            with patch.object(ui, "msg", side_effect=lambda title, msg: self.fail(f"{title} {msg}")):
                ui.generate.click()
                wait()
                for mode in ("Original", "Corregida", "Elevaciones", "Confianza", "Curvas de nivel", "Malla 3D"):
                    ui.mode.setCurrentText(mode)
                    app.processEvents()
                    self.assertFalse(ui.atlas.grab().isNull())
                ui.mode.setCurrentText("Elevaciones")
                ui.select_page(5)
                ui.brushbox.setCurrentText("Elevar")
                ui.pick(.5, .5)
                wait()
                self.assertEqual(len(ui.p.edits), 1)
                ui.undo()
                wait()
                self.assertEqual(len(ui.p.edits), 0)
                ui.redo()
                wait()
                self.assertEqual(len(ui.p.edits), 1)
                ui.close()
