"""Flash safety: keep flashing under three a second, and measure it.

    python3 flashsafe.py video.mp4            # report; exit status 1 if it fails

The rule is the general and red flash thresholds of WCAG 2 (after the
broadcast guidance, ITU-R BT.1702): a flash is a pair of opposing changes in
relative luminance of 0.1 or more (or, for saturated red, of 20 in
(R - G - B) x 320), and more than three flashes within any one second are
harmful when they cover a quarter of the screen or more.

The picture is measured on grids of cells (10 x 10 px of the 540-wide
canvas), laid at four offsets half a cell apart, so that flashing cannot
hide between the cells of one grid. Each cell keeps its own count of
transitions in the last second. The video fails when, on any of the grids,
a quarter or more of the cells have flashed more than three times in the
same second.

This is an approximation of those rules, not a certified test (the Harding
test or PEAT): it is meant to catch problems while making the picture.

`Governor` applies the same count while rendering: when a frame would push
too much of the screen past three flashes a second, the offending cells keep
the previous frame's pixels (they read as datamosh blocks), so the flash
still lands everywhere else.
"""
import subprocess
import sys

import numpy as np

LIN = np.where(np.arange(256) / 255.0 <= 0.04045, np.arange(256) / 255.0 / 12.92,
               ((np.arange(256) / 255.0 + 0.055) / 1.055) ** 2.4).astype(np.float32)
WINDOW = 30            # frames in one second
LIMIT = 6              # transitions allowed per cell per second (three flashes)
AREA = 0.25            # share of the screen at which flashing becomes harmful


OFFSETS = ((0, 0), (0, 5), (5, 0), (5, 5))   # grid offsets in px (y, x), half a 10 px cell apart


def linear(img):
    return LIN[img[..., 0]], LIN[img[..., 1]], LIN[img[..., 2]]


