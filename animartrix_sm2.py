"""SM 2 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "SM2"). Free for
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
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.0033
    T.ratio[4] = 0.0036
    T.ratio[5] = 0.0039
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D * (M.directional[0])
    A.angle = TH + M.radial[0]
    A.z = 5
    A.scale_x = 0.09
    A.scale_y = 0.09
    A.offset_z = 5 * M.linear[0]
    A.offset_x = 0
    A.offset_y = 0
    show1 = render(A)
    A.dist = D* M.directional[1]
    A.angle = TH + M.radial[1]
    A.z = 50
    A.scale_x = 0.07
    A.scale_y = 0.07
    A.offset_z = 5 * M.linear[1]
    A.offset_x = 0
    A.offset_y = 0
    show2 = render(A)
    A.dist = D* M.directional[2]
    A.angle = TH + M.radial[2]
    A.z = 500
    A.scale_x = 0.05
    A.scale_y = 0.05
    A.offset_z = 5 * M.linear[2]
    A.offset_x = 0
    A.offset_y = 0
    show3 = render(A)
    R = show1
    G = show2
    B = show3
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
