"""Persistencia, inventario de fuentes y muestreo de la cuadrícula virtual."""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from collections import OrderedDict, Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps
import png
import zlib
from sources import large_map, mapped, metadata

NAME = re.compile(r"row-(\d+)-column-(\d+)(?!\d)", re.I)
RESOLUTIONS = (129, 257, 513, 1025, 2049, 4097)
PALETTE = [
    ["Océano profundo", [84, 124, 164], -6300, 15, "agua", 0.6],
    ["Océano intermedio", [124, 172, 196], -2300, 14, "agua", 0.45],
    ["Plataforma", [164, 204, 220], -130, 12, "agua", 0.2],
    ["Llanura", [204, 220, 172], 145, 12, "tierra", 0.12],
    ["Colina", [220, 212, 164], 650, 11, "tierra", 0.4],
    ["Meseta", [244, 220, 180], 1770, 11, "tierra", 0.6],
    ["Montaña", [180, 155, 135], 3550, 14, "tierra", 1.0],
    ["Nieve", [252, 252, 252], 6600, 13, "tierra", 0.8],
]


@dataclass
class Tile:
    path: str
    width: int
    height: int
    alpha: bool
    fmt: str
    rotation: int = 0
    mirror: bool = False
    crop: list | None = None
    dx: float = 0
    dy: float = 0


@dataclass
class Options:
    minimum: float = -8000
    maximum: float = 8000
    sea: float = 0
    curve: float = 1
    relief: float = 1
    cx: float = .5
    cy: float = .5
    radius: float = .5
    auto_circle: bool = True
    mode: str = "Circular"
    outside: str = "Excluir"
    correction: float = .85
    protection: float = .7
    beach: float = .025
    cliff: float = .1
    coast_height: float = 12
    shelf: float = .12
    near_depth: float = 6
    coast_slope: float = 1
    channel_depth: float = 4
    channel_width: float = .007
    river_smooth: float = .35
    seed: int = 17
    amplitude: float = 0
    frequency: float = 8
    octaves: int = 4
    persistence: float = .5
    lacunarity: float = 2
    roughness: float = .65
    submarine: float = 0
    thermal: int = 0
    hydraulic: int = 0
    sediment: float = .25
    margin: int = 20
    resolution: int = 4097
    quality: int = 96
    ram: int = 2048
    threads: int = 2
    gpu: bool = False
    cache_dir: str = ""
    sector_x: float = 0
    sector_z: float = 0
    origin_x: float = 0
    origin_z: float = 0
    endian: str = "Little"
    flip: bool = False
    origin: str = "Noroeste"
    naming: str = "row-{row}-column-{col}"
    profile: str = "Unity"
    formats: list = field(default_factory=lambda: ["RAW16", "Máscaras"])
    projection: str = "Sin definir"
    latitude: float = 0
    longitude: float = 0


def key(r, c):
    return f"{r},{c}"


