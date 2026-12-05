#!/usr/bin/env python3
"""CandyOS boot animation -- style 2 ("liquid candy-glass C").

A tapered glass tube bent into a "C" monogram is sphere-traced per frame in
numpy: front-surface Fresnel reflection of a procedural studio environment,
refraction through the body (interior march -> real thickness, Beer-Lambert
absorption in a rose->violet candy tint), per-channel exit refraction for a
touch of dispersion, a teal Fresnel rim, sharp specular glints, luminous
sub-surface glow, bloom and a breathing halo.

  part0 (intro)  liquid light writes the C stroke, swells into glass, wordmark
  part1 (loop)   gentle figure-8 sway, light pulse travelling through the glass,
                 breathing glow, twinkles, wordmark sheen -- all periodic
  part2 (outro)  glass turns to light, stroke retracts to a point, fades to black

Usage: render_alt.py --out bootanimation-candy-alt.zip --creamcake "Cream Cake.otf"
       [--roboto RobotoFlex-Regular.ttf] [--jobs 16] [--only part:frame out.png]
"""
import argparse
import io
import math
import os
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter, zoom

W, H, FPS = 1080, 2392, 30
N_INTRO, N_LOOP, N_OUTRO = 66, 90, 36
COLORS = 256

CX, CY = 540.0, 1030.0          # monogram centre (screen px)
HB = 300                        # half size of the traced box
SS = 2                          # supersampling per axis
R_ARC = 168.0                   # centre-line radius of the C
R_TUBE = 64.0                   # max tube radius
A0, A1 = math.radians(42), math.radians(318)   # stroke start/end angles (gap opens right)
WORD_BASE = 1440                # wordmark baseline
BAND_Y0, BAND_Y1 = 520, 1580
PAD = 170                       # glow padding around the traced box    # rows that may contain anything non-black

ROBOTO = None
BAYER = (np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32) + 0.5) / 16 - 0.5
DITHER_AMP = 1.0
CREAM = None


def hexlin(h):
    c = np.array([int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)], np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


ROSE = hexlin("#FF5C8A")
CORAL = hexlin("#FF8A80")
VIOLET = hexlin("#8B5CFF")
LILAC = hexlin("#C9A7FF")
TEAL = hexlin("#4FE3D6")
CREAMW = hexlin("#FFF3F6")
PINKW = hexlin("#FFD6E4")


