"""Electric mandala (Aurora)
Flowing noise mirrored eight ways into an ever-changing mandala.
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
    c.nx, c.ny, c.nz = (random.random() * 100 for _ in range(3))
    c.field = np.zeros((g.h, g.w), np.float32)
    c.pick = -1
    yy, xx = np.mgrid[0:g.h, 0:g.w].astype(np.float32)
    c.xx, c.yy = xx - g.cx, yy - g.cy


def new_motion(c):
    r = lambda k: (random.randint(0, k) - k / 2) / 65536.0
    c.dx, c.dy, c.dz = r(500), r(500), r(500)
    c.sx, c.sy = (random.randint(0, 10000) + 2000) / 65536.0, (random.randint(0, 10000) + 2000) / 65536.0


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        if c.pick < 0 or g.every(5000):
            c.pick = 0
            new_motion(c)
        c.nx += c.dx
        c.ny += c.dy
        c.nz += c.dz
    n = noise(c.nx + c.xx * c.sx, c.ny + c.yy * c.sy, c.nz)
    n = np.clip((n - 0.5) * 2.4 + 0.5, 0, 1)
    c.field = c.field * (200 / 256) + n * (56 / 256) if c.frame else n
    v = c.field
    col = g.pal[(v * 255).astype(np.int32) & 255] * v[..., None]
    h2, w2 = g.h // 2, g.w // 2
    q = col[:h2, :w2]
    if h2 == w2:                                        # mirror across the diagonal too
        tri = np.tril(np.ones((h2, w2), bool), -1)
        q = np.where(tri[..., None], q.transpose(1, 0, 2), q)
    g.buf[:h2, :w2] = q
    g.buf[:h2, g.w - w2:] = q[:, ::-1]
    g.buf[g.h - h2:, :] = g.buf[:h2, :][::-1]
    g.show(c)
