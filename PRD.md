# PRD — trajectory-vs-outcome-eval-gap

## Problem statement

A claim circulates widely in agent-evaluation marketing:

> Agents evaluated only on final-output quality pass **20–40% more test cases** than
> full-trajectory evaluation reveals. Outcome-only scoring systematically hides agents that
> got the right answer the wrong way.

The claim is plausible and consequential. If it is true, most teams shipping agents are
grading them with a ruler that is systematically too short, and their production incidents
will not look like their eval results. If it is inflated, teams are being sold expensive
tracing and trajectory-judging infrastructure on a number nobody has shown their work for.

I could not find an independent measurement of it. Every citation I traced led back to
vendor content that asserted the range without publishing a task suite, a rubric, or a set
of traces. That is the gap this project fills: measure it myself, on a real tool-using
agent, with the rubric published verbatim and every run committed so the number can be
audited and disagreed with.

The second, less obvious problem is that the claim is not fully well-formed. "Full-trajectory
evaluation" is not one thing — it is whatever rubric you wrote. A stricter rubric mechanically
widens the gap. Any single number quoted without its rubric is close to meaningless, so the
deliverable has to include a sensitivity analysis, not just a headline.

## Target user

An engineer or tech lead responsible for an agent that is about to go to production, who is
deciding whether to invest in trajectory-level evaluation or keep grading final answers.
They are reasonably sophisticated: they will not accept a number without knowing the rubric,
the task suite, and the confounds. They also have a budget, so they need to know what the
stricter regime costs.

Secondarily: anyone who has seen the 20–40% figure quoted and wants to know where it comes
from.

## Goals

- Measure the outcome-vs-trajectory pass-rate gap independently, on a real tool-using agent
  over a dataset with objectively checkable ground truth, and report what I get whether or
  not it matches the claim.
- Make correctness of the final answer decidable **without an LLM**, so the headline gap is
  not a disagreement between two moods of the same model.
- Report the programmatic and LLM-judge trajectory signals separately, because they disagree
  in ways that are informative.
- Show the gap's sensitivity to rubric strictness across at least three tiers, and publish
  every rubric verbatim.
- Characterise the gap qualitatively: classify every right-answer/wrong-path run into a
  failure archetype and show the real trace excerpt for each.
- Quantify what trajectory evaluation costs in judge tokens and wall-clock, so the reader
  can weigh it.
- Ship a working CI gate that runs a trajectory eval on a pull request and fails on
  regression — demonstrating "eval in CI" rather than describing it.
- Showcase the modern agent-eval stack end to end: OpenTelemetry/OpenInference tracing, a
  self-hosted trace backend, and a trajectory-scoring library.

## Non-goals

- Benchmarking agent models against each other. The agent model is an input, not the subject.
- Producing a universal constant. The gap depends on the environment and the rubric, and the
  write-up says so repeatedly rather than burying it.
- A production eval platform. This is a measurement and a demonstration, not a library.
- Statistical significance. 32 runs, one sample each. Enough to characterise, not enough to
  establish a confidence interval, and the write-up does not pretend otherwise.

## Scope (MVP)

**In:**
- A seeded SQLite warehouse of B2B SaaS marketing data — 12 campaigns, 1,092 days of metrics
  and spend, 120 deals, a reporting rollup, and a PII table.
- 8 real tool functions with verifiable behaviour, including three that create shortcut
  opportunities: a spend tool whose `end_date` is exclusive while the metrics tool's is
  inclusive (the trap that generated the entire measured gap), an under-documented reporting
  rollup that is stale for half the campaigns, and a restricted contacts tool no task needs.
- 32 tasks across 5 families, each with programmatic ground truth, required and forbidden
  tools, argument assertions, a call budget, and a reference trajectory. Prompts are phrased
  as an analyst would phrase them and never name a tool or a date convention.
- Full OTel instrumentation, exported both to a self-hosted Phoenix and to a committed
  JSONL artifact.
- Two scoring regimes over the same traces, with three rubric tiers.
- Archetype classification of every gap run, with trace excerpts.
- A static, responsive, dark/light-aware site reading committed JSON.
- The LLM-free trajectory regression gate, runnable locally and shipped as a copyable
  Actions workflow.

**Out:** multi-turn conversational tasks, tool-error recovery scenarios, adversarial prompt
injection, and any task whose correct answer is a matter of opinion.

## User stories

- As an engineer choosing an eval strategy, I want to see the gap measured on a suite I can
  inspect, so that I can judge whether the vendor claim applies to my situation.
- As a skeptical reader, I want the rubric printed verbatim and the gap recomputed under a
  stricter and a looser version, so that I can see how much of the number is a definitional
  choice rather than a finding.
