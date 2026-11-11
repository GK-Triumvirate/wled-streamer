"""Munch (Aurora)
The classic XOR 'munching squares' pattern, growing and shrinking.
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
    yy, xx = np.mgrid[0:g.h, 0:g.w]
    c.xor = (xx ^ yy).astype(np.int32)
    c.count, c.dir, c.flip, c.gen = 0, 1, 0, 0


def frame(c, t):
    g = c.g
    size = 1 << (max(g.w, g.h) - 1).bit_length()          # next power of two
    for _ in range(g.steps(c, speed)):
        g.tick()
        if not g.every(60):
            continue
        on = (c.xor ^ c.flip) < c.count
        cols = g.pal[((c.xor << 3) * 32 // size + c.gen) & 255]
        g.buf[:] = np.where(on[..., None], cols, 0)
        c.count += c.dir
        if c.count <= 0 or c.count >= size:
            c.dir = -c.dir
        if c.count <= 0:
            c.flip = size - 1 if c.flip == 0 else 0
        c.gen = (c.gen + 1) % 256
    g.show(c)
