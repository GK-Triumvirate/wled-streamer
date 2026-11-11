"""Yves (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Yves"). Free for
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
    T.master_speed = 0.001
    T.ratio[0] = 3
    T.ratio[1] = 2
    T.ratio[2] = 1
    T.ratio[3] = 0.13
    T.ratio[4] = 0.15
    T.ratio[5] = 0.03
    T.ratio[6] = 0.025
    T.offset[0] = 0
    T.offset[1] = 100
    T.offset[2] = 200
    T.offset[3] = 300
    T.offset[4] = 400
    T.offset[5] = 500
    T.offset[6] = 600
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = TH + 2*PI + M.noise_angle[5]
    A.scale_x = 0.08
    A.scale_y = 0.08
    A.scale_z = 0.08
    A.offset_y = -M.linear[0]
    A.offset_x = 0
    A.offset_z = 0
    A.z = 0
    show1 = render(A)
    A.dist = D
    A.angle = TH + 2*PI + M.noise_angle[6]
    A.scale_x = 0.08
    A.scale_y = 0.08
    A.scale_z = 0.08
    A.offset_y = -M.linear[1]
    A.offset_x = 0
    A.offset_z = 0
    A.z = 0
    show2 = render(A)
    A.angle = TH + show1/100 + M.noise_angle[3] + M.noise_angle[4]
    A.dist = D + show2/50
    A.offset_y = -M.linear[2]
    A.offset_y = A.offset_y + (show1/100)
    A.offset_x = A.offset_x + (show2/100)
    show3 = render(A)
    A.offset_y = 0
    A.offset_x = 0
    show4 = render(A)
    R = show3
    G = show3*show4/255
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
