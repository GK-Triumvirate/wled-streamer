"""Drift rose (Aurora)
Orbiting dots that trace a slowly changing rose.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
}


def setup(c):
    c.g = Grid(c, int(detail), colors)


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(beatsin8(2, 170, 250, g.ms))
        W, H = g.w, g.h
        step = max(1, 14 * 32 // W)
        for i in range(W):
            if i < g.cx:
                x = int(beatcos8((i + 1) * 2, i, W - i, g.ms))
                y = int(beatsin8((i + 1) * 2, i, H - i, g.ms))
                col = g.color(i * step)
            else:
                x = int(beatsin8((W - i) * 2, W - i, i + 1, g.ms))
                y = int(beatcos8((H - i) * 2, H - i, i + 1, g.ms))
                col = g.color((W - 1 - i) * step)
            g.pixel(x, y, col)
    g.show(c)
