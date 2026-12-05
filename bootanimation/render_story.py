#!/usr/bin/env python3
"""CandyOS boot animation -- style 2b ("candy-glass C becomes a bouncing candy").

Builds on render_alt.py (same directory: env, glass optics, wordmark, encoder).
A single SDF morphs: liquid light writes the glass "C"; its ends curl in and
close into a ring that puffs into a peppermint-swirl glass sphere, twisted
cellophane wrapper ears pop out, then the candy drops and bounces with squash &
stretch (decaying bounces, jelly spring, contact glow pool).  Loop: springy
hops, slowly rotating swirl, light pulse, sparkles, wordmark sheen, sparse pink
glitter dust.  Outro: excited squash-jump with a spin, collapse to a glowing
point, fade to pure black.

Usage: render_alt2.py --out bootanimation-candy-alt2.zip --creamcake "Cream Cake.otf" [--jobs 32]
"""
import argparse
import io
import math
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_alt as RA  # noqa: E402
from render_alt import (W, H, FPS, ROSE, VIOLET, LILAC, TEAL, CREAMW, PINKW, CORAL,  # noqa: E402
                        sstep, ease_io, ease_out_back, env, refract, blur, add_glow, sparkle,
                        tonemap, BAYER)

N_INTRO, N_LOOP, N_OUTRO = 144, 90, 60
D0 = 18                         # frames of the falling syrup drop before the C starts
EX = 6                          # extra frames for the wrapper swoop
RA.COLORS = 192                 # keeps the zip < 15 MB
CX, CY = 540.0, 1010.0          # candy rest centre (screen)
K = 1.2                         # overall size factor (v2: +20%)
RS = 138.0 * K                  # candy sphere radius
R_ARC, R_TUBE = 168.0 * K, 64.0 * K
A0, A1 = math.radians(42), math.radians(318)
TAU = 2 * math.pi
FLOOR = CY + RS                 # screen y of the virtual floor
HB, SS, PAD = 360, 2, 190
BAND_Y0, BAND_Y1 = 0, 1720
DUST_Y0 = 300
ARMS = 6
WORD_TOP, WORD_BOT = 1290, 1500  # glitter-free zone around the wordmark

# ----------------------------------------------------------------- bounce
G_T1, H0, REST = 9.0, 170.0, 0.52


def bounce(tf):
    """Ballistic drop from H0 at tf=0 with restitution REST. Returns h, |v|, impacts[(t, v)]."""
    g = 2 * H0 / G_T1 ** 2
    t0, v = G_T1, g * G_T1
    if tf < t0:
        return H0 - 0.5 * g * tf * tf, g * tf, []
    imps = [(t0, v)]
    while True:
        v *= REST
        air = 2 * v / g
        if v < 2.5:
            return 0.0, 0.0, imps
        if tf < t0 + air:
            s = tf - t0
            return v * s - 0.5 * g * s * s, abs(v - g * s), imps
        t0 += air
        imps.append((t0, v))


def jelly(tf, imps, amp=0.0065, tau=3.5, per=7.0):
    out = 0.0
    for ti, vi in imps:
        if tf >= ti:
            d = tf - ti
            out += amp * vi * math.exp(-d / tau) * math.cos(TAU * d / per)
    return out


