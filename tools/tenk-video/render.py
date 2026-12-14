"""TENK - audio-reactive generative pixel/glitch video (vertical 1080x1920).

    python3 analyze.py song.wav features.npz
    python3 render.py features.npz --audio song.mp3 --out tenk.mp4
    python3 render.py features.npz --sheet sheet.png --frames 258,300,944   # stills

The song is the score: section changes pick the engine + palette, 808 impacts
fire shockwaves / melts / creatures, the bass waveform bends the raster, and
the amount of treble sets how fine the pixels are allowed to get.
"""
import argparse
import subprocess
import sys
import time
from collections import deque

import numpy as np
from PIL import Image

from lib import (ACCENT, H, PAL, W, bayer, fit, grid, hash_u32, jpeg_bend, lum, mosh, psort, ramp, remap, rgb_split,
                 rnd, shock, sprite_bits, stride, tear, up, vnoise, wobble)
from scenes import Bits, Brain, Curtain, Plasma, Totem, Tunnel, Wall, ticker_mask, title_mask

FPS = 30
BPM = 168.0
T0 = 0.022                       # first downbeat in the file
SPB = 60.0 / BPM * FPS           # frames per beat (10.71)
SECTIONS = [("INTRO", 0, 24), ("A1", 24, 88), ("B1", 88, 152), ("A2", 152, 184), ("B2", 184, 216),
            ("A3", 216, 248), ("B3", 248, 280), ("C", 280, 344), ("A4", 344, 408), ("OUT", 408, 470)]
FX = {  # per-section glitch mix
    "INTRO": dict(scell=6, mosh=0.00, sort=0.5, wob=0.5, split=0.6, tear=0.5, storm=0.3, dust=0.0),
    "A1":    dict(scell=4, mosh=0.00, sort=1.0, wob=0.6, split=1.0, tear=0.5, storm=0.4, dust=0.7),
    "B1":    dict(scell=5, mosh=0.80, sort=0.35, wob=0.8, split=0.7, tear=0.8, storm=0.7, dust=0.5),
    "A2":    dict(scell=5, mosh=0.00, sort=0.8, wob=0.5, split=1.0, tear=0.7, storm=0.6, dust=0.3),
    "B2":    dict(scell=4, mosh=0.45, sort=0.25, wob=0.6, split=0.8, tear=0.7, storm=0.6, dust=0.4),
    "A3":    dict(scell=4, mosh=0.00, sort=0.9, wob=0.5, split=1.0, tear=0.5, storm=0.4, dust=0.2),
    "B3":    dict(scell=5, mosh=0.50, sort=0.5, wob=0.9, split=0.8, tear=1.0, storm=0.8, dust=0.4),
    "C":     dict(scell=5, mosh=0.55, sort=0.3, wob=1.3, split=1.0, tear=1.2, storm=1.2, dust=0.2),
    "A4":    dict(scell=4, mosh=0.15, sort=1.0, wob=0.6, split=1.0, tear=1.0, storm=0.9, dust=0.5),
    "OUT":   dict(scell=10, mosh=0.55, sort=0.6, wob=1.0, split=0.6, tear=0.5, storm=0.4, dust=0.0),
}


