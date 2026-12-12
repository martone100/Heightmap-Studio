"""Lienzo cartográfico, inspección y malla de previsualización por CPU."""
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import cv2
import numpy as np
from PySide6.QtCore import Qt, Signal, QPointF, QRectF, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QImage, QPolygonF, QFont
from PySide6.QtWidgets import QWidget

MODES = ["Elevaciones", "Original", "Corregida", "Antes del detalle", "Gris 16 bits", "Relieve sombreado", "Pendientes",
         "Curvas de nivel", "Batimetría", "Categorías", "Confianza", "Exterior", "Validez", "Tierra", "Océanos", "Lagos",
         "Ríos", "Líneas detectadas", "Diagnóstico de uniones", "Referencia", "Malla 3D", "Globo experimental"]
MASKS = {"Exterior": "ext", "Validez": "valid", "Tierra": "land", "Océanos": "ocean", "Lagos": "lake", "Ríos": "river", "Líneas detectadas": "lines"}
RAMP = np.array([[12, 32, 55], [26, 77, 102], [65, 135, 150], [157, 199, 190], [193, 191, 139], [120, 146, 91],
                 [134, 119, 78], [143, 117, 99], [212, 207, 192], [250, 250, 242]], "B")


def topo(height, o):
    xp = np.array([o.minimum, o.minimum * .68 + o.sea * .32, o.minimum * .25 + o.sea * .75, o.sea - 0.01, o.sea,
                   o.sea + (o.maximum - o.sea) * .04, o.sea + (o.maximum - o.sea) * .17, o.sea + (o.maximum - o.sea) * .44,
                   o.sea + (o.maximum - o.sea) * .76, o.maximum])
    return np.stack([np.interp(height, xp, RAMP[:, i]) for i in range(3)], axis=-1).astype("B")


def raster(d, p, mode):
    o = p.o
    h = d["height"]
    gy, gx = np.gradient(h)
    if mode in ("Original", "Corregida", "Referencia"):
        rgb = d[{"Original": "original", "Corregida": "corrected", "Referencia": "reference"}[mode]].copy()
    elif mode in ("Elevaciones", "Antes del detalle", "Malla 3D", "Globo experimental"):
        rgb = topo(d["before"] if mode == "Antes del detalle" else h, o)
        shade = np.clip(.96 + (gy - gx) / 900, .72, 1.14)[:, :, None]
        rgb = np.clip(rgb * shade, 0, 255).astype("B")
    elif mode == "Categorías":
        rgb = np.array([v[1] for v in p.palette], "B")[d["category"]]
    elif mode == "Diagnóstico de uniones":
        rgb = (d["original"] * .42).astype("B")
        q = h.shape[1] // p.cols
        for c in range(1, p.cols):
            x = c * q
            intensity = np.minimum(255, 35 + np.abs(h[:, x] - h[:, x - 1]) * .15)
            rgb[:, x, 0] = intensity
        for r in range(1, p.rows):
            y = r * q
            rgb[y, :, 0] = np.minimum(255, 35 + np.abs(h[y] - h[y - 1]) * .15)
    elif mode == "Curvas de nivel":
        rgb = topo(h, o)
        level = np.floor(h / 200)
        edges = (level != np.roll(level, 1, 0)) | (level != np.roll(level, 1, 1))
        rgb[edges] = (56, 62, 54)
    else:
        if mode in MASKS:
            v = d[MASKS[mode]].astype("f")
        elif mode == "Confianza":
            v = d["confidence"]
        elif mode == "Pendientes":
            v = np.arctan(np.hypot(gx, gy) / 50) / (np.pi * .5)
        elif mode == "Relieve sombreado":
            v = np.clip(.55 + (gy - gx) / 700, 0, 1)
        elif mode == "Batimetría":
            v = np.where(d["ocean"], (o.sea - h) / (o.sea - o.minimum), 0)
        else:
            v = (h - o.minimum) / (o.maximum - o.minimum)
        rgb = np.repeat(np.clip(v * 255, 0, 255).astype("B")[:, :, None], 3, axis=2)
    if mode not in ("Exterior", "Original", "Referencia", "Corregida", "Validez"):
        rgb[d["ext"]] = (26, 32, 39)
    yy, xx = np.indices(h.shape)
    missing = ~d["present"]
    rgb[missing] = np.where(((xx[missing] + yy[missing]) % 14 < 2)[:, None], (64, 68, 72), (40, 43, 47))
    return np.ascontiguousarray(rgb)


