"""Center field (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Center_Field"). Free for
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
    T.ratio[0] = 1
    T.ratio[1] = 1.1
    T.ratio[2] = 1.2
    T.offset[1] = 100
    T.offset[2] = 200
    T.offset[3] = 300
    M = oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.angle = TH
    A.scale_x = 0.07
    A.scale_y = 0.07
    A.scale_z = 0.1
    A.dist = 5*np.sqrt(D)
    A.offset_y = M.linear[0]
    A.offset_x = 0
    A.z = 0
    show1 = render(A)
    A.angle = TH
    A.scale_x = 0.07
    A.scale_y = 0.07
    A.scale_z = 0.1
    A.dist = 4*np.sqrt(D)
    A.offset_y = M.linear[0]
    A.offset_x = 0
    A.z = 0
    show2 = render(A)
    R = show1
    G = show2
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
