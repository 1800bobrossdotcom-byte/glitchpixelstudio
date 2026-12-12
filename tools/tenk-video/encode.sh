#!/usr/bin/env bash
# Lossless 540x960 master + song -> delivery mp4 (1080x1920, H.264 + AAC).
#   ./encode.sh master.mkv song.mp3 out.mp4 [crf] [maxrate]
# The 2x upscale is nearest-neighbour, so every pixel stays a hard-edged block.
set -euo pipefail
ffmpeg -hide_banner -loglevel error -y -i "$1" -i "$2" -map 0:v -map 1:a \
  -vf "scale=1080:1920:flags=neighbor:out_color_matrix=bt709:out_range=tv,format=yuv420p" \
  -c:v libx264 -preset slow -crf "${4:-22}" -maxrate "${5:-16M}" -bufsize 32M \
  -profile:v high -level 4.2 -g 60 \
  -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv \
  -c:a aac -b:a 320k -movflags +faststart -shortest "$3"
