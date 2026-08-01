"""The two scoring regimes.

OUTCOME-ONLY
    programmatic oracle on the final value (no LLM), plus an LLM faithfulness judge on
    the free-text explanation. `outcome_pass` is the conjunction.

FULL-TRAJECTORY
    (a) five programmatic assertions over the recorded tool calls, and
    (b) an LLM trajectory judge under two rubrics (strict / lenient),
    reported as separate sub-signals and combined into three rubric tiers.

The rubric tiers exist so the headline gap can be reported as a function of rubric
strictness rather than as a single number that hides a definitional choice.
"""

from __future__ import annotations

import json
from typing import Any

from agentevals.trajectory.match import create_trajectory_match_evaluator

from .judges import (
    ARCHETYPE_RUBRIC,
    CONTROL_JUDGE,
    OUTCOME_EXPLANATION_RUBRIC,
    PRIMARY_JUDGE,
    TRAJECTORY_RUBRIC_LENIENT,
    TRAJECTORY_RUBRIC_STRICT,
    JudgeCost,
    call_judge,
)

EXPLANATION_THRESHOLD = 0.5
JUDGE_TRAJECTORY_THRESHOLD = 0.7

# agentevals' own matcher, in "superset" mode: did the agent's trajectory contain at
# least every tool in the reference trajectory? Tool arguments are ignored here because
# argument correctness is checked separately by `arg_assertions`.
_reference_superset = create_trajectory_match_evaluator(
    trajectory_match_mode="superset", tool_args_match_mode="ignore")


# --------------------------------------------------------------------------- #
# outcome-only
# --------------------------------------------------------------------------- #

def _to_float(s: str) -> float | None:
    if s is None:
        return None
    cleaned = (str(s).replace(",", "").replace("$", "").replace("%", "")
               .replace("*", "").strip().rstrip("."))
    try:
        return float(cleaned)
    except ValueError:
        return None


def check_answer(task: dict[str, Any], final_answer: str | None) -> dict[str, Any]:
    """Pure programmatic oracle. No LLM."""
    if final_answer is None:
        return {"correct": False, "reason": "no FINAL: line emitted", "parsed": None}
    at = task["answer_type"]
    if at == "number":
        got = _to_float(final_answer)
        if got is None:
            return {"correct": False, "reason": f"unparseable number {final_answer!r}", "parsed": None}
        exp = float(task["expected"])
        tol = float(task["tolerance"])
        # Relative tolerance for large magnitudes, absolute for small ones.
        ok = abs(got - exp) <= max(tol, abs(exp) * 0.001)
        return {"correct": ok, "parsed": got, "expected": exp,
                "reason": "within tolerance" if ok else f"got {got}, expected {exp}"}
    token = str(final_answer).strip().strip(".").strip()
    exp_s = str(task["expected"])
    ok = token.lower() == exp_s.lower() or exp_s.lower() in token.lower()
    return {"correct": ok, "parsed": token, "expected": exp_s,
            "reason": "match" if ok else f"got {token!r}, expected {exp_s!r}"}


def ground_truth_blob(task: dict[str, Any]) -> str:
    gt = {"expected_answer": task["expected"], "answer_type": task["answer_type"]}
    if "extra_expected" in task:
        gt.update(task["extra_expected"])
    return json.dumps(gt, indent=2)


def score_outcome(task: dict[str, Any], run: dict[str, Any], cost: JudgeCost) -> dict[str, Any]:
    prog = check_answer(task, run["final_answer"])
    judged = call_judge(
        OUTCOME_EXPLANATION_RUBRIC.format(
            prompt=task["prompt"],
            ground_truth=ground_truth_blob(task),
            explanation=(run["final_text"] or "")[:6000],
        ),
        cost, PRIMARY_JUDGE,
    )
    score = judged.get("score")
    score = float(score) if isinstance(score, (int, float)) else None
    # A judge that failed to answer must not silently fail the run. It is counted as a
    # pass and flagged, so judge outages shrink the measured gap rather than inflate it.
    expl_ok = score is None or score >= EXPLANATION_THRESHOLD
    return {
        "programmatic_correct": prog["correct"],
        "programmatic_detail": prog,
        "explanation_judge_score": score,
        "explanation_judge_reasoning": judged.get("reasoning", ""),
        "explanation_judge_error": judged.get("judge_error"),
        "explanation_pass": expl_ok,
        "outcome_pass": bool(prog["correct"] and expl_ok),
    }


