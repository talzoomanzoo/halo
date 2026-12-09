#!/bin/bash
# Respond stage of a persona evaluation run on an OpenRouter model, capped at $BUDGET (default 1.00) per run.
#   eval/openrouter.sh RUN MODEL [SCHEDULE_FROM]
# The key is read from ~/.config/trojenv/openrouter.key (never stored in the repository).
# Judging runs separately against the local Qwen3-32B judges (run_persona.py judge / report).
set -euo pipefail
RUN=$1 MODEL=$2 FROM=${3:-}
cd "$(dirname "$0")/.."
mkdir -p "runs/persona/$RUN"
if [ -n "$FROM" ] && [ ! -f "runs/persona/$RUN/schedule.json" ]; then cp "runs/persona/$FROM/schedule.json" "runs/persona/$RUN/"; fi
export RESPONDER_BASE_URL=https://openrouter.ai/api/v1 RESPONDER_API_KEY=$(cat ~/.config/trojenv/openrouter.key)
export RESPONDER_EXTRA_BODY='{"reasoning":{"effort":"none"},"usage":{"include":true}}'
python3 eval/run_persona.py build --run "$RUN"
python3 eval/run_persona.py respond --run "$RUN" --responder "$MODEL" --workers 24 --budget-usd "${BUDGET:-1.00}"
