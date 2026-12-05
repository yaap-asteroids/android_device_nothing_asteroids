#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 The CandyOS Project
# SPDX-License-Identifier: Apache-2.0
"""Procedural renderer for the CandyOS boot animation and logo.

The mark is a glossy hard-candy orb: a sphere carrying a six-arm swirl that
is mapped in 3D around a tilted spin axis, lit by a warm key light, a large
soft-box reflection, a cool teal rim light and a subtle subsurface glow. The
texture rotates under fixed lighting, so the motion reads as real depth.

Parts (30 fps, 1080x2392, true black background):
  part0  intro, played once: a glint flares and the orb springs out of it
         while its spin decelerates into the loop speed; the wordmark wipes in.
  part1  loop (2.5 s): one swirl symmetry period (60 degrees) with a ~1%
         breathing scale + halo, lighting orbiting a few degrees, two-depth
         twinkling glints, a glass-floor reflection and a pearlescent sheen
         across the wordmark. Every term is periodic, so frame N wraps to
         frame 0 exactly like any adjacent pair.
  part2  outro ('c', always completes, 1.4 s): the wordmark shimmers and
         dissolves, a strip light glides over the orb as it swells and spins
         up, the glints swirl inward, and the orb collapses into a four-point
         star with a faint ring, bloom and lingering dust, ending on black.

Wordmark font (--wordmark-font): the shipped animation uses "Cream Cake"
(Cream Cake.otf, regular) by Ef Studio for the script "Candy"; "OS" is set in
Roboto Flex. Source: https://www.dafont.com/cream-cake.font
(designer: https://efstudiotype.com/cream-cake-new-bold-script-font/).
License as shipped: "This font is for PERSONAL USE ONLY and requires a license
for commercial use" (see https://efstudiotype.com/license/). The font file is
deliberately not committed; without it the renderer falls back to the Roboto
Flex wordmark.

Requirements: python3, numpy, Pillow (with raqm + libimagequant), and the
Roboto Flex variable font from external/roboto-flex-fonts.

Usage:
  render_bootanimation.py --out bootanimation-candy.zip \\
      --wordmark-font 'Cream Cake.otf' [--logo-dir DIR]
"""
import argparse
import io
import math
import os
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageFont

W, H, FPS = 1080, 2392, 30
HERE = Path(__file__).resolve().parent
FONT_REL = "external/roboto-flex-fonts/RobotoFlex-Regular.ttf"
FONT = next((t / FONT_REL for t in (HERE.parents[3], Path(os.environ.get("ANDROID_BUILD_TOP", ".")))
             if (t / FONT_REL).exists()), HERE.parents[3] / FONT_REL)

# Layout
ORB_R = 214                     # orb radius in px
ORB_C = (540.0, 1072.0)         # orb centre
WORD_Y = 1490                   # wordmark baseline
WORD_SIZE = 104

# Timing (frames)
N_INTRO, N_LOOP, N_OUTRO = 54, 75, 42
COLORS = 256
ARMS = 6                        # swirl arms; loop rotates by 2*pi/ARMS
OMEGA = (2 * math.pi / ARMS) / (N_LOOP / FPS)   # loop angular speed rad/s

# Palette (sRGB hex -> linear)
def lin(hexstr):
    c = np.array([int(hexstr[i:i + 2], 16) / 255 for i in (1, 3, 5)], np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)

IVORY = lin("#FBEDEE")
ROSE = lin("#FF3D7F")
CORAL = lin("#FF6A5C")
VIOLET = lin("#8A4DFF")
TEAL = lin("#3FE0D0")
WARM = lin("#FFF1E6")
HALO_A = lin("#FF3D8B")
HALO_B = lin("#7B4DFF")
TEXT = lin("#F7F3F5")


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def ease_out_cubic(t):
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def ease_in_out_cubic(t):
    t = min(max(t, 0.0), 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_in_cubic(t):
    t = min(max(t, 0.0), 1.0)
    return t ** 3


def ease_out_quint(t):
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 5


def spring(t, cycles=1.5, zeta=0.7):
    """Damped spring 0->1 over t in [0,1] with a subtle settle; exactly 1 at t>=1."""
    if t <= 0:
        return 0.0
    if t >= 1:
        return 1.0
    w = 2 * math.pi * cycles
    wd = w * math.sqrt(1 - zeta * zeta)
    x = 1 - math.exp(-zeta * w * t) * (math.cos(wd * t) + zeta * w / wd * math.sin(wd * t))
    return x + (1 - x) * smoothstep(0.75, 1.0, np.float32(t)).item()


def norm(v):
    v = np.asarray(v, np.float32)
    return v / np.linalg.norm(v)


# Orb frame of reference
AXIS = norm([0.26, 0.34, 0.90])            # spin axis, tilted up and to the right
E1 = norm(np.cross([0, 1, 0], AXIS))
E2 = np.cross(AXIS, E1)
KEY = norm([-0.55, 0.62, 0.56])
RIM = norm([0.70, -0.55, -0.20])
SOFTBOX = norm([-0.48, 0.58, 0.66])


def light_rig(rot):
    """Key light and soft box gently orbited by rot=(about z, about y) radians."""
    a, b = rot
    rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]], np.float32)
    ry = np.array([[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]], np.float32)
    m = ry @ rz
    return norm(m @ KEY), norm(m @ SOFTBOX)


def light_drift(lt):
    """A few degrees of lighting orbit, periodic in the loop phase."""
    w = 2 * math.pi * lt
    return (0.07 * math.sin(w), 0.05 * math.cos(w) - 0.05)


