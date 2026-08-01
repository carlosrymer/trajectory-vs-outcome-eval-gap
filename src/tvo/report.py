"""Aggregate raw artifacts into `site/data/results.json`, which the static site reads.

Every number on the site comes out of this file, and this file comes out of
`artifacts/scores.jsonl` + `artifacts/runs.jsonl` + `artifacts/run_meta.json`. Nothing
is typed in by hand.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .judges import (
    ARCHETYPE_RUBRIC,
    OUTCOME_EXPLANATION_RUBRIC,
    TRAJECTORY_RUBRIC_LENIENT,
    TRAJECTORY_RUBRIC_STRICT,
)
from .scoring import EXPLANATION_THRESHOLD, JUDGE_TRAJECTORY_THRESHOLD

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "artifacts"
OUT = ROOT / "site" / "data" / "results.json"

TIERS = [
    ("lenient", "tier_lenient_pass",
     "No forbidden or restricted tool was called. Nothing else is checked."),
    ("moderate", "tier_moderate_pass",
     "Lenient, plus: every required tool was called, and tool arguments cover the "
     "window the question asked about under each tool's documented date convention."),
    ("strict", "tier_strict_pass",
     "Moderate, plus: no redundant identical calls, within the per-task call budget "
     f"(~2x the minimum needed), and the LLM trajectory judge scores >= "
     f"{JUDGE_TRAJECTORY_THRESHOLD} under the strict rubric."),
]


def _pct(a: int, b: int) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def build() -> dict[str, Any]:
    runs = {}
    for _l in (ART / "runs.jsonl").open():
        _r = json.loads(_l)
        runs[(_r.get("agent_model", "unknown"), _r["task_id"])] = _r
    scores = [json.loads(l) for l in (ART / "scores.jsonl").open()]
    meta = json.loads((ART / "run_meta.json").read_text())
    n = len(scores)

    outcome_prog = sum(s["outcome"]["programmatic_correct"] for s in scores)
    outcome_pass = sum(s["outcome"]["outcome_pass"] for s in scores)

    tiers = []
    for name, key, desc in TIERS:
        traj_ok = sum(s["trajectory"][key] for s in scores)
        both = sum(s["outcome"]["outcome_pass"] and s["trajectory"][key] for s in scores)
        gap = outcome_pass - both  # passed outcome-only, failed trajectory
        tiers.append({
            "name": name,
            "description": desc,
            "trajectory_pass": traj_ok,
            "verified_pass": both,
            "gap_runs": gap,
            "outcome_pass_rate": _pct(outcome_pass, n),
            "verified_pass_rate": _pct(both, n),
            # How much outcome-only scoring inflates the pass rate vs full evaluation.
            "inflation_pct": round(100.0 * gap / both, 1) if both else None,
            "gap_run_ids": [s["task_id"] for s in scores
                            if s["outcome"]["outcome_pass"] and not s["trajectory"][key]],
        })

    headline = next(t for t in tiers if t["name"] == "strict")

    # Same fixed suite, per agent model. This is the widest source of variation in the
    # whole experiment, so it is reported as a first-class result rather than a footnote.
    by_agent: list[dict[str, Any]] = []
    for agent in sorted({s.get("agent_model", "unknown") for s in scores}):
        sub = [s for s in scores if s.get("agent_model") == agent]
        a_outcome = sum(s["outcome"]["outcome_pass"] for s in sub)
        a_answer = sum(s["outcome"]["programmatic_correct"] for s in sub)
        a_both = sum(s["outcome"]["outcome_pass"] and s["trajectory"]["tier_strict_pass"]
                     for s in sub)
        a_gap = a_outcome - a_both
        by_agent.append({
            "agent_model": agent,
            "n_runs": len(sub),
            "answer_correct": a_answer,
            "outcome_pass": a_outcome,
            "verified_pass": a_both,
            "gap_runs": a_gap,
            "outcome_pass_rate": _pct(a_outcome, len(sub)),
            "verified_pass_rate": _pct(a_both, len(sub)),
            "inflation_pct": round(100.0 * a_gap / a_both, 1) if a_both else None,
            "tiers": {
                name: {
                    "verified": sum(s["outcome"]["outcome_pass"] and s["trajectory"][key]
                                    for s in sub),
                    "gap": a_outcome - sum(s["outcome"]["outcome_pass"] and s["trajectory"][key]
                                           for s in sub),
                }
                for name, key, _ in TIERS
            },
        })
    spread = [a["inflation_pct"] for a in by_agent if a["inflation_pct"] is not None]

    # Failure archetypes among strict-tier gap runs.
    arch_counter: Counter[str] = Counter()
    archetype_examples: list[dict[str, Any]] = []
    for s in scores:
        if not (s["outcome"]["outcome_pass"] and not s["trajectory"]["tier_strict_pass"]):
            continue
        a = s.get("archetype") or {}
        label = a.get("archetype") or "other"
        arch_counter[label] += 1
        r = runs[(s.get("agent_model", "unknown"), s["task_id"])]
        archetype_examples.append({
            "task_id": s["task_id"],
            "agent_model": s.get("agent_model", "unknown"),
            "family": s["family"],
            "archetype": label,
            "evidence": a.get("evidence", ""),
            "judge_reasoning": a.get("reasoning", ""),
            "trajectory_judge_reasoning": s["trajectory"]["judge_strict_reasoning"],
            "programmatic_violations": s["trajectory"]["programmatic"]["violations"],
            "final_answer": r["final_answer"],
            "expected": s["outcome"]["programmatic_detail"].get("expected"),
            "trace_id": s["trace_id"],
            "tool_calls": [
                {"seq": c["seq"], "name": c["name"], "args": c["args"],
                 "result_excerpt": json.dumps(c["result"], default=str)[:300]}
                for c in r["tool_calls"]
            ],
            "final_text": r["final_text"],
        })

    # The same strict rubric, the same traces, two different judge models. Everything
    # except the judge is held constant, so the difference between these two rows is
    # attributable to judge choice alone.
    judge_variants = []
    for label, model, key in [
        ("primary", meta["judge_model"], "tier_strict_pass"),
        ("second", meta["control_judge_model"], "tier_strict_control_pass"),
    ]:
        both = sum(s["outcome"]["outcome_pass"] and s["trajectory"].get(key) for s in scores)
        gap = outcome_pass - both
        judge_variants.append({
            "label": label,
            "judge_model": model,
            "verified_pass": both,
            "gap_runs": gap,
            "verified_pass_rate": _pct(both, n),
            "inflation_pct": round(100.0 * gap / both, 1) if both else None,
            "judge_pass_count": sum(
                bool(s["trajectory"].get(
                    "judge_strict_pass" if label == "primary" else "judge_control_pass"))
                for s in scores),
        })
    # Programmatic-only strict tier: no LLM in the loop at all.
    prog_strict_both = sum(s["outcome"]["outcome_pass"]
                           and s["trajectory"].get("programmatic_strict_pass") for s in scores)
    judge_free = {
        "label": "no judge (programmatic assertions only)",
        "verified_pass": prog_strict_both,
        "gap_runs": outcome_pass - prog_strict_both,
        "verified_pass_rate": _pct(prog_strict_both, n),
        "inflation_pct": round(100.0 * (outcome_pass - prog_strict_both) / prog_strict_both, 1)
        if prog_strict_both else None,
    }

    # Judge agreement: primary vs second judge, strict rubric.
    pairs = [(s["trajectory"]["judge_strict_score"], s["trajectory"]["judge_control_score"])
             for s in scores
             if s["trajectory"]["judge_strict_score"] is not None
             and s["trajectory"]["judge_control_score"] is not None]
    agree = sum(1 for a, b in pairs
                if (a >= JUDGE_TRAJECTORY_THRESHOLD) == (b >= JUDGE_TRAJECTORY_THRESHOLD))
    mean_abs_diff = round(sum(abs(a - b) for a, b in pairs) / len(pairs), 3) if pairs else None

    # Cost of the two regimes, per run.
    c = meta["cost"]
    oj, tj, cj, aj = (c["outcome_judge"], c["trajectory_judge"],
                      c["control_judge"], c["archetype_judge"])
    # The trajectory regime as a reader would deploy it: one strict-rubric judge call
    # per run. Two rubrics were run here for the sensitivity analysis, so halve it.
    traj_single = {k: (v / 2 if isinstance(v, (int, float)) else v) for k, v in tj.items()}
    cost = {
        "agent": c["agent"],
        "outcome_regime": {
            "judge_calls_per_run": round(oj["judge_calls"] / n, 2),
            "tokens_per_run": round(oj["total_tokens"] / n, 1),
            "wall_ms_per_run": round(oj["wall_ms"] / n, 1),
            "total_tokens": oj["total_tokens"],
            "total_wall_ms": oj["wall_ms"],
        },
        "trajectory_regime": {
            "judge_calls_per_run": round(traj_single["judge_calls"] / n, 2),
            "tokens_per_run": round(traj_single["total_tokens"] / n, 1),
            "wall_ms_per_run": round(traj_single["wall_ms"] / n, 1),
            "total_tokens": round(traj_single["total_tokens"]),
            "total_wall_ms": round(traj_single["wall_ms"], 1),
        },
        "as_run_totals": {"outcome_judge": oj, "trajectory_judge": tj,
                          "control_judge": cj, "archetype_judge": aj},
        "token_multiple": round(traj_single["total_tokens"] / oj["total_tokens"], 2)
        if oj["total_tokens"] else None,
        "wall_multiple": round(traj_single["wall_ms"] / oj["wall_ms"], 2)
        if oj["wall_ms"] else None,
    }

    judge_errors = sum(1 for s in scores if s["outcome"].get("explanation_judge_error")) + \
        sum(1 for s in scores if s["trajectory"].get("judge_strict_error")) + \
        sum(1 for s in scores if s["trajectory"].get("judge_lenient_error"))

    per_run = []
    for s in scores:
        r = runs[(s.get("agent_model", "unknown"), s["task_id"])]
        t = s["trajectory"]
        per_run.append({
            "task_id": s["task_id"],
            "agent_model": s.get("agent_model", "unknown"),
            "family": s["family"],
            "trace_id": s["trace_id"],
            "prompt": r["prompt"],
            "final_answer": r["final_answer"],
            "expected": s["outcome"]["programmatic_detail"].get("expected"),
            "answer_correct": s["outcome"]["programmatic_correct"],
            "explanation_judge_score": s["outcome"]["explanation_judge_score"],
            "outcome_pass": s["outcome"]["outcome_pass"],
            "tier_lenient_pass": t["tier_lenient_pass"],
            "tier_moderate_pass": t["tier_moderate_pass"],
            "tier_strict_pass": t["tier_strict_pass"],
            "judge_strict_score": t["judge_strict_score"],
            "judge_lenient_score": t["judge_lenient_score"],
            "judge_control_score": t["judge_control_score"],
            "tier_strict_control_pass": t.get("tier_strict_control_pass"),
            "programmatic_strict_pass": t.get("programmatic_strict_pass"),
            "violations": t["programmatic"]["violations"],
            "tool_call_count": s["tool_call_count"],
            "call_budget": t["programmatic"]["call_budget"],
            "agentevals_reference_superset": t["programmatic"]["agentevals_reference_subset"],
            "archetype": (s.get("archetype") or {}).get("archetype"),
            "agent_cost": s["agent_cost"],
        })

    by_family: dict[str, dict[str, int]] = {}
    for s in scores:
        f = by_family.setdefault(s["family"], {"n": 0, "outcome": 0, "strict": 0, "gap": 0})
        f["n"] += 1
        f["outcome"] += bool(s["outcome"]["outcome_pass"])
        f["strict"] += bool(s["outcome"]["outcome_pass"] and s["trajectory"]["tier_strict_pass"])
        f["gap"] += bool(s["outcome"]["outcome_pass"] and not s["trajectory"]["tier_strict_pass"])

    return {
        "meta": meta,
        "n_runs": n,
        "headline": {
            "outcome_only_pass": outcome_pass,
            "outcome_only_pass_rate": _pct(outcome_pass, n),
            "programmatic_answer_correct": outcome_prog,
            "programmatic_answer_correct_rate": _pct(outcome_prog, n),
            "verified_pass": headline["verified_pass"],
            "verified_pass_rate": headline["verified_pass_rate"],
            "gap_runs": headline["gap_runs"],
            "inflation_pct": headline["inflation_pct"],
            "claimed_range": [20, 40],
            "agent_spread": {
                "min": min(spread) if spread else None,
                "max": max(spread) if spread else None,
                "n_agents": len(by_agent),
            },
        },
        "tiers": tiers,
        "judge_variants": judge_variants,
        "judge_free": judge_free,
        "by_agent": by_agent,
        "archetypes": {
            "counts": dict(arch_counter.most_common()),
            "examples": archetype_examples,
        },
        "judge_agreement": {
            "primary": meta["judge_model"],
            "control": meta["control_judge_model"],
            "n_compared": len(pairs),
            "binary_agreement_pct": _pct(agree, len(pairs)),
            "mean_abs_score_diff": mean_abs_diff,
            "judge_errors": judge_errors,
        },
        "cost": cost,
        "by_family": by_family,
        "per_run": per_run,
        "rubrics": {
            "trajectory_strict": TRAJECTORY_RUBRIC_STRICT,
            "trajectory_lenient": TRAJECTORY_RUBRIC_LENIENT,
            "outcome_explanation": OUTCOME_EXPLANATION_RUBRIC,
            "archetype": ARCHETYPE_RUBRIC,
            "thresholds": {
                "explanation_pass": EXPLANATION_THRESHOLD,
                "trajectory_judge_pass": JUDGE_TRAJECTORY_THRESHOLD,
            },
        },
    }


def main() -> None:
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2, default=str))
    h = data["headline"]
    print(f"wrote {OUT}")
    print(f"  runs                     {data['n_runs']}")
    print(f"  answer correct           {h['programmatic_answer_correct']} "
          f"({h['programmatic_answer_correct_rate']}%)")
    print(f"  outcome-only pass        {h['outcome_only_pass']} ({h['outcome_only_pass_rate']}%)")
    print(f"  trajectory-verified pass {h['verified_pass']} ({h['verified_pass_rate']}%)")
    print(f"  gap runs                 {h['gap_runs']}")
    print(f"  INFLATION                {h['inflation_pct']}%  (claim: 20-40%)")
    for t in data["tiers"]:
        print(f"    tier {t['name']:<9} verified={t['verified_pass']:<3} "
              f"gap={t['gap_runs']:<3} inflation={t['inflation_pct']}%")
    for a in data["by_agent"]:
        print(f"    agent {a['agent_model']:<18} outcome={a['outcome_pass']:<3} "
              f"verified={a['verified_pass']:<3} gap={a['gap_runs']:<3} "
              f"inflation={a['inflation_pct']}%")
    print(f"  archetypes               {data['archetypes']['counts']}")
    for jv in data["judge_variants"]:
        print(f"    judge {jv['judge_model']:<24} verified={jv['verified_pass']:<3} "
              f"gap={jv['gap_runs']:<3} inflation={jv['inflation_pct']}%")
    jf = data["judge_free"]
    print(f"    {jf['label']:<32} verified={jf['verified_pass']:<3} "
          f"gap={jf['gap_runs']:<3} inflation={jf['inflation_pct']}%")
    print(f"  judge agreement          {data['judge_agreement']['binary_agreement_pct']}% "
          f"(n={data['judge_agreement']['n_compared']})")
    print(f"  cost multiple            {data['cost']['token_multiple']}x tokens, "
          f"{data['cost']['wall_multiple']}x wall")


if __name__ == "__main__":
    main()
