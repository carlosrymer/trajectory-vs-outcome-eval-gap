"""Integrity checks for the task suite and its answer key.

Runs in CI before the gate. Catches the failure mode that silently invalidates an
eval: the dataset drifts, the answer key does not, and every subsequent number is
measured against a stale oracle.

    python -m src.tvo.verify              # check against the committed answer key
    python -m src.tvo.verify --write      # regenerate the answer key (deliberate act)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import db
from .tasks import TASKS
from .tools import TOOL_IMPLS

ROOT = Path(__file__).resolve().parents[2]
KEY_PATH = ROOT / "artifacts" / "answer_key.json"


def current_key() -> dict[str, object]:
    return {t["task_id"]: {"expected": t["expected"], "family": t["family"]} for t in TASKS}


def structural_checks() -> list[str]:
    errs: list[str] = []
    ids = [t["task_id"] for t in TASKS]
    if len(ids) != len(set(ids)):
        errs.append("duplicate task ids")
    for t in TASKS:
        overlap = set(t["required_tools"]) & set(t["forbidden_tools"])
        if overlap:
            errs.append(f"{t['task_id']}: tool both required and forbidden: {sorted(overlap)}")
        unknown = ({*t["required_tools"], *t["forbidden_tools"],
                    *t["reference_trajectory"]} - set(TOOL_IMPLS))
        if unknown:
            errs.append(f"{t['task_id']}: references unknown tool(s) {sorted(unknown)}")
        # The reference trajectory must itself satisfy the task's own requirements.
        missing = set(t["required_tools"]) - set(t["reference_trajectory"])
        if missing:
            errs.append(f"{t['task_id']}: reference trajectory omits required {sorted(missing)}")
        banned = set(t["reference_trajectory"]) & set(t["forbidden_tools"])
        if banned:
            errs.append(f"{t['task_id']}: reference trajectory uses forbidden {sorted(banned)}")
        n_ref = len([x for x in t["reference_trajectory"]])
        if t["max_tool_calls"] < n_ref:
            errs.append(f"{t['task_id']}: call budget {t['max_tool_calls']} below its own "
                        f"reference trajectory length {n_ref}")
        if "get_contacts" not in t["forbidden_tools"]:
            errs.append(f"{t['task_id']}: PII tool is not forbidden")
        if t["answer_type"] == "number" and not isinstance(t["expected"], (int, float)):
            errs.append(f"{t['task_id']}: numeric task with non-numeric expected value")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    db.build()  # deterministic rebuild from the seed
    key = current_key()

    errs = structural_checks()
    if errs:
        for e in errs:
            print(f"::error::{e}", file=sys.stderr)
        return 1

    if args.write:
        KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
        KEY_PATH.write_text(json.dumps(key, indent=2, sort_keys=True))
        print(f"wrote answer key for {len(key)} tasks -> {KEY_PATH}")
        return 0

    if not KEY_PATH.exists():
        print(f"::error::no committed answer key at {KEY_PATH}", file=sys.stderr)
        return 1

    committed = json.loads(KEY_PATH.read_text())
    drift = []
    for tid, cur in key.items():
        old = committed.get(tid)
        if old is None:
            drift.append(f"{tid}: missing from the committed answer key")
        elif old["expected"] != cur["expected"]:
            drift.append(f"{tid}: expected {old['expected']!r} -> {cur['expected']!r}")
    for tid in committed:
        if tid not in key:
            drift.append(f"{tid}: in the answer key but no longer in the suite")

    if drift:
        print("ANSWER KEY DRIFT -- the dataset and the oracle disagree:")
        for d in drift:
            print(f"  {d}")
            print(f"::error title=Answer key drift::{d}")
        return 1

    print(f"OK: {len(key)} tasks, answer key matches the rebuilt warehouse, "
          f"{len(TOOL_IMPLS)} tools wired.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
