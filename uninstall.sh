#!/usr/bin/env bash
# uninstall.sh — remove the installed ScrollClaw skill folder. Never touches your workspace.
set -euo pipefail

SKILL_NAME="scrollclaw"
TARGET_BASE="${HOME}/.claude/skills"
CODEX=0
FORCE=0

usage() {
  cat <<USAGE
Usage: $0 [--target PATH] [--codex] [--force] [--help]

Uninstall ${SKILL_NAME} from a local skills directory.

Options:
  --target PATH   Base directory the skill is installed in (default: ${TARGET_BASE})
  --codex         Also remove it from \${CODEX_HOME:-~/.codex}/skills
  --force         Skip confirmation
  --help          Show this help
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ -n "${2:-}" ] || { echo "--target needs a path" >&2; exit 2; }
      TARGET_BASE="$2"; shift 2 ;;
    --codex) CODEX=1; shift ;;
    --force) FORCE=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

TARGETS=("${TARGET_BASE%/}")
if [ "$CODEX" -eq 1 ]; then
  TARGETS+=("${CODEX_HOME:-${HOME}/.codex}/skills")
fi

for BASE in "${TARGETS[@]}"; do
  TARGET_DIR="${BASE}/${SKILL_NAME}"
  if [ ! -d "$TARGET_DIR" ]; then
    echo "Not installed at: ${TARGET_DIR}"
    continue
  fi
  if [ "$FORCE" -ne 1 ]; then
    printf "Remove '%s'? [y/N] " "$TARGET_DIR"
    read -r reply
    case "$reply" in y|Y|yes|YES) ;; *) echo "Skipped ${TARGET_DIR}"; continue ;; esac
  fi
  rm -rf "$TARGET_DIR"
  echo "Removed: ${TARGET_DIR}"
done
echo "Your campaign workspace (./workspace or \$SCROLLCLAW_WORKSPACE) was not touched."