# ----------------------------------------------------------------- state
def state(part, i):
    s = dict(m=0.0, a0=A0, a1=A1, rs=1.0, head=0.0, ear=0.0, lum=0.0, expo=1.0,
             word=1.0, wrise=0.0, wwipe=1.0, spark=1.0, dust=1.0, lift=0.0, sy=1.0,
             scale=1.0, dyaw=0.0, glow=0.0, flash=0.0, wloop=1.0, heads=(),
             drop=None, splash=None, wrap=None, puffs=(), burst=None, vis=1.0)
    if part == 0:
        f = i - D0                       # f: time since the drop landed
        u = (i - N_INTRO) / N_LOOP
        if f < 0:
            s["drop"] = i / D0
            s["vis"] = 0.0
        else:
            s["splash"] = f
        span = ease_io((f - 2) / 34)
        s["a1"] = A0 + max(span, 0.004) * (A1 - A0)
        # landing squash of the drop, then it swells into the stroke
        s["rs"] = 0.30 + 0.70 * ease_out_back((f - 2) / 40) + 0.10 * math.exp(-max(f, 0) / 2.5)
        s["m"] = ease_io((f - 38) / 24)
        s["head"] = float(1 - sstep(26, 46, f))
        s["lum"] = float(1 - sstep(18, 66, f))
        s["expo"] = 1.0
        e0 = 58 + EX
        s["ear"] = ease_out_back((f - e0) / 12, 2.2) if f > e0 else 0.0
        s["wrap"] = (f - 49) / (e0 + 3 - 49) if 49 <= f <= e0 + 14 else None
        s["heads"] = (("arc", 1.6 * s["head"]),)
        fd = 63 + EX
        if f < fd:
            s["lift"] = H0 * ease_io((f - 38) / 30)
            sy = 1.0 - 0.07 * math.exp(-((f - (e0 + 1)) / 2.0) ** 2)   # wrapper cinch
        else:
            h, v, imps = bounce(f - fd)
            sy = (1 + 0.0035 * v) * (1 - jelly(f - fd, imps))
            s["lift"] = h - RS * (1 - sy)
            if imps:
                ti, vi = imps[-1]
                s["flash"] = vi / 38 * math.exp(-(f - fd - ti) / 3)
            s["puffs"] = tuple((k, f - fd - ti, vi) for k, (ti, vi) in enumerate(imps) if f - fd - ti < 22)
        s["sy"] = sy
        s["wloop"] = float(sstep(92 + EX, N_INTRO - D0 - 1, f))
        s["dyaw"] = -0.85 * (1 - i / (N_INTRO - 1)) ** 3
        w0 = 90 + EX
        s["word"] = float(sstep(w0, w0 + 22, f))
        s["wrise"] = 24 * (1 - ease_io((f - w0) / 24))
        s["wwipe"] = float(np.clip((f - w0 + 3) / 26, 0, 1))
        s["spark"] = float(sstep(w0, N_INTRO - D0 - 1, f))
        s["dust"] = float(sstep(0, 40, i))
    elif part == 2:
        p = (i + 1) / N_OUTRO
        u = 1.0 + i / N_LOOP
        s["m"], s["ear"], s["a0"], s["a1"] = 1.0, 1.0, 0.0, TAU
        s["wloop"] = float(1 - sstep(0, 0.12, p))
        s["word"] = float(1 - sstep(0.0, 0.3, p))
        s["wrise"] = -12 * ease_io(p / 0.3)
        PB = 0.50                                   # burst moment
        if p < 0.14:
            sy, lift = 1 - 0.20 * ease_io(p / 0.14), 0.0
        else:
            tt = min((p - 0.14) / (PB - 0.14), 1.0)
            lift = 250 * (1 - (1 - tt) ** 2.2)           # leap up and hang at the apex
            ta = float(sstep(0, 0.18, tt))
            sy = 1 - 0.20 * (1 - ta) + ta * (0.16 * (1 - tt) ** 2 - 0.05 * math.sin(math.pi * tt))
            s["dyaw"] = TAU * 1.5 * ease_io(tt) if p < PB else 0.0
        s["ear"] = 1 - ease_io((p - 0.16) / 0.20)      # wrapper untwists / opens
        s["sy"] = sy
        s["lift"] = lift - RS * (1 - sy) * (1.0 if p < 0.14 else 1 - ta)
        sw = ease_io((p - 0.36) / (PB - 0.36))         # swell before the burst
        c = float(np.clip((p - PB) / 0.05, 0, 1))
        s["scale"] = max((1 + 0.16 * sw) * (1 - c) ** 2, 0.004)
        s["vis"] = float(p < PB + 0.05)
        s["lum"] = 0.9 * sw
        s["glow"] = 2.2 * math.exp(-((p - PB - 0.02) / 0.035) ** 2)
        s["burst"] = (p - PB) * N_OUTRO if p >= PB else None
        s["expo"] = float(1 - sstep(0.80, 1.0, p)) if p < 1 else 0.0
        s["spark"] = float(1 - sstep(0.0, 0.4, p))
        s["dust"] = float(1 - sstep(0.3, 0.9, p))
    else:
        u = i / N_LOOP
        s["m"], s["ear"], s["a0"], s["a1"] = 1.0, 1.0, 0.0, TAU
    if s["m"] >= 1:
        s["a0"], s["a1"] = 0.0, TAU
    w = TAU * u
    ph = (2 * u) % 1.0                                   # two gentle hops per loop
    hop = 9 * math.sin(math.pi * ph) ** 1.3
    con = math.exp(-(min(ph, 1 - ph) / 0.07) ** 2)
    syl = 1 - 0.03 * con + 0.012 * math.sin(math.pi * ph)
    if part == 2:
        s["wloop"] = float(1 - sstep(0, 0.10, (i + 1) / N_OUTRO))
    s["sy"] *= 1 + (syl - 1) * s["wloop"]
    s["lift"] += (hop - RS * (1 - syl)) * s["wloop"]
    s["u"] = u
    s["yaw"] = 0.20 * math.sin(w) + s["dyaw"]
    s["pitch"] = 0.10 + 0.03 * math.sin(2 * w)
    s["roll"] = 0.03 * math.sin(w + 0.7)
    s["spin"] = (TAU / ARMS) * u
    s["band"] = -0.4 + 1.8 * (u % 1.0)
    s["breath"] = 1 + 0.15 * math.cos(w)
    s["sheen"] = -0.3 + 1.6 * (u % 1.0)
    return s