def render_orb(phase, size_px, light=1.0, rim=1.0, ss=3, sweep=None, rot=(0.0, 0.0), rscale=1.0):
    """Render the orb into an RGBA (premultiplied, linear) array of size_px."""
    key, softbox = light_rig(rot)
    n = size_px * ss
    r = size_px / 2.0
    radius = min(ORB_R * rscale, size_px / 2 - 1)
    ax = (np.arange(n, dtype=np.float32) + 0.5) / ss - r
    x = ax[None, :] / radius
    y = -ax[:, None] / radius
    x, y = np.broadcast_to(x, (n, n)), np.broadcast_to(y, (n, n))
    rr = x * x + y * y
    inside = rr < 1.0
    z = np.sqrt(np.clip(1.0 - rr, 0.0, 1.0))
    N = np.stack([x, y, z], -1)

    # Swirl texture in the spinning frame
    lx = N @ E1
    ly = N @ E2
    lz = N @ AXIS
    theta = np.arccos(np.clip(lz, -1, 1))
    phi = np.arctan2(ly, lx)
    twist = 2.35
    u = (phi - phase + twist * theta) * (ARMS / (2 * math.pi))
    f = u - np.floor(u)
    tri = np.abs(f - 0.5) * 2.0                       # 0 stripe centre .. 1 gap centre
    guy, gux = np.gradient(u)
    guy -= np.round(guy)                                # remove atan2 wrap jumps
    gux -= np.round(gux)
    du = np.hypot(gux, guy) + 1e-4                      # per-sample derivative
    du = np.minimum(du, 0.5)
    width = du * 2.0 * 1.2
    stripe = 1.0 - smoothstep(0.52 - width, 0.52 + width, tri)
    # converge to an even blend near the pole where arms collapse
    pole = smoothstep(0.04, 0.16, theta)
    stripe = stripe * pole + 0.5 * (1 - pole)

    # Stripe colour runs along the arm: coral core -> rose -> violet edge
    g = smoothstep(0.05, 1.75, theta)[..., None]
    sc = CORAL * (1 - smoothstep(0.0, 0.35, g)) + ROSE * smoothstep(0.0, 0.35, g)
    sc = sc * (1 - smoothstep(0.35, 1.0, g)) + VIOLET * smoothstep(0.35, 1.0, g)
    albedo = IVORY * (1 - stripe[..., None]) + sc * stripe[..., None]

    # Raised-stripe bump for subtle relief at arm edges
    h = smoothstep(0.30, 0.75, 1.0 - tri) * pole
    gy, gx = np.gradient(h)
    k = 1.2 * ss
    Nb = np.stack([x - k * gx, y + k * gy, z], -1)
    Nb /= np.linalg.norm(Nb, axis=-1, keepdims=True) + 1e-6
    Nb = np.where(inside[..., None], Nb, N)

    V = np.array([0, 0, 1], np.float32)
    # --- base layer (bumped candy body)
    ndl = Nb @ key
    diff = np.clip((ndl + 0.18) / 1.18, 0, 1) ** 1.6
    amb_t = (Nb[..., 1] * 0.5 + 0.5)[..., None]
    ambient = (lin("#1E1035") * (1 - amb_t) + lin("#4A2A48") * amb_t) * 0.50
    ndv_b = np.clip(Nb[..., 2], 0, 1)

    # subsurface: light bleeding through the candy towards the shadowed rim
    back = np.clip(-ndl * 0.6 + 0.4, 0, 1)
    sss = (albedo * albedo) * (back * (1 - ndv_b) ** 1.5)[..., None] * 0.65
    col = albedo * (diff[..., None] * WARM * 0.80 * light + ambient) + sss * light

    # occlusion toward the silhouette for weight (base only, coat stays bright)
    col = col * (0.45 + 0.55 * smoothstep(0.0, 0.40, ndv_b))[..., None]

    # Teal rim light from behind lower right
    rimterm = ((1 - ndv_b) ** 2.4 * np.clip(Nb[..., :2] @ norm(RIM[:2]), 0, 1))[..., None]
    col = col + rimterm * TEAL * 1.8 * rim

    # --- clear coat (perfectly smooth sphere normal over the relief)
    ndv = np.clip(N[..., 2], 0, 1)
    fres = 0.04 + 0.96 * (1 - ndv) ** 5
    Hv = norm(key + V)
    ndh = np.clip(N @ Hv, 0, 1)
    spec = ndh ** 900 * 9.0 + ndh ** 120 * 0.9 + ndh ** 18 * 0.06
    R = 2 * ndv[..., None] * N - V
    sb = R @ softbox
    # rounded soft-box window in direction space
    t1 = norm(np.cross(softbox, [0, 0, 1]))
    t2 = np.cross(t1, softbox)
    pu, pv = R @ t1, R @ t2
    se = ((np.abs(pu) / 0.62) ** 4 + (np.abs(pv) / 0.36) ** 4) ** 0.25   # rounded rect
    win = (1 - smoothstep(0.80, 1.0, se)) * (0.55 + 0.45 * smoothstep(-0.3, 0.3, pv)) * (sb > 0)
    # long strip light from below for the classic glossy lower lip
    strip_dir = norm([0.35, -0.80, 0.50])
    sd = R @ strip_dir
    strip = smoothstep(0.955, 0.985, sd) * smoothstep(0.0, 0.25, 1 - ndv) * 0.9
    env = 0.02 + 0.30 * smoothstep(-0.2, 1.0, R[..., 1]) ** 2
    coat = fres * 0.95 + 0.05
    refl = env[..., None] * WARM + strip[..., None] * (TEAL * 0.5 + HALO_A * 0.5) * 2.5
    col = col * (1 - fres[..., None] * 0.9) + (spec[..., None] * WARM + refl * coat[..., None]) * light
    col = col + (win * (1.6 + 2.0 * fres))[..., None] * WARM * light
    # faint rose bounce in the lower hemisphere of the reflection
    col = col + (smoothstep(0.0, -1.0, R[..., 1]) * fres * 0.6)[..., None] * HALO_A * light
    if sweep is not None:
        # a tall strip light gliding across the clear coat (outro)
        # lines of constant N.d with a view-facing d project to ellipses, so
        # the band bends with the sphere; feathered toward the silhouette
        d = norm([0.78, 0.30, 0.55])
        band = np.exp(-(((N @ d) - sweep) / 0.20) ** 2) * smoothstep(0.05, 0.6, ndv)
        band = band * (0.25 + 0.75 * smoothstep(-0.5, 0.7, N[..., 1]))   # brightest up top
        col = col + (band * 0.42)[..., None] * (WARM * 0.85 + HALO_A * 0.08 + TEAL * 0.07)

    alpha = inside.astype(np.float32)
    rgba = np.concatenate([col * alpha[..., None], alpha[..., None]], -1)
    rgba = rgba.reshape(size_px, ss, size_px, ss, 4).mean(axis=(1, 3))
    return rgba


def tonemap(c):
    """Soft shoulder that keeps highlights creamy instead of clipping."""
    c = np.maximum(c, 0)
    a = 2.51 * c * c + 0.03 * c
    b = 2.43 * c * c + 0.59 * c + 0.14
    return np.clip(a / b * 1.0, 0, 1)