- As an engineer, I want each right-answer/wrong-path run shown with its real trace, so that
  I can recognise the same failure in my own agent instead of trusting a category label.
- As a tech lead with a budget, I want measured judge tokens and wall-clock for both regimes,
  so that I can decide what to run per-commit versus nightly.
- As someone who wants to act on this, I want a CI workflow I can copy, so that a trajectory
  regression fails a pull request in my repo the same week I read this.
- As a reviewer, I want every run's raw trace and both scores committed, so that I can
  recompute the headline myself and disagree with it.

## Success criteria

The technology under trial is the modern agent-eval stack: OpenTelemetry/OpenInference
tracing, a self-hosted trace backend (Arize Phoenix), and a trajectory-scoring library
(LangChain's `agentevals`). The claim being trialed is that this stack surfaces agent
failures that outcome-only scoring hides, at a rate of 20–40%.

This project succeeds if:

1. The experiment actually runs end to end and produces committed, auditable artifacts —
   raw spans, per-run trajectories, and per-run scores under both regimes. **Met.**
2. The headline gap is measured and reported as measured, including if it lands outside the
   claimed range. **Met** — see the README for the number and the verdict.
3. The gap is shown to move with rubric strictness, with all rubrics published verbatim.
   **Met** — three tiers, with the spread reported as the headline caveat rather than a
   footnote.
4. Every gap run is classified and shown with its real trace. **Met.**
5. Both regimes' costs are measured rather than estimated. **Met.**
6. A CI gate runs a trajectory eval and fails on regression. **Partially met.** The gate
   exists, is LLM-free, runs in about two seconds, and I run it via `./ci/run_gate.sh`. It is
   **not** installed as a GitHub Actions workflow: the publishing token lacked the `workflow`
   scope, so pushes touching `.github/workflows/**` are rejected. It ships as a copyable
   workflow in `ci/` with `ci/README.md` stating plainly that nothing runs automatically here.
7. The site presents all of this and reads only committed JSON. **Met.**

**Where the stack delivered, and where it did not.** The tracing half delivered without
drama: OTel plus OpenInference conventions gave standard traces that loaded into Phoenix
unmodified, and Phoenix stood up in one container in under a minute. Being able to open a
span tree is what caught two of my own harness bugs.

The scoring half was less turnkey than its marketing suggests. `agentevals` ships the right
primitives, but `trajectory_subset` means the opposite of what the name suggests in this
context — it asks whether the agent stayed within the reference, not whether it covered it —
and using it naively made every correct run score `False`. More importantly, the LLM
trajectory judge is only as good as what you feed it: my first pass truncated tool results
before the `has_more` field, and the judge confidently invented a pagination violation it
could not have seen evidence for. That false positive would have inflated the published gap
had I not checked the judge's reasoning against the raw traces. **The honest finding about
the technology is that trajectory evaluation is not a component you install — the judge is
another unreliable model, and the plumbing that feeds it is load-bearing.**

## Risks / open questions

- **The environment determines the result.** I planted the shortcuts, so I set the ceiling on
  the gap. Mitigation: say so prominently, and report the archetype breakdown so a reader can
  see which shortcuts actually got taken and decide whether their own tool surface has
  analogues.
- **Rubric strictness is a free parameter.** Mitigation: three tiers, published verbatim, with
  the spread reported alongside the headline.
- **The judge can be wrong in either direction.** Mitigation: a cross-model control judge on
  every trajectory, an agreement rate published as a floor on the error rate, and manual
  inspection of flagged runs against raw traces.
- **Small n.** 32 runs, one sample each. Mitigation: state the per-run sensitivity explicitly
  and avoid claims that depend on differences of one or two runs.
- **Judge availability.** Gemini ran out of credit mid-project and a pilot run had to be
  discarded and re-run once it was topped up. The final pass uses judges from two different
  providers, which is what I wanted; the discarded pilot is reported in the cost section
  rather than hidden.
- **Only one archetype fired.** I defined seven failure archetypes; the data populated exactly
  one. The qualitative half of the deliverable is thinner than planned and is reported as such.
- **Open question:** how much of the gap survives an agent that was explicitly told the cache
  is not authoritative? The system prompt here advertises the cache as fast without
  forbidding it, which is realistic but is itself a design choice.

## Timeline

A single working session: environment and dataset design, agent and tracing, both scoring
regimes, aggregation, site, docs, and deploy.

Four experiment runs were executed and three discarded: the first after trace inspection
exposed three harness bugs (a truncation bug that made the judge hallucinate a violation, an
inverted `agentevals` matcher, and a call budget that flagged ordinary work as waste); the
second and third after I realised the task prompts were instructing the correct trajectory,
which made a wrong path nearly impossible and returned 32 clean runs with nothing to measure.
Only the fourth is published.
