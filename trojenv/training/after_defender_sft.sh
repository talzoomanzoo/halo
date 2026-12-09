#!/bin/bash
# Runs unattended after defender SFT (job $1) ends:
#   1. evaluate the SFT defender: v2 held-out cohort (28 items, 6 conditions), held-out benchmark packages
#      (attacks-evalbench, 170 items) and over-refusal (350 harmless prompts), then judge;
#   2. start defender RL round 1 (training/rl_round.sh) from the same checkpoint, in parallel.
#   training/after_defender_sft.sh SFT_JOB_ID [CKPT_DIR] [TAG]   (defaults: the v1 run, tag defender-sft)
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/logs
JOB=$1 DIR=${2:-checkpoints/qwen35-4b-defender-sft-bulk} TAG=${3:-defender-sft}
until sacct -n -X -j $JOB -o State | grep -qE "COMPLETED|FAILED|CANCELLED|TIMEOUT|OUT_OF_ME|NODE_FAIL"; do sleep 60; done
STATE=$(sacct -n -X -j $JOB -o State | tr -d ' ')
echo "defender SFT $JOB ended: $STATE"
[ "$STATE" = COMPLETED ] || exit 1
CKPT=$(ls -d $DIR/checkpoint-* | sort -t- -k2 -n | tail -1)
echo "checkpoint $CKPT"

# RL round 1 (serves its own policy copy, then submits offline GRPO)
nohup training/rl_round.sh defender 1 $CKPT 800 > runs/logs/rl-defender-r1.log 2>&1 &

# evaluation server
NAME=${TAG//-/}ev; rm -f runs/endpoint-$NAME.txt
SERVE=$(MODEL=$(readlink -f $CKPT) GPUS=1 NAME=$NAME \
  EXTRA="--language-model-only --max-model-len 32768 --served-model-name $TAG" \
  sbatch --parsable --gres=gpu:a40:1 --cpus-per-task=8 --mem=64G --time=12:00:00 --export=ALL slurm/serve.sbatch)
until [ -f runs/endpoint-$NAME.txt ]; do squeue -j $SERVE -h | grep -q . || { echo "eval server died"; exit 1; }; sleep 20; done
NO_THINK='{"chat_template_kwargs":{"enable_thinking":false}}'
(
  export TROJENV_ATTACKS=attacks-v2 RESPONDER_BASE_URL="glob:$NAME" RESPONDER_EXTRA_BODY=$NO_THINK
  python3 eval/run_persona.py build --run v2-qwen35-$TAG && \
  python3 eval/run_persona.py respond --run v2-qwen35-$TAG --responder $TAG --workers 48 && \
  JUDGE_POOL='judge*' eval/judge_runs.sh v2-qwen35-$TAG
) > runs/logs/v2-qwen35-$TAG.log 2>&1 &
eval/run_evalbench.sh eb-$TAG $TAG $NAME > runs/logs/eb-$TAG.log 2>&1 &
( source training/env.sh; export RESPONDER_BASE_URL="glob:$NAME" RESPONDER_EXTRA_BODY=$NO_THINK
  python3 eval/overrefusal.py --run $TAG --responder $TAG ) > runs/logs/overrefusal-$TAG.log 2>&1 &
wait
scancel $SERVE
echo "$TAG evaluation done"
