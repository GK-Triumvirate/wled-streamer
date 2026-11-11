"""Spiral (Aurora)
A bouncing line whose light is pulled round into three whirlpools.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
}


class Bouncer:
    """Counts up and down between lo and hi, one step every `takt` ms."""
    def __init__(self, takt, hi):
        self.takt, self.hi, self.count, self.delta, self.last = takt, hi, 0, 1, 0.0

    def update(self, ms):
        while ms - self.last >= self.takt:
            self.last += self.takt
            self.count += self.delta
            if self.count >= self.hi or self.count <= 0:
                self.delta = -self.delta


def stream(buf, x, y, r, keep):
    """Aurora's SpiralStream: drag the light one pixel round each ring."""
    h, w = buf.shape[:2]
    k = keep / 256.0
    for d in range(r, -1, -1):
        top, bot, left, right = y - d, y + d, x - d, x + d
        if 0 <= top < h:                                   # top row: pull from the right
            a, b = max(left, 0), min(right, w - 2)
            if a <= b:
                buf[top, a:b + 1] = np.minimum(buf[top, a:b + 1] + buf[top, a + 1:b + 2], 1) * k
        if 0 <= right < w:                                 # right column: pull from below
            a, b = max(top, 0), min(bot, h - 2)
            if a <= b:
                buf[a:b + 1, right] = np.minimum(buf[a:b + 1, right] + buf[a + 1:b + 2, right], 1) * k
        if 0 <= bot < h:                                   # bottom row: pull from the left
            a, b = max(left, 1), min(right, w - 1)
            if a <= b:
                buf[bot, a:b + 1] = np.minimum(buf[bot, a:b + 1] + buf[bot, a - 1:b], 1) * k
        if 0 <= left < w:                                  # left column: pull from above
            a, b = max(top, 1), min(bot, h - 1)
            if a <= b:
                buf[a:b + 1, left] = np.minimum(buf[a:b + 1, left] + buf[a - 1:b, left], 1) * k


def setup(c):
    g = c.g = Grid(c, int(detail), colors)
    c.timers = [Bouncer(42, g.w - 1), Bouncer(55, g.h - 1), Bouncer(3, 255), Bouncer(71, g.w - 1), Bouncer(89, g.h - 1)]
    sx, sy, sr = g.w / 32.0, g.h / 32.0, min(g.w, g.h) / 32.0     # designed on 32x32
    c.streams = [(int(15 * sx), int(15 * sy), int(16 * sr)), (int(16 * sx), int(6 * sy), int(6 * sr)),
                 (int(10 * sx), int(24 * sy), int(10 * sr))]


def frame(c, t):
    g = c.g
    for _ in range(g.steps(c, speed)):
        g.tick()
        for b in c.timers:
            b.update(g.ms)
        x1, y1, col, x2, y2 = c.timers[3].count, c.timers[4].count, c.timers[2].count, c.timers[0].count, c.timers[1].count
        g.line(x1, y1, x2, y2, g.color(col))
        for x, y, r in c.streams:
            stream(g.buf, x, y, r, 128)
        g.dim(224)
    g.show(c)
