"""SENDER: the imagined-faces edition.

The portrait machine of render_faces.py, set to another song and cast with
people who never existed (imagine.py). The picture holds still between drum
hits; every hit is a flash and every 808 a strobe. No type anywhere.

    python3 analyze.py sender.wav features.npz 164
    python3 imagine.py work 144
    python3 render_sender.py features.npz --cast work/imagined.npz --lossless --out master.mkv
    ./encode.sh master.mkv sender.mp3 sender-imagined.mp4

The arc follows how a face gets imagined: plotted points, a mesh, flat
planes, skin; then the invented people arrive like transmissions, pair up,
are printed, lit, crowded onto a wall, and broken across the drop.
"""
import numpy as np

import render
from lib import ACCENT, H, PAL, W, bayer, grid, hash_u32, pal, ramp, rnd, up
from portraits import ACCENTF, CX, PALF, Cast, Mosher, cgrid, dim

SECTIONS_S = [("INTRO", 0, 32), ("BUILD", 32, 64), ("V1", 64, 96), ("V2", 96, 160), ("V3", 160, 208),
              ("RISE", 208, 224), ("DROP", 224, 288), ("DROP2", 288, 352), ("OUT", 352, 384)]
render.configure(164.0, 0.035, SECTIONS_S)          # before anything derives frames from beats

from render import Engines, collage, frame_of_beat, main, make_ctx  # noqa: E402
from render_faces import BRUT_D, FPost, Hits, Seq, over, rim, spectral  # noqa: E402

FXS = {  # post chain per section: nothing bends or drifts, the datamosh lives in Mosher and moves only on hits
    "INTRO": dict(scell=6, mosh=0, sort=0.00, wob=0, shock=0, split=0.0, tear=0.00, storm=0.00, dust=0.0),
    "BUILD": dict(scell=4, mosh=0, sort=0.30, wob=0, shock=0, split=0.4, tear=0.15, storm=0.25, dust=0.5),
    "V1":    dict(scell=4, mosh=0, sort=0.55, wob=0, shock=0, split=0.5, tear=0.15, storm=0.25, dust=0.2),
    "V2":    dict(scell=5, mosh=0, sort=0.35, wob=0, shock=0, split=0.4, tear=0.25, storm=0.40, dust=0.4),
    "V3":    dict(scell=4, mosh=0, sort=0.35, wob=0, shock=0, split=0.4, tear=0.25, storm=0.40, dust=0.3),
    "RISE":  dict(scell=5, mosh=0, sort=0.20, wob=0, shock=0, split=0.5, tear=0.30, storm=0.60, dust=0.3),
    "DROP":  dict(scell=5, mosh=0, sort=0.25, wob=0, shock=0, split=0.6, tear=0.35, storm=0.60, dust=0.3),
    "DROP2": dict(scell=4, mosh=0, sort=0.25, wob=0, shock=0, split=0.6, tear=0.35, storm=0.60, dust=0.3),
    "OUT":   dict(scell=10, mosh=0, sort=0.30, wob=0, shock=0, split=0.3, tear=0.15, storm=0.20, dust=0.0),
}
PALS = {
    "ICE":   pal("#000000", "#06122b", "#0f2f6b", "#1f6fd1", "#63b4ff", "#c9e6ff", "#ffffff"),
    "INFRA": pal("#050308", "#1a0f2e", "#3d1a4a", "#8a1c2c", "#e0401a", "#f2c9a0", "#fff6e8"),
    "CORAL": pal("#020406", "#062a30", "#0d5257", "#c2452d", "#f08a5d", "#f4dcc0", "#fffaf0"),
    "NIGHT": pal("#000000", "#10062e", "#2b0f6b", "#5a2ad8", "#a98bff", "#e4dcff", "#ffffff"),
}
ACC = {k: pal(v)[0] for k, v in {"ICE": "#ff2bd6", "INFRA": "#ffd21f", "CORAL": "#19d3ff", "NIGHT": "#39ff14"}.items()}