def sstep(a, b, x):
    t = np.clip((np.asarray(x, np.float32) - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def ease_io(t):
    t = min(max(t, 0.0), 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out_back(t, k=1.4):
    t = min(max(t, 0.0), 1.0)
    return 1 + (k + 1) * (t - 1) ** 3 + k * (t - 1) ** 2


# --------------------------------------------------------------- animation state
def state(part, i):
    """All animation parameters for one frame. Loop clock u is continuous
    through intro (negative) -> loop [0,1) -> outro (>=1 == 0), so every
    periodic term joins seamlessly; transient offsets vanish with zero slope."""
    s = dict(a0=A0, a1=A1, rs=1.0, lum=0.0, head=0.0, expo=1.0, word=1.0,
             wrise=0.0, wwipe=1.0, dyaw=0.0, dpitch=0.0, spark=1.0, heads=())
    if part == 0:
        t = i / (N_INTRO - 1)
        u = (i - N_INTRO) / N_LOOP
        k = 1 - t
        span = ease_io((t - 0.03) / 0.55)
        s["a1"] = A0 + max(span, 0.004) * (A1 - A0)
        s["rs"] = 0.30 + 0.70 * ease_out_back((t - 0.04) / 0.72)
        s["head"] = 1 - sstep(0.45, 0.8, t)
        s["lum"] = float(1 - sstep(0.30, 0.88, t))
        s["expo"] = float(sstep(0.0, 0.14, t))
        s["dyaw"] = -0.95 * k ** 3
        s["dpitch"] = 0.40 * k ** 3
        s["word"] = float(sstep(0.56, 0.92, t))
        s["wrise"] = 26 * (1 - ease_io((t - 0.56) / 0.44))
        s["wwipe"] = float(np.clip((t - 0.52) / 0.42, 0, 1))
        s["spark"] = float(sstep(0.7, 1.0, t))
        s["heads"] = ((s["a1"], 1.6 * float(s["head"]) * (0.3 + 0.7 * sstep(0.0, 0.08, t))),)
    elif part == 2:
        p = (i + 1) / N_OUTRO
        u = 1.0 + i / N_LOOP
        s["word"] = float(1 - sstep(0.0, 0.42, p))
        s["wrise"] = -14 * ease_io(p / 0.42)
        s["lum"] = float(sstep(0.0, 0.45, p))
        k = ease_io((p - 0.18) / 0.62)
        half = (A1 - A0) / 2
        mid = (A0 + A1) / 2
        s["a0"], s["a1"] = mid - half * (1 - k) - 0.002, mid + half * (1 - k) + 0.002
        s["rs"] = 1 - 0.55 * k
        s["expo"] = float(1 - sstep(0.5, 1.0, p)) if p < 1 else 0.0
        s["dyaw"] = 0.35 * p ** 3
        s["spark"] = float(1 - sstep(0.0, 0.5, p))
        hk = float(sstep(0.1, 0.4, p)) * 1.4
        s["heads"] = ((s["a0"], hk), (s["a1"], hk))
    else:
        u = i / N_LOOP
    w = 2 * math.pi * u
    s["u"] = u
    s["yaw"] = 0.22 * math.sin(w) + s["dyaw"]
    s["pitch"] = 0.09 * math.sin(2 * w) + 0.05 + s["dpitch"]
    s["roll"] = 0.035 * math.sin(w + 0.7)
    s["band"] = -0.4 + 1.8 * (u % 1.0)           # light pulse position along stroke
    s["breath"] = 1 + 0.18 * math.cos(w)
    s["sheen"] = -0.3 + 1.6 * (u % 1.0)          # wordmark sheen position
    return s


# --------------------------------------------------------------- geometry
def radius_at(th, s):
    base = 0.70 + 0.30 * (1 - np.cos(th)) / 2      # thick at the back, tapered terminals
    r = R_TUBE * s["rs"] * base
    if s["head"] > 0:
        r = r * (1 + 0.28 * s["head"] * np.exp(-((th - s["a1"]) / 0.22) ** 2))
    return r


def sdf(x, y, z, s):
    a0, a1 = s["a0"], s["a1"]
    phi = np.mod(np.arctan2(y, x), 2 * np.pi)
    e = []
    for a in (a0, a1):
        ex, ey = R_ARC * math.cos(a), R_ARC * math.sin(a)
        e.append(np.sqrt((x - ex) ** 2 + (y - ey) ** 2 + z * z) - radius_at(np.float32(a), s))
    th = np.where((phi >= a0) & (phi <= a1), phi, np.where(e[0] < e[1], a0, a1)).astype(np.float32)
    dx, dy = x - R_ARC * np.cos(th), y - R_ARC * np.sin(th)
    dist = np.sqrt(dx * dx + dy * dy + z * z) + 1e-6
    return dist - radius_at(th, s), th, dx / dist, dy / dist, z / dist


def rot(s):
    cy, sy = math.cos(s["yaw"]), math.sin(s["yaw"])
    cp, sp = math.cos(s["pitch"]), math.sin(s["pitch"])
    cr, sr = math.cos(s["roll"]), math.sin(s["roll"])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
    Rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
    return (Rz @ Rx @ Ry).astype(np.float32)        # object -> camera


# --------------------------------------------------------------- environment
def env(x, y, z):
    """Procedural studio, camera space (camera looks down -z)."""
    def lobe(cx, cy, cz, a, b):
        n = math.sqrt(cx * cx + cy * cy + cz * cz)
        return sstep(a, b, (x * cx + y * cy + z * cz) / n)
    o = np.zeros(x.shape + (3,), np.float32)
    o += 0.012 * VIOLET
    o += (3.0 * lobe(-0.50, 0.62, 0.60, 0.84, 0.95))[..., None] * CREAMW       # key softbox
    strip = sstep(0.07, 0.015, np.abs(x - 0.66)) * sstep(-0.55, -0.1, y) * sstep(0.85, 0.4, y) * (z > 0.2)
    o += (1.5 * strip)[..., None] * PINKW                                          # tall strip right
    hz = sstep(0.55, 0.0, np.abs(z))
    o += (1.6 * sstep(0.25, 0.9, x) * hz)[..., None] * TEAL                        # teal rim right
    o += (1.3 * sstep(0.25, 0.9, -x) * hz)[..., None] * ROSE                       # rose rim left
    o += (1.0 * sstep(0.35, 0.95, y) * hz)[..., None] * LILAC                       # lilac top rim
    back = sstep(0.05, -0.7, z)
    g = np.clip((y + 1) / 2, 0, 1)[..., None]
    o += (0.55 * back)[..., None] * (ROSE * (1 - g) * 1.1 + VIOLET * g)             # coloured backdrop
    o += (2.4 * back * sstep(0.10, 0.02, np.abs(y + 0.15)))[..., None] * PINKW       # bright band behind
    o += (2.6 * lobe(0.45, -0.25, -0.86, 0.93, 0.99))[..., None] * TEAL            # caustic spots
    o += (3.0 * lobe(-0.35, 0.40, -0.85, 0.93, 0.99))[..., None] * CORAL
    o += (2.0 * lobe(0.10, 0.75, -0.65, 0.92, 0.99))[..., None] * LILAC
    o += (0.25 * sstep(-0.3, -0.9, y))[..., None] * VIOLET                         # floor bounce
    return o


def refract(ix, iy, iz, nx, ny, nz, eta):
    c = -(ix * nx + iy * ny + iz * nz)
    k = 1 - eta * eta * (1 - c * c)
    tir = k < 0
    sk = np.sqrt(np.maximum(k, 0))
    tx = eta * ix + (eta * c - sk) * nx
    ty = eta * iy + (eta * c - sk) * ny
    tz = eta * iz + (eta * c - sk) * nz
    # TIR -> mirror
    rx, ry, rz = ix + 2 * c * nx, iy + 2 * c * ny, iz + 2 * c * nz
    return np.where(tir, rx, tx), np.where(tir, ry, ty), np.where(tir, rz, tz), tir


# --------------------------------------------------------------- tracer
def trace(s):
    """Return linear RGB (2HB x 2HB x 3) of the glass at 1x, plus emissive part."""
    n = 2 * HB * SS
    g = (np.arange(n, dtype=np.float32) + 0.5) / SS - HB
    X, Y = np.meshgrid(g, -g)                       # camera space, y up
    Rm = rot(s)
    RT = Rm.T
    out = np.zeros((n, n, 3), np.float32)
    emis_out = np.zeros((n, n, 3), np.float32)
    bound = R_ARC + R_TUBE * 1.35 * max(s["rs"], 0.5) + 4
    sel = (X * X + Y * Y) < bound * bound
    px, py = X[sel], Y[sel]
    pz0 = np.sqrt(np.maximum(bound * bound - px * px - py * py, 0))
    # ray: origin (px,py,pz0), dir (0,0,-1) in camera space -> object space
    ox = RT[0, 0] * px + RT[0, 1] * py + RT[0, 2] * pz0
    oy = RT[1, 0] * px + RT[1, 1] * py + RT[1, 2] * pz0
    oz = RT[2, 0] * px + RT[2, 1] * py + RT[2, 2] * pz0
    dx, dy, dz = -RT[0, 2], -RT[1, 2], -RT[2, 2]
    tmax = 2 * pz0
    t = np.zeros_like(px)
    idx = np.arange(px.size)
    hit = np.zeros(px.size, bool)
    act = idx
    for step in range(64):
        if act.size == 0:
            break
        tt = t[act]
        d = sdf(ox[act] + tt * dx, oy[act] + tt * dy, oz[act] + tt * dz, s)[0]
        h = d < 0.15
        hit[act[h]] = True
        tt = tt + np.maximum(d * 0.85, 0.08)
        t[act] = tt
        keep = (~h) & (tt < tmax[act])
        act = act[keep]
    hi = idx[hit]
    th_ = t[hi]
    qx, qy, qz = ox[hi] + th_ * dx, oy[hi] + th_ * dy, oz[hi] + th_ * dz
    _, th, nx, ny, nz = sdf(qx, qy, qz, s)
    # arc parameter 0..1 along the full stroke
    sp = np.clip((th - A0) / (A1 - A0), 0, 1)

    def to_cam(ax, ay, az):
        return (Rm[0, 0] * ax + Rm[0, 1] * ay + Rm[0, 2] * az,
                Rm[1, 0] * ax + Rm[1, 1] * ay + Rm[1, 2] * az,
                Rm[2, 0] * ax + Rm[2, 1] * ay + Rm[2, 2] * az)

    cnx, cny, cnz = to_cam(nx, ny, nz)
    cosv = np.clip(cnz, 0, 1)                      # view dir is (0,0,-1)
    F = 0.045 + 0.955 * (1 - cosv) ** 5
    # reflection (camera space): r = v - 2(v.n)n, v=(0,0,-1)
    rx, ry, rz = 2 * cnz * cnx, 2 * cnz * cny, -1 + 2 * cnz * cnz
    refl = env(rx, ry, rz)
    spec = (14 * np.clip((-0.50 * rx + 0.62 * ry + 0.60 * rz) / 0.9988, 0, 1) ** 260
            + 5 * np.clip((0.62 * rx + 0.10 * ry + 0.78 * rz) / 1.0, 0, 1) ** 1400)
    # refraction into the body (object space)
    ix, iy, iz = np.full_like(nx, dx), np.full_like(nx, dy), np.full_like(nx, dz)
    tx, ty, tz, _ = refract(ix, iy, iz, nx, ny, nz, 1 / 1.47)
    bx, by, bz = qx - nx * 0.6, qy - ny * 0.6, qz - nz * 0.6
    L = np.zeros_like(bx)
    act = np.arange(bx.size)
    for step in range(40):
        if act.size == 0:
            break
        ll = L[act]
        d = -sdf(bx[act] + ll * tx[act], by[act] + ll * ty[act], bz[act] + ll * tz[act], s)[0]
        done = d < 0.2
        L[act] = ll + np.maximum(d * 0.9, 0.4)
        act = act[~done]
    ex, ey, ez = bx + L * tx, by + L * ty, bz + L * tz
    _, eth, enx, eny, enz = sdf(ex, ey, ez, s)
    trans = np.zeros(nx.shape + (3,), np.float32)
    for c, eta in enumerate((1.44, 1.47, 1.505)):    # dispersion
        ox2, oy2, oz2, tir = refract(tx, ty, tz, -enx, -eny, -enz, eta)
        cx2, cy2, cz2 = to_cam(ox2, oy2, oz2)
        e = env(cx2, cy2, cz2)[:, c]
        trans[:, c] = np.where(tir, 0.45, 1.0) * e
    # candy tint along the stroke: rose -> violet, Beer-Lambert absorption
    tint = (1 - sp)[:, None] * np.array([1.0, 0.32, 0.52], np.float32) + \
        sp[:, None] * np.array([0.58, 0.26, 1.0], np.float32)
    thick = np.clip(L, 0, 4 * R_TUBE)
    absorb = tint ** (thick / 48.0)[:, None]
    body = trans * absorb
    # luminous sub-surface glow (+ travelling light pulse + intro/outro liquid light)
    glowc = (1 - sp)[:, None] * ROSE + sp[:, None] * VIOLET
    band = np.exp(-((sp - s["band"]) / 0.09) ** 2)
    sss = (thick / (2 * R_TUBE))[:, None]
    emis = glowc * sss * (0.06 + 0.60 * band[:, None]) * s["breath"]
    emis += (s["lum"] * (0.30 + 0.95 * sss)) * (0.35 * glowc + 0.65 * PINKW * (0.5 + 0.5 * band[:, None]))
    rim = (1 - cosv) ** 3
    col = F[:, None] * refl + (1 - F)[:, None] * (body * (1 - 0.6 * s["lum"]) + emis) \
        + spec[:, None] * CREAMW + (0.85 * rim * (0.5 + 0.4 * (cnx > 0)))[:, None] * TEAL
    flat = out.reshape(-1, 3)
    sel_idx = np.flatnonzero(sel)[hi]
    flat[sel_idx] = col
    emis_out.reshape(-1, 3)[sel_idx] = emis
    out = out.reshape(2 * HB, SS, 2 * HB, SS, 3).mean((1, 3))
    emis_out = emis_out.reshape(2 * HB, SS, 2 * HB, SS, 3).mean((1, 3))
    return out, emis_out, Rm


# --------------------------------------------------------------- 2D layers
def blur(img, sigma, down=4):
    small = img[::down, ::down]
    b = gaussian_filter(small, (sigma / down, sigma / down, 0), mode="constant")
    up = zoom(b, (img.shape[0] / b.shape[0], img.shape[1] / b.shape[1], 1), order=1)
    return up[:img.shape[0], :img.shape[1]]


def add_glow(canvas, x, y, sigma, col):
    hh, ww = canvas.shape[:2]
    r = int(4 * sigma)
    x0, x1 = max(int(x) - r, 0), min(int(x) + r + 1, ww)
    y0, y1 = max(int(y) - r, 0), min(int(y) + r + 1, hh)
    if x0 >= x1 or y0 >= y1:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    g = np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma * sigma))
    canvas[y0:y1, x0:x1] += g[..., None] * col


def sparkle(canvas, x, y, size, inten, col):
    if inten <= 1e-3:
        return
    r = int(size * 3)
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32)
    xx -= x - int(x)
    yy -= y - int(y)
    star = (np.exp(-xx ** 2 / 1.2) * np.exp(-np.abs(yy) / (size * 0.55)) +
            np.exp(-yy ** 2 / 1.2) * np.exp(-np.abs(xx) / (size * 0.55)) +
            0.8 * np.exp(-(xx ** 2 + yy ** 2) / (size * 0.5) ** 2))
    y0, x0 = int(y) - r, int(x) - r
    canvas[y0:y0 + 2 * r + 1, x0:x0 + 2 * r + 1] += (inten * star)[..., None] * col


