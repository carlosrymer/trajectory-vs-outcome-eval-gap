# trajectory-vs-outcome-eval-gap

**Try it live: [https://carlosrymer.github.io/trajectory-vs-outcome-eval-gap/](https://carlosrymer.github.io/trajectory-vs-outcome-eval-gap/)**

A widely repeated claim says agents graded only on final-output quality pass 20–40% more test
cases than full-trajectory evaluation reveals. I built a tool-using analytics agent, traced
every run with OpenTelemetry, scored all 32 runs twice, and measured it myself. I got
**+100%** — and then spent most of the effort showing why that number is less interesting
than the two things it depends on.

## The result

| | |
|---|---|
| Runs | 32 tasks, 1 run each, agent `kimi-k2.7-code` |
| Correct final answer (programmatic oracle, no LLM) | **20 / 32** (62.5%) |
| Pass **outcome-only** scoring | **20 / 32** (62.5%) |
| Pass **full-trajectory** scoring | **10 / 32** (31.2%) |
| Right answer, rejected path | **10 runs** |
| **Pass-rate inflation** | **+100.0%** (claimed range: 20–40%) |

Outcome-only scoring passed exactly twice as many runs as full-trajectory evaluation. That is
2.5× the top of the claimed range — but read the next two sections before quoting it.

### The number is mostly a rubric choice

Same 32 traces, three definitions of "valid path":

| Rubric | What it requires | Verified | Gap runs | Inflation |
|---|---|---|---|---|
| lenient | No forbidden or restricted tool was called | 20/32 | 0 | **+0.0%** |
| moderate | Lenient + required tools called + argument windows actually cover the requested period | 10/32 | 10 | **+100.0%** |
| strict | Moderate + no redundant calls + within call budget + LLM judge ≥ 0.7 | 10/32 | 10 | **+100.0%** |

The gap moves from 0% to 100% without touching a single trace. Anyone quoting a
trajectory-gap number without publishing their rubric is quoting noise. Mine is reproduced
verbatim on the site and in `src/tvo/judges.py`.

### Changing the judge does not move it at all

The obvious objection to any trajectory number is that an LLM decided it. So I made the judge
a variable instead of a caveat — the identical traces and rubric, graded three ways:

| Trajectory grader | Verified | Gap runs | Inflation |
|---|---|---|---|
| `gemini-3.1-pro-preview` (Google) | 10/32 | 10 | +100.0% |
| `kimi-k2.7-code` (Moonshot) | 10/32 | 10 | +100.0% |
| **No judge — programmatic assertions only** | 10/32 | 10 | +100.0% |

The two judges agreed on the pass/fail call for **100%** of the 22 runs where both returned a
parseable score (mean absolute score difference 0.084). On gap runs the primary scored 0.2 and
the second 0.25–0.3, against a 0.7 threshold; on clean runs both scored 1.0.

**The most useful finding in this repo is that last row.** Every one of the 10 gap runs was
caught by free, deterministic assertions. The LLM judges corroborated that verdict and cost
1.88× the judge tokens of outcome-only scoring to do it. On this suite the judge is
confirmation, not detection — which is a direct argument for putting the cheap deterministic
checks on the merge path and leaving the judge to a nightly job. That is exactly how the
shipped gate is built.

### What the gap runs actually did

All 10 were the same failure, and I defined seven archetypes hoping for more variety:

> **Right tool, wrong arguments, error cancelled out.** `query_spend` treats `end_date` as
> exclusive; `query_metrics` treats it as inclusive. The agent passed `2026-06-30` to both,
> silently dropping the final day of spend. For the 5 campaigns whose final day happened to
> have zero spend, the answer came out *exactly right anyway*.

Outcome-only scoring cannot tell those runs apart from correct work. Full-trajectory scoring
flags them instantly. Every other archetype I defined — stale rollup reads, unsourced guesses,
incomplete pagination, wasteful loops, restricted PII access — never fired. This agent simply
never did those things, and the taxonomy the data did not populate is reported as empty rather
than dressed up.

### The caveat that matters most is mine, not the agent's

26 of 32 tasks must call `query_spend` and are exposed to the interval asymmetry. Of those, 11
involve a campaign whose final day had zero spend, so a wrong window still yields the right
number. **Those 11 are the entire available supply of lucky successes.** I decided that 5 of
12 campaigns would have an empty final day, so I largely decided the headline.

A tool surface with consistent date conventions would show a gap of zero. What transfers is
not the magnitude but the mechanism: *when a wrong path can still produce a right number,
outcome-only scoring cannot see the difference, and the size of that blind spot is a property
of your tools, not of evaluation in general.*

## What this showcases

**Technology:** the modern agent-eval / observability stack — OpenTelemetry tracing with
OpenInference semantic conventions, a self-hosted [Arize Phoenix](https://phoenix.arize.com/)
trace backend, and LangChain's [`agentevals`](https://github.com/langchain-ai/agentevals)
trajectory scorers, wired into a CI-gateable eval.

Every run emits a real OTel trace: one `agent.run` span per task, nested `llm.call` spans with
token counts, and a `tool.<name>` span per invocation. Those spans go to Phoenix over OTLP and
to `artifacts/otel_spans.jsonl`, which is committed. The trajectory scorers read the same
execution the trace records, so what gets graded is what actually ran.

**What surprised me while building with it:**

The tracing half delivered without drama — Phoenix stood up in one container in under a
minute, and standard OpenInference attributes meant nothing was bespoke. Opening a span tree
is how I found two of my own harness bugs.

The scoring half was less turnkey than its marketing. Three things bit me:

1. **`agentevals`' `trajectory_subset` means the opposite of what you want here.** It asks
   whether the agent stayed *within* the reference trajectory, not whether it *covered* it. Used
   naively, every correct run scored `False`. The right call is
   `create_trajectory_match_evaluator(trajectory_match_mode="superset")`.
2. **The LLM judge is only as good as what you feed it.** My first pass truncated tool results
   at 400 characters — which cut off `has_more`, because it sits after a long `deals` array. The
   judge then confidently invented a pagination violation it could not have seen evidence for.
   That single formatting bug would have inflated the published gap. Tool results are now
   rendered scalars-first so control fields survive truncation.
3. **A judge that fails must not fail the run.** Judge errors are counted as passes throughout,
   so an outage can only shrink the measured gap, never manufacture one.

**The honest verdict on the technology:** trajectory evaluation is not a component you
install. The judge is another unreliable model and the plumbing that feeds it is load-bearing.
The part that actually earned its place on this project was the boring half — deterministic
assertions over a structured trace, which found 100% of the gap for free.

## The use case

A B2B SaaS marketing-analytics agent over a seeded warehouse: 12 campaigns, 1,092 days of
metrics and spend, 120 deals, a reporting rollup, and a restricted contacts table. Tasks ask
the things an analyst actually asks — CAC, cost per qualified lead, click-to-signup conversion,
closed-won ARR per dollar of spend.

This is a fair test rather than a flattering one for a specific reason: **every task's ground
truth is decidable without an LLM.** The expected answer is the same SQL the tools run,
executed by the grader. So the headline gap is a disagreement between a deterministic oracle
and a rubric — not between two moods of the same model. The judges only grade the free-text
explanation and the path, which are the parts that genuinely need judgment.

Task prompts deliberately do **not** name tools or explain date conventions. An earlier version
prefixed every prompt with "using current live warehouse data", which instructed the correct
path and made a wrong one nearly impossible — all 32 runs came back clean. Handing an agent the
answer key to its own trajectory is not a test, and that dead end is documented in
`src/tvo/tasks.py` rather than quietly deleted.

## Docs

- [Architecture](ARCHITECTURE.md) — system design, components, data flow, deployment
- [PRD](PRD.md) — problem statement, scope, success criteria
- [CI gate](ci/README.md) — what runs, what doesn't, and how to install it for real

## Running locally

```bash
# 1. Install (Python 3.11+, uv)
uv sync

# 2. Rebuild the seeded warehouse and check the answer key
uv run python -m src.tvo.db
uv run python -m src.tvo.verify

# 3. Run the trajectory regression gate — no API key, no LLM, ~2 seconds
./ci/run_gate.sh

# 4. View the site (reads committed JSON over HTTP)
python3 -m http.server 8000 --directory site
# -> http://localhost:8000

# 5. Optional: re-run the experiment. Costs money and overwrites artifacts/.
#    Requires GEMINI_API_KEY and MOONSHOT_API_KEY.
docker run -d -p 6006:6006 arizephoenix/phoenix:latest   # optional trace UI
TVO_AGENT_MODEL=kimi-k2.7-code \
TVO_JUDGE_MODEL=gemini-3.1-pro-preview \
TVO_CONTROL_JUDGE_MODEL=kimi-k2.7-code \
uv run python -m src.tvo.run_experiment --workers 5
uv run python -m src.tvo.report
```

## Committed artifacts

Everything published is re-derivable from these:

| File | Contents |
|---|---|
| `artifacts/otel_spans.jsonl` | 220 raw OpenTelemetry spans, OpenInference conventions |
| `artifacts/runs.jsonl` | 32 runs: full trajectory, tool calls and results, answer, token counts |
| `artifacts/scores.jsonl` | Per run: both regimes, every sub-signal, both judges, archetype |
| `artifacts/answer_key.json` | Ground truth, drift-checked against the rebuilt warehouse |
| `artifacts/baseline.json` | The CI gate's regression baseline |
| `site/data/results.json` | Everything the site renders, generated by `src/tvo/report.py` |

No number on the site is typed in by hand.

## Stack

Python 3.11 · `uv` · SQLite · OpenTelemetry SDK + OpenInference semantic conventions ·
Arize Phoenix (self-hosted, Docker) · LangChain `agentevals` · `httpx` ·
agent `kimi-k2.7-code` (Moonshot) · judges `gemini-3.1-pro-preview` (Google) and
`kimi-k2.7-code` (Moonshot) · static site in hand-rolled HTML/CSS/SVG, no libraries.

## What it cost

Measured, not estimated:

- **Agent:** 111,796 tokens over 97 model calls for all 32 runs.
- **Judging:** 106 Gemini calls (81,991 prompt + 34,859 completion tokens) for the outcome,
  strict, lenient and archetype passes; 32 Moonshot calls for the second judge.
- **Regime comparison:** full-trajectory judging cost **1.88× the judge tokens** and **1.13×
  the judge wall-clock** of outcome-only judging, per run.
- **Dollars:** Moonshot is metered against a shared balance, so I can only report deltas I
  measured around my own runs — **$0.56** for the final 32-run experiment and roughly **$0.54**
  for a discarded 18-run pilot. Gemini exposes no balance endpoint, so its spend is reported in
  tokens above rather than dollars I cannot verify.

## Deployed via

GitHub Pages, served from the `gh-pages` branch. The publishing token was not granted GitHub's
`workflow` scope, so no Actions workflow could be installed and the branch is pushed by hand;
`ci/` ships the gate as a runnable script plus a workflow file you can copy. See
[ci/README.md](ci/README.md) — nothing in this repo runs automatically, and the docs say so
rather than describing CI that isn't there.

---
Part of an ongoing series of small, real-world builds trialing frontier AI models, frameworks,
and tools as they ship.
