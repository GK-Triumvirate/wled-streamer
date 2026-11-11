"""SM 1 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "SM1"). Free for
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
    A.angle = TH + 5*M.noise_angle[0]
    A.z = 5
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = 50 * M.linear[0]
    A.offset_x = 150 * M.directional[0]
    A.offset_y = 150 * M.directional[1]
    show1 = render(A)
    A.dist = D
    A.angle = TH + 4*M.noise_angle[1]
    A.z = 15
    A.scale_x = 0.15
    A.scale_y = 0.15
    A.offset_z = 50 * M.linear[1]
    A.offset_x = 150 * M.directional[1]
    A.offset_y = 150 * M.directional[2]
    show2 = render(A)
    A.dist = D
    A.angle = TH + 5*M.noise_angle[2]
    A.z = 25
    A.scale_x = 0.1
    A.scale_y = 0.1
    A.offset_z = 50 * M.linear[2]
    A.offset_x = 150 * M.directional[2]
    A.offset_y = 150 * M.directional[3]
    show3 = render(A)
    A.dist = D
    A.angle = TH + 5*M.noise_angle[3]
    A.z = 35
    A.scale_x = 0.15
    A.scale_y = 0.15
    A.offset_z = 50 * M.linear[3]
    A.offset_x = 150 * M.directional[3]
    A.offset_y = 150 * M.directional[4]
    show4 = render(A)
    A.dist = D
    A.angle = TH + 5*M.noise_angle[4]
    A.z = 45
    A.scale_x = 0.2
    A.scale_y = 0.2
    A.offset_z = 50 * M.linear[4]
    A.offset_x = 150 * M.directional[4]
    A.offset_y = 150 * M.directional[5]
    show5 = render(A)
    R = show1+show2
    G = show3+show4
    B = show5
    R, G, B = sanity(R, G, B)
    R, G, B = f.mirror4(R, G, B)
    f.show(c, R, G, B)