def cadence(sec, lb):
    """Beats between face changes."""
    if sec == "V3":
        return 2.0 if lb < 24 else 1.0
    if sec == "RISE":
        return 2.0 if lb < 12 else 0.5
    if sec == "DROP":
        return 1.0 if lb < 48 else 0.5
    if sec == "DROP2":
        return 1.0 if lb < 32 else 0.5
    return {"BUILD": 4.0, "V1": 4.0, "V2": 2.0, "OUT": 8.0}[sec]


class SEngines(Engines):
    def __init__(self, G):
        super().__init__(G)
        self.K = G.cast = Cast(G.args.cast)
        self.M = Mosher()
        rise = [(frame_of_beat(b0), frame_of_beat(b1)) for nm, b0, b1 in SECTIONS_S if nm == "RISE"]
        G.hits = hits = Hits(G, rolls=rise)
        self.seq = Seq(G, hits, cadence=cadence, intro=(0, 8, 16, 24))
        # frame of the last hit (drum or 808): everything that used to drift is sampled there and held
        last = np.arange(G.N)
        ev = np.zeros(G.N, bool)
        ev[hits.frames] = True
        ev[G.imp_frames] = True
        cur = 0
        for n in range(G.N):
            if ev[n]:
                cur = n
            last[n] = cur
        G.hold = last
        sub = G.env["sub"]
        G.sub_held = np.array([float(sub[f:f + 3].max()) for f in last], np.float32)
        self.G = G

    def held(self, c):
        """The frame as it stood at the last hit: grounds are drawn from it, so they step instead of flowing."""
        return make_ctx(self.G, int(self.G.hold[c.n]), FXS)


def dots(img, m, col):
    img = img.copy()
    img[m] = col
    return img


