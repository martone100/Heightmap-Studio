"""Heightmap Studio · interfaz de escritorio en español."""
import copy
import ctypes
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path
from threading import Event

import cv2
import numpy as np
from PIL import Image
from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtGui import QIcon, QPixmap, QColor, QKeySequence, QShortcut
from PySide6.QtCore import Qt

from exporter import HEIGHT_FORMATS, export
from project import Project, RESOLUTIONS, atomic_json, coords, key
from terrain import Context, Mosaic, make_context, reconstruct
from views import Atlas, MODES

TITLE = "Heightmap Studio"
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EtherwaldHeightmapStudio"
STYLE = """
QWidget {background:#20272b;color:#e0e8e1;font:10pt 'Segoe UI';}
QMainWindow, QStackedWidget {background:#171d21;}
QLabel[role="muted"] {color:#9aaa9f;}
QLabel[role="title"] {font:600 16pt 'Segoe UI';color:#edf4e9;}
QLabel[role="brand"] {font:600 17pt 'Segoe UI';color:#dcf2d5;}
QPushButton,QComboBox,QSpinBox,QDoubleSpinBox,QLineEdit {background:#2c363a;border:1px solid #46534e;border-radius:4px;padding:5px 7px;min-height:17px;}
QPushButton:hover {background:#3a4945;border-color:#95b790;}
QPushButton:disabled {color:#79847e;border-color:#35403c;}
QPushButton[role="primary"] {background:#b4d7a4;color:#14251c;font-weight:600;padding:8px 12px;}
QPushButton[role="nav"] {text-align:left;background:transparent;border:none;padding:9px 14px;}
QPushButton[role="nav"]:checked {background:#33453c;color:#c9eac0;}
QScrollArea,QFrame {border:0;} QToolTip {color:#111;background:#e2edda;}
QProgressBar {background:#131b1c;border:0;border-radius:3px;max-height:6px;color:transparent;}
QProgressBar::chunk {background:#abd399;} QSplitter::handle {background:#11191b;width:2px;}
QHeaderView::section {background:#35413e;color:#d9e8d8;padding:5px;}
QTableWidget,QListWidget,QPlainTextEdit {background:#1b2226;border:1px solid #3c4945;}
"""
PAGES = ["Inicio", "Mapa", "Análisis", "Alturas", "Generación procedural", "Edición", "Exportación", "Configuración"]


class Cancelled(Exception):
    pass


class Worker(C.QThread):
    progress = C.Signal(int, int, str)
    result = C.Signal(object)
    error = C.Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.stop = Event()

    def check(self):
        if self.stop.is_set():
            raise Cancelled("Operación cancelada.")

    def tick(self, n, total, msg):
        self.check()
        self.progress.emit(n, total, msg)

    def run(self):
        try:
            self.result.emit(self.fn(self.tick, self.check))
        except Cancelled as e:
            self.error.emit(str(e))
        except Exception as e:
            self.error.emit(str(e) or traceback.format_exc())


def label(text, role=None):
    w = W.QLabel(text)
    w.setWordWrap(True)
    if role:
        w.setProperty("role", role)
    return w


def button(text, slot, role=None):
    b = W.QPushButton(text)
    if role:
        b.setProperty("role", role)
    b.clicked.connect(lambda: slot())
    return b


def spin(value, low, high, step=1, decimals=None):
    w = W.QSpinBox() if decimals is None else W.QDoubleSpinBox()
    if decimals is not None:
        w.setDecimals(decimals)
    w.setRange(low, high)
    w.setSingleStep(step)
    w.setValue(value)
    w.setKeyboardTracking(False)
    return w


def combo(items, value):
    w = W.QComboBox()
    w.addItems([str(i) for i in items])
    w.setCurrentText(str(value))
    return w


