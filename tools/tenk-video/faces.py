"""Build the cast of faces for the portrait edition.

    python3 faces.py fetch  workdir          # pull open-access portraits from the Met (CC0)
    python3 faces.py align  workdir [n]      # find the faces, pick a varied cast of n, align every head
    python3 faces.py sheet  workdir out.png  # contact sheet of the aligned cast
    python3 faces.py credits workdir CAST.md # who is in it

Sources are The Metropolitan Museum of Art Open Access images (public-domain
works released under CC0). To use your own portraits instead, drop image files
into workdir/own/ and run `align`: anything in there is used in place of the
museum set. `align` needs the two MediaPipe models in workdir/models/
(face_landmarker.task and selfie_multiclass.tflite; see the README).

Every head is warped so its eyes sit on the same two points of the 540x960
canvas. That shared eye-line is what lets faces cycle, swap parts and
datamosh into each other and still read as one mutating person.
"""
import concurrent.futures as cf
import json
import os
import sys
import urllib.parse
import urllib.request

import numpy as np
from PIL import Image

W, H = 540, 960
EYE_Y, EYE_DX = 452, 78           # eye-line height, half the distance between the eyes
API = "https://collectionapi.metmuseum.org/public/collection"
QUERIES = [  # (departmentId, query, how many to look at)
    (11, "portrait", 150), (11, "self-portrait", 30), (11, "portrait of a woman", 40), (11, "portrait of a man", 40),
    (19, "portrait", 120), (19, "daguerreotype portrait", 40),
    (10, "mummy portrait", 25), (10, "portrait", 30), (13, "portrait head", 50), (13, "marble head", 30),
    (6, "portrait", 70), (14, "portrait", 40), (5, "head", 50), (1, "portrait", 80),
    (12, "bust", 50), (9, "portrait drawing", 50), (15, "portrait", 40), (17, "head", 25), (3, "head", 20),
    (21, "portrait", 40), (21, "head", 30), (21, "self-portrait", 30),
    (19, "daguerreotype", 80), (19, "Nadar", 30), (19, "Cameron", 30), (19, "Southworth Hawes", 40),
    (19, "ambrotype", 30), (19, "tintype", 30), (19, "carte-de-visite", 40), (19, "woman", 60), (19, "man", 60),
    (6, "portrait of a monk", 30), (6, "actor", 60), (6, "beauty", 40), (6, "head of Buddha", 30),
    (6, "bodhisattva head", 30), (14, "prince", 30), (5, "mask", 60), (5, "figure head", 30),
    (10, "panel portrait", 20), (10, "head of a king", 30), (10, "face", 30),
    (11, "girl", 40), (11, "young man", 40), (11, "old woman", 20),
]
# how many faces each kind of source may contribute, so no one era or medium takes over the cast
CAPS = {"Egyptian Art": 5, "Greek and Roman Art": 7, "European Paintings": 14, "Photographs": 13, "Asian Art": 9,
        "The American Wing": 7, "Drawings and Prints": 6, "European Sculpture and Decorative Arts": 6,
        "Robert Lehman Collection": 4}
EXCLUDE = {547848, 547818, 248586, 478745, 322754, 828670,      # reflections, fragments, duplicates,
           199001, 437842, 15181, 283103}                       # medallions, tilted heads, false detections


def get(url, binary=False, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "pixel-art-video/1.0"})
            with urllib.request.urlopen(req, timeout=40) as r:
                data = r.read()
            return data if binary else json.loads(data)
        except Exception as e:  # noqa: BLE001
            err = e
    print("  failed", url[:90], err, file=sys.stderr)
    return None


def fetch(wd):
    os.makedirs(f"{wd}/raw", exist_ok=True)
    meta_path = f"{wd}/candidates.json"
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    ids = []
    for dept, q, n in QUERIES:
        got, off = [], 0
        while len(got) < n:
            r = get(f"{API}/v1.1/search?hasImages=true&isPublicDomain=true&departmentId={dept}"
                    f"&q={urllib.parse.quote(q)}&limit=100&offset={off}")
            page = (r or {}).get("objectIDs") or []
            got += page
            off += 100
            if len(page) < 100:
                break
        print(f"dept {dept:2d} {q!r}: {len(got[:n])}")
        ids += got[:n]
    ids = list(dict.fromkeys(ids))

    def one(oid):
        if str(oid) in meta:
            return
        d = get(f"{API}/v1/objects/{oid}")
        if not d or not d.get("isPublicDomain") or not d.get("primaryImageSmall"):
            return
        path = f"{wd}/raw/{oid}.jpg"
        if not os.path.exists(path):
            img = get(d["primaryImageSmall"].replace(" ", "%20"), binary=True)
            if not img:
                return
            open(path, "wb").write(img)
        meta[str(oid)] = {k: d.get(k) for k in (
            "objectID", "title", "artistDisplayName", "objectDate", "objectBeginDate", "department", "classification",
            "culture", "medium", "primaryImage", "primaryImageSmall", "objectURL", "isHighlight")}

    with cf.ThreadPoolExecutor(6) as ex:
        list(ex.map(one, ids))
    json.dump(meta, open(meta_path, "w"), indent=1)
    print(len(meta), "candidates with images")


