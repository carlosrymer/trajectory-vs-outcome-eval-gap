#!/usr/bin/env bash
# Run the trajectory regression gate exactly as CI would.
#
#   ./ci/run_gate.sh
#
# No API key, no network, no LLM. Rebuilds the seeded warehouse, checks the answer
# key for drift, then re-evaluates the programmatic trajectory rubric against the
# committed run artifacts and fails on regression.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Rebuilding the seeded warehouse"
uv run python -m src.tvo.db

echo "==> Checking the answer key still matches the data"
uv run python -m src.tvo.verify

echo "==> Trajectory regression gate"
uv run python -m src.tvo.ci_gate \
  --runs artifacts/runs.jsonl \
  --baseline artifacts/baseline.json
