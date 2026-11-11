"""Spin (Aurora)
A mirrored arc that spins faster and faster, then slows down again.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "trail": slider(0.75, 0.5, 0.95, label="Trail"),
}


def setup(c):
    g = c.g = Grid(c, int(detail), colors)
    c.deg, c.spd, c.vel = 0.0, 4.0, 0.6
    c.r = min(g.cx, g.cy) - 1


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(int(256 * trail))
        col = g.color(c.spd * 8)
        a = np.radians(np.arange(c.deg, c.deg + c.spd + 1, 1.0))
        xs = (g.cx + c.r * np.cos(a)).astype(np.int32)
        ys = (g.cy - c.r * np.sin(a)).astype(np.int32)
        g.pixels(xs, ys, col)
        g.pixels(ys - g.cy + g.cx, xs - g.cx + g.cy, col)        # mirrored across the diagonal
        if g.w > 32:                                              # a little thicker on big grids
            xs2 = (g.cx + (c.r - 1) * np.cos(a)).astype(np.int32)
            ys2 = (g.cy - (c.r - 1) * np.sin(a)).astype(np.int32)
            g.pixels(xs2, ys2, col)
            g.pixels(ys2 - g.cy + g.cx, xs2 - g.cx + g.cy, col)
        c.deg += c.spd
        if c.deg >= 360:
            c.deg = 0
            c.spd += c.vel
            if c.spd <= 1:
                c.spd, c.vel = 1, -c.vel
            elif c.spd > 30:
                c.spd, c.vel = 30 - c.vel, -c.vel
    g.show(c)
