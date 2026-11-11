"""SM 8 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "SM8"). Free for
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
    T.master_speed = 0.005
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.0053
    T.ratio[4] = 0.0056
    T.ratio[5] = 0.01
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = 2
    A.z = 5
    A.scale_x = 0.15
    A.scale_y = 0.15
    A.offset_z = 0
    A.offset_y = 50 * M.linear[0]
    A.offset_x = 0
    A.low_limit = 0
    show1 = render(A)
    A.dist = D
    A.angle = 2
    A.z = 150
    A.offset_x = -50 * M.linear[0]
    show2 = render(A)
    A.dist = D
    A.angle = 1
    A.z = 550
    A.scale_x = 0.15
    A.scale_y = 0.15
    A.offset_x = 0
    A.offset_y = -50 * M.linear[1]
    show4 = render(A)
    A.dist = D
    A.angle = 1
    A.z = 1250
    A.scale_x = 0.15
    A.scale_y = 0.15
    A.offset_x = 0
    A.offset_y = 50 * M.linear[1]
    show5 = render(A)
    show3 = add(show1, show2)
    show6 = screen(show4, show5)
    R = show3
    G = 0
    B = show6
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
