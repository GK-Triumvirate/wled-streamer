"""SM 10 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "SM10"). Free for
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
    T.master_speed = 0.006
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.0053
    T.ratio[4] = 0.0056
    T.ratio[5] = 0.0059
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    scale = 0.6
    A.dist = D
    A.angle = TH
    A.z = 5
    A.scale_x = 0.09 * scale
    A.scale_y = 0.09 * scale
    A.offset_y = -30 * M.linear[0]
    A.offset_z = 0
    A.offset_x = 0
    A.low_limit = -1
    show1 = render(A)
    A.dist = D
    A.angle = TH
    A.z = 50
    A.scale_x = 0.09 * scale
    A.scale_y = 0.09 * scale
    A.offset_y = -30 * M.linear[1]
    A.offset_z = 0
    A.offset_x = 0
    A.low_limit = -1
    show2 = render(A)
    A.dist = D
    A.angle = TH + 2 + (show1 / 255) * PI
    A.z = 5
    A.scale_x = 0.09 * scale
    A.scale_y = 0.09 * scale
    A.offset_y = -10 * M.linear[0]
    A.offset_z = 0
    A.offset_x = 0
    A.low_limit = 0
    show3 = render(A)
    A.dist = D
    A.angle = TH + 2 +(show2 / 255) * PI
    A.z = 5
    A.scale_x = 0.09 * scale
    A.scale_y = 0.09 * scale
    A.offset_y = -20 * M.linear[0]
    A.offset_z = 0
    A.offset_x = 0
    A.low_limit = 0
    show4 = render(A)
    show5 = screen(show4, show3)
    show6 = colordodge(show5, show3)
    R = (show5+show6)/2
    G = (show5-50)+(show6/16)
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
