"""Rotating blob (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Rotating_Blob"). Free for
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
    T.ratio[1] = 0.03
    T.ratio[2] = 0.03
    T.ratio[3] = 0.03
    T.offset[1] = 10
    T.offset[2] = 20
    T.offset[3] = 30
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.scale_x = 0.05
    A.scale_y = 0.05
    A.offset_x = 0
    A.offset_y = 0
    A.offset_z = 100
    A.angle = TH + M.radial[0]
    A.dist = D
    A.z = M.linear[0]
    A.low_limit = -1
    show1 = render(A)
    A.angle = TH - M.radial[1] + show1/512.0
    A.dist = D * show1/255.0
    A.low_limit = 0
    A.z = M.linear[1]
    show2 = render(A)
    A.angle = TH - M.radial[2] + show1/512.0
    A.dist = D * show1/220.0
    A.z = M.linear[2]
    show3 = render(A)
    A.angle = TH - M.radial[3] + show1/512.0
    A.dist = D * show1/200.0
    A.z = M.linear[3]
    show4 = render(A)
    R = (show2+show4)/2
    G = show3 / 6
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