def preview(p, tick, check):
    p.check()
    cv2.setNumThreads(p.o.threads)
    cv2.ocl.setUseOpenCL(p.o.gpu and cv2.ocl.haveOpenCL())
    sig = p.signature()
    cache = (Path(p.o.cache_dir) if p.o.cache_dir else HOME / "Cache") / p.uid
    cache.mkdir(parents=True, exist_ok=True)
    file = cache / ("v2-" + sig + ".npz")
    if file.exists():
        try:
            with np.load(file, allow_pickle=False) as archive:
                data = {k[2:]: archive[k] for k in archive.files if k.startswith("d_")}
                layers = {k[2:]: archive[k] for k in archive.files if k.startswith("c_")}
                ctx = Context(p, Mosaic(p), int(archive["q"]), layers, tuple(archive["circle"].tolist()))
            return ctx, data
        except (OSError, ValueError, EOFError, KeyError):
            pass
    ctx = make_context(p, tick)
    q = ctx.q
    x = (np.arange(p.cols * q, dtype="f") + .5) / q
    y = (np.arange(p.rows * q, dtype="f") + .5) / q
    tick(0, 1, "Reconstruyendo elevaciones y cauces")
    data = reconstruct(ctx, x, y)
    if "reference" in ctx.layers:
        data["reference"] = ctx.layers["reference"]
    check()
    temp = cache / (sig + "." + str(os.getpid()) + ".npz")
    np.savez_compressed(temp, q=ctx.q, circle=ctx.circle, **{"d_" + k: v for k, v in data.items()}, **{"c_" + k: v for k, v in ctx.layers.items()})
    os.replace(temp, file)
    # Conservar las dos revisiones recientes del mismo proyecto.
    old = sorted(cache.glob("*.npz"), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in old[2:]:
        if path.name.startswith("v2-") or len(path.stem) == 64:
            path.unlink(missing_ok=True)
    return ctx, data


class Studio(W.QMainWindow):
    def __init__(self, recovery=True):
        super().__init__()
        self.p = Project()
        self.path = None
        self.ctx = None
        self.data = None
        self.worker = None
        self.history = []
        self.future = []
        self.ready = False
        self.settings = C.QSettings("Etherwald", "HeightmapStudio")
        self.notes = []
        self.brush = "Inspeccionar"
        self.radius = .07
        self.value = 120
        self.sample_color = None
        self.section = 0
        self.pages = []
        self.nav = []
        self.setWindowTitle(TITLE)
        self.resize(1360, 820)
        self.setMinimumSize(980, 600)
        self.setStyleSheet(STYLE)
        root = W.QWidget()
        self.setCentralWidget(root)
        layout = W.QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = W.QWidget()
        bar = W.QHBoxLayout(head)
        bar.setContentsMargins(18, 9, 16, 9)
        brand_icon = W.QLabel()
        pixmap = QPixmap(str(Path(__file__).with_name("logo.png")))
        brand_icon.setPixmap(pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        bar.addWidget(brand_icon)
        bar.addWidget(label(TITLE, "brand"))
        bar.addStretch()
        self.doc = label("Proyecto nuevo", "muted")
        bar.addWidget(self.doc)
        self.savebtn = button("Guardar proyecto", self.save)
        bar.addWidget(self.savebtn)
        self.generate = button("Generar heightmaps automáticamente", self.automatic, "primary")
        bar.addWidget(self.generate)
        layout.addWidget(head)
        body = W.QSplitter()
        layout.addWidget(body, 1)
        self.sidebar = W.QWidget()
        nav = W.QVBoxLayout(self.sidebar)
        nav.setContentsMargins(6, 14, 6, 12)
        nav.setSpacing(3)
        for i, name in enumerate(PAGES):
            b = button(name, lambda i=i: self.select_page(i), "nav")
            b.setCheckable(True)
            nav.addWidget(b)
            self.nav.append(b)
        nav.addStretch()
        self.count = label("0 / 100 sectores", "muted")
        nav.addWidget(self.count)
        body.addWidget(self.sidebar)
        center = W.QWidget()
        cl = W.QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        tools = W.QHBoxLayout()
        tools.setContentsMargins(10, 6, 10, 6)
        self.mode = combo(MODES, "Original")
        self.mode.currentTextChanged.connect(self.redraw)
        tools.addWidget(self.mode, 1)
        self.grid = W.QCheckBox("Cuadrícula")
        self.grid.setChecked(True)
        self.grid.toggled.connect(self.toggle_grid)
        tools.addWidget(self.grid)
        tools.addWidget(button("Encuadrar", lambda: self.atlas.home()))
        cl.addLayout(tools)
        self.atlas = Atlas()
        self.atlas.inspected.connect(self.inspect)
        self.atlas.picked.connect(self.pick)
        cl.addWidget(self.atlas, 1)
        self.inspector = label("Sin selección", "muted")
        self.inspector.setContentsMargins(12, 6, 10, 6)
        cl.addWidget(self.inspector)
        body.addWidget(center)
        self.scroll = W.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.stack = W.QStackedWidget()
        self.scroll.setWidget(self.stack)
        body.addWidget(self.scroll)
        body.setSizes([165, 825, 350])
        body.setStretchFactor(1, 1)
        body.setCollapsible(0, False)
        body.setCollapsible(2, False)
        foot = W.QHBoxLayout()
        foot.setContentsMargins(12, 3, 12, 4)
        self.status = label("Listo", "muted")
        foot.addWidget(self.status, 1)
        self.progress = W.QProgressBar()
        self.progress.setFixedWidth(110)
        self.progress.setTextVisible(False)
        foot.addWidget(self.progress)
        self.abort = button("Cancelar", lambda: self.worker.stop.set() if self.worker else None)
        self.abort.setEnabled(False)
        foot.addWidget(self.abort)
        layout.addLayout(foot)
        self.autosave = C.QTimer(self)
        self.autosave.setSingleShot(True)
        self.autosave.timeout.connect(self.backup)
        self.shortcuts = []
        for seq, fn in [("Ctrl+S", self.save), ("Ctrl+O", self.open_project), ("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo)]:
            sh = QShortcut(QKeySequence(seq), self)
            sh.activated.connect(lambda fn=fn: fn() if self.worker is None else None)
            self.shortcuts.append(sh)
        self.forms()
        if recovery and (HOME / "recuperacion.ehmap").exists():
            if W.QMessageBox.question(self, "Recuperación", "¿Recuperar la última sesión con cambios?") == W.QMessageBox.Yes:
                self.load_path(HOME / "recuperacion.ehmap", recovered=True)

    def form(self, title):
        w = W.QWidget()
        layout = W.QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(8)
        layout.addWidget(label(title, "title"))
        self.stack.addWidget(w)
        self.pages.append(layout)
        return layout

    def field(self, layout, name, w):
        layout.addWidget(label(name, "muted"))
        layout.addWidget(w)
        return w

    def numeric(self, layout, attr, name, lo, hi, step=1, dec=None):
        w = spin(getattr(self.p.o, attr), lo, hi, step, dec)
        w.valueChanged.connect(lambda v: self.setopt(attr, v))
        return self.field(layout, name, w)

    def choose(self, layout, attr, name, items):
        w = combo(items, getattr(self.p.o, attr))
        w.currentTextChanged.connect(lambda v: self.setopt(attr, int(v) if attr == "resolution" else v))
        return self.field(layout, name, w)

    def flag(self, layout, attr, name):
        w = W.QCheckBox(name)
        w.setChecked(getattr(self.p.o, attr))
        w.toggled.connect(lambda v: self.setopt(attr, v))
        layout.addWidget(w)
        return w

    def select_page(self, i):
        self.section = i
        self.stack.setCurrentIndex(i)
        for j, b in enumerate(self.nav):
            b.setChecked(j == i)
        self.scroll.verticalScrollBar().setValue(0)

    def forms(self):
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()
        self.pages = []
        a = self.form("Inicio")
        for t, fn in [("Nuevo proyecto", self.new), ("Abrir proyecto…", self.open_project), ("Guardar como…", lambda: self.save(True)),
                      ("Importar carpeta…", lambda: self.import_images("folder")), ("Elegir sectores…", lambda: self.import_images("files")),
                      ("Importar mapamundi…", lambda: self.import_images("world"))]:
            a.addWidget(button(t, fn))
        a.addWidget(label("Proyectos recientes", "muted"))
        for path in self.settings.value("recent", [], type=list)[:6]:
            b = button(Path(path).name, lambda path=path: self.load_path(path))
            b.setToolTip(path)
            a.addWidget(b)
        if self.notes:
            log = W.QPlainTextEdit("\n".join(self.notes))
            log.setReadOnly(True)
            a.addWidget(log)
        a = self.form("Mapa")
        a.addWidget(label(f"Cuadrícula de {self.p.rows} filas × {self.p.cols} columnas"))
        a.addWidget(button("Cambiar cuadrícula…", self.dimensions))
        a.addWidget(button("Mover sector seleccionado…", self.move_sector))
        a.addWidget(button("Girar sector 90°", lambda: self.transform_tile("rotation")))
        a.addWidget(button("Reflejar sector", lambda: self.transform_tile("mirror")))
        a.addWidget(button("Añadir mapa de referencia…", self.reference))
        a.addWidget(button("Comparar y alinear sector…", self.align))
        self.choose(a, "mode", "Coordenadas", ["Plano", "Circular", "Planetario"])
        self.flag(a, "auto_circle", "Estimar círculo automáticamente")
        for attr, t, lo, hi in [("cx", "Centro X (fracción)", 0, 1), ("cy", "Centro Y (fracción)", 0, 1), ("radius", "Radio (lado menor)", .01, 2)]:
            self.numeric(a, attr, t, lo, hi, .005, 3)
        self.choose(a, "outside", "Exterior", ["Excluir", "Océano profundo", "Identificar"])
        a = self.form("Análisis")
        for t in ["Categorías", "Confianza", "Océanos", "Lagos", "Ríos", "Exterior", "Líneas detectadas", "Diagnóstico de uniones"]:
            a.addWidget(button(t, lambda t=t: self.mode.setCurrentText(t)))
        self.numeric(a, "correction", "Corrección de líneas", 0, 1, .05, 2)
        self.numeric(a, "protection", "Protección de detalles", 0, 1, .05, 2)
        a.addWidget(button("Informe de hidrología", self.hydrology))
        a = self.form("Alturas")
        for attr, t in [("minimum", "Mínima (m)"), ("maximum", "Máxima (m)"), ("sea", "Nivel del mar (m)")]:
            self.numeric(a, attr, t, -100000, 100000, 50, 1)
        self.numeric(a, "curve", "Exponente de la curva terrestre", .1, 5, .05, 2)
        self.numeric(a, "relief", "Intensidad del relieve original", .1, 4, .05, 2)
        a.addWidget(button("Editar paleta…", self.palette_editor))
        a.addWidget(button("Muestrear color en el mapa", self.sample))
        a.addWidget(button("Guardar paleta…", lambda: self.palette_file(False)))
        a.addWidget(button("Cargar paleta…", lambda: self.palette_file(True)))
        a = self.form("Generación procedural")
        for spec in [
            ("seed", "Semilla", 0, 10000000), ("frequency", "Frecuencia por sector", .1, 256, .25, 2),
            ("amplitude", "Detalle sintético terrestre (m)", 0, 5000, 10, 1), ("submarine", "Detalle submarino (m)", 0, 5000, 10, 1),
            ("octaves", "Octavas", 1, 9), ("persistence", "Persistencia", .05, 1, .05, 2), ("lacunarity", "Lacunaridad", 1, 4, .1, 2),
            ("roughness", "Rugosidad de crestas", 0, 1, .05, 2), ("thermal", "Erosión térmica (iteraciones)", 0, 24),
            ("hydraulic", "Erosión hidráulica (iteraciones)", 0, 24), ("sediment", "Transporte de sedimento", 0, 1, .05, 2),
            ("beach", "Anchura de playa (sectores)", .001, .5, .005, 3), ("coast_height", "Cota costera sobre el mar (m)", 0, 500, 1, 1),
            ("coast_slope", "Exponente de pendiente costera", .1, 5, .1, 2), ("cliff", "Intensidad de acantilado", 0, 1, .05, 2),
            ("shelf", "Anchura de plataforma (sectores)", .001, 2, .01, 3), ("near_depth", "Profundidad costera (m)", .1, 1000, 1, 1),
            ("channel_depth", "Profundidad de cauce (m)", 0, 400, 1, 1), ("channel_width", "Radio adicional de cauce (sectores)", 0, .08, .001, 3),
            ("river_smooth", "Suavizado de cauces", 0, 1, .05, 2)]:
            self.numeric(a, *spec)
        a.addWidget(button("Comparar antes del detalle", lambda: self.mode.setCurrentText("Antes del detalle")))
        a = self.form("Edición")
        self.brushbox = combo(["Inspeccionar", "Elevar", "Reducir", "Suavizar", "Aplanar", "Restaurar", "Tierra", "Océano", "Río", "Lago", "Corregir línea", "Proteger línea"], self.brush)
        self.brushbox.currentTextChanged.connect(lambda s: setattr(self, "brush", s))
        self.field(a, "Herramienta", self.brushbox)
        radius = spin(self.radius, .002, 2, .005, 3)
        radius.valueChanged.connect(lambda v: setattr(self, "radius", v))
        self.field(a, "Radio del pincel (sectores)", radius)
        val = spin(self.value, -10000, 10000, 10, 1)
        val.valueChanged.connect(lambda v: setattr(self, "value", v))
        self.field(a, "Intensidad o cota de aplanado (m)", val)
        a.addWidget(label("Pulsa sobre el mapa para aplicar una pincelada. Arrastra para desplazar la vista.", "muted"))
        a.addWidget(button("Deshacer", self.undo))
        a.addWidget(button("Rehacer", self.redo))
        a = self.form("Exportación")
        self.choose(a, "profile", "Perfil", ["Unity", "TerreSculptor"])
        self.choose(a, "resolution", "Muestras de altura por lado", RESOLUTIONS)
        for attr, t in [("sector_x", "Anchura del sector (m)"), ("sector_z", "Fondo del sector (m)"), ("origin_x", "Origen X (m)"), ("origin_z", "Origen Z (m)")]:
            self.numeric(a, attr, t, 0 if attr.startswith("sector") else -1e9, 1e9, 100, 2)
        self.choose(a, "endian", "Orden de bytes RAW", ["Little", "Big"])
        self.flag(a, "flip", "Invertir filas de salida")
        self.choose(a, "origin", "Origen de numeración", ["Noroeste", "Suroeste"])
        pattern = W.QLineEdit(self.p.o.naming)
        pattern.editingFinished.connect(lambda: self.setopt("naming", pattern.text()))
        self.field(a, "Nombre de sector · {row} y {col}", pattern)
        for f in [*HEIGHT_FORMATS, "Máscaras", "Textura original", "Textura corregida", "Previsualización", "Global", "Importador Unity", "Equirectangular"]:
            cb = W.QCheckBox(f)
            cb.setChecked(f in self.p.o.formats)
            cb.toggled.connect(lambda on, f=f: self.format(f, on))
            a.addWidget(cb)
        a.addWidget(button("Exportar y validar…", self.export_dialog, "primary"))
        a.addWidget(button("Verificar una exportación…", self.validate_dialog))
        a = self.form("Configuración")
        a.addWidget(label("Español · procesamiento por CPU", "muted"))
        accel = self.flag(a, "gpu", "Acelerar CIELAB con OpenCL si está disponible")
        accel.setEnabled(cv2.ocl.haveOpenCL())
        a.addWidget(button("Abrir manual de usuario", self.manual))
        for spec in [("ram", "Presupuesto de trabajo (MiB)", 256, 16384, 128), ("threads", "Hilos de OpenCV", 1, 32),
                     ("margin", "Solapamiento mínimo (muestras)", 4, 128), ("quality", "Previsualización (muestras/sector)", 16, 512, 16)]:
            self.numeric(a, *spec)
        a.addWidget(button("Elegir caché y temporales…", self.cache_folder))
        a.addWidget(label(self.p.o.cache_dir or "Caché local del usuario", "muted"))
        self.choose(a, "projection", "Proyección planetaria", ["Sin definir", "Ortográfica"])
        self.numeric(a, "latitude", "Latitud central (°)", -90, 90, 1, 2)
        self.numeric(a, "longitude", "Longitud central (°)", -180, 180, 1, 2)
        a.addWidget(label("Previsualización 3D", "muted"))
        exaggeration = spin(self.atlas.exaggeration, .1, 8, .1, 1)
        exaggeration.valueChanged.connect(lambda v: self.display_set("exaggeration", v))
        self.field(a, "Exageración vertical", exaggeration)
        for text, attr in [("Superficie del océano", "ocean"), ("Antes del detalle y la erosión", "before")]:
            cb = W.QCheckBox(text)
            cb.setChecked(getattr(self.atlas, attr))
            cb.toggled.connect(lambda v, attr=attr: self.display_set(attr, v))
            a.addWidget(cb)
        for page in self.pages:
            page.addStretch()
        self.select_page(self.section)
        self.header()

    def header(self):
        self.count.setText(f"{len(self.p.tiles)} / {self.p.rows * self.p.cols} sectores")
        self.doc.setText(self.path.name if self.path else "Proyecto nuevo")

    def display_set(self, k, v):
        setattr(self.atlas, k, v)
        self.atlas.update()

    def toggle_grid(self, v):
        self.display_set("grid", v)

    def remember(self):
        self.history.append(copy.deepcopy(self.p))
        self.history = self.history[-40:]
        self.future.clear()

    def changed(self, terrain=True):
        if terrain:
            self.ready = False
        self.autosave.start(650)
        self.header()
        self.status.setText("Cambios pendientes de generar" if not self.ready else "Configuración de exportación actualizada")

    def setopt(self, k, v):
        if getattr(self.p.o, k) == v:
            return
        self.remember()
        setattr(self.p.o, k, v)
        self.changed(k not in {"profile", "resolution", "endian", "flip", "origin", "naming", "sector_x", "sector_z", "origin_x", "origin_z", "formats"})

    def format(self, f, on):
        formats = list(self.p.o.formats)
        if on and f not in formats:
            formats.append(f)
        elif not on and f in formats:
            formats.remove(f)
        self.setopt("formats", formats)

    def undo(self):
        if self.history:
            self.future.append(self.p)
            self.p = self.history.pop()
            self.forms()
            self.changed()
            self.generate_preview()

    def redo(self):
        if self.future:
            self.history.append(self.p)
            self.p = self.future.pop()
            self.forms()
            self.changed()
            self.generate_preview()

    def backup(self):
        try:
            self.p.save(HOME / "recuperacion.ehmap")
        except OSError as e:
            self.status.setText(str(e))

    def msg(self, title, text):
        W.QMessageBox.information(self, title, str(text))

    def runjob(self, fn, success):
        if self.worker:
            return
        self.started = time.monotonic()
        worker = Worker(fn)
        self.worker = worker
        self.stack.setEnabled(False)
        self.generate.setEnabled(False)
        self.savebtn.setEnabled(False)
        self.abort.setEnabled(True)
        self.progress.setRange(0, 0)
        self.status.setText("Procesando…")
        worker.progress.connect(self.progressed)
        self.outcome = None
        worker.result.connect(lambda obj: setattr(self, "outcome", (True, obj)), Qt.QueuedConnection)
        worker.error.connect(lambda msg: setattr(self, "outcome", (False, msg)), Qt.QueuedConnection)
        def finish():
            self.worker = None
            worker.deleteLater()
            self.stack.setEnabled(True)
            self.generate.setEnabled(True)
            self.savebtn.setEnabled(True)
            self.abort.setEnabled(False)
            self.progress.setRange(0, 100)
            self.progress.setValue(100)
            if self.outcome and self.outcome[0]:
                try:
                    success(self.outcome[1])
                except Exception as e:
                    self.msg("Error", e)
            elif self.outcome:
                self.status.setText(self.outcome[1])
                if self.outcome[1] != "Operación cancelada.":
                    self.msg("Operación interrumpida", self.outcome[1])
        worker.finished.connect(finish, Qt.QueuedConnection)
        worker.start()

    def progressed(self, n, total, msg):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(n)
        eta = (time.monotonic() - self.started) * (total - n) / n if n else 0
        usage = ""
        if os.name == "nt":
            from ctypes import wintypes
            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(s, ctypes.c_size_t) for s in ("peak", "rss", "a", "b", "c", "d", "e", "f")]
            mem = Counters()
            mem.cb = ctypes.sizeof(mem)
            if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(mem), mem.cb):
                usage = f" · RAM {mem.rss / 2**20:.0f} MiB"
        drive = Path(self.p.o.cache_dir or HOME).anchor or "."
        self.status.setText(f"{msg}{usage} · {shutil.disk_usage(drive).free / 1e9:.1f} GB libres" + (f" · ~{eta:.0f} s" if eta else ""))

    def redraw(self, *_):
        mode = self.mode.currentText()
        if self.data is not None and mode == "Referencia" and "reference" not in self.data:
            self.status.setText("Añade un mapamundi de referencia en Mapa.")
            self.mode.setCurrentText("Original")
            return
        self.atlas.show_data(self.p, self.data, mode)

    def generate_preview(self):
        if not self.p.tiles:
            self.status.setText("Importa imágenes desde Inicio.")
            return
        p = copy.deepcopy(self.p)
        self.runjob(lambda tick, check: preview(p, tick, check), self.review)

    def automatic(self):
        self.mode.setCurrentText("Elevaciones")
        self.generate_preview()

    def manual(self):
        dlg = W.QDialog(self)
        dlg.setWindowTitle("Manual de usuario")
        dlg.resize(800, 650)
        box = W.QVBoxLayout(dlg)
        view = W.QTextBrowser()
        view.setMarkdown(Path(__file__).with_name("Manual.md").read_text("utf-8"))
        box.addWidget(view)
        dlg.exec()

    def review(self, result):
        self.ctx, self.data = result
        self.atlas.context = self.ctx
        self.ready = True
        self.redraw()
        self.status.setText("Reconstrucción lista para revisar y exportar.")

    def inspect(self, x, y):
        if self.data is None or not(0 <= x < self.p.cols and 0 <= y < self.p.rows):
            return
        d = self.data
        h, w = d["height"].shape
        i, j = int(y / self.p.rows * h), int(x / self.p.cols * w)
        r, c = int(y) + 1, int(x) + 1
        if not d["present"][i, j]:
            self.inspector.setText(f"Fila {r} · Columna {c} · Ausente o transparente")
            return
        color = d["original"][i, j].tolist()
        geo = "Exterior" if d["ext"][i, j] else self.ctx.p.palette[d["category"][i, j]][0]
        self.inspector.setText(f"F{r}  C{c}   ·   ({x:.3f}, {y:.3f})   ·   RGB {color}   ·   {geo}   ·   {d['height'][i, j]:,.1f} m   ·   confianza {d['confidence'][i, j]:.0%}")

    def pick(self, x, y):
        if self.worker or not(0 <= x < self.p.cols and 0 <= y < self.p.rows):
            return
        self.atlas.selected = (int(y) + 1, int(x) + 1)
        self.atlas.update()
        self.inspect(x, y)
        if self.sample_color is not None:
            self.sample_color = self.ctx.mosaic.sample(np.array([x]), np.array([y]))[0, 0, :3].tolist()
            self.palette_editor()
            self.sample_color = None
        elif self.section == 5 and self.brush != "Inspeccionar" and key(*self.atlas.selected) in self.p.tiles:
            self.remember()
            self.p.edits.append(dict(tool=self.brush, x=x, y=y, radius=self.radius, value=self.value))
            self.changed()
            self.generate_preview()

    def confirm_replace(self):
        if self.p.tiles:
            answer = W.QMessageBox.question(self, "Cambiar proyecto", "¿Guardar el proyecto actual antes de continuar?", W.QMessageBox.Save | W.QMessageBox.Discard | W.QMessageBox.Cancel)
            if answer == W.QMessageBox.Save:
                return self.save()
            return answer == W.QMessageBox.Discard
        return True

    def reset(self):
        self.ctx = self.data = None
        self.ready = False
        self.atlas.selected = None
        self.atlas.home()
        self.history.clear()
        self.future.clear()
        self.notes = []
        self.forms()
        self.redraw()

    def new(self):
        if not self.confirm_replace():
            return
        self.path = None
        self.p = Project()
        self.reset()
        self.dimensions()
        self.changed()

    def dimensions(self):
        r, ok = W.QInputDialog.getInt(self, "Cuadrícula", "Filas", self.p.rows, 1, 64)
        if not ok:
            return
        c, ok = W.QInputDialog.getInt(self, "Cuadrícula", "Columnas", self.p.cols, 1, 64)
        if not ok:
            return
        if any(a > r or b > c for a, b in map(coords, self.p.tiles)):
            self.msg("Cuadrícula", "Hay sectores fuera de los límites propuestos.")
            return
        self.remember()
        self.p.rows = r
        self.p.cols = c
        self.forms()
        self.changed()
        if self.p.tiles:
            self.generate_preview()

    def recent(self, path):
        rec = [str(path)] + [v for v in self.settings.value("recent", [], type=list) if v != str(path)]
        self.settings.setValue("recent", rec[:8])

    def save(self, other=False):
        path = self.path
        if other or not path:
            s = W.QFileDialog.getSaveFileName(self, "Guardar proyecto", "", "Proyecto Heightmap Studio (*.ehmap)")[0]
            if not s:
                return False
            path = Path(s).with_suffix(".ehmap")
        try:
            self.p.check()
            self.p.save(path)
            self.path = path
            self.recent(path)
            self.header()
            self.status.setText("Proyecto guardado.")
            self.autosave.stop()
            (HOME / "recuperacion.ehmap").unlink(missing_ok=True)
            return True
        except Exception as e:
            self.msg("Guardado", e)
            return False

    def open_project(self):
        path = W.QFileDialog.getOpenFileName(self, "Abrir proyecto", "", "Proyecto Heightmap Studio (*.ehmap)")[0]
        if path:
            self.load_path(path)

    def load_path(self, path, recovered=False):
        if not self.confirm_replace():
            return
        try:
            new = Project.load(path)
        except Exception as e:
            self.msg("Proyecto", e)
            return
        self.p = new
        self.path = None if recovered else Path(path)
        if self.path:
            self.recent(self.path)
        self.reset()
        self.generate_preview()

    def import_images(self, kind):
        if kind == "folder":
            folder = W.QFileDialog.getExistingDirectory(self, "Carpeta de sectores")
            paths = [v for v in Path(folder).iterdir() if v.suffix.lower() in (".png", ".webp")] if folder else []
        elif kind == "files":
            paths = W.QFileDialog.getOpenFileNames(self, "Elegir sectores", "", "Mapas (*.png *.webp)")[0]
        else:
            path = W.QFileDialog.getOpenFileName(self, "Mapamundi completo", "", "Mapas (*.png *.webp)")[0]
            paths = [path] if path else []
        if not paths:
            return
        p = copy.deepcopy(self.p)
        def imported(result):
            self.remember()
            self.p, self.notes = result
            self.forms()
            self.changed()
            self.generate_preview()
        def job(tick, check):
            return p, p.import_files(paths, whole=kind == "world", tick=tick)
        self.runjob(job, imported)

    def selected(self):
        k = key(*self.atlas.selected) if self.atlas.selected else ""
        if k not in self.p.tiles:
            self.msg("Selección", "Selecciona un sector con imagen.")
            return None
        return k

    def transform_tile(self, attr):
        k = self.selected()
        if not k:
            return
        self.remember()
        t = self.p.tiles[k]
        if attr == "rotation":
            t.rotation = (t.rotation + 90) % 360
        else:
            t.mirror = not t.mirror
        self.changed()
        self.generate_preview()

    def move_sector(self):
        k = self.selected()
        if not k:
            return
        r, ok = W.QInputDialog.getInt(self, "Mover o intercambiar", "Fila de destino", coords(k)[0], 1, self.p.rows)
        if not ok:
            return
        c, ok = W.QInputDialog.getInt(self, "Mover o intercambiar", "Columna de destino", coords(k)[1], 1, self.p.cols)
        if not ok:
            return
        target = key(r, c)
        if target == k:
            return
        self.remember()
        old = self.p.tiles.pop(k)
        if target in self.p.tiles:
            self.p.tiles[k] = self.p.tiles[target]
        self.p.tiles[target] = old
        self.atlas.selected = (r, c)
        self.changed()
        self.generate_preview()

    def reference(self):
        s = W.QFileDialog.getOpenFileName(self, "Mapa geográfico de referencia", "", "Mapas (*.png *.webp)")[0]
        if s:
            self.remember()
            self.p.reference = s
            self.changed()
            self.generate_preview()

    def align(self):
        k = self.selected()
        if not k or self.data is None or "reference" not in self.data:
            self.status.setText("Selecciona un sector y añade una referencia.")
            return
        r, c = coords(k)
        q = self.ctx.q
        sl = np.s_[(r - 1) * q:r * q, (c - 1) * q:c * q]
        a = cv2.cvtColor(self.data["original"][sl], cv2.COLOR_RGB2GRAY).astype("f")
        b = cv2.cvtColor(self.data["reference"][sl], cv2.COLOR_RGB2GRAY).astype("f")
        (dx, dy), score = cv2.phaseCorrelate(a, b)
        if score < .15 or max(abs(dx), abs(dy)) > q * .15:
            self.msg("Alineación", "La referencia no proporciona una traslación fiable.")
            return
        if W.QMessageBox.question(self, "Alineación", f"Desplazamiento estimado ({dx / q:.4f}, {dy / q:.4f}) sectores. Respuesta {score:.2f}. ¿Aplicar?") == W.QMessageBox.Yes:
            self.remember()
            self.p.tiles[k].dx -= dx / q
            self.p.tiles[k].dy -= dy / q
            self.changed()
            self.generate_preview()

    def sample(self):
        if self.data is not None:
            self.sample_color = []
            self.mode.setCurrentText("Original")
            self.status.setText("Pulsa el color que quieras añadir a la paleta.")

    def palette_editor(self):
        dlg = W.QDialog(self)
        dlg.setWindowTitle("Paleta geográfica")
        dlg.resize(730, 400)
        box = W.QVBoxLayout(dlg)
        table = W.QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(["Categoría", "R,G,B", "Altura (m)", "Tolerancia", "agua / tierra", "Detalle"])
        box.addWidget(table)
        def row(entry):
            n = table.rowCount()
            table.insertRow(n)
            for i, v in enumerate(entry):
                table.setItem(n, i, W.QTableWidgetItem(",".join(map(str, v)) if i == 1 else str(v)))
        for v in self.p.palette:
            row(v)
        if self.sample_color:
            row(["Muestra", self.sample_color, 100, 12, "tierra", .4])
        box.addWidget(button("Añadir categoría", lambda: row(["Categoría", [180, 180, 150], 200, 12, "tierra", .4])))
        box.addWidget(button("Eliminar seleccionada", lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None))
        def accept():
            try:
                vals = []
                for i in range(table.rowCount()):
                    name, rgb, h, t, k, g = [table.item(i, j).text() for j in range(6)]
                    vals.append([name, [int(s) for s in rgb.split(",")], float(h), float(t), k, float(g)])
                candidate = copy.deepcopy(self.p)
                candidate.palette = vals
                candidate.check()
                self.remember()
                self.p.palette = vals
                self.changed()
                dlg.accept()
                self.generate_preview()
            except Exception as e:
                self.msg("Paleta", e)
        box.addWidget(button("Aplicar paleta", accept, "primary"))
        dlg.exec()

    def palette_file(self, loading):
        fn = W.QFileDialog.getOpenFileName if loading else W.QFileDialog.getSaveFileName
        path = fn(self, "Paleta", "", "Paleta (*.json)")[0]
        if not path:
            return
        try:
            if loading:
                p = copy.deepcopy(self.p)
                p.palette = json.loads(Path(path).read_text("utf-8"))
                p.check()
                self.remember()
                self.p = p
                self.changed()
                self.generate_preview()
            else:
                atomic_json(path, self.p.palette)
        except Exception as e:
            self.msg("Paleta", e)

    def cache_folder(self):
        path = W.QFileDialog.getExistingDirectory(self, "Caché y archivos temporales")
        if path:
            self.setopt("cache_dir", path)
            self.forms()

    def hydrology(self):
        if self.data is None:
            return
        river = self.data["river"]
        h = self.data["height"]
        shore = self.ctx.layers["shore"]
        num, labels, st, _ = cv2.connectedComponentsWithStats(river.astype("B"))
        upstream = np.zeros_like(river)
        for axis in (0, 1):
            a, b = (np.s_[:-1, :], np.s_[1:, :]) if axis == 0 else (np.s_[:, :-1], np.s_[1:, :])
            upstream[a] |= river[a] & river[b] & ((shore[a] - shore[b]) * (h[a] - h[b]) < -.1)
        ambiguous = [i for i in range(1, num) if st[i, cv2.CC_STAT_AREA] < 4]
        self.msg("Diagnóstico de cauces", f"{num - 1} componentes fluviales. {len(ambiguous)} tramos cortos o ambiguos. "
                 f"{self.ctx.layers['unrouted'].sum()} muestras sin salida conectada al mar o a un lago. "
                 f"{upstream.sum()} muestras con posible contrapendiente respecto a la costa. Revisa las máscaras y corrige con Río o Lago.")

    def export_dialog(self):
        if not self.ready or self.ctx is None:
            self.status.setText("Genera y revisa la previsualización antes de exportar.")
            return
        folder = W.QFileDialog.getExistingDirectory(self, "Carpeta principal de exportación")
        if not folder:
            return
        dest = Path(folder)
        if not (dest / ".eh-export.json").exists():
            legacy = dest / "Etherwald_Export"
            dest = legacy if (legacy / ".eh-export.json").is_file() else dest / "Heightmap_Export"
        p = copy.deepcopy(self.p)
        self.ctx.p = p
        self.ctx.mosaic.p = p
        self.p.job = {"destination": str(dest), "status": "en curso"}
        self.backup()
        def done(rep):
            self.p.job.update(status="completo", unions=rep["count"])
            self.backup()
            self.status.setText(f"Exportado · {rep['count']} uniones · diferencia máxima {rep['maximum']} U16.")
            self.msg("Exportación validada", self.status.text() + "\n" + str(dest))
        self.runjob(lambda tick, check: export(self.ctx, dest, tick, check), done)

    def validate_dialog(self):
        from exporter import validate
        path = W.QFileDialog.getOpenFileName(self, "Metadatos de exportación", "", "Metadatos (world_metadata.json)")[0]
        if not path:
            return
        def job(tick, check):
            m = json.loads(Path(path).read_text("utf-8"))
            o = copy.deepcopy(self.p.o)
            o.resolution = m["resolution"]
            o.endian = m["byte_order"]
            o.flip = m["flip_y"]
            return [f"{f}: {v['count']} uniones, {v['incorrect']} incorrectas, máxima {v['maximum']}, media {v['mean']:.4f} U16; {len(v['bad_corners'])} esquinas incorrectas."
                    for f in HEIGHT_FORMATS if f in m["tiles"][0]["files"] for v in [validate(Path(path).parents[1], m["tiles"], o, f, check)]]
        self.runjob(job, lambda lines: self.msg("Validación", "\n".join(lines)))

    def closeEvent(self, event):
        if self.worker:
            self.worker.stop.set()
            self.status.setText("Cancelando. Cierra la ventana al terminar.")
            event.ignore()
            return
        if self.autosave.isActive():
            self.autosave.stop()
            self.backup()
        super().closeEvent(event)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--export-project":
        p = Project.load(sys.argv[2])
        export(make_context(p), sys.argv[3])
        return
    app = W.QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("logo.ico"))))
    smoke = "--smoke-test" in sys.argv
    w = Studio(recovery=not smoke)
    w.show()
    if smoke:
        C.QTimer.singleShot(300, app.quit)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
