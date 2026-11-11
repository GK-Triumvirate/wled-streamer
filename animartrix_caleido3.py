"""Kaleido 3 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Caleido3"). Free for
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
    T.master_speed = 0.004
    T.ratio[0] = 0.02
    T.ratio[1] = 0.03
    T.ratio[2] = 0.04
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
    A.dist = D * (2 + M.directional[0]) / 3
    A.angle = 2 * TH + 3 * M.noise_angle[0] + M.radial[4]
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.scale_z = 0.1
    A.offset_y = 2 * M.linear[0]
    A.offset_x = 2 * M.linear[1]
    A.offset_z = 0
    A.z = M.linear[0]
    show1 = render(A)
    A.dist = D * (2 + M.directional[1]) / 3
    A.angle = 2 * TH + 3 * M.noise_angle[1] + M.radial[4]
    A.offset_x = 2 * M.linear[1]
    A.offset_y = show1 / 20.0
    A.z = M.linear[1]
    show2 = render(A)
    A.dist = D * (2 + M.directional[2]) / 3
    A.angle = 2 * TH + 3 * M.noise_angle[2] + M.radial[4]
    A.offset_y = 2 * M.linear[2]
    A.offset_x = show2 / 20.0
    A.z = M.linear[2]
    show3 = render(A)
    A.dist = D * (2 + M.directional[3]) / 3
    A.angle = 2 * TH + 3 * M.noise_angle[3] + M.radial[4]
    A.offset_x = 2 * M.linear[3]
    A.offset_y = show3 / 20.0
    A.z = M.linear[3]
    show4 = render(A)
    radius = RFR
    R = show1 * (Y+1) / NY
    G = show3 * D / 10
    B = (show2 + show4) / 2
    R = np.where(D > radius, 0, R)
    G = np.where(D > radius, 0, G)
    B = np.where(D > radius, 0, B)
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
