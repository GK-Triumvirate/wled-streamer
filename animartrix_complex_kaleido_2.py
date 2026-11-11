"""Complex kaleido 2 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Complex_Kaleido_2"). Free for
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
    T.master_speed = 0.009
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.0053
    T.ratio[4] = 0.0056
    T.ratio[5] = 0.0059
    M = oscillators(T, ms)
    size = 0.5
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = 5 * TH + 10 * M.radial[0] + A.dist /2
    A.z = 5
    A.scale_x = 0.07 * size
    A.scale_y = 0.07 * size
    A.offset_z = 0
    A.offset_x = -30 * M.linear[0]
    A.offset_y = 0
    A.low_limit = 0
    show1 = render(A)
    A.dist = D
    A.angle = -5 * TH + 12 * M.radial[1] + A.dist /2
    A.z = 500
    A.scale_x = 0.07 * size
    A.scale_y = 0.07 * size
    A.offset_z = 0
    A.offset_x = -30 * M.linear[1]
    A.offset_y = 0
    A.low_limit = 0
    show2 = render(A)
    A.dist = D
    A.angle = -5 * TH + 12 * M.radial[2] + A.dist /2
    A.z = 500
    A.scale_x = 0.05 * size
    A.scale_y = 0.05 * size
    A.offset_z = 0
    A.offset_x = -40 * M.linear[2]
    A.offset_y = 0
    A.low_limit = 0
    show3 = render(A)
    A.dist = D
    A.angle = 5 * TH + 12 * M.radial[3] + A.dist /2
    A.z = 500
    A.scale_x = 0.09 * size
    A.scale_y = 0.09 * size
    A.offset_z = 0
    A.offset_x = -35 * M.linear[3]
    A.offset_y = 0
    A.low_limit = 0
    show4 = render(A)
    show5 = screen(show4, show3)
    show6 = colordodge(show2, show3)
    radius = RFR
    radial = (radius-D)/D
    R = radial*(show1+show2)
    G = 0.3*radial*show6
    B = radial*show5
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
