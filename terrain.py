"""Análisis contextual global y reconstrucción local sobre coordenadas continuas."""
from dataclasses import dataclass
from collections import deque

import cv2
import numpy as np

from project import Mosaic, key


def distance(mask):
    if mask.all():
        return np.full(mask.shape, np.hypot(*mask.shape), dtype="f")
    return cv2.distanceTransform(mask.astype("B"), cv2.DIST_L2, 5)


def weights(rgb, palette, gpu=False):
    source = rgb.astype("f") / 255
    if gpu and rgb.shape[0] * rgb.shape[1] >= 262144 and cv2.ocl.useOpenCL():
        lab = cv2.cvtColor(cv2.UMat(source), cv2.COLOR_RGB2LAB).get()
    else:
        lab = cv2.cvtColor(source, cv2.COLOR_RGB2LAB)
    hue = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV).astype("f")
    luminance = lab[:, :, 0]
    residual = luminance - cv2.GaussianBlur(luminance, (0, 0), 2)
    light = luminance - .65 * residual
    total = np.zeros_like(light)
    best = total.copy()
    second = total.copy()
    heights, water, gain = total.copy(), total.copy(), total.copy()
    index = np.zeros(light.shape, "B")
    for i, (_, color, height, tolerance, kind, strength) in enumerate(palette):
        col = np.array([[color]], "B")
        l, a, b = cv2.cvtColor(col.astype("f") / 255, cv2.COLOR_RGB2LAB)[0, 0]
        h, s, _ = cv2.cvtColor(col, cv2.COLOR_RGB2HSV)[0, 0]
        dh = np.abs(hue[:, :, 0] - float(h))
        dh = np.minimum(dh, 180 - dh) * np.minimum(hue[:, :, 1], float(s)) / 255
        d2 = .62 * (light - l)**2 + (lab[:, :, 1] - a)**2 + (lab[:, :, 2] - b)**2 + .25 * dh**2
        w = np.exp(np.maximum(-70, -d2 / (.5 * tolerance**2)))
        better = w > best
        second = np.where(better, best, np.maximum(second, w))
        best = np.maximum(best, w)
        index[better] = i
        total += w
        heights += w * height
        gain += w * strength
        if kind == "agua":
            water += w
    confidence = (1 - second / (best + 1e-30)) * np.sqrt(best)
    return heights / total, water / total > .5, index, confidence, gain / total, residual


def line_mask(rgb, protect):
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    med = cv2.medianBlur(g, 5)
    diff = cv2.absdiff(g, med)
    candidate = (diff > int(2 + protect * 6)).astype("B")
    n = 15
    horiz = cv2.morphologyEx(candidate, cv2.MORPH_OPEN, np.ones((1, n), "B"))
    vert = cv2.morphologyEx(candidate, cv2.MORPH_OPEN, np.ones((n, 1), "B"))
    # Las dos orillas de una línea dibujada en una superficie uniforme concuerdan.
    def similar(axis):
        a, b = np.roll(rgb, 3, axis), np.roll(rgb, -3, axis)
        return np.max(np.abs(a.astype("i2") - b), axis=2) < 35 - protect * 20
    mask = (horiz * similar(0)) | (vert * similar(1))
    blue = rgb[:, :, 2].astype("i2") - rgb[:, :, 0]
    nearby = cv2.blur((blue > 8).astype("f"), (9, 9))
    mask[(blue > 8) & (nearby < .75)] = 0
    return mask.astype("B")


def edit_area(edit, x, y):
    radius = max(.00001, edit["radius"])
    return np.maximum(0, 1 - np.hypot(x[None, :] - edit["x"], y[:, None] - edit["y"]) / radius)


def repair(p, rgb, x, y):
    mask = line_mask(rgb, p.o.protection)
    for e in p.edits:
        if e["tool"] in ("Corregir línea", "Proteger línea"):
            mask[edit_area(e, x, y) > 0] = e["tool"] == "Corregir línea"
    if p.o.correction and mask.any():
        fix = cv2.inpaint(rgb, mask, 2, cv2.INPAINT_TELEA)
        rgb = cv2.addWeighted(rgb, 1 - p.o.correction, fix, p.o.correction, 0)
    return rgb, mask


