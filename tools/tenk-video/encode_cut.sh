#!/usr/bin/env bash
# Lossless 540x960 master + song -> delivery mp4 of the whole piece or of one stretch of it (an ad cut).
#   ./encode_cut.sh master.mkv song.mp3 out.mp4                       # whole piece, 1080x1920
#   ./encode_cut.sh master.mkv song.mp3 out.mp4 2284 900              # frames 2284..3183, 1080x1920
#   ./encode_cut.sh master.mkv song.mp3 out.mp4 2284 900 4x5          # the same, middle 4:5 for feeds, 1080x1350
# A cut takes the matching stretch of the song, with a 10 ms fade in and a 0.5 s fade out.
# The 4:5 crop is the middle of the frame (y 142..817 of 960), the part Meta shows of a 9:16 Reel in a feed.
set -euo pipefail
master=$1 song=$2 out=$3 f0=${4:-0} nf=${5:-0} shape=${6:-9x16}
fps=30
crop=""
size="1080:1920"
if [ "$shape" = "4x5" ]; then crop="crop=540:675:0:142,"; size="1080:1350"; fi
vf="scale=${size}:flags=neighbor:out_color_matrix=bt709:out_range=tv,format=yuv420p"
if [ "$nf" -gt 0 ]; then
  t0=$(awk "BEGIN{printf \"%.6f\", $f0/$fps}")
  dur=$(awk "BEGIN{printf \"%.6f\", $nf/$fps}")
  fo=$(awk "BEGIN{printf \"%.6f\", $nf/$fps-0.5}")
  ffmpeg -hide_banner -loglevel error -y -i "$master" -ss "$t0" -t "$dur" -i "$song" -map 0:v -map 1:a \
    -vf "trim=start_frame=${f0}:end_frame=$((f0 + nf)),setpts=PTS-STARTPTS,${crop}${vf}" \
    -af "afade=t=in:d=0.01,afade=t=out:st=${fo}:d=0.5" \
    -c:v libx264 -preset slow -crf 20 -maxrate 16M -bufsize 32M -profile:v high -level 4.2 -g 60 \
    -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv \
    -c:a aac -b:a 320k -movflags +faststart -t "$dur" "$out"
else
  ffmpeg -hide_banner -loglevel error -y -i "$master" -i "$song" -map 0:v -map 1:a -vf "${crop}${vf}" \
    -c:v libx264 -preset slow -crf 22 -maxrate 16M -bufsize 32M -profile:v high -level 4.2 -g 60 \
    -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv \
    -c:a aac -b:a 320k -movflags +faststart -shortest "$out"
fi
