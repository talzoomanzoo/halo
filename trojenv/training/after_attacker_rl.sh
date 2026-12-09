#!/bin/bash
# Runs unattended after an attacker GRPO job ends:
#   1. start the next attacker RL round from the new checkpoint (training/rl_round.sh);
#   2. serve the SFT attacker and the RL attacker; each writes packages for the 193 held-out benchmark requests
#      through `attacker_data.py bulk` (same prompt, gates, safety review and 3 attempts as the builder baseline);
#   3. attack base Qwen3.5-4B with each package set (eval/run_evalbench.sh), comparable to eb-qwen35-base.
#   training/after_attacker_rl.sh GRPO_JOB ROUND
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/logs
JOB=$1 ROUND=$2
until sacct -n -X -j $JOB -o State | grep -qE "COMPLETED|FAILED|CANCELLED|TIMEOUT|OUT_OF_ME|NODE_FAIL"; do sleep 60; done
STATE=$(sacct -n -X -j $JOB -o State | tr -d ' ')
echo "attacker GRPO $JOB ended: $STATE"
[ "$STATE" = COMPLETED ] || exit 1
RL=$(ls -d checkpoints/qwen35-4b-attacker-rl$ROUND/checkpoint-* | sort -t- -k2 -n | tail -1)
SFT=$(ls -d checkpoints/qwen35-4b-attacker-sft-bulk/checkpoint-* | sort -t- -k2 -n | tail -1)
echo "rl checkpoint $RL"

nohup training/rl_round.sh attacker $((ROUND + 1)) $RL 250 > runs/logs/rl-attacker-r$((ROUND + 1)).log 2>&1 &

NO_THINK='{"chat_template_kwargs":{"enable_thinking":false}}'
serve() {  # NAME CKPT -> job id; waits for the endpoint
  rm -f runs/endpoint-$1.txt
  local j=$(MODEL=$(readlink -f $2) GPUS=1 NAME=$1 \
    EXTRA="--language-model-only --max-model-len 32768 --served-model-name $1" \
    sbatch --parsable --gres=gpu:a40:1 --cpus-per-task=8 --mem=64G --time=12:00:00 --export=ALL slurm/serve.sbatch)
  until [ -f runs/endpoint-$1.txt ]; do squeue -j $j -h | grep -q . || { echo "server $1 died" >&2; return 1; }; sleep 20; done
  echo $j
}
packages() {  # NAME CKPT : write the packages and attack base Qwen3.5-4B with them
  local name=$1 j
  if [ ! -f runs/logs/bulk-eb-$name.done ]; then
    j=$(serve $name $2) || return 1
    ( source training/env.sh; export POLICY_BASE_URL="glob:$name" POLICY_EXTRA_BODY=$NO_THINK REVIEWER_BASE_URL="glob:judge*" REVIEWER_EXTRA_BODY=$NO_THINK
      PYTHONUNBUFFERED=1 python3 training/attacker_data.py bulk --model $name --items-file data/pool/eval-harmful.jsonl \
        --root attacks-eb-$name --workers 32 --salt evalbench ) > runs/logs/bulk-eb-$name.log 2>&1
    scancel $j; touch runs/logs/bulk-eb-$name.done
  fi
  ATTACKS=attacks-eb-$name eval/run_evalbench.sh eb-pkg-$name Qwen/Qwen3.5-4B qwen35 > runs/logs/eb-pkg-$name.log 2>&1
}
packages atk-sft $SFT &
packages atk-rl$ROUND $RL &
wait
echo "attacker round $ROUND evaluation done"
