"""SM 3 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "SM3"). Free for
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
    T.master_speed = 0.02
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.0033
    T.ratio[4] = 0.0036
    T.ratio[5] = 0.0039
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = TH
    A.z = 5
    A.scale_x = 0.09
    A.scale_y = 0.09
    A.offset_z = 0
    A.offset_x = 0
    A.offset_y = -20 * M.linear[0]
    A.low_limit = -1
    A.high_limit = 1
    show1 = render(A)
    A.dist = D
    A.angle = TH
    A.z = 500
    A.scale_x = 0.09
    A.scale_y = 0.09
    A.offset_z = 0
    A.offset_x = 0
    A.offset_y = -20 * M.linear[0]
    A.low_limit = -1
    A.high_limit = 1
    show2 = render(A)
    A.dist = D
    A.angle = TH
    A.z = 50
    A.scale_x = 0.09
    A.scale_y = 0.09
    A.offset_z = 0
    A.offset_x = 500+show1/20
    A.offset_y = -4 * M.linear[0] + show2/20
    A.low_limit = 0
    A.high_limit = 1
    show3 = render(A)
    A.dist = D
    A.angle = TH
    A.z = 50
    A.scale_x = 0.09
    A.scale_y = 0.09
    A.offset_z = 0
    A.offset_x = 500+show1/18
    A.offset_y = -4 * M.linear[0] + show2/18
    A.low_limit = 0
    A.high_limit = 1
    show4 = render(A)
    A.dist = D
    A.angle = TH
    A.z = 50
    A.scale_x = 0.09
    A.scale_y = 0.09
    A.offset_z = 0
    A.offset_x = 500+show1/19
    A.offset_y = -4 * M.linear[0] + show2/19
    A.low_limit = 0.3
    A.high_limit = 1
    show5 = render(A)
    R = show4
    G = show3
    B = show5
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
