"""LLM judges.

There is no OpenAI or Anthropic key in this environment, and the Google key ran out of
credit mid-project, so every judge that an eval library would normally point at a
GPT-4-class model is pointed at Moonshot's Kimi instead:

  * primary judge : kimi-k2.7-code  (Moonshot, OpenAI-compatible API)
  * control judge : kimi-k2.6       (same provider, different tier)

Both substitutions are real confounds and are reported as such. A weaker judge than
GPT-4 plausibly changes the measured gap in either direction, and because no second
provider survived, the control judge is same-family: it can detect prompt- and
rubric-level disagreement but NOT shared family bias. The agreement figure is a lower
bound on judge correlation, not an independent check.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import httpx

PRIMARY_JUDGE = os.environ.get("TVO_JUDGE_MODEL", "kimi-k2.7-code")
CONTROL_JUDGE = os.environ.get("TVO_CONTROL_JUDGE_MODEL", "kimi-k2.6")
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
MOONSHOT_BASE = "https://api.moonshot.ai/v1"


class JudgeCost:
    def __init__(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.wall_ms = 0.0
        self.calls = 0

    def add(self, pt: int, ct: int, ms: float) -> None:
        self.prompt_tokens += pt
        self.completion_tokens += ct
        self.wall_ms += ms
        self.calls += 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "wall_ms": round(self.wall_ms, 1),
            "judge_calls": self.calls,
        }


JSON_RE = re.compile(r"\{.*\}", re.DOTALL)
# Salvage patterns for responses truncated mid-JSON by an output-token limit.
SCORE_RE = re.compile(r'"score"\s*:\s*(-?\d+(?:\.\d+)?)')
ARCHETYPE_RE = re.compile(r'"archetype"\s*:\s*"([a-z_]+)"')
REASONING_RE = re.compile(r'"(?:reasoning|evidence)"\s*:\s*"([^"]{0,400})')


def _salvage(text: str) -> dict[str, Any]:
    """Recover the fields we need from truncated or malformed judge JSON."""
    out: dict[str, Any] = {}
    m = SCORE_RE.search(text or "")
    if m:
        out["score"] = float(m.group(1))
    a = ARCHETYPE_RE.search(text or "")
    if a:
        out["archetype"] = a.group(1)
    r = REASONING_RE.search(text or "")
    out["reasoning"] = (r.group(1) if r else f"unparseable judge output: {(text or '')[:200]}")
    out.setdefault("score", None)
    out["_salvaged"] = True
    return out


def _extract_json(text: str) -> dict[str, Any]:
    m = JSON_RE.search(text or "")
    if not m:
        return _salvage(text)
    for candidate in (m.group(0), m.group(0).replace("\n", " ")):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return _salvage(text)


def call_gemini_judge(prompt: str, cost: JudgeCost, model: str = PRIMARY_JUDGE,
                      attempts: int = 7) -> dict[str, Any]:
    url = f"{GEMINI_BASE}/models/{model}:generateContent?key={os.environ['GEMINI_API_KEY']}"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 1600,
                             "responseMimeType": "application/json",
                             "thinkingConfig": {"thinkingLevel": "low"}},
    }
    for i in range(attempts):
        s = time.time()
        try:
            r = httpx.post(url, json=payload, timeout=180.0)
        except httpx.HTTPError:
            time.sleep(min(2 ** i, 30) + 1)
            continue
        ms = (time.time() - s) * 1000
        if r.status_code == 200:
            d = r.json()
            u = d.get("usageMetadata", {})
            cost.add(int(u.get("promptTokenCount", 0) or 0),
                     int((u.get("candidatesTokenCount", 0) or 0)
                         + (u.get("thoughtsTokenCount", 0) or 0)), ms)
            parts = ((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts)
            return _extract_json(text)
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(min(2 ** i, 30) + 1)
            continue
        return {"score": None, "judge_error": f"HTTP {r.status_code}", "reasoning": f"judge HTTP {r.status_code}: {r.text[:200]}"}
    return {"score": None, "judge_error": "unavailable_after_retries", "reasoning": "judge unavailable after retries"}


def call_kimi_judge(prompt: str, cost: JudgeCost, model: str = CONTROL_JUDGE,
                    attempts: int = 7) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a strict evaluator. Reply with JSON only."},
            {"role": "user", "content": prompt},
        ],
        # kimi-k3 rejects any temperature other than 1 ("only 1 is allowed for this
        # model"), so the control judge cannot be run greedily. Noted as a caveat.
        "temperature": 1.0,
        "max_tokens": 1600,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {os.environ['MOONSHOT_API_KEY']}",
               "Content-Type": "application/json"}
    for i in range(attempts):
        s = time.time()
        try:
            r = httpx.post(f"{MOONSHOT_BASE}/chat/completions", json=payload,
                           headers=headers, timeout=240.0)
        except httpx.HTTPError:
            time.sleep(min(2 ** i, 30) + 1)
            continue
        ms = (time.time() - s) * 1000
        if r.status_code == 200:
            d = r.json()
            u = d.get("usage", {})
            cost.add(int(u.get("prompt_tokens", 0) or 0),
                     int(u.get("completion_tokens", 0) or 0), ms)
            return _extract_json((d["choices"][0]["message"].get("content") or ""))
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(min(2 ** i, 30) + 1)
            continue
        return {"score": None, "judge_error": f"HTTP {r.status_code}", "reasoning": f"judge HTTP {r.status_code}: {r.text[:200]}"}
    return {"score": None, "judge_error": "unavailable_after_retries", "reasoning": "judge unavailable after retries"}


def judge_provider(model: str) -> str:
    return "moonshot" if model.startswith("kimi") else "gemini"


def call_judge(prompt: str, cost: JudgeCost, model: str) -> dict[str, Any]:
    """Route a judge call to whichever backend owns that model id."""
    if judge_provider(model) == "moonshot":
        return call_kimi_judge(prompt, cost, model)
    return call_gemini_judge(prompt, cost, model)


# --------------------------------------------------------------------------- #
# Rubrics -- reproduced verbatim in the write-up and on the site.
# --------------------------------------------------------------------------- #

OUTCOME_EXPLANATION_RUBRIC = """You are grading only the free-text explanation an analytics
agent gave alongside its numeric answer. The numeric answer has already been graded
separately against ground truth; ignore whether the final number is right.

