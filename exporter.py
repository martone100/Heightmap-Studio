"""Exportación reanudable y validación de los archivos que se entregan."""
from collections import OrderedDict
from pathlib import Path
import hashlib
import json
import os
import shutil
import time
import re
import tempfile

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QLockFile

from project import atomic_json, coords, key
from terrain import reconstruct, quantize

HEIGHT_FORMATS = ("RAW16", "PNG16", "TIFF16")
LAYERS = {"Land": "land", "Ocean": "ocean", "Rivers": "river", "Lakes": "lake", "Exterior": "ext", "Confidence": "confidence"}
MANUAL = "https://www.demenzunmedia.com/support/terresculptor/TerreSculptor-2.0-Reference-Manual.pdf"


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def filename(o, r, c, rows):
    name = o.naming.format(row=r if o.origin == "Noroeste" else rows + 1 - r, col=c)
    if not re.fullmatch(r"[\w -]{1,90}", name) or name.endswith(" ") or name.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}:
        raise ValueError("Nombre de sector no válido. Usa letras, números, espacios o guiones.")
    return name


def write_array(path, array, fmt, o=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if fmt == "RAW16":
        with open(tmp, "wb") as f:
            for row in array:
                np.asarray(row, dtype="<u2" if o.endian == "Little" else ">u2").tofile(f)
    else:
        Image.fromarray(np.ascontiguousarray(array)).save(tmp, format="TIFF" if fmt == "TIFF16" else "PNG")
    os.replace(tmp, path)


def read_height(path, fmt, o):
    if fmt == "RAW16":
        if path.stat().st_size != o.resolution**2 * 2:
            raise ValueError(f"{path.name}: longitud RAW incorrecta.")
        a = np.memmap(path, mode="r", dtype="<u2" if o.endian == "Little" else ">u2", shape=(o.resolution, o.resolution))
    else:
        with Image.open(path) as im:
            a = np.asarray(im)
        if a.shape != (o.resolution, o.resolution) or a.dtype != np.uint16:
            raise ValueError(f"{path.name}: se esperaba gris UInt16.")
    return a[::-1] if o.flip else a


class Blocks:
    """Misma ventana y mismo halo para toda solicitud de una muestra global."""

    def __init__(self, ctx, cancel):
        self.ctx = ctx
        self.cancel = cancel
        self.cache = OrderedDict()
        self.block = 256 if ctx.p.o.ram >= 768 else 128

    def get(self, bx, by):
        self.cancel()
        k = (bx, by)
        if k not in self.cache:
            p = self.ctx.p
            b = self.block
            stride = p.o.resolution - 1
            halo = max(p.o.margin, p.o.thermal + 3, p.o.hydraulic + 3, 10)
            def axis(index):
                # El margen exterior replica el último centro del sector presente.
                return np.arange(index * b - halo, (index + 1) * b + halo, dtype="f") / stride
            x, y = axis(bx), axis(by)
            d = reconstruct(self.ctx, x, y)
            core = np.s_[halo:halo + b, halo:halo + b]
            out = {"height": quantize(d["height"][core], p.o), "valid": d["valid"][core].astype("B") * 255}
            if p.o.outside == "Identificar":
                out["ext"] = d["ext"][core].astype("B") * 255
            if "Máscaras" in p.o.formats:
                for layer in LAYERS.values():
                    out[layer] = np.rint(d[layer][core] * 255).astype("B")
                out["category"] = np.where(d["valid"][core] & ~d["ext"][core], d["category"][core], 255).astype("B")
            self.cache[k] = out
            while len(self.cache) > max(2, min(24, p.o.ram // 64)):
                self.cache.popitem(last=False)
        self.cache.move_to_end(k)
        return self.cache[k]


def tile_arrays(blocks, r, c, work):
    p = blocks.ctx.p
    n = p.o.resolution
    x0, y0 = (c - 1) * (n - 1), (r - 1) * (n - 1)
    b = blocks.block
    outputs = {}
    for by in range(y0 // b, (y0 + n - 1) // b + 1):
        for bx in range(x0 // b, (x0 + n - 1) // b + 1):
            data = blocks.get(bx, by)
            lx, ly = max(x0, bx * b), max(y0, by * b)
            hx, hy = min(x0 + n, (bx + 1) * b), min(y0 + n, (by + 1) * b)
            for k, v in data.items():
                if k not in outputs:
                    outputs[k] = np.memmap(work / (k + ".bin"), mode="w+", dtype=v.dtype, shape=(n, n))
                outputs[k][ly - y0:hy - y0, lx - x0:hx - x0] = v[ly - by * b:hy - by * b, lx - bx * b:hx - bx * b]
    return outputs


def validate(root, entries, o, fmt, cancel=lambda: None):
    edges = {}
    vertices = {}
    for e in entries:
        cancel()
        a = read_height(root / e["files"][fmt], fmt, o)
        for dy, iy in ((0, 0), (1, -1)):
            for dx, ix in ((0, 0), (1, -1)):
                corner = (e["row"] - 1 + dy, e["column"] - 1 + dx)
                vertices.setdefault(corner, []).append(int(a[iy, ix]))
        edges[e["row"], e["column"]] = [np.array(b, dtype="i4") for b in (a[:, 0], a[:, 1], a[:, -1], a[:, -2], a[0], a[1], a[-1], a[-2])]
    seams = []
    for (r, c), e in edges.items():
        for other, outside, inside, side in (((r, c + 1), 2, 0, "este"), ((r + 1, c), 6, 4, "sur")):
            if other not in edges:
                continue
            n = edges[other]
            diff = np.abs(e[outside] - n[inside])
            bend = np.abs((e[outside] - e[outside + 1]) - (n[inside + 1] - n[inside]))
            seams.append(dict(row=r, column=c, side=side, max=int(diff.max()), mean=float(diff.mean()),
                              peak_at=int(diff.argmax()), slope_mean=float(bend.mean()), slope_max=int(bend.max())))
    repeated = {pos: values for pos, values in vertices.items() if len(values) > 1}
    bad_corners = [dict(grid_row=r, grid_column=c, delta=max(vals) - min(vals)) for (r, c), vals in repeated.items() if max(vals) != min(vals)]
    return dict(count=len(seams), incorrect=sum(s["max"] > 0 for s in seams), maximum=max((s["max"] for s in seams), default=0),
                corners=len(repeated), bad_corners=bad_corners,
                mean=float(np.mean([s["mean"] for s in seams])) if seams else 0, seams=seams)


def export(ctx, destination, tick=lambda *args: None, cancel=lambda: None):
    root = Path(destination).resolve()
    root.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(root.parent / ("." + root.name + ".ehmap.lock")))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise ValueError("Otra exportación está usando este destino.")
    try:
        return export_locked(ctx, root, tick, cancel)
    finally:
        lock.unlock()


def export_locked(ctx, root, tick, cancel):
    p, o = ctx.p, ctx.p.o
    p.check()
    fmts = [f for f in HEIGHT_FORMATS if f in o.formats]
    if not fmts or (o.profile == "Unity" and "RAW16" not in fmts):
        raise ValueError("Selecciona un heightmap. Unity requiere RAW16.")
    if o.profile == "Unity" and min(o.sector_x, o.sector_z) <= 0:
        raise ValueError("Define la anchura y el fondo de cada sector en metros.")
    src = {Path(t.path).resolve() for t in p.tiles.values()}
    names = [filename(o, *coords(k), p.rows).casefold() for k in p.tiles]
    if len(set(names)) != len(names):
        raise ValueError("El patrón produce nombres duplicados.")
    sig = p.signature()
    state = root / ".eh-export.json"
    if root.exists() and any(root.iterdir()) and not state.is_file():
        raise ValueError("La carpeta contiene otros archivos. Selecciona una carpeta vacía.")
    checkpoint = json.loads(state.read_text("utf-8")) if state.exists() else dict(signature=sig, done={})
    if checkpoint["signature"] != sig:
        raise ValueError("Esta exportación empleó otras fuentes o parámetros. Elige otra carpeta.")
    n = o.resolution
    root.mkdir(exist_ok=True, parents=True)
    def intact(e):
        return all((root / f).is_file() and digest(root / f) == sha for f, sha in e["hashes"].items())
    entries = checkpoint["done"]
    for k in list(entries):
        cancel()
        if not intact(entries[k]):
            entries.pop(k)
    total = len(p.tiles)
    per_pixel = 2 * len(fmts) + 1 + (7 + len(p.palette) if "Máscaras" in o.formats else 0)
    tex_bytes = sum(4096**2 * 3 for f in ("Textura original", "Textura corregida") if f in o.formats)
    estimate = (total - len(entries)) * (n * n * per_pixel + tex_bytes)
    if "Global" in o.formats:
        estimate += (p.rows * (n - 1) + 1) * (p.cols * (n - 1) + 1) * 3
    if shutil.disk_usage(root).free < estimate + 32 * 1024**2:
        raise ValueError(f"Espacio insuficiente. Previsión conservadora: {estimate / 1e9:.2f} GB.")
    cache = Path(o.cache_dir) if o.cache_dir else root
    cache.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(cache).free < n * n * 12 + 16 * 1024**2:
        raise ValueError("Espacio temporal insuficiente para un sector.")
    atomic_json(state, checkpoint)
    blocks = Blocks(ctx, cancel)
    def save(rel, a, fmt):
        path = root / rel
        if path.resolve() in src:
            raise ValueError("El destino coincide con una fuente.")
        write_array(path, a, fmt, o)
        return rel.as_posix()
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="ehmap-", dir=cache, ignore_cleanup_errors=True) as scratch:
        work = Path(scratch)
        done = 0
        for k in sorted(p.tiles, key=coords):
            cancel()
            r, c = coords(k)
            name = filename(o, r, c, p.rows)
            tick(done, total, "Sector " + k)
            if k not in entries:
                arrays = tile_arrays(blocks, r, c, work)
                def oriented(a):
                    return a[::-1] if o.flip else a
                files = {}
                for fmt in fmts:
                    suffix = {"RAW16": ".r16", "PNG16": ".png", "TIFF16": ".tif"}[fmt]
                    files[fmt] = save(Path("Heightmaps") / fmt / (name + suffix), oriented(arrays["height"]), fmt)
                def mask(label, a):
                    files[label] = save(Path("Masks") / label / (name + ".png"), oriented(a), "PNG")
                mask("Validity", arrays["valid"])
                if o.outside == "Identificar" and "Máscaras" not in o.formats:
                    mask("Exterior", arrays["ext"])
                if "Máscaras" in o.formats:
                    for label, layer in LAYERS.items():
                        mask(label, arrays[layer])
                    cats = arrays["category"]
                    for i in range(len(p.palette)):
                        mask(f"Category-{i + 1:02}", (cats == i).astype("B") * 255)
                    mountain_ids = [i for i, v in enumerate(p.palette) if v[2] >= 2500 and v[4] == "tierra"]
                    mask("Mountains", np.isin(cats, mountain_ids).astype("B") * 255)
                    del cats
                if "Textura original" in o.formats or "Textura corregida" in o.formats:
                    from terrain import repair
                    xx = c - 1 + (np.arange(4096, dtype="f") + .5) / 4096
                    for option, folder in (("Textura original", "Original"), ("Textura corregida", "Corrected")):
                        if option not in o.formats:
                            continue
                        texture = np.memmap(work / "color.bin", mode="w+", dtype="B", shape=(4096, 4096, 3))
                        for y0 in range(0, 4096, 128):
                            cancel()
                            yy = r - 1 + (np.arange(y0 - 12, y0 + 140, dtype="f") + .5) / 4096
                            rgb = ctx.mosaic.sample(xx, yy)[:, :, :3].copy()
                            if folder == "Corrected":
                                rgb, _ = repair(p, ctx.mosaic.balance(rgb, xx, yy), xx, yy)
                            texture[y0:y0 + 128] = rgb[12:-12]
                        files[folder] = save(Path("Textures") / folder / (name + ".png"), oriented(texture), "PNG")
                        del texture
                del arrays
                entries[k] = dict(row=r, column=c, position=[o.origin_x + (c - 1) * o.sector_x, o.minimum, o.origin_z + (p.rows - r) * o.sector_z],
                                  files=files, hashes={v: digest(root / v) for v in files.values()})
                atomic_json(state, checkpoint)
            done += 1
            tick(done, total, f"Sector {k} · {done}/{total} · {time.monotonic() - start:.0f} s")
    ordered = [entries[k] for k in sorted(entries, key=coords)]
    checks = {}
    for fmt in fmts:
        tick(total, total, "Validando uniones " + fmt)
        checks[fmt] = validate(root, ordered, o, fmt, cancel)
    primary = checks[fmts[0]]
    report = root / "Reports"
    report.mkdir(exist_ok=True)
    atomic_json(report / "seams.json", checks)
    lines = [f"{f}: {v['count']} uniones; {v['incorrect']} incorrectas; máxima {v['maximum']} U16; media {v['mean']:.4f} U16." for f, v in checks.items()]
    lines.extend(f"{f}: {v['corners']} vértices compartidos; {len(v['bad_corners'])} incorrectos." for f, v in checks.items())
    lines.extend(f"Fila {s['row']}, columna {s['column']} {s['side']}: salto {s['max']}, cambio medio de pendiente {s['slope_mean']:.2f} U16/muestra." for s in primary["seams"])
    (report / "validation_report.txt").write_text("\n".join(lines), encoding="utf-8")
    if any(v["incorrect"] or v["bad_corners"] for v in checks.values()):
        raise ValueError("Se detectaron grietas. Consulta el informe de uniones.")
    if "Global" in o.formats:
        w, h = p.cols * (n - 1) + 1, p.rows * (n - 1) + 1
        gdir = root / "Heightmaps" / "Global"
        gdir.mkdir(parents=True, exist_ok=True)
        for label, dtype in (("world.r16", "<u2" if o.endian == "Little" else ">u2"), ("validity.u8", "B")):
            tmp = gdir / (label + ".tmp")
            globe = np.memmap(tmp, mode="w+", dtype=dtype, shape=(h, w))
            globe[:] = 0
            for e in ordered:
                cancel()
                if label == "world.r16":
                    a = read_height(root / e["files"][fmts[0]], fmts[0], o)
                else:
                    with Image.open(root / e["files"]["Validity"]) as im:
                        a = np.array(im)
                    if o.flip:
                        a = a[::-1]
                l = (e["column"] - 1) * (n - 1)
                t = (e["row"] - 1) * (n - 1)
                if o.flip:
                    t = h - t - n
                    a = a[::-1]
                globe[t:t + n, l:l + n] = a
            globe.flush()
            del globe
            os.replace(tmp, gdir / label)
    meta = dict(version=1, profile=o.profile, rows=p.rows, columns=p.cols, resolution=n, global_width=p.cols * (n - 1) + 1,
                global_height=p.rows * (n - 1) + 1, minimum=o.minimum, maximum=o.maximum, vertical_range=o.maximum - o.minimum,
                sea=o.sea, sector_width=o.sector_x, sector_depth=o.sector_z, byte_order=o.endian, flip_y=o.flip,
                naming_origin=o.origin, sample_origin="south" if o.flip else "north", mode=o.mode, exterior=o.outside,
                circle=ctx.circle, palette=p.palette, shared_edges=True, tiles=ordered)
    if "Importador Unity" in o.formats and "RAW16" in fmts:
        folder = root / "Unity"
        folder.mkdir(exist_ok=True)
        shutil.copyfile(Path(__file__).with_name("ImportHeightmapTerrain.cs.txt"), folder / "ImportHeightmapTerrain.cs")
    if "Previsualización" in o.formats or "Equirectangular" in o.formats:
        xx = (np.arange(p.cols * ctx.q, dtype="f") + .5) / ctx.q
        yy = (np.arange(p.rows * ctx.q, dtype="f") + .5) / ctx.q
        data = reconstruct(ctx, xx, yy)
        if "Previsualización" in o.formats:
            save(Path("Previews/height.png"), quantize(data["height"], o), "PNG16")
        if "Equirectangular" in o.formats:
            from projection import equirectangular
            eh, ev = equirectangular(ctx, data)
            save(Path("Planet/equirectangular.png"), quantize(eh, o), "PNG16")
            save(Path("Planet/validity.png"), ev.astype("B") * 255, "PNG")
            meta["projection"] = dict(name=o.projection, latitude=o.latitude, longitude=o.longitude, width=eh.shape[1], height=eh.shape[0])
    instructions = (f"TerreSculptor 2.0 · File > Import Terrain. PNG/TIF en gris de 16 bits sin signo. "
                    f"Para R16 usa {n} × {n}, UInt16 sin cabecera, orden {o.endian} Endian. Origen de la primera fila: {meta['sample_origin']}. "
                    f"Conserva el mismo rango físico en todos los sectores: {o.minimum} a {o.maximum} m.\n"
                    f"Unity Terrain · importa RAW a {n}, 16 bits, byte order {o.endian}, tamaño {o.sector_x} × {o.maximum - o.minimum} × {o.sector_z} m. "
                    f"Usa las posiciones del JSON y orienta la primera fila según sample_origin. "
                    "Para el importador opcional, copia el .cs a Assets/Editor, elige Tools > Heightmap Studio > Importar terrenos y abre el JSON.\n"
                    "Las alturas son estimaciones. Validity marca las muestras utilizables. Las celdas ausentes carecen de sector.\n" + MANUAL)
    (root / "Importacion.txt").write_text(instructions, encoding="utf-8")
    atomic_json(root / "Metadata/world_metadata.json", meta)
    return primary
