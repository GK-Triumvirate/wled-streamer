"""Complex kaleido 4 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Complex_Kaleido_4"). Free for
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
    T.ratio[5] = 0.038
    T.ratio[6] = 0.041
    M = oscillators(T, ms)
    size = 0.6
    q = 1
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    s = 1 + M.directional[6]*0.3
    A.dist = D * s
    A.angle = 5 * TH + 1 * M.radial[0] - A.dist / (3+M.directional[0]*0.5)
    A.z = 5
    A.scale_x = 0.08 * size + (M.directional[0]*0.01)
    A.scale_y = 0.07 * size + (M.directional[1]*0.01)
    A.offset_z = -10 * M.linear[0]
    A.offset_x = 0
    A.offset_y = 0
    A.low_limit = 0
    show1 = render(A)
    A.dist = D * s
    A.angle = 5 * TH + 1 * M.radial[1] + A.dist / (3+M.directional[1]*0.5)
    A.z = 50
    A.scale_x = 0.08 * size + (M.directional[1]*0.01)
    A.scale_y = 0.07 * size + (M.directional[2]*0.01)
    A.offset_z = -10 * M.linear[1]
    A.offset_x = 0
    A.offset_y = 0
    A.low_limit = 0
    show2 = render(A)
    A.dist = D
    A.angle = 1
    A.z = 500
    A.scale_x = 0.2 * size
    A.scale_y = 0.2 * size
    A.offset_z = 0
    A.offset_y = +7 * M.linear[3] + M.noise_angle[3]
    A.offset_x = 0
    A.low_limit = 0
    show3 = render(A)
    A.dist = D
    A.angle = 5 * TH + 12 * M.radial[3] + A.dist /(((M.directional[5] + 3)*2))+ M.noise_angle[3]*q
    A.z = 500
    A.scale_x = 0.09 * size * (M.directional[5]+1.5)
    A.scale_y = 0.09 * size * (M.directional[6]+1.5)
    A.offset_z = 0
    A.offset_x = -35 * M.linear[3]
    A.offset_y = 0
    A.low_limit = 0
    show4 = render(A)
    radius = RFR
    radial = (radius-D)/D
    show5 = ((show1 + show2)) - show3
    show5 = np.where(show5>255, 255, show5)
    show5 = np.where(show5<0, 0, show5)
    show6 = colordodge(show1, show2)
    R = show5 * radial
    B = (64-show5-show3) * radial
    G = 0.5*(show6)
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
