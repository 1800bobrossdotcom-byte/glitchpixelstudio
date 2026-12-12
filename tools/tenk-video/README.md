# TENK — audio-reactive pixel/glitch video

Generates a vertical (1080x1920, 30 fps) generative pixel-art video scored
frame-by-frame to a song. Written for `tenk.mp3` (168 BPM); the section map
in `render.py` (`SECTIONS`, `T0`, `BPM`) is specific to that track.

```bash
pip install numpy scipy librosa soundfile pillow
ffmpeg -i tenk.mp3 -ac 2 -ar 44100 tenk.wav
python3 analyze.py tenk.wav features.npz                 # audio -> per-frame features
python3 render.py features.npz --lossless --out master.mkv   # ~5 min, pixel-exact 540x960
./encode.sh master.mkv tenk.mp3 tenk.mp4                 # 2x nearest-neighbour -> 1080x1920 H.264/AAC
```

Stills / contact sheets while tuning:

```bash
python3 render.py features.npz --sheet sheet.png --frames 258,944,1500 --scale 2
```

## How the song drives the picture

| Audio | Visual |
| --- | --- |
| Section changes (bar grid) | engine + palette (`draw_scene`) |
| 808 impacts | giant mirrored creature stamp, shockwave, over-exposure |
| Sub-bass level | depth of the pixel-sort melt |
| Low-passed waveform | bends the raster row by row |
| Spectrum per frame | totem silhouette, wall equaliser, tunnel walls, curtain speeds |
| Mids / hats | tearing, block storms, sparks |
| Mix cuts out | picture blanks, title is all that is left |

Files: `analyze.py` (features), `lib.py` (palettes, font, glitch primitives),
`scenes.py` (the engines), `render.py` (timeline, post chain, ffmpeg driver).

The song and rendered video are not checked in.
