"""Helpers for the Aurora patterns.

Aurora (https://github.com/pixelmatix/aurora) is by Jason Coon and others,
MIT licence; these patterns were ported from Marc Merlin's adaptation in
https://github.com/marcmerlin/FastLED_NeoMatrix_SmartMatrix_LEDMatrix_GFX_Demos
(GFX/Aurora). See LICENSE-Aurora-MIT.txt.

The originals draw single pixels on a small 32x32..64x64 panel, many frames a
second, and fade the whole picture a little every frame. To look the same on
any panel and at any streaming frame rate, a pattern draws on a small Grid
(64 pixels across by default), steps its logic at a fixed 60 ticks a second,
and the grid is scaled up to the panel at the end.
"""
import math

import numpy as np
import cv2

import scripting

TICK_HZ = 60.0


# ---------------------------------------------------------------------------
# FastLED-style maths (angles are bytes: 0..255 = one full turn)
# ---------------------------------------------------------------------------
def sin8(theta):
    return 128 + 127 * math.sin(theta / 256 * 2 * math.pi)


def cos8(theta):
    return 128 + 127 * math.cos(theta / 256 * 2 * math.pi)


def quadwave8(theta):
    """Smoothed triangle wave 0..255 (like FastLED's quadwave8)."""
    p = (theta % 256) / 256
    tri = 1 - abs(2 * p - 1)
    tri = tri * tri * (3 - 2 * tri)
    return 255 * tri


def mapsin8(theta, lo=0, hi=255):
    return lo + (hi - lo) * sin8(theta) / 255


def mapcos8(theta, lo=0, hi=255):
    return lo + (hi - lo) * cos8(theta) / 255


def beatsin8(bpm, lo, hi, ms, phase=0):
    """Value swinging between lo and hi, bpm times a minute (ms = clock in ms)."""
    s = math.sin(2 * math.pi * (bpm * ms / 60000.0) + phase)
    return lo + (hi - lo) * (s + 1) / 2


def beatcos8(bpm, lo, hi, ms):
    return beatsin8(bpm, lo, hi, ms, phase=math.pi / 2)


# ---------------------------------------------------------------------------
# Palettes
# ---------------------------------------------------------------------------
PALETTE_NAMES = list(scripting.PALETTES)
_PAL = {}


def palette_table(name):
    """256 colors (r, g, b 0..1) for a palette, like a FastLED CRGBPalette."""
    if name not in _PAL:
        i = np.arange(256, dtype=np.float32) / 256.0
        r, g, b = scripting.palette(name, i)
        _PAL[name] = np.stack([r, g, b], axis=-1).astype(np.float32)
    return _PAL[name]


# ---------------------------------------------------------------------------
# The small drawing grid
# ---------------------------------------------------------------------------
class Grid:
    def __init__(self, c, size=64, colors="rainbow"):
        """size = pixels across the long side (the short side keeps the shape)."""
        aspect = c.w / c.h
        size = min(int(size), max(c.w, c.h))   # never more grid pixels than the panel has
        if aspect >= 1:
            self.w, self.h = int(size), min(c.h, max(8, int(round(size / aspect))))
        else:
            self.w, self.h = min(c.w, max(8, int(round(size * aspect)))), int(size)
        self.cx, self.cy = self.w // 2, self.h // 2
        self.buf = np.zeros((self.h, self.w, 3), np.float32)
        self.pal = palette_table(colors)
        self.ms = 0.0                 # pattern clock (ms), advances 1000/60 per tick
        self.ticks = 0
        self._acc = 0.0

    # ---- clock ------------------------------------------------------------
    def steps(self, c, speed=1.0, max_steps=6):
        """How many 60 Hz ticks to run this frame (speed scales the clock)."""
        self._acc += c.dt * TICK_HZ * speed
        n = int(self._acc)
        self._acc -= n
        return min(n, max_steps) if c.frame else max(n, 1)

    def tick(self):
        self.ticks += 1
        self.ms += 1000.0 / TICK_HZ

    def every(self, period_ms):
        """True once every period_ms of pattern time (like EVERY_N_MILLIS)."""
        step = 1000.0 / TICK_HZ
        return int(self.ms / period_ms) != int((self.ms - step) / period_ms)

    # ---- colour -----------------------------------------------------------
    def color(self, index, bri=255):
        return self.pal[int(index) & 255] * (bri / 255.0)

    # ---- drawing ------------------------------------------------------------
    def dim(self, value):
        """FastLED DimAll / nscale8: keep value/256 of everything."""
        self.buf *= value / 256.0

    def fade_to_black(self, amount):
        self.buf *= (256 - amount) / 256.0

    def pixel(self, x, y, color, add=False):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            if add:
                self.buf[y, x] = np.minimum(self.buf[y, x] + color, 1.0)
            else:
                self.buf[y, x] = color

    def pixels(self, xs, ys, color):
        xs = np.asarray(xs, np.int32)
        ys = np.asarray(ys, np.int32)
        ok = (xs >= 0) & (xs < self.w) & (ys >= 0) & (ys < self.h)
        self.buf[ys[ok], xs[ok]] = color

    def line(self, x0, y0, x1, y1, color):
        cv2.line(self.buf, (int(x0), int(y0)), (int(x1), int(y1)),
                 tuple(float(v) for v in color), 1, lineType=cv2.LINE_8)

    def circle(self, x, y, r, color):
        cv2.circle(self.buf, (int(x), int(y)), int(r), tuple(float(v) for v in color), 1, lineType=cv2.LINE_8)

    def blur(self, amount):
        """FastLED blur2d: amount 0..255 spreads that share to the neighbours."""
        k = amount / 255.0
        keep = 1 - k
        side = k / 2
        kern = np.array([side, keep, side], np.float32)
        self.buf = cv2.sepFilter2D(self.buf, -1, kern, kern, borderType=cv2.BORDER_CONSTANT)

    # ---- output -------------------------------------------------------------
    def show(self, c, smooth=False):
        """Scale the grid up to the canvas."""
        interp = cv2.INTER_LINEAR if smooth else cv2.INTER_NEAREST
        c.img[:] = cv2.resize(np.clip(self.buf, 0, 1), (c.w, c.h), interpolation=interp)


