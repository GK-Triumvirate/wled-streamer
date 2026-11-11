"""Module experiment 9 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Module_Experiment9"). Free for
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
    T.master_speed = 0.03
    w = 0.3
    T.ratio[0] = 0.1
    T.ratio[1] = 0.011
    T.ratio[2] = 0.013
    T.ratio[3] = 0.33*w
    T.ratio[4] = 0.36*w
    T.ratio[5] = 0.38*w
    T.ratio[6] = 0.0003
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = TH + M.radial[1]
    A.z = 5
    A.scale_x = 0.001
    A.scale_y = 0.1
    A.scale_z = 0.1
    A.offset_y = -10*M.linear[0]
    A.offset_x = 20
    A.offset_z = 10
    A.low_limit = 0
    show1 = render(A)
    R = 10*show1
    G = 0
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
