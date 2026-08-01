# Architecture — trajectory-vs-outcome-eval-gap

## Overview

This repo measures one number: how much a pass rate is inflated when an agent is graded
only on its final answer instead of on the path it took to get there.

To measure that honestly I needed a setting where "the answer is correct" is decidable
without asking a model. So the agent works over a seeded SQLite warehouse of B2B SaaS
marketing data, and every task's ground truth is the same SQL the tools run, executed by
the grader. The LLM judges never decide whether the final number is right — they only
grade the free-text explanation and the trajectory, which are the parts that genuinely
require judgment.

Every run emits a real OpenTelemetry trace using OpenInference semantic conventions. The
trace is the input to the trajectory scorers, not a log written alongside them, so what
gets graded is exactly what got executed.

## System diagram

```mermaid
flowchart TB
    subgraph seed["Seeded environment"]
        DB[("SQLite warehouse<br/>12 campaigns · 1,092 daily rows<br/>deterministic from one seed")]
        T["8 real tool functions<br/>query_metrics · query_spend · list_deals<br/>get_campaign_summary · industry_benchmarks<br/>list_campaigns · get_contacts · calculator"]
        DB --> T
    end

    subgraph run["Agent execution — 32 tasks, 1 run each"]
        A["Tool-calling agent loop<br/>(kimi-k2.7-code)"]
        T --> A
        A -->|OTel spans| OT["TracerProvider"]
        OT --> PX["Arize Phoenix<br/>(self-hosted, OTLP/HTTP)"]
        OT --> JL["artifacts/otel_spans.jsonl<br/>(committed, auditable)"]
        A --> RUNS["artifacts/runs.jsonl<br/>trajectory + answer + tokens"]
    end

    subgraph score["Scored twice against the same trace"]
        RUNS --> O["OUTCOME-ONLY<br/>programmatic oracle on the value<br/>+ LLM faithfulness judge on the prose"]
        RUNS --> P["TRAJECTORY — programmatic<br/>forbidden · required · args<br/>redundancy · call budget<br/>+ agentevals superset matcher"]
        RUNS --> J["TRAJECTORY — LLM judge<br/>strict + lenient rubrics (Gemini)<br/>second judge, same rubric (Kimi)"]
        O --> S["artifacts/scores.jsonl"]
        P --> S
        J --> S
    end

    S --> R["report.py"]
    R --> RJ["site/data/results.json"]
    RJ --> SITE["Static site<br/>GitHub Pages"]
    RUNS --> CI["ci_gate.py<br/>LLM-free regression gate"]
    CI --> GH["./ci/run_gate.sh<br/>copyable workflow in ci/"]
```

## Components

| Component | Responsibility | Tech |
|---|---|---|
| `src/tvo/db.py` | Builds the seeded warehouse. Deterministic from one seed, so the answer key can never silently drift from the data. Deliberately plants the shortcut opportunities the experiment depends on. | SQLite, `random.Random(20260801)` |
| `src/tvo/tools.py` | The 8 tool functions the agent calls, plus their JSON schemas. Real queries, no mocks. Encodes the inclusive/exclusive date asymmetry (the trap that generates the whole gap) and the under-documented reporting rollup. | Python, SQLite |
| `src/tvo/tasks.py` | The 32-task suite across 5 families. Each task carries its ground truth, its required/forbidden tools, argument assertions, a call budget, and a reference trajectory. | Python |
| `src/tvo/tracing.py` | OTel `TracerProvider` with two exporters: OTLP/HTTP to a self-hosted Phoenix, and a JSONL file exporter that produces the committed artifact. | OpenTelemetry SDK, OpenInference conventions |
| `src/tvo/agent.py` | The tool-calling loop. Provider-agnostic: Gemini v1beta or any OpenAI-compatible endpoint, selected by model id. Emits one `agent.run` span per task with nested `llm.call` and `tool.*` spans. | httpx, OpenTelemetry |
| `src/tvo/judges.py` | Judge transport and every rubric string, verbatim. Routes a judge call to whichever backend owns the model id. | httpx |
| `src/tvo/scoring.py` | Both regimes. Outcome: programmatic oracle + faithfulness judge. Trajectory: five programmatic assertions + `agentevals` superset matcher + strict/lenient LLM judges, combined into three rubric tiers. | `agentevals`, Python |
| `src/tvo/run_experiment.py` | Orchestrates the run, resumable so a rate-limit outage cannot destroy completed work. Writes all three artifacts. | `concurrent.futures` |
| `src/tvo/report.py` | Aggregates the artifacts into `site/data/results.json`. Every published number originates here. | Python |
| `src/tvo/verify.py` | Structural checks on the suite plus answer-key drift detection. Runs in CI before the gate. | Python |
| `src/tvo/ci_gate.py` | The LLM-free regression gate: re-evaluates the programmatic trajectory rubric against a committed baseline and fails on regression. | Python |
| `site/` | Static single-page site. Hand-rolled SVG charts, no libraries, reads `data/results.json` at runtime. | HTML/CSS/JS |
| `ci/` | The gate as a runnable script (`run_gate.sh`) plus a copyable Actions workflow that is **not** installed here. | Bash, YAML |

