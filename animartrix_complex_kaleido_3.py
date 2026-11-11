"""Complex kaleido 3 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Complex_Kaleido_3"). Free for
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
    T.master_speed = 0.001
    T.ratio[0] = 0.025
    T.ratio[1] = 0.027
    T.ratio[2] = 0.031
    T.ratio[3] = 0.033
    T.ratio[4] = 0.037
    T.ratio[5] = 0.038
    T.ratio[5] = 0.041
    M = oscillators(T, ms)
    size = 0.4 + M.directional[0]*0.1
    q = 2
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = 5 * TH + 10 * M.radial[0] + A.dist / (((M.directional[0] + 3)*2)) + M.noise_angle[0]*q
    A.z = 5
    A.scale_x = 0.08 * size * (M.directional[0]+1.5)
    A.scale_y = 0.07 * size
    A.offset_z = -10 * M.linear[0]
    A.offset_x = -30 * M.linear[0]
    A.offset_y = 0
    A.low_limit = 0
    show1 = render(A)
    A.dist = D
    A.angle = -5 * TH + 10 * M.radial[1] + A.dist / (((M.directional[1] + 3)*2))+ M.noise_angle[1]*q
    A.z = 500
    A.scale_x = 0.07 * size * (M.directional[1]+1.1)
    A.scale_y = 0.07 * size * (M.directional[2]+1.3)
    A.offset_z = -12 * M.linear[1]
    A.offset_x = -(NX -1) * M.linear[1]
    A.offset_y = 0
    A.low_limit = 0
    show2 = render(A)
    A.dist = D
    A.angle = -5 * TH + 12 * M.radial[2] + A.dist /(((M.directional[3] + 3)*2))+ M.noise_angle[2]*q
    A.z = 500
    A.scale_x = 0.05 * size * (M.directional[3]+1.5)
    A.scale_y = 0.05 * size * (M.directional[4]+1.5)
    A.offset_z = -12 * M.linear[3]
    A.offset_x = -40 * M.linear[3]
    A.offset_y = 0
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
    show5 = screen(show4, show3)-show2
    show6 = colordodge(show4, show1)
    show7 = multiply(show1, show2)
    linear1 = Y / 32.0
    radius = RFR
    radial = (radius-D)/D
    show7 = multiply(show1, show2) * linear1*2
    show8 = subtract(show7, show5)
    G = 0.2*show8
    B = show5 * radial
    R = (1*show1 + 1*show2) - show7/2
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