def to_srgb8(c, rng=None):
    c = np.clip(c, 0, 1)
    s = np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)
    s = s * 255.0
    if rng is not None:
        # tiny triangular dither kills banding in the dim halo without noise
        s = s + (rng.random(s.shape[:2], dtype=np.float32) - rng.random(s.shape[:2], dtype=np.float32))[..., None] * 0.5
    return np.clip(np.round(s), 0, 255).astype(np.uint8)


# ---------------------------------------------------------------- wordmark
class Wordmark:
    """Per-glyph alpha masks for 'candy' (semibold) + 'OS' (light)."""

    SS = 4

    def __init__(self):
        def font(wght, size):
            f = ImageFont.truetype(str(FONT), size * self.SS, layout_engine=ImageFont.Layout.RAQM)
            axes = f.get_variation_axes()
            vals = [a["default"] for a in axes]
            names = [a["name"] for a in axes]
            vals[names.index(b"Weight")] = wght
            vals[names.index(b"Optical Size")] = 96
            vals[names.index(b"Width")] = 100
            f.set_variation_by_axes(vals)
            return f

        self.f_bold = font(620, WORD_SIZE)
        self.f_light = font(300, WORD_SIZE)
        tracking = -0.5 * self.SS
        pieces = [(ch, self.f_bold, False) for ch in "candy"] + [(ch, self.f_light, True) for ch in "OS"]
        x = 0.0
        layout = []
        for i, (ch, f, accent) in enumerate(pieces):
            if i == 5:
                x += 6 * self.SS               # breathing room before OS
            layout.append((ch, f, accent, x))
            x += f.getlength(ch) + tracking
        total = x - tracking
        asc = self.f_bold.getmetrics()[0]
        self.glyphs = []
        pad = 8 * self.SS
        for ch, f, accent, gx in layout:
            bbox = f.getbbox(ch, anchor="ls")
            wpx = int(bbox[2] - bbox[0]) + 2 * pad
            hpx = int(bbox[3] - bbox[1]) + 2 * pad
            img = Image.new("L", (wpx, hpx), 0)
            from PIL import ImageDraw
            ImageDraw.Draw(img).text((pad - bbox[0], pad - bbox[1]), ch, font=f, fill=255, anchor="ls")
            # position in screen px (top-left), downsampled
            sx = W / 2 - total / self.SS / 2 + (gx + bbox[0] - pad) / self.SS
            sy = WORD_Y + (bbox[1] - pad) / self.SS
            ox, oy = math.floor(sx), math.floor(sy)
            fx, fy = sx - ox, sy - oy
            # subpixel placement at SS resolution, then box downsample
            shx, shy = int(round(fx * self.SS)), int(round(fy * self.SS))
            big = Image.new("L", (wpx + self.SS * 2, hpx + self.SS * 2), 0)
            big.paste(img, (shx, shy))
            bw = (big.width // self.SS) * self.SS
            bh = (big.height // self.SS) * self.SS
            a = np.asarray(big, np.float32)[:bh, :bw] / 255.0
            a = a.reshape(bh // self.SS, self.SS, bw // self.SS, self.SS).mean(axis=(1, 3))
            self.glyphs.append(dict(ch=ch, accent=accent, x=ox, y=oy, a=a))
        self.x0 = min(g["x"] for g in self.glyphs)
        self.x1 = max(g["x"] + g["a"].shape[1] for g in self.glyphs)
        self.ox0 = min(g["x"] for g in self.glyphs if g["accent"])

    def draw(self, canvas, reveal, alpha=1.0, sheen=None, dy_all=0.0):
        """reveal(i) -> (opacity, dy). sheen: x position of light band or None."""
        for i, g in enumerate(self.glyphs):
            op, dy = reveal(i)
            op *= alpha
            if op <= 0.001:
                continue
            a = g["a"]
            hh, ww = a.shape
            yoff = dy + dy_all
            iy = int(math.floor(yoff))
            fy = yoff - iy
            # vertical subpixel shift via linear interpolation
            a2 = np.zeros((hh + 1, ww), np.float32)
            a2[:hh] += a * (1 - fy)
            a2[1:] += a * fy
            y0, x0 = g["y"] + iy, g["x"]
            xs = np.arange(x0, x0 + ww, dtype=np.float32)
            if g["accent"]:
                t = ((xs - self.ox0) / (self.x1 - self.ox0))[None, :, None]
                col = ROSE * (1 - t) + VIOLET * t
                col = col * 1.15 + 0.08
                col = np.broadcast_to(col, (hh + 1, ww, 3)).copy()
            else:
                col = np.broadcast_to(TEXT, (hh + 1, ww, 3)).copy()
            if sheen is not None:
                ys = np.arange(hh + 1, dtype=np.float32)[:, None]
                d = (xs[None, :] + ys * 0.35) - sheen
                band = np.exp(-(d / 46.0) ** 2)[..., None]
                col = col * (1 - 0.45 * band) + band * (WARM * 1.25 + ROSE * 0.25) * 0.45 + col * band * 0.25
            region = canvas[y0:y0 + hh + 1, x0:x0 + ww]
            aa = (a2 * op)[..., None]
            region[:] = region * (1 - aa) + col * aa


    # uniform interface used by frame()
    def intro(self, canvas, t):
        self.draw(canvas, intro_reveal_factory(t), sheen=sheen_x(0.0))

    def full(self, canvas, lt):
        self.draw(canvas, full_reveal, sheen=sheen_x(lt))

    def outro(self, canvas, p):
        def reveal(k):
            q = ease_in_out_cubic((p - k * 0.03) / 0.45)
            return 1 - q, 16 * q
        self.draw(canvas, reveal, sheen=sheen_x(0.0))


PEACH = lin("#FFB48E")
LAVENDER = lin("#B49BFF")


def pearl_tint(u):
    """Cyclic rose -> peach -> lavender colour; period 1 in u, works on arrays."""
    u = np.asarray(u, np.float32) % 1.0
    w = [np.clip(1 - np.abs(((u - c + 0.5) % 1.0) - 0.5) * 3, 0, 1) for c in (0.0, 1 / 3, 2 / 3)]
    w = [x * x * (3 - 2 * x) for x in w]
    tot = w[0] + w[1] + w[2]
    out = (ROSE * w[0][..., None] + PEACH * w[1][..., None] + LAVENDER * w[2][..., None]) / tot[..., None]
    return out


class ScriptWordmark:
    """Script 'Candy' (connected, rendered as one run) + small tracked 'OS'.

    Script letters overlap, so it is revealed with a soft left-to-right wipe
    and a short rise instead of per-glyph motion.
    """

    SS = 4
    PEARL = lin("#F7EFF3")

    def __init__(self, script_path):
        ss = self.SS
        f_script = ImageFont.truetype(str(script_path), 150 * ss, layout_engine=ImageFont.Layout.RAQM)
        f_os = ImageFont.truetype(str(FONT), 40 * ss, layout_engine=ImageFont.Layout.RAQM)
        axes = f_os.get_variation_axes()
        vals = [a["default"] for a in axes]
        names = [a["name"] for a in axes]
        vals[names.index(b"Weight")] = 430
        vals[names.index(b"Optical Size")] = 30
        f_os.set_variation_by_axes(vals)

        word, os_txt = "Candy", "OS"
        sb = f_script.getbbox(word, anchor="ls")
        track = 0.20 * 40 * ss
        os_w = sum(f_os.getlength(c) for c in os_txt) + track * (len(os_txt) - 1)
        gap = 19 * ss
        total = (sb[2] - sb[0]) + gap + os_w
        pad = 24 * ss
        top = min(sb[1], -f_os.getbbox("OS", anchor="ls")[3]) - pad
        bot = max(sb[3], 0) + pad
        wpx = int(total + 2 * pad)
        hpx = int(bot - top)
        # snap the layout box to whole output pixels
        wpx += (-wpx) % ss
        hpx += (-hpx) % ss
        from PIL import ImageDraw
        m_script = Image.new("L", (wpx, hpx), 0)
        m_os = Image.new("L", (wpx, hpx), 0)
        bx, by = pad - sb[0], -top
        ImageDraw.Draw(m_script).text((bx, by), word, font=f_script, fill=255, anchor="ls")
        x = pad + (sb[2] - sb[0]) + gap
        d = ImageDraw.Draw(m_os)
        for c in os_txt:
            d.text((x, by), c, font=f_os, fill=255, anchor="ls")
            x += f_os.getlength(c) + track

        def down(m):
            a = np.asarray(m, np.float32) / 255.0
            return a.reshape(hpx // ss, ss, wpx // ss, ss).mean(axis=(1, 3))
        self.a_script, self.a_os = down(m_script), down(m_os)
        # optical centring: the script's swashes sit left-heavy, nudge 4 px right
        self.x = int(round(W / 2 - wpx / ss / 2)) + 4
        self.y = int(round(WORD_Y - by / ss))
        cols = np.nonzero((self.a_script + self.a_os).max(axis=0) > 0.02)[0]
        self.x0 = self.x + int(cols[0])
        self.x1 = self.x + int(cols[-1])

    def draw(self, canvas, opacity=1.0, dy=0.0, wipe=None, sheen=None, wipe_out=None, lt=0.0):
        if opacity <= 0.001:
            return
        hh, ww = self.a_script.shape
        iy = int(math.floor(dy))
        fy = dy - iy
        xs = np.arange(self.x, self.x + ww, dtype=np.float32)
        t = np.clip((xs - self.x0) / (self.x1 - self.x0), 0, 1)[None, :, None]
        # slow pearl hue drift rose -> peach -> lavender, travelling gently
        # across the letters; periodic in the loop phase and breathing with
        # the orb glow (strongest tint when the halo peaks)
        tint = pearl_tint(lt + 0.30 * t[0, :, 0])
        amt = 0.23 + 0.04 * math.cos(2 * math.pi * lt)
        col_s = self.PEARL * (1 - amt) + tint * amt
        col_o = col_s * 0.78
        a_s = self.a_script.copy()
        a_o = self.a_os.copy()
        if wipe is not None:
            m = (1 - smoothstep(wipe - 90, wipe, xs))[None, :]
            a_s *= m
            a_o *= m
        if wipe_out is not None:
            m = smoothstep(wipe_out - 120, wipe_out, xs)[None, :]
            a_s *= m
            a_o *= m
        col = np.broadcast_to(col_s, (hh, ww, 3)) * (a_s / np.maximum(a_s + a_o, 1e-6))[..., None] + \
            np.broadcast_to(col_o, (hh, ww, 3)) * (a_o / np.maximum(a_s + a_o, 1e-6))[..., None]
        a = np.clip(a_s + a_o, 0, 1)
        if sheen is not None:
            ys = np.arange(hh, dtype=np.float32)[:, None]
            dd = (xs[None, :] + ys * 0.35) - sheen
            band = np.exp(-(dd / 62.0) ** 2)[..., None]
            # pearlescent: rose leading edge, warm white core, violet/teal tail
            k = np.tanh(dd / 40.0)[..., None]
            pearl = WARM * 1.15 + ROSE * 0.35 * np.clip(-k, 0, 1) + \
                (VIOLET * 0.30 + TEAL * 0.12) * np.clip(k, 0, 1)
            col = col * (1 - 0.40 * band) + band * pearl * 0.55
        a2 = np.zeros((hh + 1, ww), np.float32)
        a2[:hh] += a * (1 - fy)
        a2[1:] += a * fy
        c2 = np.zeros((hh + 1, ww, 3), np.float32)
        c2[:hh] = col
        c2[hh] = col[-1]
        region = canvas[self.y + iy:self.y + iy + hh + 1, self.x:self.x + ww]
        aa = (a2 * opacity)[..., None]
        region[:] = region * (1 - aa) + c2 * aa

    def intro(self, canvas, t):
        p = ease_out_quint((t - 0.74) / 0.85)
        rise = spring((t - 0.74) / 0.85, 2.2, 0.62)
        front = self.x0 - 10 + p * (self.x1 - self.x0 + 110)
        self.draw(canvas, ease_out_cubic((t - 0.74) / 0.45), 16 * (1 - rise), front, sheen_x(0.0),
                  lt=(t - N_INTRO / FPS) / (N_LOOP / FPS))

    def full(self, canvas, lt):
        self.draw(canvas, sheen=sheen_x(lt), lt=lt)

    def outro(self, canvas, p):
        # light shimmer passes first, then the word dissolves left to right
        sh = ease_in_out_cubic(p / 0.34)
        sheen = self.x0 - 160 + sh * (self.x1 - self.x0 + 320)
        q = ease_in_out_cubic((p - 0.16) / 0.40)
        front = self.x0 - 20 + q * (self.x1 - self.x0 + 160)
        self.draw(canvas, 1 - 0.6 * q, -8 * q, sheen=sheen, wipe_out=front if q > 0 else None,
                  lt=p * N_OUTRO / N_LOOP)


# ---------------------------------------------------------------- halo
_YY, _XX = None, None


def halo(canvas, intensity, scale=1.0, cy=None):
    """Additive coloured glow behind the orb on true black."""
    global _YY, _XX
    cx = ORB_C[0]
    cy = ORB_C[1] if cy is None else cy
    box = int(ORB_R * 1.75 * scale)
    y0, y1 = int(cy - box), int(cy + box)
    x0, x1 = max(0, int(cx - box)), min(W, int(cx + box))
    ys = np.arange(y0, y1, dtype=np.float32)[:, None] - cy
    xs = np.arange(x0, x1, dtype=np.float32)[None, :] - cx
    d = np.sqrt(xs * xs + ys * ys) / (ORB_R * scale)
    ang = np.arctan2(ys, xs)
    t = (0.5 + 0.5 * np.cos(ang + 2.4))[..., None]
    col = HALO_A * t + HALO_B * (1 - t)
    fall = np.exp(-((np.maximum(d - 0.96, 0)) / 0.26) ** 1.5) * smoothstep(0.75, 1.0, d)
    wide = np.exp(-(d / 1.15) ** 2) * 0.045
    g = (fall * 0.11 + wide) * intensity
    # fade to exactly zero well inside the box edge
    g = g * (1 - smoothstep(1.30, 1.70, d))
    canvas[y0:y1, x0:x1] += col * g[..., None]


def place_orb(canvas, rgba, scale, cy=None, alpha=1.0, reflect=1.0):
    """Composite a pre-rendered orb (premultiplied) scaled about its centre."""
    cy = ORB_C[1] if cy is None else cy
    img = rgba
    if abs(scale - 1.0) > 1e-4:
        h0 = rgba.shape[0]
        n = max(4, int(round(h0 * scale)))
        chans = [Image.fromarray(rgba[..., i].astype(np.float32), "F").resize((n, n), Image.LANCZOS)
                 for i in range(4)]
        img = np.stack([np.asarray(c) for c in chans], -1)
        img = np.clip(img, 0, None)
        img[..., 3] = np.clip(img[..., 3], 0, 1)
    n = img.shape[0]
    x0 = int(round(ORB_C[0] - n / 2))
    y0 = int(round(cy - n / 2))
    if reflect > 0:
        reflection(canvas, img, x0, y0, alpha * reflect)
    reg = canvas[y0:y0 + n, x0:x0 + n]
    a = img[..., 3:4] * alpha
    reg[:] = reg * (1 - a) + img[..., :3] * alpha


def reflection(canvas, img, x0, y0, strength):
    """Faint mirrored reflection and a soft light pool, as if on black glass."""
    n = img.shape[0]
    col_a = img[:, n // 2, 3]
    rows = np.nonzero(col_a > 0.5)[0]
    if len(rows) < 8:
        return
    top, bot = rows[0], rows[-1]
    rad = (bot - top) / 2.0
    yb = y0 + bot + 1                       # mirror line just under the orb
    L = int(min(0.30 * (bot - top), 84))
    gap = max(2, int(rad * 0.03))
    src = img[max(0, bot - gap - L):bot - gap + 1][::-1][:L]
    d = np.arange(src.shape[0], dtype=np.float32)
    fade = (0.13 * (1 - d / L) ** 2.4 * strength)[:, None, None]
    canvas[yb:yb + src.shape[0], x0:x0 + n] += src[..., :3] * fade
    # elliptical pool of coloured light right under the orb
    cx = x0 + n / 2
    pw, ph = rad * 0.78, rad * 0.09
    py = yb + ph * 0.6
    ys = np.arange(int(py - 4 * ph), int(py + 4 * ph) + 1, dtype=np.float32)
    xs = np.arange(int(cx - 1.6 * pw), int(cx + 1.6 * pw) + 1, dtype=np.float32)
    e = ((xs[None, :] - cx) / pw) ** 2 + ((ys[:, None] - py) / ph) ** 2
    g = np.exp(-e * 1.4) * (1 - smoothstep(2.0, 2.5, np.sqrt(e)))
    t = np.clip((xs - cx) / (2 * pw) + 0.5, 0, 1)[None, :, None]
    c = HALO_A * (1 - t) + HALO_B * t
    canvas[int(ys[0]):int(ys[0]) + len(ys), int(xs[0]):int(xs[0]) + len(xs)] += c * (g * 0.06 * strength)[..., None]


ORB_PX = 2 * ORB_R + 2
ORB_PAD = 6                  # room for the breathing scale
WORDMARK = None
WORDMARK_FONT = None     # set by --wordmark-font


def get_wordmark():
    global WORDMARK
    if WORDMARK is None:
        WORDMARK = ScriptWordmark(WORDMARK_FONT) if WORDMARK_FONT else Wordmark()
    return WORDMARK


def breath_scale(loop_t):
    """~1% orb breathing, in phase with the halo."""
    return 1.0 + 0.008 * math.cos(2 * math.pi * loop_t)


def breathe(loop_t):
    """Halo intensity over the loop; loop_t in [0,1)."""
    return 0.80 + 0.20 * math.cos(2 * math.pi * loop_t)


def sheen_x(loop_t):
    wm = get_wordmark()
    # sweep during the middle of the loop, parked off-glyph otherwise
    s = smoothstep(0.30, 0.78, np.float32(loop_t))
    return float(wm.x0 - 160 + s * (wm.x1 - wm.x0 + 320))


def intro_reveal_factory(t):
    """Staggered glyph rise for intro time t (seconds)."""
    def reveal(i):
        start = 0.80 + i * 0.05
        p = ease_out_cubic((t - start) / 0.50)
        return p, (1 - p) * 26.0
    return reveal


def full_reveal(i):
    return 1.0, 0.0


def intro_phase(t):
    """Spin decelerates into loop speed, landing exactly on phase 0 at T_in."""
    T_in = N_INTRO / FPS
    return OMEGA * (t - T_in) - 2.2 * (1 - min(t, T_in) / T_in) ** 3


OUTRO_COLLAPSE = 0.74          # outro progress at which the orb becomes the star


def outro_phase(t):
    """Keeps loop speed at t=0, then an eased spin-up into the collapse."""
    tc = OUTRO_COLLAPSE * N_OUTRO / FPS
    return OMEGA * t + 4.0 * (min(t, tc) / tc) ** 3


def orb_blurred(phase_fn, t, **kw):
    """Render the orb with a 180-degree shutter of rotational motion blur."""
    dt = 0.5 / FPS
    p0, p1 = phase_fn(t - dt / 2), phase_fn(t + dt / 2)
    blur_px = abs(p1 - p0) * ORB_R
    n = int(min(12, max(1, math.ceil(blur_px / 0.75))))
    acc = None
    for k in range(n):
        ph = p0 + (p1 - p0) * ((k + 0.5) / n) if n > 1 else phase_fn(t)
        o = render_orb(ph, ORB_PX + 2 * ORB_PAD, **kw)
        acc = o if acc is None else acc + o
    return acc / n


def ease_out_back(t, k=1.25):
    t = min(max(t, 0.0), 1.0)
    return 1 + (k + 1) * (t - 1) ** 3 + k * (t - 1) ** 2


def sparkle(canvas, cx, cy, size, intensity):
    """Additive four-point glint: the orb is born from it and returns to it."""
    if intensity <= 1e-3 or size <= 0.5:
        return
    r = int(size * 1.2) + 4
    y0, x0 = int(cy) - r, int(cx) - r
    ys = np.arange(y0, y0 + 2 * r, dtype=np.float32)[:, None] - cy
    xs = np.arange(x0, x0 + 2 * r, dtype=np.float32)[None, :] - cx
    thin = max(1.2, size * 0.035)
    rays = (np.exp(-(ys / thin) ** 2) * np.exp(-np.abs(xs) / (size * 0.32)) +
            np.exp(-(xs / thin) ** 2) * np.exp(-np.abs(ys) / (size * 0.32)))
    core = np.exp(-(xs * xs + ys * ys) / (size * 0.10) ** 2)
    glow = np.exp(-(xs * xs + ys * ys) / (size * 0.45) ** 2) * 0.35
    fade = 1 - smoothstep(r * 0.75, r * 0.98, np.sqrt(xs * xs + ys * ys))
    col = (rays + core * 1.5)[..., None] * WARM + glow[..., None] * (HALO_A * 0.6 + HALO_B * 0.4)
    canvas[y0:y0 + 2 * r, x0:x0 + 2 * r] += col * (fade * intensity)[..., None]


# Ambient glints: a dozen tiny rose->violet twinkles drifting around the orb.
# Every motion term is periodic in the loop phase, so part1 wraps exactly.
_GLINTS = []
_rs = np.random.default_rng(7)


def _make_glints(count, near):
    out = []
    angles = np.linspace(0, 2 * math.pi, count + 1)[:-1] + _rs.uniform(-0.25, 0.25, count) + (0.0 if near else 0.21)
    for a in angles:
        deg = math.degrees(a) % 360
        if 222 < deg < 318:              # keep clear of the reflection and wordmark
            a += math.radians(96 if deg > 270 else -96)
        out.append(dict(
            ang=a, near=near,
            rad=ORB_R * (_rs.uniform(1.22, 1.78) if near else _rs.uniform(1.10, 1.95)),
            size=_rs.uniform(7.5, 12.5) if near else _rs.uniform(3.5, 6.5),
            peak=_rs.uniform(0.40, 0.70) if near else _rs.uniform(0.18, 0.38),
            hue=_rs.uniform(0, 1), tw=int(_rs.integers(1, 4)), ph=_rs.uniform(0, 1),
            tww=_rs.uniform(0.10, 0.28), dr=(_rs.uniform(14, 24) if near else _rs.uniform(5, 9)),
            par=(0.09 if near else 0.035), dph=_rs.uniform(0, 1)))
    return out


_GLINTS = _make_glints(9, False) + _make_glints(7, True)     # far layer first


def glint(canvas, cx, cy, size, intensity, col):
    """Tiny soft four-point glint with a dot core."""
    r = int(size * 2.2) + 3
    y0, x0 = int(cy) - r, int(cx) - r
    ys = np.arange(y0, y0 + 2 * r, dtype=np.float32)[:, None] - cy
    xs = np.arange(x0, x0 + 2 * r, dtype=np.float32)[None, :] - cx
    rays = (np.exp(-(ys / 0.9) ** 2) * np.exp(-np.abs(xs) / (size * 0.45)) +
            np.exp(-(xs / 0.9) ** 2) * np.exp(-np.abs(ys) / (size * 0.45)))
    d2 = xs * xs + ys * ys
    core = np.exp(-d2 / (size * 0.22) ** 2) + 0.25 * np.exp(-d2 / (size * 0.7) ** 2)
    fade = 1 - smoothstep(r * 0.7, r * 0.98, np.sqrt(d2))
    tint = col * 1.1 + WARM * 0.12
    canvas[y0:y0 + 2 * r, x0:x0 + 2 * r] += tint * ((rays * 0.8 + core) * fade * intensity)[..., None]


def glints(canvas, lt, opacity, cy=None, converge=0.0):
    """lt: loop phase (any real; period 1). opacity: global 0..1.
    converge: 0..1 swirls the glints inward onto the orb centre (outro)."""
    if opacity <= 1e-3:
        return
    cy = ORB_C[1] if cy is None else cy
    for g in _GLINTS:
        w = 2 * math.pi * (lt + g["dph"])
        # two depths: the near layer sways further (parallax) and reads bigger
        a = g["ang"] + g["par"] * math.sin(2 * math.pi * lt + g["near"] * 0.8) + 1.9 * converge ** 1.5
        rr = (g["rad"] + g["dr"] * 0.5 * math.sin(w + 1.3)) * (1 - converge ** 1.7)
        x = ORB_C[0] + rr * math.cos(a) + g["dr"] * 0.4 * math.cos(w) * (1 - converge)
        y = cy - rr * math.sin(a)
        # irregular twinkle: narrow periodic pulses of varied rate and width
        d = (g["tw"] * lt + g["ph"]) % 1.0 - 0.5
        tw = math.exp(-(d / g["tww"]) ** 2)
        col = HALO_A * (1 - g["hue"]) + HALO_B * g["hue"]
        glint(canvas, x, y, g["size"] * (0.7 + 0.3 * tw), g["peak"] * tw * opacity, col)


def ring(canvas, radius, width, intensity):
    """Thin additive light ring centred on the orb (outro burst)."""
    if intensity <= 1e-3:
        return
    box = int(radius + 6 * width + 4)
    cx, cy = ORB_C
    y0, x0 = int(cy - box), int(cx - box)
    ys = np.arange(y0, y0 + 2 * box, dtype=np.float32)[:, None] - cy
    xs = np.arange(x0, x0 + 2 * box, dtype=np.float32)[None, :] - cx
    d = np.sqrt(xs * xs + ys * ys)
    t = (0.5 + 0.5 * np.cos(np.arctan2(ys, xs) + 2.4))[..., None]
    col = (HALO_A * t + HALO_B * (1 - t)) * 0.8 + WARM * 0.25
    canvas[y0:y0 + 2 * box, x0:x0 + 2 * box] += col * (np.exp(-((d - radius) / width) ** 2) * intensity)[..., None]


def bloom(canvas, intensity):
    """Wide soft light burst around the collapse point."""
    if intensity <= 1e-3:
        return
    box = int(ORB_R * 1.9)
    cx, cy = ORB_C
    y0, x0 = int(cy - box), int(cx - box)
    ys = np.arange(y0, y0 + 2 * box, dtype=np.float32)[:, None] - cy
    xs = np.arange(x0, x0 + 2 * box, dtype=np.float32)[None, :] - cx
    d = np.sqrt(xs * xs + ys * ys) / ORB_R
    g = np.exp(-(d / 0.55) ** 2) + 0.25 * np.exp(-(d / 1.1) ** 2)
    g = g * (1 - smoothstep(1.5, 1.9, d))
    col = WARM * 0.5 + HALO_A * 0.3 + HALO_B * 0.2
    canvas[y0:y0 + 2 * box, x0:x0 + 2 * box] += col * (g * intensity)[..., None]


_DUST = [(a, r, sz, h) for a, r, sz, h in zip(_rs.uniform(0, 2 * math.pi, 18), _rs.uniform(0.35, 1.0, 18),
                                             _rs.uniform(2.0, 4.5, 18), _rs.uniform(0, 1, 18))]


def dust(canvas, q, opacity):
    """Faint sparkle dust drifting out of the collapse; the last thing to fade."""
    if opacity <= 1e-3:
        return
    for a, r, sz, h in _DUST:
        rr = ORB_R * (0.15 + 1.25 * r * ease_out_cubic(q))
        x = ORB_C[0] + rr * math.cos(a + 0.4 * q)
        y = ORB_C[1] - rr * math.sin(a + 0.4 * q) - 18 * q
        tw = 0.6 + 0.4 * math.sin(11 * q + 7 * h)
        glint(canvas, x, y, sz, 0.55 * opacity * tw, HALO_A * (1 - h) + HALO_B * h)


def frame(part, i):
    canvas = np.zeros((H, W, 3), np.float32)
    wm = get_wordmark()
    if part == 0:
        t = i / FPS
        # a glint flares, the orb blooms out of it with a gentle overshoot
        sp = math.sin(math.pi * min(max(t / 0.50, 0.0), 1.0)) ** 1.5
        lt = (t - N_INTRO / FPS) / (N_LOOP / FPS)      # continues into the loop
        scale = max(0.02, spring((t - 0.08) / 1.25, 1.45, 0.62))
        light = ease_in_out_cubic((t - 0.10) / 0.95)
        rim = ease_out_cubic((t - 0.05) / 0.55)
        alpha = ease_out_cubic((t - 0.08) / 0.25)
        halo(canvas, breathe(lt) * ease_in_out_cubic((t - 0.30) / 1.0), max(scale, 0.3))
        if alpha > 0:
            orb = orb_blurred(intro_phase, t, light=0.35 + 0.65 * light, rim=rim,
                              rot=light_drift(lt), rscale=breath_scale(lt))
            place_orb(canvas, orb, scale, alpha=alpha, reflect=ease_in_out_cubic((t - 0.3) / 0.9))
        sparkle(canvas, ORB_C[0], ORB_C[1], 150 + 120 * sp, 1.6 * sp)
        glints(canvas, (t - N_INTRO / FPS) / (N_LOOP / FPS), ease_in_out_cubic((t - 1.0) / 0.76))
        wm.intro(canvas, t)
    elif part == 1:
        lt = i / N_LOOP
        halo(canvas, breathe(lt))
        place_orb(canvas, orb_blurred(lambda t: OMEGA * t, i / FPS, rot=light_drift(lt),
                                      rscale=breath_scale(lt)), 1.0)
        glints(canvas, lt, 1.0)
        wm.full(canvas, lt)
    else:
        # starts one frame after loop frame 0 so a completed loop flows on
        t = (i + 1) / FPS
        p = t / (N_OUTRO / FPS)
        pc = OUTRO_COLLAPSE
        # wordmark: shimmer pass, then a soft dissolve (leads the orb)
        wm.outro(canvas, p)
        # orb: gentle swell while a strip light glides across, then collapse
        swell = 0.045 * ease_in_out_cubic(p / 0.42)
        shrink = ease_in_cubic((p - 0.40) / (pc - 0.40))
        scale = (1.0 + swell) * (1 - shrink)
        light = 1.0 + 0.6 * shrink
        sweep = -1.15 + 2.3 * ease_in_out_cubic((p - 0.06) / 0.46) if p < 0.54 else None
        lt = t / (N_LOOP / FPS)
        halo(canvas, breathe(lt) * (1 + 0.35 * shrink) * (1 - smoothstep(pc - 0.04, pc + 0.10, p)),
             max(scale, 0.3))
        if scale > 0.015:
            orb = orb_blurred(outro_phase, t, light=light, sweep=sweep, rot=light_drift(lt),
                              rscale=breath_scale(lt))
            place_orb(canvas, orb, scale, alpha=min(1.0, scale / 0.06))
        # glints swirl inward and are absorbed just before the collapse
        conv = ease_in_out_cubic((p - 0.18) / (pc - 0.18))
        glints(canvas, t / (N_LOOP / FPS), 1 - smoothstep(0.80, 1.0, conv), converge=conv)
        # collapse: four-point star + thin expanding ring + soft bloom
        q = (p - pc) / (1 - pc)
        if q > -0.12:
            star = math.exp(-((q - 0.10) / 0.16) ** 2) if q < 0.10 else \
                (1 - smoothstep(0.10, 0.85, q)) ** 1.6
            sparkle(canvas, ORB_C[0], ORB_C[1], 110 + 140 * star, 1.3 * star)
            if q > 0:
                ring(canvas, ORB_R * (0.25 + 1.35 * ease_out_cubic(q / 0.9)), 1.6 + 2.5 * q,
                     0.30 * (1 - smoothstep(0.0, 0.8, q)) ** 1.5 * smoothstep(0.0, 0.06, q))
                bloom(canvas, 0.22 * (1 - smoothstep(0.0, 0.75, q)) * smoothstep(-0.05, 0.05, q))
                dust(canvas, q, (1 - smoothstep(0.55, 1.0, q)) * smoothstep(0.0, 0.15, q))
    return to_srgb8(tonemap(canvas))


def encode(args):
    part, i = args
    img = Image.fromarray(frame(part, i), "RGB")
    # libimagequant palette + its error diffusion: visually lossless at phone
    # pixel density and ~3x smaller than truecolour; black stays exact black.
    src = np.asarray(img, np.int16)
    q = img.quantize(COLORS, method=Image.Quantize.LIBIMAGEQUANT)
    # libimagequant's diffusion occasionally leaves stray bright pixels in dim
    # gradients; snap any pixel far from its source to the nearest entry.
    pal = np.array(q.getpalette()[:3 * COLORS], np.int16).reshape(-1, 3)
    idx = np.asarray(q).copy()
    bad = np.abs(pal[idx] - src).max(-1) > 40
    if bad.any():
        idx[bad] = np.asarray(img.quantize(palette=q, dither=Image.Dither.NONE))[bad]
        palette = q.getpalette()
        q = Image.fromarray(idx.astype(np.uint8), "P")
        q.putpalette(palette)
    img = q
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return part, i, buf.getvalue()


def render_logo(out_dir, size=2048):
    out_dir.mkdir(parents=True, exist_ok=True)
    scale = size / ORB_PX
    global ORB_R
    old = ORB_R
    ORB_R = (size - 2) / 2
    orb = render_orb(0.0, size, ss=2)
    ORB_R = old
    rgb = tonemap(orb[..., :3] / np.maximum(orb[..., 3:4], 1e-6))
    a = orb[..., 3]
    srgb = to_srgb8(rgb)
    rgba = np.dstack([srgb, np.round(a * 255).astype(np.uint8)])
    Image.fromarray(rgba, "RGBA").save(out_dir / "candyos_logo.png", optimize=True)
    write_svg(out_dir / "candyos_logo.svg")


def write_svg(path):
    """Flat vector rendition of the mark (front pole view) with gloss overlays."""
    arms = []
    twist = 2.35
    steps = 120
    for k in range(ARMS):
        base = 2 * math.pi * k / ARMS
        half = math.pi / ARMS * 1.04
        pts_a, pts_b = [], []
        for s in range(steps + 1):
            th = (math.pi / 2) * s / steps
            rr = math.sin(th) * 100
            for sign, pts in ((-1, pts_a), (1, pts_b)):
                ph = base + sign * half / 2 - twist * th
                pts.append((100 + rr * math.cos(ph), 100 - rr * math.sin(ph)))
        for sign, pts in ((-1, pts_a), (1, pts_b)):    # run past the clip circle
            ph = base + sign * half / 2 - twist * math.pi / 2
            pts.append((100 + 130 * math.cos(ph), 100 - 130 * math.sin(ph)))
        poly = pts_a + pts_b[::-1]
        d = "M" + " L".join(f"{x:.2f},{y:.2f}" for x, y in poly) + "Z"
        arms.append(f'<path d="{d}" fill="url(#arm)"/>')
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200" width="1024" height="1024">
  <defs>
    <radialGradient id="arm" cx="100" cy="100" r="100" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#FF6A5C"/>
      <stop offset="0.45" stop-color="#FF3D7F"/>
      <stop offset="1" stop-color="#8A4DFF"/>
    </radialGradient>
    <radialGradient id="shade" cx="72" cy="66" r="150" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#000" stop-opacity="0"/>
      <stop offset="0.55" stop-color="#000" stop-opacity="0.05"/>
      <stop offset="1" stop-color="#1A0B2E" stop-opacity="0.65"/>
    </radialGradient>
    <linearGradient id="rim" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0.6" stop-color="#3FE0D0" stop-opacity="0"/>
      <stop offset="1" stop-color="#3FE0D0" stop-opacity="0.8"/>
    </linearGradient>
    <linearGradient id="win" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#FFFFFF" stop-opacity="0.85"/>
      <stop offset="1" stop-color="#FFFFFF" stop-opacity="0.05"/>
    </linearGradient>
    <clipPath id="c"><circle cx="100" cy="100" r="100"/></clipPath>
  </defs>
  <g clip-path="url(#c)">
    <circle cx="100" cy="100" r="100" fill="#FFF4F1"/>
    {"".join(arms)}
    <circle cx="100" cy="100" r="100" fill="url(#shade)"/>
    <circle cx="100" cy="100" r="98.5" fill="none" stroke="url(#rim)" stroke-width="3"/>
    <ellipse cx="66" cy="50" rx="34" ry="18" transform="rotate(-38 66 50)" fill="url(#win)"/>
    <circle cx="74" cy="64" r="4" fill="#FFFFFF" opacity="0.9"/>
  </g>
</svg>
'''
    path.write_text(svg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--frames-dir", type=Path, help="also dump PNG frames here")
    ap.add_argument("--logo-dir", type=Path)
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--only", help="debug: part:frame, writes a single PNG to --out")
    ap.add_argument("--wordmark-font", type=Path,
                    help="script face for 'Candy' (shipped build: Cream Cake.otf, see header); "
                         "falls back to the Roboto Flex wordmark when missing")
    args = ap.parse_args()

    global WORDMARK_FONT
    if args.wordmark_font:
        if args.wordmark_font.exists():
            WORDMARK_FONT = args.wordmark_font
        else:
            print(f"warning: {args.wordmark_font} not found, using the Roboto Flex wordmark", file=sys.stderr)

    if not FONT.exists():
        sys.exit(f"font not found: {FONT} (run from the source tree or set ANDROID_BUILD_TOP)")
    if args.only:
        p, i = map(int, args.only.split(":"))
        Image.fromarray(frame(p, i), "RGB").save(args.out)
        return
    if args.logo_dir:
        render_logo(args.logo_dir)

    jobs = [(0, i) for i in range(N_INTRO)] + [(1, i) for i in range(N_LOOP)] + \
           [(2, i) for i in range(N_OUTRO)]
    results = {}
    with ProcessPoolExecutor(max_workers=min(args.jobs, 96)) as ex:
        for part, i, data in ex.map(encode, jobs, chunksize=2):
            results[(part, i)] = data
    desc = f"{W} {H} {FPS}\np 1 0 part0\np 0 0 part1\nc 1 0 part2\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        def add(name, data):
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED
            z.writestr(zi, data)
        add("desc.txt", desc.encode())
        for (part, i), data in sorted(results.items()):
            add(f"part{part}/{i:04d}.png", data)
            if args.frames_dir:
                d = args.frames_dir / f"part{part}"
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{i:04d}.png").write_bytes(data)
    tmp.replace(args.out)
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
