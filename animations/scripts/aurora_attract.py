"""Attract (Aurora)
A ring of particles held in orbit by gravity around the centre.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "gravity": slider(0.5, 0.1, 1.5, label="Gravity"),
}


def setup(c):
    g = c.g = Grid(c, int(detail), colors)
    n = max(4, g.h // 3)
    c.b = Boids([g.cx - 1] * n, [g.h - 1 - i for i in range(n)])
    direction = random.choice((-1, 1))
    c.b.vel[:, 0] = np.random.randint(20, 80, n) / 100.0 * direction
    c.b.vel[:, 1] = 0
    c.cols = [g.color(i * (240 // n)) for i in range(n)]


def frame(c, t):
    g = c.g
    b = c.b
    for _ in range(g.steps(c, speed)):
        g.tick()
        g.dim(beatsin8(2, 170, 250, g.ms))
        force = np.array([g.cx, g.cy], np.float32) - b.loc
        d = np.clip(np.linalg.norm(force, axis=1, keepdims=True), 5.0, 32.0 * g.w / 32)
        force = force / np.maximum(np.linalg.norm(force, axis=1, keepdims=True), 1e-9)
        b.apply(force * (gravity * 10 * b.mass[:, None]) / (d * d))
        b.update()
        for (x, y), col in zip(b.loc, c.cols):
            g.pixel(x, y, col)
    g.show(c)
