"""Audio -> per-video-frame features for the TENK glitch piece.

    python3 analyze.py song.wav features.npz [bpm]

Everything the renderer reacts to comes out of this file: band envelopes,
onset pulses, the 808 "impact" hits, dropouts, a log spectrum per frame and a
low-passed waveform slice per frame (used to bend the picture with the bass).
"""
import sys

import librosa
import numpy as np
from scipy.signal import butter, find_peaks, sosfiltfilt

FPS = 30
SR = 44100
HOP = 147            # 300 feature frames per second = exactly 10 per video frame
SUB = SR // HOP // FPS
BPM = 168.0
NSPEC = 64


def per_frame(x, n, how="max"):
    # window is centred on the frame's display time, so nothing lands late
    x = np.concatenate([np.zeros(SUB // 2, x.dtype), x])
    x = x[: n * SUB] if len(x) >= n * SUB else np.pad(x, (0, n * SUB - len(x)))
    x = x.reshape(n, SUB)
    return x.max(1) if how == "max" else x.mean(1)


def follow(x, up, down):
    """One-pole envelope follower with separate attack / release (0..1)."""
    y = np.zeros_like(x)
    v = 0.0
    for i, s in enumerate(x):
        v += (s - v) * (up if s > v else down)
        y[i] = v
    return y


def main(wav, out):
    st, _ = librosa.load(wav, sr=SR, mono=False)
    y = st.mean(0)
    dur = len(y) / SR
    n = int(np.ceil(dur * FPS))
    t = np.arange(n) / FPS

    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP))
    f = librosa.fft_frequencies(sr=SR, n_fft=2048)

    # ---- band envelopes ---------------------------------------------------
    edges = {"sub": (25, 70), "bass": (70, 200), "lowmid": (200, 700),
             "mid": (700, 2500), "high": (2500, 7000), "air": (7000, 16000)}
    env = {}
    for k, (lo, hi) in edges.items():
        e = np.sqrt((S[(f >= lo) & (f < hi)] ** 2).mean(0))
        e = per_frame(e, n, "mean")
        env[k] = np.clip(e / np.percentile(e, 99.5), 0, 1.3).astype(np.float32)

    rms_hi = np.sqrt(per_frame(np.pad(y, (0, HOP))[: (len(y) // HOP) * HOP].reshape(-1, HOP).__pow__(2).mean(1), n, "mean"))
    rms = (rms_hi / np.percentile(rms_hi, 99.5)).astype(np.float32)
    loud = follow(rms, 0.5, 0.12).astype(np.float32)          # smooth loudness
    slow = follow(rms, 0.02, 0.02)
    # dropout: the mix momentarily cut to (near) silence while the section is loud
    drop = np.clip(1.0 - rms / np.maximum(slow * 0.5, 1e-4), 0, 1) * (slow > 0.42)
    drop = drop.astype(np.float32)

    # ---- onsets -----------------------------------------------------------
    S2 = np.abs(librosa.stft(y, n_fft=1024, hop_length=HOP))
    f2 = librosa.fft_frequencies(sr=SR, n_fft=1024)
    L = np.log1p(40 * S2)

    def flux(lo, hi):
        b = L[(f2 >= lo) & (f2 < hi)]
        d = np.diff(b, axis=1, prepend=b[:, :1])
        v = np.maximum(d, 0).mean(0)
        return v / np.percentile(v, 99.8)

    fl = {"kick": flux(30, 160), "snare": flux(1200, 5000), "hat": flux(7000, 16000), "all": flux(30, 16000)}
    on, events = {}, {}
    for k, v in fl.items():
        on[k] = np.clip(per_frame(v, n, "max"), 0, 1.5).astype(np.float32)
        pk, pr = find_peaks(v, height=0.3, distance=int(0.07 * SR / HOP), prominence=0.2)
        fr = np.minimum(np.round(pk * HOP / SR * FPS).astype(int), n - 1)
        events[k] = np.stack([fr, np.clip(pr["peak_heights"], 0, 2)], 1).astype(np.float32)

    # ---- 808 impacts: loudness jumps out of a quiet bed ---------------------
    r300 = np.sqrt((np.pad(y, (0, HOP))[: (len(y) // HOP) * HOP].reshape(-1, HOP) ** 2).mean(1))
    r300 = r300 / np.percentile(r300, 99.5)
    fast = follow(r300, 0.6, 0.05)
    lag = int(0.06 * 300)
    prev = np.concatenate([np.zeros(lag), follow(r300, 0.05, 0.05)[:-lag]])
    rise = fast - prev * 1.6
    pk, pr = find_peaks(rise, height=0.3, distance=int(0.7 * 300))
    beat = 60.0 / BPM
    imp = []
    for p, h in zip(pk, pr["peak_heights"]):
        # snap to the sharpest transient just before the swell so the visual
        # lands on the attack, not on the body of the 808
        a, b = max(p - 36, 0), min(p + 6, len(fl["all"]))
        q = a + int(np.argmax(fl["kick"][a:b] + 0.5 * fl["all"][a:b]))
        tt = q * HOP / SR
        imp.append((int(round(tt * FPS)), float(h), tt / beat))
    impacts = np.array([(a, b) for a, b, _ in imp], dtype=np.float32)

    # ---- spectrum per frame ---------------------------------------------
    fe = np.geomspace(35, 16000, NSPEC + 1)
    spec = np.zeros((n, NSPEC), np.float32)
    P = S ** 2
    for i in range(NSPEC):
        m = (f >= fe[i]) & (f < fe[i + 1])
        if not m.any():
            m = np.zeros_like(f, bool)
            m[np.argmin(np.abs(f - (fe[i] + fe[i + 1]) / 2))] = True
        spec[:, i] = per_frame(P[m].mean(0), n, "mean")
    db = 10 * np.log10(spec + 1e-10)
    db -= np.percentile(db, 99.5, axis=0, keepdims=True) * 0.6 + np.percentile(db, 99.5) * 0.4
    spec = np.clip(1 + db / 42.0, 0, 1).astype(np.float32)

    # ---- waveform slices -------------------------------------------------
    sos = butter(4, 170, "low", fs=SR, output="sos")
    lp = sosfiltfilt(sos, y)
    lp = lp / np.percentile(np.abs(lp), 99.9)
    yy = y / np.percentile(np.abs(y), 99.9)
    spf = SR // FPS
    pad = n * spf - len(y)
    lp = np.pad(lp, (0, max(pad, 0)))[: n * spf].reshape(n, spf)
    yy = np.pad(yy, (0, max(pad, 0)))[: n * spf].reshape(n, spf)
    wave_lp = lp[:, np.linspace(0, spf - 1, 240).astype(int)].astype(np.float16)
    wave = yy[:, :1080:4].astype(np.float16)            # 270 pts, ~6 ms window
    wide = np.abs(st[0] - st[1])
    wide = np.pad(wide, (0, max(pad, 0)))[: n * spf].reshape(n, spf).mean(1)
    wide = (wide / np.percentile(wide, 99.5)).astype(np.float32)

    np.savez_compressed(
        out, fps=FPS, bpm=BPM, n=n, dur=dur, t=t, rms=rms, loud=loud, drop=drop, wide=wide,
        spec=spec, wave=wave, wave_lp=wave_lp, impacts=impacts,
        **{"env_" + k: v for k, v in env.items()},
        **{"on_" + k: v for k, v in on.items()},
        **{"ev_" + k: v for k, v in events.items()},
    )
    print(f"{n} frames, {dur:.2f}s")
    print("impacts (frame, t, beat, h):")
    for a, h, b in imp:
        print(f"  {a:5d} {a / FPS:7.2f}s  beat {b:7.2f}  h {h:.2f}")
    for k, v in events.items():
        print(k, len(v), "events")
    d = np.where(drop > 0.5)[0]
    if len(d):
        runs = np.split(d, np.where(np.diff(d) > 1)[0] + 1)
        print("dropouts:", [(round(r[0] / FPS, 2), len(r), round(r[0] / FPS / beat, 2)) for r in runs])


if __name__ == "__main__":
    if len(sys.argv) > 3:
        BPM = float(sys.argv[3])
    main(sys.argv[1], sys.argv[2])
