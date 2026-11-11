"""Zoom 2 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Zoom2"). Free for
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
    T.master_speed = 0.003
    M = default_oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = (D * D)/2
    A.angle = TH
    A.scale_x = 0.005
    A.scale_y = 0.005
    A.offset_y = -10*M.linear[0]
    A.offset_x = 0
    A.offset_z = 0.1*M.linear[0]
    A.z = 0
    A.low_limit = 0
    show1 = render(A)
    R = show1
    G = 0
    B = 40-show1
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
