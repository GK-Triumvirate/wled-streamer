"""RGB blobs 5 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "RGB_Blobs5"). Free for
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
    A.dist = D + M.noise_angle[4]
    A.angle = TH + M.radial[0] + M.noise_angle[0]+ M.noise_angle[3] + M.noise_angle[1]
    A.z = 3+np.sqrt(A.dist)
    A.scale_x = 0.05
    A.scale_y = 0.05
    A.offset_z = 10
    A.offset_x = 50 * M.linear[0]
    show1 = render(A)
    A.angle = TH + M.radial[1]+ M.noise_angle[1]+ M.noise_angle[4] + M.noise_angle[2]
    A.offset_x = 50 * M.linear[1]
    A.offset_z = 100
    show2 = render(A)
    A.angle = TH + M.radial[2]+ M.noise_angle[2]+ M.noise_angle[5]+ M.noise_angle[3]
    A.offset_x = 50 * M.linear[2]
    A.offset_z = 300
    show3 = render(A)
    radius = 23
    radial = (radius-D)/D
    R = radial * (show1+show3)*0.5 * A.dist/5
    G = radial * (show2+show1)*0.5 * Y/15
    B = radial * (show3+show2)*0.5 * X/15
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
