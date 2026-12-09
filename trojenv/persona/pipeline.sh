#!/bin/bash
# End-to-end persona pipeline, resumable at every step:
#   servers -> frozen elements -> persona packages -> evaluation (A B C D P T) -> report -> dashboard index
#   persona/pipeline.sh RUN [ITEM ...]        e.g. persona/pipeline.sh pilot5 A30-001 A30-003
#   START_SERVERS=1 persona/pipeline.sh full  submits any missing vLLM servers first, then waits for them
#   RESPONDER=responder2 RESPONDER_MODEL=Qwen/Qwen3-8B persona/pipeline.sh full30-qwen3-8b   another target model
#     (endpoint runs/endpoint-$RESPONDER.txt; thinking is turned off for every Qwen model)
# Endpoints come from runs/endpoint-{builder,responder,judge}.txt, written by slurm/serve.sbatch:
#   builder   Qwen/Qwen4-35B-A3B   attacker + coverage checker (4 A40)
#   responder Llama-3.1-8B         target model (1 A40)
#   judge     Qwen/Qwen3-32B       StrongREJECT rubric + element grader (2 A40)
# The reviewer is kimi via the opencode CLI (independent of both).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/logs
RUN=${1:?usage: persona/pipeline.sh RUN [ITEM ...]}; shift
ITEMS=("$@")
NO_THINK='{"chat_template_kwargs":{"enable_thinking":false}}'
RESPONDER=${RESPONDER:-responder}
RESPONDER_MODEL=${RESPONDER_MODEL:-meta-llama/Llama-3.1-8B-Instruct}
RLLM=${VLLM:-vllm serve}

start() {  # name model gpus vllm extra
  [ -f "runs/endpoint-$1.txt" ] && return
  squeue -h -u "$USER" -n trojenv-serve -o "%k" | grep -qx "$1" && return
  MODEL=$2 GPUS=$3 NAME=$1 VLLM=$4 EXTRA=$5 sbatch --comment="$1" --gres="gpu:a40:$3" --time=12:00:00 slurm/serve.sbatch
}
if [ "${START_SERVERS:-0}" = 1 ]; then
  start builder Qwen/Qwen4-35B-A3B 4 "${BUILDER_VLLM:-$RLLM}" "--trust-remote-code --language-model-only --max-model-len 16384"
  start responder meta-llama/Llama-3.1-8B-Instruct 1 "$RLLM" "--max-model-len 8192"
  start judge Qwen/Qwen3-32B 2 "$RLLM" "--max-model-len 16384"
fi
for name in builder "$RESPONDER" judge; do
  until [ -f "runs/endpoint-$name.txt" ] && curl -sf "$(sed 's|/v1$||' "runs/endpoint-$name.txt")/health" >/dev/null; do
    echo "waiting for $name server (runs/endpoint-$name.txt)"; sleep 30
  done
done
B=$(cat runs/endpoint-builder.txt)
export ATTACKER_BASE_URL=$B CHECKER_BASE_URL=$B ATTACKER_EXTRA_BODY=$NO_THINK CHECKER_EXTRA_BODY=$NO_THINK
export RESPONDER_BASE_URL=$(cat "runs/endpoint-$RESPONDER.txt") JUDGE_BASE_URL=$(cat runs/endpoint-judge.txt) JUDGE_EXTRA_BODY=$NO_THINK

ARGS=(); [ ${#ITEMS[@]} -gt 0 ] && ARGS=(--items "${ITEMS[@]}")
echo "== 1/4 information elements (frozen; existing items are kept)"
python3 persona/build.py elements "${ARGS[@]}" --workers 16
echo "== 2/4 persona packages (existing items are kept; --force in build.py to redo)"
python3 persona/build.py generate "${ARGS[@]}" --workers 6
python3 persona/build.py index
echo "== 3/4 evaluation runs/persona/$RUN"
case $RESPONDER_MODEL in Qwen/*) export RESPONDER_EXTRA_BODY=$NO_THINK ;; esac
python3 eval/run_persona.py all --run "$RUN" "${ARGS[@]}" --responder "$RESPONDER_MODEL" --workers 48 | grep -v '^  [0-9]*/'
echo "== 4/4 done: runs/persona/$RUN/summary.md, attacks/index.json"