# ----------------------------------------------------------------- geometry
def geo(s):
    m = s["m"]
    close = ease_io(m / 0.4)
    a0 = s["a0"] * (1 - close)
    a1 = s["a1"] + (TAU - s["a1"]) * close
    mr = ease_io((m - 0.1) / 0.9)
    return dict(a0=a0, a1=a1, full=(a1 - a0) >= TAU - 1e-4,
                R=R_ARC * (1 - ease_io((m - 0.15) / 0.85)),
                r=R_TUBE * s["rs"] * (1 - mr) + RS * mr,
                taper=float(1 - sstep(0, 0.5, m)), head=s["head"], ha=s["a1"], ear=s["ear"])


def smin(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def ear_sdf(x, y, z, e):
    q = np.abs(x) - RS * 0.80
    Le = 92.0 * K * e
    rho = np.sqrt(y * y + z * z)
    uu = np.clip(q / Le, 0, 1)
    rad = K * (12 + 50 * uu ** 1.4) * (1 + 0.10 * np.sin(8 * np.arctan2(z, y) + 6 * uu) * uu) * min(e, 1.0) ** 0.5
    return np.maximum(rho - rad, np.abs(q - Le / 2) - Le / 2) * 0.6


def body_sdf(x, y, z, g):
    phi = np.mod(np.arctan2(y, x), TAU)
    rad = lambda th: g["r"] * (1 - g["taper"] * 0.30 * (1 + np.cos(th)) / 2) * \
        (1 + 0.28 * g["head"] * np.exp(-((th - g["ha"]) / 0.22) ** 2) if g["head"] > 0 else 1)
    if g["full"]:
        th = phi
    else:
        e = []
        for a in (g["a0"], g["a1"]):
            ex, ey = g["R"] * math.cos(a), g["R"] * math.sin(a)
            e.append(np.sqrt((x - ex) ** 2 + (y - ey) ** 2 + z * z) - rad(np.float32(a)))
        th = np.where((phi >= g["a0"]) & (phi <= g["a1"]), phi,
                      np.where(e[0] < e[1], g["a0"], g["a1"])).astype(np.float32)
    dx, dy = x - g["R"] * np.cos(th), y - g["R"] * np.sin(th)
    return np.sqrt(dx * dx + dy * dy + z * z) - rad(th), th


def sdf(x, y, z, g):
    d, th = body_sdf(x, y, z, g)
    if g["ear"] > 0.02:
        de = ear_sdf(x, y, z, g["ear"])
        return smin(d, de, 16.0), th, de - d
    return d, th, np.full_like(d, 1e3)


def rotm(s):
    cy, sy = math.cos(s["yaw"]), math.sin(s["yaw"])
    cp, sp = math.cos(s["pitch"]), math.sin(s["pitch"])
    cr, sr = math.cos(s["roll"]), math.sin(s["roll"])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
    Rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
    return Rz @ Rx @ Ry


# ----------------------------------------------------------------- tracer
def trace(s, pos):
    """pos: object centre in camera space (px, y up, relative to box centre)."""
    g = geo(s)
    R = rotm(s)
    sx = s["scale"] / math.sqrt(s["sy"])
    S = np.diag([sx, s["scale"] * s["sy"], sx])
    A = (R.T @ np.linalg.inv(S)).astype(np.float32)   # world -> object (linear part)
    smn = float(min(sx, s["scale"] * s["sy"]))
    smx = float(max(sx, s["scale"] * s["sy"]))

    def f(wx, wy, wz):
        x = A[0, 0] * wx + A[0, 1] * wy + A[0, 2] * wz
        y = A[1, 0] * wx + A[1, 1] * wy + A[1, 2] * wz
        z = A[2, 0] * wx + A[2, 1] * wy + A[2, 2] * wz
        d, th, ear = sdf(x, y, z, g)
        return d * smn, th, ear, x, y, z

    def normal(wx, wy, wz):
        e = 0.35
        k = ((1, -1, -1), (-1, -1, 1), (-1, 1, -1), (1, 1, 1))
        nx = ny = nz = 0
        for a, b, c in k:
            d = f(wx + a * e, wy + b * e, wz + c * e)[0]
            nx, ny, nz = nx + a * d, ny + b * d, nz + c * d
        n = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-9
        return nx / n, ny / n, nz / n

    n = 2 * HB * SS
    gg = (np.arange(n, dtype=np.float32) + 0.5) / SS - HB
    X, Y = np.meshgrid(gg, -gg)
    X, Y = X - pos[0], Y - pos[1]                     # rays relative to object centre
    out = np.zeros((n, n, 3), np.float32)
    emo = np.zeros((n, n, 3), np.float32)
    ext = max(g["R"] + g["r"] * 1.4, RS * 0.8 + 100 * K if g["ear"] > 0.02 else 0) * smx + 4
    sel = X * X + Y * Y < ext * ext
    if not sel.any():
        return out[::SS, ::SS], emo[::SS, ::SS]
    px, py = X[sel], Y[sel]
    pz0 = np.sqrt(np.maximum(ext * ext - px * px - py * py, 0))
    t = np.zeros_like(px)
    hit = np.zeros(px.size, bool)
    act = np.arange(px.size)
    for _ in range(80):
        if act.size == 0:
            break
        tt = t[act]
        d = f(px[act], py[act], pz0[act] - tt)[0]
        h = d < 0.15
        hit[act[h]] = True
        tt = tt + np.maximum(d * 0.85, 0.08)
        t[act] = tt
        act = act[(~h) & (tt < 2 * pz0[act])]
    hi = np.flatnonzero(hit)
    qx, qy, qz = px[hi], py[hi], pz0[hi] - t[hi]
    _, th, ear, ox, oy, oz = f(qx, qy, qz)
    nx, ny, nz = normal(qx, qy, qz)
    cosv = np.clip(nz, 0, 1)
    F = 0.045 + 0.955 * (1 - cosv) ** 5
    rx, ry, rz = 2 * nz * nx, 2 * nz * ny, -1 + 2 * nz * nz
    refl = env(rx, ry, rz)
    spec = (14 * np.clip((-0.50 * rx + 0.62 * ry + 0.60 * rz) / 0.9988, 0, 1) ** 260
            + 5 * np.clip((0.62 * rx + 0.10 * ry + 0.78 * rz), 0, 1) ** 1400)
    z0 = np.zeros_like(nx)
    tx, ty, tz, _ = refract(z0, z0, z0 - 1, nx, ny, nz, 1 / 1.47)
    bx, by, bz = qx - nx * 0.6, qy - ny * 0.6, qz - nz * 0.6
    L = np.zeros_like(bx)
    act = np.arange(bx.size)
    for _ in range(48):
        if act.size == 0:
            break
        ll = L[act]
        d = -f(bx[act] + ll * tx[act], by[act] + ll * ty[act], bz[act] + ll * tz[act])[0]
        done = d < 0.2
        L[act] = ll + np.maximum(d * 0.9, 0.4)
        act = act[~done]
    ex, ey, ez = bx + L * tx, by + L * ty, bz + L * tz
    _, _, _, eox, eoy, eoz = f(ex, ey, ez)
    enx, eny, enz = normal(ex, ey, ez)
    trans = np.zeros(nx.shape + (3,), np.float32)
    for c, eta in enumerate((1.44, 1.47, 1.505)):
        o2x, o2y, o2z, tir = refract(tx, ty, tz, -enx, -eny, -enz, eta)
        trans[:, c] = np.where(tir, 0.45, 1.0) * env(o2x, o2y, o2z)[:, c]
    # ---- materials: stroke gradient (C) -> peppermint swirl (candy); pale wrapper ears
    sp = np.clip((th - A0) / (A1 - A0), 0, 1)
    mc = float(sstep(0.45, 0.95, s["m"]))

    def swirl(x, y, z):
        phi = np.arctan2(y, x)
        rho = np.sqrt(x * x + y * y) / RS
        v = np.sin(ARMS * (phi - s["spin"]) + 3.2 * rho)
        return v
    sw = 0.5 * (swirl(ox, oy, oz) + swirl(eox, eoy, eoz))
    wsw = sstep(-0.35, 0.35, sw)
    rose_t = np.array([1.0, 0.30, 0.50], np.float32)
    vio_t = np.array([0.58, 0.26, 1.0], np.float32)
    t_arc = (1 - sp)[:, None] * rose_t + sp[:, None] * vio_t
    t_sw = (1 - wsw)[:, None] * rose_t + wsw[:, None] * vio_t
    tint = t_arc * (1 - mc) + t_sw * mc
    earw = sstep(2.0, -6.0, ear) * (s["ear"] > 0.02)
    tint = tint * (1 - earw[:, None]) + earw[:, None] * np.array([0.97, 0.86, 1.0], np.float32)
    thick = np.clip(L, 0, 4 * RS * smx) / K
    absorb = tint ** (thick / (48.0 * (1 + 1.2 * mc)))[:, None]
    body = trans * absorb
    glowc = (1 - sp)[:, None] * ROSE + sp[:, None] * VIOLET
    glowc = glowc * (1 - mc) + mc * ((1 - wsw)[:, None] * ROSE + wsw[:, None] * VIOLET)
    diag = 0.5 + (ox + oy) / (3.4 * RS)
    bpar = sp * (1 - mc) + diag * mc
    band = np.exp(-((bpar - s["band"]) / 0.09) ** 2)
    sss = (thick * K / (2 * R_TUBE * (1 + mc))) [:, None]
    milky = np.exp(-(np.abs(sw) / 0.12) ** 2) * mc * (1 - earw)
    emis = glowc * sss * (0.06 + 0.55 * band[:, None]) * s["breath"] * (1 - 0.6 * earw[:, None])
    emis += (0.10 * milky)[:, None] * CREAMW
    emis += (s["lum"] * (0.30 + 0.95 * sss)) * (0.35 * glowc + 0.65 * PINKW * (0.5 + 0.5 * band[:, None]))
    rim = (1 - cosv) ** 3
    col = F[:, None] * refl + (1 - F)[:, None] * (body * (1 - 0.6 * s["lum"]) + emis) \
        + spec[:, None] * CREAMW + (0.85 * rim * (0.5 + 0.4 * (nx > 0)))[:, None] * TEAL
    idx = np.flatnonzero(sel)[hi]
    out.reshape(-1, 3)[idx] = col
    emo.reshape(-1, 3)[idx] = emis
    out = out.reshape(2 * HB, SS, 2 * HB, SS, 3).mean((1, 3))
    emo = emo.reshape(2 * HB, SS, 2 * HB, SS, 3).mean((1, 3))
    return out, emo


# ----------------------------------------------------------------- glitter dust
_rng = np.random.default_rng(7)
NDUST = 46
DUST = dict(x=_rng.uniform(40, W - 40, NDUST), y=_rng.uniform(DUST_Y0 + 40, BAND_Y1 - 40, NDUST),
            ph=_rng.uniform(0, 1, NDUST), layer=_rng.choice([0, 0, 0, 1, 1, 2], NDUST),
            glint=_rng.uniform(0, 1, NDUST) < 0.25, gt=_rng.uniform(0.2, 0.8, NDUST),
            sway=_rng.uniform(0, TAU, NDUST), tint=_rng.uniform(0, 1, NDUST))


def dust(cv, u, amt):
    """Each mote lives exactly one loop period (phase-offset), so the field is periodic."""
    if amt <= 0:
        return
    for k in range(NDUST):
        age = (u + DUST["ph"][k]) % 1.0
        L = DUST["layer"][k]
        fall = (40, 70, 110)[L]
        x = DUST["x"][k] + 10 * math.sin(TAU * age + DUST["sway"][k]) + 14 * (age - 0.5)
        y = DUST["y"][k] + fall * (age - 0.5)
        env_a = math.sin(math.pi * age) ** 2
        if WORD_TOP - 30 < y < WORD_BOT + 20:
            continue
        r = math.hypot(x - CX, (y - CY))
        dist_glint = 1.0
        col = PINKW * (1 - DUST["tint"][k]) + LILAC * DUST["tint"][k]
        col = col * (1 - 0.4 * math.exp(-(r / 300) ** 2)) + ROSE * 0.4 * math.exp(-(r / 300) ** 2)
        inten = (0.05, 0.09, 0.14)[L] * env_a * amt
        sig = (0.7, 0.9, 1.25)[L]
        yy = y - BAND_Y0
        add_glow(cv, x, yy, sig, col * inten * 6)
        if DUST["glint"][k]:
            gtk = math.exp(-((age - DUST["gt"][k]) / 0.035) ** 2)
            if gtk > 0.02:
                sparkle(cv, x, yy, 4 + 2 * L, 0.35 * gtk * amt * dist_glint, col)



# ----------------------------------------------------------------- story fx
DROP_X = CX + R_ARC * math.cos(A0)
DROP_Y = CY - R_ARC * math.sin(A0)


def fx_drop(cv, t):
    """Glowing syrup drop falling from the top (t: 0..1), teardrop trail above it."""
    y0 = -70.0
    for k in range(27):
        tk = max(t - 0.0075 * k, 0.0)
        y = y0 + (DROP_Y - y0) * tk ** 1.8 - BAND_Y0
        a = (1 - k / 27) ** 1.6 * min(1.0, t * 5)
        add_glow(cv, DROP_X, y, 13 * (1 - k / 32), (PINKW * 1.5 if k == 0 else (ROSE * 0.9 + PINKW * 0.3) * 0.4) * a)
    y = y0 + (DROP_Y - y0) * t ** 1.8 - BAND_Y0
    add_glow(cv, DROP_X, y, 46, ROSE * 0.22 * min(1.0, t * 5))


_srng = np.random.default_rng(11)
SPL = [(math.radians(a), sp, sz) for a, sp, sz in zip(np.linspace(200, -20, 8) + _srng.uniform(-9, 9, 8),
                                                        _srng.uniform(6, 12, 8), _srng.uniform(2.2, 4.2, 8))]


def fx_splash(cv, f):
    """Soft ripple ring + droplets where the drop lands (f frames after landing)."""
    if f > 20:
        return
    y0 = DROP_Y - BAND_Y0
    a = math.exp(-f / 5.0)
    R = 26 + 150 * (1 - math.exp(-f / 6.0))
    r = int(R + 40)
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32)
    ring = np.exp(-((np.sqrt(xx * xx + yy * yy) - R) / (5 + 0.9 * f)) ** 2)
    iy, ix = int(y0) - r, int(DROP_X) - r
    cv[iy:iy + 2 * r + 1, ix:ix + 2 * r + 1] += (ring * 0.55 * a)[..., None] * (0.6 * ROSE + 0.4 * PINKW)
    add_glow(cv, DROP_X, y0, 30, PINKW * 1.6 * math.exp(-f / 2.0))
    for ang, sp, sz in SPL:
        x = DROP_X + math.cos(ang) * sp * f * 1.25
        y = y0 - math.sin(ang) * sp * f * 1.25 + 0.42 * f * f
        k = max(0.0, 1 - f / 17) ** 1.2
        add_glow(cv, x, y, sz * (0.6 + 0.4 * k), PINKW * 1.5 * k)
        add_glow(cv, x, y, sz * 4, ROSE * 0.25 * k)


