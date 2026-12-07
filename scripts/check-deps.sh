#!/usr/bin/env bash
# check-deps.sh — dependency check for ScrollClaw. Costs $0, no network unless --fetch-fonts.
#
#   bash scripts/check-deps.sh                # check tools, Python, fonts and keys
#   bash scripts/check-deps.sh --fetch-fonts  # also download Inter to ~/.cache/scrollclaw/fonts
#
# Exit 0 = every required check passed. Exit 1 = something required is missing.
# Reads .env from the current directory, then from the skill directory, for any key
# that is not already set in the shell (an explicitly empty value counts as set).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
FETCH_FONTS="false"
while [ $# -gt 0 ]; do
  case "$1" in
    --fetch-fonts) FETCH_FONTS="true"; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

REQUIRED_FAILURES=0
pass()  { echo "  [ok]   $1"; }
fail()  { echo "  [FAIL] $1"; REQUIRED_FAILURES=$((REQUIRED_FAILURES + 1)); }
warn()  { echo "  [warn] $1"; }
info()  { echo "         $1"; }
header(){ echo; echo "--- $1 ---"; }

# load_env FILE: export KEY=VALUE lines for keys not already set. Never executes the file.
load_env() {
  local file="$1" line key value
  [ -f "$file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in ''|'#'*) continue ;; esac
    line="${line#export }"
    case "$line" in *=*) ;; *) continue ;; esac
    key="${line%%=*}"
    value="${line#*=}"
    key="${key//[[:space:]]/}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    case "$value" in \"*\") value="${value#\"}"; value="${value%\"}" ;; \'*\') value="${value#\'}"; value="${value%\'}" ;; esac
    if [ -z "${!key+x}" ]; then
      export "$key=$value"
    fi
  done < "$file"
}
load_env "$PWD/.env"
load_env "$SKILL_DIR/.env"

header "API keys"
if [ -n "${FAL_KEY:-}" ]; then
  pass "FAL_KEY is set (A-roll and B-roll video)"
else
  fail "FAL_KEY is missing (required for all video generation)"
  info "Get one at https://fal.ai/dashboard/keys, then put FAL_KEY=... in .env (chmod 600 .env)."
fi
if [ -n "${REPLICATE_API_TOKEN:-}" ]; then
  pass "REPLICATE_API_TOKEN is set (first frames)"
else
  warn "REPLICATE_API_TOKEN is not set: needed only for first frames (generate-first-frame.py)"
  info "Get one at https://replicate.com/account/api-tokens"
fi
if [ -n "${ELEVENLABS_API_KEY:-}" ]; then
  pass "ELEVENLABS_API_KEY is set (voice unify / voiceover)"
else
  warn "ELEVENLABS_API_KEY is not set: optional, for multi-clip voice consistency (STS) and faceless voiceover"
fi

header "Command-line tools"
FFMPEG="${FFMPEG:-$(command -v ffmpeg || true)}"
FFPROBE="${FFPROBE:-$(command -v ffprobe || true)}"
if [ -n "$FFMPEG" ]; then
  pass "ffmpeg: $FFMPEG"
  FILTERS="$("$FFMPEG" -hide_banner -filters 2>/dev/null || true)"
  if printf '%s\n' "$FILTERS" | grep -qE '^ *[^ ]+ +drawtext '; then
    pass "ffmpeg has drawtext (libfreetype)"
  else
    fail "ffmpeg is missing the drawtext filter (needs libfreetype)"
    info "macOS: brew install ffmpeg   Debian/Ubuntu: sudo apt install ffmpeg"
  fi
  if printf '%s\n' "$FILTERS" | grep -qE '^ *[^ ]+ +ass '; then
    pass "ffmpeg has ass (libass) for burned-in captions"
  else
    fail "ffmpeg is missing the ass filter (needs libass)"
    info "macOS: brew install ffmpeg   Debian/Ubuntu: sudo apt install ffmpeg"
  fi
else
  fail "ffmpeg not found"
  info "macOS: brew install ffmpeg   Debian/Ubuntu: sudo apt install ffmpeg"
fi
if [ -n "$FFPROBE" ]; then
  pass "ffprobe: $FFPROBE"
else
  fail "ffprobe not found (ships with ffmpeg)"
fi
if command -v jq >/dev/null 2>&1; then
  pass "jq: $(command -v jq) (handy for reading estimates and ledgers)"
else
  warn "jq not found: optional, handy for reading estimate JSON and spend-ledger.jsonl"
  info "macOS: brew install jq   Debian/Ubuntu: sudo apt install jq"
fi
if command -v curl >/dev/null 2>&1; then
  pass "curl: $(command -v curl)"
else
  warn "curl not found: only needed for --fetch-fonts"
fi

header "Python"
PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ]; then
  fail "python3 not found (3.9 or newer required)"
else
  if "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
    pass "python3 $("$PYTHON" -c 'import platform; print(platform.python_version())') at $PYTHON"
  else
    fail "python3 is older than 3.9 ($("$PYTHON" -V 2>&1))"
  fi
  if "$PYTHON" -c 'import PIL' 2>/dev/null; then
    pass "Pillow $("$PYTHON" -c 'import PIL; print(PIL.__version__)')"
  else
    fail "Pillow not importable by $PYTHON (needed for caption overlays)"
    info "python3 -m pip install Pillow   (Debian/Ubuntu: sudo apt install python3-pil)"
  fi
fi

header "Fonts"
FONT_DIR="${SCROLLCLAW_FONT_DIR:-$HOME/.cache/scrollclaw/fonts}"
INTER_URL="https://github.com/rsms/inter/releases/download/v3.19/Inter-3.19.zip"
if [ -f "$FONT_DIR/Inter-SemiBold.ttf" ]; then
  pass "Inter SemiBold in $FONT_DIR"
elif [ "$FETCH_FONTS" = "true" ]; then
  mkdir -p "$FONT_DIR"
  TMP_ZIP="$(mktemp "${TMPDIR:-/tmp}/scrollclaw-inter.XXXXXX")"
  if curl -fsSL "$INTER_URL" -o "$TMP_ZIP" && command -v unzip >/dev/null 2>&1 \
     && unzip -j -o "$TMP_ZIP" '*Inter-SemiBold.ttf' '*Inter-Bold.ttf' -d "$FONT_DIR" >/dev/null 2>&1; then
    pass "Inter downloaded to $FONT_DIR"
  else
    warn "Could not download Inter; caption scripts fall back to system fonts"
  fi
  rm -f "$TMP_ZIP"
else
  warn "Inter not cached; caption scripts fall back to system fonts"
  info "Run: bash scripts/check-deps.sh --fetch-fonts"
fi

echo
if [ "$REQUIRED_FAILURES" -eq 0 ]; then
  echo "All required checks passed."
  echo "Next: ask your agent for a UGC video. Paid steps print an estimate and wait for --max-usd."
  exit 0
fi
echo "$REQUIRED_FAILURES required check(s) failed. Fix them and re-run: bash scripts/check-deps.sh"
exit 1
