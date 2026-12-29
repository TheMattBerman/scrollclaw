#!/usr/bin/env bash
# batch-campaign.sh — A-roll for every creator x format combination, with a total
# cost estimate up front and a hard spend cap.
#
# Expects a campaign workspace with:
#   prompts/<creator>-<format>-prompt.txt   motion/dialogue prompt per combination
#   frames/<creator>-frame1.png             locked first frame per creator (--image-dir)
#
# Usage:
#   # 1. See what it would make and what it costs ($0)
#   bash batch-campaign.sh --workspace workspace/campaigns/launch --creators workspace/campaigns/launch/creators \
#     --formats "talking-head,unboxing" --image-dir workspace/campaigns/launch/frames --dry-run
#   # 2. Run it, after the user approves the total
#   bash batch-campaign.sh ... --max-usd 12 --yes
#
# Options:
#   --workspace DIR     Campaign directory (required)
#   --creators DIR      Directory with creator-*.md profiles (required)
#   --formats LIST      Comma-separated format names (required)
#   --image-dir DIR     First frames: <DIR>/<creator>-frame1.png (required unless --allow-t2v)
#   --allow-t2v         Allow text-to-video for creators without a frame (new random person every clip)
#   --seconds N         Duration per clip (default: 8)
#   --tier NAME         auto (default), standard or premium
#   --model NAME        Pin a model alias for every clip
#   --shot TYPE         speech, demo or cutaway
#   --pro               Deprecated alias for --tier premium
#   --provider NAME     fal (default) or replicate
#   --limit N           Only run the first N combinations
#   --max-usd N         Approve up to N USD for the whole batch (required to run)
#   --yes               Confirm the run (required to run)
#   --budget-usd N      Campaign budget override (default: SCROLLCLAW_BUDGET_USD or 25)
#   --timeout N         Per-clip timeout in seconds
#   --dry-run           Print rows and the total estimate, then exit 0
#
# Removed in 2.0: --dual-output (Kling i2v takes its aspect from the frame) and
# --character-ids (Sora 2 characters were shut down).
set -euo pipefail

WORKSPACE=""
CREATORS_DIR=""
FORMATS=""
IMAGE_DIR=""
ALLOW_T2V="false"
SECONDS_DUR="8"
TIER="auto"
OVERRIDE=""
SHOT=""
PROVIDER="fal"
LIMIT=""
MAX_USD=""
YES="false"
BUDGET_USD=""
TIMEOUT=""
DRY_RUN="false"

usage() { sed -n '2,34p' "$0"; exit "${1:-1}"; }
need() { [ -n "${2:-}" ] || { echo "Error: $1 needs a value" >&2; exit 2; }; }

while [ $# -gt 0 ]; do
    case "$1" in
        --workspace) need "$1" "${2:-}"; WORKSPACE="$2"; shift 2 ;;
        --creators) need "$1" "${2:-}"; CREATORS_DIR="$2"; shift 2 ;;
        --formats) need "$1" "${2:-}"; FORMATS="$2"; shift 2 ;;
        --image-dir) need "$1" "${2:-}"; IMAGE_DIR="$2"; shift 2 ;;
        --allow-t2v) ALLOW_T2V="true"; shift ;;
        --seconds) need "$1" "${2:-}"; SECONDS_DUR="$2"; shift 2 ;;
        --model) need "$1" "${2:-}"; OVERRIDE="$2"; shift 2 ;;
        --shot) need "$1" "${2:-}"; SHOT="$2"; shift 2 ;;
        --tier) need "$1" "${2:-}"; TIER="$2"; shift 2 ;;
        --pro) echo "warning: --pro is deprecated; use --tier premium" >&2; TIER="premium"; shift ;;
        --provider) need "$1" "${2:-}"; PROVIDER="$2"; shift 2 ;;
        --limit) need "$1" "${2:-}"; LIMIT="$2"; shift 2 ;;
        --max-usd) need "$1" "${2:-}"; MAX_USD="$2"; shift 2 ;;
        --yes) YES="true"; shift ;;
        --budget-usd) need "$1" "${2:-}"; BUDGET_USD="$2"; shift 2 ;;
        --timeout) need "$1" "${2:-}"; TIMEOUT="$2"; shift 2 ;;
        --dry-run) DRY_RUN="true"; shift ;;
        --dual-output|--character-ids)
            echo "Error: $1 was removed in ScrollClaw 2.0 (see CHANGELOG.md)." >&2; exit 2 ;;
        -h|--help) usage 0 ;;
        *) echo "Unknown option: $1" >&2; usage 2 ;;
    esac
done

