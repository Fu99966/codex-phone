#!/bin/sh
set -eu

model=${CODEX_PHONE_WHISPER_MODEL:?Set CODEX_PHONE_WHISPER_MODEL to a local multilingual model}
recognizer=${CODEX_PHONE_WHISPER_CLI:-whisper-cli}
scratch=$(mktemp -d "${TMPDIR:-/tmp}/codex-whisper.XXXXXX")
trap 'rm -f "$scratch/voice.wav" "$scratch/result.txt"; rmdir "$scratch"' EXIT

/usr/bin/afconvert -f WAVE -d LEI16@16000 -c 1 "$1" "$scratch/voice.wav"
"$recognizer" --model "$model" --language zh --no-timestamps --output-txt \
    --output-file "$scratch/result" --file "$scratch/voice.wav" >/dev/null
cat "$scratch/result.txt"
