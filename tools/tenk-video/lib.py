"""Pixel + glitch primitives for the TENK piece.

The working canvas is 540x960; the encoder doubles it to 1080x1920 with
nearest-neighbour, so the smallest pixel anything here can draw is a crisp
2x2 block in the final video (which also keeps 4:2:0 chroma pixel-exact).
"""
import io

import numpy as np
from PIL import Image

W, H = 540, 960


# ---------------------------------------------------------------- hashing ---
def hash_u32(a, b=0, c=0):
    with np.errstate(over="ignore"):
        a = np.asarray(a, np.int64).astype(np.uint32)
        b = np.asarray(b, np.int64).astype(np.uint32)
        c = np.asarray(c, np.int64).astype(np.uint32)
        h = a * np.uint32(374761393) + b * np.uint32(668265263) + c * np.uint32(2246822519)
        h = (h ^ (h >> np.uint32(13))) * np.uint32(1274126177)
        h = h ^ (h >> np.uint32(16))
        h = h * np.uint32(2654435761)
        h = h ^ (h >> np.uint32(15))
    return h


def rnd(a, b=0, c=0):
    return (hash_u32(a, b, c) >> np.uint32(8)).astype(np.float32) / np.float32(1 << 24)


def vnoise(x, y, seed=0):
    xi = np.floor(x).astype(np.int64)
    yi = np.floor(y).astype(np.int64)
    xf = (x - xi).astype(np.float32)
    yf = (y - yi).astype(np.float32)
    u = xf * xf * (3 - 2 * xf)
    v = yf * yf * (3 - 2 * yf)
    a = rnd(xi, yi, seed)
    b = rnd(xi + 1, yi, seed)
    c = rnd(xi, yi + 1, seed)
    d = rnd(xi + 1, yi + 1, seed)
    return (a + (b - a) * u) * (1 - v) + (c + (d - c) * u) * v


def fbm(x, y, seed=0, octaves=4, gain=0.5):
    s, amp, tot = 0.0, 1.0, 0.0
    for o in range(octaves):
        s = s + amp * vnoise(x * (1 << o), y * (1 << o), seed + o * 131)
        tot += amp
        amp *= gain
    return s / tot


def grid(cell):
    """(rows, cols) of a cell grid that tiles the canvas exactly."""
    return H // cell, W // cell


def up(a, k):
    return a if k == 1 else a.repeat(k, 0).repeat(k, 1)


def fit(a, cell):
    """Upscale a cell-grid image to the full canvas."""
    return up(a, cell)


# --------------------------------------------------------------- palettes ---
def pal(*hexes):
    return np.array([[int(h[i:i + 2], 16) for i in (1, 3, 5)] for h in hexes], np.uint8)


PAL = {
    "PHOS":  pal("#000000", "#06181a", "#0c3a3a", "#147a6c", "#3fe0b0", "#b8ffe4", "#f4fff9"),
    "COOL":  pal("#000000", "#0a0828", "#1a1266", "#3a2ad8", "#00b8ff", "#8ef4ff", "#ffffff"),
    "HOT":   pal("#0d001a", "#3a0050", "#8a0f6e", "#ff1f6b", "#ff7a1a", "#ffd21f", "#fff6c8"),
    "ACID":  pal("#000000", "#06140a", "#0f3d17", "#1fa32b", "#9dff00", "#e6ff7a", "#ffffff"),
    "VAPOR": pal("#05001a", "#1a0a4a", "#3b1fa8", "#6a5cff", "#19d3ff", "#b6f8ff", "#ffffff"),
    "EMBER": pal("#000000", "#1c0500", "#5a0f00", "#c22a00", "#ff7a00", "#ffc24a", "#fff3d6"),
    "PRISM": pal("#0a0014", "#7c1fff", "#ff006e", "#ff8a00", "#ffe600", "#00e676", "#00b0ff"),
    "BRUT":  pal("#000000", "#000000", "#1c1c1c", "#ff0022", "#ff0022", "#ffffff", "#ffffff"),
    "MONO":  pal("#000000", "#161616", "#3a3a3a", "#6e6e6e", "#a8a8a8", "#dedede", "#ffffff"),
    "ROSE":  pal("#000000", "#1a0016", "#4d0a3e", "#b0126f", "#ff3fa4", "#ffb0dc", "#ffffff"),
}
ACCENT = {"PHOS": "#ff2bd6", "COOL": "#ff2bd6", "HOT": "#00f0ff", "ACID": "#ff00aa", "VAPOR": "#ff3fa4",
          "EMBER": "#00ffd0", "PRISM": "#ffffff", "BRUT": "#ff0022", "MONO": "#ff0022", "ROSE": "#9dff00"}
