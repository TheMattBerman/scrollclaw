#!/usr/bin/env python3
"""Generate a first frame (Nano Banana on Replicate) for image-to-video A-roll.

Thin wrapper around scrollclaw_gen.py image. Models come from models.json:
  --tier auto (default)      Nano Banana 3
  --tier premium             google/nano-banana-pro

Reads the creator profile's "## Prompt Invariants" section into the prompt.
Chain every later frame from frame 1 with --reference frames/frame1.png
(repeatable, sent as image_input).

SPEND GATE: without --max-usd this prints an estimate and exits 3. Replicate
does not publish Nano Banana prices, so --max-usd is the hard cap per image.

There is no automatic fallback. --fallback-model is only used when you also pass
--allow-fallback, and only if the first submit is rejected (nothing billed).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scrollclaw_gen as core  # noqa: E402


def creator_prompt(prompt: str, creator: str | None) -> str:
    if not creator:
        return prompt
    path = Path(creator)
    if not path.exists():
        print(f"warning: creator profile not found: {creator}", file=sys.stderr)
        return prompt
    text = path.read_text(encoding="utf-8")
    if "## Prompt Invariants" not in text:
        return prompt
    invariants = text.split("## Prompt Invariants", 1)[1].split("\n## ", 1)[0].strip()
    return f"{invariants}\n\nScene: {prompt}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prompt-file", required=True, help="Text file with the image prompt")
    ap.add_argument("--output-file", required=True, help="Where to save the generated image")
    ap.add_argument("--creator", help="Creator profile .md (adds its Prompt Invariants)")
    ap.add_argument("--reference", action="append", default=[],
                    help="Reference image (repeatable). Use frames/frame1.png to chain identity")
    ap.add_argument("--tier", choices=["auto", "standard", "premium"], default="auto")
    ap.add_argument("--model", help="Override model id (must be in models.json)")
    ap.add_argument("--fallback-model", help="Only used with --allow-fallback, and only after a rejected submit")
    ap.add_argument("--allow-fallback", action="store_true")
    ap.add_argument("--no-fallback", action="store_true", help="Accepted for compatibility (no fallback is the default)")
    ap.add_argument("--aspect-ratio", default="9:16")
    ap.add_argument("--resolution", default=None, help="1K, 2K (default), 4K or 8K (Nano Banana 3)")
    ap.add_argument("--output-format", default="png")
    ap.add_argument("--max-usd", type=float, default=None)
    ap.add_argument("--budget-usd", type=float, default=None)
    ap.add_argument("--campaign")
    ap.add_argument("--log-file", default=None)
    ap.add_argument("--label", default="frame1")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--poll-seconds", type=float, default=None)
    ap.add_argument("--timeout-seconds", type=float, default=300)
    args = ap.parse_args(argv)

    try:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    except OSError as exc:
        print(f"error: cannot read --prompt-file: {exc}", file=sys.stderr)
        return core.EXIT_USAGE
    prompt = creator_prompt(prompt, args.creator)

    out = ["image", "--prompt", prompt, "--output", args.output_file, "--tier", args.tier,
           "--aspect-ratio", args.aspect_ratio, "--output-format", args.output_format,
           "--label", args.label, "--timeout", str(args.timeout_seconds)]
    for ref in args.reference:
        out += ["--reference", ref]
    for flag, value in (("--model", args.model), ("--resolution", args.resolution),
                        ("--max-usd", args.max_usd), ("--budget-usd", args.budget_usd),
                        ("--campaign", args.campaign), ("--log-file", args.log_file),
                        ("--poll-interval", args.poll_seconds)):
        if value is not None:
            out += [flag, str(value)]
    if args.fallback_model:
        if args.allow_fallback and not args.no_fallback:
            out += ["--fallback-model", args.fallback_model]
        else:
            print("note: --fallback-model ignored without --allow-fallback", file=sys.stderr)
    if args.allow_fallback and not args.no_fallback:
        out.append("--allow-fallback")
    if args.dry_run:
        out.append("--dry-run")
    return core.main(out)


if __name__ == "__main__":
    sys.exit(main())