SPARKS = [(-262, -170, 7, 0.0, 1, PINKW), (238, -232, 6, 0.35, 2, LILAC), (300, 120, 5, 0.6, 1, ROSE),
          (-220, 235, 6, 0.15, 2, LILAC), (60, -300, 4, 0.8, 1, PINKW), (-330, 40, 4, 0.5, 2, ROSE)]


class Words:
    def __init__(self):
        size = 150
        f = ImageFont.truetype(str(CREAM), size)
        bb = f.getbbox("Candy")
        wc, hc = bb[2] - bb[0], bb[3] - bb[1]
        fo = ImageFont.truetype(str(ROBOTO), 50)
        try:
            fo.set_variation_by_axes([fo.get_variation_axes()[i]["default"] if a.get("name") != b"Weight"
                                      and a.get("name") != "Weight" else 460
                                      for i, a in enumerate(fo.get_variation_axes())])
        except Exception:
            pass
        track = 12
        ow = sum(fo.getbbox(ch)[2] for ch in "OS") + track
        gap = 22
        total = wc + gap + ow
        x0 = int(W / 2 - total / 2)
        self.h = 300
        self.top = WORD_BASE - 220
        im = Image.new("L", (W, self.h), 0)
        d = ImageDraw.Draw(im)
        base = WORD_BASE - self.top
        d.text((x0 - bb[0], base), "Candy", font=f, fill=255, anchor="ls")
        self.candy = np.asarray(im, np.float32) / 255
        im2 = Image.new("L", (W, self.h), 0)
        d2 = ImageDraw.Draw(im2)
        x = x0 + wc + gap
        for ch in "OS":
            d2.text((x, base), ch, font=fo, fill=255, anchor="ls")
            x += fo.getbbox(ch)[2] + track
        self.os = np.asarray(im2, np.float32) / 255
        cols = np.nonzero((self.candy + self.os).max(0) > 0)[0]
        self.xl, self.xr = cols.min(), cols.max()
        yy = np.linspace(0, 1, self.h, dtype=np.float32)[:, None, None]
        g = np.clip((yy - 0.35) / 0.4, 0, 1)
        self.fill = CREAMW * (1 - g) + LILAC * g * 0.9 + PINKW * 0.0

    def draw(self, canvas, top_off, s):
        if s["word"] <= 0:
            return
        xs = np.arange(W, dtype=np.float32)
        span = self.xr - self.xl
        wipe = sstep(-0.12, 0.0, s["wwipe"] - (xs - self.xl) / span * 0.88) if s["wwipe"] < 1 else 1.0
        sh = np.exp(-(((xs - self.xl) / span - s["sheen"]) / 0.07) ** 2)
        a = s["word"] * wipe
        cand = self.candy * a
        osm = self.os * a
        layer = cand[..., None] * self.fill * 0.85 * (1 + 0.9 * sh)[None, :, None] + \
            osm[..., None] * LILAC * 0.55
        y = int(round(self.top - top_off + s["wrise"]))
        y0 = max(y, 0)
        canvas[y0:y + self.h] += layer[y0 - y:]


