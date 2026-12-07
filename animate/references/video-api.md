# Video API Reference (A-roll)

`$SKILL_DIR/models.json` is the source of truth for model ids, field names and prices. This page explains them. If the two disagree, the registry wins; run `"$SKILL_DIR/scripts/check-models.sh" --online` to re-check endpoints (free, public GETs).

Agents never call these APIs with raw curl. Use `"$SKILL_DIR/scripts/generate-clip.sh"`, which builds the payload from the registry, shows the estimate, enforces `--max-usd`, logs spend and validates the download.

## Models

| Tier | Model | Provider | Duration | Audio | Notes |
|---|---|---|---|---|---|
| standard (default) | `fal-ai/kling-video/v3/pro/image-to-video` | fal | 3-15s | native, `generate_audio` | Aspect follows the start image |
| premium | `kling/v4/image-to-video` | fal | 3-30s single take | always on (stereo dialogue) | `resolution` 720p / 1080p / 4k (default 1080p); availability probed before submit |
| override (opt-in, `--model omni-1.2`) | `google/gemini-omni-flash/v1.2/image-to-video` | fal | 3-15s | always on, no flag | Google Gemini Omni 1.2 Flash. `resolution` 360p / 720p / 1080p / 4k (default 720p), `aspect_ratio` 9:16 / 16:9; availability probed before submit |
| override | `bytedance/seedance-2.0/image-to-video` | fal | 4-15s | `generate_audio` | Strong lip-sync; `--model` only |
| override | `kwaivgi/kling-v3-omni-video` | Replicate | 3-15s | `generate_audio` | Only with `--provider replicate`; price unpublished, `--max-usd` is the cap |

Kling 4.0 premium: the fal model page, API page, llms.txt and queue OpenAPI schema list `kling/v4/image-to-video` as callable (checked 2026-12-07). A fal article from 2026-11-03 still said "API access coming soon", so the script does a free schema GET first and stops with exit 4 and a clear message if the endpoint is not live. It never silently swaps models.

Omni 1.2 (opt-in): "Omni 1.2" is Google's Gemini Omni 1.2 Flash (GA 2026-11-05, Gemini API id `gemini-omni-1.2-flash`; https://aistudio.google.com/docs/changelog), not a Kling Omni model. ScrollClaw calls it through fal so it shares the `FAL_KEY`, spend gate and ledger. Checked 2026-12-07 from free pages: https://fal.ai/models/google/gemini-omni-flash/v1.2/image-to-video/llms.txt and the queue OpenAPI schema. Price per output second: $0.0273 (360p), $0.0819 (720p), $0.1229 (1080p, upscaled), $0.2457 (4k, upscaled), audio included; input tokens are $1.50 per 1M and are not in the estimate (well under a cent per clip). fal defaults `aspect_ratio` to 16:9, so ScrollClaw always sends 9:16 unless you pass `--aspect-ratio 16:9`. Like Kling 4.0, each run does a free schema GET first and exits 4 if the endpoint is not listed. Not wired in: `end_image_url` (caps duration at 10s), and the separate text-to-video and reference-to-video endpoints.

## Field cheat-sheet

| Concept | Kling 3 (fal) | Kling 4.0 (fal) | Seedance 2.0 (fal) | Kling Omni (Replicate) | Omni 1.2 (fal) |
|---|---|---|---|---|---|
| Start image | `start_image_url` | `start_image_url` | `image_url` | `start_image` | `image_url` |
| Duration | `duration`, string `"3"`..`"15"` | `duration`, int 3-30 | `duration`, string `"4"`..`"15"` | `duration`, int 3-15 | `duration`, int 3-15 |
| Audio | `generate_audio` (upstream default **true**; we always send it) | always on, no flag | `generate_audio` | `generate_audio` | always on, no flag |
| Aspect | none for i2v (follows image) | none (follows image) | `aspect_ratio` (default `auto`) | `aspect_ratio` | `aspect_ratio` 9:16 / 16:9 (we send 9:16) |
| Resolution | fixed by tier (pro = 1080p) | `resolution` | `resolution` | `mode` pro/standard | `resolution` (default 720p) |

Local images are sent as data URIs to fal (10 MB max) and uploaded through Replicate's files API for Replicate. A local file path is never sent to a provider.

## How a run works

1. `generate-clip.sh --image frame.png --prompt "..." --duration 8 --dry-run` prints the payload and a JSON estimate. No network.
2. Without `--max-usd` the script prints the same estimate and exits 3. Show the user the estimate and ask.
3. With `--max-usd`, it checks the estimate and `SCROLLCLAW_BUDGET_USD` against the campaign's `spend-ledger.jsonl`, then submits to the queue (`https://queue.fal.run/<model>`), polls the returned `status_url`, and downloads from `response_url`.
4. Downloads go to a `.part` file, are checked (content type plus ffprobe) and only then renamed.
5. On timeout or Ctrl-C, the script sends the provider's cancel request and records `timeout_unknown` or `cancelled` in the ledger, because the job may still bill.

`--fallback-model <id>` is opt-in and only applies when the provider rejects the submit (for example, a 4xx on an unavailable model). It never fires after a job has started.

## Prompting

See `references/motion-prompting.md`. Short version for Kling:
- Describe motion and delivery, not the person's appearance; the start image carries identity.
- Put dialogue in quotes and keep it to what fits the duration (about 2.5 words per second).
- One camera instruction per clip.

## History

ScrollClaw 1.x used OpenAI Sora 2 for A-roll. Sora 2 was shut down on 2026-09-24; those ids are kept in `models.json` as `sunset` so old commands fail with a clear message instead of a 404.
