#!/usr/bin/env bash
# generate-clip.sh — A-roll clip (talking head, native lip-synced audio).
#
# Thin wrapper around scripts/scrollclaw_gen.py aroll. Models come from models.json:
#   --tier auto (default)      Select by shot and duration. --allow-fallback permits one backup.
#   --tier standard (legacy)  fal-ai/kling-video/v3/pro/image-to-video
#   --tier premium             kling/v4/image-to-video (checked for availability first, exits 4 if not live)
#   --model omni-1.2           google/gemini-omni-flash/v1.2/image-to-video (opt-in; also probed first)
#
# SPEND GATE: without --max-usd this prints a cost estimate and exits 3. Nothing is sent.
#
# Usage:
#   bash generate-clip.sh --image frames/frame1.png --prompt-file motion.txt --output clip.mp4 --seconds 8
#        # -> prints {"usd_estimate": 0.64, ...} and exits 3
#   bash generate-clip.sh --image frames/frame1.png --prompt-file motion.txt --output clip.mp4 --seconds 8 --max-usd 1.50
#   bash generate-clip.sh ... --dry-run            # show the request payload, $0
#
# Legacy flags still accepted:
#   --pro                  -> --tier premium (deprecated)
#   --provider fal|kling   -> tier default (fal)
#   --provider replicate   -> --model kwaivgi/kling-v3-omni-video (explicit Replicate path)
#   --aspect-ratio portrait|landscape -> 9:16 / 16:9 (i2v models take aspect from the image)
#
# Everything else is passed through: --tier, --model, --max-usd, --budget-usd, --campaign,
# --log-file, --label, --timeout, --resolution, --fallback-model, --dry-run.
# Run `python3 scripts/scrollclaw_gen.py aroll --help` for the full list.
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
                *) echo "Error: unknown --provider '${2:-}' (fal, kling or replicate)" >&2; exit 2 ;;
            esac
            shift 2 ;;
        --character-id)
            echo "Error: --character-id was a Sora 2 feature; Sora 2 was shut down 2026-09-24." >&2
            echo "Lock identity with a chained first frame instead (generate-first-frame.py --reference)." >&2
            exit 2 ;;
        -h|--help)
            sed -n '2,25p' "$0"; exit 0 ;;
        *)
            ARGS+=("$1"); shift ;;
    esac
done

exec python3 "$SCRIPT_DIR/scrollclaw_gen.py" aroll ${ARGS[@]+"${ARGS[@]}"}