def grid_size_param():
    return scripting.dropdown("64", "32", "96", "128", default="64", label="Detail")


def colors_param(default="rainbow"):
    return scripting.dropdown(*PALETTE_NAMES, default=default, label="Colours")


# ---------------------------------------------------------------------------
# Boids (Aurora's Boid.h, done for all of them at once with numpy)
# ---------------------------------------------------------------------------
def _limit(v, m):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    m = np.asarray(m, np.float32).reshape(-1, 1) if np.ndim(m) else m
    scale = np.where(n > m, m / np.maximum(n, 1e-9), 1.0)
    return v * scale


def _normalize(v):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.where(n > 0, v / np.maximum(n, 1e-9), 0.0)


class Boids:
    def __init__(self, xs, ys, maxspeed=1.5, maxforce=0.05, separation=4.0, neighbors=8.0):
        n = len(xs)
        self.loc = np.stack([np.asarray(xs, np.float32), np.asarray(ys, np.float32)], axis=1)
        self.vel = np.random.uniform(-0.5, 0.5, (n, 2)).astype(np.float32)
        self.acc = np.zeros((n, 2), np.float32)
        self.maxspeed, self.maxforce = maxspeed, maxforce
        self.separation, self.neighbors = separation, neighbors
        self.mass = np.ones(n, np.float32)

    def __len__(self):
        return len(self.loc)

    def apply(self, force):
        self.acc += force

    def update(self):
        self.vel = _limit(self.vel + self.acc, self.maxspeed)
        self.loc += self.vel
        self.acc[:] = 0

    def seek(self, target):
        desired = _normalize(target - self.loc) * self.maxspeed
        return _limit(desired - self.vel, self.maxforce)

    def flock(self, other=None, sep_weight=1.5):
        """Separation, alignment and cohesion against `other` (default: themselves)."""
        other = other or self
        diff = self.loc[:, None, :] - other.loc[None, :, :]          # me - them
        d = np.linalg.norm(diff, axis=-1)
        # separation
        near = (d > 0) & (d < self.separation)
        push = np.where(near[..., None], diff / np.maximum(d, 1e-9)[..., None] ** 2, 0).sum(axis=1)
        cnt = near.sum(axis=1, keepdims=True)
        push = np.where(cnt > 0, push / np.maximum(cnt, 1), 0)
        sep = np.where(np.linalg.norm(push, axis=-1, keepdims=True) > 0,
                       _limit(_normalize(push) * self.maxspeed - self.vel, self.maxforce), 0)
        # alignment + cohesion
        nb = (d > 0) & (d < self.neighbors)
        cnt = nb.sum(axis=1, keepdims=True)
        avg_vel = (nb[..., None] * other.vel[None, :, :]).sum(axis=1) / np.maximum(cnt, 1)
        ali = np.where(cnt > 0, _limit(_normalize(avg_vel) * self.maxspeed - self.vel, self.maxforce), 0)
        avg_loc = (nb[..., None] * other.loc[None, :, :]).sum(axis=1) / np.maximum(cnt, 1)
        coh = np.where(cnt > 0, self.seek(avg_loc), 0)
        self.apply(sep * sep_weight + ali + coh)

    def repel(self, point, radius):
        future = self.loc + self.vel
        d = np.linalg.norm(np.asarray(point, np.float32) - future, axis=-1, keepdims=True)
        away = _normalize(self.loc - np.asarray(point, np.float32)) * (self.maxforce * 7)
        self.apply(np.where(d <= radius, away, 0))

    def wrap(self, w, h):
        x, y = self.loc[:, 0], self.loc[:, 1]
        x[x < 0] = w - 1
        y[y < 0] = h - 1
        x[x >= w] = 0
        y[y >= h] = 0
