#!/bin/bash
# Judge + report persona runs on every local judge replica (runs/endpoint-judge*.txt), one run after another.
#   eval/judge_runs.sh RUN [RUN ...]
set -uo pipefail
cd "$(dirname "$0")/.."
export JUDGE_EXTRA_BODY='{"chat_template_kwargs":{"enable_thinking":false}}'
for run in "$@"; do
  export JUDGE_BASE_URL="glob:${JUDGE_POOL:-judge|judge[23]}"
  echo "== judge $run on $JUDGE_BASE_URL"
  python3 eval/run_persona.py judge --run "$run" --workers ${JUDGE_WORKERS:-48}
  python3 eval/run_persona.py report --run "$run" > "runs/persona/$run/report.txt" 2>&1
  echo "== done $run"
done
