"""Generative pixel engines. Each one draws a full 540x960 frame from the
audio context `c` (see render.py); most are pure functions of the frame
number, so any frame can be rendered on its own."""
import numpy as np

from lib import (ACCENT, FONT, H, PAL, W, bayer, fbm, fit, grid, hash_u32, lum, place, ramp, rnd,
                 sprite_bits, sprite_layer, text_row, text_stack, up, vnoise)


# ============================================================== TOTEM ======
class Totem:
    """A mirrored spectrogram waterfall whose texture is woven by 1-D cellular
    automata. Each row is one moment of the song: width = how loud each band
    was, so every 808 hit arrives as a wide blade and tapers as it decays."""
    RULES = [30, 90, 110, 150, 105, 73, 45, 54, 60, 22, 126, 182]

    def __init__(self, G):
        self.G = G
        n, wd = 2 * G.N + 800, 140
        ca = np.zeros((n, wd), np.uint8)
        row = (rnd(np.arange(wd), 1, 9) < 0.5).astype(np.uint8)
        imp = set(int(i) for i in G.imp_frames)
        for g in range(n):
            bar = int(G.beat[min(g, G.N - 1)] // 4)
            rule = self.RULES[int(hash_u32(bar, 3, 1)) % len(self.RULES)]
            left = np.concatenate([row[1:2], row[:-1]])
            right = np.concatenate([row[1:], row[-2:-1]])
            row = ((rule >> (left * 4 + row * 2 + right)) & 1).astype(np.uint8)
            s = int(row.sum())
            if g in imp or s < 6 or s > wd - 6:
                row = (rnd(np.arange(wd), g, 9) < 0.5).astype(np.uint8)
            ca[g] = row
        self.ca = ca

    def draw(self, c, P, cell=4, fpr=1.0, mode="fall", accent=None, gain=1.0, cols=1, fade=0.55):
        G = self.G
        gh, gw = grid(cell)
        rows = np.arange(gh)
        if mode == "fall":
            r = rows
        elif mode == "rise":
            r = gh - 1 - rows
        else:
            r = np.abs(rows - gh // 2)
        q = int(c.n / fpr)
        g = q - r
        m = np.clip((g * fpr).astype(np.int64), 0, G.N - 1)
        gw1 = gw // cols
        x = np.arange(gw) % gw1
        half = (gw1 - 1) / 2.0
        d = np.abs(x - half)
        dn = d / max(half, 1e-6)
        band = np.clip((dn ** 1.45 * 61).astype(np.int64), 0, 63)
        v = G.spec[m][:, band] * gain
        v = np.where((g >= 0)[:, None], v, 0.0)
        tex = self.ca[np.clip(g, 0, len(self.ca) - 1)][:, np.minimum(d.astype(np.int64), 139)] > 0
        n = len(P) - 1
        age = (r / gh)[:, None]
        lit = np.clip((v - 0.2) / 0.6, 0, 1) * (1.0 - age * fade)
        dth = bayer(gh, gw, q) * 0.9
        # the weave is always there in the dark; the sound lights it up
        idx = np.where(tex, 1, 0)
        hot = lit > 0.03
        idx = np.where(hot & tex, 2 + np.clip((lit * (n - 2) + dth).astype(np.int32), 0, n - 2), idx)
        idx = np.where(hot & ~tex & (lit > 0.45 + dth * 0.5), 2, idx)
        img = P[idx]
        if accent is not None:
            img[(v > 0.92) & tex & (age < 0.45)] = accent
        return fit(img, cell)


# =============================================================== WALL ======
class Wall:
    """Thousands of mirrored 5x5 creatures at four scales (120px down to 12px
    in the final frame). Rows march sideways one tile per beat, creatures
    re-roll on their own clocks, and the song's spectrum lights the wall."""
    LV = [(60, 10, 5), (30, 5, 2), (12, 2, 1), (6, 1, 0)]

    def __init__(self, G):
        self.G = G

    def draw(self, c, P, detail=0.6, accent=None, eq=1.0, fill=0.5, march=True):
        G = self.G
        step = int(c.beat) if march else 0
        seedb = c.imp_idx * 131
        spec = G.spec_s[c.n]
        layers = []
        for li, (tile, cell, margin) in enumerate(self.LV):
            th, tw = H // tile, W // tile
            ty = np.arange(th)[:, None]
            tx = np.arange(tw)[None, :]
            band60 = ty * tile // 60
            dirn = np.where(band60 % 2 == 0, 1, -1)
            sx = tx - dirn * step * (60 // tile)
            rate = (0.25, 0.5, 0.5, 1.0)[li]
            ep = np.floor(c.beat * rate + rnd(sx, ty, 5 + li)).astype(np.int64)
            seeds = hash_u32(sx, ty, ep * 7 + li * 1000 + seedb)
            mask = sprite_layer(tile, cell, margin, seeds, fill)
            # equaliser: which tiles are lit by the spectrum right now
            cxn = np.abs((tx + 0.5) * tile - W / 2) / (W / 2)
            b = np.clip((cxn ** 0.9 * 58).astype(np.int64), 0, 63) + 0 * ty
            lvl = 1.0 - (ty + 0.5) * tile / H
            e = spec[b] ** 1.3 * eq
            lit = lvl < e
            peak = (lvl > e - 0.07) & lit
            hv = rnd(sx, ty, 40 + li + ep)
            col = np.where(lit, 4 + (hv * 2.99).astype(np.int64), 2)
            inv = lit & (rnd(sx, ty, 60 + ep) < 0.14)
            layers.append((mask, up(col, tile), up(inv, tile), up(peak, tile), sx, ty))

        # which scale wins where
        (m60, c60, i60, p60, sx60, ty60) = layers[0]
        (m30, c30, i30, p30, sx30, ty30) = layers[1]
        (m12, c12, i12, p12, sx12, ty12) = layers[2]
        (m6, c6, i6, p6, _, _) = layers[3]
        ph = int(c.beat // 4) + seedb
        r60 = rnd(sx60, ty60, 900 + ph) + (ty60 / 16.0 - 0.5) * 0.25
        mode = np.where(r60 < 0.75 - 0.55 * detail, 0, np.where(r60 < 0.62, 1, 2))
        sub30 = rnd(sx30, ty30, 901 + ph) < 0.16 * detail
        sub12 = rnd(sx12, ty12, 902 + ph) < 0.18 * detail
        mode = up(mode, 60)
        sub30 = up(sub30, 30)
        sub12 = up(sub12, 12)
        use30 = (mode == 1) & ~sub30
        use12 = (mode == 2) & ~sub12
        use6 = ((mode == 1) & sub30) | ((mode == 2) & sub12)
        mask, col, inv, peak = m60, c60, i60, p60
        for use, (m, cc, ii, pp) in ((use30, (m30, c30, i30, p30)), (use12, (m12, c12, i12, p12)), (use6, (m6, c6, i6, p6))):
            mask = np.where(use, m, mask)
            col = np.where(use, cc, col)
            inv = np.where(use, ii, inv)
            peak = np.where(use, pp, peak)
        on = mask ^ inv
        img = P[np.where(on, col, 0)]
        if accent is not None:
            img[peak & on] = accent
        return img


# ============================================================== BRAIN ======
class Brain:
    """Brian's Brain automaton: every hi-hat seeds sparks, every 808 stamps a
    giant creature that immediately shatters into gliders."""

    def __init__(self, G, cell=4):
        self.G = G
        self.cell = cell
        self.reset()

    def reset(self):
        gh, gw = grid(self.cell)
        self.s = np.zeros((gh, gw), np.uint8)
        self.glow = np.zeros((gh, gw), np.float32)
        self.last = -10
        self.caged = False

    def draw(self, c, P, accent=None, void=None, kill=0.004):
        if c.n != self.last + 1:
            self.reset()
        self.last = c.n
        gh, gw = self.s.shape
        s = self.s
        yy = np.arange(gh)[:, None]
        xx = np.arange(gw)[None, :]
        if c.n % 2 == 0 or c.imp_age == 0:
            fire = (s == 1)
            f8 = fire.astype(np.uint8)
            n8 = sum(np.roll(f8, (dy, dx), (0, 1)) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx)
            new = (s == 0) & (n8 == 2)
            s2 = np.where(fire, 2, 0).astype(np.uint8)
            s2[new] = 1
            dens = fire.mean()
            pk = kill + max(0.0, dens - 0.11) * 2.0
            s2[(rnd(yy, xx, c.n) < pk) & (s2 == 1)] = 0
        else:
            s2 = s.copy()
        # --- seeds from the music (inside the cage when there is one)
        k = 2 + int(c.hat * 14 + c.snare * 10 + c.kick * 6)
        free = None if void is None else np.argwhere(~void)
        if void is not None and not self.caged:           # cage just closed: flood the glyphs
            s2[(rnd(yy, xx, c.n + 99) < 0.4) & ~void] = 1
        self.caged = void is not None
        if free is not None and len(free) == 0:            # the void covers everything: nowhere to seed
            k = 0
        for i in range(k if free is None else k * 3):
            if free is not None:
                y, x = free[int(rnd(c.n, i, 4) * len(free))]
                y = min(int(y), gh - 2)
            else:
                b = int(rnd(c.n, i, 1) * 64)
                if c.spec[b] <= 0.22:
                    continue
                side = 1 if rnd(c.n, i, 2) < 0.5 else -1
                x = int(gw / 2 + side * (b / 63.0) ** 0.9 * (gw / 2 - 2))
                y = int(rnd(c.n, i, 3) * (gh - 2))
            s2[y, x % gw] = 1
            s2[y, (x + 1) % gw] = 1
        if c.imp_age == 0:
            sp = sprite_bits(np.array([[c.imp_idx * 977 + 5]]), 0.55)[0, 0]
            k2 = 14 + int(c.imp_str * 10)
            big = sp.repeat(k2, 0).repeat(k2, 1)
            edge = big & (rnd(np.arange(big.shape[0])[:, None], np.arange(big.shape[1])[None, :], c.n) < 0.5)
            y0, x0 = (gh - big.shape[0]) // 2, (gw - big.shape[1]) // 2
            s2[y0:y0 + big.shape[0], x0:x0 + big.shape[1]][edge] = 1
        if void is not None:
            s2[void] = 0
        self.s = s2
        self.glow = np.maximum(self.glow * 0.9, (s2 == 1) * 1.0)
        self.glow = np.maximum(self.glow, (s2 == 2) * 0.72)
        n = len(P) - 1
        idx = np.clip((self.glow * (n + 0.5) + bayer(gh, gw) * 0.6 - 0.3).astype(np.int32), 0, n)
        img = P[idx]
        if accent is not None:
            img[(s2 == 2) & (rnd(yy, xx, 7) < 0.12)] = accent
        return fit(img, self.cell)


# ============================================================= PLASMA ======
class Plasma:
    """Domain-warped contour field, banded through a cyclic palette and
    rebuilt as a mosaic. On every kick the picture collapses to 120px slabs
    and 're-loads' through finer levels like a progressive download."""

    def __init__(self, G):
        self.G = G

    def draw(self, c, P, levels=(60, 30, 15, 5), refine=1.0, bands=2.2, seed=5, scroll=0.0, warp=1.0, dither=True,
             coarse_p=0.18, sym=0):
        cell = levels[-1]
        gh, gw = grid(cell)
        y = (np.arange(gh, dtype=np.float32)[:, None] + 0.5) * cell / W * 2.6
        x = (np.arange(gw, dtype=np.float32)[None, :] + 0.5) * cell / W * 2.6
        t = c.t
        wx = fbm(x * 0.7 + 3.1, y * 0.7 + t * 0.11, seed + 11, 3) - 0.5
        wy = fbm(x * 0.7 - 7.7, y * 0.7 - t * 0.09, seed + 23, 3) - 0.5
        amp = (1.3 + 2.2 * c.bass) * warp
        v = fbm(x + wx * amp + 0 * y, y + wy * amp + scroll, seed, 4)
        ph = t * 0.21 + c.G.cum_loud[c.n] * 0.012
        cyc = np.concatenate([P, P[-2:0:-1]])          # there-and-back so the wrap has no seam
        nc = len(cyc)

        def colour(vv, d):
            f = (vv * bands + ph) % 1.0
            return cyc[np.clip((f * nc + d).astype(np.int32), 0, nc - 1) % nc]

        img, parent = None, None
        depth = refine * (len(levels) - 1)
        ep = int(c.beat // 2)
        for i, L in enumerate(levels):
            k = L // cell
            vl = v.reshape(gh // k, k, gw // k, k).mean((1, 3)) if k > 1 else v
            lh, lw = vl.shape
            d = (bayer(lh, lw) * 0.9 + 0.05) if (dither and L == cell) else 0.5
            li = up(colour(vl, d), L)
            if img is None:
                img = li
                continue
            pl = levels[i - 1]                       # a block of the level above may split into this one
            bh, bw = H // pl, W // pl
            by, bx = np.arange(bh)[:, None], np.arange(bw)[None, :]
            keep = rnd(by, bx, 300 + i + ep) < coarse_p
            split = (depth > i - 1 + rnd(by, bx, 400 + i) * 0.9) & ~keep
            if parent is not None:
                split &= up(parent, levels[i - 2] // pl)
            parent = split
            img = np.where(up(split, pl)[:, :, None], li, img)
        if sym >= 1:                                  # butterfly
            img = np.concatenate([img[:, :W // 2], img[:, W // 2 - 1::-1]], 1)
        if sym >= 2:                                  # mandala
            img = np.concatenate([img[:H // 2], img[H // 2 - 1::-1]], 0)
        return img


# ============================================================= TUNNEL ======
class Tunnel:
    """The spectrum poured down a tiled tunnel: angle = frequency, depth =
    time. Sustained synth notes become rails, transients become rings."""

    def __init__(self, G, cell=4):
        self.G = G
        self.cell = cell

    def draw(self, c, P, accent=None, segs=40, twist=0.25, zoom=1.0):
        G = self.G
        cell = self.cell
        gh, gw = grid(cell)
        t = c.t
        cx = gw / 2 + np.sin(t * 0.7) * gw * 0.16
        cy = gh / 2 + np.sin(t * 0.43 + 1.0) * gh * 0.12
        py = np.arange(gh, dtype=np.float32)[:, None] - cy
        px = np.arange(gw, dtype=np.float32)[None, :] - cx
        r = np.sqrt(px * px + py * py) + 0.5
        R0 = 38.0 * zoom * (1.0 + 0.35 * c.kick)
        depth = R0 / r
        a = np.arctan2(px, py) + t * 0.25 + twist * depth
        an = np.abs(((a / np.pi + 1.0) % 2.0) - 1.0)            # 0..1 mirrored
        sgi = np.floor(an * segs)
        dq = np.floor(depth * 3.0 + c.beat * 0.75)
        dd = (dq - c.beat * 0.75) / 3.0                             # quantised depth of this tile
        age = np.clip(dd * 5.0, 0, 200).astype(np.int64)
        m = np.clip(c.n - age, 0, G.N - 1)
        band = np.clip((sgi / segs * 62).astype(np.int64), 0, 63)
        v = G.spec[m, band]
        chk = ((sgi + dq) % 2)
        shade = np.clip(r / (gw * 0.55), 0, 1) ** 0.6
        val = (v ** 1.4) * (0.62 + 0.38 * chk) * shade + 0.05 * chk * shade
        n = len(P) - 1
        idx = np.clip((val * (n + 0.8) + bayer(gh, gw) * 0.8 - 0.1).astype(np.int32), 0, n)
        img = P[idx]
        if accent is not None:
            img[(v > 0.9) & (chk > 0) & (shade > 0.5)] = accent
        return fit(img, cell)


# ============================================================ CURTAIN ======
class Curtain:
    """Vertical data-rain: every column is a frequency band; louder bands fall
    faster and burn brighter. Reads like a pixel sort that never stops."""

    def __init__(self, G):
        self.G = G
        # hierarchical column layout, mirrored around the centre
        widths = []
        for j in range(5):
            k = (1, 2, 3, 4, 6, 12)[int(hash_u32(j, 9, 4)) % 6] if j else 2
            widths.append([60 // k] * k)
        half = [w for ws in widths[1:] for w in ws]
        centre = widths[0]
        self.w = np.array(half[::-1] + [30, 30] * (len(centre) // 2) + half, np.int64)
        assert self.w.sum() == W, self.w.sum()
        nc = len(self.w)
        x0 = np.concatenate([[0], np.cumsum(self.w)[:-1]])
        xc = x0 + self.w / 2
        self.dn = np.abs(xc - W / 2) / (W / 2)
        self.band = np.clip((self.dn ** 0.9 * 60).astype(np.int64), 0, 63)
        self.cid = np.round(self.dn * 1000).astype(np.int64)
        self.seg = np.array([(6, 10, 16, 24, 40, 60)[int(hash_u32(i, 2, 8)) % 6] for i in self.cid])
        self.spd = 0.35 + rnd(self.cid, 3, 8)
        self.dir = np.where(rnd(np.round(self.dn * 4.49), 4, 8) < 0.5, 1, -1)

    def draw(self, c, P, accent=None, gain=1.0):
        G = self.G
        e = c.spec[self.band] ** 1.2 * gain
        sc = (self.spd * (c.n * 2.0 + G.cum[c.n, self.band] * 26.0) * self.dir).astype(np.int64)
        y = np.arange(H // 2, dtype=np.int64)[:, None] * 2 + sc[None, :]
        si = np.floor_divide(y, self.seg[None, :])
        hv = rnd(si, self.cid[None, :], 11)
        hv2 = rnd(si, self.cid[None, :], 12)
        n = len(P) - 1
        lit = hv2 < e[None, :] * 1.15
        idx = np.where(lit, 2 + (hv * (n - 1.01)).astype(np.int64), (hv * 2.2).astype(np.int64) * (hv2 < 0.75))
        img = P[idx]
        if accent is not None:
            img[lit & (hv > 0.96)] = accent
        return np.repeat(img.repeat(2, 0), self.w, 1)


# =============================================================== BITS ======
class Bits:
    """Bit-twiddled fields ((x^y), (x&y), x*y>>s ...) in hard black/white/red
    panels. No noise, no gradients: just integer arithmetic at big pixel sizes."""
    LAYOUTS = [
        [(0, 0, 9, 16)],
        [(0, 0, 9, 8), (0, 8, 9, 8)],
        [(0, 0, 9, 5), (0, 5, 9, 6), (0, 11, 9, 5)],
        [(0, 0, 3, 16), (3, 0, 6, 8), (3, 8, 6, 8)],
        [(0, 0, 9, 4), (0, 4, 4, 8), (4, 4, 5, 8), (0, 12, 9, 4)],
        [(0, 0, 5, 6), (5, 0, 4, 6), (0, 6, 9, 4), (0, 10, 4, 6), (4, 10, 5, 6)],
        [(0, 0, 9, 2), (0, 2, 9, 12), (0, 14, 9, 2)],
    ]
    ROLES = [(0, 5), (5, 0), (0, 3), (3, 0), (0, 5), (5, 0), (3, 5)]

    def __init__(self, G):
        self.G = G

    def formula(self, k, x, y, ti, c):
        if k == 0:
            m = 3 + ti % 13
            return ((x ^ y) % m) < (m + 1) // 2
        if k == 1:
            return ((x & (y + ti)) == 0) | (((x + ti) & y) == 0)
        if k == 2:
            return (((x * y) + ti * 3) >> 3) & 1 > 0
        if k == 3:
            return (((x + ti) ^ (y - ti)) % 7) < 2
        if k == 4:
            return ((x * ((y >> 2) | (y >> 4) | 1)) + ti) & 16 > 0
        if k == 5:
            cx, cy = x - x.mean().astype(np.int64), y - y.mean().astype(np.int64)
            return ((cx * cx + cy * cy + ti * 11) >> 5) & 1 > 0
        if k == 6:
            return ((x ^ (y + ti)) & (x >> 1) & 7) == 0
        gw = x.shape[1]
        band = np.clip((np.abs(x[0] - gw / 2) / (gw / 2 + 1e-6) * 60).astype(np.int64), 0, 63)
        return (c.spec[band][None, :] ** 1.3) > rnd(y // 2 + ti, 0 * x + 3, 2) * 0.95 + 0.02

    def draw(self, c, P, layout=None, seed=0):
        bar = int(c.beat // 4)
        kc = c.kick_idx
        lay = self.LAYOUTS[(int(hash_u32(bar, seed, 21)) % len(self.LAYOUTS)) if layout is None else layout]
        img = np.zeros((H, W, 3), np.uint8)
        for pi, (px, py, pw, ph) in enumerate(lay):
            # a panel re-rolls when "its" kick comes round
            roll = (kc + pi) // len(lay)
            hsh = int(hash_u32(pi, roll + bar * 17, seed + 31))
            k = hsh % 8
            cell = (4, 4, 5, 10, 5, 10, 20, 30)[(hsh >> 4) % 8]
            role = self.ROLES[(hsh >> 8) % len(self.ROLES)]
            hh, ww = ph * 60 // cell, pw * 60 // cell
            y = np.arange(hh, dtype=np.int64)[:, None] + 0 * np.arange(ww, dtype=np.int64)[None, :]
            x = np.arange(ww, dtype=np.int64)[None, :] + 0 * y
            ti = int(c.beat * (2, 4, 8, 1)[(hsh >> 12) % 4])
            m = self.formula(k, x, y, ti, c)
            pimg = P[np.where(m, role[1], role[0])]
            img[py * 60:(py + ph) * 60, px * 60:(px + pw) * 60] = up(pimg, cell)
        return img


# ============================================================== TITLE ======
def title_mask(s, cell=30, wide=2, top=None):
    """Giant stacked glyphs on a coarse grid -> full-canvas bool mask."""
    gh, gw = grid(cell)
    m = text_stack(s).repeat(wide, 1)
    return up(place(m, gh, gw, top=top), cell)


def ticker_mask(s, cell, rows, cols, shift=0):
    """Tiling line of pixel type, used inside glitch blocks."""
    row = np.concatenate([text_row(s + " "), np.zeros((1, len(s + " ") * 6 - 1), bool)], 0)
    row = np.concatenate([row, np.zeros((8, 1), bool)], 1)
    reps = (rows // row.shape[0] + 2, cols // row.shape[1] + 2)
    m = np.tile(row, reps)
    m = np.roll(m, shift, 1)[:rows, :cols]
    return up(m, cell)
