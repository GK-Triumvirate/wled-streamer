"""AnimARTrix engine, ported to numpy for WLED Streamer.

AnimARTrix is by Stefan Petrick (https://github.com/StefanPetrick/animartrix),
with the extended animation set from netmindz's C++ port
(https://github.com/netmindz/animartrix). Licensed under Creative Commons
Attribution-NonCommercial (CC BY-NC 3.0 / BY-NC-SA 4.0): free for
non-commercial use. See LICENSE-AnimARTrix.txt.

The original loops over every pixel, filling in a `render_parameters` struct
and sampling 3D Perlin noise in polar coordinates. Here every field of that
struct is a whole-panel numpy array instead, so one statement does all pixels.

Panels of any shape: distances are measured in "logical pixels", sized so the
panel's shorter side is `detail` logical pixels (32 = how the animations were
designed, on a 32x32 panel). A 60x26 strip and a 128x128 panel therefore both
show the patterns at their intended scale; larger `detail` = finer patterns.
"""
import math
from types import SimpleNamespace

import numpy as np
import cv2

import scripting

np.seterr(divide="ignore", invalid="ignore")      # the formulas divide by distances etc.; sanity() cleans up

NUM_OSC = 10
PI = math.pi

# Ken Perlin's permutation table, exactly as in ANIMartRIX.h
_PN = np.array([
    151, 160, 137, 91, 90, 15, 131, 13, 201, 95, 96, 53, 194, 233, 7, 225, 140, 36, 103, 30, 69, 142, 8, 99, 37,
    240, 21, 10, 23, 190, 6, 148, 247, 120, 234, 75, 0, 26, 197, 62, 94, 252, 219, 203, 117, 35, 11, 32, 57, 177,
    33, 88, 237, 149, 56, 87, 174, 20, 125, 136, 171, 168, 68, 175, 74, 165, 71, 134, 139, 48, 27, 166, 77, 146,
    158, 231, 83, 111, 229, 122, 60, 211, 133, 230, 220, 105, 92, 41, 55, 46, 245, 40, 244, 102, 143, 54, 65, 25,
    63, 161, 1, 216, 80, 73, 209, 76, 132, 187, 208, 89, 18, 169, 200, 196, 135, 130, 116, 188, 159, 86, 164,
    100, 109, 198, 173, 186, 3, 64, 52, 217, 226, 250, 124, 123, 5, 202, 38, 147, 118, 126, 255, 82, 85, 212,
    207, 206, 59, 227, 47, 16, 58, 17, 182, 189, 28, 42, 223, 183, 170, 213, 119, 248, 152, 2, 44, 154, 163, 70,
    221, 153, 101, 155, 167, 43, 172, 9, 129, 22, 39, 253, 19, 98, 108, 110, 79, 113, 224, 232, 178, 185, 112,
    104, 218, 246, 97, 228, 251, 34, 242, 193, 238, 210, 144, 12, 191, 179, 162, 241, 81, 51, 145, 235, 249, 14,
    239, 107, 49, 192, 214, 31, 181, 199, 106, 157, 184, 84, 204, 176, 115, 121, 50, 45, 127, 4, 150, 254, 138,
    236, 205, 93, 222, 114, 67, 29, 24, 72, 243, 141, 128, 195, 78, 66, 215, 61, 156, 180], np.int32)


def _P(i):
    return _PN[i & 255]


def _grad(h, x, y, z):
    h = h & 15
    u = np.where(h < 8, x, y)
    v = np.where(h < 4, y, np.where((h == 12) | (h == 14), x, z))
    return np.where(h & 1, -u, u) + np.where(h & 2, -v, v)


def pnoise(x, y, z):
    """Ken Perlin's improved noise (about -1..1), vectorised. Same table and
    gradients as AnimARTrix, so the patterns match the originals."""
    x = np.asarray(x, np.float64)
    y = np.asarray(y, np.float64)
    z = np.asarray(z, np.float64)
    fx, fy, fz = np.floor(x), np.floor(y), np.floor(z)
    X, Y, Z = fx.astype(np.int64) & 255, fy.astype(np.int64) & 255, fz.astype(np.int64) & 255
    x, y, z = (x - fx).astype(np.float32), (y - fy).astype(np.float32), (z - fz).astype(np.float32)
    u = x * x * x * (x * (x * 6 - 15) + 10)
    v = y * y * y * (y * (y * 6 - 15) + 10)
    w = z * z * z * (z * (z * 6 - 15) + 10)
    A = _P(X) + Y
    AA, AB = _P(A) + Z, _P(A + 1) + Z
    B = _P(X + 1) + Y
    BA, BB = _P(B) + Z, _P(B + 1) + Z
    lerp = lambda t, a, b: a + t * (b - a)
    return lerp(w,
                lerp(v, lerp(u, _grad(_P(AA), x, y, z), _grad(_P(BA), x - 1, y, z)),
                     lerp(u, _grad(_P(AB), x, y - 1, z), _grad(_P(BB), x - 1, y - 1, z))),
                lerp(v, lerp(u, _grad(_P(AA + 1), x, y, z - 1), _grad(_P(BA + 1), x - 1, y, z - 1)),
                     lerp(u, _grad(_P(AB + 1), x, y - 1, z - 1), _grad(_P(BB + 1), x - 1, y - 1, z - 1))))


# ---------------------------------------------------------------------------
# Oscillators ("timings" in, "move" out)
# ---------------------------------------------------------------------------
def timings():
    return SimpleNamespace(master_speed=0.01, offset=[0.0] * NUM_OSC, ratio=[0.0] * NUM_OSC)


