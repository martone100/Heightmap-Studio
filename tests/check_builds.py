"""Comprueba los dos binarios, la interfaz Qt y una exportación desde el portable."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from project import Project


def check():
    stem = "Heightmap Studio_Windows_ALPHA_1.0_"
    portable = ROOT / "Windows_Builds" / (stem + "Portable.exe")
    installer = portable.with_name(stem + "Installer.exe")
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=str(work))
        subprocess.run([installer, "--verify"], check=True, timeout=120, env=env)
        subprocess.run([portable, "--smoke-test"], check=True, timeout=120, env=env)
        source = work / "world.png"
        image = Image.new("RGB", (192, 192), (84, 124, 164))
        ImageDraw.Draw(image).ellipse((25, 35, 170, 155), fill=(204, 220, 172))
        image.save(source)
        project = Project(rows=2, cols=2)
        project.o.resolution = 129
        project.o.sector_x = project.o.sector_z = 300
        project.o.formats = ["RAW16", "PNG16", "TIFF16", "Importador Unity"]
        project.import_files([source], whole=True)
        path = work / "prueba.ehmap"
        project.save(path)
        dest = work / "export"
        subprocess.run([portable, "--export-project", path, dest], check=True, timeout=180, env=env)
        reports = json.loads((dest / "Reports/seams.json").read_text("utf-8"))
        for fmt in ("RAW16", "PNG16", "TIFF16"):
            assert reports[fmt]["count"] == 4 and reports[fmt]["maximum"] == 0, fmt
        a = np.fromfile(dest / "Heightmaps/RAW16/row-1-column-1.r16", dtype="<u2").reshape(129, 129)
        for folder, ext in (("PNG16", "png"), ("TIFF16", "tif")):
            with (dest / "Heightmaps" / folder / ("row-1-column-1." + ext)).open("rb") as stream, Image.open(stream) as im:
                b = np.array(im)
            assert b.dtype == np.uint16 and np.array_equal(a, b)
        assert (dest / "Unity/ImportHeightmapTerrain.cs").is_file()
    print("Portable e instalador verificados. Exportación real de cuatro sectores en tres formatos.")


if __name__ == "__main__":
    check()
