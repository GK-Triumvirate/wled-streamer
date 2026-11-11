"""Incremental drift (Aurora)
Rings of dots orbiting the centre at slightly different speeds.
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
        g.dim(beatsin8(2, 230, 250, g.ms))
        half = min(g.w, g.h) // 2
        m = max(g.cx, g.cy) + 1
        for i in range(2, half + 1):
            col = g.color((i - 2) * (240 // half))
            x = int(beatcos8((m - i) * 2, g.cx - i, g.cx + i, g.ms))
            y = int(beatsin8((m - i) * 2, g.cy - i, g.cy + i, g.ms))
            g.pixel(x, y, col)
    g.show(c)
