# CLAUDE.md

Guidance for Claude Code working in this repository. See also [AGENTS.md](AGENTS.md).

## What this repo is

ScrollClaw: an agent skill that produces AI-generated UGC videos. Markdown stage files (`SKILL.md`, `_system/DOCTRINE.md`, `<stage>/SKILL.md`) plus bash and stdlib-Python scripts. Model ids, fields and prices live in `models.json`.

## Commands

```bash
python3 evals/run.py                 # offline suite (fake providers, network blocked); run before committing
python3 evals/run.py -k SpendGate    # one area
bash scripts/check-models.sh         # registry checks ($0); --online checks endpoints ($0)
bash scripts/check-deps.sh           # local deps
python3 scripts/scrollclaw_gen.py estimate --format markdown   # regenerate the README cost table
./install.sh --dry-run --codex
```

## Rules

- Never call live providers (fal, Replicate, ElevenLabs, StealAds) in tests or while developing. Use the fake providers.
- Spend only with user approval: estimate first, ask, then `--max-usd`.
- Keep bash compatible with macOS bash 3.2 (the suite checks common bash 4 constructs).
- If you change prices in `models.json`, regenerate the README "What it costs" table; the suite checks it.
- Opt-in models (Seedance 2.0, Omni 1.2 = Gemini Omni 1.2 Flash via `--model omni-1.2`) use tier `override` and are never tier defaults. Any fal model whose API status is uncertain gets `availability_probe` plus `unavailable_message`. `aliases` must be unique and must not match a model id.
