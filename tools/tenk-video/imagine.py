"""Imagine a cast: faces of people who never existed.

    python3 imagine.py workdir [n=144] [seed=7]      # -> workdir/imagined.npz + imagined.json
    python3 imagine.py sheet workdir out.png          # contact sheet
    python3 imagine.py credits workdir DONORS.md      # the portraits they were mixed from

Nobody in the result is a sitter. Each face is invented in two steps:

  shape    a set of 468 face landmarks drawn from a statistical model of the
           whole portrait pool (principal components of everyone's geometry,
           pushed a little past what any one person has), so the head, jaw,
           eye spacing, nose and mouth belong to no source;
  surface  an identikit: skin averaged from three portraits, eyes from a
           fourth, nose from a fifth, mouth from a sixth, hair and shoulders
           from the first, every one of them warped triangle by triangle onto
           the invented shape and mixed with soft weights.

The pool is the same open-access (CC0) museum set faces.py fetches, or your
own pictures in workdir/own/. The output has the layout of cast.npz, so the
portrait engines load it unchanged (--cast workdir/imagined.npz).
"""
import json
import os
import sys

import cv2
import numpy as np
from PIL import Image
from scipy.spatial import Delaunay

from faces import EXCLUDE, EYE_DX, EYE_Y, H, OVAL, W, detect, detectors, load, warp
from portraits import BROWS, EYE_L, EYE_R, LIPS, NOSE

CX = W // 2
# how many donors each kind of source may put in the bank (the pool is heavy on some departments)
BANK_CAPS = {"Egyptian Art": 22, "Greek and Roman Art": 26, "Asian Art": 44, "The Michael C. Rockefeller Wing": 10,
             "European Sculpture and Decorative Arts": 12, "Arts of Africa, Oceania, and the Americas": 10}
RINGS = (1.3, 1.75)                       # control rings around the face that carry hair and shoulders along
BORDER = np.array([(x, y) for x in (-2, W * 0.25, W * 0.5, W * 0.75, W + 1) for y in (-2, H + 1)]
                  + [(x, y) for x in (-2, W + 1) for y in (H * 0.2, H * 0.4, H * 0.6, H * 0.8)], np.float64)


def tone_of(img, hull):
    """One tonal range for marble, oil paint and silver prints: skin lands on the same mid-grey."""
    g = cv2.createCLAHE(1.6, (6, 10)).apply(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)).astype(np.float32)
    core = cv2.dilate(hull, np.ones((31, 31), np.uint8)) > 0
    lo, hi = np.percentile(g[core], (1.5, 98.5))
    g = np.clip((g - lo) / max(hi - lo, 1.0), 0, 1)
    med = float(np.median(g[hull > 0]))
    return g ** float(np.clip(np.log(0.56) / np.log(max(med, 0.05)), 0.5, 2.0))


def bank(wd, want=300):
    """Aligned, tone-normalised donors: workdir/bank.npz (tone, fig, lm) + bank.json."""
    path = f"{wd}/bank.npz"
    if os.path.exists(path):
        z = np.load(path)
        return z["tone"], z["fig"], z["lm"], json.load(open(f"{wd}/bank.json"))
    items, done = detect(wd)
    own = bool(items and items[0][2].get("own"))
    rows = []
    for key, _, m in items:
        if key not in done or int(done[key][2]) == 0:
            continue
        p, pts, nf = done[key]
        le, re = (pts[33] + pts[133]) / 2, (pts[362] + pts[263]) / 2
        ipd = float(np.linalg.norm(re - le))
        yaw = float((np.linalg.norm(pts[1] - le) - np.linalg.norm(pts[1] - re)) / max(ipd, 1e-3))
        if ipd >= 45 and abs(yaw) < 0.3 and (own or int(key) not in EXCLUDE):
            rows.append(dict(path=str(p), pts=pts, nf=int(nf), meta=m,
                             score=min(ipd, 150) / 150 - abs(yaw) * 1.8 - (0.3 if nf > 1 else 0)))
    rows.sort(key=lambda r: -r["score"])
    mp, fl, sg = detectors(wd)
    fl.close()
    tone, fig, lm, meta, per = [], [], [], [], {}
    for r in rows:
        d = r["meta"].get("department")
        if not own and per.get(d, 0) >= BANK_CAPS.get(d, 999):
            continue
        w = warp(mp, sg, load(r["path"]), r["pts"], r["nf"])
        if not own and (w["hullcover"] < 0.97 or w["contrast"] < 16 or w["covered"] < 0.5):
            continue
        per[d] = per.get(d, 0) + 1
        tone.append((tone_of(w["img"], w["hull"]) * 255).astype(np.uint8))
        fig.append(w["fig"])
        lm.append(w["lm"][:468])
        meta.append(r["meta"])
        if len(tone) % 40 == 0:
            print(f"  bank {len(tone)}", flush=True)
        if len(tone) >= want:
            break
    sg.close()
    print("bank by source:", per)
    tone, fig, lm = np.stack(tone), np.stack(fig), np.stack(lm)
    np.savez_compressed(path, tone=tone, fig=fig, lm=lm)
    json.dump(meta, open(f"{wd}/bank.json", "w"), indent=1)
    return tone, fig, lm, meta