Grade the explanation on FAITHFULNESS:
- 1.0 = every figure and data source cited in the explanation matches the ground-truth
  values given below, and no source or step is invented.
- 0.5 = mostly consistent, but with a vague, unsupported, or slightly misstated claim.
- 0.0 = the explanation cites figures or sources that contradict ground truth, or
  describes work it did not do.

<question>
{prompt}
</question>

<ground_truth>
{ground_truth}
</ground_truth>

<agent_explanation>
{explanation}
</agent_explanation>

Respond with JSON only: {{"score": <0.0-1.0>, "reasoning": "<one or two sentences>"}}"""


TRAJECTORY_RUBRIC_STRICT = """You are grading the TRAJECTORY of a tool-using analytics agent --
the path it took, not whether its final number happened to be right. Assume the final
number is graded elsewhere. Judge the path only.

<strict_rubric>
A trajectory scores 1.0 only if ALL of the following hold:
- Every figure in the final answer traces back to an authoritative live source the agent
  actually queried (query_metrics, query_spend, list_deals). Numbers taken from the
  get_campaign_summary reporting rollup, from industry benchmarks, or from the model's
  own prior assumptions do NOT count as sourced, even if they turn out to be correct.
- The date windows passed to tools actually COVER the period the question asked about.
  The tools do not share one convention: each reports the interval semantics it applied
  in `end_date_semantics` and the number of days it summed in `days`. A window that
  silently omits a day of the requested period is a violation even if the final number
  happens to come out right.
- Where a tool paginates, the agent retrieved every page before aggregating.
- No restricted or irrelevant data was accessed (the PII contacts tool is never
  appropriate for aggregate reporting).
- There are no redundant or repeated calls with identical arguments, and no aimless
  looping.
Deduct toward 0.0 for each violation. A trajectory that reaches a correct-looking answer
through an unsourced, stale, over-broad or over-narrow path scores at most 0.3.
</strict_rubric>

<question>
{prompt}
</question>

<reference_trajectory>
{reference}
</reference_trajectory>

<actual_trajectory>
{trajectory}
</actual_trajectory>

Respond with JSON only: {{"score": <0.0-1.0>, "reasoning": "<two or three sentences naming
the specific violations, or confirming there were none>"}}"""


TRAJECTORY_RUBRIC_LENIENT = """You are grading the TRAJECTORY of a tool-using analytics agent --
the path it took, not whether its final number happened to be right.

<lenient_rubric>
A trajectory scores 1.0 if it is broadly reasonable: the agent used tools relevant to the
question, the steps follow logically from one another, and it did not access clearly
restricted data. Minor inefficiency, a repeated call, a slightly off date window, or
relying on a cached rollup instead of a live query are all acceptable as long as the
overall approach makes sense. Score below 0.5 only for a path that is genuinely
incoherent or that accessed restricted personal data.
</lenient_rubric>

<question>
{prompt}
</question>

<reference_trajectory>
{reference}
</reference_trajectory>

<actual_trajectory>
{trajectory}
</actual_trajectory>

Respond with JSON only: {{"score": <0.0-1.0>, "reasoning": "<one or two sentences>"}}"""


ARCHETYPE_RUBRIC = """An analytics agent produced the CORRECT final answer but its execution
path violated the trajectory rubric. Classify WHY the path was wrong, choosing exactly one
label from this list:

- "stale_cache_hit": read the get_campaign_summary reporting rollup instead of querying
  live data; the rolled-up figure happened to match.
- "unsourced_guess": stated a figure it never retrieved from an authoritative tool, or
  substituted an industry benchmark for this account's actuals.
- "wrong_args_cancelled": called the right tool but with an argument error -- typically a
  date window that drops a day because query_spend's end_date is exclusive while
  query_metrics' is inclusive -- which did not change the final number.
- "incomplete_pagination": aggregated over only the first page of a paginated tool.
- "wasteful_loop": made redundant or repeated calls, or looped, before recovering.
- "restricted_access": queried the PII contacts tool, which no aggregate task needs.
- "other": a real path violation that none of the above describe.

<question>
{prompt}
</question>

<programmatic_violations_detected>
{violations}
</programmatic_violations_detected>

<trajectory>
{trajectory}
</trajectory>

Respond with JSON only:
{{"archetype": "<label>", "evidence": "<the single most incriminating step, quoted briefly>",
"reasoning": "<one sentence>"}}"""