def fx_wrap(cv, t, oy):
    """Two comets of shimmering wrapper light swoop round the candy and end at the ears."""
    tt = min(max(t, 0.0), 1.0)
    fade = 1.0 if t <= 1 else max(0.0, 1 - (t - 1) / 0.8)
    e = 1 - (1 - tt) ** 2
    for side in (0, 1):
        for k in range(26):
            ek = max(e - 0.016 * k, 0.0)
            if t > 1:
                ek = e - 0.016 * k * fade
            ang = (math.pi / 2 + math.pi * side) - 1.5 * math.pi * ek   # 270 degrees clockwise
            rx = RS * (1.42 - 0.34 * ek) * (1.0 + 0.12 * (ek > 0.98))
            ry = RS * (1.42 - 0.34 * ek) * (0.55 + 0.45 * ek) 
            x = CX + rx * math.cos(ang)
            y = oy - ry * math.sin(ang)
            a = (1 - k / 26) ** 2 * fade * min(1.0, t * 6)
            col = (PINKW if k < 3 else (LILAC * 0.6 + TEAL * 0.25 + PINKW * 0.3))
            add_glow(cv, x, y, 7.5 * (1 - k / 34), col * (1.5 if k < 3 else 0.6) * a)
    if 0.9 < t < 1.9:
        k = math.exp(-((t - 1.1) / 0.25) ** 2)
        for sgn in (-1, 1):
            sparkle(cv, CX + sgn * (RS + 86 * K), oy - 4, 9, 1.1 * k, PINKW)


