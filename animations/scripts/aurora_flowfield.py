"""Flow field (Aurora)
Particles carried along by an invisible, slowly changing wind.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "particles": slider(48, 10, 150, step=1),
}


def setup(c):
    g = c.g = Grid(c, int(detail), colors)
    n = int(particles)
    c.b = Boids(np.random.randint(0, g.w, n), np.random.randint(0, g.h, n))
    c.nx, c.ny, c.nz = (random.random() * 50 for _ in range(3))
    c.hue = 0


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        if not g.every(50):                    # the original runs at 20 steps a second
            continue
        g.dim(240)
        b = c.b
        s = 26 / 256.0
        n = noise(c.nx + b.loc[:, 0] * s, c.ny + b.loc[:, 1] * s, c.nz)
        angle = np.clip((n - 0.5) * 2.2 + 0.5, 0, 1) * 255
        b.vel[:, 0] = (128 + 127 * np.sin(angle / 256 * 2 * np.pi)) / 128 - 1
        b.vel[:, 1] = -((128 + 127 * np.cos(angle / 256 * 2 * np.pi)) / 128 - 1)
        b.loc += b.vel
        cols = g.pal[(angle.astype(np.int32) + c.hue) & 255]
        xs, ys = b.loc[:, 0].astype(np.int32), b.loc[:, 1].astype(np.int32)
        ok = (xs >= 0) & (xs < g.w) & (ys >= 0) & (ys < g.h)
        g.buf[ys[ok], xs[ok]] = cols[ok]
        out = ~ok
        b.loc[out, 0] = np.random.randint(0, g.w, out.sum())
        b.loc[out, 1] = 0
        if g.every(200):
            c.hue = (c.hue + 1) % 256
        c.nx += 1 / 256.0
        c.ny += 1 / 256.0
        c.nz += 1 / 256.0
    g.show(c)
