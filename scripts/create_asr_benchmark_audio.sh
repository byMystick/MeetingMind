#!/bin/sh

set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project_dir=$(dirname -- "$script_dir")
output_dir=${1:-"$project_dir/benchmark-output"}
reference="$project_dir/benchmarks/transcription/reference_ru.txt"

mkdir -p "$output_dir"

say -v Milena -r 175 -f "$reference" -o "$output_dir/reference_ru.aiff"
ffmpeg -hide_banner -loglevel error -y \
  -i "$output_dir/reference_ru.aiff" \
  -ar 16000 \
  -ac 1 \
  -c:a pcm_s16le \
  "$output_dir/reference_ru.wav"

ffprobe -v error \
  -show_entries format=duration \
  -of default=noprint_wrappers=1:nokey=1 \
  "$output_dir/reference_ru.wav"