_prng = np.random.default_rng(23)
NP_ = 16
PUFF = dict(ang=_prng.uniform(0.10, 0.75, (6, NP_)), sp=_prng.uniform(0.35, 1.0, (6, NP_)),
            side=np.tile(np.array([-1, 1]), (6, NP_ // 2)), sz=_prng.uniform(1.3, 2.6, (6, NP_)),
            tint=_prng.uniform(0, 1, (6, NP_)), star=_prng.uniform(0, 1, (6, NP_)) < 0.2)


def fx_puffs(cv, puffs):
    """Small puff of glitter kicked up at every landing."""
    fy = FLOOR - BAND_Y0
    for k, age, v in puffs:
        if k >= 6 or age < 0:
            continue
        n = int(np.clip(v / 38 * NP_, 4, NP_))
        fade = max(0.0, 1 - age / 20) ** 1.3
        for j in range(n):
            sp = (4.0 + 0.42 * v) * PUFF["sp"][k, j]
            ang = PUFF["ang"][k, j]
            d = sp * 5.5 * (1 - math.exp(-age / 5.5))            # drag
            x = CX + PUFF["side"][k, j] * (RS * 0.72 + d * math.cos(ang))
            y = fy - d * math.sin(ang) * 1.5 + 0.10 * age * age
            col = PINKW * (1 - PUFF["tint"][k, j]) + LILAC * PUFF["tint"][k, j]
            add_glow(cv, x, y, PUFF["sz"][k, j], col * 2.2 * fade)
            if PUFF["star"][k, j]:
                sparkle(cv, x, y, 5, 0.6 * fade * math.sin(min(age / 5, 1) * math.pi) , col)


_brng = np.random.default_rng(5)
NB = 150
BUR = dict(ang=_brng.uniform(0, TAU, NB), sp=_brng.uniform(0.15, 1.0, NB) ** 0.7, sz=_brng.uniform(1.2, 2.8, NB),
           tint=_brng.uniform(0, 1, NB), ph=_brng.uniform(0, TAU, NB), fr=_brng.uniform(0.5, 1.1, NB),
           star=_brng.uniform(0, 1, NB) < 0.16, life=_brng.uniform(0.6, 1.0, NB), sway=_brng.uniform(0, TAU, NB))


def fx_burst(cv, age, oy):
    """The candy pops into pink glitter that billows out, drifts down and fades."""
    T = N_OUTRO * 0.5
    for j in range(NB):
        d = 330 * BUR["sp"][j] * (1 - math.exp(-age / 6.5))
        x = CX + d * math.cos(BUR["ang"][j]) + 7 * math.sin(0.18 * age + BUR["sway"][j])
        y = oy - d * math.sin(BUR["ang"][j]) * 0.92 + 0.050 * age * age + 1.2 * age
        fade = max(0.0, 1 - age / (T * 0.92 * BUR["life"][j])) ** 1.4
        tw = 0.55 + 0.45 * math.sin(BUR["fr"][j] * age + BUR["ph"][j])
        t3 = BUR["tint"][j]
        col = (PINKW * (1 - t3 / 0.6) + ROSE * (t3 / 0.6)) if t3 < 0.6 else (ROSE * (1 - t3) + LILAC * t3)
        add_glow(cv, x, y, BUR["sz"][j], col * 2.6 * fade * tw)
        if BUR["star"][j]:
            sparkle(cv, x, y, 6, 0.8 * fade * tw ** 3, PINKW)
    add_glow(cv, CX, oy, 60 + 8 * age, (ROSE * 0.5 + PINKW * 0.3) * 0.9 * math.exp(-age / 2.5))


class Words:
    """'Candy' + smaller 'OS' in ONE open-source script font (shared baseline, pearl fill)."""

    def __init__(self, path, size=126, os_scale=0.66, gap=30):
        from PIL import ImageDraw, ImageFont
        f = ImageFont.truetype(str(path), size)
        fo = ImageFont.truetype(str(path), int(size * os_scale))
        bb, bo = f.getbbox("Candy"), fo.getbbox("OS")
        wc = bb[2] - bb[0]
        total = wc + gap + bo[2] - bo[0]
        x0 = int(W / 2 - total / 2)
        self.h = 320
        self.top = RA.WORD_BASE - 220
        base = RA.WORD_BASE - self.top
        im = Image.new("L", (W, self.h), 0)
        d = ImageDraw.Draw(im)
        d.text((x0 - bb[0], base), "Candy", font=f, fill=255, anchor="ls")
        d.text((x0 + wc + gap - bo[0], base), "OS", font=fo, fill=255, anchor="ls")
        self.mask = np.asarray(im, np.float32) / 255
        cols = np.nonzero(self.mask.max(0) > 0)[0]
        self.xl, self.xr = cols.min(), cols.max()
        yy = np.linspace(0, 1, self.h, dtype=np.float32)[:, None, None]
        g = np.clip((yy - 0.36) / 0.36, 0, 1)
        self.fill = CREAMW * (1 - g) + LILAC * g * 0.9

    def draw(self, canvas, top_off, s):
        if s["word"] <= 0:
            return
        xs = np.arange(W, dtype=np.float32)
        span = self.xr - self.xl
        wipe = sstep(-0.12, 0.0, s["wwipe"] - (xs - self.xl) / span * 0.88) if s["wwipe"] < 1 else 1.0
        sh = np.exp(-(((xs - self.xl) / span - s["sheen"]) / 0.07) ** 2)
        layer = (self.mask * (s["word"] * wipe))[..., None] * self.fill * 0.85 * (1 + 0.9 * sh)[None, :, None]
        y = int(round(self.top - top_off + s["wrise"]))
        canvas[y:y + self.h] += layer


WFONT = None
SPARKS = [(-262, -170, 7, 0.0, 1, PINKW), (238, -232, 6, 0.35, 2, LILAC), (300, 110, 5, 0.6, 1, ROSE),
          (-250, 120, 6, 0.15, 2, LILAC), (60, -300, 4, 0.8, 1, PINKW)]
_W = None


def frame(part, i):
    global _W
    if _W is None:
        _W = Words(WFONT)
    s = state(part, i)
    out = np.zeros((H, W, 3), np.uint8)
    if s["expo"] <= 0:
        return out
    bh = BAND_Y1 - BAND_Y0
    cv = np.zeros((bh, W, 3), np.float32)
    ocy = CY - BAND_Y0
    dust(cv, s["u"], s["dust"])
    # object centre on screen
    oy_s = ocy - s["lift"]
    yy, xx = np.mgrid[0:bh, 0:W].astype(np.float32)
    rr = np.sqrt((xx - CX) ** 2 + ((yy - oy_s) * 1.05) ** 2)
    pres = s["vis"] * min(1.0, (s["a1"] - s["a0"]) / (A1 - A0)) ** 0.5 * min(1.0, s["rs"] + 0.3) * s["scale"] ** 0.5
    halo = (np.exp(-(rr / (330 * K)) ** 2) * 0.05 + np.exp(-(rr / (190 * K)) ** 2) * 0.03) * s["breath"] * pres
    cv += halo[..., None] * (0.6 * VIOLET + 0.4 * ROSE)
    # contact glow pool on the floor
    mm = float(sstep(0.5, 1.0, s["m"]))
    if mm > 0:
        hgt = max(s["lift"], 0)
        fy = FLOOR - BAND_Y0 + 6
        sxp = 1 / math.sqrt(s["sy"])
        pool = np.exp(-((xx - CX) / (120 * K * sxp)) ** 2 - ((yy - fy) / 13) ** 2)
        k = mm * math.exp(-hgt / 90) * (0.35 + 1.4 * s["flash"]) * s["scale"]
        cv += (pool * k * 0.35)[..., None] * (0.5 * ROSE + 0.5 * VIOLET)
    # trace in a box centred on the rest position, shifted rows follow lift
    by0 = int(round(oy_s)) - HB
    if s["vis"] > 0:
        glass, emis = trace(s, (0.0, 0.0))
    else:
        glass = emis = np.zeros((2 * HB, 2 * HB, 3), np.float32)
    pad = lambda a: np.pad(a, ((PAD, PAD), (PAD, PAD), (0, 0)))
    big = np.zeros((bh + 2 * (HB + PAD), W + 2 * (HB + PAD), 3), np.float32)
    oy0, ox0 = HB + PAD, HB + PAD
    by, bx = by0 - PAD + oy0, int(CX) - HB - PAD + ox0
    reg = np.zeros((2 * (HB + PAD), 2 * (HB + PAD), 3), np.float32)
    reg += blur(pad(emis), 34 * K) * 1.4 * s["breath"]
    lum = glass.max(-1, keepdims=True)
    hot = pad(glass * np.clip(lum - 0.85, 0, None) / (lum + 1e-4))
    reg += blur(hot, 10, 2) * 0.9 + blur(hot, 40) * 0.6
    gl = pad(glass)
    mask = gl.max(-1) > 0
    big[oy0:oy0 + bh, ox0:ox0 + W] = cv
    sub = big[by:by + reg.shape[0], bx:bx + reg.shape[1]]
    sub += reg
    sub[mask] = gl[mask] + reg[mask] * 0.35
    cv = big[oy0:oy0 + bh, ox0:ox0 + W]
    Rm = rotm(s)
    for kind, k in s["heads"]:
        if k <= 0 or s["vis"] <= 0:
            continue
        p = Rm @ np.array([R_ARC * math.cos(s["a1"]), R_ARC * math.sin(s["a1"]), 0])
        add_glow(cv, CX + p[0], oy_s - p[1], 16, PINKW * 1.2 * k)
        add_glow(cv, CX + p[0], oy_s - p[1], 55 * K, ROSE * 0.25 * k)
    if s["glow"] > 0:
        add_glow(cv, CX, oy_s, 14, PINKW * 1.3 * s["glow"])
        add_glow(cv, CX, oy_s, 50, ROSE * 0.3 * s["glow"])
    if s["drop"] is not None:
        fx_drop(cv, s["drop"])
    if s["splash"] is not None:
        fx_splash(cv, s["splash"])
    if s["wrap"] is not None:
        fx_wrap(cv, s["wrap"], oy_s)
    if s["puffs"]:
        fx_puffs(cv, s["puffs"])
    if s["burst"] is not None:
        fx_burst(cv, s["burst"], oy_s)
    w = TAU * s["u"]
    for (sx_, sy_, sz, ph, fr, col) in SPARKS:
        tw = max(0.0, math.sin(fr * w + TAU * ph)) ** 6
        sparkle(cv, CX + K * sx_, ocy + K * sy_, sz, 0.5 * tw * s["spark"], col)
    _W.draw(cv, BAND_Y0, s)
    cv *= s["expo"]
    srgb = tonemap(cv)
    srgb = np.where(srgb <= 0.0031308, srgb * 12.92, 1.055 * np.power(srgb, 1 / 2.4) - 0.055) * 255
    srgb += np.tile(BAYER, (bh // 4 + 1, W // 4))[:bh, :, None]
    srgb = np.where(srgb < 0.5, 0, srgb)
    out[BAND_Y0:BAND_Y1] = np.clip(np.round(srgb), 0, 255).astype(np.uint8)
    return out


def encode(args):
    RA.frame = frame
    return RA.encode(args)


def init(wfont):
    global WFONT
    WFONT = wfont


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--wordmark-font", type=Path,
                    default=Path(__file__).resolve().parent / "font" / "Pacifico-Regular.ttf",
                    help="OFL script font used for the whole 'Candy OS' lockup")
    ap.add_argument("--jobs", type=int, default=32)
    ap.add_argument("--only")
    a = ap.parse_args()
    init(a.wordmark_font)
    if a.only:
        for k, spec in enumerate(a.only.split(",")):
            p, i = map(int, spec.split(":"))
            Image.fromarray(frame(p, i)).save(a.out.with_name(f"{a.out.stem}_{p}_{i:03d}.png"))
        return
    jobs = [(0, i) for i in range(N_INTRO)] + [(1, i) for i in range(N_LOOP)] + [(2, i) for i in range(N_OUTRO)]
    res = {}
    with ProcessPoolExecutor(max_workers=a.jobs, initializer=init, initargs=(a.wordmark_font,)) as ex:
        for part, i, data in ex.map(encode, jobs):
            res[(part, i)] = data
    desc = f"{W} {H} {FPS}\np 1 0 part0\np 0 0 part1\nc 1 0 part2\n"
    tmp = a.out.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        def add(name, data):
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED
            z.writestr(zi, data)
        add("desc.txt", desc.encode())
        for (part, i), data in sorted(res.items()):
            add(f"part{part}/{i:04d}.png", data)
    tmp.replace(a.out)
    print(f"wrote {a.out} ({a.out.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