def coords(k):
    return tuple(map(int, k.split(",")))


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass
class Project:
    rows: int = 10
    cols: int = 10
    tiles: dict[str, Tile] = field(default_factory=dict)
    o: Options = field(default_factory=Options)
    palette: list = field(default_factory=lambda: json.loads(json.dumps(PALETTE)))
    edits: list = field(default_factory=list)
    reference: str = ""
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)
    job: dict = field(default_factory=dict)

    def save(self, path):
        data = asdict(self)
        for t in data["tiles"].values():
            try:
                t["path"] = os.path.relpath(t["path"], Path(path).absolute().parent)
            except ValueError:
                pass  # Fuentes en otra unidad.
        atomic_json(path, dict(version=1, **data))

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.pop("version") != 1:
            raise ValueError("Versión de proyecto desconocida")
        data["o"] = Options(**data["o"])
        data["tiles"] = {k: Tile(**dict(t, path=str((Path(path).absolute().parent / t["path"]).resolve())))
                         for k, t in data["tiles"].items()}
        p = cls(**data)
        p.check()
        return p

    def check(self):
        if not (1 <= self.rows <= 64 and 1 <= self.cols <= 64):
            raise ValueError("Cuadrícula fuera de rango (1–64).")
        if any(not (1 <= r <= self.rows and 1 <= c <= self.cols) for r, c in map(coords, self.tiles)):
            raise ValueError("Hay sectores fuera de la cuadrícula.")
        if not self.o.minimum < self.o.sea < self.o.maximum:
            raise ValueError("El nivel del mar debe quedar entre las alturas mínima y máxima.")
        if self.o.resolution not in RESOLUTIONS or not 1 <= len(self.palette) <= 128:
            raise ValueError("Resolución o paleta incorrecta.")
        if not 256 <= self.o.ram <= 16384 or not 1 <= self.o.threads <= 32:
            raise ValueError("Presupuesto de memoria o hilos fuera de rango.")
        if not 4 <= self.o.margin <= 128 or self.o.radius <= 0 or self.o.quality < 8:
            raise ValueError("Margen, radio o previsualización incorrectos.")
        for name, rgb, altitude, tol, kind, gain in self.palette:
            if not name or len(rgb) != 3 or any(not 0 <= v <= 255 for v in rgb) or tol <= 0 or kind not in ("agua", "tierra") or gain < 0 or not np.isfinite(altitude):
                raise ValueError("Categoría de paleta incorrecta.")

    def signature(self):
        data = asdict(self)
        data.pop("job")
        for t in data["tiles"].values():
            stat = Path(t["path"]).stat()
            t["stamp"] = [stat.st_size, stat.st_mtime_ns]
        if self.reference:
            stat = Path(self.reference).stat()
            data["reference_stamp"] = [stat.st_size, stat.st_mtime_ns]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def import_files(self, paths, whole=False, tick=lambda *args: None):
        notes = []
        paths = list(paths)
        for i, path in enumerate(paths):
            tick(i, len(paths), Path(path).name)
            path = Path(path).resolve()
            m = NAME.search(path.stem)
            if not whole and not m:
                notes.append(f"Sin coordenadas: {path.name}")
                continue
            r, c = (1, 1) if whole else map(int, m.groups())
            if not (1 <= r <= self.rows and 1 <= c <= self.cols):
                notes.append(f"Fuera de cuadrícula: {path.name}")
                continue
            try:
                w, h, alpha, fmt, orientation = metadata(path)
                if mapped(w, h, self.o):
                    large_map(path, self.o, tick)
                else:
                    with Image.open(path) as im:
                        im.load()
                if orientation != 1:
                    notes.append(f"Orientación EXIF {orientation} corregida: {path.name}")
                if not whole and abs(w - h) > max(w, h) * .03:
                    notes.append(f"Revisar orientación/proporciones: {path.name}")
            except (OSError, ValueError, png.Error, zlib.error, Image.DecompressionBombError) as e:
                notes.append(f"Ilegible: {path.name} ({e})")
                continue
            cells = ((a, b) for a in range(1, self.rows + 1) for b in range(1, self.cols + 1)) if whole else [(r, c)]
            for a, b in cells:
                k = key(a, b)
                if k in self.tiles:
                    notes.append(f"Duplicado {k}: {path.name}")
                    continue
                crop = [round((b - 1) * w / self.cols), round((a - 1) * h / self.rows), round(b * w / self.cols), round(a * h / self.rows)] if whole else None
                if crop and (crop[2] <= crop[0] or crop[3] <= crop[1]):
                    raise ValueError("La cuadrícula supera las dimensiones del mapamundi.")
                self.tiles[k] = Tile(str(path), w, h, alpha, fmt, crop=crop)
        for title, values in [("Dimensiones", [(t.width, t.height) for t in self.tiles.values()]),
                              ("Formatos", [t.fmt for t in self.tiles.values()])]:
            notes.append(f"{title}: {dict(Counter(values))}")
        notes.append(f"Con alfa: {sum(t.alpha for t in self.tiles.values())} · Ausentes: {self.rows * self.cols - len(self.tiles)}")
        return notes


