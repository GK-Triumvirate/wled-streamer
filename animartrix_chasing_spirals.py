"""Chasing spirals (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Chasing_Spirals"). Free for
non-commercial use (CC BY-NC); ported to WLED Streamer.
"""
from animartrix_lib import *

params = {
    "speed": slider(1.0, 0.1, 3.0),
    "detail": detail_param(),
    "quality": quality_param(),
}


def setup(c):
    c.f = Field(c, detail, quality)


def frame(c, t):
    f = c.f
    ms = f.clock(c, speed)
    T = timings()
    M = oscillators(T, ms)
    T.master_speed = 0.01
    T.ratio[0] = 0.1
    T.ratio[1] = 0.13
    T.ratio[2] = 0.16
    T.offset[1] = 10
    T.offset[2] = 20
    T.offset[3] = 30
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.angle = 3 * TH + M.radial[0] - D/3
    A.dist = D
    A.scale_z = 0.1
    A.scale_y = 0.1
    A.scale_x = 0.1
    A.offset_x = M.linear[0]
    A.offset_y = 0
    A.offset_z = 0
    A.z = 0
    show1 = render(A)
    A.angle = 3 * TH + M.radial[1] - D/3
    A.dist = D
    A.offset_x = M.linear[1]
    show2 = render(A)
    A.angle = 3 * TH + M.radial[2] - D/3
    A.dist = D
    A.offset_x = M.linear[2]
    show3 = render(A)
    radius = RFR
    radial_filter = (radius - D) / radius
    R = 3*show1 * radial_filter
    G = show2 * radial_filter / 2
    B = show3 * radial_filter / 4
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
