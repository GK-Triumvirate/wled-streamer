"""Wave (Aurora)
A rolling rainbow sine wave leaving trails.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "direction": dropdown("down", "right", "up", "left"),
    "waves": slider(1, 1, 2, step=1, label="Waves"),
    "trail": slider(0.97, 0.85, 0.997, label="Trail"),
}


def setup(c):
    c.g = Grid(c, int(detail), colors)
    c.theta = c.hue = 0


def frame(c, t):
    g = c.g
    vertical = direction in ("right", "left")
    sign = 1 if direction in ("down", "right") else -1
    n_along = g.h if vertical else g.w
    span = g.w if vertical else g.h
    for _ in range(g.steps(c, speed)):
        g.tick()
        for a in range(n_along):
            n = int(quadwave8(a * 2 + sign * c.theta) / 256 * span)
            col = g.color(a + c.hue)
            if vertical:
                g.pixel(n, a, col)
                if waves == 2:
                    g.pixel(g.w - 1 - n, a, col)
            else:
                g.pixel(a, n, col)
                if waves == 2:
                    g.pixel(a, g.h - 1 - n, col)
        g.dim(256 * trail)
        c.theta = (c.theta + 1) % 256
        c.hue = (c.hue + 1) % 256
    g.show(c)
