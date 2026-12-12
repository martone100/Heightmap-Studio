"""Mide el tiempo, las uniones y el pico de memoria de cuatro sectores a máxima resolución."""
import ctypes
import sys
import tempfile
import time
from pathlib import Path
from ctypes import wintypes

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project import Project
from terrain import make_context
from exporter import export


class Counters(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in ("peak", "rss", "quota_peak", "quota", "nonpaged_peak", "nonpaged", "pagefile", "pagefile_peak")
    ]


def run():
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        p = Project(rows=2, cols=2)
        for r in range(2):
            for c in range(2):
                image = Image.new("RGB", (2048 if c == 0 else 2043, 2048 if r == 0 else 2045), (124, 172, 196))
                draw = ImageDraw.Draw(image)
                for x, y, rx, ry, col in [(2450, 1830, 1300, 950, (204, 220, 172)), (1980, 1870, 260, 260, (180, 155, 135))]:
                    draw.ellipse((x - c * 2048 - rx, y - r * 2048 - ry, x - c * 2048 + rx, y - r * 2048 + ry), fill=col)
                image.save(root / f"row-{r + 1}-column-{c + 1}.png")
        p.import_files(root.glob("*.png"))
        p.o.sector_x = p.o.sector_z = 2500
        p.o.amplitude = 72
        p.o.submarine = 40
        p.o.thermal = p.o.hydraulic = 2
        p.o.ram = 1024
        p.o.formats = ["RAW16"]
        start = time.monotonic()
        report = export(make_context(p), root / "out")
        elapsed = time.monotonic() - start
        assert report["count"] == 4 and report["maximum"] == 0 and not report["bad_corners"]
        memory = Counters()
        memory.size = ctypes.sizeof(memory)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(memory), memory.size):
            raise ctypes.WinError()
        print(f"4 x 4097: {elapsed:.1f} s, pico {memory.peak / 2**20:.1f} MiB, "
              f"{report['count']} uniones, {report['corners']} vértices compartidos, diferencia máxima 0 U16.")


if __name__ == "__main__":
    run()
