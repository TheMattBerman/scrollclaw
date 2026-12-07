---
name: scrollclaw-animate
description: "ScrollClaw animate stage: turn an approved first frame into A-roll talking-head clips with native lip-synced audio (Kling 3 Pro by default, Kling 4.0 with --tier premium). Use when the user says 'animate clip', 'generate clip', 'a-roll', 'talking head clip', 'kling a-roll' or 'animate this'. Shows a cost estimate and waits for approval before spending."
---

# Animate (A-Roll)

Turns first frames into talking head clips with synced lip movement and audio. Image-to-video is the default — text-to-video is the fallback.

**Models (from `$SKILL_DIR/models.json`):** `--tier standard` (default) is `fal-ai/kling-video/v3/pro/image-to-video` (3-15s, native audio). `--tier premium` is `kling/v4/image-to-video` (3-30s single takes, stereo dialogue audio, 720p/1080p/4k). Opt-in only: `--model omni-1.2` is Google's Gemini Omni 1.2 Flash on fal (`google/gemini-omni-flash/v1.2/image-to-video`; 3-15s, native audio, 360p/720p/1080p/4k, 9:16 or 16:9, $0.0819/s at 720p). Use it only when the user asks for Omni 1.2; it is not a Kling model. There is no silent fallback: if a model fails, the script stops and tells you what to try next. Sora 2 was shut down on 2026-09-24 and is no longer used.

## Prerequisites

- First frame approved (from the **first-frame** stage)
- Script with `[A-ROLL]` segments tagged (from the **persona** stage)

## Motion Prompting

Read `$SKILL_DIR/animate/references/motion-prompting.md` for the structured prompt format. Use labeled fields, not prose paragraphs:

- **Camera**: handheld energy, micro-shake, slight reframe
- **Subject**: keep generic (the first frame defines appearance)
- **Dialogue**: include the actual script lines. The A-roll model generates synced lip movement + audio
- **Audio**: describe the RESULT, not the gear. "Clean natural podcast audio, voice close and present, subtle room tone" works. Naming specific mics doesn't.
- **Environment & light**: practical light, deep focus, real-world setting
- **Style & mood**: iPhone selfie-camera realism, not cinematic

## Generation

**USE THE SCRIPTS. DO NOT construct API calls manually.** They handle field names, image upload, polling, cancel-on-timeout, download validation and the spend ledger.

**Step 1: estimate ($0, nothing is sent).**

```bash
bash "$SKILL_DIR/scripts/generate-clip.sh" \
  --image workspace/campaigns/<slug>/frames/frame1.png \
  --prompt-file workspace/campaigns/<slug>/motion-prompt.txt \
  --output workspace/campaigns/<slug>/clips/a-roll-01.mp4 \
  --log-file workspace/campaigns/<slug>/output-log.md \
  --label a-roll-01 --seconds 8
# -> {"model": "fal-ai/kling-video/v3/pro/image-to-video", "usd_estimate": 1.344, ...}  (exit 3)
```

**Step 2: show the estimate, get the user's yes, then run the same command with `--max-usd`.**

```bash
bash "$SKILL_DIR/scripts/generate-clip.sh" ... --max-usd 1.40
```

Variants:

```bash
# Premium: Kling 4.0 (longer single takes, 1080p default). Probed for availability first.
bash "$SKILL_DIR/scripts/generate-clip.sh" --tier premium --image ... --seconds 12 --resolution 1080p ...

# Opt-in: Gemini Omni 1.2 Flash (only when the user asks for it). 720p default, 9:16 sent explicitly. Probed for availability first.
bash "$SKILL_DIR/scripts/generate-clip.sh" --model omni-1.2 --image ... --seconds 8 --resolution 720p ...

# Inspect the exact request without spending
bash "$SKILL_DIR/scripts/generate-clip.sh" --image ... --prompt-file ... --output ... --dry-run

# Explicit Replicate path (Kling 3 Omni), only if the user asks for Replicate
bash "$SKILL_DIR/scripts/generate-clip.sh" --provider replicate --image ... --max-usd <cap>

# Text-to-video: exploration only. Never for a locked creator (every clip is a new random person).
bash "$SKILL_DIR/scripts/generate-clip.sh" --prompt-file scene-prompt.txt --output ... --aspect-ratio 9:16
```

