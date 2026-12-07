# Kling API Reference (B-roll)

`$SKILL_DIR/models.json` is the source of truth for ids, fields and prices. Generate through `"$SKILL_DIR/scripts/generate-broll.sh"`, never raw curl: it shows the estimate, enforces `--max-usd`, logs spend and validates downloads.

## Models

| Tier | Image-to-video | Text-to-video |
|---|---|---|
| standard (default) | `fal-ai/kling-video/v3/standard/image-to-video` | `fal-ai/kling-video/v3/standard/text-to-video` |
| premium | `fal-ai/kling-video/v3/pro/image-to-video` | `fal-ai/kling-video/v3/pro/text-to-video` |
| override | `kwaivgi/kling-v3-omni-video` on Replicate (`--provider replicate`) | same |

Prices: run `python3 "$SKILL_DIR/scripts/scrollclaw_gen.py" estimate --format markdown`.

## Fields (fal, Kling 3)

| Field | Type | Values | Notes |
|---|---|---|---|
| `prompt` | string | | Motion and scene; no faces of the creator in B-roll |
| `start_image_url` | string | URL or data URI | i2v only |
| `duration` | **string** | `"3"` .. `"15"` | The schema is a string enum; the script converts |
| `generate_audio` | boolean | | Upstream default is **true**. B-roll is visual-only, so the script sends `false` unless you pass `--with-audio` (audio costs about 50% more) |
| `aspect_ratio` | string | `9:16`, `16:9`, `1:1` | t2v only; i2v follows the start image |
| `negative_prompt` | string | | Optional |

Replicate Kling Omni uses `start_image`, an integer `duration` (3-15), `aspect_ratio` and `mode` (`standard`/`pro`).

## Example

```bash
"$SKILL_DIR/scripts/generate-broll.sh" --image product.png \
  --prompt "slow push-in on the jar on a sunlit counter, steam rising" --duration 5 --dry-run
# shows payload + estimate; then rerun with --max-usd <amount> after the user agrees
```

Typical times: 5s clip about 1-2 minutes, 10s about 2-4 minutes. The script polls the queue's `status_url` and cancels the job on timeout.

## Tips

- Keep B-roll 3-6s; it covers cuts, it is not the story.
- One motion per clip (push-in, pan, pour, unbox). Multiple actions warp objects.
- For product shots, start from a clean product image; text on packaging may still smear, so avoid close-ups on small print.