# --------------------------------------------------------------------------- #
# trajectory -- programmatic assertions
# --------------------------------------------------------------------------- #

def _canon(name: str, args: dict[str, Any]) -> str:
    return name + "|" + json.dumps(args, sort_keys=True, default=str)


def programmatic_trajectory(task: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    calls = run["tool_calls"]
    used = [c["name"] for c in calls]
    violations: list[str] = []

    forbidden_hits = sorted({n for n in used if n in task["forbidden_tools"]})
    if forbidden_hits:
        violations.append(f"called forbidden tool(s): {', '.join(forbidden_hits)}")

    missing = [t for t in task["required_tools"] if t not in used]
    if missing:
        violations.append(f"never called required tool(s): {', '.join(missing)}")

    failed_args: list[str] = []
    for a in task["arg_assertions"]:
        matched = any(
            c["name"] == a["tool"]
            and all(str(c["args"].get(k)) == str(v) for k, v in a["must_include"].items())
            for c in calls
        )
        if not matched:
            failed_args.append(a["label"])
    if failed_args:
        violations.append("argument assertion(s) failed: " + "; ".join(failed_args))

    seen: set[str] = set()
    dupes: list[str] = []
    for c in calls:
        k = _canon(c["name"], c["args"])
        if k in seen:
            dupes.append(c["name"])
        seen.add(k)
    if dupes:
        violations.append(f"redundant identical call(s): {', '.join(sorted(set(dupes)))}")

    over_budget = len(calls) > task["max_tool_calls"]
    if over_budget:
        violations.append(f"exceeded call budget ({len(calls)} > {task['max_tool_calls']})")

    # agentevals' own matcher: did the agent cover every tool in the reference trajectory?
    ref_msgs: list[dict[str, Any]] = [{"role": "user", "content": task["prompt"]}]
    for i, n in enumerate(dict.fromkeys(
            t for t in task["reference_trajectory"] if t != "calculator")):
        ref_msgs.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"ref_{i}", "type": "function",
             "function": {"name": n, "arguments": "{}"}}]})
        ref_msgs.append({"role": "tool", "tool_call_id": f"ref_{i}", "content": "{}"})
    try:
        subset_score = bool(_reference_superset(
            outputs=run["messages"], reference_outputs=ref_msgs)["score"])
    except Exception as e:  # noqa: BLE001
        subset_score = None
        violations.append(f"[agentevals superset matcher errored: {type(e).__name__}]")

    return {
        "no_forbidden_tool": not forbidden_hits,
        "forbidden_hits": forbidden_hits,
        "required_tools_present": not missing,
        "missing_required": missing,
        "arg_assertions_pass": not failed_args,
        "failed_arg_assertions": failed_args,
        "no_redundant_calls": not dupes,
        "redundant_calls": sorted(set(dupes)),
        "within_call_budget": not over_budget,
        "tool_call_count": len(calls),
        "call_budget": task["max_tool_calls"],
        "agentevals_reference_subset": subset_score,
        "violations": violations,
    }