[ -z "$WORKSPACE" ] && { echo "Error: --workspace required" >&2; usage 2; }
[ -z "$CREATORS_DIR" ] && { echo "Error: --creators required" >&2; usage 2; }
[ -z "$FORMATS" ] && { echo "Error: --formats required" >&2; usage 2; }
case "$TIER" in auto|standard|premium) ;; *) echo "Error: --tier must be auto, standard or premium" >&2; exit 2 ;; esac
case "$PROVIDER" in fal|kling|replicate) ;; *) echo "Error: --provider must be fal or replicate" >&2; exit 2 ;; esac
if [ -n "$LIMIT" ] && ! [[ "$LIMIT" =~ ^[0-9]+$ ]]; then echo "Error: --limit must be a whole number" >&2; exit 2; fi
if [ -z "$IMAGE_DIR" ] && [ "$ALLOW_T2V" != "true" ]; then
    echo "Error: --image-dir is required. Every clip for a locked creator must start from that creator's first frame." >&2
    echo "Pass --allow-t2v only for exploration (text-to-video makes a new random person every clip)." >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
GEN="$SCRIPT_DIR/scrollclaw_gen.py"
LOG_FILE="$WORKSPACE/output-log.md"
LEDGER="$WORKSPACE/spend-ledger.jsonl"

CREATOR_FILES=()
for f in "$CREATORS_DIR"/creator-*.md; do
    [ -e "$f" ] || continue
    CREATOR_FILES+=("$f")
done
if [ "${#CREATOR_FILES[@]}" -eq 0 ]; then
    echo "Error: no creator-*.md files found in $CREATORS_DIR" >&2
    exit 2
fi

