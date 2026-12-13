"""Portrait engines for the faces edition of TENK.

Every head in the cast was warped onto one shared eye-line (faces.py), so the
eyes are the still point of the whole piece: people swap, split, quilt and
datamosh into each other around two fixed points.

Only tone and silhouette are taken from the source pictures. Colour always
comes from a small fixed palette, and every engine ends by snapping to it.
"""
import cv2
import numpy as np
from scipy.spatial import Delaunay

from faces import EYE_Y, OVAL
from lib import H, W, bayer, hash_u32, mosh, pal, ramp, rnd, up, vnoise

CX = W // 2
EYE_L = [33, 246, 161, 160, 159, 158, 157, 173, 133, 155, 154, 153, 145, 144, 163, 7]
EYE_R = [362, 398, 384, 385, 386, 387, 388, 466, 263, 249, 390, 373, 374, 380, 381, 382]
LIPS = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185]
BROWS = [70, 63, 105, 66, 107, 336, 296, 334, 293, 300]
NOSE = [168, 6, 197, 195, 5, 4, 1, 19, 94, 2, 98, 327, 64, 294, 129, 358]

# palettes of the portrait register, dark to light
PALF = {
    "BOIL":     pal("#000000", "#1a1a1a", "#333333", "#663366", "#666666", "#999999", "#cccccc"),
    "MOSH":     pal("#020202", "#0b2a20", "#17483a", "#640e0a", "#9d9873", "#d3c7a4", "#f4eeda"),
    "SEANCE":   pal("#050607", "#0e3a38", "#1b6660", "#3fa89c", "#8fd8cc", "#c8c8c4", "#f4f4ee"),
    "SPECTRAL": pal("#000000", "#0a1a2e", "#2a2c7a", "#7a52d6", "#c9a5e8", "#f5f0dc", "#ffffff"),
    "REQUIEM":  pal("#0b0806", "#1f1e38", "#4a4e7c", "#9c8aae", "#e07818", "#e5d9c3", "#fff8ea"),
    "IDOL":     pal("#050505", "#16161c", "#26262e", "#7a1008", "#ff2010", "#c8c8d0", "#ffffff"),
    "VIGIL":    pal("#0e0c0a", "#20264f", "#3a4fc8", "#7f8fd6", "#b8bcb8", "#d8dce4", "#f6f8fb"),
}
ACCENTF = {"BOIL": "#cc9999", "MOSH": "#3b7dd1", "SEANCE": "#ff00c8", "SPECTRAL": "#39ff14", "REQUIEM": "#e07818",
           "IDOL": "#ff2010", "VIGIL": "#3a4fc8"}
ACCENTF = {k: pal(v)[0] for k, v in ACCENTF.items()}
GREYS = pal("#000000", "#333333", "#666666", "#cccccc")
WASH = pal("#660000", "#663366", "#cc9999", "#669966")
WASH_D = pal("#330000", "#330033", "#663333", "#336633")
HUES = pal("#ff2a6d", "#ff9a1f", "#f5e642", "#39ff14", "#19d3ff", "#7a52d6")


def dim(P, k=0.42):
    return (P.astype(np.float32) * k).astype(np.uint8)


