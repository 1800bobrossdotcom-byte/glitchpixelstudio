"""DEF: the imagined-faces video (SENDER) as a glitch piece for def.social.

The SENDER artwork, with DEF inside it rather than on top of it: the red disc
is stamped into the picture on every 808, DEF's lines are drawn into the
frame in the way each section draws faces (dot matrix, XOR, loading blocks,
lamps), and the glitch chain tears, sorts and moshes them with everything
else. Between hits the type snaps back clean, the same way the eyes do, so
it can be read; on the hits it breaks.

    python3 render_def.py features.npz --cast work/imagined.npz --brand brand --lossless --out def.mkv
    ./encode_cut.sh def.mkv sender.mp3 out.mp4 [first_frame frames [4x5]]

brand/ holds DEF's own files, as served on def.social:
departure-mono-regular.woff2 (/fonts/) and favicon.svg (the disc).

The line timeline is written so that two stretches stand on their own as
ads: frames 2284-3184 (30 s, the roll and the drop) and 2416-2749 (11.1 s).
Both end on def.social and "Make your @name".

Flashing is capped with flashsafe.Governor: wherever the picture would flash
more than three times a second over a large part of the screen, those cells
hold the previous frame instead.
"""
import re
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import render_sender as RS                       # sets the song (tempo, sections) for the shared driver
from flashsafe import Governor
from lib import H, W, pal, rnd, up
from portraits import cgrid
from render import frame_of_beat, main
from render_sender import SEngines, SPost

RED = pal("#ff3b2f")[0]                         # DEF's red: the disc, the record dot, every full stop
WHITE = np.array([255, 255, 255], np.uint8)
INK = np.array([10, 10, 10], np.uint8)
ACC = {"ICE": pal("#ffffff")[0], "INFRA": pal("#ffd21f")[0], "CORAL": pal("#19d3ff")[0],
       "SPECTRAL": pal("#39ff14")[0], "ACID": pal("#ff00aa")[0]}

# (first beat, last beat, lines [(text, size)], how it is drawn, colour, y). Sizes are multiples of 11, the
# font's own pixel grid. Lines sit inside the part of a 9:16 frame that Reels, Stories and a 4:5 feed crop all show.
PHRASES = [
    (24, 32, [("MADE FOR", 66), ("HUMANS.", 66)], "dots", WHITE, 190),
    (32, 48, [("NONE OF THESE", 55), ("PEOPLE EXIST.", 55)], "split", WHITE, 190),
    (48, 64, [("NO BOTS", 66), ("ALLOWED.", 66)], "split", WHITE, 190),
    (64, 80, [("DEF", 154)], "red", RED, 176),
    (80, 96, [("MADE FOR", 66), ("HUMANS.", 66)], "split", ACC["INFRA"], 190),
    (96, 128, [("NO", 66), ("ALGORITHM.", 66)], "load", WHITE, 190),
    (128, 144, [("DEF.SOCIAL", 66)], "split", ACC["SPECTRAL"], 196),
    (144, 160, [("NONE OF THESE", 55), ("PEOPLE EXIST.", 55)], "split", WHITE, 190),
    (160, 184, [("MADE FOR", 66), ("HUMANS.", 66)], "split", ACC["ACID"], 190),
    (184, 208, [("DEF.SOCIAL", 66)], "lamps", None, 196),
    (208, 232, [("NONE OF THESE", 55), ("PEOPLE EXIST.", 55)], "split", WHITE, 190),
    (232, 240, [("NO BOTS", 66), ("ALLOWED.", 66)], "split", WHITE, 190),
    (240, 252, [("DEF.SOCIAL", 66), ("MAKE YOUR @NAME", 44)], "cta", WHITE, 196),
    (252, 256, [("DEF", 154)], "xor", None, 176),
    (256, 268, [("NO ALGORITHM.", 55), ("NO ADS.", 55)], "split", WHITE, 190),
    (268, 272, [("DEF", 154)], "red", RED, 176),
    (272, 288, [("DEF.SOCIAL", 66), ("MAKE YOUR @NAME", 44)], "cta", WHITE, 196),
    (288, 304, [("DEF", 154)], "red", RED, 176),
    (304, 320, [("MAKE YOUR", 66), ("@NAME.", 66)], "split", WHITE, 190),
    (320, 352, [("DEF.SOCIAL", 66)], "cycle", WHITE, 196),
    (352, 384, [("DEF.SOCIAL", 66)], "out", None, 196),
]
CTA_Y = 548                                     # the call to action sits low in the safe area, under the face
DISC_AT = [(12, 270, 452), (8, 150, 300), (8, 390, 548), (16, 270, 452), (10, 270, 330)]   # scale, centre x, y