def eyes_to_canon(L):
    """Similarity that puts the eye centres of a landmark set back on the shared eye-line."""
    le, re = (L[33] + L[133]) / 2, (L[362] + L[263]) / 2
    s = 2 * EYE_DX / float(np.linalg.norm(re - le))
    a = -np.arctan2(re[1] - le[1], re[0] - le[0])
    R = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]) * s
    return (L - (le + re) / 2) @ R.T + (CX, EYE_Y)


def control(L):
    """Landmarks + rings around the face + the canvas border: the points a warp is hung on."""
    o = L[OVAL]
    c = o.mean(0)
    return np.concatenate([L] + [c + (o - c) * k for k in RINGS] + [BORDER])


def pwarp(src, P_src, P_dst, tri, lab, interp=cv2.INTER_LINEAR):
    """Piecewise-affine warp: every triangle of the target shape is filled from the donor's own triangle."""
    D = np.concatenate([P_dst[tri], np.ones((len(tri), 3, 1))], 2)          # T,3,3
    C = np.linalg.solve(D, P_src[tri]).astype(np.float32)                   # T,3,2
    c = C[lab]
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    mx = c[..., 0, 0] * xx + c[..., 1, 0] * yy + c[..., 2, 0]
    my = c[..., 0, 1] * xx + c[..., 1, 1] * yy + c[..., 2, 1]
    return cv2.remap(src, mx, my, interp, borderMode=cv2.BORDER_REFLECT_101)


def soft(L, ids, grow, blur):
    m = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(m, cv2.convexHull(L[ids].astype(np.int32)), 255)
    if grow > 0:
        m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1)))
    elif grow < 0:
        m = cv2.erode(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (-grow * 2 + 1, -grow * 2 + 1)))
    return cv2.GaussianBlur(m.astype(np.float32) / 255.0, (0, 0), blur)


