# The CI gate

The practical takeaway of this repo: a trajectory eval small enough and deterministic
enough to actually gate a pull request.

## What is actually running here

Nothing automated. Be clear about that before copying anything.

The publishing token available when I shipped this repo was not granted GitHub's
`workflow` scope, so any push whose diff touches `.github/workflows/**` is rejected
outright. I could not install the workflow, so I did not pretend to. Instead:

| File | What it is |
|---|---|
| `ci/run_gate.sh` | The gate, runnable right now on your machine. This is what I actually execute. |
| `ci/trajectory-eval-gate.yml` | The same checks as a GitHub Actions workflow, ready to copy. Inert where it currently sits. |

The site is published from a `gh-pages` branch pushed by hand, not by an Actions
deploy job, for the same reason.

## Run it locally

```bash
./ci/run_gate.sh
```

Roughly two seconds, no API key, no network, no LLM. It:

1. rebuilds the seeded warehouse from its single seed,
2. runs `src/tvo/verify.py` to confirm the committed answer key still matches the
   rebuilt data (this catches dataset drift, the failure that silently invalidates an
   eval suite), and
3. re-evaluates the programmatic trajectory rubric over `artifacts/runs.jsonl` and
   diffs it against `artifacts/baseline.json`.

Exit codes: `0` pass, `1` regression, `2` harness error.

## Install it as a real workflow

```bash
mkdir -p .github/workflows
cp ci/trajectory-eval-gate.yml .github/workflows/
git add .github/workflows/trajectory-eval-gate.yml
git commit -m "Add trajectory eval gate"
git push
```

That is the whole installation. It needs a token with the `workflow` scope, which is
the only thing I was missing.

## Why the gate has no LLM in it

The gate enforces only the programmatic half of the trajectory rubric: required tool
called, forbidden tool avoided, argument windows actually covering the requested
period, no redundant identical calls, within the per-task call budget.

That is a deliberate split, and this project's own results argue for it. All 10
right-answer/wrong-path runs in the published experiment were caught by these free
assertions alone. Both LLM judges agreed with every one of those calls, but neither
changed the headline — the judge corroborated the gate rather than extending it. So
the expensive, non-deterministic signal is the one you can afford to run nightly, and
the free deterministic one is what belongs on the merge path.

The reverse arrangement — an LLM judge that can block a merge — tends to get disabled
the first time it flakes on an unrelated pull request.

## Updating the baseline

The baseline is a committed snapshot of how many runs pass each programmatic tier.
Regenerate it deliberately, never as a reflex to make a red build green:

```bash
uv run python -m src.tvo.ci_gate --write-baseline
```

If the gate goes red, the intended reading is that a trajectory regressed. Check
`artifacts/runs.jsonl` and the named runs in the gate output before touching this file.

## Re-running the experiment

The gate scores committed artifacts; it does not call any model. Regenerating those
artifacts is a separate, deliberate, paid step:

```bash
TVO_AGENT_MODEL=kimi-k2.7-code \
TVO_JUDGE_MODEL=gemini-3.1-pro-preview \
TVO_CONTROL_JUDGE_MODEL=kimi-k2.7-code \
uv run python -m src.tvo.run_experiment --workers 5

uv run python -m src.tvo.report
```