## Data flow

1. `db.build()` writes `data/warehouse.db` from a fixed seed. Same seed, same bytes.
2. `tasks.build_tasks()` recomputes every task's expected answer by querying that database
   directly. The oracle is therefore derived from the data rather than stored beside it;
   `verify.py` additionally diffs it against a committed answer key so drift is loud.
3. For each task, `agent.run_task()` executes a tool-calling loop. Each model turn opens an
   `llm.call` span carrying token counts; each tool invocation opens a `tool.<name>` span
   carrying arguments and results. Spans go to Phoenix over OTLP and to
   `artifacts/otel_spans.jsonl` synchronously. The run also returns a normalised
   OpenAI-style message list — the same execution, in the shape the scorers want.
4. `scoring.score_outcome()` parses the agent's `FINAL:` line and compares it to ground
   truth with tolerance. No model is consulted for that call. A separate judge grades only
   the free-text explanation for faithfulness.
5. `scoring.score_trajectory()` runs five programmatic assertions over the recorded tool
   calls, runs `agentevals`' superset matcher against the reference trajectory, and asks
   the LLM judge to score the path under a strict and a lenient rubric. Those combine into
   three rubric tiers of increasing strictness.
6. Runs that pass outcome-only but fail the strict trajectory tier are sent to an archetype
   classifier, which labels *why* the path was wrong.
7. `report.py` aggregates everything into `site/data/results.json`; the site renders it.

## Deployment

The site is static: HTML, CSS, one JS file, and a JSON document. No server, no build step,
no external request at runtime.

**Nothing in this repo runs automatically, and that is a constraint rather than a choice.**
The token available to publish this repo was not granted GitHub's `workflow` scope, so any
push touching `.github/workflows/**` is rejected outright, and the REST API path for
configuring Pages was blocked by the network proxy in front of it. So:

- **Pages** is served from a `gh-pages` branch containing the built site at its root, pushed
  by hand. GitHub auto-enables Pages for a repo published that way. Source and run artifacts
  stay on `main`.
- **The CI gate** lives at `ci/trajectory-eval-gate.yml` — a complete, copyable Actions
  workflow that is inert where it sits — alongside `ci/run_gate.sh`, which runs the identical
  checks locally in about two seconds with no API key. `ci/README.md` documents both, and is
  explicit that the workflow is not active. Installing it for real is a file copy into
  `.github/workflows/` with a properly scoped token.

Re-running the experiment is manual and deliberate regardless: it costs tokens and overwrites
`artifacts/`, so it is not something you would want on a push trigger.

## Tech choices & rationale

**OpenTelemetry + OpenInference rather than a bespoke log.** The trajectory scorers need
structured evidence of what the agent did. Writing my own log format would have been less
work, but it would also have made the result unreproducible in anyone else's stack. Emitting
standard OTel spans with OpenInference attributes means the same traces load into Phoenix,
Langfuse, or any OTLP-speaking backend unchanged.

**Arize Phoenix rather than Langfuse.** Phoenix is a single container with OTLP on port 6006
and no external database, so it stood up in about thirty seconds. Its value here was during
development, not in the published result: being able to open a trace and see the actual span
tree is how I found that my agent was silently dropping the last day of spend. The committed
JSONL is what the published numbers derive from, so nothing in this repo depends on Phoenix
being alive.

