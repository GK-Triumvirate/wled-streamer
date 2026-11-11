"""Hot blob (AnimARTrix)
Generative noise animation by Stefan Petrick (AnimARTrix, "Hot_Blob"). Free for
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
    M = default_oscillators(T, ms)
    A, D, TH, X, Y, NX, NY, RFR = f.A, f.D, f.TH, f.X, f.Y, f.NX, f.NY, f.RFR
    R = G = B = 0.0
    A.dist = D
    A.angle = TH
    A.scale_x = 0.07 + M.directional[0]*0.002
    A.scale_y = 0.07
    A.offset_y = -M.linear[0]
    A.offset_x = 0
    A.offset_z = 0
    A.z = 0
    A.low_limit = -1
    show1 = render(A)
    A.offset_y = -M.linear[1]
    show3 = render(A)
    A.offset_x = show3/20
    A.offset_y = -M.linear[0]/2 + show1/70
    A.low_limit = 0
    show2 = render(A)
    A.offset_x = show3/20
    A.offset_y = -M.linear[0]/2 + show1/70
    A.z = 100
    show4 = render(A)
    radius = RFR
    radial = (radius-A.dist)/A.dist
    linear = (Y+1)/(NY-1.0)
    R = radial * show2
    G = linear * radial* 0.3* (show2-show4)
    B = 0
    R, G, B = sanity(R, G, B)
    f.show(c, R, G, B)
