"""Scaledemo 1 (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Scaledemo1"). Free for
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
    T.master_speed = 0.00003
    T.ratio[0] = 0.4
    T.ratio[1] = 0.32
    T.ratio[2] = 0.10
    T.ratio[3] = 0.05
    T.ratio[4] = 0.6
    T.offset[0] = 0
    T.offset[1] = 100
    T.offset[2] = 200
    T.offset[3] = 300
    T.offset[4] = 400
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = 0.3*D * 0.8
    A.angle = 3*TH + M.radial[2]
    A.scale_x = 0.1 + (M.noise_angle[0])/10
    A.scale_y = 0.1 + (M.noise_angle[1])/10
    A.scale_z = 0.01
    A.offset_y = 0
    A.offset_x = 0
    A.offset_z = 100*M.linear[0]
    A.z = 30
    show1 = render(A)
    A.angle = 3
    show2 = render(A)
    dist = 1
    R = show1*dist
    G = (show1-show2)*dist*0.3
    B = (show2-show1)*dist
    R = np.where(D > 16, 0, R)
    G = np.where(D > 16, 0, G)
    B = np.where(D > 16, 0, B)
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
