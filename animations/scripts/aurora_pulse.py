"""Pulse (Aurora)
Rings of light bursting out from random spots, like raindrops.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "softness": slider(0.15, 0.0, 1.0, label="Blur"),
}


def setup(c):
    c.g = Grid(c, int(detail), colors)
    c.step = -1


def frame(c, t):
    g = c.g
    max_steps = 16 * max(1, g.w // 32)
    for _ in range(g.steps(c, speed)):
        g.tick()
        if not g.every(30):
            continue
        g.dim(240)
        if c.step == -1:
            c.x, c.y, c.hue, c.step = random.randrange(g.w), random.randrange(g.h), random.randrange(256), 0
        if c.step == 0:
            g.circle(c.x, c.y, 0, g.color(c.hue))
            c.step = 1
        elif c.step < max_steps:
            bri = min(255, (0.88 ** (c.step * 16 / max_steps - 2)) * 255)
            g.circle(c.x, c.y, c.step, g.color(c.hue, bri))
            if g.w > 32:
                g.circle(c.x, c.y, c.step - 1, g.color(c.hue, bri * 0.6))
            if c.step > 3:
                g.circle(c.x, c.y, c.step - 3, g.color(c.hue, bri))
            c.step += 1
        else:
            c.step = -1
        if softness > 0:
            g.blur(softness * 120)
    g.show(c, smooth=True)