def svg_pixels(path):
    """A crisp-edged pixel SVG (rects / 1-px path runs) as an RGBA array, pixel for pixel."""
    s = open(path).read()
    vb = [int(float(v)) for v in re.search(r'viewBox="([^"]+)"', s).group(1).split()]
    img = np.zeros((vb[3], vb[2], 4), np.uint8)
    for m in re.finditer(r'<path fill="(#[0-9a-fA-F]{6})" d="([^"]+)"', s):
        col = list(pal(m.group(1))[0]) + [255]
        for x, y, w in re.findall(r"M(\d+) (\d+)h(\d+)v1h-\d+z", m.group(2)):
            img[int(y), int(x):int(x) + int(w)] = col
    return img


class Type:
    """DEF's type (Departure Mono) on its own pixel grid: no anti-aliasing, each full stop a red square."""

    def __init__(self, path):
        self.path, self._f = path, {}

    def line(self, txt, size):
        if size not in self._f:
            self._f[size] = ImageFont.truetype(self.path, size)
        f, u = self._f[size], size // 11
        w = int(round(f.getlength(txt)))
        im = Image.new("L", (w + 4 * u, 14 * u), 0)
        d = ImageDraw.Draw(im)
        d.fontmode = "1"
        d.text((2 * u, 0), txt, font=f, fill=255)
        ink = np.array(im) > 127
        red = np.zeros_like(ink)
        for k, ch in enumerate(txt):
            if ch != ".":
                continue
            x0, x1 = 2 * u + int(round(f.getlength(txt[:k]))), 2 * u + int(round(f.getlength(txt[:k + 1])))
            ys, xs = np.nonzero(ink[:, x0:x1])
            ink[:, x0:x1] = False
            yb, xl = ys.max(), x0 + xs.min()
            red[yb - 2 * u + 1:yb + 1, xl:xl + 2 * u] = True
        return ink[u:13 * u], red[u:13 * u], u          # rows: 2u above the capitals, 2u below the baseline


