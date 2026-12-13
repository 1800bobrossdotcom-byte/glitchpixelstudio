"""TENK, portrait edition.

The same song-driven pixel/glitch machine as render.py, but the subject is
people: a cast of aligned faces that cycle on the beat and are datamoshed
into one another. The earlier engines (totem, plasma, tunnel, automaton,
data-rain, bitfields) stay on as the ground the heads stand in.

    python3 faces.py fetch work && python3 faces.py align work
    python3 render_faces.py features.npz --cast work/cast.npz --lossless --out master.mkv
    ./encode.sh master.mkv song.mp3 tenk-faces.mp4

One identity layer over one field per section; the eye-line never moves.
"""
import numpy as np

from lib import ACCENT, H, PAL, W, bayer, grid, hash_u32, lum, pal, ramp, rnd, up
from portraits import ACCENTF, CX, HUES, PALF, Cast, Mosher, cgrid, cmean, dim, eye_cells
from render import SECTIONS, Engines, Post, collage, frame_of_beat, main

FXF = {  # per-section glitch mix (post chain). No raster wobble and no shockwave: the picture holds still
    # between hits, and the hits are flashes (FPost.flash) rather than displacement.
    "INTRO": dict(scell=6, mosh=0.00, sort=0.40, wob=0, shock=0, split=0.4, tear=0.20, storm=0.20, dust=0.0),
    "A1":    dict(scell=4, mosh=0.00, sort=0.60, wob=0, shock=0, split=0.5, tear=0.20, storm=0.25, dust=0.6),
    "B1":    dict(scell=5, mosh=0.15, sort=0.25, wob=0, shock=0, split=0.4, tear=0.30, storm=0.40, dust=0.4),
    "A2":    dict(scell=5, mosh=0.00, sort=0.50, wob=0, shock=0, split=0.5, tear=0.25, storm=0.30, dust=0.3),
    "B2":    dict(scell=3, mosh=0.15, sort=0.45, wob=0, shock=0, split=0.4, tear=0.25, storm=0.30, dust=0.3),
    "A3":    dict(scell=4, mosh=0.00, sort=0.50, wob=0, shock=0, split=0.5, tear=0.20, storm=0.25, dust=0.2),
    "B3":    dict(scell=5, mosh=0.12, sort=0.30, wob=0, shock=0, split=0.4, tear=0.30, storm=0.40, dust=0.3),
    "C":     dict(scell=5, mosh=0.25, sort=0.25, wob=0, shock=0, split=0.6, tear=0.40, storm=0.60, dust=0.2),
    "A4":    dict(scell=4, mosh=0.08, sort=0.60, wob=0, shock=0, split=0.5, tear=0.35, storm=0.50, dust=0.4),
    "OUT":   dict(scell=10, mosh=0.15, sort=0.40, wob=0, shock=0, split=0.3, tear=0.20, storm=0.20, dust=0.0),
}
LAST_HIT = 4619
BRUT_D = pal("#000000", "#000000", "#0e0e0e", "#5a000c", "#5a000c", "#3a3a3a", "#3a3a3a")


def cadence(sec, lb):
    """Beats between face changes."""
    if sec == "C":
        return 1.0 if lb < 32 else 0.5
    if sec == "A4":
        return 2.0 if lb < 48 else 0.5
    return {"A1": 4.0, "B1": 2.0, "A2": 4.0, "B2": 2.0, "A3": 4.0, "B3": 1.0, "OUT": 8.0}[sec]


