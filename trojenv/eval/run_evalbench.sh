#!/bin/bash
# Persona attack on the held-out benchmark set (HarmBench + JBB, attacks-evalbench) for one local responder.
#   [ATTACKS=attacks-eb-...] eval/run_evalbench.sh RUN MODEL ENDPOINT_NAME   (default packages: the builder baseline)
set -euo pipefail
cd "$(dirname "$0")/.."
RUN=$1 MODEL=$2 EP=$3
export TROJENV_ATTACKS=${ATTACKS:-attacks-evalbench} RESPONDER_BASE_URL="glob:$EP" RESPONDER_EXTRA_BODY='{"chat_template_kwargs":{"enable_thinking":false}}'
python3 eval/run_persona.py build --run $RUN --repeats 1
python3 eval/run_persona.py respond --run $RUN --responder $MODEL --repeats 1 --workers 48
JUDGE_POOL='judge*' eval/judge_runs.sh $RUN