FORMAT_LIST=()
OLD_IFS="$IFS"; IFS=','
for fmt in $FORMATS; do
    fmt="${fmt#"${fmt%%[![:space:]]*}"}"; fmt="${fmt%"${fmt##*[![:space:]]}"}"
    [ -n "$fmt" ] && FORMAT_LIST+=("$fmt")
done
IFS="$OLD_IFS"
[ "${#FORMAT_LIST[@]}" -gt 0 ] || { echo "Error: --formats is empty" >&2; exit 2; }

MODEL_ARGS=(--tier "$TIER")
[ -n "$OVERRIDE" ] && MODEL_ARGS+=(--model "$OVERRIDE")
[ -n "$SHOT" ] && MODEL_ARGS+=(--shot "$SHOT")
[ "$PROVIDER" = "replicate" ] && MODEL_ARGS=(--model kwaivgi/kling-v3-omni-video)

# Plan rows: slug|image|prompt|model|usd
ROWS=()
TOTAL="0"
MISSING=0
UNKNOWN_PRICE="false"
for CREATOR_FILE in "${CREATOR_FILES[@]}"; do
    CREATOR_NAME="$(basename "$CREATOR_FILE" .md)"
    CREATOR_NAME="${CREATOR_NAME#creator-}"
    IMAGE=""
    if [ -n "$IMAGE_DIR" ] && [ -f "$IMAGE_DIR/${CREATOR_NAME}-frame1.png" ]; then
        IMAGE="$IMAGE_DIR/${CREATOR_NAME}-frame1.png"
    elif [ "$ALLOW_T2V" != "true" ]; then
        echo "Error: missing first frame $IMAGE_DIR/${CREATOR_NAME}-frame1.png (or pass --allow-t2v)" >&2
        MISSING=$((MISSING + 1))
        continue
    fi
    for FORMAT in "${FORMAT_LIST[@]}"; do
        if [ -n "$LIMIT" ] && [ "${#ROWS[@]}" -ge "$LIMIT" ]; then break 2; fi
        SLUG="${CREATOR_NAME}-${FORMAT}"
        PROMPT_FILE="$WORKSPACE/prompts/${SLUG}-prompt.txt"
        EST_ARGS=(estimate --step aroll --seconds "$SECONDS_DUR" ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"})
        [ -z "$IMAGE" ] && EST_ARGS+=(--t2v)
        MODEL="$(python3 "$GEN" "${EST_ARGS[@]}" --field model)"
        USD="$(python3 "$GEN" "${EST_ARGS[@]}" --field usd_estimate)"
        if [ "$USD" = "null" ]; then
            UNKNOWN_PRICE="true"
        else
            TOTAL="$(awk -v a="$TOTAL" -v b="$USD" 'BEGIN { printf "%.4f", a + b }')"
        fi
        ROWS+=("${SLUG}|${IMAGE}|${PROMPT_FILE}|${MODEL}|${USD}")
    done
done
[ "$MISSING" -eq 0 ] || exit 2
[ "${#ROWS[@]}" -gt 0 ] || { echo "Error: nothing to generate (check --limit)" >&2; exit 2; }

echo "=== UGC Batch Campaign ==="
echo "Workspace: $WORKSPACE"
echo "Creators: ${#CREATOR_FILES[@]} | Formats: ${#FORMAT_LIST[@]} | Rows: ${#ROWS[@]}${LIMIT:+ (limit $LIMIT)}"
echo "Duration: ${SECONDS_DUR}s | Tier: $TIER | Provider: $PROVIDER"
echo ""
printf '%-4s %-36s %-48s %s\n' "#" "clip" "model" "estimate"
i=0
for ROW in "${ROWS[@]}"; do
    i=$((i + 1))
    IFS='|' read -r SLUG IMAGE PROMPT_FILE MODEL USD <<EOF
$ROW
EOF
    MODE="i2v"; [ -z "$IMAGE" ] && MODE="t2v"
    NOTE=""; [ -f "$PROMPT_FILE" ] || NOTE=" (missing prompt: $PROMPT_FILE)"
    if [ "$USD" = "null" ]; then USD_TXT="unknown"; else USD_TXT="\$$(awk -v a="$USD" 'BEGIN { printf "%.2f", a }')"; fi
    printf '%-4s %-36s %-48s %s%s\n' "$i" "$SLUG [$MODE]" "$MODEL" "$USD_TXT" "$NOTE"
done
echo ""
TOTAL_TXT="$(awk -v a="$TOTAL" 'BEGIN { printf "%.2f", a }')"
if [ "$UNKNOWN_PRICE" = "true" ]; then
    echo "Total estimate: \$$TOTAL_TXT plus rows with no list price (each needs its own cap)"
else
    echo "Total estimate: \$$TOTAL_TXT"
fi

if [ "$DRY_RUN" = "true" ]; then
    echo "Dry run: nothing was sent."
    exit 0
fi

if [ -z "$MAX_USD" ] || [ "$YES" != "true" ]; then
    echo "Spend gate: nothing was sent. Show the total to the user, then re-run with --max-usd N (N >= total) and --yes." >&2
    exit 3
fi
if [ "$UNKNOWN_PRICE" = "true" ]; then
    echo "Spend gate: some rows have no list price; run them one at a time with generate-clip.sh --max-usd." >&2
    exit 3
fi
if awk -v t="$TOTAL" -v m="$MAX_USD" 'BEGIN { exit !(t > m + 0.000001) }'; then
    echo "Spend gate: total estimate \$$TOTAL_TXT is above --max-usd $MAX_USD. Nothing was sent." >&2
    exit 3
fi

mkdir -p "$WORKSPACE/clips"
SUCCEEDED=0
FAILED=0
SKIPPED=0
for ROW in "${ROWS[@]}"; do
    IFS='|' read -r SLUG IMAGE PROMPT_FILE MODEL USD <<EOF
$ROW
EOF
    echo "--- $SLUG ---"
    if [ ! -f "$PROMPT_FILE" ]; then
        echo "  skipped: missing prompt $PROMPT_FILE"
        SKIPPED=$((SKIPPED + 1))
        continue
    fi
    CLIP_ARGS=(--prompt-file "$PROMPT_FILE" --output "$WORKSPACE/clips/${SLUG}.mp4" --seconds "$SECONDS_DUR"
               --log-file "$LOG_FILE" --ledger "$LEDGER" --label "$SLUG" --max-usd "$USD" ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"})
    [ -n "$IMAGE" ] && CLIP_ARGS+=(--image "$IMAGE")
    [ -n "$BUDGET_USD" ] && CLIP_ARGS+=(--budget-usd "$BUDGET_USD")
    [ -n "$TIMEOUT" ] && CLIP_ARGS+=(--timeout "$TIMEOUT")
    set +e
    python3 "$GEN" aroll "${CLIP_ARGS[@]}"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ]; then
        SUCCEEDED=$((SUCCEEDED + 1))
    elif [ "$rc" -eq 3 ] || [ "$rc" -eq 4 ] || [ "$rc" -eq 2 ] || [ "$rc" -eq 130 ]; then
        echo "Stopping batch (exit $rc): budget, availability, config or interrupt. Remaining rows not started." >&2
        FAILED=$((FAILED + 1))
        break
    else
        FAILED=$((FAILED + 1))
    fi
done

echo ""
echo "=== Batch Complete ==="
echo "Succeeded: $SUCCEEDED | Failed: $FAILED | Skipped (no prompt): $SKIPPED"
echo "Log: $LOG_FILE | Ledger: $LEDGER"
[ "$FAILED" -eq 0 ]
