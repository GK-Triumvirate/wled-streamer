"""Complex kaleido 5 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Complex_Kaleido_5"). Free for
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
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.033
    T.ratio[4] = 0.037
    T.ratio[5] = 0.0038
    T.ratio[6] = 0.041
    M = oscillators(T, ms)
    size = 0.6
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    s = 1 + M.directional[6]*0.8
    A.dist = D * s
    A.angle = 10*M.radial[6] + 50 * M.directional[5] * TH - A.dist / 3
    A.z = 5
    A.scale_x = 0.08 * size
    A.scale_y = 0.07 * size
    A.offset_z = -10 * M.linear[0]
    A.offset_x = 0
    A.offset_y = 0
    A.low_limit = -0.5
    show1 = render(A)
    radius = RFR
    radial = (radius-D)/D
    R = show1 * radial
    G = 0
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
