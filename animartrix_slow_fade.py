"""Slow fade (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Slow_Fade"). Free for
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
    T.master_speed = 0.00005
    M = default_oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = np.sqrt(D) * 0.7 * (M.directional[0] + 1.5)
    A.angle = TH - M.radial[0] + D / 5
    A.scale_x = 0.11
    A.scale_y = 0.11
    A.offset_y = -50 * M.linear[0]
    A.offset_x = 0
    A.offset_z = 0
    A.z = M.linear[0]
    A.low_limit = -0.1
    A.high_limit = 1
    show1 = render(A)
    A.dist = A.dist * 1.1
    A.angle = A.angle + (M.noise_angle[0] / 10)
    show2 = render(A)
    A.dist = A.dist * 1.1
    A.angle = A.angle + (M.noise_angle[1] / 10)
    show3 = render(A)
    radius = RFR
    radial = (radius-D)/D
    R = radial * show1
    G = radial * (show1 - show2) / 6
    B = radial * (show1 - show3) / 5
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
