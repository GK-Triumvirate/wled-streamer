"""Lava 1 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Lava1"). Free for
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
    T.master_speed = 0.0015
    T.ratio[0] = 4
    T.ratio[1] = 1
    T.ratio[2] = 1
    T.ratio[3] = 0.05
    T.ratio[4] = 0.6
    T.offset[0] = 0
    T.offset[1] = 100
    T.offset[2] = 200
    T.offset[3] = 300
    T.offset[4] = 400
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D * 0.8
    A.angle = TH
    A.scale_x = 0.15
    A.scale_y = 0.12
    A.scale_z = 0.01
    A.offset_y = -M.linear[0]
    A.offset_x = 0
    A.offset_z = 0
    A.z = 30
    show1 = render(A)
    A.offset_y = -M.linear[1]
    A.scale_x = 0.15
    A.scale_y = 0.12
    A.offset_x = show1 / 100
    A.offset_y = A.offset_y + (show1/100)
    show2 = render(A)
    A.offset_y = -M.linear[2]
    A.scale_x = 0.15
    A.scale_y = 0.12
    A.offset_x = show2 / 100
    A.offset_y = A.offset_y + (show2/100)
    show3 = render(A)
    linear = (Y)/(NY-1.0)
    R = linear*show2
    G = 0.1*linear*(show2-show3)
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
