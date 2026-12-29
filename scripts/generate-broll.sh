#!/usr/bin/env bash
# generate-broll.sh — B-roll clip (environment / product / hands). Visual-only by default.
#
# Thin wrapper around scripts/scrollclaw_gen.py broll. Models come from models.json:
#   --tier auto (default)      Select by shot and duration. --allow-fallback permits one backup.
#   --tier standard (legacy)  fal-ai/kling-video/v3/standard/image-to-video (t2v without --image)
#   --tier premium             fal-ai/kling-video/v3/pro/image-to-video
# Native audio is removed with FFmpeg unless --with-audio is set.
#
# SPEND GATE: without --max-usd this prints a cost estimate and exits 3. Nothing is sent.
#
# Usage:
#   bash generate-broll.sh --image frames/product.png --prompt-file motion.txt --output broll.mp4 --seconds 5 --max-usd 0.50
#   bash generate-broll.sh --prompt-file scene.txt --output broll.mp4 --dry-run
#
# Legacy flags: --pro (-> --tier premium), --provider fal|replicate, --no-audio (now the default).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ARGS=()

while [ $# -gt 0 ]; do
    case "$1" in
        --pro)
            echo "warning: --pro is deprecated; use --tier premium" >&2
            ARGS+=(--tier premium); shift ;;
        --provider)
            case "${2:-}" in
                fal|kling) ;;
                replicate) ARGS+=(--model kwaivgi/kling-v3-omni-video) ;;
                *) echo "Error: unknown --provider '${2:-}' (fal or replicate)" >&2; exit 2 ;;
            esac
            shift 2 ;;
        --no-audio) shift ;;
        -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
        *) ARGS+=("$1"); shift ;;
    esac
done

exec python3 "$SCRIPT_DIR/scrollclaw_gen.py" broll ${ARGS[@]+"${ARGS[@]}"}
