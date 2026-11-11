"""Spiralus 2 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Spiralus2"). Free for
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
    T.ratio[0] = 1.5
    T.ratio[1] = 2.3
    T.ratio[2] = 3
    T.ratio[3] = 0.05
    T.ratio[4] = 0.2
    T.ratio[5] = 0.05
    T.ratio[6] = 0.055
    T.ratio[7] = 0.06
    T.ratio[8] = 0.027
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
    A.angle = 5*TH + M.noise_angle[5] + M.directional[3] * M.noise_angle[6]* A.dist/10
    A.scale_x = 0.08
    A.scale_y = 0.08
    A.scale_z = 0.02
    A.offset_y = -M.linear[0]
    A.offset_x = 0
    A.offset_z = 0
    A.z = M.linear[1]
    show1 = render(A)
    A.angle = 6*TH + M.noise_angle[7] + M.directional[5] * M.noise_angle[8]* A.dist/10
    A.offset_y = -M.linear[1]
    A.z = M.linear[2]
    show2 = render(A)
    A.angle = 6*TH + M.noise_angle[6] + M.directional[6] * M.noise_angle[7]* A.dist/10
    A.offset_y = M.linear[2]
    A.z = M.linear[0]
    A.dist = D *0.8
    show3 = render(A)
    f_c = 1
    R = f_c*(show1+show2)
    G = f_c*(show1-show2)
    B = f_c*(show3-show1)
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
