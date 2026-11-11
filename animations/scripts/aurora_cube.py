"""Cube (Aurora)
A glowing wireframe cube tumbling in 3D, hidden edges shown faintly.
Ported from Aurora by Jason Coon (MIT), via Marc Merlin's demos.
"""
from aurora_lib import *

params = {
    "speed": slider(1.0, 0.2, 3.0),
    "colors": colors_param('rainbow'),
    "detail": grid_size_param(),
    "glow": slider(0.8, 0.0, 1.0, label="Blur"),
}

VERTS = np.array([(-1, 1, 1), (1, 1, 1), (1, -1, 1), (-1, -1, 1),
                  (-1, 1, -1), (1, 1, -1), (1, -1, -1), (-1, -1, -1)], np.float32)
FACES = [(1, 0, 3, 2), (0, 4, 7, 3), (4, 0, 1, 5), (4, 5, 6, 7), (1, 2, 6, 5), (2, 3, 7, 6)]
EDGES = sorted({tuple(sorted((f[i], f[i - 1]))) for f in FACES for i in range(4)})


def setup(c):
    g = c.g = Grid(c, int(detail), colors)
    c.size = min(g.w - 4, g.h - 4)
    c.ax, c.ay, c.hue, c.step = 20.0, 10.0, 0, 0


def frame(c, t):
    g = c.g
    focal = 30.0 * g.w / 32 if g.w <= 32 else 30.0
    for _ in range(g.steps(c, speed)):
        g.tick()
        if g.w > 32 and glow > 0:
            g.blur(200 * glow)
            g.dim(232)
        else:
            g.fade_to_black(40)
        zcam = beatsin8(2, min(g.w * 2.5, 120.0), 160, g.ms) * max(1.0, g.w / 64.0)
        c.ax = (c.ax + beatsin8(3, 1, 5, g.ms) / 100.0) % (2 * math.pi)
        c.ay = (c.ay + beatcos8(5, 1, 5, g.ms) / 100.0) % (2 * math.pi)
        cx, sx, cy, sy = math.cos(c.ax), math.sin(c.ax), math.cos(c.ay), math.sin(c.ay)
        m = np.array([[cy, 0, -sy], [sx * sy, cx, sx * cy], [cx * sy, -sx, cx * cy]], np.float32)
        v = (VERTS * c.size) @ m.T
        z = v[:, 2] + zcam
        scr = np.stack([np.floor(g.cx + focal * v[:, 0] / z), np.floor(g.cy - focal * v[:, 1] / z)], axis=1)
        visible = set()
        for f in FACES:
            pa, pb, pc = scr[f[0]], scr[f[1]], scr[f[2]]
            if (pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0]) >= 0:
                visible.update(tuple(sorted((f[i], f[i - 1]))) for i in range(4))
        for e in EDGES:
            if e not in visible:
                g.line(*scr[e[0]], *scr[e[1]], g.color(c.hue, 64))
        for e in EDGES:
            if e in visible:
                g.line(*scr[e[0]], *scr[e[1]], g.color(c.hue))
        c.step += 1
        if c.step == 8:
            c.step, c.hue = 0, (c.hue + 1) % 256
    g.show(c, smooth=True)
