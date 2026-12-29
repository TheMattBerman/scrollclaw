---
name: scrollclaw
description: "Router and orchestrator for AI UGC video production: persona research, locked AI creators, first frames, Muse A-roll with native lip-synced audio, B-roll, assembly, captions and a virality gate. Use when the user says 'make a UGC video', 'ugc campaign', 'ai ugc', 'talking head video', 'product review video', 'scrollclaw', or asks for any single stage (first frame, animate, b-roll, assemble, score). Every paid step shows a cost estimate and waits for the user's yes."
---

# ScrollClaw

AI-generated UGC videos that look like a real person pulled out their phone and started talking.

## How to use this skill

`SKILL_DIR` is the directory containing this SKILL.md. Every command below and in the stage files is written as `"$SKILL_DIR/scripts/..."`; substitute the real path.

1. **Read `$SKILL_DIR/_system/DOCTRINE.md` first.** It holds the format selection, anti-patterns, taste calibration and routing rules. It is not loaded automatically.
2. Then read the stage file for where the user is: `$SKILL_DIR/<stage>/SKILL.md`.
3. Campaign files live in the user's workspace, not in the skill directory: `./workspace` in the directory you run from, or `$SCROLLCLAW_WORKSPACE`. See `$SKILL_DIR/_system/references/brand-campaign-context.md`.

## The Pipeline

```
Brand name + URL
      ↓
brand-setup         One-time brand research + file generation (step 0)
      ↓
persona             Persona research, creator profiles, approved script
  (stealads-research, optional: winning rival video hooks as inspiration)
first-frame         Canonical face image (Nano Banana 3; premium: Nano Banana Pro)
animate             A-roll talking head clips (Muse Video 2 for speech, Omni 1.2 for demos, Kling 4.5 backup)
b-roll              Environment + product shots (Omni 1.2, audio stripped)
assemble            Stitch + unified voice + post-production + captions
score               Virality gate (70+ to publish)
      ↓
Scroll-stopping UGC video
```

Models, tiers and prices live in `$SKILL_DIR/models.json`. Never hardcode a model id; pass `--tier auto|standard|premium` or `--model <id from models.json>`.

## Spending money (non-negotiable)

Every paid script (`generate-clip.sh`, `generate-broll.sh`, `generate-first-frame.py`, `extend-clip.sh`, `batch-campaign.sh`, `scrollclaw_gen.py sts|tts`) refuses to spend without `--max-usd`:

1. Run the command **without** `--max-usd`. It prints a JSON estimate (`usd_estimate`) and exits 3. Nothing is sent.
2. Show the user the estimate in plain words ("8s A-roll on Muse Video 2: about $0.64") and ask for a yes.
3. Only after an explicit yes, re-run the same command with `--max-usd <estimate or a bit above>`.

Never pick a `--max-usd` on your own initiative, never raise the campaign budget (`--budget-usd`, `SCROLLCLAW_BUDGET_USD`) without the user asking, and never retry a failed or timed-out job on another model without asking. Exit codes: 3 = gate or budget, 4 = selected model unavailable (offer `--tier standard`), 2 = config (missing key, sunset model).

## Routing

| User says / wants | Stage |
|-------------------|-------|
| "Set up a brand" / "Initialize brand" / "New brand" / "Brand research" | **brand-setup** (one-time, before the first campaign) |
| "Make me a UGC video" / "Start a campaign" / "I need ugc" | **persona** (start at the beginning) |
| "Research this brand" / "Create a creator profile" / "Write a script" | **persona** |
| "What's working for competitors?" / "Use StealAds" / "Rival hooks" | **stealads-research** (optional, needs the StealAds connector) |
| "Generate the first frame" / "Make a face image" / "Nano Banana" | **first-frame** |
| "Animate this" / "Make a talking head clip" / "A-roll" / "Kling" | **animate** |
| "Generate B-roll" / "Product shot" / "Environment shot" | **b-roll** |
| "Stitch the clips" / "Add captions" / "Post-production" / "Assemble" | **assemble** |
| "Score this video" / "Is this ready to publish?" | **score** |
| "Run the full pipeline" | Start at **persona**, proceed stage by stage |

Broad outcome requests stay here at the router: start the pipeline instead of asking the user to pick a stage. Stage-specific requests go straight to that stage's file. If the user isn't sure where they are, ask **"Where are you in the pipeline?"** and show the steps above.

