"""Big kaleido (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Big_Caleido"). Free for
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
    T.master_speed = 0.02
    T.ratio[0] = 0.0025
    T.ratio[1] = 0.0027
    T.ratio[2] = 0.0031
    T.ratio[3] = 0.0033
    T.ratio[4] = 0.0036
    T.ratio[5] = 0.0039
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = 5 * TH + 5*M.noise_angle[0] + A.dist * 0.1
    A.z = 5
    A.scale_x = 0.05
    A.scale_y = 0.05
    A.offset_z = 50 * M.linear[0]
    A.offset_x = 50 * M.noise_angle[0]
    A.offset_y = 50 * M.noise_angle[1]
    show1 = render(A)
    A.angle = 6 * TH + 5*M.noise_angle[1] + A.dist * 0.15
    A.z = 5
    A.scale_x = 0.05
    A.scale_y = 0.05
    A.offset_z = 50 * M.linear[1]
    A.offset_x = 50 * M.noise_angle[1]
    A.offset_y = 50 * M.noise_angle[2]
    show2 = render(A)
    A.angle = 5
    A.z = 5
    A.scale_x = 0.10
    A.scale_y = 0.10
    A.offset_z = 10 * M.linear[2]
    A.offset_x = 10 * M.noise_angle[2]
    A.offset_y = 10 * M.noise_angle[3]
    show3 = render(A)
    A.angle = 15
    A.z = 15
    A.scale_x = 0.10
    A.scale_y = 0.10
    A.offset_z = 10 * M.linear[3]
    A.offset_x = 10 * M.noise_angle[3]
    A.offset_y = 10 * M.noise_angle[4]
    show4 = render(A)
    A.angle = 2
    A.z = 15
    A.scale_x = 0.15
    A.scale_y = 0.15
    A.offset_z = 10 * M.linear[4]
    A.offset_x = 10 * M.noise_angle[4]
    A.offset_y = 10 * M.noise_angle[5]
    show5 = render(A)
    R = show1-show4
    G = show2-show5
    B = show3-show2+show1
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
