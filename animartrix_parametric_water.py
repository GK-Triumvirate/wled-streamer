"""Parametric water (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Parametric_Water"). Free for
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
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.029
    T.ratio[3] = 0.033
    T.ratio[4] = 0.037
    T.ratio[5] = 0.15
    T.ratio[6] = 0.41
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    s = 4
    f_c = 10 + 2* M.directional[0]
    A.dist = (f_c+M.directional[0]) * np.sin(-M.radial[5]+M.radial[0]+(D / (s)))
    A.angle = 1 * TH
    A.z = 5
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = -10
    A.offset_y = 20 * M.linear[0]
    A.offset_x = 10
    A.low_limit = 0
    show2 = render(A)
    A.dist = (f_c+M.directional[1]) * np.sin(-M.radial[5]+M.radial[1]+(D / (s)))
    A.angle = 1 * TH
    A.z = 500
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = -10
    A.offset_y = 20 * M.linear[1]
    A.offset_x = 10
    A.low_limit = 0
    show3 = render(A)
    A.dist = (f_c+M.directional[2]) * np.sin(-M.radial[5]+M.radial[2]+(D / (s)))
    A.angle = 1 * TH
    A.z = 5000
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = -10
    A.offset_y = 20 * M.linear[2]
    A.offset_x = 10
    A.low_limit = 0
    show4 = render(A)
    A.dist = (f_c+M.directional[3]) * np.sin(-M.radial[5]+M.radial[3]+(D / (s)))
    A.angle = 1 * TH
    A.z = 2000
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = -10
    A.offset_y = 20 * M.linear[3]
    A.offset_x = 10
    A.low_limit = 0
    show5 = render(A)
    show6 = screen(show4, show5)
    show7 = screen(show2, show3)
    radius = 40
    radial = (radius-D)/radius
    R = B-40
    G = 0
    B = (0.3*show6+0.7*show7)*radial
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
