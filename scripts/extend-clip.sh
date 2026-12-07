#!/usr/bin/env bash
# extend-clip.sh — continue a clip: extract its last frame, then generate the next
# A-roll clip from that frame (image-to-video via generate-clip.sh).
#
# The last frame is handed to the generation core, which inlines it as a data URI
# for fal or uploads it for Replicate. No REPLICATE_API_TOKEN needed on the default path.
#
# Usage:
#   bash extend-clip.sh --input a-roll-01.mp4 --prompt-file next.txt --output a-roll-02.mp4 --seconds 8 --max-usd 1.50
#
# Options (anything not listed is passed through to generate-clip.sh, e.g. --tier, --max-usd,
# --dry-run, --campaign, --model, --resolution):
#   --input FILE          Source video (required)
#   --prompt-file FILE    What happens next (required)
#   --output FILE         Output clip path (required)
#   --seconds N           Extension length (default: 8)
#   --keep-frame FILE     Also save the extracted last frame here
set -euo pipefail

INPUT=""
PROMPT_FILE=""
OUTPUT=""
SECONDS_DUR="8"
KEEP_FRAME=""
PASS=()

usage() { sed -n '2,18p' "$0"; exit "${1:-1}"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --input) INPUT="${2:-}"; shift 2 ;;
        --prompt-file) PROMPT_FILE="${2:-}"; shift 2 ;;
        --output) OUTPUT="${2:-}"; shift 2 ;;
        --seconds) SECONDS_DUR="${2:-}"; shift 2 ;;
        --keep-frame) KEEP_FRAME="${2:-}"; shift 2 ;;
        --character-id)
            echo "Error: --character-id was a Sora 2 feature and has been removed (Sora 2 shut down 2026-09-24)." >&2
            exit 2 ;;
        -h|--help) usage 0 ;;
        *) PASS+=("$1"); shift ;;
    esac
done

[ -z "$INPUT" ] && { echo "Error: --input required" >&2; usage; }
[ -z "$PROMPT_FILE" ] && { echo "Error: --prompt-file required" >&2; usage; }
[ -z "$OUTPUT" ] && { echo "Error: --output required" >&2; usage; }
[ -f "$INPUT" ] || { echo "Error: input not found: $INPUT" >&2; exit 2; }
FFMPEG="${FFMPEG:-$(command -v ffmpeg || true)}"
[ -n "$FFMPEG" ] || { echo "Error: ffmpeg required for frame extraction" >&2; exit 2; }

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TEMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/scrollclaw-extend.XXXXXX")"
trap 'rm -rf "$TEMP_DIR"' EXIT

LAST_FRAME="$TEMP_DIR/last-frame.png"
echo "Extracting last frame from $INPUT..." >&2
"$FFMPEG" -v error -sseof -0.1 -i "$INPUT" -frames:v 1 -update 1 "$LAST_FRAME" -y </dev/null || true
if [ ! -s "$LAST_FRAME" ]; then
    echo "Error: failed to extract the last frame from $INPUT" >&2
    exit 1
fi
if [ -n "$KEEP_FRAME" ]; then
    mkdir -p "$(dirname "$KEEP_FRAME")"
    cp "$LAST_FRAME" "$KEEP_FRAME"
fi

set +e
bash "$SCRIPT_DIR/generate-clip.sh" \
    --image "$LAST_FRAME" \
    --prompt-file "$PROMPT_FILE" \
    --output "$OUTPUT" \
    --seconds "$SECONDS_DUR" \
    --label "${LABEL:-extension}" \
    ${PASS[@]+"${PASS[@]}"}
rc=$?
set -e
if [ "$rc" -eq 0 ] && [ -f "$OUTPUT" ]; then
    echo "Extension complete: $OUTPUT" >&2
    echo "To join: bash scripts/stitch-video.sh --clips $INPUT $OUTPUT --output joined.mp4" >&2
fi
exit "$rc"