class Phrase:
    """One phrase laid out on the canvas: ink, red full stops and (for the call to action) its block, as masks."""

    def __init__(self, T, spec):
        self.b0, self.b1, lines, self.mode, self.col, y = spec
        self.ink, self.red, self.block = (np.zeros((H, W), bool) for _ in range(3))
        self.u = lines[0][1] // 11
        for k, (txt, size) in enumerate(lines):
            ink, red, u = T.line(txt, size)
            h, w = ink.shape
            yy = CTA_Y if (self.mode == "cta" and k == 1) else y
            x = (W - w) // 2
            sl = (slice(yy, yy + h), slice(x, x + w))
            self.ink[sl] |= ink
            self.red[sl] |= red
            if self.mode == "cta" and k == 1:
                self.block[sl] = True
            y += h + 2 * u
        self.area = cv2.dilate((self.ink | self.red | self.block).astype(np.uint8),
                               np.ones((2 * self.u + 1, 2 * self.u + 1), np.uint8)) > 0

    def grid(self, m):
        """The mask on the font's own pixel grid (one cell per font pixel)."""
        u = self.u
        return m.reshape(H // u, u, W // u, u).any((1, 3)) if H % u == 0 and W % u == 0 else m[::u, ::u]


def lamp_tile(u, r):
    a = np.abs(np.arange(u) - (u - 1) / 2.0)
    return (a[:, None] + a[None, :]) <= r


class DEngines(SEngines):
    def __init__(self, G):
        super().__init__(G)
        T = Type(f"{BRAND}/departure-mono-regular.woff2")
        self.phr = [Phrase(T, p) for p in PHRASES]
        self.disc = svg_pixels(f"{BRAND}/favicon.svg")
        hits = np.array(sorted(set(G.hits.frames.tolist()) | set(G.imp_frames.tolist())))

        def on_hit(f):                                   # a line lands on the hit at (or just after) its beat
            k = np.searchsorted(hits, f)
            return int(hits[k]) if k < len(hits) and hits[k] - f <= 3 else f
        self.span = [(on_hit(frame_of_beat(p.b0)), on_hit(frame_of_beat(p.b1))) for p in self.phr]


def stamp_disc(img, E, c):
    """The DEF disc, giant, on an 808: red with its letters cut through to the face, then eaten block by block."""
    a = c.imp_age
    if a >= 10 or c.sec == "OUT" or c.imp_idx == 0:
        return img
    s, cx, cy = DISC_AT[c.imp_idx % len(DISC_AT)]
    d = E.disc
    red = (d[..., 3] > 0) & (d[..., 0] > 200) & (d[..., 1] < 100)
    letters = (d[..., 3] > 0) & (d[..., 1] > 200)
    y0, x0 = cy - 16 * s, cx - 16 * s
    big = np.zeros((H, W), bool)
    cut = np.zeros((H, W), bool)
    ys, xs = slice(max(0, y0), min(H, y0 + 32 * s)), slice(max(0, x0), min(W, x0 + 32 * s))
    big[ys, xs] = red.repeat(s, 0).repeat(s, 1)[ys.start - y0:ys.stop - y0, xs.start - x0:xs.stop - x0]
    cut[ys, xs] = letters.repeat(s, 0).repeat(s, 1)[ys.start - y0:ys.stop - y0, xs.start - x0:xs.stop - x0]
    if a >= 3:                                           # it breaks up: XOR, losing blocks every other frame
        yy, xx = cgrid(H // 20, W // 20)
        keep = up(rnd(yy, xx, c.imp_idx * 31 + a // 2) > (a - 3) / 7.0, 20)
        out = img.copy()
        m = big & keep
        out[m] = 255 - out[m]
        return out
    c.disc_red = big                                     # kept red through the flash (DPost)
    out = np.where(big[:, :, None], RED, img)
    return np.where(cut[:, :, None], 255 - img, out)


def shift(m, dy, dx):
    return np.roll(np.roll(m, dy, 0), dx, 1)


def ring(m, r):
    return cv2.dilate(m.astype(np.uint8), np.ones((2 * r + 1, 2 * r + 1), np.uint8)) > 0


def draw_phrase(img, P, c, E, k):
    """Draw phrase P into the frame the way the section draws faces. Type always gets a hard black outline,
    so it reads over any face; the glitch chain then does what it likes to it on the hits."""
    mode, n, u = P.mode, c.n, P.u
    if mode == "cycle":
        mode = ("split", "red", "lamps")[int(E.seq.tick[n]) % 3]
    out = img.copy()
    ink, red = P.ink, P.red
    if mode == "load":                                   # each new face loads, and the line loads with it
        age = int(E.seq.age[n])
        cell = 60 if age < 1 else 30 if age < 3 else 12 if age < 5 else 0
        if cell:
            ink = up(cv2.resize(ink.astype(np.float32), (W // cell, H // cell), interpolation=cv2.INTER_AREA) > 0.2, cell)
            red = red & False
        mode = "split"
    if mode in ("split", "red", "xor", "cta"):
        glyph = ink | red | P.block
        if mode != "xor":                                # misregistered copies either side, like a bad print
            out[shift(glyph, 0, -2 * u)] = pal("#ff2a6d")[0] if mode != "red" else WHITE
            out[shift(glyph, 0, 2 * u)] = pal("#19d3ff")[0]
        out[ring(glyph, u) & ~glyph] = INK
        if mode == "xor":
            out[ink] = 255 - out[ink]
        else:
            if mode == "cta":
                out[P.block & ~ink] = RED
            out[ink] = P.col if mode != "red" else RED
        out[red] = RED
        return out
    # dot matrix / lamps: one dot or diamond lamp per font pixel
    g, gr = P.grid(ink), P.grid(red)
    yy, xx = cgrid(*g.shape)
    if mode == "dots":                                   # the line is plotted as it is imagined, dot by dot
        g = g & (rnd(yy, xx, 5) < min(1.0, (c.beat - P.b0 + 0.5) / 6.0))
    if mode == "out":                                    # the lamps die with the song; the red full stop goes last
        fade = min(1.0, c.loud * 4.0) if c.lb >= 20 else 1.0
        g = g & (rnd(yy // 2, xx // 2, 4243) * 0.9 + 0.1 < fade)
        if n >= c.G.N - 14:
            gr = gr & False
    tile = lamp_tile(u, (u - 1) / 2.0)
    m, mr = np.kron(g, tile).astype(bool), np.kron(gr, tile).astype(bool)
    hh, ww = m.shape
    if mode == "lamps":                                  # lit in PRISM colours, letter by letter
        hues = pal("#7c1fff", "#ff006e", "#ff8a00", "#ffe600", "#00e676", "#00b0ff")
        col = hues[(np.arange(ww) // (7 * u) + int(c.G.hits.idx[n])) % 6][None, :, :].repeat(hh, 0)
        out[:hh, :ww][m] = col[m]
    else:
        if mode == "dots":                               # a dark halo so the dots read over the face
            out[:hh, :ww][ring(m | mr, 2) & ~(m | mr)] = INK
        out[:hh, :ww][m] = WHITE if mode == "dots" else pal("#63b4ff")[0]
    out[:hh, :ww][mr] = RED
    return out


def draw_scene(c, E):
    img = RS.draw_scene(c, E)
    n = c.n
    if c.sec == "OUT" and c.lb >= 20:                    # the face's last lamp goes out: the red full stop is the end
        gh, gw = H // 60, W // 60
        img = img.copy()
        img[(gh // 2 - 1) * 60:(gh // 2) * 60, (gw // 2) * 60:(gw // 2 + 1) * 60] = 0
    c.disc_red = None
    img = stamp_disc(img, E, c)
    c.text_area = None
    for k, (P, (f0, f1)) in enumerate(zip(E.phr, E.span)):
        if f0 <= n < f1:
            img = draw_phrase(img, P, c, E, k)
            c.text_area, c.text_img = P.area, img
    return img


class DPost(SPost):
    WORDS = ("DEF", "DEF.SOCIAL", "MADE FOR HUMANS.", "NO BOTS ALLOWED.", "NO ALGORITHM.", "NO ADS.")

    def __init__(self, G):
        super().__init__(G)
        self.gov = Governor()

    def stamp(self, c, a, st):
        return None                                      # the 808 stamp is the disc, drawn into the picture

    def __call__(self, c, img):
        out = super().__call__(c, img)
        area = getattr(c, "text_area", None)
        hits = self.G.hits
        if area is not None and hits.age[c.n] >= 3 and c.imp_age >= 7:
            out = np.where(area[:, :, None], c.text_img, out)          # between hits the line reads clean
        if getattr(c, "disc_red", None) is not None:      # the strobe flips everything around a steady red disc
            out = np.where(c.disc_red[:, :, None], RED, out)
        return self.gov(c.n, out)


def take_brand():
    if "--brand" not in sys.argv:
        sys.exit("--brand DIR is required (departure-mono-regular.woff2 and favicon.svg from def.social)")
    k = sys.argv.index("--brand")
    path = sys.argv[k + 1]
    del sys.argv[k:k + 2]
    return path


if __name__ == "__main__":
    BRAND = take_brand()
    main(kit=(DEngines, draw_scene, DPost, RS.FXS))
