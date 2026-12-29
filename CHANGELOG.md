# Changelog

## 2.1.0 — 2026-12-29

### Added

- Auto selects Nano Banana 3 for frames, Muse Video 2 for speech and Gemini Omni 1.2 Flash for demos and cutaways. Kling 4.5 Preview covers longer takes and backup duty. Explicit standard and premium tiers retain the 2.0 models.
- Added shot selection to estimates, clips and batches. B-roll strips native audio by default.
- One optional backup after a rejected submission. Ambiguous submissions count against budget and never retry automatically.
- `models.json` entries can carry `aliases` (short `--model` names); `validate-registry` rejects duplicate or colliding aliases.

## 2.0.0 — 2026-12-07

### Breaking

- **Spend gate.** Every script that calls a paid API (`generate-clip.sh`, `generate-broll.sh`, `extend-clip.sh`, `generate-first-frame.py`, `batch-campaign.sh`, `scrollclaw_gen.py aroll|broll|image|sts|tts`) prints a cost estimate and exits with code 3 unless you pass `--max-usd <cap>`. Scripts and automations that called them without it will stop. Add `--dry-run` to see the estimate, then rerun with `--max-usd`.
- **Sora removed.** OpenAI shut down the Sora 2 API on 2026-09-24, and the fal and Replicate endpoints went with it. A-roll now runs on Kling 3 Pro (`--tier standard`, default) or Kling 4.0 (`--tier premium`). Sora model ids stay in `models.json` as `sunset` and fail with a clear message (exit 2).
- **`--pro` → `--tier premium`.** `--pro` still works and prints a deprecation warning.
- **`--character-id` removed** (it was a Sora feature). Identity comes from the canonical first frame; the flag exits 2.
- **`batch-campaign.sh`:** `--dual-output` and `--character-ids` removed (exit 2). It now needs `--image-dir` (or `--allow-t2v`), prints per-row and total estimates, and runs only with `--max-usd <total> --yes`.
- **No silent fallback.** fal → Replicate fallback is gone. `--provider replicate` (or `--fallback-model <id>`, used only when the submit is rejected) is an explicit choice.
- **B-roll audio off by default** (`generate_audio: false`); `--with-audio` turns it on. `--no-audio` is accepted as a no-op.
- **Skill layout.** `_system/SKILL.md` is now `_system/DOCTRINE.md` (the router tells agents to read it). `animate/references/sora-api.md` is now `video-api.md`. `b-roll/references/orchestrator.md` (a duplicate) is removed. Stage frontmatter no longer carries agent-specific metadata.
- **`OPENROUTER_API_KEY` dropped.** No script used it; scoring uses the agent's own vision.

### Added

- `models.json` model registry (+ `models.schema.json`) with tiers, field mappings, prices, sources and verification dates. `--tier standard|premium` and `--model <id>` on every generation step.
- `scripts/scrollclaw_gen.py`: stdlib generation core with estimates, spend gate, per-campaign budget (`SCROLLCLAW_BUDGET_USD`, default 25), `spend-ledger.jsonl`, provider cancel on timeout or Ctrl-C, and validated downloads.
- `scripts/check-models.sh` (`--online` checks endpoints for free; Kling 4.0 API availability probe).
- First frames: Nano Banana 2.1 (standard) and Nano Banana Pro (premium); `--reference` for the canonical face.
- ElevenLabs speech-to-speech (`sts`) and TTS (`tts`) through the same gate.
- `install.sh` / `uninstall.sh` for Claude Code (`--codex` for Codex, `--target` for anything else). Reinstall never touches the workspace.
- Optional `stealads-research` stage (research only) writing `rival-hooks.md`; persona offers it once, score checks hook differentiation.
- `evals/run.py`: offline suite with fake providers and a network guard. CI on ubuntu-latest and macos-latest.
- `VERSION`, `CHANGELOG.md`, `CLAUDE.md`, `AGENTS.md`, `.env.example`.

### Fixed

- Local first-frame images were sent to fal as file paths; they are now data URIs (fal) or uploads (Replicate).
- `extend-clip.sh` passed arguments incorrectly and broke on spaces.
- `post-production.sh` with voice at 4K (single filter graph, no `eval`), hardcoded ffmpeg paths.
- Captions with apostrophes, braces and backslashes in `add-captions.sh`; `--font` with a file path; `--highlight-word`.
- `stitch-video.sh` and `build-hook-demo.sh` with silent clips (audio/video length drift); `bc` dependency removed.
- `create-creator.sh` name validation, duplicate Voice section, GNU-only `sed -i`.
- Caption scripts no longer `pip install` at runtime; macOS font fallbacks; fonts cached in `~/.cache/scrollclaw/fonts`.
- `check-deps.sh` checks keys, ffmpeg filters, jq, curl, Python and Pillow, and parses `.env` safely.
- Bash 3.2 compatibility across scripts (macOS).

### Removed

- OpenClaw-specific install paths and metadata. The skill no longer depends on OpenClaw.
- GrowthClaw dependency language (any brand skill, `brand-setup`, or the templates can write brand files).
- `SMOKE-TEST.md`, `VIRALITY-SCORES.md` and `test-output/` moved to `docs/history/` (paths anonymized).

## 1.x

Sora 2 A-roll, Kling B-roll, OpenClaw-first install. See git history.
