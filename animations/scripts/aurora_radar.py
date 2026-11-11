"""Radar (Aurora)
A rainbow radar sweep leaving a fading trail.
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
    c.theta = c.hueoffset = 0


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(252 if g.w < 25 else 245)
        cx = min(g.cx, g.cy)
        for off in range(cx):
            hue = 255 - (off * (256 // cx) + c.hueoffset)
            x = int(mapcos8(c.theta, off, g.w - 1 - off))
            y = int(mapsin8(c.theta, off, g.h - 1 - off))
            g.pixel(x, y, g.color(hue))
        if g.every(25):
            c.theta = (c.theta + 2) % 256
            c.hueoffset = (c.hueoffset + 1) % 256
    g.show(c)
