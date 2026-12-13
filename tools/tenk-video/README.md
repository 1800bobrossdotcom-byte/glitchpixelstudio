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

## Portrait edition

Same song, same machine, but the subject is people: a cast of faces that cycle
on the beat and are datamoshed into one another. The abstract engines above
stay on as the ground the heads stand in.

```bash
pip install mediapipe opencv-python-headless        # needs libegl1 libgles2 on a headless box
mkdir -p work/models
curl -Lo work/models/face_landmarker.task \
  https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task
curl -Lo work/models/selfie_multiclass.tflite \
  https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite
python3 faces.py fetch work           # open-access portraits from the Met (CC0), ~2 GB of scans
python3 faces.py align work 72        # detect, pick a varied cast, warp every head to one eye-line
python3 render_faces.py features.npz --cast work/cast.npz --lossless --out master.mkv
./encode.sh master.mkv tenk.mp3 tenk-faces.mp4
```

To use your own portraits, put the image files in `work/own/` and run
`align`; they replace the museum set. `CAST.md` lists the sitters used for the
delivered render.

How it works:

- **One eye-line.** `faces.py` finds 478 landmarks per face and similarity-warps
  each head so both eyes land on the same two canvas points. Because of that,
  faces can swap, split down a seam, trade features in bands, or be quilted
  cell by cell and still read as one mutating person.
- **Tone only.** Each source is reduced to normalised tone plus a figure mask.
  Colour always comes from a small fixed palette per section, and every engine
  ends by snapping to it.
- **Datamosh between people** (`portraits.Mosher`). A new sitter never arrives
  as a clean keyframe: the previous picture is pushed along a block motion
  field driven by kick and bass, and the new face blooms through it block by
  block, eyes first.
- **Identity anchors.** Whatever the glitch chain does to a frame, a ragged
  window around the eyes comes through untouched (`FPost`).
- **Still between hits, flash on them.** This edition has no raster wobble,
  no shockwave and no type. `render_faces.Hits` picks the drum hits out of the
  broadband onsets (they sit on the half-beat grid; the kick band alone follows
  the bass slides). Each one burns the lit part of the picture white for a
  frame or two, an 808 is a seven-frame strobe (white-out, negative, three
  decaying bursts), face changes are snapped onto the hit frame, and the
  datamosh only pushes while a face is arriving or a hit lands.
- **Engines** (`portraits.Cast`): lamp lattice, boiling four-tone relief,
  progressive-load pixel cells, low-poly facets, engraved line plates,
  tri-signal "idol" heads, a multi-scale wall of faces, split-face twins,
  exquisite-corpse bands.

| Section | Figure | Ground |
| --- | --- | --- |
| INTRO | lamp lattice, 9 lamps wide then 18, 36, 54 | black |
| A1 | boiling relief / engraving, new head every bar | spectrogram totem |
| B1 | progressive-load mosh, then symmetric low-poly facets | plasma mosaic |
| A2 | wall of faces, then one sitter steps forward | the wall |
| B2 | twins: two people share a head along a bass-bent seam | tunnel |
| A3 | idol: only eyes, nose and mouth lit; embers caged in the skull | automaton |
| B3 | lamp-lattice heads, one per beat, lit in three bands by the mix | data-rain |
| C | exquisite-corpse heads in black / white / red, then a patchwork of engines | bitfields |
| A4 | reprise in other palettes, then half-beat cuts | mixed |
| OUT | the average of the whole cast, losing resolution with the filter | black |

The song, the rendered video and the portrait images are not checked in.