def measures(img, cell=10, off=(0, 0), lin=None):
    """Per cell of the grid laid at `off`: relative luminance, and the red measure (R - G - B) x 320 where the
    cell is saturated red."""
    r, g, b = lin if lin is not None else linear(img)
    oy, ox = off
    h, w = (img.shape[0] - oy) // cell * cell, (img.shape[1] - ox) // cell * cell

    def cm(a):
        return a[oy:oy + h, ox:ox + w].reshape(h // cell, cell, w // cell, cell).mean((1, 3))
    R, G, B = cm(r), cm(g), cm(b)
    Y = 0.2126 * R + 0.7152 * G + 0.0722 * B
    sat = R / (R + G + B + 1e-6) >= 0.8
    red = np.where(sat, np.maximum(0.0, R - G - B) * 320.0, 0.0)
    return Y, red


class Tracker:
    """Transitions per cell: a change of `thr` or more against the extreme of the current run, opposite to it."""

    def __init__(self, thr, depth=16):
        self.thr, self.depth = thr, depth
        self.ext = None

    def reset(self):
        self.ext = None

    def propose(self, n, v):
        """Cells that would register a transition at frame n, and how many each has had in the last second."""
        if self.ext is None:
            z = np.zeros(v.shape, bool)
            return z, np.zeros(v.shape, np.int64)
        d = v - self.ext
        new = ((d >= self.thr) & (self.dir != 1)) | ((d <= -self.thr) & (self.dir != -1))
        return new, (self.times > n - WINDOW).sum(-1)

    def commit(self, n, v):
        if self.ext is None:
            self.ext = v.copy()
            self.dir = np.zeros(v.shape, np.int8)
            self.times = np.full(v.shape + (self.depth,), -10 ** 9, np.int64)
            self.k = 0
            return
        d = v - self.ext
        up = (d >= self.thr) & (self.dir != 1)
        dn = (d <= -self.thr) & (self.dir != -1)
        new = up | dn
        if new.any():
            slot = np.argmin(self.times, -1)                 # overwrite the oldest transition
            yy, xx = np.nonzero(new)
            self.times[yy, xx, slot[yy, xx]] = n
        self.dir = np.where(up, 1, np.where(dn, -1, self.dir)).astype(np.int8)
        run_up, run_dn = (self.dir == 1) & ~new, (self.dir == -1) & ~new
        self.ext = np.where(new, v, np.where(run_up, np.maximum(self.ext, v), np.where(run_dn, np.minimum(self.ext, v), self.ext)))

    def count(self, n):
        return (self.times > n - WINDOW).sum(-1) if self.ext is not None else None


class Governor:
    """Hold back the cells that would take too much of the screen past three flashes a second.

    It runs with a margin, so that the finished video passes `check` however it is cut or cropped: it counts
    smaller changes as transitions (0.08 rather than 0.1), allows one transition less per second, keeps the
    flashing share under 12% rather than 25%, and measures that share both over the whole frame and over each
    band of rows in `regions` (px of the canvas, e.g. the middle 4:5 that feeds show of a 9:16 video).

    Every grid in OFFSETS is counted. Holding a cell of one grid changes part of the cells of the others, so
    the frame is measured again after each round of holding until no grid has a new cell to hold."""

    def __init__(self, area=0.12, cell=10, limit=LIMIT - 1, regions=(None, (142, 817)), thr=(0.08, 16.0)):
        self.area, self.cell, self.limit, self.regions, self.thr = area, cell, limit, regions, thr
        self.reset()
        self.held = 0

    def reset(self):
        self.tr = {off: (Tracker(self.thr[0]), Tracker(self.thr[1])) for off in OFFSETS}
        self.prev = None

    def _rows(self, off, n_rows, r):
        if r is None:
            return slice(None)
        c, oy = self.cell, off[0]
        return slice(max(0, (r[0] - oy) // c), min(n_rows, -(-(r[1] - oy) // c)))

    def __call__(self, n, img):
        c = self.cell
        lin = linear(img)
        if self.prev is not None:
            hold = np.zeros(img.shape[:2], bool)
            cur = img
            for _ in range(8):
                grown = False
                for off, trs in self.tr.items():
                    for tr, v in zip(trs, measures(cur, c, off, lin)):
                        new, recent = tr.propose(n, v)
                        cand = new & (recent >= self.limit)
                        if not cand.any():
                            continue
                        busy = cand | (recent >= self.limit + 1)
                        if not any(busy[self._rows(off, busy.shape[0], r)].mean() > self.area for r in self.regions):
                            continue
                        m = np.zeros_like(hold)
                        oy, ox = off
                        m[oy:oy + cand.shape[0] * c, ox:ox + cand.shape[1] * c] = cand.repeat(c, 0).repeat(c, 1)
                        if (m & ~hold).any():
                            hold |= m
                            grown = True
                if not grown:
                    break
                cur = img.copy()
                cur[hold] = self.prev[hold]
                lin = linear(cur)
            if hold.any():
                self.held += 1
                img = cur
        for off, (lum, red) in self.tr.items():
            Y, R = measures(img, c, off, lin)
            lum.commit(n, Y)
            red.commit(n, R)
        self.prev = img
        return img


def check(path, cell=10):
    """Decode a video at 540 px wide and count flashes on every grid in OFFSETS; report the worst."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", path], capture_output=True, text=True).stdout.split(",")
    w0, h0 = int(probe[0]), int(probe[1])
    w, h = 540, int(round(h0 * 540 / w0 / 2)) * 2
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-vf", f"scale={w}:{h}:flags=area", "-f", "rawvideo",
                           "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    trs = {off: (Tracker(0.1), Tracker(20.0)) for off in OFFSETS}
    worst = dict(lum=(0.0, 0), red=(0.0, 0))
    n = 0
    while True:
        buf = ff.stdout.read(w * h * 3)
        if len(buf) < w * h * 3:
            break
        img = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
        lin = linear(img)
        for off, (lum, red) in trs.items():
            Y, R = measures(img, cell, off, lin)
            for key, tr, v in (("lum", lum, Y), ("red", red, R)):
                tr.commit(n, v)
                share = float((tr.count(n) >= LIMIT + 1).mean())
                if share > worst[key][0]:
                    worst[key] = (share, n)
        n += 1
    ff.wait()
    ok = worst["lum"][0] < AREA and worst["red"][0] < AREA
    print(f"{path}: {n} frames. Largest share of the screen flashing more than 3 times a second: "
          f"{worst['lum'][0]:.1%} (at {worst['lum'][1] / 30:.2f} s); red flashes {worst['red'][0]:.1%}. "
          f"Limit {AREA:.0%}: {'PASS' if ok else 'FAIL'}")
    return ok


if __name__ == "__main__":
    sys.exit(0 if all([check(p) for p in sys.argv[1:]]) else 1)