def circle_fit(rgb, valid):
    nonwhite = (rgb.min(2) < 232) & valid
    yy, xx = np.where(nonwhite)
    h, w = valid.shape
    default = (.5, .5, .5)
    if len(xx) < 50 or valid.mean() < .85:
        return default
    pts = np.column_stack((xx + .5, yy + .5)).astype("f")
    centre, r = cv2.minEnclosingCircle(cv2.convexHull(pts))
    if .36 * min(w, h) < r < .52 * min(w, h) and abs(centre[0] / w - .5) < .12 and abs(centre[1] / h - .5) < .12:
        return centre[0] / w, centre[1] / h, r / min(w, h)
    return default


def exterior(rgb, valid, radial, circular):
    if not circular:
        return np.zeros(valid.shape, bool)
    cream = (rgb.min(2) >= 232) & (np.ptp(rgb, axis=2) <= 22) & valid
    # Limitar el corredor periférico protege nieve interior conectada por una arista.
    eligible = cream & (radial > .975)
    _, labels = cv2.connectedComponents(eligible.astype("B"), connectivity=8)
    seed = np.zeros_like(valid)
    seed[[0, -1], :] = True
    seed[:, [0, -1]] = True
    seed |= radial > 1.015
    marked = np.unique(labels[eligible & seed])
    return np.isin(labels, marked) & eligible