**`agentevals` for the reference-trajectory match.** LangChain's `agentevals` ships exactly
the matcher this needed. The catch is that `trajectory_subset` asks whether the agent's
trajectory is a subset of the reference — the opposite of what "did the agent do everything
it was supposed to?" means. The correct call is
`create_trajectory_match_evaluator(trajectory_match_mode="superset")` with the agent as
`outputs`. I had it backwards first, and every clean run scored `False` until I checked the
matcher against hand-built cases.

**No GPT-4-class judge, so judge choice became an experiment.** This environment had no
OpenAI or Anthropic key, and most eval libraries default their judges to one. Rather than
ship a single Kimi number with a caveat attached, every trajectory is scored twice under the
identical rubric — once by `gemini-3.1-pro-preview` and once by `kimi-k2.7-code`, two
different providers — and a third time with no judge at all. Reporting how much the gap moves
between those three is strictly more honest than asserting it does not.

**Programmatic ground truth for the answer, LLM judgment only where judgment is needed.**
The headline gap would be uninterpretable if an LLM decided both halves of it. Making "the
answer is right" a SQL comparison means the gap measures a disagreement between a
deterministic oracle and a rubric, not between two moods of the same model.

**Hand-rolled SVG on the site.** The charts are simple — a waterfall, three bar charts. A
charting library would have added a build step and a runtime dependency for less control
over the accessibility details (direct labels, legend, table fallback, validated
light/dark palettes).

## Known limitations / tradeoffs

- **One run per task, no repeats.** 32 runs, single sample each, no error bars. Differences
  of one or two runs between rubric tiers are inside the noise and should not be read as
  signal.
- **The gap magnitude is a property of this environment, and I set it.** 26 of 32 tasks call
  `query_spend` and are exposed to the interval asymmetry; 11 of those involve a campaign whose
  final day had zero spend, so a wrong window still returns the right number. Those 11 are the
  entire supply of possible lucky successes, and I chose that ratio when I decided 5 of 12
  campaigns would have an empty final day. A tool surface with consistent date conventions
  would show a gap of zero. What generalises is the mechanism, not the magnitude.
- **"Valid path" is a definitional choice.** The strict rubric's call budget (~2× the minimum
  necessary calls) and its redundancy rule are mine. An earlier budget flagged ordinary work
  as waste and inflated the gap; I loosened it after inspecting the traces. That is a
  judgment call, disclosed, and the three-tier sensitivity analysis exists precisely so the
  reader can see how much it matters.
- **The trajectory judge is an LLM and is sometimes wrong.** In an early pass it invented a
  pagination violation because my trace formatter truncated tool results before the
  `has_more` field. Fixing the formatter removed the false positive. The judge that survives
  in the published numbers is better fed, not infallible — the cross-model agreement rate on
  the site is the honest floor on its error rate.
- **Only one failure archetype occurred.** I defined seven; the data populated one. All 10 gap
  runs were the same date-window error. The qualitative half of this project is therefore
  thinner than intended, and the empty categories are reported as empty.
- **One agent, one run per task.** 32 runs, single sample each, no error bars. A single
  reclassified run moves the headline by about 10 percentage points, so the difference between
  the moderate and strict tiers here (zero) is the only cross-tier claim worth making.
- **The second judge cannot run greedily.** Moonshot rejects any temperature but 1 on these
  models, so its scores carry sampling noise the Gemini judge's temperature-0 scores do not.
  10 of its 32 calls also failed to return a parseable score; those count as passes.
- **The judge never mattered on this suite.** Both judges agreed with the programmatic
  assertions on every run, so the LLM half of the trajectory regime is unvalidated against a
  case where it would have had to disagree. A suite with subtler path violations would test it
  properly; this one did not.
- **The CI gate only enforces the programmatic half.** That is deliberate — a
  non-deterministic grader that can block a merge gets disabled within a week — but it means
  the gate cannot catch the failures only the LLM judge sees, such as a wasteful loop with
  non-identical arguments.