ACCENT = {k: pal(v)[0] for k, v in ACCENT.items()}

_B8 = np.array([[0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
                [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
                [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
                [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]], np.float32)
_B8 = (_B8 + 0.5) / 64.0


def bayer(h, w, oy=0, ox=0):
    yy = (np.arange(h) + oy) % 8
    xx = (np.arange(w) + ox) % 8
    return _B8[yy[:, None], xx[None, :]]


def ramp(P, v, d=0.5):
    """Map 0..1 to a palette; d in [0,1) is the dither threshold (array or scalar)."""
    n = len(P) - 1
    return P[np.clip((v * n + d).astype(np.int32), 0, n)]


def lum(img):
    return (img[..., 0].astype(np.float32) * 0.30 + img[..., 1] * 0.59 + img[..., 2] * 0.11) / 255.0


def remap(img, P, d=0.5, gain=1.0):
    """Re-colour any image through a palette by luminance (unifies collages)."""
    return ramp(P, np.clip(lum(img) * gain, 0, 1), d)


# ------------------------------------------------------------------- font ---
_FONT = {
    "A": "01110 10001 10001 11111 10001 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01111 10000 10000 10000 10000 10000 01111", "D": "11110 10001 10001 10001 10001 10001 11110",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01111 10000 10000 10011 10001 10001 01111", "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "11111 00100 00100 00100 00100 00100 11111", "J": "00111 00001 00001 00001 10001 10001 01110",
    "K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001", "N": "10001 11001 10101 10101 10011 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 11011 10001", "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 01010 00100 00100 00100 00100", "Z": "11111 00001 00010 00100 01000 10000 11111",
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00110 01000 10000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "10010 10010 10010 11111 00010 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "01110 10000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00001 01110",
    " ": "00000 00000 00000 00000 00000 00000 00000", "-": "00000 00000 00000 11111 00000 00000 00000",
    ".": "00000 00000 00000 00000 00000 01100 01100", "/": "00001 00001 00010 00100 01000 10000 10000",
    ":": "00000 01100 01100 00000 01100 01100 00000", "#": "01010 11111 01010 01010 01010 11111 01010",
    "_": "00000 00000 00000 00000 00000 00000 11111", "+": "00000 00100 00100 11111 00100 00100 00000",
}
FONT = {k: np.array([[c == "1" for c in row] for row in v.split()], bool) for k, v in _FONT.items()}


def text_row(s, gap=1):
    cols = []
    for i, ch in enumerate(s):
        if i:
            cols.append(np.zeros((7, gap), bool))
        cols.append(FONT.get(ch, FONT[" "]))
    return np.concatenate(cols, 1)


def text_stack(s, gap=1):
    rows = []
    for i, ch in enumerate(s):
        if i:
            rows.append(np.zeros((gap, 5), bool))
        rows.append(FONT.get(ch, FONT[" "]))
    return np.concatenate(rows, 0)


def place(mask, rows, cols, top=None, left=None):
    """Centre (or position) a small bool mask on a rows x cols grid."""
    out = np.zeros((rows, cols), bool)
    mh, mw = mask.shape
    top = (rows - mh) // 2 if top is None else top
    left = (cols - mw) // 2 if left is None else left
    y0, x0 = max(top, 0), max(left, 0)
    y1, x1 = min(top + mh, rows), min(left + mw, cols)
    if y1 > y0 and x1 > x0:
        out[y0:y1, x0:x1] = mask[y0 - top:y1 - top, x0 - left:x1 - left]
    return out


# ----------------------------------------------------------------- sprites ---
def sprite_bits(seeds, fill=0.5):
    """seeds (th,tw) -> (th,tw,5,5) bool: mirrored 'invader' creatures."""
    r = np.arange(5)[None, None, :, None]
    c = np.arange(3)[None, None, None, :]
    b = rnd(seeds[:, :, None, None], r * 3 + c, 77) < fill
    return np.concatenate([b, b[..., 1::-1]], -1)


def sprite_layer(tile, cell, margin, seeds, fill=0.5):
    th, tw = seeds.shape
    sp = sprite_bits(seeds, fill).repeat(cell, 2).repeat(cell, 3)
    m = np.zeros((th, tw, tile, tile), bool)
    m[:, :, margin:margin + 5 * cell, margin:margin + 5 * cell] = sp
    return m.transpose(0, 2, 1, 3).reshape(th * tile, tw * tile)


# --------------------------------------------------------------- glitch fx ---
def rgb_split(img, dx, dy=0):
    if dx == 0 and dy == 0:
        return img
    out = img.copy()
    out[..., 0] = np.roll(img[..., 0], (dy, dx), (0, 1))
    out[..., 2] = np.roll(img[..., 2], (-dy, -dx), (0, 1))
    return out


def wobble(img, shift):
    """Shift every row horizontally by shift[row] px (the bass bends the frame)."""
    xx = (np.arange(W)[None, :] - shift[:, None]) % W
    return np.take_along_axis(img, xx[:, :, None], 1)


def tear(img, seed, n, maxshift, step=4, minh=4, maxh=120):
    out = img.copy()
    for i in range(n):
        y0 = int(rnd(seed, i, 1) * H) // step * step
        hh = minh + int(rnd(seed, i, 2) ** 2 * (maxh - minh))
        hh = max(step, hh // step * step)
        dx = int((rnd(seed, i, 3) * 2 - 1) * maxshift) // step * step
        if dx:
            out[y0:y0 + hh] = np.roll(out[y0:y0 + hh], dx, 1)
    return out


def psort(img, lo, hi, break_p=0.0, seed=0, reverse=False, cell=2, axis=0):
    """Threshold pixel sort. Runs of pixels whose luminance sits in [lo,hi] get
    sorted along the axis; break_p randomly cuts runs so the melt stays local."""
    small = img[::cell, ::cell]
    if axis == 1:
        small = small.transpose(1, 0, 2)
    L = lum(small)
    m = (L >= lo) & (L <= hi)
    if break_p > 0:
        hh, ww = L.shape
        m &= rnd(np.arange(hh)[:, None] // 3, np.arange(ww)[None, :], seed) > break_p
    prev = np.zeros_like(m)
    prev[1:] = m[:-1]
    rid = np.cumsum(~m | (m & ~prev), 0)
    key = rid + (1 - L if reverse else L) * 0.999
    order = np.argsort(key, 0, kind="stable")
    out = np.take_along_axis(small, order[:, :, None], 0)
    if axis == 1:
        out = out.transpose(1, 0, 2)
    return up(out, cell)


def mosh(prev, mvx, mvy, bs):
    """Datamosh: rebuild the frame out of the previous one pushed along a
    block-constant motion field (mvx, mvy are int arrays on the block grid)."""
    dy = up(mvy, bs)
    dx = up(mvx, bs)
    yy = (np.arange(H)[:, None] - dy) % H
    xx = (np.arange(W)[None, :] - dx) % W
    return prev[yy, xx]


def stride(img, y0, y1, d, o):
    """Read a band back with the wrong row length / byte offset (databend shear)."""
    band = img[y0:y1]
    hh = band.shape[0]
    flat = band.reshape(-1)
    idx = (np.arange(hh)[:, None] * (W + d) + np.arange(W)[None, :]) * 3 + o
    idx = (idx[:, :, None] + np.arange(3)[None, None, :]) % flat.size
    out = img.copy()
    out[y0:y1] = flat[idx]
    return out


def jpeg_bend(img, seed, q=4, hits=6, cell=2):
    """Real databending: JPEG the frame at brutal quality, flip bytes in the
    entropy-coded scan, decode whatever survives."""
    small = Image.fromarray(np.ascontiguousarray(img[::cell, ::cell]))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=q, subsampling=2)
    data = bytearray(buf.getvalue())
    sos = data.find(b"\xff\xda")
    if sos > 0 and hits > 0:
        start, end = sos + 14, len(data) - 2
        for i in range(hits):
            p = start + int(rnd(seed, i, 5) * (end - start))
            v = int(rnd(seed, i, 6) * 254)
            if data[p] != 0xFF and data[p - 1] != 0xFF and v != 0xFF:
                data[p] = v
    try:
        from PIL import ImageFile
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        dec = np.asarray(Image.open(io.BytesIO(bytes(data))).convert("RGB"))
        if dec.shape != (H // cell, W // cell, 3):
            return img
    except Exception:
        return img
    return up(dec, cell)


def shock(img, age, strength, cx=W // 2, cy=H // 2, bs=30, speed=70.0, width=140.0):
    """Radial shockwave: blocks near the expanding ring get shoved outward."""
    gh, gw = H // bs, W // bs
    by = (np.arange(gh) + 0.5) * bs - cy
    bx = (np.arange(gw) + 0.5) * bs - cx
    r = np.sqrt(by[:, None] ** 2 + bx[None, :] ** 2) + 1e-3
    ring = np.exp(-((r - age * speed) / width) ** 2)
    amp = ring * strength
    dx = (np.round(bx[None, :] / r * amp / 2) * 2).astype(np.int64)
    dy = (np.round(by[:, None] / r * amp / 2) * 2).astype(np.int64)
    return mosh(img, dx, dy, bs)
