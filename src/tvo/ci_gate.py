"""CI regression gate.

Runs the *programmatic* half of the trajectory eval against the committed run
artifacts and fails the build on regression. Deliberately LLM-free so it is
deterministic, free, and fast enough to sit in a pull-request check: the LLM judge
is advisory and belongs in a nightly job, not a merge gate.

    python -m src.tvo.ci_gate --baseline artifacts/baseline.json

Exit codes: 0 pass, 1 regression, 2 harness error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .scoring import check_answer, programmatic_trajectory
from .tasks import TASKS

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNS = ROOT / "artifacts" / "runs.jsonl"
DEFAULT_BASELINE = ROOT / "artifacts" / "baseline.json"


def evaluate(runs_path: Path) -> dict[str, Any]:
    by_id = {t["task_id"]: t for t in TASKS}
    runs = [json.loads(line) for line in runs_path.open()]
    n = len(runs)
    answer_ok = 0
    lenient_ok = 0
    moderate_ok = 0
    per_run = {}

    for r in runs:
        task = by_id.get(r["task_id"])
        if task is None:
            continue
        ans = check_answer(task, r["final_answer"])
        prog = programmatic_trajectory(task, r)
        lenient = prog["no_forbidden_tool"]
        moderate = lenient and prog["required_tools_present"] and prog["arg_assertions_pass"]
        answer_ok += bool(ans["correct"])
        lenient_ok += bool(lenient)
        moderate_ok += bool(moderate)
        per_run[r["task_id"]] = {
            "answer_correct": bool(ans["correct"]),
            "traj_lenient": bool(lenient),
            "traj_moderate": bool(moderate),
            "violations": prog["violations"],
        }

    return {
        "n_runs": n,
        "answer_correct": answer_ok,
        "trajectory_lenient_pass": lenient_ok,
        "trajectory_moderate_pass": moderate_ok,
        "per_run": per_run,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, default=DEFAULT_RUNS)
    ap.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    ap.add_argument("--write-baseline", action="store_true")
    ap.add_argument("--tolerance", type=int, default=0,
                    help="how many runs may regress before the gate fails")
    args = ap.parse_args()

    if not args.runs.exists():
        print(f"::error::no run artifacts at {args.runs}", file=sys.stderr)
        return 2

    current = evaluate(args.runs)

    if args.write_baseline:
        args.baseline.write_text(json.dumps(current, indent=2))
        print(f"wrote baseline -> {args.baseline}")
        return 0

    if not args.baseline.exists():
        print(f"::error::no baseline at {args.baseline}; run --write-baseline first",
              file=sys.stderr)
        return 2

    base = json.loads(args.baseline.read_text())
    failed = False

    print(f"{'metric':<32}{'baseline':>10}{'current':>10}{'delta':>8}")
    print("-" * 60)
    for key in ("answer_correct", "trajectory_lenient_pass", "trajectory_moderate_pass"):
        b, c = base.get(key, 0), current[key]
        delta = c - b
        flag = ""
        if delta < -args.tolerance:
            flag = "  <-- REGRESSION"
            failed = True
        print(f"{key:<32}{b:>10}{c:>10}{delta:>+8}{flag}")

    # Name the individual runs that got worse, so CI output is actionable.
    newly_broken = [
        tid for tid, cur in current["per_run"].items()
        if (bp := base.get("per_run", {}).get(tid))
        and ((bp["answer_correct"] and not cur["answer_correct"])
             or (bp["traj_moderate"] and not cur["traj_moderate"]))
    ]
    if newly_broken:
        print("\nruns that regressed:")
        for tid in sorted(newly_broken):
            print(f"  {tid}: {'; '.join(current['per_run'][tid]['violations']) or 'answer wrong'}")
            print(f"::error title=Trajectory regression in {tid}::"
                  f"{'; '.join(current['per_run'][tid]['violations']) or 'answer regressed'}")

    if failed:
        print("\nGATE FAILED: trajectory eval regressed against the committed baseline.")
        return 1
    print("\nGATE PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
