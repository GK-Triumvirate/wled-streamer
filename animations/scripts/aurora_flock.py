"""Flock (Aurora)
A flock of birds swooping together while a predator chases them.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "birds": slider(21, 5, 60, step=1),
    "predator": checkbox(True),
}


def setup(c):
    g = c.g = Grid(c, int(detail), colors)
    n = int(birds)
    c.b = Boids([g.cx] * n, [g.cy] * n, maxspeed=0.380, maxforce=0.015)
    c.p = Boids([g.cx / 2], [g.cy / 2], maxspeed=0.385, maxforce=0.020, separation=0.0, neighbors=16.0)
    c.hue = 0


def frame(c, t):
    g = c.g
    b, p = c.b, c.p
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(230)
        if predator:
            b.repel(p.loc[0], 10)
        b.flock()
        b.update()
        if random.randint(0, 255) > 250:                 # a gust of wind
            b.acc[0] += np.random.uniform(-0.5, 0.5, 2) * 0.015
        b.wrap(g.w, g.h)
        g.pixels(b.loc[:, 0], b.loc[:, 1], g.color(c.hue))
        if predator:
            p.flock(b)
            p.update()
            p.wrap(g.w, g.h)
            g.pixel(p.loc[0, 0], p.loc[0, 1], g.color(c.hue + 128))
        if g.every(200):
            c.hue = (c.hue + 1) % 256
    g.show(c)