def cmean(a, cell):
    """Box-average an (H,W) map down to the cell grid."""
    return a.reshape(H // cell, cell, W // cell, cell).mean((1, 3), dtype=np.float32)


def cgrid(gh, gw):
    return np.arange(gh)[:, None], np.arange(gw)[None, :]


def eye_cells(cell, z, grow=1.0):
    """Distance field around the two eyes on a cell grid (< 1 inside the eye windows) for a head at zoom z."""
    gh, gw = H // cell, W // cell
    yy, xx = cgrid(gh, gw)
    ty = EYE_Y if z < 2 else int(H * 0.44)
    ex, ry, rx = 78.0 * z, 30.0 * z * grow, 58.0 * z * grow
    dy = ((yy + 0.5) * cell - ty) / ry
    return np.minimum(np.hypot(((xx + 0.5) * cell - (CX - ex)) / rx, dy), np.hypot(((xx + 0.5) * cell - (CX + ex)) / rx, dy))


class Cast:
    def __init__(self, path):
        z = np.load(path)
        img, fig, hull = z["img"], z["fig"] > 0, z["hull"] > 0
        self.lm = z["lm"]
        self.n = n = len(img)
        self.S = np.zeros((n, H, W, 2), np.uint8)             # [..., 0] tone, [..., 1] figure
        clahe = cv2.createCLAHE(2.2, (6, 10))
        k = np.ones((31, 31), np.uint8)
        for i in range(n):
            # marble, oil paint and silver prints all land in the same tonal range
            g = clahe.apply(cv2.cvtColor(img[i], cv2.COLOR_RGB2GRAY)).astype(np.float32)
            core = cv2.dilate(hull[i].astype(np.uint8), k) > 0
            lo, hi = np.percentile(g[core], (2, 98))
            g = np.clip((g - lo) / max(hi - lo, 1.0), 0, 1)
            med = float(np.median(g[hull[i]]))
            g = g ** float(np.clip(np.log(0.56) / np.log(max(med, 0.05)), 0.55, 1.8))
            g = np.where(fig[i], g, g * 0.6)
            self.S[i, ..., 0] = (g * 255).astype(np.uint8)
            self.S[i, ..., 1] = fig[i] * 255
        m = self.S.astype(np.float32).mean(0)
        t = m[..., 0]
        lo, hi = np.percentile(t, (4, 99.5))
        self.mean = np.stack([np.clip((t - lo) / (hi - lo), 0, 1) * 255, (m[..., 1] > 118) * 255], -1).astype(np.uint8)
        self.mlm = self.lm.mean(0)
        step = max(2, int(round(n * 0.38)))
        while np.gcd(step, n) != 1:
            step += 1
        self.order = [(i * step) % n for i in range(n)]      # leaps across the centuries on every change
        self.thumb = {p: np.stack([cmean(self.S[i, ..., 0], p) for i in range(n)]) / 255.0 for p in (12, 30, 60)}
        self.tfig = {p: np.stack([cmean(self.S[i, ..., 1], p) for i in range(n)]) > 127 for p in (12, 30, 60)}
        self._feat, self._dm, self._zi, self._mesh_cache = {}, {}, {}, {}
        t60, f60 = self.thumb[60], self.tfig[60]
        score = [float(t60[i][f60[i]].mean() - t60[i][~f60[i]].mean() + t60[i][f60[i]].std()) if f60[i].any()
                 and (~f60[i]).any() else -1.0 for i in range(n)]
        self.bold = list(np.argsort(score)[::-1])            # sitters that still read on a 9x16 grid

    def face(self, k, salt=0):
        return self.order[(k + salt * 17) % self.n]

    # ------------------------------------------------------------ sources ---
    def zoom(self, a, z):
        if z == 1:
            return a
        if z not in self._zi:
            ty = EYE_Y if z < 2 else int(H * 0.44)
            ys = np.clip(np.round((np.arange(H) - ty) / z + EYE_Y).astype(np.int64), 0, H - 1)
            xs = np.clip(np.round((np.arange(W) - CX) / z + CX).astype(np.int64), 0, W - 1)
            self._zi[z] = (ys[:, None], xs[None, :])
        ys, xs = self._zi[z]
        return a[ys, xs]

    def single(self, i, z=1):
        return self.zoom(self.S[i], z)

    def split(self, i, j, seam, z=1):
        """Left of the seam is one person, right of it another. seam: (H,) x per row."""
        m = np.arange(W)[None, :] >= seam[:, None]
        return np.where(m[:, :, None], self.zoom(self.S[j], z), self.zoom(self.S[i], z))

    def bands(self, idx, z=1, edges=(0, 372, 500, 588, 668, H)):
        """Exquisite corpse: brow, eyes, nose, mouth and chin each from a different person."""
        out = np.empty((H, W, 2), np.uint8)
        for k in range(len(edges) - 1):
            y0, y1 = edges[k], edges[k + 1]
            if z != 1:
                ty = EYE_Y if z < 2 else int(H * 0.44)
                y0 = 0 if k == 0 else int(np.clip((y0 - EYE_Y) * z + ty, 0, H))
                y1 = H if k == len(edges) - 2 else int(np.clip((y1 - EYE_Y) * z + ty, 0, H))
            if y1 > y0:
                out[y0:y1] = self.zoom(self.S[idx[k % len(idx)]], z)[y0:y1]
        return out

    def quilt(self, base, tick, cell=60, p=0.3, z=1, salt=0):
        """A face patched together from many people: each cell has its own sitter."""
        gh, gw = H // cell, W // cell
        yy, xx = cgrid(gh, gw)
        swap = rnd(yy, xx, tick * 7 + salt) < p
        who = (hash_u32(yy, xx, tick * 13 + salt + 1) % np.uint32(self.n)).astype(np.int64)
        out = (self.mean if base is None else self.zoom(self.S[base], z)).copy()
        for cy, cx in zip(*np.nonzero(swap)):
            sl = (slice(cy * cell, (cy + 1) * cell), slice(cx * cell, (cx + 1) * cell))
            out[sl] = self.zoom(self.S[self.order[who[cy, cx]]], z)[sl]
        return out

    def feat(self, i, z=1):
        """Eyes / nose / mouth of sitter i as a mask (1, 2, 3)."""
        if i not in self._feat:
            m = np.zeros((H, W), np.uint8)
            L = self.lm[i].astype(np.int32)
            for ids, v, d in ((EYE_L, 1, 15), (EYE_R, 1, 15), (NOSE, 2, 5), (LIPS, 3, 9)):
                t = np.zeros((H, W), np.uint8)
                cv2.fillConvexPoly(t, cv2.convexHull(L[ids]), 255)
                t = cv2.dilate(t, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d * 2 + 1, d + 1 + d // 2)))
                m[t > 0] = v
            self._feat[i] = m
        return self.zoom(self._feat[i], z)

    def mesh(self, i, z=1, level=2):
        """Low-poly mesh of sitter i: their own landmarks inside the face, a loose lattice outside."""
        key = (i, z, level)
        if key not in self._mesh_cache:
            if len(self._mesh_cache) > 24:
                self._mesh_cache.pop(next(iter(self._mesh_cache)))
            rs = np.random.RandomState(100 + level)
            ty = EYE_Y if z < 2 else int(H * 0.44)
            L = (self.lm[i][:468] - (CX, EYE_Y)) * z + (CX, ty)
            if level < 2:
                keep = dict.fromkeys(OVAL + EYE_L[::2] + EYE_R[::2] + LIPS[::2] + NOSE[::2] + BROWS
                                     + rs.choice(468, (10, 90)[level], replace=False).tolist())
                L = L[list(keep)]
            spacing = (120, 80, 54)[level]
            hull = cv2.convexHull(L.astype(np.float32))
            pts = [tuple(q) for q in L]
            for y in np.arange(-spacing, H + spacing * 2, spacing):
                for x in np.arange(-spacing, W + spacing * 2, spacing):
                    q = (float(x + rs.uniform(-0.3, 0.3) * spacing), float(y + rs.uniform(-0.3, 0.3) * spacing))
                    if cv2.pointPolygonTest(hull, q, True) < -spacing * 0.3:
                        pts.append(q)
            pts = np.array(pts, np.float64)
            tri = Delaunay(pts).simplices
            lab = np.zeros((H, W), np.int32)
            for k, t in enumerate(tri):
                cv2.fillConvexPoly(lab, np.round(pts[t]).astype(np.int32), int(k))
            wire = np.zeros((H, W), bool)
            wire[:, 1:] |= lab[:, 1:] != lab[:, :-1]
            wire[1:] |= lab[1:] != lab[:-1]
            self._mesh_cache[key] = (lab, len(tri), wire)
        return self._mesh_cache[key]

    def hull(self, i, z=1):
        """The face of sitter i as a filled outline (the convex hull of the landmarks)."""
        ty = EYE_Y if z < 2 else int(H * 0.44)
        L = (self.lm[i][:468] - (CX, EYE_Y)) * z + (CX, ty)
        m = np.zeros((H, W), np.uint8)
        cv2.fillConvexPoly(m, cv2.convexHull(L.astype(np.int32)), 1)
        return m > 0

    def points(self, i, z=1, frac=1.0, size=3, seed=0):
        """The geometry on its own: sitter i's landmarks as dots on a `size` grid. frac: share of them shown."""
        ty = EYE_Y if z < 2 else int(H * 0.44)
        L = (self.lm[i][:468] - (CX, EYE_Y)) * z + (CX, ty)
        L = L[rnd(np.arange(468), 3, seed) < frac]
        gy, gx = np.clip(L[:, 1] // size, 0, H // size - 1).astype(np.int64), np.clip(L[:, 0] // size, 0, W // size - 1).astype(np.int64)
        m = np.zeros((H // size, W // size), bool)
        m[gy, gx] = True
        return up(m, size)

    # ------------------------------------------------------------ engines ---
    def cells(self, c, S, P, cell=4, dither="bayer", gain=1.0, gamma=1.0, seed=0):
        """Tone through a palette ramp on a cell grid: the plain pixel portrait."""
        v = cmean(S[..., 0], cell) / 255.0
        if gamma != 1.0:
            v = v ** gamma
        v = np.clip(v * gain, 0, 1)
        gh, gw = v.shape
        if dither == "bayer":
            d = bayer(gh, gw)
        elif dither == "boil":                               # a fifth of the cells re-roll on each tick
            yy, xx = cgrid(gh, gw)
            ep = (c.n // 3 + (hash_u32(yy, xx, 77) % np.uint32(5)).astype(np.int64)) // 5
            d = rnd(yy, xx, ep * 31 + seed)
        else:
            d = 0.5
        return up(ramp(P, v, d), cell), up(cmean(S[..., 1], cell) > 127, cell)

    def relief(self, c, S, cell=4, wash=0.35, tint=None, z=None):
        """Boiling relief: four hard tones, a speckled contour, and a slow colour wash through the mid-tones.
        With z given, the eyes of a head at that zoom are left out of the boil."""
        v0 = cmean(S[..., 0], cell) / 255.0
        gh, gw = v0.shape
        yy, xx = cgrid(gh, gw)
        ep = (c.n // 3 + (hash_u32(yy, xx, 77) % np.uint32(5)).astype(np.int64)) // 5
        boil = 1.0 if z is None else np.clip((eye_cells(cell, z) - 0.9) * 2.5, 0, 1)
        v = v0 + (rnd(yy, xx, ep * 31 + 7) - 0.5) * 0.17 * boil
        tone = (v > 0.18).astype(np.int64) + (v > 0.38) + (v > 0.72)
        gy, gx = np.gradient(v0)
        speck = (np.hypot(gx, gy) > 0.085) & (rnd(yy, xx, ep * 17 + 3) < 0.22 * boil)
        tone = np.where(speck, np.where(tone >= 2, 0, 3), tone)
        img = GREYS[tone]
        ph = yy / gh * 1.3 + xx / gw * 0.4 + c.t * 0.12 + 0.3 * vnoise(xx * 0.05 + 0 * yy, yy * 0.05 + c.t * 0.1 + 0 * xx, 5)
        wi = (ph * 4).astype(np.int64) % 4
        on = bayer(gh, gw) < wash * (0.55 + 0.9 * c.mid)
        wa, wd = (WASH, WASH_D) if tint is None else tint
        img = np.where((on & (tone == 2))[:, :, None], wa[wi], img)
        img = np.where((on & (tone == 1))[:, :, None], wd[wi], img)
        return up(img, cell), up(cmean(S[..., 1], cell) > 127, cell)

    def facets(self, c, S, P, i, z=1, level=2, jitter=0.05, wire=None, anomaly=None):
        """Corrupted icon: the face as flat low-poly facets, a few of them in the wrong colour."""
        lab, nt, edges = self.mesh(i, z, level)
        flat = lab.ravel()
        cnt = np.maximum(np.bincount(flat, minlength=nt), 1)
        v = np.bincount(flat, weights=S[..., 0].ravel(), minlength=nt) / cnt / 255.0
        f = np.bincount(flat, weights=S[..., 1].ravel(), minlength=nt) / cnt > 127
        ids = np.arange(nt)
        v = np.clip(v + (rnd(ids, c.n // 4, 9) - 0.5) * 2 * jitter, 0, 1)
        col = ramp(P, v.astype(np.float32), 0.5)
        if anomaly is not None:
            bad = f & (rnd(ids, c.n // 6, 21) < 0.05 + 0.10 * c.snare)
            col[bad] = anomaly[(hash_u32(ids, 3) % np.uint32(len(anomaly))).astype(np.int64)][bad]
        img = col[lab]
        if wire is not None:
            img[edges] = wire
        return img, f[lab]

    def lamps(self, c, S, P, pitch=12, eq=0.0, size=1.0, flick=0.04, floor=0.0):
        """Lamp lattice on black: one diamond lamp per cell, sized and coloured by the face's tone."""
        v = cmean(S[..., 0], pitch) / 255.0
        gh, gw = v.shape
        yy, xx = cgrid(gh, gw)
        if eq > 0:                                           # treble lights the brow, mids the eyes, bass the jaw
            band = np.where(yy < gh * 0.36, c.high * 1.25, np.where(yy < gh * 0.62, c.mid * 1.1, c.bass)) + 0 * xx
            v = v * (1 - eq + eq * (0.3 + 1.25 * band))
        if flick > 0:
            v = np.where(rnd(yy, xx, c.n) < flick, v * rnd(yy, xx, c.n + 9) * 1.6, v)
        v = np.clip(v, 0, 1)
        if pitch not in self._dm:
            a = np.abs(np.arange(pitch) - (pitch - 1) / 2.0)
            d = a[:, None] + a[None, :]
            self._dm[pitch] = np.tile(d, (H // pitch, W // pitch)).astype(np.float32)
        dm = self._dm[pitch]
        r = np.clip((v - floor) / (1.0 - floor), 0, 1)       # below the floor a lamp is simply off
        R = up(r ** 0.75 * pitch * 0.62 * size, pitch)
        on = (dm <= R) & (R > 0.9)
        glow = (dm <= R + (2.0 if pitch >= 10 else 1.0)) & ~on & (R > (1.6 if floor == 0 else pitch * 0.3))
        img = np.zeros((H, W, 3), np.uint8)
        col = up(ramp(P, v, 0.5), pitch)
        img[on] = col[on]
        img[glow] = up(ramp(P, v * 0.4, 0.5), pitch)[glow]
        return img, up(cmean(S[..., 1], pitch) > 127, pitch)

    def engrave(self, c, S, P, period=6, fg=5, bg=0, vertical=False):
        """Engraved plate: one line per period, swelling where the face is light."""
        v = up(cmean(S[..., 0], 2), 2) / 255.0
        yy, xx = np.arange(H, dtype=np.float32)[:, None], np.arange(W, dtype=np.float32)[None, :]
        a, b = (xx, yy) if vertical else (yy, xx)
        ph = ((a + np.sin(b * 0.035) * 2.0 + v * 5.0) % period) / period      # the lines themselves hold still
        on = np.abs(ph - 0.5) * 2 < v * 1.2 - 0.1
        return np.where(on[:, :, None], P[fg], P[bg]), S[..., 1] > 127

    def signal(self, c, S, P, feat, lit=0.0, cell=4):
        """Idol: a dark slab of a head in which only eyes, nose and mouth carry signal."""
        v = cmean(S[..., 0], cell) / 255.0
        gh, gw = v.shape
        yy, xx = cgrid(gh, gw)
        fig = cmean(S[..., 1], cell) > 127
        f = cmean((feat > 0).astype(np.uint8) * 255, cell) > 70
        show = f | (fig & (rnd(yy // 2, xx // 2, c.n // 3) < lit))
        edge = fig & ~(np.roll(fig, 1, 0) & np.roll(fig, -1, 0) & np.roll(fig, 1, 1) & np.roll(fig, -1, 1))
        img = np.where(show[:, :, None], ramp(P, np.clip(v * 1.15, 0, 1), bayer(gh, gw)),
                       np.where(edge[:, :, None], P[3], np.where(fig[:, :, None], P[1], P[0])))
        return up(img, cell), up(fig, cell)

    def contour(self, S, thresh=0.10, cell=2):
        """Outline drawing of the face (drawn on top in one colour)."""
        v = cmean(S[..., 0], cell) / 255.0
        v = cv2.GaussianBlur(v, (0, 0), 1.6)
        gy, gx = np.gradient(v)
        return up(np.hypot(gx, gy) > thresh / 2.4, cell)

    def wall(self, c, P, detail=0.6, eq=1.0, rate=1.0, tick=0, accent=None):
        """Wall of faces at three scales, lit like an equaliser skyline."""
        img = np.zeros((H, W, 3), np.uint8)
        spec = c.G.spec_s[c.n]
        ep = int(c.beat * rate / 4)
        for my in range(3):
            for mx in range(3):
                r = float(rnd(my, mx, ep * 31 + 5))
                lv = 0 if r > detail else (1 if r > detail * 0.45 else 2)
                k = (1, 2, 4)[lv]
                th, tw = 320 // k, 180 // k
                pitch, cell = ((12, 4), (30, 5), (60, 5))[lv]
                if lv == 1 and rnd(my, mx, ep + 77) < 0.5:
                    pitch, cell = 12, 2
                for ty in range(k):
                    for tx in range(k):
                        y0, x0 = my * 320 + ty * th, mx * 180 + tx * tw
                        hid = int(hash_u32(y0, x0, lv)) % 997
                        flip = tick // (1 + hid % 3) + (c.kick_idx // (2 + hid % 4) if lv else 0)
                        who = self.order[(hid + flip * 7) % self.n]
                        band = int((x0 + tw / 2) / W * 40 + 6)
                        hgt = 1.0 - (y0 + th / 2) / H
                        lit = float(spec[band]) * eq * 1.25 > hgt * 0.85
                        g = 1.05 if lit else 0.28
                        v = self.thumb[pitch][who]
                        fg = self.tfig[pitch][who]
                        v = np.clip(np.where(fg, v, v * 0.5) * g, 0, 1)
                        t = ramp(P, v, bayer(*v.shape))
                        if accent is not None and lit and hid % 11 == 0:
                            t = np.where((v > 0.62)[:, :, None], accent, t)
                        img[y0:y0 + th, x0:x0 + tw] = up(t, cell)
        return img


class Mosher:
    """The datamosh between people.

    A new face never arrives as a clean keyframe. The old picture is pushed
    along a block motion field frame after frame, and the new face blooms
    through it block by block, eyes first, like a video whose I-frame was cut.
    """

    def __init__(self):
        self.S = None

    def step(self, c, target, tick, age, dur, drag=0.2, bs=20, push=1.0, seep=0.0, hard=False, order="eyes"):
        if self.S is None or hard:
            self.S = target.copy()
            return self.S
        gh, gw = H // bs, W // bs
        by = np.arange(gh, dtype=np.float32)[:, None] + 0.5
        bx = np.arange(gw, dtype=np.float32)[None, :] + 0.5
        dx, dy = bx - CX / bs + 0 * by, by - EYE_Y / bs + 0 * bx
        r = np.sqrt(dx * dx + dy * dy) + 1e-3
        th = vnoise(bx * 0.17 + 3.1 + 0 * by, by * 0.17 + 0 * bx, 91 + tick * 7) * 4 * np.pi
        # nothing drifts on its own: the picture is pushed only while a face is arriving and when a drum hits
        hp = getattr(c, "hitp", c.kick)
        arrive = max(0.0, 1.0 - (age + 1.0) / max(dur, 1.0))
        mag = push * (13.0 * hp + 5.0 * arrive)
        rad = push * (11.0 * hp + 3.0 * arrive)
        mvx = (np.round((np.cos(th) * mag * 0.6 + dx / r * rad) / 2) * 2).astype(np.int64)
        mvy = (np.round((np.sin(th) * mag * 0.6 + dy / r * rad + 3.0 * hp * push) / 2) * 2).astype(np.int64)
        moved = mosh(self.S, mvx, mvy, bs)
        if seep > 0:                                        # the new face ghosts up through the smear
            moved = (moved + (target.astype(np.float32) - moved) * seep).astype(np.uint8)
        if order == "scan":                                 # received line by line, top to bottom
            thr = by / gh * 0.86 + rnd(by, bx, tick * 13 + 5) * 0.14 + 0 * bx
        else:                                               # eyes first
            thr = r / r.max() * 0.72 + rnd(by, bx, tick * 13 + 5) * 0.28
        hold = vnoise(bx * 0.21 + 0 * by, by * 0.21 + 0 * bx, 31 + tick) < drag
        fresh = ((age + 1.0) / max(dur, 1.0) >= thr) & ~hold
        self.S = np.where(up(fresh, bs)[:, :, None], target, moved)
        return self.S
