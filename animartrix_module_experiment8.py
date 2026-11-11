"""Module experiment 8 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Module_Experiment8"). Free for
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
    w = 0.3
    T.ratio[0] = 0.01
    T.ratio[1] = 0.011
    T.ratio[2] = 0.013
    T.ratio[3] = 0.33*w
    T.ratio[4] = 0.36*w
    T.ratio[5] = 0.38*w
    T.ratio[6] = 0.0003
    T.offset[0] = 0
    T.offset[1] = 100
    T.offset[2] = 200
    T.offset[3] = 300
    T.offset[4] = 400
    T.offset[5] = 500
    T.offset[6] = 600
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    s = 0.4
    r = 1.5
    A.dist = 3+D + 3*np.sin(0.25*D-M.radial[3])
    A.angle = TH + M.noise_angle[0] + M.noise_angle[6]
    A.z = 5
    A.scale_x = 0.1 * s
    A.scale_y = 0.1 * s
    A.offset_z = 10*M.linear[0]
    A.offset_y = -5 * r * M.linear[0]
    A.offset_x = 10
    A.low_limit = 0
    show1 = render(A)
    A.dist = 4+D + 4*np.sin(0.24*D-M.radial[4])
    A.angle = TH + M.noise_angle[1] + M.noise_angle[6]
    A.z = 5
    A.scale_x = 0.1 * s
    A.scale_y = 0.1 * s
    A.offset_z = 0.1*M.linear[1]
    A.offset_y = -5 * r * M.linear[1]
    A.offset_x = 100
    A.low_limit = 0
    show2 = render(A)
    A.dist = 5+D + 5*np.sin(0.23*D-M.radial[5])
    A.angle = TH + M.noise_angle[2] + M.noise_angle[6]
    A.z = 5
    A.scale_x = 0.1 * s
    A.scale_y = 0.1 * s
    A.offset_z = 0.1*M.linear[2]
    A.offset_y = -5 * r * M.linear[2]
    A.offset_x = 1000
    A.low_limit = 0
    show3 = render(A)
    show4 = colordodge(show1, show2)
    rad = np.sin(PI/2+D/14)
    R = rad * ((show1 + show2) + show3)
    G = (((show2 + show3)*0.8)-90)*rad
    B = show4 * 0.2
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
