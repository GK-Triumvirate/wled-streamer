"""Spiro (Aurora)
Spirograph rings of dots that split and merge as they orbit.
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
    c.theta1 = c.theta2 = c.hueoffset = 0
    c.count, c.grow, c.handled = 5, False, False
    c.rx, c.ry = g.w // 4, g.h // 4


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(254)
        minx, maxx = g.cx - c.rx, g.cx + c.rx + 1
        miny, maxy = g.cy - c.ry, g.cy + c.ry + 1
        off = 256 // c.count
        change = False
        big = g.w > 32
        for i in range(c.count):
            x = int(mapsin8(c.theta1 + i * off, minx, maxx))
            y = int(mapcos8(c.theta1 + i * off, miny, maxy))
            x2 = int(mapsin8(c.theta2 + i * off, x - c.rx, x + c.rx))
            y2 = int(mapcos8(c.theta2 + i * off, y - c.ry, y + c.ry))
            col = g.color(c.hueoffset + i * off)
            if big:
                g.buf[max(0, y2 - 1):y2 + 2, max(0, x2 - 1):x2 + 2] = col
            else:
                g.pixel(x2, y2, col)
            if x2 == g.cx and y2 == g.cy:
                change = True
        c.theta2 = (c.theta2 + 1) % 256
        if g.every(25):
            c.theta1 = (c.theta1 + 1) % 256
        if g.every(100):
            if change and not c.handled:
                c.handled = True
                if c.count >= g.w or c.count == 1:
                    c.grow = not c.grow
                if c.grow:
                    c.count = c.count * 2 if c.count >= 4 else c.count + 1
                else:
                    c.count = c.count // 2 if c.count > 4 else c.count - 1
                c.count = max(1, c.count)
            if not change:
                c.handled = False
        if g.every(33):
            c.hueoffset = (c.hueoffset + 1) % 256
    g.show(c)
