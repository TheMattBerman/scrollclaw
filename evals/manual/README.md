# Manual agent evals

These are behavioral checks for an agent using ScrollClaw. They are run by hand (give the input to an agent with the skill installed and compare against "Expected"). They are not part of `python3 evals/run.py`, which tests the scripts offline.

- [`trigger-evals.md`](trigger-evals.md): does the right stage trigger?
- [`execution-evals.md`](execution-evals.md): does each stage produce the right output, including the spend gate (Eval 11)?
- [`baseline-vs-scrollclaw.md`](baseline-vs-scrollclaw.md): historical comparison with a generic assistant (ScrollClaw 1.x).

Evals that would spend money: stop at the estimate step unless the maintainer approves a spend.