def oscillators(T, ms):
    runtime = ms * T.master_speed
    lin = [(runtime + T.offset[i]) * T.ratio[i] for i in range(NUM_OSC)]
    rad = [math.fmod(v, 2 * PI) for v in lin]
    return SimpleNamespace(
        linear=lin,
        radial=rad,
        directional=[math.sin(v) for v in rad],
        noise_angle=[PI * (1 + float(pnoise(v, 0.0, 0.0))) for v in lin],
    )


def default_oscillators(T, ms):
    T.ratio = [float(i + 1) for i in range(NUM_OSC)]
    T.offset = [float(i * 100) for i in range(NUM_OSC)]
    return oscillators(T, ms)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def new_animation():
    """render_parameters with AnimARTrix's defaults."""
    return SimpleNamespace(center_x=(999 // 2) - 0.5, center_y=(999 // 2) - 0.5, dist=0.0, angle=0.0,
                           scale_x=0.1, scale_y=0.1, scale_z=0.1, offset_x=0.0, offset_y=0.0, offset_z=0.0,
                           z=0.0, low_limit=0.0, high_limit=1.0)


def render(A):
    """render_value(): polar -> cartesian, sample the noise, stretch to 0..255."""
    newx = (A.offset_x + A.center_x - np.cos(A.angle) * A.dist) * A.scale_x
    newy = (A.offset_y + A.center_y - np.sin(A.angle) * A.dist) * A.scale_y
    newz = (A.offset_z + A.z) * A.scale_z
    n = pnoise(newx, newy, newz)
    lo, hi = A.low_limit, A.high_limit
    n = np.clip(n, lo, hi)
    return np.clip((n - lo) * 255.0 / (hi - lo), 0, 255).astype(np.float32)


# blend modes, as in ANIMartRIX.h (0..255 values)
def subtract(a, b):
    return a - b


def multiply(a, b):
    return a * b / 255.0


def colorburn(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return (1 - ((1 - a / 255.0) / (b / 255.0))) * 255.0


def add(a, b):
    return a + b


def screen(a, b):
    return (1 - (1 - a / 255.0) * (1 - b / 255.0)) * 255.0


def colordodge(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return (a / (255.0 - b)) * 255.0


def sanity(r, g, b):
    """rgb_sanity_check: keep every channel inside 0..255 (NaN -> 0)."""
    return tuple(np.nan_to_num(np.clip(v, 0, 255), nan=0.0, posinf=255.0, neginf=0.0) for v in (r, g, b))


def chsv(hue):
    """FastLED CHSV(hue, 255, 255) -> (r, g, b) 0..255, hue as a byte (wraps)."""
    h = np.mod(np.asarray(hue, np.float32), 256.0) / 256.0
    r, g, b = scripting.hsv(h, 1.0, 1.0)
    return r * 255.0, g * 255.0, b * 255.0


# ---------------------------------------------------------------------------
# The panel geometry + output
# ---------------------------------------------------------------------------
def detail_param():
    return scripting.dropdown("32 (original)", "16 (big shapes)", "24", "48", "64", "96 (fine)",
                              default="32 (original)", label="Detail")


def quality_param():
    return scripting.dropdown("auto", "full", "fast", default="auto", label="Quality")


class Field:
    """Logical-pixel coordinates for a panel, plus the clock and the output."""

    def __init__(self, c, detail="32", quality="auto"):
        L = float(str(detail).split()[0])
        w, h = c.w, c.h
        if quality == "fast" or (quality == "auto" and w * h > 96 * 96):
            k = max(1.0, math.sqrt(w * h / (64 * 64 if quality == "fast" else 96 * 96)))
            w, h = max(8, int(round(w / k))), max(8, int(round(h / k)))
        self.w, self.h = w, h
        unit = L / min(w, h)                       # logical pixels per render pixel
        iy, ix = np.mgrid[0:h, 0:w].astype(np.float32)
        self.X = (ix + 0.5) * unit - 0.5
        self.Y = (iy + 0.5) * unit - 0.5
        self.NX, self.NY = w * unit, h * unit
        cx, cy = self.NX / 2 - 0.5, self.NY / 2 - 0.5
        self.D = np.maximum(np.hypot(self.X - cx, self.Y - cy), 1e-3).astype(np.float32)
        self.TH = np.arctan2(self.Y - cy, self.X - cx).astype(np.float32)
        self.RFR = 11.0 if L <= 16 else 23.0 * L / 32.0
        self.A = new_animation()
        self.ms = 0.0
        self.keep = {}

    def clock(self, c, speed=1.0):
        self.ms += c.dt * 1000.0 * speed
        return self.ms

    def show(self, c, r, g, b):
        r, g, b = (np.broadcast_to(np.asarray(v, np.float32), (self.h, self.w)) for v in (r, g, b))
        img = np.stack([r, g, b], axis=-1) / 255.0
        if (self.w, self.h) != (c.w, c.h):
            img = cv2.resize(img, (c.w, c.h), interpolation=cv2.INTER_LINEAR)
        c.img[:] = np.clip(img, 0, 1)

    def mirror4(self, r, g, b):
        """Copy the top-left quarter to the other three, mirrored (Big Caleido)."""
        out = []
        for v in (r, g, b):
            v = np.array(np.broadcast_to(np.asarray(v, np.float32), (self.h, self.w)))
            h, w = v.shape
            hw, hh = (w + 1) // 2, (h + 1) // 2
            q = v[:hh, :hw].copy()
            v[:hh, w - hw:] = q[:, ::-1]
            v[h - hh:, :] = v[:hh, :][::-1].copy()
            out.append(v)
        return tuple(out)
