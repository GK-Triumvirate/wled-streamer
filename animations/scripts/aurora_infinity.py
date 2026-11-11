"""Infinity (Aurora)
A bright dot tracing a figure of eight, its colour slowly changing.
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
    c.hue = 0


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(250)
        x = int(beatsin8(15, 1, g.w - 2, g.ms))
        y = g.h - 1 - int(beatsin8(30, g.h // 4, g.h * 3 // 4 - 1, g.ms))
        c.hue = (c.hue + 1) % 256
        col = g.color(c.hue)
        for dx, dy in ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1)):
            g.pixel(x + dx, y + dy, col)
    g.show(c)