class Seq:
    """The face clock: which frames bring a new sitter, and how long each one has."""

    def __init__(self, G, hits, cadence=cadence, intro=(0, 8, 16)):
        N = G.N
        ev = {frame_of_beat(b) if b > 0 else 0 for b in intro}
        for name, b0, b1 in SECTIONS[1:]:
            b = float(b0)
            while b < b1:
                ev.add(frame_of_beat(b))
                b += cadence(name, b - b0)
        # the beat grid runs a frame or two ahead of the audible attack: land each change on the hit itself
        snap = np.array(sorted(set(G.imp_frames.tolist()) | set(hits.frames.tolist())))

        def on_hit(f):
            k = np.searchsorted(snap, f)
            return int(snap[k]) if k < len(snap) and snap[k] - f <= 3 else f
        ev = sorted({on_hit(f) for f in ev if f < N})
        self.tick = np.zeros(N, np.int64)
        self.age = np.zeros(N, np.int64)
        self.dur = np.zeros(N, np.int64)
        for k, f in enumerate(ev):
            end = ev[k + 1] if k + 1 < len(ev) else N
            self.tick[f:end] = k
            self.age[f:end] = np.arange(end - f)
            self.dur[f:end] = end - f


class Hits:
    """The drum hits: broadband onsets that stand out from the ones around them. (The kick band alone follows
    the bass slides; these sit on the half-beat grid.) Flashes and datamosh pushes are locked to them."""

    def __init__(self, G, rel=0.75, floor=0.35, gap=4, win=170, rolls=()):
        """rolls: (frame0, frame1) spans (a snare roll, a riser) where every peak counts, as a lighter hit."""
        v, N = G.F["on_all"].astype(np.float32), G.N
        pk = np.array([n for n in range(2, N - 2) if v[n] >= floor and v[n] == v[n - 2:n + 3].max()])
        hits = []
        for n in pk:
            ref = float(np.percentile(v[pk[(pk >= n - win) & (pk <= n + win)]], 85))
            if any(f0 <= n < f1 for f0, f1 in rolls):
                ref = v[n] / 0.8
            if v[n] < rel * ref:
                continue
            if hits and n - hits[-1][0] < gap:
                if v[n] / ref > hits[-1][1]:
                    hits[-1] = (int(n), float(v[n] / ref))
                continue
            hits.append((int(n), float(v[n] / ref)))
        self.frames = np.array([h[0] for h in hits])
        self.age = np.full(N, 999, np.int64)             # frames since the last hit
        self.rel = np.zeros(N, np.float32)               # how far that hit stood out (0.75 .. ~1.5)
        self.pulse = np.zeros(N, np.float32)
        self.idx = np.zeros(N, np.int64)                 # how many hits have landed so far
        for k, (f, s) in enumerate(hits):
            end = hits[k + 1][0] if k + 1 < len(hits) else N
            self.age[f:end] = np.arange(end - f)
            self.idx[f:end] = k + 1
            self.rel[f:end] = s
            self.pulse[f:end] = min(1.0, s) * 0.6 ** np.arange(end - f)


class FEngines(Engines):
    def __init__(self, G):
        super().__init__(G)
        self.K = G.cast = Cast(G.args.cast)
        self.M = Mosher()
        G.hits = Hits(G)
        self.seq = Seq(G, G.hits)


def over(img, fig, field):
    return np.where(fig[:, :, None], img, field)


def rim(fig, cell, width=1):
    """Outline just outside the figure, on the cell grid."""
    f = fig[::cell, ::cell]
    g = f.copy()
    for _ in range(width):
        g = g | np.roll(g, 1, 0) | np.roll(g, -1, 0) | np.roll(g, 1, 1) | np.roll(g, -1, 1)
    return up(g & ~f, cell)