Exit codes: `3` spend gate or campaign budget (nothing sent), `4` the premium model (or Omni 1.2) is not live on fal (offer `--tier standard`), `2` config (missing key, sunset model), `1` the job failed or timed out (a timed-out job is cancelled and logged as "may be billed"; no second job is started).

## API Reference

Read `$SKILL_DIR/animate/references/video-api.md` for the field cheat-sheet: Kling 3 takes `start_image_url` and a **string** duration `"3"`-`"15"`; Kling 4.0 takes an **integer** duration 3-30 and no aspect ratio or audio flag (aspect follows the image, audio is always on); Omni 1.2 takes `image_url`, an **integer** duration 3-15, `aspect_ratio` and `resolution`, and has no audio flag. Out-of-range durations are snapped with a warning.

## Prompt Rejections

If the provider rejects the prompt or the job fails:
- Soften the motion prompt (keep the first frame)
- Remove potentially sensitive descriptions
- Ask the user before retrying: a retry is a new paid job with its own estimate

## Key Findings

- Include the actual script in the Dialogue field: the model generates synced lip movement
- For podcast audio: describe the RESULT, not the gear
- Keep Subject descriptions generic: the first frame already defines appearance
- About 1 in 3 clips has hand artifacts. Budget for rerolls and say so in the estimate

## Brand Memory Integration

### Reads
| File | Purpose |
|------|---------|
| `workspace/campaigns/<slug>/frames/frame1.png` | Canonical face, fed to image-to-video to lock creator identity |
| `workspace/campaigns/<slug>/scripts/<format>-script.md` | A-roll segments, dialogue, shot timing |
| `workspace/campaigns/<slug>/creators/creator-<name>.md` | Creator energy/vibe reference for motion prompting |
| `workspace/creators/creator-<name>.md` | Fallback if no campaign-specific profile exists |

### Writes
| File | Notes |
|------|-------|
| `workspace/campaigns/<slug>/clips/a-roll-01.mp4` | One file per A-roll segment |
| `workspace/campaigns/<slug>/output-log.md` | Model, duration, provider, request id, estimate (append-only) |
| `workspace/campaigns/<slug>/spend-ledger.jsonl` | One row per paid job (written by the scripts) |

### Context loading

```
🎥 Animate context loaded:
  ✓ First frame: workspace/campaigns/ridge-q1/frames/frame1.png
  ✓ Script: talking-head (A-roll segments: 3)
  ✓ Creator: Maya
  ✓ Campaign: ridge-q1
```

## Contract

### Input
- Required: approved `frame1.png` plus a script with `[A-ROLL]` segments
- Optional: creator profile details, alternate prompt file, `--tier premium`, `--model` override
- Format: workspace image and markdown files plus motion prompt text
- Source: first-frame and persona stages, and `references/motion-prompting.md`

### Output
- Produces: one A-roll clip per `[A-ROLL]` segment plus append-only generation logs
- Format: MP4 files in `workspace/campaigns/<slug>/clips/` and rows in `output-log.md`
- Default behavior: estimate, get approval, then run Kling image-to-video with the approved first frame; text-to-video only for exploration when no creator is locked
- Downstream use: b-roll and assemble stages

### Validation
- Pre-conditions: first frame is approved, script is tagged correctly, the prompt includes the actual dialogue, and the user approved the estimate
- Post-conditions: local MP4 is saved, creator identity holds, and lip movement/audio feel believable enough to cut into a final video
- Failure checks: adjust the prompt if the provider rejects it; reroll (with approval) if hands/face break realism or the clip is too synthetic to pass downstream

## Output

- A-roll clips (MP4) in `workspace/campaigns/<slug>/clips/`
- Each clip named `a-roll-<segment>.mp4` corresponding to an `[A-ROLL]` script segment
- Generation params logged to `workspace/campaigns/<slug>/output-log.md`

## Next Step

A-roll done → the **b-roll** stage for environment shots, or **assemble** if no B-roll is needed.
