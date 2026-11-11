"""Module experiment 5 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Module_Experiment5"). Free for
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
    T.master_speed = 0.031
    T.ratio[0] = 0.0025
    T.ratio[1] = 0.0027
    T.ratio[2] = 0.029
    T.ratio[3] = 0.33
    T.ratio[4] = 0.036
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    s = 1.5
    A.dist = D + np.sin(0.5*D-M.radial[3])
    A.angle = TH
    A.z = 5
    A.scale_x = 0.1 * s
    A.scale_y = 0.1 * s
    A.offset_z = 0.1*M.linear[0]
    A.offset_y = -20 * M.linear[0]
    A.offset_x = 10
    A.low_limit = 0
    show1 = render(A)
    R = show1
    G = 0
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
