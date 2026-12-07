```
███████╗ ██████╗ ██████╗  █████╗     ██╗   ██╗ ██████╗  ██████╗
██╔════╝██╔═══██╗██╔══██╗██╔══██╗    ██║   ██║██╔════╝ ██╔════╝
███████╗██║   ██║██████╔╝███████║    ██║   ██║██║  ███╗██║     
╚════██║██║   ██║██╔══██╗██╔══██║    ██║   ██║██║   ██║██║     
███████║╚██████╔╝██║  ██║██║  ██║    ╚██████╔╝╚██████╔╝╚██████╗
╚══════╝ ╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═╝     ╚═════╝  ╚═════╝  ╚═════╝
```

**AI-generated UGC videos that look like a real person pulled out their phone and started talking.**

Brands pay $500–$5,000 per UGC video from human creators. A 20-second talking head with ScrollClaw costs about $5 in API calls per attempt on the standard tier (see [What it costs](#what-it-costs)).

Works with Claude Code, Codex, and any agent that reads SKILL.md.

> **Breaking change in 2.0.0: paid scripts need `--max-usd`.**
> Every script that calls a paid API (video, images, voice) now prints a cost estimate and exits with code 3 unless you pass `--max-usd <cap>`. Sora 2 is gone (shut down 2026-09-24); A-roll runs on Kling. `--pro` still works but maps to `--tier premium`. See [CHANGELOG.md](CHANGELOG.md) for the full list.

---

## The big idea

Most AI video looks like AI video. Cinematic drone shots. Perfect lighting. Orchestral energy. Nobody scrolls past that thinking "real person" — they think "ad" and keep moving.

UGC works because it looks like someone pulled out their phone and talked.

This skill makes AI produce that.

Not by adding filters after. By building the entire pipeline around anti-polish: persona research that steals real customer language, first frames that look like iPhone photos, motion prompts that produce handheld energy, audio that sounds like a kitchen not a studio, and post-production that adds grain instead of removing it.

---

## What it produces

```
Brand name + URL
      ↓
┌──────────────────────────────────────┐
│  0. Brand setup (brand-setup)        │ ← one-time: research brand, write context files
└──────────────────────────────────────┘
      ↓
Brand + Audience
      ↓
┌──────────────────────────────────────┐
│  1. Persona research                 │ ← mines real reviews for exact language
│     (+ optional StealAds rival scan) │
│  2. Creator profile                  │ ← persistent AI "creator" with locked identity
│  3. Format + script                  │ ← 6 formats with shot-by-shot enforcement
│  4. First frame (Nano Banana 2.1)    │ ← iPhone-realistic, not AI-looking
│  5. A-roll (Kling 3 / Kling 4 prem.) │ ← talking head with synced voice + lip sync
│  6. B-roll (Kling 3 Standard)        │ ← contextual scenes, env-matched, no audio
│  7. Audio orchestration              │ ← native voice, ElevenLabs STS to unify
│  8. Post-production                  │ ← color grade, grain, frame rate
│  9. Captions                         │ ← native platform-style overlays
│ 10. Virality scoring                 │ ← 7-criteria gate, only 70+ publishes
└──────────────────────────────────────┘
      ↓
Scroll-stopping UGC video
```

## 6 formats

| Format | What it is | Duration |
|--------|-----------|----------|
| **Talking Head** | One person, one camera, honest review | 15-25s |
| **Hook Face + Demo** | Emotive face stops scroll → product demo | 15s max |
| **Podcast Clip** | Fake podcast guest — mic, headphones, authority | 8-20s |
| **Wall of Text** | Animated person + dense text overlay | 4-8s |
| **Visual Transformation** | Named concept ("The Scroll Trap") + before/after | 10-25s |
| **Hybrid Transformation** | Talking head bookends + slideshow mechanism bridge | 20-30s |

## Install

```bash
git clone https://github.com/TheMattBerman/scrollclaw.git
cd scrollclaw
./install.sh            # installs to ~/.claude/skills/scrollclaw
./install.sh --codex    # also installs to ${CODEX_HOME:-~/.codex}/skills/scrollclaw
./install.sh --dry-run  # show what would happen
```

Other agents: copy the folder wherever your agent loads skills from, or use `./install.sh --target <skills dir>`. Reinstalling replaces the skill files but never touches your workspace. `./uninstall.sh` removes the installed copy.

Your campaign files live in `./workspace` in the directory you run the agent from, or wherever `SCROLLCLAW_WORKSPACE` points. They are never written inside the skill folder.

## What you need

### API keys

Copy `.env.example` to `.env` (in your project or the skill folder) and fill in:

| Key | Required | What it does |
|-----|----------|-------------|
| `FAL_KEY` | Yes | Kling video (A-roll and B-roll) via fal.ai |
| `REPLICATE_API_TOKEN` | Yes, for first frames | Nano Banana first frames; optional Kling Omni override |
| `ELEVENLABS_API_KEY` | Optional | Voice unify (speech-to-speech) for multi-clip videos, voiceovers |
| `SCROLLCLAW_BUDGET_USD` | Optional | Per-campaign budget, default `25` |

Get keys: [fal.ai](https://fal.ai/dashboard/keys) · [Replicate](https://replicate.com/account/api-tokens) · [ElevenLabs](https://elevenlabs.io/app/settings/api-keys)

Virality scoring uses your agent's own vision; no extra key.

### System requirements

- **Python 3.9+** with Pillow (`pip install pillow`, or `sudo apt install python3-pil`)
- **ffmpeg** with `drawtext` (libfreetype) and `ass` (libass) filters (`sudo apt install ffmpeg` or `brew install ffmpeg`)
- **curl** and **jq**
- **Inter font** (`bash scripts/check-deps.sh --fetch-fonts` downloads it to `~/.cache/scrollclaw/fonts`)

Works with the bash 3.2 that ships on macOS.

### Check everything

```bash
bash scripts/check-deps.sh
```

## Models

All model ids, field names, prices and verification dates live in [`models.json`](models.json). Every generation step takes `--tier standard|premium` or `--model <id>`. Nothing falls back to another paid model unless you pass `--fallback-model`.

| Step | Standard (default) | Premium (`--tier premium`) |
|------|--------------------|----------------------------|
| First frame | Nano Banana 2.1 (`google/nano-banana-2.1`) | Nano Banana Pro (`google/nano-banana-pro`) |
| A-roll | Kling 3 Pro i2v, native audio, 3-15s | Kling 4.0 i2v (`kling/v4/image-to-video`), up to 30s single takes, 720p/1080p/4k |
| B-roll | Kling 3 Standard, audio off | Kling 3 Pro, audio off |
| Voice unify | ElevenLabs `eleven_multilingual_sts_v2` | — |
| Voiceover | ElevenLabs `eleven_flash_v2_5` | ElevenLabs `eleven_v4` |

Overrides (`--model`): Seedance 2.0 (lip-sync A-roll), Gemini Omni 1.2 Flash (`--model omni-1.2`, see below), Kling 3 Omni on Replicate (`--provider replicate`). Kling 4.0 and Omni 1.2 are checked for API availability before each run; if fal has not listed the endpoint, the script stops with a clear message (exit 4) and costs nothing.

**Omni 1.2 (opt-in A-roll).** `--model omni-1.2` selects Google's Gemini Omni 1.2 Flash on fal (`google/gemini-omni-flash/v1.2/image-to-video`). It is not a Kling model and never a default. Image-to-video only, 3-15s, native audio always on, `--resolution` 360p/720p (default)/1080p/4k, `--aspect-ratio` 9:16 (default, sent explicitly because fal defaults to 16:9) or 16:9. Price per second of output: $0.0273 at 360p, $0.0819 at 720p, $0.1229 at 1080p, $0.2457 at 4k (8s at 720p: about $0.66), plus input-token charges of $1.50 per 1M tokens that the estimate leaves out (well under a cent per clip). Source: [fal llms.txt](https://fal.ai/models/google/gemini-omni-flash/v1.2/image-to-video/llms.txt), checked 2026-12-07.

`bash scripts/check-models.sh --online` checks every listed endpoint for free and flags anything that has been sunset.

## What it costs

Prices from `models.json` (checked 2026-12-07). List prices drift; `scripts/check-models.sh --online` re-checks endpoints.

| Step | Mode | Tier | Model | Price | Example |
|---|---|---|---|---|---|
| A-roll | i2v | standard | `fal-ai/kling-video/v3/pro/image-to-video` | $0.112/s silent, $0.168/s with audio | 8s clip with audio: $1.34 |
| A-roll | i2v | premium | `kling/v4/image-to-video` | $0.157/s at 720p, $0.235/s at 1080p, $0.549/s at 4k | 8s clip with audio: $1.88 |
| A-roll | t2v | standard | `fal-ai/kling-video/v3/pro/text-to-video` | $0.112/s silent, $0.168/s with audio | 8s clip with audio: $1.34 |
| B-roll | i2v | standard | `fal-ai/kling-video/v3/standard/image-to-video` | $0.084/s silent, $0.126/s with audio | 5s clip, no audio: $0.42 |
| B-roll | t2v | standard | `fal-ai/kling-video/v3/standard/text-to-video` | $0.084/s silent, $0.126/s with audio | 5s clip, no audio: $0.42 |
| B-roll | i2v | premium | `fal-ai/kling-video/v3/pro/image-to-video` | $0.112/s silent, $0.168/s with audio | 5s clip, no audio: $0.56 |
| B-roll | t2v | premium | `fal-ai/kling-video/v3/pro/text-to-video` | $0.112/s silent, $0.168/s with audio | 5s clip, no audio: $0.56 |
| First frame | - | standard | `google/nano-banana-2.1` | not published | set --max-usd as the cap |
| First frame | - | premium | `google/nano-banana-pro` | not published | set --max-usd as the cap |
| Voice unify (STS) | - | standard | `eleven_multilingual_sts_v2` | ElevenLabs credits |  |
| Voiceover (TTS) | - | standard | `eleven_flash_v2_5` | ElevenLabs credits |  |
| Voiceover (TTS) | - | premium | `eleven_v4` | ElevenLabs credits |  |
| Voice design | - | standard | `eleven_ttv_v3` | ElevenLabs credits |  |

Worked example, a 20s talking head on the standard tier:

- 3 x 8s A-roll (fal-ai/kling-video/v3/pro/image-to-video): $4.03
- 2 x 5s B-roll (fal-ai/kling-video/v3/standard/image-to-video, audio off): $0.84
- 3 first frames (Nano Banana 2.1, price not published on Replicate; about $0.04-0.06 each on fal)
- About $5.02 per attempt, plus rerolls (about 1 in 3 clips needs one for hand artifacts).

## Spending safely

1. **Estimate first.** Every paid script accepts `--dry-run`, which prints the payload and a JSON estimate without touching the network. `python3 scripts/scrollclaw_gen.py estimate --step aroll --seconds 8` prices a job directly.
2. **Approve with a cap.** Without `--max-usd`, a paid script prints the estimate and exits with code 3. With `--max-usd 2.00`, it refuses to run if the estimate is higher. When a price is not published (Replicate first frames), `--max-usd` is the hard cap.
3. **Budget.** `SCROLLCLAW_BUDGET_USD` (default 25) caps total spend per campaign, counted from the campaign's `spend-ledger.jsonl`.
4. **Ledger.** Every paid call appends a row to `workspace/campaigns/<slug>/spend-ledger.jsonl`: model, estimate, status. Failed submits are marked not billable; timeouts and cancels are marked so you can check them with the provider.
5. **Batches.** `scripts/batch-campaign.sh --dry-run` prints per-row and total estimates. A real run needs `--max-usd <total> --yes`.
6. **No silent fallback.** If a model is unavailable the script stops (exit 4) and tells you what to try. Ctrl-C or a timeout cancels the provider job.

Exit codes: `0` ok, `1` failed, `2` usage or sunset model, `3` spend gate or budget, `4` model unavailable, `130` interrupted.

Agents using the skill are told to show you the estimate and ask before adding `--max-usd`.

## Works with StealAds (optional)

If your agent has the [StealAds](https://stealads.ai) connector, the optional **stealads-research** stage pulls what rivals and your category are running on Meta (hooks, formats, run lengths) into `workspace/campaigns/<slug>/rival-hooks.md`. Persona uses it to aim for the white space, and scoring checks hook differentiation against it.

It is research only: read tools are free, a live pull is quoted first and needs your explicit yes, and ScrollClaw never creates, tracks or saves ads in StealAds. StealAds is a connector, not an API key; nothing goes in `.env`. ScrollClaw works the same without it.

## Quick start — your first video

1. **Install** (`./install.sh`) and run `bash scripts/check-deps.sh`.
2. **Set up brand context** — ask your agent to run **brand-setup** with your brand name and URL. It researches the brand and writes three files to `workspace/brand/`. Or copy the templates:
   ```bash
   mkdir -p workspace/brand
   cp assets/voice-profile-template.md workspace/brand/voice-profile.md
   cp assets/positioning-template.md workspace/brand/positioning.md
   cp assets/audience-template.md workspace/brand/audience.md
   ```
3. **Tell the agent the brand and audience** — it runs persona research (optionally with a StealAds rival scan).
4. **Pick a format** — the skill recommends one based on your goal.
5. **Approve the script** — it writes one mapped to the format's shot breakdown.
6. **Generate the first frame** — review the estimate, approve, then review the frame before committing to video.
7. **Generate A-roll + B-roll** — Kling with native audio for the talking head, Kling visual-only for B-roll. Each run shows an estimate first.
8. **Post-production + captions** — automated color grade, grain, caption overlay.
9. **Virality score** — only publish if it scores 70+.

## Key findings from testing

- **Kling replaces Sora.** Sora 2 was shut down on 2026-09-24. Kling 3 Pro is the default A-roll (native audio and lip sync, 3-15s); Kling 4.0 is the premium tier for longer single takes.
- **The model's native voice beats ElevenLabs TTS** for talking heads. TTS sounds fake; native generation does voice and lip sync together. For multi-clip videos, stitch first, then unify the voice with ElevenLabs speech-to-speech (`scrollclaw_gen.py sts`). A single 30s Kling 4.0 take often avoids the unify step.
- **B-roll must be environment-matched.** Extract a frame from the A-roll and feed it to Kling. Generic B-roll looks like stock footage.
- **B-roll is visual-only.** Audio off saves about a third on B-roll; the A-roll voice continues over the cutaway.
- **Captions go LAST** — after post-production. Grain degrades caption pills.
- **AI cannot generate realistic UI/app screens.** Use real screenshots for demos.
- **Describe audio by how it sounds, not the gear.** "Clean, natural, close and present" works. "Shure SM7B" doesn't.
- **About 1 in 3 generations has hand artifacts.** Reroll, don't fix the prompt. Budget for it.
- **Multi-frame formats: chain from frame 1.** Generate the canonical face first, then reference it for every subsequent frame. Parallel generation causes face drift.

## Development

```bash
python3 evals/run.py          # offline suite: fake providers, network blocked, ffmpeg fixtures
bash scripts/check-models.sh  # registry checks (add --online for free endpoint checks)
```

The suite never calls a live provider; it fails if anything tries to reach the network. CI runs it on Linux and macOS. Manual agent evals (does the agent ask before spending?) are in [`evals/manual/`](evals/manual/README.md). Older test reports are in [`docs/history/`](docs/history/).

## Architecture

```
scrollclaw/
├── SKILL.md                    Router — read first; spend rules, stage routing
├── models.json                 Model registry: ids, tiers, fields, prices, verified dates
├── models.schema.json
├── install.sh / uninstall.sh
├── _system/
│   ├── DOCTRINE.md             Core doctrine, format selection, pipeline routing
│   └── references/             Brand/campaign protocol, creators, formats, color, taste
├── brand-setup/                Step 0: one-time brand research + file generation
├── stealads-research/          Optional: rival hooks via the StealAds connector
├── persona/                    Step 1: persona research + scripting
├── first-frame/                Step 2: canonical frame generation
├── animate/                    Step 3: A-roll (Kling 3 Pro / Kling 4.0)
│   └── references/video-api.md
├── b-roll/                     Step 4: B-roll (Kling 3)
│   └── references/kling-api.md
├── assemble/                   Step 5: stitch, voice unify, post, captions
├── score/                      Step 6: virality scoring gate
├── scripts/
│   ├── scrollclaw_gen.py       Generation core: estimates, spend gate, ledger, providers
│   ├── generate-clip.sh / generate-broll.sh / generate-first-frame.py / extend-clip.sh
│   ├── batch-campaign.sh       Batch generation with total estimate
│   ├── check-models.sh / check-deps.sh / pre-flight.sh / qa-check.sh
│   └── stitch-video.sh / post-production.sh / add-captions.sh / build-hook-demo.sh / ...
├── evals/                      Offline suite (run.py), fake providers, manual agent evals
├── docs/history/               ScrollClaw 1.x test reports
└── assets/                     Campaign brief + brand templates
```

## Brand & Campaign Context

ScrollClaw persists work across sessions so campaign 10 takes a fraction of campaign 1.

```
workspace/
├── brand/                      ← Written by brand-setup, another brand skill, or manually from assets/ templates
│   ├── voice-profile.md        ← Informs script tone
│   ├── positioning.md          ← Informs persona research direction
│   └── audience.md             ← Anchors creator archetype selection
├── creators/                   ← Global creator profiles (reuse across campaigns)
└── campaigns/<slug>/
    ├── brief.md                ← Campaign brief
    ├── persona-research.md     ← Extracted customer language
    ├── rival-hooks.md          ← Optional, from stealads-research
    ├── creators/               ← Campaign-specific creator overrides
    ├── scripts/                ← Approved scripts
    ├── frames/                 ← First frames + context frames
    ├── clips/                  ← A-roll, B-roll, assembled finals
    ├── scores/                 ← Virality score cards
    ├── spend-ledger.jsonl      ← Every paid call (append-only)
    ├── output-log.md           ← All prompt params (append-only)
    └── learnings.md            ← What worked, what didn't (append-only)
```

Full context protocol: [`_system/references/brand-campaign-context.md`](_system/references/brand-campaign-context.md)

---

Built by [Matt Berman](https://x.com/TheMattBerman) · [Emerald Digital](https://emeralddigital.dev) · [Big Players Newsletter](https://bigplayers.beehiiv.com)

Full documentation: [_system/DOCTRINE.md](_system/DOCTRINE.md)
