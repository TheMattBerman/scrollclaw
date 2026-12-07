#!/usr/bin/env bash
# install.sh — install ScrollClaw as an agent skill.
# Works with any agent that reads SKILL.md skills (Claude Code, Codex, ...).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_NAME="scrollclaw"
TARGET_BASE="${HOME}/.claude/skills"
CODEX=0
DRY_RUN=0

usage() {
  cat <<USAGE
Usage: $0 [--target PATH] [--codex] [--dry-run] [--help]

Install ${SKILL_NAME} into a local agent skills directory.

Options:
  --target PATH   Base directory the skill folder goes into (default: ${TARGET_BASE})
  --codex         Also install into \${CODEX_HOME:-~/.codex}/skills
  --dry-run       Show what would happen without copying anything
  --help          Show this help

Your campaigns are NOT stored in the skill folder. They live in ./workspace
in the directory you run the agent from, or in \$SCROLLCLAW_WORKSPACE. Reinstalling
replaces the skill folder and never touches them.
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ -n "${2:-}" ] || { echo "--target needs a path" >&2; exit 2; }
      TARGET_BASE="$2"; shift 2 ;;
    --codex) CODEX=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

TARGETS=("${TARGET_BASE%/}")
if [ "$CODEX" -eq 1 ]; then
  TARGETS+=("${CODEX_HOME:-${HOME}/.codex}/skills")
fi

EXCLUDES=(--exclude '.git/' --exclude 'workspace/' --exclude 'test-output/' --exclude 'evals/.tmp/'
          --exclude '__pycache__/' --exclude '.env' --exclude '.env.*' --include '.env.example' --exclude '.DS_Store')

for BASE in "${TARGETS[@]}"; do
  TARGET_DIR="${BASE}/${SKILL_NAME}"
  echo "Installing to: ${TARGET_DIR}"
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] mkdir -p '${BASE}'"
    echo "[dry-run] rsync -a --delete (excluding .git/ workspace/ test-output/ evals/.tmp/ __pycache__/ .env) '${SCRIPT_DIR}/' '${TARGET_DIR}/'"
    continue
  fi
  mkdir -p "$BASE"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete --include '.env.example' "${EXCLUDES[@]}" "$SCRIPT_DIR/" "$TARGET_DIR/"
  else
    # No rsync: copy fresh, but keep a workspace/ someone created inside the old install.
    KEEP=""
    if [ -d "$TARGET_DIR/workspace" ]; then
      KEEP="$(mktemp -d "${TMPDIR:-/tmp}/scrollclaw-keep.XXXXXX")"
      mv "$TARGET_DIR/workspace" "$KEEP/workspace"
    fi
    rm -rf "$TARGET_DIR"
    mkdir -p "$TARGET_DIR"
    cp -R "$SCRIPT_DIR"/. "$TARGET_DIR"/
    rm -rf "$TARGET_DIR/.git" "$TARGET_DIR/workspace" "$TARGET_DIR/test-output" "$TARGET_DIR/evals/.tmp" "$TARGET_DIR/.env"
    find "$TARGET_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} +
    if [ -n "$KEEP" ]; then
      mv "$KEEP/workspace" "$TARGET_DIR/workspace"
      rmdir "$KEEP"
    fi
  fi
  echo "Install complete: ${TARGET_DIR}"
done

echo
echo "Campaign workspace: ${SCROLLCLAW_WORKSPACE:-<current directory>/workspace} (set SCROLLCLAW_WORKSPACE to change it)."
echo "Next: put FAL_KEY (and optionally REPLICATE_API_TOKEN, ELEVENLABS_API_KEY) in .env, then run:"
echo "  bash \"${TARGET_BASE%/}/${SKILL_NAME}/scripts/check-deps.sh\""
