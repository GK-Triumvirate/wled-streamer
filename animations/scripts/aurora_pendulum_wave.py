"""Pendulum wave (Aurora)
A row of pendulums, each a little faster than the last, drifting in and out of patterns.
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
        g.dim(170)
        for x in range(g.w):
            y = int(beatsin8(x + 1, 0, g.h, g.ms))
            g.pixel(x, y, g.color(x * 7))
    g.show(c)
