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

## Imagined edition (SENDER)

A second piece on the same machine: another song, and a cast of people who
never existed. The picture holds still between drum hits, every hit is a
flash, and there is no type.

```bash
python3 analyze.py sender.wav features.npz 164     # tempo of this song; the section map is in render_sender.py
python3 faces.py fetch work                        # same open-access pool as above (or work/own/)
python3 imagine.py work 144                        # -> work/imagined.npz
python3 render_sender.py features.npz --cast work/imagined.npz --lossless --out master.mkv
./encode.sh master.mkv sender.mp3 sender-imagined.mp4
```

How a face is imagined (`imagine.py`):

- **Shape.** The 468 landmarks of every usable portrait in the pool (300 here)
  are aligned on the shared eye-line and reduced to principal components. A
  new face is a random draw from that model, pushed a little past what any
  one person has and pulled two-thirds of the way toward symmetry. Its head,
  jaw, eye spacing, nose and mouth belong to no source.
- **Surface.** An identikit. Skin is the average of three donors, the eyes
  come from a fourth (one with open eyes and a dark iris), the nose from a
  fifth (one facing the viewer), the mouth from a sixth, hair and shoulders
  from the first. Every donor is warped triangle by triangle onto the invented
  shape. Features lend their drawing, not their lighting, and the face is
  joined to the head in two bands (light and shade over a wide margin, detail
  over a narrow one), so it does not sit on it like a mask.
- **Same format as a real cast**, so every portrait engine runs unchanged.
  `DONORS.md` lists the pool; `work/imagined.json` records which works each
  face was mixed from.

What is different in the timeline (`render_sender.py`):

- `render.configure(bpm, t0, sections)` points the shared driver at a new song.
- Grounds are drawn from the frame of the last hit, the pixel-sort depth is
  sampled there, and the post chain is keyed off the hit pulse, so nothing
  flows or bends between hits. A snare roll counts as a run of light hits.
- New engines: `Cast.points` (the landmarks as a constellation), mesh wire
  inside `Cast.hull`, and a top-to-bottom "received line by line" arrival in
  `Mosher` (`order="scan"`).

| Section (beats) | Figure | Ground |
| --- | --- | --- |
| INTRO 0-32 | a face is imagined: points, mesh, flat planes, skin | black |
| BUILD 32-64 | blue pixel heads arriving line by line | spectrogram totem |
| V1 64-96 | idol: dark head, the whole face lit by each 808, then only its features | automaton |
| V2 96-160 | progressive-load heads in teal and coral, then twins sharing one head | plasma, tunnel |
| V3 160-208 | engraved heads, then lamp-lattice heads one a beat | wall of the cast, data rain |
| RISE 208-224 | the whole cast as a wall that gets finer with the roll, then half-beat heads | none |
| DROP 224-288 | low-poly heads folded symmetric, then exquisite-corpse heads in black, white and red | plasma, bitfields |
| DROP2 288-352 | patchwork heads, then half-beat cuts through every engine | none |
| OUT 352-384 | the average of everyone imagined, in fewer and fewer lamps, down to one | black |

## DEF edition

The imagined-faces piece as a glitch piece for def.social, built for boosted
posts. DEF is inside the picture rather than on top of it:

- **The disc.** Every 808 stamps DEF's red disc into the frame, giant, its
  letters cut through to the face. The strobe flips everything around it,
  then it breaks up block by block.
- **The lines.** DEF's own lines ("Made for humans.", "No bots allowed.",
  "No algorithm.", "def.social", "Make your @name") plus "None of these people
  exist." about the cast. They are set in DEF's type (Departure Mono) on its
  pixel grid, each full stop a red square, and drawn the way the section draws
  faces: plotted as dots, loaded in blocks, lit as lamps, or as a hard
  outlined print with red and cyan ghosts. The glitch chain tears and sorts
  them on the hits; between hits they snap back clean, like the eyes.
- **Glitch blocks** carry DEF's words, and the last lamp left at the end is
  the red full stop of def.social.
- **Flashing is capped** (`flashsafe.py`): where the picture would flash
  more than three times a second over a large part of the screen, those cells
  hold the previous frame instead. The count runs on four grids of cells
  laid half a cell apart, so flashing cannot slip between the cells of one
  grid, and over both the whole frame and the 4:5 feed crop.
  `python3 flashsafe.py video.mp4` measures any video against the same rule
  (an approximation of the WCAG / broadcast three-flash limit, not a
  certified test).

```bash
mkdir -p brand    # DEF's own files: def.social/fonts/departure-mono-regular.woff2 and def.social/favicon.svg
python3 render_def.py features.npz --cast work/imagined.npz --brand brand --lossless --out def.mkv
./encode_cut.sh def.mkv sender.mp3 def-full.mp4                        # 2:20, 1080x1920
./encode_cut.sh def.mkv sender.mp3 def-30s.mp4 2284 900                # the roll and the drop, 30 s
./encode_cut.sh def.mkv sender.mp3 def-11s.mp4 2416 333                # 11.1 s, a DEF loop's length
./encode_cut.sh def.mkv sender.mp3 def-30s-4x5.mp4 2284 900 4x5        # middle 4:5 for feeds, 1080x1350
python3 flashsafe.py def-*.mp4
```

The line timeline is written so both cuts stand alone: each opens on
"None of these people exist." and reaches def.social and "Make your @name"
before it ends (the 30 s cut then closes on the giant red DEF of the last 808).
All type sits inside the area that Reels, Stories and a 4:5 feed crop all
show (clear of the top 14%, the bottom 35% and 6% of each side).