**StealAds is optional.** During persona research, offer once: "Want me to pull what's working in your competitors' video ads from StealAds?" If the user agrees and the StealAds connector is present, read `$SKILL_DIR/stealads-research/SKILL.md`. If the connector is missing, say so and continue without it. Persona work never blocks on StealAds.

## Contract

### Input
- Required: brand/product context plus a campaign goal, or an existing campaign workspace if resuming
- Optional: format preference, creator profile, screen recordings/screenshots, existing clips, campaign slug
- Format: raw text, URL, file paths, or `workspace/campaigns/<slug>/` files
- Source: user prompt, campaign brief, and upstream `workspace/brand/` files

### Output
- Produces: a route decision to the correct stage, or a sequential full-pipeline run starting at **persona**
- Format: inline orchestration plus saved workspace artifacts produced by the stages
- Default behavior: broad requests start at **persona** and continue stage by stage until blocked by missing inputs, an approval gate (including every spend approval), or a dependency failure
- Downstream use: persona, first-frame, animate, b-roll, assemble, score

### Validation
- Pre-conditions: workspace exists or can be initialized before generation steps begin
- Post-conditions: the user knows the current stage, the next stage, which workspace artifacts were produced, and what was spent (`workspace/campaigns/<slug>/spend-ledger.jsonl`)
- Failure checks: do not leave the user at a vague route; if blocked, name the exact missing file, asset, approval or key

---

## Quick Start

**Check setup first ($0):**
```bash
bash "$SKILL_DIR/scripts/check-deps.sh"
```

**First campaign:**
1. Set up brand context (one-time per brand):
   - **Recommended:** run the **brand-setup** stage with the brand name + URL. It researches the brand and writes all three brand files.
   - **Alternative:** copy the templates from `$SKILL_DIR/assets/` into `workspace/brand/` and fill them in.
2. Initialize the workspace (in the user's project directory, not the skill directory):
   ```bash
   CAMPAIGN="my-campaign"
   mkdir -p workspace/campaigns/$CAMPAIGN/{creators,scripts,frames,clips,scores}
   cp "$SKILL_DIR/assets/campaign-brief-template.md" workspace/campaigns/$CAMPAIGN/brief.md
   touch workspace/campaigns/$CAMPAIGN/output-log.md workspace/campaigns/$CAMPAIGN/learnings.md
   ```
3. Fill in `workspace/campaigns/$CAMPAIGN/brief.md`.
4. persona → first-frame → animate → b-roll → assemble → score.

---

## What ScrollClaw Needs

| Key | Required | Used by |
|-----|----------|---------|
| `FAL_KEY` | Yes | Muse A-roll and B-roll (fal.ai) |
| `REPLICATE_API_TOKEN` | For first frames | Nano Banana (Replicate) |
| `ELEVENLABS_API_KEY` | Optional | Multi-clip voice consistency (STS), faceless voiceover |
| StealAds connector | Optional | Rival hook research (a connector in your agent, not a key) |

Scripts read `.env` from the current directory, then the skill directory. Virality scoring is done by you, the host agent, from the frames `qa-check.sh` extracts. No extra model key is needed.

---

## Six Formats

| Format | Duration | Best for |
|--------|----------|---------|
| Talking Head | 15-25s | Product review, honest take |
| Hook Face + Demo | 15s max | App/tool demos |
| Podcast Clip | 8-20s | Authority, credibility |
| Wall of Text | 4-8s | Hot take, faceless |
| Visual Transformation | 10-25s | Before/after concept |
| Hybrid Transformation | 20-30s | Complex mechanism explanation |

---

## Key Findings (from testing)

- The A-roll model's native voice + lip sync beats ElevenLabs TTS for talking heads. TTS sounds fake.
- B-roll must be environment-matched. Extract a frame from the A-roll and feed it to the B-roll model.
- Captions go LAST, after post-production. Grain degrades caption pills.
- AI cannot generate realistic app screens. Use real screenshots.
- About 1 in 3 A-roll generations have hand artifacts. Reroll, don't fix the prompt (and budget for it).
- Multi-frame formats: chain from frame 1 (`generate-first-frame.py --reference frames/frame1.png`). Parallel generation causes face drift.

---

For full doctrine, format blueprints, anti-patterns, and taste calibration: [`_system/DOCTRINE.md`](_system/DOCTRINE.md)