# ------------------------------------------------------------------ align ---
L_EYE, R_EYE = (33, 133), (362, 263)          # image-left / image-right eye corners
OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148, 176, 149,
        150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]


def detectors(wd):
    import mediapipe as mp
    from mediapipe.tasks import python as mpp
    from mediapipe.tasks.python import vision
    here = f"{wd}/models"
    fl = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=mpp.BaseOptions(model_asset_path=f"{here}/face_landmarker.task"), num_faces=4,
        min_face_detection_confidence=0.35, min_face_presence_confidence=0.35))
    sg = vision.ImageSegmenter.create_from_options(vision.ImageSegmenterOptions(
        base_options=mpp.BaseOptions(model_asset_path=f"{here}/selfie_multiclass.tflite"), output_category_mask=True))
    return mp, fl, sg


def landmarks(mp, fl, im):
    """Largest face in the image as (478,2) pixel coords, trying crops when the head is small."""
    import cv2
    h, w = im.shape[:2]

    def run(crop, ox, oy):
        res = fl.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(crop)))
        out = []
        ch, cw = crop.shape[:2]
        for lm in res.face_landmarks:
            p = np.array([[q.x * cw + ox, q.y * ch + oy] for q in lm], np.float32)
            out.append(p)
        return out

    found = run(im, 0, 0)
    if not found:
        casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        gray = cv2.cvtColor(im, cv2.COLOR_RGB2GRAY)
        boxes = casc.detectMultiScale(gray, 1.08, 4, minSize=(max(24, w // 16), max(24, w // 16)))
        for (x, y, bw, bh) in sorted(boxes, key=lambda b: -b[2] * b[3])[:4]:
            m = int(bw * 0.7)
            x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(w, x + bw + m), min(h, y + bh + m)
            found += run(im[y0:y1, x0:x1], x0, y0)
            if found:
                break
    if not found:
        return None, 0
    best = max(found, key=lambda p: np.linalg.norm(p[263] - p[33]))
    return best, len(found)


def warp(mp, sg, im, pts, nfaces=1):
    """Similarity-warp a detected face onto the canvas and cut the figure out of its ground."""
    import cv2
    le = (pts[L_EYE[0]] + pts[L_EYE[1]]) / 2
    re = (pts[R_EYE[0]] + pts[R_EYE[1]]) / 2
    ipd = float(np.linalg.norm(re - le))
    s = (2 * EYE_DX) / ipd
    ang = np.arctan2(re[1] - le[1], re[0] - le[0])
    c, sn = np.cos(-ang) * s, np.sin(-ang) * s
    mid = (le + re) / 2
    M = np.array([[c, -sn, W / 2 - (c * mid[0] - sn * mid[1])],
                  [sn, c, EYE_Y - (sn * mid[0] + c * mid[1])]], np.float32)
    interp = cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA
    out = cv2.warpAffine(im, M, (W, H), flags=interp, borderMode=cv2.BORDER_REFLECT_101)
    cover = cv2.warpAffine(np.full(im.shape[:2], 255, np.uint8), M, (W, H), flags=cv2.INTER_NEAREST)
    lm = (pts @ M[:, :2].T + M[:, 2]).astype(np.float32)
    # figure mask: person segmentation (hair / skin / clothes) joined with the face hull
    seg = sg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(out)))
    cat = seg.category_mask.numpy_view().reshape(H, W)
    fig = ((cat >= 1) & (cat <= 4)).astype(np.uint8) * 255
    hull = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(hull, cv2.convexHull(lm[OVAL].astype(np.int32)), 255)
    head = cv2.dilate(hull, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 61)))
    fig = cv2.bitwise_or(cv2.bitwise_and(fig, cover), hull)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(fig)
    keep = lab[int(np.clip(lm[1][1], 0, H - 1)), int(np.clip(lm[1][0], 0, W - 1))]
    fig = np.where(lab == keep, 255, 0).astype(np.uint8)
    if fig.mean() / 255 < 0.12:                      # segmentation gave up (common on stylised work): head + shoulders
        fig = head.copy()
        cv2.ellipse(fig, (W // 2, H + 40), (330, max(40, int(H - lm[152][1]) - 10)), 0, 0, 360, 255, -1)
    fig = cv2.morphologyEx(fig, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    g = cv2.cvtColor(out, cv2.COLOR_RGB2GRAY)
    return dict(img=out, fig=fig, hull=hull, cover=cover, lm=lm, contrast=float(g[hull > 0].std()),
                hullcover=float((cover[hull > 0] > 0).mean()), covered=float((cover > 0).mean()))


def load(path, limit=2600):
    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(path).convert("RGB")
    im.thumbnail((limit, limit))
    return np.asarray(im)


def detect(wd):
    """Find the face in every candidate once and remember where (workdir/detect.npz)."""
    cache = f"{wd}/detect.npz"
    done = {}
    if os.path.exists(cache):
        z = np.load(cache, allow_pickle=True)
        done = {k: (p, pts, nf) for k, p, pts, nf in zip(z["ids"], z["paths"], z["pts"], z["nfaces"])}
    own = f"{wd}/own"
    if os.path.isdir(own) and os.listdir(own):
        items = [(f, f"{own}/{f}", {"title": os.path.splitext(f)[0], "objectID": f, "own": True})
                 for f in sorted(os.listdir(own))]
    else:
        meta = json.load(open(f"{wd}/candidates.json"))
        items = [(oid, f"{wd}/raw/{oid}.jpg", m) for oid, m in meta.items()]
    todo = [it for it in items if it[0] not in done]
    if todo:
        mp, fl, sg = detectors(wd)
        sg.close()
        for k, (key, path, m) in enumerate(todo):
            try:
                im = load(path)
            except Exception:  # noqa: BLE001
                continue
            pts, nf = landmarks(mp, fl, im)
            ipd = 0 if pts is None else float(np.linalg.norm(pts[263] - pts[33]))
            if (pts is None or ipd < 60) and m.get("primaryImage"):       # no face or a small one: try the full scan
                big_path = path.replace(".jpg", "_big.jpg")
                if not os.path.exists(big_path):
                    data = get(m["primaryImage"].replace(" ", "%20"), binary=True, tries=2)
                    if data:
                        open(big_path, "wb").write(data)
                if os.path.exists(big_path):
                    try:
                        p2, nf2 = landmarks(mp, fl, load(big_path))
                        if p2 is not None and np.linalg.norm(p2[263] - p2[33]) > ipd:
                            pts, nf, path = p2, nf2, big_path
                    except Exception:  # noqa: BLE001
                        pass
            done[key] = (path, pts if pts is not None else np.zeros((478, 2), np.float32), nf)
            if k % 50 == 49:
                print(f"  detected {k + 1}/{len(todo)}", flush=True)
        fl.close()
        keys = list(done)
        np.savez_compressed(cache, ids=np.array(keys), paths=np.array([done[k][0] for k in keys]),
                            pts=np.stack([done[k][1] for k in keys]), nfaces=np.array([done[k][2] for k in keys]))
    return items, done


def align(wd, want=72):
    items, done = detect(wd)
    rows = []
    for key, _, m in items:
        if key not in done or int(done[key][2]) == 0:
            continue
        path, pts, nf = done[key]
        le, re = (pts[33] + pts[133]) / 2, (pts[362] + pts[263]) / 2
        ipd = float(np.linalg.norm(re - le))
        yaw = float((np.linalg.norm(pts[1] - le) - np.linalg.norm(pts[1] - re)) / max(ipd, 1e-3))
        rows.append(dict(key=key, path=str(path), pts=pts, nf=int(nf), ipd=ipd, yaw=yaw, meta=m))
    own = bool(items and items[0][2].get("own"))
    ok = [r for r in rows if r["ipd"] >= 30 and abs(r["yaw"]) < 0.40
          and (own or int(r["key"]) not in EXCLUDE)]
    ok.sort(key=lambda r: min(r["ipd"], 150) / 150 - abs(r["yaw"]) * 1.8 - (0.3 if r["nf"] > 1 else 0), reverse=True)
    mp, fl, sg = detectors(wd)
    fl.close()
    cast, per, per_artist, per_title = [], {}, {}, {}
    for r in ok:
        m = r["meta"]
        d = m.get("department")
        a = m.get("artistDisplayName") or f"anon-{d}"
        t = (m.get("title") or "").lower()
        mini = m.get("classification") == "Miniatures"
        if not own:
            if per.get(d, 0) >= CAPS.get(d, 5) or (m.get("artistDisplayName") and per_artist.get(a, 0) >= 2):
                continue
            if mini and per.get("mini", 0) >= 3:
                continue
            if per_title.get(t, 0) >= (3 if re_generic(t) else 1):
                continue
        w = warp(mp, sg, load(r["path"]), r["pts"], r["nf"])
        if not own and (w["hullcover"] < 0.97 or w["contrast"] < 16 or w["covered"] < 0.45):
            continue
        r.update(w)
        cast.append(r)
        per[d] = per.get(d, 0) + 1
        per["mini"] = per.get("mini", 0) + int(mini)
        per_artist[a] = per_artist.get(a, 0) + 1
        per_title[t] = per_title.get(t, 0) + 1
        print(f"  + {str(m.get('objectID')):>8} ipd {r['ipd']:6.1f} yaw {r['yaw']:+.2f} {(d or '')[:18]:18s} "
              f"{(m.get('title') or '')[:44]}", flush=True)
        if not own and len(cast) >= want:
            break
    sg.close()
    cast.sort(key=lambda r: r["meta"].get("objectBeginDate") or 0)
    print("by source:", per)
    np.savez_compressed(f"{wd}/cast.npz", img=np.stack([r["img"] for r in cast]), fig=np.stack([r["fig"] for r in cast]),
                        hull=np.stack([r["hull"] for r in cast]), cover=np.stack([r["cover"] for r in cast]),
                        lm=np.stack([r["lm"] for r in cast]))
    json.dump([r["meta"] for r in cast], open(f"{wd}/cast.json", "w"), indent=1)
    print(len(rows), "faces found,", len(ok), "usable,", len(cast), "in the cast")


def re_generic(t):
    return any(t.startswith(p) for p in ("portrait of a ", "self-portrait", "head", "bust of a", "mask of a",
                                         "marble ", "female ", "male ", "[", "portrait head")) or not t


def sheet(wd, out, cols=12, scale=4):
    c = np.load(f"{wd}/cast.npz")
    img, fig = c["img"], c["fig"]
    n = len(img)
    tw, th = W // scale, H // scale
    rows = (n + cols - 1) // cols
    sh = Image.new("RGB", (cols * (tw + 2), rows * (th + 2)), (30, 30, 30))
    for i in range(n):
        t = img[i][::scale, ::scale].copy()
        t[fig[i][::scale, ::scale] == 0] //= 3
        sh.paste(Image.fromarray(t), ((i % cols) * (tw + 2) + 1, (i // cols) * (th + 2) + 1))
    sh.save(out)
    print("wrote", out, n, "faces")


def credits(wd, out):
    """Write the cast list (title, maker, date, link) as a Markdown table."""
    cast = json.load(open(f"{wd}/cast.json"))
    rows = ["# Cast", "",
            f"The {len(cast)} sitters of the portrait edition, oldest first. Every image is a public-domain work from",
            "The Metropolitan Museum of Art's Open Access collection (CC0). Only tone and outline are used.", "",
            "| # | Work | Maker | Date | Department |", "| --- | --- | --- | --- | --- |"]
    for i, m in enumerate(cast):
        title = (m.get("title") or "Untitled").replace("|", "/")
        link = f"[{title}]({m['objectURL']})" if m.get("objectURL") else title
        rows.append(f"| {i + 1} | {link} | {(m.get('artistDisplayName') or '—').replace('|', '/')} | "
                    f"{m.get('objectDate') or '—'} | {m.get('department') or '—'} |")
    open(out, "w").write("\n".join(rows) + "\n")
    print("wrote", out, len(cast), "entries")


if __name__ == "__main__":
    cmd, wd = sys.argv[1], sys.argv[2]
    if cmd == "fetch":
        fetch(wd)
    elif cmd == "align":
        align(wd, int(sys.argv[3]) if len(sys.argv) > 3 else 72)
    elif cmd == "credits":
        credits(wd, sys.argv[3])
    else:
        sheet(wd, sys.argv[3])
