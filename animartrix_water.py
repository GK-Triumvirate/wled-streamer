"""Water (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Water"). Free for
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
    T.master_speed = 0.037
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.033
    T.ratio[4] = 0.037
    T.ratio[5] = 0.1
    T.ratio[6] = 0.41
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D + 4*np.sin(M.directional[5]*PI+X/2) + 4 * np.cos(M.directional[6]*PI+(Y)/2)
    A.angle = 1 * TH
    A.z = 5
    A.scale_x = 0.06
    A.scale_y = 0.06
    A.offset_z = -10 * M.linear[0]
    A.offset_y = 10
    A.offset_x = 10
    A.low_limit = 0
    show1 = render(A)
    A.dist = (10+M.directional[0]) * np.sin(-M.radial[5]+M.radial[0]+(D / (3)))
    A.angle = 1 * TH
    A.z = 5
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = -10
    A.offset_y = 20 * M.linear[0]
    A.offset_x = 10
    A.low_limit = 0
    show2 = render(A)
    A.dist = (10+M.directional[1]) * np.sin(-M.radial[5]+M.radial[1]+(D / (3)))
    A.angle = 1 * TH
    A.z = 500
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = -10
    A.offset_y = 20 * M.linear[1]
    A.offset_x = 10
    A.low_limit = 0
    show3 = render(A)
    A.dist = (10+M.directional[2]) * np.sin(-M.radial[5]+M.radial[2]+(D / (3)))
    A.angle = 1 * TH
    A.z = 500
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = -10
    A.offset_y = 20 * M.linear[2]
    A.offset_x = 10
    A.low_limit = 0
    show4 = render(A)
    B = (0.7*show2+0.6*show3+0.5*show4)
    R = B-40
    G = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
