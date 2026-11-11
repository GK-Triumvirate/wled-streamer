"""Polar waves (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Polar_Waves"). Free for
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
    T.master_speed = 0.5
    T.ratio[0] = 0.0025
    T.ratio[1] = 0.0027
    T.ratio[2] = 0.0031
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = (D)
    A.angle = TH - A.dist * 0.1 + M.radial[0]
    A.z = (A.dist * 1.5)-10 * M.linear[0]
    A.scale_x = 0.15
    A.scale_y = 0.15
    A.offset_x = M.linear[0]
    show1 = render(A)
    A.angle = TH - A.dist * 0.1 + M.radial[1]
    A.z = (A.dist * 1.5)-10 * M.linear[1]
    A.offset_x = M.linear[1]
    show2 = render(A)
    A.angle = TH - A.dist * 0.1 + M.radial[2]
    A.z = (A.dist * 1.5)-10 * M.linear[2]
    A.offset_x = M.linear[2]
    show3 = render(A)
    radius = RFR
    radial = (radius-D)/D
    R = radial * show1
    G = radial * show2
    B = radial * show3
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
