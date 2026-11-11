"""Bounce (Aurora)
A row of balls bouncing forever, each with its own rhythm.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
}


def setup(c):
    g = c.g = Grid(c, int(detail), colors)
    n = g.w
    c.x = np.arange(n, dtype=np.float32)
    c.y = np.full(n, g.h / 8, np.float32)
    c.vy = np.arange(n, dtype=np.float32) * -0.01 * (32.0 / g.w) * (g.h / 32.0)
    c.cols = np.stack([g.color(i * 256 // n) for i in range(n)])
    c.grav = 0.0125 * g.h / 32.0


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(170)
        old = c.y.copy()
        c.vy = np.clip(c.vy + c.grav, -10, 10)
        c.y += c.vy
        for i in range(len(c.x)):
            a, b = sorted((old[i], c.y[i]))
            y0, y1 = max(0, int(a)), min(g.h - 1, int(b))
            g.buf[y0:y1 + 1, int(c.x[i])] = c.cols[i]
        hit = c.y >= g.h - 1
        c.y[hit] = g.h - 1
        c.vy[hit] *= -1
    g.show(c)