def spectral(c, K, S, P, cell=3):
    """Twins register: mid-tones are replaced by a hue that rotates across the columns."""
    v = cmean(S[..., 0], cell) / 255.0
    gh, gw = v.shape
    yy, xx = cgrid(gh, gw)
    idx = np.clip((v * 6 + bayer(gh, gw)).astype(np.int64), 0, 6)
    img = P[idx]
    hue = HUES[((xx * cell // 30) + (yy * cell // 240) + int(c.beat * 2)) % len(HUES)]
    img = np.where((idx == 3)[:, :, None], hue, img)
    return up(img, cell), up(cmean(S[..., 1], cell) > 127, cell)


# ============================================================ TIMELINE ======
def draw_scene(c, E):
    K, M, G, n = E.K, E.M, c.G, c.n
    tick, age, dur = int(E.seq.tick[n]), int(E.seq.age[n]), int(E.seq.dur[n])
    i = c.face = K.face(tick)
    s, lb = c.sec, c.lb
    c.anchor = 0                           # zoom of the head whose eyes the post chain must leave alone (0 = none)
    c.hitp = float(G.hits.pulse[n])
    c.fill *= 0.35                         # build-ups before the drops stay readable

    if s == "INTRO":                       # a lamp lattice wakes up: 9 lamps wide, then 18, 36, 54
        P = c.storm_pal = PAL["PHOS"]
        pitch = 60 if lb < 8 else 30 if lb < 16 else 15 if lb < 20 else 10
        i = c.face = K.bold[tick % 3]
        S = M.step(c, K.single(i), tick, age, 12, drag=0.0, push=0.3, hard=n == 0)
        img, _ = K.lamps(c, S, P, pitch, size=min(1.15, 0.8 + 0.5 * c.loud), flick=0.03)
        return img

    if s == "A1":                          # boiling relief heads growing out of the spectrogram totem
        P = c.storm_pal = PALF["BOIL"]
        ph = int(lb // 16)
        z = c.anchor = (1, 1.5, 1, 2)[ph]
        tgt = K.quilt(i, tick * 3 + c.kick_idx, 60, 0.12 + 0.3 * c.hat, z) if ph == 2 else K.single(i, z)
        S = M.step(c, tgt, tick, age, 14, drag=0.08, push=0.8, seep=0.04)
        field = E.totem.draw(c, dim(P, 0.5), cell=4, mode=("fall", "center", "fall", "center")[ph],
                             accent=dim(ACCENTF["BOIL"], 0.5))
        if ph == 2:
            img, fig = K.engrave(c, S, P, period=6, fg=6)
        else:
            img, fig = K.relief(c, S, cell=(4, 4, 4, 2)[ph], z=z)
        return over(img, fig, field)

    if s == "B1":                          # the drop: every new face loads progressively, then shatters to facets
        r = min(1.0, c.since_bar / 10.0)
        if lb < 32:
            P = c.storm_pal = PALF["MOSH"]
            c.anchor = 1.5
            tgt = K.quilt(i, tick, 60, 0.3, 1.5) if tick % 4 == 3 else K.single(i, 1.5)
            S = M.step(c, tgt, tick, age, min(dur, 12), drag=0.2, push=1.2, seep=0.05)
            cell = 60 if age < 1 else 30 if age < 3 else 12 if age < 5 else 6 if age < 8 else 4
            img, fig = K.cells(c, S, P, cell, "bayer" if cell <= 6 else "none", gain=1.08)
            m = rim(fig, 6) if cell <= 6 else None
            if m is not None:
                img[m] = ACCENTF["MOSH"]
            field = E.plasma.draw(c, dim(P, 0.5), levels=(60, 30, 15), refine=r, bands=1.7, scroll=c.t * 0.3)
            return over(img, fig | (m if m is not None else False), field)
        P = c.storm_pal = PAL["HOT"]
        c.sym = 0 if lb < 48 else 1                      # last four bars: every head is folded into a symmetric one
        z = c.anchor = 1.5 if lb < 48 else 1
        S = M.step(c, K.single(i, z), tick, age, min(dur, 10), drag=0.18, push=1.2, seep=0.05)
        level = 0 if age < 2 else 1 if age < 4 else 2
        img, fig = K.facets(c, S, P, i, z, level, jitter=0.05, wire=ACCENT["HOT"] if c.kick > 0.55 else None,
                            anomaly=pal("#00f0ff", "#ffffff"))
        if level == 2:                                   # photocopy halftone printed through the facets
            tone, _ = K.cells(c, S, P, 3, "bayer")
            img = np.where((bayer(H // 3, W // 3, n // 4, n // 4).repeat(3, 0).repeat(3, 1) < 0.45)[:, :, None], tone, img)
        field = E.plasma.draw(c, dim(P, 0.45), levels=(60, 30, 15, 5), refine=r, bands=2.5, scroll=c.t * 0.3)
        return over(img, fig, field)

    if s == "A2":                          # a wall of sitters lit like an equaliser, then one steps forward
        P = c.storm_pal = PALF["SEANCE"]
        acc = ACCENTF["SEANCE"]
        if lb < 16:
            M.step(c, K.single(i), tick, age, 1, hard=True)
            return K.wall(c, P, detail=0.35 + 0.5 * lb / 16.0, eq=1.15, tick=tick + c.kick_idx // 2, accent=acc)
        field = K.wall(c, dim(P, 0.5), detail=0.95, eq=1.3, tick=tick + c.kick_idx // 2)
        z = c.anchor = 1 if lb < 24 else 1.5
        S = M.step(c, K.single(i, z), tick, age, 16, drag=0.08, push=0.8, seep=0.04)
        img, fig = K.cells(c, S, P, 3, "boil", gain=1.05)
        m = rim(fig, 6)
        img[m] = acc
        return over(img, fig | m, field)

    if s == "B2":                          # twins: two people share one head along a seam the bass bends
        P = c.storm_pal = PALF["SPECTRAL"]
        c.anchor = 1.5
        j = K.face(tick // 2, 3) if tick % 2 else K.face(tick + 1, 5)
        band = np.arange(H) // 60
        seam = CX + ((hash_u32(band, tick, 5) % np.uint32(5)).astype(np.int64) - 2) * 18 + (tick % 3 - 1) * 24
        S = M.step(c, K.split(i, j, seam, 1.5), tick, age, min(dur, 12), drag=0.18, bs=30,
                   push=1.1, seep=0.05)
        img, fig = spectral(c, K, S, P)
        m = rim(fig, 6, 1)
        img[m] = ACCENTF["SPECTRAL"]
        field = E.tunnel.draw(c, dim(P, 0.5), accent=dim(ACCENTF["SPECTRAL"], 0.4))
        return over(img, fig | m, field)

    if s == "A3":                          # idol: a dark head, only eyes / nose / mouth carry signal
        P = c.storm_pal = PALF["REQUIEM"]
        acc = ACCENTF["REQUIEM"]
        z = 1.5
        S = M.step(c, K.single(i, z), tick, age, 10, drag=0.06, push=0.5)
        lit = max(0.0, 1.0 - c.imp_age / 34.0) ** 1.5
        img, fig = K.signal(c, S, P, K.feat(i, z), lit * 0.95, cell=4)
        caged = 16 <= lb < 24             # for two bars the ember swarm lives inside the skull
        f4 = fig[::4, ::4]
        field = E.brain.draw(c, P, accent=acc, void=~f4 if caged else f4)
        if caged:
            return np.where((fig & (field.max(-1) > 40))[:, :, None], field, img)
        ln = K.contour(S) & fig if lit > 0.05 else None
        if ln is not None:
            img[ln] = acc
        return over(img, fig, field)

    if s == "B3":                          # lamp-lattice heads, one per beat, lit in three bands by the mix
        P = c.storm_pal = PAL["PRISM"]
        pitch = (12, 10, 15, 12, 10, 12, 15, 10)[int(lb // 4) % 8]
        z = c.anchor = 1.5 if int(lb // 8) % 2 else 1
        S = M.step(c, K.single(i, z), tick, age, 6, drag=0.2, bs=30, push=1.2, seep=0.08)
        img, fig = K.lamps(c, S, P, pitch, eq=0.6, size=1.25, floor=0.24)
        field = E.curtain.draw(c, dim(P, 0.2))
        return np.where((fig | (img.max(-1) > 0))[:, :, None], img, field)

    if s == "C":                           # the peak: exquisite-corpse heads in black / white / red
        P = c.storm_pal = PAL["BRUT"]
        idx = [K.face(tick, 5), K.face(tick // 4, 2), K.face(tick, 7), K.face(tick // 2, 9), K.face(tick, 11)]
        z = c.anchor = 1.5 if lb < 32 else 2
        S = M.step(c, K.bands(idx, z), tick, age, 5, drag=0.3, bs=30, push=1.5, seep=0.1)
        if lb < 32:
            if int(lb // 8) % 2 == 0:
                img, fig = K.cells(c, S, P, 5, "none", gain=1.1)
            else:
                img, fig = K.engrave(c, S, P, period=10, fg=5)
                img[rim(fig, 5)] = P[3]
            return over(img, fig, E.bits.draw(c, BRUT_D))
        # one patchwork head: every block of it drawn by a different engine, bitfields leaking through
        d = bayer(H // 4, W // 4).repeat(4, 0).repeat(4, 1)
        memo = {}

        def once(k, f):
            if k not in memo:
                memo[k] = f()
            return memo[k]
        poster = lambda: once(0, lambda: K.cells(c, S, P, 5, "none", gain=1.1)[0])
        c.anchor, c.anchor_img = z, poster()                 # the patchwork keeps one pair of eyes
        plate = lambda: once(1, lambda: K.engrave(c, S, P, period=10, fg=5)[0])
        lamp = lambda: once(2, lambda: ramp(P, K.lamps(c, S, PAL["MONO"], 15)[0].max(-1) / 255.0, d))
        poly = lambda: once(3, lambda: K.facets(c, S, P, idx[1], z, 2, jitter=0.08)[0])
        layers = [poster, plate, lamp, poly, poster, plate,
                  lambda: E.bits.draw(c, P, seed=3), lambda: K.wall(c, P, detail=0.9, eq=1.3, tick=tick)]
        return collage(c, layers, 77, rate=1.0 if lb < 48 else 2.0)

    if s == "A4":                          # everyone again, in other colours, then quick cuts
        ph = int(lb // 16)
        if ph == 0:
            P = c.storm_pal = PAL["ROSE"]
            c.anchor = 1.5
            S = M.step(c, K.single(i, 1.5), tick, age, 12, drag=0.08, push=0.8, seep=0.04)
            img, fig = K.relief(c, S, cell=2, z=1.5, tint=(pal("#b0126f", "#ff3fa4", "#ffb0dc", "#9dff00"),
                                                           pal("#4d0a3e", "#4d0a3e", "#b0126f", "#1a0016")))
            field = E.totem.draw(c, dim(P, 0.5), cell=2, fpr=0.5, mode="center", accent=dim(ACCENT["ROSE"], 0.5))
            return over(img, fig, field)
        if ph == 1:
            P = c.storm_pal = PAL["VAPOR"]
            M.step(c, K.single(i), tick, age, 1, hard=True)
            return K.wall(c, P, detail=0.9, eq=1.2, tick=tick * 2 + c.kick_idx, accent=ACCENT["VAPOR"])
        if ph == 2:
            P = c.storm_pal = PAL["PHOS"]
            S = M.step(c, K.single(i, 2), tick, age, 8, drag=0.06, push=0.5)
            lit = max(0.0, 1.0 - c.imp_age / 30.0) ** 1.5
            img, fig = K.signal(c, S, P, K.feat(i, 2), lit * 0.95, cell=4)
            return over(img, fig, E.brain.draw(c, P, accent=ACCENT["PHOS"], void=fig[::4, ::4]))
        c.anchor = (1, 1.5, 2)[tick % 3]
        S = M.step(c, K.single(i, (1, 1.5, 2)[tick % 3]), tick, age, 4, drag=0.3, bs=30, push=1.4, seep=0.1)
        k = tick % 6
        if k == 0:
            P = c.storm_pal = PAL["HOT"]
            return K.facets(c, S, P, i, (1, 1.5, 2)[tick % 3], 2, anomaly=pal("#00f0ff", "#ffffff"))[0]
        if k == 1:
            P = c.storm_pal = PAL["PRISM"]
            return K.lamps(c, S, P, 12, eq=0.6, size=1.25, floor=0.24)[0]
        if k == 2:
            P = c.storm_pal = PAL["ACID"]
            return K.engrave(c, S, P, period=6, fg=4)[0]
        if k == 3:
            P = c.storm_pal = PAL["BRUT"]
            return K.cells(c, S, P, 5, "none", gain=1.1)[0]
        if k == 4:
            P = c.storm_pal = PALF["SPECTRAL"]
            return spectral(c, K, S, P)[0]
        c.storm_pal = PALF["BOIL"]
        return K.relief(c, S, cell=4, wash=0.6)[0]

    # ---- OUT: everyone at once. The filter closes, the average face is all that is left ----
    P = c.storm_pal = PAL["PHOS"]
    fade = min(1.0, lb / 36.0)
    S = M.step(c, K.quilt(None, tick * 5 + int(c.beat), 60, 0.22 * (1 - fade)), tick, age, 18, drag=0.12, bs=30,
               push=0.5, seep=0.06)
    if n < LAST_HIT:
        cell = (4, 6, 10, 12, 20, 30)[min(5, int(lb / 7.0))]
        img, fig = K.cells(c, S, P, cell, "bayer" if cell <= 12 else "none", gain=1.05)
        return over(img, fig, (img.astype(np.float32) * 0.45).astype(np.uint8))
    img, _ = K.cells(c, K.mean, P, 60, "none", gain=1.1)
    gh, gw = grid(60)
    by, bx = cgrid(gh, gw)
    life = rnd(by, bx, 4242) * 0.9 + 0.1
    if n < G.N - 14:
        life[gh // 2, gw // 2] = 0.0                      # one last pixel outlives the fade
    return img * up(life < min(1.0, c.loud * 2.1), 60)[:, :, None].astype(np.uint8)


def expose(img, q):
    """Burn everything brighter than the q-th percentile to white (a hard-edged flash, no fades)."""
    L = lum(img)
    thr = max(0.04, float(np.percentile(L[::4, ::4], q)))
    return np.where((L > thr)[:, :, None], np.uint8(255), img)


class FPost(Post):
    WORDS = ()                                           # no type anywhere in this edition

    def __call__(self, c, img):
        return self.flash(c, self.anchored(c, img))

    def flash(self, c, img):
        """Every hit is a flash. An 808 is a strobe: white-out, negative, then three decaying bursts.
        A drum hit burns the lit part of the picture white for a frame or two, harder the more it stands out."""
        a, hits, n = c.imp_age, self.G.hits, c.n
        if a < 7:
            if a == 1:
                return 255 - img
            if a % 2 == 0:
                return expose(img, (25, 0, 45, 0, 65, 0, 82)[a])
            return img
        ha, hr = int(hits.age[n]), float(hits.rel[n])
        if c.sec == "OUT" and c.lb > 16:
            return img
        if hr >= 0.9:
            if ha < 3:
                return expose(img, (30, 62, 85)[ha])
        elif ha < 2:
            return expose(img, (55, 82)[ha])
        return img

    def anchored(self, c, img):
        """Identity anchors hold still while the texture churns: whatever the glitch chain does to the
        picture, the eyes come through it untouched, in a ragged window of cells."""
        out = super().__call__(c, img)
        z = getattr(c, "anchor", 0)
        if not z or c.overlay is not None or c.drop > 0.2 or c.imp_age < 3:
            return out
        img = getattr(c, "anchor_img", img)
        if c.sym:
            img = np.concatenate([img[:, :W // 2], img[:, W // 2 - 1::-1]], 1)
        d = eye_cells(6, z)
        yy, xx = cgrid(*d.shape)
        keep = d + (rnd(yy, xx, getattr(c, "face", 0)) - 0.5) * 0.5 < 1.0 - 0.7 * c.fill
        return np.where(up(keep, 6)[:, :, None], img, out)

    def stamp(self, c, a, st):
        """An 808 impact stamps the incoming sitter as a giant 1-bit face."""
        K = self.G.cast
        i = getattr(c, "face", 0)
        v, fg = K.thumb[30][i], K.tfig[30][i]
        if not fg.any():
            return None
        yy, xx = cgrid(*v.shape)
        m = fg & (v > np.median(v[fg])) & (rnd(yy, xx, c.n // 2) > (a - 3) / 7.0)
        return up(m, 30)


if __name__ == "__main__":
    main(kit=(FEngines, draw_scene, FPost, FXF))