def hydro(water, valid, q, radial):
    # Abrir los pasos estrechos antes de etiquetar para separar ríos con desembocadura.
    wide = cv2.morphologyEx(water.astype("B"), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(wide, connectivity=8)
    edge = (radial > .92) | ~valid
    edge[[0, -1], :] = True
    edge[:, [0, -1]] = True
    areas = stats[:, cv2.CC_STAT_AREA]
    sea_ids = [i for i in np.unique(labels[edge]) if i and areas[i] >= 12]
    if not sea_ids and count > 1:
        largest = 1 + areas[1:].argmax()
        if areas[largest] > .16 * valid.sum():
            sea_ids.append(largest)
    sea_core = np.isin(labels, sea_ids) & (labels > 0)
    lake_core = (wide > 0) & ~sea_core
    dsea = distance(~sea_core)
    dlake = distance(~lake_core)
    sea = water & (dsea <= 2.6) & (dsea <= dlake)
    lake = water & (dlake <= 2.6) & ~sea
    river = water & ~sea & ~lake
    return sea, lake, river


def channel_profile(river, sea, lakes, lake_level, bank, sea_level):
    """Orienta los cauces hacia salidas observadas y talla las contrapendientes."""
    water = sea | lakes
    mouths = river & (cv2.dilate(water.astype("B"), np.ones((3, 3), "B")) > 0)
    level = bank.copy()
    h, w = river.shape
    order = list(zip(*np.nonzero(mouths)))
    queue = deque(order)
    parent = {}
    reached = mouths.copy()
    while queue:
        y, x = queue.popleft()
        for ny in range(max(0, y - 1), min(h, y + 2)):
            for nx in range(max(0, x - 1), min(w, x + 2)):
                if river[ny, nx] and not reached[ny, nx]:
                    reached[ny, nx] = True
                    parent[ny, nx] = (y, x)
                    order.append((ny, nx))
                    queue.append((ny, nx))
    for cell in reversed(order):
        receiver = parent.get(cell)
        if receiver is not None:
            level[receiver] = min(level[receiver], level[cell])
        else:
            y, x = cell
            sl = np.s_[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
            shore_lakes = lakes[sl]
            level[cell] = sea_level if sea[sl].any() else lake_level[sl][shore_lakes].min()
    for cell in order:
        if cell in parent:
            level[cell] = max(level[cell], level[parent[cell]])
    return level, river & ~reached


@dataclass
class Context:
    p: object
    mosaic: Mosaic
    q: int
    layers: dict
    circle: tuple

    def get(self, name, x, y, nearest=False):
        a, b = np.meshgrid(x * self.q - .5, y * self.q - .5)
        return cv2.remap(self.layers[name], a.astype("f"), b.astype("f"),
                         cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def radial(self, x, y):
        cx, cy, r = self.circle
        return np.hypot(x[None, :] - cx * self.p.cols, y[:, None] - cy * self.p.rows) / (r * min(self.p.cols, self.p.rows))


def make_context(p, tick=lambda *args: None):
    p.check()
    if not p.tiles:
        raise ValueError("Importa al menos un sector.")
    cv2.setNumThreads(p.o.threads)
    cv2.ocl.setUseOpenCL(p.o.gpu and cv2.ocl.haveOpenCL())
    cap = min(1792, int(np.sqrt(p.o.ram * 1024**2 / 560)))
    q = max(4, min(p.o.quality, cap // max(p.rows, p.cols)))
    mosaic = Mosaic(p)
    x = (np.arange(p.cols * q, dtype="f") + .5) / q
    parts = []
    for r in range(p.rows):
        tick(r, p.rows, "Mosaico · fila " + str(r + 1))
        y = r + (np.arange(q, dtype="f") + .5) / q
        parts.append(mosaic.sample(x, y))
    rgba = np.concatenate(parts)
    del parts
    rgb = rgba[:, :, :3].copy()
    valid = rgba[:, :, 3] > 127
    y = (np.arange(p.rows * q, dtype="f") + .5) / q
    ref_rgb = None
    if p.reference:
        from PIL import Image, ImageOps
        from sources import metadata, mapped, large_map
        rw, rh, *_ = metadata(p.reference)
        if mapped(rw, rh, p.o):
            ref_rgb = cv2.resize(large_map(p.reference, p.o, tick), (len(x), len(y)), interpolation=cv2.INTER_AREA)[:, :, :3].copy()
        else:
            with Image.open(p.reference) as im:
                ref_rgb = np.array(ImageOps.exif_transpose(im).convert("RGB").resize((len(x), len(y)), Image.Resampling.LANCZOS))
    src = rgb if ref_rgb is None else ref_rgb
    circle = circle_fit(src, valid if ref_rgb is None else np.ones_like(valid)) if p.o.auto_circle else (p.o.cx, p.o.cy, p.o.radius)
    ctx = Context(p, mosaic, q, {}, circle)
    rad = ctx.radial(x, y)
    ext = exterior(rgb, valid, rad, p.o.mode != "Plano")
    corrected, lines = repair(p, mosaic.balance(rgb, x, y), x, y)
    h, water, idx, conf, gain, res = weights(corrected, p.palette, p.o.gpu)
    inside = valid & ~ext
    water &= inside
    ocean, lake, river = hydro(water, inside, q, rad)
    for e in p.edits:
        if e["tool"] in ("Tierra", "Océano", "Lago", "Río"):
            area = (edit_area(e, x, y) > 0) & inside
            ocean[area] = e["tool"] == "Océano"
            lake[area] = e["tool"] == "Lago"
            river[area] = e["tool"] == "Río"
    land = inside & ~ocean & ~lake & ~river
    dry_h = np.maximum(p.o.sea + 1, h)
    # Nivel local por orilla, cada lago obtiene una cota única.
    lake_h = np.zeros_like(h)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(lake.astype("B"), connectivity=8)
    for i in range(1, num):
        left, top, w, hh, _ = stats[i]
        sl = np.s_[max(0, top - 2):top + hh + 2, max(0, left - 2):left + w + 2]
        body = labels[sl] == i
        rim = cv2.dilate(body.astype("B"), np.ones((5, 5), "B")).astype(bool) & land[sl]
        lake_h[sl][body] = np.percentile(dry_h[sl][rim], 20) if rim.any() else p.o.sea
    # Propagación del terreno de orilla a través de los cauces.
    bank = cv2.inpaint(dry_h, (lake | river).astype("B"), 3, cv2.INPAINT_NS)
    river_h, unrouted = channel_profile(river, ocean, lake, lake_h, bank, p.o.sea)
    dshore = (distance(~ocean) - distance(ocean)) / q
    layers = dict(original=rgb, corrected=corrected, valid=valid.astype("B"), ext=ext.astype("B"),
                  ocean=ocean.astype("B"), lake=lake.astype("B"), river=river.astype("B"),
                  shore=dshore, bank=bank, river_h=river_h, unrouted=unrouted.astype("B"), lake_h=lake_h, lines=lines, macro=cv2.GaussianBlur(h, (0, 0), 2))
    if ref_rgb is not None:
        layers["reference"] = ref_rgb
    ctx.layers = layers
    return ctx


def value_noise(x, y, seed):
    xi = np.floor(x).astype("int64")[None, :]
    yi = np.floor(y).astype("int64")[:, None]
    u = (x % 1)[None, :]
    v = (y % 1)[:, None]
    u = u * u * (3 - 2 * u)
    v = v * v * (3 - 2 * v)
    def lattice(dx, dy):
        with np.errstate(over="ignore"):
            z = ((xi + dx) * 374761393 + (yi + dy) * 668265263 + int(seed) * 1274126177).astype("uint32")
            z = (z ^ (z >> 13)) * np.uint32(1274126177)
            return ((z ^ (z >> 16)).astype("f") / np.float32(2147483648)) - 1
    return (1 - v) * ((1 - u) * lattice(0, 0) + u * lattice(1, 0)) + v * ((1 - u) * lattice(0, 1) + u * lattice(1, 1))


def terrain_noise(x, y, o):
    noise = np.zeros((len(y), len(x)), "f")
    freq, weight, total = o.frequency, 1., 0.
    for i in range(o.octaves):
        n = value_noise(x * freq, y * freq, o.seed + i)
        noise += weight * ((1 - o.roughness) * n + o.roughness * (1 - 2 * np.abs(n)))
        total += weight
        weight *= o.persistence
        freq *= o.lacunarity
    return noise / total


def erode(h, land, o):
    h = h.copy()
    water = np.ones_like(h)
    for step in range(max(o.thermal, o.hydraulic)):
        delta = np.zeros_like(h)
        flow = np.ones_like(h)
        for axis in (0, 1):
            a, b = (np.s_[:-1, :], np.s_[1:, :]) if axis == 0 else (np.s_[:, :-1], np.s_[:, 1:])
            slope = h[a] - h[b]
            shared = land[a] & land[b]
            flux = np.zeros_like(slope)
            if step < o.thermal:
                flux += np.sign(slope) * np.maximum(0, np.abs(slope) - 6) * .12
            if step < o.hydraulic:
                runoff = np.where(slope > 0, water[a], water[b])
                flux += np.sign(slope) * np.minimum(np.abs(slope) * .06, runoff * np.sqrt(np.abs(slope)) * .15)
                flow[a] += np.where(shared & (slope < 0), water[b] * .23, 0)
                flow[b] += np.where(shared & (slope > 0), water[a] * .23, 0)
            flux *= shared
            delta[a] -= flux
            delta[b] += flux
        # Deposición parcial del material transportado; el resto sale de la región.
        h += np.where(delta > 0, delta * (1 - o.sediment * .5), delta)
        water = flow
    return h


def reconstruct(ctx, x, y, preview=False):
    p, o = ctx.p, ctx.p.o
    rgba = ctx.mosaic.sample(x, y)
    rgb = rgba[:, :, :3].copy()
    present = rgba[:, :, 3] > 127
    rad = ctx.radial(x, y)
    ext = (ctx.get("ext", x, y, True) > 0) & (rgb.min(2) > 226) & (rad > .97)
    if o.mode != "Plano":
        ext |= (rad > 1.02) & (rgb.min(2) > 236) & (np.ptp(rgb, axis=2) < 22)
    ext &= present
    inside = present & ~ext
    if not inside.any():
        empty = np.zeros_like(present)
        floor = np.full(present.shape, o.minimum, "f")
        return dict(height=floor, before=floor, original=rgb, corrected=rgb, category=empty.astype("B"),
                    confidence=empty.astype("f"), land=empty, ocean=empty, river=empty, lake=empty, ext=ext,
                    valid=ext & (o.outside == "Océano profundo"), present=present, lines=empty.astype("B"))
    corrected, lines = repair(p, ctx.mosaic.balance(rgb, x, y), x, y)
    base, wet, idx, confidence, gain, shade = weights(corrected, p.palette, o.gpu)
    shore = ctx.get("shore", x, y)
    # Refinar el litoral a resolución de origen, incluidas las islas pequeñas.
    sea = wet & (shore < 1.6 / ctx.q)
    lake = wet & ~sea & (ctx.get("lake", x, y) > 0)
    river = wet & ~sea & ~lake
    river_prior = ctx.get("river", x, y) > 0
    river |= wet & river_prior
    sea &= ~river
    lake &= ~river
    if o.river_smooth:
        density = cv2.GaussianBlur(river.astype("f"), (0, 0), .8)
        river |= (density > (.75 - .22 * o.river_smooth)) & ~sea & ~lake
    if o.channel_width > 0:
        local_width = min(6, round(o.channel_width / max(abs(float(x[-1] - x[0])) / max(1, len(x) - 1), 1e-6)))
        if local_width:
            river |= (distance(~river) <= local_width) & ~sea & ~lake
    for e in p.edits:
        if e["tool"] in ("Tierra", "Océano", "Lago", "Río"):
            region = edit_area(e, x, y) > 0
            sea[region] = e["tool"] == "Océano"
            lake[region] = e["tool"] == "Lago"
            river[region] = e["tool"] == "Río"
    sea &= inside
    lake &= inside
    river &= inside
    land = inside & ~sea & ~lake & ~river
    shore_dist = np.abs(shore)
    spacing = abs(float(x[-1] - x[0])) / max(1, len(x) - 1)
    if (sea & inside).any() and land.any():
        fine = np.where(sea, distance(sea), distance(~sea)) * spacing
        blend = np.clip(shore_dist * ctx.q / 4, 0, 1)
        shore_dist = fine * (1 - blend) + shore_dist * blend
    macro = ctx.get("macro", x, y)
    terrain = base + .12 * np.clip(macro - base, -650, 650) + np.clip(shade, -15, 15) * gain * 4 * o.relief
    high = np.maximum(1, terrain - o.sea) / (o.maximum - o.sea)
    high = (o.maximum - o.sea) * np.power(high, o.curve) * o.relief
    coast = np.clip(shore_dist / max(.0001, o.beach), 0, 1)**o.coast_slope
    high = (coast + (1 - coast) * o.cliff) * high + (1 - coast) * o.coast_height
    shelf = np.clip(shore_dist / max(.0001, o.shelf), 0, 1)
    depth = np.maximum(o.near_depth, o.sea - base)
    low = (1 - shelf) * o.near_depth + shelf * depth
    h = np.where(sea, o.sea - low, o.sea + high)
    floor = np.where(ctx.get("river", x, y, True) > 0, ctx.get("river_h", x, y, True), ctx.get("bank", x, y)) - o.channel_depth
    h = np.where(river, floor, h)
    lh = ctx.get("lake_h", x, y, True)
    h = np.where(lake, np.where(ctx.get("lake", x, y, True) > 0, lh, ctx.get("bank", x, y)) - o.channel_depth, h)
    raw = h.copy()
    if o.amplitude or o.submarine:
        n = terrain_noise(x, y, o)
        h += np.where(land, n * gain * o.amplitude * coast, 0)
        if o.submarine:
            ridge = (1 - np.abs(value_noise(x * 2, y * 2, o.seed + 37)))**8
            trench = (1 - np.abs(value_noise(x * 1.5, y * 1.5, o.seed + 73)))**14
            h += np.where(sea, (n * .5 + ridge - trench) * o.submarine * shelf, 0)
    if o.thermal or o.hydraulic:
        h = erode(h, land, o)
    before_edits = h.copy()
    for e in p.edits:
        tool = e["tool"]
        if tool not in ("Elevar", "Reducir", "Suavizar", "Aplanar", "Restaurar"):
            continue
        a = edit_area(e, x, y)
        if tool in ("Elevar", "Reducir"):
            h += a * e["value"] * (1 if tool == "Elevar" else -1)
        else:
            target = {"Aplanar": e["value"], "Restaurar": before_edits}.get(tool)
            if tool == "Suavizar":
                target = cv2.GaussianBlur(h, (0, 0), 2)
            h += a * (target - h)
    h[land] = np.maximum(h[land], o.sea)
    h[sea] = np.minimum(h[sea], o.sea)
    h[~inside] = o.minimum
    confidence[~inside] = 0
    return dict(height=np.clip(h, o.minimum, o.maximum).astype("f"), before=raw, original=rgb, corrected=corrected,
                category=idx, confidence=confidence, land=land, ocean=sea, river=river, lake=lake, ext=ext,
                valid=inside | (ext & (o.outside == "Océano profundo")), present=present, lines=lines)


def quantize(h, o):
    return np.rint(np.clip((h.astype("float64") - o.minimum) / (o.maximum - o.minimum), 0, 1) * 65535).astype("uint16")