class Atlas(QWidget):
    inspected = Signal(float, float)
    picked = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumSize(320, 300)
        self.p = self.d = None
        self.mode = "Elevaciones"
        self.grid = True
        self.zoom = 1.
        self.pan = QPointF()
        self.angle = -.66
        self.tilt = .68
        self.exaggeration = 1.
        self.ocean = True
        self.before = False
        self.selected = None
        self.drag = None
        self.moved = False
        self.mesh_points = []
        self.image = None
        self.rgb = None
        self.detail = None
        self.detail_job = None
        self.detail_pool = ThreadPoolExecutor(max_workers=1)
        self.detail_timer = QTimer(self)
        self.detail_timer.setSingleShot(True)
        self.detail_timer.timeout.connect(self.refresh_detail)

    def show_data(self, p, d, mode):
        self.p, self.d, self.mode = p, d, mode
        if d is not None:
            self.rgb = raster(d, p, mode)
            a = self.rgb
            self.image = QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format_RGB888).copy()
        self.detail = None
        self.detail_timer.start(100)
        self.update()

    def refresh_detail(self):
        if self.detail_job is not None:
            future, data, mode, bounds = self.detail_job
            if not future.done():
                self.detail_timer.start(50)
                return
            self.detail_job = None
            try:
                patch = future.result()
            except (OSError, ValueError, cv2.error):
                return
            if data is self.d and mode == self.mode:
                image = QImage(patch.data, patch.shape[1], patch.shape[0], patch.strides[0], QImage.Format_RGB888).copy()
                self.detail = (bounds, image)
                self.update()
        if self.d is None or self.mode in ("Referencia", "Diagnóstico de uniones", "Malla 3D", "Globo experimental"):
            return
        frame = self.frame()
        visible = frame.intersected(QRectF(self.rect()))
        if visible.isEmpty() or frame.width() <= self.d["height"].shape[1]:
            return
        left, top = self.xy(visible.topLeft())
        right, bottom = self.xy(visible.bottomRight())
        bounds = (left, top, right, bottom)
        if self.detail is not None and self.detail[0] == bounds:
            return
        nx = max(2, min(1200, math.ceil(visible.width() * self.devicePixelRatioF())))
        ny = max(2, min(1200, math.ceil(visible.height() * self.devicePixelRatioF())))
        from project import Mosaic
        from terrain import reconstruct
        context = self.context
        context = replace(context, mosaic=Mosaic(context.p))
        mode = self.mode

        def compute():
            halo = max(12, context.p.o.margin, context.p.o.thermal + 3, context.p.o.hydraulic + 3)
            x = left + (np.arange(-halo, nx + halo, dtype="f") + .5) * ((right - left) / nx)
            y = top + (np.arange(-halo, ny + halo, dtype="f") + .5) * ((bottom - top) / ny)
            if mode == "Original":
                rgba = context.mosaic.sample(x, y)
                rgb = rgba[:, :, :3].copy()
                rgb[rgba[:, :, 3] <= 127] = (40, 43, 47)
            else:
                rgb = raster(reconstruct(context, x, y), context.p, mode)
            return np.ascontiguousarray(rgb[halo:-halo, halo:-halo])

        self.detail_job = (self.detail_pool.submit(compute), self.d, mode, bounds)
        self.detail_timer.start(50)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.detail_timer.start(120)

    def frame(self):
        ratio = self.p.cols / self.p.rows if self.p else 1
        w = min(self.width() - 54, (self.height() - 52) * ratio) * self.zoom
        h = w / ratio
        return QRectF((self.width() - w) / 2 + self.pan.x(), (self.height() - h) / 2 + self.pan.y(), w, h)

    def home(self):
        self.zoom = 1
        self.pan = QPointF()
        self.detail = None
        self.detail_timer.start(120)
        self.update()

    def xy(self, pos):
        rect = self.frame()
        return ((pos.x() - rect.x()) / rect.width() * self.p.cols, (pos.y() - rect.y()) / rect.height() * self.p.rows)

    def paintEvent(self, event):
        qp = QPainter(self)
        qp.fillRect(self.rect(), QColor("#14191e"))
        qp.setPen(QPen(QColor("#1f272c")))
        for x in range(0, self.width(), 24):
            for y in range(0, self.height(), 24):
                qp.drawPoint(x, y)
        if self.d is None:
            qp.setPen(QColor("#b7c8bd"))
            qp.setFont(QFont("Segoe UI", 15))
            qp.drawText(self.rect().adjusted(12, -34, -12, 0), Qt.AlignCenter, "Importa un mapa para empezar")
            qp.setPen(QColor("#88958f"))
            qp.setFont(QFont("Segoe UI", 10))
            qp.drawText(self.rect().adjusted(16, 28, -16, 0), Qt.AlignCenter, "Carpeta de sectores PNG o WEBP, o un mapamundi completo")
        elif self.mode == "Malla 3D":
            self.draw_mesh(qp)
        elif self.mode == "Globo experimental":
            self.draw_globe(qp)
        else:
            r = self.frame()
            qp.setRenderHint(QPainter.SmoothPixmapTransform)
            qp.drawImage(r, self.image)
            if self.detail is not None:
                (left, top, right, bottom), image = self.detail
                sx, sy = r.width() / self.p.cols, r.height() / self.p.rows
                qp.drawImage(QRectF(r.x() + left * sx, r.y() + top * sy, (right - left) * sx, (bottom - top) * sy), image)
            if self.grid:
                qp.setPen(QPen(QColor(210, 226, 218, 95), 1, Qt.DotLine))
                for i in range(self.p.cols + 1):
                    x = r.x() + i * r.width() / self.p.cols
                    qp.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                for i in range(self.p.rows + 1):
                    y = r.y() + i * r.height() / self.p.rows
                    qp.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                qp.setPen(QColor("#aebbb4"))
                qp.setFont(QFont("Consolas", 8))
                for c in range(self.p.cols):
                    x = r.x() + (c + .5) * r.width() / self.p.cols
                    qp.drawText(QPointF(x - 5, r.top() - 6), str(c + 1))
                for row in range(self.p.rows):
                    y = r.y() + (row + .5) * r.height() / self.p.rows
                    qp.drawText(QPointF(r.left() - 19, y + 3), str(row + 1))
            if self.selected:
                row, col = self.selected
                qp.setPen(QPen(QColor("#b8e3b2"), 2))
                qp.drawRect(QRectF(r.x() + (col - 1) * r.width() / self.p.cols, r.y() + (row - 1) * r.height() / self.p.rows,
                                   r.width() / self.p.cols, r.height() / self.p.rows))
        qp.end()

    def draw_mesh(self, qp):
        d, p = self.d, self.p
        h = d["before"] if self.before else d["height"]
        ys = np.linspace(0, h.shape[0] - 1, min(66, h.shape[0]), dtype=int)
        xs = np.linspace(0, h.shape[1] - 1, min(66, h.shape[1]), dtype=int)
        ij = np.ix_(ys, xs)
        z = h[ij].copy()
        rgb = topo(z, p.o)
        if self.ocean:
            z[d["ocean"][ij]] = p.o.sea
            rgb[d["ocean"][ij]] = (51, 113, 139)
        z = (z - p.o.sea) / (p.o.maximum - p.o.minimum) * self.exaggeration * .42
        x, y = np.meshgrid(xs / h.shape[1] - .5, ys / h.shape[0] - .5)
        y *= p.rows / p.cols
        u = x * math.cos(self.angle) - y * math.sin(self.angle)
        depth = x * math.sin(self.angle) + y * math.cos(self.angle)
        scale = min(self.width(), self.height()) * .88 * self.zoom
        sx = self.width() / 2 + self.pan.x() + scale * u
        sy = self.height() / 2 + self.pan.y() + scale * (depth * math.sin(self.tilt) - z * math.cos(self.tilt))
        valid = d["valid"][ij]
        self.mesh_points = []
        qp.setPen(Qt.NoPen)
        for index in np.argsort(depth[:-1, :-1], axis=None):
            i, j = np.unravel_index(index, depth[:-1, :-1].shape)
            corners = [(i, j), (i, j + 1), (i + 1, j + 1), (i + 1, j)]
            if not all(valid[a, b] for a, b in corners):
                continue
            poly = QPolygonF([QPointF(sx[a, b], sy[a, b]) for a, b in corners])
            tint = np.clip(.96 + (z[i, j] - z[i + 1, j]) * 3, .65, 1.18)
            col = QColor(*np.clip(rgb[i, j] * tint, 0, 255).astype(int).tolist())
            qp.setBrush(col)
            qp.setPen(QPen(col, .7))
            qp.drawPolygon(poly)
            self.mesh_points.append((sx[i, j], sy[i, j], xs[j] / h.shape[1] * p.cols, ys[i] / h.shape[0] * p.rows))

    def draw_globe(self, qp):
        from projection import equirectangular
        ctx = self.context
        if self.p.o.projection != "Ortográfica" or self.p.o.mode != "Planetario":
            qp.setPen(QColor("#cad9d0"))
            qp.drawText(self.rect(), Qt.AlignCenter, "Define la proyección ortográfica en Configuración.")
            return
        if getattr(self, "sphere_key", None) != id(self.d):
            heights, valid = equirectangular(ctx, self.d, 768)
            self.sphere = topo(heights, self.p.o)
            self.sphere[~valid] = (35, 40, 47)
            self.sphere_key = id(self.d)
        side = 360
        y, x = np.mgrid[-1:1:complex(side), -1:1:complex(side)]
        zz = 1 - x * x - y * y
        z = np.sqrt(np.maximum(0, zz))
        lat = np.arcsin(np.clip(-y * np.cos(self.tilt) + z * np.sin(self.tilt), -1, 1))
        lon = np.arctan2(x, z * np.cos(self.tilt) + y * np.sin(self.tilt)) + self.angle
        u = (lon / (2 * np.pi) + .5) % 1 * self.sphere.shape[1]
        v = (.5 - lat / np.pi) * self.sphere.shape[0]
        rgb = cv2.remap(self.sphere, u.astype("f"), v.astype("f"), cv2.INTER_NEAREST)
        rgb[zz < 0] = (20, 25, 30)
        im = QImage(rgb.data, side, side, side * 3, QImage.Format_RGB888)
        s = min(self.width(), self.height()) * .85 * self.zoom
        qp.drawImage(QRectF((self.width() - s) / 2 + self.pan.x(), (self.height() - s) / 2 + self.pan.y(), s, s), im)

    def mousePressEvent(self, e):
        self.drag = e.position()
        self.anchor = e.position()
        self.moved = False

    def mouseMoveEvent(self, e):
        if self.d is None:
            return
        if self.drag is not None:
            delta = e.position() - self.drag
            self.moved |= (e.position() - self.anchor).manhattanLength() > 3
            if self.mode in ("Malla 3D", "Globo experimental") and e.buttons() & Qt.LeftButton:
                self.angle += delta.x() * .01
                self.tilt = max(-1.48, min(1.48, self.tilt + delta.y() * .008))
            else:
                self.pan += delta
                self.detail_timer.start(120)
            self.drag = e.position()
            self.update()
        elif self.mode not in ("Malla 3D", "Globo experimental"):
            self.inspected.emit(*self.xy(e.position()))

    def mouseReleaseEvent(self, e):
        self.drag = None
        if self.d is None or self.moved or e.button() != Qt.LeftButton:
            return
        if self.mode == "Malla 3D" and self.mesh_points:
            _, _, x, y = min(self.mesh_points, key=lambda v: (v[0] - e.position().x())**2 + (v[1] - e.position().y())**2)
            self.picked.emit(x, y)
        elif self.mode != "Globo experimental":
            self.picked.emit(*self.xy(e.position()))

    def wheelEvent(self, e):
        previous = self.zoom
        self.zoom = max(.25, min(64, self.zoom * (1.16 if e.angleDelta().y() > 0 else 1 / 1.16)))
        if self.mode not in ("Malla 3D", "Globo experimental"):
            center = QPointF(self.width() / 2, self.height() / 2)
            offset = e.position() - center
            self.pan = offset + (self.pan - offset) * (self.zoom / previous)
        self.detail_timer.start(120)
        self.update()