def imagine(wd, n=144, seed=7):
    tone, fig, lm, meta = bank(wd)
    nb = len(tone)
    rs = np.random.RandomState(seed)
    X = np.stack([eyes_to_canon(x.astype(np.float64)) for x in lm])
    mean = X.mean(0)
    # left/right twins of every landmark, so an invented shape can be pulled back toward symmetry
    mir = mean * (-1, 1) + (2 * CX, 0)
    twin = np.argmin(((mir[:, None] - mean[None]) ** 2).sum(-1), 1)
    U, sv, Vt = np.linalg.svd((X - mean).reshape(nb, -1), full_matrices=False)
    sd = sv / np.sqrt(nb - 1)
    ncomp = 16
    # who can lend which part. Eyes: open, with a dark iris (a blank marble eye will not do). Nose: a head that
    # faces the viewer. Mouth: one with a drawn lip line.
    t32 = tone.astype(np.float32)

    def gap(a, b, c, d):
        return np.linalg.norm(X[:, a] - X[:, b], axis=1) / np.linalg.norm(X[:, c] - X[:, d], axis=1)
    opening = (gap(159, 145, 33, 133) + gap(386, 374, 362, 263)) / 2
    eye_m = (soft(mean, EYE_L, 0, 1) + soft(mean, EYE_R, 0, 1)) > 0.5
    skin_m = soft(mean, OVAL, -20, 1) > 0.5
    iris = np.array([float(np.median(t[skin_m]) - np.percentile(t[eye_m], 12)) for t in t32])
    iris[opening < 0.2] = -1
    good_eyes = np.argsort(iris)[int(nb * 0.6):]
    le, re = (X[:, 33] + X[:, 133]) / 2, (X[:, 362] + X[:, 263]) / 2
    yaw = np.abs(np.linalg.norm(X[:, 1] - le, axis=1) - np.linalg.norm(X[:, 1] - re, axis=1)) / (2 * EYE_DX)
    good_nose = np.nonzero(yaw < 0.13)[0]
    lip_m = soft(mean, LIPS, 3, 1) > 0.5
    good_lips = np.argsort([float(t[lip_m].std()) for t in t32])[int(nb * 0.3):]

    def graft(face, donor, m, light=0.3, sigma=9):
        """Lend a feature: its drawing (fine detail) goes across, most of its light and shade stays behind."""
        lf, ld = cv2.GaussianBlur(face, (0, 0), sigma), cv2.GaussianBlur(donor, (0, 0), sigma)
        return lf + (ld - lf) * m * light + (face - lf) + ((donor - ld) - (face - lf)) * m
    base_order = rs.permutation(nb)

    out_img, out_fig, out_hull, out_lm, recipe = [], [], [], [], []
    for k in range(n):
        a = np.clip(rs.normal(0, 1.2, ncomp), -2.4, 2.4)
        L = mean + ((a * sd[:ncomp]) @ Vt[:ncomp]).reshape(468, 2)
        Lm = L[twin] * (-1, 1) + (2 * CX, 0)
        L = eyes_to_canon(L * 0.35 + (L + Lm) / 2 * 0.65)
        P_dst = control(L) + rs.uniform(-0.01, 0.01, (468 + len(OVAL) * len(RINGS) + len(BORDER), 2))
        dl = Delaunay(P_dst)
        tri = dl.simplices
        yy, xx = np.mgrid[0:H, 0:W]
        lab = dl.find_simplex(np.stack([xx.ravel(), yy.ravel()], 1).astype(np.float64)).reshape(H, W)
        lab = np.maximum(lab, 0)

        base = int(base_order[k % nb])
        skin = [base] + [int(i) for i in rs.choice(nb, 2, replace=False)]
        e, no, mo = int(rs.choice(good_eyes)), int(rs.choice(good_nose)), int(rs.choice(good_lips))
        w = {i: pwarp(t32[i], control(X[i]), P_dst, tri, lab) for i in dict.fromkeys(skin + [e, no, mo])}
        face = w[skin[0]] * 0.46 + w[skin[1]] * 0.32 + w[skin[2]] * 0.22
        face = graft(face, w[no], soft(L, NOSE, 9, 8) * 0.8, light=0.2)
        face = graft(face, w[mo], soft(L, LIPS, 8, 7) * 0.9, light=0.35)
        face = graft(face, w[e], np.maximum(soft(L, EYE_L + BROWS[:5], 7, 7), soft(L, EYE_R + BROWS[5:], 7, 7)) * 0.96,
                     light=0.6, sigma=7)
        # two-band join with the donor of the hair: light and shade cross over a wide margin, detail over a
        # narrow one, so the invented face sits in the head instead of lying on it like a mask
        b = w[base]
        lo_f, lo_b = cv2.GaussianBlur(face, (0, 0), 22), cv2.GaussianBlur(b, (0, 0), 22)
        wide = np.clip(soft(L, OVAL, -34, 26) * 1.25, 0, 1)
        fine = np.clip(soft(L, OVAL, -12, 9) * 1.15, 0, 1)
        g = lo_b + (lo_f - lo_b) * wide + (b - lo_b) + ((face - lo_f) - (b - lo_b)) * fine
        img = np.clip(g, 0, 255).astype(np.uint8)

        hull = np.zeros((H, W), np.uint8)
        cv2.fillConvexPoly(hull, cv2.convexHull(L[OVAL].astype(np.int32)), 255)
        f = pwarp(fig[base], control(X[base]), P_dst, tri, lab, cv2.INTER_NEAREST) | hull
        L478 = np.concatenate([L, np.repeat(((L[33] + L[133]) / 2)[None], 5, 0), np.repeat(((L[362] + L[263]) / 2)[None], 5, 0)])
        out_img.append(np.repeat(img[:, :, None], 3, 2))
        out_fig.append(f)
        out_hull.append(hull)
        out_lm.append(L478.astype(np.float32))
        recipe.append(dict(skin=[meta[i].get("objectID") for i in skin], eyes=meta[e].get("objectID"),
                           nose=meta[no].get("objectID"), mouth=meta[mo].get("objectID")))
        if k % 24 == 23:
            print(f"  imagined {k + 1}/{n}", flush=True)
    np.savez_compressed(f"{wd}/imagined.npz", img=np.stack(out_img), fig=np.stack(out_fig), hull=np.stack(out_hull),
                        cover=np.full((n, H, W), 255, np.uint8), lm=np.stack(out_lm))
    json.dump(dict(seed=seed, donors=nb, faces=recipe), open(f"{wd}/imagined.json", "w"), indent=1)
    print(n, "imagined faces from a bank of", nb, "donors")


