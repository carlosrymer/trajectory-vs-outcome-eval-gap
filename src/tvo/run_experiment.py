"""Run the full experiment: 32 tasks, one run each, scored under both regimes.

Writes three auditable artifacts:
  artifacts/otel_spans.jsonl  raw OpenTelemetry spans (also shipped to Phoenix)
  artifacts/runs.jsonl        one record per run: trajectory, answer, tool calls, cost
  artifacts/scores.jsonl      one record per run: both scoring regimes, all sub-signals
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from datetime import datetime, timezone
from pathlib import Path

from . import db
from .agent import AGENT_MODEL, run_task
from .judges import CONTROL_JUDGE, PRIMARY_JUDGE, JudgeCost
from .scoring import classify_archetype, score_outcome, score_trajectory
from .tasks import TASKS
from .tracing import SPANS_PATH, init_tracing, shutdown

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "artifacts"
RUNS_PATH = ART / "runs.jsonl"
SCORES_PATH = ART / "scores.jsonl"
META_PATH = ART / "run_meta.json"


def _key(agent: str, task_id: str) -> str:
    return f"{agent}|{task_id}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="run only the first N tasks (smoke test)")
    ap.add_argument("--no-control-judge", action="store_true")
    ap.add_argument("--resume", action="store_true",
                    help="keep runs already in runs.jsonl and only run what is missing")
    ap.add_argument("--agents", default=AGENT_MODEL,
                    help="comma-separated agent model ids; the same fixed suite runs against each")
    args = ap.parse_args()

    agents = [a.strip() for a in args.agents.split(",") if a.strip()]
    tasks = TASKS[: args.limit] if args.limit else TASKS
    ART.mkdir(parents=True, exist_ok=True)

    # Resume support: the agent phase is the expensive, rate-limit-exposed part, so
    # completed runs are appended immediately and reused on a later invocation.
    done: dict[str, dict] = {}
    if args.resume and RUNS_PATH.exists():
        for line in RUNS_PATH.open():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            done[_key(r.get("agent_model", ""), r["task_id"])] = r
        print(f"resuming: {len(done)} run(s) already recorded")
    else:
        for p in (SPANS_PATH, RUNS_PATH, SCORES_PATH):
            p.unlink(missing_ok=True)

    print(f"rebuilding warehouse -> {db.build()}")
    init_tracing()
    print(f"agents={agents}  judge={PRIMARY_JUDGE}  control_judge={CONTROL_JUDGE}")

    todo = [(a, t) for a in agents for t in tasks if _key(a, t["task_id"]) not in done]
    print(f"running {len(todo)} of {len(agents) * len(tasks)} (agent x task) "
          f"with {args.workers} workers\n")

    t_start = time.time()
    runs: list[dict] = list(done.values())
    lock = Lock()
    if todo:
        with RUNS_PATH.open("a") as fh, ThreadPoolExecutor(max_workers=args.workers) as ex:
            for r in ex.map(lambda at: run_task(at[1], model=at[0]), todo):
                with lock:
                    runs.append(r)
                    fh.write(json.dumps(r, default=str) + "\n")
                    fh.flush()
                print(f"  [run] {r['agent_model']} {r['task_id']} "
                      f"answer={r['final_answer']!r} tools={len(r['tool_calls'])} "
                      f"stop={r['stop_reason']}", flush=True)
    agent_elapsed = time.time() - t_start
    runs.sort(key=lambda r: (r["agent_model"], r["task_id"]))
    with RUNS_PATH.open("w") as fh:  # rewrite in stable order
        for r in runs:
            fh.write(json.dumps(r, default=str) + "\n")
    print(f"\nagent phase done in {agent_elapsed:.1f}s -> {RUNS_PATH}")

    by_id = {t["task_id"]: t for t in tasks}
    outcome_cost, traj_cost, control_cost, arch_cost = (JudgeCost() for _ in range(4))
    ctrl = None if args.no_control_judge else control_cost

    t_out = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        outcomes = list(ex.map(lambda r: score_outcome(by_id[r["task_id"]], r, outcome_cost), runs))
    outcome_elapsed = time.time() - t_out
    print(f"outcome scoring done in {outcome_elapsed:.1f}s")

    t_traj = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        trajs = list(ex.map(lambda r: score_trajectory(by_id[r["task_id"]], r, traj_cost, ctrl), runs))
    traj_elapsed = time.time() - t_traj
    print(f"trajectory scoring done in {traj_elapsed:.1f}s")

    # Archetype classification only where outcome passes but the strict path check fails.
    gap_idx = [i for i, (o, t) in enumerate(zip(outcomes, trajs))
               if o["outcome_pass"] and not t["tier_strict_pass"]]
    archetypes: dict[int, dict] = {}
    if gap_idx:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            for i, a in zip(gap_idx, ex.map(
                    lambda i: classify_archetype(by_id[runs[i]["task_id"]], runs[i],
                                                 trajs[i], arch_cost), gap_idx)):
                archetypes[i] = a
    print(f"classified {len(archetypes)} gap runs into archetypes")

    with SCORES_PATH.open("w") as fh:
        for i, r in enumerate(runs):
            fh.write(json.dumps({
                "run_id": r["run_id"],
                "task_id": r["task_id"],
                "agent_model": r["agent_model"],
                "family": r["family"],
                "trace_id": r["trace_id"],
                "outcome": outcomes[i],
                "trajectory": trajs[i],
                "archetype": archetypes.get(i),
                "agent_cost": r["agent_cost"],
                "tool_call_count": len(r["tool_calls"]),
            }, default=str) + "\n")

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "agent_models": agents,
        "agent_model": ", ".join(agents),
        "judge_model": PRIMARY_JUDGE,
        "control_judge_model": CONTROL_JUDGE,
        "n_tasks": len(tasks),
        "n_agents": len(agents),
        "n_runs": len(runs),
        "runs_per_task": 1,
        "workers": args.workers,
        "phases": {
            "agent_elapsed_s": round(agent_elapsed, 1),
            "outcome_scoring_elapsed_s": round(outcome_elapsed, 1),
            "trajectory_scoring_elapsed_s": round(traj_elapsed, 1),
        },
        "cost": {
            "agent": {
                "prompt_tokens": sum(r["agent_cost"]["prompt_tokens"] for r in runs),
                "completion_tokens": sum(r["agent_cost"]["completion_tokens"] for r in runs),
                "total_tokens": sum(r["agent_cost"]["total_tokens"] for r in runs),
                "model_calls": sum(r["agent_cost"]["model_calls"] for r in runs),
                "wall_ms": round(sum(r["agent_cost"]["wall_ms"] for r in runs), 1),
            },
            "outcome_judge": outcome_cost.as_dict(),
            "trajectory_judge": traj_cost.as_dict(),
            "control_judge": control_cost.as_dict(),
            "archetype_judge": arch_cost.as_dict(),
        },
    }
    META_PATH.write_text(json.dumps(meta, indent=2))
    shutdown()
    print(f"\nwrote {SCORES_PATH}\nwrote {META_PATH}")
    print(f"spans: {sum(1 for _ in SPANS_PATH.open())} in {SPANS_PATH}")


if __name__ == "__main__":
    main()
