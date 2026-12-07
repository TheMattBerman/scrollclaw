#!/usr/bin/env bash
# check-models.sh — keep models.json honest. Costs $0: no generation calls.
#
#   bash scripts/check-models.sh            # --offline (default): validate models.json against models.schema.json
#   bash scripts/check-models.sh --online   # also GET each fal OpenAPI schema, Replicate model page and the
#                                           # ElevenLabs model docs; flags 404s ("possibly sunset") and field drift
#
# Maintainers: run --online monthly and before tagging a release, then update
# models.json (fields, price, verified_on, source) for anything it flags.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MODE="--offline"
while [ $# -gt 0 ]; do
  case "$1" in
    --online) MODE="--online"; shift ;;
    --offline) MODE="--offline"; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

exec python3 "$SCRIPT_DIR/scrollclaw_gen.py" check-models "$MODE"