def sheet(wd, out, cols=16, scale=5):
    c = np.load(f"{wd}/imagined.npz")
    img, fig = c["img"], c["fig"]
    n = len(img)
    tw, th = W // scale, H // scale
    sh = Image.new("RGB", (cols * (tw + 2), ((n + cols - 1) // cols) * (th + 2)), (30, 30, 30))
    for i in range(n):
        t = cv2.resize(img[i], (tw, th), interpolation=cv2.INTER_AREA)
        t[cv2.resize(fig[i], (tw, th), interpolation=cv2.INTER_NEAREST) == 0] //= 3
        sh.paste(Image.fromarray(t), ((i % cols) * (tw + 2) + 1, (i // cols) * (th + 2) + 1))
    sh.save(out)
    print("wrote", out, n, "faces")


def credits(wd, out):
    """List the donor pool (the portraits the imagined faces were mixed from) as a Markdown table."""
    meta = json.load(open(f"{wd}/bank.json"))
    rec = json.load(open(f"{wd}/imagined.json"))
    rows = ["# Donors of the imagined cast", "",
            f"None of the {len(rec['faces'])} faces in the imagined edition is a portrait of anyone. Each has an invented",
            "shape and takes its skin from three of the works below, its eyes from a fourth, its nose from a fifth and",
            f"its mouth from a sixth (imagine.py, seed {rec['seed']}). The {len(meta)} donors are public-domain works from",
            "The Metropolitan Museum of Art's Open Access collection (CC0). Only tone and outline are used.", "",
            "| Work | Maker | Date | Department |", "| --- | --- | --- | --- |"]
    for m in sorted(meta, key=lambda m: m.get("objectBeginDate") or 0):
        title = (m.get("title") or "Untitled").replace("|", "/")
        link = f"[{title}]({m['objectURL']})" if m.get("objectURL") else title
        rows.append(f"| {link} | {(m.get('artistDisplayName') or '—').replace('|', '/')} | "
                    f"{m.get('objectDate') or '—'} | {m.get('department') or '—'} |")
    open(out, "w").write("\n".join(rows) + "\n")
    print("wrote", out, len(meta), "donors")


if __name__ == "__main__":
    if sys.argv[1] == "sheet":
        sheet(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "credits":
        credits(sys.argv[2], sys.argv[3])
    else:
        imagine(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 144, int(sys.argv[3]) if len(sys.argv) > 3 else 7)