class Mosaic:
    def __init__(self, p):
        self.p = p
        self.cache = OrderedDict()
        self.maps = {}
        self.bytes = 0

    def tile(self, r, c):
        k = key(r, c)
        if k not in self.p.tiles:
            return None
        if k not in self.cache:
            t = self.p.tiles[k]
            if mapped(t.width, t.height, self.p.o):
                if t.path not in self.maps:
                    self.maps[t.path] = large_map(t.path, self.p.o)
                arr = self.maps[t.path]
                if t.crop:
                    x, y, xx, yy = t.crop
                    arr = arr[y:yy, x:xx]
                if t.mirror:
                    arr = arr[:, ::-1]
                if t.rotation:
                    arr = np.rot90(arr, -t.rotation // 90)
            else:
                arr = self.read_small(t)
            budget = self.p.o.ram * 1024**2 // 5
            while self.cache and self.bytes + arr.nbytes > budget:
                self.bytes -= self.cache.popitem(last=False)[1].nbytes
            self.cache[k] = arr
            self.bytes += arr.nbytes
        self.cache.move_to_end(k)
        return self.cache[k]

    @staticmethod
    def read_small(t):
        with Image.open(t.path) as im:
            source = ImageOps.exif_transpose(im)
            if t.crop:
                source = source.crop(tuple(t.crop))
            if t.mirror:
                source = ImageOps.mirror(source)
            if t.rotation:
                source = source.rotate(-t.rotation, expand=True)
            return np.asarray(source.convert("RGBA"))

    def sample(self, x, y):
        """x e y son vectores globales en unidades de sector; bordes en enteros."""
        p = self.p
        x = np.clip(np.asarray(x, np.float32), 0, np.nextafter(np.float32(p.cols), np.float32(0)))
        y = np.clip(np.asarray(y, np.float32), 0, np.nextafter(np.float32(p.rows), np.float32(0)))
        cols, rows = x.astype(int), y.astype(int)
        rgba = np.zeros((len(y), len(x), 4), np.uint8)
        for r in np.unique(rows):
            iy = np.flatnonzero(rows == r)
            for c in np.unique(cols):
                im = self.tile(r + 1, c + 1)
                if im is None:
                    # El sector presente aporta su última muestra al borde del hueco.
                    ix = np.flatnonzero(cols == c)
                    for dr, dc in ((-1, 0), (0, -1), (-1, -1)):
                        sy = iy[y[iy] == r] if dr else iy
                        sx = ix[x[ix] == c] if dc else ix
                        if not len(sx) or not len(sy):
                            continue
                        neighbor = self.tile(r + 1 + dr, c + 1 + dc)
                        if neighbor is None:
                            continue
                        xx = np.minimum(x[sx], np.nextafter(np.float32(c + 1 + dc), np.float32(-1)))
                        yy = np.minimum(y[sy], np.nextafter(np.float32(r + 1 + dr), np.float32(-1)))
                        patch = self.sample(xx, yy)
                        current = rgba[np.ix_(sy, sx)]
                        rgba[np.ix_(sy, sx)] = np.where(current[:, :, 3:4] > 0, current, patch)
                    continue
                ix = np.flatnonzero(cols == c)
                tile = p.tiles[key(r + 1, c + 1)]
                h, w = im.shape[:2]
                u, v = np.meshgrid(((x[ix] - c + tile.dx) * w - .5).astype("f"), ((y[iy] - r + tile.dy) * h - .5).astype("f"))
                rgba[np.ix_(iy, ix)] = cv2.remap(im, u, v, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        return rgba

    def balance(self, rgb, x, y):
        """Compensa pequeñas diferencias de tinta cerca de juntas entre sectores presentes."""
        out = rgb.astype("f")
        for axis, positions, limit in ((1, x, self.p.cols), (0, y, self.p.rows)):
            for boundary in range(max(1, int(positions[0])), min(limit, int(positions[-1]) + 2)):
                width = .014
                indices = np.flatnonzero(np.abs(positions - boundary) < width)
                if not len(indices):
                    continue
                sides = np.array([boundary - .002, boundary + .002], "f")
                pair = self.sample(sides, y) if axis else self.sample(x, sides).transpose(1, 0, 2)
                delta = pair[:, 1, :3].astype("f") - pair[:, 0, :3]
                allowed = (np.max(np.abs(delta), axis=1) < 32) & (pair[:, 0, 3] > 127) & (pair[:, 1, 3] > 127)
                delta *= allowed[:, None]
                s = positions[indices] - boundary
                scale = np.where(s < 0, .5, -.5) * (1 - np.abs(s) / width)
                correction = delta[:, None, :] * scale[None, :, None]
                if axis:
                    out[:, indices] += correction
                else:
                    out[indices, :] += correction.transpose(1, 0, 2)
        return np.clip(out, 0, 255).astype("B")
