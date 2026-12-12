"""Proyección ortográfica explícita de un hemisferio conocido."""
import cv2
import numpy as np


def equirectangular(ctx, data, width=2048):
    o = ctx.p.o
    if o.projection != "Ortográfica" or o.mode != "Planetario":
        raise ValueError("Selecciona el modo planetario y define la proyección ortográfica.")
    lat = np.radians(90 - (np.arange(width // 2) + .5) * 360 / width)[:, None]
    lon = np.radians((np.arange(width) + .5) * 360 / width - 180 - o.longitude)[None, :]
    lat0 = np.radians(o.latitude)
    visible = np.sin(lat0) * np.sin(lat) + np.cos(lat0) * np.cos(lat) * np.cos(lon) >= 0
    cx, cy, r = ctx.circle
    h, w = data["height"].shape
    radius = r * min(w, h)
    x = cx * w - .5 + radius * np.cos(lat) * np.sin(lon)
    y = cy * h - .5 - radius * (np.cos(lat0) * np.sin(lat) - np.sin(lat0) * np.cos(lat) * np.cos(lon))
    def sample(a, method):
        return cv2.remap(a, x.astype("f"), y.astype("f"), method, borderMode=cv2.BORDER_CONSTANT)
    valid = visible & (sample(data["valid"].astype("B"), cv2.INTER_NEAREST) > 0)
    return np.where(valid, sample(data["height"], cv2.INTER_LINEAR), o.minimum), valid