_WORDS = None


def tonemap(c):
    c = np.maximum(c, 0)
    return np.clip((2.51 * c * c + 0.03 * c) / (2.43 * c * c + 0.59 * c + 0.14), 0, 1)


def frame(part, i):
    global _WORDS
    if _WORDS is None:
        _WORDS = Words()
    s = state(part, i)
    out = np.zeros((H, W, 3), np.uint8)
    if s["expo"] <= 0:
        return out
    bh = BAND_Y1 - BAND_Y0
    cv = np.zeros((bh, W, 3), np.float32)
    ocy = CY - BAND_Y0
    # breathing halo
    yy, xx = np.mgrid[0:bh, 0:W].astype(np.float32)
    rr = np.sqrt((xx - CX) ** 2 + ((yy - ocy) * 1.05) ** 2)
    presence = max(0.0, min(1.0, (s["a1"] - s["a0"]) / (A1 - A0))) ** 0.5 * min(1.0, s["rs"] + 0.3)
    halo = (np.exp(-(rr / 330) ** 2) * 0.050 + np.exp(-(rr / 190) ** 2) * 0.03) * s["breath"] * presence
    cv += halo[..., None] * (0.6 * VIOLET + 0.4 * ROSE)
    glass, emis, Rm = trace(s)
    pad = lambda a: np.pad(a, ((PAD, PAD), (PAD, PAD), (0, 0)))
    y0, x0 = int(ocy - HB - PAD), int(CX - HB - PAD)
    reg = cv[y0:y0 + 2 * (HB + PAD), x0:x0 + 2 * (HB + PAD)]
    # soft caustic glow from the luminous body + bloom from highlights
    reg += blur(pad(emis), 34) * 1.4 * s["breath"]
    lum = glass.max(-1, keepdims=True)
    hot = pad(glass * np.clip(lum - 0.85, 0, None) / (lum + 1e-4))
    reg += blur(hot, 10, 2) * 0.9 + blur(hot, 40) * 0.6
    gl = pad(glass)
    mask = (gl.max(-1) > 0)[..., None]
    reg[:] = np.where(mask, gl + reg * 0.35, reg)
    # liquid-light heads
    for a, k in s["heads"]:
        if k <= 0:
            continue
        p = Rm @ np.array([R_ARC * math.cos(a), R_ARC * math.sin(a), 0], np.float32)
        hx, hy = CX + p[0], ocy - p[1]
        add_glow(cv, hx, hy, 16, PINKW * 1.2 * k)
        add_glow(cv, hx, hy, 55, ROSE * 0.25 * k)
    # twinkles
    w = 2 * math.pi * s["u"]
    for (sx, sy, sz, ph, fr, col) in SPARKS:
        tw = max(0.0, math.sin(fr * w + 2 * math.pi * ph)) ** 6
        sparkle(cv, CX + sx, ocy + sy, sz, 0.55 * tw * s["spark"], col)
    _WORDS.draw(cv, BAND_Y0, s)
    cv *= s["expo"]
    srgb = tonemap(cv)
    srgb = np.where(srgb <= 0.0031308, srgb * 12.92, 1.055 * np.power(srgb, 1 / 2.4) - 0.055) * 255
    # ordered (Bayer 4x4) dither: breaks halo banding but stays deflate-friendly
    srgb += np.tile(BAYER, (srgb.shape[0] // 4 + 1, W // 4))[:srgb.shape[0], :, None] * DITHER_AMP
    srgb = np.where(srgb < 0.5, 0, srgb)            # keep the void exactly black
    out[BAND_Y0:BAND_Y1] = np.clip(np.round(srgb), 0, 255).astype(np.uint8)
    return out


def encode(args):
    part, i = args
    rgb = frame(part, i)
    img = Image.fromarray(rgb, "RGB")
    if rgb.max() == 0:
        q = Image.new("P", (W, H), 0)
        q.putpalette([0, 0, 0] * 256)
    else:
        # libimagequant palette, plain nearest remap (no error diffusion: the
        # ordered dither already in the frame survives and compresses ~2x better)
        pq = img.quantize(COLORS, method=Image.Quantize.LIBIMAGEQUANT)
        pal = np.array(pq.getpalette()[:3 * COLORS], np.int16).reshape(-1, 3)
        black = rgb.max(-1) == 0
        bl = np.flatnonzero((pal == 0).all(-1))
        if bl.size == 0:                    # guarantee an exact-black entry
            used = np.bincount(np.asarray(pq).ravel(), minlength=COLORS)
            pal[int(np.argmin(used))] = 0
        pimg = Image.new("P", (1, 1))
        pimg.putpalette(pal.astype(np.uint8).ravel().tolist())
        idx = np.asarray(img.quantize(palette=pimg, dither=Image.Dither.NONE)).copy()
        idx[black] = int(np.flatnonzero((pal == 0).all(-1))[0])
        q = Image.fromarray(idx.astype(np.uint8), "P")
        q.putpalette(pal.astype(np.uint8).ravel().tolist())
    buf = io.BytesIO()
    q.save(buf, "PNG", optimize=True)
    return part, i, buf.getvalue()


def init(cream, roboto):
    global CREAM, ROBOTO
    CREAM, ROBOTO = cream, roboto


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--creamcake", type=Path, required=True)
    ap.add_argument("--roboto", type=Path,
                    default=Path("/serverhive3/fruitzail/aosp/external/roboto-flex-fonts/RobotoFlex-Regular.ttf"))
    ap.add_argument("--jobs", type=int, default=16)
    ap.add_argument("--only", help="debug: part:frame -> single PNG at --out")
    a = ap.parse_args()
    init(a.creamcake, a.roboto)
    if a.only:
        p, i = map(int, a.only.split(":"))
        Image.fromarray(frame(p, i)).save(a.out)
        return
    jobs = [(0, i) for i in range(N_INTRO)] + [(1, i) for i in range(N_LOOP)] + [(2, i) for i in range(N_OUTRO)]
    res = {}
    with ProcessPoolExecutor(max_workers=a.jobs, initializer=init, initargs=(a.creamcake, a.roboto)) as ex:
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