ENCODE = ["-vf", "scale=1080:1920:flags=neighbor:out_color_matrix=bt709:out_range=tv,format=yuv420p",
          "-c:v", "libx264", "-profile:v", "high", "-level", "4.2", "-g", "60",
          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def configure(bpm, t0, sections):
    """Point the shared driver at another song: tempo, first downbeat (s) and section map (name, beat0, beat1)."""
    global BPM, T0, SPB
    BPM, T0, SPB = float(bpm), float(t0), 60.0 / bpm * FPS
    SECTIONS[:] = sections


def frame_of_beat(b):
    return int(round((T0 + b * 60.0 / BPM) * FPS))


def decay(x, k):
    y = np.zeros_like(x)
    v = 0.0
    for i, s in enumerate(x):
        v = max(float(s), v * k)
        y[i] = v
    return y


class Globals:
    def __init__(self, path):
        F = np.load(path)
        self.F = F
        self.N = N = int(F["n"])
        self.beat = ((np.arange(N) + 0.5) / FPS - T0) * BPM / 60.0
        self.spec = F["spec"].astype(np.float32)
        self.cum = np.cumsum(self.spec, 0)
        sm = np.zeros_like(self.spec)                 # peak-hold spectrum for equaliser-style visuals
        v = np.zeros(self.spec.shape[1], np.float32)
        for i in range(N):
            v = np.maximum(self.spec[i], v * 0.86)
            sm[i] = v
        self.spec_s = sm
        self.loud = F["loud"]
        self.cum_loud = np.cumsum(self.loud)
        self.wave_lp = F["wave_lp"].astype(np.float32)
        self.wave = F["wave"].astype(np.float32)
        self.env = {k: F["env_" + k] for k in ("sub", "bass", "lowmid", "mid", "high", "air")}
        self.drop = F["drop"]
        self.pk = decay(np.clip(F["on_kick"], 0, 1.2), 0.70)
        self.ps = decay(np.clip(F["on_snare"], 0, 1.2), 0.62)
        self.ph = decay(np.clip(F["on_hat"], 0, 1.2), 0.50)
        ks = F["ev_kick"]
        strong = np.zeros(N, np.int64)
        for fr, h in ks:
            if h > 0.7:
                strong[int(fr)] += 1
        self.kick_idx = np.cumsum(strong)

        self.sec_start = [frame_of_beat(b0) for _, b0, _ in SECTIONS]
        self.sec_idx = np.zeros(N, np.int64)
        for i, s in enumerate(self.sec_start):
            self.sec_idx[s:] = i

        # impacts: detected 808 hits, snapped onto section cuts when they coincide
        imp = {}
        for fr, h in F["impacts"]:
            fr = int(fr)
            for s in self.sec_start[1:]:
                if abs(fr - s) <= 5:
                    fr = s
            imp[fr] = max(imp.get(fr, 0), float(h))
        for s in self.sec_start[1:]:
            imp[s] = max(imp.get(s, 0), 0.7)
        frames = sorted(imp)
        keep = []
        for f in frames:
            if keep and f - keep[-1] < 6:
                if imp[f] > imp[keep[-1]]:
                    keep[-1] = f
                continue
            keep.append(f)
        self.imp_frames = np.array(keep)
        self.imp_h = np.array([imp[f] for f in keep])
        self.imp_age = np.full(N, 9999, np.int64)
        self.imp_idx = np.zeros(N, np.int64)
        self.imp_str = np.zeros(N, np.float32)
        for i, f in enumerate(keep):
            end = keep[i + 1] if i + 1 < len(keep) else N
            self.imp_age[f:end] = np.arange(end - f)
            self.imp_idx[f:end] = i + 1
            self.imp_str[f:end] = min(1.0, 0.45 + imp[f] * 0.75)


class Ctx:
    pass


def make_ctx(G, n, fx=None):
    c = Ctx()
    c.G, c.n, c.t = G, n, n / FPS
    c.beat = float(G.beat[n])
    c.si = int(G.sec_idx[n])
    c.sec, c.b0, c.b1 = SECTIONS[c.si]
    c.lb = max(0.0, c.beat - c.b0)
    c.len = c.b1 - c.b0
    c.fx = (fx or FX)[c.sec]
    c.kick, c.snare, c.hat = float(G.pk[n]), float(G.ps[n]), float(G.ph[n])
    for k, v in G.env.items():
        setattr(c, k, float(v[n]))
    c.loud = float(G.loud[n])
    c.spec = G.spec[n]
    c.drop = float(G.drop[n])
    c.imp_age, c.imp_idx, c.imp_str = int(G.imp_age[n]), int(G.imp_idx[n]), float(G.imp_str[n])
    c.kick_idx = int(G.kick_idx[n])
    c.fill = 0.0 if c.sec in ("OUT", "INTRO") else float(np.clip((c.lb - (c.len - 4)) / 4.0, 0, 1) ** 2)
    c.down = max(0.0, 1.0 - (c.beat % 4.0) / 0.7)             # pulse on each bar line
    c.since_bar = (c.beat % 4.0) * SPB
    c.overlay = None
    c.sym = 0
    return c


class Engines:
    def __init__(self, G):
        self.totem = Totem(G)
        self.wall = Wall(G)
        self.brain = Brain(G)
        self.plasma = Plasma(G)
        self.tunnel = Tunnel(G)
        self.curtain = Curtain(G)
        self.bits = Bits(G)


def xor_mask(img, mask):
    out = img.copy()
    out[mask] = 255 - out[mask]
    return out


def assemble(mask, age, n, cell=30, span=7.0):
    """Reveal a mask block by block over `span` frames."""
    if age >= span:
        return mask
    gh, gw = grid(cell)
    show = rnd(np.arange(gh)[:, None], np.arange(gw)[None, :], 1234) < (age + 1) / span
    return mask & up(show, cell)


def collage(c, layers, seed, cell=60, rate=1.0):
    gh, gw = grid(cell)
    ep = int(c.beat * rate)
    by, bx = np.arange(gh)[:, None], np.arange(gw)[None, :]
    big = rnd(by // 2, (bx + (by // 2) * 2) // 3, seed + ep * 13)
    lone = rnd(by, bx, seed + ep * 7 + 1)
    sel = np.where(lone < 0.22, (rnd(by, bx, seed + ep + 5) * len(layers)).astype(np.int64),
                   (big * len(layers)).astype(np.int64))
    out = np.zeros((H, W, 3), np.uint8)
    for i, f in enumerate(layers):
        m = sel == i
        if m.any():
            out = np.where(up(m, cell)[:, :, None], f(), out)
    return out


# ============================================================ TIMELINE ======
def draw_scene(c, E):
    s, lb = c.sec, c.lb
    if s == "INTRO":
        P = PAL["PHOS"]
        if lb < 8:
            img = E.totem.draw(c, P, cell=60, fpr=SPB / 2, mode="center", gain=2.0, fade=0.3)
        elif lb < 16:
            img = E.totem.draw(c, P, cell=30, fpr=SPB / 4, mode="center", gain=1.9, fade=0.4)
        else:
            img = E.totem.draw(c, P, cell=12, fpr=SPB / 8, mode="center", gain=1.8, fade=0.5)
        f8, f16, f22 = frame_of_beat(8), frame_of_beat(16), frame_of_beat(22)
        if c.n >= f22:
            word = ("TENK", "T3NK", "10K", "TENK", "1OK", "T3NK")[(c.n // 2) % 6]
            c.overlay = (title_mask(word), "card")
        elif c.n >= f16:
            c.overlay = (assemble(title_mask("10K"), c.n - f16, c.n), "card")
        elif c.n >= f8:
            c.overlay = (assemble(title_mask("TENK"), c.n - f8, c.n), "card")
        return img

    if s == "A1":
        P, acc = PAL["COOL"], ACCENT["COOL"]
        ph = int(lb // 16)
        if ph == 0:
            return E.totem.draw(c, P, cell=4, mode="fall", accent=acc)
        if ph == 1:
            return E.totem.draw(c, P, cell=4, mode="center", accent=acc)
        if ph == 2:
            return E.totem.draw(c, P, cell=4, mode="fall", accent=acc, cols=3)
        return E.totem.draw(c, P, cell=2, fpr=0.5, mode="center", accent=acc)

    if s == "B1":
        P = PAL["HOT"]
        r = min(1.0, c.since_bar / 10.0)
        half = (c.beat % 4.0) - 2.0
        if half >= 0:
            r = min(r, 0.5 + min(0.5, half * SPB / 12.0))
        if lb < 32:
            return E.plasma.draw(c, P, levels=(60, 30, 15), refine=r, bands=1.7, scroll=c.t * 0.3)
        c.sym = 1 if lb < 48 else 2                    # butterfly, then mandala (applied after the mosh)
        return E.plasma.draw(c, P, levels=(60, 30, 15, 5), refine=r, bands=2.5, scroll=c.t * 0.3)

    if s == "A2":
        return E.wall.draw(c, PAL["ACID"], detail=0.35 + 0.55 * lb / c.len, accent=ACCENT["ACID"], eq=1.15)

    if s == "B2":
        return E.tunnel.draw(c, PAL["VAPOR"], accent=ACCENT["VAPOR"])

    if s == "A3":
        # after the second hit the swarm is caged inside the glyphs for two bars, then let loose
        void = ~title_mask("10K", cell=30)[::4, ::4] if 16 <= lb < 24 else None
        return E.brain.draw(c, PAL["EMBER"], accent=ACCENT["EMBER"], void=void)

    if s == "B3":
        return E.curtain.draw(c, PAL["PRISM"], accent=ACCENT["PRISM"])

    if s == "C":
        P = PAL["BRUT"]
        if lb < 32:
            return E.bits.draw(c, P)
        d = bayer(H // 4, W // 4).repeat(4, 0).repeat(4, 1) * 0.8 + 0.1
        layers = [
            lambda: E.bits.draw(c, P, seed=3),
            lambda: remap(E.wall.draw(c, PAL["MONO"], detail=0.8, eq=1.3), P, 0.5, 1.2),
            lambda: remap(E.tunnel.draw(c, PAL["MONO"]), P, d, 1.3),
            lambda: remap(E.curtain.draw(c, PAL["MONO"]), P, 0.5, 1.2),
            lambda: E.bits.draw(c, P, layout=0, seed=9),
        ]
        return collage(c, layers, 77, rate=1.0 if lb < 48 else 2.0)

    if s == "A4":
        ph = int(lb // 16)
        if ph == 0:
            return E.totem.draw(c, PAL["ROSE"], cell=2, fpr=0.5, mode="center", accent=ACCENT["ROSE"], gain=1.25)
        if ph == 1:
            return E.wall.draw(c, PAL["VAPOR"], detail=0.9, accent=ACCENT["VAPOR"], eq=1.2)
        if ph == 2:
            return E.brain.draw(c, PAL["PHOS"], accent=ACCENT["PHOS"])
        k = int(lb * 2) % 6
        if k == 0:
            return E.totem.draw(c, PAL["PRISM"], cell=4, mode="rise")
        if k == 1:
            return E.wall.draw(c, PAL["HOT"], detail=0.9, accent=ACCENT["HOT"], eq=1.4)
        if k == 2:
            return E.curtain.draw(c, PAL["ACID"])
        if k == 3:
            return E.bits.draw(c, PAL["BRUT"])
        if k == 4:
            return E.tunnel.draw(c, PAL["EMBER"])
        return E.totem.draw(c, PAL["COOL"], cell=12, fpr=SPB / 8, mode="center", gain=1.3)

    # ---- OUT: the filter closes, so the resolution does too -----------------
    P = PAL["PHOS"]
    last_hit = 4619
    r = min(1.0, c.since_bar / 14.0)
    if c.n < last_hit:
        c.overlay = (title_mask("TENK"), "xor")
        return E.plasma.draw(c, P, levels=(60, 30), refine=r, bands=1.3, scroll=c.t * 0.2, dither=False)
    img = E.plasma.draw(c, P, levels=(60,), refine=0, bands=1.1, scroll=c.t * 0.2, dither=False)
    img = xor_mask(img, title_mask("10K"))
    gh, gw = grid(60)
    by, bx = np.arange(gh)[:, None], np.arange(gw)[None, :]
    life = rnd(by, bx, 4242) * 0.9 + 0.1
    end = c.G.N - 14
    if c.n < end:
        life[gh // 2, gw // 2] = 0.0                      # one last pixel outlives the fade
    alive = life < min(1.0, c.loud * 2.1)                 # cells die as the song fades
    return img * up(alive, 60)[:, :, None].astype(np.uint8)


# ============================================================ POST FX =======
class Post:
    WORDS = ("TENK", "10K", "T3NK", "G00DN3SS", "0X2710", "TENK 10K")     # pixel type inside glitch blocks
    IMPACT_BURN = True                                    # an 808 over-exposes the brightest third of the frame

    def __init__(self, G):
        self.G = G
        self.prev = np.zeros((H, W, 3), np.uint8)
        self.ring = deque(maxlen=10)
        self.stale = deque(maxlen=6)
        self.last_bar = -1

    def storm(self, c, img, count, seed):
        out = img
        P = getattr(c, "storm_pal", None)
        if P is None:
            P = PAL[("COOL", "HOT", "ACID", "VAPOR", "EMBER", "PRISM", "BRUT")[c.si % 7]]
        for i in range(count):
            w = (1 + int(rnd(seed, i, 1) ** 1.6 * 9)) * 30
            h = (1, 1, 2, 2, 3, 5)[int(rnd(seed, i, 2) * 6)] * 30
            x0 = int(rnd(seed, i, 3) * (W - w + 30)) // 30 * 30
            y0 = int(rnd(seed, i, 4) * (H - h + 30)) // 30 * 30
            w, h = min(w, W - x0), min(h, H - y0)
            if w <= 0 or h <= 0:
                continue
            if out is img:
                out = img.copy()
            op = int(rnd(seed, i, 5) * 9)
            if op == 5 and not self.WORDS:
                op = 7
            blk = out[y0:y0 + h, x0:x0 + w]
            if op == 0:                                   # shove sideways
                sx = (int(rnd(seed, i, 6) * 12) - 6) * 30
                out[y0:y0 + h, x0:x0 + w] = np.roll(out[y0:y0 + h], sx, 1)[:, x0:x0 + w]
            elif op == 1:                                 # channel rotate
                out[y0:y0 + h, x0:x0 + w] = blk[..., (1, 2, 0)]
            elif op == 2:                                 # negative
                out[y0:y0 + h, x0:x0 + w] = 255 - blk
            elif op == 3 and self.stale:                  # memory leak: an older frame shows through
                st = self.stale[int(rnd(seed, i, 7) * len(self.stale))]
                out[y0:y0 + h, x0:x0 + w] = st[y0:y0 + h, x0:x0 + w]
            elif op == 4:                                 # solid slab
                out[y0:y0 + h, x0:x0 + w] = P[2 + int(rnd(seed, i, 8) * 4.99)]
            elif op == 5:                                 # pixel type
                word = self.WORDS[int(rnd(seed, i, 9) * len(self.WORDS))]
                cell = (2, 3, 5)[int(rnd(seed, i, 10) * 3)]
                m = ticker_mask(word, cell, h // cell + 1, w // cell + 1, shift=c.n)[:h, :w]
                fg = P[5 + int(rnd(seed, i, 11) * 1.99)]
                out[y0:y0 + h, x0:x0 + w] = np.where(m[:, :, None], fg, P[0])
            elif op == 6:                                 # crush to big pixels
                k = (10, 15, 30)[int(rnd(seed, i, 12) * 3)]
                out[y0:y0 + h, x0:x0 + w] = up(blk[k // 2::k, k // 2::k], k)[:h, :w]
            elif op == 7:                                 # scan stripes
                st = np.arange(h)[:, None] // 2 % 2 == 0
                out[y0:y0 + h, x0:x0 + w] = np.where(st[:, :, None], blk, blk // 4)
            else:                                         # smear the left edge across
                out[y0:y0 + h, x0:x0 + w] = blk[:, :1]
        return out

    def stamp(self, c, a, st):
        """What an 808 impact stamps over the picture: a giant creature."""
        sp = sprite_bits(np.array([[c.imp_idx * 977 + 5]]), 0.55)[0, 0]
        cell = 60 if st < 0.8 else 90
        gate = rnd(np.arange(5)[:, None], np.arange(5)[None, :], c.n // 2) > (a - 3) / 7.0
        m = (sp & gate).repeat(cell, 0).repeat(cell, 1)
        y0, x0 = (H - 5 * cell) // 2 // 30 * 30, (W - 5 * cell) // 2
        full = np.zeros((H, W), bool)
        full[y0:y0 + 5 * cell, x0:x0 + 5 * cell] = m
        return full

    def __call__(self, c, img):
        G, fx, n = self.G, c.fx, c.n
        bar = int(c.beat // 4)
        if bar != self.last_bar:
            self.last_bar = bar
            self.stale.append(self.prev.copy())
        cut = c.imp_age == 0 and n in G.sec_start

        # --- stutter fills: the last beats before a drop skip like a scratched disc
        fill_stut = c.sec in ("A1", "B3", "A4") and c.lb >= c.len - 1.5
        if fill_stut and len(self.ring) >= 6:
            L = 4 if c.lb < c.len - 0.75 else 2
            img = self.ring[-L]
            self.ring.append(img)
            k = int((c.lb - (c.len - 1.5)) * 8)
            img = rgb_split(img, 4 + 4 * k, 0)
            img = tear(img, n // 2, 3 + k, 60 + 30 * k, 4)
            self.prev = img
            return img

        # --- 808 impact: shockwave, then a crisp giant creature stamped over it
        a, st = c.imp_age, c.imp_str
        sk = fx.get("shock", 1.0)
        if a < 14 and sk > 0:
            img = shock(img, a + 1, 46.0 * st * (1 - a / 14.0) * sk)
        if a == 0 and self.IMPACT_BURN:           # over-expose the brightest third, never the whole frame
            L = lum(img)
            img = np.where((L > max(0.1, float(np.percentile(L[::4, ::4], 68))))[:, :, None], np.uint8(255), img)
        if a < 10 and c.sec != "OUT":
            full = self.stamp(c, a, st)
            if full is not None:
                img = np.where(full[:, :, None], np.uint8(255), img) if a < 3 else xor_mask(img, full)

        # --- datamosh: hold blocks of the previous frame and push them along a flow
        if fx["mosh"] > 0 and not cut:
            amt = fx["mosh"] * (1.0 - c.down) * (0.35 + 0.65 * min(1.0, c.loud * 1.2))
            if amt > 0.03:
                bs = 20
                gh, gw = grid(bs)
                by, bx = np.arange(gh, dtype=np.float32)[:, None], np.arange(gw, dtype=np.float32)[None, :]
                hold = vnoise(bx * 0.22 + c.t * 0.35 + 0 * by, by * 0.22 - c.t * 0.25 + 0 * bx, 31 + bar) < amt * 0.95
                th = vnoise(bx * 0.15 + 9.0 + 0 * by, by * 0.15 + c.t * 0.2 + 0 * bx, 57) * 4 * np.pi
                mag = 2.0 + 12.0 * c.bass + 10.0 * c.kick
                mvx = (np.round(np.cos(th) * mag / 2) * 2).astype(np.int64)
                mvy = (np.round((np.sin(th) * mag + 3) / 2) * 2).astype(np.int64)
                img = np.where(up(hold, bs)[:, :, None], mosh(self.prev, mvx, mvy, bs), img)

        # --- pixel-sort melt, as deep as the sub-bass is loud
        melt = fx["sort"] * float(np.clip(c.sub * 1.25 - 0.12, 0, 1))
        if c.sec == "A1" or c.sec == "A2" or c.sec == "A3" or c.sec == "A4" or c.sec == "INTRO":
            melt *= float(np.clip(1.25 - a / 75.0, 0.25, 1.0))
        if melt > 0.05:
            hw = 0.08 + 0.42 * melt
            img = psort(img, 0.5 - hw, 0.5 + hw + 0.1, break_p=0.55 * (1 - melt) + 0.03, seed=c.imp_idx,
                        reverse=bool(c.imp_idx % 2), cell=fx["scell"])

        if c.sym >= 1:
            img = np.concatenate([img[:, :W // 2], img[:, W // 2 - 1::-1]], 1)
        if c.sym >= 2:
            img = np.concatenate([img[:H // 2], img[H // 2 - 1::-1]], 0)

        # --- the bass waveform bends the raster
        amp = fx["wob"] * (c.sub * 44.0 + c.bass * 12.0)
        if amp > 3:
            wv = G.wave_lp[n]
            img = wobble(img, (np.round(wv * amp / 4) * 4).astype(np.int64).repeat(4))

        # --- tearing on the mids
        nt = int(c.snare * 5 * fx["tear"] + c.fill * 6)
        if nt > 0:
            img = tear(img, n // 2 + 7, nt, 30 + 220 * c.snare * fx["tear"] + 200 * c.fill, 4)

        # --- block storm
        cnt = int((c.snare * 2.5 + c.kick * 2.0 + c.fill * 9 + (2 if a < 4 else 0)) * fx["storm"])
        if cnt > 0:
            img = self.storm(c, img, cnt, n // 3 + 100)

        # --- hard corruption on the fills and at the peak
        if c.fill > 0.35 or (c.sec == "C" and c.snare > 0.75):
            img = jpeg_bend(img, n // 2, q=3, hits=int(2 + 8 * max(c.fill, 0.3)), cell=2)
        if c.fill > 0.6 or (c.sec == "C" and c.lb > 32 and c.kick > 0.8):
            y0 = int(rnd(n // 2, 1, 77) * 16) * 60
            img = stride(img, y0, min(H, y0 + 60 * (2 + int(rnd(n // 2, 2, 77) * 6))),
                         int(rnd(n // 2, 3, 77) * 7) - 3, int(rnd(n // 2, 4, 77) * 3))

        # --- chroma split
        d = fx["split"] * (c.kick * 2.2 + c.snare * 1.6 + max(0.0, 1 - a / 10.0) * 9.0 * st + c.fill * 4)
        d = int(round(d)) * 2
        if d >= 4:
            img = rgb_split(img, d, 0)

        # --- hat dust
        dens = fx["dust"] * c.hat * c.air * 0.012
        if dens > 0.0005:
            gh, gw = grid(2)
            m = rnd(np.arange(gh)[:, None], np.arange(gw)[None, :], n) < dens
            img = img.copy()
            img[up(m, 2)] = 255

        # --- the mix cuts out -> the signal does too
        if c.drop > 0.2:
            m = bayer(H // 6, W // 6, n).repeat(6, 0).repeat(6, 1) < c.drop * 1.2
            img = np.where(m[:, :, None], np.uint8(0), img)

        img = np.ascontiguousarray(img, np.uint8)
        self.prev = img
        self.ring.append(img)
        if c.overlay is not None:                         # title cards sit on top, un-glitched
            m, mode = c.overlay
            if mode == "card":
                img = (img * 0.4).astype(np.uint8)
                img[m] = 255 - img[m] // 2
            else:
                img = xor_mask(img, m)
            if c.snare > 0.6:
                img = tear(img, n // 2 + 3, 2, 90, 30, 30, 90)
        return img


# ============================================================== DRIVER ======
def render_range(G, f0, f1, sink, warm=0, progress=True, kit=None):
    mk_engines, scene, mk_post, fx = kit or (Engines, draw_scene, Post, FX)
    E, post = mk_engines(G), mk_post(G)
    t0 = time.time()
    for n in range(max(0, f0 - warm), f1):
        c = make_ctx(G, n, fx)
        img = post(c, scene(c, E))
        if n >= f0:
            sink(n, img)
        if progress and (n - f0) % 150 == 149:
            el = time.time() - t0
            print(f"  frame {n + 1}/{f1}  {(n - f0 + 1) / el:.1f} fps", file=sys.stderr, flush=True)


def main(kit=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("features")
    ap.add_argument("--audio")
    ap.add_argument("--out", default="tenk.mp4")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=None)
    ap.add_argument("--crf", type=int, default=16)
    ap.add_argument("--preset", default="slow")
    ap.add_argument("--lossless", action="store_true", help="write a pixel-exact 540x960 .mkv master instead")
    ap.add_argument("--sheet")
    ap.add_argument("--frames", help="comma list of frame numbers (or a:b:step) for --sheet")
    ap.add_argument("--cols", type=int, default=8)
    ap.add_argument("--warm", type=int, default=24)
    ap.add_argument("--scale", type=int, default=3, help="sheet thumbnails = canvas / scale")
    ap.add_argument("--cast", help="cast.npz from faces.py (portrait edition only)")
    a = ap.parse_args()
    G = Globals(a.features)
    G.args = a

    if a.sheet:
        if ":" in a.frames:
            p = [int(x) for x in a.frames.split(":")]
            frames = list(range(p[0], p[1], p[2] if len(p) > 2 else 1))
        else:
            frames = [int(x) for x in a.frames.split(",")]
        thumbs = {}
        runs = []
        for f in frames:                       # merge neighbouring frames into one warm-up run
            if runs and f - runs[-1][1] <= a.warm:
                runs[-1][1] = f
            else:
                runs.append([f, f])
        want = set(frames)
        for r0, r1 in runs:
            render_range(G, r0, r1 + 1, lambda n, im: thumbs.__setitem__(n, im[::a.scale, ::a.scale]) if n in want else None,
                         warm=a.warm, progress=False, kit=kit)
        tw, th = W // a.scale, H // a.scale
        rows = (len(frames) + a.cols - 1) // a.cols
        sheet = Image.new("RGB", (a.cols * (tw + 4), rows * (th + 4)), (40, 40, 40))
        for i, f in enumerate(frames):
            sheet.paste(Image.fromarray(thumbs[f]), ((i % a.cols) * (tw + 4) + 2, (i // a.cols) * (th + 4) + 2))
        sheet.save(a.sheet)
        print("wrote", a.sheet, [f"{f}:{SECTIONS[int(G.sec_idx[f])][0]}" for f in frames])
        return

    f0 = int(a.start * FPS)
    f1 = G.N if a.end is None else min(G.N, int(a.end * FPS))
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"]
    if a.lossless:
        # pixel-exact 540x960 master; encode.sh turns it into the delivery mp4
        cmd += ["-c:v", "libx264rgb", "-preset", "veryfast", "-qp", "0", "-pix_fmt", "rgb24", a.out]
    else:
        if a.audio:
            cmd += ["-ss", f"{f0 / FPS:.4f}", "-t", f"{(f1 - f0) / FPS:.4f}", "-i", a.audio]
        cmd += ENCODE + ["-preset", a.preset, "-crf", str(a.crf)]
        if a.audio:
            cmd += ["-c:a", "aac", "-b:a", "320k", "-map", "0:v", "-map", "1:a"]
        cmd += ["-movflags", "+faststart", "-t", f"{(f1 - f0) / FPS:.4f}", a.out]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    render_range(G, f0, f1, lambda n, im: ff.stdin.write(im.tobytes()), warm=0 if f0 == 0 else 30, kit=kit)
    ff.stdin.close()
    ff.wait()
    print("wrote", a.out)


if __name__ == "__main__":
    main()