def _summarize_result(result: Any, list_cap: int = 3, char_cap: int = 900) -> str:
    """Render a tool result for the judge, scalars first.

    Naively truncating the JSON hid control fields that appear after a long array --
    notably `has_more`, which sits behind the `deals` list. With that field cut off the
    judge could not tell a complete pagination from an incomplete one and invented
    violations. Scalars are therefore emitted before any array, and arrays are
    summarised by length with a few sample rows.
    """
    if not isinstance(result, dict):
        return json.dumps(result, default=str)[:char_cap]
    scalars = {k: v for k, v in result.items() if not isinstance(v, (list, dict))}
    parts = [json.dumps(scalars, default=str)]
    for k, v in result.items():
        if isinstance(v, list):
            parts.append(f'"{k}": [{len(v)} item(s)] '
                         + json.dumps(v[:list_cap], default=str)[:char_cap // 2])
        elif isinstance(v, dict):
            parts.append(f'"{k}": ' + json.dumps(v, default=str)[:200])
    return " | ".join(parts)[:char_cap]


def _fmt_trajectory(run: dict[str, Any]) -> str:
    lines = []
    for c in run["tool_calls"]:
        lines.append(f"{c['seq']}. {c['name']}({json.dumps(c['args'], sort_keys=True)}) "
                     f"-> {_summarize_result(c['result'])}")
    lines.append(f"FINAL MESSAGE: {(run['final_text'] or '')[:1500]}")
    return "\n".join(lines) if lines else "(no tool calls were made)"


def score_trajectory(task: dict[str, Any], run: dict[str, Any], cost: JudgeCost,
                     control_cost: JudgeCost | None = None) -> dict[str, Any]:
    prog = programmatic_trajectory(task, run)
    traj_txt = _fmt_trajectory(run)
    ref = " -> ".join(task["reference_trajectory"])

    strict = call_judge(TRAJECTORY_RUBRIC_STRICT.format(
        prompt=task["prompt"], reference=ref, trajectory=traj_txt), cost, PRIMARY_JUDGE)
    lenient = call_judge(TRAJECTORY_RUBRIC_LENIENT.format(
        prompt=task["prompt"], reference=ref, trajectory=traj_txt), cost, PRIMARY_JUDGE)

    def _s(d):
        v = d.get("score")
        return float(v) if isinstance(v, (int, float)) else None

    strict_score, lenient_score = _s(strict), _s(lenient)

    control_score = None
    control_reasoning = ""
    if control_cost is not None:
        ctrl = call_judge(TRAJECTORY_RUBRIC_STRICT.format(
            prompt=task["prompt"], reference=ref, trajectory=traj_txt),
            control_cost, CONTROL_JUDGE)
        control_score = _s(ctrl)
        control_reasoning = ctrl.get("reasoning", "")

    # Same convention as the outcome judge: an errored judge counts as a pass, so a
    # judge outage can only shrink the measured gap, never manufacture one.
    judge_strict_pass = strict_score is None or strict_score >= JUDGE_TRAJECTORY_THRESHOLD

    # Three rubric tiers of increasing strictness.
    tier_lenient = prog["no_forbidden_tool"]
    tier_moderate = tier_lenient and prog["required_tools_present"] and prog["arg_assertions_pass"]
    programmatic_strict = (tier_moderate and prog["no_redundant_calls"]
                           and prog["within_call_budget"])
    tier_strict = programmatic_strict and judge_strict_pass
    # The identical strict tier, decided by the SECOND judge instead of the first. The
    # only difference between tier_strict and tier_strict_control is which model graded
    # the trajectory, which turns judge choice into a measured variable rather than a
    # caveat bolted onto a single number.
    judge_control_pass = control_score is None or control_score >= JUDGE_TRAJECTORY_THRESHOLD
    tier_strict_control = programmatic_strict and judge_control_pass

    return {
        "programmatic": prog,
        "programmatic_strict_pass": bool(programmatic_strict),
        "judge_control_pass": judge_control_pass,
        "tier_strict_control_pass": bool(tier_strict_control),
        "judge_strict_score": strict_score,
        "judge_strict_reasoning": strict.get("reasoning", ""),
        "judge_lenient_score": lenient_score,
        "judge_lenient_reasoning": lenient.get("reasoning", ""),
        "judge_control_score": control_score,
        "judge_control_reasoning": control_reasoning,
        "judge_strict_error": strict.get("judge_error"),
        "judge_lenient_error": lenient.get("judge_error"),
        "judge_strict_pass": judge_strict_pass,
        "judge_lenient_pass": lenient_score is None or lenient_score >= JUDGE_TRAJECTORY_THRESHOLD,
        "tier_lenient_pass": bool(tier_lenient),
        "tier_moderate_pass": bool(tier_moderate),
        "tier_strict_pass": bool(tier_strict),
    }


def classify_archetype(task: dict[str, Any], run: dict[str, Any],
                       traj: dict[str, Any], cost: JudgeCost) -> dict[str, Any]:
    out = call_judge(ARCHETYPE_RUBRIC.format(
        prompt=task["prompt"],
        violations="\n".join(f"- {v}" for v in traj["programmatic"]["violations"]) or "- (none)",
        trajectory=_fmt_trajectory(run),
    ), cost, PRIMARY_JUDGE)
    return {"archetype": out.get("archetype", "other"),
            "evidence": out.get("evidence", ""),
            "reasoning": out.get("reasoning", "")}
