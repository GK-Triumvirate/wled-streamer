"""Swirl (Aurora)
Six glowing points swinging in mirrored arcs, smeared into soft swirls.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "smoothness": slider(140, 60, 230, step=1, label="Blur"),
}


def setup(c):
    c.g = Grid(c, int(detail), colors)


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.blur(smoothness if g.w >= 25 else beatsin8(2, 10, 128, g.ms))
        b = 2
        i = int(beatsin8(27, b, g.h - b, g.ms))
        j = int(beatsin8(41, b, g.w - b, g.ms))
        ni, nj = g.w - 1 - i, g.w - 1 - j
        ms = int(g.ms)
        for (x, y), div in (((i, j), 11), ((j, i), 13), ((ni, nj), 17), ((nj, ni), 29), ((i, nj), 37), ((ni, j), 41)):
            g.pixel(x, y, g.color(ms // div), add=True)
    g.show(c, smooth=True)