# ============================================================ TIMELINE ======
def draw_scene(c, E):
    K, M, G, n = E.K, E.M, c.G, c.n
    tick, age, dur = int(E.seq.tick[n]), int(E.seq.age[n]), int(E.seq.dur[n])
    i = c.face = K.face(tick)
    s, lb = c.sec, c.lb
    c.anchor = 0
    hp = c.hitp = float(G.hits.pulse[n])
    hk = int(G.hits.idx[n])
    # the post chain keys its blocks, tears and chroma split off these: give it the hits, not the bass slides
    c.kick, c.snare, c.kick_idx = hp, hp * 0.9, hk
    c.fill = c.fill * 0.5 if s == "RISE" else 0.0
    ch = E.held(c)

    if s == "INTRO":                       # a face is imagined: points, then a mesh, then planes, then skin
        P = c.storm_pal = PALS["ICE"]
        ph = int(lb // 8)
        z = 1.5
        S = M.step(c, K.single(i, z), tick, age, 1, hard=True)
        black = np.zeros((H, W, 3), np.uint8)
        if ph == 0:
            return dots(black, K.points(i, z, (1 + int(lb)) / 8.0, size=6, seed=1), P[6])
        lab, nt, wire = K.mesh(i, z, 1 if ph < 3 else 2)
        hull = K.hull(i, z)
        if ph == 1:
            grow = rnd(lab, 5, 0) < (1 + int((lb - 8) * 2)) / 16.0          # the mesh is drawn triangle by triangle
            img = dots(black, wire & grow & hull, P[4])
        else:
            img, fig = K.facets(c, S, P, i, z, 1 if ph < 3 else 2, jitter=0.0)
            k = (1 + int((lb - 16) * 2)) / 16.0 if ph == 2 else 1.0
            img = np.where(((rnd(lab, 7, 0) < k) & fig)[:, :, None], img, black)
            if ph == 3:                                                      # skin prints through the planes
                tone, _ = K.cells(c, S, P, 3, "bayer")
                thr = 0.6 * (1 + int((lb - 24) * 2)) / 16.0
                show = (bayer(H // 3, W // 3).repeat(3, 0).repeat(3, 1) < thr) & fig
                img = np.where(show[:, :, None], tone, img)
            else:
                img = dots(img, wire & hull, P[2])
        return dots(img, K.points(i, z, 1.0 if ph < 3 else 0.35, size=3 if ph > 1 else 6, seed=1), P[6])

    if s == "BUILD":                       # the imagined arrive like transmissions, line by line
        P = c.storm_pal = PALS["ICE"]
        z = c.anchor = 1 if lb < 16 else 1.5
        S = M.step(c, K.single(i, z), tick, age, min(dur, 22), drag=0.0, push=0.7, order="scan")
        img, fig = K.cells(c, S, P, 4 if lb < 16 else 3, "bayer", gain=1.06)
        m = rim(fig, 6)
        img[m] = ACC["ICE"]
        field = E.totem.draw(ch, dim(P, 0.45), cell=4, mode="fall", accent=dim(ACC["ICE"], 0.5))
        return over(img, fig | m, field)

    if s == "V1":                          # idol: a dark head; each 808 lights the whole face, then only its features
        P = c.storm_pal = PALS["INFRA"]
        acc = ACC["INFRA"]
        z = 1.5 if lb < 16 else 2
        S = M.step(c, K.single(i, z), tick, age, 10, drag=0.06, push=0.5)
        lit = (1.0, 1.0, 0.85, 0.7, 0.5, 0.3, 0.15)[min(6, c.imp_age // 6)] if c.imp_age < 40 else 0.0
        img, fig = K.signal(ch, S, P, K.feat(i, z), lit * 0.95, cell=4)
        field = E.brain.draw(c, dim(P, 0.8), accent=acc, void=fig[::4, ::4])
        if lit > 0.4:
            ln = K.contour(S) & fig
            img[ln] = acc
        return over(img, fig, field)

    if s == "V2":
        if lb < 32:                        # every new face loads progressively: 9 cells wide, 18, 45, 90, 135
            P = c.storm_pal = PALS["CORAL"]
            c.anchor = 1.5
            tgt = K.quilt(i, tick, 60, 0.28, 1.5) if tick % 4 == 3 else K.single(i, 1.5)
            S = M.step(c, tgt, tick, age, min(dur, 12), drag=0.2, push=1.2, seep=0.05)
            cell = 60 if age < 1 else 30 if age < 3 else 12 if age < 5 else 6 if age < 8 else 4
            img, fig = K.cells(c, S, P, cell, "bayer" if cell <= 6 else "none", gain=1.08)
            m = rim(fig, 6) if cell <= 6 else None
            if m is not None:
                img[m] = ACC["CORAL"]
            field = E.plasma.draw(ch, dim(P, 0.45), levels=(60, 30, 15), refine=1.0, bands=1.7, scroll=ch.t * 0.3)
            return over(img, fig | (m if m is not None else False), field)
        P = c.storm_pal = PALF["SPECTRAL"]  # twins: two imagined people share one head
        c.anchor = 1.5
        j = K.face(tick // 2, 3) if tick % 2 else K.face(tick + 1, 5)
        band = np.arange(H) // 60
        seam = CX + ((hash_u32(band, tick, 5) % np.uint32(5)).astype(np.int64) - 2) * 18 + (tick % 3 - 1) * 24
        S = M.step(c, K.split(i, j, seam, 1.5), tick, age, min(dur, 12), drag=0.18, bs=30, push=1.1, seep=0.05)
        img, fig = spectral(c, K, S, P)
        m = rim(fig, 6, 1)
        img[m] = ACCENTF["SPECTRAL"]
        field = E.tunnel.draw(ch, dim(P, 0.45), accent=dim(ACCENTF["SPECTRAL"], 0.4))
        return over(img, fig | m, field)

    if s == "V3":
        if lb < 24:                        # printed: engraved heads in front of the crowd they were drawn from
            P = c.storm_pal = PAL["ACID"]
            z = c.anchor = 1.5 if int(lb // 8) % 2 == 0 else 1
            S = M.step(c, K.single(i, z), tick, age, min(dur, 12), drag=0.12, push=1.0, seep=0.04)
            img, fig = K.engrave(c, S, P, period=6, fg=5)
            m = rim(fig, 6)
            img[m] = ACCENT["ACID"]
            field = K.wall(c, dim(P, 0.4), detail=0.9, eq=1.2, tick=hk // 2)
            return over(img, fig | m, field)
        P = c.storm_pal = PAL["PRISM"]     # lit: lamp-lattice heads, one a beat, in three bands by the mix
        pitch = (12, 10, 15, 12, 10, 12)[int((lb - 24) // 4) % 6]
        z = c.anchor = 1.5 if int(lb // 8) % 2 else 1
        S = M.step(c, K.single(i, z), tick, age, 6, drag=0.2, bs=30, push=1.2, seep=0.08)
        img, fig = K.lamps(ch, S, P, pitch, eq=0.6, size=1.25, floor=0.24, flick=0)
        field = E.curtain.draw(ch, dim(P, 0.18))
        return np.where((fig | (img.max(-1) > 0))[:, :, None], img, field)

    if s == "RISE":                        # everyone at once: the wall gets finer with the roll, then single heads
        if lb < 12:
            P = c.storm_pal = PAL["VAPOR"]
            M.step(c, K.single(i), tick, age, 1, hard=True)
            return K.wall(c, P, detail=0.25 + 0.75 * lb / 12.0, eq=1.5, tick=hk, accent=ACCENT["VAPOR"])
        P = c.storm_pal = PAL["MONO"]
        z = c.anchor = (1, 1.5, 2, 1.5)[tick % 4]
        S = M.step(c, K.single(i, z), tick, age, 1, hard=True)
        return K.cells(c, S, P, (12, 10, 6, 5, 4, 4, 3, 3)[min(7, int((lb - 12) * 2))], "none", gain=1.1)[0]

    if s == "DROP":
        if lb < 32:                        # the drop: low-poly heads, a new one every beat, printed through
            P = c.storm_pal = PAL["HOT"]
            c.sym = 0 if lb < 24 else 1                   # last two bars: folded into symmetric heads
            z = c.anchor = 1.5 if lb < 24 else 1
            S = M.step(c, K.single(i, z), tick, age, min(dur, 8), drag=0.18, push=1.3, seep=0.05)
            level = 0 if age < 2 else 1 if age < 4 else 2
            img, fig = K.facets(ch, S, P, i, z, level, jitter=0.04, wire=ACCENT["HOT"] if hp > 0.5 else None,
                                anomaly=pal("#00f0ff", "#ffffff"))
            if level == 2:
                tone, _ = K.cells(c, S, P, 3, "bayer")
                img = np.where((bayer(H // 3, W // 3, hk, hk).repeat(3, 0).repeat(3, 1) < 0.45)[:, :, None], tone, img)
            field = E.plasma.draw(ch, dim(P, 0.4), levels=(60, 30, 15, 5), refine=1.0, bands=2.5, scroll=ch.t * 0.3)
            return over(img, fig, field)
        P = c.storm_pal = PAL["BRUT"]      # exquisite corpse: brow, eyes, nose, mouth, chin from five of them
        idx = [K.face(tick, 5), K.face(tick // 4, 2), K.face(tick, 7), K.face(tick // 2, 9), K.face(tick, 11)]
        z = c.anchor = 1.5 if lb < 48 else 2
        S = M.step(c, K.bands(idx, z), tick, age, 5, drag=0.3, bs=30, push=1.5, seep=0.1)
        if int(lb // 8) % 2 == 0:
            img, fig = K.cells(c, S, P, 5, "none", gain=1.1)
        else:                                             # red plate: the flashes have somewhere to go
            img, fig = K.engrave(c, S, P, period=10, fg=3)
            img[rim(fig, 5)] = P[5]
        return over(img, fig, E.bits.draw(c, BRUT_D))

    if s == "DROP2":
        if lb < 32:                        # one patchwork head: every block of it drawn by a different engine
            P = c.storm_pal = PAL["BRUT"] if lb < 16 else PALS["NIGHT"]
            idx = [K.face(tick, 5), K.face(tick // 4, 2), K.face(tick, 7), K.face(tick // 2, 9), K.face(tick, 11)]
            z = 1.5
            S = M.step(c, K.bands(idx, z), tick, age, 5, drag=0.3, bs=30, push=1.5, seep=0.1)
            d = bayer(H // 4, W // 4).repeat(4, 0).repeat(4, 1)
            memo = {}

            def once(k, f):
                if k not in memo:
                    memo[k] = f()
                return memo[k]
            poster = lambda: once(0, lambda: K.cells(c, S, P, 5, "none", gain=1.1)[0])
            c.anchor, c.anchor_img = z, poster()
            plate = lambda: once(1, lambda: K.engrave(c, S, P, period=10, fg=5)[0])
            lamp = lambda: once(2, lambda: ramp(P, K.lamps(ch, S, PAL["MONO"], 15, flick=0)[0].max(-1) / 255.0, d))
            poly = lambda: once(3, lambda: K.facets(ch, S, P, idx[1], z, 2, jitter=0.06)[0])
            layers = [poster, plate, lamp, poly, poster, plate,
                      lambda: E.bits.draw(c, P, seed=3), lambda: K.wall(c, P, detail=0.9, eq=1.3, tick=hk)]
            return collage(c, layers, 77, rate=1.0 if lb < 16 else 2.0)
        z = c.anchor = (1, 1.5, 2)[tick % 3]   # half-beat cuts through every way of drawing them
        S = M.step(c, K.single(i, z), tick, age, 4, drag=0.3, bs=30, push=1.4, seep=0.1)
        k = tick % 7
        if k == 0:
            P = c.storm_pal = PAL["HOT"]
            return K.facets(ch, S, P, i, z, 2, anomaly=pal("#00f0ff", "#ffffff"))[0]
        if k == 1:
            P = c.storm_pal = PAL["PRISM"]
            return K.lamps(ch, S, P, 12, eq=0.6, size=1.25, floor=0.24, flick=0)[0]
        if k == 2:
            P = c.storm_pal = PAL["ACID"]
            return K.engrave(c, S, P, period=6, fg=4)[0]
        if k == 3:
            P = c.storm_pal = PAL["BRUT"]
            return K.cells(c, S, P, 5, "none", gain=1.1)[0]
        if k == 4:
            P = c.storm_pal = PALF["SPECTRAL"]
            return spectral(c, K, S, P)[0]
        if k == 5:
            P = c.storm_pal = PALS["ICE"]
            img, fig = K.facets(ch, S, P, i, z, 1, jitter=0.0)
            lab, nt, wire = K.mesh(i, z, 1)
            return dots(dots(img, wire, P[2]), K.points(i, z, 1.0, seed=1), P[6])
        P = c.storm_pal = PALS["CORAL"]
        return K.cells(c, S, P, 3, "bayer", gain=1.08)[0]

    # ---- OUT: the filter closes. The average of everyone imagined, in fewer and fewer lamps, down to one ----
    P = c.storm_pal = PALS["ICE"]
    fade = min(1.0, lb / 16.0)
    S = M.step(c, K.quilt(None, tick * 5 + hk, 60, 0.3 * (1 - fade)), tick, age, 18, drag=0.1, bs=30, push=0.5, seep=0.06)
    pitch = (10, 12, 15, 20, 30, 60, 60, 60)[min(7, int(lb // 4))]
    img, _ = K.lamps(ch, S if lb < 20 else K.mean, P, pitch, size=1.2, flick=0)
    if lb < 20:
        return img
    gh, gw = grid(60)
    by, bx = cgrid(gh, gw)
    life = rnd(by, bx, 4242) * 0.9 + 0.1
    if n < G.N - 14:
        life[gh // 2 - 1, gw // 2] = 0.0                  # one last lamp outlives the fade
    return img * up(life < min(1.0, c.loud * 4.0), 60)[:, :, None].astype(np.uint8)


class SPost(FPost):
    def __call__(self, c, img):
        c.sub = float(self.G.sub_held[c.n])              # the melt is as deep as the last hit was, and stays there
        return super().__call__(c, img)


if __name__ == "__main__":
    main(kit=(SEngines, draw_scene, SPost, FXS))
