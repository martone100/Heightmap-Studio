"""Lectura validada de fuentes y caché RGBA en disco para mapamundis grandes."""
import hashlib
import os
import shutil
import uuid
from pathlib import Path

import numpy as np
import png
from PIL import Image, ImageOps


def metadata(path):
    # Leer IHDR directamente evita que una cabecera desmesurada reserve una imagen.
    with open(path, "rb") as f:
        header = f.read(33)
    if header.startswith(b"\x89PNG\r\n\x1a\n") and header[12:16] == b"IHDR":
        w, h = int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")
        if w * h > 60_000_000:
            with open(path, "rb") as f:
                reader = png.Reader(file=f)
                reader.preamble()
                return w, h, bool(reader.alpha or reader.trns is not None), "PNG", 1
    with Image.open(path) as im:
        orientation = Image.Image.getexif(im).get(274, 1)
        w, h = im.size
        if orientation in (5, 6, 7, 8):
            w, h = h, w
        return w, h, "A" in im.getbands() or "transparency" in im.info, im.format, orientation


def large_map(path, options, tick=lambda *args: None):
    path = Path(path)
    w, h, alpha, fmt, orientation = metadata(path)
    stat = path.stat()
    signature = hashlib.sha256(f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|rgba-v1".encode()).hexdigest()
    root = Path(options.cache_dir or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EtherwaldHeightmapStudio" / "Cache")) / "Sources"
    root.mkdir(exist_ok=True, parents=True)
    target = root / (signature + ".npy")
    if target.exists():
        a = np.load(target, mmap_mode="r", allow_pickle=False)
        if a.shape == (h, w, 4) and a.dtype == np.uint8:
            return a
        del a
    if w < 1 or h < 1 or shutil.disk_usage(root).free < w * h * 4 + 32 * 1024**2:
        raise ValueError(f"Espacio insuficiente para la caché RGBA de {w} × {h}.")
    tmp = root / (uuid.uuid4().hex + ".tmp")
    try:
        canvas = np.lib.format.open_memmap(tmp, mode="w+", dtype="B", shape=(h, w, 4))
        try:
            if fmt == "PNG" and orientation == 1:
                with path.open("rb") as f:
                    reader = png.Reader(file=f)
                    reader.preamble()
                    if reader.interlace and w * h * 12 > options.ram * 2**20 // 2:
                        raise ValueError("Este PNG entrelazado supera el presupuesto. Usa una copia PNG sin entrelazar.")
                    _, _, rows, _ = reader.asRGBA8()
                    length = 0
                    for y, row in enumerate(rows):
                        if y % 32 == 0:
                            tick(y, h, "Lectura por filas · " + path.name)
                        canvas[y] = np.asarray(row, dtype="B").reshape(w, 4)
                        length += 1
                    if length != h:
                        raise ValueError("PNG truncado.")
            else:
                if w * h * 12 > options.ram * 2**20 // 2:
                    raise ValueError("La decodificación de esta fuente supera el presupuesto. Usa PNG sin entrelazar o amplía la RAM configurada.")
                with Image.open(path) as im:
                    oriented = ImageOps.exif_transpose(im)
                    for y in range(0, h, 64):
                        tick(y, h, "Lectura de " + path.name)
                        canvas[y:y + 64] = np.asarray(oriented.crop((0, y, w, min(h, y + 64))).convert("RGBA"))
            canvas.flush()
        finally:
            del canvas
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return np.load(target, mmap_mode="r", allow_pickle=False)


def mapped(w, h, options):
    return w * h * 12 > min(96 * 1024**2, options.ram * 1024**2 // 4)
