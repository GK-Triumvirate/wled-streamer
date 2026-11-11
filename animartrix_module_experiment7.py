"""Module experiment 7 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Module_Experiment7"). Free for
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
    T.master_speed = 0.005
    w = 0.3
    T.ratio[0] = 0.01
    T.ratio[1] = 0.011
    T.ratio[2] = 0.029
    T.ratio[3] = 0.33*w
    T.ratio[4] = 0.36*w
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    s = 0.7
    A.dist = 2+D + 2*np.sin(0.25*D-M.radial[3])
    A.angle = TH
    A.z = 5
    A.scale_x = 0.1 * s
    A.scale_y = 0.1 * s
    A.offset_z = 10*M.linear[0]
    A.offset_y = -20 * M.linear[0]
    A.offset_x = 10
    A.low_limit = 0
    show1 = render(A)
    A.dist = 2+D + 2*np.sin(0.24*D-M.radial[4])
    A.angle = TH
    A.z = 10
    A.scale_x = 0.1 * s
    A.scale_y = 0.1 * s
    A.offset_z = 0.1*M.linear[1]
    A.offset_y = -20 * M.linear[1]
    A.offset_x = 10
    A.low_limit = 0
    show2 = render(A)
    R = (show1 + show2)
    G = ((show1 + show2)*0.6)-50
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
